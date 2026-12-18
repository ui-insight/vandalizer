"""What a caller gets back from a spreadsheet read in parts (#1280).

The engine puts the parts' results together so that no caller has to know a
document was read in parts: one result for a schema that describes the
document, the rows' results for one that lists them, and never a value
replaced by another part's empty or a guess where the parts disagree.

The model is mocked throughout: no request leaves the process.
"""

import re
import threading
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.context_budget import count_raw_tokens, count_tokens, input_budget
from app.services.extraction_engine import (
    SOURCE_KEY,
    ExtractionEngine,
    ExtractionStopped,
    SpreadsheetNeedsLongerRun,
    SpreadsheetTooLargeError,
)
from tests.test_extraction_spreadsheet_parts import (
    MODEL,
    ONE_PASS,
    ROW,
    RowModel,
    ledger,
    meta,
    run,
    structured,
    sys_config,
)

KEYS = ("Sponsor", "Award Total", "Largest Vendor")


class Scripted(RowModel):
    """Answers each part with what ``answer(prompt, first data row id)`` returns."""

    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def run_sync(self, prompt, model_settings=None):
        self.prompts.append(prompt)
        first = ROW.search(prompt)
        entities = self.answer(prompt, int(first.group(1)) if first else 0)
        return structured(entities)


class TestOneResultForTheDocument:
    def test_a_value_found_in_one_part_is_the_value_and_later_empties_do_not_erase_it(self):
        def answer(prompt, first):
            return [{
                "Sponsor": "NSF" if "| 1 | Vendor 1 |" in prompt else None,
                "Award Total": "8100.00" if "| 600 | Vendor 600 |" in prompt else None,
                "Largest Vendor": None,
            }]

        model = Scripted(answer)
        engine, result = run(ledger(600), model, doc_metadata=meta(), keys=KEYS)

        assert len(model.prompts) > 2
        # One result, with the first part's value and the last part's value,
        # though every other part returned null for both.
        assert result == [{"Sponsor": "NSF", "Award Total": "8100.00", "Largest Vendor": None}]
        read = engine.spreadsheet_reads[0]
        assert read["shape"] == "single"
        assert read["conflicts"] == [] and read["conflict_fields"] == []
        assert "Each field's value is the one found in the part that held it" in read["text"]

    def test_the_same_value_from_several_parts_is_one_value(self):
        # Read from the header every part repeats, with formatting that differs.
        def answer(prompt, first):
            return [{"Sponsor": "NSF", "Award Total": "1,000.00" if first < 300 else "1000", "Largest Vendor": None}]

        engine, result = run(ledger(600), Scripted(answer), doc_metadata=meta(), keys=KEYS)

        assert result == [{"Sponsor": "NSF", "Award Total": "1,000.00", "Largest Vendor": None}]
        assert engine.spreadsheet_reads[0]["conflicts"] == []

    def test_parts_that_disagree_leave_the_field_empty_and_say_what_each_found(self):
        def answer(prompt, first):
            return [{"Sponsor": "NSF", "Award Total": None, "Largest Vendor": f"Vendor {first}"}]

        model = Scripted(answer)
        engine, result = run(ledger(600), model, doc_metadata=meta(), keys=KEYS)

        # Not the first part's value, not the last part's: none.
        assert result == [{"Sponsor": "NSF", "Award Total": None, "Largest Vendor": None}]
        read = engine.spreadsheet_reads[0]
        assert read["conflict_fields"] == ["Largest Vendor"]
        [conflict] = read["conflicts"]
        assert len(conflict["found"]) == len(model.prompts)
        assert conflict["found"][0]["value"] == "Vendor 1"
        assert conflict["found"][0]["where"].startswith("sheet “Ledger” rows 1–")
        text = read["text"]
        assert "The parts gave different values for 1 field, which is left empty" in text
        assert "“Largest Vendor” (“Vendor 1” in sheet “Ledger” rows 1–" in text

    def test_a_conflicted_field_keeps_no_source_and_an_agreed_one_keeps_its_own(self):
        text = ledger(600)

        class Sourced(RowModel):
            def run_sync(self, prompt, model_settings=None):
                self.prompts.append(prompt)
                row = ROW.search(prompt)
                return structured(
                    [{"Sponsor": "Vendor 1" if "| 1 | Vendor 1 |" in prompt else None, "Largest Vendor": row.group(2)}],
                    [{"Sponsor": "| 1 | Vendor 1 | 13.50 |", "Largest Vendor": row.group(0)}],
                )

        _engine, result = run(
            text, Sourced(), doc_metadata=meta(), capture_sources=True, keys=("Sponsor", "Largest Vendor"),
        )

        [entity] = result
        assert entity["Sponsor"] == "Vendor 1" and entity["Largest Vendor"] is None
        assert list(entity[SOURCE_KEY]) == ["Sponsor"]
        assert entity[SOURCE_KEY]["Sponsor"]["quote"] == "| 1 | Vendor 1 | 13.50 |"

    def test_a_field_no_part_returned_is_still_in_the_result(self):
        def answer(prompt, first):
            return [{"Sponsor": "NSF"}] if first == 1 else [{}]

        _engine, result = run(ledger(600), Scripted(answer), doc_metadata=meta(), keys=KEYS)

        assert result == [{"Sponsor": "NSF", "Award Total": None, "Largest Vendor": None}]


class TestRowResults:
    def test_a_part_that_returned_nothing_is_named_and_the_run_still_succeeds(self):
        text = ledger(600)

        class Quiet(RowModel):
            def run_sync(self, prompt, model_settings=None):
                if "| 300 | Vendor 300 |" in prompt:
                    self.prompts.append(prompt)
                    return structured([])
                return super().run_sync(prompt, model_settings)

        model = Quiet()
        engine, result = run(text, model, doc_metadata=meta())

        [quiet] = [p for p in model.prompts if "| 300 | Vendor 300 |" in p]
        missing = len(ROW.findall(quiet))
        assert len(result) == 600 - missing
        read = engine.spreadsheet_reads[0]
        assert read["shape"] == "rows"
        [where] = read["silent_parts"]
        assert where.startswith("sheet “Ledger” rows ")
        assert f"No result came back for {where}, while other parts returned results" in read["text"]

    def test_rows_that_read_the_same_are_separate_results(self):
        def answer(prompt, first):
            return [{"Vendor": "Same", "Amount": "1"}, {"Vendor": "Same", "Amount": "1"}]

        model = Scripted(answer)
        engine, result = run(ledger(600), model, doc_metadata=meta())

        assert len(result) == 2 * len(model.prompts)
        assert engine.spreadsheet_reads[0]["conflicts"] == []


class TestWhichDocument:
    """Result i is not document i once a document can return several results
    or one merged from parts."""

    def both(self, model, keys):
        with patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            engine = ExtractionEngine(system_config_doc=sys_config())
            result = engine.extract(
                list(keys), doc_texts=[ledger(600), "Award letter. Sponsor: DOE."], model=MODEL["name"],
                doc_metadata=[
                    {"uuid": "sheet", "title": "ledger.xlsx", "text_markers": [], "extension": "xlsx"},
                    {"uuid": "pdf", "title": "award.pdf", "text_markers": [], "extension": "pdf"},
                ],
            )
        return engine, result

    def test_row_results_of_a_sheet_then_a_document(self):
        class Model(RowModel):
            def run_sync(self, prompt, model_settings=None):
                if "Award letter" in prompt:
                    self.prompts.append(prompt)
                    return structured([{"Vendor": "DOE", "Amount": None}])
                return super().run_sync(prompt, model_settings)

        engine, result = self.both(Model(), ("Vendor", "Amount"))

        assert len(result) == 601
        assert engine.result_doc_indices == [0] * 600 + [1]
        assert result[-1] == {"Vendor": "DOE", "Amount": None}

    def test_one_result_of_a_sheet_then_a_document(self):
        def answer(prompt, first):
            if "Award letter" in prompt:
                return [{"Sponsor": "DOE", "Award Total": None, "Largest Vendor": None}]
            return [{"Sponsor": "NSF" if first == 1 else None, "Award Total": None, "Largest Vendor": None}]

        model = Scripted(answer)
        engine, result = self.both(model, KEYS)

        assert len(model.prompts) > 3
        assert [r["Sponsor"] for r in result] == ["NSF", "DOE"]
        assert engine.result_doc_indices == [0, 1]

    def test_a_document_with_nothing_does_not_shift_the_next_one(self):
        def answer(prompt, first):
            if "Award letter" in prompt:
                return [{"Sponsor": "DOE", "Award Total": None, "Largest Vendor": None}]
            return [{"Sponsor": None, "Award Total": None, "Largest Vendor": None}]

        engine, result = self.both(Scripted(answer), KEYS)

        assert [r["Sponsor"] for r in result] == ["DOE"]
        assert engine.result_doc_indices == [1]


class TestWhetherItFits:
    LOCAL = {"name": "qwen-local", "context_window": 32000}

    def test_a_sheet_that_fits_by_its_own_tokens_is_sent_whole_though_the_padded_estimate_does_not(self):
        """What base did: a model with no tokenizer on disk has its estimate
        padded, and the padded number must not be what decides a sheet that
        has always gone through whole now gets cut up."""
        budget = input_budget(self.LOCAL["name"], self.LOCAL)
        rows = 100
        while count_tokens(ledger(rows + 100), self.LOCAL["name"], self.LOCAL) <= budget:
            rows += 100
        text = ledger(rows + 100)
        raw = count_raw_tokens(text, self.LOCAL["name"], self.LOCAL)
        if raw == count_tokens(text, self.LOCAL["name"], self.LOCAL):
            pytest.skip("this environment counts the model's tokens exactly; there is no padding to test")
        assert raw + 1500 < budget

        model = MagicMock()
        model.run_sync.return_value = structured([{"Vendor": "Vendor 1", "Amount": "13.50"}])
        with patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            engine = ExtractionEngine(system_config_doc={"available_models": [self.LOCAL], "extraction_config": ONE_PASS})
            engine.extract(["Vendor", "Amount"], doc_texts=[text], model=self.LOCAL["name"], doc_metadata=meta())

        assert model.run_sync.call_count == 1
        assert model.run_sync.call_args.args[0].endswith(f"Text:\n{text}")
        assert engine.spreadsheet_reads == []

    def test_a_field_list_that_fills_the_window_is_named_as_the_problem_not_a_row(self):
        fields = [f"Field number {i} with a long descriptive name about award terms and conditions" for i in range(400)]
        model = RowModel()

        with pytest.raises(SpreadsheetTooLargeError) as raised:
            run(ledger(20), model, doc_metadata=meta(), keys=fields)

        message = str(raised.value)
        assert model.prompts == []
        assert "the instructions and the list of 400 fields take about" in message
        assert "leaves no room for rows" in message
        assert "Use fewer or shorter fields" in message
        assert "Row 1" not in message

    def test_one_pass_counts_the_fields_once_and_two_pass_three_times(self):
        fields = [f"Field number {i} with a long descriptive name" for i in range(60)]
        text = ledger(600)
        engine = ExtractionEngine(system_config_doc=sys_config())

        def parts(cfg):
            plan = engine._plan_spreadsheet_parts(
                text, meta()[0], [fields], MODEL["name"], cfg, False, {},
            )
            return len(plan.parts)

        assert parts({"mode": "one_pass"}) < parts({"mode": "two_pass"})


class TestLimits:
    def workbook(self, sheets=12, rows=250):
        return "\n\n".join(ledger(rows, name=f"Sheet{i}") for i in range(1, sheets + 1))

    def test_a_workbook_of_sheets_each_under_the_sheet_limit_is_held_to_the_file_limit(self, monkeypatch):
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_SHEET", "60")
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_DOCUMENT", "5")
        model = RowModel()

        with pytest.raises(SpreadsheetTooLargeError) as raised:
            run(self.workbook(), model, doc_metadata=meta(title="book.xlsx"))

        message = str(raised.value)
        assert model.prompts == []
        assert "its 12 sheets hold" in message
        assert "the limit is 5 calls for one file" in message
        assert "An answer that fails is asked for again, which can add calls" in message
        assert "Nothing was read or extracted" in message

    def test_the_file_limit_defaults_to_120_and_zero_switches_it_off(self, monkeypatch):
        from app.config import Settings

        assert Settings().extraction_spreadsheet_max_calls_per_document == 120
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_DOCUMENT", "0")
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_SHEET", "0")
        model = RowModel()

        _engine, result = run(self.workbook(sheets=3), model, doc_metadata=meta())

        assert len(result) == 750

    def test_the_sheet_limit_message_says_retries_can_add_calls(self, monkeypatch):
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_SHEET", "2")

        with pytest.raises(SpreadsheetTooLargeError, match="asked for again, which can add calls"):
            run(ledger(600), RowModel(), doc_metadata=meta())


class TestACallerThatCannotWait:
    def engine_run(self, model, *, budget=None, stop=None):
        with patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            engine = ExtractionEngine(system_config_doc=sys_config())
            engine.spreadsheet_call_budget = budget
            engine.stop_event = stop
            return engine.extract(
                ["Vendor", "Amount"], doc_texts=[ledger(3000)], model=MODEL["name"], doc_metadata=meta(),
            )

    def test_a_read_that_needs_more_calls_than_the_caller_can_wait_for_is_not_started(self):
        model = RowModel()

        with pytest.raises(SpreadsheetNeedsLongerRun) as raised:
            self.engine_run(model, budget=8)

        assert model.prompts == []
        message = str(raised.value)
        assert "more than can finish here" in message
        assert "Run this extraction from the extraction's own page or in a workflow" in message
        assert isinstance(raised.value, SpreadsheetTooLargeError)

    def test_a_read_within_the_budget_runs(self):
        model = RowModel()
        with patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            engine = ExtractionEngine(system_config_doc=sys_config())
            engine.spreadsheet_call_budget = 8
            result = engine.extract(
                ["Vendor", "Amount"], doc_texts=[ledger(600)], model=MODEL["name"], doc_metadata=meta(),
            )

        assert len(result) == 600 and len(model.prompts) <= 8

    def test_the_budget_is_for_the_whole_run_not_each_spreadsheet(self):
        """Two sheets that each fit the budget but together do not: refused
        before the first is sent, not after it has spent its calls."""
        model = RowModel()
        metas = [
            {"uuid": "d1", "title": "a.xlsx", "text_markers": [], "extension": "xlsx"},
            {"uuid": "d2", "title": "b.xlsx", "text_markers": [], "extension": "xlsx"},
        ]
        with patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            engine = ExtractionEngine(system_config_doc=sys_config())
            plan = engine._plan_spreadsheet_parts(
                ledger(600), metas[0], [["Vendor", "Amount"]], MODEL["name"], ONE_PASS, False, {},
            )
            engine.spreadsheet_call_budget = len(plan.parts) + 1
            with pytest.raises(SpreadsheetNeedsLongerRun) as raised:
                engine.extract(
                    ["Vendor", "Amount"], doc_texts=[ledger(600), ledger(600)], model=MODEL["name"],
                    doc_metadata=metas,
                )

        assert model.prompts == []
        assert "a.xlsx and b.xlsx are too large" in str(raised.value)

    def test_a_later_spreadsheet_over_the_limit_fails_the_run_before_any_call(self, monkeypatch):
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_SHEET", "2")
        model = RowModel()
        metas = [
            {"uuid": "d0", "title": "award.pdf", "text_markers": [], "extension": "pdf"},
            {"uuid": "d1", "title": "ledger.xlsx", "text_markers": [], "extension": "xlsx"},
        ]
        with patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            engine = ExtractionEngine(system_config_doc=sys_config())
            with pytest.raises(SpreadsheetTooLargeError):
                engine.extract(
                    ["Vendor", "Amount"], doc_texts=["Award notice. Sponsor: NSF.", ledger(3000)],
                    model=MODEL["name"], doc_metadata=metas,
                )

        assert model.prompts == []

    def test_an_abandoned_run_makes_no_further_calls(self):
        stop = threading.Event()

        class StopsAfterTwo(RowModel):
            def run_sync(self, prompt, model_settings=None):
                result = super().run_sync(prompt, model_settings)
                if len(self.prompts) >= 2:
                    stop.set()
                return result

        model = StopsAfterTwo()

        with pytest.raises(ExtractionStopped):
            self.engine_run(model, stop=stop)

        # Two at a time: at most the pair in flight when the flag went up, and
        # one more that had already passed its check.
        assert len(model.prompts) <= 4

    def test_a_run_stopped_before_it_starts_makes_no_call(self):
        stop = threading.Event()
        stop.set()
        model = RowModel()

        with pytest.raises(ExtractionStopped):
            self.engine_run(model, stop=stop)

        assert model.prompts == []


class TestFailureDescription:
    def test_a_spreadsheet_too_large_is_the_users_to_fix_and_keeps_its_whole_message(self):
        from app.services.extraction_errors import describe_extraction_failure

        message = (
            "book.xlsx is too large to read with gpt-4o-small: sheet “Transactions for the fiscal year” has "
            "250,000 rows, which would take 812 parts and up to 1,624 model calls, and the limit is 60 calls for "
            "one sheet. An answer that fails is asked for again, which can add calls. Nothing was read or "
            "extracted. Remove the sheets, columns or rows the extraction does not need, split the file into "
            "smaller files, or choose a model with a larger context window."
        )
        assert len(message) > 300

        status, text = describe_extraction_failure(SpreadsheetTooLargeError(message))

        assert status == 422
        assert text == message
        assert "report" not in text.lower()

    def test_it_is_found_under_a_wrapping_error(self):
        from app.services.extraction_errors import describe_extraction_failure

        try:
            try:
                raise SpreadsheetNeedsLongerRun("too many parts for here")
            except SpreadsheetTooLargeError as inner:
                raise RuntimeError("extraction failed") from inner
        except RuntimeError as outer:
            assert describe_extraction_failure(outer) == (422, "too many parts for here")


def _doc(uuid, title, extension, text):
    doc = MagicMock()
    doc.uuid, doc.title, doc.extension, doc.raw_text = uuid, title, extension, text
    doc.path, doc.text_markers, doc.processing = "", [], False
    return doc


class TestTheServiceRun:
    """run_extraction_sync is what the editor, chat and the API call."""

    async def run_sync(self, model, docs, **kwargs):
        from app.services import search_set_service as svc

        processing = MagicMock()
        processing.count = AsyncMock(return_value=0)
        config = MagicMock()
        config.model_dump.return_value = sys_config()
        with ExitStack() as stack:
            enter = stack.enter_context
            enter(patch.object(svc, "get_extraction_keys", AsyncMock(return_value=list(kwargs.pop("keys")))))
            smart = enter(patch.object(svc, "SmartDocument"))
            smart.find.return_value = processing
            # Looked up one at a time, in the order the uuids were given.
            smart.find_one = AsyncMock(side_effect=list(docs))
            enter(patch.object(svc, "get_search_set", AsyncMock(return_value=None)))
            enter(patch.object(svc, "get_extraction_field_metadata", AsyncMock(return_value=[])))
            enter(patch.object(svc.SystemConfig, "get_config", AsyncMock(return_value=config)))
            enter(patch("app.services.document_service.ingestion_warnings", return_value=[]))
            enter(patch("app.services.document_service.is_extraction_low_quality", return_value=False))
            agent_cls = enter(patch("app.services.extraction_engine.Agent"))
            enter(patch("app.services.extraction_engine.get_agent_model"))
            extract = enter(patch.object(ExtractionEngine, "extract", autospec=True, side_effect=ExtractionEngine.extract))
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            result = await svc.run_extraction_sync(
                "ss-1", [doc.uuid for doc in docs], "user-1", model=MODEL["name"], **kwargs,
            )
        return result, extract

    @pytest.mark.asyncio
    async def test_it_tells_the_engine_which_texts_are_spreadsheets_and_passes_on_how_they_were_read(self):
        warnings: list[dict] = []
        result_documents: list = []
        docs = [_doc("sheet", "ledger.xlsx", "xlsx", ledger(600)), _doc("pdf", "award.pdf", "pdf", "Award letter.")]

        class Model(RowModel):
            def run_sync(self, prompt, model_settings=None):
                if "Award letter" in prompt:
                    self.prompts.append(prompt)
                    return structured([{"Vendor": "DOE", "Amount": None}])
                return super().run_sync(prompt, model_settings)

        model = Model()
        result, extract = await self.run_sync(
            model, docs, keys=("Vendor", "Amount"), document_warnings=warnings, result_documents=result_documents,
        )

        sent = extract.call_args.kwargs["doc_metadata"]
        assert [m["extension"] for m in sent] == ["xlsx", "pdf"]
        # The sheet was read in parts (it does not fit one request)...
        assert len(model.prompts) > 3
        assert len(result) == 601
        # ...the engine's account of that read reaches the caller's warnings...
        [warning] = warnings
        assert warning["document_uuid"] == "sheet"
        assert warning["codes"] == ["spreadsheet_read_in_parts"]
        assert re.search(r"it was read in \d+ parts", warning["text"])
        # ...and every result says which document it came from.
        assert result_documents == ["sheet"] * 600 + ["pdf"]

    @pytest.mark.asyncio
    async def test_conflicted_fields_are_named_on_the_warning(self):
        warnings: list[dict] = []
        result_documents: list = []
        docs = [_doc("sheet", "ledger.xlsx", "xlsx", ledger(600)), _doc("pdf", "award.pdf", "pdf", "Award letter.")]

        def answer(prompt, first):
            if "Award letter" in prompt:
                return [{"Sponsor": "DOE", "Largest Vendor": None}]
            return [{"Sponsor": "NSF", "Largest Vendor": f"Vendor {first}"}]

        result, _extract = await self.run_sync(
            Scripted(answer), docs, keys=("Sponsor", "Largest Vendor"),
            document_warnings=warnings, result_documents=result_documents,
        )

        assert result == [{"Sponsor": "NSF", "Largest Vendor": None}, {"Sponsor": "DOE", "Largest Vendor": None}]
        assert result_documents == ["sheet", "pdf"]
        assert warnings[0]["conflict_fields"] == ["Largest Vendor"]

    @pytest.mark.asyncio
    async def test_the_call_budget_and_stop_flag_reach_the_engine(self):
        docs = [_doc("sheet", "ledger.xlsx", "xlsx", ledger(3000))]
        model = RowModel()

        with pytest.raises(SpreadsheetNeedsLongerRun):
            await self.run_sync(model, docs, keys=("Vendor", "Amount"), spreadsheet_call_budget=8)
        assert model.prompts == []

        stop = threading.Event()
        stop.set()
        with pytest.raises(ExtractionStopped):
            await self.run_sync(model, docs, keys=("Vendor", "Amount"), stop_event=stop)
        assert model.prompts == []

