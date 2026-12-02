"""``kb_retrieval_helper_fallback_enabled``: a KB search step the retrieval
helper fails or runs late on — the section pick, the reworded searches and
the question's split, the expected passages, the follow-up rewrite — is
asked once of the answering model. Off, outside a helper turn, or for the
answering model's own failures, the step hands over nothing as before (the
rewrite falls back to keyword carryover)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import chat_service, kb_hypothetical, kb_paraphrase, kb_sections
from app.services import kb_retrieval as kr
from app.services import kb_retrieval_helper as H
from app.services import kb_validation_service as kvs
from app.services.kb_validation_service import _active_system_config_doc
from tests.test_kb_precise_retrieval import KB, _store, precise  # noqa: F401 — fixture

GPT, KIMI = "openai/gpt-oss-120b", "moonshotai/kimi-k3"
QUESTION = "Our department earns fees from a service the grant paid for. Who keeps that money?"
RECENT = [("user", "What is the IRB expiration date?"), ("assistant", "It expires on 2027-03-01.")]
PASSAGE = ("Program income earned during the period of performance is retained by the recipient and added to "
           "the funds committed to the project.")


class Agent:
    def __init__(self, output="", fail=None):
        self.output, self.fail, self.calls = output, fail, 0

    async def run(self, prompt):
        self.calls += 1
        await asyncio.sleep(0)
        if self.fail is not None:
            raise self.fail
        return SimpleNamespace(output=self.output, usage=lambda: None)


def _caches():
    return (kb_sections._CACHE, kb_paraphrase._CACHE, kb_hypothetical._CACHE)


@pytest.fixture
def agents(monkeypatch):
    """One stub agent per model name; fill in per test."""
    by_model: dict[str, Agent] = {}
    monkeypatch.setattr("app.services.kb_validation_service._get_or_build_agent",
                        lambda purpose, model_name, *a, **k: by_model[model_name])
    monkeypatch.setattr("app.services.llm_service.build_thinking_model_settings", lambda *a, **k: {})
    for cache in _caches():
        cache.clear()
    yield by_model
    for cache in _caches():
        cache.clear()


@pytest.fixture
def helper_turn():
    """A turn whose search runs on the helper with the fallback on."""
    token = H._TURN.set((KIMI, GPT))
    yield
    H._TURN.reset(token)


def test_the_fallback_is_on_unless_chat_config_turns_it_off():
    # On by default, as live on the KB accuracy eval's configuration.
    assert H.fallback_enabled(None) is True
    assert H.fallback_enabled({"chat_config": {"kb_retrieval_helper_enabled": True}}) is True
    assert H.fallback_enabled({"chat_config": {"kb_retrieval_helper_fallback_enabled": False}}) is False


def test_only_the_helpers_failures_fall_back_and_only_in_a_helper_turn():
    assert H.fallback(KIMI) is None
    token = H._TURN.set((KIMI, GPT))
    try:
        assert H.fallback(KIMI) == GPT
        assert H.fallback(GPT) is None
        assert H.fallback(None) is None
    finally:
        H._TURN.reset(token)


# ---------------------------------------------------------------------------
# The section pick
# ---------------------------------------------------------------------------

def _bases():
    return [(KB, "Uniform Guidance", kr.index_for(_store(), KB))]


@pytest.mark.parametrize("failure", [asyncio.TimeoutError(), RuntimeError("503")])
@pytest.mark.usefixtures("precise")
async def test_a_failed_helper_pick_is_asked_of_the_answering_model(agents, helper_turn, failure):
    agents[KIMI] = Agent(fail=failure)
    agents[GPT] = Agent('{"sections": ["A|200.307"]}')
    assert await kb_sections.pick(_bases(), "Whose is the fee revenue?", None, KIMI) == (KB, "200.307")
    assert agents[KIMI].calls == agents[GPT].calls == 1


@pytest.mark.usefixtures("precise")
async def test_off_a_failed_helper_pick_hands_over_nothing(agents):
    agents[KIMI] = Agent(fail=asyncio.TimeoutError())
    agents[GPT] = Agent('{"sections": ["A|200.307"]}')
    assert await kb_sections.pick(_bases(), "Whose is the fee revenue?", None, KIMI) is None
    assert agents[GPT].calls == 0


@pytest.mark.usefixtures("precise")
async def test_the_answering_models_own_failed_pick_is_not_asked_again(agents, helper_turn):
    agents[GPT] = Agent(fail=RuntimeError("503"))
    assert await kb_sections.pick(_bases(), "Whose is the fee revenue?", None, GPT) is None
    assert agents[GPT].calls == 1


# ---------------------------------------------------------------------------
# The reworded searches and the split
# ---------------------------------------------------------------------------

async def test_a_failed_helper_rewording_is_asked_of_the_answering_model_and_cached_as_its(agents, helper_turn):
    agents[KIMI] = Agent(fail=asyncio.TimeoutError())
    agents[GPT] = Agent("disposition of program income\nprogram income earned by the recipient")
    out = await kb_paraphrase._ask("paraphraser", kb_paraphrase.SYSTEM_PROMPT, QUESTION, KIMI, 2)
    assert out == ["disposition of program income", "program income earned by the recipient"]
    assert ("paraphraser", KIMI, QUESTION) not in kb_paraphrase._CACHE
    assert ("paraphraser", GPT, QUESTION) in kb_paraphrase._CACHE


async def test_a_failed_helper_split_is_asked_of_the_answering_model(agents, helper_turn):
    agents[KIMI] = Agent(fail=RuntimeError("503"))
    agents[GPT] = Agent("program income retained by the recipient\nreporting of program income")
    assert await kb_paraphrase.parts(QUESTION, KIMI) == ["program income retained by the recipient",
                                                         "reporting of program income"]


async def test_off_a_failed_helper_rewording_hands_over_nothing(agents):
    agents[KIMI] = Agent(fail=asyncio.TimeoutError())
    agents[GPT] = Agent("disposition of program income")
    assert await kb_paraphrase._ask("paraphraser", kb_paraphrase.SYSTEM_PROMPT, QUESTION, KIMI, 2) == []
    assert agents[GPT].calls == 0


# ---------------------------------------------------------------------------
# The expected passages
# ---------------------------------------------------------------------------

async def test_a_failed_helper_expected_passage_is_asked_of_the_answering_model(agents, helper_turn):
    agents[KIMI] = Agent(fail=asyncio.TimeoutError())
    agents[GPT] = Agent(PASSAGE)
    assert await kb_hypothetical.hypotheticals(QUESTION, KIMI) == [PASSAGE] * len(kb_hypothetical.KINDS)
    assert agents[GPT].calls == len(kb_hypothetical.KINDS)


async def test_off_a_failed_helper_expected_passage_hands_over_nothing(agents):
    agents[KIMI] = Agent(fail=asyncio.TimeoutError())
    agents[GPT] = Agent(PASSAGE)
    assert await kb_hypothetical.hypotheticals(QUESTION, KIMI) == []
    assert agents[GPT].calls == 0


# ---------------------------------------------------------------------------
# The follow-up rewrite
# ---------------------------------------------------------------------------

async def test_a_failed_helper_rewrite_is_asked_of_the_answering_model(agents, helper_turn):
    agents[KIMI] = Agent(fail=asyncio.TimeoutError())
    agents[GPT] = Agent("IRB expiration date renewal year 2")
    assert await kvs.condense_retrieval_query("what about year 2?", RECENT, KIMI) == \
        ("IRB expiration date renewal year 2", 0)


async def test_when_both_rewrites_fail_the_keyword_carryover_stands(agents, helper_turn):
    agents[KIMI] = Agent(fail=asyncio.TimeoutError())
    agents[GPT] = Agent(fail=RuntimeError("422"))
    query, tokens = await kvs.condense_retrieval_query("what about year 2?", RECENT, KIMI)
    assert (query, tokens) == ("What is the IRB expiration date?\nwhat about year 2?", 0)
    assert agents[KIMI].calls == agents[GPT].calls == 1


async def test_off_a_failed_helper_rewrite_uses_the_keyword_carryover(agents):
    agents[KIMI] = Agent(fail=asyncio.TimeoutError())
    agents[GPT] = Agent("IRB expiration date renewal year 2")
    query, _ = await kvs.condense_retrieval_query("what about year 2?", RECENT, KIMI)
    assert query == "What is the IRB expiration date?\nwhat about year 2?"
    assert agents[GPT].calls == 0


# ---------------------------------------------------------------------------
# The turn
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("on", [True, False])
async def test_a_helper_turn_sets_the_fallback_when_on_and_only_while_it_searches(monkeypatch, on):
    seen = []

    async def search(kbs, message, model_name, **kwargs):
        seen.append((model_name, H.fallback(model_name)))
        task = asyncio.ensure_future(asyncio.sleep(0, result=H.fallback(model_name)))
        seen.append(("task", await task))
        return None, []

    monkeypatch.setattr(chat_service, "_search_kbs", search)
    monkeypatch.setattr("app.services.kb_validation_service._ensure_system_config_loaded", AsyncMock())
    doc = {"available_models": [{"name": GPT, "endpoint": "https://router.example/v1", "api_key": "k"}],
           "chat_config": {"kb_retrieval_helper_enabled": True, "kb_retrieval_helper_model": KIMI,
                           "kb_retrieval_helper_fallback_enabled": on}}
    token = _active_system_config_doc.set(doc)
    try:
        assert await chat_service._build_multi_kb_segment([("kb-a", "A")], "q", GPT) == (None, [])
        assert _active_system_config_doc.get() is doc
    finally:
        _active_system_config_doc.reset(token)
    assert seen == [(KIMI, GPT if on else None), ("task", GPT if on else None)]
    assert H._TURN.get() is None


async def test_without_the_helper_the_fallback_is_never_set(monkeypatch):
    seen = []

    async def search(kbs, message, model_name, **kwargs):
        seen.append((model_name, H._TURN.get()))
        return None, []

    monkeypatch.setattr(chat_service, "_search_kbs", search)
    monkeypatch.setattr("app.services.kb_validation_service._ensure_system_config_loaded", AsyncMock())
    token = _active_system_config_doc.set({"chat_config": {"kb_retrieval_helper_fallback_enabled": True}})
    try:
        await chat_service._build_multi_kb_segment([("kb-a", "A")], "q", GPT)
    finally:
        _active_system_config_doc.reset(token)
    assert seen == [(GPT, None)]
