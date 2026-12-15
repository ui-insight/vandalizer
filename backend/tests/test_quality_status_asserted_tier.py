"""A catalog author's tier is not a validation result (#1013 §5).

Seeded workflows and extractions carry a hand-typed quality tier
("excellent") with no score and no validation run. The editors' Quality
card read that as validated and showed a green "excellent" shield.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.routers import extractions as extractions_router
from app.routers import workflows as workflows_router


def _meta(score=None, tier="excellent", test_case_count=0):
    return SimpleNamespace(
        quality_score=score, quality_tier=tier, last_validated_at=None,
        regression_pending_review=False, validation_run_count=0, test_case_count=test_case_count,
    )


def _patches(meta, latest, kind, item_id):
    """The card's lookups, now in quality_service.item_quality_statuses."""
    if meta is not None:
        meta.item_id = item_id
    verified = MagicMock()
    verified.find.return_value.to_list = AsyncMock(return_value=[meta] if meta is not None else [])
    return (
        patch("app.services.quality_service.VerifiedItemMetadata", verified),
        patch("app.services.quality_service.get_latest_validations",
              AsyncMock(return_value={(kind, item_id): latest} if latest else {})),
    )


async def _workflow_status(meta, latest=None):
    p1, p2 = _patches(meta, latest, "workflow", "wf-1")
    wf = SimpleNamespace(id="wf-1", validation_plan=[], steps=[])
    with p1, p2, patch.object(workflows_router, "get_authorized_workflow", AsyncMock(return_value=wf)):
        return await workflows_router.get_workflow_quality_status("wf-1", user=MagicMock())


async def _extraction_status(meta, latest=None):
    p1, p2 = _patches(meta, latest, "search_set", "ss-1")
    ss = SimpleNamespace(uuid="ss-1", id=None, extraction_config={})
    with p1, p2, patch.object(extractions_router, "_get_search_set_or_404", AsyncMock(return_value=ss)):
        return await extractions_router.get_extraction_quality_status("ss-1", user=MagicMock())


@pytest.mark.asyncio
@pytest.mark.parametrize("status_of", [_workflow_status, _extraction_status])
async def test_an_author_tier_alone_is_unvalidated(status_of):
    result = await status_of(_meta())
    assert result["status"] == "unvalidated"
    assert result["tier"] is None
    assert result["tier_asserted"] == "excellent"


@pytest.mark.asyncio
@pytest.mark.parametrize("status_of", [_workflow_status, _extraction_status])
async def test_a_measured_score_is_still_validated(status_of):
    result = await status_of(_meta(score=91.0))
    assert result["status"] == "validated"
    assert result["tier"] == "excellent"
    assert "tier_asserted" not in result


@pytest.mark.asyncio
@pytest.mark.parametrize("status_of", [_workflow_status, _extraction_status])
async def test_a_validation_run_is_still_validated(status_of):
    latest = {"score": 72.0, "created_at": "2026-10-01T00:00:00+00:00", "extraction_config": {}}
    config = SimpleNamespace(get_quality_config=lambda: {"quality_tiers": {"good": {"min_score": 70}, "fair": {"min_score": 50}}})
    with patch("app.models.system_config.SystemConfig.get_config", AsyncMock(return_value=config)):
        result = await status_of(_meta(), latest)
    assert result["status"] == "validated"
    assert result["score"] == 72.0
    assert result["tier"] == "good"


@pytest.mark.asyncio
@pytest.mark.parametrize("status_of", [_workflow_status, _extraction_status])
async def test_quality_status_preserves_sample_size_and_run_count(status_of):
    latest = {"score": 91.0, "num_test_cases": 2, "num_runs": 3, "extraction_config": {}}
    # The recorded score's own count, which validation writes with it.
    result = await status_of(_meta(score=91.0, test_case_count=6), latest)
    assert result["num_test_cases"] == 6
    assert result["num_runs"] == 3
    # A score read from the run carries the run's count.
    config = SimpleNamespace(get_quality_config=lambda: {})
    with patch("app.models.system_config.SystemConfig.get_config", AsyncMock(return_value=config)):
        result = await status_of(_meta(), latest)
    assert result["num_test_cases"] == 2
