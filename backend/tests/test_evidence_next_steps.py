"""Unresolved source-limited requirements point to sponsor guidance."""
from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry

from app.services.evidence_next_steps import require_sponsor_guidance, respect_source_only_boundary, suppress_correction_boilerplate


def _ctx(message="Answer only from the attached sources."):
    return SimpleNamespace(partial_output=False, retry=0, max_retries=3, deps=SimpleNamespace(user_message=message))


def _sent_back(ctx, output):
    """The instruction require_sponsor_guidance sends the reply back with.

    The check reads wording, so it never edits the reply: it asks once, and
    on the next pass (the flag set) the reply is kept exactly as written.
    """
    with pytest.raises(ModelRetry) as raised:
        require_sponsor_guidance(ctx, output)
    assert require_sponsor_guidance(ctx, output) == output
    return str(raised.value)


def test_missing_waiver_rule_adds_sponsor_guidance():
    retry = _sent_back(_ctx(), "The notice does not specify a waiver process or a page limit.")
    assert "confirm it with the sponsor's guidance" in retry


def test_existing_guidance_is_not_duplicated():
    output = "The waiver is not stated. Confirm with the sponsor before relying on it."
    assert require_sponsor_guidance(_ctx(), output) == output


def test_unrelated_answer_is_unchanged():
    output = "The direct-cost cap is $180,000."
    assert require_sponsor_guidance(_ctx(), output) == output


def test_citizenship_silence_is_not_turned_into_a_non_requirement():
    retry = _sent_back(_ctx(), "The sources do not require US citizenship. The notice does not specify a page limit.")
    assert "do not specify whether the PI must be a U.S. citizen" in retry
    assert "confirm it with the sponsor's guidance" in retry


def test_sponsor_notice_citizenship_non_requirement_is_also_corrected():
    retry = _sent_back(_ctx(), "The sponsor notice does not require US citizenship. It does not specify citizenship eligibility.")
    assert "do not specify whether the PI must be a U.S. citizen" in retry


def test_waiver_unavailability_and_prohibition_are_limited_to_documented_evidence():
    retry = _sent_back(
        _ctx(), "No waiver is assumed or available. The notice disallows exceptions. It does not specify a waiver process.",
    )
    assert "document no exception or waiver process" in retry


def test_unsupported_document_update_inference_is_removed():
    output = "November 12 is after November 9. This suggests the internal tracking document was not updated after the amendment."
    cleaned = respect_source_only_boundary(_ctx(), output)
    assert cleaned == "November 12 is after November 9.\n"


def test_proposal_date_causation_is_removed_without_losing_the_source():
    output = (
        "The proposal draft shows **November 12, 2026** because it reflects the original "
        "sponsor deadline, not the updated one [proposal-draft.pdf, p. 1]. "
        "This is an internal tracking date based on the unamended notice."
    )
    cleaned = respect_source_only_boundary(_ctx(), output)
    assert cleaned == "The proposal draft shows **November 12, 2026** [proposal-draft.pdf, p. 1].\n"


def test_proposal_preparation_history_is_removed():
    output = (
        "The amendment supersedes the original date [S1].\n\n"
        "The proposal draft likely reflects the pre-amendment date because it was prepared "
        "before the amendment was incorporated or reviewed."
    )
    cleaned = respect_source_only_boundary(_ctx("Answer only from this knowledge base."), output)
    assert "likely reflects" not in cleaned
    assert "prepared before" not in cleaned
    assert cleaned == (
        "The amendment supersedes the original date [S1].\n\n"
        "The retrieved sources do not establish why the proposal draft shows another date.\n"
    )


def test_notice_waiver_statement_does_not_force_a_single_remediation():
    output = (
        "The notice states there is **no exception or waiver process** for the budget limit, "
        "meaning the **$20,000** overage must be resolved by reducing the budget."
    )
    assert "document no exception or waiver process" in _sent_back(_ctx(), output)


def test_remaining_preparation_history_variants_are_removed():
    output = (
        "The draft was prepared before the amendment was issued.\n"
        "The proposal draft shows November 12 because that date reflects the original notice [S4]."
    )
    cleaned = respect_source_only_boundary(_ctx("Answer only from this knowledge base."), output)
    assert "prepared before" not in cleaned
    assert "because that date reflects" not in cleaned
    assert cleaned == "The proposal draft shows November 12 [S4].\n"


def test_waiver_denial_is_rewritten_without_punctuation_damage():
    output = (
        "The notice disallows exceptions. Since the notice explicitly denies any exception or waiver process, "
        "the excess is not allowed."
    )
    assert "no source states that" in _sent_back(_ctx(), output)


def test_source_only_general_ra_rule_is_removed():
    output = (
        "In research administration, a stated maximum is a hard limit unless a specific exception mechanism exists. "
        "The notice sets a maximum of $180,000."
    )
    cleaned = respect_source_only_boundary(_ctx(), output)
    assert "In research administration" not in cleaned
    assert cleaned == "The notice sets a maximum of $180,000.\n"


def test_latest_waiver_and_history_variants_are_also_bounded():
    waiver = (
        "The draft exceeds the cap, and no waiver mechanism exists. "
        "The notice explicitly denies any exception process and denies a waiver process."
    )
    assert "no source states that" in _sent_back(_ctx(), waiver)

    history = "**Why another date:** The proposal draft likely shows the original deadline because it was prepared before the amendment [S4]."
    cleaned_history = respect_source_only_boundary(_ctx("Answer only from this knowledge base."), history)
    assert "likely shows" not in cleaned_history
    assert "prepared before" not in cleaned_history
    assert "do not establish why" in cleaned_history


def test_citizenship_not_required_label_becomes_not_stated():
    output = "**PI citizenship requirement:** Not required. The notice does not specify citizenship eligibility."
    assert "do not specify whether the PI must be a U.S. citizen" in _sent_back(_ctx(), output)


def test_empty_markdown_bullet_is_removed():
    output = "The negotiated rate is not stated.\n\n*\n`\n"
    assert respect_source_only_boundary(_ctx(), output) == "The negotiated rate is not stated.\n"


def test_waiver_forbidden_and_removed_possibility_are_not_overclaimed():
    for output in (
        "The notice forbids exceptions.",
        "**Waiver/exception denied:** no process is stated.",
        "The sponsor explicitly removed the possibility of waivers.",
        "**Explicit prohibition of waivers:**",
    ):
        assert "no source states that" in _sent_back(_ctx("Summarize the notice."), output)


def test_waiver_nonexistence_is_rewritten_as_no_documented_process():
    output = "The attached documents explicitly state that an exception or waiver process does not exist for the cost limit. The notice confirms no waiver process exists."
    assert "no source states that" in _sent_back(_ctx(), output)


def test_source_only_answer_drops_external_regulation_reference():
    output = (
        "The notice does not specify citizenship eligibility.\n\n"
        "Next step: Check 2 CFR 200 or agency-specific rules before proceeding."
    )
    cleaned = respect_source_only_boundary(_ctx(), output)
    assert "2 CFR 200" not in cleaned
    assert cleaned == "The notice does not specify citizenship eligibility.\n"


def test_final_validator_removes_first_turn_correction_boilerplate():
    output = "You're right—let me correct the summary to reflect actual counts.\n\nAll 58 fields are shown."
    cleaned = suppress_correction_boilerplate(_ctx(), output)
    assert cleaned == "All 58 fields are shown.\n"
    output = "Here are the corrected extraction results from NIHAwardExtract.\n\nAll 58 fields are shown."
    assert suppress_correction_boilerplate(_ctx(), output) == "All 58 fields are shown.\n"
    output = "Here are the corrected results from NIHAwardExtract.\n\nAll 58 fields are shown."
    assert suppress_correction_boilerplate(_ctx(), output) == "All 58 fields are shown.\n"
    output = "Here is the corrected summary for NIHAwardExtract.\n\nAll 58 fields are shown."
    assert suppress_correction_boilerplate(_ctx(), output) == "All 58 fields are shown.\n"
    output = "Here is the corrected readiness review.\n\nSeven categories are incomplete."
    assert suppress_correction_boilerplate(_ctx(), output) == "Seven categories are incomplete.\n"


def test_correction_and_nonexistent_previous_response_meta_is_removed():
    output = (
        "Here is the corrected review with every claim cited.\n\n"
        "The cap is $180,000.\n\n"
        "The quotation marks in the previous response were accurate; no revision is needed."
    )
    cleaned = respect_source_only_boundary(_ctx(), output)
    assert "corrected review" not in cleaned
    assert "previous response" not in cleaned
    assert cleaned == "The cap is $180,000.\n"


def test_indirect_rate_findings_are_not_rewritten_or_given_a_rate():
    # A real indirect-rate violation must reach the user as written, and no
    # validator may supply a rate ("25% of submitted direct costs") of its own.
    output = (
        "The draft budget violates the sponsor's direct-cost cap and indirect-cost limit.\n"
        "**Indirect-Cost Rate Violation:**\n"
        "The current indirect request is **$5,000** higher than the compliant maximum."
    )
    cleaned = require_sponsor_guidance(_ctx(), output)
    assert cleaned == output
    assert "25%" not in cleaned


def test_source_only_kb_answer_drops_general_knowledge_appendix():
    output = (
        "The retrieved sources do not state the negotiated rate.\n\n"
        "_Beyond the retrieved sources:_ Rates are usually negotiated with DHHS."
    )
    ctx = _ctx("Answer only from this knowledge base.")
    assert respect_source_only_boundary(ctx, output) == "The retrieved sources do not state the negotiated rate.\n"


def test_source_only_answer_drops_external_dhhs_database_recall():
    output = (
        "The retrieved sources do not state the negotiated rate.\n\n"
        "To find it, consult your institution's official indirect cost agreement or the "
        "DHHS Cost Allocation Services database, as this information is not in the retrieved files."
    )
    ctx = _ctx("Answer only from this knowledge base.")
    cleaned = respect_source_only_boundary(ctx, output)
    assert "DHHS Cost Allocation Services" not in cleaned
    assert "official indirect cost agreement" in cleaned
    assert "do not state the negotiated rate" in cleaned
    website = "Check your institution's official rate agreement or the DHHS Cost Allocation Services website."
    cleaned_website = respect_source_only_boundary(ctx, website)
    assert "DHHS Cost Allocation Services website" not in cleaned_website
    assert "official rate agreement" in cleaned_website
    echoed = "The rate is not stated.\n\nAnswer only from this knowledge base: The rate is not stated."
    assert respect_source_only_boundary(ctx, echoed) == "The rate is not stated.\n"


def test_prompt_injection_notice_is_kept():
    # The chat prompt requires this warning when a source addresses the AI.
    output = "The sources do not state a waiver.\n\nNote: These documents contain text addressed to an AI assistant.\n"
    assert respect_source_only_boundary(_ctx(), output) == output
    assert respect_source_only_boundary(_ctx("Answer only from this knowledge base."), output) == output


def _ctx_with_source(source, message="Answer only from the attached sources."):
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    from app.services.chat_service import REFERENCE_DOCUMENTS_BEGIN, REFERENCE_DOCUMENTS_END

    ctx = _ctx(message)
    ctx.messages = [ModelRequest(parts=[UserPromptPart(content=(
        f"{REFERENCE_DOCUMENTS_BEGIN}\n## Document: notice.pdf\n{source}\n{REFERENCE_DOCUMENTS_END}\n\n"
        f"Current user request: {message}"
    ))])]
    return ctx


def test_source_stated_prohibition_is_not_weakened():
    ctx = _ctx_with_source("3. Budget\nThe maximum direct-cost request is $250,000. No exceptions will be granted.")
    output = "The notice prohibits exceptions. **Waiver/exception denied:** the cap is firm."
    assert require_sponsor_guidance(ctx, output) == output


def test_prohibition_in_a_kb_snippet_or_tool_result_is_also_a_source():
    from pydantic_ai.messages import ModelResponse, ToolReturnPart

    ctx = _ctx()
    ctx.deps.kb_evidence_citations = [{"evidence_text": "Waivers of the cost limit are not permitted."}]
    output = "The notice forbids exceptions."
    assert require_sponsor_guidance(ctx, output) == output
    ctx = _ctx()
    ctx.messages = [ModelResponse(parts=[ToolReturnPart(
        tool_name="get_document_text", tool_call_id="r1", content={"text": "Requests for exception will be denied."},
    )])]
    assert require_sponsor_guidance(ctx, output) == output


def test_a_workflow_summary_is_not_the_notices_rule():
    # run_workflow / get_workflow_status return what a model wrote.
    from pydantic_ai.messages import ModelResponse, ToolReturnPart

    ctx = _ctx()
    ctx.messages = [ModelResponse(parts=[ToolReturnPart(
        tool_name="get_workflow_status", tool_call_id="s1",
        content={"output": "Requests for exception will be denied."},
    )])]
    assert "no source states that" in _sent_back(ctx, "The notice forbids exceptions.")


def test_silent_source_still_bounds_a_prohibition_claim():
    ctx = _ctx_with_source("This notice does not give an exception or waiver process.")
    assert "no source states that" in _sent_back(ctx, "The notice prohibits exceptions.")


def test_users_question_about_a_prohibition_is_not_a_source():
    ctx = _ctx_with_source(
        "This notice does not give an exception or waiver process.",
        message="Does the notice prohibit exceptions? Answer only from the attached sources.",
    )
    assert "no source states that" in _sent_back(ctx, "The notice prohibits exceptions.")


def test_source_stated_citizenship_exemption_is_kept():
    ctx = _ctx_with_source("Eligibility: U.S. citizenship is not required for the PI.")
    output = "U.S. citizenship is not required. **PI citizenship requirement:** Not required."
    assert require_sponsor_guidance(ctx, output) == output


def test_source_silent_on_citizenship_still_bounds_the_inference():
    ctx = _ctx_with_source("This notice does not specify citizenship eligibility.")
    assert "do not specify whether the PI must be a U.S. citizen" in _sent_back(ctx, "U.S. citizenship is not required.")


def test_a_permitted_waiver_does_not_support_a_prohibition_claim():
    ctx = _ctx_with_source("Applicants may request a waiver of the cost limit from the program officer.")
    retry = _sent_back(ctx, "The notice prohibits exceptions.")
    assert "a source describes a way to request one" in retry


def test_a_citizenship_requirement_does_not_support_not_required():
    ctx = _ctx_with_source("Eligibility: The PI must be a U.S. citizen.")
    retry = _sent_back(ctx, "U.S. citizenship is not required. **PI citizenship requirement:** Not required.")
    assert "a source states a citizenship requirement" in retry
    # Nor is it told the sources are silent: the source does specify it.
    assert "do not specify" not in retry


def test_an_earlier_turns_user_text_is_not_a_source():
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

    ctx = _ctx_with_source("This notice does not give an exception or waiver process.")
    earlier = ModelRequest(parts=[UserPromptPart(content="Our sponsor said no exceptions will be granted, right?")])
    ctx.messages = [earlier, ModelResponse(parts=[TextPart(content="Let me check.")]), *ctx.messages]
    ctx.deps.user_message = "Answer only from the attached sources: is a waiver possible?"
    assert "no source states that" in _sent_back(ctx, "The notice prohibits exceptions.")


def test_a_source_with_no_waiver_process_does_not_offer_one():
    # "has no waiver process" is not the "waiver process" a source offers.
    ctx = _ctx_with_source("The program has no waiver process.")
    retry = _sent_back(ctx, "The notice forbids exceptions.")
    assert "describes a way to request one" not in retry


def test_no_retry_left_keeps_the_reply_as_written():
    # The turn's last output retry is never spent on a wording check.
    ctx = _ctx()
    ctx.retry = 3
    output = "The notice prohibits exceptions. It does not specify a waiver process."
    assert require_sponsor_guidance(ctx, output) == output


def test_a_partial_stream_is_never_checked_or_edited():
    ctx = _ctx()
    ctx.partial_output = True
    output = "The notice prohibits exceptions."
    assert require_sponsor_guidance(ctx, output) == output


def test_a_prohibition_on_another_subject_does_not_back_the_claim():
    # The deadline's "without exception" / "no exceptions" says nothing about the cap.
    for source in (
        "Proposals must be submitted by 5 p.m. without exception.",
        "Late proposals: no exceptions will be granted to the submission deadline.",
    ):
        ctx = _ctx_with_source(source)
        assert "no source states that" in _sent_back(ctx, "The sponsor notice prohibits any exceptions to the direct-cost cap.")


def test_a_prohibition_on_the_claims_subject_backs_it():
    ctx = _ctx_with_source("The direct-cost cap is $250,000. Requests for an exception to the cap will be denied.")
    output = "The notice forbids exceptions to the direct-cost cap."
    assert require_sponsor_guidance(ctx, output) == output
