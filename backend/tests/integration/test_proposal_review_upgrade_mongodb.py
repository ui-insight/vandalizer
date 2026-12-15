"""Upgrading from catalog 1.3.14 gives the Proposal Readiness Review the fields its prompt asks for.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_proposal_review_upgrade_mongodb.py

The 1.3.15 prompt asks about PI roles, indirect costs, milestones and more.
The seeder replaces a superseded prompt, but the workflow's linked
extraction set kept the 1.3.14 fields, so the prompt asked for fields the
extraction never produced.
"""

import json
import os
from pathlib import Path

import pytest

from app.models.search_set import SearchSet, SearchSetItem
from app.models.workflow import Workflow, WorkflowStep, WorkflowStepTask
from scripts import seed_catalog

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]

ROOT = Path(__file__).resolve().parents[2]
CURRENT = ROOT / "seeds" / "workflows" / "pre_award_proposal_review.json"
V1_3_14 = ROOT / "tests" / "fixtures" / "pre_award_proposal_review_1.3.14.json"
SEED_ID = "wf-pre-award-proposal-review"


async def _seed(path: Path):
    data = json.loads(path.read_text())
    lib = await seed_catalog.get_or_create_verified_library()
    return await seed_catalog.seed_workflow(data, data["_seed_meta"], lib, {})


async def _tasks() -> dict[str, WorkflowStepTask]:
    wf = await Workflow.find_one({"resource_config.seed_id": SEED_ID, "user_id": seed_catalog.SYSTEM_USER})
    tasks = {}
    for step_id in wf.steps:
        step = await WorkflowStep.get(step_id)
        for task_id in step.tasks:
            task = await WorkflowStepTask.get(task_id)
            tasks[task.name] = task
    return tasks


async def _fields() -> list[str]:
    ss_uuid = (await _tasks())["Extraction"].data["search_set_uuid"]
    return [i.searchphrase for i in await SearchSetItem.find(SearchSetItem.searchset == ss_uuid).to_list()]


def _seed_fields(path: Path) -> list[str]:
    for step in json.loads(path.read_text())["items"][0]["steps"]:
        for task in step["tasks"]:
            if task["name"] == "Extraction":
                return [k.strip() for k in task["data"]["searchphrases"].split(",")]
    raise AssertionError("no extraction task")


async def test_an_upgrade_from_1_3_14_adds_the_fields_and_replaces_the_prompt(mongo_client):
    assert json.loads(V1_3_14.read_text())["_seed_meta"]["seed_id"] == SEED_ID
    assert await _seed(V1_3_14) == "created"
    assert await _fields() == _seed_fields(V1_3_14)

    assert await _seed(CURRENT) == "updated"
    fields = await _fields()
    # Every field the new prompt asks for, and none removed: "Budget Total"
    # stays, so earlier runs and test cases keep their meaning.
    assert set(_seed_fields(CURRENT)) <= set(fields)
    assert "Budget Total" in fields
    assert fields[:len(_seed_fields(V1_3_14))] == _seed_fields(V1_3_14)
    prompt = (await _tasks())["Prompt"].data["prompt"]
    assert "Output contract (mandatory)" in prompt

    # A second run of the seeder changes nothing.
    await _seed(CURRENT)
    assert await _fields() == fields


async def test_an_edited_extraction_set_is_left_alone(mongo_client):
    await _seed(V1_3_14)
    ss_uuid = (await _tasks())["Extraction"].data["search_set_uuid"]
    await SearchSetItem(searchphrase="Local Cost Share Policy", searchset=ss_uuid, searchtype="extraction").insert()
    edited = await _fields()

    await _seed(CURRENT)
    assert await _fields() == edited
    assert await SearchSet.find_one(SearchSet.uuid == ss_uuid) is not None
