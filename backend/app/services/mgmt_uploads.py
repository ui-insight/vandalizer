"""Files sent with a management API run or query.

``POST /api/mgmt/v1/workflows/{id}/run`` and
``POST /api/mgmt/v1/knowledge-bases/{uuid}/query`` take files as multipart
form data as well as JSON. This module is everything between the parsed
request and the run:

- **Permission.** Sending files needs the ``documents:upload`` scope as well
  as the run or query scope.
- **Validation.** Each file goes through ``file_service.upload_document_bytes``
  (``upload_document`` without the base64 round trip), the
  same path as an in-app upload: the extension allow-list, the size limit,
  the content-matches-extension check. ``check_upload_allowed`` runs first on
  every file so one that would be refused is refused before any is stored.
- **Where the files land.** A folder in the key issuer's personal space, one
  per key ("API uploads (<key name>)"), created on the key's first upload and
  remembered on the key. Files stay there after the run or query.
- **Limits.** Per key, per hour, by file count and bytes (``Settings``
  ``mgmt_upload_max_*``), counted in ``ApiUploadUsage``.
- **Waiting for text.** The run or query is recorded right away and handed to
  ``tasks.workflow.await_uploaded_documents``, which starts it once the
  uploaded files' text extraction finishes, or fails it with the reason.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import logging
import time
import uuid as uuid_mod
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import PurePath
from typing import Protocol

from app.celery_app import celery_app
from app.config import Settings
from app.models.api_key import ApiKey
from app.models.api_upload_usage import ApiUploadUsage
from app.models.document import SmartDocument
from app.models.folder import SmartFolder
from app.models.user import User
from app.services import audit_service, file_service

logger = logging.getLogger(__name__)

UPLOAD_SCOPE = "documents:upload"
# The JSON ``body`` field of a multipart request also carries inline inputs
# (up to 2M characters a request).
MULTIPART_FIELD_MAX_BYTES = 16 * 1024 * 1024
# Status the management API reports for a run or query that is waiting for
# its uploaded files' text. Knowledge queries store it; workflow runs stay
# "queued" in storage (the app and the reapers know that status) and carry
# WAIT_STEP_NAME, which the API maps to this status.
WAITING_STATUS = "waiting_for_documents"
WAIT_STEP_NAME = "Waiting for uploaded files to be read"
AWAIT_TASK = "tasks.workflow.await_uploaded_documents"
FOLDER_TITLE = "API uploads"
USAGE_WINDOW = datetime.timedelta(hours=1)


class UploadError(Exception):
    """A request whose files cannot be accepted, with the HTTP status to send."""

    def __init__(self, status_code: int, detail: str, headers: dict[str, str] | None = None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.headers = headers


class IncomingFile(Protocol):
    """What this module needs of a received file (Starlette's UploadFile)."""

    filename: str | None
    size: int | None

    async def read(self, size: int = -1) -> bytes: ...


@dataclass
class StoredUpload:
    uuid: str
    title: str
    # True when a file with the same name and bytes was already in the
    # folder: that document is used, and its text is not read again.
    reused: bool

    def as_dict(self) -> dict[str, object]:
        return {"uuid": self.uuid, "title": self.title, "reused": self.reused}


# The in-progress extraction stages (as the document reaper knows them).
IN_PROGRESS_TASK_STATUSES = ("layout", "extracting", "ocr", "security", "readying")


def document_text_state(doc: dict) -> str:
    """"ready" (has text), "reading" (extraction still going) or "failed"
    (finished with no usable text), for a SmartDocument as a dict."""
    if doc.get("soft_deleted"):
        return "failed"
    if doc.get("processing"):
        return "reading"
    # Text read is text usable, whatever a later stage reported: the
    # error handler also marks task_status "error" when semantic ingestion
    # fails after raw_text was written, and the workflow engine and the KB
    # worker both read such a document's text.
    if doc.get("raw_text"):
        return "ready"
    if doc.get("task_status") == "error":
        return "failed"
    if doc.get("task_status") in IN_PROGRESS_TASK_STATUSES:
        return "reading"
    return "failed"


def has_upload_scope(api_key: ApiKey) -> bool:
    return UPLOAD_SCOPE in api_key.scopes or "*" in api_key.scopes


def require_upload_scope(api_key: ApiKey) -> None:
    if not has_upload_scope(api_key):
        raise UploadError(403, f"API key missing required scope: {UPLOAD_SCOPE}")


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------

async def _window_usage(
    api_key_id: str, since: datetime.datetime, exclude_id=None,
) -> tuple[int, int, datetime.datetime | None]:
    """Files and bytes the key sent since ``since``, and its oldest record
    (leaving out the record ``exclude_id``)."""
    match: dict = {"api_key_id": api_key_id, "created_at": {"$gte": since}}
    if exclude_id is not None:
        match["_id"] = {"$ne": exclude_id}
    rows = await ApiUploadUsage.get_motor_collection().aggregate([
        {"$match": match},
        {"$group": {
            "_id": None,
            "files": {"$sum": "$files"},
            "bytes": {"$sum": "$bytes"},
            "oldest": {"$min": "$created_at"},
        }},
    ]).to_list(length=1)
    if not rows:
        return 0, 0, None
    return int(rows[0]["files"]), int(rows[0]["bytes"]), rows[0].get("oldest")


def _limit_error(settings: Settings, oldest: datetime.datetime | None, what: str) -> UploadError:
    retry_after = int(USAGE_WINDOW.total_seconds())
    if oldest is not None:
        if oldest.tzinfo is None:
            oldest = oldest.replace(tzinfo=datetime.timezone.utc)
        frees_at = oldest + USAGE_WINDOW
        retry_after = max(1, int((frees_at - datetime.datetime.now(datetime.timezone.utc)).total_seconds()))
    return UploadError(
        429,
        f"Upload limit reached for this API key: {what}. The limits are "
        f"{settings.mgmt_upload_max_files_per_hour} files and "
        f"{settings.mgmt_upload_max_mb_per_hour} MB per hour.",
        headers={"Retry-After": str(retry_after)},
    )


def _too_large(settings: Settings, what: str) -> UploadError:
    """A request bigger than a whole hour's allowance: waiting won't help."""
    return UploadError(
        413,
        f"This request is larger than this API key may upload in an hour ({what}; "
        f"the limits are {settings.mgmt_upload_max_files_per_hour} files and "
        f"{settings.mgmt_upload_max_mb_per_hour} MB per hour). Send fewer or smaller files.",
    )


def max_request_bytes(settings: Settings) -> int:
    """The largest body a multipart request may declare: every file at the
    size limit, the JSON field at its limit, and room for the framing."""
    return (
        settings.mgmt_upload_max_files_per_request * settings.max_upload_size_mb * 1024 * 1024
        + MULTIPART_FIELD_MAX_BYTES
        + 1024 * 1024
    )


@dataclass
class UploadReservation:
    """The hourly allowance held for one request from before its body is
    read until its files are counted (``store_uploads``) or it fails."""

    api_key: ApiKey
    record: ApiUploadUsage
    settled: bool = False


async def reserve_request(api_key: ApiKey, declared_bytes: int, settings: Settings) -> UploadReservation:
    """Hold the declared body size against the key's hourly byte limit,
    before the body is read: parallel requests that together would pass it
    are refused before any of them spools to disk, not after."""
    if declared_bytes > max_request_bytes(settings):
        raise UploadError(
            413,
            f"This request is too large ({declared_bytes / (1024 * 1024):.1f} MB): at most "
            f"{settings.mgmt_upload_max_files_per_request} files of "
            f"{settings.max_upload_size_mb} MB each.",
        )
    # At least one file: a key already at its hourly file allowance is
    # refused here, before its body is read, not after.
    record = await reserve_volume(api_key, 1, declared_bytes, settings)
    return UploadReservation(api_key=api_key, record=record)


async def settle_reservation(
    reservation: UploadReservation, files: int, nbytes: int, settings: Settings,
) -> None:
    """Replace the held body size with the request's real file count and
    bytes, refusing it if the files don't fit the hour."""
    api_key = reservation.api_key
    if files > settings.mgmt_upload_max_files_per_hour:
        await release_reservation(reservation)
        raise _too_large(settings, f"{files} files")
    async with _upload_lock(api_key):
        now = datetime.datetime.now(datetime.timezone.utc)
        used_files, used_bytes, oldest = await _window_usage(
            str(api_key.id), now - USAGE_WINDOW, exclude_id=reservation.record.id,
        )
        over_files = used_files + files > settings.mgmt_upload_max_files_per_hour
        over_bytes = used_bytes + nbytes > settings.mgmt_upload_max_mb_per_hour * 1024 * 1024
        if over_files or over_bytes:
            await release_reservation(reservation)
            raise _limit_error(
                settings, oldest,
                "too many files this hour" if over_files else "too much data this hour",
            )
        reservation.record.files = files
        reservation.record.bytes = nbytes
        await reservation.record.save()


async def release_reservation(reservation: UploadReservation | None) -> None:
    """Give back an allowance the request did not use (idempotent)."""
    if reservation is None or reservation.settled:
        return
    reservation.settled = True
    await release_volume(reservation.record)


# How long one request may hold its key's upload lock (a crashed holder's
# lock lapses after this), and how long another waits for it.
_LOCK_TTL = datetime.timedelta(seconds=10)
_LOCK_WAIT_SECONDS = 5.0


@asynccontextmanager
async def _upload_lock(api_key: ApiKey):
    """Serialize one key's limit checks, so the count and the reservation
    are one step: of requests racing for the last of the allowance, exactly
    those that fit get it. Held on the key (``upload_lock_until``)."""
    coll = ApiKey.get_motor_collection()
    loop = asyncio.get_running_loop()
    give_up = loop.time() + _LOCK_WAIT_SECONDS
    while True:
        now = datetime.datetime.now(datetime.timezone.utc)
        until = now + _LOCK_TTL
        got = await coll.update_one(
            {"_id": api_key.id, "$or": [
                {"upload_lock_until": None}, {"upload_lock_until": {"$lt": now}},
            ]},
            {"$set": {"upload_lock_until": until}},
        )
        if got.modified_count == 1:
            break
        if loop.time() >= give_up:
            raise UploadError(
                429, "Another upload with this API key is being counted. Try again in a moment.",
                headers={"Retry-After": "1"},
            )
        await asyncio.sleep(0.05)
    try:
        yield
    finally:
        await coll.update_one(
            {"_id": api_key.id, "upload_lock_until": until},
            {"$set": {"upload_lock_until": None}},
        )


async def reserve_volume(api_key: ApiKey, files: int, nbytes: int, settings: Settings) -> ApiUploadUsage:
    """Count this request's files against the key's hourly limits.

    Returns the usage record, which ``release_volume`` takes back out if the
    request fails before storing anything.
    """
    if files > settings.mgmt_upload_max_files_per_hour:
        raise _too_large(settings, f"{files} files")
    if nbytes > settings.mgmt_upload_max_mb_per_hour * 1024 * 1024:
        raise _too_large(settings, f"{nbytes / (1024 * 1024):.1f} MB")
    async with _upload_lock(api_key):
        now = datetime.datetime.now(datetime.timezone.utc)
        used_files, used_bytes, oldest = await _window_usage(str(api_key.id), now - USAGE_WINDOW)
        over_files = used_files + files > settings.mgmt_upload_max_files_per_hour
        over_bytes = used_bytes + nbytes > settings.mgmt_upload_max_mb_per_hour * 1024 * 1024
        if over_files or over_bytes:
            raise _limit_error(
                settings, oldest,
                "too many files this hour" if over_files else "too much data this hour",
            )
        record = ApiUploadUsage(api_key_id=str(api_key.id), files=files, bytes=nbytes, created_at=now)
        await record.insert()
    return record


async def release_volume(record: ApiUploadUsage) -> None:
    try:
        await record.delete()
    except Exception:
        logger.warning("Could not release an upload reservation", exc_info=True)


# ---------------------------------------------------------------------------
# The key's folder
# ---------------------------------------------------------------------------

def _usable(folder: SmartFolder | None, user: User) -> bool:
    """In the issuer's personal space: not deleted, not moved to a team."""
    return bool(folder and folder.user_id == user.user_id and not folder.team_id)


async def ensure_upload_folder(api_key: ApiKey, user: User) -> str:
    """The uuid of this key's "API uploads" folder, creating it if needed.

    The folder's uuid is kept on the key, so every upload with one key lands
    in one folder even if someone renames it. If it was deleted or moved out
    of the issuer's personal space, a new one is made. Concurrent first
    uploads settle on one folder: the key is updated only if it still holds
    the value this call read, and the loser removes the folder it made.
    """
    # Read fresh: this request's copy of the key was loaded before any
    # concurrent request set the folder.
    fresh_key = await ApiKey.get(api_key.id)
    current = fresh_key.upload_folder_uuid if fresh_key else api_key.upload_folder_uuid
    if current:
        folder = await SmartFolder.find_one(SmartFolder.uuid == current)
        if _usable(folder, user):
            return current

    folder = SmartFolder(
        title=f"{FOLDER_TITLE} ({api_key.name})",
        parent_id="0",
        uuid=uuid_mod.uuid4().hex,
        user_id=user.user_id,
        team_id=None,
        created_by=user.user_id,
    )
    await folder.insert()
    claimed = await ApiKey.get_motor_collection().update_one(
        {"_id": api_key.id, "upload_folder_uuid": current},
        {"$set": {"upload_folder_uuid": folder.uuid}},
    )
    if claimed.modified_count == 1:
        api_key.upload_folder_uuid = folder.uuid
        return folder.uuid

    # Another request set the key's folder first: use that one.
    await folder.delete()
    fresh = await ApiKey.get(api_key.id)
    winner = fresh.upload_folder_uuid if fresh else None
    if winner and _usable(await SmartFolder.find_one(SmartFolder.uuid == winner), user):
        api_key.upload_folder_uuid = winner
        return winner
    raise UploadError(409, "The API uploads folder for this key changed during the request. Send it again.")


# ---------------------------------------------------------------------------
# Storing the files
# ---------------------------------------------------------------------------

def _extension(filename: str) -> str:
    return PurePath(filename).suffix.lstrip(".")


def _renamed(filename: str) -> str:
    """The same name with a short unique suffix, for a revised file that
    would otherwise collide with the stored copy of the same name."""
    path = PurePath(filename)
    return f"{path.stem}-{uuid_mod.uuid4().hex[:8]}{path.suffix}"


async def _reusable_copy(folder_uuid: str, user: User, digest: str) -> SmartDocument | None:
    """A document in the key's folder with exactly these bytes, under any
    name, whose text is read or still being read. A copy whose reading
    failed is never reused: every resend would fail the same way."""
    copies = await SmartDocument.find(
        SmartDocument.user_id == user.user_id,
        SmartDocument.folder == folder_uuid,
        SmartDocument.content_sha256 == digest,
        SmartDocument.soft_deleted != True,  # noqa: E712 - a Mongo query, not a bool test
    ).sort(-SmartDocument.created_at).to_list()
    for doc in copies:
        if document_text_state(doc.model_dump()) != "failed":
            return doc
    return None


async def _record_digest(doc: SmartDocument, digest: str) -> None:
    await doc.set({SmartDocument.content_sha256: digest})


async def _store_one(f: IncomingFile, *, user: User, settings: Settings, folder_uuid: str) -> StoredUpload:
    name = (f.filename or "").strip()
    # Starlette reads a spooled file in a worker thread; the bytes go
    # straight to storage, with no base64 round trip.
    data = await f.read()
    digest = hashlib.sha256(data).hexdigest()
    # The same bytes already sent with this key, whatever they were named
    # then (a revised file is stored renamed, so a resend of it has a new
    # name to compare to): reuse that document rather than read it again.
    same = await _reusable_copy(folder_uuid, user, digest)
    if same is not None:
        return StoredUpload(uuid=same.uuid, title=same.title, reused=True)
    try:
        result = await file_service.upload_document_bytes(
            data=data, filename=name, raw_extension=_extension(name),
            user=user, settings=settings, folder=folder_uuid,
        )
        doc = None
        if result.get("exists") and result.get("changed") is False:
            doc = await SmartDocument.find_one(SmartDocument.uuid == result["uuid"])
        # Store this file beside the one of the same name when that one is
        # a different file (or could not be compared: running on it would
        # answer about the wrong file), or the same file whose reading
        # failed: reusing it would fail every resend, e.g. after an OCR
        # outage, so the copy is read afresh.
        if result.get("exists") and (
            result.get("changed") is not False
            or doc is None
            or document_text_state(doc.model_dump()) == "failed"
        ):
            result = await file_service.upload_document_bytes(
                data=data, filename=_renamed(name), raw_extension=_extension(name),
                user=user, settings=settings, folder=folder_uuid,
            )
    except ValueError as e:
        raise UploadError(400, f"{name}: {e}")
    doc = await SmartDocument.find_one(SmartDocument.uuid == result["uuid"])
    if doc is not None and doc.content_sha256 != digest:
        # New, or an identical same-name file stored before hashes were kept.
        await _record_digest(doc, digest)
    return StoredUpload(
        uuid=result["uuid"],
        title=doc.title if doc else name,
        reused=bool(result.get("exists")),
    )


async def store_uploads(
    files: list[IncomingFile],
    *,
    api_key: ApiKey,
    user: User,
    settings: Settings,
    ip_address: str | None = None,
    held: UploadReservation | None = None,
) -> list[StoredUpload]:
    """Validate, count and store the files; return the documents they became.

    Raises UploadError. Nothing is stored unless every file passes the type
    and size rules and the request fits the key's limits. A file refused
    later (its bytes don't match its extension, a damaged workbook) fails the
    request; files before it in the same request are already stored and stay
    in the folder. A request counts against the key's limits for the files
    it stored: nothing at all if it stored none.
    """
    if not files:
        return []
    if len(files) > settings.mgmt_upload_max_files_per_request:
        raise UploadError(
            400,
            f"Too many files: {len(files)} sent, at most "
            f"{settings.mgmt_upload_max_files_per_request} per request.",
        )

    total = 0
    for f in files:
        name = (f.filename or "").strip()
        if not name:
            raise UploadError(400, "Every uploaded file needs a filename.")
        size = f.size if f.size is not None else 0
        try:
            file_service.check_upload_allowed(name, _extension(name), size, settings)
        except ValueError as e:
            raise UploadError(400, f"{name}: {e}")
        total += size

    folder_uuid = await ensure_upload_folder(api_key, user)
    if held is not None:
        await settle_reservation(held, len(files), total, settings)
        reservation = held.record
    else:
        reservation = await reserve_volume(api_key, len(files), total, settings)

    stored: list[StoredUpload] = []
    stored_bytes = 0
    try:
        for f in files:
            one = await _store_one(f, user=user, settings=settings, folder_uuid=folder_uuid)
            stored.append(one)
            stored_bytes += f.size or 0
            # One record per file as it is stored, so the files of a request
            # that fails on a later file are on record too.
            await audit_service.log_event(
                action=f"mgmt.{UPLOAD_SCOPE}",
                actor_user_id=str(api_key.id),
                actor_type="api_key",
                resource_type="document",
                resource_id=one.uuid,
                resource_name=one.title,
                detail={
                    "key_name": api_key.name,
                    "folder_uuid": folder_uuid,
                    "filename": (f.filename or "").strip(),
                    "bytes": f.size or 0,
                    "reused": one.reused,
                },
                ip_address=ip_address,
            )
    except BaseException:
        # Count what was kept: nothing, so the request does not count, or
        # the files stored before the one that failed.
        if not stored:
            await release_volume(reservation)
        else:
            try:
                reservation.files = len(stored)
                reservation.bytes = stored_bytes
                await reservation.save()
            except Exception:
                logger.warning("Could not reduce an upload reservation", exc_info=True)
        if held is not None:
            held.settled = True
        raise
    if held is not None:
        held.settled = True

    return stored


# ---------------------------------------------------------------------------
# Starting the run once the text is in
# ---------------------------------------------------------------------------

def dispatch_after_extraction(
    *,
    kind: str,
    record_id: str,
    document_uuids: list[str],
    task_name: str,
    task_kwargs: dict,
    task_id: str,
    queue: str,
    activity_id: str | None = None,
    settings: Settings | None = None,
) -> None:
    """Queue the waiter that starts ``task_name`` once the documents are read.

    ``kind`` is "workflow" (``record_id`` is the WorkflowResult id) or
    "kb_query" (the KnowledgeQuery uuid). The task keeps the id given here,
    so cancelling the run while it waits revokes the task it would start.
    """
    if settings is None:
        from app.dependencies import get_settings

        settings = get_settings()
    deadline = time.time() + settings.mgmt_upload_extraction_wait_minutes * 60
    celery_app.send_task(
        AWAIT_TASK,
        kwargs={
            "kind": kind,
            "record_id": record_id,
            "document_uuids": list(document_uuids),
            "deadline": deadline,
            "wait_minutes": settings.mgmt_upload_extraction_wait_minutes,
            "dispatch": {
                "name": task_name,
                "kwargs": task_kwargs,
                "task_id": task_id,
                "queue": queue,
            },
            "activity_id": activity_id,
        },
        queue="workflows",
    )
