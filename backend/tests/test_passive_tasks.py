"""Tests for app.tasks.passive_tasks — trigger processing and scheduled automations.

Mocks pymongo DB and service functions to test workflow trigger evaluation logic.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from bson import ObjectId


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_event(
    status="pending",
    trigger_type="folder_watch",
    workflow_oid=None,
    documents=None,
    **extra,
):
    return {
        "_id": ObjectId(),
        "uuid": "evt-uuid",
        "status": status,
        "trigger_type": trigger_type,
        "workflow": workflow_oid or ObjectId(),
        "process_after": datetime.now(timezone.utc) - timedelta(minutes=1),
        "documents": documents or [],
        **extra,
    }


def _make_workflow(
    enabled=True,
    folder_watch_enabled=True,
    file_filters=None,
    conditions=None,
):
    return {
        "_id": ObjectId(),
        "input_config": {
            "folder_watch": {
                "enabled": folder_watch_enabled,
                "file_filters": file_filters or {},
            },
            "conditions": conditions or [],
        },
    }


# ---------------------------------------------------------------------------
# process_pending_triggers
# ---------------------------------------------------------------------------


class TestProcessPendingTriggers:
    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    @pytest.mark.parametrize("claim_won", [True, False])
    def test_queues_valid_trigger_event(self, mock_get_db, mock_execute, claim_won):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db
        db.workflow_trigger_event.update_one.return_value.modified_count = int(claim_won)

        wf = _make_workflow()
        event = _make_event(workflow_oid=wf["_id"], trigger_type="folder_watch", documents=[ObjectId()])
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = wf
        db.smart_document.find.return_value = [{"_id": event["documents"][0], "title": "test.pdf", "extension": "pdf", "raw_text": "text"}]

        with (
            patch("app.services.passive_triggers.apply_file_filters", return_value=[{"_id": event["documents"][0]}]),
            patch("app.services.passive_triggers.evaluate_conditions", return_value=True),
            patch("app.services.passive_triggers.check_workflow_budget", return_value=(True, None)),
            patch("app.services.passive_triggers.check_throttling", return_value=(True, None)),
        ):
            result = process_pending_triggers()

        assert result["processed"] == int(claim_won)
        if claim_won:
            mock_execute.delay.assert_called_once_with(str(event["_id"]))
        else:
            mock_execute.delay.assert_not_called()
        assert db.workflow_trigger_event.update_one.call_args.args[0]["status"] == "pending"

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_defers_when_input_still_extracting(self, mock_get_db, mock_execute):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        wf = _make_workflow()
        event = _make_event(workflow_oid=wf["_id"], trigger_type="folder_watch", documents=[ObjectId()])
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = wf
        db.smart_document.find.return_value = [
            {"_id": event["documents"][0], "raw_text": "", "processing": True},
        ]

        with (
            patch("app.services.passive_triggers.apply_file_filters", return_value=[{"_id": event["documents"][0]}]),
            patch("app.services.passive_triggers.evaluate_conditions", return_value=True),
            patch("app.services.passive_triggers.check_workflow_budget", return_value=(True, None)),
            patch("app.services.passive_triggers.check_throttling", return_value=(True, None)),
        ):
            result = process_pending_triggers()

        assert result["processed"] == 0
        mock_execute.delay.assert_not_called()
        # Event deferred (process_after bumped), not queued or skipped.
        last_set = db.workflow_trigger_event.update_one.call_args[0][1]["$set"]
        assert "process_after" in last_set
        assert "status" not in last_set

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    @pytest.mark.parametrize("processing", [False, True])
    def test_skips_when_input_extraction_failed_or_timed_out(self, mock_get_db, mock_execute, processing):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        wf = _make_workflow()
        event = _make_event(workflow_oid=wf["_id"], trigger_type="folder_watch", documents=[ObjectId()],
                            created_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=6))
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = wf
        db.smart_document.find.return_value = [
            {"_id": event["documents"][0], "raw_text": "", "processing": processing},
        ]

        with (
            patch("app.services.passive_triggers.apply_file_filters", return_value=[{"_id": event["documents"][0]}]),
            patch("app.services.passive_triggers.evaluate_conditions", return_value=True),
            patch("app.services.passive_triggers.check_workflow_budget", return_value=(True, None)),
            patch("app.services.passive_triggers.check_throttling", return_value=(True, None)),
        ):
            result = process_pending_triggers()

        assert result["processed"] == 0
        mock_execute.delay.assert_not_called()
        last_set = db.workflow_trigger_event.update_one.call_args[0][1]["$set"]
        assert last_set["status"] == "skipped"

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_skips_when_workflow_not_found(self, mock_get_db, mock_execute):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        event = _make_event()
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = None

        result = process_pending_triggers()

        assert result["processed"] == 0
        mock_execute.delay.assert_not_called()
        # Should have marked event as failed
        db.workflow_trigger_event.update_one.assert_called()
        update_args = db.workflow_trigger_event.update_one.call_args[0]
        assert update_args[1]["$set"]["status"] == "failed"

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_skips_when_folder_watch_disabled(self, mock_get_db, mock_execute):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        wf = _make_workflow(folder_watch_enabled=False)
        # Legacy path: no automation_id in trigger_context — gate falls back
        # to workflow.input_config.folder_watch.enabled.
        event = _make_event(workflow_oid=wf["_id"], trigger_type="folder_watch")
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = wf

        result = process_pending_triggers()

        assert result["processed"] == 0
        update_args = db.workflow_trigger_event.update_one.call_args[0]
        assert update_args[1]["$set"]["status"] == "skipped"

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_runs_when_automation_enabled_even_if_workflow_flag_missing(
        self, mock_get_db, mock_execute,
    ):
        """New-style folder_watch automations don't set workflow.input_config.folder_watch.enabled —
        the gate must come from the automation's own ``enabled`` flag instead."""
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        wf = _make_workflow(folder_watch_enabled=False)
        auto_oid = ObjectId()
        event = _make_event(
            workflow_oid=wf["_id"],
            trigger_type="folder_watch",
            documents=[ObjectId()],
            trigger_context={"automation_id": str(auto_oid)},
        )
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = wf
        db.automation.find_one.return_value = {"_id": auto_oid, "enabled": True}
        db.smart_document.find.return_value = [
            {"_id": event["documents"][0], "title": "t.pdf", "extension": "pdf", "raw_text": "text"},
        ]

        with (
            patch("app.services.passive_triggers.apply_file_filters", return_value=[{"_id": event["documents"][0]}]),
            patch("app.services.passive_triggers.evaluate_conditions", return_value=True),
            patch("app.services.passive_triggers.check_workflow_budget", return_value=(True, None)),
            patch("app.services.passive_triggers.check_throttling", return_value=(True, None)),
        ):
            result = process_pending_triggers()

        assert result["processed"] == 1
        mock_execute.delay.assert_called_once_with(str(event["_id"]))

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_skips_when_automation_disabled(self, mock_get_db, mock_execute):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        # Workflow flag is True but the automation itself is disabled — the
        # automation gate takes precedence when trigger_context names one.
        wf = _make_workflow(folder_watch_enabled=True)
        auto_oid = ObjectId()
        event = _make_event(
            workflow_oid=wf["_id"],
            trigger_type="folder_watch",
            trigger_context={"automation_id": str(auto_oid)},
        )
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = wf
        db.automation.find_one.return_value = {"_id": auto_oid, "enabled": False}

        result = process_pending_triggers()

        assert result["processed"] == 0
        update_args = db.workflow_trigger_event.update_one.call_args[0]
        assert update_args[1]["$set"]["status"] == "skipped"

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_skips_when_no_documents_pass_filters(self, mock_get_db, mock_execute):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        wf = _make_workflow()
        event = _make_event(workflow_oid=wf["_id"], trigger_type="folder_watch", documents=[ObjectId()])
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = wf
        db.smart_document.find.return_value = [{"_id": event["documents"][0]}]

        with patch("app.services.passive_triggers.apply_file_filters", return_value=[]):
            result = process_pending_triggers()

        assert result["processed"] == 0

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_skips_when_conditions_not_met(self, mock_get_db, mock_execute):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        wf = _make_workflow(conditions=[{"field": "extension", "op": "eq", "value": "pdf"}])
        event = _make_event(workflow_oid=wf["_id"], trigger_type="folder_watch", documents=[ObjectId()])
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = wf
        db.smart_document.find.return_value = [{"_id": event["documents"][0]}]

        with (
            patch("app.services.passive_triggers.apply_file_filters", return_value=[{"_id": "doc1"}]),
            patch("app.services.passive_triggers.evaluate_conditions", return_value=False),
        ):
            result = process_pending_triggers()

        assert result["processed"] == 0

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_skips_when_budget_exceeded(self, mock_get_db, mock_execute):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        wf = _make_workflow()
        event = _make_event(workflow_oid=wf["_id"], trigger_type="folder_watch", documents=[ObjectId()])
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = wf
        db.smart_document.find.return_value = [{"_id": event["documents"][0]}]

        with (
            patch("app.services.passive_triggers.apply_file_filters", return_value=[{"_id": "d"}]),
            patch("app.services.passive_triggers.evaluate_conditions", return_value=True),
            patch("app.services.passive_triggers.check_workflow_budget", return_value=(False, "Monthly budget exceeded")),
        ):
            result = process_pending_triggers()

        assert result["processed"] == 0
        update_args = db.workflow_trigger_event.update_one.call_args[0]
        assert update_args[1]["$set"]["status"] == "skipped"

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_delays_when_throttled(self, mock_get_db, mock_execute):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        wf = _make_workflow()
        event = _make_event(workflow_oid=wf["_id"], trigger_type="folder_watch", documents=[ObjectId()])
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.return_value = wf
        db.smart_document.find.return_value = [{"_id": event["documents"][0]}]

        with (
            patch("app.services.passive_triggers.apply_file_filters", return_value=[{"_id": "d"}]),
            patch("app.services.passive_triggers.evaluate_conditions", return_value=True),
            patch("app.services.passive_triggers.check_workflow_budget", return_value=(True, None)),
            patch("app.services.passive_triggers.check_throttling", return_value=(False, "Too frequent")),
        ):
            result = process_pending_triggers()

        assert result["processed"] == 0
        # Should push process_after forward, not mark as skipped
        update_args = db.workflow_trigger_event.update_one.call_args[0]
        assert "process_after" in update_args[1]["$set"]

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_handles_processing_error_gracefully(self, mock_get_db, mock_execute):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db

        event = _make_event()
        cursor = MagicMock()
        cursor.limit.return_value = [event]
        db.workflow_trigger_event.find.return_value = cursor
        db.workflow.find_one.side_effect = Exception("DB connection lost")

        # Should not raise — errors are caught per-event
        result = process_pending_triggers()

        assert result["processed"] == 0
        update_args = db.workflow_trigger_event.update_one.call_args[0]
        assert update_args[1]["$set"]["status"] == "failed"

    @patch("app.tasks.passive_tasks.execute_workflow_passive")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_processes_empty_pending_list(self, mock_get_db, mock_execute):
        from app.tasks.passive_tasks import process_pending_triggers

        db = MagicMock()
        mock_get_db.return_value = db
        cursor = MagicMock()
        cursor.limit.return_value = []
        db.workflow_trigger_event.find.return_value = cursor

        result = process_pending_triggers()

        assert result["processed"] == 0
        mock_execute.delay.assert_not_called()


# ---------------------------------------------------------------------------
# process_outputs
# ---------------------------------------------------------------------------


class TestProcessOutputs:
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_uses_automation_from_trigger_context_not_workflow_lookup(self, mock_get_db):
        """When multiple automations target the same workflow, process_outputs must
        resolve the specific one that produced this run via trigger_context.automation_id
        — not arbitrarily via the workflow-wide find_one."""
        from app.tasks.passive_tasks import process_outputs

        db = MagicMock()
        mock_get_db.return_value = db

        wf_oid = ObjectId()
        result_oid = ObjectId()
        trigger_event_oid = ObjectId()
        specific_auto_oid = ObjectId()

        result_doc = {
            "_id": result_oid,
            "workflow": wf_oid,
            "status": "completed",
            "final_output": {"output": "hello"},
        }
        workflow = {"_id": wf_oid, "name": "WF", "output_config": {}, "user_id": "u1"}
        trigger_event = {
            "_id": trigger_event_oid,
            "workflow": wf_oid,
            "trigger_context": {"automation_id": str(specific_auto_oid)},
            "trigger_type": "folder_watch",
        }
        specific_auto = {
            "_id": specific_auto_oid,
            "output_config": {
                "notifications": [
                    {"channel": "email", "recipients": ["a@b.com"], "conditions": "always"},
                ],
            },
        }

        # find_one is called multiple times — return appropriate values per collection
        db.workflow_result.find_one.return_value = result_doc
        db.workflow.find_one.return_value = workflow
        db.workflow_trigger_event.find_one.return_value = trigger_event
        db.work_items.find_one.return_value = None

        # Return the specific automation for the _id lookup, and a stale-config
        # automation for the workflow-wide fallback (which should NOT be used).
        def auto_find_one(query):
            if "_id" in query and query["_id"] == specific_auto_oid:
                return specific_auto
            return {"_id": ObjectId(), "output_config": {}}

        db.automation.find_one.side_effect = auto_find_one

        with (
            patch("app.services.output_handlers.send_workflow_notification") as mock_send,
            patch("app.services.output_handlers.should_send_notification", return_value=True),
        ):
            process_outputs(str(result_oid))

        # Notification from the SPECIFIC automation's output_config should fire
        mock_send.assert_called_once()
        sent_notification = mock_send.call_args[0][1]
        assert sent_notification["recipients"] == ["a@b.com"]

    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_falls_back_to_workflow_lookup_when_no_automation_id(self, mock_get_db):
        from app.tasks.passive_tasks import process_outputs

        db = MagicMock()
        mock_get_db.return_value = db

        wf_oid = ObjectId()
        result_oid = ObjectId()
        result_doc = {
            "_id": result_oid,
            "workflow": wf_oid,
            "status": "completed",
            "final_output": {"output": "hi"},
        }
        workflow = {"_id": wf_oid, "name": "WF", "output_config": {}, "user_id": "u1"}
        trigger_event = {
            "_id": ObjectId(),
            "workflow": wf_oid,
            "trigger_context": {},  # no automation_id
            "trigger_type": "folder_watch",
        }
        legacy_auto = {
            "_id": ObjectId(),
            "output_config": {
                "notifications": [
                    {"channel": "email", "recipients": ["legacy@b.com"], "conditions": "always"},
                ],
            },
        }

        db.workflow_result.find_one.return_value = result_doc
        db.workflow.find_one.return_value = workflow
        db.workflow_trigger_event.find_one.return_value = trigger_event
        db.work_items.find_one.return_value = None
        db.automation.find_one.return_value = legacy_auto

        with (
            patch("app.services.output_handlers.send_workflow_notification") as mock_send,
            patch("app.services.output_handlers.should_send_notification", return_value=True),
        ):
            process_outputs(str(result_oid))

        mock_send.assert_called_once()
        sent_notification = mock_send.call_args[0][1]
        assert sent_notification["recipients"] == ["legacy@b.com"]


# ---------------------------------------------------------------------------
# process_scheduled_automations
# ---------------------------------------------------------------------------


class TestProcessScheduledAutomations:
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_processes_empty_automation_list(self, mock_get_db):
        from app.tasks.passive_tasks import process_scheduled_automations

        db = MagicMock()
        mock_get_db.return_value = db
        db.automation.find.return_value = []

        result = process_scheduled_automations()

        assert result["processed"] == 0

    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_skips_automation_without_action_id(self, mock_get_db):
        from app.tasks.passive_tasks import process_scheduled_automations

        db = MagicMock()
        mock_get_db.return_value = db
        db.automation.find.return_value = [
            {"_id": ObjectId(), "action_id": None, "trigger_config": {"cron_expression": "* * * * *"}},
        ]

        result = process_scheduled_automations()

        assert result["processed"] == 0

    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_skips_automation_without_cron_expression(self, mock_get_db):
        from app.tasks.passive_tasks import process_scheduled_automations

        db = MagicMock()
        mock_get_db.return_value = db
        db.automation.find.return_value = [
            {"_id": ObjectId(), "action_id": str(ObjectId()), "trigger_config": {}},
        ]

        result = process_scheduled_automations()

        assert result["processed"] == 0


class TestExecuteWorkflowPassiveMissingFixedDocument:
    """An automation run has the same fixed-document check as a manual run:
    a document deleted from Files fails the run and the trigger event by
    name, before any step is built."""

    @patch("app.services.workflow_engine.build_workflow_engine")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_fails_event_and_result_by_name(self, mock_get_db, mock_build):
        from app.tasks.passive_tasks import execute_workflow_passive

        event_id, wf_id, result_id = ObjectId(), ObjectId(), ObjectId()
        db = MagicMock()
        mock_get_db.return_value = db
        db.workflow_trigger_event.find_one.return_value = {
            "_id": event_id, "workflow": wf_id, "status": "queued", "documents": [], "trigger_type": "folder_watch",
        }
        db.workflow.find_one.return_value = {
            "_id": wf_id, "user_id": "u1", "steps": [],
            "input_config": {"trigger_type": "folder_watch",
                             "fixed_documents": [{"uuid": "gone", "title": "Award Terms.pdf"}]},
        }
        db.system_config.find_one.return_value = {}
        db.smart_document.find.return_value = []
        db.smart_document.find_one.return_value = None
        db.workflow_result.insert_one.return_value.inserted_id = result_id

        out = execute_workflow_passive(str(event_id))

        assert "Award Terms.pdf" in out["error"]
        mock_build.assert_not_called()
        result_set = db.workflow_result.update_one.call_args[0][1]["$set"]
        assert result_set["status"] == "error"
        assert result_set["error_payload"]["code"] == "fixed_documents_missing"
        event_set = db.workflow_trigger_event.update_one.call_args[0][1]["$set"]
        assert event_set["status"] == "failed"
        assert "deleted from Files" in event_set["error"]


class TestExecuteWorkflowPassiveRecordsItsAutomation:
    """The run records the automation and trigger event that produced it, so
    the stale-run reaper (tasks.activity.reap_stale_workflow_runs) can bell
    the person who set the schedule rather than whoever owns the workflow
    (#835). Exercised through the fixed-document-missing path, which fails
    after the WorkflowResult is inserted and before any step is built."""

    @patch("app.services.workflow_engine.build_workflow_engine")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_result_doc_carries_automation_and_trigger_event_ids(self, mock_get_db, _build):
        from app.tasks.passive_tasks import execute_workflow_passive

        event_id, wf_id, auto_id = ObjectId(), ObjectId(), ObjectId()
        db = MagicMock()
        mock_get_db.return_value = db
        db.workflow_trigger_event.find_one.return_value = {
            "_id": event_id, "workflow": wf_id, "status": "queued", "documents": [], "trigger_type": "schedule",
            "trigger_context": {"automation_id": str(auto_id), "automation_name": "Nightly"},
        }
        db.workflow.find_one.return_value = {
            "_id": wf_id, "user_id": "u1", "steps": [],
            "input_config": {"fixed_documents": [{"uuid": "gone", "title": "Gone.pdf"}]},
        }
        # The automation's owner is the workflow's creator, so it may run it.
        db.automation.find_one.return_value = {"_id": auto_id, "user_id": "u1", "name": "Nightly"}
        db.system_config.find_one.return_value = {}
        db.smart_document.find.return_value = []
        db.smart_document.find_one.return_value = None
        db.workflow_result.insert_one.return_value.inserted_id = ObjectId()

        execute_workflow_passive(str(event_id))

        inserted = db.workflow_result.insert_one.call_args[0][0]
        assert inserted["automation_id"] == str(auto_id)
        assert inserted["trigger_event_id"] == str(event_id)
        assert inserted["is_passive"] is True
        # The trigger context is still copied whole (older code read it there).
        assert inserted["input_context"]["automation_id"] == str(auto_id)

    @patch("app.services.workflow_engine.build_workflow_engine")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_a_folder_watch_run_without_an_automation_records_none(self, mock_get_db, _build):
        from app.tasks.passive_tasks import execute_workflow_passive

        event_id, wf_id = ObjectId(), ObjectId()
        db = MagicMock()
        mock_get_db.return_value = db
        db.workflow_trigger_event.find_one.return_value = {
            "_id": event_id, "workflow": wf_id, "status": "queued", "documents": [], "trigger_type": "folder_watch",
        }
        db.workflow.find_one.return_value = {
            "_id": wf_id, "user_id": "u1", "steps": [],
            "input_config": {"fixed_documents": [{"uuid": "gone", "title": "Gone.pdf"}]},
        }
        db.system_config.find_one.return_value = {}
        db.smart_document.find.return_value = []
        db.smart_document.find_one.return_value = None
        db.workflow_result.insert_one.return_value.inserted_id = ObjectId()

        execute_workflow_passive(str(event_id))

        inserted = db.workflow_result.insert_one.call_args[0][0]
        assert inserted["automation_id"] is None
        assert inserted["trigger_event_id"] == str(event_id)


@pytest.mark.parametrize("status", ["running", "completed", "failed", "pending", "skipped"])
@patch("app.tasks.passive_tasks.get_sync_db")
def test_passive_redelivery_never_reexecutes_nonqueued_event(mock_get_db, status):
    from app.tasks.passive_tasks import execute_workflow_passive
    db = mock_get_db.return_value
    event_id, result_id = ObjectId(), ObjectId()
    db.workflow_trigger_event.find_one.return_value = {
        "_id": event_id, "status": status, "workflow_result": result_id,
    }
    result = execute_workflow_passive(str(event_id))
    assert result["status"] == status
    assert result["workflow_result_id"] == str(result_id)
    db.workflow_trigger_event.update_one.assert_not_called()
    db.workflow_result.insert_one.assert_not_called()
    db.workflow.find_one.assert_not_called()


@patch("app.tasks.passive_tasks.get_sync_db")
def test_passive_concurrent_claim_loser_performs_no_steps(mock_get_db):
    from app.tasks.passive_tasks import execute_workflow_passive
    db = mock_get_db.return_value
    event_id = ObjectId()
    db.workflow_trigger_event.find_one.return_value = {"_id": event_id, "status": "queued"}
    db.workflow_trigger_event.update_one.return_value.modified_count = 0
    assert execute_workflow_passive(str(event_id))["status"] == "already_claimed"
    assert db.workflow_trigger_event.update_one.call_args.args[0] == {"_id": event_id, "status": "queued"}
    db.workflow_result.insert_one.assert_not_called()
    db.workflow.find_one.assert_not_called()


class TestExecuteWorkflowPassiveLogLevel:
    """A step error is the workflow's configuration, not a fault (Sentry
    7761609315: "Add Website is not configured: no URL", once per scheduled
    run). It still fails the run and tells the owner; it just stays out of
    Sentry's error stream, as it does in execute_workflow_task."""

    def _run(self, engine_error):
        from app.tasks.passive_tasks import execute_workflow_passive

        event_id, wf_id = ObjectId(), ObjectId()
        db = MagicMock()
        db.workflow_trigger_event.find_one.return_value = {
            "_id": event_id, "uuid": "evt-1", "workflow": wf_id, "documents": [],
            "trigger_type": "schedule", "attempt_number": 1,
            # The task claims queued events only (redelivery guard).
            "status": "queued",
        }
        db.workflow.find_one.return_value = {
            "_id": wf_id, "user_id": "u1", "steps": [], "input_config": {},
        }
        db.system_config.find_one.return_value = {}
        db.smart_document.find.return_value = []
        db.workflow_result.insert_one.return_value.inserted_id = ObjectId()
        engine = MagicMock()
        engine.execute.side_effect = engine_error

        with patch("app.tasks.passive_tasks.get_sync_db", return_value=db), \
             patch("app.services.workflow_engine.build_workflow_engine", return_value=engine), \
             patch("app.tasks.passive_tasks.logger") as log:
            execute_workflow_passive(str(event_id))

        def failed(calls):
            return [c for c in calls if "Passive execution failed" in str(c)]

        return failed(log.error.call_args_list), failed(log.warning.call_args_list), db

    def test_a_step_error_is_logged_at_warning(self):
        from app.services.workflow_engine import WorkflowStepError

        errors, warnings, db = self._run(WorkflowStepError(
            "Extraction",
            "Add Website is not configured: no URL. Open the step and enter "
            "the address of the page to fetch.",
        ))
        assert errors == []
        assert len(warnings) == 1
        # Still a failed run, and not retried.
        event_sets = [c[0][1]["$set"] for c in db.workflow_trigger_event.update_one.call_args_list]
        assert any(s.get("status") == "failed" for s in event_sets)
        assert not any(s.get("status") == "pending" for s in event_sets)

    def test_an_unexpected_crash_is_still_an_error(self):
        errors, warnings, _db = self._run(RuntimeError("boom"))
        assert len(errors) == 1
        assert warnings == []


class TestExecuteWorkflowPassiveOversizeInput:
    """Input too long for the model fails an automation run once, with a
    reason the owner can act on (Sentry 7761609315: "Input length (164007)
    exceeds model's maximum context length (131072)", retried and logged at
    error each time)."""

    REJECTION = RuntimeError(
        "status_code: 400, model_name: openai/gpt-oss-120b, body: {'detail': {'error': "
        "{'message': \"Input length (164007) exceeds model's maximum context length (131072).\"}}}"
    )

    def _run(self, *, overflow=None, engine_error=None):
        from app.tasks.passive_tasks import execute_workflow_passive

        event_id, wf_id = ObjectId(), ObjectId()
        db = MagicMock()
        db.workflow_trigger_event.find_one.return_value = {
            "_id": event_id, "uuid": "evt-1", "workflow": wf_id, "documents": [],
            "trigger_type": "schedule", "attempt_number": 1,
            # The task claims queued events only (redelivery guard).
            "status": "queued",
        }
        db.workflow.find_one.return_value = {
            "_id": wf_id, "user_id": "u1", "steps": [], "input_config": {},
        }
        db.system_config.find_one.return_value = {}
        db.smart_document.find.return_value = []
        db.workflow_result.insert_one.return_value.inserted_id = ObjectId()
        engine = MagicMock()
        engine.execute.side_effect = engine_error
        engine.execute.return_value = ("out", {})

        with patch("app.tasks.passive_tasks.get_sync_db", return_value=db), \
             patch("app.services.workflow_engine.build_workflow_engine", return_value=engine), \
             patch("app.tasks.workflow_tasks.context_overflow_failure", return_value=overflow) as check, \
             patch("app.tasks.passive_tasks.process_outputs"), \
             patch("app.services.failure_notifications.notify_workflow_failed") as notify, \
             patch("app.tasks.passive_tasks.logger") as log:
            execute_workflow_passive(str(event_id))

        def failed(calls):
            return [c for c in calls if "Passive execution failed" in str(c)]

        return SimpleNamespace(
            errors=failed(log.error.call_args_list),
            warnings=failed(log.warning.call_args_list),
            event_sets=[c[0][1]["$set"] for c in db.workflow_trigger_event.update_one.call_args_list],
            result_sets=[c[0][1]["$set"] for c in db.workflow_result.update_one.call_args_list],
            engine=engine, check=check, notify=notify,
        )

    def test_provider_rejection_fails_once_and_names_the_documents(self):
        payload = {"code": "context_over_budget_convertible", "overflow_kind": "combined"}
        run = self._run(
            engine_error=self.REJECTION,
            overflow=("These 4 documents total 164,007 tokens", payload),
        )

        assert run.errors == [] and len(run.warnings) == 1
        assert any(s.get("status") == "failed" for s in run.event_sets)
        assert not any(s.get("status") == "pending" for s in run.event_sets)
        assert {"error_payload": payload} in run.result_sets
        assert any(
            s.get("status") == "error" and s.get("error") == "These 4 documents total 164,007 tokens"
            for s in run.result_sets
        )
        # The owner is told the same thing, not the provider's wording.
        assert str(run.notify.call_args.kwargs["error"]) == "These 4 documents total 164,007 tokens"

    def test_provider_rejection_without_oversize_documents_still_explains(self):
        # A step's input can outgrow the window from earlier steps' output.
        run = self._run(engine_error=self.REJECTION, overflow=None)

        assert run.errors == [] and len(run.warnings) == 1
        assert not any(s.get("status") == "pending" for s in run.event_sets)
        errors = [s["error"] for s in run.result_sets if s.get("status") == "error"]
        assert errors and all("more text than it can read" in e for e in errors)
        assert not any("status_code" in e for e in errors)

    def test_the_size_estimate_never_refuses_a_run(self):
        # The estimate over-counts (it sums documents an Extraction step reads
        # one at a time), so a run it would flag must still execute.
        run = self._run(overflow=("These 4 documents total 150,000 tokens", {"code": "x"}))

        run.engine.execute.assert_called_once()
        run.check.assert_not_called()
        assert any(s.get("status") == "completed" for s in run.event_sets)

    def test_other_failures_are_still_retried(self):
        run = self._run(engine_error=RuntimeError("boom"))

        assert len(run.errors) == 1
        assert any(s.get("status") == "pending" for s in run.event_sets)
        run.check.assert_not_called()


class TestPassiveRunsFollowTheAutomationOwnersAccess:
    """A schedule or folder watch whose owner can no longer open what it runs
    is skipped with a recorded failure and a bell, not run (#1164)."""

    def _workflow_db(self, owner: str, **ctx):
        event_id, wf_id, auto_id = ObjectId(), ObjectId(), ObjectId()
        db = MagicMock()
        db.workflow_trigger_event.find_one.return_value = {
            "_id": event_id, "workflow": wf_id, "status": "queued", "documents": [], "trigger_type": "schedule",
            "trigger_context": {"automation_id": str(auto_id), **ctx},
        }
        db.workflow_trigger_event.update_one.return_value.modified_count = 1
        db.workflow.find_one.return_value = {"_id": wf_id, "user_id": "someone-else", "steps": []}
        db.automation.find_one.return_value = {"_id": auto_id, "user_id": owner, "name": "Nightly"}
        return db, event_id

    @patch("app.tasks.passive_tasks.deliver_callback")
    @patch("app.services.failure_notifications.notify_automation_failed")
    @patch("app.services.automation_service.owner_can_open_target_sync", return_value=False)
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_a_workflow_the_owner_lost_is_skipped_and_reported(self, mock_get_db, check, notify, callback):
        from app.tasks.passive_tasks import execute_workflow_passive

        db, event_id = self._workflow_db("owner", callback_url="https://hook.example/x", temp_doc_uuids=["tmp-1"])
        mock_get_db.return_value = db

        out = execute_workflow_passive(str(event_id))

        # The same bookkeeping as any failed run: temp input removed, callback told.
        db.smart_document.delete_many.assert_called_once_with({"uuid": {"$in": ["tmp-1"]}})
        payload = callback.delay.call_args.kwargs["payload"]
        assert payload["event"] == "automation.failed" and payload["action_type"] == "workflow"
        assert "can no longer open" in payload["error"]

        assert "can no longer open the workflow" in out["error"]
        check.assert_called_once()
        assert check.call_args[0][:2] == ("owner", "workflow")
        db.workflow_result.insert_one.assert_not_called()
        failed = db.workflow_trigger_event.update_one.call_args_list[-1][0][1]["$set"]
        assert failed["status"] == "failed" and "can no longer open" in failed["error"]
        notify.assert_called_once()
        assert notify.call_args.kwargs["automation"]["user_id"] == "owner"

    @patch("app.services.failure_notifications.notify_automation_failed")
    @patch("app.services.automation_service.owner_can_open_target_sync", side_effect=ValueError("bad data"))
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_a_check_that_fails_unexpectedly_refuses_without_saying_access_was_lost(self, mock_get_db, _check, notify):
        from app.tasks.passive_tasks import execute_workflow_passive

        db, event_id = self._workflow_db("owner")
        mock_get_db.return_value = db
        out = execute_workflow_passive(str(event_id))
        assert "couldn't check" in out["error"]
        assert "no longer open" not in out["error"] and "Share" not in out["error"]
        db.workflow_result.insert_one.assert_not_called()
        notify.assert_called_once()

    @pytest.mark.parametrize("exc", [
        "connection", "wrapped",
    ])
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_a_transient_failure_hands_the_run_back_for_a_retry(self, mock_get_db, exc):
        from pymongo.errors import AutoReconnect

        from app.tasks.passive_tasks import execute_workflow_passive

        if exc == "connection":
            error: Exception = AutoReconnect("blip")
        else:
            error = RuntimeError("Could not record the team-visibility cutoff; refusing to start")
            error.__cause__ = AutoReconnect("blip")
        db, event_id = self._workflow_db("owner")
        mock_get_db.return_value = db
        with patch("app.services.automation_service.owner_can_open_target_sync", side_effect=error), \
             patch("app.services.failure_notifications.notify_automation_failed") as notify:
            out = execute_workflow_passive(str(event_id))
        assert out["status"] == "retry_scheduled"
        handed_back = db.workflow_trigger_event.update_one.call_args_list[-1][0][1]["$set"]
        assert handed_back["status"] == "pending" and handed_back["process_after"]
        notify.assert_not_called()
        db.workflow_result.insert_one.assert_not_called()

    @patch("app.services.automation_service.owner_can_open_target_sync")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_a_transient_failure_lets_the_extraction_task_autoretry(self, mock_get_db, check):
        from pymongo.errors import AutoReconnect

        from app.tasks.passive_tasks import process_extraction_outputs

        check.side_effect = AutoReconnect("blip")
        db = MagicMock()
        mock_get_db.return_value = db
        db.automation.find_one.return_value = {"_id": ObjectId(), "user_id": "owner", "name": "Watch"}
        db.search_set.find_one.return_value = {"uuid": "ss-1", "user_id": "someone-else"}
        with pytest.raises(AutoReconnect):
            process_extraction_outputs.run(str(ObjectId()), "ss-1", ["doc-1"], "owner", extraction_event_id=str(ObjectId()))
        db.extraction_trigger_event.update_one.assert_not_called()

    @patch("app.services.automation_service.owner_can_open_target_sync")
    def test_the_owners_own_target_skips_the_access_check(self, check):
        from app.tasks.passive_tasks import _owner_lost_target

        db = MagicMock()
        db.workflow.find_one.return_value = {"user_id": "owner"}
        assert _owner_lost_target(db, {"user_id": "owner"}, "workflow", str(ObjectId())) is None
        check.assert_not_called()

    def test_a_run_with_no_automation_is_not_checked(self):
        from app.tasks.passive_tasks import _owner_lost_target

        assert _owner_lost_target(MagicMock(), None, "workflow", str(ObjectId())) is None

    @patch("app.tasks.passive_tasks.deliver_callback")
    @patch("app.services.failure_notifications.notify_automation_failed")
    @patch("app.services.automation_service.owner_can_open_target_sync", return_value=False)
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_an_extraction_the_owner_lost_is_skipped_and_reported(self, mock_get_db, check, notify, callback):
        from app.tasks.passive_tasks import process_extraction_outputs

        auto_id, event_id = ObjectId(), ObjectId()
        db = MagicMock()
        mock_get_db.return_value = db
        db.automation.find_one.return_value = {"_id": auto_id, "user_id": "owner", "name": "Watch"}
        db.search_set.find_one.return_value = {"uuid": "ss-1", "user_id": "someone-else"}
        db.extraction_trigger_event.find_one.return_value = {
            "trigger_context": {"callback_url": "https://hook.example/x", "temp_doc_uuids": ["tmp-1"]},
        }

        out = process_extraction_outputs.run(
            str(auto_id), "ss-1", ["doc-1"], "owner", extraction_event_id=str(event_id),
        )

        assert "can no longer open the extraction" in out["error"]
        assert check.call_args[0] == ("owner", "extraction", "ss-1")
        db.search_set_item.find.assert_not_called()
        failed = db.extraction_trigger_event.update_one.call_args_list[-1][0][1]["$set"]
        assert failed["status"] == "failed"
        notify.assert_called_once()
        db.smart_document.delete_many.assert_called_once_with({"uuid": {"$in": ["tmp-1"]}})
        payload = callback.delay.call_args.kwargs["payload"]
        assert payload["event"] == "automation.failed" and payload["action_type"] == "extraction"
        assert payload["automation_id"] == str(auto_id)

    @patch("app.services.automation_service.owner_can_open_target_sync")
    @patch("app.tasks.passive_tasks.get_sync_db")
    def test_results_handed_in_by_an_authorized_request_are_not_rechecked(self, mock_get_db, check):
        from app.tasks.passive_tasks import process_extraction_outputs

        db = MagicMock()
        mock_get_db.return_value = db
        db.automation.find_one.return_value = {"_id": ObjectId(), "user_id": "owner", "name": "API", "output_config": {}}
        process_extraction_outputs.run(str(ObjectId()), "ss-1", ["doc-1"], "owner", results=[{"a": 1}])
        check.assert_not_called()


class TestExtractionAccessCheckRetries:
    """A wrapped transient error (init_db gives up with a RuntimeError whose
    cause is the connection error) is re-raised as the transient error, so
    autoretry_for matches it; when the retries are spent the run fails like
    any other, telling the owner and the caller."""

    def _db(self):
        db = MagicMock()
        db.automation.find_one.return_value = {"_id": ObjectId(), "user_id": "owner", "name": "Watch"}
        db.search_set.find_one.return_value = {"uuid": "ss-1", "user_id": "someone-else"}
        db.extraction_trigger_event.find_one.return_value = {
            "trigger_context": {"callback_url": "https://hook.example/x"},
        }
        return db

    @staticmethod
    def _wrapped():
        from pymongo.errors import AutoReconnect

        error = RuntimeError("Could not record the team-visibility cutoff; refusing to start")
        error.__cause__ = AutoReconnect("blip")
        return error

    def test_the_transient_cause_is_raised_for_autoretry(self):
        from pymongo.errors import AutoReconnect

        from app.tasks.passive_tasks import process_extraction_outputs

        db = self._db()
        with patch("app.tasks.passive_tasks.get_sync_db", return_value=db), \
             patch("app.services.automation_service.owner_can_open_target_sync", side_effect=self._wrapped()), \
             patch("app.services.failure_notifications.is_final_attempt", return_value=False):
            with pytest.raises(AutoReconnect):
                process_extraction_outputs.run(str(ObjectId()), "ss-1", ["d"], "owner", extraction_event_id=str(ObjectId()))
        db.extraction_trigger_event.update_one.assert_not_called()

    def test_when_retries_run_out_the_run_fails_and_everyone_is_told(self):
        from app.tasks.passive_tasks import process_extraction_outputs

        db = self._db()
        with patch("app.tasks.passive_tasks.get_sync_db", return_value=db), \
             patch("app.services.automation_service.owner_can_open_target_sync", side_effect=self._wrapped()), \
             patch("app.services.failure_notifications.is_final_attempt", return_value=True), \
             patch("app.services.failure_notifications.notify_automation_failed") as notify, \
             patch("app.tasks.passive_tasks.deliver_callback") as callback:
            out = process_extraction_outputs.run(str(ObjectId()), "ss-1", ["d"], "owner", extraction_event_id=str(ObjectId()))
        assert "couldn't check" in out["error"]
        failed = db.extraction_trigger_event.update_one.call_args_list[-1][0][1]["$set"]
        assert failed["status"] == "failed"  # so a wait=true caller polling the event sees it
        notify.assert_called_once()
        assert callback.delay.call_args.kwargs["payload"]["event"] == "automation.failed"
