"""Chat's template and workflow listings read quality from real records.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_chat_listing_quality_mongodb.py

Asked which templates and workflows had quality scores, chat checked them one
at a time and ran out of tool calls. The listings now carry each item's
quality, read the way its quality card reads it.
"""

import datetime
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.quality_alert import QualityAlert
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

    # A count of 0 is a run that recorded none: not reported.
    assert q["ss-run"] == {"quality_score": 92, "quality_tier": "excellent", "last_validated": "2026-09-08"}
    assert q["ss-meta"] == {"quality_score": 88.0, "quality_tier": "good", "last_validated": "2026-09-01"}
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


async def test_quality_info_refuses_another_teams_template(mongo_client):
    ss = await SearchSet(title="Their template", uuid="theirs-qi", set_type="extraction", status="active",
                         user_id="u2", team_id="t2", created_at=T0).insert()
    await _run("search_set", "theirs-qi", 95, 0)
    ctx = _context()
    ctx.deps.user = MagicMock(user_id="u1", id="u1", is_admin=False, current_team=None, organization_id=None)

    for asked_by in (ss.uuid, str(ss.id)):
        info = await get_quality_info(ctx, "search_set", asked_by)
        assert "error" in info, asked_by
        assert "score" not in info and "item_title" not in info


async def test_quality_info_shows_an_edit_alert_by_either_id(mongo_client):
    """Editing a verified template records its alert under the ObjectId, its runs under the uuid."""
    ss = await SearchSet(title="Verified", uuid="verified-ss", set_type="extraction", status="active",
                         user_id="u1", created_at=T0).insert()
    await _run("search_set", "verified-ss", 90, 0)
    await QualityAlert(alert_type="config_changed", item_kind="search_set", item_id=str(ss.id),
                       severity="warning", message="Verified item was modified.").insert()
    ctx = _context()
    ctx.deps.user = MagicMock(user_id="u1", id="u1", is_admin=False, current_team=None, organization_id=None)

    for asked_by in (ss.uuid, str(ss.id)):
        info = await get_quality_info(ctx, "search_set", asked_by)
        assert info["score"] == 90, asked_by
        assert info["item_title"] == "Verified"
        assert [a["type"] for a in info["active_alerts"]] == ["config_changed"], asked_by


async def test_listings_leave_out_another_organizations_catalog(mongo_client):
    """A verified item limited to another organization was listed with its
    score, then refused by get_quality_info."""
    theirs_wf = await Workflow(name="Org A Intake", user_id="u9", verified=True, updated_at=T0).insert()
    open_wf = await Workflow(name="Shared Intake", user_id="u9", verified=True, updated_at=T0).insert()
    await Workflow(name="My Intake", user_id="u1", verified=True, updated_at=T0).insert()
    theirs_ss = await SearchSet(title="Org A Template", uuid="org-a-ss", set_type="extraction", status="active",
                                user_id="u9", verified=True, created_at=T0).insert()
    await _run("workflow", str(theirs_wf.id), 92, 0)
    for kind, item_id in (("workflow", str(theirs_wf.id)), ("search_set", str(theirs_ss.id))):
        await VerifiedItemMetadata(item_kind=kind, item_id=item_id, organization_ids=["org-a"]).insert()
    await VerifiedItemMetadata(item_kind="workflow", item_id=str(open_wf.id), organization_ids=[]).insert()
    ctx = _context()
    ctx.deps.user = MagicMock(user_id="u1", id="u1", is_admin=False, current_team=None, organization_id=None)

    with patch("app.services.organization_service.get_user_org_ancestry", AsyncMock(return_value=["org-b"])):
        workflows = {w["name"] for w in await list_workflows(ctx)}
        workflows_scored = {w["name"] for w in await list_workflows(ctx, quality="scored")}
        templates = {t["title"] for t in await list_extraction_sets(ctx)}
        # The single-item check agrees with the lists, item by item.
        refused = await get_quality_info(ctx, "workflow", str(theirs_wf.id))
        refused_ss = await get_quality_info(ctx, "search_set", theirs_ss.uuid)
        # Verified, in no library, limited to no organization: listed, so answered.
        shared = await get_quality_info(ctx, "workflow", str(open_wf.id))
    assert workflows == {"Shared Intake", "My Intake"}
    assert "Org A Intake" not in workflows_scored
    assert "Org A Template" not in templates
    assert "error" in refused and "score" not in refused
    assert "error" in refused_ss and "score" not in refused_ss
    assert shared["item_title"] == "Shared Intake"

    # In the organization (or an admin, whose ancestry is None): listed.
    for ancestry in (["org-a"], None):
        with patch("app.services.organization_service.get_user_org_ancestry", AsyncMock(return_value=ancestry)):
            assert "Org A Intake" in {w["name"] for w in await list_workflows(ctx)}
            assert "Org A Template" in {t["title"] for t in await list_extraction_sets(ctx)}
            assert (await get_quality_info(ctx, "workflow", str(theirs_wf.id)))["score"] == 92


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

    q = await _listing_qualities("workflow", ["wf-review"])

    assert q["wf-review"]["needs_review"] is True
    # Outdated needs the item itself: checked for the rows a listing shows.
    assert "outdated" not in q["wf-review"]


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


NOW = datetime.datetime.now(datetime.timezone.utc)


async def _surfaces(kind, item, ctx):
    """What the quality card, chat's listing and get_quality_info each say."""
    from app.services.quality_service import item_quality_status

    card = await item_quality_status(kind, item, user_id="u1")
    if kind == "search_set":
        listed = {r["uuid"]: r for r in await list_extraction_sets(ctx)}[item.uuid]
        info = await get_quality_info(ctx, kind, item.uuid)
    else:
        listed = {r["id"]: r for r in await list_workflows(ctx)}[str(item.id)]
        info = await get_quality_info(ctx, kind, str(item.id))
    return card, listed, info


def _assert_agree(card, listed, info):
    from app.services.quality_service import badge_outdated

    assert listed["quality_score"] == card["score"] == info["score"]
    tier = "untested" if card["score"] is None else card["tier"] or "poor"
    assert listed["quality_tier"] == tier == info["quality_tier"]
    assert bool(listed.get("outdated")) == badge_outdated(card) == bool(info.get("outdated"))
    assert bool(listed.get("needs_review")) == bool(card["regression_pending_review"]) == bool(info.get("needs_review"))
    if card["score"] is not None:
        # The chat card's badge, as the item's card shows it.
        assert info["quality"]["score"] == card["score"] and info["quality"]["tier"] == card["tier"]
        assert info["quality"]["outdated"] == badge_outdated(card)


def _owner_context():
    ctx = _context()
    ctx.deps.user = MagicMock(user_id="u1", id="u1", is_admin=False, current_team=None, organization_id=None)
    return ctx


@pytest.mark.parametrize("case", ["recorded_over_runs", "catalog_row_only", "below_fair", "config_changed", "flagged", "old"])
async def test_the_card_and_chat_agree_on_a_template(mongo_client, case):
    ss = await SearchSet(title="NSF Award Extraction", uuid=f"agree-{case}", set_type="extraction", status="active",
                         user_id="u1", extraction_config={"mode": "one_pass"}, created_at=NOW).insert()
    recent = NOW - datetime.timedelta(days=2)

    async def run(score, at, config=None):
        await ValidationRun(item_kind="search_set", item_id=ss.uuid, run_type="extraction", score=score, user_id="u1",
                            num_test_cases=6, extraction_config=config if config is not None else {"mode": "one_pass"},
                            created_at=at).insert()

    if case == "recorded_over_runs":
        # The card shows the recorded score; the newest run differs.
        await VerifiedItemMetadata(item_kind="search_set", item_id=ss.uuid, quality_score=88.0, quality_tier="good",
                                   last_validated_at=recent).insert()
        await run(40, recent + datetime.timedelta(hours=1))
    elif case == "catalog_row_only":
        # A catalog template's measured score on its ObjectId row only.
        await VerifiedItemMetadata(item_kind="search_set", item_id=str(ss.id), quality_score=93.0,
                                   quality_tier="excellent", last_validated_at=recent).insert()
    elif case == "below_fair":
        await run(30, recent)
    elif case == "config_changed":
        await run(91, recent, config={"mode": "two_pass"})
    elif case == "flagged":
        await VerifiedItemMetadata(item_kind="search_set", item_id=ss.uuid, quality_score=94.0,
                                   quality_tier="excellent", last_validated_at=recent,
                                   regression_pending_review=True).insert()
    elif case == "old":
        await run(91, NOW - datetime.timedelta(days=30))

    card, listed, info = await _surfaces("search_set", ss, _owner_context())

    _assert_agree(card, listed, info)
    expected = {"recorded_over_runs": (88.0, False), "catalog_row_only": (93.0, False), "below_fair": (30, False),
                "config_changed": (91, True), "flagged": (94.0, False), "old": (91, True)}[case]
    assert (card["score"], bool(listed.get("outdated"))) == expected
    if case == "recorded_over_runs":
        assert info["latest_run_score"] == 40


@pytest.mark.parametrize("case", ["recorded", "smoke_test_newer", "untested"])
async def test_the_card_and_chat_agree_on_a_workflow(mongo_client, case):
    wf = await Workflow(name=f"Award Intake {case}", user_id="u1", created_at=NOW, updated_at=NOW).insert()
    recent = NOW - datetime.timedelta(days=1)
    hashed = {"validation_plan": wf.validation_plan, "steps": []}
    if case == "recorded":
        await VerifiedItemMetadata(item_kind="workflow", item_id=str(wf.id), quality_score=81.0, quality_tier="good",
                                   last_validated_at=recent).insert()
    if case == "smoke_test_newer":
        await ValidationRun(item_kind="workflow", item_id=str(wf.id), run_type="workflow", score=77, user_id="u1",
                            extraction_config=hashed, created_at=recent).insert()
        await ValidationRun(item_kind="workflow", item_id=str(wf.id), run_type="workflow", score=12, user_id="u1",
                            extraction_config=hashed, source=SMOKE_TEST_SOURCE,
                            created_at=recent + datetime.timedelta(hours=1)).insert()

    card, listed, info = await _surfaces("workflow", wf, _owner_context())

    _assert_agree(card, listed, info)
    assert card["score"] == {"recorded": 81.0, "smoke_test_newer": 77, "untested": None}[case]


async def test_a_run_saved_without_a_score_does_not_break_the_card(mongo_client):
    """Older data can hold a run with no score, which cannot be read as a
    ValidationRun: the card failed on it. It is skipped, as chat skipped it."""
    from app.services.quality_service import item_quality_status

    ss = await SearchSet(title="Older template", uuid="older", set_type="extraction", status="active",
                         user_id="u1", created_at=NOW).insert()
    await _run("search_set", "older", 81, 1)
    await ValidationRun.get_motor_collection().insert_one(
        {"item_kind": "search_set", "item_id": "older", "run_type": "extraction", "user_id": "u1",
         "score": None, "created_at": T0 + datetime.timedelta(days=5)})

    assert (await item_quality_status("search_set", ss, user_id="u1"))["score"] == 81


async def test_a_record_without_a_case_count_is_not_reported_as_zero(mongo_client):
    await VerifiedItemMetadata(item_kind="workflow", item_id="wf-seed", quality_score=93.0, quality_tier="excellent",
                               last_validated_at=T0).insert()

    q = await _listing_qualities("workflow", ["wf-seed"])

    assert "num_test_cases" not in q["wf-seed"]
