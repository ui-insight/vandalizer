"""Who may edit or delete a Skill, formatter or extraction.

Membership of the item's team used to be enough, and so was bookmarking the
item into your own library. Manage is now the creator, an owner/admin of the
item's team, or a site admin where the route allows it; everyone who can see
the item can still open, run and clone it.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.library import LibraryItemKind, LibraryScope
from app.services import access_control as ac
from app.services import library_service

OID = "64b000000000000000000001"


def _find(result):
    query = MagicMock()
    query.to_list = AsyncMock(return_value=result)
    return query


def _user(user_id="member", is_admin=False):
    return SimpleNamespace(user_id=user_id, is_admin=is_admin, is_examiner=False, current_team=None)


def _search_set(**kw):
    base = dict(id=OID, uuid="ss-1", user_id="owner1", team_id="team-1", is_global=False, verified=False)
    return SimpleNamespace(**{**base, **kw})


def _access(role):
    return ac.TeamAccessContext(team_uuids={"team-1"}, roles_by_uuid={"team-1": role})


def _access_by_object_id(role):
    """Older items are stamped with the team's ObjectId instead of its uuid."""
    return ac.TeamAccessContext(team_object_ids={OID_TEAM}, roles_by_object_id={OID_TEAM: role})


OID_TEAM = "64b0000000000000000000aa"

# Team ObjectId (as a library stores it) -> team uuid (as an item may store it).
TEAM_UUIDS = {"team-1-oid": "team-1"}


def _library_models(library):
    items = MagicMock()
    items.find = MagicMock(return_value=_find([SimpleNamespace(id="li", kind=LibraryItemKind.SEARCH_SET, item_id=OID)] if library else []))
    libraries = MagicMock()
    libraries.find = MagicMock(return_value=_find([library] if library else []))
    teams = MagicMock()
    teams.get = AsyncMock(side_effect=lambda team: SimpleNamespace(uuid=TEAM_UUIDS.get(team, team)))
    return items, libraries, teams


async def _authorized(user, ss, access, library, *, manage, by_id=False, allow_admin=False):
    SS = MagicMock()
    SS.find_one = AsyncMock(return_value=ss)
    SS.get = AsyncMock(return_value=ss)
    items, libraries, teams = _library_models(library)
    with (
        patch("app.models.search_set.SearchSet", SS),
        patch.object(ac, "LibraryItem", items),
        patch.object(ac, "Library", libraries),
        patch.object(ac, "Team", teams),
        patch.object(ac, "get_team_access_context", AsyncMock(return_value=access)),
        patch.object(ac, "has_open_verification_review_access", AsyncMock(return_value=False)),
        patch.object(ac, "_verified_library_item_visible", AsyncMock(return_value=True)),
    ):
        if by_id:
            return await ac.get_authorized_search_set_by_id(OID, user, manage=manage, allow_admin=allow_admin)
        return await ac.get_authorized_search_set("ss-1", user, manage=manage, allow_admin=allow_admin)


PERSONAL = SimpleNamespace(scope=LibraryScope.PERSONAL, owner_user_id="member", team=None, items=["li"])
TEAM = SimpleNamespace(scope=LibraryScope.TEAM, owner_user_id="owner1", team="team-1", items=["li"])
VERIFIED = SimpleNamespace(scope=LibraryScope.VERIFIED, owner_user_id=None, team=None, items=["li"])
# A team library of a team the member owns, not the item's team.
OTHER_TEAM = SimpleNamespace(scope=LibraryScope.TEAM, owner_user_id="member", team="team-2", items=["li"])

LIBRARIES = [None, PERSONAL, TEAM]
LIBRARY_IDS = ["no bookmark", "own personal bookmark", "team library entry"]


# ---------------------------------------------------------------------------
# can_manage_search_set (the rule itself)
# ---------------------------------------------------------------------------


def test_a_team_member_cannot_manage_a_teammates_item_but_can_view_it():
    ss = _search_set()
    assert ac.can_manage_search_set(ss, _user(), team_access=_access("member")) is False
    assert ac.can_view_search_set(ss, _user(), team_access=_access("member")) is True


def test_a_member_by_team_object_id_cannot_manage_it():
    ss = _search_set(team_id=OID_TEAM)
    assert ac.can_manage_search_set(ss, _user(), team_access=_access_by_object_id("member")) is False


@pytest.mark.parametrize("role", ["owner", "admin"])
def test_a_team_owner_or_admin_can_manage_it(role):
    assert ac.can_manage_search_set(_search_set(), _user("lead"), team_access=_access(role)) is True
    ss = _search_set(team_id=OID_TEAM)
    assert ac.can_manage_search_set(ss, _user("lead"), team_access=_access_by_object_id(role)) is True


def test_the_creator_can_manage_it_without_team_context():
    assert ac.can_manage_search_set(_search_set(), _user("owner1")) is True


def test_an_admin_of_another_team_cannot_manage_it():
    access = ac.TeamAccessContext(team_uuids={"team-2"}, roles_by_uuid={"team-2": "admin"})
    assert ac.can_manage_search_set(_search_set(), _user("lead"), team_access=access) is False


def test_an_item_with_no_team_is_its_creators_alone():
    ss = _search_set(team_id=None)
    assert ac.can_manage_search_set(ss, _user("lead"), team_access=_access("owner")) is False


def test_a_site_admin_manages_it_only_where_the_route_allows():
    admin = _user("root", is_admin=True)
    assert ac.can_manage_search_set(_search_set(), admin, allow_admin=True) is True
    assert ac.can_manage_search_set(_search_set(), admin, allow_admin=False) is False


# ---------------------------------------------------------------------------
# get_authorized_search_set / _by_id (rule + library-backed access)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("by_id", [False, True], ids=["by uuid", "by id"])
@pytest.mark.parametrize("library", LIBRARIES, ids=LIBRARY_IDS)
async def test_a_member_cannot_manage_a_teammates_item_however_it_is_reached(library, by_id):
    ss = _search_set()
    assert await _authorized(_user(), ss, _access("member"), library, manage=True, by_id=by_id) is None
    assert await _authorized(
        _user(), ss, _access("member"), library, manage=True, by_id=by_id, allow_admin=True,
    ) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("library", LIBRARIES, ids=LIBRARY_IDS)
async def test_a_member_can_still_open_it_by_uuid(library):
    ss = _search_set()
    assert await _authorized(_user(), ss, _access("member"), library, manage=False) is ss


@pytest.mark.asyncio
@pytest.mark.parametrize("by_id", [False, True], ids=["by uuid", "by id"])
@pytest.mark.parametrize("library", LIBRARIES, ids=LIBRARY_IDS)
@pytest.mark.parametrize("who,access", [
    (_user("owner1"), _access("member")),
    (_user("lead"), _access("admin")),
    (_user("lead"), _access("owner")),
], ids=["creator", "team admin", "team owner"])
async def test_the_creator_and_team_admins_can_manage_it(who, access, library, by_id):
    ss = _search_set()
    assert await _authorized(who, ss, access, library, manage=True, by_id=by_id) is ss


@pytest.mark.asyncio
@pytest.mark.parametrize("by_id", [False, True], ids=["by uuid", "by id"])
@pytest.mark.parametrize("library", LIBRARIES, ids=LIBRARY_IDS)
async def test_a_site_admin_manages_it_where_the_route_allows(library, by_id):
    admin = _user("root", is_admin=True)
    ss = _search_set()
    no_teams = ac.TeamAccessContext()
    assert await _authorized(admin, ss, no_teams, library, manage=True, by_id=by_id, allow_admin=True) is ss
    if library is None:
        assert await _authorized(admin, ss, no_teams, library, manage=True, by_id=by_id) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("by_id", [False, True], ids=["by uuid", "by id"])
@pytest.mark.parametrize("library", [PERSONAL, VERIFIED], ids=["own personal bookmark", "verified library"])
@pytest.mark.parametrize("role", ["member", "owner"])
async def test_a_bookmark_of_a_verified_catalog_item_does_not_make_it_yours(library, role, by_id):
    ss = _search_set(user_id="system", team_id=None, verified=True, is_global=True)
    access = _access(role)
    assert await _authorized(_user(), ss, access, library, manage=True, by_id=by_id) is None
    if not by_id:
        # Still viewable (it is global).
        assert await _authorized(_user(), ss, access, library, manage=False) is ss


@pytest.mark.asyncio
@pytest.mark.parametrize("by_id", [False, True], ids=["by uuid", "by id"])
async def test_filing_it_in_a_team_you_own_does_not_let_you_manage_it(by_id):
    ss = _search_set()
    access = ac.TeamAccessContext(
        team_uuids={"team-1", "team-2"},
        roles_by_uuid={"team-1": "member", "team-2": "owner"},
    )
    assert await _authorized(_user(), ss, access, OTHER_TEAM, manage=True, by_id=by_id) is None
    assert await _authorized(_user(), ss, access, OTHER_TEAM, manage=False, by_id=by_id) is ss


@pytest.mark.asyncio
@pytest.mark.parametrize("item_team,library_team,allowed", [
    ("team-1", "team-1", True),        # same team, same spelling
    ("team-1", "team-1-oid", True),    # item names its team by uuid, the library by ObjectId
    ("team-1", "team-2", False),       # another team's library
    (None, "team-2", False),           # an item with no team, filed in a team library
])
async def test_only_the_library_of_the_items_own_team_counts_toward_manage(item_team, library_team, allowed):
    access = ac.TeamAccessContext(
        team_uuids={"team-1", "team-2"},
        team_object_ids={"team-1-oid"},
        roles_by_uuid={"team-1": "admin", "team-2": "owner"},
        roles_by_object_id={"team-1-oid": "admin"},
    )
    library = SimpleNamespace(scope=LibraryScope.TEAM, owner_user_id="x", team=library_team, items=["li"])
    items, libraries, teams = _library_models(library)
    with patch.object(ac, "LibraryItem", items), patch.object(ac, "Library", libraries), patch.object(ac, "Team", teams):
        got = await ac.has_library_backed_object_access(
            "search_set", OID, _user("lead"), access, manage=True, object_team_id=item_team,
        )
        seen = await ac.has_library_backed_object_access(
            "search_set", OID, _user("lead"), access, manage=False, object_team_id=item_team,
        )
    assert got is allowed
    assert seen is True


# ---------------------------------------------------------------------------
# Workflows share has_library_backed_object_access
# ---------------------------------------------------------------------------


def _workflow(**kw):
    base = dict(id=OID, user_id="owner1", team_id="team-1", verified=False, share_token=None)
    return SimpleNamespace(**{**base, **kw})


async def _authorized_workflow(user, wf, access, library, *, manage):
    WF = MagicMock()
    WF.get = AsyncMock(return_value=wf)
    items, libraries, teams = _library_models(library)
    with (
        patch("app.models.workflow.Workflow", WF),
        patch.object(ac, "LibraryItem", items),
        patch.object(ac, "Library", libraries),
        patch.object(ac, "Team", teams),
        patch.object(ac, "has_open_verification_review_access", AsyncMock(return_value=False)),
    ):
        return await ac.get_authorized_workflow(OID, user, manage=manage, team_access=access)


@pytest.mark.asyncio
@pytest.mark.parametrize("library", [PERSONAL, OTHER_TEAM], ids=["own personal bookmark", "another team's library"])
async def test_bookmarking_a_workflow_does_not_let_a_member_manage_it(library):
    wf = _workflow()
    access = ac.TeamAccessContext(
        team_uuids={"team-1", "team-2"},
        roles_by_uuid={"team-1": "member", "team-2": "owner"},
    )
    assert await _authorized_workflow(_user(), wf, access, library, manage=True) is None
    assert await _authorized_workflow(_user(), wf, access, library, manage=False) is wf


@pytest.mark.asyncio
@pytest.mark.parametrize("who,access,library", [
    (_user("owner1"), _access("member"), None),
    (_user("lead"), _access("admin"), None),
    (_user("lead"), _access("owner"), TEAM),
], ids=["creator", "team admin", "team owner via team library"])
async def test_a_workflows_creator_and_its_team_admins_still_manage_it(who, access, library):
    wf = _workflow()
    assert await _authorized_workflow(who, wf, access, library, manage=True) is wf


# ---------------------------------------------------------------------------
# Library rows carry the edit right
# ---------------------------------------------------------------------------


def _ss_doc(**kw):
    base = dict(title="Award review", extraction_config={}, set_type="prompt", uuid="ss-1",
                user_id="owner1", team_id="team-1", is_global=False)
    return SimpleNamespace(**{**base, **kw})


def _library_item():
    return SimpleNamespace(
        id="li", item_id=OID, kind=LibraryItemKind.SEARCH_SET, tags=[], note=None, folder=None,
        pinned=False, favorited=False, verified=False, added_by_user_id="member",
        created_at=None, last_used_at=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("who,access,can_edit", [
    (_user("member"), _access("member"), False),
    (_user("owner1"), _access("member"), True),
    (_user("lead"), _access("admin"), True),
    (_user("lead"), _access("owner"), True),
    (_user("root", is_admin=True), ac.TeamAccessContext(), True),
], ids=["member", "creator", "team admin", "team owner", "site admin"])
async def test_library_rows_say_whether_the_user_may_edit(who, access, can_edit):
    row = await library_service._dereference_item(_library_item(), who, access, target=_ss_doc())
    assert row["can_edit_underlying"] is can_edit


@pytest.mark.asyncio
async def test_a_row_returned_after_pinning_keeps_the_creators_edit_rights():
    """Pin, favorite and tag return the row that replaces the listed one."""
    user = _user("owner1")
    item = SimpleNamespace(id="li")
    deref = AsyncMock(return_value={"can_edit_underlying": True})
    access = _access("member")
    with (
        patch.object(library_service, "_dereference_item", deref),
        patch.object(library_service.access_control, "get_team_access_context", AsyncMock(return_value=access)),
    ):
        row = await library_service._dereference_for(item, user)
    assert row == {"can_edit_underlying": True}
    deref.assert_awaited_once_with(item, user, access)
