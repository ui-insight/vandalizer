"""Keep read-only answers from ending in an unrequested write-artifact sales pitch."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pydantic_ai import RunContext

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps

# "I can't …" / "I cannot …" is a limitation, not an offer.
_OFFER = re.compile(
    r"(?:would you like me to|want me to|shall i|i can(?!['’]t|not\b)(?!\s+not\b))[^\n]*"
    r"(?:generate|create|save|build|make|propose|add|run|apply|check|stage|help|track|cross[ -]?reference)\b",
    re.IGNORECASE,
)
_ARTIFACT = re.compile(
    r"\b(?:workflow|automation|knowledge base|extraction|project|memo|checklist|documents?|files?|folders?|page|RA inbox|quality (?:metrics|evaluation))\b"
    r"|\b[\w.-]+\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|html?|md)\b",
    re.IGNORECASE,
)
_EMPTY_VIEWER_CHOICES = re.compile(
    r"\n*(?:\*\*)?To proceed, you have two options:(?:\*\*)?\s*\n+\s*Which would you prefer\?",
    re.IGNORECASE,
)
_REDUNDANT_OFFER_FOLLOW_UP = re.compile(r"^\s*Would you like to do that instead\??\s*$", re.IGNORECASE)


_WRITE_VERB = re.compile(
    r"\b(?:creat|mak|built?|sav|stor|generat|draft|writ|set up|add|export|keep|propos|run|appl|track)\w*"
    r"(?P<object>[^\n.!?;]{0,60})",
    re.IGNORECASE,
)


def _artifact_requested(line: str, user_message: str) -> bool:
    """Whether the user asked to create/save/run the artifact the offer line offers.

    Only an artifact named after a write verb counts: "Summarize this
    document" mentions a document but asks for no new one, so an offer to
    save the review as a document is still unrequested.
    """
    if not user_message:
        return False
    asked = {
        found.group(0).casefold().rstrip("s")
        for verb in _WRITE_VERB.finditer(user_message)
        for found in _ARTIFACT.finditer(verb.group(0))
    }
    return any(match.group(0).casefold().rstrip("s") in asked for match in _ARTIFACT.finditer(line))


def _pop_last_line(lines: list[str]) -> list[str]:
    """Remove trailing blank lines and the last non-blank one; return its sentences."""
    while lines and not lines[-1].strip():
        lines.pop()
    return re.split(r"(?<=[.!?])\s+", lines.pop().strip()) if lines else []


def suppress_unsolicited_write_offers(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Remove a closing CTA offering an artifact the user did not mention.

    Only the reply's final follow-up is considered (its last sentence, plus a
    trailing "Would you like to do that instead?"); an offer in the body is
    part of the answer. An offer of something the user asked about is kept.
    """
    if ctx.partial_output:
        return output
    # An options heading with no options under it is an empty scaffold; drop it
    # rather than guess which next step applies.
    cleaned = _EMPTY_VIEWER_CHOICES.sub("", output)
    user_message = getattr(getattr(ctx, "deps", None), "user_message", "") or ""
    lines = cleaned.splitlines()
    sentences = _pop_last_line(lines)
    follow_up = bool(sentences) and bool(_REDUNDANT_OFFER_FOLLOW_UP.match(sentences[-1]))
    if follow_up:
        sentences.pop()
        if not sentences:
            sentences = _pop_last_line(lines)
    offer = sentences[-1] if sentences else ""
    if offer and _OFFER.search(offer) and _ARTIFACT.search(offer) and not _artifact_requested(offer, user_message):
        rest = " ".join(sentences[:-1])
        text = "\n".join([*lines, rest] if rest else lines).rstrip()
        return text + "\n" if text else ""
    if cleaned != output:
        return cleaned.rstrip() + "\n"
    return output
