"""Verification queue service  - submit, review, approve, reject."""

from __future__ import annotations

from typing import NotRequired, TypedDict

import copy
import datetime
import logging

from beanie import PydanticObjectId

from app.models.library import LibraryItem, LibraryItemKind
from app.models.user import User
from app.models.verification import (
    ValidationOrigin,
    VerificationRequest,
    VerificationStatus,
    VerifiedCollection,
    VerifiedItemMetadata,
)
from app.models.knowledge import KnowledgeBase, KnowledgeBaseReference
from app.models.system_config import SystemConfig
from app.models.workflow import Workflow, WorkflowStep
from app.models.search_set import SearchSet
from app.schemas.user import AuthorRef
from app.services.user_lookup import resolve_author, resolve_authors
from app.services.catalog_usage import CatalogUsage, describe_catalog_usage

logger = logging.getLogger(__name__)


# Claim lock duration — after this, lock is considered abandoned (Phase C)
CLAIM_TTL_MINUTES = 30


class _CatalogEntry(TypedDict):
    id: str
    item_id: str
    kind: str
    name: str
    tags: list[str]
    verified: bool
    created_at: str | None
    display_name: str | None
    description: str | None
    markdown: str | None
    organization_ids: list[str]
    quality_score: float | None
    quality_tier: str | None
    quality_asserted: bool
    quality_grade: str | None
    last_validated_at: str | None
    validation_run_count: int
    test_case_count: int
    consistency: float | None
    adoption_count: int
    starter: bool
    regression_pending_review: bool
    submitted_by: dict[str, object] | None
    created_by: dict[str, object] | None
    credit: dict[str, str | None] | None
    usage: NotRequired[CatalogUsage]
    set_type: NotRequired[str]
    total_sources: NotRequired[int]
    total_chunks: NotRequired[int]
    sources_ready: NotRequired[int]
    kb_status: NotRequired[str]
    source_uuid: NotRequired[str]


def _merge_baseline(
    item_kind: str,
    submitter_snapshot: dict | None,
    examiner_additions: dict | None,
) -> dict | None:
    """Merge submitter validation snapshot with examiner-curated additions.

    Examiner additions are additive only — they extend the test set, never replace.
    Returns a combined snapshot dict suitable for storage as `official_baseline`.
    """
    if not submitter_snapshot and not examiner_additions:
        return None
    base = dict(submitter_snapshot or {})
    if not examiner_additions:
        return base

    # Kind-specific merge of additions on top of submitter snapshot
    if item_kind == "search_set":
        existing = list(base.get("test_cases") or [])
        added = list(examiner_additions.get("test_cases") or [])
        if added:
            base["test_cases"] = existing + added
    elif item_kind == "knowledge_base":
        existing_q = list(base.get("queries") or base.get("sources") or [])
        added_q = list(examiner_additions.get("queries") or [])
        if added_q:
            # Standardize on "queries" as merged key (snapshot may have used either)
            base["queries"] = existing_q + added_q
    elif item_kind == "workflow":
        existing_inputs = list(base.get("example_inputs") or [])
        added_inputs = list(examiner_additions.get("regression_inputs") or [])
        if added_inputs:
            base["example_inputs"] = existing_inputs + added_inputs
        existing_checks = list(base.get("checks") or [])
        added_checks = list(examiner_additions.get("checks") or [])
        if added_checks:
            base["checks"] = existing_checks + added_checks

    # Attach provenance — useful at drift-check time and for the UI
    base["_examiner_curated"] = True
    if examiner_additions.get("run_uuid"):
        base["_examiner_run_uuid"] = examiner_additions["run_uuid"]
    if examiner_additions.get("run_score") is not None:
        base["_examiner_run_score"] = examiner_additions["run_score"]
    return base


def _coverage_status(meta: VerifiedItemMetadata | None) -> str:
    """Classify a catalog entry's validation coverage for the Catalog tab (Phase D).

    Returns one of: ``none``, ``snapshot_only``, ``pinned_baseline``, ``drift_checked``.
    """
    if not meta:
        return "none"
    if meta.last_drift_check_at and meta.official_baseline:
        return "drift_checked"
    if meta.official_baseline:
        return "pinned_baseline"
    if meta.last_validated_at or meta.validation_run_count:
        return "snapshot_only"
    return "none"


async def submit_for_verification(
    item_kind: str,
    item_id: str,
    user_id: str,
    submitter_name: str | None = None,
    summary: str | None = None,
    description: str | None = None,
    category: str | None = None,
    submitter_org: str | None = None,
    submitter_role: str | None = None,
    item_version_hash: str | None = None,
    run_instructions: str | None = None,
    evaluation_notes: str | None = None,
    known_limitations: str | None = None,
    example_inputs: list[str] | None = None,
    expected_outputs: list[str] | None = None,
    dependencies: list[str] | None = None,
    intended_use_tags: list[str] | None = None,
    test_files: list[dict] | None = None,
    skip_validation: bool = False,
) -> dict:
    """Create a verification request for a library item."""
    # Look up by uuid string for knowledge_base and search_set; ObjectId for others
    if item_kind == "knowledge_base":
        # item_id may be an ObjectId or a UUID — try both
        try:
            obj_id = PydanticObjectId(item_id)
            obj = await KnowledgeBase.get(obj_id)
        except Exception:
            obj = None
        if not obj:
            obj = await KnowledgeBase.find_one(KnowledgeBase.uuid == item_id)
        if not obj or obj.id is None:
            raise ValueError("Item not found")
        obj_id = obj.id
    elif item_kind == "search_set":
        # Search sets may be referenced by UUID or ObjectId
        try:
            obj_id = PydanticObjectId(item_id)
            obj = await SearchSet.get(obj_id)
        except Exception:
            obj = await SearchSet.find_one(SearchSet.uuid == item_id)
        if not obj or obj.id is None:
            raise ValueError("Item not found")
        obj_id = obj.id
    else:
        obj_id = PydanticObjectId(item_id)
        obj = await Workflow.get(obj_id)
        if not obj or obj.id is None:
            raise ValueError("Item not found")

    # Check for existing pending request (returned items can be resubmitted)
    existing = await VerificationRequest.find_one(
        VerificationRequest.item_id == obj_id,
        {"status": {"$in": [VerificationStatus.SUBMITTED.value, VerificationStatus.IN_REVIEW.value]}},
    )
    if existing:
        raise ValueError("A verification request is already pending for this item")

    # Fetch latest validation for quality gate checks
    from app.services.quality_service import (
        get_latest_validation, compute_quality_tier, evaluate_submission_gates,
    )

    item_ref = str(getattr(obj, 'uuid', '')) if item_kind == "search_set" and hasattr(obj, 'uuid') else str(obj_id)
    latest = await get_latest_validation(item_kind, item_ref)

    sys_cfg = await SystemConfig.get_config()
    qc = sys_cfg.get_quality_config()
    gates = qc.get("verification_gates", {})

    if skip_validation:
        # Submitter opted to send an unvalidated submission (Phase B).
        # System-level require_validation gate still wins — admins can disable opt-out by enforcing it.
        if gates.get("require_validation"):
            raise ValueError(
                "Unvalidated submissions are disabled by your system administrator. "
                "Validate this item before submitting."
            )
        latest = None  # ignore any stale validation; explicitly an unvalidated path
    else:
        # One reading of the gates, shared with check_verification_readiness,
        # so the advisory an author sees is exactly what is enforced here.
        verdict = evaluate_submission_gates(item_kind, latest, qc)
        if verdict["issues"]:
            if not latest:
                raise ValueError(verdict["issues"][0])
            raise ValueError("Submission requirements not met: " + "; ".join(verdict["issues"]))

    validation_snapshot = latest.get("result_snapshot") if latest else None
    validation_score = latest.get("score") if latest else None
    validation_tier = compute_quality_tier(validation_score, qc) if validation_score is not None else None
    validation_origin = (
        ValidationOrigin.PENDING_ADMIN_VALIDATION.value
        if skip_validation
        else ValidationOrigin.VALIDATED_BY_SUBMITTER.value
    )

    req = VerificationRequest(
        item_kind=item_kind,
        item_id=obj_id,
        submitter_user_id=user_id,
        submitter_name=submitter_name,
        summary=summary,
        description=description,
        category=category,
        submitter_org=submitter_org,
        submitter_role=submitter_role,
        item_version_hash=item_version_hash,
        run_instructions=run_instructions,
        evaluation_notes=evaluation_notes,
        known_limitations=known_limitations,
        example_inputs=example_inputs or [],
        expected_outputs=expected_outputs or [],
        dependencies=dependencies or [],
        intended_use_tags=intended_use_tags or [],
        test_files=test_files or [],
        validation_snapshot=validation_snapshot,
        validation_score=validation_score,
        validation_tier=validation_tier,
        validation_origin=validation_origin,
    )
    await req.insert()
    await _notify_examiners(req)
    submitter_ref = await resolve_author(user_id)
    return await _request_to_dict(req, submitter_ref=submitter_ref)


async def list_queue(
    status_filter: str | None = None,
    limit: int = 50,
) -> list[dict]:
    """List verification requests (for reviewers)."""

    query: dict = {}
    if status_filter:
        query["status"] = status_filter
    else:
        query["status"] = {"$in": [
            VerificationStatus.SUBMITTED.value,
            VerificationStatus.IN_REVIEW.value,
        ]}

    requests = await VerificationRequest.find(query).sort("-submitted_at").limit(limit).to_list()
    author_map = await resolve_authors(r.submitter_user_id for r in requests)
    results = []
    for req in requests:
        d = await _request_to_dict(req, submitter_ref=author_map.get(req.submitter_user_id))
        # Attach item name
        d["item_name"] = await _get_item_name(req.item_kind, req.item_id)
        results.append(d)
    return results


async def get_request(request_uuid: str) -> dict | None:
    """Get a single verification request by UUID."""

    req = await VerificationRequest.find_one(VerificationRequest.uuid == request_uuid)
    if not req:
        return None
    submitter_ref = await resolve_author(req.submitter_user_id)
    d = await _request_to_dict(req, submitter_ref=submitter_ref)
    d["item_name"] = await _get_item_name(req.item_kind, req.item_id)
    return d


async def update_status(
    request_uuid: str,
    new_status: str,
    reviewer_user_id: str,
    reviewer_notes: str | None = None,
    organization_ids: list[str] | None = None,
    collection_ids: list[str] | None = None,
) -> dict | None:
    """Approve or reject a verification request."""
    req = await VerificationRequest.find_one(VerificationRequest.uuid == request_uuid)
    if not req:
        return None

    now = datetime.datetime.now(datetime.timezone.utc)
    req.status = new_status
    req.reviewer_user_id = reviewer_user_id
    req.reviewer_notes = reviewer_notes
    req.reviewed_at = now
    await req.save()

    # If returned, store guidance for the submitter
    if new_status == VerificationStatus.RETURNED.value:
        req.return_guidance = reviewer_notes
        await req.save()

    # Notify the submitter of status changes
    await _notify_submitter(req, new_status, reviewer_notes)

    # If approved, mark the library item as verified
    if new_status == VerificationStatus.APPROVED.value:
        if req.item_kind == "knowledge_base":
            await _mark_kb_verified(req.item_id)
        else:
            await _mark_item_verified(req.item_id, req.item_kind)

        # Stamp a static creator credit ("by Jane Doe at University of Idaho")
        # so attribution survives catalog export/seeding to installs where the
        # submitter's user account doesn't exist. Falls back to the submitter's
        # display name and the deployment's institution (branding org_name).
        credit_name = (req.submitter_name or "").strip()
        if not credit_name:
            ref = await resolve_author(req.submitter_user_id)
            credit_name = (ref.name or "").strip() if ref else ""
        credit_org = (req.submitter_org or "").strip()
        if not credit_org:
            try:
                from app.models.system_config import SystemConfig
                cfg = await SystemConfig.get_config()
                credit_org = (cfg.org_name or "").strip()
            except Exception:
                credit_org = ""  # credit still records the name alone

        # Assign org visibility / credit (single metadata upsert)
        if organization_ids is not None or credit_name:
            await update_item_metadata(
                item_kind=req.item_kind,
                item_id=str(req.item_id),
                user_id=reviewer_user_id,
                organization_ids=organization_ids,
                credit_name=credit_name or None,
                credit_org=credit_org or None,
            )

        # Add to collections if provided
        if collection_ids:
            for cid in collection_ids:
                await add_to_collection(cid, str(req.item_id))

        # Pin official baseline (Phase A) — freeze the validation snapshot
        # (combined with any examiner additions from Phase C) as the catalog-side
        # baseline that drift monitoring will check against.
        await _pin_official_baseline(req, reviewer_user_id)

    submitter_ref = await resolve_author(req.submitter_user_id)
    return await _request_to_dict(req, submitter_ref=submitter_ref)


async def my_requests(user_id: str, limit: int = 50) -> list[dict]:
    """List a user's own verification requests."""

    requests = (
        await VerificationRequest.find(VerificationRequest.submitter_user_id == user_id)
        .sort("-submitted_at")
        .limit(limit)
        .to_list()
    )
    submitter_ref = await resolve_author(user_id)
    results = []
    for req in requests:
        d = await _request_to_dict(req, submitter_ref=submitter_ref)
        d["item_name"] = await _get_item_name(req.item_kind, req.item_id)
        results.append(d)
    return results


async def get_reviewer_rubric(request_uuid: str) -> dict | None:
    """Generate a structured reviewer rubric/checklist for a verification request.

    Returns a checklist of items the reviewer should verify, pre-populated
    with automated checks where possible.
    """
    req = await VerificationRequest.find_one(VerificationRequest.uuid == request_uuid)
    if not req:
        return None

    from app.services.quality_service import get_latest_validation, check_verification_readiness

    item_ref = str(req.item_id)
    # For search sets, use uuid
    if req.item_kind == "search_set":
        ss = await SearchSet.find_one(SearchSet.id == req.item_id)
        if ss:
            item_ref = ss.uuid

    readiness = await check_verification_readiness(req.item_kind, item_ref)
    latest = await get_latest_validation(req.item_kind, item_ref)

    result = latest.get("result_snapshot", {}) if latest else {}
    score = latest.get("score") if latest else None
    num_tc = len(result.get("test_cases", result.get("sources", [])))
    num_runs = result.get("num_runs", 0)

    checklist = []

    # Automated checks
    checklist.append({
        "category": "validation",
        "item": "Validation has been run",
        "status": "pass" if latest else "fail",
        "automated": True,
        "detail": f"Score: {score:.0f}" if score else "No validation found",
    })

    checklist.append({
        "category": "validation",
        "item": "Minimum test cases (\u22653)",
        "status": "pass" if num_tc >= 3 else "warning",
        "automated": True,
        "detail": f"{num_tc} test case(s) used",
    })

    checklist.append({
        "category": "validation",
        "item": "Minimum runs per test case (\u22653)",
        "status": "pass" if num_runs >= 3 else "warning",
        "automated": True,
        "detail": f"{num_runs} run(s) per test case",
    })

    # Check challenging fields
    challenging = result.get("challenging_fields", [])
    checklist.append({
        "category": "quality",
        "item": "No challenging fields (all fields \u226590% accuracy & consistency)",
        "status": "pass" if not challenging else "warning",
        "automated": True,
        "detail": f"{len(challenging)} field(s) below threshold" if challenging else "All fields performing well",
    })

    # Check cross-field rules
    cf_score = result.get("cross_field_score")
    if cf_score is not None:
        checklist.append({
            "category": "quality",
            "item": "Cross-field validation passing",
            "status": "pass" if cf_score >= 0.9 else "warning",
            "automated": True,
            "detail": f"{cf_score * 100:.0f}% cross-field compliance",
        })

    # Manual checks for the reviewer
    checklist.append({
        "category": "review",
        "item": "Test cases use representative, diverse source documents",
        "status": "pending",
        "automated": False,
        "detail": "Reviewer should verify test cases cover typical document variations",
    })

    checklist.append({
        "category": "review",
        "item": "Expected values in test cases are correct",
        "status": "pending",
        "automated": False,
        "detail": "Reviewer should spot-check expected values against source documents",
    })

    checklist.append({
        "category": "review",
        "item": "Extraction fields are well-defined and unambiguous",
        "status": "pending",
        "automated": False,
        "detail": "Reviewer should check that field names and descriptions are clear",
    })

    checklist.append({
        "category": "review",
        "item": "Submission metadata is complete",
        "status": "pass" if req.summary and req.description else "warning",
        "automated": True,
        "detail": "Summary and description provided" if req.summary and req.description else "Missing summary or description",
    })

    return {
        "request_uuid": request_uuid,
        "readiness": readiness,
        "checklist": checklist,
        "automated_pass_count": sum(1 for c in checklist if c["automated"] and c["status"] == "pass"),
        "automated_total": sum(1 for c in checklist if c["automated"]),
        "manual_pending_count": sum(1 for c in checklist if not c["automated"] and c["status"] == "pending"),
    }


async def check_auto_approve(request_uuid: str) -> dict:
    """Check if a verification request qualifies for auto-approval based on config thresholds.

    Returns dict with 'auto_approve': bool and 'reason': str.
    """
    req = await VerificationRequest.find_one(VerificationRequest.uuid == request_uuid)
    if not req:
        return {"auto_approve": False, "reason": "Request not found"}

    sys_cfg = await SystemConfig.get_config()
    qc = sys_cfg.get_quality_config()
    auto_cfg = qc.get("auto_approve", {})

    if not auto_cfg.get("enabled", False):
        return {"auto_approve": False, "reason": "Auto-approve is not enabled"}

    min_score = auto_cfg.get("min_score", 95)
    min_test_cases = auto_cfg.get("min_test_cases", 5)
    min_runs = auto_cfg.get("min_runs", 3)

    if not req.validation_score or req.validation_score < min_score:
        return {"auto_approve": False, "reason": f"Score {req.validation_score or 0:.0f} < {min_score} threshold"}

    snap = req.validation_snapshot or {}
    num_tc = len(snap.get("test_cases", snap.get("sources", [])))
    num_runs_val = snap.get("num_runs", 1)

    if num_tc < min_test_cases:
        return {"auto_approve": False, "reason": f"{num_tc} test cases < {min_test_cases} minimum"}

    if num_runs_val < min_runs:
        return {"auto_approve": False, "reason": f"{num_runs_val} runs < {min_runs} minimum"}

    return {"auto_approve": True, "reason": f"Score {req.validation_score:.0f} with {num_tc} test cases and {num_runs_val} runs meets auto-approve thresholds"}


# ---------------------------------------------------------------------------
# Verified Catalog
# ---------------------------------------------------------------------------


def catalog_row_is_openable(item: LibraryItem, underlying: Workflow | SearchSet | KnowledgeBase | None) -> bool:
    """Whether a verified-library row can actually be opened or adopted.

    The library item and the underlying Workflow/SearchSet/KnowledgeBase each
    carry a ``verified`` flag, and only the underlying one gates access
    (``can_view_knowledge_base`` / ``can_view_search_set``). They drift when a
    seed is retired and later reinstated — see
    ``scripts.seed_catalog._reinstate_verified`` — and a row listed in that
    state produces "not found or not accessible" on click. ``underlying`` is
    None when the listing didn't load the document (workflows, whose access
    doesn't key on the flag); such rows pass.
    """
    if underlying is None or not item.verified:
        return True
    return bool(getattr(underlying, "verified", True))


# The one tier vocabulary: what compute_quality_tier emits. Ordered best-first.
_TIER_ORDER = {"excellent": 0, "good": 1, "fair": 2}

# Tier names from before the vocabulary was unified. Rows written then still
# carry them until a re-seed touches them — and rows the seeds no longer cover
# never get re-seeded — so every read maps them rather than trusting storage.
LEGACY_TIERS = {"gold": "excellent", "silver": "good", "bronze": "fair"}


def matches_quality_filter(tier: str | None, score: float | None, regression_pending: bool, requested: str | None) -> bool:
    """Presentation groups use stored configured tiers, never new score thresholds."""
    if not requested:
        return True
    if requested == "review":
        return bool(regression_pending)
    if requested == "unevaluated":
        return score is None and not regression_pending
    if requested in {"strong", "mixed", "improvement"}:
        if score is None or regression_pending:
            return False
        return {"strong": tier in {"excellent", "good"},
                "mixed": tier == "fair",
                "improvement": tier in {None, "poor"}}[requested]
    return tier == requested


def normalize_tier(tier: str | None) -> str | None:
    return LEGACY_TIERS.get(tier, tier) if tier else tier


def adoption_counts(
    library_rows: list[LibraryItem],
    kb_refs: list[KnowledgeBaseReference],
    kb_uuid_to_id: dict[str, str],
    creator_map: dict[tuple[str, str], str] | None = None,
) -> dict[tuple[str, str], int]:
    """Distinct people who adopted each catalog item, keyed (kind, item_id).

    A workflow or extraction is adopted by "Add to Library" from Explore,
    which writes a non-verified LibraryItem pointing at the same object; a
    knowledge base by a KnowledgeBaseReference. Counting distinct users
    rather than rows means re-adding, or moving a bookmark between personal
    and team, does not inflate it. The item's own author is not an adopter —
    creating an item bookmarks it for them — nor is the system user.
    """
    adopters: dict[tuple[str, str], set[str]] = {}
    for row in library_rows:
        if getattr(row, "verified", False):
            continue  # the catalog's own row is not an adoption
        key = (row.kind.value if hasattr(row.kind, "value") else str(row.kind), str(row.item_id))
        adopters.setdefault(key, set()).add(row.added_by_user_id)
    for ref in kb_refs:
        kb_id = kb_uuid_to_id.get(ref.source_kb_uuid)
        if kb_id:
            adopters.setdefault((LibraryItemKind.KNOWLEDGE_BASE.value, kb_id), set()).add(ref.user_id)
    creators = creator_map or {}
    for key, users in adopters.items():
        creator = creators.get(key)
        if creator is not None:
            users.discard(creator)
        users.discard("system")
    return {key: len(users) for key, users in adopters.items()}


# What a validation run writes onto VerifiedItemMetadata (quality_service.update_quality_metadata).
_MEASURED_FIELDS = (
    "quality_score", "quality_tier", "quality_grade", "last_validated_at",
    "validation_run_count", "test_case_count", "consistency",
)


def _aware_dt(value: datetime.datetime) -> datetime.datetime:
    return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)


def with_measured_quality(meta: VerifiedItemMetadata | None, measured: VerifiedItemMetadata | None) -> VerifiedItemMetadata | None:
    """The catalog row, carrying the newer validation result when there is one.

    Extraction and KB validation runs are recorded under the item's uuid, so
    their results land on a uuid-keyed metadata row, while the catalog's row
    (display name, description, org visibility) is keyed by the ObjectId.
    Reading only the ObjectId row dropped every extraction and KB result —
    score, tier, case count and consistency never reached Explore.
    """
    if measured is None or measured is meta or measured.last_validated_at is None:
        return meta
    if meta is None:
        return measured
    if meta.last_validated_at and _aware_dt(meta.last_validated_at) >= _aware_dt(measured.last_validated_at):
        return meta
    merged = copy.copy(meta)
    for field in _MEASURED_FIELDS:
        setattr(merged, field, getattr(measured, field, None))
    return merged


def _quality_sort_key(entry: _CatalogEntry) -> tuple[int, int, float]:
    """Sort key for ``sort=quality``: best tier first, and within a tier a
    measured score outranks a hand-asserted tier (score None) — a catalog
    author typing "excellent" must never rank above a run that earned it."""
    tier = entry.get("quality_tier") or ""
    score = entry.get("quality_score")
    return (_TIER_ORDER.get(tier, 99), 1 if score is None else 0, -(score or 0))


# Catalog filter values for Skills and extractions. Both are stored as search
# sets (set_type "prompt" / "extraction"), so neither is a LibraryItemKind of
# its own. Legacy sets with no set_type count as extractions.
SKILL_KIND_FILTER = "skill"
EXTRACTION_KIND_FILTER = "extraction"
_SEARCH_SET_FILTERS = (SKILL_KIND_FILTER, EXTRACTION_KIND_FILTER, LibraryItemKind.SEARCH_SET.value)


def _is_skill(search_set: SearchSet | None) -> bool:
    return search_set is not None and search_set.set_type == "prompt"


def _search_set_matches(search_set: SearchSet | None, kind_filter: str) -> bool:
    """Whether a search-set row belongs under a search-set catalog filter:
    "skill" keeps Skills, "extraction" extractions, "search_set" all but Skills."""
    if kind_filter == SKILL_KIND_FILTER:
        return _is_skill(search_set)
    if kind_filter == EXTRACTION_KIND_FILTER:
        return search_set is not None and search_set.set_type in ("extraction", None)
    return not _is_skill(search_set)


async def list_verified_items(
    kind_filter: str | None = None,
    search: str | None = None,
    user_org_ancestry: list[str] | None = None,
    quality_tier: str | None = None,
    tag: str | None = None,
    collection_id: str | None = None,
    sort: str | None = None,
    skip: int = 0,
    limit: int = 50,
) -> dict:
    """List verified library items with filtering, sorting, and pagination.

    Returns {"items": [...], "total": int} so the frontend can paginate.
    """
    # If filtering by collection, resolve the item_ids in that collection first
    collection_item_ids: set[str] | None = None
    if collection_id:
        col = await VerifiedCollection.get(PydanticObjectId(collection_id))
        if col:
            collection_item_ids = set(col.item_ids)
        else:
            return {"items": [], "total": 0}

    query: dict = {"verified": True}
    if kind_filter in (SKILL_KIND_FILTER, EXTRACTION_KIND_FILTER):
        query["kind"] = LibraryItemKind.SEARCH_SET.value
    elif kind_filter:
        query["kind"] = kind_filter
    if tag:
        query["tags"] = tag

    items = await LibraryItem.find(query).sort("-created_at").to_list()

    # Deduplicate by (item_id, kind) — keep the first (newest) entry
    seen: set[tuple[str, str]] = set()
    deduped_items = []
    for item in items:
        key = (str(item.item_id), item.kind.value)
        if key not in seen:
            seen.add(key)
            deduped_items.append(item)
    items = deduped_items

    # Collection filter: keep only items whose item_id is in the collection
    if collection_item_ids is not None:
        items = [i for i in items if str(i.item_id) in collection_item_ids]

    # --- Batch-fetch names for all items to avoid N+1 queries ---
    wf_ids = [i.item_id for i in items if i.kind == LibraryItemKind.WORKFLOW]
    ss_ids = [i.item_id for i in items if i.kind == LibraryItemKind.SEARCH_SET]
    kb_ids = [i.item_id for i in items if i.kind == LibraryItemKind.KNOWLEDGE_BASE]

    name_map: dict[str, str] = {}
    workflow_map: dict[str, Workflow] = {}
    workflow_steps: dict[str, WorkflowStep] = {}
    creator_map: dict[tuple[str, str], str] = {}
    # Bundled starter examples carry the seed marker the catalog seeder writes;
    # the listing says so per item, since nobody *here* shared those. Copies
    # ("Add to my library") carry the marker too, so the system owner is what
    # makes one a starter — a colleague's edited copy is their own share.
    starter_ids: set[str] = set()
    if wf_ids:
        wfs = await Workflow.find({"_id": {"$in": wf_ids}}).to_list()
        for wf in wfs:
            name_map[str(wf.id)] = wf.name
            workflow_map[str(wf.id)] = wf
            if (wf.resource_config or {}).get("seed_id") and wf.user_id == "system":
                starter_ids.add(str(wf.id))
            creator_id = wf.created_by_user_id or wf.user_id
            if creator_id:
                creator_map[(LibraryItemKind.WORKFLOW.value, str(wf.id))] = creator_id
    step_ids = [step_id for wf in workflow_map.values() for step_id in wf.steps]
    if step_ids:
        for step in await WorkflowStep.find({"_id": {"$in": step_ids}}).to_list():
            workflow_steps[str(step.id)] = step
    ss_map: dict[str, SearchSet] = {}
    if ss_ids:
        ssets = await SearchSet.find({"_id": {"$in": ss_ids}}).to_list()
        for ss in ssets:
            name_map[str(ss.id)] = ss.title
            ss_map[str(ss.id)] = ss
            if (ss.extraction_config or {}).get("seed_id") and ss.user_id == "system":
                starter_ids.add(str(ss.id))
            if ss.user_id:
                creator_map[(LibraryItemKind.SEARCH_SET.value, str(ss.id))] = ss.user_id
    if kind_filter in _SEARCH_SET_FILTERS:
        # Skills and extractions are stored as search sets, so these filters
        # split one kind — here, before pagination, so a page comes back full.
        items = [i for i in items if _search_set_matches(ss_map.get(str(i.item_id)), kind_filter)]
    if kb_ids:
        kbs = await KnowledgeBase.find({"_id": {"$in": kb_ids}}).to_list()
        for kb in kbs:
            name_map[str(kb.id)] = kb.title
            if (kb.resource_config or {}).get("seed_id") and kb.user_id == "system":
                starter_ids.add(str(kb.id))
            if kb.user_id:
                creator_map[(LibraryItemKind.KNOWLEDGE_BASE.value, str(kb.id))] = kb.user_id

    # --- Batch-fetch all metadata ---
    all_meta = await VerifiedItemMetadata.find_all().to_list()
    meta_map: dict[tuple[str, str], VerifiedItemMetadata] = {}
    for m in all_meta:
        meta_map[(m.item_kind, m.item_id)] = m

    # --- Batch-resolve submitters from latest approved VerificationRequest per item ---
    all_object_ids = [i.item_id for i in items]
    submitter_user_map: dict[tuple[str, str], str] = {}
    if all_object_ids:
        approved_reqs = (
            await VerificationRequest.find(
                {
                    "item_id": {"$in": all_object_ids},
                    "status": VerificationStatus.APPROVED.value,
                }
            )
            .sort("-reviewed_at")
            .to_list()
        )
        for req in approved_reqs:
            key = (req.item_kind, str(req.item_id))
            # First occurrence is the latest (sorted desc)
            submitter_user_map.setdefault(key, req.submitter_user_id)

    # --- Batch-resolve creators + submitters in one shot ---
    all_user_ids = list(creator_map.values()) + list(submitter_user_map.values())
    author_map = await resolve_authors(all_user_ids)

    # --- Batch-fetch KB metrics ---
    kb_map: dict[str, KnowledgeBase] = {}
    if kb_ids:
        kb_docs = await KnowledgeBase.find({"_id": {"$in": kb_ids}}).to_list()
        for kb in kb_docs:
            kb_map[str(kb.id)] = kb

    # "N people use it" — the signal the catalog never had. Adoptions of
    # workflows/extractions are non-verified LibraryItems on the same object;
    # KB adoptions are references keyed by the KB's uuid.
    adoption_rows = (
        await LibraryItem.find({"item_id": {"$in": all_object_ids}, "verified": {"$ne": True}}).to_list()
        if all_object_ids else []
    )
    kb_uuid_to_id = {kb.uuid: kb_id for kb_id, kb in kb_map.items()}
    kb_refs = (
        await KnowledgeBaseReference.find({"source_kb_uuid": {"$in": list(kb_uuid_to_id)}}).to_list()
        if kb_uuid_to_id else []
    )
    adoption_map = adoption_counts(adoption_rows, kb_refs, kb_uuid_to_id, creator_map)

    # --- Build result entries (applying search and org filters) ---
    search_lower = search.lower() if search else None
    results: list[_CatalogEntry] = []
    for item in items:
        item_id_str = str(item.item_id)
        name = name_map.get(item_id_str, "Unknown")
        meta = meta_map.get((item.kind.value, item_id_str))
        underlying_obj = (
            ss_map.get(item_id_str) if item.kind == LibraryItemKind.SEARCH_SET
            else kb_map.get(item_id_str) if item.kind == LibraryItemKind.KNOWLEDGE_BASE
            else None
        )
        if underlying_obj is not None and getattr(underlying_obj, "uuid", None):
            meta = with_measured_quality(meta, meta_map.get((item.kind.value, underlying_obj.uuid)))

        public_description = meta.description if meta else None
        if not public_description:
            source = workflow_map.get(item_id_str) if item.kind == LibraryItemKind.WORKFLOW else kb_map.get(item_id_str) if item.kind == LibraryItemKind.KNOWLEDGE_BASE else None
            public_description = source.description if source else None

        # Search: match against name, display_name, description, and tags
        if search_lower:
            searchable = " ".join(filter(None, [
                name.lower(),
                (meta.display_name or "").lower() if meta else "",
                (public_description or "").lower(),
                " ".join(t.lower() for t in item.tags),
            ]))
            if search_lower not in searchable:
                continue

        # Org visibility
        item_org_ids = meta.organization_ids if meta else []
        if user_org_ancestry is not None and item_org_ids:
            if not set(item_org_ids) & set(user_org_ancestry):
                continue

        # Quality tier filter
        item_tier = normalize_tier(meta.quality_tier) if meta else None
        if not matches_quality_filter(item_tier, meta.quality_score if meta else None,
                                      bool(meta and meta.regression_pending_review), quality_tier):
            continue

        # Don't advertise a row the access check will refuse.
        underlying = None
        if item.kind == LibraryItemKind.KNOWLEDGE_BASE:
            underlying = kb_map.get(item_id_str)
        elif item.kind == LibraryItemKind.SEARCH_SET:
            underlying = ss_map.get(item_id_str)
        if not catalog_row_is_openable(item, underlying):
            logger.warning(
                "verified catalog lists %s %s (%r) but its document has verified=False; "
                "hiding it. Re-run the catalog seed to reinstate it.",
                item.kind.value, item_id_str, name,
            )
            continue

        submitter_id = submitter_user_map.get((item.kind.value, item_id_str))
        submitter_ref = author_map.get(submitter_id) if submitter_id else None
        entry_creator_id = creator_map.get((item.kind.value, item_id_str))
        creator_ref = author_map.get(entry_creator_id) if entry_creator_id else None

        entry: _CatalogEntry = {
            "id": str(item.id),
            "item_id": item_id_str,
            "kind": item.kind.value,
            "name": name,
            "tags": item.tags,
            "verified": item.verified,
            "created_at": item.created_at.isoformat() if item.created_at else None,
            "display_name": meta.display_name if meta else None,
            "description": public_description,
            "markdown": meta.markdown if meta else None,
            "organization_ids": item_org_ids,
            "quality_score": meta.quality_score if meta else None,
            "quality_tier": item_tier,
            # A tier with no measured score behind it is a hand-typed catalog
            # assertion, not a measurement — the badge has to say which.
            "quality_asserted": bool(meta and item_tier and meta.quality_score is None),
            "quality_grade": meta.quality_grade if meta else None,
            "last_validated_at": meta.last_validated_at.isoformat() if meta and meta.last_validated_at else None,
            "validation_run_count": meta.validation_run_count if meta else 0,
            # What qualifies the score: how many cases, how consistent, and
            # how many people already rely on it.
            "test_case_count": meta.test_case_count if meta else 0,
            "consistency": meta.consistency if meta else None,
            "adoption_count": adoption_map.get((item.kind.value, item_id_str), 0),
            "starter": item_id_str in starter_ids,
            # The catalog is where an unfamiliar user picks something to trust,
            # so a regression nobody has reviewed has to travel with the row.
            "regression_pending_review": bool(meta and meta.regression_pending_review),
            "submitted_by": submitter_ref.model_dump() if submitter_ref else None,
            "created_by": creator_ref.model_dump() if creator_ref else None,
            # Static credit shaped like an AuthorRef so the UI can fall back
            # to it when the live submitter/creator doesn't exist locally
            # (e.g. items distributed via the seeded catalog).
            "credit": (
                {"user_id": "credit", "name": meta.credit_name, "email": None,
                 "org": meta.credit_org}
                if meta and meta.credit_name else None
            ),
        }

        # Describe the published configuration, never submission-only examples,
        # credentials, destination URLs, or names of private fixed documents.
        if item.kind == LibraryItemKind.WORKFLOW:
            entry_wf = workflow_map.get(item_id_str)
            if entry_wf:
                steps = [workflow_steps[str(s)] for s in entry_wf.steps if str(s) in workflow_steps]
                entry["usage"] = describe_catalog_usage("workflow", entry_wf, steps)
                if len(steps) != len(entry_wf.steps):
                    entry["usage"]["output"] = "Output details are incomplete. Open the workflow to review its setup."
                    entry["usage"]["output_names"] = []
                    entry["usage"]["notes"].append("Some configured steps could not be loaded.")
        elif item.kind == LibraryItemKind.SEARCH_SET:
            entry_ss = ss_map.get(item_id_str)
            if entry_ss:
                entry["set_type"] = entry_ss.set_type
                entry["usage"] = describe_catalog_usage("search_set", entry_ss)
        elif item.kind == LibraryItemKind.KNOWLEDGE_BASE:
            entry_kb = kb_map.get(item_id_str)
            if entry_kb:
                entry["usage"] = describe_catalog_usage("knowledge_base", entry_kb)

        # KB-specific metrics (from batch)
        if item.kind == LibraryItemKind.KNOWLEDGE_BASE:
            entry_kb = kb_map.get(item_id_str)
            if entry_kb:
                entry["total_sources"] = entry_kb.total_sources
                entry["total_chunks"] = entry_kb.total_chunks
                entry["sources_ready"] = entry_kb.sources_ready
                entry["kb_status"] = entry_kb.status
                entry["source_uuid"] = entry_kb.uuid

        # Search set UUID (for navigation)
        if item.kind == LibraryItemKind.SEARCH_SET:
            entry_ss = ss_map.get(item_id_str)
            if entry_ss:
                entry["source_uuid"] = entry_ss.uuid

        # Workflow: use MongoDB _id as source_uuid (workspace routes by _id)
        if item.kind == LibraryItemKind.WORKFLOW:
            entry["source_uuid"] = item_id_str

        results.append(entry)

    # --- Sort ---
    if sort == "quality":
        results.sort(key=_quality_sort_key)
    elif sort == "name":
        results.sort(key=lambda e: (e.get("display_name") or e.get("name") or "").lower())
    elif sort == "validations":
        results.sort(key=lambda e: -(e.get("validation_run_count") or 0))
    elif sort == "adoption":
        results.sort(key=lambda e: -(e.get("adoption_count") or 0))
    # default: already sorted by created_at desc from the DB query

    total = len(results)
    paginated = results[skip : skip + limit]
    return {"items": paginated, "total": total}


async def get_visible_verified_item_ids(
    user_org_ancestry: list[str] | None = None,
    kind: str | None = None,
) -> set[str]:
    """Return the item_ids that are currently verified AND visible to this user.

    Collection badge counts must use this rather than ``len(item_ids)``: a
    collection's ``item_ids`` is a static curated list that can still point to
    items which were later un-verified, deleted, or are org-scoped to an org the
    viewer isn't in. Those are dropped by ``list_verified_items`` when the
    category is opened, so a raw ``len(item_ids)`` over-counts (e.g. badge says
    "8 items" but only 2 actually render). This applies the same verified +
    org-visibility filter so the badge matches the list.

    ``kind`` restricts the result to one item kind (e.g. "knowledge_base") for
    views that list a single kind — collections mix kinds, so a kind-agnostic
    count over-states what such a view will render.
    """
    query: dict = {"verified": True}
    if kind is not None:
        query["kind"] = kind
    items = await LibraryItem.find(query).to_list()
    all_meta = await VerifiedItemMetadata.find_all().to_list()
    meta_map: dict[tuple[str, str], VerifiedItemMetadata] = {
        (m.item_kind, m.item_id): m for m in all_meta
    }
    ancestry = set(user_org_ancestry) if user_org_ancestry is not None else None
    visible: set[str] = set()
    for item in items:
        item_id_str = str(item.item_id)
        meta = meta_map.get((item.kind.value, item_id_str))
        item_org_ids = meta.organization_ids if meta else []
        # Org-scoped items only show to members of a matching org; un-scoped
        # items are visible to everyone.
        if ancestry is not None and item_org_ids and not (set(item_org_ids) & ancestry):
            continue
        visible.add(item_id_str)
    return visible


async def get_item_metadata(item_kind: str, item_id: str) -> dict | None:
    """Get metadata for a verified item."""
    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == item_kind,
        VerifiedItemMetadata.item_id == item_id,
    )
    if not meta:
        return None
    return {
        "id": str(meta.id),
        "item_kind": meta.item_kind,
        "item_id": meta.item_id,
        "display_name": meta.display_name,
        "description": meta.description,
        "markdown": meta.markdown,
        "organization_ids": meta.organization_ids,
        "credit_name": meta.credit_name,
        "credit_org": meta.credit_org,
        "updated_at": meta.updated_at.isoformat() if meta.updated_at else None,
        "updated_by_user_id": meta.updated_by_user_id,
        "quality_score": meta.quality_score,
        "quality_tier": normalize_tier(meta.quality_tier),
        "quality_grade": meta.quality_grade,
        "last_validated_at": meta.last_validated_at.isoformat() if meta.last_validated_at else None,
        "validation_run_count": meta.validation_run_count,
        "test_case_count": meta.test_case_count,
        "consistency": meta.consistency,
        "official_baseline": meta.official_baseline,
        "official_baseline_pinned_at": meta.official_baseline_pinned_at.isoformat() if meta.official_baseline_pinned_at else None,
        "official_baseline_source_run_uuid": meta.official_baseline_source_run_uuid,
        "official_baseline_score": meta.official_baseline_score,
        "official_baseline_pinned_by_user_id": meta.official_baseline_pinned_by_user_id,
        "official_baseline_history": meta.official_baseline_history,
        "last_drift_check_at": meta.last_drift_check_at.isoformat() if meta.last_drift_check_at else None,
        "last_drift_score": meta.last_drift_score,
        "coverage": _coverage_status(meta),
    }


async def update_item_metadata(
    item_kind: str,
    item_id: str,
    user_id: str,
    display_name: str | None = None,
    description: str | None = None,
    markdown: str | None = None,
    organization_ids: list[str] | None = None,
    credit_name: str | None = None,
    credit_org: str | None = None,
) -> dict:
    """Upsert metadata for a verified item."""
    now = datetime.datetime.now(datetime.timezone.utc)
    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == item_kind,
        VerifiedItemMetadata.item_id == item_id,
    )
    if meta:
        if display_name is not None:
            meta.display_name = display_name
        if description is not None:
            meta.description = description
        if markdown is not None:
            meta.markdown = markdown
        if organization_ids is not None:
            meta.organization_ids = organization_ids
        if credit_name is not None:
            meta.credit_name = credit_name
        if credit_org is not None:
            meta.credit_org = credit_org
        meta.updated_at = now
        meta.updated_by_user_id = user_id
        await meta.save()
    else:
        meta = VerifiedItemMetadata(
            item_kind=item_kind,
            item_id=item_id,
            display_name=display_name,
            description=description,
            markdown=markdown,
            organization_ids=organization_ids or [],
            credit_name=credit_name,
            credit_org=credit_org,
            updated_at=now,
            updated_by_user_id=user_id,
        )
        await meta.insert()

    # Org scoping is enforced on the KnowledgeBase document itself
    # (can_view_knowledge_base) while the catalog filters on this metadata.
    # Mirror the scope onto the KB so "visible in the catalog" and
    # "adoptable" can't diverge.
    if item_kind == "knowledge_base" and organization_ids is not None:
        try:
            kb = await KnowledgeBase.get(PydanticObjectId(item_id))
        except Exception:
            kb = None
        if kb and kb.organization_ids != organization_ids:
            kb.organization_ids = organization_ids
            await kb.save()

    return {
        "id": str(meta.id),
        "item_kind": meta.item_kind,
        "item_id": meta.item_id,
        "display_name": meta.display_name,
        "description": meta.description,
        "markdown": meta.markdown,
        "organization_ids": meta.organization_ids,
        "updated_at": meta.updated_at.isoformat() if meta.updated_at else None,
        "updated_by_user_id": meta.updated_by_user_id,
    }


async def _pin_official_baseline(req: VerificationRequest, reviewer_user_id: str) -> None:
    """Freeze the validation snapshot (and any examiner additions) as the catalog baseline.

    Phase A: writes to VerifiedItemMetadata.official_baseline at approval time.
    Combined with Phase C examiner additions if present on the request.
    """
    combined = _merge_baseline(req.item_kind, req.validation_snapshot, req.examiner_baseline_additions)
    if not combined:
        # No baseline to pin — examiner approved without any validation evidence.
        return

    item_id_str = str(req.item_id)
    now = datetime.datetime.now(datetime.timezone.utc)

    # Source run uuid: prefer examiner run, fall back to submitter snapshot
    source_run_uuid = None
    if req.examiner_baseline_additions and req.examiner_baseline_additions.get("run_uuid"):
        source_run_uuid = req.examiner_baseline_additions.get("run_uuid")
    elif req.validation_snapshot and isinstance(req.validation_snapshot, dict):
        source_run_uuid = req.validation_snapshot.get("run_uuid") or req.validation_snapshot.get("_examiner_run_uuid")

    score = req.validation_score
    if combined.get("_examiner_run_score") is not None:
        score = combined["_examiner_run_score"]

    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == req.item_kind,
        VerifiedItemMetadata.item_id == item_id_str,
    )
    history_entry = {
        "pinned_at": now.isoformat(),
        "pinned_by_user_id": reviewer_user_id,
        "source_run_uuid": source_run_uuid,
        "score": score,
        "trigger": "approval",
        "examiner_curated": bool(req.examiner_baseline_additions),
        "request_uuid": req.uuid,
    }

    if meta:
        # If there's an existing baseline, archive it before overwriting
        if meta.official_baseline:
            meta.official_baseline_history.append({
                "archived_at": now.isoformat(),
                "previous_pinned_at": meta.official_baseline_pinned_at.isoformat() if meta.official_baseline_pinned_at else None,
                "previous_score": meta.official_baseline_score,
                "previous_source_run_uuid": meta.official_baseline_source_run_uuid,
            })
        meta.official_baseline = combined
        meta.official_baseline_pinned_at = now
        meta.official_baseline_source_run_uuid = source_run_uuid
        meta.official_baseline_score = score
        meta.official_baseline_pinned_by_user_id = reviewer_user_id
        meta.official_baseline_history.append(history_entry)
        meta.updated_at = now
        meta.updated_by_user_id = reviewer_user_id
        await meta.save()
    else:
        meta = VerifiedItemMetadata(
            item_kind=req.item_kind,
            item_id=item_id_str,
            official_baseline=combined,
            official_baseline_pinned_at=now,
            official_baseline_source_run_uuid=source_run_uuid,
            official_baseline_score=score,
            official_baseline_pinned_by_user_id=reviewer_user_id,
            official_baseline_history=[history_entry],
            updated_at=now,
            updated_by_user_id=reviewer_user_id,
        )
        await meta.insert()


# ---------------------------------------------------------------------------
# Phase C: examiner authoring during review
# ---------------------------------------------------------------------------


async def claim_request(request_uuid: str, user_id: str) -> dict:
    """Soft-lock a verification request to a reviewer so two examiners don't duplicate work."""
    req = await VerificationRequest.find_one(VerificationRequest.uuid == request_uuid)
    if not req:
        raise ValueError("Request not found")

    now = datetime.datetime.now(datetime.timezone.utc)
    # Honor existing claim unless it's expired
    if req.claimed_by_user_id and req.claimed_by_user_id != user_id and req.claimed_at:
        age = (now - req.claimed_at).total_seconds() / 60
        if age < CLAIM_TTL_MINUTES:
            raise ValueError(f"Already claimed by another reviewer (held for {int(age)} minute(s))")

    req.claimed_by_user_id = user_id
    req.claimed_at = now
    if req.status == VerificationStatus.SUBMITTED.value:
        req.status = VerificationStatus.IN_REVIEW.value
    await req.save()
    return {"ok": True, "claimed_at": now.isoformat()}


async def release_claim(request_uuid: str, user_id: str) -> dict:
    """Release a claim lock — called on explicit unclaim or tab close."""
    req = await VerificationRequest.find_one(VerificationRequest.uuid == request_uuid)
    if not req:
        raise ValueError("Request not found")
    # Only the holder can release (or claim has expired)
    if req.claimed_by_user_id and req.claimed_by_user_id != user_id and req.claimed_at:
        age = (datetime.datetime.now(datetime.timezone.utc) - req.claimed_at).total_seconds() / 60
        if age < CLAIM_TTL_MINUTES:
            raise ValueError("Claim is held by another reviewer")
    req.claimed_by_user_id = None
    req.claimed_at = None
    await req.save()
    return {"ok": True}


async def set_examiner_additions(
    request_uuid: str,
    user_id: str,
    additions: dict,
) -> dict:
    """Persist examiner-curated baseline additions on a verification request.

    Additions shape (by kind):
        search_set: {"test_cases": [{document_uuid, expected: {field: value, ...}}, ...]}
        knowledge_base: {"queries": [{query, expected_answer?, expected_chunks?}, ...]}
        workflow: {"regression_inputs": [{input, expected_output?}, ...], "checks": [...]}

    Optionally carries {"run_uuid": str, "run_score": float} from a Run Now action.
    """
    req = await VerificationRequest.find_one(VerificationRequest.uuid == request_uuid)
    if not req:
        raise ValueError("Request not found")
    # Soft-respect the claim lock — non-holders get a warning but it's not a hard block
    # (the lock exists to avoid simultaneous editing, not to gate access)
    if req.claimed_by_user_id and req.claimed_by_user_id != user_id and req.claimed_at:
        age = (datetime.datetime.now(datetime.timezone.utc) - req.claimed_at).total_seconds() / 60
        if age < CLAIM_TTL_MINUTES:
            raise ValueError("Another reviewer is currently editing this request")

    req.examiner_baseline_additions = additions or None
    await req.save()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Phase D: catalog coverage view + retroactive baseline
# ---------------------------------------------------------------------------


async def list_catalog_coverage(
    kind_filter: str | None = None,
    coverage_filter: str | None = None,
    limit: int = 200,
) -> dict:
    """List all verified catalog items with their validation coverage status.

    Used by the admin Catalog tab to triage which verified items lack pinned baselines.
    Coverage values: ``none``, ``snapshot_only``, ``pinned_baseline``, ``drift_checked``.
    """
    items_query: dict = {"verified": True}
    if kind_filter:
        items_query["kind"] = kind_filter
    items = await LibraryItem.find(items_query).sort("-created_at").to_list()

    # Dedupe by (item_id, kind)
    seen: set[tuple[str, str]] = set()
    deduped: list[LibraryItem] = []
    for it in items:
        key = (str(it.item_id), it.kind.value)
        if key not in seen:
            seen.add(key)
            deduped.append(it)
    items = deduped

    # Batch-fetch metadata + names
    all_meta = await VerifiedItemMetadata.find_all().to_list()
    meta_map: dict[tuple[str, str], VerifiedItemMetadata] = {
        (m.item_kind, m.item_id): m for m in all_meta
    }
    wf_ids = [i.item_id for i in items if i.kind == LibraryItemKind.WORKFLOW]
    ss_ids = [i.item_id for i in items if i.kind == LibraryItemKind.SEARCH_SET]
    kb_ids = [i.item_id for i in items if i.kind == LibraryItemKind.KNOWLEDGE_BASE]
    name_map: dict[str, str] = {}
    if wf_ids:
        for wf in await Workflow.find({"_id": {"$in": wf_ids}}).to_list():
            name_map[str(wf.id)] = wf.name
    if ss_ids:
        for ss in await SearchSet.find({"_id": {"$in": ss_ids}}).to_list():
            name_map[str(ss.id)] = ss.title
    if kb_ids:
        for kb in await KnowledgeBase.find({"_id": {"$in": kb_ids}}).to_list():
            name_map[str(kb.id)] = kb.title

    rows: list[dict] = []
    coverage_order = {"none": 0, "snapshot_only": 1, "pinned_baseline": 2, "drift_checked": 3}
    for it in items:
        item_id_str = str(it.item_id)
        meta = meta_map.get((it.kind.value, item_id_str))
        coverage = _coverage_status(meta)
        if coverage_filter and coverage != coverage_filter:
            continue
        rows.append({
            "item_kind": it.kind.value,
            "item_id": item_id_str,
            "name": name_map.get(item_id_str, "Unknown"),
            "coverage": coverage,
            "coverage_order": coverage_order.get(coverage, 99),
            "quality_score": meta.quality_score if meta else None,
            "quality_tier": normalize_tier(meta.quality_tier) if meta else None,
            "quality_asserted": bool(meta and meta.quality_tier and meta.quality_score is None),
            "last_validated_at": meta.last_validated_at.isoformat() if meta and meta.last_validated_at else None,
            "official_baseline_pinned_at": meta.official_baseline_pinned_at.isoformat() if meta and meta.official_baseline_pinned_at else None,
            "official_baseline_score": meta.official_baseline_score if meta else None,
            "official_baseline_test_case_count": (
                len((meta.official_baseline or {}).get("test_cases", []))
                + len((meta.official_baseline or {}).get("queries", []))
                + len((meta.official_baseline or {}).get("example_inputs", []))
            ) if meta and meta.official_baseline else 0,
            "last_drift_check_at": meta.last_drift_check_at.isoformat() if meta and meta.last_drift_check_at else None,
            "last_drift_score": meta.last_drift_score if meta else None,
            "last_drift_basis": meta.last_drift_basis if meta else None,
        })

    rows.sort(key=lambda r: (r["coverage_order"], -(r["quality_score"] or 0)))
    return {"items": rows[:limit], "total": len(rows)}


async def pin_retroactive_baseline(
    item_kind: str,
    item_id: str,
    baseline: dict,
    user_id: str,
    source_run_uuid: str | None = None,
    score: float | None = None,
) -> dict:
    """Establish or update an official baseline for an already-verified catalog item.

    Used by Phase D Catalog tab when admins backfill validation for legacy items.
    Returns a dict including ``live_passes_baseline: bool | None`` so the UI can
    soft-warn if the live config doesn't currently meet the new baseline.
    """
    item_id_str = str(item_id)
    now = datetime.datetime.now(datetime.timezone.utc)

    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == item_kind,
        VerifiedItemMetadata.item_id == item_id_str,
    )
    history_entry = {
        "pinned_at": now.isoformat(),
        "pinned_by_user_id": user_id,
        "source_run_uuid": source_run_uuid,
        "score": score,
        "trigger": "retroactive",
    }

    if meta:
        if meta.official_baseline:
            meta.official_baseline_history.append({
                "archived_at": now.isoformat(),
                "previous_pinned_at": meta.official_baseline_pinned_at.isoformat() if meta.official_baseline_pinned_at else None,
                "previous_score": meta.official_baseline_score,
                "previous_source_run_uuid": meta.official_baseline_source_run_uuid,
            })
        meta.official_baseline = baseline
        meta.official_baseline_pinned_at = now
        meta.official_baseline_source_run_uuid = source_run_uuid
        meta.official_baseline_score = score
        meta.official_baseline_pinned_by_user_id = user_id
        meta.official_baseline_history.append(history_entry)
        meta.updated_at = now
        meta.updated_by_user_id = user_id
        await meta.save()
    else:
        meta = VerifiedItemMetadata(
            item_kind=item_kind,
            item_id=item_id_str,
            official_baseline=baseline,
            official_baseline_pinned_at=now,
            official_baseline_source_run_uuid=source_run_uuid,
            official_baseline_score=score,
            official_baseline_pinned_by_user_id=user_id,
            official_baseline_history=[history_entry],
            updated_at=now,
            updated_by_user_id=user_id,
        )
        await meta.insert()

    # Soft check: does the live config currently pass its own new baseline?
    # Compare against the existing latest validation score as a cheap proxy.
    # (Drift monitoring re-runs the pinned baseline only when
    # quality_config.monitoring.baseline_reexecution is enabled and the item
    # is an extraction set; otherwise it keeps comparing this same proxy.)
    live_passes: bool | None = None
    if score is not None and meta.quality_score is not None:
        live_passes = meta.quality_score >= score - 5  # 5pt tolerance

    return {
        "ok": True,
        "pinned_at": now.isoformat(),
        "live_passes_baseline": live_passes,
        "live_score": meta.quality_score,
        "pinned_score": score,
    }


async def unverify_item(item_id: str, item_kind: str) -> dict:
    """Remove verified status from a library item and remove from verified library."""
    from app.services.library_service import get_or_create_verified_library

    obj_id = PydanticObjectId(item_id)
    if item_kind == "workflow":
        wf = await Workflow.get(obj_id)
        if wf:
            wf.verified = False
            await wf.save()
    elif item_kind == "search_set":
        ss = await SearchSet.get(obj_id)
        if ss:
            ss.verified = False
            await ss.save()
    elif item_kind == "knowledge_base":
        kb = await KnowledgeBase.get(obj_id)
        if kb:
            kb.verified = False
            await kb.save()

    items = await LibraryItem.find(
        LibraryItem.item_id == obj_id,
        LibraryItem.kind == LibraryItemKind(item_kind),
    ).to_list()
    for item in items:
        item.verified = False
        await item.save()

    # Remove from the global verified library
    verified_lib = await get_or_create_verified_library()
    verified_items = await LibraryItem.find(
        {"_id": {"$in": verified_lib.items}},
        LibraryItem.item_id == obj_id,
        LibraryItem.kind == LibraryItemKind(item_kind),
    ).to_list()
    for vi in verified_items:
        verified_lib.items = [i for i in verified_lib.items if i != vi.id]
        await vi.delete()
    if verified_items:
        verified_lib.updated_at = datetime.datetime.now(datetime.timezone.utc)
        await verified_lib.save()

    return {"ok": True, "unverified_count": len(items)}


# ---------------------------------------------------------------------------
# Collections
# ---------------------------------------------------------------------------


async def list_collections() -> list[dict]:
    """List all verified collections."""
    collections = await VerifiedCollection.find_all().sort("-updated_at").to_list()
    return [_collection_to_dict(c) for c in collections]


async def create_collection(
    title: str,
    user_id: str,
    description: str | None = None,
    featured: bool | None = None,
) -> dict:
    """Create a new verified collection."""
    now = datetime.datetime.now(datetime.timezone.utc)
    col = VerifiedCollection(
        title=title,
        description=description,
        featured=featured or False,
        created_by_user_id=user_id,
        created_at=now,
        updated_at=now,
    )
    await col.insert()
    return _collection_to_dict(col)


async def update_collection(
    collection_id: str,
    title: str | None = None,
    description: str | None = None,
    featured: bool | None = None,
) -> dict | None:
    """Update a collection's title, description, and/or featured status."""
    col = await VerifiedCollection.get(PydanticObjectId(collection_id))
    if not col:
        return None
    if title is not None:
        col.title = title
    if description is not None:
        col.description = description
    if featured is not None:
        col.featured = featured
    col.updated_at = datetime.datetime.now(datetime.timezone.utc)
    await col.save()
    return _collection_to_dict(col)


async def delete_collection(collection_id: str) -> bool:
    """Delete a collection."""
    col = await VerifiedCollection.get(PydanticObjectId(collection_id))
    if not col:
        return False
    await col.delete()
    return True


async def add_to_collection(collection_id: str, item_id: str) -> dict | None:
    """Add an item to a collection."""
    col = await VerifiedCollection.get(PydanticObjectId(collection_id))
    if not col:
        return None
    if item_id not in col.item_ids:
        col.item_ids.append(item_id)
        col.updated_at = datetime.datetime.now(datetime.timezone.utc)
        await col.save()
    return _collection_to_dict(col)


async def remove_from_collection(collection_id: str, item_id: str) -> dict | None:
    """Remove an item from a collection."""
    col = await VerifiedCollection.get(PydanticObjectId(collection_id))
    if not col:
        return None
    if item_id in col.item_ids:
        col.item_ids.remove(item_id)
        col.updated_at = datetime.datetime.now(datetime.timezone.utc)
        await col.save()
    return _collection_to_dict(col)


# ---------------------------------------------------------------------------
# Examiner management
# ---------------------------------------------------------------------------


async def list_examiners() -> list[dict]:
    """List all users with examiner status (includes admins)."""
    users = await User.find(
        {"$or": [{"is_examiner": True}, {"is_admin": True}]}
    ).to_list()
    return [
        {
            "user_id": u.user_id,
            "name": u.name,
            "email": u.email,
            "is_examiner": u.is_examiner or u.is_admin,
        }
        for u in users
    ]


async def set_examiner(user_id: str, is_examiner: bool) -> dict:
    """Grant or revoke examiner status on a user."""
    user = await User.find_one(User.user_id == user_id)
    if not user:
        raise ValueError("User not found")
    user.is_examiner = is_examiner
    await user.save()
    return {
        "user_id": user.user_id,
        "name": user.name,
        "email": user.email,
        "is_examiner": user.is_examiner,
    }


async def search_users(query: str, limit: int = 20) -> list[dict]:
    """Search users by name or email for examiner management."""
    import re
    regex = re.compile(re.escape(query), re.IGNORECASE)
    users = await User.find(
        {"$or": [{"name": {"$regex": regex}}, {"email": {"$regex": regex}}]}
    ).limit(limit).to_list()
    return [
        {
            "user_id": u.user_id,
            "name": u.name,
            "email": u.email,
            "is_examiner": u.is_examiner,
        }
        for u in users
    ]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _mark_kb_verified(item_id: PydanticObjectId) -> None:
    """Set verified=True on a KnowledgeBase and add to the verified library.

    User-defined KB tags are copied onto the verified LibraryItem so they
    surface in the Explore catalog; subsequent edits flow through
    sync_verified_kb_tags() from knowledge_service.update_knowledge_base.
    """
    from app.services.library_service import get_or_create_verified_library

    kb = await KnowledgeBase.get(item_id)
    if not kb:
        return
    kb.verified = True
    await kb.save()

    kb_tags = list(kb.tags or [])

    # Add a verified LibraryItem to the global verified library
    verified_lib = await get_or_create_verified_library()
    verified_item_ids = list(verified_lib.items) if verified_lib.items else []

    existing_in_verified = await LibraryItem.find(
        {"_id": {"$in": verified_item_ids}},
        LibraryItem.item_id == item_id,
        LibraryItem.kind == LibraryItemKind.KNOWLEDGE_BASE,
    ).to_list() if verified_item_ids else []

    if existing_in_verified:
        for existing in existing_in_verified:
            if existing.tags != kb_tags:
                existing.tags = kb_tags
                await existing.save()
    else:
        now = datetime.datetime.now(datetime.timezone.utc)
        new_item = LibraryItem(
            item_id=item_id,
            kind=LibraryItemKind.KNOWLEDGE_BASE,
            added_by_user_id="system",
            verified=True,
            tags=kb_tags,
            created_at=now,
        )
        await new_item.insert()
        if new_item.id is None:
            raise RuntimeError("Inserted library item has no identity")
        verified_lib.items.append(new_item.id)
        verified_lib.updated_at = now
        await verified_lib.save()


async def sync_verified_kb_tags(kb: KnowledgeBase) -> None:
    """Push the KB's current tags onto its verified LibraryItem(s), if any.

    Called after a user edits tags on a verified KB so the Explore catalog
    stays in sync. No-op for unverified KBs or KBs with no catalog entry.
    """
    if not kb.verified:
        return
    from app.services.library_service import get_or_create_verified_library

    verified_lib = await get_or_create_verified_library()
    if not verified_lib.items:
        return

    items = await LibraryItem.find(
        {"_id": {"$in": list(verified_lib.items)}},
        LibraryItem.item_id == kb.id,
        LibraryItem.kind == LibraryItemKind.KNOWLEDGE_BASE,
    ).to_list()

    new_tags = list(kb.tags or [])
    for item in items:
        if item.tags != new_tags:
            item.tags = new_tags
            await item.save()


async def sync_verified_kb_org_scope(kb: KnowledgeBase) -> None:
    """Push the KB's org scoping onto its catalog metadata, if any.

    Called after a user edits organization_ids on a verified KB so the Explore
    catalog's visibility filter (VerifiedItemMetadata.organization_ids) stays
    in step with the access check (KnowledgeBase.organization_ids). No-op for
    unverified KBs or KBs with no catalog metadata row.
    """
    if not kb.verified:
        return
    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == "knowledge_base",
        VerifiedItemMetadata.item_id == str(kb.id),
    )
    new_org_ids = list(kb.organization_ids or [])
    if meta and meta.organization_ids != new_org_ids:
        meta.organization_ids = new_org_ids
        await meta.save()


async def _mark_item_verified(item_id: PydanticObjectId, item_kind: str) -> None:
    """Mark the underlying item as verified and add to the verified library."""
    from app.services.library_service import get_or_create_verified_library

    # Mark verified on the underlying object (workflow / search_set)
    if item_kind == "workflow":
        wf = await Workflow.get(item_id)
        if wf:
            wf.verified = True
            await wf.save()
    elif item_kind == "search_set":
        ss = await SearchSet.get(item_id)
        if ss:
            ss.verified = True
            await ss.save()

    # Add a verified LibraryItem to the global verified library (if not already present)
    verified_lib = await get_or_create_verified_library()
    verified_item_ids = set(verified_lib.items) if verified_lib.items else set()

    # Check if this item is already in the verified library. The submitter's own
    # LibraryItem is often already attached to the verified library at submission
    # time but with verified=False — flip it to True rather than silently leaving
    # it unverified (or creating a duplicate).
    existing_in_verified = await LibraryItem.find(
        {"_id": {"$in": list(verified_item_ids)}},
        {"item_id": item_id, "kind": item_kind},
    ).to_list() if verified_item_ids else []

    now = datetime.datetime.now(datetime.timezone.utc)
    if existing_in_verified:
        for li in existing_in_verified:
            if not li.verified:
                li.verified = True
                await li.save()
    else:
        new_item = LibraryItem(
            item_id=item_id,
            kind=LibraryItemKind(item_kind),
            added_by_user_id="system",
            verified=True,
            tags=[],
            created_at=now,
        )
        await new_item.insert()
        if new_item.id is None:
            raise RuntimeError("Inserted library item has no identity")
        verified_lib.items.append(new_item.id)
        verified_lib.updated_at = now
        await verified_lib.save()


async def _get_item_name(item_kind: str, item_id: PydanticObjectId) -> str:
    if item_kind == "workflow":
        wf = await Workflow.get(item_id)
        return wf.name if wf else "Unknown workflow"
    elif item_kind == "knowledge_base":
        kb = await KnowledgeBase.get(item_id)
        return kb.title if kb else "Unknown knowledge base"
    else:
        ss = await SearchSet.get(item_id)
        return ss.title if ss else "Unknown extraction"


async def _request_to_dict(
    req: VerificationRequest,
    submitter_ref: AuthorRef | None = None,
) -> dict:
    # Resolve item_uuid for search_set and knowledge_base items
    item_uuid = None
    if req.item_kind == "search_set":
        ss = await SearchSet.get(req.item_id)
        if ss and hasattr(ss, "uuid"):
            item_uuid = ss.uuid
    elif req.item_kind == "knowledge_base":
        kb = await KnowledgeBase.get(req.item_id)
        if kb:
            item_uuid = kb.uuid

    return {
        "id": str(req.id),
        "uuid": req.uuid,
        "item_kind": req.item_kind,
        "item_id": str(req.item_id),
        "item_uuid": item_uuid,
        "status": req.status,
        "submitter_user_id": req.submitter_user_id,
        "submitter_name": req.submitter_name,
        "submitter_org": req.submitter_org,
        "submitter_role": req.submitter_role,
        "submitter": submitter_ref.model_dump() if submitter_ref else None,
        "summary": req.summary,
        "description": req.description,
        "category": req.category,
        "item_version_hash": req.item_version_hash,
        "run_instructions": req.run_instructions,
        "evaluation_notes": req.evaluation_notes,
        "known_limitations": req.known_limitations,
        "example_inputs": req.example_inputs,
        "expected_outputs": req.expected_outputs,
        "dependencies": req.dependencies,
        "intended_use_tags": req.intended_use_tags,
        "test_files": req.test_files,
        "reviewer_user_id": req.reviewer_user_id,
        "reviewer_notes": req.reviewer_notes,
        "submitted_at": req.submitted_at.isoformat() if req.submitted_at else None,
        "reviewed_at": req.reviewed_at.isoformat() if req.reviewed_at else None,
        "validation_snapshot": req.validation_snapshot,
        "validation_score": req.validation_score,
        "validation_tier": req.validation_tier,
        "validation_origin": req.validation_origin,
        "examiner_baseline_additions": req.examiner_baseline_additions,
        "claimed_by_user_id": req.claimed_by_user_id,
        "claimed_at": req.claimed_at.isoformat() if req.claimed_at else None,
        "return_guidance": req.return_guidance,
    }


def _collection_to_dict(col: VerifiedCollection) -> dict:
    return {
        "id": str(col.id),
        "title": col.title,
        "description": col.description,
        "promo_image_url": col.promo_image_url,
        "featured": col.featured,
        "item_ids": col.item_ids,
        "created_by_user_id": col.created_by_user_id,
        "created_at": col.created_at.isoformat() if col.created_at else None,
        "updated_at": col.updated_at.isoformat() if col.updated_at else None,
    }


async def _notify_examiners(req: VerificationRequest) -> None:
    """Tell admins and examiners that a new submission is waiting in the queue.

    Best-effort: a notification or mail failure must never fail the submission
    itself. Without this, submissions landed silently and sat unreviewed until
    someone happened to open the queue.
    """
    try:
        from app.services import notification_service

        item_name = await _get_item_name(req.item_kind, req.item_id)
        submitter = await User.find_one(User.user_id == req.submitter_user_id)
        submitter_display = req.submitter_name or (submitter.name if submitter else None) or req.submitter_user_id

        reviewers = await User.find(
            {"$or": [{"is_admin": True}, {"is_examiner": True}]}
        ).to_list()

        for reviewer in reviewers:
            if reviewer.user_id == req.submitter_user_id:
                continue  # don't notify a reviewer about their own submission
            await notification_service.create_notification(
                user_id=reviewer.user_id,
                kind="verification_submitted",
                title=f'New submission: "{item_name}"',
                body=f"{submitter_display} asked to share a {req.item_kind.replace('_', ' ')} with everyone.",
                link=f"/verification?request={req.uuid}",
                item_kind=req.item_kind,
                item_id=str(req.item_id),
                item_name=item_name,
                request_uuid=req.uuid,
            )

            if not reviewer.email:
                continue
            from app.config import Settings
            from app.services.email_service import send_email, verification_submitted_email

            settings = Settings()
            subject, html = verification_submitted_email(
                reviewer_name=reviewer.name or reviewer.user_id,
                submitter_name=submitter_display,
                item_kind=req.item_kind,
                item_name=item_name,
                summary=req.summary,
                frontend_url=settings.frontend_url,
                request_uuid=req.uuid,
            )
            await send_email(reviewer.email, subject, html, settings, email_type="verification_submitted")
    except Exception:
        logger.exception("Failed to notify examiners of verification request %s", req.uuid)


async def _notify_submitter(
    req: VerificationRequest,
    new_status: str,
    reviewer_notes: str | None,
) -> None:
    """Send a notification and email to the submitter when their request status changes."""
    from app.services import notification_service

    item_name = await _get_item_name(req.item_kind, req.item_id)

    status_config = {
        VerificationStatus.APPROVED.value: {
            "kind": "verification_approved",
            "title": f'"{item_name}" is now shared with everyone',
            "body": reviewer_notes or "An examiner checked it over and shared it with everyone here, with its measured score.",
        },
        VerificationStatus.REJECTED.value: {
            "kind": "verification_rejected",
            "title": f'"{item_name}" was declined',
            "body": reviewer_notes or "The examiner decided not to share this one.",
        },
        VerificationStatus.RETURNED.value: {
            "kind": "verification_returned",
            "title": f'"{item_name}" was sent back',
            "body": reviewer_notes or "The examiner sent it back with a note on what would get it there.",
        },
        VerificationStatus.IN_REVIEW.value: {
            "kind": "verification_in_review",
            "title": f'"{item_name}" is under review',
            "body": "An examiner has started reviewing your submission.",
        },
    }

    cfg = status_config.get(new_status)
    if not cfg:
        return

    await notification_service.create_notification(
        user_id=req.submitter_user_id,
        kind=cfg["kind"],
        title=cfg["title"],
        body=cfg["body"],
        link="/library?tab=verification",
        item_kind=req.item_kind,
        item_id=str(req.item_id),
        item_name=item_name,
        request_uuid=req.uuid,
    )

    # Send email notification
    submitter = await User.find_one(User.user_id == req.submitter_user_id)
    if submitter and submitter.email:
        from app.config import Settings
        from app.services.email_service import send_email, verification_status_email

        settings = Settings()
        subject, html = verification_status_email(
            submitter_name=submitter.name or submitter.user_id,
            item_name=item_name,
            new_status=new_status,
            reviewer_notes=reviewer_notes,
            frontend_url=settings.frontend_url,
        )
        await send_email(submitter.email, subject, html, settings, email_type="verification_status")


async def check_and_flag_stale_verification(item_kind: str, item_id: str) -> bool:
    """Check if a verified item was modified and flag it as stale.

    Called from workflow/extraction update endpoints. Returns True if the item
    was verified and is now flagged stale.
    """
    from beanie import PydanticObjectId

    obj_id = PydanticObjectId(item_id)

    # Check if the underlying item is verified
    if item_kind == "workflow":
        obj = await Workflow.get(obj_id)
        if not obj or not obj.verified:
            return False
    elif item_kind == "search_set":
        obj = await SearchSet.get(obj_id)
        if not obj or not obj.verified:
            return False
    elif item_kind == "knowledge_base":
        obj = await KnowledgeBase.get(obj_id)
        if not obj or not obj.verified:
            return False
    else:
        return False

    # Create a quality alert for the stale verification
    from app.models.quality_alert import QualityAlert

    item_name = await _get_item_name(item_kind, obj_id)

    alert_message = f'Verified item "{item_name}" was modified. Re-validation recommended.'

    await QualityAlert(
        alert_type="config_changed",
        item_kind=item_kind,
        item_id=str(obj_id),
        item_name=item_name,
        severity="warning",
        message=alert_message,
    ).insert()

    # Mark verified item metadata as stale by clearing last_validated_at
    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == item_kind,
        VerifiedItemMetadata.item_id == str(obj_id),
    )
    if meta:
        meta.last_validated_at = None
        meta.updated_at = datetime.datetime.now(datetime.timezone.utc)
        await meta.save()

    # Notify item owner
    await _notify_quality_alert(item_kind, str(obj_id), item_name, alert_message)

    return True


async def _notify_quality_alert(
    item_kind: str, item_id: str, item_name: str, message: str,
) -> None:
    """Notify the item owner about a quality alert."""
    from app.services import notification_service

    # Find the owner
    owner_user_id = None
    if item_kind == "workflow":
        obj = await Workflow.find_one({"_id": PydanticObjectId(item_id)})
        owner_user_id = obj.user_id if obj else None
    elif item_kind == "search_set":
        obj = await SearchSet.find_one({"_id": PydanticObjectId(item_id)})
        owner_user_id = obj.user_id if obj else None
    elif item_kind == "knowledge_base":
        obj = await KnowledgeBase.find_one({"_id": PydanticObjectId(item_id)})
        owner_user_id = obj.user_id if obj else None

    if not owner_user_id:
        return

    # In-app notification
    await notification_service.create_notification(
        user_id=owner_user_id,
        kind="quality_alert",
        title=f"Quality alert: {item_name}",
        body=message,
        link="/library?tab=verification",
        item_kind=item_kind,
        item_id=item_id,
        item_name=item_name,
    )

    # Email
    owner = await User.find_one(User.user_id == owner_user_id)
    if owner and owner.email:
        from app.config import Settings
        from app.services.email_service import send_email, quality_alert_email

        settings = Settings()
        subject, html = quality_alert_email(
            owner_name=owner.name or owner.user_id,
            item_name=item_name,
            item_kind=item_kind,
            message=message,
            frontend_url=settings.frontend_url,
        )
        await send_email(owner.email, subject, html, settings, email_type="quality_alert")
