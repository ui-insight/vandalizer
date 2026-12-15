"""Tier 2: files sent with management API runs and queries, on real MongoDB (#1231).

The HTTP request, the upload (file_service.upload_document), the per-key
folder, the hourly limits and the run/query records all hit a real database.
Celery is not running: the text-extraction pipeline the upload dispatches is
stubbed, extraction finishing is simulated by writing the document the way
the extraction task does, and the waiter task is called in-process against
the same database with its outbound send_task captured.
"""

import json
import os
from unittest.mock import AsyncMock, patch

import pytest
from celery.exceptions import Retry

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("INTEGRATION_MONGODB"),
        reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests",
    ),
    pytest.mark.integration_tier2,
    pytest.mark.asyncio(loop_scope="session"),
]

ISSUER = "mgmt-upload-admin"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture
async def env(mongo_client, tmp_path):
    from httpx import ASGITransport, AsyncClient

    from app.config import Settings
    from app.rate_limit import limiter
    from app.services import storage

    settings = Settings(
        jwt_secret_key="test-secret-key",
        environment="development",
        upload_dir=str(tmp_path),
        mgmt_upload_max_files_per_hour=3,
        mgmt_upload_max_mb_per_hour=50,
    )
    limiter.reset()
    storage.reset_storage()
    with (
        patch("app.main.init_db", new_callable=AsyncMock),
        patch("app.dependencies.get_settings", return_value=settings),
        patch("app.tasks.upload_tasks.dispatch_upload_tasks", return_value="extract-task") as extract,
        patch("app.services.mgmt_uploads.celery_app") as celery,
        patch("app.services.workflow_service.celery_app") as wf_celery,
        patch("app.services.knowledge_query_service.celery_app") as kb_celery,
    ):
        storage._storage = storage.LocalStorage(str(tmp_path))
        from app.main import app

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield {
                "client": ac, "settings": settings, "extract": extract, "celery": celery,
                "wf_celery": wf_celery, "kb_celery": kb_celery,
            }
    storage.reset_storage()
    limiter.reset()


async def _seed(scopes=("workflows:run", "documents:upload", "knowledge:query"), user_id=ISSUER):
    from app.models.api_key import ApiKey
    from app.models.user import User
    from app.models.workflow import Workflow, WorkflowStep, WorkflowStepTask
    from app.utils.security import generate_mgmt_api_key

    if not await User.find_one(User.user_id == user_id):
        await User(user_id=user_id, email=f"{user_id}@example.edu", name="Admin", is_admin=True).insert()
    token, prefix, key_hash = generate_mgmt_api_key()
    key = ApiKey(key_hash=key_hash, prefix=prefix, name="budget-bot", created_by=user_id, scopes=list(scopes))
    await key.insert()

    task = WorkflowStepTask(name="Prompt", data={"prompt": "Summarize"})
    await task.insert()
    step = WorkflowStep(name="Summarize", tasks=[task.id])
    await step.insert()
    wf = Workflow(name="Budget review", user_id=user_id, steps=[step.id])
    await wf.insert()
    return token, key, wf


def _files(*names, data=PDF):
    return [("files", (n, data, "application/pdf")) for n in names]


def _run_waiter(sync_mongo, kwargs):
    from app.tasks import mgmt_upload_tasks as t

    task = t.await_uploaded_documents
    with (
        patch.object(t, "_get_db", return_value=sync_mongo),
        patch.object(t, "celery_app") as celery,
        patch("app.services.failure_notifications.notify_workflow_failed"),
    ):
        task.push_request(retries=0)
        try:
            out = task.run(**kwargs)
        except Retry:
            out = "retry"
        finally:
            task.pop_request()
    return out, celery


def _finish_extraction(sync_mongo, uuid, *, text="Total: $1,234", error=None):
    update = {"processing": False, "task_status": "complete", "raw_text": text}
    if error:
        update = {"processing": False, "task_status": "error", "raw_text": "", "error_message": error}
    sync_mongo.smart_document.update_one({"uuid": uuid}, {"$set": update})


class TestWorkflowRunWithFiles:
    async def test_upload_wait_then_run(self, env, sync_mongo):
        from app.models.api_key import ApiKey
        from app.models.api_upload_usage import ApiUploadUsage
        from app.models.document import SmartDocument
        from app.models.folder import SmartFolder
        from app.models.workflow import WorkflowResult
        from app.services.mgmt_uploads import AWAIT_TASK, WAIT_STEP_NAME

        token, key, wf = await _seed()
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token},
            files=_files("budget.pdf"),
            data={"body": json.dumps({"model": "test-model"})},
        )
        assert resp.status_code == 200, resp.text
        out = resp.json()
        assert out["status"] == "waiting_for_documents"
        [up] = out["uploaded_documents"]
        assert up["title"] == "budget.pdf" and up["reused"] is False

        # Stored through the in-app upload path, in the key's folder in the
        # issuer's personal space, with text extraction dispatched.
        doc = await SmartDocument.find_one(SmartDocument.uuid == up["uuid"])
        assert doc.user_id == ISSUER and doc.team_id is None and doc.processing
        env["extract"].assert_called_once()
        key = await ApiKey.get(key.id)
        folder = await SmartFolder.find_one(SmartFolder.uuid == key.upload_folder_uuid)
        assert doc.folder == folder.uuid
        assert folder.user_id == ISSUER and folder.team_id is None and folder.parent_id == "0"
        assert folder.title == "API uploads (budget-bot)"
        [usage] = await ApiUploadUsage.find(ApiUploadUsage.api_key_id == str(key.id)).to_list()
        assert usage.files == 1 and usage.bytes == len(PDF)

        # The run is recorded but not started; the waiter is queued instead.
        result = await WorkflowResult.find_one(WorkflowResult.session_id == out["session_id"])
        assert result.status == "queued" and result.current_step_name == WAIT_STEP_NAME
        env["wf_celery"].send_task.assert_not_called()
        name, = env["celery"].send_task.call_args.args
        waiter_kwargs = env["celery"].send_task.call_args.kwargs["kwargs"]
        assert name == AWAIT_TASK
        assert waiter_kwargs["document_uuids"] == [up["uuid"]]
        assert waiter_kwargs["dispatch"]["task_id"] == result.celery_task_id

        status = await env["client"].get(
            f"/api/mgmt/v1/workflows/runs/{out['session_id']}", headers={"X-API-Key": token},
        )
        assert status.json()["status"] == "waiting_for_documents"

        # Still extracting: the waiter checks again later.
        got, celery = _run_waiter(sync_mongo, waiter_kwargs)
        assert got == "retry"
        celery.send_task.assert_not_called()
        row = sync_mongo.workflow_result.find_one({"_id": result.id})
        assert row["current_step_detail"] == "0 of 1 uploaded file(s) read"

        # Extraction done: the run starts under the id the record holds.
        _finish_extraction(sync_mongo, up["uuid"])
        got, celery = _run_waiter(sync_mongo, waiter_kwargs)
        assert got == {"status": "dispatched"}
        args, kwargs = celery.send_task.call_args
        assert args == ("tasks.workflow_next.execution",)
        assert kwargs["task_id"] == result.celery_task_id
        assert kwargs["kwargs"]["trigger_step_data"] == {"doc_uuids": [up["uuid"]]}
        status = await env["client"].get(
            f"/api/mgmt/v1/workflows/runs/{out['session_id']}", headers={"X-API-Key": token},
        )
        assert status.json()["status"] == "queued"

    async def test_extraction_failure_fails_the_run(self, env, sync_mongo):
        token, _, wf = await _seed()
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("scan.pdf"),
        )
        out = resp.json()
        [up] = out["uploaded_documents"]
        _finish_extraction(sync_mongo, up["uuid"], error="No text found and OCR is not configured.")
        got, celery = _run_waiter(sync_mongo, env["celery"].send_task.call_args.kwargs["kwargs"])
        assert got == {"status": "failed"}
        celery.send_task.assert_not_called()

        status = (await env["client"].get(
            f"/api/mgmt/v1/workflows/runs/{out['session_id']}", headers={"X-API-Key": token},
        )).json()
        assert status["status"] == "error"
        assert "scan.pdf" in status["error"] and "OCR is not configured" in status["error"]
        assert status["error_payload"]["code"] == "uploaded_documents_unreadable"
        activity = sync_mongo.activity_event.find_one({"workflow_session_id": out["session_id"]})
        assert activity["status"] == "failed"

    async def test_same_key_same_folder_and_same_file_reused(self, env, sync_mongo):
        from app.models.folder import SmartFolder

        token, _, wf = await _seed()
        first = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("budget.pdf"),
        )).json()
        second = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("budget.pdf"),
        )).json()
        assert second["uploaded_documents"][0]["uuid"] == first["uploaded_documents"][0]["uuid"]
        assert second["uploaded_documents"][0]["reused"] is True
        assert await SmartFolder.find(SmartFolder.user_id == ISSUER).count() == 1

        # A revised file under the same name is stored beside the old one.
        third = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("budget.pdf", data=PDF + b"% v2\n"),
        )).json()
        new = third["uploaded_documents"][0]
        assert new["uuid"] != first["uploaded_documents"][0]["uuid"]
        assert new["title"].startswith("budget-") and new["title"].endswith(".pdf")
        assert await SmartFolder.find(SmartFolder.user_id == ISSUER).count() == 1

    async def test_each_key_gets_its_own_folder(self, env, sync_mongo):
        from app.models.folder import SmartFolder

        token_a, _, wf = await _seed()
        token_b, _, _ = await _seed()
        for token in (token_a, token_b):
            resp = await env["client"].post(
                f"/api/mgmt/v1/workflows/{wf.id}/run",
                headers={"X-API-Key": token}, files=_files("budget.pdf"),
            )
            assert resp.status_code == 200
        assert await SmartFolder.find(SmartFolder.user_id == ISSUER).count() == 2

    async def test_hourly_file_limit(self, env, sync_mongo):
        from app.models.api_upload_usage import ApiUploadUsage
        from app.models.document import SmartDocument

        token, key, wf = await _seed()
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("a.pdf", "b.pdf", "c.pdf"),
        )
        assert resp.status_code == 200
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("d.pdf"),
        )
        assert resp.status_code == 429
        assert "too many files" in resp.json()["detail"]
        assert int(resp.headers["retry-after"]) > 0
        assert await SmartDocument.find(SmartDocument.title == "d.pdf").count() == 0
        # The refused request left no usage behind.
        assert await ApiUploadUsage.find(ApiUploadUsage.api_key_id == str(key.id)).count() == 1

    async def test_bad_type_stores_nothing(self, env, sync_mongo):
        from app.models.api_upload_usage import ApiUploadUsage
        from app.models.document import SmartDocument

        token, _, wf = await _seed()
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token},
            files=[*_files("ok.pdf"), ("files", ("tool.exe", b"MZ", "application/octet-stream"))],
        )
        assert resp.status_code == 400
        assert "tool.exe" in resp.json()["detail"]
        assert await SmartDocument.find(SmartDocument.user_id == ISSUER).count() == 0
        assert await ApiUploadUsage.find_all().count() == 0

    async def test_no_upload_scope(self, env, sync_mongo):
        from app.models.document import SmartDocument

        token, _, wf = await _seed(scopes=("workflows:run",))
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("budget.pdf"),
        )
        assert resp.status_code == 403
        assert await SmartDocument.find_all().count() == 0

    async def test_another_issuers_key_cannot_read_the_run(self, env, sync_mongo):
        token, _, wf = await _seed()
        other_token, _, _ = await _seed(user_id="someone-else")
        out = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("budget.pdf"),
        )).json()
        resp = await env["client"].get(
            f"/api/mgmt/v1/workflows/runs/{out['session_id']}", headers={"X-API-Key": other_token},
        )
        assert resp.status_code == 404


class TestReviewFixes:
    async def test_resend_after_failed_reading_is_read_afresh(self, env, sync_mongo):
        token, _, wf = await _seed()
        first = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("scan.pdf"),
        )).json()
        old_uuid = first["uploaded_documents"][0]["uuid"]
        _finish_extraction(sync_mongo, old_uuid, error="OCR service unavailable")

        again = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("scan.pdf"),
        )).json()
        [up] = again["uploaded_documents"]
        assert up["uuid"] != old_uuid and up["reused"] is False
        assert env["extract"].call_count == 2  # read again
        assert sync_mongo.smart_document.find_one({"uuid": up["uuid"]})["processing"] is True

    async def test_concurrent_requests_exactly_the_ones_that_fit(self, env, sync_mongo):
        import asyncio

        from app.models.api_key import ApiKey
        from app.models.api_upload_usage import ApiUploadUsage
        from app.services.mgmt_uploads import UploadError, reserve_volume

        _, key, _ = await _seed()
        settings = env["settings"]  # 3 files per hour

        async def one():
            try:
                await reserve_volume(await ApiKey.get(key.id), 1, 10, settings)
                return "ok"
            except UploadError as e:
                return e.status_code

        results = await asyncio.gather(*(one() for _ in range(5)))
        assert results.count("ok") == 3
        assert results.count(429) == 2
        assert await ApiUploadUsage.find(ApiUploadUsage.api_key_id == str(key.id)).count() == 3
        assert sync_mongo.api_key.find_one({"_id": key.id})["upload_lock_until"] is None

    async def test_request_that_stores_nothing_is_not_counted(self, env, sync_mongo):
        from app.models.api_upload_usage import ApiUploadUsage

        token, key, wf = await _seed()
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token},
            files=[("files", ("fake.pdf", b"this is not a pdf", "application/pdf"))],
        )
        assert resp.status_code == 400
        assert "does not match" in resp.json()["detail"]
        assert await ApiUploadUsage.find(ApiUploadUsage.api_key_id == str(key.id)).count() == 0

    async def test_unauthorized_document_stores_nothing(self, env, sync_mongo):
        from app.models.api_upload_usage import ApiUploadUsage
        from app.models.document import SmartDocument

        token, _, wf = await _seed()
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("budget.pdf"),
            data={"body": json.dumps({"document_uuids": ["NOT-THERE"]})},
        )
        assert resp.status_code == 404
        assert await SmartDocument.find_all().count() == 0
        assert await ApiUploadUsage.find_all().count() == 0

    async def test_folder_set_by_another_request_survives_this_requests_key_copy(self, env, sync_mongo):
        import datetime

        from app.models.api_key import ApiKey
        from app.models.folder import SmartFolder
        from app.models.user import User
        from app.services.mgmt_uploads import ensure_upload_folder

        _, key, _ = await _seed()
        user = await User.find_one(User.user_id == ISSUER)
        stale = await ApiKey.get(key.id)  # loaded before the other request
        folder_uuid = await ensure_upload_folder(await ApiKey.get(key.id), user)

        # What require_mgmt_scope now does with its copy of the key.
        await stale.set({ApiKey.last_used_at: datetime.datetime.now(datetime.timezone.utc)})
        assert (await ApiKey.get(key.id)).upload_folder_uuid == folder_uuid
        # And a stale copy still finds the existing folder.
        assert await ensure_upload_folder(stale, user) == folder_uuid
        assert await SmartFolder.find(SmartFolder.user_id == ISSUER).count() == 1


class TestSecondReviewFixes:
    async def test_redelivered_waiter_dispatches_once(self, env, sync_mongo):
        token, _, wf = await _seed()
        out = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("budget.pdf"),
        )).json()
        waiter_kwargs = env["celery"].send_task.call_args.kwargs["kwargs"]
        _finish_extraction(sync_mongo, out["uploaded_documents"][0]["uuid"])

        first, celery_1 = _run_waiter(sync_mongo, waiter_kwargs)
        # The same message delivered again (worker lost before the ack).
        second, celery_2 = _run_waiter(sync_mongo, waiter_kwargs)
        assert first == {"status": "dispatched"} and second == {"status": "skipped"}
        assert celery_1.send_task.call_count == 1
        celery_2.send_task.assert_not_called()

    async def test_failed_dispatch_goes_back_to_waiting_then_dispatches(self, env, sync_mongo):
        from kombu.exceptions import OperationalError

        from app.tasks import mgmt_upload_tasks as t

        token, _, wf = await _seed()
        out = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("budget.pdf"),
        )).json()
        waiter_kwargs = env["celery"].send_task.call_args.kwargs["kwargs"]
        _finish_extraction(sync_mongo, out["uploaded_documents"][0]["uuid"])

        task = t.await_uploaded_documents
        with (
            patch.object(t, "_get_db", return_value=sync_mongo),
            patch.object(t, "celery_app") as celery,
            patch.object(task, "retry", side_effect=Retry("retry")),
        ):
            celery.send_task.side_effect = OperationalError("broker down")
            task.push_request(retries=0)
            try:
                with pytest.raises(Retry):
                    task.run(**waiter_kwargs)
            finally:
                task.pop_request()
        status = (await env["client"].get(
            f"/api/mgmt/v1/workflows/runs/{out['session_id']}", headers={"X-API-Key": token},
        )).json()
        assert status["status"] == "waiting_for_documents"

        got, celery = _run_waiter(sync_mongo, waiter_kwargs)
        assert got == {"status": "dispatched"}
        celery.send_task.assert_called_once()

    async def test_request_bigger_than_the_hourly_allowance_is_413(self, env, sync_mongo):
        from app.models.document import SmartDocument

        token, _, wf = await _seed()
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token},
            files=_files("a.pdf", "b.pdf", "c.pdf", "d.pdf"),  # the hour allows 3
        )
        assert resp.status_code == 413
        assert "retry-after" not in resp.headers
        assert await SmartDocument.find_all().count() == 0


class TestThirdReviewFixes:
    async def _waiting_run(self, env, sync_mongo, name="budget.pdf"):
        token, _, wf = await _seed()
        out = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files(name),
        )).json()
        self.wf = wf
        return token, out, env["celery"].send_task.call_args.kwargs["kwargs"]

    async def test_waiter_died_after_claiming_is_taken_over_once(self, env, sync_mongo):
        import datetime

        from app.tasks import mgmt_upload_tasks as t

        token, out, waiter_kwargs = await self._waiting_run(env, sync_mongo)
        _finish_extraction(sync_mongo, out["uploaded_documents"][0]["uuid"])
        result_id = waiter_kwargs["record_id"]
        from bson import ObjectId

        # A delivery claimed it, then its worker died before sending.
        assert t._claim(sync_mongo, "workflow", result_id)
        got, celery = _run_waiter(sync_mongo, waiter_kwargs)  # the redelivery, inside the lease
        assert got == "retry"
        celery.send_task.assert_not_called()

        old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)
        sync_mongo.workflow_result.update_one(
            {"_id": ObjectId(result_id)}, {"$set": {"upload_dispatch.claimed_at": old}},
        )
        got, celery = _run_waiter(sync_mongo, waiter_kwargs)
        assert got == {"status": "dispatched"}
        celery.send_task.assert_called_once()
        row = sync_mongo.workflow_result.find_one({"_id": ObjectId(result_id)})
        assert row["upload_dispatch"]["sent_at"]

        # Sent: no later delivery sends it again, whatever the claim's age.
        sync_mongo.workflow_result.update_one(
            {"_id": ObjectId(result_id)}, {"$set": {"upload_dispatch.claimed_at": old}},
        )
        got, celery = _run_waiter(sync_mongo, waiter_kwargs)
        assert got == {"status": "skipped"}
        celery.send_task.assert_not_called()

    async def test_ingestion_failure_after_text_still_runs(self, env, sync_mongo):
        token, out, waiter_kwargs = await self._waiting_run(env, sync_mongo)
        uuid = out["uploaded_documents"][0]["uuid"]
        sync_mongo.smart_document.update_one({"uuid": uuid}, {"$set": {
            "processing": False, "raw_text": "Total: $1,234", "task_status": "error",
            "error_message": "Semantic ingestion failed",
        }})
        got, celery = _run_waiter(sync_mongo, waiter_kwargs)
        assert got == {"status": "dispatched"}

        # A resend of the same file reuses that document; its text is fine.
        again = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{self.wf.id}/run",
            headers={"X-API-Key": token}, files=_files("budget.pdf"),
        )).json()
        assert again["uploaded_documents"] == [{"uuid": uuid, "title": "budget.pdf", "reused": True}]

    async def test_each_stored_file_has_an_audit_record(self, env, sync_mongo):
        token, _, wf = await _seed()
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token},
            files=[*_files("good.pdf"), ("files", ("bad.pdf", b"not a pdf", "application/pdf"))],
        )
        assert resp.status_code == 400
        good = sync_mongo.smart_document.find_one({"title": "good.pdf"})
        [entry] = list(sync_mongo.audit_log.find({"action": "mgmt.documents:upload"}))
        assert entry["resource_id"] == good["uuid"]
        assert entry["actor_type"] == "api_key"
        assert entry["detail"]["filename"] == "good.pdf"

    async def test_stale_kb_queries_are_failed_by_the_periodic_reaper(self, env, sync_mongo):
        import datetime

        from app.models.knowledge_query import KnowledgeQuery
        from app.tasks import activity_tasks

        now = datetime.datetime.now(datetime.timezone.utc)

        def ago(**kw):
            return now - datetime.timedelta(**kw)

        cases = {
            # An ordinary JSON query in a busy workflows queue: left alone.
            "queued_4h": (dict(status="queued", created_at=ago(hours=4)), "queued"),
            "queued_25h": (dict(status="queued", created_at=ago(hours=25)), "failed"),
            # Waiting on its files: kept until the waiter's 75-minute deadline
            # plus 30 minutes, then failed (its waiter was lost).
            "waiting_1h": (dict(status="waiting_for_documents", created_at=ago(hours=1)),
                           "waiting_for_documents"),
            "waiting_6h": (dict(status="waiting_for_documents", created_at=ago(hours=6)), "failed"),
            "waiting_25h": (dict(status="waiting_for_documents", created_at=ago(hours=25)), "failed"),
            # Picked up by a worker: judged from started_at.
            "running_3h": (dict(status="running", created_at=ago(hours=5), started_at=ago(hours=3)),
                           "failed"),
            "running_30m": (dict(status="running", created_at=ago(hours=5), started_at=ago(minutes=30)),
                            "running"),
            # Re-queued for a retry 3h after its first pickup: back in the busy
            # queue, so the never-started day counts from the last pickup.
            "requeued_3h": (dict(status="queued", created_at=ago(hours=4), started_at=ago(hours=3),
                                 picked_up_at=ago(hours=3)), "queued"),
            "requeued_25h": (dict(status="queued", created_at=ago(hours=27), started_at=ago(hours=26),
                                  picked_up_at=ago(hours=25)), "failed"),
            # Running: judged from the latest pickup, not the first.
            "running_repicked_30m": (dict(status="running", created_at=ago(hours=5),
                                          started_at=ago(hours=4), picked_up_at=ago(minutes=30)),
                                     "running"),
            "running_heartbeat_3h": (dict(status="running", created_at=ago(hours=5),
                                          started_at=ago(hours=4), picked_up_at=ago(hours=3)),
                                     "failed"),
            "done": (dict(status="completed", created_at=ago(hours=30)), "completed"),
        }
        uuids = {}
        for name, (fields, _) in cases.items():
            q = KnowledgeQuery(kb_uuid="kb", user_id=ISSUER, question="Q?", **fields)
            await q.insert()
            uuids[name] = q.uuid

        with patch.object(activity_tasks, "_get_db", return_value=sync_mongo):
            activity_tasks.reap_stale_workflow_runs_task.run()

        for name, (_, expected) in cases.items():
            row = sync_mongo.knowledge_query.find_one({"uuid": uuids[name]})
            assert row["status"] == expected, name
        assert "Send it again" in sync_mongo.knowledge_query.find_one({"uuid": uuids["queued_25h"]})["error"]
        assert "stopped before finishing" in sync_mongo.knowledge_query.find_one(
            {"uuid": uuids["running_3h"]})["error"]

    async def test_takeover_skips_a_claim_picked_up_since_the_read(self, env, sync_mongo):
        import datetime

        from bson import ObjectId

        from app.tasks import mgmt_upload_tasks as t

        _, out, waiter_kwargs = await self._waiting_run(env, sync_mongo)
        result_id = waiter_kwargs["record_id"]
        old_token = t._claim(sync_mongo, "workflow", result_id)
        old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)
        # The claim looks dead, but the run's task begins before the takeover write.
        sync_mongo.workflow_result.update_one(
            {"_id": ObjectId(result_id)},
            {"$set": {"upload_dispatch.claimed_at": old, "delivery_attempts": 1}},
        )
        assert t._claim(sync_mongo, "workflow", result_id, from_token=old_token) is None
        sync_mongo.workflow_result.update_one(
            {"_id": ObjectId(result_id)},
            {"$set": {"delivery_attempts": 0, "upload_dispatch.sent_at": old}},
        )
        assert t._claim(sync_mongo, "workflow", result_id, from_token=old_token) is None
        sync_mongo.workflow_result.update_one(
            {"_id": ObjectId(result_id)}, {"$unset": {"upload_dispatch.sent_at": ""}},
        )
        assert t._claim(sync_mongo, "workflow", result_id, from_token=old_token)


class TestReuseByContent:
    async def _send(self, env, token, wf, name, data):
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files(name, data=data),
        )
        assert resp.status_code == 200, resp.text
        [up] = resp.json()["uploaded_documents"]
        return up

    async def test_v1_then_v2_then_v2_again_reuses_the_renamed_copy(self, env, sync_mongo):
        token, _, wf = await _seed()
        v1 = await self._send(env, token, wf, "budget.pdf", PDF)
        v2 = await self._send(env, token, wf, "budget.pdf", PDF + b"% v2\n")
        assert v2["uuid"] != v1["uuid"] and v2["title"] != "budget.pdf"
        again = await self._send(env, token, wf, "budget.pdf", PDF + b"% v2\n")
        assert again == {**v2, "reused": True}
        assert env["extract"].call_count == 2  # v2 was not read a second time
        assert sync_mongo.smart_document.count_documents({}) == 2
        row = sync_mongo.smart_document.find_one({"uuid": v2["uuid"]})
        import hashlib

        assert row["content_sha256"] == hashlib.sha256(PDF + b"% v2\n").hexdigest()

    async def test_failed_then_good_copy_then_resend_reuses_the_good_copy(self, env, sync_mongo):
        token, _, wf = await _seed()
        failed = await self._send(env, token, wf, "scan.pdf", PDF)
        _finish_extraction(sync_mongo, failed["uuid"], error="OCR service unavailable")
        good = await self._send(env, token, wf, "scan.pdf", PDF)
        assert good["uuid"] != failed["uuid"] and good["reused"] is False
        _finish_extraction(sync_mongo, good["uuid"])
        again = await self._send(env, token, wf, "scan.pdf", PDF)
        assert again["uuid"] == good["uuid"] and again["reused"] is True
        assert env["extract"].call_count == 2

    async def test_copy_still_being_read_is_reused_under_another_name(self, env, sync_mongo):
        token, _, wf = await _seed()
        first = await self._send(env, token, wf, "a.pdf", PDF)
        again = await self._send(env, token, wf, "renamed.pdf", PDF)
        assert again["uuid"] == first["uuid"] and again["reused"] is True
        assert env["extract"].call_count == 1

    async def test_identical_file_with_another_key_is_not_reused(self, env, sync_mongo):
        token_a, _, wf = await _seed()
        token_b, _, _ = await _seed()
        a = await self._send(env, token_a, wf, "a.pdf", PDF)
        b = await self._send(env, token_b, wf, "a.pdf", PDF)
        assert a["uuid"] != b["uuid"] and b["reused"] is False


class _Executed(Exception):
    """Raised where a run's real work would begin, to count executions."""


def _deliver_run(sync_mongo, kwargs):
    """One delivery of tasks.workflow_next.execution; 'executed' if it got
    past its start checks."""
    from app.tasks import workflow_tasks as wt

    task = wt.execute_workflow_task
    with (
        patch.object(wt, "_get_db", return_value=sync_mongo),
        patch.object(wt, "_resolve_input_doc_uuids", side_effect=_Executed),
    ):
        task.push_request(retries=0)
        try:
            return task.run(**kwargs)
        except _Executed:
            return "executed"
        finally:
            task.pop_request()


class TestLostWaiter:
    async def _ready_run(self, env, sync_mongo):
        token, _, wf = await _seed()
        out = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run", headers={"X-API-Key": token}, files=_files("a.pdf"),
        )).json()
        waiter_kwargs = env["celery"].send_task.call_args.kwargs["kwargs"]
        _finish_extraction(sync_mongo, out["uploaded_documents"][0]["uuid"])
        return out, waiter_kwargs

    def _row(self, sync_mongo, waiter_kwargs):
        from bson import ObjectId

        return sync_mongo.workflow_result.find_one({"_id": ObjectId(waiter_kwargs["record_id"])})

    async def test_failed_dispatch_that_cannot_be_put_back_fails_the_run(self, env, sync_mongo):
        from app.tasks import mgmt_upload_tasks as t

        out, waiter_kwargs = await self._ready_run(env, sync_mongo)
        task = t.await_uploaded_documents
        with (
            patch.object(t, "_get_db", return_value=sync_mongo),
            patch.object(t, "celery_app") as celery,
            patch.object(t, "_unclaim", side_effect=RuntimeError("db write failed")),
            patch("app.services.failure_notifications.notify_workflow_failed"),
        ):
            celery.send_task.side_effect = ValueError("bad task routing")
            task.push_request(retries=0)
            try:
                got = task.run(**waiter_kwargs)
            finally:
                task.pop_request()
        assert got == {"status": "failed"}
        row = self._row(sync_mongo, waiter_kwargs)
        assert row["status"] == "error"  # not left claimed with nothing scheduled
        assert "bad task routing" in row["error"]
        activity = sync_mongo.activity_event.find_one({"workflow_session_id": out["session_id"]})
        assert activity["status"] == "failed"

    async def test_late_redelivery_fails_the_run_instead_of_starting_it(self, env, sync_mongo):
        import time

        out, waiter_kwargs = await self._ready_run(env, sync_mongo)
        late = {**waiter_kwargs, "deadline": time.time() - 31 * 60}  # 12 h later, say
        got, celery = _run_waiter(sync_mongo, late)
        assert got == {"status": "failed"}
        celery.send_task.assert_not_called()
        row = self._row(sync_mongo, waiter_kwargs)
        assert row["status"] == "error" and "did not resume" in row["error"]
        assert row["error_payload"]["code"] == "uploaded_documents_check_stopped"

    async def test_just_past_the_deadline_with_text_read_still_starts(self, env, sync_mongo):
        import time

        _, waiter_kwargs = await self._ready_run(env, sync_mongo)
        got, celery = _run_waiter(sync_mongo, {**waiter_kwargs, "deadline": time.time() - 60})
        assert got == {"status": "dispatched"}
        celery.send_task.assert_called_once()

    async def test_late_redelivery_fails_a_dead_claim_instead_of_taking_it_over(self, env, sync_mongo):
        import datetime
        import time

        from bson import ObjectId

        from app.tasks import mgmt_upload_tasks as t

        _, waiter_kwargs = await self._ready_run(env, sync_mongo)
        assert t._claim(sync_mongo, "workflow", waiter_kwargs["record_id"])
        old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=12)
        sync_mongo.workflow_result.update_one(
            {"_id": ObjectId(waiter_kwargs["record_id"])}, {"$set": {"upload_dispatch.claimed_at": old}},
        )
        got, celery = _run_waiter(sync_mongo, {**waiter_kwargs, "deadline": time.time() - 3600})
        assert got == {"status": "failed"}
        celery.send_task.assert_not_called()
        assert self._row(sync_mongo, waiter_kwargs)["status"] == "error"

    async def test_sweep_fails_runs_and_queries_waiting_past_the_deadline(self, env, sync_mongo):
        import datetime

        from bson import ObjectId

        from app.models.knowledge_query import KnowledgeQuery
        from app.tasks import activity_tasks

        out, waiter_kwargs = await self._ready_run(env, sync_mongo)
        fresh, fresh_kwargs = await self._ready_run(env, sync_mongo)
        now = datetime.datetime.now(datetime.timezone.utc)
        # 75 min deadline + 30 min margin: 2 h is overdue, the fresh one isn't.
        sync_mongo.workflow_result.update_one(
            {"_id": ObjectId(waiter_kwargs["record_id"])},
            {"$set": {"start_time": now - datetime.timedelta(hours=2)}},
        )
        # An ordinary queued run (not waiting on files) of the same age is left alone.
        sync_mongo.workflow_result.insert_one({
            "session_id": "plain", "status": "queued", "current_step_name": None,
            "start_time": now - datetime.timedelta(hours=2),
        })
        overdue_q = KnowledgeQuery(kb_uuid="kb", user_id=ISSUER, question="Q?",
                                   status="waiting_for_documents",
                                   created_at=now - datetime.timedelta(hours=2))
        await overdue_q.insert()
        with (
            patch.object(activity_tasks, "_get_db", return_value=sync_mongo),
            patch("app.services.failure_notifications.notify_workflow_failed"),
        ):
            activity_tasks.reap_stale_workflow_runs_task.run()

        row = self._row(sync_mongo, waiter_kwargs)
        assert row["status"] == "error" and "did not resume within 75 minutes" in row["error"]
        activity = sync_mongo.activity_event.find_one({"workflow_session_id": out["session_id"]})
        assert activity["status"] == "failed"
        assert self._row(sync_mongo, fresh_kwargs)["status"] == "queued"
        assert sync_mongo.workflow_result.find_one({"session_id": "plain"})["status"] == "queued"
        q = sync_mongo.knowledge_query.find_one({"uuid": overdue_q.uuid})
        assert q["status"] == "failed" and "uploaded files" in q["error"]


class TestFinalReviewFixes:
    async def _taken_over(self, env, sync_mongo):
        """A run whose waiter claimed and sent, then (sent_at unrecorded, its
        copy still queued) was taken over after the lease and sent again."""
        import datetime

        from bson import ObjectId

        from app.tasks import mgmt_upload_tasks as t

        token, _, wf = await _seed()
        out = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run", headers={"X-API-Key": token}, files=_files("a.pdf"),
        )).json()
        waiter_kwargs = env["celery"].send_task.call_args.kwargs["kwargs"]
        _finish_extraction(sync_mongo, out["uploaded_documents"][0]["uuid"])
        result_id = waiter_kwargs["record_id"]
        first_token = t._claim(sync_mongo, "workflow", result_id)
        first = {**waiter_kwargs["dispatch"]["kwargs"], "upload_dispatch_token": first_token}
        old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)
        sync_mongo.workflow_result.update_one(
            {"_id": ObjectId(result_id)}, {"$set": {"upload_dispatch.claimed_at": old}},
        )
        got, celery = _run_waiter(sync_mongo, waiter_kwargs)
        assert got == {"status": "dispatched"}
        second = celery.send_task.call_args.kwargs["kwargs"]
        assert second["upload_dispatch_token"] != first_token
        return result_id, first, second

    @pytest.mark.parametrize("order", ["first_copy_first", "second_copy_first"])
    async def test_two_deliveries_of_a_run_execute_once(self, env, sync_mongo, order):
        from bson import ObjectId

        result_id, first, second = await self._taken_over(env, sync_mongo)
        copies = [first, second] if order == "first_copy_first" else [second, first]
        outcomes = [_deliver_run(sync_mongo, c) for c in copies]
        assert outcomes[0] == "executed"
        assert outcomes[1] == {"status": "skipped_duplicate", "result_id": result_id}
        row = sync_mongo.workflow_result.find_one({"_id": ObjectId(result_id)})
        assert row["delivery_attempts"] == 1  # the duplicate did not count a delivery
        # The owning copy redelivered (worker lost, acks_late) still resumes.
        assert _deliver_run(sync_mongo, copies[0]) == "executed"

    async def test_waiter_does_not_take_over_a_run_that_began(self, env, sync_mongo):
        import datetime

        from bson import ObjectId

        from app.tasks import mgmt_upload_tasks as t

        token, _, wf = await _seed()
        out = (await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run", headers={"X-API-Key": token}, files=_files("a.pdf"),
        )).json()
        waiter_kwargs = env["celery"].send_task.call_args.kwargs["kwargs"]
        _finish_extraction(sync_mongo, out["uploaded_documents"][0]["uuid"])
        result_id = waiter_kwargs["record_id"]
        first_token = t._claim(sync_mongo, "workflow", result_id)
        assert t.claim_run_start(sync_mongo, "workflow", result_id, first_token)
        old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)
        sync_mongo.workflow_result.update_one(
            {"_id": ObjectId(result_id)}, {"$set": {"upload_dispatch.claimed_at": old}},
        )
        got, celery = _run_waiter(sync_mongo, waiter_kwargs)
        assert got == {"status": "skipped"}
        celery.send_task.assert_not_called()
        assert t._claim(sync_mongo, "workflow", result_id, from_token=first_token) is None

    async def test_two_deliveries_of_a_kb_query_answer_once(self, env, sync_mongo):
        from app.models.knowledge import KnowledgeBase
        from app.tasks import knowledge_query_tasks as kq

        token, _, _ = await _seed()
        await KnowledgeBase(uuid="kb-dup-1", title="KB", user_id=ISSUER, status="ready").insert()
        out = (await env["client"].post(
            "/api/mgmt/v1/knowledge-bases/kb-dup-1/query", headers={"X-API-Key": token},
            files=_files("a.pdf"), data={"body": json.dumps({"question": "Within policy?"})},
        )).json()
        waiter_kwargs = env["celery"].send_task.call_args.kwargs["kwargs"]
        _finish_extraction(sync_mongo, out["uploaded_documents"][0]["uuid"])
        _, celery = _run_waiter(sync_mongo, waiter_kwargs)
        owned = celery.send_task.call_args.kwargs["kwargs"]
        duplicate = {**owned, "upload_dispatch_token": "another-dispatch"}

        task = kq.answer_kb_query_task
        with (
            patch.object(kq, "_get_db", return_value=sync_mongo),
            patch.object(kq, "_answer") as answer,
        ):
            for kwargs in (duplicate, owned, owned):
                task.push_request(retries=0)
                try:
                    task.run(**kwargs)
                finally:
                    task.pop_request()
        # The duplicate began first and owns it; the other copy (twice) stops.
        assert answer.call_count == 1


class TestRequestSizeHeldBeforeReading:
    async def test_parallel_requests_only_those_that_fit_are_read(self, env, sync_mongo):
        import asyncio

        from app.models.api_key import ApiKey
        from app.models.api_upload_usage import ApiUploadUsage
        from app.services.mgmt_uploads import UploadError, reserve_request

        _, key, _ = await _seed()
        settings = env["settings"]  # 50 MB an hour
        declared = 20 * 1024 * 1024

        async def one():
            try:
                return await reserve_request(await ApiKey.get(key.id), declared, settings)
            except UploadError as e:
                return e.status_code

        results = await asyncio.gather(*(one() for _ in range(6)))
        held = [r for r in results if not isinstance(r, int)]
        assert len(held) == 2 and results.count(429) == 4
        assert await ApiUploadUsage.find(ApiUploadUsage.api_key_id == str(key.id)).count() == 2

    async def test_key_at_its_file_allowance_is_429_before_reading(self, env, sync_mongo):
        import datetime

        from app.models.api_upload_usage import ApiUploadUsage

        token, key, wf = await _seed()
        await ApiUploadUsage(  # the hour's 3 files used
            api_key_id=str(key.id), files=3, bytes=10,
            created_at=datetime.datetime.now(datetime.timezone.utc),
        ).insert()
        with patch("starlette.requests.Request.form") as form:
            resp = await env["client"].post(
                f"/api/mgmt/v1/workflows/{wf.id}/run",
                headers={"X-API-Key": token}, files=_files("a.pdf"),
            )
        assert resp.status_code == 429
        assert int(resp.headers["retry-after"]) >= 1
        form.assert_not_called()
        assert await ApiUploadUsage.find(ApiUploadUsage.api_key_id == str(key.id)).count() == 1

    async def test_over_the_request_cap_is_413_before_reading(self, env, sync_mongo):
        from app.models.api_upload_usage import ApiUploadUsage
        from app.services.mgmt_uploads import max_request_bytes

        token, key, wf = await _seed()
        with patch("starlette.requests.Request.form") as form:
            resp = await env["client"].post(
                f"/api/mgmt/v1/workflows/{wf.id}/run",
                headers={
                    "X-API-Key": token,
                    "Content-Type": "multipart/form-data; boundary=x",
                    "Content-Length": str(max_request_bytes(env["settings"]) + 1),
                },
                content=b"",
            )
        assert resp.status_code == 413
        form.assert_not_called()
        assert await ApiUploadUsage.find(ApiUploadUsage.api_key_id == str(key.id)).count() == 0

    async def test_held_size_becomes_the_files_bytes(self, env, sync_mongo):
        from app.models.api_upload_usage import ApiUploadUsage

        token, key, wf = await _seed()
        resp = await env["client"].post(
            f"/api/mgmt/v1/workflows/{wf.id}/run",
            headers={"X-API-Key": token}, files=_files("a.pdf", "b.pdf", data=PDF),
        )
        assert resp.status_code == 200, resp.text
        [row] = await ApiUploadUsage.find(ApiUploadUsage.api_key_id == str(key.id)).to_list()
        assert (row.files, row.bytes) == (2, 2 * len(PDF))

    async def test_refused_request_gives_its_held_size_back(self, env, sync_mongo):
        from app.models.api_upload_usage import ApiUploadUsage

        token, key, wf = await _seed()
        for files in (_files("bad.exe", data=b"MZ"), []):  # refused type; no files at all
            await env["client"].post(
                f"/api/mgmt/v1/workflows/{wf.id}/run",
                headers={"X-API-Key": token}, files=files or {"x": ("", b"")},
            )
        resp = await env["client"].post(
            "/api/mgmt/v1/workflows/000000000000000000000000/run",
            headers={"X-API-Key": token}, files=_files("a.pdf"),
        )
        assert resp.status_code == 404
        assert await ApiUploadUsage.find(ApiUploadUsage.api_key_id == str(key.id)).count() == 0


class TestKnowledgeQueryWithFiles:
    async def test_upload_wait_then_query(self, env, sync_mongo):
        from app.models.knowledge import KnowledgeBase

        token, _, _ = await _seed()
        kb = KnowledgeBase(uuid="kb-upload-1", title="Travel policy", user_id=ISSUER, status="ready")
        await kb.insert()
        resp = await env["client"].post(
            "/api/mgmt/v1/knowledge-bases/kb-upload-1/query",
            headers={"X-API-Key": token},
            files=_files("budget.pdf"),
            data={"body": json.dumps({"question": "Is the travel line within policy?"})},
        )
        assert resp.status_code == 200, resp.text
        out = resp.json()
        assert out["status"] == "waiting_for_documents"
        [up] = out["uploaded_documents"]
        row = sync_mongo.knowledge_query.find_one({"uuid": out["query_id"]})
        assert row["document_uuids"] == [up["uuid"]]
        env["kb_celery"].send_task.assert_not_called()

        polled = (await env["client"].get(
            f"/api/mgmt/v1/knowledge-bases/queries/{out['query_id']}", headers={"X-API-Key": token},
        )).json()
        assert polled["status"] == "waiting_for_documents"

        waiter_kwargs = env["celery"].send_task.call_args.kwargs["kwargs"]
        _finish_extraction(sync_mongo, up["uuid"])
        got, celery = _run_waiter(sync_mongo, waiter_kwargs)
        assert got == {"status": "dispatched"}
        assert celery.send_task.call_args.args == ("tasks.kb.answer_query",)
        sent = celery.send_task.call_args.kwargs["kwargs"]
        assert sent["query_uuid"] == out["query_id"]
        assert sent["upload_dispatch_token"]
        assert sync_mongo.knowledge_query.find_one({"uuid": out["query_id"]})["status"] == "queued"

    async def test_json_query_unchanged(self, env, sync_mongo):
        from app.models.knowledge import KnowledgeBase

        token, _, _ = await _seed(scopes=("knowledge:query",))
        await KnowledgeBase(uuid="kb-upload-2", title="KB", user_id=ISSUER, status="ready").insert()
        resp = await env["client"].post(
            "/api/mgmt/v1/knowledge-bases/kb-upload-2/query",
            headers={"X-API-Key": token},
            json={"question": "What is the per diem?"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "queued"
        assert "uploaded_documents" not in resp.json()
        env["kb_celery"].send_task.assert_called_once()
