"""Chat validation tools and the model question.

Pins three things: an explicitly requested model is resolved against the
configured list before any LLM spend and forwarded to the service; the chat
session's model is NOT smuggled in as a forced override when the user didn't
ask for one; and get_quality_info exposes a per-model comparison with the
onboarding demo's fabricated run excluded.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import chat_tools

# Before the fixture below stands in for it.
_real_quality_config = chat_tools._quality_config


@pytest.fixture(autouse=True)
def _default_quality_settings():
    """The default tier cut-offs and no catalog review flag, without a database."""
    from app.models.system_config import DEFAULT_QUALITY_CONFIG

    with patch.object(chat_tools, "_quality_config", AsyncMock(return_value=DEFAULT_QUALITY_CONFIG)):
        yield


def _ctx(**overrides):
    ctx = MagicMock()
    deps = MagicMock()
    deps.user_id = "user1"
    deps.team_id = "team1"
    deps.model_name = "chat-session-model"
    for k, v in overrides.items():
        setattr(deps, k, v)
    ctx.deps = deps
    return ctx


def _search_set():
    ss = MagicMock()
    ss.uuid = "ss-1"
    ss.title = "Grant Fields"
    ss.verified = True
    ss.user_id = "user1"
    ss.team_id = "team1"
    return ss


def _sys_cfg_with_models():
    cfg = MagicMock()
    cfg.available_models = [
        {"name": "gpt-x-large", "tag": "smart"},
        {"name": "local-llama", "tag": "local"},
    ]
    return cfg


def _tc_count(n):
    chain = MagicMock()
    chain.count = AsyncMock(return_value=n)
    return MagicMock(return_value=chain)


def _latest_run_chain(run):
    find_chain = MagicMock()
    find_chain.sort.return_value.first_or_none = AsyncMock(return_value=run)
    return find_chain


class TestRunValidationModel:
    @pytest.mark.asyncio
    async def test_unknown_model_is_rejected_before_any_llm_spend(self):
        with (
            patch.object(chat_tools, "SearchSet") as MockSS,
            patch.object(chat_tools, "ExtractionTestCase") as MockTC,
            patch("app.models.system_config.SystemConfig") as MockCfg,
            patch.object(chat_tools, "_confirm_gate", new_callable=AsyncMock, return_value=None),
            patch(
                "app.services.extraction_validation_service.run_validation",
                new_callable=AsyncMock,
            ) as mock_run,
        ):
            MockSS.find_one = AsyncMock(return_value=_search_set())
            MockTC.find = _tc_count(2)
            MockCfg.get_config = AsyncMock(return_value=_sys_cfg_with_models())

            result = await chat_tools.run_validation(
                _ctx(), "ss-1", model="gpt-typo", confirmed=True,
            )

        assert "error" in result
        assert "gpt-typo" in result["error"]
        assert "gpt-x-large" in result.get("hint", "")
        mock_run.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_explicit_model_resolves_tag_and_is_forwarded(self):
        run = MagicMock(score=88.0, score_breakdown={}, model="local-llama")
        with (
            # The configured tier cut-offs: not what this test is about.
            patch("app.services.quality_service.compute_quality_tier", return_value="good"),
            patch.object(chat_tools, "SearchSet") as MockSS,
            patch.object(chat_tools, "ExtractionTestCase") as MockTC,
            patch.object(chat_tools, "ValidationRun") as MockVR,
            patch("app.models.system_config.SystemConfig") as MockCfg,
            patch.object(chat_tools, "_confirm_gate", new_callable=AsyncMock, return_value=None),
            patch(
                "app.services.extraction_validation_service.run_validation",
                new_callable=AsyncMock, return_value={"aggregate_accuracy": 0.9,
                                                      "aggregate_consistency": 0.9},
            ) as mock_run,
        ):
            MockSS.find_one = AsyncMock(return_value=_search_set())
            MockTC.find = _tc_count(2)
            MockVR.find.return_value = _latest_run_chain(run)
            MockCfg.get_config = AsyncMock(return_value=_sys_cfg_with_models())

            result = await chat_tools.run_validation(
                _ctx(), "ss-1", model="local", confirmed=True,
            )

        assert mock_run.await_args.kwargs["model"] == "local-llama"
        assert result["model_requested"] == "local-llama"
        assert result["model"] == "local-llama"

    @pytest.mark.asyncio
    async def test_chat_session_model_is_not_a_forced_override(self):
        # No explicit request: the service must receive model=None so the
        # template's own configuration decides — the chat session's model
        # would otherwise silently override an optimizer-applied config.
        run = MagicMock(score=88.0, score_breakdown={}, model="cfg-model")
        with (
            patch("app.models.system_config.SystemConfig.get_config", AsyncMock(return_value=MagicMock())),
            patch("app.services.quality_service.compute_quality_tier", return_value="good"),
            patch.object(chat_tools, "SearchSet") as MockSS,
            patch.object(chat_tools, "ExtractionTestCase") as MockTC,
            patch.object(chat_tools, "ValidationRun") as MockVR,
            patch.object(chat_tools, "_confirm_gate", new_callable=AsyncMock, return_value=None),
            patch(
                "app.services.extraction_validation_service.run_validation",
                new_callable=AsyncMock, return_value={"aggregate_accuracy": 0.9,
                                                      "aggregate_consistency": 0.9},
            ) as mock_run,
        ):
            MockSS.find_one = AsyncMock(return_value=_search_set())
            MockTC.find = _tc_count(2)
            MockVR.find.return_value = _latest_run_chain(run)

            result = await chat_tools.run_validation(_ctx(), "ss-1", confirmed=True)

        assert mock_run.await_args.kwargs["model"] is None
        assert result["model_requested"] is None
        # The label still reports what actually ran.
        assert result["model"] == "cfg-model"


class TestQualityInfoModelComparison:
    @pytest.mark.asyncio
    async def test_groups_by_model_and_excludes_demo_seed(self):
        def _run(model, score, source=None):
            return SimpleNamespace(model=model, score=score, source=source)

        latest = MagicMock()
        latest.score = 90.0
        latest.accuracy = 0.9
        latest.consistency = 0.9
        latest.grade = None
        latest.num_test_cases = 3
        latest.num_runs = 3
        latest.model = "gpt-x-large"
        latest.created_at = None
        latest.score_breakdown = None

        all_runs = [
            _run("gpt-x-large", 90.0),
            _run("gpt-x-large", 80.0),
            _run("local-llama", 70.0),
            _run(None, 60.0),
            _run(None, 92.0, source="demo_seed"),  # fabricated demo — excluded
        ]

        find_chain = MagicMock()
        find_chain.sort.return_value.first_or_none = AsyncMock(return_value=latest)
        find_chain.to_list = AsyncMock(return_value=all_runs)

        alert_chain = MagicMock()
        alert_chain.sort.return_value.limit.return_value.to_list = AsyncMock(return_value=[])

        with (
            patch.object(chat_tools, "ValidationRun") as MockVR,
            patch.object(chat_tools, "QualityAlert") as MockQA,
            patch(
                "app.services.optimization_summary.latest_optimization_summary",
                new_callable=AsyncMock, return_value=None,
            ),
            patch.object(chat_tools, "_quality_item", AsyncMock(return_value=chat_tools._QualityItem("KB", "kb-1", None))),
            patch("app.services.quality_service.kb_quality_status", AsyncMock(return_value={
                "status": "validated", "score": 90.0, "tier": "excellent", "last_validated_at": None})),
        ):
            MockVR.find.return_value = find_chain
            MockQA.find.return_value = alert_chain

            result = await chat_tools.get_quality_info(_ctx(), "knowledge_base", "kb-1")

        comparison = result["model_comparison"]
        # The comparison reads scored, non-smoke-test runs, as the score does.
        comparison_query = MockVR.find.call_args_list[-1].args[0]
        from app.services.quality_service import NOT_SMOKE_TEST
        assert NOT_SMOKE_TEST in comparison_query["$and"]
        assert {"item_kind": "knowledge_base", "item_id": "kb-1", "score": {"$ne": None}} in comparison_query["$and"]
        assert [c["model"] for c in comparison] == ["gpt-x-large", "local-llama", "(unattributed)"]
        assert comparison[0]["avg_score"] == 85.0
        assert comparison[0]["run_count"] == 2
        # The demo run's 92 is nowhere: unattributed avg is the real 60.
        assert comparison[2]["avg_score"] == 60.0
        assert comparison[2]["run_count"] == 1


class TestQualityInfoMatchesListings:
    """get_quality_info names the tier and the review flag as the listings do."""

    @staticmethod
    def _latest(score):
        latest = MagicMock()
        latest.score = score
        latest.accuracy = latest.consistency = 0.9
        latest.grade = None
        latest.num_test_cases = latest.num_runs = 3
        latest.model = "gpt-x"
        latest.created_at = None
        latest.score_breakdown = None
        return latest

    async def _quality_info(self, score, *, quality_config=None, pending=False, flag_lookup=None):
        """get_quality_info for a KB, its badge read by quality_service with
        only the database stood in for."""
        from app.models.system_config import DEFAULT_QUALITY_CONFIG

        find_chain = MagicMock()
        find_chain.sort.return_value.first_or_none = AsyncMock(return_value=self._latest(score))
        find_chain.to_list = AsyncMock(return_value=[])
        alert_chain = MagicMock()
        alert_chain.sort.return_value.limit.return_value.to_list = AsyncMock(return_value=[])
        run = {"score": score, "result_snapshot": {}, "created_at": None, "num_queries_judged": 3}
        config = MagicMock(get_quality_config=MagicMock(return_value=quality_config or DEFAULT_QUALITY_CONFIG))
        flags = MagicMock()
        flags.find.return_value.count = flag_lookup or AsyncMock(return_value=1 if pending else 0)
        with (
            patch.object(chat_tools, "ValidationRun") as MockVR,
            patch.object(chat_tools, "QualityAlert") as MockQA,
            patch("app.services.optimization_summary.latest_optimization_summary", new_callable=AsyncMock, return_value=None),
            patch.object(chat_tools, "_quality_item", AsyncMock(return_value=chat_tools._QualityItem("KB", "kb-1", "65f0c0ffee0000000000abcd"))),
            patch("app.services.quality_service.get_latest_validations",
                  AsyncMock(return_value={("knowledge_base", "kb-1"): run})),
            patch("app.services.quality_service.SystemConfig.get_config", AsyncMock(return_value=config)),
            patch("app.services.quality_service.VerifiedItemMetadata", flags),
        ):
            MockVR.find.return_value = find_chain
            MockQA.find.return_value = alert_chain
            result = await chat_tools.get_quality_info(_ctx(), "knowledge_base", "kb-1")
        return result, flags

    @pytest.mark.asyncio
    async def test_tier_uses_the_configured_cut_offs(self):
        # The default "good" cut-off is 70: a 72 was "fair" here and "good" in a listing.
        result, _ = await self._quality_info(72.0)
        assert result["quality_tier"] == "good"
        assert result["quality"]["tier"] == "good"
        raised = {"quality_tiers": {"excellent": {"min_score": 95}, "good": {"min_score": 80}, "fair": {"min_score": 60}}}
        result, _ = await self._quality_info(92.0, quality_config=raised)
        assert result["quality_tier"] == "good"
        assert result["quality"]["tier"] == "good"
        result, _ = await self._quality_info(40.0, quality_config=raised)
        assert result["quality_tier"] == "poor"

    @pytest.mark.asyncio
    async def test_flags_a_score_drop_awaiting_review_by_either_id(self):
        result, flags = await self._quality_info(92.0, pending=True)
        assert result["needs_review"] is True
        assert result["quality"]["needs_review"] is True  # the badge reads it here
        assert flags.find.call_args.args[0]["item_id"] == {"$in": ["kb-1", "65f0c0ffee0000000000abcd"]}
        result, _ = await self._quality_info(92.0, pending=False)
        assert "needs_review" not in result


class TestQualityLookupsNeverFailTheAnswer:
    """Code review: the tier and review-flag lookups read the database, and a
    failure there must not turn a finished extraction or a score into an error."""

    @pytest.mark.asyncio
    async def test_settings_that_cannot_be_read_give_the_default_cut_offs(self):
        from app.models.system_config import DEFAULT_QUALITY_CONFIG

        failing = MagicMock()
        failing.get_config = AsyncMock(side_effect=RuntimeError("mongo timeout"))
        with patch("app.models.system_config.SystemConfig", failing):
            assert await _real_quality_config() == DEFAULT_QUALITY_CONFIG

    @pytest.mark.asyncio
    async def test_a_failed_review_flag_lookup_keeps_the_score(self):
        result, _ = await TestQualityInfoMatchesListings()._quality_info(
            92.0, flag_lookup=AsyncMock(side_effect=RuntimeError("mongo timeout")))
        assert result["score"] == 92.0
        assert result["quality_tier"] == "excellent"
        assert "needs_review" not in result
