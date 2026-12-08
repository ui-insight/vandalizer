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
* a tool whose input schema is not a well-formed object schema is dropped: a
  model provider (or the library that prepares the request for it) refuses a
  request that carries one, which would fail every chat turn;
* names, labels and descriptions are cut to a length and stripped of control
  characters before they are stored, since they reach the model's instructions;
* chat is not handed every server's tools at once. It is told what each
  source holds and opens the ones a question needs (``OPEN_TOOL``), unless
  there are few enough tools to hand over outright (``DIRECT_TOOLS``). What
  one conversation has open stays within ``MAX_TOOLS`` tools and
  ``MAX_DEFINITION_CHARS`` of tool definitions, so an administrator can
  switch on as many servers as the office wants;
* a record is offered only under the address it was read from;
* a server that does the work of one of chat's own capabilities is withheld
  from a person for whom that capability is off (``NEEDS_CAPABILITY``);
* a person can switch any server off for their own chats on the Assistant
  page (``User.mcp_servers_off``); nobody can switch on one an administrator
  has not.

The records are re-read on a schedule (``tasks.mcp.refresh_servers``), so a
server that stops answering, changes a tool or starts asking for a key is
caught without an administrator opening the page. A refresh only ever writes
records: which servers are switched on is the administrator's setting and is
changed by nothing else, so an index that answers wrongly for a while costs
nothing once it answers rightly again.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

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
# With this many tools or fewer in all, chat is handed them outright: opening
# a source first would be a step that saves nothing.
DIRECT_TOOLS = 12
# Chat's own tool for opening a source. No server's tool may take the name.
OPEN_TOOL = "open_source"
# Tool definitions ride on every request and the context plan does not count
# them, so their total size is bounded as well.
MAX_DEFINITION_CHARS = 80_000
MAX_TOOLS_PER_SERVER = 40
MAX_INDEX_SERVERS = 200
_LABEL_CHARS = 80
_DESCRIPTION_CHARS = 300
_TOOL_DESCRIPTION_CHARS = 2000
_SCHEMA_CHARS = 8_000
_SCHEMA_DEPTH = 24
# One failed check of a server that was answering is not yet "down": it is
# withheld from chat after this many in a row.
FAILURES_BEFORE_DOWN = 2

NEEDS_KEY = "Needs each person's own API key, which Vandalizer cannot take yet."

# Servers that do what a capability on the Assistant page does, by name in
# ai4ra-mcp's index. "general" reads web pages (fetch_document), so someone
# who switched "Read a web page" off, or an administrator who did for
# everyone, must not get a page reader back through it.
NEEDS_CAPABILITY: dict[str, str] = {"general": "web_pages"}


def normalize_base_url(value: object) -> str:
    """The address as it is stored and compared: no surrounding space, no trailing slash."""
    return value.strip().rstrip("/") if isinstance(value, str) else ""


def base_url(config_doc: dict | None) -> str:
    return normalize_base_url(((config_doc or {}).get("mcp_config") or {}).get("base_url"))


def enabled_names(config_doc: dict | None) -> frozenset[str]:
    names = ((config_doc or {}).get("mcp_config") or {}).get("enabled")
    return frozenset(n for n in names if isinstance(n, str)) if isinstance(names, list) else frozenset()


def servers_off(user: object) -> frozenset[str]:
    """Servers this person switched off for their own chats."""
    names = getattr(user, "mcp_servers_off", None)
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

    return frozenset(tool.__name__ for tool in TOOLS) | {OPEN_TOOL}


# Where a JSON Schema holds another schema, a list of them, or a name → schema map.
_SUBSCHEMA = ("items", "additionalProperties", "not", "if", "then", "else", "contains", "propertyNames",
              "unevaluatedProperties", "unevaluatedItems")
_SUBSCHEMA_LISTS = ("anyOf", "oneOf", "allOf", "prefixItems")
_PROPERTY_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_SUBSCHEMA_MAPS = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")


def _well_formed(schema: object, depth: int = 0) -> bool:
    """Every place that must hold a schema holds one (an object or a boolean),
    all the way down, without nesting past what can be stored."""
    if isinstance(schema, bool):
        return True
    if not isinstance(schema, dict) or depth > _SCHEMA_DEPTH:
        return False
    kind = schema.get("type")
    if kind is not None and not isinstance(kind, str) and not (
        isinstance(kind, list) and all(isinstance(k, str) for k in kind)
    ):
        return False
    required = schema.get("required")
    if required is not None and not (isinstance(required, list) and all(isinstance(r, str) for r in required)):
        return False
    if "enum" in schema and not isinstance(schema["enum"], list):
        return False
    for key in _SUBSCHEMA:
        if key in schema:
            value = schema[key]
            # Older drafts let "items" be a list of schemas.
            if key == "items" and isinstance(value, list):
                if not all(_well_formed(item, depth + 1) for item in value):
                    return False
            elif not _well_formed(value, depth + 1):
                return False
    for key in _SUBSCHEMA_LISTS:
        if key in schema and not (
            isinstance(schema[key], list) and all(_well_formed(item, depth + 1) for item in schema[key])
        ):
            return False
    for key in _SUBSCHEMA_MAPS:
        if key in schema and not (
            isinstance(schema[key], dict) and all(_well_formed(item, depth + 1) for item in schema[key].values())
        ):
            return False
    # Providers refuse a parameter name outside this set, and with it the whole request.
    if not all(isinstance(key, str) and _PROPERTY_NAME.fullmatch(key) for key in schema.get("properties") or {}):
        return False
    return True


def _survives_request_building(schema: dict) -> bool:
    """The schema passes through the library code that prepares a request for
    a provider. That code raises on shapes ``_well_formed`` might not know
    about, and it runs for every chat turn, so a schema it cannot walk is
    dropped here instead of failing chat for everyone."""
    try:
        from pydantic_ai.profiles.google import GoogleJsonSchemaTransformer
        from pydantic_ai.profiles.openai import OpenAIJsonSchemaTransformer
    except ImportError:
        return True
    try:
        for transformer in (OpenAIJsonSchemaTransformer, GoogleJsonSchemaTransformer):
            transformer(json.loads(json.dumps(schema)), strict=None).walk()
    except Exception:  # noqa: BLE001 - any failure here would be a failed chat turn
        return False
    return True


def _usable_schema(schema: object) -> bool:
    """An object schema a provider will accept as a tool's parameters."""
    if not isinstance(schema, dict) or schema.get("type") != "object" or not _well_formed(schema):
        return False
    # A choice between schemas at the top level is refused by providers.
    if any(key in schema for key in ("anyOf", "oneOf", "allOf")):
        return False
    try:
        if len(json.dumps(schema, allow_nan=False)) > _SCHEMA_CHARS:
            return False
    except (ValueError, TypeError, RecursionError):
        return False
    return _survives_request_building(schema)


def _claims_a_builtin_role(name: str) -> bool:
    """The name would be taken for one of chat's own kinds of tool.

    Chat recognises its browser tools by the ``browser_`` prefix and its
    certification tools by "certification" anywhere in the name
    (``chat_service._is_certification_tool``, and the same test in the
    approval and chat-card code). A call to an outside tool so named would
    mark the chat a certification chat for good.
    """
    return name.startswith("browser_") or "certification" in name.lower()


def usable_tools(server: McpServer, reserved: frozenset[str]) -> list[dict]:
    """The server's tools chat may call: read-only, validly named and shaped, not one of chat's own."""
    return [
        tool for tool in server.tools
        if isinstance(tool, dict)
        and tool.get("read_only") is True
        and _TOOL_NAME.fullmatch(str(tool.get("name") or ""))
        and tool["name"] not in reserved
        and not _claims_a_builtin_role(tool["name"])
        and _usable_schema(tool.get("input_schema"))
    ]


def _definition_chars(tool: dict) -> int:
    return len(str(tool.get("description") or "")) + len(json.dumps(tool.get("input_schema") or {}))


@dataclass(frozen=True)
class Given:
    """One server chat is given, with the tools that are its own this turn."""

    server: McpServer
    tools: list[dict]


def within_limit(servers: list[McpServer], reserved: frozenset[str]) -> list[Given]:
    """Which of these servers can be open together: taken whole, in name
    order, while their tools fit in ``MAX_TOOLS`` and
    ``MAX_DEFINITION_CHARS`` together.

    A tool name an earlier server already has stays with that server. A
    server that would pass a limit is left out and the next one tried, so
    one large server does not shut out every smaller one. This is the one
    place that decides it: chat's toolset and the pages both read it.
    """
    given: list[Given] = []
    names: set[str] = set()
    chars = 0
    for server in sorted(servers, key=lambda s: s.name):
        own = [tool for tool in usable_tools(server, reserved) if tool["name"] not in names]
        # Within one server, a repeated name is one tool.
        own = list({tool["name"]: tool for tool in own}.values())
        size = sum(_definition_chars(tool) for tool in own)
        if own and len(names) + len(own) <= MAX_TOOLS and chars + size <= MAX_DEFINITION_CHARS:
            given.append(Given(server, own))
            names |= {tool["name"] for tool in own}
            chars += size
    return given


async def offered(
    config_doc: dict | None, capabilities_off: frozenset[str] = frozenset(),
    own_servers_off: frozenset[str] = frozenset(),
) -> list[Given]:
    """The sources chat may use this turn, each with its own tools, in the
    index's order.

    Servers that are enabled, read from the current address, still in the
    index, keyless, answering when last checked, not switched off by this
    person, not standing in for a capability that is off for them, and
    small enough to be opened by themselves. How many can be open at once
    is ``within_limit``'s to decide, when chat opens them. Reads only the
    stored records.
    """
    url, names = base_url(config_doc), enabled_names(config_doc)
    names = frozenset(
        n for n in names if n not in own_servers_off and NEEDS_CAPABILITY.get(n) not in capabilities_off
    )
    if not url or not names:
        return []
    servers = await McpServer.find(
        {"name": {"$in": sorted(names)}, "base_url": url, "listed": True, "status": "ok"},
    ).to_list()
    reserved = builtin_tool_names()
    ordered = sorted((s for s in servers if unavailable_reason(s) is None), key=lambda s: (s.position, s.name))
    return [given for server in ordered for given in within_limit([server], reserved)]


def handed_outright(available: list[Given]) -> bool:
    """These sources are few enough that chat has all their tools from the start."""
    together = within_limit([g.server for g in available], builtin_tool_names())
    names = {tool["name"] for g in together for tool in g.tools}
    # A source left out here only because another already has all its tools is not missing.
    return len(names) <= DIRECT_TOOLS and all(tool["name"] in names for g in available for tool in g.tools)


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
    record = {"name": name, "base_url": url}
    async with gate:
        checked = _now()
        try:
            listed = await mcp_client.list_tools(mcp_client.server_url(url, mcp_path), allowed_hosts=allowed_hosts)
            await collection.update_one(record, {"$set": {
                "tools": _stored_tools(listed), "tools_unread": max(0, len(listed) - MAX_TOOLS_PER_SERVER),
                "status": "ok", "last_checked_at": checked, "last_ok_at": checked,
                "last_error": None, "consecutive_failures": 0,
            }})
        except Exception as e:  # noqa: BLE001 - one server's bad answer must not stop the others
            if not isinstance(e, mcp_client.McpError):
                logger.warning("Could not read the tools of MCP server %s", name, exc_info=True)
            await collection.update_one(record, {
                "$set": {"last_checked_at": checked, "last_error": str(e)[:_ERROR_SNIPPET] or e.__class__.__name__},
                "$inc": {"consecutive_failures": 1},
            })
            # A server that was answering gets one more chance before chat
            # loses it; one that never answered is down at once.
            await collection.update_one(
                {**record, "$or": [{"status": {"$ne": "ok"}}, {"consecutive_failures": {"$gte": FAILURES_BEFORE_DOWN}}]},
                {"$set": {"status": "down"}},
            )


async def can_be_switched_on(names: set[str], url: object) -> set[str]:
    """Which of *names* an administrator can switch on now: listed at this
    address and usable without a personal key."""
    address = normalize_base_url(url)
    if not names or not address:
        return set()
    records = await McpServer.find({"name": {"$in": sorted(names)}, "base_url": address, "listed": True}).to_list()
    return {record.name for record in records if unavailable_reason(record) is None}


async def drop_duplicate_records(collection: Any) -> int:
    """Leave one record per server name, the one checked most recently.

    Runs before the unique index on ``name`` is built: a database that held
    records from before that index would otherwise fail the build, and with
    it every process at startup. Returns how many records were removed.
    """
    removed = 0
    repeated = collection.aggregate([
        {"$group": {"_id": "$name", "count": {"$sum": 1}}}, {"$match": {"count": {"$gt": 1}}},
    ])
    async for group in repeated:
        records = await collection.find(
            {"name": group["_id"]}, {"_id": 1},
        ).sort([("last_checked_at", -1), ("_id", -1)]).to_list(None)
        extra = [record["_id"] for record in records[1:]]
        if extra:
            removed += (await collection.delete_many({"_id": {"$in": extra}})).deleted_count
    return removed


async def forget() -> None:
    """Drop every stored record: the address was cleared or changed."""
    await McpServer.get_motor_collection().delete_many({})


async def _current_base_url() -> str:
    from app.models.system_config import SystemConfig

    document = await SystemConfig.get_motor_collection().find_one({}, {"mcp_config": 1})
    return base_url(document)


async def refresh(config_doc: dict | None) -> dict:
    """Read the index and every enabled server's tools into the stored records.

    Returns ``{"ok": True, "servers": n}`` or ``{"ok": False, "error": ...}``
    when the index could not be read or listed no usable server, in which
    case the records are left as they were: one bad answer must not empty the
    catalog. Nothing is written if the address was changed while the index
    was being read; the refresh that follows that change is the one that counts.
    """
    url = base_url(config_doc)
    if not url:
        return {"ok": False, "error": "No MCP address is set."}
    allowed_hosts = allowed_private_hosts(config_doc)
    try:
        entries = await mcp_client.fetch_index(url, allowed_hosts=allowed_hosts)
    except mcp_client.McpError as e:
        return {"ok": False, "error": str(e)}

    servers: dict[str, dict] = {}
    for position, entry in enumerate(entries[:MAX_INDEX_SERVERS]):
        name = entry["name"]
        # An address outside the index would carry people's requests to
        # another host; such an entry is not a server of this index.
        if not _SERVER_NAME.fullmatch(name) or name in servers or not mcp_client.is_relative_path(entry.get("mcp")):
            continue
        tools = entry.get("tools")
        servers[name] = {
            "base_url": url,
            "label": one_line(entry.get("label"), _LABEL_CHARS) or name,
            "description": one_line(entry.get("description"), _DESCRIPTION_CHARS),
            "institution": one_line(entry.get("institution"), _LABEL_CHARS) or None,
            "mcp_path": entry["mcp"],
            "position": position,
            "key_required": _key_required(entry.get("key")),
            "index_tools": [
                t[:200] for t in (tools if isinstance(tools, list) else []) if isinstance(t, str)
            ][:MAX_TOOLS_PER_SERVER],
            "listed": True,
        }
    if not servers:
        return {"ok": False, "error": "The MCP index listed no servers."}
    if await _current_base_url() != url:
        return {
            "ok": False, "superseded": True,
            "error": "The MCP address was changed while it was being checked. Check again.",
        }

    collection = McpServer.get_motor_collection()
    fresh: dict = {"tools": [], "status": "unknown", "last_checked_at": None, "last_ok_at": None,
             "last_error": None, "consecutive_failures": 0}
    for name, fields in servers.items():
        # One atomic upsert per name (the name is unique), so two refreshes
        # at once cannot leave two records for one server.
        if fields["key_required"] is True:
            # It may have been keyless and answering before: what was read
            # then is not what it would give now.
            await collection.update_one({"name": name}, {"$set": {**fields, **fresh}}, upsert=True)
        else:
            await collection.update_one({"name": name}, {"$set": fields, "$setOnInsert": fresh}, upsert=True)
    await collection.update_many({"base_url": url, "name": {"$nin": sorted(servers)}}, {"$set": {"listed": False}})

    gate = asyncio.Semaphore(_LIST_CONCURRENCY)
    await asyncio.gather(*(
        _list_tools(name, servers[name]["mcp_path"], url, allowed_hosts, gate)
        for name in sorted(enabled_names(config_doc) & set(servers))
        if servers[name]["key_required"] is not True
    ))
    return {"ok": True, "servers": len(servers)}


async def save_settings(settings: dict, updated_by: str | None = None) -> None:
    """Store ``mcp_config`` alone, so a save here cannot overwrite another
    administrator's edit to the rest of System Config made in the meantime."""
    from app.models.system_config import SystemConfig

    changes: dict = {"mcp_config": settings}
    if updated_by is not None:
        changes.update(updated_at=_now(), updated_by=updated_by)
    await SystemConfig.get_motor_collection().update_one({}, {"$set": changes})


async def describe(config_doc: dict | None) -> dict:
    """The admin page: the address, and every known server with what chat gets from it."""
    from app.services import assistant_capabilities
    from app.utils.timestamps import utc_iso

    url = base_url(config_doc)
    enabled = enabled_names(config_doc)
    reserved = builtin_tool_names()
    admin_off = assistant_capabilities.admin_off(config_doc)
    capability_labels = {c.id: c.label for c in assistant_capabilities.CAPABILITIES}
    records = await McpServer.find({"base_url": url}).to_list() if url else []
    # A server the index no longer lists is shown only while it is switched
    # on, so an administrator can see it and switch it off.
    servers = [s for s in records if s.listed or s.name in enabled]
    live = [
        s for s in servers
        if s.listed and s.name in enabled and s.status == "ok" and unavailable_reason(s) is None
        and NEEDS_CAPABILITY.get(s.name) not in admin_off
    ]
    live_names = {s.name for s in live}
    site = [g for s in live for g in within_limit([s], reserved)]
    given = {g.server.name: [tool["name"] for tool in g.tools] for g in site}
    rows = []
    # The index's own order: it is the order its maintainers chose for a picker.
    for server in sorted(servers, key=lambda s: (not s.listed, s.position, s.name)):
        usable = [tool["name"] for tool in usable_tools(server, reserved)]
        capability = NEEDS_CAPABILITY.get(server.name, "")
        rows.append({
            "name": server.name,
            "label": server.label,
            "description": server.description,
            "institution": server.institution,
            "enabled": server.name in enabled,
            # False once the index stops listing it; chat is not given it.
            "listed": server.listed,
            "unavailable_reason": unavailable_reason(server),
            # The Assistant-page capability a person must have on to get this
            # server ("Read a web page"), or None; and whether an
            # administrator has switched that capability off for everyone.
            "needs_capability": capability_labels.get(capability),
            "capability_off": capability in admin_off,
            # What chat can use from this server right now; empty unless it
            # is switched on, answering, and within the limits.
            "tools": given.get(server.name, []),
            # What the index says the server has, for a server not yet read.
            "index_tools": server.index_tools,
            "withheld_tools": [
                tool["name"] for tool in server.tools if isinstance(tool, dict) and tool.get("name") not in usable
            ],
            # Tools the server listed past the most that are read from one
            # server; chat cannot be given them.
            "unread_tools": server.tools_unread,
            # Switched on and answering, but by itself it has more tools than
            # one conversation can hold.
            "over_limit": server.name in live_names and bool(usable) and server.name not in given,
            "status": server.status,
            "last_checked_at": utc_iso(server.last_checked_at),
            "last_error": server.last_error,
        })
    from app.services import mcp_health

    return {
        "base_url": url, "tool_limit": MAX_TOOLS,
        # At or under this many tools in all, chat has them from the start;
        # over it, chat opens a source when a question needs it.
        "direct_tool_limit": DIRECT_TOOLS, "server_tool_limit": MAX_TOOLS_PER_SERVER, "servers": rows,
        # How many different tools chat can use in all (two servers can list
        # the same one), and whether a person with nothing switched off has
        # them in every message.
        "chat_tool_count": len({name for names in given.values() for name in names}),
        "chat_tools_direct": bool(site) and handed_outright(site),
        # Whether administrators are emailed when a source breaks or recovers
        # (they get a bell notification either way).
        "alert_email": mcp_health.emails_on(config_doc),
        # Set while the address itself has stopped answering scheduled checks.
        "index_problem": await mcp_health.index_problem(url),
    }


async def describe_for_person(user: object, config_doc: dict | None) -> list[dict]:
    """The Assistant page: the sources an administrator enabled, this
    person's switch for each, and whether their chat has it right now."""
    from app.services import assistant_capabilities

    url, enabled = base_url(config_doc), enabled_names(config_doc)
    if not url or not enabled:
        return []
    records = await McpServer.find({"name": {"$in": sorted(enabled)}, "base_url": url, "listed": True}).to_list()
    records = [r for r in records if unavailable_reason(r) is None]
    if not records:
        return []
    own_off = servers_off(user)
    admin_off = assistant_capabilities.admin_off(config_doc)
    capabilities_off = assistant_capabilities.off_for(user, config_doc)
    labels = {c.id: c.label for c in assistant_capabilities.CAPABILITIES}
    given = {g.server.name for g in await offered(config_doc, capabilities_off, own_off)}
    reserved = builtin_tool_names()
    rows = []
    for server in sorted(records, key=lambda s: (s.position, s.name)):
        on = server.name not in own_off
        capability = NEEDS_CAPABILITY.get(server.name, "")
        # Why chat does not have a source that is switched on, if it doesn't.
        note = None
        if capability in admin_off:
            note = f"Needs “{labels[capability]}”, which an administrator has blocked for all users."
        elif capability in capabilities_off:
            note = f"Needs “{labels[capability]}”, which is off in your settings above."
        elif server.status == "unknown":
            # Switched on by an administrator but never read yet.
            note = "Not checked yet, so chat cannot use it. It is checked within ten minutes."
        elif server.status != "ok":
            note = "Not answering right now, so chat cannot use it."
        elif on and server.name not in given:
            usable = usable_tools(server, reserved)
            if not usable:
                note = "It has nothing chat can use right now."
            else:
                # Past a limit by itself: nothing this person switches off helps.
                note = "Too large for chat to use. An administrator needs to look at it."
        rows.append({
            "name": server.name,
            "label": server.label,
            "description": server.description,
            "institution": server.institution,
            # The person's own choice, kept while something else withholds it.
            "enabled": on,
            # What chat actually has right now.
            "active": server.name in given,
            "note": note,
        })
    return rows
