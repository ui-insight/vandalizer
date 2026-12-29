"""Chat tools for a catalog evaluation conversation.

Offered only in a chat opened from an evaluation invite (see
``assistant_capabilities.gate``). Submitting files the report for the catalog
team, so it goes through the approval card: the evaluator's click is the
sign-off, and chat can't file a report on its own.
"""

from __future__ import annotations

import hashlib
import json
import logging

from fastapi import HTTPException
from pydantic_ai import RunContext

from typing import Any, Optional

from app.models.catalog_evaluation import CatalogEvaluation, EvaluationReportUpdate
from app.models.document import SmartDocument
from app.services import catalog_evaluation_service as evaluations
from app.services.chat_deps import AgenticChatDeps

logger = logging.getLogger(__name__)

_NOT_AN_EVALUATION = {"error": "This chat isn't a catalog evaluation.",
                      "hint": "Do not mention evaluations; carry on with the user's request."}


async def _evaluation(context: RunContext[AgenticChatDeps]) -> tuple[Any, Optional[CatalogEvaluation]]:
    conversation = context.deps.conversation
    if conversation is None or conversation.user_id != context.deps.user_id:
        return None, None
    return conversation, await evaluations.evaluation_for_conversation(conversation)


async def get_catalog_evaluation(context: RunContext[AgenticChatDeps]) -> dict:
    """Read this evaluation: the catalog item, its documents, and the report saved so far.

    Call at the start of an evaluation chat and when resuming one. The item
    reference is what its own tool takes (run_extraction's extraction_set_uuid,
    run_workflow's workflow_id, search_knowledge_base's kb_uuid, select_skill's
    skill_uuid).
    """
    conversation, evaluation = await _evaluation(context)
    if evaluation is None:
        return _NOT_AN_EVALUATION
    ctx_info = await evaluations.chat_context(evaluation, conversation)
    is_first_turn = len(getattr(conversation, "messages", None) or []) <= 1
    if (
        is_first_turn
        and ctx_info.get("self_started")
        and ctx_info.get("status") != "submitted"
        and not ctx_info.get("has_progress")
        and not ctx_info.get("progress_note")
        and not ctx_info.get("item_problem")
        and not ctx_info.get("revoked")
    ):
        item_label = ctx_info.get("item_name") or "this item"
        ctx_info = {
            **ctx_info,
            "first_message_reminder": (
                f"Open with one brief line naming \"{item_label}\" and confirming the catalog team "
                "can read this debrief conversation, then ask point 1 (how they do this task today and roughly "
                "how long the last one took)."
            ),
        }
    return ctx_info


async def save_evaluation_progress(
    context: RunContext[AgenticChatDeps], report: EvaluationReportUpdate, progress_note: str = "",
    item_problem: str = "",
) -> dict:
    """Save what the evaluator has told you so far into the evaluation report.

    Send only the parts that changed; anything left out keeps its saved value.
    A list (corrections, suggested_changes, open_questions), when sent,
    replaces the saved list, so send the whole list. Mark each section's
    source: "evaluator" if they said or confirmed it, "drafted" if you
    inferred it. Text marked "evaluator" keeps their wording: trim, don't
    rephrase. progress_note: the exact next question, so a later session
    can resume there. item_problem: when the item itself failed to run (an
    error, not a wrong answer), what failed, in one line, so the catalog team
    sees it. Saving does not submit anything.
    """
    _, evaluation = await _evaluation(context)
    if evaluation is None:
        return _NOT_AN_EVALUATION
    try:
        evaluation = await evaluations.save_progress(
            evaluation, report.model_dump(exclude_none=True), progress_note, problem=item_problem,
        )
    except HTTPException as exc:
        return {"error": str(exc.detail)}
    out: dict = {"status": "saved", "still_needed_to_submit": evaluations.missing_for_submit(evaluation.report)}
    conversation = getattr(context.deps, "conversation", None)
    pending_list = list(getattr(conversation, "pending_confirmations", None) or [])
    waiting = [p for p in pending_list
               if isinstance(p, dict) and p.get("tool") == "submit_catalog_evaluation"]
    if waiting and conversation is not None:
        from app.services.chat_tools import _confirm_fingerprint

        current_fp = _confirm_fingerprint("submit_catalog_evaluation", _submit_key(evaluation))
        stale = [p for p in waiting if p.get("fp") != current_fp]
        if stale:
            # A card already up shows an earlier report; its approval is tied to
            # that stale version, so retire only stale entries (leaving any card
            # whose report fingerprint still matches untouched).
            conversation.pending_confirmations = [
                p for p in pending_list
                if not (isinstance(p, dict) and p.get("tool") == "submit_catalog_evaluation" and p.get("fp") != current_fp)
            ]
            try:
                if hasattr(conversation, "set"):
                    await conversation.set({"pending_confirmations": conversation.pending_confirmations})
                else:
                    await conversation.save()
            except Exception:
                logger.warning("Failed to retire stale submit_catalog_evaluation confirmation")
            out["card_out_of_date"] = (
                "The Submit feedback card on screen shows the report before this change. Call "
                "submit_catalog_evaluation now so they see this version."
            )
    elif not out["still_needed_to_submit"] and not evaluation.report.open_questions:
        out["before_submitting"] = (
            "If you have not asked point 7 yet (anything they are unsure of and who could answer it), "
            "ask that single question before calling submit_catalog_evaluation."
        )
    # Surface turn-specific mandatory guidance (self-doubt validation, direct
    # privacy/name-credit questions, KB comparison follow-up) right inside the
    # tool result so it stays top-of-mind after mid-turn saves.
    has_problem = bool((item_problem or "").strip())
    interview_active = not has_problem and getattr(evaluation, "status", None) != "submitted"
    if interview_active:
        from app.services.catalog_evaluation_prompt import turn_notes

        user_msg = getattr(context.deps, "user_message", "") or ""
        notes = turn_notes(user_msg, interview_active=True)
        if notes:
            out["must_address_in_this_reply"] = notes
        eval_kb_searched = getattr(context.deps, "eval_kb_searched_this_turn", False) is True
        if "card_out_of_date" not in out:
            if eval_kb_searched:
                # Never emit two conflicting single-question directives on a KB answer turn.
                out.pop("before_submitting", None)
                lead = "After addressing any mandatory note above, show" if notes else "Show"
                out["reply_reminder"] = (
                    f"{lead} the full cited knowledge base answer plainly (or state plainly what was not found), "
                    "then END your reply with ONE specific open comparison question about how this compares with "
                    "what they expected or would have found (strictly 1 '?')."
                )
            elif "before_submitting" not in out and out["still_needed_to_submit"]:
                out["reply_reminder"] = (
                    "Open with a brief concrete echo of what they just shared (after addressing any mandatory note "
                    "above), then ask your single next question (strictly 1 '?')."
                )
    return out


def _report_fingerprint(report_json: str) -> str:
    return hashlib.sha256(report_json.encode()).hexdigest()[:16]


def _submit_key(evaluation: CatalogEvaluation) -> dict[str, str]:
    report_json = json.dumps(evaluation.report.model_dump(mode="json"), sort_keys=True)
    return {"evaluation": evaluation.uuid, "report": _report_fingerprint(report_json)}


async def submit_catalog_evaluation(context: RunContext[AgenticChatDeps], confirmed: bool = False) -> dict:
    """File the saved evaluation report with the catalog team, once the evaluator approves it.

    Save everything first with save_evaluation_progress and show them a short
    summary. This shows a "Submit feedback" card; the report is filed only
    when they approve it. Never treat silence as approval.
    """
    from app.services.chat_tools import _confirm_gate

    conversation, evaluation = await _evaluation(context)
    if evaluation is None:
        return _NOT_AN_EVALUATION
    if evaluation.status == "submitted":
        return {"status": "already_submitted", "message": "This evaluation was already submitted."}
    missing = evaluations.missing_for_submit(evaluation.report)
    if missing:
        return {"error": "Not ready to submit.", "still_needed": missing,
                "hint": "Ask the evaluator about what is still needed, save it, then submit."}
    context_info = await evaluations.chat_context(evaluation, conversation)
    if context_info.get("revoked"):
        return {"error": "This evaluation was turned off by the person who sent it, so it can't be submitted.",
                "hint": "Tell the evaluator in one line; they can contact the person who invited them."}
    # The fingerprint ties the card to this exact report: a change saved after
    # the card appeared needs a fresh approval.
    key = _submit_key(evaluation)
    # The card shows the whole report, exactly as the catalog team will see
    # it: approving a chat summary that differed from the saved report filed
    # text the evaluator had corrected (live QA).
    preview = {
        "title": f"Submit your feedback on {context_info['item_name']}",
        "approval_label": "Submit feedback",
        "preview": evaluations.summary_text(evaluation, context_info["item_name"]),
        "evaluation_report": evaluation.report.model_dump(mode="json"),
        # The card's "Show my name on this item" box: their choice, saved by
        # the box itself, never by chat.
        "evaluation_uuid": evaluation.uuid,
        "credit_opt_in": evaluation.credit_opt_in,
        "credit_as": await evaluations.credit_label_for(context.deps.user),
    }
    pending = await _confirm_gate(context, tool_name="submit_catalog_evaluation", key=key,
                                  confirmed=confirmed, preview=preview, replace_tool=True)
    if pending is not None:
        return pending
    try:
        await evaluations.submit(evaluation)
    except HTTPException as exc:
        return {"error": str(exc.detail)}
    from app.services.catalog_evaluation_prompt import after_report

    offer = after_report(evaluation.report.verdict, context_info.get("item_kind"))
    was_person_invite = (
        context_info.get("audience") == "person"
        if context_info.get("audience") is not None
        else not context_info.get("self_started")
    )
    return {"status": "submitted",
            "message": "Feedback submitted to the catalog team.",
            "assistant_instruction": (
                "Close in two or three short lines: thank them; say who reads it (the catalog team that "
                "maintains this item" + (", plus the person who invited them" if was_person_invite else "")
                + "), that it is used to decide what "
                "to fix, and that the team may write back to them here. Do not summarize it again. "
                + (f"Then, as your last line: {offer}" if offer else
                   "Offer that they can try other items from the Sample library.")
            )}


_DEBRIEF_KINDS = {"workflow": "workflow", "extraction": "search_set", "search_set": "search_set",
                  "skill": "skill", "knowledge_base": "knowledge_base"}


async def offer_sample_debrief(
    context: RunContext[AgenticChatDeps], item_kind: str, item_ref: str, what_it_produced: str = "",
    document_uuids: Optional[list[str]] = None,
) -> dict:
    """Offer the person a short debrief on a sample-library item they just used in this chat.

    Call once, after you have shown the result of an item shared with everyone
    (a workflow, extraction, Skill or knowledge base marked verified, or whose
    provenance said it is in the sample library) and the person has reacted
    to it or asked what next. It shows a card that says what a debrief is and
    that the catalog team can read it; the debrief opens as its own
    conversation only if they click. Do not ask the debrief's questions here.

    Args:
        context: The call context.
        item_kind: "workflow", "extraction", "skill" or "knowledge_base".
        item_ref: The workflow's id, or the extraction's, Skill's or knowledge base's uuid.
        what_it_produced: What the item produced in this chat, in plain words
            and at most a few paragraphs: what it filled in or wrote, what came
            back empty, any error. Strictly objective facts from the item's
            output only — never include what the user said, how they reacted,
            or whether they liked or disliked it.
        document_uuids: The person's documents the item was used on.
    """
    conversation = context.deps.conversation
    if conversation is None or conversation.user_id != context.deps.user_id:
        return {"error": "Open your own conversation first."}
    kind = _DEBRIEF_KINDS.get((item_kind or "").strip().lower())
    if kind is None:
        return {"error": "item_kind must be workflow, extraction, skill or knowledge_base."}
    try:
        item = await evaluations.sample_item(kind, item_ref, context.deps.user)
    except HTTPException:
        # Nothing went wrong for the person: there is simply no card to show.
        return {"status": "not_offered",
                "assistant_instruction": "Only items shared with everyone can be debriefed, and this is not one. "
                                         "Do not mention a debrief for it."}
    if item["item_kind"] == "skill" and not (what_it_produced or "").strip():
        return {
            "status": "not_ready",
            "assistant_instruction": (
                "Only offer a debrief after you have applied this Skill to the user's task and delivered a "
                "substantive result. If you have already shown the result, call offer_sample_debrief again "
                "with a brief, strictly factual summary of what the Skill produced in what_it_produced "
                "(no user reactions or judgments)."
            ),
        }
    status = await evaluations.debrief_status(context.deps.user, item["item_kind"], item["item_ref"])
    if status == "submitted":
        return {"status": "already_submitted",
                "assistant_instruction": "They already told the catalog team about this item. Do not offer again or mention it."}
    # Only their own documents, by title: the card lists what would go along.
    wanted = list(dict.fromkeys(document_uuids or []))[:evaluations.MAX_DOCUMENTS]
    owned = {
        d.uuid: d.title for d in (
            await SmartDocument.find({"uuid": {"$in": wanted}, "user_id": context.deps.user_id}).to_list() if wanted else []
        ) if not d.soft_deleted
    }
    documents = [{"uuid": u, "title": owned[u] or "Untitled"} for u in wanted if u in owned]
    return {
        "status": "offered",
        "debrief_offer": {
            "item_kind": item["item_kind"], "item_ref": item["item_ref"], "item_name": item["item_name"],
            "resume": status == "in_progress",
            "document_uuids": [d["uuid"] for d in documents],
            "documents": documents,
            "what_it_produced": (what_it_produced or "").strip()[:6000],
        },
        "assistant_instruction": (
            "A card now offers the debrief, with its own button, and says who can read it. Nothing has started. "
            "Say in one line that they can tell the catalog team how it went if they have about ten minutes, "
            "and carry on with whatever else they asked. Do not name a button, do not ask the debrief's "
            "questions here, and do not offer again in this conversation."
        ),
    }
