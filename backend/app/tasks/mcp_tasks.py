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
        from app.services import mcp_health

        # Indexes are ensured at app startup; skip the per-collection round-trips.
        await init_db(Settings(), skip_indexes=True)
        return await mcp_health.scheduled_check()

    return run_task_async(_run())
