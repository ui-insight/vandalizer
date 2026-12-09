"""A value that changes when what an item does changes, and only then.

A mark ("works for our office"), an evaluation report and a pill all need to
say whether they are about the item as it is now. ``updated_at`` cannot say
that: it also moves when a validation plan is saved, a knowledge base is
shared, or statistics are recounted. These hash what the item is made of.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

PREFIX = "h:"


def _digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, default=str)
    return PREFIX + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


async def content_version(kind: str, obj: Any) -> Optional[str]:
    """The item's content version, or None when it cannot be read.

    ``kind`` is workflow, search_set, skill or knowledge_base. Every value
    starts with ``PREFIX``, so a stored value from before this existed (a
    timestamp) is recognisable and is never compared with one of these.
    """
    try:
        if kind == "workflow":
            from app.services import workflow_service

            data = await workflow_service.get_workflow(str(obj.id))
            return PREFIX + workflow_service.compute_workflow_definition_hash(data) if data is not None else None
        if kind in ("search_set", "skill"):
            items = await obj.get_items()
            return _digest([
                getattr(obj, "title", None),
                [[i.searchphrase, i.title, i.searchtype, i.description, i.is_optional, i.enum_values] for i in items],
                getattr(obj, "extraction_config", None),
            ])
        if kind == "knowledge_base":
            from app.models.knowledge import KnowledgeBaseSource

            # Only sources that are in: one still being fetched, or a page
            # the crawler will drop, is not yet part of what it answers from.
            # A source being refetched is still in (its indexed text is
            # still what the knowledge base answers from).
            sources = await KnowledgeBaseSource.find({"knowledge_base_uuid": obj.uuid, "$or": [
                {"status": "ready"},
                {"status": {"$in": ["pending", "processing"]}, "chunk_count": {"$gt": 0}},
            ]}).to_list()
            return _digest(sorted(str(s.document_uuid or s.url or s.uuid) for s in sources))
    except Exception:
        logger.warning("Could not read the content version of %s %s", kind, getattr(obj, "id", ""))
    return None


def comparable(version: Optional[str]) -> bool:
    return bool(version) and str(version).startswith(PREFIX)
