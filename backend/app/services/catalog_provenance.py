"""What is known about an item before someone approves using it in chat.

The approval card for a workflow run or a Skill shows a provenance pill: was
the item measured on examples, did an examiner accept it into the sample
library, how many people tried it and what they said, and who wrote it. An
item with none of that says so plainly, so the person can choose a sample
that has it.

Everything here is read from records that already exist (the catalog's
metadata row, submitted catalog evaluations, a library copy's source). The
wording is built here, once, so the card, chat and the tests agree.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any, Optional

from beanie import PydanticObjectId

from app.models.catalog_evaluation import CatalogEvaluation, CatalogEvaluationInvite
from app.models.knowledge import KnowledgeBase
from app.models.library import LibraryItem, LibraryItemKind
from app.models.search_set import SearchSet
from app.models.verification import VerificationRequest, VerificationStatus, VerifiedItemMetadata
from app.models.workflow import Workflow

logger = logging.getLogger(__name__)

# Kinds as catalog evaluations name them. A Skill is stored as a search set.
KINDS = ("workflow", "search_set", "skill", "knowledge_base")
_LIBRARY_KIND = {
    "workflow": LibraryItemKind.WORKFLOW,
    "search_set": LibraryItemKind.SEARCH_SET,
    "skill": LibraryItemKind.SEARCH_SET,
    "knowledge_base": LibraryItemKind.KNOWLEDGE_BASE,
}
_NOUN = {"workflow": "workflow", "search_set": "extraction", "skill": "Skill", "knowledge_base": "knowledge base"}

# Shown first on the pill. Order matters only in ``_status``.
HEADLINES = {
    "under_review": "Under review",
    "evaluated": "Formally evaluated",
    "mixed": "Evaluated · mixed results",
    "weak": "Evaluated · low results",
    "works": "Works for our office",
    "tried": "Tried by others",
    "working_copy": "Working copy",
    "sample": "Sample · not yet evaluated",
    "unreviewed": "Not yet evaluated",
}


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _people(count: int) -> str:
    return "1 person" if count == 1 else f"{count} people"


def _date(value: Optional[datetime.datetime]) -> str:
    return f"{value.strftime('%b')} {value.day}, {value.year}" if value else ""


def _credited(named: list[str], tried: int) -> str:
    """The people who chose to be named, then how many did not: "Rae RA, Boise State; Sam Lee and 2 others"."""
    named = named[:3]
    if not named:
        return ""
    others = tried - len(named)
    listed = "; ".join(named)
    if others <= 0:
        return listed
    return f"{listed} and {others} other{'' if others == 1 else 's'}"


def _measured(meta: Optional[VerifiedItemMetadata]) -> bool:
    """Scored on test cases by a validation run, not a tier someone typed in."""
    return bool(meta and meta.quality_score is not None and (meta.test_case_count or 0) > 0)


def _result(meta: Optional[VerifiedItemMetadata]) -> str:
    """How a measured item did, by the tier the site's own thresholds gave
    its score: being tested is not the same as doing well."""
    from app.services.verification_service import normalize_tier

    tier = normalize_tier(getattr(meta, "quality_tier", None))
    if tier in ("excellent", "good"):
        return "evaluated"
    return "mixed" if tier == "fair" else "weak"


def _status(
    *, in_library: bool, formal: str, tried: int, regression: bool, works: bool = False, copy: bool = False,
) -> str:
    """``formal`` is the status a formal evaluation gives, or empty without one."""
    if regression:
        return "under_review"
    if formal:
        return formal
    if works:
        return "works"
    if tried:
        return "tried"
    if in_library:
        return "sample"
    return "working_copy" if copy else "unreviewed"


def _kept(count: int) -> str:
    who = "One person or team" if count == 1 else f"{count} people or teams"
    return f"{who} saved their own copy and said it works for them."


def _marked(mark: dict[str, Any]) -> str:
    """Who said a copy works, to the office that said it."""
    when = _date(mark.get("at"))
    whom = "your office" if mark.get("scope") == "team" else "you"
    who = "You" if mark.get("own") else (mark.get("by") or "A teammate")
    line = f"{who} marked this copy as working for {whom}"
    return f"{line} on {when}." if when else f"{line}."


def describe(
    *,
    kind: str,
    in_library: bool,
    meta: Optional[VerifiedItemMetadata] = None,
    verdicts: Optional[dict[str, int]] = None,
    changes_requested: int = 0,
    based_on: Optional[dict[str, Any]] = None,
    named: Optional[list[str]] = None,
    examiner_reviewed: bool = False,
    mark: Optional[dict[str, Any]] = None,
    kept_by: int = 0,
    marked_elsewhere: bool = False,
) -> dict[str, Any]:
    """The pill's content from the facts. Pure, so the wording is testable."""
    noun = _NOUN.get(kind, "item")
    verdicts = {k: v for k, v in (verdicts or {}).items() if v}
    tried = sum(verdicts.values())
    measured = _measured(meta)
    baseline = bool(meta and meta.official_baseline_pinned_at)
    regression = bool(meta and meta.regression_pending_review)
    formal = _result(meta) if measured else "evaluated" if baseline else ""
    copy = bool(based_on and based_on.get("name"))
    # Marked as working, then edited: the mark was about the earlier text.
    stale_mark = bool(mark and mark.get("changed"))
    status = _status(
        in_library=in_library, formal=formal, tried=tried or kept_by, regression=regression,
        works=bool(mark) and not stale_mark, copy=copy,
    )

    lines: list[str] = []
    if regression:
        lines.append("Its results dropped on the examples it is tested against. An examiner is checking it.")
    if measured and meta is not None:
        line = f"Tested on {_plural(meta.test_case_count, 'example')}"
        when = _date(meta.last_validated_at)
        lines.append(f"{line}, last on {when}." if when else f"{line}.")
        # The result, not only that it was tested: a low score is said as one.
        score = f"It scored {round(meta.quality_score or 0)} out of 100"
        if formal == "evaluated":
            lines.append(f"{score}.")
        elif formal == "mixed":
            lines.append(f"{score}: right on some examples and wrong on others.")
        else:
            lines.append(f"{score}: wrong on many of its examples. Check its results before relying on them.")
    elif baseline:
        lines.append("An examiner recorded the results it is checked against.")
    if in_library:
        # Said only when a review is on record: samples that came with the
        # site, or were made for a new team, joined without one.
        lines.append(
            "An examiner reviewed it before it joined the sample library." if examiner_reviewed
            else "It is in the sample library."
        )
    if tried:
        said = []
        if verdicts.get("useful"):
            said.append(f"{verdicts['useful']} useful as it is")
        if verdicts.get("needs_fixes"):
            said.append(f"{verdicts['needs_fixes']} useful once fixed")
        if verdicts.get("not_useful"):
            said.append(f"{verdicts['not_useful']} not useful")
        lines.append(f"{_people(tried)} tried it and reported back: {', '.join(said)}.")
        if changes_requested:
            lines.append(f"They asked for {_plural(changes_requested, 'change')}.")
        credited = _credited(list(named or []), tried)
        if credited:
            lines.append(f"With feedback from {credited}.")
    credit = ""
    if meta is not None and (meta.credit_name or meta.credit_org):
        credit = ", ".join(part for part in (meta.credit_name, meta.credit_org) if part)
        lines.append(f"Written by {credit}.")
    if kept_by:
        lines.append(_kept(kept_by))
    if based_on and based_on.get("name"):
        source = "A copy of the sample" if based_on.get("in_sample_library") else "A copy of"
        lines.append(f'{source} "{based_on["name"]}".')
    if mark:
        # An office's own word about its own copy, said as that.
        lines.append(_marked(mark))
        if stale_mark:
            lines.append("It has been changed since then, so that was about the earlier version.")
        elif not formal:
            lines.append("That is their judgment from using it. It has not been tested on examples.")
    if status == "working_copy":
        # Another office's mark is theirs: not shown, and not denied either.
        lines.append(
            "It has not been tested on examples." if marked_elsewhere or stale_mark
            else "Nobody has marked this copy as working yet, and it has not been tested on examples."
        )
    if status == "sample":
        lines.append(f"Nobody has reported on this {noun} yet. You would be among the first to try it.")
    if status == "unreviewed":
        lines.append(f"This {noun} has not been tested on examples or tried by other offices.")
        lines.append("The sample library has starting points that have been.")

    headline = HEADLINES[status]
    if status == "works" and mark and mark.get("scope") != "team":
        headline = "Works for me"
    return {
        "status": status,
        "headline": headline,
        "lines": lines,
        "in_sample_library": in_library,
        "credit": credit or None,
        "test_cases": meta.test_case_count if measured and meta is not None else None,
        "tried_by": tried,
        "kept_by": kept_by,
    }


async def _load(kind: str, ref: str) -> Any:
    """The object a chat tool's reference names: a workflow id, or a search set's / KB's uuid."""
    if kind == "workflow":
        try:
            return await Workflow.get(PydanticObjectId(ref))
        except Exception:
            return None
    if kind in ("search_set", "skill"):
        return await SearchSet.find_one({"uuid": ref})
    return await KnowledgeBase.find_one({"uuid": ref})


async def _metadata(kind: str, obj: Any) -> Optional[VerifiedItemMetadata]:
    """The catalog row with the newest measured result (see ``with_measured_quality``)."""
    from app.services.verification_service import with_measured_quality

    library_kind = _LIBRARY_KIND[kind].value
    keys = [str(obj.id)]
    uuid = getattr(obj, "uuid", None)
    if uuid:
        keys.append(uuid)
    rows = await VerifiedItemMetadata.find({"item_kind": library_kind, "item_id": {"$in": keys}}).to_list()
    by_key = {row.item_id: row for row in rows}
    return with_measured_quality(by_key.get(str(obj.id)), by_key.get(uuid) if uuid else None)


async def _evaluations(kind: str, ref: str, owner: Optional[str] = None) -> tuple[dict[str, int], int, list[str]]:
    """Verdict counts, changes asked for, and the people who chose to be
    named (latest first), over submitted evaluations of this item.

    One count per person: someone who evaluated it twice (an invite and a
    Home request) is one voice, by their latest report.
    """
    invites = await CatalogEvaluationInvite.find({"item_kind": kind, "item_ref": ref}).to_list()
    if not invites:
        return {}, 0, []
    submitted = await CatalogEvaluation.find(
        {"invite_uuid": {"$in": [i.uuid for i in invites]}, "status": "submitted"}
    ).sort("submitted_at").to_list()
    latest = {evaluation.user_id: evaluation for evaluation in submitted}
    # "Tried by others" means others: the item's own author can debrief it
    # like anyone, and their report is not one of them.
    if owner:
        latest.pop(owner, None)
    verdicts: dict[str, int] = {}
    changes = 0
    for evaluation in latest.values():
        verdict = evaluation.report.verdict
        if verdict:
            verdicts[verdict] = verdicts.get(verdict, 0) + 1
        changes += len(evaluation.report.suggested_changes)
    named = [e.credit_label for e in reversed(list(latest.values())) if e.credit_opt_in and e.credit_label]
    return verdicts, changes, named


async def _examiner_reviewed(kind: str, obj: Any) -> bool:
    """Whether an examiner approved this item's request to be shared."""
    return await VerificationRequest.find_one({
        "item_kind": _LIBRARY_KIND[kind].value, "item_id": obj.id, "status": VerificationStatus.APPROVED.value,
    }) is not None


async def _based_on(kind: str, obj: Any) -> Optional[dict[str, Any]]:
    """The item a library copy was made from, when the copy recorded it."""
    row = await LibraryItem.find_one({"item_id": obj.id, "kind": _LIBRARY_KIND[kind].value, "cloned_from_id": {"$ne": None}})
    if row is None or row.cloned_from_id is None:
        return None
    if kind == "workflow":
        source: Any = await Workflow.get(row.cloned_from_id)
        name = getattr(source, "name", None)
    elif kind == "knowledge_base":
        source = await KnowledgeBase.get(row.cloned_from_id)
        name = getattr(source, "title", None)
    else:
        source = await SearchSet.get(row.cloned_from_id)
        name = getattr(source, "title", None)
    if source is None or not name:
        return None
    return {"name": name, "in_sample_library": bool(getattr(source, "verified", False))}


async def provenance_for(kind: str, ref: str, viewer: Any = None) -> Optional[dict[str, Any]]:
    """The provenance pill for an item a chat tool is about to use, or None.

    ``kind`` and ``ref`` are what the chat tools take: a workflow's id, or a
    search set's, Skill's or knowledge base's uuid. The caller has already
    checked the person may use the item. A failure here returns None: the
    card must still show without its pill.

    ``viewer`` is the person the card is shown to. A copy's "works for our
    office" mark is that office's own word, shown only to it; without a
    viewer it is left off.
    """
    if kind not in KINDS or not ref:
        return None
    try:
        obj = await _load(kind, ref)
        if obj is None:
            return None
        if kind in ("search_set", "skill"):
            kind = "skill" if getattr(obj, "set_type", None) == "prompt" else "search_set"
        from app.services.sample_outcome_service import pill_facts

        verdicts, changes, named = await _evaluations(kind, ref, getattr(obj, "user_id", None))
        copies = await pill_facts(kind, ref, viewer, obj)
        return describe(
            kind=kind,
            in_library=bool(getattr(obj, "verified", False)),
            meta=await _metadata(kind, obj),
            verdicts=verdicts,
            changes_requested=changes,
            based_on=copies["based_on"] or await _based_on(kind, obj),
            named=named,
            mark=copies["mark"],
            kept_by=copies["kept_by"],
            marked_elsewhere=copies["marked_elsewhere"],
            examiner_reviewed=await _examiner_reviewed(kind, obj),
        )
    except Exception:
        logger.exception("Could not read provenance for %s %s", kind, ref)
        return None
