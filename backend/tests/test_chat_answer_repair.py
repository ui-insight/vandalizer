"""A KB chat answer is checked against every passage the model saw, and
rewritten only where two checkers both find a sentence contradicted — the
check and repair the 2026-10-28 error study measured ("must" for the
passage's "should")."""

import asyncio
import json

import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

from app.services import chat_answer_repair as R
from app.services import chat_service

LABEL_5 = "Subpart D—Post Federal Award Requirements · § 200.308 · part 5"
LABEL_423 = "Subpart E—Cost Principles · § 200.423"
LABEL_HY = "NSF 24-1 PAPPG Chapter VII-B"
PART_5 = ("(10) A no-cost extension of the period of performance. All requests for no-cost extensions should be "
          "submitted at least 10 calendar days before the conclusion of the period of performance.")
PART_423 = "§ 200.423 Alcoholic beverages. The cost of alcoholic beverages is unallowable."
PASSAGES = [
    {"label": LABEL_423, "content": PART_423, "lead_in": None},
    {"label": LABEL_5, "content": PART_5, "lead_in": "(f) Revisions Requiring Prior Approval."},
]
ANSWER = (f"You must submit a no-cost extension request at least 10 calendar days before the period ends. "
          f"[Source: {LABEL_5}]\n"
          f"Alcoholic beverages are unallowable. [Source: {LABEL_423}]")
FIXED = (f"You should submit a no-cost extension request at least 10 calendar days before the period ends. "
         f"[Source: {LABEL_5}]\n"
         f"Alcoholic beverages are unallowable. [Source: {LABEL_423}]")
CONFIG = R.RepairConfig(checker="qwen", second_checker="kimi", repairer="qwen", second_check_seconds=5.0)


def _labels(*flagged, n=2):
    return json.dumps({"sentences": [
        {"n": i, "label": "contradicted" if i in flagged else "ok", "passage": "P2" if i in flagged else None,
         "why": "the passage says 'should be submitted'" if i in flagged else ""}
        for i in range(1, n + 1)
    ]})


def _repair(changed="1", answer=FIXED):
    return f"CHANGED: {changed}\nKEPT: none\nANSWER:\n{answer}"


def _asker(replies, delays=None):
    """An ask that answers each checker by model name and the repair by
    "repair": a reply string, an exception to raise, or a list of them given
    in turn (the last one repeats). Records each call."""
    calls = []

    async def ask(model, instructions, prompt, max_tokens):
        role = "repair" if instructions == R.REPAIR_INSTRUCTIONS else model
        calls.append({"role": role, "model": model, "prompt": prompt})
        await asyncio.sleep((delays or {}).get(role, 0))
        reply = replies[role]
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        if isinstance(reply, BaseException):
            raise reply
        return reply

    ask.calls = calls
    return ask


# ------------------------------------------------------------------ setting

def test_the_step_is_on_unless_chat_config_turns_it_off():
    # On by default, as live on the KB accuracy eval's configuration.
    on = R.repair_config({"chat_config": {"answer_repair_enabled": True}})
    assert on is not None
    assert R.repair_config(None) == R.repair_config({}) == on
    assert R.repair_config({"chat_config": {"microcompact_enabled": True}}) == on
    assert R.repair_config({"chat_config": {"answer_repair_enabled": False}}) is None


EXTENSIONS = dict(completeness=True, name_passage=True, late_fallback=True, both_checkers=True, unsupported=True,
                  first_fallback=True, second_alone=True)


def test_on_it_defaults_to_qwen_checking_and_repairing_with_kimi_capped_at_20_s_and_every_extension():
    cfg = R.repair_config({"chat_config": {"answer_repair_enabled": True}})
    assert cfg == R.RepairConfig(checker="qwen/qwen3.5-122b", second_checker="moonshotai/kimi-k3",
                                 repairer="qwen/qwen3.5-122b", second_check_seconds=20.0, **EXTENSIONS)


def test_each_extension_is_turned_off_by_its_own_setting():
    keys = {"completeness": "answer_repair_completeness_enabled", "name_passage": "answer_check_name_passage_enabled",
            "late_fallback": "answer_repair_late_fallback_enabled",
            "both_checkers": "answer_repair_both_checkers_enabled",
            "unsupported": "answer_repair_unsupported_enabled",
            "first_fallback": "answer_repair_first_fallback_enabled",
            "second_alone": "answer_repair_second_alone_enabled"}
    for field, key in keys.items():
        cfg = R.repair_config({"chat_config": {"answer_repair_enabled": True, key: False}})
        assert getattr(cfg, field) is False
        assert all(getattr(cfg, other) is True for other in keys if other != field)


def test_an_empty_second_checker_repairs_on_the_first_checkers_flags_alone():
    cfg = R.repair_config({"chat_config": {
        "answer_repair_enabled": True, "answer_repair_checker_model": "a", "answer_repair_second_checker_model": "",
        "answer_repair_model": "b", "answer_repair_second_check_seconds": "x",
    }})
    assert cfg == R.RepairConfig(checker="a", second_checker=None, repairer="b", second_check_seconds=20.0,
                                 **EXTENSIONS)


def test_with_the_setting_the_checkers_are_asked_to_name_the_passage_behind_every_ok_claim():
    on = R.repair_config({"chat_config": {"answer_repair_enabled": True, "answer_check_name_passage_enabled": True,
                                          "answer_repair_completeness_enabled": False}})
    assert on.name_passage is True and CONFIG.name_passage is False
    assert R.check_instructions(CONFIG) is R.CHECK_INSTRUCTIONS
    assert R.check_instructions(R.RepairConfig("a", None, "a", completeness=True)) is R.COMPLETENESS_INSTRUCTIONS
    named = R.check_instructions(on)
    assert named is R.CHECK_INSTRUCTIONS_NAMED and named.startswith(R._CHECK_TASK)
    assert 'For every "ok" sentence that makes a claim, name the passage that states it' in named
    assert '"passage": <P number; required for an ok sentence that makes a claim' in named
    assert '"passage": <P number or null>' not in named and "missing" not in named
    both = R.check_instructions(R.RepairConfig("a", None, "a", completeness=True, name_passage=True))
    assert both is R.COMPLETENESS_INSTRUCTIONS_NAMED
    assert 'name the passage that states it' in both and '"missing": [{"passage": <P number>' in both


async def test_the_named_passage_instructions_keep_the_completeness_reading():
    reply = json.dumps({"sentences": [{"n": 1, "label": "ok", "passage": "P2", "why": ""}],
                        "missing": [{"passage": 1, "what": "alcohol is unallowable"}]})

    async def ask(model, instructions, prompt, max_tokens):
        assert instructions is R.COMPLETENESS_INSTRUCTIONS_NAMED
        return reply

    rec = await R._check(ask, "qwen", "p", 1, 5.0, instructions=R.COMPLETENESS_INSTRUCTIONS_NAMED, n_passages=2)
    assert rec["labels"][0]["passage"] == 2 and rec["missing"] == [{"passage": 1, "what": "alcohol is unallowable"}]


async def test_the_check_runs_with_the_named_passage_instructions_when_the_setting_is_on():
    seen = []

    async def ask(model, instructions, prompt, max_tokens):
        seen.append(instructions)
        return _labels()

    cfg = R.RepairConfig(checker="qwen", second_checker=None, repairer="qwen", name_passage=True)
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, cfg, ask)
    assert answer == ANSWER and rec["outcome"] == "no_flags"
    assert seen == [R.CHECK_INSTRUCTIONS_NAMED]


def test_only_kb_answers_without_attached_documents_or_other_tools_are_in_scope():
    kb = [{"tool_name": "search_knowledge_base"}, {"tool_name": "list_knowledge_bases"}]
    assert R.in_scope([], attached_documents=False)
    assert R.in_scope(kb, attached_documents=False)
    assert not R.in_scope([], attached_documents=True)
    assert not R.in_scope([*kb, {"tool_name": "fetch_url"}], attached_documents=False)


# ----------------------------------------------------------------- passages

def test_passages_are_the_prefetched_ones_then_the_searched_ones_each_once():
    prefetched = {1: {"content": "Alpha passage text.", "lead_in": "Lead A"},
                  2: {"content": "Delta passage text.", "lead_in": None}}
    citations = [
        {"ref": 1, "cite_label": "a.pdf, p. 3"},
        {"ref": 2, "cite_label": "a.pdf, p. 3"},
        {"ref": 3, "cite_label": "b.pdf, p. 1"},
        {"ref": 4, "cite_label": "a.pdf, p. 3"},
        {"ref": 5, "cite_label": "b.pdf, p. 1"},
        {"cite_label": "a web page"},
    ]
    tool_texts = {3: "Beta passage text.", 4: "ALPHA   passage text.", 5: "Gamma."}   # 4 repeats snippet 1
    assert R.turn_passages(prefetched, citations, tool_texts) == [
        {"ref": 1, "label": "S1 · a.pdf, p. 3", "content": "Alpha passage text.", "lead_in": "Lead A"},
        {"ref": 2, "label": "S2 · a.pdf, p. 3", "content": "Delta passage text.", "lead_in": None},
        {"ref": None, "label": "b.pdf, p. 1", "content": "Beta passage text.", "lead_in": None},
        # A search's label repeated on another passage is told apart.
        {"ref": None, "label": "b.pdf, p. 1 (2)", "content": "Gamma.", "lead_in": None},
    ]
    assert R.turn_passages({}, [], {}) == []


def test_snippet_numbers_are_read_as_labels_and_put_back():
    passages = R.turn_passages({1: {"content": PART_423}, 2: {"content": PART_5}},
                               [{"ref": 1, "cite_label": "UG, p. 9"}, {"ref": 2, "cite_label": "UG, p. 4"}], {})
    answer = "Alcohol is unallowable [S1]. Ask 10 days ahead [S2, S1]. Not this one [S9]. It is also asked again (S2)."
    labelled = R.to_labels(answer, passages)
    assert labelled == ("Alcohol is unallowable [Source: S1 · UG, p. 9]. "
                        "Ask 10 days ahead [Source: S2 · UG, p. 4; S1 · UG, p. 9]. "
                        "Not this one [S9]. It is also asked again [Source: S2 · UG, p. 4].")
    # The sentences name the passages their citations do.
    sents = R.split_answer(labelled)
    assert [R.cited_ids(s, passages) for s in sents] == [[1], [1, 2], [], [2]]
    assert R.to_refs(labelled) == "Alcohol is unallowable [S1]. Ask 10 days ahead [S2, S1]. Not this one [S9]. It is also asked again [S2]."
    # A citation by name stays as written beside the numbers.
    assert R.to_refs("x [Source: S1 · UG, p. 9; b.pdf, p. 1]") == "x [S1] [Source: b.pdf, p. 1]"
    assert R.to_refs("y [Source: b.pdf, p. 1]") == "y [Source: b.pdf, p. 1]"


def test_sentences_keep_their_citations_and_name_the_passages_they_cite():
    answer = (f"**Short answer:** no. [Source: {LABEL_423}]\n"
              f"The cost of alcoholic beverages is unallowable. It cannot be charged.\n[Source: {LABEL_423}]\n"
              "Ok.")
    sents = R.split_answer(answer)
    assert sents == [f"**Short answer:** no. [Source: {LABEL_423}]",
                     "The cost of alcoholic beverages is unallowable.",
                     f"It cannot be charged. [Source: {LABEL_423}]"]
    assert [R.cited_ids(s, PASSAGES) for s in sents] == [[1], [], [1]]


def test_the_checker_sees_every_passage_and_each_sentence_with_what_it_cites():
    sents = [(s, R.cited_ids(s, PASSAGES)) for s in R.split_answer(ANSWER)]
    prompt = R.check_prompt("When are extension requests due?", "Earlier?", PASSAGES, sents)
    assert prompt.startswith("QUESTION: When are extension requests due?\nEARLIER QUESTION IN THIS CONVERSATION: Earlier?")
    assert f"[P1] {LABEL_423}\n{PART_423}" in prompt
    assert f"[P2] {LABEL_5}\n[Lead-in, earlier in this section: (f) Revisions Requiring Prior Approval.]\n{PART_5}" in prompt
    assert "S1 (cites P2): You must submit a no-cost extension request" in prompt
    assert "S2 (cites P1): Alcoholic beverages are unallowable." in prompt
    assert "[Source:" not in prompt.split("ANSWER SENTENCES:")[1]


# ------------------------------------------------------------------ parsing

def test_a_checker_reply_is_read_past_think_blocks_and_code_fences():
    reply = "<think>hm</think>\n```json\n" + _labels(1) + "\n```"
    labels = R.parse_check(reply)
    assert labels[0] == {"n": 1, "label": "contradicted", "passage": 2, "why": "the passage says 'should be submitted'"}
    assert [s["n"] for s in R.contradicted(labels, 2)] == [1]


def test_flags_outside_the_answer_or_without_a_number_are_dropped():
    labels = R.parse_check(json.dumps({"sentences": [
        {"n": 7, "label": "contradicted"}, {"n": True, "label": "contradicted"},
        {"n": "1", "label": "contradicted"}, {"n": 2, "label": "Contradicted", "passage": 4}, "junk",
    ]}))
    assert [s["n"] for s in R.contradicted(labels, 2)] == [2]
    assert labels[-1]["passage"] == 4


@pytest.mark.parametrize("reply", ["no json here", "[1, 2]", '{"sentences": "none"}'])
def test_an_unreadable_checker_reply_raises(reply):
    with pytest.raises(ValueError):
        R.parse_check(reply)


def test_a_checker_reply_with_a_raw_newline_or_tab_inside_a_string_is_read():
    # qwen's most common unreadable reply in the A/B: "Invalid control character".
    reply = '{"sentences": [{"n": 1, "label": "contradicted", "passage": "P2", "why": "it says\n\t\'should\'"}]}'
    with pytest.raises(json.JSONDecodeError):
        json.loads(reply)
    assert R.parse_check(reply) == [{"n": 1, "label": "contradicted", "passage": 2, "why": "it says\n\t'should'"}]


def test_a_repair_reply_gives_the_answer_and_the_sentences_it_changed_and_kept():
    answer, changed, kept = R.parse_repair(f"CHANGED: 1, 3\nKEPT: 2\nANSWER:\n{FIXED}\n", PASSAGES)
    assert (answer, changed, kept) == (FIXED, [1, 3], [2])
    assert R.parse_repair(_repair("none"), PASSAGES)[1] == []
    with pytest.raises(ValueError):
        R.parse_repair("CHANGED: 1\nKEPT: none\n", PASSAGES)
    with pytest.raises(ValueError):
        R.parse_repair("CHANGED: 1\nANSWER:\n   \n", PASSAGES)


def test_clean_drops_copied_sentence_prefixes_and_cites_by_label():
    text = ("- **S1** (cites P2): You should submit it 10 days before.\n"
            "S2 (no citation): Ask your sponsored programs office.\n"
            "Alcohol is unallowable [P1]. Both say so [Source: P1; P2], and [P1, P2].")
    assert R.clean(text, PASSAGES) == (
        f"- You should submit it 10 days before. [Source: {LABEL_5}]\n"
        "Ask your sponsored programs office.\n"
        f"Alcohol is unallowable [Source: {LABEL_423}]. Both say so [Source: {LABEL_423}] [Source: {LABEL_5}], "
        f"and [Source: {LABEL_423}] [Source: {LABEL_5}]."
    )


def test_clean_snaps_a_label_retyped_with_other_hyphens_back_to_the_passages_own():
    passages = [{"label": LABEL_HY, "content": "x"}, {"label": LABEL_5, "content": "y"}]
    retyped = "NSF 24‑1 PAPPG Chapter VII‐B"
    assert R.clean(f"It says so. [Source: {retyped}; {LABEL_5}]", passages) == \
        f"It says so. [Source: {LABEL_HY}; {LABEL_5}]"
    assert R.clean("Elsewhere. [Source: Some other guide]", passages) == "Elsewhere. [Source: Some other guide]"


# ---------------------------------------------------------- gate and repair

async def test_both_checkers_flag_and_the_repair_replaces_the_answer():
    ask = _asker({"qwen": _labels(1), "kimi": _labels(1, 2), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "When?", PASSAGES, CONFIG, ask, prev_question="Before?")
    assert answer == FIXED
    assert rec["outcome"] == "repaired" and rec["original_answer"] == ANSWER
    assert [c["model"] for c in rec["checks"]] == ["qwen", "kimi"]
    assert [c["flagged"] for c in rec["checks"]] == [[1], [1, 2]]
    assert rec["repair"] == {"model": "qwen", "flagged": [1], "changed": [1], "kept": [], "unchanged": False,
                             "seconds": rec["repair"]["seconds"]}
    # Repaired on the first checker's flags, with its reasons.
    prompt = ask.calls[-1]["prompt"]
    assert "CHECKER FLAGS:\nS1 contradicted by P2: the passage says 'should be submitted'" in prompt
    assert f"ANSWER:\n{ANSWER}\n" in prompt and f"[P2] label: {LABEL_5}" in prompt
    assert "EARLIER QUESTION IN THIS CONVERSATION: Before?" in prompt


async def test_nothing_flagged_by_the_first_checker_ends_the_turn_without_waiting_for_the_second():
    ask = _asker({"qwen": _labels(), "kimi": _labels(1)}, delays={"kimi": 3})
    started = asyncio.get_running_loop().time()
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert asyncio.get_running_loop().time() - started < 1
    assert answer == ANSWER and rec["outcome"] == "no_flags"
    assert rec["checks"][1] == {"model": "kimi", "cancelled": True}
    assert "repair" not in rec and "original_answer" not in rec


async def test_a_second_checker_that_flags_nothing_keeps_the_answer():
    ask = _asker({"qwen": _labels(1), "kimi": _labels()})
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_no_flags"
    assert all(c["role"] != "repair" for c in ask.calls)


async def test_a_second_check_past_its_cap_keeps_the_answer():
    ask = _asker({"qwen": _labels(1), "kimi": _labels(1)}, delays={"kimi": 2})
    config = R.RepairConfig(checker="qwen", second_checker="kimi", repairer="qwen", second_check_seconds=0.1)
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, config, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_late"
    assert rec["checks"][1]["error"] == "timed_out"
    assert all(c["role"] != "repair" for c in ask.calls)


@pytest.mark.parametrize("first, outcome", [
    (RuntimeError("503 from the endpoint"), "check_failed"),
    ("I could not read the passages.", "check_failed"),
])
async def test_a_failed_or_unreadable_first_check_keeps_the_answer(first, outcome):
    ask = _asker({"qwen": first, "kimi": _labels(1)}, delays={"kimi": 3})
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert answer == ANSWER and rec["outcome"] == outcome and rec["checks"][0]["error"]
    assert rec["checks"][1] == {"model": "kimi", "cancelled": True}


async def test_an_unreadable_check_is_asked_for_once_more_and_then_counts():
    ask = _asker({"qwen": ['{"sentences": [{"n": 1,', _labels(1)], "kimi": _labels(1), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert answer == FIXED and rec["outcome"] == "repaired"
    assert [c["role"] for c in ask.calls].count("qwen") == 2
    assert rec["checks"][0]["flagged"] == [1] and rec["checks"][0]["retried"].startswith("JSONDecodeError")
    assert "error" not in rec["checks"][0] and "retried" not in rec["checks"][1]


async def test_a_second_unreadable_reply_keeps_the_answer():
    ask = _asker({"qwen": "I could not read the passages.", "kimi": _labels(1)})
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert answer == ANSWER and rec["outcome"] == "check_failed"
    assert [c["role"] for c in ask.calls].count("qwen") == 2
    assert rec["checks"][0]["retried"] and rec["checks"][0]["error"]


async def test_the_retry_runs_inside_the_checks_cap(monkeypatch):
    monkeypatch.setattr(R, "CHECK_SECONDS", 0.3)
    ask = _asker({"qwen": ["not json", _labels(1)], "kimi": _labels(1)}, delays={"qwen": 0.2})
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert answer == ANSWER and rec["outcome"] == "check_failed"
    assert rec["checks"][0]["error"] == "timed_out" and rec["checks"][0]["seconds"] < 0.5


async def test_a_failed_call_is_not_asked_for_again():
    ask = _asker({"qwen": RuntimeError("503 from the endpoint"), "kimi": _labels(1)})
    _, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert rec["outcome"] == "check_failed" and "retried" not in rec["checks"][0]
    assert [c["role"] for c in ask.calls].count("qwen") == 1


async def test_a_failed_second_check_keeps_the_answer():
    ask = _asker({"qwen": _labels(1), "kimi": RuntimeError("down")})
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert answer == ANSWER and rec["outcome"] == "second_check_failed"


@pytest.mark.parametrize("reply", [_repair("none"), _repair("1", ANSWER), _repair("1", ANSWER + "\n\n")])
async def test_a_repair_that_changes_nothing_keeps_the_stored_answer(reply):
    ask = _asker({"qwen": _labels(1), "kimi": _labels(1), "repair": reply})
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert answer == ANSWER and rec["outcome"] == "unchanged" and rec["repair"]["unchanged"] is True
    assert "original_answer" not in rec


@pytest.mark.parametrize("reply", [RuntimeError("500"), "CHANGED: 1\nKEPT: none\n"])
async def test_a_failed_or_unreadable_repair_keeps_the_answer(reply):
    ask = _asker({"qwen": _labels(1), "kimi": _labels(1), "repair": reply})
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert answer == ANSWER and rec["outcome"] == "repair_failed" and rec["repair"]["error"]


async def test_a_repair_past_its_cap_keeps_the_answer(monkeypatch):
    monkeypatch.setattr(R, "REPAIR_SECONDS", 0.1)
    ask = _asker({"qwen": _labels(1), "kimi": _labels(1), "repair": _repair()}, delays={"repair": 2})
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert answer == ANSWER and rec["outcome"] == "repair_failed" and rec["repair"]["error"] == "timed_out"


async def test_without_a_second_checker_the_first_checkers_flags_are_repaired():
    config = R.RepairConfig(checker="qwen", second_checker=None, repairer="qwen")
    ask = _asker({"qwen": _labels(1), "repair": _repair()})
    answer, rec = await R.check_and_repair(ANSWER, "q", PASSAGES, config, ask)
    assert answer == FIXED and rec["outcome"] == "repaired"
    assert [c["role"] for c in ask.calls] == ["qwen", "repair"]


async def test_a_repair_is_cleaned_before_it_replaces_the_answer():
    ask = _asker({"qwen": _labels(1), "kimi": _labels(1),
                  "repair": _repair(answer="S1 (cites P2): You should submit it 10 days before.\n"
                                           "Alcoholic beverages are unallowable. [P1]")})
    answer, _ = await R.check_and_repair(ANSWER, "q", PASSAGES, CONFIG, ask)
    assert answer == (f"You should submit it 10 days before. [Source: {LABEL_5}]\n"
                      f"Alcoholic beverages are unallowable. [Source: {LABEL_423}]")


async def test_an_answer_with_no_sentence_to_check_is_not_checked():
    ask = _asker({})
    answer, rec = await R.check_and_repair("Ok.", "q", PASSAGES, CONFIG, ask)
    assert answer == "Ok." and rec["outcome"] == "not_checked" and ask.calls == []


# ------------------------------------------------------------------- models

def test_a_checker_not_in_system_config_runs_on_the_answering_models_endpoint():
    from app.services.model_calls import with_model

    gpt = {"id": "1", "name": "openai/gpt-oss-120b", "endpoint": "https://router/v1", "api_key": "enc", "external": False}
    doc = {"available_models": [gpt]}
    out = with_model("qwen/qwen3.5-122b", "openai/gpt-oss-120b", doc)
    assert out["available_models"][1] == {k: v for k, v in gpt.items() if k != "id"} | {"name": "qwen/qwen3.5-122b"}
    assert doc == {"available_models": [gpt]}
    assert with_model("openai/gpt-oss-120b", "x", doc) is doc
    assert with_model("qwen/qwen3.5-122b", "not-configured", doc) is doc


# --------------------------------------------------------------- chat wiring

def _history(question):
    return [ModelRequest(parts=[UserPromptPart(content=question)]), ModelResponse(parts=[TextPart(content="An answer.")])]


async def test_chat_runs_the_step_only_when_on_and_on_a_kb_answer(monkeypatch):
    from app.services import model_calls

    seen = []

    async def fake(answer, question, passages, config, ask, *, prev_question=None):
        seen.append({"answer": answer, "passages": passages, "prev": prev_question, "config": config})
        return answer.replace("must", "should"), {"outcome": "repaired"}

    monkeypatch.setattr(R, "check_and_repair", fake)
    monkeypatch.setattr(model_calls, "model_ask", lambda model, doc: None)
    on = {"chat_config": {"answer_repair_enabled": True}}
    pre = {1: {"content": PART_5, "lead_in": None}}
    cites = [{"ref": 1, "cite_label": "UG, p. 4"}]

    async def run(doc, prefetched=pre, tools=(), docs=False, answer="You must ask. [S1]"):
        return await chat_service._repair_answer(answer, "q", prefetched, cites, {}, list(tools), docs,
                                                 _history("Earlier?"), "m", doc)

    assert await run({"chat_config": {"answer_repair_enabled": False}}) == ("You must ask. [S1]", None)
    assert await run(on, docs=True) == ("You must ask. [S1]", None)
    assert await run(on, tools=[{"tool_name": "web_search", "content": {}}]) == ("You must ask. [S1]", None)
    assert await run(on, prefetched={}) == ("You must ask. [S1]", None)
    assert await run(on, answer="  ") == ("  ", None)
    assert seen == []
    # Checked with labels, shown with the snippet number put back.
    answer, record = await run(on)
    assert answer == "You should ask. [S1]"
    assert record == {"outcome": "repaired", "original_answer": "You must ask. [S1]"}
    assert seen[0]["answer"] == "You must ask. [Source: S1 · UG, p. 4]"
    assert seen[0]["passages"] == [{"ref": 1, "label": "S1 · UG, p. 4", "content": PART_5, "lead_in": None}]
    assert seen[0]["prev"] == "Earlier?" and seen[0]["config"].second_checker == "moonshotai/kimi-k3"


async def test_an_answer_the_check_keeps_is_shown_as_written(monkeypatch):
    from app.services import model_calls

    async def keep(answer, question, passages, config, ask, *, prev_question=None):
        return answer, {"outcome": "no_flags"}

    monkeypatch.setattr(R, "check_and_repair", keep)
    monkeypatch.setattr(model_calls, "model_ask", lambda model, doc: None)
    out = await chat_service._repair_answer("A (S1) b.", "q", {1: {"content": PART_5}}, [{"ref": 1, "cite_label": "x"}],
                                            {}, [], False, [], "m", {"chat_config": {"answer_repair_enabled": True}})
    assert out == ("A (S1) b.", {"outcome": "no_flags"})


async def test_chat_keeps_the_answer_when_the_step_raises(monkeypatch):
    from app.services import model_calls

    async def boom(*a, **kw):
        raise RuntimeError("bug")

    monkeypatch.setattr(R, "check_and_repair", boom)
    monkeypatch.setattr(model_calls, "model_ask", lambda model, doc: None)
    out = await chat_service._repair_answer("a", "q", {1: {"content": PART_5}}, [], {}, [], False, [], "m",
                                            {"chat_config": {"answer_repair_enabled": True}})
    assert out == ("a", None)
