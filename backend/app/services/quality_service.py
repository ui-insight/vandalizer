"""Quality service  - persist validation runs, compute tiers, history, regression."""

from __future__ import annotations

import copy
import datetime
import hashlib
import json
import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, Optional, TypedDict

if TYPE_CHECKING:
    from app.models.regression_suite_run import RegressionSuiteRun
    from app.models.search_set import SearchSet
    from app.models.workflow import Workflow

logger = logging.getLogger(__name__)

from app.models.system_config import SystemConfig  # noqa: E402
from app.models.validation_run import SMOKE_TEST_SOURCE, ValidationRun  # noqa: E402

# Query filter that leaves smoke-test runs out of every "latest run" read.
# Missing/None ``source`` (legacy rows) passes.
NOT_SMOKE_TEST = {"source": {"$ne": SMOKE_TEST_SOURCE}}
# Fleet-wide reporting also leaves out the onboarding demo's fabricated run
# (source="demo_seed"): it exists so quality signals appear during the
# walkthrough, and its invented numbers must never average into fleet figures.
NOT_FLEET_NOISE = {"source": {"$nin": [SMOKE_TEST_SOURCE, "demo_seed"]}}
from app.models.verification import VerifiedItemMetadata  # noqa: E402


# Grade-to-score mapping for workflow validation
_GRADE_SCORES = {"A": 95, "B": 85, "C": 75, "D": 55, "F": 30}


class _ValidationDrift(TypedDict):
    model_changed: bool
    validated_model: str | None
    current_model: str | None
    test_cases_changed: bool
    drift_reasons: list[str]


class _RegressionResult(TypedDict):
    item_id: str
    kind: str
    name: str
    score: float | None
    grade: str | None
    prev_score: float | None
    delta: float | None
    status: str


class _QualityItem(TypedDict):
    item_kind: str
    item_id: str
    display_name: str
    quality_score: float | None
    quality_tier: str | None
    last_validated_at: str | None
    validation_run_count: int
    trend: str
    stale: bool


def _sample_size_factor(num_test_cases: int, num_runs: int) -> float:
    """Discount factor based on sample size. Returns 0.0-1.0.

    Reaches 1.0 at >=3 test cases with >=3 runs each.
    Penalizes single test case / single run configurations.
    """
    tc_factor = min(1.0, num_test_cases / 3.0)
    run_factor = min(1.0, num_runs / 3.0)
    return tc_factor * run_factor


def compute_config_hash(config: dict) -> str:
    """Deterministic SHA256 hash of a config dict."""
    return hashlib.sha256(json.dumps(config or {}, sort_keys=True).encode()).hexdigest()


def _as_utc(dt: datetime.datetime) -> datetime.datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=datetime.timezone.utc)


def validation_drift(
    latest: Optional[dict],
    *,
    current_model: Optional[str],
    configured_models: set[str],
    test_cases: Optional[Sequence[tuple[str, Optional[datetime.datetime]]]] = None,
) -> dict:
    """What has changed under a score since the run that produced it (#1013 §5).

    A config hash catches edits to the item itself, but a score also depends
    on the model it ran on and the cases it was graded against. A model
    renamed or swapped by an admin (the qwen3.6 → 3.8 rename left KB
    overrides pinned to a dead name) leaves the item untouched while the
    measurement no longer describes what runs.

    ``latest`` is a ``_run_to_dict`` row. ``current_model`` is the model new
    runs of the item resolve to; ``configured_models`` the names in
    ``SystemConfig.available_models``. ``test_cases`` (extraction only) is
    ``[(uuid, created_at)]`` for the item's current cases. Runs that recorded
    no single model (legacy rows, workflows graded across several models)
    report no model drift rather than guessing.
    """
    out: _ValidationDrift = {
        "model_changed": False,
        "validated_model": None,
        "current_model": current_model or None,
        "test_cases_changed": False,
        "drift_reasons": [],
    }
    if not latest:
        return dict(out)
    reasons: list[str] = out["drift_reasons"]

    validated_model = latest.get("model") or None
    out["validated_model"] = validated_model
    if validated_model:
        if configured_models and validated_model not in configured_models:
            out["model_changed"] = True
            reasons.append(f"measured on {validated_model}, which is no longer configured")
        elif current_model and validated_model != current_model:
            out["model_changed"] = True
            reasons.append(f"measured on {validated_model}; new runs use {current_model}")

    if test_cases is not None:
        snapshot = (latest.get("result_snapshot") or {}).get("test_cases") or []
        graded = {tc.get("test_case_uuid") for tc in snapshot if isinstance(tc, dict)}
        graded.discard(None)
        if graded:
            current = {uuid for uuid, _ in test_cases}
            run_at = latest.get("created_at")
            run_dt = _as_utc(datetime.datetime.fromisoformat(run_at)) if run_at else None
            # A subset run grades only some cases, so an ungraded case counts
            # as "added" only when it was created after the run.
            added = [
                uuid for uuid, created in test_cases
                if uuid not in graded and run_dt and created and _as_utc(created) > run_dt
            ]
            removed = graded - current
            if added or removed:
                out["test_cases_changed"] = True
                parts = []
                if added:
                    parts.append(f"{len(added)} added")
                if removed:
                    parts.append(f"{len(removed)} deleted")
                reasons.append(f"test cases changed since the run ({', '.join(parts)})")
    return dict(out)


async def item_validation_drift(
    item_kind: str,
    latest: Optional[dict],
    *,
    user_id: str,
    item: Workflow | SearchSet,
) -> dict:
    """``validation_drift`` for a workflow or extraction set, resolving the
    model the viewer's next run would use. Exception-safe: drift detection
    failing must never break quality reporting, so any error reports none.
    """
    if not latest:
        return validation_drift(None, current_model=None, configured_models=set())
    try:
        from app.services.config_service import get_user_model_name

        sys_cfg = await SystemConfig.get_config()
        sys_cfg_doc = sys_cfg.model_dump() if sys_cfg else {}
        configured = {
            name for m in sys_cfg_doc.get("available_models") or []
            if isinstance(m, dict) and isinstance(name := m.get("name"), str) and name
        }
        test_cases: list[tuple[str, datetime.datetime | None]] | None = None
        current_model: str | None
        if item_kind == "workflow":
            from app.services.workflow_service import resolve_run_model

            current_model = await resolve_run_model(getattr(item, "input_config", None), user_id)
        else:
            from app.models.extraction_test_case import ExtractionTestCase
            from app.models.search_set import SearchSet
            from app.services.extraction_engine import ExtractionEngine
            from app.services.search_set_service import effective_extraction_config

            if not isinstance(item, SearchSet):
                raise TypeError("Extraction drift requires a search set")
            current_model = ExtractionEngine(system_config_doc=sys_cfg_doc).effective_model_info(
                effective_extraction_config(item) or None, await get_user_model_name(user_id),
            ).get("model")
            cases = await ExtractionTestCase.find(
                ExtractionTestCase.search_set_uuid == latest.get("item_id"),
            ).to_list()
            test_cases = [(tc.uuid, tc.created_at) for tc in cases]
        return validation_drift(
            latest, current_model=current_model, configured_models=configured,
            test_cases=test_cases,
        )
    except Exception:
        logger.exception("Validation drift check failed for %s %s", item_kind, latest.get("item_id"))
        return validation_drift(None, current_model=None, configured_models=set())


async def persist_validation_run(
    item_kind: str,
    item_id: str,
    item_name: str,
    run_type: str,
    result: dict,
    user_id: str,
    model: Optional[str] = None,
    extraction_config: Optional[dict] = None,
    model_settings: Optional[dict] = None,
    source: Optional[str] = None,
    definition_hash: Optional[str] = None,
) -> ValidationRun:
    """Create a ValidationRun from a validation result dict and update quality metadata.

    ``source`` tags the row's provenance (see ``ValidationRun.source``). A
    ``SMOKE_TEST_SOURCE`` run is recorded but does not touch the item's
    quality metadata — a few hand-picked queries are not its quality score.
    """
    # Compute unified score
    accuracy = result.get("aggregate_accuracy")
    consistency = result.get("aggregate_consistency")
    grade = result.get("grade")

    if run_type == "extraction":
        acc_val = accuracy if accuracy is not None else 0.0
        con_val = consistency if consistency is not None else 0.0
        # Cross-field compliance if present in result
        cf_score = result.get("cross_field_score")
        if cf_score is not None:
            score = min(100.0, max(0.0, acc_val * 50 + con_val * 30 + cf_score * 20))
        else:
            score = min(100.0, max(0.0, acc_val * 60 + con_val * 40))
    elif run_type == "kb_validation":
        # Knowledge base validation: score is pre-computed in kb_validation_service
        score = float(result.get("raw_score", 0))
    else:
        # Prefer continuous score from result if available (new multi-run system)
        result_score = result.get("score")
        if result_score is not None:
            score = float(result_score)
        else:
            # Fallback for old-style grade-only results
            score = float(_GRADE_SCORES.get(grade or "F", 30))

    # Apply sample size factor - low sample sizes reduce effective score
    raw_score = score
    num_runs_val = result.get("num_runs", 1)

    if run_type == "workflow":
        # For workflows, the "test cases" concept doesn't apply — workflows
        # have checks, not test cases.  Use num_checks as the sample-size
        # proxy (a plan with >=4 checks is considered adequate).
        num_tc = len(result.get("checks", []))
        ssf = _sample_size_factor(min(num_tc, 3), num_runs_val)
        runs_needed = max(0, 3 - num_runs_val)
    elif run_type == "kb_validation":
        # KB validation is single-run by design (it never does replicates), so
        # judging it on run count would discount every KB ~3x for a config it
        # can't satisfy. Base confidence on test-query count alone.
        num_tc = int(result.get("num_test_queries", 0))
        ssf = min(1.0, num_tc / 3.0)
        runs_needed = 0
    else:
        num_tc = len(result.get("test_cases", result.get("sources", [])))
        ssf = _sample_size_factor(num_tc, num_runs_val)
        runs_needed = max(0, 3 - num_runs_val)

    if ssf < 1.0:
        # Low confidence pulls the score toward a neutral 50 — but only ever to
        # REDUCE it. A failing score stays visibly failing; we never inflate a
        # bad result to look mediocre just because the sample was small.
        blended = score * ssf + 50.0 * (1.0 - ssf)
        score = min(score, blended)

    # Store score breakdown so the UI can explain penalties
    score_breakdown = {
        "raw_score": round(raw_score, 1),
        "final_score": round(score, 1),
        "sample_size_factor": round(ssf, 3),
        "sample_size_penalty": round(raw_score - score, 1),
        "num_test_cases": num_tc,
        "num_runs": num_runs_val,
        "test_cases_needed": max(0, 3 - num_tc),
        "runs_needed": runs_needed,
    }

    # Count checks for workflow validation
    checks = result.get("checks", [])
    num_checks = len(checks)
    checks_passed = sum(1 for c in checks if c.get("status") == "PASS")
    checks_failed = sum(1 for c in checks if c.get("status") == "FAIL")

    # Count test cases for extraction validation
    test_cases = result.get("test_cases", [])
    num_test_cases = len(test_cases)

    cfg_hash = compute_config_hash(extraction_config) if extraction_config else None

    vr = ValidationRun(
        item_kind=item_kind,
        item_id=item_id,
        item_name=item_name,
        run_type=run_type,
        accuracy=accuracy,
        consistency=consistency,
        grade=grade,
        score=score,
        score_breakdown=score_breakdown,
        model=model,
        model_settings=model_settings,
        num_runs=result.get("num_runs", 1),
        num_test_cases=num_test_cases,
        num_checks=num_checks,
        checks_passed=checks_passed,
        checks_failed=checks_failed,
        result_snapshot=result,
        extraction_config=extraction_config or {},
        config_hash=cfg_hash,
        definition_hash=definition_hash,
        user_id=user_id,
        source=source,
        created_at=datetime.datetime.now(tz=datetime.timezone.utc),
    )
    await vr.insert()

    if source == SMOKE_TEST_SOURCE:
        return vr

    # Update quality metadata on verified item
    await update_quality_metadata(item_kind, item_id, item_name=item_name)

    # Phase 5: when a workflow validation result shows elevated cross-field
    # failure, auto-enqueue a shadow workflow optimizer run so the user has
    # a candidate fix waiting next time they open the workflow. Best-effort
    # — never blocks the validation insert on a trigger failure.
    if item_kind == "workflow" and run_type == "workflow":
        try:
            await _maybe_trigger_workflow_shadow_run(
                workflow_id=item_id, user_id=user_id, result=result,
            )
        except Exception:
            logger.warning(
                "Workflow shadow-run trigger failed for workflow=%s",
                item_id, exc_info=True,
            )

    return vr


# Phase 5: workflow score threshold below which a cross-field-failure
# validation result auto-fires a shadow optimizer run. Tuned conservatively
# — only the runs that would clearly benefit from re-tuning.
WORKFLOW_SHADOW_TRIGGER_SCORE = 70.0


async def _maybe_trigger_workflow_shadow_run(
    *, workflow_id: str, user_id: str, result: dict,
) -> None:
    """Inspect a freshly-persisted workflow validation result; if it shows
    significant cross-field-style failure on a low overall score, fire a
    shadow workflow optimizer run."""
    score = result.get("score")
    checks = result.get("checks") or []
    if not isinstance(score, (int, float)) or score >= WORKFLOW_SHADOW_TRIGGER_SCORE:
        return
    if not checks:
        return
    fails = sum(1 for c in checks if str(c.get("status", "")).upper() == "FAIL")
    if fails == 0:
        return
    fail_rate = fails / len(checks)
    if fail_rate < 0.25:
        # Below the noise floor for "the workflow is broken vs the test
        # cases are flaky". Don't burn shadow runs on flaky inputs.
        return
    from app.services import optimizer_signal_service
    await optimizer_signal_service.enqueue_workflow_shadow_run(
        workflow_id=workflow_id,
        user_id=user_id,
        trigger="cross_field_failure",
        trigger_detail={
            "score": round(float(score), 1),
            "fail_rate": round(fail_rate, 3),
            "checks_failed": fails,
            "checks_total": len(checks),
        },
    )


async def record_optimizer_apply(
    *,
    item_kind: str,
    item_id: str,
    item_name: str,
    run_type: str,
    score: float,
    user_id: str,
    source_run_uuid: str,
    applied_config: dict | None = None,
    judge_model: str | None = None,
    judge_variance: float | None = None,
) -> ValidationRun:
    """Record a ``ValidationRun`` for an optimizer apply (Phase 4 unification).

    Each apply produces a timeline entry tagged ``source="optimizer_apply"``
    so the shared QualityTimeline can show "we applied a new config here"
    alongside the validation runs that *measured* quality. ``score`` is the
    optimizer's headline score for the winning config (0..100 scale to
    match validation runs).

    This is intentionally lightweight — it doesn't re-evaluate, just records
    the fact that an apply occurred and what the optimizer's measurement
    was at the time. The next real validation run will overwrite quality
    metadata; this row exists to make the apply visible in the timeline.
    """
    snapshot = {
        "source": "optimizer_apply",
        "source_run_uuid": source_run_uuid,
        "score": score,
        "applied_config": applied_config or {},
        "judge_model": judge_model,
        "judge_variance": judge_variance,
    }
    vr = ValidationRun(
        item_kind=item_kind,
        item_id=item_id,
        item_name=item_name,
        run_type=run_type,
        score=score,
        model=judge_model,
        result_snapshot=snapshot,
        user_id=user_id,
        source="optimizer_apply",
        source_run_uuid=source_run_uuid,
        created_at=datetime.datetime.now(tz=datetime.timezone.utc),
    )
    await vr.insert()
    return vr


async def update_quality_metadata(item_kind: str, item_id: str, item_name: str | None = None) -> None:
    """Find latest ValidationRun for item and upsert quality fields on VerifiedItemMetadata."""
    latest = await _get_latest_run(item_kind, item_id)
    if not latest:
        return

    sys_cfg = await SystemConfig.get_config()
    qc = sys_cfg.get_quality_config()
    tier = compute_quality_tier(latest.score, qc)

    now = datetime.datetime.now(datetime.timezone.utc)
    run_count = await ValidationRun.find(
        ValidationRun.item_kind == item_kind,
        ValidationRun.item_id == item_id,
        NOT_SMOKE_TEST,
    ).count()

    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == item_kind,
        VerifiedItemMetadata.item_id == item_id,
    )
    test_case_count = latest.num_test_cases or len(
        (latest.result_snapshot or {}).get("test_cases", (latest.result_snapshot or {}).get("sources", []))
    )
    if meta:
        meta.quality_score = latest.score
        meta.quality_tier = tier
        meta.quality_grade = latest.grade
        meta.last_validated_at = now
        meta.validation_run_count = run_count
        meta.test_case_count = test_case_count
        meta.consistency = latest.consistency
        if item_name and not meta.display_name:
            meta.display_name = item_name
        # A run that recovers the pre-regression score clears the review flag
        # on its own — a transient dip shouldn't need a human to un-flag it.
        if (
            meta.regression_pending_review
            and meta.regression_baseline_score is not None
            and latest.score is not None
            and latest.score >= meta.regression_baseline_score
        ):
            _reset_regression_state(meta)
        await meta.save()
    else:
        meta = VerifiedItemMetadata(
            item_kind=item_kind,
            item_id=item_id,
            display_name=item_name,
            quality_score=latest.score,
            quality_tier=tier,
            quality_grade=latest.grade,
            last_validated_at=now,
            validation_run_count=run_count,
            test_case_count=test_case_count,
            consistency=latest.consistency,
        )
        await meta.insert()


# ---------------------------------------------------------------------------
# Regression review state
# ---------------------------------------------------------------------------

def _reset_regression_state(meta: VerifiedItemMetadata) -> None:
    """Clear the pending-review flag and everything that explains it."""
    meta.regression_pending_review = False
    meta.regression_detected_at = None
    meta.regression_severity = None
    meta.regression_baseline_score = None


async def clear_regression_review(item_kind: str, item_id: str) -> bool:
    """A human looked at it. Returns True when a flag was actually cleared."""
    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == item_kind,
        VerifiedItemMetadata.item_id == item_id,
    )
    if not meta or not meta.regression_pending_review:
        return False
    _reset_regression_state(meta)
    await meta.save()
    return True


async def _item_owner_user_id(item_kind: str, item_id: str) -> Optional[str]:
    """The user who owns the item behind a quality alert.

    ``item_id`` is the uuid for search sets and knowledge bases but the
    ObjectId string for workflows — that asymmetry is baked into the rest of
    the monitoring loop, so it is handled here rather than pushed onto callers.
    """
    try:
        if item_kind == "search_set":
            from app.models.search_set import SearchSet
            obj = await SearchSet.find_one(SearchSet.uuid == item_id)
            return getattr(obj, "user_id", None) if obj else None
        if item_kind == "knowledge_base":
            from app.models.knowledge import KnowledgeBase
            obj = await KnowledgeBase.find_one(KnowledgeBase.uuid == item_id)
            return getattr(obj, "user_id", None) if obj else None
        if item_kind == "workflow":
            from beanie import PydanticObjectId

            from app.models.workflow import Workflow
            obj = await Workflow.get(PydanticObjectId(item_id))
            return getattr(obj, "user_id", None) if obj else None
    except Exception:
        logger.warning(
            "Owner lookup failed for %s %s", item_kind, item_id, exc_info=True,
        )
    return None


async def flag_quality_regression(
    *,
    meta: VerifiedItemMetadata,
    severity: str,
    previous_score: float,
    current_score: float,
    detected_at: datetime.datetime,
) -> None:
    """Give a detected regression teeth and a route to a human.

    A regression used to write a ``QualityAlert`` — a row only the admin
    Quality tab renders — enqueue a shadow optimizer run, and leave the item
    advertising the tier it held before. The person who owns the item, and who
    will use it again tomorrow, was told nothing at all.

    Now: the item is flagged ``regression_pending_review`` so every surface
    that shows its quality shows that instead of a clean tier, the owner gets a
    notification, and a ``critical`` drop also gets an email — the difference
    between "there is a record of this somewhere" and "someone was told".

    Best-effort throughout: monitoring runs nightly in Celery and must not
    fail a whole pass because one owner has no email address.
    """
    meta.regression_pending_review = True
    meta.regression_detected_at = detected_at
    meta.regression_severity = severity
    # Only raise the bar, never lower it: a second, smaller drop while a review
    # is already pending must not make recovery easier than it was.
    if (
        meta.regression_baseline_score is None
        or previous_score > meta.regression_baseline_score
    ):
        meta.regression_baseline_score = previous_score
    await meta.save()

    try:
        await _notify_regression_owner(
            meta=meta, severity=severity,
            previous_score=previous_score, current_score=current_score,
        )
    except Exception:
        logger.warning(
            "Regression owner notification failed for %s %s",
            meta.item_kind, meta.item_id, exc_info=True,
        )


#: Deep links matching the ones ``failure_notifications`` already emits, so the
#: bell opens the item itself rather than a list the user has to search.
_ITEM_LINKS = {
    "search_set": "/?extraction={item_id}",
    "workflow": "/?workflow={item_id}",
    "knowledge_base": "/?kb={item_id}",
}


async def _notify_regression_owner(
    *,
    meta: VerifiedItemMetadata,
    severity: str,
    previous_score: float,
    current_score: float,
) -> None:
    owner_id = await _item_owner_user_id(meta.item_kind, meta.item_id)
    if not owner_id:
        logger.info(
            "No owner found for %s %s — regression stays admin-only",
            meta.item_kind, meta.item_id,
        )
        return

    from app.services import notification_service

    item_name = meta.display_name or meta.item_id
    kind_label = meta.item_kind.replace("_", " ")
    link = _ITEM_LINKS.get(meta.item_kind, "/library").format(item_id=meta.item_id)
    drop = previous_score - current_score

    await notification_service.create_notification(
        user_id=owner_id,
        kind="quality_regression",
        title=f'Quality dropped on "{item_name}"',
        body=(
            f"{previous_score:.0f} → {current_score:.0f} "
            f"({drop:.0f} points) on the last automatic revalidation."
        ),
        link=link,
        item_kind=meta.item_kind,
        item_id=meta.item_id,
        item_name=item_name,
        severity="error" if severity == "critical" else "warning",
        # One row per item: a nightly monitor that keeps finding the same
        # regression should keep it visible, not bury the rest of the bell.
        coalesce_key=f"quality_regression:{meta.item_kind}:{meta.item_id}",
        group_title=f'Quality dropped on "{item_name}" ({{count}} checks)',
    )

    if severity != "critical":
        return

    from app.models.user import User
    owner = await User.find_one(User.user_id == owner_id)
    if not owner or not owner.email:
        return

    from app.config import Settings
    from app.services.email_service import quality_regression_email, send_email

    settings = Settings()
    subject, html = quality_regression_email(
        owner_name=owner.name or owner.user_id,
        item_name=item_name,
        item_kind_label=kind_label,
        previous_score=previous_score,
        current_score=current_score,
        item_url=f"{settings.frontend_url}{link}",
    )
    await send_email(owner.email, subject, html, settings, email_type="quality_regression")


def compute_quality_tier(score: Optional[float], quality_config: dict) -> Optional[str]:
    """Map a numeric score to a quality tier string using config thresholds."""
    if score is None:
        return None
    tiers = quality_config.get("quality_tiers", {})
    # Check tiers in descending order of min_score
    for tier_name in ("excellent", "good", "fair"):
        tier_def = tiers.get(tier_name, {})
        if score >= tier_def.get("min_score", 999):
            return tier_name
    return None


async def get_quality_history(
    item_kind: str,
    item_id: str,
    limit: int = 50,
) -> list[dict]:
    """Query ValidationRun history for an item, sorted newest first."""
    runs = await (
        ValidationRun.find(
            ValidationRun.item_kind == item_kind,
            ValidationRun.item_id == item_id,
        )
        .sort("-created_at")
        .limit(limit)
        .to_list()
    )
    return [_run_to_dict(r) for r in runs]


async def get_latest_validation(
    item_kind: str,
    item_id: str,
) -> Optional[dict]:
    """Return the most recent ValidationRun as dict, or None.

    Skips smoke-test runs: a subset run is not the item's latest measurement
    for regression baselines or headline scores.
    """
    run = await (
        ValidationRun.find(
            ValidationRun.item_kind == item_kind,
            ValidationRun.item_id == item_id,
            NOT_SMOKE_TEST,
        )
        .sort("-created_at")
        .limit(1)
        .to_list()
    )
    if not run:
        return None
    return _run_to_dict(run[0])



_LIGHT_RUN_FIELDS = ("score", "created_at", "num_test_cases", "num_runs")


async def get_latest_validations(
    pairs: list[tuple[str, str]], *, scored_only: bool = False, light: bool = False, measured_only: bool = False,
) -> dict[tuple[str, str], dict]:
    """``get_latest_validation`` for many items in one aggregation.

    Keyed by ``(item_kind, item_id)``; items with no non-smoke-test run are
    absent. Same selection as the single-item form: newest ``created_at``
    first, smoke-test runs skipped. ``scored_only`` also skips a run stored
    with no score (older data: the model defaults it to 0), which cannot be
    read as a ValidationRun and does not undo an earlier score. ``light``
    returns only score, created_at (ISO), num_test_cases and num_runs, for a
    scan of many items: no snapshot is read, and nothing is model-validated.
    ``measured_only`` skips the run an optimizer apply records: it tested
    nothing (catalog_provenance._measuring_run skips it too).
    """
    wanted = {(k, i) for k, i in pairs if k and i}
    if not wanted:
        return {}
    by_kind: dict[str, list[str]] = {}
    for kind, item_id in wanted:
        by_kind.setdefault(kind, []).append(item_id)
    pipeline: list[dict] = [
        {"$match": {
            "$and": [
                NOT_SMOKE_TEST,
                {"$or": [{"item_kind": k, "item_id": {"$in": ids}} for k, ids in by_kind.items()]},
                *([{"score": {"$ne": None}}] if scored_only else []),
                *([{"source": {"$ne": "optimizer_apply"}}] if measured_only else []),
            ],
        }},
        # Same prefix as the (item_kind, item_id, created_at desc) index, so
        # the index serves the sort instead of an in-memory sort of every
        # matching run's full document.
        {"$sort": {"item_kind": 1, "item_id": 1, "created_at": -1}},
        {"$group": {"_id": {"k": "$item_kind", "i": "$item_id"}, "run": {"$first": (
            {f: f"${f}" for f in _LIGHT_RUN_FIELDS} if light else "$$ROOT"
        )}}},
    ]
    rows = await ValidationRun.get_motor_collection().aggregate(pipeline).to_list(length=None)
    out: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = (row["_id"]["k"], row["_id"]["i"])
        if key not in wanted:
            continue
        if not light:
            try:
                full = _run_to_dict(ValidationRun.model_validate(row["run"]))
            except Exception as e:  # noqa: BLE001
                # A run that can't be read whole (older data): its light
                # fields, marked, so only this item loses what needs the rest.
                logger.warning("Run for %s unreadable whole: %s", key, e)
            else:
                # Recorded as {} by today's runs of a template with no
                # settings; absent from runs older than the field.
                full["extraction_config_recorded"] = "extraction_config" in row["run"]
                out[key] = full
                continue
        run = {f: row["run"].get(f) for f in _LIGHT_RUN_FIELDS}
        if isinstance(run["created_at"], datetime.datetime):
            run["created_at"] = run["created_at"].isoformat()
        if not light:
            run["unreadable"] = True
        out[key] = run
    return out

async def get_quality_summary() -> dict:
    """Aggregate stats: avg score, total runs, validated vs unvalidated items."""
    # Use aggregation to avoid loading all runs into memory
    pipeline: list[dict] = [
        {"$match": NOT_FLEET_NOISE},
        {"$group": {
            "_id": {"item_kind": "$item_kind", "item_id": "$item_id"},
            "latest_score": {"$last": "$score"},
            "run_count": {"$sum": 1},
        }},
        {"$group": {
            "_id": None,
            "total_runs": {"$sum": "$run_count"},
            "items_validated": {"$sum": 1},
            "score_sum": {"$sum": "$latest_score"},
            "score_count": {"$sum": {"$cond": [{"$gt": ["$latest_score", None]}, 1, 0]}},
        }},
    ]
    agg_result = await ValidationRun.aggregate(pipeline).to_list()

    if agg_result:
        agg = agg_result[0]
        total_runs = agg.get("total_runs", 0)
        items_validated = agg.get("items_validated", 0)
        score_sum = agg.get("score_sum", 0)
        score_count = agg.get("score_count", 0)
        avg_score = score_sum / score_count if score_count > 0 else 0.0
    else:
        total_runs = 0
        items_validated = 0
        avg_score = 0.0

    # Count total verified items and below-threshold
    all_meta = await VerifiedItemMetadata.find_all().to_list()
    total_verified = len(all_meta)

    sys_cfg = await SystemConfig.get_config()
    qc = sys_cfg.get_quality_config()
    fair_min = qc.get("quality_tiers", {}).get("fair", {}).get("min_score", 50)
    below_threshold = sum(1 for m in all_meta if m.quality_score is not None and m.quality_score < fair_min)

    return {
        "avg_score": round(avg_score, 1),
        "total_runs": total_runs,
        "items_validated": items_validated,
        "total_verified": total_verified,
        "items_below_threshold": below_threshold,
    }


async def get_quality_timeline(
    days: int = 90,
    item_kind: Optional[str] = None,
    item_id: Optional[str] = None,
) -> list[dict]:
    """Aggregate ValidationRun by date for timeline charts."""
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)

    query_filters: list[dict | bool] = [ValidationRun.created_at >= cutoff, NOT_FLEET_NOISE]
    if item_kind:
        query_filters.append(ValidationRun.item_kind == item_kind)
    if item_id:
        query_filters.append(ValidationRun.item_id == item_id)

    runs = await ValidationRun.find(*query_filters).sort("created_at").to_list()

    # Group by date
    daily: dict[str, dict] = {}
    for r in runs:
        day = r.created_at.strftime("%Y-%m-%d")
        if day not in daily:
            daily[day] = {"scores": [], "items": set()}
        daily[day]["scores"].append(r.score)
        daily[day]["items"].add((r.item_kind, r.item_id))

    return [
        {
            "date": day,
            "avg_score": round(sum(d["scores"]) / len(d["scores"]), 1),
            "run_count": len(d["scores"]),
            "items_validated": len(d["items"]),
        }
        for day, d in sorted(daily.items())
    ]


async def reexecute_official_baseline(meta: VerifiedItemMetadata) -> Optional[dict]:
    """Run the pinned official_baseline's test cases against the current config.

    Extraction (search_set) only — the one kind whose frozen baseline can be
    mechanically re-executed: a workflow baseline grades historical executions
    and a KB baseline needs the KB's live index, so neither can be replayed
    from the frozen dict alone. Returns the v2 validation result dict, or
    None when there is nothing executable (wrong kind, no baseline, or no
    baseline case with both a source text and expected values).
    """
    if getattr(meta, "item_kind", None) != "search_set" or not meta.official_baseline:
        return None

    from app.models.extraction_test_case import ExtractionTestCase
    from app.models.search_set import SearchSet
    from app.services.extraction_validation_service import run_validation_v2

    try:
        ss = await SearchSet.get(meta.item_id)
    except Exception:
        ss = None
    if not ss:
        return None

    baseline = meta.official_baseline
    sources: list[dict] = []
    for entry in baseline.get("test_cases") or []:
        if not isinstance(entry, dict):
            continue
        # Examiner-added cases carry expected_values inline; cases frozen from
        # a validation snapshot carry per-field result rows instead.
        expected = entry.get("expected_values")
        if not expected:
            expected = {
                f["field_name"]: f["expected"]
                for f in entry.get("fields") or []
                if isinstance(f, dict) and f.get("field_name")
                and f.get("expected") not in (None, "")
            }
        source_text = entry.get("source_text")
        if not source_text and entry.get("test_case_uuid"):
            tc = await ExtractionTestCase.find_one(
                ExtractionTestCase.uuid == entry["test_case_uuid"]
            )
            if tc and tc.source_text:
                source_text = tc.source_text
        if not source_text or not expected:
            continue
        sources.append({
            "label": entry.get("label") or "Baseline case",
            "source_type": "text",
            "source_text": source_text,
            "expected_values": {k: str(v) for k, v in expected.items()},
        })

    if not sources:
        return None

    # Replicate the baseline's own run count so the sample-size discount
    # matches — re-running with fewer replicates would read as false drift.
    num_runs = int(baseline.get("num_runs") or 3)
    return await run_validation_v2(ss.uuid, "system", sources, num_runs=num_runs)


async def get_quality_by_model(days: int = 90) -> list[dict]:
    """Fleet-wide validation quality grouped by the model that ran.

    The per-item version of this (``model_comparison`` in
    ``get_quality_item_detail``) answers "which model is best for THIS item";
    this answers "how does each model do across everything we measured".
    Runs with ``model=None`` are reported under their own row rather than
    dropped — pre-attribution history and workflow runs graded over mixed
    models are a visible coverage gap, not something to hide.
    """
    cutoff = datetime.datetime.now(tz=datetime.timezone.utc) - datetime.timedelta(days=days)
    runs = await ValidationRun.find(ValidationRun.created_at >= cutoff, NOT_FLEET_NOISE).to_list()

    by_model: dict[Optional[str], dict] = {}
    for r in runs:
        entry = by_model.setdefault(r.model, {
            "scores": [], "items": set(), "kinds": {}, "last_run_at": None,
        })
        entry["scores"].append(r.score)
        entry["items"].add((r.item_kind, r.item_id))
        kind_entry = entry["kinds"].setdefault(r.item_kind, {"scores": []})
        kind_entry["scores"].append(r.score)
        if entry["last_run_at"] is None or (r.created_at and r.created_at > entry["last_run_at"]):
            entry["last_run_at"] = r.created_at

    rows = []
    for model_name, e in by_model.items():
        rows.append({
            "model": model_name,
            "run_count": len(e["scores"]),
            "items_validated": len(e["items"]),
            "avg_score": round(sum(e["scores"]) / len(e["scores"]), 1),
            "kinds": {
                kind: {
                    "run_count": len(k["scores"]),
                    "avg_score": round(sum(k["scores"]) / len(k["scores"]), 1),
                }
                for kind, k in e["kinds"].items()
            },
            "last_run_at": e["last_run_at"].isoformat() if e["last_run_at"] else None,
        })
    # Attributed models first, best average first; the unattributed bucket last.
    rows.sort(key=lambda r: (r["model"] is None, -(r["avg_score"] or 0)))
    return rows


async def run_regression_suite(
    user_id: str,
    model: Optional[str] = None,
    suite_run: RegressionSuiteRun | None = None,
) -> dict:
    """Run validation on all verified items and return summary.

    ``model`` is forwarded to every item kind that can execute under an
    explicit model (extraction and KB validation; workflow validation grades
    historical executions, so a model cannot be forced onto it).

    ``suite_run`` is an optional RegressionSuiteRun document — when given,
    progress and per-item results are written onto it as the sweep advances,
    so a watcher sees a live count instead of silence until the end.
    """
    from app.models.library import LibraryItem
    from app.services import extraction_validation_service
    from app.services import workflow_service

    items = await LibraryItem.find({"verified": True}).to_list()

    # The same underlying item can appear as several LibraryItem rows (one
    # per user who added it). Validate each (kind, item_id) once.
    seen: set[tuple[str, str]] = set()
    unique_items = []
    for item in items:
        kind = item.kind.value if hasattr(item.kind, "value") else str(item.kind)
        key = (kind, str(item.item_id))
        if key in seen:
            continue
        seen.add(key)
        unique_items.append((item, kind))

    if suite_run is not None:
        suite_run.total_items = len(unique_items)
        await suite_run.save()

    results: list[_RegressionResult] = []
    for item, kind in unique_items:
        item_id_str = str(item.item_id)

        # Get previous score for delta
        prev = await get_latest_validation(kind, item_id_str)
        prev_score = prev["score"] if prev else None

        name = item_id_str
        try:
            if kind == "search_set":
                # Need the search_set uuid from the SearchSet document
                from app.models.search_set import SearchSet
                ss = await SearchSet.get(item.item_id)
                if not ss:
                    continue
                name = ss.title or item_id_str
                result = await extraction_validation_service.run_validation(
                    search_set_uuid=ss.uuid,
                    user_id=user_id,
                    model=model,
                )
                current_score = result.get("aggregate_accuracy", 0) or 0
                current_score = min(100.0, max(0.0, current_score * 60 + (result.get("aggregate_consistency", 0) or 0) * 40))
            elif kind == "workflow":
                from app.models.workflow import Workflow
                wf = await Workflow.get(item.item_id)
                if wf is not None:
                    name = getattr(wf, "name", "") or item_id_str
                result = await workflow_service.validate_workflow(item_id_str)
                # Prefer continuous score from new multi-run system
                result_score = result.get("score")
                if result_score is not None:
                    current_score = float(result_score)
                else:
                    grade = result.get("grade", "F")
                    current_score = float(_GRADE_SCORES.get(grade, 30))
            elif kind == "knowledge_base":
                from app.models.knowledge import KnowledgeBase as KB
                kb = await KB.get(item.item_id)
                if not kb:
                    continue
                name = kb.title or item_id_str
                from app.services import kb_validation_service
                result = await kb_validation_service.run_kb_validation(
                    kb_uuid=kb.uuid,
                    user_id=user_id,
                    model=model,
                )
                current_score = float(result.get("raw_score", 0))
            else:
                continue

            delta = round(current_score - prev_score, 1) if prev_score is not None else None
            results.append({
                "item_id": item_id_str,
                "kind": kind,
                "name": name,
                "score": round(current_score, 1),
                "grade": result.get("grade"),
                "prev_score": round(prev_score, 1) if prev_score is not None else None,
                "delta": delta,
                "status": "ok",
            })
        except Exception as e:
            results.append({
                "item_id": item_id_str,
                "kind": kind,
                "name": name,
                "score": None,
                "grade": None,
                "prev_score": round(prev_score, 1) if prev_score is not None else None,
                "delta": None,
                "status": f"error: {e}",
            })

        if suite_run is not None:
            suite_run.completed_items = len(results)
            suite_run.succeeded = sum(1 for r in results if r["status"] == "ok")
            suite_run.failed = sum(1 for r in results if r["status"] != "ok")
            suite_run.results = [dict(row) for row in results]
            await suite_run.save()

    scores = [r["score"] for r in results if r["status"] == "ok" and r["score"] is not None]
    mean_score = round(sum(scores) / len(scores), 1) if scores else None

    return {
        "total_items": len(results),
        "succeeded": sum(1 for r in results if r["status"] == "ok"),
        "failed": sum(1 for r in results if r["status"] != "ok"),
        "mean_score": mean_score,
        "model": model,
        "results": results,
    }


# ---------------------------------------------------------------------------
# LLM Improvement Suggestions
# ---------------------------------------------------------------------------


async def generate_improvement_suggestions(
    item_kind: str,
    item_id: str,
    result: dict,
    user_id: str | None = None,
) -> str:
    """Use the LLM to suggest improvements when validation results fall below an A grade.

    For extractions: analyses accuracy/consistency weaknesses per field.
    For workflows: analyses failing/warning checks and suggests fixes.
    Returns a markdown string of suggestions.
    """
    try:
        from app.services.config_service import get_default_model_name
        from app.services.llm_service import create_chat_agent

        sys_cfg = await SystemConfig.get_config()
        sys_config_doc = sys_cfg.model_dump() if sys_cfg else {}

        # Use the same model resolution path as chat/extraction
        default_model = await get_default_model_name()
        if not default_model:
            default_model = "gpt-4o-mini"

        if item_kind == "search_set":
            prompt = _build_extraction_suggestion_prompt(result)
        elif item_kind == "knowledge_base":
            prompt = _build_kb_suggestion_prompt(result)
        else:
            prompt = _build_workflow_suggestion_prompt(result)

        agent = create_chat_agent(
            default_model,
            system_prompt=(
                "You help users improve LLM-based document extraction results. "
                "The user configures extractions by defining field names (called 'extraction keys') "
                "and optionally constraining them with enum values. The system sends these keys to an LLM "
                "which reads a document and returns values for each key.\n\n"
                "The ONLY things a user can change to improve results are:\n"
                "- Rename extraction keys to be clearer or more specific (e.g. 'name' → 'PI Full Name')\n"
                "- Add enum values to constrain a field to specific allowed values\n"
                "- Mark fields as optional if they don't always appear\n"
                "- Switch between one-pass and two-pass extraction modes\n"
                "- Enable or disable 'thinking' mode for the LLM\n"
                "- Change the LLM model\n\n"
                "Rules: Maximum 3-5 bullet points. No headings, no preamble. "
                "Each bullet is one specific, actionable sentence referencing the actual field names from the results. "
                "NEVER suggest training data, fine-tuning, regex post-processing, or anything outside the above options."
            ),
            system_config_doc=sys_config_doc,
        )
        from app.services.metering import metered_async
        async with metered_async("quality_suggestion", user_id=user_id):
            res = await agent.run(prompt)
        return res.output
    except Exception as exc:
        logger.exception("Failed to generate improvement suggestions for %s %s", item_kind, item_id)
        return f"Unable to generate suggestions: {exc}"


def _build_extraction_suggestion_prompt(result: dict) -> str:
    acc = result.get("aggregate_accuracy")
    cons = result.get("aggregate_consistency")
    lines = [
        "## Extraction Validation Results",
        f"- Overall Accuracy: {round(acc * 100)}%" if acc is not None else "- Overall Accuracy: N/A",
        f"- Overall Consistency: {round(cons * 100)}%" if cons is not None else "- Overall Consistency: N/A",
        "",
        "### Per-Test-Case Breakdown:",
    ]
    for tc in result.get("test_cases", []):
        lines.append(f"\n**{tc.get('label', 'Unknown')}** - Accuracy: {_fmt_pct(tc.get('overall_accuracy'))}, Consistency: {_fmt_pct(tc.get('overall_consistency'))}")
        for f in tc.get("fields", []):
            flag = ""
            if f.get("accuracy") is not None and f["accuracy"] < 0.9:
                flag = " [LOW ACCURACY]"
            if f.get("consistency") is not None and f["consistency"] < 0.9:
                flag += " [LOW CONSISTENCY]"
            lines.append(
                f"  - {f.get('field_name')}: expected={f.get('expected', 'N/A')}, "
                f"extracted={f.get('most_common_value', 'null')}, "
                f"accuracy={_fmt_pct(f.get('accuracy'))}, consistency={_fmt_pct(f.get('consistency'))}{flag}"
            )

    lines.append(
        "\n---\nLooking at the fields with the lowest accuracy, suggest 3-5 specific changes "
        "the user could make (renaming keys, adding enum constraints, marking optional, changing mode). "
        "Reference actual field names and expected vs extracted values. One sentence per bullet."
    )
    return "\n".join(lines)


def _build_workflow_suggestion_prompt(result: dict) -> str:
    grade = result.get("grade", "?")
    summary = result.get("summary", "")
    lines = [
        "## Workflow Validation Results",
        f"- Grade: {grade}",
        f"- Summary: {summary}",
        "",
        "### Checks:",
    ]
    for c in result.get("checks", []):
        status = c.get("status", "?")
        flag = " [NEEDS FIX]" if status in ("FAIL", "WARN") else ""
        lines.append(f"  - [{status}] {c.get('name', 'Unknown')}: {c.get('detail', 'No detail')}{flag}")

    lines.append("\n---\nBased on these results, suggest specific improvements to raise the workflow quality to an A grade (all checks passing, no warnings). Focus on:\n1. Checks that failed: what might cause the failure and how to fix it\n2. Checks with warnings: how to address the concern\n3. General workflow structure improvements")
    return "\n".join(lines)


def _build_kb_suggestion_prompt(result: dict) -> str:
    health = result.get("source_health", {})
    coverage = result.get("chunk_coverage", {})
    retrieval = result.get("retrieval_precision", {})
    lines = [
        "## Knowledge Base Validation Results",
        f"- Source Health: {health.get('healthy', 0)}/{health.get('total', 0)} sources healthy ({health.get('ratio', 0) * 100:.0f}%)",
        f"- Chunk Coverage: {coverage.get('with_chunks', 0)}/{coverage.get('total', 0)} sources with chunks ({coverage.get('ratio', 0) * 100:.0f}%)",
        f"- Total Chunks: {coverage.get('total_chunks', 0)}",
        f"- Retrieval Precision: {retrieval.get('avg_precision', 0) * 100:.0f}% ({retrieval.get('total_queries', 0)} test queries)",
        "",
    ]
    # Unhealthy sources
    # "partial" counts against the health ratio exactly as "unhealthy" does, so
    # it has to appear in the list too. Filtering on the one string reported
    # "Source Health: 1/2 (50%)" above a section naming zero sources -- the
    # optimizer was told the score and not the reason for it.
    NOT_HEALTHY = ("unhealthy", "partial")
    unhealthy = [d for d in health.get("details", []) if d.get("status") in NOT_HEALTHY]
    if unhealthy:
        lines.append("### Sources Not Counted Healthy:")
        for s in unhealthy:
            label = "partly converted" if s.get("status") == "partial" else "unhealthy"
            lines.append(f"  - {s['name']} ({label}): {s.get('error', 'Unknown error')}")
        lines.append("")

    # Low precision queries
    low_precision = [d for d in retrieval.get("details", []) if d.get("precision", 1) < 0.5]
    if low_precision:
        lines.append("### Low Precision Queries:")
        for q in low_precision:
            lines.append(f"  - \"{q['query']}\": {q['precision'] * 100:.0f}% precision")
        lines.append("")

    lines.append("\n---\nBased on these results, suggest specific improvements to raise the knowledge base quality. Focus on:\n"
                 "1. Unhealthy or dead sources that should be replaced\n"
                 "2. Ways to improve retrieval precision (better source selection, chunk size)\n"
                 "3. Coverage gaps: topics that need more sources")
    return "\n".join(lines)


def _fmt_pct(val: float | None) -> str:
    if val is None:
        return "N/A"
    return f"{round(val * 100)}%"


# ---------------------------------------------------------------------------
# Stale / monitoring helpers
# ---------------------------------------------------------------------------


async def detect_stale_items(max_age_days: int = 14) -> list[dict]:
    """Find verified items whose last validation is older than max_age_days."""
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=max_age_days)
    stale = await VerifiedItemMetadata.find(
        {"last_validated_at": {"$lt": cutoff}},
    ).to_list()
    return [
        {
            "item_kind": m.item_kind,
            "item_id": m.item_id,
            "display_name": m.display_name or m.item_id,
            "quality_score": m.quality_score,
            "quality_tier": m.quality_tier,
            "last_validated_at": m.last_validated_at.isoformat() if m.last_validated_at else None,
        }
        for m in stale
    ]


async def get_quality_contract_status(item_kind: str, item_id: str) -> dict:
    """Return quality contract status for a verified item."""
    from app.models.quality_alert import QualityAlert

    sys_cfg = await SystemConfig.get_config()
    qc = sys_cfg.get_quality_config()
    monitoring = qc.get("monitoring", {})
    stale_days = monitoring.get("stale_threshold_days", 14)

    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == item_kind,
        VerifiedItemMetadata.item_id == item_id,
    )
    if not meta:
        return {"status": "unmonitored", "tier": None, "score": None, "last_validated_at": None,
                "is_stale": False, "has_alerts": False, "monitored": False}

    is_stale = False
    if meta.last_validated_at:
        lv = meta.last_validated_at
        if lv.tzinfo is None:
            lv = lv.replace(tzinfo=datetime.timezone.utc)
        is_stale = (datetime.datetime.now(datetime.timezone.utc) - lv).days > stale_days

    has_alerts = await QualityAlert.find(
        QualityAlert.item_kind == item_kind,
        QualityAlert.item_id == item_id,
        QualityAlert.acknowledged == False,  # noqa: E712
    ).count() > 0

    monitored = monitoring.get("auto_revalidate", False)

    status = "stale" if is_stale else "monitored" if monitored else "unmonitored"

    return {
        "status": status,
        "tier": meta.quality_tier,
        "score": meta.quality_score,
        "last_validated_at": meta.last_validated_at.isoformat() if meta.last_validated_at else None,
        "is_stale": is_stale,
        "has_alerts": has_alerts,
        "monitored": monitored,
    }


_GRADE_RANK = {"A": 4, "B": 3, "C": 2, "D": 1, "F": 0}


def evaluate_submission_gates(item_kind: str, latest: dict | None, quality_config: dict) -> dict:
    """The one reading of ``verification_gates`` for both the readiness advisory
    and ``submit_for_verification``, so advice can never be stricter than what
    submission actually enforces. (It used to be: the advisory defaulted to
    3 cases / 3 runs / score 70 from keys absent from the config, while the
    submit path defaulted the same keys to 0 and let everything through.)

    Returns ``{"enforced": bool, "issues": [...], "observations": [...]}``.
    ``issues`` are what the submit path refuses on. ``observations`` never
    block — they say what a stronger validation would add, as a colleague
    would, not as a gate.

    Three families of threshold:

    - ``require_validation`` — there must be a run at all.
    - ``min_test_cases`` / ``min_runs`` / ``min_score`` — enforced whenever set
      above zero. They are not in the admin UI; an operator who set them by
      hand meant it.
    - ``min_extraction_accuracy`` / ``min_extraction_consistency`` /
      ``min_workflow_grade`` — the three the admin UI shows nested under
      "Require validation before verification submission", so they enforce
      only while that toggle is on. Before this they were read by nothing.
    """
    gates = quality_config.get("verification_gates", {}) or {}
    enforced = bool(gates.get("require_validation"))
    issues: list[str] = []
    observations: list[str] = []

    if not latest:
        if enforced:
            issues.append(
                "This item must be validated before it can be shared with everyone. Run validation first, then share it."
            )
        else:
            observations.append(
                "No validation run yet. A measured score on the catalog entry helps colleagues "
                "decide whether to adopt it — you can also submit now and ask the reviewer to validate."
            )
        return {"enforced": enforced, "issues": issues, "observations": observations}

    snap = latest.get("result_snapshot") or {}
    num_tc = latest.get("num_test_cases") or len(snap.get("test_cases", snap.get("sources", [])))
    num_runs = latest.get("num_runs") or snap.get("num_runs", 1)
    score = latest.get("score") or 0

    min_tc = gates.get("min_test_cases", 0) or 0
    min_runs = gates.get("min_runs", 0) or 0
    min_score = gates.get("min_score", 0) or 0
    if min_tc > 0 and num_tc < min_tc:
        issues.append(f"Validation used {num_tc} test case(s), minimum is {min_tc}")
    if min_runs > 0 and num_runs < min_runs:
        issues.append(f"Validation used {num_runs} run(s), minimum is {min_runs}")
    if min_score > 0 and score < min_score:
        issues.append(f"Quality score is {score:.0f}, minimum is {min_score}")

    if enforced:
        if item_kind == "search_set":
            accuracy = latest.get("accuracy")
            if accuracy is None:
                accuracy = snap.get("aggregate_accuracy")
            consistency = latest.get("consistency")
            if consistency is None:
                consistency = snap.get("aggregate_consistency")
            min_acc = gates.get("min_extraction_accuracy") or 0
            min_con = gates.get("min_extraction_consistency") or 0
            if min_acc > 0 and accuracy is not None and accuracy < min_acc:
                issues.append(f"Extraction accuracy is {accuracy * 100:.0f}%, minimum is {min_acc * 100:.0f}%")
            if min_con > 0 and consistency is not None and consistency < min_con:
                issues.append(f"Extraction consistency is {consistency * 100:.0f}%, minimum is {min_con * 100:.0f}%")
        elif item_kind == "workflow":
            grade = latest.get("grade") or snap.get("grade")
            min_grade = gates.get("min_workflow_grade")
            if min_grade and grade and _GRADE_RANK.get(grade, -1) < _GRADE_RANK.get(min_grade, -1):
                issues.append(f"Workflow grade is {grade}, minimum is {min_grade}")

    # Advice, never a gate. Skipped where the same threshold is already an issue.
    if num_tc < 3 and not (min_tc > 0 and num_tc < min_tc):
        observations.append(
            f"Validated on {num_tc} test case{'s' if num_tc != 1 else ''} — three or more, "
            "on different documents, gives a steadier score."
        )
    if num_runs < 3 and not (min_runs > 0 and num_runs < min_runs):
        observations.append(
            f"{num_runs} run{'s' if num_runs != 1 else ''} per test case — three runs is what "
            "measures consistency."
        )
    return {"enforced": enforced, "issues": issues, "observations": observations}


async def check_verification_readiness(
    item_kind: str,
    item_id: str,
) -> dict:
    """Advisory for an author deciding whether to submit.

    Reads the gates through ``evaluate_submission_gates`` — the same function
    the submit path uses — so ``ready`` is exactly "submission would be
    accepted". Everything else is an observation, not a refusal.
    ``recommendations`` is kept as an alias of ``observations`` for callers of
    the old shape.
    """
    sys_cfg = await SystemConfig.get_config()
    qc = sys_cfg.get_quality_config()
    latest = await get_latest_validation(item_kind, item_id)
    verdict = evaluate_submission_gates(item_kind, latest, qc)
    issues: list[str] = list(verdict["issues"])
    observations: list[str] = list(verdict["observations"])
    result = (latest or {}).get("result_snapshot", {}) or {}

    if item_kind == "search_set" and latest:
        from app.models.search_set import SearchSet
        ss = await SearchSet.find_one(SearchSet.uuid == item_id)
        if ss and ss.cross_field_rules and result.get("cross_field_score") is None:
            observations.append(
                "Cross-field rules are defined but haven't been validated. Consider running cross-field validation."
            )
    elif item_kind == "knowledge_base":
        # KB-specific advice. ``kb_verification_gates`` was defined in the
        # default config and read by nothing; it is the source of these
        # thresholds now, and they advise rather than block — submission has
        # never checked them.
        from app.models.knowledge import KnowledgeBase
        from app.models.kb_test_query import KBTestQuery
        kb_gates = qc.get("kb_verification_gates", {}) or {}
        min_sources = kb_gates.get("min_sources", 3)
        min_chunks = kb_gates.get("min_chunks", 50)
        min_health = kb_gates.get("min_source_health", 0.8)
        kb = await KnowledgeBase.find_one(KnowledgeBase.uuid == item_id)
        if kb:
            if kb.total_sources < min_sources:
                observations.append(
                    f"{kb.total_sources} source{'s' if kb.total_sources != 1 else ''} — "
                    f"{min_sources} or more gives a knowledge base enough coverage to answer broadly."
                )
            if kb.total_chunks < min_chunks:
                observations.append(
                    f"Knowledge base has {kb.total_chunks} chunks. Consider adding more sources for better coverage."
                )
            test_query_count = await KBTestQuery.find(
                KBTestQuery.knowledge_base_uuid == item_id,
            ).count()
            if test_query_count < 3:
                observations.append(
                    f"Add at least {3 - test_query_count} more test query/queries for reliable retrieval validation."
                )
            source_health = result.get("source_health", {})
            if source_health and source_health.get("ratio", 1.0) < min_health:
                observations.append(
                    f"Source health is {source_health['ratio'] * 100:.0f}%. Fix the sources that are "
                    "unreachable or only partly converted so the catalog entry reflects the whole knowledge base."
                )

    return {
        "ready": len(issues) == 0,
        "enforced": verdict["enforced"],
        "issues": issues,
        "observations": observations,
        "recommendations": observations,
    }


async def get_quality_items(
    sort: str = "score",
    order: str = "asc",
    limit: int = 100,
) -> list[dict]:
    """Return per-item quality data for the admin dashboard."""
    all_meta = await VerifiedItemMetadata.find_all().to_list()
    sys_cfg = await SystemConfig.get_config()
    qc = sys_cfg.get_quality_config()
    stale_days = qc.get("monitoring", {}).get("stale_threshold_days", 14)
    now = datetime.datetime.now(datetime.timezone.utc)

    items: list[_QualityItem] = []
    for m in all_meta:
        # Determine trend from last 2 runs
        runs = await (
            ValidationRun.find(
                ValidationRun.item_kind == m.item_kind,
                ValidationRun.item_id == m.item_id,
                NOT_SMOKE_TEST,
            )
            .sort("-created_at")
            .limit(2)
            .to_list()
        )
        trend = "flat"
        if len(runs) >= 2:
            if runs[0].score > runs[1].score + 2:
                trend = "up"
            elif runs[0].score < runs[1].score - 2:
                trend = "down"

        is_stale = False
        if m.last_validated_at:
            lv = m.last_validated_at
            if lv.tzinfo is None:
                lv = lv.replace(tzinfo=datetime.timezone.utc)
            is_stale = (now - lv).days > stale_days

        items.append({
            "item_kind": m.item_kind,
            "item_id": m.item_id,
            "display_name": m.display_name or m.item_id,
            "quality_score": m.quality_score,
            "quality_tier": m.quality_tier,
            "last_validated_at": m.last_validated_at.isoformat() if m.last_validated_at else None,
            "validation_run_count": m.validation_run_count or 0,
            "trend": trend,
            "stale": is_stale,
        })

    # Sort
    reverse = order == "desc"
    if sort == "score":
        items.sort(key=lambda x: x.get("quality_score") or 0, reverse=reverse)
    elif sort == "name":
        items.sort(key=lambda x: (x.get("display_name") or "").lower(), reverse=reverse)
    elif sort == "last_validated":
        items.sort(key=lambda x: x.get("last_validated_at") or "", reverse=reverse)

    return [dict(item) for item in items[:limit]]


async def get_quality_item_detail(item_kind: str, item_id: str) -> dict:
    """Return detailed quality info for a single item including history and model comparison."""
    runs = await (
        ValidationRun.find(
            ValidationRun.item_kind == item_kind,
            ValidationRun.item_id == item_id,
            NOT_SMOKE_TEST,
        )
        .sort("-created_at")
        .to_list()
    )

    history = [_run_to_dict(r) for r in runs]

    # Model comparison: group runs by model, compute average score per model
    model_scores: dict[str, list[float]] = {}
    for r in runs:
        model_key = r.model or "default"
        model_scores.setdefault(model_key, []).append(r.score)

    model_comparison = [
        {"model": model, "avg_score": round(sum(scores) / len(scores), 1), "run_count": len(scores)}
        for model, scores in model_scores.items()
    ]

    return {
        "item_kind": item_kind,
        "item_id": item_id,
        "history": history,
        "model_comparison": model_comparison,
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _get_latest_run(item_kind: str, item_id: str) -> Optional[ValidationRun]:
    """Newest full run — smoke-test runs never set the item's quality."""
    runs = await (
        ValidationRun.find(
            ValidationRun.item_kind == item_kind,
            ValidationRun.item_id == item_id,
            NOT_SMOKE_TEST,
        )
        .sort("-created_at")
        .limit(1)
        .to_list()
    )
    return runs[0] if runs else None


async def get_latest_validation_run(item_kind: str, item_id: str) -> Optional[ValidationRun]:
    """Public accessor for the most recent ValidationRun of an item."""
    return await _get_latest_run(item_kind, item_id)


def _run_to_dict(r: ValidationRun) -> dict:
    # Surface judge-side trust signals out of result_snapshot so the sparkline
    # tooltip and KB quality header don't need to peek inside the blob. These
    # mirror the fields KB validation now writes into retrieval_precision.
    rp = (r.result_snapshot or {}).get("retrieval_precision") if isinstance(r.result_snapshot, dict) else None
    judge_variance = rp.get("judge_variance") if isinstance(rp, dict) else None
    judge_variance_meta = rp.get("judge_variance_meta") if isinstance(rp, dict) else None
    num_queries_judged = rp.get("num_queries_judged") if isinstance(rp, dict) else None
    judge_model = (r.result_snapshot or {}).get("judge_model") if isinstance(r.result_snapshot, dict) else None
    eval_mode = (r.result_snapshot or {}).get("mode") if isinstance(r.result_snapshot, dict) else None
    return {
        "uuid": r.uuid,
        "item_kind": r.item_kind,
        "item_id": r.item_id,
        "item_name": r.item_name,
        "run_type": r.run_type,
        "accuracy": r.accuracy,
        "consistency": r.consistency,
        "grade": r.grade,
        "score": r.score,
        "score_breakdown": r.score_breakdown if hasattr(r, 'score_breakdown') and r.score_breakdown else None,
        "model": r.model,
        "model_settings": r.model_settings,
        "num_runs": r.num_runs,
        "num_test_cases": r.num_test_cases,
        "num_checks": r.num_checks,
        "checks_passed": r.checks_passed,
        "checks_failed": r.checks_failed,
        "result_snapshot": r.result_snapshot,
        "extraction_config": r.extraction_config,
        "definition_hash": getattr(r, "definition_hash", None),
        "config_hash": getattr(r, "config_hash", None),
        "user_id": r.user_id,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        # Surfaced trust signals (None when missing — older runs).
        "judge_model": judge_model,
        "judge_variance": judge_variance,
        "judge_variance_meta": judge_variance_meta,
        "num_queries_judged": num_queries_judged,
        "mode": eval_mode,
        # Provenance — Phase 4 unification. None for legacy runs.
        "source": getattr(r, "source", None),
        "source_run_uuid": getattr(r, "source_run_uuid", None),
        # {"selected": n, "total": N} on a smoke-test run over chosen queries.
        "query_selection": (
            r.result_snapshot.get("query_selection")
            if isinstance(r.result_snapshot, dict) else None
        ),
        # {"fingerprint", "count", "category_counts"} of the KB questions the
        # run measured; the full list stays in result_snapshot. None on runs
        # from before question sets were recorded.
        "question_set": _question_set_summary(r.result_snapshot),
    }


def _question_set_summary(snapshot: object) -> Optional[dict]:
    qs = snapshot.get("question_set") if isinstance(snapshot, dict) else None
    if not isinstance(qs, dict) or not qs.get("fingerprint"):
        return None
    return {
        "fingerprint": qs["fingerprint"],
        "count": qs.get("count"),
        "category_counts": qs.get("category_counts") or {},
    }


# ---------------------------------------------------------------------------
# What an item's quality badge says
# ---------------------------------------------------------------------------

def _unvalidated(**extra: object) -> dict:
    return {"status": "unvalidated", "score": None, "tier": None, "config_changed": False, "stale": False,
            "last_validated_at": None, "regression_pending_review": False, **extra}


def _quality_item_id(item_kind: str, item: Workflow | SearchSet) -> str:
    """The ID an item's runs and its own metadata row are recorded under."""
    return str(getattr(item, "uuid", None)) if item_kind == "search_set" else str(item.id)


async def search_set_changes(
    ss: SearchSet, run_config: dict | None, snapshot: dict | None,
    current_keys: set[str] | None = None, run_model: str | None = None, run_config_hash: str | None = None,
    run_config_recorded: bool = True,
) -> list[str]:
    """What changed in an extraction set since a validation run measured it:
    its effective extraction settings, or its fields. A run made with a
    chosen model recorded the settings with that model written over them
    (extraction_validation_service._force_model_config): that is how it was
    tested, not an edit, so the current settings with the same model
    written over them count as unchanged. Any other model difference, a
    pinned model edited included, is a change. A run's ``config_hash`` is
    what it recorded when it has one (older runs may hold the hash without
    the settings); otherwise its settings are compared, a recorded ``{}``
    being a template with no settings (no hash is stored for those). A run
    older than the field (``run_config_recorded`` False) tells nothing about
    the settings. Exception-safe: any error reports no change."""
    from app.services.search_set_service import effective_extraction_config

    reasons: list[str] = []
    try:
        from app.services.extraction_validation_service import _force_model_config

        current = effective_extraction_config(ss) or {}
        candidates = [current, *([_force_model_config(current or None, run_model)] if run_model else [])]
        if run_config_hash:
            unchanged = any(c and compute_config_hash(c) == run_config_hash for c in candidates)
        elif not run_config_recorded:
            unchanged = True
        else:
            unchanged = (run_config or {}) in candidates
        if not unchanged:
            reasons.append("extraction settings changed since the last validation run")
        validated_fields: set[str] = set()
        for tc in (snapshot or {}).get("test_cases", []) or []:
            for fr in tc.get("fields", []) or []:
                name = fr.get("field_name") if isinstance(fr, dict) else None
                if name:
                    validated_fields.add(name)
        if validated_fields:
            if current_keys is None:
                current_keys = {i.searchphrase for i in await ss.get_extraction_items() if i.searchphrase}
            if current_keys != validated_fields:
                added = sorted(current_keys - validated_fields)
                removed = sorted(validated_fields - current_keys)
                detail = [*( [f"added: {', '.join(added[:5])}"] if added else []),
                          *( [f"removed: {', '.join(removed[:5])}"] if removed else [])]
                reasons.append("fields changed since the last validation run"
                               + (f" ({'; '.join(detail)})" if detail else ""))
    except Exception as e:  # noqa: BLE001
        logger.warning("Change check failed for extraction set %s: %s", getattr(ss, "uuid", None), e)
        return []
    return reasons


async def _item_changes(item_kind: str, item: Workflow | SearchSet, latest: dict) -> list[str]:
    """What changed in the item since its latest run measured it."""
    if item_kind == "search_set":
        return await search_set_changes(item, latest.get("extraction_config"),
                                        latest.get("result_snapshot"), run_model=latest.get("model"),
                                        run_config_hash=latest.get("config_hash"),
                                        run_config_recorded=latest.get("extraction_config_recorded", True))
    # A workflow run records the definition it scored as definition_hash (no
    # extraction_config: hashing that compared every run with {}). A run
    # from before the hash was stamped tells nothing.
    stored = latest.get("definition_hash")
    if not stored:
        return []
    try:
        from app.services.workflow_service import compute_workflow_definition_hash, get_workflow

        current = compute_workflow_definition_hash(await get_workflow(str(item.id)))
    except Exception as e:  # noqa: BLE001
        logger.warning("Change check failed for workflow %s: %s", getattr(item, "id", None), e)
        return []
    return [] if stored == current else ["the workflow changed since the last validation run"]


def _edited_after_measurement(rows: list[VerifiedItemMetadata], measured_at: object) -> bool:
    """An edit to a verified item clears its record's date and stamps
    updated_at (check_and_flag_stale_verification), keeping the score. A
    score measured before that edit describes an earlier version."""
    edits = [r.updated_at for r in rows
             if r.quality_score is not None and r.last_validated_at is None
             and (r.validation_run_count or 0) > 0 and isinstance(r.updated_at, datetime.datetime)]
    if not edits:
        return False
    edited = max(e if e.tzinfo else e.replace(tzinfo=datetime.timezone.utc) for e in edits)
    if isinstance(measured_at, str):
        from dateutil.parser import isoparse

        measured_at = isoparse(measured_at)
    if not isinstance(measured_at, datetime.datetime):
        return True
    if measured_at.tzinfo is None:
        measured_at = measured_at.replace(tzinfo=datetime.timezone.utc)
    return measured_at < edited


async def _seeded_score_edited(
    item_kind: str, rows: list[VerifiedItemMetadata], measured_at: object,
) -> bool:
    """A catalog score seeded with no run count, then edited here: the edit
    clears no date (there is none) and _edited_after_measurement can't see
    it, but check_and_flag_stale_verification raised a config_changed alert
    under the row's ID. One still unacknowledged, and newer than the score's
    date when it has one, means the score describes an earlier version."""
    seeded = [r.item_id for r in rows
              if r.quality_score is not None and r.last_validated_at is None
              and not (r.validation_run_count or 0)]
    if not seeded:
        return False
    from app.models.quality_alert import QualityAlert

    query: dict = {"item_kind": item_kind, "item_id": {"$in": seeded}, "alert_type": "config_changed",
                   "acknowledged": {"$ne": True}}
    if isinstance(measured_at, str):
        from dateutil.parser import isoparse

        measured_at = isoparse(measured_at)
    if isinstance(measured_at, datetime.datetime):
        query["created_at"] = {"$gt": measured_at if measured_at.tzinfo
                               else measured_at.replace(tzinfo=datetime.timezone.utc)}
    return await QualityAlert.find(query).count() > 0


def _merge_rows(
    catalog_row: VerifiedItemMetadata, own_row: VerifiedItemMetadata | None, measuring: dict | None,
) -> VerifiedItemMetadata:
    """The catalog row with this install's measurement merged in, as Explore
    merges them (verification_service.with_measured_quality). An edit clears
    the own row's date and keeps its score (check_and_flag_stale_verification);
    that merge then drops the row and the card fell back to the catalog's
    seeded score. A row measured here and then edited keeps its score, dated
    by the run that measured it, unless the catalog row was measured later;
    _edited_after_measurement still reports it outdated."""
    from app.services.verification_service import _MEASURED_FIELDS, with_measured_quality

    edited_here = (own_row is not None and own_row.quality_score is not None
                   and own_row.last_validated_at is None and (own_row.validation_run_count or 0) > 0)
    if not edited_here:
        return with_measured_quality(catalog_row, own_row)  # type: ignore[return-value]
    assert own_row is not None
    measured_at = None
    if measuring and measuring.get("created_at"):
        from dateutil.parser import isoparse

        measured_at = isoparse(measuring["created_at"])
        if measured_at.tzinfo is None:
            measured_at = measured_at.replace(tzinfo=datetime.timezone.utc)
    catalog_at = catalog_row.last_validated_at
    if catalog_at is not None and catalog_at.tzinfo is None:
        catalog_at = catalog_at.replace(tzinfo=datetime.timezone.utc)
    if catalog_at is not None and (measured_at is None or catalog_at > measured_at):
        return catalog_row
    merged = copy.copy(catalog_row)
    for field in _MEASURED_FIELDS:
        setattr(merged, field, getattr(own_row, field, None))
    return merged


def _older_than_two_weeks(meta: VerifiedItemMetadata | None, latest: dict | None) -> bool:
    """Whether this install's measurement is over two weeks old. A catalog
    score with no run here was measured by its author elsewhere: its age
    says nothing about this install, and it is not reported outdated."""
    if latest is None:
        return False
    now = datetime.datetime.now(datetime.timezone.utc)
    if meta and meta.last_validated_at:
        at = meta.last_validated_at
    elif latest and latest.get("created_at"):
        from dateutil.parser import isoparse

        at = isoparse(latest["created_at"])
    else:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=datetime.timezone.utc)
    return (now - at).days > 14


async def item_quality_statuses(
    item_kind: str,
    item_ids: Sequence[str],
    *,
    catalog_ids: dict[str, str] | None = None,
    items: dict[str, Workflow | SearchSet] | None = None,
    user_id: str | None = None,
) -> dict[str, dict]:
    """What the quality badge says for each extraction set or workflow: the
    one answer the item's quality card, chat's listings and chat's
    get_quality_info all give.

    ``item_ids`` are the IDs runs are recorded under: a search set's uuid, a
    workflow's ObjectId. ``catalog_ids`` maps a search set's uuid to its
    ObjectId, which keys its catalog row while its runs land on the
    uuid-keyed one; the two are merged as Explore merges them (a workflow's
    are the same row).

    Score, tier and needs review come from a handful of queries for all the
    items, reading only a few fields of each latest run. The checks behind
    "outdated" (what changed since the run, its age, model and test-case
    drift) need the item and its full run, so they are made only for the
    items in ``items``, concurrently, as ``user_id``'s next run would be
    read; one that fails reports that item not outdated.
    """
    import asyncio

    ids = list(dict.fromkeys(i for i in item_ids if i))
    if not ids:
        return {}
    catalog_ids = catalog_ids or {}
    items = items or {}
    lookup = list(dict.fromkeys([*ids, *(catalog_ids[i] for i in ids if catalog_ids.get(i))]))
    rows: dict[str, VerifiedItemMetadata] = {}
    for m in await VerifiedItemMetadata.find({"item_kind": item_kind, "item_id": {"$in": lookup}}).to_list():
        rows.setdefault(m.item_id, m)
    # The score's run, as the card has always read it. The outdated checks
    # read the newest run that measured the item, whole, for the rows shown.
    latest_runs = await get_latest_validations([(item_kind, i) for i in ids], scored_only=True, light=True)
    # The run that measured the item (an optimizer apply's record tested
    # nothing): its count, run count and date go with what the badge says
    # about the evidence, so one badge never mixes two runs.
    measuring_light = await get_latest_validations(
        [(item_kind, i) for i in ids], scored_only=True, light=True, measured_only=True,
    )
    checked = [i for i in ids if i in items]
    measured_runs = await get_latest_validations(
        [(item_kind, i) for i in checked], scored_only=True, measured_only=True,
    ) if checked else {}
    quality_config: dict | None = None

    out: dict[str, dict] = {}
    to_check: list[tuple[str, dict, VerifiedItemMetadata | None, list[VerifiedItemMetadata], dict | None, object,
                         dict | None]] = []
    for item_id in ids:
        own_row = rows.get(item_id)
        catalog_row = rows.get(catalog_ids[item_id]) if catalog_ids.get(item_id) else None
        present = [r for r in (own_row, catalog_row) if r is not None]
        latest = latest_runs.get((item_kind, item_id))
        measuring = measuring_light.get((item_kind, item_id))
        meta = _merge_rows(catalog_row, own_row, measuring) if catalog_row else own_row
        # Monitoring flags a drop on whichever row holds the results.
        flagged = any(r.regression_pending_review for r in present)
        if not latest and not meta:
            out[item_id] = _unvalidated()
            continue
        # A catalog tier with no score and no run behind it is the author's
        # claim, not a measurement (#1013 §5): reported as unvalidated, with
        # the claim passed separately so the card can say whose rating it is.
        if not latest and meta and meta.quality_score is None:
            out[item_id] = _unvalidated(tier_asserted=meta.quality_tier, regression_pending_review=flagged)
            continue
        score: float | None
        tier: str | None
        if meta is not None and meta.quality_score is not None:
            score, tier = meta.quality_score, meta.quality_tier
            measured_at: object = meta.last_validated_at
            # The count measured with this score; 0 is a record that never
            # recorded one.
            cases = meta.test_case_count or None
        else:
            # A saved run can precede catalog metadata. Interpret it with the
            # configured thresholds rather than presenting a missing tier as poor.
            score = latest.get("score") if latest else None
            if quality_config is None:
                quality_config = (await SystemConfig.get_config()).get_quality_config()
            tier = compute_quality_tier(score, quality_config)
            evidence = measuring or latest
            measured_at = evidence.get("created_at") if evidence else None
            cases = evidence.get("num_test_cases") if evidence else None
        evidence_run = measuring or latest
        last_at = (meta.last_validated_at.isoformat() if meta and meta.last_validated_at
                   else evidence_run.get("created_at") if evidence_run else None)
        status: dict = {
            "status": "validated",
            "score": score,
            "tier": tier,
            "last_validated_at": last_at,
            "num_test_cases": cases,
            "num_runs": evidence_run.get("num_runs") if evidence_run else None,
            "config_changed": False,
            "stale": False,
            # Monitoring already decided this item regressed and nobody has
            # looked at it yet; the badge says so instead of the tier alone.
            "regression_pending_review": flagged,
        }
        out[item_id] = status
        if item_id in items:
            to_check.append((item_id, status, meta, present, evidence_run, measured_at,
                             measured_runs.get((item_kind, item_id))))

    async def check(item_id: str, status: dict, meta: VerifiedItemMetadata | None,
                    present: list[VerifiedItemMetadata], latest: dict | None, measured_at: object,
                    measured: dict | None) -> None:
        try:
            # Age and an edit since need no more than the score's date.
            edited = (_edited_after_measurement(present, measured_at)
                      or await _seeded_score_edited(item_kind, present, measured_at))
            reasons = ["it was edited after it was validated"] if edited else []
            status["stale"] = _older_than_two_weeks(meta, latest)
            # What changed, and drift, need the measuring run whole; one that
            # can't be read leaves them unknown.
            if measured and not measured.get("unreadable"):
                item = items[item_id]
                reasons = [*await _item_changes(item_kind, item, measured), *reasons]
                status.update(await item_validation_drift(item_kind, measured, user_id=user_id or "", item=item))
            status["config_changed"] = bool(reasons)
            status["change_reasons"] = reasons
        except Exception as e:  # noqa: BLE001
            # The score stands; only whether it is outdated is unknown.
            logger.warning("Outdated checks failed for %s %s: %s", item_kind, item_id, e)

    await asyncio.gather(*(check(*args) for args in to_check))
    return out


async def item_quality_status(item_kind: str, item: Workflow | SearchSet, *, user_id: str) -> dict:
    """``item_quality_statuses`` for one item, outdated checks included: the
    quality card's answer."""
    item_id = _quality_item_id(item_kind, item)
    catalog_ids = {item_id: str(item.id)} if item_kind == "search_set" and getattr(item, "id", None) else None
    statuses = await item_quality_statuses(
        item_kind, [item_id], catalog_ids=catalog_ids, items={item_id: item}, user_id=user_id,
    )
    return statuses[item_id]


def badge_outdated(status: dict) -> bool:
    """Whether the badge says "Evaluation outdated", as the card decides it."""
    return bool(status.get("stale") or status.get("config_changed")
                or status.get("model_changed") or status.get("test_cases_changed"))


async def _kb_stale(ids: list[str], since: object = None) -> bool:
    """Whether monitoring raised an unacknowledged "stale" alert for a KB
    (its sources changed or its score aged), under either ID, after its
    newest run ``since``: a re-validation answers an earlier alert, which
    only an admin acknowledging would otherwise clear. Best-effort."""
    from app.models.quality_alert import QualityAlert

    query: dict = {"item_kind": "knowledge_base", "item_id": {"$in": ids}, "alert_type": "stale",
                   "acknowledged": {"$ne": True}}
    if isinstance(since, str):
        from dateutil.parser import isoparse

        since = isoparse(since)
    if isinstance(since, datetime.datetime):
        query["created_at"] = {"$gt": since if since.tzinfo else since.replace(tzinfo=datetime.timezone.utc)}
    try:
        return await QualityAlert.find(query).count() > 0
    except Exception as e:  # noqa: BLE001
        logger.warning("Stale alert lookup failed for knowledge base %s: %s", ids, e)
        return False


async def _kb_pending_review(ids: list[str]) -> bool:
    """Whether monitoring flagged a score drop on a KB's record, under its
    uuid or its ObjectId. Best-effort: a failed lookup reports no flag."""
    try:
        return await VerifiedItemMetadata.find(
            {"item_kind": "knowledge_base", "item_id": {"$in": ids}, "regression_pending_review": True},
        ).count() > 0
    except Exception as e:  # noqa: BLE001
        logger.warning("Review flag lookup failed for knowledge base %s: %s", ids, e)
        return False


async def kb_quality_status(kb_uuid: str, object_id: str | None = None) -> dict:
    """What a knowledge base's quality panel shows: its newest scored run
    (smoke tests skipped) and that run's tier. A run's snapshot can lack the
    tier (it is set after the snapshot is saved, and monthly checks store
    only the raw score): it is then read with the configured cut-offs.
    ``regression_pending_review`` is read from its record by either ID."""
    latest = (await get_latest_validations([("knowledge_base", kb_uuid)], scored_only=True)).get(
        ("knowledge_base", kb_uuid))
    if not latest or latest.get("score") is None:
        return {"status": "unvalidated", "score": None, "tier": None, "last_validated_at": None}
    raw_snapshot = latest.get("result_snapshot")
    snapshot: dict = raw_snapshot if isinstance(raw_snapshot, dict) else {}
    tier = snapshot.get("quality_tier")
    if not tier:
        tier = compute_quality_tier(latest["score"], (await SystemConfig.get_config()).get_quality_config())
    return {
        "status": "validated",
        "score": latest["score"],
        "tier": tier,
        "last_validated_at": latest.get("created_at"),
        # The panel's count: the history row carries num_queries_judged only.
        "num_test_cases": latest.get("num_queries_judged"),
        "regression_pending_review": await _kb_pending_review([i for i in (kb_uuid, object_id) if i]),
        # What made the chat badge read "Evaluation outdated" for a KB.
        "stale": await _kb_stale([i for i in (kb_uuid, object_id) if i], since=latest.get("created_at")),
        "stale_reason": "monitoring flagged its result as stale (its sources changed, or the result aged)",
    }
