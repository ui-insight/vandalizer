"""Chat candidate diagnostics are metadata-only unless synthetic QA opts in."""
import json

from app.services.chat_diagnostics import QA_TRACE_DIR_ENV, trace_chat_output


def test_answer_text_is_not_written_without_explicit_qa_sink(tmp_path, monkeypatch):
    monkeypatch.delenv(QA_TRACE_DIR_ENV, raising=False)
    monkeypatch.chdir(tmp_path)

    trace_chat_output("candidate", "conversation", 1, "raw secret", "public secret")

    assert list(tmp_path.iterdir()) == []


def test_explicit_qa_sink_captures_candidate_and_public_transform(tmp_path, monkeypatch):
    monkeypatch.setenv(QA_TRACE_DIR_ENV, str(tmp_path))

    trace_chat_output(
        "candidate", "conversation", 2, "raw answer", "public answer",
        finish_reason="stop", retry_pending=True,
        details={"retry_prompts": ["Return the complete revised answer."]},
    )

    path = tmp_path / "chat-output-trace.jsonl"
    record = json.loads(path.read_text().strip())
    assert record["event"] == "candidate"
    assert record["candidate_index"] == 2
    assert record["raw_text"] == "raw answer"
    assert record["public_text"] == "public answer"
    assert record["raw_sha256"] != record["public_sha256"]
    assert record["retry_pending"] is True
    assert record["details"]["retry_prompts"] == ["Return the complete revised answer."]
