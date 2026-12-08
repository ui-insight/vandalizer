"""The workflow optimizer must run trials on the inline inputs a run was given.

Text-mode runs and Run & Validate with text used to become temporary
documents, so a saved expected output's run listed them in ``doc_uuids``.
Inline inputs now live only in ``input_context.inline_inputs``; the optimizer
has to read them there, or a text-only expected output is skipped ("no test
inputs") and a mixed one is re-run without its text and scored against an
answer that was produced with it.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import workflow_optimizer as wo

_TEXT = [{"label": "Budget", "format": "text", "text": "Travel: $4,000"}]

_CONTEXTS = {
    "s-text": {"doc_uuids": [], "inline_inputs": _TEXT},
    "s-mixed": {"doc_uuids": ["d-1"], "inline_inputs": _TEXT},
    "s-docs": {"doc_uuids": ["d-1"]},
    "s-empty": {"doc_uuids": [], "inline_inputs": []},
}


def _wf():
    return SimpleNamespace(
        id="wf-1",
        validation_inputs=[
            {"type": "expected_output", "id": f"vi-{s}", "session_id": f"s-{s}", "output_text": s}
            for s in ("text", "mixed", "docs", "empty")
        ],
    )


async def _find_result(query):
    return SimpleNamespace(input_context=_CONTEXTS[query["session_id"]])


@pytest.mark.asyncio
async def test_inline_inputs_are_test_inputs():
    result_cls = MagicMock()
    result_cls.find_one = AsyncMock(side_effect=_find_result)
    readable = AsyncMock(return_value={"d-1"})
    with patch.object(wo, "WorkflowResult", result_cls), \
         patch.object(wo, "_readable_document_uuids", readable):
        inputs = await wo._resolve_test_inputs(_wf())

    by_id = {ti["id"]: ti for ti in inputs}
    # Text only: kept, and carries its text. An entry with no input at all is still dropped.
    assert set(by_id) == {"vi-text", "vi-mixed", "vi-docs"}
    assert by_id["vi-text"]["doc_uuids"] == []
    assert by_id["vi-text"]["inline_inputs"] == _TEXT
    assert by_id["vi-mixed"]["inline_inputs"] == _TEXT
    assert by_id["vi-docs"]["inline_inputs"] == []
    # No document lookup for an entry that has no documents.
    for call in readable.await_args_list:
        assert call.args[0]


@pytest.mark.asyncio
async def test_trial_builds_its_steps_with_the_inline_inputs():
    captured: dict = {}

    def fake_build(db, workflow_doc, wf_id, trigger):
        captured.update(trigger)
        raise wo.OptimizationInputError("stop after the build")

    db = MagicMock()
    db.workflow.find_one.return_value = {"_id": "x"}
    user_cls = MagicMock()
    user_cls.find_one = AsyncMock(return_value=None)
    user_cls.user_id = "user_id"
    with patch.object(wo.SystemConfig, "get_config", AsyncMock(return_value=None)), \
         patch.object(wo, "get_user_model_name", AsyncMock(return_value="m")), \
         patch("app.models.user.User", user_cls), \
         patch("app.tasks.get_sync_db", return_value=db), \
         patch("app.tasks.workflow_tasks.build_steps_data", side_effect=fake_build):
        with pytest.raises(wo.OptimizationInputError):
            await wo._execute_workflow_inproc(
                wf_id="507f1f77bcf86cd799439011", wf_data={}, user_id="u1",
                step_overrides={}, doc_uuids=["d-1"], inline_inputs=_TEXT,
            )

    assert captured["doc_uuids"] == ["d-1"]
    assert captured["inline_inputs"] == _TEXT


@pytest.mark.asyncio
async def test_one_test_input_passes_its_inline_inputs_to_the_trial():
    run = AsyncMock(return_value=(None, {}, 0, 0))
    # No judgeable output: returns before scoring, which this test is not about.
    with patch.object(wo, "_execute_workflow_inproc", run), \
         patch.object(wo, "_serialize_for_judge", return_value=None):
        await wo._execute_and_score(
            wf=SimpleNamespace(id="wf-1"), wf_data={}, user_id="u1", step_overrides={},
            test_input={"id": "vi-text", "doc_uuids": [], "inline_inputs": _TEXT},
        )
    assert run.await_args.kwargs["inline_inputs"] == _TEXT
