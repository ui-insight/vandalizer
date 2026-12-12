"""Which catalog workflows can be tried from "Help us test new tools".

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_trial_run_steps_mongodb.py
"""

import os

import pytest

from app.models.workflow import Workflow, WorkflowStep, WorkflowStepTask
from app.services.chat_tools import _steps_acting_outside_run

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]


async def _workflow(*steps: tuple[str, list[tuple[str, dict]]]) -> Workflow:
    step_ids = []
    for name, tasks in steps:
        task_ids = [(await WorkflowStepTask(name=t, data=d).insert()).id for t, d in tasks]
        step_ids.append((await WorkflowStep(name=name, tasks=task_ids).insert()).id)
    return await Workflow(name="Trial", user_id="catalog", steps=step_ids).insert()


def _seed_steps(path: str) -> list[tuple[str, list[tuple[str, dict]]]]:
    import json
    from pathlib import Path

    found: list = []

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("tasks"), list) and o.get("name"):
                found.append((o["name"], [(t["name"], t.get("data") or {}) for t in o["tasks"] if isinstance(t, dict)]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(json.loads((Path(__file__).resolve().parents[2] / path).read_text()))
    return found


async def test_the_shipped_intake_workflow_can_be_tried(mongo_client):
    steps = _seed_steps("seeds/workflows/new_subaward_intake.json")
    assert [n for n, _ in steps][:2] == ["Key award details", "Review before setup"]
    wf = await _workflow(*steps)
    assert await _steps_acting_outside_run(wf) == []


async def test_a_lookup_after_the_review_is_named(mongo_client):
    """A trial passes the review, so the lookup would send data out unreviewed."""
    wf = await _workflow(("Look up first", [("APINode", {"method": "GET"})]), ("Review", [("Approval", {})]),
                         ("Look up the sponsor", [("APINode", {"method": "GET"})]))
    assert await _steps_acting_outside_run(wf) == ["Look up the sponsor"]


async def test_a_step_that_would_really_act_is_named(mongo_client):
    wf = await _workflow(("Summarize", [("Prompt", {})]), ("Post to sponsor", [("APINode", {"method": "POST"})]),
                         ("Fill portal", [("Browser", {})]))
    assert await _steps_acting_outside_run(wf) == ["Post to sponsor", "Fill portal"]


async def test_a_trial_reads_the_testers_copy_of_the_sample(mongo_client):
    """The engine runs as the workflow's owner, who can't open the copy
    made for the person trying it: the preview reads as that person."""
    from unittest.mock import AsyncMock, patch

    from app.models.document import SmartDocument
    from app.models.user import User
    from app.services import workflow_workspace_steps as ws

    await User(user_id="catalog-owner", email="owner@example.test", name="Catalog").insert()
    tester = await User(user_id="tester", email="tester@example.test", name="Tester").insert()
    text = "Reporting Requirements\nThe greenhouse trial dataset is due December 15, 2026.\n"
    await SmartDocument(uuid="copy-1", title="Sample subaward.pdf", path="p", downloadpath="p", user_id="tester",
                        raw_text=text, text_markers=[{"char_offset": 0, "kind": "page", "value": 1}]).insert()
    item = {"kind": "deadline", "deadline_type": "other", "title": "Greenhouse trial dataset",
            "due_at": "2026-12-15", "due_text": "December 15, 2026",
            "sources": [{"document_uuid": "copy-1", "page": 1, "quote": "The greenhouse trial dataset is due December 15, 2026."}]}
    node = ws._WorkspaceNode()
    node.data = {"user_id": "catalog-owner", "_trial_user_id": "tester", "_workspace_preview": True}
    user = await node._user()
    assert user.user_id == tester.user_id

    # The same item twice (stated in two places) is one, not one for review.
    with patch.object(ws, "find_items", AsyncMock(return_value=[item, item])):
        found = await ws.preview_deadlines(user, ["copy-1"], "m", None)
        as_owner = await User.find_one(User.user_id == "catalog-owner")
        with pytest.raises(RuntimeError, match="no readable files"):
            await ws.preview_deadlines(as_owner, ["copy-1"], "m", None)
    assert [r["title"] for r in found["would_add"]] == ["Greenhouse trial dataset"]
    assert found["refused"] == []


async def test_grading_and_test_cases_leave_out_trial_runs(mongo_client):
    """A trial's output is a preview: validation and the test-case generator
    must read only real runs, old ones without the field included."""
    import inspect

    from beanie import PydanticObjectId

    from app.models.workflow import WorkflowResult
    from app.services import workflow_service, workflow_test_case_generator

    wf_id = PydanticObjectId()
    await WorkflowResult(workflow=wf_id, session_id="real", status="completed", num_steps_total=1).insert()
    await WorkflowResult(workflow=wf_id, session_id="trial", status="completed", num_steps_total=1, trial_run=True).insert()
    # A run recorded before the field existed.
    await WorkflowResult.get_motor_collection().insert_one({"workflow": wf_id, "session_id": "old", "status": "completed"})

    typed = await WorkflowResult.find(
        WorkflowResult.workflow == wf_id, WorkflowResult.status == "completed",
        WorkflowResult.trial_run != True,  # noqa: E712
    ).to_list()
    raw = await WorkflowResult.find({"workflow": wf_id, "status": "completed", "trial_run": {"$ne": True}}).to_list()
    assert sorted(r.session_id for r in typed) == sorted(r.session_id for r in raw) == ["old", "real"]
    # Both readers use these filters.
    assert inspect.getsource(workflow_service.validate_workflow).count("WorkflowResult.trial_run != True") == 2
    assert inspect.getsource(workflow_test_case_generator).count('"trial_run": {"$ne": True}') == 2
