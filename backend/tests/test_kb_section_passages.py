"""Section passages and pool merging for precise KB retrieval (kb_grounding).

A query that names a section is handed the section itself, found by its
heading and read on through the chunks that follow; pools are merged so each
query and each base is represented before any contributes twice.
"""

from app.services import kb_grounding as kg
from app.services.kb_grounding import dedupe_passages, merge_pools


def _chunk(cid, content, *, source="UG.pdf", page=None, similarity=0.9, source_id=None):
    meta = {"source_name": source, "source_id": source_id or source}
    if page is not None:
        meta["page"] = page
    return {
        "content": content, "metadata": meta, "chunk_id": cid,
        "score": 1 - similarity, "similarity": similarity,
    }


def _para(label: str, n: int) -> str:
    """A regulation paragraph of about ``n`` characters, unique by label."""
    words = []
    i = 0
    while len(" ".join(words)) < n:
        words.append(f"{label}w{i}")
        i += 1
    return f"({label}) " + " ".join(words) + "."


class SectionStore:
    """A knowledge base whose sources are chunked by the real splitter, so
    sections cross chunk boundaries — with the repeated overlap — exactly as
    ingest leaves them. Answers the lexical and by-id lookups."""

    def __init__(self):
        self.chunks: list[dict] = []

    def add(self, source_id: str, name: str, text: str, markers=None) -> list[dict]:
        from app.services.document_manager import CHUNK_OVERLAP, CHUNK_SIZE, _split_text_with_offsets
        from app.services.page_locator import span_meta

        added = []
        for i, (chunk, offset) in enumerate(_split_text_with_offsets(text, CHUNK_SIZE, CHUNK_OVERLAP)):
            meta = {"source_id": source_id, "source_name": name, "chunk_index": i}
            meta.update(span_meta(offset, len(chunk), sorted(markers or [], key=lambda m: m["char_offset"])))
            added.append({"content": chunk, "metadata": meta, "chunk_id": f"{source_id}_chunk_{i}",
                          "score": None, "similarity": None})
        self.chunks.extend(added)
        return added

    def get_kb_chunks_containing(self, kb_uuid, substring, limit=20):
        return [dict(c) for c in self.chunks if substring in c["content"]][:limit]

    def get_kb_chunks_by_ids(self, kb_uuid, ids):
        by_id = {c["chunk_id"]: c for c in self.chunks}
        return [dict(by_id[i]) for i in ids if i in by_id]


# Subpart E as the eCFR prints it: each section's heading on its own line,
# its paragraphs after, an unnumbered group heading before some sections.
SECTION_404 = "§ 200.404 Reasonable costs.\n\n" + "\n".join(_para(c, 300) for c in "abcd")
SECTION_405 = "§ 200.405 Allocable costs.\n\n" + "\n".join(_para(c, 420) for c in "abcde")
SUBPART_E = (
    "Subpart E—Cost Principles\n\n" + SECTION_404 + "\n\n" + SECTION_405
    + "\n\nGeneral Provisions for Selected Items of Cost\n\n§ 200.406 Applicable credits.\n\n"
    + "\n".join(_para(c, 300) for c in "ab")
)
# 15 CFR 734, contents first: § 734.8's title opens on a quoted term.
SECTION_734_7 = "§ 734.7 Published.\n\n" + "\n".join(_para(c, 400) for c in "pqr")
SECTION_734_8 = (
    "§ 734.8 “Technology” or “software” that arises during, or results from, fundamental research.\n\n"
    + "\n".join(_para(c, 400) for c in "fgh")
)
PART_734 = (
    "§ 734.7 Published.\n"
    "§ 734.8 “Technology” or “software” that arises during, or results from, fundamental research.\n\n"
    + SECTION_734_7 + "\n\n" + SECTION_734_8 + "\n\n§ 734.9 Foreign-Direct Product (FDP) Rules.\n\n" + _para("z", 300)
)


def _sections(store, query):
    return kg._section_passages(store, "ug", query)


class TestSectionPassages:
    def test_a_named_section_is_one_passage_from_its_heading_to_the_next(self):
        store = SectionStore()
        store.add("subE", "Subpart E—Cost Principles", SUBPART_E)
        holder = next(c for c in store.chunks if c["content"].rstrip().endswith("§ 200.405 Allocable costs."))
        assert holder, "fixture: the heading must close a chunk, as in the real Subpart E"

        [passage] = _sections(store, "200.405 allocable costs")
        # The section exactly as written: no overlap repeated, nothing of
        # § 200.404 before it, not the group heading or § 200.406 after it.
        assert passage["content"] == SECTION_405
        assert passage["chunk_id"] == "subE_section_200.405"
        assert passage["metadata"]["source_name"] == "Subpart E—Cost Principles"
        # It stands in for the chunk holding its heading and the chunks inside it.
        assert holder["chunk_id"] in passage["_replaces"]
        inside = [c["chunk_id"] for c in store.chunks if c["content"] in SECTION_405]
        assert inside and set(inside) <= passage["_covers"]

    def test_a_cross_reference_is_not_the_section(self):
        store = SectionStore()
        store.add("subD", "Subpart D—Post Federal Award Requirements",
                  "§ 200.302 Financial management.\n\nSee § 200.405 and § 200.405(c) for allocation. "
                  + _para("x", 400))
        assert _sections(store, "200.405") == []

    def test_a_table_of_contents_line_is_not_the_section(self):
        store = SectionStore()
        store.add("toc", "Subpart E—Cost Principles",
                  "§ 200.404 Reasonable costs.\n§ 200.405 Allocable costs.\n§ 200.406 Applicable credits.\n\n"
                  + SECTION_404 + "\n\n" + SECTION_405)
        assert _sections(store, "200.405")[0]["content"] == SECTION_405

    def test_a_long_section_is_cut_at_a_line_under_the_cap(self):
        long = "§ 200.430 Compensation—personal services.\n\n" + "\n".join(_para(f"p{i}", 500) for i in range(14))
        store = SectionStore()
        store.add("subE", "Subpart E—Cost Principles",
                  long + "\n\n§ 200.431 Compensation—fringe benefits.\n\n" + _para("f", 300))
        content = _sections(store, "200.430")[0]["content"]
        assert len(content) <= kg.SECTION_MAX_CHARS
        assert long.startswith(content) and long[len(content)] == "\n"

    def test_a_far_style_heading_without_the_section_sign(self):
        text = (
            "31.205-5 [Reserved]\n\n31.205-6 Compensation for personal services.\n\n"
            + "\n".join(_para(c, 500) for c in "abc")
            + "\n\n31.205-7 [Reserved]\n\n31.205-8 Contributions or donations.\n\n" + _para("z", 200)
        )
        store = SectionStore()
        store.add("far31", "Part 31 - Contract Cost Principles", text)
        content = _sections(store, "31.205-6 compensation")[0]["content"]
        assert content.startswith("31.205-6 Compensation for personal services.")
        assert content.endswith(_para("c", 500))

    def test_a_heading_whose_title_opens_on_a_quoted_term(self):
        """15 CFR's § 734.8 opens on “Technology”. Unread as a heading, a
        query naming it got no passage and § 734.7's ran on through it."""
        store = SectionStore()
        store.add("p734", "PART 734—SCOPE OF THE EXPORT ADMINISTRATION REGULATIONS", PART_734)
        assert _sections(store, "734.8 fundamental research")[0]["content"] == SECTION_734_8
        assert _sections(store, "734.7 published")[0]["content"] == SECTION_734_7

    def test_a_line_opening_on_the_number_and_a_lower_case_word_is_not_a_heading(self):
        section = (
            "§ 734.3 Items subject to the EAR.\n\n" + _para("a", 300)
            + "\n§ 734.8 of this part sets out when research results are not subject to the EAR.\n"
            "734.8 “fundamental research” is defined in paragraph (c) of that section.\n" + _para("b", 300)
        )
        store = SectionStore()
        store.add("p734", "PART 734—SCOPE OF THE EXPORT ADMINISTRATION REGULATIONS", section)
        assert _sections(store, "734.8") == []
        # Nor does either line end § 734.3.
        assert _sections(store, "734.3")[0]["content"] == section

    def test_a_paged_section_keeps_its_own_pages(self):
        text = SUBPART_E
        at_405 = text.index("§ 200.405")
        page_break = text.index("(c) c", at_405)
        markers = [
            {"kind": "page", "value": 7, "char_offset": 0},
            {"kind": "page", "value": 8, "char_offset": page_break},
        ]
        store = SectionStore()
        store.add("ug", "UG.pdf", text, markers=markers)
        passage = _sections(store, "200.405")[0]
        meta = passage["metadata"]
        assert (meta["page"], meta["page_end"]) == (7, 8)
        # The page turns where (c) begins inside the section.
        from app.services.page_locator import annotate_chunk_pages

        assert "\n[p. 8]\n(c) c" in annotate_chunk_pages(passage["content"], meta)

    def test_a_store_that_cannot_read_on_keeps_the_heading_chunk_alone(self):
        """Without by-id reads the section is built from the chunk holding
        its heading, and one with no body there is left to the pins."""
        store = SectionStore()
        store.add("subE", "Subpart E—Cost Principles", SUBPART_E)

        class NoReadOn:
            def get_kb_chunks_containing(self, kb_uuid, substring, limit=20):
                return store.get_kb_chunks_containing(kb_uuid, substring, limit)

        built = _sections(NoReadOn(), "200.405")
        assert all(SECTION_405.startswith(p["content"]) for p in built)

    def test_section_terms(self):
        assert kg.section_terms("200.403(h) 200.309 costs; § 200.403") == ["200.403", "200.309"]
        assert kg.section_terms("FAR 31.205-6(b) and 200.403-200.405") == ["31.205-6", "200.403", "200.405"]
        assert kg.section_terms("v1.2.3 and 12") == []


class TestMerge:
    def test_dedupes_by_id_and_by_content(self):
        same_text = "Cost sharing means the portion of project costs not paid by Federal funds."
        passages = [
            _chunk("a", same_text),
            _chunk("a", "repeat id"),
            _chunk("b", same_text.upper()),  # subpart page re-ingesting the part
            _chunk("c", "different"),
        ]
        assert [p["chunk_id"] for p in dedupe_passages(passages)] == ["a", "c"]

    def test_round_robins_queries_then_knowledge_bases(self):
        kb1 = [[_chunk("1a", "1a"), _chunk("1b", "1b")], [_chunk("1c", "1c")]]
        kb2 = [[_chunk("2a", "2a")], [_chunk("2b", "2b"), _chunk("2c", "2c")]]
        merged = merge_pools([kb1, kb2], max_passages=10)
        assert [p["chunk_id"] for p in merged] == ["1a", "2a", "1c", "2b", "1b", "2c"]

    def test_cap_applies_after_merge(self):
        kb1 = [[_chunk("1a", "1a"), _chunk("1b", "1b"), _chunk("1c", "1c")]]
        kb2 = [[_chunk("2a", "2a"), _chunk("2b", "2b"), _chunk("2c", "2c")]]
        merged = merge_pools([kb1, kb2], max_passages=3)
        assert [p["chunk_id"] for p in merged] == ["1a", "2a", "1b"]

    def test_a_chunk_a_section_passage_holds_is_dropped_as_a_repeat(self):
        section = dict(_chunk("s_section_1.1", "§ 1.1 Title.\n\nBody text here."), _covers={"s_chunk_3"})
        merged = merge_pools([[[section], [_chunk("s_chunk_3", "Body text here.")]]], max_passages=5)
        assert [p["chunk_id"] for p in merged] == ["s_section_1.1"]
