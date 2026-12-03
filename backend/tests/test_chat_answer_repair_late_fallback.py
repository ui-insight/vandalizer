"""When the second checker runs past its cap, ``answer_repair_late_fallback_enabled``
repairs on the first checker's findings alone — its contradicted sentences
and its missing points — instead of keeping the answer unchecked (the
2026-11-12 late-check probe). Off, a late second check keeps the answer."""

import asyncio
import dataclasses
import json

from app.services import chat_answer_repair as R

LABEL_5 = "Subpart D—Post Federal Award Requirements · § 200.308 · part 5"
LABEL_423 = "Subpart E—Cost Principles · § 200.423"
PART_5 = ("(10) A no-cost extension of the period of performance. All requests for no-cost extensions should be "
          "submitted at least 10 calendar days before the conclusion of the period of performance.")
PART_423 = "§ 200.423 Alcoholic beverages. The cost of alcoholic beverages is unallowable."
PASSAGES = [
    {"label": LABEL_423, "content": PART_423, "lead_in": None},
    {"label": LABEL_5, "content": PART_5, "lead_in": "(f) Revisions Requiring Prior Approval."},
]
ANSWER = (f"You must submit a no-cost extension request before the period ends. [Source: {LABEL_5}]\n"
          f"Alcoholic beverages are unallowable. [Source: {LABEL_423}]")
FIXED = (f"You should submit a no-cost extension request before the period ends. [Source: {LABEL_5}]\n"
         f"Requests should be submitted at least 10 calendar days before the conclusion of the period of "
         f"performance. [Source: {LABEL_5}]\n"
         f"Alcoholic beverages are unallowable. [Source: {LABEL_423}]")
TEN_DAYS = "at least 10 calendar days before the conclusion of the period of performance"
OFF = R.RepairConfig(checker="qwen", second_checker="kimi", repairer="qwen", second_check_seconds=0.1,
                     completeness=True)
ON = dataclasses.replace(OFF, late_fallback=True)


def _reply(*flagged, missing=(), n=2):
    return json.dumps({
        "sentences": [{"n": i, "label": "contradicted" if i in flagged else "ok",
                       "passage": "P2" if i in flagged else None,
                       "why": "the passage says 'should'" if i in flagged else ""}
                      for i in range(1, n + 1)],
        "missing": [{"passage": p, "what": w} for p, w in missing],
    })


def _repair(changed="1", added="1", answer=FIXED):
    return f"CHANGED: {changed}\nKEPT: none\nADDED: {added}\nANSWER:\n{answer}"


def _asker(replies, delays=None):
    calls = []

    async def ask(model, instructions, prompt, max_tokens):
        role = "repair" if instructions in (R.REPAIR_INSTRUCTIONS, R.REPAIR_COMPLETENESS_INSTRUCTIONS) else model
        calls.append({"role": role, "prompt": prompt})
        await asyncio.sleep((delays or {}).get(role, 0))
        reply = replies[role]
        if isinstance(reply, BaseException):
            raise reply
        return reply

    ask.calls = calls
    return ask


def test_the_fallback_is_on_with_the_check_unless_turned_off():
    # On with the check, as measured; its own setting turns it off.
    assert R.repair_config({"chat_config": {"answer_repair_enabled": True}}).late_fallback is True
    off = {"chat_config": {"answer_repair_enabled": True, "answer_repair_late_fallback_enabled": False}}
    assert R.repair_config(off).late_fallback is False
    # The check itself off: nothing runs, whatever this setting says.
    assert R.repair_config({"chat_config": {"answer_repair_enabled": False, "answer_repair_late_fallback_enabled": True}}) is None


async def test_off_a_late_second_check_keeps_the_answer():
    ask = _asker({"qwen": _reply(1, missing=[("P2", TEN_DAYS)]), "kimi": _reply(1), "repair": _repair()},
                 delays={"kimi": 2})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, OFF, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_late" and "late_fallback" not in rec
    assert all(c["role"] != "repair" for c in ask.calls)


async def test_on_a_late_second_check_repairs_on_the_first_checkers_flags_and_missing_points():
    ask = _asker({"qwen": _reply(1, missing=[("P2", TEN_DAYS)]), "kimi": _reply(), "repair": _repair()},
                 delays={"kimi": 2})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == FIXED and rec["outcome"] == "repaired" and rec["late_fallback"] is True
    assert rec["original_answer"] == ANSWER
    assert rec["checks"][1]["error"] == "timed_out"
    assert rec["repair"]["flagged"] == [1] and rec["repair"]["missing"] == [{"passage": 2, "what": TEN_DAYS}]
    assert [c["role"] for c in ask.calls].count("qwen") == 1  # the first check is reused, not asked again
    prompt = ask.calls[-1]["prompt"]
    assert "S1 contradicted by P2: the passage says 'should'" in prompt and f"M1 (stated by P2): {TEN_DAYS}" in prompt


async def test_on_a_missing_point_alone_is_enough_for_the_fallback():
    ask = _asker({"qwen": _reply(missing=[("P2", TEN_DAYS)]), "kimi": _reply(),
                  "repair": _repair(changed="none")}, delays={"kimi": 2})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == FIXED and rec["outcome"] == "repaired" and rec["late_fallback"] is True
    assert rec["repair"]["flagged"] == []


async def test_on_a_second_check_that_answers_in_time_still_needs_both_checkers():
    ask = _asker({"qwen": _reply(1), "kimi": _reply(), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_no_flags" and "late_fallback" not in rec


async def test_on_a_second_check_that_fails_otherwise_keeps_the_answer():
    ask = _asker({"qwen": _reply(1), "kimi": RuntimeError("503"), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_failed" and "late_fallback" not in rec


async def test_on_nothing_flagged_by_the_first_checker_still_ends_the_turn_at_once():
    ask = _asker({"qwen": _reply(), "kimi": _reply(1)}, delays={"kimi": 3})
    started = asyncio.get_running_loop().time()
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert asyncio.get_running_loop().time() - started < 1
    assert answer == ANSWER and rec["outcome"] == "no_flags"
