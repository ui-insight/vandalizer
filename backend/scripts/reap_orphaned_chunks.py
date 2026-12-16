"""One-shot cleanup: delete ChromaDB text chunks whose document is gone.

Deleting a file used to remove the stored file and its ``SmartDocument``
record but leave the document's text chunks in the uploader's ChromaDB
collection (#1292). The same happened when a folder was deleted, when the
retention sweep hard-deleted a document, and when an account was deleted.
Those paths now delete the chunks themselves; this removes the chunks already
left behind.

An orphan is a chunk in a per-user document collection (``user_…``) whose
``document_id`` matches no ``SmartDocument`` record at all. A soft-deleted
document still has its record and is inside its grace period, so its chunks
are kept. Knowledge-base collections (``kb_…``) are never touched, and neither
is a chunk that carries no ``document_id``.

The default is a dry run: it prints, per collection, how many documents and
chunks are orphaned and deletes nothing. Review that before running with
``--apply``. Deleting is not reversible short of restoring a ChromaDB backup.

Two guards against being pointed at the wrong database, where every chunk
would look orphaned: it refuses to delete when the database holds no
documents at all, and when more than half of the documents it found chunks
for have no record (``--force`` overrides the second, after you have checked
the targets it prints).

Run it where the app runs (inside the backend container), so it sees the
same ``CHROMADB_HOST`` and MongoDB settings. Run on the host without them it
opens an empty local store and reports nothing to clean.

Not only a one-off: chunks are also orphaned when a document is deleted
while its ingestion is still running, when its extraction was retried by
someone other than the uploader, or when the vector store was unreachable
during a delete. Re-run it from time to time. Idempotent: a second run finds
nothing left to delete.

Usage:
    uv run python -m scripts.reap_orphaned_chunks                 # dry run
    uv run python -m scripts.reap_orphaned_chunks --user <id>     # one user's collection
    uv run python -m scripts.reap_orphaned_chunks --apply         # delete
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

USER_COLLECTION_PREFIX = "user_"
PAGE_SIZE = 5000
MONGO_BATCH = 1000


@dataclass
class CollectionReport:
    name: str
    documents: int = 0
    chunks: int = 0
    unattributed_chunks: int = 0
    orphans: dict[str, int] = field(default_factory=dict)
    deleted_chunks: int = 0
    failed: dict[str, str] = field(default_factory=dict)

    @property
    def orphan_chunks(self) -> int:
        return sum(self.orphans.values())


def is_user_collection(name: str) -> bool:
    """Per-user document collections only; never a knowledge base's."""
    return name.startswith(USER_COLLECTION_PREFIX)


def count_chunks_by_document(
    collection: Any, page_size: int = PAGE_SIZE
) -> tuple[Counter[str], int]:
    """Chunks per ``document_id`` in a collection, and chunks that have none.

    Paged, so a large collection's metadata is never held all at once.
    """
    per_document: Counter[str] = Counter()
    unattributed = 0
    offset = 0
    while True:
        page = collection.get(include=["metadatas"], limit=page_size, offset=offset)
        ids = page.get("ids") or []
        if not ids:
            break
        metadatas = page.get("metadatas") or [None] * len(ids)
        for meta in metadatas:
            document_id = (meta or {}).get("document_id")
            if isinstance(document_id, str) and document_id:
                per_document[document_id] += 1
            else:
                unattributed += 1
        offset += len(ids)
    return per_document, unattributed


def orphaned(chunk_counts: Counter[str], live_uuids: set[str]) -> dict[str, int]:
    """The documents (with their chunk counts) that have no record left."""
    return {
        document_id: count
        for document_id, count in sorted(chunk_counts.items())
        if document_id not in live_uuids
    }


async def existing_document_uuids(documents: Any, uuids: list[str]) -> set[str]:
    """Which of ``uuids`` still have a ``SmartDocument`` record, in any state."""
    found: set[str] = set()
    for start in range(0, len(uuids), MONGO_BATCH):
        batch = uuids[start:start + MONGO_BATCH]
        cursor = documents.find({"uuid": {"$in": batch}}, {"uuid": 1, "_id": 0})
        async for row in cursor:
            found.add(row["uuid"])
    return found


def _collection_names(client: Any) -> list[str]:
    # Chroma returns Collection objects up to 0.5 and bare names from 0.6.
    return sorted(
        item if isinstance(item, str) else item.name
        for item in client.list_collections()
    )


MAX_ORPHAN_SHARE = 0.5


class TooManyOrphans(SystemExit):
    """Most documents look deleted: far more likely the wrong database."""


async def scan(
    client: Any, documents: Any, *, only_user: str | None = None,
) -> list[tuple[Any, CollectionReport]]:
    """Every per-user collection with what is orphaned in it. Deletes nothing."""
    names = [n for n in _collection_names(client) if is_user_collection(n)]
    if only_user:
        from app.services.document_manager import _user_collection_name

        wanted = _user_collection_name(only_user)
        names = [n for n in names if n == wanted]

    found: list[tuple[Any, CollectionReport]] = []
    for name in names:
        collection = await asyncio.to_thread(client.get_collection, name)
        counts, unattributed = await asyncio.to_thread(count_chunks_by_document, collection)
        live = await existing_document_uuids(documents, list(counts))
        found.append((collection, CollectionReport(
            name=name,
            documents=len(counts),
            chunks=sum(counts.values()) + unattributed,
            unattributed_chunks=unattributed,
            orphans=orphaned(counts, live),
        )))
    return found


async def reap(
    client: Any, documents: Any, *, apply: bool = False,
    only_user: str | None = None, force: bool = False,
) -> list[CollectionReport]:
    """Find orphaned chunks in every per-user collection; delete with ``apply``.

    Everything is scanned before anything is deleted, so the wrong-database
    guards see the whole picture first.
    """
    from app.services.document_manager import delete_chunks_where

    found = await scan(client, documents, only_user=only_user)
    reports = [report for _, report in found]
    if not apply:
        return reports

    if await documents.estimated_document_count() == 0:
        raise SystemExit(
            "Refusing to delete: this database has no documents at all, so every "
            "chunk would count as orphaned. Check MONGO_HOST / MONGO_DB."
        )
    seen = sum(r.documents for r in reports)
    gone = sum(len(r.orphans) for r in reports)
    if seen and gone / seen > MAX_ORPHAN_SHARE and not force:
        raise TooManyOrphans(
            f"Refusing to delete: {gone} of the {seen} documents with chunks have "
            "no record, which usually means this is the wrong database. Check the "
            "targets printed above; if they are right, re-run with --force."
        )

    for collection, report in found:
        for document_id in report.orphans:
            try:
                # Checked again right before deleting: nothing is removed for
                # a document that has a record now.
                if await existing_document_uuids(documents, [document_id]):
                    continue
                report.deleted_chunks += await asyncio.to_thread(
                    delete_chunks_where, collection, {"document_id": document_id},
                )
            except Exception as exc:  # noqa: BLE001 - one bad document must not stop the run
                report.failed[document_id] = f"{type(exc).__name__}: {exc}"
    return reports


def render(reports: list[CollectionReport], *, apply: bool) -> str:
    lines = []
    for r in reports:
        if not r.orphans:
            continue
        action = f"deleted {r.deleted_chunks}" if apply else "would delete"
        lines.append(
            f"{r.name}: {len(r.orphans)} of {r.documents} documents orphaned, "
            f"{r.orphan_chunks} of {r.chunks} chunks ({action})"
        )
    total_docs = sum(len(r.orphans) for r in reports)
    total_chunks = sum(r.orphan_chunks for r in reports)
    affected = sum(1 for r in reports if r.orphans)
    verb = "Deleted" if apply else "Dry run: would delete"
    done = sum(r.deleted_chunks for r in reports) if apply else total_chunks
    lines.append(
        f"\n{verb} {done} chunk(s) of {total_docs} deleted document(s) in "
        f"{affected} of {len(reports)} user collection(s)."
    )
    failed = {doc: why for r in reports for doc, why in r.failed.items()}
    if failed:
        lines.append(f"{len(failed)} document(s) could not be cleaned; re-run to retry:")
        lines.extend(f"  {doc}: {why}" for doc, why in sorted(failed.items()))
    unattributed = sum(r.unattributed_chunks for r in reports)
    if unattributed:
        lines.append(
            f"{unattributed} chunk(s) carry no document_id and were left alone."
        )
    if not apply and total_chunks:
        lines.append("Nothing was deleted. Re-run with --apply to delete.")
    return "\n".join(lines)


def describe_targets(settings: Any, document_count: int) -> str:
    chroma = (settings.chromadb_host or "").strip() or f"local store at {settings.chromadb_persist_dir}"
    return (
        f"ChromaDB: {chroma}\n"
        f"MongoDB database: {settings.mongo_db} ({document_count} document records)"
    )


async def _main(apply: bool, only_user: str | None, force: bool) -> list[CollectionReport]:
    from motor.motor_asyncio import AsyncIOMotorClient

    from app.config import Settings
    from app.services.document_manager import _user_collection_name, get_chroma_client

    settings = Settings()
    mongo: AsyncIOMotorClient = AsyncIOMotorClient(settings.mongo_host)
    documents = mongo[settings.mongo_db]["smart_document"]
    client = get_chroma_client(settings.chromadb_persist_dir)
    print(describe_targets(settings, await documents.estimated_document_count()))
    if only_user and _user_collection_name(only_user) not in _collection_names(client):
        print(f"No document collection exists for user id {only_user!r}.")
    return await reap(client, documents, apply=apply, only_user=only_user, force=force)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Delete ChromaDB chunks whose document no longer exists.",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="delete the orphaned chunks (default: report only)",
    )
    parser.add_argument("--user", help="limit to one user's collection (their user id)")
    parser.add_argument(
        "--force", action="store_true",
        help="with --apply: delete even when most documents look orphaned",
    )
    args = parser.parse_args()

    reports = asyncio.run(_main(args.apply, args.user, args.force))
    print(render(reports, apply=args.apply))
    return 1 if any(r.failed for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
