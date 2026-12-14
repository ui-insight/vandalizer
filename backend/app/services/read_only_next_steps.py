"""Keep read-only answers from ending in an unrequested write-artifact sales pitch."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pydantic_ai import RunContext

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps

_OFFER = re.compile(
    r"(?:would you like me to|want me to|shall i|i can)[^\n]*"
    r"(?:generate|create|save|build|make|propose|add|run|apply|check|stage|help|track|cross[ -]?reference)\b",
    re.IGNORECASE,
)
_ARTIFACT = re.compile(
    r"\b(?:workflow|automation|knowledge base|extraction|project|memo|checklist|documents?|files?|folders?|page|RA inbox|quality (?:metrics|evaluation))\b"
    r"|\b[\w.-]+\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|html?|md)\b",
    re.IGNORECASE,
)
_EMPTY_VIEWER_CHOICES = re.compile(
    r"(?:\*\*)?To proceed, you have two options:(?:\*\*)?\s*\n+\s*Which would you prefer\?",
    re.IGNORECASE,
)
_REDUNDANT_OFFER_FOLLOW_UP = re.compile(r"^\s*Would you like to do that instead\??\s*$", re.IGNORECASE)


def suppress_unsolicited_write_offers(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Remove only CTA lines offering an artifact the user did not request."""
    if ctx.partial_output:
        return output
    output = _EMPTY_VIEWER_CHOICES.sub(
        "Ask a project owner or editor to run this extraction. You can still open and review the proposal in the project.",
        output,
    )
    lines = output.splitlines(keepends=True)
    kept = [
        line for line in lines
        if not (_OFFER.search(line) and _ARTIFACT.search(line))
        and not _REDUNDANT_OFFER_FOLLOW_UP.match(line)
    ]
    if len(kept) == len(lines):
        return output
    return "".join(kept).rstrip() + ("\n" if kept else "")
