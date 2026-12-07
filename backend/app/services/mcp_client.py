"""A small MCP client: the index, tools/list and tools/call over HTTP.

The servers this talks to (ui-insight/ai4ra-mcp) are mounted stateless and
answer JSON-RPC 2.0 over POST, so one request is one call and no session is
kept. A server that answers the same call as a one-message event stream is
read too. Every address is checked against the outbound URL policy first, and
redirects are not followed: the MCP address is admin configuration, and a
redirect must not carry a call somewhere the policy never saw.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urljoin

import httpx

from app.utils.url_validation import validate_outbound_url

INDEX_TIMEOUT_S = 10.0
LIST_TIMEOUT_S = 10.0
CALL_TIMEOUT_S = 45.0

_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
    "User-Agent": "Vandalizer-Chat/1.0 (+research-admin agent)",
}


class McpError(Exception):
    """The MCP host could not be reached or did not answer as MCP."""


def index_url(base_url: str) -> str:
    """The index address: the base with exactly one trailing slash, so the
    index's relative paths resolve under whatever prefix a proxy mounts."""
    return base_url.strip().rstrip("/") + "/"


def server_url(base_url: str, mcp_path: str) -> str:
    return urljoin(index_url(base_url), mcp_path.lstrip("/"))


def _checked(url: str, allowed_hosts: frozenset[str] | None) -> str:
    try:
        return validate_outbound_url(url, allowed_hosts=allowed_hosts)
    except ValueError as e:
        raise McpError(f"MCP address rejected: {e}") from e


def _decode(response: httpx.Response) -> Any:
    """The JSON body, or the last JSON ``data:`` message of an event stream."""
    if "text/event-stream" in (response.headers.get("content-type") or "").lower():
        message = None
        for line in response.text.splitlines():
            if line.startswith("data:"):
                try:
                    message = json.loads(line[5:].strip())
                except ValueError:
                    continue
        if message is None:
            raise McpError("The MCP server sent an event stream with no message in it.")
        return message
    try:
        return response.json()
    except ValueError as e:
        raise McpError("The MCP server did not answer with JSON.") from e


async def _send(
    method: str, url: str, *, timeout: float, allowed_hosts: frozenset[str] | None, body: dict | None = None,
) -> Any:
    _checked(url, allowed_hosts)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers=_HEADERS) as client:
            response = await client.request(method, url, json=body)
    except httpx.TimeoutException as e:
        raise McpError(f"Timed out after {int(timeout)}s.") from e
    except httpx.HTTPError as e:
        raise McpError(f"Could not reach the MCP server: {e.__class__.__name__}: {e}") from e
    if response.is_redirect:
        raise McpError(f"The MCP address redirects (HTTP {response.status_code}); set the final address instead.")
    if response.status_code >= 400:
        raise McpError(f"The MCP server answered HTTP {response.status_code}.")
    return _decode(response)


async def _rpc(
    url: str, method: str, params: dict | None, *, timeout: float, allowed_hosts: frozenset[str] | None,
) -> dict:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    message = await _send("POST", url, timeout=timeout, allowed_hosts=allowed_hosts, body=body)
    if not isinstance(message, dict):
        raise McpError("The MCP server's answer was not a JSON-RPC message.")
    if message.get("error"):
        error = message["error"]
        detail = error.get("message") if isinstance(error, dict) else error
        raise McpError(f"The MCP server refused {method}: {detail}")
    result = message.get("result")
    if not isinstance(result, dict):
        raise McpError(f"The MCP server's answer to {method} had no result.")
    return result


async def fetch_index(base_url: str, *, allowed_hosts: frozenset[str] | None = None) -> list[dict]:
    """The servers the index lists; entries without a name or MCP path are dropped."""
    payload = await _send("GET", index_url(base_url), timeout=INDEX_TIMEOUT_S, allowed_hosts=allowed_hosts)
    servers = payload.get("servers") if isinstance(payload, dict) else None
    if not isinstance(servers, list):
        raise McpError("That address did not answer with an MCP index (no \"servers\" list).")
    return [
        s for s in servers
        if isinstance(s, dict) and isinstance(s.get("name"), str) and s["name"] and isinstance(s.get("mcp"), str)
    ]


async def list_tools(url: str, *, allowed_hosts: frozenset[str] | None = None) -> list[dict]:
    """The server's tools as ``{"name", "description", "input_schema", "read_only"}``.

    ``read_only`` is true only when the server says so (``readOnlyHint``); a
    tool with no annotation is treated as one that may write.
    """
    result = await _rpc(url, "tools/list", None, timeout=LIST_TIMEOUT_S, allowed_hosts=allowed_hosts)
    tools = []
    for tool in result.get("tools") or []:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not tool["name"]:
            continue
        schema = tool.get("inputSchema")
        annotations = tool.get("annotations")
        read_only = isinstance(annotations, dict) and annotations.get("readOnlyHint") is True
        tools.append({
            "name": tool["name"],
            "description": str(tool.get("description") or ""),
            "input_schema": schema if isinstance(schema, dict) else {"type": "object", "properties": {}},
            "read_only": read_only,
        })
    return tools


async def call_tool(
    url: str, name: str, arguments: dict, *,
    allowed_hosts: frozenset[str] | None = None, timeout: float = CALL_TIMEOUT_S,
) -> tuple[str, bool]:
    """Call one tool. Returns its text content and whether the server marked it an error."""
    result = await _rpc(
        url, "tools/call", {"name": name, "arguments": arguments}, timeout=timeout, allowed_hosts=allowed_hosts,
    )
    texts = [
        block["text"] for block in result.get("content") or []
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
    ]
    return "\n".join(texts), bool(result.get("isError"))
