"""Which MCP servers this deployment uses, and what chat may call on them.

An administrator sets one address, an MCP index such as ui-insight/ai4ra-mcp
serves (``SystemConfig.mcp_config["base_url"]``), and switches servers on by
name (``mcp_config["enabled"]``). ``refresh`` reads the index and each
enabled server's tools into ``McpServer`` records; chat offers tools from
those records and reaches the network only when one is called.

Three limits apply to what chat is offered, whatever an administrator enables:

* a server that needs each person's own key is not offered: there is nowhere
  yet for a person to give one;
* only tools the server marks read-only are offered;
* a tool whose name chat already uses is dropped, so a server can never
  stand in for one of Vandalizer's own tools.
"""

from __future__ import annotations

import asyncio
import datetime
import logging
import re

from app.models.mcp_server import McpServer
from app.services import mcp_client
from app.utils.url_validation import allowed_private_hosts

logger = logging.getLogger(__name__)

# What every model provider accepts as a tool name.
_TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SERVER_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ERROR_SNIPPET = 300
_LIST_CONCURRENCY = 6

NEEDS_KEY = "Needs each person's own API key, which Vandalizer cannot take yet."


def base_url(config_doc: dict | None) -> str:
    value = ((config_doc or {}).get("mcp_config") or {}).get("base_url")
    return value.strip() if isinstance(value, str) else ""


def enabled_names(config_doc: dict | None) -> frozenset[str]:
    names = ((config_doc or {}).get("mcp_config") or {}).get("enabled")
    return frozenset(n for n in names if isinstance(n, str)) if isinstance(names, list) else frozenset()


def unavailable_reason(server: McpServer) -> str | None:
    """Why chat cannot use this server at all, or None when it can."""
    return NEEDS_KEY if server.key_required is True else None


def builtin_tool_names() -> frozenset[str]:
    from app.services.chat_tools import TOOLS

    return frozenset(tool.__name__ for tool in TOOLS)


def usable_tools(server: McpServer, reserved: frozenset[str]) -> list[dict]:
    """The server's tools chat may call: read-only, validly named, not one of chat's own."""
    return [
        tool for tool in server.tools
        if tool.get("read_only") is True
        and _TOOL_NAME.match(str(tool.get("name") or ""))
        and tool["name"] not in reserved
    ]


async def offered(config_doc: dict | None) -> list[McpServer]:
    """The servers chat may use this turn, in index order of their names.

    Enabled, still in the index, keyless, and answering when last checked.
    Reads only the stored records.
    """
    names = enabled_names(config_doc)
    if not base_url(config_doc) or not names:
        return []
    servers = await McpServer.find({"name": {"$in": sorted(names)}, "listed": True, "status": "ok"}).to_list()
    return sorted((s for s in servers if unavailable_reason(s) is None), key=lambda s: s.name)


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


async def _list_tools(server: McpServer, url: str, allowed_hosts: frozenset[str], gate: asyncio.Semaphore) -> None:
    async with gate:
        server.last_checked_at = _now()
        try:
            server.tools = await mcp_client.list_tools(mcp_client.server_url(url, server.mcp_path), allowed_hosts=allowed_hosts)
        except mcp_client.McpError as e:
            server.status = "down"
            server.last_error = str(e)[:_ERROR_SNIPPET]
            server.consecutive_failures += 1
        else:
            server.status = "ok"
            server.last_ok_at = server.last_checked_at
            server.last_error = None
            server.consecutive_failures = 0
        await server.save()


async def refresh(config_doc: dict | None) -> dict:
    """Read the index and every enabled server's tools into the stored records.

    Returns ``{"ok": True, "servers": n}`` or ``{"ok": False, "error": ...}``
    when the index itself could not be read, in which case the records are
    left as they were: one failed read must not empty the catalog.
    """
    url = base_url(config_doc)
    if not url:
        return {"ok": False, "error": "No MCP address is set."}
    allowed_hosts = allowed_private_hosts(config_doc)
    try:
        entries = await mcp_client.fetch_index(url, allowed_hosts=allowed_hosts)
    except mcp_client.McpError as e:
        return {"ok": False, "error": str(e)}

    known = {s.name: s for s in await McpServer.find_all().to_list()}
    seen: set[str] = set()
    for entry in entries:
        name = entry["name"]
        if not _SERVER_NAME.match(name) or name in seen:
            continue
        seen.add(name)
        server = known.get(name) or McpServer(name=name)
        key = entry.get("key")
        server.label = str(entry.get("label") or name)
        server.description = str(entry.get("description") or "")
        server.institution = entry.get("institution") if isinstance(entry.get("institution"), str) else None
        server.mcp_path = entry["mcp"]
        server.key_required = bool(key.get("required")) if isinstance(key, dict) else None
        server.index_tools = [t for t in entry.get("tools") or [] if isinstance(t, str)]
        server.listed = True
        await server.save()
        known[name] = server
    for name, server in known.items():
        if name not in seen and server.listed:
            server.listed = False
            await server.save()

    gate = asyncio.Semaphore(_LIST_CONCURRENCY)
    to_list = [
        known[name] for name in sorted(enabled_names(config_doc) & seen)
        if unavailable_reason(known[name]) is None
    ]
    await asyncio.gather(*(_list_tools(server, url, allowed_hosts, gate) for server in to_list))
    return {"ok": True, "servers": len(seen)}


async def describe(config_doc: dict | None) -> dict:
    """The admin page: the address, and every known server with what chat gets from it."""
    enabled = enabled_names(config_doc)
    reserved = builtin_tool_names()
    rows = []
    for server in sorted(await McpServer.find({"listed": True}).to_list(), key=lambda s: (s.institution or "", s.label.lower())):
        usable = [tool["name"] for tool in usable_tools(server, reserved)]
        withheld = [tool["name"] for tool in server.tools if tool.get("name") not in usable]
        rows.append({
            "name": server.name,
            "label": server.label,
            "description": server.description,
            "institution": server.institution,
            "enabled": server.name in enabled,
            "unavailable_reason": unavailable_reason(server),
            # Before a server is enabled its tools have not been listed; the
            # index's names are what there is to show.
            "tools": usable if server.tools else server.index_tools,
            "withheld_tools": withheld,
            "status": server.status,
            "last_checked_at": server.last_checked_at.isoformat() if server.last_checked_at else None,
            "last_error": server.last_error,
        })
    return {"base_url": base_url(config_doc), "servers": rows}
