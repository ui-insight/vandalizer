"""Tests for app.services.kb_validation_service.

Focuses on the retrieval-precision tuple-unpack bug regression: query_kb returns
list[dict] with shape {"content", "metadata"}, but the prior implementation
unpacked each result as a 2-tuple, which silently iterated the dict's keys and
produced empty source names.

Also covers the KBTestQuery field additions for the LLM-as-judge feature.
"""

import datetime
from unittest.mock import AsyncMock, MagicMock, patch

from types import SimpleNamespace

import pytest

from app.models.kb_test_query import KBTestQuery
from app.services import kb_validation_service


def _make_test_query(
    query="What is the grant deadline?",
    expected_source_labels=None,
    expected_answer_contains=None,
):
    tq = MagicMock()
    tq.uuid = "tq-1"
    tq.query = query
    tq.expected_source_labels = expected_source_labels or []
    tq.expected_answer_contains = expected_answer_contains
    return tq


@pytest.mark.asyncio
async def test_check_retrieval_precision_extracts_source_names_from_dict_results():
    """Regression: query_kb returns list[dict], not list[tuple]. We must read
    metadata.source_name via dict access, not via tuple unpacking."""

    fake_kb_uuid = "kb-1"
    fake_results = [
        {"content": "Grant deadlines are quarterly.", "metadata": {"source_name": "Grant Handbook 2025"}},
        {"content": "Q1 deadline is March 15.", "metadata": {"source_name": "Q1 Schedule"}},
    ]

    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=fake_results)

    tq = _make_test_query(
        query="When is Q1 due?",
        expected_source_labels=["Grant Handbook"],
    )

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm):
        result = await kb_validation_service.check_retrieval_precision(fake_kb_uuid, [tq])

    assert result["total_queries"] == 1
    detail = result["details"][0]
    assert detail["retrieved_sources"] == ["Grant Handbook 2025", "Q1 Schedule"]
    assert detail["precision"] == 1.0
    assert result["avg_precision"] == 1.0


@pytest.mark.asyncio
async def test_check_retrieval_precision_no_match_yields_zero():
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(
        return_value=[
            {"content": "Unrelated text.", "metadata": {"source_name": "Other Doc"}},
        ]
    )
    tq = _make_test_query(expected_source_labels=["Grant Handbook"])

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm):
        result = await kb_validation_service.check_retrieval_precision("kb-1", [tq])

    assert result["details"][0]["precision"] == 0.0
    assert result["details"][0]["retrieved_sources"] == ["Other Doc"]


@pytest.mark.asyncio
async def test_check_retrieval_precision_answer_contains_uses_content_field():
    """expected_answer_contains must search across the content of each result dict
    (formerly was unpacking a tuple, which would fail or be empty)."""
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(
        return_value=[
            {"content": "The annual budget is $1.2M.", "metadata": {"source_name": "Budget Doc"}},
            {"content": "Last fiscal year saw a 5% increase.", "metadata": {"source_name": "FY Report"}},
        ]
    )
    tq = _make_test_query(
        query="What is the budget?",
        expected_source_labels=[],
        expected_answer_contains="$1.2M",
    )

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm):
        result = await kb_validation_service.check_retrieval_precision("kb-1", [tq])

    detail = result["details"][0]
    assert detail["answer_match"] is True
    assert detail["precision"] == 1.0


@pytest.mark.asyncio
async def test_check_retrieval_precision_answer_contains_missing_penalises():
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(
        return_value=[
            {"content": "Some other content.", "metadata": {"source_name": "Doc A"}},
        ]
    )
    tq = _make_test_query(
        expected_source_labels=["Doc A"],
        expected_answer_contains="quarterly meetings",
    )

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm):
        result = await kb_validation_service.check_retrieval_precision("kb-1", [tq])

    detail = result["details"][0]
    assert detail["answer_match"] is False
    # source label matched (precision 1.0) but answer missing → 0.5x penalty
    assert detail["precision"] == 0.5


@pytest.mark.asyncio
async def test_check_retrieval_precision_handles_empty_results():
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[])
    tq = _make_test_query(expected_source_labels=["Doc A"])

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm):
        result = await kb_validation_service.check_retrieval_precision("kb-1", [tq])

    detail = result["details"][0]
    assert detail["precision"] == 0.0
    assert detail["retrieved_sources"] == []


@pytest.mark.asyncio
async def test_check_retrieval_precision_no_test_queries_returns_zeroed_summary():
    result = await kb_validation_service.check_retrieval_precision("kb-1", [])
    assert result == {"total_queries": 0, "avg_precision": 0.0, "details": []}


# ---------------------------------------------------------------------------
# KBTestQuery schema additions (LLM-as-judge support)
# ---------------------------------------------------------------------------


def test_kb_test_query_supports_judge_fields():
    """The new fields for LLM-as-judge + auto-generation must round-trip."""
    now = datetime.datetime.now(tz=datetime.timezone.utc)
    tq = KBTestQuery.model_construct(
        uuid="tq-1",
        knowledge_base_uuid="kb-1",
        query="What is X?",
        expected_source_labels=["Doc A"],
        expected_answer_contains="42",
        expected_answer="The answer is 42.",
        auto_generated=True,
        category="factual",
        source_chunk_ids=["src-1_chunk_0"],
        last_judged_score=0.85,
        last_judged_at=now,
        user_id="u1",
        created_at=now,
    )
    d = tq.model_dump()
    assert d["expected_answer"] == "The answer is 42."
    assert d["auto_generated"] is True
    assert d["category"] == "factual"
    assert d["source_chunk_ids"] == ["src-1_chunk_0"]
    assert d["last_judged_score"] == 0.85
    assert d["last_judged_at"] == now


def test_kb_test_query_backward_compatible_defaults():
    """Existing rows without the new fields should still load with sane defaults."""
    tq = KBTestQuery.model_construct(
        uuid="tq-2",
        knowledge_base_uuid="kb-1",
        query="Q",
        user_id="u1",
    )
    d = tq.model_dump()
    assert d["expected_answer"] is None
    assert d["auto_generated"] is False
    assert d["category"] is None
    assert d["source_chunk_ids"] == []
    assert d["last_judged_score"] is None
    assert d["last_judged_at"] is None


# ---------------------------------------------------------------------------
# Answer-generation helpers (headless RAG + baseline)
# ---------------------------------------------------------------------------


def _make_mock_run(output: str, tokens: int = 0):
    """A pydantic-ai-like AgentRunResult with .output and a .usage() method."""
    run_result = MagicMock()
    run_result.output = output
    usage = MagicMock()
    usage.input_tokens = tokens // 2
    usage.output_tokens = tokens - tokens // 2
    usage.cache_read_tokens = 0
    usage.cache_write_tokens = 0
    run_result.usage = MagicMock(return_value=usage)
    return run_result


def _make_mock_agent(output: str, tokens: int = 0):
    agent = MagicMock()
    agent.run = AsyncMock(return_value=_make_mock_run(output, tokens))
    return agent


@pytest.fixture(autouse=True)
def _clear_agent_cache():
    kb_validation_service._agent_cache.clear()
    yield
    kb_validation_service._agent_cache.clear()


def test_format_retrieved_context_renders_source_blocks():
    chunks = [
        {"content": "Quarterly deadlines apply.", "metadata": {"source_name": "Handbook"}},
        {"content": "Q1 due March 15.", "metadata": {"source_name": "Schedule"}},
        {"content": "", "metadata": {"source_name": "Empty"}},  # skipped
    ]
    formatted = kb_validation_service._format_retrieved_context(chunks)
    assert "## Source: Handbook" in formatted
    assert "Quarterly deadlines apply." in formatted
    assert "## Source: Schedule" in formatted
    assert "## Source: Empty" not in formatted


def test_get_or_build_agent_reuses_within_same_loop():
    """Same running loop + same (purpose, model) -> one agent, built once."""
    import asyncio

    sentinel_agent = object()
    with patch.object(kb_validation_service, "get_agent_model", return_value=MagicMock()), \
         patch.object(kb_validation_service, "Agent", return_value=sentinel_agent) as agent_ctor:
        async def _twice():
            a = kb_validation_service._get_or_build_agent("kb_judge:factoid", "m", "prompt")
            b = kb_validation_service._get_or_build_agent("kb_judge:factoid", "m", "prompt")
            return a, b

        a, b = asyncio.run(_twice())
    assert a is b is sentinel_agent
    assert agent_ctor.call_count == 1


def test_get_or_build_agent_rebuilds_across_loops():
    """A cached agent from a prior, now-closed loop is NOT reused on a new loop.

    Regression for "Judge error: Connection error" after KB tuning: the agent's
    httpx pool is bound to the loop that built it, so reusing it on a later
    Celery task's loop raised a zero-token connection error on every query.
    """
    import asyncio

    with patch.object(kb_validation_service, "get_agent_model", return_value=MagicMock()), \
         patch.object(kb_validation_service, "Agent", side_effect=lambda *a, **k: object()) as agent_ctor:
        async def _build():
            return kb_validation_service._get_or_build_agent("kb_judge:factoid", "m", "prompt")

        first = asyncio.run(_build())   # loop A (closed on return)
        second = asyncio.run(_build())  # loop B — must rebuild, not reuse loop A's agent
    assert first is not second
    assert agent_ctor.call_count == 2


def _doc(endpoint: str, key: str, llm_endpoint: str = "https://global.example/v1") -> dict:
    return {
        "llm_endpoint": llm_endpoint,
        "available_models": [{"name": "m", "endpoint": endpoint, "api_key": key, "api_protocol": "openai"}],
    }


def test_get_or_build_agent_rebuilds_after_a_key_or_endpoint_change():
    """Regression for C3 (11-23 review): a helper agent kept the key and
    endpoint it was built with for the life of the process. On one loop, a
    changed System Config entry must build a new agent with the new config;
    an unchanged one reuses the cached agent."""
    import asyncio

    seen_docs = []

    def fake_get_agent_model(model_name, system_config_doc=None, **_):
        seen_docs.append(system_config_doc)
        return MagicMock()

    with patch.object(kb_validation_service, "get_agent_model", side_effect=fake_get_agent_model), \
         patch.object(kb_validation_service, "Agent", side_effect=lambda *a, **k: object()) as agent_ctor:
        async def _build(doc):
            token = kb_validation_service._active_system_config_doc.set(doc)
            try:
                return kb_validation_service._get_or_build_agent("kb_paraphraser", "m", "prompt")
            finally:
                kb_validation_service._active_system_config_doc.reset(token)

        async def _run():
            old = _doc("https://old.example/v1", "enc-key-1")
            a = await _build(old)
            b = await _build(dict(old))                                       # same config: reused
            c = await _build(_doc("https://old.example/v1", "enc-key-2"))     # key rotated
            d = await _build(_doc("https://new.example/v1", "enc-key-2"))     # endpoint moved
            e = await _build(_doc("", "enc-key-2", "https://global2.example"))  # global endpoint used
            return a, b, c, d, e

        a, b, c, d, e = asyncio.run(_run())
    assert a is b
    assert len({id(a), id(c), id(d), id(e)}) == 4
    assert agent_ctor.call_count == 4
    assert [d_["available_models"][0]["api_key"] for d_ in seen_docs] == ["enc-key-1", "enc-key-2", "enc-key-2", "enc-key-2"]


def test_a_helper_borrowing_two_answering_endpoints_gets_one_agent_each():
    """A retrieval helper missing from System Config is built on the
    answering model's endpoint (kb_retrieval_helper.with_helper); two
    answering models must not share one cached helper agent."""
    import asyncio

    from app.services.kb_retrieval_helper import with_helper

    base = {"available_models": [
        {"name": "gpt", "endpoint": "https://a.example/v1", "api_key": "enc-a"},
        {"name": "qwen", "endpoint": "https://b.example/v1", "api_key": "enc-b"},
    ]}
    with patch.object(kb_validation_service, "get_agent_model", return_value=MagicMock()), \
         patch.object(kb_validation_service, "Agent", side_effect=lambda *a, **k: object()):
        async def _build(doc):
            token = kb_validation_service._active_system_config_doc.set(doc)
            try:
                return kb_validation_service._get_or_build_agent("kb_paraphraser", "kimi", "prompt")
            finally:
                kb_validation_service._active_system_config_doc.reset(token)

        async def _run():
            return (await _build(with_helper(base, "kimi", "gpt")),
                    await _build(with_helper(base, "kimi", "qwen")),
                    await _build(with_helper(base, "kimi", "gpt")))

        on_a, on_b, on_a_again = asyncio.run(_run())
    assert on_a is not on_b
    assert on_a is on_a_again


def test_the_agent_cache_key_never_holds_the_key_in_clear():
    import asyncio

    secret = "sk-test-not-a-real-key-0123456789"
    with patch.object(kb_validation_service, "get_agent_model", return_value=MagicMock()), \
         patch.object(kb_validation_service, "Agent", side_effect=lambda *a, **k: object()):
        async def _build():
            token = kb_validation_service._active_system_config_doc.set(_doc("https://x.example/v1", secret))
            try:
                kb_validation_service._get_or_build_agent("kb_paraphraser", "m", "prompt")
            finally:
                kb_validation_service._active_system_config_doc.reset(token)

        asyncio.run(_build())
    assert kb_validation_service._agent_cache
    assert all(secret not in repr(key) for key in kb_validation_service._agent_cache)


def test_the_agent_cache_is_bounded(monkeypatch):
    import asyncio

    monkeypatch.setattr(kb_validation_service, "_AGENT_CACHE_SIZE", 3)
    with patch.object(kb_validation_service, "get_agent_model", return_value=MagicMock()), \
         patch.object(kb_validation_service, "Agent", side_effect=lambda *a, **k: object()):
        async def _run():
            for i in range(5):
                kb_validation_service._get_or_build_agent(f"purpose_{i}", "m", "prompt")

        asyncio.run(_run())
    assert [k[0] for k in kb_validation_service._agent_cache] == ["purpose_2", "purpose_3", "purpose_4"]


@pytest.mark.asyncio
async def test_generate_kb_answer_uses_retrieved_context():
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[
        {"content": "The Q1 deadline is March 15.", "metadata": {"source_name": "Schedule"}},
    ])
    captured_prompt = {}

    async def fake_run(prompt):
        captured_prompt["value"] = prompt
        return _make_mock_run("The Q1 deadline is March 15.", tokens=1234)

    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(side_effect=fake_run)

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm), \
         patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent):
        answer, retrieved, tokens = await kb_validation_service._generate_kb_answer(
            "kb-1", "When is Q1 due?", "test-model"
        )

    assert "March 15" in answer
    assert len(retrieved) == 1
    assert "## Source: Schedule" in captured_prompt["value"]
    assert "When is Q1 due?" in captured_prompt["value"]
    # Token usage flowed through from the mocked usage() call.
    assert tokens == 1234


@pytest.mark.asyncio
async def test_generate_kb_answer_handles_empty_retrieval():
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[])

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm):
        answer, retrieved, tokens = await kb_validation_service._generate_kb_answer(
            "kb-1", "Q?", "test-model"
        )

    assert "could not find" in answer.lower()
    assert retrieved == []
    # No agent call when retrieval is empty.
    assert tokens == 0


@pytest.mark.asyncio
async def test_generate_baseline_answer_uses_baseline_prompt_no_kb():
    captured_prompt = {}

    async def fake_run(prompt):
        captured_prompt["value"] = prompt
        return _make_mock_run("I do not know.", tokens=500)

    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(side_effect=fake_run)

    with patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent) as get_agent:
        answer, tokens = await kb_validation_service._generate_baseline_answer("Q?", "test-model")

    assert answer == "I do not know."
    assert tokens == 500
    # Baseline never has a "Source:" block — verify by absence of that fingerprint.
    assert "## Source:" not in captured_prompt["value"]
    # Verify the agent was constructed with the baseline purpose.
    get_agent.assert_called_once()
    purpose, model_name, system_prompt = get_agent.call_args.args[:3]
    assert purpose == "kb_baseline"
    assert model_name == "test-model"
    assert system_prompt is kb_validation_service.BASELINE_SYSTEM_PROMPT


@pytest.mark.asyncio
async def test_generate_kb_answer_propagates_agent_errors():
    """A failed generation must not become an empty answer. The judge graded
    "" as a FAIL on every query of a KB whose answer model was gone, and the
    export showed blank answers with no error. The per-query handler in
    judge_test_queries turns the raised error into a SKIPPED row instead."""
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[
        {"content": "ctx", "metadata": {"source_name": "S"}},
    ])
    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(side_effect=RuntimeError("LLM down"))

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm), \
         patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent), \
         pytest.raises(RuntimeError, match="LLM down"):
        await kb_validation_service._generate_kb_answer("kb-1", "Q?", "test-model")


@pytest.mark.asyncio
async def test_generate_kb_answer_forwards_min_similarity_floor():
    """The configured relevance floor must reach query_kb so gating happens at
    retrieval — not be silently dropped on the way down."""
    from app.services.kb_validation_service import RAGConfig

    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[
        {"content": "ctx", "metadata": {"source_name": "S"}},
    ])
    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(return_value=_make_mock_run("answer", tokens=10))

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm), \
         patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent):
        await kb_validation_service._generate_kb_answer(
            "kb-1", "Q?", "test-model", config=RAGConfig(min_similarity=0.3),
        )

    # query_kb(kb_uuid, query, retrieve_k, min_similarity) — floor is 4th arg.
    assert fake_dm.query_kb.call_args.args == ("kb-1", "Q?", 8, 0.3)


@pytest.mark.asyncio
async def test_generate_kb_answer_gated_empty_abstains():
    """When the floor filters every chunk, query_kb returns [] and the answer is
    the clean abstention — no generation from junk."""
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[])  # everything fell below the floor
    from app.services.kb_validation_service import RAGConfig

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm):
        answer, retrieved, tokens = await kb_validation_service._generate_kb_answer(
            "kb-1", "out of scope?", "test-model", config=RAGConfig(min_similarity=0.9),
        )

    assert "could not find" in answer.lower()
    assert retrieved == []
    assert tokens == 0


@pytest.mark.asyncio
async def test_resolve_kb_min_similarity_reads_resolved_config():
    """The live chat path surfaces the floor from the resolved per-KB config —
    the same RAGConfig the validation/optimizer path uses."""
    from app.services.kb_validation_service import RAGConfig

    with patch.object(
        kb_validation_service, "_resolve_rag_config",
        AsyncMock(return_value=RAGConfig(min_similarity=0.42)),
    ):
        floor = await kb_validation_service.resolve_kb_min_similarity("kb-1")

    assert floor == 0.42


@pytest.mark.asyncio
async def test_resolve_kb_min_similarity_defaults_zero_on_error():
    """A config-resolution failure must degrade to 0.0 (gating off) rather than
    propagate — retrieval should never break or spuriously over-filter."""
    with patch.object(
        kb_validation_service, "_resolve_rag_config",
        AsyncMock(side_effect=RuntimeError("db down")),
    ):
        floor = await kb_validation_service.resolve_kb_min_similarity("kb-x")

    assert floor == 0.0


# ---------------------------------------------------------------------------
# LLM judge: parsing, scoring, lift, discrimination
# ---------------------------------------------------------------------------


def test_parse_kb_verdict_handles_well_formed_response():
    raw = {
        "score": 0.85,
        "verdict": "PASS",
        "confidence": 0.9,
        "reasoning": "Covers all expected facts.",
        "evidence": "$1.2M is mentioned.",
        "missing_facts": [],
        "hallucinated_facts": [],
    }
    v = kb_validation_service._parse_kb_verdict(raw)
    assert v["score"] == 0.85
    assert v["verdict"] == "PASS"
    assert v["missing_facts"] == []


def test_parse_kb_verdict_derives_verdict_from_score_when_missing():
    v = kb_validation_service._parse_kb_verdict({"score": 0.3})
    assert v["verdict"] == "FAIL"
    v = kb_validation_service._parse_kb_verdict({"score": 0.5})
    assert v["verdict"] == "WARN"
    v = kb_validation_service._parse_kb_verdict({"score": 0.95})
    assert v["verdict"] == "PASS"


def test_parse_kb_verdict_clamps_invalid_inputs():
    v = kb_validation_service._parse_kb_verdict({"score": 5.0, "confidence": "bogus"})
    assert v["score"] == 1.0
    assert v["confidence"] == 0.5
    v = kb_validation_service._parse_kb_verdict({"score": -1.0})
    assert v["score"] == 0.0


def test_classify_discrimination():
    assert kb_validation_service._classify_discrimination(0.9, 0.4) == "useful"
    assert kb_validation_service._classify_discrimination(0.85, 0.8) == "redundant"
    assert kb_validation_service._classify_discrimination(0.2, 0.2) == "failing"
    assert kb_validation_service._classify_discrimination(0.6, 0.5) == "other"
    # No baseline → "other" (judge-only mode)
    assert kb_validation_service._classify_discrimination(0.9, None) == "other"
    assert kb_validation_service._classify_discrimination(None, 0.9) == "other"
    assert kb_validation_service._classify_discrimination(None, None) == "other"


@pytest.mark.asyncio
async def test_judge_test_queries_judge_only_mode():
    """In mode='judge', no baseline is generated. lift and baseline_judge stay None."""

    tq_good = MagicMock()
    tq_good.uuid = "tq-1"
    tq_good.query = "What is the budget?"
    tq_good.expected_answer = "$1.2M"
    tq_good.category = "factual"
    tq_good.last_judged_score = None
    tq_good.last_judged_at = None
    tq_good.save = AsyncMock()

    async def fake_kb_answer(kb_uuid, query, model_name, k=8, config=None):
        return ("The budget is $1.2M.", [{"content": "Budget: $1.2M", "metadata": {"source_name": "Doc"}}])

    async def fake_judge(*, query, expected_answer, actual_answer, model_name, retrieved_context=None, category=None):
        return {
            "score": 0.9,
            "verdict": "PASS",
            "confidence": 0.95,
            "reasoning": "Matches expected.",
            "evidence": "$1.2M present.",
            "missing_facts": [],
            "hallucinated_facts": [],
        }

    with patch.object(kb_validation_service, "_generate_kb_answer", side_effect=fake_kb_answer), \
         patch.object(kb_validation_service, "_judge_answer", side_effect=fake_judge), \
         patch.object(kb_validation_service, "_generate_baseline_answer") as baseline_mock:
        out = await kb_validation_service.judge_test_queries(
            "kb-1", [tq_good], "test-model", mode="judge"
        )

    baseline_mock.assert_not_called()
    assert out["num_queries_judged"] == 1
    assert out["num_queries_baselined"] == 0
    assert out["avg_judge_score"] == 0.9
    assert out["avg_baseline_score"] is None
    assert out["avg_lift"] is None
    detail = out["details"][0]
    assert detail["judge"]["verdict"] == "PASS"
    assert detail["baseline_judge"] is None
    assert detail["lift"] is None
    assert detail["discrimination"] == "other"
    # last_judged_* persisted
    tq_good.save.assert_awaited_once()
    assert tq_good.last_judged_score == 0.9


@pytest.mark.asyncio
async def test_judge_test_queries_judge_plus_baseline_computes_lift_and_discrimination():
    tq = MagicMock()
    tq.uuid = "tq-1"
    tq.query = "What is the internal codename?"
    tq.expected_answer = "Project Gardenia."
    tq.category = "factual"
    tq.last_judged_score = None
    tq.save = AsyncMock()

    async def fake_kb_answer(kb_uuid, query, model_name, k=8, config=None):
        return ("The codename is Project Gardenia.", [
            {"content": "internal codename: Project Gardenia", "metadata": {"source_name": "Memo"}},
        ])

    async def fake_baseline_answer(query, model_name):
        return "I don't know the internal codename of that project."

    judge_calls = []

    async def fake_judge(*, query, expected_answer, actual_answer, model_name, retrieved_context=None, category=None):
        judge_calls.append({"actual": actual_answer, "has_context": retrieved_context is not None})
        if "Project Gardenia" in actual_answer:
            return {"score": 0.95, "verdict": "PASS", "confidence": 0.95,
                    "reasoning": "matches", "evidence": "", "missing_facts": [], "hallucinated_facts": []}
        return {"score": 0.1, "verdict": "FAIL", "confidence": 0.9,
                "reasoning": "doesn't know", "evidence": "", "missing_facts": ["codename"], "hallucinated_facts": []}

    with patch.object(kb_validation_service, "_generate_kb_answer", side_effect=fake_kb_answer), \
         patch.object(kb_validation_service, "_generate_baseline_answer", side_effect=fake_baseline_answer), \
         patch.object(kb_validation_service, "_judge_answer", side_effect=fake_judge):
        out = await kb_validation_service.judge_test_queries(
            "kb-1", [tq], "test-model", mode="judge+baseline"
        )

    assert out["num_queries_judged"] == 1
    assert out["num_queries_baselined"] == 1
    assert out["avg_judge_score"] == 0.95
    assert out["avg_baseline_score"] == 0.1
    assert out["avg_lift"] == 0.85  # 0.95 - 0.1
    assert out["details"][0]["lift"] == 0.85
    assert out["details"][0]["discrimination"] == "useful"
    # KB judge call had retrieved context; baseline judge call did not.
    assert len(judge_calls) == 2
    assert judge_calls[0]["has_context"] is True   # KB judge first
    assert judge_calls[1]["has_context"] is False  # baseline judge second


@pytest.mark.asyncio
async def test_judge_test_queries_skips_queries_without_expected_answer():
    tq_skip = MagicMock()
    tq_skip.uuid = "tq-skip"
    tq_skip.query = "Q?"
    tq_skip.expected_answer = None
    tq_skip.category = None
    tq_skip.save = AsyncMock()

    out = await kb_validation_service.judge_test_queries(
        "kb-1", [tq_skip], "test-model", mode="judge"
    )

    assert out["num_queries_judged"] == 0
    assert out["avg_judge_score"] is None
    assert len(out["details"]) == 1
    assert out["details"][0]["judge"] is None
    tq_skip.save.assert_not_called()


@pytest.mark.asyncio
async def test_judge_test_queries_per_query_failure_does_not_crash():
    tq = MagicMock()
    tq.uuid = "tq-1"
    tq.query = "Q?"
    tq.expected_answer = "A"
    tq.category = None
    tq.save = AsyncMock()

    async def fake_kb_answer(*args, **kwargs):
        raise RuntimeError("retrieval failed")

    with patch.object(kb_validation_service, "_generate_kb_answer", side_effect=fake_kb_answer):
        out = await kb_validation_service.judge_test_queries(
            "kb-1", [tq], "test-model", mode="judge"
        )

    assert len(out["details"]) == 1
    assert out["details"][0]["judge"]["verdict"] == "SKIPPED"
    assert out["details"][0]["judge"]["score"] is None
    assert "retrieval failed" in out["details"][0]["judge"]["reasoning"]
    # The export's ``error`` column reads the row, not the judge dict.
    assert "retrieval failed" in out["details"][0]["error"]
    assert out["details"][0]["actual_answer"] == ""
    # And it must not drag the aggregate the KB is scored on.
    assert out["avg_judge_score"] is None


# ---------------------------------------------------------------------------
# RAGConfig — KB Autovalidate's optimization knobs
# ---------------------------------------------------------------------------


def test_rag_config_defaults_match_legacy_behaviour():
    """The default RAGConfig must reproduce pre-Autovalidate behaviour exactly,
    so unconfigured callers see no change."""
    cfg = kb_validation_service.RAGConfig()
    assert cfg.k == kb_validation_service.DEFAULT_K == 8
    assert cfg.model is None
    assert cfg.prompt_variant == "default"
    assert cfg.query_rewriting is False
    assert cfg.source_label_visibility is True


def test_rag_config_with_overrides_returns_copy():
    cfg = kb_validation_service.RAGConfig()
    cfg2 = cfg.with_overrides(k=12, query_rewriting=True)
    assert cfg.k == 8 and cfg.query_rewriting is False  # original unchanged
    assert cfg2.k == 12 and cfg2.query_rewriting is True


def test_rag_config_rejects_unknown_fields():
    """Forbid-extra protects the optimizer from typos in trial configs."""
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        kb_validation_service.RAGConfig(unknown_knob="oops")


def test_format_context_for_config_omits_source_labels_when_disabled():
    chunks = [
        {"content": "fact A", "metadata": {"source_name": "Doc 1"}},
        {"content": "fact B", "metadata": {"source_name": "Doc 2"}},
    ]
    cfg = kb_validation_service.RAGConfig(source_label_visibility=False)
    out = kb_validation_service._format_context_for_config(chunks, cfg)
    assert "## Source:" not in out
    assert "fact A" in out and "fact B" in out


def test_format_context_for_config_includes_labels_by_default():
    chunks = [
        {"content": "fact A", "metadata": {"source_name": "Doc 1"}},
    ]
    cfg = kb_validation_service.RAGConfig()
    out = kb_validation_service._format_context_for_config(chunks, cfg)
    assert "## Source: Doc 1" in out


@pytest.mark.asyncio
async def test_generate_kb_answer_with_explicit_config_overrides_k():
    """Passing config.k=12 must result in dm.query_kb being called with k=12."""
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[
        {"content": "ctx", "metadata": {"source_name": "S"}},
    ])
    fake_run = MagicMock()
    fake_run.output = "answer"
    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(return_value=fake_run)

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm), \
         patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent):
        cfg = kb_validation_service.RAGConfig(k=12)
        await kb_validation_service._generate_kb_answer(
            "kb-1", "Q?", "test-model", config=cfg
        )

    # 4th arg is the similarity floor (default 0.0 = ungated for this config).
    fake_dm.query_kb.assert_called_once_with("kb-1", "Q?", 12, 0.0)


@pytest.mark.asyncio
async def test_generate_kb_answer_with_query_rewriting_uses_rewritten_query():
    """When query_rewriting=True, the rewritten query is what hits dm.query_kb,
    but the *original* query stays in the user prompt for the LLM."""
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[
        {"content": "ctx", "metadata": {"source_name": "S"}},
    ])
    captured_prompts = []

    async def fake_run(prompt):
        captured_prompts.append(prompt)
        out = MagicMock()
        out.output = "rewritten search prompt" if "Generate a search prompt" in prompt else "final answer"
        return out

    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(side_effect=fake_run)

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm), \
         patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent):
        cfg = kb_validation_service.RAGConfig(query_rewriting=True)
        await kb_validation_service._generate_kb_answer(
            "kb-1", "When is Q1 due?", "test-model", config=cfg
        )

    # Retrieval uses the rewritten query, not the raw user question.
    fake_dm.query_kb.assert_called_once()
    args = fake_dm.query_kb.call_args.args
    assert args[1] == "rewritten search prompt"
    # And the answer prompt still references the original user question.
    answer_prompt = next(p for p in captured_prompts if "Retrieved context" in p)
    assert "When is Q1 due?" in answer_prompt


@pytest.mark.asyncio
async def test_generate_kb_answer_query_rewrite_failure_falls_back_to_raw():
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[
        {"content": "ctx", "metadata": {"source_name": "S"}},
    ])

    async def fake_run(prompt):
        if "Generate a search prompt" in prompt:
            raise RuntimeError("rewriter died")
        out = MagicMock()
        out.output = "answer"
        return out

    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(side_effect=fake_run)

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm), \
         patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent):
        cfg = kb_validation_service.RAGConfig(query_rewriting=True)
        await kb_validation_service._generate_kb_answer(
            "kb-1", "raw question", "test-model", config=cfg
        )

    args = fake_dm.query_kb.call_args.args
    assert args[1] == "raw question"  # fell back


@pytest.mark.asyncio
async def test_generate_kb_answer_strict_prompt_variant_uses_strict_instructions():
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[
        {"content": "ctx", "metadata": {"source_name": "S"}},
    ])
    captured_prompts = []

    async def fake_run(prompt):
        captured_prompts.append(prompt)
        out = MagicMock()
        out.output = "answer"
        return out

    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(side_effect=fake_run)

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm), \
         patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent):
        cfg = kb_validation_service.RAGConfig(prompt_variant="strict")
        await kb_validation_service._generate_kb_answer(
            "kb-1", "Q?", "test-model", config=cfg
        )

    answer_prompt = captured_prompts[0]
    assert "verbatim or in close paraphrase" in answer_prompt


@pytest.mark.asyncio
async def test_generate_kb_answer_unknown_prompt_variant_falls_back_to_default():
    """Optimizer should never hand us an unknown variant, but if it does we
    don't crash — we use the default instruction."""
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[
        {"content": "ctx", "metadata": {"source_name": "S"}},
    ])
    captured_prompts = []

    async def fake_run(prompt):
        captured_prompts.append(prompt)
        out = MagicMock()
        out.output = "answer"
        return out

    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(side_effect=fake_run)

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm), \
         patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent):
        cfg = kb_validation_service.RAGConfig(prompt_variant="bogus_variant")
        await kb_validation_service._generate_kb_answer(
            "kb-1", "Q?", "test-model", config=cfg
        )

    default_instr = kb_validation_service.RAG_PROMPT_VARIANTS["default"]
    assert default_instr in captured_prompts[0]


@pytest.mark.asyncio
async def test_generate_kb_answer_config_model_overrides_caller_model():
    fake_dm = MagicMock()
    fake_dm.query_kb = MagicMock(return_value=[
        {"content": "ctx", "metadata": {"source_name": "S"}},
    ])
    fake_run = MagicMock()
    fake_run.output = "answer"
    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(return_value=fake_run)

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm), \
         patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent) as get_agent:
        cfg = kb_validation_service.RAGConfig(model="override-model")
        await kb_validation_service._generate_kb_answer(
            "kb-1", "Q?", "caller-model", config=cfg
        )

    # _get_or_build_agent receives the override, not the caller's model
    purpose, model_name, _system_prompt = get_agent.call_args.args[:3]
    assert model_name == "override-model"
    assert purpose.startswith("kb_rag::")


# ---------------------------------------------------------------------------
# rag_config_override on KnowledgeBase — Autovalidate apply path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_rag_config_uses_kb_override_when_no_explicit_config():
    """When no explicit config is passed, the KB's saved override is used."""
    fake_kb = MagicMock()
    fake_kb.rag_config_override = {"k": 14, "prompt_variant": "concise"}

    with patch.object(kb_validation_service, "KnowledgeBase") as KB:
        KB.find_one = AsyncMock(return_value=fake_kb)
        # Trigger resolution by calling the public path
        cfg = await kb_validation_service._resolve_rag_config("kb-1", None, k=8)

    assert cfg.k == 14
    assert cfg.prompt_variant == "concise"


@pytest.mark.asyncio
async def test_resolve_rag_config_explicit_wins_over_kb_override():
    """An explicit config (e.g. from an optimizer trial) wins outright."""
    fake_kb = MagicMock()
    fake_kb.rag_config_override = {"k": 14}
    explicit = kb_validation_service.RAGConfig(k=4)

    with patch.object(kb_validation_service, "KnowledgeBase") as KB:
        KB.find_one = AsyncMock(return_value=fake_kb)
        cfg = await kb_validation_service._resolve_rag_config("kb-1", explicit, k=8)

    assert cfg.k == 4  # explicit, not the override


@pytest.mark.asyncio
async def test_resolve_rag_config_invalid_override_falls_back_to_default():
    """Garbage in the override dict must not crash queries — it falls back."""
    fake_kb = MagicMock()
    fake_kb.rag_config_override = {"unknown_knob": "garbage", "k": 12}

    with patch.object(kb_validation_service, "KnowledgeBase") as KB:
        KB.find_one = AsyncMock(return_value=fake_kb)
        cfg = await kb_validation_service._resolve_rag_config("kb-1", None, k=8)

    # forbid-extra rejected the dict; we got the legacy default.
    assert cfg.k == 8
    assert cfg.prompt_variant == "default"


@pytest.mark.asyncio
async def test_resolve_rag_config_no_kb_or_no_override_uses_legacy_default():
    """KB missing or override absent → legacy behaviour."""
    with patch.object(kb_validation_service, "KnowledgeBase") as KB:
        KB.find_one = AsyncMock(return_value=None)
        cfg = await kb_validation_service._resolve_rag_config("kb-1", None, k=8)
    assert cfg.k == 8

    fake_kb = MagicMock()
    fake_kb.rag_config_override = None
    with patch.object(kb_validation_service, "KnowledgeBase") as KB:
        KB.find_one = AsyncMock(return_value=fake_kb)
        cfg = await kb_validation_service._resolve_rag_config("kb-1", None, k=10)
    assert cfg.k == 10


# ---------------------------------------------------------------------------
# Token accounting (real pydantic-ai usage flowing through helpers + judge)
# ---------------------------------------------------------------------------


def test_usage_tokens_sums_input_output_and_cache():
    """_usage_tokens() must include input + output + cache reads + cache writes."""
    run = MagicMock()
    usage = MagicMock()
    usage.input_tokens = 100
    usage.output_tokens = 50
    usage.cache_read_tokens = 30
    usage.cache_write_tokens = 20
    run.usage = MagicMock(return_value=usage)
    assert kb_validation_service._usage_tokens(run) == 200


def test_usage_tokens_returns_zero_when_usage_unavailable():
    """Any failure in run.usage() (e.g. mock default) should be safe."""
    run = MagicMock()
    run.usage = MagicMock(side_effect=Exception("no usage"))
    assert kb_validation_service._usage_tokens(run) == 0

    # None usage is also tolerated
    run2 = MagicMock()
    run2.usage = MagicMock(return_value=None)
    assert kb_validation_service._usage_tokens(run2) == 0


def test_resolve_rubric_key_maps_generator_categories():
    """KBQuestionGenerator's category vocabulary must land on the matching
    judge rubric — 'boundary' (negative/absence questions) especially, which
    previously fell through to the factoid rubric."""
    assert kb_validation_service._resolve_rubric_key("boundary") == "absence"
    assert kb_validation_service._resolve_rubric_key("factual") == "factoid"
    assert kb_validation_service._resolve_rubric_key("summary") == "summarization"
    assert kb_validation_service._resolve_rubric_key("enumeration") == "partial_coverage"
    # Native rubric keys and unknowns keep the old behaviour.
    assert kb_validation_service._resolve_rubric_key("absence") == "absence"
    assert kb_validation_service._resolve_rubric_key(None) == "factoid"
    assert kb_validation_service._resolve_rubric_key("other") == "factoid"


def test_judge_prompt_includes_expected_answer_conflict_rule():
    """A context-grounded claim that contradicts the expected answer is flagged
    as an expected-answer conflict, not a hallucination. It earns no credit:
    see test_kb_judge_expected_conflict.py."""
    prompt = kb_validation_service.KB_JUDGE_SYSTEM_PROMPT
    assert "Expected-answer conflict" in prompt
    assert "never merely 'disagrees with the expected answer'" in prompt


@pytest.mark.asyncio
async def test_judge_answer_rubric_reflects_aliased_category():
    fake_run = _make_mock_run('{"score": 1.0, "verdict": "PASS"}')
    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(return_value=fake_run)
    with patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent) as gob:
        verdict = await kb_validation_service._judge_answer(
            query="Is X mentioned?", expected_answer="Not specified.",
            actual_answer="Not specified.", model_name="test-model",
            category="boundary",
        )
    assert verdict["rubric"] == "absence"
    assert gob.call_args[0][0] == "kb_judge:absence"


@pytest.mark.asyncio
async def test_judge_answer_records_token_usage():
    """_judge_answer must include tokens_used in its return dict."""
    fake_run = _make_mock_run('{"score": 0.8, "verdict": "PASS"}', tokens=850)
    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(return_value=fake_run)

    with patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent):
        verdict = await kb_validation_service._judge_answer(
            query="Q?", expected_answer="A.", actual_answer="A.",
            model_name="test-model",
        )
    assert verdict["tokens_used"] == 850
    assert verdict["score"] == 0.8
    assert verdict["verdict"] == "PASS"


@pytest.mark.asyncio
async def test_judge_answer_returns_zero_tokens_on_error():
    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(side_effect=RuntimeError("model died"))
    with patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent):
        verdict = await kb_validation_service._judge_answer(
            query="Q?", expected_answer="A.", actual_answer="A.",
            model_name="test-model",
        )
    assert verdict["tokens_used"] == 0
    # An outage is not a measurement of zero: scored 0.0 it averaged into the
    # knowledge base's quality score, so one provider blip read as "every
    # answer is wrong".
    assert verdict["verdict"] == kb_validation_service.JUDGE_UNAVAILABLE
    assert verdict["score"] is None


@pytest.mark.asyncio
async def test_judge_test_queries_aggregates_real_tokens():
    """In judge+baseline mode, tokens_used = sum(rag, baseline, with_judge, baseline_judge)."""
    tq = MagicMock()
    tq.uuid = "tq-1"
    tq.query = "Q?"
    tq.expected_answer = "A."
    tq.category = None
    tq.save = AsyncMock()

    async def fake_kb_answer(*a, **kw):
        return ("rag answer", [{"content": "ctx", "metadata": {"source_name": "S"}}], 1000)

    async def fake_baseline_answer(*a, **kw):
        return ("baseline answer", 500)

    async def fake_judge(*, query, expected_answer, actual_answer, model_name, retrieved_context=None, category=None):
        return {
            "score": 0.5, "verdict": "WARN", "confidence": 0.8,
            "reasoning": "...", "evidence": "", "missing_facts": [], "hallucinated_facts": [],
            "tokens_used": 200 if retrieved_context else 150,
        }

    with patch.object(kb_validation_service, "_generate_kb_answer", side_effect=fake_kb_answer), \
         patch.object(kb_validation_service, "_generate_baseline_answer", side_effect=fake_baseline_answer), \
         patch.object(kb_validation_service, "_judge_answer", side_effect=fake_judge):
        out = await kb_validation_service.judge_test_queries(
            "kb-1", [tq], "test-model", mode="judge+baseline",
        )

    # 1000 (rag) + 500 (baseline) + 200 (with-KB judge incl. context) + 150 (baseline judge)
    assert out["tokens_used"] == 1850
    assert out["details"][0]["tokens_used"] == 1850


@pytest.mark.asyncio
async def test_judge_test_queries_judge_only_mode_excludes_baseline_tokens():
    tq = MagicMock()
    tq.uuid = "tq-1"
    tq.query = "Q?"
    tq.expected_answer = "A."
    tq.category = None
    tq.save = AsyncMock()

    async def fake_kb_answer(*a, **kw):
        return ("rag answer", [{"content": "ctx", "metadata": {"source_name": "S"}}], 1000)

    async def fake_judge(**kw):
        return {
            "score": 0.7, "verdict": "PASS", "confidence": 0.9,
            "reasoning": "...", "evidence": "", "missing_facts": [], "hallucinated_facts": [],
            "tokens_used": 300,
        }

    with patch.object(kb_validation_service, "_generate_kb_answer", side_effect=fake_kb_answer), \
         patch.object(kb_validation_service, "_generate_baseline_answer") as bl, \
         patch.object(kb_validation_service, "_judge_answer", side_effect=fake_judge):
        out = await kb_validation_service.judge_test_queries(
            "kb-1", [tq], "test-model", mode="judge",
        )

    bl.assert_not_called()
    assert out["tokens_used"] == 1300  # 1000 (rag) + 300 (judge)


def test_knowledge_base_supports_rag_config_override_field():
    """KnowledgeBase model has the new override fields."""
    import datetime as dt
    from app.models.knowledge import KnowledgeBase
    kb = KnowledgeBase.model_construct(
        uuid="kb-1",
        title="t",
        user_id="u1",
        rag_config_override={"k": 12, "model": "claude-haiku-4-5"},
        rag_config_override_set_at=dt.datetime.now(tz=dt.timezone.utc),
        rag_config_override_run_uuid="opt-42",
    )
    d = kb.model_dump()
    assert d["rag_config_override"]["k"] == 12
    assert d["rag_config_override_run_uuid"] == "opt-42"

    # Backward compat: existing rows without overrides should still load.
    kb2 = KnowledgeBase.model_construct(uuid="kb-2", title="t", user_id="u1")
    d2 = kb2.model_dump()
    assert d2["rag_config_override"] is None
    assert d2["rag_config_override_set_at"] is None
    assert d2["rag_config_override_run_uuid"] is None


@pytest.mark.asyncio
async def test_every_detail_row_records_what_it_scored_against():
    """A run's rows must be readable after the live test set changes.

    The export re-joins the current test queries to recover each question's
    expected answer and external id, so pruning the set blanked those columns
    on runs that had already scored them — the score survived, the thing it was
    measured against did not. Recording them on the row makes an export
    reproducible from the run alone.

    Every branch matters, not just the happy one: a query that errored or
    returned nothing is still a row in the export.
    """
    fake_dm = MagicMock()

    def _make(uuid, answer, ext):
        tq = _make_test_query(query=f"q for {uuid}", expected_source_labels=["Handbook"])
        tq.uuid = uuid
        tq.expected_answer = answer
        tq.external_id = ext
        tq.category = "factual"
        return tq

    ok = _make("tq-ok", "Expected A", "EXT-A")
    empty = _make("tq-empty", "Expected B", "EXT-B")
    boom = _make("tq-boom", "Expected C", "EXT-C")

    def query_kb(_kb, query, _k):
        if query.endswith("tq-boom"):
            raise RuntimeError("retrieval blew up")
        if query.endswith("tq-empty"):
            return []
        return [{"content": "text", "metadata": {"source_name": "Handbook 2025"}}]

    fake_dm.query_kb = MagicMock(side_effect=query_kb)

    with patch.object(kb_validation_service, "_get_dm", return_value=fake_dm):
        result = await kb_validation_service.check_retrieval_precision(
            "kb-1", [ok, empty, boom],
        )

    by_uuid = {d["query_uuid"]: d for d in result["details"]}
    assert set(by_uuid) == {"tq-ok", "tq-empty", "tq-boom"}
    for uuid, answer, ext in (
        ("tq-ok", "Expected A", "EXT-A"),
        ("tq-empty", "Expected B", "EXT-B"),
        ("tq-boom", "Expected C", "EXT-C"),
    ):
        assert by_uuid[uuid]["expected_answer"] == answer, f"{uuid} lost its expected answer"
        assert by_uuid[uuid]["external_id"] == ext, f"{uuid} lost its external id"


# ---------------------------------------------------------------------------
# Overall score composition — the reported score is a composite, not the
# judge's answer accuracy, and the breakdown must say so.
# ---------------------------------------------------------------------------


def test_kb_score_components_judged_run_uses_all_four_signals():
    from app.services.kb_validation_service import kb_score_components

    out = kb_score_components(
        avg_judge_score=0.836,
        num_queries_judged=95,
        avg_precision=1.0,
        source_health_ratio=1.0,
        chunk_coverage_ratio=1.0,
        num_test_queries=95,
    )
    # 0.4*83.6 + 0.25*100 + 0.2*100 + 0.15*100 = 93.44 — the ticket's exact
    # shape: an 83.6% judge average reported as a low-90s overall score.
    assert round(out["raw_score"], 1) == 93.4
    assert [c["key"] for c in out["components"]] == [
        "judge", "retrieval_precision", "source_health", "chunk_coverage",
    ]
    assert [c["weight"] for c in out["components"]] == [0.40, 0.25, 0.20, 0.15]
    assert out["components"][0]["value"] == 83.6
    assert out["components"][0]["label"] == "answer accuracy (judge)"
    assert out["formula"] == (
        "overall = 40% × answer accuracy (judge) + 25% × retrieval precision"
        " + 20% × source health + 15% × chunk coverage"
    )


def test_kb_score_components_retrieval_only_when_nothing_was_judged():
    from app.services.kb_validation_service import kb_score_components

    out = kb_score_components(
        avg_judge_score=None,
        num_queries_judged=0,
        avg_precision=0.8,
        source_health_ratio=1.0,
        chunk_coverage_ratio=0.5,
        num_test_queries=4,
    )
    assert round(out["raw_score"], 1) == 80.0  # 0.5*80 + 0.3*100 + 0.2*50
    assert [c["key"] for c in out["components"]] == [
        "retrieval_precision", "source_health", "chunk_coverage",
    ]
    assert "answer accuracy" not in out["formula"]


def test_kb_score_components_no_queries_scores_health_and_coverage():
    from app.services.kb_validation_service import kb_score_components

    out = kb_score_components(
        avg_judge_score=None,
        num_queries_judged=None,
        avg_precision=None,
        source_health_ratio=0.5,
        chunk_coverage_ratio=1.0,
        num_test_queries=0,
    )
    assert round(out["raw_score"], 1) == 70.0  # 0.6*50 + 0.4*100
    assert out["formula"] == "overall = 60% × source health + 40% × chunk coverage"


# ---------------------------------------------------------------------------
# Stored answers and truncation flags (support ticket: exports cut at 2,000 chars)
# ---------------------------------------------------------------------------


def _tq(uuid="tq-1", query="What is the budget?", expected="$1.2M"):
    tq = MagicMock()
    tq.uuid = uuid
    tq.query = query
    tq.expected_answer = expected
    tq.category = "factual"
    tq.last_judged_score = None
    tq.last_judged_at = None
    tq.save = AsyncMock()
    return tq


async def _pass_judge(*, query, expected_answer, actual_answer, model_name, retrieved_context=None, category=None):
    return {
        "score": 1.0, "verdict": "PASS", "confidence": 0.9, "reasoning": "ok",
        "evidence": "", "missing_facts": [], "hallucinated_facts": [],
    }


@pytest.mark.asyncio
async def test_judge_test_queries_stores_the_full_answer_and_judges_it():
    """A 6,000-character answer used to be stored as 2,000 with no flag — the
    export then looked like the judge had scored a fragment. The judge always
    saw the whole answer; now the row holds it too."""
    long_answer = "x" * 6000
    seen = {}

    async def fake_kb_answer(kb_uuid, query, model_name, k=8, config=None):
        return (long_answer, [{"content": "c", "metadata": {"source_name": "Doc"}}], 0)

    async def spy_judge(**kw):
        seen["actual_answer"] = kw["actual_answer"]
        return await _pass_judge(**kw)

    with patch.object(kb_validation_service, "_generate_kb_answer", side_effect=fake_kb_answer), \
         patch.object(kb_validation_service, "_judge_answer", side_effect=spy_judge):
        out = await kb_validation_service.judge_test_queries("kb-1", [_tq()], "test-model", mode="judge")

    detail = out["details"][0]
    assert seen["actual_answer"] == long_answer
    assert detail["actual_answer"] == long_answer
    assert detail["actual_answer_truncated"] is False
    assert detail["generation_truncated"] is False
    assert detail["baseline_answer"] is None
    assert detail["baseline_answer_truncated"] is False
    assert detail["baseline_generation_truncated"] is False


@pytest.mark.asyncio
async def test_judge_test_queries_flags_a_stored_answer_that_hits_the_cap():
    huge = "y" * (kb_validation_service._STORED_ANSWER_MAX_CHARS + 10)

    async def fake_kb_answer(kb_uuid, query, model_name, k=8, config=None):
        return (huge, [], 0)

    with patch.object(kb_validation_service, "_generate_kb_answer", side_effect=fake_kb_answer), \
         patch.object(kb_validation_service, "_judge_answer", side_effect=_pass_judge):
        out = await kb_validation_service.judge_test_queries("kb-1", [_tq()], "test-model", mode="judge")

    detail = out["details"][0]
    assert len(detail["actual_answer"]) == kb_validation_service._STORED_ANSWER_MAX_CHARS
    assert detail["actual_answer_truncated"] is True
    assert detail["generation_truncated"] is False


@pytest.mark.asyncio
async def test_judge_test_queries_records_generation_truncation_per_answer():
    """A model stopping at its output cap is reported through the llm_service
    truncation sink; the row records it separately for the with-KB and the
    baseline answer, since only the one that was cut is suspect."""
    from app.services.llm_service import record_truncation

    async def fake_kb_answer(kb_uuid, query, model_name, k=8, config=None):
        record_truncation("test-model", 1024)
        return ("partial answer that stops mid", [], 0)

    async def fake_baseline(query, model_name):
        return ("complete baseline answer", 0)

    with patch.object(kb_validation_service, "_generate_kb_answer", side_effect=fake_kb_answer), \
         patch.object(kb_validation_service, "_generate_baseline_answer", side_effect=fake_baseline), \
         patch.object(kb_validation_service, "_judge_answer", side_effect=_pass_judge):
        out = await kb_validation_service.judge_test_queries("kb-1", [_tq()], "test-model", mode="analysis")

    detail = out["details"][0]
    assert detail["generation_truncated"] is True
    assert detail["baseline_generation_truncated"] is False
    assert detail["actual_answer_truncated"] is False


@pytest.mark.asyncio
async def test_judge_baselines_only_records_truncation_flags():
    from app.services.llm_service import record_truncation

    async def fake_baseline(query, model_name):
        record_truncation("test-model", 512)
        return ("cut baseline", 0)

    with patch.object(kb_validation_service, "_generate_baseline_answer", side_effect=fake_baseline), \
         patch.object(kb_validation_service, "_judge_answer", side_effect=_pass_judge):
        out = await kb_validation_service.judge_baselines_only([_tq()], "test-model")

    detail = out["details"][0]
    assert detail["baseline_answer"] == "cut baseline"
    assert detail["baseline_answer_truncated"] is False
    assert detail["baseline_generation_truncated"] is True


# ---------------------------------------------------------------------------
# A judge outage is not a knowledge base collapsing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_judge_outage_does_not_score_the_kb_zero():
    """The reason this matters beyond a wrong number: `avg_judge_score` feeds
    `VerifiedItemMetadata.quality_score`, and a large drop there is what marks
    a regression `critical` and emails the item's owner. Averaged as 0.0, one
    provider outage would red-badge and email every knowledge base at once."""
    tq = MagicMock()
    tq.uuid = "tq-1"
    tq.query = "Q?"
    tq.expected_answer = "A."
    tq.category = None
    tq.save = AsyncMock()

    async def fake_kb_answer(*a, **kw):
        return "A.", 0

    fake_agent = MagicMock()
    fake_agent.run = AsyncMock(side_effect=RuntimeError("judge provider down"))

    with (
        patch.object(kb_validation_service, "_generate_kb_answer", side_effect=fake_kb_answer),
        patch.object(kb_validation_service, "_get_or_build_agent", return_value=fake_agent),
    ):
        out = await kb_validation_service.judge_test_queries(
            "kb-1", [tq], "test-model", mode="judge",
        )

    assert out["details"][0]["judge"]["verdict"] == kb_validation_service.JUDGE_UNAVAILABLE
    assert out["details"][0]["judge"]["score"] is None
    # None, not 0.0 — "we could not measure" rather than "it scored nothing".
    assert out["avg_judge_score"] is None


def test_judge_measured_rejects_every_non_measurement():
    measured = kb_validation_service._judge_measured
    assert measured({"score": 0.0}) is True  # a real zero IS a measurement
    assert measured({"score": 0.87}) is True
    assert measured({"score": None}) is False
    assert measured(None) is False
    assert measured({}) is False


# ---------------------------------------------------------------------------
# Stale override model — the 2 CFR 200 "blank actual_answer" ticket
# ---------------------------------------------------------------------------

_MODELS_DOC = {
    "available_models": [
        {"name": "openai/gpt-oss-120b", "tag": "Fast"},
        {"name": "qwen/qwen3.8-27b", "tag": "Strong"},
    ],
}


@pytest.mark.asyncio
async def test_resolve_rag_config_drops_override_model_missing_from_system_config():
    """The override pinned the answer model by name; the admin renamed the
    model. The name must not be honoured — it builds an agent with no key
    and the wrong endpoint, and every answer fails."""
    fake_kb = MagicMock()
    fake_kb.rag_config_override = {"k": 8, "model": "qwen/qwen3.6-27b", "query_rewriting": True}
    token = kb_validation_service._active_system_config_doc.set(_MODELS_DOC)
    try:
        with patch.object(kb_validation_service, "KnowledgeBase") as KB:
            KB.find_one = AsyncMock(return_value=fake_kb)
            cfg = await kb_validation_service._resolve_rag_config("kb-1", None, k=5)
    finally:
        kb_validation_service._active_system_config_doc.reset(token)

    assert cfg.model is None          # caller's model answers
    assert cfg.k == 8                 # the tuned retrieval knobs survive
    assert cfg.query_rewriting is True


@pytest.mark.asyncio
async def test_resolve_rag_config_keeps_override_model_that_exists_and_resolves_a_tag():
    fake_kb = MagicMock()
    token = kb_validation_service._active_system_config_doc.set(_MODELS_DOC)
    try:
        with patch.object(kb_validation_service, "KnowledgeBase") as KB:
            fake_kb.rag_config_override = {"model": "qwen/qwen3.8-27b"}
            KB.find_one = AsyncMock(return_value=fake_kb)
            kept = await kb_validation_service._resolve_rag_config("kb-1", None, k=5)

            fake_kb.rag_config_override = {"model": "Strong"}
            by_tag = await kb_validation_service._resolve_rag_config("kb-1", None, k=5)
    finally:
        kb_validation_service._active_system_config_doc.reset(token)

    assert kept.model == "qwen/qwen3.8-27b"
    assert by_tag.model == "qwen/qwen3.8-27b"


@pytest.mark.asyncio
async def test_resolve_rag_config_keeps_override_model_when_system_config_unavailable():
    """A config outage must not read as "the model is gone"."""
    fake_kb = MagicMock()
    fake_kb.rag_config_override = {"model": "qwen/qwen3.6-27b"}
    token = kb_validation_service._active_system_config_doc.set(None)
    try:
        with patch.object(kb_validation_service, "KnowledgeBase") as KB, \
             patch.object(kb_validation_service, "_ensure_system_config_loaded", AsyncMock()):
            KB.find_one = AsyncMock(return_value=fake_kb)
            cfg = await kb_validation_service._resolve_rag_config("kb-1", None, k=5)
    finally:
        kb_validation_service._active_system_config_doc.reset(token)
    assert cfg.model == "qwen/qwen3.6-27b"


def _run_kb_validation_patches(fake_kb, judge_payload, persisted: dict):
    """Everything run_kb_validation touches, stubbed. Returns a list of
    context managers plus the mocks the test asserts on."""
    # Explicit fields: the run snapshots its questions, and a bare
    # MagicMock's auto-attrs cannot be serialized into that record.
    tq = SimpleNamespace(
        uuid="q1", query="Q?", expected_answer="A", category=None, external_id=None,
        expected_answer_contains=None, expected_source_labels=[], notes=None,
        import_batch_label=None,
    )
    find = MagicMock()
    find.to_list = AsyncMock(return_value=[tq])

    async def fake_persist(**kw):
        persisted.update(kw)
        vr = MagicMock()
        vr.score, vr.score_breakdown = 50.0, {}
        return vr

    KB = patch.object(kb_validation_service, "KnowledgeBase")
    TQ = patch.object(kb_validation_service, "KBTestQuery")
    judge = AsyncMock(return_value=judge_payload)
    return [
        KB, TQ,
        patch.object(kb_validation_service, "check_source_health",
                     AsyncMock(return_value={"ratio": 1.0, "total": 1, "details": []})),
        patch.object(kb_validation_service, "check_chunk_coverage", AsyncMock(return_value={"ratio": 1.0})),
        patch("app.services.kb_source_snapshot.snapshot_kb_sources",
              AsyncMock(return_value={"recorded": True, "sources": []})),
        patch.object(kb_validation_service, "check_retrieval_precision",
                     AsyncMock(return_value={"total_queries": 1, "avg_precision": 1.0, "details": [{"query": "Q?"}]})),
        # The runner's model answers; the system grader judges. Distinct on
        # purpose, so a test can tell which one reached which role.
        patch("app.services.config_service.get_user_model_name", AsyncMock(return_value="qwen/qwen3.8-27b")),
        patch("app.services.config_service.get_validation_judge_model",
              AsyncMock(return_value=("openai/gpt-oss-120b", None))),
        patch.object(kb_validation_service, "judge_test_queries", judge),
        patch("app.models.validation_run.ValidationRun"),
        patch("app.services.quality_service.persist_validation_run", AsyncMock(side_effect=fake_persist)),
        patch("app.services.quality_service.compute_quality_tier", return_value="A"),
        patch("app.models.system_config.SystemConfig"),
    ], find, judge


async def _run_with(fake_kb, judge_payload):
    persisted: dict = {}
    cms, find, judge = _run_kb_validation_patches(fake_kb, judge_payload, persisted)
    token = kb_validation_service._active_system_config_doc.set(_MODELS_DOC)
    try:
        from contextlib import ExitStack
        with ExitStack() as stack:
            mocks = [stack.enter_context(cm) for cm in cms]
            KB, TQ, *_rest = mocks
            VR, _persist, _tier, SC = mocks[-4], mocks[-3], mocks[-2], mocks[-1]
            KB.find_one = AsyncMock(return_value=fake_kb)
            TQ.find = MagicMock(return_value=find)
            VR.find_one = AsyncMock(return_value=MagicMock())  # prior run: no variance sample
            SC.get_config = AsyncMock(return_value=MagicMock())
            result = await kb_validation_service.run_kb_validation("kb-1", "u1", mode="judge")
    finally:
        kb_validation_service._active_system_config_doc.reset(token)
    return result, persisted, judge


@pytest.mark.asyncio
async def test_run_kb_validation_records_stale_override_model_fallback():
    """The run must say which model answered and that it was not the tuned
    one — the score is otherwise read as the applied configuration's."""
    fake_kb = MagicMock()
    fake_kb.uuid, fake_kb.title = "kb-1", "2 CFR 200"
    fake_kb.rag_config_override = {"k": 8, "model": "qwen/qwen3.6-27b"}
    judge_payload = {
        "details": [{"query_uuid": "q1", "judge": {"score": None, "verdict": "SKIPPED"},
                     "error": "answer generation failed: 401"}],
        "avg_judge_score": None, "num_queries_judged": 0,
    }

    result, persisted, judge = await _run_with(fake_kb, judge_payload)

    assert result["answer_model"] == "qwen/qwen3.8-27b"
    assert result["answer_model_fallback"] == {
        "configured": "qwen/qwen3.6-27b", "used": "qwen/qwen3.8-27b", "reason": "not in System Config",
    }
    assert persisted["model"] == "qwen/qwen3.8-27b"
    assert persisted["model_settings"]["answer_model_fallback"]["configured"] == "qwen/qwen3.6-27b"
    # The resolved config is pinned for the whole run — the baseline then
    # uses the same answer model as the KB answer — with the dead model gone
    # and the tuned k kept.
    cfg = judge.call_args.kwargs["answer_config"]
    assert cfg.model is None and cfg.k == 8
    # The per-query error reaches the merged detail row the export reads.
    assert result["retrieval_precision"]["details"][0]["error"] == "answer generation failed: 401"


@pytest.mark.asyncio
async def test_run_kb_validation_no_fallback_note_when_override_model_exists():
    fake_kb = MagicMock()
    fake_kb.uuid, fake_kb.title = "kb-1", "2 CFR 200"
    fake_kb.rag_config_override = {"k": 8, "model": "openai/gpt-oss-120b"}
    judge_payload = {
        "details": [{"query_uuid": "q1", "judge": {"score": 1.0, "verdict": "PASS"}}],
        "avg_judge_score": 1.0, "num_queries_judged": 1,
    }

    result, persisted, judge = await _run_with(fake_kb, judge_payload)

    assert result["answer_model"] == "openai/gpt-oss-120b"
    assert result["answer_model_fallback"] is None
    assert persisted["model"] == "openai/gpt-oss-120b"
    assert judge.call_args.kwargs["answer_config"].model == "openai/gpt-oss-120b"
    assert "error" not in result["retrieval_precision"]["details"][0]


@pytest.mark.asyncio
async def test_run_kb_validation_no_fallback_note_when_override_is_a_tag_that_resolves():
    """An override pinned by tag resolves to a different *name*; that is not
    a fallback, and the run must not say the tuned model was unavailable."""
    fake_kb = MagicMock()
    fake_kb.uuid, fake_kb.title = "kb-1", "2 CFR 200"
    fake_kb.rag_config_override = {"k": 8, "model": "Strong"}
    judge_payload = {
        "details": [{"query_uuid": "q1", "judge": {"score": 1.0, "verdict": "PASS"}}],
        "avg_judge_score": 1.0, "num_queries_judged": 1,
    }

    result, persisted, judge = await _run_with(fake_kb, judge_payload)

    assert result["answer_model"] == "qwen/qwen3.8-27b"
    assert result["answer_model_fallback"] is None
    assert judge.call_args.kwargs["answer_config"].model == "qwen/qwen3.8-27b"


@pytest.mark.asyncio
async def test_run_kb_validation_grades_with_the_system_grader_not_the_runner_model():
    """Support ticket: one KB, one question set, graded by gpt-oss-120b one
    day and qwen3.8-27b the next, because the grader was whichever chat model
    the person pressing Run had picked. The grader is now system-wide; the
    runner's model still answers."""
    fake_kb = MagicMock()
    fake_kb.uuid, fake_kb.title = "kb-1", "NSF PAPPG"
    fake_kb.rag_config_override = None
    judge_payload = {
        "details": [{"query_uuid": "q1", "judge": {"score": 1.0, "verdict": "PASS"}}],
        "avg_judge_score": 1.0, "num_queries_judged": 1,
    }

    result, persisted, judge = await _run_with(fake_kb, judge_payload)

    assert judge.call_args.kwargs["judge_model"] == "openai/gpt-oss-120b"
    # Answers come from the runner's model, as before.
    assert judge.call_args.args[2] == "qwen/qwen3.8-27b"
    assert result["judge_model"] == "openai/gpt-oss-120b"
    assert result["answer_model"] == "qwen/qwen3.8-27b"
    assert result["judge_model_fallback"] is None
    assert persisted["model_settings"]["judge_model"] == "openai/gpt-oss-120b"


@pytest.mark.asyncio
async def test_run_kb_validation_records_a_grader_fallback():
    fake_kb = MagicMock()
    fake_kb.uuid, fake_kb.title = "kb-1", "NSF PAPPG"
    fake_kb.rag_config_override = None
    judge_payload = {
        "details": [{"query_uuid": "q1", "judge": {"score": 1.0, "verdict": "PASS"}}],
        "avg_judge_score": 1.0, "num_queries_judged": 1,
    }
    note = {"configured": "qwen/qwen3.6-27b", "used": "openai/gpt-oss-120b", "reason": "not in System Config"}
    # Swap the helper's grader patch for one that reports a fallback.
    persisted: dict = {}
    cms, find, judge = _run_kb_validation_patches(fake_kb, judge_payload, persisted)
    cms = [c for c in cms if getattr(c, "attribute", None) != "get_validation_judge_model"]
    cms.append(patch(
        "app.services.config_service.get_validation_judge_model",
        AsyncMock(return_value=("openai/gpt-oss-120b", note)),
    ))
    token = kb_validation_service._active_system_config_doc.set(_MODELS_DOC)
    try:
        from contextlib import ExitStack
        with ExitStack() as stack:
            mocks = {getattr(c, "attribute", None): stack.enter_context(c) for c in cms}
            mocks["KnowledgeBase"].find_one = AsyncMock(return_value=fake_kb)
            mocks["KBTestQuery"].find = MagicMock(return_value=find)
            mocks["ValidationRun"].find_one = AsyncMock(return_value=MagicMock())
            mocks["SystemConfig"].get_config = AsyncMock(return_value=MagicMock())
            result = await kb_validation_service.run_kb_validation("kb-1", "u1", mode="judge")
    finally:
        kb_validation_service._active_system_config_doc.reset(token)

    assert result["judge_model"] == "openai/gpt-oss-120b"
    assert result["judge_model_fallback"] == note
    assert persisted["model_settings"]["judge_model_fallback"] == note


@pytest.mark.asyncio
async def test_judge_test_queries_records_the_passages_the_answer_was_given():
    chunks = [
        {"content": "  Indirect costs are 52%.  ", "chunk_id": "c-1", "similarity": 0.81,
         "metadata": {"source_id": "s-1", "source_name": "Rate agreement.pdf"}},
        {"content": "", "chunk_id": "c-empty", "metadata": {"source_name": "Blank.pdf"}},
        {"content": "x" * 5000, "chunk_id": "c-2", "added_for_amendment": True,
         "amends": ["Rate agreement"], "metadata": {"source_id": "s-2", "source_name": "Rate memo.pdf"}},
    ]

    async def fake_kb_answer(kb_uuid, query, model_name, k=8, config=None):
        return ("52%", chunks, 0)

    with patch.object(kb_validation_service, "_generate_kb_answer", side_effect=fake_kb_answer), \
         patch.object(kb_validation_service, "_judge_answer", side_effect=_pass_judge):
        out = await kb_validation_service.judge_test_queries("kb-1", [_tq()], "test-model", mode="judge")

    passages = out["details"][0]["context_passages"]
    # The empty chunk never reached the prompt, so it is not reported.
    assert [p["chunk_id"] for p in passages] == ["c-1", "c-2"]
    assert passages[0] == {
        "rank": 1, "chunk_id": "c-1", "source_id": "s-1", "source_name": "Rate agreement.pdf",
        "similarity": 0.81, "added_for_amendment": False, "amends": [], "amended_by": [],
        "text": "Indirect costs are 52%.", "text_truncated": False,
    }
    assert passages[1]["added_for_amendment"] is True and passages[1]["amends"] == ["Rate agreement"]
    assert len(passages[1]["text"]) == kb_validation_service.CONTEXT_PASSAGE_CHARS
    assert passages[1]["text_truncated"] is True


@pytest.mark.asyncio
async def test_run_kb_validation_carries_passages_and_truncation_flags_to_the_export_rows():
    """The export reads only the merged retrieval rows; a judge field the
    merge does not copy is silently blank there."""
    fake_kb = MagicMock()
    fake_kb.uuid, fake_kb.title = "kb-1", "2 CFR 200"
    fake_kb.rag_config_override = None
    passages = [{"rank": 1, "chunk_id": "c-1", "source_name": "2 CFR 200.pdf", "text": "..."}]
    judge_payload = {
        "details": [{"query_uuid": "q1", "judge": {"score": 1.0, "verdict": "PASS"},
                     "actual_answer": "A", "context_passages": passages,
                     "actual_answer_truncated": True, "generation_truncated": True,
                     "baseline_answer_truncated": False, "baseline_generation_truncated": True}],
        "avg_judge_score": 1.0, "num_queries_judged": 1,
    }

    result, _persisted, _judge = await _run_with(fake_kb, judge_payload)

    row = result["retrieval_precision"]["details"][0]
    assert row["context_passages"] == passages
    assert row["actual_answer_truncated"] is True
    assert row["generation_truncated"] is True
    assert row["baseline_generation_truncated"] is True
