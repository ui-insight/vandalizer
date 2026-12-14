"""A later model revision cannot smuggle altered text back inside quotation marks."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic_ai import ModelRetry

from app.services.exact_quote_claims import require_exact_quotations


@pytest.mark.asyncio
async def test_independent_quote_validator_retries_then_removes_false_delimiters():
    altered = 'Draft total is "$200,000 [proposal.pdf, p. 2]. Limit is maximum direct-cost request is $180,000"'
    deps = SimpleNamespace(
        context_document_uuids=["proposal", "notice"],
        documents_read=[],
        exact_quote_retry_used=False,
    )
    ctx = SimpleNamespace(partial_output=False, deps=deps)
    documents = [
        "Direct-cost total: $200,000",
        "The maximum direct-cost request is $180,000",
    ]
    with patch("app.models.document.SmartDocument") as MockDoc:
        MockDoc.find.return_value.to_list = AsyncMock(return_value=[
            SimpleNamespace(raw_text=text) for text in documents
        ])
        with pytest.raises(ModelRetry, match="does not appear verbatim"):
            await require_exact_quotations(ctx, altered)
        cleaned = await require_exact_quotations(ctx, altered)
    assert '"$200,000 [proposal.pdf' not in cleaned
    assert "Draft total is $200,000 [proposal.pdf, p. 2]. Limit is maximum direct-cost request is $180,000" in cleaned
