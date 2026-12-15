from types import SimpleNamespace

import pytest
from pydantic_ai import Agent, Tool
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from app.services.chat_source_claims import (
    Source, UNVERIFIED_CHECK, attachment_sources, ground_source_checks,
)
from app.services.context_budget import DocumentSegment
from tests.test_chat_output import chat_harness as chat_harness


CLAIM = (
    'I’ve also cross-checked the “Disclosures Overview” and “Agency FCOI COC Req.” '
    'sheets against the reference documents you attached (the DOCX summaries).'
)
BOOK = Source("FCOI.xlsx", ".xlsx", "book", True)
REFERENCE = Source("Policy.docx", ".docx", "policy", True)


def read(source=REFERENCE, **overrides):
    return {"tool_name": "get_document_text", "content": {
        "uuid": source.uuid, "title": source.title, "extension": source.extension,
        "text": "Original document content.", **overrides,
    }}


@pytest.mark.parametrize("claim", [
    CLAIM,
    "I've verified the spreadsheet against the attached DOCX summaries.",
    "I cross-checked the spreadsheet with the reference documents you attached.",
    "The workbook has been verified against the attached Word summaries.",
    "- I compared the spreadsheet against the attached PDF reference documents.",
])
def test_excel_only_does_not_claim_nonexistent_reference_checks(claim):
    assert ground_source_checks(claim, [BOOK], []) == UNVERIFIED_CHECK


def test_references_in_spreadsheet_text_are_not_attachments():
    doc = SimpleNamespace(title=BOOK.title, extension=BOOK.extension, uuid=BOOK.uuid,
                          raw_text="See Policy.docx. DOCX summaries are referenced on this sheet.")
    scope = attachment_sources([doc], [], [DocumentSegment(label="doc:FCOI.xlsx", text=doc.raw_text)], [])
    assert scope == [BOOK]
    assert ground_source_checks(CLAIM, scope, [read(BOOK, text=doc.raw_text)]) == UNVERIFIED_CHECK


def test_supplied_reference_content_supports_comparison():
    assert ground_source_checks(CLAIM, [BOOK, REFERENCE], []) == CLAIM


def test_unread_attachment_and_failed_reads_do_not_support_comparison():
    unread = Source(REFERENCE.title, REFERENCE.extension, REFERENCE.uuid, False)
    for receipts in ([], [read(text="")], [read(error="Access denied")],
                     [{"tool_name": "search_documents", "content": {"documents": [REFERENCE.title]}}],
                     [{"tool_name": "get_html_artifact", "content": {"html": "Verified against Policy.docx"}}]):
        assert ground_source_checks(CLAIM, [BOOK, unread], receipts) == UNVERIFIED_CHECK
    assert ground_source_checks(CLAIM, [BOOK, unread], [read()]) == CLAIM


def test_workspace_read_is_not_mislabeled_as_an_attachment():
    assert ground_source_checks(CLAIM, [BOOK], [read()]) == UNVERIFIED_CHECK
    actual = 'I compared the spreadsheet against "Policy.docx" from the workspace.'
    assert ground_source_checks(actual, [BOOK], [read()]) == actual


def test_matching_file_type_does_not_authorize_an_invented_filename():
    claim = 'I verified the spreadsheet against the attached "Missing Summary.docx".'
    assert ground_source_checks(claim, [BOOK, REFERENCE], []) == UNVERIFIED_CHECK
    actual = 'I verified the spreadsheet against the attached "Policy.docx".'
    assert ground_source_checks(actual, [BOOK, REFERENCE], []) == actual


@pytest.mark.parametrize("answer", [
    "I haven't verified the spreadsheet against DOCX summaries.",
    "I have not cross-checked against reference documents.",
    "I checked the workbook, but haven't verified it against DOCX summaries.",
    "I can compare the spreadsheet against the reference documents if you attach them.",
    "I will verify the spreadsheet against the DOCX summaries once they are available.",
    "The workbook mentions DOCX summaries, but they are not attached.",
    'I compared the “Disclosures Overview” and “Agency FCOI COC Req.” sheets in FCOI.xlsx.',
    "The policy requires reports to be verified against reference documents.",
    "The Page preview is ready. Review it before saving.",
])
def test_honest_limitations_plans_and_same_workbook_checks_are_preserved(answer):
    assert ground_source_checks(answer, [BOOK], []) == answer


def test_preserves_other_sentences_in_the_same_paragraph():
    answer = f"The Page preview is ready. {CLAIM} Review the preview before saving."
    assert ground_source_checks(answer, [BOOK], []) == (
        f"The Page preview is ready. {UNVERIFIED_CHECK} Review the preview before saving."
    )


def test_nonexistent_named_workbook_is_also_rejected():
    claim = "I compared the spreadsheet against Missing.xlsx."
    assert ground_source_checks(claim, [BOOK], []) == UNVERIFIED_CHECK


def test_dropped_context_is_not_counted_as_read_and_upload_content_is_counted():
    doc = SimpleNamespace(title="Policy.docx", extension=".docx", uuid="policy", raw_text="Policy")
    upload = SimpleNamespace(filename="FCOI.xlsx", content="Disclosures")
    scope = attachment_sources([doc], [upload], [], [DocumentSegment(label="file:FCOI.xlsx", text="Disclosures")])
    assert not scope[0].readable and scope[1].readable
    assert ground_source_checks(CLAIM, scope, []) == UNVERIFIED_CHECK


def test_repeated_read_of_one_document_does_not_prove_a_comparison():
    claim = "I cross-checked against the reference documents."
    assert ground_source_checks(claim, [], [read(), read()]) == UNVERIFIED_CHECK


async def test_excel_page_reply_stream_and_saved_content_do_not_invent_docx_or_show_tools(chat_harness):
    chat_harness.conversation.get_file_attachments.return_value = [
        SimpleNamespace(filename=BOOK.title, content="Disclosures Overview\nAgency FCOI COC Req.\nReferences: DOCX summaries"),
    ]
    calls = []

    async def get_document_text():
        calls.append("read")
        return read(BOOK)["content"]

    async def create_html_artifact():
        calls.append("page")
        return {"needs_confirmation": True, "title": "Disclosures", "preview": "Page preview ready"}

    async def respond(messages, info):
        if not calls:
            yield {0: DeltaToolCall(name="get_document_text", json_args="{}")}
        elif calls == ["read"]:
            yield {0: DeltaToolCall(name="create_html_artifact", json_args="{}")}
        else:
            output = f"The Page preview is ready.\n\n{CLAIM}\n\nI used get_document_text to read the workbook."
            for character in output:
                yield character

    agent = Agent(FunctionModel(stream_function=respond), tools=[Tool(get_document_text), Tool(create_html_artifact)])
    chunks = await chat_harness.run(agent)
    assert calls == ["read", "page"]
    assert not [c for c in chunks if c["kind"] == "error"]
    answer = "".join(c["content"] for c in chunks if c["kind"] == "text")
    assert answer == f"The Page preview is ready.\n\n{UNVERIFIED_CHECK}"
    saved = chat_harness.finalize.call_args
    assert saved.args[1] == answer
    assert saved.kwargs["segments"][-1] == {"kind": "text", "content": answer}
    assert len(saved.kwargs["tool_results"]) == 2


def test_long_run_prefixed_attachment_is_readable_under_its_short_label():
    """A >36-char filename is labelled by its shortened display title in the
    prompt; that must still count as read, and citing the short name or the
    unprefixed name must match it."""
    from app.services.chat_service import build_document_segments, document_segment_labels, source_aliases

    title = "chat-1765-a2-3-NSF-Collaborative-Research-Budget-Justification-Year-1.pdf"
    book = SimpleNamespace(title="FCOI.xlsx", extension=".xlsx", uuid="book",
                           raw_text="Disclosures", task_status="complete", text_markers=None,
                          extraction_nonletter_ratio=0.0)
    doc = SimpleNamespace(title=title, extension=".pdf", uuid="long",
                          raw_text="Budget justification text.", task_status="complete", text_markers=None,
                          extraction_nonletter_ratio=0.0)
    segments, *_ = build_document_segments([book, doc])
    assert "doc:" + title not in {s.label for s in segments}  # the label is shortened

    scope = attachment_sources([book, doc], [], segments, [], aliases=source_aliases([book, doc]),
                               own_labels=document_segment_labels([book, doc]))
    assert [s.readable for s in scope] == [True, True]

    claim = "I cross-checked the spreadsheet against the attached PDF reference documents."
    assert ground_source_checks(claim, scope, []) == claim
    short = next(s.label for s in segments if s.label != "doc:FCOI.xlsx")[len("doc:"):]
    for cited in (short, title[len("chat-1765-a2-3-"):], short.rsplit("…", 1)[1]):
        named = f'I verified the spreadsheet against the attached "{cited}".'
        assert ground_source_checks(named, scope, []) == named, cited


def test_an_alias_matching_another_attachments_label_is_not_a_read():
    """'chat-1-a1-1-budget.pdf' compacted away is unread, even though the
    attached 'budget.pdf' (its unprefixed name) is in context."""
    from app.services.chat_service import build_document_segments, document_segment_labels, source_aliases

    def pdf(uuid, title):
        return SimpleNamespace(title=title, extension=".pdf", uuid=uuid, raw_text="Budget text.",
                               task_status="complete", text_markers=None, extraction_nonletter_ratio=0.0)

    prefixed, plain = pdf("prefixed", "chat-1-a1-1-budget.pdf"), pdf("plain", "budget.pdf")
    docs = [prefixed, plain]
    segments, *_ = build_document_segments(docs)
    kept = [s for s in segments if s.label == document_segment_labels(docs)["plain"]]
    assert len(kept) == 1 and len(segments) == 2  # the prefixed one was compacted away

    scope = attachment_sources(docs, [], kept, [], aliases=source_aliases(docs), own_labels=document_segment_labels(docs))
    assert [(s.uuid, s.readable) for s in scope] == [("prefixed", False), ("plain", True)]


def test_an_unread_file_is_not_vouched_for_by_another_files_alias():
    """'budget.pdf' unread; 'chat-1-a1-1-budget.pdf' read, with alias 'budget.pdf'."""
    plain = Source("budget.pdf", ".pdf", "plain", False)
    prefixed = Source("chat-1-a1-1-budget.pdf", ".pdf", "prefixed", True, ("budget.pdf",))
    claim = 'I verified the spreadsheet against the attached "budget.pdf".'
    assert ground_source_checks(claim, [BOOK, plain, prefixed], []) == UNVERIFIED_CHECK
    # With no file titled exactly that, the alias still names the read one.
    assert ground_source_checks(claim, [BOOK, prefixed], []) == claim


def test_an_elided_tail_starting_with_punctuation_is_still_named():
    """The bare-name match leaves off a tail's leading "-": "…-year-1-budget.pdf"
    is cited as "Proposal-Budget-…-year-1-budget.pdf" and read as
    "year-1-budget.pdf"."""
    from app.services.chat_source_claims import Source

    source = Source(title="Proposal-Budget-Justification-for-the-year-1-budget.pdf", extension=".pdf",
                    uuid="long", readable=True, aliases=("Proposal-Budget-…-year-1-budget.pdf",))
    book = Source(title="FCOI.xlsx", extension=".xlsx", uuid="book", readable=True)
    claim = "I compared FCOI.xlsx against Proposal-Budget-…-year-1-budget.pdf."
    assert ground_source_checks(claim, [book, source], []) == claim
    assert source.named("year-1-budget.pdf")
    assert not source.named("year-2-budget.pdf")
