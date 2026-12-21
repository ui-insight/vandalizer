"""Page citations on attached documents are checked against the page (#998).

``derive_document_citations`` used to turn every "p. N" the model wrote into a
chip that looked exactly like a retrieved source, checking only that page N
existed. These cases use the fictional sponsor notice from the RA usability
fixtures, split into one page per section.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.chat_service import derive_document_citations

NOTICE = (Path(__file__).parent / "fixtures" / "ra_usability_sources" / "sponsor-notice.txt").read_text()


def _notice(*, approximate: bool = False):
    """The notice with a page marker before each numbered section."""
    raw = NOTICE
    offsets = [0] + [raw.index(f"\n{n}. ") + 1 for n in (2, 3, 4)]
    markers = [
        {"kind": "page", "value": i + 1, "char_offset": off, "approximate": approximate}
        for i, off in enumerate(offsets)
    ]
    return SimpleNamespace(uuid="notice-v1", title="notice-v1.pdf", raw_text=raw, text_markers=markers)


def _chip(answer: str, doc=None) -> dict:
    chips = derive_document_citations(answer, [doc or _notice()])
    assert len(chips) == 1, chips
    return chips[0]


class TestSupportedCitations:
    @pytest.mark.parametrize("answer", [
        "The maximum direct-cost request is $180,000 (p. 3).",
        "Indirect costs may not exceed 25% of direct costs (p. 3).",
        "The sponsor deadline is November 12, 2026 at 5:00 p.m. Pacific Time (p. 2).",
        "Proposals are due Nov 12 (p. 2).",
        "Equipment purchases are not permitted (p. 3).",
        "The maximum direct-cost request is $180,000. (p. 3)",
        # Paraphrases: the wording differs, the page still says it.
        "Each university can send only one application (p. 1).",
        "The notice doesn’t say whether PIs must be citizens (p. 1).",
        "The notice does not specify a page limit for the budget justification (p. 4).",
        "The sponsor deadline is 5 p.m. Pacific on November 12 (p. 2).",
        # gpt-oss's typography (#1005 run 2): a non-breaking hyphen (U+2011)
        # inside a quoted phrase and narrow no-break spaces (U+202F). The
        # page says "direct-cost" with an ASCII hyphen.
        "The \u201cmaximum direct\u2011cost request\u201d is $180,000 (p.\u202f3).",
        "The direct\u2011cost cap is\u202f$180,000 (p. 3).",
    ])
    def test_a_claim_the_page_supports_is_found(self, answer):
        assert _chip(answer)["grounding"] == "found"

    def test_measured_page_preview_contains_supporting_and_related_evidence(self):
        chip = _chip("The direct-cost cap is $180,000 (p. 3).")
        assert "The maximum direct-cost request is $180,000." in chip["content_preview"]
        assert "25% of direct costs" in chip["content_preview"]
        assert "Equipment purchases are not permitted" in chip["content_preview"]

    def test_small_page_preview_starts_at_the_passage_and_keeps_what_follows(self):
        proposal = SimpleNamespace(
            uuid="proposal-1",
            title="proposal-draft.pdf",
            raw_text=(
                "Readiness notes\nThe project narrative and itemized budget are attached. "
                "The budget justification is not yet attached. "
                "A partner promised a letter, but a signed letter has not been received."
            ),
            text_markers=[{"kind": "page", "value": 3, "char_offset": 0}],
        )
        chip = _chip("The budget justification is not yet attached (p. 3).", proposal)
        assert chip["grounding"] == "found"
        # The viewer anchors on the preview's first words: they are the passage.
        assert chip["content_preview"].startswith("The budget justification is not yet attached.")
        assert "signed letter has not been received" in chip["content_preview"]

    def test_preview_shows_the_page_top_only_when_no_passage_is_found(self):
        from app.services.citation_grounding import evidence_preview

        page = "Readiness notes. " + "Filler sentence here. " * 60 + "The cap is $180,000."
        assert evidence_preview(page, "The cap is $180,000.") == "The cap is $180,000."
        assert evidence_preview(page, "Not on this page.").startswith("Readiness notes.")
        assert evidence_preview(page, None).endswith(" …")


class TestUnsupportedCitations:
    @pytest.mark.parametrize("answer,why", [
        ("The maximum direct-cost request is $200,000 (p. 3).", "wrong figure"),
        ("The direct-cost cap is $180,000 (p. 2).", "right figure, wrong page"),
        ("Proposals are due November 19, 2026 (p. 2).", "the amendment's date, cited to the notice"),
        ("Indirect costs are capped at 15% (p. 3).", "wrong rate"),
        ("Each campus may submit up to three proposals for a seed grant program (p. 4).", "nothing on the page"),
        # The RA test set's missing-page-limit case: the notice sets none.
        ("The budget justification is limited to 3 pages (p. 4).", "an invented limit"),
        ("The letter of support must be signed by the dean (p. 4).", "an invented signatory"),
        ("The \u201cmaximum indirect\u2011cost request\u201d is $180,000 (p. 3).", "a quote the page doesn't contain, in gpt-oss typography"),
    ])
    def test_a_claim_the_page_does_not_support_is_not_found(self, answer, why):
        chip = _chip(answer)
        assert chip["grounding"] == "not_found", why
        # The chip still opens the page, but its preview is only where to look.
        assert chip["page"] in (2, 3, 4)

    def test_a_bare_reference_has_nothing_to_check(self):
        assert _chip("See p. 4.")["grounding"] == "unchecked"

    def test_one_supported_sentence_is_enough_for_the_page(self):
        chip = _chip("The cap is $180,000 (p. 3). Equipment is not permitted (p. 3).")
        assert chip["grounding"] == "found"


class TestApproximatePages:
    def test_an_interpolated_page_also_checks_its_neighbours(self):
        """OCR page boundaries are estimates, so a claim one page off is not
        called unsupported for the estimate's error."""
        chip = _chip("The maximum direct-cost request is $180,000 (p. ~2).", _notice(approximate=True))
        assert chip["page_approximate"] is True
        assert chip["grounding"] == "found"

    def test_a_measured_page_does_not(self):
        assert _chip("The maximum direct-cost request is $180,000 (p. 2).")["grounding"] == "not_found"


class TestSentenceSplit:
    """The sentence split behind the chips and the page-label pass."""

    def test_an_initial_or_a_lettered_line_does_not_end_a_sentence(self):
        from app.services import citation_grounding as cg
        text = ("Contact Marcus T. Hollowell at NSF. Line I. Indirect Costs is $393,333. "
                "See Dr. Underbrush. Vitamin C. The end.")
        parts = [text[s:e] for s, e in cg._sentences(text)]
        assert parts == ["Contact Marcus T. Hollowell at NSF.", "Line I. Indirect Costs is $393,333.",
                         "See Dr. Underbrush.", "Vitamin C. The end."]

    def test_a_lower_case_letter_or_a_word_before_the_period_still_ends_one(self):
        from app.services import citation_grounding as cg
        text = "Pick option a. The cap is $180,000. Then it ends."
        assert len(cg._sentences(text)) == 3

    def test_abbreviated_month_before_day_does_not_split_a_sentence(self):
        from app.services import citation_grounding as cg
        text = "Supplement 1 applies on or after Dec. 8, 2025; Supplement 2 applies on or after Jan. 22, 2026. Next sentence."
        parts = [text[s:e] for s, e in cg._sentences(text)]
        assert parts == [
            "Supplement 1 applies on or after Dec. 8, 2025; Supplement 2 applies on or after Jan. 22, 2026.",
            "Next sentence.",
        ]

    def test_sentence_ending_in_abbreviated_month_before_cfr_still_splits(self):
        from app.services import citation_grounding as cg
        text = "The fiscal year begins in Oct. 2 CFR 200.405 governs allocability."
        parts = [text[s:e] for s, e in cg._sentences(text)]
        assert parts == [
            "The fiscal year begins in Oct.",
            "2 CFR 200.405 governs allocability.",
        ]
@pytest.mark.parametrize("answer", [
    "It reflects the original sponsor deadline date found in the unamended notice (p. 2).",
    "The draft has not been updated to reflect the amendment (p. 2).",
])
def test_inferential_source_relationships_are_unchecked_not_false_unsupported(answer):
    assert _chip(answer)["grounding"] == "unchecked"


def test_final_page_document_intro_inherits_deadline_and_readiness_code():
    page = (
        "# Final readiness page ## FICTIONAL QA MATERIAL Unique final-page readiness code: RA-2026-XYZZY "
        "## Sponsor deadline: November 19, 2026 at 5:00 p.m. Pacific Time."
    )
    document = SimpleNamespace(
        uuid="long-appendix",
        title="long-appendix-120-pages.pdf",
        raw_text=page,
        text_markers=[{"kind": "page", "value": 121, "char_offset": 0}],
    )
    answer = (
        "Based on the final page (page 121) of the attached document *long-appendix-120-pages.pdf*:\n"
        "Sponsor Deadline: November 19, 2026 at 5:00 p.m. Pacific Time.\n"
        "Unique Readiness Code: RA-2026-XYZZY"
    )
    chip = _chip(answer, document)
    assert chip["page"] == 121
    assert chip["grounding"] == "found"
    assert "RA-2026-XYZZY" in chip["content_preview"]
    assert "November 19, 2026" in chip["content_preview"]


def test_identify_limit_heading_inherits_the_following_source_statement():
    answer = (
        "**1. Identify the Limit**\n"
        "*   *Source:* notice-v1.pdf, p. 3\n"
        "*   *Statement:* \"The maximum direct-cost request is $180,000.\""
    )
    chip = _chip(answer)
    assert chip["page"] == 3
    assert chip["grounding"] == "found"


def _proposal():
    return SimpleNamespace(
        uuid="proposal-1",
        title="proposal-draft.pdf",
        raw_text="Direct-cost total: $200,000",
        text_markers=[{"kind": "page", "value": 2, "char_offset": 0}],
    )


def test_comparison_with_other_operand_on_another_cited_page_is_unchecked_not_false_not_found():
    answer = (
        "Your draft totals $200,000, which exceeds the $180,000 maximum (proposal-draft.pdf, p. 2). "
        "The sponsor sets that maximum direct-cost request (notice-v1.pdf, p. 3)."
    )
    chips = derive_document_citations(answer, [_proposal(), _notice()])
    chip = next(c for c in chips if c["document_uuid"] == "proposal-1")
    assert chip["grounding"] == "unchecked"
    assert "$200,000" in chip["content_preview"]


def test_comparison_whose_page_states_one_operand_is_unchecked():
    # p. 2 states the $200,000; the $180,000 may come from the question.
    chip = _chip("Your draft totals $200,000, which exceeds the $180,000 maximum (p. 2).", _proposal())
    assert chip["grounding"] == "unchecked"


@pytest.mark.parametrize("answer,page", [
    ("In Year 1, Travel is only $30,000 (p. 1).", "Year 1 Travel: $20,000"),
    ("On November 12, 2026 the cap only rises to $30,000 (p. 1).", "November 12, 2026: the cap is $20,000."),
])
def test_a_shared_year_or_date_does_not_make_a_made_up_figure_unchecked(answer, page):
    doc = SimpleNamespace(uuid="p", title="page.pdf", raw_text=page,
                          text_markers=[{"kind": "page", "value": 1, "char_offset": 0}])
    assert _chip(answer, doc)["grounding"] == "not_found"


def test_comparison_whose_page_states_none_of_its_figures_is_not_found():
    chip = _chip("Your draft totals $250,000, which exceeds the $180,000 maximum (p. 2).", _proposal())
    assert chip["grounding"] == "not_found"


@pytest.mark.parametrize("answer", [
    "Travel is only $30,000 (p. 1).",
    "Travel of $30,000 exceeds the supplies line (p. 1).",
    "Travel does not change from $30,000 (p. 1).",
])
def test_a_made_up_figure_with_a_comparison_word_is_not_found(answer):
    budget = SimpleNamespace(
        uuid="budget-1", title="budget.pdf", raw_text="Travel: $20,000. Supplies: $20,000.",
        text_markers=[{"kind": "page", "value": 1, "char_offset": 0}],
    )
    assert _chip(answer, budget)["grounding"] == "not_found"


def test_source_only_attribution_inherits_the_preceding_deadline():
    answer = (
        "**Internal Review Deadline:** November 9, 2026 at noon Pacific Time.\n"
        "    *   *Source:* The original sponsor notice [notice-v1.pdf, p. 2].\n\n"
        "The draft proposal lists an internal tracking deadline of November 12, 2026."
    )
    chip = _chip(answer)
    assert chip["page"] == 2
    assert chip["grounding"] == "found"
    assert "November 9, 2026" in chip["content_preview"]


def test_markdown_link_uuids_do_not_break_joint_page_grounding():
    proposal = SimpleNamespace(
        uuid="proposal-1",
        title="proposal-draft.pdf",
        raw_text="Direct-cost total: $200,000",
        text_markers=[{"kind": "page", "value": 2, "char_offset": 0}],
    )
    answer = (
        "The draft proposal's direct-cost total of $200,000 exceeds the $180,000 limit "
        "([proposal-draft.pdf](doc:proposal-1), p. 2; [sponsor-notice.pdf](doc:notice-v1), p. 3)."
    )
    chips = derive_document_citations(answer, [proposal, _notice()])
    assert len(chips) == 2
    assert {chip["document_uuid"] for chip in chips} == {"proposal-1", "notice-v1"}
    assert all(chip["grounding"] == "found" for chip in chips)


def test_both_items_inherits_the_deadline_and_readiness_code_from_the_prior_sentence():
    page = (
        "# Final readiness page ## FICTIONAL QA MATERIAL Unique final-page readiness code: RA-2026-XYZZY "
        "## Sponsor deadline: November 19, 2026 at 5:00 p.m. Pacific Time."
    )
    document = SimpleNamespace(
        uuid="long-appendix",
        title="long-appendix-120-pages.pdf",
        raw_text=page,
        text_markers=[{"kind": "page", "value": 121, "char_offset": 0}],
    )
    answer = (
        "The sponsor deadline is **November 19, 2026 at 5:00 p.m. Pacific Time**, "
        "and the unique readiness code is **RA-2026-XYZZY**.\n\n"
        "Both items are stated on the final page (p. 121) of the attached appendix:\n"
        "* **Sponsor deadline:** \"Sponsor deadline: November 19, 2026 at 5:00 p.m. Pacific Time.\"\n"
        "* **Readiness code:** \"FICTIONAL QA MATERIAL Unique final-page readiness code: RA-2026-XYZZY\""
    )
    chip = _chip(answer, document)
    assert chip["page"] == 121
    assert chip["grounding"] == "found"
    assert "RA-2026-XYZZY" in chip["content_preview"]
