"""Tests for app.services.chat_tools — agentic chat tool functions.

Tests verify authorization logic, result structure, and edge cases
using mocked dependencies and database queries.
"""

from dataclasses import dataclass, field
from unittest.mock import ANY, AsyncMock, MagicMock, patch
import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


class _AlwaysEqual:
    """Compares equal to any value — so the pre-approved confirmation entry
    matches whatever action fingerprint a write tool computes."""

    def __eq__(self, other):
        return True

    def __hash__(self):
        return 0


class _ArmedAny(dict):
    """A pending-confirmation entry that matches any action and reads as if it
    were armed on an earlier turn (``turn`` = -1)."""

    def get(self, key, default=None):
        if key == "fp":
            return _AlwaysEqual()
        if key == "turn":
            return -1
        return default


class _PreApprovedConversation:
    """Test seam for chat_tools._confirm_gate.

    These tests exercise tool *behavior*, not the confirmation handshake, so the
    conversation always presents one pre-approved entry: a single
    ``confirmed=True`` call executes (as if the user had approved on a prior
    turn), while a ``confirmed=False`` call still returns the preview. The gate's
    actual same-turn / cross-turn enforcement is covered in
    test_chat_security_hardening.py.
    """

    messages: list = []

    @property
    def pending_confirmations(self):
        return [_ArmedAny()]

    @pending_confirmations.setter
    def pending_confirmations(self, value):
        pass  # always pre-approved; ignore arm/clear writes

    async def save(self):
        pass


def _make_deps(**overrides):
    """Build a minimal AgenticChatDeps-like object for testing."""

    @dataclass
    class FakeDeps:
        user: MagicMock = field(default_factory=lambda: MagicMock(user_id="user1"))
        user_id: str = "user1"
        team_id: str | None = "team1"
        team_access: MagicMock = field(default_factory=MagicMock)
        organization_id: str | None = None
        system_config_doc: dict = field(default_factory=dict)
        model_name: str = "gpt-4o-mini"
        context_document_uuids: list = field(default_factory=list)
        active_kb_uuid: str | None = None
        active_project_uuid: str | None = None
        quality_annotations: dict = field(default_factory=dict)
        citation_annotations: dict = field(default_factory=dict)
        kb_snippet_ref: int = 0
        conversation: object = field(default_factory=_PreApprovedConversation)
        turn_marker: int = 5

    deps = FakeDeps(**{k: v for k, v in overrides.items() if k in FakeDeps.__dataclass_fields__})
    return deps


def _make_context(**overrides):
    """Build a fake RunContext wrapping deps."""
    ctx = MagicMock()
    ctx.deps = _make_deps(**overrides)
    return ctx


def _make_doc(**kwargs):
    """Build a fake SmartDocument."""
    doc = MagicMock()
    doc.uuid = kwargs.get("uuid", "doc-1")
    doc.title = kwargs.get("title", "Test Doc")
    doc.extension = kwargs.get("extension", ".pdf")
    doc.num_pages = kwargs.get("num_pages", 5)
    doc.classification = kwargs.get("classification", "unrestricted")
    doc.folder = kwargs.get("folder", None)
    doc.team_id = kwargs.get("team_id", "team1")
    doc.user_id = kwargs.get("user_id", "user1")
    doc.raw_text = kwargs.get("raw_text", "Sample document text.")
    doc.soft_deleted = kwargs.get("soft_deleted", False)
    doc.created_at = MagicMock(isoformat=MagicMock(return_value="2026-01-01T00:00:00"))
    return doc


# ---------------------------------------------------------------------------
# search_documents
# ---------------------------------------------------------------------------


class TestWordsToRegex:
    def test_single_word(self):
        from app.services.chat_tools import _words_to_regex

        assert _words_to_regex("composer") == "composer"

    def test_multi_word(self):
        from app.services.chat_tools import _words_to_regex
        import re

        pattern = _words_to_regex("composer agreement")
        # Should match a title where both words appear (any order, any separator)
        assert re.search(pattern, "Composer-Performer_Agreement_copy_4.pdf", re.IGNORECASE)
        assert re.search(pattern, "Agreement for Composer", re.IGNORECASE)
        # Should NOT match if one word is missing
        assert not re.search(pattern, "Composer-Performer_copy_4.pdf", re.IGNORECASE)

    def test_multi_word_across_newlines(self):
        from app.services.chat_tools import _words_to_regex
        import re

        pattern = _words_to_regex("composer performance agreement")
        raw_text = (
            "Composer-Performer Agreement\n"
            "Performance Date & Time: 4.29.26 at 7:30pm\n"
            "Performance Venue: Haddock"
        )
        assert re.search(pattern, raw_text, re.IGNORECASE)

    def test_empty_query(self):
        from app.services.chat_tools import _words_to_regex

        assert _words_to_regex("") == ""

    def test_special_characters_escaped(self):
        from app.services.chat_tools import _words_to_regex
        import re

        # Use a quoted phrase so punctuation survives tokenization
        pattern = _words_to_regex('"a.b" copy')
        assert re.search(pattern, "a.b copy_2", re.IGNORECASE)
        # The dot should be escaped, not match any character
        assert not re.search(pattern, "axb copy_2", re.IGNORECASE)


class TestSearchDocuments:
    @pytest.mark.asyncio
    async def test_returns_matching_docs(self):
        from app.services.chat_tools import search_documents

        doc = _make_doc()
        ctx = _make_context()

        with patch("app.services.chat_tools.SmartDocument") as MockDoc:
            mock_query = AsyncMock(return_value=[doc])
            MockDoc.find.return_value.sort.return_value.limit.return_value.to_list = mock_query

            result = await search_documents(ctx, "Test")

        assert len(result) == 1
        assert result[0]["uuid"] == "doc-1"
        assert result[0]["title"] == "Test Doc"

    @pytest.mark.asyncio
    async def test_default_query_searches_title_only(self):
        """Default (search_content=False) should match title only — raw_text
        scans on a non-indexed field are expensive and will time out on
        large workspaces."""
        from app.services.chat_tools import search_documents

        ctx = _make_context()
        with patch("app.services.chat_tools.SmartDocument") as MockDoc:
            chain = MockDoc.find.return_value.sort.return_value.limit.return_value
            chain.to_list = AsyncMock(return_value=[])
            chain.project.return_value.to_list = AsyncMock(return_value=[])
            await search_documents(ctx, "composer agreement")

        # The first find is the title search; a second one gathers "did you mean" titles.
        call_args = MockDoc.find.call_args_list[0][0][0]
        assert "$and" in call_args
        text_filter = call_args["$and"][2]
        assert "title" in text_filter
        assert "$or" not in text_filter

    @pytest.mark.asyncio
    async def test_search_content_expands_to_raw_text(self):
        """search_content=True opts in to the full-scan $or across title
        and raw_text."""
        from app.services.chat_tools import search_documents

        ctx = _make_context()
        with patch("app.services.chat_tools.SmartDocument") as MockDoc:
            chain = MockDoc.find.return_value.sort.return_value.limit.return_value
            chain.to_list = AsyncMock(return_value=[])
            chain.project.return_value.to_list = AsyncMock(return_value=[])
            await search_documents(ctx, "composer agreement", search_content=True)

        # The first find is the title search; a second one gathers "did you mean" titles.
        call_args = MockDoc.find.call_args_list[0][0][0]
        text_filter = call_args["$and"][2]
        assert "$or" in text_filter
        fields = {list(c.keys())[0] for c in text_filter["$or"]}
        assert fields == {"title", "raw_text"}

    @pytest.mark.asyncio
    async def test_empty_query_returns_results(self):
        from app.services.chat_tools import search_documents

        ctx = _make_context()
        with patch("app.services.chat_tools.SmartDocument") as MockDoc:
            MockDoc.find.return_value.sort.return_value.limit.return_value.to_list = AsyncMock(return_value=[])
            result = await search_documents(ctx, "")

        assert result == []

    @pytest.mark.asyncio
    async def test_typo_suggests_close_titles(self):
        """A one-character typo matched nothing and the model told the user
        the file didn't exist. The miss now carries the closest titles."""
        from app.services.chat_tools import _TitleRow, search_documents

        ctx = _make_context()
        rows = [
            _TitleRow(uuid="d1", title="nih-r01-neuroscience.pdf"),
            _TitleRow(uuid="d2", title="NSF CAREER budget.xlsx"),
        ]
        with patch("app.services.chat_tools.SmartDocument") as MockDoc:
            chain = MockDoc.find.return_value.sort.return_value.limit.return_value
            chain.to_list = AsyncMock(return_value=[])
            chain.project.return_value.to_list = AsyncMock(return_value=rows)
            result = await search_documents(ctx, "nih-ro1-neuroscience.pdf")

        assert result["documents"] == []
        assert result["did_you_mean"] == [{"uuid": "d1", "title": "nih-r01-neuroscience.pdf"}]
        assert "search for it again" in result["assistant_instruction"]
        # The suggestion pool keeps the owner scope.
        assert MockDoc.find.call_args_list[1][0][0]["$and"][0] == MockDoc.find.call_args_list[0][0][0]["$and"][0]

    @pytest.mark.asyncio
    async def test_no_close_title_says_so(self):
        from app.services.chat_tools import _TitleRow, search_documents

        ctx = _make_context()
        with patch("app.services.chat_tools.SmartDocument") as MockDoc:
            chain = MockDoc.find.return_value.sort.return_value.limit.return_value
            chain.to_list = AsyncMock(return_value=[])
            chain.project.return_value.to_list = AsyncMock(
                return_value=[_TitleRow(uuid="d2", title="NSF CAREER budget.xlsx")],
            )
            result = await search_documents(ctx, "nih-ro1-neuroscience.pdf")

        assert result["did_you_mean"] == []
        assert "nothing is close" in result["assistant_instruction"]


class TestClosestTitles:
    def test_typo_in_one_word_of_a_short_query(self):
        from app.services.chat_tools import _TitleRow, _closest_titles

        rows = [_TitleRow(uuid="d1", title="FY25 Budget Justification.docx")]
        assert [r["uuid"] for r in _closest_titles("budgte justification", rows)] == ["d1"]

    def test_unrelated_titles_are_not_suggested(self):
        from app.services.chat_tools import _TitleRow, _closest_titles

        rows = [_TitleRow(uuid="d1", title="Composer-Performer Agreement.pdf")]
        assert _closest_titles("nih-ro1-neuroscience", rows) == []


# ---------------------------------------------------------------------------
# list_knowledge_bases
# ---------------------------------------------------------------------------


class TestListKnowledgeBases:
    # Group counts run against a real database in
    # tests/integration/test_tier2_services.py::TestChatListKnowledgeBasesWithRealDB.
    @pytest.mark.asyncio
    async def test_rejects_unknown_scope(self):
        from app.services.chat_tools import list_knowledge_bases

        result = await list_knowledge_bases(_make_context(), scope="everyone")

        assert "Unknown scope" in result["error"]
        assert "mine" in result["error"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("has_timestamp", [True, False])
    async def test_a_ready_kb_with_a_failed_source_says_so(self, has_timestamp):
        """Support ticket: chat called "Subaward Policies" "ready with 4 sources
        indexed" while its card read "3 of 4 sources ready · 1 needs attention".
        """
        import datetime
        from types import SimpleNamespace

        from app.services.chat_tools import _add_source_health, _kb_entry

        subaward = SimpleNamespace(
            uuid="kb-sub", title="Subaward Policies", description="", status="ready",
            total_sources=4, sources_ready=3, sources_failed=1, total_chunks=212,
        )
        clean = SimpleNamespace(
            uuid="kb-ok", title="Effort", description="", status="ready",
            total_sources=2, sources_ready=2, sources_failed=0, total_chunks=40,
        )
        # A KB that is both mine and shared with the team is listed twice.
        entries = [_kb_entry(subaward, "mine"), _kb_entry(subaward, "team"), _kb_entry(clean, "mine")]
        manifest = [
            {"name": "2 CFR 200.331", "status": "ready", "error": ""},
            {"name": "FDP Subaward Forms", "status": "error", "error": "HTTP 403 Forbidden"},
        ]
        validated = SimpleNamespace(at=datetime.datetime(2026, 10, 2, 15, 0) if has_timestamp else None)
        with patch("app.services.knowledge_service.get_kb_manifest", AsyncMock(return_value=manifest)) as get_manifest, \
             patch("app.routers.knowledge._latest_runs_by_kb", AsyncMock(return_value={"kb-ok": validated})):
            await _add_source_health(entries)

        get_manifest.assert_awaited_once_with("kb-sub")
        for entry in entries[:2]:
            assert (entry["sources_ready"], entry["total_sources"]) == (3, 4)
            assert entry["failed_sources"] == [{"name": "FDP Subaward Forms", "reason": "HTTP 403 Forbidden"}]
            assert entry["last_validated"] is None
        assert "failed_sources" not in entries[2]
        assert entries[2]["last_validated"] == ("2026-10-02" if has_timestamp else None)

    @pytest.mark.asyncio
    async def test_a_ready_kb_with_a_held_page_names_it(self):
        """#1025 holds a fetched page with hidden or AI-addressed text instead
        of embedding it. Its KB settles "ready" with no failure counted, so
        chat described it as healthy and never mentioned the page waiting on
        the user."""
        from types import SimpleNamespace

        from app.services.chat_tools import _add_source_health, _kb_entry

        kb = SimpleNamespace(
            uuid="kb-fcoi", title="FCOI", description="", status="ready",
            total_sources=3, sources_ready=2, sources_failed=0, total_chunks=90,
        )
        entries = [_kb_entry(kb, "mine")]
        reason = "This page has text hidden from readers that addresses an AI system."
        manifest = [
            {"name": "42 CFR 50.604", "status": "ready", "error": ""},
            {"name": "FCOI FAQ", "status": "held", "error": reason},
        ]
        with patch("app.services.knowledge_service.get_kb_manifest", AsyncMock(return_value=manifest)), \
             patch("app.routers.knowledge._latest_runs_by_kb", AsyncMock(return_value={})):
            await _add_source_health(entries)

        assert entries[0]["held_sources"] == [{"name": "FCOI FAQ", "reason": reason}]
        assert "failed_sources" not in entries[0]


# ---------------------------------------------------------------------------
# get_document_text
# ---------------------------------------------------------------------------


class TestGetDocumentText:
    @pytest.mark.asyncio
    async def test_returns_text(self):
        from app.services.chat_tools import get_document_text

        doc = _make_doc(raw_text="Hello world content")
        ctx = _make_context()

        with patch("app.services.chat_tools.SmartDocument") as MockDoc:
            MockDoc.find_one = AsyncMock(return_value=doc)
            result = await get_document_text(ctx, "doc-1")

        assert result["title"] == "Test Doc"
        assert "Hello world" in result["text"]
        assert result["truncated"] is False

    @pytest.mark.asyncio
    async def test_not_found(self):
        from app.services.chat_tools import get_document_text

        ctx = _make_context()
        with patch("app.services.chat_tools.SmartDocument") as MockDoc:
            MockDoc.find_one = AsyncMock(return_value=None)
            result = await get_document_text(ctx, "nonexistent")

        assert "error" in result

    @pytest.mark.asyncio
    async def test_unauthorized_different_team(self):
        from app.services.chat_tools import get_document_text

        doc = _make_doc(team_id="other-team", user_id="other-user")
        ctx = _make_context(team_id="team1", user_id="user1")

        with patch("app.services.chat_tools.SmartDocument") as MockDoc:
            MockDoc.find_one = AsyncMock(return_value=doc)
            result = await get_document_text(ctx, "doc-1")

        assert "error" in result
        assert "access" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_truncation(self):
        from app.services.chat_tools import get_document_text

        doc = _make_doc(raw_text="x" * 50000)
        ctx = _make_context()

        with patch("app.services.chat_tools.SmartDocument") as MockDoc:
            MockDoc.find_one = AsyncMock(return_value=doc)
            result = await get_document_text(ctx, "doc-1")

        assert result["truncated"] is True
        assert result["total_chars"] == 50000
        assert len(result["text"]) == 30000


# ---------------------------------------------------------------------------
# get_quality_info
# ---------------------------------------------------------------------------


class TestGetQualityInfo:
    @pytest.mark.asyncio
    async def test_returns_validation_data(self):
        from app.services.chat_tools import get_quality_info

        run = MagicMock()
        run.score = 87.5
        run.accuracy = 0.9
        run.consistency = 0.85
        run.grade = "B"
        run.num_test_cases = 5
        run.num_runs = 3
        run.created_at = MagicMock(isoformat=MagicMock(return_value="2026-01-01"))
        run.score_breakdown = {"raw_score": 87.5}

        ctx = _make_context()
        with patch("app.services.chat_tools.ValidationRun") as MockVR, \
             patch("app.services.chat_tools.QualityAlert") as MockQA:
            MockVR.find.return_value.sort.return_value.first_or_none = AsyncMock(return_value=run)
            MockQA.find.return_value.sort.return_value.limit.return_value.to_list = AsyncMock(return_value=[])
            result = await get_quality_info(ctx, "search_set", "ss-1")

        assert result["score"] == 87.5
        assert result["accuracy"] == 0.9
        assert result["active_alerts"] == []

    @pytest.mark.asyncio
    async def test_no_validation_runs(self):
        from app.services.chat_tools import get_quality_info

        ctx = _make_context()
        with patch("app.services.chat_tools.ValidationRun") as MockVR, \
             patch("app.services.chat_tools.QualityAlert") as MockQA:
            MockVR.find.return_value.sort.return_value.first_or_none = AsyncMock(return_value=None)
            MockQA.find.return_value.sort.return_value.limit.return_value.to_list = AsyncMock(return_value=[])
            result = await get_quality_info(ctx, "search_set", "ss-1")

        assert result["score"] is None
        assert "No validation runs" in result["note"]


# ---------------------------------------------------------------------------
# run_extraction
# ---------------------------------------------------------------------------


class TestRunExtraction:
    @pytest.mark.asyncio
    async def test_not_found(self):
        from app.services.chat_tools import run_extraction

        ctx = _make_context()
        with patch("app.services.chat_tools.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=None)
            MockSS.find.return_value.limit.return_value.to_list = AsyncMock(return_value=[])
            result = await run_extraction(ctx, "nonexistent", ["doc-1"])

        assert "error" in result

    @pytest.mark.asyncio
    async def test_exact_unique_title_resolves_without_a_failed_title_uuid_call(self):
        from app.services import chat_tools

        ss = MagicMock(uuid="ss-1", title="NIHAwardExtract", verified=True, set_type="extraction")
        ctx = _make_context()
        with patch("app.services.chat_tools.SearchSet") as MockSS, \
             patch("app.services.chat_tools._execute_extraction", AsyncMock(return_value={"status": "ok"})) as execute:
            MockSS.find_one = AsyncMock(return_value=None)
            MockSS.find.return_value.limit.return_value.to_list = AsyncMock(return_value=[ss])
            result = await chat_tools.run_extraction(ctx, "NIHAwardExtract", ["doc-1"])

        assert result == {"status": "ok"}
        execute.assert_awaited_once_with(ctx, ss, ["doc-1"])

    @pytest.mark.asyncio
    async def test_duplicate_titles_require_uuid(self):
        from app.services.chat_tools import run_extraction

        ctx = _make_context()
        with patch("app.services.chat_tools.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=None)
            MockSS.find.return_value.limit.return_value.to_list = AsyncMock(return_value=[MagicMock(), MagicMock()])
            result = await run_extraction(ctx, "Duplicate title", ["doc-1"])

        assert "not found" in result["error"]

    @staticmethod
    def _library(*sets):
        """SearchSet.find over *sets*, honouring the title and $or filter."""
        def matches(ss, query):
            for key, value in query.items():
                if key == "$or":
                    if not any(matches(ss, option) for option in value):
                        return False
                elif getattr(ss, key, None) != value:
                    return False
            return True

        def find(query):
            found = [ss for ss in sets if matches(ss, query)]
            cursor = MagicMock()
            cursor.limit.return_value.to_list = AsyncMock(side_effect=lambda: found[:2])
            return cursor
        return find

    @staticmethod
    def _set(uuid, user_id, team_id="other-team", verified=False):
        return MagicMock(uuid=uuid, title="Budget Fields", user_id=user_id, team_id=team_id,
                         verified=verified, set_type="extraction")

    @pytest.mark.asyncio
    async def test_someone_elses_private_template_does_not_block_your_same_titled_one(self):
        from app.services import chat_tools

        mine = self._set("mine", "user1")
        theirs = self._set("theirs", "other-user")
        ctx = _make_context(team_id="team1", user_id="user1")
        with patch("app.services.chat_tools.SearchSet") as MockSS, \
             patch("app.services.chat_tools._execute_extraction", AsyncMock(return_value={"status": "ok"})) as execute:
            MockSS.find_one = AsyncMock(return_value=None)
            MockSS.find.side_effect = self._library(theirs, mine)
            result = await chat_tools.run_extraction(ctx, "Budget Fields", ["doc-1"])

        assert result == {"status": "ok"}
        execute.assert_awaited_once_with(ctx, mine, ["doc-1"])

    @pytest.mark.asyncio
    async def test_a_private_template_title_you_cannot_open_reads_as_not_found(self):
        from app.services import chat_tools

        ctx = _make_context(team_id="team1", user_id="user1")
        with patch("app.services.chat_tools.SearchSet") as MockSS, \
             patch("app.services.chat_tools._execute_extraction", AsyncMock()) as execute:
            MockSS.find_one = AsyncMock(return_value=None)
            MockSS.find.side_effect = self._library(self._set("theirs", "other-user"))
            result = await chat_tools.run_extraction(ctx, "Budget Fields", ["doc-1"])

        assert "not found" in result["error"]
        assert "access" not in result["error"].lower()
        execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_team_or_verified_template_title_still_resolves(self):
        from app.services import chat_tools

        for ss in (self._set("team", "other-user", team_id="team1"), self._set("lib", "other-user", verified=True)):
            ctx = _make_context(team_id="team1", user_id="user1")
            with patch("app.services.chat_tools.SearchSet") as MockSS, \
                 patch("app.services.chat_tools._execute_extraction", AsyncMock(return_value={"status": "ok"})) as execute:
                MockSS.find_one = AsyncMock(return_value=None)
                MockSS.find.side_effect = self._library(ss)
                assert await chat_tools.run_extraction(ctx, "Budget Fields", ["doc-1"]) == {"status": "ok"}
            execute.assert_awaited_once_with(ctx, ss, ["doc-1"])

    @pytest.mark.asyncio
    async def test_unauthorized(self):
        from app.services.chat_tools import run_extraction

        ss = MagicMock()
        ss.uuid = "ss-1"
        ss.verified = False
        ss.user_id = "other-user"
        ss.team_id = "other-team"

        ctx = _make_context(team_id="team1", user_id="user1")
        with patch("app.services.chat_tools.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=ss)
            result = await run_extraction(ctx, "ss-1", ["doc-1"])

        assert "error" in result
        assert "access" in result["error"].lower()


# ---------------------------------------------------------------------------
# create_knowledge_base
# ---------------------------------------------------------------------------


class TestCreateKnowledgeBase:
    @pytest.mark.asyncio
    async def test_preview_without_confirmation(self):
        from app.services.chat_tools import create_knowledge_base

        ctx = _make_context()
        result = await create_knowledge_base(ctx, "My New KB", "Desc", confirmed=False)

        assert result["needs_confirmation"] is True
        assert "My New KB" in result["preview"]

    @pytest.mark.asyncio
    async def test_creates_kb_when_confirmed(self):
        from app.services.chat_tools import create_knowledge_base

        fake_kb = MagicMock()
        fake_kb.uuid = "new-kb"
        fake_kb.title = "My New KB"
        fake_kb.description = "Desc"
        fake_kb.status = "empty"

        ctx = _make_context()
        with patch("app.services.knowledge_service.create_knowledge_base", new_callable=AsyncMock, return_value=fake_kb):
            result = await create_knowledge_base(ctx, "My New KB", "Desc", confirmed=True)

        assert result["uuid"] == "new-kb"
        assert "created" in result["message"].lower()


# ---------------------------------------------------------------------------
# run_workflow
# ---------------------------------------------------------------------------


class TestRunWorkflow:
    @pytest.mark.asyncio
    async def test_explicit_prohibition_returns_no_preview_or_run(self):
        from app.services.chat_tools import run_workflow

        ctx = _make_context()
        ctx.deps.user_message = "Use NIHAwardExtract only. Do not run a workflow."
        with patch("app.services.chat_tools.Workflow") as MockWF:
            result = await run_workflow(ctx, "wf-1", ["doc-1"], confirmed=False)
        assert "explicitly asked not to run a workflow" in result["error"]
        assert "needs_confirmation" not in result
        MockWF.get.assert_not_called()

    @pytest.mark.asyncio
    async def test_exact_workflow_title_resolves_before_preview(self):
        from app.services.chat_tools import run_workflow

        wf = MagicMock()
        wf.name = "Proposal Readiness Review"
        wf.verified = True
        wf.input_config = {"trigger_type": "documents"}
        ctx = _make_context()
        with patch("app.services.chat_tools.Workflow") as MockWF:
            MockWF.get.side_effect = TypeError("not an object id")
            MockWF.find.return_value.limit.return_value.to_list = AsyncMock(return_value=[wf])
            result = await run_workflow(ctx, wf.name, ["doc-1"], confirmed=False)
        assert "not found" not in result
        assert result["needs_confirmation"] is True
        assert "Proposal Readiness Review" in result["preview"]

    @pytest.mark.asyncio
    async def test_preview_without_confirmation(self):
        from app.services.chat_tools import run_workflow

        ctx = _make_context()
        wf = MagicMock()
        wf.name = "My Workflow"
        with patch("app.services.chat_tools.Workflow") as MockWF:
            MockWF.get = AsyncMock(return_value=wf)
            result = await run_workflow(ctx, "wf-1", ["doc-1"], confirmed=False)

        assert result["needs_confirmation"] is True
        assert "My Workflow" in result["preview"]

    @pytest.mark.asyncio
    async def test_returns_session_id_when_confirmed(self):
        from app.services.chat_tools import run_workflow

        ctx = _make_context()
        wf = MagicMock()
        wf.name = "My Workflow"
        wf.verified = False
        wf.user_id = "user1"
        wf.team_id = "team1"
        with patch("app.services.chat_tools.Workflow") as MockWF, \
             patch("app.services.workflow_service.run_workflow", new_callable=AsyncMock, return_value="session-123"):
            MockWF.get = AsyncMock(return_value=wf)
            result = await run_workflow(ctx, "wf-1", ["doc-1"], confirmed=True)

        assert result["session_id"] == "session-123"
        assert result["status"] == "running"

    @pytest.mark.asyncio
    async def test_handles_error_when_confirmed(self):
        from app.services.chat_tools import run_workflow

        ctx = _make_context()
        wf = MagicMock()
        wf.name = "Error Workflow"
        wf.verified = False
        wf.user_id = "user1"
        wf.team_id = "team1"
        with patch("app.services.chat_tools.Workflow") as MockWF, \
             patch("app.services.workflow_service.run_workflow", new_callable=AsyncMock, side_effect=ValueError("Workflow not found")):
            MockWF.get = AsyncMock(return_value=wf)
            result = await run_workflow(ctx, "nonexistent", ["doc-1"], confirmed=True)

        assert "error" in result
        assert "not found" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_text_input_creates_temp_doc_and_runs(self):
        from app.services.chat_tools import run_workflow

        ctx = _make_context()
        wf = MagicMock()
        wf.name = "Bed Flow"
        wf.verified = False
        wf.user_id = "user1"
        wf.team_id = "team1"
        wf.input_config = {"trigger_type": "text_input"}
        with patch("app.services.chat_tools.Workflow") as MockWF, \
             patch("app.services.workflow_service.create_temp_documents_from_text", new_callable=AsyncMock, return_value=["TMP1"]) as mock_temp, \
             patch("app.services.workflow_service.run_workflow", new_callable=AsyncMock, return_value="session-ti") as mock_run:
            MockWF.get = AsyncMock(return_value=wf)
            result = await run_workflow(ctx, "wf-1", text_input="Bed 2", confirmed=True)

        assert result["session_id"] == "session-ti"
        # Typed text became a temp document fed into the run.
        mock_temp.assert_awaited_once()
        assert "TMP1" in mock_run.await_args.kwargs["document_uuids"]

    @pytest.mark.asyncio
    async def test_text_input_required_when_missing(self):
        from app.services.chat_tools import run_workflow

        ctx = _make_context()
        wf = MagicMock()
        wf.name = "Bed Flow"
        wf.verified = False
        wf.user_id = "user1"
        wf.team_id = "team1"
        wf.input_config = {"trigger_type": "text_input"}
        with patch("app.services.chat_tools.Workflow") as MockWF:
            MockWF.get = AsyncMock(return_value=wf)
            result = await run_workflow(ctx, "wf-1", confirmed=False)

        assert "error" in result
        assert "text input" in result["error"].lower()


# ---------------------------------------------------------------------------
# get_workflow_status
# ---------------------------------------------------------------------------


class TestGetWorkflowStatus:
    @pytest.mark.asyncio
    async def test_completed_workflow(self):
        from app.services.chat_tools import get_workflow_status

        status_data = {
            "status": "completed",
            "num_steps_completed": 3,
            "num_steps_total": 3,
            "current_step_name": None,
            "current_step_detail": None,
            "current_step_preview": None,
            "final_output": {"output": "Final result text"},
            "steps_output": {},
            "approval_request_id": None,
        }

        ctx = _make_context()
        with patch("app.services.workflow_service.get_workflow_status", new_callable=AsyncMock, return_value=status_data):
            result = await get_workflow_status(ctx, "session-123")

        assert result["status"] == "completed"
        assert result["output"] == "Final result text"

    @pytest.mark.asyncio
    async def test_not_found(self):
        from app.services.chat_tools import get_workflow_status

        ctx = _make_context()
        with patch("app.services.workflow_service.get_workflow_status", new_callable=AsyncMock, return_value=None):
            result = await get_workflow_status(ctx, "nonexistent")

        assert "error" in result

    @pytest.mark.asyncio
    async def test_paused_workflow(self):
        from app.services.chat_tools import get_workflow_status

        status_data = {
            "status": "paused",
            "num_steps_completed": 1,
            "num_steps_total": 3,
            "current_step_name": "Approval",
            "current_step_detail": None,
            "current_step_preview": None,
            "final_output": None,
            "steps_output": {},
            "approval_request_id": "apr-1",
        }

        ctx = _make_context()
        with patch("app.services.workflow_service.get_workflow_status", new_callable=AsyncMock, return_value=status_data):
            result = await get_workflow_status(ctx, "session-123")

        assert result["status"] == "paused"
        assert result["approval_request_id"] == "apr-1"
        assert "approval" in result["message"].lower()

    @pytest.mark.asyncio
    async def test_pending_approval_is_waiting_not_running(self):
        """The engine parks a gated run at "pending_approval" — chat must
        report it as waiting for approval, with the counts the run card shows."""
        from app.services.chat_tools import get_workflow_status

        status_data = {
            "status": "pending_approval",
            "num_steps_completed": 1,
            "num_steps_total": 2,
            "current_step_name": "Approval",
            "current_step_detail": "Waiting for human review",
            "current_step_preview": None,
            "final_output": None,
            "steps_output": {},
            "approval_request_id": "apr-1",
        }

        ctx = _make_context()
        with patch("app.services.workflow_service.get_workflow_status", new_callable=AsyncMock, return_value=status_data):
            result = await get_workflow_status(ctx, "session-123")

        assert result["awaiting_approval"] is True
        assert result["approval_request_id"] == "apr-1"
        assert result["progress"] == "1 of 2 steps completed"
        assert "NOT running" in result["message"]
        assert 'session_id="session-123"' in result["message"]

    @pytest.mark.asyncio
    async def test_running_never_promises_a_notification(self):
        from app.services.chat_tools import get_workflow_status

        status_data = {
            "status": "running", "num_steps_completed": 0, "num_steps_total": 2,
            "current_step_name": "Extract", "current_step_detail": None,
            "current_step_preview": None, "final_output": None, "steps_output": {},
            "approval_request_id": None,
        }
        ctx = _make_context()
        with patch("app.services.workflow_service.get_workflow_status", new_callable=AsyncMock, return_value=status_data):
            result = await get_workflow_status(ctx, "session-123", wait=False)

        assert "awaiting_approval" not in result
        assert "can't notify" in result["message"]


# ---------------------------------------------------------------------------
# list_folders
# ---------------------------------------------------------------------------


class TestListFolders:
    @pytest.mark.asyncio
    async def test_returns_accessible_folders(self):
        from app.services.chat_tools import list_folders

        folder = MagicMock(uuid="f1", title="Grants", parent_id="0", team_id=None)
        ctx = _make_context()
        with patch("app.services.chat_tools.SmartFolder") as MockFolder:
            MockFolder.find.return_value.sort.return_value.limit.return_value.to_list = AsyncMock(
                return_value=[folder]
            )
            result = await list_folders(ctx)

        assert len(result) == 1
        assert result[0]["uuid"] == "f1"
        assert result[0]["title"] == "Grants"
        assert result[0]["parent_id"] == "0"


# ---------------------------------------------------------------------------
# save_to_folder
# ---------------------------------------------------------------------------


class TestSaveToFolder:
    @pytest.mark.asyncio
    async def test_preview_without_confirmation(self):
        from app.services.chat_tools import save_to_folder

        ctx = _make_context()
        result = await save_to_folder(ctx, "My Memo", "Some content", confirmed=False)

        assert result["needs_confirmation"] is True
        assert result["action"] == "save_to_folder"
        assert "My Memo.md" in result["preview"]
        # Root save defaults to the personal root folder
        assert result["destination_folder"] == "0"

    @pytest.mark.asyncio
    async def test_rejects_unsupported_extension(self):
        from app.services.chat_tools import save_to_folder

        ctx = _make_context()
        result = await save_to_folder(ctx, "t", "c", extension="exe", confirmed=True)
        assert "Unsupported" in result["error"]

    @pytest.mark.asyncio
    async def test_rejects_empty_content(self):
        from app.services.chat_tools import save_to_folder

        ctx = _make_context()
        result = await save_to_folder(ctx, "Title", "   ", confirmed=True)
        assert "empty" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_rejects_empty_title(self):
        from app.services.chat_tools import save_to_folder

        ctx = _make_context()
        result = await save_to_folder(ctx, "   ", "content", confirmed=True)
        assert "title" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_saves_to_root_when_confirmed(self):
        from app.services.chat_tools import save_to_folder

        ctx = _make_context()
        mock_doc = MagicMock()
        mock_doc.insert = AsyncMock()
        mock_storage = MagicMock()
        mock_storage.write = AsyncMock()

        with patch("app.services.chat_tools.SmartDocument", return_value=mock_doc), \
             patch("app.services.storage.get_storage", return_value=mock_storage), \
             patch("app.celery_app.celery_app") as MockCelery:
            result = await save_to_folder(
                ctx, "My Memo", "# Heading\n\nBody text.", confirmed=True
            )

        assert result["title"] == "My Memo.md"
        # By name: the root's id "0" reached users as "the special UUID 0".
        assert result["folder"] == "your root folder"
        assert "char_count" not in result
        assert result["extension"] == "md"
        assert "document_uuid" in result
        mock_storage.write.assert_awaited_once()
        mock_doc.insert.assert_awaited_once()
        # Saved doc is dispatched for semantic ingestion so it's chat-searchable
        MockCelery.send_task.assert_called_once()

    @pytest.mark.asyncio
    async def test_unauthorized_folder_blocks_save(self):
        from app.services.chat_tools import save_to_folder

        ctx = _make_context()
        with patch(
            "app.services.access_control.get_authorized_folder",
            new_callable=AsyncMock,
            return_value=None,
        ):
            result = await save_to_folder(
                ctx, "Memo", "content", folder_uuid="nope", confirmed=True
            )
        assert "access" in result["error"].lower() or "not found" in result["error"].lower()


# ---------------------------------------------------------------------------
# Phase 8 — Project tools
# ---------------------------------------------------------------------------


def _fake_project(**kw):
    p = MagicMock()
    p.uuid = kw.get("uuid", "p1")
    p.title = kw.get("title", "NIH R01")
    p.state = kw.get("state", "active")
    return p


class TestListProjectDocuments:
    @pytest.mark.asyncio
    async def test_no_active_project(self):
        from app.services.chat_tools import list_project_documents

        ctx = _make_context()  # active_project_uuid is None
        result = await list_project_documents(ctx)
        assert "error" in result

    @pytest.mark.asyncio
    async def test_happy_path(self):
        from app.services.chat_tools import list_project_documents

        ctx = _make_context(active_project_uuid="p1")
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.get_project_document_uuids",
                  new_callable=AsyncMock, return_value=["doc-1", "doc-2"]),
            patch("app.services.chat_tools.SmartDocument") as MockDoc,
        ):
            MockDoc.find_one = AsyncMock(side_effect=[_make_doc(uuid="doc-1"),
                                                      _make_doc(uuid="doc-2")])
            result = await list_project_documents(ctx)

        assert result["document_count"] == 2
        assert len(result["documents"]) == 2


class TestRunPinOnProject:
    @staticmethod
    def _with_project_listing(ctx):
        ctx.messages = [ModelResponse(parts=[ToolCallPart(tool_name="list_project_documents", tool_call_id="list-1", args={})])]
        return ctx

    @pytest.mark.asyncio
    async def test_no_active_project(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = _make_context()
        result = await run_pin_on_project(ctx, "workflow", "wf-1")
        assert "error" in result

    @pytest.mark.asyncio
    async def test_automation_unsupported(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = _make_context(active_project_uuid="p1")
        with patch("app.services.project_service.get_authorized_project",
                   new_callable=AsyncMock, return_value=_fake_project()):
            result = await run_pin_on_project(ctx, "automation", "a-1")
        assert "error" in result
        assert "runnable" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_not_manager(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = _make_context(active_project_uuid="p1")
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=False),
        ):
            result = await run_pin_on_project(ctx, "workflow", "wf-1")
        assert "error" in result
        assert "edit access" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_pin_not_found(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = _make_context(active_project_uuid="p1")
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.list_pins",
                  new_callable=AsyncMock, return_value=[]),
        ):
            result = await run_pin_on_project(ctx, "workflow", "wf-1")
        assert "error" in result
        assert "not pinned" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_preview_when_unconfirmed(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = _make_context(active_project_uuid="p1")
        pins = [{"pin_type": "workflow", "target_id": "wf-1", "name": "Compliance"}]
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.list_pins",
                  new_callable=AsyncMock, return_value=pins),
            patch("app.services.project_service.get_project_document_uuids",
                  new_callable=AsyncMock, return_value=["d1", "d2"]),
        ):
            result = await run_pin_on_project(ctx, "workflow", "wf-1")
        assert result["needs_confirmation"] is True
        assert result["document_count"] == 2
        assert "Compliance" in result["preview"]

    @pytest.mark.asyncio
    async def test_preview_honors_project_document_subset(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = self._with_project_listing(_make_context(active_project_uuid="p1"))
        pins = [{"pin_type": "extraction", "target_id": "ss-1", "name": "Budget"}]
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.list_pins",
                  new_callable=AsyncMock, return_value=pins),
            patch("app.services.project_service.get_project_document_uuids",
                  new_callable=AsyncMock, return_value=["d1", "d2", "d3"]),
        ):
            result = await run_pin_on_project(ctx, "extraction", "ss-1", document_uuids=["d2"])
        assert result["needs_confirmation"] is True
        assert result["document_count"] == 1
        assert result["approval_key"] is not None

    @pytest.mark.asyncio
    async def test_document_subset_requires_project_listing_first(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = _make_context(active_project_uuid="p1")
        pins = [{"pin_type": "extraction", "target_id": "ss-1", "name": "Budget"}]
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.list_pins",
                  new_callable=AsyncMock, return_value=pins),
            patch("app.services.project_service.get_project_document_uuids",
                  new_callable=AsyncMock, return_value=["d1", "d2"]),
        ):
            result = await run_pin_on_project(ctx, "extraction", "ss-1", document_uuids=["d1"])
        assert "list_project_documents" in result["error"]
        assert "needs_confirmation" not in result

    @pytest.mark.asyncio
    async def test_document_subset_previewed_then_approved_on_next_turn_runs(self):
        """Turn 1 lists and previews a subset; turn 2 (no listing) approves it."""
        from app.services.chat_tools import run_pin_on_project

        class _Conv:
            messages: list = []

            def __init__(self):
                self.pending_confirmations = []

            async def save(self):
                pass

        conv = _Conv()
        pins = [{"pin_type": "extraction", "target_id": "ss-1", "name": "Budget"}]
        patches = (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.list_pins",
                  new_callable=AsyncMock, return_value=pins),
            patch("app.services.project_service.get_project_document_uuids",
                  new_callable=AsyncMock, return_value=["d1", "d2", "d3"]),
            patch("app.services.access_control.get_authorized_search_set",
                  new_callable=AsyncMock, return_value=MagicMock(uuid="ss-1")),
        )
        with patches[0], patches[1], patches[2], patches[3], patches[4], \
                patch("app.services.chat_tools._execute_extraction",
                      new_callable=AsyncMock, return_value={"entity_count": 1}) as mock_exec:
            turn1 = self._with_project_listing(
                _make_context(active_project_uuid="p1", conversation=conv, turn_marker=4))
            preview = await run_pin_on_project(turn1, "extraction", "ss-1", document_uuids=["d2"])
            assert preview["needs_confirmation"] is True
            mock_exec.assert_not_awaited()

            # A different, never-previewed subset on the approval turn is refused.
            turn2 = _make_context(active_project_uuid="p1", conversation=conv, turn_marker=6)
            turn2.messages = []
            other = await run_pin_on_project(
                turn2, "extraction", "ss-1", confirmed=True, document_uuids=["d3"])
            assert "list_project_documents" in other["error"]

            approved = await run_pin_on_project(
                turn2, "extraction", "ss-1", confirmed=True, document_uuids=["d2"])
        mock_exec.assert_awaited_once()
        assert mock_exec.await_args.args[2] == ["d2"]
        assert approved["entity_count"] == 1

    @pytest.mark.asyncio
    async def test_document_subset_rejects_non_project_document(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = self._with_project_listing(_make_context(active_project_uuid="p1"))
        pins = [{"pin_type": "extraction", "target_id": "ss-1", "name": "Budget"}]
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.list_pins",
                  new_callable=AsyncMock, return_value=pins),
            patch("app.services.project_service.get_project_document_uuids",
                  new_callable=AsyncMock, return_value=["d1", "d2"]),
        ):
            result = await run_pin_on_project(ctx, "extraction", "ss-1", document_uuids=["outside"])
        assert "only documents in this project" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_empty_documents(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = _make_context(active_project_uuid="p1")
        pins = [{"pin_type": "extraction", "target_id": "ss-1", "name": "Budget"}]
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.list_pins",
                  new_callable=AsyncMock, return_value=pins),
            patch("app.services.project_service.get_project_document_uuids",
                  new_callable=AsyncMock, return_value=[]),
        ):
            result = await run_pin_on_project(ctx, "extraction", "ss-1")
        assert "error" in result
        assert "no documents" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_extraction_execute(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = _make_context(active_project_uuid="p1")
        pins = [{"pin_type": "extraction", "target_id": "ss-1", "name": "Budget"}]
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.list_pins",
                  new_callable=AsyncMock, return_value=pins),
            patch("app.services.project_service.get_project_document_uuids",
                  new_callable=AsyncMock, return_value=["d1"]),
            # The pinned set is loaded through the caller's access check.
            patch("app.services.access_control.get_authorized_search_set",
                  new_callable=AsyncMock, return_value=MagicMock(uuid="ss-1")),
            patch("app.services.chat_tools._execute_extraction",
                  new_callable=AsyncMock, return_value={"entity_count": 3}) as mock_exec,
        ):
            result = await run_pin_on_project(ctx, "extraction", "ss-1", confirmed=True)

        mock_exec.assert_awaited_once()
        assert result["entity_count"] == 3
        assert result["project"] == "NIH R01"

    @pytest.mark.asyncio
    async def test_extraction_execute_uses_same_document_subset(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = self._with_project_listing(_make_context(active_project_uuid="p1"))
        pins = [{"pin_type": "extraction", "target_id": "ss-1", "name": "Budget"}]
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.list_pins",
                  new_callable=AsyncMock, return_value=pins),
            patch("app.services.project_service.get_project_document_uuids",
                  new_callable=AsyncMock, return_value=["d1", "d2"]),
            patch("app.services.access_control.get_authorized_search_set",
                  new_callable=AsyncMock, return_value=MagicMock(uuid="ss-1")),
            patch("app.services.chat_tools._execute_extraction",
                  new_callable=AsyncMock, return_value={"entity_count": 1}) as mock_exec,
        ):
            result = await run_pin_on_project(ctx, "extraction", "ss-1", confirmed=True, document_uuids=["d2"])

        mock_exec.assert_awaited_once_with(ctx, ANY, ["d2"])
        assert result["entity_count"] == 1

    @pytest.mark.asyncio
    async def test_workflow_execute_with_truncation_note(self):
        from app.services.chat_tools import run_pin_on_project

        ctx = _make_context(active_project_uuid="p1")
        pins = [{"pin_type": "workflow", "target_id": "wf-1", "name": "Compliance"}]
        many = [f"d{i}" for i in range(12)]
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.list_pins",
                  new_callable=AsyncMock, return_value=pins),
            patch("app.services.project_service.get_project_document_uuids",
                  new_callable=AsyncMock, return_value=many),
            patch("app.services.access_control.get_authorized_workflow",
                  new_callable=AsyncMock, return_value=MagicMock(id="wf-1")),
            patch("app.services.chat_tools._execute_workflow",
                  new_callable=AsyncMock, return_value={"session_id": "s1"}),
        ):
            result = await run_pin_on_project(ctx, "workflow", "wf-1", confirmed=True)

        assert result["session_id"] == "s1"
        assert "first 10" in result["note"].lower()


class TestProjectManageTools:
    @pytest.mark.asyncio
    async def test_pin_invalid_type(self):
        from app.services.chat_tools import pin_to_project

        ctx = _make_context(active_project_uuid="p1")
        with patch("app.services.project_service.get_authorized_project",
                   new_callable=AsyncMock, return_value=_fake_project()):
            result = await pin_to_project(ctx, "banana", "x")
        assert "error" in result

    @pytest.mark.asyncio
    async def test_pin_not_manager(self):
        from app.services.chat_tools import pin_to_project

        ctx = _make_context(active_project_uuid="p1")
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=False),
        ):
            result = await pin_to_project(ctx, "workflow", "wf-1")
        assert "error" in result

    @pytest.mark.asyncio
    async def test_pin_preview_then_execute(self):
        from app.services.chat_tools import pin_to_project

        ctx = _make_context(active_project_uuid="p1")
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.authorized_pin_name",
                  new_callable=AsyncMock, return_value="Compliance"),
            patch("app.services.project_service.add_pin",
                  new_callable=AsyncMock) as mock_add,
        ):
            preview = await pin_to_project(ctx, "workflow", "wf-1")
            assert preview["needs_confirmation"] is True
            done = await pin_to_project(ctx, "workflow", "wf-1", confirmed=True)

        mock_add.assert_awaited_once()
        assert done["ok"] is True

    @pytest.mark.asyncio
    async def test_unpin_execute(self):
        from app.services.chat_tools import unpin_from_project

        ctx = _make_context(active_project_uuid="p1")
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.remove_pin",
                  new_callable=AsyncMock) as mock_rm,
        ):
            done = await unpin_from_project(ctx, "workflow", "wf-1", confirmed=True)

        mock_rm.assert_awaited_once()
        assert done["ok"] is True

    @pytest.mark.asyncio
    async def test_set_status_invalid(self):
        from app.services.chat_tools import set_project_status

        ctx = _make_context(active_project_uuid="p1")
        with patch("app.services.project_service.get_authorized_project",
                   new_callable=AsyncMock, return_value=_fake_project()):
            result = await set_project_status(ctx, "bogus")
        assert "error" in result

    @pytest.mark.asyncio
    async def test_set_status_not_manager(self):
        from app.services.chat_tools import set_project_status

        ctx = _make_context(active_project_uuid="p1")
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=False),
        ):
            result = await set_project_status(ctx, "submitted")
        assert "error" in result

    @pytest.mark.asyncio
    async def test_set_status_execute(self):
        from app.services.chat_tools import set_project_status

        ctx = _make_context(active_project_uuid="p1")
        with (
            patch("app.services.project_service.get_authorized_project",
                  new_callable=AsyncMock, return_value=_fake_project()),
            patch("app.services.project_service.can_manage_project",
                  new_callable=AsyncMock, return_value=True),
            patch("app.services.project_service.update_project",
                  new_callable=AsyncMock) as mock_upd,
        ):
            preview = await set_project_status(ctx, "submitted")
            assert preview["needs_confirmation"] is True
            done = await set_project_status(ctx, "submitted", confirmed=True)

        mock_upd.assert_awaited_once()
        assert done["state"] == "submitted"


class TestCreateExtractionAutoPin:
    def _patches(self, ss, project, can_manage):
        """Common patch set for the create_extraction_from_document flow."""
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch("app.services.chat_tools.SmartDocument"))
        # Document auth + text
        doc = _make_doc(uuid="d1", team_id="team1", user_id="user1")
        from app.services import chat_tools
        chat_tools.SmartDocument.find_one = AsyncMock(return_value=doc)
        stack.enter_context(patch("app.services.name_conflicts.search_set_title_taken",
                                  new_callable=AsyncMock, return_value=False))
        stack.enter_context(patch("app.services.search_set_service.create_search_set",
                                  new_callable=AsyncMock, return_value=ss))
        stack.enter_context(patch("app.services.search_set_service.suggest_fields_from_documents",
                                  new_callable=AsyncMock, return_value=(["PI name"], "Smart Title")))
        stack.enter_context(patch("app.services.search_set_service.add_fields",
                                  new_callable=AsyncMock, side_effect=lambda _uuid, names, _uid: list(names)))
        stack.enter_context(patch("app.services.library_service.get_or_create_personal_library",
                                  new_callable=AsyncMock, return_value=MagicMock(id="lib")))
        stack.enter_context(patch("app.services.library_service.add_item",
                                  new_callable=AsyncMock))
        stack.enter_context(patch("app.services.project_service.get_authorized_project",
                                  new_callable=AsyncMock, return_value=project))
        stack.enter_context(patch("app.services.project_service.can_manage_project",
                                  new_callable=AsyncMock, return_value=can_manage))
        return stack

    def _ss(self):
        ss = MagicMock()
        ss.uuid = "ss-new"
        ss.id = "oid-new"
        ss.title = "Draft"
        ss.save = AsyncMock()
        ss.delete = AsyncMock()
        return ss

    @pytest.mark.asyncio
    async def test_pins_when_project_active_and_manageable(self):
        from app.services.chat_tools import create_extraction_from_document

        ctx = _make_context(active_project_uuid="p1", team_id="team1", user_id="user1")
        ss = self._ss()
        project = _fake_project()
        with self._patches(ss, project, can_manage=True):
            with patch("app.services.project_service.add_pin",
                       new_callable=AsyncMock) as mock_add:
                result = await create_extraction_from_document(
                    ctx, ["d1"], confirmed=True
                )
        mock_add.assert_awaited_once()
        assert result["pinned_to_project"] == "NIH R01"

    @pytest.mark.asyncio
    async def test_no_pin_when_no_active_project(self):
        from app.services.chat_tools import create_extraction_from_document

        ctx = _make_context(team_id="team1", user_id="user1")  # no project
        ss = self._ss()
        with self._patches(ss, project=None, can_manage=False):
            with patch("app.services.project_service.add_pin",
                       new_callable=AsyncMock) as mock_add:
                result = await create_extraction_from_document(
                    ctx, ["d1"], confirmed=True
                )
        mock_add.assert_not_awaited()
        assert result["pinned_to_project"] is None

    @pytest.mark.asyncio
    async def test_approval_card_names_what_gets_created(self):
        """The card's name is the one created — not a fallback the tool swaps
        for the LLM's suggestion after the user approved."""
        from app.services import search_set_service
        from app.services.chat_tools import create_extraction_from_document

        class _Conversation:
            pending_confirmations: list = []

            async def save(self):
                pass

        ctx = _make_context(team_id="team1", user_id="user1",
                            conversation=_Conversation(), turn_marker=5)
        ss = self._ss()
        with self._patches(ss, project=None, can_manage=False):
            preview = await create_extraction_from_document(ctx, ["d1"])
            assert preview["needs_confirmation"] is True
            assert preview["default_title"] == "Smart Title"
            assert preview["proposed_fields"] == ["PI name"]
            assert '"Smart Title"' in preview["preview"]

            ctx.deps.turn_marker = 6  # the user approves on the next turn
            done = await create_extraction_from_document(ctx, ["d1"], confirmed=True)

            # Discovery ran once, for the card; approval reused its proposal.
            search_set_service.suggest_fields_from_documents.assert_awaited_once()
            assert search_set_service.create_search_set.await_args.kwargs["title"] == "Smart Title"
            search_set_service.add_fields.assert_awaited_once_with("ss-new", ["PI name"], "user1")
        assert done["field_count"] == 1

    @pytest.mark.asyncio
    async def test_fields_the_user_chose_are_created_exactly(self):
        """Support ticket: 5 fields agreed in chat became a 30-field card."""
        from app.services import search_set_service
        from app.services.chat_tools import create_extraction_from_document

        class _Conversation:
            pending_confirmations: list = []

            async def save(self):
                pass

        agreed = ["PI Name", "Institution", "Total Budget", "Project Period", "Sponsoring Agency"]
        ctx = _make_context(team_id="team1", user_id="user1",
                            conversation=_Conversation(), turn_marker=5)
        with self._patches(self._ss(), project=None, can_manage=False):
            preview = await create_extraction_from_document(
                ctx, ["d1"], title="Alpine Ecology Basics", fields=agreed + [" pi name "],
            )
            assert preview["proposed_fields"] == agreed
            assert preview["field_count"] == 5

            # Changing the list before approval shows a new card.
            trimmed = await create_extraction_from_document(
                ctx, ["d1"], title="Alpine Ecology Basics", fields=agreed[:3],
            )
            assert trimmed["needs_confirmation"] is True
            assert trimmed["proposed_fields"] == agreed[:3]

            ctx.deps.turn_marker = 6
            done = await create_extraction_from_document(
                ctx, ["d1"], title="Alpine Ecology Basics", fields=agreed[:3], confirmed=True,
            )
            search_set_service.suggest_fields_from_documents.assert_not_awaited()
            search_set_service.add_fields.assert_awaited_once_with("ss-new", agreed[:3], "user1")
            assert search_set_service.create_search_set.await_args.kwargs["title"] == "Alpine Ecology Basics"
        assert done["field_count"] == 3

    @pytest.mark.asyncio
    async def test_generated_title_is_suffixed_and_reused_after_approval(self):
        from app.services import name_conflicts, search_set_service
        from app.services.chat_tools import create_extraction_from_document

        async def taken(candidate, *_args):
            return candidate == "Smart Title"

        class _Conversation:
            pending_confirmations: list = []

            async def save(self):
                pass

        ctx = _make_context(team_id="team1", user_id="user1", conversation=_Conversation(), turn_marker=5)
        with self._patches(self._ss(), project=None, can_manage=False):
            name_conflicts.search_set_title_taken.side_effect = taken
            preview = await create_extraction_from_document(ctx, ["d1"])
            assert preview["default_title"] == "Smart Title (2)"
            ctx.deps.turn_marker = 6
            done = await create_extraction_from_document(ctx, ["d1"], confirmed=True)

            assert search_set_service.create_search_set.await_args.kwargs["title"] == "Smart Title (2)"
            search_set_service.suggest_fields_from_documents.assert_awaited_once()
        assert done["title"] == "Draft"

    @pytest.mark.asyncio
    async def test_explicit_duplicate_title_creates_nothing(self):
        from app.services import name_conflicts, search_set_service
        from app.services.chat_tools import create_extraction_from_document

        ctx = _make_context(team_id="team1", user_id="user1")
        with self._patches(self._ss(), project=None, can_manage=False):
            name_conflicts.search_set_title_taken.return_value = True
            result = await create_extraction_from_document(
                ctx, ["d1"], title="Already Used", fields=["PI Name"], confirmed=True,
            )

            assert "already exists" in result["error"]
            assert "No extraction was created" in result["hint"]
            search_set_service.create_search_set.assert_not_awaited()
            search_set_service.add_fields.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_twenty_explicit_fields_all_reach_persistence(self):
        from app.services import search_set_service
        from app.services.chat_tools import create_extraction_from_document

        fields = [f"Field {number}" for number in range(1, 21)]
        ctx = _make_context(team_id="team1", user_id="user1")
        with self._patches(self._ss(), project=None, can_manage=False):
            preview = await create_extraction_from_document(
                ctx, ["d1"], title="Twenty Fields", fields=fields,
            )
            assert preview["field_count"] == 20
            done = await create_extraction_from_document(
                ctx, ["d1"], title="Twenty Fields", fields=fields, confirmed=True,
            )

            search_set_service.add_fields.assert_awaited_once_with("ss-new", fields, "user1")
        assert done["field_count"] == 20
        assert done["fields"] == fields

    @pytest.mark.asyncio
    async def test_approval_instruction_names_the_real_button(self):
        from app.services.chat_tools import create_extraction_from_document

        ctx = _make_context(team_id="team1", user_id="user1")
        with self._patches(self._ss(), project=None, can_manage=False):
            preview = await create_extraction_from_document(ctx, ["d1"])
        instruction = preview["assistant_instruction"]
        assert '"Create extraction" button' in instruction
        assert "Confirm button" not in instruction


# ---------------------------------------------------------------------------
# create_project
# ---------------------------------------------------------------------------


class TestCreateProject:
    @pytest.mark.asyncio
    async def test_preview_without_confirmation(self):
        from app.services.chat_tools import create_project

        ctx = _make_context()
        result = await create_project(ctx, "NSF Grant 2026", "My submission", confirmed=False)

        assert result["needs_confirmation"] is True
        assert result["action"] == "create_project"
        assert '"Create project" button' in result["assistant_instruction"]
        assert "Approve create project" not in result["assistant_instruction"]
        assert "NSF Grant 2026" in result["preview"]

    @pytest.mark.asyncio
    async def test_rejects_empty_title(self):
        from app.services.chat_tools import create_project

        ctx = _make_context()
        result = await create_project(ctx, "   ", confirmed=True)
        assert "title" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_creates_project_when_confirmed(self):
        from app.services.chat_tools import create_project

        fake_project = MagicMock()
        fake_project.uuid = "proj-1"
        fake_project.title = "NSF Grant 2026"
        fake_project.root_folder_uuid = "folder-1"
        fake_project.kb_uuid = "kb-9"
        fake_project.state = "active"

        ctx = _make_context()
        with patch(
            "app.services.project_service.create_project",
            new_callable=AsyncMock,
            return_value=fake_project,
        ) as mock_create:
            result = await create_project(ctx, "NSF Grant 2026", "My submission", confirmed=True)

        assert result["project_uuid"] == "proj-1"
        assert result["kb_uuid"] == "kb-9"
        # The success message must convey the auto-indexing / project-wide chat value
        assert "automatically indexed" in result["message"].lower() or "auto" in result["message"].lower()
        mock_create.assert_awaited_once()


# ---------------------------------------------------------------------------
# check_compliance
# ---------------------------------------------------------------------------


class TestCheckCompliance:
    @pytest.mark.asyncio
    async def test_not_found(self):
        from app.services.chat_tools import check_compliance

        ctx = _make_context()
        with patch("app.services.chat_tools.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=None)
            result = await check_compliance(ctx, "nope", ["doc-1"])

        assert "error" in result

    @pytest.mark.asyncio
    async def test_unauthorized(self):
        from app.services.chat_tools import check_compliance

        ss = MagicMock()
        ss.verified = False
        ss.user_id = "other-user"
        ss.team_id = "other-team"

        ctx = _make_context(team_id="team1", user_id="user1")
        with patch("app.services.chat_tools.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=ss)
            result = await check_compliance(ctx, "ss-1", ["doc-1"])

        assert "error" in result
        assert "access" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_no_rules_defined(self):
        from app.services.chat_tools import check_compliance

        ss = MagicMock()
        ss.verified = True
        ss.user_id = "user1"
        ss.team_id = "team1"
        ss.title = "Budget Set"
        ss.normalized_cross_field_rules = MagicMock(return_value=[])

        ctx = _make_context()
        with patch("app.services.chat_tools.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=ss)
            result = await check_compliance(ctx, "ss-1", ["doc-1"])

        assert result["rules_checked"] == 0
        assert "no active compliance rules" in result["message"].lower()

    @pytest.mark.asyncio
    async def test_reports_violations(self):
        from app.services.chat_tools import check_compliance

        ss = MagicMock()
        ss.verified = True
        ss.user_id = "user1"
        ss.team_id = "team1"
        ss.title = "Budget Set"
        ss.normalized_cross_field_rules = MagicMock(
            return_value=[{"id": "r1", "type": "date_order", "enabled": True}]
        )

        fake_validator = MagicMock()
        fake_validator.validate = MagicMock(
            return_value=[
                {
                    "rule": {"type": "date_order"},
                    "rule_id": "r1",
                    "status": "fail",
                    "passed": False,
                    "message": "start_date is after end_date",
                }
            ]
        )

        ctx = _make_context()
        with patch("app.services.chat_tools.SearchSet") as MockSS, \
             patch(
                 "app.services.chat_tools._execute_extraction",
                 new_callable=AsyncMock,
                 return_value={
                     "entities": [{"start_date": "2026-05-01", "end_date": "2026-01-01"}],
                     "documents": ["Award.pdf"],
                 },
             ), \
             patch("app.services.cross_field_validation.CrossFieldValidator", return_value=fake_validator):
            MockSS.find_one = AsyncMock(return_value=ss)
            result = await check_compliance(ctx, "ss-1", ["doc-1"])

        assert result["rules_checked"] == 1
        assert result["documents_checked"] == 1
        assert result["all_compliant"] is False
        assert result["total_violations"] == 1
        assert result["results"][0]["compliant"] is False
        assert result["results"][0]["violations"][0]["rule_type"] == "date_order"

    @pytest.mark.asyncio
    async def test_extraction_error_propagates(self):
        from app.services.chat_tools import check_compliance

        ss = MagicMock()
        ss.verified = True
        ss.user_id = "user1"
        ss.team_id = "team1"
        ss.title = "Budget Set"
        ss.normalized_cross_field_rules = MagicMock(
            return_value=[{"id": "r1", "type": "date_order", "enabled": True}]
        )

        ctx = _make_context()
        with patch("app.services.chat_tools.SearchSet") as MockSS, \
             patch(
                 "app.services.chat_tools._execute_extraction",
                 new_callable=AsyncMock,
                 return_value={"error": "No accessible documents with text content found."},
             ):
            MockSS.find_one = AsyncMock(return_value=ss)
            result = await check_compliance(ctx, "ss-1", ["doc-1"])

        assert "error" in result


# ---------------------------------------------------------------------------
# approve_workflow_step / reject_workflow_step
# ---------------------------------------------------------------------------


def _make_approval(status="pending"):
    from app.models.approval import STATUS_PENDING

    approval = MagicMock()
    approval.id = "approval-id"
    approval.expires_at = None
    approval.uuid = "appr-1"
    approval.status = status or STATUS_PENDING
    approval.step_name = "Manager sign-off"
    approval.workflow_name = "Award Setup"
    approval.assigned_to_user_ids = ["user1"]
    approval.workflow_id = "wf-1"
    approval.workflow_result_id = "wr-1"
    approval.save = AsyncMock()
    return approval


class TestApproveWorkflowStep:
    @pytest.mark.asyncio
    async def test_not_found(self):
        from app.services.chat_tools import approve_workflow_step

        ctx = _make_context()
        with patch("app.models.approval.ApprovalRequest") as MockAR:
            MockAR.find_one = AsyncMock(return_value=None)
            result = await approve_workflow_step(ctx, "appr-1", confirmed=True)

        assert "error" in result
        assert "not found" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_rejects_non_pending(self):
        from app.services.chat_tools import approve_workflow_step

        ctx = _make_context()
        approval = _make_approval(status="approved")
        with patch("app.models.approval.ApprovalRequest") as MockAR:
            MockAR.find_one = AsyncMock(return_value=approval)
            result = await approve_workflow_step(ctx, "appr-1", confirmed=True)

        assert "error" in result
        assert "status" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_unauthorized(self):
        from app.services.chat_tools import approve_workflow_step

        ctx = _make_context()
        approval = _make_approval()
        with patch("app.models.approval.ApprovalRequest") as MockAR, \
             patch("app.services.chat_tools._can_decide_approval", new_callable=AsyncMock, return_value=False):
            MockAR.find_one = AsyncMock(return_value=approval)
            result = await approve_workflow_step(ctx, "appr-1", confirmed=True)

        assert "error" in result
        assert "authorized" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_preview_without_confirmation(self):
        from app.services.chat_tools import approve_workflow_step

        ctx = _make_context()
        approval = _make_approval()
        with patch("app.models.approval.ApprovalRequest") as MockAR, \
             patch("app.services.chat_tools._can_decide_approval", new_callable=AsyncMock, return_value=True):
            MockAR.find_one = AsyncMock(return_value=approval)
            result = await approve_workflow_step(ctx, "appr-1", confirmed=False)

        assert result["needs_confirmation"] is True
        assert "Manager sign-off" in result["preview"]

    @pytest.mark.asyncio
    async def test_approves_when_confirmed(self):
        from app.services.chat_tools import approve_workflow_step

        ctx = _make_context()
        approval = _make_approval()
        fake_celery = MagicMock()
        with patch("app.services.approval_service.ApprovalRequest") as ClaimModel, \
             patch("app.models.approval.ApprovalRequest") as MockAR, \
             patch("app.services.chat_tools._can_decide_approval", new_callable=AsyncMock, return_value=True), \
             patch("app.celery_app.celery", fake_celery):
            ClaimModel.get_motor_collection.return_value.update_one = AsyncMock(return_value=MagicMock(modified_count=1))
            MockAR.find_one = AsyncMock(return_value=approval)
            result = await approve_workflow_step(ctx, "appr-1", confirmed=True)

        assert result["status"] == "approved"
        approval.save.assert_not_awaited()
        ClaimModel.get_motor_collection.return_value.update_one.assert_awaited_once()
        fake_celery.send_task.assert_called_once()


    @pytest.mark.asyncio
    async def test_approves_by_run_session_id(self):
        """"Approve it" works from the run's session_id — the user never sees
        an approval id."""
        from app.services.chat_tools import approve_workflow_step

        ctx = _make_context()
        approval = _make_approval()
        fake_celery = MagicMock()
        run_status = {"status": "pending_approval", "approval_request_id": "appr-1"}
        with patch("app.services.approval_service.ApprovalRequest") as ClaimModel, \
             patch("app.models.approval.ApprovalRequest") as MockAR, \
             patch("app.services.workflow_service.get_workflow_status",
                   new_callable=AsyncMock, return_value=run_status) as mock_status, \
             patch("app.services.chat_tools._can_decide_approval", new_callable=AsyncMock, return_value=True), \
             patch("app.celery_app.celery", fake_celery):
            ClaimModel.get_motor_collection.return_value.update_one = AsyncMock(return_value=MagicMock(modified_count=1))
            MockAR.find_one = AsyncMock(return_value=approval)
            preview = await approve_workflow_step(ctx, session_id="session-123")
            assert preview["needs_confirmation"] is True
            result = await approve_workflow_step(ctx, session_id="session-123", confirmed=True)

        assert result["status"] == "approved"
        assert mock_status.await_args.args[0] == "session-123"
        assert fake_celery.send_task.call_args.kwargs["kwargs"] == {"approval_uuid": "appr-1"}

    @pytest.mark.asyncio
    async def test_session_not_awaiting_approval(self):
        from app.services.chat_tools import approve_workflow_step

        ctx = _make_context()
        with patch("app.services.workflow_service.get_workflow_status",
                   new_callable=AsyncMock, return_value={"status": "running", "approval_request_id": None}):
            result = await approve_workflow_step(ctx, session_id="session-123", confirmed=True)

        assert "isn't waiting for approval" in result["error"]

    @pytest.mark.asyncio
    async def test_neither_id_nor_session(self):
        from app.services.chat_tools import approve_workflow_step

        result = await approve_workflow_step(_make_context(), confirmed=True)
        assert "session_id" in result["hint"]


class TestRejectWorkflowStep:
    @pytest.mark.asyncio
    async def test_rejects_when_confirmed(self):
        from app.services.chat_tools import reject_workflow_step

        ctx = _make_context()
        approval = _make_approval()
        fake_result = MagicMock()
        fake_result.save = AsyncMock()
        with patch("app.services.approval_service.ApprovalRequest") as ClaimModel, \
             patch("app.models.approval.ApprovalRequest") as MockAR, \
             patch("app.services.chat_tools._can_decide_approval", new_callable=AsyncMock, return_value=True), \
             patch("app.models.workflow.WorkflowResult") as MockWR:
            ClaimModel.get_motor_collection.return_value.update_one = AsyncMock(return_value=MagicMock(modified_count=1))
            MockAR.find_one = AsyncMock(return_value=approval)
            MockWR.get = AsyncMock(return_value=fake_result)
            result = await reject_workflow_step(ctx, "appr-1", comments="missing budget", confirmed=True)

        assert result["status"] == "rejected"
        approval.save.assert_not_awaited()
        ClaimModel.get_motor_collection.return_value.update_one.assert_awaited_once()
        assert fake_result.status == "failed"

    @pytest.mark.asyncio
    async def test_preview_without_confirmation(self):
        from app.services.chat_tools import reject_workflow_step

        ctx = _make_context()
        approval = _make_approval()
        with patch("app.models.approval.ApprovalRequest") as MockAR, \
             patch("app.services.chat_tools._can_decide_approval", new_callable=AsyncMock, return_value=True):
            MockAR.find_one = AsyncMock(return_value=approval)
            result = await reject_workflow_step(ctx, "appr-1", confirmed=False)

        assert result["needs_confirmation"] is True

    @pytest.mark.asyncio
    async def test_preview_by_run_session_id(self):
        from app.services.chat_tools import reject_workflow_step

        ctx = _make_context()
        approval = _make_approval()
        with patch("app.models.approval.ApprovalRequest") as MockAR, \
             patch("app.services.workflow_service.get_workflow_status", new_callable=AsyncMock,
                   return_value={"status": "pending_approval", "approval_request_id": "appr-1"}), \
             patch("app.services.chat_tools._can_decide_approval", new_callable=AsyncMock, return_value=True):
            MockAR.find_one = AsyncMock(return_value=approval)
            result = await reject_workflow_step(ctx, session_id="session-123")

        assert result["needs_confirmation"] is True
        assert "Manager sign-off" in result["preview"]


# ---------------------------------------------------------------------------
# create_automation
# ---------------------------------------------------------------------------


class TestCreateAutomation:
    @pytest.mark.asyncio
    async def test_invalid_trigger_type(self):
        from app.services.chat_tools import create_automation

        ctx = _make_context()
        result = await create_automation(ctx, "Nightly", "workflow", "wf-1", trigger_type="webhook")
        assert "error" in result
        assert "trigger_type" in result["error"]

    @pytest.mark.asyncio
    async def test_folder_watch_requires_folder(self):
        from app.services.chat_tools import create_automation

        ctx = _make_context()
        result = await create_automation(ctx, "Watcher", "workflow", "wf-1", trigger_type="folder_watch")
        assert "error" in result
        assert "folder_uuid" in result["error"]

    @pytest.mark.asyncio
    async def test_schedule_requires_cron(self):
        from app.services.chat_tools import create_automation

        ctx = _make_context()
        result = await create_automation(ctx, "Nightly", "workflow", "wf-1", trigger_type="schedule")
        assert "error" in result
        assert "cron" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_invalid_action_type(self):
        from app.services.chat_tools import create_automation

        ctx = _make_context()
        with patch("app.services.access_control.get_authorized_folder", new_callable=AsyncMock) as mock_folder:
            mock_folder.return_value = MagicMock(uuid="f-1", title="Intake")
            result = await create_automation(
                ctx, "Watcher", "task", "x-1", trigger_type="folder_watch", folder_uuid="f-1",
            )
        assert "error" in result
        assert "action_type" in result["error"]

    @pytest.mark.asyncio
    async def test_preview_without_confirmation(self):
        from app.services.chat_tools import create_automation

        ctx = _make_context()
        with patch("app.services.access_control.get_authorized_folder", new_callable=AsyncMock) as mock_folder, \
             patch("app.services.access_control.get_authorized_workflow", new_callable=AsyncMock) as mock_wf:
            mock_folder.return_value = MagicMock(uuid="f-1", title="Intake")
            mock_wf.return_value = MagicMock(name="Award Setup")
            result = await create_automation(
                ctx, "Watcher", "workflow", "wf-1",
                trigger_type="folder_watch", folder_uuid="f-1", confirmed=False,
            )
        assert result["needs_confirmation"] is True
        assert "Watcher" in result["preview"]

    @pytest.mark.asyncio
    async def test_creates_when_confirmed(self):
        from app.services.chat_tools import create_automation

        fake_auto = MagicMock()
        fake_auto.id = "auto-1"
        fake_auto.name = "Watcher"
        fake_auto.enabled = False

        ctx = _make_context()
        with patch("app.services.access_control.get_authorized_folder", new_callable=AsyncMock) as mock_folder, \
             patch("app.services.access_control.get_authorized_workflow", new_callable=AsyncMock) as mock_wf, \
             patch("app.services.automation_service.create_automation", new_callable=AsyncMock, return_value=fake_auto) as mock_create:
            mock_folder.return_value = MagicMock(uuid="f-1", title="Intake")
            mock_wf.return_value = MagicMock(name="Award Setup")
            result = await create_automation(
                ctx, "Watcher", "workflow", "wf-1",
                trigger_type="folder_watch", folder_uuid="f-1", confirmed=True,
            )

        assert result["id"] == "auto-1"
        assert result["enabled"] is False
        assert "Paused" in result["message"]
        mock_create.assert_awaited_once()


# ---------------------------------------------------------------------------
# create_workflow
# ---------------------------------------------------------------------------


class TestCreateWorkflow:
    @pytest.mark.asyncio
    async def test_requires_name(self):
        from app.services.chat_tools import create_workflow

        ctx = _make_context()
        result = await create_workflow(ctx, "  ", [{"name": "S", "type": "summarize"}])
        assert "error" in result

    @pytest.mark.asyncio
    async def test_requires_steps(self):
        from app.services.chat_tools import create_workflow

        ctx = _make_context()
        result = await create_workflow(ctx, "Flow", [])
        assert "error" in result

    @pytest.mark.asyncio
    async def test_unknown_step_type(self):
        from app.services.chat_tools import create_workflow

        ctx = _make_context()
        result = await create_workflow(ctx, "Flow", [{"name": "S", "type": "teleport"}])
        assert "error" in result
        assert "unknown type" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_extraction_step_needs_fields(self):
        from app.services.chat_tools import create_workflow

        ctx = _make_context()
        result = await create_workflow(ctx, "Flow", [{"name": "Pull", "type": "extraction"}])
        assert "error" in result
        assert "extraction" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_preview_without_confirmation(self):
        from app.services.chat_tools import create_workflow

        ctx = _make_context()
        steps = [
            {"name": "Extract budget", "type": "extraction", "extractions": ["amount", "period"]},
            {"name": "Summarize", "type": "summarize"},
        ]
        result = await create_workflow(ctx, "Budget Flow", steps, confirmed=False)
        assert result["needs_confirmation"] is True
        assert "Budget Flow" in result["preview"]
        assert "Extract budget" in result["preview"]

    @pytest.mark.asyncio
    async def test_creates_when_confirmed(self):
        from app.services.chat_tools import create_workflow

        fake_wf = MagicMock()
        fake_wf.id = "wf-9"
        fake_wf.name = "Budget Flow"

        ctx = _make_context()
        steps = [
            {"name": "Extract budget", "type": "extraction", "extractions": ["amount"]},
            {"name": "Summarize", "type": "summarize"},
        ]
        with patch("app.services.workflow_service.create_workflow", new_callable=AsyncMock, return_value=fake_wf), \
             patch("app.services.workflow_service.add_step", new_callable=AsyncMock, return_value={"id": "s1"}) as mock_step, \
             patch("app.services.workflow_service.add_task", new_callable=AsyncMock, return_value={"id": "t1"}) as mock_task:
            result = await create_workflow(ctx, "Budget Flow", steps, confirmed=True)

        assert result["workflow_id"] == "wf-9"
        assert result["steps_created"] == 2
        assert result["verified"] is False
        # Two steps created, two tasks configured
        assert mock_step.await_count == 2
        assert mock_task.await_count == 2
        # First content step is wired to read the workflow's input documents
        first_task_data = mock_task.await_args_list[0].kwargs["data"]
        assert first_task_data["input_sources"] == ["workflow_documents"]
        # Later step reads the previous step's output
        second_task_data = mock_task.await_args_list[1].kwargs["data"]
        assert second_task_data["input_sources"] == ["step_input"]

    @pytest.mark.asyncio
    async def test_parallel_tasks_stay_in_one_step_and_share_workflow_documents(self):
        from app.services.chat_tools import create_workflow

        fake_wf = MagicMock(id="wf-parallel", name="Parallel Review")
        ctx = _make_context()
        steps = [{
            "name": "Parallel budget review",
            "tasks": [
                {"type": "research", "question": "Check the arithmetic and source support."},
                {"type": "prompt", "prompt": "Independently list unsupported items for human review."},
            ],
        }]
        with patch("app.services.workflow_service.create_workflow", new_callable=AsyncMock, return_value=fake_wf), \
             patch("app.services.workflow_service.add_step", new_callable=AsyncMock, return_value={"id": "s1"}) as mock_step, \
             patch("app.services.workflow_service.add_task", new_callable=AsyncMock, return_value={"id": "t1"}) as mock_task:
            result = await create_workflow(ctx, "Parallel Review", steps, confirmed=True)

        assert result["steps_created"] == 1
        mock_step.assert_awaited_once()
        assert mock_task.await_count == 2
        assert [call.args[1] for call in mock_task.await_args_list] == ["ResearchNode", "Prompt"]
        assert [call.kwargs["data"]["input_sources"] for call in mock_task.await_args_list] == [
            ["workflow_documents"], ["workflow_documents"],
        ]

    @pytest.mark.asyncio
    async def test_input_config_save_does_not_erase_new_steps(self):
        from app.services.chat_tools import create_workflow

        initial = MagicMock(id="wf-input", name="Parallel Review", save=AsyncMock())
        current = MagicMock(id="wf-input", name="Parallel Review", steps=["s1"], save=AsyncMock())
        ctx = _make_context()
        steps = [{
            "name": "Parallel budget review",
            "tasks": [
                {"type": "research", "question": "Check the arithmetic."},
                {"type": "prompt", "prompt": "List unsupported items."},
            ],
        }]
        with patch("app.services.workflow_service.create_workflow", new_callable=AsyncMock, return_value=initial), \
             patch("app.services.workflow_service.add_step", new_callable=AsyncMock, return_value={"id": "s1"}), \
             patch("app.services.workflow_service.add_task", new_callable=AsyncMock, return_value={"id": "t1"}), \
             patch("app.services.chat_tools.Workflow.get", new_callable=AsyncMock, return_value=current) as get_current:
            result = await create_workflow(ctx, "Parallel Review", steps, input_mode="text_input", confirmed=True)

        assert result["workflow_id"] == "wf-input"
        get_current.assert_awaited_once_with("wf-input")
        assert current.input_config == {"trigger_type": "text_input"}
        current.save.assert_awaited_once()
        initial.save.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_data_export_step_receives_structured_previous_step_output(self):
        from app.services.chat_tools import create_workflow

        fake_wf = MagicMock(id="wf-export", name="Export Review")
        ctx = _make_context()
        steps = [
            {"name": "Extract", "type": "extraction", "extractions": ["PI Name"]},
            {"name": "Export CSV", "type": "data_export", "format": "csv", "filename": "report.csv"},
        ]
        with patch("app.services.workflow_service.create_workflow", new_callable=AsyncMock, return_value=fake_wf), \
             patch("app.services.workflow_service.add_step", new_callable=AsyncMock, side_effect=[{"id": "s1"}, {"id": "s2"}]), \
             patch("app.services.workflow_service.add_task", new_callable=AsyncMock, return_value={"id": "t1"}) as mock_task:
            result = await create_workflow(ctx, "Export Review", steps, confirmed=True)

        assert result["steps_created"] == 2
        export = mock_task.await_args_list[1]
        assert export.args[:2] == ("s2", "DataExport")
        assert export.kwargs["data"] == {
            "format": "csv", "filename": "report", "input_sources": ["step_input"],
        }

    @pytest.mark.asyncio
    async def test_empty_parallel_task_list_is_rejected_before_preview(self):
        from app.services.chat_tools import create_workflow

        result = await create_workflow(_make_context(), "Invalid", [{"name": "Empty", "tasks": []}])
        assert "non-empty 'tasks' list" in result["error"]

    @pytest.mark.asyncio
    async def test_marks_last_step_output_by_default(self):
        from app.services.chat_tools import create_workflow

        fake_wf = MagicMock()
        fake_wf.id = "wf-9"
        fake_wf.name = "Flow"

        ctx = _make_context()
        steps = [{"name": "Summarize", "type": "summarize"}]
        with patch("app.services.workflow_service.create_workflow", new_callable=AsyncMock, return_value=fake_wf), \
             patch("app.services.workflow_service.add_step", new_callable=AsyncMock, return_value={"id": "s1"}) as mock_step, \
             patch("app.services.workflow_service.add_task", new_callable=AsyncMock, return_value={"id": "t1"}):
            await create_workflow(ctx, "Flow", steps, confirmed=True)

        assert mock_step.await_args_list[0].kwargs["is_output"] is True

    @pytest.mark.asyncio
    async def test_rolls_back_on_failure(self):
        from app.services.chat_tools import create_workflow

        fake_wf = MagicMock()
        fake_wf.id = "wf-9"
        fake_wf.name = "Flow"

        ctx = _make_context()
        steps = [{"name": "Summarize", "type": "summarize"}]
        with patch("app.services.workflow_service.create_workflow", new_callable=AsyncMock, return_value=fake_wf), \
             patch("app.services.workflow_service.add_step", new_callable=AsyncMock, return_value={"id": "s1"}), \
             patch("app.services.workflow_service.add_task", new_callable=AsyncMock, return_value=None), \
             patch("app.services.workflow_service.delete_workflow", new_callable=AsyncMock) as mock_del:
            result = await create_workflow(ctx, "Flow", steps, confirmed=True)

        assert "error" in result
        mock_del.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_text_input_mode_persists_config(self):
        from app.services.chat_tools import create_workflow

        fake_wf = MagicMock()
        fake_wf.id = "wf-ti"
        fake_wf.name = "Bed Flow"
        fake_wf.save = AsyncMock()

        ctx = _make_context()
        steps = [{"name": "Pull plants", "type": "extraction", "extractions": ["plant", "bed"]}]
        with patch("app.services.workflow_service.create_workflow", new_callable=AsyncMock, return_value=fake_wf), \
             patch("app.services.workflow_service.add_step", new_callable=AsyncMock, return_value={"id": "s1"}), \
             patch("app.services.workflow_service.add_task", new_callable=AsyncMock, return_value={"id": "t1"}), \
             patch("app.services.chat_tools.Workflow.get", new_callable=AsyncMock, return_value=fake_wf):
            result = await create_workflow(ctx, "Bed Flow", steps, input_mode="text_input", confirmed=True)

        assert result["input_mode"] == "text_input"
        fake_wf.save.assert_awaited_once()
        assert fake_wf.input_config == {"trigger_type": "text_input"}

    @pytest.mark.asyncio
    async def test_text_input_requires_content_step(self):
        from app.services.chat_tools import create_workflow

        ctx = _make_context()
        # 'website' fetches a page but is not a content step that reads the input.
        steps = [{"name": "Fetch", "type": "website", "url": "https://example.com"}]
        result = await create_workflow(ctx, "Flow", steps, input_mode="text_input", confirmed=False)

        assert "error" in result
        assert "reads the input" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_invalid_input_mode(self):
        from app.services.chat_tools import create_workflow

        ctx = _make_context()
        result = await create_workflow(ctx, "Flow", [{"name": "S", "type": "summarize"}], input_mode="bogus")

        assert "error" in result
        assert "input_mode" in result["error"]

    @pytest.mark.asyncio
    async def test_adds_to_personal_library(self):
        from app.services.chat_tools import create_workflow

        fake_wf = MagicMock()
        fake_wf.id = "wf-lib"
        fake_wf.name = "Flow"

        fake_lib = MagicMock()
        fake_lib.id = "lib-1"

        ctx = _make_context()
        steps = [{"name": "Summarize", "type": "summarize"}]
        with patch("app.services.workflow_service.create_workflow", new_callable=AsyncMock, return_value=fake_wf), \
             patch("app.services.workflow_service.add_step", new_callable=AsyncMock, return_value={"id": "s1"}), \
             patch("app.services.workflow_service.add_task", new_callable=AsyncMock, return_value={"id": "t1"}), \
             patch("app.services.library_service.get_or_create_personal_library", new_callable=AsyncMock, return_value=fake_lib), \
             patch("app.services.library_service.add_item", new_callable=AsyncMock) as mock_add:
            result = await create_workflow(ctx, "Flow", steps, confirmed=True)

        assert result["workflow_id"] == "wf-lib"
        # Workflow registered in the personal library as a 'workflow' item.
        mock_add.assert_awaited_once()
        args = mock_add.await_args.args
        assert args[0] == "lib-1"      # personal library id
        assert args[2] == "wf-lib"     # workflow id
        assert args[3] == "workflow"   # kind
