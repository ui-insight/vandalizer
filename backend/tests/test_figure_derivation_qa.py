"""QA regressions for budget-derived figures and conditional arithmetic."""
import json

from app.services.figure_derivation import derive_figures
from app.services.kb_answer_grounding import calculation_formulas, unsupported_figures


SOURCES = """The maximum direct-cost request is $180,000. Indirect costs are additional and
may not exceed 25% of direct costs. Direct-cost total: $200,000. Indirect costs: $50,000.
Total request: $250,000. Equipment: $0."""


def test_conditional_indirect_cap_is_derived_not_flagged_as_general_knowledge():
    answer = """Maximum indirect on capped direct costs: $180,000 × 25% = $45,000.
    The submitted indirect amount of $50,000 is exactly 25% of the submitted $200,000 direct base.
    """
    assert unsupported_figures(answer, SOURCES) == []


def test_conditional_total_is_not_a_second_current_violation():
    answer = """If direct costs were reduced to $180,000, the 25% indirect would be capped at $45,000.
    That conditional total would be $180,000 + $45,000 = $225,000, not the current $250,000 request.
    """
    assert unsupported_figures(answer, SOURCES) == []


def test_zero_is_not_derived_by_subtracting_an_amount_from_itself():
    answer = "Equipment: $0."
    assert derive_figures(answer, {30000.0, 200000.0}, set()) == []


def test_explicit_source_zero_supports_money_and_percent_but_absence_does_not():
    assert unsupported_figures("Equipment: $0. Rate: 0%.", "Equipment 0; rate 0") == []
    assert unsupported_figures("Equipment: $0.", "No equipment amount is stated") == ["$0"]


def test_a_zero_on_another_line_does_not_support_this_lines_zero():
    assert unsupported_figures("Equipment: $0.", "Subawards 0\nTravel 5000") == ["$0"]
    assert unsupported_figures("Equipment: $0.", "| Subawards | 0 |\n| Equipment | 12000 |") == ["$0"]
    # No label at all: a stray zero anywhere is not support.
    assert unsupported_figures("The remaining balance is $0.", "Page 0 of the appendix") == ["$0"]
    # The same line stated as zero still is, in a table or prose.
    assert unsupported_figures("Equipment: $0.", "| Equipment | 0 |") == []
    assert unsupported_figures("Subawards are $0.", "Travel 5000; Subawards 0") == []
    assert unsupported_figures("The indirect rate is 0%.", "Indirect rate 0") == []


def test_a_zero_after_another_figure_in_its_row_keeps_the_rows_label():
    row = "| Cost | Year 1 | Year 2 |\n| Equipment | $12,000 | 0 |"
    answer = "Equipment is $12,000 in Year 1 and $0 in Year 2."
    assert unsupported_figures(answer, row) == []
    assert unsupported_figures("Travel is $12,000 in Year 1 and $0 in Year 2.", row) == ["$0"]
    assert unsupported_figures("Equipment: $0.", "Subawards 0") == ["$0"]


def test_zero_money_does_not_borrow_a_small_ratio_formula():
    ratio = json.dumps({"steps": [{
        "label": "Indirect rate", "expression": "50000 / 200000", "result": "0.25",
    }]})
    zero = json.dumps({"steps": [{
        "label": "Equipment", "expression": "0", "result": "0",
    }]})
    assert calculation_formulas(["$0"], [ratio]) == {}
    assert calculation_formulas(["$0"], [zero]) == {"$0": "Equipment: 0 = 0"}


def test_an_explicit_zero_for_another_line_does_not_back_this_lines_zero():
    assert unsupported_figures("Equipment: $0.", "Subawards: $0") == ["$0"]
    assert unsupported_figures("Equipment: 0%.", "Subawards: 0%") == ["0%"]
    assert unsupported_figures("Equipment: $0.", "Equipment: $0") == []
    assert unsupported_figures("Equipment: 0%.", "Equipment: 0%") == []
    # A zero term in a sum names no line; an explicit $0 in the source backs it.
    assert unsupported_figures("$120,000 + $0 = $120,000", "Personnel $120,000\nEquipment $0") == []
    assert unsupported_figures("$120,000 + $0 = $120,000", "Personnel $120,000\nEquipment 0") == ["$0"]


def test_the_answers_zero_is_labelled_by_its_own_line():
    answer = "Subawards are listed below.\nEquipment: $0"
    assert unsupported_figures(answer, "Subawards 0") == ["$0"]
    assert unsupported_figures("Subawards are listed below. Equipment: $0", "Subawards 0") == ["$0"]


def test_a_large_single_line_result_full_of_zeros_is_checked_quickly():
    import time

    rows = ",".join(f'{{"field_{i}": 0, "count": 10{i}}}' for i in range(20000))
    blob = "[" + rows + ', {"equipment": 0}]'
    assert len(blob) > 500_000
    start = time.perf_counter()
    assert unsupported_figures("Equipment: $0.", blob) == []
    assert unsupported_figures("Personnel: $0.", blob) == ["$0"]
    assert time.perf_counter() - start < 2.0
