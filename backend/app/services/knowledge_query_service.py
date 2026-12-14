"""Ask a knowledge base a question, with context, through the management API.

Submit-then-check: :func:`submit_kb_query` authorizes and records the query
and queues the worker (``tasks.knowledge_query_tasks``); the caller reads the
result back with :func:`get_kb_query`. The context, text or JSON sent inline
or documents named by uuid, is the material the question is about; retrieval
runs on the question itself.
"""

from __future__ import annotations

import uuid as uuid_mod

from app.celery_app import celery_app
from app.models.knowledge_query import KnowledgeQuery
from app.models.user import User
from app.services.access_control import (
    get_authorized_document,
    get_authorized_knowledge_base,
    get_team_access_context,
)
from app.services.config_service import get_user_model_name
from app.services.workflow_inputs import normalize_inline_inputs

MAX_QUESTION_CHARS = 4000
MAX_K = 20


class KBQueryNotFound(LookupError):
    """The knowledge base or a context document is missing or not visible."""


class KBQueryRejected(ValueError):
    """The request cannot be answered as sent (empty question, bad k, ...)."""


def check_query_request(question: str | None, k: int) -> str:
    """The stripped question, or KBQueryRejected for one that cannot be asked."""
    question = (question or "").strip()
    if not question:
        raise KBQueryRejected("The question is empty.")
    if len(question) > MAX_QUESTION_CHARS:
        raise KBQueryRejected(
            f"The question is too long ({len(question):,} characters, at most "
            f"{MAX_QUESTION_CHARS:,}). Send long material as context instead."
        )
    if not 1 <= k <= MAX_K:
        raise KBQueryRejected(f"k must be between 1 and {MAX_K}.")
    return question


async def submit_kb_query(
    kb_uuid: str,
    user: User,
    *,
    question: str,
    inline_inputs: list[dict] | None = None,
    document_uuids: list[str] | None = None,
    model: str | None = None,
    k: int = 8,
    api_key_id: str | None = None,
    await_document_uuids: list[str] | None = None,
) -> KnowledgeQuery:
    """Validate, record and queue one query. Raises InlineInputError,
    KBQueryRejected or KBQueryNotFound for a request that cannot run.

    Context documents in ``await_document_uuids`` were just uploaded with the
    request (services/mgmt_uploads.py): the query waits, with status
    "waiting_for_documents", until their text is read."""
    question = check_query_request(question, k)

    kb = await get_authorized_knowledge_base(kb_uuid, user)
    if not kb:
        raise KBQueryNotFound("Knowledge base not found")
    if kb.status == "empty":
        raise KBQueryRejected("This knowledge base has no content to search yet.")

    inline = normalize_inline_inputs(inline_inputs)

    authorized_docs: list[str] = []
    if document_uuids:
        team_access = await get_team_access_context(user)
        for doc_uuid in document_uuids:
            # Same rule as a workflow run's documents (workflow_service.run_workflow).
            doc = await get_authorized_document(
                doc_uuid, user, team_access=team_access, allow_admin=True,
            )
            if not doc:
                raise KBQueryNotFound(f"Document not found: {doc_uuid}")
            authorized_docs.append(doc.uuid)

    celery_task_id = str(uuid_mod.uuid4())
    awaited = [u for u in authorized_docs if u in set(await_document_uuids or ())]
    query = KnowledgeQuery(
        kb_uuid=kb.uuid,
        user_id=user.user_id,
        api_key_id=api_key_id,
        question=question,
        inline_inputs=inline,
        document_uuids=authorized_docs,
        model=model or await get_user_model_name(user.user_id),
        k=k,
        celery_task_id=celery_task_id,
        status="waiting_for_documents" if awaited else "queued",
    )
    await query.insert()

    if awaited:
        from app.services.mgmt_uploads import dispatch_after_extraction

        dispatch_after_extraction(
            kind="kb_query",
            record_id=query.uuid,
            document_uuids=awaited,
            task_name="tasks.kb.answer_query",
            task_kwargs={"query_uuid": query.uuid},
            task_id=celery_task_id,
            queue="workflows",
        )
        return query

    celery_app.send_task(
        "tasks.kb.answer_query",
        kwargs={"query_uuid": query.uuid},
        queue="workflows",
        task_id=celery_task_id,
    )
    return query


async def get_kb_query(query_uuid: str, user: User) -> KnowledgeQuery | None:
    """A query the user submitted; None for anyone else's, as for a missing one."""
    query = await KnowledgeQuery.find_one(KnowledgeQuery.uuid == query_uuid)
    if not query or query.user_id != user.user_id:
        return None
    return query
