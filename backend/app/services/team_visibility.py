"""Which of a team's workflows and extractions/Skills its members may see.

Every new workflow and SearchSet is stamped with its creator's current team
(``team_id``), shared or not. The stamp used to be read as "shared with the
team", so a teammate could find, open and run an item its owner had never
shared (#1164). The Library decides sharing instead: an item is shared to a
team when that team's library holds a bookmark pointing at it (Share files a
copy there; removing that entry unshares it).

Items that existed before this rule keep the old one, so nothing anyone uses
today disappears. :func:`mark_legacy_team_visibility` marks them once, at web
startup, with ``legacy_team_visibility=True``; every item created afterwards
carries the model default ``False``, so a creation path that forgets about
this rule fails closed (only its owner and team admins see it) rather than
open.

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

import logging

from beanie import PydanticObjectId
from beanie.operators import In
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.models.library import Library, LibraryItem, LibraryItemKind, LibraryScope

logger = logging.getLogger(__name__)

LEGACY_FIELD = "legacy_team_visibility"

# Collections whose documents carry the field (SearchSet / Workflow).
_COLLECTIONS = ("search_set", "workflow")


async def mark_legacy_team_visibility(db: AsyncIOMotorDatabase) -> dict[str, int]:
    """Mark every workflow and SearchSet that predates the field.

    A document without the field was written before #1164 shipped (the model
    writes the field on every save since), so it is legacy: team-stamped ones
    get ``True`` and stay visible to their team, the rest ``False``.
    Idempotent: a document that has the field is never touched again.
    """
    counts: dict[str, int] = {}
    for name in _COLLECTIONS:
        coll = db[name]
        missing = {LEGACY_FIELD: {"$exists": False}}
        stamped = await coll.update_many(
            {**missing, "team_id": {"$nin": [None, ""]}},
            {"$set": {LEGACY_FIELD: True}},
        )
        await coll.update_many(missing, {"$set": {LEGACY_FIELD: False}})
        counts[name] = stamped.modified_count
    return counts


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


async def team_visible_clauses(team_id: str | None, kind: LibraryItemKind) -> list[dict]:
    """``$or`` clauses matching the *kind* items every member of the team sees.

    The team's legacy items, and whatever its library holds. Empty when there
    is no team. Callers add their own clause for the person's own items.
    """
    if not team_id:
        return []
    clauses: list[dict] = [{"team_id": team_id, LEGACY_FIELD: True}]
    shared = await team_shared_object_ids(team_id, kind)
    if shared:
        clauses.append({"_id": {"$in": shared}})
    return clauses
