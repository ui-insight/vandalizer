"""Send back a read-only answer that ends in an unrequested write-artifact sales pitch."""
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


# Whole verb forms only: a stem such as "propos" or "appl" also matched
# "proposal" and "application", so "Review this proposal document" counted as
# asking for a document.
_WRITE_VERB = re.compile(
    r"\b(?:creat(?:e|es|ed|ing)|mak(?:e|es|ing)|made|build(?:s|ing)?|built|sav(?:e|es|ed|ing)|"
    r"stor(?:e|es|ed|ing)|generat(?:e|es|ed|ing)|draft(?:s|ed|ing)?|writ(?:e|es|ing)|wrote|written|"
    r"set(?:ting)? up|add(?:s|ed|ing)?|export(?:s|ed|ing)?|keep(?:s|ing)?|kept|propos(?:e|es|ed|ing)|"
    r"run(?:s|ning)?|ran|appl(?:y|ies|ied|ying)|track(?:s|ed|ing)?)\b"
    r"(?P<object>[^\n.!?;]{0,60})",
    re.IGNORECASE,
)
WRITE_OFFER_RETRY_INSTRUCTION = (
    "Revise your answer before it is shown. {problems} Return the complete answer otherwise "
    "unchanged."
)
_UNREQUESTED_OFFER_PROBLEM = (
    "It ends by offering to create, save or run something the user did not ask for. End with "
    "the answer itself, or a next step about what the user asked."
)
_EMPTY_CHOICES_PROBLEM = (
    "It introduces options (\"To proceed, you have two options\") and lists none. List the "
    "options, or leave out that heading."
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


# Lines after the answer that are not part of it: a sources heading and its
# list, a citation-only line ("[Source: notice.pdf, p. 2]", "[S1] [S2]"), or a
# rule. The closing offer is the last sentence before them.
_SOURCES_HEADING = re.compile(r"^\s*(?:#+\s*)?(?:\*\*|_)?(?:sources?|references?|citations?)(?:\*\*|_)?\s*:?\s*(?:\*\*|_)?\s*$", re.IGNORECASE)
_LIST_ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)]|\[[^\]]+\])\s+")
_FOOTER_LINE = re.compile(
    r"^\s*(?:[-*_]{3,}"
    r"|(?:\(?\[(?:source|S\d+|\d+)[^\]\n]*\]\)?[\s,;.]*)+"
    r"|_?\(?(?:source|sources|cited|see)\s*:[^\n]*\)?_?"
    r"|\(p{1,2}\.\s*\d[^)\n]*\)\.?)\s*$",
    re.IGNORECASE,
)


def _without_footer(lines: list[str]) -> list[str]:
    """*lines* without a trailing sources block, citation-only lines, rules and blanks."""
    lines = list(lines)
    for index in range(len(lines) - 1, -1, -1):
        if _SOURCES_HEADING.match(lines[index]):
            if all(not line.strip() or _LIST_ITEM.match(line) or _FOOTER_LINE.match(line) for line in lines[index + 1:]):
                lines = lines[:index]
            break
    while lines and (not lines[-1].strip() or _FOOTER_LINE.match(lines[-1])):
        lines.pop()
    return lines


def _pop_last_line(lines: list[str]) -> list[str]:
    """Remove trailing blank lines and the last non-blank one; return its sentences."""
    while lines and not lines[-1].strip():
        lines.pop()
    return re.split(r"(?<=[.!?])\s+", lines.pop().strip()) if lines else []


def suppress_unsolicited_write_offers(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Send back a closing CTA offering an artifact the user did not mention.

    Only the reply's final follow-up is considered (its last sentence, plus a
    trailing "Would you like to do that instead?"); an offer in the body is
    part of the answer. An offer of something the user asked about is kept.
    The check reads wording, so it never edits the reply: it sends it back
    once, and with no retry left the reply is kept as written.
    """
    from app.services.answer_sources import retry_once

    if ctx.partial_output:
        return output
    problems = []
    if _EMPTY_VIEWER_CHOICES.search(output):
        problems.append(_EMPTY_CHOICES_PROBLEM)
    user_message = getattr(getattr(ctx, "deps", None), "user_message", "") or ""
    lines = _without_footer(_EMPTY_VIEWER_CHOICES.sub("", output).splitlines())
    sentences = _pop_last_line(lines)
    if sentences and _REDUNDANT_OFFER_FOLLOW_UP.match(sentences[-1]):
        sentences.pop()
        if not sentences:
            lines = _without_footer(lines)
            sentences = _pop_last_line(lines)
    offer = sentences[-1] if sentences else ""
    if offer and _OFFER.search(offer) and _ARTIFACT.search(offer) and not _artifact_requested(offer, user_message):
        problems.append(_UNREQUESTED_OFFER_PROBLEM)
    if problems:
        retry_once(ctx, "write_offer_retry_used", WRITE_OFFER_RETRY_INSTRUCTION.format(problems=" ".join(problems)))
    return output
