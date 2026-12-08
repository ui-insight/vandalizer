"""A small MCP client: the index, tools/list and tools/call over HTTP.

The servers this talks to (ui-insight/ai4ra-mcp) are mounted stateless and
answer JSON-RPC 2.0 over POST, so one request is one call and no session is
kept. A server that answers the same call as a one-message event stream is
read too.

Nothing the other end sends is trusted. Every address is checked against the
outbound URL policy, redirects are not followed, the connection goes to an address that
passed that check (the name is not resolved a second time), a server's
address must sit under the index it came from, a response is read up to a size limit, and
whatever goes wrong (transport, encoding, an answer of the wrong shape) is
raised as ``McpError`` and nothing else.
"""

from __future__ import annotations

import asyncio
import json
import re
import urllib.request
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.utils.url_validation import validated_addresses

INDEX_TIMEOUT_S = 10.0
LIST_TIMEOUT_S = 10.0
CALL_TIMEOUT_S = 45.0

# What one answer may hold. A tool result is cut far below this before chat
# reads it; the limit is on what the process will buffer at all.
MAX_RESPONSE_BYTES = 4_000_000
_MAX_LIST_PAGES = 10
# A name that resolves to several addresses: how many are tried, and how long
# one that does not answer may hold up the next.
_MAX_ADDRESSES = 3
_CONNECT_TIMEOUT_S = 5.0

# Where one attempt connects: the URL, the headers and TLS name that go with
# it, and whether it goes straight to a checked address (not through a proxy).
_Target = tuple[str, dict[str, str], dict[str, str], bool]

_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
    "User-Agent": "Vandalizer-Chat/1.0 (+research-admin agent)",
}

# A server's address inside the index: plain path segments, nothing else.
_RELATIVE_PATH = re.compile(r"^[A-Za-z0-9._~-]+(/[A-Za-z0-9._~-]+)*$")


class McpError(Exception):
    """The MCP host could not be reached or did not answer as MCP."""


def index_url(base_url: str) -> str:
    """The index address: the base with exactly one trailing slash, so the
    index's relative paths resolve under whatever prefix a proxy mounts."""
    return base_url.strip().rstrip("/") + "/"


def is_relative_path(mcp_path: object) -> bool:
    """True for a path that can only resolve under the index: ``ecfr/mcp``.

    An absolute URL, a leading slash, ``..``, a query or anything else that
    could carry a call to another host or another part of this one is not.
    """
    return (
        isinstance(mcp_path, str)
        and len(mcp_path) <= 200
        and bool(_RELATIVE_PATH.fullmatch(mcp_path))
        and not any(segment in (".", "..") for segment in mcp_path.split("/"))
    )


def server_url(base_url: str, mcp_path: str) -> str:
    """A server's address under the index. Raises ``McpError`` for a path
    that is not plainly relative, so a stored record can never point a call
    anywhere but the configured host."""
    if not is_relative_path(mcp_path):
        raise McpError("The MCP index gave this server an address outside the index.")
    return index_url(base_url) + mcp_path


def _resolve(url: str, allowed_hosts: frozenset[str] | None) -> list[str]:
    return validated_addresses(url, allowed_hosts)


def _through_proxy(scheme: str, hostname: str) -> bool:
    """The deployment's environment sends this request through a proxy."""
    proxies = urllib.request.getproxies()
    if not (proxies.get(scheme) or proxies.get("all")):
        return False
    try:
        return not urllib.request.proxy_bypass(hostname)
    except Exception:  # noqa: BLE001 - an unreadable bypass list means the proxy applies
        return True


async def _pinned(url: str, allowed_hosts: frozenset[str] | None) -> list[_Target]:
    """Where to connect for *url*, in the order to try, and the headers and
    TLS name that go with each.

    Behind an egress proxy the request is sent by name, as the proxy
    expects (it resolves the name, applies its own rules by name, and a TLS
    tunnel is verified against it); the outbound policy has still passed.

    The name is resolved and checked against the outbound policy once, and
    the request is sent to an address from that check: resolving again at
    connect time would let the name be re-pointed at a blocked address in
    between. The ``Host`` header and the TLS server name stay the original
    host, so routing and certificate checks are unchanged. Every address
    returned passed the check, so trying the next when one does not accept
    a connection stays inside it.
    """
    try:
        # Resolves the name, so off the event loop.
        addresses = await asyncio.to_thread(_resolve, url, allowed_hosts)
    except ValueError as e:
        raise McpError(f"MCP address rejected: {e}") from e
    parts = urlsplit(url)
    if not addresses or not parts.hostname:
        raise McpError("MCP address rejected: it did not resolve to an address.")
    if _through_proxy(parts.scheme, parts.hostname):
        return [(url, {}, {}, False)]
    port = f":{parts.port}" if parts.port else ""
    try:
        name = parts.hostname.encode("idna").decode("ascii")
    except UnicodeError:
        name = parts.hostname
    extensions = {"sni_hostname": name} if parts.scheme == "https" else {}
    # An IPv6 literal keeps its brackets in Host.
    headers = {"Host": (f"[{name}]" if ":" in name else name) + port}
    targets: list[_Target] = []
    for address in dict.fromkeys(addresses):
        literal = f"[{address}]" if ":" in address else address
        connect = urlunsplit((parts.scheme, literal + port, parts.path, parts.query, ""))
        targets.append((connect, headers, extensions, True))
    return targets[:_MAX_ADDRESSES]


def _decode(body: bytes, content_type: str) -> Any:
    """The JSON body, or the last JSON ``data:`` message of an event stream."""
    text = body.decode("utf-8", "replace")
    if "text/event-stream" in content_type.lower():
        messages = []
        for line in text.splitlines():
            if line.startswith("data:"):
                try:
                    messages.append(json.loads(line[5:].strip()))
                except ValueError:
                    continue
        if not messages:
            raise McpError("The MCP server sent an event stream with no message in it.")
        # The answer to this request (id 1) if the stream also carried
        # notifications; otherwise the last message.
        answers = [m for m in messages if isinstance(m, dict) and m.get("id") == 1 and ("result" in m or "error" in m)]
        return (answers or messages)[-1]
    try:
        return json.loads(text)
    except ValueError as e:
        raise McpError("The MCP server did not answer with JSON.") from e


async def _exchange(
    method: str, connect: str, content: bytes | None, headers: dict[str, str], extensions: dict[str, str],
    *, timeout: float, connect_timeout: float, direct: bool,
) -> tuple[bytes, str]:
    """One request and its answer, read up to the size limit."""
    # A pinned request must not be handed to a proxy as a bare address.
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(timeout, connect=connect_timeout), follow_redirects=False, headers=_HEADERS, trust_env=not direct,
    ) as client:
        async with client.stream(method, connect, content=content, headers=headers, extensions=extensions) as response:
            if response.is_redirect:
                raise McpError(
                    f"The MCP address redirects (HTTP {response.status_code}); set the final address instead."
                )
            if response.status_code >= 400:
                raise McpError(f"The MCP server answered HTTP {response.status_code}.")
            received = bytearray()
            async for chunk in response.aiter_bytes():
                received += chunk
                if len(received) > MAX_RESPONSE_BYTES:
                    raise McpError("The MCP server's answer was too large to read.")
            return bytes(received), response.headers.get("content-type") or ""


async def _send(
    method: str, url: str, *, timeout: float, allowed_hosts: frozenset[str] | None, body: dict | None = None,
) -> Any:
    try:
        content = None if body is None else json.dumps(body, allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError) as e:
        raise McpError(f"The request could not be sent as JSON: {e}") from e

    async def exchange() -> tuple[bytes, str]:
        # Resolving the name is part of the exchange and under its limit.
        targets = await _pinned(url, allowed_hosts)
        # An address that accepts no connection has been sent nothing, so
        # the next one is tried; any other failure is the answer.
        for connect, headers, extensions, direct in targets[:-1]:
            try:
                return await _exchange(
                    method, connect, content, headers, extensions,
                    timeout=timeout, connect_timeout=min(timeout, _CONNECT_TIMEOUT_S), direct=direct,
                )
            except (httpx.ConnectError, httpx.ConnectTimeout):
                continue
        connect, headers, extensions, direct = targets[-1]
        return await _exchange(
            method, connect, content, headers, extensions, timeout=timeout, connect_timeout=timeout, direct=direct,
        )

    try:
        # The limit is on the whole exchange, every address included:
        # httpx's own applies to each read, so a server sending a byte at a
        # time would never trip it.
        received, content_type = await asyncio.wait_for(exchange(), timeout)
        return _decode(received, content_type)
    except McpError:
        raise
    except (httpx.TimeoutException, TimeoutError) as e:
        raise McpError(f"Timed out after {int(timeout)}s.") from e
    except RecursionError as e:
        raise McpError("The MCP server's answer was nested too deeply to read.") from e
    except Exception as e:  # noqa: BLE001 - every failure to talk to the host is one kind of error
        raise McpError(f"Could not reach the MCP server: {e.__class__.__name__}: {e}") from e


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
        raise McpError(f"The MCP server refused {method}: {str(detail)[:300]}")
    result = message.get("result")
    if not isinstance(result, dict):
        raise McpError(f"The MCP server's answer to {method} had no result.")
    return result


async def fetch_index(base_url: str, *, allowed_hosts: frozenset[str] | None = None) -> list[dict]:
    """The servers the index lists, as it gave them; entries that are not
    objects with a name are dropped. The caller decides what to trust."""
    payload = await _send("GET", index_url(base_url), timeout=INDEX_TIMEOUT_S, allowed_hosts=allowed_hosts)
    servers = payload.get("servers") if isinstance(payload, dict) else None
    if not isinstance(servers, list):
        raise McpError("That address did not answer with an MCP index (no \"servers\" list).")
    return [s for s in servers if isinstance(s, dict) and isinstance(s.get("name"), str) and s["name"]]


async def list_tools(url: str, *, allowed_hosts: frozenset[str] | None = None) -> list[dict]:
    """The server's tools as ``{"name", "description", "input_schema", "read_only"}``.

    ``read_only`` is true only when the server says so (``readOnlyHint``); a
    tool with no annotation is treated as one that may write. ``input_schema``
    is whatever the server sent, or None: the caller decides what is usable.
    """
    tools: list[dict] = []
    cursor: str | None = None
    for _ in range(_MAX_LIST_PAGES):
        result = await _rpc(
            url, "tools/list", {"cursor": cursor} if cursor else None,
            timeout=LIST_TIMEOUT_S, allowed_hosts=allowed_hosts,
        )
        listed = result.get("tools")
        if not isinstance(listed, list):
            raise McpError("The MCP server's tool list was not a list.")
        for tool in listed:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not tool["name"]:
                continue
            annotations = tool.get("annotations")
            tools.append({
                "name": tool["name"],
                "description": tool.get("description") if isinstance(tool.get("description"), str) else "",
                "input_schema": tool.get("inputSchema"),
                "read_only": isinstance(annotations, dict) and annotations.get("readOnlyHint") is True,
            })
        cursor = result.get("nextCursor") if isinstance(result.get("nextCursor"), str) else None
        if not cursor:
            break
    return tools


async def call_tool(
    url: str, name: str, arguments: dict, *,
    allowed_hosts: frozenset[str] | None = None, timeout: float = CALL_TIMEOUT_S,
) -> tuple[str, bool]:
    """Call one tool. Returns its text content and whether the server marked it an error."""
    result = await _rpc(
        url, "tools/call", {"name": name, "arguments": arguments}, timeout=timeout, allowed_hosts=allowed_hosts,
    )
    content = result.get("content")
    texts = [
        block["text"] for block in (content if isinstance(content, list) else [])
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
    ]
    if not texts and result.get("structuredContent") is not None:
        try:
            texts = [json.dumps(result["structuredContent"], ensure_ascii=False, default=str)]
        except (ValueError, TypeError, RecursionError):
            texts = []
    return "\n".join(texts), bool(result.get("isError"))
