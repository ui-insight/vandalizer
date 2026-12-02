"""Small model calls made beside a chat turn: a retrieval helper's or a
checker's, run on a model the turn may not answer with.

A model named here need not be in System Config. One an admin named in
``chat_config`` is then called on the answering model's endpoint, with that
model's key and protocol (:func:`with_model`); a built-in default nobody
configured is replaced by the answering model (:func:`effective_model`), so
a deployment is never billed for, or kept waiting on, a model it didn't set up. Calls are made at temperature 0 with thinking off
(:func:`model_ask`), and their JSON replies read past any think block or code
fence (:func:`parse_json`). :func:`norm_text` is the normalisation a quote is
matched against passage text with.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Awaitable, Callable, Optional, cast

# (model, instructions, prompt, max_tokens) -> the reply's text.
Ask = Callable[[str, str, str, int], Awaitable[str]]


def with_model(model: str, answer_model: str, system_config_doc: Optional[dict]) -> dict:
    """``system_config_doc`` with ``model`` in it: as configured, else on the
    answering model's endpoint, with its key and protocol."""
    doc = system_config_doc or {}
    models = doc.get("available_models") or []
    if any(m.get("name") == model for m in models):
        return doc
    base = next((m for m in models if m.get("name") == answer_model), None)
    if base is None:
        return doc
    entry = {k: v for k, v in base.items() if k != "id"}
    return {**doc, "available_models": [*models, {**entry, "name": model}]}


def configured(model: str, system_config_doc: Optional[dict]) -> bool:
    """Whether ``model`` is in System Config's model list."""
    models = (system_config_doc or {}).get("available_models") or []
    return any(isinstance(m, dict) and m.get("name") == model for m in models)


def admin_named(model: str, system_config_doc: Optional[dict]) -> bool:
    """Whether an admin chose ``model`` for a step: some ``chat_config`` value names it."""
    cfg = (system_config_doc or {}).get("chat_config") or {}
    return any(isinstance(v, str) and v.strip() == model for v in cfg.values())


def effective_model(model: str, answer_model: str, system_config_doc: Optional[dict]) -> str:
    """The model a step's call goes to.

    ``model`` itself when it is the answering model, is in System Config, or
    an admin named it in ``chat_config``; otherwise it is one of the built-in
    defaults (tuned on one deployment) that this deployment never set up, and
    the answering model makes the call instead.
    """
    if model == answer_model or configured(model, system_config_doc) or admin_named(model, system_config_doc):
        return model
    return answer_model


def reachable(model: str, answer_model: str, system_config_doc: Optional[dict]) -> bool:
    """Whether ``model`` can be called: it is the answering model, it is in
    System Config, or an admin named it and the answering model has an
    endpoint to call it on."""
    if model == answer_model:
        return True
    if configured(model, system_config_doc):
        return True
    if not admin_named(model, system_config_doc):
        return False
    models = (system_config_doc or {}).get("available_models") or []
    base = next((m for m in models if m.get("name") == answer_model), None)
    return base is not None and bool(str(base.get("endpoint") or "").strip())


class ModelUnavailable(RuntimeError):
    """A step's model is neither configured nor reachable on the answering
    model's endpoint; the step fails at once instead of waiting out its time
    limit, and the turn goes on without it."""


def model_ask(answer_model: str, system_config_doc: Optional[dict]) -> Ask:
    """One temperature-0 call with thinking off, awaited on the chat's event
    loop (and metered with the chat's tokens); a model not in System Config
    is called on ``answer_model``'s endpoint, and one that cannot be reached
    either raises :class:`ModelUnavailable` without a call."""
    async def ask(model: str, instructions: str, prompt: str, max_tokens: int) -> str:
        from pydantic_ai import Agent
        from pydantic_ai.settings import ModelSettings

        from app.services.llm_service import build_thinking_model_settings, get_agent_model

        model = effective_model(model, answer_model, system_config_doc)
        if not reachable(model, answer_model, system_config_doc):
            raise ModelUnavailable(f"{model} is not in System Config and {answer_model} has no endpoint")
        doc = with_model(model, answer_model, system_config_doc)
        agent_model = get_agent_model(model, thinking_override=False, system_config_doc=doc)
        settings: dict[str, Any] = dict(build_thinking_model_settings(model, False, doc) or {})
        settings.update(temperature=0.0, max_tokens=max_tokens)
        agent = Agent(agent_model, instructions=instructions, model_settings=cast(ModelSettings, settings))
        result = await agent.run(prompt)
        return str(result.output or "")

    return ask


_THINK_RE = re.compile(r"<think>.*?</think>", re.S)


def parse_json(text: str) -> Any:
    """The first JSON value in a reply, past any think block or code fence.
    Control characters inside a string (a raw newline in a ``why``) are read
    as they are: strict parsing failed 2.0% of one checker's replies.
    Raises ValueError when there is none."""
    t = _THINK_RE.sub("", text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1)
    start = min([i for i in (t.find("{"), t.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise ValueError("no JSON in reply")
    obj, _ = json.JSONDecoder(strict=False).raw_decode(t[start:])
    return obj


_TRANS = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
    "‑": "-", " ": " ", " ": " ", " ": " ",
})
_PAGE_MARK_RE = re.compile(r"\[p\.\s*~?\d+\]")


def norm_text(text: str) -> str:
    """``text`` lower-cased with quotes, dashes and spaces made plain, page
    marks and markdown removed and whitespace collapsed."""
    text = unicodedata.normalize("NFKC", text or "").translate(_TRANS)
    text = _PAGE_MARK_RE.sub(" ", text)
    text = re.sub(r"[*_`#>|]+", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()
