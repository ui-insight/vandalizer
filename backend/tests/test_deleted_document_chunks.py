"""Deleting a document deletes its text chunks from ChromaDB (#1292).

A deleted file's record and stored file were removed but its chunks, which
hold the document's full text, stayed in the uploader's vector collection.
These run against a real on-disk Chroma store with a stub embedding function.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import document_manager
from app.services.document_manager import (
    DocumentManager,
    _user_collection_name,
    purge_chunks_for_documents,
)
from scripts import reap_orphaned_chunks as reaper


class _StubEmbedding:
    def __call__(self, input):  # noqa: A002 - Chroma's required parameter name
        return [[0.1, 0.2, 0.3] for _ in input]


@pytest.fixture
def dm(tmp_path, monkeypatch):
    monkeypatch.delenv("CHROMADB_HOST", raising=False)
    manager = DocumentManager(
        persist_directory=str(tmp_path / "chroma"), embedding_function=_StubEmbedding(),
    )
    monkeypatch.setattr(document_manager, "get_document_manager", lambda: manager)
    return manager


def _seed(dm: DocumentManager, collection_name: str, document_id: str | None, chunks: int = 3):
    collection = dm.client.get_or_create_collection(
        name=collection_name, embedding_function=dm.embedding_function,
    )
    tag = document_id or "none"
    collection.add(
        ids=[f"{tag}_chunk_{i}" for i in range(chunks)],
        documents=[f"text of {tag} part {i}" for i in range(chunks)],
        embeddings=[[0.1, 0.2, 0.3]] * chunks,
        metadatas=[
            ({"document_id": document_id, "chunk_index": i} if document_id else {"chunk_index": i})
            for i in range(chunks)
        ],
    )
    return collection


def _doc_ids(dm: DocumentManager, collection_name: str) -> set[str]:
    collection = dm.client.get_collection(collection_name, embedding_function=dm.embedding_function)
    return {
        (m or {}).get("document_id", "<none>")
        for m in collection.get(include=["metadatas"])["metadatas"]
    }


def _names(dm: DocumentManager) -> set[str]:
    return set(reaper._collection_names(dm.client))


class TestPurgeDocumentChunks:
    def test_removes_only_that_documents_chunks(self, dm):
        name = _user_collection_name("alice@example.edu")
        _seed(dm, name, "doc-gone")
        _seed(dm, name, "doc-kept")

        dm.purge_document_chunks("doc-gone", ["alice@example.edu"])

        assert _doc_ids(dm, name) == {"doc-kept"}

    def test_covers_every_named_user_and_skips_blanks(self, dm):
        uploader = _user_collection_name("uploader")
        deleter = _user_collection_name("deleter")
        bystander = _user_collection_name("bystander")
        for name in (uploader, deleter, bystander):
            _seed(dm, name, "doc-gone")

        dm.purge_document_chunks("doc-gone", ["uploader", None, "", "deleter", "uploader"])

        assert _doc_ids(dm, uploader) == set()
        assert _doc_ids(dm, deleter) == set()
        assert _doc_ids(dm, bystander) == {"doc-gone"}

    def test_a_user_with_no_collection_is_not_given_one(self, dm):
        dm.purge_document_chunks("doc-gone", ["never-uploaded"])
        assert _names(dm) == set()

    def test_an_outage_is_not_mistaken_for_a_missing_collection(self, dm):
        dm.client = MagicMock()
        dm.client.get_collection.side_effect = RuntimeError("connection refused")
        with pytest.raises(RuntimeError):
            dm.purge_document_chunks("doc-gone", ["alice"])


class TestDeleteUserCollection:
    def test_drops_the_real_collection(self, dm):
        _seed(dm, _user_collection_name("alice@example.edu"), "doc-1")
        _seed(dm, _user_collection_name("bob"), "doc-2")

        assert dm.delete_user_collection("alice@example.edu") is True

        assert _names(dm) == {_user_collection_name("bob")}

    def test_missing_collection_is_false_not_an_error(self, dm):
        assert dm.delete_user_collection("nobody") is False


class TestPurgeChunksForDocuments:
    @pytest.mark.asyncio
    async def test_deletes_through_the_shared_manager(self, dm):
        name = _user_collection_name("alice")
        _seed(dm, name, "doc-a")
        _seed(dm, name, "doc-b")
        _seed(dm, name, "doc-kept")

        await purge_chunks_for_documents([("doc-a", ("alice",)), ("doc-b", ("alice", None))])

        assert _doc_ids(dm, name) == {"doc-kept"}

    @pytest.mark.asyncio
    async def test_a_chroma_failure_never_reaches_the_caller(self, dm, monkeypatch):
        name = _user_collection_name("alice")
        _seed(dm, name, "doc-b")
        real = dm.purge_document_chunks

        def flaky(document_id, users):
            if document_id == "doc-a":
                raise RuntimeError("chroma down")
            return real(document_id, users)

        monkeypatch.setattr(dm, "purge_document_chunks", flaky)

        await purge_chunks_for_documents([("doc-a", ("alice",)), ("doc-b", ("alice",))])

        # The failure is logged, and the next document is still handled.
        assert _doc_ids(dm, name) == set()

    @pytest.mark.asyncio
    async def test_an_unavailable_store_never_reaches_the_caller(self, monkeypatch):
        def boom():
            raise RuntimeError("no chroma")

        monkeypatch.setattr(document_manager, "get_document_manager", boom)
        await purge_chunks_for_documents([("doc-a", ("alice",))])

    @pytest.mark.asyncio
    async def test_nothing_to_do_does_not_open_the_store(self, monkeypatch):
        opened = MagicMock()
        monkeypatch.setattr(document_manager, "get_document_manager", opened)
        await purge_chunks_for_documents([])
        await purge_chunks_for_documents([("", ("alice",))])
        opened.assert_not_called()


class TestDeleteDocument:
    """``file_service.delete_document``, the path behind DELETE /api/files/{uuid}."""

    def _doc(self, user_id="uploader"):
        doc = MagicMock()
        doc.uuid = "doc-gone"
        doc.user_id = user_id
        doc.title = "Budget.pdf"
        doc.team_id = "team-1"
        doc.folder = "folder-1"
        doc.downloadpath = None
        doc.path = None
        doc.previous_version_uuid = None
        doc.superseded_by = None
        doc.delete = AsyncMock()
        return doc

    async def _delete(self, doc, deleter_id):
        from app.services import file_service

        user = MagicMock(user_id=deleter_id)
        with patch.object(file_service.access_control, "get_authorized_document",
                          AsyncMock(return_value=doc)), \
             patch("app.services.extraction_snapshots.discard", new_callable=AsyncMock), \
             patch.object(file_service.audit_service, "log_event", new_callable=AsyncMock):
            return await file_service.delete_document("doc-gone", MagicMock(), user=user)

    @pytest.mark.asyncio
    async def test_chunks_are_deleted_with_the_document(self, dm):
        name = _user_collection_name("uploader")
        _seed(dm, name, "doc-gone")
        _seed(dm, name, "doc-kept")

        assert await self._delete(self._doc(), "uploader") is True

        assert _doc_ids(dm, name) == {"doc-kept"}

    @pytest.mark.asyncio
    async def test_team_document_deleted_by_someone_else(self, dm):
        """Chunks sit in the uploader's collection, not the deleter's."""
        uploader = _user_collection_name("uploader")
        admin = _user_collection_name("team-admin")
        _seed(dm, uploader, "doc-gone")
        _seed(dm, admin, "doc-gone")  # chat indexed it for the admin too
        _seed(dm, admin, "admins-own")

        assert await self._delete(self._doc(), "team-admin") is True

        assert _doc_ids(dm, uploader) == set()
        assert _doc_ids(dm, admin) == {"admins-own"}

    @pytest.mark.asyncio
    async def test_a_chroma_outage_does_not_fail_the_delete(self, monkeypatch):
        def boom():
            raise RuntimeError("no chroma")

        monkeypatch.setattr(document_manager, "get_document_manager", boom)
        doc = self._doc()

        assert await self._delete(doc, "uploader") is True
        doc.delete.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_nothing_is_purged_when_the_record_delete_fails(self, dm):
        name = _user_collection_name("uploader")
        _seed(dm, name, "doc-gone")
        doc = self._doc()
        doc.delete = AsyncMock(side_effect=RuntimeError("mongo down"))

        with pytest.raises(RuntimeError):
            await self._delete(doc, "uploader")

        assert _doc_ids(dm, name) == {"doc-gone"}


class TestAccountDeletionDropsTheRealCollection:
    def test_the_old_hand_built_name_never_matched(self):
        assert _user_collection_name("alice@example.edu") != "user_alice@example.edu_docs"


# ---------------------------------------------------------------------------
# The one-off reaper for chunks already orphaned
# ---------------------------------------------------------------------------


class _FakeDocuments:
    """The slice of a Motor collection the reaper uses."""

    def __init__(self, uuids):
        self.uuids = set(uuids)
        self.queries = 0

    def find(self, query, projection):
        assert projection == {"uuid": 1, "_id": 0}
        self.queries += 1
        wanted = [u for u in query["uuid"]["$in"] if u in self.uuids]

        async def rows():
            for u in wanted:
                yield {"uuid": u}

        return rows()

    async def estimated_document_count(self):
        return len(self.uuids)


class TestReaper:
    def _seed_store(self, dm):
        alice = _user_collection_name("alice")
        bob = _user_collection_name("bob")
        _seed(dm, alice, "alice-live", chunks=2)
        _seed(dm, alice, "alice-deleted", chunks=4)
        _seed(dm, alice, "alice-soft-deleted", chunks=1)
        _seed(dm, alice, None, chunks=2)  # no document_id: never touched
        _seed(dm, bob, "bob-live", chunks=3)
        _seed(dm, "kb_abc123", "alice-deleted", chunks=5)  # a KB: never touched
        # A soft-deleted document still has a record.
        return alice, bob, _FakeDocuments({"alice-live", "alice-soft-deleted", "bob-live"})

    @pytest.mark.asyncio
    async def test_dry_run_reports_and_deletes_nothing(self, dm):
        alice, bob, documents = self._seed_store(dm)

        reports = await reaper.reap(dm.client, documents)

        by_name = {r.name: r for r in reports}
        assert set(by_name) == {alice, bob}  # the KB collection is not scanned
        assert by_name[alice].orphans == {"alice-deleted": 4}
        assert by_name[alice].documents == 3
        assert by_name[alice].chunks == 9
        assert by_name[alice].unattributed_chunks == 2
        assert by_name[alice].deleted_chunks == 0
        assert by_name[bob].orphans == {}
        assert _doc_ids(dm, alice) == {
            "alice-live", "alice-deleted", "alice-soft-deleted", "<none>",
        }
        text = reaper.render(reports, apply=False)
        assert "Dry run: would delete 4 chunk(s) of 1 deleted document(s)" in text
        assert "Nothing was deleted" in text

    @pytest.mark.asyncio
    async def test_apply_removes_only_orphans(self, dm):
        alice, bob, documents = self._seed_store(dm)

        reports = await reaper.reap(dm.client, documents, apply=True)

        assert _doc_ids(dm, alice) == {"alice-live", "alice-soft-deleted", "<none>"}
        assert _doc_ids(dm, bob) == {"bob-live"}
        assert _doc_ids(dm, "kb_abc123") == {"alice-deleted"}
        assert sum(r.deleted_chunks for r in reports) == 4
        assert "Deleted 4 chunk(s)" in reaper.render(reports, apply=True)

        # Idempotent: nothing is left for a second run.
        again = await reaper.reap(dm.client, documents, apply=True)
        assert all(not r.orphans for r in again)

    @pytest.mark.asyncio
    async def test_user_filter_limits_the_run_to_that_collection(self, dm):
        alice, bob, documents = self._seed_store(dm)
        _seed(dm, bob, "bob-deleted", chunks=2)

        reports = await reaper.reap(dm.client, documents, apply=True, only_user="bob")

        assert [r.name for r in reports] == [bob]
        assert _doc_ids(dm, bob) == {"bob-live"}
        assert "alice-deleted" in _doc_ids(dm, alice)

    @pytest.mark.asyncio
    async def test_refuses_to_delete_against_an_empty_database(self, dm):
        alice, _bob, _ = self._seed_store(dm)

        with pytest.raises(SystemExit, match="no documents at all"):
            await reaper.reap(dm.client, _FakeDocuments(set()), apply=True)

        assert "alice-live" in _doc_ids(dm, alice)

    @pytest.mark.asyncio
    async def test_a_document_recreated_before_the_delete_is_spared(self, dm):
        alice, _bob, documents = self._seed_store(dm)
        real_find = documents.find

        def find(query, projection):
            # The record appears after the scan, before the delete.
            if documents.queries >= 1:
                documents.uuids.add("alice-deleted")
            return real_find(query, projection)

        documents.find = find

        reports = await reaper.reap(dm.client, documents, apply=True, only_user="alice")

        assert "alice-deleted" in _doc_ids(dm, alice)
        assert reports[0].deleted_chunks == 0

    def test_paging_counts_every_chunk(self, dm):
        name = _user_collection_name("carol")
        collection = _seed(dm, name, "doc-1", chunks=7)
        _seed(dm, name, "doc-2", chunks=5)

        counts, unattributed = reaper.count_chunks_by_document(collection, page_size=4)

        assert dict(counts) == {"doc-1": 7, "doc-2": 5}
        assert unattributed == 0

    def test_only_user_collections_qualify(self):
        assert reaper.is_user_collection("user_alice_0123456789")
        assert not reaper.is_user_collection("kb_abc123")
        assert not reaper.is_user_collection("documents")
