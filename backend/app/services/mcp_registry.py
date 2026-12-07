"""Which MCP servers this deployment uses, and what chat may call on them.

An administrator sets one address, an MCP index such as ui-insight/ai4ra-mcp
serves (``SystemConfig.mcp_config["base_url"]``), and switches servers on by
name (``mcp_config["enabled"]``). ``refresh`` reads the index and each
enabled server's tools into ``McpServer`` records; chat offers tools from
those records and reaches the network only when one is called.

The index and its servers are outside Vandalizer, so nothing they send is
taken as given. Whatever an administrator enables:

* a server that needs each person's own key is not offered: there is nowhere
  yet for a person to give one;
* only tools the server marks read-only are offered;
* a tool whose name chat already uses, or that starts ``browser_`` (the chat
  page runs those in the person's browser), is dropped, so a server can never
  stand in for one of Vandalizer's own tools;
* a tool whose input schema is not a plain object schema is dropped: a
  model provider refuses a request that carries one, which would fail every
  chat turn;
* names, labels and descriptions are cut to a length and stripped of control
  characters before they are stored, since they reach the model's instructions;
* chat is given at most ``MAX_TOOLS`` tools from all servers together;
* a record is offered only under the address it was read from;
* a server that does the work of one of chat's own capabilities is withheld
  from a person for whom that capability is off (``NEEDS_CAPABILITY``).

The records are re-read on a schedule (``tasks.mcp.refresh_servers``), so a
server that stops answering, changes a tool or starts asking for a key is
caught without an administrator opening the page.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import re

from app.models.mcp_server import McpServer
from app.services import mcp_client
from app.utils.url_validation import allowed_private_hosts

logger = logging.getLogger(__name__)

# What every model provider accepts as a tool name.
_TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SERVER_NAME_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
_SERVER_NAME = re.compile(SERVER_NAME_PATTERN)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f  ]")
_ERROR_SNIPPET = 300
_LIST_CONCURRENCY = 6

# Chat chooses worse from a long tool list, and providers cap the count
# (OpenAI: 128 with chat's own ~70). Servers are taken whole, in name order.
MAX_TOOLS = 50
MAX_TOOLS_PER_SERVER = 40
MAX_INDEX_SERVERS = 200
_LABEL_CHARS = 80
_DESCRIPTION_CHARS = 300
_TOOL_DESCRIPTION_CHARS = 2000
_SCHEMA_CHARS = 20_000

NEEDS_KEY = "Needs each person's own API key, which Vandalizer cannot take yet."

# Servers that do what a capability on the Assistant page does, by name in
# ai4ra-mcp's index. "general" reads web pages (fetch_document), so someone
# who switched "Read a web page" off, or an administrator who did for
# everyone, must not get a page reader back through it.
NEEDS_CAPABILITY: dict[str, str] = {"general": "web_pages"}


def base_url(config_doc: dict | None) -> str:
    value = ((config_doc or {}).get("mcp_config") or {}).get("base_url")
    return value.strip() if isinstance(value, str) else ""


def enabled_names(config_doc: dict | None) -> frozenset[str]:
    names = ((config_doc or {}).get("mcp_config") or {}).get("enabled")
    return frozenset(n for n in names if isinstance(n, str)) if isinstance(names, list) else frozenset()


def one_line(value: object, limit: int) -> str:
    """Text from outside as one line of at most ``limit`` characters."""
    text = value if isinstance(value, str) else ""
    return " ".join(_CONTROL.sub(" ", text).split())[:limit]


def _prose(value: object, limit: int) -> str:
    """A tool description: line breaks kept, control characters and excess length not."""
    text = value if isinstance(value, str) else ""
    return _CONTROL.sub(" ", text).strip()[:limit]


def unavailable_reason(server: McpServer) -> str | None:
    """Why chat cannot use this server at all, or None when it can."""
    return NEEDS_KEY if server.key_required is True else None


def _key_required(key: object) -> bool | None:
    """None: no key. A value of a shape the index does not document is taken
    as "needs a key", so an odd answer can only withhold a server."""
    if not key:
        return None
    return bool(key.get("required")) if isinstance(key, dict) else True


def builtin_tool_names() -> frozenset[str]:
    from app.services.chat_tools import TOOLS

    return frozenset(tool.__name__ for tool in TOOLS)


def _usable_schema(schema: object) -> bool:
    """An object schema a provider will accept as a tool's parameters."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return False
    if not isinstance(schema.get("properties", {}), dict):
        return False
    if not isinstance(schema.get("required", []), list):
        return False
    try:
        return len(json.dumps(schema, allow_nan=False)) <= _SCHEMA_CHARS
    except (ValueError, TypeError, RecursionError):
        return False


def usable_tools(server: McpServer, reserved: frozenset[str]) -> list[dict]:
    """The server's tools chat may call: read-only, validly named and shaped, not one of chat's own."""
    return [
        tool for tool in server.tools
        if isinstance(tool, dict)
        and tool.get("read_only") is True
        and _TOOL_NAME.fullmatch(str(tool.get("name") or ""))
        and tool["name"] not in reserved
        and not tool["name"].startswith("browser_")
        and _usable_schema(tool.get("input_schema"))
    ]


def within_limit(servers: list[McpServer], reserved: frozenset[str]) -> list[McpServer]:
    """The servers whose tools fit in ``MAX_TOOLS`` together, taken whole in
    name order. A server that would pass the limit is left out and the next
    one tried, so one large server does not shut out every smaller one."""
    kept: list[McpServer] = []
    names: set[str] = set()
    for server in sorted(servers, key=lambda s: s.name):
        own = {tool["name"] for tool in usable_tools(server, reserved)} - names
        if own and len(names) + len(own) <= MAX_TOOLS:
            kept.append(server)
            names |= own
    return kept


async def offered(config_doc: dict | None, capabilities_off: frozenset[str] = frozenset()) -> list[McpServer]:
    """The servers chat may use this turn, in name order.

    Enabled, read from the current address, still in the index, keyless,
    answering when last checked, not standing in for a capability that is
    off for this person, and within the tool limit. Reads only the stored
    records.
    """
    url, names = base_url(config_doc), enabled_names(config_doc)
    names = frozenset(n for n in names if NEEDS_CAPABILITY.get(n) not in capabilities_off)
    if not url or not names:
        return []
    servers = await McpServer.find(
        {"name": {"$in": sorted(names)}, "base_url": url, "listed": True, "status": "ok"},
    ).to_list()
    return within_limit([s for s in servers if unavailable_reason(s) is None], builtin_tool_names())


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _stored_tools(tools: list[dict]) -> list[dict]:
    return [
        {
            "name": tool["name"][:200],
            "description": _prose(tool.get("description"), _TOOL_DESCRIPTION_CHARS),
            # A schema too large or of the wrong shape is not kept; the tool
            # stays on the record so the admin page can say it was left out.
            "input_schema": tool["input_schema"] if _usable_schema(tool.get("input_schema")) else None,
            "read_only": tool.get("read_only") is True,
        }
        for tool in tools[:MAX_TOOLS_PER_SERVER]
    ]


async def _list_tools(name: str, mcp_path: str, url: str, allowed_hosts: frozenset[str], gate: asyncio.Semaphore) -> None:
    collection = McpServer.get_motor_collection()
    async with gate:
        checked = _now()
        try:
            tools = _stored_tools(
                await mcp_client.list_tools(mcp_client.server_url(url, mcp_path), allowed_hosts=allowed_hosts)
            )
            await collection.update_one({"name": name, "base_url": url}, {"$set": {
                "tools": tools, "status": "ok", "last_checked_at": checked, "last_ok_at": checked,
                "last_error": None, "consecutive_failures": 0,
            }})
        except Exception as e:  # noqa: BLE001 - one server's bad answer must not stop the others
            if not isinstance(e, mcp_client.McpError):
                logger.warning("Could not read the tools of MCP server %s", name, exc_info=True)
            await collection.update_one({"name": name, "base_url": url}, {
                "$set": {"status": "down", "last_checked_at": checked, "last_error": str(e)[:_ERROR_SNIPPET] or e.__class__.__name__},
                "$inc": {"consecutive_failures": 1},
            })


async def forget() -> None:
    """Drop every stored record: the address was cleared or changed."""
    await McpServer.get_motor_collection().delete_many({})


async def refresh(config_doc: dict | None) -> dict:
    """Read the index and every enabled server's tools into the stored records.

    Returns ``{"ok": True, "servers": n}`` or ``{"ok": False, "error": ...}``
    when the index itself could not be read, in which case the records of
    this address are left as they were: one failed read must not empty the
    catalog. Records read from any other address are dropped either way.
    """
    url = base_url(config_doc)
    collection = McpServer.get_motor_collection()
    await collection.delete_many({"base_url": {"$ne": url}})
    if not url:
        return {"ok": False, "error": "No MCP address is set."}
    allowed_hosts = allowed_private_hosts(config_doc)
    try:
        entries = await mcp_client.fetch_index(url, allowed_hosts=allowed_hosts)
    except mcp_client.McpError as e:
        return {"ok": False, "error": str(e)}

    paths: dict[str, str] = {}
    keyed: set[str] = set()
    for position, entry in enumerate(entries[:MAX_INDEX_SERVERS]):
        name = entry["name"]
        # An address outside the index would carry people's requests to
        # another host; such an entry is not a server of this index.
        if not _SERVER_NAME.fullmatch(name) or name in paths or not mcp_client.is_relative_path(entry.get("mcp")):
            continue
        paths[name] = entry["mcp"]
        key_required = _key_required(entry.get("key"))
        if key_required is True:
            keyed.add(name)
        tools = entry.get("tools")
        institution = one_line(entry.get("institution"), _LABEL_CHARS)
        # One atomic upsert per name (the name is unique), so two refreshes
        # at once cannot leave two records for one server.
        await collection.update_one({"name": name}, {
            "$set": {
                "base_url": url,
                "label": one_line(entry.get("label"), _LABEL_CHARS) or name,
                "description": one_line(entry.get("description"), _DESCRIPTION_CHARS),
                "institution": institution or None,
                "mcp_path": entry["mcp"],
                "position": position,
                "key_required": key_required,
                "index_tools": [
                    t[:200] for t in (tools if isinstance(tools, list) else []) if isinstance(t, str)
                ][:MAX_TOOLS_PER_SERVER],
                "listed": True,
            },
            "$setOnInsert": {
                "tools": [], "status": "unknown", "last_checked_at": None, "last_ok_at": None,
                "last_error": None, "consecutive_failures": 0,
            },
        }, upsert=True)
    await collection.update_many({"name": {"$nin": sorted(paths)}}, {"$set": {"listed": False}})

    gate = asyncio.Semaphore(_LIST_CONCURRENCY)
    await asyncio.gather(*(
        _list_tools(name, paths[name], url, allowed_hosts, gate)
        for name in sorted(enabled_names(config_doc) & set(paths) - keyed)
    ))
    return {"ok": True, "servers": len(paths)}


async def save_settings(settings: dict, updated_by: str | None = None) -> None:
    """Store ``mcp_config`` alone, so a save here cannot overwrite another
    administrator's edit to the rest of System Config made in the meantime."""
    from app.models.system_config import SystemConfig

    changes: dict = {"mcp_config": settings}
    if updated_by is not None:
        changes.update(updated_at=_now(), updated_by=updated_by)
    await SystemConfig.get_motor_collection().update_one({}, {"$set": changes})


async def refresh_and_prune(config_doc: dict | None) -> dict:
    """``refresh``, then forget switched-on names the index no longer lists,
    so a server that left the index does not come back on by itself. An
    index that could not be read switches nothing off."""
    result = await refresh(config_doc)
    if result.get("ok"):
        settings = dict((config_doc or {}).get("mcp_config") or {})
        servers = await McpServer.find({"base_url": base_url(config_doc), "listed": True}).to_list()
        listed = {s.name for s in servers}
        chosen = [n for n in settings.get("enabled") or [] if isinstance(n, str)]
        kept = [n for n in chosen if n in listed]
        if kept != chosen:
            await save_settings({**settings, "enabled": kept})
    return result


async def describe(config_doc: dict | None) -> dict:
    """The admin page: the address, and every known server with what chat gets from it."""
    url = base_url(config_doc)
    enabled = enabled_names(config_doc)
    reserved = builtin_tool_names()
    servers = await McpServer.find({"base_url": url, "listed": True}).to_list() if url else []
    live = [s for s in servers if s.name in enabled and s.status == "ok" and unavailable_reason(s) is None]
    given = {s.name for s in within_limit(live, reserved)}
    live_names = {s.name for s in live}
    from app.services import assistant_capabilities

    capability_labels = {c.id: c.label for c in assistant_capabilities.CAPABILITIES}
    rows = []
    # The index's own order: it is the order its maintainers chose for a picker.
    for server in sorted(servers, key=lambda s: (s.position, s.name)):
        usable = [tool["name"] for tool in usable_tools(server, reserved)]
        rows.append({
            "name": server.name,
            "label": server.label,
            "description": server.description,
            "institution": server.institution,
            "enabled": server.name in enabled,
            "unavailable_reason": unavailable_reason(server),
            # The Assistant-page capability a person must have on to get this
            # server ("Read a web page"), or None.
            "needs_capability": capability_labels.get(NEEDS_CAPABILITY.get(server.name, "")),
            # What chat has from this server right now; empty unless it is
            # switched on, answering, and within the limit.
            "tools": usable if server.name in given else [],
            # What the index says the server has, for a server not yet read.
            "index_tools": server.index_tools,
            "withheld_tools": [
                tool["name"] for tool in server.tools if isinstance(tool, dict) and tool.get("name") not in usable
            ],
            # Switched on and answering, but its tools would pass MAX_TOOLS.
            "over_limit": server.name in live_names and bool(usable) and server.name not in given,
            "status": server.status,
            "last_checked_at": server.last_checked_at.isoformat() if server.last_checked_at else None,
            "last_error": server.last_error,
        })
    return {"base_url": url, "tool_limit": MAX_TOOLS, "servers": rows}
