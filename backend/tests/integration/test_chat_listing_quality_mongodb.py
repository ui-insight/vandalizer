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
from app.services.chat_tools import _listing_qualities, list_extraction_sets, list_workflows

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]

T0 = datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)


def _context(user_id="u1", team_id="t1"):
    ctx = MagicMock()
    ctx.deps.user_id = user_id
    ctx.deps.team_id = team_id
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

    q = await _listing_qualities("search_set", ["ss-run", "ss-meta", "ss-claim", "ss-smoke", "ss-none"])

    assert q["ss-run"] == {"quality_score": 92, "quality_tier": "excellent", "last_validated": "2026-09-08"}
    assert q["ss-meta"] == {"quality_score": 88.0, "quality_tier": "good", "last_validated": "2026-09-01"}
    assert q["ss-claim"] == {"quality_score": None, "quality_tier": "untested", "last_validated": None, "author_rating": "excellent"}
    assert q["ss-smoke"]["quality_tier"] == "untested"
    assert q["ss-none"]["quality_tier"] == "untested"


async def test_scored_templates_are_listed_ahead_of_newer_untested_ones(mongo_client):
    for i in range(25):
        await SearchSet(title=f"New {i}", uuid=f"new-{i}", set_type="extraction", status="active", user_id="u1",
                        created_at=T0 + datetime.timedelta(days=10 + i)).insert()
    await SearchSet(title="Old scored", uuid="old", set_type="extraction", status="active", user_id="u1", created_at=T0).insert()
    await SearchSet(title="Someone else's", uuid="theirs", set_type="extraction", status="active", user_id="u2", team_id="t2", created_at=T0).insert()
    await _run("search_set", "old", 92, 0)
    await _run("search_set", "theirs", 95, 0)

    result = await list_extraction_sets(_context())

    assert len(result) == 20
    assert result[0]["uuid"] == "old"
    assert result[0]["quality_score"] == 92
    assert result[1]["uuid"] == "new-24"  # then the newest untested
    assert all(r["quality_tier"] == "untested" for r in result[1:])
    assert "theirs" not in [r["uuid"] for r in result]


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
