"""Files sent with a management API run or query.

``POST /api/mgmt/v1/workflows/{id}/run`` and
``POST /api/mgmt/v1/knowledge-bases/{uuid}/query`` take files as multipart
form data as well as JSON. This module is everything between the parsed
request and the run:

- **Permission.** Sending files needs the ``documents:upload`` scope as well
  as the run or query scope.
- **Validation.** Each file goes through ``file_service.upload_document``, the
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

import base64
import datetime
import logging
import time
import uuid as uuid_mod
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


def has_upload_scope(api_key: ApiKey) -> bool:
    return UPLOAD_SCOPE in api_key.scopes or "*" in api_key.scopes


def require_upload_scope(api_key: ApiKey) -> None:
    if not has_upload_scope(api_key):
        raise UploadError(403, f"API key missing required scope: {UPLOAD_SCOPE}")


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------

async def _window_usage(api_key_id: str, since: datetime.datetime) -> tuple[int, int, datetime.datetime | None]:
    """Files and bytes the key sent since ``since``, and its oldest record."""
    rows = await ApiUploadUsage.get_motor_collection().aggregate([
        {"$match": {"api_key_id": api_key_id, "created_at": {"$gte": since}}},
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


async def precheck_volume(api_key: ApiKey, incoming_bytes: int, settings: Settings) -> None:
    """Refuse a request whose declared size alone would pass the hourly byte
    limit, before its body is read. ``reserve_volume`` does the real count."""
    max_bytes = settings.mgmt_upload_max_mb_per_hour * 1024 * 1024
    if incoming_bytes <= 0:
        return
    since = datetime.datetime.now(datetime.timezone.utc) - USAGE_WINDOW
    _, used_bytes, oldest = await _window_usage(str(api_key.id), since)
    if used_bytes + incoming_bytes > max_bytes:
        raise _limit_error(settings, oldest, "this request would pass the hourly size limit")


async def reserve_volume(api_key: ApiKey, files: int, nbytes: int, settings: Settings) -> ApiUploadUsage:
    """Count this request's files against the key's hourly limits.

    Records first, then sums, so two requests racing for the last of the
    allowance cannot both pass: a request that finds the total over the
    limit takes its own record back out and is refused.
    """
    record = ApiUploadUsage(api_key_id=str(api_key.id), files=files, bytes=nbytes)
    await record.insert()
    since = record.created_at - USAGE_WINDOW
    used_files, used_bytes, oldest = await _window_usage(str(api_key.id), since)
    over_files = used_files > settings.mgmt_upload_max_files_per_hour
    over_bytes = used_bytes > settings.mgmt_upload_max_mb_per_hour * 1024 * 1024
    if over_files or over_bytes:
        await record.delete()
        raise _limit_error(
            settings, oldest,
            "too many files this hour" if over_files else "too much data this hour",
        )
    return record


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
    current = api_key.upload_folder_uuid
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


async def store_uploads(
    files: list[IncomingFile],
    *,
    api_key: ApiKey,
    user: User,
    settings: Settings,
    ip_address: str | None = None,
) -> list[StoredUpload]:
    """Validate, count and store the files; return the documents they became.

    Raises UploadError. Nothing is stored unless every file passes the type
    and size rules and the request fits the key's limits. A file refused
    later (its bytes don't match its extension, a damaged workbook) fails the
    request; files before it in the same request are already stored and stay
    in the folder.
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

    await reserve_volume(api_key, len(files), total, settings)
    folder_uuid = await ensure_upload_folder(api_key, user)

    stored: list[StoredUpload] = []
    for f in files:
        name = (f.filename or "").strip()
        data = await f.read()
        blob = base64.b64encode(data).decode("ascii")
        try:
            result = await file_service.upload_document(
                blob=blob, filename=name, raw_extension=_extension(name),
                user=user, settings=settings, folder=folder_uuid,
            )
            if result.get("exists") and result.get("changed") is not False:
                # A different file (or one that could not be compared) has
                # this name in the folder. Running on the stored copy would
                # answer about the wrong file, so store this one beside it.
                result = await file_service.upload_document(
                    blob=blob, filename=_renamed(name), raw_extension=_extension(name),
                    user=user, settings=settings, folder=folder_uuid,
                )
        except ValueError as e:
            raise UploadError(400, f"{name}: {e}")
        doc = await SmartDocument.find_one(SmartDocument.uuid == result["uuid"])
        stored.append(StoredUpload(
            uuid=result["uuid"],
            title=doc.title if doc else name,
            reused=bool(result.get("exists")),
        ))

    await audit_service.log_event(
        action=f"mgmt.{UPLOAD_SCOPE}",
        actor_user_id=str(api_key.id),
        actor_type="api_key",
        resource_type="document",
        resource_id=folder_uuid,
        detail={
            "key_name": api_key.name,
            "files": len(files),
            "bytes": total,
            "document_uuids": [s.uuid for s in stored],
        },
        ip_address=ip_address,
    )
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
