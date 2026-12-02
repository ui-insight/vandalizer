"""A KB step's model call (model_calls): reached as configured, on the
answering model's endpoint, or not at all."""

import asyncio

import pytest

from app.services import model_calls

GPT = {"id": "m1", "name": "openai/gpt-oss-120b", "endpoint": "https://router.example/v1", "api_key": "k"}
OPUS = {"id": "m2", "name": "claude-opus-5-5", "endpoint": ""}


def _doc(*models, **chat_config):
    return {"available_models": [dict(m) for m in models], "chat_config": chat_config}


QWEN_NAMED = {"answer_repair_checker_model": "qwen/qwen3.5-122b"}


def test_a_model_is_reachable_as_configured_on_the_answering_models_endpoint_or_as_that_model():
    assert model_calls.reachable("qwen/qwen3.5-122b", GPT["name"], _doc(GPT, **QWEN_NAMED))
    assert model_calls.reachable(OPUS["name"], GPT["name"], _doc(GPT, OPUS))
    assert model_calls.reachable("m", "m", None)
    # Not configured and not named by an admin: a built-in default, never borrowed.
    assert not model_calls.reachable("qwen/qwen3.5-122b", GPT["name"], _doc(GPT))
    # The answering model has no endpoint of its own (a provider's default API), or no model list at all.
    assert not model_calls.reachable("qwen/qwen3.5-122b", OPUS["name"], _doc(OPUS, **QWEN_NAMED))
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
    ask = model_calls.model_ask(OPUS["name"], _doc(OPUS, **QWEN_NAMED))
    with pytest.raises(model_calls.ModelUnavailable):
        asyncio.run(ask("qwen/qwen3.5-122b", "instructions", "prompt", 50))


def test_a_default_step_model_nobody_configured_runs_on_the_answering_model(monkeypatch):
    """A built-in default (tuned on one deployment) is never called on this
    deployment's endpoint and key unless an admin set it up or named it."""
    from app.services import llm_service

    built: list[str] = []

    def record(model, **k):
        built.append(model)
        raise RuntimeError("stop before a real call")

    monkeypatch.setattr(llm_service, "get_agent_model", record)
    for doc in (_doc(GPT), _doc(OPUS)):
        ask = model_calls.model_ask(doc["available_models"][0]["name"], doc)
        with pytest.raises(RuntimeError):
            asyncio.run(ask("qwen/qwen3.5-122b", "instructions", "prompt", 50))
    assert built == [GPT["name"], OPUS["name"]]
    assert model_calls.effective_model("qwen/qwen3.5-122b", GPT["name"], _doc(GPT, **QWEN_NAMED)) == "qwen/qwen3.5-122b"
    assert model_calls.effective_model(OPUS["name"], GPT["name"], _doc(GPT, OPUS)) == OPUS["name"]
