"""When the first checker runs out of time or replies unreadably,
``answer_repair_first_fallback_enabled`` waits for the second checker and,
when it labels a sentence contradicted or lists a missing point, repairs on
its findings alone instead of keeping the answer unchecked (the 2026-11-15
probe; the mirror of the late fallback). Off, a failed first check keeps the
answer as before."""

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
S1 = f"You must submit a no-cost extension request before the period ends. [Source: {LABEL_5}]"
S2 = f"Alcoholic beverages are unallowable. [Source: {LABEL_423}]"
S3 = "Wine at a department reception is allowable with prior approval."
ANSWER = "\n".join([S1, S2, S3])
FIXED = "\n".join([S1.replace("must", "should"),
                   f"Requests should be submitted at least 10 calendar days before the conclusion of the period of "
                   f"performance. [Source: {LABEL_5}]", S2])
TEN_DAYS = "at least 10 calendar days before the conclusion of the period of performance"
BASE = R.RepairConfig(checker="qwen", second_checker="kimi", repairer="qwen", completeness=True,
                      both_checkers=True, unsupported=True)
ON = dataclasses.replace(BASE, first_fallback=True)


def _reply(labels=None, missing=()):
    """A checker's reply: ``labels`` maps a sentence number to its label."""
    labels = labels or {}
    return json.dumps({
        "sentences": [{"n": i, "label": labels.get(i, "ok"),
                       "passage": "P2" if labels.get(i) == "contradicted" else None,
                       "why": f"kimi on S{i}" if i in labels else ""}
                      for i in range(1, 4)],
        "missing": [{"passage": p, "what": w} for p, w in missing],
    })


def _repair(changed="1, 3", added="1", answer=FIXED):
    return f"CHANGED: {changed}\nKEPT: none\nADDED: {added}\nANSWER:\n{answer}"


def _asker(replies, delays=None):
    calls = []

    async def ask(model, instructions, prompt, max_tokens):
        role = "repair" if instructions in R.REPAIR_INSTRUCTION_SET else model
        calls.append({"role": role, "instructions": instructions, "prompt": prompt})
        await asyncio.sleep((delays or {}).get(role, 0))
        reply = replies[role]
        if isinstance(reply, BaseException):
            raise reply
        return reply

    ask.calls = calls
    return ask


def _repair_prompt(ask):
    calls = [c for c in ask.calls if c["role"] == "repair"]
    assert len(calls) == 1
    return calls[0]["prompt"]


SECOND = _reply({1: "contradicted", 3: "unsupported"}, missing=[("P2", TEN_DAYS)])


def test_the_fallback_is_on_with_the_check_unless_turned_off():
    # On with the check, as measured; its own setting turns it off.
    assert R.repair_config({"chat_config": {"answer_repair_enabled": True}}).first_fallback is True
    off = {"chat_config": {"answer_repair_enabled": True, "answer_repair_first_fallback_enabled": False}}
    assert R.repair_config(off).first_fallback is False
    # The check itself off: nothing runs, whatever this setting says.
    assert R.repair_config({"chat_config": {"answer_repair_enabled": False, "answer_repair_first_fallback_enabled": True}}) is None


async def test_off_an_unreadable_first_check_keeps_the_answer():
    ask = _asker({"qwen": "not json", "kimi": SECOND, "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, BASE, ask)
    assert answer == ANSWER and rec["outcome"] == "check_failed" and "first_fallback" not in rec
    assert all(c["role"] != "repair" for c in ask.calls)


async def test_on_an_unreadable_first_check_repairs_on_the_second_checkers_findings():
    ask = _asker({"qwen": "not json", "kimi": SECOND, "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == FIXED and rec["outcome"] == "repaired" and rec["first_fallback"] is True
    assert rec["original_answer"] == ANSWER
    assert "error" in rec["checks"][0] and rec["checks"][1]["flagged"] == [1]
    assert rec["repair"]["flagged"] == [1] and rec["repair"]["unsupported"] == [3]
    assert rec["repair"]["missing"] == [{"passage": 2, "what": TEN_DAYS, "by": "second"}]
    prompt = _repair_prompt(ask)
    assert "S1 contradicted by P2: kimi on S1\nS3 unsupported: kimi on S3" in prompt
    assert f"M1 (stated by P2): {TEN_DAYS}" in prompt


async def test_on_a_first_check_out_of_time_waits_for_the_second(monkeypatch):
    monkeypatch.setattr(R, "CHECK_SECONDS", 0.05)
    ask = _asker({"qwen": _reply(), "kimi": SECOND, "repair": _repair()}, delays={"qwen": 2, "kimi": 0.2})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert rec["checks"][0]["error"] == "timed_out"
    assert answer == FIXED and rec["outcome"] == "repaired" and rec["first_fallback"] is True


async def test_on_a_missing_point_alone_is_enough():
    ask = _asker({"qwen": "not json", "kimi": _reply(missing=[("P2", TEN_DAYS)]),
                  "repair": _repair(changed="none")})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == FIXED and rec["outcome"] == "repaired" and rec["first_fallback"] is True
    assert rec["repair"]["flagged"] == []


async def test_on_a_second_check_with_no_findings_keeps_the_answer():
    ask = _asker({"qwen": "not json", "kimi": _reply({3: "unsupported"}), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "check_failed" and "first_fallback" not in rec
    assert len(rec["checks"]) == 2 and all(c["role"] != "repair" for c in ask.calls)


async def test_on_a_second_check_that_fails_too_keeps_the_answer():
    for second in (RuntimeError("503"), "not json"):
        ask = _asker({"qwen": "not json", "kimi": second, "repair": _repair()})
        answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
        assert answer == ANSWER and rec["outcome"] == "check_failed" and "first_fallback" not in rec
        assert "error" in rec["checks"][1]


async def test_on_a_second_check_out_of_time_keeps_the_answer():
    cfg = dataclasses.replace(ON, second_check_seconds=0.05)
    ask = _asker({"qwen": "not json", "kimi": SECOND, "repair": _repair()}, delays={"kimi": 2})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, cfg, ask)
    assert answer == ANSWER and rec["outcome"] == "check_failed"
    assert rec["checks"][1]["error"] == "timed_out"


async def test_on_without_a_second_checker_a_failed_first_check_keeps_the_answer():
    cfg = dataclasses.replace(ON, second_checker=None)
    ask = _asker({"qwen": "not json", "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, cfg, ask)
    assert answer == ANSWER and rec["outcome"] == "check_failed"


async def test_on_a_first_check_that_works_is_unchanged():
    # Nothing flagged by the first checker still ends the turn at once ...
    ask = _asker({"qwen": _reply(), "kimi": SECOND}, delays={"kimi": 3})
    started = asyncio.get_running_loop().time()
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert asyncio.get_running_loop().time() - started < 1
    assert answer == ANSWER and rec["outcome"] == "no_flags"
    # ... and a flag the second checker does not share is not repaired.
    ask = _asker({"qwen": _reply({1: "contradicted"}), "kimi": _reply(), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_no_flags" and "first_fallback" not in rec


async def test_on_without_the_both_checker_repair_the_second_checkers_findings_stand_alone():
    cfg = dataclasses.replace(ON, both_checkers=False)
    ask = _asker({"qwen": "not json", "kimi": SECOND, "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, cfg, ask)
    assert answer == FIXED and rec["first_fallback"] is True and "both_checkers" not in rec
    assert rec["repair"]["flagged"] == [1] and rec["repair"]["unsupported"] == [3]
    assert rec["repair"]["missing"] == [{"passage": 2, "what": TEN_DAYS}]
    # Unsupported sentences go only beside a contradicted one, as on a turn with one checker.
    ask = _asker({"qwen": "not json", "kimi": _reply({3: "unsupported"}, missing=[("P2", TEN_DAYS)]),
                  "repair": _repair(changed="none")})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, cfg, ask)
    assert rec["first_fallback"] is True and "unsupported" not in rec["repair"]
