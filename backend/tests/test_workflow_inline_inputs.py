"""Inline workflow inputs: text or JSON a run reads without an uploaded document.

The run stores the content on its own record (``input_context``) and the step
loader feeds it to every task alongside the documents' text. Nothing is
written as a document, so there is nothing to clean up afterwards.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bson import ObjectId

from app.services.workflow_inputs import (
    MAX_INLINE_INPUT_CHARS,
    MAX_INLINE_INPUTS,
    MAX_INLINE_LABEL_CHARS,
    InlineInputError,
    normalize_inline_inputs,
)
from tests.test_mgmt_api import _make_key, client  # noqa: F401  (fixture)
from tests.test_workflow_service import _fake_oid, _make_workflow, _stub_steps


# ---------------------------------------------------------------------------
# normalize_inline_inputs
# ---------------------------------------------------------------------------

class TestNormalize:
    def test_string_kept_as_text(self):
        assert normalize_inline_inputs([{"content": "hello", "label": "Note"}]) == [
            {"label": "Note", "format": "text", "text": "hello"},
        ]

    def test_json_serialized_readably(self):
        [entry] = normalize_inline_inputs([{"content": {"pi": "Ada", "amount": 5}}])
        assert entry["format"] == "json"
        assert entry["label"] == "Input 1"
        assert '"pi": "Ada"' in entry["text"]
        assert "\n" in entry["text"]  # indented, not one long line

    def test_none_and_empty(self):
        assert normalize_inline_inputs(None) == []
        assert normalize_inline_inputs([]) == []

    @pytest.mark.parametrize("content", ["", "   ", None])
    def test_blank_rejected(self, content):
        with pytest.raises(InlineInputError, match="Input 1 is empty"):
            normalize_inline_inputs([{"content": content}])

    def test_batch_mode_rejected(self):
        with pytest.raises(InlineInputError, match="batch mode"):
            normalize_inline_inputs([{"content": "x"}], batch_mode=True)

    def test_too_many_rejected(self):
        with pytest.raises(InlineInputError, match="Too many"):
            normalize_inline_inputs([{"content": "x"}] * (MAX_INLINE_INPUTS + 1))

    def test_too_large_rejected(self):
        with pytest.raises(InlineInputError, match="too large"):
            normalize_inline_inputs([{"content": "x" * (MAX_INLINE_INPUT_CHARS + 1)}])

    def test_label_capped(self):
        # A label is outside the content budget and becomes a prompt heading.
        [entry] = normalize_inline_inputs([{"content": "x", "label": "L" * MAX_INLINE_LABEL_CHARS}])
        assert len(entry["label"]) == MAX_INLINE_LABEL_CHARS
        with pytest.raises(InlineInputError, match="label is too long"):
            normalize_inline_inputs([{"content": "x", "label": "L" * (MAX_INLINE_LABEL_CHARS + 1)}])


# ---------------------------------------------------------------------------
# Step loading: inline inputs read like documents
# ---------------------------------------------------------------------------

def _db_with_one_extraction(docs=()):
    wf_id, step_id, task_id = ObjectId(), ObjectId(), ObjectId()
    workflow = {"_id": wf_id, "user_id": "owner", "steps": [step_id], "input_config": {}}
    by_uuid = {d["uuid"]: d for d in docs}
    db = MagicMock()
    db.workflow_step.find_one.return_value = {"_id": step_id, "name": "Extract", "tasks": [task_id]}
    db.workflow_step_task.find_one.return_value = {
        "_id": task_id, "name": "Extraction", "data": {"keys": ["amount"]},
    }
    db.smart_document.find_one.side_effect = lambda q, *a, **k: by_uuid.get(q.get("uuid"))
    return db, workflow, str(wf_id)


class TestBuildStepsData:
    def test_inline_inputs_follow_documents(self):
        from app.tasks.workflow_tasks import build_steps_data

        db, workflow, wf_id = _db_with_one_extraction(
            docs=[{"uuid": "D1", "title": "Award.pdf", "raw_text": "doc text"}],
        )
        inline = normalize_inline_inputs([{"content": {"amount": 5}, "label": "Packet"}])
        steps_data, _ = build_steps_data(
            db, workflow, wf_id, {"doc_uuids": ["D1"], "inline_inputs": inline},
        )
        task = steps_data[1]["tasks"][0]["data"]
        assert task["doc_texts"] == ["doc text", inline[0]["text"]]
        meta = task["doc_metas"][1]
        assert meta["uuid"] is None
        assert meta["title"] == "Packet"
        assert meta["kind"] == "inline_input"

    def test_inline_only_run_has_text(self):
        from app.tasks.workflow_tasks import build_steps_data

        db, workflow, wf_id = _db_with_one_extraction()
        inline = normalize_inline_inputs([{"content": "just text"}])
        steps_data, _ = build_steps_data(
            db, workflow, wf_id, {"doc_uuids": [], "inline_inputs": inline},
        )
        assert steps_data[1]["tasks"][0]["data"]["doc_texts"] == ["just text"]
        db.smart_document.find_one.assert_not_called()


# ---------------------------------------------------------------------------
# run_workflow: the input lives on the run, not in the broker message
# ---------------------------------------------------------------------------

class TestRunWorkflowStoresInputs:
    @patch("app.services.workflow_service.celery_app")
    @patch("app.services.workflow_service.WorkflowResult")
    @patch("app.services.workflow_service.get_user_model_name", new_callable=AsyncMock, return_value="m")
    @patch("app.services.workflow_service.Workflow")
    @patch("app.services.workflow_service.WorkflowStep")
    async def test_inputs_on_run_record_only(self, mock_step_cls, mock_wf_cls, _m, mock_wr_cls, mock_celery):
        from app.services.workflow_service import run_workflow

        wf = _make_workflow(steps=[_fake_oid(), _fake_oid()])
        mock_wf_cls.get = AsyncMock(return_value=wf)
        _stub_steps(mock_step_cls, ["Extract"])
        mock_result = MagicMock()
        mock_result.id = _fake_oid()
        mock_result.insert = AsyncMock()
        mock_wr_cls.return_value = mock_result

        inline = normalize_inline_inputs([{"content": "hello"}])
        await run_workflow(str(wf.id), [], "user1", inline_inputs=inline)

        assert mock_wr_cls.call_args.kwargs["input_context"] == {
            "doc_uuids": [], "inline_inputs": inline,
        }
        sent = mock_celery.send_task.call_args.kwargs["kwargs"]["trigger_step_data"]
        assert sent == {"doc_uuids": []}


# ---------------------------------------------------------------------------
# Readers of a finished run see the inputs
# ---------------------------------------------------------------------------

class TestRunReaders:
    async def test_judge_source_text_includes_inline(self):
        from app.services.workflow_service import _resolve_run_source_text

        result = MagicMock()
        result.input_context = {
            "doc_uuids": [],
            "inline_inputs": [{"label": "A", "format": "text", "text": "the source"}],
        }
        result.retrieved_sources = []
        assert await _resolve_run_source_text(result) == "the source"

    def test_input_key_tells_inputs_apart(self):
        from app.services.workflow_service import _input_doc_key

        def run(text):
            r = MagicMock()
            r.input_context = {"doc_uuids": ["D1"], "inline_inputs": [{"text": text}]}
            return r

        assert _input_doc_key(run("a")) == _input_doc_key(run("a"))
        assert _input_doc_key(run("a")) != _input_doc_key(run("b"))


# ---------------------------------------------------------------------------
# Management API
# ---------------------------------------------------------------------------

def _mgmt_patches(key, actor):
    return (
        patch("app.dependencies.ApiKey", **{"find_one": AsyncMock(return_value=key)}),
        patch("app.dependencies.audit_service.log_event", new_callable=AsyncMock),
        patch("app.routers.mgmt.User", **{"find_one": AsyncMock(return_value=actor)}),
    )


def _actor():
    actor = MagicMock()
    actor.user_id = "admin-user"
    actor.current_team = None
    actor.is_demo_user = False
    actor.demo_status = None
    return actor


def _key(scope):
    key = _make_key(scopes=[scope])
    key.created_by = "admin-user"
    return key


class TestMgmtRun:
    async def _run(self, client, body):  # noqa: F811
        wf = MagicMock()
        wf.name = "WF"
        wf.steps = []
        activity = MagicMock()
        activity.id = "act-1"
        activity.save = AsyncMock()
        p1, p2, p3 = _mgmt_patches(_key("workflows:run"), _actor())
        with (
            p1, p2, p3,
            patch("app.services.access_control.get_authorized_workflow",
                  new_callable=AsyncMock, return_value=wf),
            patch("app.services.activity_service.activity_start",
                  new_callable=AsyncMock, return_value=activity),
            patch("app.services.workflow_service.run_workflow",
                  new_callable=AsyncMock, return_value="sess-1") as mock_run,
        ):
            resp = await client.post(
                "/api/mgmt/v1/workflows/507f1f77bcf86cd799439011/run",
                headers={"X-API-Key": "vk_live_x"},
                json=body,
            )
        return resp, mock_run

    @pytest.mark.asyncio
    async def test_json_packet_reaches_the_run(self, client):  # noqa: F811
        resp, mock_run = await self._run(
            client, {"inline_inputs": [{"label": "Award", "content": {"pi": "Ada"}}]},
        )
        assert resp.status_code == 200
        assert resp.json()["session_id"] == "sess-1"
        [entry] = mock_run.call_args.kwargs["inline_inputs"]
        assert entry["label"] == "Award"
        assert entry["format"] == "json"
        assert mock_run.call_args.args[1] == []  # no documents needed

    @pytest.mark.asyncio
    async def test_bad_input_refused_before_running(self, client):  # noqa: F811
        resp, mock_run = await self._run(
            client, {"inline_inputs": [{"content": "x"}], "batch_mode": True},
        )
        assert resp.status_code == 400
        assert "batch mode" in resp.json()["detail"]
        mock_run.assert_not_called()


class TestMgmtRunStatus:
    async def _get(self, client, status, *, started_by_issuer=True):  # noqa: F811
        p1, p2, p3 = _mgmt_patches(_key("workflows:run"), _actor())
        with (
            p1, p2, p3,
            patch("app.routers.mgmt.ActivityEvent") as MockActivity,
            patch("app.services.workflow_service.get_workflow_status",
                  new_callable=AsyncMock, return_value=status) as mock_status,
        ):
            MockActivity.find_one = AsyncMock(
                return_value=MagicMock() if started_by_issuer else None,
            )
            resp = await client.get(
                "/api/mgmt/v1/workflows/runs/sess-1",
                headers={"X-API-Key": "vk_live_x"},
            )
        return resp, mock_status

    @pytest.mark.asyncio
    async def test_returns_status_as_issuer(self, client):  # noqa: F811
        resp, mock_status = await self._get(
            client, {"status": "completed", "final_output": {"output": "done"}},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "completed"
        assert mock_status.call_args.args == ("sess-1",)
        assert mock_status.call_args.kwargs["user"].user_id == "admin-user"

    @pytest.mark.asyncio
    async def test_unknown_or_unauthorized_is_404(self, client):  # noqa: F811
        resp, _ = await self._get(client, None)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_someone_elses_run_is_404(self, client):  # noqa: F811
        """Workflow access is not run access: a teammate's run of a shared
        workflow carries their documents and stays unreadable by id."""
        resp, mock_status = await self._get(
            client, {"status": "completed"}, started_by_issuer=False,
        )
        assert resp.status_code == 404
        mock_status.assert_not_called()


# ---------------------------------------------------------------------------
# Size pre-flight counts inline inputs
# ---------------------------------------------------------------------------

class TestInlineContextBudget:
    MODELS = {"available_models": [{"name": "qwen3.8", "context_window": 131072}]}

    def _check(self, text, doc_tokens=None):
        from app.tasks.workflow_tasks import context_overflow_failure

        db = MagicMock()
        db.smart_document.find.return_value = (
            [{"uuid": "d0", "title": "Doc", "token_count": doc_tokens}] if doc_tokens else []
        )
        trigger = {
            "doc_uuids": ["d0"] if doc_tokens else [],
            "inline_inputs": normalize_inline_inputs([{"content": text, "label": "Budget"}]),
        }
        steps = [
            {"name": "Document", "data": trigger},
            {"name": "Ask", "tasks": [{"name": "Prompt", "data": {}}], "data": {}},
        ]
        return context_overflow_failure(db, steps, "qwen3.8", self.MODELS)

    def test_small_input_fits(self):
        assert self._check("a modest budget") is None

    def test_oversize_input_refused_before_any_model_call(self):
        message, payload = self._check("budget line item " * 60_000)
        assert "input sent with this run" in message
        assert "Budget" in message
        assert payload["code"] == "context_over_budget"

    def test_input_counts_with_documents(self):
        # Neither alone overflows; together they do.
        assert self._check("word " * 50_000) is None
        assert self._check("word " * 50_000, doc_tokens=90_000) is not None
