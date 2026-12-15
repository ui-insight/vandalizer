"""KnowledgeQuery - one question asked of a knowledge base through the API.

Submit-then-check: the management API creates the record and queues the
work; the caller polls it by ``uuid``. The record keeps what was asked (the
question and any context the caller sent) beside what came back (the cited
answer and the passages it was drawn from), so a query can be audited later
the way a workflow run can.
"""

from __future__ import annotations

import datetime
from typing import Literal, Optional
from uuid import uuid4

from beanie import Document
from pydantic import Field

# "waiting_for_documents": files sent with the query are still being read
# (services/mgmt_uploads.py); it moves to "queued" once they are.
KnowledgeQueryStatus = Literal["waiting_for_documents", "queued", "running", "completed", "failed"]


class KnowledgeQuery(Document):
    uuid: str = Field(default_factory=lambda: uuid4().hex)
    kb_uuid: str
    user_id: str
    # The API key that submitted it; reads are limited to the submitter.
    api_key_id: Optional[str] = None

    question: str
    # Context for the question: inline text/JSON in the stored form of
    # services/workflow_inputs.py, and documents already in Vandalizer.
    inline_inputs: list[dict] = []
    document_uuids: list[str] = []
    model: Optional[str] = None
    k: int = 8

    status: KnowledgeQueryStatus = "queued"
    answer: Optional[str] = None
    # One entry per retrieved passage, in the order the answer cites them
    # ([1], [2], ...): the citation fields plus the passage's full text.
    passages: list[dict] = []
    error: Optional[str] = None

    created_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(tz=datetime.timezone.utc)
    )
    completed_at: Optional[datetime.datetime] = None
    celery_task_id: Optional[str] = None
    # When a worker first picked the query up, and (for queries with files
    # sent through the management API) the waiter's dispatch claim
    # ({token, claimed_at, sent_at}; tasks/mgmt_upload_tasks.py).
    started_at: Optional[datetime.datetime] = None
    # When a worker last picked it up (every pickup, retries included): what
    # the stale-query reaper judges a picked-up query by.
    picked_up_at: Optional[datetime.datetime] = None
    upload_dispatch: Optional[dict] = None
    # Worker passes that hit a transient error (bounded in the task).
    attempts: int = 0

    class Settings:
        name = "knowledge_query"
        indexes = ["uuid", "user_id"]
