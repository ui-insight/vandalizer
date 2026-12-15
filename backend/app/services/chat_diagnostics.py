"""Metadata-safe chat output tracing with an explicit synthetic-QA content sink."""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

QA_TRACE_DIR_ENV = "VANDALIZER_CHAT_QA_TRACE_DIR"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def trace_chat_output(
    event: str,
    conversation_uuid: str,
    candidate_index: int | None,
    raw_text: str,
    public_text: str,
    *,
    finish_reason: str | None = None,
    retry_pending: bool = False,
    details: dict[str, Any] | None = None,
) -> None:
    """Record output lifecycle without putting answer text in normal logs.

    Lengths and hashes are always safe diagnostic metadata. Raw/public answer
    text is written only when ``VANDALIZER_CHAT_QA_TRACE_DIR`` explicitly points
    at the isolated synthetic-QA evidence area.
    """
    raw_text = raw_text or ""
    public_text = public_text or ""
    record = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "event": event,
        "conversation_uuid": conversation_uuid,
        "candidate_index": candidate_index,
        "raw_chars": len(raw_text),
        "raw_sha256": _digest(raw_text),
        "public_chars": len(public_text),
        "public_sha256": _digest(public_text),
        "finish_reason": finish_reason,
        "retry_pending": retry_pending,
    }
    logger.debug("Chat output trace: %s", json.dumps(record, separators=(",", ":")))

    trace_dir = os.environ.get(QA_TRACE_DIR_ENV)
    if not trace_dir:
        return
    try:
        directory = Path(trace_dir)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        qa_record = {
            **record,
            "raw_text": raw_text,
            "public_text": public_text,
            "details": details or {},
        }
        payload = (json.dumps(qa_record, ensure_ascii=False) + "\n").encode("utf-8")
        path = directory / "chat-output-trace.jsonl"
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
        try:
            os.write(fd, payload)
        finally:
            os.close(fd)
    except Exception as exc:
        # Diagnostics must never fail a chat turn or leak answer text into logs.
        logger.warning("Could not write synthetic-QA chat output trace: %s", type(exc).__name__)
