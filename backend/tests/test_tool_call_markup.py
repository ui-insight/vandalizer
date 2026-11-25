"""A tool call the model writes out as text never becomes the answer."""

from types import SimpleNamespace

import pytest
from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import RetryPromptPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from app.services.tool_call_markup import (
    UNFINISHED_NOTE,
    has_tool_call_markup,
    require_no_tool_call_markup,
    shown_answer,
)

# The two replies the attached-document eval got (2026-10-29), verbatim.
LNG_006 = (
    '<|start|>assistant<|channel|>commentary to=functions.search_documents <|constrain|>json='
    '{"query":"indirect rate","search_content":false}<|call|>'
)
LNG_009 = (
    '<|start|>assistant<|channel|>commentary to=functions.search_documents <|constrain|>json='
    '{"query":"Cost Sharing","search_content":true}<|call|>'
)


def _chunks(text: str, size: int = 7) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)]


@pytest.mark.parametrize("reply", [LNG_006, LNG_009])
def test_recognizes_the_eval_replies(reply):
    assert has_tool_call_markup(reply)


@pytest.mark.parametrize("reply", [
    "The indirect rate is 54.5% of MTDC (p. 3).",
    "Costs < $10,000 and ratios like a <| b are left alone.",
    "",
])
def test_ordinary_replies_are_not_markup(reply):
    assert not has_tool_call_markup(reply)
    assert shown_answer(reply) == reply


@pytest.mark.parametrize("reply", [LNG_006, "Let me search the award." + LNG_009])
def test_markup_left_at_the_end_of_the_run_is_never_shown(reply):
    assert shown_answer(reply) == UNFINISHED_NOTE
    assert "ask again" in UNFINISHED_NOTE


# --- The output validator, driven the way chat_stream drives the agent ---

def _agent(searches: list[str], model=None) -> Agent:
    """The eval's failure: markup first; sent back, the model calls the tool."""

    async def default(messages, info: AgentInfo):
        last = messages[-1].parts
        if any(isinstance(p, RetryPromptPart) for p in last):
            yield {0: DeltaToolCall(name="search_documents", json_args='{"query": "indirect rate"}')}
        elif any(isinstance(p, ToolReturnPart) for p in last):
            yield "The indirect rate is 54.5% of MTDC (p. 3)."
        else:
            for chunk in _chunks(LNG_006):
                yield chunk

    agent = Agent(FunctionModel(stream_function=model or default), deps_type=SimpleNamespace)

    @agent.tool
    def search_documents(ctx: RunContext[SimpleNamespace], query: str) -> list:
        searches.append(query)
        return []

    agent.output_validator(require_no_tool_call_markup)
    return agent


async def _run(agent: Agent, deps=None) -> str:
    """The run's output, with the agent driven node by node as chat_stream drives it."""
    async with agent.iter("What is the indirect rate?", deps=deps or SimpleNamespace()) as run:
        async for node in run:
            if Agent.is_model_request_node(node) or Agent.is_call_tools_node(node):
                async with node.stream(run.ctx) as stream:
                    async for _ in stream:
                        pass
    return run.result.output


@pytest.mark.asyncio
async def test_markup_is_sent_back_and_the_model_makes_the_call():
    searches: list[str] = []
    output = await _run(_agent(searches))
    assert searches == ["indirect rate"]
    assert output == shown_answer(output) == "The indirect rate is 54.5% of MTDC (p. 3)."


@pytest.mark.asyncio
async def test_with_no_retry_left_the_run_ends_without_an_error_and_shows_the_note():
    async def stubborn(messages, info: AgentInfo):
        yield LNG_009

    output = await _run(_agent([], model=stubborn))
    assert output == LNG_009  # accepted rather than failing the turn
    assert shown_answer(output) == UNFINISHED_NOTE


@pytest.mark.asyncio
async def test_the_chat_agent_sends_markup_back(monkeypatch):
    from app.services import llm_service

    requests: list[list[str]] = []

    async def model(messages, info: AgentInfo):
        requests.append([type(p).__name__ for p in messages[-1].parts])
        yield LNG_006 if len(requests) == 1 else "The indirect rate is 54.5% of MTDC (p. 3)."

    monkeypatch.setattr(llm_service, "get_agent_model", lambda *a, **k: FunctionModel(stream_function=model))
    llm_service._agentic_chat_agent_cache.clear()
    try:
        agent = llm_service.create_agentic_chat_agent("unit-test-model", system_config_doc={})
        deps = SimpleNamespace(
            conversation=SimpleNamespace(pending_confirmations=[]), turn_marker=1, queued_user_parts=[],
        )
        output = await _run(agent, deps)
    finally:
        llm_service._agentic_chat_agent_cache.clear()
    assert len(requests) == 2
    assert "RetryPromptPart" in requests[1]
    assert output == "The indirect rate is 54.5% of MTDC (p. 3)."
