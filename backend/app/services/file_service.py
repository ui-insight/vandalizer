import asyncio
import base64
import io
import logging
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings
from app.models.document import SmartDocument
from app.models.folder import SmartFolder
from app.models.user import User
from app.services import access_control, audit_service
from app.utils.file_validation import (
    TEXT_EXTS,
    is_allowed_file,
    is_valid_file_content,
    unreadable_text_message,
)
from werkzeug.utils import secure_filename

logger = logging.getLogger(__name__)


@dataclass
class DownloadResult:
    data: bytes
    extension: str
    title: str


def _safe_resolve(settings: Settings, relative_path: str) -> Path | None:
    root = Path(settings.upload_dir).resolve()
    target = (root / relative_path).resolve()
    if not target.is_relative_to(root):
        return None
    return target


class _Base64Upload:
    """An upload sent as base64 text (the in-app upload). Decoded on demand,
    exactly as upload_document always did."""

    def __init__(self, blob: str):
        self.blob = blob

    def size(self) -> tuple[int, bool]:
        # base64 expands ~4/3x: an estimate, checked again after decoding.
        return len(self.blob) * 3 // 4, True

    async def data(self) -> bytes:
        try:
            return base64.b64decode(self.blob, validate=True)
        except (ValueError, TypeError):
            raise ValueError("Invalid base64 string.")

    async def content_ok(self, data: bytes, extension: str) -> bool:
        return is_valid_file_content(data, extension)


class _BytesUpload:
    """An upload already in bytes (the management API's multipart files):
    no base64 round trip, and the content check off the event loop."""

    def __init__(self, data: bytes):
        self._data = data

    def size(self) -> tuple[int, bool]:
        return len(self._data), False

    async def data(self) -> bytes:
        return self._data

    async def content_ok(self, data: bytes, extension: str) -> bool:
        return await asyncio.to_thread(is_valid_file_content, data, extension)


async def _differs_from_stored(
    existing: SmartDocument, blob: "str | _Base64Upload | _BytesUpload", settings: Settings
) -> bool | None:
    """Whether an upload's bytes differ from the stored file of the same name.

    None when the stored file can't be read, so the caller reports "not
    updated" without claiming either way.
    """
    source = _Base64Upload(blob) if isinstance(blob, str) else blob
    uploaded = await source.data()
    stored_path = existing.path or existing.downloadpath
    if not stored_path:
        return None
    from app.services.storage import get_storage

    try:
        stored = await get_storage(settings).read(str(stored_path))
    except Exception:
        logger.warning("Could not read stored file for %s to compare an upload", existing.uuid)
        return None
    return stored != uploaded


def check_upload_allowed(
    filename: str,
    raw_extension: str,
    size_bytes: int,
    settings: Settings,
    *,
    estimated: bool = False,
) -> None:
    """The type and size rules every upload must pass. Raises ValueError.

    ``upload_document`` applies them; callers that receive a file another way
    (the management API's multipart uploads) call this first, so a file that
    would be refused is refused before it is read into memory.
    """
    extension = raw_extension.lower().lstrip(".")
    if not is_allowed_file(secure_filename(filename)):
        raise ValueError(f"File type '{extension}' is not allowed.")
    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    if size_bytes > max_bytes:
        raise ValueError(
            f"File too large: {'estimated ' if estimated else ''}"
            f"{size_bytes / (1024 * 1024):.1f}MB "
            f"exceeds {settings.max_upload_size_mb}MB limit."
        )


async def upload_document(
    blob: str,
    filename: str,
    raw_extension: str,
    user: User,
    settings: Settings,
    folder: str | None = None,
    root_folder_name: str | None = None,
) -> dict:
    """Store an upload sent as base64 text (the in-app upload)."""
    return await _upload_document(
        _Base64Upload(blob), filename, raw_extension, user, settings, folder, root_folder_name,
    )


async def upload_document_bytes(
    data: bytes,
    filename: str,
    raw_extension: str,
    user: User,
    settings: Settings,
    folder: str | None = None,
) -> dict:
    """``upload_document`` for a file already in bytes: the same checks and
    the same result, without base64-encoding it to decode it again."""
    return await _upload_document(_BytesUpload(data), filename, raw_extension, user, settings, folder)


async def _upload_document(
    source: "_Base64Upload | _BytesUpload",
    filename: str,
    raw_extension: str,
    user: User,
    settings: Settings,
    folder: str | None = None,
    root_folder_name: str | None = None,
) -> dict:
    safe_name = secure_filename(filename)
    extension = raw_extension.lower().lstrip(".")
    user_id = user.user_id

    # Pre-decode size estimate (base64 expands ~4/3x) — cheap check before DB queries
    size, estimated = source.size()
    check_upload_allowed(filename, raw_extension, size, settings, estimated=estimated)
    max_bytes = settings.max_upload_size_mb * 1024 * 1024

    target_folder = folder
    parent_folder: SmartFolder | None = None
    team_id: str | None = None

    if target_folder and target_folder != "0":
        parent_folder = await access_control.get_authorized_folder(target_folder, user)
        if not parent_folder:
            raise ValueError("Folder not found.")
        team_id = parent_folder.team_id

    if root_folder_name:
        new_folder = SmartFolder(
            title=root_folder_name,
            user_id=user_id if not team_id else None,
            parent_id=folder or "0",
            uuid=uuid.uuid4().hex,
            team_id=team_id,
        )
        await new_folder.insert()
        target_folder = new_folder.uuid

    if not target_folder:
        target_folder = "0"

    # De-duplicate
    if team_id:
        existing = await SmartDocument.find_one(
            SmartDocument.title == safe_name,
            SmartDocument.team_id == team_id,
            SmartDocument.folder == target_folder,
            SmartDocument.soft_deleted != True,  # noqa: E712
        )
    else:
        existing = await SmartDocument.find_one(
            SmartDocument.title == safe_name,
            SmartDocument.user_id == user_id,
            SmartDocument.folder == target_folder,
            SmartDocument.soft_deleted != True,  # noqa: E712
        )
    if existing:
        # Nothing is stored or replaced. ``changed`` lets the page tell the
        # person whether what they just chose differs from what is here:
        # treating a revised file as "already uploaded" opened the old copy as
        # if the upload had worked (support ticket).
        return {
            "complete": True,
            "exists": True,
            "uuid": existing.uuid,
            "changed": await _differs_from_stored(existing, source, settings),
        }

    uid = uuid.uuid4().hex.upper()

    file_data = await source.data()

    # Post-decode exact size check
    if len(file_data) > max_bytes:
        raise ValueError(
            f"File too large: {len(file_data) / (1024 * 1024):.1f}MB "
            f"exceeds {settings.max_upload_size_mb}MB limit."
        )

    if not await source.content_ok(file_data, extension):
        if extension.lower().lstrip(".") in TEXT_EXTS:
            raise ValueError(unreadable_text_message(extension))
        raise ValueError("File content does not match its extension.")
    if extension.lower() == "xlsx":
        # The container check above only looks for an xl/ folder; a truncated
        # or corrupted workbook passes it and then fails extraction for good.
        # Refuse it here, with the reason, instead of storing a dead document.
        from app.services.document_readers import describe_damaged_workbook

        damaged = await asyncio.to_thread(describe_damaged_workbook, io.BytesIO(file_data))
        if damaged:
            raise ValueError(damaged)

    # Save file via storage backend
    from app.services.storage import get_storage

    storage = get_storage(settings)
    relative_path_str = f"{user_id}/{uid}.{extension}"
    await storage.write(relative_path_str, file_data)

    # Celery tasks need a local filesystem path; use public_path() for local
    # storage or write a temporary file for remote backends (e.g. S3).
    local_path = storage.public_path(relative_path_str)
    if local_path is None:
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=f".{extension}")
        tmp.write(file_data)
        tmp.close()
        local_path = tmp.name

    relative_path = Path(relative_path_str)

    document = SmartDocument(
        title=safe_name,
        processing=True,
        valid=True,
        raw_text="",
        downloadpath=str(relative_path),
        path=str(relative_path),
        extension=extension,
        uuid=uid,
        user_id=user_id,
        team_id=team_id,
        folder=target_folder,
        task_id=None,
        task_status="layout",
    )
    await document.insert()

    # Dispatch Celery tasks for extraction + validation
    from app.tasks.upload_tasks import dispatch_upload_tasks

    task_id = dispatch_upload_tasks(
        document_uuid=uid,
        extension=extension,
        document_path=local_path,
        user_id=user_id,
    )
    document.task_id = task_id
    await document.save()

    return {"complete": True, "uuid": uid, "document_id": str(document.id)}


# Spreadsheet formats the viewer can render, and the reader for each. Parsing
# happens here rather than in the browser: these are untrusted uploads rendered
# in other people's sessions, and the client-side parser that used to handle
# .csv and .xls carried two unfixable HIGH CVEs (SheetJS left npm at 0.18.5,
# and prototype pollution on a crafted workbook is exactly this path).
SHEET_EXTENSIONS = ("xlsx", "xls", "csv")


async def render_xlsx_sheets(
    doc_uuid: str, settings: Settings, *, user: User
) -> dict | None:
    """Render a spreadsheet as per-sheet JSON for the document viewer.

    Handles .xlsx (evaluating formulas), .xls and .csv. Returns None when the
    document doesn't exist, isn't a spreadsheet, or the user lacks access.
    Returns None on parser failure too — caller can decide to surface a 404 in
    either case.
    """
    doc = await access_control.get_authorized_document(doc_uuid, user)
    if not doc:
        return None

    extension = (doc.extension or "").lower().lstrip(".")
    if extension not in SHEET_EXTENSIONS:
        return None

    from app.services.storage import get_storage

    storage = get_storage(settings)
    relative_path = doc.downloadpath or doc.path
    try:
        data = await storage.read(relative_path)
    except Exception:
        return None

    from app.services.document_readers import (
        DocumentReadError,
        extract_sheet_json_from_csv,
        extract_sheet_json_from_xls,
        extract_sheet_json_from_xlsx,
    )

    readers = {
        "xlsx": extract_sheet_json_from_xlsx,
        "xls": extract_sheet_json_from_xls,
        "csv": extract_sheet_json_from_csv,
    }

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=f".{extension}")
    try:
        tmp.write(data)
        tmp.close()
        return readers[extension](tmp.name)
    except DocumentReadError:
        # A refusal with a user-facing message (a binary named .csv): the
        # router turns it into a 4xx the viewer shows, not a bare 404.
        raise
    except Exception as e:
        logger.warning("sheet-json rendering failed for %s: %s", doc_uuid, e)
        return None
    finally:
        try:
            Path(tmp.name).unlink(missing_ok=True)
        except Exception:
            pass


async def download_document(
    doc_uuid: str, settings: Settings, *, user: User
) -> DownloadResult | None:
    doc = await access_control.get_authorized_document(doc_uuid, user)
    if not doc:
        return None
    from app.services.storage import get_storage

    storage = get_storage(settings)
    relative_path = doc.downloadpath or doc.path
    try:
        data = await storage.read(relative_path)
    except Exception:
        return None
    ext = doc.extension or Path(relative_path).suffix.lstrip(".")
    return DownloadResult(data=data, extension=ext, title=doc.title or doc_uuid)


async def delete_document(
    doc_uuid: str, settings: Settings, *, user: User
) -> bool:
    doc = await access_control.get_authorized_document(doc_uuid, user, manage=True)
    if not doc:
        return False

    # The document's chunks are in the uploader's collection (a team document
    # may be deleted by someone else) and the deleter's.
    await purge_document(doc, settings, actor_user_id=user.user_id, chunk_owners=(doc.user_id, user.user_id))
    return True


async def purge_document(
    doc: SmartDocument,
    settings: Settings,
    *,
    actor_user_id: str,
    chunk_owners: tuple[str, ...],
    actor_type: str = "user",
    action: str = "document.delete",
) -> None:
    """Permanently delete *doc* and what it owns.

    The one delete path: a user deleting a file and retention hard-deleting
    one past its grace period both come here, so they remove the same things.
    """
    # Delete the stored file (best-effort — don't block DB cleanup), unless
    # another record uses it too: a workflow's output saved twice under the
    # same name, or a project copy that fell back to the source's file, is
    # one file with two records. Any other record, in any state (trashed or
    # on hold included), keeps it.
    relative_path = doc.downloadpath or doc.path
    paths = sorted({p for p in (doc.path, doc.downloadpath) if p})
    shared = None
    if relative_path:
        shared = await SmartDocument.find_one({
            "uuid": {"$ne": doc.uuid},
            "$or": [{field: {"$in": paths}} for field in ("path", "downloadpath")],
        })
    if shared is not None:
        logger.info("Kept the file of document %s: document %s uses it too", doc.uuid, shared.uuid)
    elif relative_path:
        from app.services.storage import get_storage

        storage = get_storage(settings)
        try:
            await storage.delete(relative_path)
        except Exception:
            logger.warning("Failed to delete file for document %s: %s", doc.uuid, relative_path)

    await doc.delete()
    await audit_service.log_event(
        action=action,
        actor_user_id=actor_user_id,
        actor_type=actor_type,
        resource_type="document",
        resource_id=doc.uuid,
        resource_name=doc.title,
        team_id=doc.team_id,
        detail={"folder": doc.folder},
    )
    # Last, so a slow vector store can't hold up the bookkeeping above.
    from app.services.document_manager import purge_chunks_for_documents

    await purge_chunks_for_documents([(doc.uuid, chunk_owners)])


async def rename_document(doc_uuid: str, new_title: str, *, user: User) -> bool:
    if not new_title.strip():
        raise ValueError("File name cannot be empty.")
    doc = await access_control.get_authorized_document(doc_uuid, user, manage=True)
    if not doc:
        return False
    doc.title = new_title
    if not doc.downloadpath:
        doc.downloadpath = doc.path
    await doc.save()
    return True


async def move_document(file_uuid: str, folder_id: str, *, user: User) -> bool:
    doc = await access_control.get_authorized_document(file_uuid, user, manage=True)
    if not doc:
        return False

    target_team_id: str | None = None
    if folder_id != "0":
        folder = await access_control.get_authorized_folder(folder_id, user)
        if not folder:
            return False
        target_team_id = folder.team_id

    if doc.team_id != target_team_id:
        raise ValueError("Cannot move files between personal and team folders.")

    old_folder = doc.folder
    doc.folder = folder_id
    await doc.save()

    # Re-sync the document's Project knowledge-base membership: moving a file into a
    # project's folder tree must index it into that project's implicit KB (so "chat
    # with this project" can see it instead of answering from the model's own
    # knowledge), and moving it out must drop it. Best-effort, async via Celery.
    if old_folder != folder_id:
        try:
            from app.tasks.document_tasks import sync_project_kb_on_move

            sync_project_kb_on_move.delay(doc.uuid, old_folder)
        except Exception:
            logger.warning(
                "Failed to dispatch project KB sync for moved document %s", doc.uuid
            )

    return True
