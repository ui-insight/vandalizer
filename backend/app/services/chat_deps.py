"""Dependency dataclass for agentic chat tools."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Optional

from app.models.user import User
from app.services.access_control import TeamAccessContext

if TYPE_CHECKING:
    from app.models.chat import ChatConversation


@dataclass
class AgenticChatDeps:
    """Dependencies injected into agentic chat tools via pydantic-ai RunContext.

    Constructed once per chat request in the router, then passed through
    ``agent.iter(… deps=deps)`` so every tool call receives the same
    pre-authorised context.
    """

    user: User
    user_id: str
    team_id: Optional[str]
    team_access: TeamAccessContext
    organization_id: Optional[str]
    system_config_doc: dict
    model_name: str
    context_document_uuids: list[str] = field(default_factory=list)
    # Files read with get_document_text this turn. With the attached files,
    # these are what a Page saved this turn records as its sources.
    documents_read: list[str] = field(default_factory=list)
    active_kb_uuid: Optional[str] = None
    # The project the user is chatting "inside", if any. Project tools
    # (run_pin_on_project, list_project_documents, pin/unpin, set_status) resolve
    # the project from here. Existing tools ignore it — they range the whole
    # workspace regardless, by design.
    active_project_uuid: Optional[str] = None
    # Capabilities switched off for this person (their own choice plus the
    # admin's limit); each tool's prepare hook withholds its tools.
    capabilities_off: frozenset[str] = frozenset()
    # The chat page found the Vandalizer browser extension, so the browser
    # tools (chat_browser_tools) can reach the person's Chrome this turn.
    browser_available: bool = False
    # Vandalizer's own address(es), as browser_policy.own_sites reads them.
    # The browser tools never open, read or act on Vandalizer itself.
    browser_own_sites: frozenset[str] = frozenset()
    # Pages the browser tools read this turn, and the values record_value
    # accepted from them; record_value only accepts what a page shows.
    browser_pages: list[dict] = field(default_factory=list)
    browser_values: list[dict] = field(default_factory=list)
    # browser_policy: this turn's request reviews (one per site) and the
    # decision for each browser tool call, so the stream and the tool agree.
    browser_reviews: dict = field(default_factory=dict)
    browser_decisions: dict = field(default_factory=dict)
    # Set by the first review that blocks; every later browser call this
    # turn is then blocked too (a browser_policy.Verdict).
    browser_blocked: Any = None
    # Why the working tab's current page was not read (it left the admin's
    # list, needs approval, or has an address the server can't check), or
    # None once a page there passes. Click, type and select are refused while
    # it is set: they would act on a site nothing has cleared.
    browser_tab_refusal: Any = None
    # The selected Skill's instructions, which the request review reads.
    browser_skill_text: str = ""

    # Sidecar for quality metadata — tools write here keyed by tool_call_id,
    # and the streaming layer pops entries when emitting tool_result events.
    # This keeps quality signals out of the LLM context entirely.
    quality_annotations: dict[str, dict] = field(default_factory=dict)

    # Sidecar for KB citations — search_knowledge_base writes Citation-shaped
    # dicts here keyed by tool_call_id; the streaming layer pops them, emits a
    # 'sources' chunk, and persists them on the assistant message. Same
    # rationale as quality_annotations: citation plumbing (chunk ids, scores)
    # stays out of the LLM context.
    citation_annotations: dict[str, list[dict]] = field(default_factory=dict)
    # Pre-fetched KB snippets with full evidence for output validation. Kept
    # separate from citation_annotations, which the streaming layer consumes.
    kb_evidence_citations: list[dict] = field(default_factory=list)
    # Citations a search_knowledge_base / web tool emitted this turn, copied
    # when the streaming layer pops them from citation_annotations, so output
    # validation still sees agentic KB evidence after the chips are sent.
    streamed_kb_citations: list[dict] = field(default_factory=list)
    # The last snippet number given out this turn. Each citation a KB search
    # returns takes the next one, after the pre-fetched snippets' [S1]..[Sn],
    # so the finished answer can mark which of them it used (#993).
    kb_snippet_ref: int = 0
    # UUID of the knowledge base actively being evaluated in this chat (only
    # when status != "submitted", not revoked, and no item_problem), plus a
    # strict per-turn flag set when search_knowledge_base queries THAT KB.
    active_eval_kb_uuid: Optional[str] = None
    eval_kb_searched_this_turn: bool = False
    # The number each searched chunk was given this turn. A chunk a later
    # search returns again keeps its number, so the source list holds it once.
    kb_chunk_refs: dict[str, int] = field(default_factory=dict)
    # Each numbered passage's text (with its section), by number. The finished
    # answer cites these passages by source name, and a name alone can't say
    # which of a chapter's passages a row drew on; the text can.
    kb_snippet_texts: dict[int, str] = field(default_factory=dict)

    # The live conversation for this turn + a monotonic turn marker
    # (len(messages) captured at turn start). Write tools read/write
    # ``conversation.pending_confirmations`` and compare against ``turn_marker``
    # to enforce the preview→confirm handshake across a real user turn, so a
    # prompt-injected document or KB snippet cannot drive a mutation by passing
    # confirmed=true within a single turn. See chat_tools._confirm_gate.
    conversation: Optional["ChatConversation"] = None
    turn_marker: int = 0
    # Which armed actions this turn may execute (approval_scope.decide). None
    # keeps the older rule — any action armed on an earlier turn — for callers
    # that don't come through chat_stream.
    approved_confirmations: Optional[frozenset[str]] = None
    approval_mode: str = "none"
    approval_waiting: int = 0

    # Live task plan for this turn (uplift plan Phase 8). update_plan writes
    # the full validated list here; the streaming layer emits it as a
    # 'plan_update' chunk and _finalize persists it on the conversation so a
    # follow-up turn resumes the same checklist. None = no plan this turn.
    plan_state: Optional[list[dict]] = None

    # Mid-run message queue hand-off (uplift plan Phase 10). chat_stream
    # drains the conversation's queued messages before each model request
    # and stages them here; the agent's history processor
    # (llm_service._inject_queued_user_parts) folds them into the outgoing
    # request as user parts and clears the list.
    queued_user_parts: list[str] = field(default_factory=list)

    # RA inbox ticket: set when list_project_inbox ran this turn, so a Page or
    # reply may say "from the RA inbox"; and the count of propose_obligations
    # calls that verified nothing, so chat stops retrying and explains.
    inbox_read: bool = False
    obligation_failures: int = 0

    # Set once the reply was sent back for pointing at an approval button no
    # tool prepared (approval_claims.require_approval_card), so a second miss
    # is accepted instead of failing the turn.
    approval_card_retry_used: bool = False

    # The same once-only flag for a reply that ends by announcing a step it
    # never took (approval_claims.require_announced_action), and for an explicit
    # save request answered with handwritten preview prose but no tool call.
    announced_action_retry_used: bool = False
    requested_save_retry_used: bool = False
    requested_extraction_retry_used: bool = False
    requested_workflow_retry_used: bool = False
    extraction_count_retry_used: bool = False
    workflow_status_retry_used: bool = False
    # Once-only send-backs for wording checks that never edit the reply:
    # narrated corrections, a document history the sources don't give, general
    # recall in a sources-only answer, and run plumbing in a run summary.
    correction_history_retry_used: bool = False
    source_history_retry_used: bool = False
    source_only_retry_used: bool = False
    run_plumbing_retry_used: bool = False
    # Once-only flags for checks that match the reply's wording and so send it
    # back rather than edit it (answer_sources.retry_once): a waiver or
    # citizenship overclaim or a missing sponsor-guidance step, an unrequested
    # offer to create or save something, and a run refused for edit access.
    sponsor_guidance_retry_used: bool = False
    write_offer_retry_used: bool = False
    permission_denied_retry_used: bool = False

    # Once-only flag for calculation_claims.require_calculated_figures: a
    # reply stating figures about a document that it never calculated, and for
    # date_claims.require_supported_day_counts: unsupported mental date arithmetic.
    calculation_retry_used: bool = False
    overage_retry_used: bool = False
    citation_retry_used: bool = False
    exact_quote_retry_used: bool = False
    kb_citation_retry_used: bool = False
    date_arithmetic_retry_used: bool = False
    # Once-only flag for chat_spreadsheet_figures.require_spreadsheet_figures:
    # a yearly figure that contradicts the spreadsheet row and year it names.
    spreadsheet_retry_used: bool = False
    # The text of files attached to the chat (not library documents), for the
    # reply checks that compare an answer with its sources.
    attachment_texts: list[str] = field(default_factory=list)
    # Their filenames, in the same order: query_table reads an attached
    # spreadsheet by its filename, and only a spreadsheet's rows are recomputed.
    attachment_names: list[str] = field(default_factory=list)
    # Their database ids, in the same order. A spreadsheet's whole text
    # (``FileAttachment.table_text``, kept when the upload cut ``content``) is
    # not loaded with the turn: chat_table_tool fetches it by id the first
    # time a turn computes over that sheet.
    attachment_ids: list[Any] = field(default_factory=list)
    # In the same order: a whole text already in hand (tests, callers that
    # have it), used in place of the fetch. Normally empty.
    attachment_table_texts: list[Optional[str]] = field(default_factory=list)
    # Once-only flag for chat_table_claims.require_table_claims: a total, count
    # or "highest/lowest" that the spreadsheet's rows contradict.
    table_claims_retry_used: bool = False
    # Spreadsheet tables parsed this turn (chat_table_tool), by document or
    # attachment, so the tool and the reply check read each sheet once.
    table_cache: dict = field(default_factory=dict)
    # Once-only flag for approval_claims.require_honest_completion: a reply
    # calling work saved/finished while this turn's approval cards wait.
    completion_claim_retry_used: bool = False
    # Once-only flag for approval_claims.require_approved_action_ran: a reply
    # that ends without carrying out the action this turn approved.
    unrun_approval_retry_used: bool = False

    # Attached knowledge bases that have never been validated, and the
    # once-only flag for sending back a reply that calls one validated
    # (approval_claims.require_honest_validation).
    unvalidated_kb_titles: list[str] = field(default_factory=list)
    validation_claim_retry_used: bool = False

    # Set once require_available_nodes has sent back a reply describing an
    # unavailable workflow node, so the retry happens at most once per turn.
    unavailable_node_retry_used: bool = False

    # The user's own words this turn, without the reminder and document blocks
    # chat_service wraps around them; and the once-only flag for
    # approval_claims.require_learner_route.
    user_message: str = ""
    # Shared with document analyses so all comparisons use this turn's clock.
    current_date_context: str = ""
    learner_route_retry_used: bool = False
    # Once-only flag for approval_claims.require_course_read.
    course_entry_retry_used: bool = False
    # Once-only flag for approval_claims.require_lessons_in_order.
    lesson_skip_retry_used: bool = False
    # Once-only flag for approval_claims.require_lesson_not_restated.
    lesson_restated_retry_used: bool = False
    # Once-only flag for approval_claims.require_chosen_module.
    chosen_module_retry_used: bool = False

    # What of each document the model already holds this turn
    # (doc_passages.DocumentContext by uuid): the attached documents as the
    # planner sent them, plus pages and passages tools have returned since.
    # The document tools send none of it twice.
    documents_in_context: dict = field(default_factory=dict)
    # Room left in the model's window for tool results this turn
    # (context_budget.ToolResultBudget). None leaves reads at their own caps.
    tool_result_budget: Optional[object] = None
