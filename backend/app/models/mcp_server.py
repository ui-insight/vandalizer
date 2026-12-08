"""What Vandalizer last learned about each MCP server its deployment points at."""

import datetime
from typing import Optional

from beanie import Document
from pymongo import IndexModel


class McpServer(Document):
    """One server from the MCP index, as last read.

    Chat decides what to offer from these records, never from the network: a
    slow or broken MCP host must not delay a turn before any tool is called.
    ``mcp_registry.refresh`` writes them.
    """

    name: str  # the index's name, e.g. "ecfr"; unique
    # The MCP address this record was read from. A record from another
    # address is never offered to chat (mcp_registry.offered).
    base_url: str = ""
    label: str = ""
    description: str = ""
    institution: Optional[str] = None
    # Its place in the index, which lists servers in the order a picker shows them.
    position: int = 0
    # Relative to the index address, e.g. "ecfr/mcp".
    mcp_path: str = ""
    # None: the server takes no key. True: every call needs the person's own
    # key. False: a key is optional and only raises a quota.
    key_required: Optional[bool] = None
    # Tool names from the index, for a server whose tools were never listed.
    index_tools: list[str] = []
    # From tools/list: {"name", "description", "input_schema", "read_only"}.
    tools: list[dict] = []
    # How many more tools the server listed than are kept (the first
    # ``mcp_registry.MAX_TOOLS_PER_SERVER``); chat never sees those.
    tools_unread: int = 0
    # False once a refresh no longer finds the server in the index.
    listed: bool = True

    # "unknown" until its tools are listed, then "ok" or "down".
    status: str = "unknown"
    last_checked_at: Optional[datetime.datetime] = None
    last_ok_at: Optional[datetime.datetime] = None
    last_error: Optional[str] = None
    consecutive_failures: int = 0
    # The problem administrators were last told about ("down", "unlisted",
    # "needs_key"), or None: mcp_health announces a change once.
    alerted_problem: Optional[str] = None
    # Good checks in a row since that problem ended; the recovery is
    # announced at mcp_health.RECOVERY_CHECKS.
    alert_ok_checks: int = 0

    class Settings:
        name = "mcp_server"
        indexes = [IndexModel("name", unique=True)]
