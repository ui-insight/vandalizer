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
    invitee_email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    invitee_name: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=2000)
    document_mode: Literal["provided", "synthetic", "upload"] = "provided"
    document_uuids: list[str] = Field(default_factory=list, max_length=svc.MAX_DOCUMENTS)
    expires_in_days: Optional[int] = Field(default=svc.DEFAULT_EXPIRY_DAYS, ge=1, le=svc.MAX_EXPIRY_DAYS)
    send_email: bool = True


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
    if not invite.usable():
        raise HTTPException(status_code=410, detail="This invite has expired or was turned off.")
    sent = await svc.send_invite_email(invite, user, settings)
    return {"sent": sent, "email_error": invite.email_error}


@router.post("/invites/{invite_uuid}/revoke", response_model=None)
async def revoke_invite(
    invite_uuid: str,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    invite = await svc.revoke_invite(invite_uuid, user)
    return svc.serialize_invite(invite, [], settings)
