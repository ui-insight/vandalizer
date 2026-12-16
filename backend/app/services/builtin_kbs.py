"""Vandalizer's built-in regulation knowledge bases, used without being attached.

Support ticket: asked "What is the effective date of PAPPG 24-1 Supplement 1?"
with nothing attached, chat answered from memory (Jan 20, 2025) and linked an
NSF page that says Dec. 8, 2025. Asked for the Single Audit threshold, it
searched the web and cited commercial blogs. With the catalog's "NSF PAPPG
Reference" and "OMB Uniform Guidance (2 CFR 200)" attached, both answers were
right and cited. Most people ask without attaching anything.

So a question that names a regulation or sponsor policy consults the matching
built-in knowledge base for that turn, through the same retrieval, citation and
figure checks as an attached one. The match is a deterministic topic list, not
the model's choice: the failure was the model not reaching for them.

Built-in means a verified catalog knowledge base (``resource_config.seed_id``).
Retiring a catalog item clears ``verified``, so retired ones drop out.
"""

from __future__ import annotations

import datetime
import re
from typing import Any

# seed_id → what a question about it says. Patterns are deliberately specific:
# a false match costs a retrieval and a few snippets the KB rules tell the
# model to ignore when off-topic; a miss costs a wrong regulatory answer.
_TOPICS: list[tuple[str, re.Pattern[str]]] = [
    ("kb-2cfr200", re.compile(
        r"\b2\s*c\.?\s*f\.?\s*r\.?\b|\buniform guidance\b|\bomb (?:circular|guidance)\b|\bsingle audits?\b"
        r"|\b(?:§\s*)?200\.\d{3}\b|\bindirect cost rate\b|\bde minimis\b|\bmtdc\b|\bmodified total direct costs?\b"
        r"|\bcost principles\b|\ballowab(?:le|ility)\b|\bsubrecipient\b|\bpass-through entit|\bprocurement standards\b"
        r"|\bprogram income\b|\bcost[- ]shar(?:e|ing)\b|\bequipment threshold\b|\bprior approval\b",
        re.IGNORECASE)),
    ("kb-nsf-pappg", re.compile(
        r"\bpappg\b|\bnsf\b|\bnational science foundation\b|\bproposal (?:&|and) award policies\b", re.IGNORECASE)),
    ("kb-nih-gps", re.compile(
        r"\bnih\b|\bgrants policy statement\b|\bnih ?gps\b|\bnational institutes of health\b|\bsalary cap\b"
        r"|\bnotice of award\b.*\bnih\b|\bmodular budget\b", re.IGNORECASE)),
    ("kb-fcoi", re.compile(
        r"\bfcoi\b|\bfinancial conflicts? of interest\b|\bconflicts? of interest\b|\b42\s*c\.?f\.?r\.?\s*(?:part\s*)?50\b"
        r"|\bsignificant financial interest\b", re.IGNORECASE)),
    ("kb-far", re.compile(
        r"\bfar\s+(?:part|clause|subpart|\d)|\bfederal acquisition regulation\b|\b48\s*c\.?f\.?r\.?\b|\bfar\b(?=[^.?!]{0,40}\b(?:contract|clause|acquisition)\b)",
        re.IGNORECASE)),
    ("kb-common-rule", re.compile(
        r"\bcommon rule\b|\b45\s*c\.?f\.?r\.?\s*(?:part\s*)?46\b|\bhuman (?:research )?subjects?\b|\birb\b"
        r"|\binformed consent\b|\bexempt (?:research|category)\b", re.IGNORECASE)),
    ("kb-export-control", re.compile(
        r"\bexport control|\bexport administration regulations\b|\b\bear\b(?=[^.?!]{0,40}\b(?:export|license|eccn|control)\b)"
        r"|\b15\s*c\.?f\.?r\.?\s*(?:part\s*)?7[3-7]\d\b|\beccn\b|\bdeemed exports?\b|\bitar\b|\bcommerce control list\b",
        re.IGNORECASE)),
    ("kb-rcr", re.compile(
        r"\bresponsible conduct of research\b|\brcr\b|\bresearch misconduct\b|\bdata management (?:and sharing )?plan\b",
        re.IGNORECASE)),
    ("kb-dod-research", re.compile(r"\bdfars\b|\bdod\b|\bdepartment of defense\b|\bdarpa\b|\bonr\b|\bafosr\b", re.IGNORECASE)),
    ("kb-doe-fa", re.compile(r"\bdoe\b|\bdepartment of energy\b|\b2\s*c\.?f\.?r\.?\s*(?:part\s*)?910\b", re.IGNORECASE)),
]

MAX_ROUTED = 2

# The subrecipient-or-contractor question (2 CFR 200.331; consultants under
# 200.459), in the words research offices use. Support ticket #1293:
# "subaward versus vendor differences" was not sent to the Uniform Guidance.
#
# These add kb-2cfr200 only when there is room for it (see
# ``matching_seed_ids``): a question that already names two rulebooks ("What
# do NSF and NIH require for subawards?") keeps both.
_UG_SUBAWARD = re.compile(r"\bsub[- ]?(?:awards?|awardees?|recipients?)\b", re.IGNORECASE)
# Words federal contracting uses too. Each counts only alongside a word that
# places it under an assistance award, and never when a contracting rulebook
# is named ("FAR clause on subcontract consent" is a FAR question). Separate
# searches, not lookaheads: a lookahead to the end of the text from every
# "vendor" is quadratic on a long message.
_VENDOR = re.compile(r"\b(?:vendors?|contractors?)\b", re.IGNORECASE)
_PROCUREMENT = re.compile(r"\bprocurements?\b", re.IGNORECASE)
_CONSULTANT = re.compile(r"\bconsultants?\b", re.IGNORECASE)
_COST_WORD = re.compile(
    r"\b(?:fees?|rates?|costs?|allowab\w*|unallowab\w*|allowed|professional services?)\b",
    re.IGNORECASE,
)
_SUBCONTRACT = re.compile(r"\bsubcontract(?:s|ors?|ing)?\b", re.IGNORECASE)
_ASSISTANCE_WORD = re.compile(r"\b(?:vendors?|grants?|cooperative agreements?)\b", re.IGNORECASE)
# "FAR" in capitals, or in a form the kb-far topic pattern accepts; a
# lower-case "far" alone is the ordinary word ("how far back").
_CONTRACT_RULEBOOK = re.compile(
    r"\bFAR\b|(?i:\bfar\s+(?:part|clause|subpart|\d)|\bdfars\b|\bfederal acquisition\b"
    r"|\b48\s*c\.?f\.?r\.?\b)",
)


# The new words are also what people call their own paperwork ("draft a
# subaward agreement", "what's the status of the subaward?"). Those are for
# tools and the person's files, not the regulation.
_OWN_RECORD = re.compile(
    r"\b(?:our|my|status|amounts?|invoices?|signed|tracker|do we have|did we"
    r"|draft|write|create|generate|show(?: me)?|list|find|send|email|update)\b",
    re.IGNORECASE,
)
# "FAR" in capitals names the regulation even where the kb-far topic pattern,
# written for "FAR part/clause…", does not match ("FAR vs Uniform Guidance").
_FAR_NAMED = re.compile(r"\bFAR\b")


def _asks_about_subawards(text: str) -> bool:
    if _OWN_RECORD.search(text):
        return False
    if _UG_SUBAWARD.search(text):
        return True
    if _CONTRACT_RULEBOOK.search(text):
        return False
    return bool(
        (_VENDOR.search(text) and _PROCUREMENT.search(text))
        or (_CONSULTANT.search(text) and _COST_WORD.search(text))
        or (_SUBCONTRACT.search(text) and _ASSISTANCE_WORD.search(text))
    )

# With a document attached, the topic words above are usually about the
# document ("is this cost allowable?", "who is the subrecipient?"), so they
# don't route. What routes is the question naming the rulebook or its sponsor
# AND asking what that rulebook requires (support ticket: "list NIH prior
# approvals" with an award letter selected listed only the ones the letter
# mentions, and the full list was a typed follow-up away).
_NAMES: list[tuple[str, re.Pattern[str]]] = [
    ("kb-nih-gps", re.compile(r"\bnih\b|\bnational institutes of health\b|\bgrants policy statement\b", re.IGNORECASE)),
    ("kb-nsf-pappg", re.compile(r"\bnsf\b|\bnational science foundation\b|\bpappg\b", re.IGNORECASE)),
    ("kb-2cfr200", re.compile(r"\b2\s*c\.?\s*f\.?\s*r\.?\b|\buniform guidance\b|\bomb (?:circular|guidance)\b", re.IGNORECASE)),
    ("kb-dod-research", re.compile(r"\bdfars\b|\bdod\b|\bdepartment of defense\b", re.IGNORECASE)),
    ("kb-doe-fa", re.compile(r"\bdoe\b|\bdepartment of energy\b", re.IGNORECASE)),
    ("kb-far", re.compile(r"\bfederal acquisition regulation\b|\bfar\s+(?:part|clause|subpart)\b", re.IGNORECASE)),
]
_RULEBOOK_ASK = re.compile(
    r"\bprior approvals?\b|\bpolic(?:y|ies)\b|\b(?:full|complete|entire|whole)\s+(?:\w+\s+){0,3}list\b"
    r"|\bgrants policy statement\b|\bpappg\b|\buniform guidance\b|\b2\s*c\.?\s*f\.?\s*r\.?\b",
    re.IGNORECASE,
)

# A request to do something ("run the NSF budget workflow", "create a KB from
# the PAPPG") is a task for tools, not a policy question: answering it in
# knowledge-base mode would get in the way.
_ACTION = re.compile(
    r"^\s*(?:please\s+)?(?:run|re-?run|create|make|build|save|upload|extract|add|delete|remove|move|open|attach"
    r"|start|draft|write|generate|fill|rename|share|publish|schedule|set up|import|export|send)\b",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"\?|^\s*(?:what|when|which|who|whom|where|why|how|is|are|was|were|does|do|did|can|could|may|must|should"
    r"|shall|will|would|has|have|explain|describe|define|list|cite|summari[sz]e|tell me|what's|show|give me)\b",
    re.IGNORECASE,
)

# A question about the user's own things in Vandalizer ("Can you list my NIH
# workflows?", "How do I attach the PAPPG KB?") names a sponsor but is about
# the app, not the regulation: knowledge-base mode would answer it from
# regulation snippets instead of with tools.
_APP_OBJECT = re.compile(
    r"\b(?:workflows?|extractions?|templates?|folders?|automations?|knowledge bases?|kbs?|vandalizer"
    r"|my (?:documents?|files?|library|projects?|uploads?))\b",
    re.IGNORECASE,
)


def is_policy_question(message: str) -> bool:
    text = message or ""
    return bool(_QUESTION.search(text)) and not _ACTION.search(text) and not _APP_OBJECT.search(text)


# A saved Library prompt or a phrase typed like a search has no "?" and no
# question word ("subaward versus vendor differences", "single audit
# threshold"). Such a phrase is a policy question only when it positively
# reads as one: short, and either a comparison or a word that asks for the
# rule. Everything else that is short and names a sponsor is a reply, a
# statement, a file name or a task ("the NSF one", "NSF award came through",
# "now run the NSF budget review") and must not route.
MAX_TOPIC_PHRASE_WORDS = 8
_COMPARISON = re.compile(
    r"\b(?:vs?\.?|versus)(?=\W|$)|\bdifferences?\b|\bcompared? (?:to|with)\b", re.IGNORECASE,
)
_ASKS_THE_RULE = re.compile(
    r"\b(?:requirements?|rules?|polic(?:y|ies)|thresholds?|limits?|caps?|definitions?|exclusions?"
    r"|determinations?|criteria|effective dates?|allowab(?:le|ility)|unallowable|de minimis"
    r"|monitoring|exempt categor(?:y|ies))\b",
    re.IGNORECASE,
)
# A task verb anywhere ("go ahead and create…", "Review the subaward budget").
_TASK_ANYWHERE = re.compile(
    r"\b(?:run|re-?run|create|make|build|save|upload|extract|add|delete|remove|move|open|attach|start"
    r"|draft|write|generate|fill|rename|share|publish|schedule|set up|import|export|send|review|check"
    r"|email|translate|proofread|convert|update|compare|find|edit|reword|rewrite|look up|get|pull"
    r"|calculate|compute|hire|continue|retry|redo|summari[sz]e|help|need|needs|want|wants|show|list)\b",
    re.IGNORECASE,
)
# Conversation, the person's own things, or a statement about what happened.
_NOT_A_SEARCH = re.compile(
    r"\b(?:thanks?|thank you|thx|ty|ok(?:ay)?|k|kk|yes|yeah|yep|yup|nope|no(?!-)|hi|hello|hey|please|pls|plz"
    r"|sorry|great|good|nice|cool|perfect|sure|correct|right|maybe|probably|definitely|hmm|um|lol|nvm"
    r"|i|we|me|us|my|our|you|your|it|its|this|that|these|those|their|his|her|here|there|above"
    r"|attached|uploaded|is|are|was|were|has|have|had|came|went|got|sent|signed|due|today|tomorrow|yesterday"
    r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|\.[a-z]{2,4}\b|\d{4,}",
    re.IGNORECASE,
)


def _is_topic_phrase(text: str) -> bool:
    """A short phrase that asks for a rule. Only meaningful together with a
    topic match, which the caller checks."""
    words = len(text.split())
    return (
        2 <= words <= MAX_TOPIC_PHRASE_WORDS
        and bool(_COMPARISON.search(text) or _ASKS_THE_RULE.search(text))
        and not _TASK_ANYWHERE.search(text)
        and not _APP_OBJECT.search(text)
        and not _NOT_A_SEARCH.search(text)
    )


def matching_seed_ids(message: str, *, with_documents: bool = False) -> list[str]:
    """Built-in KB seed ids a question is about, most specific first.

    ``with_documents``: something is attached, so only a question that names a
    rulebook and asks what it requires matches (see ``_NAMES``).
    """
    text = message or ""
    if with_documents:
        if not is_policy_question(text) or not _RULEBOOK_ASK.search(text):
            return []
        return [seed for seed, pattern in _NAMES if pattern.search(text)][:MAX_ROUTED]
    if not (is_policy_question(text) or _is_topic_phrase(text)):
        return []
    seeds = [seed for seed, pattern in _TOPICS if pattern.search(text)][:MAX_ROUTED]
    if "kb-far" not in seeds and len(seeds) < MAX_ROUTED and _FAR_NAMED.search(text):
        seeds.append("kb-far")
    if "kb-2cfr200" not in seeds and len(seeds) < MAX_ROUTED and _asks_about_subawards(text):
        seeds.append("kb-2cfr200")
    return seeds


def _searchable(kb: Any) -> bool:
    status = getattr(kb, "status", None)
    return (getattr(kb, "total_chunks", 0) or 0) > 0 and status not in ("empty", "unavailable")


def describe(kb: Any) -> dict:
    updated = getattr(kb, "updated_at", None)
    return {
        "uuid": kb.uuid, "title": kb.title, "description": (kb.description or "").strip(),
        "updated": updated.date().isoformat() if isinstance(updated, datetime.datetime) else None,
    }


async def builtin_kbs() -> list[Any]:
    """Every searchable built-in knowledge base."""
    from app.models.knowledge import KnowledgeBase

    found = await KnowledgeBase.find(
        {"verified": True, "resource_config.seed_id": {"$exists": True, "$ne": None}},
    ).to_list()
    return [kb for kb in found if _searchable(kb)]


async def route(message: str, *, with_documents: bool = False) -> list[Any]:
    """The built-in knowledge bases this question should consult, in topic order."""
    seeds = matching_seed_ids(message, with_documents=with_documents)
    if not seeds:
        return []
    # The catalog's own copy (owned by "system") wins over any other verified
    # KB that carries the same seed_id (a legacy KB stamped by title).
    found = sorted(await builtin_kbs(), key=lambda kb: getattr(kb, "user_id", None) == "system")
    by_seed = {(kb.resource_config or {}).get("seed_id"): kb for kb in found}
    return [by_seed[seed] for seed in seeds if seed in by_seed]


def consulted_reminder(kbs: list[dict], *, with_documents: bool = False) -> str:
    """Told to the model on a turn that consulted built-in KBs it wasn't given."""
    lines = "\n".join(
        f"- {kb['title']}" + (f": {kb['description']}" if kb["description"] else "")
        + (f" (last updated {kb['updated']})" if kb["updated"] else "")
        for kb in kbs
    )
    if with_documents:
        searchable = "; ".join(f"{kb['title']} (kb_uuid {kb['uuid']})" for kb in kbs)
        return (
            "The attached document(s) are still loaded. This question also names a sponsor's "
            "rulebook, so Vandalizer searched its built-in knowledge base(s) for it:\n" + lines + "\n"
            "The person wants what the rulebook requires, not only what the attached document "
            "happens to mention. Answer from these snippets and cite each one you use. Say which "
            "knowledge base and edition the answer reflects.\n"
            "When the person asks for a list (prior approvals, requirements): give the complete "
            "list the snippets support, one item per line, and cite each item's snippet so every "
            "item carries its source. This answer may run longer than usual. Mark the items the "
            "attached document also states \"In this award\" and leave the others unmarked; never "
            "drop an item because the document is silent on it. The snippets are one search's "
            "worth: if they hold only part of the list, call search_knowledge_base for the rest "
            "before answering (" + searchable + "). If the list may still be incomplete, say so "
            "rather than filling it from memory. End a list with this button on its own line, "
            "written exactly:\n[ACTION:ask]Save as document[/ACTION]"
        )
    return (
        "Nothing was attached, but this question is about a regulation or sponsor policy, so "
        "Vandalizer searched its built-in knowledge base(s) for it:\n" + lines + "\n"
        "Answer from these snippets and cite them. Say which knowledge base and edition the "
        "answer reflects (from the description above). If they don't answer the question, say "
        "so; then, if you search the web, prefer the official source (nsf.gov, ecfr.gov, "
        "grants.nih.gov, acquisition.gov, federalregister.gov, hhs.gov) over commercial "
        "sites, and say the answer came from the web, not the knowledge base."
    )


def available_reminder(kbs: list[dict]) -> str:
    """Lists the built-in KBs on turns that didn't consult them automatically."""
    lines = "\n".join(f"- {kb['title']} (kb_uuid {kb['uuid']})" + (f": {kb['description'][:160]}" if kb["description"] else "") for kb in kbs)
    return (
        "Built-in regulation knowledge bases (official texts Vandalizer ships, searchable "
        "without being attached):\n" + lines + "\n"
        "For a question about a regulation or sponsor policy (2 CFR 200, PAPPG, NIH GPS, "
        "FCOI, FAR, Common Rule, export control…), call search_knowledge_base with the "
        "matching kb_uuid BEFORE web_search or answering from memory, cite what it returns "
        "and name the knowledge base and its edition. Use web_search only when they don't "
        "cover it, preferring official sites over commercial ones. If you answer such a "
        "question without any source, say so plainly and suggest attaching the relevant "
        "built-in knowledge base."
    )
