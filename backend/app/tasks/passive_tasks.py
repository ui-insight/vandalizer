"""Celery tasks for passive workflow trigger processing.

Ported from Flask app/utilities/passive_tasks.py.
Uses pymongo (sync) for DB access.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from celery import Task

from pymongo.database import Database
from typing import NotRequired, TypedDict

import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from bson import ObjectId

from app.exceptions import TrialSpendBlockedError
from app.celery_app import celery_app
from app.tasks import TRANSIENT_EXCEPTIONS, get_sync_db

class _ExtractionDelivery(TypedDict):
    storage: dict[str, str] | None
    notifications: list[dict[str, object]]
    webhooks: list[dict[str, object]]


class _WorkflowDelivery(_ExtractionDelivery):
    onedrive: dict[str, str] | None
    chains: list[dict[str, str]]
    artifact: NotRequired[object]


logger = logging.getLogger(__name__)


def _find_automation(db: Database[dict], automation_id: str | None) -> dict | None:
    """Look up an automation by its stringified ObjectId, tolerating junk ids."""
    if not automation_id:
        return None
    try:
        return db.automation.find_one({"_id": ObjectId(automation_id)})
    except Exception:
        return None


def _owner_created_target(db: Database[dict], owner_user_id: str | None, action_type: str, target_id: str) -> bool:
    """The common case, answered without starting the async access check:
    an automation over its owner's own workflow or extraction."""
    if not owner_user_id:
        return False
    try:
        if action_type == "extraction":
            target = db.search_set.find_one({"uuid": target_id}, {"user_id": 1})
        else:
            target = db.workflow.find_one({"_id": ObjectId(target_id)}, {"user_id": 1})
    except Exception:
        return False
    return target is not None and target.get("user_id") == owner_user_id


def _owner_lost_target(
    db: Database[dict], automation_doc: dict | None, action_type: str, target_id: str,
) -> str | None:
    """The refusal message when an automation's owner can no longer open what it runs.

    None when the run may go ahead: there is no automation (the workflow's
    own watch, which runs as its creator), or the owner can still open the
    target. A transient failure (the database briefly unreachable) is
    raised, so the caller can retry; any other failure refuses this run with
    a message that says the check failed, not that access was lost.
    """
    if not automation_doc:
        return None
    if _owner_created_target(db, automation_doc.get("user_id"), action_type, target_id):
        return None
    from app.services.automation_service import (
        TARGET_ACCESS_LOST_MESSAGE,
        owner_can_open_target_sync,
    )

    kind = "extraction" if action_type == "extraction" else "workflow"
    try:
        allowed = owner_can_open_target_sync(automation_doc.get("user_id"), action_type, target_id)
    except Exception as exc:
        if _is_transient(exc):
            raise
        logger.exception("Could not check automation %s's access to its target", automation_doc.get("_id"))
        return TARGET_ACCESS_CHECK_FAILED_MESSAGE.format(kind=kind)
    if allowed:
        return None
    return TARGET_ACCESS_LOST_MESSAGE.format(kind=kind)


TARGET_ACCESS_CHECK_FAILED_MESSAGE = (
    "Vandalizer couldn't check that this automation's owner can open the {kind} "
    "it runs, so this run was skipped. It will run again on its next trigger."
)


def _is_transient(exc: BaseException) -> bool:
    """A transient error, or one raised because of one (init_db wraps a
    connection failure it gave up retrying)."""
    return isinstance(exc, TRANSIENT_EXCEPTIONS) or isinstance(exc.__cause__, TRANSIENT_EXCEPTIONS)


def _finish_refused_run(
    db: Database[dict], *, event_id: str, trigger_ctx: dict, automation_doc: dict | None,
    action_type: str, error: str, user_id: str,
) -> None:
    """The bookkeeping every failed run gets, for a run refused before it
    started: the owner's bell, the temporary API input documents removed,
    and the caller's ``automation.failed`` callback."""
    from app.services.failure_notifications import notify_automation_failed

    notify_automation_failed(db, automation=automation_doc, error=error)
    temp_uuids = trigger_ctx.get("temp_doc_uuids") or []
    if temp_uuids:
        db.smart_document.delete_many({"uuid": {"$in": temp_uuids}})
    cb_url = trigger_ctx.get("callback_url")
    if cb_url:
        now = datetime.now(timezone.utc)
        deliver_callback.delay(
            trigger_event_id=event_id,
            callback_url=cb_url,
            payload={
                "event": "automation.failed",
                "trigger_event_id": event_id,
                "automation_id": str((automation_doc or {}).get("_id") or trigger_ctx.get("automation_id") or ""),
                "action_type": action_type,
                "status": "failed",
                "output": None,
                "error": error,
                "completed_at": now.isoformat(),
                "timestamp": now.isoformat(),
            },
            user_id=user_id,
        )


# ---------------------------------------------------------------------------
# Beat task: process pending triggers (every 60s)
# ---------------------------------------------------------------------------


@celery_app.task(
    bind=True,
    name="tasks.passive.process_pending_triggers",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=3,
    default_retry_delay=10,
)
def process_pending_triggers(self: Task) -> dict:
    """Evaluate pending WorkflowTriggerEvents and dispatch execution.

    Runs every minute via Celery Beat.
    """
    from app.services.passive_triggers import (
        apply_file_filters,
        check_throttling,
        check_workflow_budget,
        evaluate_conditions,
    )

    db = get_sync_db()
    now = datetime.now(timezone.utc)

    pending = list(
        db.workflow_trigger_event.find({
            "status": "pending",
            "process_after": {"$lte": now},
        }).limit(100)
    )

    processed = 0

    for event in pending:
        try:
            workflow = db.workflow.find_one({"_id": event.get("workflow")})
            if not workflow:
                db.workflow_trigger_event.update_one(
                    {"_id": event["_id"]},
                    {"$set": {"status": "failed", "error": "Workflow not found"}},
                )
                continue

            # Check folder watch enabled (for folder_watch triggers).
            # New automation-driven flow gates on automation.enabled; legacy
            # workflow-driven flow gates on workflow.input_config.folder_watch.enabled.
            if event.get("trigger_type") == "folder_watch":
                fw_cfg = (workflow.get("input_config") or {}).get("folder_watch", {})
                automation_id = (event.get("trigger_context") or {}).get("automation_id")

                if automation_id:
                    auto_doc = None
                    try:
                        auto_doc = db.automation.find_one({"_id": ObjectId(automation_id)})
                    except Exception:
                        auto_doc = None
                    fw_enabled = bool(auto_doc and auto_doc.get("enabled"))
                else:
                    fw_enabled = bool(fw_cfg.get("enabled"))

                if not fw_enabled:
                    db.workflow_trigger_event.update_one(
                        {"_id": event["_id"]},
                        {"$set": {"status": "skipped", "error": "Folder watch disabled"}},
                    )
                    continue

                # Apply file filters
                file_filters = fw_cfg.get("file_filters", {})
                doc_ids = event.get("documents", [])
                docs = list(db.smart_document.find({"_id": {"$in": doc_ids}}))
                filtered = apply_file_filters(docs, file_filters)

                if not filtered:
                    db.workflow_trigger_event.update_one(
                        {"_id": event["_id"]},
                        {"$set": {"status": "skipped", "error": "No documents passed file filters"}},
                    )
                    continue

                # Evaluate conditions
                conditions = (workflow.get("input_config") or {}).get("conditions", [])
                if not evaluate_conditions(filtered, conditions):
                    db.workflow_trigger_event.update_one(
                        {"_id": event["_id"]},
                        {"$set": {"status": "skipped", "error": "Documents did not meet conditions"}},
                    )
                    continue

                # Update filtered docs on event
                db.workflow_trigger_event.update_one(
                    {"_id": event["_id"]},
                    {"$set": {
                        "documents": [d["_id"] for d in filtered],
                        "document_count": len(filtered),
                    }},
                )

            # Check budget
            can_run, budget_reason = check_workflow_budget(workflow)
            if not can_run:
                db.workflow_trigger_event.update_one(
                    {"_id": event["_id"]},
                    {"$set": {"status": "skipped", "error": budget_reason}},
                )
                continue

            # Check throttling
            can_run, throttle_reason = check_throttling(workflow)
            if not can_run:
                db.workflow_trigger_event.update_one(
                    {"_id": event["_id"]},
                    {"$set": {"process_after": now + timedelta(seconds=60)}},
                )
                continue

            # Readiness gate: a folder-watch event fires the instant a file
            # lands, which can beat text extraction. Firing the workflow now
            # would read empty raw_text and silently produce no output. Defer
            # while any input is still extracting (bounded to 5 min from the
            # event's creation), and skip loudly if extraction has failed.
            run_doc_ids = event.get("documents", [])
            if run_doc_ids:
                run_docs = list(db.smart_document.find(
                    {"_id": {"$in": run_doc_ids}},
                    {"raw_text": 1, "processing": 1},
                ))
                if run_docs and not any(d.get("raw_text") for d in run_docs):
                    still_processing = any(d.get("processing") for d in run_docs)
                    created = event.get("created_at")
                    if created and created.tzinfo is None:
                        created = created.replace(tzinfo=timezone.utc)
                    waited = (now - created).total_seconds() if created else 0
                    if still_processing and waited < 300:
                        db.workflow_trigger_event.update_one(
                            {"_id": event["_id"]},
                            {"$set": {"process_after": now + timedelta(seconds=30)}},
                        )
                        continue
                    db.workflow_trigger_event.update_one(
                        {"_id": event["_id"]},
                        {"$set": {
                            "status": "skipped",
                            "error": (
                                "Input document text is not ready — extraction "
                                "is still in progress or failed. Workflow not run."
                            ),
                        }},
                    )
                    continue

            # Queue for execution
            claim = db.workflow_trigger_event.update_one(
                {"_id": event["_id"], "status": "pending"},
                {"$set": {"status": "queued", "queued_at": now}},
            )
            if claim.modified_count == 0:
                continue

            execute_workflow_passive.delay(str(event["_id"]))
            processed += 1

        except Exception as e:
            logger.error("Error processing trigger event %s: %s", event.get("uuid"), e)
            db.workflow_trigger_event.update_one(
                {"_id": event["_id"]},
                {"$set": {"status": "failed", "error": f"Processing error: {e}"}},
            )
            # The event never reached execution, so no run exists to carry the
            # failure — notify the automation owner directly.
            from app.services.failure_notifications import notify_automation_failed

            ctx = event.get("trigger_context") or {}
            automation_doc = _find_automation(db, ctx.get("automation_id"))
            if automation_doc:
                notify_automation_failed(
                    db,
                    automation=automation_doc,
                    error=e,
                    detail="The trigger could not be processed.",
                )

    return {"processed": processed, "timestamp": now.isoformat()}


# ---------------------------------------------------------------------------
# Beat task: process scheduled automations (every 60s)
# ---------------------------------------------------------------------------


@celery_app.task(
    bind=True,
    name="tasks.passive.process_scheduled_automations",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=3,
    default_retry_delay=10,
)
def process_scheduled_automations(self: Task) -> dict:
    """Evaluate schedule-based automations and create trigger events when due.

    Runs every minute via Celery Beat. A schedule is due when the first slot
    after its last run (see ``automation_schedule.last_run_base``), evaluated
    in its own time zone, has passed. Each firing is recorded on the
    automation, whatever the action type, so a schedule fires once per slot.
    """
    from app.services import automation_schedule

    db = get_sync_db()
    now = datetime.now(timezone.utc)
    processed = 0

    automations = list(db.automation.find({
        "enabled": True,
        "trigger_type": "schedule",
    }))

    for auto in automations:
        try:
            action_id = auto.get("action_id")
            if not action_id:
                continue

            trigger_config = auto.get("trigger_config") or {}
            cron_expr = trigger_config.get("cron_expression")
            if not cron_expr:
                continue

            timing = auto
            if not auto.get("last_scheduled_run_at") and not auto.get("schedule_armed_at"):
                # A schedule from before either stamp existed: count from its
                # last run the way the old scheduler did (its latest trigger
                # event), or every legacy schedule fires off-slot on upgrade.
                last_event = db.workflow_trigger_event.find_one(
                    {"trigger_context.automation_id": str(auto["_id"]), "trigger_type": "schedule"},
                    sort=[("created_at", -1)],
                )
                if last_event and last_event.get("created_at"):
                    timing = {**auto, "last_scheduled_run_at": last_event["created_at"]}
            base_time = automation_schedule.last_run_base(timing, now - timedelta(minutes=2))
            next_run = automation_schedule.next_runs(trigger_config, base_time)[0]
            if next_run > now:
                continue  # Not due yet

            # Claim the slot before dispatching: a crash mid-dispatch skips
            # one run rather than repeating it every minute. Conditional on
            # the stamp this pass read, so two overlapping passes can't both
            # dispatch the same slot.
            claim = db.automation.update_one(
                {"_id": auto["_id"], "last_scheduled_run_at": auto.get("last_scheduled_run_at")},
                {"$set": {"last_scheduled_run_at": now}},
            )
            if getattr(claim, "modified_count", 1) == 0:
                continue

            # Gather documents from trigger_config
            doc_uuids = trigger_config.get("document_uuids", [])
            folder_id = trigger_config.get("folder_id")
            source_configured = bool(doc_uuids or folder_id)

            scope: dict = {"soft_deleted": {"$ne": True}}
            if doc_uuids:
                scope["uuid"] = {"$in": doc_uuids}
            elif folder_id:
                scope["folder"] = folder_id
            doc_query: dict = {**scope, "processing": False}
            only_new = bool(trigger_config.get("only_new"))
            if only_new:
                # "Only new documents": after the first run, each run takes
                # what arrived since the previous one (by ObjectId — always
                # UTC, unlike SmartDocument.created_at) plus anything that was
                # still processing then and so could not run yet.
                watermark = auto.get("schedule_docs_watermark")
                if watermark is not None:
                    new_since = {"$or": [
                        {"_id": {"$gte": ObjectId.from_datetime(watermark)}},
                        {"uuid": {"$in": auto.get("schedule_carryover_uuids") or []}},
                    ]}
                    doc_query.update(new_since)
                    scope = {**scope, **new_since}
                carryover = [
                    d["uuid"] for d in db.smart_document.find({**scope, "processing": True}, {"uuid": 1})
                ]
                db.automation.update_one(
                    {"_id": auto["_id"]},
                    {"$set": {"schedule_docs_watermark": now, "schedule_carryover_uuids": carryover}},
                )

            # A picker-made schedule (it has a frequency) with no folder or
            # documents chosen yet has nothing to run on. A bare cron schedule
            # from before the picker keeps running without documents, as it did.
            if not source_configured and trigger_config.get("frequency"):
                logger.info("Schedule '%s' has no folder or documents; skipped", auto.get("name"))
                continue

            doc_oids = []
            if source_configured:
                doc_oids = [d["_id"] for d in db.smart_document.find(doc_query, {"_id": 1})]
                if not doc_oids:
                    logger.info(
                        "Schedule '%s' fired with no documents to run on; skipped",
                        auto.get("name"),
                    )
                    continue

            if auto.get("action_type") in ("workflow", "task"):
                event = {
                    "uuid": uuid4().hex,
                    "workflow": ObjectId(action_id),
                    "trigger_type": "schedule",
                    "status": "pending",
                    "documents": doc_oids,
                    "document_count": len(doc_oids),
                    "trigger_context": {
                        "automation_id": str(auto["_id"]),
                        "automation_name": auto.get("name", ""),
                        "cron_expression": cron_expr,
                    },
                    "created_at": now,
                    "process_after": now,
                    "attempt_number": 1,
                    "max_attempts": 3,
                    "output_delivery": {
                        "storage_status": None,
                        "notifications_sent": [],
                        "webhooks_called": [],
                        "chains_triggered": [],
                    },
                }
                db.workflow_trigger_event.insert_one(event)
                processed += 1
                logger.info(
                    "Created schedule trigger for automation '%s' (workflow %s)",
                    auto.get("name"), action_id,
                )

            elif auto.get("action_type") == "extraction":
                # Dispatch extraction via Celery task
                doc_uuid_list = []
                if doc_oids:
                    docs = list(db.smart_document.find(
                        {"_id": {"$in": doc_oids}},
                        {"uuid": 1},
                    ))
                    doc_uuid_list = [d["uuid"] for d in docs]

                if doc_uuid_list:
                    process_extraction_outputs.delay(
                        automation_id=str(auto["_id"]),
                        search_set_uuid=action_id,
                        document_uuids=doc_uuid_list,
                        user_id=auto.get("user_id", ""),
                    )
                    processed += 1

        except Exception as e:
            logger.error(
                "Error processing scheduled automation %s: %s",
                auto.get("name"), e,
            )
            # A schedule that can't even be evaluated (bad cron expression,
            # deleted action, unreadable trigger config) never produces a run,
            # so this is the only place the owner can be told.
            from app.services.failure_notifications import notify_automation_failed

            notify_automation_failed(
                db,
                automation=auto,
                error=e,
                detail="The schedule could not be evaluated.",
            )

    return {"processed": processed, "timestamp": now.isoformat()}


# ---------------------------------------------------------------------------
# Execute a workflow for a passive trigger
# ---------------------------------------------------------------------------


class _InputTooLarge(Exception):
    """A model provider rejected the run's input as longer than its window."""


def _is_context_length_error(exc: Exception) -> bool:
    """True when a model provider rejected a request as longer than its window.

    Same wording test as extraction_errors and chat_service.
    """
    return "context length" in str(exc).lower()


def _explain_context_length_error(
    db: Database[dict], result_id: ObjectId | None, steps_data: list[dict],
    model: str | None, sys_config: dict,
) -> str:
    """The message an automation's owner sees after a context-length rejection.

    The interactive run refuses oversize documents before any model call
    (workflow_tasks.context_overflow_failure). That estimate is deliberately
    cautious (it sums documents an Extraction step reads one at a time, and
    pads stored counts), so here it never refuses a run. It is only asked
    which documents were too large once the provider has already said no.
    """
    try:
        from app.tasks.workflow_tasks import context_overflow_failure

        overflow = context_overflow_failure(db, steps_data, model, sys_config)
    except Exception:
        logger.exception("Could not work out which documents overflowed the model")
        overflow = None
    if overflow:
        message, payload = overflow
        if result_id is not None:
            db.workflow_result.update_one(
                {"_id": result_id}, {"$set": {"error_payload": payload}},
            )
        return message
    return (
        "A step sent the model more text than it can read at once. Give the step "
        "less to read (fewer or shorter documents, or a Knowledge Base Query step "
        "in place of whole documents), or choose a model with a larger context window."
    )


@celery_app.task(
    bind=True,
    name="tasks.passive.execute_workflow_passive",
)
def execute_workflow_passive(self: Task, trigger_event_id: str) -> dict:
    """Execute a workflow for a passive trigger event."""
    from app.services.workflow_engine import build_workflow_engine

    db = get_sync_db()
    event = db.workflow_trigger_event.find_one({"_id": ObjectId(trigger_event_id)})
    if not event:
        return {"error": "Trigger event not found"}

    # Celery can redeliver a message. Only the queued event may start an
    # attempt; another worker, a completed run, or a delayed retry owns every
    # other state. Claim before creating results or performing any step.
    if event.get("status") != "queued":
        return {"status": event.get("status"), "event_id": str(event["_id"]),
                "workflow_result_id": str(event["workflow_result"]) if event.get("workflow_result") else None}
    now = datetime.now(timezone.utc)
    claim = db.workflow_trigger_event.update_one(
        {"_id": event["_id"], "status": "queued"},
        {"$set": {"status": "running", "started_at": now}},
    )
    if claim.modified_count == 0:
        return {"status": "already_claimed", "event_id": str(event["_id"])}

    workflow = db.workflow.find_one({"_id": event.get("workflow")})
    if not workflow:
        db.workflow_trigger_event.update_one(
            {"_id": event["_id"]},
            {"$set": {"status": "failed", "error": "Workflow not found"}},
        )
        return {"error": "Workflow not found"}

    # An automation runs on its owner's access, as Run now does: a workflow
    # the owner can no longer open is skipped, not run on a schedule that
    # outlived their access (#1164).
    trigger_ctx = event.get("trigger_context") or {}
    automation_doc = _find_automation(db, trigger_ctx.get("automation_id"))
    try:
        refused = _owner_lost_target(db, automation_doc, "workflow", str(workflow["_id"]))
    except Exception as exc:
        if not _is_transient(exc):
            raise
        # The database blinked: hand the event back for the trigger sweep to
        # pick up again in a minute, unclaimed and with no attempt spent.
        retry_at = datetime.now(timezone.utc) + timedelta(seconds=60)
        db.workflow_trigger_event.update_one(
            {"_id": event["_id"]},
            {"$set": {"status": "pending", "process_after": retry_at, "next_retry_at": retry_at}},
        )
        return {"status": "retry_scheduled", "reason": "access check unavailable"}
    if refused:
        db.workflow_trigger_event.update_one(
            {"_id": event["_id"]},
            {"$set": {"status": "failed", "error": refused,
                      "completed_at": datetime.now(timezone.utc)}},
        )
        _finish_refused_run(
            db, event_id=str(event["_id"]), trigger_ctx=trigger_ctx, automation_doc=automation_doc,
            action_type="workflow", error=refused, user_id=workflow.get("user_id", ""),
        )
        return {"error": refused}

    sys_config = db.system_config.find_one() or {}
    # Bound before the try so the failure handler can reference it even when the
    # run dies before the result document is created.
    result_id = None
    # Read by the failure path below, which can run before either is built.
    steps_data: list[dict] = []
    model: str | None = None

    try:
        # Create WorkflowResult
        # The run records which automation and trigger event produced it, so
        # a reaper that finds it dead later can tell the person who set the
        # schedule (reap_stale_workflow_runs_task) — the workflow's owner may
        # be someone else entirely.
        trigger_ctx = event.get("trigger_context") or {}
        result_doc = {
            "workflow": workflow["_id"],
            "session_id": uuid4().hex,
            "status": "running",
            "trigger_type": event.get("trigger_type"),
            "is_passive": True,
            "automation_id": trigger_ctx.get("automation_id") or None,
            "trigger_event_id": str(event["_id"]),
            "input_context": trigger_ctx,
            "created_at": now,
        }
        result_id = db.workflow_result.insert_one(result_doc).inserted_id

        # Gather the trigger's documents. Fixed documents from input_config are
        # merged by build_steps_data, the same way as for an interactive run.
        doc_ids = event.get("documents", [])
        docs = list(db.smart_document.find({"_id": {"$in": doc_ids}}))
        doc_uuids = [d.get("uuid", "") for d in docs]

        # A fixed document deleted from Files is a configuration error: fail
        # this run with the reason rather than covering fewer documents than
        # the workflow was set up with (same check as manual runs).
        from app.tasks.workflow_tasks import (
            FixedDocumentsDenied,
            _denied_fixed_documents,
            _denied_knowledge_bases,
            knowledge_bases_denied_message,
            _missing_fixed_documents,
            build_steps_data,
            default_model_for_owner,
            fixed_documents_missing_message,
        )

        missing_fixed = _missing_fixed_documents(db, workflow)
        if missing_fixed:
            msg = fixed_documents_missing_message(missing_fixed)
            db.workflow_result.update_one(
                {"_id": result_id},
                {"$set": {"status": "error", "error": msg,
                          "error_payload": {"code": "fixed_documents_missing",
                                            "missing_documents": missing_fixed[:20]}}},
            )
            db.workflow_trigger_event.update_one(
                {"_id": event["_id"]}, {"$set": {"status": "failed", "error": msg}},
            )
            return {"error": msg, "result_id": str(result_id)}

        # Build steps data through the same builder the interactive run and
        # every resume pass use. This path kept its own copy of that loop and
        # silently missed three fixes in a row (#862): the failure is never a
        # crash, it is a scheduled run answering on the wrong model or over
        # the wrong document and reporting success. The builder merges the
        # fixed documents itself, so only the trigger's documents go in.
        trigger_step_data = {"doc_uuids": doc_uuids, "user_id": workflow.get("user_id")}

        # An automated run acts as the workflow's owner: a fixed document they
        # can't open is never read.
        denied_fixed = _denied_fixed_documents(db, workflow, trigger_step_data)
        if denied_fixed:
            msg = str(FixedDocumentsDenied(len(denied_fixed)))
            db.workflow_result.update_one(
                {"_id": result_id},
                {"$set": {"status": "error", "error": msg,
                          "error_payload": {"code": "fixed_documents_access_denied",
                                            "count": len(denied_fixed)}}},
            )
            db.workflow_trigger_event.update_one(
                {"_id": event["_id"]}, {"$set": {"status": "failed", "error": msg}},
            )
            return {"error": msg, "result_id": str(result_id)}

        # Likewise a knowledge base its owner can't open is never queried.
        denied_kbs = _denied_knowledge_bases(db, workflow, trigger_step_data)
        if denied_kbs:
            msg = knowledge_bases_denied_message(len(denied_kbs))
            db.workflow_result.update_one(
                {"_id": result_id},
                {"$set": {"status": "error", "error": msg,
                          "error_payload": {"code": "knowledge_bases_access_denied",
                                            "count": len(denied_kbs)}}},
            )
            db.workflow_trigger_event.update_one(
                {"_id": event["_id"]}, {"$set": {"status": "failed", "error": msg}},
            )
            return {"error": msg, "result_id": str(result_id)}

        steps_data, _ = build_steps_data(
            db, workflow, str(workflow["_id"]), trigger_step_data,
        )
        from app.services.workflow_service import record_run_definition

        record_run_definition(db, result_id, workflow)

        # Resolve model. The canvas says a workflow's default model "runs every
        # step on this model" without qualifying it to interactive runs, so an
        # automated run has to honour it too -- otherwise the same workflow uses
        # one model when a person clicks Run and another when the schedule
        # fires, with nothing in the UI saying so. Below that, the same ladder
        # the interactive run climbs: the owner's model, then the system default.
        model = (
            (workflow.get("input_config") or {}).get("default_model")
            or default_model_for_owner(db, sys_config, workflow.get("user_id"))
        )

        # Check if the workflow owner is an admin (gates code execution)
        wf_user_id = workflow.get("user_id")
        wf_user_doc = db.user.find_one({"user_id": wf_user_id}) if wf_user_id else None
        wf_is_admin = bool(wf_user_doc and wf_user_doc.get("is_admin"))

        # The optimizer's applied override (per-step model and prompt variant)
        # holds for every run of the workflow. This path left it out, so a
        # tuned workflow ran its tuned configuration when someone clicked Run
        # and the untuned one when the schedule fired.
        engine = build_workflow_engine(
            steps_data=steps_data,
            model=model,
            user_id=wf_user_id,
            system_config_doc=sys_config,
            allow_code_execution=wf_is_admin,
            config_override=workflow.get("config_override"),
            # An automation run is a real run: workspace steps act.
            workspace_actions=True,
        )

        from app.services.run_metadata import record_pass_usage, snapshot_run_config

        snapshot_run_config(
            db, result_id,
            workflow_doc=workflow, steps_data=steps_data,
            trigger_step_data=trigger_step_data, model=model, sys_config=sys_config,
            config_override=workflow.get("config_override"),
        )

        def _check_budget() -> None:
            # Between-steps budget gate, same as the manual run path (#808).
            from app.services.trial_budget import check_sync

            check_sync(wf_user_id)

        from app.services.metering import metered
        with metered(
            "workflow_passive", user_id=wf_user_id, team_id=workflow.get("team_id"),
        ) as meter_scope:
            try:
                final_output, data = engine.execute(check_budget=_check_budget)
            finally:
                record_pass_usage(db, result_id, meter_scope, sys_config)

        # Update result
        completed_at = datetime.now(timezone.utc)
        db.workflow_result.update_one(
            {"_id": result_id},
            {"$set": {
                "status": "completed",
                "final_output": {"output": final_output, "data": data},
            }},
        )

        from app.tasks.sourcing_tasks import queue_run_sourcing, run_document_uuids

        queue_run_sourcing(db, result_id, run_document_uuids(workflow, trigger_step_data, steps_data))

        # Update event
        started_at = now
        duration_ms = int((completed_at - started_at).total_seconds() * 1000)
        db.workflow_trigger_event.update_one(
            {"_id": event["_id"]},
            {"$set": {
                "status": "completed",
                "completed_at": completed_at,
                "duration_ms": duration_ms,
                "workflow_result": result_id,
                "documents_succeeded": len(doc_ids),
                "documents_failed": 0,
                "tokens_input": engine.usage.tokens_in,
                "tokens_output": engine.usage.tokens_out,
                "total_tokens": engine.usage.tokens_in + engine.usage.tokens_out,
            }},
        )

        # Update workflow stats
        db.workflow.update_one(
            {"_id": workflow["_id"]},
            {"$inc": {
                "stats.total_runs": 1,
                "stats.passive_runs": 1,
                "stats.successful_runs": 1,
                "stats.documents_processed": len(doc_ids),
                "num_executions": 1,
            }, "$set": {
                "stats.last_run_at": completed_at,
                "stats.last_passive_run_at": completed_at,
            }},
        )

        # Dispatch output processing
        process_outputs.delay(str(result_id))

        return {
            "status": "completed",
            "workflow_result_id": str(result_id),
            "event_id": str(event["_id"]),
        }

    except Exception as e:
        from app.services.workflow_engine import WorkflowStepError

        # A step error (an "Add Website" step with no URL, a blocked address,
        # an HTTP error the step reported) or a spend block is the workflow's
        # configuration, not a fault: the owner is told below, and at error
        # level every scheduled run of a misconfigured automation paged Sentry
        # (Sentry 7761609315). execute_workflow_task logs the same failure at
        # warning.
        # So is input too long for the model: a retry restarts at step 0 on
        # the same model, was rejected again, and logged an error per attempt
        # ("Input length (164007) exceeds model's maximum context length").
        # The owner gets a message they can act on, not the provider's.
        if _is_context_length_error(e):
            e = _InputTooLarge(_explain_context_length_error(
                db, result_id, steps_data, model, sys_config,
            ))
        _deterministic = isinstance(
            e, (WorkflowStepError, TrialSpendBlockedError, _InputTooLarge),
        )
        (logger.warning if _deterministic else logger.error)(
            "Passive execution failed for event %s: %s", event.get("uuid"), e,
        )

        # Mark the run's WorkflowResult failed too (when it got created) so it
        # doesn't sit in "running" forever in the run history.
        if result_id is not None:
            db.workflow_result.update_one(
                {"_id": result_id},
                {"$set": {"status": "error", "error": str(e)}},
            )

        completed_at = datetime.now(timezone.utc)
        started_at = now
        duration_ms = int((completed_at - started_at).total_seconds() * 1000) if started_at else 0

        doc_ids = event.get("documents", [])
        failure_update = {
            "status": "failed",
            "completed_at": completed_at,
            "duration_ms": duration_ms,
            "error": str(e),
            "documents_succeeded": 0,
            "documents_failed": len(doc_ids),
        }
        # Link the run to its trigger event on failure too. Only the success
        # path used to do this, so process_outputs could not walk back to the
        # automation that produced a failed run and would resolve the wrong
        # output_config (or none) when several automations share a workflow.
        if result_id is not None:
            failure_update["workflow_result"] = result_id
        db.workflow_trigger_event.update_one(
            {"_id": event["_id"]}, {"$set": failure_update},
        )

        # Update workflow failure stats
        db.workflow.update_one(
            {"_id": workflow["_id"]},
            {"$inc": {
                "stats.total_runs": 1,
                "stats.passive_runs": 1,
                "stats.failed_runs": 1,
            }},
        )

        # Check retry. A WorkflowStepError is a deterministic failure (blocked
        # URL, bad config, HTTP error the step itself reported) — re-running
        # cannot succeed and each attempt would mint another failed
        # WorkflowResult, so it skips straight to the failure callback.
        retry_cfg = (workflow.get("resource_config") or {}).get("retry", {})
        max_retries = retry_cfg.get("max_retries", 3)
        attempt = event.get("attempt_number", 1)

        # A budget/spend block is deterministic in the same way a step error
        # is: retrying restarts a passive run at step 0 (no resume index),
        # re-spending everything the first pass completed, and cannot succeed
        # until the budget changes. Treated as terminal for the same reason
        # (#808).
        if not _deterministic and attempt < max_retries:
            retry_delay = retry_cfg.get("retry_delay_seconds", 300)
            next_retry = datetime.now(timezone.utc) + timedelta(seconds=retry_delay)
            db.workflow_trigger_event.update_one(
                {"_id": event["_id"]},
                {"$set": {
                    "status": "pending",
                    "attempt_number": attempt + 1,
                    "process_after": next_retry,
                    "next_retry_at": next_retry,
                }},
            )
            return {"status": "retry_scheduled", "attempt": attempt + 1}

        # Retries exhausted. Record the failure on the run itself — until now a
        # passive run that died left its WorkflowResult stuck in "running"
        # forever, so even someone who went looking saw no failure.
        ctx = event.get("trigger_context") or {}
        if result_id is not None:
            db.workflow_result.update_one(
                {"_id": result_id},
                {"$set": {"status": "error", "error": str(e)}},
            )

        # Tell the owner. An automation firing on a schedule has no one watching
        # it — without this it can fail every night for weeks in silence. The
        # automation's owner is the right recipient when one exists: they are
        # the person who set the schedule, and need not own the workflow.
        from app.services.failure_notifications import notify_workflow_failed

        automation_doc = _find_automation(db, ctx.get("automation_id"))
        notify_workflow_failed(
            db,
            workflow_doc=workflow,
            error=e,
            user_id=(automation_doc or {}).get("user_id"),
            automation_name=(
                ctx.get("automation_name")
                or (automation_doc or {}).get("name")
                or None
            ),
        )

        # Run the automation's own opt-in notification outputs (email/Teams).
        # These were previously unreachable on failure: process_outputs was only
        # dispatched from the success path.
        if result_id is not None:
            process_outputs.delay(str(result_id))

        # Deliver failure callback if configured
        cb_url = ctx.get("callback_url")
        if cb_url:
            fail_now = datetime.now(timezone.utc)
            deliver_callback.delay(
                trigger_event_id=str(event["_id"]),
                callback_url=cb_url,
                payload={
                    "event": "automation.failed",
                    "trigger_event_id": str(event["_id"]),
                    "automation_id": ctx.get("automation_id", ""),
                    "action_type": "workflow",
                    "status": "failed",
                    "output": None,
                    "error": str(e),
                    "completed_at": fail_now.isoformat(),
                    "timestamp": fail_now.isoformat(),
                },
                user_id=workflow.get("user_id", ""),
            )

        return {"status": "failed", "error": str(e)}


# ---------------------------------------------------------------------------
# Process outputs (storage, notifications, webhooks, chains)
# ---------------------------------------------------------------------------


@celery_app.task(
    bind=True,
    name="tasks.passive.process_outputs",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=3,
    default_retry_delay=10,
)
def process_outputs(self: Task, workflow_result_id: str) -> dict:
    """Process output configuration after a workflow run finishes.

    Dispatched for failed runs too, so a user who configured "notify me on
    failure" actually hears about it. Anything that delivers a *result* —
    storage, OneDrive, chained workflows — is gated on the run having succeeded;
    there is no output worth writing or handing downstream otherwise.
    """
    from app.services.output_handlers import (
        call_webhook,
        save_results_to_folder,
        save_results_to_onedrive_channel,
        send_workflow_notification,
        should_send_notification,
    )
    from app.services.passive_triggers import create_chain_trigger

    db = get_sync_db()
    result_doc = db.workflow_result.find_one({"_id": ObjectId(workflow_result_id)})
    if not result_doc:
        return {"error": "WorkflowResult not found"}

    workflow = db.workflow.find_one({"_id": result_doc.get("workflow")})
    if not workflow:
        return {"error": "Workflow not found"}

    # Find associated trigger event and work item
    work_item = None
    trigger_event = db.workflow_trigger_event.find_one({"workflow_result": result_doc["_id"]})
    if trigger_event:
        work_item = db.work_items.find_one({"trigger_event": trigger_event["_id"]})

    # Resolve output_config. Prefer the specific automation that produced this
    # run (carried on trigger_context.automation_id) — using a workflow-wide
    # find_one would arbitrarily pick among multiple automations that share
    # the same workflow (e.g. folder_watch + api).
    output_config = workflow.get("output_config") or {}

    automation = None
    automation_id = (trigger_event.get("trigger_context") or {}).get("automation_id") if trigger_event else None
    if automation_id:
        try:
            automation = db.automation.find_one({"_id": ObjectId(automation_id)})
        except Exception:
            automation = None
    if not automation:
        automation = db.automation.find_one({
            "action_type": "workflow",
            "action_id": str(workflow["_id"]),
            "enabled": True,
        })
    if automation and automation.get("output_config"):
        output_config = automation["output_config"]
        result_doc["automation_user_id"] = automation.get("user_id")

    outputs: _WorkflowDelivery = {"storage": None, "onedrive": None, "notifications": [], "webhooks": [], "chains": []}

    # Failed runs get notifications and webhooks (both carry the status) but no
    # deliverables — see the docstring.
    run_succeeded = result_doc.get("status") == "completed"

    from app.services.artifacts import deliver_workflow_artifact, output_enabled
    if run_succeeded and output_enabled(output_config):
        outputs["artifact"] = deliver_workflow_artifact(db, result_doc, (automation or {}).get("user_id") or workflow["user_id"])
        if trigger_event:
            db.workflow_trigger_event.update_one({"_id": trigger_event["_id"]}, {"$set": {"output_delivery.artifact": outputs["artifact"]}})

    # 1. Local storage
    storage_cfg = output_config.get("storage", {})
    if run_succeeded and storage_cfg.get("enabled"):
        try:
            path = save_results_to_folder(result_doc, storage_cfg)
            outputs["storage"] = {"status": "completed", "path": path}
            if trigger_event:
                db.workflow_trigger_event.update_one(
                    {"_id": trigger_event["_id"]},
                    {"$set": {
                        "output_delivery.storage_status": "completed",
                        "output_delivery.storage_path": path,
                    }},
                )
        except Exception as e:
            outputs["storage"] = {"status": "failed", "error": str(e)}
            if trigger_event:
                db.workflow_trigger_event.update_one(
                    {"_id": trigger_event["_id"]},
                    {"$set": {
                        "output_delivery.storage_status": "failed",
                        "output_delivery.storage_error": str(e),
                    }},
                )

    # 2. OneDrive case folder
    onedrive_cfg = output_config.get("onedrive", {})
    if run_succeeded and onedrive_cfg.get("enabled"):
        try:
            folder_path = save_results_to_onedrive_channel(result_doc, onedrive_cfg, work_item)
            outputs["onedrive"] = {"status": "completed", "path": folder_path}
            if trigger_event:
                db.workflow_trigger_event.update_one(
                    {"_id": trigger_event["_id"]},
                    {"$set": {
                        "output_delivery.onedrive_status": "completed",
                        "output_delivery.onedrive_path": folder_path,
                    }},
                )
        except Exception as e:
            outputs["onedrive"] = {"status": "failed", "error": str(e)}
            if trigger_event:
                db.workflow_trigger_event.update_one(
                    {"_id": trigger_event["_id"]},
                    {"$set": {
                        "output_delivery.onedrive_status": "failed",
                        "output_delivery.onedrive_error": str(e),
                    }},
                )

    # 3. Notifications (email + Teams)
    for notification in output_config.get("notifications", []):
        try:
            if should_send_notification(result_doc, notification):
                send_workflow_notification(result_doc, notification, work_item_doc=work_item)
                nr = {
                    "channel": notification.get("channel"),
                    "recipients": notification.get("recipients"),
                    "sent_at": datetime.now(timezone.utc).isoformat(),
                    "status": "sent",
                }
                outputs["notifications"].append(nr)
                if trigger_event:
                    db.workflow_trigger_event.update_one(
                        {"_id": trigger_event["_id"]},
                        {"$push": {"output_delivery.notifications_sent": nr}},
                    )
        except Exception as e:
            nr = {"channel": notification.get("channel"), "status": "failed", "error": str(e)}
            outputs["notifications"].append(nr)
            if trigger_event:
                db.workflow_trigger_event.update_one(
                    {"_id": trigger_event["_id"]},
                    {"$push": {"output_delivery.notifications_sent": nr}},
                )

    # 4. Webhooks
    for webhook_cfg in output_config.get("webhooks", []):
        try:
            call_webhook(result_doc, webhook_cfg)
            wr = {"url": webhook_cfg.get("url"), "status": "sent"}
            outputs["webhooks"].append(wr)
            if trigger_event:
                db.workflow_trigger_event.update_one(
                    {"_id": trigger_event["_id"]},
                    {"$push": {"output_delivery.webhooks_called": wr}},
                )
        except Exception as e:
            wr = {"url": webhook_cfg.get("url"), "status": "failed", "error": str(e)}
            outputs["webhooks"].append(wr)

    # 5. Chain triggers — dispatch to downstream workflows. Never chain off a
    # failed run: the downstream workflow would consume a result that isn't there.
    for chain_cfg in (output_config.get("chains", []) if run_succeeded else []):
        target_workflow_id = chain_cfg.get("workflow_id")
        if not target_workflow_id:
            continue
        try:
            target_wf = db.workflow.find_one({"_id": ObjectId(target_workflow_id)})
            if not target_wf:
                logger.warning("Chain target workflow %s not found", target_workflow_id)
                continue

            # Pass the same documents to the chained workflow
            source_doc_ids = trigger_event.get("documents", []) if trigger_event else []
            chain_event = create_chain_trigger(
                source_event=trigger_event or {"uuid": str(result_doc.get("_id")), "workflow": workflow["_id"]},
                target_workflow_id=target_workflow_id,
                document_oids=source_doc_ids,
                automation_id=chain_cfg.get("automation_id"),
                automation_name=chain_cfg.get("automation_name"),
            )
            if chain_event:
                cr = {
                    "target_workflow_id": target_workflow_id,
                    "trigger_event_id": str(chain_event["_id"]),
                    "status": "created",
                }
                outputs["chains"].append(cr)
                if trigger_event:
                    db.workflow_trigger_event.update_one(
                        {"_id": trigger_event["_id"]},
                        {"$push": {"output_delivery.chains_triggered": cr}},
                    )
            else:
                outputs["chains"].append({
                    "target_workflow_id": target_workflow_id,
                    "status": "skipped",
                    "error": "Max chain depth exceeded",
                })
        except Exception as e:
            outputs["chains"].append({
                "target_workflow_id": target_workflow_id,
                "status": "failed",
                "error": str(e),
            })

    # 6. Per-request callback URL
    if trigger_event:
        cb_url = (trigger_event.get("trigger_context") or {}).get("callback_url")
        if cb_url:
            auto_ctx = trigger_event.get("trigger_context") or {}
            now = datetime.now(timezone.utc)
            deliver_callback.delay(
                trigger_event_id=str(trigger_event["_id"]),
                callback_url=cb_url,
                payload={
                    "event": "automation.completed" if result_doc.get("status") == "completed" else "automation.failed",
                    "trigger_event_id": str(trigger_event["_id"]),
                    "automation_id": auto_ctx.get("automation_id", ""),
                    "action_type": "workflow",
                    "status": result_doc.get("status", "completed"),
                    "output": (result_doc.get("final_output") or {}).get("output"),
                    "error": result_doc.get("error"),
                    "completed_at": now.isoformat(),
                    "timestamp": now.isoformat(),
                },
                user_id=workflow.get("user_id", ""),
            )

    # 7. Update work item status
    if work_item:
        new_status = "completed" if result_doc.get("status") == "completed" else "failed"
        db.work_items.update_one(
            {"_id": work_item["_id"]},
            {"$set": {"status": new_status, "updated_at": datetime.now(timezone.utc)}},
        )

    # 8. Clean up temporary API text-input documents
    if trigger_event:
        temp_uuids = (trigger_event.get("trigger_context") or {}).get("temp_doc_uuids", [])
        if temp_uuids:
            db.smart_document.delete_many({"uuid": {"$in": temp_uuids}})

    return dict(outputs)


# ---------------------------------------------------------------------------
# Process extraction outputs (async, for API-triggered extractions)
# ---------------------------------------------------------------------------


@celery_app.task(
    bind=True,
    name="tasks.passive.process_extraction_outputs",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=3,
    default_retry_delay=10,
)
def process_extraction_outputs(
    self: Task,
    automation_id: str,
    search_set_uuid: str,
    document_uuids: list[str],
    user_id: str,
    *,
    results: dict | list[dict] | None = None,
    extraction_event_id: str | None = None,
) -> dict:
    """Run extraction and/or process output_config for an automation.

    If *results* is None, runs the extraction first (used by schedule triggers).
    If *results* is provided, just processes outputs (used by API triggers).
    """
    from app.services.failure_notifications import notify_automation_failed
    from app.services.output_handlers import (
        call_webhook,
        save_extraction_results_to_folder,
        send_workflow_notification,
        should_send_notification,
    )

    db = get_sync_db()
    auto = db.automation.find_one({"_id": ObjectId(automation_id)})
    if not auto:
        if extraction_event_id:
            db.extraction_trigger_event.update_one(
                {"_id": ObjectId(extraction_event_id)},
                {"$set": {"status": "failed", "error": "Automation not found",
                          "completed_at": datetime.now(timezone.utc)}},
            )
        return {"error": "Automation not found"}

    # A run that extracts here (schedule, folder watch) runs on the owner's
    # access, as Run now does; an extraction they can no longer open is
    # skipped (#1164). Results handed in were extracted by an authorized
    # request.
    if results is None:
        try:
            refused = _owner_lost_target(db, auto, "extraction", search_set_uuid)
        except Exception as exc:
            if not _is_transient(exc):
                raise
            # Raise the transient error itself (init_db wraps one in a
            # RuntimeError), so autoretry_for matches it and tries again.
            # When the retries are spent, fail the run like any other.
            from app.services.failure_notifications import is_final_attempt

            transient = exc if isinstance(exc, TRANSIENT_EXCEPTIONS) else exc.__cause__
            if transient is None:
                raise
            if not is_final_attempt(self, transient):
                raise transient from exc
            refused = TARGET_ACCESS_CHECK_FAILED_MESSAGE.format(kind="extraction")
        if refused:
            refused_event = None
            if extraction_event_id:
                db.extraction_trigger_event.update_one(
                    {"_id": ObjectId(extraction_event_id)},
                    {"$set": {"status": "failed", "error": refused,
                              "completed_at": datetime.now(timezone.utc)}},
                )
                refused_event = db.extraction_trigger_event.find_one(
                    {"_id": ObjectId(extraction_event_id)}, {"trigger_context": 1},
                )
            _finish_refused_run(
                db, event_id=extraction_event_id or "", trigger_ctx=(refused_event or {}).get("trigger_context") or {},
                automation_doc=auto, action_type="extraction", error=refused, user_id=user_id,
            )
            return {"error": refused}

    # Mark extraction event as running
    ext_started_at = datetime.now(timezone.utc)
    started_event = (
        db.extraction_trigger_event.find_one({"_id": ObjectId(extraction_event_id)}, {"trigger_context": 1})
        if extraction_event_id else None
    )
    started_by = ((started_event or {}).get("trigger_context") or {}).get("trigger_type")
    if extraction_event_id:
        db.extraction_trigger_event.update_one(
            {"_id": ObjectId(extraction_event_id)},
            {"$set": {"status": "running", "started_at": ext_started_at}},
        )

    # Run extraction if results not provided
    if results is None:
        from app.services.extraction_engine import ExtractionEngine

        sys_config = db.system_config.find_one() or {}

        from app.services.search_set_service import effective_extraction_config
        ss_doc = db.search_set.find_one({"uuid": search_set_uuid})
        extraction_config = effective_extraction_config(ss_doc)
        domain = (ss_doc or {}).get("domain")

        ss_items = list(db.search_set_item.find({
            "searchset": search_set_uuid,
            "searchtype": "extraction",
        }))
        keys = [item["searchphrase"] for item in ss_items]
        if not keys:
            if extraction_event_id:
                db.extraction_trigger_event.update_one(
                    {"_id": ObjectId(extraction_event_id)},
                    {"$set": {"status": "failed", "error": "No extraction keys found",
                              "completed_at": datetime.now(timezone.utc)}},
                )
            notify_automation_failed(
                db,
                automation=auto,
                error="The extraction set has no fields to extract.",
                detail="The extraction could not run.",
            )
            return {"error": "No extraction keys found"}

        field_metadata = [
            {"key": item["searchphrase"],
             "is_optional": item.get("is_optional", False),
             "enum_values": item.get("enum_values", []),
             "description": item.get("description")}
            for item in ss_items
        ]

        # Wait for any documents still being processed (e.g. file uploads
        # where text extraction hasn't finished yet) before running the
        # LLM extraction.  Poll with back-off up to ~90 seconds.
        import time
        _PROCESSING_POLL_INTERVAL = 3  # seconds
        _PROCESSING_TIMEOUT = 90  # seconds
        _waited = 0
        while _waited < _PROCESSING_TIMEOUT:
            still_processing = db.smart_document.count_documents({
                "uuid": {"$in": document_uuids},
                "processing": True,
            })
            if still_processing == 0:
                break
            logger.info(
                "Waiting for %d document(s) to finish processing (%ds elapsed)",
                still_processing, _waited,
            )
            time.sleep(_PROCESSING_POLL_INTERVAL)
            _waited += _PROCESSING_POLL_INTERVAL

        results = []
        for doc_uuid in document_uuids:
            doc = db.smart_document.find_one({"uuid": doc_uuid})
            if not doc or not doc.get("raw_text"):
                logger.warning("Skipping doc %s: no raw_text available", doc_uuid)
                continue
            try:
                engine = ExtractionEngine(system_config_doc=sys_config, domain=domain)
                from app.services.metering import metered
                with metered("extraction_passive", user_id=user_id):
                    doc_results = engine.extract(
                        extract_keys=keys,
                        full_text=doc["raw_text"],
                        extraction_config_override=extraction_config,
                        field_metadata=field_metadata,
                    )
                for entity in doc_results:
                    entity["document_id"] = doc_uuid
                    results.append(entity)
            except Exception as e:
                logger.error("Extraction failed for doc %s: %s", doc_uuid, e)
                results.append({"document_id": doc_uuid, "error": str(e)})

    # The run used to be reported as "completed" unconditionally, so an
    # extraction automation that errored on every document still looked
    # successful and never tripped a failure-conditioned notification. Treat
    # "every document errored" (or produced nothing at all) as a failed run.
    result_list = results if isinstance(results, list) else []
    errored = [r for r in result_list if isinstance(r, dict) and r.get("error")]
    run_failed = bool(errored) and len(errored) == len(result_list)
    run_status = "failed" if run_failed else "completed"
    run_error = errored[0].get("error") if run_failed else None

    if run_failed:
        notify_automation_failed(
            db,
            automation=auto,
            error=run_error,
            detail="Extraction failed on every input document.",
        )

    output_config = auto.get("output_config") or {}
    if not output_config:
        if extraction_event_id:
            db.extraction_trigger_event.update_one(
                {"_id": ObjectId(extraction_event_id)},
                {"$set": {
                    "status": run_status,
                    "error": run_error,
                    "result": results,
                    "completed_at": datetime.now(timezone.utc),
                }},
            )
        _notify_automatic_run_finished(db, auto, run_status, started_by, extraction_event_id, document_uuids)
        return {"status": run_status, "results": results}

    automation_dict = {
        "name": auto.get("name"),
        "user_id": auto.get("user_id"),
        "trigger_type": auto.get("trigger_type"),
        "_id": auto["_id"],
    }

    result_doc = {
        "automation_user_id": auto.get("user_id"),
        "status": run_status,
        "error": run_error,
        "trigger_type": auto.get("trigger_type", "api"),
        "final_output": {"output": results},
    }

    outputs: _ExtractionDelivery = {"storage": None, "notifications": [], "webhooks": []}

    # Storage — nothing worth writing when every document errored.
    storage_cfg = output_config.get("storage", {})
    if not run_failed and storage_cfg.get("enabled"):
        try:
            path = save_extraction_results_to_folder(results, automation_dict, storage_cfg)
            outputs["storage"] = {"status": "completed", "path": path}
        except Exception as e:
            logger.error("Failed to save extraction results: %s", e)
            outputs["storage"] = {"status": "failed", "error": str(e)}

    # Notifications
    for notification in output_config.get("notifications", []):
        try:
            if should_send_notification(result_doc, notification):
                send_workflow_notification(result_doc, notification)
                outputs["notifications"].append({
                    "channel": notification.get("channel"),
                    "status": "sent",
                })
        except Exception as e:
            outputs["notifications"].append({
                "channel": notification.get("channel"),
                "status": "failed",
                "error": str(e),
            })

    # Webhooks
    for webhook_cfg in output_config.get("webhooks", []):
        try:
            call_webhook(result_doc, webhook_cfg)
            outputs["webhooks"].append({"url": webhook_cfg.get("url"), "status": "sent"})
        except Exception as e:
            outputs["webhooks"].append({
                "url": webhook_cfg.get("url"),
                "status": "failed",
                "error": str(e),
            })

    # Outputs that failed are disclosed, not swallowed (#810): the extraction
    # ran, but a library save, notification or webhook never left the building.
    delivery_failures: list[str] = []
    if outputs["storage"] and outputs["storage"].get("status") == "failed":
        delivery_failures.append(f"library save failed: {str(outputs['storage'].get('error'))[:200]}")
    for n in outputs["notifications"]:
        if n.get("status") == "failed":
            delivery_failures.append(f"notification ({n.get('channel') or 'configured'}) failed: {str(n.get('error'))[:200]}")
    for w in outputs["webhooks"]:
        if w.get("status") == "failed":
            delivery_failures.append(f"webhook ({w.get('url') or 'configured'}) failed: {str(w.get('error'))[:200]}")
    if delivery_failures:
        # delivery_failed, not automation_failed: the extraction RAN and its
        # results exist; coalescing onto automation_failed would overwrite an
        # unread genuine dispatch failure's detail.
        from app.services.failure_notifications import notify_delivery_failed

        notify_delivery_failed(
            db, automation=auto,
            detail=(
                "The extraction ran, but "
                f"{len(delivery_failures)} configured output(s) failed to "
                "deliver: " + "; ".join(delivery_failures)
            ),
        )

    # Persist results and close out the extraction event
    if extraction_event_id:
        now = datetime.now(timezone.utc)
        duration_ms = int((now - ext_started_at).total_seconds() * 1000) if ext_started_at else None
        db.extraction_trigger_event.update_one(
            {"_id": ObjectId(extraction_event_id)},
            {"$set": {
                "status": run_status,
                "error": run_error,
                "result": results,
                "completed_at": now,
                "duration_ms": duration_ms,
            }},
        )

        # Deliver per-request callback and clean up temp docs
        ext_event = db.extraction_trigger_event.find_one({"_id": ObjectId(extraction_event_id)})
        trigger_ctx = (ext_event.get("trigger_context") or {}) if ext_event else {}

        # Clean up temporary API text-input documents
        temp_uuids = trigger_ctx.get("temp_doc_uuids", [])
        if temp_uuids:
            db.smart_document.delete_many({"uuid": {"$in": temp_uuids}})

        cb_url = trigger_ctx.get("callback_url")
        if cb_url:
            deliver_callback.delay(
                trigger_event_id=extraction_event_id,
                callback_url=cb_url,
                payload={
                    "event": (
                        "automation.failed" if run_failed else "automation.completed"
                    ),
                    "trigger_event_id": extraction_event_id,
                    "automation_id": automation_id,
                    "action_type": "extraction",
                    "status": run_status,
                    "output": results,
                    "error": run_error,
                    "completed_at": now.isoformat(),
                    "timestamp": now.isoformat(),
                },
                user_id=user_id,
            )

    _notify_automatic_run_finished(db, auto, run_status, started_by, extraction_event_id, document_uuids)
    return {"status": run_status, "outputs": outputs}


# Runs nobody clicked: a file arriving in a watched folder, or a schedule.
AUTOMATIC_TRIGGERS = frozenset({"folder_watch", "schedule"})


def _notify_automatic_run_finished(
    db: Database[dict], auto: dict, run_status: str, started_by: str | None,
    extraction_event_id: str | None, document_uuids: list[str],
) -> None:
    """Bell the owner when an automatic extraction run completes.

    Failures already bell (notify_automation_failed). A run someone clicked
    Run now on is watched in the editor and needs no bell.
    """
    if run_status != "completed" or started_by not in AUTOMATIC_TRIGGERS:
        return
    from app.services.run_notifications import notify_automation_run_completed

    title = None
    if len(document_uuids) == 1:
        doc = db.smart_document.find_one({"uuid": document_uuids[0]}, {"title": 1})
        title = (doc or {}).get("title")
    notify_automation_run_completed(db, automation=auto, run_id=extraction_event_id, document_title=title)


# ---------------------------------------------------------------------------
# Deliver per-request callback with retries + HMAC signing
# ---------------------------------------------------------------------------


CALLBACK_RETRY_DELAYS = [10, 30, 90, 270, 810]


@celery_app.task(
    bind=True,
    name="tasks.passive.deliver_callback",
    max_retries=5,
    default_retry_delay=10,
)
def deliver_callback(
    self: Task,
    trigger_event_id: str,
    callback_url: str,
    payload: dict,
    user_id: str,
) -> dict:
    """POST results to a caller-provided callback URL with HMAC signing and retries."""
    import json

    import httpx

    from app.services.output_handlers import compute_webhook_signature
    from app.utils.url_validation import allowed_private_hosts, validate_outbound_url

    db = get_sync_db()
    try:
        validate_outbound_url(
            callback_url,
            allowed_hosts=allowed_private_hosts(db.system_config.find_one() or {}),
        )
    except ValueError as e:
        logger.error("Invalid callback_url for event %s: %s", trigger_event_id, e)
        return {"status": "rejected", "error": str(e)}

    # Sign with the stored API-token hash. Receivers derive the signing
    # secret from their plaintext token via sha256(token) — the server never
    # stores plaintext, so the hash is the only shared value available.
    user = db.user.find_one({"user_id": user_id})
    signing_secret = (user.get("api_token_hash") or "") if user else ""

    payload_bytes = json.dumps(payload, default=str).encode("utf-8")

    headers = {"Content-Type": "application/json", "X-Webhook-Id": trigger_event_id}
    if signing_secret:
        headers["X-Webhook-Signature"] = compute_webhook_signature(payload_bytes, signing_secret)

    try:
        resp = httpx.post(callback_url, content=payload_bytes, headers=headers, timeout=15.0)
        resp.raise_for_status()
        return {"status": "delivered", "http_status": resp.status_code}
    except (httpx.HTTPStatusError, httpx.TimeoutException, httpx.ConnectError) as exc:
        delay = CALLBACK_RETRY_DELAYS[min(self.request.retries, len(CALLBACK_RETRY_DELAYS) - 1)]
        logger.warning(
            "Callback delivery failed for %s (attempt %d): %s — retrying in %ds",
            trigger_event_id, self.request.retries + 1, exc, delay,
        )
        raise self.retry(exc=exc, countdown=delay)


# ---------------------------------------------------------------------------
# Beat task: cleanup old trigger events (daily)
# ---------------------------------------------------------------------------


@celery_app.task(
    bind=True,
    name="tasks.passive.cleanup_old_trigger_events",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=3,
    default_retry_delay=10,
)
def cleanup_old_trigger_events(self: Task) -> dict:
    """Delete completed/failed/skipped trigger events older than 30 days."""
    db = get_sync_db()
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)

    result = db.workflow_trigger_event.delete_many({
        "status": {"$in": ["completed", "failed", "skipped"]},
        "created_at": {"$lt": cutoff},
    })

    return {
        "deleted_count": result.deleted_count,
        "cutoff_date": cutoff.isoformat(),
    }
