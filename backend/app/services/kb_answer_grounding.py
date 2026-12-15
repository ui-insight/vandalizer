"""Find figures in a knowledge-base answer that no retrieved snippet states.

Support ticket (2 CFR 200 KB): "What is the single audit threshold?" retrieved
Subpart F passages about single-audit *oversight* rather than § 200.501, and
the model filled the gap with $750,000 — the threshold before the 2024
revision — confidently and without the "_Beyond the retrieved sources:_"
marker its prompt asks for. The current $1,000,000 was in the KB the whole
time; asking about § 200.501 by number returned it.

A prompt can ask the model not to recall figures, but it cannot make it
comply, so the check runs on the finished answer: every dollar amount and
percentage in it must appear, as the same value and unit, somewhere in the
snippets the model was shown. Anything that doesn't is reported, and chat
shows it under the answer. Regulatory dollar thresholds and rates are the
figures that change between revisions, and the ones a stale memory gets
wrong while sounding right.

Scope is deliberately narrow — money and percentages only. Section numbers,
dates, counts and list numbering are left alone: they are either copied from
the question or too common to check without drowning the real signal.
"""

import json
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.figure_derivation import Derivation

_SCALES = {
    "k": 1_000,
    "thousand": 1_000,
    "m": 1_000_000,
    "mm": 1_000_000,
    "million": 1_000_000,
    "b": 1_000_000_000,
    "bn": 1_000_000_000,
    "billion": 1_000_000_000,
}

# "$1,000,000", "$1 million", "$750K", "$34.5 million". The scale word must
# end at a word boundary so "$5 more" never reads as five million.
_MONEY_RE = re.compile(
    r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?"
    r"(?:\s?(thousand|million|billion|mm|bn|k|m|b)\b)?",
    re.IGNORECASE,
)

# "15%", "15 %", "15 percent", "15.5 per cent". A digit or separator before
# the number means it is the tail of something longer ("200.15%" is not 15%).
_PERCENT_RE = re.compile(
    r"(?<![\d.,])(\d+(?:\.\d+)?)\s?(?:%|per\s?cent\b)",
    re.IGNORECASE,
)

# An explicit zero supports $0 or 0% only for the line it is written on:
# "| Equipment | 0 |" supports "Equipment: $0", while "Subawards 0" does not.
# This never matches 0.25 or a longer number, and absence still does not become zero.
_ZERO_RE = re.compile(r"(?<![\d.,])0(?:\.0+)?(?![\d.,])")
_LABEL_WORD_RE = re.compile(r"[a-z][a-z&/-]{2,}")
# Words around a figure that say nothing about which line it belongs to.
_GENERIC_LABEL_WORDS = frozenset({
    "the", "and", "for", "are", "was", "were", "has", "have", "with", "from", "this", "that",
    "total", "totals", "amount", "amounts", "cost", "costs", "line", "item", "items", "value",
    "budget", "budgeted", "request", "requested", "lists", "listed", "shows", "shown", "set",
    "sheet", "per", "cent", "percent", "usd", "dollars", "zero", "there", "its",
    "year", "years", "month", "months",
})


def _label_words(text: str) -> set[str]:
    return {
        w[:6] for w in _LABEL_WORD_RE.findall(text.lower()) if w not in _GENERIC_LABEL_WORDS
    }


def _row_label(line: str) -> set[str]:
    """The label a table row or line starts with: its first cell, or the
    words before its first figure ("| Equipment | 12000 | 0 |" -> Equipment)."""
    stripped = line.strip()
    if stripped.startswith("|"):
        cells = [c for c in stripped.strip("|").split("|") if c.strip()]
        return _label_words(cells[0]) if cells else set()
    return _label_words(re.split(r"\d", stripped, maxsplit=1)[0])


def _zero_labels(snippets: str) -> list[set[str]]:
    """The distinct label-word sets of the zeros in *snippets* (bare, "$0" or
    "0%"), each the words before the zero on its line.

    One pass over the lines; a line's row label is worked out once, however
    many zeros it holds (a large JSON tool result is one line).
    """
    labels: list[set[str]] = []
    seen: set[frozenset[str]] = set()
    lines = snippets.split("\n")
    for i, line in enumerate(lines):
        row: set[str] | None = None
        for m in _ZERO_RE.finditer(line):
            # Stop at the previous figure: in "Travel 5000 Equipment 0" the
            # zero is Equipment's. With only a figure between ("| Equipment |
            # 12000 | 0 |"), the zero belongs to the row's own label.
            words = _label_words(re.split(r"\d", line[max(0, m.start() - 48):m.start()])[-1])
            if not words:
                if row is None:
                    row = _row_label(line)
                    # PDF table text puts each cell on its own line
                    # ("Equipment\n$0"): a zero alone on its line is the
                    # nearest line above's.
                    if not row:
                        above = next((ln for ln in reversed(lines[max(0, i - 3):i]) if ln.strip()), "")
                        row = _label_words(re.split(r"\d", above, maxsplit=1)[0]) if above else set()
                words = row
            key = frozenset(words)
            if key not in seen:
                seen.add(key)
                labels.append(words)
    return labels


def _zero_supported(
    answer: str, pattern: re.Pattern, snippet_zero_labels: list[set[str]], explicit: bool = False,
) -> bool:
    """Whether every zero figure *pattern* finds in *answer* is a line the
    snippets also give as zero ("Equipment: $0" against "| Equipment | 0 |").

    A zero the answer names no line for (a "+ $0 +" term in a sum) can't be
    matched to one; it passes only when the snippets state an *explicit*
    "$0" or "0%" of the same unit.
    """
    if not snippet_zero_labels:
        return False
    for m in pattern.finditer(answer):
        if not _is_zero(m, pattern):
            continue
        # Only this clause or line names the zero: "Subawards are listed
        # below.\nEquipment: $0" is Equipment's.
        clause_start = max(answer.rfind(sep, 0, m.start()) for sep in ("\n", ". ", "; ")) + 1
        before = re.split(r"\d", answer[max(clause_start, m.start() - 48):m.start()])[-1]
        after = re.split(r"[\d.;\n]", answer[m.end():m.end() + 32])[0]
        # Mirror the row label: "Equipment is $12,000 in Year 1 and $0 in
        # Year 2" gives the zero to Equipment, the clause's own label.
        clause = _row_label(answer[clause_start:m.start()])
        words = _label_words(before) or clause
        after_words = _label_words(after)
        if not words and not after_words:
            if explicit:
                continue
            return False
        # The line can be named after the figure ("requests $0 for
        # equipment") even when other words come before it.
        if not any((words & label) or (after_words & label) for label in snippet_zero_labels):
            return False
    return True


def _is_zero(m: re.Match, pattern: re.Pattern) -> bool:
    fraction = (m.group(2) or "") if pattern.groups >= 2 else ""
    try:
        return float(m.group(1).replace(",", "") + fraction) == 0
    except ValueError:
        return False


def _money_values(text: str) -> dict[float, str]:
    out: dict[float, str] = {}
    for m in _MONEY_RE.finditer(text):
        whole, frac, scale = m.group(1), m.group(2) or "", m.group(3)
        try:
            value = float(whole.replace(",", "") + frac)
        except ValueError:
            continue
        if scale:
            value *= _SCALES[scale.lower()]
        out.setdefault(round(value, 2), m.group(0).strip())
    return out


# A bare amount in structured tool output: "1250000", "1,250,000.00". Four or
# more digits, or comma groups, so short counts and list numbers are skipped.
# A digit, "$" or separator before it means it is the tail of something longer.
_BARE_AMOUNT_RE = re.compile(r"(?<![\d$.,])(\d{1,3}(?:,\d{3})+|\d{4,})(\.\d+)?(?!\d|,\d)")


def bare_amounts_as_money(text: str) -> str:
    """*text* with bare amounts written as dollars, for use as a source.

    Extraction and other tool results store a budget as "1250000"; the
    answer reports it as "$1,250,000". Treating the bare number as support
    keeps a real extracted value from being flagged, while a figure that no
    tool returned in any form still is.
    """
    return _BARE_AMOUNT_RE.sub(lambda m: "$" + m.group(1) + (m.group(2) or ""), text or "")


# Field names whose numbers a reply reports as a percentage or in dollars.
# Matched against the underscore-separated words of a JSON key, so
# "aggregate_accuracy", "score_percent" and "estimated_cost_usd" all count
# while "tokens_used" and "num_runs" do not.
_PERCENT_KEY_WORDS = frozenset({
    "score", "accuracy", "consistency", "percent", "pct", "rate",
    "confidence", "precision", "recall", "f1", "coverage",
})
_MONEY_KEY_WORDS = frozenset({"cost", "usd", "price", "dollars", "spend"})


def _key_words(key: str) -> set[str]:
    return set(re.split(r"[^a-z0-9]+", key.lower()))


def _number_forms(value: float, unit: str) -> list[str]:
    """*value* as a reply would quote it: whole, one and two decimals."""
    return [
        f"${round(value, d):,.{d}f}" if unit == "$" else f"{round(value, d):.{d}f}%"
        for d in (0, 1, 2)
    ]


def _keyed_figures(node: object, key: str = "") -> list[str]:
    """Percent and dollar forms of the numbers under score- and cost-like keys."""
    if isinstance(node, dict):
        return [f for k, v in node.items() for f in _keyed_figures(v, str(k))]
    if isinstance(node, list):
        return [f for item in node for f in _keyed_figures(item, key)]
    if isinstance(node, bool) or not isinstance(node, (int, float)):
        return []
    words = _key_words(key)
    if words & _PERCENT_KEY_WORDS:
        forms = _number_forms(node, "%")
        # Validation and optimizer scores are stored on a 0..1 scale and
        # reported as percents: 0.82 is "82%".
        if 0 <= node <= 1:
            forms += _number_forms(node * 100, "%")
        return forms
    if words & _MONEY_KEY_WORDS:
        return _number_forms(node, "$")
    return []


def tool_output_as_source(text: str) -> str:
    """A tool result, as the text a reply's figures are checked against.

    Bare amounts read as dollars (see ``bare_amounts_as_money``). A JSON
    result also gets each score- or cost-like field written the way a reply
    states it: ``"accuracy": 0.82`` supports "82%", ``"score_percent": 91``
    supports "91%", and ``"estimated_cost_usd": 1.37`` supports "$1.37" and
    "$1". Support ticket: chat repeated a validation run's accuracy and
    consistency and an optimizer's score straight from the tool result, and
    every one was flagged as possibly recalled.
    """
    text = text or ""
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    extra = _keyed_figures(parsed) if isinstance(parsed, (dict, list)) else []
    return "\n".join([bare_amounts_as_money(text), *extra])


def _percent_values(text: str) -> dict[float, str]:
    out: dict[float, str] = {}
    for m in _PERCENT_RE.finditer(text):
        out.setdefault(round(float(m.group(1)), 4), m.group(0).strip())
    return out


def unsupported_figures(answer: str, snippets: str) -> list[str]:
    """Dollar amounts and percentages in *answer* that *snippets* never state.

    Values are compared, not strings: "$1 million" in the answer is supported
    by "$1,000,000" in a snippet, and "15%" by "15 percent". A percentage is
    never supported by a dollar amount of the same number, or the reverse.
    A figure the answer calculated from stated ones is supported (see
    ``check_figures``). Returned in the answer's own wording, first
    occurrence, in order.
    """
    return check_figures(answer, snippets)[0]


def check_figures(answer: str, snippets: str) -> tuple[list[str], list["Derivation"]]:
    """(figures no source states, figures calculated from ones they do).

    Support ticket: correct sums and percentages worked out from an NIH budget
    table were flagged as possibly "from the model's general knowledge". See
    ``figure_derivation``.
    """
    from app.services.figure_derivation import derive_figures

    if not answer or not answer.strip():
        return [], []
    snippet_money = set(_money_values(snippets or ""))
    snippet_pct = set(_percent_values(snippets or ""))
    # A zero is checked by its line, never by value alone: "Subawards: $0"
    # in a source puts 0 among its figures but says nothing about Equipment.
    answer_money, answer_pct = _money_values(answer), _percent_values(answer)
    zero_labels = _zero_labels(snippets or "") if 0 in answer_money or 0 in answer_pct else []
    calculated = derive_figures(answer, snippet_money, snippet_pct)
    derived = {d.label for d in calculated}
    missing = [
        label for value, label in answer_money.items()
        # A zero worked out from source figures ($50,000 - $50,000 = $0)
        # is derived, like any other figure.
        if (not _zero_supported(answer, _MONEY_RE, zero_labels, 0 in snippet_money) and label not in derived
            if value == 0 else value not in snippet_money and label not in derived)
    ]
    missing += [
        label for value, label in answer_pct.items()
        if (not _zero_supported(answer, _PERCENT_RE, zero_labels, 0 in snippet_pct) and label not in derived
            if value == 0 else value not in snippet_pct and label not in derived)
    ]
    order = {label: answer.find(label) for label in missing}
    return sorted(missing, key=lambda label: order[label]), calculated


def _figure_value_and_unit(label: str) -> tuple[float, float] | None:
    """A stated figure's value and the precision it was written to.

    "$51k" is 51,000 to the nearest 1,000; "$1.255M" is 1,255,000 to the
    nearest 1,000; "20.2%" is 20.2 to the nearest 0.1.
    """
    money = _MONEY_RE.search(label)
    if money:
        whole, frac, scale = money.group(1), money.group(2) or "", money.group(3)
        factor = _SCALES[scale.lower()] if scale else 1
        decimals = len(frac) - 1 if frac else 0
        return float(whole.replace(",", "") + frac) * factor, factor / 10 ** decimals
    pct = _PERCENT_RE.search(label)
    if pct:
        number = pct.group(1)
        decimals = len(number.split(".")[1]) if "." in number else 0
        return float(number), 1 / 10 ** decimals
    return None


def _calculated_steps(outputs: list[str]) -> list[tuple[float, str]]:
    """Each numeric calculate step's value and its working ("label: terms = result")."""
    steps: list[tuple[float, str]] = []
    for text in outputs:
        try:
            parsed = json.loads(text)
        except ValueError:
            continue
        for step in (parsed.get("steps") or []) if isinstance(parsed, dict) else []:
            result = step.get("result") if isinstance(step, dict) and "check" not in step else None
            if isinstance(result, str):
                try:
                    value = float(result.replace(",", ""))
                except ValueError:
                    continue
                steps.append((value, f"{step.get('label') or 'Step'}: {step.get('expression') or ''} = {result}"))
    return steps


def calculation_formulas(figures: list[str], calculate_outputs: list[str]) -> dict[str, str]:
    """The *figures* (labels from ``check_figures``) that a calculate step
    produced, allowing for the rounding the answer wrote them with, each
    mapped to that step's working.

    Support ticket (NIH R01 budget): yearly direct costs the model worked out
    were shown as "Not in the retrieved sources … may come from the model's
    general knowledge". A calculated figure is neither: it is listed with the
    other calculated figures, with the calculation that produced it.
    """
    steps = _calculated_steps(calculate_outputs)
    if not steps:
        return {}
    out: dict[str, str] = {}
    for label in figures:
        parsed = _figure_value_and_unit(label)
        if parsed is None:
            continue
        value, unit = parsed
        tolerance = 0 if value == 0 else unit / 2 + 1e-9
        match = next((formula for candidate, formula in steps if abs(candidate - value) <= tolerance), None)
        if match is not None:
            out[label] = match
    return out


def calculated_only(figures: list[str], answer: str, calculate_outputs: list[str]) -> list[str]:
    """The *figures* a calculate step produced (see ``calculation_formulas``)."""
    return list(calculation_formulas(figures, calculate_outputs))


# ---------------------------------------------------------------------------
# Citations whose source doesn't say what the answer attributes to it.
#
# Support ticket ("Subaward Policies" KB): asked what 2 CFR 200.332 requires of
# a pass-through entity, chat gave a detailed answer labelled
# "[Source: 2 CFR 200.332 — Requirements for pass-through entities.]". That
# source was a scraped eCFR page holding the title and site chrome but no rule
# text, so all of the answer came from the model's memory. The figure check
# above saw nothing, because the answer contained no figures. The prompt already
# says never to attribute a claim to a source that doesn't support it, and it
# wasn't followed.
#
# So the citation is checked against the source it names. The text an answer
# attributes to a citation is everything since the previous citation. Its
# content words, less the ones the question already supplied, must mostly
# appear in the snippets retrieved from that source. Paraphrase loses some
# words, so the bar is low: a faithful answer keeps most of the source's
# vocabulary ("subrecipient", "monitoring", "single audit", "management
# decision"), and one written from memory against a page title keeps almost
# none of it. A citation naming a source that wasn't retrieved has no text
# behind it, so it is flagged once it attributes enough words.
# ---------------------------------------------------------------------------

_CITATION_RE = re.compile(r"\[Source:\s*([^\]]+)\]", re.IGNORECASE)
_DIRECT_SOURCE_CITATION_RE = re.compile(
    r"\[\s*((?!Source:|S\d+\b)[^\]]+\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|html?|md)\b[^\]]*)\]",
    re.IGNORECASE,
)
_LOCATOR_RE = re.compile(r"\([^)]*\)")
# Text the model has already marked as general knowledge isn't attributed to
# the citation that follows it.
_BEYOND_RE = re.compile(r"_?Beyond the retrieved sources:_?[^\n]*", re.IGNORECASE)
_WORD_RE = re.compile(r"[a-z][a-z0-9'-]*[a-z0-9]|\d+(?:\.\d+)*", re.IGNORECASE)

# A span this short is a sentence fragment. Too few words to judge.
_MIN_CLAIM_WORDS = 6
# Share of a span's content words that the cited source must contain. Measured
# on 52 answers written by a separate model from real 2 CFR 200 snippets:
# faithful answers, heavy paraphrase included, scored 0.31 or higher; answers
# written from memory against a page title scored 0.07 or lower; answers citing
# a real but off-topic snippet scored 0.29 or lower. The bar sits below the
# paraphrase floor. A wrong-but-related snippet can clear it, which costs
# two of those twelve cases, and a false alarm on a good answer costs more.
_MIN_SUPPORT = 0.25

_STOPWORDS = frozenset(
    """
    a about above after again against all also although among an and any are as
    at be because been before being below between both but by can could did do
    does doing down during each either else etc even ever every for from further
    had has have having here how however if in into is it its itself just least
    less may might more most much must neither no nor not of off often on once
    one only or other otherwise our out over own per rather same shall should
    since so some such than that the their them then there these they this those
    though through thus to too under until up upon very via was were what when
    where whether which while who whom whose why will with within without would
    yet you your source sources beyond retrieved
    """.split()
)


def _stem(word: str) -> str:
    # Crude, but symmetric: answer and source go through the same function, so
    # "monitoring" meets "monitor" and "subrecipients" meets "subrecipient".
    for suffix in ("ations", "ation", "ings", "ing", "ies", "ed", "es", "s"):
        if len(word) - len(suffix) >= 4 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _content_words(text: str) -> set[str]:
    words = set()
    for raw in _WORD_RE.findall(text.lower()):
        for part in raw.split("-"):
            part = part.strip("'")
            if len(part) >= 3 and part not in _STOPWORDS:
                words.add(_stem(part))
            elif part[:1].isdigit():
                words.add(part)
    return words


def _normalize_name(name: str) -> str:
    # Retrieval labels may append the KB title: "file.pdf (p. 2) — Sponsor KB".
    # The answer cites only "file.pdf, p. 2"; the KB suffix is not part of the
    # document identity. Page and sheet locators are not part of the name either.
    name = name.split(" — ", 1)[0]
    return " ".join(_WORD_RE.findall(_LOCATOR_RE.sub(" ", name).lower()))


_PAGE_CITATION_RE = re.compile(r"(?:\(\s*p{1,2}\.?\s*\d|\bp{1,2}\.?\s*\d|,\s*p{1,2}\.?\s*\d)", re.IGNORECASE)


def _page_contributes(claim: set[str], support: set[str]) -> bool:
    """A page cited for a dated/numeric claim must carry that evidence itself."""
    overlap = claim & support
    if any(token[:1].isdigit() for token in overlap):
        return True
    if any(token[:1].isdigit() for token in claim):
        return False
    return len(overlap) >= 2 and len(overlap) / len(claim) >= 0.05


def _matching_sources(cited: str, names: list[str]) -> list[str]:
    """The retrieved sources a citation names.

    The model writes "X (p. 4)" or "X — Policies KB" for a snippet shown as
    "X", shortens "2 CFR 200.308 — Revision of budget" to "2 CFR 200.308",
    and drops trailing periods. A source matches when either name, locators
    removed, starts with the other. A citation short enough to match several
    sources is judged against all of them, so ambiguity never raises a flag.
    """
    c = _normalize_name(cited)
    if not c:
        return []
    out = []
    for name in names:
        n = _normalize_name(name)
        if n and (c.startswith(n) or n.startswith(c)):
            out.append(name)
    return out


def unsupported_citations(
    answer: str,
    source_texts: dict[str, str],
    question: str = "",
) -> list[str]:
    """Source names cited in *answer* for text those sources don't contain.

    *source_texts* maps each retrieved source's name to the text of the snippets
    retrieved from it. Citations in a row (``[Source: A] [Source: B]``) share
    the span before them and are judged against the union of their sources.
    Returned as the answer cites them, first occurrence, in order.
    """
    if not answer or not answer.strip():
        return []
    answer = _DIRECT_SOURCE_CITATION_RE.sub(r"[Source: \1]", answer)
    answer = _BEYOND_RE.sub(" ", answer)
    names = list(source_texts)
    vocab = {name: _content_words(text) for name, text in source_texts.items()}
    given = _content_words(question)

    # Group adjacent citations, each group with the text it closes.
    groups: list[tuple[str, list[str]]] = []
    span_start = 0
    for m in _CITATION_RE.finditer(answer):
        between = answer[span_start:m.start()]
        cited = [c.strip() for c in m.group(1).split(";") if c.strip()]
        if groups and not _content_words(between):
            groups[-1][1].extend(cited)
        else:
            groups.append((between, cited))
        span_start = m.end()

    flagged: list[str] = []
    for span, cited in groups:
        claim = _content_words(span) - given
        if len(claim) < _MIN_CLAIM_WORDS:
            continue
        support: set[str] = set()
        contributing: set[str] = set()
        for c in cited:
            cited_support: set[str] = set()
            for name in _matching_sources(c, names):
                cited_support |= vocab[name]
            support |= cited_support
            if claim & cited_support and (
                not _PAGE_CITATION_RE.search(c) or _page_contributes(claim, cited_support)
            ):
                contributing.add(c)
        # A source cited alongside a supporting one must add something to the
        # claim too. Otherwise an unrelated page can hide behind the union and
        # look verified (for example readiness notes cited for a deadline on p.1).
        if contributing != set(cited):
            flagged.extend(c for c in cited if c not in contributing and c not in flagged)
            continue
        if len(claim & support) / len(claim) < _MIN_SUPPORT:
            flagged.extend(c for c in cited if c not in flagged)
    return flagged


# --- Which retrieved snippets an answer used --------------------------------
#
# Support ticket: a KB answer saying "QA Smoke doesn't contain the DOE travel
# rules" was shown with 7–10 PAPPG.pdf source chips under it, because every
# snippet retrieval returned was listed as a source whether or not the answer
# drew on it. Retrieval ranks by similarity, so a question the KB doesn't
# cover still returns its nearest passages, and listing them all made an
# honest "not found" look sourced. A filename alone can't settle which chunk
# was used either — one PAPPG.pdf contributes many — so each snippet is
# numbered in the prompt and the model cites the numbers it drew on. Only
# those are the answer's sources; the rest were searched but not used.

# "[S3]", "[S1, S3]", "[S1; S3]" or "[S1, 3]". Adjacent "[S1][S3]" are two
# matches. gpt-oss also writes "(S1)" and bolds the number, "[**S1**]": seven
# of twelve KB answers in #1005 run 3 left those raw, so the reader saw
# "(S1)" where a source should be and the snippet never counted as used.
_SNIPPET_PAGE = r"(?:\s*,\s*p{1,2}\.?\s*~?\s*\d+(?:\s*[–-]\s*\d+)?)?"
_SNIPPET_REF_BODY = (
    rf"\**\s*S\d+{_SNIPPET_PAGE}(?:\s*[,;]\s*S?\d+{_SNIPPET_PAGE})*\s*\**"
)
_SNIPPET_REF_RE = re.compile(rf"\[{_SNIPPET_REF_BODY}\]|\({_SNIPPET_REF_BODY}\)")
_SNIPPET_NUMBER_RE = re.compile(r"\bS(\d+)\b", re.IGNORECASE)
_HYBRID_SNIPPET_REF_RE = re.compile(r"\[\s*(S\d+):\s*[^\]]+\]", re.IGNORECASE)
# The filename form the prompt asked for before snippets were numbered, which
# a model can still fall back on, e.g. after seeing it in earlier turns.
_FILENAME_CITATION_RE = re.compile(r"\[Source:\s*([^\]]+)\]", re.IGNORECASE)
_DIRECT_FILENAME_CITATION_RE = re.compile(
    r"\[\s*([^\]]+\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|html?|md)\b[^\]]*)\]",
    re.IGNORECASE,
)
_CITED_PAGE_RE = re.compile(r"\bp(?:age|p)?\.?\s*~?\s*(\d+)", re.IGNORECASE)


def _by_ref(sources: list[dict]) -> dict[int, dict]:
    return {
        s["ref"]: s
        for s in sources
        if isinstance(s.get("ref"), int) and not isinstance(s.get("ref"), bool)
    }


def _covers_page(source: dict, pages: set[int]) -> bool:
    start = source.get("page")
    if not isinstance(start, int):
        # A sheet or a web page has no page to disagree with.
        return True
    page_end = source.get("page_end")
    end = page_end if isinstance(page_end, int) else start
    return any(start <= p <= end for p in pages)


def _normalize_hybrid_snippet_refs(answer: str) -> str:
    """Turn ``[S1: file.pdf, p. 2]`` into the canonical ``[S1]`` form."""
    return _HYBRID_SNIPPET_REF_RE.sub(lambda match: f"[{match.group(1).upper()}]", answer)


def used_snippet_refs(answer: str, sources: list[dict]) -> list[int]:
    """The numbers of the snippets ``answer`` cites, in order.

    A number no snippet carries is ignored. A citation by filename counts for
    that file's snippets on the page it names, or all of them when it names
    none: less precise than a number, but it is still the model saying it
    used the file. An answer that cites nothing used nothing — which is what
    "the sources don't cover this" should look like.
    """
    answer = _normalize_hybrid_snippet_refs(answer)
    by_ref = _by_ref(sources)
    used: set[int] = set()
    for m in _SNIPPET_REF_RE.finditer(answer):
        used.update(n for n in map(int, _SNIPPET_NUMBER_RE.findall(m.group(0))) if n in by_ref)
    for pattern in (_FILENAME_CITATION_RE, _DIRECT_FILENAME_CITATION_RE):
        for m in pattern.finditer(answer):
            cited = m.group(1).lower()
            pages = {int(p) for p in _CITED_PAGE_RE.findall(cited)}
            for ref, s in by_ref.items():
                title = (s.get("document_title") or "").lower()
                display = (s.get("document_display_title") or "").lower()
                cite_label = (s.get("cite_label") or "").lower()
                label_title = re.sub(
                    r",\s*p{1,2}\.?\s*~?\s*\d+(?:\s*[–-]\s*\d+)?$",
                    "",
                    cite_label,
                    flags=re.IGNORECASE,
                )
                names = {name for name in (title, display, label_title) if name}
                if any(name in cited for name in names) and (not pages or _covers_page(s, pages)):
                    used.add(ref)
    return sorted(used)


def expand_snippet_refs(
    answer: str,
    sources: list[dict],
    page_segments: dict[int, list[tuple[int, str]]] | None = None,
) -> str:
    """Replace ``[S3]`` with the readable ``[Source: PAPPG.pdf, p. 54]``.

    The numbers mean something only within the turn that showed them, so the
    stored answer must not keep them: the next turn numbers its own snippets
    from 1 and reads this one back as history. A reference to a number no
    snippet carries is left as written rather than silently erased.

    *page_segments* maps a snippet whose chunk crosses a page break to its
    pages' text. Its label was chosen from the question; here each citation
    of it names the page holding the claim it closes, when exactly one does
    (#1058). When none can be told — a summary sentence such as "these dates
    are in the draft" carries nothing to locate — it names the chunk's whole
    range rather than the page the question happened to match. When every
    citation of a snippet agrees, its chip moves to that page or range too.
    """
    from app.services.citation_grounding import page_holding_claim
    from app.services.page_locator import format_page, format_page_range

    answer = _normalize_hybrid_snippet_refs(answer)
    by_ref = _by_ref(sources)
    page_segments = page_segments or {}
    chosen: dict[int, set[int | None]] = {}

    def label_for(n: int, s: dict, page: int | None) -> str:
        title = s.get("document_title") or f"S{n}"
        if n in page_segments and page is None:
            pages = [p for p, _text in page_segments[n]]
            locator = format_page_range(pages[0], pages[-1], s.get("page_approximate"))
            return f"{title}, {locator}" if locator else title
        if page is None:
            return s.get("cite_label") or title
        locator = format_page(page, s.get("page_approximate"))
        return f"{title}, {locator}" if locator else title

    def expand(m: re.Match[str]) -> str:
        labels: list[str] = []
        for n in map(int, _SNIPPET_NUMBER_RE.findall(m.group(0))):
            s = by_ref.get(n)
            if s is None:
                return m.group(0)
            page = None
            if n in page_segments:
                page = page_holding_claim(answer, m.span(), _SNIPPET_REF_RE, page_segments[n])
                chosen.setdefault(n, set()).add(page)
            labels.append(label_for(n, s, page))
        return f"[Source: {'; '.join(dict.fromkeys(labels))}]"

    expanded = _SNIPPET_REF_RE.sub(expand, answer)
    for n, pages in chosen.items():
        if len(pages) != 1:
            continue
        s, page = by_ref[n], pages.pop()
        if page is None:
            span = [p for p, _text in page_segments[n]]
            s["page"], s["page_end"] = span[0], span[-1]
        else:
            s["page"], s["page_end"] = page, None
        s["cite_label"] = label_for(n, s, page)
    return expanded
