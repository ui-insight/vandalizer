"""Source-limited answers end with an actionable evidence boundary."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING

from pydantic_ai import ModelRetry, RunContext

from app.services.kb_answer_grounding import unsupported_citations

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps

_SOURCE_LIMITED = re.compile(r"\bonly from (?:the )?(?:attached|source|document)", re.IGNORECASE)
_MISSING = re.compile(r"\b(?:not specify|not stated|not provided|missing|does not address)\b", re.IGNORECASE)
_REQUIREMENT = re.compile(r"\b(?:waiver|exception|citizenship|eligibility|page limit|required form)\b", re.IGNORECASE)
_GUIDANCE = re.compile(r"\b(?:guidance|confirm with|contact the sponsor|ask the sponsor|governing guide)\b", re.IGNORECASE)
_SENTENCE = (
    "For requirements the sources leave unresolved, obtain sponsor guidance before "
    "relying on an assumption or exception."
)
_CITIZENSHIP_INFERENCE = re.compile(
    r"\b(?:the\s+)?(?:sources?|sponsor\s+notice|notice|documents?)\s+"
    r"(?:do|does)\s+not\s+require\s+(?:u\.?s\.?|united\s+states)\s+citizenship\b\.?"
    r"|\b(?:u\.?s\.?|united\s+states)\s+citizenship\s+is\s+not\s+required\b\.?",
    re.IGNORECASE,
)
_CITIZENSHIP_NOT_REQUIRED_LABEL = re.compile(
    r"(\*\*PI citizenship requirement:\*\*\s*)Not required\b\.?",
    re.IGNORECASE,
)
_SOURCE_ONLY_REQUEST = re.compile(r"\b(?:answer|use|respond)[^\n]*\bonly from\b|\bonly from (?:this|the) knowledge base\b", re.IGNORECASE)
_BEYOND_SOURCES = re.compile(r"\n?\s*_?Beyond the retrieved sources:_?[\s\S]*$", re.IGNORECASE)
_WAIVER_UNAVAILABLE = re.compile(r"\bNo waiver (?:is|are) (?:assumed or available|available)\b\.?", re.IGNORECASE)
_DISALLOWED_EXCEPTIONS = re.compile(
    r"\b((?:The\s+)?(?:sponsor\s+notice|notice|sources?)\s+)(?:disallows?|prohibits?)(?:\s+any)?\s+exceptions?\b\.?",
    re.IGNORECASE,
)
_DOCUMENT_HISTORY_INFERENCE = re.compile(
    r"\s*This suggests (?:the )?(?:internal tracking document|proposal draft) was not updated\b[^.\n]*\.?",
    re.IGNORECASE,
)
_PROPOSAL_DATE_CAUSE = re.compile(
    r"\s+because\s+(?:it|that\s+date|the\s+proposal(?:\s+draft)?|the\s+draft)\s+(?:likely\s+)?reflects?\b.*?"
    r"(?=\s*\[[^\]\n]+\]|\.(?:\s|$)|\n|$)",
    re.IGNORECASE,
)
_PROPOSAL_PREPARATION_HISTORY = re.compile(
    r"(?:^|\n)\s*(?:The\s+)?(?:proposal(?:\s+draft)?|draft(?:\s+proposal)?)\s+(?:likely\s+)?reflects?\b"
    r"[^\n]*\b(?:pre-amendment|prepared|incorporated|reviewed)\b[^\n]*(?:\n|$)",
    re.IGNORECASE,
)
_HEDGED_PROPOSAL_DATE_EXPLANATION = re.compile(
    r"The proposal draft likely (?:reflects|shows)\b[^.\n]*\.?",
    re.IGNORECASE,
)
_REFLECTS_ORIGINAL_DATE = re.compile(r"\breflects the\s+(?:\*?original\*?)\s+sponsor date\b", re.IGNORECASE)
_UNAMENDED_DATE_HISTORY = re.compile(
    r"\s*This is an internal tracking date based on the unamended notice\.?",
    re.IGNORECASE,
)
_DRAFT_PREPARATION_HISTORY = re.compile(
    r"\s*The draft was prepared before the amendment was issued\.?(?:\n|$)",
    re.IGNORECASE,
)
_GENERAL_RA_LIMIT_RULE = re.compile(
    r"[^\n]*\bIn research administration,[^.\n]*\.?\s*",
    re.IGNORECASE,
)
_EXTERNAL_DHHS_DATABASE = re.compile(
    r"\s+or the DHHS Cost Allocation (?:Services database|Services website|website)",
    re.IGNORECASE,
)
_SOURCE_ONLY_ECHO = re.compile(r"(?:^|\n)\s*Answer only from this knowledge base:\s*(?:The rate is not stated\.?)?", re.IGNORECASE)
_SOURCE_GROUP_RE = re.compile(r"\[Source:\s*([^\]]+)\]", re.IGNORECASE)
_EMPTY_MARKDOWN_BULLET = re.compile(r"(?:^|\n)\s*(?:[*-]|`)\s*(?=\n|$)")
_WAIVER_NONEXISTENCE = re.compile(
    r"\b(?:The\s+)?(?:attached documents|sponsor notice|notice)\s+(?:explicitly\s+)?(?:states?|confirms?)\s+(?:that\s+)?"
    r"(?:(?:an exception or waiver process|no exception or waiver process)\s+does not exist|no waiver process exists)\b"
    r"(?:\s+for the cost limit)?\.?",
    re.IGNORECASE,
)
_EXTERNAL_REGULATION = re.compile(r"[^\n]*\b2\s*CFR\s*200\b[^\n]*(?:\n|$)", re.IGNORECASE)
_CORRECTION_META = re.compile(
    r"^(?:Here is the corrected(?:\s+[A-Za-z-]+)*\s+(?:review|summary|results?)[^\n]*|You(?:'|’)re right[^\n]*|Here are (?:the )?corrected (?:extraction )?results?[^\n]*|I will correct the quotations[^\n]*)\n+",
    re.IGNORECASE | re.MULTILINE,
)
_PREVIOUS_RESPONSE_META = re.compile(r"\n?The quotation marks in the previous response were accurate[^\n]*(?:\n|$)", re.IGNORECASE)
_WAIVER_INDICATED_UNAVAILABLE = re.compile(r"which the notice indicates is not available\b", re.IGNORECASE)
_NO_WAIVER_MECHANISM = re.compile(r"\band no mechanism exists to waive this limit\b\.?", re.IGNORECASE)
_NOTICE_HAS_NO_WAIVER_PROCESS = re.compile(
    r"\bThe notice states there is\s+(?:\*\*)?no exception or waiver process(?:\*\*)?\b",
    re.IGNORECASE,
)
_WAIVER_REQUIRED_REDUCTION = re.compile(
    r"\s*,?\s*meaning the\s+(?:\*\*)?\$[\d,]+(?:\*\*)?\s+overage must be resolved by reducing the budget\.?",
    re.IGNORECASE,
)
_WAIVER_DENIAL = re.compile(
    r"\bdenies\s+(?:a|an|any)\s+(?:waiver|exception)(?:\s+or\s+(?:waiver|exception))?\s+process\b",
    re.IGNORECASE,
)
_READINESS_WAIVER_NOTE = re.compile(
    r",?\s*and no exception is documented in the readiness notes\b[^.\n]*\.?",
    re.IGNORECASE,
)
_WAIVER_FORBIDDEN = re.compile(r"\bforbids?\s+exceptions?\b", re.IGNORECASE)
_WAIVER_DENIED_LABEL = re.compile(r"\bWaiver/exception denied\b", re.IGNORECASE)
_WAIVER_REMOVED_POSSIBILITY = re.compile(
    r"\bexplicitly removed the possibility of waivers\b",
    re.IGNORECASE,
)
_WAIVER_PROHIBITION_LABEL = re.compile(
    r"\bExplicit prohibition of (?:waivers?|exceptions?)\b",
    re.IGNORECASE,
)
_NO_DOCUMENTED_WAIVER_MECHANISM = re.compile(
    r"\band no waiver mechanism exists\b",
    re.IGNORECASE,
)


def suppress_correction_boilerplate(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Remove invented correction history after all output retries finish."""
    if ctx.partial_output:
        return output
    cleaned = _CORRECTION_META.sub("", output)
    cleaned = _PREVIOUS_RESPONSE_META.sub("", cleaned)
    if cleaned == output:
        return output
    return cleaned.rstrip() + "\n"


def respect_source_only_boundary(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Do not smuggle general recall into a request explicitly limited to sources."""
    if ctx.partial_output:
        return output
    # A notice that a source contains text addressed to an AI assistant is the
    # prompt-injection warning the chat prompt requires; it is never removed.
    cleaned = _DOCUMENT_HISTORY_INFERENCE.sub("", output)
    cleaned = _PROPOSAL_DATE_CAUSE.sub("", cleaned)
    cleaned = _HEDGED_PROPOSAL_DATE_EXPLANATION.sub(
        "The retrieved sources do not establish why the proposal draft shows another date.",
        cleaned,
    )
    cleaned = _PROPOSAL_PREPARATION_HISTORY.sub("\n", cleaned)
    cleaned = _REFLECTS_ORIGINAL_DATE.sub("matches the original sponsor date", cleaned)
    cleaned = _UNAMENDED_DATE_HISTORY.sub("", cleaned)
    cleaned = _DRAFT_PREPARATION_HISTORY.sub("", cleaned)
    cleaned = _CORRECTION_META.sub("", cleaned)
    cleaned = _PREVIOUS_RESPONSE_META.sub("", cleaned)
    cleaned = _EMPTY_MARKDOWN_BULLET.sub("", cleaned)
    user_message = getattr(ctx.deps, "user_message", "") or ""
    if _SOURCE_ONLY_REQUEST.search(user_message):
        cleaned = _BEYOND_SOURCES.sub("", cleaned)
        cleaned = _EXTERNAL_REGULATION.sub("", cleaned)
        cleaned = _GENERAL_RA_LIMIT_RULE.sub("", cleaned)
        cleaned = _EXTERNAL_DHHS_DATABASE.sub("", cleaned)
        cleaned = _SOURCE_ONLY_ECHO.sub("", cleaned)
    if cleaned == output:
        return output
    return cleaned.rstrip() + "\n"


_KB_CITATION_RETRY_INSTRUCTION = (
    "Your answer cites a source page for a claim that page does not support. Return the complete "
    "answer using only retrieved supporting pages, or remove the unsupported claim and its citation. "
    "Do not attach a readiness-notes page to a date or budget claim."
)
_AMENDMENT_UNCITED = re.compile(
    r"^(?=.*\bamendment\b)(?=.*\bunchanged\b)(?![^\n]*\[[^\]\n]*amendment[^\]\n]*p{1,2}\.?\s*\d)[^\n]*$",
    re.IGNORECASE | re.MULTILINE,
)
_AMENDMENT_CITATION_RETRY_INSTRUCTION = (
    "Your amendment-unchanged claim has no amendment page citation. Return the complete answer "
    "with the supporting amendment filename and page, or remove that claim without changing scope."
)


def require_supported_kb_citations(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Retry one wrong KB citation, then remove lines that still misuse a page."""
    if ctx.partial_output:
        return output
    deps = ctx.deps
    citations = [
        *(getattr(deps, "kb_evidence_citations", None) or []),
        *[
            citation
            for annotations in (getattr(deps, "citation_annotations", None) or {}).values()
            for citation in annotations
        ],
    ]
    if not citations:
        return output
    from app.services.chat_service import expand_snippet_refs

    expanded = expand_snippet_refs(output, citations)
    texts: dict[str, str] = {}
    for citation in citations:
        label = citation.get("cite_label") or citation.get("document_title") or "Source"
        texts[label] = f"{texts.get(label, '')}\n{citation.get('evidence_text') or citation.get('content_preview') or ''}"
    miscited = unsupported_citations(expanded, texts, getattr(deps, "user_message", "") or "")
    if not miscited:
        return output
    if not getattr(deps, "kb_citation_retry_used", False):
        deps.kb_citation_retry_used = True
        raise ModelRetry(_KB_CITATION_RETRY_INSTRUCTION)
    return _drop_miscited_paragraphs(expanded, miscited)


def _drop_miscited_paragraphs(output: str, miscited: list[str]) -> str:
    """Drop unsupported claims, not valid neighbors or valid sources in a group."""
    miscited_folded = {cited.casefold() for cited in miscited}
    kept: list[str] = []
    for paragraph in re.split(r"\n\s*\n", output):
        source_only = _SOURCE_GROUP_RE.fullmatch(paragraph.strip())
        if source_only:
            labels = [label.strip() for label in source_only.group(1).split(";")]
            if labels and all(label.casefold() in miscited_folded for label in labels):
                # A citation-only paragraph supports the claim immediately
                # before it; rejecting its only page rejects that claim too.
                if kept:
                    kept.pop()
                continue
        sentences = []
        drop_paragraph = False
        for sentence in re.split(r"(?<=[.!?])\s+(?!\d)", paragraph):
            drop_sentence = False

            def clean_group(match: re.Match[str]) -> str:
                nonlocal drop_sentence
                labels = [label.strip() for label in match.group(1).split(";")]
                supported = [label for label in labels if label.casefold() not in miscited_folded]
                if not supported:
                    drop_sentence = True
                    return ""
                return f"[Source: {'; '.join(supported)}]"

            cleaned = _SOURCE_GROUP_RE.sub(clean_group, sentence)
            if drop_sentence and "\n" in paragraph:
                # Bullets belong to the lead claim; do not leave them behind
                # after that claim's only supporting page is rejected.
                drop_paragraph = True
                break
            if not drop_sentence and cleaned.strip():
                sentences.append(cleaned.strip())
        if drop_paragraph:
            continue
        if sentences:
            kept.append(" ".join(sentences))
    if not kept:
        return "The retrieved sources do not support that answer.\n"
    return "\n\n".join(kept).rstrip() + "\n"


def require_no_miscited_sources(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Recheck KB citations after later validators have revised the answer."""
    if ctx.partial_output:
        return output
    deps = ctx.deps
    from app.services.chat_service import _miscited_sources, expand_snippet_refs

    user_message = getattr(deps, "user_message", "") or ""
    evidence = [
        *(getattr(deps, "kb_evidence_citations", None) or []),
        *[
            citation
            for annotations in (getattr(deps, "citation_annotations", None) or {}).values()
            for citation in annotations
        ],
    ]
    if evidence:
        expanded = expand_snippet_refs(output, evidence)
        texts: dict[str, str] = {}
        for citation in evidence:
            label = citation.get("cite_label") or citation.get("document_title") or "Source"
            texts[label] = (
                f"{texts.get(label, '')}\n"
                f"{citation.get('evidence_text') or citation.get('content_preview') or ''}"
            )
        miscited = unsupported_citations(expanded, texts, user_message)
    else:
        miscited = _miscited_sources(
            output,
            user_message,
            [],
            [],
            list(ctx.messages or []),
            kbs_attached=bool(getattr(deps, "active_kb_uuid", None)),
        )
    if not miscited:
        return output
    if not getattr(deps, "kb_citation_retry_used", False):
        deps.kb_citation_retry_used = True
        raise ModelRetry(_KB_CITATION_RETRY_INSTRUCTION)
    return _drop_miscited_paragraphs(expanded if evidence else output, miscited)


def require_source_membership(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Recheck document-role citations after all other output revisions."""
    if ctx.partial_output:
        return output
    from app.services.calculation_claims import (
        CITATION_RETRY_INSTRUCTION,
        _drop_uncited_source_dates,
        _has_uncited_document_figure,
    )

    deps = ctx.deps
    uuids = getattr(deps, "context_document_uuids", None) or []
    evidence = (
        getattr(deps, "citation_annotations", None)
        or getattr(deps, "kb_evidence_citations", None)
    )
    if _AMENDMENT_UNCITED.search(output) and (len(uuids) >= 2 or evidence):
        if not getattr(deps, "citation_retry_used", False):
            deps.citation_retry_used = True
            raise ModelRetry(_AMENDMENT_CITATION_RETRY_INSTRUCTION)
        return _AMENDMENT_UNCITED.sub("", output).strip() + "\n"
    if (len(uuids) < 2 and not evidence) or not _has_uncited_document_figure(ctx, output):
        return output
    if not getattr(deps, "citation_retry_used", False):
        deps.citation_retry_used = True
        raise ModelRetry(CITATION_RETRY_INSTRUCTION)
    return _drop_uncited_source_dates(ctx, output)


# A source sentence that rules out a waiver or exception: the same rule the
# reply asserts when it says the notice "prohibits/denies exceptions" or that
# "no waiver process exists". Only this keeps such a claim as written.
_W = r"(?:waivers?|exceptions?|exemptions?)"
_SOURCE_WAIVER_PROHIBITION = re.compile(
    rf"\bno\s+(?:\w+\s+){{0,2}}?{_W}\s+(?:will|shall|may|can|are|is)\s+(?:be\s+)?"
    r"(?:granted|made|considered|allowed|permitted|approved|accepted|available)\b"
    rf"|\b{_W}\s+(?:\w+\s+){{0,4}}?(?:will|shall|may|can|are|is)\s+not\s+(?:be\s+)?"
    r"(?:granted|made|considered|allowed|permitted|approved|accepted|available)\b"
    rf"|\b{_W}\s+(?:\w+\s+){{0,4}}?(?:are|is|will be|shall be)\s+(?:prohibited|forbidden|disallowed|denied|unavailable)\b"
    rf"|\b(?:prohibits?|forbids?|disallows?|bars?)\s+(?:\w+\s+){{0,3}}?{_W}"
    rf"|\b(?:requests?\s+for\s+(?:an?\s+)?{_W})\s+(?:will|shall)\s+(?:be\s+)?(?:denied|refused|rejected)\b"
    r"|\b(?:cannot|can\s?not|will\s+not|won['’]t|shall\s+not|may\s+not)\s+be\s+waived\b"
    r"|\bwithout\s+exception\b"
    rf"|\bthere\s+(?:is|are)\s+no\s+{_W}\b"
    rf"|\bno\s+{_W}\s+(?:process|mechanism|procedure)\s+(?:exists|is\s+available)\b",
    re.IGNORECASE,
)
# A source sentence that offers one ("may request a waiver"): a prohibition
# claim then contradicts the source, and is flagged rather than kept.
_SOURCE_WAIVER_PERMITTED = re.compile(
    rf"\b(?:may|can)\s+(?:request|apply\s+for|seek|submit)\s+(?:an?\s+)?{_W}"
    rf"|\b{_W}\s+(?:may|can)\s+be\s+(?:requested|granted|approved|considered)\b"
    rf"|\b{_W}\s+(?:request|process|procedure)\b(?![^.\n]{{0,20}}\b(?:not|no)\b)",
    re.IGNORECASE,
)
_WAIVER_CONTRADICTION_NOTE = (
    "Note: the sources describe a way to request a waiver or exception; check it before "
    "relying on any statement above that none is available."
)
# A source sentence exempting the PI from citizenship: the same rule as the
# reply's "citizenship is not required".
_SOURCE_CITIZENSHIP_EXEMPTION = re.compile(
    r"\bcitizenship\s+(?:is|are)\s+not\s+(?:required|a\s+requirement|necessary)\b"
    r"|\bno\s+citizenship\s+(?:requirement|restriction)s?\b"
    r"|\bregardless\s+of\s+(?:citizenship|nationality)\b"
    r"|\b(?:need|needs)\s+not\s+be\s+(?:an?\s+)?(?:u\.?s\.?\s+)?citizens?\b"
    r"|\b(?:does|do)\s+not\s+(?:need|have)\s+to\s+be\s+(?:an?\s+)?(?:u\.?s\.?\s+)?citizens?\b"
    r"|\bnot\s+required\s+to\s+be\s+(?:an?\s+)?(?:u\.?s\.?\s+)?citizens?\b"
    r"|\bnot\s+(?:restricted|limited)\s+to\s+(?:u\.?s\.?\s+)?citizens\b"
    r"|\bopen\s+to\s+(?:non-?citizens|foreign\s+nationals|all\s+nationalities)\b",
    re.IGNORECASE,
)
# A source sentence imposing it ("The PI must be a U.S. citizen").
_SOURCE_CITIZENSHIP_REQUIREMENT = re.compile(
    r"\bmust\s+be\s+(?:an?\s+)?(?:u\.?s\.?|united\s+states)\s+citizens?\b"
    r"|\b(?:u\.?s\.?|united\s+states)\s+citizenship\s+(?:is\s+)?required\b"
    r"|\b(?:only|limited\s+to|restricted\s+to)\s+(?:u\.?s\.?\s+)?citizens\b"
    r"|\bcitizens?\s+(?:or|and)\s+permanent\s+residents?\s+(?:only|are\s+eligible)\b",
    re.IGNORECASE,
)
# A sentence that only says the source is silent ("This notice does not give an
# exception or waiver process", "does not specify citizenship eligibility")
# states no rule, so the model may not turn it into a prohibition or exemption.
_SOURCE_SILENCE = re.compile(
    r"\b(?:does|do|did)\s+not\s+(?:give|specify|describe|address|establish|provide|mention|state|"
    r"document|include|list|identify|discuss|define)\b"
    r"|\bnot\s+(?:specified|stated|documented|described|addressed|mentioned|provided)\b"
    r"|\bis\s+silent\b",
    re.IGNORECASE,
)
# "U.S." and "No." do not end a sentence.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])(?<!\b[A-Za-z]\.)(?<!\bNo\.)\s+|\n+")


def _source_states(sources: list[str], rule: re.Pattern[str]) -> bool:
    """Whether a source sentence states *rule*, not merely the source's silence on it."""
    return any(
        rule.search(sentence) and not _SOURCE_SILENCE.search(sentence)
        for text in sources
        for sentence in _SENTENCE_SPLIT.split(text)
    )


_WAIVER_REWRITES: tuple[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]], ...] = (
    (_WAIVER_NONEXISTENCE, "The notice does not give an exception or waiver process."),
    (_WAIVER_UNAVAILABLE, "No waiver can be assumed from these sources."),
    (_WAIVER_INDICATED_UNAVAILABLE, "for which the notice documents no process"),
    (_NO_WAIVER_MECHANISM, "and the notice documents no waiver mechanism"),
    (_NO_DOCUMENTED_WAIVER_MECHANISM, "and the notice documents no waiver mechanism"),
    (_NOTICE_HAS_NO_WAIVER_PROCESS, "The notice does not give an exception or waiver process"),
    (_WAIVER_REQUIRED_REDUCTION, ""),
    (_WAIVER_DENIAL, "documents no exception or waiver process"),
    (_READINESS_WAIVER_NOTE, ""),
    (_WAIVER_FORBIDDEN, "documents no exception process"),
    (_WAIVER_DENIED_LABEL, "Waiver/exception not documented"),
    (_WAIVER_REMOVED_POSSIBILITY, "documents no waiver process"),
    (_WAIVER_PROHIBITION_LABEL, "No documented waiver process"),
    (
        _DISALLOWED_EXCEPTIONS,
        lambda match: (
            f"{match.group(1)}provides no exception or waiver process"
            f"{'.' if match.group(0).rstrip().endswith('.') else ''}"
        ),
    ),
)


def _reference_documents(prompt: str) -> list[str]:
    """The reference-document blocks of one user prompt, without the user's words."""
    from app.services.chat_service import REFERENCE_DOCUMENTS_BEGIN, REFERENCE_DOCUMENTS_END

    blocks = []
    rest = prompt
    while REFERENCE_DOCUMENTS_BEGIN in rest:
        _, _, rest = rest.partition(REFERENCE_DOCUMENTS_BEGIN)
        block, found, rest = rest.partition(REFERENCE_DOCUMENTS_END)
        blocks.append(block)
        if not found:
            break
    return blocks


def _guidance_sources(ctx: RunContext["AgenticChatDeps"]) -> list[str]:
    """The source texts the model saw, without a database read or any user request.

    Attached documents ride on the user prompt inside the reference-documents
    block; read documents, KB searches and other tools come back as tool
    results. Everything the user wrote, on this turn or an earlier one, is left
    out: "Does the notice prohibit exceptions?" is a question, not a rule.
    """
    from app.services.answer_sources import kb_evidence_texts, tool_text_leaves, turn_prompt_texts

    deps = ctx.deps
    texts = [
        *(block for prompt in turn_prompt_texts(ctx) for block in _reference_documents(prompt)),
        *(getattr(deps, "attachment_texts", None) or []),
        *kb_evidence_texts(deps),
        *tool_text_leaves(ctx),
    ]
    return [text for text in texts if text]


def require_sponsor_guidance(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Bound waiver/citizenship overclaims, and add a sponsor-guidance next step.

    The rewrites apply only when no source states the rule the model asserted:
    a source that says "No exceptions will be granted" or "U.S. citizenship is
    not required" makes the model's report of it correct, so it is kept.
    """
    deps = ctx.deps
    sources = _guidance_sources(ctx)
    if not _source_states(sources, _SOURCE_WAIVER_PROHIBITION):
        if _source_states(sources, _SOURCE_WAIVER_PERMITTED):
            # The source offers a waiver: weakening "prohibits" to "documents no
            # process" would still be wrong, so flag the contradiction instead.
            if any(pattern.search(output) for pattern, _ in _WAIVER_REWRITES) and _WAIVER_CONTRADICTION_NOTE not in output:
                output = f"{output.rstrip()}\n\n{_WAIVER_CONTRADICTION_NOTE}\n"
        else:
            for pattern, replacement in _WAIVER_REWRITES:
                output = pattern.sub(replacement, output)
    if not _source_states(sources, _SOURCE_CITIZENSHIP_EXEMPTION):
        if _source_states(sources, _SOURCE_CITIZENSHIP_REQUIREMENT):
            label, sentence = r"\1Required by the sources", "The sources state a citizenship requirement."
        else:
            label, sentence = r"\1Not stated", "The sources do not specify whether the PI must be a US citizen."
        output = _CITIZENSHIP_NOT_REQUIRED_LABEL.sub(label, output)
        output = _CITIZENSHIP_INFERENCE.sub(sentence, output)
    user_message = getattr(deps, "user_message", "") or ""
    if (
        ctx.partial_output
        or not _SOURCE_LIMITED.search(user_message)
        or not _MISSING.search(output)
        or not _REQUIREMENT.search(output)
        or _GUIDANCE.search(output)
    ):
        return output
    return f"{output.rstrip()}\n\n{_SENTENCE}\n"
