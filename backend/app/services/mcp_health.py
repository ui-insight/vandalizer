"""Tell administrators when a chat reference source breaks, and when it is back.

``mcp_registry.refresh`` keeps the stored ``McpServer`` records current and
withholds a broken server from chat, but until now it told nobody: a source
could be gone for weeks and the only sign was chat saying it had no such
tool. ``report`` runs after each scheduled refresh and compares what the
records say with what administrators were last told.

What counts as broken, for a server an administrator switched on:

* it has failed ``mcp_registry.FAILURES_BEFORE_DOWN`` checks in a row;
* the MCP address no longer lists it;
* it now needs each person's own API key, which Vandalizer cannot take.

And for the whole address: the index could not be read
``INDEX_FAILURES_BEFORE_ALERT`` checks in a row.

Each of these is announced once when it starts and once when it ends, not
on every check: what was announced is stored (``McpServer.alerted_problem``,
``SystemConfig.mcp_health``) and claimed atomically, so two workers running
at once, or a retry, send one alert. A manual "Check servers now" only
updates the records; the next scheduled run announces whatever changed.

Administrators get a bell notification, and an email unless that is
switched off on the MCP servers panel (``mcp_config["alert_email"]``).
Nothing here raises: an alert that cannot be sent must not fail the refresh.
"""

from __future__ import annotations

import html
import logging

from app.models.mcp_server import McpServer
from app.services import mcp_registry

logger = logging.getLogger(__name__)

INDEX_FAILURES_BEFORE_ALERT = 2
ADMIN_LINK = "/admin?tab=config#cfg-mcp"
_ERROR_CHARS = 200
_COALESCE_KEY = "mcp-health"

_PROBLEMS = {
    "down": "is not answering",
    "unlisted": "is no longer listed at the MCP address",
    "needs_key": "now needs each person's own API key, which Vandalizer cannot take yet",
}


def problem(server: McpServer) -> str | None:
    """Why chat cannot use a switched-on server, or None when it can (or has not been read yet)."""
    if not server.listed:
        return "unlisted"
    if server.key_required is True:
        return "needs_key"
    return "down" if server.status == "down" else None


def emails_on(config_doc: dict | None) -> bool:
    return ((config_doc or {}).get("mcp_config") or {}).get("alert_email") is not False


def index_problem(config_doc: dict | None) -> str | None:
    """What the admin page says while the address itself is not answering."""
    health = (config_doc or {}).get("mcp_health") or {}
    if not health.get("index_alerted"):
        return None
    return mcp_registry.one_line(health.get("index_error"), _ERROR_CHARS) or "It did not answer."


async def reset() -> None:
    """The address changed or was cleared: what was announced about the old one no longer applies."""
    from app.models.system_config import SystemConfig

    await SystemConfig.get_motor_collection().update_one({}, {"$set": {"mcp_health": {}}})


def _label(server: McpServer) -> str:
    return mcp_registry.one_line(server.label, 80) or server.name


def _server_line(server: McpServer, kind: str) -> str:
    line = f"{_label(server)} {_PROBLEMS[kind]}"
    error = mcp_registry.one_line(server.last_error, _ERROR_CHARS)
    return f"{line} ({error.rstrip('.')})." if kind == "down" and error else f"{line}."


async def _index_changes(url: str, result: dict) -> tuple[str | None, bool]:
    """(the error to announce, or None; whether the address just recovered)."""
    from pymongo import ReturnDocument

    from app.models.system_config import SystemConfig

    collection = SystemConfig.get_motor_collection()
    same_address = {"mcp_config.base_url": {"$in": [url, url + "/"]}}
    if result.get("ok"):
        before = await collection.find_one_and_update(
            {**same_address, "mcp_health.index_failures": {"$gt": 0}},
            {"$set": {"mcp_health": {"index_failures": 0, "index_alerted": False, "index_error": None}}},
            return_document=ReturnDocument.BEFORE,
        )
        return None, bool(((before or {}).get("mcp_health") or {}).get("index_alerted"))
    if result.get("superseded"):
        # The address was changed mid-check: not a failure of either address.
        return None, False
    error = mcp_registry.one_line(result.get("error"), _ERROR_CHARS) or "It did not answer."
    await collection.update_one(
        same_address, {"$inc": {"mcp_health.index_failures": 1}, "$set": {"mcp_health.index_error": error}},
    )
    claimed = await collection.update_one(
        {**same_address, "mcp_health.index_failures": {"$gte": INDEX_FAILURES_BEFORE_ALERT},
         "mcp_health.index_alerted": {"$ne": True}},
        {"$set": {"mcp_health.index_alerted": True}},
    )
    return (error, False) if claimed.modified_count else (None, False)


async def _server_changes(url: str, enabled: frozenset[str]) -> tuple[list[str], list[str]]:
    """(lines for servers that just broke, labels of servers that just recovered)."""
    collection = McpServer.get_motor_collection()
    # A server an administrator switched off is nobody's problem any more.
    await collection.update_many(
        {"name": {"$nin": sorted(enabled)}, "alerted_problem": {"$ne": None}}, {"$set": {"alerted_problem": None}},
    )
    broken: list[str] = []
    recovered: list[str] = []
    servers = await McpServer.find({"name": {"$in": sorted(enabled)}, "base_url": url}).to_list()
    for server in sorted(servers, key=lambda s: (s.position, s.name)):
        now, told = problem(server), server.alerted_problem
        if now == told:
            continue
        # Only the run that changes the stored value announces it.
        claimed = await collection.update_one(
            {"_id": server.id, "alerted_problem": told}, {"$set": {"alerted_problem": now}},
        )
        if not claimed.modified_count:
            continue
        if now:
            broken.append(_server_line(server, now))
        else:
            recovered.append(_label(server))
    return broken, recovered


def _email(heading: str, lines: list[str], closing: str, frontend_url: str) -> str:
    from app.services.email_service import _BASE_STYLE

    # Labels and error text come from the MCP host: escaped, never markup.
    items = "".join(f"<li>{html.escape(line)}</li>" for line in lines)
    return f"""<!DOCTYPE html><html><head>{_BASE_STYLE}</head><body>
    <div class="container"><div class="card">
      <div class="logo">Vandalizer</div>
      <h1>{html.escape(heading)}</h1>
      <ul style="font-size:15px;line-height:1.6;color:#9ca3af;padding-left:20px">{items}</ul>
      <p>{html.escape(closing)}</p>
      <p style="margin-top:24px"><a class="btn" href="{html.escape(frontend_url.rstrip('/') + ADMIN_LINK)}">Open MCP servers</a></p>
      <div class="footer">Sent to administrators of this Vandalizer site. Turn these emails off under Admin → Configuration → MCP servers.</div>
    </div></div></body></html>"""


async def _announce(kind: str, title: str, lines: list[str], closing: str, *, email: bool) -> int:
    from app.config import Settings
    from app.models.user import User
    from app.services import notification_service
    from app.services.email_service import send_email

    admins = await User.find({"$or": [{"is_admin": True}, {"is_staff": True}]}).to_list()
    body = " ".join(lines + [closing])
    settings = Settings()
    for admin in admins:
        try:
            await notification_service.create_notification(
                user_id=admin.user_id, kind=kind, title=title, body=body, link=ADMIN_LINK,
                # A second break before the first is read updates that entry.
                coalesce_key=_COALESCE_KEY if kind == "mcp_source_broken" else None,
            )
        except Exception:  # noqa: BLE001
            logger.warning("MCP health notification failed for %s", admin.user_id, exc_info=True)
        if email and admin.email:
            try:
                await send_email(
                    admin.email, title, _email(title, lines, closing, settings.frontend_url),
                    settings=settings, email_type="mcp_health",
                )
            except Exception:  # noqa: BLE001
                logger.warning("MCP health email failed for %s", admin.user_id, exc_info=True)
    return len(admins)


async def report(config_doc: dict | None, result: dict) -> dict:
    """Announce what changed since administrators were last told. Never raises."""
    summary: dict = {"broken": 0, "recovered": 0}
    try:
        url = mcp_registry.base_url(config_doc)
        if not url:
            return summary
        index_error, index_recovered = await _index_changes(url, result)
        broken: list[str] = []
        recovered: list[str] = []
        if index_error:
            broken.append(
                f"The MCP address {url} could not be read on the last {INDEX_FAILURES_BEFORE_ALERT} checks ({index_error.rstrip('.')})."
            )
        if index_recovered:
            recovered.append("The MCP address")
        if result.get("ok"):
            # With the address unreadable the records are stale: say nothing about servers.
            lines, names = await _server_changes(url, mcp_registry.enabled_names(config_doc))
            broken += lines
            recovered += names
        email = emails_on(config_doc)
        if broken:
            title = (
                "A chat reference source is not working" if len(broken) == 1
                else f"{len(broken)} chat reference sources are not working"
            )
            closing = (
                "Chat still offers the sources it last read, but calls to them may fail."
                if index_error else "Chat is not offering it until this is resolved."
                if len(broken) == 1 else "Chat is not offering them until this is resolved."
            )
            await _announce("mcp_source_broken", title, broken, closing, email=email)
        if recovered:
            title = (
                f"{recovered[0]} is working again" if len(recovered) == 1
                else f"{len(recovered)} chat reference sources are working again"
            )
            await _announce(
                "mcp_source_recovered", title, [f"{name} is answering again." for name in recovered],
                "Chat is offering it again." if len(recovered) == 1 else "Chat is offering them again.", email=email,
            )
        summary = {"broken": len(broken), "recovered": len(recovered)}
    except Exception:  # noqa: BLE001 - an alert that cannot be sent must not fail the refresh
        logger.warning("Could not report MCP server health", exc_info=True)
    return summary
