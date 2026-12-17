"""Check a reply's totals, counts and "highest/lowest" claims against the spreadsheet.

Feedback (#1290): asked which unit had the highest total, chat named the unit
with the second-highest. Its total was the real one from that unit's row, so
every figure check passed: only the word "highest" was wrong. Feedback (#1291):
a column total and the row counts of four categories were wrong, and counts
are not figures any other check reads.

This check recomputes from the parsed sheet (``spreadsheet_tables``):

- **Highest / lowest.** "X has the highest Total, $N": X is a row label or a
  category, N picks the column (the one whose cell in X's row is N), and X is
  held against that column's real maximum or minimum.
- **A breakdown.** A list or table giving a figure for each of several
  categories (or rows): the figures that match fix what is being stated (rows
  counted, a column summed); one that then doesn't match is wrong.
- **A column total**, and a reply that says the sheet has no total when the
  user asked for one.

A reply that fails is sent back once with the correct figures
(``require_table_claims``). A "highest" that is still wrong is noted under the
answer (``table_claims_note``).

Firing on a correct answer is worse than missing a wrong one, so a claim is
only judged when it maps to one column or group without guessing: exact label
matches, one named entity, no "second highest", no "among the Research
units", and any figure a tool returned this turn is taken as computed.
"""

from __future__ import annotations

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

Metric = tuple[str, ...]  # ("count",) | ("sum", column) | ("mean", column) | ("cell", column) | …

_SCALES = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "mm": 1_000_000, "million": 1_000_000,
           "b": 1_000_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000}
_FIGURE = re.compile(
    r"(?<![\w.,/#-])(?P<money>[$€£]\s?)?(?P<whole>\d{1,3}(?:,\d{3})+|\d+)(?P<fraction>\.\d+)?"
    r"(?:\s?(?P<scale>thousand|million|billion|mm|bn|k|m|b)\b)?(?P<percent>\s?%|\s?per\s?cent\b)?"
    r"(?!\w|[.,/]\d|-\d)",
    re.I,
)
_HEDGE = re.compile(
    r"(?:~|≈|\b(?:about|around|approximately|approx\.?|roughly|nearly|almost|over|under|"
    r"more than|less than|fewer than|at least|at most|up to|some|circa))\s*$", re.I,
)
# "row 12", "page 3", "top 5": a position, not a quantity from the sheet.
_POSITION = re.compile(r"\b(?:rows?|lines?|pages?|p\.|steps?|top|bottom|first|last|column|sheet|year|fy)\s*$", re.I)
# "ahead by $5,750", "a gap of 12": a difference between two rows, not a row's figure.
_RELATIVE = re.compile(r"(?:\b(?:by|gap\s+of|difference\s+of|margin\s+of|plus|minus)|[+±])\s*$", re.I)
_COMPARED = re.compile(
    r"\b(?:higher|lower|more|less|fewer|greater|smaller|larger|behind|ahead|difference|gap|than|versus|vs)\b", re.I,
)
_LIST_MARKER = re.compile(r"^\s*(?:(?P<ordered>\d{1,3}[.)])|[-*•+]|#{1,6})\s+")

_MAX_WORDS = (
    r"highest|largest|biggest|greatest|maximum|top[- ]ranked|ranks?\s+first|ranked\s+first|"
    r"the\s+most(?!\s+(?:recent|likely|important|notable|significant|part|of)\b)"
)
_MIN_WORDS = r"lowest|smallest|fewest|minimum|bottom[- ]ranked|ranks?\s+last|ranked\s+last|the\s+least"
_SUPERLATIVE = re.compile(rf"\b(?:(?P<max>{_MAX_WORDS})|(?P<min>{_MIN_WORDS}))\b", re.I)
_CLAUSE_BREAK = re.compile(
    r";|\b(?:followed\s+by|while|whereas|ahead\s+of|then|versus|vs\.?|compared\s+(?:to|with)|but|than)\b", re.I,
)
# Wording that makes "highest" something other than "the maximum of the whole column".
_QUALIFIED = re.compile(
    r"\b(?:second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th)|next|runner|"
    r"one\s+of|among|amongst|within|not|never|no\s+longer|except|excluding|other\s+than|besides|"
    r"apart\s+from|aside\s+from|after|if|would|could|might|may|per|average|avg|mean|median|increase\w*|"
    r"decrease\w*|growth|change\w*|rate|ratio|share|percent\w*|combined|together|both|each|every|"
    r"single|individual|tied?|ties|last|previous|prior|formerly|historically|projected|expected|"
    r"estimated|budgeted|its|their|own|peak\w*|record|ever|years?|months?|quarters?|periods?)\b|n't|n’t",
    re.I,
)
# Wording that narrows the rows a figure covers.
_FILTERED = re.compile(
    r"\b(?:where|only|excluding|except|other\s+than|over|under|above|below|greater|less|more\s+than|"
    r"fewer\s+than|at\s+least|at\s+most|between|before|after|since|during|whose|unique|distinct|"
    r"different|january|february|march|april|june|july|august|september|october|november|december|"
    r"q[1-4]|fy\s?\d{2,4}|(?:19|20)\d\d)\b",
    re.I,
)
# A total of some of the rows: "the first 50 rows total…", "the rows shown".
_SUBSET = re.compile(
    r"\b(?:first|last|top|bottom|these|those|shown|above|listed|selected|sample|remaining|rest|subset|"
    r"partial|so\s+far|visible|excerpt|some|several|two|three|four|five|six|seven|eight|nine|ten)\b", re.I,
)
_AVERAGE = re.compile(r"\b(?:average|avg|mean)\b", re.I)
_OTHER_STAT = re.compile(
    r"\b(?:median|max\w*|min\w*|highest|lowest|largest|smallest|range|per|rate|ratio|share|percent\w*|"
    r"change\w*|difference|variance|increase\w*|decrease\w*|growth|remaining|balance|cumulative|running|"
    r"thousands?|millions?|billions?|000s|projected|adjusted|estimated|net|after|before)\b|%",
    re.I,
)
_COUNT_WORDS = re.compile(
    r"\b(?:counts?|how\s+many|number\s+of|rows?|records?|entries|instances|occurrences|frequency|tally)\b|#",
    re.I,
)
_MOST_ROWS = re.compile(
    r"\bmost\s+(?:rows|records|entries|items|instances|occurrences|common|frequent)\b|"
    r"\b(?:largest|highest|greatest|smallest|lowest|fewest)\s+(?:number|count)\b|\bfewest\s+(?:rows|records|entries|items)\b",
    re.I,
)
_TOTAL_WORDS = re.compile(r"\b(?:grand\s+total|totals?|sum|sums|adds?\s+up\s+to|altogether|in\s+all)\b", re.I)
_ASKS_TOTAL = re.compile(r"\b(?:total|sum|add\s+up|adds\s+up|tally)\b", re.I)
_NO_TOTAL = re.compile(
    r"\b(?:there\s+is|there's|contains?|includes?|has|have|shows?|lists?|provides?|states?|with)\s+no\s+"
    r"(?:\w+\s+){0,3}?(?:totals?|sum)\b"
    r"|\b(?:does\s+not|doesn't|doesn’t|do\s+not|don't|don’t)\s+(?:\w+\s+){0,2}?"
    r"(?:include|contain|have|show|list|provide|state|give)\s+(?:a|an|any|the)?\s*(?:\w+\s+){0,3}?(?:totals?|sum)\b"
    r"|\btotal\s+(?:row\s+)?(?:is|was)\s+not\s+(?:stated|provided|given|listed|included|present|shown)\b"
    r"|\bno\s+(?:grand\s+)?total\s+(?:row\s+)?(?:is|was|appears)\b",
    re.I,
)
_RANKED_REQUEST = re.compile(r"\b(?:rank\w*|order\w*|sort\w*|highest\s+to\s+lowest|lowest\s+to\s+highest|top|descending|ascending)\b", re.I)
_OVERALL_LABELS = frozenset({"total", "grand total", "overall", "overall total", "all", "sum", "totals", "all categories"})
_VAGUE_LABELS = frozenset({
    "other", "others", "misc", "miscellaneous", "total", "yes", "no", "none", "all", "n a", "unknown",
    "tbd", "new", "open", "closed", "active", "true", "false", "high", "low", "medium",
})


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

    def matches(self, actual: Decimal | None) -> bool:
        if actual is None:
            return False
        difference = abs(self.value - actual)
        if difference <= self.tolerance or difference < self.unit:
            return True
        return self.hedged and difference * 40 <= abs(actual)


def figures(text: str, skip: Iterable[tuple[int, int]] = ()) -> list[Stated]:
    """The quantities a piece of reply text states: not percentages, years,
    ordinals, "row 12", or digits inside a label (*skip* spans)."""
    spans = list(skip)
    found: list[Stated] = []
    for match in _FIGURE.finditer(text):
        if match["percent"] or any(start < match.end() and match.start() < end for start, end in spans):
            continue
        before = text[: match.start()]
        whole, fraction, scale = match["whole"], match["fraction"] or "", match["scale"]
        if scale and scale.lower() in ("m", "b", "k") and not match["money"] and " " in match.group(0).strip():
            continue  # "12 m": a unit of length or a stray letter, not millions.
        try:
            value = Decimal(whole.replace(",", "") + fraction)
        except InvalidOperation:
            continue
        if not match["money"] and not scale and not fraction and "," not in whole and 1900 <= value <= 2100:
            continue
        if (not match["money"] and _POSITION.search(before)) or _RELATIVE.search(before):
            continue
        places = len(fraction) - 1 if fraction else 0
        if scale:
            factor = Decimal(_SCALES[scale.lower()])
            value, tolerance, unit = value * factor, factor / (Decimal(10) ** places) / 2, Decimal(1)
        else:
            tolerance, unit = Decimal(0), Decimal(1) / (Decimal(10) ** places)
        found.append(Stated(value, tolerance, unit, match.group(0).strip(), match.start(), match.end(),
                            hedged=bool(_HEDGE.search(before)), money=bool(match["money"])))
    return found


# ---------------------------------------------------------------------------
# What the sheet says
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Entity:
    kind: str  # "row" | "group" | "all"
    facts: "Facts"
    column: int = -1  # the label or group column
    key: str = ""
    row: int = -1  # index into the table's grid, for a row

    @property
    def name(self) -> str:
        if self.kind == "all":
            return "Total"
        return self.facts.names.get((self.column, self.key), self.key)


class Facts:
    """One table's row labels, categories and the figures each can be held to."""

    def __init__(self, table: st.Table) -> None:
        self.table = table
        self.indexes = table.data_indexes()
        width = len(table.columns)
        types = [table.column_type(c) for c in range(width)]
        self.numeric = [c for c in range(width) if types[c] == "number"]
        self.names: dict[tuple[int, str], str] = {}
        self.entities: dict[str, Entity] = {}
        self.group_columns: list[int] = []
        self.label_columns: list[int] = []
        self.members: dict[int, dict[str, list[int]]] = {}
        self._stats: dict[tuple[int, str], dict[Metric, Decimal]] = {}
        dead: set[str] = set()
        for column in range(width):
            if types[column] not in ("text", "mixed"):
                continue
            values = table.values(column)
            keyed: dict[str, list[int]] = {}
            raw: set[str] = set()
            for index in self.indexes:
                if values[index].kind == "text":
                    key = _phrase(values[index].text)
                    if key:
                        keyed.setdefault(key, []).append(index)
                        raw.add(st.norm(values[index].text))
                        self.names.setdefault((column, key), values[index].text)
            filled = sum(len(rows) for rows in keyed.values())
            if filled < 2 or len(raw) != len(keyed):
                continue
            if len(keyed) == filled:
                self.label_columns.append(column)
                kind = "row"
            elif 2 <= len(keyed) <= MAX_GROUP_VALUES:
                self.group_columns.append(column)
                self.members[column] = keyed
                kind = "group"
            else:
                continue
            for key, rows in keyed.items():
                if key.isdigit():
                    continue
                if key in self.entities or key in dead:
                    dead.add(key)
                    self.entities.pop(key, None)
                    continue
                self.entities[key] = Entity(kind, self, column, key, rows[0] if kind == "row" else -1)
        self.header_keys = {
            _phrase(table.columns[c]): c for c in self.numeric if _phrase(table.columns[c])
        }

    def _aggregate(self, rows: list[int]) -> dict[Metric, Decimal]:
        out: dict[Metric, Decimal] = {("count",): Decimal(len(rows))}
        for column in self.numeric:
            values = self.table.values(column)
            numbers = [n for n in (values[i].number for i in rows if values[i].kind == "number") if n is not None]
            if not numbers:
                continue
            total = sum(numbers, Decimal(0))
            out[("sum", str(column))] = total
            out[("mean", str(column))] = total / Decimal(len(numbers))
            out[("min", str(column))] = min(numbers)
            out[("max", str(column))] = max(numbers)
            out[("filled", str(column))] = Decimal(len(numbers))
        return out

    def metrics(self, entity: Entity) -> dict[Metric, Decimal]:
        """Every figure the sheet gives for *entity*."""
        cache_key = (entity.column, f"{entity.kind}:{entity.key}")
        if cache_key in self._stats:
            return self._stats[cache_key]
        out: dict[Metric, Decimal]
        if entity.kind == "row":
            out = {}
            for column in range(len(self.table.columns)):
                value = self.table.values(column)[entity.row]
                if value.kind == "number" and value.number is not None:
                    out[("cell", str(column))] = value.number
        elif entity.kind == "group":
            rows = self.members[entity.column][entity.key]
            out = self._aggregate(rows)
            for column in self.group_columns + self.label_columns:
                if column != entity.column:
                    values = self.table.values(column)
                    out[("distinct", str(column))] = Decimal(len({values[i].text for i in rows if values[i].kind != "blank"}))
        else:
            out = self._aggregate(self.indexes)
            for column, keyed in self.members.items():
                out[("distinct", str(column))] = Decimal(len(keyed))
        self._stats[cache_key] = out
        return out

    def peers(self, entity: Entity) -> list[Entity]:
        if entity.kind == "group":
            return [Entity("group", self, entity.column, key) for key in self.members[entity.column]]
        if entity.kind == "row":
            values = self.table.values(entity.column)
            return [
                Entity("row", self, entity.column, _phrase(values[i].text), i)
                for i in self.indexes if values[i].kind == "text" and _phrase(values[i].text)
            ]
        return [entity]

    def metric_name(self, metric: Metric) -> str:
        if metric[0] == "count":
            return "row count"
        column = self.table.columns[int(metric[1])]
        return {"sum": f"total {column}", "mean": f"average {column}", "cell": column}.get(metric[0], column)

    def unit(self, metric: Metric) -> str:
        if metric[0] == "count":
            return ""
        column = int(metric[1])
        return st._column_unit(self.table.values(column), self.indexes)[0]

    def show(self, metric: Metric, value: Decimal) -> str:
        if metric[0] == "mean":
            value = st._rounded(value, self.unit(metric))
        return st.shown(value, self.unit(metric))


# ---------------------------------------------------------------------------
# Reading the reply
# ---------------------------------------------------------------------------

_WORD = re.compile(r"[A-Za-z0-9&]+")


@dataclass
class Named:
    entity: Entity
    start: int
    end: int


def _named_entities(text: str, facts_list: list[Facts], *, at_start: bool = False,
                    lenient: bool = False) -> list[Named] | None:
    """The row labels and categories *text* names, longest match first.

    None when a phrase names two different things (a label in two sheets):
    which one is meant can't be told. With ``at_start``, only a label that
    opens the text (a list item or table cell) is read. ``lenient`` also
    reads a label written in lower case or a common word ("active"): right
    for asking whether a question narrows the rows, wrong for deciding
    which row a claim is about.
    """
    words = [(m.group(0).lower(), m.start(), m.end()) for m in _WORD.finditer(text)]
    found: list[Named] = []
    position = 0
    while position < len(words):
        matched = None
        for size in range(min(_NGRAM, len(words) - position), 0, -1):
            key = " ".join(w for w, _s, _e in words[position:position + size])
            hits = [facts.entities[key] for facts in facts_list if key in facts.entities]
            if not hits:
                continue
            start, end = words[position][1], words[position + size - 1][2]
            if not at_start and not lenient:
                if key in _VAGUE_LABELS or len(key) < 2:
                    continue
                original = text[start:end]
                if original.islower() and not hits[0].name.islower():
                    continue  # "research" in a sentence is not the category "Research".
            if len(hits) > 1:
                return None
            matched = Named(hits[0], start, end)
            position += size
            break
        if at_start:
            return [matched] if matched else []
        if matched:
            found.append(matched)
        else:
            position += 1
    return found


def _named_headers(text: str, facts: Facts) -> list[int]:
    """The numeric columns whose header *text* names, longest header winning."""
    lowered = f" {_phrase(text)} "
    hits = [(key, column) for key, column in facts.header_keys.items() if f" {key} " in lowered]
    return [
        column for key, column in hits
        if not any(other != key and f" {key} " in f" {other} " for other, _c in hits)
    ]


@dataclass
class Item:
    entity: Entity
    stated: dict[int, Stated]  # by role: the table column, or the figure's position on the line
    context: dict[int, str]  # by role: the wording that says what the figure is
    line: str
    ordered: bool = False
    marked: bool = False


@dataclass
class Block:
    items: list[Item] = field(default_factory=list)
    intro: str = ""
    ranked: bool = False
    table: bool = False


def _clean(line: str) -> str:
    return re.sub(r"[*`_]", "", line)


def _overall(text: str) -> bool:
    return _phrase(re.split(r"[:(—–|]| - ", text, maxsplit=1)[0]) in _OVERALL_LABELS


def _line_item(line: str, facts_list: list[Facts]) -> Item | None:
    marker = _LIST_MARKER.match(line)
    body = _clean(line[marker.end():] if marker else line)
    body = re.split(r"(?<=[a-z\d)%])[.!?]\s+(?=[A-Z])", body, maxsplit=1)[0]
    named = _named_entities(body, facts_list, at_start=True)
    if named is None:
        return None
    if named:
        entity, label_end = named[0].entity, named[0].end
    elif _overall(body):
        entity, label_end = Entity("all", facts_list[0]), len(re.split(r"[:(—–]| - ", body, maxsplit=1)[0])
    else:
        return None
    rest = body[label_end:]
    if _COMPARED.search(rest):
        return None  # "Biology has the higher total by $5,750": a comparison, not Biology's figure.
    if not marker and not re.match(r"\s*(?:[:—–(=]|-\s)", rest):
        return None  # A sentence that happens to open with a label.
    stated = figures(rest)
    if not stated:
        return None
    context = re.sub(r"\s+", " ", _FIGURE.sub(" ", rest))
    return Item(entity, dict(enumerate(stated)), {i: context for i in range(len(stated))}, line,
                ordered=bool(marker and marker["ordered"]), marked=bool(marker))


def _blocks(answer: str, facts_list: list[Facts]) -> list[Block]:
    """Runs of list lines, and reply tables, that give figures by label."""
    blocks: list[Block] = []
    current = Block()
    intro = ""
    gap = False
    for line in [*answer.splitlines(), "|"]:
        stripped = line.strip()
        if stripped.startswith("|"):
            if current.items:
                blocks.append(current)
                current = Block()
            continue
        if not stripped:
            gap = True
            continue
        item = _line_item(stripped, facts_list)
        # A blank line inside a bulleted list is still the list; anything
        # else after a blank line, or a change of list style, starts anew.
        if item and current.items and (
            item.marked != current.items[0].marked or (gap and not item.marked)
        ):
            blocks.append(current)
            current = Block()
        gap = False
        if item:
            if not current.items:
                current.intro = intro
            current.items.append(item)
            continue
        if current.items:
            blocks.append(current)
            current = Block()
        intro = stripped
    for table in _pipe_tables(answer):
        if len(table) < 3:
            continue
        header = [_clean(c) for c in table[0]]
        block = Block(table=True, ranked=any(
            h.strip() == "#" or _phrase(h) in ("rank", "ranking", "no", "position", "place") for h in header[:2]))
        for row in table[1:]:
            if len(row) != len(header):
                continue
            cells = [_clean(c) for c in row]
            entity = None
            label_column = -1
            for index, cell in enumerate(cells[:3]):
                named = _named_entities(cell, facts_list, at_start=True)
                if named is None:
                    break
                if named and _phrase(cell) == named[0].entity.key:
                    entity, label_column = named[0].entity, index
                    break
                if _phrase(cell) in _OVERALL_LABELS:
                    entity, label_column = Entity("all", facts_list[0]), index
                    break
            if entity is None:
                continue
            stated: dict[int, Stated] = {}
            for index, cell in enumerate(cells):
                found = figures(cell)
                if index > label_column and len(found) == 1 and _FIGURE.sub("", cell).strip(" ()~≈") in ("", "-"):
                    stated[index] = found[0]
            if stated:
                block.items.append(Item(entity, stated, {i: header[i] for i in stated}, " | ".join(cells)))
        if block.items:
            blocks.append(block)
    return blocks


# ---------------------------------------------------------------------------
# What the tools returned this turn
# ---------------------------------------------------------------------------


@dataclass
class ToolFigures:
    """Numbers a tool computed: bound to the group or row they belong to, or free."""

    bound: dict[str, set[Decimal]] = field(default_factory=dict)
    free: set[Decimal] = field(default_factory=set)

    def explains(self, entity: Entity, stated: Stated) -> bool:
        return any(stated.matches(v) for v in self.free) or any(
            stated.matches(v) for v in self.bound.get(entity.key, ())
        )

    def belongs_to_another(self, entity: Entity, stated: Stated) -> str | None:
        if entity.key not in self.bound or any(stated.matches(v) for v in self.bound[entity.key]):
            return None
        for key, values in self.bound.items():
            if key != entity.key and any(stated.value == v for v in values):
                return key
        return None


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    parsed = st.parse_cell(str(value))
    return parsed.number if parsed.kind == "number" else None


def tool_figures(tool_outputs: Iterable[tuple[str, str]], user_message: str = "") -> ToolFigures:
    out = ToolFigures()
    out.free.update(f.value for f in figures(user_message or ""))
    for name, text in tool_outputs:
        if name not in ("query_table", "calculate"):
            continue
        try:
            parsed = json.loads(text)
        except ValueError:
            continue
        if not isinstance(parsed, dict):
            continue
        for step in parsed.get("steps") or []:
            number = _decimal(step.get("result")) if isinstance(step, dict) else None
            if number is not None:
                out.free.add(number)
        for key in ("value", "rows"):
            number = _decimal(parsed.get(key))
            if number is not None:
                out.free.add(number)
        overall = parsed.get("overall")
        if isinstance(overall, dict):
            out.free.update(n for n in (_decimal(overall.get("value")), _decimal(overall.get("rows"))) if n is not None)
        total_row = parsed.get("sheet_total_row")
        if isinstance(total_row, dict) and _decimal(total_row.get("value")) is not None:
            out.free.add(_decimal(total_row.get("value")) or Decimal(0))
        for group in parsed.get("groups") or []:
            if isinstance(group, dict):
                numbers = {n for n in (_decimal(group.get("value")), _decimal(group.get("rows"))) if n is not None}
                out.bound.setdefault(_phrase(str(group.get("group") or "")), set()).update(numbers)
        for row in parsed.get("rows") or [] if isinstance(parsed.get("rows"), list) else []:
            values = row.get("values") if isinstance(row, dict) else None
            if not isinstance(values, dict):
                continue
            numbers = {n for n in (_decimal(v) for v in values.values()) if n is not None}
            for value in values.values():
                if _decimal(value) is None and _phrase(str(value)):
                    out.bound.setdefault(_phrase(str(value)), set()).update(numbers)
    return out


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Issue:
    kind: str  # "superlative" | "figure" | "order" | "total" | "no_total"
    text: str


def _claimable(entity: Entity, metrics: dict[Metric, Decimal], *, average: bool = False) -> dict[Metric, Decimal]:
    """The figures a reply states for an entity as a matter of course: a row's
    cells; a category's row count and column sums (its averages when asked)."""
    wanted = ("cell",) if entity.kind == "row" else ("count", "sum", "mean") if average else ("count", "sum")
    return {m: v for m, v in metrics.items() if m[0] in wanted}


def _wording_metric(texts: list[str], entity: Entity) -> Metric | None:
    """What a figure is, from the words beside it: a named column, or a count."""
    facts = entity.facts
    for text in texts:
        if not text:
            continue
        headers = _named_headers(text, facts)
        if len(headers) > 1 or _OTHER_STAT.search(text):
            return None
        if len(headers) == 1:
            if entity.kind == "row":
                return ("cell", str(headers[0]))
            if _COUNT_WORDS.search(text):
                return None  # "How many awards…": rows counted, or the Awards column summed?
            return ("mean" if _AVERAGE.search(text) else "sum", str(headers[0]))
        if entity.kind != "row" and _COUNT_WORDS.search(text):
            return ("count",)
    return None


_STOP_WORDS = frozenset({
    "total", "totals", "sum", "summed", "of", "the", "by", "in", "for", "all", "usd", "a", "an", "is",
    "are", "was", "were", "and", "with", "across", "overall", "at", "to", "has", "have", "had",
})
_COUNT_TOKENS = frozenset({
    "count", "counts", "rows", "row", "records", "record", "entries", "instances", "occurrences",
    "number", "frequency", "tally", "n", "how", "many",
})
_AVERAGE_TOKENS = frozenset({"average", "avg", "mean"})


def _beside_metric(text: str, entity: Entity, *, loose: bool) -> tuple[Metric | None, bool]:
    """What the words right beside a figure (its column header, or the rest
    of its line) say it is, and whether they settle the matter.

    Strict: "Amount" or "Total Amount" is the Amount column; "Adjusted
    Amount" or "Amount remaining" is something this check can't recompute.
    Words that say nothing ("grants") leave it to the question asked.
    """
    words = [w for w in _phrase(text).split() if w not in _STOP_WORDS]
    if not words:
        return None, False
    if _OTHER_STAT.search(text) or _FILTERED.search(text):
        return None, True
    facts = entity.facts
    headers = _named_headers(text, facts)
    if len(headers) > 1:
        return None, True
    if len(headers) == 1:
        header_words = _phrase(facts.table.columns[headers[0]]).split()
        rest = [w for w in words if w not in header_words and w not in _AVERAGE_TOKENS]
        if rest:
            return None, True
        if entity.kind == "row":
            return ("cell", str(headers[0])), True
        return ("mean" if _AVERAGE.search(text) else "sum", str(headers[0])), True
    rest = [w for w in words if w not in _COUNT_TOKENS]
    if entity.kind != "row" and len(rest) < len(words) and not rest:
        return ("count",), True
    if loose and len(words) <= 2:
        return None, False
    return None, True


def _other_categories_named(text: str, entity: Entity) -> bool:
    """Whether *text* names a category of another column: a subset of the rows."""
    facts = entity.facts
    named = _named_entities(text, [facts], lenient=True)
    if named is None:
        return True
    if entity.kind == "row":
        return any(n.entity.kind == "group" for n in named)
    # For a category or the whole sheet, a row label narrows the rows too
    # ("each college, excluding Physics").
    return any(not (n.entity.kind == entity.kind and n.entity.column == entity.column) for n in named)


def _breakdown_issues(answer: str, facts_list: list[Facts], tools: ToolFigures, user_message: str) -> list[Issue]:
    issues: list[Issue] = []
    for block in _blocks(answer, facts_list):
        classes: dict[tuple[int, str, int], list[Item]] = {}
        for item in block.items:
            if item.entity.kind != "all":
                classes.setdefault((id(item.entity.facts), item.entity.kind, item.entity.column), []).append(item)
        if len(classes) != 1:
            continue  # Rows of two sheets, or a category beside a row: not one breakdown.
        members = next(iter(classes.values()))
        if len({item.entity.key for item in members}) < 2:
            continue
        facts = members[0].entity.facts
        overall = [Item(Entity("all", facts), item.stated, item.context, item.line)
                   for item in block.items if item.entity.kind == "all"]
        said = " ".join([user_message, block.intro,
                         *(text for item in members for text in set(item.context.values()))])
        filtered = bool(_FILTERED.search(f"{user_message} {block.intro}")) or _other_categories_named(
            said, members[0].entity)
        for role in sorted({role for item in members for role in item.stated}):
            entries = [(item, item.stated[role]) for item in members if role in item.stated]
            entries = [(item, stated) for item, stated in entries if not stated.hedged]
            if len(entries) < 2:
                continue
            average = any(_AVERAGE.search(item.context.get(role, "")) for item, _s in entries)
            hits: dict[Metric, int] = {}
            for item, stated in entries:
                for metric, value in _claimable(item.entity, facts.metrics(item.entity), average=average).items():
                    if stated.matches(value):
                        hits[metric] = hits.get(metric, 0) + 1
            best = max(hits.values(), default=0)
            evidence = best >= 2 and best * 2 > len(entries)
            if filtered:
                continue  # A subset of the rows: its figures are not the whole sheet's.
            if evidence:
                mapped = [metric for metric, count in hits.items() if count == best]
            else:
                if not block.table and any(len(item.stated) > 1 for item, _s in entries):
                    continue  # Two figures on a line: the words can't say which is which.
                beside = {_beside_metric(item.context.get(role, ""), item.entity, loose=not block.table)
                          for item, _s in entries}
                if len(beside) != 1:
                    continue
                worded, settled = next(iter(beside))
                if not settled:
                    worded = _wording_metric([block.intro, user_message], entries[0][0].entity)
                if worded is None or (worded == ("count",) and any(
                        s.money or s.value != s.value.to_integral_value() for _i, s in entries)):
                    continue
                mapped = [worded]
            wrong = 0
            for item, stated in [*entries, *((o, o.stated[role]) for o in overall if role in o.stated)]:
                known = facts.metrics(item.entity)
                if stated.hedged or any(stated.matches(known.get(metric)) for metric in mapped):
                    continue
                present = [metric for metric in mapped if metric in known]
                if not present:
                    continue
                other = tools.belongs_to_another(item.entity, stated)
                if other is None and (tools.explains(item.entity, stated)
                                      or any(stated.matches(v) for v in known.values())):
                    continue  # A tool computed it, or it is another figure the sheet gives for this label.
                if item.entity.kind == "all" and not evidence:
                    continue
                if not evidence and known[present[0]] != 0 and not (
                        Decimal("0.2") <= stated.value / abs(known[present[0]]) <= Decimal(5)):
                    continue  # Told only by the wording, and far off: another unit or quantity.
                metric = present[0]
                actual = facts.show(metric, known[metric])
                wrong += 1
                issues.append(Issue("figure", (
                    f"{item.entity.name}, {facts.metric_name(metric)}: the reply says {stated.text}; "
                    f"the spreadsheet gives {actual}"
                    + (f" ({stated.text} is {facts.names.get((item.entity.column, other), other)}'s)." if other else ".")
                )))
            ranked = block.ranked or sum(1 for item in members if item.ordered) >= 2
            # Only where each line gives one figure: with two, the list may be ranked by the other.
            if evidence and not wrong and ranked and len(mapped) == 1 and len(entries) == len(members) >= 3 \
                    and all(len(item.stated) == 1 for item in members) \
                    and _RANKED_REQUEST.search(f"{user_message} {block.intro}"):
                actual_values = [facts.metrics(item.entity)[mapped[0]] for item, _s in entries
                                 if mapped[0] in facts.metrics(item.entity)]
                if len(actual_values) == len(entries) and actual_values != sorted(actual_values) \
                        and actual_values != sorted(actual_values, reverse=True):
                    order = sorted(entries, key=lambda e: facts.metrics(e[0].entity)[mapped[0]], reverse=True)
                    issues.append(Issue("order", (
                        f"The ranking by {facts.metric_name(mapped[0])} is out of order. Highest to lowest: "
                        + ", ".join(f"{item.entity.name} ({facts.show(mapped[0], facts.metrics(item.entity)[mapped[0]])})"
                                    for item, _s in order[:_SHOWN]) + "."
                    )))
    return issues


def _sentences(answer: str) -> list[str]:
    out: list[str] = []
    for line in (answer or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("|"):
            continue
        marker = _LIST_MARKER.match(stripped)
        body = stripped[marker.end():] if marker else stripped
        out += [part for part in re.split(r"(?<=[.;!?])\s+(?=[A-Z*_\"“$\d])", body) if part.strip()]
    return out


def _ordinal(position: int) -> str:
    return {1: "highest", 2: "second-highest", 3: "third-highest"}.get(position, f"{position}th-highest")


def _superlative_issues(answer: str, facts_list: list[Facts], user_message: str) -> list[Issue]:
    issues: list[Issue] = []
    for sentence in _sentences(answer):
        if not _SUPERLATIVE.search(sentence):
            continue
        text = _clean(sentence)
        pieces: list[str] = []
        start = 0
        for brk in _CLAUSE_BREAK.finditer(text):
            pieces.append(text[start:brk.start()])
            start = brk.end()
        pieces.append(text[start:])
        if len(pieces) > 1 and re.search(r"\bthan\b", text, re.I):
            continue  # A comparison between two rows, not a claim about the whole column.
        for clause in pieces:
            directions = {("max" if m.group("max") else "min") for m in _SUPERLATIVE.finditer(clause)}
            if len(directions) != 1 or _QUALIFIED.search(clause):
                continue
            direction = next(iter(directions))
            named = _named_entities(clause, facts_list)
            if not named or len(named) != 1:
                continue
            entity = named[0].entity
            facts = entity.facts
            if _other_categories_named(f"{clause} {user_message}", entity):
                continue
            known = _claimable(entity, facts.metrics(entity))
            stated = [f for f in figures(clause, [(named[0].start, named[0].end)])]
            headers = _named_headers(clause, facts)
            matched: set[Metric]
            if stated:
                matched = {m for m, v in known.items() if any(f.matches(v) for f in stated)}
                if headers:
                    matched = {m for m in matched if m[0] != "count" and int(m[1]) in headers}
            else:
                if _FILTERED.search(f"{clause} {user_message}"):
                    continue
                if len(headers) == 1:
                    wanted: Metric = ("cell" if entity.kind == "row" else "sum", str(headers[0]))
                    matched = {wanted} & set(known)
                elif not headers and entity.kind == "group" and _MOST_ROWS.search(clause):
                    matched = {("count",)}
                else:
                    matched = set()
            if len(matched) != 1:
                continue
            metric = next(iter(matched))
            values = [(peer, facts.metrics(peer).get(metric)) for peer in facts.peers(entity)]
            ranked = [(peer, value) for peer, value in values if value is not None]
            if len(ranked) < 2:
                continue
            ranked.sort(key=lambda pair: pair[1], reverse=direction == "max")
            best = ranked[0][1]
            own = known[metric]
            if own == best:
                continue  # The extreme, or tied for it.
            winners = [peer.name for peer, value in ranked if value == best]
            position = 1 + sum(1 for _p, value in ranked if (value > own if direction == "max" else value < own))
            word = "highest" if direction == "max" else "lowest"
            place = _ordinal(position) if direction == "max" else _ordinal(position).replace("highest", "lowest")
            issues.append(Issue("superlative", (
                f"{entity.name} is not the {word} for {facts.metric_name(metric)}: it has "
                f"{facts.show(metric, own)}, the {place} of {len(ranked)}. The {word} is "
                f"{' and '.join(winners[:3])}{' (tied)' if len(winners) > 1 else ''} with {facts.show(metric, best)}."
            )))
    return issues


def _total_issues(answer: str, facts_list: list[Facts], tools: ToolFigures, user_message: str) -> list[Issue]:
    issues: list[Issue] = []
    block_lines = {item.line for block in _blocks(answer, facts_list) for item in block.items
                   if item.entity.kind != "all"}
    for sentence in _sentences(answer):
        text = _clean(sentence)
        if not _TOTAL_WORDS.search(text) or sentence.strip() in block_lines:
            continue
        if _FILTERED.search(text) or _AVERAGE.search(text) or _OTHER_STAT.search(text) or _SUPERLATIVE.search(text) \
                or _SUBSET.search(text):
            continue
        named = _named_entities(text, facts_list)
        if named is None or named:
            continue
        candidates: list[tuple[Facts, int]] = []
        for source in (text, user_message):
            candidates = [(facts, column) for facts in facts_list for column in _named_headers(source, facts)]
            if candidates:
                break
        if not candidates:
            candidates = [(facts, facts.numeric[0]) for facts in facts_list if len(facts.numeric) == 1]
        if len(candidates) > 1:
            # "The total hours are 1,155" beside a column that is itself called Total.
            candidates = [(f, c) for f, c in candidates if _phrase(f.table.columns[c]) not in _OVERALL_LABELS]
        if len(candidates) != 1:
            continue
        facts, column = candidates[0]
        if _FILTERED.search(user_message) or _other_categories_named(user_message, Entity("all", facts)):
            continue
        everything = facts.metrics(Entity("all", facts))
        actual = everything.get(("sum", str(column)))
        stated = [f for f in figures(text) if not f.hedged]
        if actual is None or actual == 0 or not stated or any(f.matches(actual) for f in stated):
            continue
        # Anything else the figure could honestly be: the sheet's own total
        # row, a category's subtotal, another column, a tool's result.
        alternatives: set[Decimal] = set(everything.values()) | tools.free
        for values in tools.bound.values():
            alternatives |= values
        table = facts.table
        for index in table.totals:
            for other in range(len(table.columns)):
                cell = table.values(other)[index]
                if cell.kind == "number" and cell.number is not None:
                    alternatives.add(cell.number)
        for group_column, keyed in facts.members.items():
            for key in keyed:
                alternatives |= set(facts.metrics(Entity("group", facts, group_column, key)).values())
        alternatives.add(Decimal(len(table.grid)))
        alternatives.add(Decimal(len(table.grid) + 1))
        unexplained = [f for f in stated if not any(f.matches(v) for v in alternatives)]
        if len(unexplained) != 1:
            continue
        claim = unexplained[0]
        ratio = claim.value / abs(actual)
        if not (Decimal("0.5") <= ratio <= Decimal("2.5")):
            continue  # Too far off to be this column's total misread: some other quantity.
        name = table.columns[column]
        left_out = f", leaving out {st._plural(len(table.totals), 'total row')}" if table.totals else ""
        issues.append(Issue("total", (
            f"Total of {name}: the reply says {claim.text}; the spreadsheet's {name} column adds up to "
            f"{facts.show(('sum', str(column)), actual)} over {st._plural(len(facts.indexes), 'row')}{left_out}."
        )))
    if _ASKS_TOTAL.search(user_message or "") and _NO_TOTAL.search(_clean(answer)):
        sums = [v for facts in facts_list for m, v in facts.metrics(Entity("all", facts)).items() if m[0] == "sum"]
        # A total the reply went on to give for part of the sheet is a total too.
        partial = [
            v for facts in facts_list for column, keyed in facts.members.items() for key in keyed
            for m, v in facts.metrics(Entity("group", facts, column, key)).items() if m[0] == "sum"
        ]
        sums_known = sums + partial
        stated_all = figures(_clean(answer))
        if sums and not any(f.matches(v) for f in stated_all for v in sums_known) and not any(
                f.matches(v) for f in stated_all for v in tools.free - {f.value for f in figures(user_message or "")}):
            issues.append(Issue("no_total", (
                "The reply says the spreadsheet has no total, but the user asked for one. A sheet "
                "without a total row still has a total: compute it from the column with query_table "
                "(aggregate, sum) and state it."
            )))
    return issues


def _facts(tables: list[st.Table]) -> list[Facts]:
    usable = [t for t in tables if not t.truncated and 2 <= len(t.grid) <= MAX_TABLE_ROWS][:MAX_TABLES]
    return [Facts(table) for table in usable]


def _unique(issues: list[Issue]) -> list[Issue]:
    return list({issue.text: issue for issue in issues}.values())


def _worth_checking(answer: str) -> bool:
    return bool(answer) and (bool(_SUPERLATIVE.search(answer)) or bool(re.search(r"\d", answer))
                             or bool(_NO_TOTAL.search(answer)))


def table_claim_issues(
    answer: str,
    tables: list[st.Table],
    *,
    user_message: str = "",
    tool_outputs: Iterable[tuple[str, str]] = (),
    for_note: bool = False,
) -> list[Issue]:
    """Where *answer* disagrees with the spreadsheet's rows.

    ``for_note`` keeps only what is safe to print under a reply: a "highest"
    or "lowest" that names the wrong row or category.
    """
    if not _worth_checking(answer) or not tables:
        return []
    facts_list = _facts(tables)
    if not facts_list:
        return []
    issues = _superlative_issues(answer, facts_list, user_message)
    if for_note:
        return _unique(issues)
    tools = tool_figures(tool_outputs, user_message)
    issues += _breakdown_issues(answer, facts_list, tools, user_message)
    issues += _total_issues(answer, facts_list, tools, user_message)
    return _unique(issues)


RETRY_INSTRUCTION = (
    "Your reply does not match the rows of the attached spreadsheet:\n{issues}\n"
    "These were recomputed from every row of the sheet. Do not count, add up or rank cells by "
    "reading them: call query_table (aggregate with group_by for a breakdown or ranking, sort "
    "or top_n for the highest or lowest rows) and state the figures it returns, with what they "
    "cover. If a figure of yours is for a subset of the rows, compute that subset with "
    "query_table's filters and say which rows it covers. Correct every item listed and anything "
    "in the reply that depends on it, then return the complete revised reply. Do not repeat "
    "your previous reply."
)

NOTE_HEADING = "**Check this ranking before using it.**"


def _bullets(issues: list[Issue]) -> str:
    lines = [f"- {issue.text}" for issue in issues[:_SHOWN]]
    if len(issues) > _SHOWN:
        lines.append(f"- …and {len(issues) - _SHOWN} more.")
    return "\n".join(lines)


def table_claims_note(answer: str, tables: list[st.Table], *, user_message: str = "") -> str:
    """A note for under a reply whose "highest"/"lowest" is still wrong; "" if none."""
    issues = table_claim_issues(answer, tables, user_message=user_message, for_note=True)
    if not issues:
        return ""
    return f"\n\n{NOTE_HEADING} This reply does not match the spreadsheet:\n{_bullets(issues)}"


def ranking_note(answer: str, documents: Iterable[Any], file_attachments: Iterable[Any], *,
                 deps: Any = None, user_message: str = "") -> str:
    """``table_claims_note`` over the spreadsheets attached to a turn: library
    documents and files attached to the chat. Parses nothing unless the reply
    makes a highest/lowest claim."""
    if not answer or not _SUPERLATIVE.search(answer):
        return ""
    from app.services.chat_table_tool import _document_extension, is_spreadsheet_document, is_spreadsheet_name

    cache = getattr(deps, "table_cache", None)
    cache = cache if isinstance(cache, dict) else {}
    tables: list[st.Table] = []
    try:
        for doc in documents:
            if not is_spreadsheet_document(doc) or not getattr(doc, "raw_text", None):
                continue
            key = f"document:{getattr(doc, 'uuid', '')}"
            if key not in cache:
                cache[key] = st.parse_tables(doc.raw_text, document=getattr(doc, "title", "") or "",
                                             extension=_document_extension(doc))
            tables += cache[key]
        for attachment in file_attachments:
            name = getattr(attachment, "filename", "") or ""
            if is_spreadsheet_name(name) and getattr(attachment, "content", None):
                tables += st.parse_tables(attachment.content, document=name, extension=name.rsplit(".", 1)[-1])
        return table_claims_note(answer, tables, user_message=user_message) if tables else ""
    except Exception:  # A check must never cost the user their reply.
        logger.warning("Spreadsheet ranking note failed; reply left as written", exc_info=True)
        return ""


async def require_table_claims(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Output validator: send back, once per turn, totals, counts and rankings
    the spreadsheet's rows contradict."""
    deps = ctx.deps
    if ctx.partial_output or deps is None or getattr(deps, "table_claims_retry_used", False):
        return output
    if not isinstance(output, str) or not _worth_checking(output):
        return output
    from app.services.calculation_claims import _tool_outputs
    from app.services.chat_table_tool import turn_tables

    try:
        tables = await turn_tables(deps)
        issues = table_claim_issues(
            output, tables, user_message=getattr(deps, "user_message", "") or "", tool_outputs=_tool_outputs(ctx),
        ) if tables else []
    except Exception:  # A check must never cost the user their reply.
        logger.warning("Spreadsheet claim check failed; reply left as written", exc_info=True)
        return output
    if not issues:
        return output
    deps.table_claims_retry_used = True
    raise ModelRetry(RETRY_INSTRUCTION.format(issues=_bullets(issues)))
