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

- a quote is checked only when its own sentence says the regulation (or
  "the passage", "the section") says it: ``§ 200.308 states "…"``,
  ``Under § 200.308, "…"``, ``§ 200.308: "…"``. A quote with no such credit,
  one the sentence gives to anyone else ("the policy says", "your award
  says", "the PI wrote"), one it denies ("§ 200.308 does not say …") or
  rewords ("in other words"), and suggested wording are left alone;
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
        if end - start <= MAX_QUOTE_CHARS and _lead_text(lead).endswith(":"):
            inside = any(start <= q.start < end and _words(q.text) >= MIN_WORDS for q in out)
            if not inside:
                body = " ".join(_BLOCK_LINE_RE.sub("", text).strip() for _, text in lines[i:j])
                body = _SOURCE_BRACKET_RE.sub(" ", body).strip(_WRAPPING_MARKS)
                out.append(Quote(start, end, body, block=True, lead=lead))
        i = j
    return sorted(out, key=lambda q: q.start)


def _lead_text(line: str) -> str:
    return _CITE_MARK_RE.sub("", line[-LEAD_CHARS:]).strip().strip("*_ ").strip()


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


def _fold(text: str) -> str:
    """The words of ``text``, one space apart, as they are compared: lower
    case; curly marks, dashes and odd spaces folded as the claim check
    folds an excerpt (``output_sourcing.fold``); and nothing but the words
    — no formatting marks, punctuation, quotation marks or list letters. A
    figure reads the same in words or digits ("three months", "25%") and
    "Section 200.329" the same as "§ 200.329"."""
    t = osrc._MARKUP_RE.sub("", text).translate(_TRANSLATE).lower()
    t = _SECTION_SIGN_RE.sub("§ ", t)
    t = _ENUMERATOR_RE.sub(" ", t)
    t = _NUMBER_WORD_RE.sub(lambda m: str(osrc.NUMBER_WORDS[m.group(0)]), t)
    t = _PERCENT_RE.sub("%", t)
    return " ".join(_TOKEN_RE.findall(t))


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
            self._norms = [f" {_fold(t)} " for t in self.raw]
        return self._norms

    def has(self, quote: str) -> bool:
        return _verbatim(_pieces(quote), self.norms())


_EMPHASIS_NOTE_RE = re.compile(r"\s?\((?:emphasis|italics|bold)\s(?:added|mine|supplied)\)\s?", re.I)
# "[T]he recipient": the capital is the quoter's, the word is the passage's.
_BRACKET_LETTER_RE = re.compile(r"(?<![A-Za-z])\[([A-Za-z])\](?=[a-z])")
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
# version.
SECTION_RE = re.compile(
    r"\b(?P<title>\d{1,2})\s?C\.?\s?F\.?\s?R\.?\s?(?:(?:parts?|§§?|sections?)\s?)?(?P<num>\d{1,4}(?:\.\d+[a-z]?)?(?:-\d+)?)" + _PARAS
    + r"|§§?\s?(?P<sec>\d{1,4}\.\d+[a-z]?(?:-\d+)?)" + _PARAS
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
    r"prohibits?|specif(?:y|ies)|directs?|adds?|notes?|explains?|describes?|includes?|names?|sets?|establish(?:es)?|"
    r"mandates?|limits?|declares?|puts\sit|is\s(?:explicit|clear|plain|blunt))"
)
_SAY_RE = re.compile(r"\b" + _SAY + r"\b", re.I)
# Right after the regulation's name: it is the one saying.
_SUBJECT_SAYS_RE = re.compile(
    r"^(?:\s?\([^()\n]{0,60}\))?(?:\sof\sthe\s(?:CFR|uniform\sguidance|regulation))?[\s,*_]{0,6}"
    r"(?:(?:which|that|also|itself|then|further|expressly|explicitly|clearly|simply|now|still)\s){0,3}" + _SAY + r"\b"
    r"|^[’']s\s(?:own\s|exact\s)?(?:wording|words|text|language)\s(?:is|are|reads?|says?)\b",
    re.I,
)
_UNDER_RE = re.compile(
    r"\b(?:under|per|according\sto|pursuant\sto|in|as\s(?:stated|provided|set\sout|written|required)\s(?:in|by))"
    r"\s(?:the\s)?[*_]{0,2}$",
    re.I,
)
_COLON_RE = re.compile(r"^[\s*_]{0,6}:[\s*_]{0,6}$")
_DASH_RE = re.compile(r"^[\s*_]{0,6}[—–-][\s*_]{0,6}$")
_TO_COLON_RE = re.compile(r"^[^:\n]{0,80}:[\s*_]{0,6}$")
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
    r"\b(?:so-called|called|known\sas|referred\sto\sas|termed|dubbed|nicknamed|labell?ed|titled|entitled|headed|"
    r"means|meaning|i\.e\.|that\sis|in\sother\swords|in\sshort|in\splain\s(?:terms|language|english)|roughly|"
    r"loosely|essentially|effectively|basically|paraphras\w+|translat\w+|traducci\w+|summar\w+|gist|boils\sdown|"
    r"sample|template|example|for\sinstance|e\.g\.|suggest\w*|recommend\w*|consider|draft|something\slike|"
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


def _uncited(text: str) -> str:
    """``text`` with its citations blanked: "[Source: … § 200.423]" names a
    section, but not as the one speaking."""
    return _SOURCE_BRACKET_RE.sub(lambda m: " " * len(m.group(0)), text)


def _sentence_before(answer: str, pos: int) -> str:
    lead = _uncited(answer[max(answer.rfind("\n", 0, pos) + 1, pos - LEAD_CHARS):pos])
    starts = [m.end() for m in _SENTENCE_START_RE.finditer(lead)]
    return lead[starts[-1]:] if starts else lead


def _credit(answer: str, q: Quote) -> _Credit:
    """Whether the sentence ``q`` is in says, in so many words, that a
    regulation (or the cited passage) says it — and nothing in it says
    otherwise. Anything short of that is no credit."""
    lead = _uncited(q.lead[-LEAD_CHARS:]).rstrip() if q.block else _sentence_before(answer, q.start)
    none = _Credit()
    if _DENIED_RE.search(lead) or _REWORDED_RE.search(lead):
        return none
    named = _mentions(lead)
    if named:
        m = named[-1]
        after = lead[m.end:]
        if len(after) > MAX_CREDIT_CHARS or _NOT_A_QUOTE_RE.search(after):
            return none
        says = _SUBJECT_SAYS_RE.match(after)
        if says:
            said = after[says.end():]
            # "§ 200.308 says the agency should tell the recipient "…"" is
            # the section's; "§ 200.308 applies, and your policy says "…""
            # is not.
            if _OTHER_VOICE_RE.search(said) and _SAY_RE.search(said):
                return none
            return _Credit(True, m.ref, m.book)
        # "§ 200.308 — "Revision of budget and program plans"", "under
        # § 200.329, "Monitoring and reporting program performance,"": a
        # short run with no verb after a dash or a comma is the title.
        titled = not q.block and _words(q.text) <= _TITLE_MAX_WORDS and not _SENTENCE_VERB_RE.search(q.text)
        if _COLON_RE.match(after) or _TO_COLON_RE.match(after):
            says_so = True
        else:
            says_so = bool(_DASH_RE.match(after) or _UNDER_RE.search(lead[:m.start])) and not titled
        if says_so and not _OTHER_VOICE_RE.search(lead) and not _NOT_A_QUOTE_RE.search(lead):
            return _Credit(True, m.ref, m.book)
        return none
    if q.block or _OTHER_VOICE_RE.search(lead) or _NOT_A_QUOTE_RE.search(lead):
        return none
    # ""…" (§ 200.423)".
    line_end = answer.find("\n", q.end)
    after_quote = answer[q.end:min(q.end + 80, len(answer) if line_end == -1 else line_end)]
    lead_in = _REF_AFTER_RE.match(after_quote)
    assert lead_in is not None               # every part of the pattern may be empty
    if not _REF_AFTER_FORM_RE.search(lead_in.group(0)):
        return none
    ref = SECTION_RE.match(after_quote, lead_in.end())
    if ref and not _OF_OWN_DOC_RE.match(after_quote[ref.end():]):
        return _Credit(True, ref)
    return none


def misquote(answer: str, start: int, end: int, cited: Texts, *, quotes: Optional[list[Quote]] = None,
             lead_from: Optional[int] = None, read: Optional[Texts] = None) -> Optional[str]:
    """The first quote of a cited claim (``answer[start:end]``) that its
    sentence credits to the regulation and that is neither in the passages
    the claim cites (``cited``) nor in anything else the turn read
    (``read``: every passage, the attached documents) word for word; None
    when there is none.

    ``lead_from``: where the text this claim's citation closes begins (the
    uncited clauses and sentences before it on its line); a quote there is
    held to the same citation.

    The user's question is not a source: "Yes — § 200.308 states "…""
    with the user's own misquotation is still a misquotation."""
    for q in (quote_spans(answer) if quotes is None else quotes)[:MAX_QUOTES]:
        before = lead_from is not None and lead_from <= q.start and q.end <= start
        if (q.end <= start or q.start >= end) and not before:
            continue
        if _words(q.text) < MIN_WORDS or not _credit(answer, q).regulation:
            continue
        if cited.has(q.text) or (read is not None and read.has(q.text)):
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
    r"^(?:\s?\([^()\n]{0,60}\))?(?:\sof\sthe\s(?:CFR|uniform\sguidance|regulation))?"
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
_HOLDS_AFTER_RE = re.compile(r"^(?:\s?\([^()\n]{0,60}\))?[\s,]{0,4}(?:(?:which|that|also)\s){0,2}(?:lists?|covers?|addresses|governs?)\b", re.I)
_OPEN_QUESTION_RE = re.compile(r"\b(?:whether|if|when|where|in\scase)\s(?:or\snot\s)?(?:the\s)?$", re.I)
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
        credit = _credit(answer, q)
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
            if _OF_OWN_DOC_RE.match(after) or _OPEN_QUESTION_RE.search(before):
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
