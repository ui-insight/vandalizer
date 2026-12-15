"""Source-limited answers end with an actionable evidence boundary."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pydantic_ai import ModelRetry, RunContext

from app.services.kb_answer_grounding import unsupported_citations

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps

_SOURCE_LIMITED = re.compile(r"\bonly from (?:the )?(?:attached|source|document)", re.IGNORECASE)
_MISSING = re.compile(r"\b(?:not specify|not stated|not provided|missing|does not address)\b", re.IGNORECASE)
_REQUIREMENT = re.compile(r"\b(?:waiver|exception|citizenship|eligibility|page limit|required form)\b", re.IGNORECASE)
_GUIDANCE = re.compile(r"\b(?:guidance|confirm with|contact the sponsor|ask the sponsor|governing guide)\b", re.IGNORECASE)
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


CORRECTION_HISTORY_RETRY_INSTRUCTION = (
    "Your reply describes corrections or an earlier response (for example \"I corrected…\" or "
    "\"my previous response…\"). The user sees only this reply. Return the complete answer "
    "without that history, changing nothing else."
)


def suppress_correction_boilerplate(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Send a reply that narrates its own corrections back once; never edit it."""
    if ctx.partial_output:
        return output
    if _CORRECTION_META.search(output) or _PREVIOUS_RESPONSE_META.search(output):
        from app.services.answer_sources import retry_once

        retry_once(ctx, "correction_history_retry_used", CORRECTION_HISTORY_RETRY_INSTRUCTION)
    return output


SOURCE_HISTORY_RETRY_INSTRUCTION = (
    "Your reply explains how or why a document came to say what it says (when it was prepared, "
    "that it reflects an earlier version, why a date differs). The sources don't state that. "
    "Return the complete answer with those explanations removed, saying only what the sources "
    "show, changing nothing else."
)
SOURCE_ONLY_RETRY_INSTRUCTION = (
    "The user asked for an answer from the provided sources only, and your reply adds rules, "
    "regulations or databases from general knowledge. Return the complete answer using only "
    "what the sources state; where they are silent, say so."
)


def respect_source_only_boundary(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Send back once a reply that explains a document's history the sources
    don't give, or that adds general recall to a sources-only request; never
    edit it. A notice that a source contains text addressed to an AI assistant
    is the prompt-injection warning the chat prompt requires, and never matches."""
    if ctx.partial_output:
        return output
    from app.services.answer_sources import retry_once

    history = (
        _DOCUMENT_HISTORY_INFERENCE, _PROPOSAL_DATE_CAUSE, _HEDGED_PROPOSAL_DATE_EXPLANATION,
        _PROPOSAL_PREPARATION_HISTORY, _REFLECTS_ORIGINAL_DATE, _UNAMENDED_DATE_HISTORY,
        _DRAFT_PREPARATION_HISTORY,
    )
    if any(pattern.search(output) for pattern in history):
        retry_once(ctx, "source_history_retry_used", SOURCE_HISTORY_RETRY_INSTRUCTION)
    user_message = getattr(ctx.deps, "user_message", "") or ""
    recall = (_BEYOND_SOURCES, _EXTERNAL_REGULATION, _GENERAL_RA_LIMIT_RULE, _EXTERNAL_DHHS_DATABASE, _SOURCE_ONLY_ECHO)
    if _SOURCE_ONLY_REQUEST.search(user_message) and any(pattern.search(output) for pattern in recall):
        retry_once(ctx, "source_only_retry_used", SOURCE_ONLY_RETRY_INSTRUCTION)
    return output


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
    from app.services.answer_sources import kb_citations

    # KB passages pre-fetched, still pending, or already streamed this turn.
    evidence = bool(kb_citations(deps))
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
    rf"|\bthere\s+(?:is|are)\s+no\s+{_W}\b"
    rf"|\bno\s+{_W}\s+(?:process|mechanism|procedure)\s+(?:exists|is\s+available)\b",
    re.IGNORECASE,
)
# A source sentence that offers one ("may request a waiver"): a prohibition
# claim then contradicts the source, and is flagged rather than kept.
_SOURCE_WAIVER_PERMITTED = re.compile(
    rf"\b(?:may|can)\s+(?:request|apply\s+for|seek|submit)\s+(?:an?\s+)?{_W}"
    rf"|\b{_W}\s+(?:may|can)\s+be\s+(?:requested|granted|approved|considered)\b"
    # "waiver process" offers one only when nothing before it in the sentence
    # denies it: "has no waiver process", "without an exception procedure".
    rf"|(?<!\bno\s)(?<!\bnot\s)(?<!\bwithout\s)(?<!\bwithout\san\s)(?<!\bwithout\sa\s)(?<!\bno\sformal\s)"
    rf"\b{_W}\s+(?:request|process|procedure)\b(?![^.\n]{{0,20}}\b(?:not|no)\b)",
    re.IGNORECASE,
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


# What a waiver rule is about. A source's "No exceptions will be granted" on
# the deadline says nothing about the cost cap: a prohibition counts only when
# its sentence shares a subject with the reply's claim.
_WAIVER_SUBJECTS = {
    "cost": re.compile(r"\b(?:costs?|budget|caps?|ceiling|maximum|\$|amount|funding|direct|indirect|f&a|rate)\b|\$", re.IGNORECASE),
    "pages": re.compile(r"\b(?:pages?|length|word count|font|margins?|formatting)\b", re.IGNORECASE),
    "deadline": re.compile(r"\b(?:deadlines?|due|late|submission date|extensions?|on time)\b", re.IGNORECASE),
    "eligibility": re.compile(r"\b(?:eligib\w*|citizens?\w*|applicants?|PIs?|investigators?|institutions?)\b", re.IGNORECASE),
    "count": re.compile(r"\b(?:one|two|three|number of|per (?:institution|cycle|organization|applicant)|limit of)\b"
                        r"[^.\n]{0,40}\b(?:proposals?|applications?|submissions?)\b", re.IGNORECASE),
}


def _subjects(text: str) -> set[str]:
    return {name for name, pattern in _WAIVER_SUBJECTS.items() if pattern.search(text)}


def _source_states(sources: list[str], rule: re.Pattern[str], subjects: set[str] | None = None) -> bool:
    """Whether a source sentence states *rule*, not merely the source's silence on it.

    With *subjects*, the sentence must also be about one of them, read with the
    sentence before it: "The maximum request is $250,000. No exceptions will be
    granted." is about the cap.
    """
    for text in sources:
        sentences = _SENTENCE_SPLIT.split(text)
        for index, sentence in enumerate(sentences):
            if not rule.search(sentence) or _SOURCE_SILENCE.search(sentence):
                continue
            context = f"{sentences[index - 1]} {sentence}" if index else sentence
            if not subjects or subjects & _subjects(context):
                return True
    return False


def _claim_subjects(output: str) -> set[str]:
    """The subjects of the reply's waiver claims: from the sentences making
    them, else the whole reply. Empty when the reply names none."""
    claims = [
        sentence for sentence in _SENTENCE_SPLIT.split(output)
        if any(pattern.search(sentence) for pattern in _WAIVER_OVERCLAIMS)
    ]
    return set().union(*map(_subjects, claims)) or _subjects(output)


# Reply wording that reports a waiver or exception as prohibited, denied or
# nonexistent. Each is sent back when no source states such a rule.
_WAIVER_OVERCLAIMS: tuple[re.Pattern[str], ...] = (
    _WAIVER_NONEXISTENCE, _WAIVER_UNAVAILABLE, _WAIVER_INDICATED_UNAVAILABLE, _NO_WAIVER_MECHANISM,
    _NO_DOCUMENTED_WAIVER_MECHANISM, _NOTICE_HAS_NO_WAIVER_PROCESS, _WAIVER_REQUIRED_REDUCTION,
    _WAIVER_DENIAL, _READINESS_WAIVER_NOTE, _WAIVER_FORBIDDEN, _WAIVER_DENIED_LABEL,
    _WAIVER_REMOVED_POSSIBILITY, _WAIVER_PROHIBITION_LABEL, _DISALLOWED_EXCEPTIONS,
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
    block; read documents and KB or web searches come back as tool results.
    Everything the user wrote, on this turn or an earlier one, is left out:
    "Does the notice prohibit exceptions?" is a question, not a rule. So is
    what other tools return (a workflow summary, extraction values): model-
    or app-written text, not the source's rule.
    """
    from app.services.answer_sources import document_tool_texts, kb_evidence_texts, turn_prompt_texts

    deps = ctx.deps
    texts = [
        *(block for prompt in turn_prompt_texts(ctx) for block in _reference_documents(prompt)),
        *(getattr(deps, "attachment_texts", None) or []),
        *kb_evidence_texts(deps),
        # Document-reading tools only: a workflow summary or an extraction
        # value is model-written, not the notice's rule.
        *document_tool_texts(ctx),
    ]
    return [text for text in texts if text]


SPONSOR_GUIDANCE_RETRY_INSTRUCTION = (
    "Revise your answer before it is shown. {problems} Return the complete answer with every "
    "other section, figure and citation unchanged."
)
_WAIVER_OVERCLAIM_PROBLEM = (
    "It says the sources prohibit, deny or rule out a waiver or exception, but no source states "
    "that. Say only that the sources document no exception or waiver process, unless a source "
    "you can quote says otherwise."
)
_WAIVER_CONTRADICTED_PROBLEM = (
    "It says no waiver or exception is available, but a source describes a way to request one. "
    "Describe what that source says instead."
)
_CITIZENSHIP_UNSTATED_PROBLEM = (
    "It says U.S. citizenship is not required, but no source states that. Say the sources do not "
    "specify whether the PI must be a U.S. citizen."
)
_CITIZENSHIP_REQUIRED_PROBLEM = (
    "It says U.S. citizenship is not required, but a source states a citizenship requirement. "
    "Report that requirement as the source states it."
)
_GUIDANCE_PROBLEM = (
    "It reports a requirement (such as a waiver, eligibility or a required form) that the sources "
    "leave unresolved; end with a next step to confirm it with the sponsor's guidance."
)


def require_sponsor_guidance(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Send back a waiver or citizenship overclaim, or a missing sponsor-guidance step.

    The checks match the reply's wording, so they never edit it: a match the
    sources contradict, or that they do not support, sends the reply back once
    with what to fix. A source that states the rule the model reported ("No
    exceptions will be granted", "U.S. citizenship is not required") makes the
    reply correct, and it is kept as written. With no retry left, it is kept.
    """
    from app.services.answer_sources import retry_once

    deps = ctx.deps
    if ctx.partial_output or deps is None:
        return output
    problems: list[str] = []
    sources: list[str] | None = None

    def guidance_sources() -> list[str]:
        nonlocal sources
        if sources is None:
            sources = _guidance_sources(ctx)
        return sources

    if any(pattern.search(output) for pattern in _WAIVER_OVERCLAIMS) and not _source_states(
        guidance_sources(), _SOURCE_WAIVER_PROHIBITION, _claim_subjects(output),
    ):
        problems.append(
            _WAIVER_CONTRADICTED_PROBLEM if _source_states(guidance_sources(), _SOURCE_WAIVER_PERMITTED)
            else _WAIVER_OVERCLAIM_PROBLEM
        )
    if (_CITIZENSHIP_NOT_REQUIRED_LABEL.search(output) or _CITIZENSHIP_INFERENCE.search(output)) and not _source_states(
        guidance_sources(), _SOURCE_CITIZENSHIP_EXEMPTION,
    ):
        problems.append(
            _CITIZENSHIP_REQUIRED_PROBLEM if _source_states(guidance_sources(), _SOURCE_CITIZENSHIP_REQUIREMENT)
            else _CITIZENSHIP_UNSTATED_PROBLEM
        )
    user_message = getattr(deps, "user_message", "") or ""
    if (
        _SOURCE_LIMITED.search(user_message)
        and _MISSING.search(output)
        and _REQUIREMENT.search(output)
        and not _GUIDANCE.search(output)
    ):
        problems.append(_GUIDANCE_PROBLEM)
    if problems:
        retry_once(ctx, "sponsor_guidance_retry_used",
                   SPONSOR_GUIDANCE_RETRY_INSTRUCTION.format(problems=" ".join(problems)))
    return output
