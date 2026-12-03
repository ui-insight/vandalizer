"""When the fast checker flags a turn but the two checkers do not agree (no
contradicted sentence from each, no missing point from the same passage),
``answer_repair_second_alone_enabled`` repairs on the second checker's
findings when it found something itself, instead of keeping the answer (the
2026-11-16 replay). Off, such a turn ends second_check_no_flags as before."""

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
ALCOHOL = "The cost of alcoholic beverages is unallowable."
BASE = R.RepairConfig(checker="qwen", second_checker="kimi", repairer="qwen", completeness=True,
                      both_checkers=True, unsupported=True, late_fallback=True)
ON = dataclasses.replace(BASE, second_alone=True)


def _reply(labels=None, missing=(), who="kimi"):
    """A checker's reply: ``labels`` maps a sentence number to its label."""
    labels = labels or {}
    return json.dumps({
        "sentences": [{"n": i, "label": labels.get(i, "ok"),
                       "passage": "P2" if labels.get(i) == "contradicted" else None,
                       "why": f"{who} on S{i}" if i in labels else ""}
                      for i in range(1, 4)],
        "missing": [{"passage": p, "what": w} for p, w in missing],
    })


def _repair(changed="1", added="1", answer=FIXED):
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


# The fast checker lists a missing point from P1 only; the slow one flags S1
# and labels S3 unsupported, with no missing point: the two do not agree.
FIRST_MISSING = _reply(missing=[("P1", ALCOHOL)], who="qwen")
SECOND_FLAGS = _reply({1: "contradicted", 3: "unsupported"})


def test_it_is_on_with_the_check_unless_turned_off():
    # On with the check, as measured; its own setting turns it off.
    assert R.repair_config({"chat_config": {"answer_repair_enabled": True}}).second_alone is True
    off = {"chat_config": {"answer_repair_enabled": True, "answer_repair_second_alone_enabled": False}}
    assert R.repair_config(off).second_alone is False
    # The check itself off: nothing runs, whatever this setting says.
    assert R.repair_config({"chat_config": {"answer_repair_enabled": False, "answer_repair_second_alone_enabled": True}}) is None


async def test_off_a_turn_the_checkers_disagree_on_keeps_the_answer():
    ask = _asker({"qwen": FIRST_MISSING, "kimi": SECOND_FLAGS, "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, BASE, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_no_flags" and "second_alone" not in rec
    assert all(c["role"] != "repair" for c in ask.calls)


async def test_on_the_second_checkers_flags_are_repaired_with_both_missing_lists():
    ask = _asker({"qwen": FIRST_MISSING, "kimi": SECOND_FLAGS, "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == FIXED and rec["outcome"] == "repaired"
    assert rec["second_alone"] is True and rec["both_checkers"] is True and rec["original_answer"] == ANSWER
    assert rec["repair"]["flagged"] == [1] and rec["repair"]["unsupported"] == [3]
    assert rec["repair"]["missing"] == [{"passage": 1, "what": ALCOHOL, "by": "first"}]
    prompt = _repair_prompt(ask)
    assert "S1 contradicted by P2: kimi on S1\nS3 unsupported: kimi on S3" in prompt
    assert f"M1 (stated by P1): {ALCOHOL}" in prompt


async def test_on_a_missing_point_from_another_passage_opens_it():
    # The fast checker flags S1; the slow one only lists a point from a passage the fast one did not name.
    ask = _asker({"qwen": _reply({1: "contradicted"}, who="qwen"), "kimi": _reply(missing=[("P2", TEN_DAYS)]),
                  "repair": _repair(changed="none")})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == FIXED and rec["outcome"] == "repaired" and rec["second_alone"] is True
    assert rec["repair"]["flagged"] == []
    assert rec["repair"]["missing"] == [{"passage": 2, "what": TEN_DAYS, "by": "second"}]


async def test_on_an_unsupported_sentence_alone_opens_it_on_the_both_checker_repair():
    ask = _asker({"qwen": FIRST_MISSING, "kimi": _reply({3: "unsupported"}), "repair": _repair(changed="3")})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert rec["outcome"] == "repaired" and rec["second_alone"] is True
    assert rec["repair"]["flagged"] == [] and rec["repair"]["unsupported"] == [3]


async def test_on_an_unsupported_sentence_alone_is_not_enough_otherwise():
    for cfg in (dataclasses.replace(ON, unsupported=False), dataclasses.replace(ON, both_checkers=False)):
        ask = _asker({"qwen": FIRST_MISSING, "kimi": _reply({3: "unsupported"}), "repair": _repair()})
        answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, cfg, ask)
        assert answer == ANSWER and rec["outcome"] == "second_check_no_flags" and "second_alone" not in rec


async def test_on_a_second_check_with_no_findings_keeps_the_answer():
    ask = _asker({"qwen": _reply({1: "contradicted"}, who="qwen"), "kimi": _reply(), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_no_flags" and "second_alone" not in rec
    assert all(c["role"] != "repair" for c in ask.calls)


async def test_on_a_turn_the_checkers_agree_on_is_repaired_as_before():
    ask = _asker({"qwen": _reply({1: "contradicted"}, who="qwen"), "kimi": SECOND_FLAGS, "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == FIXED and rec["outcome"] == "repaired" and "second_alone" not in rec


async def test_on_nothing_from_the_first_checker_still_ends_the_turn_at_once():
    ask = _asker({"qwen": _reply(who="qwen"), "kimi": SECOND_FLAGS}, delays={"kimi": 3})
    started = asyncio.get_running_loop().time()
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert asyncio.get_running_loop().time() - started < 1
    assert answer == ANSWER and rec["outcome"] == "no_flags" and "second_alone" not in rec


async def test_on_a_late_or_failed_second_check_is_handled_as_before():
    late = dataclasses.replace(ON, second_check_seconds=0.05)
    ask = _asker({"qwen": FIRST_MISSING, "kimi": SECOND_FLAGS, "repair": _repair()}, delays={"kimi": 2})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, late, ask)
    assert rec["late_fallback"] is True and "second_alone" not in rec
    ask = _asker({"qwen": FIRST_MISSING, "kimi": RuntimeError("503"), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_failed" and "second_alone" not in rec


async def test_on_without_the_both_checker_repair_the_second_checkers_findings_stand_alone():
    cfg = dataclasses.replace(ON, both_checkers=False)
    second = _reply({1: "contradicted", 3: "unsupported"}, missing=[("P2", TEN_DAYS)])
    ask = _asker({"qwen": FIRST_MISSING, "kimi": second, "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, cfg, ask)
    assert answer == FIXED and rec["second_alone"] is True and "both_checkers" not in rec
    assert rec["repair"]["flagged"] == [1] and rec["repair"]["unsupported"] == [3]
    assert rec["repair"]["missing"] == [{"passage": 2, "what": TEN_DAYS}]


async def test_on_a_repair_that_changes_nothing_keeps_the_answer():
    ask = _asker({"qwen": FIRST_MISSING, "kimi": SECOND_FLAGS,
                  "repair": _repair(changed="none", added="none", answer=ANSWER)})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "unchanged" and rec["second_alone"] is True
