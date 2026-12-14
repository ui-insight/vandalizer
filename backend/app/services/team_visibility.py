"""Which of a team's workflows and extractions/Skills its members may see.

Every new workflow and SearchSet is stamped with its creator's current team
(``team_id``), shared or not. The stamp used to be read as "shared with the
team", so a teammate could find, open and run an item its owner had never
shared (#1164). The Library decides sharing instead: an item is shared to a
team when that team's library holds a bookmark pointing at it (Share files a
copy there; removing that entry unshares it).

Items that existed before this rule keep the old one, so nothing anyone uses
today disappears. Which items those are is decided from data no later code
can change:

* the **cutoff**, the time the first process running this code started
  (web or Celery, recorded from ``init_db``), in the ``app_migrations``
  collection. Later processes never move it, except one that started before
  it was written (its first write failed), which moves it back to its own
  start; and
* the time in the item's own ``_id``: a Mongo ObjectId records when it was
  made, and a clone, copy or import gets a new one.

A team-stamped item whose id predates the cutoff is **legacy**: every member
of its team sees it, as before. A save by any process, an older replica still
running during a deploy, a rollback and a later re-upgrade all leave both
values alone, so none of them can turn a legacy item into a new one or the
other way round. An item an older replica creates after the cutoff is new,
which is the strict side.

Who sees an item, then:

* its creator, a site admin where the route allows it, and an owner or admin
  of its stamped team (``access_control.can_view_*``);
* any member of its stamped team, when the item is legacy;
* anyone who can see a library that holds it, e.g. members of a team whose
  library it is shared to (``access_control.has_library_backed_object_access``).

Listings (Library pickers, chat's listing tools) show the creator's own items
plus the items shared to the current team's library, plus the team's legacy
items. They do not show team admins every member's unshared work: admins can
still open it, but a picker follows the Library's Team tab.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any, cast

from beanie import PydanticObjectId
from beanie.operators import In
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.models.library import Library, LibraryItem, LibraryItemKind, LibraryScope

logger = logging.getLogger(__name__)

MIGRATIONS_COLLECTION = "app_migrations"
CUTOFF_ID = "team_visibility_cutoff"

# The cutoff only ever moves earlier, and only in the rare case below, so a
# process keeps it after the first read.
_cutoff: datetime.datetime | None = None

# When this process began running this code (``note_process_start``, called
# first thing by ``init_db``). Whole seconds, rounded down.
_process_started: datetime.datetime | None = None


def _now_seconds() -> datetime.datetime:
    return datetime.datetime.now(tz=datetime.timezone.utc).replace(microsecond=0)


def note_process_start() -> datetime.datetime:
    """Remember when this process started, the first time it is called.

    Nothing can create an item before ``init_db`` runs, so this is no later
    than anything this process makes.
    """
    global _process_started
    if _process_started is None:
        _process_started = _now_seconds()
    return _process_started


def _utc(value: datetime.datetime) -> datetime.datetime:
    return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)


async def ensure_cutoff(db: AsyncIOMotorDatabase) -> datetime.datetime:
    """Record the cutoff if no process has yet, and return the stored one.

    The value written is when this process started, not when the write
    happens: if recording fails at startup and succeeds later, items this
    process made in between must still count as new. ``$min`` keeps the
    earliest start any process records, so the record only moves earlier,
    and only for a process that started before it was written (that gap);
    every process started afterwards leaves it as it is. Earlier is the
    strict side: it can only make an item new, never legacy. Two processes
    racing to create it both end up with the earlier value.
    """
    global _cutoff
    if _cutoff is not None:
        return _cutoff
    coll = db[MIGRATIONS_COLLECTION]
    # Whole seconds, as an ObjectId records them: an item made in the same
    # second as the cutoff then counts as new, the strict side.
    started = min(note_process_start(), _now_seconds())
    try:
        await coll.update_one({"_id": CUTOFF_ID}, {"$min": {"cutoff": started}}, upsert=True)
    except DuplicateKeyError:
        pass  # another process created it at the same moment; read theirs
    record = await coll.find_one({"_id": CUTOFF_ID})
    if not record:
        raise RuntimeError("The team-visibility cutoff was not recorded")
    _cutoff = _utc(record["cutoff"])
    return _cutoff


async def get_cutoff() -> datetime.datetime | None:
    """The cutoff, or None when it cannot be read (then nothing is legacy).

    ``init_db`` records it in every process before any request or task runs,
    so this normally answers from the cache. None fails closed: teammates
    lose legacy items until the database answers, but nothing is exposed.
    """
    if _cutoff is not None:
        return _cutoff
    try:
        from app.models.search_set import SearchSet

        db = cast(AsyncIOMotorDatabase, SearchSet.get_motor_collection().database)
        return await ensure_cutoff(db)
    except Exception:
        logger.warning("Could not read the team-visibility cutoff; treating no item as legacy", exc_info=True)
        return None


def _object_time(object_id: Any) -> datetime.datetime | None:
    if object_id is None:
        return None
    try:
        oid = object_id if isinstance(object_id, ObjectId) else ObjectId(str(object_id))
    except Exception:
        return None
    return oid.generation_time


def is_legacy(item: Any, cutoff: datetime.datetime | None) -> bool:
    """Whether a team-stamped *item* predates the cutoff (see module docstring)."""
    if cutoff is None or not getattr(item, "team_id", None):
        return False
    made = _object_time(getattr(item, "id", None))
    return made is not None and made < cutoff


def legacy_id_bound(cutoff: datetime.datetime) -> ObjectId:
    """Every ``_id`` below this was made before the cutoff."""
    return ObjectId.from_datetime(cutoff)


async def _team_oid(team_id: str) -> PydanticObjectId | None:
    from app.services.library_service import _resolve_team_oid

    try:
        return await _resolve_team_oid(team_id)
    except ValueError:
        return None


async def team_shared_object_ids(team_id: str | None, kind: LibraryItemKind) -> list[PydanticObjectId]:
    """The ids of the *kind* objects the team's library holds a bookmark for."""
    if not team_id:
        return []
    team_oid = await _team_oid(team_id)
    if team_oid is None:
        return []
    lib = await Library.find_one(Library.scope == LibraryScope.TEAM, Library.team == team_oid)
    if not lib or not lib.items:
        return []
    rows = await LibraryItem.find(In(LibraryItem.id, lib.items), LibraryItem.kind == kind).to_list()
    return list(dict.fromkeys(r.item_id for r in rows))


async def in_a_team_library_of(kind: LibraryItemKind, object_id: Any, team_object_ids: set[str]) -> bool:
    """Whether the library of any of these teams holds a bookmark for the object."""
    if not team_object_ids:
        return False
    try:
        oid = PydanticObjectId(str(object_id))
        teams = [PydanticObjectId(t) for t in team_object_ids]
    except Exception:
        return False
    rows = await LibraryItem.find(LibraryItem.item_id == oid, LibraryItem.kind == kind).to_list()
    if not rows:
        return False
    return await Library.find_one(
        Library.scope == LibraryScope.TEAM,
        In(Library.team, teams),
        In(Library.items, [r.id for r in rows]),
    ) is not None


async def team_visible_clauses(team_id: str | None, kind: LibraryItemKind) -> list[dict]:
    """``$or`` clauses matching the *kind* items every member of the team sees.

    The team's legacy items, and whatever its library holds. Empty when there
    is no team. Callers add their own clause for the person's own items.
    """
    if not team_id:
        return []
    clauses: list[dict] = []
    cutoff = await get_cutoff()
    if cutoff is not None:
        clauses.append({"team_id": team_id, "_id": {"$lt": legacy_id_bound(cutoff)}})
    shared = await team_shared_object_ids(team_id, kind)
    if shared:
        clauses.append({"_id": {"$in": shared}})
    if not clauses:
        # Nothing the team sees; an empty $or is invalid in Mongo.
        clauses.append({"_id": {"$in": []}})
    return clauses
