"""The texts a chat reply may legitimately draw on, for output validators.

A reply check that asks "does this appear in the sources?" must look at every
source the model was given, not only the attached documents' raw text. A quote
from a knowledge-base snippet, a day count the user stated, or a figure from a
tool result is supported even though no attachment contains it.
"""
from __future__ import annotations

import functools
import inspect
import json
from collections.abc import Callable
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


# Tools whose results are source text: a document's own words, a knowledge
# base or document search passage, a fetched web page. Other tools return
# what the app or a model wrote (a workflow's summary, extraction values), so
# a quote or rule that only they contain proves nothing about the sources.
DOCUMENT_TOOLS = frozenset({"get_document_text", "search_documents", "search_knowledge_base", "fetch_url", "web_search"})


def tool_text_leaves(
    ctx: "RunContext[AgenticChatDeps]", tool_name: str | frozenset[str] | None = None, *, this_turn: bool = False,
) -> list[str]:
    """Every string a tool (or only *tool_name*, one or a set) returned, unescaped.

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
            if isinstance(part, ToolReturnPart) and (
                tool_name is None
                or (part.tool_name == tool_name if isinstance(tool_name, str) else part.tool_name in tool_name)
            ):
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


def document_tool_texts(ctx: "RunContext[AgenticChatDeps]") -> list[str]:
    """What the document-reading tools returned (DOCUMENT_TOOLS), on any turn."""
    return tool_text_leaves(ctx, DOCUMENT_TOOLS)


def non_document_sources(ctx: "RunContext[AgenticChatDeps]") -> list[str]:
    """Sources available without a database read: attachments, KB passages and
    document-reading tool results. The user's own message is not one: a quote
    or a day count the user offers is what the reply should check, not proof."""
    deps = getattr(ctx, "deps", None)
    return [
        *(getattr(deps, "attachment_texts", None) or []),
        *kb_evidence_texts(deps),
        *document_tool_texts(ctx),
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


def retry_budget_spent(ctx: Any) -> bool:
    """Whether sending the reply back now would leave no attempt in reserve.

    A turn has CHAT_OUTPUT_RETRIES output retries shared by every validator;
    one more than that fails the turn (UnexpectedModelBehavior). The last one
    is kept back, so a turn always ends in an answer.
    """
    retry, max_retries = getattr(ctx, "retry", 0), getattr(ctx, "max_retries", None)
    return isinstance(retry, int) and isinstance(max_retries, int) and retry >= max_retries - 1


def within_retry_budget(validator: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap an output validator so it never sends a reply back past the budget.

    With the budget spent (retry_budget_spent), a ModelRetry it raises is
    dropped and the reply is kept as the validator received it.
    """
    from pydantic_ai import ModelRetry

    if inspect.iscoroutinefunction(validator):
        @functools.wraps(validator)
        async def guarded_async(ctx: Any, output: Any) -> Any:
            try:
                return await validator(ctx, output)
            except ModelRetry:
                if retry_budget_spent(ctx):
                    return output
                raise
        return guarded_async

    @functools.wraps(validator)
    def guarded(ctx: Any, output: Any) -> Any:
        try:
            return validator(ctx, output)
        except ModelRetry:
            if retry_budget_spent(ctx):
                return output
            raise
    return guarded


def retry_once(ctx: "RunContext[AgenticChatDeps]", flag: str, instruction: str) -> None:
    """Send the reply back once, under *flag*, with *instruction*; never edit it.

    A check that matches the reply's wording can be wrong, so it asks the model
    to revise rather than changing the text itself. It asks at most once per
    turn, and never once the retry budget is spent (retry_budget_spent): the
    reply is then kept as written instead of failing the turn.
    """
    from pydantic_ai import ModelRetry

    deps = ctx.deps
    if ctx.partial_output or deps is None or getattr(deps, flag, False):
        return
    if retry_budget_spent(ctx):
        return
    setattr(deps, flag, True)
    raise ModelRetry(instruction)
