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


# A claim that has not been marked sent within this long may belong to a
# waiter that died between claiming and dispatching (or between dispatching
# and saying so); a later delivery may take it over and send again. If the
# first send did go out and is only waiting in a busy queue, the run's task
# makes the duplicate harmless: whichever copy begins first owns the run
# (claim_run_start) and the other stops.
CLAIM_LEASE_SECONDS = 120

# How far past its deadline a waiter may still start the run. Past it, the
# waiter was lost (a killed worker's poll comes back only after the broker's
# visibility timeout, hours later), and the run is failed instead: by the
# late delivery itself, or by the periodic sweep (reap_overdue_upload_waits),
# whichever comes first.
LATE_MARGIN_SECONDS = 30 * 60


def _record(db, kind: str, record_id: str) -> dict | None:
    if kind == "workflow":
        from bson import ObjectId

        return db.workflow_result.find_one(
            {"_id": ObjectId(record_id)},
            {"status": 1, "current_step_name": 1, "upload_dispatch": 1, "delivery_attempts": 1},
        )
    return db.knowledge_query.find_one(
        {"uuid": record_id},
        {"status": 1, "upload_dispatch": 1, "started_at": 1, "attempts": 1},
    )


def _state(kind: str, row: dict | None) -> str:
    """"waiting" (files still to check), "claimed" (a waiter took it to
    dispatch and has not said it was sent), or "done" (sent, started,
    cancelled, failed: nothing for this task to do)."""
    if not row:
        return "done"
    if kind == "workflow":
        if row.get("status") == "queued" and row.get("current_step_name") == WAIT_STEP_NAME:
            return "waiting"
        started = bool(row.get("delivery_attempts"))
    else:
        if row.get("status") == WAITING_STATUS:
            return "waiting"
        started = bool(row.get("started_at") or row.get("attempts"))
    claim = row.get("upload_dispatch") or {}
    started = started or bool(claim.get("started_token"))
    if row.get("status") == "queued" and claim.get("token") and not claim.get("sent_at") and not started:
        return "claimed"
    return "done"


def _claim_age_seconds(row: dict) -> float:
    claimed_at = (row.get("upload_dispatch") or {}).get("claimed_at")
    if not isinstance(claimed_at, datetime.datetime):
        return float("inf")
    if claimed_at.tzinfo is None:
        claimed_at = claimed_at.replace(tzinfo=datetime.timezone.utc)
    return (_now() - claimed_at).total_seconds()


def _fail(
    db, kind: str, record_id: str, activity_id: str | None, message: str, code: str, docs: list[str],
    *, token: str | None = None,
) -> bool:
    """Fail the run or query, only if it is still waiting (or, given
    ``token``, claimed under that token and neither sent nor begun): a user
    who cancelled it meanwhile keeps "canceled", and gets no failure bell.
    Returns whether it was failed here."""
    def _held(waiting: dict) -> dict:
        if not token:
            return waiting
        return {"$or": [waiting, {
            "status": "queued", "upload_dispatch.token": token,
            "upload_dispatch.sent_at": None, "upload_dispatch.started_token": None,
        }]}

    if kind == "workflow":
        from bson import ObjectId

        payload = {"code": code, "documents": docs[:20]}
        hit = db.workflow_result.update_one(
            {"_id": ObjectId(record_id), **_held({"status": "queued", "current_step_name": WAIT_STEP_NAME})},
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
        {"uuid": record_id, **_held({"status": WAITING_STATUS})},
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


def _claim(db, kind: str, record_id: str, *, from_token: str | None = None) -> str | None:
    """Take the record to dispatch it; returns the claim token, or None if
    another delivery holds it or it moved on.

    From waiting (``from_token`` None), or over a stale claim holding
    ``from_token``. The record stays the guard: only the delivery whose
    guarded update matched dispatches, so a redelivered copy of this task
    does not start the run twice.
    """
    import uuid

    token = uuid.uuid4().hex
    claim = {"token": token, "claimed_at": _now()}
    if kind == "workflow":
        from bson import ObjectId

        filt: dict = {"_id": ObjectId(record_id), "status": "queued"}
        if from_token is None:
            filt["current_step_name"] = WAIT_STEP_NAME
        else:
            # Still a dead claim at write time: not sent, and the run's task
            # has not begun (it may have been picked up since the read).
            filt.update({
                "upload_dispatch.token": from_token,
                "upload_dispatch.sent_at": None,
                "upload_dispatch.started_token": None,
                "delivery_attempts": {"$in": [0, None]},
            })
        hit = db.workflow_result.update_one(filt, {"$set": {
            "current_step_name": None, "current_step_detail": None, "upload_dispatch": claim,
        }})
    else:
        if from_token is None:
            filt = {"uuid": record_id, "status": WAITING_STATUS}
        else:
            filt = {
                "uuid": record_id, "status": "queued", "upload_dispatch.token": from_token,
                "upload_dispatch.sent_at": None, "upload_dispatch.started_token": None,
                "started_at": None,
                "attempts": {"$in": [0, None]},
            }
        hit = db.knowledge_query.update_one(filt, {"$set": {"status": "queued", "upload_dispatch": claim}})
    return token if hit.matched_count else None


def _collection(db, kind: str):
    return db.workflow_result if kind == "workflow" else db.knowledge_query


def _key(kind: str, record_id: str) -> dict:
    if kind == "workflow":
        from bson import ObjectId

        return {"_id": ObjectId(record_id)}
    return {"uuid": record_id}


def _mark_sent(db, kind: str, record_id: str, token: str) -> None:
    """Once the task is on the broker it is the broker's to deliver: no
    later waiter may send it again."""
    try:
        _collection(db, kind).update_one(
            {**_key(kind, record_id), "upload_dispatch.token": token},
            {"$set": {"upload_dispatch.sent_at": _now()}},
        )
    except Exception:
        # Not fatal: the run's task marks the record started when it begins.
        logger.warning("Could not mark the dispatch of %s %s sent", kind, record_id, exc_info=True)


def _unclaim(db, kind: str, record_id: str, token: str) -> None:
    """Put the record back to waiting after a dispatch that failed. If this
    write fails too, the claim goes stale and a later delivery takes it."""
    update: dict = {"$unset": {"upload_dispatch": ""}}
    if kind == "workflow":
        update["$set"] = {"current_step_name": WAIT_STEP_NAME}
    else:
        update["$set"] = {"status": WAITING_STATUS}
    _collection(db, kind).update_one(
        {**_key(kind, record_id), "status": "queued", "upload_dispatch.token": token}, update,
    )


def claim_run_start(db, kind: str, record_id: str, token: str) -> bool:
    """Called by the run's own task as it begins: True if this dispatch
    (``token``) owns the run. The first dispatch to begin takes it; a copy
    with another token (a waiter that was taken over may have sent twice)
    gets False and must stop; the same dispatch delivered again (a broker
    redelivery, a Celery retry) gets True. Either order, one execution.
    """
    hit = _collection(db, kind).update_one(
        {**_key(kind, record_id), "$or": [
            {"upload_dispatch.started_token": None},
            {"upload_dispatch.started_token": token},
        ]},
        {"$set": {"upload_dispatch.started_token": token}},
    )
    return bool(hit.matched_count)


def _dispatch(db, kind: str, record_id: str, token: str, dispatch: dict) -> None:
    try:
        celery_app.send_task(
            dispatch["name"],
            # The run's task checks this token as it begins (claim_run_start).
            kwargs={**dispatch["kwargs"], "upload_dispatch_token": token},
            queue=dispatch["queue"],
            task_id=dispatch["task_id"],
        )
    except BaseException:
        try:
            _unclaim(db, kind, record_id, token)
        except Exception:
            logger.warning("Could not return %s %s to waiting", kind, record_id, exc_info=True)
        raise
    _mark_sent(db, kind, record_id, token)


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
    token = None  # the claim this delivery holds, once it holds one

    def _too_late(held_token: str | None) -> dict | None:
        # A delivery that comes back long after the deadline (a killed
        # worker's poll is redelivered only after the broker's visibility
        # timeout) must not start a run the user was already told failed.
        if time.time() < deadline + LATE_MARGIN_SECONDS:
            return None
        _fail(
            db, kind, record_id, activity_id,
            f"The {what} did not start: checking its uploaded files was "
            f"interrupted and did not resume within {wait_minutes} minutes. "
            "The files are in this key's API uploads folder; send the request again.",
            "uploaded_documents_check_stopped", [], token=held_token,
        )
        return {"status": "failed"}

    try:
        db = _get_db()
        row = _record(db, kind, record_id)
        state = _state(kind, row)
        if state == "done":
            return {"status": "skipped"}
        if state == "claimed":
            # A delivery claimed it and never said it was sent: still
            # sending (wait out the lease), or died doing so (take it over).
            age = _claim_age_seconds(row or {})
            if age < CLAIM_LEASE_SECONDS:
                raise self.retry(countdown=int(CLAIM_LEASE_SECONDS - age) + 1)
            old_token = (row or {})["upload_dispatch"]["token"]
            late = _too_late(old_token)
            if late:
                return late
            token = _claim(db, kind, record_id, from_token=old_token)
            if not token:
                return {"status": "skipped"}
            _dispatch(db, kind, record_id, token, dispatch)
            return {"status": "dispatched"}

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

        late = _too_late(None)
        if late:
            return late
        # Claim, then dispatch: the record is the guard against a second
        # start. A dispatch that fails puts the record back and checks again.
        token = _claim(db, kind, record_id)
        if not token:
            return {"status": "skipped"}
        _dispatch(db, kind, record_id, token, dispatch)
    except Retry:
        raise
    except _TRANSIENT as e:
        # A database or broker blip: check again, until the deadline.
        if time.time() < deadline:
            logger.warning("Waiting for uploads (%s %s) hit a transient error: %s", kind, record_id, e)
            raise self.retry(countdown=_poll_delay(self.request.retries))
        return _fail_unexpected(db, kind, record_id, activity_id, what, e, token)
    except Exception as e:
        # A waiter that dies leaves the run waiting for nothing: fail it.
        # If a dispatch failed and putting the record back failed too, the
        # record is still claimed under this delivery's token: fail that.
        logger.exception("Waiting for uploaded documents failed (%s %s)", kind, record_id)
        return _fail_unexpected(db, kind, record_id, activity_id, what, e, token)

    return {"status": "dispatched"}


def _fail_unexpected(db, kind, record_id, activity_id, what, e, token=None) -> dict:
    try:
        _fail(
            db if db is not None else _get_db(), kind, record_id, activity_id,
            f"The {what} did not start: checking the uploaded files failed ({e}). "
            "Send the request again.",
            "uploaded_documents_check_failed", [], token=token,
        )
    except Exception:
        logger.exception("Could not mark %s %s failed", kind, record_id)
    return {"status": "failed"}


def reap_overdue_upload_waits(db, now: datetime.datetime, wait_minutes: int) -> int:
    """Fail management API runs and queries still waiting for their uploaded
    files well past the waiter's deadline: the waiter was lost, and its
    redelivery may be hours away. Guarded on the waiting state (_fail), so a
    run that started, finished or was cancelled meanwhile is left alone."""
    cutoff = now - datetime.timedelta(minutes=wait_minutes) - datetime.timedelta(seconds=LATE_MARGIN_SECONDS)
    message = (
        "The {what} did not start: checking its uploaded files stopped and did "
        f"not resume within {wait_minutes} minutes. The files are in this "
        "key's API uploads folder; send the request again."
    )
    reaped = 0
    for row in db.workflow_result.find(
        {"status": "queued", "current_step_name": WAIT_STEP_NAME, "start_time": {"$lt": cutoff}},
        {"_id": 1, "session_id": 1},
    ):
        activity = None
        if row.get("session_id"):
            activity = db.activity_event.find_one({"workflow_session_id": row["session_id"]}, {"_id": 1})
        if _fail(
            db, "workflow", str(row["_id"]), str(activity["_id"]) if activity else None,
            message.format(what="run"), "uploaded_documents_check_stopped", [],
        ):
            reaped += 1
    for row in db.knowledge_query.find(
        {"status": WAITING_STATUS, "created_at": {"$lt": cutoff}}, {"uuid": 1},
    ):
        if _fail(
            db, "kb_query", row["uuid"], None,
            message.format(what="query"), "uploaded_documents_check_stopped", [],
        ):
            reaped += 1
    if reaped:
        logger.info("Failed %d management API run(s)/quer(ies) whose upload check was lost", reaped)
    return reaped
