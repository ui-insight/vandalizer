"""Celery tasks for KB validation and auto-generation of test queries.

Routes via the ``tasks.kb.*`` namespace. The async path is optional — sync
endpoints (``POST /knowledge/{uuid}/validate`` etc.) keep the inline behaviour
for short runs; these tasks are used when the request body sets ``async=true``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from celery import Task

from collections.abc import Coroutine
from typing import Any, TypeVar
from datetime import datetime

import logging

from app.celery_app import celery
from app.tasks import TRANSIENT_EXCEPTIONS, run_task_async

T = TypeVar("T")

logger = logging.getLogger(__name__)


def _run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Run an async coroutine from sync Celery task context, releasing the
    loop's pooled LLM HTTP client on teardown (see ``run_task_async``)."""
    return run_task_async(coro)


@celery.task(
    bind=True,
    name="tasks.kb.validate_kb",
    track_started=True,
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=2,
    default_retry_delay=10,
)
def validate_kb_task(
    self: Task,
    kb_uuid: str,
    user_id: str,
    mode: str = "judge",
    skip_judge: bool = False,
    query_uuids: list[str] | None = None,
) -> dict[str, object]:
    """Run a KB validation in the background and persist a ValidationRun.

    ``query_uuids`` restricts the run to those test queries (a smoke test).
    """
    return _run_async(_validate_kb_async(kb_uuid, user_id, mode, skip_judge, query_uuids, self.request.id))


async def _validate_kb_async(
    kb_uuid: str, user_id: str, mode: str, skip_judge: bool,
    query_uuids: list[str] | None = None,
    task_id: str | None = None,
) -> dict[str, object]:
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.models.validation_run import ValidationRun
    if task_id:
        saved = await ValidationRun.find_one({
            "item_kind": "knowledge_base", "item_id": kb_uuid, "user_id": user_id,
            "result_snapshot.validation_task_id": task_id,
        })
        if saved:
            return {"kb_uuid": kb_uuid, "already_completed": True}
    from app.services.kb_validation_service import run_kb_validation
    result = await run_kb_validation(
        kb_uuid, user_id, mode=mode, skip_judge=skip_judge, query_uuids=query_uuids, validation_task_id=task_id,
    )
    # Compact return value — the full result is in the persisted ValidationRun.
    return {
        "kb_uuid": kb_uuid,
        "raw_score": result.get("raw_score"),
        "mode": result.get("mode"),
        "judge_model": result.get("judge_model"),
    }


@celery.task(
    bind=True,
    name="tasks.kb.generate_test_queries",
    retry_backoff=True,
    max_retries=2,
    default_retry_delay=10,
)
def generate_test_queries_task(self: Task, kb_uuid: str, user_id: str, coverage: str = "standard") -> dict[str, object]:
    """Auto-generate KBTestQuery records via LLM in the background.

    Retries transient connection blips on a fresh attempt with backoff — this
    includes pydantic-ai's ``ModelAPIError`` ("Connection error.", the oauthdev
    outbound-socket blip), which the generator's tight in-process retries can
    miss when the blip outlasts their ~6s window. ``ModelHTTPError`` (an HTTP
    *status* error, and a ModelAPIError subclass) is deliberately not retried —
    a 4xx won't improve on retry — so it's caught and re-raised first.
    """
    from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError

    from app.services.llm_service import LLMCallDeadlineExceeded

    retry_on: tuple[type[BaseException], ...] = (ModelAPIError, *TRANSIENT_EXCEPTIONS)
    try:
        return _run_async(_generate_test_queries_async(kb_uuid, user_id, coverage))
    except (ModelHTTPError, LLMCallDeadlineExceeded):
        # Neither improves on a retry: a status error fails the same way, and
        # a spent call budget (also a ModelAPIError) already covered every
        # retry worth making — another delivery spends it again (#1295).
        raise
    except retry_on as exc:
        raise self.retry(exc=exc)


async def _generate_test_queries_async(kb_uuid: str, user_id: str, coverage: str) -> dict[str, object]:
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.services.kb_question_generator import KBQuestionGenerator
    created = await KBQuestionGenerator().generate(
        kb_uuid, user_id, coverage=coverage, persist=True,
    )
    return {"created": len(created), "uuids": [q.uuid for q in created]}


# ---------------------------------------------------------------------------
# KB URL ingestion task.
#
# Fetching a URL (httpx + Playwright browser fallback) and, when crawl is
# enabled, walking up to 50 child pages serially can take many minutes — far
# longer than nginx's proxy_read_timeout. Running it inline in the request
# handler is what produced the 502 on POST /knowledge/{uuid}/add_urls. The
# frontend already drives this as a background flow (it sets status="building"
# and polls source status), so we dispatch here and return immediately.
# ---------------------------------------------------------------------------


@celery.task(
    bind=True,
    name="tasks.kb.add_urls",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=2,
    default_retry_delay=10,
    soft_time_limit=1800,  # 30 min — accommodates a full 50-page crawl
    time_limit=1860,
)
def add_urls_task(
    self: Task,
    kb_uuid: str,
    urls: list[str],
    crawl_enabled: bool = False,
    max_crawl_pages: int = 5,
    allowed_domains: str = "",
) -> dict[str, object]:
    """Fetch, crawl, chunk and embed URLs into a KB in the background."""
    return _run_async(_add_urls_async(
        kb_uuid, urls, crawl_enabled, max_crawl_pages, allowed_domains,
    ))


async def _add_urls_async(
    kb_uuid: str,
    urls: list[str],
    crawl_enabled: bool,
    max_crawl_pages: int,
    allowed_domains: str,
) -> dict[str, object]:
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.models.knowledge import KnowledgeBase
    from app.services import knowledge_service as svc

    kb = await KnowledgeBase.find_one(KnowledgeBase.uuid == kb_uuid)
    if not kb:
        logger.warning("KB %s not found for add_urls; skipping.", kb_uuid)
        return {"kb_uuid": kb_uuid, "added": 0}

    added = await svc.add_urls(
        kb, urls,
        crawl_enabled=crawl_enabled,
        max_crawl_pages=max_crawl_pages,
        allowed_domains=allowed_domains,
    )
    return {"kb_uuid": kb_uuid, "added": added}


@celery.task(
    bind=True,
    name="tasks.kb.ingest_url_sources",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=2,
    default_retry_delay=10,
    # Batches are sized so one fits: ten pages, or one page and its crawl.
    soft_time_limit=1800,
    time_limit=1860,
)
def ingest_url_sources_task(
    self: Task,
    kb_uuid: str,
    source_uuids: list[str],
    crawl_enabled: bool = False,
    max_crawl_pages: int = 5,
    allowed_domains: str = "",
) -> dict[str, object]:
    """Fetch, crawl, chunk and embed one batch of pre-registered URL sources.
    See knowledge_service.register_url_sources."""
    return _run_async(_ingest_url_sources_async(
        kb_uuid, source_uuids, crawl_enabled, max_crawl_pages, allowed_domains,
    ))


async def _ingest_url_sources_async(
    kb_uuid: str,
    source_uuids: list[str],
    crawl_enabled: bool,
    max_crawl_pages: int,
    allowed_domains: str,
) -> dict[str, object]:
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.models.knowledge import KnowledgeBase
    from app.services import knowledge_service as svc

    kb = await KnowledgeBase.find_one(KnowledgeBase.uuid == kb_uuid)
    if not kb:
        logger.warning("KB %s not found for ingest_url_sources; skipping.", kb_uuid)
        return {"kb_uuid": kb_uuid, "added": 0}

    added = await svc.ingest_url_sources(
        kb, source_uuids,
        crawl_enabled=crawl_enabled,
        max_crawl_pages=max_crawl_pages,
        allowed_domains=allowed_domains,
    )
    return {"kb_uuid": kb_uuid, "added": added}


@celery.task(
    bind=True,
    name="tasks.kb.preview_urls",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=2,
    default_retry_delay=10,
    soft_time_limit=1800,  # same budget as add_urls: a preview runs the same crawl
    time_limit=1860,
)
def preview_urls_task(self: Task, preview_uuid: str) -> dict[str, object]:
    """Fetch (and crawl) URLs for review, writing nothing to the KB."""
    return _run_async(_preview_urls_async(preview_uuid))


async def _preview_urls_async(preview_uuid: str) -> dict[str, object]:
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.services import kb_url_preview

    await kb_url_preview.run_preview(preview_uuid)
    return {"preview_uuid": preview_uuid}


@celery.task(
    bind=True,
    name="tasks.kb.commit_url_preview",
    soft_time_limit=1800,
    time_limit=1860,
)
def commit_url_preview_task(self: Task, preview_uuid: str, page_ids: list[str]) -> dict[str, object]:
    """Index the pages a user kept from a URL preview.

    Not auto-retried: a retry after some pages were indexed would skip them
    as duplicates and report a lower count, and the rows it did write stand.
    """
    return _run_async(_commit_url_preview_async(preview_uuid, page_ids))


async def _commit_url_preview_async(preview_uuid: str, page_ids: list[str]) -> dict[str, object]:
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.services import kb_url_preview

    added = await kb_url_preview.commit_preview(preview_uuid, page_ids)
    return {"preview_uuid": preview_uuid, "added": added}


@celery.task(
    bind=True,
    name="tasks.kb.refresh_url_source",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=2,
    default_retry_delay=10,
    # One page fetch + embed. A long page is indexed in full (millions of
    # characters, thousands of chunks), so this matches that, not a prompt.
    soft_time_limit=3600,
    time_limit=3660,
)
def refresh_url_source_task(
    self: Task, kb_uuid: str, source_uuid: str, queued_at: str | None = None, scheduled: bool = False,
) -> dict[str, object]:
    """Re-fetch one URL source in place. See knowledge_service.refresh_url_source."""
    return _run_async(_refresh_url_source_async(kb_uuid, source_uuid, queued_at, scheduled))


def _same_stamp(stored: datetime | None, queued_at: str | None) -> bool:
    """Whether this task is the latest queueing of the source's refresh."""
    if queued_at is None or stored is None:
        return True  # a task queued before stamps were passed along
    import datetime as _dt

    def _utc(value: _dt.datetime) -> _dt.datetime:
        return value if value.tzinfo else value.replace(tzinfo=_dt.timezone.utc)

    # Both sides can arrive naive. Mongo hands datetimes back naive (the client
    # is not tz_aware), and the refresh route read its stamp off the source
    # *after* save(), which merges that naive value back — so every
    # per-source Refresh crashed here with "can't subtract offset-naive and
    # offset-aware datetimes" (Sentry 7755236750), leaving the source pending
    # and the KB "building". Stamps already sitting in the queue are naive, so
    # the comparison has to tolerate them, not just the producer be fixed.
    try:
        parsed = _dt.datetime.fromisoformat(queued_at)
    except ValueError:
        return True
    return abs((_utc(stored) - _utc(parsed)).total_seconds()) < 1


async def _refresh_url_source_async(
    kb_uuid: str, source_uuid: str, queued_at: str | None = None, scheduled: bool = False,
) -> dict[str, object]:
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.models.knowledge import KnowledgeBase, KnowledgeBaseSource
    from app.services import knowledge_service as svc

    kb = await KnowledgeBase.find_one(KnowledgeBase.uuid == kb_uuid)
    if not kb:
        logger.warning("KB %s not found for refresh_url_source; skipping.", kb_uuid)
        return {"kb_uuid": kb_uuid, "refreshed": False}
    source = await KnowledgeBaseSource.find_one(
        KnowledgeBaseSource.uuid == source_uuid,
        KnowledgeBaseSource.knowledge_base_uuid == kb_uuid,
    )
    if not source:
        logger.warning("Source %s not found in KB %s for refresh; skipping.", source_uuid, kb_uuid)
        # The router flipped the KB to "building"; restore its real status.
        await svc.recalculate_stats(kb)
        return {"kb_uuid": kb_uuid, "refreshed": False}

    if not _same_stamp(getattr(source, "refresh_queued_at", None), queued_at):
        # Queued again since (the previous task sat past the abandoned-refresh
        # window); that later task owns the refresh. Two would race each other
        # deleting and re-adding the same chunks.
        logger.info("Refresh of KB source %s superseded by a later queueing; skipping.", source_uuid)
        return {"kb_uuid": kb_uuid, "source_uuid": source_uuid, "refreshed": False, "reason": "superseded"}

    # What the page said before, for the change summary a scheduled refresh
    # sends; refresh_url_source overwrites all three.
    previous_text = getattr(source, "content", None)
    previous_title = getattr(source, "url_title", None)
    previous_outcome = getattr(source, "last_refresh_outcome", None)
    try:
        reason = await svc.refresh_url_source(source, kb)
    except TRANSIENT_EXCEPTIONS:
        raise  # Celery retries these; the stale-refresh window covers the rest.
    except Exception as e:
        # refresh_url_source handles fetch and embed failures itself; anything
        # else (a failed save, a bug) used to leave the source "processing"
        # for good. Put it back: its chunks are whatever the index holds.
        logger.exception("Refresh of KB source %s crashed", source_uuid)
        reason = f"Refresh failed: {e}"[:2000]
        source.status = "ready" if source.chunk_count else "error"
        source.error_message = reason
        source.last_refresh_error = reason
        # Recorded so the next scheduled pass sees the source already failing
        # and stays quiet, as it does for a failed fetch.
        from app.utils import kb_source_currency as _currency

        source.last_refresh_outcome = _currency.OUTCOME_RETRIEVAL_FAILED
        try:
            await source.save()
        except Exception:
            logger.exception("Could not restore KB source %s after a failed refresh", source_uuid)
    if scheduled:
        from app.services import kb_refresh_notifications as notify
        from app.utils import kb_source_currency as currency

        if reason is not None:
            await notify.notify_source_refresh_failed(
                kb, source, reason, previous_outcome=previous_outcome,
            )
        elif getattr(source, "last_refresh_outcome", None) == currency.OUTCOME_REFRESHED:
            await notify.notify_source_changed(
                kb, source,
                notify.summarize_change(previous_text, source.content, previous_title, source.url_title),
            )
    # Unconditional: the router set status="building" before dispatching.
    await svc.recalculate_stats(kb)
    return {"kb_uuid": kb_uuid, "source_uuid": source_uuid, "refreshed": reason is None, "reason": reason}


@celery.task(
    bind=True,
    name="tasks.kb.refresh_due_url_sources",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=2,
)
def refresh_due_url_sources_task(self: Task) -> dict[str, object]:
    """Beat: queue a refresh for every web source due under its KB's
    ``url_refresh_interval``. See services/kb_url_refresh.py."""
    return _run_async(_refresh_due_url_sources_async())


async def _refresh_due_url_sources_async() -> dict[str, object]:
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.services import kb_url_refresh

    # First, so a source whose refresh died is settled (and its KB stops
    # reporting "building") even in a KB with no refresh interval.
    recovered = await kb_url_refresh.recover_stalled_sources()
    return {**await kb_url_refresh.refresh_due_sources(), "recovered": recovered["sources"]}


# ---------------------------------------------------------------------------
# KB Autovalidate optimizer task — long-running, no auto-retry.
#
# Idempotency mid-trial is not safe: a retry would re-run trials that already
# spent tokens. If the worker crashes mid-run, the orphaned KBOptimizationRun
# is left in status="running" and a future janitor task can mark it failed.
# ---------------------------------------------------------------------------


@celery.task(
    bind=True,
    name="tasks.kb.optimize_kb",
    autoretry_for=(),  # explicit: no retries
    soft_time_limit=5400,  # 90 min — accommodates Thorough tier
    time_limit=5460,
)
def optimize_kb_task(
    self: Task,
    kb_uuid: str,
    user_id: str,
    run_uuid: str,
    token_budget: int,
    include_indexing_track: bool = False,
    apply_on_finish: bool = False,
) -> dict[str, object]:
    """Drive a KBOptimizationRun. The pre-allocated run document is passed in
    so the API route can return its UUID before the worker picks up the job.
    """
    return _run_async(_optimize_kb_async(
        kb_uuid, user_id, run_uuid, token_budget,
        include_indexing_track, apply_on_finish,
    ))


async def _optimize_kb_async(
    kb_uuid: str,
    user_id: str,
    run_uuid: str,
    token_budget: int,
    include_indexing_track: bool,
    apply_on_finish: bool,
) -> dict[str, object]:
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.services.kb_optimizer import KBOptimizer
    run_doc = await KBOptimizer().run(
        kb_uuid=kb_uuid,
        user_id=user_id,
        run_uuid=run_uuid,
        token_budget=token_budget,
        include_indexing_track=include_indexing_track,
        apply_on_finish=apply_on_finish,
    )
    return {
        "run_uuid": run_uuid,
        "kb_uuid": kb_uuid,
        "status": run_doc.status,
        "optimized_score": run_doc.optimized_score,
        "baseline_no_kb_score": run_doc.baseline_no_kb_score,
        "baseline_default_score": run_doc.baseline_default_score,
        "best_config": run_doc.best_config,
    }


# ---------------------------------------------------------------------------
# Orphan-run janitor
#
# If a worker crashes mid-run (or is SIGKILLed at the hard time limit), an
# optimization run document is left in status="running" forever — which both
# confuses the UI (perpetual progress spinner) and blocks new optimizations on
# the same subject (the start paths return 409 because an "active" run already
# exists). This task sweeps all three optimizer run collections — KB,
# workflow, extraction — and marks stuck docs failed. Extraction also reaps
# on start and from its read endpoints, and workflow reaps on start; the
# janitor adds the time dimension so a run nobody polls or restarts still
# heals instead of spinning until someone edits the database. All three
# collections now also reap on start and from their read endpoints (#835).
#
# 2× the optimizer tasks' soft_time_limit (5400s) is the cutoff. Anything
# older than that hasn't legitimately been running this whole time — the
# worker would have raised SoftTimeLimitExceeded and we'd see status="failed"
# already. So 3h is a safe floor.
# ---------------------------------------------------------------------------


ORPHAN_RUN_AGE_SECONDS = 5400 * 2  # 3 hours


@celery.task(
    bind=True,
    name="tasks.passive.optimization_janitor",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=2,
)
def optimization_janitor(self: Task) -> dict[str, object]:
    """Hourly: mark abandoned KB/workflow/extraction optimization runs failed."""
    return _run_async(_optimization_janitor_async())


async def _optimization_janitor_async() -> dict:
    import datetime as _dt
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.models.kb_optimization_run import KBOptimizationRun
    from app.models.workflow_optimization_run import WorkflowOptimizationRun

    cutoff = _dt.datetime.now(tz=_dt.timezone.utc) - _dt.timedelta(seconds=ORPHAN_RUN_AGE_SECONDS)
    reaped = 0
    scanned = 0

    # KB runs: the cutoff pre-filters the candidates (a never-picked-up run
    # is matched too, since status covers queued), and kb_optimizer.reap_one
    # owns the finalization write -- the same function the KB start path and
    # read endpoints call, so the janitor and the on-demand sweeps cannot
    # disagree about what "stuck" means or how it is recorded.
    from app.services import kb_optimizer

    stuck = await KBOptimizationRun.find(
        {"status": {"$in": ["queued", "running"]}, "started_at": {"$lt": cutoff}},
    ).to_list()
    scanned += len(stuck)
    for run in stuck:
        try:
            updated = await kb_optimizer.reap_one(run)
            if updated is not None and updated.status not in ("queued", "running"):
                reaped += 1
        except Exception as e:  # pragma: no cover — defensive
            logger.warning("Janitor could not reap run %s: %s", run.uuid, e)

    # Extraction and workflow runs each have their own reap_one — both revoke
    # the run's Celery task (so a still-queued copy can't resurrect the doc)
    # and honor a user-requested cancel — so delegate rather than duplicate
    # the finalization write in a second place. reap_one no-ops on a run
    # young enough to still be legitimately executing.
    from app.models.extraction_optimization_run import ExtractionOptimizationRun
    from app.services import extraction_optimizer, workflow_optimizer

    for model_cls, reap_one in (
        (ExtractionOptimizationRun, extraction_optimizer.reap_one),
        (WorkflowOptimizationRun, workflow_optimizer.reap_one),
    ):
        candidates = await model_cls.find(
            {"status": {"$in": ["queued", "running"]}},
        ).to_list()
        scanned += len(candidates)
        for run in candidates:
            try:
                candidate_updated = await reap_one(run)
                if candidate_updated is not None and candidate_updated.status not in ("queued", "running"):
                    reaped += 1
            except Exception as e:  # pragma: no cover — defensive
                logger.warning("Janitor could not reap run %s: %s", run.uuid, e)

    if reaped:
        logger.info("Optimization janitor reaped %d orphan run(s)", reaped)
    return {"reaped": reaped, "scanned": scanned}


# ---------------------------------------------------------------------------
# Passive monthly re-validation of applied KB tunings.
#
# Closes the feedback loop after Apply: once a config is live on a KB, no
# part of the system re-checks whether it still wins on fresh queries. KB
# content drifts and the applied config may quietly stop helping. This task
# re-runs the validation judge on every KB with a live ``rag_config_override``
# and emits a ``regression`` QualityAlert when the headline score has fallen
# more than 10pts vs the originally applied optimization run's optimized score.
# ---------------------------------------------------------------------------


# Regression detection thresholds for the passive sweep.
REGRESSION_DELTA_THRESHOLD = -0.10  # 10pts drop on 0..1 scale
CRITICAL_DELTA_THRESHOLD = -0.20    # 20pts drop → critical instead of warning
REGRESSION_MIN_QUERIES = 5          # require at least this many judged queries


@celery.task(
    bind=True,
    name="tasks.passive.kb_revalidate_applied",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=1,
)
def kb_revalidate_applied(self: Task) -> dict[str, object]:
    """Monthly: re-judge KBs with live ``rag_config_override`` and alert on regressions."""
    return _run_async(_kb_revalidate_applied_async())


async def _kb_revalidate_applied_async() -> dict:
    from app.config import Settings
    from app.database import init_db

    await init_db(Settings())

    from app.models.kb_optimization_run import KBOptimizationRun
    from app.models.knowledge import KnowledgeBase
    from app.models.quality_alert import QualityAlert
    from app.models.validation_run import ValidationRun
    from app.services.kb_validation_service import run_kb_validation

    tuned_kbs = await KnowledgeBase.find(
        {
            "rag_config_override": {"$ne": None},
            "rag_config_override_run_uuid": {"$ne": None},
        },
    ).to_list()

    rechecked = 0
    regressions = 0
    for kb in tuned_kbs:
        run = await KBOptimizationRun.find_one(
            {"uuid": kb.rag_config_override_run_uuid},
        )
        if run is None or run.optimized_score is None:
            continue
        try:
            result = await run_kb_validation(kb.uuid, kb.user_id, mode="judge")
        except Exception as e:
            logger.warning("Passive re-validate failed for KB %s: %s", kb.uuid, e)
            continue
        rechecked += 1
        # ``raw_score`` is 0..100 (validation header units); persist the same
        # scale on ValidationRun so the existing quality-timeline chart needs
        # no special-case branch for passive rows.
        current_score_pct = float(result.get("raw_score") or 0.0)
        current_score = current_score_pct / 100.0
        applied_score = float(run.optimized_score or 0.0)
        delta = current_score - applied_score
        retrieval = result.get("retrieval_precision") or {}
        n_judged = int(retrieval.get("num_queries_judged") or 0)

        try:
            await ValidationRun(
                item_kind="knowledge_base",
                item_id=kb.uuid,
                item_name=kb.title or "",
                run_type="kb_validation",
                score=current_score_pct,
                score_breakdown={
                    "applied_score": round(applied_score, 4),
                    "current_score": round(current_score, 4),
                    "delta": round(delta, 4),
                    "n_judged": n_judged,
                },
                result_snapshot={"raw_score": current_score_pct},
                num_test_cases=n_judged,
                user_id=kb.user_id,
                source="passive_monthly",
                source_run_uuid=run.uuid,
            ).insert()
        except Exception as e:  # pragma: no cover — defensive
            logger.warning("Could not persist ValidationRun for KB %s: %s", kb.uuid, e)

        if delta < REGRESSION_DELTA_THRESHOLD and n_judged >= REGRESSION_MIN_QUERIES:
            regressions += 1
            severity = "critical" if delta < CRITICAL_DELTA_THRESHOLD else "warning"
            try:
                await QualityAlert(
                    alert_type="regression",
                    item_kind="knowledge_base",
                    item_id=kb.uuid,
                    item_name=kb.title or "",
                    severity=severity,
                    message=(
                        f"Applied KB tuning dropped {abs(delta) * 100:.0f}pts since apply "
                        f"({applied_score * 100:.0f}% → {current_score * 100:.0f}%, "
                        f"n={n_judged} queries). Re-run Autovalidate to find a fresh winner."
                    ),
                    previous_score=round(applied_score * 100.0, 1),
                    current_score=round(current_score_pct, 1),
                ).insert()
            except Exception as e:  # pragma: no cover — defensive
                logger.warning("Could not persist QualityAlert for KB %s: %s", kb.uuid, e)

    if rechecked:
        logger.info(
            "Passive KB re-validation: rechecked %d, regressions %d, total tuned KBs %d",
            rechecked, regressions, len(tuned_kbs),
        )
    return {
        "rechecked": rechecked,
        "regressions": regressions,
        "scanned": len(tuned_kbs),
    }
