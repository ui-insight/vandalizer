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

* the **cutoff**, a time recorded once, by the first process that runs this
  code (web or Celery, from ``init_db``), in the ``app_migrations``
  collection, and never changed afterwards. A process that can't record or
  read it does not start; and
* the time in the item's own ``_id``: a Mongo ObjectId records when it was
  made, and a clone, copy or import gets a new one.

A team-stamped item whose id predates the cutoff is **legacy**: every member
of its team sees it, as before. A save by any process, an older replica still
running during a deploy, a rollback and a later re-upgrade all leave both
values alone, so none of them can turn a legacy item into a new one or the
other way round. An item an older replica creates after the cutoff is new,
which is the strict side.

Clocks differ between replicas, and an ObjectId carries the time of the
process that made it, not the one that recorded the cutoff. A replica whose
clock runs behind could make an item after the cutoff whose id still reads
earlier. So an item is legacy only when its id predates the cutoff by more
than ``SKEW_MARGIN``; one made within that margin of the cutoff, on either
side, counts as new. Those few minutes of items made just before the
upgrade are then hidden from plain members until shared, the strict side.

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

import asyncio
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

# Recorded once and never changed, so a process keeps it after the first read.
_cutoff: datetime.datetime | None = None

# How long ``init_db`` keeps trying before refusing to start.
RECORD_ATTEMPTS = 5
RECORD_RETRY_SECONDS = 1.0

# Allowance for clock differences between replicas (see module docstring).
SKEW_MARGIN = datetime.timedelta(minutes=10)


def _utc(value: datetime.datetime) -> datetime.datetime:
    return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)


async def ensure_cutoff(db: AsyncIOMotorDatabase) -> datetime.datetime:
    """Record the cutoff if no process has yet, and return the stored one.

    ``$setOnInsert`` writes it only when the record does not exist, so the
    first writer wins and every later call, from any process, reads that one
    value back unchanged. ``init_db`` calls this before a process serves a
    request or runs a task, and refuses to start when it fails
    (``record_cutoff_or_fail``), so no process creates an item before the
    cutoff exists and all of them hold the same value.
    """
    global _cutoff
    if _cutoff is not None:
        return _cutoff
    coll = db[MIGRATIONS_COLLECTION]
    # Whole seconds, as an ObjectId records them: an item made in the same
    # second as the cutoff then counts as new, the strict side.
    now = datetime.datetime.now(tz=datetime.timezone.utc).replace(microsecond=0)
    try:
        await coll.update_one({"_id": CUTOFF_ID}, {"$setOnInsert": {"cutoff": now}}, upsert=True)
    except DuplicateKeyError:
        pass  # another process created it at the same moment; read theirs
    record = await coll.find_one({"_id": CUTOFF_ID})
    if not record:
        raise RuntimeError("The team-visibility cutoff was not recorded")
    _cutoff = _utc(record["cutoff"])
    return _cutoff


async def record_cutoff_or_fail(
    db: AsyncIOMotorDatabase, *, attempts: int = RECORD_ATTEMPTS, delay: float = RECORD_RETRY_SECONDS,
) -> datetime.datetime:
    """``ensure_cutoff``, retried briefly; raises when it still can't be recorded.

    Startup must stop rather than run without it: a process that served
    requests first and recorded later could stamp its own items as made
    before the cutoff, which would expose them as legacy.
    """
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            return await ensure_cutoff(db)
        except Exception as exc:  # retried, then re-raised below
            last = exc
            logger.warning(
                "Could not record the team-visibility cutoff (attempt %d of %d)", attempt + 1, attempts,
                exc_info=True,
            )
            if attempt + 1 < attempts:
                await asyncio.sleep(delay * (attempt + 1))
    raise RuntimeError("Could not record the team-visibility cutoff; refusing to start") from last


async def get_cutoff() -> datetime.datetime | None:
    """The cutoff, or None when there is none (then nothing is legacy).

    Never writes it: only ``init_db`` records it. In a process that has run
    ``init_db`` this answers from the cache. Code that runs without it
    (scripts, tests) reads the stored value, and when there is none, or it
    can't be read, nothing counts as legacy: that hides, never exposes.
    """
    global _cutoff
    if _cutoff is not None:
        return _cutoff
    try:
        from app.models.search_set import SearchSet

        db = cast(AsyncIOMotorDatabase, SearchSet.get_motor_collection().database)
        record = await db[MIGRATIONS_COLLECTION].find_one({"_id": CUTOFF_ID})
    except Exception:
        logger.warning("Could not read the team-visibility cutoff; treating no item as legacy", exc_info=True)
        return None
    if not record:
        return None
    _cutoff = _utc(record["cutoff"])
    return _cutoff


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
    return made is not None and made < _legacy_before(cutoff)


def _legacy_before(cutoff: datetime.datetime) -> datetime.datetime:
    """Ids made before this are legacy: the cutoff less ``SKEW_MARGIN``."""
    return _utc(cutoff) - SKEW_MARGIN


def legacy_id_bound(cutoff: datetime.datetime) -> ObjectId:
    """Every ``_id`` below this is legacy (see ``is_legacy``)."""
    return ObjectId.from_datetime(_legacy_before(cutoff))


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
