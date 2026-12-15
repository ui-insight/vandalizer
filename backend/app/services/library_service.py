"""Library CRUD service  - libraries, items, folders, clone/fork, search."""

from __future__ import annotations

import datetime
import logging
import uuid as uuid_mod
from typing import TYPE_CHECKING, cast

from beanie import Document, PydanticObjectId
from beanie.operators import In
from bson import ObjectId as BsonObjectId

from app.models.activity import ActivityEvent, ActivityType
from app.models.library import (
    Library,
    LibraryFolder,
    LibraryItem,
    LibraryItemKind,
    LibraryScope,
)
from app.models.search_set import SearchSet, SearchSetItem
from app.models.system_config import SystemConfig
from app.models.team import Team
from app.models.workflow import Workflow, WorkflowStep, WorkflowStepTask
from app.services import access_control, audit_service

if TYPE_CHECKING:
    from app.models.user import User


logger = logging.getLogger(__name__)


class ShareError(Exception):
    """Raised by share_to_team to identify which step failed.

    `code` distinguishes failure modes so the API surface can return
    actionable HTTP responses instead of a single conflated 404.
    """

    def __init__(self, code: str, status: int, message: str | None = None) -> None:
        self.code = code
        self.status = status
        # Set when the underlying failure already carries a user-facing reason
        # worth showing verbatim, instead of a canned per-code message.
        self.message = message
        super().__init__(message or code)


class CloneSourceMissingError(Exception):
    """Raised when the workflow/extraction backing a LibraryItem no longer exists.

    Distinct from a generic clone failure so the API can return a precise
    "the original was deleted — refresh and try again" message instead of a
    confusing internal-error string.
    """


class UnderlyingDeleteError(Exception):
    """remove_item(delete_underlying=True) could not delete the backing object.

    ``code`` is ``forbidden`` (the caller can't manage the object) or
    ``unsupported`` (this item kind has no cascade path). Nothing has been
    deleted when this raises.
    """

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _persisted_id(document: Document) -> PydanticObjectId:
    if document.id is None:
        raise ValueError('The saved library object has no database identity')
    return document.id


async def _resolve_team_oid(team_id: str) -> PydanticObjectId:
    """Resolve a team identifier (ObjectId string or UUID) to a PydanticObjectId.

    The Flask app stores team UUIDs (32-char hex) in some fields while Beanie
    expects 24-char BSON ObjectIds.  This helper tries both lookups.
    """
    # Try as a BSON ObjectId first (24-char hex)
    if len(team_id) == 24:
        try:
            oid = PydanticObjectId(team_id)
            team = await Team.get(oid)
            if team:
                return oid
        except Exception:
            pass

    # Fall back to UUID lookup
    team = await Team.find_one(Team.uuid == team_id)
    if team:
        return _persisted_id(team)

    raise ValueError(f"Team not found: {team_id}")


# ---------------------------------------------------------------------------
# Library CRUD
# ---------------------------------------------------------------------------


async def get_or_create_personal_library(user_id: str) -> Library:
    lib = await Library.find_one(
        Library.scope == LibraryScope.PERSONAL,
        Library.owner_user_id == user_id,
    )
    if lib:
        return lib
    now = datetime.datetime.now(datetime.timezone.utc)
    lib = Library(
        scope=LibraryScope.PERSONAL,
        title="My Library",
        owner_user_id=user_id,
        created_at=now,
        updated_at=now,
    )
    await lib.insert()
    return lib


async def get_or_create_team_library(user_id: str, team_id: str) -> Library:
    team_oid = await _resolve_team_oid(team_id)
    lib = await Library.find_one(
        Library.scope == LibraryScope.TEAM,
        Library.team == team_oid,
    )
    if lib:
        return lib
    team = await Team.get(team_oid)
    now = datetime.datetime.now(datetime.timezone.utc)
    lib = Library(
        scope=LibraryScope.TEAM,
        title=f"{team.name} Library" if team else "Team Library",
        owner_user_id=user_id,
        team=team_oid,
        created_at=now,
        updated_at=now,
    )
    await lib.insert()
    return lib


async def get_or_create_verified_library() -> Library:
    """Return the global verified library, creating and backfilling if needed."""
    lib = await Library.find_one(Library.scope == LibraryScope.VERIFIED)
    if not lib:
        now = datetime.datetime.now(datetime.timezone.utc)
        lib = Library(
            scope=LibraryScope.VERIFIED,
            title="Verified Library",
            owner_user_id="system",
            created_at=now,
            updated_at=now,
        )
        await lib.insert()

    # Backfill: if the library is empty, populate from all verified LibraryItems
    if not lib.items:
        await _backfill_verified_library(lib)

    return lib


async def _backfill_verified_library(lib: Library) -> None:
    """Populate the verified library from all existing verified LibraryItems."""
    verified_items = await LibraryItem.find(LibraryItem.verified == True).to_list()  # noqa: E712
    if not verified_items:
        return

    now = datetime.datetime.now(datetime.timezone.utc)
    seen: set[tuple[str, str]] = set()
    for item in verified_items:
        key = (str(item.item_id), item.kind.value)
        if key in seen:
            continue
        seen.add(key)
        new_item = LibraryItem(
            item_id=item.item_id,
            kind=item.kind,
            added_by_user_id="system",
            verified=True,
            tags=[],
            created_at=now,
        )
        await new_item.insert()
        lib.items.append(_persisted_id(new_item))

    if lib.items:
        lib.updated_at = now
        await lib.save()


async def list_libraries(user: User, team_id: str | None = None) -> list[dict]:
    personal = await get_or_create_personal_library(user.user_id)
    results = [_library_to_dict(personal)]

    if team_id:
        try:
            team_oid = await _resolve_team_oid(team_id)
        except ValueError:
            team_oid = None
        if team_oid:
            team_access = await access_control.get_team_access_context(user)
            if access_control.can_view_team(str(team_oid), team_access):
                team_lib = await get_or_create_team_library(user.user_id, team_id)
                results.append(_library_to_dict(team_lib))

    verified = await get_or_create_verified_library()
    results.append(_library_to_dict(verified))

    return results


async def get_library(library_id: str, user: User) -> dict | None:
    lib = await access_control.get_authorized_library(library_id, user)
    if not lib:
        return None
    return _library_to_dict(lib)


async def update_library(
    library_id: str,
    user: User,
    title: str | None = None,
    description: str | None = None,
) -> dict | None:
    lib = await access_control.get_authorized_library(library_id, user, manage=True)
    if not lib:
        return None
    if title is not None:
        lib.title = title
    if description is not None:
        lib.description = description
    lib.updated_at = datetime.datetime.now(datetime.timezone.utc)
    await lib.save()
    return _library_to_dict(lib)


async def delete_library(library_id: str, user: User) -> bool:
    lib = await access_control.get_authorized_library(library_id, user, manage=True)
    if not lib:
        return False
    # Cascade delete items
    for item_id in lib.items:
        item = await LibraryItem.get(item_id)
        if item:
            await item.delete()
    await lib.delete()
    return True


# ---------------------------------------------------------------------------
# Item management
# ---------------------------------------------------------------------------


async def add_item(
    library_id: str,
    user: User,
    item_id: str,
    kind: str,
    note: str | None = None,
    tags: list[str] | None = None,
    folder: str | None = None,
    cloned_from_id: PydanticObjectId | None = None,
) -> dict | None:
    lib = await access_control.get_authorized_library(library_id, user, contribute=True)
    if not lib:
        return None
    is_verified = False
    if kind == LibraryItemKind.WORKFLOW.value:
        wf = await access_control.get_authorized_workflow(item_id, user)
        if not wf:
            return None
        is_verified = bool(getattr(wf, "verified", False))
    elif kind == LibraryItemKind.SEARCH_SET.value:
        try:
            search_set = await SearchSet.get(PydanticObjectId(item_id))
        except Exception:
            search_set = None
        if not search_set or not await access_control.get_authorized_search_set(search_set.uuid, user):
            return None
        is_verified = bool(getattr(search_set, "verified", False))
    else:
        return None

    # Creation paths now bookmark server-side via ensure_bookmark, so a client
    # that still adds the bookmark itself would otherwise produce two rows for
    # the same object in one library — two identical, separately-deletable
    # entries in the listing. Return the existing bookmark instead.
    existing = await LibraryItem.find_one({
        "_id": {"$in": lib.items},
        "item_id": PydanticObjectId(item_id),
        "kind": LibraryItemKind(kind).value,
    })
    if existing:
        return await _attach_author(
            await _single_with_run_based_last_used(await _dereference_for(existing, user), user)
        )

    now = datetime.datetime.now(datetime.timezone.utc)
    li = LibraryItem(
        item_id=PydanticObjectId(item_id),
        kind=LibraryItemKind(kind),
        added_by_user_id=user.user_id,
        verified=is_verified,
        note=note,
        tags=tags or [],
        folder=folder,
        cloned_from_id=cloned_from_id,
        created_at=now,
    )
    await li.insert()

    lib.items.append(_persisted_id(li))
    lib.updated_at = now
    await lib.save()

    return await _attach_author(
        await _single_with_run_based_last_used(await _dereference_for(li, user), user)
    )


async def has_bookmark(item_id: PydanticObjectId, kind: LibraryItemKind) -> bool:
    """True when some library still lists a bookmark pointing at this object.

    A ``LibraryItem`` row that no ``Library.items`` array references is a
    leftover, not a bookmark: it renders in no listing, so it does not keep the
    object reachable. Checking membership rather than mere row existence is
    what makes :func:`ensure_bookmark` and the orphan cleanup agree on which
    objects are stranded.
    """
    rows = await LibraryItem.find(
        LibraryItem.item_id == item_id, LibraryItem.kind == kind
    ).to_list()
    if not rows:
        return False
    return await Library.find_one({"items": {"$in": [r.id for r in rows]}}) is not None


async def in_team_library(
    item_id: PydanticObjectId, kind: LibraryItemKind, team_id: str | None,
) -> bool:
    """True when the team's library holds a bookmark pointing at this object.

    The team stamp on an object (``team_id``) does not say this: every item is
    stamped with its creator's current team, shared or not. Only a bookmark in
    the team library means the item was shared there. A team that cannot be
    resolved has no library, so nothing is in it.
    """
    if not team_id:
        return False
    try:
        team_oid = await _resolve_team_oid(team_id)
    except ValueError:
        return False
    rows = await LibraryItem.find(
        LibraryItem.item_id == item_id, LibraryItem.kind == kind
    ).to_list()
    if not rows:
        return False
    return await Library.find_one(
        Library.scope == LibraryScope.TEAM,
        Library.team == team_oid,
        In(Library.items, [r.id for r in rows]),
    ) is not None


async def ensure_bookmark(
    item_id: PydanticObjectId,
    kind: LibraryItemKind,
    owner_user_id: str,
    *,
    verified: bool = False,
    team_id: str | None = None,
) -> LibraryItem | None:
    """Guarantee a newly created workflow / extraction is reachable somewhere.

    These objects are only ever listed through library bookmarks, so one
    created without a bookmark is invisible in every UI surface while still
    holding its name against :mod:`app.services.name_conflicts` — the user
    cannot see it, cannot delete it, and cannot reuse the name. Creation paths
    that used to leave the bookmark to a follow-up call from the client
    (duplicate, import, catalog import) call this instead, so a dropped or
    failed second request can no longer strand the object.

    The bookmark goes in the creator's personal library unless the caller
    passes ``team_id``, which files it in that team's library instead, where
    every teammate sees it in Library → Team. Pass it only when the item is
    meant to be shared, e.g. a copy of an item that is already in that team's
    library (see :func:`in_team_library`), never merely because the object is
    stamped with a team: every new item carries its creator's current team,
    and a new item reaches the team library only when its owner shares it. A
    team_id that cannot be resolved falls back to the personal library — an
    object bookmarked in the wrong place is recoverable, an unbookmarked one
    is not.

    Idempotent: returns ``None`` when the object is already bookmarked.
    """
    if await has_bookmark(item_id, kind):
        return None
    lib: Library | None = None
    if team_id:
        try:
            lib = await get_or_create_team_library(owner_user_id, team_id)
        except ValueError:
            lib = None
    if lib is None:
        lib = await get_or_create_personal_library(owner_user_id)
    now = datetime.datetime.now(datetime.timezone.utc)
    li = LibraryItem(
        item_id=item_id,
        kind=kind,
        added_by_user_id=owner_user_id,
        verified=verified,
        created_at=now,
    )
    await li.insert()
    lib.items.append(_persisted_id(li))
    lib.updated_at = now
    await lib.save()
    return li


async def remove_item(
    library_id: str, item_id: str, user: User, delete_underlying: bool = False,
) -> bool:
    # Contribute-level: any team member can remove items from a team library
    # (personal libraries stay owner-only; verified stays admin-only). This
    # mirrors that any member can add/share items to the team library.
    lib = await access_control.get_authorized_library(library_id, user, contribute=True)
    if not lib:
        return False
    item_oid = PydanticObjectId(item_id)

    if delete_underlying:
        item = await LibraryItem.get(item_oid)
        if not item:
            return False
        # Delete the backing object first (it carries its own authorization);
        # only then clean up bookmarks, so a forbidden delete removes nothing.
        await _delete_underlying_object(item, user)
        await _purge_bookmarks(item.item_id, item.kind)
        return True

    lib.items = [i for i in lib.items if i != item_oid]
    lib.updated_at = datetime.datetime.now(datetime.timezone.utc)
    await lib.save()

    item = await LibraryItem.get(item_oid)
    item_name = None
    detail: dict = {"library": lib.title, "library_scope": lib.scope.value}
    if item:
        deref = await _dereference_item(item)
        item_name = (deref or {}).get("name") or None
        detail["kind"] = item.kind.value
        await item.delete()
    await audit_service.log_event(
        action="library_item.remove",
        actor_user_id=user.user_id,
        resource_type="library_item",
        resource_id=item_id,
        resource_name=item_name,
        detail=detail,
    )
    return True


async def _delete_underlying_object(item: LibraryItem, user: User) -> None:
    """Permanently delete the Workflow/SearchSet a bookmark points at.

    Authorization matches deleting the object from its own editor
    (``delete_workflow`` / ``get_authorized_search_set_by_id(manage=True)``).
    An object that is already gone is treated as deleted so the caller can
    still purge the stale bookmarks.
    """
    from app.services import search_set_service, workflow_service

    # Prefetch entries are keyed by item kind as well as database identity.
    if item.kind == LibraryItemKind.WORKFLOW:
        wf = await Workflow.get(item.item_id)
        if not wf:
            return
        if not await workflow_service.delete_workflow(str(item.item_id), user):
            raise UnderlyingDeleteError("forbidden")
        await audit_service.log_event(
            action="workflow.delete",
            actor_user_id=user.user_id,
            resource_type="workflow",
            resource_id=str(item.item_id),
            resource_name=wf.name,
            team_id=wf.team_id,
        )
    elif item.kind == LibraryItemKind.SEARCH_SET:
        existing = await SearchSet.get(item.item_id)
        if not existing:
            return
        ss = await access_control.get_authorized_search_set_by_id(
            str(item.item_id), user, manage=True,
        )
        if ss is None:
            raise UnderlyingDeleteError("forbidden")
        await search_set_service.delete_search_set(ss.uuid)
        await audit_service.log_event(
            action="extraction.delete",
            actor_user_id=user.user_id,
            resource_type="extraction",
            resource_id=ss.uuid,
            resource_name=ss.title,
            team_id=ss.team_id,
        )
    else:
        raise UnderlyingDeleteError("unsupported")


async def _purge_bookmarks(object_id: PydanticObjectId, kind: LibraryItemKind) -> None:
    """Remove every LibraryItem bookmark pointing at a deleted object.

    Without this, deleting the backing object strands invisible bookmarks in
    other libraries while the object's name stays reserved elsewhere.
    """
    stale = await LibraryItem.find(
        LibraryItem.item_id == object_id, LibraryItem.kind == kind,
    ).to_list()
    for row in stale:
        await Library.find({"items": row.id}).update({"$pull": {"items": row.id}})
        await row.delete()


async def update_item(
    item_id: str,
    user: User,
    note: str | None = None,
    tags: list[str] | None = None,
    pinned: bool | None = None,
    favorited: bool | None = None,
) -> dict | None:
    item = await access_control.get_authorized_library_item(item_id, user, manage=True)
    if not item:
        return None
    # Use targeted $set to avoid overwriting fields on old documents
    # that Pydantic filled with defaults (e.g. created_at → "now").
    updates: dict = {}
    if note is not None:
        updates[LibraryItem.note] = note
        item.note = note
    if tags is not None:
        updates[LibraryItem.tags] = tags
        item.tags = tags
    if pinned is not None:
        updates[LibraryItem.pinned] = pinned
        item.pinned = pinned
    if favorited is not None:
        updates[LibraryItem.favorited] = favorited
        item.favorited = favorited
    if updates:
        await item.set(updates)
    return await _attach_author(
        await _single_with_run_based_last_used(await _dereference_for(item, user), user)
    )


async def touch_item(item_id: str, user: User) -> bool:
    """Update the last_used_at timestamp for a library item."""
    item = await access_control.get_authorized_library_item(item_id, user)
    if not item:
        return False
    now = datetime.datetime.now(datetime.timezone.utc)
    await item.set({LibraryItem.last_used_at: now})
    return True


async def get_library_items(
    library_id: str,
    user: User,
    kind: str | None = None,
    folder: str | None = None,
    search: str | None = None,
    user_org_ancestry: list[str] | None = None,
) -> list[dict]:
    lib = await access_control.get_authorized_library(library_id, user)
    if not lib:
        return []

    items = await LibraryItem.find({"_id": {"$in": lib.items}}).to_list()

    if kind:
        items = [i for i in items if i.kind.value == kind]
    if folder is not None:
        items = [i for i in items if i.folder == folder]

    # Import metadata for org visibility filtering and quality data
    from app.models.verification import VerifiedItemMetadata
    from app.services.quality_service import get_latest_validations, compute_quality_tier

    team_access = await access_control.get_team_access_context(user)

    # Every per-item lookup below is batched: the loop used to issue a target
    # get, a metadata find_one and a latest-run find per item — three queries
    # per row of the library (Sentry 7724573628, N+1 on this endpoint).
    targets = await _prefetch_targets(items)
    candidates: list[tuple[LibraryItem, dict, str]] = []
    for item in items:
        deref = await _dereference_item(
            item, user=user, team_access=team_access,
            target=targets.get((item.kind, item.item_id), _NOT_PREFETCHED),
        )
        if not deref:
            continue
        if search:
            name_lower = deref.get("name", "").lower()
            tags_str = " ".join(deref.get("tags", [])).lower()
            if search.lower() not in name_lower and search.lower() not in tags_str:
                continue
        # Validation stores item_id as the UUID for search sets,
        # so use item_uuid when available.
        candidates.append((item, deref, deref.get("item_uuid") or str(item.item_id)))

    by_kind: dict[str, list[str]] = {}
    for item, _deref, lookup_id in candidates:
        by_kind.setdefault(item.kind.value, []).append(lookup_id)
    metas: dict[tuple[str, str], VerifiedItemMetadata] = {}
    if by_kind:
        for m in await VerifiedItemMetadata.find(
            {"$or": [{"item_kind": k, "item_id": {"$in": ids}} for k, ids in by_kind.items()]},
        ).to_list():
            metas.setdefault((m.item_kind, m.item_id), m)
    latest_runs = await get_latest_validations([
        (item.kind.value, lookup_id)
        for item, _deref, lookup_id in candidates
        if (item.kind.value, lookup_id) not in metas
    ])
    quality_cfg = (await SystemConfig.get_config()).get_quality_config() if latest_runs else {}

    results = []
    for item, deref, quality_lookup_id in candidates:
        # Look up quality metadata for all scopes
        meta = metas.get((item.kind.value, quality_lookup_id))

        # Org visibility filtering for verified-scope libraries
        if lib.scope == LibraryScope.VERIFIED and item.verified:
            if user_org_ancestry is not None and meta and meta.organization_ids and not (set(meta.organization_ids) & set(user_org_ancestry)):
                continue

        # Attach quality metadata for all scopes
        if meta:
            deref["quality_tier"] = meta.quality_tier
            deref["quality_score"] = meta.quality_score
            deref["last_validated_at"] = meta.last_validated_at.isoformat() if meta.last_validated_at else None
            deref["regression_pending_review"] = meta.regression_pending_review
            # A tier with no measured score behind it is an assertion
            # (hand-typed in the catalog seed), not a measurement — the
            # badge has to say which one it is showing.
            deref["quality_asserted"] = bool(meta.quality_tier) and meta.quality_score is None
        else:
            # Fall back to latest ValidationRun
            latest = latest_runs.get((item.kind.value, quality_lookup_id))
            if latest:
                score = latest.get("score")
                deref["quality_score"] = score
                deref["quality_tier"] = compute_quality_tier(score, quality_cfg)
                deref["last_validated_at"] = latest.get("created_at")
                deref["quality_asserted"] = False
                # Stated, not left absent. A flagged item always has a
                # metadata row so this branch cannot currently carry a
                # regression, but the extraction and workflow routers say
                # False explicitly in their fallbacks for the same reason:
                # a reader of this payload should never have to know which
                # branch produced it to know what the missing key means.
                deref["regression_pending_review"] = False

        results.append(deref)

    await _apply_run_based_last_used(results, user)
    await _attach_authors(results)
    return results


def _runs_last_used(item: dict) -> bool:
    """Whether an item's "last used" comes from run history.

    Workflows and extractions are *used* by running them, and opening one only
    to look at or edit it is not a use — so their stored ``last_used_at`` (the
    click-stamped value older clients wrote on open) is ignored. Prompts and
    formatters have no run record; their explicit "Use in Assistant" action
    still stamps ``last_used_at`` via :func:`touch_item`.
    """
    if item["kind"] == LibraryItemKind.WORKFLOW.value:
        return True
    if item["kind"] != LibraryItemKind.SEARCH_SET.value:
        return False  # knowledge bases have no run record either
    return (item.get("set_type") or "extraction") == "extraction"


async def _single_with_run_based_last_used(deref: dict | None, user: User) -> dict | None:
    """One dereferenced item with its run-based ``last_used_at`` applied.

    Add/pin/note/tag responses replace the item in the client's list, so they
    must carry the same "last used" the list does — otherwise a never-run
    workflow opened before this change jumps up "Recently used" when pinned.
    """
    if deref:
        await _apply_run_based_last_used([deref], user)
    return deref


async def _apply_run_based_last_used(items: list[dict], user: User) -> None:
    """Overwrite ``last_used_at`` on workflow/extraction items with the start
    time of this user's most recent run of the underlying object.

    Per-user on purpose: "Recently used" in a team library should order by
    when *you* last ran something, not a teammate. Items the user has never
    run get ``None`` (rendered "Never").
    """
    run_based = [i for i in items if _runs_last_used(i)]
    if not run_based:
        return
    workflow_ids = [
        PydanticObjectId(i["item_id"])
        for i in run_based
        if i["kind"] == LibraryItemKind.WORKFLOW.value
    ]
    search_set_uuids = [
        i["item_uuid"]
        for i in run_based
        if i["kind"] == LibraryItemKind.SEARCH_SET.value and i.get("item_uuid")
    ]
    or_clauses: list[dict] = []
    if workflow_ids:
        or_clauses.append({
            "type": ActivityType.WORKFLOW_RUN.value,
            "workflow": {"$in": workflow_ids},
        })
    if search_set_uuids:
        or_clauses.append({
            "type": ActivityType.SEARCH_SET_RUN.value,
            "search_set_uuid": {"$in": search_set_uuids},
        })
    if not or_clauses:
        # MongoDB rejects an empty $or; nothing to look up anyway.
        for item in run_based:
            item["last_used_at"] = None
        return
    pipeline: list[dict] = [
        {"$match": {"user_id": user.user_id, "$or": or_clauses}},
        {"$group": {
            "_id": {"$ifNull": ["$workflow", "$search_set_uuid"]},
            "last": {"$max": "$started_at"},
        }},
    ]
    collection = ActivityEvent.get_motor_collection()
    rows = await collection.aggregate(pipeline).to_list(length=None)
    last_run = {str(r["_id"]): r["last"] for r in rows}

    for item in run_based:
        key = item["item_id"] if item["kind"] == LibraryItemKind.WORKFLOW.value else item.get("item_uuid")
        item["last_used_at"] = _iso_utc(last_run.get(key or ""))


# ---------------------------------------------------------------------------
# Clone / fork / share
# ---------------------------------------------------------------------------


async def clone_to_personal(item_id: str, user: User) -> dict | None:
    item = await access_control.get_authorized_library_item(item_id, user)
    if not item:
        return None

    try:
        new_obj_id = await _clone_underlying_object(item, user.user_id, team_id=None, user=user)
    except CloneSourceMissingError as exc:
        logger.warning("Clone-to-personal source missing: %s", exc)
        return None
    except Exception:
        logger.exception(
            "Unexpected error cloning library item %s (kind=%s) to personal library",
            item.id, item.kind.value,
        )
        return None

    personal_lib = await get_or_create_personal_library(user.user_id)
    return await add_item(
        library_id=str(personal_lib.id),
        user=user,
        item_id=str(new_obj_id),
        kind=item.kind.value,
        note="Cloned from library item",
        tags=list(item.tags),
        cloned_from_id=item.item_id,
    )


async def _count_team_shares_of(team_lib: Library, source_object_id: PydanticObjectId) -> int:
    """How many items in ``team_lib`` were cloned from ``source_object_id``."""
    if not team_lib.items:
        return 0
    return await LibraryItem.find(
        In(LibraryItem.id, team_lib.items),
        LibraryItem.cloned_from_id == source_object_id,
    ).count()


async def share_to_team(
    item_id: str,
    user: User,
    team_id: str,
    *,
    comment: str | None = None,
    force: bool = False,
) -> dict:
    item = await access_control.get_authorized_library_item(item_id, user)
    if not item:
        raise ShareError("item_not_found", 404)

    team_access = await access_control.get_team_access_context(user)
    try:
        team_oid = await _resolve_team_oid(team_id)
    except ValueError:
        raise ShareError("team_not_found", 404)
    if not access_control.can_view_team(str(team_oid), team_access):
        raise ShareError("not_team_member", 403)

    # Re-sharing the same item would silently create an identical, independent
    # clone in the team library. Refuse unless the caller explicitly forces it,
    # and number forced copies so they stay distinguishable.
    team_lib = await get_or_create_team_library(user.user_id, team_id)
    prior_shares = await _count_team_shares_of(team_lib, item.item_id)
    if prior_shares and not force:
        raise ShareError("already_shared", 409)

    try:
        new_obj_id = await _clone_underlying_object(
            item, user.user_id, team_id=team_id, copy_number=prior_shares + 1, user=user
        )
    except CloneSourceMissingError as exc:
        logger.warning("Share-to-team source missing for item %s: %s", item.id, exc)
        raise ShareError("original_missing", 404)
    except ValueError as exc:
        # The clone refused for a reason the user can act on — e.g. a knowledge
        # base with no sources. Its own message is more useful than the generic
        # clone_failed text, and this is a 400, not the 500 the catch-all below
        # would produce.
        logger.info("Share-to-team refused for item %s: %s", item.id, exc)
        raise ShareError("source_not_shareable", 400, str(exc))
    except Exception:
        logger.exception(
            "Unexpected error cloning library item %s (kind=%s) for team %s",
            item.id, item.kind.value, team_id,
        )
        raise ShareError("clone_failed", 500)

    try:
        result = await add_item(
            library_id=str(team_lib.id),
            user=user,
            item_id=str(new_obj_id),
            kind=item.kind.value,
            cloned_from_id=item.item_id,
        )
    except Exception:
        logger.exception(
            "Unexpected error adding cloned object %s to team library %s",
            new_obj_id, team_lib.id,
        )
        raise ShareError("clone_failed", 500)
    if not result:
        logger.warning(
            "add_item returned None for cloned object %s (kind=%s) in team library %s — "
            "user %s likely failed an access check on the new object or the team library",
            new_obj_id, item.kind.value, team_lib.id, user.user_id,
        )
        raise ShareError("clone_failed", 500)

    try:
        from app.services.team_service import notify_team_share

        team = await Team.get(team_oid)
        if team:
            await notify_team_share(
                sharer=user,
                team=team,
                item_kind=result.get("kind") or item.kind.value,
                item_name=result.get("name") or "Untitled",
                item_id=result.get("id") or str(new_obj_id),
                link="/library",
                comment=comment,
            )
    except Exception:
        # Notification failure should never break the share itself.
        logger.exception("Failed to notify team of library share")

    return result


# ---------------------------------------------------------------------------
# Folder management
# ---------------------------------------------------------------------------


async def create_folder(
    scope: str,
    user: User,
    name: str,
    parent_id: str | None = None,
    team_id: str | None = None,
) -> dict:
    team_oid = None
    if scope == LibraryScope.TEAM.value:
        if not team_id:
            raise ValueError("team_id is required for team folders")
        team_oid = await _resolve_team_oid(team_id)
        team_access = await access_control.get_team_access_context(user)
        if not access_control.can_view_team(str(team_oid), team_access):
            raise ValueError("Team not accessible")

    if parent_id:
        parent = await access_control.get_authorized_library_folder(parent_id, user)
        if not parent or parent.scope.value != scope:
            raise ValueError("Parent folder not found")

    folder = LibraryFolder(
        uuid=str(uuid_mod.uuid4()),
        name=name,
        parent_id=parent_id,
        scope=LibraryScope(scope),
        owner_user_id=user.user_id,
        team=team_oid,
    )
    await folder.insert()
    return _folder_to_dict(folder)


async def rename_folder(folder_uuid: str, user: User, new_name: str) -> dict | None:
    folder = await access_control.get_authorized_library_folder(folder_uuid, user, manage=True)
    if not folder:
        return None
    folder.name = new_name
    await folder.save()
    item_count = await LibraryItem.find(LibraryItem.folder == folder_uuid).count()
    return _folder_to_dict(folder, item_count=item_count)


async def delete_folder(folder_uuid: str, user: User) -> bool:
    folder = await access_control.get_authorized_library_folder(folder_uuid, user, manage=True)
    if not folder:
        return False
    # Move items in this folder to root
    items_in_folder = await LibraryItem.find(LibraryItem.folder == folder_uuid).to_list()
    for item in items_in_folder:
        item.folder = None
        await item.save()
    # Move child folders to root
    children = await LibraryFolder.find(LibraryFolder.parent_id == folder_uuid).to_list()
    for child in children:
        child.parent_id = None
        await child.save()
    await folder.delete()
    return True


async def move_items(item_ids: list[str], folder_uuid: str | None, user: User) -> bool:
    target_folder = None
    if folder_uuid:
        target_folder = await access_control.get_authorized_library_folder(
            folder_uuid,
            user,
            manage=True,
        )
        if not target_folder:
            return False
    for iid in item_ids:
        item = await access_control.get_authorized_library_item(iid, user, manage=True)
        if item:
            if target_folder and item.folder == folder_uuid:
                continue
            item.folder = folder_uuid
            await item.save()
    return True


async def list_folders(
    scope: str,
    user: User,
    team_id: str | None = None,
) -> list[dict]:
    query: dict = {"scope": scope}
    if scope == LibraryScope.TEAM.value:
        if not team_id:
            return []
        try:
            team_oid = await _resolve_team_oid(team_id)
        except ValueError:
            return []
        team_access = await access_control.get_team_access_context(user)
        if not access_control.can_view_team(str(team_oid), team_access):
            return []
        query["team"] = team_oid
    else:
        query["owner_user_id"] = user.user_id
    folders = await LibraryFolder.find(query).to_list()

    # Count items per folder
    folder_uuids = [f.uuid for f in folders]
    counts: dict[str, int] = {}
    if folder_uuids:
        pipeline: list[dict] = [
            {"$match": {"folder": {"$in": folder_uuids}}},
            {"$group": {"_id": "$folder", "count": {"$sum": 1}}},
        ]
        collection = LibraryItem.get_motor_collection()
        results = await collection.aggregate(pipeline).to_list(length=None)
        counts = {r["_id"]: r["count"] for r in results}

    return [_folder_to_dict(f, item_count=counts.get(f.uuid, 0)) for f in folders]


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


async def search_libraries(
    user: User,
    query: str,
    team_id: str | None = None,
    kind: str | None = None,
    by_words: bool = False,
) -> list[dict]:
    """Items whose name, tags, note or when-to-use contain ``query``.

    ``by_words``: when nothing contains the whole phrase, items that contain
    most of its words, best match first. For a search made from a description
    of a task ("review an NIH budget"), which is rarely a phrase in a name.
    """
    results: list[dict] = []
    loose: list[tuple[int, dict]] = []
    words = _search_words(query) if by_words else []
    seen_item_ids: set[str] = set()
    libs = await list_libraries(user, team_id=team_id)
    for lib in libs:
        user_org_ancestry = None
        if lib["scope"] == LibraryScope.VERIFIED.value:
            from app.services import organization_service

            user_org_ancestry = await organization_service.get_user_org_ancestry(user)
        items = await get_library_items(
            lib["id"],
            user,
            kind=kind,
            user_org_ancestry=user_org_ancestry,
        )
        for item in items:
            if item["id"] in seen_item_ids:
                continue
            name_lower = item.get("name", "").lower()
            tags_str = " ".join(item.get("tags", [])).lower()
            note_str = (item.get("note") or "").lower()
            when_str = (item.get("when_to_use") or "").lower()
            if query.lower() in name_lower or query.lower() in tags_str or query.lower() in note_str or query.lower() in when_str:
                seen_item_ids.add(item["id"])
                results.append(item)
            elif words:
                text = " ".join((name_lower, tags_str, note_str, when_str))
                found = sum(1 for word in words if word in text)
                # More than half the words, so one common word is not a match.
                if found * 2 > len(words) or (len(words) <= 2 and found == len(words)):
                    seen_item_ids.add(item["id"])
                    loose.append((found, item))

    if results or not loose:
        return results
    loose.sort(key=lambda pair: -pair[0])
    return [item for _, item in loose]


_SEARCH_STOPWORDS = frozenset(
    "a an and are for from how into our that the this with what when which your about each need want "
    "can does have help some them they use used using make made".split()
)


def _search_words(query: str) -> list[str]:
    """The words of a task description worth matching on."""
    import re

    words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 2 and w not in _SEARCH_STOPWORDS]
    return list(dict.fromkeys(words))[:12]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _iso_utc(dt: datetime.datetime | None) -> str | None:
    """Serialize a datetime as ISO-8601 with an explicit UTC offset.

    MongoDB stores datetimes as UTC milliseconds with no timezone metadata,
    so Beanie returns naive datetimes by default.  ``naive.isoformat()`` then
    produces a string with no timezone suffix, which JavaScript's ``Date``
    parser interprets as local time and shifts by the user's UTC offset.
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.isoformat()


def _item_created_at(item: LibraryItem) -> str | None:
    """Return a reliable ISO creation timestamp for a library item.

    Old documents (created by the Flask/MongoEngine backend) store their
    creation time in ``added_at`` instead of ``created_at``.  When Beanie
    loads these, the ``default_factory`` on ``created_at`` fires and produces
    "now", which is wrong.  The MongoDB ObjectId always embeds the true
    insertion timestamp, so we use that as the canonical source.
    """
    if item.id:
        try:
            return BsonObjectId(str(item.id)).generation_time.isoformat()
        except Exception:
            pass
    return _iso_utc(item.created_at)


class _NotPrefetched:
    pass


_NOT_PREFETCHED = _NotPrefetched()


async def _prefetch_targets(items: list[LibraryItem]) -> dict:
    """Load every item's Workflow / SearchSet in one query per kind.

    Keyed by ``(kind, item_id)``; a target that no longer exists maps to
    None, which ``_dereference_item`` treats exactly like a failed ``get``.
    """
    out: dict = {}
    for kind, model in ((LibraryItemKind.WORKFLOW, Workflow), (LibraryItemKind.SEARCH_SET, SearchSet)):
        ids = list({i.item_id for i in items if i.kind == kind})
        if not ids:
            continue
        found = {d.id: d for d in await model.find({"_id": {"$in": ids}}).to_list()}
        for item_id in ids:
            out[(kind, item_id)] = found.get(item_id)
    return out


async def _dereference_for(item: LibraryItem, user: User | None) -> dict | None:
    """``_dereference_item`` with *user*'s edit/delete rights filled in.

    A row returned from add, pin, favorite or tag replaces the listed one in
    the UI; without the rights it would lose Edit on the creator's own item.
    """
    team_access = await access_control.get_team_access_context(user) if user is not None else None
    return await _dereference_item(item, user, team_access)


async def _dereference_item(
    item: LibraryItem,
    user: User | None = None,
    team_access: access_control.TeamAccessContext | None = None,
    target: Workflow | SearchSet | _NotPrefetched | None = _NOT_PREFETCHED,
) -> dict | None:
    """Load the actual Workflow or SearchSet and return combined dict.

    Sets ``creator_user_id`` for workflow items (falling back to the workflow
    owner when the dedicated field is missing). Use :func:`_attach_authors` to
    expand it into a full ``created_by`` AuthorRef for response payloads.

    When ``user`` (and their ``team_access`` context) is provided, also sets
    ``can_delete_underlying`` — whether that user may permanently delete the
    backing object, so the UI can offer a true delete next to bookmark removal.
    """
    name = ""
    description = None

    set_type = None
    when_to_use: str | None = None
    item_uuid = None
    creator_user_id: str | None = None
    can_delete_underlying = False
    can_edit_underlying = False

    # Prefetch entries are keyed by item kind as well as database identity.
    if item.kind == LibraryItemKind.WORKFLOW:
        wf = await Workflow.get(item.item_id) if target is _NOT_PREFETCHED else cast(Workflow | None, target)
        if not wf:
            return None
        name = wf.name
        description = wf.description
        creator_user_id = wf.created_by_user_id or wf.user_id
        if user is not None and team_access is not None:
            can_delete_underlying = access_control.can_manage_workflow(wf, user, team_access)
    elif item.kind == LibraryItemKind.SEARCH_SET:
        ss = await SearchSet.get(item.item_id) if target is _NOT_PREFETCHED else cast(SearchSet | None, target)
        if not ss:
            return None
        name = ss.title
        description = ss.extraction_config.get("content") if ss.extraction_config else None
        set_type = ss.set_type
        if set_type == "prompt":
            from app.schemas.skills import clean_when_to_use
            when_to_use = clean_when_to_use((ss.extraction_config or {}).get("when_to_use")) or None
        item_uuid = ss.uuid
        if user is not None:
            can_delete_underlying = access_control.can_manage_search_set(
                ss, user, team_access=team_access,
            )
            # The edit routes also let a site admin through.
            can_edit_underlying = can_delete_underlying or bool(user.is_admin)

    return {
        "id": str(item.id),
        "item_id": str(item.item_id),
        "item_uuid": item_uuid,
        "kind": item.kind.value,
        "name": name,
        "description": description,
        "set_type": set_type,
        "when_to_use": when_to_use,
        "tags": item.tags,
        "note": item.note,
        "folder": item.folder,
        "pinned": item.pinned,
        "favorited": item.favorited,
        "verified": item.verified,
        "added_by_user_id": item.added_by_user_id,
        "created_at": _item_created_at(item),
        "last_used_at": _iso_utc(item.last_used_at),
        "creator_user_id": creator_user_id,
        "can_delete_underlying": can_delete_underlying,
        "can_edit_underlying": can_edit_underlying,
    }


async def _attach_authors(items: list[dict]) -> list[dict]:
    """Batch-resolve creator_user_id → created_by AuthorRef for a list of dereffed items.

    Mutates each dict to add ``created_by`` and remove the transient
    ``creator_user_id`` key. Safe on items without a creator.
    """
    from app.services.user_lookup import resolve_authors

    creator_ids = [creator_id for i in items if isinstance(creator_id := i.get("creator_user_id"), str) and creator_id]
    author_map = await resolve_authors(creator_ids) if creator_ids else {}
    for entry in items:
        cid = entry.pop("creator_user_id", None)
        ref = author_map.get(cid) if cid else None
        entry["created_by"] = ref.model_dump() if ref else None
    return items


async def _attach_author(item: dict | None) -> dict | None:
    """Single-item variant of :func:`_attach_authors`."""
    if not item:
        return item
    await _attach_authors([item])
    return item


async def clone_search_set(
    original: SearchSet, user_id: str, team_id: str | None, *, title: str,
    include_private: bool = True,
) -> SearchSet:
    """A copy of *original* (fields and test cases) owned by *user_id*.

    ``include_private=False`` copies only what running it needs: its fields
    and settings. Test cases (excerpts of the owner's documents) and the
    tuning result stay behind, for a copy made for someone who could use the
    item through a workflow but never open it (``rehome_linked_items``).
    """
    from app.models.extraction_test_case import ExtractionTestCase

    new_uuid = str(uuid_mod.uuid4())
    new_ss = SearchSet(
        title=title,
        uuid=new_uuid,
        status=original.status,
        set_type=original.set_type,
        user_id=user_id,
        team_id=team_id,
        extraction_config=dict(original.extraction_config or {}),
        cross_field_rules=[dict(r) for r in (original.cross_field_rules or [])],
        tuning_result=dict(original.tuning_result) if include_private and original.tuning_result else None,
        # What it runs with: the optimizer's applied config wins at run time
        # (effective_extraction_config), so a copy without it would run
        # differently from the original.
        extraction_config_override=(
            dict(original.extraction_config_override) if original.extraction_config_override else None
        ),
        extraction_config_override_set_at=original.extraction_config_override_set_at,
        domain=original.domain,
        item_order=list(original.item_order or []),
        created_by_user_id=user_id,
    )
    await new_ss.insert()

    # Clone items, preserving identifiers so the cloned extraction_config
    # (which references field IDs) stays consistent.
    orig_items = await original.get_items()
    for oi in orig_items:
        new_item = SearchSetItem(
            searchphrase=oi.searchphrase,
            searchset=new_uuid,
            searchtype=oi.searchtype,
            text_blocks=list(oi.text_blocks or []),
            pdf_binding=oi.pdf_binding,
            title=oi.title,
            is_optional=oi.is_optional,
            enum_values=list(oi.enum_values or []),
            description=oi.description,
            user_id=user_id,
        )
        await new_item.insert()

    # Clone test cases. source_text is snapshotted at creation, so
    # document-bound cases stay runnable for the new owner even without
    # access to the original document; document_uuid is preserved as a
    # back-reference for UI previews.
    if not include_private:
        return new_ss
    orig_test_cases = await ExtractionTestCase.find(
        ExtractionTestCase.search_set_uuid == original.uuid,
    ).to_list()
    for tc in orig_test_cases:
        new_tc = ExtractionTestCase(
            search_set_uuid=new_uuid,
            label=tc.label,
            source_type=tc.source_type,
            source_text=tc.source_text,
            document_uuid=tc.document_uuid,
            expected_values=dict(tc.expected_values or {}),
            user_id=user_id,
        )
        await new_tc.insert()
    return new_ss


async def rehome_linked_items(
    tasks_data: list[dict], original: Workflow, copier: User, team_id: str | None,
    *, copies: dict[str, str | None] | None = None,
) -> None:
    """Make a copy of *original*'s steps work for *copier*, in place.

    A copy is a new workflow whose creator is the copier, so it opens only
    the extractions, prompts and formatters its creator can
    (``access_control.get_search_set_linked_by_workflow``). It must not
    inherit the original's access either (#1164). So for each link:

    * the copier can open it: kept;
    * the item no longer exists: kept (a run falls back to the inline text);
    * the copier could read it through the original (they can open the
      original by its access rules, not a share link, and its creator can
      open the item, so ``get_search_set_linked_by_workflow`` let them see
      it): copied into the copier's space, fields and settings only (no
      test cases or tuning result), and the step pointed at the copy, which
      they can open, edit and run;
    * otherwise (a share-link copy, or a planted link): cleared, keeping the
      step's inline text, with a note.

    Every link a step can hold goes through here, so the editor, Test step
    and a run of the copy all read the same items. Pass one *copies* dict
    for every task of a workflow, so an item linked from several steps is
    copied once.
    """
    from app.models.user import User as UserModel

    if original.user_id == copier.user_id:
        return
    copies = {} if copies is None else copies
    owner = await UserModel.find_one(UserModel.user_id == original.user_id)
    through: bool | None = None

    async def readable_through_original() -> bool:
        nonlocal through
        if through is None:
            through = await access_control.get_authorized_workflow(str(original.id), copier, allow_admin=True) is not None
        return through

    async def resolved(uuid: str) -> str | None:
        if uuid in copies:
            return copies[uuid]
        if await access_control.get_authorized_search_set(uuid, copier, allow_admin=True):
            copies[uuid] = uuid
        elif (linked := await SearchSet.find_one(SearchSet.uuid == uuid)) is None:
            copies[uuid] = uuid
        elif (
            owner is not None and await readable_through_original()
            and await access_control.get_authorized_search_set(uuid, owner)
        ):
            from app.services import name_conflicts

            title = await name_conflicts.next_available_name(
                f"{linked.title} (Copy)",
                lambda n: name_conflicts.search_set_title_taken(n, linked.set_type, copier.user_id, team_id),
            )
            copy = await clone_search_set(
                linked, copier.user_id, team_id, title=title, include_private=False,
            )
            # Listed in their Library like any copy, so it isn't an invisible
            # item holding a name (discard_rehomed_copies undoes it).
            await ensure_bookmark(_persisted_id(copy), LibraryItemKind.SEARCH_SET, copier.user_id)
            copies[uuid] = copy.uuid
        else:
            copies[uuid] = None
        return copies[uuid]

    for data in tasks_data:
        for key in access_control.LINKED_SEARCH_SET_KEYS:
            uuid = data.get(key)
            if not isinstance(uuid, str) or not uuid:
                continue
            target = await resolved(uuid)
            if target is None:
                data[key] = ""
                data["_import_note"] = (
                    "This step used a Library item you don't have access to, so the copy "
                    "uses the text it showed instead. Pick one of your own to link it again."
                )
            else:
                data[key] = target


async def _clone_workflow_steps(
    original: Workflow, new_wf: Workflow, user_id: str, team_id: str | None,
    copier: "User | None", linked_copies: dict[str, str | None], new_step_ids: list[PydanticObjectId],
) -> None:
    """The step and task copies for ``_clone_underlying_object``."""
    for step_id in original.steps:
        step = await WorkflowStep.get(step_id)
        if not step:
            continue
        new_task_ids = []
        for task_id in step.tasks:
            task = await WorkflowStepTask.get(task_id)
            if task:
                task_data = dict(task.data or {})
                if access_control.linked_search_set_uuids(task_data):
                    if copier is None:
                        from app.models.user import User as UserModel

                        copier = await UserModel.find_one(UserModel.user_id == user_id)
                    if copier is not None:
                        await rehome_linked_items(
                            [task_data], original, copier, team_id, copies=linked_copies,
                        )
                new_task = WorkflowStepTask(
                    name=task.name,
                    data=task_data,
                )
                await new_task.insert()
                new_task_ids.append(_persisted_id(new_task))
        new_step = WorkflowStep(
            name=step.name,
            tasks=new_task_ids,
            data=dict(step.data or {}),
            is_output=step.is_output,
        )
        await new_step.insert()
        new_step_ids.append(_persisted_id(new_step))

    new_wf.steps = new_step_ids
    await new_wf.save()


async def discard_rehomed_copies(copies: dict[str, str | None]) -> None:
    """Delete the copies ``rehome_linked_items`` made (and their bookmarks),
    for a copy of a workflow that failed part-way."""
    from app.services import search_set_service

    for original_uuid, copy_uuid in copies.items():
        if not copy_uuid or copy_uuid == original_uuid:
            continue
        try:
            copy = await SearchSet.find_one(SearchSet.uuid == copy_uuid)
            if copy is None:
                continue
            entries = await LibraryItem.find(
                LibraryItem.item_id == _persisted_id(copy), LibraryItem.kind == LibraryItemKind.SEARCH_SET,
            ).to_list()
            for entry in entries:
                await Library.find({"items": entry.id}).update_many({"$pull": {"items": entry.id}})
                await entry.delete()
            await search_set_service.delete_search_set(copy_uuid)
        except Exception:
            logger.exception("Could not remove the copy %s made for a failed workflow copy", copy_uuid)


async def _clone_underlying_object(
    item: LibraryItem,
    user_id: str,
    *,
    team_id: str | None = None,
    copy_number: int = 1,
    user: "User | None" = None,
) -> PydanticObjectId:
    """Clone the workflow, extraction, or knowledge base backing a LibraryItem.

    ``copy_number`` numbers repeat clones of the same source ("X (Copy 2)")
    so deliberate duplicates stay distinguishable in library listings.

    Returns the new object's id. Raises:
      - ``CloneSourceMissingError`` if the original or the item's kind
        cannot be resolved.
      - Any underlying database/validation error otherwise. Callers should
        log these with full tracebacks before translating to a user error.

    All mutable nested values (config dicts, validation lists, step/task
    payloads) are deep-copied so the new object never shares mutable state
    with the original — and so legacy documents stored with ``None`` in
    those fields don't blow up during the copy.
    """
    copy_suffix = "(Copy)" if copy_number <= 1 else f"(Copy {copy_number})"
    if item.kind == LibraryItemKind.WORKFLOW:
        original = await Workflow.get(item.item_id)
        if not original:
            raise CloneSourceMissingError(
                f"Workflow {item.item_id} not found for library item {item.id}"
            )
        new_wf = Workflow(
            name=f"{original.name} {copy_suffix}",
            description=original.description,
            user_id=user_id,
            team_id=team_id,
            created_by_user_id=user_id,
            input_config=dict(original.input_config or {}),
            output_config=dict(original.output_config or {}),
            resource_config=dict(original.resource_config or {}),
            validation_plan=[dict(p) for p in (original.validation_plan or [])],
            validation_inputs=[dict(i) for i in (original.validation_inputs or [])],
        )
        await new_wf.insert()

        # Clone steps and tasks
        copier = user
        linked_copies: dict[str, str | None] = {}  # one copy per linked item
        new_step_ids: list[PydanticObjectId] = []
        try:
            await _clone_workflow_steps(original, new_wf, user_id, team_id, copier, linked_copies, new_step_ids)
        except Exception:
            await discard_rehomed_copies(linked_copies)
            raise
        return _persisted_id(new_wf)

    elif item.kind == LibraryItemKind.SEARCH_SET:
        original = await SearchSet.get(item.item_id)
        if not original:
            raise CloneSourceMissingError(
                f"SearchSet {item.item_id} not found for library item {item.id}"
            )
        new_ss = await clone_search_set(original, user_id, team_id, title=f"{original.title} {copy_suffix}")
        return _persisted_id(new_ss)

    elif item.kind == LibraryItemKind.KNOWLEDGE_BASE:
        from app.models.knowledge import KnowledgeBase
        from app.models.user import User as UserModel
        from app.services import knowledge_service

        original = await KnowledgeBase.get(item.item_id)
        if not original:
            raise CloneSourceMissingError(
                f"KnowledgeBase {item.item_id} not found for library item {item.id}"
            )
        # clone_knowledge_base needs the full User (name-conflict checks run
        # against the user's current team). Callers pass it; the user_id
        # fallback covers direct invocations.
        owner = user or await UserModel.find_one(UserModel.user_id == user_id)
        if not owner:
            raise CloneSourceMissingError(
                f"User {user_id} not found while cloning library item {item.id}"
            )
        clone = await knowledge_service.clone_knowledge_base(original, owner)
        # The library flows carry an explicit destination: a personal copy has
        # no team scope, a team share must be visible to the destination team.
        if clone.team_id != team_id or bool(team_id) != clone.shared_with_team:
            clone.team_id = team_id
            clone.shared_with_team = bool(team_id)
            await clone.save()
        return _persisted_id(clone)

    raise CloneSourceMissingError(
        f"Library item {item.id} has unsupported kind: {item.kind!r}"
    )


def _library_to_dict(lib: Library) -> dict:
    return {
        "id": str(lib.id),
        "scope": lib.scope.value,
        "title": lib.title,
        "description": lib.description,
        "owner_user_id": lib.owner_user_id,
        "team_id": str(lib.team) if lib.team else None,
        "item_count": len(lib.items),
        "created_at": lib.created_at.isoformat() if lib.created_at else None,
        "updated_at": lib.updated_at.isoformat() if lib.updated_at else None,
    }


def _folder_to_dict(folder: LibraryFolder, item_count: int = 0) -> dict:
    return {
        "uuid": folder.uuid,
        "name": folder.name,
        "parent_id": folder.parent_id,
        "scope": folder.scope.value,
        "item_count": item_count,
    }
