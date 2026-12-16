"""Chat consults Vandalizer's built-in regulation knowledge bases unattached.

Support ticket: with nothing attached, "What is the effective date of PAPPG
24-1 Supplement 1?" was answered from memory (Jan 20, 2025; NSF says Dec. 8,
2025) and the Single Audit threshold from commercial blogs. With the built-in
KBs attached, both were right and cited.
"""
import json
from time import perf_counter as time_now
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic_ai import Agent
from pydantic_ai.models.function import FunctionModel

from app.services import builtin_kbs
from app.services.context_budget import DocumentSegment
from tests.test_chat_output import chat_harness  # noqa: F401  (fixture)


@pytest.mark.parametrize("question, seeds", [
    ("What is the effective date of PAPPG 24-1 Supplement 1?", ["kb-nsf-pappg"]),
    ("What is the Single Audit expenditure threshold? Cite the section.", ["kb-2cfr200"]),
    ("Is a $12,000 microscope equipment under 2 CFR 200.1?", ["kb-2cfr200"]),
    ("What does the NIH salary cap apply to?", ["kb-nih-gps"]),
    ("When must an investigator disclose a significant financial interest under FCOI?", ["kb-fcoi"]),
    ("Does an NSF award follow the Uniform Guidance for indirect costs?", ["kb-2cfr200", "kb-nsf-pappg"]),
    ("Which FAR clause covers contract termination?", ["kb-far"]),
    ("Does this study need IRB review under the Common Rule?", ["kb-common-rule"]),
])
def test_policy_questions_route_to_the_matching_built_in_kb(question, seeds):
    assert builtin_kbs.matching_seed_ids(question) == seeds


# Support ticket #1293: "subaward versus vendor differences" got "upload a
# document". The Uniform Guidance KB has the Subaward and Contract definitions
# and § 200.331; the topic list lacked the words research offices use, and a
# phrase without a "?" or a question word was not treated as a question.
@pytest.mark.parametrize("question, seeds", [
    ("subaward versus vendor differences", ["kb-2cfr200"]),
    ("What are the differences between a subaward and a vendor?", ["kb-2cfr200"]),
    ("subrecipient vs contractor", ["kb-2cfr200"]),
    ("What is the difference between a subrecipient and a contractor?", ["kb-2cfr200"]),
    ("consultant vs subrecipient", ["kb-2cfr200"]),
    ("Subrecipients vs. contractors", ["kb-2cfr200"]),
    ("SUBAWARD VS VENDOR", ["kb-2cfr200"]),
    ("Sub-award vs vendor", ["kb-2cfr200"]),
    ("sub-recipient vs contractor", ["kb-2cfr200"]),
    ("How do I tell a subcontract from a vendor agreement?", ["kb-2cfr200"]),
    ("Are consultant fees an allowed cost?", ["kb-2cfr200"]),
    ("Is a vendor chosen through procurement a contractor?", ["kb-2cfr200"]),
    ("Explain subrecipients", ["kb-2cfr200"]),
    # Short phrases that ask for the rule, typed like a search.
    ("subawardee monitoring requirements", ["kb-2cfr200"]),
    ("allowable costs for travel", ["kb-2cfr200"]),
    ("single audit threshold", ["kb-2cfr200"]),
    ("MTDC exclusions", ["kb-2cfr200"]),
    ("NIH salary cap", ["kb-nih-gps"]),
    ("PAPPG 24-1 effective date", ["kb-nsf-pappg"]),
    ("NSF no-cost extension rules", ["kb-nsf-pappg"]),
    ("NSF versus NIH budget rules", ["kb-nsf-pappg", "kb-nih-gps"]),
    # The determination, asked every way it is typed.
    ("subaward vs vendor", ["kb-2cfr200"]),
    ("Subaward or vendor?", ["kb-2cfr200"]),
    ("Subaward or vendor", ["kb-2cfr200"]),
    ("Subaward v. vendor", ["kb-2cfr200"]),
    ("subawardee vs vendor", ["kb-2cfr200"]),
    ("Is this a subaward or a vendor relationship?", ["kb-2cfr200"]),
    ("What is a subaward?", ["kb-2cfr200"]),
    ("What is a sub-award?", ["kb-2cfr200"]),
    ("What is a subawardee?", ["kb-2cfr200"]),
    ("What's subaward monitoring?", ["kb-2cfr200"]),
    ("Tell me about subawards", ["kb-2cfr200"]),
    ("What are the subaward monitoring requirements?", ["kb-2cfr200"]),
    ("What Is The Difference Between A Subaward And A Vendor?", ["kb-2cfr200"]),
    ("WHAT IS THE DIFFERENCE BETWEEN A SUBAWARD AND A VENDOR?", ["kb-2cfr200"]),
    ("What is a subcontractor under a grant?", ["kb-2cfr200"]),
    ("What does the PAPPG say about subawards?", ["kb-nsf-pappg", "kb-2cfr200"]),
    ("Do FAR clauses apply to subawards?", ["kb-far", "kb-2cfr200"]),
    ("What is the FAR?", ["kb-far"]),
    ("What does the FAR say about subcontractors?", ["kb-far"]),
    # A rule word that is the head of the phrase, whatever it is the rule for.
    ("NSF rules", ["kb-nsf-pappg"]),
    ("NIH limits", ["kb-nih-gps"]),
    ("IRB rules", ["kb-common-rule"]),
    ("salary cap", ["kb-nih-gps"]),
    ("de minimis", ["kb-2cfr200"]),
    ("allowable costs", ["kb-2cfr200"]),
    ("NSF annual report requirements", ["kb-nsf-pappg"]),
    ("requirements for NSF annual reports", ["kb-nsf-pappg"]),
    ("data management plan requirements", ["kb-rcr"]),
    ("2 CFR 200 vs FAR", ["kb-2cfr200", "kb-far"]),
    # Rule questions with no comparison, rule noun or definition: a word that
    # places them in the regulation, or "each subaward" / "fixed amount".
    ("Can I subaward to a foreign entity?", ["kb-2cfr200"]),
    ("Are subawards included in indirect costs?", ["kb-2cfr200"]),
    ("Is F&A charged on the first $25,000 of each subaward?", ["kb-2cfr200"]),
    ("Do subawards need to be reported in FSRS?", ["kb-2cfr200"]),
    ("Do subawardees need a UEI?", ["kb-2cfr200"]),
    ("Are fixed amount subawards allowed?", ["kb-2cfr200"]),
    ("Who is responsible for subaward closeout?", ["kb-2cfr200"]),
    ("Can a subaward be issued to a for-profit company?", ["kb-2cfr200"]),
    ("What makes something a subaward instead of a contract?", ["kb-2cfr200"]),
    ("Do I have to check whether subrecipients are debarred?", ["kb-2cfr200"]),
    # An agency before the word is not a party to one.
    ("DHS subaward requirements", ["kb-2cfr200"]),
])
def test_subaward_vocabulary_and_terse_prompts_route(question, seeds):
    assert builtin_kbs.matching_seed_ids(question) == seeds


@pytest.mark.parametrize("question, seeds", [
    # Contracting words belong to the FAR when the FAR is named.
    ("Which FAR clause covers subcontract consent?", ["kb-far"]),
    ("Does the Federal Acquisition Regulation limit consultant rates?", ["kb-far"]),
    ("What does 48 CFR say about contractor procurement systems?", ["kb-far"]),
    ("What does DFARS say about consultant costs?", ["kb-dod-research"]),
    # "FAR" in capitals names it even without "part" or "clause".
    ("FAR vs Uniform Guidance", ["kb-2cfr200", "kb-far"]),
    ("FAR subcontract consent rules", ["kb-far"]),
    # The ordinary word "far" does not.
    ("How far back can consultant fees be charged?", ["kb-2cfr200"]),
    # A question that already names two rulebooks keeps both: the new words
    # add the Uniform Guidance only where there is room.
    ("What do NSF and NIH require for subawards?", ["kb-nsf-pappg", "kb-nih-gps"]),
    ("Which FAR clauses flow down to NSF subawards?", ["kb-nsf-pappg", "kb-far"]),
    ("Is FCOI disclosure required when NIH consultant fees are paid?", ["kb-nih-gps", "kb-fcoi"]),
    ("Does ITAR apply to DARPA subawards?", ["kb-export-control", "kb-dod-research"]),
    ("Do FAR clauses flow down to subrecipients?", ["kb-far", "kb-2cfr200"]),
])
def test_other_rulebooks_keep_their_place(question, seeds):
    assert builtin_kbs.matching_seed_ids(question) == seeds


# What must not route: a short message that names a sponsor or a topic is far
# more often a reply, a statement, a file name or a task than a policy search.
@pytest.mark.parametrize("message", [
    "vendor vs contractor",                   # no regulation topic named
    # Replies to something chat asked.
    "the NSF one", "NSF budget", "Department of Energy", "both NSF and NIH", "NSF, not NIH",
    "sure, DOE", "correct, NSF", "yep NIH", "Perfect. NSF.", "k NSF", "thx NSF", "NSF pls",
    "right, the subaward", "cool, consultant then", "Thanks, NSF it is", "ok NIH", "NSF",
    # Tasks, whether or not the verb comes first or is a listed one.
    "now run the NSF budget review", "go ahead and create the subaward checklist",
    "and then draft the consultant agreement", "next, write the NSF cover letter",
    "let's draft the subrecipient commitment form", "Review the subaward budget",
    "Email the subrecipient", "Translate the NIH letter", "Convert NIH budget to Excel",
    "Update the subaward tracker", "Compare the two subaward invoices",
    "calculate indirect cost rate on $100,000", "hire a consultant",
    "Compare the subaward budget vs the prime budget", "compare NSF budget vs NIH budget",
    "Find the differences between these two subaward agreements",
    "Draft a subaward agreement", "can you draft a subaward agreement?",
    "Save the subrecipient vs contractor answer",
    # Statements.
    "The consultant sent her invoice", "The subcontractor signed", "NSF rejected the proposal",
    "NSF award came through", "NIH just released the notice", "Single audit is next month",
    "IRB meeting Tuesday", "there's a subaward", "We play NSF vs NIH softball Friday",
    "NIH funding went down compared with FY24.",
    "The subaward to Boise State was signed last week and the vendor quote came in",
    # The person's own things.
    "Their subaward budget", "his NIH grant", "the attached subaward", "uploaded NIH notice",
    "my subaward budget", "Boise State subaward", "NSF award 2145678", "that subaward",
    "What is the subaward amount?", "What's the status of the subaward?",
    "How many subawards do we have?", "List subawards", "show me the subawards",
    "Is the consultant agreement signed?", "Which consultant did we use last year?",
    "Where is the subcontract?",
    # File and workflow names typed alone.
    "Subaward Agreement - Boise State.docx", "NSF Budget Review", "DOE award letter",
    "IRB approval letter", "IRB protocol 24-113", "subaward workflow vs vendor workflow",
    # Greetings.
    "Morning. NSF panel today", "happy NSF deadline day",
    # Federal-contract topics that don't name the FAR are not Uniform Guidance questions.
    "small business subcontracting plan", "Do I need contracting officer consent to subcontract?",
])
def test_short_messages_that_are_not_policy_questions_do_not_route(message):
    assert builtin_kbs.matching_seed_ids(message) == []


# An independent review of the first version of #1293 found the new words
# routed any question that mentioned a subaward, guarded only by a short list
# of "my own paperwork" words. They now route only when the message asks about
# the rule and no word points at a particular record. None of these routed
# before the new words were added.
@pytest.mark.parametrize("message", [
    "When does the subaward end?", "Is the subaward fully executed?", "What is the subaward number?",
    "Which subawards are overdue?", "How much is left on the Boise State subaward?",
    "Where are the subaward files?", "who is the PI on the subaward?",
    "What is the period of performance of the subaward?", "Can you review the subaward?",
    "Can you check the subaward budget?", "Could you proofread the subaward?", "Summarize the subaward",
    "summarize this subaward agreement", "Can you summarize this subaward agreement?",
    "What does this subaward agreement say?", "Tell me about the subaward",
    "Describe the subaward to Boise State", "How do I upload a subaward?", "Can you help with a subaward?",
    "Does the budget include a subaward?", "Is there a subaward in the proposal?",
    "What changed in the subaward?", "Why was the subaward delayed?",
    "what's the difference between these two subawards?",
    "what is the consultant rate in this budget?", "How much are the consultant fees?",
    "Is there a consultant fee line?", "Which vendor won the procurement?",
    "Did the vendor finish procurement?", "Does the subcontract mention the grant number?",
    # More of the same kind.
    "Who is the subawardee?", "Is the subaward ready?", "Explain the subaward budget",
    "What are the consultant costs in the budget?", "Has the subcontractor got the grant paperwork?",
    "What is the subaward monitoring plan?", "Is there a subaward policy memo?",
    "What are WSU subaward requirements?", "Boise State's subaward requirements",
    "Is there budget for subawards?", "how far is the vendor procurement",
    # Everyday messages that use the words.
    "add a vendor column to this spreadsheet", "email the vendor", "who is the vendor on this invoice?",
    "list the contractors in this file",
])
def test_questions_about_a_persons_own_subaward_do_not_route(message):
    assert builtin_kbs.matching_seed_ids(message) == []


# The same review: the short-phrase rule routed file names, labels and version
# strings. A lone "v" is not a comparison, the head noun of a label is not a
# rule ("subaward monitoring plan"), and two records compared are not two rules.
@pytest.mark.parametrize("message", [
    "NSF v 2", "NSF budget v final", "NIH budget v. 3", "NSF 24-1 vs 23-1",
    "subaward cap table", "subaward policy memo", "subaward requirements checklist",
    "subaward determination form", "subrecipient monitoring form", "subaward monitoring plan",
    "subaward monitoring report Q3", "subaward budget vs actuals", "subaward FY24 vs FY25",
    "subaward amendment 2 vs amendment 3", "Boise State subaward vs WSU subaward",
    "subrecipient budget differences", "IRB exempt determination letter", "IRB monitoring visit",
    "NIH Policy Office", "NSF Policy Office contact", "NSF requirements doc", "nih budget cap issue",
    "NIH budget rules reminder",
    "year 1 vs year 2 subaward", "NIH policy memo v1 vs v2", "NSF budget differences",
    # One word, with or without a question mark.
    "subaward", "subaward?", "vendor", "vendor?", "FAR", "hi", "thanks",
])
def test_file_names_labels_and_versions_do_not_route(message):
    assert builtin_kbs.matching_seed_ids(message) == []


# A second review: numbered and lettered records, a name at the start of the
# message, and "about subawards" when no rulebook is the one talking.
@pytest.mark.parametrize("message", [
    "Is subaward 12345 allowed to be extended?", "Is subaward #3 subject to audit?",
    "Does subaward SA-22 require a modification?", "Are subawards 1 and 2 treated the same?",
    "Explain subaward 2", "What does subaward section 3 require?", "Is subaward PI allowed to rebudget?",
    "What's the difference between subaward 1 and subaward 2?",
    "WSU subaward limit", "WSU subaward requirements", "MIT subaward policy", "BSU subaward allowed costs?",
    "Any news regarding subawards?", "What did Jane say about subawards?",
    # Words that place a question in the regulation do not outrank a record.
    "Is the subaward federal?", "Is the subaward subject to audit?", "Is subaward required here?",
    "We received a subaward. What rules apply?",
])
def test_numbered_named_and_reported_subawards_do_not_route(message):
    assert builtin_kbs.matching_seed_ids(message) == []


# The same review: labels whose head noun was not listed, and statements.
@pytest.mark.parametrize("message", [
    "NSF policy webinar", "NSF requirements tab", "NSF rules summary", "NIH salary cap calculator",
    "NIH policy newsletter", "NSF Policy Team", "subaward determination worksheet",
    "subaward vs vendor presentation", "subaward vs vendor quiz", "Subaward Policy FINAL", "subaward policy rev 3",
    "NSF requirements met", "NSF limit reached", "subaward cap exceeded", "re: NSF rules", "not allowable",
    "Subject: NSF requirements", "per NSF policy", "subaward monitoring done",
])
def test_more_labels_and_statements_do_not_route(message):
    assert builtin_kbs.matching_seed_ids(message) == []


# "FAR" in capitals names the regulation only where capitals mean something.
@pytest.mark.parametrize("message", [
    "HOW FAR ALONG ARE WE?", "SO FAR SO GOOD?", "IS THE SUBAWARD FAR ALONG?", "AS FAR AS I KNOW, IS IT DONE?",
])
def test_far_in_an_all_capitals_message_is_the_ordinary_word(message):
    assert builtin_kbs.matching_seed_ids(message) == []


# With a document attached nothing changes: these words are about the document.
@pytest.mark.parametrize("message", [
    "subaward versus vendor differences",
    "subrecipient vs contractor",
    "allowable costs for travel",
    "NIH policy memo v1 vs v2",
    "differences between the two NIH policy memos",
    "Page 2 vs page 5 of the NSF policy letter",
    "The NSF policy changed compared to last year",
    "FAR vs Uniform Guidance",
])
def test_terse_prompts_and_comparisons_do_not_route_with_a_document_attached(message):
    assert builtin_kbs.matching_seed_ids(message, with_documents=True) == []


def test_routing_stays_fast_on_a_very_long_message():
    # Every pattern is one bounded pass: about a second for 500 KB. These are
    # the units that make an open-ended repeat, or a lookahead to the end of
    # the text, quadratic (minutes at this size).
    cases = [("? ", word, 100_000) for word in ("vendor ", "procurement ", "consultant ", "subcontract ", "vs ")]
    cases += [(prefix, unit, 500_000) for prefix, unit in (
        ("? ", "the Boise "), ("vs ", "A-"), ("? ", "x's "), ("", "is an x a "), ("? ", "a subaward "),
        ("subaward vs vendor ", "requirements plan "), ("? ", "1 vs "),
    )]
    for prefix, unit, size in cases:
        message = prefix + unit * (size // len(unit)) + " subaward"
        started = time_now()
        builtin_kbs.matching_seed_ids(message)
        assert time_now() - started < 5.0, (prefix, unit)


def test_a_long_message_about_a_notice_of_award_is_not_quadratic():
    # "notice of award.*nih" took about 40 s on this message, on the event loop.
    message = "? " + "notice of award " * 30_000
    started = time_now()
    assert builtin_kbs.matching_seed_ids(message) == []
    assert time_now() - started < 5.0
    assert builtin_kbs.matching_seed_ids("What does an NIH notice of award include?") == ["kb-nih-gps"]
    assert builtin_kbs.matching_seed_ids("What does a notice of award from NIH include?") == ["kb-nih-gps"]


@pytest.mark.parametrize("message", [
    "Run the NSF budget review workflow on my folder",   # a task, not a question
    "Create a knowledge base from the PAPPG",
    "What's on my calendar this week?",                   # no regulation named
    "Summarize this proposal",
    "Thanks!",
    "Can you list my NIH workflows?",                     # about the app, not the regulation
    "How do I attach the PAPPG knowledge base?",
    "Which extraction templates work for NSF budgets?",
])
def test_tasks_and_unrelated_messages_do_not_route(message):
    assert builtin_kbs.matching_seed_ids(message) == []


def _kb(seed, title, chunks=40, status="ready"):
    return SimpleNamespace(uuid=f"uuid-{seed}", title=title, description=f"{title} (current edition)",
                           resource_config={"seed_id": seed}, total_chunks=chunks, status=status, updated_at=None)


PAPPG = _kb("kb-nsf-pappg", "NSF PAPPG Reference")
UG = _kb("kb-2cfr200", "OMB Uniform Guidance (2 CFR 200)")


@pytest.mark.asyncio
async def test_only_searchable_built_in_kbs_are_routed():
    with patch.object(builtin_kbs, "builtin_kbs", AsyncMock(return_value=[PAPPG])):
        routed = await builtin_kbs.route("Does an NSF award follow the Uniform Guidance for indirect costs?")
    assert [kb.title for kb in routed] == ["NSF PAPPG Reference"]
    assert builtin_kbs._searchable(_kb("x", "Empty", chunks=0)) is False


@pytest.mark.asyncio
async def test_the_catalog_copy_wins_over_another_kb_with_the_same_seed():
    system = SimpleNamespace(**{**vars(PAPPG), "uuid": "system-pappg", "user_id": "system"})
    legacy = SimpleNamespace(**{**vars(PAPPG), "uuid": "legacy-pappg", "user_id": "someone"})
    for order in ([system, legacy], [legacy, system]):
        with patch.object(builtin_kbs, "builtin_kbs", AsyncMock(return_value=order)):
            routed = await builtin_kbs.route("What is the effective date of PAPPG 24-1?")
        assert [kb.uuid for kb in routed] == ["system-pappg"]


def _agent(seen: list[str], answer: str):
    async def respond(messages, info):
        seen.append(json.dumps([str(p) for m in messages for p in getattr(m, "parts", [])]))
        yield answer
    return Agent(FunctionModel(stream_function=respond))


@pytest.fixture
def kb_env(monkeypatch):
    from app.services import chat_service as chat, knowledge_service

    retrieved = []

    async def segment(kbs, message, model_name, **kwargs):
        retrieved.append(list(kbs))
        sources = [{"kb_uuid": kbs[0][0], "document_title": "Chapter II", "chunk_id": "c1", "content_preview": "Supplement 1 is effective December 8, 2025."}]
        return DocumentSegment(label="kb", text="[S1] Supplement 1 is effective December 8, 2025.", required=True), sources

    monkeypatch.setattr(chat, "_build_multi_kb_segment", segment)
    monkeypatch.setattr(knowledge_service, "get_kb_manifest", AsyncMock(return_value=[]))
    monkeypatch.setattr(chat, "_kb_status_entries", AsyncMock(return_value=[]))
    monkeypatch.setattr(builtin_kbs, "builtin_kbs", AsyncMock(return_value=[PAPPG, UG]))
    return retrieved


@pytest.mark.asyncio
async def test_unattached_policy_question_is_answered_from_the_built_in_kb(chat_harness, kb_env):  # noqa: F811
    seen: list[str] = []
    chunks = await chat_harness.run(_agent(seen, "Supplement 1 took effect December 8, 2025 [S1]."),
                                    message="What is the effective date of PAPPG 24-1 Supplement 1?")
    assert not [c for c in chunks if c["kind"] == "error"], chunks
    assert kb_env == [[("uuid-kb-nsf-pappg", "NSF PAPPG Reference")]]
    notice = [c for c in chunks if c.get("action") == "builtin_kbs_consulted"]
    assert notice and "NSF PAPPG Reference" in notice[0]["content"]
    assert "searched its built-in knowledge base" in seen[0] and "edition" in seen[0]
    assert "December 8, 2025" in seen[0]


@pytest.mark.asyncio
async def test_attached_kbs_and_tasks_are_left_alone(chat_harness, kb_env):  # noqa: F811
    seen: list[str] = []
    await chat_harness.run(_agent(seen, "Done."), message="What is the effective date of PAPPG 24-1 Supplement 1?",
                           kbs=[("chosen", "My KB")])
    assert kb_env == [[("chosen", "My KB")]]
    kb_env.clear()
    chunks = await chat_harness.run(_agent(seen, "Started."), message="Run the NSF budget review workflow")
    assert kb_env == []
    assert not [c for c in chunks if c.get("action") == "builtin_kbs_consulted"]
    # Not consulted, but the agent is told they exist and how to search them.
    assert "search_knowledge_base with the matching kb_uuid" in seen[-1] and "uuid-kb-nsf-pappg" in seen[-1]


@pytest.mark.asyncio
async def test_a_built_in_kb_with_nothing_relevant_falls_back_to_an_ordinary_chat(chat_harness, kb_env, monkeypatch):  # noqa: F811
    from app.services import chat_service as chat

    monkeypatch.setattr(chat, "_build_multi_kb_segment", AsyncMock(return_value=(None, [])))
    seen: list[str] = []
    chunks = await chat_harness.run(_agent(seen, "I couldn't find it."), message="What does NSF say about llamas?")
    assert not [c for c in chunks if c.get("action") == "builtin_kbs_consulted"]
    assert "returned nothing relevant" in seen[0]
    # Not the attached-KB "nothing retrieved" mode the user would have chosen.
    assert "statement about this search" not in seen[0]


@pytest.mark.asyncio
async def test_web_results_put_official_sources_first():
    from app.services.chat_tools import web_search
    from tests.test_chat_tools import _make_context

    ctx = _make_context()
    ctx.tool_call_id = "call-1"
    ctx.deps.system_config_doc = {"web_search_provider": "tavily"}
    service = {"query": "single audit threshold", "results": [
        {"title": "Grantsights blog", "url": "https://www.grantsights.com/single-audit", "snippet": "..."},
        {"title": "2 CFR 200.501", "url": "https://www.ecfr.gov/current/title-2/section-200.501", "snippet": "$1,000,000"},
        {"title": "Trullion", "url": "https://trullion.com/blog", "snippet": "..."},
        {"title": "NSF PAPPG", "url": "https://www.nsf.gov/policies/pappg", "snippet": "..."},
    ]}
    with patch("app.services.web_search_service.web_search", AsyncMock(return_value=service)):
        out = await web_search(ctx, "single audit threshold")
    assert [r["official"] for r in out["results"]] == [True, True, False, False]
    assert out["results"][0]["url"].startswith("https://www.ecfr.gov")
    assert "official" in out["official_note"]
    assert ctx.deps.citation_annotations["call-1"][0]["url"].startswith("https://www.ecfr.gov")


@pytest.mark.parametrize("url, official", [
    ("https://www.ecfr.gov/x", True), ("https://grants.nih.gov/policy", True), ("https://www.acq.osd.mil/", True),
    ("https://www.fs.fed.us/x", True), ("https://ecfr.gov.example.com/x", False), ("https://cogr.edu", False),
    ("not a url", False), (None, False),
])
def test_official_url(url, official):
    from app.services.chat_tools import _is_official_url
    assert _is_official_url(url) is official


# --- With a document attached ------------------------------------------------
# Support ticket: "list NIH prior approvals" with an award letter selected
# listed only the approvals the letter mentions. The sponsor's rulebook was a
# typed follow-up away, behind a one-sentence offer.

@pytest.mark.parametrize("question, seeds", [
    ("List NIH prior approvals", ["kb-nih-gps"]),
    ("Show full NIH prior approvals list", ["kb-nih-gps"]),          # the answer button's message
    ("What does the NSF PAPPG say about no-cost extensions?", ["kb-nsf-pappg"]),
    ("Is this cost allowable under 2 CFR 200?", ["kb-2cfr200"]),
    ("Give me the complete list of NSF requirements", ["kb-nsf-pappg"]),
])
def test_a_question_naming_a_rulebook_routes_with_a_document_attached(question, seeds):
    assert builtin_kbs.matching_seed_ids(question, with_documents=True) == seeds


@pytest.mark.parametrize("message", [
    "List prior approvals",                 # no sponsor named: answered from the award, with buttons
    "Summarize this NIH award",             # about the document
    "Who is the subrecipient?",             # a topic word, about the document
    "Is this cost allowable?",
    "What is the indirect cost rate in this agreement?",
    "Save the NIH prior approvals as a document",   # a task
])
def test_questions_about_the_document_itself_do_not_route(message):
    assert builtin_kbs.matching_seed_ids(message, with_documents=True) == []


def test_the_reminder_with_a_document_asks_for_the_full_list_marked_against_the_award():
    text = builtin_kbs.consulted_reminder([builtin_kbs.describe(PAPPG)], with_documents=True)
    assert "attached document(s) are still loaded" in text
    assert "complete list" in text and "cite each item" in text
    assert "In this award" in text
    assert "never drop an item" in text
    assert "[ACTION:ask]Save as document[/ACTION]" in text
    assert "Nothing was attached" not in text
    assert "Nothing was attached" in builtin_kbs.consulted_reminder([builtin_kbs.describe(PAPPG)])


def test_the_reminder_with_a_document_fits_a_question_that_is_not_a_list():
    # "Is this cost allowable under 2 CFR 200?" routes too; it must not be
    # told to answer with a marked-up list and a Save button.
    text = builtin_kbs.consulted_reminder([builtin_kbs.describe(PAPPG)], with_documents=True)
    assert "Answer from these snippets and cite each one you use." in text
    assert "When the person asks for a list" in text
    assert "End a list with this button" in text
    # The snippets are one search's worth; the rest of a long list is a search away.
    assert f"search_knowledge_base for the rest before answering ({PAPPG.title} (kb_uuid {PAPPG.uuid}))" in text


NIH = _kb("kb-nih-gps", "NIH Grants Policy Statement (FY2026)")


@pytest.mark.asyncio
async def test_an_award_attached_still_gets_the_sponsors_full_list(chat_harness, kb_env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(builtin_kbs, "builtin_kbs", AsyncMock(return_value=[PAPPG, UG, NIH]))
    award = SimpleNamespace(filename="NIH_Notice_of_Award.pdf", content="Carryover requires prior approval.")
    chat_harness.conversation.get_file_attachments = AsyncMock(return_value=[award])
    seen: list[str] = []
    chunks = await chat_harness.run(_agent(seen, "Carryover (In this award) [S1]."), message="List NIH prior approvals")
    assert not [c for c in chunks if c["kind"] == "error"], chunks
    assert kb_env == [[("uuid-kb-nih-gps", "NIH Grants Policy Statement (FY2026)")]]
    assert "NIH_Notice_of_Award.pdf" in seen[0]          # the award is still in front of the model
    assert "In this award" in seen[0] and "complete list" in seen[0]


@pytest.mark.asyncio
async def test_an_award_attached_and_a_question_about_it_is_left_alone(chat_harness, kb_env):  # noqa: F811
    award = SimpleNamespace(filename="NIH_Notice_of_Award.pdf", content="Carryover requires prior approval.")
    chat_harness.conversation.get_file_attachments = AsyncMock(return_value=[award])
    seen: list[str] = []
    await chat_harness.run(_agent(seen, "Carryover."), message="List prior approvals")
    assert kb_env == []
    # The model is told to end with the buttons in place of a sentence.
    assert "[ACTION:ask]Show full NIH prior approvals list[/ACTION]" in seen[0]
    assert "[ACTION:ask]Save as document[/ACTION]" in seen[0]
