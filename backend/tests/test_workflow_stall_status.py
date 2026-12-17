"""A workflow run that stalls ends with a clear failure, and a run that is
merely slow says what it is doing (#1295).

An API caller polled a two-step run for 33 minutes and saw "running", 0 then
1 of 2 steps, and nothing else. Three things in the code made that possible
whatever the provider was doing:

* one model call that never got an answer was retried for 30 minutes
  (5 attempts here x 3 in the provider SDK x the 120 second request limit)
  and the workflow task then retried the step, up to three more times;
* a step reported nothing between starting and finishing, so ten prompts
  finishing one by one looked the same as ten prompts going nowhere;
* a run that reached the task's time limit kept waiting on its tasks until
  the worker was killed, and stayed "running" for two more hours.
"""

import asyncio
import threading
import types
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from celery.exceptions import Retry, SoftTimeLimitExceeded
from pydantic_ai.exceptions import ModelAPIError

from app.schemas.workflows import WorkflowStatusResponse
from app.services import llm_service
from app.services.extraction_engine import ExtractionError
from app.services.llm_service import (
    LLMCallDeadlineExceeded,
    RetryingModel,
    llm_call_deadline_seconds,
    observe_llm_retries,
)
from app.services.workflow_engine import (
    DocumentNode,
    MultiTaskNode,
    Node,
    WorkflowEngine,
    WorkflowStepError,
)
from app.tasks import is_transient_llm_error as task_is_transient
from tests.test_workflow_tasks import (
    _fake_oid,
    _make_result_doc,
    _make_workflow_doc,
    _mock_db,
)


# ---------------------------------------------------------------------------
# One model call has a total time budget
# ---------------------------------------------------------------------------

def _wrap(inner) -> RetryingModel:
    model = RetryingModel.__new__(RetryingModel)
    model.wrapped = inner
    return model


def _deadline(monkeypatch, seconds):
    monkeypatch.setattr(llm_service, "llm_call_deadline_seconds", lambda settings: seconds)


class _NeverAnswers:
    model_name = "slow-model"

    def __init__(self):
        self.calls = 0

    async def request(self, messages, model_settings, model_request_parameters):
        self.calls += 1
        await asyncio.sleep(30)


class _AlwaysTimesOut:
    """Each attempt waits out its request limit, then fails the way the
    provider client reports a timeout."""

    model_name = "slow-model"

    def __init__(self):
        self.calls = 0

    async def request(self, messages, model_settings, model_request_parameters):
        self.calls += 1
        await asyncio.sleep(0.02)
        raise ModelAPIError(model_name="slow-model", message="Request timed out.")


class TestCallDeadline:
    async def test_a_call_that_never_answers_fails_at_the_deadline(self, monkeypatch):
        _deadline(monkeypatch, 0.05)
        inner = _NeverAnswers()
        with pytest.raises(LLMCallDeadlineExceeded) as raised:
            await asyncio.wait_for(_wrap(inner).request([], None, None), timeout=5)
        assert inner.calls == 1
        assert raised.value.attempts == 1
        assert "slow-model" in str(raised.value)
        assert "did not return a response" in str(raised.value)

    async def test_retries_stop_at_the_deadline_and_the_error_says_why(self, monkeypatch):
        """Without the budget this is 5 attempts however long each one takes."""
        _deadline(monkeypatch, 0.07)
        monkeypatch.setattr(llm_service, "_retry_backoff_seconds", lambda attempt: 0.02)
        inner = _AlwaysTimesOut()
        with pytest.raises(LLMCallDeadlineExceeded) as raised:
            await _wrap(inner).request([], {"timeout": 120.0}, None)
        assert 2 <= inner.calls < llm_service.MAX_TRANSIENT_LLM_RETRIES + 1
        message = str(raised.value)
        assert "last error: Request timed out." in message
        # Names the limit an admin can raise for a step that needs longer.
        assert "120-second" in message
        assert isinstance(raised.value.__cause__, ModelAPIError)

    async def test_a_call_inside_the_deadline_is_untouched(self, monkeypatch):
        _deadline(monkeypatch, 5)
        monkeypatch.setattr(llm_service, "_retry_backoff_seconds", lambda attempt: 0)

        class _Recovers:
            calls = 0

            async def request(self, *args):
                self.calls += 1
                if self.calls < 3:
                    raise ModelAPIError(model_name="m", message="Connection error.")
                return types.SimpleNamespace(parts=[], usage=None)

        inner = _Recovers()
        await _wrap(inner).request([], None, None)
        assert inner.calls == 3

    async def test_a_timeout_the_provider_raised_is_not_relabelled(self, monkeypatch):
        _deadline(monkeypatch, 5)

        class _Raises:
            async def request(self, *args):
                raise TimeoutError("socket")

        with pytest.raises(TimeoutError) as raised:
            await _wrap(_Raises()).request([], None, None)
        assert not isinstance(raised.value, LLMCallDeadlineExceeded)

    async def test_the_budget_can_be_switched_off(self, monkeypatch):
        _deadline(monkeypatch, None)

        class _Answers:
            async def request(self, *args):
                return "ok"

        assert await _wrap(_Answers()).request([], None, None) == "ok"

    def test_the_default_budget_is_ten_minutes(self):
        assert llm_call_deadline_seconds({"timeout": 120.0}) == 600.0
        assert llm_call_deadline_seconds(None) == 600.0

    def test_a_longer_request_limit_still_gets_one_full_attempt(self):
        assert llm_call_deadline_seconds({"timeout": 900.0}) == 900.0

    def test_zero_switches_the_budget_off(self, monkeypatch):
        monkeypatch.setenv("LLM_CALL_DEADLINE_SECONDS", "0")
        assert llm_call_deadline_seconds({"timeout": 120.0}) is None

    def test_a_spent_budget_is_not_retried_by_anything_above_it(self):
        """It chains to the transient error it gave up on, and the engines
        wrap it again; neither may make the workflow task run the step over."""
        cause = ModelAPIError(model_name="m", message="Request timed out.")
        try:
            try:
                raise LLMCallDeadlineExceeded("m", 600.0, 5, 120.0, "Request timed out.") from cause
            except LLMCallDeadlineExceeded as spent:
                raise ExtractionError(f"Extraction failed: {spent}") from spent
        except ExtractionError as wrapped:
            assert not task_is_transient(wrapped)
            assert not task_is_transient(wrapped.__cause__)
            assert not llm_service.is_transient_llm_error(wrapped.__cause__)
        assert not isinstance(LLMCallDeadlineExceeded("m", 1.0, 1, None, None), TimeoutError)

    async def test_each_retry_is_reported_to_the_observer(self, monkeypatch):
        _deadline(monkeypatch, 5)
        monkeypatch.setattr(llm_service, "_retry_backoff_seconds", lambda attempt: 0)

        class _FailsTwice:
            calls = 0

            async def request(self, *args):
                self.calls += 1
                if self.calls <= 2:
                    raise ModelAPIError(model_name="m", message="Connection error.")
                return "ok"

        seen: list[dict] = []
        with observe_llm_retries(seen.append):
            await _wrap(_FailsTwice()).request([], None, None)
        assert [event["attempt"] for event in seen] == [1, 2]
        assert seen[0]["error"].endswith("Connection error.")
        assert seen[0]["max_attempts"] == llm_service.MAX_TRANSIENT_LLM_RETRIES + 1


# ---------------------------------------------------------------------------
# A step reports each of its tasks
# ---------------------------------------------------------------------------

class _Task(Node):
    def __init__(self, label, action=None):
        super().__init__("Prompt")
        self.data = {"prompt": label}
        self.action = action
        self.ran = False

    def process(self, inputs):
        self.ran = True
        if self.action:
            self.action()
        return {"output": self.data["prompt"], "input": None, "step_name": self.name}


def _step(tasks, max_workers=4):
    node = MultiTaskNode("Parallel Extraction")
    node.add_tasks(tasks)
    node.max_workers = max_workers
    records: list[dict] = []
    node.progress_publisher = records.append
    return node, records


class TestStepProgress:
    def test_every_task_is_listed_and_ends_completed(self):
        node, records = _step([_Task(f"Find the {n}") for n in ("deadline", "budget cap", "eligibility")])
        node.process({})

        first, last = records[0], records[-1]
        assert first["tasks_total"] == 3 and first["tasks_pending"] == 3
        assert last["tasks_completed"] == 3 and last["tasks_running"] == 0
        assert [t["label"] for t in last["tasks"]] == ["Find the deadline", "Find the budget cap", "Find the eligibility"]
        assert all(t["status"] == "completed" and t["started_at"] and t["finished_at"] for t in last["tasks"])
        assert last["step_name"] == "Parallel Extraction"
        assert isinstance(last["started_at"], datetime)

    def test_a_task_is_labelled_by_its_name_when_it_has_one(self):
        named = _Task("You are extracting risk flags from a funding announcement.\nReturn JSON.")
        named.data["name"] = "extract-risk-flags"
        unnamed = _Task("word " * 40)
        node, records = _step([named, unnamed])
        node.process({})
        first, second = records[-1]["tasks"]
        assert first["label"] == "extract-risk-flags"
        assert second["label"].endswith("...") and len(second["label"]) == 80

    def test_a_running_step_shows_which_tasks_are_done_running_and_waiting(self):
        release = threading.Event()
        node, records = _step(
            [_Task("quick"), _Task("slow", action=lambda: release.wait(5)), _Task("queued")],
            max_workers=1,
        )
        worker = threading.Thread(target=node.process, args=({},))
        worker.start()
        try:
            for _ in range(500):
                if records and records[-1]["tasks_completed"] == 1 and records[-1]["tasks_running"] == 1:
                    break
                threading.Event().wait(0.01)
            mid = records[-1]
            assert [t["status"] for t in mid["tasks"]] == ["completed", "running", "pending"]
            assert mid["max_parallel"] == 1
        finally:
            release.set()
            worker.join(5)
        assert records[-1]["tasks_completed"] == 3

    def test_a_model_retry_is_counted_on_the_task_that_made_it(self):
        def flaky_call():
            llm_service._notify_retry(1, ModelAPIError(model_name="m", message="Request timed out."), 0.5)

        node, records = _step([_Task("steady"), _Task("flaky", action=flaky_call)])
        node.process({})
        steady, flaky = records[-1]["tasks"]
        assert steady["llm_retries"] == 0 and steady["last_retry_error"] is None
        assert flaky["llm_retries"] == 1
        assert "Request timed out." in flaky["last_retry_error"]
        assert flaky["last_retry_at"] is not None

    def test_a_failed_task_is_marked_and_queued_tasks_never_start(self):
        def boom():
            raise RuntimeError("provider said no")

        queued = _Task("queued behind the failure")
        node, records = _step([_Task("fails", action=boom), queued], max_workers=1)
        with pytest.raises(RuntimeError, match="provider said no"):
            node.process({})
        assert queued.ran is False
        failed, waiting = records[-1]["tasks"]
        assert failed["status"] == "failed" and failed["error"] == "provider said no"
        assert waiting["status"] == "pending"

    def test_the_first_failure_in_task_order_is_the_one_raised(self):
        def boom(text):
            def raise_it():
                raise RuntimeError(text)
            return raise_it

        node, _ = _step([_Task("ok"), _Task("a", action=boom("first")), _Task("b", action=boom("second"))])
        with pytest.raises(RuntimeError, match="first"):
            node.process({})

    def test_a_publisher_that_fails_does_not_fail_the_step(self):
        node, _ = _step([_Task("one")])

        def broken(record):
            raise OSError("database went away")

        node.progress_publisher = broken
        assert node.process({})["output"] == "one"

    def test_reaching_the_time_limit_does_not_wait_for_running_tasks(self):
        """The hard limit follows the soft one by a minute; a step that kept
        waiting on its tasks was killed before the run could be failed."""
        release = threading.Event()
        node, _ = _step([_Task("stuck", action=lambda: release.wait(20))])
        outcome: list[BaseException] = []

        def run():
            try:
                with patch("concurrent.futures.wait", side_effect=SoftTimeLimitExceeded()):
                    node.process({})
            except BaseException as exc:
                outcome.append(exc)

        worker = threading.Thread(target=run)
        worker.start()
        worker.join(5)
        try:
            assert not worker.is_alive(), "the step waited for a task that was still running"
            assert isinstance(outcome[0], SoftTimeLimitExceeded)
        finally:
            release.set()


class TestEngineReportsTheStep:
    def _engine(self, task):
        engine = WorkflowEngine()
        doc = DocumentNode({"doc_uuids": ["a"]})
        step = MultiTaskNode("Consolidation")
        step.add_task(task)
        engine.add_node(doc)
        engine.add_node(step)
        engine.connect(doc, step)
        return engine

    def test_the_run_record_gets_the_step_start_and_its_tasks(self):
        updates: list[dict] = []
        self._engine(_Task("Write the checklist")).execute(workflow_result_updater=updates.append)

        start = updates.index({"current_step_name": "Consolidation", "current_step_detail": "Starting Consolidation"})
        # Its own write: the certification runtimes match the start event's
        # exact shape, so the new fields must not ride on it.
        assert set(updates[start + 1]) == {"current_step_started_at", "step_progress"}
        assert isinstance(updates[start + 1]["current_step_started_at"], datetime)
        assert updates[start + 1]["step_progress"] is None
        progress = [u["step_progress"] for u in updates if u.get("step_progress")]
        assert progress[-1]["step_name"] == "Consolidation"
        assert progress[-1]["tasks_completed"] == 1

    def test_a_spent_call_budget_fails_the_step_by_name(self):
        def stalled():
            raise LLMCallDeadlineExceeded("default-agent-large", 600.0, 2, 120.0, "Request timed out.")

        updates: list[dict] = []
        with pytest.raises(WorkflowStepError) as raised:
            self._engine(_Task("Write the checklist", action=stalled)).execute(
                workflow_result_updater=updates.append,
            )
        message = str(raised.value)
        assert message.startswith("Consolidation step failed: ")
        assert "did not return a response within 600 seconds" in message
        progress = [u["step_progress"] for u in updates if u.get("step_progress")]
        assert progress[-1]["tasks"][0]["status"] == "failed"


# ---------------------------------------------------------------------------
# The workflow task turns a stall into a terminal failure
# ---------------------------------------------------------------------------

def _db(**result_fields):
    wf_id, result_id = _fake_oid(), _fake_oid()
    result_doc = _make_result_doc(result_id=result_id, workflow_id=wf_id)
    result_doc.update(result_fields)
    db = _mock_db(workflow_doc=_make_workflow_doc(wf_id=wf_id), result_doc=result_doc)
    db.ids = (wf_id, result_id)
    return db


def _run_execute(db, engine_error):
    from app.tasks.workflow_tasks import execute_workflow_task

    engine = MagicMock()
    engine.execute.side_effect = engine_error
    wf_id, result_id = db.ids
    with patch("app.tasks.workflow_tasks._get_db", return_value=db), \
         patch("app.services.workflow_engine.build_workflow_engine", return_value=engine), \
         patch.object(execute_workflow_task, "retry", side_effect=Retry()) as retry, \
         patch.object(execute_workflow_task.request, "retries", 0, create=True):
        try:
            result = execute_workflow_task(
                workflow_result_id=str(result_id), workflow_id=str(wf_id),
                trigger_step_data={"doc_uuids": []}, model="gpt-4o",
            )
        except Retry:
            return retry, "retried", None
        except type(engine_error):
            return retry, "raised", None
    return retry, "returned", result


def _sets(db):
    return [c[0][1].get("$set", {}) for c in db.workflow_result.update_one.call_args_list]


class TestTaskEndsAStalledRun:
    def test_the_time_limit_fails_the_run_with_a_message_naming_the_step(self):
        db = _db(
            current_step_name="Consolidation (Markdown deliverable)",
            step_progress={"tasks_total": 1, "tasks_completed": 0},
        )
        retry, outcome, result = _run_execute(db, SoftTimeLimitExceeded())

        assert outcome == "returned" and result["status"] == "error"
        retry.assert_not_called()
        errors = [s for s in _sets(db) if s.get("status") == "error"]
        assert len(errors) == 1
        message = errors[0]["error"]
        assert "still running after 60 minutes" in message
        assert '"Consolidation (Markdown deliverable)"' in message
        assert "0 of 1 tasks finished" in message
        assert "SoftTimeLimitExceeded" not in message
        assert errors[0]["error_payload"]["code"] == "run_time_limit_exceeded"

    def test_a_spent_call_budget_is_not_retried(self):
        """Before, the timeout it chains to made the task retry the step three
        more times: two hours for one request that never answers."""
        spent = LLMCallDeadlineExceeded("m", 600.0, 2, 120.0, "Request timed out.")
        spent.__cause__ = ModelAPIError(model_name="m", message="Request timed out.")
        db = _db()
        retry, outcome, _ = _run_execute(db, spent)

        assert outcome == "raised"
        retry.assert_not_called()
        errors = [s for s in _sets(db) if s.get("status") == "error"]
        assert len(errors) == 1
        assert "did not return a response within 600 seconds" in errors[0]["error"]

    def test_a_retry_of_the_task_is_visible_while_it_waits(self):
        db = _db()
        retry, outcome, _ = _run_execute(db, ModelAPIError(model_name="m", message="Connection error."))

        assert outcome == "retried"
        notes = [s["current_step_detail"] for s in _sets(db) if "retrying it" in str(s.get("current_step_detail"))]
        assert len(notes) == 1
        assert "in 30 seconds (attempt 2 of 4)" in notes[0]
        assert "Connection error." in notes[0]
        assert [s for s in _sets(db) if s.get("status") == "error"] == []


# ---------------------------------------------------------------------------
# The status API carries it
# ---------------------------------------------------------------------------

def _result(**fields):
    base = dict(
        id=_fake_oid(), session_id="ca6ceffd", status="running", workflow=None,
        num_steps_completed=0, num_steps_total=2,
        current_step_name="Parallel Extraction (Prompt)", current_step_detail="Prompt: ...",
        current_step_preview=None, final_output=None, steps_output={}, output_step_names=[],
        approval_request_id=None, error=None, error_payload=None, retrieved_sources=[],
        document_title="nsf24572.pdf", start_time=datetime(2026, 12, 15, 22, 19, 6, tzinfo=timezone.utc),
        model="default-agent-large",
    )
    base.update(fields)
    return types.SimpleNamespace(**base)


class TestStatusResponse:
    async def _status(self, result):
        from app.services.workflow_service import get_workflow_status

        with patch("app.services.workflow_service.WorkflowResult") as results, \
             patch("app.services.workflow_service.describe_run", return_value=None):
            results.find_one = AsyncMock(return_value=result)
            return await get_workflow_status(result.session_id)

    async def test_a_running_step_reports_its_tasks_and_last_progress(self):
        started = datetime(2026, 12, 15, 22, 19, 20, tzinfo=timezone.utc)
        heartbeat = datetime(2026, 12, 15, 22, 24, 2, tzinfo=timezone.utc)
        progress = {
            "step_name": "Parallel Extraction (Prompt)", "started_at": started, "updated_at": heartbeat,
            "max_parallel": 2, "tasks_total": 10, "tasks_completed": 4, "tasks_running": 2,
            "tasks_pending": 4, "tasks_failed": 0,
            "tasks": [{"index": 0, "name": "Prompt", "status": "completed", "llm_retries": 1}],
        }
        status = await self._status(_result(
            current_step_started_at=started, step_progress=progress,
            last_progress_at=heartbeat, delivery_attempts=2,
        ))
        body = WorkflowStatusResponse(**status).model_dump(mode="json")

        assert body["step_progress"]["tasks_completed"] == 4
        assert body["step_progress"]["tasks"][0]["llm_retries"] == 1
        assert body["current_step_started_at"].startswith("2026-12-15T22:19:20")
        assert body["last_progress_at"].startswith("2026-12-15T22:24:02")
        assert body["delivery_attempts"] == 2
        # What callers already read is unchanged.
        assert body["status"] == "running"
        assert body["num_steps_completed"] == 0 and body["num_steps_total"] == 2

    async def test_a_run_recorded_before_the_fields_existed_still_answers(self):
        status = await self._status(_result())
        body = WorkflowStatusResponse(**status).model_dump(mode="json")

        assert body["step_progress"] is None
        assert body["current_step_started_at"] is None
        assert body["last_progress_at"] is None
        assert body["delivery_attempts"] == 0
