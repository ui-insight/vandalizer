"""Send back a reply that states figures about a document it never calculated.

Support ticket (NIH R01 budget): asked whether a budget adds up, chat wrote
yearly direct costs and indirect amounts that were neither in the spreadsheet
nor computed by any tool. It had done the sums in its head, left out a row
and got most of them wrong. The ``calculate`` tool exists and the prompt says
to use it; this is the check that doesn't depend on the model listening.

A reply on a turn with attached or read documents is checked the way the
finished answer is (``kb_answer_grounding.unsupported_figures``): every dollar
amount and percentage must appear in a document, the user's message, or a
tool result. Figures that are in none of them, and that no ``calculate`` step
produced, send the reply back once, asking for the arithmetic to be done with
the tool and the working shown.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.messages import ToolReturnPart

from app.services.hidden_drafts import without_refuted_figures
from app.services.figure_derivation import derive_figures
from app.services.kb_answer_grounding import (
    _money_values,
    _percent_values,
    bare_amounts_as_money,
    calculated_only,
    tool_output_as_source,
    unsupported_figures,
)

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps

MAX_DOCUMENTS = 20
_SHOWN = 8

CALCULATION_RETRY_INSTRUCTION = (
    "Your reply states figures that appear in neither the document(s) nor any tool "
    "result: {figures}. If you worked them out, redo every one with the calculate tool: "
    "list every row of the table that belongs in each sum (every category, every year), "
    "then show the steps and state only the results it returns, saying they were "
    "calculated from the document. If a figure is the document's own, rounded, write it "
    "as the document states it. If it came from somewhere else, say where, or remove it. "
    "After calculating, return the complete revised reply, preserving every supported section "
    "from your previous reply; never return only the new calculation or a later section."
)
_OVERAGE_REQUEST = re.compile(
    r"(?:exactly how|show (?:the )?arithmetic|explain (?:exactly )?(?:how|the) (?:\w+ )?calculat)"
    r"[^\n]*(?:overage|difference|exceed|over the cap)",
    re.IGNORECASE,
)
OVERAGE_RETRY_INSTRUCTION = (
    "Your explanation of an overage omits the explicit subtraction. Use the calculate tool "
    "or the values already established, then show the full equation with the proposed amount, "
    "the cap, the minus operator, and the overage, in the form <proposed amount> − <cap> = <overage>, "
    "using the actual figures. "
    "Preserve every other requested section of the complete answer."
)
CITATION_RETRY_INSTRUCTION = (
    "Your reply states money, percentages, or document dates from several attached documents "
    "without citing each claim to its source page. Return the complete revised reply with every "
    "money, percentage, and document-date claim followed by the supporting filename and page. "
    "Preserve every requested section and the exact arithmetic; do not add a tool call or a follow-up offer."
)
EXACT_QUOTE_RETRY_INSTRUCTION = (
    "Your reply puts text in quotation marks that does not appear verbatim in the attached "
    "document(s). Return the complete revised reply using exact source text inside quotation "
    "marks, or paraphrase without quotation marks. Preserve every requested section and citation."
)
UNSUPPORTED_ANSWER = "The cited sources do not support that answer.\n"
_QUOTED_SPAN = re.compile(r'"([^"\n]{25,})"|“([^”\n]{25,})”')
_EVIDENCE_FOLDS = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-",
})


def _normalized_evidence(text: str) -> str:
    return " ".join(text.translate(_EVIDENCE_FOLDS).casefold().split())


def _unsupported_exact_quotes(output: str, documents: list[str]) -> list[str]:
    sources = [_normalized_evidence(document) for document in documents]
    unsupported = []
    for match in _QUOTED_SPAN.finditer(output):
        quote = match.group(1) or match.group(2)
        normalized = _normalized_evidence(quote)
        if normalized and not any(normalized in source for source in sources):
            unsupported.append(quote)
    return unsupported


def _paraphrase_unsupported_quotes(output: str, documents: list[str]) -> str:
    unsupported = set(_unsupported_exact_quotes(output, documents))

    def replace(match: re.Match[str]) -> str:
        quote: str = match.group(1) or match.group(2)
        return quote if quote in unsupported else match.group(0)

    return _QUOTED_SPAN.sub(replace, output)
_PAGE_REFERENCE = re.compile(r"(?:\bp(?:p|age|g)?\.?\s*~?\s*\d{1,4}\b|\[S\d+(?:\s*[,;]\s*S?\d+)*\])", re.IGNORECASE)
_FIGURE = re.compile(r"(?:[$€£¥]\s*\d|\b\d+(?:\.\d+)?\s*%)")
_PROPOSAL_FIGURE = re.compile(r"\b(?:draft|proposal)\b[^\n]*(?:[$€£¥]\s*\d|\b\d+(?:\.\d+)?\s*%)", re.IGNORECASE)
_PROPOSAL_PAGE = re.compile(
    r"\bproposal[\w.-]*\.(?:pdf|docx?|xlsx?|txt|csv|html?|md)\b[^\n]*\bp(?:p|age|g)?\.?\s*~?\s*\d{1,4}\b",
    re.IGNORECASE,
)
_MONTH_DAY = (
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\s+\d{1,2}(?:,\s*\d{4})?\b"
)
# A date the proposal or draft itself gives ("The draft lists November 12",
# "the draft's tracking date of …", "In the proposal, … November 12"). A
# line that only mentions a proposal ("The proposal is due March 5, 2027")
# states a sponsor deadline, which any cited page can back.
_PROPOSAL_DATE = re.compile(
    r"(?:\b(?:proposal|draft)(?:\s+(?:proposal|draft))?\s+(?:still\s+|instead\s+|incorrectly\s+)?"
    r"(?:lists?|listed|shows?|showed|shown|states?|stated|says|said|gives?|gave|has|had|uses?|used|"
    r"reflects?|reflected|records?|recorded|contains?|includes?|carries|carried|names?|named|cites?|cited|"
    r"keeps?|kept|retains?|retained|puts?|sets?)\b"
    r"|\b(?:proposal|draft)['’]s\b"
    r"|\bin\s+the\s+(?:proposal|draft)\b)"
    rf"[^\n]*{_MONTH_DAY}",
    re.IGNORECASE,
)
_SOURCE_DATE = re.compile(
    r"\b(?:january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\s+\d{1,2}(?:,\s*\d{4})?\b",
    re.IGNORECASE,
)
_SOURCE_ROLE = re.compile(r"\b(?:notice|amendment|proposal|draft|sponsor)\b", re.IGNORECASE)
_TOOL_ARTIFACTS = {"run_extraction", "run_workflow", "run_pin_on_project"}


def _cites_proposal(ctx: RunContext["AgenticChatDeps"], nearby: str) -> bool:
    if _PROPOSAL_PAGE.search(nearby):
        return True
    refs = {int(number) for number in re.findall(r"\bS(\d+)\b", nearby, re.IGNORECASE)}
    if not refs:
        return False
    from app.services.answer_sources import kb_citations

    # Pre-fetched snippets (kb_evidence_citations) as well as streamed ones.
    for citation in kb_citations(ctx.deps):
        if citation.get("ref") in refs and "proposal" in (citation.get("document_title") or "").casefold():
            return True
    return False


def _has_uncited_document_figure(ctx: RunContext["AgenticChatDeps"], output: str) -> bool:
    """Whether any money/percentage claim lacks a page reference nearby."""
    if any(name in _TOOL_ARTIFACTS for name, _text in _tool_outputs(ctx)):
        return False
    lines = output.splitlines()
    for index, line in enumerate(lines):
        nearby = "\n".join(lines[index:index + 2])
        if _FIGURE.search(line) and not _PAGE_REFERENCE.search(nearby):
            return True
        # A proposal's own figure is not evidenced by a sponsor page cited next
        # to it. The proposal must be identifiable in the nearby citation too.
        if _PROPOSAL_FIGURE.search(line) and not _cites_proposal(ctx, nearby):
            return True
        if _PROPOSAL_DATE.search(line) and not _cites_proposal(ctx, nearby):
            return True
        if _SOURCE_ROLE.search(line) and _SOURCE_DATE.search(line) and not _PAGE_REFERENCE.search(nearby):
            return True
    return False


def _drop_uncited_source_dates(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """After one failed citation retry, omit unsupported source-date sentences."""
    lines = output.splitlines()
    kept = []
    for index, line in enumerate(lines):
        nearby = "\n".join(lines[index:index + 2])
        if _SOURCE_ROLE.search(line) and _SOURCE_DATE.search(line) and not _PAGE_REFERENCE.search(nearby):
            continue
        # A line with a page reference is cited; which page backs it is the
        # citation checks' to judge, and a correct line must never be lost.
        if _PROPOSAL_DATE.search(line) and not _cites_proposal(ctx, nearby) and not _PAGE_REFERENCE.search(nearby):
            continue
        kept.append(line)
    if len(kept) == len(lines):
        return output
    # Dropping is the whole correction: no conclusion about the dropped dates
    # is added, because none is established by the sources. When nothing is
    # left, say so rather than return an empty answer.
    text = "\n".join(kept).strip()
    return f"{text}\n" if text else UNSUPPORTED_ANSWER


_OVERAGE_EQUATION = re.compile(
    r"\$?\d[\d,]*(?:\.\d+)?\s*[−-]\s*\$?\d[\d,]*(?:\.\d+)?"
    r"\s*=\s*\$?\d[\d,]*(?:\.\d+)?\b"
)


def _has_overage_equation(output: str) -> bool:
    # Require numeric operands and a numeric result. A hyphen inside a word
    # ("direct-cost") plus an equals sign is not the requested subtraction.
    return any(_OVERAGE_EQUATION.search(line) for line in output.splitlines())


def _tool_outputs(ctx: RunContext["AgenticChatDeps"]) -> list[tuple[str, str]]:
    import json

    out = []
    for message in ctx.messages or []:
        for part in getattr(message, "parts", ()):
            if isinstance(part, ToolReturnPart):
                content = part.content
                out.append((part.tool_name or "", content if isinstance(content, str) else json.dumps(content, default=str)))
    return out


async def _document_texts(uuids: list[str]) -> list[str]:
    from app.models.document import SmartDocument

    docs = await SmartDocument.find({"uuid": {"$in": uuids[:MAX_DOCUMENTS]}}).to_list()
    return [doc.raw_text or "" for doc in docs]


async def require_calculated_figures(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Output validator: send back, once per turn, uncalculated figures about documents."""
    deps = ctx.deps
    if ctx.partial_output or deps is None:
        return output
    calculation_retry_used = getattr(deps, "calculation_retry_used", False)
    uuids = list(dict.fromkeys([*(getattr(deps, "context_document_uuids", None) or []),
                                *(getattr(deps, "documents_read", None) or [])]))
    from app.services.answer_sources import kb_citations

    has_kb = bool(kb_citations(deps))
    if (not uuids and not has_kb) or (
        not unsupported_figures(output, "") and not _QUOTED_SPAN.search(output) and not _SOURCE_DATE.search(output)
    ):
        return output
    tools = _tool_outputs(ctx)
    documents = await _document_texts(uuids)
    kb_documents = [
        citation.get("evidence_text") or citation.get("content_preview") or ""
        for citation in kb_citations(deps)
    ]
    evidence_documents = [*documents, *kb_documents]
    document_text = "\n".join(evidence_documents)
    # Deterministic derived figures are evidence too. A conditional such as
    # 25% × the documented $180,000 cap = $45,000 does not need another model
    # retry (which can truncate unrelated required sections) merely because the
    # model did not invoke the calculator for this one multiplication.
    derived = derive_figures(output, set(_money_values(document_text)), set(_percent_values(document_text)))
    sources = [*evidence_documents, *(bare_amounts_as_money(t) for t in evidence_documents),
               *(item.formula for item in derived), getattr(deps, "user_message", "") or "",
               *(tool_output_as_source(text) for name, text in tools if name != "calculate")]
    # "$304,000 (not $253,000)": the refuted figure is not a claim.
    missing = unsupported_figures(without_refuted_figures(output), "\n".join(sources))
    calculated = calculated_only(missing, output, [text for name, text in tools if name == "calculate"])
    missing = [figure for figure in missing if figure not in calculated]
    if missing and calculation_retry_used:
        # The one arithmetic retry is over, but quotation and citation checks
        # still apply to the revised answer; do not let this flag bypass them.
        missing = []
    if not missing and _OVERAGE_REQUEST.search(getattr(deps, "user_message", "") or "") and not _has_overage_equation(output):
        if not getattr(deps, "overage_retry_used", False):
            deps.overage_retry_used = True
            raise ModelRetry(OVERAGE_RETRY_INSTRUCTION)
    if not missing:
        # A verbatim quote of a KB passage or a document-reading tool result is
        # as supported as one from an attached document; the user's words are not.
        from app.services.answer_sources import non_document_sources

        quote_sources = [*evidence_documents, *non_document_sources(ctx)]
        unsupported_quotes = _unsupported_exact_quotes(output, quote_sources)
        if unsupported_quotes and not getattr(deps, "exact_quote_retry_used", False):
            deps.exact_quote_retry_used = True
            raise ModelRetry(EXACT_QUOTE_RETRY_INSTRUCTION)
        if unsupported_quotes:
            output = _paraphrase_unsupported_quotes(output, quote_sources)
        if (len(uuids) > 1 or has_kb) and _has_uncited_document_figure(ctx, output):
            if not getattr(deps, "citation_retry_used", False):
                deps.citation_retry_used = True
                raise ModelRetry(CITATION_RETRY_INSTRUCTION)
            output = _drop_uncited_source_dates(ctx, output)
        return output
    deps.calculation_retry_used = True
    shown = ", ".join(missing[:_SHOWN]) + (f" and {len(missing) - _SHOWN} more" if len(missing) > _SHOWN else "")
    raise ModelRetry(CALCULATION_RETRY_INSTRUCTION.format(figures=shown))
