"""A question that names a term the base defines gets the term's defining chunk (kb_grounding.pick_defined_terms),
behind chat_config.kb_defined_term_pick_enabled, after section completion."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

from app.services import chat_service, kb_grounding, kb_retrieval as kr


class _Index:
    """A base's chunks in document order, with the defined terms its sections name."""

    def __init__(self, spec, terms, kb_uuid="kb-1"):
        self.kb_uuid = kb_uuid
        self.chunks, self.keys = [], []
        for n, (key, text) in enumerate(spec):
            self.chunks.append({"content": text, "metadata": {"section_key": key, "source_id": "src"},
                                "chunk_id": f"c{n}"})
            self.keys.append(key)
        self.excluded = set()
        self.position = {c["chunk_id"]: i for i, c in enumerate(self.chunks)}
        self.titles = [("200.1", "Definitions", None), *(("200.1", t, t) for t in terms)]


SPEC = [
    ("200.1", "Definitions. These are the definitions for terms used in this part."),          # c0
    ("200.1", "Equipment means tangible personal property having a useful life of more than "
              "one year and a per-unit acquisition cost which equals or exceeds the lesser of "
              "the capitalization level or $10,000."),                                              # c1
    ("200.1", "Financial conflict of interest (FCOI) means a significant financial interest "
              "that could directly and significantly affect the research."),                       # c2
    ("200.1", "Voluntary committed cost sharing means cost sharing specifically pledged on a "
              "voluntary basis in the proposal's budget."),                                         # c3
    ("200.1", "Supplies means all tangible personal property other than equipment."),             # c4
    ("200.313", "Equipment. Title to equipment acquired under a Federal award vests in the recipient."),  # c5
    ("200.1", "Subrecipient means an entity that receives a subaward to carry out part of a Federal award."),  # c6
]
TERMS = ["Equipment", "Financial conflict of interest (FCOI)", "Voluntary committed cost sharing", "Supplies",
         "Subrecipient", "Participant support costs"]   # the last has no "means" chunk


def _passage(index, j, **extra):
    return {**kr._chunk_result(index, j), "kb_uuid": index.kb_uuid, "kb_title": "UG", **extra}


@pytest.fixture
def base(monkeypatch):
    index = _Index(SPEC, TERMS)
    monkeypatch.setattr(kr, "ready", lambda: True)
    monkeypatch.setattr(kr, "index_for", lambda dm, kb_uuid: index if kb_uuid == "kb-1" else None)
    monkeypatch.setattr(kb_grounding, "attach_lead_ins", lambda dm, kb_uuid, passages: passages)
    kb_grounding._DEFINED_TERMS.clear()
    return index


def _ids(passages):
    return [p["chunk_id"] for p in passages]


def test_a_named_term_adds_its_definition_at_the_end(base):
    pool = [_passage(base, 5), _passage(base, 0, kb_title="Uniform Guidance")]
    out = kb_grounding.pick_defined_terms(MagicMock(), pool, "What counts as equipment on our award?")
    assert _ids(out) == ["c5", "c0", "c1"]
    added = out[-1]
    # Tagged with the term, labelled like the last passage of its base.
    assert added["_defined"] == "Equipment" and added["kb_uuid"] == "kb-1" and added["kb_title"] == "Uniform Guidance"
    # The passages the turn had are the same objects, untouched.
    assert out[0] is pool[0] and "_defined" not in pool[0]


@pytest.mark.parametrize("question, added", [
    ("Do equipments need tagging?", ["c1"]),                                       # plural
    ("Is our FCOI policy enough?", ["c2"]),                                        # the parenthesised form
    ("Does a financial conflict of interest need reporting?", ["c2"]),             # the term without it
    ("Is committed cost sharing that is voluntary tracked?", ["c3"]),              # every content word, any order
    ("Is voluntary cost sharing tracked?", []),                                    # a word missing
    ("Which subrecipients need monitoring?", ["c6"]),
    ("When are participant support costs allowed?", []),                           # no "means" chunk
    ("What is an equipmentally sound plan?", []),                                  # not a whole word
])
def test_how_a_question_names_a_term(base, question, added):
    pool = [_passage(base, 0)]
    assert _ids(kb_grounding.pick_defined_terms(MagicMock(), pool, question)) == ["c0", *added]


def test_held_and_excluded_definitions_are_not_added(base):
    pool = [_passage(base, 1)]
    assert kb_grounding.pick_defined_terms(MagicMock(), pool, "Is a laptop equipment?") is pool
    # Covered by a merged passage counts as held too.
    pool = [_passage(base, 0, _covers=["c1"])]
    assert kb_grounding.pick_defined_terms(MagicMock(), pool, "Is a laptop equipment?") is pool
    base.excluded.add(1)
    kb_grounding._DEFINED_TERMS.clear()
    pool = [_passage(base, 0)]
    assert kb_grounding.pick_defined_terms(MagicMock(), pool, "Is a laptop equipment?") is pool


def test_at_most_the_cap_longest_term_first(base):
    pool = [_passage(base, 0)]
    question = "Are supplies or equipment bought with voluntary committed cost sharing?"
    out = kb_grounding.pick_defined_terms(MagicMock(), pool, question)
    # Of the three named, the two longest: "voluntary committed cost sharing", then "equipment" (over "supplies").
    assert _ids(out) == ["c0", "c3", "c1"]
    assert _ids(kb_grounding.pick_defined_terms(MagicMock(), pool, question, terms=1)) == ["c0", "c3"]
    assert _ids(kb_grounding.pick_defined_terms(MagicMock(), pool, question, terms=3)) == ["c0", "c3", "c1", "c4"]


def test_nothing_is_added_without_a_question_an_index_or_a_cap(base, monkeypatch):
    pool = [_passage(base, 0)]
    assert kb_grounding.pick_defined_terms(MagicMock(), pool, "   ") is pool
    assert kb_grounding.pick_defined_terms(MagicMock(), pool, "equipment", terms=0) is pool
    assert kb_grounding.pick_defined_terms(MagicMock(), [], "equipment") == []
    other = [{**_passage(base, 0), "kb_uuid": "kb-2"}]
    assert kb_grounding.pick_defined_terms(MagicMock(), other, "equipment") is other
    monkeypatch.setattr(kr, "ready", lambda: False)
    assert kb_grounding.pick_defined_terms(MagicMock(), pool, "equipment") is pool


def test_the_terms_are_read_again_for_a_rebuilt_index(base, monkeypatch):
    pool = [_passage(base, 0)]
    assert _ids(kb_grounding.pick_defined_terms(MagicMock(), pool, "equipment")) == ["c0", "c1"]
    rebuilt = _Index(SPEC, ["Supplies"])
    monkeypatch.setattr(kr, "index_for", lambda dm, kb_uuid: rebuilt)
    assert kb_grounding.pick_defined_terms(MagicMock(), [_passage(rebuilt, 0)], "equipment") == [_passage(rebuilt, 0)]


def test_the_setting_is_off_by_default_and_carries_its_cap():
    assert kb_grounding.defined_term_pick(None) is None
    assert kb_grounding.defined_term_pick({"chat_config": {"kb_section_completion_enabled": True}}) is None
    on = kb_grounding.defined_term_pick({"chat_config": {"kb_defined_term_pick_enabled": True}})
    assert on == {"terms": kr.DEFINED_TERM_PICK_TERMS}
    assert kb_grounding.defined_term_pick({"chat_config": {
        "kb_defined_term_pick_enabled": True, "kb_defined_term_pick_terms": "1"}}) == {"terms": 1}
    assert kb_grounding.defined_term_pick({"chat_config": {
        "kb_defined_term_pick_enabled": True, "kb_defined_term_pick_terms": "x"}}) == {"terms": kr.DEFINED_TERM_PICK_TERMS}


@pytest.mark.asyncio
async def test_chat_adds_definitions_only_with_completion_on_and_scores_the_follow_up_with_its_question(monkeypatch):
    calls = []

    def define(dm, passages, query, *, terms=None):
        calls.append((query, terms))
        return passages + [{"chunk_id": "def", "_defined": "Equipment"}]

    monkeypatch.setattr(kb_grounding, "complete_sections", lambda dm, passages, **kw: passages)
    monkeypatch.setattr(kb_grounding, "pick_long_sections",
                        lambda dm, passages, query, **kw: passages + [{"chunk_id": "long", "_picked": "200.313"}])
    monkeypatch.setattr(kb_grounding, "pick_defined_terms", define)
    monkeypatch.setattr("app.services.document_manager.get_document_manager", lambda: MagicMock())
    cfg = {"chat_config": {"kb_long_section_pick_enabled": False}}
    monkeypatch.setattr("app.services.kb_validation_service._active_system_config_doc", SimpleNamespace(get=lambda: cfg))
    pool = [{"chunk_id": "c0", "kb_uuid": "kb-1"}]
    history = [ModelRequest(parts=[UserPromptPart(content="Is a laptop equipment?")]),
               ModelResponse(parts=[TextPart(content="It depends on its cost.")])]

    # Completion alone, on by default: no definitions.
    assert await chat_service._with_complete_sections(pool, "And a printer?", history) == pool
    assert calls == []
    # The pick without completion: nothing at all.
    cfg["chat_config"] = {"kb_section_completion_enabled": False, "kb_defined_term_pick_enabled": True}
    assert await chat_service._with_complete_sections(pool, "And a printer?", history) is pool
    assert calls == []
    # Both on: the follow-up is scored together with the question it follows.
    cfg["chat_config"] = {"kb_long_section_pick_enabled": False, "kb_defined_term_pick_enabled": True,
                          "kb_defined_term_pick_terms": 1}
    out = await chat_service._with_complete_sections(pool, "And a printer?", history)
    assert _ids(out) == ["c0", "def"]
    assert calls == [("And a printer? Is a laptop equipment?", 1)]
    # With the long-section pick on too, the definitions come after its chunks.
    cfg["chat_config"]["kb_long_section_pick_enabled"] = True
    out = await chat_service._with_complete_sections(pool, "And a printer?", history)
    assert _ids(out) == ["c0", "long", "def"]
    # Without the turn's message (the several-KB path), no definitions.
    assert await chat_service._with_complete_sections(pool) == pool
    assert len(calls) == 2
    # A failure in the long-section pick still lets the definitions in; a failure in this pick leaves the rest.
    monkeypatch.setattr(kb_grounding, "pick_long_sections", lambda *a, **k: 1 / 0)
    assert _ids(await chat_service._with_complete_sections(pool, "And a printer?", history)) == ["c0", "def"]
    monkeypatch.setattr(kb_grounding, "pick_long_sections",
                        lambda dm, passages, query, **kw: passages + [{"chunk_id": "long", "_picked": "200.313"}])
    monkeypatch.setattr(kb_grounding, "pick_defined_terms", lambda *a, **k: 1 / 0)
    assert _ids(await chat_service._with_complete_sections(pool, "And a printer?", history)) == ["c0", "long"]
