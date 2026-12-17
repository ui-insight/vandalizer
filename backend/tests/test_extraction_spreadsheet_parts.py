"""Extraction over a spreadsheet too large for the model (#1280).

Before: the engine sent the whole sheet in one request, the gateway refused
it, and the run failed; a workflow refused the run up front and advised a
Knowledge Base. Now a spreadsheet that does not fit is read in parts of whole
rows, and one that fits is sent exactly as it always was.

The model is mocked throughout: no request leaves the process.
"""

import re
from unittest.mock import MagicMock, patch

import pytest

from app.services.context_budget import count_tokens, input_budget
from app.services.extraction_engine import (
    SOURCE_KEY,
    ExtractionEngine,
    ExtractionError,
    SpreadsheetTooLargeError,
)

MODEL = {"name": "gpt-4o-small", "context_window": 8000}
ONE_PASS = {"mode": "one_pass", "one_pass": {"thinking": False, "structured": True}}
BUDGET = input_budget(MODEL["name"], MODEL)
ROW = re.compile(r"^\| (\d+) \| (Vendor \d+) \| ([\d.]+) \|$", re.M)


def sys_config(extraction_config=None):
    return {"available_models": [MODEL], "extraction_config": extraction_config or ONE_PASS}


def ledger(rows: int, name: str = "Ledger") -> str:
    lines = ["| ID | Vendor | Amount |", "| --- | --- | --- |"]
    lines += [f"| {i} | Vendor {i} | {i * 13.5:.2f} |" for i in range(1, rows + 1)]
    return f"## {name}\n" + "\n".join(lines)


def meta(extension="xlsx", title="ledger.xlsx"):
    return [{"uuid": "d1", "title": title, "text_markers": [], "extension": extension}]


def structured(entities, sources=None):
    result = MagicMock()
    result.output.entities = [MagicMock(model_dump=MagicMock(return_value=dict(e))) for e in entities]
    result.output.sources = [MagicMock(model_dump=MagicMock(return_value=dict(s))) for s in (sources or [])]
    result.usage.return_value = MagicMock(request_tokens=10, response_tokens=5)
    return result


class RowModel:
    """A model that reports one entity per data row it is shown, and refuses a
    request larger than its window the way a gateway does."""

    def __init__(self, fail_on_row: str | None = None, row: re.Pattern = ROW):
        self.prompts: list[str] = []
        self.fail_on_row = fail_on_row
        self.row = row

    def run_sync(self, prompt, model_settings=None):
        self.prompts.append(prompt)
        if count_tokens(prompt, MODEL["name"], MODEL) > BUDGET:
            raise RuntimeError("Error code: 400 - This model's maximum context length is 8000 tokens.")
        if self.fail_on_row and self.fail_on_row in prompt:
            raise RuntimeError("upstream connect error")
        rows = list(self.row.finditer(prompt))
        return structured(
            [{"Vendor": row.group(2), "Amount": row.group(3)} for row in rows],
            # The whole line the value sits on, copied as the model was shown it.
            [{"Vendor": row.group(0), "Amount": row.group(0)} for row in rows],
        )


def run(text, model, *, doc_metadata, extraction_config=None, capture_sources=False, keys=("Vendor", "Amount")):
    with patch("app.services.extraction_engine.Agent") as agent_cls, \
            patch("app.services.extraction_engine.get_agent_model"):
        agent_cls.return_value.run_sync.side_effect = model.run_sync
        engine = ExtractionEngine(system_config_doc=sys_config(extraction_config))
        result = engine.extract(
            list(keys), doc_texts=[text], model=MODEL["name"], doc_metadata=doc_metadata,
            capture_sources=capture_sources,
        )
    return engine, result


class TestSmallSheetIsUntouched:
    """A spreadsheet that fits takes the path it always took."""

    def test_the_prompt_is_the_whole_text_exactly_as_before(self):
        text = ledger(20)
        model = RowModel()

        engine, result = run(text, model, doc_metadata=meta())

        assert model.prompts == [f"Extract the following fields: Vendor, Amount\n\nText:\n{text}"]
        assert len(result) == 20
        assert engine.spreadsheet_reads == []

    def test_same_prompts_and_results_with_and_without_the_extension(self):
        text = ledger(20)
        with_ext, without_ext = RowModel(), RowModel()

        _engine, marked = run(text, with_ext, doc_metadata=meta(), capture_sources=True)
        _engine, plain = run(
            text, without_ext, capture_sources=True,
            doc_metadata=[{"uuid": "d1", "title": "ledger.xlsx", "text_markers": []}],
        )

        assert with_ext.prompts == without_ext.prompts
        assert marked == plain

    def test_two_pass_on_a_small_sheet_makes_the_same_two_calls(self):
        text = ledger(20)
        chat = MagicMock()
        chat.run_sync.return_value = MagicMock(
            output='{"Vendor": "Vendor 1", "Amount": "13.50"}',
            usage=MagicMock(return_value=MagicMock(request_tokens=1, response_tokens=1)),
        )
        model = RowModel()
        with patch("app.services.extraction_engine.create_chat_agent", return_value=chat), \
                patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            engine = ExtractionEngine(system_config_doc={"available_models": [MODEL]})
            engine.extract(["Vendor", "Amount"], doc_texts=[text], model=MODEL["name"], doc_metadata=meta())

        assert chat.run_sync.call_count == 1
        assert f"Text:\n{text}\n\n" in chat.run_sync.call_args.args[0]
        assert len(model.prompts) == 1
        assert model.prompts[0].endswith(f"Text:\n{text}")
        assert engine.spreadsheet_reads == []


class TestWithoutTheExtension:
    def test_a_text_not_marked_as_a_spreadsheet_is_still_sent_whole(self):
        """What every oversized sheet did before, and what a caller that does
        not say the text is a spreadsheet still gets: one request holding the
        whole sheet, which the gateway refuses."""
        text = ledger(600)
        model = RowModel()

        with pytest.raises(ExtractionError, match="maximum context length"):
            run(text, model, doc_metadata=[{"uuid": "d1", "title": "ledger.xlsx", "text_markers": []}])

        assert len(model.prompts) == 1
        assert len(ROW.findall(model.prompts[0])) == 600

    def test_a_pdf_with_tables_is_not_cut_by_rows(self):
        model = RowModel()

        with pytest.raises(ExtractionError, match="maximum context length"):
            run(ledger(600), model, doc_metadata=meta(extension="pdf", title="scan.pdf"))

        assert len(model.prompts) == 1


class TestOversizedSheet:
    def test_every_row_is_read_once_and_reported_in_order(self):
        text = ledger(600)
        model = RowModel()

        engine, result = run(text, model, doc_metadata=meta())

        assert len(model.prompts) > 1
        assert [(e["Vendor"], e["Amount"]) for e in result] == [
            (f"Vendor {i}", f"{i * 13.5:.2f}") for i in range(1, 601)
        ]

    def test_rows_at_the_boundaries_are_neither_dropped_nor_repeated(self):
        model = RowModel()

        _engine, result = run(ledger(600), model, doc_metadata=meta())

        per_part = [[int(i) for i, _v, _a in ROW.findall(prompt)] for prompt in model.prompts]
        per_part.sort(key=lambda ids: ids[0])
        for before, after in zip(per_part, per_part[1:]):
            assert after[0] == before[-1] + 1
        assert per_part[0][0] == 1 and per_part[-1][-1] == 600
        vendors = [e["Vendor"] for e in result]
        for ids in per_part:
            assert vendors.count(f"Vendor {ids[0]}") == 1
            assert vendors.count(f"Vendor {ids[-1]}") == 1

    def test_every_part_fits_the_model_and_carries_the_header_and_a_note(self):
        model = RowModel()

        run(ledger(600), model, doc_metadata=meta())

        for prompt in model.prompts:
            assert count_tokens(prompt, MODEL["name"], MODEL) <= BUDGET
            assert prompt.count("| ID | Vendor | Amount |") == 1
            assert "[Vandalizer note, not part of the file: this is part " in prompt
            assert "Do not total, count, average or compare rows across the sheet" in prompt

    def test_the_run_records_how_the_sheet_was_read(self):
        model = RowModel()

        engine, _result = run(ledger(600), model, doc_metadata=meta())

        [read] = engine.spreadsheet_reads
        assert read["document_uuid"] == "d1"
        assert read["parts"] == len(model.prompts)
        assert read["rows"] == 601
        assert read["sheets"] == [{"sheet": "Ledger", "rows": 601, "parts": len(model.prompts), "tables": 1}]
        assert read["shape"] == "rows"
        assert f"read in {len(model.prompts)} parts" in read["text"]
        assert "Every row that holds a value was read" in read["text"]
        assert "listed one after another in row order" in read["text"]

    def test_a_value_on_one_row_comes_back_as_one_result(self):
        text = ledger(600)

        class OneRow(RowModel):
            def run_sync(self, prompt, model_settings=None):
                self.prompts.append(prompt)
                found = "| 431 | Vendor 431 |" in prompt
                return structured([{"Vendor": "Vendor 431" if found else None, "Amount": None}])

        model = OneRow()
        _engine, result = run(text, model, doc_metadata=meta())

        assert len(model.prompts) > 1
        assert result == [{"Vendor": "Vendor 431", "Amount": None}]

    def test_nothing_found_in_any_part_is_an_empty_result(self):
        class Nothing(RowModel):
            def run_sync(self, prompt, model_settings=None):
                self.prompts.append(prompt)
                return structured([{"Vendor": None, "Amount": None}])

        engine, result = run(ledger(600), Nothing(), doc_metadata=meta())

        assert result == []
        assert engine.spreadsheet_reads[0]["parts"] > 1


class TestSources:
    def test_a_quoted_row_is_found_in_the_stored_text_for_rows_at_the_boundaries(self):
        text = ledger(600)
        model = RowModel()

        _engine, result = run(text, model, doc_metadata=meta(), capture_sources=True)

        firsts = {int(ROW.search(prompt).group(1)) for prompt in model.prompts}
        assert len(firsts) > 1
        for entity in result:
            source = entity[SOURCE_KEY]["Amount"]
            assert source["verified"] is True
            assert source["quote"] in text
            assert source["document_uuid"] == "d1"
        boundary = [e for e in result if int(e["Vendor"].split()[1]) in firsts]
        assert len(boundary) == len(firsts)
        assert all(e[SOURCE_KEY]["Vendor"]["support"] == "supported" for e in boundary)

    def test_a_quote_that_is_not_in_the_file_is_reported_as_not_found(self):
        class Paraphrase(RowModel):
            def run_sync(self, prompt, model_settings=None):
                self.prompts.append(prompt)
                return structured([{"Vendor": "Vendor 7", "Amount": None}], [{"Vendor": "the seventh vendor"}])

        _engine, result = run(ledger(600), Paraphrase(), doc_metadata=meta(), capture_sources=True)

        assert result and all(e[SOURCE_KEY]["Vendor"]["verified"] is False for e in result)


class TestCost:
    def test_a_sheet_that_needs_more_calls_than_the_limit_fails_before_any_call(self, monkeypatch):
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_SHEET", "2")
        model = RowModel()

        with pytest.raises(SpreadsheetTooLargeError) as raised:
            run(ledger(600), model, doc_metadata=meta())

        assert model.prompts == []
        message = str(raised.value)
        assert message.startswith("ledger.xlsx is too large to read with gpt-4o-small: sheet “Ledger” has 601 rows")
        assert "the limit is 2 calls for one sheet" in message
        assert "Nothing was read or extracted" in message

    def test_the_limit_counts_both_passes(self, monkeypatch):
        """Three parts are three calls one-pass and six two-pass."""
        model = RowModel()
        _engine, _result = run(ledger(600), model, doc_metadata=meta())
        parts = len(model.prompts)
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_SHEET", str(parts))

        run(ledger(600), RowModel(), doc_metadata=meta())  # one pass: allowed
        with pytest.raises(SpreadsheetTooLargeError, match=f"up to {parts * 2} model calls"):
            run(ledger(600), RowModel(), doc_metadata=meta(), extraction_config={"mode": "two_pass"})

    def test_the_limit_is_for_each_sheet(self, monkeypatch):
        workbook = ledger(500, "North") + "\n\n" + ledger(500, "South")
        engine, _result = run(workbook, RowModel(), doc_metadata=meta())
        most = max(sheet["parts"] for sheet in engine.spreadsheet_reads[0]["sheets"])
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_SHEET", str(most))
        model = RowModel()

        _engine, result = run(workbook, model, doc_metadata=meta())

        assert len(result) == 1000
        assert len(model.prompts) > most

    def test_every_part_is_metered_to_the_run(self):
        """The parts run on pool threads; the run's metering scope has to
        reach them, or their tokens are recorded as unattributed."""
        from app.services.metering import current_scope, metered

        seen = []

        class Scoped(RowModel):
            def run_sync(self, prompt, model_settings=None):
                seen.append(current_scope())
                return super().run_sync(prompt, model_settings)

        with patch("app.services.metering.flush_sync"), metered("extraction") as scope:
            run(ledger(600), Scoped(), doc_metadata=meta())

        assert len(seen) > 1
        assert all(found is scope for found in seen)

    def test_zero_switches_the_limit_off(self, monkeypatch):
        monkeypatch.setenv("EXTRACTION_SPREADSHEET_MAX_CALLS_PER_SHEET", "0")

        _engine, result = run(ledger(600), RowModel(), doc_metadata=meta())

        assert len(result) == 600

    def test_parts_are_read_two_at_a_time_at_most(self):
        import threading

        lock = threading.Lock()
        state = {"now": 0, "most": 0}
        gate = threading.Event()

        class Slow(RowModel):
            def run_sync(self, prompt, model_settings=None):
                with lock:
                    state["now"] += 1
                    state["most"] = max(state["most"], state["now"])
                gate.wait(0.05)
                try:
                    return super().run_sync(prompt, model_settings)
                finally:
                    with lock:
                        state["now"] -= 1

        model = Slow()
        run(ledger(1200), model, doc_metadata=meta())

        assert len(model.prompts) > 3
        assert state["most"] <= 2


class TestFailure:
    def test_a_failed_part_fails_the_document_and_names_the_rows(self):
        model = RowModel(fail_on_row="| 590 | Vendor 590 |")

        with pytest.raises(ExtractionError) as raised:
            run(ledger(600), model, doc_metadata=meta())

        message = str(raised.value)
        assert "ledger.xlsx was being read in" in message
        assert "sheet “Ledger” rows " in message
        assert "nothing from it is reported" in message
        assert "upstream connect error" in message

    def test_a_row_too_large_for_the_model_is_an_error_before_any_call(self):
        wide = "| ID | Vendor | Amount |\n| --- | --- | --- |\n| 1 | " + "word " * 9000 + "| 5 |"
        model = RowModel()

        with pytest.raises(SpreadsheetTooLargeError, match="Row 2 of sheet “Wide” in ledger.xlsx is too large"):
            run("## Wide\n" + wide, model, doc_metadata=meta())

        assert model.prompts == []


class TestWorkbook:
    def test_each_sheet_is_read_under_its_own_header(self):
        workbook = "\n\n".join([
            "## Summary\n| Item | Value |\n| --- | --- |\n| Sponsor | NSF |",
            ledger(400, "North"),
            "## Rates\n_(sheet is hidden)_\n| Year | Rate |\n| --- | --- |\n| 2024 | 0.5 |",
            ledger(400, "South"),
            "## Defined names\n- Total: North!C402",
        ])
        model = RowModel()

        engine, result = run(workbook, model, doc_metadata=meta(title="award.xlsx"))

        assert len(result) == 800
        assert [e["Vendor"] for e in result] == [f"Vendor {i}" for i in range(1, 401)] * 2
        [read] = engine.spreadsheet_reads
        assert [s["sheet"] for s in read["sheets"]] == ["Summary", "North", "Rates", "South"]
        assert [s["rows"] for s in read["sheets"]] == [2, 401, 2, 401]
        joined = "\n".join(model.prompts)
        assert joined.count("| Sponsor | NSF |") == 1
        assert joined.count("| 2024 | 0.5 |") == 1
        assert joined.count("- Total: North!C402") == 1
        assert "## Rates\n_(sheet is hidden)_\n| Year | Rate |" in joined
        for prompt in model.prompts:
            for name in ("North", "South"):
                if f"## {name}\n" in prompt:
                    block = prompt.split(f"## {name}\n", 1)[1]
                    assert block.startswith("| ID | Vendor | Amount |\n| --- | --- | --- |\n")

    def test_a_csv_is_read_in_parts_too(self):
        text = "ID,Vendor,Amount\n" + "\n".join(f"{i},Vendor {i},{i * 13.5:.2f}" for i in range(1, 801))
        model = RowModel(row=re.compile(r"^(\d+),(Vendor \d+),([\d.]+)$", re.M))

        engine, result = run(
            text, model, doc_metadata=meta(extension="csv", title="ledger.csv"), capture_sources=True,
        )

        assert len(model.prompts) > 1
        assert [e["Vendor"] for e in result] == [f"Vendor {i}" for i in range(1, 801)]
        assert all(prompt.count("ID,Vendor,Amount") == 1 for prompt in model.prompts)
        # The parts hold the file's own lines, so a quoted row is found in it.
        assert all(e[SOURCE_KEY]["Amount"]["verified"] for e in result)


class TestCallers:
    def test_an_interactive_run_records_the_read_as_a_document_caveat(self):
        from app.services.search_set_service import _flag_spreadsheet_read_in_parts

        warnings: list[dict] = []
        read = {"document_uuid": "d1", "title": "ledger.xlsx", "text": "read in 3 parts"}

        _flag_spreadsheet_read_in_parts(warnings, read)
        _flag_spreadsheet_read_in_parts(warnings, read)

        assert warnings == [{
            "document_uuid": "d1", "title": "ledger.xlsx",
            "codes": ["spreadsheet_read_in_parts"], "text": "read in 3 parts",
        }]

    def test_the_caveat_joins_one_the_document_already_has(self):
        from app.services.search_set_service import _flag_spreadsheet_read_in_parts

        warnings = [{"document_uuid": "d1", "title": "l.xlsx", "codes": ["sparse_text"], "text": "thin"}]

        _flag_spreadsheet_read_in_parts(warnings, {"document_uuid": "d1", "text": "read in 3 parts"})

        assert warnings[0]["codes"] == ["sparse_text", "spreadsheet_read_in_parts"]
        assert warnings[0]["text"] == "thin; read in 3 parts"

    def test_a_workflow_extraction_step_carries_the_read_as_its_warning(self):
        from app.services.workflow_engine import ExtractionNode

        text = ledger(600)
        node = ExtractionNode({
            "searchphrases": ["Vendor", "Amount"], "input_source": "workflow_documents", "model": MODEL["name"],
            "doc_texts": [text],
            "doc_metas": [{"uuid": "d1", "title": "ledger.xlsx", "text_markers": [], "extension": "xlsx"}],
        })
        node._sys_cfg = sys_config()
        model = RowModel()
        with patch("app.services.extraction_engine.Agent") as agent_cls, \
                patch("app.services.extraction_engine.get_agent_model"):
            agent_cls.return_value.run_sync.side_effect = model.run_sync
            out = node.process({"step_name": "Document", "output": ["d1"]})

        assert len(out["output"]) == 600
        assert out["warning"].startswith("ledger.xlsx: this spreadsheet is too large for gpt-4o-small")
        assert len(model.prompts) > 1

    def test_only_a_spreadsheet_carries_its_extension_into_a_workflow(self):
        from app.services.form_fill import document_meta
        from app.services.workflow_engine import _normalize_doc_meta

        sheet = document_meta({"uuid": "d1", "title": "l.xlsx", "extension": "xlsx"})
        pdf = document_meta({"uuid": "d2", "title": "p.pdf", "extension": "pdf"})

        assert sheet["extension"] == "xlsx"
        assert _normalize_doc_meta(sheet)["extension"] == "xlsx"
        assert pdf == {"uuid": "d2", "title": "p.pdf", "text_markers": []}
        assert _normalize_doc_meta(pdf) == {"uuid": "d2", "title": "p.pdf", "text_markers": []}


class TestWorkflowPreflight:
    SYS = {"available_models": [{"name": "qwen3.8", "context_window": 131072}]}

    def check(self, steps, docs):
        from app.tasks.workflow_tasks import context_overflow_failure

        db = MagicMock()
        db.smart_document.find.return_value = docs
        return context_overflow_failure(db, steps, "qwen3.8", self.SYS)

    SHEET = {"uuid": "s1", "title": "ledger.xlsx", "token_count": 900_000, "extension": "xlsx"}
    PDF = {"uuid": "p1", "title": "package.pdf", "token_count": 900_000, "extension": "pdf"}
    TRIGGER = {"name": "Document", "data": {"doc_uuids": ["s1"]}}
    EXTRACT = {"name": "Pull", "tasks": [{"name": "Extraction", "data": {}}], "data": {}}
    PROMPT = {"name": "Ask", "tasks": [{"name": "Prompt", "data": {"prompt": "Summarise"}}], "data": {}}

    def test_an_extraction_only_workflow_is_let_through_with_an_oversized_spreadsheet(self):
        assert self.check([self.TRIGGER, self.EXTRACT], [self.SHEET]) is None

    def test_an_oversized_pdf_is_still_refused_in_an_extraction_only_workflow(self):
        trigger = {"name": "Document", "data": {"doc_uuids": ["p1"]}}

        message, payload = self.check([trigger, self.EXTRACT], [self.PDF])

        assert message.startswith("package.pdf is too large to read inline")
        assert payload["suggested_action"] == "convert_to_kb"

    def test_a_later_step_that_reads_only_the_extractions_output_is_let_through(self):
        """The Prompt step after the extraction reads its output, not the file."""
        assert self.check([self.TRIGGER, self.EXTRACT, self.PROMPT], [self.SHEET]) is None

    def test_a_task_of_another_kind_reading_the_file_is_refused_with_advice_for_a_spreadsheet(self):
        prompt = {**self.PROMPT, "data": {"input_sources": ["step_input", "workflow_documents"]}}
        message, payload = self.check([self.TRIGGER, self.EXTRACT, prompt], [self.SHEET])

        assert message.startswith("ledger.xlsx is a spreadsheet too large for the selected model")
        assert "Knowledge Base" not in message
        assert payload["code"] == "context_over_budget_spreadsheet"
        assert "suggested_action" not in payload
        assert [d["uuid"] for d in payload["oversize_documents"]] == ["s1"]
        assert payload["overflow_kind"] == "single"

    def test_a_spreadsheet_selected_on_an_extraction_task_is_let_through(self):
        trigger = {"name": "Document", "data": {"doc_uuids": []}}
        step = {"name": "Pull", "data": {}, "tasks": [
            {"name": "Extraction", "data": {"selected_document_uuid": "s1"}},
        ]}

        assert self.check([trigger, step], [self.SHEET]) is None

    def test_a_step_mixing_extraction_with_a_prompt_is_refused(self):
        step = {"name": "Both", "data": {}, "tasks": [
            {"name": "Extraction", "data": {}}, {"name": "Prompt", "data": {"prompt": "x"}},
        ]}

        message, _payload = self.check([self.TRIGGER, step], [self.SHEET])

        assert "is a spreadsheet too large" in message

    def test_documents_beside_the_spreadsheet_are_still_counted(self):
        trigger = {"name": "Document", "data": {"doc_uuids": ["s1", "p1"]}}

        message, payload = self.check([trigger, self.EXTRACT], [self.SHEET, self.PDF])

        assert message.startswith("package.pdf is too large to read inline")
        assert [d["uuid"] for d in payload["oversize_documents"]] == ["p1"]
