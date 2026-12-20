"""Check a page the model cited against the text actually on that page (#998).

``derive_document_citations`` turns every "p. N" in an attached-document
answer into a citation chip. It only knew that page N existed, and the chip
previewed the first 400 characters of the page, so a made-up claim with a
real page number got a chip that looked exactly like a retrieved source.

This compares the sentence that carries the reference with the cited page:

* **Anchors** — dollar amounts, percentages, other numbers (digits, or
  "one" to "twelve"), month-day dates and quoted phrases — must all appear on
  the page. These are the parts of a claim an RA acts on, and the parts a
  model gets wrong while sounding right ("limited to 3 pages" when the notice
  sets no limit).
* With no anchors, at least 60% of the sentence's content words must appear
  on the page, compared by their first five letters so "required" matches
  "requires" and a paraphrase isn't failed for its grammar. The bar leans
  toward flagging: a false "not found" sends the reader to check the page; a
  false "found" vouches for an invented detail.

The result is ``found`` (with the best-matching passage on the page),
``not_found``, or ``unchecked`` when the sentence carries nothing to compare,
such as "See p. 4." Only ``found`` is shown as an ordinary source.

Deliberately lexical: it catches wrong figures, dates and pages, and claims
with nothing in common with the page. It cannot tell that a sentence using the
page's own words says the opposite of it.
"""

import re
from collections.abc import Callable

from app.services.figure_derivation import derive_figures
from app.services.kb_answer_grounding import _money_values, _percent_values

FOUND = "found"
NOT_FOUND = "not_found"
UNCHECKED = "unchecked"

_MIN_CONTENT_WORDS = 2
_MIN_OVERLAP = 0.6
_STEM = 5
_PREVIEW_CHARS = 240

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_DATE_RE = re.compile(
    r"\b(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?\s+(\d{1,2})\b",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"(?<![\w.,$])(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w%])")
_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
}
# Number words count only as determiners ("one application"), not pronouns
# ("a partner promised one") that would invent a missing numeric anchor.
_NUMBER_WORD_RE = re.compile(r"\b(" + "|".join(_NUMBER_WORDS) + r")\s+(?=[a-z][a-z'-]*\b)", re.IGNORECASE)
_QUOTE_RE = re.compile(r"[\"“”]([^\"“”]{12,200})[\"“”]")
_WORD_RE = re.compile(r"[a-z][a-z'-]{3,}")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])([\"')\]]*)\s+(?=[\"'(\[*_A-Z0-9-])|\n+")
_ABBREVIATION_RE = re.compile(
    r"\b(?:[ap]\.m|e\.g|i\.e|u\.s|no|nos|sec|secs|vs|etc|approx|dr|mr|ms|mrs|st|inc|corp|fig|vol)\."
    r"|\b(?:jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.(?=[ \t]+(?:[1-3]?\d(?:\b|,)(?![ \t]*CFR\b)|(?:19|20)\d{2}\b))",
    re.IGNORECASE,
)
# A lone capital letter before a period and a capitalised word is an initial
# ("Marcus T. Hollowell") or a lettered line ("I. Indirect Costs"), not the
# end of a sentence: split there, and a page label lands inside the name.
_INITIAL_RE = re.compile(r"(?<![\w.])[A-Z]\.(?=\s+[A-Z])")
_STOPWORDS = frozenset("""
    about above after again also although among another because been before
    being below between both cannot could does doing down during each either
    from further have having here into itself just less more most must neither
    only other over page pages same should since some such than that their them
    then there these they this those through under until upon very were what
    when where which while whom whose will with within without would your
    document documents according states stated says said shows listed section
    only whether doesn't isn't aren't don't didn't wasn't every also
""".split())


# Every Unicode hyphen and dash reads as "-". gpt-oss writes "direct‑cost"
# with U+2011 (non-breaking hyphen) where the page has "direct-cost", and a
# quoted phrase with one failed to match its own page (#1005 run 2).
_DASHES = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"})


def _norm(text: str) -> str:
    text = text.lower().replace("’", "'").translate(_DASHES)
    text = re.sub(r"[*_`#>|]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _strip_page_refs(text: str, page_ref_re: re.Pattern) -> str:
    return page_ref_re.sub(" ", text)


def _dates(text: str) -> set[tuple[int, int]]:
    return {(_MONTHS[m.group(1).lower()], int(m.group(2))) for m in _DATE_RE.finditer(text)}


def _numbers(text: str) -> set[str]:
    without_money = re.sub(r"\$\s?[\d,]+(?:\.\d+)?", " ", text)
    without_dates = _DATE_RE.sub(" ", without_money)
    digits = {m.group(1).replace(",", "") for m in _NUMBER_RE.finditer(without_dates)}
    return digits | {_NUMBER_WORDS[m.group(1).lower()] for m in _NUMBER_WORD_RE.finditer(without_dates)}


def _content_stems(text: str) -> set[str]:
    return {
        w[:_STEM] for w in _WORD_RE.findall(_norm(text))
        if w not in _STOPWORDS and w not in _MONTHS
    }


def _quote_present(quote: str, page_n: str) -> bool:
    """Match a quote, allowing bounded in-order omissions for an ellipsis."""
    parts = [part.strip(" \t\r\n.,!?;:") for part in re.split(r"\.{3,}|…", _norm(quote)) if part.strip(" \t\r\n.,!?;:")]
    if not parts:
        return False
    if len(parts) == 1:
        return parts[0] in page_n
    cursor = 0
    for index, part in enumerate(parts):
        found = page_n.find(part, cursor)
        if found < 0:
            return False
        # Ellipses abridge a passage, not an entire document. A large jump or
        # reordered text is not the quotation the answer presented.
        if index and found - cursor > 120:
            return False
        cursor = found + len(part)
    return True


def _missing_figures(claim: str, page: str) -> tuple[int, int]:
    """(money/percent figures in the claim, those missing from the page)."""
    total = missing = 0
    page_money, page_pct = set(_money_values(page)), set(_percent_values(page))
    # A figure the claim worked out from figures the page states ("$50,000 ÷
    # $200,000 = 25%" in #1005 run 4; "52% × $253,000 = $131,560", a budget
    # table's yearly total) is supported by them, not missing from the page.
    derived = {d.label for d in derive_figures(claim, page_money, page_pct)}
    for value, label in _money_values(claim).items():
        total += 1
        missing += value not in page_money and label not in derived
    for value, label in _percent_values(claim).items():
        total += 1
        missing += value not in page_pct and label not in derived
    return total, missing


def _missing_anchors(claim: str, page: str) -> tuple[int, int]:
    """(anchors in the claim, anchors missing from the page)."""
    page_n = _norm(page)
    total, missing = _missing_figures(claim, page)

    page_dates = _dates(page)
    for date in _dates(claim):
        total += 1
        missing += date not in page_dates

    page_numbers = _numbers(page)
    for number in _numbers(claim):
        total += 1
        missing += number not in page_numbers

    for m in _QUOTE_RE.finditer(claim):
        total += 1
        missing += not _quote_present(m.group(1), page_n)
    return total, missing


_INFERENTIAL_CLAIM = re.compile(
    r"\b(?:only|remain(?:s|ing)?|unchanged|does not|did not|no longer|supersede(?:s|d)?|has not|have not|reflects|differs|exceeds|exceeding|over by|higher than|lower than|suggests|not updated|amended from)\b",
    re.IGNORECASE,
)


def _judge(claim: str, page: str, title: str = "", elsewhere: str = "") -> str:
    anchors, missing = _missing_anchors(claim, page)
    if missing:
        # A comparison is not verifiable from this page alone when the page
        # states some of its figures (the other operand may come from the
        # question or another source), or when the figures it lacks are on
        # another page the answer cites (*elsewhere*). That is not proof the
        # passage is absent. A comparison whose figures are on neither is:
        # "$30,000 exceeds the cap" against a page saying $20,000 stays
        # not_found, whatever comparison word it uses.
        # "Some of its figures" counts money and percentages only: a "Year 1"
        # or a date the page shares doesn't make "$30,000" a comparison
        # operand, and only a missing figure can be the other operand.
        figures, figures_missing = _missing_figures(claim, page)
        partial = figures_missing < figures and missing == figures_missing
        # A claim with no figures at all keeps the old answer: a negative
        # claim ("does not mention 'cost sharing'") quotes what is absent.
        if anchors and _INFERENTIAL_CLAIM.search(claim) and (
            not figures
            or partial
            or (elsewhere and not _missing_anchors(claim, page + "\n" + elsewhere)[1])
        ):
            return UNCHECKED
        return NOT_FOUND
    if anchors:
        return FOUND
    # Naming the document ("the proposal draft does not include …") says
    # which page, not what is on it (#1005 run 4).
    # Only when enough remains to judge: "the notice doesn't mention
    # citizenship" still checks "notice" against the notice's page.
    words = _content_stems(claim)
    without_title = words - _content_stems(title.replace("-", " ").replace("_", " "))
    if len(without_title) >= _MIN_CONTENT_WORDS:
        words = without_title
    if len(words) < _MIN_CONTENT_WORDS:
        return UNCHECKED
    page_words = _content_stems(page)
    overlap = len(words & page_words) / len(words)
    if overlap >= _MIN_OVERLAP:
        return FOUND
    # A no-anchor paraphrase/inference cannot be verified lexically. Say so
    # instead of asserting the passage is absent; direct unsupported claims
    # (including an invented required signatory) remain NOT_FOUND.
    return UNCHECKED if _INFERENTIAL_CLAIM.search(claim) else NOT_FOUND


def _mask_dots(text: str, page_ref_re: re.Pattern | None = None) -> str:
    """*text* with the periods of page references and abbreviations blanked.

    Same length, so sentence spans found in it index the original. Without
    this "(p. 3)" splits after "p." and the reference loses its sentence."""
    chars = list(text)
    spans = [m.span() for m in _ABBREVIATION_RE.finditer(text)]
    spans += [m.span() for m in _INITIAL_RE.finditer(text)]
    if page_ref_re is not None:
        spans += [m.span() for m in page_ref_re.finditer(text)]
    for start, end in spans:
        for i in range(start, end):
            if chars[i] == ".":
                chars[i] = " "
    return "".join(chars)


def _sentences(text: str, page_ref_re: re.Pattern | None = None) -> list[tuple[int, int]]:
    masked = _mask_dots(text, page_ref_re)
    spans, start = [], 0
    for m in _SENTENCE_END_RE.finditer(masked):
        # Include closing quotation/bracket characters in the preceding claim,
        # not the space after them: dropping them makes a complete quoted
        # phrase look unterminated.
        spans.append((start, m.start() + len(m.group(1) or "")))
        start = m.end()
    spans.append((start, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def _has_substance(text: str) -> bool:
    """Whether *text* carries something to check: an anchor or two content words."""
    anchors, _missing = _missing_anchors(text, "")
    return anchors > 0 or len(_content_stems(text)) >= _MIN_CONTENT_WORDS


_ANAPHORIC_CLAIM = re.compile(
    r"\b(?:(?:this|that|these|those)\s+(?:date|deadline|amount|rate|figure|total)|both\s+(?:items|facts|values)|these\s+(?:items|facts|values))\b",
    re.IGNORECASE,
)
_ATTRIBUTION_ONLY_CLAIM = re.compile(
    r"^[\s*_`]*(?:(?:the\s+)?(?:original\s+)?sponsor\s+notice[\s*_`.,;\[\]]*"
    r"|based on (?:the )?final page \(.*"
    r"|(?:\d+\.\s*)?identify the (?:limit|proposed amount)[\s*_`.,;\[\]]*)$",
    re.IGNORECASE,
)


def _claim_for_ref(answer: str, ref: tuple[int, int], page_ref_re: re.Pattern) -> str:
    """The part of the answer a page reference at *ref* (start, end) supports.

    Normally the clause leading up to it, back to the previous reference in the
    same sentence. In "the $200,000 draft (proposal, p. 2) exceeds the $180,000
    cap (notice, p. 3)" each page is checked against its own figure, not both.
    A reference that opens its clause ("Per p. 3, the cap is …") takes the
    text after it; one with neither takes the whole sentence; a reference
    standing alone ("… is $180,000. (p. 3)") takes the sentence before.
    """
    spans = _sentences(answer, page_ref_re)
    for i, (start, end) in enumerate(spans):
        if not start <= ref[0] < end:
            continue
        sentence = answer[start:end]
        refs = [(m.start() + start, m.end() + start) for m in page_ref_re.finditer(sentence)]
        before_end = max((e for s_, e in refs if e <= ref[0]), default=start)
        after_start = min((s_ for s_, e in refs if s_ >= ref[1]), default=end)
        before = _without_file_names(_strip_page_refs(answer[before_end:ref[0]], page_ref_re))
        after = _without_file_names(_strip_page_refs(answer[ref[1]:after_start], page_ref_re))
        # In "proposal lists Nov 12 …, which matches the notice's Oct 1
        # deadline", the comparison belongs to the notice, not the proposal.
        # Judge each cited page on the fact before that comparative clause.
        before = re.split(r"\s*,?\s*\bwhich\s+matches\b", before, maxsplit=1, flags=re.IGNORECASE)[0]
        after = re.split(r"\s*,?\s*\bwhich\s+matches\b", after, maxsplit=1, flags=re.IGNORECASE)[0]
        # A figure, date or quote is what a page has to support, wherever it
        # sits; "The proposal draft (file, p. 1) lists … Nov 12" puts it after.
        for candidate in (before, after):
            if _missing_anchors(candidate, "")[0]:
                return candidate
        if i + 1 < len(spans) and re.search(r"\baccording to\b[^:]*:\s*$", sentence, re.IGNORECASE):
            next_start, next_end = spans[i + 1]
            following = _without_file_names(_strip_page_refs(answer[next_start:next_end], page_ref_re))
            if _missing_anchors(following, "")[0]:
                return following
        # "This date" and similar references inherit the nearest preceding
        # substantive claim only when this sentence has no anchor of its own.
        if i > 0 and _ANAPHORIC_CLAIM.search(sentence):
            prev_start, prev_end = spans[i - 1]
            previous = _without_file_names(_strip_page_refs(answer[prev_start:prev_end], page_ref_re))
            if _has_substance(previous):
                return previous
        for candidate in (before, after):
            if _ATTRIBUTION_ONLY_CLAIM.match(candidate.strip()) and not _missing_anchors(candidate, "")[0]:
                continue
            if _has_substance(candidate):
                return candidate
        claim = _without_file_names(_strip_page_refs(sentence, page_ref_re))
        claim = re.split(r"\s*,?\s*\bwhich\s+matches\b", claim, maxsplit=1, flags=re.IGNORECASE)[0]
        if _ATTRIBUTION_ONLY_CLAIM.match(claim.strip()) and not _missing_anchors(claim, "")[0]:
            claim = ""
        if not _has_substance(claim):
            # Source-only lines inherit the preceding claim. Metadata-first
            # Document lines instead introduce the quotation on the next line.
            previous = ""
            if i > 0:
                prev_start, prev_end = spans[i - 1]
                previous = _without_file_names(_strip_page_refs(answer[prev_start:prev_end], page_ref_re))
            following = ""
            if i + 1 < len(spans):
                next_start = spans[i + 1][0]
                # A numbered heading, a "Source: file, p. N" label, and the
                # quoted statement are separate sentence spans. Include the
                # label and the statement it introduces, not just the label.
                following_end = spans[min(i + 2, len(spans) - 1)][1]
                following = _without_file_names(_strip_page_refs(answer[next_start:following_end], page_ref_re))
            introduces_following = (
                re.search(r"\bdocument\s*:", sentence, re.IGNORECASE)
                or re.search(r"\baccording to\b[^:]*:\s*$", sentence, re.IGNORECASE)
                or re.search(r"\bidentify the (?:limit|proposed amount)\b", sentence, re.IGNORECASE)
                or re.search(r"\bidentify the (?:limit|proposed amount)\b", previous, re.IGNORECASE)
            )
            candidates = (following, previous) if introduces_following else (previous, following)
            for candidate in candidates:
                if _has_substance(candidate):
                    return candidate
        return claim
    return ""


_FILE_NAME = re.compile(r"[\w.\u2010-\u2015\u2026-]+\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|html?|md)\b", re.IGNORECASE)
_MARKDOWN_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\n]+)\)")
_ATTRIBUTION_LABEL = re.compile(r"\b(?:current\s+status|source|document|status)\s*:\s*", re.IGNORECASE)


def _without_file_names(text: str) -> str:
    """Remove attribution chrome, not the claim it introduces.

    Markdown destinations and labels such as Source:/Document: identify a
    source but are not evidence on its page. The visible filename is removed
    separately below.
    """
    text = _MARKDOWN_LINK.sub(lambda match: match.group(1), text)
    text = _ATTRIBUTION_LABEL.sub(" ", text)
    return _FILE_NAME.sub(" ", text)


def _ref_page(match: re.Match) -> int | None:
    try:
        return int(match.group(1))
    except (IndexError, ValueError):
        return None


def _best_passage(claims: list[str], page: str) -> str:
    """The sentence on the page that shares the most with the claims."""
    want_stems = set().union(*(_content_stems(c) for c in claims)) if claims else set()
    want_money = set().union(*(set(_money_values(c)) for c in claims)) if claims else set()
    want_numbers = set().union(*(_numbers(c) for c in claims)) if claims else set()
    want_dates = set().union(*(_dates(c) for c in claims)) if claims else set()

    best, best_score = "", -1.0
    for start, end in _sentences(page):
        sentence = " ".join(page[start:end].split())
        if not sentence:
            continue
        score = (
            3 * len(want_money & set(_money_values(sentence)))
            + 3 * len(want_numbers & _numbers(sentence))
            + 3 * len(want_dates & _dates(sentence))
            + len(want_stems & _content_stems(sentence))
        )
        if score > best_score:
            best, best_score = sentence, score
    return best[:_PREVIEW_CHARS]


def evidence_preview(page: str, passage: str | None, *, include_context: bool = True, limit: int = 800) -> str:
    """The supporting passage and the evidence after it, starting at the passage.

    The viewer anchors on the preview's opening words (citationAnchor), so the
    preview starts where the passage does, never at the page top. Only when
    no passage is found on the page is the page itself shown, from its top.
    Without *include_context* (an interpolated page), only the passage is.
    """
    normalized = " ".join(page.split())
    anchor = " ".join((passage or "").split())
    start = normalized.find(anchor) if anchor else -1
    if start < 0:
        return normalized[:limit] + (" …" if len(normalized) > limit else "")
    if not include_context:
        return anchor
    end = start + max(limit, len(anchor))
    return normalized[start:end] + (" …" if end < len(normalized) else "")


def sheet_claim_for_ref(answer: str, ref: tuple[int, int], page_ref_re: re.Pattern) -> str:
    """Resolve a worksheet heading/reference to its nearby substantive rows."""
    claim = _claim_for_ref(answer, ref, page_ref_re)
    if _missing_anchors(claim, "")[0]:
        return claim
    spans = _sentences(answer, page_ref_re)
    for i, (start, end) in enumerate(spans):
        if not start <= ref[0] < end:
            continue
        # A sheet heading can introduce a short list. Look only a few rows,
        # never indiscriminately through the rest of the answer.
        for next_start, next_end in spans[i + 1:i + 7]:
            candidate = _without_file_names(_strip_page_refs(answer[next_start:next_end], page_ref_re))
            if _missing_anchors(candidate, "")[0]:
                return candidate
        for prev_start, prev_end in spans[max(0, i - 3):i][::-1]:
            candidate = _without_file_names(_strip_page_refs(answer[prev_start:prev_end], page_ref_re))
            if _missing_anchors(candidate, "")[0]:
                return candidate
        return claim
    return claim


def ground_citation(
    answer: str,
    refs: list[tuple[int, int]],
    page_text: str,
    page_ref_re: re.Pattern,
    joint_text: str = "",
    title: str = "",
    claim_resolver: Callable[[str, tuple[int, int], re.Pattern], str] = _claim_for_ref,
    cited_text: str = "",
) -> tuple[str, str | None]:
    """Whether the page references at *refs* (start, end) are supported by *page_text*.

    Returns ``(status, passage)``. ``passage`` is the best-matching sentence on
    the page when the status is ``found``, else None. One supported claim is
    enough; otherwise any unsupported one makes the citation ``not_found``.

    *joint_text* is the text of pages cited right alongside this one ("$50,000
    on $200,000 = 25% (proposal, p. 2) (notice, p. 3)"): the claim is judged
    against them together, as long as this page itself supplies part of it.

    *cited_text* is the text of every other page the answer cites. A
    comparison whose missing figures are all stated there is ``unchecked``
    rather than ``not_found``; it never makes a claim ``found``.
    """
    claims = [c for c in (claim_resolver(answer, r, page_ref_re) for r in refs) if c]
    # A figure the answer calculated from this page's figures, anywhere in the
    # answer ("$253,000" summed in one sentence, divided into in the next), is
    # as good as stated on the page for judging. The preview stays page text.
    calculated = derive_figures(answer, set(_money_values(page_text)), set(_percent_values(page_text)))
    judged_text = page_text + "".join(f"\n{d.formula}" for d in calculated)
    elsewhere = "\n".join(t for t in (joint_text, cited_text) if t)
    verdicts = []
    for claim in claims:
        verdict = _judge(claim, judged_text, title, elsewhere)
        if verdict != FOUND and joint_text and _contributes(claim, page_text):
            verdict = _judge(claim, judged_text + "\n" + joint_text, title, elsewhere)
        verdicts.append(verdict)
    if FOUND in verdicts:
        supported = [c for c, v in zip(claims, verdicts) if v == FOUND]
        return FOUND, _best_passage(supported, page_text) or None
    if NOT_FOUND in verdicts:
        return NOT_FOUND, None
    return UNCHECKED, None


def page_holding_claim(
    answer: str, ref: tuple[int, int], ref_re: re.Pattern, pages: list[tuple[int, str]],
) -> int | None:
    """The one page of *pages* (``[(page, text)]``) that supports the claim the
    reference at *ref* (start, end) closes, or None when none or several do.

    A retrieved chunk that crosses a page break is labelled before the answer
    exists, by the page that best matches the question; the claim the answer
    then cites it for can sit on the other page (#1058).
    """
    claim = _claim_for_ref(answer, ref, ref_re)
    if not claim:
        return None
    found = [page for page, text in pages if _judge(claim, text) == FOUND]
    return found[0] if len(found) == 1 else None


def _contributes(claim: str, page: str) -> bool:
    """Whether *page* states at least one of the claim's anchors."""
    total, missing = _missing_anchors(claim, page)
    return total > missing


def ground_page_citation(
    answer: str, page: int, page_text: str, page_ref_re: re.Pattern,
) -> tuple[str, str | None]:
    """``ground_citation`` for every reference to *page* in *answer*."""
    refs = [m.span() for m in page_ref_re.finditer(answer) if _ref_page(m) == page]
    return ground_citation(answer, refs, page_text, page_ref_re)


# gpt-oss writes citations in its own syntax: 【p. 1】, 【sponsor-notice.pdf†p. 2】,
# 【Source: budget.pdf】, and search-result anchors like 【3†L4-L10】 (#1011).
# The chat shows them as raw text, and the file name inside them is how a
# multi-document answer says whose page it means.
_FULLWIDTH_CITATION = re.compile(r"\s*【([^】]{1,200})】")
_RESULT_ANCHOR = re.compile(r"^\d+†L\d+(?:-L\d+)?$")


def normalize_citation_markup(text: str) -> str:
    """Rewrite 【…】 citations as the app's own "(…)" / "[Source: …]" text."""
    if not text or "【" not in text:
        return text

    def repl(m: re.Match) -> str:
        inner = m.group(1).strip()
        if _RESULT_ANCHOR.match(inner):
            return ""
        inner = re.sub(r"\s*†\s*", ", ", inner)
        if inner.lower().startswith("source:"):
            return f" [{inner}]"
        return f" ({inner})"

    return _FULLWIDTH_CITATION.sub(repl, text)
