"""A KB step's model call (model_calls): reached as configured, on the
answering model's endpoint, or not at all."""

import asyncio

import pytest

from app.services import model_calls

GPT = {"id": "m1", "name": "openai/gpt-oss-120b", "endpoint": "https://router.example/v1", "api_key": "k"}
OPUS = {"id": "m2", "name": "claude-opus-5-5", "endpoint": ""}


def _doc(*models):
    return {"available_models": [dict(m) for m in models]}


def test_a_model_is_reachable_as_configured_on_the_answering_models_endpoint_or_as_that_model():
    assert model_calls.reachable("qwen/qwen3.5-122b", GPT["name"], _doc(GPT))
    assert model_calls.reachable(OPUS["name"], GPT["name"], _doc(GPT, OPUS))
    assert model_calls.reachable("m", "m", None)
    # The answering model has no endpoint of its own (a provider's default API), or no model list at all.
    assert not model_calls.reachable("qwen/qwen3.5-122b", OPUS["name"], _doc(OPUS))
    assert not model_calls.reachable("qwen/qwen3.5-122b", "m", None)


def test_the_answering_models_endpoint_carries_a_step_model_not_configured():
    doc = model_calls.with_model("qwen/qwen3.5-122b", GPT["name"], _doc(GPT))
    added = next(m for m in doc["available_models"] if m["name"] == "qwen/qwen3.5-122b")
    assert added["endpoint"] == GPT["endpoint"] and "id" not in added


def test_an_unreachable_step_model_fails_at_once_without_a_call(monkeypatch):
    from app.services import llm_service

    def no_call(*a, **k):
        raise AssertionError("no model is built for an unreachable step")

    monkeypatch.setattr(llm_service, "get_agent_model", no_call)
    ask = model_calls.model_ask(OPUS["name"], _doc(OPUS))
    with pytest.raises(model_calls.ModelUnavailable):
        asyncio.run(ask("qwen/qwen3.5-122b", "instructions", "prompt", 50))
