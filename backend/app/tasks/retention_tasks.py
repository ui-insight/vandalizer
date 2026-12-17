"""Celery beat tasks for data retention policy enforcement."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from celery import Task


import asyncio
import datetime
import logging

from app.celery_app import celery

logger = logging.getLogger(__name__)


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
        if not retention_days:
            continue

        cutoff = now - datetime.timedelta(days=retention_days)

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
    from app.models.activity import ActivityEvent
    from app.models.chat import ChatConversation
    from app.models.workflow import WorkflowResult

    config = await SystemConfig.get_config()
    retention_config = config.get_retention_config()

    if not retention_config.get("enabled"):
        return

    now = datetime.datetime.now(tz=datetime.timezone.utc)

    activity_days = retention_config.get("activity_retention_days", 180)
    activity_cutoff = now - datetime.timedelta(days=activity_days)
    chat_days = retention_config.get("chat_retention_days", 365)
    chat_cutoff = now - datetime.timedelta(days=chat_days)
    wf_days = retention_config.get("workflow_result_retention_days", 365)
    wf_cutoff = now - datetime.timedelta(days=wf_days)

    # Clean up old activity events. ActivityEvent's timestamp is started_at;
    # it has no created_at (#1317).
    async def _purge_activity() -> None:
        activity_result = await ActivityEvent.find(
            ActivityEvent.started_at <= activity_cutoff,
        ).delete()
        if activity_result and activity_result.deleted_count:
            logger.info("Deleted %d old activity events", activity_result.deleted_count)

    # Clean up old chat conversations
    async def _purge_chats() -> None:
        # Their attached files first: a FileAttachment belongs to one conversation
        # and holds the file's text (for a large spreadsheet, all of it), which
        # must not outlive the conversation. Deleted before the conversations, so
        # a run that stops between the two leaves nothing unreachable.
        attachments_deleted = await _delete_chat_attachments(chat_cutoff)
        if attachments_deleted:
            logger.info("Deleted %d file attachments of old chat conversations", attachments_deleted)
        chat_result = await ChatConversation.find(
            ChatConversation.created_at <= chat_cutoff,
        ).delete()
        if chat_result and chat_result.deleted_count:
            logger.info("Deleted %d old chat conversations", chat_result.deleted_count)

    # Clean up old workflow results
    async def _purge_workflow_results() -> None:
        wf_result = await WorkflowResult.find(
            WorkflowResult.start_time <= wf_cutoff,
        ).delete()
        if wf_result and wf_result.deleted_count:
            logger.info("Deleted %d old workflow results", wf_result.deleted_count)

    # Each step runs even if an earlier one failed: a wrong field name in the
    # first step used to stop every later purge (#1317). A failure is logged
    # with its traceback and the task still ends in error, so it is not hidden.
    steps = [
        ("activity events", _purge_activity),
        ("chat conversations", _purge_chats),
        ("workflow results", _purge_workflow_results),
    ]
    failed: list[str] = []
    first_error: Exception | None = None
    for label, step in steps:
        try:
            await step()
        except Exception as exc:
            logger.exception("Retention cleanup of old %s failed", label)
            failed.append(label)
            first_error = first_error or exc
    if failed:
        raise RuntimeError("Retention cleanup failed for: " + ", ".join(failed)) from first_error
