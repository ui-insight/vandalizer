"""A KB page that does not support a claim cannot survive output validation."""
from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.messages import ModelRequest, ToolReturnPart

from app.services.evidence_next_steps import (
    _drop_miscited_paragraphs,
    require_no_miscited_sources,
    require_source_membership,
    require_supported_kb_citations,
)
from tests.test_kb_answer_grounding import GROUNDED, RECALLED, RULE_TEXT, STUB_332, STUB_TEXT


def _ctx(text):
    return SimpleNamespace(
        partial_output=False,
        deps=SimpleNamespace(
            user_message="What does the rule require?",
            citation_annotations={"call-1": [{"ref": 1, "cite_label": STUB_332, "evidence_text": text}]},
            kb_citation_retry_used=False,
        ),
    )


def test_wrong_kb_page_is_retried_then_removed():
    ctx = _ctx(STUB_TEXT)
    with pytest.raises(ModelRetry, match="does not support"):
        require_supported_kb_citations(ctx, RECALLED)
    cleaned = require_supported_kb_citations(ctx, RECALLED)
    assert "2 CFR 200.332" not in cleaned
    assert "pass-through entity" not in cleaned


def test_mixed_citation_group_keeps_valid_source_and_neighboring_boundary():
    output = (
        "The retrieved sources do not state the institution's current negotiated rate.\n\n"
        "The documents specify a 25% sponsor cap [Source: sponsor-notice.pdf, p. 3; "
        "sponsor-notice.pdf, p. 1]. The amendment leaves the other requirements unchanged "
        "[Source: sponsor-amendment.pdf, p. 1]."
    )
    cleaned = _drop_miscited_paragraphs(output, ["sponsor-notice.pdf, p. 1"])
    assert "do not state the institution's current negotiated rate" in cleaned
    assert "25% sponsor cap [Source: sponsor-notice.pdf, p. 3]" in cleaned
    assert "sponsor-notice.pdf, p. 1" not in cleaned
    assert "requirements unchanged [Source: sponsor-amendment.pdf, p. 1]" in cleaned


def test_final_validator_expands_surviving_snippet_reference_after_cleanup():
    ctx = SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(
            user_message="Which sponsor deadline should we use, and why does the proposal show another date?",
            citation_annotations={"kb": [
                {"ref": 1, "document_title": "sponsor-amendment.pdf", "cite_label": "sponsor-amendment.pdf, p. 1", "page": 1, "evidence_text": "The amended sponsor deadline is November 19, 2026."},
                {"ref": 4, "document_title": "sponsor-notice.pdf", "cite_label": "sponsor-notice.pdf, p. 2", "page": 2, "evidence_text": "Required materials are listed here."},
            ]},
            kb_evidence_citations=[],
            kb_citation_retry_used=False,
        ),
    )
    output = "Use November 19 [S1, p. 1]. The proposal draft lists an internal tracking deadline of November 12, 2026 [S4, p. 2]."
    with pytest.raises(ModelRetry, match="does not support"):
        require_no_miscited_sources(ctx, output)
    cleaned = require_no_miscited_sources(ctx, output)
    assert "[S1" not in cleaned
    assert "[Source: sponsor-amendment.pdf, p. 1]" in cleaned
    assert "proposal explanation" not in cleaned


def test_supporting_kb_page_is_accepted():
    ctx = _ctx(RULE_TEXT)
    assert require_supported_kb_citations(ctx, GROUNDED) == GROUNDED


def test_final_validator_uses_replayed_kb_evidence_after_later_retries():
    history = [ModelRequest(parts=[ToolReturnPart(
        tool_name="search_knowledge_base",
        tool_call_id="kb-1",
        content=[{"source_name": STUB_332, "content": STUB_TEXT}],
    )])]
    ctx = SimpleNamespace(
        partial_output=False,
        messages=history,
        deps=SimpleNamespace(
            user_message="What does the rule require?",
            active_kb_uuid="kb-1",
            citation_annotations={},
            kb_citation_retry_used=False,
        ),
    )
    with pytest.raises(ModelRetry, match="does not support"):
        require_no_miscited_sources(ctx, RECALLED)
    assert require_no_miscited_sources(ctx, RECALLED) == "The retrieved sources do not support that answer.\n"


def test_final_validator_uses_full_prefetched_kb_evidence():
    ctx = SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(
            user_message="What does the rule require?",
            active_kb_uuid="kb-1",
            kb_evidence_citations=[{
                "ref": 1,
                "cite_label": STUB_332,
                "evidence_text": STUB_TEXT,
            }],
            citation_annotations={},
            kb_citation_retry_used=False,
        ),
    )
    with pytest.raises(ModelRetry, match="does not support"):
        require_no_miscited_sources(ctx, RECALLED)
    assert require_no_miscited_sources(ctx, RECALLED) == "The retrieved sources do not support that answer.\n"


def test_amendment_unchanged_claim_requires_amendment_page():
    ctx = SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(
            context_document_uuids=["notice", "amendment"],
            citation_annotations={},
            kb_evidence_citations=[],
            citation_retry_used=False,
        ),
    )
    output = (
        "The sponsor notice sets a maximum direct-cost limit, which the amendment confirms remains unchanged.\n"
        "The proposal requests $200,000 [proposal-draft.pdf, p. 2]."
    )
    with pytest.raises(ModelRetry, match="amendment page citation"):
        require_source_membership(ctx, output)
    cleaned = require_source_membership(ctx, output)
    assert "amendment confirms" not in cleaned
    assert "proposal requests $200,000" in cleaned


def test_final_membership_validator_removes_proposal_claim_with_notice_only_source():
    ctx = SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(
            context_document_uuids=[],
            citation_annotations={},
            kb_evidence_citations=[{
                "ref": 4,
                "document_title": "sponsor-notice.pdf",
                "evidence_text": "The sponsor deadline is November 12, 2026",
            }],
            citation_retry_used=True,
        ),
    )
    output = (
        "**Why the proposal shows another date:** The proposal draft reflects the original "
        "sponsor deadline of November 12, 2026 [S4: sponsor-notice.pdf, p. 2]."
    )
    # The line cites a page: after its retry it is kept, never dropped.
    assert require_source_membership(ctx, output) == output


def test_membership_keeps_a_cited_sponsor_deadline_that_mentions_the_proposal():
    ctx = SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(
            context_document_uuids=["notice", "draft"],
            citation_annotations={},
            kb_evidence_citations=[],
            citation_retry_used=True,
        ),
    )
    output = "The proposal is due March 5, 2027 (sponsor-notice.pdf, p. 2).\nThe cap is $180,000 (p. 3)."
    assert require_source_membership(ctx, output) == output


def _streamed_ctx(text):
    # The streaming loop has already popped citation_annotations into
    # streamed_kb_citations by the time the output validators run.
    return SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(
            user_message="What does the rule require?",
            citation_annotations={},
            streamed_kb_citations=[{"ref": 1, "cite_label": STUB_332, "evidence_text": text}],
            kb_citation_retry_used=False,
        ),
    )


@pytest.mark.parametrize("validator", [require_supported_kb_citations, require_no_miscited_sources])
def test_streamed_agentic_passages_are_checked_too(validator):
    with pytest.raises(ModelRetry, match="does not support"):
        validator(_streamed_ctx(STUB_TEXT), RECALLED)


@pytest.mark.parametrize("validator", [require_supported_kb_citations, require_no_miscited_sources])
def test_a_streamed_passage_that_supports_the_answer_passes(validator):
    assert validator(_streamed_ctx(RULE_TEXT), GROUNDED) == GROUNDED
