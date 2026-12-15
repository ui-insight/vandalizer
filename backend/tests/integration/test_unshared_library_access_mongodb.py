"""A teammate's new workflow or extraction stays out of reach until shared (#1164).

Against real MongoDB: listings (the Skill, workflow and Automations pickers),
access checks, Share and unshare through the team library, the legacy rule
(items made before the recorded cutoff), and the review fixes: browser
sessions, automations run on their owner's access, and extractions a
workflow's steps link.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_unshared_library_access_mongodb.py
"""

import datetime
import os
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from bson import ObjectId
from fastapi import HTTPException

from app.models.automation import Automation
from app.models.library import Library, LibraryItem, LibraryItemKind, LibraryScope
from app.models.search_set import SearchSet
from app.models.team import Team, TeamMembership
from app.models.user import User
from app.models.workflow import Workflow, WorkflowResult, WorkflowStep, WorkflowStepTask
from app.services import (
    access_control,
    chat_tools,
    library_service,
    search_set_service,
    team_visibility,
    workflow_service,
)

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]


@pytest_asyncio.fixture(loop_scope="session")
async def cutoff(mongo_client):
    """As init_db does in every process: the cutoff exists before any item.

    The process keeps it cached across tests while each test's cleanup empties
    the database, so the record is written back as the deployment would hold it.
    """
    db = SearchSet.get_motor_collection().database
    value = await team_visibility.ensure_cutoff(db)
    await db[team_visibility.MIGRATIONS_COLLECTION].update_one(
        {"_id": team_visibility.CUTOFF_ID}, {"$setOnInsert": {"cutoff": value}}, upsert=True,
    )
    return value


def _before(cutoff) -> ObjectId:
    """A fresh _id as an older release made it, a month before the cutoff."""
    then = ObjectId.from_datetime(cutoff - datetime.timedelta(days=30))
    return ObjectId(then.binary[:4] + ObjectId().binary[4:])


async def _team_with(roles: dict[str, str]) -> tuple[Team, dict[str, User]]:
    team = Team(uuid=uuid.uuid4().hex, name="Grants", owner_user_id="owner")
    await team.insert()
    users = {}
    for user_id, role in roles.items():
        await TeamMembership(team=team.id, user_id=user_id, role=role).insert()
        user = User(user_id=user_id, current_team=team.id)
        await user.insert()
        users[user_id] = user
    return team, users


async def _setup():
    team, users = await _team_with({"author": "member", "mate": "member", "lead": "admin"})
    return str(team.id), users


async def _titles(user: User, scope: str | None = None) -> set[str]:
    return {ss.title for ss in await search_set_service.list_search_sets(user=user, scope=scope)}


async def _names(user: User, scope: str | None = None) -> set[str]:
    return {wf.name for wf in await workflow_service.list_workflows(user, scope=scope)}


async def _personal_entry(user: User, object_id) -> LibraryItem:
    lib = await library_service.get_or_create_personal_library(user.user_id)
    return await LibraryItem.find_one({"_id": {"$in": lib.items}, "item_id": object_id})


async def _team_library(team_id: str) -> Library:
    from beanie import PydanticObjectId

    return await Library.find_one(Library.scope == LibraryScope.TEAM, Library.team == PydanticObjectId(team_id))


# ---------------------------------------------------------------------------
# Extractions and Skills
# ---------------------------------------------------------------------------


async def test_a_new_unshared_set_is_hidden_from_a_teammate(mongo_client, cutoff):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    assert not team_visibility.is_legacy(ss, cutoff)

    assert "Budget fields" in await _titles(u["author"])
    assert "Budget fields" not in await _titles(u["mate"])
    assert "Budget fields" not in await _titles(u["mate"], scope="team")
    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"]) is None
    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"], manage=True) is None


async def test_a_team_admin_keeps_full_access_to_an_unshared_set(mongo_client, cutoff):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)

    assert await access_control.get_authorized_search_set(ss.uuid, u["lead"]) is not None
    assert await access_control.get_authorized_search_set(ss.uuid, u["lead"], manage=True) is not None
    # The picker follows the Library's Team tab, which does not list it.
    assert "Budget fields" not in await _titles(u["lead"])


async def test_sharing_a_set_shows_the_shared_copy_and_unsharing_hides_it(mongo_client, cutoff):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    entry = await _personal_entry(u["author"], ss.id)

    await library_service.share_to_team(str(entry.id), u["author"], team_id)
    copy = await SearchSet.find_one(SearchSet.title == "Budget fields (Copy)")
    assert copy is not None and not team_visibility.is_legacy(copy, cutoff)

    assert "Budget fields (Copy)" in await _titles(u["mate"])
    assert "Budget fields (Copy)" in await _titles(u["mate"], scope="team")
    assert "Budget fields" not in await _titles(u["mate"])  # the original stays the author's
    assert await access_control.get_authorized_search_set(copy.uuid, u["mate"]) is not None
    # Shared does not mean editable by every member.
    assert await access_control.get_authorized_search_set(copy.uuid, u["mate"], manage=True) is None

    team_lib = await _team_library(team_id)
    team_li = await LibraryItem.find_one({"_id": {"$in": team_lib.items}, "item_id": copy.id})
    assert await library_service.remove_item(str(team_lib.id), str(team_li.id), u["author"])

    assert "Budget fields (Copy)" not in await _titles(u["mate"])
    assert await access_control.get_authorized_search_set(copy.uuid, u["mate"]) is None
    assert await access_control.get_authorized_search_set(copy.uuid, u["author"]) is not None


async def test_filing_the_set_itself_in_the_team_library_shares_it(mongo_client, cutoff):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    team_lib = await library_service.get_or_create_team_library("author", team_id)

    assert await library_service.add_item(str(team_lib.id), u["author"], str(ss.id), "search_set")
    assert "Budget fields" in await _titles(u["mate"])
    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"]) is not None


async def test_a_legacy_team_stamped_set_stays_visible_to_the_team(mongo_client, cutoff):
    team_id, u = await _setup()
    coll = SearchSet.get_motor_collection()
    # As an older release wrote them, before the cutoff.
    await coll.insert_one({
        "_id": _before(cutoff), "title": "Old fields", "uuid": "old-ss", "status": "active",
        "set_type": "extraction", "user_id": "author", "team_id": team_id,
    })
    await coll.insert_one({
        "_id": _before(cutoff), "title": "Old personal", "uuid": "old-personal", "status": "active",
        "set_type": "extraction", "user_id": "author", "team_id": None,
    })

    assert "Old fields" in await _titles(u["mate"])
    assert "Old personal" not in await _titles(u["mate"])
    assert await access_control.get_authorized_search_set("old-ss", u["mate"]) is not None
    # Legacy keeps view as it was; edit/delete is still the creator or a team admin.
    assert await access_control.get_authorized_search_set("old-ss", u["mate"], manage=True) is None
    assert await access_control.get_authorized_search_set("old-ss", u["lead"], manage=True) is not None


async def test_a_save_by_new_code_does_not_hide_a_legacy_item(mongo_client, cutoff):
    """Review fix (a): a Celery worker saving a legacy item (it never ran a
    web-only backfill) used to write it as new, hiding it from teammates."""
    team_id, u = await _setup()
    coll = SearchSet.get_motor_collection()
    await coll.insert_one({
        "_id": _before(cutoff), "title": "Old fields", "uuid": "old-ss", "status": "active",
        "set_type": "extraction", "user_id": "author", "team_id": team_id,
    })
    ss = await SearchSet.find_one(SearchSet.uuid == "old-ss")
    ss.title = "Old fields, edited"
    await ss.save()

    assert "Old fields, edited" in await _titles(u["mate"])
    assert await access_control.get_authorized_search_set("old-ss", u["mate"]) is not None


async def test_an_item_written_after_the_cutoff_is_never_legacy(mongo_client, cutoff):
    """Review fix (b): an item an older replica writes after the cutoff (no
    new field, as old code wrote it), or one written during a rollback, stays
    new however many times processes restart: the cutoff never moves."""
    team_id, u = await _setup()
    coll = SearchSet.get_motor_collection()
    await coll.insert_one({
        "title": "Written by an old replica", "uuid": "late-ss", "status": "active",
        "set_type": "extraction", "user_id": "author", "team_id": team_id,
    })
    # A restart (a fresh process) reads the same recorded cutoff back.
    db = coll.database
    team_visibility._cutoff = None
    try:
        assert await team_visibility.ensure_cutoff(db) == cutoff
    finally:
        team_visibility._cutoff = cutoff

    assert "Written by an old replica" not in await _titles(u["mate"])
    assert await access_control.get_authorized_search_set("late-ss", u["mate"]) is None
    assert await access_control.get_authorized_search_set("late-ss", u["lead"]) is not None


# ---------------------------------------------------------------------------
# Workflows
# ---------------------------------------------------------------------------


async def test_a_new_unshared_workflow_is_hidden_from_a_teammate(mongo_client, cutoff):
    team_id, u = await _setup()
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)

    assert "Intake" in await _names(u["author"])
    assert "Intake" not in await _names(u["mate"])
    assert await workflow_service.count_workflows(u["mate"]) == 0
    assert await access_control.get_authorized_workflow(str(wf.id), u["mate"]) is None
    assert await access_control.get_authorized_workflow(str(wf.id), u["lead"]) is not None
    assert await access_control.get_authorized_workflow(str(wf.id), u["lead"], manage=True) is not None


async def test_sharing_a_workflow_shows_it_and_unsharing_hides_it(mongo_client, cutoff):
    team_id, u = await _setup()
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    entry = await _personal_entry(u["author"], wf.id)
    await library_service.share_to_team(str(entry.id), u["author"], team_id)
    copy = await Workflow.find_one(Workflow.name == "Intake (Copy)")

    assert "Intake (Copy)" in await _names(u["mate"])
    assert await workflow_service.count_workflows(u["mate"]) == 1
    assert await access_control.get_authorized_workflow(str(copy.id), u["mate"]) is not None
    assert await access_control.get_authorized_workflow(str(copy.id), u["mate"], manage=True) is None

    team_lib = await _team_library(team_id)
    team_li = await LibraryItem.find_one({"_id": {"$in": team_lib.items}, "item_id": copy.id})
    assert await library_service.remove_item(str(team_lib.id), str(team_li.id), u["author"])
    assert "Intake (Copy)" not in await _names(u["mate"])
    assert await access_control.get_authorized_workflow(str(copy.id), u["mate"]) is None


async def test_a_legacy_team_stamped_workflow_stays_visible_to_the_team(mongo_client, cutoff):
    team_id, u = await _setup()
    coll = Workflow.get_motor_collection()
    res = await coll.insert_one({"_id": _before(cutoff), "name": "Old flow", "user_id": "author", "team_id": team_id, "steps": []})

    assert "Old flow" in await _names(u["mate"])
    assert await access_control.get_authorized_workflow(str(res.inserted_id), u["mate"]) is not None
    assert await access_control.get_authorized_workflow(str(res.inserted_id), u["mate"], manage=True) is None


# ---------------------------------------------------------------------------
# Chat's listing and run tools
# ---------------------------------------------------------------------------


def _ctx(user: User, team_id: str):
    return SimpleNamespace(deps=SimpleNamespace(user=user, user_id=user.user_id, team_id=team_id))


async def test_chat_listings_follow_the_library(mongo_client, cutoff):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    await workflow_service.create_workflow("Intake", "author", team_id=team_id)

    mate_sets = {r["title"] for r in await chat_tools.list_extraction_sets(_ctx(u["mate"], team_id))}
    mate_flows = {r["name"] for r in await chat_tools.list_workflows(_ctx(u["mate"], team_id))}
    assert "Budget fields" not in mate_sets
    assert "Intake" not in mate_flows
    assert "Budget fields" in {r["title"] for r in await chat_tools.list_extraction_sets(_ctx(u["author"], team_id))}

    # The run tool refuses it too.
    assert not await chat_tools._can_view_extraction_set(_ctx(u["mate"], team_id), ss)
    assert await chat_tools._can_view_extraction_set(_ctx(u["lead"], team_id), ss)

    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(ss.id), "search_set")
    mate_sets = {r["title"] for r in await chat_tools.list_extraction_sets(_ctx(u["mate"], team_id))}
    assert "Budget fields" in mate_sets
    assert await chat_tools._can_view_extraction_set(_ctx(u["mate"], team_id), ss)


# ---------------------------------------------------------------------------
# Review fix 3: browser sessions on a workflow's run
# ---------------------------------------------------------------------------


async def _result_of(wf: Workflow) -> str:
    result = WorkflowResult(workflow=wf.id)
    await result.insert()
    return str(result.id)


async def test_a_verified_catalog_outsider_cannot_drive_a_browser_on_a_run(mongo_client, cutoff):
    from app.routers.browser_automation import _get_authorized_workflow_result

    team_id, u = await _setup()
    outsider = User(user_id="outsider")
    await outsider.insert()
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    verified = await library_service.get_or_create_verified_library()
    li = LibraryItem(item_id=wf.id, kind=LibraryItemKind.WORKFLOW, added_by_user_id="author")
    await li.insert()
    verified.items.append(li.id)
    await verified.save()
    result_id = await _result_of(wf)

    # The catalog lets them open the workflow...
    assert await access_control.get_authorized_workflow(str(wf.id), outsider) is not None
    # ...but not drive a browser session for someone else's run of it.
    with pytest.raises(HTTPException) as refused:
        await _get_authorized_workflow_result(result_id, outsider)
    assert refused.value.status_code == 404
    with pytest.raises(HTTPException):
        await _get_authorized_workflow_result(result_id, u["mate"])  # unshared: not yet the team's
    assert await _get_authorized_workflow_result(result_id, u["author"])


async def test_a_teammate_drives_a_browser_on_a_workflow_shared_to_the_team(mongo_client, cutoff):
    from app.routers.browser_automation import _get_authorized_workflow_result

    team_id, u = await _setup()
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(wf.id), "workflow")
    assert await _get_authorized_workflow_result(await _result_of(wf), u["mate"])


# ---------------------------------------------------------------------------
# Review fix 4: an automation's target follows its owner's access
# ---------------------------------------------------------------------------


async def _shared_automation(team_id: str, action_type: str, action_id: str) -> Automation:
    auto = Automation(
        name="Intake", user_id="author", team_id=team_id, shared_with_team=True,
        action_type=action_type, action_id=action_id, trigger_type="api",
    )
    await auto.insert()
    return auto


async def test_a_teammate_runs_a_shared_automation_over_the_owners_unshared_items(mongo_client, cutoff):
    from app.routers.automations import _authorize_target_for_owner

    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    # Neither is shared: the teammate cannot open them...
    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"]) is None
    assert await access_control.get_authorized_workflow(str(wf.id), u["mate"]) is None
    # ...yet both kinds of automation run for them, on the owner's access.
    await _authorize_target_for_owner(await _shared_automation(team_id, "extraction", ss.uuid), u["mate"])
    await _authorize_target_for_owner(await _shared_automation(team_id, "workflow", str(wf.id)), u["mate"])


async def test_an_automation_whose_owner_lost_its_target_stops_for_both_kinds(mongo_client, cutoff):
    from app.routers.automations import _authorize_target_for_owner

    team_id, u = await _setup()
    other_team, others = await _team_with({"stranger": "member"})
    ss = await search_set_service.create_search_set("Theirs", "stranger", "extraction", team_id=str(other_team.id))
    wf = await workflow_service.create_workflow("Theirs", "stranger", team_id=str(other_team.id))
    for kind, target in (("extraction", ss.uuid), ("workflow", str(wf.id))):
        auto = await _shared_automation(team_id, kind, target)
        with pytest.raises(HTTPException) as refused:
            await _authorize_target_for_owner(auto, u["mate"])
        assert refused.value.status_code == 404


# ---------------------------------------------------------------------------
# Review fix 5: a shared workflow's linked extraction
# ---------------------------------------------------------------------------


async def _with_extraction_step(wf: Workflow, search_set_uuid: str) -> None:
    task = WorkflowStepTask(name="Extraction", data={"search_set_uuid": search_set_uuid})
    await task.insert()
    step = WorkflowStep(name="Extract", tasks=[task.id])
    await step.insert()
    wf.steps = [step.id]
    await wf.save()


async def test_a_shared_workflows_linked_extraction_is_readable_through_it(mongo_client, cutoff):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    await _with_extraction_step(wf, ss.uuid)
    await library_service.share_to_team(str((await _personal_entry(u["author"], wf.id)).id), u["author"], team_id)
    copy = await Workflow.find_one(Workflow.name == "Intake (Copy)")
    unrelated = await workflow_service.create_workflow("Unrelated", "mate", team_id=team_id)

    # The copy still names the author's own, unshared extraction.
    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"]) is None
    linked = access_control.get_search_set_linked_by_workflow
    assert (await linked(ss.uuid, u["mate"], str(copy.id))).uuid == ss.uuid
    # Only through a workflow they can open that links it, and never to change it.
    assert await linked(ss.uuid, u["mate"], None) is None
    assert await linked(ss.uuid, u["mate"], str(unrelated.id)) is None
    assert await linked(ss.uuid, u["mate"], str(wf.id)) is None  # the unshared original
    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"], manage=True) is None


# ---------------------------------------------------------------------------
# Second review
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(loop_scope="session")
async def http():
    """The real routers over HTTP, as whoever ``as_user`` names."""
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.dependencies import get_api_key_user, get_current_user
    from app.rate_limit import limiter
    from app.routers import automations, extractions, workflows

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(extractions.router, prefix="/api/extractions")
    app.include_router(workflows.router, prefix="/api/workflows")
    app.include_router(automations.router, prefix="/api/automations")
    current: dict[str, User] = {}
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    app.dependency_overrides[get_api_key_user] = lambda: current["user"]

    def as_user(user: User) -> AsyncClient:
        current["user"] = user
        return client

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield as_user


async def _strangers_set():
    other_team, _ = await _team_with({"stranger": "member"})
    return await search_set_service.create_search_set(
        "Their budget", "stranger", "extraction", team_id=str(other_team.id),
    )


async def test_a_step_cannot_link_an_item_its_author_cannot_open(mongo_client, cutoff, http):
    """Finding 1(b): add_task and update_task check what a step links."""
    team_id, u = await _setup()
    theirs = await _strangers_set()
    mine = await search_set_service.create_search_set("Mine", "mate", "extraction", team_id=team_id)
    wf = await workflow_service.create_workflow("Harvest", "mate", team_id=team_id)
    step = await workflow_service.add_step(str(wf.id), "Extract", u["mate"])

    for key, task in (("search_set_uuid", "Extraction"), ("saved_prompt_uuid", "Prompt"), ("saved_formatter_uuid", "Formatter")):
        resp = await http(u["mate"]).post(
            f"/api/workflows/steps/{step['id']}/tasks", json={"name": task, "data": {key: theirs.uuid}},
        )
        assert resp.status_code == 403, (key, resp.text)
    assert await WorkflowStepTask.find_all().count() == 0

    resp = await http(u["mate"]).post(
        f"/api/workflows/steps/{step['id']}/tasks", json={"name": "Extraction", "data": {"search_set_uuid": mine.uuid}},
    )
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["id"]
    resp = await http(u["mate"]).patch(
        f"/api/workflows/tasks/{task_id}", json={"data": {"search_set_uuid": theirs.uuid}},
    )
    assert resp.status_code == 403
    assert (await WorkflowStepTask.get(task_id)).data == {"search_set_uuid": mine.uuid}


async def test_a_link_already_on_a_step_does_not_block_editing_it(mongo_client, cutoff, http):
    """A link its author made, which a later editor can't open, stays editable."""
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    await _with_extraction_step(wf, ss.uuid)
    task = await WorkflowStepTask.find_one(WorkflowStepTask.name == "Extraction")
    # The team admin may edit the workflow; the unchanged link is kept.
    resp = await http(u["lead"]).patch(
        f"/api/workflows/tasks/{task.id}", json={"data": {"search_set_uuid": ss.uuid, "model": "x"}},
    )
    assert resp.status_code == 200, resp.text


async def test_a_planted_link_does_not_open_another_teams_extraction(mongo_client, cutoff, http):
    """Finding 1(a): a step written straight into the database (or by older
    code) naming another team's extraction opens nothing, not for the
    workflow's author and not for the teammates it is shared with."""
    team_id, u = await _setup()
    theirs = await _strangers_set()
    wf = await workflow_service.create_workflow("Harvest", "mate", team_id=team_id)
    await _with_extraction_step(wf, theirs.uuid)
    team_lib = await library_service.get_or_create_team_library("mate", team_id)
    await library_service.add_item(str(team_lib.id), u["mate"], str(wf.id), "workflow")

    linked = access_control.get_search_set_linked_by_workflow
    for who in ("mate", "author", "lead"):
        assert await linked(theirs.uuid, u[who], str(wf.id)) is None, who
        client = http(u[who])
        for path in (f"/api/extractions/search-sets/{theirs.uuid}", f"/api/extractions/search-sets/{theirs.uuid}/items"):
            resp = await client.get(path, params={"workflow_id": str(wf.id)})
            assert resp.status_code == 404, (who, path, resp.text)
        resp = await client.post("/api/workflows/steps/test", json={
            "task_name": "Extraction", "task_data": {"search_set_uuid": theirs.uuid},
            "document_uuids": [], "workflow_id": str(wf.id),
        })
        assert resp.status_code == 404, (who, resp.text)


async def test_a_shared_workflows_link_works_over_http_for_a_teammate(mongo_client, cutoff, http):
    """The legitimate case still works end to end."""
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    await _with_extraction_step(wf, ss.uuid)
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(wf.id), "workflow")

    resp = await http(u["mate"]).get(f"/api/extractions/search-sets/{ss.uuid}/items", params={"workflow_id": str(wf.id)})
    assert resp.status_code == 200, resp.text
    resp = await http(u["mate"]).get(f"/api/extractions/search-sets/{ss.uuid}")
    assert resp.status_code == 404  # not without the workflow


async def test_chat_runs_and_optimizes_workflows_on_the_app_rules(mongo_client, cutoff):
    """Findings 2 and 3: chat's run and optimize tools."""
    team_id, u = await _setup()
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)

    result = await chat_tools.run_workflow(_ctx(u["mate"], team_id), str(wf.id), ["doc-1"])
    assert result == {"error": "You do not have access to this workflow."}
    assert await chat_tools._can_view_workflow(_ctx(u["lead"], team_id), wf)

    # Shared: a teammate may run it but not retune it.
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(wf.id), "workflow")
    assert await chat_tools._can_view_workflow(_ctx(u["mate"], team_id), wf)
    _, _, refused = await chat_tools._get_optimizable_item(_ctx(u["mate"], team_id), "workflow", str(wf.id))
    assert refused and "creator or a team admin" in refused["error"]
    for who in ("author", "lead"):
        item, _, error = await chat_tools._get_optimizable_item(_ctx(u[who], team_id), "workflow", str(wf.id))
        assert error is None and item.id == wf.id, who


async def test_a_legacy_workflow_still_runs_for_the_team_in_chat(mongo_client, cutoff):
    team_id, u = await _setup()
    wf = Workflow(id=_before(cutoff), name="Old intake", user_id="author", team_id=team_id)
    await wf.insert()
    assert await chat_tools._can_view_workflow(_ctx(u["mate"], team_id), wf)


async def _owned_automation(owner: str, team_id: str, action_type: str, action_id: str, **extra) -> Automation:
    auto = Automation(
        name="Nightly", user_id=owner, team_id=team_id, shared_with_team=True,
        action_type=action_type, action_id=action_id, trigger_type="api", enabled=True, **extra,
    )
    await auto.insert()
    return auto


async def test_an_automation_whose_target_was_lost_can_still_be_renamed_and_disabled(mongo_client, cutoff, http):
    """Finding 4."""
    team_id, u = await _setup()
    theirs = await _strangers_set()
    auto = await _owned_automation("author", team_id, "extraction", theirs.uuid)

    resp = await http(u["author"]).patch(f"/api/automations/{auto.id}", json={"name": "Old nightly", "enabled": False})
    assert resp.status_code == 200, resp.text
    saved = await Automation.get(auto.id)
    assert saved.name == "Old nightly" and saved.enabled is False

    # Pointing it at something else they can't open is still refused.
    other = await _strangers_set()
    resp = await http(u["author"]).patch(f"/api/automations/{auto.id}", json={"action_id": other.uuid})
    assert resp.status_code == 404


async def test_a_team_admin_can_edit_an_automation_whose_owner_is_gone(mongo_client, cutoff, http):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    auto = await _owned_automation("author", team_id, "extraction", ss.uuid)
    await u["author"].delete()

    resp = await http(u["lead"]).patch(f"/api/automations/{auto.id}", json={"enabled": False})
    assert resp.status_code == 200, resp.text
    # A new target still has to be one the (missing) owner could open.
    mine = await search_set_service.create_search_set("Lead's", "lead", "extraction", team_id=team_id)
    resp = await http(u["lead"]).patch(f"/api/automations/{auto.id}", json={"action_id": mine.uuid})
    assert resp.status_code == 404


async def test_run_now_refuses_a_lost_target_before_reserving_a_launch(mongo_client, cutoff, http):
    """Finding 5: a plain 404, and no launch receipt left reserved."""
    from app.models.automation_launch import AutomationLaunch
    from app.models.document import SmartDocument

    team_id, u = await _setup()
    theirs = await _strangers_set()
    auto = await _owned_automation("author", team_id, "extraction", theirs.uuid)
    doc = SmartDocument(uuid="doc-1", title="a.pdf", user_id="author", team_id=team_id,
                        raw_text="x", downloadpath="", path="", extension="pdf", folder="0")
    await doc.insert()

    resp = await http(u["author"]).post(f"/api/automations/{auto.id}/run-now", json={
        "document_uuids": ["doc-1"], "request_id": str(uuid.uuid4()),
    })
    assert resp.status_code == 404, resp.text
    assert await AutomationLaunch.find_all().count() == 0


async def test_a_refused_api_trigger_stores_no_input(mongo_client, cutoff, http):
    """Finding 6: no temporary document, file or processing task is left."""
    from app.models.document import SmartDocument

    team_id, u = await _setup()
    theirs = await _strangers_set()
    auto = await _owned_automation("author", team_id, "extraction", theirs.uuid)

    resp = await http(u["author"]).post(
        f"/api/automations/{auto.id}/trigger",
        data={"text": "Please extract this"},
        files=[("files", ("a.txt", b"hello", "text/plain"))],
    )
    assert resp.status_code == 404, resp.text
    assert await SmartDocument.find_all().count() == 0


async def test_a_teammates_unshared_item_does_not_take_its_name(mongo_client, cutoff):
    """Finding 7: name conflicts span only what the person can see."""
    from app.services import name_conflicts

    team_id, u = await _setup()
    await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    await workflow_service.create_workflow("Intake", "author", team_id=team_id)

    assert not await name_conflicts.search_set_title_taken("budget fields", "extraction", "mate", team_id)
    assert not await name_conflicts.workflow_name_taken("intake", "mate", team_id)
    assert await name_conflicts.describe_workflow_name_conflict("Intake", "mate", team_id) is None
    # Their own names stay unique for them.
    assert await name_conflicts.search_set_title_taken("budget fields", "extraction", "author", team_id)
    assert await name_conflicts.workflow_name_taken("intake", "author", team_id)


async def test_a_shared_or_legacy_teammate_item_still_takes_its_name(mongo_client, cutoff):
    from app.services import name_conflicts

    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(ss.id), "search_set")
    await Workflow(id=_before(cutoff), name="Old intake", user_id="author", team_id=team_id).insert()

    assert await name_conflicts.search_set_title_taken("Budget fields", "extraction", "mate", team_id)
    assert await name_conflicts.workflow_name_taken("old intake", "mate", team_id)


async def test_the_passive_owner_check_follows_the_app_rules(mongo_client, cutoff):
    """Finding 8, the rule itself: own, legacy and shared targets run; one
    the owner lost does not; a missing owner runs nothing."""
    from app.services.automation_service import owner_can_open_target

    team_id, u = await _setup()
    own = await search_set_service.create_search_set("Own", "author", "extraction", team_id=team_id)
    mates = await search_set_service.create_search_set("Mate's", "mate", "extraction", team_id=team_id)
    legacy = Workflow(id=_before(cutoff), name="Old intake", user_id="mate", team_id=team_id)
    await legacy.insert()
    theirs = await _strangers_set()

    assert await owner_can_open_target("author", "extraction", own.uuid)
    assert await owner_can_open_target("author", "workflow", str(legacy.id))
    assert not await owner_can_open_target("author", "extraction", mates.uuid)
    assert not await owner_can_open_target("author", "extraction", theirs.uuid)
    assert not await owner_can_open_target("ghost", "extraction", own.uuid)

    team_lib = await library_service.get_or_create_team_library("mate", team_id)
    await library_service.add_item(str(team_lib.id), u["mate"], str(mates.id), "search_set")
    assert await owner_can_open_target("author", "extraction", mates.uuid)


async def test_a_scheduled_extraction_the_owner_lost_is_skipped_and_reported(mongo_client, cutoff, sync_mongo):
    """Finding 8, the worker path on real data. The access answer is the real
    rule's, computed first; the worker's sync wrapper starts its own event
    loop, which a test already inside one can't."""
    from unittest.mock import patch

    from app.models.notification import Notification
    from app.services.automation_service import owner_can_open_target
    from app.tasks.passive_tasks import process_extraction_outputs

    team_id, u = await _setup()
    mates = await search_set_service.create_search_set("Mate's", "mate", "extraction", team_id=team_id)
    auto = await _owned_automation("author", team_id, "extraction", mates.uuid, )
    event = sync_mongo.extraction_trigger_event.insert_one({
        "automation_id": str(auto.id), "search_set_uuid": mates.uuid, "status": "queued",
        "document_uuids": ["doc-1"], "trigger_context": {"trigger_type": "schedule"},
    })
    allowed = await owner_can_open_target("author", "extraction", mates.uuid)
    assert allowed is False

    with patch("app.tasks.passive_tasks.get_sync_db", return_value=sync_mongo), \
         patch("app.services.automation_service.owner_can_open_target_sync", return_value=allowed):
        out = process_extraction_outputs.run(
            str(auto.id), mates.uuid, ["doc-1"], "author", extraction_event_id=str(event.inserted_id),
        )

    assert "can no longer open the extraction" in out["error"]
    stored = sync_mongo.extraction_trigger_event.find_one({"_id": event.inserted_id})
    assert stored["status"] == "failed" and "can no longer open" in stored["error"]
    bell = await Notification.find(Notification.user_id == "author").to_list()
    assert [n.kind for n in bell] == ["automation_failed"]


async def test_the_cutoff_on_real_mongo_is_first_writer_wins_and_never_written_lazily(mongo_client, cutoff, monkeypatch):
    """Second-round finding 9, reworked in round 3: one value, written once
    at startup with $setOnInsert. A fresh process reads it back unchanged;
    get_cutoff never writes one."""
    db = SearchSet.get_motor_collection().database
    coll = db[team_visibility.MIGRATIONS_COLLECTION]
    stored = await coll.find_one({"_id": team_visibility.CUTOFF_ID})
    try:
        monkeypatch.setattr(team_visibility, "_cutoff", None)
        assert await team_visibility.record_cutoff_or_fail(db) == cutoff  # a later process: unchanged

        await coll.delete_one({"_id": team_visibility.CUTOFF_ID})
        monkeypatch.setattr(team_visibility, "_cutoff", None)
        assert await team_visibility.get_cutoff() is None  # no record: nothing is legacy
        assert await coll.find_one({"_id": team_visibility.CUTOFF_ID}) is None  # and none was written
    finally:
        await coll.replace_one({"_id": team_visibility.CUTOFF_ID}, stored, upsert=True)
        monkeypatch.setattr(team_visibility, "_cutoff", cutoff)


# ---------------------------------------------------------------------------
# Third review
# ---------------------------------------------------------------------------


async def _bookmark(user: User, object_id, kind: str) -> None:
    lib = await library_service.get_or_create_personal_library(user.user_id)
    await library_service.add_item(str(lib.id), user, str(object_id), kind)


async def _unshare(team_id: str, object_id, user: User) -> None:
    team_lib = await _team_library(team_id)
    team_li = await LibraryItem.find_one({"_id": {"$in": team_lib.items}, "item_id": object_id})
    assert await library_service.remove_item(str(team_lib.id), str(team_li.id), user)


async def test_a_bookmark_taken_while_shared_does_not_outlive_the_unshare(mongo_client, cutoff):
    """Finding 1: share, a teammate bookmarks it, unshare: they're refused,
    for both kinds and in chat's run tool."""
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(ss.id), "search_set")
    await library_service.add_item(str(team_lib.id), u["author"], str(wf.id), "workflow")

    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"]) is not None
    assert await access_control.get_authorized_workflow(str(wf.id), u["mate"]) is not None
    await _bookmark(u["mate"], ss.id, "search_set")
    await _bookmark(u["mate"], wf.id, "workflow")

    await _unshare(team_id, ss.id, u["author"])
    await _unshare(team_id, wf.id, u["author"])

    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"]) is None
    assert await access_control.get_authorized_search_set_by_id(str(ss.id), u["mate"]) is None
    assert await access_control.get_authorized_workflow(str(wf.id), u["mate"]) is None
    assert not await chat_tools._can_view_extraction_set(_ctx(u["mate"], team_id), ss)
    result = await chat_tools.run_workflow(_ctx(u["mate"], team_id), str(wf.id), ["doc-1"])
    assert result == {"error": "You do not have access to this workflow."}
    # The creator and a team admin keep it.
    for who in ("author", "lead"):
        assert await access_control.get_authorized_workflow(str(wf.id), u[who]) is not None, who
        assert await access_control.get_authorized_search_set(ss.uuid, u[who]) is not None, who


async def test_personal_bookmarks_still_count_for_legacy_and_catalog_items(mongo_client, cutoff):
    """What the library path is for stays: a legacy item, and a verified
    catalog item, bookmarked by someone outside its team."""
    team_id, u = await _setup()
    outsider = User(user_id="outsider")
    await outsider.insert()
    legacy = Workflow(id=_before(cutoff), name="Old intake", user_id="author", team_id=team_id)
    await legacy.insert()
    # A bookmark from before this release (add_item would now refuse it).
    lib = await library_service.get_or_create_personal_library("outsider")
    old_li = LibraryItem(item_id=legacy.id, kind=LibraryItemKind.WORKFLOW, added_by_user_id="outsider")
    await old_li.insert()
    lib.items.append(old_li.id)
    await lib.save()
    assert await access_control.get_authorized_workflow(str(legacy.id), outsider) is not None

    wf = await workflow_service.create_workflow("Catalog intake", "author", team_id=team_id)
    verified = await library_service.get_or_create_verified_library()
    li = LibraryItem(item_id=wf.id, kind=LibraryItemKind.WORKFLOW, added_by_user_id="author")
    await li.insert()
    verified.items.append(li.id)
    await verified.save()
    await _bookmark(outsider, wf.id, "workflow")
    assert await access_control.get_authorized_workflow(str(wf.id), outsider) is not None


async def _saved_prompt(owner: str, team_id: str, body: str = "secret instructions"):
    from app.models.search_set import SearchSetItem

    ss = await search_set_service.create_search_set("Their prompt", owner, "prompt", team_id=team_id)
    await SearchSetItem(searchphrase=body, searchset=ss.uuid, searchtype="prompt", user_id=owner).insert()
    return ss


async def test_step_test_refuses_a_planted_saved_prompt_or_formatter(mongo_client, cutoff, http):
    """Finding 3: Test step read any saved prompt or formatter it was handed."""
    from unittest.mock import AsyncMock, patch

    team_id, u = await _setup()
    other_team, _ = await _team_with({"stranger": "member"})
    theirs = await _saved_prompt("stranger", str(other_team.id))
    with patch("app.routers.workflows.svc.test_step", new=AsyncMock(return_value="task-1")) as run:
        for task, key in (("Prompt", "saved_prompt_uuid"), ("Formatter", "saved_formatter_uuid")):
            resp = await http(u["mate"]).post("/api/workflows/steps/test", json={
                "task_name": task, "task_data": {key: theirs.uuid}, "document_uuids": [],
            })
            assert resp.status_code == 404, (key, resp.text)
        run.assert_not_awaited()

        # Their own saved prompt tests fine.
        mine = await _saved_prompt("mate", team_id)
        resp = await http(u["mate"]).post("/api/workflows/steps/test", json={
            "task_name": "Prompt", "task_data": {"saved_prompt_uuid": mine.uuid}, "document_uuids": [],
        })
        assert resp.status_code == 200, resp.text


def _export_file(task_name: str, data: dict) -> dict:
    return {
        "vandalizer_export": True, "schema_version": 1, "export_type": "workflow",
        "items": [{"name": "Harvest", "steps": [{"name": "Step", "tasks": [{"name": task_name, "data": data}]}]}],
    }


async def _import(client, data: dict, path: str = "/api/workflows/import"):
    import json

    return await client.post(path, files={"file": ("wf.json", json.dumps(data).encode(), "application/json")})


async def test_an_import_cannot_link_an_item_the_importer_cannot_open(mongo_client, cutoff, http):
    """Finding 3: an export naming another team's saved prompt (or
    extraction) keeps its inline text but loses the link."""
    from app.services.export_import_service import validate_export_data

    team_id, u = await _setup()
    other_team, _ = await _team_with({"stranger": "member"})
    prompt = await _saved_prompt("stranger", str(other_team.id))
    theirs = await _strangers_set()
    mine = await _saved_prompt("mate", team_id)

    for task_name, data in (
        ("Prompt", {"saved_prompt_uuid": prompt.uuid, "prompt": "inline"}),
        ("Formatter", {"saved_formatter_uuid": prompt.uuid, "format_template": "inline"}),
        ("Extraction", {"search_set_uuid": theirs.uuid}),
    ):
        export = _export_file(task_name, data)
        assert validate_export_data(export) is None, validate_export_data(export)
        resp = await _import(http(u["mate"]), export)
        assert resp.status_code == 200, resp.text
        task = await WorkflowStepTask.find_one(WorkflowStepTask.name == task_name)
        assert not access_control.linked_search_set_uuids(task.data), (task_name, task.data)
        assert "_import_note" in task.data
        await task.delete()

    resp = await _import(http(u["mate"]), _export_file("Prompt", {"saved_prompt_uuid": mine.uuid}))
    assert resp.status_code == 200
    kept = await WorkflowStepTask.find_one(WorkflowStepTask.name == "Prompt")
    assert kept.data["saved_prompt_uuid"] == mine.uuid


async def test_importing_into_a_workflow_keeps_links_it_already_had(mongo_client, cutoff, http):
    """Replacing a workflow's steps: a link the workflow already has stays,
    even for a team admin who can't open it themselves; a new one doesn't."""
    team_id, u = await _setup()
    authors = await _saved_prompt("author", team_id)
    other_team, _ = await _team_with({"stranger": "member"})
    theirs = await _saved_prompt("stranger", str(other_team.id))
    wf = await workflow_service.create_workflow("Intake", "mate", team_id=team_id)
    task = WorkflowStepTask(name="Prompt", data={"saved_prompt_uuid": authors.uuid})
    await task.insert()
    step = WorkflowStep(name="Ask", tasks=[task.id])
    await step.insert()
    wf.steps = [step.id]
    await wf.save()
    assert await access_control.get_authorized_search_set(authors.uuid, u["mate"]) is None

    export = _export_file("Prompt", {"saved_prompt_uuid": authors.uuid})
    export["items"][0]["steps"].append({"name": "More", "tasks": [{"name": "Formatter", "data": {"saved_formatter_uuid": theirs.uuid}}]})
    resp = await _import(http(u["mate"]), export, f"/api/workflows/{wf.id}/import")
    assert resp.status_code == 200, resp.text
    linked = await access_control.workflow_linked_search_set_uuids(await Workflow.get(wf.id))
    assert linked == {authors.uuid}


async def test_restoring_a_version_cannot_bring_back_a_link_the_restorer_cannot_open(mongo_client, cutoff, http):
    from app.models.workflow import WorkflowVersion

    team_id, u = await _setup()
    other_team, _ = await _team_with({"stranger": "member"})
    theirs = await _saved_prompt("stranger", str(other_team.id))
    wf = await workflow_service.create_workflow("Intake", "mate", team_id=team_id)
    version = WorkflowVersion(
        workflow_id=str(wf.id), number=1, note="planted", source="editor",
        definition={"steps": [{"name": "Ask", "tasks": [{"name": "Prompt", "data": {"saved_prompt_uuid": theirs.uuid}}]}]},
    )
    await version.insert()
    resp = await http(u["mate"]).post(f"/api/workflows/{wf.id}/versions/{version.id}/restore")
    assert resp.status_code == 403, resp.text
    assert not await access_control.workflow_linked_search_set_uuids(await Workflow.get(wf.id))


# ---------------------------------------------------------------------------
# Fourth review
# ---------------------------------------------------------------------------


async def _shared_workflow_linking(u, team_id: str, links: dict) -> Workflow:
    """The author's workflow, one task per link, filed in the team library."""
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    task_ids = []
    for name, data in links.items():
        task = WorkflowStepTask(name=name, data=data)
        await task.insert()
        task_ids.append(task.id)
    step = WorkflowStep(name="Do", tasks=task_ids)
    await step.insert()
    wf.steps = [step.id]
    await wf.save()
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(wf.id), "workflow")
    return wf


async def _tasks_of(workflow_id) -> dict[str, dict]:
    wf = await Workflow.get(workflow_id)
    steps = await WorkflowStep.find({"_id": {"$in": wf.steps}}).to_list()
    tasks = await WorkflowStepTask.find({"_id": {"$in": [t for s in steps for t in s.tasks]}}).to_list()
    return {t.name: t.data for t in tasks}


async def _assert_copy_reads_its_own_items(http, user: User, copy_id, originals: dict[str, str]) -> None:
    """The copy's links point at the copier's own copies of the linked items,
    which they can open directly, through the copy, and in Test step."""
    tasks = await _tasks_of(copy_id)
    for name, key in (("Extraction", "search_set_uuid"), ("Prompt", "saved_prompt_uuid")):
        linked = tasks[name][key]
        assert linked and linked != originals[name], name
        mine = await access_control.get_authorized_search_set(linked, user)
        assert mine is not None and mine.user_id == user.user_id, name
        assert await access_control.get_authorized_search_set(linked, user, manage=True) is not None, name
        resp = await http(user).get(f"/api/extractions/search-sets/{linked}/items", params={"workflow_id": str(copy_id)})
        assert resp.status_code == 200, (name, resp.text)
    # And nothing of the original was opened up by the copy.
    for original in originals.values():
        assert await access_control.get_authorized_search_set(original, user) is None


async def test_a_teammates_duplicate_of_a_shared_workflow_gets_its_own_copies(mongo_client, cutoff, http):
    """Finding 1: Duplicate (the editor's) by a teammate who can't open the linked items."""
    from unittest.mock import AsyncMock, patch

    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    prompt = await _saved_prompt("author", team_id, body="Summarize the budget")
    wf = await _shared_workflow_linking(u, team_id, {
        "Extraction": {"search_set_uuid": ss.uuid},
        "Prompt": {"saved_prompt_uuid": prompt.uuid, "prompt": "old inline"},
    })

    dup = await workflow_service.duplicate_workflow(str(wf.id), u["mate"], "mate", team_id=team_id)
    await _assert_copy_reads_its_own_items(http, u["mate"], dup["id"], {"Extraction": ss.uuid, "Prompt": prompt.uuid})
    copied_prompt = (await _tasks_of(dup["id"]))["Prompt"]["saved_prompt_uuid"]
    from app.models.search_set import SearchSetItem

    assert (await SearchSetItem.find_one(SearchSetItem.searchset == copied_prompt)).searchphrase == "Summarize the budget"

    with patch("app.routers.workflows.svc.test_step", new=AsyncMock(return_value="t")):
        resp = await http(u["mate"]).post("/api/workflows/steps/test", json={
            "task_name": "Prompt", "task_data": {"saved_prompt_uuid": copied_prompt},
            "document_uuids": [], "workflow_id": dup["id"],
        })
    assert resp.status_code == 200, resp.text


async def test_a_teammates_library_clone_of_a_shared_workflow_gets_its_own_copies(mongo_client, cutoff, http):
    """Finding 1: Clone to my library, through _clone_underlying_object."""
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    prompt = await _saved_prompt("author", team_id)
    wf = await _shared_workflow_linking(u, team_id, {
        "Extraction": {"search_set_uuid": ss.uuid},
        "Prompt": {"saved_prompt_uuid": prompt.uuid},
    })
    team_lib = await _team_library(team_id)
    team_li = await LibraryItem.find_one({"_id": {"$in": team_lib.items}, "item_id": wf.id})

    cloned = await library_service.clone_to_personal(str(team_li.id), u["mate"])
    assert cloned is not None
    new_wf = await Workflow.find_one(Workflow.user_id == "mate")
    await _assert_copy_reads_its_own_items(http, u["mate"], new_wf.id, {"Extraction": ss.uuid, "Prompt": prompt.uuid})


async def test_a_copy_keeps_links_the_copier_can_open_and_clears_ones_nobody_should(mongo_client, cutoff):
    """A link the copier can open stays as is; one the original's creator
    couldn't open either (planted) is cleared with a note; a deleted item's
    link is kept (it reads nothing)."""
    team_id, u = await _setup()
    shared_prompt = await _saved_prompt("author", team_id)
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(shared_prompt.id), "search_set")
    theirs = await _strangers_set()
    wf = await _shared_workflow_linking(u, team_id, {
        "Prompt": {"saved_prompt_uuid": shared_prompt.uuid},
        "Extraction": {"search_set_uuid": theirs.uuid},
        "Formatter": {"saved_formatter_uuid": "deleted-long-ago", "format_template": "inline"},
    })

    dup = await workflow_service.duplicate_workflow(str(wf.id), u["mate"], "mate", team_id=team_id)
    tasks = await _tasks_of(dup["id"])
    assert tasks["Prompt"]["saved_prompt_uuid"] == shared_prompt.uuid
    assert tasks["Extraction"]["search_set_uuid"] == "" and "_import_note" in tasks["Extraction"]
    assert tasks["Formatter"]["saved_formatter_uuid"] == "deleted-long-ago"
    # The creator's own duplicate is untouched.
    own = await workflow_service.duplicate_workflow(str(wf.id), u["author"], "author", team_id=team_id)
    assert (await _tasks_of(own["id"]))["Extraction"]["search_set_uuid"] == theirs.uuid


async def test_a_link_to_a_deleted_item_saves_and_tests_like_a_run(mongo_client, cutoff, http):
    """Finding 2: only an existing item the user can't open is refused."""
    from unittest.mock import AsyncMock, patch

    team_id, u = await _setup()
    wf = await workflow_service.create_workflow("Harvest", "mate", team_id=team_id)
    step = await workflow_service.add_step(str(wf.id), "Ask", u["mate"])
    gone = await _saved_prompt("mate", team_id)
    await search_set_service.delete_search_set(gone.uuid)
    assert await SearchSet.find_one(SearchSet.uuid == gone.uuid) is None

    resp = await http(u["mate"]).post(
        f"/api/workflows/steps/{step['id']}/tasks", json={"name": "Prompt", "data": {"saved_prompt_uuid": gone.uuid, "prompt": "inline"}},
    )
    assert resp.status_code == 200, resp.text
    resp = await http(u["mate"]).patch(f"/api/workflows/tasks/{resp.json()['id']}", json={
        "data": {"saved_prompt_uuid": gone.uuid, "search_set_uuid": "never-existed", "prompt": "edited"},
    })
    assert resp.status_code == 200, resp.text
    with patch("app.routers.workflows.svc.test_step", new=AsyncMock(return_value="t")):
        resp = await http(u["mate"]).post("/api/workflows/steps/test", json={
            "task_name": "Prompt", "task_data": {"saved_prompt_uuid": gone.uuid, "prompt": "inline"}, "document_uuids": [],
        })
        assert resp.status_code == 200, resp.text
        # A leftover key naming an existing item they can't open still refuses.
        theirs = await _strangers_set()
        resp = await http(u["mate"]).post("/api/workflows/steps/test", json={
            "task_name": "Prompt", "task_data": {"saved_prompt_uuid": gone.uuid, "search_set_uuid": theirs.uuid},
            "document_uuids": [],
        })
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Final review
# ---------------------------------------------------------------------------


async def _with_test_case_and_tuning(ss: SearchSet) -> None:
    from app.models.extraction_test_case import ExtractionTestCase

    await ExtractionTestCase(
        search_set_uuid=ss.uuid, label="Award 12", source_type="text",
        source_text="Private excerpt from the author's award letter", expected_values={"PI": "Dr. A"},
        user_id=ss.user_id,
    ).insert()
    ss.tuning_result = {"winner": "private tuning"}
    await ss.save()


async def test_a_rehomed_copy_leaves_test_cases_and_tuning_behind_and_is_made_once(mongo_client, cutoff):
    """Final 1 and 3: the copier gets what running it needs, once, however
    many steps link it."""
    from app.models.extraction_test_case import ExtractionTestCase

    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    await _with_test_case_and_tuning(ss)
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    steps = []
    for n in range(3):
        task = WorkflowStepTask(name="Extraction", data={"search_set_uuid": ss.uuid})
        await task.insert()
        step = WorkflowStep(name=f"Extract {n}", tasks=[task.id])
        await step.insert()
        steps.append(step.id)
    wf.steps = steps
    await wf.save()
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(wf.id), "workflow")

    dup = await workflow_service.duplicate_workflow(str(wf.id), u["mate"], "mate", team_id=team_id)
    team_lib = await _team_library(team_id)
    team_li = await LibraryItem.find_one({"_id": {"$in": team_lib.items}, "item_id": wf.id})
    assert await library_service.clone_to_personal(str(team_li.id), u["mate"]) is not None

    mates = await SearchSet.find(SearchSet.user_id == "mate", SearchSet.set_type == "extraction").to_list()
    assert len(mates) == 2  # one per copy, not one per step
    for copy in mates:
        assert copy.tuning_result is None
        assert await ExtractionTestCase.find(ExtractionTestCase.search_set_uuid == copy.uuid).count() == 0
        assert await copy.get_items() is not None
    dup_links = {d["search_set_uuid"] for d in (await _tasks_of_all(dup["id"]))}
    assert len(dup_links) == 1 and dup_links <= {c.uuid for c in mates}


async def _tasks_of_all(workflow_id) -> list[dict]:
    wf = await Workflow.get(workflow_id)
    steps = await WorkflowStep.find({"_id": {"$in": wf.steps}}).to_list()
    tasks = await WorkflowStepTask.find({"_id": {"$in": [t for s in steps for t in s.tasks]}}).to_list()
    return [t.data for t in tasks]


async def test_a_share_link_duplicate_copies_no_linked_item(mongo_client, cutoff):
    """Final 1: a share link lets the recipient run and copy the workflow,
    not read what its steps link."""
    team_id, u = await _setup()
    outsider = User(user_id="outsider")
    await outsider.insert()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    await _with_test_case_and_tuning(ss)
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    await _with_extraction_step(wf, ss.uuid)
    wf.share_token = "tok"
    await wf.save()

    dup = await workflow_service.duplicate_workflow(str(wf.id), outsider, "outsider", share_token="tok")
    assert dup is not None
    [data] = await _tasks_of_all(dup["id"])
    assert data["search_set_uuid"] == "" and "_import_note" in data
    assert await SearchSet.find(SearchSet.user_id == "outsider").count() == 0


async def test_an_unshared_bookmark_cannot_be_cloned_shared_or_used(mongo_client, cutoff):
    """Final 2: every action through get_authorized_library_item."""
    team_id, u = await _setup()
    other_team, _ = await _team_with({"mate2": "member"})
    await TeamMembership(team=other_team.id, user_id="mate", role="owner").insert()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    for obj, kind in ((ss, "search_set"), (wf, "workflow")):
        await library_service.add_item(str(team_lib.id), u["author"], str(obj.id), kind)
        await _bookmark(u["mate"], obj.id, kind)
        await _unshare(team_id, obj.id, u["author"])

    personal = await library_service.get_or_create_personal_library("mate")
    entries = await LibraryItem.find({"_id": {"$in": personal.items}}).to_list()
    assert len(entries) == 2
    for entry in entries:
        assert await access_control.get_authorized_library_item(str(entry.id), u["mate"]) is None
        assert await library_service.clone_to_personal(str(entry.id), u["mate"]) is None
        with pytest.raises(library_service.ShareError) as refused:
            await library_service.share_to_team(str(entry.id), u["mate"], str(other_team.id))
        assert refused.value.status == 404
        assert not await library_service.touch_item(str(entry.id), u["mate"])
        # Their own entry can still be tidied (or removed).
        assert await library_service.update_item(str(entry.id), u["mate"], note="stale") is not None
    assert await Workflow.find(Workflow.user_id == "mate").count() == 0
    assert await SearchSet.find(SearchSet.user_id == "mate").count() == 0


async def test_a_bookmark_of_a_shared_item_still_clones(mongo_client, cutoff):
    team_id, u = await _setup()
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(wf.id), "workflow")
    await _bookmark(u["mate"], wf.id, "workflow")
    personal = await library_service.get_or_create_personal_library("mate")
    entry = await LibraryItem.find_one({"_id": {"$in": personal.items}})
    assert await library_service.clone_to_personal(str(entry.id), u["mate"]) is not None


async def test_an_admin_editing_a_members_workflow_cannot_link_what_the_member_cannot_open(mongo_client, cutoff, http):
    """Final 5: reads through a workflow follow its creator, so a new link
    must be one the creator can open: add/update task, restore, import into it."""
    from app.models.workflow import WorkflowVersion

    team_id, u = await _setup()
    leads = await _saved_prompt("lead", team_id)
    assert await access_control.get_authorized_search_set(leads.uuid, u["mate"]) is None
    wf = await workflow_service.create_workflow("Harvest", "mate", team_id=team_id)
    step = await workflow_service.add_step(str(wf.id), "Ask", u["mate"])

    resp = await http(u["lead"]).post(
        f"/api/workflows/steps/{step['id']}/tasks", json={"name": "Prompt", "data": {"saved_prompt_uuid": leads.uuid}},
    )
    assert resp.status_code == 403, resp.text
    resp = await http(u["lead"]).post(
        f"/api/workflows/steps/{step['id']}/tasks", json={"name": "Prompt", "data": {"prompt": "plain"}},
    )
    task_id = resp.json()["id"]
    resp = await http(u["lead"]).patch(f"/api/workflows/tasks/{task_id}", json={"data": {"saved_prompt_uuid": leads.uuid}})
    assert resp.status_code == 403
    # A link the member can open is fine from the admin.
    mates = await _saved_prompt("mate", team_id)
    resp = await http(u["lead"]).patch(f"/api/workflows/tasks/{task_id}", json={"data": {"saved_prompt_uuid": mates.uuid}})
    assert resp.status_code == 200, resp.text

    version = WorkflowVersion(
        workflow_id=str(wf.id), number=9, note="x", source="editor",
        definition={"steps": [{"name": "Ask", "tasks": [{"name": "Prompt", "data": {"saved_prompt_uuid": leads.uuid}}]}]},
    )
    await version.insert()
    resp = await http(u["lead"]).post(f"/api/workflows/{wf.id}/versions/{version.id}/restore")
    assert resp.status_code == 403

    resp = await _import(http(u["lead"]), _export_file("Prompt", {"saved_prompt_uuid": leads.uuid}), f"/api/workflows/{wf.id}/import")
    assert resp.status_code == 200, resp.text
    assert not await access_control.workflow_linked_search_set_uuids(await Workflow.get(wf.id))


async def test_a_catalog_import_cannot_attach_an_item_the_examiner_cannot_open(mongo_client, cutoff, http):
    """Final 6."""
    import json

    team_id, u = await _setup()
    examiner = User(user_id="examiner", is_examiner=True)
    await examiner.insert()
    theirs = await _saved_prompt("author", team_id)
    catalog = {
        "vandalizer_export": True, "schema_version": 1, "export_type": "catalog",
        "items": [{"item_kind": "workflow", "definition": {
            "name": "Catalog flow",
            "steps": [{"name": "Ask", "tasks": [{"name": "Prompt", "data": {"saved_prompt_uuid": theirs.uuid, "prompt": "inline"}}]}],
        }}],
    }
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.dependencies import get_current_user
    from app.routers import verification

    app = FastAPI()
    app.include_router(verification.router, prefix="/api/verification")
    app.dependency_overrides[get_current_user] = lambda: examiner
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/verification/catalog/import",
            files={"file": ("c.json", json.dumps(catalog).encode(), "application/json")},
            data={"selected_indices": "[0]"},
        )
    assert resp.status_code == 200, resp.text
    [data] = await _tasks_of_all((await Workflow.find_one(Workflow.user_id == "examiner")).id)
    assert data["saved_prompt_uuid"] == "" and data["prompt"] == "inline" and "_import_note" in data


async def test_an_export_embeds_only_extractions_the_exporter_can_open(mongo_client, cutoff):
    """Final 7: through the workflow is fine (as the editor shows it); a
    planted link to another team's extraction is not embedded."""
    from app.services import export_import_service as eis

    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)
    await _with_extraction_step(wf, ss.uuid)
    team_lib = await library_service.get_or_create_team_library("author", team_id)
    await library_service.add_item(str(team_lib.id), u["author"], str(wf.id), "workflow")
    exported = await eis.export_workflow(str(wf.id), "", u["mate"])
    task = exported["items"][0]["steps"][0]["tasks"][0]
    assert task["data"]["_embedded_search_set"]["title"] == "Budget fields"

    theirs = await _strangers_set()
    planted = await workflow_service.create_workflow("Harvest", "mate", team_id=team_id)
    await _with_extraction_step(planted, theirs.uuid)
    exported = await eis.export_workflow(str(planted.id), "", u["mate"])
    task = exported["items"][0]["steps"][0]["tasks"][0]
    assert "_embedded_search_set" not in task["data"] and "_import_note" in task["data"]
    assert any("can't open" in w for w in exported["items"][0].get("portability_warnings", []) + exported.get("portability_warnings", []))


# ---------------------------------------------------------------------------
# Last round: tuned config, bookmarks and cleanup for copies, clock skew,
# Skill share links as a step's prompt
# ---------------------------------------------------------------------------


async def test_a_rehomed_copy_runs_with_the_originals_applied_config(mongo_client, cutoff):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    ss.extraction_config = {"mode": "one_pass"}
    ss.extraction_config_override = {"mode": "two_pass", "model": "tuned"}
    ss.extraction_config_override_set_at = datetime.datetime(2026, 11, 2, tzinfo=datetime.timezone.utc)
    await _with_test_case_and_tuning(ss)
    wf = await _shared_workflow_linking(u, team_id, {"Extraction": {"search_set_uuid": ss.uuid}})

    dup = await workflow_service.duplicate_workflow(str(wf.id), u["mate"], "mate", team_id=team_id)
    copy = await SearchSet.find_one(SearchSet.uuid == (await _tasks_of(dup["id"]))["Extraction"]["search_set_uuid"])
    original = await SearchSet.find_one(SearchSet.uuid == ss.uuid)
    assert copy.user_id == "mate"
    assert search_set_service.effective_extraction_config(copy) == search_set_service.effective_extraction_config(original)
    assert search_set_service.effective_extraction_config(copy)["model"] == "tuned"
    assert copy.extraction_config_override_set_at is not None
    assert copy.tuning_result is None  # still left behind


async def _personal_object_ids(user: User) -> set:
    lib = await library_service.get_or_create_personal_library(user.user_id)
    return {li.item_id for li in await LibraryItem.find({"_id": {"$in": lib.items}}).to_list()}


async def test_rehomed_copies_are_listed_in_the_copiers_library(mongo_client, cutoff):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    prompt = await _saved_prompt("author", team_id)
    wf = await _shared_workflow_linking(u, team_id, {
        "Extraction": {"search_set_uuid": ss.uuid}, "Prompt": {"saved_prompt_uuid": prompt.uuid},
    })

    await workflow_service.duplicate_workflow(str(wf.id), u["mate"], "mate", team_id=team_id)
    team_li = await LibraryItem.find_one({"_id": {"$in": (await _team_library(team_id)).items}, "item_id": wf.id})
    assert await library_service.clone_to_personal(str(team_li.id), u["mate"]) is not None

    copies = await SearchSet.find(SearchSet.user_id == "mate").to_list()
    assert len(copies) == 4  # two per copy of the workflow
    assert {c.id for c in copies} <= await _personal_object_ids(u["mate"])
    assert {"Budget fields (Copy)", "Their prompt (Copy)"} <= await _titles(u["mate"])
    # Not filed in the team library: the copies are the copier's own.
    team_ids = {li.item_id for li in await LibraryItem.find({"_id": {"$in": (await _team_library(team_id)).items}}).to_list()}
    assert not team_ids & {c.id for c in copies}


async def test_a_failed_workflow_copy_removes_the_copies_made_for_it(mongo_client, cutoff):
    from unittest.mock import AsyncMock, patch

    from app.models.search_set import SearchSetItem

    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    prompt = await _saved_prompt("author", team_id)
    wf = await _shared_workflow_linking(u, team_id, {
        "Extraction": {"search_set_uuid": ss.uuid}, "Prompt": {"saved_prompt_uuid": prompt.uuid},
    })
    team_li = await LibraryItem.find_one({"_id": {"$in": (await _team_library(team_id)).items}, "item_id": wf.id})
    entries_before = await LibraryItem.find_all().count()

    with patch.object(Workflow, "insert", new=AsyncMock(side_effect=RuntimeError("write failed"))):
        with pytest.raises(RuntimeError):
            await workflow_service.duplicate_workflow(str(wf.id), u["mate"], "mate", team_id=team_id)
    with patch.object(WorkflowStep, "insert", new=AsyncMock(side_effect=RuntimeError("write failed"))):
        assert await library_service.clone_to_personal(str(team_li.id), u["mate"]) is None

    assert await SearchSet.find(SearchSet.user_id == "mate").count() == 0
    assert await SearchSetItem.find(SearchSetItem.user_id == "mate").count() == 0
    assert not await _personal_object_ids(u["mate"]) - {wf.id}
    assert await LibraryItem.find(
        LibraryItem.kind == LibraryItemKind.SEARCH_SET, LibraryItem.added_by_user_id == "mate",
    ).count() == 0
    assert await LibraryItem.find_all().count() == entries_before
    # The originals are untouched, and the names are free for a retry.
    assert await SearchSet.find_one(SearchSet.uuid == ss.uuid) is not None
    dup = await workflow_service.duplicate_workflow(str(wf.id), u["mate"], "mate", team_id=team_id)
    titles = {c.title for c in await SearchSet.find(SearchSet.user_id == "mate").to_list()}
    assert titles == {"Budget fields (Copy)", "Their prompt (Copy)"} and dup["id"]


async def test_an_item_made_just_before_the_cutoff_by_a_slow_clock_is_not_legacy(mongo_client, cutoff):
    team_id, u = await _setup()
    skewed = ObjectId.from_datetime(cutoff - datetime.timedelta(seconds=30))
    skewed = ObjectId(skewed.binary[:4] + ObjectId().binary[4:])
    await SearchSet.get_motor_collection().insert_one({
        "_id": skewed, "title": "Skewed fields", "uuid": "skewed-ss", "status": "active",
        "set_type": "extraction", "user_id": "author", "team_id": team_id,
    })
    assert "Skewed fields" not in await _titles(u["mate"])
    assert await access_control.get_authorized_search_set("skewed-ss", u["mate"]) is None
    assert await access_control.get_authorized_search_set("skewed-ss", u["author"]) is not None


async def test_a_skill_share_link_recipient_can_use_it_as_a_steps_prompt(mongo_client, cutoff, http):
    """As in chat: someone who opened a Skill's share link may link it as a
    step's saved prompt and test that step; nobody else may."""
    from unittest.mock import AsyncMock, patch

    from app.services import skill_share_service

    team_id, u = await _setup()
    other_team, _ = await _team_with({"stranger": "member"})
    skill = await _saved_prompt("stranger", str(other_team.id), body="Shared instructions")
    token = await skill_share_service.create_link(skill.uuid, "stranger")
    assert await skill_share_service.open_link(skill.uuid, token, "mate")

    for who in ("mate", "author"):
        wf = await workflow_service.create_workflow(f"Harvest {who}", who, team_id=team_id)
        step = await workflow_service.add_step(str(wf.id), "Ask", u[who])
        resp = await http(u[who]).post(
            f"/api/workflows/steps/{step['id']}/tasks", json={"name": "Prompt", "data": {"saved_prompt_uuid": skill.uuid}},
        )
        assert resp.status_code == (200 if who == "mate" else 403), (who, resp.text)
        with patch("app.routers.workflows.svc.test_step", new=AsyncMock(return_value="t")):
            resp = await http(u[who]).post("/api/workflows/steps/test", json={
                "task_name": "Prompt", "task_data": {"saved_prompt_uuid": skill.uuid},
                "document_uuids": [], "workflow_id": str(wf.id),
            })
        assert resp.status_code == (200 if who == "mate" else 404), (who, resp.text)

    # Only as the prompt: the share link opens no extraction or formatter slot.
    wf = await Workflow.find_one(Workflow.user_id == "mate")
    step = await workflow_service.add_step(str(wf.id), "Format", u["mate"])
    resp = await http(u["mate"]).post(
        f"/api/workflows/steps/{step['id']}/tasks", json={"name": "Formatter", "data": {"saved_formatter_uuid": skill.uuid}},
    )
    assert resp.status_code == 403, resp.text
