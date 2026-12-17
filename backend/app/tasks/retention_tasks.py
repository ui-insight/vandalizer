"""Celery beat tasks for data retention policy enforcement."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from celery import Task


import asyncio
import datetime
import logging
import math

from celery.exceptions import SoftTimeLimitExceeded

from app.celery_app import celery

logger = logging.getLogger(__name__)


def _retention_cutoff(now: datetime.datetime, days: object, what: str) -> datetime.datetime | None:
    """*now* minus *days*, or None when *days* is not a positive number.

    A period of 0, a negative number, None or anything that is not a number
    means "keep": the step is skipped. It never means "delete everything",
    which is what ``now - 0 days`` would select (#1317).
    """
    if isinstance(days, bool) or not isinstance(days, (int, float)) or not math.isfinite(days) or days <= 0:
        logger.info("Retention period for %s is %r, not a positive number of days: keeping them", what, days)
        return None
    try:
        return now - datetime.timedelta(days=days)
    except OverflowError:
        logger.info("Retention period for %s is %r, too long to compute: keeping them", what, days)
        return None


@celery.task(name="tasks.retention.schedule_deletions", bind=True)
def schedule_deletions_task(self: Task) -> None:
    """Find documents past retention period and schedule them for deletion."""
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_schedule_deletions())
    finally:
        loop.close()


async def _schedule_deletions() -> None:
    from app.database import init_db
    from app.config import Settings

    settings = Settings()
    await init_db(settings)

    from app.models.document import SmartDocument
    from app.models.system_config import SystemConfig

    config = await SystemConfig.get_config()
    retention_config = config.get_retention_config()

    if not retention_config.get("enabled"):
        return

    now = datetime.datetime.now(tz=datetime.timezone.utc)
    policies = retention_config.get("policies", {})
    scheduled_count = 0

    for classification, policy in policies.items():
        retention_days = policy.get("retention_days")
        cutoff = _retention_cutoff(now, retention_days, f"{classification} documents")
        if cutoff is None:
            continue

        docs = await SmartDocument.find(
            SmartDocument.classification == classification,
            SmartDocument.created_at <= cutoff,
            SmartDocument.soft_deleted != True,  # noqa: E712
            SmartDocument.retention_hold != True,  # noqa: E712
            SmartDocument.scheduled_deletion_at == None,  # noqa: E711
        ).to_list()

        for doc in docs:
            doc.scheduled_deletion_at = now + datetime.timedelta(days=7)
            await doc.save()
            scheduled_count += 1

    logger.info("Scheduled %d documents for deletion", scheduled_count)


@celery.task(name="tasks.retention.execute_soft_deletes", bind=True)
def execute_soft_deletes_task(self: Task) -> None:
    """Soft-delete documents past their scheduled deletion date."""
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_execute_soft_deletes())
    finally:
        loop.close()


async def _execute_soft_deletes() -> None:
    from app.database import init_db
    from app.config import Settings

    settings = Settings()
    await init_db(settings)

    from app.models.document import SmartDocument

    now = datetime.datetime.now(tz=datetime.timezone.utc)

    docs = await SmartDocument.find(
        {"scheduled_deletion_at": {"$lte": now}},
        SmartDocument.soft_deleted != True,  # noqa: E712
        SmartDocument.retention_hold != True,  # noqa: E712
    ).to_list()

    for doc in docs:
        doc.soft_deleted = True
        doc.soft_deleted_at = now
        await doc.save()

    if docs:
        logger.info("Soft-deleted %d documents", len(docs))


@celery.task(name="tasks.retention.execute_hard_deletes", bind=True)
def execute_hard_deletes_task(self: Task) -> None:
    """Permanently delete documents after grace period."""
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_execute_hard_deletes())
    finally:
        loop.close()


async def _execute_hard_deletes() -> None:
    import os

    from app.database import init_db
    from app.config import Settings

    settings = Settings()
    await init_db(settings)

    from app.models.document import SmartDocument
    from app.models.system_config import SystemConfig

    config = await SystemConfig.get_config()
    retention_config = config.get_retention_config()

    if not retention_config.get("enabled"):
        return

    now = datetime.datetime.now(tz=datetime.timezone.utc)
    policies = retention_config.get("policies", {})
    deleted_count = 0

    docs = await SmartDocument.find(
        SmartDocument.soft_deleted == True,  # noqa: E712
        SmartDocument.retention_hold != True,  # noqa: E712
    ).to_list()

    for doc in docs:
        classification = doc.classification or "unrestricted"
        policy = policies.get(classification, {})
        grace_days = policy.get("soft_delete_grace_days", 30)

        if not doc.soft_deleted_at:
            continue

        grace_cutoff = doc.soft_deleted_at + datetime.timedelta(days=grace_days)
        if now < grace_cutoff:
            continue

        # Delete physical file
        if doc.path and os.path.exists(doc.path):
            try:
                os.remove(doc.path)
            except OSError:
                logger.warning("Failed to delete file %s", doc.path)

        # Delete from MongoDB
        await doc.delete()
        deleted_count += 1

        # Delete its chunks from ChromaDB. They live in the uploader's own
        # collection under ``document_id``; this used to target a "documents"
        # collection and a ``document_uuid`` key, neither of which exists, so
        # nothing was ever removed (#1292).
        from app.services.document_manager import purge_chunks_for_documents

        await purge_chunks_for_documents([(doc.uuid, (doc.user_id,))])

    if deleted_count:
        logger.info("Hard-deleted %d documents", deleted_count)


async def _delete_chat_attachments(cutoff: datetime.datetime) -> int:
    """Delete the file attachments of conversations created on or before *cutoff*."""
    from app.models.chat import ChatConversation, FileAttachment

    ids: list = []
    cursor = ChatConversation.get_motor_collection().find(
        {"created_at": {"$lte": cutoff}, "file_attachments.0": {"$exists": True}}, {"file_attachments": 1},
    )
    async for raw in cursor:
        ids.extend(raw.get("file_attachments") or [])
    deleted = 0
    for start in range(0, len(ids), 500):
        result = await FileAttachment.find({"_id": {"$in": ids[start:start + 500]}}).delete()
        deleted += getattr(result, "deleted_count", 0) or 0
    return deleted


async def _delete_chat_activity(cutoff: datetime.datetime) -> int:
    """Delete the chat-list entries of conversations created on or before *cutoff*.

    A chat's entry in the chat list is an ActivityEvent of type "conversation"
    whose ``conversation_id`` is the conversation's uuid. It is removed with
    its conversation, on the chat period, not on the activity period.
    """
    from app.models.activity import ActivityEvent, ActivityType
    from app.models.chat import ChatConversation

    deleted = 0
    uuids: list = []

    async def _flush() -> None:
        nonlocal deleted
        result = await ActivityEvent.find(
            {"type": ActivityType.CONVERSATION.value, "conversation_id": {"$in": list(uuids)}},
        ).delete()
        deleted += getattr(result, "deleted_count", 0) or 0
        uuids.clear()

    cursor = ChatConversation.get_motor_collection().find({"created_at": {"$lte": cutoff}}, {"uuid": 1})
    async for raw in cursor:
        if raw.get("uuid"):
            uuids.append(raw["uuid"])
        if len(uuids) >= 500:
            await _flush()
    if uuids:
        await _flush()
    return deleted


@celery.task(name="tasks.retention.cleanup_ancillary", bind=True)
def cleanup_ancillary_task(self: Task) -> None:
    """Clean up old activity logs, chats, and workflow results."""
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_cleanup_ancillary())
    finally:
        loop.close()


async def _cleanup_ancillary() -> None:
    from app.database import init_db
    from app.config import Settings

    settings = Settings()
    await init_db(settings)

    from app.models.system_config import SystemConfig
    from app.models.activity import ActivityEvent, ActivityType
    from app.models.chat import ChatConversation
    from app.models.workflow import WorkflowResult

    config = await SystemConfig.get_config()
    retention_config = config.get_retention_config()

    if not retention_config.get("enabled"):
        return

    now = datetime.datetime.now(tz=datetime.timezone.utc)

    # A period that is not a positive number of days gives no cutoff, and its
    # step is skipped (see _retention_cutoff).
    activity_cutoff = _retention_cutoff(
        now, retention_config.get("activity_retention_days", 180), "activity",
    )
    # ChatConversation.created_at is written by datetime.now(): local time with
    # no timezone, which MongoDB stores as given. The cutoff is put in the same
    # terms, so a server whose clock is behind UTC does not delete
    # conversations that many hours early.
    chat_cutoff = _retention_cutoff(
        now.astimezone().replace(tzinfo=None), retention_config.get("chat_retention_days", 365),
        "chat conversations",
    )
    wf_cutoff = _retention_cutoff(
        now, retention_config.get("workflow_result_retention_days", 365), "workflow results",
    )

    # Clean up old activity events. ActivityEvent's timestamp is started_at;
    # it has no created_at (#1317). A chat's own entry is left alone here: it
    # is the row the chat list is built from and its started_at never moves,
    # so it goes with its conversation in the next step, not on this period.
    async def _purge_activity(cutoff: datetime.datetime) -> None:
        activity_result = await ActivityEvent.find(
            ActivityEvent.started_at <= cutoff,
            ActivityEvent.type != ActivityType.CONVERSATION.value,
        ).delete()
        if activity_result and activity_result.deleted_count:
            logger.info("Deleted %d old activity events", activity_result.deleted_count)

    # Clean up old chat conversations
    async def _purge_chats(cutoff: datetime.datetime) -> None:
        # Their attached files first: a FileAttachment belongs to one conversation
        # and holds the file's text (for a large spreadsheet, all of it), which
        # must not outlive the conversation. Deleted before the conversations, so
        # a run that stops between the two leaves nothing unreachable.
        attachments_deleted = await _delete_chat_attachments(cutoff)
        if attachments_deleted:
            logger.info("Deleted %d file attachments of old chat conversations", attachments_deleted)
        # Their chat-list entries before the conversations too: an entry is
        # found through its conversation, so one left behind by a run that
        # stopped after the conversations were gone could never be found again.
        entries_deleted = await _delete_chat_activity(cutoff)
        if entries_deleted:
            logger.info("Deleted %d chat-list entries of old chat conversations", entries_deleted)
        chat_result = await ChatConversation.find(
            ChatConversation.created_at <= cutoff,
        ).delete()
        if chat_result and chat_result.deleted_count:
            logger.info("Deleted %d old chat conversations", chat_result.deleted_count)

    # Clean up old workflow results
    async def _purge_workflow_results(cutoff: datetime.datetime) -> None:
        wf_result = await WorkflowResult.find(
            WorkflowResult.start_time <= cutoff,
        ).delete()
        if wf_result and wf_result.deleted_count:
            logger.info("Deleted %d old workflow results", wf_result.deleted_count)

    # Each step runs even if an earlier one failed: a wrong field name in the
    # first step used to stop every later purge (#1317). A failure is logged
    # with its traceback and the task still ends in error, so it is not hidden.
    steps = [
        ("activity events", activity_cutoff, _purge_activity),
        ("chat conversations", chat_cutoff, _purge_chats),
        ("workflow results", wf_cutoff, _purge_workflow_results),
    ]
    failed: list[str] = []
    first_error: Exception | None = None
    for label, cutoff, step in steps:
        if cutoff is None:
            continue
        try:
            await step(cutoff)
        except SoftTimeLimitExceeded:
            # Out of time: stop here instead of starting the next step.
            raise
        except Exception as exc:
            logger.exception("Retention cleanup of old %s failed", label)
            failed.append(label)
            first_error = first_error or exc
    if failed:
        raise RuntimeError("Retention cleanup failed for: " + ", ".join(failed)) from first_error
