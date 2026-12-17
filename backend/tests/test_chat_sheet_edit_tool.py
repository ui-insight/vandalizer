"""The ``edit_spreadsheet`` chat tool saves only what was approved, where the user may (#1294).

Feedback: "I wish the tool had a way to create or directly modify the
spreadsheets rather than having to introduce coding myself." These cover the
approval handshake, who may edit what and where the result goes, and that the
stored original is never written.
"""

import asyncio
import base64
import io
import json
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import openpyxl
import pytest

from app.services import assistant_capabilities, chat_tools, llm_service
from app.services import spreadsheet_edit_worker as worker
from app.services.chat_sheet_edit_tool import edit_changes, edit_spreadsheet, sign_edit_request
from app.services.spreadsheet_edits import SheetEdit
from tests.test_chat_table_tool import _library
from app.services import spreadsheet_edits as se
from tests.test_spreadsheet_edits import _book, cached_book

_REAL_CHILD = worker._child

TOTAL = [SheetEdit(op="add_column", header="Total", formula="={Personnel}+{Fringe}+{Travel}")]


@pytest.fixture(autouse=True)
def _edits_in_place(monkeypatch):
    """The child process's work, done in this one: its own tests are below."""
    async def child(request, timeout):
        return await asyncio.to_thread(worker.handle, json.loads(json.dumps(request)))

    monkeypatch.setattr(worker, "_child", child)


class _Conversation:
    def __init__(self):
        self.pending_confirmations: list = []

    async def save(self):
        return None


def _doc(uuid="doc-1", **overrides):
    values = dict(uuid=uuid, title="budget.xlsx", extension="xlsx", raw_text="", user_id="me", team_id="team-1",
                  path=f"me/{uuid}.xlsx", downloadpath=f"me/{uuid}.xlsx", folder="0", version_number=1,
                  superseded_by=None, soft_deleted=False)
    return SimpleNamespace(**{**values, **overrides})


def _context(conversation=None, turn=1, **overrides):
    deps = dict(user=SimpleNamespace(user_id="me"), user_id="me", team_id="team-1", team_access="access",
                context_document_uuids=[], attachment_names=[], conversation=conversation or _Conversation(),
                turn_marker=turn, approved_confirmations=None)
    return SimpleNamespace(deps=SimpleNamespace(**{**deps, **overrides}), tool_call_id=f"call-{turn}")


@contextmanager
def _world(*docs, view=True, manage=True, folder=None, data=None, upload=None):
    """The library, the access rules, the stored file and the upload path."""
    by_uuid = {doc.uuid: doc for doc in docs}

    async def authorized(uuid, user, *, manage=False, allow_admin=False, team_access=None):
        allowed = globals_["manage"] if manage else view
        return by_uuid.get(uuid) if allowed else None

    globals_ = {"manage": manage}
    storage = SimpleNamespace(read=AsyncMock(return_value=_book() if data is None else data), write=AsyncMock())
    upload = upload or AsyncMock(return_value={"complete": True, "uuid": "NEW", "version_number": 2, "replaces": "doc-1"})
    with ExitStack() as stack:
        stack.enter_context(_library(*docs))
        stack.enter_context(patch("app.services.access_control.get_authorized_document", side_effect=authorized))
        stack.enter_context(patch("app.services.access_control.get_authorized_folder", AsyncMock(return_value=folder)))
        stack.enter_context(patch("app.services.storage.get_storage", return_value=storage))
        stack.enter_context(patch("app.dependencies.get_settings", return_value=SimpleNamespace()))
        stack.enter_context(patch("app.services.file_service.upload_document", upload))
        yield SimpleNamespace(storage=storage, upload=upload)


def _saved_workbook(upload):
    return openpyxl.load_workbook(io.BytesIO(base64.b64decode(upload.await_args.kwargs["blob"])))


async def test_the_first_call_only_shows_the_planned_changes():
    context = _context()
    with _world(_doc()) as world:
        result = await edit_spreadsheet(context, TOTAL, document="doc-1", sheet="Budget")
    world.upload.assert_not_awaited()
    world.storage.write.assert_not_awaited()
    assert result["needs_confirmation"] is True and result["status"] == "awaiting_user_confirmation"
    assert result["approval_label"] == "Save new version"
    summary = ("Sheet “Budget”: add column E “Total” with the formula =B2+C2+D2 on row 2 and the same for each "
               "row's own cells in rows 2–4")
    assert result["changes"] == [summary] and result["operations"] == [{"summary": summary, "cells": 4}]
    assert result["cells_changed"] == 4
    assert result["cells"][1] == {"cell": "E2", "before": "", "after": "=B2+C2+D2", "kind": "formula", "op": 1}
    # The card names the row read as the header and what it holds.
    assert result["sheet"] == "Budget" and result["header_row"] == 1
    assert result["columns"] == ["A “Item”", "B “Personnel”", "C “Fringe”", "D “Travel”"]
    assert "Row 1 of sheet “Budget” is read as the header" in result["preview"]
    # What the card sends to list every cell is this exact edit.
    request = dict(result["edit_request"])
    with patch("app.dependencies.get_settings", return_value=SimpleNamespace()):
        assert request.pop("signature") == sign_edit_request("me", request)
    assert request == {"document_uuid": "doc-1", "sheet": "Budget", "header_row": 1,
                       "operations": [{"op": "add_column", "header": "Total", "formula": "={Personnel}+{Fringe}+{Travel}"}]}
    assert "save it as version 2. Version 1, the file as it is now, stays in the file's version history" in result["preview"]
    assert "4 cells change." in result["preview"]
    assert len(context.deps.conversation.pending_confirmations) == 1


async def test_after_approval_the_edit_is_saved_as_a_new_version_of_the_same_file():
    conversation, doc = _Conversation(), _doc()
    with _world(doc) as world:
        await edit_spreadsheet(_context(conversation, turn=1), TOTAL, document="doc-1", sheet="Budget")
        result = await edit_spreadsheet(_context(conversation, turn=3), TOTAL, document="doc-1", sheet="Budget", confirmed=True)
    world.upload.assert_awaited_once()
    sent = world.upload.await_args.kwargs
    assert sent["replaces"] is doc and sent["filename"] == "budget.xlsx" and sent["raw_extension"] == "xlsx"
    assert sent["user"].user_id == "me"
    saved = _saved_workbook(world.upload)
    assert [saved["Budget"][f"E{r}"].value for r in (1, 2, 4)] == ["Total", "=B2+C2+D2", "=B4+C4+D4"]
    assert saved["Notes"]["A1"].value == "keep me" and saved["Notes"]["B2"].value == "=SUM(Budget!B2:B4)"
    # The stored original is read, never written.
    world.storage.read.assert_awaited_with("me/doc-1.xlsx")
    world.storage.write.assert_not_awaited()
    assert result["status"] == "saved" and result["document_uuid"] == "NEW" and result["version_number"] == 2
    assert result["previous_version_uuid"] == "doc-1" and result["saved_as"] == "new_version"
    assert result["cells_changed"] == 4 and result["cells_omitted"] == 0 and "needs_confirmation" not in result
    assert "Saved “budget.xlsx” as version 2" in result["message"] and "document NEW" in result["message"]
    assert conversation.pending_confirmations == []


async def test_the_model_cannot_approve_its_own_edit_in_the_same_reply():
    conversation = _Conversation()
    with _world(_doc()) as world:
        first = await edit_spreadsheet(_context(conversation), TOTAL, document="doc-1", sheet="Budget", confirmed=True)
        again = await edit_spreadsheet(_context(conversation), TOTAL, document="doc-1", sheet="Budget", confirmed=True)
    world.upload.assert_not_awaited()
    assert first["needs_confirmation"] is True and again["needs_confirmation"] is True


async def test_approval_covers_the_previewed_operations_only():
    conversation = _Conversation()
    other = [SheetEdit(op="add_column", header="Total", formula="={Personnel}*2")]
    with _world(_doc()) as world:
        await edit_spreadsheet(_context(conversation, turn=1), TOTAL, document="doc-1", sheet="Budget")
        result = await edit_spreadsheet(_context(conversation, turn=3), other, document="doc-1", sheet="Budget", confirmed=True)
    world.upload.assert_not_awaited()
    assert result["needs_confirmation"] is True and "=B2*2" in result["preview"]


async def test_a_file_that_changed_since_the_preview_is_not_saved_over():
    conversation = _Conversation()
    with _world(_doc()) as world:
        await edit_spreadsheet(_context(conversation, turn=1), TOTAL, document="doc-1", sheet="Budget")
        world.storage.read.return_value = _book([("Salaries", 1, 2, 3), ("b", 1, 1, 1), ("c", 1, 1, 1)])
        result = await edit_spreadsheet(_context(conversation, turn=3), TOTAL, document="doc-1", sheet="Budget", confirmed=True)
    world.upload.assert_not_awaited()
    assert "changed after these edits were previewed" in result["error"]


@pytest.mark.parametrize("owner", [
    dict(user_id="someone-else", team_id="team-2"),
    dict(user_id="someone-else", team_id=None),
])
async def test_another_teams_workbook_is_refused_without_opening_it(owner):
    with _world(_doc(**owner)) as world:
        result = await edit_spreadsheet(_context(), TOTAL, document="doc-1", sheet="Budget")
    assert result == {"error": "You do not have access to this document."}
    world.storage.read.assert_not_awaited()
    world.upload.assert_not_awaited()


async def test_the_files_rule_is_applied_as_well_as_the_chats():
    with _world(_doc(), view=False, manage=False) as world:
        result = await edit_spreadsheet(_context(), TOTAL, document="doc-1", sheet="Budget")
    assert result == {"error": "You do not have access to this document."}
    world.storage.read.assert_not_awaited()
    with _world(_doc(soft_deleted=True)) as world:
        assert (await edit_spreadsheet(_context(), TOTAL, document="doc-1")) == {"error": "You do not have access to this document."}


async def test_someone_who_can_only_read_the_file_gets_a_new_file_not_a_new_version():
    conversation, doc = _Conversation(), _doc(user_id="a-teammate", folder="shared")
    upload = AsyncMock(return_value={"complete": True, "uuid": "COPY"})
    with _world(doc, manage=False, upload=upload) as world:
        preview = await edit_spreadsheet(_context(conversation, turn=1), TOTAL, document="doc-1", sheet="Budget")
        result = await edit_spreadsheet(_context(conversation, turn=3), TOTAL, document="doc-1", sheet="Budget", confirmed=True)
    assert preview["approval_label"] == "Save as new file" and preview["saves_as"] == "new_file"
    assert "save it as a new file named “budget-edited.xlsx” in the user's root folder" in preview["preview"]
    assert "can open this file but not replace it" in preview["preview"]
    sent = world.upload.await_args.kwargs
    assert "replaces" not in sent and sent["folder"] is None and sent["filename"] == "budget-edited.xlsx"
    assert result["saved_as"] == "new_file" and result["document_uuid"] == "COPY" and result["title"] == "budget-edited.xlsx"
    assert result["version_number"] is None and result["previous_version_uuid"] is None
    assert "the original is unchanged" in result["message"]


async def test_a_new_file_goes_beside_the_original_when_the_user_may_add_files_there_and_avoids_a_taken_name():
    conversation, doc = _Conversation(), _doc(folder="shared")
    upload = AsyncMock(side_effect=[{"complete": True, "exists": True, "uuid": "OLD-COPY"}, {"complete": True, "uuid": "COPY"}])
    folder = SimpleNamespace(uuid="shared", title="Proposals")
    with _world(doc, folder=folder, upload=upload) as world:
        preview = await edit_spreadsheet(_context(conversation, turn=1), TOTAL, document="doc-1", sheet="Budget", save_as="new_file")
        result = await edit_spreadsheet(_context(conversation, turn=3), TOTAL, document="doc-1", sheet="Budget",
                                        save_as="new_file", confirmed=True)
    assert "a new file named “budget-edited.xlsx” in the folder “Proposals”, beside the original" in preview["preview"]
    assert [call.kwargs["filename"] for call in world.upload.await_args_list] == ["budget-edited.xlsx", "budget-edited-2.xlsx"]
    assert all(call.kwargs["folder"] == "shared" for call in world.upload.await_args_list)
    assert result["document_uuid"] == "COPY" and result["title"] == "budget-edited-2.xlsx"


async def test_a_file_attached_to_the_chat_as_text_cannot_be_edited_and_says_why():
    context = _context(attachment_names=["notes.txt", "budget.xlsx"])
    with _world() as world:
        named = await edit_spreadsheet(context, TOTAL, document="Budget.xlsx")
        implied = await edit_spreadsheet(context, TOTAL)
    for result in (named, implied):
        assert "attached to this chat as text only" in result["error"]
        assert "add the workbook to their Files" in result["hint"]
    world.storage.read.assert_not_awaited()


async def test_the_workbook_is_found_by_title_among_this_chats_documents_or_as_the_only_one():
    with _world(_doc()):
        by_title = await edit_spreadsheet(_context(context_document_uuids=["doc-1"]), TOTAL, document="Budget.xlsx", sheet="Budget")
        implied = await edit_spreadsheet(_context(context_document_uuids=["doc-1"]), TOTAL, sheet="Budget")
        unknown = await edit_spreadsheet(_context(), TOTAL, document="budget.xlsx")
        none = await edit_spreadsheet(_context(), TOTAL)
    assert by_title["needs_confirmation"] is True and implied["needs_confirmation"] is True
    assert "No spreadsheet “budget.xlsx”" in unknown["error"]
    assert none["error"] == "No spreadsheet from the user's Files is attached to this chat."
    with _world(_doc(), _doc(uuid="doc-2", title="other.xlsx")):
        two = await edit_spreadsheet(_context(context_document_uuids=["doc-1", "doc-2"]), TOTAL)
    assert two["error"] == "Say which spreadsheet to edit." and "budget.xlsx (uuid: doc-1)" in two["hint"]


@pytest.mark.parametrize("overrides,said", [
    (dict(title="export.csv", extension="csv"), "is a .csv file. Chat edits Excel workbooks (.xlsx) only."),
    (dict(title="old.xls", extension="xls"), "is a .xls file"),
    (dict(title="macro.xlsm", extension="xlsm"), "workbook with macros"),
    (dict(title="notice.pdf", extension="pdf"), "is not a spreadsheet"),
])
async def test_only_xlsx_workbooks_are_edited(overrides, said):
    with _world(_doc(**overrides)) as world:
        result = await edit_spreadsheet(_context(), TOTAL, document="doc-1")
    assert said in result["error"]
    world.storage.read.assert_not_awaited()


async def test_an_older_version_points_to_the_latest_one():
    old = _doc(superseded_by="doc-2")
    middle = _doc(uuid="doc-2", version_number=2, superseded_by="doc-3")
    latest = _doc(uuid="doc-3", version_number=3)
    with _world(old, middle, latest) as world:
        result = await edit_spreadsheet(_context(), TOTAL, document="doc-1")
    assert "has a newer version (this is version 1)" in result["error"] and result["hint"].endswith("Pass document: doc-3")
    world.storage.read.assert_not_awaited()


async def test_an_edit_that_cannot_be_made_comes_back_as_a_message_with_its_hint():
    with _world(_doc()) as world:
        missing = await edit_spreadsheet(_context(), [SheetEdit(op="format_column", column="Supplies", format="currency")],
                                         document="doc-1", sheet="Budget")
        unsafe = await edit_spreadsheet(_context(), [SheetEdit(op="add_column", header="x", formula='=WEBSERVICE("http://x")')],
                                        document="doc-1", sheet="Budget")
        too_many = await edit_spreadsheet(_context(), TOTAL * 21, document="doc-1")
        empty = await edit_spreadsheet(_context(), [], document="doc-1")
    assert "There is no column “Supplies”" in missing["error"] and "B “Personnel”" in missing["hint"]
    assert "uses WEBSERVICE" in unsafe["error"]
    assert "at most 20 operations" in too_many["error"] and "no operations" in empty["error"]
    world.upload.assert_not_awaited()


async def test_a_failed_save_or_an_unexpected_problem_never_leaves_the_tool_as_an_exception():
    conversation = _Conversation()
    upload = AsyncMock(side_effect=ValueError("A newer version of this file already exists. Upload to the latest version."))
    with _world(_doc(), upload=upload):
        await edit_spreadsheet(_context(conversation, turn=1), TOTAL, document="doc-1", sheet="Budget")
        refused = await edit_spreadsheet(_context(conversation, turn=3), TOTAL, document="doc-1", sheet="Budget", confirmed=True)
    assert refused["error"].startswith("The edited workbook was not saved: A newer version of this file already exists")
    with _world(_doc()) as world:
        world.storage.read.side_effect = FileNotFoundError("gone")
        unreadable = await edit_spreadsheet(_context(), TOTAL, document="doc-1")
    assert "could not be read" in unreadable["error"]
    with _world(_doc()), patch("app.services.spreadsheet_edits.apply_edits", side_effect=RuntimeError("boom")):
        broken = await edit_spreadsheet(_context(), TOTAL, document="doc-1")
    assert "could not be edited because of an unexpected problem" in broken["error"] and "Nothing was saved" in broken["hint"]


async def test_a_renamed_file_keeps_its_name_on_the_new_version():
    conversation, doc = _Conversation(), _doc(title="FY26 Budget.xlsx")
    collection = SimpleNamespace(update_one=AsyncMock())
    with _world(doc) as world:
        await edit_spreadsheet(_context(conversation, turn=1), TOTAL, document="doc-1", sheet="Budget")
        with patch("app.models.document.SmartDocument.get_motor_collection", lambda: collection, create=True):
            result = await edit_spreadsheet(_context(conversation, turn=3), TOTAL, document="doc-1", sheet="Budget", confirmed=True)
    assert world.upload.await_args.kwargs["filename"] == "FY26 Budget.xlsx"
    collection.update_one.assert_awaited_once_with({"uuid": "NEW"}, {"$set": {"title": "FY26 Budget.xlsx"}})
    assert result["title"] == "FY26 Budget.xlsx"


def test_the_tool_is_offered_gated_and_never_run_in_parallel_or_cleared_from_history():
    assert edit_spreadsheet in chat_tools.TOOLS
    assert "edit_spreadsheet" not in chat_tools.PARALLEL_SAFE_TOOLS
    assert "edit_spreadsheet" not in chat_tools.COMPACTABLE_TOOLS
    assert chat_tools.approve_button_label("edit_spreadsheet") == "Save new version"
    save_files = next(c for c in assistant_capabilities.CAPABILITIES if c.id == "save_files")
    assert "edit_spreadsheet" in save_files.tools
    assert "→ edit_spreadsheet (preview first, then confirm)" in llm_service.AGENTIC_CHAT_SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# The real access rules and the real upload path, over a model and storage
# layer kept in memory (review of #1328)
# ---------------------------------------------------------------------------


class _Field:
    def __init__(self, name):
        self.name = name

    def __eq__(self, other):  # type: ignore[override]
        return (self.name, "==", other)

    def __ne__(self, other):  # type: ignore[override]
        return (self.name, "!=", other)

    __hash__ = None  # type: ignore[assignment]


def _matches(row, conditions) -> bool:
    for condition in conditions:
        if isinstance(condition, dict):
            for name, wanted in condition.items():
                value = getattr(row, name, None)
                if isinstance(wanted, dict):
                    if "$ne" in wanted and value == wanted["$ne"]:
                        return False
                    if "$in" in wanted and value not in wanted["$in"]:
                        return False
                elif value != wanted:
                    return False
        else:
            name, how, wanted = condition
            value = getattr(row, name, None)
            if (value == wanted) != (how == "=="):
                return False
    return True


def _model(rows: dict):
    """A stand-in for SmartDocument: queries, insert and update_one over *rows*."""
    class Collection:
        async def update_one(self, query, update):
            found = [row for row in rows.values() if _matches(row, [query])]
            for row in found[:1]:
                for name, value in update["$set"].items():
                    setattr(row, name, value)
            return SimpleNamespace(modified_count=len(found[:1]))

    class Doc(SimpleNamespace):
        uuid, title, team_id, folder = _Field("uuid"), _Field("title"), _Field("team_id"), _Field("folder")
        user_id, soft_deleted, superseded_by = _Field("user_id"), _Field("soft_deleted"), _Field("superseded_by")

        def __init__(self, **values):
            defaults = dict(id="object-id", version_root=None, version_number=1, previous_version_uuid=None,
                            superseded_by=None, soft_deleted=False, classification=None,
                            classification_confidence=None, classified_at=None, classified_by=None,
                            scheduled_deletion_at=None, retention_hold=False, retention_hold_reason=None)
            super().__init__(**{**defaults, **values})

        async def insert(self):
            rows[self.uuid] = self

        @classmethod
        async def find_one(cls, *conditions):
            return next((row for row in rows.values() if _matches(row, conditions)), None)

        @classmethod
        def find(cls, *conditions):
            return SimpleNamespace(to_list=AsyncMock(return_value=[r for r in rows.values() if _matches(r, conditions)]))

        @classmethod
        def get_motor_collection(cls):
            return Collection()

    return Doc


@contextmanager
def _stored_world(*docs, folders=()):
    """Real access_control, chat_tools and file_service.upload_document; fake records, files and tasks."""
    from app.config import Settings
    from app.services.access_control import TeamAccessContext

    rows: dict = {}
    Doc = _model(rows)
    for values in docs:
        rows[values["uuid"]] = Doc(**values)
    folder_rows = {folder.uuid: folder for folder in folders}

    class Folder:
        uuid = _Field("uuid")

        @staticmethod
        async def find_one(condition):
            key = condition["uuid"] if isinstance(condition, dict) else condition[2]
            return folder_rows.get(key)

    files = {f"{values['path']}": _book() for values in docs}
    storage = SimpleNamespace(
        read=AsyncMock(side_effect=lambda path: files[path]),
        write=AsyncMock(side_effect=lambda path, data: files.__setitem__(path, data)),
        delete=AsyncMock(), public_path=lambda path: f"/nonexistent/{path}",
    )
    settings = Settings(mongo_host="mongodb://localhost:27017/", mongo_db="test", redis_host="localhost",
                        jwt_secret_key="test-secret-key-for-testing-only-32b", upload_dir="/tmp/test-uploads",
                        max_upload_size_mb=10)
    with ExitStack() as stack:
        for where in ("app.models.document.SmartDocument", "app.services.access_control.SmartDocument",
                      "app.services.file_service.SmartDocument"):
            stack.enter_context(patch(where, Doc))
        stack.enter_context(patch("app.services.access_control.SmartFolder", Folder))
        stack.enter_context(patch("app.services.access_control.Project",
                                  SimpleNamespace(find=lambda query: SimpleNamespace(to_list=AsyncMock(return_value=[])))))
        stack.enter_context(patch("app.services.storage.get_storage", return_value=storage))
        stack.enter_context(patch("app.dependencies.get_settings", return_value=settings))
        stack.enter_context(patch("app.services.file_service.record_extraction_dispatch", AsyncMock()))
        dispatch = stack.enter_context(patch("app.tasks.upload_tasks.dispatch_upload_tasks", return_value="task-1"))
        stack.enter_context(patch("app.services.page_sources.notify_source_revised", AsyncMock()))
        access = TeamAccessContext(team_uuids={"team-1"}, roles_by_uuid={"team-1": "member"})
        yield SimpleNamespace(rows=rows, files=files, storage=storage, dispatch=dispatch, access=access)


def _stored(uuid="doc-1", **overrides):
    values = dict(uuid=uuid, title="budget.xlsx", extension="xlsx", raw_text="", user_id="me", team_id="team-1",
                  path=f"owner/{uuid}.xlsx", downloadpath=f"owner/{uuid}.xlsx", folder="0", version_number=1)
    return {**values, **overrides}


def _member_context(world, conversation, turn):
    user = SimpleNamespace(user_id="me", is_admin=False, current_team=None)
    return _context(conversation, turn=turn, user=user, team_access=world.access)


async def _preview_and_approve(world, **kwargs):
    conversation = _Conversation()
    preview = await edit_spreadsheet(_member_context(world, conversation, 1), TOTAL, document="doc-1", sheet="Budget", **kwargs)
    saved = await edit_spreadsheet(_member_context(world, conversation, 3), TOTAL, document="doc-1", sheet="Budget",
                                   confirmed=True, **kwargs)
    return preview, saved


async def test_stored_a_teammate_who_can_only_read_gets_a_new_file_with_the_originals_handling():
    held = dict(classification="ferpa", classified_by="me@uidaho.edu", retention_hold=True,
                retention_hold_reason="audit", scheduled_deletion_at=None)
    with _stored_world(_stored(user_id="a-teammate", **held)) as world:
        before = dict(vars(world.rows["doc-1"]))
        preview, saved = await _preview_and_approve(world)
    assert preview["saves_as"] == "new_file" and saved["status"] == "saved" and saved["saved_as"] == "new_file"
    copy = world.rows[saved["document_uuid"]]
    assert vars(world.rows["doc-1"]) == before  # the original record is untouched
    assert copy.title == "budget-edited.xlsx" and copy.user_id == "me" and copy.team_id is None and copy.folder == "0"
    assert copy.previous_version_uuid is None and copy.version_number == 1
    assert (copy.classification, copy.classified_by, copy.retention_hold, copy.retention_hold_reason) == (
        "ferpa", "me@uidaho.edu", True, "audit")
    assert copy.path.startswith("me/") and copy.path != "owner/doc-1.xlsx"
    assert openpyxl.load_workbook(io.BytesIO(world.files[copy.path]))["Budget"]["E2"].value == "=B2+C2+D2"
    assert openpyxl.load_workbook(io.BytesIO(world.files["owner/doc-1.xlsx"]))["Budget"]["E2"].value is None
    world.dispatch.assert_called_once()


async def test_stored_the_owner_gets_a_new_version_and_the_original_only_gains_superseded_by():
    with _stored_world(_stored(classification="ferpa", classified_by="me@uidaho.edu")) as world:
        before = dict(vars(world.rows["doc-1"]))
        preview, saved = await _preview_and_approve(world)
    assert preview["saves_as"] == "new_version" and saved["saved_as"] == "new_version" and saved["version_number"] == 2
    new = world.rows[saved["document_uuid"]]
    after = dict(vars(world.rows["doc-1"]))
    assert after.pop("superseded_by") == new.uuid and before.pop("superseded_by") is None and after == before
    assert new.previous_version_uuid == "doc-1" and new.version_root == "doc-1" and new.version_number == 2
    assert new.team_id == "team-1" and new.folder == "0" and new.title == "budget.xlsx"
    assert new.path != "owner/doc-1.xlsx" and new.path.startswith("me/")
    # As "Upload new version": a classification set by hand on version 1 is not
    # copied; reading classifies version 2 afresh.
    assert new.classification is None
    assert openpyxl.load_workbook(io.BytesIO(world.files["owner/doc-1.xlsx"]))["Budget"]["E2"].value is None


@pytest.mark.parametrize("chat_team", ["team-1", "team-2"])
async def test_stored_another_teams_workbook_is_refused_by_the_real_rules(chat_team):
    # With the chat in team-2 the chat's own rule passes; the Files rule (the
    # user is not a member of team-2) still refuses it.
    with _stored_world(_stored(user_id="stranger", team_id="team-2")) as world:
        context = _member_context(world, _Conversation(), 1)
        context.deps.team_id = chat_team
        result = await edit_spreadsheet(context, TOTAL, document="doc-1", sheet="Budget")
    assert result == {"error": "You do not have access to this document."}
    world.storage.read.assert_not_awaited()
    world.storage.write.assert_not_awaited()


async def test_stored_a_title_the_upload_path_cannot_keep_is_caught_at_the_preview():
    with _stored_world(_stored(title="预算.xlsx")) as world:
        preview, saved = await _preview_and_approve(world, save_as="new_file")
    assert "save it as a new file named “spreadsheet-edited.xlsx”" in preview["preview"]
    assert saved["status"] == "saved" and world.rows[saved["document_uuid"]].title == "spreadsheet-edited.xlsx"
    with _stored_world(_stored(title="预算.xlsx")) as world:
        _preview, saved = await _preview_and_approve(world)
    # A new version keeps the name the file had.
    assert saved["status"] == "saved" and world.rows[saved["document_uuid"]].title == "预算.xlsx"


async def test_stored_a_failure_after_the_record_is_stored_is_not_reported_as_nothing_saved():
    with _stored_world(_stored()) as world:
        world.dispatch.side_effect = RuntimeError("broker down")
        _preview, saved = await _preview_and_approve(world)
    assert saved["status"] == "saved" and saved["reading_started"] is False
    assert "could not start reading it" in saved["message"]
    assert world.rows["doc-1"].superseded_by == saved["document_uuid"]


# ---------------------------------------------------------------------------
# The card shows every change, and the formulas that will read differently
# ---------------------------------------------------------------------------


async def test_the_card_names_existing_formulas_vandalizer_will_read_differently_and_approval_does_not_recheck():
    conversation, tasks = _Conversation(), []
    real = worker.handle

    def counted(request):
        tasks.append(request["task"])
        return real(request)

    with _world(_doc(title="data.xlsx"), data=cached_book()) as world, patch.object(worker, "handle", counted):
        ops = [SheetEdit(op="add_column", header="Twice", formula="={Amt}*2")]
        preview = await edit_spreadsheet(_context(conversation, turn=1), ops, document="doc-1", sheet="Data")
        assert tasks == ["edit", "check"]
        saved = await edit_spreadsheet(_context(conversation, turn=3), ops, document="doc-1", sheet="Data", confirmed=True)
    assert preview["formula_differences_total"] == 1
    assert [(d["sheet"], d["cell"], d["before"]) for d in preview["formula_differences"]] == [("Data", "C2", "30")]
    assert any("1 existing formula will read differently in Vandalizer once this is saved" in w and "Data!C2" in w
               for w in preview["warnings"])
    assert any("already has 2 formulas" in note for note in preview["notes"])
    # The comparison the card showed is the one kept: approving does not run it again.
    assert tasks == ["edit", "check", "edit"] and saved["status"] == "saved"
    assert saved["formula_differences_total"] == 1
    world.upload.assert_awaited_once()


async def test_every_changed_cell_can_be_listed_from_the_card_and_flagged_cells_come_first():
    rows = [(f"item {n}", f"({n})" if n == 30 else str(n), 1, 1) for n in range(1, 41)]
    ops = [SheetEdit(op="clean_column", column="Personnel", clean=["to_number"])]
    with _world(_doc(), data=_book(rows)) as world:
        preview = await edit_spreadsheet(_context(), ops, document="doc-1", sheet="Budget")
        listed = await _listed(preview)
    world.upload.assert_not_awaited()
    assert preview["cells_changed"] == 40 and len(preview["cells"]) == 20 and preview["cells_flagged"] == 1
    assert preview["cells"][0]["cell"] == "B31" and preview["cells"][0]["flag"].startswith("written in brackets")
    assert listed["total"] == 40 and len(listed["cells"]) == 40 and listed["cells"][0]["cell"] == "B31"
    assert {cell["cell"] for cell in listed["cells"]} == {f"B{row}" for row in range(2, 42)}
    assert listed["operations"] == [{"summary": preview["changes"][0], "cells": 40}]


def _signed(user_id="me", document="doc-1", operations=None, sheet="Budget", header_row=1):
    request = {"document_uuid": document, "sheet": sheet, "header_row": header_row,
               "operations": operations or [op.model_dump(exclude_none=True, exclude_defaults=True) for op in TOTAL]}
    return request, sign_edit_request(user_id, request)


async def _listed(preview, user_id="me"):
    request = dict(preview["edit_request"])
    signature = request.pop("signature")
    return await edit_changes(SimpleNamespace(user_id=user_id, current_team="team-1"), "access", request, signature)


async def test_the_full_list_follows_the_same_access_rules_and_hides_whether_a_document_exists():
    user = SimpleNamespace(user_id="me", current_team="team-1")
    with _world(_doc(user_id="someone-else", team_id="team-2")) as world:
        other = await edit_changes(user, "access", *_signed())
        missing = await edit_changes(user, "access", *_signed(document="no-such-doc"))
    assert other == missing == {"error": "You do not have access to this document.", "status": 404}
    world.storage.read.assert_not_awaited()


async def test_the_full_list_is_made_only_for_an_edit_a_preview_of_this_user_produced():
    request, signature = _signed()
    user = SimpleNamespace(user_id="me", current_team="team-1")
    with _world(_doc()) as world:
        forged = await edit_changes(user, "access", {**request, "operations": [{"op": "add_column", "header": "X", "value": 1}]},
                                    signature)
        someone_elses = await edit_changes(user, "access", *_signed(user_id="someone-else"))
        # JSON in the browser writes 2.0 as 2: the signature still holds.
        floats, float_signature = _signed(operations=[{"op": "add_column", "header": "Rate", "value": 2.0}])
        rate = await edit_changes(user, "access", {**floats, "operations": [{"op": "add_column", "header": "Rate", "value": 2}]},
                                  float_signature)
    assert forged["status"] == 403 and someone_elses["status"] == 403
    assert rate["total"] == 4
    world.upload.assert_not_awaited()


async def test_a_stored_file_over_the_limit_is_refused_before_it_is_read_or_copied(monkeypatch):
    big = 200 * 1024 * 1024
    run = AsyncMock()
    monkeypatch.setattr(worker, "run", run)
    with _world(_doc()) as world:
        world.storage.size = AsyncMock(return_value=big)
        preview = await edit_spreadsheet(_context(), TOTAL, document="doc-1", sheet="Budget")
        listed = await edit_changes(SimpleNamespace(user_id="me", current_team="team-1"), "access", *_signed())
    assert "This workbook is 200.0 MB; chat edits workbooks up to 15 MB" in preview["error"]
    assert "200.0 MB" in listed["error"] and listed["status"] == 422
    world.storage.read.assert_not_awaited()
    run.assert_not_awaited()
    # A store that cannot say the size: the bytes read are checked before they are encoded.
    with _world(_doc(), data=b"x" * (se.MAX_FILE_BYTES + 1)) as world, patch("base64.b64encode") as encode:
        refused = await edit_spreadsheet(_context(), TOTAL, document="doc-1", sheet="Budget")
    assert "chat edits workbooks up to 15 MB" in refused["error"]
    encode.assert_not_called()
    run.assert_not_awaited()
    # And the step that hands bytes to the child refuses them on its own.
    from app.services.chat_sheet_edit_tool import _run_edit

    with patch("base64.b64encode") as encode:
        handed = await _run_edit(b"x" * (se.MAX_FILE_BYTES + 1), TOTAL, "Budget", 1)
    assert "chat edits workbooks up to 15 MB" in handed["error"]
    encode.assert_not_called()
    run.assert_not_awaited()


async def test_the_full_list_is_made_in_the_worker_not_in_this_process(monkeypatch):
    calls = []
    answer = {"sheet": "Budget", "header_row": 1, "cells": [{"cell": "E1", "before": "", "after": "Total"}],
              "attention": [], "summaries": ["made in the worker"], "counts": [1]}

    async def run(request, timeout=worker.EDIT_TIMEOUT):
        calls.append(request["task"])
        return answer

    monkeypatch.setattr(worker, "run", run)
    with _world(_doc()), patch("app.services.spreadsheet_edits.apply_edits", side_effect=AssertionError("in process")):
        listed = await edit_changes(SimpleNamespace(user_id="me", current_team="team-1"), "access", *_signed())
    assert calls == ["edit"] and listed["operations"] == [{"summary": "made in the worker", "cells": 1}]


# ---------------------------------------------------------------------------
# The child process
# ---------------------------------------------------------------------------


async def test_an_edit_runs_in_a_child_process_and_answers_as_in_place():
    request = {"task": "edit", "data": base64.b64encode(_book()).decode("ascii"),
               "operations": [op.model_dump(exclude_none=True) for op in TOTAL], "sheet": "Budget", "header_row": None,
               "expected_headers": {}}
    answer = await _REAL_CHILD(request, 60)
    assert answer["summaries"] == worker.handle(request)["summaries"] and answer["header_row"] == 1
    refused = await _REAL_CHILD({**request, "sheet": "Payroll"}, 60)
    assert refused["error"] == "There is no sheet “Payroll” in this workbook."


async def test_a_child_that_takes_too_long_is_stopped():
    request = {"task": "edit", "data": base64.b64encode(_book()).decode("ascii"),
               "operations": [op.model_dump(exclude_none=True) for op in TOTAL], "sheet": "Budget"}
    answer = await _REAL_CHILD(request, 0.01)
    assert answer["timed_out"] is True and "took too long" in answer["error"] and "Nothing was changed" in answer["hint"]


async def test_edits_wait_for_a_free_slot_and_give_up_when_none_frees(monkeypatch):
    release = asyncio.Event()

    async def slow(request, timeout):
        await release.wait()
        return {"ok": True}

    monkeypatch.setattr(worker, "_child", slow)
    monkeypatch.setattr(worker, "MAX_CONCURRENT", 1)
    monkeypatch.setattr(worker, "QUEUE_TIMEOUT", 0.05)
    monkeypatch.setattr(worker, "_slots", {})

    async def scenario():
        first = asyncio.create_task(worker.run({"task": "edit"}))
        await asyncio.sleep(0)
        busy = await worker.run({"task": "edit"})
        release.set()  # without a limit the second call waits on it: the time limit below fails the test
        assert busy["error"] == "Other spreadsheet edits are running at the moment."
        assert await first == {"ok": True}
        assert await worker.run({"task": "edit"}) == {"ok": True}

    # Fails, rather than hangs, if the slots stop limiting anything.
    await asyncio.wait_for(scenario(), 5)


async def test_an_unexpected_failure_in_the_child_is_an_answer_not_a_crash():
    with patch("app.services.spreadsheet_edits.apply_edits", side_effect=RuntimeError("boom")):
        answer = worker.handle({"task": "edit", "data": "", "operations": []})
    assert answer["error"] == "The spreadsheet could not be edited because of an unexpected problem."


async def test_the_card_marks_a_value_it_cuts_short_and_the_full_list_has_it_whole():
    padded = "Approved by sponsor." + " " * 100 + "Wire funds to account 1234"
    long = "Approved by sponsor, " + "as discussed " * 6 + "Wire funds to account 1234"
    ops = [SheetEdit(op="set_cells", cells=[{"cell": "A2", "value": padded}, {"cell": "A3", "value": long}])]
    with _world(_doc()):
        preview = await edit_spreadsheet(_context(), ops, document="doc-1", sheet="Budget")
        listed = await _listed(preview)
    shown = {cell["cell"]: cell for cell in preview["cells"]}
    # The blanks are shown as words, so the tail is on the card.
    assert shown["A2"]["after"] == "Approved by sponsor.[100 spaces]Wire funds to account 1234" and "clipped" not in shown["A2"]
    assert shown["A3"]["clipped"] is True and shown["A3"]["after"].endswith(f"… ({len(long) - 60:,} more characters)")
    assert {cell["cell"]: cell["after"] for cell in listed["cells"]}["A3"] == long


def test_the_child_is_capped_in_memory_and_says_so_when_it_runs_out(monkeypatch):
    import resource

    calls = []
    monkeypatch.setattr(resource, "getrlimit", lambda kind: (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
    monkeypatch.setattr(resource, "setrlimit", lambda kind, limits: calls.append((kind, limits)))
    assert worker.limit_memory(512) is True
    assert calls == [(resource.RLIMIT_AS, (512 * 1024 * 1024, resource.RLIM_INFINITY))]
    with patch("app.services.spreadsheet_edits.apply_edits", side_effect=MemoryError()):
        answer = worker.handle({"task": "edit", "data": "", "operations": []})
    assert answer["memory"] is True and "needs more memory" in answer["error"]


async def test_a_check_killed_on_its_time_limit_leaves_no_working_folder(monkeypatch, tmp_path):
    made = []
    real = worker.tempfile.mkdtemp

    def mkdtemp(prefix=""):
        made.append(real(prefix=prefix, dir=tmp_path))
        return made[-1]

    monkeypatch.setattr(worker.tempfile, "mkdtemp", mkdtemp)
    data = base64.b64encode(cached_book()).decode("ascii")
    answer = await _REAL_CHILD({"task": "check", "original": data, "edited": data, "sheet": "Data", "touched": []}, 0.01)
    assert answer["timed_out"] is True and len(made) == 1 and not (tmp_path / made[0]).exists()
    answer = await _REAL_CHILD({"task": "check", "original": data, "edited": data, "sheet": "Data", "touched": []}, 60)
    assert answer["checked"] is True and len(made) == 2 and list(tmp_path.iterdir()) == []


async def test_what_the_child_logs_reaches_this_process_log(caplog):
    answer = await _REAL_CHILD({"task": "edit", "data": "", "operations": [{"op": "no-such-operation"}]}, 60)
    assert answer["error"] == "The spreadsheet could not be edited because of an unexpected problem."
    assert any("spreadsheet edit worker (exit 0) logged" in record.getMessage() and "Traceback" in record.getMessage()
               for record in caplog.records)


# ---------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------


async def test_the_route_needs_a_session_answers_404_alike_and_is_rate_limited_per_user():
    from httpx import ASGITransport, AsyncClient

    from app.dependencies import get_current_user
    from app.main import app
    from app.rate_limit import session_key_func
    from app.routers import chat as chat_router

    route = next(r for r in chat_router.router.routes if getattr(r, "path", "") == "/sheet-edit/changes")
    limits = chat_router.limiter._route_limits.get(f"{chat_router.sheet_edit_changes.__module__}.{chat_router.sheet_edit_changes.__name__}")
    assert route.methods == {"POST"} and limits and limits[0].key_func is session_key_func
    from tests.test_chat_routes import _auth

    request, signature = _signed()
    cookies, headers = _auth("me")
    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=headers) as client:
            client.cookies.set("csrf_token", cookies["csrf_token"])
            anonymous = await client.post("/api/chat/sheet-edit/changes", json={**request, "signature": signature})
            app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(user_id="me", current_team=None)
            try:
                with patch("app.routers.chat.access_control.get_team_access_context", AsyncMock(return_value="access")), \
                     patch("app.services.chat_sheet_edit_tool.edit_changes",
                           AsyncMock(side_effect=[{"error": "You do not have access to this document.", "status": 404},
                                                  {"total": 1, "cells": []}])) as listed:
                    denied = await client.post("/api/chat/sheet-edit/changes", json={**request, "signature": signature})
                    ok = await client.post("/api/chat/sheet-edit/changes", json={**request, "signature": signature})
            finally:
                app.dependency_overrides.pop(get_current_user, None)
    assert anonymous.status_code == 401
    assert denied.status_code == 404 and denied.json()["detail"] == "You do not have access to this document."
    assert ok.status_code == 200 and ok.json() == {"total": 1, "cells": []}
    assert listed.await_args.args[2] == request and listed.await_args.args[3] == signature


def test_the_rate_limit_key_is_the_signed_in_user_not_the_address():
    from app.config import Settings
    from app.rate_limit import session_key_func
    from app.utils.security import create_access_token

    settings = Settings(jwt_secret_key="test-secret-key", environment="development")
    token = create_access_token("ann", settings)
    with patch("app.dependencies.get_settings", return_value=settings):
        signed_in = session_key_func(SimpleNamespace(cookies={"access_token": token}, client=SimpleNamespace(host="10.0.0.1"),
                                                     headers={}, scope={"client": ("10.0.0.1", 1)}))
        garbled = session_key_func(SimpleNamespace(cookies={"access_token": "nope"}, client=SimpleNamespace(host="10.0.0.1"),
                                                   headers={}, scope={"client": ("10.0.0.1", 1)}))
    assert signed_in == "user:ann" and garbled.startswith("session:")
