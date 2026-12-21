"""A knowledge-base chat turn with no evidence: say so, never recall.

When every attached knowledge base returned nothing for a message, chat used
to fall into rules that allowed "general questions from your own knowledge".
Measured over 505 questions on 14 knowledge bases (2026-10-23): 19% of the
answerable questions retrieved nothing, and the model then answered from
memory 89% of the time, uncited, unchecked and never once correct; 23 of 23
development questions the bases cannot answer got an answer from memory, some
with invented or superseded specifics ("due 30 days after the award year", a
"15%" cap, a "$215,000" salary cap). A wrong answer with no source behind it
reads exactly like a right one with a source.

So a turn without evidence refuses: it says what was searched, that nothing
there matched, and how to ask so a passage can match — and it states no rule,
requirement, figure or procedure from memory. The turn's rules
(``llm_service.PROJECT_KB_EMPTY_RULES``) ask the model for that, but a prompt
cannot make a model comply, so the finished answer is read before anyone sees
it (chat holds it back while the model writes) and :func:`leaked_statements`
lists what it says that no source behind this turn gave it: not the
conversation so far, not a tool result, not the knowledge bases' own source
list. An answer that leaks anything is replaced by :func:`refusal`. A turn in
which the agent's own knowledge-base search did return passages has evidence
after all, and is answered and checked like any other.

Requests that need nothing from a knowledge base — reshaping an earlier
answer, drafting from the conversation, a greeting — are still answered: what
they say is either carried over from the conversation or, for a drafting
request, held only to stating no rule or figure of its own.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable, Optional

from app.services.kb_answer_grounding import _content_words, unsupported_figures

# A clause needs this share of its content words in the turn's sources to
# count as carried over (an earlier answer reshaped into a table or a shorter
# list keeps nearly all of its words; a rule recalled from memory keeps few).
CARRIED_SHARE = 0.6
# A clause with fewer content words than this says nothing to check
# ("Sure.", "Here is the table:").
MIN_CONTENT_WORDS = 4

# A suggestion passes only when it adds at most this many words of its own,
# outside its quoted examples: words that are not about searching and asking
# (_PROCESS_WORDS), not the question's, and not carried over. "Try asking
# about the disclosure timelines" adds one; "try asking OSP, who approves
# rebudgeting under 25 percent" adds more.
MAX_NEW_WORDS = 2

# A clause that reports the search came up empty ("I couldn't find …",
# "no passage matched", "I'm not seeing any passages", "I don't have the
# policy wording"), or that a source does not cover something ("the
# knowledge base does not state …"). The second kind needs a word for the
# source in the clause: "is not included in MTDC" states a rule.
_NOT_FOUND_RE = re.compile(
    r"\b(?:(?:(?:could|did|was|were|is|are|have|has)\s*(?:n['’]t|\s+not)|ca(?:n['’]t|nnot|n\s+not)|am\s+not)"
    r"(?:\s+(?:been\s+)?able\s+to)?\s+"
    r"(?:find|locate|retrieve|match|see|pull|confirm|verify|identify|surface|return|turn\s+up|be\s+found|tell|"
    r"say|determine|answer|point\s+to|quote|cite)|"
    r"i\s+(?:(?:could|can|will|do)\s*(?:n['’]t|\s+not)|won['’]t|cannot|am\s+(?:unable|not\s+able)\s+to)"
    r"(?:\s+able\s+to)?\s+(?:read|open|access|inspect|extract|propose|infer)|"
    r"i\s+have\s*(?:n['’]t|\s+not)\s+(?:inferred|proposed)\s+(?:any\s+)?(?:obligations?|deadlines?|reports?|restrictions?)\s+from\s+(?:the\s+|their\s+)?filenames?|"
    r"i\s+do(?:n['’]t|\s+not)\s+have|you\s+do(?:n['’]t|\s+not)\s+have\s+access|"
    r"access\s+was\s+(?:denied|refused)|(?:document|file|source)s?\s+(?:is|are)\s+(?:unreadable|inaccessible)|"
    r"(?:not|n['’]t)\s+(?:seeing|finding|getting)|"
    r"(?:i\s+am|i['’]m|we\s+are|we['’]re)\s+(?:unable|not\s+able)\s+to|"
    r"nothing\s+(?:was\s+|came\s+up|in\b|there\b|matched|that\b|about\b|found|retrieved|relevant)|"
    r"no\s+(?:specific\s+|relevant\s+|matching\s+)?(?:policy\s+)?(?:passages?|snippets?|results?|match(?:es)?|"
    r"text|information|content|guidance|excerpts?|sources?)\b|"
    r"none\s+of\s+(?:the|those|these|its|them)(?:\s+(?:passages?|snippets?|excerpts?|sources?|documents?|files?|results?|knowledge[\s-]bases?|kbs?))?\s+(?:yielded|returned|matched|contained|covered|addressed|included|stated|mentioned|had|have)\b|"
    r"not\s+(?:found|retrieved|returned)|(?:returned|found|yielded|surfaced)\s+(?:nothing|no\b)|"
    r"did\s*(?:n['’]t|\s+not)\s+(?:return|yield|surface|bring\s+up|turn\s+up))",
    re.IGNORECASE,
)
# A recalled rule smuggled behind an absence/access-denied prefix via a
# conjunction or dash without a comma ("Access was denied and NSF requires ...",
# "I cannot open the PDF because NSF policy mandates ...").
_SMUGGLED_JOIN_RE = re.compile(r"\b(?:and|so|because|since|while|as)\b|[—–]", re.IGNORECASE)
_EMBEDDED_INTERROGATIVE_TAIL_RE = re.compile(r"\b(?:whether|if)\b([^.!?;:,]{0,80})$", re.IGNORECASE)
_CLAUSE_VERB_RE = re.compile(
    r"\b(?:is|are|was|were|must|shall|requires?|can|could|will|would|may|might|does|do|did|has|have)\b",
    re.IGNORECASE,
)
_SMUGGLED_RULE_PREDICATE_RE = re.compile(
    r"(?:\b(?:must|shall|requires?|mandat\w*|stipulat\w*|prohibit\w*|forbid\w*|"
    r"needs?\s+to|ha(?:s|ve)\s+to|may\s+not|"
    r"(?:is|are|was|were)(?:\s+not|n['’]t)?\s+(?:required|mandatory|(?:un)?allowable|allowed|permitted|permissible|(?:in)?eligib\w*|exempt\w*))\b|"
    r"(?<!\bi\s)(?<!\bwe\s)\bca(?:n['’]t|nnot|n\s+not)\b)",
    re.IGNORECASE,
)


def _has_smuggled_rule(clause: str) -> bool:
    """Whether *clause* smuggles an asserted policy rule after a conjunction or
    dash, while allowing compound embedded interrogatives ("whether A and B
    require/are allowable...") and title-case headings ("Subpart E—Required
    Prior Approval")."""
    for m in _SMUGGLED_JOIN_RE.finditer(clause):
        before = clause[:m.start()]
        if m.group(0).lower() == "and":
            inter = _EMBEDDED_INTERROGATIVE_TAIL_RE.search(before)
            if inter and not _CLAUSE_VERB_RE.search(inter.group(1)):
                continue
        after = clause[m.end(): m.end() + 140]
        # Strip embedded "whether ..." topics after the joiner so "does not
        # cover A and does not state whether B is allowable" is not flagged.
        after_asserted = re.sub(r"\bwhether\b.*$", "", after, flags=re.IGNORECASE)
        if _SMUGGLED_RULE_PREDICATE_RE.search(after_asserted):
            return True
    return False
# The clause is about the search or the next step, not the subject.
_META_RE = re.compile(
    r"\b(?:let\s+me|i\s+can\s+then|we\s+can|will\s+let\s+me|so\s+(?:i|we)\s+can|i['’]ll\s+be\s+able|"
    r"to\s+give\s+you|to\s+answer\s+(?:this|your|that)|i\s+can\s+(?:retrieve|search|look|pull|answer|help))\b",
    re.IGNORECASE,
)
_NOT_COVERED_RE = re.compile(
    r"\b(?:(?:does|do|did)\s*(?:n['’]t|\s+not)\s+(?:state|say|contain|cover|address|mention|include|list|"
    r"specify|discuss|hold|have|define|describe|provide|appear)|(?:is|are)\s*(?:n['’]t|\s+not)\s+(?:in|part\s+of|"
    r"among|covered|included|listed|mentioned|stated|addressed)|not\s+(?:covered|stated|mentioned|listed|"
    r"included|addressed|present))\b",
    re.IGNORECASE,
)
_SOURCE_WORD_RE = re.compile(
    r"\b(?:knowledge[\s-]bases?|kbs?|sources?|passages?|snippets?|documents?|retriev\w*|search\w*|results?|"
    r"stored|connected|attached|selected|the\s+text|this\s+chat)\b",
    re.IGNORECASE,
)
# "… generally, NSF requires …" in a clause about the search is content
# again. ("But …" opens a clause of its own, see _CLAUSE_RE.)
_CONTRAST_RE = re.compile(
    r"\b(?:generally|typically|usually|commonly|normally|in\s+general|often|standard|common\s+practice|"
    r"most\s+(?:agencies|sponsors|institutions|universities))\b",
    re.IGNORECASE,
)
# Used ONLY on workspace-catalog turns (never normal KB turns) so tool
# descriptions like "standard Notices of Award" do not falsely trip contrast,
# while still requiring no _RULE_RE policy claim in the clause.
_WORKSPACE_CONTRAST_RE = re.compile(
    r"\b(?:generally|typically|usually|commonly|normally|in\s+general|often|"
    r"standard(?!\s+(?:notices?|noas?|forms?|templates?|extractions?|workflows?)\b)|"
    r"common\s+practice|most\s+(?:agencies|sponsors|institutions|universities))\b",
    re.IGNORECASE,
)
# The clause tells the user how to ask or where to look ("Try naming …",
# "Using an exact phrase in quotes …", "If you're after X, mention …").
_SUGGESTION_RE = re.compile(
    r"(?:^|[—–]\s*)[^\w\n]{0,4}(?:(?:please|but|you\s+(?:can|could|may|might)(?:\s+also)?(?:\s+(?:want|need)\s+to)?|i\s+(?:can|could|suggest|"
    r"recommend)|or|and|by|then|also|first|next)\s+|(?:if|to|for|when|once)\b[^,\n]{0,80},\s*){0,5}(?:try(?:ing)?|ask(?:ing)?|"
    r"re-?ask|rephras(?:e|ing)|re-?word(?:ing)?|nam(?:e|ing)|search(?:ing)?|check(?:ing)?|consult(?:ing)?|"
    r"contact(?:ing)?|open(?:ing)?|upload(?:ing)?|add(?:ing)?|includ(?:e|ing)|specify(?:ing)?|us(?:e|ing)|"
    r"look(?:ing)?|refer(?:ring)?|referenc(?:e|ing)|provid(?:e|ing)|attach(?:ing)?|select(?:ing)?|quot(?:e|ing)|"
    r"mention(?:ing)?|giv(?:e|ing)|confirm(?:ing)?|verify(?:ing)?|retry(?:ing)?|wait(?:ing)?|shar(?:e|ing)|"
    r"ensur(?:e|ing)|(?:make|be)\s+sure|double-?check(?:ing)?|consider(?:ing)?|phras(?:e|ing)|pinpoint(?:ing)?|"
    r"plac(?:e|ing)|re-?upload(?:ing)?|download(?:ing)?|cit(?:e|ing)|point\s+me|let\s+me\s+know)\b",
    re.IGNORECASE,
)
# Words about searching, sources and asking, which a refusal is made of.
_PROCESS_WORDS = _content_words(
    "knowledge base bases kb kbs passage passages snippet snippets excerpt excerpts source sources document "
    "documents file files text content search searched searching query queries retrieve retrieved retrieval "
    "find found finding locate located pull pulled return returned returning match matched matching index "
    "indexed indexing section sections part parts subpart subparts chapter appendix paragraph policy policies "
    "title titles phrase phrases quote quotes quoted exact exactly wording word words language name names named "
    "naming mention mentioned specific relevant question questions answer answers ask asking rephrase try retry "
    "confirm verify upload uploaded add added connected attached selected see seeing check look open give "
    "provide help need needs want know let able unable show address addresses addressed cover covers covered "
    "contain contains include includes included state states stated say says said discuss describe list detail "
    "details information guidance precise particular related refer referring reference referencing using use "
    "focus identify identified finish finished recent recently earlier again current wait moment project chat "
    "here there now then once still also just might likely possibly perhaps please sure sorry unfortunately "
    "appear appears seem seems available access back get got make way thing something anything nothing "
    "yielded yield surface surfaced lookup look-up exact-text double connected official website force "
    "term terms sentence sentences clause clauses used heading headings page pages system like "
    # What a refusal names as the thing it could not find.
    "rule rules requirement requirements approval approvals restriction restrictions limit limits deadline "
    "deadlines threshold thresholds condition conditions procedure procedures process step steps regulation "
    "regulations guideline guidelines general office officer contact "
    # Narrow workspace-UI / unreadable-file vocabulary (domain policy nouns
    # like grant, award, obligation, export, share, owner stay outside).
    "accessible inaccessible unreadable readable denied filename filenames infer inferred inferring "
    "extraction extractions workflow workflows template templates pin pinning pinned validation validated "
    "untested coverage test tests case cases run runs running score scores scored history suite "
    "choose choice choosing before wait waiting folder folders inbox snapshot copy copies "
    "directly paste pasted reupload re-upload download"
)
# Periods a stale memory gets wrong ("30 days", "six years"). Money and
# percentages are compared by value (kb_answer_grounding.unsupported_figures).
_PERIOD_RE = re.compile(
    r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|thirty|sixty|ninety)\s*"
    r"(?:-\s*)?(?:calendar\s+|business\s+|working\s+)?(?:days?|weeks?|months?|years?|hours?)\b",
    re.IGNORECASE,
)
# Words that make a clause a rule.
_RULE_RE = re.compile(
    r"\b(?:must|shall|required?|requires|mandatory|mandat\w*|stipulat\w*|obligat\w*|prohibit\w*|forbid\w*|"
    r"(?:un)?allowable|allowed|permitted|permissible|(?:in)?eligib\w*|exempt\w*|needs?\s+to|ha(?:s|ve)\s+to|"
    r"may\s+not|deadline|no\s+later\s+than|prior\s+(?:written\s+)?approval|threshold|not\s+exceed|"
    r"at\s+least|at\s+most|up\s+to)\b",
    re.IGNORECASE,
)
# A request to work on what the conversation already holds, or to write
# something new from it, rather than a question for the knowledge base.
_TASK_RE = re.compile(
    r"^\W*(?:(?:please|ok(?:ay)?|now|thanks?|great)[,!.\s]+)*(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?"
    r"(?:draft|write|compose|rewrite|re-?word|proofread|edit|translate|format|re-?format|shorten|condense|"
    r"simplify|expand|tidy|clean\s+up|turn|convert|put|make|summari[sz]e\s+(?:this|that|it|the\s+above|your|"
    r"what)|list\s+(?:them|those|these)|bullet)\b",
    re.IGNORECASE,
)
_MARKUP_RE = re.compile(r"[*_`#>|]+")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+(?=[\"“(\[]?[A-Z0-9§])")
# Clauses are read one by one, so "it doesn't say; you must …" or "nothing
# was found, and the limit is …" cannot hide a rule behind a report.
_CLAUSE_RE = re.compile(
    r"\s*[;:]\s+|\s+[—–]\s+|,\s*(?=(?:and|but|so|while|whereas|which|because|however|although|though)\b)|"
    r"\s+(?=(?:but|however|although|whereas)\b)|"
    r"\s+(?=so\s+(?!(?:i|we|that|far|much|many|long)\b))",
    re.IGNORECASE,
)
# Quoted titles and parenthesised examples in a suggestion ("e.g., “Subpart
# D—Post Federal Award Requirements”") name things; they state no rule.
_QUOTED_RE = re.compile(r"\([^()]*\)|“[^”]*”|\"[^\"]*\"|‘[^’]*’")
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+")


# A workspace-tooling management request inside a project chat (pinning or
# selecting a workspace extraction/workflow/tool for the open project) is not
# asking the knowledge base to recall a policy rule from memory.
_WORKSPACE_ACTION_RE = re.compile(
    r"\b(?:pin\b[^.!?\n]{0,80}\b(?:extraction|workflow|tool)s?\b|"
    r"(?:extraction|workflow|tool)s?\b[^.!?\n]{0,60}\b(?:to\s+(?:a|the|my|this)\s+project|for\s+the\s+open\s+project|pin|test\s+coverage)\b|"
    r"(?:for\s+the\s+open\s+project|in\s+(?:my|this)\s+project)\b[^.!?\n]{0,80}\b(?:extraction|workflow)s?\b)",
    re.IGNORECASE,
)

# Document-reading tools whose 403 error blocks reading the user's file.
# Mutation/creation tools like ``propose_test_case`` are intentionally excluded.
_DOC_ACCESS_TOOLS = frozenset({
    "get_document_text",
    "query_table",
    "edit_spreadsheet",
    "analyze_documents",
})

_ACCESS_DENIED_TOOL_RE = re.compile(
    r"\b(?:do\s+not\s+have\s+access\s+to\s+(?:this\s+document|any\s+of\s+the\s+requested\s+documents)|"
    r"access\s+(?:denied|forbidden)|permission\s+denied)\b",
    re.IGNORECASE,
)

# Characters that could spoof display order (BiDi controls), break inline code
# spans, or trigger pre-Markdown chat UI parsers ([ACTION:...], [Title](doc:uuid),
# <think>, 【...】) when echoed from untrusted document or knowledge-base titles.
_UNSAFE_DISPLAY_NAME_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069`\[\]<>【】\\]+"
)
_MAX_DISPLAY_NAME_LEN = 200
_MAX_REFUSAL_FILES = 20


def _sanitize_display_name(value: Any) -> str:
    """Make an untrusted document or KB title inert inside Markdown code spans."""
    if not isinstance(value, str):
        return ""
    cleaned = re.sub(r"\s+", " ", _UNSAFE_DISPLAY_NAME_RE.sub(" ", value)).strip()
    if len(cleaned) > _MAX_DISPLAY_NAME_LEN:
        cleaned = cleaned[: _MAX_DISPLAY_NAME_LEN - 1].rstrip() + "…"
    return cleaned


def _sanitize_prose_name(value: Any) -> str:
    """Sanitize a title for Markdown prose, escaping GFM autolinks and emphasis
    so untrusted KB titles cannot inject clickable links or rich formatting."""
    cleaned = _sanitize_display_name(value)
    if not cleaned:
        return ""
    cleaned = re.sub(r"([*_~@])", r"\\\1", cleaned)
    cleaned = cleaned.replace("://", r"\://")
    cleaned = re.sub(r"(?i)(www)\.", r"\1\.", cleaned)
    cleaned = re.sub(r"(?i)(mailto|xmpp):", r"\1\:", cleaned)
    return cleaned


def _norm_title_key(value: str) -> str:
    return " ".join(value.lower().split())


def _analyze_access_denied_uuids(content: dict) -> list[str]:
    """UUIDs explicitly skipped for ``no access`` by ``analyze_documents``."""
    skipped = content.get("skipped")
    if not isinstance(skipped, list):
        return []
    out: list[str] = []
    for item in skipped:
        if not isinstance(item, dict) or item.get("reason") != "no access":
            continue
        uid = item.get("uuid")
        if isinstance(uid, str) and uid.strip():
            out.append(uid.strip())
    return out

_WORKSPACE_CATALOG_TOOLS = frozenset({
    "list_extraction_sets",
    "list_workflows",
    "get_quality_info",
    "get_workflow_definition",
    "list_test_cases",
    "get_catalog_evaluation",
    "search_library",
})

# Strictly anchored unreadable-file notice evaluated ONLY when a document-read
# tool returned an explicit access error this turn.
_UNREADABLE_FILES_RE = re.compile(
    r"^\s*(?:(?:and|so)\s+)?"
    r"(?:no\s+(?:obligations?|deadlines?|reports?|restrictions?)\s+"
    r"(?:are|were|have\s+been|can\s+be)\s+(?:proposed|inferred|extracted|identified|confirmed)\s+"
    r"(?:yet\s+)?(?:because|since)\s+)?"
    r"(?:(?:neither|none\s+of\s+the)\s+(?:project\s+|award\s+)?(?:file|document|award)s?\s+(?:could|can)"
    r"|(?:(?:the|these|those|both)\s+)?(?:project\s+|award\s+)?(?:file|document|award)s?\s+"
    r"(?:couldn['’]t|could\s+not|can['’]t|cannot|can\s+not))"
    r"\s+be\s+(?:read|opened|inspected)"
    r"(?:\s+due\s+to\s+(?:missing\s+)?(?:document\s+)?(?:access|permission)s?)?[.!?]?\s*$",
    re.IGNORECASE,
)

# Pure UI upload/access-recovery words allowed ONLY inside imperative/meta
# _suggests clauses when a document-read tool returned an explicit access error.
# Never includes policy/domain nouns ("grant", "share", "export", "award", "owner").
_ACCESS_UI_SUGGEST_WORDS = _content_words(
    "pdf pdfs docx paperclip plus button icon portal admin administrator "
    "permission permissions account tab panel sidebar composer"
)

# Narrow first-person promise after the user supplies a readable file, allowed
# only when a document-read tool failed with access denied and no policy rule
# is stated anywhere in the clause.
_ONCE_SUPPLIED_PROMISE_RE = re.compile(
    r"^\s*(?:once|when)\s+you\s+(?:upload|attach|provide|share|supply)\b[^.!?\n]{0,60}"
    r"\bi\s+(?:can|will)\s+(?:read|extract|propose|identify|review|check)\b",
    re.IGNORECASE,
)

# Narrow Vandalizer approval-UX confirmation allowed only on workspace-tooling
# turns where catalog tools ran successfully (never matches arbitrary domain
# activities like "Running a clinical trial requires approval").
_WORKSPACE_APPROVAL_RE = re.compile(
    r"\b(?:pin(?:ning|ned)?|running)"
    r"(?:\s+(?:it|this|that|them|one|(?:(?:the|this|that|a)\s+)?(?:extraction|workflow|tool|template|option|set)s?))?"
    r"(?:\s+(?:to\s+(?:(?:the|this|your)\s+)?project|first|separately|later))?"
    r"\s+(?:requires?|needs?)\s+(?:your\s+)?(?:separate\s+)?(?:approval|confirmation|choice|selection)\b",
    re.IGNORECASE,
)

_BENIGN_REQUIRED_OBJ_RE = re.compile(
    r"\brequired(?=\s+(?:reports?|deadlines?|restrictions?|obligations?|fields?)\b)",
    re.IGNORECASE,
)

_DEADLINE_STEMS = _content_words("deadline deadlines")
_OBLIGATION_STEMS = _content_words("obligation obligations")


def _once_supplied_promise(clause: str, own: set[str], asked: set[str]) -> bool:
    """Whether *clause* is strictly a promise to read/extract once the user
    supplies a readable copy, with no policy rules anywhere in the clause."""
    if not _ONCE_SUPPLIED_PROMISE_RE.search(clause):
        return False
    check_text = _BENIGN_REQUIRED_OBJ_RE.sub("", clause)
    # Allow repeating "deadlines"/"obligations" only when echoed from the user's request.
    if _DEADLINE_STEMS & asked:
        check_text = re.sub(r"\bdeadlines?\b", "", check_text, flags=re.IGNORECASE)
    if _OBLIGATION_STEMS & asked:
        check_text = re.sub(r"\bobligations?\b", "", check_text, flags=re.IGNORECASE)
    return not _RULE_RE.search(check_text) and len(_content_words(clause) & own) <= MAX_NEW_WORDS


def _workspace_approval_clause(clause: str, own: set[str]) -> bool:
    """Whether *clause* strictly states that pinning/running a workspace tool
    needs user confirmation/approval, with no policy rules anywhere outside the
    matched approval phrase."""
    m = _WORKSPACE_APPROVAL_RE.search(clause)
    if not m:
        return False
    outside = f"{clause[:m.start()]} {clause[m.end():]}"
    return not _RULE_RE.search(outside) and len(_content_words(clause) & own) <= MAX_NEW_WORDS


def _extract_score_tokens(obj: Any, out: list[str], depth: int = 0) -> None:
    if depth > 4:
        return
    if isinstance(obj, dict):
        for key in ("score", "quality_score", "latest_run_score", "avg_score"):
            val = obj.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and 0 <= val <= 100:
                num = str(int(val)) if float(val).is_integer() else str(round(val, 1))
                out.append(f"{num}% {num}/100")
        for key in ("accuracy", "consistency"):
            val = obj.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and 0 <= val <= 1:
                pct = round(val * 100, 1)
                num = str(int(pct)) if float(pct).is_integer() else str(pct)
                out.append(f"{num}% {round(val * 100)}%")
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _extract_score_tokens(v, out, depth + 1)
    elif isinstance(obj, list):
        for item in obj[:30]:
            if isinstance(item, (dict, list)):
                _extract_score_tokens(item, out, depth + 1)


def tool_result_signals(tool_results: Iterable[dict]) -> tuple[bool, bool, list[str]]:
    """Inspect a turn's tool results for unrecovered document-access errors,
    successful workspace catalog lookups, and catalog quality score figures.

    ``access_denied`` is ``True`` only when at least one document-access tool
    returned an explicit access-denied error and **no** document-access tool
    succeeded in reading a document this turn (partial reads do not block the
    turn or route to an access-denied refusal).
    """
    saw_access_denied = False
    saw_doc_read_success = False
    workspace_tools_used = False
    extra_carried: list[str] = []
    for r in tool_results or ():
        if not isinstance(r, dict):
            continue
        name = str(r.get("tool_name") or "")
        content = r.get("content")
        if name in _DOC_ACCESS_TOOLS and isinstance(content, dict):
            err = content.get("error")
            if name == "analyze_documents":
                analyzed = content.get("analyzed")
                failed = content.get("failed")
                results_list = content.get("results")
                has_attempted_readable = (
                    (isinstance(analyzed, int) and not isinstance(analyzed, bool) and analyzed > 0)
                    or (isinstance(failed, int) and not isinstance(failed, bool) and failed > 0)
                    or (isinstance(results_list, list) and len(results_list) > 0)
                )
                if has_attempted_readable:
                    # Either a readable document succeeded OR an authorized readable
                    # document failed transiently in subagent execution — never
                    # misclassify this turn as a pure access-denied block.
                    saw_doc_read_success = True
                else:
                    skipped = content.get("skipped")
                    if isinstance(skipped, list) and skipped:
                        if all(isinstance(s, dict) and s.get("reason") == "no access" for s in skipped):
                            saw_access_denied = True
                    elif isinstance(err, str) and _ACCESS_DENIED_TOOL_RE.search(err):
                        saw_access_denied = True
            else:
                if isinstance(err, str) and _ACCESS_DENIED_TOOL_RE.search(err):
                    saw_access_denied = True
                elif not err:
                    saw_doc_read_success = True
        if name in _WORKSPACE_CATALOG_TOOLS:
            is_valid_dict = isinstance(content, dict) and not content.get("error")
            is_valid_list = isinstance(content, list) and all(
                not (isinstance(x, dict) and x.get("error")) for x in content
            )
            if is_valid_dict or is_valid_list:
                workspace_tools_used = True
                _extract_score_tokens(content, extra_carried)
                # Only carry quality sidecars for catalog/quality tools (never
                # hidden UI sidecars stripped before the model sees run_workflow).
                quality = r.get("quality")
                if quality:
                    extra_carried.append(
                        quality if isinstance(quality, str) else json.dumps(quality, default=str)
                    )
                    _extract_score_tokens(quality, extra_carried)
    return saw_access_denied and not saw_doc_read_success, workspace_tools_used, extra_carried


def is_workspace_action(message: str) -> bool:
    """Whether *message* asks to inspect, recommend, or pin workspace tools."""
    return bool(_WORKSPACE_ACTION_RE.search((message or "").strip()))


def is_task_request(message: str) -> bool:
    """Whether *message* asks to reshape, draft, or manage workspace tools
    rather than to be told a policy rule from the knowledge base."""
    text = (message or "").strip()
    return bool(_TASK_RE.search(text) or _WORKSPACE_ACTION_RE.search(text))


def asks_for_web(message: str) -> bool:
    """Whether the user asked for a web search themselves."""
    return bool(re.search(r"\b(?:web|internet|online|google|search\s+engine)\b", message or "", re.IGNORECASE))


def _clauses(answer: str) -> list[str]:
    out: list[str] = []
    for line in (answer or "").splitlines():
        line = _BULLET_RE.sub("", _MARKUP_RE.sub(" ", line)).strip()
        if not line or set(line) <= set("-:| "):
            continue
        for sentence in _SENTENCE_END_RE.split(line):
            out.extend(c.strip() for c in _CLAUSE_RE.split(sentence) if c and c.strip())
    return out


def _reports_absence(clause: str) -> bool:
    """Whether *clause* says what the search did not find, or that a source
    does not cover something. What it names as not found is the question's
    subject in other words, so any words may follow — unless a rule is
    smuggled after a conjunction or dash."""
    if _has_smuggled_rule(clause):
        return False
    return bool(_NOT_FOUND_RE.search(clause)) or bool(
        _NOT_COVERED_RE.search(clause) and _SOURCE_WORD_RE.search(clause)
    )


def _suggests(clause: str, own: set[str]) -> bool:
    """Whether *clause* says how to ask or what comes next, states no rule
    after its verb ("you may need to consult …" is how it opens; "check with
    OSP, since approval is required" is a rule), and adds no more than
    :data:`MAX_NEW_WORDS` of *own* words outside its quoted examples."""
    m = _SUGGESTION_RE.search(clause) or _META_RE.search(clause)
    if not m:
        return False
    rest = _QUOTED_RE.sub(" ", clause[m.end():])
    return not _RULE_RE.search(rest) and len(_content_words(_QUOTED_RE.sub(" ", clause)) & own) <= MAX_NEW_WORDS


def _new_figures(clause: str, sources: str, lowered: str) -> bool:
    if unsupported_figures(clause, sources):
        return True
    return any(" ".join(m.group(0).lower().split()) not in lowered for m in _PERIOD_RE.finditer(clause))


def leaked_statements(
    answer: str,
    *,
    message: str,
    carried: Iterable[str] = (),
    access_denied: bool = False,
    workspace_tools_used: bool = False,
) -> list[str]:
    """The clauses of a no-evidence *answer* that no source of this turn gave it.

    *carried* is everything the answer may draw on without retrieval: earlier
    messages of the conversation (both sides), what tools returned this turn,
    and the knowledge bases' status and source list. A clause that adds a
    figure leaks. Otherwise it passes when it is too short to say anything; is
    carried over (most of its words are in there); reports what the search
    did not find; suggests how to ask or what comes next (see
    :func:`_suggests`); or is made only of words about searching and of
    carried words ("that will help surface the passage you need"). For a
    drafting or reshaping request (:func:`is_task_request`) new wording is
    the point, so only a clause that adds a rule leaks.

    The question itself is not a source: "allegations have no time limit"
    shares nearly every word with "is there a time limit on allegations?" and
    answers it from memory. Its words may be repeated in a clause about the
    search ("nothing addresses time limits on allegations"), and it excuses a
    figure it states ("is it $5,000 or $10,000?"). "… but generally …" makes
    any clause content again.
    """
    history = "\n".join(carried)
    with_question = f"{message or ''}\n{history}"
    lowered = " ".join(with_question.lower().split())
    vocab = _content_words(history)
    asked = _content_words(message or "")
    task = is_task_request(message)
    workspace_turn = workspace_tools_used and is_workspace_action(message)
    leaks: list[str] = []
    for clause in _clauses(answer):
        if _new_figures(clause, with_question, lowered):
            leaks.append(clause)
            continue
        words = _content_words(clause)
        if len(words) < MIN_CONTENT_WORDS:
            continue
        if len(words & vocab) / len(words) >= CARRIED_SHARE:
            continue
        if not _CONTRAST_RE.search(clause):
            suggest_allow = _PROCESS_WORDS | (_ACCESS_UI_SUGGEST_WORDS if access_denied else frozenset())
            suggest_own = words - suggest_allow - asked - vocab
            if _reports_absence(clause) or _suggests(clause, suggest_own):
                continue
            plain = _QUOTED_RE.sub(" ", clause)
            if not _RULE_RE.search(plain) and not (_content_words(plain) - _PROCESS_WORDS - vocab):
                continue
            if access_denied and (_UNREADABLE_FILES_RE.match(clause) or _once_supplied_promise(clause, suggest_own, asked)):
                continue
            if workspace_turn and _workspace_approval_clause(clause, words - _PROCESS_WORDS - asked - vocab):
                continue
            if task and not _RULE_RE.search(clause):
                continue
        elif workspace_turn and not _WORKSPACE_CONTRAST_RE.search(clause) and not _RULE_RE.search(clause):
            continue
        leaks.append(clause)
    return leaks


def _names(kb_titles: list[str]) -> str:
    clean_titles = list(dict.fromkeys(
        n for t in (kb_titles or []) if (n := _sanitize_prose_name(t))
    ))
    titles = [f"“{t}”" for t in clean_titles]
    if not titles:
        return "the attached knowledge base"
    if len(titles) == 1:
        return f"the knowledge base {titles[0]}"
    return "the knowledge bases " + ", ".join(titles[:-1]) + f" and {titles[-1]}"


def _index_doc_titles(
    obj: Any,
    titles_by_uuid: dict[str, str],
    titles_by_lower: dict[str, str],
    depth: int = 0,
) -> None:
    """Collect ``{uuid: title}`` and normalized-title pairs returned by
    document-listing tools, skipping folder listings."""
    if depth > 4:
        return
    if isinstance(obj, dict):
        uid = obj.get("uuid") or obj.get("document_uuid")
        if isinstance(uid, str) and uid.strip():
            uid_s = uid.strip()
            raw_title = ""
            for key in ("title", "filename", "name"):
                cand = obj.get(key)
                if isinstance(cand, str) and cand.strip() and cand.strip() != uid_s:
                    raw_title = cand.strip()
                    break
            if raw_title:
                titles_by_uuid.setdefault(uid_s, raw_title)
                titles_by_lower.setdefault(_norm_title_key(raw_title), raw_title)
        for k, v in obj.items():
            if k == "folders":
                continue
            if isinstance(v, (dict, list)):
                _index_doc_titles(v, titles_by_uuid, titles_by_lower, depth + 1)
    elif isinstance(obj, list):
        for item in obj[:100]:
            if isinstance(item, (dict, list)):
                _index_doc_titles(item, titles_by_uuid, titles_by_lower, depth + 1)


_SPREADSHEET_EXTS = (".xlsx", ".xls", ".csv")


def unreadable_document_titles(
    tool_calls: Iterable[dict],
    tool_results: Iterable[dict],
    *,
    prior_tool_results: Iterable[dict] = (),
    context_doc_titles: Optional[dict[str, str]] = None,
) -> list[str]:
    """Human-readable filenames of documents whose read tool returned an
    access-denied error this turn, mapped strictly from listing tool outputs
    (current or earlier turns) and attached context documents."""
    calls_by_id: dict[str, dict] = {}
    for c in tool_calls or ():
        if isinstance(c, dict):
            cid = c.get("tool_call_id")
            if isinstance(cid, str) and cid:
                calls_by_id[cid] = c

    titles_by_uuid: dict[str, str] = {}
    titles_by_lower: dict[str, str] = {}
    for uid, title in (context_doc_titles or {}).items():
        if isinstance(uid, str) and uid.strip() and isinstance(title, str) and title.strip() and title.strip() != uid.strip():
            titles_by_uuid.setdefault(uid.strip(), title.strip())
            titles_by_lower.setdefault(_norm_title_key(title.strip()), title.strip())
    for r in prior_tool_results or ():
        if not isinstance(r, dict):
            continue
        if str(r.get("tool_name") or "") in ("list_project_documents", "list_documents", "search_documents"):
            _index_doc_titles(r.get("content"), titles_by_uuid, titles_by_lower)

    denied_refs: list[tuple[str, bool]] = []  # (ref, allow_title_lookup)
    omitted_sheet_denied = False
    for r in tool_results or ():
        if not isinstance(r, dict):
            continue
        name = str(r.get("tool_name") or "")
        content = r.get("content")
        if name in ("list_project_documents", "list_documents", "search_documents"):
            _index_doc_titles(content, titles_by_uuid, titles_by_lower)
        if name in _DOC_ACCESS_TOOLS and isinstance(content, dict):
            err = content.get("error")
            cid = r.get("tool_call_id")
            call = calls_by_id.get(cid) if isinstance(cid, str) and cid else None
            args = call.get("args") if isinstance(call, dict) else None
            if name == "analyze_documents":
                if isinstance(content.get("skipped"), list):
                    for uid in _analyze_access_denied_uuids(content):
                        denied_refs.append((uid, False))
                elif isinstance(err, str) and _ACCESS_DENIED_TOOL_RE.search(err) and isinstance(args, dict):
                    many = args.get("document_uuids")
                    if isinstance(many, list):
                        for u in many:
                            if isinstance(u, str) and u.strip():
                                denied_refs.append((u.strip(), False))
            elif isinstance(err, str) and _ACCESS_DENIED_TOOL_RE.search(err) and isinstance(args, dict):
                if name in ("query_table", "edit_spreadsheet"):
                    ref = args.get("document") or args.get("document_uuid")
                    if isinstance(ref, str) and ref.strip():
                        denied_refs.append((ref.strip(), True))
                    else:
                        omitted_sheet_denied = True
                else:
                    ref = args.get("document_uuid")
                    if isinstance(ref, str) and ref.strip():
                        denied_refs.append((ref.strip(), False))

    if omitted_sheet_denied:
        # query_table / edit_spreadsheet with document=None ONLY resolves
        # against attached conversation documents (never listing tools).
        ctx_sheets = [
            title for _, title in (context_doc_titles or {}).items()
            if isinstance(title, str) and title.strip().lower().endswith(_SPREADSHEET_EXTS)
        ]
        if len(ctx_sheets) == 1:
            denied_refs.append((ctx_sheets[0].strip(), True))

    out: list[str] = []
    seen: set[str] = set()
    for ref, allow_title in denied_refs:
        found = titles_by_uuid.get(ref)
        if not found and allow_title:
            found = titles_by_lower.get(_norm_title_key(ref))
        if not found:
            continue
        clean = _sanitize_display_name(found)
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def access_denied_refusal(
    unreadable_files: list[str],
    *,
    in_project: bool = False,
) -> str:
    """Deterministic recovery reply when document-read tools failed with
    access denied and no grounded evidence was available. Never recalls
    obligations, deadlines, or policy rules from memory, and never blames a
    knowledge base for document-level permissions."""
    files = list(dict.fromkeys(
        clean
        for f in (unreadable_files or [])
        if (clean := _sanitize_display_name(f))
    ))
    if files:
        shown_files = files[:_MAX_REFUSAL_FILES]
        bullet_lines = [f"- `{name}`" for name in shown_files]
        if len(files) > _MAX_REFUSAL_FILES:
            bullet_lines.append(f"- …and {len(files) - _MAX_REFUSAL_FILES} more")
        bullets = "\n".join(bullet_lines)
        plural = len(files) != 1
        noun = "project file" if in_project else "file"
        lead = (
            f"I couldn't read the following {noun}{'s' if plural else ''} because your account "
            f"does not have access to {'them' if plural else 'it'}:\n\n{bullets}"
        )
    else:
        noun = "project file(s)" if in_project else "document(s)"
        lead = (
            f"I couldn't read the requested {noun} because your account "
            "does not have access to them."
        )
    return (
        f"{lead}\n\n"
        "Because the file contents are unreadable, I won't infer obligations, deadlines, or terms "
        "from filenames or from general knowledge.\n\n"
        "How to supply a readable copy:\n"
        "- Attach a PDF or text copy directly to this chat using the `+` button.\n"
        "- Or upload a copy you own to **Files** (or ask the file owner to share access with your account) "
        "and try again."
    )


def will_use_access_refusal(
    *,
    access_denied: bool,
    unreadable_files: Optional[list[str]],
    kb_titles: list[str],
    in_project: bool = False,
) -> bool:
    """Whether an access-denied refusal (rather than KB-not-found refusal)
    should be used if :func:`enforce` falls back."""
    if not access_denied:
        return False
    clean_files = [n for f in (unreadable_files or []) if (n := _sanitize_display_name(f))]
    has_kb = any(_sanitize_prose_name(t) for t in (kb_titles or []))
    return in_project or bool(clean_files) or not has_kb


def refusal(kb_titles: list[str]) -> str:
    """What a no-evidence turn says when the model's own answer leaked."""
    several = len({n for t in (kb_titles or []) if (n := _sanitize_prose_name(t))}) > 1
    return (
        f"I couldn't find this in {_names(kb_titles)}. Nothing there matched the question, so I won't "
        "answer it from general knowledge: a rule or figure recalled from memory can be out of date or wrong.\n\n"
        "- Ask again naming the section, part or policy number, or using the wording the source itself uses.\n"
        f"- If the regulation or policy you need is not among {'their' if several else 'its'} sources, this chat "
        f"can't answer it from {'them' if several else 'it'}."
    )


def kb_evidence(citations: Iterable[dict]) -> bool:
    """Whether any citation this turn is a knowledge-base passage (web pages
    and fetched URLs carry no chunk id)."""
    return any(c.get("chunk_id") for c in citations or [] if isinstance(c, dict))


def enforce(
    answer: str,
    *,
    message: str,
    carried: Iterable[str],
    kb_titles: list[str],
    access_denied: bool = False,
    workspace_tools_used: bool = False,
    unreadable_files: Optional[list[str]] = None,
    in_project: bool = False,
) -> tuple[str, list[str]]:
    """``(answer to show, leaked clauses)``: the model's answer when it
    leaked nothing, else :func:`access_denied_refusal` (when document-read
    tools were blocked by missing access) or :func:`refusal`."""
    leaks = leaked_statements(
        answer,
        message=message,
        carried=carried,
        access_denied=access_denied,
        workspace_tools_used=workspace_tools_used,
    )
    if leaks or not (answer or "").strip():
        use_access = will_use_access_refusal(
            access_denied=access_denied,
            unreadable_files=unreadable_files,
            kb_titles=kb_titles,
            in_project=in_project,
        )
        fallback = (
            access_denied_refusal(unreadable_files or [], in_project=in_project)
            if use_access
            else refusal(kb_titles)
        )
        return fallback, leaks
    return answer, leaks


def kb_titles_of(entries: Optional[list[dict]], active_kbs: list[tuple[str, str]]) -> list[str]:
    """Titles of the attached knowledge bases, from the status entries when
    loaded (they carry the stored title), else from what the turn was given."""
    titles = [e.get("title") or "" for e in entries or []]
    return titles if any(titles) else [t for _, t in active_kbs]
