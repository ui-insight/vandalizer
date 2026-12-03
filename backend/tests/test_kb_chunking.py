"""Structure-aware chunking of knowledge-base sources (app.services.kb_chunking)
and what DocumentManager.add_to_kb stores from it: plain text as the document,
section metadata beside it, and a vector of the heading path with the text."""

import re
from unittest.mock import MagicMock, patch

from app.services import kb_chunking as kc
from app.services.document_manager import DocumentManager, count_chunks


def _para(label: str, n: int, words: str = "") -> str:
    out, i = [], 0
    while len(" ".join(out)) < n:
        out.append(f"{label}w{i}")
        i += 1
    return f"({label}) {words} " + " ".join(out) + "."


SUBPART_E = (
    "Subpart E—Cost Principles\n\nGeneral Provisions\n\n"
    "§ 200.420 Considerations for selected items of cost.\n\n"
    + "\n".join(_para(c, 400, "selected items") for c in "ab")
    + "\n\nSelected Items of Cost\n\n"
    "§ 200.421 Advertising and public relations.\n\n"
    + "\n".join(_para(c, 300, "advertising media") for c in "abcdefgh")
    + "\n\n§ 200.423 Alcoholic beverages.\n\nThe cost of alcoholic beverages is unallowable.\n\n"
    "§ 200.424 Alumni activities.\n\nCosts incurred by IHEs for, or in support of, alumni activities are unallowable.\n"
)
POLICY = (
    "45.10 - Facilities and Administrative (Indirect) Rate\nOwner: Office of Sponsored Programs\n"
    "A. Purpose. This policy sets out how the indirect rate is determined.\n"
    "B. Scope. All sponsored funding.\n"
    "C. Definitions\n"
    "C-1. Indirect rate. " + _para("r", 700, "facilities and administrative costs are real costs") + "\n"
    "C-2. Project types. " + _para("t", 700, "instruction organized research other sponsored") + "\n"
)


def _chunks(text: str, name: str = "Subpart E—Cost Principles", **kw) -> list[kc.Chunk]:
    return kc.chunk_source(text, name, **kw)


def _by_key(chunks, key):
    return [c for c in chunks if c.section_key == key]


class TestSections:
    def test_no_chunk_spans_two_sections(self):
        for c in _chunks(SUBPART_E):
            assert {m.group("num") for m in kc.SECTION_RE.finditer(c.text)} <= {c.section_key}

    def test_a_one_sentence_section_is_a_chunk_of_its_own(self):
        """Cut every 1,000 characters, § 200.423 shared its chunk with its
        neighbours; neither the embedding nor the reranker read it alone."""
        [beer] = _by_key(_chunks(SUBPART_E), "200.423")
        assert beer.text == "§ 200.423 Alcoholic beverages.\n\nThe cost of alcoholic beverages is unallowable."
        assert (beer.section_title, beer.heading_path) == ("Alcoholic beverages", "§ 200.423 Alcoholic beverages.")
        assert (beer.section_part, beer.section_parts) == (1, 1)

    def test_a_long_section_is_packed_evenly_at_line_ends(self):
        parts = _by_key(_chunks(SUBPART_E), "200.421")
        assert len(parts) >= 3
        assert [p.section_part for p in parts] == list(range(1, len(parts) + 1))
        assert all(p.section_parts == len(parts) for p in parts)
        assert all(len(p.text) <= kc.MAX_CHARS for p in parts)
        # Cut evenly, not three full chunks and a stub.
        assert min(len(p.text) for p in parts) >= 0.5 * max(len(p.text) for p in parts)
        for p in parts:
            end = p.offset + len(p.text)
            assert end == len(SUBPART_E) or SUBPART_E[end] == "\n"

    def test_every_character_is_in_a_chunk_at_its_offset(self):
        chunks = _chunks(SUBPART_E)
        covered = set()
        for c in chunks:
            assert SUBPART_E[c.offset:c.offset + len(c.text)] == c.text
            covered.update(range(c.offset, c.offset + len(c.text)))
        assert all(i in covered for i, ch in enumerate(SUBPART_E) if not ch.isspace())

    def test_a_subpart_title_opens_the_first_section_and_a_centre_heading_the_next(self):
        chunks = _chunks(SUBPART_E)
        assert chunks[0].text.startswith("Subpart E—Cost Principles\n\nGeneral Provisions\n\n§ 200.420")
        assert chunks[0].section_key == "200.420"
        first_421 = _by_key(chunks, "200.421")[0]
        assert first_421.text.startswith("Selected Items of Cost\n\n§ 200.421 Advertising")
        assert not any(c.text.endswith("Selected Items of Cost") for c in _by_key(chunks, "200.420"))

    def test_a_contents_list_is_not_the_sections(self):
        text = (
            "Contents\n§ 200.501 Audit requirements.\n§ 200.506 Audit costs.\n\n"
            "§ 200.501 Audit requirements.\n\n" + _para("a", 600, "single audit threshold") + "\n\n"
            "§ 200.506 Audit costs.\n\nSee § 200.425.\n"
        )
        chunks = _chunks(text, "Subpart F")
        [costs] = _by_key(chunks, "200.506")
        assert costs.text == "§ 200.506 Audit costs.\n\nSee § 200.425."
        assert _by_key(chunks, "200.501")[0].text.startswith("Contents\n§ 200.501")

    def test_a_title_opening_on_a_quoted_term_is_a_section(self):
        """15 CFR's § 734.8 opens on “Technology”. Unread as a heading, its
        fundamental-research rule was stored, and cited, as § 734.7."""
        text = (
            "§ 734.7 Published.\n\n" + "\n".join(_para(c, 400, "published information") for c in "abc")
            + "\n\n§ 734.8 “Technology” or “software” that arises during, or results from, fundamental research.\n\n"
            + "\n".join(_para(c, 400, "fundamental research") for c in "abc")
            + "\n\n§ 734.9 Foreign-Direct Product (FDP) Rules.\n\n" + _para("a", 300, "foreign-produced items") + "\n"
        )
        chunks = _chunks(text, "PART 734—SCOPE OF THE EXPORT ADMINISTRATION REGULATIONS")
        assert list(dict.fromkeys(c.section_key for c in chunks)) == ["734.7", "734.8", "734.9"]
        assert not any("fundamental research" in c.text for c in _by_key(chunks, "734.7"))
        first = _by_key(chunks, "734.8")[0]
        assert first.text.startswith("§ 734.8 “Technology” or “software”")
        assert first.section_title == (
            "“Technology” or “software” that arises during, or results from, fundamental research"
        )

    def test_a_title_opens_on_a_capital_or_a_quoted_term(self):
        for heading in ("§ 734.8 “Technology” or “software” that arises …", '§ 734.8 "Technology" or "software" …',
                        "734.8 ‘Technology’ …", "§ 200.2 [Reserved]", "§ 200.414 Indirect (F&A) costs."):
            assert kc.SECTION_RE.fullmatch(heading), heading
        # A sentence opening on a section number, and a cross-reference.
        for line in ("§ 734.8 of this part sets out …", "734.8 “fundamental research” is defined …",
                     "See § 734.8 “Technology” or “software” …"):
            assert not kc.SECTION_RE.search(line), line

    def test_a_line_opening_on_a_section_number_and_a_lower_case_word_stays_in_its_section(self):
        text = (
            "§ 734.3 Items subject to the EAR.\n\n" + _para("a", 300, "items subject")
            + "\n§ 734.8 of this part sets out when research results are not subject to the EAR.\n"
            "734.8 “fundamental research” is defined in paragraph (c) of that section.\n"
            + _para("b", 300, "items subject") + "\n"
        )
        assert {c.section_key for c in _chunks(text, "PART 734")} == {"734.3"}

    def test_text_under_no_heading_is_named_by_its_source(self):
        [c] = _chunks("A short page about parking permits for visitors.", "Parking.html")
        assert (c.section_key, c.section_title, c.heading_path) == ("source:Parking.html", "Parking.html", "Parking.html")


GPS = (
    "8 ADMINISTRATIVE REQUIREMENTS\n"
    "8.1 CHANGES IN PROJECT AND BUDGET\n"
    "In general, NIH recipients are allowed a certain degree of latitude to rebudget within categories.\n"
    "8.1.1 NIH Standard Terms of Award\n" + _para("a", 400, "standard terms") + "\n"
    "8.1.1.1 Carryover of Unobligated Balances\n" + _para("b", 400, "carryover")
    + "\nFor awards excluded from automatic carryover, recipients follow the requirements in\n"
    "8.1.2.4 Carryover of Unobligated Balances for awards that need prior approval.\n"
    + _para("c", 300, "more carryover") + "\n"
    "8.1.2 Prior Approval Requirements\n"
    "8.1.2.1 Additional No-cost Extension\n" + _para("d", 400, "extension") + "\n"
    "The Age Discrimination Act of 1975 prohibits discrimination on the basis of age, see 45 CFR\n"
    "Part 91.\n"
    "8.1.2.2 Alterations and Renovations\n" + _para("e", 300, "renovation") + "\n"
)
PAPPG_CHAPTER = (
    "NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration\nSource: https://www.nsf.gov/pappg\n\n"
    "### A. Monitoring Project Performance\n\n"
    "#### 1. Recipient Responsibilities\n\n" + _para("a", 400, "responsibility") + "\n\n"
    "### B. Changes in Project Direction or Management\n\n"
    "#### 2. Changes in PI or co-PI\n\n" + _para("b", 300, "changes intro") + "\n\n"
    "#### a. Long-Term Disengagement of PI or co-PI\n\n" + _para("c", 400, "disengaged") + "\n\n"
    "#### (i) Approval\n\n" + _para("d", 300, "approval needed") + "\n\n"
    "#### Footnotes to Chapter VII\n\n[65] A footnote about disengagement.\n"
)
CCL = (
    "§ 774.1 Introduction.\n\n" + _para("a", 300, "introduction") + "\n\n"
    "§ 774.2 [Reserved]\n\n"
    "Supplement No. 1 to Part 774—The Commerce Control List\n\n"
    "Category 3—Electronics\n\n"
    "3A001 Electronic items as follows (see List of Items Controlled).\n\n"
    "License Requirements\n\nReason for Control: NS, MT, NP, AT\n\n" + _para("b", 300, "electronic items") + "\n\n"
    "3A002 General purpose “electronic assemblies,” modules and equipment, as follows.\n\n"
    "License Requirements\n\nReason for Control: NS, AT\n\n" + _para("c", 300, "assemblies") + "\n"
    "3A001 Transistors described in the note above are covered there too.\n\n"
    "9A005 Liquid rocket propulsion systems. (These items are “subject to the ITAR.” See 22 CFR parts 120 through 130.)\n\n"
    "Supplement No. 2 to Part 774—General Technology and Software Notes\n\n" + _para("e", 300, "general notes") + "\n"
)
PAPPG_SUPPLEMENT = (
    "NSF PAPPG (NSF 24-1) — Supplement 1 (NSF 26-200)\nSource: https://www.nsf.gov/policies/pappg\n\n"
    "## Summary of changes\n\n"
    "This supplement applies to all financial assistance awarded on or after Dec. 8, 2025. Each revision below "
    "replaces the PAPPG text it names.\n\n"
    "#### 1. SBIR/STTR Project Pitch Submissions\n\n" + _para("a", 300, "project pitch") + "\n\n"
    "#### 2. Tribal Organization Terminology [3]\n\n" + _para("b", 300, "tribal organization") + "\n\n"
    "#### 13. Equipment-Related Thresholds\n\n"
    "Chapter IX.E.2.g(i) is revised to raise the threshold from $5,000 to $10,000.\n\n"
    + _para("c", 300, "equipment threshold") + "\n\n"
    "## Contact information\n\n" + _para("d", 200, "policy office") + "\n"
)


class TestOutlineSources:
    def test_gps_sub_sections_are_sections_and_a_wrapped_cross_reference_is_not(self):
        chunks = _chunks(GPS, "NIH Grants Policy Statement (FY 2026 revision) — Chapter 8")
        assert {c.section_key for c in chunks} == {"8.1", "8.1.1", "8.1.1.1", "8.1.2.1", "8.1.2.2"}
        # "8.1.2.4 …" opening a wrapped line does not follow 8.1.1.1: it is a citation.
        [cross] = [c for c in chunks if "need prior approval" in c.text]
        assert cross.section_key == "8.1.1.1"
        # 8.1.2 has no text of its own: its first sub-section starts at its line.
        [ext] = _by_key(chunks, "8.1.2.1")
        assert ext.text.startswith("8.1.2 Prior Approval Requirements\n8.1.2.1 Additional No-cost Extension")
        assert ext.section_title == "Additional No-cost Extension"
        # "Part 91." ending a wrapped sentence is not a Part heading.
        assert not any(c.section_key.startswith("group:") for c in chunks)
        assert "Part 91." in _by_key(chunks, "8.1.2.1")[-1].text

    def test_a_pappg_chapter_is_cut_by_its_outline_and_keyed_as_it_cites_itself(self):
        name = "NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration"
        chunks = _chunks(PAPPG_CHAPTER, name)
        assert [c.section_key for c in chunks if not c.section_key.startswith("source:")] == [
            "VII.A.1", "VII.B.2", "VII.B.2.a", "VII.B.2.a", "VII footnotes"]
        [resp] = _by_key(chunks, "VII.A.1")
        # The parent heading with no text of its own opens its first child
        # (after the chapter's short front matter, which opens the first section).
        assert "Source: https://www.nsf.gov/pappg\n\n### A. Monitoring Project Performance\n\n#### 1." in resp.text
        assert resp.heading_path == "VII.A.1 Monitoring Project Performance — Recipient Responsibilities"
        approval = next(c for c in chunks if "approval needed" in c.text)
        assert approval.heading_path == (
            "VII.B.2.a Changes in Project Direction or Management — Changes in PI or co-PI — "
            "Long-Term Disengagement of PI or co-PI — (i) Approval")
        assert approval.section_title == "Changes in Project Direction or Management — Changes in PI or co-PI — Long-Term Disengagement of PI or co-PI"
        # A source not named as a chapter is not cut by the outline; nor, with
        # fewer than three numbered revisions, as a supplement.
        assert {c.section_key for c in _chunks(PAPPG_CHAPTER, "NSF PAPPG (NSF 24-1) — Supplement 1")} == {
            "source:NSF PAPPG (NSF 24-1) — Supplement 1"}

    def test_a_pappg_supplement_is_cut_at_its_numbered_revisions(self):
        name = "NSF PAPPG (NSF 24-1) — Supplement 1 (NSF 26-200)"
        chunks = _chunks(PAPPG_SUPPLEMENT, name)
        assert [k for k in dict.fromkeys(c.section_key for c in chunks)] == [
            f"source:{name}", "Supplement 1 item 1", "Supplement 1 item 2", "Supplement 1 item 13",
            "Supplement 1 contacts"]
        # A revision read on its own says from which awards it replaces the
        # chapter's rule; its title drops the footnote mark.
        [equipment] = _by_key(chunks, "Supplement 1 item 13")
        assert equipment.heading_path == (
            f"{name}, for awards made on or after Dec. 8, 2025 — 13. Equipment-Related Thresholds")
        assert equipment.text.startswith("#### 13. Equipment-Related Thresholds\n\nChapter IX.E.2.g(i) is revised")
        assert _by_key(chunks, "Supplement 1 item 2")[0].section_title == (
            f"{name}, for awards made on or after Dec. 8, 2025 — 2. Tribal Organization Terminology")
        assert _by_key(chunks, "Supplement 1 contacts")[0].heading_path == f"{name} — Contact information"
        # With no sentence naming the awards, the revisions are cut with no date.
        undated = _chunks(PAPPG_SUPPLEMENT.replace(
            "applies to all financial assistance awarded on or after Dec. 8, 2025", "revises the PAPPG"), name)
        assert _by_key(undated, "Supplement 1 item 13")[0].heading_path == f"{name} — 13. Equipment-Related Thresholds"
        # A source named as a chapter is cut by its outline, not as a supplement.
        assert not any(c.section_key.startswith("Supplement") for c in _chunks(
            PAPPG_SUPPLEMENT, "NSF PAPPG (NSF 24-1) — Supplement 1 to Chapter II"))

    def test_ear_supplements_and_ccl_entries_are_sections(self):
        chunks = _chunks(CCL, "PART 774—THE COMMERCE CONTROL LIST")
        keys = [c.section_key for c in chunks]
        assert [k for k in dict.fromkeys(keys)] == [
            "774.1", "ECCN 3A001", "ECCN 3A002", "ECCN 9A005", "Supplement No. 2 to Part 774"]
        # The supplement and category titles open the first entry.
        [first] = _by_key(chunks, "ECCN 3A001")
        assert first.text.startswith("Supplement No. 1 to Part 774—The Commerce Control List\n\nCategory 3—Electronics")
        # An ECCN opening a line of a note, with no License Requirements after it, is not an entry.
        assert next(c for c in chunks if "note above" in c.text).section_key == "ECCN 3A002"
        assert _by_key(chunks, "ECCN 3A002")[0].section_title.startswith("General purpose")
        assert _by_key(chunks, "Supplement No. 2 to Part 774")[0].section_title == "General Technology and Software Notes"

    def test_title_words_drops_every_key_shape(self):
        assert kc.title_words("8.1.2.4 Carryover of Unobligated Balances") == "Carryover of Unobligated Balances"
        assert kc.title_words("Supplement No. 4 to Part 744—Entity List") == "Entity List"
        assert kc.title_words("3A001 Electronic items as follows.") == "Electronic items as follows"
        assert kc.title_words("VII.B.2.a Changes — Disengagement") == "Changes — Disengagement"
        assert kc.title_words("§ 200.414 Indirect (F&A) costs.") == "Indirect (F&A) costs"


class TestHeadingPaths:
    def test_a_chunk_is_named_by_the_sub_heading_holding_most_of_it(self):
        """Stubs ("B. Scope.") fold into the next sub-section; the path names
        the sub-section that is most of the chunk, under its parent."""
        chunks = _chunks(POLICY, "APM 45.10 - Facilities and Administrative (Indirect) Rate | University of Idaho")
        assert {c.section_key for c in chunks} == {"45.10"}
        holding = next(c for c in chunks if "C-1. Indirect rate" in c.text)
        assert holding.heading_path == "45.10 - Facilities and Administrative (Indirect) Rate — Definitions — Indirect rate"
        assert any(c.text.startswith("C-2. Project types") and c.heading_path.endswith("Definitions — Project types")
                   for c in chunks)

    def test_markdown_headings_form_the_path_of_a_document_without_sections(self):
        text = (
            "# Travel Policy\n\n## Meals\n\n" + _para("m", 900, "per diem meals") + "\n\n"
            "## Lodging\n\n### Conference hotels\n\n" + _para("l", 600, "hotel rate") + "\n"
        )
        chunks = _chunks(text, "Travel.docx")
        lodging = next(c for c in chunks if "hotel rate" in c.text)
        assert lodging.heading_path == "Travel.docx — Travel Policy — Lodging — Conference hotels"
        assert lodging.text.startswith("## Lodging")
        assert {c.section_key for c in chunks} == {"source:Travel.docx"}

    def test_a_definitions_section_names_the_terms_a_chunk_defines(self):
        text = (
            "§ 200.1 Definitions.\n\nAcquisition cost means the cost of the asset.\n"
            "Advance payment means a payment made before disbursements.\n"
        )
        [c] = _chunks(text, "Subpart A")
        assert c.heading_path == "§ 200.1 Definitions. — Acquisition cost; Advance payment"
        assert c.section_title == "Definitions"


class TestTables:
    def test_a_chunk_inside_a_table_repeats_its_header(self):
        rows = "\n".join(f"| Item {i} | {i * 100} | travel and lodging for site visit {i} |" for i in range(60))
        text = "Budget\n\n| Item | Amount | Notes |\n|---|---|---|\n" + rows + "\n"
        chunks = _chunks(text, "Budget.xlsx")
        assert len(chunks) > 2
        header = "| Item | Amount | Notes |\n|---|---|---|"
        for c in chunks[1:]:
            assert c.text.startswith(header)
            assert len(c.text) <= kc.MAX_CHARS
            # The offset is where the chunk's own rows start.
            assert text[c.offset:].startswith(c.text[len(header) + 1:][:40])
        assert all(re.fullmatch(r"(\|[^\n]*\|\n?)+", c.text.split("\n", 2)[-1]) for c in chunks[1:])

    @staticmethod
    def _html_table(rows: int) -> str:
        body = "".join(f"<tr><td>Item {i}</td><td>{i * 100}</td><td>site visit {i}</td></tr>" for i in range(rows))
        return f"<table><thead><tr><th>Item</th><th>Amount</th><th>Notes</th></tr></thead><tbody>{body}</tbody></table>"

    def test_an_html_table_is_never_cut(self):
        # OCR keeps tables as one-line HTML; DocumentManager's window never
        # cuts inside one, and neither does the section chunker.
        table = self._html_table(60)
        assert len(table) > 3 * kc.MAX_CHARS
        text = "§ 200.421 Advertising and public relations.\n\n" + _para("a", 600) + "\n" + table + "\n" + _para("b", 600) + "\n"
        chunks = _chunks(text)
        assert any(table in c.text for c in chunks)
        for c in chunks:
            assert c.text.count("<table") == c.text.count("</table>")

    def test_an_oversized_html_table_is_split_at_rows_with_its_header(self):
        from app.services.document_manager import HTML_TABLE_MAX_CHARS

        table = self._html_table(900)
        assert len(table) > HTML_TABLE_MAX_CHARS
        chunks = _chunks("Ledger\n\n" + table + "\n", "Ledger.pdf")
        pieces = [c for c in chunks if "<tr>" in c.text]
        assert len(pieces) > 1
        header = "<table><thead><tr><th>Item</th><th>Amount</th><th>Notes</th></tr></thead>"
        for c in pieces:
            assert c.text.rstrip().endswith("</table>")
            assert "<td>" not in c.text.split("</tr>", 1)[0] or c.text.lstrip().startswith("Ledger")
        for c in pieces[1:]:
            assert c.text.startswith(header)
            assert "</tr></table>" in c.text or c.text.endswith("</tbody></table>")


class TestSectionFromChunk:
    def test_a_section_chunk_is_labelled_from_its_metadata(self):
        from app.services.kb_section_context import section_from_chunk

        chunk = _by_key(_chunks(SUBPART_E), "200.423")[0]
        meta = {"chunker_version": kc.CHUNKER_VERSION, "section_key": chunk.section_key,
                "section_title": chunk.section_title, "heading_path": chunk.heading_path}
        assert section_from_chunk(meta) == "§ 200.423 Alcoholic beverages."

    def test_old_chunks_and_unheaded_sources_fall_back(self):
        from app.services.kb_section_context import section_from_chunk

        assert section_from_chunk({"heading_path": "§ 200.423 Alcoholic beverages."}) is None
        assert section_from_chunk({"chunker_version": kc.CHUNKER_VERSION, "section_key": "source:Parking.html",
                                   "heading_path": "Parking.html"}) is None
        assert section_from_chunk(None) is None


class TestAddToKb:
    def _manager(self, embed=True):
        dm = object.__new__(DocumentManager)
        dm.chunk_size, dm.chunk_overlap = 1000, 200
        dm.client = MagicMock(get_max_batch_size=MagicMock(return_value=5000))
        self.embedded: list[str] = []
        if embed:
            dm.embedding_function = lambda texts: self.embedded.extend(texts) or [[0.1, 0.2] for _ in texts]
        return dm

    def test_stores_the_text_and_its_section_and_embeds_the_heading_with_it(self):
        dm, collection = self._manager(), MagicMock()
        with patch.object(DocumentManager, "get_kb_collection", return_value=collection):
            n = dm.add_to_kb("kb", "src", "Subpart E—Cost Principles", SUBPART_E)
        chunks = _chunks(SUBPART_E)
        assert n == len(chunks) == count_chunks(SUBPART_E, "Subpart E—Cost Principles")
        [call] = collection.add.call_args_list
        docs, metas = call.kwargs["documents"], call.kwargs["metadatas"]
        assert call.kwargs["ids"] == [f"src_chunk_{i}" for i in range(n)]
        assert docs == [c.text for c in chunks]
        beer = metas[docs.index(_by_key(chunks, "200.423")[0].text)]
        assert beer["section_key"] == "200.423" and beer["section_title"] == "Alcoholic beverages"
        assert beer["heading_path"] == "§ 200.423 Alcoholic beverages."
        assert (beer["section_part"], beer["section_parts"]) == (1, 1)
        assert beer["chunker_version"] == kc.CHUNKER_VERSION
        assert self.embedded == [f"{c.heading_path}\n{c.text}" for c in chunks]
        assert len(call.kwargs["embeddings"]) == n

    def test_page_metadata_follows_each_chunks_offset(self):
        dm, collection = self._manager(), MagicMock()
        markers = [{"char_offset": 0, "kind": "page", "value": 1},
                   {"char_offset": SUBPART_E.index("§ 200.423"), "kind": "page", "value": 9}]
        with patch.object(DocumentManager, "get_kb_collection", return_value=collection):
            dm.add_to_kb("kb", "src", "UG.pdf", SUBPART_E, markers)
        metas = collection.add.call_args.kwargs["metadatas"]
        by_key = {m["section_key"]: m for m in metas}
        assert by_key["200.420"]["page"] == 1 and by_key["200.423"]["page"] == 9

    def test_without_an_embedding_function_the_collection_embeds_the_text(self):
        dm, collection = self._manager(embed=False), MagicMock()
        with patch.object(DocumentManager, "get_kb_collection", return_value=collection):
            dm.add_to_kb("kb", "src", "Subpart E", SUBPART_E)
        assert "embeddings" not in collection.add.call_args.kwargs
