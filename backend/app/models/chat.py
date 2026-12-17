"""Chat models  - ChatMessage, FileAttachment, UrlAttachment, ChatConversation."""

import datetime
from enum import Enum
from typing import Optional

from beanie import Document, PydanticObjectId
from pydantic import BaseModel, ConfigDict, Field
from app.schemas.skills import SkillSnapshot
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)


class ChatRole(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


# Replay-time micro-compaction (uplift plan Phase 3): old read-tool results
# are replaced with this marker when the conversation nears its context
# budget. Replay-only — the stored segments (and the UI/audit trail) keep the
# full payloads. The agentic system prompt tells the model it can re-run the
# tool if it needs the data again.
CLEARED_TOOL_RESULT_MARKER = "[Old tool result content cleared]"


def wrap_queued_user_message(text: str) -> str:
    """Frame a mid-run queued user message for the model (uplift plan
    Phase 10). Used identically at live-injection time (llm_service history
    processor) and at replay time (queued_user segments below), so what the
    model sees is byte-stable across turns — which also keeps the prompt
    cache intact."""
    return (
        "[The user sent this message while you were working. Address it as "
        "part of your current reply.]\n" + text
    )
# A selection can expand to a lot of documents — folder expansion alone allows
# 500 per folder — and this is written on every turn. Past this the record says
# so rather than growing without bound.
MAX_RECORDED_SOURCE_DOCUMENTS = 500


def _cap_source_documents(docs: Optional[list[dict]]) -> Optional[list[dict]]:
    """Bound what one turn records, saying so rather than silently dropping."""
    if not docs:
        return None
    if len(docs) <= MAX_RECORDED_SOURCE_DOCUMENTS:
        return docs
    kept = docs[:MAX_RECORDED_SOURCE_DOCUMENTS]
    return [*kept, {"truncated": len(docs) - MAX_RECORDED_SOURCE_DOCUMENTS}]


class ChatMessage(Document):
    role: ChatRole
    message: str
    active_skill: Optional[SkillSnapshot] = None
    thinking: Optional[str] = None
    thinking_duration: Optional[float] = None
    tool_calls: Optional[list[dict]] = None
    tool_results: Optional[list[dict]] = None
    segments: Optional[list[dict]] = None
    citations: Optional[list[dict]] = None
    # Dollar amounts / percentages in a KB answer that no retrieved snippet
    # states — likely recalled from the model's memory, which can predate the
    # current regulation. Chat shows them under the answer.
    unsupported_figures: Optional[list[str]] = None
    # Figures the answer calculated from ones the sources state, each with its
    # formula: {"figure": "$131,560", "formula": "52% × $253,000 = $131,560"}.
    calculated_figures: Optional[list[dict]] = None
    # Sentences that conclude a rule from the sources' silence (#1012).
    silence_inferences: Optional[list[str]] = None
    # Set on a turn that ended early: "stopped" when the user pressed Stop,
    # "connection" when the stream died (disconnect, error, tool budget). The
    # chat shows which, so a reopened transcript doesn't call a Stop a failure.
    interruption: Optional[str] = None
    # Sources a KB answer cites for text they don't contain — the cited snippet
    # shares almost none of the words the answer attributes to it. Chat shows
    # them under the answer.
    unsupported_citations: Optional[list[str]] = None
    # Each cited claim of a KB answer checked against the passage it cites
    # (see chat_claim_check): ``{version, claims: [{claim, citations, status,
    # reason, quote?}], summary}``. The UI marks a chip whose claim the
    # passage does not state.
    claim_checks: Optional[dict] = None
    # A KB answer checked against every passage the model saw, and repaired
    # where both checkers found a sentence contradicted or a point left out
    # (see chat_answer_repair): ``{version, outcome, sentences, checks,
    # repair?, original_answer?}``. ``message`` is the repaired answer when
    # outcome is "repaired".
    answer_check: Optional[dict] = None
    # An attached-document answer's page references pointed at the pages
    # that hold what they cite, and its uncited claims given theirs (see
    # doc_page_citations): ``{version, kind, refs, checked, kept, repointed,
    # unresolved, attached, changed, seconds, ...}``. ``message`` is the
    # answer after the step.
    page_citations: Optional[dict] = None
    # A knowledge-base answer's uncited claims given the passages that hold
    # them (see kb_citation_attach): ``{version, kind, claims, attached,
    # ambiguous, no_passage, checker_picks, by_checker, changed, seconds}``.
    # ``message`` is the answer after the step.
    kb_citation_attach: Optional[dict] = None
    # Dates, dollar amounts and percentages in an answer that searched the web
    # which no page read states — taken from a search snippet or from memory.
    # Chat shows them under the answer; a later turn that reads the cited page
    # checks them for a silent correction (web_answer_grounding).
    unconfirmed_web_facts: Optional[list[str]] = None
    # User turns sent by an approval card's button: the preview tool call id
    # the card approved or cancelled, so each card's history is its own.
    approval_for: Optional[str] = None
    decline_for: Optional[str] = None
    # The documents in scope when this turn was asked: ``{uuid, title}`` each,
    # plus ``{"truncated": n}`` as a final entry if the selection was larger
    # than we record.
    #
    # Titles are stored alongside the uuids deliberately. The point of the
    # record is to be readable later, and a uuid stops resolving the moment the
    # document is deleted — which is exactly when someone wants to know what an
    # old answer was based on. Both are already in hand when the router
    # authorizes the selection, so this costs no extra lookups.
    source_documents: Optional[list[dict]] = None
    created_at: datetime.datetime = Field(default_factory=datetime.datetime.now)

    class Settings:
        name = "chat_message"

    def to_dict(self) -> dict:
        d: dict[str, object] = {"role": self.role.value, "content": self.message}
        if self.active_skill:
            d["active_skill"] = self.active_skill.model_dump()
        if self.thinking:
            d["thinking"] = self.thinking
        if self.thinking_duration is not None:
            d["thinking_duration"] = self.thinking_duration
        if self.tool_calls:
            d["tool_calls"] = self.tool_calls
        if self.tool_results:
            d["tool_results"] = self.tool_results
        if self.segments:
            d["segments"] = self.segments
        if self.citations:
            d["citations"] = self.citations
        if self.unsupported_figures:
            d["unsupported_figures"] = self.unsupported_figures
        if self.calculated_figures:
            d["calculated_figures"] = self.calculated_figures
        if self.silence_inferences:
            d["silence_inferences"] = self.silence_inferences
        if self.interruption:
            d["interruption"] = self.interruption
        if self.unsupported_citations:
            d["unsupported_citations"] = self.unsupported_citations
        if self.claim_checks:
            d["claim_checks"] = self.claim_checks
        if self.answer_check:
            d["answer_check"] = self.answer_check
        if self.page_citations:
            d["page_citations"] = self.page_citations
        if self.kb_citation_attach:
            d["kb_citation_attach"] = self.kb_citation_attach
        if self.unconfirmed_web_facts:
            d["unconfirmed_web_facts"] = self.unconfirmed_web_facts
        if self.approval_for:
            d["approval_for"] = self.approval_for
        if self.decline_for:
            d["decline_for"] = self.decline_for
        if self.source_documents:
            d["source_documents"] = self.source_documents
        return d

    def to_model_messages(
        self, cleared_tool_call_ids: frozenset[str] | set[str] = frozenset(),
    ) -> list[ModelMessage]:
        """Reconstruct pydantic-ai messages for this stored chat message.

        Assistant turns may expand into multiple messages when tool calls were
        made: the original ModelResponse (text + ToolCallParts), followed by a
        ModelRequest of ToolReturnParts, then any subsequent ModelResponse
        chunks. Walking ``segments`` preserves the interleaved order so the
        model sees real tool results on the next turn instead of fabricating
        them from its own prior text.

        Tool results whose call id is in ``cleared_tool_call_ids`` replay as
        ``CLEARED_TOOL_RESULT_MARKER`` instead of their stored content
        (micro-compaction; the ToolCallPart/ToolReturnPart pairing stays
        intact so the API never sees an orphaned tool call).
        """
        if self.role == ChatRole.USER:
            return [ModelRequest(parts=[UserPromptPart(content=self.message)])]
        if self.role == ChatRole.SYSTEM:
            return [ModelRequest(parts=[SystemPromptPart(content=self.message)])]
        if self.role != ChatRole.ASSISTANT:
            return [ModelRequest(parts=[UserPromptPart(content=self.message)])]

        if not self.segments:
            if self.message:
                return [ModelResponse(parts=[TextPart(content=self.message)])]
            return []

        messages: list[ModelMessage] = []
        response_parts: list = []
        request_parts: list = []

        def flush_response() -> None:
            if response_parts:
                messages.append(ModelResponse(parts=list(response_parts)))
                response_parts.clear()

        def flush_request() -> None:
            if request_parts:
                messages.append(ModelRequest(parts=list(request_parts)))
                request_parts.clear()

        for seg in self.segments:
            kind = seg.get("kind")
            if kind == "text":
                flush_request()
                content = seg.get("content", "")
                if content:
                    response_parts.append(TextPart(content=content))
            elif kind == "tool_call":
                flush_request()
                call = seg.get("call", {})
                call_id = call.get("tool_call_id") or ""
                if not call_id:
                    continue
                response_parts.append(ToolCallPart(
                    tool_name=call.get("tool_name", ""),
                    args=call.get("args", {}),
                    tool_call_id=call_id,
                ))
            elif kind == "tool_result":
                flush_response()
                result = seg.get("result", {})
                call_id = result.get("tool_call_id") or ""
                if not call_id:
                    continue
                content = result.get("content", "")
                if call_id in cleared_tool_call_ids:
                    content = CLEARED_TOOL_RESULT_MARKER
                request_parts.append(ToolReturnPart(
                    tool_name=result.get("tool_name", ""),
                    content=content,
                    tool_call_id=call_id,
                ))
            elif kind == "queued_user":
                # A message the user sent mid-turn (Phase 10). It was
                # injected into the request alongside that batch's tool
                # returns, so it replays in exactly that position.
                flush_response()
                content = seg.get("content", "")
                if content:
                    request_parts.append(UserPromptPart(
                        content=wrap_queued_user_message(content)
                    ))

        flush_response()
        flush_request()
        return messages


#: The most of a spreadsheet's text kept for ``FileAttachment.table_text``.
MAX_ATTACHMENT_TABLE_TEXT = 2_000_000


class FileAttachment(Document):
    filename: str
    file_type: Optional[str] = None
    content: str = ""
    # A spreadsheet's whole extracted text when ``content`` was cut on upload
    # (50,000 characters): ``query_table`` computes over this, so a total
    # covers every row. Up to 2,000,000 characters, so it is never loaded with
    # the attachment (``ChatConversation.get_file_attachments`` leaves it out)
    # and never sent to the model or the browser: ``chat_table_tool`` reads it
    # by id when a turn computes over the sheet.
    table_text: Optional[str] = None
    created_at: datetime.datetime = Field(default_factory=datetime.datetime.now)
    user_id: str

    class Settings:
        name = "file_attachment"

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "filename": self.filename,
            "file_type": self.file_type,
            "content": self.content,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "user_id": self.user_id,
        }


class FileAttachmentView(BaseModel):
    """A ``FileAttachment`` as chat reads it: every field but ``table_text``."""

    model_config = ConfigDict(populate_by_name=True)

    id: PydanticObjectId = Field(alias="_id")
    filename: str
    file_type: Optional[str] = None
    content: str = ""
    created_at: datetime.datetime = Field(default_factory=datetime.datetime.now)
    user_id: str = ""

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "filename": self.filename,
            "file_type": self.file_type,
            "content": self.content,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "user_id": self.user_id,
        }


class UrlAttachment(Document):
    url: str
    title: Optional[str] = None
    content: Optional[str] = None
    created_at: datetime.datetime = Field(default_factory=datetime.datetime.now)
    user_id: str

    class Settings:
        name = "url_attachment"

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "url": self.url,
            "title": self.title,
            "content": self.content,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "user_id": self.user_id,
        }


class ChatConversation(Document):
    uuid: str
    title: str
    user_id: str
    team_id: Optional[str] = None
    is_first_session: bool = False
    active_skill: Optional[SkillSnapshot] = None
    # Set once a certification tool runs in this chat. From then on its turns
    # are metered as "certification_chat", which a trial account's own token
    # budget doesn't count (see trial_budget.BUDGET_EXEMPT_FEATURES).
    is_certification: bool = False
    # The outside reference sources (MCP servers, by name) this chat has
    # used, oldest first. Later turns start with the most recent of them
    # open, as many as fit (chat_mcp_tools).
    mcp_sources_open: list[str] = []
    # Set when the chat was opened from a catalog evaluation invite: its turns
    # carry the evaluation interview and the evaluation tools.
    catalog_evaluation_uuid: Optional[str] = None
    messages: list[PydanticObjectId] = []
    file_attachments: list[PydanticObjectId] = []
    url_attachments: list[PydanticObjectId] = []
    created_at: datetime.datetime = Field(default_factory=datetime.datetime.now)
    updated_at: datetime.datetime = Field(default_factory=datetime.datetime.now)

    # What was attached when the latest turn was asked — the library
    # documents and folders as selected (folders not expanded) and the
    # knowledge bases — so reopening the conversation re-attaches them. None
    # means not recorded (conversations from before this existed), which the
    # history route tells apart from "nothing was attached".
    scope_document_uuids: Optional[list[str]] = None
    scope_folder_uuids: Optional[list[str]] = None
    scope_knowledge_base_uuids: Optional[list[str]] = None

    # Context management
    context_mode: str = "full"  # "full" | "truncated" | "compacted"
    context_cutoff_index: int = 0
    compact_summary: Optional[str] = None

    # Usage anchor for cheap context estimation (uplift plan Phase 2).
    # Stamped after each successful turn: the provider-reported context size
    # of that turn's final model request (input + cache read/write + output),
    # and the stored-message count at stamping time. The next turn's size is
    # then anchor + rough(new user message) — no tokenizer pass over history.
    # message_count mismatch (or 0 anchor) means "anchor stale, fall back to
    # token counting"; truncate/compact/clear endpoints reset these.
    last_context_tokens: int = 0
    last_context_message_count: int = -1

    # Mid-run message queue (uplift plan Phase 10). Messages the user typed
    # while a turn was streaming; chat_stream drains this atomically before
    # each model request and injects them into the running turn. Entries:
    # {"text": str, "ts": iso timestamp}.
    queued_messages: list[dict] = []

    # Set by POST /api/chat/stop just before the client aborts the stream, so
    # the cancelled turn is recorded as the user's Stop rather than a dropped
    # connection. Cleared when the next turn starts.
    stop_requested: bool = False

    # Latest task checklist from update_plan (uplift plan Phase 8), persisted
    # so a follow-up turn and a page reload resume the same visible plan.
    # Each entry: {"content", "active_form", "status"}.
    active_plan: Optional[list[dict]] = None

    # Resumable usage-limit hits (uplift plan Phase 5). When a turn stops at
    # the per-turn tool budget, resume_pending arms a one-shot "resume
    # directly, no recap" reminder for the next turn (the frontend offers a
    # Continue button). resume_attempts counts consecutive limit hits so a
    # task that can't finish in 3 continuations stops being offered one;
    # reset on any successfully completed turn.
    resume_attempts: int = 0
    resume_pending: bool = False

    # Auto-compaction circuit breaker (uplift plan Phase 4). Consecutive
    # failed auto-compact attempts; at 3 the trigger stops retrying (Claude
    # Code once measured 1,279 sessions burning ~250K calls/day on a hopeless
    # compact loop). Reset to 0 on any successful compaction.
    consecutive_autocompact_failures: int = 0

    # Replay-time micro-compaction boundary (uplift plan Phase 3). Compactable
    # tool results in messages BEFORE this index replay as
    # CLEARED_TOOL_RESULT_MARKER. Monotonic — it only advances (chat_service
    # moves it when the context estimate crosses the trigger), so the replayed
    # prefix stays byte-stable between advances and the provider prompt cache
    # keeps hitting.
    tool_results_cleared_before: int = 0

    # Write-tool confirmation handshake. Each entry is
    # {"fp": <fingerprint>, "turn": <message-count when armed>, "tool": <name>}.
    # A write tool only executes when a matching entry was armed on an EARLIER
    # turn, so the agent cannot self-confirm a mutation within a single turn —
    # a real user message must intervene. See chat_tools._confirm_gate.
    pending_confirmations: list[dict] = []

    # Sites the person approved for the browser tools after the request
    # review asked (browser_policy). Approved once per conversation.
    browser_approved_sites: list[str] = []

    class Settings:
        name = "chat_conversation"
        indexes = [
            "uuid",
            "user_id",
            "team_id",
            [("user_id", 1), ("updated_at", -1)],
            [("team_id", 1), ("updated_at", -1)],
        ]

    async def add_message(
        self,
        role: ChatRole,
        content: str,
        thinking: Optional[str] = None,
        thinking_duration: Optional[float] = None,
        tool_calls: Optional[list[dict]] = None,
        tool_results: Optional[list[dict]] = None,
        segments: Optional[list[dict]] = None,
        citations: Optional[list[dict]] = None,
        source_documents: Optional[list[dict]] = None,
        unsupported_figures: Optional[list[str]] = None,
        silence_inferences: Optional[list[str]] = None,
        interruption: Optional[str] = None,
        calculated_figures: Optional[list[dict]] = None,
        unsupported_citations: Optional[list[str]] = None,
        claim_checks: Optional[dict] = None,
        answer_check: Optional[dict] = None,
        page_citations: Optional[dict] = None,
        kb_citation_attach: Optional[dict] = None,
        unconfirmed_web_facts: Optional[list[str]] = None,
        approval_for: Optional[str] = None,
        decline_for: Optional[str] = None,
    ) -> ChatMessage:
        msg = ChatMessage(
            role=role,
            message=content,
            active_skill=self.active_skill,
            thinking=thinking or None,
            thinking_duration=thinking_duration,
            tool_calls=tool_calls or None,
            tool_results=tool_results or None,
            segments=segments or None,
            citations=citations or None,
            unsupported_figures=unsupported_figures or None,
            calculated_figures=calculated_figures or None,
            silence_inferences=silence_inferences or None,
            interruption=interruption or None,
            unsupported_citations=unsupported_citations or None,
            claim_checks=claim_checks or None,
            answer_check=answer_check or None,
            page_citations=page_citations or None,
            kb_citation_attach=kb_citation_attach or None,
            unconfirmed_web_facts=unconfirmed_web_facts or None,
            approval_for=approval_for or None,
            decline_for=decline_for or None,
            source_documents=_cap_source_documents(source_documents),
        )
        await msg.insert()
        if msg.id is None:
            raise RuntimeError("Inserted chat message has no database ID")
        self.messages.append(msg.id)
        self.updated_at = datetime.datetime.now()
        await self.save()
        return msg

    async def get_messages(self) -> list[dict]:
        msgs = await ChatMessage.find({"_id": {"$in": self.messages}}).to_list()
        order = {mid: i for i, mid in enumerate(self.messages)}
        msgs.sort(key=lambda m: order.get(m.id, 0) if m.id is not None else 0)
        return [m.to_dict() for m in msgs]

    def _cleared_tool_call_ids(
        self, msgs: list["ChatMessage"], compactable_tools: frozenset[str] | set[str],
    ) -> set[str]:
        """Tool-call ids whose results replay as the cleared marker.

        A result is cleared when its message sits before the persisted
        ``tool_results_cleared_before`` boundary AND its tool is compactable
        (read-type, safely re-runnable — never write-tool previews, which the
        confirm gate replays verbatim). Floor: the single most recent
        compactable result in the whole conversation is always kept, so the
        model retains at least one concrete result to ground on even when
        every result is old.
        """
        boundary = self.tool_results_cleared_before or 0
        if boundary <= 0 or not compactable_tools:
            return set()

        last_compactable_id: str | None = None
        for m in msgs:
            for seg in (m.segments or []):
                if seg.get("kind") != "tool_result":
                    continue
                r = seg.get("result", {})
                if r.get("tool_name") in compactable_tools and r.get("tool_call_id"):
                    last_compactable_id = r["tool_call_id"]

        cleared: set[str] = set()
        for i, m in enumerate(msgs):
            if i >= boundary:
                break
            for seg in (m.segments or []):
                if seg.get("kind") != "tool_result":
                    continue
                r = seg.get("result", {})
                call_id = r.get("tool_call_id")
                if (
                    call_id
                    and call_id != last_compactable_id
                    and r.get("tool_name") in compactable_tools
                ):
                    cleared.add(call_id)
        return cleared

    async def to_model_messages(
        self, compactable_tools: frozenset[str] | set[str] | None = None,
    ) -> list[ModelMessage]:
        msgs = await ChatMessage.find({"_id": {"$in": self.messages}}).to_list()
        order = {mid: i for i, mid in enumerate(self.messages)}
        msgs.sort(key=lambda m: order.get(m.id, 0) if m.id is not None else 0)

        result: list[ModelMessage] = []

        # When context has been compacted, prepend the summary
        if self.context_mode == "compacted" and self.compact_summary:
            result.append(ModelRequest(parts=[SystemPromptPart(
                content=f"Previous conversation summary:\n{self.compact_summary}"
            )]))

        cleared_ids = (
            self._cleared_tool_call_ids(msgs, compactable_tools)
            if compactable_tools
            else set()
        )

        # Only include messages from the cutoff index onward
        if self.context_mode in ("truncated", "compacted") and self.context_cutoff_index > 0:
            active_msgs = msgs[self.context_cutoff_index:]
        else:
            active_msgs = msgs

        for m in active_msgs:
            result.extend(m.to_model_messages(cleared_tool_call_ids=cleared_ids))
        return result

    async def get_file_attachments(self) -> list["FileAttachmentView"]:
        """This conversation's attached files, without ``table_text``.

        Every chat turn and every history request reads these; a
        spreadsheet's whole text (megabytes) is left in the database until
        ``query_table`` needs it.
        """
        if not self.file_attachments:
            return []
        return await FileAttachment.find(
            {"_id": {"$in": self.file_attachments}}, projection_model=FileAttachmentView,
        ).to_list()

    async def get_url_attachments(self) -> list[UrlAttachment]:
        if not self.url_attachments:
            return []
        return await UrlAttachment.find(
            {"_id": {"$in": self.url_attachments}}
        ).to_list()

    def generate_title(self) -> None:
        """Set title from conversation title, truncated to 50 chars."""
        if self.title and len(self.title) > 50:
            self.title = self.title[:50] + "..."
