"""Check a reply's totals, counts and "highest/lowest" claims about a spreadsheet.

Feedback (#1290): asked which unit had the highest total, chat named the unit
with the second-highest. Its total was the real one from that unit's row, so
every figure check passed: only the word "highest" was wrong. Feedback (#1291):
a column total and the row counts of four categories were wrong, and counts
are not figures any other check reads.

Guessing from free text which quantity a sentence states is where a check like
this goes wrong: "Fisheries has the highest Awarded" is right for the units
with fewer than five awards and wrong for the sheet. So the checks lean on
what is certain, in this order:

1. **What ``query_table`` returned this turn.** A list or table line that
   gives a figure for a category or row the tool reported on, without any
   figure the tool returned for it; a total the tool computed and the reply
   states differently; a "highest" that is not first in the tool's ranking.
   A filtered call is only ever held to its own filtered result.
2. **Whether the tool was used at all.** The question asks for a total, a
   count, a ranking or a highest/lowest over an attached spreadsheet, the
   reply gives figures, and no ``query_table`` call was made: sent back once
   to compute them. This asserts no figure, so a needless one costs a retry.
3. **Recomputing from the sheet**, with no tool result to anchor it, only
   when the claim can mean nothing but the whole, unfiltered column: every
   word of the question is a column name or an operation word (so no
   "federal", "before 2015", "of those"), no earlier turn narrowed the rows,
   no other document is attached that the figure could come from, and one
   column fits. Otherwise it stays silent.

A reply that fails is sent back once (``require_table_claims``). Only a claim
that passed the third test is ever noted under an answer (``ranking_note``),
worded with its scope: "Across all 8 rows of Summary, the highest Awarded is…".
"""

from __future__ import annotations

import asyncio
import json
import logging
import contextvars
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Iterable

from pydantic_ai import ModelRetry, RunContext

from app.services import spreadsheet_tables as st
from app.services.chat_spreadsheet_figures import _pipe_tables

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps

logger = logging.getLogger(__name__)

MAX_TABLE_ROWS = 50_000
MAX_TABLES = 30
MAX_GROUP_VALUES = 60
_SHOWN = 8
_NGRAM = 8

_SCALES = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "mm": 1_000_000, "million": 1_000_000,
           "b": 1_000_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000}
# A figure with its sign: -$30,250, −$30,250, $-30,250, ($30,250). A hyphen
# after a word or digit is a range or an identifier ("2023-2025", "AW-1016"),
# so the sign is only read where nothing of the kind comes before it.
_FIGURE = re.compile(
    r"(?<![\w.,/#-])(?P<open>\()?(?P<sign>[-−])?(?P<money>[$€£]\s?)?(?P<sign2>[-−])?"
    r"(?P<whole>\d{1,3}(?:,\d{3})+|\d+)(?P<fraction>\.\d+)?"
    r"(?:\s?(?P<scale>thousand|million|billion|mm|bn|k|m|b)\b)?(?P<percent>\s?%|\s?per\s?cent\b)?"
    r"(?P<close>\))?(?!\w|[.,/]\d|-\d)",
    re.I,
)
_HEDGE = re.compile(
    r"(?:~|≈|\b(?:about|around|approximately|approx\.?|roughly|nearly|almost|over|under|"
    r"more than|less than|fewer than|at least|at most|up to|some|circa))\s*$", re.I,
)
# "row 12", "page 3", "top 5": a position, not a quantity from the sheet.
_POSITION = re.compile(r"\b(?:rows?|lines?|pages?|p\.|steps?|top|bottom|first|last|column|sheet|year|fy)\s*$", re.I)
_LIST_MARKER = re.compile(r"^\s*(?:(?P<ordered>\d{1,3}[.)])|[-*•+]|#{1,6})\s+")
# "Biology has the higher total by $5,750": a comparison of two rows, not one row's figure.
_COMPARED = re.compile(
    r"\b(?:higher|lower|more|less|fewer|greater|smaller|larger|behind|ahead|difference|gap|than|versus|vs)\b", re.I,
)

_MAX_WORDS = (
    r"highest|largest|biggest|greatest|maximum|top[- ]ranked|ranks?\s+first|ranked\s+first|"
    r"the\s+most(?!\s+(?:recent|likely|important|notable|significant|part|of)\b)"
)
_MIN_WORDS = r"lowest|smallest|fewest|minimum|bottom[- ]ranked|ranks?\s+last|ranked\s+last|the\s+least"
_SUPERLATIVE = re.compile(rf"\b(?:(?P<max>{_MAX_WORDS})|(?P<min>{_MIN_WORDS}))\b", re.I)
_CLAUSE_BREAK = re.compile(
    r";|\b(?:followed\s+by|while|whereas|ahead\s+of|then|versus|vs\.?|compared\s+(?:to|with)|but|than)\b", re.I,
)
# Wording that makes a figure or a "highest" something other than the plain
# total, or the maximum, of the whole column.
_FREE: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar("table_claims_free", default=frozenset())
_NAME_WORD = re.compile(r"[A-Za-z][A-Za-z&']*")


class _Guarded:
    """A pattern that does not fire on the sheet's own column names.

    "Obligated", "Requested", "Net", "Rate" and "Limit" are ordinary column
    headers, and each is also a word that marks a figure as taken from
    elsewhere or as something other than the plain total. While a reply is
    being checked the words of the sheet's columns (``_FREE``) are blanked
    out before the pattern is tried.
    """

    def __init__(self, pattern: "re.Pattern[str]") -> None:
        self.pattern = pattern

    def search(self, text: str) -> "re.Match[str] | None":
        free = _FREE.get()
        if free:
            text = _NAME_WORD.sub(lambda m: " " if m.group(0).lower() in free else m.group(0), text)
        return self.pattern.search(text)


_QUALIFIED = _Guarded(re.compile(
    r"\b(?:second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th)|next|runner|"
    r"one\s+of|among|amongst|within|not|never|no\s+longer|except|excluding|other\s+than|besides|"
    r"apart\s+from|aside\s+from|after|if|would|could|might|may|per|average|avg|mean|median|increase\w*|"
    r"decrease\w*|growth|change\w*|rate|ratio|share|percent\w*|combined|together|both|each|every|"
    r"single|individual|tied?|ties|last|previous|prior|formerly|historically|projected|expected|"
    r"estimated|budgeted|its|their|own|peak\w*|record|ever|years?|months?|quarters?|periods?|"
    r"where|only|over|under|above|below|greater|less|more\s+than|fewer\s+than|at\s+least|at\s+most|"
    r"between|before|since|during|whose|unique|distinct|different|first|top|bottom|these|those|that|"
    r"shown|listed|selected|sample|remaining|rest|subset|partial|so\s+far|some|several|through|"
    r"without|net|gross|new|adjusted|reduc\w*|positive|negative|non\w*|of\s+the\s+\w+)\b|n't|n’t|%",
    re.I,
))
# A figure the sentence takes from somewhere other than the sheet, or supposes.
_ELSEWHERE = _Guarded(re.compile(
    r"\b(?:pdf|letter|policy|memo|notice|agreement|contract|proposal|guidance|solicitation|document|"
    r"page|p\.|states?|stated|says|said|according|per\s+the|caps?|capped|limit|ceiling|commitment|"
    r"obligat\w*|request\w*|budgeted)\b",
    re.I,
))
_TOTAL_WORDS = re.compile(r"\b(?:grand\s+total|totals?|sum|sums|adds?\s+up\s+to|add\s+up\s+to|altogether|in\s+all)\b", re.I)
_MEAN_WORDS = re.compile(r"\b(?:average|avg|mean)\b", re.I)
_COUNT_WORDS = re.compile(
    r"\b(?:counts?|how\s+many|number\s+of|rows|records|entries|there\s+(?:are|were))\b", re.I,
)
_NO_TOTAL = re.compile(
    r"\b(?:there\s+is|there's|contains?|includes?|has|have|shows?|lists?|provides?|states?|with)\s+no\s+"
    r"(?:\w+\s+){0,3}?(?:totals?|sum)\b"
    r"|\b(?:does\s+not|doesn't|doesn’t|do\s+not|don't|don’t)\s+(?:\w+\s+){0,2}?"
    r"(?:include|contain|have|show|list|provide|state|give)\s+(?:a|an|any|the)?\s*(?:\w+\s+){0,3}?(?:totals?|sum)\b"
    r"|\btotal\s+(?:row\s+)?(?:is|was)\s+not\s+(?:stated|provided|given|listed|included|present|shown)\b"
    r"|\bno\s+(?:grand\s+)?total\s+(?:row\s+)?(?:is|was|appears)\b",
    re.I,
)
# What a question asks to have worked out over the rows.
_ASKS_TOTAL = re.compile(r"\b(?:total|totals|sum|add\s+up|adds\s+up|tally)\b", re.I)
_ASKS_COUNT = re.compile(r"\b(?:how\s+many|count|counts|number\s+of|tally)\b", re.I)
_ASKS_COMPUTED = re.compile(
    r"\b(?:total|totals|sum|add\s+up|adds\s+up|tally|how\s+many|"
    r"counts?(?!\s+on\b)(?!\s+of\s+(?:the\s+)?columns)|number\s+of(?!\s+columns)|average|"
    r"(?:the|a)\s+mean\b|mean\s+of|"
    r"rank\w*|top\s+\d+|top\s+(?:two|three|four|five|ten)|highest(?![- ]level)|lowest(?![- ]level)|largest|"
    r"smallest|biggest|"
    r"most(?!\s+(?:important|likely|recent|relevant|useful|notable|significant|part|of)\b)|"
    r"least(?!\s+(?:important|likely|recent|relevant|useful)\b)|fewest|maximum|minimum|breakdown|"
    r"break\s+down)\b",
    re.I,
)
# "Is there a total row?", "Does the sheet sum F&A anywhere?": about the sheet, not a request to compute.
_ASKS_WHETHER = re.compile(
    r"^\W*(?:is|are|was|were)\s+there\b|^\W*(?:does|do|did)\s+(?:the|this|that|it)\b.*\b(?:have|include|contain|show|sum|total)\b",
    re.I,
)
_OVERALL_LABELS = frozenset({"total", "grand total", "overall", "overall total", "all", "sum", "totals", "all categories"})
_RANK_HEADERS = frozenset({"rank", "ranking", "no", "position", "place", "#", ""})
# The words a question can be made of and still mean "the whole column": the
# operation and the furniture around it. Everything else must be a column
# name, or the question narrows the rows in a way this module cannot see.
_PLAIN_WORDS = frozenset("""
a an the of in on for to by is are was were be what whats which who how many much me us give show tell list
please pls can could you i we do does did has have had it this and or there each every all across column columns
row rows sheet spreadsheet file table workbook data total totals totalled sum sums add adds added up count counts
number numbers rank ranks ranked ranking order ordered sort sorted highest lowest largest smallest biggest
greatest most least fewest top bottom max maximum min minimum breakdown break down category categories group
groups grouped value values entire whole overall grand from my our attached get compute calculate figure
figures amount amounts s with exactly its their per
""".split())


def _phrase(text: str) -> str:
    return re.sub(r"[^a-z0-9&]+", " ", re.sub(r"[*`_]", "", text).lower()).strip()


@dataclass(frozen=True)
class Stated:
    """A figure as the reply wrote it, and how far rounding may put it off."""

    value: Decimal
    tolerance: Decimal
    unit: Decimal
    text: str
    start: int
    end: int
    hedged: bool = False
    money: bool = False

    def matches(self, actual: Decimal | None, *, scaled: bool = False) -> bool:
        """Whether this could be *actual* as written. The sign is not held
        against it: "overspent by $30,250" states −30,250. With ``scaled``,
        a column given in thousands or millions also matches."""
        if actual is None:
            return False
        for candidate in ((actual, actual / 1000, actual / 1_000_000) if scaled else (actual,)):
            difference = min(abs(self.value - candidate), abs(self.value + candidate))
            if difference <= self.tolerance or difference < self.unit:
                return True
            if self.hedged and difference * 40 <= abs(candidate):
                return True
            if self._rounding_of(candidate, difference):
                return True
        return False

    def _rounding_of(self, candidate: Decimal, difference: Decimal) -> bool:
        """"$4,800,000" for 4,812,300 and "$60,363,000" for 60,363,226.06:
        the figure rounded to a round unit, with no "about" before it. Not
        for a small whole number, where 40 for 37 is a miscount."""
        if self.tolerance or self.unit != 1 or self.value != self.value.to_integral_value() or not self.value:
            return False
        if abs(candidate) < 1000 and candidate == candidate.to_integral_value():
            return False
        digits = str(abs(int(self.value)))
        kept = digits.rstrip("0")
        zeros = len(digits) - len(kept)
        if not zeros:
            return False
        step = Decimal(10) ** zeros
        if difference > step / 2 or step > abs(candidate):
            return False
        return len(kept) <= 4 or difference * 1000 <= abs(candidate)


def figures(text: str, skip: Iterable[tuple[int, int]] = ()) -> list[Stated]:
    """The quantities a piece of reply text states: not percentages, years,
    ordinals, "row 12", or digits inside a label (*skip* spans)."""
    spans = list(skip)
    found: list[Stated] = []
    for match in _FIGURE.finditer(text):
        if match["percent"] or any(start < match.end() and match.start() < end for start, end in spans):
            continue
        # The few words before the figure: enough for "about" or "row", and
        # it keeps a long reply from being rescanned for every figure in it.
        before = text[max(0, match.start() - 48): match.start()]
        whole, fraction, scale = match["whole"], match["fraction"] or "", match["scale"]
        if scale and scale.lower() in ("m", "b", "k") and not match["money"] and " " in match.group(0).strip():
            continue  # "12 m": a unit of length or a stray letter, not millions.
        try:
            value = Decimal(whole.replace(",", "") + fraction)
        except InvalidOperation:
            continue
        if not match["money"] and not scale and not fraction and "," not in whole and 1900 <= value <= 2100:
            continue
        if not match["money"] and _POSITION.search(before):
            continue
        places = len(fraction) - 1 if fraction else 0
        if scale:
            factor = Decimal(_SCALES[scale.lower()])
            value, tolerance, unit = value * factor, factor / (Decimal(10) ** places) / 2, Decimal(1)
        else:
            tolerance, unit = Decimal(0), Decimal(1) / (Decimal(10) ** places)
        accounting = bool(match["open"] and match["close"] and (match["money"] or "," in whole or fraction))
        if match["sign"] or match["sign2"] or accounting:
            value = -value
        found.append(Stated(value, tolerance, unit, match.group(0).strip(), match.start(), match.end(),
                            hedged=bool(_HEDGE.search(before)), money=bool(match["money"])))
    return found


@dataclass
class Issue:
    #: "tool_figure" | "tool_ranking" | "compute" | "total" | "superlative" | "breakdown" | "row" | "order" | "no_total"
    kind: str
    text: str
    #: Safe to print under a reply: recomputed from the whole column, with its scope in the wording.
    notable: bool = False


# ---------------------------------------------------------------------------
# Labels in reply text
# ---------------------------------------------------------------------------

_WORD = re.compile(r"[A-Za-z0-9&]+")


def _labels_in(text: str, labels: Iterable[str], *, at_start: bool = False) -> list[tuple[str, int, int]]:
    """The *labels* (as ``_phrase`` keys) that *text* names, longest first,
    with their spans. ``at_start`` reads only a label that opens the text."""
    known: Any = labels if isinstance(labels, (set, frozenset, dict)) else set(labels)
    words = [(m.group(0).lower(), m.start(), m.end()) for m in _WORD.finditer(text)]
    found: list[tuple[str, int, int]] = []
    position = 0
    while position < len(words):
        matched = False
        for size in range(min(_NGRAM, len(words) - position), 0, -1):
            key = " ".join(w for w, _s, _e in words[position:position + size])
            if key in known:
                found.append((key, words[position][1], words[position + size - 1][2]))
                position += size
                matched = True
                break
        if at_start:
            break
        if not matched:
            position += 1
    return found


def _clean(line: str) -> str:
    return re.sub(r"[*`_]", "", line)


@dataclass
class Item:
    """A list line or table row that gives figures for one label."""

    key: str
    stated: list[Stated]
    line: str
    table: bool = False
    heads: list[str] = field(default_factory=list)  # a table row's figures: each one's column header


def _items(answer: str, labels: Iterable[str]) -> list[Item]:
    """The reply's list lines and table rows that open with one of *labels*
    and state figures for it. A line that names a second label, or compares,
    is not one label's figure and is left out."""
    known = set(labels)
    items: list[Item] = []
    for line in answer.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("|"):
            continue
        marker = _LIST_MARKER.match(stripped)
        body = _clean(stripped[marker.end():] if marker else stripped)
        named = _labels_in(body, known, at_start=True)
        if not named:
            continue
        key, _start, end = named[0]
        rest = body[end:]
        if not marker and not re.match(r"\s*(?:[:—–(=]|-\s)", rest):
            continue  # A sentence that happens to open with a label.
        if _labels_in(rest, known) or _COMPARED.search(rest):
            continue
        stated = figures(rest)
        if stated:
            items.append(Item(key, stated, stripped))
    for table in _pipe_tables(answer):
        if len(table) < 2:
            continue
        header = [_phrase(c) for c in table[0]]
        for row in table[1:]:
            if len(row) != len(header):
                continue
            cells = [_clean(c) for c in row]
            label_column = next((i for i, cell in enumerate(cells[:3]) if _phrase(cell) in known), -1)
            if label_column < 0 or sum(1 for cell in cells if _phrase(cell) in known) > 1:
                continue
            stated = []
            heads = []
            for index, cell in enumerate(cells):
                if index <= label_column or header[index] in _RANK_HEADERS:
                    continue
                found = figures(cell)
                if len(found) == 1 and _FIGURE.sub("", cell).strip(" ()~≈") in ("", "-"):
                    stated.append(found[0])
                    heads.append(header[index])
            if stated:
                items.append(Item(_phrase(cells[label_column]), stated, " | ".join(cells), table=True, heads=heads))
    return items


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z*\"“(])|\n+", _clean(text)) if s.strip()]


# ---------------------------------------------------------------------------
# What the tools returned this turn
# ---------------------------------------------------------------------------


_RANKED = re.compile(
    r"\b(?:rank\w*|order\w*|sorted|largest|biggest|highest|smallest|lowest|top|descending|ascending|"
    r"high\s+to\s+low|low\s+to\s+high)\b",
    re.I,
)


def _order_issues(answer: str, question: str) -> list[Issue]:
    """A numbered list given as a ranking whose own figures are out of order.

    Needs no sheet: "2. … $1,849,100 / 3. … $1,932,400" contradicts itself.
    Only when the user asked for a ranking, and each line gives one figure.
    """
    if not _RANKED.search(question):
        return []
    runs: list[list[Stated]] = []
    current: list[Stated] | None = None
    for line in answer.splitlines():
        stripped = line.strip()
        marker = _LIST_MARKER.match(stripped)
        if not marker or not marker["ordered"]:
            if stripped and current is not None:
                current = None
            continue
        number = int(marker["ordered"][:-1])
        found = figures(_clean(stripped[marker.end():]))
        money = [f for f in found if f.money]
        pick = money[0] if len(money) == 1 else found[0] if len(found) == 1 else None
        if number == 1:
            current = []
            runs.append(current)
        if current is None or number != len(current) + 1 or pick is None:
            if current is not None:
                current.clear()  # Not a list of one figure each: say nothing about it.
            current = None
            continue
        current.append(pick)
    issues: list[Issue] = []
    for run in runs:
        if len(run) < 3:
            continue
        values = [f.value for f in run]
        if all(v <= 0 for v in values):  # "(1,200)" after a name is a figure in brackets.
            values = [-v for v in values]
        falling = all(a >= b for a, b in zip(values, values[1:]))
        rising = all(a <= b for a, b in zip(values, values[1:]))
        if falling or rising:
            continue
        descending = values[0] >= values[-1]
        at = next(i for i, (a, b) in enumerate(zip(values, values[1:])) if (a < b if descending else a > b))
        issues.append(Issue("order", (
            f"The numbered list is given as a ranking, but its own figures are out of order: item {at + 2} "
            f"({run[at + 1].text.strip('()')}) is {'larger' if descending else 'smaller'} than item {at + 1} ({run[at].text.strip('()')}). "
            "Order the items by the figures query_table returns."
        )))
    return issues


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    parsed = st.parse_cell(str(value))
    return parsed.number if parsed.kind == "number" else None


@dataclass
class Result:
    """One thing ``query_table`` returned this turn."""

    kind: str  # "total" (one figure), "groups" (a figure per category) or "rows" (a sort)
    function: str  # sum, count, mean…; "sort" for rows
    column: str  # phrase of the column measured or sorted by; "" for a count of rows
    where: str  # phrase of the filters, "" for none
    what: str  # the result's own description of itself
    value: Decimal | None = None
    shown: str = ""
    values: dict[str, Decimal] = field(default_factory=dict)  # label → its figure
    shown_values: dict[str, str] = field(default_factory=dict)
    bound: dict[str, set[Decimal]] = field(default_factory=dict)  # label → every number given for it
    names: dict[str, str] = field(default_factory=dict)
    order: list[tuple[str, Decimal, str]] = field(default_factory=list)  # as returned, best first
    highest_first: bool = True
    complete: bool = True  # every group or row is listed
    overall: Decimal | None = None


@dataclass
class Turn:
    """What ``query_table`` and ``calculate`` returned this turn."""

    computed: bool = False  # an aggregate or a sort ran
    errored: bool = False  # a query_table call came back with an error
    numbers: set[Decimal] = field(default_factory=set)  # every number in any result
    results: list[Result] = field(default_factory=list)
    _derived: set[Decimal] | None = None

    @property
    def labels(self) -> set[str]:
        return {key for result in self.results for key in result.values}

    def name(self, key: str) -> str:
        return next((r.names[key] for r in self.results if key in r.names), key)

    def bound(self, key: str) -> set[Decimal]:
        out: set[Decimal] = set()
        for result in self.results:
            out |= result.bound.get(key, set())
        return out

    def explains(self, stated: Stated) -> bool:
        """Whether a tool result accounts for *stated*: a number it returned,
        or the sum or difference of two of its figures."""
        if any(stated.matches(v, scaled=True) for v in self.numbers):
            return True
        if self._derived is None:
            base = sorted({v for r in self.results for v in r.values.values()}
                          | {r.value for r in self.results if r.value is not None}
                          | {r.overall for r in self.results if r.overall is not None})[:60]
            derived: set[Decimal] = set()
            for first in base:
                for second in base:
                    derived.add(first + second)
                    derived.add(first - second)
            self._derived = derived
        return any(stated.matches(v) for v in self._derived)


def _walk_numbers(value: Any, out: set[Decimal]) -> None:
    if isinstance(value, dict):
        for item in value.values():
            _walk_numbers(item, out)
    elif isinstance(value, list):
        for item in value:
            _walk_numbers(item, out)
    elif isinstance(value, str) and len(value) > 40:
        out.update(f.value for f in figures(value))
        out.update(abs(f.value) for f in figures(value))
    else:
        number = _decimal(value)
        if number is not None:
            out.add(number)


def read_tools(tool_outputs: Iterable[tuple[str, str]]) -> Turn:
    turn = Turn()
    for name, text in tool_outputs:
        if name not in ("query_table", "calculate"):
            continue
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            continue
        if not isinstance(parsed, dict):
            continue
        if parsed.get("error"):
            turn.errored = turn.errored or name == "query_table"
            continue
        _walk_numbers(parsed, turn.numbers)
        if name != "query_table":
            continue
        operation = parsed.get("operation")
        what = str(parsed.get("description") or "").split(";")[0].rstrip(".")
        where = _phrase(" ".join(str(w) for w in parsed.get("where") or []))
        if operation == "aggregate":
            turn.computed = True
            function = str(parsed.get("function") or "")
            column = _phrase(str(parsed.get("column") or ""))
            groups = [g for g in parsed.get("groups") or [] if isinstance(g, dict)]
            if not groups:
                value = _decimal(parsed.get("value"))
                if value is not None:
                    turn.results.append(Result("total", function, column, where, what, value, str(parsed.get("result"))))
                continue
            result = Result("groups", function, column, where, what,
                            highest_first=parsed.get("ranked") != "lowest first",
                            complete=not parsed.get("groups_omitted"))
            overall = parsed.get("overall")
            result.overall = _decimal(overall.get("value")) if isinstance(overall, dict) else None
            for group in groups:
                label = str(group.get("group") or "")
                key = _phrase(label)
                value = _decimal(group.get("value"))
                if not key or value is None or key in result.values:
                    continue
                result.names[key] = label
                result.values[key] = value
                result.shown_values[key] = str(group.get("result"))
                result.bound[key] = {n for n in (value, _decimal(group.get("rows"))) if n is not None}
                result.order.append((key, value, label))
            turn.results.append(result)
        elif operation == "sort":
            turn.computed = True
            sorted_by = str(parsed.get("sorted_by") or "")
            rows: list[dict[str, Any]] = [
                row["values"] for row in parsed.get("rows") or []
                if isinstance(row, dict) and isinstance(row.get("values"), dict)
            ]
            result = Result("rows", "sort", _phrase(sorted_by), where, what,
                            highest_first=parsed.get("order") != "lowest first",
                            complete=not parsed.get("rows_omitted"))
            # The rows are named by one column: the first whose cells are text and all different.
            label_column = None
            for candidate in (rows[0] if rows else {}):
                cells = [str(row.get(candidate) or "") for row in rows]
                keys = [_phrase(c) for c in cells]
                if candidate != sorted_by and all(k and not k.isdigit() for k in keys) \
                        and all(_decimal(c) is None for c in cells) and len(set(keys)) == len(keys):
                    label_column = candidate
                    break
            for row in rows:
                ranked = _decimal(row.get(sorted_by))
                if label_column is None or ranked is None:
                    continue
                label = str(row.get(label_column))
                key = _phrase(label)
                result.names[key] = label
                result.values[key] = ranked
                result.shown_values[key] = str(row.get(sorted_by))
                result.bound[key] = {n for n in (_decimal(v) for v in row.values()) if n is not None}
                result.order.append((key, ranked, label))
            turn.results.append(result)
    return turn


def _same_quantity(stated: Stated, value: Decimal) -> bool:
    """Whether *stated* is plausibly meant as *value*: within half to double
    of it (as written, or in thousands or millions). A share, a rate or a
    figure for another column is something else and is not held to it."""
    if not value or not stated.value:
        return False
    for scaled in (value, value / 1000, value / 1_000_000):
        ratio = abs(stated.value) / abs(scaled)
        if Decimal("0.5") <= ratio <= Decimal(2):
            return True
    return False


def _meant_as(stated: Stated, result: Result, value: Decimal, *, wide: bool = False) -> bool:
    """Whether a figure that is not *value* is plausibly a wrong statement of
    it. A count is a whole number with no currency sign, near the count; an
    amount is within half to double (a fifth to five times, *wide*, for the
    one figure on a breakdown line)."""
    if result.function in ("count", "count_distinct"):
        if stated.money or stated.value != stated.value.to_integral_value():
            return False
        return abs(stated.value - value) <= 30 or (bool(value) and stated.value <= value * 4)
    if wide and value and stated.value:
        for scaled in (value, value / 1000, value / 1_000_000):
            if Decimal("0.2") <= abs(stated.value) / abs(scaled) <= Decimal(5):
                return True
        return False
    return _same_quantity(stated, value)


def _worked_out(stated: Stated, turn: Turn, result: Result, key: str) -> bool:
    """A figure derived from the label's own results: its share of the whole
    (0.368 or 36.8), its average per row, or two of its figures added,
    subtracted or divided (Remaining from Obligated and Spent)."""
    value = result.values.get(key)
    if value is None:
        return False
    whole = result.overall if result.overall is not None else sum(result.values.values(), Decimal(0))
    candidates = []
    if whole and result.function in ("sum", "count"):
        candidates.append(value / whole)
        # A whole number beside a category that was counted is a count, right
        # or wrong: 34 is not excused as "34% of the rows" (a share is written "34%").
        if result.function == "sum" or stated.value != stated.value.to_integral_value():
            candidates.append(value * 100 / whole)
    own = sorted(turn.bound(key))[:12]
    for first in own:
        for second in own:
            if first == second:
                continue
            candidates += [first + second, first - second]
            if second:
                candidates += [first / second, first * 100 / second]
    # Rounded properly, not merely within one: 7 is 7.08%, 8 is not.
    return any(abs(abs(stated.value) - abs(c)) <= max(stated.tolerance, stated.unit / 2) for c in candidates)


_FUNCTION_WORDS = {
    "sum": _TOTAL_WORDS,
    "mean": re.compile(r"\b(?:average|avg|mean)\b", re.I),
    "count": re.compile(r"\b(?:counts?|how\s+many|number\s+of|rows|records|entries|there\s+(?:are|were|is))\b", re.I),
    "count_distinct": re.compile(r"\b(?:distinct|different|unique)\b", re.I),
    "max": re.compile(r"\b(?:highest|largest|biggest|greatest|maximum|max|most)\b", re.I),
    "min": re.compile(r"\b(?:lowest|smallest|minimum|min|least|fewest)\b", re.I),
}


def _headed(head: str, result: Result) -> bool:
    """Whether a reply table's column header names this result: its column, or a value of its filter."""
    words = set(head.split())
    if not words:
        return False
    return bool(words & (set(result.column.split()) | set(result.where.split())))


def _tool_issues(answer: str, turn: Turn, columns: frozenset[str] = frozenset()) -> list[Issue]:
    """Where the reply and this turn's ``query_table`` results disagree.

    A figure is held to a result only when it is plainly meant as that
    result's figure: it sits beside the label, or in the sentence that names
    the total, and is within half to double of it. Anything else (a share,
    another column, a figure worked out from two results) is left alone.
    """
    issues: list[Issue] = []
    labels = turn.labels
    flagged: set[str] = set()

    def quote(key: str, hits: list[Result]) -> str:
        if len(hits) == 1:
            result = hits[0]
            return f"It returned {result.shown_values[key]} ({result.what})."
        return "Check it against the query_table results for this turn."

    # --- A breakdown: lines that each give a figure for a label the tool reported on.
    items = [item for item in _items(answer, labels) if item.key in labels]
    if len({item.key for item in items}) >= 2:
        some_head = any(_headed(head, r) for item in items for head in item.heads for r in turn.results)
        for item in items:
            key = item.key
            known = turn.bound(key)
            wrong: dict[int, list[Result]] = {}
            for result in turn.results:
                if key not in result.values:
                    continue
                value = result.values[key]
                mine = list(enumerate(item.stated))
                if item.table and some_head:
                    mine = [(i, f) for i, f in mine if _headed(item.heads[i], result)]
                if any(f.matches(value, scaled=True) for _i, f in mine):
                    continue
                for index, stated in mine:
                    if any(stated.matches(v, scaled=True) for v in known):
                        continue  # Another figure the tool gave for this label (its row count, another call).
                    if _worked_out(stated, turn, result, key):
                        continue  # Its share of the whole, its average per row, or two of its figures combined.
                    swapped = any(stated.matches(v) for other, v in result.values.items() if other != key)
                    if swapped or _meant_as(stated, result, value, wide=True):
                        wrong.setdefault(index, []).append(result)
            if wrong:
                index = min(wrong)
                stated = item.stated[index]
                flagged.add(key)
                issues.append(Issue("tool_figure", (
                    f"“{item.line[:120]}”: {stated.text} is not a figure query_table returned for "
                    f"{turn.name(key)} this turn. {quote(key, wrong[index])}"
                )))

    # --- A total, count, average, maximum or minimum the tool computed, stated differently.
    stated_all = figures(_clean(answer))
    sentences = _sentences(answer)
    totals = [r for r in turn.results if r.kind == "total" and r.value is not None]
    for total in totals:
        assert total.value is not None
        if any(f.matches(total.value, scaled=True) for f in stated_all):
            continue
        words = _FUNCTION_WORDS.get(total.function)
        rivals = [t for t in totals if t.function == total.function and t is not total]
        for sentence in sentences:
            phrase = f" {_phrase(sentence)} "
            names_column = bool(total.column) and f" {total.column} " in phrase
            names_filter = bool(total.where) and any(
                len(word) > 2 and not word.isdigit() and f" {word} " in phrase for word in total.where.split()[1:]
            )
            if not ((words and words.search(sentence)) or names_column or names_filter):
                continue
            # "average" and "distinct" qualify a plain total; here they are the thing computed.
            judged = words.sub(" ", sentence) if words and total.function in ("mean", "count_distinct") else sentence
            if _QUALIFIED.search(judged) or _ELSEWHERE.search(judged):
                continue
            if rivals and not names_column and not names_filter:
                continue
            loose = [f for f in figures(sentence) if not turn.explains(f)]
            if len(loose) != 1:
                continue
            if total.function in ("count", "count_distinct") and (
                loose[0].money or loose[0].value != loose[0].value.to_integral_value()
            ):
                continue
            issues.append(Issue("tool_figure", (
                f"“{sentence[:120]}”: the reply gives {loose[0].text}; query_table returned "
                f"{total.shown} ({total.what})."
            )))
            break

    # --- A sentence about one label that gives a figure the tool did not return for it.
    for sentence in sentences:
        if _LIST_MARKER.match(sentence.strip()) or _QUALIFIED.search(sentence) or _ELSEWHERE.search(sentence) \
                or _COMPARED.search(sentence):
            continue
        named = {key for key, _s, _e in _labels_in(sentence, labels)}
        found = figures(_clean(sentence))
        if len(named) != 1 or len(found) != 1:
            continue
        key, stated = next(iter(named)), found[0]
        if key in flagged or any(stated.matches(v, scaled=True) for v in turn.bound(key)):
            continue
        hits = [r for r in turn.results if key in r.values]
        owners = [(r, other) for r in hits for other, v in r.values.items() if other != key and stated.matches(v)]
        if owners:
            result, owner = owners[0]
            issues.append(Issue("tool_figure", (
                f"“{sentence[:120]}”: {stated.text} is what query_table returned for {turn.name(owner)}, "
                f"not {turn.name(key)}. {quote(key, hits)}"
            )))
        elif len(hits) == 1 and not turn.explains(stated) and not _worked_out(stated, turn, hits[0], key) \
                and _meant_as(stated, hits[0], hits[0].values[key]):
            issues.append(Issue("tool_figure", (
                f"“{sentence[:120]}”: {stated.text} is not a figure query_table returned for "
                f"{turn.name(key)} this turn. {quote(key, hits)}"
            )))

    # --- "X has the highest…": X is not first in the ranking of that column.
    rankings = [r for r in turn.results if r.order]
    ranked_columns = {r.column for r in rankings}
    for sentence in sentences:
        for clause in _CLAUSE_BREAK.split(sentence):
            word = _SUPERLATIVE.search(clause)
            if not word or _QUALIFIED.search(clause):
                continue
            named = {key for key, _s, _e in _labels_in(clause, labels)}
            if len(named) != 1:
                continue
            key = next(iter(named))
            wants_max = bool(word["max"])
            phrase = f" {_phrase(clause)} "
            clause_columns = {c for c in columns if c and f" {c} " in phrase}
            given = figures(_clean(clause))
            verdicts: list[tuple[bool, Result]] = []
            for ranking in rankings:
                position = next((i for i, (k, _v, _n) in enumerate(ranking.order) if k == key), None)
                if position is None:
                    continue
                if ranking.column and f" {ranking.column} " in phrase:
                    pass  # The clause names the column this ranking is of.
                elif clause_columns - {ranking.column}:
                    continue  # It names another column: "the largest Headcount" after a sort by Net.
                elif not (len(ranked_columns) == 1 or any(f.matches(ranking.order[position][1], scaled=True) for f in given)):
                    continue  # Nothing says which ranking is meant.
                # The end of the list that holds what was asked for.
                at_top = wants_max == ranking.highest_first
                if not at_top and not ranking.complete:
                    continue
                best = ranking.order[0][1] if at_top else ranking.order[-1][1]
                verdicts.append((ranking.order[position][1] == best, ranking))
            if verdicts and not any(ok for ok, _r in verdicts):
                ranking = verdicts[0][1]
                at_top = wants_max == ranking.highest_first
                winner = ranking.order[0] if at_top else ranking.order[-1]
                issues.append(Issue("tool_ranking", (
                    f"“{clause.strip()[:120]}”: in the query_table result this turn ({ranking.what}) the "
                    f"{'highest' if wants_max else 'lowest'} is {winner[2]} ({st.shown(winner[1])}), not "
                    f"{turn.name(key)}."
                )))
    return issues


# ---------------------------------------------------------------------------
# What the sheet says, for a claim about the whole column
# ---------------------------------------------------------------------------


class Sheet:
    """One table's columns, row labels and categories, for recomputing."""

    def __init__(self, table: st.Table) -> None:
        self.table = table
        self.indexes = table.data_indexes()
        width = len(table.columns)
        types = [table.column_type(c) for c in range(width)]
        self.numeric = [c for c in range(width) if types[c] == "number" and not table.is_code(c)]
        self.headers = {_phrase(table.columns[c]): c for c in self.numeric if _phrase(table.columns[c])}
        self.rows: dict[str, tuple[int, int]] = {}  # label → (column, row index)
        self.groups: dict[int, dict[str, list[int]]] = {}
        self.names: dict[str, str] = {}
        dead: set[str] = set()
        for column in range(width):
            if types[column] not in ("text", "mixed"):
                continue
            values = table.values(column)
            keyed: dict[str, list[int]] = {}
            for index in self.indexes:
                if values[index].kind == "text":
                    key = _phrase(values[index].text)
                    if key and not key.isdigit():
                        keyed.setdefault(key, []).append(index)
                        self.names.setdefault(key, values[index].text)
            filled = sum(len(rows) for rows in keyed.values())
            if filled < 2:
                continue
            if len(keyed) == filled:
                for key, rows in keyed.items():
                    if key in self.rows or key in dead:
                        dead.add(key)
                    else:
                        self.rows[key] = (column, rows[0])
            elif 2 <= len(keyed) <= MAX_GROUP_VALUES:
                self.groups[column] = keyed
        for key in dead:
            self.rows.pop(key, None)
        for keyed in self.groups.values():
            for key in keyed:
                self.rows.pop(key, None)
        self.labels: set[str] = set(self.rows)
        for keyed in self.groups.values():
            self.labels |= set(keyed)

    def words(self) -> set[str]:
        """The words a question may use to name this sheet's columns."""
        out: set[str] = set()
        for name in [*self.table.columns, self.table.sheet, self.table.document.rsplit(".", 1)[0]]:
            for word in _phrase(name).split():
                out.update((word, word + "s", word[:-1] if word.endswith("s") else word))
        return out

    def numbers(self, column: int, rows: Iterable[int]) -> list[Decimal]:
        values = self.table.values(column)
        return [n for n in (values[i].number for i in rows if values[i].kind == "number") if n is not None]

    def show(self, column: int, value: Decimal) -> str:
        return st.shown(value, st._column_unit(self.table.values(column), self.indexes)[0])

    def named_columns(self, text: str) -> list[int]:
        """The numeric columns *text* names (a plural counts: "amounts"), longest header winning."""
        words = _phrase(text).split()
        singular = " ".join(w[:-1] if w.endswith("s") and len(w) > 3 else w for w in words)
        hits = []
        for key, column in self.headers.items():
            folded = " ".join(w[:-1] if w.endswith("s") and len(w) > 3 else w for w in key.split())
            if f" {key} " in f" {' '.join(words)} " or f" {folded} " in f" {singular} ":
                hits.append((key, column))
        return [c for key, c in hits if not any(other != key and f" {key} " in f" {other} " for other, _c in hits)]

    def scope(self) -> str:
        return f"Across all {len(self.indexes):,} rows of {self.table.sheet}"


def _plain_question(question: str, sheet: Sheet) -> bool:
    """Whether every word of *question* is an operation word or one of the
    sheet's column names: then it can only be about the whole columns. One
    word that is neither ("federal", "before", "those") and the rows may be
    narrowed in a way this module cannot follow."""
    text = _FIGURE.sub(" ", question or "")
    words = _phrase(text).split()
    if not words:
        return False
    allowed = _PLAIN_WORDS | sheet.words()
    return all(word in allowed or word.isdigit() for word in words)


def _sheet_issues(answer: str, sheet: Sheet, question: str) -> list[Issue]:
    """Claims about the whole column, recomputed. The caller has established
    that the question is plain, nothing else is attached and no tool ran."""
    issues: list[Issue] = []
    table = sheet.table
    asked_columns = sheet.named_columns(question)
    stated_all = figures(_clean(answer))

    # --- A column total -----------------------------------------------------
    if _ASKS_TOTAL.search(question) and not _ASKS_COUNT.search(question) and not _SUPERLATIVE.search(question):
        columns = asked_columns or (sheet.numeric if len(sheet.numeric) == 1 else [])
        if len(columns) == 1:
            column = columns[0]
            numbers = sheet.numbers(column, sheet.indexes)
            total = sum(numbers, Decimal(0))
            explained = [total, Decimal(len(sheet.indexes)), Decimal(len(numbers))]
            explained += [n for n in (table.values(column)[i].number for i in table.totals) if n is not None]
            for other in sheet.numeric:
                explained.append(sum(sheet.numbers(other, sheet.indexes), Decimal(0)))
            name = table.columns[column]
            if numbers and not any(f.matches(total, scaled=True) for f in stated_all):
                for sentence in _sentences(answer):
                    if not _TOTAL_WORDS.search(sentence) or _QUALIFIED.search(sentence) or _ELSEWHERE.search(sentence):
                        continue
                    found = figures(sentence)
                    if len(found) != 1 or any(found[0].matches(v, scaled=True) for v in explained):
                        continue
                    issues.append(Issue("total", (
                        f"{sheet.scope()}, {name} sums to {sheet.show(column, total)} "
                        f"({len(numbers):,} numbers); the reply gives {found[0].text}."
                    ), notable=True))
                    break
                else:
                    if _NO_TOTAL.search(answer) and not _NO_COLUMN.search(answer) and not stated_all:
                        issues.append(Issue("no_total", (
                            f"The user asked for the total of {name} and the reply says the sheet has none. "
                            f"{sheet.scope()}, {name} sums to {sheet.show(column, total)}: give it."
                        )))

    # --- "X has the highest <column>" ---------------------------------------
    for sentence in _sentences(answer):
        for clause in _CLAUSE_BREAK.split(sentence):
            word = _SUPERLATIVE.search(clause)
            if not word or _QUALIFIED.search(clause) or _ELSEWHERE.search(clause):
                continue
            wants_max = bool(word["max"])
            # The column the clause itself names; never the question's, which a
            # second clause ("Extension is the biggest division, with 120 people") is not about.
            columns = sheet.named_columns(clause) or (sheet.numeric if len(sheet.numeric) == 1 else [])
            # Read together, longest first: "Animal Science" is a unit, not the college "Science".
            named = {key for key, _s, _e in _labels_in(clause, sheet.labels)}
            row_labels = {key for key in named if key in sheet.rows}
            group_labels = {(column, key) for column, keyed in sheet.groups.items() for key in named if key in keyed}
            if len(row_labels) == 1 and not group_labels and len(columns) == 1:
                key, column = next(iter(row_labels)), columns[0]
                label_column, row = sheet.rows[key]
                mine = table.values(column)[row]
                values = table.values(column)
                ranked = [(number, i) for i in sheet.indexes
                          if values[i].kind == "number" and (number := values[i].number) is not None]
                if mine.kind != "number" or mine.number is None or len(ranked) < 2:
                    continue
                best = max(n for n, _i in ranked) if wants_max else min(n for n, _i in ranked)
                if mine.number == best:
                    continue
                holders = [table.grid[i][label_column] for n, i in ranked if n == best][:3]
                issues.append(Issue("superlative", (
                    f"{sheet.scope()}, the {'highest' if wants_max else 'lowest'} {table.columns[column]} is "
                    f"{' and '.join(holders)} ({sheet.show(column, best)}); {sheet.names.get(key, key)} has "
                    f"{sheet.show(column, mine.number)}."
                ), notable=True))
            elif len(group_labels) == 1 and not row_labels and len(columns) == 1 and (
                _ASKS_TOTAL.search(question) or _TOTAL_WORDS.search(clause)
            ):
                (group_column, key), column = next(iter(group_labels)), columns[0]
                sums = {k: sum(sheet.numbers(column, rows), Decimal(0)) for k, rows in sheet.groups[group_column].items()}
                best = max(sums.values()) if wants_max else min(sums.values())
                if sums[key] == best:
                    continue
                holders = [sheet.names.get(k, k) for k, v in sums.items() if v == best][:3]
                issues.append(Issue("superlative", (
                    f"{sheet.scope()}, the {'highest' if wants_max else 'lowest'} total {table.columns[column]} by "
                    f"{table.columns[group_column]} is {' and '.join(holders)} ({sheet.show(column, best)}); "
                    f"{sheet.names.get(key, key)} has {sheet.show(column, sums[key])}."
                ), notable=True))

    # --- A column's figure for each row named ----------------------------------
    counting = bool(_ASKS_COUNT.search(question)) and not asked_columns
    summing = len(asked_columns) == 1 and not _ASKS_COUNT.search(question)
    if summing:
        column = asked_columns[0]
        listed = [item for item in _items(answer, sheet.rows) if len(item.stated) == 1]
        if len({item.key for item in listed}) >= 2:
            for item in listed:
                _label_column, row = sheet.rows[item.key]
                cells = [table.values(c)[row].number for c in sheet.numeric]
                cell = table.values(column)[row].number
                stated = item.stated[0]
                if cell is None or _QUALIFIED.search(_FIGURE.sub(" ", item.line)) \
                        or any(stated.matches(v, scaled=True) for v in cells if v is not None):
                    continue  # Right, or another cell of the same row.
                issues.append(Issue("row", (
                    f"In {table.sheet}, {sheet.names.get(item.key, item.key)}'s {table.columns[column]} is "
                    f"{sheet.show(column, cell)}; the reply gives {stated.text}."
                )))

    # --- A figure for each category -------------------------------------------
    if counting or summing:
        for group_column, keyed in sheet.groups.items():
            items = [item for item in _items(answer, keyed) if len(item.stated) == 1]
            if len({item.key for item in items}) < 2:
                continue
            for item in items:
                rows = keyed[item.key]
                known = [Decimal(len(rows))]
                for column in sheet.numeric:
                    numbers = sheet.numbers(column, rows)
                    if numbers:
                        total = sum(numbers, Decimal(0))
                        known += [total, total / len(numbers), min(numbers), max(numbers), Decimal(len(numbers))]
                for other, other_keyed in sheet.groups.items():
                    if other != group_column:
                        known.append(Decimal(len({k for k, members in other_keyed.items() if set(members) & set(rows)})))
                if _QUALIFIED.search(_FIGURE.sub(" ", item.line)):
                    continue
                if counting:
                    expected, what = Decimal(len(rows)), "rows"
                else:
                    numbers = sheet.numbers(asked_columns[0], rows)
                    expected, what = sum(numbers, Decimal(0)), f"total {table.columns[asked_columns[0]]}"
                stated = item.stated[0]
                if stated.matches(expected, scaled=True) or any(stated.matches(v, scaled=True) for v in known):
                    continue  # Right, or some other figure of this category: not a miscount.
                shown = f"{int(expected):,}" if counting else sheet.show(asked_columns[0], expected)
                issues.append(Issue("breakdown", (
                    f"{sheet.scope()}, {sheet.names.get(item.key, item.key)} has {shown} {what}; "
                    f"the reply gives {stated.text}."
                )))
            break
    return issues


def _answers_from_the_sheet(answer: str, sheets: list[Sheet], known: Turn) -> bool:
    """Whether the reply gives the sheet's figures, or names one of its rows
    or categories as the highest or lowest, without a tool result behind it."""
    if any(not known.explains(f) for f in figures(_clean(answer))):
        return True
    labels: set[str] = set()
    for sheet in sheets:
        labels |= sheet.labels
    return any(
        _SUPERLATIVE.search(clause) and _labels_in(clause, labels)
        for sentence in _sentences(answer) for clause in _CLAUSE_BREAK.split(sentence)
    )


def _breakdown(answer: str, sheet: Sheet, keyed: dict[str, list[int]]) -> bool:
    """Whether the reply gives a figure per category: each category once, on
    a line that is not one of the sheet's own rows (a reply that shows the
    table repeats the categories and names the rows)."""
    items = _items(answer, keyed)
    keys = [item.key for item in items]
    if len(set(keys)) < 2 or len(set(keys)) != len(keys):
        return False
    return not any(_labels_in(item.line, sheet.rows) for item in items)


COMPUTE_ISSUE = (
    "The question asks for a total, count, ranking or highest/lowest over the attached spreadsheet, "
    "and this reply gives figures without a query_table call this turn. Figures read off the cells "
    "by eye are often wrong: compute them with query_table and state what it returns."
)


NO_TOTAL_ISSUE = (
    "The user asked for a total and this reply says the sheet has none. A column with no total row "
    "can still be totalled: compute it with query_table (aggregate, function sum) and give the figure."
)
# "The sheet has no effort column": the reply is saying the thing asked for is not there.
_NO_COLUMN = re.compile(
    r"\bno\s+(?!total\b)\w+\s+column\b|(?:\bnot|n't|n’t)\s+(?:have|include|contain)\s+(?:a|an|any)\s+(?!total\b)\w+\s+column\b",
    re.I,
)


def _sheets(tables: list[st.Table], cache: dict | None = None) -> list[Sheet]:
    usable = [t for t in tables[:MAX_TABLES] if 2 <= len(t.grid) <= MAX_TABLE_ROWS and not t.misaligned]
    if cache is None:
        return [Sheet(t) for t in usable]
    # Built once a turn: the validator and the note read the same sheets.
    built: dict[int, Sheet] = cache.setdefault("claims:sheets", {})
    for table in usable:
        if id(table) not in built:
            built[id(table)] = Sheet(table)
    return [built[id(table)] for table in usable]


def table_claim_issues(
    answer: str,
    tables: list[st.Table],
    *,
    user_message: str = "",
    tool_outputs: Iterable[tuple[str, str]] = (),
    earlier_tool_outputs: Iterable[tuple[str, str]] = (),
    earlier_messages: Iterable[str] = (),
    other_sources: bool = False,
    cache: dict | None = None,
    can_compute: bool = True,
) -> list[Issue]:
    """What in *answer* the spreadsheet, or this turn's tool results, contradict.

    ``can_compute`` is False when ``query_table`` is not on offer this turn:
    the reply is then never sent back merely for not having called it.

    ``tool_outputs`` are this turn's (name, text) results; ``earlier_tool_outputs``
    those of earlier turns, which explain a figure repeated from them.
    ``other_sources`` says a document that is not a spreadsheet is attached,
    so a figure may come from it. ``earlier_messages`` are the user's earlier
    turns: one of them may have narrowed the rows.
    """
    if not answer or not tables:
        return []
    # A column's own name ("Obligated", "Net", "Rate") never marks a figure as from elsewhere.
    words = {w for t in tables[:MAX_TABLES] for name in t.columns for w in _phrase(name).split() if not w.isdigit()}
    token = _FREE.set(frozenset(words))
    try:
        return _claim_issues(answer, tables, user_message or "", list(tool_outputs), list(earlier_tool_outputs),
                             list(earlier_messages), other_sources, cache, can_compute)
    finally:
        _FREE.reset(token)


def _claim_issues(answer: str, tables: list[st.Table], question: str, tool_outputs: list[tuple[str, str]],
                  earlier_tool_outputs: list[tuple[str, str]], earlier_messages: list[str], other_sources: bool,
                  cache: dict | None, can_compute: bool) -> list[Issue]:
    turn = read_tools(tool_outputs)
    if turn.computed:
        # The tool ran: hold the reply to what it returned, and to nothing else.
        columns = frozenset(_phrase(name) for t in tables[:MAX_TABLES] for name in t.columns)
        return _unique(_tool_issues(answer, turn, columns) or _order_issues(answer, question))
    if not re.search(r"\d", answer) and not _SUPERLATIVE.search(answer) and not _NO_TOTAL.search(answer):
        return []
    sheets = _sheets(tables, cache)
    if not sheets:
        return []
    issues: list[Issue] = []
    plain = (
        len(sheets) == 1 and not other_sources and not sheets[0].table.truncated
        and _plain_question(question, sheets[0])
        and all(_plain_question(earlier, sheets[0]) for earlier in earlier_messages)
    )
    if plain:
        issues += _sheet_issues(answer, sheets[0], question)
    if not issues and _ASKS_TOTAL.search(question) and not _ASKS_WHETHER.search(question) \
            and _NO_TOTAL.search(answer) and not _NO_COLUMN.search(answer) and not figures(_clean(answer)) \
            and any(_plain_question(question, sheet) or sheet.named_columns(question) for sheet in sheets):
        # #1291: "total this column" answered "there is no total in the document".
        issues.append(Issue("no_total", NO_TOTAL_ISSUE))
    if not issues:
        issues += _order_issues(answer, question)
    # Sent back to be computed only when it can be: the tool is on offer, it
    # did not fail this turn, and the whole sheet is there to compute over.
    if not issues and can_compute and not turn.errored and not any(sheet.table.truncated for sheet in sheets):
        rows_named = any(
            key in sheet.rows for sheet in sheets for key, _s, _e in _labels_in(question, sheet.labels)
        )  # "How many hours did T-0010 take?": one row looked up, nothing to compute.
        asked = _ASKS_COMPUTED.search(question) and not _ASKS_WHETHER.search(question) \
            and not _ELSEWHERE.search(question) and not rows_named
        breakdown = any(_breakdown(answer, sheet, keyed) for sheet in sheets for keyed in sheet.groups.values())
        known = read_tools([*tool_outputs, *earlier_tool_outputs])
        if (asked or breakdown) and _answers_from_the_sheet(answer, sheets, known):
            issues.append(Issue("compute", COMPUTE_ISSUE))
    return _unique(issues)


def _unique(issues: list[Issue]) -> list[Issue]:
    seen: set[str] = set()
    out = []
    for issue in issues:
        if issue.text not in seen:
            seen.add(issue.text)
            out.append(issue)
    return out


RETRY_INSTRUCTION = (
    "Your reply needs checking against the attached spreadsheet:\n{issues}\n"
    "Do not count, add up or rank cells by reading them: call query_table (aggregate with "
    "group_by for a breakdown or ranking, sort or top_n for the highest or lowest rows, filters "
    "for a subset) and state the figures it returns, with what they cover. If a figure of yours "
    "is for something other than what is described above (a subset of the rows, another column, "
    "a figure from another document), compute it with query_table or say where it comes from. "
    "Correct every item listed and anything in the reply that depends on it, then return the "
    "complete revised reply. Do not repeat your previous reply."
)

NOTE_HEADING = "**Check this against the spreadsheet.**"


def _bullets(issues: list[Issue]) -> str:
    lines = [f"- {issue.text}" for issue in issues[:_SHOWN]]
    if len(issues) > _SHOWN:
        lines.append(f"- …and {len(issues) - _SHOWN} more.")
    return "\n".join(lines)


def table_claims_note(answer: str, tables: list[st.Table], *, user_message: str = "",
                      tool_outputs: Iterable[tuple[str, str]] = (), earlier_messages: Iterable[str] = (),
                      other_sources: bool = False, cache: dict | None = None) -> str:
    """A note for under a reply that still contradicts the whole column; "" if
    none. Only a claim recomputed over every row, with nothing that could
    narrow it, is ever printed: when in doubt there is no note."""
    issues = [
        issue for issue in table_claim_issues(
            answer, tables, user_message=user_message, tool_outputs=tool_outputs,
            earlier_messages=earlier_messages, other_sources=other_sources, cache=cache,
        ) if issue.notable
    ]
    if not issues:
        return ""
    return f"\n\n{NOTE_HEADING}\n{_bullets(issues)}"


def ranking_note(answer: str, documents: Iterable[Any] = (), file_attachments: Iterable[Any] = (), *,
                 deps: Any = None, user_message: str = "",
                 tool_outputs: Iterable[tuple[str, str]] = ()) -> str:
    """The note for a final reply, after the turn's one send-back did not fix it.

    It appears only when ``require_table_claims`` sent this turn's reply back
    and the reply as delivered still makes the claim; it reads the same
    tables and the same context the validator read (kept on ``deps``), so
    the two cannot disagree. *documents* and *file_attachments* are not read:
    kept so callers need not change.
    """
    context = getattr(deps, "table_cache", None)
    if not answer or not isinstance(context, dict) or not getattr(deps, "table_claims_retry_used", False):
        return ""
    held = context.get("claims:context")
    if not isinstance(held, dict):
        return ""
    try:
        return table_claims_note(
            answer, held["tables"], user_message=user_message or held["question"], tool_outputs=tool_outputs,
            earlier_messages=held["earlier_messages"], other_sources=held["other_sources"], cache=context,
        )
    except Exception:  # A check must never cost the user their reply.
        logger.warning("Spreadsheet claims note failed; reply left as written", exc_info=True)
        return ""


def _turn_messages(ctx: RunContext["AgenticChatDeps"]) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[str]]:
    """(this turn's tool results, earlier turns' tool results, earlier user messages)."""
    from pydantic_ai.messages import ToolReturnPart, UserPromptPart

    messages = list(ctx.messages or [])
    start = 0
    for index, message in enumerate(messages):
        if any(isinstance(part, UserPromptPart) for part in getattr(message, "parts", ())):
            start = index
    now: list[tuple[str, str]] = []
    before: list[tuple[str, str]] = []
    earlier: list[str] = []
    for index, message in enumerate(messages):
        for part in getattr(message, "parts", ()):
            if isinstance(part, ToolReturnPart):
                content = part.content
                text = content if isinstance(content, str) else json.dumps(content, default=str)
                (now if index >= start else before).append((part.tool_name or "", text))
            elif isinstance(part, UserPromptPart) and index < start:
                earlier.append(part.content if isinstance(part.content, str) else "(not text)")
    return now, before, earlier


async def _other_sources(deps: Any) -> bool:
    """Whether this turn has a source that is not a spreadsheet: a figure in
    the reply may then come from it."""
    from app.services.chat_table_tool import is_spreadsheet_document, is_spreadsheet_name

    if any(not is_spreadsheet_name(name) for name in getattr(deps, "attachment_names", None) or []):
        return True
    if getattr(deps, "active_kb_uuid", None):
        return True
    uuids = list(dict.fromkeys([*(getattr(deps, "context_document_uuids", None) or []),
                                *(getattr(deps, "documents_read", None) or [])]))
    if not uuids:
        return False
    from app.models.document import SmartDocument

    docs = await SmartDocument.find({"uuid": {"$in": uuids[:20]}}).to_list()
    return len(docs) != len(uuids) or any(not is_spreadsheet_document(doc) for doc in docs)


async def require_table_claims(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Output validator: send back, once per turn, a total, count or ranking
    that this turn's tool results or the spreadsheet's rows contradict, or
    that was given without computing it."""
    deps = ctx.deps
    if ctx.partial_output or deps is None or getattr(deps, "table_claims_retry_used", False):
        return output
    if not isinstance(output, str) or not (
        re.search(r"\d", output) or _SUPERLATIVE.search(output) or _NO_TOTAL.search(output)
    ):
        return output
    from app.services.answer_sources import retry_budget_spent
    from app.services.chat_table_tool import _cache, turn_tables

    try:
        tables = await turn_tables(deps)
        if not tables:
            return output
        now, before, earlier = _turn_messages(ctx)
        question = getattr(deps, "user_message", "") or ""
        other = await _other_sources(deps)
        cache = _cache(deps)
        # Kept for ranking_note: the delivered reply is judged on what this judged.
        cache["claims:context"] = {"tables": tables, "question": question, "earlier_messages": earlier,
                                   "other_sources": other}
        # Off the event loop: building a large sheet's labels takes a moment.
        issues = await asyncio.to_thread(
            table_claim_issues, output, tables, user_message=question, tool_outputs=now,
            earlier_tool_outputs=before, earlier_messages=earlier, other_sources=other, cache=cache,
            can_compute=_tool_on_offer(ctx),
        )
        spent = retry_budget_spent(ctx)
    except Exception:  # A check must never cost the user their reply.
        logger.warning("Spreadsheet claim check failed; reply left as written", exc_info=True)
        return output
    if not issues or spent:
        # With the turn's send-backs used up the model would never see this
        # one, so the flag stays down and no note is added to the reply.
        return output
    deps.table_claims_retry_used = True
    raise ModelRetry(RETRY_INSTRUCTION.format(issues=_bullets(issues)))


def _tool_on_offer(ctx: RunContext["AgenticChatDeps"]) -> bool:
    """Whether the model can call ``query_table`` this turn: registered, not
    switched off in Assistant settings, and not a turn that forbids tools."""
    from app.services.assistant_capabilities import no_tools_requested, tool_is_off

    deps = ctx.deps
    if tool_is_off("query_table", getattr(deps, "capabilities_off", None)):
        return False
    if no_tools_requested(getattr(deps, "user_message", "") or ""):
        return False
    tools = getattr(getattr(ctx, "tool_manager", None), "tools", None)
    return not isinstance(tools, dict) or "query_table" in tools
