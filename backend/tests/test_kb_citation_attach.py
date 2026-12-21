"""An uncited claim in a knowledge-base answer is given the passage that
holds it, when one source holds it outright (kb_citation_attach)."""

from app.services import kb_citation_attach as A

POOL = [
    {"ref": 1, "label": "Subpart E—Cost Principles · § 200.421 · part 3", "chunk_id": "c1",
     "content": "(e) Unallowable advertising and public relations costs include the following: (1) All advertising "
                "and public relations costs other than as specified in paragraphs (b) and (d); (3) Costs of promotional "
                "items and memorabilia, including models, gifts, and souvenirs;"},
    {"ref": 2, "label": "Subpart E—Cost Principles · § 200.475 · part 2", "chunk_id": "c2",
     "content": "(e) Commercial air travel. (1) Airfare costs in excess of the basic least expensive unrestricted "
                "accommodations class offered by commercial airlines are unallowable except when such accommodations "
                "would require circuitous routing, require travel during unreasonable hours, or excessively prolong "
                "travel. The recipient must justify and document these conditions."},
    {"ref": 3, "label": "Subpart E—Cost Principles · § 200.475 · part 3", "chunk_id": "c3",
     "content": "(2) Unless a pattern of avoidance is detected, the Federal Government will generally not question a "
                "recipient's determinations that customary standard airfare or other discount airfare is unavailable."},
]
CLAIM = ("- Costs of promotional items and memorabilia, including gifts and souvenirs, are unallowable public "
         "relations costs.")


def test_an_uncited_claim_gets_the_passage_that_holds_it():
    text, rec = A.attach_citations(CLAIM, POOL)
    assert text.endswith("are unallowable public relations costs [Source: Subpart E—Cost Principles · § 200.421 · part 3].")
    assert rec["attached"][0]["ref"] == 1 and rec["claims"] == 1 and rec["changed"] is True


def test_a_sentence_that_already_cites_is_left_alone():
    for answer in ("Promotional items and memorabilia are unallowable [Source: Subpart E—Cost Principles · § 200.421 · part 3].",
                   "Promotional items and memorabilia are unallowable. [Source: Subpart E—Cost Principles · § 200.421 · part 3]",
                   "Promotional items and memorabilia are unallowable. [Source filename: Subpart E—Cost Principles; § 200.421; page not supplied]",
                   "Promotional items and memorabilia, including gifts and souvenirs, are unallowable [S1].",
                   "Promotional items and memorabilia, including gifts and souvenirs, are unallowable. [S1]",
                   "Promotional items and memorabilia, including gifts and souvenirs, are unallowable [S1, S3]."):
        text, rec = A.attach_citations(answer, POOL)
        assert text == answer and rec["claims"] == 0 and rec["changed"] is False


def test_abbreviated_month_in_date_is_not_split_by_attached_citation():
    pool = [{
        "ref": 1,
        "label": "NSF PAPPG — Supplement 2 · part 1",
        "chunk_id": "s2",
        "content": "Supplement 2 takes effect for awards made on or after Jan. 22, 2026.",
    }]
    answer = "Supplement 2 takes effect for awards made on or after Jan. 22, 2026."
    text, rec = A.attach_citations(answer, pool)
    assert "Jan [" not in text
    assert text.endswith("Jan. 22, 2026 [Source: NSF PAPPG — Supplement 2 · part 1].")
    assert rec["changed"] is True


def test_post_period_citation_does_not_suppress_citation_for_following_uncited_sentence():
    for answer in (
        "Promotional items and memorabilia are unallowable. [Source: Subpart E—Cost Principles · § 200.421 · part 3] "
        "Airfare above the basic least expensive unrestricted accommodations class is unallowable unless it "
        "would require circuitous routing or excessively prolong travel.",
        "Promotional items and memorabilia are unallowable. [Source: Subpart E—Cost Principles · § 200.421 · part 3] [S1] "
        "Airfare above the basic least expensive unrestricted accommodations class is unallowable unless it "
        "would require circuitous routing or excessively prolong travel.",
    ):
        text, rec = A.attach_citations(answer, POOL)
        assert text.count("§ 200.421 · part 3") == 1
        assert text.endswith("[Source: Subpart E—Cost Principles · § 200.475 · part 2].")
        assert rec["changed"] is True and len(rec["attached"]) == 1


def test_citation_used_as_subject_of_next_sentence_does_not_suppress_previous_claim():
    answer = (
        "Costs of promotional items and memorabilia, including gifts and souvenirs, are unallowable public relations costs. "
        "[Source: Subpart E—Cost Principles · § 200.475 · part 2] defines commercial airfare limits."
    )
    text, rec = A.attach_citations(answer, POOL)
    assert "public relations costs [Source: Subpart E—Cost Principles · § 200.421 · part 3]." in text
    assert rec["changed"] is True


def test_a_claim_several_sources_hold_about_equally_is_not_attached():
    pool = POOL + [{"ref": 4, "label": "Subpart D · § 200.318 · part 1", "chunk_id": "c4",
                    "content": "Costs of promotional items and memorabilia, including gifts and souvenirs, are "
                               "unallowable public relations costs under the procurement standards."}]
    text, rec = A.attach_citations(CLAIM, pool)
    assert "[Source:" not in text and rec["ambiguous"] == 1


def test_two_passages_cited_the_same_way_are_one_citation():
    answer = ("Airfare above the basic least expensive unrestricted accommodations class is unallowable unless it "
              "would require circuitous routing or excessively prolong travel.")
    text, rec = A.attach_citations(answer, POOL)
    assert text.endswith("[Source: Subpart E—Cost Principles · § 200.475 · part 2].")
    assert rec["attached"][0]["ref"] == 2


def test_a_thin_match_stays_uncited_under_the_bar():
    text, rec = A.attach_citations("The recipient must justify airfare choices carefully every time.", POOL)
    assert "[Source:" not in text


def test_headings_questions_negatives_and_summaries_are_skipped():
    answer = ("**Advertising costs:**\nIs business class allowable?\nThe passages do not state a per diem for "
              "memorabilia purchases.\nIn short, promotional items and memorabilia including gifts and souvenirs "
              "are unallowable public relations costs.")
    text, rec = A.attach_citations(answer, POOL)
    assert text == answer and rec["claims"] == 0


def test_a_bare_list_number_the_splitter_leaves_alone_gets_no_citation():
    # "3." ends a sentence for the splitter; its number alone must not be matched to a passage's "(3)".
    answer = ("Direct charging is appropriate only when:\n  1. The services are integral to the award.\n"
              "  3. The costs are not also recovered as indirect costs.")
    text, rec = A.attach_citations(answer, POOL)
    assert "3 [Source:" not in text and "1 [Source:" not in text
    assert all(a["sentence"].strip() not in ("1", "3") for a in rec["attached"])


def test_the_step_is_on_unless_chat_config_turns_it_off():
    default = {"min_share": A.MIN_SHARE, "anchored_min_share": A.ANCHORED_MIN_SHARE, "margin": A.MARGIN,
               "checker": True}
    assert A.config(None) == default and A.config({"chat_config": {}}) == default
    assert A.config({"chat_config": {"kb_citation_attach_enabled": False}}) is None
    cfg = A.config({"chat_config": {"kb_citation_attach_min_share": "0.8", "kb_citation_attach_margin": "x",
                                    "kb_citation_attach_checker_enabled": False}})
    assert cfg == {**default, "min_share": 0.8, "checker": False}


def test_section_of_names_what_the_reader_sees():
    assert A.section_of("Subpart E—Cost Principles · § 200.475 · part 3") == "subpart e—cost principles · § 200.475"
    # The check's labels: a pre-fetched snippet's number, and the count that keeps two equal labels apart.
    assert A.section_of("S3 · PAPPG.pdf, p. 54") == "pappg.pdf, p. 54"
    assert A.section_of("PAPPG.pdf, p. 54 (2)") == "pappg.pdf, p. 54"


# --- in chat: the check's passages, written back the way the model cites them

PREFETCHED = {1: {"content": POOL[0]["content"], "lead_in": None}}
TOOL_TEXTS = {2: POOL[1]["content"]}
CITATIONS = [
    {"ref": 1, "cite_label": "Uniform Guidance.pdf, p. 112", "document_title": "Uniform Guidance.pdf"},
    {"ref": 2, "cite_label": "Uniform Guidance.pdf, p. 140", "document_title": "Uniform Guidance.pdf"},
    # A web page in the same list carries no number and is never one of the check's passages.
    {"cite_label": "Promotional items", "url": "https://example.test/promotional-items"},
]
AIRFARE = ("Airfare above the basic least expensive unrestricted accommodations class is unallowable unless it "
           "would require circuitous routing or excessively prolong travel.")


def test_chat_cites_a_prefetched_snippet_by_number_and_a_search_result_by_name():
    from app.services import chat_service

    answer = CLAIM + "\n- " + AIRFARE
    text, rec = chat_service._attach_kb_citations(answer, PREFETCHED, CITATIONS, TOOL_TEXTS, None, None)
    assert "relations costs [S1]." in text
    assert "prolong travel [Source: Uniform Guidance.pdf, p. 140]." in text
    assert "S1 ·" not in text and rec["changed"] is True and len(rec["attached"]) == 2


def test_chat_leaves_the_answer_as_written_when_off_without_kb_passages_or_when_the_pass_raises(monkeypatch):
    from app.services import chat_service

    off = {"chat_config": {"kb_citation_attach_enabled": False}}
    assert chat_service._attach_kb_citations(CLAIM, PREFETCHED, CITATIONS, {}, None, off) == (CLAIM, None)
    assert chat_service._attach_kb_citations(CLAIM, {}, CITATIONS[2:], {}, None, None) == (CLAIM, None)
    # Nothing attached: the answer keeps its own citation form, "(S1)" included.
    answer = "Something unrelated to any passage at all, cited loosely (S1)."
    text, rec = chat_service._attach_kb_citations(answer, PREFETCHED, CITATIONS, {}, None, None)
    assert text == answer and rec is not None and rec["changed"] is False
    monkeypatch.setattr(A, "attach_citations", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert chat_service._attach_kb_citations(CLAIM, PREFETCHED, CITATIONS, {}, None, None) == (CLAIM, None)


# --- the answer check's picks

PARAPHRASE = "- So, gifts and souvenirs bought to promote the program cannot be charged to the award."
CHECKED = [{"label": p["label"], "content": p["content"], "lead_in": None} for p in POOL]


def _record(first, second=None, sentences=None):
    checks = [{"model": "qwen", "labels": first}]
    if second is not None:
        checks.append({"model": "kimi", "labels": second})
    return {"version": 1, "sentences": sentences or [PARAPHRASE, "Is business class allowable?"],
            "passages": len(POOL), "checks": checks}


def test_a_checker_pick_cites_the_paraphrase_the_lexical_test_cannot():
    assert A.attach_citations(PARAPHRASE, POOL)[0] == PARAPHRASE
    picks = A.checker_picks(_record([{"n": 1, "label": "ok", "passage": 1, "why": "P1 (3)"}]), CHECKED)
    assert picks == {A._key(PARAPHRASE): POOL[0]["label"]}
    text, rec = A.attach_citations(PARAPHRASE, POOL, picks=picks)
    assert text.endswith("cannot be charged to the award [Source: Subpart E—Cost Principles · § 200.421 · part 3].")
    assert rec["by_checker"] == 1 and rec["checker_picks"] == 1 and rec["attached"][0]["via"] == "checker"


def test_a_pick_the_second_checker_disputes_or_an_unsupported_label_gives_nothing():
    first = [{"n": 1, "label": "ok", "passage": 1}]
    assert A.checker_picks(_record(first, [{"n": 1, "label": "contradicted", "passage": 2}]), CHECKED) == {}
    assert A.checker_picks(_record(first, [{"n": 1, "label": "ok", "passage": 3}]), CHECKED) != {}
    assert A.checker_picks(_record([{"n": 1, "label": "unsupported", "passage": None}]), CHECKED) == {}
    assert A.checker_picks(_record([{"n": 1, "label": "ok", "passage": 9}]), CHECKED) == {}
    assert A.checker_picks({"outcome": "not_checked"}, CHECKED) == {} and A.checker_picks(None, CHECKED) == {}


def test_a_pick_on_a_question_or_a_cited_sentence_is_not_used():
    picks = A.checker_picks(_record([{"n": 1, "label": "ok", "passage": 1}, {"n": 2, "label": "ok", "passage": 2}]),
                            CHECKED)
    answer = "Is business class allowable?\n" + PARAPHRASE[:-1] + " [Source: Subpart E—Cost Principles · § 200.475 · part 2]."
    text, rec = A.attach_citations(answer, POOL, picks=picks)
    assert text == answer and rec["by_checker"] == 0


def test_a_pick_names_the_passage_by_label_or_as_cited_and_otherwise_defers_to_the_lexical_test():
    key = A._key(PARAPHRASE)
    text, rec = A.attach_citations(PARAPHRASE, POOL, picks={key: "Subpart E—Cost Principles · § 200.421 · part 9"})
    assert rec["attached"][0]["ref"] == 1 and rec["attached"][0]["via"] == "checker"
    text, rec = A.attach_citations(PARAPHRASE, POOL, picks={key: "Somewhere else · § 1.1"})
    assert text == PARAPHRASE and rec["by_checker"] == 0


def test_chat_uses_the_check_record_on_the_passages_it_numbered_unless_the_picks_are_off():
    from app.services import chat_service

    # The check numbered the pre-fetched snippet P1 and the search result P2, as turn_passages lists them.
    record = _record([{"n": 1, "label": "ok", "passage": 1}], sentences=[PARAPHRASE])
    text, rec = chat_service._attach_kb_citations(PARAPHRASE, PREFETCHED, CITATIONS, TOOL_TEXTS, record, None)
    assert text.endswith("charged to the award [S1].") and rec["by_checker"] == 1
    record = _record([{"n": 1, "label": "ok", "passage": 2}], sentences=[PARAPHRASE])
    text, rec = chat_service._attach_kb_citations(PARAPHRASE, PREFETCHED, CITATIONS, TOOL_TEXTS, record, None)
    assert text.endswith("charged to the award [Source: Uniform Guidance.pdf, p. 140].")
    off = {"chat_config": {"kb_citation_attach_checker_enabled": False}}
    text, rec = chat_service._attach_kb_citations(PARAPHRASE, PREFETCHED, CITATIONS, TOOL_TEXTS, record, off)
    assert text == PARAPHRASE and rec["checker_picks"] == 0
    assert chat_service._attach_kb_citations(PARAPHRASE, PREFETCHED, CITATIONS, TOOL_TEXTS, None, None)[0] == PARAPHRASE


def test_post_period_short_locator_before_citation_is_not_duplicated():
    pool = [{
        "ref": 1,
        "label": "NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration · part 1",
        "chunk_id": "pappg-7-1",
        "content": "The recipient has full responsibility for conducting the project and for its results.",
    }]
    for answer in (
        "The recipient has full responsibility for conducting the project and for its results. "
        "*Ch. VII.A.1* · [Source: NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration, part 1]",
        "The recipient has full responsibility for conducting the project and for its results. "
        "*Ch. VII.A.1:* [Source: NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration, part 1]",
        "The recipient has full responsibility for conducting the project and for its results. "
        "§ 200.421(e) · [Source: NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration, part 1]",
        "The recipient has full responsibility for conducting the project and for its results. "
        "**Source:** [**Source:** NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration, part 1]",
        "The recipient has full responsibility for conducting the project and for its results. "
        "Subpart E · [Source: NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration, part 1]",
        "The recipient has full responsibility for conducting the project and for its results. "
        "Appendix A · [Source: NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration, part 1]",
    ):
        text, rec = A.attach_citations(answer, pool)
        assert text == answer and rec["changed"] is False and rec["claims"] == 0


def test_prose_sentence_and_appositive_subject_are_not_mistaken_for_trailing_locator():
    for answer in (
        "Costs of promotional items and memorabilia, including gifts and souvenirs, are unallowable public relations costs. "
        "Section 200.475 limits airfare costs [Source: Subpart E—Cost Principles · § 200.475 · part 2].",
        "Costs of promotional items and memorabilia, including gifts and souvenirs, are unallowable public relations costs. "
        "Part 200, [Source: Subpart E—Cost Principles · § 200.475 · part 2], sets airfare limits.",
        "Costs of promotional items and memorabilia, including gifts and souvenirs, are unallowable public relations costs. "
        "Section 200.475: [Source: Subpart E—Cost Principles · § 200.475 · part 2], OMB limits airfare.",
        "Costs of promotional items and memorabilia, including gifts and souvenirs, are unallowable public relations costs. "
        "Section 200.475: [Source: Subpart E—Cost Principles · § 200.475 · part 2] NSF limits airfare.",
        "Costs of promotional items and memorabilia, including gifts and souvenirs, are unallowable public relations costs. "
        "Parts — [Source: Subpart E—Cost Principles · § 200.475 · part 2]",
    ):
        text, rec = A.attach_citations(answer, POOL)
        assert "public relations costs [Source: Subpart E—Cost Principles · § 200.421 · part 3]." in text
        assert rec["changed"] is True


def test_trailing_locator_regex_is_linear_time_and_does_not_steal_across_lines():
    import time
    from app.services import chat_claim_check as cc

    # Adversarial ReDoS inputs must complete in well under 50ms even at n=40 / N=30000.
    from app.services import kb_grounding as kg
    adversarial = " Sec. 1" + ".I" * 40 + " foo"
    long_underscores = "a" + "_" * 30000 + "b"
    t0 = time.monotonic()
    assert A._TRAILING_CITE_RE.match(adversarial) is None
    assert cc._TRAILING_LOCATOR_RE.match(adversarial) is None
    assert kg._norm_citation(long_underscores) == long_underscores
    assert (time.monotonic() - t0) < 0.05

    sources = [
        {"document_title": "Subpart E—Cost Principles", "label": "Subpart E—Cost Principles · § 200.421 · part 3", "content": "Promotional items"},
        {"document_title": "Subpart E—Cost Principles", "label": "Subpart E—Cost Principles · § 200.475 · part 2", "content": "Airfare"},
    ]
    # Must never steal citations across lines/paragraphs or when opening next sentence as subject.
    cross_line = (
        "The recipient has full responsibility for conducting the project.\n"
        "Section 200.475: [Source: Subpart E—Cost Principles · § 200.475 · part 2] limits airfare."
    )
    claims = cc.cited_claims(cross_line, sources)
    assert all("full responsibility" not in c.statement.text for c in claims)

    for same_line_subj in (
        "Promotional items are unallowable. Section 200.475 — "
        "[Source: Subpart E—Cost Principles · § 200.475 · part 2] defines airfare limits.",
        "Promotional items are unallowable. Section 200.475: "
        "[Source: Subpart E—Cost Principles · § 200.475 · part 2], OMB limits airfare.",
        "Promotional items are unallowable. Section 200.475: "
        "[Source: Subpart E—Cost Principles · § 200.475 · part 2] NSF limits airfare.",
    ):
        claims_subj = cc.cited_claims(same_line_subj, sources)
        assert all("Promotional items" not in c.statement.text for c in claims_subj), same_line_subj

    # Sentence 1's post-period citation (with or without locator) must never leak onto uncited sentence 2.
    for two_sent in (
        "Promotional items and memorabilia are unallowable. "
        "*Ch. VII.A.1:* [Source: Subpart E—Cost Principles · § 200.421 · part 3] "
        "Airfare costs in excess of basic economy are unallowable.",
        "Promotional items and memorabilia are unallowable. "
        "[Source: Subpart E—Cost Principles · § 200.421 · part 3] "
        "Airfare costs in excess of basic economy are unallowable.",
    ):
        two_claims = cc.cited_claims(two_sent, sources)
        assert len(two_claims) == 1 and "Promotional items" in two_claims[0].statement.text, two_sent
        assert two_claims[0].sources == [0]
        assert all("Airfare" not in c.statement.text for c in two_claims)

    # Same-line second sentence with its own citation keeps ONLY its own source and preserves snake_case filenames.
    both_cited = (
        "Costs of promotional items and memorabilia, including gifts and souvenirs, are unallowable public relations costs. "
        "Source: [Source: Subpart E—Cost Principles · § 200.421 · part 3] "
        "See my_budget_policy.pdf for airfare limits [Source: Subpart E—Cost Principles · § 200.475 · part 2]."
    )
    both_claims = cc.cited_claims(both_cited, sources)
    assert len(both_claims) == 2
    assert both_claims[0].sources == [0]
    assert both_claims[1].sources == [1] and "my_budget_policy.pdf" in both_claims[1].statement.text

    # Source: [Source: ...] followed by a second sentence on the same line must not be duplicated by attach_citations.
    source_two_text, source_two_rec = A.attach_citations(both_cited, POOL)
    assert source_two_text == both_cited and source_two_rec["changed"] is False

    # Subpart E trailing locator at end of line attaches cleanly to the claim without creating a garbage claim.
    subpart_e = (
        "Airfare costs in excess of basic economy are unallowable. "
        "Subpart E · [Source: Subpart E—Cost Principles · § 200.475 · part 2]"
    )
    subpart_claims = cc.cited_claims(subpart_e, sources)
    assert len(subpart_claims) == 1 and "Airfare" in subpart_claims[0].statement.text
    assert subpart_claims[0].sources == [1]


def test_claim_check_and_grounding_match_bold_italic_and_parenthetical_omission():
    from app.services import chat_claim_check as cc
    from app.services import kb_answer_grounding as kag
    from app.services import kb_grounding as kg

    sources = [
        {
            "ref": 1,
            "document_title": "NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration",
            "label": "NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration · part 1",
            "content": "The recipient has full responsibility for conducting the project and for its results.",
        },
        {
            "ref": 2,
            "document_title": "NSF PAPPG (NSF 24-1) — Chapter X: Allowability of Costs",
            "label": "NSF PAPPG (NSF 24-1) — Chapter X: Allowability of Costs · part 8",
            "content": "Equipment identified in the approved NSF budget is authorized.",
        },
        {
            "ref": 3,
            "document_title": "my_budget_policy.pdf",
            "label": "my_budget_policy.pdf · p. 2",
            "page": 2,
            "content": "Budget policy page 2.",
        },
        {
            "ref": 4,
            "document_title": "Subpart E—Cost Principles",
            "label": "Subpart E—Cost Principles · § 200.439",
            "content": "§ 200.439 Equipment and other capital expenditures.",
        },
    ]
    assert kg.match_source_index("**Source:** **NSF PAPPG — Chapter X: Allowability of Costs**, part 8", sources) == 1
    assert kg.match_source_index("Source: _NSF PAPPG — Chapter X: Allowability of Costs_, part 8", sources) == 1
    assert kg.match_source_index("Source: _Subpart E_—_Cost Principles_, § 200.439", sources) == 3
    assert kg.match_source_index('Source: "_Subpart E—Cost Principles_", § 200.439', sources) == 3
    assert kg.match_source_index("Source: _Subpart E_·_§ 200.439_", sources) == 3
    assert kg.match_source_index("Source: my_budget_policy.pdf, p. 2", sources) == 2
    assert kg.match_source_index("Source: NSF PAPPG (NSF 23-1) — Chapter X: Allowability of Costs, part 8", sources) is None
    # Long (>40 char) conflicting parenthetical must also be rejected.
    assert kg.match_source_index(
        "Source: NSF PAPPG — Chapter X: Allowability of Costs (NSF 23-1 Previous Version Effective January 2023), part 8",
        sources,
    ) is None
    # Short stripped title must never substring-match an unrelated document title.
    short_title_src = [{"document_title": "Policy (Rev 2)", "label": "Policy (Rev 2) · p. 1", "page": 1}]
    assert kg.match_source_index("Source: University Travel Policy, p. 1", short_title_src) is None
    # Page-filter parity: primary title match on wrong page must not fall back to a parenthesized edition.
    page_parity_src = [
        {"document_title": "NSF PAPPG — Chapter X", "label": "NSF PAPPG — Chapter X · p. 5", "page": 5},
        {"document_title": "NSF PAPPG (NSF 24-1) — Chapter X", "label": "NSF PAPPG (NSF 24-1) — Chapter X · p. 12", "page": 12},
    ]
    assert kg.match_source_index("Source: NSF PAPPG — Chapter X · p. 12", page_parity_src) is None
    # Ambiguous when two editions of the same chapter are present (even on different pages).
    paged_editions = [
        {"document_title": "NSF PAPPG (NSF 24-1) — Chapter X", "label": "NSF PAPPG (NSF 24-1) — Chapter X · p. 12", "page": 12},
        {"document_title": "NSF PAPPG (NSF 23-1) — Chapter X", "label": "NSF PAPPG (NSF 23-1) — Chapter X · p. 5", "page": 5},
    ]
    assert kg.match_source_index("Source: NSF PAPPG — Chapter X · p. 12", paged_editions) is None

    # Parity with unmatched_citations, used_snippet_refs (including mixed multi-citation brackets), and [S11; **Source filename:** ...].
    assert kg.unmatched_citations("Claim [NSF PAPPG — Chapter VII: Award Administration · part 1].", sources) == []
    assert kag.used_snippet_refs("Claim [**Source:** **NSF PAPPG — Chapter VII: Award Administration**, part 1].", sources) == [1]
    assert kag.used_snippet_refs("Claim [Source: NSF PAPPG — Chapter VII: Award Administration, part 1].", sources) == [1]
    assert kag.used_snippet_refs(
        "Both apply [Source: Subpart E—Cost Principles · § 200.439; **NSF PAPPG — Chapter VII: Award Administration**, part 1].",
        sources,
    ) == [1, 4]
    assert cc._citation_targets("S11; **Source filename:** Subpart E—Cost Principles; § 200.439", sources) == [3]

    faq = (
        "The recipient has full responsibility for conducting the project and for its results. "
        "*Ch. VII.A.1:* [**Source:** _NSF PAPPG — Chapter VII: Award Administration_, part 1]"
    )
    claims = cc.cited_claims(faq, sources)
    assert len(claims) == 1 and claims[0].sources == [0]
