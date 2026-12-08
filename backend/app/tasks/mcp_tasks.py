"""Scheduled re-read of the deployment's MCP servers."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.celery_app import celery
from app.tasks import TRANSIENT_EXCEPTIONS, run_task_async

if TYPE_CHECKING:
    from celery import Task

logger = logging.getLogger(__name__)


@celery.task(
    bind=True,
    name="tasks.mcp.refresh_servers",
    autoretry_for=TRANSIENT_EXCEPTIONS,
    retry_backoff=True,
    max_retries=2,
    default_retry_delay=10,
)
def refresh_mcp_servers_task(self: Task) -> dict:
    """Re-read the MCP index and the enabled servers' tools.

    What chat is offered comes from stored records, which until now were
    only as fresh as the last time an administrator saved or pressed
    "Check servers now". This keeps them current: a server that stopped
    answering is withheld, one that recovered comes back, and a tool that
    lost its read-only mark or a server that started asking for a key is
    dropped. Scheduled via Celery beat (see celery_app.py beat_schedule).
    """
    async def _run() -> dict:
        from app.config import Settings
        from app.database import init_db
        from app.models.system_config import SystemConfig
        from app.services import mcp_health, mcp_registry

        # Indexes are ensured at app startup; skip the per-collection round-trips.
        await init_db(Settings(), skip_indexes=True)
        config_doc = (await SystemConfig.get_config()).model_dump()
        if not mcp_registry.base_url(config_doc):
            return {"ok": True, "servers": 0, "skipped": "no MCP address"}
        # Writes records only. Which servers are switched on is the
        # administrator's setting; nothing here changes it.
        result = await mcp_registry.refresh(config_doc)
        if not result.get("ok"):
            logger.warning("Scheduled MCP refresh could not read the index: %s", result.get("error"))
        # Tell administrators what broke or recovered since they were last told.
        result["alerts"] = await mcp_health.report(config_doc, result)
        return result

    return run_task_async(_run())
