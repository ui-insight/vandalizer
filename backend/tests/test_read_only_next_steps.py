"""Read-only findings end at the finding, not at an unsolicited write CTA.

The check reads wording, so it never edits the reply: an unrequested closing
offer sends the reply back once, and the reply is otherwise kept as written.
"""
from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry

from app.services.read_only_next_steps import suppress_unsolicited_write_offers


def _ctx():
    return SimpleNamespace(partial_output=False, retry=0, max_retries=3, deps=SimpleNamespace())


def _sent_back(ctx, output):
    with pytest.raises(ModelRetry) as raised:
        suppress_unsolicited_write_offers(ctx, output)
    # Asked once: the next pass keeps the reply exactly as written.
    assert suppress_unsolicited_write_offers(ctx, output) == output
    return str(raised.value)


@pytest.mark.parametrize("cta", [
    "Would you like me to generate a compliance checklist or a remediation memo?",
    "Would you like me to create a workflow for future drafts?",
    "Want me to save this review as a document in Files?",
    "I can build a knowledge base from these sources.",
    "Would you like me to help with these gaps or create a workflow to track them?",
    "Would you like me to propose adding these deadlines to the project's RA inbox?",
    "Want me to run the same extraction on the amendment?",
    "Would you like me to check this extraction against the sponsor notice?",
    "Would you like me to help you track these missing items in a project's RA inbox?",
    "Would you like me to save this report to your files?",
    "Would you like me to save this full report to your documents?",
    "Would you like me to cross-reference the empty fields against sponsor-notice.pdf?",
    "Want me to save this full report to your folder?",
    "Would you like me to check the NIHAwardExtract template's quality metrics?",
])
def test_unsolicited_write_offer_is_sent_back(cta):
    output = f"The proposal exceeds the cap by $20,000.\n\n{cta}\n"
    assert "offering to create, save or run something the user did not ask for" in _sent_back(_ctx(), output)


def test_workflow_preview_offer_with_a_redundant_followup_is_sent_back():
    output = (
        "9 fields were populated; 49 fields are not stated.\n\n"
        "If you now want to run a workflow, I can stage that preview for you. "
        "Would you like to do that instead?\n"
    )
    assert "did not ask for" in _sent_back(_ctx(), output)


def test_requested_factual_next_step_is_preserved():
    output = "The direct-cost cap is $180,000.\n\nOpen the source to verify the amount.\n"
    assert suppress_unsolicited_write_offers(_ctx(), output) == output


def test_empty_options_scaffold_is_sent_back_without_inventing_a_next_step():
    output = "You have viewer access.\n\n**To proceed, you have two options:**\n\nWhich would you prefer?"
    retry = _sent_back(_ctx(), output)
    assert "lists none" in retry
    # The scaffold says nothing about extractions or proposals; neither does the retry.
    assert "extraction" not in retry and "proposal" not in retry


def test_partial_output_is_not_rewritten():
    ctx = _ctx()
    ctx.partial_output = True
    output = "Would you like me to create a workflow?"
    assert suppress_unsolicited_write_offers(ctx, output) == output


def _ctx_message(message):
    return SimpleNamespace(partial_output=False, retry=0, max_retries=3, deps=SimpleNamespace(user_message=message))


def test_offer_of_an_artifact_the_user_asked_about_is_kept():
    output = "The review is done.\n\nWould you like me to save this review as a document in Files?\n"
    ctx = _ctx_message("Review the budget, and I may want it saved as a document.")
    assert suppress_unsolicited_write_offers(ctx, output) == output


def test_a_limitation_is_not_an_offer():
    output = "The proposal exceeds the cap by $20,000.\n\nI can't create a workflow from this chat in viewer mode.\n"
    assert suppress_unsolicited_write_offers(_ctx(), output) == output
    output = "Done.\n\nI cannot save files to this project.\n"
    assert suppress_unsolicited_write_offers(_ctx(), output) == output


def test_an_offer_inside_the_answer_body_is_kept():
    output = (
        "Step 1: I can check the extraction against the notice if you upload it.\n\n"
        "The direct-cost cap is $180,000.\n"
    )
    assert suppress_unsolicited_write_offers(_ctx(), output) == output


def test_a_closing_offer_sentence_in_the_last_line_is_sent_back():
    output = "The cap is $180,000. Want me to create a workflow for this?\n"
    assert "did not ask for" in _sent_back(_ctx(), output)


@pytest.mark.parametrize("message", [
    "Summarize this document.",
    "What does the workflow output say about the budget?",
    "Review the proposal against the notice.",
    # "proposal" and "application" are not the verbs propose and apply.
    "Review this proposal document for missing sections.",
    "Check the application files for the budget justification.",
])
def test_mentioning_an_artifact_is_not_asking_for_one(message):
    output = "The review is done.\n\nWant me to save this review as a document in Files?\n"
    assert "did not ask for" in _sent_back(_ctx_message(message), output)


@pytest.mark.parametrize("message", [
    "Review the budget and save it as a document.",
    "Can you make a checklist from this?",
    "Create a workflow for future drafts once you've reviewed it.",
])
def test_asking_to_create_or_save_the_artifact_keeps_the_offer(message):
    output = (
        "The review is done.\n\n"
        "Would you like me to save this review as a document, make a checklist, or create a workflow?\n"
    )
    assert suppress_unsolicited_write_offers(_ctx_message(message), output) == output


def test_no_retry_left_keeps_the_offer_as_written():
    ctx = _ctx()
    ctx.retry = 3
    output = "The cap is $180,000.\n\nWant me to create a workflow for this?\n"
    assert suppress_unsolicited_write_offers(ctx, output) == output


@pytest.mark.parametrize("footer", [
    "\n\n**Sources**\n- notice.pdf, p. 2\n- budget.xlsx, Year 1\n",
    "\n\n[Source: notice.pdf, p. 2]\n",
    "\n\n[S1] [S2]\n\n",
    "\n\n---\n_Source: notice.pdf_\n",
])
def test_an_offer_before_a_sources_footer_is_still_the_closing_offer(footer):
    output = f"The proposal exceeds the cap by $20,000.\n\nWould you like me to create a workflow for future drafts?{footer}"
    assert "did not ask for" in _sent_back(_ctx(), output)


def test_a_sources_footer_alone_is_not_an_offer():
    output = "The proposal exceeds the cap by $20,000.\n\n**Sources**\n- notice.pdf, p. 2\n"
    assert suppress_unsolicited_write_offers(_ctx(), output) == output
