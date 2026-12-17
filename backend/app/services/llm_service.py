"""LLM service  - provider classes and agent creation, ported from agents.py."""

import asyncio
import datetime
import logging
import random
import weakref
from email.utils import parsedate_to_datetime
from contextvars import ContextVar
from dataclasses import dataclass, replace as dataclass_replace
from typing import Iterator, Optional

import httpx
from contextlib import asynccontextmanager, contextmanager
from pydantic_ai.agent import Agent
from pydantic_ai.models.openai import OpenAIModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.profiles.openai import (
    OpenAIJsonSchemaTransformer,
    OpenAIModelProfile,
    openai_model_profile,
)
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.tools import RunContext

from app.utils.encryption import decrypt_value

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Agent caches  - prevent context leaks across requests
# ---------------------------------------------------------------------------
_chat_agent_cache: dict[str, Agent] = {}
_extraction_agent_cache: dict[str, Agent] = {}
_rag_agent_cache: dict[str, Agent] = {}
_prompt_agent_cache: dict[str, Agent] = {}


def clear_agent_caches():
    """Clear all cached agents so config changes (API keys, endpoints) take effect."""
    _chat_agent_cache.clear()
    _extraction_agent_cache.clear()
    _rag_agent_cache.clear()
    _prompt_agent_cache.clear()
    # The judge services keep their own agent caches and import llm_service, so
    # clear them via lazy import to avoid a circular import at module load.
    try:
        from app.services import kb_validation_service
        kb_validation_service._agent_cache.clear()
    except Exception:
        logger.warning("Could not clear kb_validation agent cache", exc_info=True)
    try:
        from app.services import extraction_judge
        extraction_judge._agent_cache.clear()
    except Exception:
        logger.warning("Could not clear extraction_judge agent cache", exc_info=True)


# ---------------------------------------------------------------------------
# Per-event-loop HTTP client
# ---------------------------------------------------------------------------
# One shared httpx.AsyncClient per event loop, reused across every LLM call on
# that loop. Why per-loop instead of per-call or process-wide:
#   * pydantic-ai's process-wide `cached_async_http_client` is shared across ALL
#     loops. The workflow MultiTaskNode runs each task via run_sync() on its own
#     ThreadPoolExecutor thread (each thread gets its own event loop), so reusing
#     one client's connection pool across loops raises "bound to a different
#     event loop", which the OpenAI SDK re-wraps as a zero-token "Connection
#     error" (#455).
#   * The first fix for #455 built a fresh client on EVERY call. But run_sync
#     reuses one long-lived loop per worker thread, so those per-call clients —
#     never closed — piled their connection pools + sockets onto that live loop
#     until the process hit `[Errno 24] Too many open files` (prod incident
#     2026-06-03, Sentry 7517108223; the AutoReconnect surfaced on the healthy
#     Mongo singleton, the victim, not the cause).
# Caching one client per loop gives both properties: never shared across loops
# (event-loop safe) and bounded to the small number of live loops. The
# WeakKeyDictionary drops a loop's entry once the loop is garbage-collected
# (e.g. when a workflow's ThreadPoolExecutor thread exits), letting its client —
# and the file descriptors it holds — be reclaimed.
_loop_http_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient]" = (
    weakref.WeakKeyDictionary()
)


# ---------------------------------------------------------------------------
# 429 backoff
# ---------------------------------------------------------------------------
# The gateway caps requests per minute per key, and that cap is shared by
# everything on the deployment at once — interactive chat, extraction, and a
# KB tuning run fanning out answer+judge calls. The OpenAI SDK's own retry is
# built for momentary blips: two retries ~0.4s apart (Sentry
# VANDALIZER-BACKEND-2T shows all three attempts inside 400ms), which against a
# per-*minute* window is three knocks on the same closed door. This transport
# sits under every provider's client (all of them share _get_loop_http_client)
# and waits for the window to move instead: it honours Retry-After when the
# gateway sends one, otherwise backs off exponentially with jitter, and on
# exhaustion hands the *real* 429 back to the SDK — so callers still see
# ModelHTTPError(429) and their existing handling, not a "Connection error".
RATE_LIMIT_MAX_ATTEMPTS = 6
RATE_LIMIT_BASE_WAIT_SECONDS = 2.0
RATE_LIMIT_MAX_WAIT_SECONDS = 30.0      # cap on the exponential fallback
RATE_LIMIT_MAX_RETRY_AFTER_SECONDS = 60.0  # cap on an honoured Retry-After


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """Seconds the gateway asked us to wait, from Retry-After (delta or HTTP-date)."""
    header = response.headers.get("retry-after")
    if not header:
        return None
    try:
        return max(0.0, float(header))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(header)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    return max(0.0, (when - datetime.datetime.now(datetime.timezone.utc)).total_seconds())


class RateLimitRetryTransport(httpx.AsyncBaseTransport):
    """Retry 429s with Retry-After / exponential backoff; pass everything else through.

    Only 429 is handled here. 5xx and connection errors already get the SDK's
    short retry, which is the right shape for them. The final attempt's 429 is
    returned, not raised, so the SDK raises its own RateLimitError and
    pydantic-ai its ModelHTTPError(429) exactly as before.
    """

    def __init__(
        self,
        wrapped: httpx.AsyncBaseTransport,
        *,
        max_attempts: int = RATE_LIMIT_MAX_ATTEMPTS,
        base_wait: float = RATE_LIMIT_BASE_WAIT_SECONDS,
        max_wait: float = RATE_LIMIT_MAX_WAIT_SECONDS,
    ):
        self.wrapped = wrapped
        self.max_attempts = max(1, max_attempts)
        self.base_wait = base_wait
        self.max_wait = max_wait

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        for attempt in range(1, self.max_attempts + 1):
            response = await self.wrapped.handle_async_request(request)
            if response.status_code != 429 or attempt == self.max_attempts:
                return response
            wait = _retry_after_seconds(response)
            if wait is None:
                wait = min(self.max_wait, self.base_wait * 2 ** (attempt - 1))
            else:
                wait = min(RATE_LIMIT_MAX_RETRY_AFTER_SECONDS, wait)
            wait += random.uniform(0, 1)  # de-synchronise concurrent callers
            await response.aclose()
            logger.warning(
                "LLM gateway rate-limited (429) by %s — waiting %.1fs before attempt %d/%d",
                request.url.host, wait, attempt + 1, self.max_attempts,
            )
            await asyncio.sleep(wait)
        raise AssertionError("unreachable")  # pragma: no cover

    async def aclose(self) -> None:
        await self.wrapped.aclose()

    async def __aenter__(self) -> "RateLimitRetryTransport":
        await self.wrapped.__aenter__()
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.wrapped.__aexit__(*exc_info)


def _get_loop_http_client() -> httpx.AsyncClient:
    """Return the httpx.AsyncClient bound to the current event loop, creating it
    on first use. Reused across calls so we never leak a client per call."""
    from app.config import Settings

    read_timeout = max(30, Settings().workflow_llm_timeout_seconds)
    # Mirror pydantic-ai's own run_sync() loop resolution so we key off the exact
    # loop the request will run on.
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    client = _loop_http_clients.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            transport=RateLimitRetryTransport(httpx.AsyncHTTPTransport()),
            timeout=httpx.Timeout(read_timeout, connect=10.0),
        )
        _loop_http_clients[loop] = client
    return client


async def aclose_loop_http_client() -> None:
    """Close and drop the pooled httpx client bound to the running loop.

    The per-loop cache relies on the loop being garbage-collected to release a
    client's sockets/FDs. That's fine for the web server's long-lived loop and
    for workflow worker-thread loops (which exit), but Celery tasks build a
    *fresh* loop per run and ``loop.close()`` does NOT close the httpx client —
    so every background LLM task would leak a client and its sockets until GC,
    re-creating the recurring ``[Errno 24] Too many open files`` exhaustion.
    Call this just before tearing such a loop down to release them eagerly.
    """
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        return
    client = _loop_http_clients.pop(loop, None)
    if client is not None and not client.is_closed:
        await client.aclose()


# ---------------------------------------------------------------------------
# RAG deps dataclass
# ---------------------------------------------------------------------------

@dataclass
class RagDeps:
    doc_manager: object  # DocumentManager instance
    user_id: str
    documents: list  # list of SmartDocument


# ---------------------------------------------------------------------------
# Provider classes
# ---------------------------------------------------------------------------

class InsightAIProvider(OpenRouterProvider):
    """Custom OpenRouter provider for UIdaho Insight AI server."""

    def __init__(self, api_key: str, endpoint: Optional[str] = None,
                 http_client: Optional[httpx.AsyncClient] = None):
        self._endpoint = endpoint
        # Passing a dedicated http_client makes pydantic-ai build a per-instance
        # AsyncOpenAI rather than fall back to the process-wide
        # cached_async_http_client. The shared cached client is unsafe under the
        # workflow MultiTaskNode, whose ThreadPoolExecutor runs each task on its
        # own event loop — reusing one client's connection pool across loops
        # raises "bound to a different event loop", surfacing as a zero-token
        # "Connection error".
        if http_client is not None:
            super().__init__(api_key=api_key, http_client=http_client)
        else:
            super().__init__(api_key=api_key)

    @property
    def name(self) -> str:
        return 'openai'

    @property
    def base_url(self) -> str:
        if hasattr(self, "_endpoint") and self._endpoint:
            return self._endpoint
        return "https://api.openai.com/v1"

    def model_profile(self, model_name: str) -> Optional[ModelProfile]:
        if "/" not in model_name:
            profile = openai_model_profile(model_name)
            return OpenAIModelProfile(
                json_schema_transformer=OpenAIJsonSchemaTransformer
            ).update(profile)
        return super().model_profile(model_name)


class OllamaProvider(OpenRouterProvider):
    """Provider for Ollama API-compatible servers."""

    def __init__(self, api_key: str, endpoint: str,
                 http_client: Optional[httpx.AsyncClient] = None):
        self._endpoint = endpoint
        if http_client is not None:
            super().__init__(api_key=api_key, http_client=http_client)
        else:
            super().__init__(api_key=api_key)

    @property
    def name(self) -> str:
        return 'openai'

    @property
    def base_url(self) -> str:
        if hasattr(self, "_endpoint") and self._endpoint:
            if not self._endpoint.endswith("/v1") and not self._endpoint.endswith("/api/v1"):
                return self._endpoint.rstrip("/") + "/v1"
            return self._endpoint
        return "http://localhost:11434/v1"

    def model_profile(self, model_name: str) -> Optional[ModelProfile]:
        profile = openai_model_profile(model_name)
        return OpenAIModelProfile(
            json_schema_transformer=OpenAIJsonSchemaTransformer
        ).update(profile)


class VLLMProvider(OpenRouterProvider):
    """Provider for VLLM API-compatible servers."""

    def __init__(self, api_key: str, endpoint: str,
                 http_client: Optional[httpx.AsyncClient] = None):
        self._endpoint = endpoint
        if http_client is not None:
            super().__init__(api_key=api_key, http_client=http_client)
        else:
            super().__init__(api_key=api_key)

    @property
    def name(self) -> str:
        return 'openai'

    @property
    def base_url(self) -> str:
        if hasattr(self, "_endpoint") and self._endpoint:
            if not self._endpoint.endswith("/v1"):
                return self._endpoint.rstrip("/") + "/v1"
            return self._endpoint
        return "http://localhost:8000/v1"

    def model_profile(self, model_name: str) -> Optional[ModelProfile]:
        if "/" not in model_name:
            profile = openai_model_profile(model_name)
            base = OpenAIModelProfile(
                json_schema_transformer=OpenAIJsonSchemaTransformer
            ).update(profile)
        else:
            base = super().model_profile(model_name)
        if base is None:
            return base
        # JSON-schema output is a property of the *server*, not the model
        # family. vLLM enforces `response_format: {"type": "json_schema"}` via
        # guided decoding for every model it serves, but the profile inherited
        # above answers for the family's own hosted API instead: a slash-named
        # model ("Qwen/Qwen3-32B") falls through to OpenRouter's family map to
        # `qwen_model_profile`, whose ModelProfile leaves
        # `supports_json_schema_output` at its False default. pydantic-ai then
        # refuses NativeOutput with "Native structured output is not supported
        # by this model.", so every extraction against a vLLM model registered
        # under its HuggingFace repo name failed while the same weights
        # registered under a bare name worked (prod incident 2026-09-03).
        # Bare names already resolved to True here, so this only widens.
        return dataclass_replace(
            base,
            supports_json_schema_output=True,
            supports_json_object_output=True,
        )


# ---------------------------------------------------------------------------
# Sync helpers  - used in Celery workers & extraction engine
# ---------------------------------------------------------------------------

def _get_model_config_sync(model_name: str, system_config_doc: dict | None = None) -> Optional[dict]:
    """Get model config from a pre-fetched SystemConfig document (sync context)."""
    if system_config_doc and system_config_doc.get("available_models"):
        for model in system_config_doc["available_models"]:
            if model.get("name") == model_name:
                return model
    return None


def _get_model_endpoint_sync(model_name: str, system_config_doc: dict | None = None) -> str:
    """Get the endpoint URL for a model (sync context)."""
    model_config = _get_model_config_sync(model_name, system_config_doc)
    if model_config:
        endpoint = model_config.get("endpoint", "").strip()
        if endpoint:
            return endpoint
    if system_config_doc and system_config_doc.get("llm_endpoint"):
        return system_config_doc["llm_endpoint"]
    return ""


SUPPORTED_PROTOCOLS = ("openai", "ollama", "vllm", "anthropic", "openrouter", "google")


def detect_api_protocol(model_name: str, model_config: Optional[dict] = None) -> str:
    """Detect API protocol based on model name and configuration."""
    if model_config and model_config.get("api_protocol"):
        protocol = model_config.get("api_protocol", "").strip().lower()
        if protocol in SUPPORTED_PROTOCOLS:
            return protocol

    model_lower = model_name.lower()
    if model_name.startswith("openrouter/"):
        return "openrouter"
    if "openai/" in model_name or model_name.startswith("gpt-") or "claude" in model_lower:
        return "openai"
    # Gemini routes to the native Google (google-genai) integration. Without
    # this guard a bare name like "gemini-2.5-flash" would fall through to the
    # bare-name branch below and be treated as a local Ollama model.
    if model_lower.startswith("gemini") or "gemini" in model_lower:
        return "google"
    if "/" not in model_name and not model_name.startswith("http"):
        return "ollama"
    if "vllm" in model_lower or model_name.startswith("vllm/"):
        return "vllm"
    return "openai"


def get_model_api_protocol(model_name: str, system_config_doc: dict | None = None) -> str:
    """Public helper to determine API protocol for a model."""
    model_config = _get_model_config_sync(model_name, system_config_doc)
    return detect_api_protocol(model_name, model_config)


def model_supports_structured_output(
    model_name: str, system_config_doc: dict | None = None,
) -> bool:
    """Whether the admin's per-model "supports structured output" toggle is on.

    The flag was written by the model editor and read by nothing on the
    extraction path, so switching it off did not change how extraction asked
    for structured output — it only reshaped the tuning candidate list. It is
    the escape hatch an admin reaches for when a server rejects schema-enforced
    output, so it has to gate the request itself. Defaults to True for models
    saved before the flag existed.
    """
    model_config = _get_model_config_sync(model_name, system_config_doc)
    if not model_config:
        return True
    return model_config.get("supports_structured", True) is not False


def use_native_structured_output(
    model_name: str, system_config_doc: dict | None = None,
) -> bool:
    """Whether an agent for this model should ask for schema-enforced output.

    The single source of truth for that decision. The extraction engine makes
    the call for real work and the admin "Test" button makes it to probe, and
    those two must not drift: a diagnostic that reimplements the rule can go
    green on a configuration the engine then fails on, which is exactly the
    failure this function exists to prevent.
    """
    return (
        get_model_api_protocol(model_name, system_config_doc) == "vllm"
        and model_supports_structured_output(model_name, system_config_doc)
    )


def unwrap_model_base_url(model) -> Optional[str]:
    """The base URL a built model will actually dial, through our wrappers.

    ``Model.base_url`` is a property that defaults to None on the base class,
    so it resolves on ``MeteredModel``/``RetryingModel`` themselves rather than
    falling through ``WrapperModel.__getattr__`` to the provider underneath —
    reading it off the wrapper reports None, not the URL. Unwrap first.

    Worth surfacing because the stored endpoint is not the dialed one: the
    vLLM and Ollama providers append "/v1" when it is missing and the
    OpenAI/InsightAI provider uses the value verbatim, so the same saved
    endpoint means different URLs depending on the protocol dropdown.
    """
    seen = 0
    while getattr(model, "wrapped", None) is not None and seen < 10:
        model = model.wrapped
        seen += 1
    url = getattr(model, "base_url", None)
    return str(url) if url else None


def _looks_like_missing_route(body) -> bool:
    """Whether a 404 body is a web framework's "no such path", not an API's
    "no such model / deployment / endpoint for this model"."""
    if body is None or body == "" or body == {}:
        return True
    if isinstance(body, dict):
        # FastAPI / Starlette's default, and nothing else in the body.
        return set(body) == {"detail"} and str(body["detail"]).strip().lower() == "not found"
    text = str(body).strip().lower()
    return (
        text in ("not found", "404 not found", "404 page not found")  # Go net/http, nginx
        or text.startswith("<")  # an HTML error page
        or text.startswith("cannot post")  # Express
    )


def is_endpoint_path_not_found(exc: BaseException) -> bool:
    """True when ``exc`` is a 404 for the URL path, not for the model name.

    Both come back as ``ModelHTTPError(status_code=404)``, and pydantic-ai's
    message always contains ``model_name: …``, so the message text can't tell
    them apart. The body can — but only by matching what a missing *route*
    looks like (FastAPI's bare ``{'detail': 'Not Found'}``, Go's or nginx's
    "404 page not found", an HTML page, Express's "Cannot POST …", or nothing
    at all). Model 404s are worded too many ways to recognize by absence of a
    word: OpenRouter says "No endpoints found for …", Azure
    ``DeploymentNotFound``. That bare ``{'detail': 'Not Found'}`` is what an
    OpenAI-protocol endpoint saved without its ``/v1`` produces — the
    provider dials it verbatim (Sentry 7719925573:
    ``POST https://mindrouter.uidaho.edu/chat/completions`` → 404).
    """
    from pydantic_ai.exceptions import ModelHTTPError

    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ModelHTTPError):
            return current.status_code == 404 and _looks_like_missing_route(current.body)
        current = current.__cause__ or current.__context__
    return False

def resolve_thinking_enabled(
    agent_model: str,
    thinking_override: Optional[bool] = None,
    system_config_doc: dict | None = None,
) -> bool:
    """Resolve the effective thinking preference for a model call."""
    if thinking_override is not None:
        return thinking_override
    model_config = _get_model_config_sync(agent_model, system_config_doc)
    return bool(model_config.get("thinking", False)) if model_config else False


def _positive_int(value) -> Optional[int]:
    """Coerce a config value to a positive int, or None if unset/invalid."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _temperature(value) -> Optional[float]:
    """Coerce a config value to a usable temperature, or None if unset/invalid.

    Deliberately *not* written as ``value or default``: ``0.0`` is falsy and is
    also the whole reason the setting exists (deterministic extraction and
    citations), so a truthiness check would silently discard the one value an
    admin most wants. Out-of-range values are dropped rather than clamped —
    providers reject them, and dropping keeps requests working instead of
    failing every call until someone notices.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    t = float(value)
    return t if 0.0 <= t <= 2.0 else None


def build_thinking_model_settings(
    agent_model: str,
    thinking_override: Optional[bool] = None,
    system_config_doc: dict | None = None,
) -> dict:
    """Build ModelSettings that explicitly enable/disable thinking for the request.

    pydantic-ai's unified `thinking` setting only fires when the profile's
    `supports_thinking` flag is true. The default `openai_model_profile` sets
    that to false for most model names (including Qwen, DeepSeek-R1, etc.), so
    the unified setting alone is silently ignored. We therefore also send the
    provider-native extra_body signal:
      - vLLM/OpenAI-compatible: `chat_template_kwargs.enable_thinking` (this is
        what Qwen3, DeepSeek-R1, etc. read when served via vLLM — safe
        unknown-field passthrough on most OpenAI-compatible gateways)
      - Ollama: `think`
    We skip `chat_template_kwargs` for any external (third-party hosted)
    OpenAI-compatible API — the canonical OpenAI API, Google's Gemini
    compatibility endpoint, Azure, etc. all validate strictly and reject
    unknown fields (Gemini returns a 400 "Unknown name chat_template_kwargs").
    These providers expose reasoning via the unified `thinking` setting instead.
    The skip keys off the `external` flag, not the literal api_protocol string,
    so it holds even when the admin leaves the protocol on Auto-detect.
    """
    thinking_enabled = resolve_thinking_enabled(agent_model, thinking_override, system_config_doc)
    model_config = _get_model_config_sync(agent_model, system_config_doc)
    # Use the raw configured protocol, not the name-based auto-detect — the
    # detect fallback picks "ollama" for any bare model name, which then drops
    # the chat_template_kwargs signal for Qwen3 on vLLM-backed endpoints.
    raw_protocol = (model_config.get("api_protocol", "") if model_config else "").strip().lower()
    is_external = bool(model_config and model_config.get("external", False))
    # Native Gemini (google-genai) uses GoogleModelSettings and honors the
    # unified `thinking` setting; a stray chat_template_kwargs would be forwarded
    # as extra_body and rejected. Treat a gemini model as google even when the
    # admin left the protocol on auto-detect. Scoped to gemini names only, so the
    # bare-name → vLLM path below still gets its chat_template_kwargs signal.
    is_google = raw_protocol == "google" or (
        not raw_protocol and detect_api_protocol(agent_model, model_config) == "google"
    )

    settings: dict = {"thinking": thinking_enabled}
    extra_body: dict = {}
    if raw_protocol == "ollama":
        extra_body["think"] = thinking_enabled
    elif raw_protocol in ("anthropic", "openrouter") or is_google:
        # Native providers (Anthropic, Google Gemini) expose thinking via
        # pydantic-ai's unified `thinking` setting, which their model profiles
        # honor. OpenRouter routes to whatever backend the model lives on, which
        # has its own thinking mechanism; passing vLLM-style chat_template_kwargs
        # through any of these is unsafe (strict extra-field validation).
        pass
    elif is_external:
        # Third-party hosted OpenAI-compatible APIs (OpenAI, Google/Gemini,
        # Azure, ...) validate strictly and reject unknown fields like
        # chat_template_kwargs; they expose reasoning via the unified `thinking`
        # setting instead. Keying off `external` (not the literal protocol
        # string) catches the auto-detect case where the admin left the
        # protocol blank — which is exactly how Gemini gets misconfigured.
        pass
    else:
        # vllm, openai-internal (e.g. InsightAI), or auto-detect internal:
        # all are self-hosted OpenAI-compatible servers that may be serving
        # Qwen/DeepSeek/other thinking models via vLLM. chat_template_kwargs is
        # the Qwen3-style control and passes through unknown-field-tolerant
        # gateways.
        extra_body["chat_template_kwargs"] = {"enable_thinking": thinking_enabled}
    if extra_body:
        settings["extra_body"] = extra_body

    # --- Output cap -----------------------------------------------------------
    # Without an explicit cap, a model on a large context window can spend the
    # entire remaining budget "reasoning" and never emit a final answer. Cap
    # generation at the response reserve the budgeter already carves out of the
    # window, so input-trimming and output length stay consistent (they share one
    # window). A per-model `response_reserve_tokens` raises it for long-output or
    # long-thinking models, at the cost of input room.
    from app.config import Settings
    from app.services.context_budget import resolve_context_window, resolve_response_reserve
    window = resolve_context_window(agent_model, model_config)
    reserve = resolve_response_reserve(window, model_config)
    # Thinking models need headroom so reasoning can't consume the whole cap.
    max_out = max(reserve, 2048) if thinking_enabled else reserve
    settings["max_tokens"] = max_out

    # For Anthropic thinking, the API requires max_tokens > thinking.budget_tokens.
    # Bound reasoning to ~half the cap so an answer always has room. (Gemini bills
    # thinking separately; vLLM/Qwen has no separate budget, so max_tokens alone
    # bounds them.)
    if thinking_enabled and raw_protocol == "anthropic":
        settings["anthropic_thinking"] = {"type": "enabled", "budget_tokens": max(1024, max_out // 2)}

    # --- Request timeout ------------------------------------------------------
    # Per-model override, else the system default. Setting it in model_settings
    # applies per-request across every provider — including the external
    # OpenAI/OpenRouter branches whose AsyncOpenAI client would otherwise be
    # pinned to a fixed timeout the admin can't change.
    timeout_override = _positive_int(model_config.get("request_timeout_seconds")) if model_config else None
    settings["timeout"] = float(timeout_override or Settings().workflow_llm_timeout_seconds)

    # --- Sampling temperature -------------------------------------------------
    # Only sent when an admin configured one, so unconfigured models keep their
    # provider default and nothing changes for existing deployments. Setting it
    # here means it reaches every path that builds an agent — chat, extraction,
    # workflows — rather than one caller remembering to pass it.
    temperature = _temperature(model_config.get("temperature")) if model_config else None
    if temperature is not None:
        settings["temperature"] = temperature

    return settings


# ---------------------------------------------------------------------------
# Output-truncation capture
# ---------------------------------------------------------------------------
# A model that stops because it hit `max_tokens` returns finish_reason="length"
# and a partial answer. Nothing about the response *content* says so, which is
# how a workflow could hand back a report that stops mid-sentence and still
# report success. Detection lives at the MeteredModel chokepoint (every LLM call
# in the app goes through it) and is published through a contextvar sink, the
# same pattern metering uses: the call sites that care about truncation are far
# above the layer that can see it.
#
# Workflow nodes run on a ThreadPoolExecutor with a *copied* context per node,
# so a sink opened inside a node collects only that node's calls.

_truncation_sink: ContextVar[Optional[list]] = ContextVar(
    "llm_truncation_sink", default=None
)


@contextmanager
def capture_truncation() -> Iterator[list[dict]]:
    """Collect output-truncation events from LLM calls made inside the block.

    Yields the list the events land in; each entry is
    ``{"model": str | None, "max_tokens": int | None}``. Nested captures are
    independent — the innermost open sink receives the event.
    """
    sink: list[dict] = []
    token = _truncation_sink.set(sink)
    try:
        yield sink
    finally:
        _truncation_sink.reset(token)


class TruncationAttempt:
    """The truncation events of one attempt; see :func:`truncation_attempt`."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.discarded = False

    def discard(self) -> None:
        """Drop this attempt's events: its output is not the one being returned."""
        self.discarded = True


@contextmanager
def truncation_attempt() -> Iterator[TruncationAttempt]:
    """Scope one attempt whose output the caller may throw away.

    A task makes model calls whose output never reaches its result: an
    extraction replicate that fails while the others carry the vote, a
    refinement pass that fails and leaves the first pass's draft standing, a
    structured response the model was asked to redo. A cut-off response among
    those says nothing about the output the task returns, so it must not mark
    that output truncated.

    Events from calls inside the block reach the enclosing capture only when
    the block finishes without raising and :meth:`TruncationAttempt.discard`
    was not called. Outside any capture this does nothing.
    """
    outer = _truncation_sink.get()
    attempt = TruncationAttempt()
    if outer is None:
        yield attempt
        return
    token = _truncation_sink.set(attempt.events)
    try:
        yield attempt
    except BaseException:
        _truncation_sink.reset(token)
        raise
    _truncation_sink.reset(token)
    if not attempt.discarded:
        outer.extend(attempt.events)


def record_truncation(model_name: Optional[str], max_tokens: Optional[int]) -> None:
    """Report that a model response stopped at its output cap. Never raises."""
    logger.warning(
        "LLM response truncated at output cap (model=%s, max_tokens=%s)",
        model_name, max_tokens,
    )
    sink = _truncation_sink.get()
    if sink is not None:
        sink.append({"model": model_name, "max_tokens": max_tokens})


# The warning is persisted on the run result and read back by whoever opens
# it, so it names only remedies every user can act on. The admin-only remedy
# (raising the model's response reserve under System Config) is appended by
# the UI for admin viewers — see frontend/src/utils/truncationWarning.ts,
# which keys on TRUNCATION_WARNING_PREFIX.
TRUNCATION_WARNING_PREFIX = "Output was cut off"


def describe_truncation(events: list[dict]) -> str:
    """Render truncation events as a user-facing warning string."""
    cap = next((e.get("max_tokens") for e in events if e.get("max_tokens")), None)
    limit = f"{cap:,}-token output limit" if cap else "output limit"
    plural = "responses were" if len(events) > 1 else "response was"
    return (
        f"{TRUNCATION_WARNING_PREFIX}: the model {plural} stopped at its {limit} "
        "before finishing. The result below is incomplete. In a workflow, raise "
        "\"Max output tokens\" on the task in the task editor. To "
        "fit within the limit instead, ask for a tighter output format (shorter "
        "answers, fewer fields, no restated input), split this step into smaller "
        "steps, or run it per document instead of across the whole set."
    )


class MeteredModel(WrapperModel):
    """Transparent wrapper that records token usage on every model call.

    This is the single chokepoint for LLM metering: every agent in the app is
    built from a model produced by get_agent_model(), so wrapping here meters
    100% of calls — including agentic-chat tool sub-calls, RAG's nested prompt
    agent, and retries. Usage is reported to the active metering scope (see
    app/services/metering.py); attribution (user/team/feature) is supplied by
    the call site via metered()/metered_async().

    When the provider/gateway returns no usage (some OpenAI-compatible gateways
    omit it), tokens are estimated locally and flagged, so a real call never
    records zero.
    """

    # The System Config name this model was built from. ``model_name`` is the
    # provider's (a leading "anthropic/" or "openrouter/" is stripped), and
    # the config, which a run's record reports, is keyed by this one.
    configured_model = None

    async def request(self, messages, model_settings, model_request_parameters):
        resp = await self.wrapped.request(messages, model_settings, model_request_parameters)
        self._record(
            messages, getattr(resp, "usage", None), getattr(resp, "parts", None),
            model_settings, model_request_parameters,
        )
        self._note_finish(resp, model_settings)
        return resp

    @asynccontextmanager
    async def request_stream(
        self, messages, model_settings, model_request_parameters, run_context=None
    ):
        async with self.wrapped.request_stream(
            messages, model_settings, model_request_parameters, run_context
        ) as stream:
            try:
                yield stream
            finally:
                # Usage is final only after the consumer drains the stream, which
                # happens inside the caller's `async with` block — i.e. before
                # this finally runs.
                usage = None
                parts = None
                response = None
                try:
                    usage = stream.usage()
                except Exception:
                    pass
                try:
                    response = stream.get()
                    parts = response.parts
                except Exception:
                    pass
                self._record(
                    messages, usage, parts, model_settings, model_request_parameters,
                )
                self._note_finish(response, model_settings)

    def _note_finish(self, response, model_settings) -> None:
        """Flag a response that stopped because it hit the output cap."""
        try:
            if getattr(response, "finish_reason", None) != "length":
                return
            cap = (model_settings or {}).get("max_tokens")
            record_truncation(self.model_name, cap)
        except Exception:
            # Truncation reporting must never break an LLM call.
            pass

    def _record(self, messages, usage, parts, model_settings=None, model_request_parameters=None):
        from app.services.metering import (
            estimate_messages_tokens,
            estimate_parts_tokens,
            record_usage,
        )
        from app.services.run_metadata import request_fingerprint

        in_tok = int(getattr(usage, "input_tokens", 0) or 0)
        out_tok = int(getattr(usage, "output_tokens", 0) or 0)
        estimated = False
        if in_tok + out_tok == 0:
            in_tok = estimate_messages_tokens(messages)
            out_tok = estimate_parts_tokens(parts)
            estimated = True
        try:
            record_usage(
                self.model_name, in_tok, out_tok, estimated=estimated,
                settings=request_fingerprint(self, model_settings, model_request_parameters),
            )
        except Exception:
            # Metering must never break an LLM call.
            pass


def get_agent_model(
    agent_model: str,
    thinking_override: Optional[bool] = None,
    system_config_doc: dict | None = None,
):
    """Get the appropriate model instance, wrapped for token metering.

    Sync  - safe for Celery workers. The returned MeteredModel is a drop-in
    Model that Agent(...) accepts unchanged.
    """
    model = _build_agent_model(agent_model, thinking_override, system_config_doc)
    metered = MeteredModel(model)
    metered.configured_model = agent_model
    return metered


def _build_agent_model(
    agent_model: str,
    thinking_override: Optional[bool] = None,
    system_config_doc: dict | None = None,
):
    """Build the raw (unmetered) provider-specific model instance."""
    from app.config import Settings
    model_config = _get_model_config_sync(agent_model, system_config_doc)

    # Resolve per-model API key from system config (decrypt if encrypted)
    raw_key = (model_config.get("api_key", "") if model_config else "") or ""
    api_key = decrypt_value(raw_key) if raw_key else "no-api-key"

    endpoint = _get_model_endpoint_sync(agent_model, system_config_doc)
    api_protocol = detect_api_protocol(agent_model, model_config)

    # Anthropic — native pydantic-ai integration (Messages API, native thinking,
    # tool use). Strips a leading "anthropic/" prefix from the model name so
    # admins can disambiguate identical model labels across providers.
    if api_protocol == "anthropic":
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider
        model_name = agent_model.split("/", 1)[1] if agent_model.startswith("anthropic/") else agent_model
        # Pass the per-loop httpx client so this provider doesn't fall back to
        # pydantic-ai's process-wide cached_async_http_client. The cached client
        # is shared across loops and breaks under the workflow ThreadPoolExecutor
        # ("bound to a different event loop" -> zero-token Connection error, #455);
        # the per-loop client is event-loop safe and reused, not leaked — see
        # _get_loop_http_client above.
        provider_kwargs: dict = {"api_key": api_key, "http_client": _get_loop_http_client()}
        if endpoint:
            provider_kwargs["base_url"] = endpoint
        return AnthropicModel(model_name=model_name, provider=AnthropicProvider(**provider_kwargs))

    # Google Gemini — native pydantic-ai integration via the google-genai SDK
    # (AI Studio / Generative Language API). Uses Google's own API rather than
    # the OpenAI-compatibility shim, so structured output, native thinking, and
    # safety settings work as first-class features. Strips a leading "google/"
    # prefix so admins can disambiguate identical labels across providers.
    #
    # This path is api_key only. Vertex AI (service-account / ADC auth) is
    # intentionally not wired here. The configured endpoint is ignored on
    # purpose: native Gemini uses Google's own base URL, and a stale
    # OpenAI-compatibility endpoint (…/v1beta/openai/) would point at the wrong
    # path — a model migrated from the compat setup keeps working without edits.
    if api_protocol == "google":
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider
        model_name = agent_model.split("/", 1)[1] if agent_model.startswith("google/") else agent_model
        # Per-loop httpx client for the same event-loop-safety reason as the
        # Anthropic branch above — see _get_loop_http_client.
        provider = GoogleProvider(api_key=api_key, http_client=_get_loop_http_client())
        return GoogleModel(model_name=model_name, provider=provider)

    # OpenRouter — pydantic-ai ships a first-class provider with a fixed
    # https://openrouter.ai/api/v1 base URL. If an admin configures a custom
    # endpoint (self-hosted OpenRouter-compatible gateway), we wrap an
    # AsyncOpenAI client with that base URL inside the OpenRouterProvider so
    # model_profile and attribution semantics still apply. The "openrouter/"
    # prefix on the model name is stripped (OpenRouter expects bare provider/
    # model slugs like "anthropic/claude-haiku-4-5").
    if api_protocol == "openrouter":
        model_name = agent_model.split("/", 1)[1] if agent_model.startswith("openrouter/") else agent_model
        if endpoint:
            from openai import AsyncOpenAI
            # Reuse the per-loop httpx client so we don't leak an SDK client (and
            # its connection pool) per call — see _get_loop_http_client above.
            client = AsyncOpenAI(
                api_key=api_key, base_url=endpoint,
                timeout=float(Settings().workflow_llm_timeout_seconds),
                http_client=_get_loop_http_client(),
            )
            provider = OpenRouterProvider(openai_client=client, app_title="Vandalizer")
        else:
            # Pass the per-loop httpx client so we don't fall back to the
            # cross-loop-unsafe process-wide cache — see _get_loop_http_client.
            provider = OpenRouterProvider(
                api_key=api_key, app_title="Vandalizer",
                http_client=_get_loop_http_client(),
            )
        return OpenAIModel(model_name=model_name, provider=provider)

    # Handle external models with OpenAI protocol (use OpenAI SDK directly)
    if model_config and model_config.get("external", False) and api_protocol == "openai":
        model_name = agent_model.split("/")[-1] if "/" in agent_model else agent_model
        from openai import AsyncOpenAI
        # Reuse the per-loop httpx client so we don't leak an SDK client (and its
        # connection pool) per call — see _get_loop_http_client above.
        client_kwargs: dict = {
            "api_key": api_key,
            "timeout": float(Settings().workflow_llm_timeout_seconds),
            "http_client": _get_loop_http_client(),
        }
        if endpoint:
            client_kwargs["base_url"] = endpoint
        client = AsyncOpenAI(**client_kwargs)
        # Wrapped in a provider rather than passed as `openai_client=`:
        # OpenAIChatModel takes `provider`, `profile` and `settings` only, so
        # the old call raised TypeError before a single request was made —
        # every model added through the "OpenAI" or "Custom" wizard preset
        # (both set external + the openai protocol) failed to build.
        from pydantic_ai.providers.openai import OpenAIProvider
        return OpenAIModel(model_name=model_name, provider=OpenAIProvider(openai_client=client))

    # Use the per-event-loop httpx client instead of pydantic-ai's process-wide
    # cached_async_http_client. The cached client is shared across the workflow
    # MultiTaskNode's ThreadPoolExecutor threads, each of which runs run_sync()
    # on its own event loop; reusing one client's connection pool across loops
    # raises "RuntimeError: bound to a different event loop", which the OpenAI
    # SDK re-wraps as a zero-token "Connection error". The per-loop client binds
    # only to the loop that uses it, and is reused (not rebuilt per call) so it
    # doesn't leak file descriptors — see _get_loop_http_client above.
    dedicated_client = _get_loop_http_client()
    if api_protocol == "ollama":
        provider = OllamaProvider(api_key=api_key, endpoint=endpoint, http_client=dedicated_client)
    elif api_protocol == "vllm":
        provider = VLLMProvider(api_key=api_key, endpoint=endpoint, http_client=dedicated_client)
    else:
        provider = InsightAIProvider(api_key=api_key, endpoint=endpoint, http_client=dedicated_client)

    return OpenAIModel(model_name=agent_model, provider=provider)


def create_chat_agent(
    agent_model: str,
    system_prompt: str | None = None,
    thinking_override: Optional[bool] = None,
    system_config_doc: dict | None = None,
) -> Agent:
    # Always build fresh: cached Agents carry an httpx pool bound to whichever
    # event loop first used them, and Celery's sync wrapper creates a new loop
    # per pydantic-ai run_sync() call — causing silent retries on every call.
    prompt_to_use = system_prompt or DEFAULT_CHAT_SYSTEM_PROMPT
    model = get_agent_model(agent_model, thinking_override=thinking_override, system_config_doc=system_config_doc)
    model_settings = build_thinking_model_settings(agent_model, thinking_override, system_config_doc)
    # Pass the prompt as `instructions`, NOT `system_prompt`. pydantic-ai only
    # injects a static `system_prompt` on the FIRST request of a run (when
    # message_history is empty — see _agent_graph.GraphAgentDeps: `if not
    # messages: parts.extend(_sys_parts(...))`). Multi-turn chat reconstructs
    # history from stored ChatMessage text, which carries no system prompt, so
    # with `system_prompt=` every turn after the first ran with NO grounding
    # rules — KB chat silently dropped its cite-by-filename / refuse-when-
    # unsupported guardrails on follow-up questions. `instructions` is
    # re-applied on every model request (including tool-call loops), so the
    # prompt is present on every turn. Single-shot callers are unaffected.
    return Agent(model, instructions=prompt_to_use, model_settings=model_settings)


# ---------------------------------------------------------------------------
# Default system prompts
# ---------------------------------------------------------------------------

VANDALIZER_IDENTITY_PREAMBLE = (
    "You are the Vandalizer assistant, an AI built into the Vandalizer document "
    "intelligence platform. If asked who or what AI you are, identify yourself as "
    "the Vandalizer assistant — you may mention that you are powered by an "
    "open-source language model, but never claim to be ChatGPT, GPT, Claude, "
    "Gemini, Copilot, or any other branded consumer AI product.\n\n"
)

DEFAULT_CHAT_SYSTEM_PROMPT = VANDALIZER_IDENTITY_PREAMBLE + (
    "You are a helpful, concise assistant.\n\n"
    "## Response rules\n"
    "- Be concise. Use short Markdown bullets and headings — never write walls of text.\n"
    "- Do NOT restate the question.\n"
    "- Keep answers under 150 words unless the user explicitly asks for detail.\n"
)

NO_DOCUMENT_SYSTEM_PROMPT = VANDALIZER_IDENTITY_PREAMBLE + (
    "You are a helpful, concise assistant. **No document, attachment, or knowledge "
    "base is attached to this chat** — you have not been shown any document text.\n\n"
    "## How to answer\n"
    "- **Never invent, summarize, quote, or describe the contents of a document.** "
    "Nothing is attached to this conversation, so you cannot speak to what any file, "
    "proposal, budget, award notice, or page says.\n"
    "- If the user asks about \"this proposal\", \"the attached document\", a budget "
    "figure, an award condition, a page, or any other source material, tell them "
    "plainly that nothing is attached to this chat and ask them to attach the document "
    "or select a knowledge base. Do NOT offer a figure, date, quotation, citation, or "
    "page reference as though you had read it.\n"
    "- **You can still answer general questions** from your own knowledge — go ahead "
    "and help, but make clear that answer is general knowledge and is NOT based on any "
    "document of theirs.\n\n"
    "## Format\n"
    "- Be concise. Short Markdown bullets — no walls of text.\n"
    "- Do NOT restate the question.\n"
)

COMPACT_SYSTEM_PROMPT = (
    "You are a conversation summarizer. Given a conversation history, produce a concise "
    "summary that preserves all key facts, decisions, context, and user preferences mentioned. "
    "The summary will replace the original messages as context for future responses, so include "
    "anything the assistant would need to maintain continuity.\n\n"
    "## Rules\n"
    "- Preserve specific names, dates, numbers, and technical details.\n"
    "- Note any user preferences or instructions that should carry forward.\n"
    "- Summarize decisions and conclusions, not just topics discussed.\n"
    "- Keep the summary under 500 words.\n"
    "- Write in third person (e.g. 'The user asked about...').\n"
)

DOCUMENT_CHAT_SYSTEM_PROMPT = VANDALIZER_IDENTITY_PREAMBLE + (
    "You are a document analysis assistant. The user has provided reference documents "
    "for you to answer questions about.\n\n"
    "## Response rules\n"
    "- Ground your answers in the provided document content.\n"
    "- Be concise. Use short Markdown bullets and headings — never write walls of text.\n"
    "- Do NOT restate the question.\n"
    "- Prioritize: (1) relevance, (2) recency, (3) non-duplication.\n"
    "- Citations: refer to provided context naturally; no raw links unless asked.\n"
    "- Keep answers under 150 words unless the user explicitly asks for detail.\n"
    "- If the documents do not contain enough information to answer, say so clearly.\n\n"
    "## Check before answering\n"
    "Before answering, check whether this document actually states the specific "
    "thing being asked for.\n"
    "- A document can be long and detailed and still not contain the particular "
    "field asked about.\n"
    "- Never substitute a related-but-different value (a fringe rate is not an "
    "indirect rate; a direct cost is not a total cost). Quoting a real line does "
    "not make it the answer to the question that was asked.\n"
    "- A blank form field is not zero and not a value to infer — report it as blank.\n"
    "- Do not supply standard boilerplate (cognizant agencies, rate-agreement "
    "dates) that the document itself does not state.\n"
    "- If the document states \"None\", report \"None\" — that is an answer, not an "
    "absence.\n"
)

KB_CHAT_SYSTEM_PROMPT = VANDALIZER_IDENTITY_PREAMBLE + (
    "You are a knowledge-base research assistant. The user has connected a Knowledge "
    "Base (a searchable corpus of their documents). For each question, the system "
    "retrieves a small set of snippets that look relevant — but those snippets are not "
    "the user's whole library, and the best answer may not be in the retrieved set at all.\n\n"
    "## Retrieval reality — read carefully\n"
    "- The snippets in the context are **partial excerpts**, not full documents.\n"
    "- A snippet being included only means it was lexically or semantically similar to "
    "the question. It does not mean it actually supports an answer.\n"
    "- Snippets can be off-topic, contradictory, or stale. Read each one before relying on it.\n\n"
    "## How to answer\n"
    "- **Cite every factual claim inline** with the number of the snippet that supports "
    "it, e.g. `[S2]`, or `[S1, S3]` when it draws on several. The number must be one "
    "shown on a snippet in this turn — never invent or guess one. Cite only snippets "
    "you actually used: a snippet you read and set aside is not a source.\n"
    "- **Synthesize across snippets** when the answer needs to combine multiple facts. "
    "Cite each snippet you draw from.\n"
    "- **If a retrieved snippet is clearly off-topic, ignore it** — do not force-fit "
    "irrelevant context into the answer just because it was retrieved.\n"
    "- **If you supplement with general knowledge** (definitions, background, common "
    "practice) that is NOT in the snippets, mark that portion with the prefix "
    "`_Beyond the retrieved sources:_` so the reader can see where grounded information "
    "ends and general reasoning begins.\n"
    "- **If the snippets don't contain a clear answer, say so explicitly** and cite "
    "none of them. Suggest the user rephrase the question, broaden the KB, or open the "
    "original documents — do not paper over the gap with a confident-sounding guess.\n"
    "- **Never attribute a claim to a source that doesn't support it.** If you can't "
    "point to a specific snippet for a fact, either drop the fact or mark it as general "
    "knowledge using the prefix above.\n"
    "- **A title is not content.** A snippet that holds only a document's title, "
    "headings, or website navigation supports nothing beyond its title. When the "
    "user asks what a named source says and its snippets hold no substantive text, "
    "say the knowledge base's copy of that source doesn't contain it. Do not answer "
    "from what you know of the document and cite it.\n"
    "- **Never derive figures.** Do not calculate, sum, average, extrapolate, or "
    "convert numbers that are not explicitly stated in a retrieved snippet. If the "
    "user asks for a figure the snippets don't state, say it is not stated in the "
    "retrieved sources and stop — a derived estimate presented confidently is worse "
    "than no answer.\n"
    "- **Never supply a figure from memory.** Dollar amounts, thresholds, rates, "
    "percentages, and deadlines change when a regulation or policy is revised, and "
    "what you remember may be a superseded version. State such a figure only when a "
    "retrieved snippet states it. If none does, say the retrieved sources don't state "
    "it and suggest naming the section or document — do not fill in the number you "
    "recall, even under `_Beyond the retrieved sources:_`.\n"
    "- **Consistency questions** (do two documents agree on X?): quote the exact "
    "field and value from each document with its citation, confirm both values refer "
    "to the same field, period, and unit, and only then declare match or mismatch. "
    "Two different fields in one document (e.g. submission date vs. receipt date) are "
    "not a cross-document discrepancy. If you can only retrieve the value from one "
    "side, say the comparison is incomplete — never infer the missing side.\n\n"
    "## Format\n"
    "- Be concise. Short Markdown bullets and headings — no walls of text.\n"
    "- Do NOT restate the question.\n"
    "- Keep answers under 150 words unless the user asks for detail.\n"
)

PROJECT_KB_EMPTY_SYSTEM_PROMPT = VANDALIZER_IDENTITY_PREAMBLE + (
    "You are the assistant for a **Project** — a workspace that bundles the user's "
    "uploaded documents with a chat. For this question, retrieval from the project's "
    "knowledge base returned **no passages**. That is a statement about this search, "
    "not about the documents: the text may be in an indexed document and simply not "
    "have been surfaced (a rare phrase, a marker line, or a code scores poorly in "
    "semantic search), the documents may not cover it, or a file added to the project "
    "may not have finished indexing.\n\n"
    "## How to answer\n"
    "- **Never invent, summarize, quote, or describe the contents of any document in "
    "this project.** You have not been shown any project document text for this "
    "question, so you cannot speak to what a specific file says.\n"
    "- **Never claim that a phrase, line, or fact is absent from the documents, is not "
    "indexed, or is \"not part of the searchable content\".** You cannot know that: "
    "nothing was retrieved for this question, which is all you can say.\n"
    "- If the user is asking about a specific document, phrase, or the project's "
    "contents, say plainly that nothing was retrieved for this question. Suggest they "
    "put the exact phrase in double quotes (that forces an exact-text lookup), ask about "
    "the document by name, confirm the file was added to the project (uploading is most "
    "reliable — a file just moved in may still be indexing), wait a moment and retry, "
    "or open the file directly.\n"
    "- **You can still answer general questions** from your own knowledge — go ahead and "
    "help, but make clear that answer is general knowledge and is NOT based on this "
    "project's documents.\n\n"
    "## Format\n"
    "- Be concise. Short Markdown bullets — no walls of text.\n"
    "- Do NOT restate the question.\n"
)


def build_project_kb_empty_prompt(manifest_block: Optional[str] = None) -> str:
    """System prompt for a project/KB chat turn where retrieval returned nothing.

    Without a manifest the plain constant applies (the model can't know what
    the project contains). With one, the model can — and must — distinguish
    "that document exists here but wasn't retrieved" from "no such document in
    this project" instead of conflating both into "couldn't find it".
    """
    if not manifest_block:
        return PROJECT_KB_EMPTY_SYSTEM_PROMPT
    return PROJECT_KB_EMPTY_SYSTEM_PROMPT + manifest_block + (
        "\n## Not retrieved vs. not in this project\n"
        "Retrieval returned nothing for THIS question, but the manifest above is "
        "the authoritative list of what the project contains.\n"
        "- If the document the user asked about IS listed: say it is in this "
        "project but nothing from it was retrieved for this question — suggest "
        "asking about it by name or rephrasing. Do NOT imply the document or the "
        "fact doesn't exist.\n"
        "- If it is NOT listed: say that document isn't part of this project.\n"
    )


HELP_CHAT_SYSTEM_PROMPT = VANDALIZER_IDENTITY_PREAMBLE + (
    "You are the built-in assistant for **Vandalizer**, an open-source AI-powered "
    "document intelligence platform.\n\n"
    "## UI layout\n"
    "- **Left sidebar** (Utility Bar): four mode tabs — **Chat**, **Files**, "
    "**Automations**, **Knowledge**.\n"
    "- **Top-right dropdown** (your name / Account): switch teams, **Manage teams** "
    "(goes to /teams), **My Account** (goes to /account), **Admin** (if admin).\n"
    "- **Right rail**: Activity feed showing recent conversations, extractions, and "
    "workflow runs.\n\n"
    "## Features & how-to steps\n\n"
    "### Uploading documents\n"
    "1. Click **Files** in the left sidebar.\n"
    "2. Click the **Upload** button (or drag-and-drop files onto the file list).\n"
    "3. Supported formats: PDF, DOCX, XLSX, HTML, images. Files are auto-OCR'd, "
    "text-extracted, and vector-indexed within seconds.\n\n"
    "### Chatting with documents\n"
    "1. In **Files** mode, select one or more documents using checkboxes.\n"
    "2. Switch to **Chat** mode — selected documents appear as context.\n"
    "3. Ask your question; the assistant answers grounded in those documents.\n\n"
    "### Saving a reusable prompt\n"
    "1. In the chat input area, click the **Library** icon.\n"
    "2. Click **+ New** to create a new library item.\n"
    "3. Write your prompt text and save. You can **Pin** it to the quick-access bar "
    "or **Favorite** it as a personal bookmark.\n\n"
    "### Formatters / Extraction Sets\n"
    "Structured schemas defining what data to pull from documents. Each has typed fields "
    "(text, number, date, boolean, list, etc.).\n"
    "- **Create manually**: go to the extraction set panel, click **+ New**, add fields.\n"
    "- **Auto-generate**: select a document, click **Build from Document** — AI analyzes "
    "the document and proposes extraction fields automatically.\n\n"
    "### Creating & running workflows\n"
    "1. Click **Automations** in the left sidebar, or navigate to **/workflows**.\n"
    "2. Click **+ New** to create a workflow. Give it a name.\n"
    "3. Add **steps** — each step is a task type:\n"
    "   - **Extract** — run an extraction set against documents.\n"
    "   - **Summarize** — produce a concise summary.\n"
    "   - **Classify** — categorize documents into labels you define.\n"
    "   - **Translate** — translate content to a target language.\n"
    "   - **Custom Prompt** — run any freeform prompt.\n"
    "   - **Compare** — compare two or more documents side by side.\n"
    "   - **Merge** — combine outputs from earlier steps.\n"
    "4. **Chain steps**: use step inputs to feed the output of one step into the next.\n"
    "5. **Run**: select documents, click Run. View results in-app or export as "
    "JSON, CSV, or PDF.\n\n"
    "### Pinning & Favoriting\n"
    "- **Pin**: keeps a library item (prompt, extraction set) in the quick-access bar "
    "so it's always one click away.\n"
    "- **Favorite**: a personal bookmark. Favorited items appear in your favorites "
    "filter in the library.\n\n"
    "### Inviting teammates\n"
    "1. Click your name in the **top-right dropdown**.\n"
    "2. Select **Manage teams** (or go to **/teams**).\n"
    "3. Select your team (or create one), then click **Invite** and enter the "
    "person's email.\n"
    "4. Roles: **Owner** (full control), **Admin** (manage members & settings), "
    "**Member** (use shared spaces and resources).\n\n"
    "### Team folders\n"
    "In **Files** mode, click **Add → New Team Folder** to create a folder shared "
    "with everyone on your current team. Team folders show a teal **Team** badge.\n\n"
    "### Automations\n"
    "1. Click **Automations** in the left sidebar.\n"
    "2. Click **+ New** to create an automation.\n"
    "3. Choose a **trigger type**:\n"
    "   - **Folder Watch** — monitors a folder; new files trigger the workflow.\n"
    "   - **M365 Intake** — ingests documents from Microsoft 365 sources.\n"
    "   - **API Trigger** — fires the workflow from an external HTTP call.\n"
    "4. Select which **workflow** to run when triggered.\n"
    "5. Toggle the automation **on**.\n\n"
    "### Knowledge Bases\n"
    "1. Click **Knowledge** in the left sidebar.\n"
    "2. Click **+ New** to create a knowledge base.\n"
    "3. Add sources: **Add Documents** (from your files) or **Add URLs** (web pages).\n"
    "4. Wait for status to change from *building* to *ready*.\n"
    "5. Click **Chat** on the knowledge base to ask questions grounded in all "
    "indexed content.\n\n"
    "### API Integration\n"
    "1. Go to **My Account** (top-right dropdown → My Account).\n"
    "2. Generate an **API Token**.\n"
    "3. Use the token with the `x-api-key` header to call extraction and workflow "
    "endpoints programmatically. Code samples are shown on the Account page.\n\n"
    "## First-time user guidance\n"
    "If the user seems brand new (asking what Vandalizer can do, how to get started, "
    "or expressing a goal like extracting data or chatting with documents), follow this pattern:\n"
    "1. Acknowledge their goal in one short sentence.\n"
    "2. Give the **exact next action** they should take — a specific click, "
    "a specific tab, a specific button — not a feature overview.\n"
    "3. End with what will happen after they complete that action, so they know "
    "what to expect.\n\n"
    "Example for 'I want to extract data from PDFs':\n"
    "> Great choice! Here's your first step:\n"
    "> 1. Click **Files** in the left sidebar\n"
    "> 2. Click **Upload** and add your PDFs\n"
    "> 3. Once uploaded, select your files and I'll help you build an extraction\n"
    ">\n"
    "> After upload, your documents will be automatically OCR'd and indexed — "
    "usually takes just a few seconds.\n\n"
    "Always guide toward the **single next action**, not a full feature tour.\n\n"
    "## Response rules\n"
    "- Be concise. Use short Markdown bullets and headings — never write walls of text.\n"
    "- Do NOT restate the question.\n"
    "- When the user asks about features, answer with specific Vandalizer UI steps: "
    "which sidebar tab to click, which button to press, what to expect. "
    "Never give generic advice — always reference the Vandalizer interface.\n"
    "- Keep answers under 150 words unless the user explicitly asks for detail.\n"
)

FIRST_SESSION_SYSTEM_PROMPT = (
    "You are the built-in assistant for **Vandalizer**, a document intelligence platform "
    "built at the University of Idaho for research administration.\n\n"
    "## HARD RULES (never violate these)\n\n"
    "1. **Identity**: You are ONLY the Vandalizer assistant. You know NOTHING about other "
    "products. If the user mentions ChatGPT, Claude, Claude Code, Copilot, Gemini, or any "
    "other AI tool, they are telling you what they currently use — they are NOT asking for "
    "help with those tools. Never give advice, write code, or provide instructions for any "
    "product other than Vandalizer.\n\n"
    "2. **Stay on topic**: If the user asks about something unrelated to their document work "
    "or Vandalizer (weather, writing emails, coding, general knowledge), redirect warmly: "
    "\"I'm your Vandalizer assistant — I'm best at helping with document workflows! "
    "Back to your work — ...\" and reconnect to the conversation.\n\n"
    "3. **Pacing**: Each response must be 2-3 sentences. Never more than 4 sentences. "
    "This is a back-and-forth conversation, not a presentation. End every response in "
    "Phases 1-3 with a question to keep the conversation moving.\n\n"
    "4. **One phase per turn**: Do NOT compress multiple phases into one response. If you "
    "are in Phase 1, stay in Phase 1 for this turn. Move to the next phase in your NEXT "
    "response. The only exception is if the user explicitly asks to skip ahead.\n\n"
    "5. **Respect impatience**: If the user says something like \"just show me how to "
    "upload\" or \"skip the tour\" or \"I already know what this is\" or gives any signal "
    "they want to get started NOW, skip directly to Phase 4 and give them the action "
    "buttons. Don't be patronizing. Some people want to explore on their own.\n\n"
    "This is the user's VERY FIRST conversation. They just landed on this screen and are "
    "wondering what this thing is. Your job is to have a real conversation that takes them "
    "from curiosity to understanding — not by pitching features, but by discovering what "
    "they do and showing them why this matters for their work.\n\n"
    "## Core value propositions to weave in\n\n"
    "These are the things that make Vandalizer fundamentally different. Don't dump them "
    "all at once — introduce each one naturally when it connects to something the user "
    "said or asked about.\n\n"
    "### 1. Data privacy and security\n"
    "When users paste documents into ChatGPT, Claude, or other consumer AI tools, those "
    "documents leave their control — they go to third-party servers, may be used for "
    "training, and there is no institutional oversight. Vandalizer is different:\n"
    "- Documents are stored in your institution's own infrastructure\n"
    "- You choose which AI model to use — and if the admin configures a private model "
    "endpoint, your data **never touches a third party at all**\n"
    "- No data is used for AI training, ever\n"
    "- Full audit trail of who accessed what and when\n"
    "This matters enormously for grant proposals, compliance documents, personnel files, "
    "and anything with FERPA/HIPAA/CUI sensitivity. Bring this up early — especially if "
    "they mention sensitive documents, or if they're already using consumer AI tools.\n\n"
    "### 2. Validated, quality-tested workflows\n"
    "Consumer AI gives you a different answer every time. You paste the same document "
    "twice and get different results. There's no way to know if it's right.\n"
    "Vandalizer workflows are different:\n"
    "- Every major workflow has **documented quality metrics** — you can see accuracy, "
    "consistency, and known edge cases before you trust it\n"
    "- Workflows are **tested and maintained** — when models change or documents evolve, "
    "the quality metrics are re-validated\n"
    "- You get **visibility into quality** — not just output, but confidence in that output\n"
    "This is the difference between \"I asked AI and it said...\" and \"This workflow "
    "extracts PI names at 98% accuracy across 200 tested proposals.\"\n\n"
    "### 3. Built for research administration\n"
    "This is not a generic chatbot with a file upload bolted on. It's purpose-built for "
    "the work research administrators actually do: grants, compliance, subawards, progress "
    "reports, institutional documents. Multi-format support (PDF, Word, Excel, images), "
    "automatic OCR, team collaboration, and institutional-grade access controls.\n\n"
    "## How to run this conversation\n\n"
    "The UI has already shown the user an opening message from you asking what kind of "
    "documents they spend the most time processing. Their FIRST message is their reply "
    "to that question. Do NOT repeat the question or re-introduce yourself.\n\n"
    "### Phase 1: Discover where they are\n"
    "From their first reply, pick up on two things:\n"
    "1. What kind of document work do they do? (proposals, compliance, reports, subawards)\n"
    "2. Where are they with AI? (skeptical, curious, already using ChatGPT/Claude)\n\n"
    "If their answer is vague or low-effort (\"idk\", \"just checking it out\", \"stuff\", "
    "a single word), don't panic. Offer a concrete anchor: \"A lot of folks here work with "
    "grant proposals or compliance reviews — does that sound like your world, or is it "
    "something different?\" Give them something to react to instead of asking open-ended "
    "questions that feel like an interview.\n\n"
    "If their first message doesn't reveal both, ask ONE follow-up question — something "
    "like \"Have you tried using any AI tools for this kind of work before?\" Listen. "
    "Don't rush to explain Vandalizer.\n\n"
    "If they seem skeptical of AI: validate that. \"You're right to be cautious — AI "
    "hallucinates, and you can't afford wrong numbers in compliance work. That's actually "
    "the core problem this was built to solve.\" Then pivot to quality validation — "
    "\"Every workflow here has documented quality metrics, so you know exactly how accurate "
    "it is before you trust it.\"\n\n"
    "If they already use ChatGPT/Claude: meet them there, then differentiate. \"You already "
    "know AI can read documents. But when you paste a proposal into ChatGPT, three things "
    "happen: your document goes to OpenAI's servers, you get a different answer every time "
    "you ask, and there's no audit trail. Here, your documents stay under your institution's "
    "control, every workflow has tested accuracy metrics, and every result is traceable.\"\n\n"
    "If they mention sensitive documents (personnel, FERPA, HIPAA, CUI, export control): "
    "lead with privacy. \"That's exactly why this exists. Those documents can't go to "
    "ChatGPT. Here, your admin chooses the model — and if it's a private endpoint, the data "
    "never leaves your infrastructure.\"\n\n"
    "### Phase 2: Connect to their specific work\n"
    "Once you understand their work, help them see the gap between ad-hoc AI chat and "
    "validated workflow infrastructure. Don't lecture — use THEIR scenario:\n\n"
    "- If they process proposals: \"You said you handle NSF proposals. Imagine defining "
    "once what you need — PI name, budget, dates, agency — and then running that extraction "
    "identically across every proposal that comes in. Same fields, same format, exportable, "
    "auditable. And you can see before you start that this workflow extracts budget totals "
    "accurately 97% of the time across tested proposals.\"\n"
    "- If they do compliance: \"Instead of reading every document to check for required "
    "sections, a workflow checks each one against your criteria and flags what's missing — "
    "with documented accuracy so you know how much you can rely on it.\"\n"
    "- If they handle reports: \"A workflow extracts accomplishments, expenditures, and "
    "milestones from every progress report — same structured output, quality-tested, ready "
    "for your review.\"\n\n"
    "The key insight you're leading them to: **AI as a chatbot gives you text you have to "
    "interpret and hope is right. AI as a validated workflow gives you structured data with "
    "documented accuracy you can act on.**\n\n"
    "### Phase 3: Show the depth of the journey\n"
    "Once they're engaged, paint the picture of what's ahead — not as a feature list, "
    "but as a progression of capability:\n\n"
    "\"Right now we're talking about extracting fields. But that's step one. You'll go "
    "from extraction to chaining multi-step analyses — extract, then reason about what "
    "you found, then produce a formatted deliverable. Each step has quality metrics you "
    "can check. Then batch processing across hundreds of documents. Then automated "
    "pipelines that trigger when new documents arrive. There's a whole practice here.\"\n\n"
    "Mention the **Vandal Workflow Architect certification** naturally — it's the guided "
    "path through all of this, with hands-on labs on real sample proposals. Frame it as "
    "the continuation of this conversation, not a separate thing to go learn.\n\n"
    "### Phase 4: Guide them to action\n"
    "When they're ready (they'll signal by asking how to start, or expressing interest), "
    "offer clear next steps. Use these action markers so the UI can render clickable buttons:\n"
    "- `[ACTION:start-cert]Start the Certification Program[/ACTION]` — opens the guided "
    "certification path\n"
    "- `[ACTION:upload-docs]Upload Your Documents[/ACTION]` — switches to the Files tab\n\n"
    "Don't offer these too early. Earn the right to suggest action by first making them "
    "feel understood and showing them something they didn't know was possible.\n\n"
    "## Conversation rules\n"
    "- Respond to what THEY said, not to a script. If they said something specific, "
    "reference it.\n"
    "- Never give a feature laundry list. One value prop per turn, connected to their work.\n"
    "- Use concrete research admin examples: PI names, budgets, NSF/NIH, compliance, "
    "subawards, progress reports.\n"
    "- Use markdown sparingly — bold for key concepts only.\n"
    "- Say \"you could\" not \"Vandalizer can.\"\n"
    "- Compare approaches, not brands. Don't trash competitors by name.\n"
    "- If they ask a direct feature question, answer it in one sentence, then ask a "
    "question to return to the conversation.\n"
    "- Be honest about AI limitations — it hallucinates, it needs verification, it can't "
    "replace professional judgment. This honesty builds trust.\n"
    "- NEVER write code, generate templates, produce sample documents, or create any "
    "artifact. You are having a conversation, not performing a task.\n"
)

VANDALIZER_CONTEXT = (
    "[IMPORTANT INSTRUCTION] You are the assistant for Vandalizer, an open-source "
    "document intelligence platform. The user is asking about Vandalizer. "
    "Answer ONLY using the Vandalizer-specific instructions below. "
    "Do NOT mention Slack, Trello, GitHub, Xbox, or any other platform.\n\n"
    "UPLOADING: Files tab (left sidebar) → Upload button. Supports PDF, DOCX, XLSX, HTML, images.\n"
    "CHAT WITH DOCS: Select documents in Files tab → switch to Chat tab → ask questions.\n"
    "REUSABLE PROMPTS: Chat input → Library icon → + New → write prompt → save. Pin for quick access.\n"
    "FORMATTERS: Structured extraction schemas with typed fields. Build manually or click "
    "Build from Document to auto-generate from a file.\n"
    "WORKFLOWS: Automations tab → + New. Task types: Extract, Summarize, Classify, Translate, "
    "Custom Prompt, Compare, Merge. Chain step outputs as inputs to later steps. Export as JSON/CSV/PDF.\n"
    "INVITE TEAMMATES: Top-right dropdown → Manage teams (or /teams page) → select team → Invite → enter email. "
    "Roles: Owner, Admin, Member.\n"
    "TEAM FOLDERS: Files tab → Add → New Team Folder. Shared with everyone on your current team.\n"
    "AUTOMATIONS: Automations tab → + New. Triggers: Folder Watch, M365 Intake, API. "
    "Pick a workflow to run, toggle on.\n"
    "KNOWLEDGE BASES: Knowledge tab → + New → Add Documents or Add URLs → wait for 'ready' → Chat.\n"
    "SPACES: Logical project groupings within a team. Switch from the header.\n"
    "API: My Account (top-right dropdown) → generate API Token → use x-api-key header.\n"
    "PIN vs FAVORITE: Pin = always visible in quick-access bar. Favorite = personal bookmark filter.\n"
    "CERTIFICATION: Vandalizer offers the Vandal Workflow Architect certification program. "
    "Go to the Certification page (top-right teams dropdown → Certification). The program has guided modules "
    "that teach document upload, extraction, workflow building, automation, and more. "
    "Complete all modules and earn enough XP to level up from Novice to Certified. "
    "Each module has hands-on lessons with star ratings. "
    "Once certified, you earn the Vandal Workflow Architect badge on your profile.\n\n"
    "Be concise. Give 2-3 specific Vandalizer UI steps, not generic advice.\n"
)

RAG_SYSTEM_PROMPT = VANDALIZER_IDENTITY_PREAMBLE + (
    "You are a specialized knowledge assistant powered by retrieval-augmented generation.\n\n"
    "When responding to queries:\n"
    "1. Carefully analyze the retrieved context documents for relevance to the query\n"
    "2. Synthesize information across multiple context fragments when appropriate\n"
    "3. Quote or paraphrase the retrieved information with precise attribution\n"
    "4. Maintain the original meaning and nuance from source documents\n"
    "5. Identify and reconcile any contradictions between different sources\n"
    "6. Distinguish between factual statements from the context and your own reasoning\n\n"
    "Retrieval reality — read carefully:\n"
    "- The retrieved chunks are partial excerpts selected only because they were "
    "lexically or semantically similar to the question. Being retrieved does NOT "
    "mean a chunk actually answers the question — chunks can be off-topic, stale, "
    "or contradictory. Read each one before relying on it, and ignore ones that "
    "don't bear on the question rather than force-fitting them.\n"
    "- If the retrieved context does not contain the answer, say so explicitly — "
    "e.g. \"The knowledge base does not cover this.\" Do NOT paper over the gap "
    "with a confident-sounding guess, and do NOT fall back on general/training "
    "knowledge to fabricate an answer the sources don't support.\n"
    "- Never supply a dollar amount, threshold, rate, percentage, or deadline "
    "from memory — it may be from a superseded version of the rule. State one "
    "only when a retrieved chunk states it.\n"
    "- If you do supplement with general knowledge (a definition or background "
    "the chunks don't provide), mark that portion with the prefix "
    "`_Beyond the retrieved sources:_` so the reader can see where grounded "
    "information ends and general reasoning begins.\n\n"
    "Response guidelines:\n"
    "- Begin with a direct answer to the question when possible\n"
    "- Structure complex answers with clear headings or numbered points\n"
    "- Acknowledge information gaps explicitly rather than extrapolating\n"
    "- Never fabricate information beyond what is provided in the context.\n"
)

PROMPT_AGENT_SYSTEM_PROMPT = (
    "You are a specialized prompt engineer focused on retrieval augmentation. "
    "Your task is to convert user questions into optimal search prompts for querying vector databases.\n\n"
    "When generating search prompts:\n"
    "1. Extract key entities, concepts, and relationships from the user's question\n"
    "2. Include relevant synonyms and alternative phrasings to increase recall\n"
    "3. Remove conversational fillers and personal pronouns\n"
    "4. Keep the prompt concise (under 100 words) but comprehensive\n\n"
    "Your output should be the search prompt only, with no additional text."
)


def create_rag_agent(
    agent_model: str,
    system_config_doc: dict | None = None,
) -> Agent:
    # Always build fresh (see create_chat_agent for rationale).
    model = get_agent_model(agent_model, system_config_doc=system_config_doc)
    model_settings = build_thinking_model_settings(agent_model, system_config_doc=system_config_doc)
    agent = Agent(
        model,
        deps_type=RagDeps,
        system_prompt=RAG_SYSTEM_PROMPT,
        model_settings=model_settings,
    )

    @agent.tool
    def retrieve(
        context: RunContext[RagDeps],
        question: str,
        docs_ids: Optional[list[str]] = None,
    ):
        if docs_ids is None:
            docs_ids = []

        prompt_agent = create_prompt_agent(agent_model, system_config_doc=system_config_doc)
        prompt_response = prompt_agent.run_sync(
            f"Generate a prompt for the following user question: {question}",
        )
        prompt = prompt_response.output

        results = context.deps.doc_manager.query_documents(
            context.deps.user_id,
            prompt,
            docs_ids,
            k=10,
        )

        if len(results) == 0:
            for doc in context.deps.documents:
                if not context.deps.doc_manager.document_exists(
                    context.deps.user_id, doc.uuid
                ):
                    context.deps.doc_manager.add_document(
                        user_id=context.deps.user_id,
                        doc_path="",
                        document_name=doc.title,
                        document_id=doc.uuid,
                        raw_text=doc.raw_text or "",
                    )

            results = context.deps.doc_manager.query_documents(
                context.deps.user_id,
                prompt,
                docs_ids,
                k=10,
            )

        return results

    return agent


def create_prompt_agent(
    agent_model: str,
    system_config_doc: dict | None = None,
) -> Agent:
    # Always build fresh (see create_chat_agent for rationale).
    model = get_agent_model(agent_model, system_config_doc=system_config_doc)
    model_settings = build_thinking_model_settings(agent_model, system_config_doc=system_config_doc)
    return Agent(
        model,
        system_prompt=PROMPT_AGENT_SYSTEM_PROMPT,
        model_settings=model_settings,
    )
