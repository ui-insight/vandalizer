"""Files sent with a management API workflow run or knowledge-base query (#1231).

The run and query endpoints take multipart form data as well as JSON. Files
go through the in-app upload path, land in a per-key folder in the issuer's
personal space, count against per-key hourly limits, and the work starts once
their text is read (``tasks.workflow.await_uploaded_documents``).
"""

from __future__ import annotations

import datetime
import json
import time
from contextlib import asynccontextmanager
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from celery.exceptions import Retry

from app.config import Settings
from app.services import mgmt_uploads
from app.services.mgmt_uploads import UploadError
from tests.test_mgmt_api import _make_key, client  # noqa: F401  (fixture)


WF_ID = "507f1f77bcf86cd799439011"


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    from app.rate_limit import limiter

    limiter.reset()
    yield
    limiter.reset()


def _settings(**overrides) -> Settings:
    base = {
        "max_upload_size_mb": 1,
        "mgmt_upload_max_files_per_request": 3,
        "mgmt_upload_max_files_per_hour": 5,
        "mgmt_upload_max_mb_per_hour": 2,
    }
    base.update(overrides)
    return Settings(**base)


def _user(user_id="admin-user"):
    u = MagicMock()
    u.user_id = user_id
    u.current_team = None
    u.is_demo_user = False
    u.demo_status = None
    return u


def _api_key(scopes=("workflows:run", "documents:upload"), folder=None):
    key = _make_key(scopes=list(scopes))
    key.created_by = "admin-user"
    key.upload_folder_uuid = folder
    return key


@pytest.fixture(autouse=True)
def _no_identical_copy():
    """Unit tests run without Beanie: the content-hash lookup is stubbed (no
    copy found) unless a test sets it; the integration tests run it for real."""
    with (
        patch.object(mgmt_uploads, "_reusable_copy", new_callable=AsyncMock, return_value=None) as m,
        patch.object(mgmt_uploads, "_record_digest", new_callable=AsyncMock),
    ):
        yield m


def _doc(**fields):
    from app.models.document import SmartDocument

    base = {"path": "p", "downloadpath": "p", "title": "budget.pdf", "uuid": "OLD", "user_id": "admin-user"}
    base.update(fields)
    return SmartDocument.model_construct(**base)


class _File:
    def __init__(self, filename, data=b"%PDF-1.4 hello", size=None):
        self.filename = filename
        self.data = data
        self.size = len(data) if size is None else size

    async def read(self, size=-1):
        return self.data


# ---------------------------------------------------------------------------
# Validation: the in-app rules, before anything is stored
# ---------------------------------------------------------------------------

class TestValidation:
    async def _store(self, files, **settings):
        with (
            patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock) as reserve,
            patch.object(mgmt_uploads, "release_volume", new_callable=AsyncMock),
            patch.object(mgmt_uploads, "ensure_upload_folder", new_callable=AsyncMock,
                         return_value="F1"),
            patch.object(mgmt_uploads.file_service, "upload_document_bytes", new_callable=AsyncMock,
                         return_value={"complete": True, "uuid": "D1"}) as upload,
            patch.object(mgmt_uploads, "SmartDocument") as MockDoc,
            patch.object(mgmt_uploads.audit_service, "log_event", new_callable=AsyncMock),
        ):
            MockDoc.find_one = AsyncMock(return_value=MagicMock(title="stored.pdf"))
            result = await mgmt_uploads.store_uploads(
                files, api_key=_api_key(), user=_user(), settings=_settings(**settings),
            )
        return result, reserve, upload

    async def test_identical_bytes_in_the_folder_are_reused_under_any_name(self, _no_identical_copy):
        import hashlib

        _no_identical_copy.return_value = MagicMock(uuid="V2", title="budget-1a2b3c4d.pdf")
        [stored], _, upload = await self._store([_File("budget.pdf", b"%PDF-1.4 v2")])
        assert stored == mgmt_uploads.StoredUpload("V2", "budget-1a2b3c4d.pdf", True)
        upload.assert_not_called()
        folder, _, digest = _no_identical_copy.await_args.args
        assert folder == "F1" and digest == hashlib.sha256(b"%PDF-1.4 v2").hexdigest()

    async def test_disallowed_type_refused_before_storing(self):
        with pytest.raises(UploadError) as err:
            await self._store([_File("ok.pdf"), _File("run.exe", b"MZ")])
        assert err.value.status_code == 400
        assert "run.exe" in err.value.detail
        assert "not allowed" in err.value.detail

    async def test_oversize_refused_before_storing(self):
        with patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock) as reserve:
            with pytest.raises(UploadError) as err:
                await mgmt_uploads.store_uploads(
                    [_File("big.pdf", size=2 * 1024 * 1024)],
                    api_key=_api_key(), user=_user(), settings=_settings(),
                )
        assert err.value.status_code == 400
        assert "File too large" in err.value.detail
        reserve.assert_not_called()

    async def test_too_many_files_in_one_request(self):
        with pytest.raises(UploadError) as err:
            await self._store([_File(f"f{i}.pdf") for i in range(4)])
        assert err.value.status_code == 400
        assert "at most 3" in err.value.detail

    async def test_missing_filename(self):
        with pytest.raises(UploadError) as err:
            await self._store([_File("")])
        assert err.value.status_code == 400

    async def test_content_check_failure_names_the_file_and_releases_the_count(self):
        with (
            patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock,
                         return_value="RESERVATION"),
            patch.object(mgmt_uploads, "release_volume", new_callable=AsyncMock) as release,
            patch.object(mgmt_uploads, "ensure_upload_folder", new_callable=AsyncMock,
                         return_value="F1"),
            patch.object(mgmt_uploads.file_service, "upload_document_bytes", new_callable=AsyncMock,
                         side_effect=ValueError("File content does not match its extension.")),
        ):
            with pytest.raises(UploadError) as err:
                await mgmt_uploads.store_uploads(
                    [_File("fake.pdf", b"not a pdf")],
                    api_key=_api_key(), user=_user(), settings=_settings(),
                )
        assert err.value.status_code == 400
        assert err.value.detail.startswith("fake.pdf:")
        release.assert_awaited_once_with("RESERVATION")  # nothing stored, nothing counted

    async def test_failure_after_a_file_was_stored_keeps_the_count(self):
        with (
            patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock),
            patch.object(mgmt_uploads, "release_volume", new_callable=AsyncMock) as release,
            patch.object(mgmt_uploads, "ensure_upload_folder", new_callable=AsyncMock,
                         return_value="F1"),
            patch.object(mgmt_uploads.file_service, "upload_document_bytes", new_callable=AsyncMock,
                         side_effect=[{"complete": True, "uuid": "D1"},
                                      ValueError("File content does not match its extension.")]),
            patch.object(mgmt_uploads, "SmartDocument") as MockDoc,
        ):
            MockDoc.find_one = AsyncMock(return_value=None)
            with pytest.raises(UploadError):
                await mgmt_uploads.store_uploads(
                    [_File("a.pdf"), _File("b.pdf")],
                    api_key=_api_key(), user=_user(), settings=_settings(),
                )
        release.assert_not_called()

    async def test_folder_failure_counts_nothing(self):
        with (
            patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock) as reserve,
            patch.object(mgmt_uploads, "ensure_upload_folder", new_callable=AsyncMock,
                         side_effect=UploadError(409, "changed")),
        ):
            with pytest.raises(UploadError):
                await mgmt_uploads.store_uploads(
                    [_File("a.pdf")], api_key=_api_key(), user=_user(), settings=_settings(),
                )
        reserve.assert_not_called()

    async def test_valid_files_go_through_upload_document_into_the_key_folder(self):
        result, reserve, upload = await self._store([_File("budget.pdf")])
        assert [r.uuid for r in result] == ["D1"]
        reserve.assert_awaited_once()
        assert reserve.call_args.args[1:3] == (1, len(b"%PDF-1.4 hello"))
        kwargs = upload.call_args.kwargs
        assert kwargs["folder"] == "F1"
        assert kwargs["filename"] == "budget.pdf"
        assert kwargs["raw_extension"] == "pdf"
        assert kwargs["user"].user_id == "admin-user"  # the key's issuer

    async def test_same_name_different_bytes_is_stored_beside_the_old_copy(self):
        with (
            patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock),
            patch.object(mgmt_uploads, "ensure_upload_folder", new_callable=AsyncMock,
                         return_value="F1"),
            patch.object(mgmt_uploads.file_service, "upload_document_bytes", new_callable=AsyncMock,
                         side_effect=[
                             {"complete": True, "exists": True, "uuid": "OLD", "changed": True},
                             {"complete": True, "uuid": "NEW"},
                         ]) as upload,
            patch.object(mgmt_uploads, "SmartDocument") as MockDoc,
            patch.object(mgmt_uploads.audit_service, "log_event", new_callable=AsyncMock),
        ):
            MockDoc.find_one = AsyncMock(return_value=None)
            [stored] = await mgmt_uploads.store_uploads(
                [_File("budget.pdf")], api_key=_api_key(), user=_user(), settings=_settings(),
            )
        assert stored.uuid == "NEW"
        renamed = upload.call_args_list[1].kwargs["filename"]
        assert renamed.startswith("budget-") and renamed.endswith(".pdf")

    async def test_same_name_same_bytes_reuses_the_document(self):
        with (
            patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock),
            patch.object(mgmt_uploads, "ensure_upload_folder", new_callable=AsyncMock,
                         return_value="F1"),
            patch.object(mgmt_uploads.file_service, "upload_document_bytes", new_callable=AsyncMock,
                         return_value={"complete": True, "exists": True, "uuid": "OLD",
                                       "changed": False}) as upload,
            patch.object(mgmt_uploads, "SmartDocument") as MockDoc,
            patch.object(mgmt_uploads.audit_service, "log_event", new_callable=AsyncMock),
        ):
            MockDoc.find_one = AsyncMock(return_value=_doc(raw_text="read already"))
            [stored] = await mgmt_uploads.store_uploads(
                [_File("budget.pdf")], api_key=_api_key(), user=_user(), settings=_settings(),
            )
        assert stored.uuid == "OLD" and stored.reused
        assert upload.await_count == 1

    @pytest.mark.parametrize("state", [
        {"task_status": "error", "error_message": "OCR service unavailable"},
        {"processing": False, "raw_text": "", "task_status": "complete"},
    ])
    async def test_same_file_whose_reading_failed_is_stored_afresh(self, state):
        """A resend after an OCR outage must not reuse the failed copy."""
        with (
            patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock),
            patch.object(mgmt_uploads, "ensure_upload_folder", new_callable=AsyncMock,
                         return_value="F1"),
            patch.object(mgmt_uploads.file_service, "upload_document_bytes", new_callable=AsyncMock,
                         side_effect=[
                             {"complete": True, "exists": True, "uuid": "OLD", "changed": False},
                             {"complete": True, "uuid": "NEW"},
                         ]) as upload,
            patch.object(mgmt_uploads, "SmartDocument") as MockDoc,
            patch.object(mgmt_uploads.audit_service, "log_event", new_callable=AsyncMock),
        ):
            MockDoc.find_one = AsyncMock(return_value=_doc(**state))
            [stored] = await mgmt_uploads.store_uploads(
                [_File("budget.pdf")], api_key=_api_key(), user=_user(), settings=_settings(),
            )
        assert stored.uuid == "NEW" and not stored.reused
        assert upload.call_args_list[1].kwargs["filename"].startswith("budget-")

    async def test_same_file_with_text_but_failed_ingestion_is_reused(self):
        with (
            patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock),
            patch.object(mgmt_uploads, "ensure_upload_folder", new_callable=AsyncMock,
                         return_value="F1"),
            patch.object(mgmt_uploads.file_service, "upload_document_bytes", new_callable=AsyncMock,
                         return_value={"complete": True, "exists": True, "uuid": "OLD",
                                       "changed": False}) as upload,
            patch.object(mgmt_uploads, "SmartDocument") as MockDoc,
            patch.object(mgmt_uploads.audit_service, "log_event", new_callable=AsyncMock),
        ):
            MockDoc.find_one = AsyncMock(return_value=_doc(
                raw_text="read fine", processing=False, task_status="error",
                error_message="Semantic ingestion failed"))
            [stored] = await mgmt_uploads.store_uploads(
                [_File("budget.pdf")], api_key=_api_key(), user=_user(), settings=_settings(),
            )
        assert stored.uuid == "OLD" and stored.reused and upload.await_count == 1

    async def test_each_stored_file_is_audited_even_if_a_later_one_fails(self):
        with (
            patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock),
            patch.object(mgmt_uploads, "release_volume", new_callable=AsyncMock),
            patch.object(mgmt_uploads, "ensure_upload_folder", new_callable=AsyncMock,
                         return_value="F1"),
            patch.object(mgmt_uploads.file_service, "upload_document_bytes", new_callable=AsyncMock,
                         side_effect=[{"complete": True, "uuid": "D1"},
                                      {"complete": True, "uuid": "D2"},
                                      ValueError("File content does not match its extension.")]),
            patch.object(mgmt_uploads, "SmartDocument") as MockDoc,
            patch.object(mgmt_uploads.audit_service, "log_event", new_callable=AsyncMock) as audit,
        ):
            MockDoc.find_one = AsyncMock(return_value=None)
            with pytest.raises(UploadError):
                await mgmt_uploads.store_uploads(
                    [_File("a.pdf"), _File("b.pdf"), _File("c.pdf")],
                    api_key=_api_key(), user=_user(), settings=_settings(),
                )
        assert [c.kwargs["resource_id"] for c in audit.call_args_list] == ["D1", "D2"]
        first = audit.call_args_list[0].kwargs
        assert first["action"] == "mgmt.documents:upload"
        assert first["actor_type"] == "api_key"
        assert first["detail"]["filename"] == "a.pdf" and first["detail"]["folder_uuid"] == "F1"

    async def test_same_file_still_being_read_is_reused(self):
        with (
            patch.object(mgmt_uploads, "reserve_volume", new_callable=AsyncMock),
            patch.object(mgmt_uploads, "ensure_upload_folder", new_callable=AsyncMock,
                         return_value="F1"),
            patch.object(mgmt_uploads.file_service, "upload_document_bytes", new_callable=AsyncMock,
                         return_value={"complete": True, "exists": True, "uuid": "OLD",
                                       "changed": False}) as upload,
            patch.object(mgmt_uploads, "SmartDocument") as MockDoc,
            patch.object(mgmt_uploads.audit_service, "log_event", new_callable=AsyncMock),
        ):
            MockDoc.find_one = AsyncMock(return_value=_doc(processing=True, task_status="ocr"))
            [stored] = await mgmt_uploads.store_uploads(
                [_File("budget.pdf")], api_key=_api_key(), user=_user(), settings=_settings(),
            )
        assert stored.uuid == "OLD" and upload.await_count == 1


class TestBytesEntryPoint:
    """The mgmt path hands upload_document its bytes: no base64 round trip,
    same checks, the content check off the event loop."""

    async def _upload(self, data, filename="a.pdf", existing=None):
        from app.services import file_service as fs

        storage = MagicMock()
        storage.write = AsyncMock()
        storage.read = AsyncMock(return_value=b"stored bytes")
        storage.public_path = MagicMock(return_value="/tmp/x.pdf")
        doc = MagicMock()
        doc.insert = AsyncMock()
        doc.save = AsyncMock()
        with (
            patch.object(fs, "SmartDocument") as MockDoc,
            patch("app.services.storage.get_storage", return_value=storage),
            patch("app.tasks.upload_tasks.dispatch_upload_tasks", return_value="t"),
            patch.object(fs.base64, "b64decode", side_effect=AssertionError("decoded")),
            patch.object(fs.asyncio, "to_thread", wraps=fs.asyncio.to_thread) as to_thread,
        ):
            MockDoc.find_one = AsyncMock(return_value=existing)
            MockDoc.return_value = doc
            result = await fs.upload_document_bytes(
                data=data, filename=filename, raw_extension=filename.rsplit(".", 1)[-1],
                user=_user(), settings=_settings(),
            )
        return result, storage, to_thread

    async def test_stores_the_bytes_without_base64(self):
        result, storage, to_thread = await self._upload(b"%PDF-1.4 body")
        assert result["complete"] and "uuid" in result
        assert storage.write.call_args.args[1] == b"%PDF-1.4 body"
        assert any(c.args[0].__name__ == "is_valid_file_content" for c in to_thread.call_args_list)

    async def test_same_checks_as_the_in_app_upload(self):
        with pytest.raises(ValueError, match="does not match its extension"):
            await self._upload(b"not a pdf")
        with pytest.raises(ValueError, match="File too large: 2.0MB"):
            await self._upload(b"%PDF" + b"x" * (2 * 1024 * 1024 - 4))

    async def test_compares_with_the_stored_copy_from_bytes(self):
        existing = MagicMock(uuid="OLD", path="p/old.pdf", downloadpath=None)
        result, _, _ = await self._upload(b"stored bytes", existing=existing)
        assert result == {"complete": True, "exists": True, "uuid": "OLD", "changed": False}

    async def test_in_app_base64_path_still_decodes(self):
        import base64

        from app.services import file_service as fs

        existing = MagicMock(uuid="OLD", path="p/old.pdf", downloadpath=None)
        storage = MagicMock()
        storage.read = AsyncMock(return_value=b"stored bytes")
        with (
            patch.object(fs, "SmartDocument") as MockDoc,
            patch("app.services.storage.get_storage", return_value=storage),
        ):
            MockDoc.find_one = AsyncMock(return_value=existing)
            result = await fs.upload_document(
                blob=base64.b64encode(b"other bytes").decode(), filename="a.pdf",
                raw_extension="pdf", user=_user(), settings=_settings(),
            )
            assert result["changed"] is True
            with pytest.raises(ValueError, match="Invalid base64"):
                await fs.upload_document(
                    blob="@@not base64@@", filename="a.pdf", raw_extension="pdf",
                    user=_user(), settings=_settings(),
                )


def test_check_upload_allowed_is_what_upload_document_applies():
    from app.services.file_service import check_upload_allowed

    s = _settings()
    check_upload_allowed("a.pdf", "pdf", 1024, s)
    with pytest.raises(ValueError, match="not allowed"):
        check_upload_allowed("a.exe", "exe", 10, s)
    with pytest.raises(ValueError, match="File too large: estimated"):
        check_upload_allowed("a.pdf", "pdf", 2 * 1024 * 1024, s, estimated=True)


# ---------------------------------------------------------------------------
# Per-key limits by volume
# ---------------------------------------------------------------------------

@asynccontextmanager
async def _no_lock(_key):
    yield


class TestVolumeLimits:
    async def _reserve(self, *, used_files, used_bytes, files=1, nbytes=10):
        record = MagicMock()
        record.insert = AsyncMock()
        oldest = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=10)
        with (
            patch.object(mgmt_uploads, "_upload_lock", _no_lock),
            patch.object(mgmt_uploads, "ApiUploadUsage", return_value=record),
            patch.object(mgmt_uploads, "_window_usage", new_callable=AsyncMock,
                         return_value=(used_files, used_bytes, oldest)),
        ):
            try:
                await mgmt_uploads.reserve_volume(_api_key(), files, nbytes, _settings())
                return record, None
            except UploadError as e:
                return record, e

    async def test_within_limits_records_the_request(self):
        record, err = await self._reserve(used_files=4, used_bytes=1000)
        assert err is None
        record.insert.assert_awaited_once()

    async def test_too_many_files_this_hour(self):
        record, err = await self._reserve(used_files=5, used_bytes=1000)
        assert err is not None and err.status_code == 429
        assert "too many files" in err.detail
        record.insert.assert_not_called()  # a refused request is not counted
        assert 0 < int(err.headers["Retry-After"]) <= 3600

    async def test_too_many_bytes_this_hour(self):
        record, err = await self._reserve(used_files=1, used_bytes=2 * 1024 * 1024 - 5)
        assert err is not None and err.status_code == 429
        assert "too much data" in err.detail
        record.insert.assert_not_called()

    async def test_lock_busy_is_a_429_with_retry_after(self):
        coll = MagicMock()
        coll.update_one = AsyncMock(return_value=MagicMock(modified_count=0))
        with (
            patch.object(mgmt_uploads.ApiKey, "get_motor_collection", return_value=coll),
            patch.object(mgmt_uploads, "_LOCK_WAIT_SECONDS", 0.1),
        ):
            with pytest.raises(UploadError) as err:
                async with mgmt_uploads._upload_lock(_api_key()):
                    pass
        assert err.value.status_code == 429 and err.value.headers["Retry-After"] == "1"

    async def test_lock_is_released(self):
        coll = MagicMock()
        coll.update_one = AsyncMock(return_value=MagicMock(modified_count=1))
        with patch.object(mgmt_uploads.ApiKey, "get_motor_collection", return_value=coll):
            async with mgmt_uploads._upload_lock(_api_key()):
                pass
        release = coll.update_one.call_args_list[-1].args
        assert release[1] == {"$set": {"upload_lock_until": None}}
        assert "upload_lock_until" in release[0]  # only the holder's own lock

    async def test_request_bigger_than_an_hours_files_is_413_not_429(self):
        record, err = await self._reserve(used_files=0, used_bytes=0, files=6)
        assert err is not None and err.status_code == 413
        assert err.headers is None  # no Retry-After: waiting won't help
        assert "larger than this API key may upload in an hour" in err.detail

    async def test_request_bigger_than_an_hours_bytes_is_413(self):
        record, err = await self._reserve(used_files=0, used_bytes=0, nbytes=3 * 1024 * 1024)
        assert err is not None and err.status_code == 413
        record.insert.assert_not_called()

    async def _hold(self, declared, *, used_files=0, used_bytes=0):
        record = MagicMock()
        record.insert = AsyncMock()
        with (
            patch.object(mgmt_uploads, "_upload_lock", _no_lock),
            patch.object(mgmt_uploads, "ApiUploadUsage", return_value=record),
            patch.object(mgmt_uploads, "_window_usage", new_callable=AsyncMock,
                         return_value=(used_files, used_bytes, None)) as usage,
        ):
            try:
                held = await mgmt_uploads.reserve_request(_api_key(), declared, _settings())
                return held, None, record, usage
            except UploadError as e:
                return None, e, record, usage

    async def test_request_bigger_than_its_files_could_be_is_413_unread(self):
        # 3 files of 1 MB each, plus the JSON field and framing allowance.
        too_big = mgmt_uploads.max_request_bytes(_settings(mgmt_upload_max_mb_per_hour=100)) + 1
        _, err, record, usage = await self._hold(too_big)
        assert err.status_code == 413
        assert "at most 3 files of 1 MB each" in err.detail
        usage.assert_not_called()
        record.insert.assert_not_called()

    async def test_declared_size_over_an_hours_allowance_is_413(self):
        _, err, record, _ = await self._hold(3 * 1024 * 1024)
        assert err.status_code == 413
        record.insert.assert_not_called()

    async def test_declared_size_that_cannot_fit_is_429(self):
        _, err, record, _ = await self._hold(1024 * 1024 + 1, used_bytes=1024 * 1024)
        assert err.status_code == 429
        record.insert.assert_not_called()

    async def test_key_at_its_hourly_file_allowance_is_429_before_reading(self):
        _, err, record, _ = await self._hold(1024, used_files=5)  # 5 files an hour
        assert err.status_code == 429
        assert "too many files" in err.detail
        assert int(err.headers["Retry-After"]) >= 1
        record.insert.assert_not_called()

    async def test_fitting_declared_size_is_held_before_the_body_is_read(self):
        held, err, record, _ = await self._hold(1024)
        assert err is None
        record.insert.assert_awaited_once()
        assert held.record is record and not held.settled

    async def test_settle_replaces_the_held_size_with_the_files(self):
        record = MagicMock(id="R1", files=0, bytes=900)
        record.save = AsyncMock()
        held = mgmt_uploads.UploadReservation(api_key=_api_key(), record=record)
        with (
            patch.object(mgmt_uploads, "_upload_lock", _no_lock),
            patch.object(mgmt_uploads, "_window_usage", new_callable=AsyncMock,
                         return_value=(1, 100, None)) as usage,
        ):
            await mgmt_uploads.settle_reservation(held, 2, 700, _settings())
        assert usage.await_args.kwargs["exclude_id"] == "R1"  # not counted twice
        assert (record.files, record.bytes) == (2, 700)
        record.save.assert_awaited_once()

    async def test_settle_over_the_file_limit_releases_and_429s(self):
        record = MagicMock(id="R1")
        held = mgmt_uploads.UploadReservation(api_key=_api_key(), record=record)
        with (
            patch.object(mgmt_uploads, "_upload_lock", _no_lock),
            patch.object(mgmt_uploads, "_window_usage", new_callable=AsyncMock,
                         return_value=(5, 100, None)),
            patch.object(mgmt_uploads, "release_volume", new_callable=AsyncMock) as release,
        ):
            with pytest.raises(UploadError) as err:
                await mgmt_uploads.settle_reservation(held, 1, 10, _settings())
        assert err.value.status_code == 429
        release.assert_awaited_once_with(record)
        assert held.settled

    async def test_release_is_idempotent(self):
        record = MagicMock()
        held = mgmt_uploads.UploadReservation(api_key=_api_key(), record=record)
        with patch.object(mgmt_uploads, "release_volume", new_callable=AsyncMock) as release:
            await mgmt_uploads.release_reservation(held)
            await mgmt_uploads.release_reservation(held)
            await mgmt_uploads.release_reservation(None)
        release.assert_awaited_once_with(record)


# ---------------------------------------------------------------------------
# The key's folder: issuer's personal space, one per key
# ---------------------------------------------------------------------------

class TestUploadFolder:
    async def test_existing_folder_is_reused_without_creating(self):
        folder = MagicMock(user_id="admin-user", team_id=None)
        with (
            patch.object(mgmt_uploads, "SmartFolder") as MockFolder,
            patch.object(mgmt_uploads.ApiKey, "get", new_callable=AsyncMock,
                         return_value=MagicMock(upload_folder_uuid="F1")),
        ):
            MockFolder.find_one = AsyncMock(return_value=folder)
            got = await mgmt_uploads.ensure_upload_folder(_api_key(folder="F1"), _user())
        assert got == "F1"
        MockFolder.assert_not_called()  # no new folder built

    async def test_reads_the_folder_fresh_not_from_the_requests_copy(self):
        """Another request set the folder after this request loaded the key."""
        folder = MagicMock(user_id="admin-user", team_id=None)
        with (
            patch.object(mgmt_uploads, "SmartFolder") as MockFolder,
            patch.object(mgmt_uploads.ApiKey, "get", new_callable=AsyncMock,
                         return_value=MagicMock(upload_folder_uuid="SET-ELSEWHERE")),
        ):
            MockFolder.find_one = AsyncMock(return_value=folder)
            got = await mgmt_uploads.ensure_upload_folder(_api_key(folder=None), _user())
        assert got == "SET-ELSEWHERE"
        MockFolder.assert_not_called()

    async def test_first_upload_creates_it_in_the_issuers_personal_space(self):
        created = MagicMock(uuid="NEWF")
        created.insert = AsyncMock()
        coll = MagicMock()
        coll.update_one = AsyncMock(return_value=MagicMock(modified_count=1))
        key = _api_key()
        with (
            patch.object(mgmt_uploads, "SmartFolder", return_value=created) as MockFolder,
            patch.object(mgmt_uploads.ApiKey, "get_motor_collection", return_value=coll),
            patch.object(mgmt_uploads.ApiKey, "get", new_callable=AsyncMock,
                         return_value=MagicMock(upload_folder_uuid=None)),
        ):
            got = await mgmt_uploads.ensure_upload_folder(key, _user())
        assert got == "NEWF"
        kwargs = MockFolder.call_args.kwargs
        assert kwargs["user_id"] == "admin-user"
        assert kwargs["team_id"] is None
        assert kwargs["parent_id"] == "0"
        assert kwargs["title"] == "API uploads (test-key)"
        # Claimed only if the key still had no folder.
        assert coll.update_one.call_args.args[0]["upload_folder_uuid"] is None
        assert key.upload_folder_uuid == "NEWF"

    async def test_folder_moved_to_a_team_is_replaced(self):
        moved = MagicMock(user_id=None, team_id="T1")
        created = MagicMock(uuid="NEWF")
        created.insert = AsyncMock()
        coll = MagicMock()
        coll.update_one = AsyncMock(return_value=MagicMock(modified_count=1))
        with (
            patch.object(mgmt_uploads, "SmartFolder", return_value=created) as MockFolder,
            patch.object(mgmt_uploads.ApiKey, "get_motor_collection", return_value=coll),
            patch.object(mgmt_uploads.ApiKey, "get", new_callable=AsyncMock,
                         return_value=MagicMock(upload_folder_uuid="OLDF")),
        ):
            MockFolder.find_one = AsyncMock(return_value=moved)
            got = await mgmt_uploads.ensure_upload_folder(_api_key(folder="OLDF"), _user())
        assert got == "NEWF"
        assert coll.update_one.call_args.args[0]["upload_folder_uuid"] == "OLDF"

    async def test_losing_a_race_uses_the_winners_folder(self):
        mine = MagicMock(uuid="MINE")
        mine.insert = AsyncMock()
        mine.delete = AsyncMock()
        winner_folder = MagicMock(user_id="admin-user", team_id=None)
        coll = MagicMock()
        coll.update_one = AsyncMock(return_value=MagicMock(modified_count=0))
        with (
            patch.object(mgmt_uploads, "SmartFolder", return_value=mine) as MockFolder,
            patch.object(mgmt_uploads.ApiKey, "get_motor_collection", return_value=coll),
            patch.object(mgmt_uploads.ApiKey, "get", new_callable=AsyncMock,
                         side_effect=[MagicMock(upload_folder_uuid=None),
                                      MagicMock(upload_folder_uuid="WIN")]),
        ):
            MockFolder.find_one = AsyncMock(return_value=winner_folder)
            got = await mgmt_uploads.ensure_upload_folder(_api_key(), _user())
        assert got == "WIN"
        mine.delete.assert_awaited_once()


# ---------------------------------------------------------------------------
# Waiting for extraction, then starting
# ---------------------------------------------------------------------------

class _FakeDB:
    def __init__(self, docs, *, run_status="queued", step=mgmt_uploads.WAIT_STEP_NAME, kb_status=None):
        self.smart_document = MagicMock()
        self.smart_document.find_one = lambda q, *_: docs.get(q["uuid"])
        self.workflow_result = MagicMock()
        self.workflow_result.find_one = MagicMock(
            return_value={"status": run_status, "current_step_name": step, "workflow": None},
        )
        self.knowledge_query = MagicMock()
        self.knowledge_query.find_one = MagicMock(return_value={"status": kb_status})
        self.activity_event = MagicMock()
        self.workflow = MagicMock()
        self.workflow.find_one = MagicMock(return_value={})


def _run_waiter(db, *, kind="workflow", deadline=None, retries=0, uuids=("D1",)):
    from app.tasks import mgmt_upload_tasks as t

    record_id = "507f1f77bcf86cd799439012" if kind == "workflow" else "q-1"
    dispatch = {"name": "tasks.workflow_next.execution", "kwargs": {"x": 1},
                "task_id": "exec-1", "queue": "workflows"}
    task = t.await_uploaded_documents
    with (
        patch.object(t, "_get_db", return_value=db),
        patch.object(t, "celery_app") as mock_celery,
        patch("app.services.failure_notifications.notify_workflow_failed"),
        patch.object(task, "retry", side_effect=Retry("retry")) as mock_retry,
    ):
        task.push_request(retries=retries)
        try:
            out = task.run(
                kind=kind, record_id=record_id, document_uuids=list(uuids),
                deadline=deadline if deadline is not None else time.time() + 600,
                dispatch=dispatch, wait_minutes=75, activity_id=None,
            )
        except Retry:
            out = "retry"
        finally:
            task.pop_request()
    return out, mock_celery, mock_retry


class TestWaiter:
    def test_starts_the_run_once_text_is_in(self):
        db = _FakeDB({"D1": {"raw_text": "hello", "processing": False, "title": "a.pdf"}})
        out, celery, _ = _run_waiter(db)
        assert out == {"status": "dispatched"}
        celery.send_task.assert_called_once_with(
            "tasks.workflow_next.execution", kwargs={"x": 1, "upload_dispatch_token": ANY},
            queue="workflows", task_id="exec-1",
        )
        # Claims the record (out of waiting, with a token) before dispatching,
        # then marks the dispatch sent under that token.
        claim, sent = [c.args for c in db.workflow_result.update_one.call_args_list]
        assert claim[0]["current_step_name"] == mgmt_uploads.WAIT_STEP_NAME
        assert claim[1]["$set"]["current_step_name"] is None
        token = claim[1]["$set"]["upload_dispatch"]["token"]
        assert sent[0]["upload_dispatch.token"] == token
        assert "upload_dispatch.sent_at" in sent[1]["$set"]

    def test_checks_again_while_still_reading(self):
        db = _FakeDB({"D1": {"raw_text": "", "processing": True, "title": "a.pdf"}})
        out, celery, retry = _run_waiter(db, retries=2)
        assert out == "retry"
        assert retry.call_args.kwargs["countdown"] == 15
        celery.send_task.assert_not_called()

    def test_extraction_failure_fails_the_run_with_the_reason(self):
        db = _FakeDB({"D1": {"raw_text": "", "processing": False, "title": "scan.pdf",
                             "task_status": "error", "error_message": "No text layer and OCR is off"}})
        out, celery, _ = _run_waiter(db)
        assert out == {"status": "failed"}
        celery.send_task.assert_not_called()
        first = db.workflow_result.update_one.call_args_list[0].args[1]["$set"]
        assert first["status"] == "error"
        assert "scan.pdf" in first["error"] and "No text layer" in first["error"]
        assert first["error_payload"]["code"] == "uploaded_documents_unreadable"

    def test_deleted_file_fails_the_run(self):
        out, celery, _ = _run_waiter(_FakeDB({}))
        assert out == {"status": "failed"}
        celery.send_task.assert_not_called()

    def test_deadline_fails_instead_of_hanging(self):
        db = _FakeDB({"D1": {"raw_text": "", "processing": True, "title": "big.pdf"}})
        out, celery, retry = _run_waiter(db, deadline=time.time() - 1)
        assert out == {"status": "failed"}
        retry.assert_not_called()
        first = db.workflow_result.update_one.call_args_list[0].args[1]["$set"]
        assert "did not finish within 75 minutes" in first["error"]
        assert first["error_payload"]["code"] == "uploaded_documents_timeout"

    def test_cancelled_run_is_left_alone(self):
        db = _FakeDB({"D1": {"raw_text": "x", "processing": False}}, run_status="canceled")
        out, celery, _ = _run_waiter(db)
        assert out == {"status": "skipped"}
        celery.send_task.assert_not_called()

    def test_kb_query_moves_to_queued_and_starts(self):
        db = _FakeDB({"D1": {"raw_text": "hello", "processing": False}},
                     kb_status=mgmt_uploads.WAITING_STATUS)
        out, celery, _ = _run_waiter(db, kind="kb_query")
        assert out == {"status": "dispatched"}
        filt, update = db.knowledge_query.update_one.call_args_list[0].args
        assert filt["status"] == mgmt_uploads.WAITING_STATUS
        assert update["$set"]["status"] == "queued"
        assert update["$set"]["upload_dispatch"]["token"]

    def test_kb_query_failure_is_recorded(self):
        db = _FakeDB({"D1": {"raw_text": "", "processing": False, "task_status": "error",
                             "title": "x.pdf"}}, kb_status=mgmt_uploads.WAITING_STATUS)
        out, _, _ = _run_waiter(db, kind="kb_query")
        assert out == {"status": "failed"}
        update = db.knowledge_query.update_one.call_args.args[1]["$set"]
        assert update["status"] == "failed" and "x.pdf" in update["error"]

    def test_unexpected_error_fails_rather_than_hangs(self):
        db = _FakeDB({})
        db.smart_document.find_one = MagicMock(side_effect=KeyError("boom"))
        out, celery, _ = _run_waiter(db)
        assert out == {"status": "failed"}
        celery.send_task.assert_not_called()


def _claimed_row(age_seconds, *, sent=False, attempts=0, status="queued"):
    claimed_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=age_seconds)
    claim = {"token": "OLD", "claimed_at": claimed_at}
    if sent:
        claim["sent_at"] = claimed_at
    return {"status": status, "current_step_name": None, "upload_dispatch": claim,
            "delivery_attempts": attempts}


class TestClaimLease:
    """A delivery that claimed the run and died before saying it was sent."""

    def test_fresh_claim_is_left_to_its_holder(self):
        db = _FakeDB({"D1": {"raw_text": "x"}})
        db.workflow_result.find_one = MagicMock(return_value=_claimed_row(30))
        out, celery, retry = _run_waiter(db)
        assert out == "retry"
        assert 85 <= retry.call_args.kwargs["countdown"] <= 92  # until the lease ends
        celery.send_task.assert_not_called()

    def test_stale_unsent_claim_is_taken_over_and_dispatched(self):
        db = _FakeDB({"D1": {"raw_text": "x"}})
        db.workflow_result.find_one = MagicMock(return_value=_claimed_row(600))
        out, celery, _ = _run_waiter(db)
        assert out == {"status": "dispatched"}
        celery.send_task.assert_called_once()
        reclaim = db.workflow_result.update_one.call_args_list[0].args
        assert reclaim[0]["upload_dispatch.token"] == "OLD"  # guarded on the dead claim
        assert reclaim[1]["$set"]["upload_dispatch"]["token"] != "OLD"

    def test_stale_claim_taken_by_someone_else_meanwhile(self):
        db = _FakeDB({"D1": {"raw_text": "x"}})
        db.workflow_result.find_one = MagicMock(return_value=_claimed_row(600))
        db.workflow_result.update_one = MagicMock(return_value=MagicMock(matched_count=0))
        out, celery, _ = _run_waiter(db)
        assert out == {"status": "skipped"}
        celery.send_task.assert_not_called()

    @pytest.mark.parametrize("row", [
        _claimed_row(600, sent=True),        # on the broker: its to deliver
        _claimed_row(600, attempts=1),       # the run's task already began
        _claimed_row(600, status="running"),
        _claimed_row(600, status="canceled"),
    ])
    def test_sent_or_started_claim_is_never_sent_again(self, row):
        db = _FakeDB({"D1": {"raw_text": "x"}})
        db.workflow_result.find_one = MagicMock(return_value=row)
        out, celery, _ = _run_waiter(db)
        assert out == {"status": "skipped"}
        celery.send_task.assert_not_called()

    def test_kb_query_started_marker_stops_a_resend(self):
        db = _FakeDB({"D1": {"raw_text": "x"}})
        row = _claimed_row(600)
        row["started_at"] = datetime.datetime.now(datetime.timezone.utc)
        db.knowledge_query.find_one = MagicMock(return_value=row)
        out, celery, _ = _run_waiter(db, kind="kb_query")
        assert out == {"status": "skipped"}
        celery.send_task.assert_not_called()


class TestTakeoverGuard:
    """Taking over a stale claim re-checks, in the write, that it is still
    dead: a worker may have picked the task up since the read."""

    def test_workflow_takeover_filter(self):
        from app.tasks import mgmt_upload_tasks as t

        db = MagicMock()
        db.workflow_result.update_one = MagicMock(return_value=MagicMock(matched_count=1))
        assert t._claim(db, "workflow", "507f1f77bcf86cd799439012", from_token="OLD")
        filt = db.workflow_result.update_one.call_args.args[0]
        assert filt["upload_dispatch.token"] == "OLD"
        assert filt["upload_dispatch.sent_at"] is None
        assert filt["delivery_attempts"] == {"$in": [0, None]}
        assert filt["status"] == "queued"

    def test_kb_takeover_filter(self):
        from app.tasks import mgmt_upload_tasks as t

        db = MagicMock()
        db.knowledge_query.update_one = MagicMock(return_value=MagicMock(matched_count=1))
        assert t._claim(db, "kb_query", "q-1", from_token="OLD")
        filt = db.knowledge_query.update_one.call_args.args[0]
        assert filt["upload_dispatch.sent_at"] is None
        assert filt["started_at"] is None
        assert filt["attempts"] == {"$in": [0, None]}

    def test_picked_up_between_read_and_write_is_not_sent(self):
        """The read saw a dead claim; the guarded write no longer matches."""
        db = _FakeDB({"D1": {"raw_text": "x"}})
        db.workflow_result.find_one = MagicMock(return_value=_claimed_row(600))
        db.workflow_result.update_one = MagicMock(return_value=MagicMock(matched_count=0))
        out, celery, _ = _run_waiter(db)
        assert out == {"status": "skipped"}
        celery.send_task.assert_not_called()


class TestDocumentTextState:
    @pytest.mark.parametrize(("doc", "state"), [
        ({"raw_text": "t", "processing": False, "task_status": "complete"}, "ready"),
        # Ingestion (ChromaDB) failed after the text was read: still usable.
        ({"raw_text": "t", "processing": False, "task_status": "error",
          "error_message": "Semantic ingestion failed"}, "ready"),
        ({"raw_text": "", "processing": False, "task_status": "error"}, "failed"),
        ({"raw_text": "", "processing": True, "task_status": "extracting"}, "reading"),
        ({"raw_text": "", "processing": False, "task_status": "readying"}, "reading"),
        ({"raw_text": "", "processing": False, "task_status": "complete"}, "failed"),
        ({"raw_text": "t", "soft_deleted": True}, "failed"),
    ])
    def test_states(self, doc, state):
        assert mgmt_uploads.document_text_state(doc) == state

    def test_waiter_starts_on_text_whose_ingestion_failed(self):
        db = _FakeDB({"D1": {"raw_text": "the text", "processing": False, "title": "a.pdf",
                             "task_status": "error", "error_message": "Semantic ingestion failed"}})
        out, celery, _ = _run_waiter(db)
        assert out == {"status": "dispatched"}
        celery.send_task.assert_called_once()


class TestWaiterRobustness:
    def test_transient_db_error_checks_again(self):
        from pymongo.errors import AutoReconnect

        db = _FakeDB({})
        db.smart_document.find_one = MagicMock(side_effect=AutoReconnect("primary stepped down"))
        out, celery, retry = _run_waiter(db, retries=1)
        assert out == "retry"
        assert retry.call_args.kwargs["countdown"] == 10
        db.workflow_result.update_one.assert_not_called()  # not failed

    def test_broker_refusing_the_dispatch_checks_again_with_the_run_still_waiting(self):
        from kombu.exceptions import OperationalError

        db = _FakeDB({"D1": {"raw_text": "hello", "processing": False}})
        from app.tasks import mgmt_upload_tasks as t

        task = t.await_uploaded_documents
        with (
            patch.object(t, "_get_db", return_value=db),
            patch.object(t, "celery_app") as celery,
            patch.object(task, "retry", side_effect=Retry("retry")) as retry,
        ):
            celery.send_task.side_effect = OperationalError("redis down")
            task.push_request(retries=0)
            try:
                with pytest.raises(Retry):
                    task.run(kind="workflow", record_id="507f1f77bcf86cd799439012",
                             document_uuids=["D1"], deadline=time.time() + 600,
                             dispatch={"name": "n", "kwargs": {}, "task_id": "t", "queue": "q"})
            finally:
                task.pop_request()
        retry.assert_called_once()
        # Claimed, then put back to waiting for the next check.
        claim, unclaim = [c.args for c in db.workflow_result.update_one.call_args_list]
        assert claim[0]["current_step_name"] == mgmt_uploads.WAIT_STEP_NAME
        token = claim[1]["$set"]["upload_dispatch"]["token"]
        assert unclaim[0]["upload_dispatch.token"] == token  # only its own claim
        assert unclaim[1]["$set"]["current_step_name"] == mgmt_uploads.WAIT_STEP_NAME
        assert unclaim[1]["$unset"] == {"upload_dispatch": ""}

    def test_redelivery_after_the_claim_does_not_dispatch_again(self):
        """acks_late redelivers when a worker dies after claiming: the record,
        no longer waiting, stops the second copy."""
        db = _FakeDB({"D1": {"raw_text": "hello", "processing": False}})
        # Still looks waiting to the first read, but another delivery won the claim.
        db.workflow_result.update_one = MagicMock(return_value=MagicMock(matched_count=0))
        out, celery, _ = _run_waiter(db)
        assert out == {"status": "skipped"}
        celery.send_task.assert_not_called()

    def test_transient_error_past_the_deadline_fails(self):
        from pymongo.errors import AutoReconnect

        db = _FakeDB({})
        db.smart_document.find_one = MagicMock(side_effect=AutoReconnect("down"))
        out, celery, retry = _run_waiter(db, deadline=time.time() - 1)
        assert out == {"status": "failed"}
        retry.assert_not_called()

    def test_run_cancelled_meanwhile_keeps_canceled_and_rings_no_bell(self):
        from app.tasks import mgmt_upload_tasks as t

        db = _FakeDB({"D1": {"raw_text": "", "processing": False, "task_status": "error",
                             "title": "scan.pdf"}})
        db.workflow_result.update_one = MagicMock(return_value=MagicMock(matched_count=0))
        with patch("app.tasks.workflow_tasks._mark_workflow_failed") as mark:
            failed = t._fail(db, "workflow", "507f1f77bcf86cd799439012", "A1", "msg", "code", [])
        assert failed is False
        mark.assert_not_called()
        filt = db.workflow_result.update_one.call_args.args[0]
        assert filt["status"] == "queued" and filt["current_step_name"] == mgmt_uploads.WAIT_STEP_NAME

    def test_kb_failure_write_is_conditional(self):
        from app.tasks import mgmt_upload_tasks as t

        db = _FakeDB({})
        db.knowledge_query.update_one = MagicMock(return_value=MagicMock(matched_count=0))
        assert t._fail(db, "kb_query", "q-1", None, "msg", "code", []) is False
        assert db.knowledge_query.update_one.call_args.args[0] == {
            "uuid": "q-1", "status": mgmt_uploads.WAITING_STATUS,
        }


def test_dispatch_after_extraction_queues_the_waiter():
    with patch.object(mgmt_uploads, "celery_app") as mock_celery:
        mgmt_uploads.dispatch_after_extraction(
            kind="workflow", record_id="R1", document_uuids=["D1"],
            task_name="tasks.workflow_next.execution", task_kwargs={"a": 1},
            task_id="exec-1", queue="workflows", activity_id="A1",
            settings=_settings(mgmt_upload_extraction_wait_minutes=10),
        )
    name = mock_celery.send_task.call_args.args[0]
    kwargs = mock_celery.send_task.call_args.kwargs["kwargs"]
    assert name == mgmt_uploads.AWAIT_TASK
    assert kwargs["dispatch"]["task_id"] == "exec-1"
    assert 590 < kwargs["deadline"] - time.time() <= 600


class TestServicesDeferTheStart:
    async def test_run_workflow_waits_for_uploaded_documents(self):
        from app.services import workflow_service as svc

        wf = MagicMock(id="WF", steps=[1, 2], input_config=None)
        result = MagicMock(id="R1")
        result.insert = AsyncMock()
        with (
            patch.object(svc, "get_authorized_workflow", new_callable=AsyncMock, return_value=wf),
            patch.object(svc, "get_team_access_context", new_callable=AsyncMock),
            patch.object(svc, "get_authorized_document", new_callable=AsyncMock,
                         side_effect=lambda u, *a, **k: MagicMock(uuid=u)),
            patch.object(svc, "workflow_has_executable_steps", new_callable=AsyncMock,
                         return_value=True),
            patch.object(svc, "WorkflowResult", return_value=result),
            patch.object(svc, "celery_app") as mock_celery,
            patch("app.services.mgmt_uploads.dispatch_after_extraction") as mock_wait,
        ):
            await svc.run_workflow(
                "WF", ["OLD", "UP"], "admin-user", "m", activity_id="A1", user=_user(),
                await_document_uuids=["UP"],
            )
        mock_celery.send_task.assert_not_called()
        kw = mock_wait.call_args.kwargs
        assert kw["document_uuids"] == ["UP"]  # only the uploaded file is awaited
        assert kw["task_name"] == "tasks.workflow_next.execution"
        assert kw["task_kwargs"]["trigger_step_data"] == {"doc_uuids": ["OLD", "UP"]}
        assert result.current_step_name == mgmt_uploads.WAIT_STEP_NAME

    async def test_run_workflow_without_uploads_dispatches_directly(self):
        from app.services import workflow_service as svc

        wf = MagicMock(id="WF", steps=[1, 2], input_config=None)
        result = MagicMock(id="R1")
        result.insert = AsyncMock()
        with (
            patch.object(svc, "get_authorized_workflow", new_callable=AsyncMock, return_value=wf),
            patch.object(svc, "get_team_access_context", new_callable=AsyncMock),
            patch.object(svc, "get_authorized_document", new_callable=AsyncMock,
                         side_effect=lambda u, *a, **k: MagicMock(uuid=u)),
            patch.object(svc, "workflow_has_executable_steps", new_callable=AsyncMock,
                         return_value=True),
            patch.object(svc, "WorkflowResult", return_value=result),
            patch.object(svc, "celery_app") as mock_celery,
            patch("app.services.mgmt_uploads.dispatch_after_extraction") as mock_wait,
        ):
            await svc.run_workflow("WF", ["OLD"], "admin-user", "m", user=_user())
        mock_wait.assert_not_called()
        assert mock_celery.send_task.call_args.args[0] == "tasks.workflow_next.execution"

    async def test_kb_query_waits_with_its_own_status(self):
        from app.services import knowledge_query_service as svc

        record = MagicMock(uuid="q-1")
        record.insert = AsyncMock()
        with (
            patch.object(svc, "get_authorized_knowledge_base", new_callable=AsyncMock,
                         return_value=MagicMock(uuid="kb-1", status="ready")),
            patch.object(svc, "get_team_access_context", new_callable=AsyncMock),
            patch.object(svc, "get_authorized_document", new_callable=AsyncMock,
                         side_effect=lambda u, *a, **k: MagicMock(uuid=u)),
            patch.object(svc, "get_user_model_name", new_callable=AsyncMock, return_value="m"),
            patch.object(svc, "KnowledgeQuery", return_value=record) as MockQuery,
            patch.object(svc, "celery_app") as mock_celery,
            patch("app.services.mgmt_uploads.dispatch_after_extraction") as mock_wait,
        ):
            await svc.submit_kb_query(
                "kb-1", _user(), question="Within policy?", document_uuids=["UP"],
                await_document_uuids=["UP"],
            )
        assert MockQuery.call_args.kwargs["status"] == mgmt_uploads.WAITING_STATUS
        mock_celery.send_task.assert_not_called()
        assert mock_wait.call_args.kwargs["task_name"] == "tasks.kb.answer_query"


# ---------------------------------------------------------------------------
# The endpoints
# ---------------------------------------------------------------------------

def _patches(key):
    actor = _user()
    return (
        patch("app.dependencies.ApiKey", **{"find_one": AsyncMock(return_value=key)}),
        patch("app.dependencies.audit_service.log_event", new_callable=AsyncMock),
        patch("app.routers.mgmt.User", **{"find_one": AsyncMock(return_value=actor)}),
    )


class TestRunEndpoint:
    async def _post(self, client, key, *, files=None, data=None, json_body=None,  # noqa: F811
                    stored=None, visible_docs=("OLD",), content=None):
        wf = MagicMock()
        wf.name = "WF"
        wf.steps = [1, 2]
        activity = MagicMock()
        activity.id = "act-1"
        activity.save = AsyncMock()
        p1, p2, p3 = _patches(key)
        stored = stored if stored is not None else [mgmt_uploads.StoredUpload("UP1", "budget.pdf", False)]
        with (
            p1, p2, p3,
            patch("app.services.access_control.get_authorized_workflow",
                  new_callable=AsyncMock, return_value=wf),
            patch("app.services.workflow_service.workflow_has_executable_steps",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.activity_service.activity_start",
                  new_callable=AsyncMock, return_value=activity),
            patch("app.services.workflow_service.run_workflow",
                  new_callable=AsyncMock, return_value="sess-1") as mock_run,
            patch("app.services.mgmt_uploads.reserve_request", new_callable=AsyncMock),
            patch("app.services.mgmt_uploads.release_reservation", new_callable=AsyncMock),
            patch("app.services.mgmt_uploads.store_uploads", new_callable=AsyncMock,
                  return_value=stored) as mock_store,
            patch("app.services.access_control.get_team_access_context", new_callable=AsyncMock),
            patch("app.services.access_control.get_authorized_document", new_callable=AsyncMock,
                  side_effect=lambda u, *a, **k: MagicMock(uuid=u) if u in visible_docs else None),
        ):
            kwargs = {"headers": {"X-API-Key": "vk_live_x"}}
            if json_body is not None:
                kwargs["json"] = json_body
            if files is not None:
                kwargs["files"] = files
            if data is not None:
                kwargs["data"] = data
            if content is not None:
                kwargs["content"] = content
                kwargs["headers"]["Content-Type"] = "application/json"
            resp = await client.post(f"/api/mgmt/v1/workflows/{WF_ID}/run", **kwargs)
        return resp, mock_run, mock_store

    async def test_multipart_upload_runs_on_the_uploaded_document(self, client):  # noqa: F811
        resp, mock_run, mock_store = await self._post(
            client, _api_key(),
            files=[("files", ("budget.pdf", b"%PDF-1.4", "application/pdf"))],
            data={"body": json.dumps({"document_uuids": ["OLD"], "model": "m"})},
        )
        assert resp.status_code == 200, resp.text
        out = resp.json()
        assert out["session_id"] == "sess-1"
        assert out["status"] == mgmt_uploads.WAITING_STATUS
        assert out["uploaded_documents"] == [{"uuid": "UP1", "title": "budget.pdf", "reused": False}]
        assert mock_run.call_args.args[1] == ["OLD", "UP1"]
        assert mock_run.call_args.args[3] == "m"
        assert mock_run.call_args.kwargs["await_document_uuids"] == ["UP1"]
        [sent] = mock_store.call_args.args[0]
        assert sent.filename == "budget.pdf"
        assert mock_store.call_args.kwargs["user"].user_id == "admin-user"

    async def test_multipart_without_upload_scope_is_403(self, client):  # noqa: F811
        resp, mock_run, mock_store = await self._post(
            client, _api_key(scopes=("workflows:run",)),
            files=[("files", ("budget.pdf", b"%PDF-1.4", "application/pdf"))],
        )
        assert resp.status_code == 403
        assert "documents:upload" in resp.json()["detail"]
        mock_store.assert_not_called()
        mock_run.assert_not_called()

    async def test_upload_scope_alone_cannot_run(self, client):  # noqa: F811
        resp, mock_run, _ = await self._post(
            client, _api_key(scopes=("documents:upload",)),
            files=[("files", ("budget.pdf", b"%PDF-1.4", "application/pdf"))],
        )
        assert resp.status_code == 403
        assert "workflows:run" in resp.json()["detail"]
        mock_run.assert_not_called()

    async def test_json_form_unchanged_and_needs_no_upload_scope(self, client):  # noqa: F811
        resp, mock_run, mock_store = await self._post(
            client, _api_key(scopes=("workflows:run",)), json_body={"document_uuids": ["OLD"]},
        )
        assert resp.status_code == 200
        assert resp.json() == {"session_id": "sess-1", "activity_id": "act-1"}
        assert mock_run.call_args.args[1] == ["OLD"]
        assert mock_run.call_args.kwargs["await_document_uuids"] == []

    async def test_json_validation_errors_keep_fastapis_shape(self, client):  # noqa: F811
        resp, mock_run, _ = await self._post(
            client, _api_key(), json_body={"document_uuids": "not-a-list"},
        )
        assert resp.status_code == 422
        [err] = resp.json()["detail"]
        assert err["loc"] == ["body", "document_uuids"]
        mock_run.assert_not_called()

    async def test_invalid_utf8_json_is_400_like_fastapi(self, client):  # noqa: F811
        resp, mock_run, _ = await self._post(client, _api_key(), content=b'{"model": "\xff\xfe"}')
        assert resp.status_code == 400
        assert resp.json()["detail"] == "There was an error parsing the body"
        mock_run.assert_not_called()

    async def test_deeply_nested_json_is_400_like_fastapi(self, client):  # noqa: F811
        deep = b"[" * 100_000 + b"]" * 100_000
        resp, mock_run, _ = await self._post(client, _api_key(), content=deep)
        assert resp.status_code == 400
        assert resp.json()["detail"] == "There was an error parsing the body"
        mock_run.assert_not_called()

    async def test_deeply_nested_json_in_body_field_is_400(self, client):  # noqa: F811
        resp, mock_run, mock_store = await self._post(
            client, _api_key(),
            files=[("files", ("a.pdf", b"%PDF", "application/pdf"))],
            data={"body": "[" * 100_000 + "]" * 100_000},
        )
        assert resp.status_code in (400, 422)
        mock_store.assert_not_called()
        mock_run.assert_not_called()

    async def test_bad_json_in_body_field_is_422(self, client):  # noqa: F811
        resp, mock_run, mock_store = await self._post(
            client, _api_key(),
            files=[("files", ("a.pdf", b"%PDF", "application/pdf"))],
            data={"body": "{not json"},
        )
        assert resp.status_code == 422
        mock_store.assert_not_called()

    async def test_unknown_form_field_is_refused(self, client):  # noqa: F811
        resp, _, mock_store = await self._post(
            client, _api_key(),
            files=[("file", ("a.pdf", b"%PDF", "application/pdf"))],
        )
        assert resp.status_code == 400
        assert "'files'" in resp.json()["detail"]
        mock_store.assert_not_called()

    async def test_upload_errors_pass_through(self, client):  # noqa: F811
        p1, p2, p3 = _patches(_api_key())
        wf = MagicMock(steps=[1, 2])
        with (
            p1, p2, p3,
            patch("app.services.access_control.get_authorized_workflow",
                  new_callable=AsyncMock, return_value=wf),
            patch("app.services.workflow_service.workflow_has_executable_steps",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.mgmt_uploads.reserve_request", new_callable=AsyncMock),
            patch("app.services.mgmt_uploads.release_reservation", new_callable=AsyncMock),
            patch("app.services.mgmt_uploads.store_uploads", new_callable=AsyncMock,
                  side_effect=UploadError(429, "Upload limit reached", {"Retry-After": "60"})),
            patch("app.services.workflow_service.run_workflow", new_callable=AsyncMock) as mock_run,
        ):
            resp = await client.post(
                f"/api/mgmt/v1/workflows/{WF_ID}/run",
                headers={"X-API-Key": "vk_live_x"},
                files=[("files", ("a.pdf", b"%PDF", "application/pdf"))],
            )
        assert resp.status_code == 429
        assert resp.headers["retry-after"] == "60"
        mock_run.assert_not_called()

    async def test_unauthorized_document_refused_before_storing(self, client):  # noqa: F811
        resp, mock_run, mock_store = await self._post(
            client, _api_key(),
            files=[("files", ("budget.pdf", b"%PDF-1.4", "application/pdf"))],
            data={"body": json.dumps({"document_uuids": ["SECRET"]})},
            visible_docs=(),
        )
        assert resp.status_code == 404
        assert "SECRET" in resp.json()["detail"]
        mock_store.assert_not_called()
        mock_run.assert_not_called()

    async def test_chunked_upload_without_length_is_411(self, client):  # noqa: F811
        async def chunks():
            yield b"--x\r\nContent-Disposition: form-data; name=\"files\"; filename=\"a.pdf\"\r\n\r\n%PDF\r\n--x--\r\n"

        p1, p2, p3 = _patches(_api_key())
        with (
            p1, p2, p3,
            patch("app.services.mgmt_uploads.store_uploads", new_callable=AsyncMock) as mock_store,
        ):
            resp = await client.post(
                f"/api/mgmt/v1/workflows/{WF_ID}/run",
                headers={"X-API-Key": "vk_live_x", "Content-Type": "multipart/form-data; boundary=x"},
                content=chunks(),
            )
        assert resp.status_code == 411
        assert "Content-Length" in resp.json()["detail"]
        mock_store.assert_not_called()

    async def test_status_reports_waiting(self, client):  # noqa: F811
        p1, p2, p3 = _patches(_api_key())
        with (
            p1, p2, p3,
            patch("app.routers.mgmt.ActivityEvent") as MockActivity,
            patch("app.services.workflow_service.get_workflow_status", new_callable=AsyncMock,
                  return_value={"status": "queued",
                                "current_step_name": mgmt_uploads.WAIT_STEP_NAME}),
        ):
            MockActivity.find_one = AsyncMock(return_value=MagicMock())
            resp = await client.get(
                "/api/mgmt/v1/workflows/runs/sess-1", headers={"X-API-Key": "vk_live_x"},
            )
        assert resp.json()["status"] == mgmt_uploads.WAITING_STATUS


class TestKBQueryEndpoint:
    async def _post(self, client, key, *, body, kb_status="ready", visible_docs=()):  # noqa: F811
        p1, p2, p3 = _patches(key)
        query = MagicMock(uuid="q-1", status=mgmt_uploads.WAITING_STATUS)
        with (
            p1, p2, p3,
            patch("app.services.access_control.get_team_access_context", new_callable=AsyncMock),
            patch("app.services.access_control.get_authorized_document", new_callable=AsyncMock,
                  side_effect=lambda u, *a, **k: MagicMock(uuid=u) if u in visible_docs else None),
            patch("app.services.access_control.get_authorized_knowledge_base",
                  new_callable=AsyncMock, return_value=MagicMock(status=kb_status)),
            patch("app.services.mgmt_uploads.reserve_request", new_callable=AsyncMock),
            patch("app.services.mgmt_uploads.release_reservation", new_callable=AsyncMock),
            patch("app.services.mgmt_uploads.store_uploads", new_callable=AsyncMock,
                  return_value=[mgmt_uploads.StoredUpload("UP1", "budget.xlsx", False)]) as mock_store,
            patch("app.services.knowledge_query_service.submit_kb_query", new_callable=AsyncMock,
                  return_value=query) as mock_submit,
        ):
            resp = await client.post(
                "/api/mgmt/v1/knowledge-bases/kb-1/query",
                headers={"X-API-Key": "vk_live_x"},
                files=[("files", ("budget.xlsx", b"PK", "application/octet-stream"))],
                data={"body": json.dumps(body)},
            )
        return resp, mock_store, mock_submit

    async def test_uploaded_file_becomes_context(self, client):  # noqa: F811
        resp, _, mock_submit = await self._post(
            client, _api_key(scopes=("knowledge:query", "documents:upload")),
            body={"question": "Is travel within policy?"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == mgmt_uploads.WAITING_STATUS
        assert resp.json()["uploaded_documents"][0]["uuid"] == "UP1"
        kw = mock_submit.call_args.kwargs
        assert kw["document_uuids"] == ["UP1"]
        assert kw["await_document_uuids"] == ["UP1"]

    async def test_bad_question_stores_nothing(self, client):  # noqa: F811
        resp, mock_store, mock_submit = await self._post(
            client, _api_key(scopes=("knowledge:query", "documents:upload")),
            body={"question": "   "},
        )
        assert resp.status_code == 400
        mock_store.assert_not_called()
        mock_submit.assert_not_called()

    async def test_unauthorized_document_refused_before_storing(self, client):  # noqa: F811
        resp, mock_store, mock_submit = await self._post(
            client, _api_key(scopes=("knowledge:query", "documents:upload")),
            body={"question": "Q?", "document_uuids": ["SECRET"]},
        )
        assert resp.status_code == 404
        mock_store.assert_not_called()
        mock_submit.assert_not_called()

    async def test_needs_upload_scope(self, client):  # noqa: F811
        resp, mock_store, _ = await self._post(
            client, _api_key(scopes=("knowledge:query",)), body={"question": "Q?"},
        )
        assert resp.status_code == 403
        mock_store.assert_not_called()


def test_scope_is_registered():
    from app.dependencies import MGMT_SCOPES, require_mgmt_scope

    assert mgmt_uploads.UPLOAD_SCOPE in MGMT_SCOPES
    require_mgmt_scope(mgmt_uploads.UPLOAD_SCOPE)  # a known scope: no ValueError


class TestStrandedKnowledgeQueries:
    def test_reaper_thresholds(self):
        from app.tasks.activity_tasks import reap_stale_kb_queries

        db = MagicMock()
        db.knowledge_query.find = MagicMock(return_value=[])
        now = datetime.datetime.now(datetime.timezone.utc)
        reap_stale_kb_queries(db, now)
        never_started, picked_up = db.knowledge_query.find.call_args.args[0]["$or"]
        # Not picked up (a busy workflows queue, or still waiting): a full day.
        assert never_started["started_at"] is None
        assert set(never_started["status"]["$in"]) == {"waiting_for_documents", "queued", "running"}
        assert never_started["created_at"]["$lt"] == now - datetime.timedelta(hours=24)
        # Picked up: from started_at, twice the task hard time limit.
        assert picked_up["started_at"]["$lt"] == now - datetime.timedelta(seconds=3660 * 2)
        assert "created_at" not in picked_up

    def test_reaper_messages_and_status_guard(self):
        from app.tasks.activity_tasks import reap_stale_kb_queries

        db = MagicMock()
        db.knowledge_query.find = MagicMock(return_value=[
            {"uuid": "q-wait", "status": "waiting_for_documents"},
            {"uuid": "q-queued", "status": "queued"},
            {"uuid": "q-run", "status": "running",
             "started_at": datetime.datetime.now() - datetime.timedelta(hours=3)},
            {"uuid": "q-requeued", "status": "queued",
             "started_at": datetime.datetime.now() - datetime.timedelta(hours=30),
             "picked_up_at": datetime.datetime.now() - datetime.timedelta(hours=25)},
            # Back in the queue 3h after its last pickup: inside the day's grace.
            {"uuid": "q-retry", "status": "queued",
             "started_at": datetime.datetime.now() - datetime.timedelta(hours=3)},
        ])
        db.knowledge_query.update_one = MagicMock(return_value=MagicMock(modified_count=1))
        assert reap_stale_kb_queries(db, datetime.datetime.now(datetime.timezone.utc)) == 4
        calls = [c.args for c in db.knowledge_query.update_one.call_args_list]
        assert calls[0][0] == {"uuid": "q-wait", "status": "waiting_for_documents"}
        assert "never checked" in calls[0][1]["$set"]["error"]
        assert "never picked up" in calls[1][1]["$set"]["error"]
        assert "stopped before finishing" in calls[2][1]["$set"]["error"]
        assert calls[2][0]["picked_up_at"] is None  # guarded on the pickup it saw
        assert "after a retry" in calls[3][1]["$set"]["error"]
        assert calls[3][0]["picked_up_at"] is not None
        assert len(calls) == 4  # q-retry left alone

    def test_every_pickup_is_recorded_and_a_transient_retry_requeues(self):
        from celery.exceptions import Retry

        from app.tasks import knowledge_query_tasks as kq
        from app.tasks import TRANSIENT_EXCEPTIONS

        db = MagicMock()
        db.knowledge_query.find_one = MagicMock(return_value={
            "uuid": "q1", "status": "running", "started_at": datetime.datetime.now(), "attempts": 0,
        })
        task = kq.answer_kb_query_task
        with (
            patch.object(kq, "_get_db", return_value=db),
            patch.object(kq, "_answer", side_effect=TRANSIENT_EXCEPTIONS[0]("blip")),
            patch.object(task, "retry", side_effect=Retry("retry")),
        ):
            task.push_request(retries=0)
            try:
                with pytest.raises(Retry):
                    task.run("q1")
            finally:
                task.pop_request()
        sets = [c.args for c in db.knowledge_query.update_one.call_args_list]
        assert "picked_up_at" in sets[0][1]["$set"]  # refreshed though started_at was set
        assert sets[1][1]["$set"] == {"attempts": 1, "status": "queued"}

    def test_workflow_reaper_also_sweeps_kb_queries(self):
        from app.tasks import activity_tasks

        db = MagicMock()
        db.workflow_result.find = MagicMock(return_value=[])
        with (
            patch.object(activity_tasks, "_get_db", return_value=db),
            patch.object(activity_tasks, "reap_stale_kb_queries") as kb_reaper,
        ):
            activity_tasks.reap_stale_workflow_runs_task.run()
        kb_reaper.assert_called_once()

    def test_answer_task_marks_the_query_started(self):
        from app.tasks import knowledge_query_tasks as kt

        db = MagicMock()
        db.knowledge_query.find_one = MagicMock(return_value={"uuid": "q-1", "status": "queued"})
        with (
            patch.object(kt, "_get_db", return_value=db),
            patch.object(kt, "_answer", return_value=None),
        ):
            kt.answer_kb_query_task.run("q-1")
        filt, update = db.knowledge_query.update_one.call_args_list[0].args
        assert filt == {"uuid": "q-1", "started_at": None}
        assert "started_at" in update["$set"]
