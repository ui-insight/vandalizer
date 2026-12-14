"""Keep quotation marks reserved for text that appears in the source documents."""
from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic_ai import ModelRetry, RunContext

from app.services.calculation_claims import (
    EXACT_QUOTE_RETRY_INSTRUCTION,
    MAX_DOCUMENTS,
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
    uuids = list(dict.fromkeys([
        *(getattr(deps, "context_document_uuids", None) or []),
        *(getattr(deps, "documents_read", None) or []),
    ]))
    if not uuids:
        return output
    from app.models.document import SmartDocument

    documents = [
        doc.raw_text or ""
        for doc in await SmartDocument.find({"uuid": {"$in": uuids[:MAX_DOCUMENTS]}}).to_list()
    ]
    unsupported = _unsupported_exact_quotes(output, documents)
    if not unsupported:
        return output
    if not getattr(deps, "exact_quote_retry_used", False):
        deps.exact_quote_retry_used = True
        raise ModelRetry(EXACT_QUOTE_RETRY_INSTRUCTION)
    return _paraphrase_unsupported_quotes(output, documents)
