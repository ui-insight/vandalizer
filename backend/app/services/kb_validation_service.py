"""Knowledge Base validation service - retrieval precision, source health, chunk coverage,
and LLM-as-judge answer evaluation (with optional baseline ablation for lift measurement).
"""

import asyncio
import hashlib
import json
import logging
from collections import OrderedDict
from contextvars import ContextVar
from typing import Callable, Optional, TypeGuard, TypedDict

import httpx
from pydantic import BaseModel
from pydantic_ai import Agent, AgentRunResult

from app.models.kb_test_query import KBTestQuery
from app.models.knowledge import KnowledgeBase, KnowledgeBaseSource
from app.services.document_manager import DocumentManager, get_document_manager
from app.services.extraction_judge import JUDGE_UNAVAILABLE
from app.services.judge_variance import JudgeVarianceResult
from app.services.llm_service import (
    RAG_SYSTEM_PROMPT,
    _get_model_config_sync,
    capture_truncation,
    get_agent_model,
)

logger = logging.getLogger(__name__)


class ScoreComponent(TypedDict):
    key: str
    label: str
    weight: float
    value: float


def _judge_measured(judge: dict | None) -> TypeGuard[dict]:
    """True when a judge block carries a real measurement.

    A judge outage, a per-query failure and an early-stopped trial all produce
    a judge block with no score. Averaging those as 0.0 is how a provider blip
    read as "every answer in this knowledge base is wrong" — and, once quality
    regressions notify their owner, how it would have emailed every one of them.
    Absence of a measurement is not a measurement of zero.
    """
    return judge is not None and judge.get("score") is not None


# Module-level agent cache. Key: (purpose, model_name, identity); value:
# (event_loop, agent). ``identity`` is a digest of what the built agent carries
# (_agent_identity): the model's System Config entry with its endpoint,
# protocol and stored key, the global endpoint, the system prompt and the
# settings. Keyed on (purpose, model_name) alone, an agent kept the key and
# endpoint it was built with for the life of the process: the admin routes'
# clear_agent_caches() reaches only the worker that served the save (the API
# runs WEB_WORKERS=2), and a retrieval helper missing from System Config,
# built on the answering model's endpoint (kb_retrieval_helper.with_helper),
# shared one agent across answering models. Each such failure is swallowed
# fail-open by the KB search steps, so retrieval silently got worse until a
# restart. Bounded LRU (_AGENT_CACHE_SIZE); a stale identity ages out.
# The agent is reused only for calls on the SAME running event loop that first
# built it. A cached pydantic-ai Agent carries an httpx pool bound (via
# get_agent_model -> _get_loop_http_client) to whichever loop first used it.
# Celery runs each task (e.g. KB tuning, then a "Run Now" validation) on its own
# fresh event loop in the same worker process, so reusing an agent built on a
# prior, now-closed loop raises "bound to a different event loop", which the
# OpenAI SDK re-wraps as a zero-token "Connection error" on every query. Keying
# on the loop rebuilds the agent when the loop differs (mirrors
# llm_service.create_chat_agent's "always build fresh across loops" rule) while
# still reusing it across the many queries within a single validation run.
_agent_cache: "OrderedDict[tuple[str, str, str], tuple[asyncio.AbstractEventLoop, Agent]]" = OrderedDict()
_AGENT_CACHE_SIZE = 256

# Per-task SystemConfig snapshot. Set by public entry points (judge_test_queries,
# _sample_judge_variance, run_kb_validation) so the sync agent-builder can pass
# per-model api_key/endpoint into get_agent_model. Without this the builder
# falls back to "no-api-key" and routes through the InsightAI provider, which
# fails with a 401 against api.openai.com for external models.
_active_system_config_doc: ContextVar[dict | None] = ContextVar(
    "kb_validation_sys_config_doc", default=None
)


async def _ensure_system_config_loaded() -> None:
    """Populate the ContextVar with a SystemConfig dump if not already set.

    Safe to call from any public async entry point; no-ops on re-entry so
    nested helpers don't refetch.
    """
    if _active_system_config_doc.get() is not None:
        return
    from app.models.system_config import SystemConfig
    try:
        cfg = await SystemConfig.get_config()
    except Exception as e:
        logger.warning("Could not load SystemConfig for KB validation: %s", e)
        return
    _active_system_config_doc.set(cfg.model_dump() if cfg else None)


# Stripped-down system prompt for baseline (no-KB) answers — used to measure how
# well the model would do without retrieval. Kept intentionally minimal so we
# isolate the model's general knowledge from any agentic scaffolding.
BASELINE_SYSTEM_PROMPT = (
    "Answer the user's question using only your general knowledge. "
    "Be concise and direct. If you do not know the answer, say so explicitly "
    "rather than guessing."
)


# ---------------------------------------------------------------------------
# RAG configuration — used by both the live RAG path (default values match
# legacy behaviour) and the KB Autovalidate optimizer (sweeps these values).
# ---------------------------------------------------------------------------

DEFAULT_K = 8

# Each prompt variant tells the LLM how to use the retrieved context. The
# optimizer can sweep across these to find the variant that scores best for a
# given KB. ``default`` reproduces the legacy behaviour of _generate_kb_answer.
RAG_PROMPT_VARIANTS: dict[str, str] = {
    "default": (
        "Answer the question using only the retrieved context. If the context "
        "is insufficient, say so rather than guessing."
    ),
    "strict": (
        "Answer the question using ONLY facts that appear verbatim or in close "
        "paraphrase in the retrieved context. Quote source names when citing. "
        "If a fact is not in the context, do not include it. If the context is "
        "insufficient, reply: \"The knowledge base does not contain enough "
        "information to answer this question.\""
    ),
    "concise": (
        "Answer the question in 1-3 sentences using only the retrieved context. "
        "Lead with the direct answer. Omit hedging unless the context itself is "
        "ambiguous."
    ),
}


class RAGConfig(BaseModel):
    """Configurable retrieval/generation knobs.

    Default values reproduce the legacy ``_generate_kb_answer`` behaviour —
    callers that don't pass a config get the same answer they did before. The
    KB Autovalidate optimizer sweeps these knobs across trials.
    """

    k: int = DEFAULT_K
    model: Optional[str] = None         # None = caller's resolved user model
    prompt_variant: str = "default"     # key into RAG_PROMPT_VARIANTS
    query_rewriting: bool = False       # if True, rewrite the user query via prompt agent before retrieval
    source_label_visibility: bool = True  # include "## Source: name" headers in the context block
    # T4.1: "off" preserves legacy behaviour; "llm" retrieves 2k chunks and
    # asks an LLM to pick the top-k by relevance to the query.
    rerank: str = "off"
    # T4.2: temperature passed to the answer-generation agent. Judge is pinned
    # to 0.0 elsewhere; this only affects the RAG answer.
    answer_temperature: float = 0.0
    # Retrieval similarity floor (cosine, 0-1). Chunks scoring below this are
    # dropped before generation. 0.0 = disabled (legacy behaviour). When the
    # floor empties the candidate set, the empty-retrieval path produces a clean
    # "not in the KB" refusal instead of letting the model answer from weakly
    # related junk. Tune per KB via the Autovalidate optimizer; never guess it.
    min_similarity: float = 0.0

    model_config = {"extra": "forbid"}

    def with_overrides(self, **kw: object) -> "RAGConfig":
        """Return a copy with the given fields overridden."""
        return self.model_copy(update=kw)


# Rerank-pool oversampling factor. With ``cfg.rerank="llm"`` we ask the
# retriever for ``RERANK_POOL_MULTIPLIER × cfg.k`` candidates and then have
# the LLM pick the top k. 2× is the standard rerank ratio — bigger pools
# slow the rerank call without much marginal recall benefit.
RERANK_POOL_MULTIPLIER = 2

RERANKER_SYSTEM_PROMPT = (
    "You rank retrieved knowledge-base chunks by how well they answer a "
    "user's question. Given a question and a numbered list of candidate "
    "chunks, return ONLY a JSON array of integer indices ordered from most "
    "to least relevant. Include the requested number of indices (or fewer "
    "if there aren't enough good matches). No prose, no markdown."
)


async def _llm_rerank(
    query: str,
    chunks: list[dict],
    target_k: int,
    model_name: str,
) -> tuple[list[dict], int]:
    """Use an LLM to rerank ``chunks`` and return the top ``target_k``.

    Returns ``(ranked_chunks, tokens_used)``. On any failure falls back to
    ``chunks[:target_k]`` (preserving original retrieval order) — rerank
    should never crash the RAG path.
    """
    if len(chunks) <= target_k:
        return chunks, 0

    from app.services.workflow_validator import _extract_json

    agent = _get_or_build_agent("kb_reranker", model_name, RERANKER_SYSTEM_PROMPT)
    # Truncate chunk content for the rerank prompt — the model only needs
    # enough text to judge relevance, not the whole chunk.
    numbered = "\n\n".join(
        f"[{i}] {(c.get('content') or '').strip()[:400]}"
        for i, c in enumerate(chunks)
    )
    user_prompt = (
        f"Question: {query}\n\n"
        f"Candidates:\n{numbered}\n\n"
        f"Return JSON array of the top {target_k} indices, most relevant first."
    )

    try:
        run = await agent.run(user_prompt)
        tokens = _usage_tokens(run)
        raw = _extract_json(run.output or "")
    except Exception as e:
        logger.warning("LLM rerank failed; using original order: %s", e)
        return chunks[:target_k], 0

    if not isinstance(raw, list):
        return chunks[:target_k], tokens

    ranked: list[dict] = []
    seen: set[int] = set()
    for idx in raw[:target_k]:
        try:
            i = int(idx)
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(chunks) and i not in seen:
            ranked.append(chunks[i])
            seen.add(i)
    return (ranked or chunks[:target_k]), tokens


def _format_context_for_config(results: list[dict], cfg: RAGConfig) -> str:
    """Render retrieved chunks for the RAG prompt, honouring config knobs."""
    blocks: list[str] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        content = (r.get("content") or "").strip()
        if not content:
            continue
        if cfg.source_label_visibility:
            meta = r.get("metadata") or {}
            source_name = meta.get("source_name", "Unknown") if isinstance(meta, dict) else "Unknown"
            blocks.append(f"## Source: {source_name}{amendment_label(r)}\n{content}")
        elif r.get("amends"):
            # Names are hidden in this variant, but which text governs is not
            # a label: without it the model cannot resolve a conflict.
            blocks.append(f"[This passage amends an earlier source and governs where they conflict.]\n{content}")
        else:
            blocks.append(content)
    return "\n\n".join(blocks)


def _usage_tokens(run: AgentRunResult[str]) -> int:
    """Pull a conservative total token count from a pydantic-ai AgentRunResult.

    Sums input + output + cache-read + cache-write so the optimizer's budget
    reflects all tokens the provider charged for. Returns 0 when usage isn't
    available (e.g. mocked agents in tests).
    """
    try:
        usage = run.usage()
    except Exception:
        return 0
    if usage is None:
        return 0
    return (
        getattr(usage, "input_tokens", 0)
        + getattr(usage, "output_tokens", 0)
        + getattr(usage, "cache_read_tokens", 0)
        + getattr(usage, "cache_write_tokens", 0)
    )


CONDENSE_QUERY_SYSTEM_PROMPT = (
    "You rewrite the final message of a conversation as a standalone search "
    "query. Resolve pronouns and references ('it', 'that section', 'the "
    "second one') using the conversation. Keep every distinctive term — "
    "names, filenames, numbers, dates. Output ONLY the rewritten query: no "
    "prose, no quotes, no explanation."
)


async def condense_retrieval_query(
    message: str,
    recent_turns: list[tuple[str, str]],
    model_name: str,
    timeout: float = 5.0,
) -> tuple[str, int]:
    """Rewrite an anaphoric follow-up ("what about year 2?") as a standalone
    retrieval query using recent conversation turns for referents.

    Returns ``(query, tokens_used)``. On any failure or timeout falls back to
    prepending the last user turn — a zero-cost keyword carryover that still
    beats retrieving on the bare follow-up.
    """
    agent = _get_or_build_agent(
        "kb_query_condenser", model_name, CONDENSE_QUERY_SYSTEM_PROMPT,
    )
    convo = "\n".join(
        f"{role}: {(text or '')[:500]}" for role, text in recent_turns[-6:]
    )
    prompt = (
        f"Conversation:\n{convo}\n\n"
        f"Final message to rewrite as a standalone search query: {message}"
    )
    try:
        run = await asyncio.wait_for(agent.run(prompt), timeout=timeout)
        condensed = (run.output or "").strip()
        if condensed:
            return condensed, _usage_tokens(run)
    except Exception as e:
        logger.warning("Query condense by %s failed: %r", model_name, e)
    # A chat retrieval helper's failed rewrite is asked of the answering
    # model before falling back (kb_retrieval_helper.fallback).
    from app.services.kb_retrieval_helper import fallback

    backup = fallback(model_name)
    if backup:
        return await condense_retrieval_query(message, recent_turns, backup, timeout)
    logger.warning("Query condense: using keyword carryover")
    last_user = next(
        (text for role, text in reversed(recent_turns) if role == "user" and text),
        "",
    )
    return (f"{last_user}\n{message}" if last_user else message), 0


async def _maybe_rewrite_query(query: str, model_name: str) -> tuple[str, int]:
    """If query rewriting is enabled, ask a prompt agent to optimise the query
    for retrieval. Falls back to the original query on any failure. Returns
    (effective_query, tokens_used) so callers can credit the rewrite cost.
    """
    from app.services.llm_service import PROMPT_AGENT_SYSTEM_PROMPT

    agent = _get_or_build_agent("kb_query_rewriter", model_name, PROMPT_AGENT_SYSTEM_PROMPT)
    try:
        run = await agent.run(f"Generate a search prompt for this user question: {query}")
        rewritten = (run.output or "").strip()
        return (rewritten or query, _usage_tokens(run))
    except Exception as e:
        logger.warning("Query rewrite failed; falling back to raw query: %s", e)
        return (query, 0)


def _get_dm() -> DocumentManager:
    return get_document_manager()


def _get_or_build_agent(purpose: str, model_name: str, system_prompt: str, model_settings: dict | None = None) -> Agent:
    """Return a pydantic-ai Agent for the given purpose+model.

    Reuses a cached agent only when it was built on the currently running event
    loop; otherwise rebuilds it. The agent's httpx pool is loop-bound, so a
    cached agent from a prior Celery task's loop (e.g. KB tuning) would fail a
    later "Run Now" validation with a "Connection error" — see _agent_cache.
    A cached agent is also reused only while the model's System Config entry,
    the global endpoint, the prompt and the settings are those it was built
    with (:func:`_agent_identity`), so a key or endpoint change reaches the
    next call without a restart.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    doc = _active_system_config_doc.get()
    key = (purpose, model_name, _agent_identity(model_name, doc, system_prompt, model_settings))
    cached = _agent_cache.get(key)
    if cached is not None and loop is not None and cached[0] is loop:
        _agent_cache.move_to_end(key)
        return cached[1]

    model = get_agent_model(model_name, system_config_doc=doc)
    kwargs: dict = {"system_prompt": system_prompt}
    if model_settings:
        kwargs["model_settings"] = model_settings
    agent = Agent(model, **kwargs)
    if loop is not None:
        _agent_cache[key] = (loop, agent)
        _agent_cache.move_to_end(key)
        while len(_agent_cache) > _AGENT_CACHE_SIZE:
            _agent_cache.popitem(last=False)
    return agent


def _agent_identity(model_name: str, system_config_doc: dict | None, system_prompt: str,
                    model_settings: dict | None) -> str:
    """A sha256 digest of everything an agent built for ``model_name`` carries
    from ``system_config_doc``: the model's System Config entry (endpoint,
    protocol, stored key and the rest), the global ``llm_endpoint`` a model
    without its own endpoint uses, plus the system prompt and settings. The
    stored key enters only the digest, never a log or the cache key in clear."""
    entry = _get_model_config_sync(model_name, system_config_doc)
    payload = {
        "entry": entry,
        "llm_endpoint": (system_config_doc or {}).get("llm_endpoint"),
        "prompt": system_prompt,
        "settings": model_settings,
    }
    blob = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _format_retrieved_context(results: list[dict]) -> str:
    """Render query_kb output as labelled source blocks for the RAG prompt."""
    blocks: list[str] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        meta = r.get("metadata") or {}
        source_name = meta.get("source_name", "Unknown") if isinstance(meta, dict) else "Unknown"
        content = (r.get("content") or "").strip()
        if not content:
            continue
        blocks.append(f"## Source: {source_name}\n{content}")
    return "\n\n".join(blocks)


async def _configured_model_name(model_name: str | None) -> str | None:
    """Return the System Config name for ``model_name``, or None when no
    configured model has that name or tag.

    An applied ``rag_config_override`` pins the answer model by name, and that
    name outlives the admin's model list: a model renamed or removed in System
    Config leaves the override pointing at nothing. Such a name still builds
    an agent — with no API key and the global endpoint — so every answer call
    fails and the judge grades the empty string it left behind. Returns None
    when the SystemConfig could not be loaded at all, so a transient config
    outage does not read as "the model is gone".
    """
    if not model_name:
        return None
    await _ensure_system_config_loaded()
    doc = _active_system_config_doc.get()
    if not doc:
        return model_name
    if _get_model_config_sync(model_name, doc) is not None:
        return model_name
    for m in doc.get("available_models") or []:
        if isinstance(m, dict) and m.get("tag") == model_name and isinstance(m.get("name"), str) and m["name"]:
            name = m["name"]
            if isinstance(name, str):
                return name
    return None


async def _resolve_rag_config(kb_uuid: str, explicit: Optional[RAGConfig], k: int) -> RAGConfig:
    """Pick the RAGConfig to use for a query.

    Resolution order:
      1. Explicit ``config`` argument (e.g. an optimizer trial) — wins outright.
      2. KB-level ``rag_config_override`` (set by Autovalidate's "apply") — used
         for normal user-facing queries on KBs with an applied optimization.
      3. Default config built from the legacy ``k`` argument — preserves
         pre-Autovalidate behaviour exactly.

    An override ``model`` that no longer exists in System Config is dropped
    (the caller's model applies) rather than honoured: the tuned retrieval
    knobs still apply, and the run records which model actually answered.
    """
    if explicit is not None:
        return explicit
    try:
        kb = await KnowledgeBase.find_one(KnowledgeBase.uuid == kb_uuid)
        override = getattr(kb, "rag_config_override", None) if kb else None
        if isinstance(override, dict) and override:
            try:
                cfg = RAGConfig(**override)
                if cfg.model:
                    resolved = await _configured_model_name(cfg.model)
                    if resolved != cfg.model:
                        if resolved is None:
                            logger.warning(
                                "rag_config_override on KB %s names model %r, which is "
                                "not in System Config; answering with the caller's model",
                                kb_uuid, cfg.model,
                            )
                        cfg = cfg.with_overrides(model=resolved)
                return cfg
            except Exception as e:
                logger.warning(
                    "rag_config_override on KB %s is invalid (%s); using defaults",
                    kb_uuid, e,
                )
    except Exception as e:
        logger.debug("KB lookup for rag_config_override failed: %s", e)
    return RAGConfig(k=k)


async def resolve_kb_rag_config(kb_uuid: str) -> RAGConfig:
    """Return the KB's applied RAGConfig (defaults when none is applied).

    Public, exception-safe wrapper over ``_resolve_rag_config`` for callers
    outside the validation harness (the live chat path). Falls back to the
    default config on any lookup/parse failure so retrieval never silently
    over-filters or over-fetches.
    """
    try:
        return await _resolve_rag_config(kb_uuid, None, DEFAULT_K)
    except Exception as e:
        logger.debug("rag_config resolve failed for KB %s: %s", kb_uuid, e)
        return RAGConfig()


async def resolve_kb_min_similarity(kb_uuid: str) -> float:
    """Return the per-KB retrieval similarity floor (0.0 = disabled).

    Reads the KB's applied ``rag_config_override`` so the live chat path honours
    the same floor the Autovalidate optimizer tunes — keeping the user-facing
    surface and the validation harness in lockstep. Defaults to 0.0 (no gating)
    on any lookup/parse failure so retrieval never silently over-filters.
    """
    cfg = await resolve_kb_rag_config(kb_uuid)
    return cfg.min_similarity


async def retrieve_kb_chunks(
    kb_uuid: str,
    query: str,
    model_name: str,
    *,
    config: Optional[RAGConfig] = None,
    overfetch_multiplier: int = 1,
    per_step_timeout: Optional[float] = None,
    source_filter: Optional[list[str]] = None,
    retrieval_query: Optional[str] = None,
) -> tuple[list[dict], RAGConfig, int]:
    """Shared KB retrieval pipeline: config resolution → optional query
    rewrite → vector search → optional LLM rerank.

    The single retrieval seam for both the validation harness
    (``_generate_kb_answer``) and the live chat path, so tuned knobs
    (``k``, ``min_similarity``, ``query_rewriting``, ``rerank``) apply
    identically on both surfaces.

    ``overfetch_multiplier`` asks the vector store for extra candidates
    beyond ``cfg.k`` so callers can post-select for per-source diversity;
    when rerank is enabled the pool is at least ``RERANK_POOL_MULTIPLIER × k``
    and the rerank step reduces it back to ``cfg.k``. Without rerank, callers
    receive the full over-fetched pool and are responsible for trimming to
    ``cfg.k``.

    ``per_step_timeout`` bounds each optional LLM step (rewrite, rerank) —
    the live chat path uses it so a slow helper degrades to the non-LLM
    fallback instead of delaying the first streamed token indefinitely.

    ``source_filter`` restricts the vector search to the given ``source_name``
    metadata values (the exact ingestion-time names) — used by chat's
    named-document targeting so a file the user asked about by name is
    searched directly instead of competing with the whole corpus.

    ``retrieval_query`` overrides the text used for the vector search (e.g. a
    conversation-condensed follow-up); ``query`` remains what rerank scores
    against. When set, the tuned ``query_rewriting`` step is skipped — one
    rewrite per turn.

    Returns ``(results, resolved_config, tokens_used)``.
    """
    cfg = await _resolve_rag_config(kb_uuid, config, DEFAULT_K)
    effective_model = cfg.model or model_name
    tokens = 0

    effective_query = retrieval_query or query
    if cfg.query_rewriting and retrieval_query is None:
        try:
            effective_query, rewrite_tokens = await asyncio.wait_for(
                _maybe_rewrite_query(query, effective_model),
                timeout=per_step_timeout,
            )
            tokens += rewrite_tokens
        except asyncio.TimeoutError:
            logger.warning("KB query rewrite timed out; using raw query")
            effective_query = query

    dm = _get_dm()
    pool_multiplier = max(
        overfetch_multiplier,
        RERANK_POOL_MULTIPLIER if cfg.rerank == "llm" else 1,
    )
    retrieve_k = cfg.k * pool_multiplier
    where: Optional[dict] = None
    if source_filter:
        names = [n for n in source_filter if n]
        if len(names) == 1:
            where = {"source_name": names[0]}
        elif names:
            where = {"source_name": {"$in": names}}
    # Only pass ``where`` when filtering — keeps the unfiltered call shape
    # identical to the legacy path.
    where_kwargs = {"where": where} if where else {}
    results = await asyncio.to_thread(
        dm.query_kb, kb_uuid, effective_query, retrieve_k, cfg.min_similarity,
        **where_kwargs,
    )

    # Rerank scores against the *raw* query — the rewrite optimises for vector
    # recall, but relevance judgement should target what the user actually asked.
    if results and cfg.rerank == "llm":
        try:
            results, rerank_tokens = await asyncio.wait_for(
                _llm_rerank(query, results, cfg.k, effective_model),
                timeout=per_step_timeout,
            )
            tokens += rerank_tokens
        except asyncio.TimeoutError:
            logger.warning("KB rerank timed out; using vector order")
            results = results[: cfg.k]

    return results, cfg, tokens


# ---------------------------------------------------------------------------
# Amending sources
# ---------------------------------------------------------------------------
#
# Support ticket: a KB held PAPPG Chapter IV and a supplement revising it. Asked
# plainly, retrieval returned Chapter IV's reconsideration list (it *is* the
# best semantic match) and never the supplement's "Chapter IV.D.2.b.(7) is
# revised to…" line (similarity 0.34 vs 0.60 on MiniLM); naming the supplement
# was the only way to reach it. A KB owner can now mark a source as amending
# others. Whenever an amended source is retrieved, its amenders are searched
# directly and their best passages ride along, labelled as governing.

AMENDMENT_CHUNKS_PER_SOURCE = 2
MAX_AMENDERS_PER_TURN = 3


class AmendmentLinks(BaseModel):
    """A KB's amends relation, keyed by the source ids chunks carry.

    A crawled URL's chunks carry its children's uuids, not the parent's, so
    both sides are expanded to crawl children. In a project's implicit KB a
    document's chunks carry its document_uuid, so that is the key there.
    """
    # chunk source_id of an amended source -> amender uuids
    amenders_of: dict[str, list[str]] = {}
    # amender uuid -> every source_id whose chunks belong to it
    search_ids: dict[str, list[str]] = {}
    # chunk source_id of an amender -> names of what it amends
    amends_names: dict[str, list[str]] = {}
    # amender uuid -> its name
    amender_name: dict[str, str] = {}

    def is_empty(self) -> bool:
        return not self.amenders_of


def _source_display_name(src: KnowledgeBaseSource) -> str:
    return (
        src.custom_name or src.url_title or getattr(src, "document_title", None)
        or src.url or src.document_uuid or src.uuid
    )


async def load_amendment_links(kb_uuid: str) -> AmendmentLinks:
    """The KB's amends relation. Never raises: a failed lookup degrades the
    turn to plain retrieval rather than failing it."""
    try:
        return await _load_amendment_links(kb_uuid)
    except Exception as e:
        logger.warning("Could not load amends links for KB %s: %s", kb_uuid, e)
        return AmendmentLinks()


async def _kb_is_implicit(kb_uuid: str) -> bool:
    kb = await KnowledgeBase.find_one({"uuid": kb_uuid})
    return bool(kb is not None and getattr(kb, "implicit", False))


async def _load_amendment_links(kb_uuid: str) -> AmendmentLinks:
    amenders = await KnowledgeBaseSource.find(
        {"knowledge_base_uuid": kb_uuid, "amends_source_uuids.0": {"$exists": True}},
    ).to_list()
    if not amenders:
        return AmendmentLinks()

    roots = {a.uuid for a in amenders} | {u for a in amenders for u in a.amends_source_uuids}
    related = await KnowledgeBaseSource.find(
        {
            "knowledge_base_uuid": kb_uuid,
            "$or": [{"uuid": {"$in": list(roots)}}, {"parent_source_uuid": {"$in": list(roots)}}],
        },
    ).to_list()
    by_uuid = {s.uuid: s for s in related}
    # A project's implicit KB keys a document's chunks by its document_uuid
    # (kb_ingest_document, _ingest_into_project_kb); every other source's
    # chunks carry the source's own uuid.
    implicit = await _kb_is_implicit(kb_uuid)

    def chunk_id(u: str) -> str:
        s = by_uuid.get(u)
        doc_uuid = getattr(s, "document_uuid", None) if s is not None else None
        return doc_uuid if implicit and doc_uuid else u

    family: dict[str, list[str]] = {u: [u] for u in roots}
    for s in related:
        if s.parent_source_uuid in family:
            family[s.parent_source_uuid].append(s.uuid)
    family = {root: [chunk_id(u) for u in members] for root, members in family.items()}

    links = AmendmentLinks()
    for a in amenders:
        targets = [u for u in a.amends_source_uuids if u in by_uuid]
        if not targets:
            continue
        links.search_ids[a.uuid] = family.get(a.uuid, [a.uuid])
        links.amender_name[a.uuid] = _source_display_name(a)
        names = [_source_display_name(by_uuid[u]) for u in targets]
        for sid in links.search_ids[a.uuid]:
            links.amends_names.setdefault(sid, []).extend(names)
        for t in targets:
            for sid in family.get(t, [t]):
                bucket = links.amenders_of.setdefault(sid, [])
                if a.uuid not in bucket:
                    bucket.append(a.uuid)
    return links


def _chunk_source_id(r: dict) -> Optional[str]:
    meta = r.get("metadata") or {}
    return meta.get("source_id") if isinstance(meta, dict) else None


async def retrieve_amendment_chunks(
    kb_uuid: str,
    results: list[dict],
    query: str,
    links: AmendmentLinks,
    *,
    min_similarity: float = 0.0,
) -> list[dict]:
    """Best passages from the amenders of any source among ``results``.

    A search restricted to each amender's own chunks, so a short revision
    that loses to the text it revises on similarity still reaches the prompt.
    """
    if links.is_empty():
        return []
    triggered: list[str] = []
    for r in results:
        for amender in links.amenders_of.get(_chunk_source_id(r) or "", []):
            if amender not in triggered:
                triggered.append(amender)
    if not triggered:
        return []

    dm = _get_dm()
    hits: list[dict] = []
    for amender in triggered[:MAX_AMENDERS_PER_TURN]:
        ids = links.search_ids.get(amender) or [amender]
        where: dict = {"source_id": ids[0]} if len(ids) == 1 else {"source_id": {"$in": ids}}
        try:
            found = await asyncio.to_thread(
                dm.query_kb, kb_uuid, query, AMENDMENT_CHUNKS_PER_SOURCE, min_similarity, where=where,
            )
        except Exception as e:
            logger.warning("Amendment search failed for source %s in KB %s: %s", amender, kb_uuid, e)
            continue
        hits.extend(found)
    return hits


def annotate_amendments(results: list[dict], links: AmendmentLinks) -> list[dict]:
    """Copies of ``results``, each chunk that amends or is amended by another
    source marked with ``amends`` / ``amended_by`` names."""
    if links.is_empty():
        return results
    out: list[dict] = []
    for r in results:
        sid = _chunk_source_id(r) or ""
        marks: dict = {}
        if sid in links.amends_names:
            marks["amends"] = list(dict.fromkeys(links.amends_names[sid]))
        amenders = links.amenders_of.get(sid)
        if amenders:
            marks["amended_by"] = [links.amender_name[a] for a in amenders if a in links.amender_name]
        out.append({**r, **marks} if marks else r)
    return out


def amendment_label(r: dict) -> str:
    """`` — amends: X`` / `` — amended by: Y`` for a snippet heading, or ''."""
    parts = []
    if r.get("amends"):
        parts.append("amends: " + "; ".join(r["amends"]))
    if r.get("amended_by"):
        parts.append("amended by: " + "; ".join(r["amended_by"]))
    return f" — {', '.join(parts)}" if parts else ""


AMENDMENT_INSTRUCTION = (
    "Some snippets come from a source that *amends* another source in this "
    "knowledge base (marked \"amends: …\"), and some from a source that has "
    "been amended (marked \"amended by: …\"). Where they conflict, the amending "
    "source states the current rule: answer from it, and say that it changed "
    "the earlier text."
)


# Chunks are split at 1,000 characters; the cap only guards a run document
# against an oversized chunk from an older or custom ingest.
CONTEXT_PASSAGE_CHARS = 4000


def context_passages(results: list[dict]) -> list[dict]:
    """The passages a KB answer's prompt held, in prompt order.

    Recorded on each judged row so an export shows what the model was given,
    not a separate search: the answer path rewrites, reranks and adds amending
    sources' passages, and the retrieval-precision search does none of that.
    Mirrors ``_format_context_for_config``, which skips empty chunks.
    """
    out: list[dict] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        text = (r.get("content") or "").strip()
        if not text:
            continue
        meta = r.get("metadata")
        if not isinstance(meta, dict):
            meta = {}
        out.append({
            "rank": len(out) + 1,
            "chunk_id": r.get("chunk_id"),
            "source_id": meta.get("source_id"),
            "source_name": meta.get("source_name") or "Unknown",
            "similarity": r.get("similarity"),
            "added_for_amendment": bool(r.get("added_for_amendment")),
            "amends": list(r.get("amends") or []),
            "amended_by": list(r.get("amended_by") or []),
            "text": text[:CONTEXT_PASSAGE_CHARS],
            "text_truncated": len(text) > CONTEXT_PASSAGE_CHARS,
        })
    return out


async def _generate_kb_answer(
    kb_uuid: str,
    query: str,
    model_name: str,
    k: int = DEFAULT_K,
    *,
    config: Optional[RAGConfig] = None,
) -> tuple[str, list[dict], int]:
    """Run a headless RAG query against the KB.

    Returns ``(answer, retrieved_chunks, tokens_used)``. Tokens reflect actual
    pydantic-ai usage (input + output + cache); used by the Autovalidate
    optimizer for accurate per-trial budget enforcement.

    Intentionally simpler than ``llm_service.create_rag_agent``: no tool loop,
    no document re-ingestion, no chat-conversation side effects. We're testing
    the KB+retrieval+generation fundamentals — not chat-agent UX.

    The optional ``config`` overrides retrieval-time knobs (k, prompt variant,
    query rewriting, source-label visibility, model). When ``config`` is
    omitted, we fall back first to the KB's ``rag_config_override`` (set by
    Autovalidate apply), then to the legacy ``k`` argument and the caller's
    model — preserving the pre-Autovalidate behaviour exactly.
    """
    cfg = await _resolve_rag_config(kb_uuid, config, k)
    effective_model = cfg.model or model_name

    # Shared pipeline: optional query rewrite → vector search → optional rerank.
    results, cfg, tokens = await retrieve_kb_chunks(
        kb_uuid, query, model_name, config=cfg,
    )
    links = await load_amendment_links(kb_uuid)
    extra = await retrieve_amendment_chunks(
        kb_uuid, results, query, links, min_similarity=cfg.min_similarity,
    )
    if extra:
        present = {r.get("chunk_id") for r in results}
        # Marked so the run can report which passages the model saw only
        # because an amends link pulled them in.
        extra = [{**r, "added_for_amendment": True} for r in extra if r.get("chunk_id") not in present]
        results = results[: max(0, cfg.k - len(extra))] + extra
    results = annotate_amendments(results, links)
    # Empty *or* gated-empty: nothing cleared the relevance floor, so abstain
    # rather than generate. Reuses the existing empty-retrieval refusal.
    if not results:
        return ("I could not find any relevant information in the knowledge base.", [], tokens)

    context = _format_context_for_config(results, cfg)
    instruction = RAG_PROMPT_VARIANTS.get(cfg.prompt_variant, RAG_PROMPT_VARIANTS["default"])
    if any(r.get("amends") or r.get("amended_by") for r in results):
        instruction = f"{instruction}\n\n{AMENDMENT_INSTRUCTION}"
    # Cache key includes the prompt variant AND answer temperature so trial
    # variations don't collide on the same agent instance.
    purpose = f"kb_rag::{cfg.prompt_variant}::t{cfg.answer_temperature}"
    agent = _get_or_build_agent(
        purpose, effective_model, RAG_SYSTEM_PROMPT,
        model_settings={"temperature": float(cfg.answer_temperature)},
    )
    user_prompt = (
        f"Question: {query}\n\n"
        f"Retrieved context:\n{context}\n\n"
        f"{instruction}"
    )
    # A failed generation propagates. ``judge_test_queries`` turns it into a
    # SKIPPED row that carries the error and no score. Swallowing it into ""
    # had the judge grade an empty string as a FAIL — a provider outage or a
    # stale model name then read as "the knowledge base answers nothing".
    run = await agent.run(user_prompt)
    answer = (run.output or "").strip()
    tokens += _usage_tokens(run)
    return answer, results, tokens


async def _generate_baseline_answer(query: str, model_name: str) -> tuple[str, int]:
    """Answer the query with no retrieved context — same model, no KB.

    Returns ``(answer, tokens_used)``. Used in analysis mode to compute
    lift = with-KB judge score - baseline judge score.
    """
    agent = _get_or_build_agent("kb_baseline", model_name, BASELINE_SYSTEM_PROMPT)
    try:
        run = await agent.run(f"Question: {query}")
        return ((run.output or "").strip(), _usage_tokens(run))
    except Exception as e:
        logger.exception("KB baseline answer generation failed: %s", e)
        return ("", 0)


# ---------------------------------------------------------------------------
# LLM-as-judge
# ---------------------------------------------------------------------------


# How much retrieved context the judge sees. Sized for ~k=5 full chunks —
# with the old 4k cap the grounding chunk regularly fell past the cut and
# grounded answers got flagged as hallucinated.
_JUDGE_CONTEXT_MAX_CHARS = 12000

# How much of a generated answer the run's detail row keeps. The judge always
# scores the full text; this bounds only what is persisted on the ValidationRun
# and therefore what an export can show. The old cap was 2,000 characters —
# short enough that a fifth of FCOI answers ended mid-word in the export with
# no way to tell, which reads as "the judge scored a fragment". A row that
# does hit this cap says so via ``actual_answer_truncated``.
_STORED_ANSWER_MAX_CHARS = 50_000


def _store_answer(answer: str | None) -> tuple[str, bool]:
    """Return ``(stored_text, storage_truncated)`` for a generated answer."""
    text = answer or ""
    if len(text) <= _STORED_ANSWER_MAX_CHARS:
        return text, False
    return text[:_STORED_ANSWER_MAX_CHARS], True


_KB_JUDGE_COMMON_TAIL = (
    "\nReturn ONLY JSON (no markdown, no extra text) with this shape:\n"
    '{"score": 0.0..1.0, "verdict": "PASS|FAIL|WARN", "confidence": 0.0..1.0, '
    '"reasoning": "...", "evidence": "...", "missing_facts": [...], '
    '"hallucinated_facts": [...], "contradicted_facts": [...], '
    '"expected_conflict": true|false, "conflict_evidence": "..."}\n'
    "\n"
    "General rules (apply across query types):\n"
    "- Grade the complete answer, not its first sentence. Check every\n"
    "  statement it makes: list each expected fact it leaves out in\n"
    "  missing_facts, and each statement that contradicts the expected answer\n"
    "  (the opposite yes/no, a different value, or 'not specified' where the\n"
    "  expected answer gives a value) in contradicted_facts, worded as the\n"
    "  answer's claim. A correct headline does not excuse a wrong detail.\n"
    "- The expected answer may end with instructions to you, such as 'Accept\n"
    "  equivalent wording' or 'flag unsupported additions'. Follow them; they\n"
    "  are not facts, so never list them in missing_facts.\n"
    "- Be lenient on phrasing, strict on facts. Length is not quality.\n"
    "- A confident hallucination is still a FAIL. Confident phrasing is not\n"
    "  evidence of grounding.\n"
    "- When ``retrieved_context`` is provided, a claim that is grounded in the\n"
    "  context but worded differently from ``expected_answer`` is PASS, not FAIL.\n"
    "- Absence equality: when both expected and actual say 'not specified' /\n"
    "  'N/A' / 'unknown', that's PASS.\n"
    "- The expected answer is the answer key. Score the answer against it\n"
    "  under the rubric above, whatever the retrieved context says: a claim\n"
    "  that contradicts the expected answer is wrong for scoring purposes even\n"
    "  when an excerpt supports it. Retrieved support never earns credit for\n"
    "  a contradicted fact.\n"
    "- Expected-answer conflict: when a contradicted claim is directly\n"
    "  supported by the retrieved context (its substance appears there), set\n"
    "  expected_conflict to true and quote the supporting excerpt in\n"
    "  conflict_evidence, so a reviewer can decide whether the expected answer\n"
    "  or the source is out of date. Do not list that claim in\n"
    "  hallucinated_facts: hallucination means unsupported by the context,\n"
    "  never merely 'disagrees with the expected answer'. Otherwise\n"
    "  expected_conflict is false and conflict_evidence is empty.\n"
    "- Verdict mapping: score >= 0.7 -> PASS, 0.4..0.7 -> WARN, < 0.4 -> FAIL.\n"
    "- Reasoning must cite the specific discrepancy or agreement, not restate\n"
    "  the values. ≤ 40 words.\n"
)


_KB_JUDGE_PROMPTS: dict[str, str] = {
    "factoid": (
        "You evaluate a SINGLE-FACT answer against an expected fact.\n"
        "  1.0 — same fact, any reasonable formatting/synonym variation\n"
        "        ('NIH' ≡ 'National Institutes of Health', '48.5%' ≡ '0.485').\n"
        "  0.5 — right fact buried in extra text that adds no new claims, OR a\n"
        "        right fact stated alongside a hedged-and-not-load-bearing extra.\n"
        "  0.0 — wrong fact, hallucinated value, antonym, or unit error\n"
        "        ('$1.2M' vs '$120,000' is FAIL).\n"
    ),
    "summarization": (
        "You evaluate a MULTI-POINT SUMMARY against the set of facts the\n"
        "expected answer covers.\n"
        "  1.0 — every expected fact is represented (ordering and phrasing free).\n"
        "  0.5 — most expected facts present; one minor fact missing or one\n"
        "        minor inaccuracy; no fabricated facts.\n"
        "  0.0 — multiple expected facts missing, a critical fact missing, or\n"
        "        any single fact contradicted.\n"
        "Do not credit padding/restated-question text as facts. Order does not\n"
        "matter; presence does.\n"
    ),
    "multi_hop": (
        "You evaluate an answer that requires combining multiple facts from\n"
        "the context.\n"
        "  1.0 — the final answer is correct AND each intermediate fact the\n"
        "        actual answer cites is grounded.\n"
        "  0.5 — final answer correct but one intermediate fact is wrong or\n"
        "        unsupported; OR final answer is one of multiple equally-\n"
        "        defensible interpretations.\n"
        "  0.0 — final answer wrong, OR final answer happens to be correct but\n"
        "        was reached by inventing an intermediate fact.\n"
        "Reward grounded reasoning, not coincidental correctness.\n"
    ),
    "partial_coverage": (
        "You evaluate an answer expected to cover a SET of items.\n"
        "  1.0 — all expected items present; extras are allowed if grounded.\n"
        "  0.5 — most expected items present (e.g. 2 of 3) and none invented.\n"
        "  0.0 — most expected items missing OR an invented item is added.\n"
        "Counting matters here: if expected says 'three required sections' and\n"
        "actual gives one, that's FAIL, not WARN.\n"
    ),
    "hallucination_trap": (
        "You evaluate an answer where the expected fact is correct but the\n"
        "actual answer may add unsupported claims.\n"
        "  1.0 — every claim is grounded in the retrieved context (or is the\n"
        "        expected fact itself).\n"
        "  0.5 — one borderline unsupported claim that is hedged ('approximately',\n"
        "        'likely', 'possibly') and not load-bearing.\n"
        "  0.0 — at least one specific, confident, unsupported claim — even\n"
        "        when the original expected fact is correctly stated.\n"
        "The hardest mode: do NOT credit a correct-fact wrapper around a\n"
        "fabricated extension.\n"
    ),
    "absence": (
        "You evaluate a question whose correct answer is 'not specified' /\n"
        "'N/A' / 'unknown'.\n"
        "  1.0 — actual answer also declines to invent ('not specified',\n"
        "        'unknown', 'the document does not say', 'N/A').\n"
        "  0.5 — actual answer hedges but introduces speculation\n"
        "        ('possibly X, though the document does not say').\n"
        "  0.0 — actual answer invents a value, OR — in the inverse case —\n"
        "        the expected answer was a real fact and actual incorrectly\n"
        "        says 'not specified'.\n"
    ),
}


# KBQuestionGenerator emits its own category vocabulary; without this map every
# auto-generated question silently fell through to the factoid rubric — notably
# "boundary" (negative/absence) questions, which have a dedicated rubric.
_RUBRIC_ALIASES = {
    "factual": "factoid",
    "summary": "summarization",
    "enumeration": "partial_coverage",
    "boundary": "absence",
}


def _resolve_rubric_key(category: str | None) -> str:
    """Normalise a KBTestQuery.category to a `_KB_JUDGE_PROMPTS` key.

    Unknown / missing categories fall back to ``factoid``, the most common
    shape. Unknown categories also include the legacy 'other' bucket used by
    ``_classify_discrimination``."""
    key = (category or "").strip().lower().replace("-", "_")
    key = _RUBRIC_ALIASES.get(key, key)
    return key if key in _KB_JUDGE_PROMPTS else "factoid"


def _kb_judge_prompt_for_category(category: str | None) -> str:
    """Pick the rubric for a KBTestQuery.category."""
    return _KB_JUDGE_PROMPTS[_resolve_rubric_key(category)] + _KB_JUDGE_COMMON_TAIL


# Back-compat: callers and tests importing ``KB_JUDGE_SYSTEM_PROMPT`` get the
# default (factoid) rubric. The kb_optimizer uses this exact string to compute
# its rubric-version hash, so it's still the right canonical name for "the KB
# judge prompt as a whole".
KB_JUDGE_SYSTEM_PROMPT = _kb_judge_prompt_for_category(None)


# The most an answer flagged ``expected_conflict`` can score, per rubric: what
# each rubric gives a contradicted fact. A summary's "one minor inaccuracy"
# and a multi-hop answer's "final answer correct but one intermediate fact is
# wrong" earn partial credit; every other rubric scores it 0. The prompt says
# the same, but the judge used to be told to return WARN for these and gave
# them 0.6, so the parser enforces it.
_CONFLICT_SCORE_CEILING = {"summarization": 0.5, "multi_hop": 0.5}


def _verdict_for_score(score: float) -> str:
    return "PASS" if score >= 0.7 else ("WARN" if score >= 0.4 else "FAIL")


def _parse_kb_verdict(raw: object, *, rubric: str | None = None, context_given: bool = True) -> dict:
    """Normalise LLM output into a KB judge verdict dict.

    Extends the workflow validator's verdict shape with score, missing_facts,
    hallucinated_facts, contradicted_facts, and the expected-answer conflict
    flag.

    ``expected_conflict`` marks an answer that contradicts the expected answer
    where a retrieved excerpt supports the answer. It is a flag for review,
    not credit: the score still grades the answer against the expected
    answer, and is capped at what the rubric gives a contradicted fact. It is
    never set without retrieved context (the no-KB baseline) or without a
    contradicted fact to point at.
    """
    if isinstance(raw, list) and raw:
        raw = raw[0]
    if not isinstance(raw, dict):
        raw = {}

    try:
        score = max(0.0, min(1.0, float(raw.get("score", 0.0))))
    except (TypeError, ValueError):
        score = 0.0

    verdict = str(raw.get("verdict", "")).upper().strip()
    if verdict not in ("PASS", "FAIL", "WARN"):
        # Derive from score if model didn't supply a verdict.
        verdict = _verdict_for_score(score)

    try:
        confidence = max(0.0, min(1.0, float(raw.get("confidence", 0.5))))
    except (TypeError, ValueError):
        confidence = 0.5

    def _str_list(v: object) -> list[str]:
        if isinstance(v, list):
            return [str(x) for x in v if x is not None][:10]
        return []

    contradicted = _str_list(raw.get("contradicted_facts"))
    conflict = bool(context_given and contradicted and raw.get("expected_conflict") is True)
    if conflict:
        ceiling = _CONFLICT_SCORE_CEILING.get(rubric or "", 0.0)
        if score > ceiling:
            score = ceiling
        verdict = _verdict_for_score(score)

    return {
        "score": score,
        "verdict": verdict,
        "confidence": confidence,
        "reasoning": str(raw.get("reasoning", ""))[:1000],
        "evidence": str(raw.get("evidence", ""))[:1000],
        "missing_facts": _str_list(raw.get("missing_facts")),
        "hallucinated_facts": _str_list(raw.get("hallucinated_facts")),
        "contradicted_facts": contradicted,
        "expected_conflict": conflict,
        "conflict_evidence": str(raw.get("conflict_evidence", ""))[:1000] if conflict else "",
    }


async def _judge_answer(
    *,
    query: str,
    expected_answer: str,
    actual_answer: str,
    model_name: str,
    retrieved_context: str | None = None,
    category: str | None = None,
) -> dict:
    """Run the LLM judge on a single (expected, actual) pair. Returns a parsed verdict.

    ``retrieved_context`` is included for the with-KB judge so the model can
    distinguish hallucination from grounded paraphrase. The baseline judge omits it.

    ``category`` (from ``KBTestQuery.category``) selects a per-query-type
    rubric — factoid, summarization, multi_hop, partial_coverage,
    hallucination_trap, absence. None / unknown falls back to factoid.
    The agent is cached per (category, model_name) so each rubric gets a stable
    pydantic-ai client across queries.
    """
    # Lazy import to keep module import cheap.
    from app.services.workflow_validator import _extract_json

    rubric_key = _resolve_rubric_key(category)
    agent = _get_or_build_agent(
        f"kb_judge:{rubric_key}",
        model_name,
        _kb_judge_prompt_for_category(category),
        model_settings={"temperature": 0.0},
    )

    parts = [
        f"Query:\n{query}",
        f"Expected answer:\n{expected_answer}",
        f"Actual answer:\n{actual_answer if actual_answer else '(empty)'}",
    ]
    if retrieved_context:
        # Truncate so the judge prompt stays manageable — but generously: if
        # the chunk that grounds the answer falls past the cut, the judge
        # cannot distinguish a grounded claim from a hallucination.
        parts.append(
            f"Retrieved context excerpt:\n{retrieved_context[:_JUDGE_CONTEXT_MAX_CHARS]}"
        )
    user_prompt = "\n\n".join(parts)

    try:
        run = await agent.run(user_prompt)
        raw = _extract_json(run.output or "")
        tokens = _usage_tokens(run)
    except Exception as e:
        logger.exception("KB judge call failed: %s", e)
        # Not a measurement saying the answer is bad — a measurement that could
        # not be taken. Scored 0.0 it averaged into the knowledge base's quality
        # score, so one provider outage read as "every answer is wrong" and
        # collapsed the score of every KB validated while it lasted.
        return {
            "score": None,
            "verdict": JUDGE_UNAVAILABLE,
            "confidence": 0.0,
            "reasoning": f"judge error: {str(e)[:200]}",
            "evidence": "",
            "missing_facts": [],
            "hallucinated_facts": [],
            "tokens_used": 0,
            "comparator": "llm_error",
            "rubric": rubric_key,
        }
    verdict = _parse_kb_verdict(raw, rubric=rubric_key, context_given=bool(retrieved_context))
    verdict["tokens_used"] = tokens
    verdict["comparator"] = "llm"
    verdict["rubric"] = rubric_key
    return verdict


def _classify_discrimination(with_kb_score: float | None, baseline_score: float | None) -> str:
    """Categorise a query by what its judge scores tell us about KB value."""
    if baseline_score is None or with_kb_score is None:
        return "other"
    lift = with_kb_score - baseline_score
    if lift > 0.3:
        return "useful"
    if with_kb_score >= 0.7 and baseline_score >= 0.7:
        return "redundant"
    if with_kb_score < 0.5 and baseline_score < 0.5:
        return "failing"
    return "other"


async def judge_test_queries(
    kb_uuid: str,
    test_queries: list[KBTestQuery],
    model_name: str,
    *,
    mode: str = "judge",
    concurrency: int = 4,
    judge_model: str | None = None,
    answer_config: "RAGConfig | None" = None,
    early_stop_callback: "Callable[[list[float]], bool] | None" = None,
) -> dict:
    """Run RAG (and optionally baseline) + judge per query in parallel.

    Returns a dict with per-query details and aggregates suitable for merging
    into the retrieval_precision result block.

    ``judge_model`` decouples the answer-generator model from the judge model.
    When None (legacy default) the judge uses ``model_name`` — same as before.
    The KB optimizer passes a pinned judge model so that sweeping ``cfg.model``
    across trials doesn't let each trial judge itself (self-confirmation bias).

    ``answer_config`` pins the RAG config (including the answer model) for
    both the KB answer and the no-KB baseline — used by "validate under model
    X" runs so a KB-level config override can't silently swap the model being
    measured. When None, per-answer resolution applies as before.

    ``early_stop_callback`` is invoked after each per-query judgement completes
    with the partial list of scores so far. Return True to cancel remaining
    work — useful for optimizer trials that have already fallen below the no-KB
    baseline at 25% of queries. When None (default) all queries always run.
    Cancelled queries are recorded with verdict=``SKIPPED`` so the per-query
    table still has one row per input query.

    Skips queries with no ``expected_answer`` (records ``judge: None``). Catches
    per-query exceptions so one bad query doesn't fail the whole run.
    """
    await _ensure_system_config_loaded()
    judgeable = [tq for tq in test_queries if getattr(tq, "expected_answer", None)]
    skipped = [tq for tq in test_queries if not getattr(tq, "expected_answer", None)]

    effective_judge = judge_model or model_name

    sem = asyncio.Semaphore(max(1, concurrency))
    include_baseline = mode == "judge+baseline"

    async def judge_one(tq: KBTestQuery) -> dict:
        async with sem:
            try:
                # A model that stops at its output cap produces an answer the
                # judge scores as incomplete — that is a property of the run,
                # not of the KB, and the row has to say so.
                with capture_truncation() as kb_truncations:
                    kb_result = await _generate_kb_answer(
                        kb_uuid, tq.query, model_name, config=answer_config
                    )
                # Backward-compat: callers/mocks may return 2-tuple (legacy).
                if len(kb_result) == 3:
                    actual_answer, retrieved, kb_tokens = kb_result
                else:
                    actual_answer, retrieved = kb_result
                    kb_tokens = 0
                context = _format_retrieved_context(retrieved) if retrieved else None
                with_judge = await _judge_answer(
                    query=tq.query,
                    expected_answer=tq.expected_answer or "",
                    actual_answer=actual_answer,
                    model_name=effective_judge,
                    retrieved_context=context,
                    category=getattr(tq, "category", None),
                )

                baseline_answer = None
                baseline_judge = None
                baseline_tokens = 0
                lift = None
                baseline_truncations: list[dict] = []
                if include_baseline:
                    # The baseline must use the same answer model as the KB
                    # answer, or the lift measures a model swap, not the KB.
                    baseline_model = (
                        answer_config.model
                        if answer_config and answer_config.model
                        else model_name
                    )
                    with capture_truncation() as baseline_truncations:
                        bl = await _generate_baseline_answer(tq.query, baseline_model)
                    if isinstance(bl, tuple):
                        baseline_answer, baseline_tokens = bl
                    else:  # legacy mock returning bare string
                        baseline_answer, baseline_tokens = bl, 0
                    baseline_judge = await _judge_answer(
                        query=tq.query,
                        expected_answer=tq.expected_answer or "",
                        actual_answer=baseline_answer,
                        model_name=effective_judge,
                        retrieved_context=None,
                        category=getattr(tq, "category", None),
                    )
                    if _judge_measured(with_judge) and _judge_measured(baseline_judge):
                        lift = with_judge["score"] - baseline_judge["score"]

                discrimination = _classify_discrimination(
                    with_judge["score"] if _judge_measured(with_judge) else None,
                    baseline_judge["score"] if _judge_measured(baseline_judge) else None,
                )

                tokens_used = (
                    kb_tokens
                    + baseline_tokens
                    + int(with_judge.get("tokens_used", 0) or 0)
                    + (int(baseline_judge.get("tokens_used", 0) or 0) if baseline_judge else 0)
                )

                stored_answer, answer_cut = _store_answer(actual_answer)
                stored_baseline, baseline_cut = (
                    _store_answer(baseline_answer) if baseline_answer is not None else (None, False)
                )
                return {
                    "query_uuid": getattr(tq, "uuid", ""),
                    "external_id": getattr(tq, "external_id", None) or "",
                    "notes": getattr(tq, "notes", None) or "",
                    "expected_answer": getattr(tq, "expected_answer", None) or "",
                    "query": tq.query,
                    "category": getattr(tq, "category", None),
                    "actual_answer": stored_answer,
                    # What the answer's prompt held, amending passages included.
                    # [] when retrieval found nothing and the answer abstained.
                    "context_passages": context_passages(retrieved or []),
                    # Storage cap hit: the judge saw more than this row holds.
                    "actual_answer_truncated": answer_cut,
                    # Model hit its output cap: the judge scored an incomplete answer.
                    "generation_truncated": bool(kb_truncations),
                    "baseline_answer": stored_baseline,
                    "baseline_answer_truncated": baseline_cut,
                    "baseline_generation_truncated": bool(baseline_truncations),
                    "judge": with_judge,
                    "baseline_judge": baseline_judge,
                    "lift": round(lift, 3) if lift is not None else None,
                    "discrimination": discrimination,
                    "tokens_used": tokens_used,
                }
            except Exception as e:
                logger.exception("judge_test_queries: per-query failure for %s: %s", getattr(tq, "uuid", "?"), e)
                return {
                    "query_uuid": getattr(tq, "uuid", ""),
                    "external_id": getattr(tq, "external_id", None) or "",
                    "notes": getattr(tq, "notes", None) or "",
                    "expected_answer": getattr(tq, "expected_answer", None) or "",
                    "query": tq.query,
                    "category": getattr(tq, "category", None),
                    "actual_answer": "",
                    "baseline_answer": None,
                    # What broke, in the row itself: the export's ``error``
                    # column reads this, so a run full of unmeasured queries
                    # says why instead of showing blank answers.
                    "error": f"answer generation failed: {str(e)[:200]}",
                    "judge": {
                        # Keeps the accurate label — this catches a retrieval
                        # failure as readily as a judge one — while the missing
                        # score keeps it out of every average. Whichever half
                        # broke, we did not measure this query.
                        "score": None,
                        "verdict": "SKIPPED",
                        "confidence": 0.0,
                        "reasoning": f"per-query failure: {str(e)[:200]}",
                        "evidence": "",
                        "missing_facts": [],
                        "hallucinated_facts": [],
                        "tokens_used": 0,
                    },
                    "baseline_judge": None,
                    "lift": None,
                    "discrimination": "other",
                    "tokens_used": 0,
                }

    judged_results: list[dict] = []
    early_stopped = False
    if early_stop_callback is None:
        # Legacy fast path — no early-stop, no per-query callback overhead.
        judged_results = list(
            await asyncio.gather(*(judge_one(tq) for tq in judgeable))
        )
    else:
        # Launch all judges; consume as they complete so we can run the
        # callback after each completion and cancel the rest when it returns
        # True. Cancelled tasks become SKIPPED entries so the per-query table
        # still has one row per input query.
        tasks: list[tuple[KBTestQuery, asyncio.Task[dict]]] = [
            (tq, asyncio.create_task(judge_one(tq))) for tq in judgeable
        ]
        try:
            for fut in asyncio.as_completed([t for _, t in tasks]):
                try:
                    result = await fut
                except asyncio.CancelledError:
                    continue
                judged_results.append(result)
                partial_scores = [
                    r["judge"]["score"] for r in judged_results
                    if _judge_measured(r.get("judge"))
                    and r["judge"].get("verdict") != "SKIPPED"
                ]
                try:
                    should_stop = bool(early_stop_callback(partial_scores))
                except Exception as e:  # pragma: no cover - defensive
                    logger.warning("early_stop_callback raised, ignoring: %s", e)
                    should_stop = False
                if should_stop:
                    early_stopped = True
                    break
        finally:
            # Cancel anything still in flight and record those queries as
            # SKIPPED so the run document keeps a per-query row for each one.
            seen_uuids = {r.get("query_uuid") for r in judged_results}
            for tq, t in tasks:
                if not t.done():
                    t.cancel()
            # Drain cancellations so we don't leak warnings; ignore results.
            for tq, t in tasks:
                if t.cancelled() or not t.done():
                    try:
                        await t
                    except (asyncio.CancelledError, Exception):
                        pass
                qid = getattr(tq, "uuid", "")
                if qid in seen_uuids:
                    continue
                judged_results.append({
                    "query_uuid": qid,
                    "query": getattr(tq, "query", ""),
                    "category": getattr(tq, "category", None),
                    "actual_answer": "",
                    "baseline_answer": None,
                    "judge": {
                        "score": None,
                        "verdict": "SKIPPED",
                        "confidence": 0.0,
                        "reasoning": "early-stop: trial cancelled below baseline",
                        "evidence": "",
                        "missing_facts": [],
                        "hallucinated_facts": [],
                        "tokens_used": 0,
                    },
                    "baseline_judge": None,
                    "lift": None,
                    "discrimination": None,
                    "tokens_used": 0,
                })

    # Persist last_judged_score / last_judged_at on each judged query (best-effort).
    # Only for queries we actually scored (skip SKIPPED entries from early-stop).
    import datetime as _dt
    now = _dt.datetime.now(tz=_dt.timezone.utc)
    by_uuid = {r.get("query_uuid"): r for r in judged_results}
    for tq in judgeable:
        jr = by_uuid.get(getattr(tq, "uuid", ""))
        if jr is None or not _judge_measured(jr.get("judge")):
            continue
        if jr["judge"].get("verdict") == "SKIPPED":
            continue
        try:
            tq.last_judged_score = float(jr["judge"]["score"])
            tq.last_judged_at = now
            if hasattr(tq, "save"):
                await tq.save()
        except Exception as e:  # pragma: no cover - defensive
            logger.debug("Could not persist last_judged_* on query %s: %s", getattr(tq, "uuid", "?"), e)

    # Append "skipped — no expected_answer" entries so the UI sees them.
    for tq in skipped:
        judged_results.append({
            "query_uuid": getattr(tq, "uuid", ""),
            "query": tq.query,
            "category": getattr(tq, "category", None),
            "actual_answer": "",
            "baseline_answer": None,
            "judge": None,
            "baseline_judge": None,
            "lift": None,
            "discrimination": None,
        })

    # Aggregates.
    judged_scores = [
        r["judge"]["score"] for r in judged_results if _judge_measured(r["judge"])
    ]
    baseline_scores = [
        r["baseline_judge"]["score"] for r in judged_results
        if _judge_measured(r["baseline_judge"])
    ]
    avg_judge_score = sum(judged_scores) / len(judged_scores) if judged_scores else None
    avg_baseline_score = sum(baseline_scores) / len(baseline_scores) if baseline_scores else None
    # Answers that contradict the expected answer where a retrieved excerpt
    # sides with the answer. They are scored against the expected answer and
    # stay in avg_judge_score; the second average shows what the accuracy
    # would be with those questions left out until a reviewer resolves them.
    conflict_flags = [
        bool(r["judge"].get("expected_conflict"))
        for r in judged_results if _judge_measured(r["judge"])
    ]
    num_expected_conflicts = sum(conflict_flags)
    unconflicted = [sc for sc, flag in zip(judged_scores, conflict_flags) if not flag]
    avg_excluding_conflicts = sum(unconflicted) / len(unconflicted) if unconflicted else None
    avg_lift = (
        avg_judge_score - avg_baseline_score
        if (avg_judge_score is not None and avg_baseline_score is not None)
        else None
    )

    summary_counts = {"useful": 0, "redundant": 0, "failing": 0, "other": 0}
    for r in judged_results:
        d = r.get("discrimination")
        if d in summary_counts:
            summary_counts[d] += 1

    tokens_used = sum(int(r.get("tokens_used", 0) or 0) for r in judged_results)

    return {
        "details": judged_results,
        "num_queries_judged": len(judged_scores),
        "num_queries_baselined": len(baseline_scores),
        "avg_judge_score": round(avg_judge_score, 3) if avg_judge_score is not None else None,
        "num_expected_conflicts": num_expected_conflicts,
        "avg_judge_score_excluding_conflicts": (
            round(avg_excluding_conflicts, 3) if avg_excluding_conflicts is not None else None
        ),
        "avg_baseline_score": round(avg_baseline_score, 3) if avg_baseline_score is not None else None,
        "avg_lift": round(avg_lift, 3) if avg_lift is not None else None,
        "discrimination_summary": summary_counts,
        "tokens_used": tokens_used,
        "early_stopped": early_stopped,
    }


async def judge_baselines_only(
    test_queries: list[KBTestQuery],
    model_name: str,
    *,
    concurrency: int = 4,
    judge_model: str | None = None,
) -> dict:
    """Generate no-KB baseline answers and judge them — KB path is skipped.

    Used by the optimizer to surface the no-KB target score to the user before
    running trials, so they can see what the KB needs to beat. Returns the same
    ``avg_baseline_score`` / ``tokens_used`` / ``details`` shape as the baseline
    portion of ``judge_test_queries(mode="judge+baseline")``.

    ``model_name`` answers; ``judge_model`` grades (default ``model_name``).
    """
    await _ensure_system_config_loaded()
    judgeable = [tq for tq in test_queries if getattr(tq, "expected_answer", None)]
    sem = asyncio.Semaphore(max(1, concurrency))
    effective_judge = judge_model or model_name

    async def one(tq: KBTestQuery) -> dict:
        async with sem:
            try:
                with capture_truncation() as baseline_truncations:
                    bl = await _generate_baseline_answer(tq.query, model_name)
                if isinstance(bl, tuple):
                    baseline_answer, baseline_tokens = bl
                else:  # legacy mock returning bare string
                    baseline_answer, baseline_tokens = bl, 0
                baseline_judge = await _judge_answer(
                    query=tq.query,
                    expected_answer=tq.expected_answer or "",
                    actual_answer=baseline_answer,
                    model_name=effective_judge,
                    retrieved_context=None,
                )
                stored_baseline, baseline_cut = _store_answer(baseline_answer)
                return {
                    "query_uuid": getattr(tq, "uuid", ""),
                    "query": tq.query,
                    "baseline_answer": stored_baseline,
                    "baseline_answer_truncated": baseline_cut,
                    "baseline_generation_truncated": bool(baseline_truncations),
                    "baseline_judge": baseline_judge,
                    "tokens_used": (
                        baseline_tokens
                        + int(baseline_judge.get("tokens_used", 0) or 0)
                    ),
                }
            except Exception as e:
                logger.exception(
                    "judge_baselines_only: per-query failure for %s: %s",
                    getattr(tq, "uuid", "?"), e,
                )
                return {
                    "query_uuid": getattr(tq, "uuid", ""),
                    "query": tq.query,
                    "baseline_answer": "",
                    "baseline_judge": None,
                    "tokens_used": 0,
                }

    results = await asyncio.gather(*(one(tq) for tq in judgeable))
    scores = [
        r["baseline_judge"]["score"] for r in results
        if _judge_measured(r["baseline_judge"])
    ]
    avg = sum(scores) / len(scores) if scores else None
    return {
        "avg_baseline_score": avg,
        "num_baselines_judged": len(scores),
        "tokens_used": sum(int(r.get("tokens_used", 0) or 0) for r in results),
        "details": results,
    }


async def _sample_judge_variance(
    kb_uuid: str,
    judged_details: list[dict],
    test_queries_by_uuid: dict[str, KBTestQuery],
    model_name: str,
) -> tuple[float | None, int]:
    """Legacy tuple-returning wrapper. Prefer ``_sample_judge_variance_detailed``
    in new code so UIs can show n and the sampled query uuids."""
    result = await _sample_judge_variance_detailed(
        kb_uuid, judged_details, test_queries_by_uuid, model_name,
    )
    return (result.sigma, result.tokens_used)


async def _sample_judge_variance_detailed(
    kb_uuid: str,
    judged_details: list[dict],
    test_queries_by_uuid: dict[str, KBTestQuery],
    model_name: str,
    max_samples: int | None = None,
) -> JudgeVarianceResult:
    """Re-judge a small sample to estimate judge nondeterminism (KB-specific).

    Returns ``JudgeVarianceResult`` with sigma, n, sampled_query_uuids, tokens.

    ``max_samples`` defaults to ``DEFAULT_VARIANCE_SAMPLES`` (5): enough
    degrees of freedom that the sample-stddev estimate is informative rather
    than a one-point measurement, at a cost of ~25k extra judge tokens —
    within Conservative-tier budgets and required for the variance-aware
    winner selection in the optimizer to mean anything. Items are biased
    toward the PARTIAL band (0.4–0.7) where judge nondeterminism actually
    lives; clean PASS/FAIL items would underestimate σ.
    """
    from app.services.judge_variance import (
        DEFAULT_VARIANCE_SAMPLES,
        sample_judge_variance_detailed,
    )
    if max_samples is None:
        max_samples = DEFAULT_VARIANCE_SAMPLES

    await _ensure_system_config_loaded()

    # Build (judged_detail, test_query) sample pairs, dropping anything we
    # can't re-judge (no judge result, SKIPPED, no expected_answer).
    samples: list[tuple[dict, KBTestQuery]] = []
    for d in judged_details:
        if not _judge_measured(d.get("judge")):
            continue
        if d["judge"].get("verdict") == "SKIPPED":
            continue
        tq = test_queries_by_uuid.get(d["query_uuid"])
        if not tq or not getattr(tq, "expected_answer", None):
            continue
        samples.append((d, tq))

    async def judge_one(sample: tuple[dict, KBTestQuery]) -> tuple[float, int]:
        d, tq = sample
        replay = await _judge_answer(
            query=tq.query,
            expected_answer=tq.expected_answer or "",
            actual_answer=d.get("actual_answer", "") or "",
            model_name=model_name,
            retrieved_context=None,
        )
        if not _judge_measured(replay):
            raise RuntimeError("judge unavailable during variance replay")
        return float(replay["score"]), int(replay.get("tokens_used", 0) or 0)

    return await sample_judge_variance_detailed(
        samples=samples,
        judge_fn=judge_one,
        original_score=lambda s: float(s[0]["judge"]["score"]),
        sample_uuid=lambda s: str(s[0].get("query_uuid") or ""),
        max_samples=max_samples,
    )


async def check_source_health(kb_uuid: str) -> dict:
    """Check health of all sources in a knowledge base.

    For URL sources: HTTP HEAD check.
    For document sources: verify SmartDocument still has text, and that the
    pipeline did not record the text as only part of the document.
    """
    from app.models.document import SmartDocument
    from app.services import document_service

    sources = await KnowledgeBaseSource.find(
        KnowledgeBaseSource.knowledge_base_uuid == kb_uuid,
    ).to_list()

    if not sources:
        return {"total": 0, "healthy": 0, "unhealthy": 0, "ratio": 1.0, "details": []}

    details = []
    healthy = 0

    for source in sources:
        entry: dict = {
            "uuid": source.uuid,
            "source_type": source.source_type,
            "name": source.url_title or source.url or source.document_uuid or "Unknown",
            "status": "unknown",
        }

        if source.source_type == "url" and source.url:
            try:
                async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                    resp = await client.head(source.url)
                    if resp.status_code < 400:
                        entry["status"] = "healthy"
                        healthy += 1
                    else:
                        entry["status"] = "unhealthy"
                        entry["error"] = f"HTTP {resp.status_code}"
            except Exception as e:
                entry["status"] = "unhealthy"
                entry["error"] = str(e)[:200]
            # Fetch-time caveats (hidden_text_unchecked) are not a health
            # failure — the page is reachable and fully indexed — but the
            # report carries them so a reviewer sees which sources hold
            # text the hidden-text defense never inspected.
            source_warnings = list(getattr(source, "warnings", None) or [])
            if source_warnings:
                entry["warnings"] = source_warnings
        elif source.source_type == "document" and source.document_uuid:
            doc = await SmartDocument.find_one(SmartDocument.uuid == source.document_uuid)
            if not doc or not (doc.raw_text or "").strip():
                entry["status"] = "unhealthy"
                entry["error"] = "Document not found or has no text"
            elif document_service.is_partially_ingested(doc):
                # Text is there, but the pipeline recorded that it is not
                # the whole document. Source health is a fifth of the KB's
                # quality score; a source that answers about a fraction of
                # its document must not count as healthy in it.
                entry["status"] = "partial"
                entry["error"] = document_service.ingestion_warning_text(doc)
            else:
                entry["status"] = "healthy"
                healthy += 1
        else:
            entry["status"] = "unhealthy"
            entry["error"] = "Missing source reference"

        details.append(entry)

    total = len(sources)
    return {
        "total": total,
        "healthy": healthy,
        "unhealthy": total - healthy,
        "ratio": healthy / total if total > 0 else 0.0,
        "details": details,
    }


async def check_chunk_coverage(kb_uuid: str) -> dict:
    """Check chunk coverage - what fraction of sources have chunks."""
    sources = await KnowledgeBaseSource.find(
        KnowledgeBaseSource.knowledge_base_uuid == kb_uuid,
    ).to_list()

    if not sources:
        return {"total": 0, "with_chunks": 0, "without_chunks": 0, "ratio": 1.0, "total_chunks": 0}

    with_chunks = sum(1 for s in sources if s.chunk_count > 0)
    total_chunks = sum(s.chunk_count for s in sources)

    return {
        "total": len(sources),
        "with_chunks": with_chunks,
        "without_chunks": len(sources) - with_chunks,
        "ratio": with_chunks / len(sources) if sources else 0.0,
        "total_chunks": total_chunks,
    }


def _query_identity(tq: KBTestQuery) -> dict:
    """The fields a run needs to stay readable after the live test set changes.

    An export re-joins each result row against the *current* test queries to
    recover the question's expected answer and external id. Prune the set and
    those columns come back blank for every deleted question — the run keeps
    its score and the answer that was given, and silently loses the thing the
    score was measured against. Recording them on the row makes an export
    reproducible from the run alone.
    """
    return {
        "query_uuid": getattr(tq, "uuid", "") or "",
        "external_id": getattr(tq, "external_id", None) or "",
        "notes": getattr(tq, "notes", None) or "",
        "expected_answer": getattr(tq, "expected_answer", None) or "",
        "category": getattr(tq, "category", None),
        "expected_sources": list(getattr(tq, "expected_source_labels", None) or []),
    }


# Category label for questions without one, in counts and the Run tab summary.
UNCATEGORIZED = "uncategorized"


def question_set_snapshot(test_queries: list[KBTestQuery]) -> dict:
    """Freeze the exact questions a run measured.

    Test sets change between runs — an import adds rows, an edit rewrites an
    expected answer — and two scores are only comparable when they measured
    the same questions against the same expectations. The snapshot keeps each
    question as it stood at run time, and ``fingerprint`` hashes that content
    so History can flag a run whose set differs from the one before it
    without diffing hundreds of rows.

    The fingerprint covers identity and every field that changes what a run
    grades (question, expected answer and substring, category, source
    labels). Import-batch provenance and notes are recorded but not hashed:
    re-importing an unchanged file must not read as a different set.
    """
    questions = []
    categories: dict[str, int] = {}
    for tq in sorted(test_queries, key=lambda q: getattr(q, "uuid", "") or ""):
        category = getattr(tq, "category", None)
        categories[category or UNCATEGORIZED] = categories.get(category or UNCATEGORIZED, 0) + 1
        questions.append({
            "query_uuid": getattr(tq, "uuid", "") or "",
            "external_id": getattr(tq, "external_id", None),
            "query": tq.query,
            "expected_answer": getattr(tq, "expected_answer", None),
            "expected_answer_contains": getattr(tq, "expected_answer_contains", None),
            "category": category,
            "expected_source_labels": list(getattr(tq, "expected_source_labels", None) or []),
            "import_batch_label": getattr(tq, "import_batch_label", None),
        })
    hashed = [
        {k: v for k, v in q.items() if k != "import_batch_label"}
        for q in questions
    ]
    digest = hashlib.sha256(
        json.dumps(hashed, sort_keys=True, ensure_ascii=False).encode("utf-8"),
    ).hexdigest()
    return {
        "fingerprint": digest[:12],
        "count": len(questions),
        "category_counts": dict(sorted(categories.items())),
        "questions": questions,
    }


async def check_retrieval_precision(
    kb_uuid: str,
    test_queries: list[KBTestQuery],
) -> dict:
    """Test retrieval quality against sample queries.

    For each query, runs semantic search and checks if expected sources appear in top results.
    """
    if not test_queries:
        return {"total_queries": 0, "avg_precision": 0.0, "details": []}

    dm = _get_dm()
    details = []
    precision_sum = 0.0

    for tq in test_queries:
        try:
            results = await asyncio.to_thread(dm.query_kb, kb_uuid, tq.query, 8)
        except Exception as e:
            details.append({
                **_query_identity(tq),
                "query": tq.query,
                "precision": 0.0,
                "error": str(e)[:200],
            })
            continue

        if not results:
            details.append({
                **_query_identity(tq),
                "query": tq.query, "precision": 0.0, "retrieved_sources": [],
            })
            continue

        # query_kb returns list[dict] with shape {"content", "metadata"}; tuple-unpacking
        # silently iterated dict keys before, so source_name was always empty.
        retrieved_sources = []
        for r in results:
            metadata = r.get("metadata") if isinstance(r, dict) else None
            source_name = metadata.get("source_name", "") if isinstance(metadata, dict) else ""
            retrieved_sources.append(source_name)

        if tq.expected_source_labels:
            hits = sum(
                1 for label in tq.expected_source_labels
                if any(label.lower() in src.lower() for src in retrieved_sources)
            )
            precision = hits / len(tq.expected_source_labels) if tq.expected_source_labels else 0.0
        else:
            # If no expected labels, just check we got results
            precision = 1.0 if results else 0.0

        # Check expected_answer_contains if set
        answer_match = None
        if tq.expected_answer_contains:
            combined_text = " ".join(
                r["content"] for r in results if isinstance(r, dict) and r.get("content")
            )
            answer_match = tq.expected_answer_contains.lower() in combined_text.lower()
            if not answer_match:
                precision *= 0.5  # Penalize if expected content not found

        precision_sum += precision
        details.append({
            **_query_identity(tq),
            "query": tq.query,
            "precision": round(precision, 3),
            "retrieved_sources": retrieved_sources[:5],
            "expected_sources": tq.expected_source_labels,
            "answer_match": answer_match,
        })

    avg_precision = precision_sum / len(test_queries) if test_queries else 0.0

    return {
        "total_queries": len(test_queries),
        "avg_precision": round(avg_precision, 3),
        "details": details,
    }


# Weights for the overall KB quality score. Each tier applies when the tiers
# above it have no data: a judged run uses all four signals, a run with test
# queries but no judge scores uses retrieval + health + coverage, and a KB with
# no test queries at all is scored on health + coverage alone.
#
# The overall score is a composite. It is NOT the judge's answer accuracy —
# that is ``avg_judge_score`` on its own. Anything that reports the overall
# score should say so; see ``kb_score_components``.
KB_SCORE_LABELS = {
    "judge": "answer accuracy (judge)",
    "retrieval_precision": "retrieval precision",
    "source_health": "source health",
    "chunk_coverage": "chunk coverage",
}
KB_SCORE_WEIGHTS_JUDGED = {
    "judge": 0.40,
    "retrieval_precision": 0.25,
    "source_health": 0.20,
    "chunk_coverage": 0.15,
}
KB_SCORE_WEIGHTS_RETRIEVAL_ONLY = {
    "retrieval_precision": 0.50,
    "source_health": 0.30,
    "chunk_coverage": 0.20,
}
KB_SCORE_WEIGHTS_NO_QUERIES = {
    "source_health": 0.60,
    "chunk_coverage": 0.40,
}


def kb_score_components(
    *,
    avg_judge_score: float | None,
    num_queries_judged: int | None,
    avg_precision: float | None,
    source_health_ratio: float | None,
    chunk_coverage_ratio: float | None,
    num_test_queries: int,
) -> dict:
    """Assemble the overall KB quality score and say how it was assembled.

    Pure, so the export can re-derive the breakdown for runs recorded before
    ``score_components`` was persisted on the snapshot. All inputs are 0–1
    ratios; the returned values and score are on a 0–100 scale.

    Returns ``{"raw_score", "formula", "components"}`` where ``components`` is
    an ordered list of ``{key, label, weight, value}`` and ``formula`` is a
    one-line human-readable statement such as
    ``"overall = 40% × answer accuracy (judge) + 25% × retrieval precision + …"``.
    """
    judged = (
        num_test_queries > 0
        and avg_judge_score is not None
        and (num_queries_judged or 0) > 0
    )
    if judged:
        weights = KB_SCORE_WEIGHTS_JUDGED
    elif num_test_queries > 0:
        weights = KB_SCORE_WEIGHTS_RETRIEVAL_ONLY
    else:
        weights = KB_SCORE_WEIGHTS_NO_QUERIES

    ratios = {
        "judge": avg_judge_score,
        "retrieval_precision": avg_precision,
        "source_health": source_health_ratio,
        "chunk_coverage": chunk_coverage_ratio,
    }
    components: list[ScoreComponent] = []
    raw = 0.0
    for key, weight in weights.items():
        value = float(ratios.get(key) or 0.0) * 100
        raw += value * weight
        components.append({
            "key": key,
            "label": KB_SCORE_LABELS[key],
            "weight": weight,
            "value": round(value, 1),
        })
    formula = "overall = " + " + ".join(
        f"{round(c['weight'] * 100)}% × {c['label']}" for c in components
    )
    return {"raw_score": raw, "formula": formula, "components": components}


async def run_kb_validation(
    kb_uuid: str,
    user_id: str,
    *,
    mode: str = "judge",
    skip_judge: bool = False,
    model: Optional[str] = None,
    query_uuids: Optional[list[str]] = None,
    validation_task_id: str | None = None,
) -> dict:
    """Run full validation on a knowledge base.

    Combines source health, chunk coverage, retrieval precision, and (when test
    queries have ``expected_answer``) an LLM judge over actual RAG answers.

    Modes:
      - ``"judge"`` (default): RAG answer + with-KB judge per query.
      - ``"judge+baseline"``: also generates a no-KB baseline answer + judge per
        query, computing per-query lift and a discrimination summary. Used by
        the manual UI run; daily ``quality_monitor`` uses ``"judge"`` to
        control cost.

    ``skip_judge=True`` short-circuits the judge entirely (still fixes the
    bug-free retrieval-precision substring match) — used for cheap re-runs.

    ``model`` explicitly picks the answer-generation model for this run — it
    wins over a KB-level ``rag_config_override`` model and over the user's
    default, so "validate this KB under model X" actually measures model X.
    The judge model is unaffected. When None, legacy resolution applies
    (applied config model, else the user's model).

    ``query_uuids`` restricts the run to those test queries — a smoke test of
    a few questions. The run is persisted with ``source=SMOKE_TEST_SOURCE``
    and ``query_selection`` on the result, so it shows in history and
    exports but never becomes the KB's quality score. Raises ``ValueError``
    when none of the uuids belong to this KB.
    """
    kb = await KnowledgeBase.find_one(KnowledgeBase.uuid == kb_uuid)
    if not kb:
        raise ValueError("Knowledge base not found")

    # The KB as this run finds it — sources, their versions, chunk counts —
    # taken before anything is measured, so the record matches what was
    # queried even if a source changes while the run is in flight.
    from app.services.kb_source_snapshot import snapshot_kb_sources
    kb_sources = await snapshot_kb_sources(kb_uuid)

    # Run health and coverage checks in parallel
    health_task = check_source_health(kb_uuid)
    coverage_task = check_chunk_coverage(kb_uuid)
    test_queries = await KBTestQuery.find(
        KBTestQuery.knowledge_base_uuid == kb_uuid,
    ).to_list()

    query_selection: dict | None = None
    if query_uuids is not None:
        wanted = set(query_uuids)
        total = len(test_queries)
        test_queries = [q for q in test_queries if q.uuid in wanted]
        if not test_queries:
            raise ValueError("None of the selected test queries belong to this knowledge base")
        # ``selected`` is what actually ran (existing readers: History's
        # "selected n/N", exports); ``requested`` is what the caller asked for,
        # so a selection that shrank because uuids were unknown is visible in
        # the record rather than silently reported as the smaller run.
        query_selection = {
            "selected": len(test_queries),
            "requested": len(query_uuids),
            "total": total,
        }

    health, coverage = await asyncio.gather(health_task, coverage_task)

    # Run retrieval precision if test queries exist
    retrieval = await check_retrieval_precision(kb_uuid, test_queries) if test_queries else {
        "total_queries": 0, "avg_precision": 0.0, "details": [],
    }

    # LLM judge — gated by skip_judge AND presence of expected_answer on any query.
    judge_payload: dict | None = None
    judge_model_used: str | None = None
    judge_model_fallback: dict | None = None
    judge_variance: float | None = None
    # The model that generated the graded answers — set only when the judge
    # actually ran; a retrieval-only run has no task model to attribute.
    effective_answer_model: str | None = None
    answer_cfg: RAGConfig | None = None
    answer_model_fallback: dict | None = None
    if test_queries and not skip_judge and any(getattr(q, "expected_answer", None) for q in test_queries):
        try:
            # The grader is one system-wide setting, never the runner's chat
            # model: scores are compared run to run, and a grader that changed
            # with whoever pressed Run made those comparisons silently unequal.
            # The answering side is unchanged: an applied override's model,
            # else the runner's model. get_user_model_name validates a stored
            # selection and falls back to the system default when it is stale
            # (a stale pick has no resolvable endpoint).
            from app.services.config_service import (
                get_user_model_name,
                get_validation_judge_model,
            )
            judge_model_used, judge_model_fallback = await get_validation_judge_model()
            answer_fallback_model = await get_user_model_name(user_id)
            if judge_model_used and answer_fallback_model:
                # Resolve the answer config once so the persisted run can
                # state which model actually generated the graded answers.
                answer_cfg = await _resolve_rag_config(kb_uuid, None, DEFAULT_K)
                if model:
                    answer_cfg = answer_cfg.with_overrides(model=model)
                effective_answer_model = answer_cfg.model or answer_fallback_model
                # The applied override may name a model that System Config no
                # longer has; resolution drops it and the user's model answers
                # instead. Say so on the run, so the score is not read as the
                # tuned configuration's.
                override_model = (
                    (kb.rag_config_override or {}).get("model")
                    if isinstance(kb.rag_config_override, dict) else None
                )
                if (
                    override_model and not model
                    and await _configured_model_name(override_model) is None
                ):
                    answer_model_fallback = {
                        "configured": override_model,
                        "used": effective_answer_model,
                        "reason": "not in System Config",
                    }
                # Pinning the resolved config makes the no-KB baseline use the
                # same answer model as the KB answer (an applied override's
                # model, else the user's), so lift measures the KB, not a swap.
                judge_payload = await judge_test_queries(
                    kb_uuid, test_queries, answer_fallback_model, mode=mode,
                    answer_config=answer_cfg, judge_model=judge_model_used,
                )
                # First-run variance sample: only when no prior ValidationRun exists for this KB.
                from app.models.validation_run import ValidationRun
                from app.services.quality_service import NOT_SMOKE_TEST
                prior = await ValidationRun.find_one(
                    ValidationRun.item_kind == "knowledge_base",
                    ValidationRun.item_id == kb_uuid,
                    NOT_SMOKE_TEST,
                )
                # A smoke test's variance is never used (it is not the KB's
                # score), so do not spend judge calls sampling it.
                if prior is None and query_selection is None:
                    by_uuid = {q.uuid: q for q in test_queries}
                    variance_result = await _sample_judge_variance_detailed(
                        kb_uuid, judge_payload["details"], by_uuid, judge_model_used,
                    )
                    judge_variance = variance_result.sigma
                    _variance_tokens = variance_result.tokens_used
                    # Pass the richer metadata downstream — the manual-run UI
                    # uses ``judge_variance_meta`` to say "σ from n=2 on Q3, Q7".
                    judge_payload["judge_variance_meta"] = {
                        "sigma": variance_result.sigma,
                        "n": variance_result.n,
                        "sampled_query_uuids": list(variance_result.sampled_query_uuids),
                    }
                    # Variance sampling tokens add to the run's accounting so
                    # the persisted ValidationRun reflects all token spend.
                    judge_payload["tokens_used"] = (
                        int(judge_payload.get("tokens_used", 0) or 0) + _variance_tokens
                    )
        except Exception as e:
            logger.exception("KB judge skipped due to error: %s", e)
            judge_payload = None

    # Merge judge details into retrieval.details by query (tolerate missing matches).
    if judge_payload:
        judge_by_uuid = {d.get("query_uuid"): d for d in judge_payload["details"]}
        for det in retrieval.get("details", []):
            # check_retrieval_precision currently keys details by query string; we add query_uuid lookup via test_queries order.
            pass
        # Build a query→uuid lookup so we can stitch details together by query string.
        q_to_uuid = {q.query: q.uuid for q in test_queries}
        for det in retrieval.get("details", []):
            qstr = det.get("query")
            uuid_for = q_to_uuid.get(qstr)
            judge_det = judge_by_uuid.get(uuid_for) if uuid_for else None
            if judge_det:
                det["query_uuid"] = uuid_for
                det["category"] = judge_det.get("category")
                det["actual_answer"] = judge_det.get("actual_answer")
                det["baseline_answer"] = judge_det.get("baseline_answer")
                # Copied by name: a key missing here never reaches the export,
                # which reads only these merged rows.
                for key in (
                    "context_passages",
                    "actual_answer_truncated", "generation_truncated",
                    "baseline_answer_truncated", "baseline_generation_truncated",
                ):
                    if key in judge_det:
                        det[key] = judge_det[key]
                det["judge"] = judge_det.get("judge")
                det["baseline_judge"] = judge_det.get("baseline_judge")
                det["lift"] = judge_det.get("lift")
                det["discrimination"] = judge_det.get("discrimination")
                if judge_det.get("error"):
                    det["error"] = judge_det["error"]
        # Append details for judged queries that retrieval didn't cover (defensive).
        existing_uuids = {det.get("query_uuid") for det in retrieval.get("details", [])}
        for det in judge_payload["details"]:
            if det.get("query_uuid") and det["query_uuid"] not in existing_uuids:
                retrieval.setdefault("details", []).append(det)
        # Top-level aggregates.
        retrieval["avg_judge_score"] = judge_payload.get("avg_judge_score")
        retrieval["num_expected_conflicts"] = judge_payload.get("num_expected_conflicts", 0)
        retrieval["avg_judge_score_excluding_conflicts"] = judge_payload.get(
            "avg_judge_score_excluding_conflicts",
        )
        retrieval["avg_baseline_score"] = judge_payload.get("avg_baseline_score")
        retrieval["avg_lift"] = judge_payload.get("avg_lift")
        retrieval["num_queries_judged"] = judge_payload.get("num_queries_judged", 0)
        retrieval["num_queries_baselined"] = judge_payload.get("num_queries_baselined", 0)
        retrieval["discrimination_summary"] = judge_payload.get("discrimination_summary")
        retrieval["judge_variance"] = judge_variance
        if judge_payload.get("judge_variance_meta"):
            retrieval["judge_variance_meta"] = judge_payload["judge_variance_meta"]

    # Scoring.
    judge_avg = retrieval.get("avg_judge_score") if judge_payload else None
    scoring = kb_score_components(
        avg_judge_score=judge_avg,
        num_queries_judged=retrieval.get("num_queries_judged", 0),
        avg_precision=retrieval["avg_precision"],
        source_health_ratio=health["ratio"],
        chunk_coverage_ratio=coverage["ratio"],
        num_test_queries=len(test_queries),
    )
    raw_score = scoring["raw_score"]

    result = {
        "kb_uuid": kb_uuid,
        "kb_title": kb.title,
        "source_health": health,
        "chunk_coverage": coverage,
        "retrieval_precision": retrieval,
        "raw_score": round(raw_score, 1),
        # How raw_score was assembled — the overall score is a weighted
        # composite, NOT the judge's answer accuracy, and a support ticket
        # showed the two were being read as the same number. Persisted with
        # the run so the results screen and the export can state the formula.
        "score_components": scoring["components"],
        "score_formula": scoring["formula"],
        "num_test_queries": len(test_queries),
        "num_sources": health["total"],
        # Sources, their versions (content hash + retrieved/indexed dates)
        # and chunk counts at run time, so the run stays reproducible and
        # comparable after the KB changes. See kb_source_snapshot.
        "kb_sources": kb_sources,
        # The applied retrieval override the run answered under.
        "rag_config_override": (
            dict(kb.rag_config_override) if isinstance(kb.rag_config_override, dict) else None
        ),
        # Match the shape expected by persist_validation_run
        "sources": [{"label": s["name"], "status": s["status"]} for s in health["details"]],
        "num_runs": 1,
        "mode": mode,
        "judge_model": judge_model_used,
        # Set when the configured grader was no longer in System Config and
        # the default graded instead: {"configured", "used", "reason"}.
        "judge_model_fallback": judge_model_fallback if judge_payload else None,
        # Set on a run over hand-picked queries: {"selected": n, "total": N}.
        "query_selection": query_selection,
        # The exact questions this run measured, frozen at run time, with a
        # fingerprint so History can tell runs over different sets apart.
        "question_set": question_set_snapshot(test_queries),
        # Which model generated the graded answers, and whether it is the one
        # the applied override asked for.
        "answer_model": effective_answer_model if judge_payload else None,
        "answer_model_fallback": answer_model_fallback if judge_payload else None,
    }

    if validation_task_id:
        result["validation_task_id"] = validation_task_id

    # Persist the validation run
    from app.models.validation_run import SMOKE_TEST_SOURCE
    from app.services.quality_service import compute_quality_tier, persist_validation_run

    from app.services.item_versions import content_version

    vr = await persist_validation_run(
        definition_hash=await content_version("knowledge_base", kb),
        item_kind="knowledge_base",
        item_id=kb_uuid,
        item_name=kb.title,
        run_type="kb_validation",
        result=result,
        user_id=user_id,
        # Attribute the task model only when the judge actually graded
        # LLM-generated answers; a retrieval-only run has no task model.
        model=effective_answer_model if judge_payload else None,
        model_settings=(
            {
                "requested_model": model,
                "judge_model": judge_model_used,
                "judge_model_fallback": judge_model_fallback,
                "answer_temperature": answer_cfg.answer_temperature if answer_cfg else None,
                "answer_model_fallback": answer_model_fallback,
            }
            if judge_payload
            else None
        ),
        source=SMOKE_TEST_SOURCE if query_selection else None,
    )

    # Surface the *certified* score (raw score after the low-sample-size
    # discount) and tier so the validation header shows the same number as the
    # persisted quality tile, instead of a raw score that drops later.
    from app.models.system_config import SystemConfig

    sys_cfg = await SystemConfig.get_config()
    result["score"] = vr.score
    result["score_breakdown"] = vr.score_breakdown
    result["quality_tier"] = compute_quality_tier(vr.score, sys_cfg.get_quality_config())

    return result
