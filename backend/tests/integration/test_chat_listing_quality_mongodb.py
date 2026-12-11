"""Chat's template and workflow listings read quality from real records.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_chat_listing_quality_mongodb.py

Asked which templates and workflows had quality scores, chat checked them one
at a time and ran out of tool calls. The listings now carry each item's
quality, read the way its quality card reads it.
"""

import datetime
import os
from unittest.mock import MagicMock

import pytest

from app.models.search_set import SearchSet
from app.models.validation_run import SMOKE_TEST_SOURCE, ValidationRun
from app.models.verification import VerifiedItemMetadata
from app.models.workflow import Workflow
from app.services.chat_tools import _listing_qualities, get_quality_info, list_extraction_sets, list_workflows

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]

T0 = datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)


def _context(user_id="u1", team_id="t1"):
    ctx = MagicMock()
    ctx.deps.user_id = user_id
    ctx.deps.team_id = team_id
    ctx.deps.conversation = None
    return ctx


async def _run(kind, item_id, score, day, source=None):
    await ValidationRun(item_kind=kind, item_id=item_id, run_type="extraction", score=score, user_id="u1",
                        source=source, created_at=T0 + datetime.timedelta(days=day)).insert()


async def test_quality_follows_the_quality_card(mongo_client):
    # Newest real run wins; a newer smoke test does not count.
    await _run("search_set", "ss-run", 60, 1)
    await _run("search_set", "ss-run", 92, 7)
    await _run("search_set", "ss-run", 10, 9, source=SMOKE_TEST_SOURCE)
    # A measured catalog score outranks the runs, as on the card.
    await VerifiedItemMetadata(item_kind="search_set", item_id="ss-meta", quality_score=88.0, quality_tier="good",
                               last_validated_at=T0).insert()
    await _run("search_set", "ss-meta", 40, 3)
    # A tier with no score is the author's claim, and the item is untested.
    await VerifiedItemMetadata(item_kind="search_set", item_id="ss-claim", quality_tier="excellent").insert()
    # Only smoke tests: untested.
    await _run("search_set", "ss-smoke", 99, 2, source=SMOKE_TEST_SOURCE)
    # A newer run that recorded no score does not undo an earlier score.
    await _run("search_set", "ss-null", 81, 1)
    await ValidationRun.get_motor_collection().insert_one(
        {"item_kind": "search_set", "item_id": "ss-null", "run_type": "extraction", "user_id": "u1",
         "score": None, "created_at": T0 + datetime.timedelta(days=5)})
    # A catalog template's row is keyed by its ObjectId, its runs by uuid.
    await VerifiedItemMetadata(item_kind="search_set", item_id="obj-cat", quality_score=93.0, quality_tier="excellent",
                               last_validated_at=T0).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id="obj-claimed", quality_tier="good").insert()

    q = await _listing_qualities(
        "search_set", ["ss-run", "ss-meta", "ss-claim", "ss-smoke", "ss-none", "ss-null", "ss-cat", "ss-claimed"],
        {"ss-cat": "obj-cat", "ss-claimed": "obj-claimed"},
    )

    assert q["ss-run"] == {"quality_score": 92, "quality_tier": "excellent", "last_validated": "2026-09-08", "num_test_cases": 0}
    assert q["ss-meta"] == {"quality_score": 88.0, "quality_tier": "good", "last_validated": "2026-09-01", "num_test_cases": None}
    assert q["ss-claim"] == {"quality_score": None, "quality_tier": "untested", "last_validated": None, "author_rating": "excellent"}
    assert q["ss-smoke"]["quality_tier"] == "untested"
    assert q["ss-none"]["quality_tier"] == "untested"
    assert q["ss-null"]["quality_score"] == 81
    assert q["ss-cat"]["quality_score"] == 93.0
    assert q["ss-claimed"] == {"quality_score": None, "quality_tier": "untested", "last_validated": None, "author_rating": "good"}


async def test_quality_filters_reach_past_the_newest_twenty(mongo_client):
    for i in range(25):
        await SearchSet(title=f"New {i}", uuid=f"new-{i}", set_type="extraction", status="active", user_id="u1",
                        created_at=T0 + datetime.timedelta(days=10 + i)).insert()
    await SearchSet(title="Old scored", uuid="old", set_type="extraction", status="active", user_id="u1", created_at=T0).insert()
    await SearchSet(title="Someone else's", uuid="theirs", set_type="extraction", status="active", user_id="u2", team_id="t2", created_at=T0).insert()
    await _run("search_set", "old", 92, 0)
    await _run("search_set", "theirs", 95, 0)

    default = await list_extraction_sets(_context())
    scored = await list_extraction_sets(_context(), quality="scored")
    untested = await list_extraction_sets(_context(), quality="untested")

    # The default list is still the newest twenty, own new templates included.
    assert len(default) == 20
    assert default[0]["uuid"] == "new-24"
    assert "old" not in [r["uuid"] for r in default]
    assert [r["uuid"] for r in scored] == ["old"]
    assert scored[0]["quality_score"] == 92
    assert len(untested) == 20
    assert all(r["quality_tier"] == "untested" for r in untested)
    assert "theirs" not in [r["uuid"] for r in default + scored + untested]


async def test_quality_info_reports_the_listed_score(mongo_client):
    """A newer smoke-test run once made get_quality_info say 10 for a template
    the listing called 92."""
    ss = await SearchSet(title="NSF Award Extraction", uuid="nsf", set_type="extraction", status="active",
                         user_id="u1", created_at=T0).insert()
    await _run("search_set", "nsf", 92, 3)
    await _run("search_set", "nsf", 10, 4, source=SMOKE_TEST_SOURCE)
    ctx = _context()
    ctx.deps.user = MagicMock(user_id="u1", id="u1", is_admin=False, current_team=None, organization_id=None)

    listed = await list_extraction_sets(ctx, quality="scored")
    info = await get_quality_info(ctx, "search_set", ss.uuid)

    assert listed[0]["quality_score"] == 92
    assert info["score"] == 92


async def test_workflows_carry_their_quality(mongo_client):
    tested = await Workflow(name="Award Intake", user_id="u1", updated_at=T0).insert()
    untested = await Workflow(name="New Subaward Intake", user_id="u1", updated_at=T0 + datetime.timedelta(days=5)).insert()
    await _run("workflow", str(tested.id), 48, 2)

    result = await list_workflows(_context())

    assert [r["name"] for r in result] == ["Award Intake", "New Subaward Intake"]
    assert result[0]["id"] == str(tested.id)
    assert result[0]["quality_score"] == 48
    assert result[0]["quality_tier"] == "poor"
    assert result[1]["id"] == str(untested.id)
    assert result[1]["quality_tier"] == "untested"


async def test_flags_a_score_the_card_would_not_trust(mongo_client):
    await VerifiedItemMetadata(item_kind="workflow", item_id="wf-review", quality_score=94.0, quality_tier="excellent",
                               last_validated_at=T0, regression_pending_review=True).insert()
    # An edit since validation clears the date and keeps the score.
    await VerifiedItemMetadata(item_kind="workflow", item_id="wf-edited", quality_score=90.0, quality_tier="excellent",
                               last_validated_at=None, validation_run_count=2,
                               updated_at=T0 + datetime.timedelta(days=10)).insert()

    q = await _listing_qualities("workflow", ["wf-review", "wf-edited"])

    assert q["wf-review"]["needs_review"] is True
    assert "outdated" not in q["wf-review"]
    assert q["wf-edited"]["outdated"] is True


async def test_quality_info_keeps_the_record_and_the_run_apart(mongo_client):
    """A saved record of 88 was reported beside a 40-point run's test cases and date."""
    ss = await SearchSet(title="Award Notice", uuid="award", set_type="extraction", status="active",
                         user_id="u1", created_at=T0).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id="award", quality_score=88.0, quality_tier="good",
                               last_validated_at=T0, test_case_count=6).insert()
    await ValidationRun(item_kind="search_set", item_id="award", run_type="extraction", score=40, accuracy=0.4,
                        num_test_cases=2, user_id="u1", created_at=T0 + datetime.timedelta(days=3)).insert()
    ctx = _context()
    ctx.deps.user = MagicMock(user_id="u1", id="u1", is_admin=False, current_team=None, organization_id=None)

    info = await get_quality_info(ctx, "search_set", ss.uuid)

    assert info["score"] == 88.0
    assert info["num_test_cases"] == 6
    # A full timestamp: a badge reads a bare date as UTC midnight.
    assert info["last_validated_at"].startswith("2026-09-01T")
    assert "accuracy" not in info
    assert info["latest_run"]["score"] == 40
    assert info["latest_run"]["num_test_cases"] == 2
    assert info["quality"]["num_test_cases"] == 6
    assert info["quality"]["needs_review"] is False
    # A staleness verdict about the 40-point run is not reported as the 88's.
    assert "validation_stale" not in info and "note_validation_stale" not in info
    assert "catalog" not in info["score_source"]


async def test_quality_info_refuses_another_teams_template(mongo_client):
    ss = await SearchSet(title="Their template", uuid="theirs", set_type="extraction", status="active",
                         user_id="u2", team_id="t2", created_at=T0).insert()
    await _run("search_set", "theirs", 95, 0)
    ctx = _context()
    ctx.deps.user = MagicMock(user_id="u1", id="u1", is_admin=False, current_team=None, organization_id=None)

    info = await get_quality_info(ctx, "search_set", ss.uuid)

    assert "error" in info
    assert "score" not in info and "item_title" not in info


async def test_review_flag_on_the_uuid_row_reaches_a_catalog_template(mongo_client):
    """Monitoring flags the row its runs land on; the merge kept the catalog row only."""
    await VerifiedItemMetadata(item_kind="search_set", item_id="obj-1", quality_score=93.0, quality_tier="excellent",
                               last_validated_at=T0 + datetime.timedelta(days=5)).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id="cat-1", quality_score=90.0, quality_tier="excellent",
                               last_validated_at=T0 + datetime.timedelta(days=2), validation_run_count=3,
                               regression_pending_review=True).insert()

    q = await _listing_qualities("search_set", ["cat-1"], {"cat-1": "obj-1"})

    assert q["cat-1"]["quality_score"] == 93.0
    assert q["cat-1"]["needs_review"] is True


async def test_an_edit_after_the_measurement_marks_it_outdated(mongo_client):
    """An edit clears the catalog row's date and stamps updated_at; the merge
    then reports the uuid row's older measurement, which the edit outdates."""
    await VerifiedItemMetadata(item_kind="search_set", item_id="obj-4", quality_score=90.0, quality_tier="excellent",
                               last_validated_at=None, validation_run_count=2,
                               updated_at=T0 + datetime.timedelta(days=10)).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id="cat-4", quality_score=92.0, quality_tier="excellent",
                               last_validated_at=T0 + datetime.timedelta(days=4), validation_run_count=2).insert()

    q = await _listing_qualities("search_set", ["cat-4"], {"cat-4": "obj-4"})

    assert q["cat-4"]["quality_score"] == 92.0
    assert q["cat-4"]["outdated"] is True


async def test_flags_reach_a_score_read_from_the_runs(mongo_client):
    """A dateless (edited) measured row is skipped by the merge, so the score
    comes from the runs; its flags must still come with it."""
    await VerifiedItemMetadata(item_kind="search_set", item_id="obj-2", quality_tier="excellent").insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id="cat-2", quality_score=91.0, quality_tier="excellent",
                               last_validated_at=None, validation_run_count=2, regression_pending_review=True,
                               updated_at=T0 + datetime.timedelta(days=10)).insert()
    await _run("search_set", "cat-2", 91, 2)

    q = await _listing_qualities("search_set", ["cat-2"], {"cat-2": "obj-2"})

    assert q["cat-2"]["quality_score"] is not None
    assert q["cat-2"]["needs_review"] is True
    assert q["cat-2"]["outdated"] is True


async def test_a_newer_measurement_is_not_marked_outdated_by_an_old_edit(mongo_client):
    await VerifiedItemMetadata(item_kind="search_set", item_id="obj-3", quality_score=90.0, quality_tier="excellent",
                               last_validated_at=None, validation_run_count=2,
                               updated_at=T0 + datetime.timedelta(days=1)).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id="cat-3", quality_score=95.0, quality_tier="excellent",
                               last_validated_at=T0 + datetime.timedelta(days=6), validation_run_count=3).insert()

    q = await _listing_qualities("search_set", ["cat-3"], {"cat-3": "obj-3"})

    assert q["cat-3"]["quality_score"] == 95.0
    assert "outdated" not in q["cat-3"]


async def test_a_record_without_a_case_count_is_not_reported_as_zero(mongo_client):
    await VerifiedItemMetadata(item_kind="workflow", item_id="wf-seed", quality_score=93.0, quality_tier="excellent",
                               last_validated_at=T0).insert()

    q = await _listing_qualities("workflow", ["wf-seed"])

    assert q["wf-seed"]["num_test_cases"] is None
