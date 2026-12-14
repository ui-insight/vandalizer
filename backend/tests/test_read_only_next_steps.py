"""Read-only findings end at the finding, not at an unsolicited write CTA."""
from types import SimpleNamespace

import pytest

from app.services.read_only_next_steps import suppress_unsolicited_write_offers


def _ctx():
    return SimpleNamespace(partial_output=False, deps=SimpleNamespace())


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
def test_unsolicited_write_offer_is_removed(cta):
    output = f"The proposal exceeds the cap by $20,000.\n\n{cta}\n"
    cleaned = suppress_unsolicited_write_offers(_ctx(), output)
    assert cleaned == "The proposal exceeds the cap by $20,000.\n"


def test_workflow_preview_offer_and_redundant_followup_are_removed():
    output = (
        "9 fields were populated; 49 fields are not stated.\n\n"
        "If you now want to run a workflow, I can stage that preview for you. "
        "Would you like to do that instead?\n"
    )
    cleaned = suppress_unsolicited_write_offers(_ctx(), output)
    assert cleaned == "9 fields were populated; 49 fields are not stated.\n"


def test_requested_factual_next_step_is_preserved():
    output = "The direct-cost cap is $180,000.\n\nOpen the source to verify the amount.\n"
    assert suppress_unsolicited_write_offers(_ctx(), output) == output


def test_empty_viewer_options_become_the_real_next_step():
    output = "You have viewer access.\n\n**To proceed, you have two options:**\n\nWhich would you prefer?"
    cleaned = suppress_unsolicited_write_offers(_ctx(), output)
    assert "two options" not in cleaned
    assert "Which would you prefer" not in cleaned
    assert "Ask a project owner or editor" in cleaned


def test_partial_output_is_not_rewritten():
    ctx = _ctx()
    ctx.partial_output = True
    output = "Would you like me to create a workflow?"
    assert suppress_unsolicited_write_offers(ctx, output) == output
