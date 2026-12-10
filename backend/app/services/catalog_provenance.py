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

import copy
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
    "outdated": "Changed since it was tested",
    "works": "Works for our office",
    "evaluated_elsewhere": "Evaluated elsewhere",
    "tried": "Tried by others",
    "not_useful": "Tried · not found useful",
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
    """Scored by a validation run, not a tier someone typed in.

    A workflow is scored on checks, not test cases, so its case count is 0:
    the run's date is what says a run happened.
    """
    return bool(
        meta and meta.quality_score is not None
        and ((meta.test_case_count or 0) > 0 or meta.last_validated_at is not None or _edited_since_run(meta))
    )


def _edited_since_run(meta: Optional[VerifiedItemMetadata]) -> bool:
    """A shared item edited after its last run: the edit clears the run's
    date (``check_and_flag_stale_verification``) and leaves its score."""
    return bool(
        meta and meta.quality_score is not None and meta.last_validated_at is None
        and (getattr(meta, "validation_run_count", 0) or 0) > 0
    )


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
    poor: bool = False,
) -> str:
    """``formal`` is the status a formal evaluation gives, or empty without one."""
    if regression:
        return "under_review"
    if formal:
        return formal
    if works:
        return "works"
    if tried:
        # Tried, and most who reported did not find it useful: not a reason to prefer it.
        return "not_useful" if poor else "tried"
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
    stale_result: Optional[bool] = None,
    earlier_version: int = 0,
    external: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """The pill's content from the facts. Pure, so the wording is testable."""
    noun = _NOUN.get(kind, "item")
    verdicts = {k: v for k, v in (verdicts or {}).items() if v}
    tried = sum(verdicts.values())
    measured = _measured(meta)
    baseline = bool(meta and meta.official_baseline_pinned_at)
    regression = bool(meta and meta.regression_pending_review)
    # A score describes the version that was tested. A pinned baseline with
    # no score says what it is checked against, not how it did.
    # Known from what the run recorded; otherwise from the edit that cleared
    # its date (which a rename does too, so it is the fallback only).
    stale_result = _edited_since_run(meta) if stale_result is None else stale_result
    formal = ("outdated" if stale_result else _result(meta)) if measured else ""
    result = _result(meta) if measured else ""
    poor = not kept_by and verdicts.get("not_useful", 0) > verdicts.get("useful", 0) + verdicts.get("needs_fixes", 0)
    copy = bool(based_on)
    # Marked as working, then edited: the mark was about the earlier text.
    stale_mark = bool(mark and mark.get("changed"))
    status = _status(
        in_library=in_library, formal=formal, tried=tried or kept_by, regression=regression,
        works=bool(mark) and not stale_mark, copy=copy, poor=poor,
    )
    # An evaluation made outside this site (``external_evaluation_service``),
    # about this version and from a source the admins stand behind. It names
    # an item nothing here has measured or tried; it never replaces what was.
    external = list(external or [])
    elsewhere = next((e for e in external if e.get("current") and e.get("confirmed")), None)
    if elsewhere and status in ("sample", "unreviewed", "working_copy"):
        status = "evaluated_elsewhere"

    lines: list[str] = []
    if regression:
        lines.append("Its results dropped on the examples it is tested against. An examiner is checking it.")
    if measured and meta is not None:
        line = (
            f"Tested on {_plural(meta.test_case_count, 'example')}" if meta.test_case_count
            else "Tested against its checks" if kind == "workflow" else "Tested"
        )
        when = _date(meta.last_validated_at)
        lines.append(f"{line}, last on {when}." if when else f"{line}.")
        # The result, not only that it was tested: a low score is said as one.
        score = f"It scored {round(meta.quality_score or 0)} out of 100"
        if result == "evaluated":
            lines.append(f"{score}.")
        elif result == "mixed":
            lines.append(f"{score}: right on some examples and wrong on others.")
        else:
            lines.append(f"{score}: wrong on many of its examples. Check its results before relying on them.")
        if stale_result:
            lines.append("It has been changed since it was tested, so that result is about an earlier version.")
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
        if earlier_version:
            lines.append(
                "That report was about an earlier version." if tried == 1
                else "All of those reports were about an earlier version." if earlier_version >= tried
                else f"{earlier_version} of those reports {'was' if earlier_version == 1 else 'were'} about an earlier version."
            )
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
    elif based_on:
        # Made from an item this viewer cannot open: said, not named.
        lines.append(f"A copy of another {noun}.")
    if mark:
        # An office's own word about its own copy, said as that.
        lines.append(_marked(mark))
        if stale_mark:
            lines.append("It has been changed since then, so that was about the earlier version.")
        elif not formal:
            lines.append("That is their judgment from using it. It has not been tested on examples.")
    if status == "evaluated_elsewhere":
        # The headline is about someone else's result. Still said: nothing
        # was measured on this site. The invitation to be first is left out.
        lines.append("It has not been tested on examples on this site.")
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
        # Shown under the lines above, each with its own links.
        "evaluations": external,
        "evaluated_by": elsewhere["issuer"] if elsewhere else None,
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
    merged = with_measured_quality(by_key.get(str(obj.id)), by_key.get(uuid) if uuid else None)
    # Monitoring flags a drop on whichever row holds the results, which for
    # an extraction or knowledge base is the uuid-keyed one.
    if merged is not None and not merged.regression_pending_review and any(r.regression_pending_review for r in rows):
        merged = copy.copy(merged)
        merged.regression_pending_review = True
    return merged


async def _evaluations(
    kind: str, ref: str, owner: Optional[str] = None, current_version: Optional[str] = None,
) -> tuple[dict[str, int], int, list[str], int]:
    """Verdict counts, changes asked for, the people who chose to be named
    (latest first), and how many reports were about an earlier version, over
    submitted evaluations of this item.

    One count per person: someone who evaluated it twice (an invite and a
    Home request) is one voice, by their latest report.
    """
    from app.services.item_versions import comparable

    invites = await CatalogEvaluationInvite.find({"item_kind": kind, "item_ref": ref}).to_list()
    if not invites:
        return {}, 0, [], 0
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
    earlier = 0
    for evaluation in latest.values():
        verdict = evaluation.report.verdict
        if verdict:
            verdicts[verdict] = verdicts.get(verdict, 0) + 1
            # The version the person had in front of them, recorded when
            # they began. An invite's own version says when it was sent.
            if comparable(current_version) and comparable(evaluation.item_version) and evaluation.item_version != current_version:
                earlier += 1
        changes += len(evaluation.report.suggested_changes)
    named = [e.credit_label for e in reversed(list(latest.values())) if e.credit_opt_in and e.credit_label]
    return verdicts, changes, named, earlier


async def _current_version(kind: str, obj: Any, viewer: Any) -> Optional[str]:
    """The item's content version, as an evaluation records it when it begins."""
    from app.services.item_versions import content_version

    return await content_version(kind, obj)


async def _measuring_run(item_kind: str, item_id: str) -> Any:
    """The newest run that measured the item. Applying an optimizer result
    records a run too, but it tested nothing."""
    from app.models.validation_run import SMOKE_TEST_SOURCE, ValidationRun

    return await ValidationRun.find(
        {"item_kind": item_kind, "item_id": item_id, "source": {"$nin": ["optimizer_apply", SMOKE_TEST_SOURCE]}},
    ).sort("-created_at").first_or_none()


async def _result_is_stale(kind: str, obj: Any, viewer: Any) -> Optional[bool]:
    """Whether the item changed after the run that scored it: True or False
    when the run recorded what it tested, None when that is not known.
    Reads only: showing a card never writes to the item."""
    try:
        if isinstance(obj, SearchSet):
            from app.services.chat_tools import _extraction_set_staleness

            run = await _measuring_run("search_set", obj.uuid)
            if run is None:
                return None
            stale, reasons = await _extraction_set_staleness(obj, run)
            if stale and len(reasons) == 1 and "settings changed" in reasons[0] and run.model and run.config_hash:
                # A run made with a chosen model has that model written over
                # its settings. That is how it was tested, not an edit: it is
                # unchanged if the set's settings, with the same model
                # written over them, are what the run recorded.
                from app.services.extraction_validation_service import _force_model_config
                from app.services.quality_service import compute_config_hash
                from app.services.search_set_service import effective_extraction_config

                forced = _force_model_config(effective_extraction_config(obj) or None, run.model)
                stale = compute_config_hash(forced) != run.config_hash
            return True if stale else (False if run.config_hash else None)
        if kind == "workflow":
            from app.services import workflow_service

            run = await _measuring_run("workflow", str(obj.id))
            data = await workflow_service.get_workflow(str(obj.id))
            if run is not None and run.definition_hash:
                # Against the definition the run scored.
                return bool(workflow_service.compute_workflow_definition_hash(data) != run.definition_hash)
            # A run from before runs recorded their definition: the plan's
            # staleness is the nearest thing known.
            stale, _, _ = workflow_service._plan_staleness(obj.validation_plan, obj.validation_plan_definition_hash, data)
            return True if stale else None
        if kind == "knowledge_base":
            from app.services.item_versions import comparable, content_version

            run = await _measuring_run("knowledge_base", obj.uuid)
            current = await content_version("knowledge_base", obj)
            if run is not None and comparable(run.definition_hash) and comparable(current):
                return bool(current != run.definition_hash)
    except Exception:
        logger.warning("Could not check whether %s %s changed since it was tested", kind, getattr(obj, "id", ""))
    return None


async def _external(
    kind: str, obj: Any, run_model: Optional[str] = None, run_model_forced: bool = False,
) -> list[dict[str, Any]]:
    """Evaluations made outside this site. Workflows only, so far.
    ``run_model`` is the model the card is about to run the workflow on."""
    if kind != "workflow":
        return []
    try:
        from app.services import external_evaluation_service

        return await external_evaluation_service.for_workflow(
            str(obj.id), run_model=run_model, run_model_forced=run_model_forced,
        )
    except Exception:
        logger.warning("Could not read outside evaluations of workflow %s", getattr(obj, "id", ""), exc_info=True)
        return []


async def _open_to(kind: str, source: Any, viewer: Any) -> bool:
    """Whether a sample is open to this viewer: one limited to certain
    organizations is not a name to give to someone outside them."""
    meta = await _metadata(kind, source)
    limited = list((meta.organization_ids if meta else None) or [])
    if not limited:
        return True
    if viewer is None:
        return False
    from app.services import access_control, organization_service

    return bool(access_control._org_scope_allows(limited, await organization_service.get_user_org_ancestry(viewer)))


async def _examiner_reviewed(kind: str, obj: Any) -> bool:
    """Whether an examiner approved this item's request to be shared."""
    return await VerificationRequest.find_one({
        "item_kind": _LIBRARY_KIND[kind].value, "item_id": obj.id, "status": VerificationStatus.APPROVED.value,
    }) is not None


async def _based_on(kind: str, obj: Any, viewer: Any = None) -> Optional[dict[str, Any]]:
    """The item a library copy was made from, when the copy recorded it.

    The source's name is its current one, so it is given only for a source
    this viewer may see: a sample, or an item they can open themselves.
    """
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
    if getattr(source, "verified", False):
        if not await _open_to(kind, source, viewer):
            return {"name": "", "in_sample_library": False}
    else:
        from app.services import access_control

        if viewer is None:
            return {"name": "", "in_sample_library": False}
        if kind == "workflow":
            allowed = await access_control.get_authorized_workflow(str(source.id), viewer)
        elif kind == "knowledge_base":
            allowed = await access_control.get_authorized_knowledge_base(source.uuid, viewer)
        else:
            allowed = await access_control.get_authorized_search_set(source.uuid, viewer)
        if allowed is None:
            return {"name": "", "in_sample_library": False}
    return {"name": name, "in_sample_library": bool(getattr(source, "verified", False))}


async def _visible_source(copies: dict[str, Any], viewer: Any) -> Optional[dict[str, Any]]:
    """A chat-made copy's source, named only to someone who can open it (a
    sample is open to everyone). Otherwise it is a copy of an unnamed item."""
    based_on: Optional[dict[str, Any]] = copies.get("based_on")
    if not based_on or not copies.get("source"):
        return based_on
    from app.services import sample_outcome_service

    source_kind, source_ref = copies["source"]
    if based_on.get("in_sample_library"):
        sample = await sample_outcome_service._by_ref(source_kind, source_ref)
        if sample is None or await _open_to(source_kind, sample, viewer):
            return based_on
        return {"name": "", "in_sample_library": False}
    try:
        if viewer is not None:
            await sample_outcome_service.load(source_kind, source_ref, viewer)
            return based_on
    except sample_outcome_service.OutcomeError:
        pass
    return {**based_on, "name": ""}


async def provenance_for(
    kind: str, ref: str, viewer: Any = None, *, run_model: Optional[str] = None, run_model_forced: bool = False,
) -> Optional[dict[str, Any]]:
    """The provenance pill for an item a chat tool is about to use, or None.

    ``kind`` and ``ref`` are what the chat tools take: a workflow's id, or a
    search set's, Skill's or knowledge base's uuid. The caller has already
    checked the person may use the item. A failure here returns None: the
    card must still show without its pill.

    ``viewer`` is the person the card is shown to. A copy's "works for our
    office" mark is that office's own word, shown only to it; without a
    viewer it is left off.

    ``run_model`` is the model a run card is about to use, when it is known,
    and ``run_model_forced`` whether every step is put on it: an outside
    evaluation made with another model then says so.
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

        verdicts, changes, named, earlier = await _evaluations(
            kind, ref, getattr(obj, "user_id", None), await _current_version(kind, obj, viewer),
        )
        copies = await pill_facts(kind, ref, viewer, obj)
        meta = await _metadata(kind, obj)
        return describe(
            kind=kind,
            in_library=bool(getattr(obj, "verified", False)),
            meta=meta,
            stale_result=await _result_is_stale(kind, obj, viewer) if _measured(meta) else False,
            earlier_version=earlier,
            verdicts=verdicts,
            changes_requested=changes,
            based_on=await _visible_source(copies, viewer) or await _based_on(kind, obj, viewer),
            named=named,
            mark=copies["mark"],
            kept_by=copies["kept_by"],
            marked_elsewhere=copies["marked_elsewhere"],
            examiner_reviewed=await _examiner_reviewed(kind, obj),
            external=await _external(kind, obj, run_model, run_model_forced),
        )
    except Exception:
        logger.exception("Could not read provenance for %s %s", kind, ref)
        return None
