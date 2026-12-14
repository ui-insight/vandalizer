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
