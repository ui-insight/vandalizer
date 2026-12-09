"""Admin-triggered verified-catalog upgrade Celery task.

Runs the seed pass (and, optionally, the prune/retire pass) against the
bundled seed files, records progress on the SystemConfig singleton so the admin
UI can poll it, and notifies admins on completion or failure.
"""

from __future__ import annotations
from collections.abc import Coroutine
from typing import Any, TypeVar

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from celery import Task


import datetime
import logging

from app.celery_app import celery
from app.tasks import run_task_async

logger = logging.getLogger(__name__)
T = TypeVar('T')


def _run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Run an async coroutine from sync Celery task context, releasing the
    loop's pooled LLM HTTP client on teardown (see ``run_task_async``)."""
    return run_task_async(coro)


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


@celery.task(bind=True, name="tasks.catalog.upgrade")
def upgrade_catalog_task(self: Task, target_version: str, prune: bool, user_id: str) -> dict:
    """Apply the bundled catalog: seed (add/refresh) then optionally retire
    items dropped from the catalog. State is mirrored to
    SystemConfig.catalog_upgrade throughout for the admin UI to poll."""
    started = _now_iso()

    async def _run() -> dict:
        from app.config import Settings
        from app.database import init_db
        from app.models.system_config import SystemConfig
        from app.models.user import User
        from app.services import notification_service
        from scripts.seed_catalog import ALL_TYPES, prune_stale_seeded_items, seed_catalog

        await init_db(Settings())

        async def _notify_admins(kind: str, title: str, body: str) -> None:
            admins = await User.find(
                {"$or": [{"is_admin": True}, {"is_staff": True}]}
            ).to_list()
            for admin in admins:
                try:
                    await notification_service.create_notification(
                        user_id=admin.user_id,
                        kind=kind,
                        title=title,
                        body=body,
                        link="/admin?tab=catalog",
                    )
                except Exception:  # one bad recipient shouldn't abort the rest
                    logger.warning("catalog notify failed for %s", getattr(admin, "user_id", "?"))

        # Mark running (router also sets this; refresh started_at defensively).
        cfg = await SystemConfig.get_config()
        cfg.catalog_upgrade = {
            "state": "running",
            "target_version": target_version,
            "started_at": started,
            "by": user_id,
            "prune": prune,
        }
        await cfg.save()

        try:
            seed_summary = await seed_catalog(types=set(ALL_TYPES))
            retired = []
            if prune:
                retired = await prune_stale_seeded_items(set(ALL_TYPES), dry_run=False)

            summary = {
                "created": seed_summary.get("created", 0),
                "updated": seed_summary.get("updated", 0),
                "retired": len(retired),
                "retired_items": retired,
            }
            message = (
                f"Upgraded to {target_version}: {summary['created']} added, "
                f"{summary['updated']} refreshed, {summary['retired']} retired."
            )
            cfg = await SystemConfig.get_config()
            cfg.catalog_upgrade = {
                "state": "completed",
                "target_version": target_version,
                "started_at": started,
                "finished_at": _now_iso(),
                "by": user_id,
                "prune": prune,
                "summary": summary,
                "message": message,
            }
            await cfg.save()
            await _notify_admins(
                "catalog_upgrade_complete",
                f"Catalog upgraded to {target_version}",
                message,
            )
            return summary
        except Exception as e:
            logger.exception("Catalog upgrade to %s failed", target_version)
            cfg = await SystemConfig.get_config()
            cfg.catalog_upgrade = {
                "state": "failed",
                "target_version": target_version,
                "started_at": started,
                "finished_at": _now_iso(),
                "by": user_id,
                "prune": prune,
                "message": f"Upgrade to {target_version} failed: {e}",
            }
            await cfg.save()
            await _notify_admins(
                "catalog_upgrade_failed",
                f"Catalog upgrade to {target_version} failed",
                str(e),
            )
            raise

    return _run_async(_run())


@celery.task(bind=True, name="tasks.catalog.remind_unfinished_evaluations")
def remind_unfinished_evaluations_task(self: Task) -> dict[str, int]:
    """Beat: one email to each person whose evaluation or debrief has sat unfinished for three days."""
    return _run_async(_remind_unfinished_evaluations_async())


async def _remind_unfinished_evaluations_async() -> dict[str, int]:
    from app.config import Settings
    from app.database import init_db
    from app.services import catalog_evaluation_service

    settings = Settings()
    await init_db(settings)
    return {"reminded": await catalog_evaluation_service.remind_unfinished(settings)}
