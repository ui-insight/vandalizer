"""``answer_repair_unsupported_enabled`` sends the repair the sentences the
checker whose flags it fixes labelled unsupported (no passage states them),
with that checker's reasons, beside the contradicted ones, and tells it to
keep each only where it follows from what a passage states. Which turns are
repaired does not change; a turn with no unsupported sentence gets the same
repair as before. Off, unsupported sentences never reach the repair."""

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
FIXED = "\n".join([S1.replace("must", "should"), S2])
TEN_DAYS = "at least 10 calendar days before the conclusion of the period of performance"
OFF = R.RepairConfig(checker="qwen", second_checker="kimi", repairer="qwen", completeness=True, both_checkers=True)
ON = dataclasses.replace(OFF, unsupported=True)


def _reply(labels, missing=(), who=""):
    """A checker's reply: ``labels`` maps a sentence number to its label."""
    return json.dumps({
        "sentences": [{"n": i, "label": labels.get(i, "ok"),
                       "passage": "P2" if labels.get(i) == "contradicted" else None,
                       "why": f"{who} on S{i}" if i in labels else ""}
                      for i in range(1, 4)],
        "missing": [{"passage": p, "what": w} for p, w in missing],
    })


def _repair(changed="1, 3", kept="none", added="none", answer=FIXED):
    return f"CHANGED: {changed}\nKEPT: {kept}\nADDED: {added}\nANSWER:\n{answer}"


def _asker(replies):
    calls = []

    async def ask(model, instructions, prompt, max_tokens):
        role = "repair" if instructions in R.REPAIR_INSTRUCTION_SET else model
        calls.append({"role": role, "instructions": instructions, "prompt": prompt})
        await asyncio.sleep(0)
        return replies[role]

    ask.calls = calls
    return ask


def _repair_call(ask):
    calls = [c for c in ask.calls if c["role"] == "repair"]
    assert len(calls) == 1
    return calls[0]


def test_the_switch_is_on_with_the_check_unless_turned_off():
    # On with the check, as measured; its own setting turns it off.
    assert R.repair_config({"chat_config": {"answer_repair_enabled": True}}).unsupported is True
    off = {"chat_config": {"answer_repair_enabled": True, "answer_repair_unsupported_enabled": False}}
    assert R.repair_config(off).unsupported is False
    # The check itself off: nothing runs, whatever this setting says.
    assert R.repair_config({"chat_config": {"answer_repair_enabled": False, "answer_repair_unsupported_enabled": True}}) is None


def test_the_instructions_add_the_unsupported_task_to_each_repair():
    for text in (R.REPAIR_UNSUPPORTED_INSTRUCTIONS, R.REPAIR_COMPLETENESS_UNSUPPORTED_INSTRUCTIONS):
        assert text.startswith(R._REPAIR_TASK + R._UNSUPPORTED_TASK)
        assert text.endswith("<the full corrected answer>")
        assert "Do not supply the claim from your own knowledge" in text
    assert "ADDED:" in R.REPAIR_COMPLETENESS_UNSUPPORTED_INSTRUCTIONS
    assert "ADDED:" not in R.REPAIR_UNSUPPORTED_INSTRUCTIONS
    assert R.REPAIR_COMPLETENESS_UNSUPPORTED_INSTRUCTIONS.endswith(
        R.REPAIR_COMPLETENESS_INSTRUCTIONS[len(R._REPAIR_TASK):])
    assert R.repair_instructions(True, False) == R.REPAIR_COMPLETENESS_INSTRUCTIONS
    assert R.repair_instructions(False, False) == R.REPAIR_INSTRUCTIONS
    assert R.repair_instructions(True, True) == R.REPAIR_COMPLETENESS_UNSUPPORTED_INSTRUCTIONS
    assert R.repair_instructions(False, True) == R.REPAIR_UNSUPPORTED_INSTRUCTIONS


def test_where_the_passages_are_silent_the_repair_says_so_about_the_passages_not_the_rules():
    task = R._UNSUPPORTED_TASK
    assert "say plainly that the passages provided do not state it" in task
    assert "The passages are excerpts, not the whole rule" in task
    assert ("Never write that the regulations, the policy or the agency do not set, require or address it."
            in task)
    assert 'do not put a "generally" or "typically" claim in its place' in task
    # Only the unsupported task carries it; the contradicted-only repair is as before.
    assert "passages provided do not state" not in R.REPAIR_INSTRUCTIONS
    assert "passages provided do not state" not in R.REPAIR_COMPLETENESS_INSTRUCTIONS


def test_the_prompt_names_an_unsupported_sentence_with_its_reason_in_sentence_order():
    sents = [(s, R.cited_ids(s, PASSAGES)) for s in R.split_answer(ANSWER)]
    flags = [{"n": 1, "label": "contradicted", "passage": 2, "why": "says should"},
             {"n": 3, "label": "unsupported", "passage": None, "why": "no passage on receptions"}]
    prompt = R.repair_prompt("Q?", None, PASSAGES, ANSWER, sents, flags, [])
    assert "S1 contradicted by P2: says should\nS3 unsupported: no passage on receptions" in prompt


async def test_off_unsupported_sentences_never_reach_the_repair():
    ask = _asker({"qwen": _reply({1: "contradicted", 3: "unsupported"}, who="qwen"),
                  "kimi": _reply({1: "contradicted", 3: "unsupported"}, who="kimi"), "repair": _repair(changed="1")})
    _, rec = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, OFF, ask)
    assert rec["outcome"] == "repaired" and "unsupported" not in rec["repair"]
    call = _repair_call(ask)
    assert call["instructions"] == R.REPAIR_COMPLETENESS_INSTRUCTIONS
    assert "unsupported" not in call["prompt"].split("CHECKER FLAGS:")[1]


async def test_on_the_second_checkers_unsupported_sentences_go_to_the_repair_with_its_reasons():
    ask = _asker({"qwen": _reply({1: "contradicted", 2: "unsupported"}, who="qwen"),
                  "kimi": _reply({1: "contradicted", 3: "unsupported"}, who="kimi"), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, ON, ask)
    assert answer == FIXED and rec["outcome"] == "repaired"
    assert rec["repair"]["flagged"] == [1] and rec["repair"]["unsupported"] == [3]
    assert rec["repair"]["changed"] == [1, 3]
    call = _repair_call(ask)
    assert call["instructions"] == R.REPAIR_COMPLETENESS_UNSUPPORTED_INSTRUCTIONS
    flags = call["prompt"].split("CHECKER FLAGS:")[1]
    assert "S1 contradicted by P2: kimi on S1\nS3 unsupported: kimi on S3" in flags
    assert "qwen" not in flags and "S2 unsupported" not in flags


async def test_on_a_turn_with_no_unsupported_sentence_gets_the_same_repair_as_before():
    replies = {"qwen": _reply({1: "contradicted"}, missing=[("P2", TEN_DAYS)]),
               "kimi": _reply({1: "contradicted"}, missing=[("P2", TEN_DAYS)]), "repair": _repair(changed="1")}
    off, on = _asker(replies), _asker(replies)
    out_off = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, OFF, off)
    out_on = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, ON, on)
    assert _repair_call(on) == _repair_call(off)
    assert out_on[0] == out_off[0] and "unsupported" not in out_on[1]["repair"]


async def test_on_when_a_turn_is_repaired_does_not_change():
    # Only unsupported labels from both checkers: not sent to repair, as before.
    ask = _asker({"qwen": _reply({3: "unsupported"}), "kimi": _reply({3: "unsupported"}), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "no_flags"
    # The first checker flags, the second labels a sentence unsupported only: kept, as before.
    ask = _asker({"qwen": _reply({1: "contradicted"}), "kimi": _reply({3: "unsupported"}), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_no_flags"
    assert all(c["role"] != "repair" for c in ask.calls)


async def test_on_a_turn_sent_by_missing_points_alone_still_checks_the_unsupported_sentence():
    ask = _asker({"qwen": _reply({}, missing=[("P2", TEN_DAYS)]),
                  "kimi": _reply({3: "unsupported"}, missing=[("P2", TEN_DAYS)], who="kimi"),
                  "repair": _repair(changed="3", added="1")})
    _, rec = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, ON, ask)
    assert rec["outcome"] == "repaired"
    assert rec["repair"]["flagged"] == [] and rec["repair"]["unsupported"] == [3]
    assert "S3 unsupported: kimi on S3" in _repair_call(ask)["prompt"]


async def test_on_a_kept_unsupported_sentence_leaves_the_answer_as_it_was():
    ask = _asker({"qwen": _reply({1: "contradicted"}), "kimi": _reply({1: "contradicted", 3: "unsupported"}),
                  "repair": _repair(changed="none", kept="1, 3", answer=ANSWER)})
    answer, rec = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, ON, ask)
    assert answer == ANSWER and rec["outcome"] == "unchanged" and rec["repair"]["kept"] == [1, 3]


async def test_on_without_both_checkers_the_first_checkers_unsupported_sentences_go_when_both_flagged():
    config = dataclasses.replace(ON, both_checkers=False)
    ask = _asker({"qwen": _reply({1: "contradicted", 3: "unsupported"}, who="qwen"),
                  "kimi": _reply({1: "contradicted", 2: "unsupported"}, who="kimi"), "repair": _repair()})
    _, rec = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, config, ask)
    assert rec["repair"]["flagged"] == [1] and rec["repair"]["unsupported"] == [3]
    assert "S3 unsupported: qwen on S3" in _repair_call(ask)["prompt"]
    # Sent by missing points alone (no shared flag): the first checker's flags are not used, nor its unsupported.
    ask = _asker({"qwen": _reply({3: "unsupported"}, missing=[("P2", TEN_DAYS)]),
                  "kimi": _reply({}, missing=[("P2", TEN_DAYS)]), "repair": _repair(changed="none", added="1")})
    _, rec = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, config, ask)
    assert rec["repair"]["flagged"] == [] and "unsupported" not in rec["repair"]
    assert _repair_call(ask)["instructions"] == R.REPAIR_COMPLETENESS_INSTRUCTIONS


async def test_on_a_late_second_check_with_the_fallback_uses_the_first_checkers_unsupported_sentences():
    config = dataclasses.replace(ON, second_check_seconds=0.1, late_fallback=True)
    calls = []

    async def ask(model, instructions, prompt, max_tokens):
        role = "repair" if instructions in R.REPAIR_INSTRUCTION_SET else model
        calls.append({"role": role, "prompt": prompt})
        if role == "kimi":
            await asyncio.sleep(2)
        return {"qwen": _reply({1: "contradicted", 3: "unsupported"}, who="qwen"), "kimi": _reply({}),
                "repair": _repair()}[role]

    _, rec = await R.check_and_repair(ANSWER, "Is it allowable?", PASSAGES, config, ask)
    assert rec["late_fallback"] is True and rec["repair"]["unsupported"] == [3]
    assert "S3 unsupported: qwen on S3" in [c for c in calls if c["role"] == "repair"][0]["prompt"]
