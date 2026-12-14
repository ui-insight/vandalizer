"""Start a management API run or query once its uploaded files are read.

Files sent with ``POST /api/mgmt/v1/workflows/{id}/run`` or
``.../knowledge-bases/{uuid}/query`` go through the normal upload pipeline;
their text arrives minutes later. The request records the run (or query)
straight away and queues this task, which checks the files every few seconds
(a Celery retry with a countdown, so no worker sits blocked) and then:

- every file has text: starts the run's own task, under the task id the run
  record already holds (cancel revokes that id);
- a file finished with no text, or was deleted: fails the run, naming the
  file and the reason extraction gave;
- the files are still being read at the deadline: fails the run, saying so.

The run is never left waiting with nothing coming. Uses pymongo (sync), like
the other worker tasks.
"""

from __future__ import annotations

import datetime
import logging
import time

from celery.exceptions import Retry

from app.celery_app import celery_app
from app.services.mgmt_uploads import AWAIT_TASK, WAIT_STEP_NAME, WAITING_STATUS

logger = logging.getLogger(__name__)

# The same in-progress stages the document reaper watches.
_IN_PROGRESS = ("layout", "extracting", "ocr", "security", "readying")


def _get_db():
    from app.tasks import get_sync_db

    return get_sync_db()


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _poll_delay(retries: int) -> int:
    return min(5 * (retries + 1), 30)


def classify_uploads(db, document_uuids: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """``(still_reading, failed)``: titles still being read, and
    ``(title, reason)`` for files that finished with no usable text."""
    reading: list[str] = []
    failed: list[tuple[str, str]] = []
    for uuid in document_uuids:
        doc = db.smart_document.find_one(
            {"uuid": uuid},
            {"raw_text": 1, "processing": 1, "title": 1, "task_status": 1,
             "error_message": 1, "soft_deleted": 1},
        )
        if not doc or doc.get("soft_deleted"):
            failed.append((uuid, "the file was deleted before its text was read"))
            continue
        title = doc.get("title") or uuid
        if doc.get("task_status") == "error":
            failed.append((title, doc.get("error_message") or "text extraction failed"))
        elif doc.get("processing"):
            reading.append(title)
        elif doc.get("raw_text"):
            continue
        elif doc.get("task_status") in _IN_PROGRESS:
            reading.append(title)
        else:
            failed.append((title, doc.get("error_message") or "no readable text was found in it"))
    return reading, failed


def _titles(names: list[str]) -> str:
    shown = ", ".join(names[:3])
    if len(names) > 3:
        shown += f", and {len(names) - 3} more"
    return shown


def _still_waiting(db, kind: str, record_id: str) -> bool:
    """False once the run left the waiting state (cancelled, or failed)."""
    if kind == "workflow":
        from bson import ObjectId

        row = db.workflow_result.find_one(
            {"_id": ObjectId(record_id)}, {"status": 1, "current_step_name": 1},
        )
        return bool(row and row.get("status") == "queued" and row.get("current_step_name") == WAIT_STEP_NAME)
    row = db.knowledge_query.find_one({"uuid": record_id}, {"status": 1})
    return bool(row and row.get("status") == WAITING_STATUS)


def _fail(db, kind: str, record_id: str, activity_id: str | None, message: str, code: str, docs: list[str]) -> None:
    if kind == "workflow":
        from app.tasks.workflow_tasks import _mark_workflow_failed

        _mark_workflow_failed(
            db, record_id, activity_id, message,
            error_payload={"code": code, "documents": docs[:20]},
        )
        from bson import ObjectId

        db.workflow_result.update_one(
            {"_id": ObjectId(record_id)},
            {"$set": {"current_step_name": None, "current_step_detail": None}},
        )
        return
    db.knowledge_query.update_one(
        {"uuid": record_id},
        {"$set": {"status": "failed", "error": message, "completed_at": _now()}},
    )


def _heartbeat(db, kind: str, record_id: str, activity_id: str | None, reading: list[str], total: int) -> None:
    """Show progress, and keep the activity reaper from taking a long OCR
    wait for a dead run."""
    if kind != "workflow":
        return
    from bson import ObjectId

    done = total - len(reading)
    db.workflow_result.update_one(
        {"_id": ObjectId(record_id)},
        {"$set": {"current_step_detail": f"{done} of {total} uploaded file(s) read"}},
    )
    if activity_id:
        try:
            db.activity_event.update_one(
                {"_id": ObjectId(activity_id)}, {"$set": {"last_updated_at": _now()}},
            )
        except Exception:
            logger.debug("Could not touch activity %s", activity_id, exc_info=True)


def _release(db, kind: str, record_id: str) -> None:
    """Leave the waiting state just before the run's own task is queued."""
    if kind == "workflow":
        from bson import ObjectId

        db.workflow_result.update_one(
            {"_id": ObjectId(record_id)},
            {"$set": {"current_step_name": None, "current_step_detail": None}},
        )
        return
    db.knowledge_query.update_one(
        {"uuid": record_id, "status": WAITING_STATUS}, {"$set": {"status": "queued"}},
    )


@celery_app.task(bind=True, name=AWAIT_TASK, max_retries=None, acks_late=True)
def await_uploaded_documents(
    self,
    *,
    kind: str,
    record_id: str,
    document_uuids: list[str],
    deadline: float,
    dispatch: dict,
    wait_minutes: int = 75,
    activity_id: str | None = None,
):
    what = "run" if kind == "workflow" else "query"
    db = _get_db()
    try:
        if not _still_waiting(db, kind, record_id):
            return {"status": "skipped"}

        reading, failed = classify_uploads(db, document_uuids)
        if failed:
            names = [t for t, _ in failed]
            reasons = "; ".join(f"{t}: {r}" for t, r in failed[:3])
            _fail(
                db, kind, record_id, activity_id,
                f"The {what} did not start: the text of the uploaded file(s) "
                f"{_titles(names)} could not be read ({reasons}). Fix or replace "
                "the file and send the request again.",
                "uploaded_documents_unreadable", names,
            )
            return {"status": "failed"}

        if reading:
            if time.time() >= deadline:
                _fail(
                    db, kind, record_id, activity_id,
                    f"The {what} did not start: text extraction of the uploaded "
                    f"file(s) {_titles(reading)} did not finish within {wait_minutes} "
                    "minutes. The files are in this key's API uploads folder; check "
                    "them there, then send the request again.",
                    "uploaded_documents_timeout", reading,
                )
                return {"status": "failed"}
            _heartbeat(db, kind, record_id, activity_id, reading, len(document_uuids))
            raise self.retry(countdown=_poll_delay(self.request.retries))

        _release(db, kind, record_id)
        celery_app.send_task(
            dispatch["name"],
            kwargs=dispatch["kwargs"],
            queue=dispatch["queue"],
            task_id=dispatch["task_id"],
        )
        return {"status": "dispatched"}
    except Retry:
        raise
    except Exception as e:
        # A waiter that dies leaves the run waiting for nothing: fail it.
        logger.exception("Waiting for uploaded documents failed (%s %s)", kind, record_id)
        try:
            _fail(
                db, kind, record_id, activity_id,
                f"The {what} did not start: checking the uploaded files failed ({e}). "
                "Send the request again.",
                "uploaded_documents_check_failed", [],
            )
        except Exception:
            logger.exception("Could not mark %s %s failed", kind, record_id)
        return {"status": "failed"}
