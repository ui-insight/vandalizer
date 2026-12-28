"""Catalog evaluations: invite someone to try a catalog item, run it, and report back.

Flow: an admin or examiner invites someone to evaluate one verified catalog
item, with documents to run it on (or asking them to upload their own). The
emailed link opens the evaluation: the documents are copied into the
evaluator's own files (so every existing access check passes unchanged) and a
chat is created that carries the evaluation interview and tools. Chat saves
the structured report as it goes and files it once the evaluator approves it.
"""

from __future__ import annotations

import datetime
import logging
import secrets
import uuid as uuid_mod
from typing import Any, Optional

from beanie import PydanticObjectId
from fastapi import HTTPException
from pydantic import BaseModel
from pymongo.errors import DuplicateKeyError

from app.config import Settings
from app.models.activity import ActivityStatus, ActivityType
from app.models.catalog_evaluation import (
    Audience,
    ChangeFollowup,
    EvaluationReply,
    CatalogEvaluation,
    CatalogEvaluationInvite,
    EvaluationReport,
)
from app.models.chat import ChatConversation
from app.models.document import SmartDocument
from app.models.knowledge import KnowledgeBase
from app.models.library import LibraryItem, LibraryItemKind
from app.models.search_set import SearchSet, SearchSetItem
from app.models.user import User
from app.models.verification import VerifiedItemMetadata
from app.models.workflow import Workflow
from app.services import access_control, activity_service, audit_service
from app.services.document_service import extraction_in_flight

logger = logging.getLogger(__name__)

MAX_DOCUMENTS = 10  # run_extraction's per-call limit
DEFAULT_EXPIRY_DAYS = 30
MAX_EXPIRY_DAYS = 180

KIND_LABELS = {"workflow": "workflow", "search_set": "extraction", "skill": "Skill", "knowledge_base": "knowledge base"}


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def can_manage_evaluations(user: User) -> bool:
    """Catalog evaluations are run by the people who curate the catalog."""
    return bool(user.is_admin or getattr(user, "is_examiner", False))


def require_manager(user: User) -> None:
    if not can_manage_evaluations(user):
        raise HTTPException(status_code=403, detail="Only admins and examiners can manage catalog evaluations.")


# ---------------------------------------------------------------------------
# Resolving the catalog item
# ---------------------------------------------------------------------------

async def resolve_catalog_item(kind: str, item_id: str, user: User) -> dict[str, Any]:
    """The verified catalog item an invite is for: its kind, chat-tool reference, name and version.

    ``kind`` is the catalog row's kind (workflow, search_set, knowledge_base)
    and ``item_id`` its ObjectId, as the catalog listing returns them. A
    search set whose set_type is "prompt" is a Skill.
    """
    try:
        oid = PydanticObjectId(item_id)
        library_kind = LibraryItemKind(kind)
    except Exception:
        raise HTTPException(status_code=422, detail="Unknown catalog item.")
    listed = await LibraryItem.find_one({"item_id": oid, "kind": library_kind.value, "verified": True})
    if listed is None:
        raise HTTPException(status_code=404, detail="Only items in the shared catalog can be evaluated.")
    meta = await VerifiedItemMetadata.find_one({"item_kind": library_kind.value, "item_id": str(oid)})
    display = (meta.display_name if meta else None) or None
    item = await _resolve_object(library_kind, oid, display, user)
    item["organization_ids"] = list((meta.organization_ids if meta else None) or [])
    return item


async def _resolve_object(library_kind: LibraryItemKind, oid: PydanticObjectId, display: Optional[str], user: User) -> dict[str, Any]:

    if library_kind == LibraryItemKind.WORKFLOW:
        wf = await Workflow.get(oid)
        if wf is None:
            raise HTTPException(status_code=404, detail="That workflow no longer exists.")
        updated = getattr(wf, "updated_at", None)
        return {"item_kind": "workflow", "item_ref": str(wf.id), "item_name": display or wf.name,
                "item_version": updated.isoformat() if updated else None}
    if library_kind == LibraryItemKind.SEARCH_SET:
        ss = await SearchSet.get(oid)
        if ss is None:
            raise HTTPException(status_code=404, detail="That extraction no longer exists.")
        if ss.set_type == "prompt":
            from app.services import skill_service

            try:
                version: Optional[str] = (await skill_service.snapshot_skill(ss.uuid, user)).version
            except HTTPException as exc:
                raise HTTPException(status_code=422, detail=f"This Skill can't be evaluated: {exc.detail}")
            return {"item_kind": "skill", "item_ref": ss.uuid, "item_name": display or ss.title, "item_version": version}
        if ss.set_type not in (None, "extraction"):
            raise HTTPException(status_code=422, detail="Only workflows, extractions, Skills and knowledge bases can be evaluated.")
        updated = getattr(ss, "updated_at", None)
        return {"item_kind": "search_set", "item_ref": ss.uuid, "item_name": display or ss.title,
                "item_version": updated.isoformat() if updated else None}
    kb = await KnowledgeBase.get(oid)
    if kb is None:
        raise HTTPException(status_code=404, detail="That knowledge base no longer exists.")
    updated = getattr(kb, "updated_at", None)
    return {"item_kind": "knowledge_base", "item_ref": kb.uuid, "item_name": display or kb.title,
            "item_version": updated.isoformat() if updated else None}


DATA_STATEMENT_MAX = 2000


async def get_data_statement() -> str:
    """What this deployment tells evaluators about their documents; empty until an admin writes it."""
    from app.models.system_config import SystemConfig

    config = await SystemConfig.get_config()
    return str((config.catalog_evaluation_config or {}).get("data_statement") or "").strip()


async def set_data_statement(user: User, text: str) -> str:
    """Only admins: it is a statement of this deployment's data policy."""
    from app.models.system_config import SystemConfig

    if not getattr(user, "is_admin", False):
        raise HTTPException(status_code=403, detail="Only admins can change what evaluators are told about their data.")
    config = await SystemConfig.get_config()
    statement = (text or "").strip()[:DATA_STATEMENT_MAX]
    config.catalog_evaluation_config = {**(config.catalog_evaluation_config or {}), "data_statement": statement}
    await config.save()
    return statement


async def item_problem(item_kind: Optional[str], item_ref: str) -> Optional[str]:
    """Why this item can't be run right now, in words for the evaluator; None when it can.

    An evaluation of an item that can't run tells the catalog team nothing
    and wastes the evaluator's time (a knowledge base whose sources all
    failed to index was evaluated in QA: the report was about the outage).
    """
    if item_kind == "workflow":
        wf = await Workflow.get(PydanticObjectId(item_ref)) if PydanticObjectId.is_valid(item_ref) else None
        if wf is None:
            return "The workflow no longer exists."
        if not wf.steps:
            return "The workflow has no steps."
    elif item_kind in ("search_set", "skill"):
        ss = await SearchSet.find_one({"uuid": item_ref})
        if ss is None:
            return "The extraction no longer exists." if item_kind == "search_set" else "The Skill no longer exists."
        if item_kind == "search_set" and not await SearchSetItem.find({"searchset": item_ref}).count():
            return "The extraction has no fields."
    elif item_kind == "knowledge_base":
        kb = await KnowledgeBase.find_one({"uuid": item_ref})
        if kb is None:
            return "The knowledge base no longer exists."
        if kb.status != "ready" and not kb.sources_ready:
            return f"The knowledge base can't answer questions yet: none of its sources are ready (status: {kb.status})."
    return None


# ---------------------------------------------------------------------------
# Invites
# ---------------------------------------------------------------------------

async def create_invite(
    *, user: User, settings: Settings, item_kind: str, item_id: str, invitee_email: str,
    invitee_name: str = "", note: str = "", document_mode: str = "provided",
    document_uuids: Optional[list[str]] = None, expires_in_days: Optional[int] = DEFAULT_EXPIRY_DAYS,
    send_email: bool = True, audience: Audience = "person",
) -> CatalogEvaluationInvite:
    require_manager(user)
    item = await resolve_catalog_item(item_kind, item_id, user)
    problem = await item_problem(item["item_kind"], item["item_ref"])
    if problem:
        raise HTTPException(status_code=409, detail=f"This item can't be evaluated right now. {problem}")
    if audience == "everyone":
        invitee_email, invitee_name, send_email, expires_in_days = "", "", False, None
    elif not invitee_email.strip():
        raise HTTPException(status_code=422, detail="Enter the email address to invite.")

    doc_uuids = list(dict.fromkeys(document_uuids or []))
    if document_mode == "none":
        if item["item_kind"] != "knowledge_base":
            raise HTTPException(status_code=422, detail="Only knowledge bases can be evaluated without a document.")
        if doc_uuids:
            raise HTTPException(status_code=422, detail="Leave documents out when no document is needed.")
    elif document_mode == "upload":
        if doc_uuids:
            raise HTTPException(status_code=422, detail="Leave documents out when the evaluator uploads their own.")
    elif document_mode in ("provided", "synthetic"):
        if not doc_uuids:
            raise HTTPException(status_code=422, detail="Choose at least one document, or ask the evaluator to upload their own.")
    else:
        raise HTTPException(status_code=422, detail="Unknown document choice.")
    if len(doc_uuids) > MAX_DOCUMENTS:
        raise HTTPException(status_code=422, detail=f"Choose at most {MAX_DOCUMENTS} documents.")
    for doc_uuid in doc_uuids:
        doc = await access_control.get_authorized_document(doc_uuid, user)
        if doc is None or doc.soft_deleted:
            raise HTTPException(status_code=404, detail="One of the chosen documents isn't available to you.")
        if extraction_in_flight(doc):
            raise HTTPException(status_code=409, detail=f'"{doc.title}" is still being read. Invite once it\'s ready.')

    expires_at = None
    if expires_in_days:
        expires_at = _now() + datetime.timedelta(days=max(1, min(int(expires_in_days), MAX_EXPIRY_DAYS)))

    invite = CatalogEvaluationInvite(
        token=secrets.token_urlsafe(32),
        document_mode=document_mode,
        document_uuids=doc_uuids,
        invitee_email=invitee_email.strip(),
        invitee_name=invitee_name.strip(),
        note=note.strip(),
        created_by_user_id=user.user_id,
        expires_at=expires_at,
        audience=audience,
        **item,
    )
    try:
        await invite.insert()
    except DuplicateKeyError as exc:
        if (exc.details or {}).get("keyPattern") == {"audience": 1, "item_kind": 1, "item_ref": 1}:
            raise HTTPException(status_code=409, detail="This item is already on the evaluation requests.") from exc
        raise
    if send_email:
        await send_invite_email(invite, user, settings)
    return invite


def invite_url(invite: CatalogEvaluationInvite, settings: Settings) -> str:
    return f"{settings.frontend_url}/evaluate?token={invite.token}"


async def send_invite_email(invite: CatalogEvaluationInvite, inviter: User, settings: Settings) -> bool:
    from app.services.email_service import catalog_evaluation_invite_email, send_email

    no_document = invite.document_mode == "none" or (
        invite.item_kind == "knowledge_base" and invite.document_mode == "upload"
    )
    subject, html = catalog_evaluation_invite_email(
        inviter_name=inviter.name or inviter.email or "A colleague",
        invitee_name=invite.invitee_name,
        item_name=invite.item_name,
        item_kind_label=KIND_LABELS.get(invite.item_kind, "item"),
        note=invite.note,
        upload_own=invite.document_mode == "upload" and not no_document,
        document_mode="none" if no_document else invite.document_mode,
        accept_url=invite_url(invite, settings),
    )
    try:
        sent = await send_email(invite.invitee_email, subject, html, settings=settings, email_type="catalog_evaluation_invite")
    except Exception as exc:  # the invite stands; the admin can copy the link
        logger.exception("Could not send catalog evaluation invite %s", invite.uuid)
        sent, invite.email_error = False, str(exc)[:300]
    if sent:
        invite.email_sent_at, invite.email_error = _now(), None
    elif not invite.email_error:
        invite.email_error = "The email could not be sent. Copy the link and send it yourself."
    await invite.save()
    return sent


async def revoke_invite(invite_uuid: str, user: User) -> CatalogEvaluationInvite:
    require_manager(user)
    invite = await CatalogEvaluationInvite.find_one({"uuid": invite_uuid})
    if invite is None:
        raise HTTPException(status_code=404, detail="Invite not found.")
    if invite.audience == "debrief":
        # One standing record per item, found by its item for good: turning
        # it off would stop everyone's debrief of the item, with no way back.
        raise HTTPException(status_code=409, detail="An item's debriefs can't be turned off.")
    if invite.revoked_at is None:
        invite.revoked_at = _now()
        await invite.save()
    return invite


async def public_invite_info(token: str) -> dict[str, Any]:
    """What the link page shows before sign-in. No document content.

    An expired link still answers, marked ``expired``: someone who already
    started can come back and resume (``open_evaluation`` allows that), and
    the page needs the link's details to sign them in. A link that was
    turned off answers 410.
    """
    invite = await CatalogEvaluationInvite.find_one({"token": token, "audience": {"$nin": ["everyone", "debrief"]}}) if token else None
    if invite is None:
        raise HTTPException(status_code=404, detail="This evaluation link isn't valid.")
    if invite.revoked_at is not None:
        raise HTTPException(status_code=410, detail="This evaluation link was turned off.")
    inviter = await User.find_one({"user_id": invite.created_by_user_id})
    return {
        "item_name": invite.item_name,
        "item_kind": invite.item_kind,
        "item_kind_label": KIND_LABELS.get(invite.item_kind, "item"),
        "inviter_name": (inviter.name if inviter else "") or "",
        "invitee_email": invite.invitee_email,
        "invitee_name": invite.invitee_name,
        "note": invite.note,
        "document_mode": invite.document_mode,
        "document_count": len(invite.document_uuids),
        "data_statement": await get_data_statement(),
        "expired": not invite.usable(),
    }


# ---------------------------------------------------------------------------
# Opening an evaluation
# ---------------------------------------------------------------------------

async def open_evaluation(token: str, user: User, settings: Settings) -> dict[str, Any]:
    """Start (or resume) this person's evaluation from an invite link.

    The evaluation row is claimed first, so a double click can't make two
    chats or two sets of copies; its documents are copied into the
    evaluator's own files and its chat is created after that.
    """
    invite = await CatalogEvaluationInvite.find_one({"token": token, "audience": {"$nin": ["everyone", "debrief"]}}) if token else None
    if invite is None:
        raise HTTPException(status_code=404, detail="This evaluation link isn't valid.")
    return await _open_invite(invite, user, settings)


async def open_request(request_uuid: str, user: User, settings: Settings) -> dict[str, Any]:
    """Start (or resume) the signed-in person's evaluation from a request on Home."""
    invite = await CatalogEvaluationInvite.find_one({"uuid": request_uuid, "audience": "everyone"})
    if invite is None:
        raise HTTPException(status_code=404, detail="That evaluation request isn't available.")
    return await _open_invite(invite, user, settings)


def _turned_off(invite: Optional[CatalogEvaluationInvite]) -> bool:
    """Whether evaluations already started on ``invite`` must stop.

    Turning off an emailed invite's link stops everything on it. Taking a
    request off Home only stops new people starting it: someone partway
    through can still finish and submit.
    """
    return invite is not None and invite.revoked_at is not None and invite.audience != "everyone"


async def _open_invite(
    invite: CatalogEvaluationInvite, user: User, settings: Settings, *,
    own_document_uuids: Optional[list[str]] = None, prior_run_note: str = "",
) -> dict[str, Any]:
    """``own_document_uuids`` and ``prior_run_note`` are a debrief's: the
    person's own documents the item was used on, and chat's account of what
    it produced."""
    debrief = invite.audience == "debrief"
    existing = await CatalogEvaluation.find_one({"invite_uuid": invite.uuid, "user_id": user.user_id})
    # They deleted the conversation: start again rather than point at
    # nothing. The old record goes only once every check below has passed
    # and a replacement is about to be made.
    abandoned = existing if existing is not None and await _abandoned(existing) else None
    if abandoned is not None:
        existing = None
    # An evaluation already under way can be resumed after the link expires,
    # as the email promises; a link that was turned off opens nothing.
    if existing is None and not invite.usable():
        if invite.audience == "everyone":
            raise HTTPException(status_code=410, detail="That evaluation request was taken down.")
        raise HTTPException(status_code=410, detail="This evaluation link has expired or was turned off.")
    if _turned_off(invite):
        raise HTTPException(status_code=410, detail="This evaluation link has expired or was turned off.")
    if existing is not None:
        return await _resumed(existing, invite)

    from app.services import organization_service

    if invite.audience in ("everyone", "debrief"):
        catalog = await _home_catalog_details(invite)
        if catalog is None:
            raise HTTPException(status_code=409, detail="This item is no longer in the shared catalog.")
        organization_ids, _ = catalog
    else:
        organization_ids = await _current_organization_ids(invite)
    if not access_control._org_scope_allows(organization_ids, await organization_service.get_user_org_ancestry(user)):
        raise HTTPException(
            status_code=403,
            detail=f'"{invite.item_name}" is only available to certain organizations, and your account isn\'t in one.'
                   + ("" if debrief else " Ask the person who invited you."),
        )
    problem = await item_problem(invite.item_kind, invite.item_ref)
    if problem:
        raise HTTPException(
            status_code=409,
            detail=f'"{invite.item_name}" isn\'t working right now, so there\'s nothing to evaluate yet. '
                   + ("Try again once it's fixed." if debrief
                      else "Let the person who invited you know; this link will work once it's fixed."),
        )
    sources = []
    for doc_uuid in invite.document_uuids:
        source = await SmartDocument.find_one({"uuid": doc_uuid})
        if source is None or source.soft_deleted:
            continue  # removed since the invite; the evaluation says what's attached
        if extraction_in_flight(source):
            raise HTTPException(status_code=409, detail="A document for this evaluation is still being prepared. Try again in a minute.")
        sources.append(source)

    team_id = str(user.current_team) if user.current_team else None
    # Being named is one choice per person and item, so a second report on
    # the same item starts with the choice already made (or already removed).
    earlier = await CatalogEvaluation.find(await _same_person_and_item(invite, user.user_id)).sort("-updated_at").to_list()
    reused: list[str] = []
    copy_sources: dict[str, str] = {}
    abandoned_raw: Optional[dict] = None
    if abandoned is not None:
        # Read above for its name choice; now its record goes. The copies it
        # made are used again, so there is not a second set.
        kept = await SmartDocument.find(
            {"uuid": {"$in": list(abandoned.provided_document_uuids)}, "user_id": user.user_id}
        ).to_list() if abandoned.provided_document_uuids else []
        surviving = [d for d in kept if not d.soft_deleted]
        reused = [d.uuid for d in surviving]
        made_from = dict(abandoned.provided_document_sources or {})
        copy_sources = {uuid: made_from[uuid] for uuid in reused if uuid in made_from}
        if made_from:
            # Only the documents whose own copy is gone are copied again.
            have = set(copy_sources.values())
            sources = [source for source in sources if source.uuid not in have]
        else:
            # A record from before copies recorded their document: nothing
            # says which is which, so the copies that remain are what it has.
            sources = [] if reused else sources
        # Kept as it was, to put back if the new one cannot be made: its
        # name removal and its copies must not be lost to a failed restart.
        abandoned_raw = await CatalogEvaluation.get_motor_collection().find_one({"uuid": abandoned.uuid})
        await _discard_abandoned(abandoned, settings)
    evaluation = CatalogEvaluation(
        credit_opt_in=bool(earlier and earlier[0].credit_opt_in) and not any(e.credit_removed for e in earlier),
        credit_label=earlier[0].credit_label if earlier and not any(e.credit_removed for e in earlier) else "",
        credit_removed=any(e.credit_removed for e in earlier),
        invite_uuid=invite.uuid,
        user_id=user.user_id,
        evaluator_email=user.email or "",
        evaluator_name=user.name or "",
        conversation_uuid=str(uuid_mod.uuid4()),
        prior_run_note=prior_run_note.strip()[:6000] if debrief else "",
        # What they have in front of them as they begin, whichever way they came.
        item_version=await _item_version_now(invite),
        # A debrief's card says the catalog team can read the conversation,
        # and starting it is the person's click on that card.
        transcript_notice=debrief,
    )
    own = list(dict.fromkeys(own_document_uuids or []))[:MAX_DOCUMENTS] if debrief else []
    if own:
        owned = await SmartDocument.find({"uuid": {"$in": own}, "user_id": user.user_id}).to_list()
        usable = {d.uuid for d in owned if not d.soft_deleted}
        own = [u for u in own if u in usable]
    try:
        await evaluation.insert()
    except DuplicateKeyError:
        existing = await CatalogEvaluation.find_one({"invite_uuid": invite.uuid, "user_id": user.user_id})
        if existing is None:
            raise
        return await _resumed(existing, invite)

    copies: list[str] = list(reused)
    made: list[str] = []
    try:
        from app.services.file_service import copy_document_into

        for source in sources:
            copy = await copy_document_into(source, settings, user=user, team_id=None, folder="0", title=source.title)
            copies.append(copy["uuid"])
            made.append(copy["uuid"])
            copy_sources[copy["uuid"]] = source.uuid

        conversation = ChatConversation(
            uuid=evaluation.conversation_uuid,
            title=f"{'Debrief' if debrief else 'Evaluation'}: {invite.item_name}"[:200],
            user_id=user.user_id,
            team_id=team_id,
            catalog_evaluation_uuid=evaluation.uuid,
            scope_document_uuids=[*copies, *own] or None,
        )
        if invite.item_kind == "skill" and not debrief:
            # A debrief talks about a Skill already used; it neither runs it
            # again nor accepts a newer version on the person's behalf.
            # The Skill under evaluation is active from the start, as if they
            # had chosen it: opening the link is that choice, and a catalog
            # Skill was checked by an examiner. Otherwise chat would apply its
            # text from an unapproved selection card, which isn't the Skill as
            # people really use it.
            from app.services import skill_service

            conversation.active_skill = await skill_service.snapshot_skill(invite.item_ref, user)
            await skill_service.accept_skill(user, conversation.active_skill)
        await conversation.insert()
        activity = await activity_service.activity_start(
            type=ActivityType.CONVERSATION,
            title=conversation.title,
            user_id=user.user_id,
            team_id=team_id,
            conversation_id=conversation.uuid,
        )
        # Nothing runs until the evaluator's first turn; don't show it as working.
        if activity.id is not None:
            await activity_service.activity_finish(activity.id, status=ActivityStatus.COMPLETED)
    except Exception:
        # Leave nothing half-made: the next click starts again cleanly. Only
        # what this attempt copied; earlier copies are the person's files.
        await _undo_open(evaluation, made, settings)
        if abandoned_raw is not None:
            try:
                await CatalogEvaluation.get_motor_collection().insert_one(abandoned_raw)
            except Exception:
                logger.exception("Could not put back evaluation %s after a failed restart", abandoned_raw.get("uuid"))
        raise

    evaluation.provided_document_uuids = copies
    evaluation.uploaded_document_uuids = own
    evaluation.updated_at = _now()
    # These fields alone: a name choice or an examiner's removal may have
    # reached this record while its documents were being copied.
    await evaluation.set({
        "provided_document_uuids": copies, "provided_document_sources": copy_sources,
        "uploaded_document_uuids": own, "updated_at": evaluation.updated_at,
    })
    return await _opened(evaluation, invite, created=True, copies=copies)


# ---------------------------------------------------------------------------
# Debriefs: started by the person, from their own chat, after using a sample
# ---------------------------------------------------------------------------

def _debrief_token(item_kind: str, item_ref: str) -> str:
    # Not a secret: a debrief opens by item, for a signed-in person who can
    # use that item. The token only makes "one record per item" a unique key,
    # and the link endpoints never look up a debrief record.
    return f"debrief:{item_kind}:{item_ref}"


async def sample_item(item_kind: str, item_ref: str, user: User) -> dict[str, Any]:
    """The sample-library item a chat tool's reference names, as ``resolve_catalog_item`` returns it."""
    from app.services import catalog_provenance

    obj = await catalog_provenance._load(item_kind, item_ref) if item_kind in catalog_provenance.KINDS else None
    if obj is None or not getattr(obj, "verified", False):
        raise HTTPException(status_code=404, detail="Only items in the sample library can be debriefed.")
    library_kind = {"skill": "search_set"}.get(item_kind, item_kind)
    item = await resolve_catalog_item(library_kind, str(obj.id), user)
    # An item limited to certain organizations is not named to someone
    # outside them, and no debrief record is made for it on their say-so.
    from app.services import organization_service

    if not access_control._org_scope_allows(item["organization_ids"], await organization_service.get_user_org_ancestry(user)):
        raise HTTPException(status_code=404, detail="Only items in the sample library can be debriefed.")
    return item


async def debrief_status(user: User, item_kind: str, item_ref: str) -> Optional[str]:
    """Where this person stands with the item: None, "in_progress" (a debrief
    under way) or "submitted" (they reported on it, by a debrief, an invite
    or a Home request)."""
    invites = await CatalogEvaluationInvite.find({"item_kind": item_kind, "item_ref": item_ref}).to_list()
    if not invites:
        return None
    mine = await CatalogEvaluation.find(
        {"invite_uuid": {"$in": [i.uuid for i in invites]}, "user_id": user.user_id}
    ).to_list()
    if any(e.status == "submitted" for e in mine):
        return "submitted"
    debriefs = {i.uuid for i in invites if i.audience == "debrief"}
    for evaluation in mine:
        # One whose conversation was deleted will start afresh, so the card
        # must offer a new debrief, with its summary and files.
        if evaluation.invite_uuid in debriefs and not await _abandoned(evaluation):
            return evaluation.status
    return None


async def open_debrief(
    user: User, settings: Settings, *, item_kind: str, item_ref: str,
    document_uuids: Optional[list[str]] = None, prior_run_note: str = "",
) -> dict[str, Any]:
    """Start (or resume) this person's debrief of a sample they used in their own chat.

    Nobody invited them, so nobody is told when they submit: the report
    joins the item's others on the Evaluations tab.
    """
    item = await sample_item(item_kind, item_ref, user)
    token = _debrief_token(item["item_kind"], item["item_ref"])
    invite = await CatalogEvaluationInvite.find_one({"token": token})
    if invite is None:
        invite = CatalogEvaluationInvite(
            token=token, audience="debrief", document_mode="upload", created_by_user_id="system",
            item_kind=item["item_kind"], item_ref=item["item_ref"], item_name=item["item_name"],
            organization_ids=item["organization_ids"],
        )
        try:
            await invite.insert()
        except DuplicateKeyError:  # someone else's first debrief of this item, just now
            invite = await CatalogEvaluationInvite.find_one({"token": token})
            if invite is None:
                raise
    elif invite.item_name != item["item_name"]:
        invite.item_name = item["item_name"]
        await invite.save()
    return await _open_invite(
        invite, user, settings, own_document_uuids=document_uuids, prior_run_note=prior_run_note,
    )


_CREDIT_PART_MAX = 60
_CREDIT_PUNCTUATION = " .,'-&()"


def _credit_part(text: Optional[str]) -> str:
    """A name or office as it may be shown on an item to everyone, and read
    by chat: letters, digits and a little punctuation, on one line, short.
    An account's name is free text its owner types."""
    import unicodedata

    kept = "".join(
        ch if ch.isalnum() or ch in _CREDIT_PUNCTUATION else " "
        for ch in unicodedata.normalize("NFKC", text or "")
    )
    return " ".join(kept.split())[:_CREDIT_PART_MAX].strip()


async def credit_label_for(user: User) -> str:
    """How the person would be named on an item: their name, and their office when it is on record."""
    from app.models.organization import Organization

    # No comma in the name: "Name, Office" is how a recorded office reads,
    # and a typed name must not be able to imitate one.
    name = " ".join(_credit_part(user.name).replace(",", " ").split())
    if not name:
        return ""
    organization = await Organization.find_one({"uuid": user.organization_id}) if getattr(user, "organization_id", None) else None
    office = _credit_part(organization.name) if organization else ""
    return f"{name}, {office}" if office else name


async def _own_evaluation(evaluation_uuid: str, user: User) -> CatalogEvaluation:
    evaluation = await CatalogEvaluation.find_one({"uuid": evaluation_uuid, "user_id": user.user_id})
    if evaluation is None:
        raise HTTPException(status_code=404, detail="Evaluation not found.")
    return evaluation


_CREDIT_FIELDS = ("credit_opt_in", "credit_label", "credit_removed")
# Written by the catalog team and the reminder task, each alone, while the
# person's chat may hold an older copy of the record.
_TEAM_FIELDS = ("followups", "replies", "reminded_at")


async def _save(evaluation: CatalogEvaluation) -> None:
    """Save an evaluation loaded earlier, without its credit fields: those
    are written only by the person's own tick and an examiner's removal, and
    a whole-record save here would put back the value this copy was read with."""
    await evaluation.set(evaluation.model_dump(exclude={"id", "revision_id", *_CREDIT_FIELDS, *_TEAM_FIELDS}))


async def _same_person_and_item(invite: Optional[CatalogEvaluationInvite], user_id: str) -> dict[str, Any]:
    """Every evaluation this person has of the invite's item: by an invite, a Home request or a debrief."""
    if invite is None:
        return {"user_id": user_id, "invite_uuid": "-"}
    invites = await CatalogEvaluationInvite.find({"item_kind": invite.item_kind, "item_ref": invite.item_ref}).to_list()
    return {"user_id": user_id, "invite_uuid": {"$in": [i.uuid for i in invites] or [invite.uuid]}}


async def _credit_scope(evaluation: CatalogEvaluation) -> dict[str, Any]:
    invite = await CatalogEvaluationInvite.find_one({"uuid": evaluation.invite_uuid})
    if invite is None:
        return {"uuid": evaluation.uuid}
    return await _same_person_and_item(invite, evaluation.user_id)


_SETUP_GRACE_SECONDS = 300


async def _item_version_now(invite: CatalogEvaluationInvite) -> Optional[str]:
    """The content version of the invite's item as it is now."""
    from app.services.item_versions import content_version

    if invite.item_kind == "workflow":
        obj: Any = await Workflow.get(PydanticObjectId(invite.item_ref)) if PydanticObjectId.is_valid(invite.item_ref) else None
    elif invite.item_kind == "knowledge_base":
        obj = await KnowledgeBase.find_one({"uuid": invite.item_ref})
    else:
        obj = await SearchSet.find_one({"uuid": invite.item_ref})
    return await content_version(invite.item_kind, obj) if obj is not None else None


async def _discard_abandoned(evaluation: CatalogEvaluation, settings: Settings) -> None:
    """Remove an abandoned evaluation's record. Its document copies stay:
    they have been in the person's files since, and may be renamed, revised
    or used elsewhere. Starting again uses them (see ``_open_invite``)."""
    await _undo_open(evaluation, [], settings)
    # _undo_open logs and carries on; the record must be gone before another
    # is made for the same person and invite.
    leftover = await CatalogEvaluation.find_one({"uuid": evaluation.uuid})
    if leftover is not None:
        await leftover.delete()


def _utc(value: Optional[datetime.datetime]) -> Optional[datetime.datetime]:
    """Attach UTC tzinfo to naive Mongo datetimes so JS never parses them as local time."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)


def _in_setup_grace(evaluation: Any) -> bool:
    """Whether an unfinished evaluation was started so recently another tab may still be setting it up."""
    ts = getattr(evaluation, "started_at", None) or getattr(evaluation, "updated_at", None)
    if ts is None:
        return False
    started = _utc(ts)
    assert started is not None
    return (_now() - started).total_seconds() < _SETUP_GRACE_SECONDS


async def _abandoned(evaluation: Any) -> bool:
    """An unfinished evaluation whose conversation was deleted. A recent one
    may still be being set up by another tab: copying an invite's documents
    can take as long as the page waits for it (two minutes), so one is not
    judged abandoned until well past that."""
    if evaluation.status == "submitted":
        return False
    if _in_setup_grace(evaluation):
        return False
    return await ChatConversation.find_one({"uuid": evaluation.conversation_uuid}) is None


async def get_credit(evaluation_uuid: str, user: User) -> dict[str, Any]:
    """The evaluator's choice as it stands now, for the card that shows it:
    a card keeps the answer it was made with, and the choice can change after."""
    evaluation = await _own_evaluation(evaluation_uuid, user)
    removed = evaluation.credit_removed or await _credit_was_removed(evaluation)
    return {
        "credit_opt_in": evaluation.credit_opt_in and not removed, "credit_label": "" if removed else evaluation.credit_label,
        "credit_as": await credit_label_for(user), "credit_removed": removed,
    }


async def _credit_was_removed(evaluation: CatalogEvaluation) -> bool:
    """An examiner took this person's name off the item, on any of their reports of it."""
    return await CatalogEvaluation.find({**await _credit_scope(evaluation), "credit_removed": True}).count() > 0


async def set_credit(evaluation_uuid: str, user: User, show_name: bool) -> dict[str, Any]:
    """The evaluator's own choice to be named on the item. Theirs alone, before or after submitting."""
    evaluation = await _own_evaluation(evaluation_uuid, user)
    removed = evaluation.credit_removed or await _credit_was_removed(evaluation)
    if show_name and removed:
        raise HTTPException(status_code=403, detail="The catalog team took your name off this item.")
    label = await credit_label_for(user) if show_name else ""
    if show_name and not label:
        raise HTTPException(status_code=422, detail="Add your name to your account first, so there is a name to show.")
    # These two fields alone: a save of the whole record here could undo a
    # submission made a moment ago, and one made elsewhere could undo this.
    # One choice per person and item: every report they made of it agrees,
    # so the pill and each of their cards say the same thing.
    await CatalogEvaluation.find(await _credit_scope(evaluation)).update_many(
        {"$set": {"credit_opt_in": bool(show_name), "credit_label": label}}
    )
    return {
        "credit_opt_in": bool(show_name), "credit_label": label,
        "credit_as": await credit_label_for(user), "credit_removed": removed,
    }


async def remove_credit(evaluation_uuid: str, user: User) -> dict[str, Any]:
    """An admin or examiner takes a name off an item. The person cannot put it back."""
    require_manager(user)
    evaluation = await CatalogEvaluation.find_one({"uuid": evaluation_uuid})
    if evaluation is None:
        raise HTTPException(status_code=404, detail="Evaluation not found.")
    # Off the item, not off one report: a later report must not bring it back.
    removal = {"credit_opt_in": False, "credit_label": "", "credit_removed": True}
    await CatalogEvaluation.find(await _credit_scope(evaluation)).update_many({"$set": removal})
    for field, value in removal.items():
        setattr(evaluation, field, value)
    return serialize_evaluation(evaluation)


async def forget_credit(user_id: str) -> None:
    """Take a person's name off every item, when their account is deleted."""
    await CatalogEvaluation.find({"user_id": user_id}).update_many(
        {"$set": {"credit_opt_in": False, "credit_label": ""}}
    )


async def _current_organization_ids(invite: CatalogEvaluationInvite) -> list[str]:
    """The item's organization limits now, not as they were when invited.

    An admin can limit an item after the invite went out; the run tools
    enforce the current limits, so checking the invite's copy would let an
    outside evaluator in only to fail mid-chat. Falls back to the invite's
    copy when the item can't be found (``item_problem`` then refuses it).
    """
    item_id = await _catalog_item_id(invite)
    if item_id is None:
        return list(invite.organization_ids)
    meta = await _catalog_metadata(invite, item_id)
    return list((meta.organization_ids if meta else None) or [])


def _catalog_kind(invite: CatalogEvaluationInvite) -> str:
    return "search_set" if invite.item_kind == "skill" else invite.item_kind


async def _catalog_item_id(invite: CatalogEvaluationInvite) -> Optional[PydanticObjectId]:
    if invite.item_kind == "workflow":
        return PydanticObjectId(invite.item_ref) if PydanticObjectId.is_valid(invite.item_ref) else None
    item = (
        await SearchSet.find_one({"uuid": invite.item_ref})
        if invite.item_kind in ("search_set", "skill")
        else await KnowledgeBase.find_one({"uuid": invite.item_ref})
    )
    return item.id if item is not None else None


async def _catalog_metadata(invite: CatalogEvaluationInvite, item_id: PydanticObjectId) -> Optional[VerifiedItemMetadata]:
    return await VerifiedItemMetadata.find_one({"item_kind": _catalog_kind(invite), "item_id": str(item_id)})


async def _undo_open(evaluation: CatalogEvaluation, copies: list[str], settings: Settings) -> None:
    import asyncio

    from app.services.document_manager import get_document_manager
    from app.services.storage import get_storage

    storage = get_storage(settings) if copies else None
    for doc_uuid in copies:
        try:
            doc = await SmartDocument.find_one({"uuid": doc_uuid})
            if doc is not None and storage is not None:
                await doc.delete()
                await storage.delete(doc.path)
        except Exception:
            logger.exception("Could not remove evaluation copy %s", doc_uuid)
        # Each copy's indexing was queued as it was made; a worker may
        # already have indexed it. Indexing a copy whose row is gone stops
        # on its own, so only chunks written before now are left to remove.
        try:
            await asyncio.to_thread(get_document_manager().delete_document, evaluation.user_id, doc_uuid)
        except Exception:
            logger.exception("Could not remove search chunks of evaluation copy %s", doc_uuid)
    try:
        conversation = await ChatConversation.find_one({"uuid": evaluation.conversation_uuid})
        if conversation is not None:
            await conversation.delete()
        await evaluation.delete()
    except Exception:
        logger.exception("Could not undo evaluation %s", evaluation.uuid)


async def _resumed(evaluation: CatalogEvaluation, invite: CatalogEvaluationInvite) -> dict[str, Any]:
    if await ChatConversation.find_one({"uuid": evaluation.conversation_uuid}) is None:
        # Another tab is still setting this evaluation up (or just failed to).
        raise HTTPException(status_code=409, detail="This evaluation is still being prepared. Try again in a moment.")
    return await _opened(evaluation, invite, created=False, copies=evaluation.provided_document_uuids)


async def _opened(
    evaluation: CatalogEvaluation, invite: CatalogEvaluationInvite, *, created: bool, copies: list[str],
) -> dict[str, Any]:
    conversation = await ChatConversation.find_one({"uuid": evaluation.conversation_uuid})
    if invite.audience == "debrief":
        # A debrief has no copies: the person's own documents are what the
        # chat is about, and the page that starts it attaches what is listed here.
        copies = [*copies, *evaluation.uploaded_document_uuids]
    docs = await SmartDocument.find({"uuid": {"$in": copies}}).to_list() if copies else []
    titles = {d.uuid: d.title for d in docs}
    return {
        "evaluation_uuid": evaluation.uuid,
        "conversation_uuid": evaluation.conversation_uuid,
        "created": created,
        # False until the first turn: the link page then starts the chat, also
        # when someone opened the link before and left before it began.
        "started": bool(conversation and conversation.messages),
        "status": evaluation.status,
        "item_name": invite.item_name,
        "item_kind": invite.item_kind,
        "document_mode": invite.document_mode,
        "documents": [{"uuid": u, "title": titles[u]} for u in copies if u in titles],
    }


# ---------------------------------------------------------------------------
# Chat side
# ---------------------------------------------------------------------------

async def evaluation_for_conversation(conversation: Any) -> Optional[CatalogEvaluation]:
    evaluation_uuid = getattr(conversation, "catalog_evaluation_uuid", None)
    if not evaluation_uuid:
        return None
    evaluation = await CatalogEvaluation.find_one({"uuid": evaluation_uuid})
    if evaluation is None or evaluation.user_id != getattr(conversation, "user_id", None):
        return None
    return evaluation


async def chat_context(evaluation: CatalogEvaluation, conversation: Any) -> dict[str, Any]:
    """Everything chat needs to know about the evaluation it is running."""
    invite = await CatalogEvaluationInvite.find_one({"uuid": evaluation.invite_uuid})
    provided = list(evaluation.provided_document_uuids)
    # Their own documents attached in this chat, kept once seen so the report
    # can say what the item was tried on even after they're deselected.
    attached = [u for u in (getattr(conversation, "scope_document_uuids", None) or []) if u not in provided]
    if attached:
        owned = {d.uuid for d in await SmartDocument.find({"uuid": {"$in": attached}, "user_id": evaluation.user_id}).to_list()}
        new = [u for u in attached if u in owned and u not in evaluation.uploaded_document_uuids]
        if new:
            evaluation.uploaded_document_uuids = [*evaluation.uploaded_document_uuids, *new]
            await _save(evaluation)
    doc_uuids = provided + evaluation.uploaded_document_uuids
    found = {d.uuid: d for d in await SmartDocument.find({"uuid": {"$in": doc_uuids}, "user_id": evaluation.user_id}).to_list()} if doc_uuids else {}
    synthetic = bool(invite and invite.document_mode == "synthetic")
    inviter = (
        await User.find_one({"user_id": invite.created_by_user_id})
        if invite and invite.audience == "person" else None
    )
    problem = None
    if invite and evaluation.status != "submitted":
        problem = await item_problem(invite.item_kind, invite.item_ref)
        if problem and problem != evaluation.item_problem:
            evaluation.item_problem = problem[:500]
            await _save(evaluation)
    return {
        "item_kind": invite.item_kind if invite else None,
        "item_name": invite.item_name if invite else "",
        "item_ref": invite.item_ref if invite else "",
        "item_ref_label": "workflow_id" if invite and invite.item_kind == "workflow" else "uuid",
        "document_mode": invite.document_mode if invite else None,
        "audience": invite.audience if invite else None,
        "note": invite.note if invite else "",
        "inviter_name": ((inviter.name or "").strip() if inviter else ""),
        "data_statement": await get_data_statement(),
        "documents": [
            {"uuid": u, "title": found[u].title, "synthetic": synthetic and u in provided}
            for u in doc_uuids if u in found and not found[u].soft_deleted
        ],
        "revoked": _turned_off(invite),
        "self_started": bool(invite and invite.audience == "debrief"),
        "prior_run_note": evaluation.prior_run_note,
        # Only what's wrong now: an earlier problem stays on the record for
        # admins, but a fixed item can be evaluated.
        "item_problem": problem,
        "replies": [{"by": r.by_name, "text": r.text} for r in evaluation.replies],
        "status": evaluation.status,
        "progress_note": evaluation.progress_note,
        "has_progress": evaluation.report.has_content(),
        "report": evaluation.report.model_dump(exclude_none=True),
    }


_LIST_FIELDS = ("corrections", "suggested_changes", "open_questions")


async def save_progress(
    evaluation: CatalogEvaluation, updates: dict[str, Any], progress_note: str = "", problem: str = "",
) -> CatalogEvaluation:
    """Merge chat's update into the saved report. Sections replace; lists replace when given."""
    if evaluation.status == "submitted":
        raise HTTPException(status_code=409, detail="This evaluation was already submitted.")
    await _require_open_invite(evaluation)
    merged = evaluation.report.model_dump()
    for key, value in updates.items():
        if key not in EvaluationReport.model_fields or value is None:
            continue
        merged[key] = value
    evaluation.report = EvaluationReport.model_validate(merged)
    if progress_note:
        evaluation.progress_note = progress_note.strip()[:500]
    if problem.strip():
        evaluation.item_problem = problem.strip()[:500]
    evaluation.updated_at = _now()
    await _save(evaluation)
    return evaluation


def missing_for_submit(report: EvaluationReport) -> list[str]:
    missing = []
    if report.verdict is None:
        missing.append("whether they would use it (verdict)")
    if not (report.what_worked or report.what_was_wrong or report.what_is_missing):
        missing.append("what worked, what was wrong, or what is missing")
    return missing


VERDICT_LABELS = {"useful": "Useful as it is", "needs_fixes": "Useful once fixed", "not_useful": "Not useful"}


def summary_text(evaluation: CatalogEvaluation, item_name: str) -> str:
    report = evaluation.report
    verdict = VERDICT_LABELS.get(report.verdict or "", "No verdict")
    parts = [f"{verdict}: {item_name}."]
    if report.suggested_changes:
        parts.append(f"{len(report.suggested_changes)} suggested change(s).")
    if report.corrections:
        parts.append(f"{len(report.corrections)} corrected value(s).")
    drafted = [name for name in ("current_practice", "what_worked", "what_was_wrong", "what_is_missing", "verdict_reason")
               if getattr(report, name) is not None and getattr(report, name).source == "drafted"]
    if drafted:
        parts.append(f"{len(drafted)} section(s) not confirmed by you.")
    return " ".join(parts)


async def _require_open_invite(evaluation: CatalogEvaluation) -> None:
    invite = await CatalogEvaluationInvite.find_one({"uuid": evaluation.invite_uuid})
    if invite is None or _turned_off(invite):
        raise HTTPException(status_code=410, detail="This evaluation was turned off by the person who sent it, so feedback can't be saved.")


async def submit(evaluation: CatalogEvaluation) -> CatalogEvaluation:
    if evaluation.status == "submitted":
        return evaluation
    await _require_open_invite(evaluation)
    missing = missing_for_submit(evaluation.report)
    if missing:
        raise HTTPException(status_code=422, detail="Not ready to submit. Still needed: " + "; ".join(missing))
    evaluation.status = "submitted"
    evaluation.submitted_at = evaluation.updated_at = _now()
    evaluation.progress_note = ""
    await _save(evaluation)
    await _tell_inviter(evaluation)
    return evaluation


async def _tell_inviter(evaluation: CatalogEvaluation) -> None:
    """The person who sent the invite hears about the report: in the app, and by email when it's set up.

    Best effort: the report is filed whether or not either goes out.
    """
    from app.dependencies import get_settings
    from app.services import notification_service
    from app.services.email_service import catalog_evaluation_submitted_email, send_email

    try:
        invite = await CatalogEvaluationInvite.find_one({"uuid": evaluation.invite_uuid})
        if invite is not None and invite.audience == "debrief":
            await _tell_examiners(evaluation, invite)
            return
        inviter = await User.find_one({"user_id": invite.created_by_user_id}) if invite else None
        if invite is None or inviter is None:
            return
        who = evaluation.evaluator_name or evaluation.evaluator_email or "Someone"
        verdict = VERDICT_LABELS.get(evaluation.report.verdict or "", "no verdict")
        link = f"/verification?tab=evaluations&evaluation={evaluation.uuid}"
        await notification_service.create_notification(
            user_id=inviter.user_id,
            kind="catalog_evaluation_submitted",
            title=f"{who} evaluated {invite.item_name}",
            body=f"Verdict: {verdict}. Open the report to see what they'd change.",
            link=link,
            item_kind="catalog_evaluation",
            item_id=evaluation.uuid,
            item_name=invite.item_name,
        )
        if inviter.email:
            settings = get_settings()
            subject, html = catalog_evaluation_submitted_email(
                inviter_name=inviter.name or "", evaluator=who, item_name=invite.item_name, verdict_label=verdict,
                changes=len(evaluation.report.suggested_changes),
                report_url=f"{settings.frontend_url.rstrip('/')}{link}",
            )
            await send_email(inviter.email, subject, html, settings=settings, email_type="catalog_evaluation_submitted")
    except Exception:
        logger.exception("Could not tell the inviter about evaluation %s", evaluation.uuid)


async def _tell_examiners(evaluation: CatalogEvaluation, invite: CatalogEvaluationInvite) -> None:
    """Nobody invited a debrief, so the people who look after the sample
    library hear of it: examiners, or admins where there are none. In the
    app only: a debrief is one of many, not something to email about."""
    from app.services import notification_service

    examiners = await User.find({"is_examiner": True}).limit(50).to_list()
    if not examiners:
        examiners = await User.find({"is_admin": True}).limit(50).to_list()
    who = evaluation.evaluator_name or evaluation.evaluator_email or "Someone"
    verdict = VERDICT_LABELS.get(evaluation.report.verdict or "", "no verdict")
    for examiner in examiners:
        if examiner.user_id == evaluation.user_id:
            continue
        try:
            await notification_service.create_notification(
                user_id=examiner.user_id, kind="catalog_evaluation_submitted",
                title=f"{who} reported back on {invite.item_name}",
                body=f"Verdict: {verdict}. They used it in their own work and chose to say how it went.",
                link=f"/verification?tab=evaluations&evaluation={evaluation.uuid}",
                item_kind="catalog_evaluation", item_id=evaluation.uuid, item_name=invite.item_name,
            )
        except Exception:
            logger.warning("Could not tell %s about debrief %s", examiner.user_id, evaluation.uuid)


# ---------------------------------------------------------------------------
# Admin results
# ---------------------------------------------------------------------------

def _live_followups(evaluation: CatalogEvaluation) -> list[ChangeFollowup]:
    """Follow-ups that still match the change they were decided on."""
    changes = evaluation.report.suggested_changes
    live = [f for f in evaluation.followups if f.index < len(changes) and changes[f.index].text == f.change_text]
    return sorted(live, key=lambda f: f.index)


async def set_change_followup(
    evaluation_uuid: str, user: User, index: int, status: str, note: str = "",
) -> dict[str, Any]:
    """Record what the catalog team did about one change a filed report asked for.

    ``status`` is "done", "declined" or "open" (clears the follow-up).
    """
    require_manager(user)
    if status not in ("open", "done", "declined"):
        raise HTTPException(status_code=422, detail="status must be open, done or declined.")
    evaluation = await CatalogEvaluation.find_one({"uuid": evaluation_uuid})
    if evaluation is None or evaluation.status != "submitted":
        raise HTTPException(status_code=404, detail="Only a submitted evaluation's changes can be followed up.")
    changes = evaluation.report.suggested_changes
    if index < 0 or index >= len(changes):
        raise HTTPException(status_code=404, detail="That change is not in this report.")
    # One change's entry at a time, in the database: two people (or two rows
    # saved at once) following up different changes must both be kept.
    # Built first, so a bad value fails before anything is removed; then one
    # update replaces this change's entry, so two saves for the same change
    # leave one entry, not two.
    added = []
    if status != "open":
        added = [ChangeFollowup(
            index=index, change_text=changes[index].text, status="done" if status == "done" else "declined",
            note=(note or "").strip()[:500],
            by_user_id=user.user_id, by_name=(user.name or user.email or "The catalog team")[:200],
        ).model_dump()]
    others = {"$filter": {"input": {"$ifNull": ["$followups", []]}, "cond": {"$ne": ["$$this.index", index]}}}
    await CatalogEvaluation.get_motor_collection().update_one(
        {"uuid": evaluation.uuid}, [{"$set": {"followups": {"$concatArrays": [others, {"$literal": added}]}}}],
    )
    evaluation = await CatalogEvaluation.find_one({"uuid": evaluation_uuid}) or evaluation
    invite = await CatalogEvaluationInvite.find_one({"uuid": evaluation.invite_uuid})
    await audit_service.log_event(
        action="catalog_evaluation.change_followup", actor_user_id=user.user_id, resource_type="catalog_evaluation",
        resource_id=evaluation.uuid, resource_name=invite.item_name if invite else None,
        detail={"index": index, "status": status, "change": changes[index].text[:300], "note": (note or "").strip()[:500]},
    )
    return serialize_evaluation(evaluation)


TRANSCRIPT_MAX_MESSAGES = 400


def _transcript_entries(message: Any) -> list[dict[str, Any]]:
    """One saved message as transcript lines: what was said and the names of
    the steps run. Something the person typed while chat was working is
    saved inside chat's message (a ``queued_user`` segment); it is given as
    their own line, where it came."""
    at = getattr(message, "created_at", None)
    role = message.role.value

    def entry(who: str, text: str, steps: list[str]) -> list[dict[str, Any]]:
        text = (text or "").strip()
        steps = [s for s in steps if s]
        return [{"role": who, "text": text, "steps": steps, "at": at}] if text or steps else []

    segments = [s for s in (message.segments or []) if isinstance(s, dict)]
    if role != "assistant" or not any(s.get("kind") == "queued_user" for s in segments):
        steps = [str(call.get("tool_name") or "") for call in (message.tool_calls or []) if isinstance(call, dict)]
        return entry(role, message.message or "", steps)
    out: list[dict[str, Any]] = []
    texts: list[str] = []
    steps = []
    for segment in segments:
        kind = segment.get("kind")
        if kind == "queued_user":
            out += entry("assistant", "\n\n".join(texts), steps)
            texts, steps = [], []
            out += entry("user", str(segment.get("content") or ""), [])
        elif kind == "text":
            texts.append(str(segment.get("content") or ""))
        elif kind == "tool_call" and isinstance(segment.get("call"), dict):
            steps.append(str(segment["call"].get("tool_name") or ""))
    return out + entry("assistant", "\n\n".join(texts), steps)


async def transcript(evaluation_uuid: str, user: User) -> dict[str, Any]:
    """The evaluation's conversation, read-only, for the catalog team.

    Only a conversation whose owner was told beforehand that the catalog
    team can read it (``transcript_notice``): a debrief. What was said, and
    which steps chat ran, not what the steps returned: a tool result can
    carry the whole of a person's document. Every open is audit-logged.
    """
    from beanie.operators import In

    from app.models.chat import ChatMessage

    require_manager(user)
    evaluation = await CatalogEvaluation.find_one({"uuid": evaluation_uuid})
    if evaluation is None:
        raise HTTPException(status_code=404, detail="Evaluation not found.")
    if not evaluation.transcript_notice:
        raise HTTPException(
            status_code=403,
            detail="This conversation can't be opened: the person was not told beforehand that the catalog team could read it.",
        )
    conversation = await ChatConversation.find_one({"uuid": evaluation.conversation_uuid})
    if conversation is None or conversation.catalog_evaluation_uuid != evaluation.uuid:
        raise HTTPException(status_code=404, detail="The person deleted this conversation. Their report is still here.")
    invite = await CatalogEvaluationInvite.find_one({"uuid": evaluation.invite_uuid})
    ids = list(conversation.messages)[:TRANSCRIPT_MAX_MESSAGES]
    by_id = {m.id: m for m in await ChatMessage.find(In(ChatMessage.id, ids)).to_list()} if ids else {}
    messages: list[dict[str, Any]] = []
    for message_id in ids:
        message = by_id.get(message_id)
        if message is not None and message.role.value in ("user", "assistant"):
            messages.extend(_transcript_entries(message))
    # Recorded before anything is handed over: a conversation is never read
    # without a record of who read it.
    from app.models.audit_log import AuditLog

    try:
        await AuditLog(
            uuid=str(uuid_mod.uuid4()), timestamp=_now(), actor_user_id=user.user_id, actor_type="user",
            action="catalog_evaluation.transcript_opened", resource_type="catalog_evaluation",
            resource_id=evaluation.uuid, resource_name=invite.item_name if invite else None,
            detail={"conversation_uuid": evaluation.conversation_uuid, "evaluator_user_id": evaluation.user_id,
                    "messages": len(messages)},
        ).insert()
    except Exception:
        logger.exception("Could not record the opening of evaluation %s's conversation", evaluation.uuid)
        raise HTTPException(
            status_code=503,
            detail="The conversation wasn't opened, because opening it couldn't be recorded. Try again in a moment.",
        )
    return {
        "evaluation_uuid": evaluation.uuid,
        "item_name": invite.item_name if invite else "",
        "evaluator_name": evaluation.evaluator_name or evaluation.evaluator_email or "",
        "prior_run_note": evaluation.prior_run_note,
        "truncated": len(conversation.messages) > TRANSCRIPT_MAX_MESSAGES,
        "messages": messages,
    }


async def item_summaries(user: User) -> list[dict[str, Any]]:
    """One row per item people have reported on or kept a copy of: what came
    back, what was asked for and what was done about it, worst first."""
    from app.models.sample_outcome import SampleOutcome
    from app.models.team import Team

    require_manager(user)
    invites = await CatalogEvaluationInvite.find({}).sort("-created_at").limit(2000).to_list()
    evaluations = await CatalogEvaluation.find(
        {"invite_uuid": {"$in": [i.uuid for i in invites]}}
    ).to_list() if invites else []
    by_invite: dict[str, list[CatalogEvaluation]] = {}
    for evaluation in evaluations:
        by_invite.setdefault(evaluation.invite_uuid, []).append(evaluation)

    def blank(kind: str, ref: str, name: str) -> dict[str, Any]:
        return {
            "item_kind": kind, "item_ref": ref, "item_name": name,
            "in_progress": 0, "submitted": 0, "item_problems": 0,
            "verdicts": {"useful": 0, "needs_fixes": 0, "not_useful": 0},
            "changes": {"asked": 0, "done": 0, "declined": 0, "open": 0},
            "last_submitted_at": None, "copies_kept": 0, "copies_working": 0, "copies": [],
        }

    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for invite in invites:
        row = rows.setdefault((invite.item_kind, invite.item_ref), blank(invite.item_kind, invite.item_ref, invite.item_name))
        for evaluation in by_invite.get(invite.uuid, []):
            if evaluation.item_problem:
                row["item_problems"] += 1
            if evaluation.status != "submitted":
                row["in_progress"] += 1
                continue
            row["submitted"] += 1
            if evaluation.report.verdict:
                row["verdicts"][evaluation.report.verdict] += 1
            asked = len(evaluation.report.suggested_changes)
            followed = _live_followups(evaluation)
            done = sum(1 for f in followed if f.status == "done")
            row["changes"]["asked"] += asked
            row["changes"]["done"] += done
            row["changes"]["declined"] += len(followed) - done
            row["changes"]["open"] += asked - len(followed)
            if evaluation.submitted_at and (row["last_submitted_at"] is None or evaluation.submitted_at > row["last_submitted_at"]):
                row["last_submitted_at"] = evaluation.submitted_at

    # Copies people kept of a sample. Whose they are is theirs: the catalog
    # team sees the team, never the person.
    from app.services import sample_outcome_service

    # Only copies that still exist, and a mark only while it stands: the same
    # facts the pill shows.
    kept = await sample_outcome_service.kept_copies(
        await SampleOutcome.find({"sample_ref": {"$ne": None}}).sort("-created_at").limit(500).to_list()
    )
    outcomes = [row for row, _ in kept]
    standing = {row.uuid for row, works in kept if works}
    team_ids = {o.team_id for o in outcomes if o.team_id and PydanticObjectId.is_valid(o.team_id)}
    # A team of one is a person (every account gets "<name>'s Team"), and
    # this view never names a person: such a team is not named.
    from app.models.team import TeamMembership

    teams = {}
    for t in (await Team.find({"_id": {"$in": [PydanticObjectId(t) for t in team_ids]}}).to_list() if team_ids else []):
        shared = await TeamMembership.find({"team": t.id}).count() > 1
        teams[str(t.id)] = t.name if shared else ""
    for outcome in outcomes:
        key = (str(outcome.sample_kind), str(outcome.sample_ref))
        if key not in rows:
            rows[key] = blank(key[0], key[1], "")
        row = rows[key]
        if not row["item_name"] and outcome.source_ref == outcome.sample_ref:
            row["item_name"] = outcome.source_name  # a copy made straight from the sample knows its name
        works = outcome.uuid in standing
        row["copies_kept"] += 1
        row["copies_working"] += 1 if works else 0
        if len(row["copies"]) < 25:
            row["copies"].append({
                "name": outcome.item_name, "scope": outcome.scope,
                "team_name": teams.get(outcome.team_id or "", "") if outcome.scope == "team" else "",
                "works": works, "marked_at": outcome.marked_at if works else None, "created_at": outcome.created_at,
                "from_evaluation": bool(outcome.evaluation_uuid),
            })
    out = [row for row in rows.values() if row["submitted"] or row["in_progress"] or row["copies_kept"]]
    for row in out:
        if not row["item_name"]:
            # Only copies of copies were kept: ask the sample itself.
            sample = await sample_outcome_service._by_ref(row["item_kind"], row["item_ref"])
            meta = await VerifiedItemMetadata.find_one({
                "item_kind": "search_set" if row["item_kind"] == "skill" else row["item_kind"], "item_id": str(sample.id),
            }) if sample is not None else None
            row["item_name"] = (
                (meta.display_name if meta else None) or sample_outcome_service.name_of(sample)
                if sample is not None else "A sample that was removed"
            )
    # Where the work is: unanswered changes and poor verdicts first.
    out.sort(key=lambda r: (
        -r["changes"]["open"], -(r["verdicts"]["needs_fixes"] + r["verdicts"]["not_useful"]), -r["submitted"], r["item_name"],
    ))
    return out


REMIND_AFTER = datetime.timedelta(days=3)


REMIND_WITHIN = datetime.timedelta(days=14)
_REMIND_SCAN = 5000
_REMIND_SENDS = 200


def _as_utc(value: Optional[datetime.datetime]) -> Optional[datetime.datetime]:
    """A chat timestamp is saved without a zone, in the server's local time."""
    if value is None:
        return None
    return value.astimezone(datetime.timezone.utc)


async def remind_unfinished(settings: Settings, now: Optional[datetime.datetime] = None) -> int:
    """Email each person once whose evaluation or debrief has sat unfinished for three days. Returns how many.

    Only one left between three days and two weeks ago: nobody is written to
    about something they dropped months back. Not sent to someone who turned
    nudge emails off, or who has been in the conversation since.
    """
    from app.services.email_service import catalog_evaluation_reminder_email, send_email

    now = now or _now()
    stale = await CatalogEvaluation.find({
        "status": "in_progress", "reminded_at": None,
        "updated_at": {"$lte": now - REMIND_AFTER, "$gte": now - REMIND_WITHIN},
    # Oldest first: they age out of the window soonest. Rows that are skipped
    # stay unclaimed and come back every day, so the run looks past them (up
    # to a bound) and stops after enough emails for one morning.
    }).sort("updated_at").limit(_REMIND_SCAN).to_list()
    collection = CatalogEvaluation.get_motor_collection()
    sent = 0
    # A scheduled nudge like the others: off when promotional email is off,
    # one such email per person per day, and so one reminder per run.
    if not getattr(settings, "promotional_emails_enabled", True):
        return 0
    from app.services.engagement_service import _marketing_capped

    written_to: set[str] = set()
    for evaluation in stale:
        if sent >= _REMIND_SENDS:
            break
        if evaluation.user_id in written_to:
            continue  # their other unfinished ones wait for another day
        invite = await CatalogEvaluationInvite.find_one({"uuid": evaluation.invite_uuid})
        conversation = await ChatConversation.find_one({"uuid": evaluation.conversation_uuid})
        last_turn = _as_utc(conversation.updated_at) if conversation is not None else None
        if last_turn is not None and last_turn > now - REMIND_AFTER:
            continue  # they were here since; look again another day
        person = await User.find_one({"user_id": evaluation.user_id})
        wants = bool(person and (person.email_preferences or {}).get("nudges", True))
        # Their address now, not the one they had when they began.
        address = (person.email if person else "") or ""
        if person is not None and wants and _marketing_capped(person, now):
            continue  # already written to today; left unclaimed for a later run
        if invite is not None and not _turned_off(invite) and await item_problem(invite.item_kind, invite.item_ref):
            continue  # nothing to come back to yet; reminded once it works
        # Claimed before sending: one attempt, never two reminders, whatever
        # fails afterwards. This field alone: they may be mid-turn.
        claimed = await collection.update_one(
            # Still unfinished and still untouched: the list was read a while ago.
            {"uuid": evaluation.uuid, "reminded_at": None, "status": "in_progress",
             "updated_at": {"$lte": now - REMIND_AFTER}},
            {"$set": {"reminded_at": now}},
        )
        if not claimed.modified_count:
            continue
        # Nothing to resume, nobody to write to, or they asked not to be nudged.
        if (
            invite is None or _turned_off(invite) or not address or not wants
            or conversation is None or not conversation.messages
        ):
            continue
        base = settings.frontend_url.rstrip("/")
        subject, html = catalog_evaluation_reminder_email(
            evaluator_name=evaluation.evaluator_name, item_name=invite.item_name,
            next_step=evaluation.progress_note, resume_url=f"{base}/?mode=chat&conversation={evaluation.conversation_uuid}",
            frontend_url=base,
        )
        try:
            if await send_email(address, subject, html, settings=settings,
                                email_type="catalog_evaluation_reminder"):
                sent += 1
                written_to.add(evaluation.user_id)
                if person is not None:
                    await person.set({"last_marketing_email_at": now})
        except Exception:
            logger.exception("Reminder for evaluation %s failed", evaluation.uuid)
    return sent


def _invite_status(invite: CatalogEvaluationInvite, evaluations: list[CatalogEvaluation]) -> str:
    if invite.audience == "debrief":
        return "open"  # anyone who uses the item can debrief it
    if invite.audience == "everyone":
        # A request is "open" while it is on Home, whoever has tried it.
        return "revoked" if invite.revoked_at is not None else "open"
    if any(e.status == "submitted" for e in evaluations):
        return "submitted"
    if evaluations:
        return "in_progress"
    if invite.revoked_at is not None:
        return "revoked"
    if not invite.usable():
        return "expired"
    return "sent" if invite.email_sent_at else "created"


def serialize_evaluation(evaluation: CatalogEvaluation) -> dict[str, Any]:
    return {
        "uuid": evaluation.uuid,
        "evaluator_email": evaluation.evaluator_email,
        "evaluator_name": evaluation.evaluator_name,
        "status": evaluation.status,
        "started_at": _utc(evaluation.started_at),
        "updated_at": _utc(evaluation.updated_at),
        "submitted_at": _utc(evaluation.submitted_at),
        "progress_note": evaluation.progress_note,
        "conversation_uuid": evaluation.conversation_uuid,
        "used_own_documents": bool(evaluation.uploaded_document_uuids),
        "item_problem": evaluation.item_problem,
        "prior_run_note": evaluation.prior_run_note,
        "item_version": evaluation.item_version,
        "transcript_notice": evaluation.transcript_notice,
        "credit_opt_in": evaluation.credit_opt_in,
        "credit_label": evaluation.credit_label,
        "credit_removed": evaluation.credit_removed,
        "replies": [r.model_dump(mode="json", exclude={"by_user_id"}) for r in evaluation.replies],
        "followups": [f.model_dump(mode="json", exclude={"by_user_id"}) for f in _live_followups(evaluation)],
        "report": evaluation.report.model_dump(),
    }


def serialize_invite(invite: CatalogEvaluationInvite, evaluations: list[CatalogEvaluation], settings: Optional[Settings] = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "uuid": invite.uuid,
        "item_kind": invite.item_kind,
        "item_ref": invite.item_ref,
        "item_name": invite.item_name,
        "item_version": invite.item_version,
        "document_mode": invite.document_mode,
        "document_count": len(invite.document_uuids),
        "audience": invite.audience,
        "invitee_email": invite.invitee_email,
        "invitee_name": invite.invitee_name,
        "note": invite.note,
        "organization_limited": bool(invite.organization_ids),
        "created_at": _utc(invite.created_at),
        "expires_at": _utc(invite.expires_at),
        "revoked_at": _utc(invite.revoked_at),
        "email_sent_at": _utc(invite.email_sent_at),
        "email_error": invite.email_error,
        "status": _invite_status(invite, evaluations),
        "evaluations": [serialize_evaluation(e) for e in evaluations],
    }
    if settings is not None and invite.audience == "person" and invite.usable():
        out["url"] = invite_url(invite, settings)
    return out


REPLY_MAX = 2000


async def reply_to_evaluator(evaluation_uuid: str, user: User, text: str, settings: Settings) -> dict[str, Any]:
    """Send the evaluator a message about their report, in the app and by email."""
    from app.services import notification_service
    from app.services.email_service import catalog_evaluation_reply_email, send_email

    require_manager(user)
    text = (text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="Write a message first.")
    evaluation = await CatalogEvaluation.find_one({"uuid": evaluation_uuid})
    if evaluation is None or evaluation.status != "submitted":
        raise HTTPException(status_code=404, detail="Only a submitted evaluation can be replied to.")
    invite = await CatalogEvaluationInvite.find_one({"uuid": evaluation.invite_uuid})
    item_name = invite.item_name if invite else "the catalog item"
    sender = user.name or user.email or "The catalog team"
    reply = EvaluationReply(text=text[:REPLY_MAX], by_user_id=user.user_id, by_name=sender)
    link = f"/?mode=chat&conversation={evaluation.conversation_uuid}"
    try:
        await notification_service.create_notification(
            user_id=evaluation.user_id, kind="catalog_evaluation_reply",
            title=f"{sender} replied to your feedback on {item_name}", body=reply.text[:300], link=link,
            item_kind="catalog_evaluation", item_id=evaluation.uuid, item_name=item_name,
        )
    except Exception:
        logger.exception("Could not notify evaluator for %s", evaluation.uuid)
    if evaluation.evaluator_email:
        subject, html = catalog_evaluation_reply_email(
            sender=sender, item_name=item_name, text=reply.text,
            chat_url=f"{settings.frontend_url.rstrip('/')}{link}",
        )
        try:
            reply.emailed = await send_email(evaluation.evaluator_email, subject, html, settings=settings,
                                             email_type="catalog_evaluation_reply")
        except Exception:
            logger.exception("Could not email evaluator for %s", evaluation.uuid)
    # The replies alone: the evaluator may have changed their choice to be
    # named while the notification and email above were being sent.
    await evaluation.set({"replies": [*evaluation.replies, reply]})
    return serialize_evaluation(evaluation)


async def list_invites(user: User, settings: Settings, *, item_kind: Optional[str] = None, item_ref: Optional[str] = None) -> list[dict[str, Any]]:
    require_manager(user)
    query: dict[str, Any] = {}
    if item_kind:
        query["item_kind"] = item_kind
    if item_ref:
        query["item_ref"] = item_ref
    invites = await CatalogEvaluationInvite.find(query).sort("-created_at").limit(500).to_list()
    by_invite: dict[str, list[CatalogEvaluation]] = {}
    if invites:
        for evaluation in await CatalogEvaluation.find({"invite_uuid": {"$in": [i.uuid for i in invites]}}).sort("-started_at").to_list():
            by_invite.setdefault(evaluation.invite_uuid, []).append(evaluation)
    return [serialize_invite(i, by_invite.get(i.uuid, []), settings) for i in invites]


# ---------------------------------------------------------------------------
# Evaluation requests on Home
# ---------------------------------------------------------------------------

MAX_HOME_REQUESTS = 20


class _HomeEvaluationState(BaseModel):
    invite_uuid: str
    conversation_uuid: str
    status: str
    started_at: Optional[datetime.datetime] = None
    updated_at: Optional[datetime.datetime] = None


async def _home_catalog_details(invite: CatalogEvaluationInvite) -> Optional[tuple[list[str], str]]:
    """Current visibility and description, if the item is still in the catalog."""
    item_id = await _catalog_item_id(invite)
    if item_id is None or not await LibraryItem.find_one({
        "item_id": item_id, "kind": _catalog_kind(invite), "verified": True,
    }):
        return None
    meta = await _catalog_metadata(invite, item_id)
    if meta is None:
        return [], ""
    return list(meta.organization_ids or []), (meta.description or "").strip()[:400]


def _home_request_row(
    invite: CatalogEvaluationInvite, description: str, evaluation: Optional[_HomeEvaluationState] = None,
) -> dict[str, Any]:
    return {
        "uuid": invite.uuid,
        "item_name": invite.item_name,
        "item_kind": invite.item_kind,
        "item_kind_label": KIND_LABELS.get(invite.item_kind, "item"),
        "description": description,
        "note": invite.note,
        "document_mode": invite.document_mode,
        "created_at": _utc(invite.created_at),
        "updated_at": _utc(evaluation.updated_at) if evaluation else None,
        "status": evaluation.status if evaluation else "not_started",
        "conversation_uuid": evaluation.conversation_uuid if evaluation else None,
    }


async def requests_for_home(user: User) -> list[dict[str, Any]]:
    """Unfinished evaluations, followed by the newest requests this person can start.

    The limit applies to requests the person can still start. Started evaluations
    stay visible until submitted, even if the request is taken down, unless the
    person deleted that evaluation conversation (in which case the request returns
    to "not_started" so they can start fresh).
    """
    from app.services import organization_service

    raw_mine = await CatalogEvaluation.find({"user_id": user.user_id}).project(_HomeEvaluationState).to_list()
    mine_by_invite = {evaluation.invite_uuid: evaluation for evaluation in raw_mine}
    submitted_invites = {uuid for uuid, ev in mine_by_invite.items() if ev.status == "submitted"}
    in_progress_invites = [uuid for uuid, ev in mine_by_invite.items() if ev.status == "in_progress"]

    out: list[dict[str, Any]] = []
    active_invites = set(submitted_invites)
    if in_progress_invites:
        home_in_progress: list[CatalogEvaluationInvite] = []
        async for invite in CatalogEvaluationInvite.find({"uuid": {"$in": in_progress_invites}, "audience": "everyone"}).sort("-created_at"):
            home_in_progress.append(invite)
        # Single batched lookup for conversations past the setup grace window (avoids N+1).
        check_convs = [
            mine_by_invite[inv.uuid].conversation_uuid
            for inv in home_in_progress
            if not _in_setup_grace(mine_by_invite[inv.uuid])
        ]
        existing_convs: set[str] = set()
        if check_convs:
            docs = await ChatConversation.find({"uuid": {"$in": check_convs}}).to_list()
            existing_convs = {d.uuid for d in docs}
        for invite in home_in_progress:
            evaluation = mine_by_invite[invite.uuid]
            if not _in_setup_grace(evaluation) and evaluation.conversation_uuid not in existing_convs:
                continue
            active_invites.add(invite.uuid)
            catalog = await _home_catalog_details(invite)
            out.append(_home_request_row(invite, catalog[1] if catalog is not None else "", evaluation))

    ceiling = len(out) + MAX_HOME_REQUESTS
    ancestry = await organization_service.get_user_org_ancestry(user)
    async for invite in CatalogEvaluationInvite.find({
        "audience": "everyone", "revoked_at": None, "uuid": {"$nin": list(active_invites)},
    }).sort("-created_at"):
        catalog = await _home_catalog_details(invite)
        if catalog is None:
            continue
        organization_ids, description = catalog
        if not access_control._org_scope_allows(organization_ids, ancestry):
            continue
        if await item_problem(invite.item_kind, invite.item_ref):
            continue
        out.append(_home_request_row(invite, description))
        if len(out) >= ceiling:
            break
    return out
