"""Page chips for answers that cite several attached documents (#1011).

In the first measured RA run (#1005, gpt-oss-120b on the deployed v5 build),
8 of 12 attached-document answers had no citation chips: each had two or
three files attached, and a page chip was only made when exactly one attached
document had pages. The model named the file every time, in its own 【…】
syntax or in prose. These are those answers, verbatim, against the same
fictional sources paged the same way.
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.chat_service import derive_document_citations
from app.services.citation_grounding import normalize_citation_markup

SRC = Path(__file__).parent / "fixtures" / "ra_usability_sources"


def _doc(uuid, title, pages):
    raw, markers = "", []
    for i, page in enumerate(pages, 1):
        markers.append({"kind": "page", "value": i, "char_offset": len(raw)})
        raw += page.strip() + "\n"
    return SimpleNamespace(uuid=uuid, title=title, raw_text=raw, text_markers=markers)


def _sources():
    notice = (SRC / "sponsor-notice.txt").read_text()
    parts = re.split(r"\n(?=\d\. )", notice.strip())
    proposal = (SRC / "proposal-draft.txt").read_text()
    head, rest = proposal.split("\nDraft budget", 1)
    budget, notes = rest.split("\nReadiness notes", 1)
    return {
        "notice": _doc("notice", "sponsor-notice.pdf", [parts[0] + "\n" + parts[1]] + parts[2:]),
        "amend": _doc("amend", "sponsor-amendment.pdf", [(SRC / "sponsor-amendment.txt").read_text()]),
        "prop": _doc("prop", "proposal-draft.pdf", [head, "Draft budget" + budget, "Readiness notes" + notes]),
    }


def _chips(answer, *names):
    docs = _sources()
    chips = derive_document_citations(normalize_citation_markup(answer), [docs[n] for n in names])
    return [(c["document_uuid"], c["page"], c["grounding"]) for c in chips]


class TestAnswersFromTheMeasuredRun:
    def test_deadline_amended_cites_three_files(self):
        answer = (
            "- **November 19, 2026 at 5:00 p.m. PT** – the amendment supersedes the original deadline "
            "(see sponsor‑amendment.pdf, p. 1)【p. 1】.\n"
            "- The proposal draft (proposal‑draft.pdf, p. 1) lists an internal tracking deadline of "
            "**November 12, 2026 at 5:00 p.m. PT**, matching the original notice deadline "
            "(see sponsor‑notice.pdf, p. 2)【p. 2】."
        )
        assert _chips(answer, "notice", "amend", "prop") == [
            ("amend", 1, "found"), ("prop", 1, "found"), ("notice", 2, "found"),
        ]

    def test_internal_deadline_in_fullwidth_markup(self):
        answer = (
            "- No, the institutional review deadline stayed the same: **November 9 2026 at noon "
            "Pacific Time**【sponsor-notice.pdf†p. 2】【sponsor-amendment.pdf†p. 1】."
        )
        assert _chips(answer, "notice", "amend") == [("notice", 2, "found"), ("amend", 1, "found")]

    def test_page_then_file_in_brackets(self):
        answer = (
            "- **Budget justification** – not attached in the draft proposal [p. 3 of proposal‑draft.pdf].\n"
            "The sponsor notice lists the required items (project narrative, itemized budget, budget "
            "justification, signed letter) [p. 4 of sponsor‑notice.pdf]."
        )
        assert _chips(answer, "notice", "prop") == [("prop", 3, "found"), ("notice", 4, "found")]

    def test_a_figure_drawn_from_two_pages_cited_side_by_side(self):
        """$50,000 and $200,000 are on the proposal's budget page, 25% on the
        notice's: neither page holds the claim alone, together they do."""
        answer = (
            "- **Indirect‑cost rate used:** 25% (the proposal lists $50,000 indirect on $200,000 "
            "direct = 25%)【proposal-draft.pdf p. 2】【sponsor-notice.pdf p. 3】."
        )
        assert _chips(answer, "notice", "prop") == [("prop", 2, "found"), ("notice", 3, "found")]



class TestBarePagesWithSeveralFiles:
    """#1058: run 2 had four multi-file answers that wrote "[p. 3]" with no
    file name and got no chip. A bare page now goes to the one attached
    document whose page supports the claim, and to none otherwise."""

    def test_budget_exception_from_run_2(self):
        answer = (
            "**Answer:** No, the draft exceeds the sponsor\u2019s direct\u2011cost cap.\n\n"
            "- Sponsor notice: maximum direct\u2011cost request is **$180,000** [p. 3].\n"
            "- Proposal draft: **direct\u2011cost total $200,000** (Personnel $120k + Travel $30k + "
            "Supplies $20k + Subaward $30k) [p. 2]."
        )
        docs = _sources()
        chips = derive_document_citations(answer, [docs["notice"], docs["prop"]])
        assert [(c["document_uuid"], c["page"], c["grounding"], c.get("attribution")) for c in chips] == [
            ("notice", 3, "found", "content"), ("prop", 2, "found", "content"),
        ]

    def test_required_material_from_run_2(self):
        answer = (
            "- **Budget justification** \u2013 the draft notes that it \u201cis not yet attached\u201d (p. 3).\n"
            "- **Signed community\u2011partner letter** \u2013 a partner \u201chas promised a letter, but a "
            "signed letter has not been received\u201d (p. 3)."
        )
        assert _chips(answer, "notice", "prop") == [("prop", 3, "found")]

    def test_a_named_reference_keeps_its_named_attribution(self):
        docs = _sources()
        chips = derive_document_citations("The cap is $180,000 (sponsor-notice.pdf, p. 3).", [docs["notice"], docs["prop"]])
        assert "attribution" not in chips[0]

    def test_a_claim_two_documents_support_on_that_page_makes_no_chip(self):
        # Every fixture's first page carries the same QA header.
        assert _chips("These are fictional QA materials, not a real funding opportunity (p. 1).", "notice", "amend") == []

    def test_a_wrong_page_makes_no_chip_rather_than_a_guess(self):
        assert _chips("The direct-cost cap is $180,000 [p. 2].", "notice", "prop") == []


class TestWrongCitationsAreStillCaught:
    def test_a_wrong_figure_is_not_found_on_its_named_page(self):
        answer = "The cap is $150,000 (sponsor-notice.pdf, p. 3). The draft asks for $200,000 (proposal-draft.pdf, p. 2)."
        assert _chips(answer, "notice", "prop") == [("notice", 3, "not_found"), ("prop", 2, "found")]

    def test_the_right_fact_cited_to_the_wrong_file(self):
        assert _chips("The direct-cost cap is $180,000 (proposal-draft.pdf, p. 2).", "notice", "prop") == [
            ("prop", 2, "not_found"),
        ]

    def test_each_reference_in_one_sentence_is_judged_on_its_own_clause(self):
        answer = "The draft's $200,000 (proposal-draft.pdf, p. 2) exceeds the $180,000 cap (sponsor-notice.pdf, p. 3)."
        assert _chips(answer, "notice", "prop") == [("prop", 2, "found"), ("notice", 3, "found")]

    def test_side_by_side_pages_do_not_rescue_a_page_that_adds_nothing(self):
        """The amendment states none of these figures; citing it next to the
        budget page must not borrow the budget page's support."""
        answer = "Direct costs total $200,000 (proposal-draft.pdf, p. 2) (sponsor-amendment.pdf, p. 1)."
        assert ("amend", 1, "not_found") in _chips(answer, "prop", "amend")


@pytest.mark.parametrize("raw,expected", [
    ("Nov 12【p. 2】.", "Nov 12 (p. 2)."),
    ("Nov 9【sponsor-notice.pdf†p. 2】【sponsor-amendment.pdf†p. 1】.", "Nov 9 (sponsor-notice.pdf, p. 2) (sponsor-amendment.pdf, p. 1)."),
    ("Capped【Source: notice.pdf】", "Capped [Source: notice.pdf]"),
    ("See this【3†L4-L10】 passage.", "See this passage."),
    ("No markup (p. 2).", "No markup (p. 2)."),
])
def test_fullwidth_citation_markup_is_rewritten(raw, expected):
    assert normalize_citation_markup(raw) == expected


class TestRun4FalseAlarms:
    """#1005 run 4 (gpt-oss-120b on the deployed build): three correct
    citations marked "not found", verbatim, and the errors the fixes must
    still catch."""

    def test_semicolon_separated_citations_keep_their_own_files(self):
        answer = (
            "- No. The amendment states that while the sponsor deadline moved to November 19 2026, "
            "**the institutional review deadline stays the same**—November 9 2026 at noon Pacific Time "
            "(sponsor-amendment.pdf, p. 1; sponsor-notice.pdf, p. 2)."
        )
        assert _chips(answer, "notice", "amend") == [("amend", 1, "found"), ("notice", 2, "found")]

    def test_amendment_only_clause_is_unchecked_on_proposal_and_notice_not_false_missing(self):
        answer = (
            "The proposal matches the original November 12 deadline. "
            "That original date was superseded by the October 8 amendment. "
            "[proposal-draft.pdf, p. 1; sponsor-notice.pdf, p. 2; sponsor-amendment.pdf, p. 1]"
        )
        chips = _chips(answer, "prop", "notice", "amend")
        assert ("prop", 1, "unchecked") in chips
        assert ("notice", 2, "unchecked") in chips
        assert ("amend", 1, "found") in chips

    def test_comparison_clause_does_not_make_proposal_fact_not_found(self):
        answer = (
            "The proposal draft lists an internal tracking deadline of November 12, 2026 at "
            "5:00 p.m. Pacific Time, which matches the original sponsor deadline in the "
            "October 1 notice [proposal-draft.pdf, p. 1; sponsor-notice.pdf, p. 2]."
        )
        chips = _chips(answer, "prop", "notice")
        assert ("prop", 1, "found") in chips
        assert ("notice", 2, "found") in chips

    def test_a_percentage_worked_out_from_the_pages_amounts_is_found(self):
        answer = "- **Indirect‑cost rate used:** $50,000 ÷ $200,000 = 25% **(proposal‑draft.pdf, p. 2).**"
        assert _chips(answer, "notice", "prop") == [("prop", 2, "found")]

    def test_naming_the_document_is_not_a_claim_about_its_page(self):
        answer = "- The proposal draft does not include any documented sponsor exception (p. 3, proposal-draft.pdf)."
        assert _chips(answer, "notice", "prop") == [("prop", 3, "found")]

    @pytest.mark.parametrize("answer,why", [
        ("The rate is $50,000 ÷ $200,000 = 30% (proposal-draft.pdf, p. 2).", "a wrongly worked percentage"),
        ("The draft applies a 25% indirect rate (proposal-draft.pdf, p. 2).", "a percentage with nothing on the page to derive it from"),
        ("The cap is $180,000 (sponsor-amendment.pdf, p. 1; sponsor-notice.pdf, p. 3).", "the amendment states no cap"),
    ])
    def test_the_errors_are_still_caught(self, answer, why):
        chips = _chips(answer, "notice", "prop", "amend")
        assert any(g == "not_found" for _d, _p, g in chips), why


class TestRaQaCitationRegressions:
    @staticmethod
    def _renamed(doc, uuid, title):
        return SimpleNamespace(uuid=uuid, title=title, raw_text=doc.raw_text, text_markers=doc.text_markers)

    def test_long_plain_filenames_keep_their_own_documents_and_pages(self):
        docs = _sources()
        notice = self._renamed(docs["notice"], "notice-long", "chat-04-a2-1796933041497-sponsor-notice.pdf")
        proposal = self._renamed(docs["prop"], "prop-long", "chat-04-a2-1796933041497-proposal-draft.pdf")
        answer = (
            "The notice does not specify a page limit (chat-04-a2-1796933041497-sponsor-notice.pdf, p. 4).\n"
            "The draft budget ($200,000 direct costs) exceeds the maximum allowed ($180,000) "
            "(chat-04-a2-1796933041497-proposal-draft.pdf, p. 2; chat-04-a2-1796933041497-sponsor-notice.pdf, p. 3)."
        )
        chips = derive_document_citations(answer, [notice, proposal])
        assert {(c["document_uuid"], c["page"], c["grounding"]) for c in chips} == {
            ("notice-long", 4, "found"), ("prop-long", 2, "found"), ("notice-long", 3, "found"),
        }
        assert not any(c["document_uuid"] == "notice-long" and c["page"] == 2 for c in chips)

    def test_middle_elided_filename_tail_resolves_to_its_unique_document(self):
        docs = _sources()
        amendment = self._renamed(
            docs["amend"], "amend-long", "chat-11-a1-1797113193084-sponsor-amendment.pdf",
        )
        proposal = self._renamed(
            docs["prop"], "prop-long", "chat-11-a1-1797113193084-proposal-draft.pdf",
        )
        answer = "The amendment confirms the cap remains unchanged [nsor-amendment.pdf, p. 1]."
        chips = derive_document_citations(answer, [amendment, proposal])
        assert len(chips) == 1
        assert chips[0]["document_uuid"] == "amend-long"
        assert chips[0]["page"] == 1

    def test_extensionless_document_role_resolves_to_its_unique_document(self):
        docs = _sources()
        amendment = self._renamed(docs["amend"], "amend-long", "chat-11-a1-1797113193084-sponsor-amendment.pdf")
        proposal = self._renamed(docs["prop"], "prop-long", "chat-11-a1-1797113193084-proposal-draft.pdf")
        answer = "The sponsor amendment [p. 1] keeps the other limits unchanged."
        chips = derive_document_citations(answer, [amendment, proposal])
        assert len(chips) == 1
        assert chips[0]["document_uuid"] == "amend-long"

    def test_short_markdown_labels_and_uuid_destinations_do_not_drop_the_notice(self):
        docs = _sources()
        notice = self._renamed(docs["notice"], "7391A6A5F31F431C98E83456B27B03CA", "chat-05-a1-long-sponsor-notice.pdf")
        amendment = self._renamed(docs["amend"], "969AA0E073504CE981879F8B3700FC55", "chat-05-a1-long-sponsor-amendment.pdf")
        answer = (
            "* **Maximum direct-cost request:** $180,000\n"
            "  *Source:* \"The maximum direct-cost request is $180,000.\" "
            "([sponsor-notice.pdf, p. 3](7391A6A5F31F431C98E83456B27B03CA))\n"
            "* **Indirect-cost rate:** Up to 25% of direct costs\n"
            "  *Source:* \"Indirect costs are additional and may not exceed 25% of direct costs.\" "
            "([sponsor-notice.pdf, p. 3](7391A6A5F31F431C98E83456B27B03CA))\n"
            "The amendment ([sponsor-amendment.pdf, p. 1](969AA0E073504CE981879F8B3700FC55)) "
            "states: \"All other requirements, limits and project dates in notice-v1 remain unchanged.\""
        )
        chips = derive_document_citations(answer, [notice, amendment])
        assert {(c["document_uuid"], c["page"], c["grounding"]) for c in chips} == {
            (notice.uuid, 3, "found"), (amendment.uuid, 1, "found"),
        }

    def test_an_ambiguous_short_filename_never_falls_back_to_content(self):
        docs = _sources()
        first = self._renamed(docs["notice"], "first", "first-sponsor-notice.pdf")
        second = self._renamed(docs["notice"], "second", "second-sponsor-notice.pdf")
        answer = "The cap is $180,000 ([sponsor-notice.pdf, p. 3](not-a-uuid))."
        assert derive_document_citations(answer, [first, second]) == []

    def test_anaphoric_deadline_provenance_inherits_the_actual_date(self):
        docs = _sources()
        notice = self._renamed(docs["notice"], "notice-long", "chat-02-a1-1796932847763-sponsor-notice.pdf")
        amendment = self._renamed(docs["amend"], "amend-long", "chat-02-a1-1796932847763-sponsor-amendment.pdf")
        answer = (
            "* **Internal Review Deadline:** November 9, 2026, at noon Pacific Time.\n"
            "  *Source:* This date is stated in the original notice and confirmed as unchanged in the amendment "
            "[chat-02-a1-1796932847763-sponsor-notice.pdf, p. 2; chat-02-a1-1796932847763-sponsor-amendment.pdf, p. 1]."
        )
        chips = derive_document_citations(answer, [notice, amendment])
        assert {(c["document_uuid"], c["page"], c["grounding"]) for c in chips} == {
            ("notice-long", 2, "found"), ("amend-long", 1, "found"),
        }

    def test_source_only_lines_inherit_the_preceding_claims(self):
        docs = _sources()
        proposal = self._renamed(docs["prop"], "prop-long", "chat-06-a2-1796933101250-proposal-draft.pdf")
        notice = self._renamed(docs["notice"], "notice-long", "chat-06-a2-1796933101250-sponsor-notice.pdf")
        answer = (
            "* **Status:** A partner has promised a letter, but the draft explicitly states a signed letter has **not** been received yet.\n"
            "  *Source:* [chat-06-a2-1796933101250-proposal-draft.pdf, p. 3]\n"
            "* **Requirement:** The sponsor notice requires \"one signed community-partner letter\" to arrive with the application.\n"
            "  *Source:* [chat-06-a2-1796933101250-sponsor-notice.pdf, p. 4]"
        )
        chips = derive_document_citations(answer, [proposal, notice])
        assert {(c["document_uuid"], c["page"], c["grounding"]) for c in chips} == {
            ("prop-long", 3, "found"), ("notice-long", 4, "found"),
        }

    def test_document_metadata_uses_the_following_quote_and_bounded_ellipsis(self):
        docs = _sources()
        notice = self._renamed(docs["notice"], "notice-long", "chat-06-a1-1796933087413-sponsor-notice.pdf")
        amendment = self._renamed(docs["amend"], "amend-long", "chat-06-a1-1796933087413-sponsor-amendment.pdf")
        answer = (
            "* **Document:** *chat-06-a1-1796933087413-sponsor-notice.pdf*, p. 4\n"
            "* **Text:** \"Include... one signed community-partner letter. The letter must arrive with the application.\"\n"
            "The **sponsor-amendment.pdf** (p. 1) explicitly states that \"All other requirements... remain unchanged.\""
        )
        chips = derive_document_citations(answer, [notice, amendment])
        assert ("notice-long", 4, "found") in {(c["document_uuid"], c["page"], c["grounding"]) for c in chips}
        assert ("amend-long", 1, "found") in {(c["document_uuid"], c["page"], c["grounding"]) for c in chips}

    def test_closing_quote_and_section_label_stay_with_their_own_claims(self):
        docs = _sources()
        proposal = self._renamed(docs["prop"], "prop-long", "chat-06-a2-1796957891928-proposal-draft.pdf")
        notice = self._renamed(docs["notice"], "notice-long", "chat-06-a2-1796957891928-sponsor-notice.pdf")
        amendment = self._renamed(docs["amend"], "amend-long", "chat-06-a2-1796957891928-sponsor-amendment.pdf")
        answer = (
            "The requirement for the **signed community-partner letter** is established in the **sponsor notice** "
            "(*chat-06-a2-1796957891928-sponsor-notice.pdf*, p. 4), which lists it as required material.\n\n"
            "The fact that the letter is **missing** is established in the **proposal draft** "
            "(*chat-06-a2-1796957891928-proposal-draft.pdf*, p. 3), under \"Readiness notes,\" which states: "
            "\"A partner has promised a letter, but a signed letter has not been received.\"\n\n"
            "The **amendment** (*chat-06-a2-1796957891928-sponsor-amendment.pdf*, p. 1) does not change "
            "this requirement; it explicitly states that \"All other requirements... remain unchanged.\""
        )
        chips = derive_document_citations(answer, [notice, proposal, amendment])
        assert {(c["document_uuid"], c["page"], c["grounding"]) for c in chips} == {
            ("notice-long", 4, "found"), ("prop-long", 3, "found"), ("amend-long", 1, "found"),
        }

    def test_according_to_introduces_the_following_bulleted_quote(self):
        answer = (
            "According to the **Proposal Draft** (`proposal-draft.pdf`, p. 3), this item is currently **missing**:\n"
            "*   \"A partner has promised a letter, but a signed letter has not been received.\""
        )
        assert _chips(answer, "prop") == [("prop", 3, "found")]

    def test_a_pronoun_does_not_invent_a_numeric_anchor(self):
        answer = "The proposal draft's readiness notes confirm that \"a signed letter has not been received,\" even though a partner promised one [proposal-draft.pdf, p. 3]."
        assert _chips(answer, "prop") == [("prop", 3, "found")]

    def test_no_anchor_inference_is_unchecked_not_a_false_missing_passage(self):
        answer = "The **proposal draft** only documents the *absence* of the letter, not the requirement itself [proposal-draft.pdf, p. 3]."
        assert _chips(answer, "prop") == [("prop", 3, "unchecked")]

    def test_complete_requirement_statement_does_not_inherit_the_previous_quote(self):
        docs = _sources()
        proposal = self._renamed(docs["prop"], "prop-long", "chat-06-a1-1796957879479-proposal-draft.pdf")
        amendment = self._renamed(docs["amend"], "amend-long", "chat-06-a1-1796957879479-sponsor-amendment.pdf")
        answer = (
            "The proposal draft's readiness notes state: \"A partner has promised a letter, but a signed "
            "letter has not been received\" (*chat-06-a1-1796957879479-proposal-draft.pdf, p. 3*).\n\n"
            "The amendment does not change this requirement; it only updates the sponsor deadline "
            "(*chat-06-a1-1796957879479-sponsor-amendment.pdf, p. 1*)."
        )
        chips = derive_document_citations(answer, [proposal, amendment])
        assert ("prop-long", 3, "found") in {(c["document_uuid"], c["page"], c["grounding"]) for c in chips}
        amendment_grounding = next(c["grounding"] for c in chips if c["document_uuid"] == "amend-long")
        assert amendment_grounding in {"found", "unchecked"}

    def test_stale_unknown_filenames_do_not_fall_back_to_content(self):
        docs = _sources()
        amendment = self._renamed(docs["amend"], "actual-amendment", "chat-02-a2-1796957671252-sponsor-amendment.pdf")
        proposal = self._renamed(docs["prop"], "actual-proposal", "chat-02-a2-1796957671252-proposal-draft.pdf")
        answer = (
            "The amended deadline is November 19, 2026 [chat-02-a1-stale-sponsor-amendment.pdf, p. 1]. "
            "The draft lists November 12, 2026 [chat-02-a1-stale-proposal-draft.pdf, p. 1]."
        )
        assert derive_document_citations(answer, [amendment, proposal]) == []

    def test_an_altered_ellipsis_quotation_is_still_not_found(self):
        answer = "The amendment says \"All other requirements... removed\" (sponsor-amendment.pdf, p. 1)."
        assert _chips(answer, "amend") == [("amend", 1, "not_found")]
