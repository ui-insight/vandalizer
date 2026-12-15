"""The texts a chat reply may legitimately draw on, for output validators.

A reply check that asks "does this appear in the sources?" must look at every
source the model was given, not only the attached documents' raw text. A quote
from a knowledge-base snippet, a day count the user stated, or a figure from a
tool result is supported even though no attachment contains it.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from pydantic_ai.messages import ModelRequest, ToolReturnPart, UserPromptPart

if TYPE_CHECKING:
    from pydantic_ai import RunContext

    from app.services.chat_deps import AgenticChatDeps

MAX_DOCUMENTS = 20


def _parsed_json(value: str) -> Any:
    stripped = value.strip()
    if stripped[:1] not in "{[":
        return None
    try:
        parsed = json.loads(stripped)
    except ValueError:
        return None
    return parsed if isinstance(parsed, (dict, list)) else None


def _string_leaves(value: Any, out: list[str]) -> None:
    """Flatten a tool result into readable lines.

    A dict item becomes ``"key: value"`` so its label survives (a budget
    ``{"Equipment": "$45,000"}`` reads "Equipment: $45,000"); a JSON string is
    parsed and flattened the same way.
    """
    if isinstance(value, str):
        parsed = _parsed_json(value)
        if parsed is not None:
            _string_leaves(parsed, out)
        else:
            out.append(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and _parsed_json(item) is None:
                out.append(f"{key}: {item}")
            elif isinstance(item, (int, float, bool)) or item is None:
                out.append(f"{key}: {item}")
            else:
                _string_leaves(item, out)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _string_leaves(item, out)
    elif isinstance(value, (int, float)):
        out.append(str(value))


def tool_text_leaves(
    ctx: "RunContext[AgenticChatDeps]", tool_name: str | None = None, *, this_turn: bool = False,
) -> list[str]:
    """Every string a tool (or only *tool_name*) returned, unescaped.

    JSON dumps escape quotes, dashes and newlines, so a verbatim quote or a
    "Label: value" line would not match the dumped text. With *this_turn*, only
    results after the user's latest message count, not an earlier turn's run.
    """
    messages = list(getattr(ctx, "messages", None) or [])
    if this_turn:
        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if isinstance(message, ModelRequest) and any(isinstance(p, UserPromptPart) for p in message.parts):
                messages = messages[index + 1:]
                break
    out: list[str] = []
    for message in messages:
        for part in getattr(message, "parts", ()):
            if isinstance(part, ToolReturnPart) and (tool_name is None or part.tool_name == tool_name):
                _string_leaves(part.content, out)
    return out


def streamed_and_pending_citations(deps: Any) -> list[dict]:
    """Agentic KB search citations: those the streaming loop already emitted
    (``streamed_kb_citations``; it pops ``citation_annotations`` as it streams)
    and any not yet emitted."""
    return [
        *(getattr(deps, "streamed_kb_citations", None) or []),
        *[
            citation
            for annotations in (getattr(deps, "citation_annotations", None) or {}).values()
            for citation in annotations
        ],
    ]


def kb_citations(deps: Any) -> list[dict]:
    """Every KB citation of this turn: pre-fetched snippets and agentic search results."""
    return [*(getattr(deps, "kb_evidence_citations", None) or []), *streamed_and_pending_citations(deps)]


def kb_evidence_texts(deps: Any) -> list[str]:
    """Knowledge-base snippet texts: pre-fetched ones and agentic search results."""
    citations = kb_citations(deps)
    return [
        citation.get("evidence_text") or citation.get("content_preview") or ""
        for citation in citations
        if isinstance(citation, dict)
    ]


def turn_prompt_texts(ctx: "RunContext[AgenticChatDeps]") -> list[str]:
    """The user prompt parts the model received (attached documents ride on them)."""
    out: list[str] = []
    for message in getattr(ctx, "messages", None) or []:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            if not isinstance(part, UserPromptPart):
                continue
            content = part.content
            if isinstance(content, str):
                out.append(content)
            else:
                out.extend(item for item in content if isinstance(item, str))
    return out


def non_document_sources(ctx: "RunContext[AgenticChatDeps]") -> list[str]:
    """Sources available without a database read: user message, attachments, KB, tools."""
    deps = getattr(ctx, "deps", None)
    return [
        getattr(deps, "user_message", "") or "",
        *(getattr(deps, "attachment_texts", None) or []),
        *kb_evidence_texts(deps),
        *tool_text_leaves(ctx),
    ]


def document_uuids(deps: Any) -> list[str]:
    return list(dict.fromkeys([
        *(getattr(deps, "context_document_uuids", None) or []),
        *(getattr(deps, "documents_read", None) or []),
    ]))


async def library_document_texts(uuids: list[str]) -> list[str]:
    if not uuids:
        return []
    from app.models.document import SmartDocument

    docs = await SmartDocument.find({"uuid": {"$in": uuids[:MAX_DOCUMENTS]}}).to_list()
    return [doc.raw_text or "" for doc in docs]


def retry_once(ctx: "RunContext[AgenticChatDeps]", flag: str, instruction: str) -> None:
    """Send the reply back once, under *flag*, with *instruction*; never edit it.

    A check that matches the reply's wording can be wrong, so it asks the model
    to revise rather than changing the text itself. It asks at most once per
    turn, and never with the turn's last output retry: the reply is then kept
    as written instead of failing the turn.
    """
    from pydantic_ai import ModelRetry

    deps = ctx.deps
    if ctx.partial_output or deps is None or getattr(deps, flag, False):
        return
    retry, max_retries = getattr(ctx, "retry", 0), getattr(ctx, "max_retries", None)
    if isinstance(retry, int) and isinstance(max_retries, int) and retry >= max_retries:
        return
    setattr(deps, flag, True)
    raise ModelRetry(instruction)
