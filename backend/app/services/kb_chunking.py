"""Structure-aware chunking for knowledge-base sources.

Knowledge-base chunks used to be cut every 1,000 characters with a
200-character overlap, whatever the text said. A section shorter than a chunk
("§ 200.423 Alcoholic beverages. The cost of alcoholic beverages is
unallowable.") shared its chunk with two or three neighbours, so neither the
embedding nor the reranker ever read it alone, and three chunks in four
carried no heading at all.

Here a source is cut where its structure says. Section headings are hard
boundaries — 2 CFR's "§ 200.414 Indirect (F&A) costs.", FAR's "31.205-6
Compensation…", "Appendix III to Part 200—…", a policy page's "45.13 - Program
Income" — and no chunk spans two sections. Sub-headings ("C-1. Indirect
rate.", "A. General."), markdown headings and tables are soft boundaries: a
chunk starts at one when it can, and a stub of a sub-section is folded into
the next one. A long section is packed line by line into chunks of at most
``MAX_CHARS``, cut evenly instead of leaving a stub at the end. There is no
overlap: a section is whole across its chunks, in order.

Each chunk carries where it sits — its section key and title, the heading
path above it, and which part of its section it is — so the index
(:mod:`app.services.kb_retrieval`) need not rebuild sections from chunk
order, a citation can name the section, and the embedding reads the heading
with the text: the document stored is the text alone, the vector is of
``heading path + "\\n" + text`` (:meth:`DocumentManager.add_to_kb`).

The heading patterns are the ones the index has always used to rebuild
sections over chunks cut by length — still the path for sources chunked
before this existed — so both agree on what a section is.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import NamedTuple, Optional

#: Bumped whenever the split changes, so the migration
#: (:mod:`app.services.kb_rechunk`) knows which sources to rebuild. Version 1
#: was the fixed 1,000-character window with a 200-character overlap; sources
#: chunked with it carry no version. Version 2 cut at regulation and policy
#: section headings. Version 3 also cuts at deep numbered headings (NIH GPS
#: "8.1.2.4"), a chapter's outline headings (NSF PAPPG "VII.B.2.a"),
#: "Supplement No. N to Part NNN" and ECCN entries. Version 4 also cuts a PAPPG
#: supplement at its numbered revisions ("Supplement 1 item 13").
CHUNKER_VERSION = 4
#: The most characters of source text in a chunk (a repeated table header
#: counts). The default embedder reads about 256 tokens, so the heading path
#: and the text it embeds must stay near this.
MAX_CHARS = 1000
# A sub-section shorter than this is folded into the next one when both fit.
MIN_CHARS = 250
# How far past an even share of a long section a cut may land to end a line.
_CUT_SLACK = 120
HEADING_PATH_MAX_CHARS = 300

# ---------------------------------------------------------------------------
# Headings
# ---------------------------------------------------------------------------

_MD = r"[ \t]*(?:#{1,6}[ \t]+)?"
# A title opens on a capital, "[Reserved]", or a quoted defined term: 15 CFR's
# "§ 734.8 “Technology” or “software” that arises during, or results from,
# fundamental research." A line opening on a number and a lower-case word
# ("§ 734.8 of this part …") is a sentence, not a heading.
_OPEN_QUOTE = "[\"'“‘]?"
SECTION_TITLE_START = rf"{_OPEN_QUOTE}[A-Z\[]"
# "§ 200.414 Indirect costs.", FAR's "31.205-6 Compensation…".
SECTION_RE = re.compile(
    rf"^{_MD}(?:§[ \t]*)?(?P<num>\d{{1,4}}\.\d{{1,4}}(?:-\d{{1,3}})?[a-z]?)(?![\d(\-–—]|\.\d)[ \t]+(?P<title>{SECTION_TITLE_START}[^\n]{{0,200}})$",
    re.MULTILINE,
)
# A numbered policy page: "45.10 - Facilities and Administrative (Indirect) Rate".
POLICY_RE = re.compile(
    rf"^{_MD}(?P<num>\d{{1,3}}\.\d{{1,3}})[ \t]+[-–—][ \t]+(?P<title>{_OPEN_QUOTE}[A-Z][^\n]{{0,200}})$",
    re.MULTILINE,
)
# "Appendix III to Part 200—Indirect (F&A) Costs Identification and …".
APPENDIX_RE = re.compile(rf"^{_MD}(?P<num>Appendix [IVXLC]+)\b(?P<title>[^\n]{{0,240}})$", re.MULTILINE)
# "Subpart E—Cost Principles": a group boundary, not a section of its own.
GROUP_RE = re.compile(rf"^{_MD}(?:Subpart|SUBPART|Part|PART)[ \t]+[\w.]+[ \t]*(?:[-—–:][^\n]*)?$", re.MULTILINE)
# Sub-headings inside a section: "C-1. Indirect rate.", "D. Policy.", "A. General".
SUB_RE = re.compile(r"^(?P<label>[A-Z](?:-\d+)?(?:\.[a-z])?)\.[ \t]+(?P<text>[^\n]{2,160})", re.MULTILINE)
# A defined term: "Program income means …".
DEFINITION_RE = re.compile(r"^(?P<term>[A-Z][^\n]{1,90}?) (?:means|is defined)\b", re.MULTILINE)
NUMBER_IN_NAME_RE = re.compile(r"(?<![\d.])(\d{1,4}\.\d{1,4}(?:-\d{1,3})?)(?![\d])")
# "## Allowable costs" — a document converted to markdown.
_MARKDOWN_HEADING_RE = re.compile(r"^[ \t]*(?P<level>#{1,6})[ \t]+(?P<text>[^\n]{1,200}?)[ \t#]*$", re.MULTILINE)
# NIH GPS's deeper numbered headings: "8.1.2.4 Carryover of Unobligated Balances".
# A section number three to five levels deep; SECTION_RE keeps two-level numbers.
DEEP_SECTION_RE = re.compile(
    rf"^{_MD}(?P<num>\d{{1,2}}(?:\.\d{{1,3}}){{2,4}})(?![\d(\-–—]|\.\d)[ \t]+(?P<title>{SECTION_TITLE_START}[^\n]{{0,200}})$",
    re.MULTILINE,
)
# 15 CFR's "Supplement No. 4 to Part 744—Entity List".
SUPPLEMENT_RE = re.compile(
    rf"^{_MD}Supplement No\.?[ \t]*(?P<n>\d{{1,2}})[ \t]+to[ \t]+Part[ \t]+(?P<part>\d{{1,4}})"
    r"(?P<title>(?:[ \t]*[-—–:][^\n]*|[ \t]+[\[A-Z“\"'][^\n]*)?)$",
    re.MULTILINE,
)
# A Commerce Control List entry: "3A001 Electronic items as follows …". Only a
# line followed by the entry's "License Requirements" (or marked as an ITAR
# item) is a heading; an ECCN opening a line of a note is not.
ECCN_RE = re.compile(r"^(?P<num>\d[A-E]\d{3})[ \t]+(?P<title>[\"“A-Z\[][^\n]{0,1000})$", re.MULTILINE)
_ECCN_BODY_RE = re.compile(r"License Requirements|Reason for Control")
# "Category 3—Electronics": a group over the CCL entries that follow it.
CATEGORY_RE = re.compile(r"^Category \d[A-E]?—[^\n]{1,200}$", re.MULTILINE)
# An outline heading in a markdown chapter (NSF PAPPG): "### A. Monitoring
# Project Performance", "#### 1. …", "#### a. …", "#### (i) …".
_OUTLINE_MD_RE = re.compile(
    r"^[ \t]*#{2,6}[ \t]+(?:(?P<label>[A-Z]\.|\d{1,2}\.|[a-z]\.|\([ivx]{1,5}\))[ \t]+)?(?P<title>[^\n]{1,200}?)[ \t#]*$",
    re.MULTILINE,
)
_OUTLINE_LABEL_RE = re.compile(r"^(?:[A-Z]\.|\d{1,2}\.|[a-z]\.|\([ivx]{1,5}\))[ \t]+")
_CHAPTER_IN_NAME_RE = re.compile(r"\bChapter ([IVXLC]{1,6})\b")
# An NSF policy notice that supplements the PAPPG ("NSF PAPPG (NSF 24-1) —
# Supplement 1 (NSF 26-200)") lists its revisions as "#### 13. Equipment-Related
# Thresholds", and says once, near the top, from which awards it applies.
_SUPPLEMENT_IN_NAME_RE = re.compile(r"\bSupplement (\d{1,2})\b")
_NOTICE_ITEM_RE = re.compile(r"^[ \t]*#{3,6}[ \t]+(?P<n>\d{1,2})\.[ \t]+(?P<title>[^\n]{1,200}?)[ \t#]*$", re.MULTILINE)
_NOTICE_END_RE = re.compile(r"^[ \t]*#{2,3}[ \t]+Contact information\b[^\n]*$", re.MULTILINE | re.IGNORECASE)
_APPLIES_RE = re.compile(
    r"applies (?:for|to) all (?:financial assistance|awards)\b[^.\n]{0,40}?\bon or after "
    r"(?P<date>[A-Z][a-z]{2,8}\.? \d{1,2}, \d{4})")
_FOOTNOTE_MARK_RE = re.compile(r"\[\d{1,3}\]")
# A numbered heading on a line of its own: Appendix III's "1. Indirect (F&A) cost pools."
_NUMBERED_HEADING_RE = re.compile(r"^\d{1,2}\.[ \t]+[A-Z][^\n]{2,90}$", re.MULTILINE)
# eCFR's undesignated centre heading ("Procurement Standards") ends the text
# before the sections it heads: it belongs to the next one.
_CENTER_HEADING_TAIL_RE = re.compile(r"\n[ \t]*[A-Z][^\d\n]{0,78}[^\d\s.;:,)\]]\s*$")
_HEADING_RES = (SECTION_RE, POLICY_RE, APPENDIX_RE, GROUP_RE)


def short_title(text: str) -> str:
    """'C-2. Residual funds. Residual funds are …' -> 'Residual funds'."""
    m = re.match(r"([^.:\n]{2,90})[.:]", text)
    return (m.group(1) if m else text[:90]).strip()


def title_words(heading: str) -> str:
    """The words of a heading without its number or trailing period."""
    text = re.sub(r"^\s*#{1,6}\s*", "", heading)
    text = re.sub(r"^§\s*", "", text)
    text = re.sub(
        r"^(?:\d{1,4}(?:\.\d{1,4}){1,4}(?:-\d{1,3})?[a-z]?|Appendix [IVXLC]+(?: to Part \d+)?"
        r"|Supplement No\.?\s*\d+ to Part \d+|\d[A-E]\d{3}|[IVXLC]{1,6}(?:\.[A-Za-z0-9]{1,3})+)\s*[-–—:]?\s*",
        "", text)
    return text.strip().rstrip(".").strip()


def is_definitions(heading: str) -> bool:
    return bool(re.search(r"\bdefinitions\b", heading or "", re.IGNORECASE))


class Bound(NamedTuple):
    """One section of a source's text: ``[start, end)``, its key ("200.414",
    "Appendix III", "45.13", ``group:…`` for a Subpart or Part title,
    ``source:…`` for text under no heading) and its heading line. ``front``
    marks the text before the first heading, named by the source."""
    start: int
    end: int
    key: str
    heading: str
    front: bool = False

    @property
    def group(self) -> bool:
        return self.key.startswith("group:")


def section_bounds(text: str, name: str = "") -> list[Bound]:
    """The sections of a source's text, in order. Whatever precedes the first
    heading is keyed by the section number in the source's name, if it has
    one, else by the name."""
    marks: list[tuple[int, str, str]] = []
    for rx in (SECTION_RE, POLICY_RE):
        for m in rx.finditer(text):
            marks.append((m.start(), m.group("num"), m.group(0).strip()))
    for m in APPENDIX_RE.finditer(text):
        # "Appendix XI to 2 CFR Part 200. See Section 93 …" is a sentence
        # that a line wrap opened with a citation, not the appendix.
        if _continues_sentence(text, m.start()) or re.match(
                r"(?: to (?:\d+ CFR )?Part \d+)?\.\s+\S", m.group("title")):
            continue
        marks.append((m.start(), m.group("num"), m.group(0).strip()))
    marks.extend(_deep_marks(text, marks))
    for m in SUPPLEMENT_RE.finditer(text):
        marks.append((m.start(), f"Supplement No. {m.group('n')} to Part {m.group('part')}", m.group(0).strip()))
    for m in ECCN_RE.finditer(text):
        if "subject to the ITAR" in m.group("title") or _ECCN_BODY_RE.search(text, m.end(), m.end() + 1500):
            marks.append((m.start(), f"ECCN {m.group('num')}", m.group(0).strip()))
    marks.extend(_outline_marks(text, name))
    marks.extend(_notice_marks(text, name))
    for rx in (GROUP_RE, CATEGORY_RE):
        for m in rx.finditer(text):
            # "Part 91." opening a wrapped line of a sentence is a citation.
            if rx is GROUP_RE and _continues_sentence(text, m.start()):
                continue
            if not any(abs(m.start() - at) < 3 for at, _, _ in marks):
                marks.append((m.start(), f"group:{m.group(0).strip()[:60]}", m.group(0).strip()))
    marks.sort()
    # A contents list names each section on a line of its own: a heading
    # with nothing but the next heading after it is a contents line, not
    # the section (a one-sentence section such as "See § 200.425." stays).
    # A numbered heading with nothing under it but its first sub-section
    # ("11.2 INDIVIDUAL FELLOWSHIPS" straight before "11.2.1 General") is
    # not a contents line either: the sub-section starts at its line.
    kept: list[tuple[int, str, str]] = []
    pull: Optional[int] = None
    for i, mk in enumerate(marks):
        # A CCL entry can be its heading alone ("9A005 … (These items are
        # “subject to the ITAR.” …)"): the CCL has no contents list.
        if (i + 1 >= len(marks) or mk[1].startswith(("group:", "ECCN "))
                or len(text[mk[0]:marks[i + 1][0]].strip()) > len(mk[2]) + 2):
            kept.append(mk if pull is None else (pull, mk[1], mk[2]))
            pull = None
        elif re.fullmatch(r"\d{1,2}(?:\.\d{1,3}){1,4}", mk[1]) and marks[i + 1][1].startswith(mk[1] + "."):
            pull = mk[0] if pull is None else pull
        elif mk[1].startswith("Supplement No. "):
            # "Supplement No. 1 to Part 774—The Commerce Control List" straight
            # before its first entry heads what follows, like a Part title.
            kept.append((mk[0], f"group:{mk[2][:60]}", mk[2]))
            pull = None
        else:
            pull = None
    marks = kept
    front = not marks or marks[0][0] > 0
    if front:
        nm = NUMBER_IN_NAME_RE.search(name)
        marks.insert(0, (0, nm.group(1) if nm else f"source:{name[:60]}", name))
    return [
        Bound(at, marks[i + 1][0] if i + 1 < len(marks) else len(text), key, head, front and i == 0)
        for i, (at, key, head) in enumerate(marks)
    ]


def _continues_sentence(text: str, at: int) -> bool:
    """Whether the line at ``at`` carries on a sentence: the line before it
    is a long line of running text that stops without ending the sentence
    (text extracted from a PDF wraps at a fixed width)."""
    before = text[:at]
    if re.search(r"\n[ \t]*\n[ \t]*$", before):
        return False        # a blank line ends the paragraph before it
    prev = before.rstrip("\n").rsplit("\n", 1)[-1].strip()
    return (len(prev) >= 40 and bool(re.search(r"[a-z]", prev))
            and not re.search(r"[.:;?!)\]”\"']$", prev)
            and not any(rx.match(prev) for rx in _HEADING_RES))


def _successor(c: tuple[int, ...], p: tuple[int, ...]) -> bool:
    """Whether section number ``c`` can follow ``p`` in an outline: a first
    child ("8.1" -> "8.1.1"), or the next of ``p`` or of a parent of it,
    allowing a short gap ("8.1.2.17" -> "8.1.3", "8.2.5" -> "8.3")."""
    if len(c) > len(p) and c[:len(p)] == p:
        return all(x == 1 for x in c[len(p):])
    for k in range(min(len(p), len(c)), 0, -1):
        if c[:k - 1] == p[:k - 1] and 1 <= c[k - 1] - p[k - 1] <= 3:
            return all(x == 1 for x in c[k:])
    return False


def _deep_marks(text: str, marks: list[tuple[int, str, str]]) -> list[tuple[int, str, str]]:
    """Numbered headings three to five levels deep ("8.1.2.4 Carryover …")
    that continue the outline of the numbered headings before them: a
    cross-reference that a line wrap put at the start of a line ("2.3.7.1
    Direct Cost Limitations …" inside 7.9) does not follow on from them."""
    numbered = sorted((at, tuple(int(x) for x in num.split(".")), head)
                      for at, num, head in marks if re.fullmatch(r"\d{1,4}\.\d{1,4}", num))
    candidates = [(m.start(), tuple(int(x) for x in m.group("num").split(".")), m.group(0).strip())
                  for m in DEEP_SECTION_RE.finditer(text)]
    if not candidates:
        return []
    out: list[tuple[int, str, str]] = []
    recent: list[tuple[int, ...]] = []
    for at, num, head in sorted(numbered + candidates):
        deep = len(num) > 2
        if deep and recent and not any(_successor(num, p) for p in recent[-3:]):
            continue
        recent.append(num)
        if deep:
            out.append((at, ".".join(map(str, num)), head))
    return out


def _outline_marks(text: str, name: str) -> list[tuple[int, str, str]]:
    """A markdown chapter's outline headings as sections, keyed the way the
    document cites itself: NSF PAPPG Chapter VII's "### B. …", "#### 2. …",
    "#### a. …" are VII.B, VII.B.2 and VII.B.2.a ("(i)" stays a sub-heading
    inside VII.B.2.a). Only a source named as a numbered chapter has them."""
    chapter = _CHAPTER_IN_NAME_RE.search(name or "")
    if not chapter:
        return []
    roman = chapter.group(1)
    rank = {"A": 1, "1": 2, "a": 3}
    stack: list[tuple[str, str]] = []
    heads: list[tuple[int, int, str, str]] = []   # (start, end of line, key, heading)
    for m in _OUTLINE_MD_RE.finditer(text):
        label = (m.group("label") or "").rstrip(".")
        title = _FOOTNOTE_MARK_RE.sub("", m.group("title")).strip()
        if not label:
            # "#### Footnotes to Chapter VII", "### Exhibits": sections of
            # their own; any other unlabelled heading stays a sub-heading.
            word = re.match(r"(Footnotes|Exhibits)\b", title)
            if word and (word.group(1) == "Footnotes" or m.group(0).lstrip().startswith("### ")):
                stack = []
                heads.append((m.start(), m.end(), f"{roman} {word.group(1).lower()}", f"Chapter {roman} {title}"))
            continue
        r = rank.get("A" if label.isupper() and len(label) == 1 else "1" if label.isdigit()
                     else "a" if len(label) == 1 and label.islower() else "")
        if r is None:
            continue
        stack = stack[:r - 1] + [(label, title)]
        key = ".".join([roman] + [lab for lab, _ in stack])
        heads.append((m.start(), m.end(), key, f"{key} " + " — ".join(t for _, t in stack)))
    if len(heads) < 3:
        return []
    # A heading with no text of its own before the next one ("### A. …"
    # straight before "#### 1. …") is not a section: the next one starts at
    # its line, so the parent's title opens the child's text.
    out: list[tuple[int, str, str]] = []
    pending: Optional[int] = None
    for i, (at, line_end, key, head) in enumerate(heads):
        nxt = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        if i + 1 < len(heads) and not text[line_end:nxt].strip():
            pending = at if pending is None else pending
            continue
        out.append((at if pending is None else pending, key, head))
        pending = None
    return out


def _notice_marks(text: str, name: str) -> list[tuple[int, str, str]]:
    """A PAPPG supplement's numbered revisions as sections, keyed "Supplement
    1 item 13". Each heading names the notice and the awards it applies to
    ("…, for awards made on or after Dec. 8, 2025 — 13. Equipment-Related
    Thresholds"), so a revision read on its own still says it replaces the
    chapter's older rule from that date. The contact block after the last
    revision is a section of its own."""
    sup = _SUPPLEMENT_IN_NAME_RE.search(name or "")
    if not sup or _CHAPTER_IN_NAME_RE.search(name or ""):
        return []
    items = list(_NOTICE_ITEM_RE.finditer(text))
    if len(items) < 3:
        return []
    n = sup.group(1)
    title = re.sub(r"\s+", " ", name).strip()
    applies = _APPLIES_RE.search(text)
    scope = f", for awards made on or after {applies.group('date')}" if applies else ""
    out = [(m.start(), f"Supplement {n} item {m.group('n')}",
            f"{title}{scope} — {m.group('n')}. {_FOOTNOTE_MARK_RE.sub('', m.group('title')).strip()}")
           for m in items]
    end = next((m for m in _NOTICE_END_RE.finditer(text) if m.start() > items[-1].start()), None)
    if end:
        out.append((end.start(), f"Supplement {n} contacts", f"{title} — Contact information"))
    return out


def sub_headings(text: str) -> list[tuple[int, str]]:
    """(offset, short title) of each sub-heading ("C-1. Indirect rate.")."""
    return [(m.start(), short_title(m.group("text"))) for m in SUB_RE.finditer(text)]


def heading_path(bound: Bound, *, sub: Optional[str], content: str) -> str:
    """What a chunk sits under: its section heading, then the sub-heading
    over it, and for a definitions section the terms the chunk defines."""
    parts = [re.sub(r"\s+", " ", bound.heading).strip(), sub or ""]
    if is_definitions(bound.heading):
        parts.append("; ".join(m.group("term") for m in list(DEFINITION_RE.finditer(content))[:6]))
    return " — ".join(p for p in parts if p)


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

class Chunk(NamedTuple):
    text: str
    offset: int                 # where the text starts in the source
    section_key: str
    section_title: str
    heading_path: str
    section_part: int           # 1-based, in source order
    section_parts: int


def _segments(text: str, bounds: list[Bound]) -> list[tuple[int, int, Bound]]:
    """One span per section, hard boundaries between them. A Subpart title,
    or text before the first heading, too short to stand alone opens the
    section after it; an eCFR centre heading closing a section moves to the
    section it heads."""
    out: list[tuple[int, int, Bound]] = []
    carry: Optional[int] = None
    for i, b in enumerate(bounds):
        start = b.start if carry is None else carry
        carry = None
        end = b.end
        if i + 1 < len(bounds):
            line_end = text.find("\n", b.start, b.end)
            line_end = b.end if line_end < 0 else line_end
            if (b.group or b.front) and len(text[line_end if b.group else b.start:b.end].strip()) < MIN_CHARS:
                carry = start
                continue
            if not b.group:
                while (tail := _CENTER_HEADING_TAIL_RE.search(text, line_end, end)) \
                        and len(text[line_end:tail.start()].strip()) >= 20:
                    end = tail.start() + 1
                if end < b.end:
                    carry = end
        out.append((start, end, b))
    return out


def _inner_headings(text: str) -> list[tuple[int, int, str]]:
    """(offset, level, title) of the headings inside sections, in order:
    markdown headings (levels 1–6) that are not section headings themselves
    ("## § 200.414 …" is the section), then "C." (7), "C-1." or a numbered
    heading line (8), "C-1.a." (9)."""
    out = [
        (m.start(), len(m.group("level")), m.group("text").strip())
        for m in _MARKDOWN_HEADING_RE.finditer(text)
        if not any(rx.match(text, m.start()) for rx in _HEADING_RES)
    ]
    for m in SUB_RE.finditer(text):
        label = m.group("label")
        out.append((m.start(), 9 if "." in label else 8 if "-" in label else 7, short_title(m.group("text"))))
    out.extend((m.start(), 8, short_title(re.sub(r"^\d{1,2}\.\s*", "", m.group(0))))
               for m in _NUMBERED_HEADING_RE.finditer(text))
    return sorted(out)


def _sub_path(start: int, end: int, bound: Bound, inner: list[tuple[int, int, str]]) -> Optional[str]:
    """The headings inside ``bound`` over the chunk ``[start, end)``: those
    over the stretch of it under one heading that holds most of its text — a
    chunk that opens on a sub-section's last lines and is mostly the next one
    is named by the next one."""
    # A heading at the top of the section that the section's own heading
    # already names (PAPPG's "#### 1. …" under a key that took its parent's
    # line) adds nothing.
    marks = [h for h in inner if bound.start <= h[0] < end
             and not (h[0] < bound.start + 400 and h[2] and bound.heading.endswith(_OUTLINE_LABEL_RE.sub("", h[2])))]
    best, best_len = start, -1
    edges = [start] + [at for at, _, _ in marks if at > start] + [end]
    for a, b in zip(edges, edges[1:]):
        if b - a > best_len:
            best, best_len = a, b - a
    stack: list[tuple[int, int, str]] = []
    for at, level, title in marks:
        if at > best:
            break
        while stack and stack[-1][1] >= level:
            stack.pop()
        stack.append((at, level, title))
    return " — ".join(t for _, _, t in stack) or None


def _blocks(text: str, start: int, end: int, soft: list[int], max_chars: int) -> list[tuple[int, int]]:
    """``[start, end)`` cut at its soft boundaries, a short block opening the
    one after it (a caption before a table, "B. Scope." before "C.")."""
    cuts = [start] + [p for p in soft if start < p < end] + [end]
    floor = min(MIN_CHARS, max_chars // 4)
    out: list[tuple[int, int]] = []
    for a, b in zip(cuts, cuts[1:]):
        if not text[a:b].strip():
            continue
        if out and len(text[out[-1][0]:out[-1][1]].strip()) < floor:
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def _cut(text: str, lo: int, hi: int, limit: int) -> int:
    """Where to end a chunk: a line end, else a sentence end, else a space,
    the nearest before ``hi`` and failing that before ``limit``."""
    for sep, shift in (("\n", 0), (". ", 1), ("; ", 1), (" ", 0)):
        c = text.rfind(sep, lo, hi)
        if c < lo:
            c = text.rfind(sep, lo, limit)
        if c >= lo:
            return c + shift
    return limit


def _html_cut(text: str, pos: int, cut: int, room: int,
              html_tables: list[tuple[int, int, str]]) -> int:
    """Move a cut that lands inside an HTML table (OCR output keeps tables as
    one-line ``<table>`` blocks) to where
    :func:`app.services.document_manager._split_text_with_offsets` would put
    it: before a table that starts late in the chunk, else at the table's end
    up to ``HTML_TABLE_MAX_CHARS``, else at the last row end before that."""
    from app.services.document_manager import HTML_TABLE_MAX_CHARS

    for s, e, _ in html_tables:
        if s < cut < e:
            if s > pos + room // 2:
                return s
            if e - pos <= HTML_TABLE_MAX_CHARS:
                return e
            limit = pos + HTML_TABLE_MAX_CHARS
            row_end = text.lower().rfind("</tr>", max(pos, s), limit)
            return row_end + len("</tr>") if row_end > pos else limit
    return cut


def _pack(text: str, a: int, b: int, max_chars: int,
          tables: list[tuple[int, int, str]],
          html_tables: Optional[list[tuple[int, int, str]]] = None) -> list[tuple[int, int, str]]:
    """``[a, b)`` as (start, end, text) chunks of at most ``max_chars``. A chunk
    that starts inside a table repeats the table's header rows, so its
    numbers keep their column labels; the offset is still where its own
    text starts. An HTML table is never cut (see :func:`_html_cut`); the
    pieces of one too long to keep whole are each re-wrapped as a complete
    table with its header."""
    from app.services.document_manager import _TABLE_HEADER_MAX_CHARS

    html_tables = html_tables or []
    out: list[tuple[int, int, str]] = []
    pos = a
    while pos < b:
        while pos < b and text[pos].isspace():
            pos += 1
        if pos >= b:
            break
        header = next((h for s, e, h in tables if s < pos < e and 0 < len(h) <= _TABLE_HEADER_MAX_CHARS), "")
        room = max(1, max_chars - (len(header) + 1 if header else 0))
        if b - pos <= room:
            cut = b
        else:
            share = math.ceil((b - pos) / math.ceil((b - pos) / room))
            cut = _cut(text, pos + room // 3, pos + min(room, share + _CUT_SLACK), pos + room)
            if html_tables:
                cut = min(b, _html_cut(text, pos, cut, room, html_tables))
        piece = text[pos:cut].rstrip()
        if piece:
            end = pos + len(piece)
            if header and not piece.startswith(header):
                piece = f"{header}\n{piece}"
            hs = next((t for t in html_tables if t[0] < pos < t[1]), None)
            if hs is not None:
                piece = hs[2] + piece
            if any(s < end < e for s, e, _ in html_tables):
                piece += "</table>"
            out.append((pos, end, piece))
        pos = cut
    return out


def chunk_source(text: str, name: str = "", *, max_chars: int = MAX_CHARS) -> list[Chunk]:
    """A source's text as chunks that follow its sections (see the module
    docstring). ``name`` is the source's name, which keys and heads any text
    before its first heading."""
    if not text or not text.strip():
        return []
    from app.services.document_manager import _find_html_table_spans, _find_table_spans

    bounds = section_bounds(text, name)
    # A heading that opens a section is not also a sub-heading inside it.
    starts = {b.start for b in bounds if not b.front}
    inner = [h for h in _inner_headings(text) if h[0] not in starts]
    tables = _find_table_spans(text) if "|" in text else []
    html_tables = _find_html_table_spans(text) if "<table" in text.lower() else []
    soft = sorted({at for at, _, _ in inner} | {s for s, _, _ in tables} | {s for s, _, _ in html_tables})

    pieces: list[tuple[int, int, str, Bound]] = []
    for start, end, bound in _segments(text, bounds):
        for a, b in _blocks(text, start, end, soft, max_chars):
            pieces.extend((*piece, bound) for piece in _pack(text, a, b, max_chars, tables, html_tables))

    parts = Counter(bound.key for *_, bound in pieces)
    seen: Counter = Counter()
    out: list[Chunk] = []
    for offset, end, piece, bound in pieces:
        seen[bound.key] += 1
        out.append(Chunk(
            text=piece, offset=offset, section_key=bound.key,
            section_title=title_words(bound.heading),
            heading_path=heading_path(
                bound, sub=_sub_path(offset, end, bound, inner), content=piece,
            )[:HEADING_PATH_MAX_CHARS],
            section_part=seen[bound.key], section_parts=parts[bound.key],
        ))
    return out
