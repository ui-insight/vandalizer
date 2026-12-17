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
_QUALIFIED = re.compile(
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
)
# A figure the sentence takes from somewhere other than the sheet, or supposes.
_ELSEWHERE = re.compile(
    r"\b(?:pdf|letter|policy|memo|notice|agreement|contract|proposal|guidance|solicitation|document|"
    r"page|p\.|states?|stated|says|said|according|per\s+the|caps?|capped|limit|ceiling|commitment|"
    r"obligat\w*|request\w*|budgeted)\b",
    re.I,
)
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
    r"\b(?:total|totals|sum|add\s+up|adds\s+up|tally|how\s+many|count|counts|number\s+of|average|mean|"
    r"rank\w*|top\s+\d+|top\s+(?:two|three|four|five|ten)|highest|lowest|largest|smallest|biggest|"
    r"most|least|fewest|maximum|minimum|breakdown|break\s+down)\b",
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
        return False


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
            for index, cell in enumerate(cells):
                if index <= label_column or header[index] in _RANK_HEADERS:
                    continue
                found = figures(cell)
                if len(found) == 1 and _FIGURE.sub("", cell).strip(" ()~≈") in ("", "-"):
                    stated.append(found[0])
            if stated:
                items.append(Item(_phrase(cells[label_column]), stated, " | ".join(cells), table=True))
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
class Ranking:
    """One ordering a tool returned: groups by their result, or rows by a column."""

    what: str  # the result's own description of itself
    column: str  # phrase of the column measured, "" for a count of rows
    order: list[tuple[str, Decimal, str]]  # (label key, value, label as written), best first as returned
    highest_first: bool
    complete: bool  # every group or row is listed


@dataclass
class Computed:
    """An ungrouped aggregate: one figure for a column."""

    function: str
    column: str
    value: Decimal
    shown: str
    what: str


@dataclass
class Turn:
    """What ``query_table`` and ``calculate`` returned this turn."""

    computed: bool = False  # an aggregate or a sort ran
    numbers: set[Decimal] = field(default_factory=set)  # every number in any result
    bound: dict[str, set[Decimal]] = field(default_factory=dict)  # a label's own figures
    primary: dict[str, list[tuple[Decimal, str, str]]] = field(default_factory=dict)  # label → (value, shown, what)
    names: dict[str, str] = field(default_factory=dict)
    rankings: list[Ranking] = field(default_factory=list)
    totals: list[Computed] = field(default_factory=list)
    _derived: set[Decimal] | None = None

    def explains(self, stated: Stated, key: str | None = None) -> bool:
        """Whether a tool result accounts for *stated*: a number it returned
        (for *key*, not one that belongs to another label), or the sum,
        difference or quotient of two it returned."""
        own = self.bound.get(key, set()) if key else set()
        if any(stated.matches(v, scaled=True) for v in own):
            return True
        others: set[Decimal] = set()
        if key:
            for label, values in self.bound.items():
                if label != key:
                    others |= values
            others -= own
        if any(stated.matches(v, scaled=True) for v in self.numbers - others):
            return True
        if self._derived is None:
            base = sorted({v for values in self.primary.values() for v, _s, _w in values}
                          | {t.value for t in self.totals})[:60]
            derived: set[Decimal] = set()
            for first in base:
                for second in base:
                    derived.add(first + second)
                    derived.add(first - second)
            self._derived = derived
        if any(stated.matches(v) for v in self._derived):
            return True
        for top in own:
            for bottom in own:
                if bottom and stated.matches(top / bottom):
                    return True
        return False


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
        if not isinstance(parsed, dict) or parsed.get("error"):
            continue
        _walk_numbers(parsed, turn.numbers)
        if name != "query_table":
            continue
        operation = parsed.get("operation")
        what = str(parsed.get("description") or "").split(";")[0].rstrip(".")
        if operation == "aggregate":
            turn.computed = True
            function = str(parsed.get("function") or "")
            column = _phrase(str(parsed.get("column") or ""))
            groups = [g for g in parsed.get("groups") or [] if isinstance(g, dict)]
            if not groups:
                value = _decimal(parsed.get("value"))
                if value is not None:
                    turn.totals.append(Computed(function, column, value, str(parsed.get("result")), what))
                continue
            order: list[tuple[str, Decimal, str]] = []
            for group in groups:
                label = str(group.get("group") or "")
                key = _phrase(label)
                value = _decimal(group.get("value"))
                if not key or value is None:
                    continue
                turn.names.setdefault(key, label)
                turn.bound.setdefault(key, set()).update(
                    n for n in (value, _decimal(group.get("rows"))) if n is not None)
                turn.primary.setdefault(key, []).append((value, str(group.get("result")), what))
                order.append((key, value, label))
            turn.rankings.append(Ranking(
                what, "" if function == "count" and not column else column, order,
                parsed.get("ranked") != "lowest first", not parsed.get("groups_omitted"),
            ))
        elif operation == "sort":
            turn.computed = True
            sorted_by = str(parsed.get("sorted_by") or "")
            order = []
            for row in parsed.get("rows") or []:
                values = row.get("values") if isinstance(row, dict) else None
                if not isinstance(values, dict):
                    continue
                numbers = {n for n in (_decimal(v) for v in values.values()) if n is not None}
                ranked = _decimal(values.get(sorted_by))
                for column_name, cell in values.items():
                    if column_name == sorted_by or _decimal(cell) is not None:
                        continue
                    key = _phrase(str(cell))
                    if not key or key.isdigit():
                        continue
                    turn.names.setdefault(key, str(cell))
                    turn.bound.setdefault(key, set()).update(numbers)
                    if ranked is not None:
                        turn.primary.setdefault(key, []).append((ranked, str(values.get(sorted_by)), what))
                        order.append((key, ranked, str(cell)))
            turn.rankings.append(Ranking(
                what, _phrase(sorted_by), order, parsed.get("order") != "lowest first", not parsed.get("rows_omitted"),
            ))
    return turn


def _tool_issues(answer: str, turn: Turn) -> list[Issue]:
    """Where the reply and this turn's ``query_table`` results disagree."""
    issues: list[Issue] = []
    # A breakdown: lines that each give a figure for a label the tool reported on.
    items = [item for item in _items(answer, turn.primary) if item.key in turn.primary]
    if len({item.key for item in items}) >= 2:
        for item in items:
            if any(turn.explains(stated, item.key) for stated in item.stated):
                continue  # The line carries something the tool returned for this label.
            value, shown, what = turn.primary[item.key][0]
            issues.append(Issue("tool_figure", (
                f"“{item.line[:120]}”: {item.stated[0].text} is not a figure query_table returned for "
                f"{turn.names.get(item.key, item.key)} this turn. It returned {shown} ({what})."
            )))
    # A total (or count, or average) the tool computed, stated differently.
    stated_all = figures(_clean(answer))
    for total in turn.totals:
        if any(f.matches(total.value, scaled=True) for f in stated_all):
            continue
        words = {"sum": _TOTAL_WORDS, "mean": _MEAN_WORDS, "count": _COUNT_WORDS}.get(total.function)
        if words is None:
            continue
        rivals = [t for t in turn.totals if t.function == total.function and t is not total]
        for sentence in _sentences(answer):
            if not words.search(sentence) or _QUALIFIED.search(sentence) or _ELSEWHERE.search(sentence):
                continue
            if rivals and (not total.column or f" {total.column} " not in f" {_phrase(sentence)} "):
                continue
            # "…totals $X across 400 awards": the 400 is the tool's, the $X is not.
            loose = [f for f in figures(sentence) if not turn.explains(f)]
            if len(loose) != 1:
                continue
            issues.append(Issue("tool_figure", (
                f"“{sentence[:120]}”: the reply gives {loose[0].text}; query_table returned "
                f"{total.shown} ({total.what})."
            )))
            break
    # A sentence about one label that gives the figure the tool returned for another.
    for sentence in _sentences(answer):
        if _LIST_MARKER.match(sentence.strip()) or _QUALIFIED.search(sentence) or _COMPARED.search(sentence):
            continue
        named = {key for key, _s, _e in _labels_in(sentence, turn.primary)}
        found = figures(_clean(sentence))
        if len(named) != 1 or len(found) != 1:
            continue
        key, stated = next(iter(named)), found[0]
        if turn.explains(stated, key) or any(item.key == key for item in items):
            continue
        owner = next((other for other, values in turn.bound.items()
                      if other != key and other in turn.primary and any(stated.matches(v) for v in values)), None)
        if owner is not None:
            value, shown, what = turn.primary[key][0]
            issues.append(Issue("tool_figure", (
                f"“{sentence[:120]}”: {stated.text} is what query_table returned for "
                f"{turn.names.get(owner, owner)}, not {turn.names.get(key, key)}. For "
                f"{turn.names.get(key, key)} it returned {shown} ({what})."
            )))
    # "X has the highest…": X is not first in any ranking the tool returned.
    for sentence in _sentences(answer):
        for clause in _CLAUSE_BREAK.split(sentence):
            word = _SUPERLATIVE.search(clause)
            if not word or _QUALIFIED.search(clause):
                continue
            named = {key for key, _s, _e in _labels_in(clause, turn.primary)}
            if len(named) != 1:
                continue
            key = next(iter(named))
            wants_max = bool(word["max"])
            verdicts: list[tuple[bool, Ranking]] = []
            for ranking in turn.rankings:
                position = next((i for i, (k, _v, _n) in enumerate(ranking.order) if k == key), None)
                if position is None:
                    continue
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
                    f"{turn.names.get(key, key)}."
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
            columns = sheet.named_columns(clause) or asked_columns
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
) -> list[Issue]:
    """What in *answer* the spreadsheet, or this turn's tool results, contradict.

    ``tool_outputs`` are this turn's (name, text) results; ``earlier_tool_outputs``
    those of earlier turns, which explain a figure repeated from them.
    ``other_sources`` says a document that is not a spreadsheet is attached,
    so a figure may come from it. ``earlier_messages`` are the user's earlier
    turns: one of them may have narrowed the rows.
    """
    if not answer or not tables:
        return []
    question = user_message or ""
    turn = read_tools(tool_outputs)
    if turn.computed:
        # The tool ran: hold the reply to what it returned, and to nothing else.
        return _unique(_tool_issues(answer, turn) or _order_issues(answer, question))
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
    if not issues:
        asked = _ASKS_COMPUTED.search(question) and not _ASKS_WHETHER.search(question) \
            and not _ELSEWHERE.search(question)
        breakdown = any(
            len({item.key for item in _items(answer, keyed)}) >= 2
            for sheet in sheets for keyed in sheet.groups.values()
        )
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
        )
    except Exception:  # A check must never cost the user their reply.
        logger.warning("Spreadsheet claim check failed; reply left as written", exc_info=True)
        return output
    if not issues:
        return output
    deps.table_claims_retry_used = True
    raise ModelRetry(RETRY_INSTRUCTION.format(issues=_bullets(issues)))
