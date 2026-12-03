"""A turn cut short around the answer checks keeps only what was checked
(review 11-23, C1).

On live a closed tab while the answer check and repair ran saved the raw
first draft as the turn, with no check record. Here the answer is held
until the checks are done, so a turn cut short while they read it keeps no
draft at all; one cut short after the checked answer was shown keeps that
answer with its check record, so a corrected answer still says so.
"""

from unittest.mock import AsyncMock

from pydantic_ai import Agent
from pydantic_ai.models.function import FunctionModel

from tests.test_chat_output import chat_harness  # noqa: F401 — fixture

DRAFT = "Indirect costs are capped at 10%."
REPAIRED = "Indirect costs are capped at 15%."
CHECK = {"version": 1, "outcome": "repaired", "original_answer": DRAFT}


def _answers(text: str) -> Agent:
    async def respond(messages, info):
        for char in text:
            yield char

    return Agent(FunctionModel(stream_function=respond))


def _saved(chat_harness):  # noqa: F811
    args, kwargs = chat_harness.failed.await_args
    return args[1], kwargs


async def test_a_failure_during_the_checks_saves_no_unchecked_draft(chat_harness, monkeypatch):  # noqa: F811
    from app.services import chat_service

    monkeypatch.setattr(chat_service, "_repair_answer", AsyncMock(side_effect=RuntimeError("checker down")))

    await chat_harness.run(_answers(DRAFT), message="What is the indirect cost cap?")

    body, kwargs = _saved(chat_harness)
    assert "10%" not in body
    assert kwargs["answer_check"] is None
    chat_harness.finalize.assert_not_awaited()


async def test_a_turn_ended_after_the_checks_keeps_the_corrected_answer_and_its_record(
    chat_harness, monkeypatch,  # noqa: F811
):
    from app.services import chat_service

    monkeypatch.setattr(chat_service, "_repair_answer", AsyncMock(return_value=(REPAIRED, CHECK)))
    # The claim check runs once the checked answer is on screen.
    monkeypatch.setattr(chat_service, "_check_cited_claims", AsyncMock(side_effect=RuntimeError("model down")))

    await chat_harness.run(_answers(DRAFT), message="What is the indirect cost cap?")

    body, kwargs = _saved(chat_harness)
    assert "capped at 15%" in body and "10%" not in body
    assert kwargs["answer_check"] == CHECK


async def test_a_cancelled_turn_saves_the_record_with_what_it_finished(monkeypatch):
    """A stop or a closed tab goes through _save_cancelled_turn with the same
    finished work as a failure."""
    from types import SimpleNamespace

    from app.services import chat_service

    saved = AsyncMock()
    monkeypatch.setattr(chat_service, "_save_failed_assistant_turn", saved)
    monkeypatch.setattr(chat_service, "_consume_stop_request", AsyncMock(return_value=False))
    work = {"tool_calls": None, "tool_results": None, "segments": None, "citations": None,
            "plan_state": None, "answer_check": CHECK}

    await chat_service._save_cancelled_turn(
        SimpleNamespace(), [REPAIRED], [], None, thinking=None, thinking_duration=None,
        completed_work=work,
    )

    args, kwargs = saved.await_args
    assert "capped at 15%" in args[1]
    assert kwargs["answer_check"] == CHECK


async def test_the_saved_turn_carries_the_record_onto_the_message():
    from types import SimpleNamespace

    from app.services import chat_service

    conversation = SimpleNamespace(add_message=AsyncMock(), active_plan=None)
    await chat_service._save_failed_assistant_turn(
        conversation, "Indirect costs are capped at 15%.", None, "client disconnected",
        answer_check=CHECK,
    )
    assert conversation.add_message.await_args.kwargs["answer_check"] == CHECK
