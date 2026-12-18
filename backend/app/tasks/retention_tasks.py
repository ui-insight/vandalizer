"""Celery beat tasks for data retention policy enforcement."""

import asyncio
import datetime
import logging
import math
from typing import Any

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
def schedule_deletions_task(self):
    """Find documents past retention period and schedule them for deletion."""
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_schedule_deletions())
    finally:
        loop.close()


async def _schedule_deletions():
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
def execute_soft_deletes_task(self):
    """Soft-delete documents past their scheduled deletion date."""
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_execute_soft_deletes())
    finally:
        loop.close()


async def _execute_soft_deletes():
    from app.database import init_db
    from app.config import Settings

    settings = Settings()
    await init_db(settings)

    from app.models.document import SmartDocument

    now = datetime.datetime.now(tz=datetime.timezone.utc)

    docs = await SmartDocument.find(
        SmartDocument.scheduled_deletion_at <= now,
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
def execute_hard_deletes_task(self):
    """Permanently delete documents after grace period."""
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_execute_hard_deletes())
    finally:
        loop.close()


async def _execute_hard_deletes() -> None:
    from app.database import init_db
    from app.config import Settings

    settings = Settings()
    await init_db(settings)

    from app.models.document import SmartDocument
    from app.models.system_config import SystemConfig
    from app.services.file_service import purge_document

    config = await SystemConfig.get_config()
    retention_config = config.get_retention_config()

    if not retention_config.get("enabled"):
        return

    now = datetime.datetime.now(tz=datetime.timezone.utc)
    policies = retention_config.get("policies", {})
    deleted_count = 0
    failed: list[str] = []
    first_error: Exception | None = None

    # soft_deleted_at is written only by _execute_soft_deletes, as an aware
    # UTC time; MongoDB stores it as UTC and returns it naive. The age check
    # is made in the query, against an aware UTC cutoff, so both sides are
    # UTC (comparing the naive value read back with an aware ``now`` in
    # Python raised TypeError, and nothing was ever hard-deleted, #1317).
    # ``$lte`` against a date matches only dates: a row with no
    # soft_deleted_at, or one that is not a date, is kept.
    #
    # Only documents whose classification has a policy are considered (a
    # document with none is "unrestricted", as when it was scheduled); a
    # grace period that is not a positive number of days keeps them.
    for classification, policy in policies.items():
        grace_days = policy.get("soft_delete_grace_days", 30) if isinstance(policy, dict) else None
        cutoff = _retention_cutoff(now, grace_days, f"trashed {classification} documents")
        if cutoff is None:
            continue
        of_class: dict = {"classification": classification}
        if classification == "unrestricted":
            of_class = {"$or": [{"classification": classification}, {"classification": None}]}
        query = {
            **of_class,
            "soft_deleted": True,
            "retention_hold": {"$ne": True},
            "soft_deleted_at": {"$lte": cutoff},
        }
        # Ids only, so a large backlog is not loaded at once (a document
        # holds its whole text); each one is read and deleted in turn.
        cursor = SmartDocument.get_motor_collection().find(query, {"uuid": 1})
        async for doc in cursor:
            try:
                # Read with the same conditions just before the delete: a hold
                # put on since the query keeps the document.
                current = await SmartDocument.find_one({**query, "_id": doc["_id"]})
                if current is None:
                    continue
                await purge_document(
                    current, settings, actor_user_id="retention", actor_type="system",
                    action="document.retention_delete", chunk_owners=(current.user_id,),
                )
                deleted_count += 1
            except SoftTimeLimitExceeded:
                raise
            except Exception as exc:
                logger.exception("Retention could not hard-delete document %s", doc.get("uuid"))
                failed.append(str(doc.get("uuid")))
                first_error = first_error or exc

    if deleted_count:
        logger.info("Hard-deleted %d documents", deleted_count)
    if failed:
        raise RuntimeError(f"Retention could not hard-delete {len(failed)} documents") from first_error


#: Conversations purged per batch, and ids per ``$in`` in each delete.
_PURGE_BATCH = 500


def _chunks(ids: list, size: int = _PURGE_BATCH) -> list[list]:
    return [ids[start:start + size] for start in range(0, len(ids), size)]


async def _purge_conversation_batch(batch: list[dict]) -> dict[str, int]:
    """Delete one batch of conversations and everything they own.

    What goes is what deleting the chat in the app deletes
    (``DELETE /api/chat/history/{uuid}`` and ``activity_service.delete_activity``):
    the messages, file attachments and link attachments the conversation
    lists, then the conversation, and with it its chat-list entry. Those
    lists are the only link: a message or an attachment has no field naming
    its conversation, and each is created for one conversation and listed by
    it alone. Nothing a conversation only points to (library documents,
    folders, knowledge bases, saved pages, feedback) is touched.

    The children go first and the conversations last, by id, so a run that
    stops midway leaves a conversation that is still past the cutoff and
    still lists what is left of its children: the next run finishes it.

    No write path shares an id between conversations, but on the side of
    deleting less, an id that a conversation outside the batch also lists
    is left alone.
    """
    from app.models.activity import ActivityEvent, ActivityType
    from app.models.chat import ChatConversation, ChatMessage, FileAttachment, UrlAttachment

    counts = {"messages": 0, "file attachments": 0, "link attachments": 0, "chat-list entries": 0,
              "conversations": 0}

    async def _delete(model: Any, what: str, query: dict) -> None:
        result = await model.find(query).delete()
        counts[what] += getattr(result, "deleted_count", 0) or 0

    batch_ids = [raw["_id"] for raw in batch]
    conversations = ChatConversation.get_motor_collection()

    async def _listed_elsewhere(field: str, ids: list) -> set:
        """The *ids* that a conversation outside this batch also lists."""
        shared: set = set()
        for chunk in _chunks(ids):
            async for other in conversations.find(
                {field: {"$in": chunk}, "_id": {"$nin": batch_ids}}, {field: 1},
            ):
                shared.update(set(other.get(field) or []) & set(chunk))
        return shared

    owned = [
        (ChatMessage, "messages", "messages"),
        (FileAttachment, "file attachments", "file_attachments"),
        (UrlAttachment, "link attachments", "url_attachments"),
    ]
    for model, what, field in owned:
        ids = [child for raw in batch for child in (raw.get(field) or [])]
        shared = await _listed_elsewhere(field, ids) if ids else set()
        if shared:
            logger.warning("Retention kept %d %s that another conversation also lists", len(shared), what)
        for chunk in _chunks([child for child in ids if child not in shared]):
            await _delete(model, what, {"_id": {"$in": chunk}})

    # A chat's entry in the chat list is an ActivityEvent of type
    # "conversation" whose conversation_id is the conversation's uuid. Matched
    # on a non-empty uuid only: an empty one would select every chat entry
    # that has no conversation_id.
    uuids = [raw["uuid"] for raw in batch if raw.get("uuid")]
    for chunk in _chunks(uuids):
        await _delete(ActivityEvent, "chat-list entries",
                      {"type": ActivityType.CONVERSATION.value, "conversation_id": {"$in": chunk}})

    await _delete(ChatConversation, "conversations", {"_id": {"$in": batch_ids}})
    return counts


def _last_used_on_or_before(cutoff: datetime.datetime) -> dict:
    """The conversations last used on or before *cutoff*.

    Last use is ``updated_at``, which every turn and every attachment moves
    (``ChatConversation.add_message``, the attach-file and attach-link
    routes); a conversation started long ago and used yesterday is kept. A
    row with no ``updated_at`` falls back to ``created_at``. A row with
    neither, or with a value that is not a date (``$lte`` against a date
    matches only dates), is kept.
    """
    return {"$or": [
        {"updated_at": {"$lte": cutoff}},
        {"updated_at": {"$exists": False}, "created_at": {"$lte": cutoff}},
    ]}


_OWNED_LISTS = ("messages", "file_attachments", "url_attachments")


def _with_object_ids(raw: dict) -> dict | None:
    """*raw* with its listed ids as ObjectIds, or None to keep the conversation.

    The model stores ObjectIds; a row written otherwise may hold their hex
    strings, which the app reads (and its delete removes) as ObjectIds, but
    which match no ``_id`` as given. They are converted the same way. A
    listed id that is neither is not understood, and the conversation is kept
    rather than deleted with rows it may own.
    """
    from bson import ObjectId

    fixed = dict(raw)
    for field in _OWNED_LISTS:
        ids = []
        for child in raw.get(field) or []:
            if isinstance(child, str) and ObjectId.is_valid(child):
                child = ObjectId(child)
            if not isinstance(child, ObjectId):
                return None
            ids.append(child)
        fixed[field] = ids
    return fixed


async def _purge_conversations(cutoff: datetime.datetime) -> dict[str, int]:
    """Delete the conversations last used on or before *cutoff*, with what
    they own, :data:`_PURGE_BATCH` conversations at a time."""
    from app.models.chat import ChatConversation

    totals: dict[str, int] = {}
    batch: list[dict] = []

    async def _flush() -> None:
        for what, n in (await _purge_conversation_batch(batch)).items():
            totals[what] = totals.get(what, 0) + n
        batch.clear()

    cursor = ChatConversation.get_motor_collection().find(
        _last_used_on_or_before(cutoff),
        {"uuid": 1, "messages": 1, "file_attachments": 1, "url_attachments": 1},
    )
    async for raw in cursor:
        fixed = _with_object_ids(raw)
        if fixed is None:
            logger.warning("Retention kept conversation %s: it lists an id that is not an ObjectId", raw.get("_id"))
            continue
        batch.append(fixed)
        if len(batch) >= _PURGE_BATCH:
            await _flush()
    if batch:
        await _flush()
    return totals


@celery.task(name="tasks.retention.cleanup_ancillary", bind=True)
def cleanup_ancillary_task(self):
    """Clean up old activity logs, chats, and workflow results."""
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_cleanup_ancillary())
    finally:
        loop.close()


async def _cleanup_ancillary():
    from app.database import init_db
    from app.config import Settings

    settings = Settings()
    await init_db(settings)

    from app.models.system_config import SystemConfig
    from app.models.activity import ActivityEvent, ActivityType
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
    # ChatConversation.created_at and updated_at are written by datetime.now():
    # local time with no timezone, which MongoDB stores as given. The cutoff is
    # put in the same terms, so a server whose clock is behind UTC does not
    # delete conversations that many hours early.
    chat_cutoff = _retention_cutoff(
        now.astimezone().replace(tzinfo=None), retention_config.get("chat_retention_days", 365),
        "chat conversations",
    )
    wf_cutoff = _retention_cutoff(
        now, retention_config.get("workflow_result_retention_days", 365), "workflow results and knowledge-base queries",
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
        # With their messages, attachments and chat-list entries, in batches,
        # each batch's conversations last (see _purge_conversation_batch).
        counts = await _purge_conversations(cutoff)
        for what, n in counts.items():
            if n:
                logger.info("Deleted %d %s of old chat conversations", n, what)

    # Clean up old workflow results
    async def _purge_workflow_results(cutoff: datetime.datetime) -> None:
        wf_result = await WorkflowResult.find(
            WorkflowResult.start_time <= cutoff,
        ).delete()
        if wf_result and wf_result.deleted_count:
            logger.info("Deleted %d old workflow results", wf_result.deleted_count)

    # API knowledge-base queries keep the caller's context beside the answer,
    # like a workflow run keeps its inputs, so they expire on the same clock.
    async def _purge_knowledge_queries(cutoff: datetime.datetime) -> None:
        from app.models.knowledge_query import KnowledgeQuery

        kq_result = await KnowledgeQuery.find(
            KnowledgeQuery.created_at <= cutoff,
        ).delete()
        if kq_result and kq_result.deleted_count:
            logger.info("Deleted %d old knowledge-base queries", kq_result.deleted_count)

    # Each step runs even if an earlier one failed: a wrong field name in the
    # first step used to stop every later purge (#1317). A failure is logged
    # with its traceback and the task still ends in error, so it is not hidden.
    steps = [
        ("activity events", activity_cutoff, _purge_activity),
        ("chat conversations", chat_cutoff, _purge_chats),
        ("workflow results", wf_cutoff, _purge_workflow_results),
        ("knowledge-base queries", wf_cutoff, _purge_knowledge_queries),
    ]
    failed = []
    first_error = None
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
