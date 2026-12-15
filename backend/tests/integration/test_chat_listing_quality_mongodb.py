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

from types import SimpleNamespace

from app.models.knowledge import KnowledgeBase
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
        # The card's null tier for a score below fair reads "Needs improvement",
        # as "poor" does: the chat badge sends the name.
        assert info["quality"]["score"] == card["score"] and info["quality"]["tier"] == (card["tier"] or "poor")
        assert info["quality"]["outdated"] == badge_outdated(card)


def _owner_context():
    ctx = _context()
    ctx.deps.user = MagicMock(user_id="u1", id="u1", is_admin=False, current_team=None, organization_id=None)
    return ctx


@pytest.mark.parametrize("case", ["recorded_over_runs", "catalog_row_only", "below_fair", "config_changed", "flagged", "old",
                                  "chosen_model", "pinned_model_edited", "fresh", "edited_after"])
async def test_the_card_and_chat_agree_on_a_template(mongo_client, case):
    ss = await SearchSet(title="NSF Award Extraction", uuid=f"agree-{case}", set_type="extraction", status="active",
                         user_id="u1", extraction_config={"mode": "one_pass"}, created_at=NOW).insert()
    recent = NOW - datetime.timedelta(days=2)

    async def run(score, at, config=None, model=None):
        await ValidationRun(item_kind="search_set", item_id=ss.uuid, run_type="extraction", score=score, user_id="u1",
                            num_test_cases=6, extraction_config=config if config is not None else {"mode": "one_pass"},
                            model=model, created_at=at).insert()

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
    elif case == "chosen_model":
        # A template pinned to m-1, validated with m-2 chosen: the run
        # records its settings with m-2 written over them, as validation
        # does. Not an edit, but measured on another model than new runs use.
        from app.services.extraction_validation_service import _force_model_config

        ss.extraction_config = {"mode": "one_pass", "model": "m-1"}
        await ss.save()
        await run(91, recent, model="m-2", config=_force_model_config(dict(ss.extraction_config), "m-2"))
    elif case == "pinned_model_edited":
        # Validated normally on its pinned model, which was then changed.
        ss.extraction_config = {"mode": "one_pass", "model": "m-b"}
        await ss.save()
        await run(91, recent, model="m-a", config={"mode": "one_pass", "model": "m-a"})
    elif case == "fresh":
        await run(91, recent)
    elif case == "edited_after":
        # An edit to a verified template clears its record's date and keeps
        # the score; the score was measured before the edit.
        await run(91, recent - datetime.timedelta(days=1))
        await VerifiedItemMetadata(item_kind="search_set", item_id=ss.uuid, quality_score=91.0, quality_tier="excellent",
                                   last_validated_at=None, validation_run_count=1, updated_at=recent).insert()

    card, listed, info = await _surfaces("search_set", ss, _owner_context())

    _assert_agree(card, listed, info)
    expected = {"recorded_over_runs": (88.0, False), "catalog_row_only": (93.0, False), "below_fair": (30, False),
                "config_changed": (91, True), "flagged": (94.0, False), "old": (91, True),
                "chosen_model": (91, True), "pinned_model_edited": (91, True), "fresh": (91, False),
                "edited_after": (91.0, True)}[case]
    assert (card["score"], bool(listed.get("outdated"))) == expected
    if case == "recorded_over_runs":
        assert info["latest_run_score"] == 40
    if case == "chosen_model":
        # The settings are as tested; the model it was tested on is not what
        # new runs use, and that is what makes it outdated.
        assert card["change_reasons"] == [] and card["model_changed"] is True
    if case == "pinned_model_edited":
        assert card["change_reasons"] == ["extraction settings changed since the last validation run"]


@pytest.mark.parametrize("case", ["recorded", "smoke_test_newer", "untested", "fresh", "definition_changed", "no_hash"])
async def test_the_card_and_chat_agree_on_a_workflow(mongo_client, case):
    """A workflow run records the definition it scored as definition_hash.
    The card once hashed a field workflow runs never fill, so every
    validated workflow read "Evaluation outdated"."""
    from app.services.workflow_service import compute_workflow_definition_hash, get_workflow

    wf = await Workflow(name=f"Award Intake {case}", user_id="u1", created_at=NOW, updated_at=NOW).insert()
    recent = NOW - datetime.timedelta(days=1)
    current = compute_workflow_definition_hash(await get_workflow(str(wf.id)))

    async def run(score, at, definition_hash=current, source=None):
        await ValidationRun(item_kind="workflow", item_id=str(wf.id), run_type="workflow", score=score, user_id="u1",
                            definition_hash=definition_hash, source=source, created_at=at).insert()

    if case == "recorded":
        await VerifiedItemMetadata(item_kind="workflow", item_id=str(wf.id), quality_score=81.0, quality_tier="good",
                                   last_validated_at=recent).insert()
    elif case == "smoke_test_newer":
        await run(77, recent)
        await run(12, recent + datetime.timedelta(hours=1), source=SMOKE_TEST_SOURCE)
    elif case == "fresh":
        await run(84, recent)
    elif case == "definition_changed":
        await run(84, recent, definition_hash="an-earlier-definition")
    elif case == "no_hash":
        # A run from before the hash was stamped tells nothing.
        await run(84, recent, definition_hash=None)

    card, listed, info = await _surfaces("workflow", wf, _owner_context())

    _assert_agree(card, listed, info)
    assert (card["score"], bool(listed.get("outdated"))) == {
        "recorded": (81.0, False), "smoke_test_newer": (77, False), "untested": (None, False),
        "fresh": (84, False), "definition_changed": (84, True), "no_hash": (84, False)}[case]


async def test_a_newer_measurement_is_not_marked_outdated_by_an_old_edit(mongo_client):
    from app.services.quality_service import item_quality_statuses

    ss = await SearchSet(title="Catalog template", uuid="cat-3", set_type="extraction", status="active",
                         user_id="u1", created_at=NOW).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id=str(ss.id), quality_score=90.0, quality_tier="excellent",
                               last_validated_at=None, validation_run_count=2,
                               updated_at=NOW - datetime.timedelta(days=5)).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id="cat-3", quality_score=95.0, quality_tier="excellent",
                               last_validated_at=NOW - datetime.timedelta(days=1), validation_run_count=3).insert()

    status = (await item_quality_statuses("search_set", ["cat-3"], catalog_ids={"cat-3": str(ss.id)},
                                          items={"cat-3": ss}, user_id="u1"))["cat-3"]

    assert status["score"] == 95.0
    assert status["config_changed"] is False


async def test_a_knowledge_bases_tier_is_never_missing_for_a_score(mongo_client):
    """A KB run's snapshot can lack its tier (set after the snapshot is
    saved, and monthly checks store only the raw score)."""
    from app.services.quality_service import kb_quality_status

    await ValidationRun(item_kind="knowledge_base", item_id="kb-1", run_type="knowledge_base", score=95, user_id="u1",
                        result_snapshot={"raw_score": 95}, created_at=NOW).insert()
    await ValidationRun(item_kind="knowledge_base", item_id="kb-2", run_type="knowledge_base", score=95, user_id="u1",
                        result_snapshot={"quality_tier": "good"}, created_at=NOW).insert()

    assert (await kb_quality_status("kb-1"))["tier"] == "excellent"
    # A tier the run recorded is the panel's, and kept.
    assert (await kb_quality_status("kb-2"))["tier"] == "good"


async def test_an_unreadable_older_run_does_not_break_a_listing(mongo_client):
    """The scan reads a few fields of each run; one that can't be read whole
    keeps its score and skips only the outdated checks."""
    ss = await SearchSet(title="Legacy", uuid="legacy", set_type="extraction", status="active", user_id="u1",
                         created_at=NOW).insert()
    await ValidationRun.get_motor_collection().insert_one(
        {"item_kind": "search_set", "item_id": "legacy", "score": 70.0, "created_at": NOW,
         "num_checks": "not a number"})

    listed = {r["uuid"]: r for r in await list_extraction_sets(_owner_context())}

    assert listed[ss.uuid]["quality_score"] == 70.0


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


async def test_a_project_kb_is_found_by_its_object_id(mongo_client):
    """Code review: search_library names a KB by ObjectId, and a project's own
    KB was found only by uuid."""
    kb = await KnowledgeBase(uuid="kb-project", title="Award KB", user_id="u9", team_id="t9").insert()
    other = await KnowledgeBase(uuid="kb-other", title="Not mine", user_id="u9", team_id="t9").insert()
    await ValidationRun(item_kind="knowledge_base", item_id="kb-project", run_type="knowledge_base", score=84.0,
                        user_id="u9", created_at=T0).insert()
    ctx = _context()
    ctx.deps.user = MagicMock(user_id="u1", id="u1", is_admin=False, current_team=None, organization_id=None)

    with patch("app.services.project_service.list_projects", AsyncMock(return_value=[SimpleNamespace(kb_uuid="kb-project")])):
        by_uuid = await get_quality_info(ctx, "knowledge_base", "kb-project")
        by_id = await get_quality_info(ctx, "knowledge_base", str(kb.id))
        refused = await get_quality_info(ctx, "knowledge_base", str(other.id))
    assert by_uuid["score"] == by_id["score"] == 84.0
    assert by_id["item_title"] == "Award KB"
    assert "error" in refused and "score" not in refused


async def test_quality_info_answers_only_for_a_listed_kind_of_template(mongo_client):
    """Code review: a verified prompt-type search set from another team, which
    list_extraction_sets never shows, was answered for."""
    prompt = await SearchSet(title="Their prompt", uuid="their-prompt", set_type="prompt", status="active",
                             user_id="u9", team_id="t9", verified=True, created_at=T0).insert()
    template = await SearchSet(title="Their template", uuid="their-template", set_type="extraction", status="active",
                               user_id="u9", team_id="t9", verified=True, created_at=T0).insert()
    for ss in (prompt, template):
        await _run("search_set", ss.uuid, 88, 0)
    ctx = _context()
    ctx.deps.user = MagicMock(user_id="u1", id="u1", is_admin=False, current_team=None, organization_id=None)

    with patch("app.services.organization_service.get_user_org_ancestry", AsyncMock(return_value=["org-b"])):
        listed = {t["title"] for t in await list_extraction_sets(ctx)}
        refused = await get_quality_info(ctx, "search_set", prompt.uuid)
        answered = await get_quality_info(ctx, "search_set", template.uuid)
    assert "Their prompt" not in listed and "Their template" in listed
    assert "error" in refused and "score" not in refused
    assert answered["score"] == 88


async def test_a_score_below_fair_never_reaches_the_chat_badge_without_a_tier(mongo_client):
    """With no tier, the badge let the run's letter grade decide: a B read
    "Strong on tested examples" where the card read "Needs improvement"."""
    from app.services.chat_tools import _badge_sidecar

    ss = await SearchSet(title="Weak template", uuid="weak", set_type="extraction", status="active", user_id="u1",
                         created_at=NOW).insert()
    await ValidationRun(item_kind="search_set", item_id="weak", run_type="extraction", score=30, grade="B",
                        user_id="u1", created_at=NOW).insert()

    sidecar = await _badge_sidecar("search_set", ss, "u1", [])

    assert sidecar["score"] == 30 and sidecar["tier"] == "poor"


async def test_a_knowledge_base_with_a_stale_alert_reads_outdated(mongo_client):
    from app.services.quality_service import badge_outdated, kb_quality_status

    await ValidationRun(item_kind="knowledge_base", item_id="kb-s", run_type="knowledge_base", score=90, user_id="u1",
                        result_snapshot={"quality_tier": "excellent"}, created_at=NOW).insert()
    assert not badge_outdated(await kb_quality_status("kb-s"))
    await QualityAlert(item_kind="knowledge_base", item_id="kb-obj", item_name="KB", alert_type="stale",
                       severity="warning", message="Sources changed").insert()

    status = await kb_quality_status("kb-s", "kb-obj")

    assert badge_outdated(status) and "monitoring" in status["stale_reason"]


async def test_the_case_count_is_the_one_measured_with_the_score(mongo_client):
    """A recorded score carries its own count; a later run's belongs to that run."""
    from app.services.quality_service import item_quality_statuses

    await VerifiedItemMetadata(item_kind="search_set", item_id="counted", quality_score=93.0, quality_tier="excellent",
                               last_validated_at=NOW, test_case_count=6).insert()
    await ValidationRun(item_kind="search_set", item_id="counted", run_type="extraction", score=40, num_test_cases=2,
                        user_id="u1", created_at=NOW - datetime.timedelta(days=1)).insert()

    status = (await item_quality_statuses("search_set", ["counted"]))["counted"]

    assert status["score"] == 93.0 and status["num_test_cases"] == 6


async def test_settings_recorded_empty_are_compared_and_a_missing_field_tells_nothing(mongo_client):
    """Today a template with no settings is validated with {} recorded and no
    hash: settings added later are a change. A run older than the field
    tells nothing about them."""
    from app.services.chat_tools import _extraction_set_staleness
    from app.services.quality_service import item_quality_status

    later = {"mode": "two_pass"}
    empty = await SearchSet(title="Empty then edited", uuid="empty-run", set_type="extraction", status="active",
                            user_id="u1", extraction_config=later, created_at=NOW).insert()
    await ValidationRun(item_kind="search_set", item_id="empty-run", run_type="extraction", score=80, user_id="u1",
                        extraction_config={}, created_at=NOW).insert()
    legacy = await SearchSet(title="Older than the field", uuid="legacy-run", set_type="extraction", status="active",
                             user_id="u1", extraction_config=later, created_at=NOW).insert()
    await ValidationRun.get_motor_collection().insert_one(
        {"item_kind": "search_set", "item_id": "legacy-run", "run_type": "extraction", "user_id": "u1",
         "score": 80.0, "created_at": NOW})

    assert (await item_quality_status("search_set", empty, user_id="u1"))["config_changed"] is True
    assert (await item_quality_status("search_set", legacy, user_id="u1"))["config_changed"] is False
    # The same answer through the run as a document (catalog provenance's path).
    for ss, stale in ((empty, True), (legacy, False)):
        run = await ValidationRun.find_one({"item_id": ss.uuid})
        assert (await _extraction_set_staleness(ss, run))[0] is stale


async def test_one_unreadable_run_costs_only_its_own_row(mongo_client):
    """A run that can't be read whole leaves its item's score; the other rows
    keep their outdated checks."""
    from app.services.chat_tools import _badge_sidecar
    from app.services.quality_service import item_quality_statuses

    bad = await SearchSet(title="Bad run", uuid="bad", set_type="extraction", status="active", user_id="u1",
                          created_at=NOW).insert()
    changed = await SearchSet(title="Changed", uuid="changed", set_type="extraction", status="active", user_id="u1",
                              extraction_config={"mode": "two_pass"}, created_at=NOW).insert()
    await ValidationRun.get_motor_collection().insert_one(
        {"item_kind": "search_set", "item_id": "bad", "score": 70.0, "created_at": NOW, "num_checks": "not a number"})
    await ValidationRun(item_kind="search_set", item_id="changed", run_type="extraction", score=90, user_id="u1",
                        extraction_config={"mode": "one_pass"}, config_hash=None, created_at=NOW).insert()

    statuses = await item_quality_statuses("search_set", ["bad", "changed"], items={"bad": bad, "changed": changed},
                                           user_id="u1")

    assert statuses["bad"]["score"] == 70.0 and statuses["bad"]["config_changed"] is False
    assert statuses["changed"]["config_changed"] is True
    # The chat badge after a run of it keeps the score, without the run's figures.
    sidecar = await _badge_sidecar("search_set", bad, "u1", [])
    assert sidecar["score"] == 70.0 and sidecar["grade"] is None


async def test_an_optimizer_apply_is_not_what_the_outdated_checks_read(mongo_client):
    """Applying an optimizer result records a scored run with no settings,
    credited to the judge model: it tested nothing."""
    from app.services.quality_service import badge_outdated, item_quality_status

    ss = await SearchSet(title="Optimized", uuid="optimized", set_type="extraction", status="active", user_id="u1",
                         extraction_config={"mode": "one_pass", "model": "m-1"}, created_at=NOW).insert()
    await ValidationRun(item_kind="search_set", item_id="optimized", run_type="extraction", score=88, user_id="u1",
                        model="m-1", extraction_config={"mode": "one_pass", "model": "m-1"},
                        created_at=NOW - datetime.timedelta(hours=2)).insert()
    await ValidationRun(item_kind="search_set", item_id="optimized", run_type="extraction", score=93, user_id="u1",
                        model="judge-model", source="optimizer_apply", created_at=NOW).insert()

    status = await item_quality_status("search_set", ss, user_id="u1")

    # The score is the apply's, as the card has shown it; nothing is outdated.
    assert status["score"] == 93
    assert status["change_reasons"] == [] and not badge_outdated(status), status


async def test_an_unreadable_old_run_still_reads_outdated_by_age(mongo_client):
    from app.services.quality_service import item_quality_status

    ss = await SearchSet(title="Old and unreadable", uuid="old-bad", set_type="extraction", status="active",
                         user_id="u1", created_at=NOW).insert()
    await ValidationRun.get_motor_collection().insert_one(
        {"item_kind": "search_set", "item_id": "old-bad", "score": 70.0, "num_checks": "not a number",
         "created_at": NOW - datetime.timedelta(days=60)})

    status = await item_quality_status("search_set", ss, user_id="u1")

    assert status["score"] == 70.0 and status["stale"] is True


async def test_the_run_figures_beside_the_badge_are_the_measured_runs(mongo_client):
    """An optimizer apply's record has no grade and names the judge model."""
    from app.services.chat_tools import _badge_sidecar

    ss = await SearchSet(title="Applied", uuid="applied", set_type="extraction", status="active", user_id="u1",
                         created_at=NOW).insert()
    await ValidationRun(item_kind="search_set", item_id="applied", run_type="extraction", score=88, grade="B",
                        accuracy=0.9, model="m-1", user_id="u1", created_at=NOW - datetime.timedelta(hours=1)).insert()
    await ValidationRun(item_kind="search_set", item_id="applied", run_type="extraction", score=93,
                        model="judge-model", source="optimizer_apply", user_id="u1", created_at=NOW).insert()

    sidecar = await _badge_sidecar("search_set", ss, "u1", [])

    assert sidecar["grade"] == "B" and sidecar["accuracy"] == 0.9


async def test_an_edit_keeps_the_score_measured_here_not_the_catalogs(mongo_client):
    """An edit clears the uuid row's date and keeps its score; the card kept
    the measurement, outdated, instead of falling back to the catalog's seed."""
    from app.services.quality_service import badge_outdated, item_quality_status

    ss = await SearchSet(title="Catalog template", uuid="seeded", set_type="extraction", status="active",
                         user_id="u1", created_at=NOW).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id=str(ss.id), quality_score=92.0,
                               quality_tier="excellent", last_validated_at=NOW - datetime.timedelta(days=30),
                               validation_run_count=1, test_case_count=8).insert()
    await ValidationRun(item_kind="search_set", item_id="seeded", run_type="extraction", score=70, num_test_cases=5,
                        user_id="u1", created_at=NOW - datetime.timedelta(days=2)).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id="seeded", quality_score=70.0, quality_tier="good",
                               last_validated_at=None, validation_run_count=1, test_case_count=5,
                               updated_at=NOW - datetime.timedelta(days=1)).insert()

    status = await item_quality_status("search_set", ss, user_id="u1")

    assert status["score"] == 70.0 and status["num_test_cases"] == 5
    assert "it was edited after it was validated" in status["change_reasons"] and badge_outdated(status)


async def test_an_optimizer_apply_does_not_change_the_badges_evidence(mongo_client):
    """The score reads the newest run, as the card always has; the run count,
    case count and date come from the run that measured the item."""
    from app.services.quality_service import item_quality_status

    ss = await SearchSet(title="Tuned", uuid="tuned", set_type="extraction", status="active", user_id="u1",
                         created_at=NOW).insert()
    measured_at = NOW - datetime.timedelta(hours=3)
    await ValidationRun(item_kind="search_set", item_id="tuned", run_type="extraction", score=80, num_runs=3,
                        num_test_cases=6, user_id="u1", created_at=measured_at).insert()
    await ValidationRun(item_kind="search_set", item_id="tuned", run_type="extraction", score=90,
                        source="optimizer_apply", user_id="u1", created_at=NOW).insert()

    status = await item_quality_status("search_set", ss, user_id="u1")

    assert status["score"] == 90
    assert status["num_runs"] == 3 and status["num_test_cases"] == 6
    assert status["last_validated_at"].startswith(measured_at.isoformat()[:19])


async def test_a_knowledge_base_revalidated_after_a_stale_alert_is_not_outdated(mongo_client):
    from app.services.quality_service import badge_outdated, kb_quality_status

    await QualityAlert(item_kind="knowledge_base", item_id="kb-again", item_name="KB", alert_type="stale",
                       severity="warning", message="Sources changed",
                       created_at=NOW - datetime.timedelta(days=1)).insert()
    await ValidationRun(item_kind="knowledge_base", item_id="kb-again", run_type="knowledge_base", score=88,
                        user_id="u1", result_snapshot={"quality_tier": "good"}, created_at=NOW).insert()

    assert not badge_outdated(await kb_quality_status("kb-again"))
    # A stale alert raised after that run still counts.
    await QualityAlert(item_kind="knowledge_base", item_id="kb-again", item_name="KB", alert_type="stale",
                       severity="warning", message="Sources changed again",
                       created_at=NOW + datetime.timedelta(minutes=5)).insert()
    assert badge_outdated(await kb_quality_status("kb-again"))


async def test_a_catalog_score_measured_elsewhere_is_not_outdated_by_its_age(mongo_client):
    """A seeded score a month old, with no run on this install, was measured
    by the catalog's author: its age is not this install's to flag. Once
    validated here, this install's run is what ages."""
    from app.services.quality_service import badge_outdated, item_quality_status

    ss = await SearchSet(title="Seeded", uuid="seeded-old", set_type="extraction", status="active", user_id="u1",
                         created_at=NOW).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id=str(ss.id), quality_score=93.0,
                               quality_tier="excellent", last_validated_at=NOW - datetime.timedelta(days=30),
                               validation_run_count=3, test_case_count=8).insert()

    status = await item_quality_status("search_set", ss, user_id="u1")
    assert status["score"] == 93.0 and not badge_outdated(status)

    await ValidationRun(item_kind="search_set", item_id="seeded-old", run_type="extraction", score=91,
                        num_test_cases=6, user_id="u1", created_at=NOW - datetime.timedelta(days=20)).insert()
    assert (await item_quality_status("search_set", ss, user_id="u1"))["stale"] is True


async def test_an_edit_to_a_seeded_score_with_no_run_count_reads_outdated(mongo_client):
    """Seeded with a score but no run count or date, then edited here: the
    edit's config_changed alert is what says the score is for an earlier
    version. Acknowledged, it no longer counts."""
    from app.services.quality_service import badge_outdated, item_quality_status

    ss = await SearchSet(title="Seeded, edited", uuid="seeded-edit", set_type="extraction", status="active",
                         user_id="u1", created_at=NOW).insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id=str(ss.id), quality_score=93.0,
                               quality_tier="excellent", validation_run_count=0).insert()
    assert not badge_outdated(await item_quality_status("search_set", ss, user_id="u1"))

    alert = await QualityAlert(item_kind="search_set", item_id=str(ss.id), item_name="Seeded, edited",
                               alert_type="config_changed", severity="warning", message="Modified").insert()
    status = await item_quality_status("search_set", ss, user_id="u1")
    assert status["score"] == 93.0
    assert "it was edited after it was validated" in status["change_reasons"] and badge_outdated(status)

    alert.acknowledged = True
    await alert.save()
    assert not badge_outdated(await item_quality_status("search_set", ss, user_id="u1"))
