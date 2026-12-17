"""Tests for async helper functions in app.tasks.retention_tasks.

Verifies scheduling, soft-delete, hard-delete, and ancillary cleanup logic.
"""

import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class _Field:
    """Dummy descriptor that supports comparison operators for Beanie-style queries."""

    def __le__(self, other): return True
    def __ge__(self, other): return True
    def __lt__(self, other): return True
    def __gt__(self, other): return True
    def __eq__(self, other): return True
    def __ne__(self, other): return True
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
    async def test_deletes_files_chromadb_and_db(self):
        """Hard delete removes physical file, ChromaDB entries, and DB record."""
        now = datetime.datetime.now(tz=datetime.timezone.utc)

        doc = MagicMock()
        doc.soft_deleted = True
        doc.soft_deleted_at = now - datetime.timedelta(days=60)
        doc.classification = "unrestricted"
        doc.path = "/tmp/test-file.pdf"
        doc.uuid = "doc-uuid-1"
        doc.user_id = "uploader-1"
        doc.retention_hold = False
        doc.delete = AsyncMock()

        mock_config = MagicMock()
        mock_config.get_retention_config.return_value = {
            "enabled": True,
            "policies": {
                "unrestricted": {"retention_days": 30, "soft_delete_grace_days": 30},
            },
        }

        mock_find_query = MagicMock()
        mock_find_query.to_list = AsyncMock(return_value=[doc])

        with patch("app.database.init_db", new_callable=AsyncMock), \
             patch("app.config.Settings") as MockSettings, \
             patch("app.models.system_config.SystemConfig") as MockConfig, \
             patch("app.models.document.SmartDocument") as MockDoc, \
             patch("os.path.exists", return_value=True), \
             patch("os.remove") as mock_remove, \
             patch("app.services.document_manager.purge_chunks_for_documents",
                   new_callable=AsyncMock) as purge:
            MockSettings.return_value.chromadb_persist_dir = "/tmp/chroma"
            MockConfig.get_config = AsyncMock(return_value=mock_config)
            MockDoc.find = MagicMock(return_value=mock_find_query)
            MockDoc.soft_deleted = _Field()
            MockDoc.retention_hold = _Field()

            from app.tasks.retention_tasks import _execute_hard_deletes
            await _execute_hard_deletes()

        mock_remove.assert_called_once_with("/tmp/test-file.pdf")
        doc.delete.assert_awaited_once()
        # Chunks are removed from the uploader's collection, by document_id
        # (the old "documents" collection / document_uuid key matched nothing).
        purge.assert_awaited_once_with([("doc-uuid-1", ("uploader-1",))])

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
        mock_chat_query.delete.assert_awaited_once()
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
# Field names and step isolation (#1317)
# ---------------------------------------------------------------------------
#
# The tests above replace each model with a MagicMock, which has every
# attribute, so a query on a field the model lacks passes them. That is how
# ``ActivityEvent.created_at`` (the field is ``started_at``) shipped: against
# a real database it raised AttributeError and stopped the whole cleanup.
# The stand-ins below have only the fields the real model declares, which is
# what Beanie gives an initialised Document class.


class _StrictModel:
    """A Document class stand-in that knows only the real model's fields."""

    def __init__(self, model, docs=(), raw_rows=()):
        self._model = model
        self._raw_rows = list(raw_rows)
        self.referenced: set[str] = set()
        self.query = MagicMock()
        self.query.delete = AsyncMock(return_value=MagicMock(deleted_count=0))
        self.query.to_list = AsyncMock(return_value=list(docs))

    def _known(self, name):
        if name not in self._model.model_fields:
            raise AttributeError(f"type object '{self._model.__name__}' has no attribute '{name}'")
        self.referenced.add(name)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        self._known(name)
        return _Field()

    def _check_filter(self, criteria):
        """Raw-dict filters name fields as keys ("file_attachments.0")."""
        for criterion in criteria:
            if isinstance(criterion, dict):
                for key in criterion:
                    if key != "_id" and not key.startswith("$"):
                        self._known(key.split(".")[0])

    def find(self, *criteria):
        self._check_filter(criteria)
        return self.query

    def get_motor_collection(self):
        model = self

        class _Cursor:
            def __aiter__(self):
                return self._walk()

            async def _walk(self):
                for row in model._raw_rows:
                    yield row

        collection = MagicMock()

        def find(query, projection=None):
            model._check_filter([query, projection or {}])
            return _Cursor()

        collection.find = find
        return collection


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
        **extra,
    }
    return config


class _AncillaryModels:
    """Patch the models ``_cleanup_ancillary`` reads with strict stand-ins."""

    def __init__(self):
        from app.models.activity import ActivityEvent
        from app.models.chat import ChatConversation
        from app.models.workflow import WorkflowResult
        from app.models.knowledge_query import KnowledgeQuery

        self.activity = _StrictModel(ActivityEvent)
        self.chats = _StrictModel(ChatConversation, raw_rows=[{"file_attachments": ["attachment-1"]}])
        self.workflow_results = _StrictModel(WorkflowResult)
        self.knowledge_queries = _StrictModel(KnowledgeQuery)
        self._patches = [
            patch("app.database.init_db", new_callable=AsyncMock),
            patch("app.config.Settings"),
            patch("app.models.system_config.SystemConfig"),
            patch("app.models.activity.ActivityEvent", new=self.activity),
            patch("app.models.chat.ChatConversation", new=self.chats),
            patch("app.models.workflow.WorkflowResult", new=self.workflow_results),
            patch("app.models.knowledge_query.KnowledgeQuery", new=self.knowledge_queries),
        ]

    def __enter__(self):
        started = [p.start() for p in self._patches]
        started[2].get_config = AsyncMock(return_value=_retention_config())
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()

    @property
    def purged(self):
        return [self.activity, self.chats, self.workflow_results, self.knowledge_queries]


class TestRetentionQueryFields:
    @pytest.mark.asyncio
    async def test_old_activity_is_purged_by_started_at(self):
        """ActivityEvent has no ``created_at``. Filtering on it raised
        AttributeError at the first step, so nothing was ever purged (#1317)."""
        from app.models.activity import ActivityEvent

        assert "created_at" not in ActivityEvent.model_fields
        assert "started_at" in ActivityEvent.model_fields

        with _AncillaryModels() as models:
            from app.tasks.retention_tasks import _cleanup_ancillary
            await _cleanup_ancillary()

        assert models.activity.referenced == {"started_at"}
        for model in models.purged:
            model.query.delete.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_every_field_the_retention_queries_name_exists_on_its_model(self):
        """Guard for the whole task: run every retention step against stand-ins
        that have only the real models' fields. A query, a raw filter key or a
        document attribute naming a field its model lacks fails here."""
        from app.models.document import SmartDocument

        now = datetime.datetime.now(tz=datetime.timezone.utc)
        doc = _StrictDoc(
            SmartDocument,
            classification="unrestricted",
            soft_deleted=True,
            soft_deleted_at=now - datetime.timedelta(days=60),
            path="/tmp/retention-guard.pdf",
            uuid="doc-uuid-1",
            user_id="uploader-1",
        )
        documents = _StrictModel(SmartDocument, docs=[doc])

        with _AncillaryModels() as models, \
             patch("app.models.document.SmartDocument", new=documents), \
             patch("os.path.exists", return_value=False), \
             patch("app.services.document_manager.purge_chunks_for_documents", new_callable=AsyncMock):
            from app.tasks import retention_tasks

            await retention_tasks._schedule_deletions()
            # Hard deletes before soft deletes: a soft delete stamps the
            # document as deleted now, which restarts its grace period.
            await retention_tasks._execute_hard_deletes()
            await retention_tasks._execute_soft_deletes()
            await retention_tasks._cleanup_ancillary()

        # Each step really ran, so each query above was really built.
        assert doc.scheduled_deletion_at is not None
        assert doc.save.await_count == 2
        doc.delete.assert_awaited_once()
        assert {"classification", "created_at", "soft_deleted", "retention_hold",
                "scheduled_deletion_at"} <= documents.referenced
        assert models.activity.referenced == {"started_at"}
        assert models.chats.referenced == {"created_at"}
        assert models.workflow_results.referenced == {"start_time"}
        assert models.knowledge_queries.referenced == {"created_at"}
        for model in models.purged:
            model.query.delete.assert_awaited_once()


class TestCleanupAncillaryStepIsolation:
    @pytest.mark.asyncio
    async def test_a_failing_step_does_not_stop_the_later_ones(self, caplog):
        """One step failing used to leave every later collection unpurged. The
        later steps now run; the failure is logged and the task still fails."""
        with _AncillaryModels() as models:
            models.activity.query.delete = AsyncMock(side_effect=RuntimeError("activity boom"))

            from app.tasks.retention_tasks import _cleanup_ancillary
            with caplog.at_level("ERROR", logger="app.tasks.retention_tasks"), \
                 pytest.raises(RuntimeError, match="Retention cleanup failed for: activity events$") as raised:
                await _cleanup_ancillary()

        assert str(raised.value.__cause__) == "activity boom"
        for model in models.purged[1:]:
            model.query.delete.assert_awaited_once()
        assert "Retention cleanup of old activity events failed" in caplog.text
        assert "activity boom" in caplog.text  # the traceback is logged

    @pytest.mark.asyncio
    async def test_every_failed_step_is_named(self):
        with _AncillaryModels() as models:
            models.activity.query.delete = AsyncMock(side_effect=RuntimeError("first"))
            models.workflow_results.query.delete = AsyncMock(side_effect=ValueError("second"))

            from app.tasks.retention_tasks import _cleanup_ancillary
            with pytest.raises(RuntimeError, match="activity events, workflow results$") as raised:
                await _cleanup_ancillary()

        assert str(raised.value.__cause__) == "first"
        models.chats.query.delete.assert_awaited_once()
