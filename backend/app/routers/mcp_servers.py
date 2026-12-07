"""Admin: the deployment's MCP servers (Admin > System Config > MCP servers)."""

import datetime
from typing import Annotated, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from app.dependencies import get_current_user
from app.models.audit_log import AdminAuditLog
from app.models.system_config import SystemConfig
from app.models.user import User
from app.services import mcp_registry
from app.utils.url_validation import allowed_private_hosts, validate_outbound_url

router = APIRouter()


class McpSettings(BaseModel):
    # The address of an MCP index; empty disconnects.
    base_url: Optional[str] = Field(default=None, max_length=500)
    # Names of the servers chat may use.
    enabled: Optional[list[Annotated[str, StringConstraints(pattern=mcp_registry.SERVER_NAME_PATTERN)]]] = Field(
        default=None, max_length=200,
    )


def _admin(user: User) -> None:
    if not (user.is_admin or user.is_staff):
        raise HTTPException(status_code=403, detail="Admin access required")


def _superadmin(user: User) -> None:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")


async def _page(config: SystemConfig, refreshed: dict | None = None) -> dict:
    page = await mcp_registry.describe(config.model_dump())
    if refreshed is not None:
        page["refresh"] = refreshed
    return page


@router.get("", response_model=None)
async def get_mcp_servers(user: User = Depends(get_current_user)) -> dict:
    """The MCP address and every server last read from its index."""
    _admin(user)
    return await _page(await SystemConfig.get_config())


def _address(value: str, config: SystemConfig) -> str:
    """The address as it will be stored, or a 400 saying what is wrong with it."""
    url = value.strip()
    if not url:
        return ""
    parts = urlsplit(url)
    # The address is shown to staff and written to the audit log, and paths
    # are appended to it: no credentials, query or fragment.
    if parts.username or parts.password or parts.query or parts.fragment:
        raise HTTPException(
            status_code=400, detail="MCP address: give the address alone, without a username, query or fragment.",
        )
    try:
        validate_outbound_url(url, allowed_hosts=allowed_private_hosts(config))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"MCP address: {e}")
    return url


async def _refresh(config: SystemConfig) -> dict:
    """Re-read the address, then forget switched-on names its index no longer lists,
    so a server that left the index does not come back on by itself."""
    result = await mcp_registry.refresh(config.model_dump())
    if result.get("ok"):
        current = dict(config.mcp_config or {})
        listed = await mcp_registry.listed_names(config.model_dump())
        kept = [name for name in current.get("enabled") or [] if name in listed]
        if kept != (current.get("enabled") or []):
            config.mcp_config = {**current, "enabled": kept}
            await config.save()
    return result


@router.put("", response_model=None)
async def update_mcp_servers(body: McpSettings, user: User = Depends(get_current_user)) -> dict:
    """Set the MCP address and which servers chat may use, then re-read them.

    A new address starts with every server off, whatever ``enabled`` says:
    the names were chosen from another address's list. An empty address
    disconnects. The answer always carries the page; ``refresh.ok`` false
    with an ``error`` means the settings were saved but the address could
    not be read.
    """
    _superadmin(user)
    config = await SystemConfig.get_config()
    before = dict(config.mcp_config or {})
    after = dict(before)
    if body.enabled is not None:
        after["enabled"] = sorted(set(body.enabled))
    if body.base_url is not None:
        after["base_url"] = _address(body.base_url, config)
        if after["base_url"] != (before.get("base_url") or ""):
            after["enabled"] = []
            await mcp_registry.forget()
    config.mcp_config = after
    config.updated_at = datetime.datetime.now(datetime.timezone.utc)
    config.updated_by = user.user_id
    await config.save()
    if after != before:
        # Its own entry: this decides which outside services chat sends
        # people's questions to.
        await AdminAuditLog(
            user_id=user.user_id, action="update_mcp_servers",
            detail="Changed the MCP servers chat may use: "
            f"{', '.join(after.get('enabled') or []) or '(none)'} at {after.get('base_url') or '(no address)'}",
            payload={"before": before, "after": after},
        ).insert()
    if not after.get("base_url"):
        return await _page(config, {"ok": True, "servers": 0})
    return await _page(config, await _refresh(config))


@router.post("/refresh", response_model=None)
async def refresh_mcp_servers(user: User = Depends(get_current_user)) -> dict:
    """Re-read the index and the enabled servers' tools now."""
    _admin(user)
    config = await SystemConfig.get_config()
    return await _page(config, await _refresh(config))
