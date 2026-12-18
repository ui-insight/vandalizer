"""A large spreadsheet attached to a chat: where its whole text lives (#1291).

The upload keeps the first 50,000 characters for the model and the whole
sheet in ``FileAttachment.table_text`` for ``query_table``. That field can be
megabytes, so it must stay in the database: never in an API response, never
loaded with the conversation's attachments, read only when a turn computes
over the sheet, and deleted with the conversation.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_chat_attachment_table_text_mongodb.py
"""

import datetime
import io
import os
from types import SimpleNamespace

import openpyxl
import pytest
from httpx import ASGITransport, AsyncClient

from app.models.chat import ChatConversation, FileAttachment, FileAttachmentView
from app.services.chat_table_tool import attachment_tables, run_query, stored_table_text

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]

ROWS = 4000
LAST = f"AW-{ROWS:05d}"


def _workbook() -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Awards"
    sheet.append(["Award", "Department", "Amount"])
    for number in range(1, ROWS + 1):
        sheet.append([f"AW-{number:05d}", ("Biology", "Chemistry", "Physics")[number % 3], 100 + number])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _user():
    return SimpleNamespace(
        id="fake-id", user_id="sheet-user", email="sheet-user@example.com", name="Sheet User", is_admin=False,
        is_examiner=False, current_team=None, is_demo_user=False, token_version=0, demo_status=None,
        organization_id=None,
    )


async def _upload() -> dict:
    from app.dependencies import get_current_user
    from app.main import app

    app.dependency_overrides[get_current_user] = _user
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            response = await http.post(
                "/api/chat/add-document",
                files={"files": ("awards.xlsx", _workbook(),
                                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                cookies={"csrf_token": "t"}, headers={"X-CSRF-Token": "t"},
            )
            assert response.status_code == 200, response.text
            uploaded = response.json()
            history = await http.get(f"/api/chat/history/{uploaded['conversation_uuid']}")
            assert history.status_code == 200, history.text
            return {"uploaded": uploaded, "upload_text": response.text, "history_text": history.text}
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_the_upload_keeps_the_whole_sheet_and_no_response_carries_it(mongo_client):
    result = await _upload()
    raw = await FileAttachment.get_motor_collection().find_one({"filename": "awards.xlsx"})
    # Stored: the model's copy is cut, the table tool's copy is whole.
    assert raw["content"].endswith("[Content truncated...]") and LAST not in raw["content"]
    assert LAST in raw["table_text"] and len(raw["table_text"]) > len(raw["content"])
    # Neither the upload response nor the conversation's history carries it.
    for text in (result["upload_text"], result["history_text"]):
        assert "table_text" not in text and LAST not in text
    assert [a["filename"] for a in result["uploaded"]["attachments"]] == ["awards.xlsx"]


async def test_a_conversations_attachments_load_without_the_whole_sheet(mongo_client):
    result = await _upload()
    conversation = await ChatConversation.find_one(ChatConversation.uuid == result["uploaded"]["conversation_uuid"])
    attachments = await conversation.get_file_attachments()
    assert len(attachments) == 1 and isinstance(attachments[0], FileAttachmentView)
    attachment = attachments[0]
    assert not hasattr(attachment, "table_text") and LAST not in str(attachment.model_dump())
    assert attachment.filename == "awards.xlsx" and attachment.content.endswith("[Content truncated...]")
    assert "table_text" not in attachment.to_dict()

    # The table tool reads it by id when it computes, and then covers every row.
    assert LAST in (await stored_table_text(attachment.id))
    deps = SimpleNamespace(attachment_names=[attachment.filename], attachment_texts=[attachment.content],
                           attachment_ids=[attachment.id], attachment_table_texts=[], table_cache={})
    tables = (await attachment_tables(deps))["awards.xlsx"]
    counted = run_query(tables, "aggregate", function="count")
    summed = run_query(tables, "aggregate", function="sum", column="Amount")
    assert counted["value"] == str(ROWS) and "incomplete" not in counted
    assert summed["value"] == str(sum(100 + n for n in range(1, ROWS + 1)))

    # Without the id (or if the read fails) it computes over the cut copy and says so.
    cut = SimpleNamespace(attachment_names=[attachment.filename], attachment_texts=[attachment.content],
                          attachment_ids=[], attachment_table_texts=[], table_cache={})
    partial = run_query((await attachment_tables(cut))["awards.xlsx"], "aggregate", function="count")
    assert partial.get("incomplete") and int(partial["value"]) < ROWS
    assert await stored_table_text(None) is None


async def test_a_small_attachment_has_no_second_copy(mongo_client):
    attachment = FileAttachment(filename="small.csv", content="A,B\n1,2\n", file_type=".csv", user_id="sheet-user")
    await attachment.insert()
    assert await stored_table_text(attachment.id) is None


async def test_retention_deletes_an_old_conversations_attachments_with_it(mongo_client):
    now = datetime.datetime.now(tz=datetime.timezone.utc)

    async def conversation(uuid: str, created_at: datetime.datetime) -> tuple[ChatConversation, FileAttachment]:
        attachment = FileAttachment(filename=f"{uuid}.xlsx", content="cut", table_text="the whole sheet",
                                    file_type=".xlsx", user_id="sheet-user")
        await attachment.insert()
        chat = ChatConversation(title=uuid, uuid=uuid, user_id="sheet-user", file_attachments=[attachment.id],
                                created_at=created_at, updated_at=created_at)
        await chat.insert()
        return chat, attachment

    _old_chat, old_file = await conversation("old-conversation", now - datetime.timedelta(days=400))
    _new_chat, new_file = await conversation("new-conversation", now - datetime.timedelta(days=5))
    stray = FileAttachment(filename="unattached.xlsx", content="x", user_id="sheet-user")
    await stray.insert()

    # The chat step of tasks.retention.cleanup_ancillary: each batch's
    # messages, attachments and list entries, then its conversations
    # (tests/test_retention_tasks.py covers that order).
    from app.tasks.retention_tasks import _purge_conversations

    cutoff = now - datetime.timedelta(days=365)
    first = await _purge_conversations(cutoff)
    assert first["file attachments"] == 1 and first["conversations"] == 1
    assert await _purge_conversations(cutoff) == {}

    assert await ChatConversation.find_one(ChatConversation.uuid == "old-conversation") is None
    assert await FileAttachment.get(old_file.id) is None
    # A conversation inside the retention window keeps its file; so does a file no old conversation lists.
    assert await ChatConversation.find_one(ChatConversation.uuid == "new-conversation") is not None
    assert (await FileAttachment.get(new_file.id)).table_text == "the whole sheet"
    assert await FileAttachment.get(stray.id) is not None
