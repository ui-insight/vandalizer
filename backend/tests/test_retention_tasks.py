"""Tests for async helper functions in app.tasks.retention_tasks.

Verifies scheduling, soft-delete, hard-delete, and ancillary cleanup logic.
"""

import collections
import contextlib
import datetime
import hashlib
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


_Cmp = collections.namedtuple("_Cmp", "field op value")

_LABELS: dict = {}


def _oid(label):
    """A fixed ObjectId for *label*: listed ids are ObjectIds, as the model
    stores them. ``_FakeModel.ids()`` reports them by label."""
    from bson import ObjectId

    oid = ObjectId(hashlib.md5(label.encode()).hexdigest()[:24])
    _LABELS[oid] = label
    return oid


def _oids(*labels):
    return [_oid(label) for label in labels]


class _Field:
    """Stand-in for a Beanie ExpressionField: a comparison records the field,
    the operator and the value, as the query expression would carry them."""

    def __init__(self, name=""):
        self.name = name

    def __le__(self, other): return _Cmp(self.name, "<=", other)
    def __ge__(self, other): return _Cmp(self.name, ">=", other)
    def __lt__(self, other): return _Cmp(self.name, "<", other)
    def __gt__(self, other): return _Cmp(self.name, ">", other)
    def __eq__(self, other): return _Cmp(self.name, "==", other)
    def __ne__(self, other): return _Cmp(self.name, "!=", other)
    def __hash__(self): return id(self)


class TestScheduleDeletions:
    @pytest.mark.asyncio
    async def test_finds_expired_docs_and_schedules(self):
        """Expired documents get scheduled_deletion_at set."""
        mock_config = MagicMock()
        mock_config.get_retention_config.return_value = {
            "enabled": True,
            "policies": {
                "unrestricted": {"retention_days": 30},
            },
        }

        doc = MagicMock()
        doc.scheduled_deletion_at = None
        doc.save = AsyncMock()

        mock_find_query = MagicMock()
        mock_find_query.to_list = AsyncMock(return_value=[doc])

        with patch("app.database.init_db", new_callable=AsyncMock), \
             patch("app.config.Settings"), \
             patch("app.models.system_config.SystemConfig") as MockConfig, \
             patch("app.models.document.SmartDocument") as MockDoc:
            MockConfig.get_config = AsyncMock(return_value=mock_config)
            MockDoc.find = MagicMock(return_value=mock_find_query)
            MockDoc.classification = _Field()
            MockDoc.created_at = _Field()
            MockDoc.soft_deleted = _Field()
            MockDoc.retention_hold = _Field()
            MockDoc.scheduled_deletion_at = _Field()

            from app.tasks.retention_tasks import _schedule_deletions
            await _schedule_deletions()

        doc.save.assert_awaited_once()
        assert doc.scheduled_deletion_at is not None

    @pytest.mark.asyncio
    async def test_disabled_config_returns_early(self):
        """When retention is disabled, no documents are processed."""
        mock_config = MagicMock()
        mock_config.get_retention_config.return_value = {
            "enabled": False,
        }

        with patch("app.database.init_db", new_callable=AsyncMock), \
             patch("app.config.Settings"), \
             patch("app.models.system_config.SystemConfig") as MockConfig, \
             patch("app.models.document.SmartDocument") as MockDoc:
            MockConfig.get_config = AsyncMock(return_value=mock_config)

            from app.tasks.retention_tasks import _schedule_deletions
            await _schedule_deletions()

        # SmartDocument.find should never be called
        MockDoc.find.assert_not_called()


class TestExecuteSoftDeletes:
    @pytest.mark.asyncio
    async def test_marks_docs_as_soft_deleted(self):
        """Documents past their scheduled_deletion_at are soft-deleted."""
        now = datetime.datetime.now(tz=datetime.timezone.utc)

        doc = MagicMock()
        doc.scheduled_deletion_at = now - datetime.timedelta(hours=1)
        doc.soft_deleted = False
        doc.save = AsyncMock()

        mock_find_query = MagicMock()
        mock_find_query.to_list = AsyncMock(return_value=[doc])

        with patch("app.database.init_db", new_callable=AsyncMock), \
             patch("app.config.Settings"), \
             patch("app.models.document.SmartDocument") as MockDoc:
            MockDoc.find = MagicMock(return_value=mock_find_query)
            MockDoc.scheduled_deletion_at = _Field()
            MockDoc.soft_deleted = _Field()
            MockDoc.retention_hold = _Field()

            from app.tasks.retention_tasks import _execute_soft_deletes
            await _execute_soft_deletes()

        doc.save.assert_awaited_once()
        assert doc.soft_deleted is True
        assert doc.soft_deleted_at is not None


class TestExecuteHardDeletes:
    @pytest.mark.asyncio
    async def test_disabled_config_returns_early(self):
        """When retention is disabled, no hard deletes are performed."""
        mock_config = MagicMock()
        mock_config.get_retention_config.return_value = {
            "enabled": False,
        }

        with patch("app.database.init_db", new_callable=AsyncMock), \
             patch("app.config.Settings"), \
             patch("app.models.system_config.SystemConfig") as MockConfig, \
             patch("app.models.document.SmartDocument") as MockDoc:
            MockConfig.get_config = AsyncMock(return_value=mock_config)

            from app.tasks.retention_tasks import _execute_hard_deletes
            await _execute_hard_deletes()

        MockDoc.find.assert_not_called()
        MockDoc.get_motor_collection.assert_not_called()


class TestCleanupAncillary:
    @pytest.mark.asyncio
    async def test_deletes_old_activity_chats_workflow_results(self):
        """Old activity events, chats, workflow results and API knowledge-base
        queries are deleted."""
        mock_config = MagicMock()
        mock_config.get_retention_config.return_value = {
            "enabled": True,
            "activity_retention_days": 180,
            "chat_retention_days": 365,
            "workflow_result_retention_days": 365,
        }

        activity_result = MagicMock()
        activity_result.deleted_count = 5
        chat_result = MagicMock()
        chat_result.deleted_count = 3
        wf_result = MagicMock()
        wf_result.deleted_count = 2

        mock_activity_query = MagicMock()
        mock_activity_query.delete = AsyncMock(return_value=activity_result)
        mock_chat_query = MagicMock()
        mock_chat_query.delete = AsyncMock(return_value=chat_result)
        mock_wf_query = MagicMock()
        mock_wf_query.delete = AsyncMock(return_value=wf_result)
        mock_kq_query = MagicMock()
        mock_kq_query.delete = AsyncMock(return_value=MagicMock(deleted_count=1))

        with patch("app.database.init_db", new_callable=AsyncMock), \
             patch("app.config.Settings"), \
             patch("app.models.system_config.SystemConfig") as MockConfig, \
             patch("app.models.activity.ActivityEvent") as MockActivity, \
             patch("app.models.chat.ChatConversation") as MockChat, \
             patch("app.models.workflow.WorkflowResult") as MockWF, \
             patch("app.models.knowledge_query.KnowledgeQuery") as MockKQ:
            MockConfig.get_config = AsyncMock(return_value=mock_config)
            MockActivity.find = MagicMock(return_value=mock_activity_query)
            MockActivity.started_at = _Field()
            MockChat.find = MagicMock(return_value=mock_chat_query)
            MockChat.created_at = _Field()
            MockWF.find = MagicMock(return_value=mock_wf_query)
            MockWF.start_time = _Field()
            MockKQ.find = MagicMock(return_value=mock_kq_query)
            MockKQ.created_at = _Field()

            from app.tasks.retention_tasks import _cleanup_ancillary
            await _cleanup_ancillary()

        mock_activity_query.delete.assert_awaited_once()
        # Conversations are found by a cursor and deleted by id, batch by
        # batch; this mock's cursor finds none (see TestChatPurge).
        query, _ = MockChat.get_motor_collection.return_value.find.call_args.args
        assert set(query) == {"$or"}
        mock_wf_query.delete.assert_awaited_once()
        mock_kq_query.delete.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_disabled_config_returns_early(self):
        """When retention is disabled, nothing is cleaned up."""
        mock_config = MagicMock()
        mock_config.get_retention_config.return_value = {
            "enabled": False,
        }

        with patch("app.database.init_db", new_callable=AsyncMock), \
             patch("app.config.Settings"), \
             patch("app.models.system_config.SystemConfig") as MockConfig, \
             patch("app.models.activity.ActivityEvent") as MockActivity:
            MockConfig.get_config = AsyncMock(return_value=mock_config)

            from app.tasks.retention_tasks import _cleanup_ancillary
            await _cleanup_ancillary()

        MockActivity.find.assert_not_called()


# ---------------------------------------------------------------------------
# What the purges select (#1317)
# ---------------------------------------------------------------------------
#
# The tests above replace each model with a MagicMock, which has every
# attribute and answers every query the same way. That is how
# ``ActivityEvent.created_at`` (the field is ``started_at``) shipped: against
# a real database it raised AttributeError and stopped the whole cleanup. They
# also could not tell ``<=`` from ``>=`` or one cutoff from another.
#
# The stand-ins below have only the fields the real model declares, which is
# what Beanie gives an initialised Document class, and they hold rows and
# evaluate each query against them, so a test can say which rows are left.


def _value(row, name):
    if isinstance(row, dict):
        return row.get(name, row.get("id")) if name == "_id" else row.get(name)
    if name == "_id":
        return id(row)
    return getattr(row, name)


def _raw_matches(row, key, cond):
    if key == "$or":
        return any(_raw_all(row, branch) for branch in cond)
    name, _, index = key.partition(".")
    value = _value(row, name)
    if index:  # {"file_attachments.0": {"$exists": True}}: a non-empty list
        assert index == "0" and set(cond) == {"$exists"}, (key, cond)
        return bool(value) == cond["$exists"]
    if isinstance(cond, dict):
        ((op, operand),) = cond.items()
        if op == "$lte":
            # MongoDB compares a date only with a date: a string, None or a
            # missing field never matches. It stores and returns dates as
            # naive UTC, and sends an aware one as UTC: compared that way.
            if not (isinstance(value, datetime.datetime) and isinstance(operand, datetime.datetime)):
                return False
            if value.tzinfo is None and operand.tzinfo is not None:
                operand = operand.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            return value <= operand
        if op == "$ne":
            return value != operand
        if op in ("$in", "$nin"):
            # On a list field, $in matches when any element is in the operand.
            hit = any(v in operand for v in value) if isinstance(value, list) else value in operand
            return hit if op == "$in" else not hit
        if op == "$exists":
            present = isinstance(row, dict) and (name in row or (name == "_id" and "id" in row))
            return present == operand
        raise AssertionError(f"the fake does not evaluate {op}")
    return value == cond


def _raw_all(row, criterion):
    return all(_raw_matches(row, key, cond) for key, cond in criterion.items())


def _matches(row, criteria):
    for criterion in criteria:
        if isinstance(criterion, _Cmp):
            value = _value(row, criterion.field)
            if criterion.op == "==":
                ok = value == criterion.value
            elif criterion.op == "!=":
                ok = value != criterion.value
            else:
                ok = value is not None and {
                    "<=": value.__le__, ">=": value.__ge__, "<": value.__lt__, ">": value.__gt__,
                }[criterion.op](criterion.value)
                if ok is NotImplemented:  # e.g. a naive datetime against an aware one
                    raise TypeError(f"can't compare {value!r} {criterion.op} {criterion.value!r}")
        elif isinstance(criterion, dict):
            ok = _raw_all(row, criterion)
        else:
            raise AssertionError(f"not a query the fake understands: {criterion!r}")
        if not ok:
            return False
    return True


class _FakeModel:
    """A Document class stand-in with the real model's fields and some rows."""

    def __init__(self, model, rows=()):
        self._model = model
        self.rows = list(rows)
        self.referenced: set[str] = set()
        self.deletes: list[tuple] = []  # the filter of every delete issued
        self.fail_delete = None  # callable(filter) -> exception to raise, or None
        self.on_find_one = None  # callable(filter), run before find_one matches

    def _known(self, name):
        if name not in self._model.model_fields:
            raise AttributeError(f"type object '{self._model.__name__}' has no attribute '{name}'")
        self.referenced.add(name)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        self._known(name)
        return _Field(name)

    def _check_filter(self, criteria):
        """Raw-dict filters name fields as keys ("file_attachments.0")."""
        for criterion in criteria:
            if isinstance(criterion, dict):
                for key, cond in criterion.items():
                    if key == "$or":
                        self._check_filter(cond)
                    elif key != "_id" and not key.startswith("$"):
                        self._known(key.split(".")[0])

    def ids(self):
        return {_LABELS.get(row["id"], row["id"]) for row in self.rows}

    def find(self, *criteria):
        self._check_filter(criteria)
        model = self

        class _Query:
            async def to_list(self):
                return [row for row in model.rows if _matches(row, criteria)]

            async def delete(self):
                model.deletes.append(criteria)
                error = model.fail_delete(criteria) if model.fail_delete else None
                if error is not None:
                    raise error
                kept = [row for row in model.rows if not _matches(row, criteria)]
                result = MagicMock(deleted_count=len(model.rows) - len(kept))
                model.rows = kept
                return result

        return _Query()

    async def find_one(self, *criteria):
        """The first matching row as a document; its ``delete`` removes the row."""
        self._check_filter(criteria)
        if self.on_find_one:
            self.on_find_one(criteria)
        for row in self.rows:
            if _matches(row, criteria):
                if not isinstance(row, dict):
                    return row
                values = {k: v for k, v in row.items() if k != "id"}
                doc = _StrictDoc(self._model, **values)
                model = self

                async def delete(row=row):
                    model.rows.remove(row)

                object.__setattr__(doc, "delete", AsyncMock(side_effect=delete))
                object.__setattr__(doc, "id", row["id"])
                return doc
        return None

    def get_motor_collection(self):
        model = self

        class _Cursor:
            def __init__(self, rows):
                self._rows = rows

            def __aiter__(self):
                return self._walk()

            async def _walk(self):
                for row in self._rows:
                    yield row

        def _raw(row, projection):
            """The document as MongoDB returns it: ``_id`` and the projected fields."""
            if not isinstance(row, dict):
                return {"_id": id(row), "uuid": row.uuid}
            doc = {"_id": row["id"], **row}
            if projection:
                doc = {key: value for key, value in doc.items() if key == "_id" or projection.get(key)}
            return doc

        class _Collection:
            def find(self, query, projection=None):
                model._check_filter([query, projection or {}])
                return _Cursor([_raw(row, projection) for row in model.rows if _matches(row, [query])])

        return _Collection()


class _StrictDoc:
    """A document stand-in: reading or setting a field the model lacks fails."""

    def __init__(self, model, **values):
        object.__setattr__(self, "_model", model)
        object.__setattr__(self, "save", AsyncMock())
        object.__setattr__(self, "delete", AsyncMock())
        for name, value in values.items():
            setattr(self, name, value)

    def __getattr__(self, name):
        if name.startswith("_") or name not in self._model.model_fields:
            raise AttributeError(f"'{self._model.__name__}' object has no attribute '{name}'")
        return None

    def __setattr__(self, name, value):
        if name not in self._model.model_fields:
            raise AttributeError(f"'{self._model.__name__}' object has no field '{name}'")
        object.__setattr__(self, name, value)


def _retention_config(**extra):
    config = MagicMock()
    config.get_retention_config.return_value = {
        "enabled": True,
        "policies": {"unrestricted": {"retention_days": 30, "soft_delete_grace_days": 30}},
        "activity_retention_days": 180,
        "chat_retention_days": 365,
        "workflow_result_retention_days": 365,
        **extra,
    }
    return config


def _days_ago(days, *, local=False):
    """An aware UTC time *days* ago, or with ``local`` a naive local one, which
    is what ``ChatConversation.created_at`` holds."""
    now = datetime.datetime.now() if local else datetime.datetime.now(tz=datetime.timezone.utc)
    return now - datetime.timedelta(days=days)


def _purge_patches(stack, documents=None):
    """Patch what ``file_service.purge_document`` reaches outside MongoDB
    documents: storage, the audit log, ChromaDB and (v5) earlier readings.
    *documents* also stands in for the model it imported, which it asks
    whether another record uses the same stored file."""
    import importlib.util

    if documents is not None:
        stack.enter_context(patch("app.services.file_service.SmartDocument", new=documents))

    storage = MagicMock()
    storage.delete = AsyncMock()
    stack.enter_context(patch("app.services.storage.get_storage", return_value=storage))
    audit = stack.enter_context(patch("app.services.audit_service.log_event", new_callable=AsyncMock))
    chunks = stack.enter_context(
        patch("app.services.document_manager.purge_chunks_for_documents", new_callable=AsyncMock))
    if importlib.util.find_spec("app.services.extraction_snapshots"):
        stack.enter_context(patch("app.services.extraction_snapshots.discard", new_callable=AsyncMock))
    return storage, audit, chunks


class _Ancillary:
    """The collections ``_cleanup_ancillary`` purges, as fakes with rows of
    known ages (the number in each id is its age in days)."""

    def __init__(self, **config):
        from app.models.activity import ActivityEvent
        from app.models.chat import ChatConversation, ChatMessage, FileAttachment, UrlAttachment
        from app.models.knowledge_query import KnowledgeQuery
        from app.models.workflow import WorkflowResult

        self._config = config

        def entry(conversation, days):
            return {"id": f"entry-{conversation}", "type": "conversation", "conversation_id": conversation,
                    "started_at": _days_ago(days)}

        def run(kind, days):
            return {"id": f"{kind}-{days}", "type": kind, "conversation_id": None, "started_at": _days_ago(days)}

        self.activity = _FakeModel(ActivityEvent, [
            entry("c181", 181), entry("c364", 364), entry("c366", 366),
            # A chat entry whose conversation is gone. Nothing finds it: see
            # test_a_chat_entry_with_no_conversation_is_left_alone.
            {"id": "entry-orphan", "type": "conversation", "conversation_id": None, "started_at": _days_ago(400)},
            run("workflow_run", 181), run("workflow_run", 179), run("search_set_run", 181),
            # A run that carries a purged chat's conversation_id but is not
            # that chat's list entry: it stays on the activity period.
            {"id": "run-in-c366", "type": "workflow_run", "conversation_id": "c366", "started_at": _days_ago(90)},
        ])
        self.chats = _FakeModel(ChatConversation, [
            {"id": "c181", "uuid": "c181", "created_at": _days_ago(181, local=True), "updated_at": _days_ago(181, local=True),
             "messages": _oids("m181-1", "m181-2"), "file_attachments": _oids("a3"), "url_attachments": _oids("u181")},
            {"id": "c364", "uuid": "c364", "created_at": _days_ago(364, local=True), "updated_at": _days_ago(364, local=True),
             "messages": _oids("m364-1"), "file_attachments": [], "url_attachments": []},
            {"id": "c366", "uuid": "c366", "created_at": _days_ago(366, local=True), "updated_at": _days_ago(366, local=True),
             "messages": _oids("m366-1", "m366-2", "m366-3"), "file_attachments": _oids("a1", "a2"),
             "url_attachments": _oids("u366")},
        ])
        self.workflow_results = _FakeModel(WorkflowResult, [
            {"id": "wf-366", "start_time": _days_ago(366)}, {"id": "wf-364", "start_time": _days_ago(364)},
        ])
        self.knowledge_queries = _FakeModel(KnowledgeQuery, [
            {"id": "kq-366", "created_at": _days_ago(366)}, {"id": "kq-364", "created_at": _days_ago(364)},
        ])
        self.attachments = _FakeModel(FileAttachment, [{"id": i} for i in _oids("a1", "a2", "a3")])
        self.messages = _FakeModel(ChatMessage, [
            {"id": i} for i in _oids("m181-1", "m181-2", "m364-1", "m366-1", "m366-2", "m366-3")])
        self.links = _FakeModel(UrlAttachment, [{"id": i} for i in _oids("u181", "u366")])
        self._patches = [
            patch("app.database.init_db", new_callable=AsyncMock),
            patch("app.config.Settings"),
            patch("app.models.system_config.SystemConfig"),
            patch("app.models.activity.ActivityEvent", new=self.activity),
            patch("app.models.chat.ChatConversation", new=self.chats),
            patch("app.models.workflow.WorkflowResult", new=self.workflow_results),
            patch("app.models.knowledge_query.KnowledgeQuery", new=self.knowledge_queries),
            patch("app.models.chat.FileAttachment", new=self.attachments),
            patch("app.models.chat.ChatMessage", new=self.messages),
            patch("app.models.chat.UrlAttachment", new=self.links),
        ]

    def __enter__(self):
        started = [p.start() for p in self._patches]
        started[2].get_config = AsyncMock(return_value=_retention_config(**self._config))
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()

    def left(self):
        """The ids still in each collection."""
        return {
            "activity": self.activity.ids(),
            "chats": self.chats.ids(),
            "workflow_results": self.workflow_results.ids(),
            "knowledge_queries": self.knowledge_queries.ids(),
            "attachments": self.attachments.ids(),
            "messages": self.messages.ids(),
            "links": self.links.ids(),
        }


# What is left after a run with the default periods (activity 180 days, chats
# and workflow results 365).
_LEFT_AT_DEFAULTS = {
    "activity": {"entry-c181", "entry-c364", "entry-orphan", "workflow_run-179", "run-in-c366"},
    "chats": {"c181", "c364"},
    "workflow_results": {"wf-364"},
    "knowledge_queries": {"kq-364"},
    "attachments": {"a3"},
    "messages": {"m181-1", "m181-2", "m364-1"},
    "links": {"u181"},
}
_EVERYTHING = {
    "activity": {"entry-c181", "entry-c364", "entry-c366", "entry-orphan",
                 "workflow_run-181", "workflow_run-179", "search_set_run-181", "run-in-c366"},
    "chats": {"c181", "c364", "c366"},
    "workflow_results": {"wf-366", "wf-364"},
    "knowledge_queries": {"kq-366", "kq-364"},
    "attachments": {"a1", "a2", "a3"},
    "messages": {"m181-1", "m181-2", "m364-1", "m366-1", "m366-2", "m366-3"},
    "links": {"u181", "u366"},
}


async def _run_cleanup():
    from app.tasks.retention_tasks import _cleanup_ancillary
    await _cleanup_ancillary()


class TestRetentionQueryFields:
    async def test_old_activity_is_purged_by_started_at(self):
        """ActivityEvent has no ``created_at``. Filtering on it raised
        AttributeError at the first step, so nothing was ever purged (#1317)."""
        from app.models.activity import ActivityEvent

        assert "created_at" not in ActivityEvent.model_fields
        assert "started_at" in ActivityEvent.model_fields

        with _Ancillary() as world:
            await _run_cleanup()

        assert "started_at" in world.activity.referenced
        assert world.left() == _LEFT_AT_DEFAULTS

    async def test_every_field_the_retention_queries_name_exists_on_its_model(self):
        """Guard for the whole task: run every retention step against stand-ins
        that have only the real models' fields. A query, a raw filter key or a
        document attribute naming a field its model lacks fails here."""
        from app.models.document import SmartDocument

        doc = _StrictDoc(
            SmartDocument,
            classification="unrestricted",
            created_at=_days_ago(400),
            soft_deleted=True,
            soft_deleted_at=_days_ago(60),
            path="/tmp/retention-guard.pdf",
            uuid="doc-uuid-1",
            user_id="uploader-1",
        )
        documents = _FakeModel(SmartDocument, [doc])

        with _Ancillary() as world, contextlib.ExitStack() as stack, \
             patch("app.models.document.SmartDocument", new=documents):
            _purge_patches(stack, documents)
            from app.tasks import retention_tasks

            await retention_tasks._schedule_deletions()
            await retention_tasks._execute_soft_deletes()
            await retention_tasks._execute_hard_deletes()
            await retention_tasks._cleanup_ancillary()

        doc.delete.assert_awaited_once()  # the hard delete reached the document
        assert {"classification", "created_at", "soft_deleted", "retention_hold",
                "scheduled_deletion_at", "soft_deleted_at"} <= documents.referenced
        assert world.activity.referenced == {"started_at", "type", "conversation_id"}
        assert world.chats.referenced == {"created_at", "updated_at", "uuid", "messages", "file_attachments",
                                          "url_attachments"}
        assert world.workflow_results.referenced == {"start_time"}
        assert world.knowledge_queries.referenced == {"created_at"}
        assert world.left() == _LEFT_AT_DEFAULTS


class TestCleanupAncillaryRules:
    """Which rows go, and when. Each row's id carries its age in days."""

    async def test_default_periods(self):
        """Older than the period goes, younger stays: non-chat activity at 180
        days, conversations and workflow results at 365."""
        with _Ancillary() as world:
            await _run_cleanup()

        assert world.left() == _LEFT_AT_DEFAULTS

    async def test_a_chat_keeps_its_list_entry_for_as_long_as_the_chat_is_kept(self):
        """The chat list is built from a chat's activity entry, whose
        ``started_at`` is set once when the chat starts. Purged on the activity
        period, a chat started 181 days ago and used yesterday would drop out
        of the list while its conversation was kept for another six months."""
        with _Ancillary() as world:
            await _run_cleanup()

        assert {"c181", "c364"} <= world.chats.ids()
        assert {"entry-c181", "entry-c364"} <= world.activity.ids()

    async def test_a_conversation_and_its_list_entry_go_together(self):
        with _Ancillary() as world:
            await _run_cleanup()

        assert "c366" not in world.chats.ids()
        assert "entry-c366" not in world.activity.ids()

    async def test_an_activity_period_longer_than_the_chat_period_leaves_no_entry_for_a_deleted_chat(self):
        with _Ancillary(activity_retention_days=730) as world:
            await _run_cleanup()

        assert world.chats.ids() == {"c181", "c364"}
        assert world.activity.ids() == _EVERYTHING["activity"] - {"entry-c366"}

    async def test_non_chat_activity_still_goes_at_the_activity_period(self):
        with _Ancillary() as world:
            await _run_cleanup()

        assert not {"workflow_run-181", "search_set_run-181"} & world.activity.ids()
        assert "workflow_run-179" in world.activity.ids()

    async def test_a_chat_entry_with_no_conversation_is_left_alone(self):
        """Known gap, kept on the side of deleting less: an entry is reached
        only through its conversation, so one whose conversation is already
        gone is never purged."""
        with _Ancillary() as world:
            await _run_cleanup()

        assert "entry-orphan" in world.activity.ids()

    async def test_only_a_chats_own_entry_goes_with_it(self):
        """Other activity that names the conversation (not of type
        "conversation") is not the chat's list entry and is not removed with it."""
        with _Ancillary() as world:
            await _run_cleanup()

        assert "c366" not in world.chats.ids()
        assert "run-in-c366" in world.activity.ids()

    async def test_a_conversation_without_a_uuid_takes_no_entries_with_it(self):
        """Matching entries on an empty uuid would select every chat entry that
        has no conversation_id."""
        with _Ancillary() as world:
            world.chats.rows += [
                {"id": "none-uuid", "uuid": None, "created_at": _days_ago(400, local=True), "file_attachments": []},
                {"id": "empty-uuid", "uuid": "", "created_at": _days_ago(400, local=True), "file_attachments": []},
            ]
            world.activity.rows.append(
                {"id": "entry-empty", "type": "conversation", "conversation_id": "", "started_at": _days_ago(400)})
            await _run_cleanup()

        assert not {"none-uuid", "empty-uuid"} & world.chats.ids()
        assert {"entry-orphan", "entry-empty"} <= world.activity.ids()

    async def test_the_configured_periods_are_used(self):
        with _Ancillary(activity_retention_days=100, chat_retention_days=200,
                        workflow_result_retention_days=400) as world:
            await _run_cleanup()

        left = world.left()
        assert left["activity"] == {"entry-c181", "entry-orphan", "run-in-c366"}
        assert left["chats"] == {"c181"}
        assert left["workflow_results"] == {"wf-366", "wf-364"}
        assert left["knowledge_queries"] == {"kq-366", "kq-364"}

    async def test_chat_entries_go_before_their_conversations(self):
        """An entry is found through its conversation, so it has to go first:
        if the entries can't be deleted the conversations are kept."""
        with _Ancillary() as world:
            world.activity.fail_delete = lambda criteria: (
                RuntimeError("boom") if isinstance(criteria[0], dict) else None)
            with pytest.raises(RuntimeError, match="Retention cleanup failed for: chat conversations$"):
                await _run_cleanup()

        assert world.chats.ids() == _EVERYTHING["chats"]
        assert "entry-c366" in world.activity.ids()
        assert world.workflow_results.ids() == {"wf-364"}

    @pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")
    async def test_a_server_behind_utc_does_not_delete_chats_hours_early(self, monkeypatch):
        """``ChatConversation.created_at`` is local time with no timezone.
        Against a UTC cutoff, a server eight hours behind UTC deleted a
        conversation eight hours before its period was up."""
        monkeypatch.setenv("TZ", "America/Los_Angeles")
        time.tzset()
        try:
            local_now = datetime.datetime.now()
            with _Ancillary() as world:
                world.chats.rows = [
                    {"id": "two-hours-short", "uuid": "short", "file_attachments": [],
                     "updated_at": local_now - datetime.timedelta(days=365) + datetime.timedelta(hours=2)},
                    {"id": "two-hours-over", "uuid": "over", "file_attachments": [],
                     "updated_at": local_now - datetime.timedelta(days=365, hours=2)},
                ]
                await _run_cleanup()
        finally:
            monkeypatch.undo()
            time.tzset()

        assert world.chats.ids() == {"two-hours-short"}


# The last one is a number of days too large to subtract from a date.
_NOT_A_PERIOD = [0, -1, None, "30", float("nan"), True, 10**12]


class TestRetentionPeriodThatIsNotAPositiveNumber:
    """0, a negative number, None or a string means "keep", never "delete
    everything", which is what a cutoff of now would select."""

    @pytest.mark.parametrize("days", _NOT_A_PERIOD)
    async def test_activity_is_kept(self, days):
        with _Ancillary(activity_retention_days=days) as world:
            await _run_cleanup()

        # Chat entries still go with their conversations; nothing else is deleted.
        assert all(isinstance(criteria[0], dict) for criteria in world.activity.deletes)
        assert world.left() == {**_LEFT_AT_DEFAULTS, "activity": _EVERYTHING["activity"] - {"entry-c366"}}

    @pytest.mark.parametrize("days", _NOT_A_PERIOD)
    async def test_chats_are_kept(self, days):
        with _Ancillary(chat_retention_days=days) as world:
            await _run_cleanup()

        assert world.chats.deletes == []
        assert world.left() == {
            **_LEFT_AT_DEFAULTS, "chats": _EVERYTHING["chats"],
            "activity": _LEFT_AT_DEFAULTS["activity"] | {"entry-c366"},
            "attachments": _EVERYTHING["attachments"],
            "messages": _EVERYTHING["messages"],
            "links": _EVERYTHING["links"],
        }

    @pytest.mark.parametrize("days", _NOT_A_PERIOD)
    async def test_workflow_results_are_kept(self, days):
        with _Ancillary(workflow_result_retention_days=days) as world:
            await _run_cleanup()

        assert world.workflow_results.deletes == []
        assert world.left() == {
            **_LEFT_AT_DEFAULTS, "workflow_results": _EVERYTHING["workflow_results"],
            "knowledge_queries": _EVERYTHING["knowledge_queries"],
        }

    async def test_a_skipped_step_is_logged(self, caplog):
        with caplog.at_level("INFO", logger="app.tasks.retention_tasks"), \
             _Ancillary(activity_retention_days=0) as world:
            await _run_cleanup()

        assert world.left()["chats"] == _LEFT_AT_DEFAULTS["chats"]
        assert caplog.text.count("Retention period for activity is 0, not a positive number of days") == 1

    @pytest.mark.parametrize("days", _NOT_A_PERIOD)
    async def test_documents_are_not_scheduled(self, days):
        from app.models.document import SmartDocument

        doc = _StrictDoc(SmartDocument, classification="unrestricted", created_at=_days_ago(4000))
        documents = _FakeModel(SmartDocument, [doc])
        config = _retention_config(policies={"unrestricted": {"retention_days": days}})

        with patch("app.database.init_db", new_callable=AsyncMock), patch("app.config.Settings"), \
             patch("app.models.system_config.SystemConfig") as MockConfig, \
             patch("app.models.document.SmartDocument", new=documents):
            MockConfig.get_config = AsyncMock(return_value=config)
            from app.tasks.retention_tasks import _schedule_deletions
            await _schedule_deletions()

        doc.save.assert_not_awaited()
        assert doc.scheduled_deletion_at is None


class TestDocumentRetentionQueries:
    """Which documents each document step picks. The existing tests return the
    same documents whatever the query says."""

    @staticmethod
    def _doc(**values):
        from app.models.document import SmartDocument

        return _StrictDoc(SmartDocument, classification="unrestricted", **values)

    @staticmethod
    def _patched(docs):
        from app.models.document import SmartDocument

        documents = _FakeModel(SmartDocument, docs)
        stack = contextlib.ExitStack()
        stack.enter_context(patch("app.database.init_db", new_callable=AsyncMock))
        stack.enter_context(patch("app.config.Settings"))
        config = stack.enter_context(patch("app.models.system_config.SystemConfig"))
        config.get_config = AsyncMock(return_value=_retention_config())
        stack.enter_context(patch("app.models.document.SmartDocument", new=documents))
        _purge_patches(stack, documents)
        return stack

    async def test_only_documents_past_their_period_and_not_held_are_scheduled(self):
        past = self._doc(created_at=_days_ago(31))
        recent = self._doc(created_at=_days_ago(29))
        held = self._doc(created_at=_days_ago(31), retention_hold=True)
        deleted = self._doc(created_at=_days_ago(31), soft_deleted=True)
        already = self._doc(created_at=_days_ago(31), scheduled_deletion_at=_days_ago(1))
        other_class = _StrictDoc(past._model, classification="ferpa", created_at=_days_ago(4000))

        with self._patched([past, recent, held, deleted, already, other_class]):
            from app.tasks.retention_tasks import _schedule_deletions
            await _schedule_deletions()

        past.save.assert_awaited_once()
        in_a_week = past.scheduled_deletion_at - datetime.datetime.now(tz=datetime.timezone.utc)
        assert datetime.timedelta(days=6, hours=23) < in_a_week <= datetime.timedelta(days=7)
        for doc in (recent, held, deleted, already, other_class):
            doc.save.assert_not_awaited()

    async def test_only_documents_due_and_not_held_are_soft_deleted(self):
        due = self._doc(scheduled_deletion_at=_days_ago(1))
        not_yet = self._doc(scheduled_deletion_at=_days_ago(-1))
        held = self._doc(scheduled_deletion_at=_days_ago(1), retention_hold=True)
        unscheduled = self._doc()

        with self._patched([due, not_yet, held, unscheduled]):
            from app.tasks.retention_tasks import _execute_soft_deletes
            await _execute_soft_deletes()

        assert due.soft_deleted is True
        for doc in (not_yet, held, unscheduled):
            doc.save.assert_not_awaited()
            assert not doc.soft_deleted

    async def test_a_document_on_hold_is_never_hard_deleted(self):
        past_grace = self._doc(soft_deleted=True, soft_deleted_at=_days_ago(31), uuid="u1", user_id="p1")
        in_grace = self._doc(soft_deleted=True, soft_deleted_at=_days_ago(29), uuid="u2", user_id="p1")
        held = self._doc(soft_deleted=True, soft_deleted_at=_days_ago(400), retention_hold=True,
                         uuid="u3", user_id="p1")
        live = self._doc(soft_deleted_at=_days_ago(400), uuid="u4", user_id="p1")

        with self._patched([past_grace, in_grace, held, live]):
            from app.tasks.retention_tasks import _execute_hard_deletes
            await _execute_hard_deletes()

        past_grace.delete.assert_awaited_once()
        for doc in (in_grace, held, live):
            doc.delete.assert_not_awaited()


class TestCleanupAncillaryStepIsolation:
    @staticmethod
    def _failing(error):
        return lambda criteria: error

    async def test_a_failing_step_does_not_stop_the_later_ones(self, caplog):
        """One step failing used to leave every later collection unpurged. The
        later steps now run; the failure is logged and the task still fails."""
        with _Ancillary() as world:
            world.activity.fail_delete = lambda criteria: (
                None if isinstance(criteria[0], dict) else RuntimeError("activity boom"))

            with caplog.at_level("ERROR", logger="app.tasks.retention_tasks"), \
                 pytest.raises(RuntimeError, match="Retention cleanup failed for: activity events$") as raised:
                await _run_cleanup()

        assert str(raised.value.__cause__) == "activity boom"
        assert world.left() == {**_LEFT_AT_DEFAULTS, "activity": _EVERYTHING["activity"] - {"entry-c366"}}
        assert "Retention cleanup of old activity events failed" in caplog.text
        assert "activity boom" in caplog.text  # the traceback is logged

    async def test_every_failed_step_is_named(self):
        with _Ancillary() as world:
            world.activity.fail_delete = lambda criteria: (
                None if isinstance(criteria[0], dict) else RuntimeError("first"))
            world.workflow_results.fail_delete = self._failing(ValueError("second"))

            with pytest.raises(RuntimeError, match="activity events, workflow results$") as raised:
                await _run_cleanup()

        assert str(raised.value.__cause__) == "first"
        assert world.chats.ids() == _LEFT_AT_DEFAULTS["chats"]

    async def test_running_out_of_time_stops_the_task(self):
        """Celery's soft time limit is not a failed step: the task stops there
        and does not start the next step."""
        from celery.exceptions import SoftTimeLimitExceeded

        with _Ancillary() as world:
            world.activity.fail_delete = self._failing(SoftTimeLimitExceeded())

            with pytest.raises(SoftTimeLimitExceeded):
                await _run_cleanup()

        assert world.chats.deletes == [] and world.workflow_results.deletes == []
        assert world.left() == _EVERYTHING

    async def test_chats_are_kept_when_their_attachments_could_not_be_deleted(self):
        """Attachments and their conversations are one step: if the attachments
        can't be deleted the conversations stay, so none is left unreachable.
        The steps after it still run."""
        with _Ancillary() as world:
            world.attachments.fail_delete = self._failing(RuntimeError("boom"))

            with pytest.raises(RuntimeError, match="Retention cleanup failed for: chat conversations$"):
                await _run_cleanup()

        assert world.chats.ids() == _EVERYTHING["chats"]
        assert "entry-c366" in world.activity.ids()
        assert world.workflow_results.ids() == {"wf-364"}


class TestChatPurge:
    """A purged chat takes what it owns: its messages, file attachments, link
    attachments and chat-list entry, as deleting the chat in the app does."""

    async def test_a_purged_chats_messages_and_attachments_go_with_it(self):
        with _Ancillary() as world:
            await _run_cleanup()

        left = world.left()
        assert "c366" not in left["chats"]
        assert not {"m366-1", "m366-2", "m366-3"} & left["messages"]
        assert not {"a1", "a2"} & left["attachments"] and "u366" not in left["links"]

    async def test_a_kept_chats_messages_and_attachments_are_untouched(self):
        with _Ancillary() as world:
            await _run_cleanup()

        left = world.left()
        assert {"c181", "c364"} <= left["chats"]
        assert {"m181-1", "m181-2", "m364-1"} == left["messages"]
        assert left["attachments"] == {"a3"} and left["links"] == {"u181"}

    def test_every_list_of_ids_on_a_conversation_is_accounted_for(self):
        """A conversation lists what it owns by id. A new list added to the
        model must be either purged with it or named here as not owned."""
        from typing import get_args, get_origin

        from beanie import PydanticObjectId

        from app.models.chat import ChatConversation

        id_lists = {
            name for name, field in ChatConversation.model_fields.items()
            if get_origin(field.annotation) is list and PydanticObjectId in get_args(field.annotation)
        }
        assert id_lists == {"messages", "file_attachments", "url_attachments"}

    async def test_the_same_rows_as_deleting_the_chat_in_the_app(self):
        """``DELETE /api/chat/history/{uuid}`` deletes the messages, file
        attachments and link attachments the conversation lists, then the
        conversation. Retention deletes the same rows (and the list entry)."""
        from app.routers import chat as chat_router

        with _Ancillary() as world:
            conversation = MagicMock()
            row = next(r for r in world.chats.rows if r["id"] == "c366")
            conversation.messages, conversation.file_attachments = row["messages"], row["file_attachments"]
            conversation.url_attachments, conversation.uuid, conversation.title = row["url_attachments"], "c366", "t"
            conversation.team_id = None

            async def delete_conversation():
                world.chats.rows.remove(row)

            conversation.delete = delete_conversation
            finder = MagicMock()
            finder.find_one = AsyncMock(return_value=conversation)
            finder.uuid = finder.user_id = _Field()
            with patch.object(chat_router, "ChatConversation", finder), \
                 patch.object(chat_router, "ChatMessage", world.messages), \
                 patch.object(chat_router, "FileAttachment", world.attachments), \
                 patch.object(chat_router, "UrlAttachment", world.links), \
                 patch.object(chat_router.audit_service, "log_event", new=AsyncMock()):
                await chat_router.delete_chat_history("c366", user=MagicMock(user_id="u"))
            by_the_app = world.left()

        with _Ancillary() as world:
            await _run_cleanup()
            by_retention = world.left()

        for collection in ("chats", "messages", "attachments", "links"):
            assert by_the_app[collection] == by_retention[collection], collection

    async def test_a_conversation_with_no_lists_is_still_purged(self):
        with _Ancillary() as world:
            world.chats.rows.append({"id": "bare", "uuid": "bare", "created_at": _days_ago(400, local=True)})
            await _run_cleanup()

        assert "bare" not in world.chats.ids()

    @staticmethod
    def _many(world, count):
        """*count* conversations past the period, each owning one of each."""
        for i in range(count):
            world.chats.rows.append({
                "id": f"old-{i}", "uuid": f"old-{i}", "updated_at": _days_ago(400, local=True),
                "messages": [_oid(f"old-m{i}")], "file_attachments": [_oid(f"old-a{i}")],
                "url_attachments": [_oid(f"old-u{i}")],
            })
            world.messages.rows.append({"id": _oid(f"old-m{i}")})
            world.attachments.rows.append({"id": _oid(f"old-a{i}")})
            world.links.rows.append({"id": _oid(f"old-u{i}")})
            world.activity.rows.append({"id": f"entry-old-{i}", "type": "conversation",
                                        "conversation_id": f"old-{i}", "started_at": _days_ago(400)})

    async def test_conversations_are_purged_in_batches_of_500(self):
        with _Ancillary() as world:
            self._many(world, 501)
            await _run_cleanup()

        assert world.left() == _LEFT_AT_DEFAULTS
        # c366 plus 501 more: two batches, 500 and 2, each deleted by id. The first
        # batch lists 502 messages: two deletes, as no $in carries more than 500.
        assert [len(criteria[0]["_id"]["$in"]) for criteria in world.chats.deletes] == [500, 2]
        assert [len(criteria[0]["_id"]["$in"]) for criteria in world.messages.deletes] == [500, 2, 2]
        assert set(world.chats.deletes[0][0]) == {"_id"}

    async def test_a_batch_that_fails_keeps_its_conversations_and_the_later_ones(self):
        """The second batch's messages can't be deleted: the first batch is
        gone with everything it owned, the second keeps its conversations
        and entries. No conversation is deleted with its messages kept."""
        with _Ancillary() as world:
            self._many(world, 501)
            world.messages.fail_delete = lambda criteria: (
                RuntimeError("boom") if _oid("old-m500") in criteria[0]["_id"]["$in"] else None)
            with pytest.raises(RuntimeError, match="Retention cleanup failed for: chat conversations$"):
                await _run_cleanup()

        chats = world.chats.ids()
        assert {"old-499", "old-500"} <= chats and not {"c366", "old-0", "old-498"} & chats
        listed = {_LABELS[m] for row in world.chats.rows for m in row.get("messages") or []}
        assert world.messages.ids() - listed == set()  # no message outlived its conversation
        assert {"entry-old-499", "entry-old-500"} <= world.activity.ids()

    async def test_a_run_stopped_before_the_conversations_were_deleted_is_finished_next_run(self):
        """Children deleted, then the conversation delete fails: the
        conversations stay, past the cutoff, and the next run deletes them."""
        with _Ancillary() as world:
            world.chats.fail_delete = lambda criteria: RuntimeError("boom")
            with pytest.raises(RuntimeError, match="chat conversations$"):
                await _run_cleanup()

            assert "c366" in world.chats.ids()
            assert not {"m366-1", "m366-2", "m366-3"} & world.messages.ids()
            assert "entry-c366" not in world.activity.ids()

            world.chats.fail_delete = None
            await _run_cleanup()

        assert world.left() == _LEFT_AT_DEFAULTS

    async def test_messages_go_before_their_conversations(self):
        with _Ancillary() as world:
            world.messages.fail_delete = lambda criteria: RuntimeError("boom")
            with pytest.raises(RuntimeError, match="chat conversations$"):
                await _run_cleanup()

        assert world.chats.ids() == _EVERYTHING["chats"]
        assert world.messages.ids() == _EVERYTHING["messages"]
        assert "entry-c366" in world.activity.ids()

    async def test_link_attachments_go_before_their_conversations(self):
        with _Ancillary() as world:
            world.links.fail_delete = lambda criteria: RuntimeError("boom")
            with pytest.raises(RuntimeError, match="chat conversations$"):
                await _run_cleanup()

        assert world.chats.ids() == _EVERYTHING["chats"]
        assert world.links.ids() == _EVERYTHING["links"]

    async def test_rows_no_conversation_lists_are_left_alone(self):
        """No sweep for rows whose conversation is gone: a message or an
        attachment does not name its conversation, so an unlisted row can't be
        told from one being written."""
        with _Ancillary() as world:
            world.messages.rows.append({"id": "unlisted"})
            world.attachments.rows.append({"id": "unlisted-a"})
            world.links.rows.append({"id": "unlisted-u"})
            await _run_cleanup()

        assert "unlisted" in world.messages.ids()
        assert "unlisted-a" in world.attachments.ids() and "unlisted-u" in world.links.ids()


class TestChatPurgeByLastUse:
    """A chat is purged a period after it was last used, not after it was
    started: ``updated_at``, or ``created_at`` on a row without one."""

    async def test_a_chat_started_long_ago_and_used_yesterday_is_kept(self):
        with _Ancillary() as world:
            world.chats.rows.append({"id": "active", "uuid": "active", "created_at": _days_ago(400, local=True),
                                     "updated_at": _days_ago(1, local=True), "messages": _oids("m-active")})
            world.messages.rows.append({"id": _oid("m-active")})
            world.activity.rows.append({"id": "entry-active", "type": "conversation", "conversation_id": "active",
                                        "started_at": _days_ago(400)})
            await _run_cleanup()

        assert "active" in world.chats.ids() and "m-active" in world.messages.ids()
        assert "entry-active" in world.activity.ids()

    async def test_no_updated_at_falls_back_to_created_at(self):
        with _Ancillary() as world:
            world.chats.rows += [
                {"id": "old-no-use", "uuid": "old-no-use", "created_at": _days_ago(400, local=True),
                 "messages": _oids("m-old-no-use")},
                {"id": "new-no-use", "uuid": "new-no-use", "created_at": _days_ago(5, local=True)},
            ]
            world.messages.rows.append({"id": _oid("m-old-no-use")})
            await _run_cleanup()

        assert "old-no-use" not in world.chats.ids() and "m-old-no-use" not in world.messages.ids()
        assert "new-no-use" in world.chats.ids()

    async def test_a_chat_with_no_date_or_a_date_that_is_not_one_is_kept(self):
        with _Ancillary() as world:
            world.chats.rows += [
                {"id": "no-dates", "uuid": "no-dates", "messages": _oids("m-no-dates")},
                {"id": "null-use", "uuid": "null-use", "updated_at": None, "created_at": _days_ago(400, local=True)},
                {"id": "string-use", "uuid": "string-use", "updated_at": "2020-01-01T00:00:00"},
                {"id": "string-created", "uuid": "string-created", "created_at": "2020-01-01T00:00:00"},
            ]
            world.messages.rows.append({"id": _oid("m-no-dates")})
            await _run_cleanup()

        assert {"no-dates", "null-use", "string-use", "string-created"} <= world.chats.ids()
        assert "m-no-dates" in world.messages.ids()

    async def test_old_updated_at_wins_over_a_recent_created_at(self):
        """``updated_at`` is the last use whenever it is there."""
        with _Ancillary() as world:
            world.chats.rows.append({"id": "odd", "uuid": "odd", "created_at": _days_ago(5, local=True),
                                     "updated_at": _days_ago(400, local=True)})
            await _run_cleanup()

        assert "odd" not in world.chats.ids()


class TestSharedIds:
    """No write path shares an id between conversations; if one ever does,
    the kept conversation keeps it."""

    async def test_a_kept_conversation_keeps_a_message_it_shares_with_a_purged_one(self):
        with _Ancillary() as world:
            row = next(r for r in world.chats.rows if r["id"] == "c364")
            row["messages"] = [*row["messages"], _oid("m366-1")]
            row["file_attachments"] = [_oid("a1")]
            row["url_attachments"] = [_oid("u366")]
            await _run_cleanup()

        assert "c366" not in world.chats.ids()
        assert {"m366-1", "a1", "u366"} <= world.messages.ids() | world.attachments.ids() | world.links.ids()
        assert not {"m366-2", "m366-3"} & world.messages.ids() and "a2" not in world.attachments.ids()

    async def test_ids_shared_inside_one_batch_are_deleted(self):
        """Both conversations are purged: the shared id goes."""
        with _Ancillary() as world:
            world.chats.rows.append({"id": "c400", "uuid": "c400", "updated_at": _days_ago(400, local=True),
                                     "messages": _oids("m366-1")})
            await _run_cleanup()

        assert "m366-1" not in world.messages.ids()


class TestListedIdsThatAreNotObjectIds:
    async def test_hex_strings_are_deleted_as_object_ids(self):
        """The app reads a listed hex string as an ObjectId and its delete
        removes the row; so does retention. As given, it matches no _id."""
        with _Ancillary() as world:
            row = next(r for r in world.chats.rows if r["id"] == "c366")
            row["messages"] = [str(m) for m in row["messages"]]
            await _run_cleanup()

        assert "c366" not in world.chats.ids()
        assert not {"m366-1", "m366-2", "m366-3"} & world.messages.ids()

    async def test_a_conversation_listing_an_id_that_is_not_one_is_kept(self):
        with _Ancillary() as world:
            row = next(r for r in world.chats.rows if r["id"] == "c366")
            row["url_attachments"] = [*row["url_attachments"], "not-an-id"]
            await _run_cleanup()

        assert "c366" in world.chats.ids() and "entry-c366" in world.activity.ids()
        assert {"m366-1", "m366-2", "m366-3"} <= world.messages.ids()


def _utc_naive(days):
    """*days* ago as MongoDB returns a stored date: UTC, with no timezone."""
    return (datetime.datetime.now(tz=datetime.timezone.utc) - datetime.timedelta(days=days)).replace(tzinfo=None)


class TestHardDeleteOfTrashedDocuments:
    """Soft-deleted documents past their classification's grace period are
    hard-deleted. Rows hold what MongoDB returns: ``soft_deleted_at`` naive
    UTC. Comparing that with an aware ``now`` in Python raised TypeError, so
    nothing was ever hard-deleted (#1317)."""

    @staticmethod
    def _row(uuid, **values):
        return {"id": uuid, "uuid": uuid, "user_id": "owner-1", "title": uuid, "path": f"files/{uuid}.pdf",
                "classification": "unrestricted", "soft_deleted": True, **values}

    async def _run(self, rows, **config):
        from app.models.document import SmartDocument

        documents = _FakeModel(SmartDocument, rows)
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch("app.database.init_db", new_callable=AsyncMock))
            stack.enter_context(patch("app.config.Settings"))
            sysconf = stack.enter_context(patch("app.models.system_config.SystemConfig"))
            sysconf.get_config = AsyncMock(return_value=_retention_config(**config))
            stack.enter_context(patch("app.models.document.SmartDocument", new=documents))
            storage, audit, chunks = _purge_patches(stack, documents)
            self.storage, self.audit, self.chunks, self.documents = storage, audit, chunks, documents
            from app.tasks.retention_tasks import _execute_hard_deletes
            await _execute_hard_deletes()
        return documents.ids()

    async def test_past_grace_goes_within_grace_stays(self):
        left = await self._run([
            self._row("past", soft_deleted_at=_utc_naive(31)),
            self._row("within", soft_deleted_at=_utc_naive(29)),
        ])

        assert left == {"within"}
        # What deleting the file in the app removes: the stored file, the
        # record, its chunks; and it is audited, as retention.
        self.storage.delete.assert_awaited_once_with("files/past.pdf")
        self.chunks.assert_awaited_once_with([("past", ("owner-1",))])
        assert self.audit.call_args.kwargs["action"] == "document.retention_delete"
        assert self.audit.call_args.kwargs["actor_type"] == "system"

    async def test_restored_held_undated_and_unpoliced_documents_stay(self):
        left = await self._run([
            self._row("restored", soft_deleted=False, soft_deleted_at=_utc_naive(400)),
            self._row("held", soft_deleted_at=_utc_naive(400), retention_hold=True),
            self._row("no-date", soft_deleted_at=None),
            self._row("string-date", soft_deleted_at="2020-01-01T00:00:00"),
            self._row("re-deleted", soft_deleted_at=_utc_naive(1)),
            self._row("no-policy", classification="secret", soft_deleted_at=_utc_naive(400)),
        ])

        assert left == {"restored", "held", "no-date", "string-date", "re-deleted", "no-policy"}

    async def test_each_classification_uses_its_own_grace(self):
        policies = {"unrestricted": {"soft_delete_grace_days": 30}, "ferpa": {"soft_delete_grace_days": 60}}
        left = await self._run([
            self._row("ferpa-45", classification="ferpa", soft_deleted_at=_utc_naive(45)),
            self._row("ferpa-61", classification="ferpa", soft_deleted_at=_utc_naive(61)),
            self._row("none-31", classification=None, soft_deleted_at=_utc_naive(31)),
        ], policies=policies)

        assert left == {"ferpa-45"}

    @pytest.mark.parametrize("grace", _NOT_A_PERIOD)
    async def test_a_grace_that_is_not_a_positive_number_keeps_them(self, grace):
        left = await self._run([self._row("past", soft_deleted_at=_utc_naive(4000))],
                               policies={"unrestricted": {"soft_delete_grace_days": grace}})

        assert left == {"past"}

    async def test_a_hold_put_on_after_the_query_keeps_the_document(self):
        from app.models.document import SmartDocument

        rows = [self._row("past", soft_deleted_at=_utc_naive(31))]
        documents = _FakeModel(SmartDocument, rows)
        documents.on_find_one = lambda criteria: rows[0].update(retention_hold=True)
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch("app.database.init_db", new_callable=AsyncMock))
            stack.enter_context(patch("app.config.Settings"))
            sysconf = stack.enter_context(patch("app.models.system_config.SystemConfig"))
            sysconf.get_config = AsyncMock(return_value=_retention_config())
            stack.enter_context(patch("app.models.document.SmartDocument", new=documents))
            _purge_patches(stack, documents)
            from app.tasks.retention_tasks import _execute_hard_deletes
            await _execute_hard_deletes()

        assert documents.ids() == {"past"}

    async def test_one_document_failing_does_not_stop_the_others(self):
        from app.services import file_service

        real = file_service.purge_document

        async def purge(doc, *args, **kwargs):
            if doc.uuid == "bad":
                raise RuntimeError("storage down")
            await real(doc, *args, **kwargs)

        with patch.object(file_service, "purge_document", side_effect=purge), \
             pytest.raises(RuntimeError, match="could not hard-delete 1 documents") as raised:
            await self._run([
                self._row("bad", soft_deleted_at=_utc_naive(31)),
                self._row("good", soft_deleted_at=_utc_naive(31)),
            ])

        assert self.documents.ids() == {"bad"}
        assert str(raised.value.__cause__) == "storage down"

    async def test_running_out_of_time_stops_the_step(self):
        from celery.exceptions import SoftTimeLimitExceeded

        from app.services import file_service

        with patch.object(file_service, "purge_document", side_effect=SoftTimeLimitExceeded()), \
             pytest.raises(SoftTimeLimitExceeded):
            await self._run([self._row("past", soft_deleted_at=_utc_naive(31))])


class TestASharedStoredFile:
    """Two records can name one stored file (a workflow's output saved twice
    under one name, a project copy that fell back to the source's file).
    Deleting one record keeps the file while another record uses it."""

    async def test_a_held_twin_keeps_the_file_until_the_last_record_goes(self):
        rows = [
            TestHardDeleteOfTrashedDocuments._row("trashed", soft_deleted_at=_utc_naive(31), path="files/out.pdf"),
            TestHardDeleteOfTrashedDocuments._row("held", soft_deleted_at=_utc_naive(31), path="files/out.pdf",
                                                  retention_hold=True),
        ]
        run = TestHardDeleteOfTrashedDocuments()
        assert await run._run(rows) == {"held"}
        run.storage.delete.assert_not_awaited()
        run.chunks.assert_awaited_once_with([("trashed", ("owner-1",))])  # its chunks still go

        rows[1]["retention_hold"] = False
        assert await run._run(rows) == set()
        run.storage.delete.assert_awaited_once_with("files/out.pdf")

    async def test_a_record_naming_the_file_as_its_download_path_keeps_it(self):
        rows = [
            TestHardDeleteOfTrashedDocuments._row("trashed", soft_deleted_at=_utc_naive(31), path="files/a.pdf"),
            {"id": "live", "uuid": "live", "user_id": "owner-1", "title": "live", "path": "files/other.pdf",
             "downloadpath": "files/a.pdf", "soft_deleted": False},
        ]
        run = TestHardDeleteOfTrashedDocuments()
        assert await run._run(rows) == {"live"}
        run.storage.delete.assert_not_awaited()

    async def test_the_route_keeps_a_shared_file_too(self):
        """``DELETE /api/files/{uuid}`` goes through the same purge."""
        from app.models.document import SmartDocument
        from app.services import file_service

        documents = _FakeModel(SmartDocument, [
            {"id": "twin", "uuid": "twin", "user_id": "u", "title": "t", "path": "files/out.pdf"},
        ])
        doc = MagicMock(uuid="mine", user_id="u", path="files/out.pdf", downloadpath="files/out.pdf",
                        previous_version_uuid=None, superseded_by=None)
        doc.delete = AsyncMock()
        with contextlib.ExitStack() as stack:
            storage, _audit, _chunks = _purge_patches(stack, documents)
            stack.enter_context(patch.object(file_service.access_control, "get_authorized_document",
                                             AsyncMock(return_value=doc)))
            assert await file_service.delete_document("mine", MagicMock(), user=MagicMock(user_id="u"))

        doc.delete.assert_awaited_once()
        storage.delete.assert_not_awaited()
