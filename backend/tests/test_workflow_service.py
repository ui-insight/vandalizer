"""Tests for the workflow service layer — async CRUD, execution dispatching,
batch operations, validation plan, and expected outputs.

Uses mocked Beanie models and Celery to avoid DB/broker dependencies.
"""

import datetime
import re
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock

import pytest
from beanie import PydanticObjectId


@pytest.fixture(autouse=True)
def _no_step_documents():
    """These tests run without a database, and their workflows have no step
    that reads a selected document or queries a knowledge base: skip those
    lookups on the run path."""
    from unittest.mock import AsyncMock as _AsyncMock, patch as _patch

    from app.services import step_knowledge_access as _step_knowledge_access
    from app.services import workflow_service as _workflow_service

    with _patch.object(_workflow_service, "step_document_uuids", _AsyncMock(return_value=[])), \
         _patch.object(_step_knowledge_access, "workflow_kb_uuids", _AsyncMock(return_value=[])):
        yield



# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fake_oid():
    return PydanticObjectId()


def _make_workflow(name="Test WF", user_id="user1", team_id=None, space=None, steps=None):
    wf = MagicMock()
    wf.id = _fake_oid()
    wf.name = name
    wf.user_id = user_id
    wf.team_id = team_id
    wf.space = space
    wf.steps = steps or []
    wf.attachments = []
    wf.description = "test desc"
    wf.num_executions = 0
    wf.input_config = {}
    wf.validation_plan = []
    wf.validation_plan_definition_hash = None
    wf.validation_plan_updated_at = None
    wf.validation_inputs = []
    wf.updated_at = datetime.datetime.now(tz=datetime.timezone.utc)
    wf.save = AsyncMock()
    wf.insert = AsyncMock()
    wf.delete = AsyncMock()
    return wf


def _make_step(name="Step1", tasks=None, data=None, is_output=False):
    step = MagicMock()
    step.id = _fake_oid()
    step.name = name
    step.tasks = tasks or []
    step.data = data or {}
    step.is_output = is_output
    step.save = AsyncMock()
    step.insert = AsyncMock()
    step.delete = AsyncMock()
    return step


def _make_task(name="Prompt", data=None):
    task = MagicMock()
    task.id = _fake_oid()
    task.name = name
    task.data = data or {}
    task.save = AsyncMock()
    task.insert = AsyncMock()
    task.delete = AsyncMock()
    return task


def _make_user(user_id="user1", current_team=None):
    user = MagicMock()
    user.user_id = user_id
    user.current_team = current_team
    return user


def _make_result(session_id="abc123", status="completed", final_output=None, workflow_id=None):
    result = MagicMock()
    result.id = _fake_oid()
    result.session_id = session_id
    result.status = status
    result.workflow = workflow_id or _fake_oid()
    result.num_steps_completed = 3
    result.num_steps_total = 3
    result.current_step_name = None
    result.current_step_detail = None
    result.current_step_preview = None
    result.final_output = final_output or {"output": "done"}
    result.steps_output = {}
    result.batch_id = None
    result.document_title = None
    result.insert = AsyncMock()
    return result


# ---------------------------------------------------------------------------
# Workflow CRUD
# ---------------------------------------------------------------------------

class TestCreateWorkflow:
    @patch("app.services.library_service.ensure_bookmark", new_callable=AsyncMock)
    @patch("app.services.name_conflicts.ensure_workflow_name_available", new_callable=AsyncMock)
    @patch("app.services.workflow_service.Workflow")
    async def test_creates_workflow(self, mock_wf_cls, mock_ensure, mock_bookmark):
        from app.services.workflow_service import create_workflow

        mock_wf = MagicMock()
        mock_wf.insert = AsyncMock()
        mock_wf_cls.return_value = mock_wf

        result = await create_workflow(
            name="My Workflow",
            user_id="user1",
            description="A test workflow",
            team_id="team1",
        )
        assert result is mock_wf
        mock_wf.insert.assert_awaited_once()

    @patch("app.services.library_service.ensure_bookmark", new_callable=AsyncMock)
    @patch("app.services.name_conflicts.ensure_workflow_name_available", new_callable=AsyncMock)
    @patch("app.services.workflow_service.Workflow")
    async def test_a_new_workflow_is_bookmarked_so_it_is_visible(
        self, mock_wf_cls, mock_ensure, mock_bookmark,
    ):
        """Workflows are listed *only* through library bookmarks, so one created
        without a bookmark renders in no listing, no picker and no search while
        still holding its name against name_conflicts — invisible, undeletable,
        and its name unusable.

        This path was the last one leaving the bookmark to a second request from
        the client: LibraryTab makes it only when a personal library happens to
        be loaded, and useWorkflows.create never made it at all.
        """
        from app.models.library import LibraryItemKind
        from app.services.workflow_service import create_workflow

        mock_wf = MagicMock()
        mock_wf.insert = AsyncMock()
        mock_wf_cls.return_value = mock_wf

        await create_workflow(name="My Workflow", user_id="user1")

        mock_bookmark.assert_awaited_once()
        args = mock_bookmark.await_args.args
        assert args[0] is mock_wf.id
        assert args[1] == LibraryItemKind.WORKFLOW
        assert args[2] == "user1"

    @patch("app.services.library_service.ensure_bookmark", new_callable=AsyncMock)
    @patch("app.services.name_conflicts.ensure_workflow_name_available", new_callable=AsyncMock)
    @patch("app.services.workflow_service.Workflow")
    async def test_a_new_team_stamped_workflow_is_bookmarked_personally(
        self, mock_wf_cls, mock_ensure, mock_bookmark,
    ):
        """A new workflow stays out of the team's library until its owner
        shares it, as a new Skill does (support ticket)."""
        from app.services.workflow_service import create_workflow

        mock_wf_cls.return_value = MagicMock(insert=AsyncMock())

        await create_workflow(name="My Workflow", user_id="user1", team_id="team1")

        assert mock_wf_cls.call_args.kwargs["team_id"] == "team1"
        assert mock_bookmark.await_args.kwargs.get("team_id") is None


class TestDuplicateWorkflowBookmarks:
    async def test_copy_gets_a_library_bookmark(self):
        # "Make a copy" in the editor never added the bookmark itself, so every
        # copy it produced was invisible in the library while still holding its
        # name against name_conflicts. Bookmarking belongs on this side.
        from app.models.library import LibraryItemKind

        original = _make_workflow(name="Budget Analyzer")
        new_wf = _make_workflow(name="Budget Analyzer (Copy)")
        ensure = AsyncMock()

        with (
            patch("app.services.workflow_service.get_authorized_workflow", new_callable=AsyncMock, return_value=original),
            patch("app.services.workflow_service.get_workflow", new_callable=AsyncMock, return_value={"name": "Budget Analyzer", "steps": [], "description": None}),
            patch("app.services.workflow_service.Workflow") as mock_wf_cls,
            patch("app.services.name_conflicts.next_available_name", new_callable=AsyncMock, return_value="Budget Analyzer (Copy)"),
            patch("app.services.library_service.ensure_bookmark", ensure),
        ):
            mock_wf_cls.return_value = new_wf
            mock_wf_cls.get = AsyncMock(return_value=original)

            from app.services.workflow_service import duplicate_workflow

            await duplicate_workflow(
                str(original.id), MagicMock(), user_id="user1", team_id=None,
            )

        ensure.assert_awaited_once()
        args = ensure.await_args[0]
        assert args[0] == new_wf.id
        assert args[1] == LibraryItemKind.WORKFLOW
        assert args[2] == "user1"

    async def _duplicate_in_team(self, *, source_in_team_library: bool):
        original = _make_workflow(name="Budget Analyzer", team_id="team1")
        new_wf = _make_workflow(name="Budget Analyzer (Copy)", team_id="team1")
        ensure = AsyncMock()
        in_team = AsyncMock(return_value=source_in_team_library)

        with (
            patch("app.services.workflow_service.get_authorized_workflow", new_callable=AsyncMock, return_value=original),
            patch("app.services.workflow_service.get_workflow", new_callable=AsyncMock, return_value={"name": "Budget Analyzer", "steps": [], "description": None}),
            patch("app.services.workflow_service.Workflow") as mock_wf_cls,
            patch("app.services.name_conflicts.next_available_name", new_callable=AsyncMock, return_value="Budget Analyzer (Copy)"),
            patch("app.services.library_service.in_team_library", in_team),
            patch("app.services.library_service.ensure_bookmark", ensure),
        ):
            mock_wf_cls.return_value = new_wf
            mock_wf_cls.get = AsyncMock(return_value=original)

            from app.services.workflow_service import duplicate_workflow

            await duplicate_workflow(
                str(original.id), MagicMock(), user_id="user1", team_id="team1",
            )

        from app.models.library import LibraryItemKind

        in_team.assert_awaited_once_with(original.id, LibraryItemKind.WORKFLOW, "team1")
        assert mock_wf_cls.call_args.kwargs["team_id"] == "team1"
        return ensure

    async def test_a_copy_of_an_unshared_workflow_is_bookmarked_personally(self):
        """Support ticket: "Make a copy" of a workflow that sat only in Mine
        filed the copy in the current team's library, so every teammate saw
        it in Library → Team though nobody shared it."""
        ensure = await self._duplicate_in_team(source_in_team_library=False)
        assert ensure.await_args.kwargs.get("team_id") is None

    async def test_a_copy_of_a_shared_workflow_stays_in_the_team_library(self):
        ensure = await self._duplicate_in_team(source_in_team_library=True)
        assert ensure.await_args.kwargs.get("team_id") == "team1"


class TestListWorkflows:
    def _user(self, user_id="user1", team=None):
        user = MagicMock()
        user.user_id = user_id
        user.current_team = team
        return user

    @patch("app.services.workflow_service.Workflow")
    async def test_returns_newest_first(self, mock_wf_cls):
        # Unsorted, Mongo hands back insertion order, so a capped page showed
        # the oldest workflows and hid everything created since.
        from app.services.workflow_service import list_workflows

        chain = MagicMock()
        mock_wf_cls.find.return_value = chain
        chain.sort.return_value = chain
        chain.skip.return_value = chain
        chain.limit.return_value = chain
        chain.to_list = AsyncMock(return_value=[])

        await list_workflows(self._user(), skip=20, limit=10)

        chain.sort.assert_called_once_with("-created_at", "-_id")
        chain.skip.assert_called_once_with(20)
        chain.limit.assert_called_once_with(10)

    @patch("app.services.workflow_service.Workflow")
    async def test_search_is_escaped_before_it_becomes_a_regex(self, mock_wf_cls):
        # The filter is interpolated into a $regex; an unescaped "C++ (v2)"
        # is invalid regex syntax and errors the whole listing.
        from app.services.workflow_service import list_workflows

        chain = MagicMock()
        mock_wf_cls.find.return_value = chain
        chain.sort.return_value = chain
        chain.skip.return_value = chain
        chain.limit.return_value = chain
        chain.to_list = AsyncMock(return_value=[])

        await list_workflows(self._user(), search="C++ (v2)")

        query = mock_wf_cls.find.call_args[0][0]
        assert query["name"]["$regex"] == re.escape("C++ (v2)")

    @patch("app.services.workflow_service.Workflow")
    async def test_count_matches_the_same_filter_the_page_uses(self, mock_wf_cls):
        from app.services.workflow_service import count_workflows, list_workflows

        chain = MagicMock()
        mock_wf_cls.find.return_value = chain
        chain.sort.return_value = chain
        chain.skip.return_value = chain
        chain.limit.return_value = chain
        chain.to_list = AsyncMock(return_value=[])
        chain.count = AsyncMock(return_value=412)

        user = self._user()
        await list_workflows(user, search="budget")
        list_query = mock_wf_cls.find.call_args[0][0]

        total = await count_workflows(user, search="budget")
        count_query = mock_wf_cls.find.call_args[0][0]

        assert total == 412
        assert list_query == count_query

    async def test_team_scope_without_a_team_counts_zero(self):
        from app.services.workflow_service import count_workflows

        assert await count_workflows(self._user(team=None), scope="team") == 0


class TestGetWorkflowVerified:
    """The editor hides its share callout on a verified workflow, so the
    workflow GET has to say whether it is verified."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("verified", [True, False])
    async def test_get_workflow_reports_verified(self, verified):
        from app.schemas.workflows import WorkflowResponse
        from app.services.workflow_service import get_workflow

        wf = _make_workflow()
        wf.verified = verified
        wf.output_config = {}
        wf.created_by_user_id = "user1"
        with patch("app.services.workflow_service.Workflow") as MockWF:
            MockWF.get = AsyncMock(return_value=wf)
            result = await get_workflow(str(wf.id))

        assert result["verified"] is verified
        assert WorkflowResponse(**result).verified is verified


class TestGetWorkflowStatus:
    @patch("app.services.workflow_service.Workflow")
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_returns_status_dict(self, mock_wr_cls, mock_wf_cls):
        from app.services.workflow_service import get_workflow_status

        wr = _make_result(session_id="sess1", status="completed")
        mock_wr_cls.find_one = AsyncMock(return_value=wr)
        # get_workflow_status now resolves a workflow_name via Workflow.get();
        # without this mock the call would hit uninitialized Beanie.
        mock_wf = MagicMock()
        mock_wf.name = "Test workflow"
        mock_wf_cls.get = AsyncMock(return_value=mock_wf)

        result = await get_workflow_status("sess1")
        assert result["status"] == "completed"
        assert result["num_steps_completed"] == 3
        assert result["final_output"] == {"output": "done"}
        assert result["workflow_name"] == "Test workflow"

    @patch("app.services.workflow_service.WorkflowResult")
    async def test_returns_none_for_missing(self, mock_wr_cls):
        from app.services.workflow_service import get_workflow_status

        mock_wr_cls.find_one = AsyncMock(return_value=None)
        result = await get_workflow_status("nonexistent")
        assert result is None


# ---------------------------------------------------------------------------
# Batch status
# ---------------------------------------------------------------------------

class TestGetBatchStatus:
    @patch("app.services.workflow_service.Workflow")
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_aggregates_batch(self, mock_wr_cls, mock_wf_cls):
        from app.services.workflow_service import get_batch_status

        wf_id = _fake_oid()
        results = [
            _make_result("s1", "completed", workflow_id=wf_id),
            _make_result("s2", "completed", workflow_id=wf_id),
            _make_result("s3", "error", workflow_id=wf_id),
        ]
        results[2].document_title = "doc3.pdf"

        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=results)
        mock_wr_cls.find.return_value = mock_find

        result = await get_batch_status("batch1")
        assert result is not None
        assert result["total"] == 3
        assert result["completed"] == 2
        assert result["failed"] == 1
        assert result["status"] == "completed"  # completed+failed == total
        assert len(result["items"]) == 3

    @patch("app.services.workflow_service.WorkflowResult")
    async def test_empty_batch(self, mock_wr_cls):
        from app.services.workflow_service import get_batch_status

        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=[])
        mock_wr_cls.find.return_value = mock_find

        result = await get_batch_status("nonexistent")
        assert result is None

    @patch("app.services.workflow_service.Workflow")
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_all_running(self, mock_wr_cls, mock_wf_cls):
        from app.services.workflow_service import get_batch_status

        wf_id = _fake_oid()
        results = [
            _make_result("s1", "running", workflow_id=wf_id),
            _make_result("s2", "queued", workflow_id=wf_id),
        ]
        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=results)
        mock_wr_cls.find.return_value = mock_find

        result = await get_batch_status("batch2")
        assert result["status"] == "running"

    @patch("app.services.workflow_service.Workflow")
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_all_failed(self, mock_wr_cls, mock_wf_cls):
        from app.services.workflow_service import get_batch_status

        wf_id = _fake_oid()
        results = [
            _make_result("s1", "error", workflow_id=wf_id),
            _make_result("s2", "failed", workflow_id=wf_id),
        ]
        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=results)
        mock_wr_cls.find.return_value = mock_find

        result = await get_batch_status("batch3")
        assert result["status"] == "failed"

    @patch("app.services.workflow_service.Workflow")
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_canceled_batch(self, mock_wr_cls, mock_wf_cls):
        # A stopped batch: one run finished before the stop landed, the other was
        # canceled. Overall status must be terminal ("canceled") so the poller
        # stops — not "running", which would spin forever.
        from app.services.workflow_service import get_batch_status

        wf_id = _fake_oid()
        results = [
            _make_result("s1", "completed", workflow_id=wf_id),
            _make_result("s2", "canceled", workflow_id=wf_id),
        ]
        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=results)
        mock_wr_cls.find.return_value = mock_find

        result = await get_batch_status("batch4")
        assert result["status"] == "canceled"


# ---------------------------------------------------------------------------
# Batch cancellation
# ---------------------------------------------------------------------------

class TestCancelBatch:
    @patch("app.services.workflow_service.get_authorized_workflow", new_callable=AsyncMock)
    @patch("app.services.workflow_service._cancel_result", new_callable=AsyncMock)
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_cancels_only_unfinished_runs(self, mock_wr_cls, mock_cancel, mock_auth):
        from app.services.workflow_service import cancel_batch

        wf_id = _fake_oid()
        running = _make_result("s1", "running", workflow_id=wf_id)
        queued = _make_result("s2", "queued", workflow_id=wf_id)
        done = _make_result("s3", "completed", workflow_id=wf_id)
        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=[running, queued, done])
        mock_wr_cls.find.return_value = mock_find
        mock_auth.return_value = _make_workflow()

        result = await cancel_batch("batch1", user=MagicMock())

        assert result == {"batch_id": "batch1", "status": "canceled", "canceled": 2}
        # The already-completed run is left untouched.
        assert mock_cancel.await_count == 2
        canceled_sessions = {c.args[0].session_id for c in mock_cancel.await_args_list}
        assert canceled_sessions == {"s1", "s2"}

    @patch("app.services.workflow_service.WorkflowResult")
    async def test_unknown_batch_returns_none(self, mock_wr_cls):
        from app.services.workflow_service import cancel_batch

        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=[])
        mock_wr_cls.find.return_value = mock_find

        result = await cancel_batch("nope", user=MagicMock())
        assert result is None

    @patch("app.services.workflow_service.get_authorized_workflow", new_callable=AsyncMock)
    @patch("app.services.workflow_service._cancel_result", new_callable=AsyncMock)
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_unauthorized_returns_none(self, mock_wr_cls, mock_cancel, mock_auth):
        from app.services.workflow_service import cancel_batch

        results = [_make_result("s1", "running", workflow_id=_fake_oid())]
        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=results)
        mock_wr_cls.find.return_value = mock_find
        mock_auth.return_value = None  # user not authorized for the workflow

        result = await cancel_batch("batch1", user=MagicMock())
        assert result is None
        mock_cancel.assert_not_awaited()


# ---------------------------------------------------------------------------
# Step reordering
# ---------------------------------------------------------------------------

class TestReorderSteps:
    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_valid_reorder(self, mock_auth):
        from app.services.workflow_service import reorder_steps

        s1, s2, s3 = _fake_oid(), _fake_oid(), _fake_oid()
        wf = _make_workflow(steps=[s1, s2, s3])
        mock_auth.return_value = wf

        user = _make_user()
        result = await reorder_steps(str(wf.id), [str(s3), str(s1), str(s2)], user)
        assert result is True
        assert wf.steps == [s3, s1, s2]
        wf.save.assert_awaited_once()

    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_invalid_step_ids(self, mock_auth):
        from app.services.workflow_service import reorder_steps

        s1, s2 = _fake_oid(), _fake_oid()
        wf = _make_workflow(steps=[s1, s2])
        mock_auth.return_value = wf

        user = _make_user()
        result = await reorder_steps(str(wf.id), [str(s1), str(_fake_oid())], user)
        assert result is False

    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_unauthorized(self, mock_auth):
        from app.services.workflow_service import reorder_steps

        mock_auth.return_value = None
        user = _make_user()
        result = await reorder_steps("wf-id", ["s1"], user)
        assert result is False


# ---------------------------------------------------------------------------
# Validation plan
# ---------------------------------------------------------------------------

class TestValidationPlan:
    @patch("app.services.workflow_service.get_workflow", new_callable=AsyncMock)
    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_get_plan(self, mock_auth, mock_get_wf):
        from app.services.workflow_service import get_validation_plan

        wf = _make_workflow()
        wf.validation_plan = [{"id": "c1", "name": "Check 1", "category": "completeness"}]
        mock_auth.return_value = wf
        mock_get_wf.return_value = {"steps": [], "output_config": {}}

        result = await get_validation_plan(str(wf.id), _make_user())
        assert len(result["checks"]) == 1
        assert result["checks"][0]["name"] == "Check 1"
        assert result["plan_stale"] is False

    @patch("app.services.workflow_service.get_workflow", new_callable=AsyncMock)
    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_update_plan(self, mock_auth, mock_get_wf):
        from app.services.workflow_service import update_validation_plan

        wf = _make_workflow()
        mock_auth.return_value = wf
        mock_get_wf.return_value = {"steps": [], "output_config": {}}

        new_checks = [{"id": "c1", "name": "New Check", "category": "accuracy"}]
        result = await update_validation_plan(str(wf.id), new_checks, _make_user())
        assert wf.validation_plan == new_checks
        assert wf.validation_plan_definition_hash is not None
        assert wf.validation_plan_updated_at is not None
        wf.save.assert_awaited_once()

    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_get_plan_unauthorized(self, mock_auth):
        from app.services.workflow_service import get_validation_plan

        mock_auth.return_value = None
        with pytest.raises(ValueError):
            await get_validation_plan("wf-id", _make_user())


# ---------------------------------------------------------------------------
# Validation inputs
# ---------------------------------------------------------------------------

class TestValidationInputs:
    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_get_inputs(self, mock_auth):
        from app.services.workflow_service import get_validation_inputs

        wf = _make_workflow()
        wf.validation_inputs = [{"id": "i1", "type": "document", "document_uuid": "d1"}]
        mock_auth.return_value = wf

        result = await get_validation_inputs(str(wf.id), _make_user())
        assert len(result) == 1

    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_update_inputs(self, mock_auth):
        from app.services.workflow_service import update_validation_inputs

        wf = _make_workflow()
        mock_auth.return_value = wf

        new_inputs = [{"id": "i1", "type": "text", "text": "sample"}]
        result = await update_validation_inputs(str(wf.id), new_inputs, _make_user())
        assert wf.validation_inputs == new_inputs
        wf.save.assert_awaited_once()


# ---------------------------------------------------------------------------
# Expected outputs
# ---------------------------------------------------------------------------

class TestExpectedOutputs:
    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_get_expected_outputs(self, mock_auth):
        from app.services.workflow_service import get_expected_outputs

        wf = _make_workflow()
        wf.validation_inputs = [
            {"id": "i1", "type": "text", "text": "sample"},
            {"id": "e1", "type": "expected_output", "session_id": "s1", "output_text": "expected"},
        ]
        mock_auth.return_value = wf

        result = await get_expected_outputs(str(wf.id), _make_user())
        assert len(result) == 1
        assert result[0]["type"] == "expected_output"

    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_delete_expected_output(self, mock_auth):
        from app.services.workflow_service import delete_expected_output

        wf = _make_workflow()
        wf.validation_inputs = [
            {"id": "e1", "type": "expected_output"},
            {"id": "e2", "type": "expected_output"},
        ]
        mock_auth.return_value = wf

        result = await delete_expected_output(str(wf.id), "e1", _make_user())
        assert result is True
        assert len(wf.validation_inputs) == 1
        assert wf.validation_inputs[0]["id"] == "e2"

    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_delete_nonexistent_expected_output(self, mock_auth):
        from app.services.workflow_service import delete_expected_output

        wf = _make_workflow()
        wf.validation_inputs = [{"id": "e1", "type": "expected_output"}]
        mock_auth.return_value = wf

        result = await delete_expected_output(str(wf.id), "nonexistent", _make_user())
        assert result is False


# ---------------------------------------------------------------------------
# _merge_multi_run_checks
# ---------------------------------------------------------------------------

class TestMergeMultiRunChecks:
    def test_single_run(self):
        from app.services.workflow_service import _merge_multi_run_checks

        plan = [{"id": "c1", "name": "Check 1"}]
        checks = [[{"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok"}]]
        result = _merge_multi_run_checks(plan, checks)
        assert len(result) == 1
        assert result[0]["status"] == "PASS"
        assert result[0]["consistency"] == 1.0

    def test_consistent_multi_run(self):
        from app.services.workflow_service import _merge_multi_run_checks

        plan = [{"id": "c1", "name": "Check 1"}]
        checks = [
            [{"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok"}],
            [{"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "good"}],
            [{"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "fine"}],
        ]
        result = _merge_multi_run_checks(plan, checks)
        assert result[0]["consistency"] == 1.0
        assert result[0]["status"] == "PASS"
        assert len(result[0]["run_statuses"]) == 3

    def test_inconsistent_multi_run(self):
        from app.services.workflow_service import _merge_multi_run_checks

        plan = [{"id": "c1", "name": "Check 1"}]
        checks = [
            [{"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok"}],
            [{"check_id": "c1", "name": "Check 1", "status": "FAIL", "detail": "bad"}],
            [{"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok"}],
        ]
        result = _merge_multi_run_checks(plan, checks)
        assert result[0]["status"] == "PASS"  # majority
        assert result[0]["consistency"] == pytest.approx(2 / 3)
        assert "Inconsistent" in result[0]["detail"]

    def test_empty_runs(self):
        from app.services.workflow_service import _merge_multi_run_checks
        result = _merge_multi_run_checks([], [])
        assert result == []


# ---------------------------------------------------------------------------
# _compare_outputs
# ---------------------------------------------------------------------------

class TestCompareOutputs:
    def test_dict_comparison(self):
        from app.services.workflow_service import _compare_outputs

        results = [_make_result(final_output={"Name": "Alice", "Age": "30"})]
        expected = [{"output_snapshot": {"Name": "Alice", "Age": "30"}, "label": "test"}]

        with patch("app.services.extraction_validation_service._values_match", return_value=True), \
             patch("app.services.extraction_validation_service._is_not_found", return_value=False):
            comparison = _compare_outputs(results, expected)

        assert comparison["has_expected"] is True
        assert comparison["output_accuracy"] > 0

    def test_text_comparison_exact_match(self):
        from app.services.workflow_service import _compare_outputs

        results = [_make_result(final_output="hello world")]
        expected = [{"output_snapshot": "Hello World", "label": "test"}]
        comparison = _compare_outputs(results, expected)
        assert comparison["has_expected"] is True
        assert comparison["output_accuracy"] == 1.0

    def test_text_comparison_mismatch(self):
        from app.services.workflow_service import _compare_outputs

        results = [_make_result(final_output="hello")]
        expected = [{"output_snapshot": "goodbye", "label": "test"}]
        comparison = _compare_outputs(results, expected)
        assert comparison["output_accuracy"] == 0.0

    def test_no_expected(self):
        from app.services.workflow_service import _compare_outputs

        results = [_make_result()]
        comparison = _compare_outputs(results, [])
        assert comparison["has_expected"] is False

    def test_list_comparison(self):
        from app.services.workflow_service import _compare_outputs

        results = [_make_result(final_output=["a", "b", "c"])]
        expected = [{"output_snapshot": ["a", "b", "d"], "label": "test"}]
        comparison = _compare_outputs(results, expected)
        assert comparison["has_expected"] is True
        assert 0 < comparison["output_accuracy"] < 1  # 2/3 match


# ---------------------------------------------------------------------------
# _build_result (score computation)
# ---------------------------------------------------------------------------

class TestBuildResult:
    @patch("app.services.quality_service.persist_validation_run", new_callable=AsyncMock)
    async def test_all_pass(self, mock_persist):
        from app.services.workflow_service import _build_result

        checks = [
            {"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok", "consistency": 1.0},
            {"check_id": "c2", "name": "Check 2", "status": "PASS", "detail": "ok", "consistency": 1.0},
        ]
        result = await _build_result(checks, "wf-id", {"name": "Test", "user_id": "u1"})
        assert result["grade"] == "A"
        assert result["score"] == 100.0
        assert result["check_pass_rate"] == 1.0

    @patch("app.services.quality_service.persist_validation_run", new_callable=AsyncMock)
    async def test_all_fail(self, mock_persist):
        from app.services.workflow_service import _build_result

        checks = [
            {"check_id": "c1", "name": "Check 1", "status": "FAIL", "detail": "bad", "consistency": 1.0},
        ]
        result = await _build_result(checks, "wf-id", {"name": "Test", "user_id": "u1"})
        assert result["grade"] in ("D", "F")
        assert result["check_pass_rate"] == 0.0

    @patch("app.services.quality_service.persist_validation_run", new_callable=AsyncMock)
    async def test_mixed_results(self, mock_persist):
        from app.services.workflow_service import _build_result

        checks = [
            {"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok", "consistency": 1.0},
            {"check_id": "c2", "name": "Check 2", "status": "WARN", "detail": "eh", "consistency": 1.0},
            {"check_id": "c3", "name": "Check 3", "status": "FAIL", "detail": "bad", "consistency": 1.0},
        ]
        result = await _build_result(checks, "wf-id", {"name": "Test", "user_id": "u1"})
        assert 0 < result["score"] < 100
        assert result["check_pass_rate"] == pytest.approx(0.5)  # (1.0 + 0.5 + 0.0) / 3

    @patch("app.services.quality_service.persist_validation_run", new_callable=AsyncMock)
    async def test_with_output_accuracy(self, mock_persist):
        from app.services.workflow_service import _build_result

        checks = [
            {"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok", "consistency": 1.0},
        ]
        output_comparison = {"has_expected": True, "output_accuracy": 0.8}
        result = await _build_result(
            checks, "wf-id", {"name": "Test", "user_id": "u1"},
            output_comparison=output_comparison,
        )
        # Score should be blended: 40% check + 30% consistency + 30% output accuracy
        assert result["score"] > 0

    @patch("app.services.quality_service.persist_validation_run", new_callable=AsyncMock)
    async def test_all_skip(self, mock_persist):
        from app.services.workflow_service import _build_result

        checks = [
            {"check_id": "c1", "name": "Check 1", "status": "SKIP", "detail": "skipped"},
        ]
        result = await _build_result(checks, "wf-id", {"name": "Test", "user_id": "u1"})
        assert result["grade"] == "F"
        assert result["check_pass_rate"] == 0.0

    @patch("app.services.quality_service.persist_validation_run", new_callable=AsyncMock)
    async def test_multirun_stability_uses_check_consistency_not_text(self, mock_persist):
        """A correct, check-consistent prose workflow whose wording varies
        run-to-run scores on verdict consistency, not raw text-similarity."""
        from app.services.workflow_service import _build_result

        checks = [
            {"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok", "consistency": 1.0},
            {"check_id": "c2", "name": "Check 2", "status": "PASS", "detail": "ok", "consistency": 1.0},
        ]
        # Facts identical but reworded each run -> low text similarity, but the
        # checks pass consistently every run.
        stability_data = {
            "stability_score": 0.45,
            "text_similarity": 0.45,
            "structured_field_stability": None,
        }
        result = await _build_result(
            checks, "wf-id", {"name": "Test", "user_id": "u1"},
            num_runs=3, stability_data=stability_data,
        )
        assert result["stability_basis"] == "evaluator_consistency"
        assert result["stability_score"] == 100.0
        # quality 100 * 0.6 + stability 100 * 0.4 = 100 (was ~78/C under text-sim).
        assert result["score"] == 100.0
        assert result["grade"] == "A"
        # raw text similarity is still reported for diagnostics.
        assert result["stability_detail"]["text_similarity"] == 0.45

    @patch("app.services.quality_service.persist_validation_run", new_callable=AsyncMock)
    async def test_multirun_prefers_structured_field_stability(self, mock_persist):
        from app.services.workflow_service import _build_result

        checks = [
            {"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok", "consistency": 1.0},
        ]
        stability_data = {
            "stability_score": 0.40,
            "text_similarity": 0.40,
            "structured_field_stability": 0.90,
        }
        result = await _build_result(
            checks, "wf-id", {"name": "Test", "user_id": "u1"},
            num_runs=2, stability_data=stability_data,
        )
        assert result["stability_basis"] == "structured_field_stability"
        assert result["stability_score"] == 90.0
        assert result["score"] == pytest.approx(96.0)  # 100*0.6 + 90*0.4
        assert result["grade"] == "A"

    @patch("app.services.quality_service.persist_validation_run", new_callable=AsyncMock)
    async def test_multirun_flaky_check_lowers_stability(self, mock_persist):
        """A check that flips verdict across runs lowers consistency, which now
        legitimately lowers the stability term."""
        from app.services.workflow_service import _build_result

        checks = [
            {"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok", "consistency": 1.0},
            {"check_id": "c2", "name": "Check 2", "status": "PASS", "detail": "ok", "consistency": 2 / 3},
        ]
        stability_data = {"stability_score": 0.5, "text_similarity": 0.5, "structured_field_stability": None}
        result = await _build_result(
            checks, "wf-id", {"name": "Test", "user_id": "u1"},
            num_runs=3, stability_data=stability_data,
        )
        assert result["stability_basis"] == "evaluator_consistency"
        assert result["stability_score"] == pytest.approx(83.3, abs=0.1)  # (1.0 + 0.667)/2
        assert result["grade"] == "A"  # 100*0.6 + 83.3*0.4 = 93.3

    @patch("app.services.quality_service.persist_validation_run", new_callable=AsyncMock)
    async def test_single_run_unaffected(self, mock_persist):
        """Single-run scoring is unchanged: quality only, no stability term."""
        from app.services.workflow_service import _build_result

        checks = [
            {"check_id": "c1", "name": "Check 1", "status": "PASS", "detail": "ok", "consistency": 1.0},
        ]
        result = await _build_result(checks, "wf-id", {"name": "Test", "user_id": "u1"}, num_runs=1)
        assert result["stability_basis"] is None
        assert result["score"] == 100.0
        assert result["grade"] == "A"


# ---------------------------------------------------------------------------
# _parse_json_array
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# run_workflow
# ---------------------------------------------------------------------------

def _stub_steps(mock_step_cls, names):
    """Resolve the workflow's step ids to real-looking steps.

    Runs are refused for a workflow with nothing to do, so the run path now
    reads the step docs to tell a real step from the empty "Document" trigger.
    """
    docs = []
    for step_name in names:
        step = MagicMock()
        step.name = step_name  # `name` is reserved in the MagicMock ctor
        step.tasks = ["task-id"]
        docs.append(step)
    mock_step_cls.find.return_value.to_list = AsyncMock(return_value=docs)


class TestRunWorkflow:
    @patch("app.services.workflow_service.celery_app")
    @patch("app.services.workflow_service.WorkflowResult")
    @patch("app.services.workflow_service.get_user_model_name", new_callable=AsyncMock, return_value="gpt-4o")
    @patch("app.services.workflow_service.Workflow")
    @patch("app.services.workflow_service.WorkflowStep")
    async def test_run_workflow_creates_result_and_sends_task(self, mock_step_cls, mock_wf_cls, mock_model, mock_wr_cls, mock_celery):
        from app.services.workflow_service import run_workflow

        wf = _make_workflow(steps=[_fake_oid(), _fake_oid()])
        mock_wf_cls.get = AsyncMock(return_value=wf)
        _stub_steps(mock_step_cls, ["Extract", "Summarize"])

        mock_result = MagicMock()
        mock_result.id = _fake_oid()
        mock_result.insert = AsyncMock()
        mock_wr_cls.return_value = mock_result

        session_id = await run_workflow(
            str(wf.id), ["doc-uuid-1"], "user1",
        )

        assert isinstance(session_id, str)
        assert len(session_id) == 8
        mock_result.insert.assert_awaited_once()
        mock_celery.send_task.assert_called_once()
        call_kwargs = mock_celery.send_task.call_args[1]
        assert call_kwargs["queue"] == "workflows"
        assert call_kwargs["kwargs"]["model"] == "gpt-4o"

    @patch("app.services.workflow_service.Workflow")
    async def test_run_workflow_not_found(self, mock_wf_cls):
        from app.services.workflow_service import run_workflow

        mock_wf_cls.get = AsyncMock(return_value=None)

        with pytest.raises(ValueError, match="not found"):
            await run_workflow(str(_fake_oid()), ["doc1"], "user1")


# ---------------------------------------------------------------------------
# run_workflow_batch
# ---------------------------------------------------------------------------

class TestRunWorkflowBatch:
    @patch("app.services.workflow_service.celery_app")
    @patch("app.services.workflow_service.WorkflowResult")
    @patch("app.services.workflow_service.get_user_model_name", new_callable=AsyncMock, return_value="gpt-4o")
    @patch("app.services.workflow_service.Workflow")
    @patch("app.services.workflow_service.WorkflowStep")
    async def test_batch_creates_one_result_per_doc(self, mock_step_cls, mock_wf_cls, mock_model, mock_wr_cls, mock_celery):
        from app.services.workflow_service import run_workflow_batch

        wf = _make_workflow(steps=[_fake_oid()])
        mock_wf_cls.get = AsyncMock(return_value=wf)
        _stub_steps(mock_step_cls, ["Summarize"])

        mock_result = MagicMock()
        mock_result.id = _fake_oid()
        mock_result.insert = AsyncMock()
        mock_wr_cls.return_value = mock_result

        # SmartDocument is imported inside the function body
        mock_doc = MagicMock()
        mock_doc.title = "Test Doc"
        with patch("app.services.workflow_service.SmartDocument") as mock_doc_cls:
            mock_doc_cls.find_one = AsyncMock(return_value=mock_doc)
            batch_id = await run_workflow_batch(
                str(wf.id), ["doc1", "doc2", "doc3"], "user1",
            )

        assert isinstance(batch_id, str)
        assert len(batch_id) == 8
        # One Celery task per document
        assert mock_celery.send_task.call_count == 3
        # One WorkflowResult inserted per document
        assert mock_result.insert.await_count == 3


# ---------------------------------------------------------------------------
# test_step
# ---------------------------------------------------------------------------

class TestTestStep:
    @patch("app.services.workflow_service.celery_app")
    @patch("app.services.workflow_service.get_user_model_name", new_callable=AsyncMock, return_value="gpt-4o")
    async def test_returns_celery_task_id(self, mock_model, mock_celery):
        from app.services.workflow_service import test_step

        mock_celery_result = MagicMock()
        mock_celery_result.id = "celery-task-123"
        mock_celery.send_task.return_value = mock_celery_result

        task_id = await test_step(
            task_name="Prompt",
            task_data={"prompt": "Summarize"},
            document_uuids=["doc1"],
            user_id="user1",
        )

        assert task_id == "celery-task-123"
        mock_celery.send_task.assert_called_once()
        call_kwargs = mock_celery.send_task.call_args[1]
        assert call_kwargs["kwargs"]["task_name"] == "Prompt"

    @patch("app.services.workflow_service.SearchSetItem")
    @patch("app.services.workflow_service.celery_app")
    @patch("app.services.workflow_service.get_user_model_name", new_callable=AsyncMock, return_value="gpt-4o")
    async def test_extraction_resolves_search_set(self, mock_model, mock_celery, mock_ssi_cls):
        from app.services.workflow_service import test_step

        mock_item1 = MagicMock()
        mock_item1.searchphrase = "Name"
        mock_item2 = MagicMock()
        mock_item2.searchphrase = "Date"

        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=[mock_item1, mock_item2])
        mock_ssi_cls.find.return_value = mock_find

        mock_celery_result = MagicMock()
        mock_celery_result.id = "task-id"
        mock_celery.send_task.return_value = mock_celery_result

        task_id = await test_step(
            task_name="Extraction",
            task_data={"search_set_uuid": "ss-123"},
            document_uuids=["doc1"],
            user_id="user1",
        )

        assert task_id == "task-id"
        call_kwargs = mock_celery.send_task.call_args[1]["kwargs"]
        assert set(call_kwargs["task_data"]["keys"]) == {"Name", "Date"}


# ---------------------------------------------------------------------------
# get_test_status
# ---------------------------------------------------------------------------

class TestGetTestStatus:
    @patch("app.services.workflow_service.AsyncResult")
    def test_completed(self, mock_async_result_cls):
        from app.services.workflow_service import get_test_status

        mock_result = MagicMock()
        mock_result.ready.return_value = True
        mock_result.result = {"output": "test result"}
        mock_async_result_cls.return_value = mock_result

        status = get_test_status("task-123")
        assert status["status"] == "completed"
        assert status["result"]["output"] == "test result"

    @patch("app.services.workflow_service.AsyncResult")
    def test_pending(self, mock_async_result_cls):
        from app.services.workflow_service import get_test_status

        mock_result = MagicMock()
        mock_result.ready.return_value = False
        mock_result.state = "PENDING"
        mock_async_result_cls.return_value = mock_result

        status = get_test_status("task-123")
        assert status["status"] == "PENDING"

    @patch("app.services.workflow_service.AsyncResult")
    def test_step_failure_returned_by_task_reports_failed_with_clean_message(self, mock_async_result_cls):
        """A deterministic step failure is *returned* (not raised) by the test
        task; the poll must surface it as failed with the step's message and
        keep the step output for diagnostics."""
        from app.services.workflow_service import get_test_status

        mock_result = MagicMock()
        mock_result.ready.return_value = True
        mock_result.successful.return_value = True
        mock_result.result = {
            "step_test_failed": True,
            "error": "APINode step failed: Blocked URL: nope",
            "output": {"error": "Blocked URL: nope", "output": "--- Request sent ---"},
        }
        mock_async_result_cls.return_value = mock_result

        status = get_test_status("task-123")
        assert status["status"] == "failed"
        assert status["error"] == "APINode step failed: Blocked URL: nope"
        assert status["output"]["output"] == "--- Request sent ---"


    @patch("app.services.workflow_service.AsyncResult")
    def test_completed_with_step_warning_hands_it_through(self, mock_async_result_cls):
        from app.services.workflow_service import get_test_status

        mock_result = MagicMock()
        mock_result.ready.return_value = True
        mock_result.successful.return_value = True
        mock_result.result = {
            "step_test_warning": "1 field not found in the input and marked [Not provided: <field>] in the form: cap",
            "output": "Rate: 47%\nCap: [Not provided: cap]",
        }
        mock_async_result_cls.return_value = mock_result

        status = get_test_status("task-123")
        assert status["status"] == "completed"
        assert status["result"] == "Rate: 47%\nCap: [Not provided: cap]"
        assert status["warning"].startswith("1 field not found")

    @patch("app.services.workflow_service.AsyncResult")
    def test_completed_hands_through_where_values_came_from(self, mock_async_result_cls):
        from app.services.workflow_service import get_test_status

        report = [{"name": "rate", "status": "supported", "document_uuid": "d1", "page": 2, "quote": "Rate 47%"}]
        sources = [{"amount": {"quote": "Amount: $1,240.00", "document_uuid": "d2", "support": "supported"}}]
        mock_result = MagicMock()
        mock_result.ready.return_value = True
        mock_result.successful.return_value = True
        mock_result.result = {
            "output": "Rate: 47%", "fill_report": report,
            "field_sources": sources, "field_values": {"amount": "$1,240.00"},
        }
        mock_async_result_cls.return_value = mock_result

        status = get_test_status("task-123")
        assert status == {
            "status": "completed", "result": "Rate: 47%", "fill_report": report,
            "field_sources": sources, "field_values": {"amount": "$1,240.00"},
        }

    @patch("app.services.workflow_service.AsyncResult")
    def test_an_output_that_is_itself_a_dict_is_not_unwrapped(self, mock_async_result_cls):
        """Only the test task's wrapper carries "output" beside these keys; an
        extracted entity with a field_sources-like key stays the result."""
        from app.services.workflow_service import get_test_status

        mock_result = MagicMock()
        mock_result.ready.return_value = True
        mock_result.successful.return_value = True
        mock_result.result = {"fill_report": "yes", "award": "L24AC00293-00"}
        mock_async_result_cls.return_value = mock_result

        status = get_test_status("task-123")
        assert status == {"status": "completed", "result": {"fill_report": "yes", "award": "L24AC00293-00"}}


# ---------------------------------------------------------------------------
# save_expected_output
# ---------------------------------------------------------------------------

class TestSaveExpectedOutput:
    @patch("app.services.workflow_service.WorkflowResult")
    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_saves_expected_output(self, mock_auth, mock_wr_cls):
        from app.services.workflow_service import save_expected_output

        wf = _make_workflow()
        wf.validation_inputs = []
        mock_auth.return_value = wf

        mock_wr = MagicMock()
        mock_wr.final_output = {"output": "expected result"}
        mock_wr.steps_output = {"step1": {"output": "step data"}}
        mock_wr_cls.find_one = AsyncMock(return_value=mock_wr)

        result = await save_expected_output(str(wf.id), "sess1", _make_user(), label="test")

        assert result["type"] == "expected_output"
        assert result["session_id"] == "sess1"
        assert result["label"] == "test"
        assert len(wf.validation_inputs) == 1
        wf.save.assert_awaited_once()

    @patch("app.services.workflow_service.WorkflowResult")
    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_replaces_existing_for_same_session(self, mock_auth, mock_wr_cls):
        from app.services.workflow_service import save_expected_output

        wf = _make_workflow()
        wf.validation_inputs = [
            {"id": "old", "type": "expected_output", "session_id": "sess1"},
            {"id": "keep", "type": "text", "text": "sample"},
        ]
        mock_auth.return_value = wf

        mock_wr = MagicMock()
        mock_wr.final_output = "new output"
        mock_wr.steps_output = {}
        mock_wr_cls.find_one = AsyncMock(return_value=mock_wr)

        await save_expected_output(str(wf.id), "sess1", _make_user())

        # Old expected_output for sess1 replaced, text input kept
        assert len(wf.validation_inputs) == 2
        types = [i["type"] for i in wf.validation_inputs]
        assert "text" in types
        assert "expected_output" in types

    @patch("app.services.workflow_service.WorkflowResult")
    @patch("app.services.workflow_service.get_authorized_workflow")
    async def test_not_found_raises(self, mock_auth, mock_wr_cls):
        from app.services.workflow_service import save_expected_output

        wf = _make_workflow()
        mock_auth.return_value = wf
        mock_wr_cls.find_one = AsyncMock(return_value=None)

        with pytest.raises(ValueError, match="not found"):
            await save_expected_output(str(wf.id), "nonexistent", _make_user())


# ---------------------------------------------------------------------------
# _parse_json_array
# ---------------------------------------------------------------------------

class TestParseJsonArray:
    def test_plain_array(self):
        from app.services.workflow_service import _parse_json_array
        result = _parse_json_array('[{"name": "check1"}]')
        assert result == [{"name": "check1"}]

    def test_code_block(self):
        from app.services.workflow_service import _parse_json_array
        result = _parse_json_array('```json\n[{"name": "check1"}]\n```')
        assert result == [{"name": "check1"}]

    def test_embedded_in_text(self):
        from app.services.workflow_service import _parse_json_array
        result = _parse_json_array('Here are the checks:\n[{"name": "check1"}]\nDone.')
        assert result == [{"name": "check1"}]

    def test_invalid_json(self):
        from app.services.workflow_service import _parse_json_array
        result = _parse_json_array("not json")
        assert result is None

    def test_object_not_array(self):
        from app.services.workflow_service import _parse_json_array
        result = _parse_json_array('{"name": "not an array"}')
        assert result is None

    def test_empty_array(self):
        from app.services.workflow_service import _parse_json_array
        result = _parse_json_array("[]")
        assert result == []


class TestResolveRunSourceText:
    """_resolve_run_source_text must turn a run's doc UUIDs into the real
    SmartDocument.raw_text (the judge's missing ground truth), not leave the
    judge looking at UUID 'hash strings'."""

    @patch("app.services.workflow_service.SmartDocument")
    async def test_resolves_doc_uuids_to_raw_text(self, mock_doc_cls):
        from app.services.workflow_service import _resolve_run_source_text
        doc1 = MagicMock(raw_text="BLM award total $96,673.48")
        doc2 = MagicMock(raw_text="second doc text")
        mock_doc_cls.find_one = AsyncMock(side_effect=[doc1, doc2])
        result = MagicMock()
        result.input_context = {"doc_uuids": ["u1", "u2"]}
        result.retrieved_sources = []
        out = await _resolve_run_source_text(result)
        assert "BLM award total $96,673.48" in out
        assert "second doc text" in out

    @patch("app.services.workflow_service.SmartDocument")
    async def test_skips_docs_without_raw_text(self, mock_doc_cls):
        from app.services.workflow_service import _resolve_run_source_text
        empty = MagicMock(raw_text="")
        good = MagicMock(raw_text="real text")
        mock_doc_cls.find_one = AsyncMock(side_effect=[empty, good])
        result = MagicMock()
        result.input_context = {"doc_uuids": ["u1", "u2"]}
        result.retrieved_sources = []
        out = await _resolve_run_source_text(result)
        assert out == "real text"

    @patch("app.services.workflow_service.SmartDocument")
    async def test_includes_kb_retrieved_sources(self, mock_doc_cls):
        from app.services.workflow_service import _resolve_run_source_text
        mock_doc_cls.find_one = AsyncMock(return_value=None)
        result = MagicMock()
        result.input_context = {"doc_uuids": []}
        result.retrieved_sources = [{"content_preview": "2 CFR 200 chunk"}]
        out = await _resolve_run_source_text(result)
        assert "2 CFR 200 chunk" in out

    async def test_empty_when_no_sources(self):
        from app.services.workflow_service import _resolve_run_source_text
        result = MagicMock()
        result.input_context = {}
        result.retrieved_sources = []
        out = await _resolve_run_source_text(result)
        assert out == ""


class TestFormatValidationReport:
    """_format_validation_report renders a downloadable report from a run
    snapshot (pure function — no I/O)."""

    def _snapshot(self):
        return {
            "grade": "D",
            "summary": "4/6 checks passed, 0 warnings, 2 failures",
            "num_runs": 3,
            "num_checks": 2,
            "stability_score": 56.0,
            "checks": [
                {"check_id": "c1", "name": "Sections present", "status": "PASS", "detail": "All present", "run_statuses": ["PASS", "PASS", "PASS"]},
                {"check_id": "c2", "name": "Monetary fidelity", "status": "FAIL", "detail": "FAIN mismatch", "run_statuses": ["FAIL", "WARN", "FAIL"]},
            ],
        }

    def _plan(self):
        return [
            {"id": "c1", "name": "Sections present", "category": "completeness"},
            {"id": "c2", "name": "Monetary fidelity", "category": "accuracy"},
        ]

    def _call(self, fmt):
        from app.services.workflow_service import _format_validation_report
        return _format_validation_report(
            workflow_name="Award Compliance", workflow_id="wf123",
            plan=self._plan(), snapshot=self._snapshot(),
            grade="D", score=64.0, checks_passed=4, checks_failed=2,
            generated_at="2026-06-05T00:00:00+00:00", fmt=fmt,
        )

    def test_markdown_report(self):
        filename, content, media = self._call("md")
        assert filename == "award-compliance-validation-report.md"
        assert media.startswith("text/markdown")
        assert "# Validation Report — Award Compliance" in content
        assert "**Grade:** D (score 64/100)" in content
        assert "[PASS] Sections present" in content
        assert "[FAIL] Monetary fidelity" in content
        assert "FAIN mismatch" in content
        assert "_completeness_" in content and "_accuracy_" in content
        assert "Per-run:" in content

    def test_json_report(self):
        import json
        filename, content, media = self._call("json")
        assert filename == "award-compliance-validation-report.json"
        assert media == "application/json"
        data = json.loads(content)
        assert data["grade"] == "D" and data["score"] == 64.0
        assert data["checks_passed"] == 4 and data["checks_failed"] == 2
        assert len(data["checks"]) == 2
        assert data["checks"][1]["status"] == "FAIL"
        assert data["checks"][0]["category"] == "completeness"

    def test_empty_checks_markdown(self):
        from app.services.workflow_service import _format_validation_report
        _, content, _ = _format_validation_report(
            workflow_name="WF", workflow_id="x", plan=[], snapshot={"checks": []},
            grade="F", score=0.0, checks_passed=0, checks_failed=0,
            generated_at="", fmt="md",
        )
        assert "_No check results recorded._" in content

    def test_slugify_filename(self):
        from app.services.workflow_service import _slugify_filename
        assert _slugify_filename("Award Compliance & Financial!") == "award-compliance-financial"
        assert _slugify_filename("") == "workflow"
        assert _slugify_filename("   ") == "workflow"


# ---------------------------------------------------------------------------
# Stopping a batch must actually stop it
# ---------------------------------------------------------------------------

class TestBatchStopIsReal:
    """The STOP button's whole job is to halt spend already under way."""

    @patch("app.services.workflow_service.celery_app")
    @patch("app.services.workflow_service.SmartDocument")
    @patch("app.services.workflow_service.get_user_model_name", new_callable=AsyncMock)
    @patch("app.services.workflow_service.workflow_has_executable_steps",
           new_callable=AsyncMock)
    @patch("app.services.workflow_service.WorkflowResult")
    @patch("app.services.workflow_service.Workflow")
    async def test_batch_runs_carry_a_revocable_task_id(
        self, mock_wf_cls, mock_wr_cls, mock_steps, mock_model, mock_doc, mock_celery,
    ):
        """Without a persisted celery_task_id there is nothing to revoke, and
        revocation is the only thing that interrupts a step already in flight —
        the engine's cooperative check only runs *between* steps, so a one-step
        batch run past that point would finish its LLM call regardless of STOP.
        """
        from app.services.workflow_service import run_workflow_batch

        wf = _make_workflow()
        mock_wf_cls.get = AsyncMock(return_value=wf)
        mock_steps.return_value = True
        mock_model.return_value = "test-model"
        mock_doc.find_one = AsyncMock(return_value=None)

        created = []

        def capture(**kwargs):
            row = MagicMock(**kwargs)
            row.id = _fake_oid()
            row.insert = AsyncMock()
            created.append(kwargs)
            return row

        mock_wr_cls.side_effect = capture

        await run_workflow_batch(str(_fake_oid()), ["doc-a", "doc-b"], user_id="u1")

        assert len(created) == 2
        for kwargs in created:
            assert kwargs.get("celery_task_id"), (
                "batch run persisted no task id, so _cancel_result has nothing "
                "to revoke"
            )

        # ...and the id it stored is the id the task actually runs under.
        sent = [c.kwargs for c in mock_celery.send_task.call_args_list]
        assert len(sent) == 2
        stored = [k["celery_task_id"] for k in created]
        assert [s["task_id"] for s in sent] == stored

    @patch("app.services.workflow_service.get_authorized_workflow", new_callable=AsyncMock)
    @patch("app.services.workflow_service._expire_approvals_for", new_callable=AsyncMock)
    @patch("app.services.workflow_service._cancel_result", new_callable=AsyncMock)
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_a_run_waiting_on_approval_is_cancelled_and_its_review_closed(
        self, mock_wr_cls, mock_cancel, mock_expire, mock_auth,
    ):
        """pending_approval is not terminal, so the run is canceled — but its
        ApprovalRequest stayed pending in the reviewer's inbox, and approving it
        restarted a run the user had explicitly stopped.
        """
        from app.services.workflow_service import cancel_batch

        wf_id = _fake_oid()
        waiting = _make_result("s1", "pending_approval", workflow_id=wf_id)
        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=[waiting])
        mock_wr_cls.find.return_value = mock_find
        mock_auth.return_value = _make_workflow()

        result = await cancel_batch("batch1", user=MagicMock())

        assert result["canceled"] == 1
        mock_expire.assert_awaited_once()
        assert list(mock_expire.await_args.args[0]) == [waiting.id]

    @patch("app.services.workflow_service.get_authorized_workflow", new_callable=AsyncMock)
    @patch("app.services.workflow_service._expire_approvals_for", new_callable=AsyncMock)
    @patch("app.services.workflow_service._cancel_result", new_callable=AsyncMock)
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_nothing_to_cancel_closes_no_reviews(
        self, mock_wr_cls, mock_cancel, mock_expire, mock_auth,
    ):
        from app.services.workflow_service import cancel_batch

        wf_id = _fake_oid()
        done = _make_result("s1", "completed", workflow_id=wf_id)
        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=[done])
        mock_wr_cls.find.return_value = mock_find
        mock_auth.return_value = _make_workflow()

        result = await cancel_batch("batch1", user=MagicMock())

        assert result["canceled"] == 0
        assert list(mock_expire.await_args.args[0]) == []


class TestCancelIsAtomic:
    @patch("app.services.workflow_service.celery_app")
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_a_run_that_finished_mid_loop_is_left_alone(
        self, mock_wr_cls, mock_celery,
    ):
        """cancel_batch loops serially with a DB write, a Celery call and an
        activity write per run, so the snapshot it holds goes stale. Beanie's
        save() would $set every field of that stale copy back — discarding a
        final_output the user already paid for, and resetting
        approval_request_id so the ApprovalRequest is orphaned.
        """
        from app.services.workflow_service import _cancel_result

        result = _make_result("s1", "running")
        result.celery_task_id = "task-1"
        coll = MagicMock()
        # The guarded update matches nothing: the run reached a terminal state
        # between the read and the write.
        coll.update_one = AsyncMock(return_value=MagicMock(matched_count=0))
        mock_wr_cls.get_motor_collection.return_value = coll

        await _cancel_result(result)

        # Nothing overwritten, and no revoke aimed at a task that already ended.
        assert result.status == "running"
        mock_celery.control.revoke.assert_not_called()
        query = coll.update_one.await_args.args[0]
        assert query["status"]["$nin"], "the update was not guarded on status"


class TestCancelClearsTheReviewMarker:
    @patch("app.services.workflow_service.celery_app")
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_cancelling_drops_the_pending_review_marker(
        self, mock_wr_cls, mock_celery,
    ):
        """meta_summary.pending_review_uuid exempts a row from the stale reaper
        and drives every "awaiting approval" affordance. Cancelling rewrites the
        activity without touching meta_summary, so the marker outlived the run:
        the row stayed reaper-exempt for good and kept offering a review for a
        run that had stopped.
        """
        from app.models.activity import ActivityStatus
        from app.services import workflow_service

        result = _make_result("s1", "running")
        result.celery_task_id = None
        coll = MagicMock()
        coll.update_one = AsyncMock(return_value=MagicMock(matched_count=1))
        mock_wr_cls.get_motor_collection.return_value = coll

        act = MagicMock()
        act.is_running = True
        act.meta_summary = {"pending_review_uuid": "rev-1", "kept": "yes"}
        act.save = AsyncMock()

        with patch("app.models.activity.ActivityEvent") as MockAct:
            MockAct.find_one = AsyncMock(return_value=act)
            await workflow_service._cancel_result(result)

        assert act.status == ActivityStatus.CANCELED.value
        assert "pending_review_uuid" not in act.meta_summary, (
            "the marker survived cancellation, so the row stays reaper-exempt "
            "and keeps offering a review"
        )
        # Only the marker is dropped; the rest of meta_summary is untouched.
        assert act.meta_summary["kept"] == "yes"
        act.save.assert_awaited_once()


class TestBatchStatusReportsCancelled:
    @patch("app.services.workflow_service.WorkflowResult")
    async def test_the_stopped_count_is_returned(self, mock_wr_cls):
        """The count was computed to decide the overall status and then dropped,
        so the card could say "3 of 20 completed" with no way to tell which of
        the other 17 had actually run before the stop and which never started.
        """
        from app.services.workflow_service import get_batch_status

        results = [
            _make_result("s1", "completed"),
            _make_result("s2", "canceled"),
            _make_result("s3", "canceled"),
            _make_result("s4", "queued"),
        ]
        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=results)
        mock_wr_cls.find.return_value = mock_find

        status = await get_batch_status("b1")

        assert status["canceled"] == 2
        assert status["completed"] == 1
        assert status["total"] == 4
        # Per-item status was always carried; it is what the row renders from.
        assert [i["status"] for i in status["items"]] == [
            "completed", "canceled", "canceled", "queued",
        ]


# ---------------------------------------------------------------------------
# annotate_missing_fixed_documents — the Input tab's "Deleted from Files" flag
# ---------------------------------------------------------------------------

class TestAnnotateMissingFixedDocuments:
    @pytest.mark.asyncio
    async def test_marks_absent_documents_and_clears_stale_flags(self):
        from unittest.mock import AsyncMock, patch

        from app.services.workflow_service import annotate_missing_fixed_documents

        cfg = {
            "trigger_type": "manual",
            "fixed_documents": [
                {"uuid": "a", "title": "Present.pdf", "missing": True},  # stale flag from an old save
                {"uuid": "b", "title": "Gone.pdf"},
                "c",
            ],
        }
        with patch(
            "app.services.workflow_service._existing_document_uuids",
            new=AsyncMock(return_value={"a"}),
        ) as lookup:
            out = await annotate_missing_fixed_documents(cfg)

        lookup.assert_awaited_once_with(["a", "b", "c"])
        assert out["trigger_type"] == "manual"
        assert out["fixed_documents"] == [
            {"uuid": "a", "title": "Present.pdf"},
            {"uuid": "b", "title": "Gone.pdf", "missing": True},
            {"uuid": "c", "title": "c", "missing": True},
        ]
        assert cfg["fixed_documents"][1] == {"uuid": "b", "title": "Gone.pdf"}  # input untouched

    @pytest.mark.asyncio
    async def test_no_fixed_documents_is_a_no_op_without_a_lookup(self):
        from unittest.mock import AsyncMock, patch

        from app.services.workflow_service import annotate_missing_fixed_documents

        with patch("app.services.workflow_service._existing_document_uuids", new=AsyncMock()) as lookup:
            assert await annotate_missing_fixed_documents({"trigger_type": "manual"}) == {"trigger_type": "manual"}
            assert await annotate_missing_fixed_documents(None) is None
        lookup.assert_not_awaited()
