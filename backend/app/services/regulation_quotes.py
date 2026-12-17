"""Quotation marks and section numbers in a chat answer, held to a source.

An external tester reported that chat misquotes the Uniform Guidance (#1279).
Two things a reader takes on trust were not checked:

- Text in quotation marks credited to a cited passage. The claim check
  (``chat_claim_check``) asked only whether the passage states the claim, so
  ``§ 200.308 states: "…reworded…" [Source: …]`` passed when the meaning
  matched. ``misquote`` finds such a quote and compares it with the passage
  word for word.
- A regulation quoted or described with no citation at all, which the claim
  check never sees. ``unsourced_regulation`` finds those statements and
  ``unsourced_regulation_note`` writes the note shown under the answer, with
  the built-in knowledge base that holds the text.

Both read free text, so both are written to stay quiet when unsure: a short
quoted term, a quote of the user's own document or question, suggested
wording, a section title, a pointer ("see § 200.308"), a question and a
statement that already says it has no source are all left alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

from app.services import builtin_kbs
from app.services import output_sourcing as osrc
from app.services.output_statements import markdown_statements

# Words a quote needs before it is compared: fewer is a term in quotation
# marks ("prior approval", "modified total direct costs"), which an answer
# may inflect or shorten. A quote the sentence credits to the regulation in
# so many words is held to the lower count.
MIN_WORDS_ATTRIBUTED = 4
MIN_WORDS = 6
MAX_REFS_SHOWN = 4
EDGE_CHARS = 3            # how far from a passage's edge a quote that runs into the next passage may stop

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


_DOUBLE_RE = re.compile(r"[\"“]([^\"“”\n]{2,}?)[\"”]")
# Single marks, where the apostrophe of "recipient's" neither opens nor
# closes one.
_SINGLE_RE = re.compile(r"(?<![\w'‘’])['‘](?=\S)((?:[^'‘’\n]|(?<=\w)['’](?=\w))+?)(?<=\S)['’](?![\w'’])")
_BLOCK_LINE_RE = re.compile(r"^\s{0,3}(?:>\s?)+")
_WRAPPING_MARKS = "\"“”'‘’ \t"


def _words(text: str) -> int:
    return len(osrc.fold(text)[0].split())


def quote_spans(answer: str) -> list[Quote]:
    """Every run of ``answer`` in quotation marks, and every blockquote a
    line ending in a colon introduces that has no quotation marks of its
    own, in order."""
    out: list[Quote] = []
    for m in _DOUBLE_RE.finditer(answer or ""):
        out.append(Quote(m.start(), m.end(), m.group(1)))
    doubles = [(q.start, q.end) for q in out]
    for m in _SINGLE_RE.finditer(answer or ""):
        if not any(a <= m.start() < b for a, b in doubles):
            out.append(Quote(m.start(), m.end(), m.group(1)))
    # Blockquotes.
    at, lines = 0, []
    for line in (answer or "").split("\n"):
        lines.append((at, line))
        at += len(line) + 1
    i = 0
    while i < len(lines):
        if not _BLOCK_LINE_RE.match(lines[i][1]):
            i += 1
            continue
        j = i
        while j < len(lines) and _BLOCK_LINE_RE.match(lines[j][1]):
            j += 1
        start, end = lines[i][0], lines[j - 1][0] + len(lines[j - 1][1])
        lead = next((text for _, text in reversed(lines[:i]) if text.strip()), "")
        body = " ".join(_BLOCK_LINE_RE.sub("", text).strip() for _, text in lines[i:j])
        body = _CITE_MARK_RE.sub(" ", body).strip(_WRAPPING_MARKS)
        inside = [q for q in out if start <= q.start < end and _words(q.text) >= MIN_WORDS_ATTRIBUTED]
        if not inside and _lead_text(lead).endswith(":"):
            out.append(Quote(start, end, body, block=True, lead=lead))
        i = j
    return sorted(out, key=lambda q: q.start)


def _lead_text(line: str) -> str:
    return _CITE_MARK_RE.sub("", line).strip().strip("*_ ").strip()


# ---------------------------------------------------------------------------
# Word for word
# ---------------------------------------------------------------------------

_SOURCE_BRACKET_RE = re.compile(r"\[(?:S\d+|Source:)[^\[\]\n]*\]|【[^】\n]*】")
_BRACKET_LETTER_RE = re.compile(r"\[([A-Za-z])\]")
_EMPHASIS_NOTE_RE = re.compile(r"\s*\((?:emphasis|italics|bold)\s+(?:added|mine|supplied)\)\s*", re.I)
# What a quote may leave out and still be the passage's words: an ellipsis
# ("…", "...", ". . . .") or an insertion in square brackets.
_GAP_RE = re.compile(r"\s*(?:…|\.(?:\s?\.){2,}|\[[^\[\]\n]{0,120}\])\s*")
_EDGE_PUNCT = " \t,;:.!?-"


_NUMBER_WORD_RE = re.compile(r"\b(?:" + "|".join(sorted(osrc.NUMBER_WORDS, key=len, reverse=True)) + r")\b")
_PERCENT_RE = re.compile(r"(?<=\d)\s*(?:percent|per cent|%)")


def _fold(text: str) -> str:
    """``output_sourcing.fold``, and a figure written either way reads the
    same: "three months" for "3 months" and "25%" for "25 percent" are the
    passage's words to a reader."""
    folded = osrc.fold(text)[0]
    folded = _NUMBER_WORD_RE.sub(lambda m: str(osrc.NUMBER_WORDS[m.group(0)]), folded)
    return _PERCENT_RE.sub("%", folded)


def _pieces(quote: str) -> list[str]:
    """The folded runs of a quote that must each be in the passage, in
    order: the quote cut at its ellipses and bracketed insertions, without
    the punctuation at each cut."""
    q = _SOURCE_BRACKET_RE.sub(" ", quote or "")
    q = _EMPHASIS_NOTE_RE.sub(" ", q)
    q = _BRACKET_LETTER_RE.sub(r"\1", q)          # "[T]he recipient"
    q = osrc.clean_quote(q)
    out = []
    for part in _GAP_RE.split(q):
        folded = _fold(part).strip(_EDGE_PUNCT + "\"'")
        if folded:
            out.append(folded)
    return out


def _find(norm: str, piece: str, at: int = 0) -> int:
    """Where ``piece`` is in ``norm`` from ``at`` on as whole words, or -1."""
    while True:
        i = norm.find(piece, at)
        if i == -1:
            return -1
        before = norm[i - 1] if i else " "
        after = norm[i + len(piece)] if i + len(piece) < len(norm) else " "
        if not (before.isalnum() and piece[0].isalnum()) and not (after.isalnum() and piece[-1].isalnum()):
            return i
        at = i + 1


def _in_text(pieces: list[str], norm: str) -> bool:
    at = 0
    for p in pieces:
        i = _find(norm, p, at)
        if i == -1:
            return False
        at = i + len(p)
    return True


def is_verbatim(quote: str, texts: Iterable[str]) -> bool:
    """Whether ``quote`` is in one of ``texts`` word for word, with the
    folding the claim check locates an excerpt with (case, spacing, curly
    marks, dashes, formatting marks; and a figure in words or digits): the
    pieces between its ellipses and
    bracketed insertions in order, or — a retrieved passage being a cut of
    its section — one run that leaves one text at its end and goes on at
    the start of another."""
    pieces = _pieces(quote)
    if not pieces:
        return True
    norms = [_fold(t) for t in texts if t]
    if any(_in_text(pieces, n) for n in norms):
        return True
    # Pieces an ellipsis joins may come from one passage and then the next.
    if len(pieces) > 1 and len(norms) > 1 and _in_text(pieces, " \n ".join(norms)):
        return True
    if len(pieces) != 1 or len(norms) < 2:
        return False
    words = pieces[0].split()
    for k in range(1, len(words)):
        head, tail = " ".join(words[:k]), " ".join(words[k:])
        for i, a in enumerate(norms):
            hit = a.rfind(head)
            if hit == -1 or _find(a, head, hit) != hit:
                continue
            at_end = len(a) - (hit + len(head)) <= EDGE_CHARS
            for j, b in enumerate(norms):
                if i == j:
                    continue
                first = _find(b, tail)
                if first != -1 and (at_end or first <= EDGE_CHARS):
                    return True
    return False


# ---------------------------------------------------------------------------
# Who a quote is credited to
# ---------------------------------------------------------------------------

_PARAS = r"(?:\([0-9A-Za-z]{1,4}\))*"
# A section of a regulation as an answer writes it: "2 CFR 200.308(c)(1)",
# "2 CFR Part 200", "§ 200.308", "Section 200.308", "FAR 52.215-2", and a
# bare "200.308" (always the Uniform Guidance).
SECTION_RE = re.compile(
    r"\b(?P<title>\d{1,2})\s*C\.?\s?F\.?\s?R\.?\s*(?:(?:parts?|§§?|sections?)\s*)?(?P<num>\d{1,4}(?:\.\d+[a-z]?)?(?:-\d+)?)" + _PARAS
    + r"|§§?\s*(?P<sec>\d{1,4}\.\d+[a-z]?(?:-\d+)?)" + _PARAS
    + r"|\b[Ss]ection\s+(?P<sec2>200\.\d{3})" + _PARAS
    + r"|\b(?P<far>D?FARS?)\s+(?:(?:part|subpart|clause|section|§)\s*)?(?P<farnum>\d{1,3}(?:\.\d+(?:-\d+)?)?)" + _PARAS
    + r"|(?<![\w.$,§])(?P<bare>200\.\d{3})(?!\d)" + _PARAS,
)
# A section of the user's own paper: "§ 5.3 of the subaward".
_OF_OWN_DOC_RE = re.compile(
    r"^\s*(?:of|in)\s+(?:your|the|this|that)\s+(?:\w+\s+){0,2}"
    r"(?:award|agreement|subaward|contract|document|proposal|policy|handbook|manual|solicitation|terms)\b",
    re.I,
)
# A rulebook named without a section; counts only beside a quote.
_RULEBOOKS: list[tuple[str, re.Pattern[str], Optional[str]]] = [
    ("the Uniform Guidance", re.compile(r"\buniform guidance\b", re.I), "kb-2cfr200"),
    ("the NSF PAPPG", re.compile(r"\bPAPPG\b|\bproposal (?:&|and) award policies\b", re.I), "kb-nsf-pappg"),
    ("the NIH Grants Policy Statement", re.compile(r"\bgrants policy statement\b|\bNIH ?GPS\b", re.I), "kb-nih-gps"),
    ("the Common Rule", re.compile(r"\bcommon rule\b", re.I), "kb-common-rule"),
    ("the FAR", re.compile(r"\bfederal acquisition regulation\b|\bthe FAR\b"), "kb-far"),
    ("the DFARS", re.compile(r"\bDFARS\b"), "kb-dod-research"),
    ("the regulation", re.compile(
        r"\bthe (?:regulation|regulations|regulatory text|CFR|code of federal regulations|statute)\b", re.I), None),
]
# "The passage states", "the section reads": the cited text, whatever it is.
_SOURCE_NOUN_RE = re.compile(
    r"\b(?:the|this|that)\s+(?:cited\s+)?(?:passage|section|provision|paragraph|rule|guidance|regulation|text|clause|policy)\b",
    re.I,
)
_OWN_DOC_RE = re.compile(
    r"\b(?:your|the\s+(?:attached|uploaded|selected)|this|that)\s+(?:\w+\s+){0,2}"
    r"(?:award|agreement|subaward|contract|document|proposal|budget|letter|notice|file|attachment|draft|email|"
    r"narrative|justification|report|form|solicitation|RFP|FOA|NOFO)\b"
    r"|\bthe\s+(?:award|agreement|subaward|contract|proposal|draft|letter|notice of award|solicitation|RFP|FOA|NOFO)\b"
    r"|\byou\s+(?:wrote|said|asked|mentioned|quoted|pasted|described)\b|\byour\s+(?:question|message|wording|text|own)\b",
    re.I,
)
# A name, a rewording or suggested wording in quotation marks: nobody's text.
_WRITING = r"(?:writ|say|ask|us|phras|word|respond|reply|tell|put|add|includ|try)(?:e|ing)?"
_NOT_A_QUOTE_RE = re.compile(
    r"\b(?:so-called|called|known\s+as|referred\s+to\s+as|termed|dubbed|nicknamed|labell?ed|titled|entitled|headed|"
    r"means|meaning|i\.e\.|that\s+is|in\s+other\s+words|in\s+short|in\s+plain\s+(?:terms|language|english)|roughly|"
    r"loosely|essentially|paraphras\w+|sample\s+(?:language|wording|text)|something\s+like|for\s+example|"
    r"for\s+instance|e\.g\.|(?:a|an|your|the)\s+(?:\w+\s+){0,3}(?:note|line|entry|sentence|email|request|letter|memo|"
    r"justification|statement)\s+(?:reading|saying|stating|that\s+(?:reads|says|states))|"
    r"(?:language|wording|phrasing)\s+(?:like|such\s+as)|search(?:ing)?\s+for"
    r"|you\s+(?:could|can|might|may|should|would)\s+" + _WRITING
    + r"|(?:consider|suggest\w*|recommend\w*|try)\s+(?:" + _WRITING + r"|language|wording|something)"
    + r")\b[^\"“‘']{0,40}$",
    re.I,
)
# Said anywhere in the sentence, the quotation marks hold a rewording:
# "To paraphrase § 200.403(a): "…"".
_REWORDED_RE = re.compile(
    r"\b(?:paraphras\w+|in\s+other\s+words|in\s+plain\s+(?:terms|language|english)|roughly|loosely\s+speaking|"
    r"put\s+simply|simply\s+put)\b",
    re.I,
)
# "§ 200.308, "Revision of budget and program plans," requires …": a title,
# which has no verb of its own.
_TITLE_BEFORE_RE = re.compile(r"[\s,(–—-]*$")
_TITLE_MAX_WORDS = 10
_SENTENCE_VERB_RE = re.compile(r"\b(?:must|shall|may|should|will|is|are|was|were|has|have|does|do|can|cannot)\b", re.I)
_SENTENCE_START_RE = re.compile(r"[.!?][\"”’)\]*_]*\s+(?=[\"“‘(*_]*[A-Z§])")


def _last(pattern: re.Pattern[str], text: str) -> int:
    hits = [m.end() for m in pattern.finditer(text)]
    return hits[-1] if hits else -1


def _regulation_before(lead: str) -> tuple[int, Optional[re.Match[str]], Optional[tuple[str, Optional[str]]]]:
    """Where the last regulation named in ``lead`` ends (-1 for none), with
    its section match, or its rulebook's name and knowledge base."""
    refs = [m for m in SECTION_RE.finditer(lead) if not _OF_OWN_DOC_RE.match(lead[m.end():])]
    at, ref = (refs[-1].end(), refs[-1]) if refs else (-1, None)
    book: Optional[tuple[str, Optional[str]]] = None
    for name, rx, seed in _RULEBOOKS:
        end = _last(rx, lead)
        if end > at:
            at, ref, book = end, None, (name, seed)
    return at, ref, book


@dataclass
class _Credit:
    regulation: bool = False                 # the sentence credits the quote to a regulation or "the passage"
    other: bool = False                      # … to the user's own paper, or it is a name or suggested wording
    ref: Optional[re.Match[str]] = None
    book: Optional[tuple[str, Optional[str]]] = None


_REF_AFTER_RE = re.compile(r"^[\s.,;:)\]*_]*(?:\(|—|–|-)?\s*(?:(?:see|under|per|in|from|at)\s+)?(?:the\s+)?")


def _credit(answer: str, q: Quote) -> _Credit:
    """Whose words the sentence says ``q`` is, read from the line before it
    (the nearest name wins) and, failing that, a section right after it."""
    if q.block:
        lead = q.lead
    else:
        # The sentence the quote is in, up to the quote.
        lead = answer[answer.rfind("\n", 0, q.start) + 1:q.start]
        starts = [m.end() for m in _SENTENCE_START_RE.finditer(lead)]
        lead = lead[starts[-1]:] if starts else lead
    at, ref, book = _regulation_before(lead)
    noun = _last(_SOURCE_NOUN_RE, lead)
    own = _last(_OWN_DOC_RE, lead)
    renamed = _NOT_A_QUOTE_RE.search(lead)
    if (renamed and renamed.start() >= max(at, noun)) or _REWORDED_RE.search(lead):
        return _Credit(other=True)
    if (
        ref is not None and at >= max(noun, own) and not q.block and _TITLE_BEFORE_RE.fullmatch(lead[at:])
        and _words(q.text) <= _TITLE_MAX_WORDS and not _SENTENCE_VERB_RE.search(q.text)
    ):
        return _Credit(other=True)           # the section's title
    if own > max(at, noun):
        return _Credit(other=True)
    if max(at, noun) >= 0:
        return _Credit(regulation=True, ref=ref, book=book)
    line_end = answer.find("\n", q.end)
    after = answer[q.end:line_end if line_end != -1 else len(answer)]
    lead_in = _REF_AFTER_RE.match(after)
    assert lead_in is not None               # every part of the pattern may be empty
    m = SECTION_RE.match(after, lead_in.end())
    if m and not _OF_OWN_DOC_RE.match(after[m.end():]):
        return _Credit(regulation=True, ref=m)
    return _Credit()


def misquote(answer: str, start: int, end: int, cited: list[str], question: str = "",
             *, other_sources: bool = False, quotes: Optional[list[Quote]] = None,
             lead_from: Optional[int] = None, read: Iterable[str] = ()) -> Optional[str]:
    """The first quote in ``answer[start:end]`` (a cited claim) that is
    credited to the passages it cites and is not in them (``cited``: their
    text) word for word, or None.

    A quote in a cited claim is read as the passage's unless the sentence
    credits it elsewhere; ``other_sources`` says the claim also cites
    something whose text is not at hand (an attached document), and then
    only a quote the sentence credits to the regulation is checked.

    ``lead_from``: where the text this claim's citation closes begins (the
    uncited clauses and sentences before it on its line). A quote there is
    checked when its sentence credits it to the regulation, and against
    every passage the turn read (``read``), since the citation may not be
    meant for it."""
    read = list(read)
    for q in quote_spans(answer) if quotes is None else quotes:
        before = lead_from is not None and lead_from <= q.start and q.end <= start
        if (q.end <= start or q.start >= end) and not before:
            continue
        credit = _credit(answer, q)
        # A blockquote is also how an answer sets off a note or a summary.
        if credit.other or ((other_sources or q.block or before) and not credit.regulation):
            continue
        if before and is_verbatim(q.text, read):
            continue
        if _words(q.text) < (MIN_WORDS_ATTRIBUTED if credit.regulation else MIN_WORDS):
            continue
        if is_verbatim(q.text, [question]) or is_verbatim(q.text, cited):
            continue
        return q.text
    return None


# ---------------------------------------------------------------------------
# A regulation quoted or described with no citation
# ---------------------------------------------------------------------------

# Anything a reader can follow to a source: a snippet number, a source
# line, a link, a file and page. Read with quoted text blanked, where
# square brackets are the quote's own ("[the recipient]").
_CITE_MARK_RE = re.compile(
    r"\[S\d+(?:\s*[,;]\s*S?\d+)*\]|【[^】\n]+】|\]\(\s*https?://[^)\s]+\)|https?://\S+"
    r"|\([^()\n]{0,120}\bp(?:p|g|age)?\.?\s*~?\d+[^()\n]{0,20}\)"
    r"|\[(?!/?ACTION\b)[^\[\]\n]{3,300}\](?!\()",
)
_SAYING = (
    r"states?|stated|says?|said|provides?|requires?|allows?|permits?|prohibits?|defines?|sets?|establish(?:es)?|"
    r"mandates?|specif(?:y|ies)|reads?|limits?|caps?|directs?|calls\s+for|imposes?|bars?|excludes?|"
    r"authorizes?|restricts?|raises?|raised|lowers?|lowered"
)
_SAYS_AFTER_RE = re.compile(
    r"^(?:\s*\([^()\n]{0,60}\))?[\s,]*(?:(?:which|that|also|generally|specifically|only|now|further|expressly|"
    r"explicitly|itself|clearly|still|does\s+not|doesn[’']t|did\s+not|no\s+longer)\s+){0,3}(?:" + _SAYING + r")\b",
    re.I,
)
# A rule stated: with a section number beside it, a statement of what the
# section requires.
_RULE_RE = re.compile(
    r"\b(?:must|shall|required|requires?|requirements?|may\s+not|cannot|prohibit\w*|unallowable|allowable|allowed|"
    r"permitted|prior\s+(?:written\s+)?approval|thresholds?|limit(?:s|ed)?|at\s+least|no\s+more\s+than|up\s+to|"
    r"no\s+later\s+than|within\s+\d+)\b|\b\d+\s+(?:calendar\s+|business\s+)?(?:days|months|years)\b|[$€£]\s?\d|\d\s?%",
    re.I,
)
_POINTER_BEFORE_RE = re.compile(
    r"(?<!\()\b(?:see|refer(?:ring)?\s+to|review(?:ing)?|consult(?:ing)?|check(?:ing)?|read(?:ing)?|look(?:ing)?\s+(?:at|up|in)|"
    r"search(?:ing)?(?:\s+for)?|cit(?:e|ing)|find|about|regarding|concerning|text\s+of|copy\s+of|"
    r"passage\s+(?:for|from|of)|compare(?:d)?\s+(?:to|with)|against)\s+(?:also\s+)?(?:the\s+)?(?:current\s+)?$",
    re.I,
)
_BARE_BEFORE_RE = re.compile(r"(?:\b(?:under|per|by|at|and|or|through|to|see|in)\s+|[(,;]\s*)$", re.I)
_OPEN_QUESTION_RE = re.compile(r"\b(?:whether|if|when|where|in\s+case)\s+(?:or\s+not\s+)?(?:the\s+)?$", re.I)
# The answer already says it has no source for this.
_DISCLAIMED_RE = re.compile(
    r"\b(?:don[’']t|do\s+not|cannot|can[’']t|couldn[’']t|could\s+not|unable\s+to|not\s+able\s+to|wasn[’']t\s+able\s+to|"
    r"didn[’']t|did\s+not)\s+(?:have|find|locate|access|confirm|verify|quote|see|retrieve|return)\b"
    r"|\bno\s+(?:source|passage|snippet|text|citation)\b|\bfrom\s+(?:my\s+)?memory\b|\bgeneral\s+knowledge\b"
    r"|\bwithout\s+a\s+(?:source|citation)\b|\bunsourced\b|\bnot\s+(?:been\s+)?(?:verified|checked|confirmed|sourced)\b"
    r"|\bnot\s+(?:in|from|found\s+in|included\s+in|part\s+of)\s+(?:the|a|any|my|your)\s+(?:\w+\s+){0,3}"
    r"(?:knowledge\s+bases?|sources?|passages?|snippets?|documents?)\b"
    r"|\b(?:verify|confirm|check)\b[^.\n]{0,60}\b(?:eCFR|official|current\s+(?:text|regulation|rule))\b",
    re.I,
)


def _disclaimed(line: str, key: str) -> bool:
    """Whether ``line`` says it has no source for the section ``key``: in a
    sentence that names it, or one that names no section at all ("From
    memory, not from a source: …"). "I don't have the text of § 200.308"
    says nothing of § 200.407 beside it."""
    cuts = [0, *(m.end() for m in _SENTENCE_START_RE.finditer(line)), len(line)]
    for a, b in zip(cuts, cuts[1:]):
        sentence = line[a:b]
        if not _DISCLAIMED_RE.search(sentence):
            continue
        named = {_core(m)[0] for m in SECTION_RE.finditer(sentence)}
        if not named or key in named:
            return True
    return False


@dataclass(frozen=True)
class Unsourced:
    ref: str               # as the answer wrote it ("§ 200.308(c)"), or the rulebook's name
    kind: str              # "quote" | "claim"
    seed_id: Optional[str]  # the built-in knowledge base that holds it


def _core(m: re.Match[str]) -> tuple[str, str]:
    """``(key, seed)`` of a section match: the number a source would carry
    ("200.308"; "2 cfr 200" for a whole part) and what names its rulebook."""
    g = m.groupdict()
    if g.get("title"):
        num = g["num"]
        return (num if "." in num else f"{g['title']} cfr {num}"), f"{g['title']} CFR {num}"
    if g.get("far"):
        return g["farnum"], f"{g['far']} {g['farnum']}"
    num = g.get("sec") or g.get("sec2") or g.get("bare") or ""
    return num, f"§ {num}"


def _in_evidence(key: str, texts: list[str]) -> bool:
    if " cfr " in key:
        title, part = key.split(" cfr ")
        rx = re.compile(rf"\b{title}\s*C\.?\s?F\.?\s?R\.?\s*(?:(?:parts?|§§?|sections?)\s*)?{re.escape(part)}(?!\d)", re.I)
    else:
        rx = re.compile(rf"(?<![\d.]){re.escape(key)}(?!\d)")
    return any(rx.search(t) for t in texts)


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


def unsourced_regulation(answer: str, evidence: Iterable[str] = (), question: str = "") -> list[Unsourced]:
    """The regulation sections ``answer`` quotes or states the rule of in a
    statement no citation covers, each once, in order.

    Covered means: a citation on the statement's own line (its paragraph,
    list item or table row), or — for a section's rule — the section named
    on a cited line of the answer or anywhere in ``evidence`` (the passages,
    documents and tool results the turn read). A quote is covered only by a
    citation on its line or by being in ``evidence`` word for word.
    """
    if not answer or not (SECTION_RE.search(answer) or any(rx.search(answer) for _, rx, _ in _RULEBOOKS)):
        return []
    texts = [t for t in evidence if t]
    quotes = quote_spans(answer)
    masked = _blank(answer, [(q.start, q.end) for q in quotes if not q.block])

    def line_of(pos: int) -> tuple[int, int]:
        a = answer.rfind("\n", 0, pos) + 1
        b = answer.find("\n", pos)
        return a, len(answer) if b == -1 else b

    def cited(a: int, b: int) -> bool:
        return bool(_CITE_MARK_RE.search(masked, a, b))

    cited_lines = [answer[a:b] for a, b in {line_of(m.start()) for m in _CITE_MARK_RE.finditer(masked)}]
    unquoted = _blank(answer, [(q.start, q.end) for q in quotes])
    found: dict[str, Unsourced] = {}
    sourced: list[tuple[int, int]] = []      # quotes found in what the turn read

    def add(key: str, ref: str, kind: str, seed: Optional[str]) -> None:
        had = found.get(key)
        if had is None or (kind == "quote" and had.kind != "quote"):
            found[key] = Unsourced(had.ref if had else ref, kind, seed)

    # Quotes credited to a regulation.
    for q in quotes:
        credit = _credit(answer, q)
        if not credit.regulation or (credit.ref is None and credit.book is None):
            continue
        if _words(q.text) < MIN_WORDS_ATTRIBUTED:
            continue
        a, b = line_of(q.start)
        if q.block:
            # The line that introduces it, the block, and the credit under it.
            lead_at = answer.rfind(q.lead, 0, q.start) if q.lead else -1
            a = lead_at if lead_at != -1 else a
            b = line_of(min(len(answer), q.end + 2))[1]
        if cited(a, b) or _DISCLAIMED_RE.search(answer[a:b]):
            continue
        if is_verbatim(q.text, texts) or (question and is_verbatim(q.text, [question])):
            sourced.append((q.start, q.end))
            continue
        if credit.ref is not None:
            key, named = _core(credit.ref)
            add(key, credit.ref.group(0).strip(), "quote", builtin_kbs.seed_for_reference(named))
        elif credit.book is not None:
            add(credit.book[0], credit.book[0], "quote", credit.book[1])

    # Statements of what a section requires.
    for st in markdown_statements(answer):
        if st.kind != "claim" or st.start is None or st.end is None:
            continue
        a, b = line_of(st.start)
        raw = answer[st.start:st.end]
        if cited(a, b) or raw.rstrip("*_ ").endswith("?"):
            continue
        if any(qa < st.end and qb > st.start for qa, qb in sourced):
            continue
        # Without the quoted text, which is judged above or is someone
        # else's ("your award says …").
        text = unquoted[st.start:st.end]
        rule = bool(_RULE_RE.search(text))
        for m in SECTION_RE.finditer(text):
            if _OF_OWN_DOC_RE.match(text[m.end():]):
                continue
            key, named = _core(m)
            says = bool(_SAYS_AFTER_RE.match(text[m.end():]))
            # A bare "200.423" is a section only where a sentence uses it as one.
            if m.group("bare") and not says and not _BARE_BEFORE_RE.search(text[:m.start()]):
                continue
            before = text[:m.start()]
            pointer = bool(_POINTER_BEFORE_RE.search(before))
            # "Whether § 200.308 requires it depends on …" states no rule.
            if _OPEN_QUESTION_RE.search(before):
                continue
            # A whole part ("2 CFR 200") is named in passing far more often
            # than it is said to state something.
            whole_part = " cfr " in key
            if not (says or (rule and not pointer and not whole_part)):
                continue
            if _in_evidence(key, texts) or _in_evidence(key, cited_lines) or _disclaimed(answer[a:b], key):
                continue
            add(key, m.group(0).strip(), "claim", builtin_kbs.seed_for_reference(named))
    return list(found.values())


def _listed(items: list[str]) -> str:
    if len(items) <= 2:
        return " and ".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def unsourced_regulation_note(answer: str, evidence: Iterable[str] = (), question: str = "",
                              consulted_titles: Iterable[str] = ()) -> str:
    """The note under an answer that quotes or states a regulation without a
    citation: which sections, that the wording was not checked, and the
    built-in knowledge base to ask. "" when there is nothing to note.

    ``consulted_titles``: the knowledge bases this turn already searched;
    one of those is not suggested again.
    """
    found = unsourced_regulation(answer, evidence, question)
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
    consulted = {t.strip().casefold() for t in consulted_titles if t}
    titles: list[str] = []
    searched: list[str] = []
    for u in found:
        title = builtin_kbs.SEED_TITLES.get(u.seed_id or "")
        if not title or title in titles or title in searched:
            continue
        (searched if title.casefold() in consulted else titles).append(title)
    if titles:
        note += (
            " For the exact text with citations, ask again with the built-in knowledge base "
            + _listed([f"**{t}**" for t in titles]) + " attached"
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
