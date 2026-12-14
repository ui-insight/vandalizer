"""Who may see a teammate's workflow or extraction by its team stamp (#1164).

A new item is stamped with its creator's current team whether or not it is
shared. The stamp alone now lets in its creator and the team's owners and
admins; plain members see it once it is shared to the team library, unless
it is a legacy item (created before the change), which stays as it was.
The library path and the real-Mongo listings are covered in
tests/integration/test_unshared_library_access_mongodb.py.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.library import LibraryItemKind
from app.services import access_control as ac
from app.services import team_visibility

TEAM = "64b0000000000000000000aa"


def _user(user_id: str, is_admin: bool = False):
    return SimpleNamespace(user_id=user_id, is_admin=is_admin)


def _access(role: str | None):
    if role is None:
        return ac.TeamAccessContext()
    return ac.TeamAccessContext(team_object_ids={TEAM}, roles_by_object_id={TEAM: role})


def _item(legacy: bool, **kw):
    base = dict(user_id="author", team_id=TEAM, is_global=False, legacy_team_visibility=legacy)
    return SimpleNamespace(**{**base, **kw})


CASES = [
    # (who, role, legacy, can view, can manage)
    ("author", "member", False, True, True),
    ("author", "member", True, True, True),
    ("lead", "owner", False, True, True),
    ("lead", "admin", False, True, True),
    ("lead", "admin", True, True, True),
    ("mate", "member", False, False, False),
    ("mate", "member", True, True, False),
    ("stranger", None, False, False, False),
    ("stranger", None, True, False, False),
]


@pytest.mark.parametrize("who,role,legacy,view,manage", CASES)
def test_search_set_rule(who, role, legacy, view, manage):
    ss, user, access = _item(legacy), _user(who), _access(role)
    assert ac.can_view_search_set(ss, user, team_access=access) is view
    assert ac.can_manage_search_set(ss, user, team_access=access) is manage


@pytest.mark.parametrize("who,role,legacy,view,manage", CASES)
def test_workflow_rule(who, role, legacy, view, manage):
    wf, user, access = _item(legacy), _user(who), _access(role)
    assert ac.can_view_workflow(wf, user, access) is view
    assert ac.can_manage_workflow(wf, user, access) is manage


def test_a_site_admin_keeps_access_where_the_route_allows_it():
    admin = _user("root", is_admin=True)
    assert ac.can_view_search_set(_item(False), admin, allow_admin=True, team_access=_access(None))
    assert ac.can_view_workflow(_item(False), admin, _access(None), allow_admin=True)
    assert not ac.can_view_workflow(_item(False), admin, _access(None))


def test_a_global_set_stays_visible_to_everyone():
    assert ac.can_view_search_set(_item(False, is_global=True), _user("stranger"), team_access=_access(None))


def test_an_unstamped_item_is_its_creators_only():
    item = _item(True, team_id=None)
    assert not ac.can_view_search_set(item, _user("mate"), team_access=_access("member"))
    assert not ac.can_view_workflow(item, _user("lead"), _access("admin"))


def test_a_new_item_defaults_to_the_strict_rule():
    """Every creation path gets the strict rule without opting in, so one that
    is never told about it fails closed."""
    from app.models.search_set import SearchSet
    from app.models.workflow import Workflow

    assert SearchSet.model_fields["legacy_team_visibility"].default is False
    assert Workflow.model_fields["legacy_team_visibility"].default is False


@pytest.mark.asyncio
async def test_team_clauses_are_legacy_items_plus_what_the_team_library_holds():
    shared = ["obj1", "obj2"]
    with patch.object(team_visibility, "team_shared_object_ids", AsyncMock(return_value=shared)):
        clauses = await team_visibility.team_visible_clauses(TEAM, LibraryItemKind.SEARCH_SET)
    assert clauses == [
        {"team_id": TEAM, "legacy_team_visibility": True},
        {"_id": {"$in": shared}},
    ]
    assert await team_visibility.team_visible_clauses(None, LibraryItemKind.WORKFLOW) == []


@pytest.mark.asyncio
async def test_team_clauses_without_shared_items_are_the_legacy_ones_only():
    with patch.object(team_visibility, "team_shared_object_ids", AsyncMock(return_value=[])):
        clauses = await team_visibility.team_visible_clauses(TEAM, LibraryItemKind.WORKFLOW)
    assert clauses == [{"team_id": TEAM, "legacy_team_visibility": True}]


@pytest.mark.asyncio
async def test_list_search_sets_no_longer_lists_by_team_stamp_alone():
    from app.services import search_set_service

    captured = {}

    def _find(query):
        captured["query"] = query
        q = MagicMock()
        q.skip.return_value.limit.return_value.to_list = AsyncMock(return_value=[])
        return q

    user = SimpleNamespace(user_id="mate", current_team=TEAM)
    clauses = [{"team_id": TEAM, "legacy_team_visibility": True}, {"_id": {"$in": ["obj1"]}}]
    with (
        patch.object(team_visibility, "team_visible_clauses", AsyncMock(return_value=clauses)),
        patch.object(search_set_service, "SearchSet") as SS,
    ):
        SS.find = MagicMock(side_effect=_find)
        await search_set_service.list_search_sets(user=user)
        assert captured["query"] == {"$or": [{"user_id": "mate", "team_id": {"$in": [TEAM, None]}}, *clauses]}
        assert {"team_id": TEAM} not in captured["query"]["$or"]

        await search_set_service.list_search_sets(user=user, scope="team")
        assert captured["query"] == {"$or": clauses, "user_id": {"$ne": "mate"}}


@pytest.mark.asyncio
async def test_the_startup_backfill_marks_only_documents_without_the_field():
    calls = []

    class _Coll:
        def __init__(self, name):
            self.name = name

        async def update_many(self, flt, update):
            calls.append((self.name, flt, update))
            return SimpleNamespace(modified_count=2)

    db = {name: _Coll(name) for name in ("search_set", "workflow")}
    counts = await team_visibility.mark_legacy_team_visibility(db)
    assert counts == {"search_set": 2, "workflow": 2}
    for name in ("search_set", "workflow"):
        stamped, rest = [c for c in calls if c[0] == name]
        assert stamped[1] == {"legacy_team_visibility": {"$exists": False}, "team_id": {"$nin": [None, ""]}}
        assert stamped[2] == {"$set": {"legacy_team_visibility": True}}
        assert rest[1] == {"legacy_team_visibility": {"$exists": False}}
        assert rest[2] == {"$set": {"legacy_team_visibility": False}}
