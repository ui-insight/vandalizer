"""A document whose stored text is garbled is held back from the model, and a turn left with nothing readable is held
(chat_service._hold_back_low_quality_documents, _hold_message_for_unreadable_docs), unless
chat_config.doc_low_quality_hold_enabled turns it off."""
from types import SimpleNamespace

from app.services import chat_service
from app.services.context_budget import DocumentSegment

ON = {"chat_config": {"doc_low_quality_hold_enabled": True}}
OFF = {"chat_config": {"doc_low_quality_hold_enabled": False}}


def _doc(uuid, ratio, text="some text"):
    return SimpleNamespace(uuid=uuid, title=f"{uuid}.pdf", raw_text=text, extraction_nonletter_ratio=ratio)


def _segment(doc):
    return DocumentSegment(label=f"doc:{doc.title}", text=f"## Document: {doc.title}\n{doc.raw_text}",
                           source_uuid=doc.uuid)


def _hold(**over):
    kwargs = dict(document_uuids=["scan"], doc_segments=[], kb_sources=[], attachment_segments=[],
                  skipped_no_text=[], errored_docs=[])
    kwargs.update(over)
    return chat_service._hold_message_for_unreadable_docs(**kwargs)


def test_the_setting_is_on_by_default():
    assert chat_service._doc_low_quality_hold_enabled(None) is True
    assert chat_service._doc_low_quality_hold_enabled({"chat_config": {}}) is True
    assert chat_service._doc_low_quality_hold_enabled(ON) is True
    assert chat_service._doc_low_quality_hold_enabled(OFF) is False


def test_a_garbled_document_is_held_back_only_with_the_setting_on():
    scan, award = _doc("scan", 0.36), _doc("award", 0.0)
    legacy = _doc("legacy", None)  # never measured: not flagged
    segments = [_segment(scan), _segment(award), _segment(legacy)]
    docs = [scan, award, legacy]
    kept, held = chat_service._hold_back_low_quality_documents(docs, segments, ["scan.pdf"], OFF)
    assert kept is segments and held == set()
    kept, held = chat_service._hold_back_low_quality_documents(docs, segments, ["scan.pdf"], ON)
    assert [s.source_uuid for s in kept] == ["award", "legacy"] and held == {"scan"}
    # Nothing flagged: nothing held, whatever the setting.
    kept, held = chat_service._hold_back_low_quality_documents([award], [_segment(award)], [], ON)
    assert [s.source_uuid for s in kept] == ["award"] and held == set()


def test_a_turn_left_with_only_a_garbled_document_is_held_with_a_retry_pointer():
    msg = _hold(low_quality=["BLM notice.pdf"])
    assert msg is not None
    assert "BLM notice.pdf" in msg and "garbled" in msg
    assert '"Retry extraction"' in msg and "OCR" in msg and "would be a guess" in msg
    many = _hold(low_quality=["a.pdf", "b.pdf"])
    assert "them" in many and "each document" in many


def test_a_garbled_document_joins_the_other_unreadable_reasons():
    msg = _hold(skipped_no_text=["new.pdf"], low_quality=["scan.pdf"])
    assert "still being processed" in msg and "scan.pdf" in msg and "garbled" in msg
    msg = _hold(errored_docs=["broken.pdf"], low_quality=["scan.pdf"])
    assert "extraction failed" in msg and "scan.pdf" in msg and "garbled" in msg
    msg = _hold(errored_docs=["budget.xlsx"], final_failures=["budget.xlsx"], low_quality=["scan.pdf"])
    assert "retrying won't help" in msg and "scan.pdf" in msg


CHECK_ON = {"chat_config": {"doc_low_quality_hold_enabled": True, "doc_answer_check_after_hold_enabled": True}}
CHECK_AFTER_HOLD_OFF = {"chat_config": {"doc_low_quality_hold_enabled": True,
                                        "doc_answer_check_after_hold_enabled": False}}


def test_the_answer_check_reads_only_what_the_model_read_after_a_hold():
    scan, award = _doc("scan", 0.36), _doc("award", 0.0)
    docs = [scan, award]
    # Setting off: every document, and out of scope for the garbled one, as before.
    kept, garbled = chat_service._documents_for_answer_check(docs, ["scan.pdf"], {"scan"}, CHECK_AFTER_HOLD_OFF)
    assert kept is docs and garbled is True
    # On by default.
    kept, garbled = chat_service._documents_for_answer_check(docs, ["scan.pdf"], {"scan"}, ON)
    assert [d.uuid for d in kept] == ["award"] and garbled is False
    kept, garbled = chat_service._documents_for_answer_check(docs, ["scan.pdf"], {"scan"}, CHECK_AFTER_HOLD_OFF)
    assert kept is docs and garbled is True
    # Setting on and the scan held back: just the award, and in scope again.
    kept, garbled = chat_service._documents_for_answer_check(docs, ["scan.pdf"], {"scan"}, CHECK_ON)
    assert [d.uuid for d in kept] == ["award"] and garbled is False
    # Nothing held (the hold off, or nothing garbled): unchanged whatever the setting.
    kept, garbled = chat_service._documents_for_answer_check(docs, ["scan.pdf"], set(), CHECK_ON)
    assert kept is docs and garbled is True
    kept, garbled = chat_service._documents_for_answer_check([award], [], set(), CHECK_ON)
    assert kept == [award] and garbled is False


def test_a_garbled_document_left_in_context_still_keeps_the_check_off():
    held, other_scan, award = _doc("held", 0.36), _doc("other", 0.40), _doc("award", 0.0)
    kept, garbled = chat_service._documents_for_answer_check(
        [held, other_scan, award], ["held.pdf", "other.pdf"], {"held"}, CHECK_ON)
    assert [d.uuid for d in kept] == ["other", "award"] and garbled is True


def test_after_a_hold_the_check_is_in_scope_on_the_readable_document():
    from app.services import chat_doc_answer_check

    scan, award = _doc("scan", 0.36, "x" * 80000), _doc("award", 0.0, "y" * 9000)
    kept, garbled = chat_service._documents_for_answer_check([scan, award], ["scan.pdf"], {"scan"}, CHECK_ON)

    def scope(documents, low_quality):
        return chat_doc_answer_check.in_scope(
            documents_whole=[True] * len(documents), document_chars=sum(len(d.raw_text) for d in documents),
            knowledge_bases=False, other_attachments=False, low_quality=low_quality, tool_results=[])
    assert scope(kept, garbled) is True
    # Before: the scan's 80,000 characters and its garbled text both kept the check off.
    assert scope([scan, award], True) is False


LIST_TOOLS_ON = {"chat_config": {"doc_low_quality_hold_enabled": True,
                                 "doc_low_quality_hold_list_tools_enabled": True}}
LIST_TOOLS_OFF = {"chat_config": {"doc_low_quality_hold_enabled": True,
                                  "doc_low_quality_hold_list_tools_enabled": False}}


def test_the_list_and_tools_setting_needs_the_hold():
    assert chat_service._doc_low_quality_hold_list_tools_enabled(LIST_TOOLS_ON) is True
    assert chat_service._doc_low_quality_hold_list_tools_enabled(ON) is True  # on by default
    assert chat_service._doc_low_quality_hold_list_tools_enabled(None) is True
    assert chat_service._doc_low_quality_hold_list_tools_enabled(LIST_TOOLS_OFF) is False
    assert chat_service._doc_low_quality_hold_list_tools_enabled(
        {"chat_config": {"doc_low_quality_hold_enabled": False,
                         "doc_low_quality_hold_list_tools_enabled": True}}) is False


def test_a_held_back_document_is_listed_as_unreadable_without_its_uuid():
    scan, award = _doc("scan-uuid", 0.36), _doc("award-uuid", 0.0)
    out = chat_service._build_open_documents_block([scan, award], held_back={"scan-uuid"})
    assert '"scan-uuid.pdf" — not readable' in out and "scan-uuid)" not in out
    assert '"Retry extraction"' in out
    assert '"award-uuid.pdf" (uuid: award-uuid)' in out
    # Without the setting (no held_back): every document with its uuid, as before.
    before = chat_service._build_open_documents_block([scan, award])
    assert '"scan-uuid.pdf" (uuid: scan-uuid)' in before and "not readable" not in before


def _tool_doc(uuid, ratio):
    return SimpleNamespace(uuid=uuid, title=f"{uuid}.pdf", extension=".pdf", num_pages=2, raw_text="text " * 50,
                           text_markers=None, team_id="team1", user_id="user1", extraction_nonletter_ratio=ratio,
                           task_status="complete")


def _tool_ctx(cfg):
    deps = SimpleNamespace(team_id="team1", user_id="user1", context_document_uuids=["award"],
                           documents_in_context={}, tool_result_budget=None, system_config_doc=cfg)
    return SimpleNamespace(deps=deps, messages=[])


def _find_one(*docs):
    from unittest.mock import AsyncMock, patch
    p = patch("app.services.chat_tools.SmartDocument")
    p.start().find_one = AsyncMock(side_effect=list(docs))
    return p


async def test_the_document_tools_refuse_a_garbled_document_with_the_setting_on():
    from app.services import chat_tools

    p = _find_one(_tool_doc("scan", 0.36))
    try:
        out = await chat_tools.get_document_text(_tool_ctx(LIST_TOOLS_ON), "scan")
    finally:
        p.stop()
    assert "garbled" in out["error"] and "Retry extraction" in out["hint"] and "text" not in out

    p = _find_one(_tool_doc("scan", 0.36))
    try:
        out = await chat_tools.search_attached_documents(_tool_ctx(LIST_TOOLS_ON), "funding", document_uuid="scan")
    finally:
        p.stop()
    assert "garbled" in out["error"] and "passages" not in out

    p = _find_one(_tool_doc("scan", 0.36))
    try:
        out = await chat_tools.analyze_documents(_tool_ctx(LIST_TOOLS_ON), "summarise", ["scan"])
    finally:
        p.stop()
    assert out.get("error")  # the only document was skipped, so nothing was analysed


async def test_the_document_tools_read_as_before_without_the_setting_or_for_a_readable_document():
    from app.services import chat_tools

    for cfg, ratio in ((LIST_TOOLS_OFF, 0.36), (LIST_TOOLS_ON, 0.0)):
        p = _find_one(_tool_doc("doc", ratio))
        try:
            out = await chat_tools.get_document_text(_tool_ctx(cfg), "doc")
        finally:
            p.stop()
        assert "garbled" not in str(out.get("error") or "") and out.get("text")


def test_no_hold_while_anything_readable_remains():
    assert _hold(doc_segments=["## Document: award"], low_quality=["scan.pdf"]) is None
    assert _hold(kb_sources=[{"x": 1}], low_quality=["scan.pdf"]) is None
    assert _hold(attachment_segments=["web"], low_quality=["scan.pdf"]) is None
    # Without held-back documents the hold is as before.
    assert _hold() is None


def test_the_check_names_held_back_documents_only_with_its_setting():
    scan, award = _doc("scan", 0.36), _doc("award", 0.0)
    both = {"chat_config": {"doc_answer_check_after_hold_enabled": True, "doc_answer_check_held_target_enabled": True}}
    assert chat_service._held_back_titles_for_check([scan, award], {"scan"}, both) == ["scan.pdf"]
    assert chat_service._held_back_titles_for_check([scan, award], set(), both) == []
    assert chat_service._held_back_titles_for_check([scan, award], {"scan"}, CHECK_ON) == ["scan.pdf"]  # on by default
    target_off = {"chat_config": {"doc_answer_check_after_hold_enabled": True,
                                  "doc_answer_check_held_target_enabled": False}}
    assert chat_service._held_back_titles_for_check([scan, award], {"scan"}, target_off) == []
    assert chat_service._held_back_titles_for_check(
        [scan, award], {"scan"}, {"chat_config": {"doc_answer_check_after_hold_enabled": False,
                                                  "doc_answer_check_held_target_enabled": True}}) == []
