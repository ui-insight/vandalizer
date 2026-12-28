"""Catalog evaluations: invite someone to try a catalog item and collect their report."""

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.config import Settings
from app.dependencies import get_current_user, get_settings
from app.models.catalog_evaluation import CatalogEvaluationInvite
from app.models.user import User
from app.rate_limit import limiter
from app.services import catalog_evaluation_service as svc

router = APIRouter()


class CreateInviteRequest(BaseModel):
    item_kind: Literal["workflow", "search_set", "knowledge_base"]
    item_id: str = Field(min_length=1, max_length=64)
    # One address: no whitespace (incl. CR/LF) and no list separators, so the
    # value can't name a second recipient or break into a mail header.
    invitee_email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")
    invitee_name: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=2000)
    document_mode: Literal["provided", "synthetic", "upload", "none"] = "provided"
    document_uuids: list[str] = Field(default_factory=list, max_length=svc.MAX_DOCUMENTS)
    expires_in_days: Optional[int] = Field(default=svc.DEFAULT_EXPIRY_DAYS, ge=1, le=svc.MAX_EXPIRY_DAYS)
    send_email: bool = True


class DataStatementRequest(BaseModel):
    data_statement: str = Field(default="", max_length=svc.DATA_STATEMENT_MAX)


@router.get("/settings", response_model=None)
async def get_evaluation_settings(user: User = Depends(get_current_user)) -> dict:
    svc.require_manager(user)
    return {"data_statement": await svc.get_data_statement(), "can_edit": bool(user.is_admin)}


@router.put("/settings", response_model=None)
async def put_evaluation_settings(body: DataStatementRequest, user: User = Depends(get_current_user)) -> dict:
    return {"data_statement": await svc.set_data_statement(user, body.data_statement), "can_edit": True}


@router.get("/invite/{token}", response_model=None)
@limiter.limit("30/minute")
async def invite_info(request: Request, token: str) -> dict:
    """Public: what the evaluation link page shows before sign-in."""
    return await svc.public_invite_info(token)


@router.post("/open/{token}", response_model=None)
@limiter.limit("10/minute")
async def open_evaluation(
    request: Request,
    token: str,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Start or resume the signed-in person's evaluation from an invite link."""
    from app.services.file_service import DuplicateNotQueuedError

    try:
        return await svc.open_evaluation(token, user, settings)
    except (ValueError, DuplicateNotQueuedError) as exc:  # a packaged document couldn't be copied
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/invites", response_model=None)
async def list_invites(
    item_kind: Optional[str] = Query(None),
    item_ref: Optional[str] = Query(None),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> list[dict]:
    return await svc.list_invites(user, settings, item_kind=item_kind, item_ref=item_ref)


@router.post("/invites", response_model=None)
async def create_invite(
    body: CreateInviteRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    invite = await svc.create_invite(
        user=user, settings=settings, item_kind=body.item_kind, item_id=body.item_id,
        invitee_email=body.invitee_email, invitee_name=body.invitee_name, note=body.note,
        document_mode=body.document_mode, document_uuids=body.document_uuids,
        expires_in_days=body.expires_in_days, send_email=body.send_email,
    )
    return svc.serialize_invite(invite, [], settings)


async def _managed_invite(invite_uuid: str, user: User) -> CatalogEvaluationInvite:
    svc.require_manager(user)
    invite = await CatalogEvaluationInvite.find_one({"uuid": invite_uuid})
    if invite is None:
        raise HTTPException(status_code=404, detail="Invite not found.")
    return invite


@router.post("/invites/{invite_uuid}/resend", response_model=None)
async def resend_invite(
    invite_uuid: str,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    invite = await _managed_invite(invite_uuid, user)
    if invite.audience == "everyone":
        raise HTTPException(status_code=422, detail="An evaluation request is shown on Home; there is no email to resend.")
    if not invite.usable():
        raise HTTPException(status_code=410, detail="This invite has expired or was turned off.")
    sent = await svc.send_invite_email(invite, user, settings)
    return {"sent": sent, "email_error": invite.email_error}


class CreateRequestRequest(BaseModel):
    item_kind: Literal["workflow", "search_set", "knowledge_base"]
    item_id: str = Field(min_length=1, max_length=64)
    note: str = Field(default="", max_length=2000)
    document_mode: Literal["provided", "synthetic", "upload", "none"] = "upload"
    document_uuids: list[str] = Field(default_factory=list, max_length=svc.MAX_DOCUMENTS)


@router.post("/requests", response_model=None)
async def create_request(
    body: CreateRequestRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Add a catalog item to the evaluation requests everyone sees on Home."""
    invite = await svc.create_invite(
        user=user, settings=settings, item_kind=body.item_kind, item_id=body.item_id,
        invitee_email="", note=body.note, document_mode=body.document_mode,
        document_uuids=body.document_uuids, audience="everyone",
    )
    return svc.serialize_invite(invite, [], settings)


@router.get("/requests/home", response_model=None)
async def home_requests(user: User = Depends(get_current_user)) -> list[dict]:
    """The evaluation requests the signed-in person can try, for Home."""
    return await svc.requests_for_home(user)


@router.post("/requests/{request_uuid}/open", response_model=None)
@limiter.limit("10/minute")
async def open_request(
    request: Request,
    request_uuid: str,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Start or resume the signed-in person's evaluation from a Home request."""
    from app.services.file_service import DuplicateNotQueuedError

    try:
        return await svc.open_request(request_uuid, user, settings)
    except (ValueError, DuplicateNotQueuedError) as exc:  # a packaged document couldn't be copied
        raise HTTPException(status_code=409, detail=str(exc))


class DebriefRequest(BaseModel):
    item_kind: Literal["workflow", "search_set", "skill", "knowledge_base"]
    item_ref: str = Field(min_length=1, max_length=64)
    document_uuids: list[str] = Field(default_factory=list, max_length=svc.MAX_DOCUMENTS)
    what_it_produced: str = Field(default="", max_length=6000)


@router.post("/debrief", response_model=None)
@limiter.limit("10/minute")
async def open_debrief(
    request: Request,
    body: DebriefRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Start or resume the signed-in person's debrief of a sample they used in their own chat."""
    return await svc.open_debrief(
        user, settings, item_kind=body.item_kind, item_ref=body.item_ref,
        document_uuids=body.document_uuids, prior_run_note=body.what_it_produced,
    )


class CreditRequest(BaseModel):
    show_name: bool


@router.get("/mine/{evaluation_uuid}/credit", response_model=None)
async def get_credit(evaluation_uuid: str, user: User = Depends(get_current_user)) -> dict:
    """The evaluator's choice to be named, as it stands now."""
    return await svc.get_credit(evaluation_uuid, user)


@router.delete("/evaluations/{evaluation_uuid}/credit", response_model=None)
async def remove_credit(evaluation_uuid: str, user: User = Depends(get_current_user)) -> dict:
    """An admin or examiner takes an evaluator's name off the item."""
    return await svc.remove_credit(evaluation_uuid, user)


@router.put("/mine/{evaluation_uuid}/credit", response_model=None)
async def set_credit(evaluation_uuid: str, body: CreditRequest, user: User = Depends(get_current_user)) -> dict:
    """The evaluator's own choice to be named on the item they reported on."""
    return await svc.set_credit(evaluation_uuid, user, body.show_name)


@router.get("/summary", response_model=None)
async def item_summaries(user: User = Depends(get_current_user)) -> list[dict]:
    """Per item: reports, verdicts, changes asked for and followed up, copies kept."""
    return await svc.item_summaries(user)


@router.get("/evaluations/{evaluation_uuid}/transcript", response_model=None)
@limiter.limit("30/minute")
async def evaluation_transcript(request: Request, evaluation_uuid: str, user: User = Depends(get_current_user)) -> dict:
    """A debrief's conversation, read-only. Each open is recorded in the audit log."""
    return await svc.transcript(evaluation_uuid, user)


class ChangeFollowupRequest(BaseModel):
    status: Literal["open", "done", "declined"]
    note: str = Field(default="", max_length=500)


@router.put("/evaluations/{evaluation_uuid}/changes/{index}", response_model=None)
async def set_change_followup(
    evaluation_uuid: str, index: int, body: ChangeFollowupRequest, user: User = Depends(get_current_user),
) -> dict:
    """What the catalog team did about one change a report asked for."""
    return await svc.set_change_followup(evaluation_uuid, user, index, body.status, body.note)


class ReplyRequest(BaseModel):
    text: str = Field(min_length=1, max_length=svc.REPLY_MAX)


@router.post("/evaluations/{evaluation_uuid}/reply", response_model=None)
@limiter.limit("20/minute")
async def reply_to_evaluator(
    request: Request,
    evaluation_uuid: str,
    body: ReplyRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    return await svc.reply_to_evaluator(evaluation_uuid, user, body.text, settings)


@router.post("/invites/{invite_uuid}/revoke", response_model=None)
async def revoke_invite(
    invite_uuid: str,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    invite = await svc.revoke_invite(invite_uuid, user)
    return svc.serialize_invite(invite, [], settings)
