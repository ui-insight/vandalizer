"""Reject unsupported day-count comparisons instead of accepting mental date arithmetic."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pydantic_ai import ModelRetry, RunContext

from app.services.chat_diagnostics import trace_chat_output

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps

_DAY_COMPARISON = re.compile(
    r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+days?\s+"
    r"(?:before|after|earlier|later|from today|from now|ago|away|in the past)\b",
    re.IGNORECASE,
)
_MAX_DOCUMENTS = 20
_MONTH_PATTERN = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
_MONTH_NUMBER = {
    name: index for index, name in enumerate(
        ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"],
        start=1,
    )
}
_DIRECTION = re.compile(
    rf"\b(?P<m1>{_MONTH_PATTERN})\s+(?P<d1>\d{{1,2}})(?:,\s*(?P<y1>\d{{4}}))?"
    rf"(?:\s+\w+){{0,4}}\s+(?P<relation>predates|is earlier than|is before|postdates|is later than|is after)"
    rf"(?:\s+\w+){{0,4}}\s+(?P<m2>{_MONTH_PATTERN})\s+(?P<d2>\d{{1,2}})(?:,\s*(?P<y2>\d{{4}}))?",
    re.IGNORECASE,
)
_ROUTING_OVERCLAIM = re.compile(r"internal routing window has closed|routing window has closed", re.IGNORECASE)
DIRECTION_RETRY_INSTRUCTION = (
    "Your reply reverses a date relationship or infers routing status the sources do not state. "
    "Preserve the exact dates and correct only earlier/later wording supported by them. Do not "
    "say an internal routing window is closed unless a source explicitly says so."
)


def _invalid_direction(output: str) -> bool:
    for match in _DIRECTION.finditer(output):
        y1, y2 = match.group("y1"), match.group("y2")
        # A date written without a year takes the other date's year
        # ("March 5, 2027 is before April 1"). With no year on either side the
        # order is unknowable ("December 20 is before January 5" can be right),
        # so never compare against an assumed year.
        if not y1 and not y2:
            continue
        year1 = int(y1 or y2)
        year2 = int(y2 or y1)
        first = (year1, _MONTH_NUMBER[match.group("m1").lower()], int(match.group("d1")))
        second = (year2, _MONTH_NUMBER[match.group("m2").lower()], int(match.group("d2")))
        earlier = match.group("relation").lower() in {"predates", "is earlier than", "is before"}
        if (earlier and first >= second) or (not earlier and first <= second):
            return True
    return False


def _routing_overclaim(output: str) -> bool:
    return bool(_ROUTING_OVERCLAIM.search(output))


_TRACKING_CONTEXT = re.compile(
    r"(?:internal (?:tracking )?(?:deadline|date)|proposal draft[^\n]*deadline|draft proposal[^\n]*deadline|draft's (?:date|deadline))",
    re.IGNORECASE,
)
_TRACKING_OVERCLAIM = re.compile(
    r"\b(?:incorrect|invalid|must be updated|must align|must occur|correct internal cutoff for routing|has(?: not| not yet) been updated|too late to meet|failing to account|does not account|align|misses|should be (?:changed|updated)|recommend(?:ed|ing)? (?:changing|updating)|correct the internal tracking|update internal deadline|critical internal cutoff|requires updating|update the proposal draft)\b",
    re.IGNORECASE,
)
TRACKING_RETRY_INSTRUCTION = (
    "Your reply turns the draft's internal tracking-date difference into an operational "
    "judgment or requirement that the sources do not state. Remove claims that the date is "
    "incorrect or invalid, must be updated or aligned, or determines routing, unless a source "
    "states that requirement. Preserve the exact dates and state only the differences between "
    "them that the sources show."
)
DAY_COUNT_RETRY_INSTRUCTION = (
    "Your reply includes an exact day count that no source document, knowledge-base passage or "
    "document search states: "
    "{figures}. Remove every unsupported day count. Preserve the exact source dates and the "
    "sponsor, institutional, and draft-specific labels. Do not recalculate the interval or "
    "rename a deadline. You may say only that one date is earlier/later or passed/upcoming."
)


async def _document_texts(uuids: list[str]) -> list[str]:
    from app.services.answer_sources import library_document_texts

    return await library_document_texts(uuids[:_MAX_DOCUMENTS])


def _without_tracking_overclaims(output: str) -> str:
    """Remove only the offending sentences when a retry still overclaims."""
    lines = output.splitlines(keepends=True)
    kept = [
        line for line in lines
        if not (
            (_TRACKING_CONTEXT.search(line) and _TRACKING_OVERCLAIM.search(line))
            or _DAY_COMPARISON.search(line)
            or _invalid_direction(line)
            or _routing_overclaim(line)
        )
    ]
    if len(kept) == len(lines):
        return output
    # Only the offending lines go; no conclusion about the dates is added in
    # their place, because which date is right is the sources' to say.
    text = "".join(kept).strip()
    if not text:
        from app.services.calculation_claims import UNSUPPORTED_ANSWER

        return UNSUPPORTED_ANSWER
    return text + "\n"


async def require_supported_day_counts(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Send back unsupported N-days-before/after claims once per turn."""
    deps = ctx.deps
    if ctx.partial_output or deps is None:
        return output
    if _invalid_direction(output) or _routing_overclaim(output):
        if getattr(deps, "date_arithmetic_retry_used", False):
            return _without_tracking_overclaims(output)
        deps.date_arithmetic_retry_used = True
        raise ModelRetry(DIRECTION_RETRY_INSTRUCTION)
    if _TRACKING_CONTEXT.search(output) and _TRACKING_OVERCLAIM.search(output):
        trace_chat_output(
            "date_overclaim", getattr(getattr(deps, "conversation", None), "uuid", ""), None,
            output, output,
            details={"partial_output": ctx.partial_output, "retry_used": getattr(deps, "date_arithmetic_retry_used", False)},
        )
        if getattr(deps, "date_arithmetic_retry_used", False):
            return _without_tracking_overclaims(output)
        deps.date_arithmetic_retry_used = True
        raise ModelRetry(TRACKING_RETRY_INSTRUCTION)
    retry_used = getattr(deps, "date_arithmetic_retry_used", False)
    matches = list(_DAY_COMPARISON.finditer(output))
    if retry_used and not matches:
        return output
    if not matches:
        return output
    from app.services.answer_sources import document_uuids, kb_evidence_texts, non_document_sources

    uuids = document_uuids(deps)
    if not uuids and not any(kb_evidence_texts(deps)) and not getattr(deps, "attachment_texts", None):
        return output
    # A count a KB snippet, a chat attachment or a document-reading tool gives
    # is as supported as one in an attached document; one the user offers is not.
    documents = [*(await _document_texts(uuids) if uuids else []), *non_document_sources(ctx)]
    source = " ".join(" ".join(documents).lower().split())
    missing = [match.group(0) for match in matches if match.group(0).lower() not in source]
    if not missing:
        return output
    if getattr(deps, "date_arithmetic_retry_used", False):
        return _without_tracking_overclaims(output)
    deps.date_arithmetic_retry_used = True
    raise ModelRetry(DAY_COUNT_RETRY_INSTRUCTION.format(figures=", ".join(missing)))
