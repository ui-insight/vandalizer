"""Retrieval helper: a chat turn's knowledge-base search runs its model steps
on a model other than the one that answers.

Before the answer is written, the search asks a model several things: the
section of the bases' table of contents the question is about
(:mod:`app.services.kb_sections`), the question in the base's own words when
it keeps no passage and its parts when it asks several things
(:mod:`app.services.kb_paraphrase`), the passage it expects to find
(:mod:`app.services.kb_hypothetical`), a follow-up as a standalone query,
and the tuned pipeline's rewrite and rerank. All of them ran on the
answering model. With gpt-oss-120b answering, 38 of the answerable KB
accuracy eval questions it missed on the 2026-11-12 full run had no answer
text in the pool, 18 of them no passage at all. Replayed, its reworded
searches reached the answer for 3 of those 18, qwen3.5-122b's for 4 and
kimi-k3's for 10 (records runs/2026-11-13_none-in-pool-study_v534).

So with ``chat_config["kb_retrieval_helper_enabled"]`` on (the default)
those steps run on ``chat_config["kb_retrieval_helper_model"]`` (default
kimi-k3), and the turn's model still writes the answer. A helper not in
System Config is called on the answering model's endpoint with its key and
protocol (:func:`app.services.model_calls.with_model`); when the answering model has no
endpoint of its own (a provider's default API) or is not configured either,
the turn's model searches. A configured helper is called as configured.
Only the search before the answer: the tools the model calls while
answering search with the turn's model.

End to end (2026-11-13; live v538 settings, gpt-oss-120b answering, kimi-k3
helping, 224 questions x 2 passes, three graders; records
runs/2026-11-13_helper-model-test_v538): majority-correct answers on 158
answerable questions 208 -> 234, 43 gained and 17 lost (the 38 above
15 -> 38; 100 already answered right 187 -> 188); on 66 questions the bases
cannot answer, answers stating what the sources do not moved +1.5, -0.8 and
+0.9 points by grader; majority-incorrect 27 -> 32, mostly questions refused
before and answered now (25 right, 8 wrong). Median turn time +0.1 s in one
pass, +3.1 s in the other.

A step the helper fails or runs past its time limit on hands the turn
nothing: no section pick, no reworded search. In that test's second helper
pass, at its highest load, 29 helper steps did (19 section picks, 8 reworded
searches, 2 follow-up rewrites; none in the first), and that pass held the
whole rise in majority-incorrect (12 -> 18; the first pass 15 -> 14). With
``chat_config["kb_retrieval_helper_fallback_enabled"]`` on as well (the
default), such a step is asked once more of the answering model, with the
step's usual time limit (:func:`fallback`). Records:
runs/2026-11-13_helper-losses-study_v539.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Optional

DEFAULT_MODEL = "moonshotai/kimi-k3"   # the helper the end-to-end test ran


def _entries(sys_config_doc: Optional[dict]) -> list[dict]:
    return [m for m in (sys_config_doc or {}).get("available_models") or [] if isinstance(m, dict)]


def helper_model(sys_config_doc: Optional[dict], answer_model: Optional[str]) -> Optional[str]:
    """The model the turn's search steps run on instead of ``answer_model``,
    or None: the setting is off, it names the answering model, or the helper
    can be called neither as configured nor on the answering model's
    endpoint. The built-in default counts only when it is in System Config:
    otherwise the answering model runs the steps itself, rather than this
    deployment being billed for a model it never set up.

    Keys of ``chat_config``: ``kb_retrieval_helper_enabled`` (default True)
    and ``kb_retrieval_helper_model`` (default kimi-k3)."""
    cfg = (sys_config_doc or {}).get("chat_config") or {}
    if not bool(cfg.get("kb_retrieval_helper_enabled", True)) or not answer_model:
        return None
    model = str(cfg.get("kb_retrieval_helper_model") or DEFAULT_MODEL).strip()
    if not model or model == answer_model:
        return None
    entries = _entries(sys_config_doc)
    if any(m.get("name") == model for m in entries):
        return model
    from app.services.model_calls import admin_named

    if not admin_named(model, sys_config_doc):
        return None
    base = next((m for m in entries if m.get("name") == answer_model), None)
    if base is None or not str(base.get("endpoint") or "").strip():
        return None
    return model


def with_helper(sys_config_doc: Optional[dict], helper: str, answer_model: str) -> dict:
    """``sys_config_doc`` with ``helper`` in it: as configured, else on the
    answering model's endpoint, with its key and protocol."""
    from app.services.model_calls import with_model

    return with_model(helper, answer_model, sys_config_doc)


# (helper, answering model) while a turn's search runs on the helper with the
# fallback on; set by chat_service._build_multi_kb_segment.
_TURN: ContextVar[Optional[tuple[str, str]]] = ContextVar("kb_retrieval_helper_turn", default=None)


def fallback_enabled(sys_config_doc: Optional[dict]) -> bool:
    """Whether a failed helper step is asked of the answering model:
    ``chat_config["kb_retrieval_helper_fallback_enabled"]`` (default True)."""
    cfg = (sys_config_doc or {}).get("chat_config") or {}
    return bool(cfg.get("kb_retrieval_helper_fallback_enabled", True))


def fallback(model_name: Optional[str]) -> Optional[str]:
    """The answering model to ask a step ``model_name`` failed or ran late on,
    once: set while a turn's search runs on the helper ``model_name`` with the
    fallback on; None otherwise, so the answering model's own failures are not
    asked again."""
    turn = _TURN.get()
    if turn is None or not model_name or model_name != turn[0]:
        return None
    return turn[1]
