"""A teammate's new workflow or extraction stays out of reach until shared (#1164).

Against real MongoDB: listings (the Skill, workflow and Automations pickers),
access checks, Share and unshare through the team library, and the legacy
rule for items created before the change.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_unshared_library_access_mongodb.py
"""

import os
import uuid
from types import SimpleNamespace

import pytest

from app.models.library import Library, LibraryItem, LibraryScope
from app.models.search_set import SearchSet
from app.models.team import Team, TeamMembership
from app.models.user import User
from app.models.workflow import Workflow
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


async def test_a_new_unshared_set_is_hidden_from_a_teammate(mongo_client):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    assert ss.legacy_team_visibility is False

    assert "Budget fields" in await _titles(u["author"])
    assert "Budget fields" not in await _titles(u["mate"])
    assert "Budget fields" not in await _titles(u["mate"], scope="team")
    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"]) is None
    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"], manage=True) is None


async def test_a_team_admin_keeps_full_access_to_an_unshared_set(mongo_client):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)

    assert await access_control.get_authorized_search_set(ss.uuid, u["lead"]) is not None
    assert await access_control.get_authorized_search_set(ss.uuid, u["lead"], manage=True) is not None
    # The picker follows the Library's Team tab, which does not list it.
    assert "Budget fields" not in await _titles(u["lead"])


async def test_sharing_a_set_shows_the_shared_copy_and_unsharing_hides_it(mongo_client):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    entry = await _personal_entry(u["author"], ss.id)

    await library_service.share_to_team(str(entry.id), u["author"], team_id)
    copy = await SearchSet.find_one(SearchSet.title == "Budget fields (Copy)")
    assert copy is not None and copy.legacy_team_visibility is False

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


async def test_filing_the_set_itself_in_the_team_library_shares_it(mongo_client):
    team_id, u = await _setup()
    ss = await search_set_service.create_search_set("Budget fields", "author", "extraction", team_id=team_id)
    team_lib = await library_service.get_or_create_team_library("author", team_id)

    assert await library_service.add_item(str(team_lib.id), u["author"], str(ss.id), "search_set")
    assert "Budget fields" in await _titles(u["mate"])
    assert await access_control.get_authorized_search_set(ss.uuid, u["mate"]) is not None


async def test_a_legacy_team_stamped_set_stays_visible_to_the_team(mongo_client):
    team_id, u = await _setup()
    coll = SearchSet.get_motor_collection()
    # As an older release wrote it: no legacy_team_visibility field.
    await coll.insert_one({
        "title": "Old fields", "uuid": "old-ss", "status": "active", "set_type": "extraction",
        "user_id": "author", "team_id": team_id, "is_global": False, "verified": False,
    })
    await coll.insert_one({
        "title": "Old personal", "uuid": "old-personal", "status": "active", "set_type": "extraction",
        "user_id": "author", "team_id": None,
    })

    marked = await team_visibility.mark_legacy_team_visibility(coll.database)
    assert marked["search_set"] == 1
    assert (await coll.find_one({"uuid": "old-ss"}))["legacy_team_visibility"] is True
    assert (await coll.find_one({"uuid": "old-personal"}))["legacy_team_visibility"] is False

    assert "Old fields" in await _titles(u["mate"])
    assert "Old personal" not in await _titles(u["mate"])
    assert await access_control.get_authorized_search_set("old-ss", u["mate"]) is not None
    # Legacy keeps view as it was; edit/delete is still the creator or a team admin.
    assert await access_control.get_authorized_search_set("old-ss", u["mate"], manage=True) is None
    assert await access_control.get_authorized_search_set("old-ss", u["lead"], manage=True) is not None


async def test_the_backfill_never_marks_an_item_created_since(mongo_client):
    team_id, _ = await _setup()
    ss = await search_set_service.create_search_set("New fields", "author", "extraction", team_id=team_id)
    wf = await workflow_service.create_workflow("New flow", "author", team_id=team_id)
    db = SearchSet.get_motor_collection().database

    assert await team_visibility.mark_legacy_team_visibility(db) == {"search_set": 0, "workflow": 0}
    assert (await SearchSet.get(ss.id)).legacy_team_visibility is False
    assert (await Workflow.get(wf.id)).legacy_team_visibility is False


# ---------------------------------------------------------------------------
# Workflows
# ---------------------------------------------------------------------------


async def test_a_new_unshared_workflow_is_hidden_from_a_teammate(mongo_client):
    team_id, u = await _setup()
    wf = await workflow_service.create_workflow("Intake", "author", team_id=team_id)

    assert "Intake" in await _names(u["author"])
    assert "Intake" not in await _names(u["mate"])
    assert await workflow_service.count_workflows(u["mate"]) == 0
    assert await access_control.get_authorized_workflow(str(wf.id), u["mate"]) is None
    assert await access_control.get_authorized_workflow(str(wf.id), u["lead"]) is not None
    assert await access_control.get_authorized_workflow(str(wf.id), u["lead"], manage=True) is not None


async def test_sharing_a_workflow_shows_it_and_unsharing_hides_it(mongo_client):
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


async def test_a_legacy_team_stamped_workflow_stays_visible_to_the_team(mongo_client):
    team_id, u = await _setup()
    coll = Workflow.get_motor_collection()
    res = await coll.insert_one({"name": "Old flow", "user_id": "author", "team_id": team_id, "steps": []})
    await team_visibility.mark_legacy_team_visibility(coll.database)

    assert "Old flow" in await _names(u["mate"])
    assert await access_control.get_authorized_workflow(str(res.inserted_id), u["mate"]) is not None
    assert await access_control.get_authorized_workflow(str(res.inserted_id), u["mate"], manage=True) is None


# ---------------------------------------------------------------------------
# Chat's listing and run tools
# ---------------------------------------------------------------------------


def _ctx(user: User, team_id: str):
    return SimpleNamespace(deps=SimpleNamespace(user=user, user_id=user.user_id, team_id=team_id))


async def test_chat_listings_follow_the_library(mongo_client):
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
