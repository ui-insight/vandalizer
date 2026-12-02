"""Suggested grounding queries keep each rationale with its query, and
queueing a run's source tracing never raises."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import prompt_improvement_service as pis
from app.services.prompt_improvement_service import GroundingQuerySuggestion


async def _suggest(output: GroundingQuerySuggestion, **kwargs):
    agent = MagicMock()
    agent.run = AsyncMock(return_value=SimpleNamespace(output=output))
    with patch.object(pis.SystemConfig, "get_config", AsyncMock(return_value=None)), \
         patch("app.services.config_service.get_default_model_name", AsyncMock(return_value="m")), \
         patch("app.services.llm_service.get_agent_model", return_value="m"), \
         patch.object(pis, "Agent", return_value=agent):
        return await pis.suggest_grounding_queries(**{"prompt": "Summarize the budget", **kwargs}), agent


@pytest.mark.asyncio
async def test_a_blank_query_takes_its_own_rationale_with_it():
    out, _ = await _suggest(GroundingQuerySuggestion(
        queries=["", "cost sharing", "de minimis rate"],
        rationale=["blank", "why cost sharing", "why de minimis"],
    ))
    assert out == {"queries": ["cost sharing", "de minimis rate"], "rationale": ["why cost sharing", "why de minimis"]}


@pytest.mark.asyncio
async def test_non_string_base_titles_are_read_as_text():
    _, agent = await _suggest(
        GroundingQuerySuggestion(queries=["q"], rationale=["r"]),
        knowledge_bases=[{"title": 5, "description": 7}],
    )
    assert "- 5: 7" in agent.run.call_args.args[0]


def test_queueing_sourcing_for_an_unreadable_run_id_does_not_raise():
    from app.tasks import sourcing_tasks

    db = MagicMock()
    with patch.object(sourcing_tasks, "sourcing_enabled", return_value=True):
        sourcing_tasks.queue_run_sourcing(db, "not-an-object-id", [])
    db.workflow_result.update_one.assert_not_called()


def test_suggest_request_caps_the_client_supplied_knowledge_bases():
    from pydantic import ValidationError

    from app.routers.workflows import SuggestKbQueriesRequest

    ok = SuggestKbQueriesRequest(prompt="p", knowledge_bases=[{"title": "NSF PAPPG", "description": None}])
    assert ok.knowledge_bases[0].title == "NSF PAPPG"
    with pytest.raises(ValidationError):
        SuggestKbQueriesRequest(prompt="p", knowledge_bases=[{"title": "t"}] * 21)
    with pytest.raises(ValidationError):
        SuggestKbQueriesRequest(prompt="p", knowledge_bases=[{"title": "t" * 501}])
    with pytest.raises(ValidationError):
        SuggestKbQueriesRequest(prompt="p", knowledge_bases=[{"title": "t", "description": "d" * 10_001}])
