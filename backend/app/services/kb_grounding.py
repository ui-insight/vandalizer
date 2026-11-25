"""Knowledge-base passages for a chat turn: precise retrieval's lanes, and
what is added to a turn's passages after every cap.

The pipeline, per (knowledge base, question) — :func:`_precise_pool`:

1. Each section the question names by number, found by its heading and
   handed over whole (heading to next heading, capped — see "Sections"
   below); a plain question whose words match one section's title
   unambiguously is routed to that section the same way.
2. A lexical lookup for any other cited number or identifier
   (``NSF-24-117``) that a bi-encoder scores as near-noise.
3. The rest by relevance (:mod:`app.services.kb_retrieval`): the question is
   expanded with research-administration vocabulary, searched by vector and
   BM25 together, and reranked by a local cross-encoder whose cut hands over
   no passage rather than a wrong one.

The chunks either side of a kept passage, in the same section, follow it
when they clear a lower cut (:func:`with_neighbours`).

After the pools of a turn are merged and cut, these add text the caps would
have kept out, each behind its own check:

* :func:`with_adjacent` — the chunks either side of each base's best
  passages, where the rest of a rule cut across chunks sits;
* :func:`with_section` — the best chunks of the section the chat model
  named from the bases' table of contents (:mod:`app.services.kb_sections`);
* :func:`complete_sections` — the rest of each short section a passage comes
  from; :func:`pick_long_sections` — the best chunks of each section too long
  to complete; :func:`pick_defined_terms` — the definition of a term the
  question names (each behind a ``chat_config`` setting).

No database access happens here beyond the vector store: the
``DocumentManager`` is passed in, so the module stays unit-testable with a
fake one.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import TYPE_CHECKING, Any, Optional

from app.services.kb_chunking import SECTION_TITLE_START
from app.services.kb_lead_in import attach_lead_ins
from app.services.kb_paraphrase import RESCUED
from app.services.page_locator import cited_pages, format_page_range, locator_for_meta, page_breaks_of

if TYPE_CHECKING:
    from app.services.kb_retrieval import KbIndex

logger = logging.getLogger(__name__)


PIN_LIMIT_PER_TERM = 6
# A section the query names is handed over as one passage, from its heading
# to the next heading, at most this long (cut at a line break). Chunks are
# 1,000 characters, so this is three or four of them: the general rule of a
# section and its first paragraphs, not a 20,000-character compensation rule.
SECTION_MAX_CHARS = 4000
# Chunks read past the one holding the heading, enough to fill the cap.
SECTION_FOLLOW_CHUNKS = 6
# Below this, the heading is a table-of-contents line, not a section.
SECTION_MIN_BODY_CHARS = 40
SECTION_FETCH_POOL = 100


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------

def _pinned_hits(dm: Any, kb_uuid: str, query: str, *, skip: frozenset = frozenset()) -> list[dict]:
    """Chunks that literally contain a section number or identifier the query
    names (``§ 200.414``), the way chat pins them: exact matches only, so a
    query about 200.1 does not pin 200.10. A failed lookup pins nothing.

    ``skip`` are sections already handed over whole (:func:`_section_passages`);
    their remaining hits only cross-reference them, so they pin nothing."""
    from app.services.chat_service import _extract_pin_terms, retrieve_pinned_chunks_sync

    terms = [
        t for t in _extract_pin_terms(query)
        if not any(s == t or s.startswith(f"{t}-") for s in skip)
    ]
    if not terms:
        return []
    try:
        return retrieve_pinned_chunks_sync(dm, kb_uuid, terms, limit_per_ref=PIN_LIMIT_PER_TERM)
    except Exception as e:  # noqa: BLE001 — vector retrieval still runs
        logger.debug("Lexical pin lookup failed for %r: %s", query, e)
        return []


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------
#
# A query that names a section ("200.405 allocable costs") wants the section.
# Its number is literally in two kinds of chunk: the ones that cross-reference
# it ("see § 200.405(c)") and the one holding its heading — and a source chunked
# before chunks followed sections was cut every 1,000 characters, so that
# heading often closes its chunk while the rule sits in the next one (a section
# chunked by its structure starts its own chunk, but a long one still runs on
# into the chunks after it). Pinning hits by how often they
# name the number handed the model cross-references and a bare heading, and the
# citation check rightly refused every citation to them.
#
# So a section the query names is found by its heading and handed over as one
# passage: from the heading line, through the chunks that follow (their
# repeated overlap removed), to the next heading or SECTION_MAX_CHARS. It is
# labelled by the section ("Subpart E—Cost Principles · § 200.405") and built
# the same way whichever task asks for it, so one source line always means one
# text across a run.

# A section number in a query: "200.405", "§ 200.403(h)", FAR's "31.205-6".
_QUERY_SECTION_RE = re.compile(r"(?<![\d.])(\d{1,4}\.\d{1,4}(?:-\d{1,3}(?!\d|\.\d))?)(?!\d|\.\d)")


# A heading line: "§ 200.405 Allocable costs.", "31.205-6 Compensation for
# personal services.", "## 9904.401 …", "§ 734.8 “Technology” or …", a
# Subpart or Part title. Titles open as the chunker's do.
_ANY_HEADING_RE = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]+)?(?:"
    r"(?:§[ \t]*)?\d{1,4}\.\d{1,4}(?:-\d{1,3})?[a-z]?(?![\d(\-–—]|\.\d)[ \t]+" + SECTION_TITLE_START +
    r"|(?:Subpart|SUBPART|Part|PART)[ \t]+[\w.]+[ \t]*(?:[-—–:]|$)"
    r")[^\n]{0,200}$",
    re.MULTILINE,
)


# A short title line with no number and no closing punctuation, last in a
# section: eCFR's undesignated centre headings ("Procurement Standards").
_CENTER_HEADING_TAIL_RE = re.compile(r"\n[ \t]*[A-Z][^\d\n]{0,78}[^\d\s.;:,)\]]\s*$")


_CHUNK_ID_RE = re.compile(r"^(.*)_chunk_(\d+)$")


def section_terms(query: str) -> list[str]:
    """The section numbers a query names, in order, deduplicated."""
    return list(dict.fromkeys(m.group(1) for m in _QUERY_SECTION_RE.finditer(query or "")))


def _section_heading_re(section: str) -> re.Pattern:
    return re.compile(
        rf"^[ \t]*(?:#{{1,6}}[ \t]+)?(?:§[ \t]*)?{re.escape(section)}"
        rf"(?![\d(\-–—]|\.\d)[ \t]+{SECTION_TITLE_START}[^\n]{{0,200}}$",
        re.MULTILINE,
    )


def _join_chunk(text: str, nxt: str) -> str:
    """``text`` followed by the next chunk of its source, without the overlap
    the splitter repeats at the start of a chunk. Chunks are stripped at
    ingest, so the overlap is a suffix of one and a prefix of the next."""
    for n in range(min(len(text), len(nxt), 600), 11, -1):
        if text.endswith(nxt[:n]):
            return text + nxt[n:]
    # No overlap: the splitter broke at a blank line and started after it.
    return f"{text}\n\n{nxt}"


def _page_at(meta: dict, offset: int) -> Optional[int]:
    page = meta.get("page")
    if not isinstance(page, int) or isinstance(page, bool):
        return None
    for at, next_page in page_breaks_of(meta):
        if at > offset:
            break
        page = next_page
    return page


def _section_meta(pieces: list[tuple[int, dict]], start: int, end: int) -> dict:
    """Chunk-style metadata for the text ``[start, end)`` of chunks joined at
    the offsets in ``pieces`` — source, and for a paged source the page the
    section starts on, the page it ends on and the breaks between, so the
    page markers and the page range are those of the section itself."""
    first = pieces[0][1].get("metadata") or {}
    meta = {k: first[k] for k in ("source_id", "source_name", "chunk_index", "total_chunks") if k in first}

    def page(pos: int) -> Optional[int]:
        owner = next((p for p in reversed(pieces) if p[0] <= pos), pieces[0])
        return _page_at(owner[1].get("metadata") or {}, pos - owner[0])

    current = page(start)
    if current is None:
        return meta
    meta["page"] = current
    if any((p[1].get("metadata") or {}).get("page_approximate") for p in pieces):
        meta["page_approximate"] = True
    at: set[int] = set()
    for offset, chunk in pieces:
        at.add(offset)
        at.update(offset + o for o, _ in page_breaks_of(chunk.get("metadata") or {}))
    breaks: list[list[int]] = []
    for pos in sorted(p for p in at if start < p < end):
        here = page(pos)
        if here is not None and here != current:
            breaks.append([pos - start, here])
            current = here
    if breaks:
        meta["page_end"] = breaks[-1][1]
        meta["page_breaks"] = json.dumps(breaks)
    return meta


def _build_section(dm: Any, kb_uuid: str, section: str, chunk: dict, heading: re.Match) -> Optional[dict]:
    """The passage for ``section``, whose heading ``chunk`` holds at
    ``heading``: the heading line through the text before the next heading,
    reading on into the chunks that follow. None for a heading with no body
    (a table of contents)."""
    combined = chunk.get("content") or ""
    pieces: list[tuple[int, dict]] = [(0, chunk)]
    start = heading.start()
    body_from = heading.end()

    def section_end() -> Optional[int]:
        m = _ANY_HEADING_RE.search(combined, body_from)
        return m.start() if m else None

    end = section_end()
    m = _CHUNK_ID_RE.match(str(chunk.get("chunk_id") or ""))
    if end is None and len(combined) - start < SECTION_MAX_CHARS and m and hasattr(dm, "get_kb_chunks_by_ids"):
        prefix, n = m.group(1), int(m.group(2))
        wanted = [f"{prefix}_chunk_{n + i}" for i in range(1, SECTION_FOLLOW_CHUNKS + 1)]
        try:
            following = dm.get_kb_chunks_by_ids(kb_uuid, wanted)
        except Exception as e:  # noqa: BLE001 — the section is cut short, not lost
            logger.debug("Section continuation read failed for %s: %s", section, e)
            following = []
        for expected, nxt in zip(wanted, following):
            if nxt.get("chunk_id") != expected:
                break   # the source ends (or has a gap) here
            text = nxt.get("content") or ""
            combined = _join_chunk(combined, text)
            pieces.append((len(combined) - len(text), nxt))
            end = section_end()
            if end is not None or len(combined) - start >= SECTION_MAX_CHARS:
                break
    if end is None or end - start > SECTION_MAX_CHARS:
        end = min(len(combined), start + SECTION_MAX_CHARS)
        if end < len(combined):
            cut = combined.rfind("\n", start + SECTION_MAX_CHARS // 2, end)
            if cut < 0:
                cut = combined.rfind(" ", start + SECTION_MAX_CHARS // 2, end)
            end = cut if cut > 0 else end
        content = combined[start:end].rstrip()
    else:
        content = combined[start:end].rstrip()
        # The regulation's unnumbered group heading ("Property Standards")
        # stands just before the next section, not at the end of this one.
        while (tail := _CENTER_HEADING_TAIL_RE.search(content)) and tail.start() > heading.end() - start:
            content = content[:tail.start()].rstrip()
    end = start + len(content)
    if len(combined[body_from:end].strip()) < SECTION_MIN_BODY_CHARS:
        return None

    covers = {
        str(c.get("chunk_id")) for offset, c in pieces
        if c.get("chunk_id") is not None
        and start <= offset and offset + len(c.get("content") or "") <= end
    }
    base = str(m.group(1)) if m else str(chunk.get("chunk_id") or "")
    return {
        "content": content,
        "metadata": _section_meta(pieces, start, end),
        "chunk_id": f"{base}_section_{section}",
        "score": chunk.get("score"),
        "similarity": chunk.get("similarity"),
        "_section": section,
        # Chunks whose whole text the passage holds: never shown beside it.
        "_covers": covers,
    }


def _section_passages(dm: Any, kb_uuid: str, query: str) -> list[dict]:
    """One passage per section the query names (per source holding it). Each
    carries in ``_replaces`` the chunks it stands in for in this query's pool:
    every chunk holding its heading, and every chunk wholly inside it. A
    section whose heading is not found is left to the pins and the vector
    search."""
    out: list[dict] = []
    for section in section_terms(query):
        try:
            candidates = dm.get_kb_chunks_containing(kb_uuid, section, SECTION_FETCH_POOL)
        except Exception as e:  # noqa: BLE001 — pins and vector search still run
            logger.debug("Section lookup failed for %s: %s", section, e)
            continue
        heading_re = _section_heading_re(section)
        by_source: dict[str, list[tuple[int, dict, re.Match]]] = {}
        for c in candidates:
            m = _CHUNK_ID_RE.match(str(c.get("chunk_id") or ""))
            source = m.group(1) if m else str(c.get("chunk_id"))
            # A contents list names the heading too, often in the same chunk
            # as the section itself: every occurrence is a candidate.
            for heading in heading_re.finditer(c.get("content") or ""):
                by_source.setdefault(source, []).append((int(m.group(2)) if m else 0, c, heading))
        for holders in by_source.values():
            holders.sort(key=lambda h: (h[0], h[2].start()))
            for _, chunk, heading in holders:
                built = _build_section(dm, kb_uuid, section, chunk, heading)
                if built is None:
                    continue
                replaces = {str(h[1].get("chunk_id")) for h in holders} | built["_covers"]
                # A corpus holding the regulation whole and by subpart has
                # the section twice: one passage stands in for both.
                twin = next((p for p in out if _content_key(p["content"]) == _content_key(built["content"])), None)
                if twin is not None:
                    twin["_replaces"] |= replaces
                    twin["_covers"] |= built["_covers"]
                else:
                    built["_replaces"] = replaces
                    out.append(built)
                break
    return out


def _round_robin(pools: list[list[dict]]) -> list[dict]:
    """Interleave pools so each contributes before any contributes twice."""
    import itertools

    merged: list[dict] = []
    seen: set = set()
    for tier in itertools.zip_longest(*pools):
        for r in tier:
            if r is None:
                continue
            cid = r.get("chunk_id")
            if cid is not None and cid in seen:
                continue
            if cid is not None:
                seen.add(cid)
            merged.append(r)
    return merged


def _content_key(content: str) -> str:
    normalized = re.sub(r"\s+", " ", (content or "").lower()).strip()[:300]
    return hashlib.sha1(normalized.encode("utf-8"), usedforsecurity=False).hexdigest()


def dedupe_passages(passages: list[dict]) -> list[dict]:
    """Drop repeats by chunk id and by (normalized) content.

    Content dedupe is what collapses a corpus that ingested a whole regulation
    *and* each of its subparts: identical paragraphs, different chunk ids.
    """
    out: list[dict] = []
    seen_ids: set = set()
    seen_content: set = set()
    for r in passages:
        cid = r.get("chunk_id")
        if cid is not None and cid in seen_ids:
            continue
        ckey = _content_key(r.get("content") or "")
        if ckey in seen_content:
            continue
        if cid is not None:
            seen_ids.add(cid)
        seen_content.add(ckey)
        out.append(r)
    return out


def _precise_pool(dm: Any, kb_uuid: str, query: str, *, k: int, floor: float,
                  other_within: Optional[float] = None) -> Optional[list[dict]]:
    """One (knowledge base, query) pool through precise retrieval (see
    :mod:`app.services.kb_retrieval`), or None when it cannot run here — the
    store cannot list the base, the reranker is unavailable, or it is turned
    off — so the caller keeps the vector ranking. ``other_within`` is the
    relevance cut's window for a passage from another section than the first
    (``kb_retrieval.keep``; chat passes ``CHAT_OTHER_SECTION_WITHIN``).

    The lanes, in the order their passages are handed over:

    1. Each section the query names by number, from its heading (as before);
       a plain query whose words match one section's title unambiguously is
       routed to that section the same way.
    2. Literal identifiers that are not sections of this base (``NSF-24-117``).
    3. A named or routed section's best chunks by the query's words: past the
       cap of a long section's passage (§ 200.308(g) on one-time extensions),
       or the section itself where the heading lane cannot build it (a policy
       page headed "45.13 - Program Income").
    4. Hybrid candidates reranked by the cross-encoder, kept only above the
       relevance cut — so a query the base cannot answer hands over nothing.
    """
    from app.services import kb_retrieval as kr

    index = kr.index_for(dm, kb_uuid)
    if index is None or not kr.ready():
        return None
    cache_key = (kb_uuid, index.revision, index.count, index.built_at, query, k, floor, other_within)
    hit = kr.cached(cache_key)
    if hit is not None:
        return hit

    expanded = kr.expand(index, query)
    half = max(1, -(-k // 2))
    named = section_terms(query)
    routed = kr.route(index, query) if not named else None

    section_query = f"{routed.key} {query}" if routed and routed.numbered and not routed.term else query
    sections = _section_passages(dm, kb_uuid, section_query)[:half]
    built = {s["_section"] for s in sections}
    pinned = _pinned_hits(dm, kb_uuid, query, skip=frozenset(built | set(index.section_titles)))

    final: list[dict] = []
    seen: set = set().union(*(s["_replaces"] for s in sections)) if sections else set()
    for r in sections + pinned:
        if len(final) >= half:
            break
        cid = r.get("chunk_id")
        if cid is not None and cid in seen:
            continue
        if cid is not None:
            seen.add(cid)
        final.append(r)

    scoped: list[tuple[str, Optional[str], bool]] = [(s, None, True) for s in named if s in index.section_titles]
    if routed and (routed.term or routed.key not in built):
        scoped.append((routed.key, routed.term, False))
    anchor = next(iter(built), None) or (scoped[0][0] if scoped else None)
    for key, term, asked in scoped:
        lane = [c for c in kr.candidates(dm, index, kb_uuid, expanded, floor=0.0, within=key, containing=term)
                if c.get("chunk_id") not in seen]
        scored = kr.rerank(index, expanded, lane)
        # A section the author named is theirs to have: its best chunk (or
        # two, when no passage stands for it). A routed one is inferred, so
        # its chunks must also clear the cut.
        take = scored[: (1 if key in built else kr.ROUTED_CHUNKS)] if asked else \
            kr.keep(scored, anchor_section=key, index=index)[: kr.ROUTED_CHUNKS]
        for r in take:
            seen.add(r.get("chunk_id"))
            final.append(r)

    lanes_empty = not seen
    general = [c for c in kr.candidates(dm, index, kb_uuid, expanded, floor=floor) if c.get("chunk_id") not in seen]
    ranked = kr.rerank(index, expanded, general)
    for r in kr.keep(ranked, anchor_section=anchor, index=index, other_within=other_within):
        if len(final) >= k:
            break
        if r.get("chunk_id") in seen:
            continue
        seen.add(r.get("chunk_id"))
        final.append(r)
    pool = attach_lead_ins(dm, kb_uuid, final[:k])
    kr.remember(cache_key, pool)
    if lanes_empty and not pool:
        # Nothing cleared the cut and no lane set a chunk aside: these are
        # all the hybrid candidates, scored. Kept for best_candidates, so
        # chat's check of the best of them does not score them again.
        kr.remember(_ranked_key(index, kb_uuid, query, floor), ranked)
    return pool


def _ranked_key(index: KbIndex, kb_uuid: str, query: str, floor: float) -> tuple:
    return (kb_uuid, index.revision, index.count, index.built_at, ("ranked", query), floor)


def best_candidates(dm: Any, kb_uuid: str, query: str, *, n: int, floor: float) -> Optional[list[dict]]:
    """The ``n`` best of :func:`_precise_pool`'s hybrid candidates for ``query``
    by cross-encoder score, with no relevance cut, best first and with their
    lead-ins (for a pool that kept nothing: :mod:`app.services.kb_empty_check`);
    None when precise retrieval cannot run here. The scores of a pool that kept
    nothing for the same ``query`` and ``floor`` are reused while cached: the
    cross-encoder over the candidates is most of the check's time when turns
    run at once (A/B of 2026-10-29: 8.9 s of a check's 10 s at 6 concurrent)."""
    from app.services import kb_retrieval as kr

    index = kr.index_for(dm, kb_uuid)
    if index is None or not kr.ready():
        return None
    cache_key = (kb_uuid, index.revision, index.count, index.built_at, ("best", query, n), floor)
    hit = kr.cached(cache_key)
    if hit is not None:
        return hit
    ranked = kr.cached(_ranked_key(index, kb_uuid, query, floor))
    if ranked is None:
        expanded = kr.expand(index, query)
        ranked = kr.rerank(index, expanded, kr.candidates(dm, index, kb_uuid, expanded, floor=floor))
    best = attach_lead_ins(dm, kb_uuid, ranked[:n])
    kr.remember(cache_key, best)
    return best


def paraphrase_pool(dm: Any, kb_uuid: str, query: str, phrases: list[str], *, k: int,
                    floor: float, min_score: Optional[float] = None) -> Optional[list[dict]]:
    """The passages a question that kept nothing finds through paraphrases of
    it in the base's own words (:mod:`app.services.kb_paraphrase`), or None
    when precise retrieval cannot run here.

    Each paraphrase is searched like the general lane of :func:`_precise_pool`
    and its passages are scored against the paraphrase, so they must clear
    the paraphrase cut (``min_score``, by default ``PARAPHRASE_MIN_SCORE``),
    not the question's; a short query in the base's words ranks what it
    finds near the top, so only its first ``RESCUE_RERANK_POOL`` candidates
    are scored. A passage several paraphrases find keeps its best score; the
    best ``k`` are handed over."""
    from app.services import kb_retrieval as kr

    index = kr.index_for(dm, kb_uuid)
    if index is None or not kr.ready():
        return None
    cut = kr.PARAPHRASE_MIN_SCORE if min_score is None else min_score
    cache_key = (kb_uuid, index.revision, index.count, index.built_at, ("paraphrase", query, tuple(phrases), cut),
                 k, floor)
    hit = kr.cached(cache_key)
    if hit is not None:
        return hit
    found: dict[str, dict] = {}
    for phrase in phrases:
        expanded = kr.expand(index, phrase)
        lane = kr.candidates(dm, index, kb_uuid, expanded, floor=floor)[: kr.RESCUE_RERANK_POOL]
        scored = kr.rerank(index, expanded, lane)
        for r in kr.keep(scored, anchor_section=None, index=index, min_score=cut):
            cid = str(r.get("chunk_id"))
            if cid not in found or r["rerank_score"] > found[cid]["rerank_score"]:
                found[cid] = r
    best = sorted(found.values(), key=lambda r: -r["rerank_score"])[:k]
    pool = attach_lead_ins(dm, kb_uuid, best)
    kr.remember(cache_key, pool)
    return pool


def with_neighbours(dm: Any, kb_uuid: str, query: str, pool: list[dict], *, k: int) -> list[dict]:
    """``pool`` followed by the chunks either side of its passages — same
    source, same section, not already handed over — that the cross-encoder
    scores at least ``NEIGHBOUR_MIN_SCORE`` against ``query``, best first,
    up to ``k`` passages in all.

    A rule is often cut across chunks: the answer's last clause, the
    exception after it or the list it introduces sits in the next chunk,
    which scores below the relevance cut on its own. Its section has already
    cleared that cut, so its neighbours are held to a lower one."""
    from app.services import kb_retrieval as kr

    if not pool or len(pool) >= k:
        return pool
    index = kr.index_for(dm, kb_uuid)
    if index is None or not kr.ready():
        return pool
    held: set[int] = set()
    for r in pool:
        for cid in (str(r.get("chunk_id")), *(r.get("_covers") or ())):
            if cid in index.position:
                held.add(index.position[cid])

    def source(i: int) -> object:
        return (index.chunks[i].get("metadata") or {}).get("source_id")

    near: list[int] = []
    for r in pool:
        i = index.position.get(str(r.get("chunk_id")))
        if i is None:
            continue
        for j in (i - 1, i + 1):
            if 0 <= j < len(index.chunks) and j not in held and j not in near \
                    and index.keys[j] == index.keys[i] and source(j) == source(i) and j not in index.excluded:
                near.append(j)
    if not near:
        return pool
    scored = kr.rerank(index, kr.expand(index, query), [kr._chunk_result(index, j) for j in near])
    added = [r for r in scored if r["rerank_score"] >= kr.NEIGHBOUR_MIN_SCORE][: k - len(pool)]
    return pool + attach_lead_ins(dm, kb_uuid, added) if added else pool


def with_adjacent(dm: Any, passages: list[dict], *, n: Optional[int] = None) -> list[dict]:
    """``passages`` (a turn's final snippets, each tagged with its
    ``kb_uuid``) with the chunks either side of each base's first ``n``
    (``kb_retrieval.ADJACENT_PASSAGES``) passages — same source, same
    section, not already handed over — each right after its passage.

    :func:`with_neighbours` admits a neighbour only while its pool is below
    ``k`` and only when it scores above ``NEIGHBOUR_MIN_SCORE``; the rest of
    a rule cut across chunks sits next to the best passage and is often kept
    out by one or the other. These are not scored, and the caps the pools
    were cut to have already been applied."""
    from app.services import kb_retrieval as kr

    n = kr.ADJACENT_PASSAGES if n is None else n
    if not passages or n <= 0 or not kr.ready():
        return passages
    by_kb: dict[str, list[int]] = {}
    for at, r in enumerate(passages):
        if r.get("kb_uuid"):
            by_kb.setdefault(r["kb_uuid"], []).append(at)
    beside: dict[int, list[dict]] = {}
    for kb_uuid, ats in by_kb.items():
        index = kr.index_for(dm, kb_uuid)
        if index is None:
            continue
        held: set[int] = set()
        for at in ats:
            r = passages[at]
            for cid in (str(r.get("chunk_id")), *(r.get("_covers") or ())):
                if cid in index.position:
                    held.add(index.position[cid])

        def source(i: int) -> object:
            return (index.chunks[i].get("metadata") or {}).get("source_id")

        added: list[dict] = []
        for at in ats[:n]:
            r = passages[at]
            i = index.position.get(str(r.get("chunk_id")))
            if i is None:
                continue   # a section passage, or a chunk another lane read
            for j in (i - 1, i + 1):
                if 0 <= j < len(index.chunks) and j not in held and j not in index.excluded \
                        and index.keys[j] == index.keys[i] and source(j) == source(i):
                    held.add(j)
                    nb = kr._chunk_result(index, j)
                    nb.update({key: r[key] for key in ("kb_uuid", "kb_title", RESCUED) if key in r})
                    beside.setdefault(at, []).append(nb)
                    added.append(nb)
        attach_lead_ins(dm, kb_uuid, added)
    if not beside:
        return passages
    return [x for at, r in enumerate(passages) for x in (r, *beside.get(at, ()))]


def section_completion(sys_config_doc: Optional[dict]) -> Optional[dict]:
    """The section-completion settings of ``chat_config`` when it is on, else
    None: ``kb_section_completion_enabled`` (default True) turns it off;
    ``kb_section_completion_max_chars`` and ``kb_section_completion_turn_chars``
    override :data:`kb_retrieval.SECTION_COMPLETE_MAX_CHARS` and
    :data:`kb_retrieval.SECTION_COMPLETE_TURN_CHARS`."""
    from app.services import kb_retrieval as kr

    cfg = (sys_config_doc or {}).get("chat_config") or {}
    if not bool(cfg.get("kb_section_completion_enabled", True)):
        return None

    def num(key: str, default: int) -> int:
        try:
            return max(0, int(cfg.get(key) or default))
        except (TypeError, ValueError):
            return default

    return {"max_chars": num("kb_section_completion_max_chars", kr.SECTION_COMPLETE_MAX_CHARS),
            "turn_chars": num("kb_section_completion_turn_chars", kr.SECTION_COMPLETE_TURN_CHARS)}


def complete_sections(dm: Any, passages: list[dict], *, max_chars: Optional[int] = None,
                      turn_chars: Optional[int] = None) -> list[dict]:
    """``passages`` (a turn's final snippets, each tagged with its
    ``kb_uuid``) with the rest of every numbered section they come from,
    when the section's chunks together are at most ``max_chars``
    (``kb_retrieval.SECTION_COMPLETE_MAX_CHARS``): the missing chunks, in
    document order, right after the section's last passage, until the turn
    has gained ``turn_chars`` (``SECTION_COMPLETE_TURN_CHARS``). Sections
    are taken in the order their first passage appears, so the best ones
    are completed first when the budget runs out. A source without section
    numbers (``source:`` keys) and a chunk in a section that does not apply
    (``index.excluded``) are left alone. These are not scored, and the caps
    the pools were cut to have already been applied; each added chunk
    carries ``_completed`` (its section key).

    :func:`with_adjacent` reaches the chunk either side of the best
    passages; the part of a section that answers often sits further than
    that, in a section the pool already holds."""
    from app.services import kb_retrieval as kr

    max_chars = kr.SECTION_COMPLETE_MAX_CHARS if max_chars is None else max_chars
    turn_chars = kr.SECTION_COMPLETE_TURN_CHARS if turn_chars is None else turn_chars
    if not passages or max_chars <= 0 or turn_chars <= 0 or not kr.ready():
        return passages
    by_kb: dict[str, list[int]] = {}
    for at, r in enumerate(passages):
        if r.get("kb_uuid"):
            by_kb.setdefault(r["kb_uuid"], []).append(at)
    after: dict[int, list[dict]] = {}
    gained = 0
    for kb_uuid, ats in by_kb.items():
        index = kr.index_for(dm, kb_uuid)
        if index is None:
            continue
        held: set[int] = set()
        last_at: dict[str, int] = {}      # section key -> the position of its last passage
        order: list[str] = []
        for at in ats:
            r = passages[at]
            for cid in (str(r.get("chunk_id")), *(r.get("_covers") or ())):
                i = index.position.get(cid)
                if i is None:
                    continue
                held.add(i)
                key = index.keys[i]
                if not key or key.startswith("source:"):
                    continue
                if key not in last_at:
                    order.append(key)
                last_at[key] = at
        members: dict[str, list[int]] = {}
        for j, key in enumerate(index.keys):
            if key in last_at and j not in index.excluded:
                members.setdefault(key, []).append(j)
        added: list[dict] = []
        for key in order:
            js = members.get(key) or []
            missing = [j for j in js if j not in held]
            if not missing:
                continue
            size = sum(len(index.chunks[j].get("content") or "") for j in js)
            if size > max_chars:
                continue
            more = sum(len(index.chunks[j].get("content") or "") for j in missing)
            if gained + more > turn_chars:
                continue
            gained += more
            at = last_at[key]
            r = passages[at]
            for j in missing:
                held.add(j)
                nb = kr._chunk_result(index, j)
                nb.update({k: r[k] for k in ("kb_uuid", "kb_title", RESCUED) if k in r})
                nb["_completed"] = key
                after.setdefault(at, []).append(nb)
                added.append(nb)
        if added:
            attach_lead_ins(dm, kb_uuid, added)
    if not after:
        return passages
    return [x for at, r in enumerate(passages) for x in (r, *after.get(at, ()))]


def long_section_pick(sys_config_doc: Optional[dict]) -> Optional[dict]:
    """The long-section pick settings of ``chat_config`` when it is on, else
    None: ``kb_long_section_pick_enabled`` (default True) turns it off; it
    runs on turns whose sections are completed (:func:`section_completion`);
    ``kb_long_section_pick_chunks`` and ``kb_long_section_pick_turn_chars``
    override :data:`kb_retrieval.LONG_SECTION_PICK_CHUNKS` and
    :data:`kb_retrieval.LONG_SECTION_PICK_TURN_CHARS`."""
    from app.services import kb_retrieval as kr

    cfg = (sys_config_doc or {}).get("chat_config") or {}
    if not bool(cfg.get("kb_long_section_pick_enabled", True)):
        return None

    def num(key: str, default: int) -> int:
        try:
            return max(0, int(cfg.get(key) or default))
        except (TypeError, ValueError):
            return default

    return {"per_section": num("kb_long_section_pick_chunks", kr.LONG_SECTION_PICK_CHUNKS),
            "turn_chars": num("kb_long_section_pick_turn_chars", kr.LONG_SECTION_PICK_TURN_CHARS)}


def pick_long_sections(dm: Any, passages: list[dict], query: str, *, max_chars: Optional[int] = None,
                       per_section: Optional[int] = None, turn_chars: Optional[int] = None) -> list[dict]:
    """``passages`` (a turn's final snippets, each tagged with its
    ``kb_uuid``, after :func:`complete_sections`) with, for every numbered
    section they come from that is too long to complete (its chunks together
    over ``max_chars``), the section's chunks they lack that score best by
    the base's BM25 against ``query`` (the question, with the previous one
    on a follow-up): at most ``per_section`` per section, each scoring above
    zero, right after the section's last passage, best first, until the turn
    has gained ``turn_chars``. Sections are taken in the order their first
    passage appears. A source without section numbers (``source:`` keys) and
    a chunk in a section that does not apply (``index.excluded``) are left
    alone. Each added chunk carries ``_picked`` (its section key).

    Completion leaves a long section alone, and the part of it that answers
    is often elsewhere in it."""
    from app.services import kb_retrieval as kr

    max_chars = kr.SECTION_COMPLETE_MAX_CHARS if max_chars is None else max_chars
    per_section = kr.LONG_SECTION_PICK_CHUNKS if per_section is None else per_section
    turn_chars = kr.LONG_SECTION_PICK_TURN_CHARS if turn_chars is None else turn_chars
    if not passages or not (query or "").strip() or per_section <= 0 or turn_chars <= 0 or not kr.ready():
        return passages
    by_kb: dict[str, list[int]] = {}
    for at, r in enumerate(passages):
        if r.get("kb_uuid"):
            by_kb.setdefault(r["kb_uuid"], []).append(at)
    after: dict[int, list[dict]] = {}
    gained = 0
    for kb_uuid, ats in by_kb.items():
        index = kr.index_for(dm, kb_uuid)
        if index is None:
            continue
        held: set[int] = set()
        last_at: dict[str, int] = {}      # section key -> the position of its last passage
        order: list[str] = []
        for at in ats:
            r = passages[at]
            for cid in (str(r.get("chunk_id")), *(r.get("_covers") or ())):
                i = index.position.get(cid)
                if i is None:
                    continue
                held.add(i)
                key = index.keys[i]
                if not key or key.startswith("source:"):
                    continue
                if key not in last_at:
                    order.append(key)
                last_at[key] = at
        members: dict[str, list[int]] = {}
        for j, key in enumerate(index.keys):
            if key in last_at and j not in index.excluded:
                members.setdefault(key, []).append(j)
        long_keys = [key for key in order
                     if sum(len(index.chunks[j].get("content") or "") for j in members.get(key) or ()) > max_chars]
        if not long_keys:
            continue
        scores = index.bm25.scores(kr.expand(index, query))
        added: list[dict] = []
        for key in long_keys:
            best = sorted((j for j in members[key] if j not in held and scores[j] > 0), key=lambda j: -scores[j])
            for j in best[:per_section]:
                size = len(index.chunks[j].get("content") or "")
                if gained + size > turn_chars:
                    break
                gained += size
                held.add(j)
                at = last_at[key]
                r = passages[at]
                nb = kr._chunk_result(index, j)
                nb.update({k: r[k] for k in ("kb_uuid", "kb_title", RESCUED) if k in r})
                nb["_picked"] = key
                after.setdefault(at, []).append(nb)
                added.append(nb)
        if added:
            attach_lead_ins(dm, kb_uuid, added)
    if not after:
        return passages
    return [x for at, r in enumerate(passages) for x in (r, *after.get(at, ()))]


def defined_term_pick(sys_config_doc: Optional[dict]) -> Optional[dict]:
    """The defined-term pick settings of ``chat_config`` when it is on, else
    None: ``kb_defined_term_pick_enabled`` (default False) turns it on, for
    turns whose sections are completed (:func:`section_completion`);
    ``kb_defined_term_pick_terms`` overrides
    :data:`kb_retrieval.DEFINED_TERM_PICK_TERMS`.

    Off by default: it helped with gpt-oss-120b answering and was neutral to
    slightly worse with kimi-k3 (see ``kb_retrieval.DEFINED_TERM_PICK_TERMS``),
    so a site turns it on for the model it answers with once measured there."""
    from app.services import kb_retrieval as kr

    cfg = (sys_config_doc or {}).get("chat_config") or {}
    if not bool(cfg.get("kb_defined_term_pick_enabled", False)):
        return None
    try:
        terms = max(0, int(cfg.get("kb_defined_term_pick_terms") or kr.DEFINED_TERM_PICK_TERMS))
    except (TypeError, ValueError):
        terms = kr.DEFINED_TERM_PICK_TERMS
    return {"terms": terms}


# Words a multi-word defined term may leave out of the question and still match.
_TERM_STOP_WORDS = frozenset(
    "a an the of for to and or in on by with as used this part chapter subpart that any its".split())


# kb_uuid -> (the index the terms were read from, its terms)
_DEFINED_TERMS: dict[str, tuple[KbIndex, list[tuple[str, list[str], int, str]]]] = {}


def _term_words(text: str) -> str:
    """Lower-case words separated by single spaces, padded with one at each
    end, so a whole-word match is a substring match."""
    return " " + re.sub(r"[^a-z0-9&]+", " ", (text or "").lower()).strip() + " "


def _term_forms(term: str) -> list[str]:
    """A defined term as a question may name it: without a trailing "as used
    in this part", and without (or as) its parenthesised alternative —
    "Financial conflict of interest (FCOI)" is named either way."""
    term = re.sub(r",?\s*as used in this [a-z ]+,?$", "", term.strip(), flags=re.I)
    alternatives = re.findall(r"\(([^)]+)\)", term)
    base = re.sub(r"\s*\([^)]*\)", "", term).strip()
    return [t for t in [base, *alternatives] if t]


def _defined_terms(index: KbIndex) -> list[tuple[str, list[str], int, str]]:
    """The terms ``index``'s base defines, each with the first chunk of its
    section that says "<term> means" (skipping sections that do not apply):
    ``(padded words, content words, chunk position, term)``, one entry per
    form (:func:`_term_forms`). Read once per index."""
    cached = _DEFINED_TERMS.get(index.kb_uuid)
    if cached is not None and cached[0] is index:
        return cached[1]
    by_key: dict[str, list[int]] = {}
    for j, key in enumerate(index.keys):
        if j not in index.excluded:
            by_key.setdefault(key, []).append(j)
    terms: list[tuple[str, list[str], int, str]] = []
    for key, _text, term in index.titles or ():
        if not term:
            continue
        at = next((j for j in by_key.get(key, ())
                   if f"{term} means" in (index.chunks[j].get("content") or "")), None)
        if at is None:
            continue
        for form in _term_forms(term):
            words = [w for w in _term_words(form).split() if w not in _TERM_STOP_WORDS]
            if words:
                terms.append((_term_words(form), words, at, form))
    _DEFINED_TERMS[index.kb_uuid] = (index, terms)
    return terms


def _names_term(question: str, question_words: set[str], padded: str, words: list[str]) -> bool:
    """Whether the question names the term: the term itself as whole words
    (or its plural), or every content word of a term of two or more."""
    if padded in question or f"{padded.rstrip()}s " in question or f"{padded.rstrip()}es " in question:
        return True
    return len(words) >= 2 and all(
        w in question_words or f"{w}s" in question_words or w.rstrip("s") in question_words for w in words)


def pick_defined_terms(dm: Any, passages: list[dict], query: str, *, terms: Optional[int] = None) -> list[dict]:
    """``passages`` (a turn's final snippets, each tagged with its
    ``kb_uuid``) followed by the defining chunk ("X means …") of each term
    their base defines that ``query`` (the question, with the previous one on
    a follow-up) names (:func:`_names_term`), when the passages lack it: at
    most ``terms`` (:data:`kb_retrieval.DEFINED_TERM_PICK_TERMS`), longest
    term first, after every cap. Each added chunk carries ``_defined`` (the
    term).

    The defined-term route (:func:`kb_retrieval.route`) embeds the whole
    question and rarely reaches its floor on a plain one, so a question about
    "equipment" could miss § 200.1's definition of it."""
    from app.services import kb_retrieval as kr

    terms = kr.DEFINED_TERM_PICK_TERMS if terms is None else terms
    if not passages or not (query or "").strip() or terms <= 0 or not kr.ready():
        return passages
    question = _term_words(query)
    question_words = set(question.split())
    last: dict[str, dict] = {}            # kb_uuid -> its last passage
    for r in passages:
        if r.get("kb_uuid"):
            last[r["kb_uuid"]] = r
    found: list[tuple[int, str, KbIndex, int, str]] = []
    for kb_uuid in last:
        index = kr.index_for(dm, kb_uuid)
        if index is None:
            continue
        held: set[int] = set()
        for r in passages:
            if r.get("kb_uuid") != kb_uuid:
                continue
            for cid in (str(r.get("chunk_id")), *(r.get("_covers") or ())):
                i = index.position.get(cid)
                if i is not None:
                    held.add(i)
        for padded, words, at, form in _defined_terms(index):
            if at not in held and _names_term(question, question_words, padded, words):
                found.append((len(padded), kb_uuid, index, at, form))
    found.sort(key=lambda f: -f[0])
    added: dict[str, list[dict]] = {}
    seen: set[tuple[str, int]] = set()
    for _size, kb_uuid, index, at, form in found:
        if sum(map(len, added.values())) >= terms:
            break
        if (kb_uuid, at) in seen:
            continue
        seen.add((kb_uuid, at))
        nb = kr._chunk_result(index, at)
        nb.update({k: last[kb_uuid][k] for k in ("kb_uuid", "kb_title", RESCUED) if k in last[kb_uuid]})
        nb["_defined"] = form
        added.setdefault(kb_uuid, []).append(nb)
    if not added:
        return passages
    for kb_uuid, chunks in added.items():
        attach_lead_ins(dm, kb_uuid, chunks)
    return [*passages, *(nb for chunks in added.values() for nb in chunks)]


def with_section(dm: Any, passages: list[dict], picked: tuple[str, str], query: str, *,
                 kb_title: Optional[str] = None) -> list[dict]:
    """``passages`` (a turn's final snippets, each tagged with its
    ``kb_uuid``) followed by the best chunks of ``picked`` — (kb_uuid,
    section key), the section the chat model named from the bases' table of
    contents (:mod:`app.services.kb_sections`) — at most
    ``kb_retrieval.SECTION_PICK_CHUNKS``, each scoring at least
    ``SECTION_MIN_SCORE`` against ``query``, after every cap.

    Nothing is added to a turn with no passage — it is refused, and a pick
    from the contents alone is no evidence — nor when a passage already comes
    from that section: of that base, or under the same section number in
    another, which holds the same rule (2 CFR 200's cost principles are in
    more than one base). A source without section numbers counts as present
    when any passage comes from it."""
    from app.services import kb_retrieval as kr

    if not passages or kr.SECTION_PICK_CHUNKS <= 0 or not kr.ready():
        return passages
    kb_uuid, key = picked
    index = kr.index_for(dm, kb_uuid)
    if index is None or key not in index.keys:
        return passages
    held_keys: set[str] = set()
    held_sources: set[str] = set()
    held_text = {_content_key(r.get("content") or "") for r in passages}
    for r in passages:
        meta = r.get("metadata") or {}
        if meta.get("section_key"):
            held_keys.add(str(meta["section_key"]))
        if r.get("kb_uuid") == kb_uuid and meta.get("source_id"):
            held_sources.add(str(meta["source_id"]))
        other = index if r.get("kb_uuid") == kb_uuid else (kr.index_for(dm, r["kb_uuid"]) if r.get("kb_uuid") else None)
        if other is None:
            continue
        for cid in (str(r.get("chunk_id")), *(r.get("_covers") or ())):
            section = other.section_of(cid)
            if section:
                held_keys.add(section)
    if key in held_keys:
        return passages
    if key.startswith("source:") and any(
            str((index.chunks[j].get("metadata") or {}).get("source_id")) in held_sources
            for j, k in enumerate(index.keys) if k == key):
        return passages
    expanded = kr.expand(index, query)
    found = [r for r in kr.candidates(dm, index, kb_uuid, expanded, floor=0.0, within=key)
             if _content_key(r.get("content") or "") not in held_text]
    scored = kr.rerank(index, expanded, found)
    added = [r for r in scored if r["rerank_score"] >= kr.SECTION_MIN_SCORE][:kr.SECTION_PICK_CHUNKS]
    if not added:
        return passages
    for r in added:
        r["kb_uuid"] = kb_uuid
        if kb_title:
            r["kb_title"] = kb_title
    return passages + attach_lead_ins(dm, kb_uuid, added)


def precise_cut(dm: Any, kb_uuid: str, query: str, results: list[dict]) -> Optional[list[dict]]:
    """Chunks another lane found — a source the message names, a passage
    that amends one retrieved — scored by the cross-encoder against
    ``query`` and kept only above the relevance cut precise retrieval
    applies to its own, best first; None when precise retrieval cannot run
    here. A vector hit is the nearest text, relevant or not."""
    from app.services import kb_retrieval as kr

    if not results:
        return []
    index = kr.index_for(dm, kb_uuid)
    if index is None or not kr.ready():
        return None
    scored = kr.rerank(index, kr.expand(index, query), results)
    return [r for r in scored if r["rerank_score"] >= kr.MIN_SCORE]


def merge_pools(per_kb: list[list[list[dict]]], max_passages: int) -> list[dict]:
    """``per_kb[i][j]`` is knowledge base *i*'s pool for its query *j*.

    Round-robin within a base across its queries, then across bases, dedupe,
    and cut to the cap — so every base and every query is represented before
    any of them contributes a second passage. A chunk another query retrieved
    whose whole text a section passage holds is dropped as a repeat.
    """
    per_kb_merged = [_round_robin(pools) for pools in per_kb if pools]
    merged = _round_robin(per_kb_merged) if len(per_kb_merged) > 1 else (per_kb_merged[0] if per_kb_merged else [])
    covered: set = set().union(*(r.get("_covers") or () for r in merged)) if merged else set()
    merged = [r for r in merged if r.get("chunk_id") is None or r.get("chunk_id") not in covered]
    return dedupe_passages(merged)[:max_passages]


# ---------------------------------------------------------------------------
# Citation labels
# ---------------------------------------------------------------------------

# How much of a passage's text a citation carries. It must hold a whole
# section passage: the chips' popover and the checks read this text, and it
# has to be exactly what the model saw.
CITATION_CONTENT_CHARS = SECTION_MAX_CHARS + 1000


def _citation_safe(label: str) -> str:
    """A source line rides inside brackets and JSON strings, and ";" separates
    citations in one bracket: keep it free of all of them."""
    label = label.replace("[", "(").replace("]", ")").replace(";", ",")
    label = label.replace('"', "'").replace("\\", "/")
    return re.sub(r"\s+", " ", label).strip()


_SECTION_NUMBER_RE = re.compile(r"\d{1,4}\.\d{1,4}(?:-\d{1,3})?[a-z]?")


def section_locator(key: str) -> str:
    """How a section key reads in a source line: a regulation section number
    takes "§" ("§ 200.414"); any other key reads as it is ("8.1.2.4",
    "VII.B.2.a", "Supplement No. 4 to Part 744", "ECCN 3A001", "Appendix III")."""
    return f"§ {key}" if _SECTION_NUMBER_RE.fullmatch(key) else key


def _chunk_locator(meta: dict, source_name: str, chunk_id: object) -> Optional[str]:
    """Where a pageless chunk sits: "§ 200.307 · part 2" — the second chunk
    of § 200.307 — or "§ 200.423" for a section held in one chunk, from the
    section a structure-aware chunk records; "part N" (its position in the
    source) for a chunk with no section, one whose source is named after
    its section ("APM 45.13 …"), or one chunked before sections were
    recorded."""
    key = meta.get("section_key")
    if (isinstance(key, str) and key and not key.startswith(("source:", "group:"))
            and not re.search(rf"(?<![\w.]){re.escape(key)}(?!\w)", source_name)):
        locator = section_locator(key)
        part, parts = meta.get("section_part"), meta.get("section_parts")
        if isinstance(part, int) and isinstance(parts, int) and parts > 1:
            locator += f" · part {part}"
        return locator
    m = re.search(r"_chunk_(\d+)$", str(chunk_id or ""))
    return f"part {int(m.group(1)) + 1}" if m else None


def _passage_label(r: dict, *, kb_title: Optional[str], query: str) -> tuple[str, dict]:
    """The source line a passage is cited by, and its citation entry.

    A page passage reads "PAPPG.pdf · p. 54"; a section passage (``_section``)
    is named by its section; a passage of a source with no pages by where it
    sits ("2 CFR 200 Subpart D · § 200.307 · part 2"). The same line in chat
    and in a workflow run, so a passage is cited the same way in both."""
    meta = r.get("metadata") or {}
    content = r.get("content") or ""
    source_name = meta.get("source_name", "Unknown source")
    sheet = meta.get("sheet")
    section = r.get("_section")
    locator: Optional[str]
    if section:
        # A section passage is named by its section, and its pages are the
        # whole section's — not narrowed to the query, so it reads the same
        # in every task that retrieves it.
        page, page_end = meta.get("page"), meta.get("page_end")
        approximate = bool(meta.get("page_approximate"))
        locator = section_locator(str(section))
    else:
        cited = cited_pages(meta, content, query)
        page, page_end, approximate = cited["page"], cited["page_end"], cited["page_approximate"]
        locator = format_page_range(page, page_end, approximate) if page is not None else locator_for_meta(meta)
    if not locator:
        # A web page or eCFR subpart has no pages, so every passage from it
        # would share one source line and a citation could not say which it
        # means. Where it sits tells them apart, the same in every task that
        # retrieves it: its section and part of it, or its position.
        locator = _chunk_locator(meta, source_name, r.get("chunk_id"))
    label = f"{source_name} · {locator}" if locator else source_name
    if kb_title:
        label = f"{kb_title} — {label}"
    # A source line rides inside brackets and JSON strings, and ";" separates
    # citations in one bracket: keep it free of all of them.
    label = _citation_safe(label)
    source = {
        "document_id": meta.get("source_id"),
        "document_title": source_name,
        "page": page,
        "page_end": page_end,
        "page_approximate": approximate,
        "sheet": sheet if isinstance(sheet, str) else None,
        "chunk_id": r.get("chunk_id"),
        "score": r.get("score"),
        "similarity": r.get("similarity"),
        "content_preview": content[:240],
        # The exact source line the model was told to copy when it cites this
        # passage, and the passage itself: the run UI turns a citation in the
        # output into an inline chip and shows the passage on click, so a
        # reader can check the claim against the text it rests on without
        # opening the knowledge base. Chunks are ~1,000 characters; the cap
        # only guards against an oversized ingest.
        "label": label,
        "content": content[:CITATION_CONTENT_CHARS],
        # The sentence that says what a list is, for a passage that holds
        # only items of it (see kb_lead_in): shown above the passage.
        "lead_in": r.get("lead_in"),
        "kb_uuid": r.get("kb_uuid"),
        "kb_title": r.get("kb_title"),
    }
    return label, source


# A section number as _norm_citation leaves it ("31.205-6" → "31.205 - 6").
_NORM_SECTION = r"\d{1,4}\.\d{1,4}(?: - \d{1,3})?[a-z]?"
# The other section keys a chunk can carry (kb_chunking), as _norm_citation
# leaves them: NIH GPS "8.1.2.4", NSF PAPPG "vii.b.2.a" and "vii footnotes",
# 15 CFR "supplement no. 4 to part 744" and "eccn 3a001", and a PAPPG
# supplement's numbered revision "supplement 1 item 13" (or its "supplement 1
# contacts"). Mirrors the run UI (CitedMarkdown.tsx).
_NORM_KEY = (r"\d{1,2}(?:\.\d{1,3}){2,4}|[ivxlc]{1,6}(?:\.[a-z0-9]{1,3}){1,3}|[ivxlc]{1,6} (?:footnotes|exhibits)"
             r"|supplement no\. ?\d{1,2} to part \d{1,4}|eccn \d[a-e]\d{3}"
             r"|supplement \d{1,2} (?:item \d{1,2}|contacts)")
# Where a pageless passage sits, at the end of a normalized source line: its
# section ("§ 200.405", "appendix iii", "8.1.2.4", "vii.b.2.a"), part of a
# section ("§ 200.405 · part 2"), or position in the source ("part 12").
_LOCATOR = (r"(?:(?:§ ?" + _NORM_SECTION + r"|(?<=· )(?:appendix [ivxlc]+|" + _NORM_KEY + r"))"
            r"(?: · part \d+)?|\bpart \d+)")
_LOCATOR_RE = re.compile(_LOCATOR + r"\s*$")


def _locator(normalized: str) -> Optional[str]:
    m = _LOCATOR_RE.search(normalized)
    return re.sub(r"§\s*", "§ ", m.group(0).strip()) if m else None


def _norm_citation(text: str) -> str:
    """Loose form of a citation for comparison; mirrors the run UI's matcher.
    Chat's "Source: " prefix is not part of the label."""
    t = re.sub(r"^\s*source\s*:\s*", "", text or "", flags=re.IGNORECASE).lower()
    t = re.sub(r"[‐‑‒–—―]", "-", t)
    t = re.sub(r"\s*--+\s*", " - ", t)
    t = re.sub(r"[·•|,]", "·", t)
    t = re.sub(r"\bpages?\s+", "p. ", t)
    t = re.sub(r"\bpp?\.\s*~?\s*", "p. ", t)
    t = re.sub(r"\s*·\s*", " · ", t)
    t = re.sub(r"\s*-\s*", " - ", t)
    t = re.sub(r"[\"'“”]", "", t)
    return re.sub(r"\s+", " ", t).strip()
