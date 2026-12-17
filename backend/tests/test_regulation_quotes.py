"""A quote a cited statement credits to the regulation must be the
passage's words, and a regulation quoted or described with no citation is
noted under the answer (#1279). A false alarm on a correct answer costs
more than a miss: most of this file is answers that must be left alone."""

import asyncio
import json
import re
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic_ai import Agent
from pydantic_ai.models.function import FunctionModel

from app.services import builtin_kbs, chat_service
from app.services import chat_claim_check as C
from app.services import regulation_quotes as R
from tests import regulation_quote_blind_cases as B
from tests import regulation_quote_cases as K
from tests import regulation_quote_review_cases as V
from tests.test_builtin_kbs import PAPPG, UG
from tests.test_chat_output import chat_harness  # noqa: F401  (fixture)

UG_TITLE = "OMB Uniform Guidance (2 CFR 200)"


def _asker(supported: bool, calls: list | None = None):
    """A checker that finds every claim it is shown supported or not."""
    async def ask(instructions, prompt):
        claims = [json.loads(line) for line in prompt.split("\n\n") if line.startswith('{"id"')]
        if calls is not None:
            calls.extend(c["claim"] for c in claims)
        return json.dumps({"items": [{"id": c["id"], "supported": supported, "why": "no"} for c in claims]})
    return ask


def _misquoted(answer: str, question: str = "", sources=K.SOURCES, read=()) -> list[dict]:
    result = asyncio.run(C.check_claims(answer, sources, question or "q", _asker(False), read=read))
    return [c for c in (result or {}).get("claims", []) if c.get("reason") == "quote_not_verbatim"]


def _ids(cases):
    return [c[0] for c in cases]


class TestCitedQuotes:
    """Gap 1: the acceptance case, then the tables."""

    def test_a_paraphrase_in_quotation_marks_is_unverified(self):
        answer = (f'§ 200.308 states: "A recipient must obtain written approval from the agency before changing '
                  f'the scope." {K.C308}')
        calls: list = []
        result = asyncio.run(C.check_claims(answer, K.SOURCES, "q", _asker(True, calls)))
        [claim] = result["claims"]
        assert (claim["status"], claim["reason"]) == ("unverified", "quote_not_verbatim")
        assert claim["misquote"].startswith("A recipient must obtain written approval")
        assert claim["cites"] == [0] and claim["source"] == 0
        assert result["summary"] == {"verified": 0, "unverified": 1, "unchecked": 0}
        # Settled in code: the checker, which may accept a restatement, is not asked.
        assert calls == []

    def test_the_passages_own_words_go_on_to_the_checker(self):
        calls: list = []
        answer = f'§ 200.423 states: "The cost of alcoholic beverages is unallowable." {K.C423}'
        result = asyncio.run(C.check_claims(answer, K.SOURCES, "q", _asker(False, calls)))
        assert len(calls) == C.VOTES
        assert result["claims"][0]["reason"] == "not_stated"

    def test_a_misquote_is_marked_when_the_checker_fails_or_is_never_reached(self, monkeypatch):
        async def broken(instructions, prompt):
            raise RuntimeError("model down")

        wrong = f'§ 200.423 says "alcohol is never an allowable cost on any award" {K.C423}.'
        fine = f"The cost of alcoholic beverages is unallowable {K.C423}."
        result = asyncio.run(C.check_claims(f"{wrong}\n\n{fine}", K.SOURCES, "q", broken))
        assert [(c["status"], c["reason"]) for c in result["claims"]] == [
            ("unverified", "quote_not_verbatim"), ("unchecked", "check_failed"),
        ]
        monkeypatch.setattr(C, "MAX_CLAIMS", 1)
        result = asyncio.run(C.check_claims(f"{fine}\n\n{wrong}", K.SOURCES, "q", _asker(True)))
        assert result["claims"][1]["reason"] == "quote_not_verbatim"

    def test_a_quote_check_that_fails_leaves_the_claims_to_the_checker(self, monkeypatch):
        def boom(*a, **k):
            raise RuntimeError("x")

        monkeypatch.setattr(R, "misquote", boom)
        calls: list = []
        answer = f'§ 200.423 says "alcohol is never an allowable cost on any award" {K.C423}.'
        result = asyncio.run(C.check_claims(answer, K.SOURCES, "q", _asker(True, calls)))
        assert len(calls) == C.VOTES and result["claims"][0]["reason"] != "quote_not_verbatim"

    def test_a_quote_past_what_the_checker_reads_of_a_long_passage_is_found(self):
        long = {"label": K.L423, "content": "Filler sentence. " * 400 + K.P423,
                "document_title": "Subpart E—Cost Principles"}
        assert len(long["content"]) > C.PASSAGE_CHARS
        answer = f'§ 200.423 states: "The cost of alcoholic beverages is unallowable." {K.C423}'
        result = asyncio.run(C.check_claims(answer, [long], "q", _asker(False)))
        assert result["claims"][0]["reason"] == "not_stated"

    def test_the_users_own_misquotation_credited_to_the_section_is_still_one(self):
        question = 'Is it true that "the recipient must get approval for every budget change"?'
        answer = f'Yes — § 200.308 states "the recipient must get approval for every budget change" {K.C308}.'
        assert _misquoted(answer, question)

    def test_a_quote_found_in_an_attached_document_is_that_documents(self):
        policy = "Travel policy. Receipts are required for every expense over twenty-five dollars."
        answer = (f'§ 200.475 states "receipts are required for every expense over twenty-five dollars" '
                  f"(Travel_Policy.pdf, p. 3) {K.C475}.")
        assert _misquoted(answer)
        assert not _misquoted(answer, read=[policy])

    def test_chat_passes_the_attached_documents_to_the_check(self, monkeypatch):
        seen = {}

        async def check(answer, sources, question, ask, **kw):
            seen.update(kw)
            return None

        monkeypatch.setattr(C, "check_claims", check)
        monkeypatch.setattr(C, "model_ask", lambda *a: None)
        asyncio.run(chat_service._check_cited_claims(
            "a", "q", [{"label": "L", "content": "c"}], "m", None,
            read=chat_service._texts_read(None, None, None, [SimpleNamespace(raw_text="doc text")],
                                          [SimpleNamespace(content="pasted file")]),
        ))
        assert seen["read"] == ["doc text", "pasted file"]

    @pytest.mark.parametrize("case", K.QUOTE_CASES, ids=_ids(K.QUOTE_CASES))
    def test_adversarial(self, case):
        cid, answer, question, flagged = case
        if cid in K.KNOWN_WRONG_QUOTES:
            flagged = not flagged
        assert bool(_misquoted(answer, question)) is flagged

    def test_known_wrong_rows_exist(self):
        assert K.KNOWN_WRONG_QUOTES <= set(_ids(K.QUOTE_CASES))
        assert K.KNOWN_WRONG_UNSOURCED <= set(_ids(K.UNSOURCED_CASES))
        assert V.MISSED_BAD <= set(_ids(V.BAD)) and V.QUIET_BY_DESIGN <= set(_ids(V.NOISY))

    @pytest.mark.parametrize("case", B.BLIND2_QUOTE_CASES, ids=_ids(B.BLIND2_QUOTE_CASES))
    def test_second_blind_set(self, case):
        cid, answer, question, flagged = case
        assert bool(_misquoted(answer, question, B.SOURCES)) is (flagged and cid not in B.MISSED)

    @pytest.mark.parametrize("case", V.OK, ids=_ids(V.OK))
    def test_review_correct_answers_are_left_alone(self, case):
        _, answer, question = case
        assert not _misquoted(answer, question, V.SOURCES)

    @pytest.mark.parametrize("case", [*V.MORE_OK, *V.MORE[:-1]], ids=_ids([*V.MORE_OK, *V.MORE[:-1]]))
    def test_review_follow_up_correct_answers_are_left_alone(self, case):
        assert not _misquoted(case[1], "", V.SOURCES)

    @pytest.mark.parametrize("case", [*V.BAD, (*V.MORE[-1], "")], ids=_ids([*V.BAD, V.MORE[-1]]))
    def test_review_altered_quotes_are_flagged(self, case):
        cid, answer, question = case
        assert bool(_misquoted(answer, question, V.SOURCES)) is (cid not in V.MISSED_BAD)


def _sentences_with_inner_marks() -> list[tuple[str, str]]:
    """(section number, sentence) for every sentence of the seeded subparts
    D and E that has a term in quotation marks inside it."""
    out = []
    for text in (K._SUBPART_D, K._SUBPART_E):
        for number in re.findall(r"\n§ (200\.\d+) ", text):
            try:
                body = K.section(text, number)
            except ValueError:
                continue
            for line in body.split("\n"):
                for sentence in re.split(r"(?<=[.;:])\s+(?=[A-Z(])", line):
                    words = len(sentence.split())
                    if re.search(r"“[^”]{2,60}”", sentence) and sentence.count("“") == sentence.count("”") \
                            and 6 <= words <= 80 and not sentence.rstrip().endswith("”"):
                        out.append((number, re.sub(r"^\([0-9a-z]+\)\s", "", sentence).strip()))
    return out


INNER = _sentences_with_inner_marks()


class TestNestedMarks:
    """The built-in Uniform Guidance has sentences with a quoted term in
    them. Quoting such a sentence must pair the outer marks and compare the
    words, whatever marks the answer nests."""

    def test_the_seed_text_has_such_sentences(self):
        assert len(INNER) >= 15

    @pytest.mark.parametrize("style", ["curly-in-straight", "single-in-double", "curly-in-curly", "straight-in-straight",
                                       "single-curly-in-curly", "inner-dropped"])
    def test_every_such_sentence_quoted_whole_is_left_alone(self, style):
        flagged = []
        for number, sentence in INNER:
            inner = {
                "curly-in-straight": sentence,
                "single-in-double": sentence.replace("“", "'").replace("”", "'"),
                "curly-in-curly": sentence,
                "straight-in-straight": sentence.replace("“", '"').replace("”", '"'),
                "single-curly-in-curly": sentence.replace("“", "‘").replace("”", "’"),
                "inner-dropped": sentence.replace("“", "").replace("”", ""),
            }[style]
            a, b = ("“", "”") if style in ("curly-in-curly", "single-curly-in-curly") else ('"', '"')
            label = f"Subpart · § {number}"
            source = {"label": label, "content": K._SUBPART_D + K._SUBPART_E, "document_title": "Subpart"}
            answer = f"§ {number} states: {a}{inner}{b} [Source: {label}] It adds more [Source: {label}]."
            if _misquoted(answer, sources=[source]):
                flagged.append((number, sentence))
        assert flagged == []

    def test_an_altered_sentence_with_inner_marks_is_still_flagged(self):
        answer = (f'§ 200.414(a) states that "indirect costs may be classified within three broad categories: '
                  f'“Facilities” and “Administration.”" {V.C414}')
        assert _misquoted(answer, sources=V.SOURCES)

    @pytest.mark.parametrize("line, texts", [
        ('He said "a b" and "c d".', ["a b", "c d"]),
        ('Use the 27" monitors. It states: "The cost is unallowable."', ["The cost is unallowable."]),
        ('It says "one “two” three" [Source: x] and "four five" [Source: x].', ["one “two” three", "four five"]),
        ("It says 'the recipient's own costs' here.", ["the recipient's own costs"]),
        ('An open "quote with no end', []),
        ('A quote "across a citation [Source: x] goes on" here.', []),
        ('A quote "with its citation inside [Source: x]." here.', ["with its citation inside [Source: x]."]),
    ])
    def test_pairing(self, line, texts):
        assert [q.text for q in R.quote_spans(line)] == texts


class TestVerbatim:
    @pytest.mark.parametrize("quote", [
        "The cost of alcoholic beverages is unallowable.",
        "the cost of  ALCOHOLIC beverages is unallowable",
        "“The cost of alcoholic beverages is unallowable”",
        "… cost of alcoholic beverages …",
        "The cost of **alcoholic beverages** is unallowable",
        "The cost of [such] beverages is unallowable",
        "The cost . . . is unallowable",
        "[T]he cost of alcoholic beverages is unallowable",
    ])
    def test_the_same_words(self, quote):
        assert R.is_verbatim(quote, [K.P423])

    @pytest.mark.parametrize("quote", [
        "The cost of alcoholic drinks is unallowable",
        "The cost of alcoholic beverages is allowable",       # "allowable" is not a whole word of "unallowable"
        "is unallowable … The cost of alcoholic beverages",    # pieces out of order
        "The cost of beverages is unallowable",                # a word dropped with no ellipsis
    ])
    def test_other_words(self, quote):
        assert not R.is_verbatim(quote, [K.P423])

    def test_an_insertion_may_not_stand_for_the_word_that_turns_the_rule_around(self):
        assert R.is_verbatim("the Federal agency must not impose [any] additional prior approval requirements", [K.S308])
        assert not R.is_verbatim("the Federal agency must [always] impose additional prior approval requirements",
                                 [K.S308])
        # Nor for a long stretch of the passage.
        assert not R.is_verbatim("The recipient or subrecipient [briefly] should notify the recipient", [K.S308])

    def test_a_figure_in_words_or_digits_and_a_section_sign_or_word(self):
        assert R.is_verbatim("for more than 3 months, or a 25% reduction in time", [K.S308])
        assert not R.is_verbatim("for more than 6 months, or a 25% reduction in time", [K.S308])
        assert R.is_verbatim("objective(s) in accordance with Section 200.329", [K.S308])

    def test_list_letters_and_punctuation_are_not_words(self):
        assert R.is_verbatim("for the following program and budget-related reasons: Change in the scope", [K.S308])
        assert R.is_verbatim("cost sharing requirements of any other federally financed program", [K.P403])

    def test_a_run_across_two_cuts_of_one_section(self):
        quote = "in accordance with subpart E as applicable"
        assert not R.is_verbatim(quote, [K.P308]) and not R.is_verbatim(quote, [K.P308B])
        assert R.is_verbatim(quote, [K.P308, K.P308B])
        # Two runs from the middle of two passages are a splice, not a quote.
        assert not R.is_verbatim("Change in key personnel The transfer of funds", [K.P308, K.P308B])


class TestSpeed:
    def test_each_source_is_folded_once_however_many_quotes(self, monkeypatch):
        folded = []
        fold = R._fold

        def counting(text):
            if len(text) > 10_000:
                folded.append(len(text))
            return fold(text)

        monkeypatch.setattr(R, "_fold", counting)
        big = [("budget award agency cost shall the of recipient " * 20_000) + str(n) for n in range(3)]
        answer = "\n\n".join(f'§ 200.{300 + i} says "the recipient must always do special thing number {i} well '
                             f'before the very end of the period of performance"' for i in range(30))
        started = time.perf_counter()
        found = R.unsourced_regulation(answer, big)
        assert len(found) == 30
        assert len(folded) == 3
        assert time.perf_counter() - started < 5

    def test_cited_quotes_against_large_sources(self):
        big = "budget award agency cost shall the of recipient " * 20_000
        sources = [{"label": K.L308, "content": big, "document_title": "Subpart D"},
                   {"label": K.L403, "content": big[::-1], "document_title": "Subpart E"}]
        answer = "\n\n".join(f'§ 200.{300 + i} says "the recipient must always do special thing number {i} well '
                             f'before the very end" {K.C308} {K.C403}' for i in range(30))
        started = time.perf_counter()
        assert len(_misquoted(answer, sources=sources, read=[big.upper()])) == 30
        assert time.perf_counter() - started < 8

    @pytest.mark.parametrize("answer", [
        "§ 200.308 says " + '"' * 20_000,
        "§ 200.308 says " + "'a " * 20_000,
        "§ 200.308 says " + "“a " * 20_000,
        '§ 200.308 says "' + "word " * 20_000,
        '§ 200.308 says "' + ". " * 20_000 + '"',
        "§ 200.308 requires " + "[" * 20_000,
        "§ 200.308 requires " + "(a p. " * 8_000,
        "§ 200.308" + " " * 50_000 + "requires x",
        "§ 200.308 says:\n" + "> a\n" * 20_000,
        "x" * (R.MAX_ANSWER_CHARS + 1) + ' § 200.308 says "a b c d e"',
    ], ids=["double", "single", "curly", "unclosed", "dots", "brackets", "parens", "spaces", "blockquote", "huge"])
    def test_odd_input_is_read_quickly(self, answer):
        started = time.perf_counter()
        R.unsourced_regulation_note(answer, [K.P308])
        R.quote_spans(answer)
        assert time.perf_counter() - started < 2


class TestUnsourced:
    """Gap 2: the acceptance case, the note, then the tables."""

    def test_an_uncited_section_quote_is_shown_as_unsourced(self):
        answer = "§ 200.308 says 'the recipient must get approval before any budget change'."
        assert R.unsourced_regulation(answer) == [R.Unsourced("§ 200.308", "quote", "kb-2cfr200")]
        note = R.unsourced_regulation_note(answer)
        assert note.startswith("**Not checked against a source:** this reply quotes § 200.308 without citing a passage.")
        assert "the words in quotation marks may not be the regulation's own" in note
        assert f"built-in knowledge base **{UG_TITLE}** attached" in note

    def test_a_knowledge_base_already_searched_is_not_suggested_again(self):
        answer = "§ 200.332 requires you to monitor the subrecipient."
        note = R.unsourced_regulation_note(answer, K.EVIDENCE, "", ["omb uniform guidance (2 CFR 200)"])
        assert "states what § 200.332 requires" in note
        assert f"**{UG_TITLE}** was searched this turn and returned no passage for it" in note
        assert "attached" not in note

    def test_only_a_knowledge_base_installed_here_is_suggested(self):
        found = R.unsourced_regulation("§ 200.332 requires monitoring. FAR 52.215-2 requires records for 3 years.")
        assert [u.seed_id for u in found] == ["kb-2cfr200", "kb-far"]
        both = R.note_for(found)
        assert f"built-in knowledge bases **{UG_TITLE}** and **Federal Acquisition Regulation (FAR)** attached" in both
        one = R.note_for(found, suggestable={"kb-2cfr200": "Uniform Guidance (local copy)"})
        assert "knowledge base **Uniform Guidance (local copy)** attached" in one and "Acquisition" not in one
        none = R.note_for(found, suggestable={})
        assert "knowledge base" not in none
        assert none.endswith("Check it against the official text before relying on it.")
        # Searched under the title it has here.
        searched = R.note_for(found, suggestable={"kb-2cfr200": "UG local"}, consulted_titles=["UG local"])
        assert "**UG local** was searched this turn" in searched and "attached" not in searched

    def test_a_section_no_built_in_knowledge_base_holds(self):
        note = R.unsourced_regulation_note("34 CFR 75.560 requires an approved indirect cost rate.")
        assert "34 CFR 75.560" in note and "knowledge base" not in note
        assert note.endswith("Check it against the official text before relying on it.")

    def test_many_sections_are_listed_up_to_a_few(self):
        answer = "\n".join(f"- § 200.{n} requires prior approval." for n in range(401, 408))
        note = R.unsourced_regulation_note(answer)
        assert "§ 200.401, § 200.402, § 200.403 and § 200.404 require (and 3 more)" in note

    def test_nothing_to_note(self):
        assert R.unsourced_regulation_note("") == ""
        assert R.unsourced_regulation_note("The budget totals $200,000 over three years.") == ""

    def test_the_notes_chat_adds_itself_are_not_noted(self):
        from app.services.compliance_claims import PRESENCE_NOTE, superseded_threshold_note

        threshold = superseded_threshold_note("A Single Audit is required at $750,000. The de minimis rate is 10%.")
        assert threshold and R.unsourced_regulation(threshold) == []
        assert R.unsourced_regulation(PRESENCE_NOTE) == []
        own = R.unsourced_regulation_note("§ 200.308 requires prior approval for a change in scope.")
        assert own and R.unsourced_regulation(own) == []

    def test_section_text_the_user_pasted_is_a_source_and_a_bare_mention_is_not(self):
        answer = "§ 200.555 requires you to keep the records for three years."
        pasted = ("Here is the text of § 200.555: 'Records must be retained for three years from submission of the "
                  "final report.' What does it mean for us?")
        assert R.unsourced_regulation(answer, [], pasted) == []
        assert R.unsourced_regulation(answer, [], "What does § 200.555 require?")

    @pytest.mark.parametrize("case", K.UNSOURCED_CASES, ids=_ids(K.UNSOURCED_CASES))
    def test_adversarial(self, case):
        cid, answer, evidence, question, refs = case
        got = tuple(u.ref for u in R.unsourced_regulation(answer, evidence, question))
        if cid in K.KNOWN_WRONG_UNSOURCED:
            assert got != refs
        else:
            assert got == refs

    @pytest.mark.parametrize("case", B.BLIND2_UNSOURCED_CASES, ids=_ids(B.BLIND2_UNSOURCED_CASES))
    def test_second_blind_set(self, case):
        _, answer, evidence, question, refs = case
        assert tuple(u.ref for u in R.unsourced_regulation(answer, evidence, question)) == tuple(refs)

    @pytest.mark.parametrize("case", V.QUIET, ids=_ids(V.QUIET))
    def test_review_answers_that_need_no_note(self, case):
        _, answer, evidence, question = case
        assert R.unsourced_regulation(answer, evidence, question) == []

    @pytest.mark.parametrize("case", V.NOISY, ids=_ids(V.NOISY))
    def test_review_unsourced_statements_are_noted(self, case):
        cid, answer, evidence, question, title = case
        note = R.unsourced_regulation_note(answer, evidence, question)
        if cid in V.QUIET_BY_DESIGN:
            assert note == ""
        elif title:
            assert f"**{title}**" in note
        else:
            assert note and "knowledge base" not in note


class TestSeedForReference:
    @pytest.mark.parametrize("reference, seed", [
        ("2 CFR 200.308", "kb-2cfr200"), ("2 C.F.R. § 200.414(f)", "kb-2cfr200"), ("§ 200.308", "kb-2cfr200"),
        ("2 CFR Part 200", "kb-2cfr200"), ("2 CFR 910.352", "kb-doe-fa"), ("45 CFR 46.116", "kb-common-rule"),
        ("42 CFR 50.604", "kb-fcoi"), ("48 CFR 31.205", "kb-far"), ("48 CFR 52.215-2", "kb-far"),
        ("48 CFR 252.204-7012", "kb-dod-research"), ("48 CFR 1852.235", None), ("FAR 52.215-2", "kb-far"),
        ("DFARS 252.204", "kb-dod-research"), ("15 CFR 734.3", "kb-export-control"),
        ("2 CFR 180.220", None), ("34 CFR 75.560", None), ("§ 5.3", None),
    ])
    def test_reference(self, reference, seed):
        assert builtin_kbs.seed_for_reference(reference) == seed

    def test_every_seed_has_the_catalogs_name(self):
        import pathlib

        names = {}
        for path in (pathlib.Path(__file__).parent.parent / "seeds" / "knowledge_bases").glob("*.json"):
            meta = json.loads(path.read_text())["_seed_meta"]
            names[meta["seed_id"]] = meta["display_name"]
        assert builtin_kbs.SEED_TITLES == {seed: names[seed] for seed in builtin_kbs.SEED_TITLES}
        assert {seed for seed, _ in builtin_kbs._TOPICS} - {"kb-rcr"} <= set(builtin_kbs.SEED_TITLES)


class TestChatNote:
    def _note(self, answer, read=(), consulted=(), installed=None, **kw):
        titles = {"kb-2cfr200": UG_TITLE} if installed is None else installed
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(builtin_kbs, "installed_titles", AsyncMock(return_value=titles))
            return asyncio.run(chat_service._unsourced_regulation_note(answer, "q", list(read), list(consulted), **kw))

    def test_everything_the_turn_read_counts_as_a_source(self):
        answer = "§ 200.403 requires costs to be necessary and reasonable."
        assert self._note(answer).startswith(R.NOTE_PREFIX)
        read = chat_service._texts_read
        assert self._note(answer, read([{"label": K.L403, "content": K.P403}], None, None, None, None)) == ""
        assert self._note(answer, read(None, {1: {"content": K.P403}}, None, None, None)) == ""
        assert self._note(answer, read(None, None, [{"tool_name": "fetch_url", "content": {"text": K.P403}}], None, None)) == ""
        assert self._note(answer, read(None, None, None, [SimpleNamespace(raw_text=K.P403)], None)) == ""
        assert self._note(answer, read(None, None, None, None, [SimpleNamespace(content=K.P403)])) == ""

    def test_odd_inputs_are_not_sources(self):
        read = chat_service._texts_read(None, None, [{"content": None}, {}, "x"], [SimpleNamespace()],
                                        [SimpleNamespace(content=b"bytes")])
        assert read == []

    def test_a_knowledge_base_this_turn_searched_is_not_suggested_again(self):
        note = self._note("§ 200.332 requires monitoring.", consulted=[("u1", UG_TITLE)])
        assert "was searched this turn" in note and "attached" not in note

    def test_no_knowledge_base_is_suggested_that_is_not_installed_or_when_they_are_off(self):
        answer = "§ 200.332 requires monitoring."
        assert f"**{UG_TITLE}** attached" in self._note(answer)
        for note in (self._note(answer, installed={}), self._note(answer, kbs_enabled=False)):
            assert note.startswith(R.NOTE_PREFIX) and "knowledge base" not in note

    def test_a_failure_leaves_the_answer_alone(self, monkeypatch):
        def boom(*a, **k):
            raise RuntimeError("x")

        monkeypatch.setattr(R, "unsourced_regulation", boom)
        assert self._note("§ 200.308 requires prior approval.") == ""

    def test_a_catalog_that_cannot_be_listed_still_says_unsourced(self):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(builtin_kbs, "installed_titles", AsyncMock(side_effect=RuntimeError("db")))
            note = asyncio.run(chat_service._unsourced_regulation_note("§ 200.332 requires monitoring.", "q", [], []))
        assert note.startswith(R.NOTE_PREFIX) and "knowledge base" not in note


def _agent(answer: str):
    async def respond(messages, info):
        yield answer
    return Agent(FunctionModel(stream_function=respond))


@pytest.fixture
def routed(monkeypatch):
    """A chat whose built-in knowledge bases are installed and return what
    ``found`` holds (nothing, unless a test fills it)."""
    from app.services import chat_service as chat, knowledge_service
    from app.services.context_budget import DocumentSegment

    found: list[dict] = []

    async def segment(kbs, message, model_name, **kwargs):
        if not found:
            return None, []
        sources = [{"kb_uuid": kbs[0][0], **s} for s in found]
        return DocumentSegment(label="kb", text="\n".join(f"[S{n}] {s['content_preview']}" for n, s in enumerate(found, 1)),
                               required=True), sources

    monkeypatch.setattr(chat, "_build_multi_kb_segment", segment)
    monkeypatch.setattr(knowledge_service, "get_kb_manifest", AsyncMock(return_value=[]))
    monkeypatch.setattr(chat, "_kb_status_entries", AsyncMock(return_value=[]))
    monkeypatch.setattr(builtin_kbs, "builtin_kbs", AsyncMock(return_value=[PAPPG, UG]))
    monkeypatch.setenv("CHAT_CLAIM_CHECK", "off")
    return found


def _text(chunks) -> str:
    return "".join(c.get("content", "") for c in chunks if c["kind"] == "text")


class TestChatStream:
    """The note as a whole turn produces it."""

    @pytest.mark.asyncio
    async def test_a_built_in_knowledge_base_searched_in_vain_is_not_suggested(self, chat_harness, routed):  # noqa: F811
        chunks = await chat_harness.run(
            _agent("§ 200.308 requires prior approval before you replace the principal investigator."),
            message="What does 2 CFR 200.308 require when the PI changes?",
        )
        assert not [c for c in chunks if c["kind"] == "error"], chunks
        text = _text(chunks)
        assert "**Not checked against a source:** this reply states what § 200.308 requires" in text
        assert f"**{UG.title}** was searched this turn and returned no passage for it" in text
        assert "attached" not in text.split("**Not checked against a source:**")[1]

    @pytest.mark.asyncio
    async def test_a_turn_that_searched_nothing_is_told_which_one_to_attach(self, chat_harness, routed):  # noqa: F811
        chunks = await chat_harness.run(
            _agent("Sure. § 200.308 requires prior approval before you replace the principal investigator."),
            message="ok and the other thing we discussed",
        )
        text = _text(chunks)
        assert f"ask again with the built-in knowledge base **{UG.title}** attached" in text

    @pytest.mark.asyncio
    async def test_a_cited_answer_gets_no_note(self, chat_harness, routed):  # noqa: F811
        routed.append({"document_title": "Subpart D", "chunk_id": "c1", "content_preview": K.P308[:1500]})
        chunks = await chat_harness.run(
            _agent("§ 200.308 requires prior written approval for a change in key personnel [S1]."),
            message="What does 2 CFR 200.308 require when the PI changes?",
        )
        assert not [c for c in chunks if c["kind"] == "error"], chunks
        assert "Not checked against a source" not in _text(chunks)
