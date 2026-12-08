"""Admin: the deployment's MCP servers (Admin > System Config > MCP servers)."""

import asyncio
import re
from typing import Annotated, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from app.dependencies import get_current_user
from app.models.audit_log import AdminAuditLog
from app.models.system_config import SystemConfig
from app.models.user import User
from app.services import mcp_health, mcp_registry
from app.utils.url_validation import allowed_private_hosts, validate_outbound_url

router = APIRouter()


class McpSettings(BaseModel):
    # The address of an MCP index; empty disconnects.
    base_url: Optional[str] = Field(default=None, max_length=500)
    # Names of the servers chat may use.
    enabled: Optional[list[Annotated[str, StringConstraints(pattern=mcp_registry.SERVER_NAME_PATTERN)]]] = Field(
        default=None, max_length=200,
    )
    # Email administrators when a source breaks or recovers (on unless set false).
    alert_email: Optional[bool] = None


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
        if refreshed.get("ok"):
            # It answered just now; the scheduled checks will say so in their turn.
            page["index_problem"] = None
    return page


@router.get("", response_model=None)
async def get_mcp_servers(user: User = Depends(get_current_user)) -> dict:
    """The MCP address and every server last read from its index."""
    _admin(user)
    return await _page(await SystemConfig.get_config())


_ADDRESS_PATH = re.compile(r"^[A-Za-z0-9._~/-]*$")


async def _address(value: str, config: SystemConfig) -> str:
    """The address as it will be stored, or a 400 saying what is wrong with it."""
    url = mcp_registry.normalize_base_url(value)
    if not url:
        return ""
    parts = urlsplit(url)
    # The address is shown to staff and written to the audit log, and paths
    # are appended to it: no credentials, query or fragment (an empty "?" or
    # "#" included), and a plain path.
    if (
        parts.username or parts.password or "?" in url or "#" in url
        or not _ADDRESS_PATH.fullmatch(parts.path) or ".." in parts.path.split("/")
    ):
        raise HTTPException(
            status_code=400,
            detail="MCP address: give the address alone, such as https://mcp.example.edu/mcp, "
            "without a username, query or fragment.",
        )
    try:
        # Resolves the name, so off the event loop.
        await asyncio.to_thread(validate_outbound_url, url, allowed_private_hosts(config))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"MCP address: {e}")
    return url


async def _refresh() -> tuple[SystemConfig, dict]:
    config = await SystemConfig.get_config()
    return config, await mcp_registry.refresh(config.model_dump())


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
        # A server is switched on from its row on the page. A name that has
        # no such row (not listed at this address, or needing a personal
        # key) is not stored: it would come on by itself, with nobody
        # choosing it, if the address later listed it or dropped its key.
        already = set(before.get("enabled") or [])
        wanted = set(body.enabled)
        can_switch_on = await mcp_registry.can_be_switched_on(wanted - already, before.get("base_url"))
        after["enabled"] = sorted((wanted & already) | can_switch_on)
    if body.base_url is not None:
        after["base_url"] = await _address(body.base_url, config)
        if after["base_url"] != mcp_registry.normalize_base_url(before.get("base_url")):
            after["enabled"] = []
            await mcp_registry.forget()
            await mcp_health.reset()
    if body.alert_email is not None:
        after["alert_email"] = body.alert_email
    await mcp_registry.save_settings(after, updated_by=user.user_id)
    if mcp_registry.normalize_base_url(after.get("base_url")) != mcp_registry.normalize_base_url(before.get("base_url")):
        # Again now the new address is stored: a scheduled report that ran
        # in between still took the old address for the current one.
        await mcp_health.reset()
    if after != before:
        # Its own entry: this decides which outside services chat sends
        # people's questions to.
        await AdminAuditLog(
            user_id=user.user_id, action="update_mcp_servers",
            detail="Changed the MCP servers chat may use: "
            f"{', '.join(after.get('enabled') or []) or '(none)'} at {after.get('base_url') or '(no address)'}"
            f"; alert emails {'off' if after.get('alert_email') is False else 'on'}",
            payload={"before": before, "after": after},
        ).insert()
    if not after.get("base_url"):
        return await _page(await SystemConfig.get_config(), {"ok": True, "servers": 0})
    return await _page(*await _refresh())


@router.post("/refresh", response_model=None)
async def refresh_mcp_servers(user: User = Depends(get_current_user)) -> dict:
    """Re-read the index and the enabled servers' tools now."""
    _admin(user)
    return await _page(*await _refresh())
