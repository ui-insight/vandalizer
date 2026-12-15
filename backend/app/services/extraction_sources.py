"""Per-field source tracking for extractions.

The extraction engine asks the LLM for a verbatim supporting passage per
field (stored under ``SOURCE_KEY`` on each entity dict). This module then
verifies each passage against the document text it was extracted from and
resolves the page it appears on via the document's ``text_markers``
(see ``SmartDocument.text_markers`` / ``document_readers.extract_text_with_markers``).

A passage that cannot be located in the document — even after unicode
normalization — is marked ``verified: False``, which the frontend surfaces
as "no source found": both a traceability gap and a hallucination signal.

``verified`` answers only "does this passage exist in the document?". It says
nothing about whether the passage supports the value shown beside it: a model
that hallucinates an award amount and returns any real sentence from the
budget section earns a located quote. ``value_supported`` answers the second,
load-bearing question — is the extracted value actually present in the
passage — and is recorded separately so the two claims never get conflated.

``support`` collapses the pair into the one state a reader needs, so every
surface (the extraction panel, chat, exports) renders the same judgement
instead of each deciding for itself. It exists because the badge used to key
off ``verified`` alone, which certified the weaker proposition: a fabricated
award amount carrying any real sentence from the budget section earned the
same "traced to p. 12" chip as a correct one — provenance theatre, and the
exact failure mode a research administrator has already been burned by
elsewhere.

Pure string/offset logic only; no DB or LLM access, safe to import anywhere.
That purity is why the number/date parsing below is duplicated here in
miniature rather than imported from ``extraction_validation_service``, which
pulls in the engine, Beanie documents, and system config.
"""

import re
from datetime import date, datetime
from typing import Optional

from app.services.page_locator import with_marker_provenance

# Reserved sidecar key on entity dicts: {field_name: source dict}. Every
# consumer that iterates entity items must skip it (normalize_results,
# draft hints, consensus votes, chunk merges).
SOURCE_KEY = "_field_sources"

# The four states a reader can be in about one extracted value. Derived from
# (verified, value_supported) so no consumer has to re-derive it — and so a
# consumer that only knows about ``verified`` cannot quietly re-certify the
# weaker claim.
#
#   supported          the value itself appears in a passage located in the
#                      document. The only state that earns a plain page badge.
#   quote_unsupported  the passage is real, the value is not in it. The
#                      hallucination signal: a located quote that does not say
#                      what the value claims.
#   unassessed         the passage is real, but the value is not the kind of
#                      thing that can be found in it — an enum answer that maps
#                      the prose rather than quoting it, a non-scalar, a quote
#                      too long to scan. Traceable, not confirmable.
#   unverified         the passage could not be located at all (or none was
#                      returned). Nothing here is traced.
SUPPORT_SUPPORTED = "supported"
SUPPORT_QUOTE_UNSUPPORTED = "quote_unsupported"
SUPPORT_UNASSESSED = "unassessed"
SUPPORT_UNVERIFIED = "unverified"


def support_state(verified: object, value_supported: object) -> str:
    """Collapse ``(verified, value_supported)`` into one reader-facing state."""
    if not verified:
        return SUPPORT_UNVERIFIED
    if value_supported is True:
        return SUPPORT_SUPPORTED
    if value_supported is False:
        return SUPPORT_QUOTE_UNSUPPORTED
    return SUPPORT_UNASSESSED


def support_state_of(src: object) -> str:
    """``support`` for a stored sidecar entry, deriving it when absent.

    Results written before ``support`` existed carry only ``verified`` and
    (sometimes) ``value_supported``. A sidecar with no ``value_supported`` key
    at all was never measured, so it reads as ``unassessed`` rather than being
    promoted to ``supported`` — an unmeasured value must not inherit the
    strongest badge by default.
    """
    if not isinstance(src, dict):
        return SUPPORT_UNVERIFIED
    stored = src.get("support")
    if isinstance(stored, str) and stored:
        return stored
    return support_state(src.get("verified"), src.get("value_supported"))

# 1:1-or-expanding character folds applied to both document text and quotes
# before matching. LLM output routinely differs from PDF text layers by
# smart quotes, dash variants, NBSP, and ligatures.
_CHAR_MAP = {
    # curly quotes -> straight
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"',
    # hyphen/dash variants -> "-"
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
    "\u2014": "-", "\u2015": "-", "\u2212": "-",
    # NBSP / figure / thin / narrow no-break space -> " "
    "\u00a0": " ", "\u2007": " ", "\u2009": " ", "\u202f": " ",
    # ligatures
    "\ufb01": "fi", "\ufb02": "fl",
}

# Zero-width / joining characters dropped entirely: soft hyphen, BOM,
# zero-width space / non-joiner / joiner.
_DROP_CHARS = {"\u00ad", "\ufeff", "\u200b", "\u200c", "\u200d"}


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Lowercase + fold + whitespace-collapse *text*.

    Returns ``(normalized, index_map)`` where ``index_map[i]`` is the offset
    in the original text of the character that produced ``normalized[i]``,
    so matches in normalized space can be projected back to real offsets.
    """
    out: list[str] = []
    index_map: list[int] = []
    last_was_space = True  # trims leading whitespace
    for i, ch in enumerate(text):
        if ch in _DROP_CHARS:
            continue
        folded = _CHAR_MAP.get(ch, ch)
        for c in folded:
            if c.isspace():
                if last_was_space:
                    continue
                out.append(" ")
                index_map.append(i)
                last_was_space = True
            else:
                out.append(c.lower())
                index_map.append(i)
                last_was_space = False
    if out and out[-1] == " ":
        out.pop()
        index_map.pop()
    return "".join(out), index_map


def find_quote_offset(doc_text: str, quote: str,
                      normalized: tuple[str, list[int]] | None = None) -> Optional[int]:
    """Locate *quote* in *doc_text*, returning the original char offset.

    Tries an exact match first, then a normalized match. Pass a pre-built
    ``normalize_with_map(doc_text)`` result via *normalized* to amortize the
    normalization cost across many quotes in the same document.
    """
    if not doc_text or not quote:
        return None
    idx = doc_text.find(quote)
    if idx != -1:
        return idx

    norm_doc, index_map = normalized if normalized is not None else normalize_with_map(doc_text)
    norm_quote, _ = normalize_with_map(quote)
    if not norm_quote:
        return None
    nidx = norm_doc.find(norm_quote)
    if nidx != -1:
        return index_map[nidx]

    # Composite field/value lists can legitimately cite ordered, non-contiguous
    # evidence. For example Equipment: $0 follows the direct/indirect/total
    # request lines, so it is not adjacent to the other cost categories.
    # Never apply this fallback to table-shaped quotes: their labels and values
    # have positional meaning, and matching unrelated fragments can invent a
    # period or other fact that no single table row states.
    if "|" in quote or re.search(r"</?\s*(?:table|tr|td|th)\b", quote, re.IGNORECASE):
        return None
    # Split into complete label/value fragments rather than matching arbitrary
    # words. Every word of the model quote must belong to one of these pairs.
    labels = list(re.finditer(
        r"(?:(?<=^)|(?<=\s))[A-Za-z][A-Za-z0-9 _&/'-]{0,60}:",
        quote,
        re.MULTILINE,
    ))
    if len(labels) < 2 or labels[0].start() != 0:
        return None
    parts = [
        quote[match.start():(labels[index + 1].start() if index + 1 < len(labels) else len(quote))].strip()
        for index, match in enumerate(labels)
    ]
    if any(not part.partition(":")[2].strip() for part in parts):
        return None
    # Accept small gaps only, never reordered evidence or a fabricated collage.
    # Search positions stay in normalized space (that is what norm_doc.find
    # takes); only the returned offset and the gap check use original offsets.
    first_offset: Optional[int] = None
    search_from = 0
    previous_end: Optional[int] = None  # original offset just past the last fragment
    for line in parts:
        norm_line, _ = normalize_with_map(line)
        if not norm_line:
            return None
        line_start = norm_doc.find(norm_line, search_from)
        if line_start < 0:
            return None
        line_end = line_start + len(norm_line)
        original_start = index_map[line_start]
        if previous_end is not None and original_start - previous_end > 500:
            return None
        if first_offset is None:
            first_offset = original_start
        previous_end = index_map[line_end - 1] + 1
        search_from = line_end
    return first_offset


def page_marker_for_offset(offset: int, markers: list[dict]) -> Optional[dict]:
    """The most recent ``kind: "page"`` marker at or before *offset*.

    Returns the marker rather than just its number so callers can see where the
    boundary came from — OCR'd documents carry ``approximate: True`` because
    their page positions are interpolated, not measured (see #603).
    """
    found: Optional[dict] = None
    for m in markers or []:
        if m.get("char_offset", 0) > offset:
            break
        if m.get("kind") == "page" and isinstance(m.get("value"), int):
            found = m
    return found


def page_for_offset(offset: int, markers: list[dict]) -> Optional[int]:
    """Page number of the most recent ``kind: "page"`` marker at or before *offset*."""
    marker = page_marker_for_offset(offset, markers)
    return marker.get("value") if marker else None


def _doc_for_offset(offset: int, doc_spans: list[dict]) -> Optional[dict]:
    for span in doc_spans or []:
        if span.get("start", 0) <= offset < span.get("end", 0):
            return span
    return None


# ---------------------------------------------------------------------------
# Value support: is the extracted value actually present in its quote?
# ---------------------------------------------------------------------------

# Kept in sync with extraction_validation_service._NOT_FOUND_VARIANTS. A
# sentinel has no value to support, so it is never counted either way.
_NOT_FOUND_VARIANTS = frozenset({
    "", "n/a", "na", "n.a.", "not found", "not available",
    "not applicable", "none", "null", "nil", "unknown", "-", "--", "---",
    "nan", "no data", "no value", "not provided", "not specified",
    "not present", "not stated", "not mentioned", "not given",
    "no information", "no entry", "missing", "empty", "blank",
})

_CURRENCY_CHARS = "$€£¥"
# Comma groups only in thousands position: `[\d,]*` swallowed "1,2,3" as one
# token, which then parsed as 123 and "supported" a value of 123 with a quote
# listing sections 1, 2 and 3.
_NUMBER_IN_TEXT_RE = re.compile(
    r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?"
)

# A quote is a passage, not a document. Past this the value question is not
# worth asking, and asking it is not free: the date scan below backtracks
# quadratically on long space-free text (OCR that lost its spaces, or a
# degenerate model response), and the quote is model-controlled.
_MAX_QUOTE_CHARS = 4000

_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
_DATE_IN_TEXT_RE = re.compile(
    r"\d{4}-\d{1,2}-\d{1,2}"
    r"|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
    rf"|(?:{_MONTHS})[a-z]*\.?\s+\d{{1,2}},?\s+\d{{4}}"
    rf"|\d{{1,2}}\s+(?:{_MONTHS})[a-z]*\.?,?\s+\d{{4}}",
    re.IGNORECASE,
)
_DATE_FORMATS = (
    "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%m-%d-%y",
    "%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y",
    "%d %B %Y", "%d %b %Y", "%d %B, %Y", "%d %b, %Y",
)


def _is_not_found(value: object) -> bool:
    if value is None:
        return True
    return str(value).strip().lower() in _NOT_FOUND_VARIANTS


def _as_number(text: str) -> Optional[float]:
    """Parse a whole string as a number, tolerating currency/percent/commas."""
    cleaned = text.strip()
    for ch in _CURRENCY_CHARS:
        cleaned = cleaned.replace(ch, "")
    cleaned = cleaned.replace(",", "").replace(" ", "")
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _number_with_pct(text: str) -> Optional[tuple[float, bool]]:
    """Parse a whole string as (number, is_percent).

    A percentage is not the same quantity as the bare number: "$50" must not
    be certified by a quote that says "50% of MTDC", so the unit travels with
    the value instead of being stripped away.
    """
    s = text.strip()
    pct = s.endswith("%")
    if pct:
        s = s[:-1]
    n = _as_number(s)
    return None if n is None else (n, pct)


def _numbers_in(text: str) -> set[tuple[float, bool]]:
    out: set[tuple[float, bool]] = set()
    for m in _NUMBER_IN_TEXT_RE.finditer(text):
        n = _as_number(m.group())
        if n is not None:
            out.add((n, text[m.end():m.end() + 1] == "%"))
    return out


def _match_boundaries_ok(quote: str, start: int, end: int, *, numeric: bool) -> bool:
    """Is the match at ``[start, end)`` a whole value rather than a fragment?

    Without this the literal check is a bare substring test, so a quote saying
    5000000 "supports" a value of 500000, $500,000.99 supports $500,000, and
    "John Smithson" supports "John Smith" — over-claiming in exactly the
    direction the value check exists to catch.
    """
    before = quote[start - 1] if start > 0 else ""
    after = quote[end] if end < len(quote) else ""
    if numeric:
        # A digit or a group/decimal separator on either side means the match
        # is a slice of a longer number. A trailing "." or "," only counts as
        # part of the number when a digit follows it, so ordinary sentence
        # punctuation still ends a value cleanly.
        if before.isdigit() or before in ".,":
            return False
        if after.isdigit():
            return False
        if after in ".," and end + 1 < len(quote) and quote[end + 1].isdigit():
            return False
        return True
    return not (before.isalnum() or after.isalnum())


def _literal_match(norm_value: str, norm_quote: str, *, numeric: bool) -> bool:
    """Whether *norm_value* occurs in *norm_quote* as a whole value.

    Scans every occurrence: the first may be a fragment ("500,000" inside
    "1,500,000") while a later one is genuine.
    """
    idx = norm_quote.find(norm_value)
    while idx != -1:
        if _match_boundaries_ok(norm_quote, idx, idx + len(norm_value), numeric=numeric):
            return True
        idx = norm_quote.find(norm_value, idx + 1)
    return False


def _as_date(text: str) -> Optional[date]:
    s = text.strip().rstrip(".,").replace(".", "")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _dates_in(text: str) -> set[date]:
    out: set[date] = set()
    for m in _DATE_IN_TEXT_RE.finditer(text):
        d = _as_date(m.group())
        if d is not None:
            out.add(d)
    return out


def same_value(a: object, b: object) -> bool:
    """Whether two extracted values are the same value.

    Formatting-tolerant in the same directions as the quote matcher: unicode
    folding, then numeric and date equivalence. Used to decide whether a
    quote captured for one pass's value may be carried onto another's.
    """
    a_nf, b_nf = _is_not_found(a), _is_not_found(b)
    if a_nf or b_nf:
        return a_nf and b_nf

    a_str, b_str = str(a).strip(), str(b).strip()
    norm_a, _ = normalize_with_map(a_str)
    norm_b, _ = normalize_with_map(b_str)
    if norm_a == norm_b:
        return True

    num_a, num_b = _number_with_pct(a_str), _number_with_pct(b_str)
    if num_a is not None and num_b is not None:
        return num_a == num_b

    date_a, date_b = _as_date(a_str), _as_date(b_str)
    if date_a is not None and date_b is not None:
        return date_a == date_b

    return False


_LABEL_WORD = re.compile(r"[a-z][a-z0-9&/'-]{2,}")
_LABEL_STOPWORDS = frozenset({"the", "and", "for", "present", "considerations", "field", "status"})


_YES_NO_FORMS = {"yes": ("yes", "true"), "true": ("yes", "true"), "no": ("no", "false"), "false": ("no", "false")}
# The value must end its clause: the quote ends, punctuation follows, or the
# next label of a flattened form does ("human subjects: no vertebrate animals:
# yes"). "Human Subjects: No IRB determination has been made" is a sentence
# that starts with "No", not the value "No".
_VALUE_END = (
    r"(?=\s*(?:$|[,;)\]|]|\.(?!\s*\d)|(?:[a-z0-9&/'-]+\s+){0,4}[a-z0-9&/'-]+\s*:))"
)


def _labelled_yes_no(norm_value: str, norm_quote: str, field: Optional[str]) -> bool:
    """Whether *norm_quote* states *norm_value* as the value of a label.

    "Human Subjects: No" supports "No"; "IRB Protocol No. 2024-118" does not,
    and neither does a "No" under another field's label or "Human Subjects: No
    IRB determination has been made". "Yes" and "True" are one value, as are
    "No" and "False". With *field* given, the label must contain every word of
    the field's name (bar stopwords such as "present").
    """
    field_words = (
        {word for word in _LABEL_WORD.findall(normalize_with_map(field)[0]) if word not in _LABEL_STOPWORDS}
        if field else set()
    )
    forms = "|".join(re.escape(form) for form in _YES_NO_FORMS.get(norm_value, (norm_value,)))
    pattern = re.compile(
        rf"([a-z][a-z0-9 &/'-]{{0,80}}?)\s*[:\-–—]\s*(?:{forms})(?![a-z0-9]){_VALUE_END}"
    )
    for match in pattern.finditer(norm_quote):
        label_words = set(_LABEL_WORD.findall(match.group(1)))
        # Every word of the field's name must be in the label: one shared word
        # let "Animal Subjects: Yes" answer "Human Subjects Present".
        if not field or (field_words and field_words <= label_words) or (not field_words and label_words):
            return True
    return False


def value_supported_by_quote(
    value: object, quote: Optional[str], *, enum_field: bool = False, field: Optional[str] = None,
) -> tuple[Optional[bool], str]:
    """Is *value* actually supported by *quote*?

    Returns ``(supported, method)``. ``supported`` is None when the question
    does not apply — there is no quote, the value is a "not found" sentinel,
    or the field is an enum whose allowed values are a mapping of the prose
    rather than a span of it. ``method`` records how the answer was reached so
    the distribution can be measured before any of this drives a badge.

    Deliberately strict: only literal, numeric, and date equivalence count,
    and a literal match must sit on value boundaries — a digit or separator
    beside a number, or an alphanumeric beside a name, means the match is a
    fragment of something else and does not count.
    A multi-part value assembled from a sentence ("Jane Smith, Chemistry")
    reads as unsupported. That is the conservative direction for a field that
    is recorded but not yet surfaced — if measurement shows it dominates, a
    partial-coverage rule can be added with evidence behind it.

    Three known weaknesses to read the measured distribution against. Very
    short values ("1", "A") match almost any passage by coincidence, so their
    ``True`` carries little evidence. A value that is a judgment about the
    passage rather than a span of it ("Yes" for "cost sharing is required")
    reads as unsupported unless the field declares ``enum_values``. And the
    check asks only whether the value appears *somewhere* in the passage, not
    whether the passage assigns it to this field: a "Direct Costs" value is
    supported by a quote that labels that same figure as indirect, and a year
    (2024) by a dollar amount ($2,024). Reading a ``True`` as "the quote says
    this field is this value" therefore over-reads it.
    """
    if not quote or not quote.strip():
        return None, "no_quote"
    if len(quote) > _MAX_QUOTE_CHARS:
        return None, "quote_too_long"
    if _is_not_found(value):
        return None, "empty_value"
    if enum_field:
        return None, "enum_field"
    if not isinstance(value, (str, int, float)):
        # Lists/dicts have no verbatim form to look for. Counting them
        # unsupported would load the measurement with a class that carries no
        # hallucination signal.
        return None, "non_scalar_value"

    value_str = str(value).strip()
    norm_value, _ = normalize_with_map(value_str)
    norm_quote, _ = normalize_with_map(quote)
    if not norm_value:
        return None, "empty_value"

    if isinstance(value, bool) or norm_value in {"true", "yes", "false", "no"}:
        # A labelled value comes first: "Human Subjects: No" supports "No"
        # whatever attachment wording is or isn't nearby. A bare "No"
        # elsewhere in the quote ("Protocol No. 2024-118") is not a value.
        # A bool is checked the same way: True with "Human Subjects: Yes".
        if _labelled_yes_no(norm_value, norm_quote, field):
            return True, "literal"
        opposite = "no" if norm_value in {"true", "yes"} else "yes"
        if _labelled_yes_no(opposite, norm_quote, field):
            # The label states the other answer: "Human Subjects: No" for True.
            return False, "literal"
        affirmative_value = value if isinstance(value, bool) else norm_value in {"true", "yes"}
        negated = re.search(
            r"\b(?:not yet attached|not attached|not yet received|not received|missing|absent|not stated|not provided)\b",
            norm_quote,
        )
        if negated:
            return (not affirmative_value), "negated_literal"
        affirmative = re.search(r"\b(?:attached|present|received|included|provided)\b", norm_quote)
        if affirmative:
            return affirmative_value, "literal"
        if isinstance(value, bool):
            # A bool has no verbatim form; without explicit presence wording it
            # stays out of the value-support measurement, as it was before the
            # presence checks were added. A "… Present" field still drops it
            # (see resolve_entity_sources).
            return None, "non_scalar_value"
        # A "yes"/"no" string with neither a labelled value nor presence
        # wording is unsupported; the generic literal match below would accept
        # any bare "No" ("Protocol No. 2024-118").
        return False, "no_match"

    num = _number_with_pct(value_str)
    if _literal_match(norm_value, norm_quote, numeric=num is not None):
        return True, "literal"

    if num is not None and num in _numbers_in(quote):
        return True, "numeric"

    dt = _as_date(value_str)
    if dt is not None and dt in _dates_in(quote):
        return True, "date"

    return False, "no_match"


def resolve_entity_sources(
    entities: list,
    doc_text: str,
    doc_meta: dict,
    field_meta: Optional[dict] = None,
) -> None:
    """Verify and locate each entity's raw source quotes, in place.

    The engine attaches ``entity[SOURCE_KEY] = {field: {"quote": str}}``.
    This fills each entry out to::

        {"quote", "page", "document_uuid", "document_title", "verified",
         "value_supported", "value_support_method", "support"}

    ``verified`` is unchanged: the quote was located in the document.
    ``value_supported`` is the separate, stronger claim that the value shown
    to the user actually appears in that quote (None when the check does not
    apply — see :func:`value_supported_by_quote`). ``support`` is the
    reader-facing collapse of the two, and is what surfaces render; the raw
    pair stays alongside it so the distribution can still be measured and so
    the two claims are never conflated in storage.

    *doc_meta* carries ``uuid``, ``title``, ``text_markers``, and (for
    combined-context runs over a merged text) optional ``doc_spans`` —
    ``[{"start", "end", "uuid", "title"}]`` — used to attribute an offset to
    the document that contributed it. *field_meta* is the engine's per-field
    metadata map (``{key: {"enum_values", "is_optional"}}``), used to skip the
    value check on enum fields.
    """
    # Legacy interpolated markers stored before the `approximate` flag existed
    # would otherwise resolve to confident exact pages.
    markers = with_marker_provenance(doc_meta.get("text_markers")) or []
    doc_spans = doc_meta.get("doc_spans") or []
    normalized = normalize_with_map(doc_text) if doc_text else ("", [])

    for entity in entities:
        if not isinstance(entity, dict):
            continue
        sidecar = entity.get(SOURCE_KEY)
        if not isinstance(sidecar, dict):
            continue
        for field, src in list(sidecar.items()):
            quote = src.get("quote") if isinstance(src, dict) else None
            if isinstance(quote, str):
                quote = quote.strip() or None
            offset = find_quote_offset(doc_text, quote, normalized) if quote else None
            doc_uuid = doc_meta.get("uuid")
            doc_title = doc_meta.get("title")
            if offset is not None and doc_spans:
                span = _doc_for_offset(offset, doc_spans)
                if span:
                    doc_uuid = span.get("uuid")
                    doc_title = span.get("title")
            page_marker = (
                page_marker_for_offset(offset, markers) if offset is not None else None
            )
            # Only ask whether the value is supported once the quote is known
            # to exist — a fabricated passage that happens to contain the
            # value proves nothing, so an unlocated quote stays unassessed.
            meta = (field_meta or {}).get(field) or {}
            if offset is not None:
                supported, method = value_supported_by_quote(
                    entity.get(field), quote,
                    enum_field=bool(meta.get("enum_values")),
                    field=field,
                )
            elif isinstance(src, dict) and src.get("dropped_reason") == "value_changed":
                # Pass 2 revised the value, so pass 1's quote was withheld
                # rather than failing to locate. Kept as an entry (not dropped)
                # so the UI renders "no source found" instead of nothing, and
                # so these fields are counted rather than vanishing from the
                # distribution.
                supported, method = None, "value_changed_in_refinement"
            else:
                supported, method = None, "quote_not_located"
            value = entity.get(field)
            # An empty value stays empty_value (unassessed): there is no
            # presence claim to judge.
            if field.casefold().endswith("present") and value not in (None, "", [], {}):
                if not isinstance(value, bool) and str(value).strip().casefold() not in {"true", "yes", "false", "no"}:
                    # A requirement sentence is not an attachment value. Do not
                    # certify prose as evidence that the attachment is present.
                    supported, method = None, "non_boolean_presence_value"
            sidecar[field] = {
                "quote": quote,
                "page": page_marker.get("value") if page_marker else None,
                "document_uuid": doc_uuid,
                "document_title": doc_title,
                "verified": offset is not None,
                "value_supported": supported,
                "value_support_method": method,
                "support": support_state(offset is not None, supported),
            }
            # A sponsor requirement is not supplied content. An unsupported
            # "… Present: yes" is flagged as not backed by its quote. The value
            # itself is the extraction's and is never changed here: source
            # resolution reports on values, it does not rewrite them.
            presence_unsupported = (
                supported is False
                or method == "non_boolean_presence_value"
                # A True "Present" with no presence wording in its quote is
                # as unsupported as a "yes" with none.
                or (entity.get(field) is True and method == "non_scalar_value")
            )
            if field.casefold().endswith("present") and presence_unsupported and value not in (None, "", [], {}):
                sidecar[field]["value_supported"] = False
                sidecar[field]["value_support_method"] = "unsupported_presence_value"
                sidecar[field]["support"] = support_state(offset is not None, False)
            # Set only when true, so sidecars for measured pages keep the shape
            # they have always had and existing results stay comparable.
            if page_marker and page_marker.get("approximate"):
                sidecar[field]["page_approximate"] = True
