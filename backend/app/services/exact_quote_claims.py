"""Keep quotation marks reserved for text that appears in a source.

A source is anything the model was given this turn: the attached or read
documents, chat attachments, knowledge-base snippets, tool results, and the
user's own message. A verbatim quote from any of them keeps its quotation
marks; only text found in none of them is sent back and then unquoted.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic_ai import ModelRetry, RunContext

from app.services.answer_sources import (
    document_uuids,
    kb_evidence_texts,
    library_document_texts,
    non_document_sources,
)
from app.services.calculation_claims import (
    EXACT_QUOTE_RETRY_INSTRUCTION,
    _QUOTED_SPAN,
    _paraphrase_unsupported_quotes,
    _unsupported_exact_quotes,
)

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps


async def require_exact_quotations(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Retry one altered quote, then present it as paraphrase instead of verbatim text."""
    deps = ctx.deps
    if ctx.partial_output or deps is None or not _QUOTED_SPAN.search(output):
        return output
    uuids = document_uuids(deps)
    # Only a source-grounded turn (documents, chat attachments or KB snippets)
    # is checked; document-reading tool results then count as sources too. The
    # user's own message does not: a quote the user offers is what is checked.
    if not uuids and not any(kb_evidence_texts(deps)) and not getattr(deps, "attachment_texts", None):
        return output
    sources = [*(await library_document_texts(uuids)), *(text for text in non_document_sources(ctx) if text)]
    unsupported = _unsupported_exact_quotes(output, sources)
    if not unsupported:
        return output
    if not getattr(deps, "exact_quote_retry_used", False):
        deps.exact_quote_retry_used = True
        raise ModelRetry(EXACT_QUOTE_RETRY_INSTRUCTION)
    return _paraphrase_unsupported_quotes(output, sources)
