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
        assert f"{inner.calls} attempts" in message
        # Names the limit an admin can raise for a step that needs longer.
        assert "limited to 120 seconds" in message
        # Sub-second budgets used to print as "within 0 seconds".
        assert "within 0.07 seconds" in message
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

    def test_a_raised_request_limit_keeps_room_for_a_second_attempt(self):
        """Raising the limit is the remedy the error recommends; a budget of
        exactly one request would take the model's retries away for it."""
        assert llm_call_deadline_seconds({"timeout": 900.0}) == 1800.0
        assert llm_call_deadline_seconds({"timeout": 600.0}) == 1200.0
        assert llm_call_deadline_seconds({"timeout": 250.0}) == 600.0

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


class TestRateLimitWaitsAreVisible:
    def _transport(self, statuses, monkeypatch):
        import httpx

        class _Wrapped(httpx.AsyncBaseTransport):
            def __init__(self):
                self.left = list(statuses)

            async def handle_async_request(self, request):
                return httpx.Response(self.left.pop(0), request=request)

        async def instant(_):
            return None

        monkeypatch.setattr(llm_service.asyncio, "sleep", instant)
        return llm_service.RateLimitRetryTransport(_Wrapped())

    async def test_each_429_wait_reaches_the_observer(self, monkeypatch):
        import httpx

        transport = self._transport([429, 429, 200], monkeypatch)
        seen: list[dict] = []
        with observe_llm_retries(seen.append):
            response = await transport.handle_async_request(httpx.Request("POST", "http://gateway/v1"))
        assert response.status_code == 200
        assert [event["kind"] for event in seen] == ["rate_limit", "rate_limit"]
        assert "HTTP 429" in seen[0]["error"]
        assert seen[0]["max_attempts"] == llm_service.RATE_LIMIT_MAX_ATTEMPTS

    async def test_a_budget_spent_waiting_on_rate_limits_says_so(self, monkeypatch):
        """Nothing failed at this layer, so "(1 attempt)" and advice about
        the request limit would both point the wrong way."""
        _deadline(monkeypatch, 0.05)

        class _RateLimited:
            model_name = "busy-model"

            async def request(self, *args):
                llm_service._notify_retry(1, "rate limited", 30, kind="rate_limit", max_attempts=6)
                llm_service._notify_retry(2, "rate limited", 30, kind="rate_limit", max_attempts=6)
                await asyncio.sleep(30)

        with pytest.raises(LLMCallDeadlineExceeded) as raised:
            await _wrap(_RateLimited()).request([], {"timeout": 120.0}, None)
        message = str(raised.value)
        assert raised.value.rate_limit_waits == 2
        assert "rate limited (HTTP 429) 2 times" in message
        assert "attempt" not in message and "120" not in message
        assert "waiting for it" in message

    async def test_a_call_that_just_never_answered_claims_nothing_more(self, monkeypatch):
        _deadline(monkeypatch, 0.05)
        with pytest.raises(LLMCallDeadlineExceeded) as raised:
            await _wrap(_NeverAnswers()).request([], {"timeout": 120.0}, None)
        assert str(raised.value) == (
            "The model (slow-model) did not return a response within 0.05 seconds. "
            "The provider may be overloaded or unreachable."
        )


class TestCallersThatTreatAnOutageAsHandled:
    """Before the budget, a call that timed out raised ModelAPIError, and
    several best-effort callers catch exactly that."""

    def _spent(self):
        return LLMCallDeadlineExceeded("m", 600.0, 3, 120.0, "Request timed out.", 1)

    def test_it_is_a_model_api_error_but_not_a_status_error(self):
        from pydantic_ai.exceptions import ModelHTTPError

        spent = self._spent()
        assert isinstance(spent, ModelAPIError) and not isinstance(spent, ModelHTTPError)
        assert spent.model_name == "m" and spent.message == str(spent)

    def test_it_survives_the_result_backend_and_pickling(self):
        import pickle

        spent = self._spent()
        for copy_ in (type(spent)(*spent.args), pickle.loads(pickle.dumps(spent))):
            assert str(copy_) == str(spent)
            assert copy_.rate_limit_waits == 1 and copy_.attempts == 3

    def test_being_a_model_api_error_does_not_make_it_transient(self):
        from app.tasks import TRANSIENT_EXCEPTIONS

        spent = self._spent()
        assert not task_is_transient(spent)
        assert not llm_service.is_transient_llm_error(spent)
        assert not isinstance(spent, TRANSIENT_EXCEPTIONS)
        try:
            raise ExtractionError(f"Extraction failed: {spent}") from spent
        except ExtractionError as wrapped:
            assert not task_is_transient(wrapped)
            assert llm_service.find_call_deadline(wrapped) is spent
        assert llm_service.find_call_deadline(ValueError("x")) is None

    def test_an_extraction_reports_the_model_service_unreachable(self):
        from app.services.extraction_errors import describe_extraction_failure

        spent = self._spent()
        try:
            raise ExtractionError(f"Extraction failed: {spent}") from spent
        except ExtractionError as wrapped:
            status, message = describe_extraction_failure(wrapped)
        assert status == 503 and "couldn't be reached" in message

    def test_the_extraction_engine_logs_it_as_an_outage_not_a_bug(self, caplog):
        import logging

        from app.services.extraction_engine import _log_llm_failure

        with caplog.at_level(logging.WARNING, logger="app.services.extraction_engine"):
            _log_llm_failure("LLM extraction failed", self._spent())
        assert [r.levelname for r in caplog.records] == ["WARNING"]

    def test_title_generation_goes_untitled_without_an_error(self, caplog):
        import logging

        from app.tasks.activity_tasks import generate_activity_description_task

        db = MagicMock()
        db.activity_event.find_one.side_effect = self._spent()
        with patch("app.tasks.activity_tasks._get_db", return_value=db), \
             caplog.at_level(logging.WARNING, logger="app.tasks.activity_tasks"):
            generate_activity_description_task(str(_fake_oid()), "conversation", [])
        assert [r.levelname for r in caplog.records] == ["WARNING"]

    def test_auto_classification_skips_the_document_without_retrying(self, caplog):
        """Three deliveries of a ten-minute budget is half an hour of a worker
        slot for a label nobody is waiting on."""
        import logging

        from app.tasks.classification_tasks import classify_document_task

        with patch("app.tasks.classification_tasks.run_task_async", side_effect=self._spent()), \
             patch.object(classify_document_task, "retry", side_effect=Retry()) as retry, \
             patch.object(classify_document_task.request, "retries", 0, create=True), \
             caplog.at_level(logging.WARNING, logger="app.tasks.classification_tasks"):
            classify_document_task("doc-uuid")   # first delivery: skipped, not raised
        retry.assert_not_called()
        assert [r.levelname for r in caplog.records] == ["WARNING"]
        assert "did not answer in time" in caplog.records[0].getMessage()

    def test_auto_classification_still_retries_a_connection_blip(self):
        from app.tasks.classification_tasks import classify_document_task

        blip = ModelAPIError(model_name="m", message="Connection error.")
        with patch("app.tasks.classification_tasks.run_task_async", side_effect=blip), \
             patch.object(classify_document_task, "retry", side_effect=Retry()) as retry, \
             patch.object(classify_document_task.request, "retries", 0, create=True), \
             pytest.raises(Retry):
            classify_document_task("doc-uuid")
        retry.assert_called_once()

    async def test_question_generation_makes_one_attempt_on_a_spent_budget(self, monkeypatch):
        """Its own three attempts would hold the request for half an hour."""
        from app.services import kb_question_generator as generator

        async def instant(_):
            return None

        monkeypatch.setattr(generator.asyncio, "sleep", instant)
        runs = {"spent": 0, "blip": 0}

        class _Agent:
            def __init__(self, key, error):
                self.key, self.error = key, error

            async def run(self, prompt):
                runs[self.key] += 1
                raise self.error

        helper = generator.KBQuestionGenerator._run_agent_with_retries
        owner = types.SimpleNamespace(
            _TRANSIENT=generator.KBQuestionGenerator._TRANSIENT,
            _MAX_LLM_ATTEMPTS=generator.KBQuestionGenerator._MAX_LLM_ATTEMPTS,
        )
        with pytest.raises(LLMCallDeadlineExceeded):
            await helper(owner, _Agent("spent", self._spent()), "p")
        with pytest.raises(ModelAPIError):
            await helper(owner, _Agent("blip", ModelAPIError(model_name="m", message="Connection error.")), "p")
        assert runs == {"spent": 1, "blip": 3}

    def test_the_test_query_task_is_not_redelivered_for_a_spent_budget(self):
        from app.tasks.kb_validation_tasks import generate_test_queries_task

        def run(error):
            with patch("app.tasks.kb_validation_tasks._run_async", side_effect=error), \
                 patch("app.tasks.kb_validation_tasks._generate_test_queries_async", new=MagicMock()), \
                 patch.object(generate_test_queries_task, "retry", side_effect=Retry()) as retry:
                try:
                    generate_test_queries_task("kb", "user")
                except Retry:
                    return "retried", retry
                except type(error):
                    return "raised", retry

        outcome, retry = run(self._spent())
        assert outcome == "raised"
        retry.assert_not_called()
        outcome, _ = run(ModelAPIError(model_name="m", message="Connection error."))
        assert outcome == "retried"

    def test_a_failed_generation_task_is_explained_whatever_the_backend_kept(self):
        """The result backend may hand back the original type, or a generic
        one carrying only the text; neither has to mention a timeout."""
        from app.routers.knowledge import _generation_failure_message

        spent = LLMCallDeadlineExceeded("m", 600.0, 1, 120.0, None, 4)   # time went to rate limits
        assert "timed out" not in str(spent).lower() and "timeout" not in str(spent).lower()
        for raw in (f"{type(spent).__name__}: {spent}", f"Exception: {spent}"):
            assert "briefly unreachable" in _generation_failure_message(raw)
        assert _generation_failure_message("ValueError: bad json") == "Question generation failed. Please try again."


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
        assert [t["label"] for t in last["tasks"]] == ["Task 1", "Task 2", "Task 3"]
        assert last["tasks_canceled"] == 0 and last["tasks_abandoned"] == 0
        assert all(t["status"] == "completed" and t["started_at"] and t["finished_at"] for t in last["tasks"])
        assert last["step_name"] == "Parallel Extraction"
        assert isinstance(last["started_at"], datetime)

    def test_a_task_is_labelled_by_its_name_and_never_by_its_prompt(self):
        """The status is read by share-link and library callers who cannot
        open the workflow; a prompt is the author's, not theirs."""
        named = _Task("You are extracting risk flags from a funding announcement.\nReturn JSON.")
        named.data["name"] = "extract-risk-flags"
        unnamed = _Task("Secret scoring rubric: weight budget at 40%")
        node, records = _step([named, unnamed])
        node.process({})
        first, second = records[-1]["tasks"]
        assert first["label"] == "extract-risk-flags"
        assert second["label"] == "Task 2"
        assert "rubric" not in str(records) and "risk flags from" not in str(records)

    def test_provider_error_text_on_a_task_is_capped(self):
        def noisy():
            llm_service._notify_retry(1, ModelAPIError(model_name="m", message="x" * 5000), 0.5)
            raise RuntimeError("y" * 5000)

        node, records = _step([_Task("one", action=noisy)])
        with pytest.raises(RuntimeError):
            node.process({})
        task = records[-1]["tasks"][0]
        assert len(task["last_retry_error"]) == 300
        assert len(task["error"]) == 300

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
        assert waiting["status"] == "canceled" and waiting["finished_at"] is not None
        assert records[-1]["tasks_canceled"] == 1 and records[-1]["tasks_pending"] == 0

    def test_a_task_dequeued_after_a_failure_does_not_run(self):
        """The failing worker thread takes its next task from the queue as
        soon as it returns, before the waiting thread can cancel the queue.
        With a publisher that does I/O that window was wide enough for one
        more task to start on every failure."""
        for _ in range(25):
            def fail_later():
                threading.Event().wait(0.005)
                raise RuntimeError("provider said no")

            siblings = [_Task(f"queued {n}") for n in range(3)]
            node, records = _step([_Task("fails", action=fail_later), *siblings], max_workers=1)
            collect = node.progress_publisher

            def slow_publisher(record, collect=collect):
                threading.Event().wait(0.002)   # a database write
                collect(record)

            node.progress_publisher = slow_publisher
            with pytest.raises(RuntimeError, match="provider said no"):
                node.process({})
            assert [task.ran for task in siblings] == [False, False, False]
            assert [t["status"] for t in records[-1]["tasks"]] == ["failed", "canceled", "canceled", "canceled"]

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

    def test_the_time_limit_landing_on_a_progress_write_is_not_swallowed(self):
        """The limit is an Exception. Logged as a failed progress write, the run
        would carry on until the hard limit killed the worker with no reason."""
        node, _ = _step([_Task("one")])
        calls = []

        def interrupted(record):
            calls.append(record)
            if len(calls) == 1:
                raise SoftTimeLimitExceeded()

        node.progress_publisher = interrupted
        with pytest.raises(SoftTimeLimitExceeded):
            node.process({})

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

    def test_reaching_the_time_limit_cancels_the_tasks_not_yet_started(self):
        release = threading.Event()
        queued = _Task("queued")
        node, records = _step([_Task("stuck", action=lambda: release.wait(20)), queued], max_workers=1)
        try:
            with patch("concurrent.futures.wait", side_effect=SoftTimeLimitExceeded()), \
                 pytest.raises(SoftTimeLimitExceeded):
                node.process({})
            assert records[-1]["tasks"][1]["status"] == "canceled"
        finally:
            release.set()
        assert queued.ran is False


class TestClosingARecord:
    def _record(self, *statuses):
        record = {"step_name": "S", "tasks": [{"index": i, "status": s, "finished_at": None} for i, s in enumerate(statuses)]}
        return record

    def test_tasks_left_open_get_a_terminal_status(self):
        from app.services.workflow_engine import close_step_progress

        closed = close_step_progress(self._record("completed", "failed", "running", "pending"))
        assert [t["status"] for t in closed["tasks"]] == ["completed", "failed", "abandoned", "canceled"]
        assert closed["tasks_abandoned"] == 1 and closed["tasks_canceled"] == 1
        assert closed["tasks_running"] == 0 and closed["tasks_pending"] == 0
        assert closed["tasks"][2]["finished_at"] is not None and closed["tasks"][0]["finished_at"] is None

    def test_a_finished_record_and_a_missing_one_are_left_alone(self):
        from app.services.workflow_engine import close_step_progress

        assert close_step_progress(self._record("completed", "failed")) is None
        assert close_step_progress(None) is None
        assert close_step_progress({"tasks": "garbled"}) is None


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

    def test_a_spent_budget_inside_an_extraction_fails_the_step_by_name_too(self):
        """The extraction engine wraps what its model call raised."""
        def stalled():
            try:
                raise LLMCallDeadlineExceeded("m", 600.0, 2, 120.0, "Request timed out.")
            except LLMCallDeadlineExceeded as spent:
                raise ExtractionError(f"Extraction failed: {spent}") from spent

        with pytest.raises(WorkflowStepError) as raised:
            self._engine(_Task("extract", action=stalled)).execute()
        assert str(raised.value).startswith("Consolidation step failed: Extraction failed: The model (m) did not return")

    def test_any_other_error_from_a_step_is_raised_unchanged(self):
        def broken():
            raise ExtractionError("Model returned unparseable output")

        with pytest.raises(ExtractionError):
            self._engine(_Task("extract", action=broken)).execute()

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

    def test_a_failed_run_does_not_leave_tasks_reading_running(self):
        db = _db(
            current_step_name="Parallel Extraction",
            step_progress={"step_name": "Parallel Extraction", "tasks": [
                {"index": 0, "status": "completed"}, {"index": 1, "status": "running"}, {"index": 2, "status": "pending"},
            ]},
        )
        _run_execute(db, SoftTimeLimitExceeded())
        closed = [s["step_progress"] for s in _sets(db) if isinstance(s.get("step_progress"), dict)]
        assert [t["status"] for t in closed[-1]["tasks"]] == ["completed", "abandoned", "canceled"]

    def test_what_a_step_reports_is_not_written_to_a_run_that_has_ended(self):
        """A task still mid-call after the run was failed or canceled must not
        rewrite its step detail or task list, or look like a sign of life."""
        from app.tasks.workflow_tasks import _make_progress_updater

        db = MagicMock()
        update = _make_progress_updater(db, str(_fake_oid()))
        update({"step_progress": {"tasks": []}})
        update({"current_step_name": "S", "current_step_detail": "late", "current_step_preview": None})
        update({"steps_output.S": {"output": "x"}, "num_steps_completed": 1})
        reports, detail, output = [c[0][0] for c in db.workflow_result.update_one.call_args_list]
        for match in (reports, detail):
            assert set(match["status"]["$nin"]) == {"completed", "error", "failed", "canceled"}
        assert "status" not in output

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


class TestCancelClosesTheCurrentTaskList:
    async def test_it_closes_what_the_run_holds_after_the_flip_not_the_copy_loaded_before(self):
        """The caller's copy can be seconds old (a batch loads every run
        first). Closing that left tasks "running" on a canceled run, marked a
        task that had since completed "abandoned", or put an earlier step's
        list back over the current one."""
        from app.services import workflow_service

        stale = {"step_name": "Parallel Extraction", "tasks": [{"index": 0, "status": "running"}]}
        current = {"step_name": "Consolidation", "tasks": [
            {"index": 0, "status": "completed"}, {"index": 1, "status": "running"}, {"index": 2, "status": "pending"},
        ]}
        result = types.SimpleNamespace(
            id=_fake_oid(), session_id="s1", status="running", error=None,
            step_progress=stale, celery_task_id=None,
        )
        collection = MagicMock()
        collection.update_one = AsyncMock(return_value=types.SimpleNamespace(matched_count=1))
        collection.find_one = AsyncMock(return_value={"step_progress": current})
        with patch.object(workflow_service, "WorkflowResult") as results, \
             patch("app.models.activity.ActivityEvent.find_one", new=AsyncMock(return_value=None)):
            results.get_motor_collection.return_value = collection
            await workflow_service._cancel_result(result)

        flip, close = collection.update_one.await_args_list[:2]
        assert flip.args[1]["$set"]["status"] == "canceled"
        collection.find_one.assert_awaited_once_with({"_id": result.id}, {"step_progress": 1})
        written = close.args[1]["$set"]["step_progress"]
        assert written["step_name"] == "Consolidation"
        assert [t["status"] for t in written["tasks"]] == ["completed", "abandoned", "canceled"]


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
