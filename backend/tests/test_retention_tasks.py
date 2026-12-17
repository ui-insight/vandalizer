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
        """Old activity events, chats, and workflow results are deleted."""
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

        with patch("app.database.init_db", new_callable=AsyncMock), \
             patch("app.config.Settings"), \
             patch("app.models.system_config.SystemConfig") as MockConfig, \
             patch("app.models.activity.ActivityEvent") as MockActivity, \
             patch("app.models.chat.ChatConversation") as MockChat, \
             patch("app.models.workflow.WorkflowResult") as MockWF:
            MockConfig.get_config = AsyncMock(return_value=mock_config)
            MockActivity.find = MagicMock(return_value=mock_activity_query)
            MockActivity.created_at = _Field()
            MockChat.find = MagicMock(return_value=mock_chat_query)
            MockChat.created_at = _Field()
            MockWF.find = MagicMock(return_value=mock_wf_query)
            MockWF.start_time = _Field()

            from app.tasks.retention_tasks import _cleanup_ancillary
            await _cleanup_ancillary()

        mock_activity_query.delete.assert_awaited_once()
        mock_chat_query.delete.assert_awaited_once()
        mock_wf_query.delete.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_old_chats_attachments_are_deleted_before_the_chats(self):
        """A conversation's FileAttachment rows hold its files' text (a large
        spreadsheet's whole text): they go in the same purge, first, so a run
        that stops midway leaves no attachment that nothing points to."""
        mock_config = MagicMock()
        mock_config.get_retention_config.return_value = {"enabled": True, "chat_retention_days": 30}
        order: list[str] = []
        cutoffs: list = []

        async def delete_attachments(cutoff):
            order.append("attachments")
            cutoffs.append(cutoff)
            return 2

        async def delete_chats():
            order.append("chats")
            return MagicMock(deleted_count=1)

        other = MagicMock()
        other.delete = AsyncMock(return_value=MagicMock(deleted_count=0))
        chats = MagicMock()
        chats.delete = delete_chats

        with patch("app.database.init_db", new_callable=AsyncMock), \
             patch("app.config.Settings"), \
             patch("app.models.system_config.SystemConfig") as MockConfig, \
             patch("app.models.activity.ActivityEvent") as MockActivity, \
             patch("app.models.chat.ChatConversation") as MockChat, \
             patch("app.models.workflow.WorkflowResult") as MockWF, \
             patch("app.tasks.retention_tasks._delete_chat_attachments", side_effect=delete_attachments):
            MockConfig.get_config = AsyncMock(return_value=mock_config)
            MockActivity.find = MagicMock(return_value=other)
            MockActivity.created_at = _Field()
            MockChat.find = MagicMock(return_value=chats)
            MockChat.created_at = _Field()
            MockWF.find = MagicMock(return_value=other)
            MockWF.start_time = _Field()

            from app.tasks.retention_tasks import _cleanup_ancillary
            await _cleanup_ancillary()

        assert order == ["attachments", "chats"]
        age = datetime.datetime.now(tz=datetime.timezone.utc) - cutoffs[0]
        assert datetime.timedelta(days=30) <= age < datetime.timedelta(days=30, minutes=5)

    @pytest.mark.asyncio
    async def test_attachments_of_old_chats_are_found_and_deleted_in_batches(self):
        ids = list(range(1201))

        class Cursor:
            def __init__(self, rows):
                self.rows = rows

            def __aiter__(self):
                return self._walk()

            async def _walk(self):
                for row in self.rows:
                    yield row

        collection = MagicMock()
        collection.find = MagicMock(return_value=Cursor([{"file_attachments": ids[:700]}, {"file_attachments": ids[700:]},
                                                         {"_id": "no attachments"}]))
        batches: list[list] = []

        def find(query):
            batches.append(query["_id"]["$in"])
            found = MagicMock()
            found.delete = AsyncMock(return_value=MagicMock(deleted_count=len(query["_id"]["$in"])))
            return found

        cutoff = datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)
        with patch("app.models.chat.ChatConversation") as MockChat, patch("app.models.chat.FileAttachment") as MockFile:
            MockChat.get_motor_collection = MagicMock(return_value=collection)
            MockFile.find = find

            from app.tasks.retention_tasks import _delete_chat_attachments
            assert await _delete_chat_attachments(cutoff) == 1201

        query, projection = collection.find.call_args.args
        assert query["created_at"] == {"$lte": cutoff} and projection == {"file_attachments": 1}
        assert [len(batch) for batch in batches] == [500, 500, 201] and sum(batches, []) == ids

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
