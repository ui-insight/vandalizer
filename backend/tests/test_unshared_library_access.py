"""Who may see a teammate's workflow or extraction by its team stamp (#1164).

A new item is stamped with its creator's current team whether or not it is
shared. The stamp alone now lets in its creator and the team's owners and
admins; plain members see it once it is shared to the team library, unless
it is a legacy item: made (by its ObjectId) before the cutoff recorded once
when this rule first ran. The library path and the real-Mongo listings are
covered in tests/integration/test_unshared_library_access_mongodb.py.
"""

import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bson import ObjectId

from app.models.library import LibraryItemKind
from app.services import access_control as ac
from app.services import team_visibility

TEAM = "64b0000000000000000000aa"
CUTOFF = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
OLD_ID = ObjectId.from_datetime(CUTOFF - datetime.timedelta(days=30))
NEW_ID = ObjectId.from_datetime(CUTOFF + datetime.timedelta(days=1))


def _user(user_id: str, is_admin: bool = False):
    return SimpleNamespace(user_id=user_id, is_admin=is_admin)


def _access(role: str | None, cutoff=CUTOFF):
    if role is None:
        return ac.TeamAccessContext(legacy_cutoff=cutoff)
    return ac.TeamAccessContext(team_object_ids={TEAM}, roles_by_object_id={TEAM: role}, legacy_cutoff=cutoff)


def _item(legacy: bool, **kw):
    base = dict(id=OLD_ID if legacy else NEW_ID, user_id="author", team_id=TEAM, is_global=False)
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


def test_without_a_cutoff_nothing_is_legacy():
    """A context whose cutoff could not be read fails closed for members."""
    assert not ac.can_view_search_set(_item(True), _user("mate"), team_access=_access("member", cutoff=None))
    assert ac.can_view_search_set(_item(True), _user("lead"), team_access=_access("admin", cutoff=None))


# ---------------------------------------------------------------------------
# Review fixes (a) and (b): legacy is decided by the item's id and the
# recorded cutoff, which no save, older replica or rollback can change.
# ---------------------------------------------------------------------------


def test_a_save_by_any_process_cannot_change_whether_an_item_is_legacy():
    """(a) There is no stored flag a worker's save could write as False: the
    answer comes from the item's _id, which a save never changes."""
    from app.models.search_set import SearchSet
    from app.models.workflow import Workflow

    assert "legacy_team_visibility" not in SearchSet.model_fields
    assert "legacy_team_visibility" not in Workflow.model_fields
    old = _item(True)
    old.title = "edited and saved later"
    assert team_visibility.is_legacy(old, CUTOFF)


def test_an_item_created_after_the_cutoff_is_never_legacy():
    """(b) An item made after the cutoff, e.g. by an older replica still
    running during a deploy, or during a rollback, stays new however often
    processes restart, because the cutoff is never moved."""
    assert not team_visibility.is_legacy(_item(False), CUTOFF)
    assert not team_visibility.is_legacy(SimpleNamespace(id=None, team_id=TEAM), CUTOFF)
    assert not team_visibility.is_legacy(SimpleNamespace(id="not-an-oid", team_id=TEAM), CUTOFF)


class _Migrations:
    """An app_migrations collection with Mongo's upserting $setOnInsert."""

    def __init__(self, fail_times: int = 0):
        self.docs: dict = {}
        self.fail_times = fail_times
        self.writes = 0

    async def update_one(self, flt, update, upsert=False):
        self.writes += 1
        if self.fail_times:
            self.fail_times -= 1
            raise RuntimeError("mongo unreachable")
        assert set(update) == {"$setOnInsert"}, "the cutoff is only ever inserted, never moved"
        if flt["_id"] not in self.docs and upsert:
            self.docs[flt["_id"]] = {"_id": flt["_id"], **update["$setOnInsert"]}

    async def find_one(self, flt):
        return self.docs.get(flt["_id"])


def _db(coll):
    return {team_visibility.MIGRATIONS_COLLECTION: coll}


@pytest.mark.asyncio
async def test_the_cutoff_is_recorded_once_and_never_moved(monkeypatch):
    coll = _Migrations()
    monkeypatch.setattr(team_visibility, "_cutoff", None)
    first = await team_visibility.ensure_cutoff(_db(coll))

    # A later process start (a fresh process: nothing cached) reads it back.
    monkeypatch.setattr(team_visibility, "_cutoff", None)
    assert await team_visibility.ensure_cutoff(_db(coll)) == first
    assert list(coll.docs) == [team_visibility.CUTOFF_ID]

    # A record another process wrote first wins, earlier or later.
    for other in (CUTOFF, CUTOFF + datetime.timedelta(days=400)):
        monkeypatch.setattr(team_visibility, "_cutoff", None)
        coll.docs[team_visibility.CUTOFF_ID]["cutoff"] = other.replace(tzinfo=None)  # Mongo returns naive UTC
        assert await team_visibility.ensure_cutoff(_db(coll)) == other


@pytest.mark.asyncio
async def test_recording_is_retried_briefly_then_startup_fails(monkeypatch):
    monkeypatch.setattr(team_visibility, "_cutoff", None)
    sleep = AsyncMock()
    monkeypatch.setattr(team_visibility.asyncio, "sleep", sleep)

    coll = _Migrations(fail_times=2)
    cutoff = await team_visibility.record_cutoff_or_fail(_db(coll), attempts=3)
    assert cutoff == team_visibility._cutoff and coll.writes == 3

    monkeypatch.setattr(team_visibility, "_cutoff", None)
    down = _Migrations(fail_times=99)
    with pytest.raises(RuntimeError, match="refusing to start"):
        await team_visibility.record_cutoff_or_fail(_db(down), attempts=3)
    assert down.writes == 3
    assert team_visibility._cutoff is None


@pytest.mark.asyncio
async def test_get_cutoff_never_records_it(monkeypatch):
    """Only init_db writes the cutoff. Code that runs without it (scripts,
    tests) reads the stored value, or treats nothing as legacy."""
    coll = _Migrations()
    collection = SimpleNamespace(database=_db(coll))
    monkeypatch.setattr(team_visibility, "_cutoff", None)
    with patch("app.models.search_set.SearchSet.get_motor_collection", return_value=collection):
        assert await team_visibility.get_cutoff() is None
        assert coll.writes == 0 and coll.docs == {}

        coll.docs[team_visibility.CUTOFF_ID] = {"_id": team_visibility.CUTOFF_ID, "cutoff": CUTOFF.replace(tzinfo=None)}
        assert await team_visibility.get_cutoff() == CUTOFF
    assert coll.writes == 0


@pytest.mark.asyncio
async def test_an_unreadable_cutoff_treats_nothing_as_legacy(monkeypatch):
    monkeypatch.setattr(team_visibility, "_cutoff", None)
    with patch("app.models.search_set.SearchSet.get_motor_collection", side_effect=RuntimeError("not initialized")):
        cutoff = await team_visibility.get_cutoff()
    assert cutoff is None
    assert not team_visibility.is_legacy(_item(True), cutoff)


def _init_db_without_mongo(monkeypatch):
    from app import database

    monkeypatch.setattr(database, "_beanie_inited", True)
    monkeypatch.setattr(database, "_rebind_models", lambda db: True)
    return database, SimpleNamespace(mongo_host="mongodb://localhost:1", mongo_db="x")


@pytest.mark.asyncio
async def test_init_db_records_the_cutoff_in_every_process(monkeypatch):
    """Web and Celery alike: workers call init_db(skip_indexes=True), and the
    cutoff must exist before either creates an item."""
    database, settings = _init_db_without_mongo(monkeypatch)
    record = AsyncMock()
    monkeypatch.setattr(team_visibility, "record_cutoff_or_fail", record)
    with patch.object(database, "AsyncIOMotorClient", MagicMock()):
        await database.init_db(settings, skip_indexes=True)
    record.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_process_that_cannot_record_the_cutoff_does_not_start(monkeypatch):
    database, settings = _init_db_without_mongo(monkeypatch)
    monkeypatch.setattr(
        team_visibility, "record_cutoff_or_fail",
        AsyncMock(side_effect=RuntimeError("Could not record the team-visibility cutoff; refusing to start")),
    )
    rebind = MagicMock(return_value=True)
    monkeypatch.setattr(database, "_rebind_models", rebind)
    with patch.object(database, "AsyncIOMotorClient", MagicMock()), pytest.raises(RuntimeError, match="refusing"):
        await database.init_db(settings, skip_indexes=True)
    rebind.assert_not_called()  # it never got as far as serving


# ---------------------------------------------------------------------------
# Listings
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_team_clauses_are_legacy_items_plus_what_the_team_library_holds(monkeypatch):
    monkeypatch.setattr(team_visibility, "_cutoff", CUTOFF)
    shared = ["obj1", "obj2"]
    with patch.object(team_visibility, "team_shared_object_ids", AsyncMock(return_value=shared)):
        clauses = await team_visibility.team_visible_clauses(TEAM, LibraryItemKind.SEARCH_SET)
    assert clauses == [
        {"team_id": TEAM, "_id": {"$lt": ObjectId.from_datetime(CUTOFF - team_visibility.SKEW_MARGIN)}},
        {"_id": {"$in": shared}},
    ]
    assert await team_visibility.team_visible_clauses(None, LibraryItemKind.WORKFLOW) == []


@pytest.mark.asyncio
async def test_team_clauses_without_a_cutoff_or_shared_items_match_nothing(monkeypatch):
    monkeypatch.setattr(team_visibility, "_cutoff", None)
    with (
        patch.object(team_visibility, "team_shared_object_ids", AsyncMock(return_value=[])),
        patch("app.models.search_set.SearchSet.get_motor_collection", side_effect=RuntimeError("down")),
    ):
        clauses = await team_visibility.team_visible_clauses(TEAM, LibraryItemKind.WORKFLOW)
    assert clauses == [{"_id": {"$in": []}}]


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
    clauses = [{"team_id": TEAM, "_id": {"$lt": OLD_ID}}, {"_id": {"$in": ["obj1"]}}]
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
async def test_an_item_made_in_the_same_second_as_the_cutoff_is_new(monkeypatch):
    """An ObjectId keeps whole seconds; the cutoff is recorded the same way,
    so an item made in the second the rule began is on the strict side."""
    monkeypatch.setattr(team_visibility, "_cutoff", None)
    coll = _Migrations()
    cutoff = await team_visibility.ensure_cutoff({team_visibility.MIGRATIONS_COLLECTION: coll})
    assert cutoff.microsecond == 0
    same_second = SimpleNamespace(id=ObjectId.from_datetime(cutoff), team_id=TEAM)
    assert not team_visibility.is_legacy(same_second, cutoff)
    monkeypatch.setattr(team_visibility, "_cutoff", None)


def test_an_item_made_within_the_skew_margin_of_the_cutoff_is_new():
    """A replica whose clock runs behind makes ids that read earlier than the
    cutoff; within SKEW_MARGIN they count as new, the strict side."""
    def at(delta):
        return SimpleNamespace(id=ObjectId.from_datetime(CUTOFF + delta), team_id="t1")

    assert not team_visibility.is_legacy(at(-datetime.timedelta(seconds=30)), CUTOFF)
    assert not team_visibility.is_legacy(at(-team_visibility.SKEW_MARGIN + datetime.timedelta(seconds=1)), CUTOFF)
    assert team_visibility.is_legacy(at(-team_visibility.SKEW_MARGIN - datetime.timedelta(seconds=1)), CUTOFF)
    bound = team_visibility.legacy_id_bound(CUTOFF)
    assert bound.generation_time == CUTOFF - team_visibility.SKEW_MARGIN
    assert not ObjectId.from_datetime(CUTOFF - datetime.timedelta(seconds=30)) < bound
