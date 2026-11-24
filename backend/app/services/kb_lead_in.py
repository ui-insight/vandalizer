"""The lead-in of a list whose items a knowledge-base chunk holds.

A regulation states a rule as a sentence that ends in a colon and the list
it governs: § 200.308(f) "A recipient … must request prior written approval
… for the following program and budget-related reasons:" and then (1)
through (10). Chunks are cut along lines, so a long list is split across
chunks and the later ones hold bare items — "(5) The transfer of funds
budgeted for participant support costs to other budget categories." Read
alone, that item says nothing about approval, and a chat answer citing it
told a user the transfer needs no prior approval: the opposite of the rule.

Here a chunk that opens with a list item gets the line that introduces its
list, read from the chunks before it in the same section, and that line's
own lead-in when it is itself an item of a list introduced by a colon
(§ 200.308(g)(2)(i) sits under "(2) One-time extensions. … require prior
approval … when:", which sits under "(g) … one or more of the following:").
The text is the source's own words, so a model citing the chunk reads it as
written and a reader sees it in the passage's popover.

A revision of a policy notice that supplements a guide (NSF PAPPG Supplement
1, cut by kb_chunking into "Supplement 1 item 13") gets a lead-in too: which
notice it is and from which awards it takes precedence over the text it
revises. The notice says that once, near its top ("It applies for all
financial assistance awarded on or after Dec. 8, 2025"), and kb_chunking
keeps it in each revision's section title; the revision's own text names
only the chapter it changes. Read alone, "the equipment threshold is
increased from $5,000 to $10,000" answers for every award, and chat answers
dropped the date in every run.

The same notices revise text in place: "underlined text replaces previous
text and strikethrough text is removed". The bundled text lost both marks,
so a revision reads "a DMSP created using the tool implemented on
Research.gov. a document of no more than two pages uploaded …" with the
removed second sentence as current, and answers repeated removed rules (the
12-month public-access window, mailing NSF a check). Each struck span
(kb_struck_text, taken from the NSF pages) is marked "[struck through: …]"
in the passage and its list lead-in, placed by the text around it.

Pure logic, plus :func:`attach_lead_ins`, which reads the earlier chunks
through the document manager's ``get_kb_chunks_by_ids``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from typing import Any, Optional

from app.services.kb_struck_text import STRUCK

logger = logging.getLogger(__name__)

# Chunks read back from one, enough for a long sub-list under a long item
# (§ 200.308(g)(2)(i) is three chunks after (g)).
LOOKBACK_CHUNKS = 4
# Levels of lead-in given: the list's own and the one above it.
MAX_DEPTH = 2
# A lead-in line longer than this keeps its opening (the item's marker and
# title) and its last sentence (the one ending in the colon).
LINE_MAX_CHARS = 320
HEAD_MAX_CHARS = 120

_CHUNK_ID_RE = re.compile(r"^(.*)_chunk_(\d+)$")
# "(5) ", "(ii) ", "(A) ", "5. ", "a) ", "iv. "; "(5)(i) " is an item "(i)"
# opening an item "(5)" that has no words of its own.
_ITEM_RE = re.compile(
    r"^[ \t]*(?P<chain>(?:\([0-9A-Za-z]{1,5}\))*)"
    r"(?:\((?P<p>\d{1,3}|[a-z]{1,5}|[A-Z]{1,2})\)|(?P<d>\d{1,3}|[a-z]|[A-Z]|[ivxlc]{2,6})[.)])[ \t]+\S"
)
_BULLET_RE = re.compile(r"^[ \t]*[-•*▪◦·][ \t]+\S")
# A policy page's sub-heading: "E-3. Financial set-up." is item 3 under "E.".
_SUB_RE = re.compile(r"^[ \t]*([A-Z])-(\d{1,2})\.[ \t]+\S")
_ROMAN_RE = re.compile(r"^[ivxlc]+$")
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
# A line that introduces what follows it.
_INTRO_RE = re.compile(r"(?::|\bas follows\.?|\bthe following\.?)\s*$", re.I)
_SENTENCE_RE = re.compile(r"(?<=[.;])\s+(?=[A-Z(])")
# A supplement's numbered revision as kb_chunking keys and titles it:
# "NSF PAPPG (NSF 24-1) — Supplement 1 (NSF 26-200), for awards made on or
# after Dec. 8, 2025 — 13. Equipment-Related Thresholds".
_NOTICE_KEY_RE = re.compile(r"^Supplement \d{1,2} item \d{1,2}$")
_NOTICE_TITLE_RE = re.compile(
    r"^(?P<notice>.+?), for awards made on or after (?P<date>[^—\n]+?) — (?P<item>\d{1,2}\.[ \t][^\n]+)$")
# The date's month is spelled out: an answer copies the date as it reads it, and the citation code
# (citation_grounding._sentences) ends a sentence at "Dec." before "8, 2025", putting a source marker
# inside the date.
_MONTH_ABBR_RE = re.compile(r"\b(Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\.(?=\s)")
_MONTHS = {"Jan": "January", "Feb": "February", "Mar": "March", "Apr": "April", "Jun": "June", "Jul": "July",
           "Aug": "August", "Sep": "September", "Sept": "September", "Oct": "October", "Nov": "November",
           "Dec": "December"}


def _roman(token: str) -> int:
    total = 0
    for a, b in zip(token, token[1:] + " "):
        v = _ROMAN[a]
        total += -v if b != " " and _ROMAN[b] > v else v
    return total


def _token(line: str) -> Optional[tuple[str, str]]:
    m = _ITEM_RE.match(line)
    if not m:
        return None
    return ("p", m.group("p")) if m.group("p") is not None else ("d", m.group("d"))


def _lettered(style: str, token: str, above: list[str]) -> bool:
    """Whether a lone "(i)", "(v)" or "(x)" continues a lettered list: the
    nearest lettered item above it, in its style, is the letter before
    ("(h)" over "(i) Transfer of funds."). Under "(2) One-time extensions …
    when:" the nearest one is "(g)", and "(i)" is a numeral."""
    for ln in reversed(above):
        t = _token(ln)
        if t and t[0] == style and len(t[1]) == 1 and t[1].islower() and t[1] != token:
            if t[1] not in "ivx" or ord(t[1]) == ord(token) - 1:
                return ord(t[1]) == ord(token) - 1
    return False


def _item(line: str, above: Sequence[str] = ()) -> Optional[tuple[str, int]]:
    """``(kind, ordinal)`` of a list item line, or None. The kind tells one
    level of a list from another: "p:num" for "(5)", "d:lower" for "a.",
    "bullet"; a lone "(i)", "(v)" or "(x)" is a roman numeral unless the
    lines ``above`` it put it in a lettered list."""
    if _BULLET_RE.match(line):
        return ("bullet", 0)
    sub = _SUB_RE.match(line)
    if sub:
        return (f"sub:{sub.group(1)}", int(sub.group(2)))
    t = _token(line)
    if t is None:
        return None
    style, token = t
    if token.isdigit():
        return (f"{style}:num", int(token))
    if token.isupper():
        return (f"{style}:upper", ord(token[0]) - 64) if len(token) == 1 else None
    if len(token) == 1 and (token not in "ivx" or _lettered(style, token, list(above))):
        return (f"{style}:lower", ord(token) - 96)
    if _ROMAN_RE.match(token):
        return (f"{style}:roman", _roman(token))
    return None


def _shorten(line: str) -> str:
    line = re.sub(r"\s+", " ", line).strip()
    if len(line) <= LINE_MAX_CHARS:
        return line
    sentences = _SENTENCE_RE.split(line)
    head, last = sentences[0], sentences[-1]
    if len(sentences) < 2 or len(head) > HEAD_MAX_CHARS:
        head = ""
    if len(last) > LINE_MAX_CHARS:
        last = last[-LINE_MAX_CHARS:].split(" ", 1)[-1]
        return f"{head} … {last}" if head else f"… {last}"
    return f"{head} … {last}" if head else last


def _lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip()]


def _introducer(lines: list[str], at: int, kind: str, ordinal: int) -> Optional[int]:
    """The index of the line that introduces the list holding the item of
    ``kind`` at ``lines[at]`` (or, with ``at == len(lines)``, an item about
    to follow): above its siblings and the items nested under them, the
    first line that is not one of them. None when the list runs past the
    text read."""
    first_seen = ordinal <= 1
    last = ordinal
    for i in range(at - 1, -1, -1):
        it = _item(lines[i], lines[:i])
        if it and it[0] == kind:
            if kind != "bullet" and it[1] >= last:
                # Numbering that does not count down is another list: a
                # table of contents ("A. Definitions … G. Contact") above
                # the body's "A. Definitions.".
                return None
            last = it[1]
            first_seen = it[1] <= 1
            m = _ITEM_RE.match(lines[i])
            if first_seen and m and m.group("chain"):
                # "(5)(i) Time logs … when:": the list's parent is "(5)" on
                # the same line, with no lead-in of its own; the colon there
                # introduces what is nested under "(i)".
                return None
            continue
        if first_seen:
            # The line above the list's first item: the list's own lead-in,
            # or the item it is nested under. Anything else below the first
            # item — another kind of item, a plain line — belongs to a
            # sibling ("E-3. Financial set-up … the following steps:" over
            # "F. Contact information." is E's, not F's).
            return i
    return None


def lead_in(before: str, text: str) -> Optional[str]:
    """The lines that introduce the list ``text`` opens with, read from
    ``before`` (the same section's text up to where ``text`` starts),
    outermost first; None when ``text`` does not open with a list item or
    no colon-ended lead-in is found."""
    first = next(iter(_lines(text)), "")
    prior = _lines(before)
    it = _item(first, prior)
    if it is None:
        return None
    found: list[str] = []
    at, (kind, ordinal) = len(prior), it
    for _ in range(MAX_DEPTH):
        i = _introducer(prior, at, kind, ordinal)
        if i is None:
            break
        line = prior[i]
        if not _INTRO_RE.search(line.strip()):
            break
        found.append(_shorten(line))
        parent = _item(line, prior[:i])
        if parent is None:
            break
        at, (kind, ordinal) = i, parent
    return "\n".join(reversed(found)) or None


def _join(text: str, nxt: str) -> tuple[str, int]:
    """``text`` then ``nxt`` without the overlap a length-cut chunker
    repeats, and where ``nxt`` starts in the result."""
    for n in range(min(len(text), len(nxt), 600), 11, -1):
        if text.endswith(nxt[:n]):
            return text + nxt[n:], len(text) - n
    return f"{text}\n\n{nxt}", len(text) + 2


def notice_scope(meta: dict) -> Optional[str]:
    """The lead-in of a supplement's numbered revision: the notice, the awards
    from which it takes precedence over the text it revises, and the
    revision's title. None for any other chunk, or a revision whose notice
    names no date."""
    if not _NOTICE_KEY_RE.match(str(meta.get("section_key") or "")):
        return None
    m = _NOTICE_TITLE_RE.match(str(meta.get("section_title") or meta.get("heading_path") or "").strip())
    if not m:
        return None
    date = _MONTH_ABBR_RE.sub(lambda d: _MONTHS[d.group(1)], m.group("date"))
    return (f"{m.group('notice')}, which takes precedence over the earlier text it revises for awards made "
            f"on or after {date}: {m.group('item')}")


def _attach_notice_scopes(passages: list[dict]) -> None:
    for r in passages:
        scope = notice_scope(r.get("metadata") or {})
        lead = r.get("lead_in")
        if scope and not (lead and lead.startswith(scope)):
            r["lead_in"] = f"{scope}\n{lead}" if lead else scope


STRUCK_OPEN = "[struck through: "
# The text around a span that must agree before it is marked (less when the
# chunk holds less of it), unless the span is long enough to name its own
# place (none that long occurs unstruck in its revision); a span cut by a
# chunk's edge is marked when at least _MIN_PIECE characters of it are in
# the chunk.
_MIN_CONTEXT = 12
_SELF_EVIDENT = 40
_MIN_PIECE = 15


def _flat(text: str) -> tuple[str, list[int]]:
    """*text* with whitespace runs collapsed to one space and the ends
    stripped, and the index in *text* of each character kept."""
    out: list[str] = []
    idx: list[int] = []
    gap = -1
    for k, ch in enumerate(text):
        if ch.isspace():
            if out and gap < 0:
                gap = k
            continue
        if gap >= 0:
            out.append(" ")
            idx.append(gap)
            gap = -1
        out.append(ch)
        idx.append(k)
    return "".join(out), idx


def _struck_ranges(flat: str, spans: Sequence[tuple[str, str, str]]) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    for before, text, after in spans:
        hits = []
        start = flat.find(text)
        while start != -1:
            end = start + len(text)
            pb, pa = flat[max(0, start - len(before)):start], flat[end:end + len(after)]
            if before.endswith(pb) and after.startswith(pa) and (
                    len(text) >= _SELF_EVIDENT or len(pb) + len(pa) >= min(_MIN_CONTEXT, len(before) + len(after))):
                hits.append((start, end))
            start = flat.find(text, start + 1)
        if not hits:
            hits = _edge_piece(flat, before, text, after)
        found.extend(hits)
    out: list[tuple[int, int]] = []
    for s, e in sorted(found):
        if not out or s >= out[-1][1]:
            out.append((s, e))
    return out


def _edge_piece(flat: str, before: str, text: str, after: str) -> list[tuple[int, int]]:
    """The part of a struck span a chunk holds when the chunk ends inside it
    (its opening, after the text before it), starts inside it (its end,
    before the text after it), or lies wholly inside it."""
    if len(flat) >= _MIN_PIECE and flat in text:
        return [(0, len(flat))]
    for k in range(len(text) - 1, _MIN_PIECE - 1, -1):
        if flat.endswith(text[:k]):
            s = len(flat) - k
            pb = flat[max(0, s - len(before)):s]
            if pb and before.endswith(pb):
                return [(s, len(flat))]
    for k in range(len(text) - 1, _MIN_PIECE - 1, -1):
        if flat.startswith(text[-k:]):
            pa = flat[k:k + len(after)]
            if pa and after.startswith(pa):
                return [(0, k)]
    return []


def mark_struck(text: str, spans: Sequence[tuple[str, str, str]]) -> str:
    """*text* with each of *spans* ((before, struck, after), whitespace
    collapsed) wrapped as "[struck through: …]" where the text around it
    agrees. Text already marked is returned as it is."""
    if not text or STRUCK_OPEN in text:
        return text
    flat, idx = _flat(text)
    for s, e in reversed(_struck_ranges(flat, spans)):
        a, b = idx[s], idx[e - 1] + 1
        text = f"{text[:a]}{STRUCK_OPEN}{text[a:b]}]{text[b:]}"
    return text


def _mark_struck_text(passages: list[dict]) -> None:
    for r in passages:
        meta = r.get("metadata") or {}
        spans = STRUCK.get(str(meta.get("section_key") or ""))
        if not spans or "NSF PAPPG" not in str(meta.get("source_name") or ""):
            continue
        try:
            content = mark_struck(r.get("content") or "", spans)
            lead = r.get("lead_in")
            if lead:
                scope = notice_scope(meta)
                lead = "\n".join(line if line == scope else mark_struck(line, spans) for line in lead.split("\n"))
        except Exception:  # never break a turn over a mark
            logger.warning("struck-text marking failed for %s", r.get("chunk_id"), exc_info=True)
            continue
        r["content"] = content
        if lead:
            r["lead_in"] = lead


def attach_lead_ins(dm: Any, kb_uuid: str, passages: list[dict]) -> list[dict]:
    """Set ``lead_in`` on each chunk in ``passages`` that opens with a list
    item whose lead-in sits in an earlier chunk of its section, and on each
    chunk of a supplement's numbered revision (:func:`notice_scope`, above
    any list lead-in); then mark the text such a revision strikes through
    (:func:`mark_struck`) in the chunk and its list lead-in. In place;
    returns ``passages``. A section passage (``_section``) starts at its
    heading and needs no list lead-in. ``dm`` is the document manager, or a
    function returning it, called only when a passage needs earlier chunks.
    Never raises: a chunk read that fails leaves the passage without a list
    lead-in."""
    _attach_list_lead_ins(dm, kb_uuid, passages)
    _attach_notice_scopes(passages)
    _mark_struck_text(passages)
    return passages


def _attach_list_lead_ins(dm: Any, kb_uuid: str, passages: list[dict]) -> list[dict]:
    wanted: dict[str, list[str]] = {}
    for r in passages:
        if "lead_in" in r or r.get("_section"):
            continue
        meta = r.get("metadata") or {}
        part = meta.get("section_part")
        if isinstance(part, int) and part <= 1:
            continue
        m = _CHUNK_ID_RE.match(str(r.get("chunk_id") or ""))
        if not m or not _item(next(iter(_lines(r.get("content") or "")), "")):
            continue
        n = int(m.group(2))
        back = min(LOOKBACK_CHUNKS, n, part - 1 if isinstance(part, int) else LOOKBACK_CHUNKS)
        wanted[str(r["chunk_id"])] = [f"{m.group(1)}_chunk_{i}" for i in range(n - back, n)]
    if not wanted:
        return passages
    ids = list(dict.fromkeys(i for v in wanted.values() for i in v))
    try:
        if not hasattr(dm, "get_kb_chunks_by_ids") and callable(dm):
            dm = dm()
        by_id = {c.get("chunk_id"): c for c in dm.get_kb_chunks_by_ids(kb_uuid, ids) or []}
    except Exception as e:  # noqa: BLE001 — the passage stands without it
        logger.debug("Lead-in read failed for %s: %s", kb_uuid, e)
        return passages
    for r in passages:
        earlier = wanted.get(str(r.get("chunk_id")))
        if not earlier:
            continue
        key = (r.get("metadata") or {}).get("section_key")
        text = ""
        for cid in earlier:
            c = by_id.get(cid)
            if c is None or (key and (c.get("metadata") or {}).get("section_key") != key):
                text = ""   # a gap, or another section: only what follows counts
                continue
            text = _join(text, c.get("content") or "")[0] if text else (c.get("content") or "")
        if not text:
            continue
        joined, at = _join(text, r.get("content") or "")
        found = lead_in(joined[:at], r.get("content") or "")
        if found:
            r["lead_in"] = found
    return passages


def with_lead_in(content: str, lead: Optional[str]) -> str:
    """A passage's text as the model reads it: the list's lead-in, marked as
    earlier text of the same section, above the chunk."""
    if not lead:
        return content
    return f"[Lead-in, earlier in this section: {lead}]\n{content}"
