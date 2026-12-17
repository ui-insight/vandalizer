"""Chat schemas for request/response validation."""

from typing import Optional

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str
    client_timezone: Optional[str] = Field(default=None, max_length=100)
    retry: bool = False
    page_approval: Optional[str] = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    # An approval card's button: the tool call id of the preview it approves
    # or cancels. Only that action may run this turn (approval_scope).
    approval_for: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9_\-:.]{1,128}$")
    decline_for: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9_\-:.]{1,128}$")
    # Omitted: retain the conversation's pinned Skill. Null: remove it.
    skill_uuid: Optional[str] = None
    skill_version: Optional[str] = None
    activity_id: Optional[str] = None
    document_uuids: list[str] = []
    folder_uuids: list[str] = []
    model: Optional[str] = None
    knowledge_base_uuid: Optional[str] = None
    # Several knowledge bases in one turn. Retrieval fans out across them and
    # merges the results; ``knowledge_base_uuid`` remains for single-KB
    # callers and is folded in when both are sent.
    knowledge_base_uuids: list[str] = []
    # Scope chat to a project's implicit KB. Access is governed by project
    # membership; resolves to the project's hidden kb_uuid server-side.
    project_uuid: Optional[str] = None
    include_onboarding_context: bool = False
    is_first_session: bool = False
    run_demo: bool = False
    # The chat page found the Vandalizer browser extension (chat_browser_tools).
    browser_available: bool = False


class BrowserResultRequest(BaseModel):
    tool_call_id: str = Field(pattern=r"^[A-Za-z0-9_\-:.]{1,128}$")
    result: dict


class AddLinkRequest(BaseModel):
    link: str
    current_activity_id: Optional[str] = None


class ChatHistoryResponse(BaseModel):
    messages: list[dict]
    url_attachments: list[dict] = []
    file_attachments: list[dict] = []


class ChatDownloadRequest(BaseModel):
    content: str
    format: str = "txt"


class TruncateContextRequest(BaseModel):
    conversation_uuid: str
    cutoff_index: int = 0


class CompactContextRequest(BaseModel):
    conversation_uuid: str


class ClearContextRequest(BaseModel):
    conversation_uuid: str


class QueueMessageRequest(BaseModel):
    conversation_uuid: str
    message: str


class StopTurnRequest(BaseModel):
    conversation_uuid: str


class MemoryPauseRequest(BaseModel):
    paused: bool


class SheetEditChangesRequest(BaseModel):
    """An ``edit_spreadsheet`` preview's edit, to list every cell it changes (#1294)."""

    document_uuid: str = Field(min_length=1, max_length=64)
    # Validated as spreadsheet_edits.SheetEdit by the service; kept loose here
    # so this module does not import the edit code.
    operations: list[dict] = Field(min_length=1, max_length=20)
    sheet: Optional[str] = Field(default=None, max_length=200)
    header_row: Optional[int] = Field(default=None, ge=1, le=1_048_576)
    # From the preview: the edit is listed only as a preview of this user produced it.
    signature: str = Field(min_length=1, max_length=128)
