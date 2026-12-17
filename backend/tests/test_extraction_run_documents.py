"""The recorded extraction run says which document each result came from, and
its stored summary never lets one result's empty erase another's value (#1280).

A spreadsheet read in parts can return several results, or one, and a
document can return none: result *i* is not document *i*.
"""

import asyncio
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest

from tests.test_extractions_no_fields import _auth, _make_user, _run_sync_patches, client  # noqa: F401

READ_IN_PARTS = {
    "document_uuid": "sheet", "title": "ledger.xlsx", "codes": ["spreadsheet_read_in_parts"],
    "text": "this spreadsheet is too large to read in one piece, so it was read in 4 parts",
    "conflict_fields": ["Largest Vendor"],
}


async def _post(client, results, result_documents, warnings=()):  # noqa: F811
    user = _make_user()
    cookies, headers = _auth(user.user_id)
    ctx, activity, _, _ = _run_sync_patches(user, keys=["Sponsor", "Largest Vendor"], results=results)

    async def run_sync(**kwargs):
        kwargs["document_warnings"].extend(warnings)
        kwargs["result_documents"].extend(result_documents)
        return results

    with ExitStack() as stack:
        mocks = [stack.enter_context(c) for c in ctx]
        MockUser, mock_activity, mock_svc, mock_metered = mocks[1], mocks[5], mocks[6], mocks[7]
        MockUser.find_one = AsyncMock(return_value=user)
        mock_activity.activity_start = AsyncMock(return_value=activity)
        mock_activity.activity_finish = AsyncMock()
        mock_activity.activity_update = AsyncMock()
        mock_svc.get_extraction_keys = AsyncMock(return_value=["Sponsor", "Largest Vendor"])
        mock_svc.run_extraction_sync = AsyncMock(side_effect=run_sync)
        mock_metered.return_value.__aenter__ = AsyncMock(return_value=None)
        mock_metered.return_value.__aexit__ = AsyncMock(return_value=False)
        resp = await client.post(
            "/api/extractions/run-sync",
            json={"search_set_uuid": "ss-1", "document_uuids": ["sheet", "pdf"]},
            cookies=cookies, headers=headers,
        )
    snapshots = [
        call.kwargs.get("result_snapshot") for call in mock_activity.activity_update.await_args_list
        if call.kwargs.get("result_snapshot")
    ]
    return resp, (snapshots[-1] if snapshots else None), mock_svc


class TestResultDocuments:
    @pytest.mark.asyncio
    async def test_the_response_and_the_stored_run_say_which_document_each_result_came_from(self, client):  # noqa: F811
        results = [{"Sponsor": "A"}, {"Sponsor": "B"}, {"Sponsor": "C"}, {"Sponsor": "DOE"}]

        resp, snapshot, _ = await _post(client, results, ["sheet", "sheet", "sheet", "pdf"], [READ_IN_PARTS])

        assert resp.status_code == 200
        body = resp.json()
        assert body["result_documents"] == ["sheet", "sheet", "sheet", "pdf"]
        assert len(body["results"]) == len(body["result_documents"])
        assert snapshot["result_documents"] == ["sheet", "sheet", "sheet", "pdf"]
        # The response carries every result and its notice as the engine wrote
        # it; the stored run, reopened as one merged map, says that map is not
        # the rows' values.
        assert body["document_warnings"] == [READ_IN_PARTS]
        stored = snapshot["document_warnings"][0]
        assert stored["codes"] == ["spreadsheet_read_in_parts"]
        assert stored["text"].startswith(READ_IN_PARTS["text"])
        assert "returned 3 results for this file" in stored["text"]
        assert "shown merged into one set" in stored["text"]

    @pytest.mark.asyncio
    async def test_the_notice_is_returned_and_stored_with_the_values(self, client):  # noqa: F811
        resp, snapshot, _ = await _post(
            client, [{"Sponsor": "NSF", "Largest Vendor": None}, {"Sponsor": "DOE", "Largest Vendor": None}],
            ["sheet", "pdf"], [READ_IN_PARTS],
        )

        assert resp.json()["document_warnings"] == [READ_IN_PARTS]
        # What History and the editor's recovery path reopen the run from.
        assert snapshot["document_warnings"] == [READ_IN_PARTS]


class TestTheStoredSummary:
    @pytest.mark.asyncio
    async def test_a_later_results_empty_does_not_erase_an_earlier_value(self, client):  # noqa: F811
        results = [{"Sponsor": "NSF", "Largest Vendor": "Acme"}, {"Sponsor": None, "Largest Vendor": ""}]

        _resp, snapshot, _ = await _post(client, results, ["sheet", "pdf"])

        assert snapshot["normalized"] == {"Sponsor": "NSF", "Largest Vendor": "Acme"}

    @pytest.mark.asyncio
    async def test_a_later_value_still_replaces_an_earlier_one_as_before(self, client):  # noqa: F811
        results = [{"Sponsor": None, "Largest Vendor": "Acme"}, {"Sponsor": "DOE", "Largest Vendor": "Globex"}]

        _resp, snapshot, _ = await _post(client, results, ["sheet", "pdf"])

        assert snapshot["normalized"] == {"Sponsor": "DOE", "Largest Vendor": "Globex"}


class TestTooLargeIsNotAServerError:
    @pytest.mark.asyncio
    async def test_the_route_answers_422_with_the_whole_message(self, client):  # noqa: F811
        from app.services.extraction_engine import SpreadsheetTooLargeError
        from tests.test_extraction_errors import _post_run_failing

        message = "book.xlsx is too large to read with m: " + "its sheets hold many rows. " * 20 + "Split the file."

        resp, _, _ = await _post_run_failing(client, SpreadsheetTooLargeError(message))

        assert resp.status_code == 422
        assert resp.json()["detail"] == message


class TestChat:
    async def run_chat(self, recorded):
        from app.services.chat_tools import run_extraction
        from tests.test_chat_extraction_parity import _no_validation_runs, _search_set
        from tests.test_chat_tools import _make_context, _make_doc

        ctx = _make_context(model_name="kimi-k3")
        ctx.deps.conversation.uuid = "conv-1"
        docs = {"sheet": _make_doc(uuid="sheet", title="ledger.xlsx"), "pdf": _make_doc(uuid="pdf", title="award.pdf")}
        with (
            patch("app.services.chat_tools.SearchSet") as MockSS,
            patch("app.services.chat_tools.SmartDocument") as MockDoc,
            patch("app.services.chat_tools.ValidationRun") as MockRun,
            patch("app.routers.extractions.run_recorded_extraction", recorded),
            patch("app.services.user_memory_service.record_extraction", new=AsyncMock()),
        ):
            MockSS.find_one = AsyncMock(return_value=_search_set())
            MockDoc.find_one = AsyncMock(side_effect=[docs["sheet"], docs["pdf"]])
            MockRun.find.return_value = _no_validation_runs()
            return await run_extraction(ctx, "ss-1", ["sheet", "pdf"])

    @pytest.mark.asyncio
    async def test_chat_asks_for_a_run_it_can_wait_for_and_can_stop(self):
        from app.services.chat_tools import RUN_EXTRACTION_SPREADSHEET_CALLS

        recorded = AsyncMock(return_value={
            "results": [{"Agreement Type": "A"}], "sources": [{}], "cross_field": None, "cross_field_sets": [None],
            "document_warnings": [], "result_documents": ["sheet"], "activity_id": "a-1",
        })

        await self.run_chat(recorded)

        kwargs = recorded.await_args.kwargs
        assert kwargs["spreadsheet_call_budget"] == RUN_EXTRACTION_SPREADSHEET_CALLS == 8
        assert not kwargs["stop_event"].is_set()

    @pytest.mark.asyncio
    async def test_entities_are_named_by_the_document_they_came_from(self):
        recorded = AsyncMock(return_value={
            "results": [{"Agreement Type": "A"}, {"Agreement Type": "B"}, {"Agreement Type": "C"}],
            "sources": [{}, {}, {}], "cross_field": None, "cross_field_sets": [None, None, None],
            "document_warnings": [READ_IN_PARTS], "result_documents": ["sheet", "sheet", "pdf"], "activity_id": "a-1",
        })

        result = await self.run_chat(recorded)

        assert result["entity_documents"] == ["ledger.xlsx", "ledger.xlsx", "award.pdf"]
        assert "it was read in 4 parts" in result["note"]

    @pytest.mark.asyncio
    async def test_a_run_that_times_out_is_told_to_stop(self):
        seen = {}

        async def never(*args, **kwargs):
            seen["stop"] = kwargs["stop_event"]
            await asyncio.sleep(3600)

        real_wait_for = asyncio.wait_for

        async def short_wait(awaitable, timeout):
            return await real_wait_for(awaitable, timeout=0.05)

        with patch("app.services.chat_tools.asyncio.wait_for", short_wait):
            result = await self.run_chat(never)

        assert "timed out" in result["error"]
        assert seen["stop"].is_set()

    @pytest.mark.asyncio
    async def test_a_spreadsheet_too_large_for_chat_is_sent_to_the_editor_not_reported(self):
        from fastapi import HTTPException

        message = (
            "ledger.xlsx is too large for kimi-k3 to read in one piece, and reading it in parts would take 40 parts "
            "and up to 40 model calls, more than can finish here. Nothing was read or extracted. Run this "
            "extraction from the extraction's own page or in a workflow, where it can take as long as it needs."
        )
        recorded = AsyncMock(side_effect=HTTPException(status_code=422, detail=message))

        result = await self.run_chat(recorded)

        assert message in result["error"]
        assert "report" not in result["error"].lower()
