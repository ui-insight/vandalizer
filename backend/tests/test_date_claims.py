"""Day counts must come from a source, not mental date arithmetic."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic_ai import ModelRetry

from app.services.date_claims import require_supported_day_counts


def _ctx():
    return SimpleNamespace(
        partial_output=False,
        deps=SimpleNamespace(
            context_document_uuids=["notice"],
            documents_read=[],
            date_arithmetic_retry_used=False,
        ),
    )


@pytest.mark.asyncio
async def test_unsupported_day_count_is_sent_back_once():
    ctx = _ctx()
    documents = AsyncMock(return_value=[
        "The original sponsor deadline is November 12. The new sponsor deadline is November 19.",
    ])
    from app.services import date_claims
    original = date_claims._document_texts
    date_claims._document_texts = documents
    try:
        reply = "The internal tracking date is three days later than the actual sponsor deadline."
        with pytest.raises(ModelRetry, match="Remove every unsupported day count"):
            await require_supported_day_counts(ctx, reply)
        assert ctx.deps.date_arithmetic_retry_used is True
        sanitized = await require_supported_day_counts(ctx, reply)
        assert "three days later" not in sanitized
        # Nothing about which date is right is added in place of the dropped line.
        assert "original sponsor deadline" not in sanitized
        assert "reflects" not in sanitized
    finally:
        date_claims._document_texts = original


@pytest.mark.asyncio
async def test_source_supported_day_count_is_allowed():
    ctx = _ctx()
    from app.services import date_claims
    original = date_claims._document_texts
    date_claims._document_texts = AsyncMock(return_value=["Internal review is 3 days before the sponsor deadline."])
    try:
        reply = "Internal review is 3 days before the sponsor deadline."
        assert await require_supported_day_counts(ctx, reply) == reply
        assert ctx.deps.date_arithmetic_retry_used is False
    finally:
        date_claims._document_texts = original


@pytest.mark.asyncio
async def test_dates_without_day_counts_are_unchanged():
    ctx = _ctx()
    reply = "The draft's internal tracking deadline is November 12; the amended sponsor deadline is November 19."
    assert await require_supported_day_counts(ctx, reply) == reply


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [
    "The internal tracking date is incorrect and must be updated.",
    "The internal tracking date is invalid.",
    "The internal tracking deadline must occur before the sponsor submission.",
    "The internal tracking deadline has not yet been updated to reflect the amendment.",
    "The internal tracking deadline is too late to meet the institution's requirement.",
    "The internal tracking deadline is failing to account for the amendment.",
    "The internal tracking deadline does not account for the amendment or align with review.",
    "The internal tracking deadline misses the required review date.",
    "The internal tracking deadline should be changed to November 19.",
    "I recommend changing the internal tracking deadline to November 19.",
    "Correct the internal tracking deadline from November 12 to November 19.",
    "Update Internal Deadline in the draft to November 19; the institutional deadline is the critical internal cutoff.",
    "Review the internal tracking date to determine if it requires updating.",
    "Update the proposal draft to reflect the amended sponsor deadline.",
])
async def test_tracking_overclaim_is_sent_back(reply):
    ctx = _ctx()
    with pytest.raises(ModelRetry, match="operational"):
        await require_supported_day_counts(ctx, reply)


@pytest.mark.asyncio
async def test_tracking_facts_without_operational_judgment_are_unchanged():
    ctx = _ctx()
    reply = "The internal tracking deadline differs from the amended dates and reflects the original sponsor date."
    assert await require_supported_day_counts(ctx, reply) == reply


@pytest.mark.asyncio
@pytest.mark.parametrize("phrase", ["4 days from today", "4 days ago", "two days from now", "two days away", "33 days in the past"])
async def test_unsupported_countdown_is_sent_back(phrase, monkeypatch):
    ctx = _ctx()
    from app.services import date_claims
    monkeypatch.setattr(date_claims, "_document_texts", AsyncMock(return_value=["The deadline is November 9, 2026."]))
    with pytest.raises(ModelRetry, match="Remove every unsupported day count"):
        await require_supported_day_counts(ctx, f"The deadline is {phrase}.")
    sanitized = await require_supported_day_counts(ctx, f"The deadline is {phrase}.")
    assert phrase not in sanitized
    assert "draft's date differs" not in sanitized


@pytest.mark.asyncio
async def test_reversed_date_direction_is_sent_back_once_and_never_edited():
    ctx = _ctx()
    reply = "The draft's November 12, 2026 tracking date predates the institutional deadline of November 9, 2026."
    with pytest.raises(ModelRetry, match="reverses a date relationship"):
        await require_supported_day_counts(ctx, reply)
    # A wording check: with its one send-back used, the reply is kept as written.
    assert await require_supported_day_counts(ctx, reply) == reply


@pytest.mark.asyncio
async def test_tracking_date_judgment_is_sent_back_once_and_never_edited():
    ctx = _ctx()
    reply = "The draft's internal tracking deadline of November 12 is incorrect and must be updated.\nIt is the draft's date."
    with pytest.raises(ModelRetry, match="tracking-date difference"):
        await require_supported_day_counts(ctx, reply)
    assert await require_supported_day_counts(ctx, reply) == reply


@pytest.mark.asyncio
async def test_after_its_retry_only_the_unsupported_day_count_line_is_dropped():
    ctx = _ctx()
    from app.services import date_claims
    original = date_claims._document_texts
    date_claims._document_texts = AsyncMock(return_value=["Internal review is 3 days before the sponsor deadline."])
    try:
        reply = "Internal review is 3 days before the sponsor deadline.\nThe draft is five days later than the notice.\n"
        with pytest.raises(ModelRetry, match="five days later"):
            await require_supported_day_counts(ctx, reply)
        sanitized = await require_supported_day_counts(ctx, reply)
        assert sanitized == "Internal review is 3 days before the sponsor deadline.\n"
    finally:
        date_claims._document_texts = original


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [
    "November 9, 2026 predates November 12, 2026.",
    "November 12, 2026 is later than November 9, 2026.",
])
async def test_correct_date_direction_is_unchanged(reply):
    ctx = _ctx()
    assert await require_supported_day_counts(ctx, reply) == reply


@pytest.mark.asyncio
async def test_routing_window_inference_is_sent_back():
    ctx = _ctx()
    reply = "The deadline has passed, indicating the internal routing window has closed."
    with pytest.raises(ModelRetry, match="routing window"):
        await require_supported_day_counts(ctx, reply)


@pytest.mark.asyncio
async def test_a_day_count_the_user_offers_is_checked_not_taken_as_proof(monkeypatch):
    from pydantic_ai import ModelRetry

    ctx = _ctx()
    ctx.deps.user_message = "Our office needs proposals 5 days before the sponsor deadline. When is ours due?"
    from app.services import date_claims
    monkeypatch.setattr(date_claims, "_document_texts", AsyncMock(return_value=["The sponsor deadline is March 10, 2027."]))
    reply = "Your office needs it 5 days before the sponsor deadline of March 10, 2027."
    with pytest.raises(ModelRetry, match="5 days before"):
        await require_supported_day_counts(ctx, reply)


@pytest.mark.asyncio
async def test_day_count_from_a_tool_result_or_kb_snippet_is_supported(monkeypatch):
    from pydantic_ai.messages import ModelResponse, ToolReturnPart

    from app.services import date_claims
    monkeypatch.setattr(date_claims, "_document_texts", AsyncMock(return_value=["The sponsor deadline is March 10, 2027."]))
    ctx = _ctx()
    ctx.messages = [ModelResponse(parts=[ToolReturnPart(
        tool_name="get_document_text", tool_call_id="c1", content={"text": "The deadline is 12 days from today."},
    )])]
    reply = "The deadline is 12 days from today."
    assert await require_supported_day_counts(ctx, reply) == reply

    # A workflow's or the app's own output is not a source document.
    from pydantic_ai import ModelRetry

    run_ctx = _ctx()
    run_ctx.messages = [ModelResponse(parts=[ToolReturnPart(
        tool_name="get_workflow_status", tool_call_id="s1", content={"output": "The deadline is 12 days from today."},
    )])]
    with pytest.raises(ModelRetry, match="12 days from today"):
        await require_supported_day_counts(run_ctx, reply)

    kb_ctx = _ctx()
    kb_ctx.deps.context_document_uuids = []
    kb_ctx.deps.kb_evidence_citations = [{"evidence_text": "Routing closes 7 days before the sponsor deadline."}]
    reply = "Routing closes 7 days before the sponsor deadline."
    assert await require_supported_day_counts(kb_ctx, reply) == reply


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [
    "March 5, 2027 is before April 1.",
    "April 1 is after March 5, 2027.",
    "December 20 is before January 5.",
])
async def test_dates_without_a_year_are_not_compared_against_an_assumed_year(reply):
    ctx = _ctx()
    assert await require_supported_day_counts(ctx, reply) == reply


@pytest.mark.asyncio
async def test_a_year_is_borrowed_from_the_other_date():
    ctx = _ctx()
    with pytest.raises(ModelRetry, match="reverses a date relationship"):
        await require_supported_day_counts(ctx, "April 1 is before March 5, 2027.")


@pytest.mark.asyncio
async def test_day_count_from_an_already_streamed_kb_search_is_supported():
    ctx = _ctx()
    ctx.deps.context_document_uuids = []
    ctx.deps.citation_annotations = {}
    ctx.deps.streamed_kb_citations = [{"evidence_text": "Proposals are due to OSP 5 days before the sponsor deadline."}]
    reply = "Proposals are due to OSP 5 days before the sponsor deadline."
    assert await require_supported_day_counts(ctx, reply) == reply
    with pytest.raises(ModelRetry, match="Remove every unsupported day count"):
        await require_supported_day_counts(ctx, "Proposals are due to OSP 9 days before the sponsor deadline.")
