"""The answer check reaches the client on the end-of-turn event.

The answer is held until it is checked (chat_answer_repair on KB turns,
chat_doc_answer_check on attached-document turns), so the text that streams
is already the corrected one. The check record rides on the grounding_warning
event when it rewrote the answer, so the "corrected after checking" note shows
without a reload, as it does from the stored message.
"""

from unittest.mock import AsyncMock

from pydantic_ai import Agent
from pydantic_ai.models.function import FunctionModel

from tests.test_chat_output import chat_harness  # noqa: F401 — fixture

ORIGINAL = "Requests must be sent 10 days ahead."
CORRECTED = "Requests should be sent 10 days ahead."
REPAIRED = {"version": 1, "outcome": "repaired", "original_answer": ORIGINAL}


def _answers(text: str) -> Agent:
    async def respond(messages, info):
        for char in text:
            yield char

    return Agent(FunctionModel(stream_function=respond))


def _warnings(chunks: list[dict]) -> list[dict]:
    return [c for c in chunks if c["kind"] == "grounding_warning"]


async def test_a_repaired_kb_answer_streams_corrected_and_sends_the_check(chat_harness, monkeypatch):  # noqa: F811
    from app.services import chat_service

    monkeypatch.setattr(chat_service, "_repair_answer", AsyncMock(return_value=(CORRECTED, REPAIRED)))
    doc_check = AsyncMock()
    monkeypatch.setattr(chat_service, "_check_document_answer", doc_check)

    chunks = await chat_harness.run(_answers(ORIGINAL), message="When are extension requests due?")

    assert [c["content"] for c in chunks if c["kind"] == "text"] == [CORRECTED]
    warnings = _warnings(chunks)
    assert len(warnings) == 1 and warnings[0]["answer_check"] == REPAIRED
    assert chat_harness.finalize.call_args.kwargs["answer_check"] == REPAIRED
    doc_check.assert_not_awaited()


async def test_a_repaired_document_answer_sends_the_check(chat_harness, monkeypatch):  # noqa: F811
    from app.services import chat_service

    check = {**REPAIRED, "kind": "attached_documents"}
    monkeypatch.setattr(chat_service, "_repair_answer", AsyncMock(return_value=(ORIGINAL, None)))
    monkeypatch.setattr(chat_service, "_check_document_answer", AsyncMock(return_value=(CORRECTED, check)))

    chunks = await chat_harness.run(_answers(ORIGINAL), message="What is the award total?")

    assert [c["content"] for c in chunks if c["kind"] == "text"] == [CORRECTED]
    assert [w["answer_check"] for w in _warnings(chunks)] == [check]


async def test_a_check_that_kept_the_answer_sends_no_event(chat_harness, monkeypatch):  # noqa: F811
    from app.services import chat_service

    kept = {"version": 1, "outcome": "ok"}
    monkeypatch.setattr(chat_service, "_repair_answer", AsyncMock(return_value=(ORIGINAL, kept)))

    chunks = await chat_harness.run(_answers(ORIGINAL), message="When are extension requests due?")

    assert [c["content"] for c in chunks if c["kind"] == "text"] == [ORIGINAL]
    assert _warnings(chunks) == []
    # Stored as checked all the same; only the note's event is left out.
    assert chat_harness.finalize.call_args.kwargs["answer_check"] == kept
