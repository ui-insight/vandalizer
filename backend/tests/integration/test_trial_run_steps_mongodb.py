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


async def test_the_intake_routine_can_be_tried(mongo_client):
    wf = await _workflow(("Key award details", [("Extraction", {})]), ("Review before setup", [("Approval", {})]),
                         ("Create project", [("CreateProject", {})]), ("Add deadlines", [("InboxDeadlines", {})]),
                         ("Look up the sponsor", [("APINode", {"method": "GET"})]))
    assert await _steps_acting_outside_run(wf) == []


async def test_a_step_that_would_really_act_is_named(mongo_client):
    wf = await _workflow(("Summarize", [("Prompt", {})]), ("Post to sponsor", [("APINode", {"method": "POST"})]),
                         ("Fill portal", [("Browser", {})]))
    assert await _steps_acting_outside_run(wf) == ["Post to sponsor", "Fill portal"]
