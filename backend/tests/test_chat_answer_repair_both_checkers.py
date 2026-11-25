"""``answer_repair_both_checkers_enabled`` repairs a turn the two checkers
send to repair on both checkers' findings: the second checker's flagged
sentences with its reasons, and both checkers' missing points (the second
checker's first, repeats dropped, at most ``MAX_MISSING_BOTH``). When a turn
is repaired at all does not change. Off, the repair takes the first
checker's flags and its missing points the second confirmed, as before."""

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
         f"Alcoholic beverages are unallowable. [Source: {LABEL_423}]")
TEN_DAYS = "at least 10 calendar days before the conclusion of the period of performance"
REVISIONS = "Revisions Requiring Prior Approval"
ALCOHOL = "The cost of alcoholic beverages is unallowable"
OFF = R.RepairConfig(checker="qwen", second_checker="kimi", repairer="qwen", completeness=True)
ON = dataclasses.replace(OFF, both_checkers=True)


def _reply(*flagged, missing=(), why="the passage says 'should'", n=2):
    return json.dumps({
        "sentences": [{"n": i, "label": "contradicted" if i in flagged else "ok",
                       "passage": "P2" if i in flagged else None, "why": why if i in flagged else ""}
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
        return replies[role]

    ask.calls = calls
    return ask


def _whats(rec):
    return [(m["passage"], m["what"], m.get("by")) for m in rec["repair"]["missing"]]


def test_the_switch_is_on_with_the_check_unless_turned_off():
    # On with the check, as measured; its own setting turns it off.
    assert R.repair_config({"chat_config": {"answer_repair_enabled": True}}).both_checkers is True
    off = {"chat_config": {"answer_repair_enabled": True, "answer_repair_both_checkers_enabled": False}}
    assert R.repair_config(off).both_checkers is False
    # The check itself off: nothing runs, whatever this setting says.
    assert R.repair_config({"chat_config": {"answer_repair_enabled": False, "answer_repair_both_checkers_enabled": True}}) is None


async def test_off_the_repair_takes_the_first_checkers_flags_and_confirmed_points():
    ask = _asker({"qwen": _reply(1, 2, missing=[("P2", TEN_DAYS), ("P1", ALCOHOL)], why="qwen's reason"),
                  "kimi": _reply(2, missing=[("P2", REVISIONS)], why="kimi's reason"), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, OFF, ask)
    assert answer == FIXED and rec["outcome"] == "repaired" and "both_checkers" not in rec
    assert rec["repair"]["flagged"] == [1, 2]
    assert rec["repair"]["missing"] == [{"passage": 2, "what": TEN_DAYS}]
    assert "kimi's reason" not in ask.calls[-1]["prompt"]


async def test_on_the_repair_fixes_only_the_second_checkers_sentences_with_its_reasons():
    ask = _asker({"qwen": _reply(1, 2, why="qwen's reason"), "kimi": _reply(2, why="kimi's reason"),
                  "repair": _repair(changed="2", added="none")})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == FIXED and rec["outcome"] == "repaired" and rec["both_checkers"] is True
    assert rec["repair"]["flagged"] == [2]
    prompt = ask.calls[-1]["prompt"]
    assert "S2 contradicted by P2: kimi's reason" in prompt
    assert "qwen's reason" not in prompt and "S1 contradicted" not in prompt


async def test_on_a_sentence_only_the_second_checker_flagged_is_fixed_when_missing_points_send_the_turn():
    ask = _asker({"qwen": _reply(missing=[("P2", TEN_DAYS)]),
                  "kimi": _reply(1, missing=[("P2", REVISIONS)], why="kimi's reason"), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert rec["outcome"] == "repaired" and rec["repair"]["flagged"] == [1]
    assert _whats(rec) == [(2, REVISIONS, "second"), (2, TEN_DAYS, "first")]
    prompt = ask.calls[-1]["prompt"]
    assert "S1 contradicted by P2: kimi's reason" in prompt
    assert f"M1 (stated by P2): {REVISIONS}" in prompt and f"M2 (stated by P2): {TEN_DAYS}" in prompt


async def test_on_a_point_from_a_passage_only_the_second_checker_named_is_added():
    ask = _asker({"qwen": _reply(missing=[("P2", TEN_DAYS)]),
                  "kimi": _reply(missing=[("P2", REVISIONS), ("P1", ALCOHOL)]), "repair": _repair(changed="none")})
    _, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert _whats(rec) == [(2, REVISIONS, "second"), (1, ALCOHOL, "second"), (2, TEN_DAYS, "first")]


async def test_on_a_point_both_checkers_listed_is_given_once():
    reworded = "requests at least 10 calendar days before the conclusion of the period of performance"
    ask = _asker({"qwen": _reply(missing=[("P2", reworded)]), "kimi": _reply(missing=[("P2", TEN_DAYS)]),
                  "repair": _repair(changed="none")})
    _, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert _whats(rec) == [(2, TEN_DAYS, "second")]


async def test_on_the_points_are_capped():
    first = [("P2", f"first point number {w}") for w in ("alpha", "beta", "gamma")]
    second = [("P2", TEN_DAYS), ("P1", ALCOHOL), ("P2", REVISIONS)]
    ask = _asker({"qwen": _reply(missing=first), "kimi": _reply(missing=second), "repair": _repair(changed="none")})
    _, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert len(rec["repair"]["missing"]) == R.MAX_MISSING_BOTH == 4
    assert [m["by"] for m in rec["repair"]["missing"]] == ["second", "second", "second", "first"]


async def test_on_when_a_turn_is_repaired_does_not_change():
    # One checker flags, the other finds nothing: kept, as before.
    ask = _asker({"qwen": _reply(1), "kimi": _reply(), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_no_flags"
    # Missing points from different passages and no shared flag: kept, as before.
    ask = _asker({"qwen": _reply(missing=[("P1", ALCOHOL)]), "kimi": _reply(missing=[("P2", TEN_DAYS)]),
                  "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_no_flags"
    assert all(c["role"] != "repair" for c in ask.calls)


async def test_on_a_late_second_check_with_the_fallback_uses_the_first_checkers_findings():
    config = dataclasses.replace(ON, second_check_seconds=0.1, late_fallback=True)
    ask = _asker({"qwen": _reply(1, missing=[("P2", TEN_DAYS)]), "kimi": _reply(2), "repair": _repair()},
                 delays={"kimi": 2})
    _, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, config, ask)
    assert rec["outcome"] == "repaired" and rec["late_fallback"] is True and "both_checkers" not in rec
    assert rec["repair"]["flagged"] == [1] and rec["repair"]["missing"] == [{"passage": 2, "what": TEN_DAYS}]


def test_same_point():
    assert R.same_point({"what": TEN_DAYS}, {"what": "Requests: " + TEN_DAYS + "."})
    assert not R.same_point({"what": TEN_DAYS}, {"what": REVISIONS})
    assert not R.same_point({"what": ""}, {"what": TEN_DAYS})
