"""Inline workflow inputs: text or JSON handed to a run directly.

A workflow normally runs on uploaded documents, which the engine reads as
``SmartDocument.raw_text``. An inline input is the same thing without the
document: the caller sends the content with the run request, it is stored on
the run itself (``WorkflowResult.input_context["inline_inputs"]``), and the
step loader feeds it to every task alongside the documents' text.

Keeping it on the run rather than writing a placeholder document means there
is nothing to clean up and nothing that shows up in anyone's file list; the
input lives and dies with the run that used it.

Security: the content is untrusted model input, exactly like a document's
text. It is stored as one serialized string (never as a dict, so caller keys
cannot become MongoDB operators) and never logged or put on the broker, but
nothing here, or anywhere downstream, stops the model from reading
instructions in it. Uploaded PDFs get hidden-text scrubbing
(``pdf_hidden_text``); inline content needs none, since what the caller sent
is all there is, and what it says is the caller's responsibility. A workflow
whose steps act on the world (API calls, browser automation, code execution) should treat
free-text fields from outside parties accordingly.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

# A run document carries its inputs and every step's output, and MongoDB caps
# a document at 16 MB. These limits keep the inputs well inside that.
MAX_INLINE_INPUTS = 20
MAX_INLINE_INPUT_CHARS = 2_000_000
# A label is a title: it is stored on the run, returned in status payloads and
# put in the model's prompt as a heading, outside the content's size budget.
MAX_INLINE_LABEL_CHARS = 200

INLINE_INPUT_KIND = "inline_input"


class InlineInputError(ValueError):
    """An inline input the run cannot accept (empty, too many, too large)."""


def normalize_inline_inputs(raw: list[dict] | None, *, batch_mode: bool = False) -> list[dict]:
    """Validate request entries and turn them into the stored form.

    Each entry has ``content`` (a string, or any JSON value) and an optional
    ``label``. JSON is serialized with indentation so the model reads it as
    structured data. Returns ``[{"label", "format", "text"}]``.

    Batch mode runs once per document; inline content has no document to
    ride on, so the two do not combine.
    """
    if not raw:
        return []
    if batch_mode:
        raise InlineInputError("Inline inputs cannot be combined with batch mode.")
    if len(raw) > MAX_INLINE_INPUTS:
        raise InlineInputError(
            f"Too many inputs: {len(raw)} (at most {MAX_INLINE_INPUTS})."
        )

    normalized: list[dict] = []
    total = 0
    for i, entry in enumerate(raw, 1):
        content: Any = entry.get("content")
        if isinstance(content, str):
            text, fmt = content, "text"
        elif content is None:
            text, fmt = "", "text"
        else:
            text = json.dumps(content, indent=2, ensure_ascii=False)
            fmt = "json"
        if not text.strip():
            raise InlineInputError(f"Input {i} is empty.")
        total += len(text)
        label = str(entry.get("label") or "").strip() or f"Input {i}"
        if len(label) > MAX_INLINE_LABEL_CHARS:
            raise InlineInputError(
                f"Input {i}'s label is too long: {len(label):,} characters "
                f"(at most {MAX_INLINE_LABEL_CHARS})."
            )
        normalized.append({"label": label, "format": fmt, "text": text})

    if total > MAX_INLINE_INPUT_CHARS:
        raise InlineInputError(
            f"Inputs are too large: {total:,} characters "
            f"(at most {MAX_INLINE_INPUT_CHARS:,}). Upload large content as a "
            "document instead."
        )
    return normalized


def inline_inputs_of(context: dict | None) -> list[dict]:
    """The inline inputs stored in a run's trigger data / ``input_context``."""
    entries = (context or {}).get("inline_inputs") or []
    return [e for e in entries if isinstance(e, dict) and e.get("text")]


def inline_input_meta(entry: dict) -> dict:
    """Source metadata for an inline input, shaped like ``document_meta``.

    No uuid and no page markers: a supporting quote found in it resolves to
    the input's label, never to a page of a document that does not exist.
    """
    return {
        "uuid": None,
        "title": entry.get("label") or "Input",
        "text_markers": [],
        "kind": INLINE_INPUT_KIND,
    }


def inline_input_fingerprint(entry: dict) -> str:
    """Stable identity for an inline input, for grouping runs by input."""
    return "inline:" + hashlib.sha256(entry.get("text", "").encode()).hexdigest()[:16]


def summarize_inline_inputs(entries: list[dict]) -> list[dict]:
    """Label, format and size of each input, without the content."""
    return [
        {"label": e.get("label"), "format": e.get("format", "text"), "chars": len(e.get("text", ""))}
        for e in entries
    ]
