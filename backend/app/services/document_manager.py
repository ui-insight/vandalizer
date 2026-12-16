"""Document Manager  - ChromaDB-backed document ingestion and semantic search for RAG."""

import asyncio
import hashlib
import logging
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from collections.abc import Iterable
from typing import Any, Optional

import chromadb
from chromadb.config import Settings as ChromaSettings

from app.services.page_locator import span_meta, with_marker_provenance

logger = logging.getLogger(__name__)

# Process-wide singletons. ChromaDB's default (ONNX MiniLM) does a stateful,
# file-descriptor-heavy tarball extraction on first use; constructing a fresh
# instance per task can exhaust fds (EMFILE on `onnx.tar.gz`) because Chroma's
# `_download_model_if_not_exists` re-extracts whenever the extracted folder
# isn't complete. Caching one instance per worker process ensures the model is
# initialized exactly once.
_EF_LOCK = threading.Lock()
_DEFAULT_EF: Any = None
_DM_LOCK = threading.Lock()
_SHARED_DM: "DocumentManager | None" = None


_EMBED_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_EMBED_CELL_END_RE = re.compile(r"</t[dh]\s*>", re.IGNORECASE)
_EMBED_ROW_END_RE = re.compile(r"</tr\s*>|<br\s*/?>", re.IGNORECASE)
# Only known formatting tags, never prose such as "< $5,000 and a >" or "x<y and y>z".
_EMBED_TAG_RE = re.compile(
    r"</?(?:table|thead|tbody|tfoot|tr|td|th|caption|colgroup|col|br|p|div|span|b|strong|"
    r"i|em|u|s|sub|sup|small|mark|del|ins|code|pre|ul|ol|li|h[1-6]|a|img)\b[^<>]*>",
    re.IGNORECASE,
)


def embedding_text(text: str) -> str:
    """The words of a chunk, without markup, for the embedder to read.

    Stored chunks keep their HTML (tables as ``<table>``) because the LLM
    reads the structure. The embedder only needs the words, and the default
    model reads just its first ~256 tokens — tags spent half of that on a
    table, so most of its rows never reached the vector. Cells become
    ``a | b``, rows and ``<br>`` become line breaks, comments are dropped.
    """
    if "<" not in text:
        return text
    import html as _html

    t = _EMBED_COMMENT_RE.sub(" ", text)
    t = _EMBED_CELL_END_RE.sub(" | ", t)
    t = _EMBED_ROW_END_RE.sub("\n", t)
    t = _html.unescape(_EMBED_TAG_RE.sub(" ", t))
    return "\n".join(" ".join(line.split()) for line in t.splitlines() if line.strip())


def _markup_stripping(inner: Any) -> Any:
    """Wrap an embedding function so documents and queries are embedded as
    :func:`embedding_text`. Stored documents are unchanged."""
    from chromadb.api.types import Documents, EmbeddingFunction, Embeddings

    class MarkupStrippingEmbeddingFunction(EmbeddingFunction[Documents]):
        def __init__(self, wrapped: Any) -> None:
            self._wrapped = wrapped

        def __call__(self, input: Documents) -> Embeddings:
            return self._wrapped([embedding_text(d) for d in input])

    return MarkupStrippingEmbeddingFunction(inner)


def get_default_embedding_function() -> Any:
    """Return a process-wide cached ChromaDB default embedding function.

    Lazily initialized on first call (inside the Celery worker process, after
    fork) so model download/extraction happens once per process. Markup is
    stripped before embedding (see :func:`embedding_text`); the model and
    vector size are unchanged, so existing collections stay compatible.
    """
    global _DEFAULT_EF
    if _DEFAULT_EF is None:
        with _EF_LOCK:
            if _DEFAULT_EF is None:
                from chromadb.utils import embedding_functions
                _DEFAULT_EF = _markup_stripping(embedding_functions.DefaultEmbeddingFunction())
    return _DEFAULT_EF


def get_document_manager() -> "DocumentManager":
    """Return a process-wide cached DocumentManager.

    Reusing one DocumentManager (and therefore one PersistentClient + one
    embedding function instance) across tasks prevents fd leaks and repeated
    ONNX model initialization.
    """
    global _SHARED_DM
    if _SHARED_DM is None:
        with _DM_LOCK:
            if _SHARED_DM is None:
                _SHARED_DM = DocumentManager()
    return _SHARED_DM


def _is_already_exists(exc: BaseException) -> bool:
    """A collection create that lost a race with another writer."""
    try:
        from chromadb.errors import UniqueConstraintError

        if isinstance(exc, UniqueConstraintError):
            return True
    except ImportError:  # pragma: no cover — older/newer chromadb layouts
        pass
    text = f"{type(exc).__name__}: {exc}"
    return "UniqueConstraintError" in text or "already exists" in text


def _is_missing_collection_error(exc: BaseException) -> bool:
    """Only Chroma's collection-absence outcome, never an outage or bad route."""
    text = str(exc).lower()
    return "does not exist" in text or "unknown collection" in text


def get_chroma_client(persist_directory: str | None = None) -> chromadb.ClientAPI:
    """Create a ChromaDB client — HttpClient if CHROMADB_HOST is set, else PersistentClient.

    PersistentClient is not process-safe for concurrent writers. Any deployment
    with more than one writer (multi-worker uvicorn + Celery) must set
    CHROMADB_HOST and run the Chroma server container.
    """
    from app.config import Settings

    settings = Settings()
    host = (settings.chromadb_host or "").strip()
    if host:
        hostname, _, port_str = host.partition(":")
        port = int(port_str) if port_str else 8000
        return chromadb.HttpClient(
            host=hostname,
            port=port,
            settings=ChromaSettings(anonymized_telemetry=False),
        )

    if persist_directory is None:
        persist_directory = settings.chromadb_persist_dir
    Path(persist_directory).mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(
        path=persist_directory,
        settings=ChromaSettings(anonymized_telemetry=False, is_persistent=True),
    )


#: Characters per chunk and overlap between neighbours, for every collection.
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200


def count_chunks(text: str) -> int:
    """How many chunks ``text`` would be indexed as — the same split
    ``DocumentManager.add_to_kb`` makes, without a Chroma client."""
    return len(_split_text_with_offsets(text, CHUNK_SIZE, CHUNK_OVERLAP))


def _split_text(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    """Split text into overlapping chunks without external dependencies."""
    return [c for c, _ in _split_text_with_offsets(text, chunk_size, chunk_overlap)]


_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|[\s\-:|]+\|\s*$")
# Don't decorate continuation chunks with headers longer than this — a huge
# header would crowd out the chunk's own content in the embedding.
_TABLE_HEADER_MAX_CHARS = 300


def _find_table_spans(text: str) -> list[tuple[int, int, str]]:
    """Locate markdown pipe tables (runs of ≥2 consecutive ``| … |`` lines).

    Returns ``(start_offset, end_offset, header_text)`` per table, where
    ``header_text`` is the first row plus the ``|---|`` separator row when one
    follows (MarkItDown .docx tables have one; the xlsx serializer's sheets
    don't). Used by the splitter to avoid breaking mid-table and to repeat the
    header on continuation chunks so numbers keep their column context.
    """
    spans: list[tuple[int, int, str]] = []
    rows: list[tuple[int, str]] = []
    pos = 0

    def _close() -> None:
        if len(rows) < 2:
            return
        header = rows[0][1]
        if _TABLE_SEPARATOR_RE.match(rows[1][1]):
            header = f"{header}\n{rows[1][1]}"
        spans.append((rows[0][0], rows[-1][0] + len(rows[-1][1]), header))

    for line in text.split("\n"):
        if _TABLE_ROW_RE.match(line):
            rows.append((pos, line))
        else:
            _close()
            rows = []
        pos += len(line) + 1
    _close()
    return spans


#: An HTML table may grow its chunk to this many characters rather than be
#: split. Past it (a whole ledger), the table is split at row boundaries with
#: its header repeated on every piece, and a warning is logged.
HTML_TABLE_MAX_CHARS = 40_000
# The header carried onto each piece of an oversized table: its opening tag
# plus <thead> (or first row), capped so it can't crowd out the rows.
_HTML_TABLE_HEADER_MAX_CHARS = 2_000
_HTML_TABLE_TAG_RE = re.compile(r"<(/?)table\b[^>]*>", re.IGNORECASE)
_HTML_THEAD_RE = re.compile(r"<thead\b[^>]*>.*?</thead\s*>", re.IGNORECASE | re.DOTALL)
_HTML_TR_RE = re.compile(r"<tr\b[^>]*>.*?</tr\s*>", re.IGNORECASE | re.DOTALL)


def _find_html_table_spans(text: str) -> list[tuple[int, int, str]]:
    """Locate top-level ``<table>…</table>`` blocks (nesting-aware).

    OCR output keeps tables as HTML — merged cells survive there and not in
    pipe tables — and writes each one on a single line, so the line-based
    pipe-table logic never sees it and the size-based split cut tables
    mid-cell. Returns ``(start, end, header_html)`` per table; the header is
    the opening tag plus ``<thead>`` (or the first row), used only when an
    oversized table has to be split. An unclosed table is not a span.
    """
    spans: list[tuple[int, int, str]] = []
    depth = 0
    start = 0
    for m in _HTML_TABLE_TAG_RE.finditer(text):
        if not m.group(1):
            if depth == 0:
                start = m.start()
            depth += 1
        elif depth:
            depth -= 1
            if depth == 0:
                table = text[start:m.end()]
                opening = table[: table.index(">") + 1]
                head = _HTML_THEAD_RE.search(table) or _HTML_TR_RE.search(table)
                header = opening + (head.group(0) if head else "")
                if len(header) > _HTML_TABLE_HEADER_MAX_CHARS:
                    header = opening
                spans.append((start, m.end(), header))
    return spans


def _split_text_with_offsets(
    text: str, chunk_size: int, chunk_overlap: int,
) -> list[tuple[str, int]]:
    """Same as _split_text but also returns each chunk's start offset in the
    normalized source text. The offset lets callers map a chunk back to its
    location (page number, sheet name, etc.) when source markers are known.

    Markdown pipe tables get special treatment: the splitter prefers breaking
    before a table (or at a row boundary inside one) instead of mid-row, and a
    chunk that starts inside a table is prefixed with that table's header rows
    so its numbers keep their column labels. The header prefix is decoration
    only — the returned offset still points at the chunk's original position,
    so page/sheet marker mapping is unaffected.

    HTML tables (OCR output) are never split: a chunk boundary is never
    placed inside ``<table>…</table>``. A window that ends inside one either
    breaks before the table (when it starts late in the window) or grows to
    the table's end, up to ``HTML_TABLE_MAX_CHARS``. Only a table longer than
    that is split, at ``</tr>`` boundaries, each piece re-wrapped with the
    table's opening tag and header so it stays a valid, labelled table.
    """
    normalized = text.strip()
    if not normalized:
        return []

    table_spans = _find_table_spans(normalized) if "|" in normalized else []

    def _span_containing(pos: int) -> tuple[int, int, str] | None:
        for span in table_spans:
            if span[0] < pos < span[1]:
                return span
        return None

    html_spans = _find_html_table_spans(normalized) if "<table" in normalized.lower() else []
    lowered = normalized.lower() if html_spans else ""

    def _html_span_containing(pos: int) -> tuple[int, int, str] | None:
        for span in html_spans:
            if span[0] < pos < span[1]:
                return span
        return None

    chunks: list[tuple[str, int]] = []
    start = 0
    step = max(1, chunk_size - chunk_overlap)
    text_length = len(normalized)

    while start < text_length:
        end = min(text_length, start + chunk_size)
        hspan = _html_span_containing(end) if end < text_length else None
        if hspan is not None:
            if hspan[0] > start + chunk_size // 2:
                # The table starts late in the window: end the chunk before
                # it so the next chunk starts with the whole table.
                end = hspan[0]
            elif hspan[1] - start <= HTML_TABLE_MAX_CHARS:
                # Grow the chunk to the end of the table.
                end = hspan[1]
            else:
                limit = start + HTML_TABLE_MAX_CHARS
                row_end = lowered.rfind("</tr>", max(start, hspan[0]), limit)
                end = row_end + len("</tr>") if row_end > start else limit
                logger.warning(
                    "HTML table of %d chars exceeds %d — splitting it at row "
                    "boundaries with the header repeated",
                    hspan[1] - hspan[0], HTML_TABLE_MAX_CHARS,
                )
        elif end < text_length:
            span = _span_containing(end)
            if span is not None and span[0] > start + chunk_size // 2:
                # The window ends mid-table and the table starts late enough in
                # the window: break before the table instead of through it.
                end = span[0]
            elif span is not None:
                # Mid-table with no room to break before it (table longer than
                # the window): break at a row boundary, never mid-row.
                row_break = normalized.rfind("\n", start + chunk_size // 2, end)
                if row_break > start:
                    end = row_break
            else:
                preferred_break = normalized.rfind("\n\n", start + chunk_size // 2, end)
                if preferred_break == -1:
                    preferred_break = normalized.rfind(" ", start + chunk_size // 2, end)
                if preferred_break > start:
                    end = preferred_break

        # Track where the *stripped* chunk actually starts in the source so
        # marker lookup matches a meaningful position.
        chunk_raw = normalized[start:end]
        chunk = chunk_raw.strip()
        if chunk:
            leading = len(chunk_raw) - len(chunk_raw.lstrip())
            offset = start + leading
            span = _span_containing(offset)
            if (
                span is not None
                and offset > span[0]
                and 0 < len(span[2]) <= _TABLE_HEADER_MAX_CHARS
                and not chunk.startswith(span[2])
            ):
                chunk = f"{span[2]}\n{chunk}"
            # A piece of an oversized HTML table: re-wrap it so every piece
            # is a complete table carrying the header row.
            hs = _html_span_containing(offset)
            if hs is not None and offset > hs[0]:
                chunk = hs[2] + chunk
            if _html_span_containing(end) is not None:
                chunk += "</table>"
            chunks.append((chunk, offset))

        if end >= text_length:
            break

        # Never jump past ``end``: when the break above pulled ``end`` back
        # (e.g. to a table start), ``start + step`` can overshoot it and the
        # skipped region would never be emitted into any chunk — table rows
        # were silently dropped from ingestion.
        next_start = min(max(start + step, end - chunk_overlap), end)
        if next_start <= start:
            next_start = end
        # The overlap never restarts inside an HTML table: the table was
        # emitted whole (or, oversized, up to a row boundary at ``end``).
        if _html_span_containing(next_start) is not None:
            next_start = end
        # Don't let the overlap restart mid-row: snap to the start of the row
        # (or the next row when snapping back would stall the loop).
        span = _span_containing(next_start)
        if span is not None:
            row_start = normalized.rfind("\n", span[0], next_start) + 1
            if row_start > start:
                next_start = row_start
            else:
                next_newline = normalized.find("\n", next_start)
                if next_newline != -1:
                    next_start = next_newline + 1
        start = next_start

    return chunks


def _location_for_offset(offset: int, markers: list[dict]) -> dict:
    """Return the most recent marker at or before *offset*.

    Used by add_document to tag each chunk with the page (or sheet) it came
    from. Returns an empty dict when no markers apply.
    """
    if not markers:
        return {}
    location: dict = {}
    for m in markers:
        if m.get("char_offset", 0) > offset:
            break
        location = m
    return location


# Chroma refuses a delete (like an add) that touches more rows than its max
# batch size, 5,461 on the default build: a ``where`` delete of a document
# with more chunks than that raises and removes nothing. Deleting by id in
# pages stays under any such limit.
DELETE_PAGE = 2000


def delete_chunks_where(collection: Any, where: dict[str, Any], page: int = DELETE_PAGE) -> int:
    """Delete every chunk matching ``where``, a page of ids at a time.

    Returns how many were deleted.
    """
    deleted = 0
    while True:
        ids = collection.get(where=where, include=[], limit=page).get("ids") or []
        if not ids:
            return deleted
        collection.delete(ids=ids)
        deleted += len(ids)


# How long a delete request waits for the vector store before moving on. The
# Chroma HTTP client has no timeout of its own, so a server that accepts a
# connection and never answers would otherwise hold the request open.
PURGE_TIMEOUT_SECONDS = 20.0


async def purge_chunks_for_documents(
    documents: Iterable[tuple[str, Iterable[str | None]]],
) -> None:
    """Remove deleted documents' text chunks from ChromaDB. Never raises.

    ``documents`` is ``(document uuid, user ids whose collections may hold its
    chunks)`` pairs. Every path that hard-deletes a ``SmartDocument`` calls
    this once the record is gone: a deleted file's full text must not stay
    searchable or sit in the vector store (#1292).

    Best-effort, like the stored-file delete beside it: a Chroma outage must
    not undo or block a delete the user asked for, and a store that stops
    answering is given ``PURGE_TIMEOUT_SECONDS``. Whatever a failure leaves
    behind is an orphan ``scripts/reap_orphaned_chunks.py`` removes. So are
    chunks this cannot know about: a retry of the extraction by someone other
    than the uploader indexes the document under the retrier, and an ingestion
    still running when the document is deleted writes its chunks afterwards.
    Runs off the event loop; the Chroma client is synchronous.
    """
    pairs = [(uuid_, [u for u in users if u]) for uuid_, users in documents if uuid_]
    if not pairs:
        return

    def _run() -> None:
        try:
            dm = get_document_manager()
        except Exception:
            logger.warning(
                "ChromaDB unavailable; chunks of %d deleted document(s) were left behind",
                len(pairs), exc_info=True,
            )
            return
        for document_id, users in pairs:
            try:
                dm.purge_document_chunks(document_id, users)
            except Exception:
                logger.warning(
                    "Could not delete ChromaDB chunks of deleted document %s",
                    document_id, exc_info=True,
                )

    try:
        await asyncio.wait_for(asyncio.to_thread(_run), timeout=PURGE_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.warning(
            "ChromaDB did not answer in %.0fs; chunks of up to %d deleted "
            "document(s) may be left behind",
            PURGE_TIMEOUT_SECONDS, len(pairs),
        )


def _user_collection_name(user_id: str) -> str:
    """Build a ChromaDB-legal collection name for a user's document corpus.

    Chroma requires collection names of 3-63 chars, starting/ending alphanumeric,
    containing only ``[a-zA-Z0-9._-]``. ``user_id`` is frequently an email
    address (``@`` and ``.`` are illegal, and ``.`` risks the IPv4/`..` rules), so
    sanitize the readable part and always append a hash of the raw id to guarantee
    uniqueness — two ids that sanitize to the same token must not share a
    collection (that would cross-contaminate users' documents).
    """
    safe = re.sub(r"[^a-zA-Z0-9_-]", "_", user_id or "").strip("_-")[:40] or "anon"
    # Non-cryptographic: just a short stable suffix to keep distinct user_ids
    # that sanitize to the same token in separate collections.
    digest = hashlib.sha1(
        (user_id or "").encode("utf-8"), usedforsecurity=False
    ).hexdigest()[:10]
    return f"user_{safe}_{digest}"


class DocumentManager:
    """Synchronous document manager  - safe to call from asyncio.to_thread()."""

    def __init__(
        self,
        persist_directory: str | None = None,
        embedding_function: Any = None,
    ) -> None:
        if persist_directory is None:
            from app.config import Settings
            persist_directory = Settings().chromadb_persist_dir
        self.persist_directory = persist_directory
        self.chunk_size = CHUNK_SIZE
        self.chunk_overlap = CHUNK_OVERLAP

        self.client = get_chroma_client(persist_directory)
        # Always pass an explicit embedding function to get_or_create_collection
        # so Chroma doesn't construct a fresh ONNXMiniLM_L6_V2 per collection.
        self.embedding_function = embedding_function or get_default_embedding_function()

    def _get_or_create_collection(self, name: str) -> chromadb.Collection:
        """``get_or_create_collection`` that survives a concurrent create.

        Chroma's get-or-create is not atomic across clients: when several
        workers ingest a user's first batch of uploads at once, each sees no
        collection and tries to create it, and every one but the first fails
        with ``UniqueConstraintError: Collection … already exists`` — which
        left those documents saved but unsearchable. Losing that race just
        means the collection now exists, so open it.
        """
        for attempt in range(3):
            try:
                return self.client.get_or_create_collection(
                    name=name, embedding_function=self.embedding_function,
                )
            except Exception as e:  # noqa: BLE001 — narrowed by _is_already_exists
                if not _is_already_exists(e):
                    raise
                logger.info("Collection %s was created concurrently; opening it", name)
                try:
                    return self.client.get_collection(
                        name=name, embedding_function=self.embedding_function,
                    )
                except Exception:  # noqa: BLE001 — not visible yet; retry the create
                    if attempt == 2:
                        raise
                    time.sleep(0.2 * (attempt + 1))
        raise RuntimeError(f"could not open collection {name}")  # unreachable

    def get_user_collection(self, user_id: str) -> chromadb.Collection:
        return self._get_or_create_collection(_user_collection_name(user_id))

    def add_document(
        self,
        user_id: str,
        doc_path: str,
        document_name: str,
        document_id: str,
        raw_text: Optional[str] = None,
        text_markers: Optional[list[dict]] = None,
    ) -> int:
        """Chunk and embed *raw_text* into the user's collection.

        ``text_markers`` is the optional output of
        ``document_readers.extract_text_with_markers`` — when present, each
        chunk's metadata is tagged with the page or sheet it came from so
        retrieval results can render citations like "PAPPG p. 234".

        Returns the number of chunks written. ``0`` means the document had no
        extractable text — callers should treat that as "not retrieval-ready"
        rather than an error.
        """
        text = raw_text or ""
        if not text:
            return 0

        text_splits = _split_text_with_offsets(text, self.chunk_size, self.chunk_overlap)
        if not text_splits:
            return 0

        collection = self.get_user_collection(user_id)
        # with_marker_provenance restores the `approximate` flag on markers
        # interpolated before the flag existed, so re-ingesting a legacy
        # scanned document writes hedged page metadata instead of exact.
        markers = sorted(
            (m for m in (with_marker_provenance(text_markers) or []) if isinstance(m, dict)),
            key=lambda m: m.get("char_offset", 0),
        )

        ids = []
        documents = []
        metadatas = []
        for i, (chunk, offset) in enumerate(text_splits):
            ids.append(f"{document_id}_chunk_{i}")
            documents.append(chunk)
            meta: dict = {
                "document_id": document_id,
                "document_name": document_name,
                "chunk_index": i,
                "total_chunks": len(text_splits),
                "timestamp": datetime.now().isoformat(),
                "user_id": user_id,
            }
            meta.update(span_meta(offset, len(chunk), markers))
            metadatas.append(meta)

        self._add_in_batches(collection, ids, documents, metadatas)
        return len(text_splits)

    # ChromaDB refuses a single ``add`` larger than its client-reported maximum
    # (5,461 on the bundled build — a SQLite bound-variable limit, not a tuning
    # knob), and raises rather than writing what fits. Nothing enforced that
    # ceiling, so ingestion simply worked until a document was long enough and
    # then failed outright: at the default 1,000/200 chunking that is about
    # 4.4 M characters, which no cap allowed a URL source to reach until
    # ``kb_url_max_chars`` did. The fallback matters as much as the number —
    # a client that cannot report a maximum gets a conservative one rather
    # than an unbounded write.
    _FALLBACK_MAX_ADD_BATCH = 5000

    def _max_add_batch(self) -> int:
        try:
            reported = int(self.client.get_max_batch_size())
        except Exception as e:  # noqa: BLE001 — any client that won't say gets the fallback
            logger.warning(
                "ChromaDB did not report a max batch size (%s); using %d",
                e, self._FALLBACK_MAX_ADD_BATCH,
            )
            return self._FALLBACK_MAX_ADD_BATCH
        return reported if reported >= 1 else self._FALLBACK_MAX_ADD_BATCH

    def _add_in_batches(self, collection, ids, documents, metadatas) -> None:
        """``collection.add`` split to respect ChromaDB's per-call maximum."""
        size = self._max_add_batch()
        for start in range(0, len(ids), size):
            stop = start + size
            collection.add(
                ids=ids[start:stop],
                documents=documents[start:stop],
                metadatas=metadatas[start:stop],
            )

    def query_documents(
        self,
        user_id: str,
        query: str,
        filter_docs: Optional[list[str]] = None,
        k: int = 4,
    ) -> list[dict[str, Any]]:
        collection = self.get_user_collection(user_id)

        where_filter = None
        if filter_docs:
            clean_ids = [doc.split(".")[0] for doc in filter_docs]
            where_filter = {"document_id": {"$in": clean_ids}}

        results = collection.query(
            query_texts=[query],
            n_results=k,
            where=where_filter,
        )

        output = []
        if results and results.get("documents"):
            ids_list = (results.get("ids") or [[]])[0]
            dists_list = (results.get("distances") or [[]])[0]
            for i, doc in enumerate(results["documents"][0]):
                metadata = (
                    results["metadatas"][0][i] if results.get("metadatas") else {}
                )
                output.append({
                    "content": doc,
                    "metadata": metadata,
                    "chunk_id": ids_list[i] if i < len(ids_list) else None,
                    "score": dists_list[i] if i < len(dists_list) else None,
                })

        return output

    def document_exists(self, user_id: str, document_id: str) -> bool:
        collection = self.get_user_collection(user_id)
        results = collection.get(where={"document_id": document_id})
        return bool(results and results.get("ids"))

    def delete_document(self, user_id: str, document_id: str) -> None:
        collection = self.get_user_collection(user_id)
        delete_chunks_where(collection, {"document_id": document_id})

    def _existing_user_collection(self, user_id: str) -> chromadb.Collection | None:
        """A user's collection if it exists; never creates one."""
        try:
            return self.client.get_collection(
                name=_user_collection_name(user_id),
                embedding_function=self.embedding_function,
            )
        except Exception as exc:
            if _is_missing_collection_error(exc):
                return None
            raise

    def purge_document_chunks(self, document_id: str, user_ids: Iterable[str]) -> None:
        """Delete a document's chunks from each named user's collection.

        Used when the document itself is deleted. Chunks are normally in the
        uploader's collection, but chat can also index a document into the
        collection of whoever asked about it, so callers pass every user they
        know of. A user with no collection is skipped, not given an empty one.
        """
        for user_id in dict.fromkeys(u for u in user_ids if u):
            collection = self._existing_user_collection(user_id)
            if collection is not None:
                delete_chunks_where(collection, {"document_id": document_id})

    def delete_user_collection(self, user_id: str) -> bool:
        """Drop a user's whole document collection. False if there was none."""
        if self._existing_user_collection(user_id) is None:
            return False
        self.client.delete_collection(name=_user_collection_name(user_id))
        return True

    # --- Knowledge Base methods ---

    def get_kb_collection(self, kb_uuid: str) -> chromadb.Collection:
        """Get or create a ChromaDB collection for a knowledge base.

        ``get_or_create_collection`` writes to the Chroma store, so this must
        only be used on write paths (ingestion). Read paths (retrieval) must
        use :meth:`get_kb_collection_readonly` — otherwise a read against a
        not-yet-ingested KB silently creates an empty collection, and a read
        against a read-only Chroma store raises "attempt to write a readonly
        database" where the user only wanted to retrieve.
        """
        return self._get_or_create_collection(f"kb_{kb_uuid}")

    def get_kb_collection_readonly(self, kb_uuid: str) -> Optional["chromadb.Collection"]:
        """Fetch an existing KB collection for reads, never creating it.

        Returns ``None`` when the collection doesn't exist yet (KB never
        ingested). Unlike :meth:`get_kb_collection`, this issues no write, so
        retrieval degrades to "no results" instead of failing on a read-only
        Chroma store.
        """
        collection_name = f"kb_{kb_uuid}"
        try:
            return self.client.get_collection(
                name=collection_name,
                embedding_function=self.embedding_function,
            )
        except Exception:
            return None

    def add_to_kb(
        self,
        kb_uuid: str,
        source_id: str,
        source_name: str,
        raw_text: str,
        text_markers: Optional[list[dict]] = None,
        id_prefix: Optional[str] = None,
    ) -> int:
        """Chunk text, embed, and add to a KB collection. Returns chunk count.

        ``text_markers`` lets KB ingestion preserve page/sheet citations the
        same way per-user ingestion does. Sources without markers (web URLs,
        plaintext) just omit the page metadata.

        ``id_prefix`` replaces ``source_id`` in the chunk ids (metadata still
        carries ``source_id``), so :meth:`replace_kb_source` can write a new
        set of chunks beside the old one instead of colliding with it.
        """
        text_splits = _split_text_with_offsets(raw_text, self.chunk_size, self.chunk_overlap)
        if not text_splits:
            return 0

        collection = self.get_kb_collection(kb_uuid)
        # Same legacy-marker normalization as add_document above.
        markers = sorted(
            (m for m in (with_marker_provenance(text_markers) or []) if isinstance(m, dict)),
            key=lambda m: m.get("char_offset", 0),
        )

        ids = []
        documents = []
        metadatas = []
        for i, (chunk, offset) in enumerate(text_splits):
            ids.append(f"{id_prefix or source_id}_chunk_{i}")
            documents.append(chunk)
            meta: dict = {
                "source_id": source_id,
                "source_name": source_name,
                "chunk_index": i,
                "total_chunks": len(text_splits),
                "timestamp": datetime.now().isoformat(),
            }
            meta.update(span_meta(offset, len(chunk), markers))
            metadatas.append(meta)

        self._add_in_batches(collection, ids, documents, metadatas)
        return len(text_splits)

    def query_kb(
        self,
        kb_uuid: str,
        query: str,
        k: int = 8,
        min_similarity: float = 0.0,
        where: Optional[dict] = None,
    ) -> list[dict[str, Any]]:
        """Similarity search on a KB collection.

        ``min_similarity`` (cosine, 0-1) is a relevance floor: chunks scoring
        below it are dropped from the result. The default 0.0 disables the
        filter, preserving legacy behaviour for every caller that doesn't opt
        in. A positive floor lets RAG callers treat "retrieved only weakly
        related junk" the same as "retrieved nothing" — handing the model an
        empty set so it abstains rather than answering from off-topic chunks.

        ``where`` is an optional ChromaDB metadata filter (e.g. restrict the
        search to specific sources by ``source_name``).
        """
        collection = self.get_kb_collection_readonly(kb_uuid)
        if collection is None:
            return []
        results = collection.query(query_texts=[query], n_results=k, where=where)

        output = []
        if results and results.get("documents"):
            ids_list = (results.get("ids") or [[]])[0]
            dists_list = (results.get("distances") or [[]])[0]
            for i, doc in enumerate(results["documents"][0]):
                metadata = results["metadatas"][0][i] if results.get("metadatas") else {}
                dist = dists_list[i] if i < len(dists_list) else None
                # Chroma returns squared-L2 distances and the default embedding
                # function yields unit vectors, so d = 2(1 - cos); map back to
                # cosine similarity clamped to [0, 1] for consumers that want a
                # higher-is-better relevance signal.
                similarity = None
                if isinstance(dist, (int, float)):
                    similarity = max(0.0, min(1.0, 1.0 - dist / 2.0))
                # Apply the relevance floor. We only drop chunks we can actually
                # score; a None similarity (missing distance) is kept rather than
                # silently filtered, so a degraded distance signal never causes a
                # spurious abstention.
                if min_similarity > 0.0 and similarity is not None and similarity < min_similarity:
                    continue
                output.append({
                    "content": doc,
                    "metadata": metadata,
                    "chunk_id": ids_list[i] if i < len(ids_list) else None,
                    "score": dist,
                    "similarity": similarity,
                })
        return output

    def get_kb_chunks_containing(
        self,
        kb_uuid: str,
        substring: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Lexical (exact substring) lookup over a KB collection's chunk text.

        Uses ChromaDB's ``where_document`` full-text filter rather than the
        embedding index, so it finds chunks that literally contain
        ``substring`` even when the query embeds poorly. This is the fallback
        for identifier-style lookups — a bare regulation section like
        "§ 200.1" carries almost no semantic signal, so vector search misses
        it even though the exact string is sitting in a chunk.

        Returns chunk dicts in the same shape as :meth:`query_kb`, with
        ``score``/``similarity`` left ``None`` (there is no distance for a
        lexical hit). Order is ChromaDB's storage order, not relevance.
        """
        collection = self.get_kb_collection_readonly(kb_uuid)
        if collection is None:
            return []
        try:
            results = collection.get(
                where_document={"$contains": substring}, limit=limit,
            )
        except Exception as e:
            logger.debug(
                "Lexical KB lookup failed for kb=%s substring=%r: %s",
                kb_uuid, substring, e,
            )
            return []
        output = []
        docs = results.get("documents") or []
        ids = results.get("ids") or []
        metas = results.get("metadatas") or []
        for i, doc in enumerate(docs):
            output.append({
                "content": doc,
                "metadata": metas[i] if i < len(metas) else {},
                "chunk_id": ids[i] if i < len(ids) else None,
                "score": None,
                "similarity": None,
            })
        return output

    def delete_kb_collection(self, kb_uuid: str) -> None:
        """Drop an entire KB collection. No-op if the collection never existed."""
        collection_name = f"kb_{kb_uuid}"
        try:
            self.client.get_collection(name=collection_name)
        except Exception:
            return
        try:
            self.client.delete_collection(name=collection_name)
        except Exception as e:
            logger.error(f"Error deleting KB collection {collection_name}: {e}")

    def delete_kb_source(self, kb_uuid: str, source_id: str) -> bool:
        """Remove all chunks for a single source from a KB collection.

        Returns True when the delete ran, False when it raised. The failure is
        still logged and still swallowed, so callers wanting best effort can go
        on ignoring the answer; a caller that re-adds the same source
        afterwards cannot, because add_to_kb writes the same deterministic ids
        and Chroma's ``add`` skips ids that already exist.
        """
        try:
            collection = self.get_kb_collection(kb_uuid)
            collection.delete(where={"source_id": source_id})
            return True
        except Exception as e:
            logger.error(f"Error deleting KB source {source_id}: {e}")
            return False

    def replace_kb_source(
        self,
        kb_uuid: str,
        source_id: str,
        source_name: str,
        raw_text: str,
        text_markers: Optional[list[dict]] = None,
    ) -> int:
        """Swap a source's chunks for ones built from ``raw_text``. Returns chunk count.

        Delete-then-add left a window in which the source had no chunks, and
        a failed embed after the delete left it with none at all. Worse, a
        delete that failed quietly let the add skip every deterministic id,
        so the old text stayed indexed while the source was marked refreshed.
        This writes the new chunks under fresh ids first and removes the old
        ones only once the new set is in. If this raises, the old chunks are
        still the ones indexed (the new ones are cleaned up best-effort).
        """
        collection = self.get_kb_collection(kb_uuid)
        old_ids = collection.get(where={"source_id": source_id}, include=[]).get("ids") or []

        prefix = f"{source_id}_{uuid.uuid4().hex[:8]}"
        try:
            count = self.add_to_kb(
                kb_uuid, source_id, source_name, raw_text,
                text_markers=text_markers, id_prefix=prefix,
            )
            if old_ids:
                collection.delete(ids=old_ids)
        except Exception:
            try:
                new_ids = collection.get(where={"source_id": source_id}, include=[]).get("ids") or []
                stale = [i for i in new_ids if i.startswith(f"{prefix}_chunk_")]
                if stale:
                    collection.delete(ids=stale)
            except Exception as cleanup_error:
                logger.error(f"Error cleaning up partial chunks for KB source {source_id}: {cleanup_error}")
            raise
        return count

    def rename_kb_source(self, kb_uuid: str, source_id: str, new_name: str) -> None:
        """Rewrite source_name on every chunk for this source.

        Keeps retrieval citations in sync with the user-facing label.
        """
        try:
            collection = self.get_kb_collection(kb_uuid)
            existing = collection.get(where={"source_id": source_id})
        except Exception as e:
            logger.error(f"Error reading KB source {source_id} for rename: {e}")
            return
        ids = existing.get("ids") or []
        metadatas = existing.get("metadatas") or []
        if not ids:
            return
        updated: list[dict] = []
        for meta in metadatas:
            m = dict(meta or {})
            m["source_name"] = new_name
            updated.append(m)
        try:
            collection.update(ids=ids, metadatas=updated)
        except Exception as e:
            logger.error(f"Error updating KB source {source_id} metadata: {e}")
