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


def _string_leaves(value: Any, out: list[str]) -> None:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped[:1] in "{[":
            try:
                parsed = json.loads(stripped)
            except ValueError:
                parsed = None
            if isinstance(parsed, (dict, list)):
                _string_leaves(parsed, out)
                return
        out.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            _string_leaves(item, out)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _string_leaves(item, out)


def tool_text_leaves(ctx: "RunContext[AgenticChatDeps]", tool_name: str | None = None) -> list[str]:
    """Every string a tool (or only *tool_name*) returned, unescaped.

    JSON dumps escape quotes, dashes and newlines, so a verbatim quote or a
    "Label: value" line would not match the dumped text.
    """
    out: list[str] = []
    for message in getattr(ctx, "messages", None) or []:
        for part in getattr(message, "parts", ()):
            if isinstance(part, ToolReturnPart) and (tool_name is None or part.tool_name == tool_name):
                _string_leaves(part.content, out)
    return out


def kb_evidence_texts(deps: Any) -> list[str]:
    """Knowledge-base snippets: pre-fetched ones and any agentic search results still held."""
    citations = [
        *(getattr(deps, "kb_evidence_citations", None) or []),
        *[
            citation
            for annotations in (getattr(deps, "citation_annotations", None) or {}).values()
            for citation in annotations
        ],
    ]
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
