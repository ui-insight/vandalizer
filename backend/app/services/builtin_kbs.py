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
    # No "notice of award … nih" alternative: any text it matched contains
    # "nih", which the first alternative already matches, and its ".*" made
    # the search quadratic on a long message without "nih".
    ("kb-nih-gps", re.compile(
        r"\bnih\b|\bgrants policy statement\b|\bnih ?gps\b|\bnational institutes of health\b|\bsalary cap\b"
        r"|\bmodular budget\b", re.IGNORECASE)),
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

# The catalog's name for each built-in knowledge base (``display_name`` in
# backend/seeds/knowledge_bases/), for a note written where the catalog is
# not at hand.
SEED_TITLES: dict[str, str] = {
    "kb-2cfr200": "OMB Uniform Guidance (2 CFR 200)",
    "kb-nsf-pappg": "NSF PAPPG Reference",
    "kb-nih-gps": "NIH Grants Policy Statement",
    "kb-fcoi": "Financial Conflict of Interest (FCOI)",
    "kb-far": "Federal Acquisition Regulation (FAR)",
    "kb-common-rule": "Human Subjects Protection (Common Rule)",
    "kb-export-control": "Export Control (EAR)",
    "kb-dod-research": "DOD Research Funding & DFARS",
    "kb-doe-fa": "DOE Financial Assistance Rules",
    "kb-rcr": "Responsible Conduct of Research (RCR)",
    "kb-ui-osp": "University of Idaho APM 45",
}

_CFR_REFERENCE = re.compile(r"\b(\d{1,2})\s*C\.?\s?F\.?\s?R\.?\s*(?:(?:parts?|§§?|sections?)\s*)?(\d{1,4})", re.IGNORECASE)
_CFR_PARTS: dict[tuple[int, int], str] = {
    (2, 200): "kb-2cfr200", (2, 910): "kb-doe-fa", (45, 46): "kb-common-rule", (42, 50): "kb-fcoi",
    (42, 93): "kb-rcr",
}
_FAR_PART = re.compile(r"\bFAR\b\D{0,20}?(\d{1,4})")


def seed_for_reference(reference: str) -> str | None:
    """The built-in knowledge base that holds the section ``reference``
    names ("2 CFR 200.308", "§ 200.414(f)", "45 CFR 46.116", "FAR 52.215-2"),
    or None. Stricter than ``_TOPICS``, which reads a question: "2 CFR 180"
    is not the Uniform Guidance."""
    cfr = _CFR_REFERENCE.search(reference or "")
    if cfr:
        title, part = int(cfr.group(1)), int(cfr.group(2))
        # Title 48: the FAR is chapter 1 (parts 1-53), the DFARS chapter 2
        # (parts 200-299); other agencies' supplements are in neither.
        if title == 48:
            return "kb-far" if 1 <= part <= 53 else "kb-dod-research" if 200 <= part <= 299 else None
        if title == 15 and 730 <= part <= 774:
            return "kb-export-control"
        return _CFR_PARTS.get((title, part))
    if re.search(r"\bDFARS\b", reference or ""):
        return "kb-dod-research"
    if re.search(r"\bFAR\b", reference or ""):
        # "FAR 252.204-7012" is a DFARS clause under the wrong name.
        named = _FAR_PART.search(reference)
        if named and 200 <= int(named.group(1)) <= 299:
            return "kb-dod-research"
        return "kb-far" if not named or 1 <= int(named.group(1)) <= 53 else None
    # "§ 200.308", and "§ 200.1" (the definitions) with its sign.
    if re.search(r"(?<![\d.])200\.\d{3}(?!\d)|(?:§|\bsection)\s?200\.\d{1,2}(?!\d)", reference or "", re.IGNORECASE):
        return "kb-2cfr200"
    return None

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
# A lower-case "far" alone is the ordinary word ("how far back"); "FAR" in
# capitals is handled by ``_names_the_far``.
_CONTRACT_RULEBOOK = re.compile(
    r"\bfar\s+(?:part|clause|subpart|\d)|\bdfars\b|\bfederal acquisition\b|\b48\s*c\.?f\.?r\.?\b",
    re.IGNORECASE,
)
# "FAR" in capitals names the regulation even where the kb-far topic pattern,
# written for "FAR part/clause…", does not match ("FAR vs Uniform Guidance").
_FAR_NAMED = re.compile(r"\bFAR\b")


def _names_the_far(text: str) -> bool:
    # In a message typed all in capitals "FAR" is the ordinary word ("HOW FAR
    # ALONG ARE WE?"), so capitals say nothing there.
    return bool(_FAR_NAMED.search(text)) and text != text.upper()


# The new words are also what people call their own paperwork ("draft a
# subaward agreement", "when does the subaward end?", "how much are the
# consultant fees?"). Those are for tools and the person's files, not the
# regulation. So the new words route only when the message also asks about
# the rule (``_asks_the_rule_about_these_words``) and none of them names a
# particular record (``_names_a_record``). A miss costs what it did before
# these words were added; a false route answers a question about someone's
# subaward from the regulation.
_OWN_RECORD = re.compile(
    r"\b(?:our|my|status|(?<!fixed )(?<!fixed-)amounts?|invoices?|signed|tracker|do we have|did we"
    r"|draft|write|create|generate|show(?: me)?|list|find|send|email|update"
    r"|here|yet|already|came|got|received|uploaded|attached)\b",
    re.IGNORECASE,
)
_TERM = r"(?:sub[- ]?(?:awards?|awardees?|recipients?|contract(?:s|ors?|ing)?)|vendors?|contractors?|consultants?)"
_RULE_NOUN = (
    r"(?:requirements?|rules?|polic(?:y|ies)|thresholds?|limits?|caps?|definitions?|exclusions?"
    r"|determinations?|criteria|effective dates?|allowab(?:le|ility)|unallowable|de minimis"
    r"|monitoring|exempt categor(?:y|ies))"
)
# A determiner that points at one ("the subaward", "this subcontract", "which
# vendor", "Boise State's subaward"), with up to three names, numbers or
# ordinals between ("the Boise State subaward", "these two subawards"). Not
# when the word only describes a rule ("the subaward monitoring requirements").
# Every repeat is bounded so a long message stays linear.
_DETERMINER = (
    r"\b(?i:the|this|that|these|those|our|my|your|their|his|her|its|which|whose"
    r"|(?!(?:what|that|it|there|here|who|how|where|when|let)['’]s)\w{1,30}['’]s)\s+"
)
_BETWEEN_WORD = (
    r"(?i:two|three|four|five|same|new|old|current|original|first|second|third|last|other|revised"
    r"|existing|attached|signed|draft|\d{1,6})"
)
_NAME_WORD = r"(?!(?i:a|an|and|or|vs|versus|between|of|for|differences?)\b)[A-Z][\w&'’-]{0,30}"
_AFTER_TERM = r"\b(?!\s+(?i:" + _RULE_NOUN + r")\b)"
_POINTS_AT_ONE = re.compile(
    _DETERMINER + r"(?:(?:" + _NAME_WORD + r"|" + _BETWEEN_WORD + r")\s+){0,3}(?i:" + _TERM + r")" + _AFTER_TERM,
)
# The same for a message with no lower-case letters, where a capital says nothing.
_POINTS_AT_ONE_CAPS = re.compile(
    _DETERMINER + r"(?:" + _BETWEEN_WORD + r"\s+){0,3}(?i:" + _TERM + r")" + _AFTER_TERM,
)
# A name right before the word ("Boise State subaward vs WSU subaward"): a
# capitalised word, not the first of a sentence and not a sponsor or rulebook,
# before the word in lower case (so not a title-cased prompt).
_NOT_A_PARTY = (
    r"(?!(?:NSF|NIH|DOE|DOD|DoD|DARPA|ONR|AFOSR|NASA|USDA|EPA|HHS|PHS|OMB|DHS|NOAA|DOJ|DOT|ED|CDC|USAID|NEH"
    r"|FAR|DFARS|PAPPG|GPS|CFR|UG|MTDC|FFATA|FSRS|IRB|FCOI|Federal|Uniform|Guidance|I)\b)"
)
_NEXT_IS_A_TERM = r"\s+(?=sub[- ]?(?:award|recipient|contract)|vendor|contractor|consultant)"
_NAMED_ONE = re.compile(r"(?<=[^\s.?!:] )" + _NOT_A_PARTY + r"[A-Z][\w&'’-]{0,30}" + _NEXT_IS_A_TERM)
# At the start of the message only an acronym is taken for a name ("WSU
# subaward limit"): any first word is capitalised ("Are subawards…").
_STARTS_WITH_A_NAME = re.compile(r"^\s*" + _NOT_A_PARTY + r"[A-Z][A-Z&]{1,9}" + _NEXT_IS_A_TERM)
# A numbered or lettered one, or a part of one: "subaward 12345", "subaward
# #3", "subaward SA-22", "subawards 1 and 2", "subaward section 3", "subaward PI".
_NUMBERED_ONE = re.compile(
    r"\b[Ss]ub[- ]?(?:awards?|recipients?)\s+(?:\d|#|[A-Z]\b|[A-Z]{2,}-?\d|No\.|section|PI\b)",
)


def _names_a_record(text: str) -> bool:
    """One of the subaward/vendor words points at a particular agreement or
    party, not at the kind of thing the regulation defines."""
    if text == text.upper():
        return bool(_POINTS_AT_ONE_CAPS.search(text))
    return bool(
        _POINTS_AT_ONE.search(text) or _NAMED_ONE.search(text) or _STARTS_WITH_A_NAME.search(text)
        or _NUMBERED_ONE.search(text)
    )


# "Subaward or vendor?", "Subaward v. vendor": the determination itself. A bare
# "v" compares only here, between two of the words ("NSF budget v final" and
# "NIH budget v. 3" are file names).
_EITHER_OR = re.compile(
    r"\b" + _TERM + r"\s+(?:or|v\.?)\s+(?:an?\s+)?" + _TERM + r"\b", re.IGNORECASE,
)
_A_TERM = re.compile(r"\ban?\s+" + _TERM + r"\b", re.IGNORECASE)
# "What is a subaward?", "Explain subrecipients", "Is an award a subaward?".
_DEFINES = re.compile(
    r"\b(?:what(?:['’]s|\s+is|\s+are)|what\s+(?:counts|qualifies)\s+as|define|explain|describe"
    r"|tell\s+me\s+about|(?:definition|meaning)\s+of)\s+(?:an?\s+)?" + _TERM + r"\b"
    r"|\b(?:is|are)\s+(?!(?:there|this|that|it|he|she|here)\b)(?:an?\s+)?[\w-]{1,30}\s+an?\s+" + _TERM + r"\b",
    re.IGNORECASE,
)
# What a question asks of a rule, where it has no rule noun ("Are consultant
# fees an allowed cost?", "Do FAR clauses apply to subawards?").
_RULE_VERB = re.compile(
    r"\b(?:allow(?:s|ed)?|permit(?:s|ted)?|eligible|requires?|required|appl(?:y|ies)|charged|chargeable"
    r"|classif(?:y|ied|ication)|qualif(?:y|ies)|considered|counts?\s+as|treat(?:s|ed)?|defines?|defined"
    r"|flows?\s+down|subject\s+to)\b",
    re.IGNORECASE,
)
# "What does the PAPPG say about subawards?": the kind, in the plural, when a
# rulebook or sponsor is the one saying it ("What did Jane say about
# subawards?" and "Any news regarding subawards?" are not rule questions).
_ABOUT_THE_KIND = re.compile(
    r"\b(?:about|regarding|concerning)\s+sub[- ]?(?:awards|awardees|recipients)\b", re.IGNORECASE,
)
# Words that place the question in the regulation without a rule noun or verb
# ("Can I subaward to a foreign entity?", "Do subawardees need a UEI?", "Who
# is responsible for subaward closeout?").
_REGULATORY_CONTEXT = re.compile(
    r"\b(?:indirect|f&a|mtdc|ffata|fsrs|uei|debar\w*|foreign|for-profit|federal|prime award|risk assessments?"
    r"|closeout|audits?|fixed[- ]amount|lower[- ]tier|nicra|must|(?:have|has|need|needs) to|comply|compliance"
    r"|instead of|rather than)\b",
    re.IGNORECASE,
)


def _a_rulebook_says(text: str) -> bool:
    return bool(_ABOUT_THE_KIND.search(text)) and (
        _names_the_far(text) or any(pattern.search(text) for _, pattern in _NAMES)
    )


def _asks_the_rule_about_these_words(text: str) -> bool:
    if (
        _asks_for_a_rule(text) or _RULE_VERB.search(text) or _DEFINES.search(text)
        or _REGULATORY_CONTEXT.search(text) or _a_rulebook_says(text)
    ):
        return True
    # "How do I tell a subcontract from a vendor agreement?", "Is a vendor
    # chosen through procurement a contractor?": two kinds, neither a record.
    kinds = 0
    for _ in _A_TERM.finditer(text):
        kinds += 1
        if kinds == 2:
            return True
    return False


def _asks_about_subawards(text: str) -> bool:
    if _OWN_RECORD.search(text) or _names_a_record(text) or not _asks_the_rule_about_these_words(text):
        return False
    if _UG_SUBAWARD.search(text):
        return True
    if _CONTRACT_RULEBOOK.search(text) or _names_the_far(text):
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
    r"\b(?:vs\.?|versus)(?=\W|$)|\bdifferences?\b|\bcompared? (?:to|with)\b", re.IGNORECASE,
)
_ASKS_THE_RULE = re.compile(r"\b" + _RULE_NOUN + r"\b", re.IGNORECASE)
# What a file, a form or a label is called. English puts the head noun last:
# "subaward monitoring plan" and "NIH Policy Office" are a plan and an office,
# "NSF annual report requirements" and "requirements for NSF reports" are
# requirements. So one of these after the last rule word, without a
# preposition between, makes the phrase a name, and so does one anywhere in a
# comparison ("NIH policy memo v1 vs v2").
_LABEL_NOUN = re.compile(
    r"\b(?:summar(?:y|ies)|sections?|tabs?|webinars?|trainings?|newsletters?|worksheets?|calculators?|calc"
    r"|questionnaires?|tools?|pages?|links?|websites?|guides?|presentations?|handouts?|charts?|quiz(?:zes)?"
    r"|binders?|posters?|teams?|copy|final|rev\s?\d*|forms?|letters?|memos?|memorand(?:um|a)|checklists?|(?<!management )(?<!sharing )plans?|reports?"
    r"|tables?|docs?|documents?|files?|spreadsheets?|sheets?|slides?|decks?|pdfs?|offices?|officers?"
    r"|contacts?|visits?|issues?|reminders?|invoices?|amendments?|modifications?|actuals|trackers?|logs?"
    r"|emails?|meetings?|calls?|notes?|agendas?|minutes|versions?|v\d{1,4}|fy\s?\d{2,4}|q[1-4])\b",
    re.IGNORECASE,
)
# Only ever ``.match``ed at one position: ``.search`` would be quadratic in whitespace.
_HEAD_FOLLOWS = re.compile(r"\s+(?:for|of|on|about|in|under|regarding)\b", re.IGNORECASE)
# A comparison of two records, not two rules: "subrecipient budget
# differences", "NSF 24-1 vs 23-1", "amendment 2 vs amendment 3". A number
# beside the "vs" is a version unless the phrase cites the CFR.
_COMPARED_RECORDS = re.compile(
    r"\b(?:budgets?|(?<!sub-)(?<!sub )awards?|proposals?|agreements?|drafts?|quotes?|years?)\b", re.IGNORECASE,
)
_COMPARED_NUMBERS = re.compile(
    r"(?<!\S)\S{0,20}\d\S{0,20}\s+(?:vs\.?|versus)(?=\W|$)|\b(?:vs\.?|versus)\s+\S{0,20}\d", re.IGNORECASE,
)
_CITES_CFR = re.compile(r"\bc\.?\s*f\.?\s*r\b|§", re.IGNORECASE)


def _asks_for_a_rule(text: str) -> bool:
    """The message has a word that asks for a rule or compares two of them,
    and the word is not part of a file name or label."""
    last = None
    for last in _ASKS_THE_RULE.finditer(text):
        pass
    if last is not None:
        tail = text[last.end():]
        if _HEAD_FOLLOWS.match(tail) or not _LABEL_NOUN.search(tail):
            return True
    if _LABEL_NOUN.search(text):
        return False
    if _EITHER_OR.search(text):
        return True
    return (
        bool(_COMPARISON.search(text))
        and not _COMPARED_RECORDS.search(text)
        and (bool(_CITES_CFR.search(text)) or not _COMPARED_NUMBERS.search(text))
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
    r"|met|changed|reached|exceeded|done|complete|pending|overdue|received|hit|used|per|re|fw|fwd|subject(?=:)"
    r"|not|all|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|\.[a-z]{2,4}\b|\d{4,}",
    re.IGNORECASE,
)


def _is_topic_phrase(text: str) -> bool:
    """A short phrase that asks for a rule. Only meaningful together with a
    topic match, which the caller checks."""
    words = len(text.split())
    return (
        2 <= words <= MAX_TOPIC_PHRASE_WORDS
        and _asks_for_a_rule(text)
        and not _TASK_ANYWHERE.search(text)
        and not _APP_OBJECT.search(text)
        and not _NOT_A_SEARCH.search(text)
        and not _names_a_record(text)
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
    if "kb-far" not in seeds and len(seeds) < MAX_ROUTED and _names_the_far(text):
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


async def installed_titles() -> dict[str, str]:
    """Seed id → title of every searchable built-in knowledge base here:
    the ones a note may tell the reader to attach."""
    found = sorted(await builtin_kbs(), key=lambda kb: getattr(kb, "user_id", None) == "system")
    return {seed: kb.title for kb in found if (seed := (kb.resource_config or {}).get("seed_id")) and kb.title}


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
