"""Every path that reads a spreadsheet in parts actually reads it in parts,
and missing-value words do not stand against a real value (#1280).

The model is mocked throughout: no request leaves the process.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bson import ObjectId

from app.services.extraction_engine import (
    ExtractionEngine,
    ExtractionStopped,
    SpreadsheetNeedsLongerRun,
    SpreadsheetTooLargeError,
)
from tests.test_extraction_spreadsheet_parts import MODEL, ONE_PASS, RowModel, ledger, run, structured, sys_config

SHEET_META = {"uuid": "s1", "title": "ledger.xlsx", "text_markers": [], "extension": "xlsx"}


class TestAPinnedSpreadsheetInAWorkflow:
    """An Extraction task with ``input_source: select_document`` reads its one
    document through ``full_text``. The pre-flight lets such a spreadsheet
    through, so the engine must read it in parts."""

    def process(self, data, inputs, model):
        from app.services.workflow_engine import ExtractionNode

        node = ExtractionNode({"searchphrases": ["Vendor", "Amount"], "model": MODEL["name"], **data})
        node._sys_cfg = sys_config()
        with patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            return node.process(inputs)

    def test_a_pinned_spreadsheet_too_large_for_the_model_is_read_in_parts(self):
        model = RowModel()

        out = self.process(
            {"input_source": "select_document", "selected_doc_text": ledger(3000), "selected_doc_meta": SHEET_META},
            {"step_name": "Document", "output": []}, model,
        )

        assert len(out["output"]) == 3000
        assert len(model.prompts) > 1
        assert out["warning"].startswith("ledger.xlsx: this spreadsheet is too large for gpt-4o-small")

    def test_a_previous_steps_text_is_sent_whole_as_before(self):
        """A step input is a previous step's output, not a spreadsheet: it is
        never cut, whatever it looks like."""
        model = RowModel()
        text = ledger(40)

        out = self.process({"input_source": "step_input"}, {"step_name": "Summarise", "output": text}, model)

        assert len(model.prompts) == 1
        assert model.prompts[0].endswith(f"Text:\n{text}")
        assert "warning" not in out

    def test_one_full_text_for_several_documents_is_not_cut_by_rows(self):
        model = RowModel()
        metas = [SHEET_META, {**SHEET_META, "uuid": "s2"}]
        with patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            engine = ExtractionEngine(system_config_doc=sys_config())
            engine.extract(["Vendor", "Amount"], full_text=ledger(40), model=MODEL["name"], doc_metadata=metas)

        assert len(model.prompts) == 1
        assert engine.spreadsheet_reads == []


class TestPreflightWithOutputCaps:
    """#1319's per-reader output caps and the Extraction-only exemption."""

    SYS = {"available_models": [{"name": "qwen3.8", "context_window": 131072}]}
    SHEET = {"uuid": "s1", "title": "ledger.xlsx", "token_count": 900_000, "extension": "xlsx"}
    SMALL_SHEET = {"uuid": "s1", "title": "ledger.xlsx", "token_count": 75_000, "extension": "xlsx"}
    TRIGGER = {"name": "Document", "data": {"doc_uuids": ["s1"]}}

    def check(self, steps, docs):
        from app.tasks.workflow_tasks import context_overflow_failure

        db = MagicMock()
        db.smart_document.find.return_value = docs
        return context_overflow_failure(db, steps, "qwen3.8", self.SYS)

    def test_a_capped_extraction_reader_still_reads_an_oversized_spreadsheet_in_parts(self):
        step = {"name": "Pull", "data": {}, "tasks": [{"name": "Extraction", "data": {"max_output_tokens": 64_000}}]}
        assert self.check([self.TRIGGER, step], [self.SHEET]) is None

    def test_a_capped_prompt_reader_of_a_spreadsheet_is_held_to_its_cap(self):
        """75,000 tokens fit the model's own reserve but not a 64,000 cap."""
        uncapped = {"name": "Ask", "data": {}, "tasks": [{"name": "Prompt", "data": {"prompt": "x"}}]}
        assert self.check([self.TRIGGER, uncapped], [self.SMALL_SHEET]) is None

        capped = {"name": "Ask", "data": {}, "tasks": [
            {"name": "Prompt", "data": {"prompt": "x", "max_output_tokens": 64_000}},
        ]}
        message, payload = self.check([self.TRIGGER, capped], [self.SMALL_SHEET])
        assert message.startswith("ledger.xlsx is a spreadsheet too large")
        assert "a task of another kind" in message
        assert payload["input_budget"] == 131_072 - 64_000 - 1_024

    def test_a_pinned_spreadsheet_on_a_prompt_task_is_still_refused(self):
        step = {"name": "Ask", "data": {}, "tasks": [
            {"name": "Prompt", "data": {"prompt": "x", "selected_document_uuid": "s1", "input_source": "select_document"}},
        ]}
        message, _payload = self.check([{"name": "Document", "data": {"doc_uuids": []}}, step], [self.SHEET])
        assert message.startswith("ledger.xlsx is a spreadsheet too large")


class TestMissingValueWords:
    """A part that says "N/A" or "Not found" for a field found elsewhere has
    found nothing: the found value stands (#1280)."""

    PLAN_ROWS = 600

    def answers(self, per_part):
        """A model that gives part *i* the entities ``per_part[i]`` (and
        nothing to parts past the list)."""
        import re

        model = RowModel()

        def run_sync(prompt, model_settings=None):
            # Parts run two at a time, so the part is read from its note.
            model.prompts.append(prompt)
            i = int(re.search(r"this is part ([\d,]+) of", prompt).group(1).replace(",", "")) - 1
            return structured(per_part[i] if i < len(per_part) else [])

        model.run_sync = run_sync  # type: ignore[method-assign]
        return model

    def test_not_found_and_na_in_other_parts_leave_the_value_found(self):
        model = self.answers([[{"PI": "Dr. X"}], [{"PI": "Not found"}], [{"PI": "N/A"}], [{"PI": "  "}]])
        engine, result = run(
            ledger(self.PLAN_ROWS), model, doc_metadata=[SHEET_META], keys=("PI",),
            extraction_config={**ONE_PASS},
        )

        assert result == [{"PI": "Dr. X"}]
        assert engine.spreadsheet_reads[0]["conflicts"] == []

    def test_an_entity_of_missing_value_words_does_not_make_a_part_look_like_a_row(self):
        """Two entities in a part, one of them only "N/A": still one result
        for the file, not a list of rows."""
        model = self.answers([[{"PI": "Dr. X"}, {"PI": "N/A"}], [{"PI": "none"}]])
        engine, result = run(ledger(self.PLAN_ROWS), model, doc_metadata=[SHEET_META], keys=("PI",))

        assert result == [{"PI": "Dr. X"}]
        assert engine.spreadsheet_reads[0]["shape"] == "single"

    def test_real_values_that_differ_are_still_a_conflict(self):
        model = self.answers([[{"PI": "Dr. X"}], [{"PI": "Dr. Y"}], [{"PI": "N/A"}]])
        engine, result = run(ledger(self.PLAN_ROWS), model, doc_metadata=[SHEET_META], keys=("PI",))

        assert result == [{"PI": None}]
        [conflict] = engine.spreadsheet_reads[0]["conflicts"]
        assert [f["value"] for f in conflict["found"]] == ["Dr. X", "Dr. Y"]

    def test_false_and_zero_are_values(self):
        model = self.answers([[{"Flag": False, "Total": 0}], [{"Flag": None, "Total": "N/A"}]])
        _engine, result = run(ledger(self.PLAN_ROWS), model, doc_metadata=[SHEET_META], keys=("Flag", "Total"))

        assert result == [{"Flag": False, "Total": 0}]

    def test_the_rows_notice_does_not_say_every_part_returned_several(self):
        model = self.answers([[{"PI": "A"}, {"PI": "B"}], [{"PI": "C"}]])
        engine, result = run(ledger(self.PLAN_ROWS), model, doc_metadata=[SHEET_META], keys=("PI",))

        assert [r["PI"] for r in result] == ["A", "B", "C"]
        text = engine.spreadsheet_reads[0]["text"]
        assert "A part returned more than one result" in text
        assert "several results each" not in text


class TestImageMode:
    """With images on, a spreadsheet falls back to its text. It is planned
    with the rest, before any document is sent."""

    CFG = {**ONE_PASS, "use_images": True}

    def extract(self, model, texts, paths, metas, *, budget=None, stop=None):
        with patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"), \
                patch.object(ExtractionEngine, "_model_is_multimodal", return_value=True), \
                patch.object(ExtractionEngine, "_model_supports_pdf", return_value=True), \
                patch.object(ExtractionEngine, "_load_file_content",
                             side_effect=lambda path, _pdf: [MagicMock()] if path.endswith(".pdf") else None):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            engine = ExtractionEngine(system_config_doc=sys_config(self.CFG))
            engine.spreadsheet_call_budget = budget
            engine.stop_event = stop
            return engine, engine.extract(
                ["Vendor", "Amount"], doc_texts=texts, doc_file_paths=paths, model=MODEL["name"], doc_metadata=metas,
            )

    METAS = [{"uuid": "p1", "title": "award.pdf", "text_markers": [], "extension": "pdf"}, SHEET_META]

    def test_a_spreadsheet_over_the_limit_fails_before_the_pdf_ahead_of_it_is_sent(self, monkeypatch):
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_SHEET", "2")
        model = RowModel()

        with pytest.raises(SpreadsheetTooLargeError):
            self.extract(model, ["Award letter.", ledger(3000)], ["/x/award.pdf", "/x/ledger.xlsx"], self.METAS)

        assert model.prompts == []

    def test_the_callers_budget_covers_the_spreadsheets_before_any_call(self):
        model = RowModel()

        with pytest.raises(SpreadsheetNeedsLongerRun):
            self.extract(model, ["Award letter.", ledger(3000)], ["/x/award.pdf", "/x/ledger.xlsx"], self.METAS, budget=8)

        assert model.prompts == []

    def test_the_spreadsheet_is_read_in_parts_after_the_pdf(self):
        model = RowModel()

        engine, result = self.extract(model, ["Award letter.", ledger(600)], ["/x/award.pdf", "/x/ledger.xlsx"], self.METAS)

        assert engine.spreadsheet_reads and engine.spreadsheet_reads[0]["document_uuid"] == "s1"
        assert engine.result_doc_indices[-1] == 1

    def test_a_stopped_run_sends_no_document(self):
        import threading

        stop = threading.Event()
        stop.set()
        model = RowModel()

        with pytest.raises(ExtractionStopped):
            self.extract(model, ["Award letter.", "x"], ["/x/award.pdf", "/x/b.pdf"], [self.METAS[0], self.METAS[0]], stop=stop)

        assert model.prompts == []


class TestCombinedContextHasNoPerDocumentSource:
    @pytest.mark.asyncio
    async def test_results_of_a_combined_run_name_no_document(self):
        from tests.test_extraction_spreadsheet_contract import TestTheServiceRun, _doc

        docs = [_doc("a", "a.pdf", "pdf", "Award letter A."), _doc("b", "b.pdf", "pdf", "Award letter B.")]

        class Model(RowModel):
            def run_sync(self, prompt, model_settings=None):
                self.prompts.append(prompt)
                return structured([{"Vendor": "DOE", "Amount": None}])

        result_documents: list = []
        result, _extract = await TestTheServiceRun().run_sync(
            Model(), docs, keys=("Vendor", "Amount"), combined_context=True, result_documents=result_documents,
        )

        assert len(result) == 1
        assert result_documents == [None]


TOO_LARGE = SpreadsheetTooLargeError(
    "ledger.xlsx is too large to read with gpt-4o-small: sheet “Ledger” has 240,001 rows, which would take 150 "
    "parts and up to 300 model calls, and the limit is 60 calls for one sheet. " + "x" * 400
)


class TestTheExternalApis:
    """``/api/extractions/run-integrated`` and the management API: which
    document each result came from, and a spreadsheet too large is a 422 with
    the whole message, not a 500."""

    @staticmethod
    def _activity():
        activity = MagicMock()
        activity.id = ObjectId()
        service = MagicMock()
        service.activity_start = AsyncMock(return_value=activity)
        service.activity_finish = AsyncMock()
        service.activity_update = AsyncMock()
        return service

    async def _integrated(self, client, run_sync):
        from tests.test_extractions_api_ephemeral import API_KEY, _make_api_user, _mock_smart_document_class

        smart_doc, _created = _mock_smart_document_class()
        svc = MagicMock()
        svc.run_extraction_sync = AsyncMock(side_effect=run_sync)
        with patch("app.dependencies.User") as MockUser, \
                patch("app.models.document.SmartDocument", smart_doc), \
                patch("app.routers.extractions._get_search_set_or_404", new_callable=AsyncMock, return_value=MagicMock(title="Set")), \
                patch("app.routers.extractions._authorize_documents", new_callable=AsyncMock, side_effect=lambda uuids, _u: list(uuids)), \
                patch("app.routers.extractions.activity_service", self._activity()), \
                patch("app.routers.extractions.svc", svc), \
                patch("app.routers.extractions._cleanup_ephemeral_docs", new_callable=AsyncMock):
            MockUser.find_one = AsyncMock(return_value=_make_api_user())
            return await client.post(
                "/api/extractions/run-integrated", headers={"x-api-key": API_KEY},
                data={"search_set_uuid": "ss-1", "document_uuids": "s1,p1"},
            )

    async def _mgmt(self, client, run_sync):
        from tests.test_mgmt_api import _make_key

        key = _make_key(scopes=["extractions:run"])
        key.created_by = "admin-user"
        actor = MagicMock(user_id="admin-user", is_demo_user=False, demo_status=None, current_team=None)
        with patch("app.dependencies.ApiKey") as MockKey, \
                patch("app.dependencies.audit_service.log_event", new_callable=AsyncMock), \
                patch("app.routers.mgmt.User") as MockUser, \
                patch("app.services.access_control.get_authorized_search_set", new_callable=AsyncMock,
                      return_value=MagicMock(uuid="ss-1", title="Set")), \
                patch("app.services.activity_service.activity_start", new_callable=AsyncMock,
                      return_value=MagicMock(id=ObjectId())), \
                patch("app.services.activity_service.activity_finish", new_callable=AsyncMock), \
                patch("app.services.activity_service.activity_update", new_callable=AsyncMock), \
                patch("app.services.search_set_service.run_extraction_sync", new_callable=AsyncMock, side_effect=run_sync):
            MockKey.find_one = AsyncMock(return_value=key)
            MockUser.find_one = AsyncMock(return_value=actor)
            return await client.post(
                "/api/mgmt/v1/extractions/run", headers={"X-API-Key": "vk_live_x"},
                json={"search_set_uuid": "ss-1", "document_uuids": ["s1", "p1"]},
            )

    @staticmethod
    async def _three_results(**kwargs):
        kwargs["result_documents"].extend(["s1", "s1", "p1"])
        return [{"Vendor": "A"}, {"Vendor": "B"}, {"Vendor": "DOE"}]

    @staticmethod
    async def _too_large(**kwargs):
        raise TOO_LARGE

    @pytest.mark.asyncio
    async def test_run_integrated_says_which_document_each_result_came_from(self):
        from tests.test_extractions_api_ephemeral import client as _client  # noqa: F401

        async for client in _client.__wrapped__():
            resp = await self._integrated(client, self._three_results)
        assert resp.status_code == 200, resp.text
        assert resp.json()["result_documents"] == ["s1", "s1", "p1"]

    @pytest.mark.asyncio
    async def test_run_integrated_answers_422_with_the_whole_message(self):
        from tests.test_extractions_api_ephemeral import client as _client  # noqa: F401

        async for client in _client.__wrapped__():
            resp = await self._integrated(client, self._too_large)
        assert resp.status_code == 422
        assert resp.json()["detail"] == str(TOO_LARGE)

    @pytest.mark.asyncio
    async def test_the_management_api_says_which_document_each_result_came_from(self):
        from tests.test_mgmt_api import client as _client  # noqa: F401

        async for client in _client.__wrapped__():
            resp = await self._mgmt(client, self._three_results)
        assert resp.status_code == 200, resp.text
        assert resp.json()["result_documents"] == ["s1", "s1", "p1"]

    @pytest.mark.asyncio
    async def test_the_management_api_answers_422_with_the_whole_message(self):
        from tests.test_mgmt_api import client as _client  # noqa: F401

        async for client in _client.__wrapped__():
            resp = await self._mgmt(client, self._too_large)
        assert resp.status_code == 422
        assert resp.json()["detail"] == str(TOO_LARGE)
