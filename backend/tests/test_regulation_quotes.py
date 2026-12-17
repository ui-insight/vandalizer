"""Text in quotation marks credited to a cited passage must be that
passage's words, and a regulation quoted or described with no citation is
noted under the answer (#1279)."""

import asyncio
import json

import pytest

from app.services import builtin_kbs, chat_service
from app.services import chat_claim_check as C
from app.services import regulation_quotes as R
from tests import regulation_quote_cases as K


def _asker(supported: bool, calls: list | None = None):
    """A checker that finds every claim it is shown supported (with the
    passage's first sentence as its excerpt) or unsupported."""
    async def ask(instructions, prompt):
        claims = [json.loads(line) for line in prompt.split("\n\n") if line.startswith('{"id"')]
        if calls is not None:
            calls.extend(c["claim"] for c in claims)
        return json.dumps({"items": [{"id": c["id"], "supported": supported, "why": "no"} for c in claims]})
    return ask


def _misquoted(answer: str, question: str = "") -> list[dict]:
    result = asyncio.run(C.check_claims(answer, K.SOURCES, question or "q", _asker(False)))
    return [c for c in (result or {}).get("claims", []) if c.get("reason") == "quote_not_verbatim"]


class TestCitedQuotes:
    """Gap 1: the acceptance case, then the adversarial table."""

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
        answer = f'§ 200.423 states: "Costs of alcoholic beverages are unallowable." {K.C423}'
        result = asyncio.run(C.check_claims(answer, K.SOURCES, "q", _asker(False, calls)))
        assert len(calls) == C.VOTES
        assert result["claims"][0]["reason"] == "not_stated"

    def test_a_misquote_is_marked_when_the_checker_fails_or_is_never_reached(self, monkeypatch):
        async def broken(instructions, prompt):
            raise RuntimeError("model down")

        wrong = f'§ 200.423 says "alcohol is never an allowable cost on any award" {K.C423}.'
        fine = f"Costs of alcoholic beverages are unallowable {K.C423}."
        result = asyncio.run(C.check_claims(f"{wrong}\n\n{fine}", K.SOURCES, "q", broken))
        assert [(c["status"], c["reason"]) for c in result["claims"]] == [
            ("unverified", "quote_not_verbatim"), ("unchecked", "check_failed"),
        ]
        monkeypatch.setattr(C, "MAX_CLAIMS", 1)
        result = asyncio.run(C.check_claims(f"{fine}\n\n{wrong}", K.SOURCES, "q", _asker(True)))
        assert result["claims"][1]["reason"] == "quote_not_verbatim"

    def test_a_quote_past_what_the_checker_reads_of_a_long_passage_is_found(self):
        long = {"label": K.L423, "content": "Filler sentence. " * 400 + "Costs of alcoholic beverages are unallowable.",
                "document_title": "Subpart E—Cost Principles"}
        assert len(long["content"]) > C.PASSAGE_CHARS
        answer = f'§ 200.423 states: "Costs of alcoholic beverages are unallowable." {K.C423}'
        result = asyncio.run(C.check_claims(answer, [long], "q", _asker(False)))
        assert result["claims"][0]["reason"] == "not_stated"

    @pytest.mark.parametrize("case", K.QUOTE_CASES, ids=[c[0] for c in K.QUOTE_CASES])
    def test_adversarial(self, case):
        cid, answer, question, flagged = case
        if cid in K.KNOWN_WRONG_QUOTES:
            flagged = not flagged
        assert bool(_misquoted(answer, question)) is flagged

    def test_known_wrong_rows_exist(self):
        assert K.KNOWN_WRONG_QUOTES <= {c[0] for c in K.QUOTE_CASES}
        assert K.KNOWN_WRONG_UNSOURCED <= {c[0] for c in K.UNSOURCED_CASES}


class TestVerbatim:
    @pytest.mark.parametrize("quote", [
        "Costs of alcoholic beverages are unallowable.",
        "costs of  ALCOHOLIC beverages are unallowable",
        "“Costs of alcoholic beverages are unallowable”",
        "… Costs of alcoholic beverages …",
        "Costs of **alcoholic beverages** are unallowable",
        "Costs of [such] beverages are unallowable",
        "Costs . . . are unallowable",
    ])
    def test_the_same_words(self, quote):
        assert R.is_verbatim(quote, [K.P423])

    @pytest.mark.parametrize("quote", [
        "Costs of alcoholic drinks are unallowable",
        "Costs of alcoholic beverages are allowable",        # "allowable" is not a whole word of "unallowable"
        "are unallowable … Costs of alcoholic beverages",     # pieces out of order
        "Costs of beverages are unallowable",                 # a word dropped with no ellipsis
    ])
    def test_other_words(self, quote):
        assert not R.is_verbatim(quote, [K.P423])

    def test_a_figure_in_words_or_digits(self):
        assert R.is_verbatim("for more than 3 months, or a 25% reduction in time", [K.P308])
        assert not R.is_verbatim("for more than 6 months, or a 25% reduction in time", [K.P308])

    def test_a_run_across_two_cuts_of_one_section(self):
        quote = "in accordance with subpart E of this part or appendix IX"
        assert not R.is_verbatim(quote, [K.P308]) and not R.is_verbatim(quote, [K.P308B])
        assert R.is_verbatim(quote, [K.P308, K.P308B])
        # Two runs from the middle of two passages are a splice, not a quote.
        assert not R.is_verbatim("Change in a key person The transfer of funds", [K.P308, K.P308B])


class TestUnsourced:
    """Gap 2: the acceptance case, the note, then the adversarial table."""

    def test_an_uncited_section_quote_is_shown_as_unsourced(self):
        answer = "§ 200.308 says 'the recipient must get approval before any budget change'."
        assert R.unsourced_regulation(answer) == [R.Unsourced("§ 200.308", "quote", "kb-2cfr200")]
        note = R.unsourced_regulation_note(answer)
        assert note.startswith("**Not checked against a source:** this reply quotes § 200.308 without citing a passage.")
        assert "the words in quotation marks may not be the regulation's own" in note
        assert "built-in knowledge base **OMB Uniform Guidance (2 CFR 200)** attached" in note

    def test_a_knowledge_base_already_searched_is_not_suggested_again(self):
        answer = "§ 200.332 requires you to monitor the subrecipient."
        note = R.unsourced_regulation_note(answer, K.EVIDENCE, "", ["omb uniform guidance (2 CFR 200)"])
        assert "states what § 200.332 requires" in note
        assert "**OMB Uniform Guidance (2 CFR 200)** was searched this turn and returned no passage for it" in note
        assert "attached" not in note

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

    @pytest.mark.parametrize("case", K.UNSOURCED_CASES, ids=[c[0] for c in K.UNSOURCED_CASES])
    def test_adversarial(self, case):
        cid, answer, evidence, question, refs = case
        got = tuple(u.ref for u in R.unsourced_regulation(answer, evidence, question))
        if cid in K.KNOWN_WRONG_UNSOURCED:
            assert got != refs
        else:
            assert got == refs


class TestSeedForReference:
    @pytest.mark.parametrize("reference, seed", [
        ("2 CFR 200.308", "kb-2cfr200"), ("2 C.F.R. § 200.414(f)", "kb-2cfr200"), ("§ 200.308", "kb-2cfr200"),
        ("2 CFR Part 200", "kb-2cfr200"), ("2 CFR 910.352", "kb-doe-fa"), ("45 CFR 46.116", "kb-common-rule"),
        ("42 CFR 50.604", "kb-fcoi"), ("48 CFR 31.205", "kb-far"), ("FAR 52.215-2", "kb-far"),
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
    def _note(self, answer, **kw):
        args = dict(question="q", citations=[], kb_passages={}, tool_results=[], documents=[], file_attachments=[],
                    active_kbs=[])
        args.update(kw)
        return chat_service._unsourced_regulation_note(answer, **args)

    def test_everything_the_turn_read_counts_as_a_source(self):
        from types import SimpleNamespace

        answer = "§ 200.403 requires costs to be necessary and reasonable."
        assert self._note(answer).startswith(R.NOTE_PREFIX)
        assert self._note(answer, citations=[{"label": K.L403, "content": K.P403}]) == ""
        assert self._note(answer, kb_passages={1: {"content": K.P403}}) == ""
        assert self._note(answer, tool_results=[{"tool_name": "fetch_url", "content": {"text": K.P403}}]) == ""
        assert self._note(answer, documents=[SimpleNamespace(raw_text=K.P403)]) == ""
        assert self._note(answer, file_attachments=[SimpleNamespace(content=K.P403)]) == ""

    def test_the_turns_knowledge_base_is_not_suggested_again(self):
        note = self._note("§ 200.332 requires monitoring.", active_kbs=[("u1", "OMB Uniform Guidance (2 CFR 200)")])
        assert "was searched this turn" in note

    def test_a_failure_leaves_the_answer_alone(self, monkeypatch):
        def boom(*a, **k):
            raise RuntimeError("x")

        monkeypatch.setattr(R, "unsourced_regulation_note", boom)
        assert self._note("§ 200.308 requires prior approval.") == ""
