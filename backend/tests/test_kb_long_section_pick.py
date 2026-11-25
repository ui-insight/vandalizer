"""A section too long to complete gives a turn its chunks that best match the question (kb_grounding.pick_long_sections),
after section completion, unless chat_config.kb_long_section_pick_enabled is False."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

from app.services import chat_service, kb_grounding, kb_retrieval as kr


class _BM25:
    """Scores a chunk by how many of the query's words it holds."""

    def __init__(self, texts):
        self.words = [set(t.split()) for t in texts]

    def scores(self, query):
        q = query.split()
        return [float(sum(w in ws for w in q)) for ws in self.words]


class _Index:
    """A base's chunks in document order: section keys, with a source without numbers."""

    def __init__(self, spec):
        self.chunks, self.keys = [], []
        for n, (key, text) in enumerate(spec):
            self.chunks.append({"content": text, "metadata": {"section_key": key, "source_id": "src"},
                                "chunk_id": f"c{n}"})
            self.keys.append(key)
        self.excluded = set()
        self.position = {c["chunk_id"]: i for i, c in enumerate(self.chunks)}
        self.count = len(self.chunks)
        self.bm25 = _BM25([c["content"] for c in self.chunks])


def _text(words, size=1000):
    return (words + " ").ljust(size, "x")


SPEC = [
    ("734.20", _text("scope intro")),                       # c0
    ("734.20", _text("deemed export release technology")),  # c1: best for the question
    ("734.20", _text("encryption items note")),             # c2: no question word
    ("734.20", _text("release of software")),               # c3: second best
    ("734.20", _text("export definition")),                 # c4: third
    ("734.20", _text("filler")),                            # c5
    ("734.20", _text("filler")),                            # c6
    ("734.20", _text("filler")),                            # c7: 734.20 is 8,000 chars
    ("734.3", _text("items subject release export", 500)),  # c8 c9: 734.3 is short, 1,000 chars
    ("734.3", _text("more", 500)),
    ("source:faq", _text("export release faq", 9000)),      # c10: no section numbers
]
QUESTION = "is a release of technology a deemed export"


def _passage(index, j, **extra):
    return {**kr._chunk_result(index, j), "kb_uuid": "kb-1", "kb_title": "EAR", **extra}


@pytest.fixture
def base(monkeypatch):
    index = _Index(SPEC)
    monkeypatch.setattr(kr, "ready", lambda: True)
    monkeypatch.setattr(kr, "index_for", lambda dm, kb_uuid: index if kb_uuid == "kb-1" else None)
    monkeypatch.setattr(kr, "expand", lambda index, query: query)
    monkeypatch.setattr(kb_grounding, "attach_lead_ins", lambda dm, kb_uuid, passages: passages)
    return index


def test_a_long_section_adds_its_best_chunks_after_its_last_passage(base):
    pool = [_passage(base, 0), _passage(base, 8), _passage(base, 5)]
    out = kb_grounding.pick_long_sections(MagicMock(), pool, QUESTION, max_chars=5000)
    # 734.20 is over the 5,000 cap: its two best chunks the pool lacks, best first, after its last passage (c5).
    # 734.3 is short (completion's business) and gets nothing.
    assert [p["chunk_id"] for p in out] == ["c0", "c8", "c5", "c1", "c3"]
    picked = {p["chunk_id"]: p for p in out if p.get("_picked")}
    assert set(picked) == {"c1", "c3"}
    assert picked["c1"]["_picked"] == "734.20" and picked["c1"]["kb_uuid"] == "kb-1" and picked["c1"]["kb_title"] == "EAR"
    # The passages the turn had are the same objects, untouched.
    assert out[0] is pool[0] and "_picked" not in pool[0]


def test_held_excluded_and_unmatched_chunks_are_not_picked(base):
    base.excluded.add(3)
    pool = [_passage(base, 1), _passage(base, 0)]
    out = kb_grounding.pick_long_sections(MagicMock(), pool, QUESTION, max_chars=5000, per_section=5)
    # c1 is held, c3 excluded, c2 and the fillers share no word with the question: c4 alone (score 1).
    # Without c3 the section is 7,000 chars, still over the cap.
    assert [p["chunk_id"] for p in out] == ["c1", "c0", "c4"]


def test_the_turn_s_budget_and_the_per_section_cap(base):
    pool = [_passage(base, 0)]
    out = kb_grounding.pick_long_sections(MagicMock(), pool, QUESTION, max_chars=5000, per_section=1)
    assert [p["chunk_id"] for p in out] == ["c0", "c1"]
    out = kb_grounding.pick_long_sections(MagicMock(), pool, QUESTION, max_chars=5000, turn_chars=1500)
    # c1 fits (1,000 chars); c3 would take the turn to 2,000.
    assert [p["chunk_id"] for p in out] == ["c0", "c1"]


def test_nothing_is_added_without_a_long_section_a_question_or_an_index(base):
    # At the default cap (12,000) 734.20 is completed, not picked from; a source without numbers is left alone.
    pool = [_passage(base, 0), _passage(base, 10)]
    assert kb_grounding.pick_long_sections(MagicMock(), pool, QUESTION) is pool
    pool = [_passage(base, 0)]
    assert kb_grounding.pick_long_sections(MagicMock(), pool, "  ", max_chars=5000) is pool
    assert kb_grounding.pick_long_sections(MagicMock(), [], QUESTION, max_chars=5000) == []
    other = [{**_passage(base, 0), "kb_uuid": "kb-2"}]
    assert kb_grounding.pick_long_sections(MagicMock(), other, QUESTION, max_chars=5000) is other


def test_the_setting_is_on_by_default_and_carries_its_caps():
    on = {"per_section": kr.LONG_SECTION_PICK_CHUNKS, "turn_chars": kr.LONG_SECTION_PICK_TURN_CHARS}
    assert kb_grounding.long_section_pick(None) == on
    assert kb_grounding.long_section_pick({"chat_config": {"kb_section_completion_enabled": True}}) == on
    assert kb_grounding.long_section_pick({"chat_config": {"kb_long_section_pick_enabled": True}}) == on
    assert kb_grounding.long_section_pick({"chat_config": {"kb_long_section_pick_enabled": False}}) is None
    custom = kb_grounding.long_section_pick({"chat_config": {
        "kb_long_section_pick_enabled": True, "kb_long_section_pick_chunks": "3",
        "kb_long_section_pick_turn_chars": "x"}})
    assert custom == {"per_section": 3, "turn_chars": kr.LONG_SECTION_PICK_TURN_CHARS}


@pytest.mark.asyncio
async def test_chat_picks_only_with_both_settings_on_and_scores_the_follow_up_with_its_question(monkeypatch):
    calls = []

    def pick(dm, passages, query, *, max_chars=None, per_section=None, turn_chars=None):
        calls.append((query, max_chars, per_section, turn_chars))
        return passages + [{"chunk_id": "best", "_picked": "734.20"}]

    monkeypatch.setattr(kb_grounding, "complete_sections", lambda dm, passages, **kw: passages)
    monkeypatch.setattr(kb_grounding, "pick_long_sections", pick)
    monkeypatch.setattr("app.services.document_manager.get_document_manager", lambda: MagicMock())
    cfg = {"chat_config": {"kb_section_completion_enabled": True, "kb_long_section_pick_enabled": False}}
    monkeypatch.setattr("app.services.kb_validation_service._active_system_config_doc", SimpleNamespace(get=lambda: cfg))
    pool = [{"chunk_id": "c0", "kb_uuid": "kb-1"}]
    history = [ModelRequest(parts=[UserPromptPart(content="What is a deemed export?")]),
               ModelResponse(parts=[TextPart(content="A release of technology to a foreign person.")])]

    # Completion alone: no pick.
    assert await chat_service._with_complete_sections(pool, "And for software?", history) == pool
    assert calls == []
    # The pick without completion: nothing at all.
    cfg["chat_config"] = {"kb_section_completion_enabled": False, "kb_long_section_pick_enabled": True}
    assert await chat_service._with_complete_sections(pool, "And for software?", history) is pool
    assert calls == []
    # Both on, as they are by default: the follow-up is scored together with
    # the question it follows.
    cfg["chat_config"] = {"kb_section_completion_max_chars": 9000}
    out = await chat_service._with_complete_sections(pool, "And for software?", history)
    assert [p["chunk_id"] for p in out] == ["c0", "best"]
    assert calls == [("And for software? What is a deemed export?", 9000, kr.LONG_SECTION_PICK_CHUNKS,
                      kr.LONG_SECTION_PICK_TURN_CHARS)]
    # Without the turn's message (the several-KB path), no pick.
    assert await chat_service._with_complete_sections(pool) == pool
    assert len(calls) == 1
    # A failure in the pick leaves the completed snippets.
    monkeypatch.setattr(kb_grounding, "complete_sections",
                        lambda dm, passages, **kw: passages + [{"chunk_id": "more", "_completed": "734.3"}])
    monkeypatch.setattr(kb_grounding, "pick_long_sections", lambda *a, **k: 1 / 0)
    out = await chat_service._with_complete_sections(pool, "And for software?", history)
    assert [p["chunk_id"] for p in out] == ["c0", "more"]
