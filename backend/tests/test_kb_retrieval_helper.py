"""``kb_retrieval_helper_enabled`` runs a chat turn's knowledge-base search
steps — the section pick, the reworded searches, the follow-up condensing,
rewrite and rerank — on ``kb_retrieval_helper_model`` instead of the turn's
model. A helper not in System Config borrows the answering model's endpoint.
Off, or when the helper cannot be called, the turn's model searches."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.services import chat_service
from app.services import kb_retrieval_helper as H
from app.services.kb_validation_service import _active_system_config_doc

GPT = {"id": "m1", "name": "openai/gpt-oss-120b", "tag": "openai", "endpoint": "https://router.example/v1",
       "api_key": "k-router", "api_protocol": ""}
OPUS = {"id": "m2", "name": "claude-opus-5-5", "tag": "anthropic", "endpoint": "", "api_key": "k-anthropic",
        "api_protocol": "anthropic"}
KIMI = "moonshotai/kimi-k3"


def _doc(models=(GPT, OPUS), **chat_config):
    return {"available_models": [dict(m) for m in models], "chat_config": chat_config}


ON = {"kb_retrieval_helper_enabled": True}


OFF = {"kb_retrieval_helper_enabled": False}


def test_on_unless_chat_config_turns_it_off():
    # On by default; the default helper counts only once this deployment set it up.
    assert H.helper_model(_doc((GPT, OPUS, {"name": KIMI, "endpoint": ""})), GPT["name"]) == KIMI
    assert H.helper_model(_doc(kb_retrieval_helper_model=KIMI), GPT["name"]) == KIMI
    assert H.helper_model(_doc(**OFF), GPT["name"]) is None
    assert H.helper_model(_doc(**OFF, kb_retrieval_helper_model="qwen/qwen3.5-122b"), GPT["name"]) is None
    # With no model list it cannot be called on the answering model's endpoint.
    assert H.helper_model(None, GPT["name"]) is None


def test_on_the_default_helper_is_kimi_and_another_can_be_named():
    assert KIMI == H.DEFAULT_MODEL
    # Never set up, never named: not borrowed onto the answering model's endpoint and key.
    assert H.helper_model(_doc(**ON), GPT["name"]) is None
    named = _doc(**ON, kb_retrieval_helper_model="qwen/qwen3.5-122b")
    assert H.helper_model(named, GPT["name"]) == "qwen/qwen3.5-122b"


def test_a_helper_naming_the_answering_model_is_no_helper():
    assert H.helper_model(_doc(**ON, kb_retrieval_helper_model=GPT["name"]), GPT["name"]) is None
    assert H.helper_model(_doc(**ON), None) is None


def test_a_helper_that_cannot_be_called_is_not_used():
    # Not configured, and the answering model is not either.
    assert H.helper_model(_doc(**ON), "some/unknown-model") is None
    # Not configured, and the answering model has no endpoint to borrow (a provider's default API).
    assert H.helper_model(_doc(**ON), OPUS["name"]) is None


def test_a_configured_helper_is_used_whatever_the_answering_model():
    kimi = {"id": "m3", "name": KIMI, "endpoint": "https://other.example/v1", "api_key": "k-other"}
    doc = _doc(models=(GPT, OPUS, kimi), **ON)
    assert H.helper_model(doc, OPUS["name"]) == KIMI
    assert H.with_helper(doc, KIMI, OPUS["name"]) is doc


def test_an_unconfigured_helper_borrows_the_answering_models_endpoint():
    doc = _doc(**ON)
    out = H.with_helper(doc, KIMI, GPT["name"])
    entry = next(m for m in out["available_models"] if m["name"] == KIMI)
    assert {k: entry[k] for k in ("endpoint", "api_key", "api_protocol", "tag")} == \
        {k: GPT[k] for k in ("endpoint", "api_key", "api_protocol", "tag")}
    assert "id" not in entry
    assert [m["name"] for m in doc["available_models"]] == [GPT["name"], OPUS["name"]]  # not changed in place


def _record(monkeypatch):
    """Fakes for the search's model steps, recording the model each was given
    and whether the System Config snapshot held it at that moment."""
    seen = []

    def held(model):
        return any(m.get("name") == model for m in (_active_system_config_doc.get() or {}).get("available_models") or [])

    async def retrieve(kb_uuid, message, model_name, manifest=None, history=None):
        seen.append(("retrieve", model_name, held(model_name)))
        await asyncio.sleep(0)
        return []

    async def pick(kbs, message, model_name, history=None, effort=None):
        seen.append(("pick", model_name, held(model_name)))
        return None

    monkeypatch.setattr(chat_service, "_retrieve_kb_results", retrieve)
    monkeypatch.setattr(chat_service, "_pick_section", pick)
    monkeypatch.setattr("app.services.kb_validation_service._ensure_system_config_loaded", AsyncMock())
    return seen


@pytest.mark.parametrize("kbs", [[("kb-a", "A")], [("kb-a", "A"), ("kb-b", "B")]])
async def test_on_the_search_steps_run_on_the_helper_and_the_snapshot_holds_it_only_meanwhile(monkeypatch, kbs):
    seen = _record(monkeypatch)
    doc = _doc(**ON, kb_retrieval_helper_model=KIMI)
    token = _active_system_config_doc.set(doc)
    try:
        assert await chat_service._build_multi_kb_segment(kbs, "Can we buy a truck?", GPT["name"]) == (None, [])
        assert _active_system_config_doc.get() is doc
    finally:
        _active_system_config_doc.reset(token)
    assert {s[0] for s in seen} == {"retrieve", "pick"}
    assert all(model == KIMI and held for _, model, held in seen)


async def test_off_the_search_steps_run_on_the_turns_model(monkeypatch):
    seen = _record(monkeypatch)
    doc = _doc(**OFF)
    token = _active_system_config_doc.set(doc)
    try:
        await chat_service._build_multi_kb_segment([("kb-a", "A"), ("kb-b", "B")], "q", GPT["name"])
        assert _active_system_config_doc.get() is doc
    finally:
        _active_system_config_doc.reset(token)
    assert seen and all(model == GPT["name"] for _, model, _ in seen)


async def test_a_failed_helper_lookup_leaves_the_turns_model_searching(monkeypatch):
    seen = _record(monkeypatch)

    def boom(doc, model):
        raise RuntimeError("bad config")

    monkeypatch.setattr(H, "helper_model", boom)
    token = _active_system_config_doc.set(_doc(**ON))
    try:
        await chat_service._build_multi_kb_segment([("kb-a", "A")], "q", GPT["name"])
    finally:
        _active_system_config_doc.reset(token)
    assert seen and all(model == GPT["name"] for _, model, _ in seen)


async def test_the_snapshot_is_restored_when_the_search_raises(monkeypatch):
    _record(monkeypatch)

    async def fails(*args, **kwargs):
        raise chat_service.KBRetrievalFailed("down")

    monkeypatch.setattr(chat_service, "_search_kbs", fails)
    doc = _doc(**ON)
    token = _active_system_config_doc.set(doc)
    try:
        with pytest.raises(chat_service.KBRetrievalFailed):
            await chat_service._build_multi_kb_segment([("kb-a", "A")], "q", GPT["name"])
        assert _active_system_config_doc.get() is doc
    finally:
        _active_system_config_doc.reset(token)
