"""Tell administrators when a chat reference source breaks, and when it is back.

``mcp_registry.refresh`` keeps the stored ``McpServer`` records current and
withholds a broken server from chat, but it tells nobody: a source could be
gone for weeks and the only sign was chat saying it had no such tool.
``report`` runs after each scheduled refresh and compares what the records
say with what administrators were last told.

What counts as broken, for a server an administrator switched on:

* chat has lost it because it stopped answering (``status == "down"``: two
  failed checks in a row for one that was answering, one for a server that
  never has);
* the MCP address no longer lists it;
* it needs each person's own API key, which Vandalizer cannot take.

And for the whole address: the index could not be read
``INDEX_FAILURES_BEFORE_ALERT`` checks in a row.

Each is announced once when it starts and once when it ends, not on every
check. "Ended" means ``RECOVERY_CHECKS`` checks in a row that the server
answered (one failed check that has not yet taken it from chat starts the
count again), so a source
that flaps is one alert, not one every half hour. What was announced is
stored (``McpServer.alerted_problem``; the ``mcp_health`` collection for the
address, kept out of ``SystemConfig`` because that document is saved whole
from many places) and claimed atomically, so two workers at once send one
alert. A claim is given back if nobody could be told, so the next check
tries again. A manual "Check servers now" only updates the records; the
next scheduled run announces whatever changed.

Administrators get a bell notification, and an email unless that is
switched off for everyone on the MCP servers panel
(``mcp_config["alert_email"]``) or by that administrator on their Account
page (``email_preferences["mcp_alerts"]``). What the MCP host calls a
source appears in the bell and in the email's body, never in its subject.
Nothing here raises: an alert that cannot be sent must not fail the refresh.
"""

from __future__ import annotations

import html
import logging
from typing import Any

from app.models.mcp_server import McpServer
from app.services import mcp_registry

logger = logging.getLogger(__name__)

INDEX_FAILURES_BEFORE_ALERT = 2
RECOVERY_CHECKS = 3
# The bell opens the tab (its links carry no fragment); the email goes to the panel.
BELL_LINK = "/admin?tab=config"
EMAIL_LINK = "/admin?tab=config#cfg-mcp"
_ERROR_CHARS = 200
_COALESCE_KEY = "mcp-health"
# The key in ``User.email_preferences`` an administrator clears to stop these emails for themselves.
EMAIL_PREFERENCE = "mcp_alerts"

_PROBLEMS = {
    "down": "is not answering",
    "unlisted": "is no longer listed at the MCP address",
    "needs_key": "needs each person's own API key, which Vandalizer cannot take yet",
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


def _state() -> Any:
    """One document per address: ``{"_id": url, "failures", "alerted", "error", "ok_checks"}``."""
    return McpServer.get_motor_collection().database["mcp_health"]


async def index_problem(url: str) -> str | None:
    """What the admin page says while the address itself is not answering."""
    state = await _state().find_one({"_id": url}) if url else None
    if not state or not state.get("alerted") or state.get("ok_checks"):
        return None
    return mcp_registry.one_line(state.get("error"), _ERROR_CHARS) or "It did not answer."


async def reset() -> None:
    """The address changed or was cleared: what was announced about the old one no longer applies."""
    await _state().delete_many({})


def _label(server: McpServer) -> str:
    return mcp_registry.one_line(server.label, 80) or server.name


def _server_line(server: McpServer, kind: str) -> str:
    line = f"{_label(server)} {_PROBLEMS[kind]}"
    error = mcp_registry.one_line(server.last_error, _ERROR_CHARS)
    return f"{line} ({error.rstrip('.')})." if kind == "down" and error else f"{line}."


def _index_line(url: str, error: object) -> str:
    detail = (mcp_registry.one_line(error, _ERROR_CHARS) or "It did not answer").rstrip(".")
    return f"The MCP address {url} could not be read on the last {INDEX_FAILURES_BEFORE_ALERT} checks ({detail})."


class _Claims:
    """What this run claimed the right to announce, and how to give it back."""

    def __init__(self) -> None:
        self.index_broken = False
        self.index_recovered: dict | None = None  # the state document, to restore
        self.broken: list[tuple[McpServer, str | None, str]] = []  # server, told before, problem now
        self.recovered: list[tuple[McpServer, str]] = []  # server, what it had been told

    async def release_broken(self, url: str) -> None:
        if self.index_broken:
            await _state().update_one({"_id": url}, {"$set": {"alerted": False}})
        for server, told, now in self.broken:
            await McpServer.get_motor_collection().update_one(
                {"_id": server.id, "alerted_problem": now}, {"$set": {"alerted_problem": told}},
            )

    async def release_recovered(self, url: str) -> None:
        if self.index_recovered:
            await _state().replace_one({"_id": url}, self.index_recovered, upsert=True)
        for server, told in self.recovered:
            await McpServer.get_motor_collection().update_one(
                {"_id": server.id, "alerted_problem": None},
                {"$set": {"alerted_problem": told, "alert_ok_checks": RECOVERY_CHECKS - 1}},
            )


async def _index_changes(url: str, result: dict, claims: _Claims) -> None:
    from pymongo import ReturnDocument

    state = _state()
    if result.get("ok"):
        after = await state.find_one_and_update(
            {"_id": url, "alerted": True}, {"$inc": {"ok_checks": 1}, "$set": {"failures": 0}},
            return_document=ReturnDocument.AFTER,
        )
        if after is None:
            await state.update_one({"_id": url}, {"$set": {"failures": 0}})
        elif after.get("ok_checks", 0) >= RECOVERY_CHECKS:
            deleted = await state.delete_one({"_id": url, "alerted": True, "ok_checks": {"$gte": RECOVERY_CHECKS}})
            if deleted.deleted_count:
                claims.index_recovered = after
        return
    if result.get("superseded"):
        # The address was changed mid-check: not a failure of either address.
        return
    error = mcp_registry.one_line(result.get("error"), _ERROR_CHARS) or "It did not answer."
    await state.update_one(
        {"_id": url}, {"$inc": {"failures": 1}, "$set": {"error": error, "ok_checks": 0}}, upsert=True,
    )
    claimed = await state.update_one(
        {"_id": url, "failures": {"$gte": INDEX_FAILURES_BEFORE_ALERT}, "alerted": {"$ne": True}},
        {"$set": {"alerted": True}},
    )
    claims.index_broken = bool(claimed.modified_count)


async def _server_changes(url: str, enabled: frozenset[str], claims: _Claims) -> None:
    from pymongo import ReturnDocument

    collection = McpServer.get_motor_collection()
    # A server an administrator switched off is nobody's problem any more:
    # switching it back on later must not announce a "recovery".
    await collection.update_many(
        {"name": {"$nin": sorted(enabled)}, "alerted_problem": {"$ne": None}},
        {"$set": {"alerted_problem": None, "alert_ok_checks": 0}},
    )
    servers = await McpServer.find({"name": {"$in": sorted(enabled)}, "base_url": url}).to_list()
    for server in sorted(servers, key=lambda s: (s.position, s.name)):
        now, told = problem(server), server.alerted_problem
        mine = {"_id": server.id, "alerted_problem": told}
        if now == told:
            if told and server.alert_ok_checks:
                # Broken again before the good run was long enough: start over.
                await collection.update_one(mine, {"$set": {"alert_ok_checks": 0}})
        elif now is None and server.consecutive_failures:
            # Still offered to chat, but this check failed: not a good check.
            if server.alert_ok_checks:
                await collection.update_one(mine, {"$set": {"alert_ok_checks": 0}})
        elif now is None:
            after = await collection.find_one_and_update(
                mine, {"$inc": {"alert_ok_checks": 1}}, return_document=ReturnDocument.AFTER,
            )
            if after and after.get("alert_ok_checks", 0) >= RECOVERY_CHECKS:
                claimed = await collection.update_one(
                    {**mine, "alert_ok_checks": {"$gte": RECOVERY_CHECKS}},
                    {"$set": {"alerted_problem": None, "alert_ok_checks": 0}},
                )
                if claimed.modified_count and told:
                    claims.recovered.append((server, told))
        else:
            # Only the run that changes the stored value announces it.
            claimed = await collection.update_one(mine, {"$set": {"alerted_problem": now, "alert_ok_checks": 0}})
            if claimed.modified_count:
                claims.broken.append((server, told, now))


async def _still_broken(url: str, enabled: frozenset[str]) -> list[str]:
    """Everything administrators have been told is broken and still is, the address first."""
    lines: list[str] = []
    state = await _state().find_one({"_id": url})
    if state and state.get("alerted") and not state.get("ok_checks"):
        lines.append(_index_line(url, state.get("error")))
    servers = await McpServer.find(
        {"name": {"$in": sorted(enabled)}, "base_url": url, "alerted_problem": {"$ne": None}},
    ).to_list()
    for server in sorted(servers, key=lambda s: (s.position, s.name)):
        kind = problem(server)
        if kind:
            lines.append(_server_line(server, kind))
    return lines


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
      <p style="margin-top:24px"><a class="btn" href="{html.escape(frontend_url.rstrip('/') + EMAIL_LINK)}">Open MCP servers</a></p>
      <div class="footer">Vandalizer &middot; Sent to this site's administrators. To stop these emails for yourself, clear "Reference source alerts" under Account &rarr; Email preferences; for every administrator, clear the checkbox under Admin &rarr; Configuration &rarr; MCP servers.</div>
    </div></div></body></html>"""


def wants_email(user: Any) -> bool:
    """This administrator has not switched these emails off for themselves."""
    return (getattr(user, "email_preferences", None) or {}).get(EMAIL_PREFERENCE) is not False


async def _announce(
    kind: str, title: str, lines: list[str], closing: str, *, email: bool, subject: str | None = None,
) -> None:
    """Tell every administrator. Raises if they could not be looked up, or
    if there are some and not one of them got the notification: then nobody
    was told, and the caller gives the claim back.

    *subject* is the email's subject when the bell's title holds text from
    the MCP host, which must not reach a subject line.
    """
    from app.config import Settings
    from app.models.user import User
    from app.services import email_service, notification_service

    # Administrators: the people who can act on it. Staff can read the MCP
    # servers panel but cannot change the address or switch a server off.
    admins = await User.find({"is_admin": True}).to_list()
    told = 0
    body = " ".join(lines + [closing])
    settings = Settings()
    for admin in admins:
        try:
            await notification_service.create_notification(
                user_id=admin.user_id, kind=kind, title=title, body=body, link=BELL_LINK,
                # Until it is read, one entry holds everything that is broken.
                coalesce_key=_COALESCE_KEY if kind == "mcp_source_broken" else None,
            )
            told += 1
        except Exception:  # noqa: BLE001
            logger.warning("MCP health notification failed for %s", admin.user_id, exc_info=True)
        if email and admin.email and wants_email(admin):
            try:
                await email_service.send_email(
                    admin.email, subject or title, _email(title, lines, closing, settings.frontend_url),
                    settings=settings, email_type="mcp_health",
                )
            except Exception:  # noqa: BLE001
                logger.warning("MCP health email failed for %s", admin.user_id, exc_info=True)
    if admins and not told:
        raise RuntimeError("No administrator could be notified.")


async def _settle_bell() -> None:
    """Nothing is broken any more: the unread "not working" entries are history."""
    from app.models.notification import Notification

    await Notification.get_motor_collection().update_many(
        {"coalesce_key": _COALESCE_KEY, "read": False}, {"$set": {"read": True}},
    )


def _broken_wording(lines: list[str], address: bool) -> tuple[str, str]:
    """The title and closing line for what is broken; *address* says the first line is the address."""
    sources = len(lines) - int(address)
    if address and not sources:
        return (
            "The chat reference sources' address is not answering",
            "Chat still offers the sources it last read, but calls to them may fail.",
        )
    if address:
        return (
            "The chat reference sources' address is not answering, and "
            + ("a source is not working" if sources == 1 else f"{sources} sources are not working"),
            "Chat is not offering the sources named. It still offers the others as it last read them, "
            "but calls to them may fail.",
        )
    if sources == 1:
        return "A chat reference source is not working", "Chat is not offering it until this is resolved."
    return f"{sources} chat reference sources are not working", "Chat is not offering these until this is resolved."


async def _address_alerted(url: str) -> bool:
    state = await _state().find_one({"_id": url})
    return bool(state and state.get("alerted") and not state.get("ok_checks"))


async def report(config_doc: dict | None, result: dict) -> dict:
    """Announce what changed since administrators were last told. Never raises.

    Whatever this run claimed and did not announce is given back, wherever
    it stopped, so the next check announces it: a claim that stayed would
    be a break nobody heard of, followed by a "recovery" from it.
    """
    summary = {"broken": 0, "recovered": 0}
    claims = _Claims()
    url = mcp_registry.base_url(config_doc)
    # True once that kind is announced or given back: nothing left to release.
    settled = {"broken": False, "recovered": False}
    try:
        from app.models.system_config import SystemConfig

        # The settings as they are now, not as they were when the check began:
        # a server switched off meanwhile is not announced, nor an old address.
        current = await SystemConfig.get_motor_collection().find_one({}, {"mcp_config": 1})
        if not url or mcp_registry.base_url(current) != url:
            return summary
        enabled, email = mcp_registry.enabled_names(current), emails_on(current)
        await _index_changes(url, result, claims)
        if result.get("ok"):
            # With the address unreadable the records are stale: say nothing about servers.
            await _server_changes(url, enabled, claims)

        new = len(claims.broken) + int(claims.index_broken)
        if new:
            # Everything that is broken, so the one bell entry stays whole.
            lines = await _still_broken(url, enabled)
            title, closing = _broken_wording(lines, await _address_alerted(url))
            await _announce("mcp_source_broken", title, lines, closing, email=email)
            summary["broken"] = new
        settled["broken"] = True

        back = [_label(server) for server, _ in claims.recovered]
        if back or claims.index_recovered:
            remaining = await _still_broken(url, enabled)
            if claims.index_recovered:
                title = "The MCP address is available again" if not back else (
                    "The MCP address and "
                    + ("a chat reference source" if len(back) == 1 else f"{len(back)} chat reference sources")
                    + " are available again"
                )
                back.insert(0, "The MCP address")
            else:
                title = f"{back[0]} is available again" if len(back) == 1 else (
                    f"{len(back)} chat reference sources are available again"
                )
            closing = (
                "No other problems are reported." if not remaining
                else "Still not working: " + " ".join(remaining)
            )
            await _announce(
                "mcp_source_recovered", title, [f"{name} is available again." for name in back], closing,
                email=email,
                # One source by its label in the bell; never a label in a subject.
                subject=None if len(back) > 1 or claims.index_recovered else (
                    "A chat reference source is available again"
                ),
            )
            summary["recovered"] = len(back)
            settled["recovered"] = True
            if not remaining:
                try:
                    await _settle_bell()
                except Exception:  # noqa: BLE001 - the recovery was announced; do not announce it twice
                    logger.warning("Could not mark the MCP health notifications read", exc_info=True)
        settled["recovered"] = True
    except Exception:  # noqa: BLE001 - an alert that cannot be sent must not fail the refresh
        logger.warning("Could not report MCP server health", exc_info=True)
        for kind, release in (("broken", claims.release_broken), ("recovered", claims.release_recovered)):
            if not settled[kind]:
                try:
                    await release(url)
                except Exception:  # noqa: BLE001
                    logger.warning("Could not give back the MCP %s claims", kind, exc_info=True)
    return summary


async def scheduled_check() -> dict:
    """What ``tasks.mcp.refresh_servers`` runs: re-read the servers, then report."""
    from app.models.system_config import SystemConfig

    config_doc = (await SystemConfig.get_config()).model_dump()
    if not mcp_registry.base_url(config_doc):
        return {"ok": True, "servers": 0, "skipped": "no MCP address"}
    # Writes records only. Which servers are switched on is the
    # administrator's setting; nothing here changes it.
    result = await mcp_registry.refresh(config_doc)
    if not result.get("ok"):
        logger.warning("Scheduled MCP refresh could not read the index: %s", result.get("error"))
    result["alerts"] = await report(config_doc, result)
    return result
