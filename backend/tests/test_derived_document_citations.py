"""Attached-document answers must carry inspectable source chips.

The product promises sources are always inspectable, but that held only on the
KB and web paths: an answer about an attached document was told to write
"p. 3" inline, and that string is inert text — nothing to click, nothing to
verify. ``derive_document_citations`` turns the pages the model actually cited
into the same chip the KB path emits.

Attribution has to be unambiguous to be honest, which is what most of these
tests pin down: a chip pointing at the wrong document is worse than no chip.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.services.chat_service import derive_document_citations
from tests.test_chat_output import chat_harness as chat_harness  # noqa: F401

_PAGE_ONE = "Budget narrative for the proposal. "
_PAGE_TWO = "Letters of commitment are due Oct 5, 2026."


def _doc(*, uuid: str = "doc-1", approximate: bool = False, marked: bool = True):
    raw = _PAGE_ONE + _PAGE_TWO
    markers = None
    if marked:
        markers = [
            {"kind": "page", "value": 1, "char_offset": 0},
            {
                "kind": "page",
                "value": 2,
                "char_offset": len(_PAGE_ONE),
                "approximate": approximate,
            },
        ]
    return SimpleNamespace(
        uuid=uuid, title="Proposal.pdf", raw_text=raw, text_markers=markers,
    )


class TestDerivedCitations:
    def test_a_cited_page_becomes_a_clickable_chip(self):
        cites = derive_document_citations("The deadline is Oct 5 (p. 2).", [_doc()])
        assert len(cites) == 1
        assert cites[0]["document_uuid"] == "doc-1"
        assert cites[0]["page"] == 2
        # The preview anchors the viewer on the passage, not the page top.
        assert "Letters of commitment" in cites[0]["content_preview"]

    def test_page_pp_and_page_n_forms_are_all_recognized(self):
        cites = derive_document_citations("See page 1 and pp. 2.", [_doc()])
        assert [c["page"] for c in cites] == [1, 2]

    def test_repeat_references_produce_one_chip(self):
        cites = derive_document_citations("p. 2 ... again p. 2 ... p.2", [_doc()])
        assert len(cites) == 1

    def test_an_interpolated_page_keeps_its_hedge(self):
        """The chip reads "p. ~2"; dropping the flag would assert measured
        precision the OCR pipeline never had."""
        cites = derive_document_citations("around p. ~2", [_doc(approximate=True)])
        assert cites[0]["page_approximate"] is True

    def test_two_marked_documents_produce_nothing(self):
        """"p. 3" does not say whose page 3."""
        docs = [_doc(uuid="a"), _doc(uuid="b")]
        assert derive_document_citations("see p. 2", docs) == []

    def test_one_marked_document_alongside_an_unmarked_one_still_resolves(self):
        docs = [_doc(uuid="a"), _doc(uuid="b", marked=False)]
        cites = derive_document_citations("see p. 2", docs)
        assert len(cites) == 1
        assert cites[0]["document_uuid"] == "a"

    def test_a_document_without_page_markers_produces_nothing(self):
        assert derive_document_citations("see p. 2", [_doc(marked=False)]) == []

    def test_a_page_outside_the_document_is_ignored(self):
        """A hallucinated page number must not mint a chip that opens nothing."""
        assert derive_document_citations("see p. 9", [_doc()]) == []

    def test_no_page_references_produce_nothing(self):
        assert derive_document_citations("No citation here.", [_doc()]) == []

    def test_no_documents_produce_nothing(self):
        assert derive_document_citations("see p. 2", []) == []


class TestRetrievalThisTurn:
    """A knowledge-base or web lookup this turn supplies passages of its own,
    so a bare "p. 2" may cite one of those, not the one attached PDF."""

    def test_a_title_with_spaces_is_a_known_file(self):
        spaced = _doc(uuid="spaced")
        spaced.title = "Budget Justification FY25.pdf"
        other = _doc(uuid="other")
        answer = "Letters of commitment are due Oct 5, 2026 (Budget Justification FY25.pdf, p. 2)."
        cites = derive_document_citations(answer, [spaced, other])
        assert [(c["document_uuid"], c["page"]) for c in cites] == [("spaced", 2)]

    def test_named_only_drops_a_bare_page_but_keeps_a_named_one(self):
        bare = "Letters of commitment are due Oct 5, 2026 (p. 2)."
        named = "Letters of commitment are due Oct 5, 2026 (Proposal.pdf, p. 2)."
        assert derive_document_citations(bare, [_doc()], named_only=True) == []
        assert [c["page"] for c in derive_document_citations(named, [_doc()], named_only=True)] == [2]

    @staticmethod
    async def _stream(monkeypatch, tool_name, citation, answer="Letters of commitment are due Oct 5, 2026 (p. 2).",
                      validator=None):
        """Stream one reply about the attached PDF after one retrieval tool call."""
        import json
        from types import SimpleNamespace as NS

        from pydantic_ai import Agent, RunContext, Tool
        from pydantic_ai.models.function import DeltaToolCall, FunctionModel

        from app.services import chat_service as chat

        doc = _doc()
        doc.extension, doc.task_status, doc.extraction_nonletter_ratio = ".pdf", "complete", 0.0
        doc.classification, doc.num_pages = "unrestricted", 2
        monkeypatch.setattr(chat, "SmartDocument", SimpleNamespace(
            uuid="uuid", find_one=AsyncMock(return_value=doc),
        ))
        seen_deps: list = []

        async def retrieve(ctx: RunContext) -> dict:
            seen_deps.append(ctx.deps)
            ctx.deps.citation_annotations[ctx.tool_call_id] = [citation]
            return {"results": [{"text": "Letters of commitment are due Oct 5, 2026."}]}

        async def respond(messages, info):
            searched = any(
                getattr(part, "tool_name", None) == tool_name
                for message in messages for part in getattr(message, "parts", ())
            )
            if not searched:
                yield {0: DeltaToolCall(name=tool_name, json_args="{}")}
            else:
                for character in answer:
                    yield character

        agent = Agent(
            FunctionModel(stream_function=respond),
            deps_type=object,
            tools=[Tool(retrieve, takes_ctx=True, name=tool_name)],
        )
        if validator is not None:
            agent.output_validator(validator)
        # chat_harness.run fixes document_uuids to []; call the stream itself.
        monkeypatch.setattr(chat, "create_agentic_chat_agent", lambda *a, **k: agent)
        chunks = [json.loads(chunk) async for chunk in chat.chat_stream(
            "When are letters of commitment due?", [doc.uuid], "conversation", "user",
            user=NS(current_team=None, organization_id=None), team_access=NS(),
        )]
        assert not [c for c in chunks if c["kind"] == "error"]
        sources = [s for c in chunks if c["kind"] == "sources" for s in c["sources"]]
        return doc, sources, seen_deps[0]

    async def test_a_kb_search_this_turn_stops_a_bare_page_becoming_an_attachment_chip(
        self, chat_harness, monkeypatch,
    ):
        doc, sources, deps = await self._stream(monkeypatch, "search_knowledge_base", {
            "ref": 1, "document_title": "Award Terms.pdf", "page": 2,
            "content_preview": "Letters of commitment are due Oct 5, 2026.",
        })
        assert sources and all(s.get("document_uuid") != doc.uuid for s in sources)
        # The popped chips stay available to output validation on deps.
        assert [c["document_title"] for c in deps.streamed_kb_citations] == ["Award Terms.pdf"]
        assert deps.citation_annotations == {}

    async def test_an_output_validator_sees_a_kb_passage_the_stream_already_popped(
        self, chat_harness, monkeypatch,
    ):
        """The final answer checks run after the stream has emitted (and
        popped) the search's chips; they still see its passage as a source."""
        from pydantic_ai import RunContext

        from app.services.answer_sources import kb_evidence_texts

        seen: list[list[str]] = []

        def record(ctx: RunContext, output: str) -> str:
            if not ctx.partial_output:
                seen.append(kb_evidence_texts(ctx.deps))
            return output

        await self._stream(monkeypatch, "search_knowledge_base", {
            "ref": 1, "document_title": "Award Terms.pdf", "page": 2,
            "content_preview": "Letters of commitment are due Oct 5, 2026.",
        }, validator=record)
        assert seen and "Letters of commitment are due Oct 5, 2026." in seen[-1]

    async def test_a_web_result_without_pages_keeps_the_attachment_page_chip(
        self, chat_harness, monkeypatch,
    ):
        doc, sources, _deps = await self._stream(monkeypatch, "web_search", {
            "document_title": "nsf.gov", "url": "https://nsf.gov/letters", "page": None,
            "content_preview": "Letters of commitment",
        })
        assert [(s.get("document_uuid"), s.get("page")) for s in sources if s.get("document_uuid")] == [(doc.uuid, 2)]

    async def test_a_kb_sheet_this_turn_does_not_become_a_sheet_chip_on_an_attached_workbook(
        self, chat_harness, monkeypatch,
    ):
        """A KB spreadsheet and an attached workbook both have a Budget sheet."""
        from tests.test_chat_sheet_citations import _sheets_workbook

        book = _sheets_workbook(("Budget", [("Travel", 9000)]))
        answer = "The Budget sheet lists Travel $9,000."
        assert derive_document_citations(answer, [book], named_only=True) == []
        named = "The Budget sheet in budget.xlsx lists Travel $9,000."
        assert [c["sheet"] for c in derive_document_citations(named, [book], named_only=True)] == ["Budget"]
        assert [c["sheet"] for c in derive_document_citations(answer, [book])] == ["Budget"]

    def test_a_kb_turn_keeps_a_sheet_chip_named_by_a_long_workbooks_shortened_tail(self):
        """The model saw "NSF-Collaborativ…cation-year-1.xlsx" and repeats its tail."""
        from tests.test_chat_sheet_citations import _sheets_workbook

        book = _sheets_workbook(("Year 1", [("Travel", 9000)]))
        book.title = "NSF-Collaborative-Research-Budget-Justification-year-1.xlsx"
        answer = "The Year 1 sheet in …cation-year-1.xlsx lists Travel $9,000."
        assert [c["sheet"] for c in derive_document_citations(answer, [book], named_only=True)] == ["Year 1"]
