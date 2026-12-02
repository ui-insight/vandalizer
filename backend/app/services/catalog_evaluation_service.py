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
from pymongo.errors import DuplicateKeyError

from app.config import Settings
from app.models.activity import ActivityStatus, ActivityType
from app.models.catalog_evaluation import (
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
from app.services import access_control, activity_service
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
    send_email: bool = True,
) -> CatalogEvaluationInvite:
    require_manager(user)
    item = await resolve_catalog_item(item_kind, item_id, user)
    problem = await item_problem(item["item_kind"], item["item_ref"])
    if problem:
        raise HTTPException(status_code=409, detail=f"This item can't be evaluated right now. {problem}")

    doc_uuids = list(dict.fromkeys(document_uuids or []))
    if document_mode == "upload":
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
        **item,
    )
    await invite.insert()
    await _remember_documents(item_kind, item_id, document_mode, doc_uuids)
    if send_email:
        await send_invite_email(invite, user, settings)
    return invite


async def _remember_documents(item_kind: str, item_id: str, mode: str, doc_uuids: list[str]) -> None:
    """The next invite for this item starts from this one's documents."""
    meta = await VerifiedItemMetadata.find_one({"item_kind": item_kind, "item_id": item_id})
    if meta is None:
        return
    meta.evaluation_document_mode = mode
    meta.evaluation_document_uuids = list(doc_uuids)
    await meta.save()


async def invite_defaults(user: User, item_kind: str, item_id: str) -> dict[str, Any]:
    """How the invite form starts for this item: the last invite's documents, if this person can still use them."""
    require_manager(user)
    meta = await VerifiedItemMetadata.find_one({"item_kind": item_kind, "item_id": item_id})
    if meta is None or not meta.evaluation_document_mode:
        return {"document_mode": None, "documents": []}
    documents = []
    for doc_uuid in meta.evaluation_document_uuids:
        doc = await access_control.get_authorized_document(doc_uuid, user)
        if doc is not None and not doc.soft_deleted:
            documents.append({"uuid": doc.uuid, "title": doc.title})
    if meta.evaluation_document_mode != "upload" and not documents:
        return {"document_mode": None, "documents": []}
    return {"document_mode": meta.evaluation_document_mode, "documents": documents}


async def start_own_evaluation(user: User, settings: Settings, item_kind: str, item_id: str) -> dict[str, Any]:
    """Anyone can try a catalog item they can see and give feedback, without an invite.

    The item's remembered documents are reused only when an admin marked them
    synthetic; otherwise they're asked for their own. A second start resumes
    the first while it's unfinished.
    """
    from app.services import organization_service

    item = await resolve_catalog_item(item_kind, item_id, user)
    if not access_control._org_scope_allows(item["organization_ids"], await organization_service.get_user_org_ancestry(user)):
        raise HTTPException(status_code=404, detail="Only items in the shared catalog can be evaluated.")
    problem = await item_problem(item["item_kind"], item["item_ref"])
    if problem:
        raise HTTPException(status_code=409, detail=f"This item isn't working right now, so it can't be evaluated. {problem}")

    for earlier in await CatalogEvaluationInvite.find({
        "created_by_user_id": user.user_id, "self_started": True, "item_ref": item["item_ref"], "revoked_at": None,
    }).sort("-created_at").to_list():
        evaluation = await CatalogEvaluation.find_one({"invite_uuid": earlier.uuid, "user_id": user.user_id})
        if evaluation is None or evaluation.status != "submitted":
            return await open_evaluation(earlier.token, user, settings)

    mode, doc_uuids = "upload", []
    meta = await VerifiedItemMetadata.find_one({"item_kind": item_kind, "item_id": item_id})
    if meta is not None and meta.evaluation_document_mode == "synthetic":
        live = await SmartDocument.find({"uuid": {"$in": meta.evaluation_document_uuids}}).to_list()
        doc_uuids = [d.uuid for d in live if not d.soft_deleted and not extraction_in_flight(d)]
        if doc_uuids:
            mode = "synthetic"
    invite = CatalogEvaluationInvite(
        token=secrets.token_urlsafe(32),
        document_mode=mode,
        document_uuids=doc_uuids,
        invitee_email=user.email or "",
        invitee_name=user.name or "",
        created_by_user_id=user.user_id,
        self_started=True,
        **item,
    )
    await invite.insert()
    return await open_evaluation(invite.token, user, settings)


def invite_url(invite: CatalogEvaluationInvite, settings: Settings) -> str:
    return f"{settings.frontend_url}/evaluate?token={invite.token}"


async def send_invite_email(invite: CatalogEvaluationInvite, inviter: User, settings: Settings) -> bool:
    from app.services.email_service import catalog_evaluation_invite_email, send_email

    subject, html = catalog_evaluation_invite_email(
        inviter_name=inviter.name or inviter.email or "A colleague",
        invitee_name=invite.invitee_name,
        item_name=invite.item_name,
        item_kind_label=KIND_LABELS.get(invite.item_kind, "item"),
        note=invite.note,
        upload_own=invite.document_mode == "upload",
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
    invite = await CatalogEvaluationInvite.find_one({"token": token}) if token else None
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
    invite = await CatalogEvaluationInvite.find_one({"token": token}) if token else None
    if invite is None:
        raise HTTPException(status_code=404, detail="This evaluation link isn't valid.")
    existing = await CatalogEvaluation.find_one({"invite_uuid": invite.uuid, "user_id": user.user_id})
    # An evaluation already under way can be resumed after the link expires,
    # as the email promises; a link that was turned off opens nothing.
    if invite.revoked_at is not None or (existing is None and not invite.usable()):
        raise HTTPException(status_code=410, detail="This evaluation link has expired or was turned off.")
    if existing is not None:
        return await _resumed(existing, invite)

    from app.services import organization_service

    organization_ids = await _current_organization_ids(invite)
    if not access_control._org_scope_allows(organization_ids, await organization_service.get_user_org_ancestry(user)):
        raise HTTPException(
            status_code=403,
            detail=f'"{invite.item_name}" is only available to certain organizations, and your account isn\'t in one. '
                   "Ask the person who invited you.",
        )
    problem = await item_problem(invite.item_kind, invite.item_ref)
    if problem:
        raise HTTPException(
            status_code=409,
            detail=f'"{invite.item_name}" isn\'t working right now, so there\'s nothing to evaluate yet. '
                   "Let the person who invited you know; this link will work once it's fixed.",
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
    evaluation = CatalogEvaluation(
        invite_uuid=invite.uuid,
        user_id=user.user_id,
        evaluator_email=user.email or "",
        evaluator_name=user.name or "",
        conversation_uuid=str(uuid_mod.uuid4()),
    )
    try:
        await evaluation.insert()
    except DuplicateKeyError:
        existing = await CatalogEvaluation.find_one({"invite_uuid": invite.uuid, "user_id": user.user_id})
        if existing is None:
            raise
        return await _resumed(existing, invite)

    copies: list[str] = []
    try:
        from app.services.file_service import copy_document_into

        for source in sources:
            copy = await copy_document_into(source, settings, user=user, team_id=None, folder="0", title=source.title)
            copies.append(copy["uuid"])

        conversation = ChatConversation(
            uuid=evaluation.conversation_uuid,
            title=f"Evaluation: {invite.item_name}"[:200],
            user_id=user.user_id,
            team_id=team_id,
            catalog_evaluation_uuid=evaluation.uuid,
            scope_document_uuids=copies or None,
        )
        if invite.item_kind == "skill":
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
        # Leave nothing half-made: the next click starts again cleanly.
        await _undo_open(evaluation, copies, settings)
        raise

    evaluation.provided_document_uuids = copies
    evaluation.updated_at = _now()
    await evaluation.save()
    return await _opened(evaluation, invite, created=True, copies=copies)


async def _current_organization_ids(invite: CatalogEvaluationInvite) -> list[str]:
    """The item's organization limits now, not as they were when invited.

    An admin can limit an item after the invite went out; the run tools
    enforce the current limits, so checking the invite's copy would let an
    outside evaluator in only to fail mid-chat. Falls back to the invite's
    copy when the item can't be found (``item_problem`` then refuses it).
    """
    item_id: Optional[str] = None
    kind = "search_set" if invite.item_kind == "skill" else invite.item_kind
    if invite.item_kind == "workflow":
        item_id = invite.item_ref
    elif invite.item_kind in ("search_set", "skill"):
        ss = await SearchSet.find_one({"uuid": invite.item_ref})
        item_id = str(ss.id) if ss is not None else None
    else:
        kb = await KnowledgeBase.find_one({"uuid": invite.item_ref})
        item_id = str(kb.id) if kb is not None else None
    if item_id is None:
        return list(invite.organization_ids)
    meta = await VerifiedItemMetadata.find_one({"item_kind": kind, "item_id": item_id})
    return list((meta.organization_ids if meta else None) or [])


async def _undo_open(evaluation: CatalogEvaluation, copies: list[str], settings: Settings) -> None:
    import asyncio

    from app.services.document_manager import get_document_manager
    from app.services.storage import get_storage

    storage = get_storage(settings)
    for doc_uuid in copies:
        try:
            doc = await SmartDocument.find_one({"uuid": doc_uuid})
            if doc is not None:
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
            await evaluation.save()
    doc_uuids = provided + evaluation.uploaded_document_uuids
    found = {d.uuid: d for d in await SmartDocument.find({"uuid": {"$in": doc_uuids}, "user_id": evaluation.user_id}).to_list()} if doc_uuids else {}
    synthetic = bool(invite and invite.document_mode == "synthetic")
    inviter = await User.find_one({"user_id": invite.created_by_user_id}) if invite else None
    problem = None
    if invite and evaluation.status != "submitted":
        problem = await item_problem(invite.item_kind, invite.item_ref)
        if problem and problem != evaluation.item_problem:
            evaluation.item_problem = problem[:500]
            await evaluation.save()
    return {
        "item_kind": invite.item_kind if invite else None,
        "item_name": invite.item_name if invite else "",
        "item_ref": invite.item_ref if invite else "",
        "item_ref_label": "workflow_id" if invite and invite.item_kind == "workflow" else "uuid",
        "document_mode": invite.document_mode if invite else None,
        "note": invite.note if invite else "",
        "inviter_name": ((inviter.name or "").strip() if inviter else ""),
        "data_statement": await get_data_statement(),
        "documents": [
            {"uuid": u, "title": found[u].title, "synthetic": synthetic and u in provided}
            for u in doc_uuids if u in found and not found[u].soft_deleted
        ],
        "revoked": bool(invite and invite.revoked_at is not None),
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
    await evaluation.save()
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
    if invite is None or invite.revoked_at is not None:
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
    await evaluation.save()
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
        inviter = await User.find_one({"user_id": invite.created_by_user_id}) if invite else None
        if invite is None or inviter is None or inviter.user_id == evaluation.user_id:
            return  # nobody to tell for one they started themselves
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


# ---------------------------------------------------------------------------
# Admin results
# ---------------------------------------------------------------------------

def _invite_status(invite: CatalogEvaluationInvite, evaluations: list[CatalogEvaluation]) -> str:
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
        "started_at": evaluation.started_at,
        "updated_at": evaluation.updated_at,
        "submitted_at": evaluation.submitted_at,
        "progress_note": evaluation.progress_note,
        "conversation_uuid": evaluation.conversation_uuid,
        "used_own_documents": bool(evaluation.uploaded_document_uuids),
        "item_problem": evaluation.item_problem,
        "replies": [r.model_dump(mode="json", exclude={"by_user_id"}) for r in evaluation.replies],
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
        "invitee_email": invite.invitee_email,
        "invitee_name": invite.invitee_name,
        "note": invite.note,
        "self_started": invite.self_started,
        "organization_limited": bool(invite.organization_ids),
        "created_at": invite.created_at,
        "expires_at": invite.expires_at,
        "revoked_at": invite.revoked_at,
        "email_sent_at": invite.email_sent_at,
        "email_error": invite.email_error,
        "status": _invite_status(invite, evaluations),
        "evaluations": [serialize_evaluation(e) for e in evaluations],
    }
    if settings is not None and invite.usable():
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
    evaluation.replies = [*evaluation.replies, reply]
    await evaluation.save()
    return serialize_evaluation(evaluation)


REMIND_AFTER = datetime.timedelta(days=3)


async def remind_unfinished(settings: Settings, now: Optional[datetime.datetime] = None) -> int:
    """Email each evaluator once whose evaluation has sat unfinished for a few days. Returns how many."""
    from app.services.email_service import catalog_evaluation_reminder_email, send_email

    now = now or _now()
    stale = await CatalogEvaluation.find({
        "status": "in_progress", "reminded_at": None, "updated_at": {"$lte": now - REMIND_AFTER},
    }).limit(200).to_list()
    sent = 0
    for evaluation in stale:
        invite = await CatalogEvaluationInvite.find_one({"uuid": evaluation.invite_uuid})
        if invite is None or invite.revoked_at is not None or not evaluation.evaluator_email:
            continue
        conversation = await ChatConversation.find_one({"uuid": evaluation.conversation_uuid})
        if conversation is None or not conversation.messages:
            continue  # opened the link but never started: the invite email already asked once
        link = f"{settings.frontend_url.rstrip('/')}/?mode=chat&conversation={evaluation.conversation_uuid}"
        subject, html = catalog_evaluation_reminder_email(
            evaluator_name=evaluation.evaluator_name, item_name=invite.item_name,
            next_step=evaluation.progress_note, resume_url=link,
        )
        try:
            if await send_email(evaluation.evaluator_email, subject, html, settings=settings,
                                email_type="catalog_evaluation_reminder"):
                sent += 1
        except Exception:
            logger.exception("Reminder for evaluation %s failed", evaluation.uuid)
        # Marked either way: one attempt, never a stream of retries to someone's inbox.
        evaluation.reminded_at = now
        await evaluation.save()
    return sent


async def item_summaries(user: User) -> list[dict[str, Any]]:
    """One row per catalog item that has been sent for evaluation: what came back, at a glance."""
    import statistics

    require_manager(user)
    invites = await CatalogEvaluationInvite.find({}).sort("-created_at").limit(2000).to_list()
    if not invites:
        return []
    evaluations = await CatalogEvaluation.find({"invite_uuid": {"$in": [i.uuid for i in invites]}}).to_list()
    by_invite: dict[str, list[CatalogEvaluation]] = {}
    for evaluation in evaluations:
        by_invite.setdefault(evaluation.invite_uuid, []).append(evaluation)
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for invite in invites:
        key = (invite.item_kind, invite.item_ref)
        row = rows.setdefault(key, {
            "item_kind": invite.item_kind, "item_ref": invite.item_ref, "item_name": invite.item_name,
            "invited": 0, "in_progress": 0, "submitted": 0, "item_problems": 0,
            "verdicts": {"useful": 0, "needs_fixes": 0, "not_useful": 0}, "minutes": [],
            "suggested_changes": 0, "last_submitted_at": None,
        })
        row["invited"] += 1
        for evaluation in by_invite.get(invite.uuid, []):
            if evaluation.item_problem:
                row["item_problems"] += 1
            if evaluation.status != "submitted":
                row["in_progress"] += 1
                continue
            row["submitted"] += 1
            if evaluation.report.verdict:
                row["verdicts"][evaluation.report.verdict] += 1
            if evaluation.report.minutes_per_task is not None:
                row["minutes"].append(evaluation.report.minutes_per_task)
            row["suggested_changes"] += len(evaluation.report.suggested_changes)
            if evaluation.submitted_at and (row["last_submitted_at"] is None or evaluation.submitted_at > row["last_submitted_at"]):
                row["last_submitted_at"] = evaluation.submitted_at
    out = []
    for row in rows.values():
        minutes = row.pop("minutes")
        row["median_minutes"] = statistics.median(minutes) if minutes else None
        row["minutes_count"] = len(minutes)
        out.append(row)
    # Items with the most "needs fixes" and "not useful" first: that's where the work is.
    out.sort(key=lambda r: (-(r["verdicts"]["needs_fixes"] + r["verdicts"]["not_useful"]), -r["submitted"], r["item_name"]))
    return out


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
