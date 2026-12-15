"""Marker-backed worksheet citations for attached XLSX documents."""
from types import SimpleNamespace

from app.services.chat_service import (
    _compact_title,
    _display_title,
    _title_variants,
    _build_open_documents_block,
    build_document_segments,
    derive_document_citations,
)


def _workbook(uuid="book", title="proposal-budget.xlsx"):
    raw = (
        "## Draft Budget\n"
        "| Cost category | Amount USD |\n"
        "| Personnel | 120000 |\n"
        "| Travel | 30000 |\n"
        "| Supplies | 20000 |\n"
        "| Subaward | 30000 |\n"
        "| Direct-cost total | 200000 |\n"
        "| Indirect costs | 50000 |\n"
        "| Total request | 250000 |\n"
        "| Equipment | 0 |\n"
        "## Sponsor Rules\n"
        "| Rule | Value |\n"
        "| Maximum direct-cost request | 180000 |\n"
        "| Maximum indirect rate | 0.25 |\n"
    )
    markers = [
        {"kind": "sheet", "value": "Draft Budget", "char_offset": 0},
        {"kind": "sheet", "value": "Sponsor Rules", "char_offset": raw.index("## Sponsor Rules")},
    ]
    return SimpleNamespace(
        uuid=uuid, title=title, raw_text=raw, text_markers=markers,
        extraction_nonletter_ratio=0.0, text_layer_rejected=False,
    )


def test_actual_chat15_wording_produces_two_grounded_sheet_chips_without_pages():
    answer = (
        "Direct-Cost Components (from Draft Budget sheet): Personnel $120,000, Travel $30,000, "
        "Supplies $20,000, Subaward $30,000. Direct-cost total: $200,000. "
        "Indirect costs: $50,000. Total request: $250,000. Equipment: $0. "
        "The Sponsor Rules sheet lists a maximum direct-cost request of $180,000 and a maximum indirect rate of 0.25."
    )
    chips = derive_document_citations(answer, [_workbook()])
    assert [(c["document_uuid"], c["sheet"], c["grounding"]) for c in chips] == [
        ("book", "Draft Budget", "found"), ("book", "Sponsor Rules", "found"),
    ]
    assert all("page" not in c for c in chips)
    assert "Personnel" in chips[0]["content_preview"] or "Direct-cost total" in chips[0]["content_preview"]
    assert "180000" in chips[1]["content_preview"]


def test_sheet_headings_use_following_rows_and_decimal_rates_support_percentages():
    answer = (
        "Based on the attached workbook, here are the budget figures from the **\"Draft Budget\"** sheet:\n\n"
        "**Direct-Cost Components**\n"
        "* Personnel: $120,000\n"
        "* Travel: $30,000\n"
        "* Supplies: $20,000\n"
        "* Subaward: $30,000\n"
        "* Equipment: $0\n\n"
        "The **\"Sponsor Rules\"** sheet lists a maximum indirect rate of 0.25 (25%) "
        "and a maximum direct-cost request of $180,000."
    )
    chips = derive_document_citations(answer, [_workbook()])
    assert {(c["sheet"], c["grounding"]) for c in chips} == {
        ("Draft Budget", "found"), ("Sponsor Rules", "found"),
    }


def test_repeated_sheet_references_deduplicate_and_wrong_values_stay_not_found():
    answer = "Draft Budget sheet totals $200,000. Draft Budget sheet also includes Equipment $0. Sponsor Rules sheet caps costs at $150,000."
    chips = derive_document_citations(answer, [_workbook()])
    assert [(c["sheet"], c["grounding"]) for c in chips] == [
        ("Draft Budget", "found"), ("Sponsor Rules", "not_found"),
    ]


def test_unknown_sheet_and_generic_title_without_sheet_context_make_no_chip():
    assert derive_document_citations("Missing Sheet lists $200,000.", [_workbook()]) == []
    assert derive_document_citations("Draft Budget is ready for review.", [_workbook()]) == []


def test_duplicate_sheet_names_require_an_unambiguous_filename():
    first = _workbook("first", "first-budget.xlsx")
    second = _workbook("second", "second-budget.xlsx")
    answer = "Draft Budget sheet totals $200,000."
    assert derive_document_citations(answer, [first, second]) == []
    named = derive_document_citations("first-budget.xlsx, Draft Budget sheet totals $200,000.", [first, second])
    assert [(c["document_uuid"], c["sheet"], c["grounding"]) for c in named] == [("first", "Draft Budget", "found")]


def test_document_context_teaches_exact_sheet_citation_syntax():
    segments, skipped, errored, low_quality = build_document_segments([_workbook()])
    assert not skipped and not errored and not low_quality
    text = segments[0].text
    assert 'proposal-budget.xlsx, sheet "Draft Budget"' in text
    assert "Never turn a worksheet into a page" in text
    assert "## Draft Budget" in text and "## Sponsor Rules" in text


def _paged_document(uuid, title, text):
    return SimpleNamespace(
        uuid=uuid,
        title=title,
        raw_text=text,
        text_markers=[{"kind": "page", "value": 3, "char_offset": 0}],
        extraction_nonletter_ratio=0.0,
        text_layer_rejected=False,
    )


def test_compact_title_is_a_citable_identity_not_only_a_display_truncation():
    title = "chat-05-a1-1796935405139-sponsor-notice.pdf"
    compact = _compact_title(title)
    document = _paged_document(
        "notice",
        title,
        "The maximum direct-cost request is $180,000.",
    )

    assert compact == "sponsor-notice.pdf"
    assert len(compact) <= 36
    assert compact in _title_variants(title)
    segments, *_ = build_document_segments([document])
    assert f"## Document: {compact}" in segments[0].text
    assert title not in segments[0].text
    manifest = _build_open_documents_block([document])
    assert f'Document: "{compact}"' in manifest
    assert title not in manifest

    chips = derive_document_citations(
        f"The maximum direct-cost request is $180,000 [{compact}, p. 3].",
        [document],
    )
    assert [(chip["document_uuid"], chip["document_title"], chip["document_display_title"], chip["page"], chip["grounding"]) for chip in chips] == [
        ("notice", title, compact, 3, "found"),
    ]


def test_run_scoped_semantic_labels_still_fall_back_to_full_identity_on_collision():
    first_title = "chat-07-a1-1797128001379-sponsor-notice.pdf"
    second_title = "chat-07-a2-1797128001380-sponsor-notice.pdf"
    assert _compact_title(first_title) == _compact_title(second_title) == "sponsor-notice.pdf"
    first = _paged_document("first", first_title, "The first readiness code is ALPHA-101.")
    second = _paged_document("second", second_title, "The second readiness code is BETA-202.")
    assert _display_title(first, [first, second]) == first_title
    assert _display_title(second, [first, second]) == second_title


def test_duplicate_compact_labels_fall_back_to_full_identity_without_guessing():
    first_title = f"shared-prefix-123456-{'A' * 40}-sponsor-notice.pdf"
    second_title = f"shared-prefix-123456-{'B' * 40}-sponsor-notice.pdf"
    assert _compact_title(first_title) == _compact_title(second_title)
    first = _paged_document("first", first_title, "The first readiness code is ALPHA-101.")
    second = _paged_document("second", second_title, "The second readiness code is BETA-202.")

    segments, *_ = build_document_segments([first, second])
    assert f"## Document: {first_title}" in segments[0].text
    assert f"## Document: {second_title}" in segments[1].text
    manifest = _build_open_documents_block([first, second])
    assert f'Document: "{first_title}"' in manifest
    assert f'Document: "{second_title}"' in manifest

    compact = _compact_title(first_title)
    assert derive_document_citations(f"The first readiness code is ALPHA-101 [{compact}, p. 3].", [first, second]) == []
    compact_stem = compact.rsplit(".", 1)[0]
    assert derive_document_citations(f"The second readiness code is BETA-202 [{compact_stem}, p. 3].", [first, second]) == []
    chips = derive_document_citations(
        f"The first readiness code is ALPHA-101 [{first_title}, p. 3].",
        [first, second],
    )
    assert [(chip["document_uuid"], chip["document_title"], chip["document_display_title"], chip["grounding"]) for chip in chips] == [
        ("first", first_title, first_title, "found"),
    ]


def _sheets_workbook(*sections):
    raw, markers = "", []
    for name, rows in sections:
        markers.append({"kind": "sheet", "value": name, "char_offset": len(raw)})
        raw += f"## {name}\n" + "".join(f"| {label} | {value} |\n" for label, value in rows)
    return SimpleNamespace(
        uuid="book", title="budget.xlsx", raw_text=raw, text_markers=markers,
        extraction_nonletter_ratio=0.0, text_layer_rejected=False,
    )


def test_a_short_sheet_name_does_not_capture_part_of_a_longer_one():
    # "Budget" is listed first so plain dict order would match it first.
    book = _sheets_workbook(
        ("Budget", [("Personnel", 90000)]),
        ("Draft Budget", [("Personnel", 120000)]),
    )
    chips = derive_document_citations("The Draft Budget sheet lists Personnel $120,000.", [book])
    assert [(c["sheet"], c["grounding"]) for c in chips] == [("Draft Budget", "found")]


def test_year_1_is_not_matched_inside_year_10():
    book = _sheets_workbook(
        ("Year 1", [("Travel", 5000)]),
        ("Year 10", [("Travel", 9000)]),
    )
    for answer in ("The Year 10 sheet lists Travel $9,000.", "On the sheet Year 10, Travel is $9,000."):
        chips = derive_document_citations(answer, [book])
        assert [(c["sheet"], c["grounding"]) for c in chips] == [("Year 10", "found")], answer
    both = derive_document_citations(
        "The Year 1 sheet lists Travel $5,000 and the Year 10 sheet lists Travel $9,000.", [book],
    )
    assert [c["sheet"] for c in both] == ["Year 1", "Year 10"]
