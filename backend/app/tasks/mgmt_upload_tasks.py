"""Start a management API run or query once its uploaded files are read.

Files sent with ``POST /api/mgmt/v1/workflows/{id}/run`` or
``.../knowledge-bases/{uuid}/query`` go through the normal upload pipeline;
their text arrives minutes later. The request records the run (or query)
straight away and queues this task, which checks the files every few seconds
(a Celery retry with a countdown, so no worker sits blocked) and then:

- every file has text: claims the record (moves it out of waiting, so a
  redelivered copy of this task does nothing) and starts the run's own task,
  under the task id the run record already holds (cancel revokes that id);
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
from app.services.mgmt_uploads import (
    AWAIT_TASK,
    WAIT_STEP_NAME,
    WAITING_STATUS,
    document_text_state,
)
from app.tasks import TRANSIENT_EXCEPTIONS

logger = logging.getLogger(__name__)

def _get_db():
    from app.tasks import get_sync_db

    return get_sync_db()


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _poll_delay(retries: int) -> int:
    return min(5 * (retries + 1), 30)


def _waiter_transient_exceptions() -> tuple[type[BaseException], ...]:
    """Errors worth another check rather than a failed run: the task
    package's transient set, plus a lost Mongo connection and a broker
    that refused the dispatch."""
    excs: list[type[BaseException]] = list(TRANSIENT_EXCEPTIONS)
    try:
        from pymongo.errors import ConnectionFailure

        excs.append(ConnectionFailure)
    except ImportError:  # pragma: no cover
        pass
    try:
        from kombu.exceptions import OperationalError

        excs.append(OperationalError)
    except ImportError:  # pragma: no cover
        pass
    return tuple(excs)


_TRANSIENT = _waiter_transient_exceptions()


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
        state = document_text_state(doc)
        if state == "reading":
            reading.append(title)
        elif state == "failed":
            reason = doc.get("error_message") or (
                "text extraction failed" if doc.get("task_status") == "error"
                else "no readable text was found in it"
            )
            failed.append((title, reason))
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


def _fail(db, kind: str, record_id: str, activity_id: str | None, message: str, code: str, docs: list[str]) -> bool:
    """Fail the run or query, only if it is still waiting: a user who
    cancelled it meanwhile keeps "canceled", and gets no failure bell.
    Returns whether it was failed here."""
    if kind == "workflow":
        from bson import ObjectId

        payload = {"code": code, "documents": docs[:20]}
        hit = db.workflow_result.update_one(
            {"_id": ObjectId(record_id), "status": "queued", "current_step_name": WAIT_STEP_NAME},
            {"$set": {
                "status": "error", "error": message, "error_payload": payload,
                "current_step_name": None, "current_step_detail": None,
            }},
        )
        if not hit.matched_count:
            return False
        # Now ours to report: the activity rail entry and the bell.
        from app.tasks.workflow_tasks import _mark_workflow_failed

        _mark_workflow_failed(db, record_id, activity_id, message, error_payload=payload)
        return True
    hit = db.knowledge_query.update_one(
        {"uuid": record_id, "status": WAITING_STATUS},
        {"$set": {"status": "failed", "error": message, "completed_at": _now()}},
    )
    return bool(hit.matched_count)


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


def _claim(db, kind: str, record_id: str) -> bool:
    """Move the record out of waiting, atomically, before dispatching.

    Only the delivery whose update matches dispatches: a redelivery of this
    task (worker lost before the ack, or after the send) finds the record no
    longer waiting and stops, so the run is never started twice.
    """
    if kind == "workflow":
        from bson import ObjectId

        hit = db.workflow_result.update_one(
            {"_id": ObjectId(record_id), "status": "queued", "current_step_name": WAIT_STEP_NAME},
            {"$set": {"current_step_name": None, "current_step_detail": None}},
        )
    else:
        hit = db.knowledge_query.update_one(
            {"uuid": record_id, "status": WAITING_STATUS}, {"$set": {"status": "queued"}},
        )
    return bool(hit.matched_count)


def _unclaim(db, kind: str, record_id: str) -> None:
    """Put a claimed record back to waiting after a dispatch that failed,
    unless something (a cancel) has moved it on since."""
    if kind == "workflow":
        from bson import ObjectId

        db.workflow_result.update_one(
            {"_id": ObjectId(record_id), "status": "queued", "current_step_name": None},
            {"$set": {"current_step_name": WAIT_STEP_NAME}},
        )
        return
    db.knowledge_query.update_one(
        {"uuid": record_id, "status": "queued"}, {"$set": {"status": WAITING_STATUS}},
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
    db = None
    try:
        db = _get_db()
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

        # Claim, then dispatch: the record is the guard against a second
        # start. A dispatch that fails puts the record back and checks again.
        if not _claim(db, kind, record_id):
            return {"status": "skipped"}
        try:
            celery_app.send_task(
                dispatch["name"],
                kwargs=dispatch["kwargs"],
                queue=dispatch["queue"],
                task_id=dispatch["task_id"],
            )
        except BaseException:
            _unclaim(db, kind, record_id)
            raise
    except Retry:
        raise
    except _TRANSIENT as e:
        # A database or broker blip: check again, until the deadline.
        if time.time() < deadline:
            logger.warning("Waiting for uploads (%s %s) hit a transient error: %s", kind, record_id, e)
            raise self.retry(countdown=_poll_delay(self.request.retries))
        return _fail_unexpected(db, kind, record_id, activity_id, what, e)
    except Exception as e:
        # A waiter that dies leaves the run waiting for nothing: fail it.
        logger.exception("Waiting for uploaded documents failed (%s %s)", kind, record_id)
        return _fail_unexpected(db, kind, record_id, activity_id, what, e)

    return {"status": "dispatched"}


def _fail_unexpected(db, kind, record_id, activity_id, what, e) -> dict:
    try:
        _fail(
            db if db is not None else _get_db(), kind, record_id, activity_id,
            f"The {what} did not start: checking the uploaded files failed ({e}). "
            "Send the request again.",
            "uploaded_documents_check_failed", [],
        )
    except Exception:
        logger.exception("Could not mark %s %s failed", kind, record_id)
    return {"status": "failed"}
