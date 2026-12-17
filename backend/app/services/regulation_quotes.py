"""Quotation marks and section numbers in a chat answer, held to a source.

An external tester reported that chat misquotes the Uniform Guidance (#1279).
Two things a reader takes on trust were not checked:

- Text in quotation marks that a sentence credits to a regulation, with a
  citation. The claim check (``chat_claim_check``) asked only whether the
  passage states the claim, so ``§ 200.308 states: "…reworded…" [Source: …]``
  passed when the meaning matched. ``misquote`` finds such a quote and
  compares it with the passage word for word.
- A regulation quoted or described with no citation at all, which the claim
  check never sees. ``unsourced_regulation`` finds those statements and
  ``note_for`` writes the note shown under the answer, with the built-in
  knowledge base that holds the text.

Both read free text, and a false alarm on a correct answer costs more than
a miss, so both act only on a positive reading and are silent otherwise:

- a quote is checked only when it is what the regulation (or "the
  passage", "the section") is said to say: ``§ 200.308 states "…"``,
  ``Under § 200.308, "…"``, ``§ 200.308: "…"``, with at most a few plain
  words between the verb and the quote. A quote past another clause
  ("§ 200.423 says alcohol is unallowable, so "no beer on the grant" …"),
  one with no such credit, one the sentence gives to anyone else ("the
  policy says", "your award says", "the PI wrote"), one it denies
  ("§ 200.308 does not say …") or rewords ("in other words"), and
  suggested wording are left alone;
- a quote found in anything the turn read (any passage, an attached
  document, a tool result) is a source's words and is left alone;
- quotation marks that do not pair cleanly are not read as a quote;
- a section number counts only with "§", "Section" or "CFR" beside it, and
  a statement about it only when the section is the one said to require
  something.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from typing import Iterable, Optional, Union

from app.services import builtin_kbs
from app.services import output_sourcing as osrc
from app.services.extraction_sources import _CHAR_MAP, _DROP_CHARS
from app.services.output_statements import markdown_statements

MIN_WORDS = 4               # fewer is a term in quotation marks ("necessary and reasonable")
MAX_QUOTE_CHARS = 2000      # a longer run in quotation marks is not compared
MAX_ANSWER_CHARS = 200_000  # a longer answer is not read at all
MAX_QUOTES = 200            # quotes compared per answer
MAX_REFS_SHOWN = 4
BRACKET_SKIP_CHARS = 60     # passage text an insertion in square brackets may stand for
SPAN_TEXT_CHARS = 20_000    # only passages this short are tried for a quote that runs across two
PASTED_WORDS = 12           # a quote this long in the user's question is the section's text, pasted
MAX_CREDIT_CHARS = 160      # from the regulation's name to the quote it is said to say
MAX_LINE_CHARS = 5000       # a longer line's statements are not read
LEAD_CHARS = 600            # of a line read back from a quote for who says it

NOTE_PREFIX = "**Not checked against a source:** "


# ---------------------------------------------------------------------------
# Quoted text
# ---------------------------------------------------------------------------

@dataclass
class Quote:
    start: int             # in the answer, quotation marks included
    end: int
    text: str
    block: bool = False    # a Markdown blockquote
    lead: str = ""         # for a blockquote: the line that introduces it


_DOUBLE_MARK_RE = re.compile(r"[\"“”]")
_SINGLE_MARK_RE = re.compile(r"['‘’]")
_BLOCK_LINE_RE = re.compile(r"^\s{0,3}(?:>\s?)+")
_WRAPPING_MARKS = "\"“”'‘’ \t"
# A citation as the answer writes one to a passage.
_SOURCE_BRACKET_RE = re.compile(r"\[(?:S\d+|Source:)[^\[\]\n]{0,400}\]|【[^】\n]{0,400}】")
# Anything a reader can follow to a source: a snippet number, a source
# line, a link, a file and page. Read with quoted text blanked, where
# square brackets are the quote's own ("[the recipient]").
_CITE_MARK_RE = re.compile(
    r"\[S\d+(?:\s?[,;]\s?S?\d+)*\]|【[^】\n]{1,400}】|\]\(\s?https?://[^)\s]+\)|https?://\S+"
    r"|\([^()\n]{0,120}\bp(?:p|g|age)?\.?\s?~?\d+[^()\n]{0,20}\)"
    r"|\[(?!/?ACTION\b)[^\[\]\n]{3,300}\](?!\()",
)


def _double_spans(line: str) -> list[tuple[int, int]]:
    """The outermost runs of ``line`` in double quotation marks. A mark
    opens or closes by its shape: a straight mark after a word and before a
    space closes (so the inch mark of ``27" monitors`` opens nothing), one
    before a word opens. Marks inside an open quote nest ("… “Facilities”
    and “Administration.”"), and a quote left open at the end of the line
    is no quote."""
    out: list[tuple[int, int]] = []
    stack: list[int] = []
    for m in _DOUBLE_MARK_RE.finditer(line):
        i, ch = m.start(), m.group()
        prev = line[i - 1] if i else " "
        nxt = line[i + 1] if i + 1 < len(line) else " "
        opens = ch == "“" or (ch == '"' and not nxt.isspace() and not prev.isalnum())
        closes = ch == "”" or (ch == '"' and not prev.isspace() and not nxt.isalnum())
        if opens and closes:
            closes = bool(stack)
            opens = not closes
        if closes:
            if stack:
                start = stack.pop()
                if not stack:
                    out.append((start, i + 1))
        elif opens:
            stack.append(i)
    return out


def _single_spans(line: str, taken: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Runs of ``line`` in single quotation marks outside ``taken``; the
    apostrophe inside "recipient's" neither opens nor closes one."""
    out: list[tuple[int, int]] = []
    open_at: Optional[int] = None
    for m in _SINGLE_MARK_RE.finditer(line):
        i = m.start()
        if any(a <= i < b for a, b in taken):
            continue
        prev = line[i - 1] if i else " "
        nxt = line[i + 1] if i + 1 < len(line) else " "
        if prev.isalnum() and nxt.isalnum():
            continue
        opens = not prev.isalnum() and not nxt.isspace() and prev not in "'‘’"
        closes = not prev.isspace() and not nxt.isalnum()
        if open_at is not None and closes:
            out.append((open_at, i + 1))
            open_at = None
        elif opens:
            open_at = i
    return out


def _clean_span(inner: str) -> Optional[str]:
    """The quoted words, or None when the run cannot be one quote: too
    long, or a citation sits in the middle of it (the marks paired across
    two statements)."""
    if not 2 <= len(inner) <= MAX_QUOTE_CHARS:
        return None
    cites = list(_SOURCE_BRACKET_RE.finditer(inner))
    if cites and inner[cites[-1].end():].strip(" \t.,;:!?*_"):
        return None
    return inner


def quote_spans(answer: str) -> list[Quote]:
    """Every run of ``answer`` in quotation marks, and every blockquote a
    line ending in a colon introduces that has no quotation marks of its
    own, in order. Marks pair within a line."""
    out: list[Quote] = []
    if not answer or len(answer) > MAX_ANSWER_CHARS:
        return out
    at, lines = 0, []
    for line in answer.split("\n"):
        lines.append((at, line))
        at += len(line) + 1
    for base, line in lines:
        if not any(mark in line for mark in "\"“'‘"):
            continue
        doubles = _double_spans(line)
        for a, b in [*doubles, *_single_spans(line, doubles)]:
            text = _clean_span(line[a + 1:b - 1])
            if text is not None:
                out.append(Quote(base + a, base + b, text))
    i = 0
    while i < len(lines):
        if not _BLOCK_LINE_RE.match(lines[i][1]):
            i += 1
            continue
        j = i
        while j < len(lines) and _BLOCK_LINE_RE.match(lines[j][1]):
            j += 1
        start, end = lines[i][0], lines[j - 1][0] + len(lines[j - 1][1])
        lead = next((text for _, text in reversed(lines[max(0, i - 3):i]) if text.strip()), "")
        if end - start <= MAX_QUOTE_CHARS and _introduces(lead):
            inside = any(start <= q.start < end and _words(q.text) >= MIN_WORDS for q in out)
            if not inside:
                body = " ".join(_BLOCK_LINE_RE.sub("", text).strip() for _, text in lines[i:j])
                body = _SOURCE_BRACKET_RE.sub(" ", body).strip(_WRAPPING_MARKS)
                out.append(Quote(start, end, body, block=True, lead=lead))
        i = j
    return sorted(out, key=lambda q: q.start)


def _lead_text(line: str) -> str:
    return _CITE_MARK_RE.sub("", line[-LEAD_CHARS:]).strip().strip("*_ ").strip()


# A heading, or a line that is all bold: "### § 200.308(f)(10)",
# "**2 CFR 200.423 — Alcoholic beverages**".
_HEADING_LINE_RE = re.compile(r"^\s{0,3}(?:#{1,6}\s+\S|(?:[-*+]\s+)?\*\*[^*\n]+\*\*\s*$)")
HEADING_CHARS = 160


def _introduces(line: str) -> bool:
    """Whether ``line`` introduces the quote under it: it ends in a colon,
    or it is a short heading that names a regulation."""
    text = _lead_text(line)
    if text.endswith(":"):
        return True
    return bool(_HEADING_LINE_RE.match(line)) and len(text) <= HEADING_CHARS and bool(_mentions(text))


# ---------------------------------------------------------------------------
# Word for word
# ---------------------------------------------------------------------------

_TRANSLATE = {**{ord(k): v for k, v in _CHAR_MAP.items()}, **{ord(c): None for c in _DROP_CHARS}, **osrc._FOLD}
_SECTION_SIGN_RE = re.compile(r"§+\s?|\bsections?\s(?=\d)")
# "(a)", "(1)", "(iv)": where a list item starts, which a quote of the
# item, or of two items, leaves out.
_ENUMERATOR_RE = re.compile(r"\((?:[a-z]|[ivxl]{1,5}|\d{1,2})\)")
_NUMBER_WORD_RE = re.compile(r"\b(?:" + "|".join(sorted(osrc.NUMBER_WORDS, key=len, reverse=True)) + r")\b")
_PERCENT_RE = re.compile(r"(?<=\d)\s?(?:percent|per cent|%)")
_TOKEN_RE = re.compile(r"(?:[^\W_]|[$%§])+(?:[.,'](?:[^\W_])+)*")
_CENTS_RE = re.compile(r"(?<=\d)\.00\b")
# What a seeded text carries that its document does not say: the bullet of
# a PDF list, extracted as a lone "l" at the start of a line (the NIH
# Grants Policy Statement), and a footnote's number in square brackets
# after a word ("applicable.[18] In training", the NSF PAPPG).
_PDF_BULLET_RE = re.compile(r"(?m)^[ \t]*l[ \t]+(?=\S)")
_FOOTNOTE_MARK_RE = re.compile(r"(?<=[^\s\[\]\d])\[\d{1,3}\](?=[\s.,;:)”\"']|$)", re.M)


def _fold(text: str) -> str:
    """The words of ``text``, one space apart, as they are compared: lower
    case; curly marks, dashes and odd spaces folded as the claim check
    folds an excerpt (``output_sourcing.fold``); and nothing but the words
    — no formatting marks, punctuation, quotation marks or list letters. A
    figure reads the same in words or digits ("three months", "25%") and
    "Section 200.329" the same as "§ 200.329"."""
    t = osrc._MARKUP_RE.sub("", text).translate(_TRANSLATE).lower().replace("&", " and ")
    t = _CENTS_RE.sub("", t)
    t = _SECTION_SIGN_RE.sub("§ ", t)
    t = _ENUMERATOR_RE.sub(" ", t)
    t = _NUMBER_WORD_RE.sub(lambda m: str(osrc.NUMBER_WORDS[m.group(0)]), t)
    t = _PERCENT_RE.sub("%", t)
    return " ".join(_TOKEN_RE.findall(t))


def _fold_source(text: str) -> str:
    """``_fold`` of a source text, without the marks its extraction left in
    it. A quote is not given this allowance."""
    return _fold(_FOOTNOTE_MARK_RE.sub(" ", _PDF_BULLET_RE.sub("", text)))


def _words(text: str) -> int:
    return len(_fold(text).split())


class Texts:
    """Source texts a quote is looked for in, each folded once, when first
    needed: an attached document can be a megabyte."""

    def __init__(self, texts: Iterable[object] = ()):
        self.raw = [t for t in texts if isinstance(t, str) and t]
        self._norms: Optional[list[str]] = None

    def norms(self) -> list[str]:
        if self._norms is None:
            self._norms = [f" {_fold_source(t)} " for t in self.raw]
        return self._norms

    def has(self, quote: str) -> bool:
        return _verbatim(_pieces(quote), self.norms())


_EMPHASIS_NOTE_RE = re.compile(r"\s?\((?:emphasis|italics|bold)\s(?:added|mine|supplied)\)\s?", re.I)
# "[T]he recipient": the capital is the quoter's, the word is the passage's.
_BRACKET_LETTER_RE = re.compile(r"(?<![A-Za-z])\[([A-Za-z])\](?=[a-z])")
# "[and a]ll", "verif[y]", "agenc[ies]": a word the quoter refitted to the
# sentence. It is read as an insertion, which may stand for a few words of
# the passage and not for one that turns the rule around.
_BRACKET_WORD_RE = re.compile(r"[^\W\d_]+\[[^\[\]\n.…]{1,40}\][^\W\d_]*|\[[^\[\]\n.…]{1,40}\][^\W\d_]+")
# What a quote may leave out and still be the passage's words: an ellipsis
# ("…", "...", ". . . .", "[...]") or an insertion in square brackets.
_GAP_RE = re.compile(r"(\[\s?(?:…|\.{3})\s?\]|…|\.(?:\s?\.){2,}|\[[^\[\]\n]{0,120}\])")
# An insertion may not stand for the word that turns the rule around.
_TURNS_RE = re.compile(r"\b(?:not|no|never|nor|neither|unless|except|without|only)\b")
MAX_PIECES = 16
MAX_TRIES = 40


def _pieces(quote: str) -> list[tuple[str, str]]:
    """The folded runs of a quote that must each be in the passage, in
    order, each with what was cut before it: "" (the start), "ellipsis" or
    "bracket"."""
    q = _SOURCE_BRACKET_RE.sub(" ", quote or "")
    q = _EMPHASIS_NOTE_RE.sub(" ", q)
    q = _BRACKET_LETTER_RE.sub(r"\1", q)
    q = _BRACKET_WORD_RE.sub(" [~] ", q)
    out: list[tuple[str, str]] = []
    gap = ""
    for k, part in enumerate(_GAP_RE.split(q)):
        if k % 2:
            ellipsis = "…" in part or ".." in part or ". ." in part
            gap = "ellipsis" if ellipsis or gap == "ellipsis" else "bracket"
            continue
        folded = _fold(part)
        if folded:
            out.append((folded, gap if out else ""))
            gap = ""
    return out


def _in_text(pieces: list[tuple[str, str]], norm: str) -> bool:
    """Whether the pieces are in ``norm`` (folded, a space at each end) as
    whole words and in order; across an insertion in square brackets, with
    only a few words between that do not turn the rule around."""

    def rest(k: int, at: int) -> bool:
        if k == len(pieces):
            return True
        piece, gap = pieces[k]
        needle = f" {piece} "
        i = norm.find(needle, at)
        tries = 0
        while i != -1 and tries < MAX_TRIES:
            if gap == "bracket":
                skipped = norm[at:i + 1]
                if len(skipped) > BRACKET_SKIP_CHARS or _TURNS_RE.search(skipped):
                    return False
            if rest(k + 1, i + len(needle) - 1):
                return True
            if gap == "bracket" or k:
                return False
            i = norm.find(needle, i + 1)
            tries += 1
        return False

    return rest(0, 0)


def _verbatim(pieces: list[tuple[str, str]], norms: list[str]) -> bool:
    if not pieces or len(pieces) > MAX_PIECES:
        return True                              # nothing to compare, or not a quote this can judge
    if any(_in_text(pieces, n) for n in norms):
        return True
    short = [n for n in norms if len(n) <= SPAN_TEXT_CHARS]
    if len(short) < 2:
        return False
    # A retrieved passage is a cut of its section: pieces an ellipsis joins
    # may come from one passage and then the next, and one run may leave a
    # passage at its end and go on at the start of another.
    if len(pieces) > 1:
        return all(gap != "bracket" for _, gap in pieces) and _in_text(pieces, "  ".join(short))
    words = pieces[0][0].split()
    for k in range(1, len(words)):
        head, tail = " " + " ".join(words[:k]) + " ", " " + " ".join(words[k:]) + " "
        if any(tail in n for e in short if e.endswith(head) for n in short if n is not e):
            return True
        if any(head in n for s in short if s.startswith(tail) for n in short if n is not s):
            return True
    return False


def is_verbatim(quote: str, texts: Union[Texts, Iterable[str]]) -> bool:
    """Whether ``quote`` is in one of ``texts`` word for word (see ``_fold``
    for what counts as the same words): the pieces between its ellipses and
    bracketed insertions in order, in one text or across two that are
    consecutive cuts of one section."""
    return (texts if isinstance(texts, Texts) else Texts(texts)).has(quote)


# ---------------------------------------------------------------------------
# Who a quote is credited to
# ---------------------------------------------------------------------------

_PARAS = r"(?:\([0-9A-Za-z]{1,4}\))*"
# A section of a regulation as an answer writes it: "2 CFR 200.308(c)(1)",
# "2 CFR Part 200", "§ 200.308", "Section 200.308", "FAR 52.215-2". A bare
# "200.308" is not one: it is as often an amount, an account code or a
# version. Nor is "§ 4.3", which is how a policy or an agreement numbers
# its own sections.
SECTION_RE = re.compile(
    r"\b(?P<title>\d{1,2})\s?C\.?\s?F\.?\s?R\.?\s?(?:(?:parts?|§§?|sections?)\s?)?(?P<num>\d{1,4}(?:\.\d+[a-z]?)?(?:-\d+)?)" + _PARAS
    + r"|§§?\s?(?P<sec>(?:\d{2,4}\.\d+|\d\.\d{3,})[a-z]?(?:-\d+)?)" + _PARAS
    + r"|\bsection\s(?P<sec2>200\.\d{3})" + _PARAS
    + r"|\b(?P<far>(?-i:D?FARS?))\s(?:(?:part|subpart|clause|section|§)\s?)?(?P<farnum>\d{1,3}(?:\.\d+(?:-\d+)?)?)" + _PARAS,
    re.I,
)
_DOC_NOUN = (
    r"(?:award|agreement|subaward|contract|document|proposal|budget|letter|notice|NOA|file|attachment|draft|e-?mail|"
    r"narrative|justification|report|form|solicitation|RFP|FOA|NOFO|policy|policies|handbook|manual|terms|memo|"
    r"application|clause|paragraph|text|procedures?|plan|bylaws|guidelines?)"
)
# A section of someone's own paper: "§ 5.3 of the subaward", "Section
# 200.101 of our travel policy".
_OF_OWN_DOC_RE = re.compile(
    r"^\s{0,3}(?:of|in)\s(?:your|our|my|their|its|the|this|that)\s(?:[\w’'&-]+\s){0,3}" + _DOC_NOUN + r"\b", re.I,
)
# A rulebook named without a section; counts only beside a quote.
_RULEBOOKS: list[tuple[str, re.Pattern[str], Optional[str]]] = [
    ("the Uniform Guidance", re.compile(r"\buniform guidance\b", re.I), "kb-2cfr200"),
    ("the NSF PAPPG", re.compile(r"\bPAPPG\b|\bproposal (?:&|and) award policies\b", re.I), "kb-nsf-pappg"),
    ("the NIH Grants Policy Statement", re.compile(r"\bgrants policy statement\b|\bNIH ?GPS\b", re.I), "kb-nih-gps"),
    ("the Common Rule", re.compile(r"\bcommon rule\b", re.I), "kb-common-rule"),
    ("the FAR", re.compile(r"\bfederal acquisition regulation\b|\bthe FAR\b"), "kb-far"),
    ("the DFARS", re.compile(r"\bDFARS\b"), "kb-dod-research"),
]
# "The passage states", "the section reads": the cited text, whatever it is.
_SOURCE_NOUN_RE = re.compile(
    r"\b(?:the|this|that)\s(?:cited\s)?(?:passage|section|provision|regulation|rule|regulatory\stext|CFR|"
    r"code\sof\sfederal\sregulations)\b",
    re.I,
)
_SAY = (
    r"(?:states?|stated|says?|said|provides?|provided|reads?|requires?|lists?|covers?|defines?|allows?|permits?|"
    r"prohibits?|specif(?:y|ies)|directs?|adds?|notes?|includes?|names?|sets?|establish(?:es)?|"
    r"mandates?|limits?|declares?|puts\sit|is\s(?:explicit|clear|plain|blunt))"
)
# Right after the regulation's name: it is the one saying.
_SUBJECT_SAYS_RE = re.compile(
    r"^\)?[*_]{0,3}(?:\s?\([^()\n]{0,60}\))?(?:\sof\sthe\s(?:CFR|uniform\sguidance|regulation))?[\s,*_]{0,6}"
    r"(?:(?:which|that|also|itself|then|further|expressly|explicitly|clearly|simply|now|still)\s){0,3}" + _SAY + r"\b"
    r"|^[’']s\s(?:own\s|exact\s)?(?:wording|words|text|language)\s(?:is|are|reads?|says?)\b",
    re.I,
)
# From the saying verb to the quote. Nothing, "that", a colon or a comma:
# the quote is what is said.
_BRIDGE_DIRECT_RE = re.compile(
    r"^(?:\s(?:that|in\s(?:relevant\s|pertinent\s)?part|as\sfollows|the\sfollowing|this\sway|specifically|simply))*"
    r"[\s*_]*[:,]?[\s*_]*$",
    re.I,
)
# A few plain words with no punctuation among them ("§ 200.308 says the
# recipient must "…""): still the regulation's sentence.
_BRIDGE_TOKEN = r"[\w$§][\w’'$%./§-]*"
_BRIDGE_WORDS_RE = re.compile(r"^[\s*_]*,?[\s*_]*(?:" + _BRIDGE_TOKEN + r"[\s*_]+){0,13}" + _BRIDGE_TOKEN + r"[\s*_]*$")
# "§ 200.475 covers "…"" is the section's words only when the quote ends
# the clause; "covers "travel for dependents" in some detail" names a topic.
_TOPIC_VERB_RE = re.compile(r"\bcovers?$", re.I)
_CLAUSE_END_RE = re.compile(r"^[\s.,;*_]*(?:$|\[|【|\n)")
# Words that start another clause or hand the quote to something else:
# "…, so "…"", "not "…"", "a note like "…"", "nothing about "…"".
_BRIDGE_STOP_RE = re.compile(
    r"\b(?:so|not|like|such\sas|about|than|nothing|answer|question|phrase|note|line|row|label|called|but|because|"
    r"while|whereas|if|when|unless|though|although|versus|vs|whether|your|our|my|their|comment|subject|example)\b",
    re.I,
)
_UNDER_RE = re.compile(
    r"\b(?:under|per|according\sto|pursuant\sto|in|in\sthe\swords\sof|"
    r"as\s(?:stated|provided|set\sout|written|required)\s(?:in|by))\s(?:the\s)?[*_]{0,2}$",
    re.I,
)
_AFTER_UNDER_RE = re.compile(r"^\)?[\s,*_]{0,6}")
_COLON_RE = re.compile(r"^\)?[\s*_]{0,6}:[\s*_]{0,6}$")
_DASH_RE = re.compile(r"^[\s*_]{0,6}[—–-][\s*_]{0,6}$")
# "The exact wording of § 200.308 is "…"", "Here is the text of § 200.308:".
_TEXT_OF_RE = re.compile(
    r"\b(?:the\s)?(?:exact\s|actual\s|full\s|relevant\s)?(?:text|wording|language|words)\s(?:of|in|from)\s(?:the\s)?"
    r"[*_]{0,2}$",
    re.I,
)
_IS_RE = re.compile(r"^\)?\s(?:is|reads|says|states)(?:\sas\sfollows)?[\s*_]*[:,]?[\s*_]*$", re.I)
# "It states: "…"", after a sentence that names the section.
_PRONOUN_SAYS_RE = re.compile(
    r"^(?:it|this|that)\s(?:(?:also|then|further)\s)?(?:states?|reads?|says?|provides?)\b", re.I,
)
# What a quote's line may start with before its words.
_LEADER_RE = re.compile(r"^\s*(?:>\s?)*(?:[-*+•]\s+|\d{1,3}[.)]\s+)?[*_\s]*")
# The section is asked about, not reported: "what § 200.308 requires", "if
# § 200.308 requires …", "assuming § 200.414 allows …".
_INDIRECT_RE = re.compile(
    r"\b(?:what|whether|how|if|which|why|when|where|in\scase|assuming|suppos(?:e|ing)|provided)\s(?:or\snot\s)?"
    r"(?:exactly\s)?(?:the\s)?[*_]{0,3}$",
    re.I,
)
# Someone else is the one saying it does: "You said § 200.308 requires …",
# "NSF's award terms say that 2 CFR 200.308 requires …", "your auditor's
# reading is that § 200.430 requires …".
_ATTRIBUTED_RE = re.compile(
    r"\b(?:say|says|said|saying|think|thinks|thought|believe[sd]?|claim(?:s|ed)?|told\s(?:me|us|you|them)|wrote|"
    r"writes|reading\sis|view\sis|position\sis|assum(?:e|es|ed)|argu(?:e|es|ed)|heard|understand(?:s|ing\sis)?|"
    r"acknowledges?|insist(?:s|ed)?)\s?,?\s(?:that\s)?(?:the\s)?[*_]{0,3}$",
    re.I,
)
# Right after the quote: the quote is the subject of the answer's own
# sentence (""can we extend without asking" depends on your award").
_QUOTE_AS_SUBJECT_RE = re.compile(
    r"^[\s*_]*(?:is|are|was|were|would|will|does|doesn[’']t|isn[’']t|depends|cuts|counts|means|needs)\b", re.I,
)
# Someone else's words: a paper of the user's, a file, a person.
_OTHER_VOICE_RE = re.compile(
    r"\b(?:your|our|my|their)\s[\w’'-]+"
    r"|\b(?:the|this|that|an?)\s(?:[\w’'&-]+\s){0,2}" + _DOC_NOUN + r"\b"
    r"|\b[\w-]+\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|md)\b"
    r"|\b(?:you|we|i|they|he|she|people|someone|somebody|some|many|others?|pi|officer|sponsor|reviewer|auditor|office|"
    r"department|staff|colleague)\b[^\"“”\n]{0,40}\b(?:say|says|said|wrote|writes?|ask|asks|asked|think|thinks?|"
    r"thinking|told|claims?|claimed|described|argue[sd]?|assume[sd]?|believe[sd]?|heard)\b",
    re.I,
)
# The sentence says these are not the regulation's words.
_DENIED_RE = re.compile(
    r"\b(?:does\snot|doesn[’']t|did\snot|didn[’']t|do\snot|don[’']t|never|nowhere|not\strue|untrue|myth|"
    r"misconception|incorrect|wrong|mistaken|misquot\w+|misstat\w+|misread\w*|rather\sthan|instead\sof|"
    r"not\swhat|no\ssuch|is\snot|isn[’']t|not\ssay|not\sthe\ssame)\b",
    re.I,
)
# A name, a rewording, a translation or suggested wording: nobody's text.
_NOT_A_QUOTE_RE = re.compile(
    r"\bi\.e\.|\be\.g\."
    r"|\b(?:so-called|called|known\sas|referred\sto\sas|termed|dubbed|nicknamed|labell?ed|titled|entitled|headed|"
    r"means|meaning|that\sis|in\sother\swords|in\sshort|in\splain\s(?:terms|language|english)|roughly|"
    r"loosely|essentially|effectively|basically|paraphras\w+|translat\w+|traducci\w+|summar\w+|gist|boils\sdown|"
    r"sample|template|example|for\sinstance|suggest\w*|recommend\w*|consider|draft|something\slike|"
    r"(?:language|wording|phrasing)\s(?:like|such\sas)|search(?:ing)?\sfor|ask\syourself|"
    r"(?:could|can|might|may|should|would)\s(?:write|say|ask|use|phrase|word|respond|reply|tell|put|add|include|"
    r"try|read|look))\b",
    re.I,
)
# Said anywhere in the sentence, the marks hold the answer's own wording:
# "In short, § 200.423 says "…"", "translated into Spanish, § 200.423 says".
_REWORDED_RE = re.compile(
    r"\b(?:paraphras\w+|translat\w+|traducci\w+|summar\w+|in\sother\swords|in\sshort|in\sbrief|in\sessence|"
    r"in\splain\s(?:terms|language|english)|put\ssimply|simply\sput|roughly|loosely|essentially|basically|the\sgist)\b",
    re.I,
)
_TITLE_MAX_WORDS = 10
_SENTENCE_VERB_RE = re.compile(r"\b(?:must|shall|may|should|will|is|are|was|were|has|have|does|do|can|cannot)\b", re.I)
_SENTENCE_START_RE = re.compile(r"[.!?][\"”’)\]*_]{0,4}\s+(?=[\"“‘(*_]{0,4}[A-Z§])")
_REF_AFTER_RE = re.compile(r"^[\s.,;:)\]*_]{0,6}(?:\(|—|–|-)?\s?(?:(?:under|per|in|from|at)\s)?(?:the\s)?")
_REF_AFTER_FORM_RE = re.compile(r"\(|\b(?:under|per|from)\b")
_REF_AFTER_DASH_RE = re.compile(r"[—–]")
_EARLIER = "Q"                                # an earlier quote of the sentence, where who says a later one is read


@dataclass
class _Mention:
    start: int
    end: int
    ref: Optional[re.Match[str]] = None
    book: Optional[tuple[str, Optional[str]]] = None


def _mentions(text: str) -> list[_Mention]:
    """Each place ``text`` names a regulation, its section, or "the
    passage", in order."""
    out = [_Mention(m.start(), m.end(), ref=m) for m in SECTION_RE.finditer(text)
           if not _OF_OWN_DOC_RE.match(text[m.end():m.end() + 120])]
    for name, rx, seed in _RULEBOOKS:
        out += [_Mention(m.start(), m.end(), book=(name, seed)) for m in rx.finditer(text)]
    out += [_Mention(m.start(), m.end()) for m in _SOURCE_NOUN_RE.finditer(text)]
    return sorted(out, key=lambda x: x.end)


@dataclass
class _Credit:
    regulation: bool = False                 # the sentence says the regulation (or "the passage") says the quote
    ref: Optional[re.Match[str]] = None
    book: Optional[tuple[str, Optional[str]]] = None
    direct: bool = False                     # the quote is the very thing said: "§ 200.308 states "…""


def _uncited(text: str) -> str:
    """``text`` with its citations blanked: "[Source: … § 200.423]" names a
    section, but not as the one speaking."""
    return _SOURCE_BRACKET_RE.sub(lambda m: " " * len(m.group(0)), text)


def _lead_sentences(answer: str, pos: int, quotes: Iterable[Quote]) -> tuple[str, str]:
    """The sentence before the one ``pos`` is in, and that one up to
    ``pos``, both from ``pos``'s own line; citations blanked and each
    earlier quote of the line replaced with ``_EARLIER``."""
    line_start = max(answer.rfind("\n", 0, pos) + 1, pos - LEAD_CHARS)
    lead = _uncited(answer[line_start:pos])
    out, at = [], 0
    for x in quotes:
        if x.block or x.start < line_start + at or x.end > pos:
            continue
        a, b = x.start - line_start, x.end - line_start
        out += [lead[at:a], _EARLIER + ("." if x.text.rstrip()[-1:] in ".!?" else "")]
        at = b
    lead = re.sub(r"[ \t]{2,}", " ", "".join([*out, lead[at:]]))
    starts = [m.end() for m in _SENTENCE_START_RE.finditer(lead)]
    if not starts:
        return "", lead
    return lead[starts[-2] if len(starts) > 1 else 0:starts[-1]], lead[starts[-1]:]


def _line_above(answer: str, pos: int) -> str:
    """The nearest line with text above ``pos``'s line, no more than a
    blank line away and not itself a quote; else ""."""
    end = answer.rfind("\n", 0, pos)
    for _ in range(3):
        if end <= 0:
            return ""
        start = answer.rfind("\n", 0, end) + 1
        line = answer[start:end]
        if line.strip():
            return "" if _BLOCK_LINE_RE.match(line) else line
        end = start - 1
    return ""


def _bridge(text: str) -> Optional[bool]:
    """How what stands between a saying verb and a quote ties them: True,
    the quote is the thing said; False, a few plain words lead to it; None,
    another clause has started and the quote is not the verb's."""
    if _BRIDGE_DIRECT_RE.match(text):
        return True
    if _BRIDGE_WORDS_RE.match(text) and not _BRIDGE_STOP_RE.search(text):
        return False
    return None


def _credit(answer: str, q: Quote, quotes: Iterable[Quote] = ()) -> _Credit:
    """Whether ``q`` is what its sentence says a regulation (or the cited
    passage) says — and nothing in the sentence says otherwise. Anything
    short of that is no credit.

    ``quotes``: the answer's quotes, so that one before ``q`` in the
    sentence is read as a quote and not as words."""
    none = _Credit()
    prev, intro = "", q.block
    if q.block:
        lead = _uncited(q.lead[-LEAD_CHARS:]).rstrip()
    else:
        prev, lead = _lead_sentences(answer, q.start, quotes)
        if _QUOTE_AS_SUBJECT_RE.match(answer[q.end:q.end + 40]):
            return none
        if not _LEADER_RE.sub("", lead).strip() and not prev.strip():
            # The quote begins its line: the line above may introduce it.
            above = _line_above(answer, q.start)
            if above and _introduces(above):
                lead, intro = _uncited(above[-LEAD_CHARS:]).rstrip(), True
    if _DENIED_RE.search(lead) or _REWORDED_RE.search(lead):
        return none
    titled = not q.block and _words(q.text) <= _TITLE_MAX_WORDS and not _SENTENCE_VERB_RE.search(q.text)
    named = _mentions(lead)
    if named:
        m = named[-1]
        after, before = lead[m.end:], lead[:m.start]
        if len(after) > MAX_CREDIT_CHARS or _NOT_A_QUOTE_RE.search(after) or _ATTRIBUTED_RE.search(before):
            return none
        asked_about = bool(_INDIRECT_RE.search(before))
        says = _SUBJECT_SAYS_RE.match(after)
        if says:
            # "§ 200.308 says the agency should tell the recipient "…"" is
            # the section's; "§ 200.423 says alcohol is unallowable, so "no
            # beer on the grant" …" and "§ 200.308 applies, and your policy
            # says "…"" are not.
            said = after[says.end():]
            direct = _bridge(said)
            if direct is None or _OTHER_VOICE_RE.search(said) or (asked_about and ":" not in said):
                return none
            if _TOPIC_VERB_RE.search(says.group(0)) and not (q.block or _CLAUSE_END_RE.match(answer[q.end:q.end + 12])):
                return none
            return _Credit(True, m.ref, m.book, direct)
        if asked_about or _NOT_A_QUOTE_RE.search(lead) or _OTHER_VOICE_RE.search(_TEXT_OF_RE.sub(" ", before)):
            return none
        if _COLON_RE.match(after) or (_TEXT_OF_RE.search(before) and _IS_RE.match(after)):
            return _Credit(True, m.ref, m.book, True)
        # "§ 200.308 — "Revision of budget and program plans"", "under
        # § 200.329, "Monitoring and reporting program performance,"": a
        # short run with no verb after a dash or a comma is the title.
        if titled:
            return none
        if _DASH_RE.match(after):
            return _Credit(True, m.ref, m.book)
        if _UNDER_RE.search(before) and _bridge(_AFTER_UNDER_RE.sub("", after, count=1)) is not None:
            return _Credit(True, m.ref, m.book)
        # A heading that names the section, and the quote under it.
        if intro and _HEADING_LINE_RE.match(lead) and len(after) <= HEADING_CHARS:
            return _Credit(True, m.ref, m.book)
        # "The rule on dependents' travel:" over a quote names no section;
        # the line under the quote may ("— 2 CFR 200.475(c)(2)").
        if not intro or m.ref is not None or m.book is not None:
            return none
    # "§ 200.308(f)(10) covers timing. It states: "…"".
    own = _LEADER_RE.sub("", lead)
    pronoun = None if q.block else _PRONOUN_SAYS_RE.match(own)
    if pronoun:
        direct = _bridge(own[pronoun.end():])
        subjects = _mentions(prev)
        if direct is None or not subjects or _OTHER_VOICE_RE.search(prev) or _DENIED_RE.search(prev):
            return none
        subject = next((x for x in subjects if x.ref is not None), subjects[0])
        return _Credit(True, subject.ref, subject.book, direct)
    if q.block or _OTHER_VOICE_RE.search(lead) or _NOT_A_QUOTE_RE.search(lead):
        return none
    # ""…" (§ 200.423)", or the section after a dash under the quote.
    line_end = answer.find("\n", q.end)
    line_end = len(answer) if line_end == -1 else line_end
    after_quote = _uncited(answer[q.end:min(q.end + LEAD_CHARS, line_end)])[:80]
    under = False
    if not after_quote.strip(" \t.,*_") and line_end < len(answer):
        next_end = answer.find("\n", line_end + 1)
        below = answer[line_end + 1:len(answer) if next_end == -1 else next_end]
        after_quote = _LEADER_RE.sub("", _uncited(below[:LEAD_CHARS]))[:120]
        under = True
    lead_in = _REF_AFTER_RE.match(after_quote)
    assert lead_in is not None               # every part of the pattern may be empty
    dashed = bool(_REF_AFTER_DASH_RE.search(lead_in.group(0)))
    if not (_REF_AFTER_FORM_RE.search(lead_in.group(0)) or dashed) or (under and not dashed):
        return none
    ref = SECTION_RE.match(after_quote, lead_in.end())
    if not ref or _OF_OWN_DOC_RE.match(after_quote[ref.end():]):
        return none
    # After a dash the section must end the line: ""…" — § 200.308 would
    # treat that as a rebudget" credits nothing.
    if dashed and after_quote[ref.end():].strip(" \t.,)*_"):
        return none
    return _Credit(True, ref)


def misquote(answer: str, start: int, end: int, cited: Texts, *, quotes: Optional[list[Quote]] = None,
             lead_from: Optional[int] = None, read: Optional[Texts] = None,
             asked: Optional[Texts] = None) -> Optional[str]:
    """The first quote of a cited claim (``answer[start:end]``) that its
    sentence credits to the regulation and that is neither in the passages
    the claim cites (``cited``) nor in anything else the turn read
    (``read``: every passage, the attached documents) word for word; None
    when there is none.

    ``lead_from``: where the text this claim's citation closes begins (the
    uncited clauses and sentences before it on its line); a quote there is
    held to the same citation.

    ``asked``: the user's question. Words of it in quotation marks are the
    user's ("Under § 200.423, "can we pay for beer" …") — unless they are
    the very thing the regulation is said to say: "Yes — § 200.308 states
    "…"" with the user's own misquotation is still a misquotation."""
    every = quote_spans(answer) if quotes is None else quotes
    for q in every[:MAX_QUOTES]:
        before = lead_from is not None and lead_from <= q.start and q.end <= start
        if (q.end <= start or q.start >= end) and not before:
            continue
        if _words(q.text) < MIN_WORDS:
            continue
        credit = _credit(answer, q, every)
        if not credit.regulation:
            continue
        if cited.has(q.text) or (read is not None and read.has(q.text)):
            continue
        if not credit.direct and asked is not None and asked.has(q.text):
            continue
        return q.text
    return None


# ---------------------------------------------------------------------------
# A regulation quoted or described with no citation
# ---------------------------------------------------------------------------

_SAYING = (
    r"states?|stated|says?|said|provides?|requires?|allows?|permits?|prohibits?|defines?|sets?|establish(?:es)?|"
    r"mandates?|specif(?:y|ies)|reads?|limits?|caps?|directs?|calls\sfor|imposes?|bars?|excludes?|"
    r"authorizes?|restricts?|raises?|raised|lowers?|lowered"
)
_SAYS_AFTER_RE = re.compile(
    r"^[*_]{0,3}(?:\s?\([^()\n]{0,60}\))?(?:\sof\sthe\s(?:CFR|uniform\sguidance|regulation))?"
    r"(?:[’']s\s(?:rule|requirement|text|language|limit|threshold)\sis\b"
    r"|[\s,]{0,4}(?:(?:which|that|also|generally|specifically|only|now|further|expressly|"
    r"explicitly|itself|clearly|still|does\snot|doesn[’']t|did\snot|no\slonger)\s){0,3}(?:" + _SAYING + r")\b)",
    re.I,
)
# A rule stated: with a section number beside it, a statement of what the
# section requires.
_RULE_RE = re.compile(
    r"\b(?:must|shall|required|requires?|requirements?|may\snot|cannot|prohibit\w*|unallowable|allowable|allowed|"
    r"permitted|prior\s(?:written\s)?approval|thresholds?|limit(?:s|ed)?|at\sleast|no\smore\sthan|up\sto|"
    r"no\slater\sthan|within\s\d+)\b|\b\d+\s(?:calendar\s|business\s)?(?:days|months|years)\b|[$€£]\s?\d|\d\s?%",
    re.I,
)
# The rule is said to come from the section: "Under § 200.308, …", "…
# (2 CFR 200.308)". "(see § 200.308)" only points.
_RULE_FROM_RE = re.compile(
    r"(?:\b(?:under|per|according\sto|pursuant\sto|(?:as\s)?required\sby|in\saccordance\swith)\s(?:the\s)?|\(\s?)"
    r"[*_]{0,2}$",
    re.I,
)
# "§ 200.308 — prior approval is required for …".
_RULE_AFTER_RE = re.compile(r"^[*_]{0,2}\s{0,2}[—–]\s")
# Verbs that with a rule beside them say what the section holds ("§ 200.407
# lists the costs that need prior approval"), and alone only what it is
# about ("§ 200.313 covers equipment").
_HOLDS_AFTER_RE = re.compile(r"^[*_]{0,3}(?:\s?\([^()\n]{0,60}\))?[\s,]{0,4}(?:(?:which|that|also)\s){0,2}(?:lists?|covers?|addresses|governs?)\b", re.I)
# The answer already says it has no source for this.
_DISCLAIMED_RE = re.compile(
    r"\b(?:don[’']t|do\snot|cannot|can[’']t|couldn[’']t|could\snot|unable\sto|not\sable\sto|wasn[’']t\sable\sto|"
    r"didn[’']t|did\snot)\s(?:have|find|locate|access|confirm|verify|quote|see|retrieve|return)\b"
    r"|\bno\s(?:source|passage|snippet|text|citation)\b|\bfrom\s(?:my\s)?memory\b|\bgeneral\sknowledge\b"
    r"|\bwithout\sa\s(?:source|citation)\b|\bunsourced\b|\bnot\s(?:been\s)?(?:verified|checked|confirmed|sourced)\b"
    r"|\bnot\s(?:in|from|found\sin|included\sin|part\sof)\s(?:the|a|any|my|your)\s(?:\w+\s){0,3}"
    r"(?:knowledge\sbases?|sources?|passages?|snippets?|documents?)\b"
    r"|\bnone\sof\s(?:this|that|what\sfollows|the\sfollowing|the\sabove)\b[^.\n]{0,40}\bsource"
    r"|\b(?:verify|confirm|check)\b[^.\n]{0,60}\b(?:eCFR|official|current\s(?:text|regulation|rule))\b",
    re.I,
)
# Said once for everything after it: the reader has been told.
_DISCLAIMS_ALL_RE = re.compile(
    r"\bfrom\s(?:my\s)?memory\b|\b(?:my\s)?general\sknowledge\b|\btraining\s(?:data|knowledge)\b"
    r"|\bnot\s(?:been\s)?(?:verified|sourced)\b|\bunsourced\b|\bunverified\b"
    r"|\bnone\sof\s(?:this|that|what\sfollows|the\sfollowing)\b[^.\n]{0,40}\bsource"
    r"|\bnot\sfrom\s(?:a|any|the)\s(?:retrieved\s)?(?:source|passage|knowledge\sbase)",
    re.I,
)
_BLOCK_START_RE = re.compile(r"^\s{0,3}(?:[-*+•]\s|\d{1,3}[.)]\s|\||#{1,6}\s|>)")
_NO_WRAP_UNDER = ("|", "#", ">")


@dataclass(frozen=True)
class Unsourced:
    ref: str               # as the answer wrote it ("§ 200.308(c)"), or the rulebook's name
    kind: str              # "quote" | "claim"
    seed_id: Optional[str]  # the built-in knowledge base that holds it


def _core(m: re.Match[str]) -> tuple[str, str]:
    """``(key, named)`` of a section match: the number a source would carry
    ("200.308"; "2 cfr 200" for a whole part) and what names its rulebook."""
    g = m.groupdict()
    if g.get("title"):
        num = g["num"]
        return (num if "." in num else f"{g['title']} cfr {num}"), f"{g['title']} CFR {num}"
    if g.get("far"):
        return g["farnum"], f"{g['far']} {g['farnum']}"
    num = g.get("sec") or g.get("sec2") or ""
    return num, f"§ {num}"


def _in_evidence(key: str, texts: list[str]) -> bool:
    if " cfr " in key:
        title, part = key.split(" cfr ")
        rx = re.compile(rf"\b{title}\s?C\.?\s?F\.?\s?R\.?\s?(?:(?:parts?|§§?|sections?)\s?)?{re.escape(part)}(?!\d)", re.I)
        return any(rx.search(t) for t in texts)
    rx = re.compile(rf"(?<![\d.]){re.escape(key)}(?!\d)")
    return any(key in t and rx.search(t) for t in texts)


def _blank(text: str, spans: list[tuple[int, int]]) -> str:
    """``text`` with each span turned to spaces, so offsets hold."""
    out = list(text)
    for a, b in spans:
        out[a:b] = " " * (b - a)
    return "".join(out)


def without_quotes(text: str, quotes: list[Quote], base: int = 0) -> str:
    """``text`` (which starts at ``base`` of the answer ``quotes`` were read
    from) with its quoted runs blanked: a square bracket in a quote is the
    quote's own insertion, not a citation."""
    return _blank(text, [(max(0, q.start - base), min(len(text), q.end - base)) for q in quotes
                         if not q.block and q.end > base and q.start < base + len(text)])


def _disclaimed(text: str, key: str) -> bool:
    """Whether ``text`` says it has no source for the section ``key``: in a
    sentence that names it, or one that names no section at all ("From
    memory, not from a source: …"). "I don't have the text of § 200.308"
    says nothing of § 200.407 beside it."""
    cuts = [0, *(m.end() for m in _SENTENCE_START_RE.finditer(text)), len(text)]
    for a, b in zip(cuts, cuts[1:]):
        sentence = text[a:b]
        if not _DISCLAIMED_RE.search(sentence):
            continue
        named = {_core(m)[0] for m in SECTION_RE.finditer(sentence)}
        if not named or key in named:
            return True
    return False


def _pasted(question: str) -> list[str]:
    """The user's question, when it carries a regulation's text (a long
    quote) and not just its number: then the section it names has a source
    in the turn."""
    if not question or len(question) > MAX_ANSWER_CHARS:
        return []
    return [question] if any(_words(q.text) >= PASTED_WORDS for q in quote_spans(question)) else []


def _paragraphs(answer: str) -> list[tuple[int, int]]:
    """``[start, end)`` of each paragraph: a line (a list item, a table
    row, a heading) with the soft-wrapped lines under it."""
    bounds: list[tuple[int, int]] = []
    at, above = 0, ""
    for line in answer.split("\n"):
        end = at + len(line)
        wraps = (
            bool(bounds) and bool(line.strip()) and bool(above.strip())
            and not _BLOCK_START_RE.match(line) and not above.lstrip().startswith(_NO_WRAP_UNDER)
        )
        if wraps:
            bounds[-1] = (bounds[-1][0], end)
        else:
            bounds.append((at, end))
        at, above = end + 1, line
    return bounds


def unsourced_regulation(answer: str, evidence: Union[Texts, Iterable[str]] = (), question: str = "") -> list[Unsourced]:
    """The regulation sections ``answer`` quotes or states the rule of in a
    statement no citation covers, each once, in order.

    Covered means: a citation in the statement's own paragraph, list item
    or table row; or — for a section's rule — the section named in a cited
    paragraph of the answer, anywhere in ``evidence`` (the passages,
    documents and tool results the turn read) or beside section text the
    user pasted into the question. A quote is covered only by a citation in
    its paragraph, or by being in ``evidence`` or that pasted text word for
    word. Nothing is reported after the answer says it speaks from memory.
    """
    if not answer or len(answer) > MAX_ANSWER_CHARS:
        return []
    if not (SECTION_RE.search(answer) or any(rx.search(answer) for _, rx, _ in _RULEBOOKS)):
        return []
    read = evidence if isinstance(evidence, Texts) else Texts(evidence)
    pasted = _pasted(question)
    asked = Texts(pasted)
    question = question if question and len(question) <= MAX_ANSWER_CHARS else ""
    echoed = Texts([question])
    numbered = [*read.raw, *pasted]
    quotes = quote_spans(answer)
    # The statement splitter is not written for one line of many thousand
    # characters, which no answer has.
    statements = markdown_statements(answer) if max(map(len, answer.split("\n"))) <= MAX_LINE_CHARS else []
    masked = _blank(answer, [(q.start, q.end) for q in quotes if not q.block])
    unquoted = _blank(answer, [(q.start, q.end) for q in quotes])
    bounds = _paragraphs(answer)
    starts = [a for a, _ in bounds]

    def para_of(pos: int) -> tuple[int, int]:
        return bounds[max(0, bisect.bisect_right(starts, pos) - 1)]

    cited_paras = {para_of(m.start()) for m in _CITE_MARK_RE.finditer(masked)}
    cited_text = [answer[a:b] for a, b in cited_paras]
    # From where the answer says it is speaking from memory.
    silent_from = min(
        (m.start() for m in _DISCLAIMS_ALL_RE.finditer(answer)
         if not SECTION_RE.search(answer[slice(*para_of(m.start()))])),
        default=len(answer) + 1,
    )
    found: dict[str, Unsourced] = {}
    sourced: list[tuple[int, int]] = []      # quotes found in what the turn read

    def add(key: str, ref: str, kind: str, seed: Optional[str]) -> None:
        had = found.get(key)
        if had is None or (kind == "quote" and had.kind != "quote"):
            found[key] = Unsourced(had.ref if had else ref, kind, seed)

    # Quotes credited to a regulation.
    for q in quotes[:MAX_QUOTES]:
        if q.start >= silent_from or _words(q.text) < MIN_WORDS:
            continue
        credit = _credit(answer, q, quotes)
        if not credit.regulation or (credit.ref is None and credit.book is None):
            continue
        a, b = para_of(q.start)
        if q.block:
            # The line that introduces it, the block, and the credit under it.
            lead_at = answer.rfind(q.lead, 0, q.start) if q.lead else -1
            a = para_of(lead_at)[0] if lead_at != -1 else a
            b = para_of(min(len(answer) - 1, q.end + 2))[1]
        if _CITE_MARK_RE.search(masked, a, b) or _DISCLAIMED_RE.search(answer[a:b]):
            continue
        if read.has(q.text) or asked.has(q.text):
            sourced.append((q.start, q.end))
            continue
        # The user's own short quote of the section, repeated back.
        in_question = (
            _in_evidence(_core(credit.ref)[0], [question]) if credit.ref is not None
            else any(rx.search(question) for name, rx, _ in _RULEBOOKS if credit.book and name == credit.book[0])
        )
        if in_question and echoed.has(q.text):
            sourced.append((q.start, q.end))
            continue
        if credit.ref is not None:
            key, named = _core(credit.ref)
            add(key, credit.ref.group(0).strip(), "quote", builtin_kbs.seed_for_reference(named))
        elif credit.book is not None:
            add(credit.book[0], credit.book[0], "quote", credit.book[1])

    # Statements of what a section requires.
    for st in statements:
        if st.kind != "claim" or st.start is None or st.end is None or st.start >= silent_from:
            continue
        a, b = para_of(st.start)
        if (a, b) in cited_paras or answer[st.start:st.end].rstrip("*_ ").endswith("?"):
            continue
        if any(qa < st.end and qb > st.start for qa, qb in sourced):
            continue
        # Without the quoted text, which is judged above or is someone
        # else's ("your award says …").
        text = unquoted[st.start:st.end]
        rule = bool(_RULE_RE.search(text))
        for m in SECTION_RE.finditer(text):
            after, before = text[m.end():m.end() + 160], text[max(0, m.start() - 80):m.start()]
            # "what § 200.308 requires", "You said § 200.308 requires …":
            # asked about or reported, not stated.
            if _OF_OWN_DOC_RE.match(after) or _INDIRECT_RE.search(before) or _ATTRIBUTED_RE.search(before):
                continue
            key, named = _core(m)
            says = bool(_SAYS_AFTER_RE.match(after))
            # "Under § 200.308, you must …", "… is required (2 CFR 200.308)".
            # A whole part ("2 CFR 200") is named in passing far more often
            # than it is said to state something.
            from_it = (
                bool(_RULE_FROM_RE.search(before)) or bool(_HOLDS_AFTER_RE.match(after))
                or (m.start() == 0 and bool(_RULE_AFTER_RE.match(after)))
            )
            if not (says or (rule and from_it and " cfr " not in key)):
                continue
            if _in_evidence(key, numbered) or _in_evidence(key, cited_text) or _disclaimed(answer[a:b], key):
                continue
            add(key, m.group(0).strip(), "claim", builtin_kbs.seed_for_reference(named))
    return list(found.values())


def _listed(items: list[str]) -> str:
    if len(items) <= 2:
        return " and ".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def note_for(found: list[Unsourced], *, suggestable: Optional[dict[str, str]] = None,
             consulted_titles: Iterable[object] = ()) -> str:
    """The note under an answer for what ``unsourced_regulation`` found:
    which sections, that the wording was not checked, and the built-in
    knowledge base to ask. "" when there is nothing to note.

    ``suggestable``: seed id → title of the built-in knowledge bases this
    person can attach; None for the catalog's own names (no deployment at
    hand), {} to suggest none. ``consulted_titles``: the knowledge bases
    this turn already searched; one of those is not suggested again.
    """
    if not found:
        return ""
    quoted = [u.ref for u in found if u.kind == "quote"]
    stated = [u.ref for u in found if u.kind == "claim"]
    shown = (quoted + stated)[:MAX_REFS_SHOWN]
    parts = []
    if quoted_shown := [r for r in shown if r in quoted]:
        parts.append("quotes " + _listed(quoted_shown))
    if stated_shown := [r for r in shown if r in stated]:
        parts.append("states what " + _listed(stated_shown) + (" requires" if len(stated_shown) == 1 else " require"))
    more = len(found) - len(shown)
    what = " and ".join(parts) + (f" (and {more} more)" if more > 0 else "")
    note = (
        f"{NOTE_PREFIX}this reply {what} without citing a passage. That text was not compared with the "
        "regulation and may come from the model's memory"
        + ("; the words in quotation marks may not be the regulation's own." if quoted else ".")
    )
    catalog = builtin_kbs.SEED_TITLES if suggestable is None else suggestable
    consulted = {t.strip().casefold() for t in consulted_titles if isinstance(t, str) and t.strip()}
    titles: list[str] = []
    searched: list[str] = []
    for u in found:
        seed = u.seed_id or ""
        title = catalog.get(seed)
        # Searched this turn, under the title it has here or the catalog's.
        was = next((t for t in (title, builtin_kbs.SEED_TITLES.get(seed)) if t and t.casefold() in consulted), None)
        if was:
            if was not in searched:
                searched.append(was)
        elif title and title not in titles:
            titles.append(title)
    if titles:
        note += (
            " For the exact text with citations, ask again with the built-in knowledge base"
            + ("s " if len(titles) > 1 else " ") + _listed([f"**{t}**" for t in titles]) + " attached"
            + (", or check the official text." if not searched else ".")
        )
    if searched:
        note += (
            " " + _listed([f"**{t}**" for t in searched]) + (" was" if len(searched) == 1 else " were")
            + " searched this turn and returned no passage for it; ask for the section by number, or check "
            "the official text."
        )
    if not titles and not searched:
        note += " Check it against the official text before relying on it."
    return note


def unsourced_regulation_note(answer: str, evidence: Union[Texts, Iterable[str]] = (), question: str = "",
                              consulted_titles: Iterable[object] = (), *,
                              suggestable: Optional[dict[str, str]] = None) -> str:
    """``note_for`` what ``unsourced_regulation`` finds in ``answer``."""
    return note_for(unsourced_regulation(answer, evidence, question), suggestable=suggestable,
                    consulted_titles=consulted_titles)
