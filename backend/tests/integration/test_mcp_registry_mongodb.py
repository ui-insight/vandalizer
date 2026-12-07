"""The MCP registry against MongoDB: refresh, what chat is offered, and the admin routes.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_mcp_registry_mongodb.py
"""

import os

import pytest
from fastapi import HTTPException

from app.models.audit_log import AdminAuditLog
from app.models.mcp_server import McpServer
from app.models.system_config import SystemConfig
from app.models.user import User
from app.routers import mcp_servers
from app.services import mcp_client, mcp_registry

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]

BASE = "https://mcp.example.edu/mcp"
INDEX = [
    {"name": "ecfr", "label": "eCFR", "description": "Federal regulations.", "institution": None,
     "mcp": "ecfr/mcp", "key": None, "tools": ["ecfr_search", "ecfr_get_regulation"]},
    {"name": "perdiem", "label": "GSA per diem", "mcp": "perdiem/mcp",
     "key": {"required": True, "hint": "Paste your key."}, "tools": ["gsa_perdiem_rates"]},
    {"name": "bls", "label": "BLS", "mcp": "bls/mcp", "key": {"required": False, "hint": "Optional."}, "tools": ["bls_series"]},
    {"name": "general", "label": "General", "mcp": "general/mcp", "key": None, "tools": ["web_search", "fetch_document"]},
]
TOOLS = {
    "ecfr/mcp": [{"name": "ecfr_search", "description": "Search.", "input_schema": {"type": "object"}, "read_only": True}],
    "bls/mcp": [{"name": "bls_series", "description": "Series.", "input_schema": {"type": "object"}, "read_only": True}],
    "general/mcp": [
        {"name": "web_search", "description": "Search.", "input_schema": {"type": "object"}, "read_only": True},
        {"name": "fetch_document", "description": "Fetch.", "input_schema": {"type": "object"}, "read_only": True},
    ],
}


@pytest.fixture
def mcp_host(monkeypatch):
    """A fake MCP host; set ``state["index"]`` / ``state["down"]`` to change what it answers."""
    state = {"index": INDEX, "down": set(), "listed": []}

    async def fetch_index(base_url, *, allowed_hosts=None):
        if state["index"] is None:
            raise mcp_client.McpError("Could not reach the MCP server: ConnectError")
        return state["index"]

    async def list_tools(url, *, allowed_hosts=None):
        path = url.removeprefix(BASE + "/")
        state["listed"].append(path)
        if path in state["down"]:
            raise mcp_client.McpError("The MCP server answered HTTP 502.")
        return TOOLS[path]

    monkeypatch.setattr(mcp_client, "fetch_index", fetch_index)
    monkeypatch.setattr(mcp_client, "list_tools", list_tools)
    monkeypatch.setattr(mcp_servers, "validate_outbound_url", lambda url, allowed_hosts=None: url)
    return state


def _config(*enabled):
    return {"mcp_config": {"base_url": BASE, "enabled": list(enabled)}}


async def test_refresh_records_the_index_and_lists_only_enabled_keyless_servers(mongo_client, mcp_host):
    config = _config("ecfr", "perdiem", "bls", "not-in-index")
    assert await mcp_registry.refresh(config) == {"ok": True, "servers": 4}
    # perdiem needs a personal key, so its tools were never asked for.
    assert sorted(mcp_host["listed"]) == ["bls/mcp", "ecfr/mcp"]
    servers = {s.name: s for s in await McpServer.find_all().to_list()}
    assert servers["ecfr"].status == "ok" and servers["ecfr"].tools == TOOLS["ecfr/mcp"]
    assert (servers["perdiem"].key_required, servers["bls"].key_required, servers["ecfr"].key_required) == (True, False, None)
    assert servers["general"].status == "unknown" and servers["general"].index_tools == ["web_search", "fetch_document"]
    assert [s.name for s in await mcp_registry.offered(config)] == ["bls", "ecfr"]
    # Switching a server off withholds it at once, without another refresh.
    assert [s.name for s in await mcp_registry.offered(_config("bls"))] == ["bls"]
    assert await mcp_registry.offered({"mcp_config": {"enabled": ["ecfr"]}}) == []


async def test_a_server_that_fails_is_withheld_and_recovers_on_the_next_refresh(mongo_client, mcp_host):
    config = _config("ecfr", "bls")
    mcp_host["down"] = {"ecfr/mcp"}
    await mcp_registry.refresh(config)
    ecfr = await McpServer.find_one({"name": "ecfr"})
    assert (ecfr.status, ecfr.consecutive_failures, ecfr.last_error) == ("down", 1, "The MCP server answered HTTP 502.")
    assert [s.name for s in await mcp_registry.offered(config)] == ["bls"]
    mcp_host["down"] = set()
    await mcp_registry.refresh(config)
    ecfr = await McpServer.find_one({"name": "ecfr"})
    assert (ecfr.status, ecfr.consecutive_failures, ecfr.last_error) == ("ok", 0, None)
    assert [s.name for s in await mcp_registry.offered(config)] == ["bls", "ecfr"]


async def test_an_unreadable_index_leaves_the_records_and_a_dropped_server_is_withheld(mongo_client, mcp_host):
    config = _config("ecfr", "bls")
    await mcp_registry.refresh(config)
    mcp_host["index"] = None
    assert await mcp_registry.refresh(config) == {"ok": False, "error": "Could not reach the MCP server: ConnectError"}
    assert [s.name for s in await mcp_registry.offered(config)] == ["bls", "ecfr"]
    mcp_host["index"] = [entry for entry in INDEX if entry["name"] != "bls"]
    await mcp_registry.refresh(config)
    assert [s.name for s in await mcp_registry.offered(config)] == ["ecfr"]
    assert (await McpServer.find_one({"name": "bls"})).listed is False
    assert await mcp_registry.refresh({}) == {"ok": False, "error": "No MCP address is set."}


async def test_admin_saves_settings_refreshes_and_sees_what_chat_gets(mongo_client, mcp_host):
    admin = User(user_id="admin", is_admin=True)
    page = await mcp_servers.update_mcp_servers(
        mcp_servers.McpSettings(base_url=f" {BASE} ", enabled=["general", "ecfr", "perdiem", " "]), admin,
    )
    assert page["base_url"] == BASE and page["refresh"] == {"ok": True, "servers": 4}
    rows = {row["name"]: row for row in page["servers"]}
    assert rows["ecfr"]["enabled"] and rows["ecfr"]["tools"] == ["ecfr_search"] and rows["ecfr"]["status"] == "ok"
    # Vandalizer's own web_search wins; the server's other tool is offered.
    assert rows["general"]["tools"] == ["fetch_document"] and rows["general"]["withheld_tools"] == ["web_search"]
    assert rows["perdiem"]["unavailable_reason"] == mcp_registry.NEEDS_KEY and rows["perdiem"]["tools"] == ["gsa_perdiem_rates"]
    assert not rows["bls"]["enabled"] and rows["bls"]["tools"] == ["bls_series"]
    assert (await SystemConfig.get_config()).mcp_config == {"base_url": BASE, "enabled": ["ecfr", "general", "perdiem"]}
    audit = await AdminAuditLog.find({"action": "update_mcp_servers"}).to_list()
    assert len(audit) == 1 and audit[0].payload["after"]["enabled"] == ["ecfr", "general", "perdiem"]

    # Saving the same settings again is not a second audit entry.
    await mcp_servers.update_mcp_servers(mcp_servers.McpSettings(enabled=["ecfr", "general", "perdiem"]), admin)
    assert await AdminAuditLog.find({"action": "update_mcp_servers"}).count() == 1

    staff = User(user_id="staff", is_staff=True)
    assert (await mcp_servers.get_mcp_servers(staff))["base_url"] == BASE
    assert (await mcp_servers.refresh_mcp_servers(staff))["refresh"]["ok"] is True
    with pytest.raises(HTTPException) as denied:
        await mcp_servers.update_mcp_servers(mcp_servers.McpSettings(enabled=[]), staff)
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as denied:
        await mcp_servers.get_mcp_servers(User(user_id="member"))
    assert denied.value.status_code == 403


async def test_a_blocked_address_is_refused_and_nothing_is_saved(mongo_client):
    with pytest.raises(HTTPException) as refused:
        await mcp_servers.update_mcp_servers(
            mcp_servers.McpSettings(base_url="http://127.0.0.1:8000/"), User(user_id="admin", is_admin=True),
        )
    assert refused.value.status_code == 400 and "MCP address" in refused.value.detail
    assert (await SystemConfig.get_config()).mcp_config == {}
