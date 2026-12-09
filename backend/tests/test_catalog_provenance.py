"""The provenance pill's wording, from the facts the catalog already records."""

import datetime
from types import SimpleNamespace

import pytest

from app.services import catalog_provenance as provenance
from app.services import chat_tools


def _meta(**overrides):
    base = dict(
        quality_score=None, quality_tier=None, test_case_count=0, last_validated_at=None, official_baseline_pinned_at=None,
        regression_pending_review=False, credit_name=None, credit_org=None,
    )
    return SimpleNamespace(**{**base, **overrides})


def test_an_item_measured_on_examples_is_formally_evaluated():
    pill = provenance.describe(
        kind="workflow", in_library=True, examiner_reviewed=True,
        meta=_meta(quality_score=91.0, quality_tier="excellent", test_case_count=12,
                   last_validated_at=datetime.datetime(2026, 12, 2, tzinfo=datetime.timezone.utc),
                   credit_name="Jane Doe", credit_org="University of Idaho"),
    )
    assert pill["status"] == "evaluated" and pill["headline"] == "Formally evaluated"
    assert pill["lines"] == [
        "Tested on 12 examples, last on Dec 2, 2026.",
        "It scored 91 out of 100.",
        "An examiner reviewed it before it joined the sample library.",
        "Written by Jane Doe, University of Idaho.",
    ]
    assert pill["test_cases"] == 12 and pill["credit"] == "Jane Doe, University of Idaho"


def test_a_rating_someone_typed_in_is_not_an_evaluation():
    pill = provenance.describe(kind="search_set", in_library=True, meta=_meta(quality_score=None, test_case_count=0))
    assert pill["status"] == "sample"
    assert pill["test_cases"] is None
    assert "Nobody has reported on this extraction yet. You would be among the first to try it." in pill["lines"]
    # A score with no cases behind it is not "tested on examples" either.
    assert provenance.describe(kind="workflow", in_library=True, meta=_meta(quality_score=80.0))["status"] == "sample"


def test_people_who_reported_back_are_counted_by_what_they_said():
    pill = provenance.describe(
        kind="skill", in_library=True, verdicts={"useful": 2, "needs_fixes": 1, "not_useful": 0}, changes_requested=4,
    )
    assert pill["status"] == "tried" and pill["tried_by"] == 3
    assert "3 people tried it and reported back: 2 useful as it is, 1 useful once fixed." in pill["lines"]
    assert "They asked for 4 changes." in pill["lines"]
    one = provenance.describe(kind="skill", in_library=True, verdicts={"not_useful": 1}, changes_requested=1)
    assert "1 person tried it and reported back: 1 not useful." in one["lines"]
    assert "They asked for 1 change." in one["lines"]


def test_a_regression_outranks_an_earlier_good_result():
    pill = provenance.describe(
        kind="workflow", in_library=True, verdicts={"useful": 5},
        meta=_meta(quality_score=95.0, test_case_count=8, regression_pending_review=True),
    )
    assert pill["status"] == "under_review"
    assert pill["lines"][0].startswith("Its results dropped")


def test_an_item_nobody_has_looked_at_says_so_and_points_to_the_samples():
    pill = provenance.describe(kind="workflow", in_library=False)
    assert pill["status"] == "unreviewed" and pill["headline"] == "Not yet evaluated"
    assert pill["lines"] == [
        "This workflow has not been tested on examples or tried by other offices.",
        "The sample library has starting points that have been.",
    ]


def test_a_copy_names_what_it_was_made_from_and_keeps_its_own_status():
    pill = provenance.describe(kind="workflow", in_library=False, based_on={"name": "Award setup", "in_sample_library": True})
    assert pill["status"] == "working_copy"  # the sample's evaluation is not the copy's
    assert 'A copy of the sample "Award setup".' in pill["lines"]
    own = provenance.describe(kind="workflow", in_library=False, based_on={"name": "Mine", "in_sample_library": False})
    assert 'A copy of "Mine".' in own["lines"]


def test_a_validated_item_of_your_own_counts_as_evaluated_without_an_examiner():
    pill = provenance.describe(kind="search_set", in_library=False, meta=_meta(quality_score=88.0, quality_tier="silver", test_case_count=1))
    assert pill["status"] == "evaluated"
    assert pill["lines"] == ["Tested on 1 example.", "It scored 88 out of 100."]


def test_an_item_that_tested_badly_is_not_called_formally_evaluated():
    """Being tested is not doing well: the pill and what chat is told to prefer go by the result."""
    weak = provenance.describe(kind="workflow", in_library=False, meta=_meta(quality_score=12.0, quality_tier="poor", test_case_count=1))
    assert (weak["status"], weak["headline"]) == ("weak", "Evaluated · low results")
    assert weak["lines"][:2] == [
        "Tested on 1 example.",
        "It scored 12 out of 100: wrong on many of its examples. Check its results before relying on them.",
    ]
    # A score under every configured tier carries no tier at all.
    assert provenance.describe(kind="workflow", in_library=True, meta=_meta(quality_score=30.0, test_case_count=4))["status"] == "weak"
    mixed = provenance.describe(kind="workflow", in_library=True, meta=_meta(quality_score=61.0, quality_tier="fair", test_case_count=4))
    assert (mixed["status"], mixed["headline"]) == ("mixed", "Evaluated · mixed results")
    assert "It scored 61 out of 100: right on some examples and wrong on others." in mixed["lines"]
    # Other people's good reports do not lift a low measured result.
    assert provenance.describe(
        kind="workflow", in_library=True, verdicts={"useful": 3}, meta=_meta(quality_score=12.0, test_case_count=2),
    )["status"] == "weak"


def test_an_examiner_review_is_claimed_only_when_one_is_on_record():
    """Samples that came with the site are in the library with no review behind them."""
    seeded = provenance.describe(kind="workflow", in_library=True)
    assert "It is in the sample library." in seeded["lines"]
    assert not any("examiner" in line.lower() for line in seeded["lines"])
    reviewed = provenance.describe(kind="workflow", in_library=True, examiner_reviewed=True)
    assert "An examiner reviewed it before it joined the sample library." in reviewed["lines"]
    # Not in the library: nothing is said about either.
    assert not any("library" in line and "sample library has" not in line for line in provenance.describe(kind="workflow", in_library=False, examiner_reviewed=True)["lines"])


@pytest.mark.asyncio
async def test_unknown_kinds_and_unreadable_records_give_no_pill(monkeypatch):
    assert await provenance.provenance_for("automation", "x") is None
    assert await provenance.provenance_for("workflow", "") is None

    async def broken(kind, ref):
        raise RuntimeError("database is down")

    monkeypatch.setattr(provenance, "_load", broken)
    assert await provenance.provenance_for("workflow", "6566f0f0f0f0f0f0f0f0f0f0") is None


@pytest.mark.asyncio
async def test_a_card_keeps_its_preview_with_or_without_a_pill(monkeypatch):
    preview = {"action": "run_workflow", "preview": "Run it"}

    async def none(kind, ref, viewer=None):
        return None

    monkeypatch.setattr(provenance, "provenance_for", none)
    assert await chat_tools._with_provenance(preview, "workflow", "w1") == preview

    async def some(kind, ref, viewer=None):
        return {"status": "sample", "headline": "Sample · not yet evaluated", "lines": []}

    monkeypatch.setattr(provenance, "provenance_for", some)
    out = await chat_tools._with_provenance(preview, "workflow", "w1")
    assert out["provenance"]["status"] == "sample" and out["preview"] == "Run it"
    assert "provenance" not in preview


def test_a_copy_its_office_marked_as_working_says_whose_word_that_is():
    when = datetime.datetime(2026, 12, 8, tzinfo=datetime.timezone.utc)
    team = provenance.describe(
        kind="workflow", in_library=False, based_on={"name": "Award setup", "in_sample_library": True},
        mark={"scope": "team", "by": "Rae RA", "at": when, "own": False},
    )
    assert team["status"] == "works" and team["headline"] == "Works for our office"
    assert team["lines"] == [
        'A copy of the sample "Award setup".',
        "Rae RA marked this copy as working for your office on Dec 8, 2026.",
        "That is their judgment from using it. It has not been tested on examples.",
    ]
    mine = provenance.describe(
        kind="skill", in_library=False, mark={"scope": "personal", "by": "Rae RA", "at": when, "own": True},
    )
    assert mine["headline"] == "Works for me"
    assert mine["lines"][0] == "You marked this copy as working for you on Dec 8, 2026."
    # A name that was removed reads as a teammate, never as a blank.
    unnamed = provenance.describe(kind="skill", in_library=False, mark={"scope": "team", "by": "", "at": None, "own": False})
    assert unnamed["lines"][0] == "A teammate marked this copy as working for your office."


def test_a_measured_result_outranks_an_offices_own_mark():
    pill = provenance.describe(
        kind="workflow", in_library=False, meta=_meta(quality_score=40.0, quality_tier="poor", test_case_count=5),
        mark={"scope": "team", "by": "Rae RA", "at": None, "own": True},
    )
    assert pill["status"] == "weak"
    assert "You marked this copy as working for your office." in pill["lines"]
    assert not any("has not been tested" in line for line in pill["lines"])


def test_a_copy_nobody_marked_is_a_working_copy_not_an_unreviewed_item():
    pill = provenance.describe(kind="workflow", in_library=False, based_on={"name": "Award setup", "in_sample_library": True})
    assert pill["status"] == "working_copy" and pill["headline"] == "Working copy"
    assert pill["lines"] == [
        'A copy of the sample "Award setup".',
        "Nobody has marked this copy as working yet, and it has not been tested on examples.",
    ]


def test_a_sample_says_how_many_kept_a_copy_that_works_for_them():
    one = provenance.describe(kind="workflow", in_library=True, kept_by=1)
    assert one["status"] == "tried" and one["kept_by"] == 1
    assert "One person or team saved their own copy and said it works for them." in one["lines"]
    assert not any("Nobody has reported" in line for line in one["lines"])
    three = provenance.describe(kind="workflow", in_library=True, kept_by=3)
    assert "3 people or teams saved their own copy and said it works for them." in three["lines"]


def test_after_a_report_chat_offers_a_copy_that_fits_what_they_said():
    from app.services.catalog_evaluation_prompt import after_report, evaluation_block

    assert "works_for_them=true" in after_report("useful", "workflow")
    fixes = after_report("needs_fixes", "skill")
    assert "works_for_them=false" in fixes and "update_skill" in fixes and "mark_copy_as_working" in fixes
    assert "update_extraction_fields" in after_report("needs_fixes", "search_set")
    assert after_report(None, "workflow") == ""
    block = evaluation_block({"item_kind": "workflow", "item_name": "Award setup", "status": "submitted",
                              "report": {"verdict": "needs_fixes"}})
    assert "After the report: They said it needs changes." in block
    # Nothing is offered while the interview is still running.
    running = evaluation_block({"item_kind": "workflow", "item_name": "Award setup", "status": "in_progress",
                                "report": {"verdict": "needs_fixes"}})
    assert "After the report" not in running


def test_a_mark_made_before_the_copy_was_edited_is_not_shown_as_current():
    from app.services.catalog_provenance import describe

    pill = describe(
        kind="skill", in_library=False, based_on={"name": "Budget review", "in_sample_library": True},
        mark={"scope": "team", "by": "Rae RA", "at": None, "own": False, "changed": True},
    )
    assert pill["status"] == "working_copy"
    assert pill["lines"] == [
        'A copy of the sample "Budget review".',
        "Rae RA marked this copy as working for your office.",
        "It has been changed since then, so that was about the earlier version.",
        "It has not been tested on examples.",
    ]


_DEC_2 = datetime.datetime(2026, 12, 2, tzinfo=datetime.timezone.utc)


def test_a_validated_workflow_is_evaluated_though_it_has_checks_not_test_cases():
    pill = provenance.describe(
        kind="workflow", in_library=False,
        meta=_meta(quality_score=91.0, quality_tier="excellent", test_case_count=0, last_validated_at=_DEC_2),
    )
    assert pill["status"] == "evaluated"
    assert pill["lines"] == ["Tested against its checks, last on Dec 2, 2026.", "It scored 91 out of 100."]


def test_a_pinned_baseline_does_not_make_a_low_or_missing_score_formally_evaluated():
    low = provenance.describe(
        kind="workflow", in_library=True,
        meta=_meta(quality_score=35.0, quality_tier=None, last_validated_at=_DEC_2, official_baseline_pinned_at=_DEC_2),
    )
    assert low["status"] == "weak" and low["headline"] == "Evaluated · low results"
    unscored = provenance.describe(kind="workflow", in_library=True, meta=_meta(official_baseline_pinned_at=_DEC_2))
    assert unscored["status"] == "sample"
    assert unscored["lines"][0] == "An examiner recorded the results it is checked against."


def test_an_item_most_people_did_not_find_useful_is_not_one_to_prefer():
    pill = provenance.describe(kind="workflow", in_library=True, verdicts={"not_useful": 3})
    assert pill["status"] == "not_useful" and pill["headline"] == "Tried · not found useful"
    split = provenance.describe(kind="workflow", in_library=True, verdicts={"not_useful": 1, "needs_fixes": 1})
    assert split["status"] == "tried"


def test_a_score_from_before_the_item_changed_is_said_to_be_about_an_earlier_version():
    pill = provenance.describe(
        kind="search_set", in_library=False, stale_result=True,
        meta=_meta(quality_score=92.0, quality_tier="excellent", test_case_count=6, last_validated_at=_DEC_2),
    )
    assert pill["status"] == "outdated" and pill["headline"] == "Changed since it was tested"
    assert pill["lines"][-1] == "It has been changed since it was tested, so that result is about an earlier version."


def test_reports_about_an_earlier_version_are_counted_as_that():
    lines = provenance.describe(kind="workflow", in_library=True, verdicts={"useful": 3}, earlier_version=2)["lines"]
    assert "2 of those reports were about an earlier version." in lines
    lines = provenance.describe(kind="workflow", in_library=True, verdicts={"useful": 1}, earlier_version=1)["lines"]
    assert "That report was about an earlier version." in lines


@pytest.mark.asyncio
async def test_an_evaluation_chat_shows_no_pill_so_the_evaluator_judges_for_themselves(monkeypatch):
    async def some(kind, ref, viewer=None):
        return {"status": "tried", "headline": "Tried by others", "lines": ["3 people tried it"]}

    monkeypatch.setattr(provenance, "provenance_for", some)
    preview = {"action": "run_workflow", "preview": "Run it"}
    evaluating = SimpleNamespace(deps=SimpleNamespace(user=None, conversation=SimpleNamespace(catalog_evaluation_uuid="e1")))
    assert await chat_tools._with_provenance(preview, "workflow", "w1", evaluating) == preview
    ordinary = SimpleNamespace(deps=SimpleNamespace(user=None, conversation=SimpleNamespace(catalog_evaluation_uuid=None)))
    assert "provenance" in await chat_tools._with_provenance(preview, "workflow", "w1", ordinary)
