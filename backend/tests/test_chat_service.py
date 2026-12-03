"""Tests for app.services.chat_service — _ThinkTagParser and _extract_event_content.

The streaming chat functions are tested via integration tiers; here we focus
on the deterministic parsing helpers that can be unit-tested without LLM calls.
"""

from unittest.mock import MagicMock

import pytest


@pytest.mark.parametrize("tool_name", ["create_html_artifact", "revise_html_artifact"])
@pytest.mark.parametrize("args", ['{"html":"<table>', {"title": "Matrix", "html": "<table>"}])
def test_truncated_page_arguments_are_rejected_even_when_json_is_valid(tool_name, args):
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from app.services.chat_service import _check_response_size, _classify_stream_error, _OutputLimitExceeded
    from app.services.artifacts import PAGE_TOO_LARGE_MESSAGE

    response = ModelResponse(parts=[ToolCallPart(tool_name, args)], finish_reason="length")
    with pytest.raises(_OutputLimitExceeded) as error:
        _check_response_size(response)
    assert _classify_stream_error(error.value) == ("warning", PAGE_TOO_LARGE_MESSAGE)


def test_small_page_response_is_not_rejected():
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from app.services.chat_service import _check_response_size

    _check_response_size(ModelResponse(parts=[ToolCallPart(
        "create_html_artifact", {"title": "First ten rows", "html": "<table></table>"},
    )], finish_reason="tool_call"))


def test_sdk_output_exhaustion_is_actionable_without_mislabeling_other_errors():
    from pydantic_ai.exceptions import IncompleteToolCall
    from app.services.chat_service import _classify_stream_error
    from app.services.artifacts import PAGE_TOO_LARGE_MESSAGE

    assert _classify_stream_error(IncompleteToolCall("private provider details"), preparing_page=True) == (
        "warning", PAGE_TOO_LARGE_MESSAGE,
    )
    severity, message = _classify_stream_error(IncompleteToolCall("private provider details"))
    assert severity == "warning" and "split" in message and "page" not in message
    assert _classify_stream_error(ValueError("unrelated bug"), preparing_page=True)[0] == "error"


# ---------------------------------------------------------------------------
# _ThinkTagParser
# ---------------------------------------------------------------------------


class TestThinkTagParser:
    def _make(self):
        from app.services.chat_service import _ThinkTagParser
        return _ThinkTagParser()

    def test_plain_text_passes_through(self):
        p = self._make()
        result = p.feed("Hello world")
        # May hold back a few chars for safety
        texts = [c for k, c in result if k == "text"]
        assert "".join(texts).startswith("Hello")

    def test_detects_think_block(self):
        p = self._make()
        result = p.feed("<think>reasoning here</think>visible")
        kinds = [k for k, _ in result]
        assert "thinking" in kinds
        assert "text" in kinds

    def test_thinking_content_captured(self):
        p = self._make()
        result = p.feed("<thinking>deep thought</thinking>answer")
        thinking_parts = [c for k, c in result if k == "thinking"]
        assert any("deep thought" in t for t in thinking_parts)

    def test_flush_emits_remaining(self):
        p = self._make()
        # Feed text that ends with '<' so parser holds it back
        p.feed("partial<")
        result = p.flush()
        assert len(result) > 0
        assert result[0][0] == "text"

    def test_flush_empty_when_nothing_pending(self):
        p = self._make()
        # Feed enough to emit everything, then flush
        p.feed("hello world this is a long enough string")
        p.flush()
        p.pending = ""
        result = p.flush()
        assert result == []

    def test_streaming_across_chunks(self):
        p = self._make()
        # Split a think tag across two chunks
        r1 = p.feed("before<thi")
        r2 = p.feed("nk>inside</think>after")
        r3 = p.flush()

        all_parts = r1 + r2 + r3
        text_parts = "".join(c for k, c in all_parts if k == "text")
        think_parts = "".join(c for k, c in all_parts if k == "thinking")

        assert "before" in text_parts
        assert "after" in text_parts
        assert "inside" in think_parts

    def test_nested_angle_brackets_dont_break(self):
        p = self._make()
        result = p.feed("x < 5 and y > 3")
        all_text = "".join(c for k, c in result if k == "text")
        # Should preserve the comparison operators
        flush = p.flush()
        all_text += "".join(c for k, c in flush if k == "text")
        assert "x" in all_text

    def test_multiple_think_blocks(self):
        p = self._make()
        result = p.feed("<think>first</think>middle<think>second</think>end")
        flush = p.flush()
        all_parts = result + flush

        thinking = [c for k, c in all_parts if k == "thinking"]
        text = [c for k, c in all_parts if k == "text"]

        assert any("first" in t for t in thinking)
        assert any("second" in t for t in thinking)
        assert any("middle" in t for t in text)


# ---------------------------------------------------------------------------
# _extract_event_content
# ---------------------------------------------------------------------------


class TestExtractEventContent:
    def test_text_part_start_event(self):
        from app.services.chat_service import _extract_event_content
        from pydantic_ai.messages import PartStartEvent, TextPart

        event = PartStartEvent(index=0, part=TextPart(content="hello"))
        content, is_thinking = _extract_event_content(event)
        assert content == "hello"
        assert is_thinking is False

    def test_thinking_part_start_event(self):
        from app.services.chat_service import _extract_event_content
        from pydantic_ai.messages import PartStartEvent, ThinkingPart

        event = PartStartEvent(index=0, part=ThinkingPart(content="reasoning"))
        content, is_thinking = _extract_event_content(event)
        assert content == "reasoning"
        assert is_thinking is True

    def test_text_part_delta_event(self):
        from app.services.chat_service import _extract_event_content
        from pydantic_ai.messages import PartDeltaEvent, TextPartDelta

        event = PartDeltaEvent(index=0, delta=TextPartDelta(content_delta="more text"))
        content, is_thinking = _extract_event_content(event)
        assert content == "more text"
        assert is_thinking is False

    def test_thinking_part_delta_event(self):
        from app.services.chat_service import _extract_event_content
        from pydantic_ai.messages import PartDeltaEvent, ThinkingPartDelta

        event = PartDeltaEvent(index=0, delta=ThinkingPartDelta(content_delta="more thought"))
        content, is_thinking = _extract_event_content(event)
        assert content == "more thought"
        assert is_thinking is True

    def test_unrecognized_event_returns_none(self):
        from app.services.chat_service import _extract_event_content

        # A plain object that isn't PartStartEvent or PartDeltaEvent
        event = object()
        content, is_thinking = _extract_event_content(event)
        assert content is None


class TestBuildInterruptedBody:
    """Guards the user/assistant pairing invariant on stream failures.

    chat.py persists the user message before streaming. If the LLM call
    times out or is cancelled, _save_failed_assistant_turn uses this helper
    to compose a placeholder so the conversation never has consecutive user
    turns (which pydantic-ai rejects on the next request).
    """

    def test_partial_text_is_preserved_with_interrupted_suffix(self):
        from app.services.chat_service import _build_interrupted_body

        body = _build_interrupted_body(["Hello ", "world"], "client disconnected")
        assert body.startswith("Hello world")
        assert "interrupted" in body
        assert "client disconnected" in body

    def test_no_partial_yields_no_response_placeholder(self):
        from app.services.chat_service import _build_interrupted_body

        body = _build_interrupted_body([], "request timed out")
        assert "no response" in body
        assert "request timed out" in body

    def test_strips_residual_think_tags_from_partial(self):
        from app.services.chat_service import _build_interrupted_body

        body = _build_interrupted_body(
            ["<think>internal monologue</think>visible answer"],
            "connection closed",
        )
        assert "internal monologue" not in body
        assert "visible answer" in body

    def test_kb_snippet_numbers_are_expanded_in_a_cut_off_answer(self):
        from app.services.chat_service import _build_interrupted_body

        sources = [{"ref": 2, "cite_label": "PAPPG.pdf, p. 54"}]
        body = _build_interrupted_body(["The cap is 12 months [S2] and"], "client disconnected", sources)
        assert "[S2]" not in body
        assert "[Source: PAPPG.pdf, p. 54]" in body

    def test_whitespace_only_partial_treated_as_empty(self):
        from app.services.chat_service import _build_interrupted_body

        body = _build_interrupted_body(["   \n  "], "context over budget")
        assert body.startswith("_(no response")
        assert "context over budget" in body


# ---------------------------------------------------------------------------
# _build_project_context — the block that makes the agent project-aware
# ---------------------------------------------------------------------------


class TestBuildProjectContext:
    @pytest.mark.asyncio
    async def test_empty_when_project_unauthorized(self):
        from unittest.mock import AsyncMock, patch

        from app.services import chat_service, project_service

        # The helper imports project_service lazily; patch on the module singleton.
        with patch.object(project_service, "get_authorized_project",
                          AsyncMock(return_value=None)):
            out = await chat_service._build_project_context("missing", MagicMock())
        assert out == ""

    @pytest.mark.asyncio
    async def test_includes_title_state_role_and_pin_target_ids(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from app.services import chat_service, project_service

        project = SimpleNamespace(
            uuid="p1", title="NIH R01", state="active", description="Grant",
        )
        overview = {
            "role": "owner",
            "capabilities": {
                "files": {"count": 4, "folders": 1},
                "knowledge": {"ready": True, "documents": 3},
            },
        }
        pins = [
            {"pin_type": "workflow", "target_id": "wf-1", "name": "Compliance check"},
            {"pin_type": "extraction", "target_id": "ss-1", "name": "Budget fields"},
        ]
        with (
            patch.object(project_service, "get_authorized_project",
                        AsyncMock(return_value=project)),
            patch.object(project_service, "get_project_overview",
                        AsyncMock(return_value=overview)),
            patch.object(project_service, "list_pins",
                        AsyncMock(return_value=pins)),
        ):
            out = await chat_service._build_project_context("p1", MagicMock())

        assert "NIH R01" in out
        assert "state: active" in out
        assert "their role: owner" in out
        assert "wf-1" in out and "ss-1" in out  # target_ids the agent runs with
        assert "WHOLE workspace" in out  # the do-not-narrow instruction


# ---------------------------------------------------------------------------
# _brand_org_text — white-label identity branding
# ---------------------------------------------------------------------------


class TestBrandOrgText:
    def _brand(self, text, org):
        from app.services.chat_service import _brand_org_text
        return _brand_org_text(text, org)

    def test_default_deploy_is_unchanged(self):
        text = "You are Vandalizer, built for research administration at the University of Idaho."
        # Empty org and the literal default both mean "use built-in defaults".
        assert self._brand(text, "") == text
        assert self._brand(text, "Vandalizer") == text

    def test_custom_org_swaps_product_name(self):
        out = self._brand("You are the Vandalizer assistant.", "Acme Research")
        assert "Vandalizer" not in out
        assert "Acme Research" in out

    def test_custom_org_drops_home_institution(self):
        # White-label deploys are not the University of Idaho — the geography
        # must not leak once a custom org name is configured.
        text = (
            "You are Vandalizer, a document intelligence assistant built for "
            "research administration at the University of Idaho."
        )
        out = self._brand(text, "Boise State University")
        assert "University of Idaho" not in out
        assert "built for research administration." in out

    def test_custom_org_drops_institution_first_session_phrasing(self):
        text = "You are the assistant, built at the University of Idaho for research administration."
        out = self._brand(text, "Acme")
        assert "University of Idaho" not in out
        assert "built for research administration" in out


# ---------------------------------------------------------------------------
# _classify_stream_error — never leak raw exceptions to the user
# ---------------------------------------------------------------------------


class TestClassifyStreamError:
    def _classify(self, exc):
        from app.services.chat_service import _classify_stream_error
        return _classify_stream_error(exc)

    def test_context_length_is_a_warning(self):
        severity, msg = self._classify(Exception("This exceeds model's maximum context length"))
        assert severity == "warning"
        assert "too large" in msg

    def test_transient_gateway_is_a_warning(self):
        severity, msg = self._classify(Exception("502 bad gateway"))
        assert severity == "warning"
        assert "try again" in msg.lower()

    def test_unexpected_error_does_not_leak_raw_exception(self):
        secret = "Traceback: psycopg2.OperationalError at 10.0.0.5:5432"
        severity, msg = self._classify(Exception(secret))
        assert severity == "error"
        # The raw exception text must not reach the user-facing message.
        assert secret not in msg
        assert "10.0.0.5" not in msg
        assert "went wrong" in msg.lower()


# ---------------------------------------------------------------------------
# _hold_message_for_unreadable_docs — don't hallucinate about unread files
# ---------------------------------------------------------------------------


class TestHoldMessageForUnreadableDocs:
    """The user attaches a doc that's still OCR-processing (or that failed
    extraction) and asks a question. chat_stream must NOT run the agent — it
    would confabulate about a file it never read — and instead return an honest
    holding reply. This covers the decision + wording; chat_stream wires it to
    a stream-and-return."""

    def _hold(self, **over):
        from app.services.chat_service import _hold_message_for_unreadable_docs

        kwargs = dict(
            document_uuids=["doc-1"],
            doc_segments=[],
            kb_sources=[],
            attachment_segments=[],
            skipped_no_text=[],
            errored_docs=[],
        )
        kwargs.update(over)
        return _hold_message_for_unreadable_docs(**kwargs)

    def test_holds_when_doc_still_processing(self):
        msg = self._hold(skipped_no_text=["19E777.pdf"])
        assert msg is not None
        assert "19E777.pdf" in msg
        assert "still being processed" in msg

    def test_holds_when_doc_extraction_failed(self):
        msg = self._hold(errored_docs=["19E777.pdf"])
        assert msg is not None
        assert "extraction failed" in msg
        assert "Retry extraction" in msg

    def test_a_damaged_file_is_not_sent_to_retry(self):
        # #1021: a damaged workbook's failure is final; "Retry extraction"
        # reads the same bytes again and can never work.
        msg = self._hold(errored_docs=["budget.xlsx"], final_failures=["budget.xlsx"])
        assert "budget.xlsx" in msg
        assert "Retry extraction" not in msg
        assert "retrying won't help" in msg and "upload it again" in msg

    def test_mixed_failures_offer_retry_only_for_the_others(self):
        msg = self._hold(errored_docs=["budget.xlsx", "scan.pdf"], final_failures=["budget.xlsx"])
        assert "retrying won't help" in msg
        assert 'For the others, open the document and use "Retry extraction"' in msg

    def test_processing_takes_priority_and_pluralizes(self):
        msg = self._hold(skipped_no_text=["a.pdf", "b.pdf"], errored_docs=["c.pdf"])
        assert "they are" in msg and "them" in msg  # plural phrasing
        assert "still being processed" in msg  # not-ready wins over failed

    def test_no_hold_when_a_doc_is_readable(self):
        # One doc produced text → run the agent normally.
        assert self._hold(doc_segments=["## Document: x"], skipped_no_text=["y.pdf"]) is None

    def test_no_hold_with_kb_or_attachment_grounding(self):
        assert self._hold(kb_sources=[{"x": 1}], skipped_no_text=["y.pdf"]) is None
        assert self._hold(attachment_segments=["web"], skipped_no_text=["y.pdf"]) is None

    def test_no_hold_when_no_docs_attached(self):
        # Plain chat with no document context — never holds.
        assert self._hold(document_uuids=[], skipped_no_text=[]) is None


# ---------------------------------------------------------------------------
# create_chat_agent grounding-prompt delivery (regression)
# ---------------------------------------------------------------------------


class TestChatAgentGroundingEveryTurn:
    """The grounding prompt must reach the model on EVERY turn, not just the
    first message of a conversation.

    pydantic-ai injects a static ``system_prompt`` only when ``message_history``
    is empty (``_agent_graph``: ``if not messages: parts.extend(_sys_parts())``).
    Multi-turn chat rebuilds history from stored ChatMessage text, which carries
    no system prompt, so ``create_chat_agent(..., system_prompt=)`` silently
    dropped the KB cite-by-filename / refuse-when-unsupported guardrails on every
    follow-up question — an out-of-scope question that was refused in a fresh
    chat would get answered as a follow-up. The fix passes the prompt as
    ``instructions``, which pydantic-ai re-sends on every model request.
    """

    def _agent_capturing_instructions(self, monkeypatch, prompt):
        """Build a real create_chat_agent whose model records the
        ``instructions`` seen on each request, with no network/config deps."""
        from pydantic_ai.models.function import FunctionModel
        from pydantic_ai.messages import ModelResponse, TextPart
        from app.services import llm_service

        seen: list = []

        def fn(messages, info):
            seen.append(getattr(messages[-1], "instructions", "NO_ATTR"))
            return ModelResponse(parts=[TextPart("ok")])

        monkeypatch.setattr(llm_service, "get_agent_model", lambda *a, **k: FunctionModel(fn))
        monkeypatch.setattr(llm_service, "build_thinking_model_settings", lambda *a, **k: {})
        agent = llm_service.create_chat_agent("test-model", system_prompt=prompt)
        return agent, seen

    @pytest.mark.asyncio
    async def test_prompt_delivered_on_followup_turn(self, monkeypatch):
        prompt = "GROUNDING: refuse when the snippets don't support an answer."
        agent, seen = self._agent_capturing_instructions(monkeypatch, prompt)

        first = await agent.run("an out-of-scope question")
        # Replay history exactly as multi-turn chat does, then ask again.
        await agent.run("another out-of-scope question", message_history=first.new_messages())

        assert seen == [prompt, prompt], (
            "grounding prompt must be present on the follow-up turn, not just "
            f"the first; saw {seen}"
        )


# ---------------------------------------------------------------------------
# Citation persistence
# ---------------------------------------------------------------------------


class TestCitationPersistence:
    def _citation(self, **overrides):
        base = {
            "document_id": "src-1",
            "document_title": "budget.xlsx",
            "page": None,
            "sheet": "Year 1",
            "chunk_id": "src-1_chunk_3",
            "score": 0.42,
            "similarity": 0.79,
            "content_preview": "| Category | Amount |",
        }
        base.update(overrides)
        return base

    def test_chat_message_to_dict_includes_citations(self):
        from app.models.chat import ChatMessage, ChatRole

        msg = ChatMessage.model_construct(
            role=ChatRole.ASSISTANT,
            message="answer",
            citations=[self._citation()],
        )
        d = msg.to_dict()
        assert d["citations"] == [self._citation()]

    def test_chat_message_to_dict_omits_absent_citations(self):
        from app.models.chat import ChatMessage, ChatRole

        msg = ChatMessage.model_construct(
            role=ChatRole.ASSISTANT, message="answer", citations=None,
        )
        assert "citations" not in msg.to_dict()

    def test_chat_message_to_dict_carries_unsupported_figures(self):
        from app.models.chat import ChatMessage, ChatRole

        msg = ChatMessage.model_construct(
            role=ChatRole.ASSISTANT, message="It is $750,000.",
            unsupported_figures=["$750,000"],
        )
        assert msg.to_dict()["unsupported_figures"] == ["$750,000"]
        bare = ChatMessage.model_construct(
            role=ChatRole.ASSISTANT, message="answer", unsupported_figures=None,
        )
        assert "unsupported_figures" not in bare.to_dict()

    @pytest.mark.asyncio
    async def test_finalize_passes_unsupported_figures_to_add_message(self):
        from app.services.chat_service import _finalize

        conversation = self._finalize_conversation()
        await _finalize(
            conversation, "It is $750,000.", [], None, None, "user-1",
            unsupported_figures=["$750,000"],
        )
        _, kwargs = conversation.add_message.await_args
        assert kwargs["unsupported_figures"] == ["$750,000"]

    def test_chat_message_to_dict_carries_unsupported_citations(self):
        from app.models.chat import ChatMessage, ChatRole

        msg = ChatMessage.model_construct(
            role=ChatRole.ASSISTANT, message="answer",
            unsupported_citations=["2 CFR 200.332"],
        )
        assert msg.to_dict()["unsupported_citations"] == ["2 CFR 200.332"]
        bare = ChatMessage.model_construct(
            role=ChatRole.ASSISTANT, message="answer", unsupported_citations=None,
        )
        assert "unsupported_citations" not in bare.to_dict()

    @pytest.mark.asyncio
    async def test_finalize_passes_unsupported_citations_to_add_message(self):
        from app.services.chat_service import _finalize

        conversation = self._finalize_conversation()
        await _finalize(
            conversation, "answer", [], None, None, "user-1",
            unsupported_citations=["2 CFR 200.332"],
        )
        _, kwargs = conversation.add_message.await_args
        assert kwargs["unsupported_citations"] == ["2 CFR 200.332"]

    def test_cited_source_texts_splits_kb_snippets_by_source(self):
        from app.services.chat_service import _cited_source_texts
        from app.services.context_budget import DocumentSegment

        kb = DocumentSegment(label="kb", text=(
            "\n\n## Retrieved Knowledge Base Snippets\n_preamble_\n"
            "\n**Source: 2 CFR 200.332 (p. 1)**\neCFR page title only\n"
            "\n**Source: Subpart F (p. 4)**\nsingle audit text\n"
            "\n**Source: 2 CFR 200.332 (p. 1)**\nmore title chrome\n"
        ))
        doc = DocumentSegment(label="doc:award.pdf", text="## Document: award.pdf\nbody")
        texts = _cited_source_texts([kb, doc, DocumentSegment(label="onboarding", text="x")])

        assert set(texts) == {"2 CFR 200.332 (p. 1)", "Subpart F (p. 4)", "award.pdf"}
        assert "eCFR page title only" in texts["2 CFR 200.332 (p. 1)"]
        assert "more title chrome" in texts["2 CFR 200.332 (p. 1)"]
        assert "single audit" not in texts["2 CFR 200.332 (p. 1)"]
        assert "body" in texts["award.pdf"]

    @pytest.mark.asyncio
    async def test_cited_source_texts_reads_what_render_kb_segment_writes(self):
        """Pinned to the real renderer, not a hand-written heading: a heading
        format change (e.g. numbered snippets) must not silently empty the map
        and flag every KB citation."""
        from unittest.mock import AsyncMock, patch

        from app.services import chat_service

        results = [
            {
                "content": f"passage about subrecipient monitoring {i}",
                "metadata": {"source_name": name, "source_id": f"src-{i}", "page": p},
                "chunk_id": f"c{i}",
            }
            for i, (name, p) in enumerate([("PAPPG.pdf", 54), ("Subpart F", 4)], start=1)
        ]
        with patch(
            "app.services.knowledge_service.resolve_openable_documents",
            new=AsyncMock(return_value={}),
        ):
            segment, _ = await chat_service._render_kb_segment(results, "q")

        texts = chat_service._cited_source_texts([segment])
        assert len(texts) == 2
        assert any(n.startswith("PAPPG.pdf") and "passage about subrecipient monitoring 1" in t
                   for n, t in texts.items())

    def test_cited_source_texts_accepts_numbered_headings(self):
        from app.services.chat_service import _cited_source_texts
        from app.services.context_budget import DocumentSegment

        kb = DocumentSegment(label="kb", text=(
            "\n**[S1] Source: PAPPG.pdf (p. ~54)**\nfirst\n"
            "\n**[S2] Source: Subpart F (p. 4)**\nsecond\n"
        ))
        texts = _cited_source_texts([kb])
        assert set(texts) == {"PAPPG.pdf (p. ~54)", "Subpart F (p. 4)"}
        assert "first" in texts["PAPPG.pdf (p. ~54)"]

    def test_chat_message_to_dict_carries_silence_inferences(self):
        """#1012: a sentence that read a gap in the sources as a rule is kept
        with the message so the note survives a reload."""
        from app.models.chat import ChatMessage, ChatRole

        sentence = "The notice does not set a page limit, so it may be any length."
        msg = ChatMessage.model_construct(
            role=ChatRole.ASSISTANT, message=sentence, silence_inferences=[sentence],
        )
        assert msg.to_dict()["silence_inferences"] == [sentence]
        bare = ChatMessage.model_construct(
            role=ChatRole.ASSISTANT, message="answer", silence_inferences=None,
        )
        assert "silence_inferences" not in bare.to_dict()

    @pytest.mark.asyncio
    async def test_finalize_passes_silence_inferences_to_add_message(self):
        from app.services.chat_service import _finalize

        conversation = self._finalize_conversation()
        await _finalize(
            conversation, "It may be any length.", [], None, None, "user-1",
            silence_inferences=["It may be any length."],
        )
        _, kwargs = conversation.add_message.await_args
        assert kwargs["silence_inferences"] == ["It may be any length."]

    def _finalize_conversation(self):
        """MagicMock with concrete post-turn bookkeeping fields — _finalize
        reads resume/anchor state, and bare Mock attributes are truthy."""
        from unittest.mock import AsyncMock

        conversation = MagicMock()
        conversation.add_message = AsyncMock()
        conversation.save = AsyncMock()
        conversation.resume_attempts = 0
        conversation.resume_pending = False
        conversation.messages = []
        return conversation

    async def test_finalize_passes_citations_to_add_message(self):
        from app.models.chat import ChatRole
        from app.services.chat_service import _finalize

        conversation = self._finalize_conversation()
        citations = [self._citation()]

        await _finalize(
            conversation, "answer", [], None, None, "user-1",
            citations=citations,
        )

        conversation.add_message.assert_awaited_once()
        args, kwargs = conversation.add_message.await_args
        assert args[0] == ChatRole.ASSISTANT
        assert kwargs["citations"] == citations
        conversation.save.assert_not_awaited()  # nothing dirty on this path

    async def test_finalize_resets_resume_state_on_success(self):
        from app.services.chat_service import _finalize

        conversation = self._finalize_conversation()
        conversation.resume_attempts = 2
        conversation.resume_pending = True

        await _finalize(conversation, "answer", [], None, None, "user-1")

        assert conversation.resume_attempts == 0
        assert conversation.resume_pending is False
        conversation.save.assert_awaited_once()

    async def test_finalize_stamps_usage_anchor(self):
        from app.services.chat_service import _finalize

        conversation = self._finalize_conversation()
        conversation.messages = ["m1", "m2"]

        await _finalize(
            conversation, "answer", [], None, None, "user-1",
            context_anchor_tokens=42_000,
        )

        assert conversation.last_context_tokens == 42_000
        assert conversation.last_context_message_count == 2
        conversation.save.assert_awaited_once()


class TestOpenDocumentsBlock:
    """The attachments block is the model's single source of truth for what is
    attached and must state that the model cannot remove any of it."""

    def _b(self, *args):
        from app.services.chat_service import _build_open_documents_block
        return _build_open_documents_block(*args)

    def test_no_attachments_returns_empty(self):
        assert self._b([]) == ""
        assert self._b([], [], []) == ""

    def test_lists_all_attachment_types(self):
        doc = MagicMock(title="Grant.pdf", uuid="u1")
        file_att = MagicMock(filename="notes.docx")
        url_att = MagicMock(title="NSF Policy", url="https://nsf.gov/x")
        out = self._b([doc], [file_att], [url_att])
        assert '"Grant.pdf" (uuid: u1)' in out
        assert "notes.docx" in out
        assert "NSF Policy" in out
        assert "https://nsf.gov/x" in out

    def test_states_it_cannot_remove_attachments(self):
        doc = MagicMock(title="Grant.pdf", uuid="u1")
        out = self._b([doc])
        assert "CANNOT" in out
        assert "✕" in out
        # Must not imply the model can clear the conversation itself.
        assert "no tool to clear the conversation" in out

    def test_attached_documents_are_the_default_target(self):
        # Support ticket: a NOA open in the viewer, "run it" → chat asked which
        # of two NOA files to use instead of running on the open one.
        out = self._b([MagicMock(title="NOA.pdf", uuid="u1")])
        assert "Do not ask which file" in out
        assert "do not offer" in out

    def test_agentic_prompt_names_the_block_it_relies_on(self):
        # The continuity rule pointed at "Documents open in this chat", a
        # heading no block has, so the model never matched it to the list.
        from app.services.llm_service import AGENTIC_CHAT_SYSTEM_PROMPT
        heading = self._b([MagicMock(title="NOA.pdf", uuid="u1")]).splitlines()[0]
        assert heading.removeprefix("## ") in AGENTIC_CHAT_SYSTEM_PROMPT
        assert "Documents open in this chat" not in AGENTIC_CHAT_SYSTEM_PROMPT
        assert "(doc:<uuid>)" in AGENTIC_CHAT_SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# No-document grounding
# ---------------------------------------------------------------------------


class TestNoDocumentPromptContent:
    """The no-document prompt must say the four things the branch depends on.

    Asserted as behavioural clauses rather than exact strings so the wording can
    be revised without breaking the suite.
    """

    def _prompt(self) -> str:
        from app.services.llm_service import NO_DOCUMENT_SYSTEM_PROMPT
        return NO_DOCUMENT_SYSTEM_PROMPT.lower()

    def test_states_that_no_document_is_available(self):
        assert "no document" in self._prompt()

    def test_forbids_inventing_document_specific_content(self):
        prompt = self._prompt()
        assert "invent" in prompt or "fabricat" in prompt

    def test_tells_the_model_to_ask_for_the_source(self):
        assert "attach" in self._prompt()

    def test_still_permits_general_knowledge_answers(self):
        assert "general" in self._prompt()

    def test_carries_the_shared_identity_preamble(self):
        from app.services.llm_service import (
            NO_DOCUMENT_SYSTEM_PROMPT,
            VANDALIZER_IDENTITY_PREAMBLE,
        )
        assert NO_DOCUMENT_SYSTEM_PROMPT.startswith(VANDALIZER_IDENTITY_PREAMBLE)


class TestNoDocumentGroundingEveryTurn:
    """The no-document grounding must survive follow-up turns.

    Same failure mode as TestChatAgentGroundingEveryTurn: a static
    ``system_prompt`` is injected by pydantic-ai only when message_history is
    empty, so a grounding rule delivered that way silently disappears on the
    second question — exactly when a user follows up on a fabricated answer.
    """

    @pytest.mark.asyncio
    async def test_no_document_prompt_delivered_on_followup_turn(self, monkeypatch):
        from pydantic_ai.models.function import FunctionModel
        from pydantic_ai.messages import ModelResponse, TextPart
        from app.services import llm_service

        seen: list = []

        def fn(messages, info):
            seen.append(getattr(messages[-1], "instructions", "NO_ATTR"))
            return ModelResponse(parts=[TextPart("ok")])

        monkeypatch.setattr(llm_service, "get_agent_model", lambda *a, **k: FunctionModel(fn))
        monkeypatch.setattr(llm_service, "build_thinking_model_settings", lambda *a, **k: {})
        agent = llm_service.create_chat_agent(
            "test-model", system_prompt=llm_service.NO_DOCUMENT_SYSTEM_PROMPT,
        )

        first = await agent.run("what is the total requested in this proposal?")
        await agent.run("what page did you get that from?", message_history=first.new_messages())

        # pydantic-ai strips surrounding whitespace from instructions, so compare
        # stripped rather than asserting the constant verbatim.
        expected = llm_service.NO_DOCUMENT_SYSTEM_PROMPT.strip()
        assert len(seen) == 2, f"expected two model requests; saw {len(seen)}"
        assert seen[0] == expected, "grounding missing on the first turn"
        assert seen[1] == expected, (
            "grounding must persist onto the follow-up turn — this is the turn "
            f"where a user challenges a fabricated answer; saw {seen[1]!r}"
        )


class TestNoDocumentChatRulesContent:
    """The reminder-block variant used by the streaming chat path must carry
    the same behavioural clauses as the standalone prompt."""

    def _rules(self) -> str:
        from app.services.llm_service import NO_DOCUMENT_CHAT_RULES
        return NO_DOCUMENT_CHAT_RULES.lower()

    def test_states_that_no_document_is_available(self):
        assert "no document" in self._rules()

    def test_forbids_inventing_document_specific_content(self):
        rules = self._rules()
        assert "invent" in rules or "fabricat" in rules

    def test_tells_the_model_to_ask_for_the_source(self):
        assert "attach" in self._rules()

    def test_still_permits_general_knowledge_answers(self):
        assert "general" in self._rules()

    def test_a_document_from_earlier_turns_is_reported_as_no_longer_attached(self):
        """Support ticket: a reopened chat had lost its document, and asked
        "What document is attached?" the model invented an explanation
        ("provided before the system confirmed the attachment status")."""
        rules = self._rules()
        assert "earlier messages" in rules
        assert "not attached now" in rules
        assert "do not invent a reason" in rules


class TestDocumentChatRulesContent:
    """Attached-document chat eval, 2026-10-31: asked for what the documents
    don't state, answers led with a real value that belonged to something else
    (a collaboration's total as one partner's award, the PI's months as the
    co-PI's, a storage window as a checkpoint reading, a TBN placeholder as a
    name) or divided a total by a head count."""

    def _rules(self) -> str:
        from app.services.llm_service import DOCUMENT_CHAT_RULES
        return DOCUMENT_CHAT_RULES

    def test_the_value_must_belong_to_what_was_asked(self):
        rules = self._rules()
        assert "same party, award, person, place and period" in rules
        assert "an allowed range or limit is not a measured reading" in rules
        assert "a placeholder" in rules and "is not a name" in rules
        assert "say first that it doesn't state what was asked" in rules

    def test_a_total_over_a_count_is_not_a_per_person_amount(self):
        assert "A total and a count do not state a per-person or per-item amount" in self._rules()
