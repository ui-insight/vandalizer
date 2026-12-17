"""The ``edit_spreadsheet`` chat tool saves only what was approved, where the user may (#1294).

Feedback: "I wish the tool had a way to create or directly modify the
spreadsheets rather than having to introduce coding myself." These cover the
approval handshake, who may edit what and where the result goes, and that the
stored original is never written.
"""

import base64
import io
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import openpyxl
import pytest

from app.services import assistant_capabilities, chat_tools, llm_service
from app.services.chat_sheet_edit_tool import edit_spreadsheet
from app.services.spreadsheet_edits import SheetEdit
from tests.test_chat_table_tool import _library
from tests.test_spreadsheet_edits import _book

TOTAL = [SheetEdit(op="add_column", header="Total", formula="={Personnel}+{Fringe}+{Travel}")]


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
    assert result["changes"] == [
        "Sheet “Budget”: add column E “Total” with the formula =B2+C2+D2 (adjusted for each row) in rows 2–4"
    ]
    assert result["cells_changed"] == 4 and result["cells"][1] == {"cell": "E2", "before": "", "after": "=B2+C2+D2", "kind": "formula"}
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
    assert "save it as a new file in the user's root folder" in preview["preview"]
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
    assert "a new file in the folder “Proposals”, beside the original" in preview["preview"]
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
