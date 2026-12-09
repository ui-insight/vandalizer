"""Making a shared item your own: the copy a person keeps after trying it.

A sample is a starting point. After someone tries one in chat they either
keep it as it is or change it until it suits their office. Both end in a copy
they own, in their library or their team's, and a record of where it came
from (``SampleOutcome``). When they say the copy works, that is recorded as
their word: "Works for our office" is the owner's judgment and never an
examiner's review, so nothing here enters the examiner queue or sets
``verified``.

Chat's tools call this (``chat_outcome_tools``); the provenance pill reads it
(``pill_facts``); the catalog team reads the rows to see what became of a
sample.
"""

from __future__ import annotations

import datetime
import logging
import uuid as uuid_mod
from typing import Any, Optional

from beanie import PydanticObjectId
from fastapi import HTTPException

from app.models.library import LibraryItem, LibraryItemKind
from app.models.sample_outcome import SampleOutcome
from app.models.team import Team
from app.models.user import User
from app.services import access_control, audit_service
from app.services.item_versions import comparable

logger = logging.getLogger(__name__)

# What chat may call a kind, and what it is stored as.
KIND_ALIASES = {
    "workflow": "workflow", "extraction": "search_set", "search_set": "search_set",
    "skill": "skill", "knowledge_base": "knowledge_base",
}
NOUNS = {"workflow": "workflow", "search_set": "extraction", "skill": "Skill", "knowledge_base": "knowledge base"}
_LIBRARY_KIND = {
    "workflow": LibraryItemKind.WORKFLOW,
    "search_set": LibraryItemKind.SEARCH_SET,
    "skill": LibraryItemKind.SEARCH_SET,
    "knowledge_base": LibraryItemKind.KNOWLEDGE_BASE,
}
DESTINATIONS = ("mine", "team")


class OutcomeError(Exception):
    """A refusal chat can read out: what is wrong, and what to do instead."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def name_of(obj: Any) -> str:
    return str(getattr(obj, "name", None) or getattr(obj, "title", None) or "Untitled")[:300]


def ref_of(kind: str, obj: Any) -> str:
    """The reference chat tools use for it: a workflow's id, otherwise a uuid."""
    return str(obj.id) if kind == "workflow" else str(obj.uuid)


async def load(kind: str, ref: str, user: User, *, manage: bool = False) -> tuple[str, Any]:
    """The item, if this person may use it (or, with ``manage``, change it).

    Returns the stored kind too: chat may call a Skill an extraction or the
    reverse, and both are search sets.
    """
    stored = KIND_ALIASES.get((kind or "").strip().lower())
    if stored is None or not ref:
        raise OutcomeError(
            "item_kind must be workflow, extraction, skill or knowledge_base, with the item's id or uuid.",
        )
    obj: Any = None
    if stored == "workflow":
        obj = await access_control.get_authorized_workflow(ref, user, manage=manage)
    elif stored == "knowledge_base":
        obj = await access_control.get_authorized_knowledge_base(ref, user, manage=manage)
    else:
        obj = await access_control.get_authorized_search_set(ref, user, manage=manage)
        if obj is None and not manage:
            # A Skill opened from a share link can be read and used in chat,
            # so its holder can keep a copy of what they can already read.
            from app.services import skill_service

            try:
                obj = await skill_service.authorize_skill(ref, user)
            except HTTPException:
                obj = None
        if obj is not None:
            stored = "skill" if getattr(obj, "set_type", None) == "prompt" else "search_set"
    if obj is None:
        raise OutcomeError(
            f"That {NOUNS[stored]} was not found, or this person cannot {'change' if manage else 'use'} it.",
            "Find it with search_library (or list_workflows, list_skills, list_knowledge_bases) and use the id it returns.",
        )
    return stored, obj


async def current_team(user: User) -> Team:
    """The team a copy would be shared with: the one the person is working in."""
    team = await Team.get(user.current_team) if getattr(user, "current_team", None) else None
    if team is not None:
        access = await access_control.get_team_access_context(user)
        if not access_control.can_view_team(str(team.id), access):
            team = None
    if team is None:
        raise OutcomeError(
            "This person is not working in a team, so there is no team library to save to.",
            "Offer to save it to their own library instead (destination \"mine\").",
        )
    return team


async def outcome_for(kind: str, ref: str) -> Optional[SampleOutcome]:
    return await SampleOutcome.find_one({"item_kind": kind, "item_ref": ref})


async def version_of(kind: str, obj: Any) -> str:
    """A value that changes when the item is edited. Empty when unknown."""
    from app.services.item_versions import content_version

    return await content_version(kind, obj) or ""


async def existing_copy(
    user: User, kind: str, ref: str, team: Optional[Team], source_id: Any = None,
) -> Optional[dict[str, Any]]:
    """A copy of this item already in the same place, if it is still there.

    Copies made from chat have a ``SampleOutcome``; ones made from the
    Library (share to team, add to my library) are found by the bookmark
    that records what it was cloned from.
    """
    query: dict[str, Any] = {"source_kind": kind, "source_ref": ref}
    if team is not None:
        query.update({"scope": "team", "team_id": str(team.id)})
    else:
        query.update({"scope": "personal", "user_id": user.user_id})
    for row in await SampleOutcome.find(query).sort("-created_at").to_list():
        try:
            await load(row.item_kind, row.item_ref, user)
        except OutcomeError:
            continue  # deleted since, or no longer theirs to use
        return {"item_ref": row.item_ref, "name": row.item_name, "works": row.works}
    if source_id is None or kind == "knowledge_base":
        return None
    from beanie.operators import In

    from app.services import library_service

    library = (
        await library_service.get_or_create_team_library(user.user_id, str(team.id)) if team is not None
        else await library_service.get_or_create_personal_library(user.user_id)
    )
    if not library.items:
        return None
    bookmarks = await LibraryItem.find(
        In(LibraryItem.id, library.items), LibraryItem.cloned_from_id == source_id,
    ).to_list()
    for bookmark in bookmarks:
        try:
            copy_kind, copy = await _by_id(kind, bookmark.item_id)
        except OutcomeError:
            continue
        recorded = await outcome_for(copy_kind, ref_of(copy_kind, copy))
        return {"item_ref": ref_of(copy_kind, copy), "name": name_of(copy), "works": bool(recorded and recorded.works)}
    return None


def _marker_name(user: User) -> str:
    from app.services.catalog_evaluation_service import _credit_part

    return _credit_part(getattr(user, "name", None))


async def plan_copy(user: User, kind: str, ref: str, destination: str) -> dict[str, Any]:
    """What saving a copy would do, for the approval card. Writes nothing."""
    if destination not in DESTINATIONS:
        raise OutcomeError("destination must be \"mine\" or \"team\".")
    kind, source = await load(kind, ref, user)
    team = await current_team(user) if destination == "team" else None
    return {
        "kind": kind, "ref": ref_of(kind, source), "name": name_of(source),
        "is_sample": bool(getattr(source, "verified", False)),
        "team_id": str(team.id) if team else None, "team_name": team.name if team else "",
        "existing": await existing_copy(user, kind, ref_of(kind, source), team, source.id),
    }


async def save_copy(
    user: User, kind: str, ref: str, *, destination: str, works: bool = False, conversation: Any = None,
    approved_team_id: Optional[str] = None,
) -> dict[str, Any]:
    """Copy an item the person can use into their library or their team's.

    The copy is theirs to change and is not verified. With ``works`` it is
    marked as working for them at once: they tried it and want it as it is.
    """
    from app.services import library_service

    if destination not in DESTINATIONS:
        raise OutcomeError("destination must be \"mine\" or \"team\".")
    kind, source = await load(kind, ref, user)
    source_ref = ref_of(kind, source)
    team = await current_team(user) if destination == "team" else None
    team_id = str(team.id) if team else None
    if destination == "team" and approved_team_id is not None and approved_team_id != team_id:
        # The card named one team; the person has since switched to another.
        raise OutcomeError(
            "The team this person is working in changed after the card was shown, so nothing was saved.",
            "Call save_copy_to_library again without confirmed so they see a card naming the right team.",
        )
    if await existing_copy(user, kind, source_ref, team, source.id) is not None:
        raise OutcomeError(
            f"A copy of this {NOUNS[kind]} is already there, so another was not made.",
            "Call save_copy_to_library again without confirmed to get the existing copy's id.",
        )
    library_kind = _LIBRARY_KIND[kind]

    # Never inserted: the clone only reads which object to copy.
    pointer = LibraryItem(item_id=source.id, kind=library_kind, added_by_user_id=user.user_id)
    try:
        new_id = await library_service._clone_underlying_object(pointer, user.user_id, team_id=team_id, user=user)
    except library_service.CloneSourceMissingError:
        raise OutcomeError(f"That {NOUNS[kind]} no longer exists, so it could not be copied.")
    except ValueError as exc:
        # A reason the person can act on, e.g. a knowledge base with no sources.
        raise OutcomeError(str(exc))

    if kind != "knowledge_base":
        # Workflows and search sets are listed only through a library bookmark.
        library = (
            await library_service.get_or_create_team_library(user.user_id, team_id) if team_id
            else await library_service.get_or_create_personal_library(user.user_id)
        )
        added = await library_service.add_item(
            str(library.id), user, item_id=str(new_id), kind=library_kind.value, cloned_from_id=source.id,
        )
        if not added:
            # Reachable somewhere rather than stranded holding its name.
            await library_service.ensure_bookmark(new_id, library_kind, user.user_id, team_id=team_id)

    copy_kind, copy = await _by_id(kind, new_id)
    parent = await outcome_for(kind, source_ref)
    sample_kind: Optional[str] = None
    sample_ref: Optional[str] = None
    if parent is not None and parent.sample_ref:
        sample_kind, sample_ref = parent.sample_kind, parent.sample_ref
    elif getattr(source, "verified", False):
        sample_kind, sample_ref = kind, source_ref
    now = _now()
    outcome = SampleOutcome(
        uuid=str(uuid_mod.uuid4()), item_kind=copy_kind, item_ref=ref_of(copy_kind, copy), item_name=name_of(copy),
        user_id=user.user_id, scope="team" if team else "personal", team_id=team_id,
        source_kind=kind, source_ref=source_ref, source_name=name_of(source),
        sample_kind=sample_kind, sample_ref=sample_ref,
        works=works,
        marked_by_user_id=user.user_id if works else None,
        marked_by_name=_marker_name(user) if works else "",
        marked_at=now if works else None,
        marked_version=await version_of(copy_kind, copy) if works else None,
        conversation_uuid=getattr(conversation, "uuid", None),
        evaluation_uuid=getattr(conversation, "catalog_evaluation_uuid", None),
        created_at=now,
    )
    await outcome.insert()

    if team is not None:
        try:
            from app.services.team_service import notify_team_share

            await notify_team_share(
                sharer=user, team=team, item_kind="extraction" if kind == "search_set" else kind,
                item_name=outcome.item_name, item_id=str(new_id), link="/library",
                comment="Marked as working for our office." if works else None,
            )
        except Exception:
            logger.exception("Failed to notify team of a copy saved from chat")
    await audit_service.log_event(
        action="sample.copy_saved", actor_user_id=user.user_id, resource_type=kind,
        resource_id=outcome.item_ref, resource_name=outcome.item_name, team_id=team_id,
        detail={"source_ref": source_ref, "sample_ref": sample_ref, "destination": destination, "works": works,
                "conversation_uuid": outcome.conversation_uuid},
    )
    return _summary(outcome, team.name if team else "")


async def _by_id(kind: str, object_id: Any) -> tuple[str, Any]:
    from app.models.knowledge import KnowledgeBase
    from app.models.search_set import SearchSet
    from app.models.workflow import Workflow

    model: Any = Workflow if kind == "workflow" else KnowledgeBase if kind == "knowledge_base" else SearchSet
    obj = await model.get(object_id)
    if obj is None:
        raise OutcomeError("The copy was made but could not be read back. Check the Library before trying again.")
    if kind in ("search_set", "skill"):
        kind = "skill" if getattr(obj, "set_type", None) == "prompt" else "search_set"
    return kind, obj


async def _shared_team_id(kind: str, obj: Any, user: User) -> Optional[str]:
    """The team an existing item of the person's is shared with, if any."""
    if kind == "knowledge_base":
        return str(obj.team_id) if getattr(obj, "shared_with_team", False) and getattr(obj, "team_id", None) else None
    from app.services import library_service

    team_id = str(user.current_team) if getattr(user, "current_team", None) else None
    return team_id if await library_service.in_team_library(obj.id, _LIBRARY_KIND[kind], team_id) else None


async def _team_by_id(team_id: Optional[str]) -> Optional[Team]:
    if not team_id:
        return None
    try:
        return await Team.get(PydanticObjectId(team_id))
    except Exception:
        return None


async def plan_mark(user: User, kind: str, ref: str) -> dict[str, Any]:
    """What marking a copy as working would record, for the approval card."""
    kind, obj = await load(kind, ref, user, manage=True)
    if getattr(obj, "verified", False):
        raise OutcomeError(
            "This is a shared sample, not this person's copy, so it cannot be marked as working for them.",
            "Save a copy with save_copy_to_library (works_for_them=true) instead.",
        )
    outcome = await outcome_for(kind, ref_of(kind, obj))
    team_id = outcome.team_id if outcome and outcome.scope == "team" else await _shared_team_id(kind, obj, user)
    team = await _team_by_id(team_id)
    version = await version_of(kind, obj)
    return {
        "kind": kind, "ref": ref_of(kind, obj), "name": name_of(obj),
        "team_id": str(team.id) if team else None, "team_name": team.name if team else "",
        "version": version,
        # Marked, and not edited since.
        # A mark with no content version (made before they were recorded, or
        # when one could not be read) can be made again, which records one.
        "already": bool(
            outcome and outcome.works and comparable(outcome.marked_version)
            and not _edited_since_marked(outcome, version)
        ),
    }


async def mark_works(
    user: User, kind: str, ref: str, *, conversation: Any = None, approved_team_id: Any = ...,
) -> dict[str, Any]:
    """Record that a copy's owner says it works for them. Their word only."""
    plan = await plan_mark(user, kind, ref)
    if approved_team_id is not ... and approved_team_id != plan["team_id"]:
        raise OutcomeError(
            "Who this copy is shared with changed after the card was shown, so nothing was marked.",
            "Call mark_copy_as_working again without confirmed so they see an up-to-date card.",
        )
    kind, ref = plan["kind"], plan["ref"]
    outcome = await outcome_for(kind, ref)
    now = _now()
    if outcome is None:
        outcome = SampleOutcome(
            uuid=str(uuid_mod.uuid4()), item_kind=kind, item_ref=ref, item_name=plan["name"], user_id=user.user_id,
            scope="team" if plan["team_id"] else "personal", team_id=plan["team_id"],
            conversation_uuid=getattr(conversation, "uuid", None),
            evaluation_uuid=getattr(conversation, "catalog_evaluation_uuid", None), created_at=now,
        )
    if plan["team_id"]:
        # A copy shared with the team after it was saved: the mark is the
        # office's, as the card said.
        outcome.scope, outcome.team_id = "team", plan["team_id"]
    outcome.item_name = plan["name"]
    outcome.works = True
    outcome.marked_version = plan["version"]
    outcome.marked_by_user_id = user.user_id
    outcome.marked_by_name = _marker_name(user)
    outcome.marked_at = now
    await outcome.save()
    await audit_service.log_event(
        action="sample.copy_marked_working", actor_user_id=user.user_id, resource_type=kind,
        resource_id=ref, resource_name=outcome.item_name, team_id=outcome.team_id,
        detail={"sample_ref": outcome.sample_ref, "conversation_uuid": getattr(conversation, "uuid", None)},
    )
    return _summary(outcome, plan["team_name"])


def _summary(outcome: SampleOutcome, team_name: str) -> dict[str, Any]:
    return {
        "item_kind": outcome.item_kind, "item_ref": outcome.item_ref, "name": outcome.item_name,
        "destination": "team" if outcome.scope == "team" else "mine", "team_name": team_name,
        "works": outcome.works, "copied_from": outcome.source_name or None,
    }


def _edited_since_marked(outcome: SampleOutcome, version: Optional[str]) -> bool:
    """Whether the copy changed after it was said to work. Only when both
    versions are content versions: a value recorded another way, or one
    that could not be read, says nothing either way."""
    return comparable(outcome.marked_version) and comparable(version) and outcome.marked_version != version


async def _by_ref(kind: str, ref: str) -> Any:

    try:
        return await _lookup(kind, ref)
    except Exception:
        return None


async def _lookup(kind: str, ref: str) -> Any:
    """The item, or None when there is none. A failed read raises: "could not
    look" must never be taken for "it is gone"."""
    from app.models.knowledge import KnowledgeBase
    from app.models.search_set import SearchSet
    from app.models.workflow import Workflow

    if kind == "workflow":
        return await Workflow.get(PydanticObjectId(ref)) if PydanticObjectId.is_valid(ref) else None
    if kind == "knowledge_base":
        return await KnowledgeBase.find_one(KnowledgeBase.uuid == ref)
    return await SearchSet.find_one(SearchSet.uuid == ref)


async def _still_kept(rows: list[SampleOutcome]) -> list[SampleOutcome]:
    """The rows whose copy still exists. A deleted copy's row is removed, so
    a sample's count goes down when an office drops its copy."""
    return [row for row, _ in await kept_copies(rows, marks=False)]


async def kept_copies(rows: list[SampleOutcome], marks: bool = True) -> list[tuple[SampleOutcome, bool]]:
    """Each copy that still exists, with whether its mark still stands: said
    to work, and not edited since. A deleted copy's row is removed."""
    out = []
    for row in rows:
        try:
            obj = await _lookup(row.item_kind, row.item_ref)
        except Exception:
            # Could not look: the record stays, counted as kept, its mark unconfirmed.
            logger.warning("Could not check whether copy %s still exists", row.uuid)
            out.append((row, False))
            continue
        if obj is None:
            try:
                await row.delete()
            except Exception:
                logger.warning("Could not remove the record of a deleted copy %s", row.uuid)
            continue
        # Reading a version costs several queries: only for a caller that uses the answer.
        works = row.works and (not marks or not _edited_since_marked(row, await version_of(row.item_kind, obj)))
        out.append((row, bool(works)))
    return out


async def pill_facts(kind: str, ref: str, viewer: Any = None, obj: Any = None) -> dict[str, Any]:
    """What the provenance pill says about copies: where this one came from,
    whether its owner marked it as working, and how many kept a sample.

    The mark is an office's own word, so it shows only to that office: the
    person who made it, or (for a team copy) someone working in that team.
    A mark made before the copy was last edited is reported as ``changed``.
    """
    outcome = await outcome_for(kind, ref)
    based_on = None
    mark = None
    if outcome is not None:
        if outcome.source_name:
            based_on = {
                "name": outcome.source_name,
                "in_sample_library": bool(
                    outcome.sample_ref and outcome.sample_ref == outcome.source_ref
                    and outcome.sample_kind == outcome.source_kind
                ),
            }
        viewer_id = getattr(viewer, "user_id", None)
        viewer_team = str(viewer.current_team) if getattr(viewer, "current_team", None) else None
        own = bool(viewer_id) and viewer_id == outcome.marked_by_user_id
        in_team = outcome.scope == "team" and bool(viewer_team) and viewer_team == outcome.team_id
        if outcome.works and (in_team or (outcome.scope == "personal" and viewer_id == outcome.user_id)):
            changed = False
            if comparable(outcome.marked_version):
                obj = obj if obj is not None else await _by_ref(kind, ref)
                changed = obj is not None and _edited_since_marked(outcome, await version_of(kind, obj))
            mark = {"scope": outcome.scope, "by": outcome.marked_by_name, "at": outcome.marked_at, "own": own,
                    "changed": changed}
    kept = await _still_kept(
        await SampleOutcome.find({"sample_kind": kind, "sample_ref": ref, "works": True}).to_list()
    )
    return {
        "based_on": based_on,
        # What to check before showing the source's name to this viewer.
        "source": (outcome.source_kind, outcome.source_ref) if outcome and outcome.source_ref else None,
        "mark": mark,
        # Marked, but by an office this viewer is not in.
        "marked_elsewhere": bool(outcome and outcome.works and mark is None),
        # One count per team, or per person for a copy nobody shared.
        "kept_by": len({row.team_id or f"user:{row.user_id}" for row in kept}),
    }


async def forget_user(user_id: str) -> None:
    """Remove a deleted account from the copy records.

    Their own copies are deleted with the account, so those rows go. A team
    copy stays with the team, without the person's id or name on it.
    """
    await SampleOutcome.find({"user_id": user_id, "scope": "personal"}).delete()
    await SampleOutcome.find({"marked_by_user_id": user_id}).update_many(
        {"$set": {"marked_by_name": "", "marked_by_user_id": None}}
    )
    await SampleOutcome.find({"user_id": user_id}).update_many({"$set": {"user_id": ""}})
