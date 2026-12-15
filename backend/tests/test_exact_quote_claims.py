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


def _quote_ctx(**deps):
    base = dict(context_document_uuids=[], documents_read=[], exact_quote_retry_used=False)
    base.update(deps)
    return SimpleNamespace(partial_output=False, messages=deps.pop("messages", []), deps=SimpleNamespace(**base))


@pytest.mark.asyncio
async def test_kb_snippet_quote_keeps_its_quotation_marks():
    ctx = _quote_ctx(kb_evidence_citations=[{
        "evidence_text": "Applicants must submit a data management plan of no more than two pages.",
    }])
    reply = 'The guide says "Applicants must submit a data management plan of no more than two pages." [S1]'
    assert await require_exact_quotations(ctx, reply) == reply
    assert ctx.deps.exact_quote_retry_used is False


@pytest.mark.asyncio
async def test_a_kb_search_quote_keeps_its_quotation_marks():
    from pydantic_ai.messages import ModelResponse, ToolReturnPart

    ctx = _quote_ctx(context_document_uuids=["notice"])
    ctx.messages = [ModelResponse(parts=[ToolReturnPart(
        tool_name="search_knowledge_base", tool_call_id="kb-1",
        content=[{"content": "Cost sharing is not required — and voluntary cost sharing is not permitted."}],
    )])]
    reply = 'The policy says "Cost sharing is not required — and voluntary cost sharing is not permitted."'
    with patch("app.models.document.SmartDocument") as MockDoc:
        MockDoc.find.return_value.to_list = AsyncMock(return_value=[SimpleNamespace(raw_text="Unrelated notice text.")])
        assert await require_exact_quotations(ctx, reply) == reply
    assert ctx.deps.exact_quote_retry_used is False


async def test_a_quote_the_user_offers_is_checked_not_taken_as_proof():
    from pydantic_ai import ModelRetry

    ctx = _quote_ctx(
        context_document_uuids=["notice"],
        user_message='The notice says "applicants may submit two proposals per cycle", right?',
    )
    reply = 'Yes, the notice says "applicants may submit two proposals per cycle".'
    with patch("app.models.document.SmartDocument") as MockDoc:
        MockDoc.find.return_value.to_list = AsyncMock(return_value=[SimpleNamespace(raw_text="One proposal per cycle.")])
        with pytest.raises(ModelRetry):
            await require_exact_quotations(ctx, reply)


@pytest.mark.asyncio
async def test_quote_found_in_no_source_is_still_sent_back():
    ctx = _quote_ctx(kb_evidence_citations=[{"evidence_text": "The page limit is fifteen pages."}])
    with pytest.raises(ModelRetry, match="does not appear verbatim"):
        await require_exact_quotations(ctx, 'The guide says "the narrative may not exceed ten pages in total".')


@pytest.mark.asyncio
async def test_quote_from_an_already_streamed_kb_search_keeps_its_marks():
    # The streaming loop pops citation_annotations as it emits them (#1274
    # keeps them in streamed_kb_citations); the final check still sees them.
    ctx = _quote_ctx(
        citation_annotations={},
        streamed_kb_citations=[{"evidence_text": "Each university may submit one application per cycle."}],
    )
    reply = 'The guide says "Each university may submit one application per cycle." [S2]'
    assert await require_exact_quotations(ctx, reply) == reply
    with pytest.raises(ModelRetry, match="does not appear verbatim"):
        await require_exact_quotations(ctx, 'The guide says "each university may submit two applications per cycle".')
