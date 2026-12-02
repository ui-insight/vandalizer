"""Chat tools for a catalog evaluation conversation.

Offered only in a chat opened from an evaluation invite (see
``assistant_capabilities.gate``). Submitting files the report for the catalog
team, so it goes through the approval card: the evaluator's click is the
sign-off, and chat can't file a report on its own.
"""

from __future__ import annotations

import hashlib
import json

from fastapi import HTTPException
from pydantic_ai import RunContext

from typing import Any, Optional

from app.models.catalog_evaluation import CatalogEvaluation, EvaluationReportUpdate
from app.services import catalog_evaluation_service as evaluations
from app.services.chat_deps import AgenticChatDeps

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
    return await evaluations.chat_context(evaluation, conversation)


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
    waiting = [p for p in (getattr(conversation, "pending_confirmations", None) or [])
               if isinstance(p, dict) and p.get("tool") == "submit_catalog_evaluation"]
    if waiting:
        # A card already up shows the report before this save; it can no
        # longer file (its approval is tied to that version), so replace it.
        out["card_out_of_date"] = (
            "The Submit feedback card on screen shows the report before this change. Call "
            "submit_catalog_evaluation now so they see this version."
        )
    return out


def _report_fingerprint(report_json: str) -> str:
    return hashlib.sha256(report_json.encode()).hexdigest()[:16]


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
    report_json = json.dumps(evaluation.report.model_dump(mode="json"), sort_keys=True)
    # The fingerprint ties the card to this exact report: a change saved after
    # the card appeared needs a fresh approval.
    key = {"evaluation": evaluation.uuid, "report": _report_fingerprint(report_json)}
    # The card shows the whole report, exactly as the catalog team will see
    # it: approving a chat summary that differed from the saved report filed
    # text the evaluator had corrected (live QA).
    preview = {
        "title": f"Submit your feedback on {context_info['item_name']}",
        "approval_label": "Submit feedback",
        "preview": evaluations.summary_text(evaluation, context_info["item_name"]),
        "evaluation_report": evaluation.report.model_dump(mode="json"),
    }
    pending = await _confirm_gate(context, tool_name="submit_catalog_evaluation", key=key,
                                  confirmed=confirmed, preview=preview)
    if pending is not None:
        return pending
    try:
        await evaluations.submit(evaluation)
    except HTTPException as exc:
        return {"error": str(exc.detail)}
    return {"status": "submitted",
            "message": "Feedback submitted to the catalog team.",
            "assistant_instruction": (
                "Close in two or three short lines: thank them; say who reads it (the catalog team that "
                "maintains this item, plus the person who invited them), that it is used to decide what "
                "to fix, and that the team may write back to them here; offer that they can try other catalog "
                "items from Explore. Do not summarize it again."
            )}
