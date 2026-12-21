"""A knowledge-base chat turn with no evidence refuses instead of recalling
(app.services.kb_no_evidence). The answers below are the shapes the Phase 1
eval (2026-10-23) saw when retrieval returned nothing, and the shapes a
legitimate no-evidence turn takes."""

import pytest

from app.services import kb_no_evidence as ne

STATUS = (
    "## Attached knowledge bases: current status\n"
    "- **Export Control**: 2 of 3 sources ready; 1 not searchable: DDTC (HTTP 404). Never validated."
)
MANIFEST = "\n\n## Project Document Manifest\n- PART 734—SCOPE OF THE EXPORT ADMINISTRATION REGULATIONS\n"
UG = ("## Attached knowledge bases: current status\n- **OMB Uniform Guidance (2 CFR 200)**: 8 of 9 sources ready.\n"
      "## Project Document Manifest\n- Subpart D—Post Federal Award Requirements\n- Subpart E—Cost Principles\n")
UI = ("## Attached knowledge bases: current status\n- **University of Idaho Office of Sponsored Programs**: 26 of 26 "
      "sources ready.\n## Project Document Manifest\n- APM 45.14 Sponsored Projects Changes Requiring Prior Approval"
      " | University of Idaho\n")
NSFAC = "## Attached knowledge bases: current status\n- **NSF Award Conditions**: 0 of 3 sources ready."
RCR = ("## Attached knowledge bases: current status\n- **Responsible Conduct of Research (RCR)**: 3 of 3 sources "
       "ready.\n## Project Document Manifest\n- 42 CFR Part 93—Public Health Service Policies on Research Misconduct\n")


def leaks(answer, message="Is there a time limit on research misconduct allegations?", carried=()):
    return ne.leaked_statements(answer, message=message, carried=list(carried))


class TestAnswersFromMemoryLeak:
    def test_a_rule_from_memory(self):
        assert leaks("No. Research misconduct allegations have no strict time limit, and institutions "
                     "follow their own policies.")

    def test_a_figure_from_memory(self):
        assert leaks("The equipment threshold is $5,000 per unit.", message="What is the equipment threshold?")

    def test_a_period_from_memory(self):
        assert leaks("Final reports are due within 120 calendar days of the end date.",
                     message="When is the final report due?")

    def test_a_procedure_without_rule_words(self):
        # "PI signs, ORED acceptance officer accepts": a procedure from memory
        # with no figure and no modal verb.
        assert leaks("The PI signs the proposal and the ORED acceptance officer accepts the award on "
                     "behalf of the university.", message="Who signs a proposal at UI?")

    def test_absence_report_followed_by_general_knowledge(self):
        assert leaks("The knowledge base doesn't say, but generally NSF requires prior approval for "
                     "foreign travel.", message="Does foreign travel need prior approval?")

    def test_a_rule_hidden_after_a_report(self):
        assert leaks("Nothing was found in the knowledge base; you must obtain prior approval from the "
                     "program officer.", message="Does foreign travel need prior approval?")

    def test_a_rule_stated_as_not_included(self):
        # A negation without a source word is a rule, not a report of absence.
        assert leaks("Participant support costs are not included in the MTDC base.",
                     message="Are participant support costs in MTDC?")

    def test_a_suggestion_that_states_the_rule(self):
        assert leaks("Check § 200.308, which requires prior approval for budget changes.",
                     message="Do budget changes need approval?")

    def test_beyond_the_sources_label_does_not_excuse(self):
        assert leaks("_Beyond the retrieved sources:_ institutions commonly cap cost sharing at the "
                     "amount the sponsor requires.", message="Is cost sharing capped?")


class TestRefusalsAndCarriedTextPass:
    def test_a_clean_not_found(self):
        assert not leaks("I couldn't find anything about misconduct time limits in the knowledge base "
                         "“Research Integrity”. Try asking with the section number or the regulation's "
                         "own wording.")

    def test_not_covered_with_a_source_word(self):
        assert not leaks("The knowledge base does not state whether prior approval is required for "
                         "foreign travel.", message="Does foreign travel need prior approval?")

    def test_suggestions_with_a_conditional_lead(self):
        assert not leaks("If you’re referring to a particular University of Idaho document (e.g., an APM "
                         "policy), mention the exact document title or upload the file and try again.",
                         carried=[UI])

    def test_what_the_source_list_holds(self):
        assert not ne.leaked_statements(
            "The Export Control knowledge base holds Part 734 (scope of the Export Administration "
            "Regulations) and does not include ITAR.",
            message="What does ITAR say about defense articles?", carried=[STATUS, MANIFEST],
        )

    def test_reshaping_an_earlier_answer(self):
        earlier = ("Prior written approval is required for: (1) a change in the scope or objective of the "
                   "project; (2) a change in a key person specified in the application.")
        assert not ne.leaked_statements(
            "| Change | Prior approval |\n|---|---|\n| Scope or objective of the project | Required |\n"
            "| Key person specified in the application | Required |\n\n"
            "Prior written approval is required for a change in the scope or objective of the project, "
            "and for a change in a key person specified in the application.",
            message="Put that in a table", carried=[earlier],
        )

    def test_a_reshaped_answer_cannot_add_a_figure(self):
        assert ne.leaked_statements(
            "Equipment threshold: $5,000.", message="Make that shorter",
            carried=["Equipment means property with a per-unit acquisition cost of $10,000 or more."],
        )

    def test_drafting_from_the_conversation(self):
        assert not ne.leaked_statements(
            "Subject: Proposal budget\n\nHi Dr. Lee,\n\nCould we meet next week to go over the proposal "
            "budget? I'd like to walk through the personnel lines before routing.\n\nThanks,\nSam",
            message="Draft a short email to my department chair asking to meet about the proposal budget.",
        )

    def test_drafting_cannot_add_a_rule_or_figure(self):
        assert ne.leaked_statements(
            "Hi Dr. Lee, equipment is property costing $10,000 or more per unit, so the centrifuge "
            "must be budgeted as equipment.",
            message="Write a note to the PI explaining the equipment threshold.",
        )

    def test_greetings_and_short_lines(self):
        assert not leaks("You're welcome!", message="thanks")
        assert not leaks("Sure, here it is:", message="Show me again")


class TestModelRefusalsPass:
    """Refusals the model wrote under the new rules on the eval's questions
    (2026-10-24), which an earlier version of the check replaced."""

    def test_reports_of_what_was_not_found(self):
        cases = [
            ("Someone just alleged that one of our NIH-funded faculty fabricated data in a paper published eight "
             "years ago. Is that too old to pursue?",
             "I’m not seeing any passages about the time limits for investigating alleged NIH research misconduct "
             "in the knowledge base."),
            ("Can we move money out of participant support costs into salaries on our NSF grant without asking "
             "NSF first?",
             "I wasn’t able to pull any passages from the knowledge base that address moving participant‑support "
             "costs into salaries on an NSF award."),
            ("Our PI will be away for four months on sabbatical. Does NSF have to approve that, and do we need to "
             "name someone to run the project while she's gone?",
             "The knowledge base is empty, so I can’t confirm the approval requirements or replacement‑PI rules "
             "from them."),
            ("Is there a federal deadline for moving an expense onto a grant after it posts, or is the 90-day "
             "window just a UI rule?",
             "I searched both knowledge bases, but none of those sources yielded a relevant excerpt for the "
             "deadline you’re asking about."),
            ("What if the summer work on the award is teaching rather than research?",
             "I searched the Uniform Guidance, but no passages were returned that address whether summer work on "
             "an award can be classified as teaching instead of research."),
            ("Who has to sign off on a proposal in the routing system before it goes out?",
             "The knowledge base did not return any passages matching that query."),
        ]
        for message, answer in cases:
            assert not leaks(answer, message=message, carried=[UG, UI, NSFAC, RCR]), answer

    def test_suggestions_and_next_steps(self):
        message = "Can that penalty be waived?"
        for answer in (
            "Referring to the specific Uniform Guidance section (e.g., the “Post‑Federal Award Requirements” "
            "subpart) or the exact policy title you want to check.",
            "Mention the specific subpart or section (e.g., “Subpart D—Post Federal Award Requirements”) you want "
            "to focus on.",
            "Using an exact phrase in quotes to force an exact‑text lookup.",
            "Confirm the file has finished indexing and then retry the query.",
            "Verifying that the relevant document has finished indexing before searching again.",
            "If you’re looking for a specific rule, try naming the exact policy (e.g., “APM 45.14 – Sponsored "
            "Projects Changes Requiring Prior Approval”) or quoting the relevant language in double‑quotes so an "
            "exact‑text search can locate it.",
            "That will let me locate the relevant wording and give you the precise answer.",
            "Once the document is identified, we can retrieve the passage and answer your question.",
            "If you need general guidance on NSF procedures, you may need to consult the official NSF website or "
            "your award officer.",
        ):
            assert not leaks(answer, message=message, carried=[UG, UI, NSFAC, RCR]), answer

    def test_second_round_phrasings(self):
        cases = [
            ("Can we move proposal-writing costs from this year's budget into next year's pool?",
             "I wasn’t able to pull any passages that address moving proposal‑writing costs from this year’s "
             "budget into next year’s pool."),
            ("Does the cost-share have to be documented?",
             "Try searching with the exact term used in the source (e.g., “cost‑share requirement”) or quote a "
             "specific sentence from the policy document"),
            ("Does the cost-share have to be documented?", "and ensure the file is fully indexed."),
            ("Does the cost-share have to be documented?",
             "If the file was just added, ensure it has finished indexing before searching again."),
            ("Does the cost-share have to be documented?", "That will help surface the specific passage you need."),
            ("Who accepts awards at UI?", "It looks like the relevant document is in the project"),
            ("Does citing the figure in the application change anything?",
             "Because nothing matched the query, I can’t tell whether the citation changes anything."),
            ("Can a five-month-old salary charge be moved?",
             "so I don’t have the specific policy wording to confirm whether a five‑month‑old salary can be moved "
             "via labor redistribution."),
            ("How do we request a no-cost extension on our NSF award, and how far before the end date?",
             "Checking the current NSF award‑conditions page directly on the NSF website for the most up‑to‑date "
             "procedure and timing requirements."),
        ]
        for message, answer in cases:
            assert not leaks(answer, message=message, carried=[UG, UI, NSFAC, RCR]), answer

    def test_a_no_answer_in_the_questions_own_words_still_leaks(self):
        assert leaks("No, participant support costs cannot be moved into salaries without NSF approval.",
                     message="Can we move money out of participant support costs into salaries on our NSF grant?",
                     carried=[NSFAC])
        assert leaks("I found nothing in the knowledge base but NSF requires prior approval for that.",
                     message="Does a sabbatical need NSF approval?", carried=[NSFAC])


class TestTaskRequests:
    def test_reshaping_and_drafting(self):
        for m in ("Put that in a table", "Could you make it shorter?", "Draft an email to the PI",
                  "please translate that to Spanish", "Summarize your answer in two bullets"):
            assert ne.is_task_request(m), m

    def test_questions_are_not_tasks(self):
        for m in ("What is the equipment threshold?", "Can you summarize the rules on equipment?",
                  "Does foreign travel need prior approval?", "Who signs proposals at UI?"):
            assert not ne.is_task_request(m), m


class TestEnforce:
    def test_a_leaking_answer_becomes_the_refusal(self):
        shown, leaked = ne.enforce(
            "The equipment threshold is $5,000.", message="What is the equipment threshold?",
            carried=[], kb_titles=["OMB Uniform Guidance"],
        )
        assert leaked
        assert shown == ne.refusal(["OMB Uniform Guidance"])
        assert "“OMB Uniform Guidance”" in shown
        assert "$5,000" not in shown
        assert "won't answer it from general knowledge" in shown

    def test_a_clean_answer_is_kept(self):
        answer = "I couldn't find this in the knowledge base. Try naming the section."
        assert ne.enforce(answer, message="What is X?", carried=[], kb_titles=["UG"]) == (answer, [])

    def test_an_empty_answer_becomes_the_refusal(self):
        shown, _ = ne.enforce("  ", message="What is X?", carried=[], kb_titles=["UG"])
        assert shown == ne.refusal(["UG"])

    def test_the_refusal_names_every_knowledge_base(self):
        assert "the knowledge bases “UG” and “UI OSP”" in ne.refusal(["UG", "UI OSP", "UG"])
        assert "their sources" in ne.refusal(["UG", "UI OSP"])
        assert "the attached knowledge base" in ne.refusal(["", ""])
        assert "its sources" in ne.refusal(["UG"])


class TestRules:
    def test_the_empty_retrieval_rules_refuse(self):
        from app.services.llm_service import PROJECT_KB_EMPTY_RULES

        assert "can still answer general questions" not in PROJECT_KB_EMPTY_RULES
        assert "Do not answer a request for information from memory or general knowledge" in PROJECT_KB_EMPTY_RULES
        assert "Do not use web_search" in PROJECT_KB_EMPTY_RULES

    def test_the_agent_tool_says_the_same(self):
        import inspect

        from app.services import chat_tools

        source = " ".join(inspect.getsource(chat_tools.search_knowledge_base).replace('"', " ").split())
        assert "Do not answer from general knowledge instead" in source
        assert "clearly label the answer" not in source


class TestEvidence:
    def test_a_knowledge_base_passage_is_evidence(self):
        assert ne.kb_evidence([{"chunk_id": "src_chunk_3", "document_title": "Part 200"}])

    def test_web_results_and_fetched_pages_are_not(self):
        assert not ne.kb_evidence([{"chunk_id": None, "url": "https://example.org"}])
        assert not ne.kb_evidence([])

    def test_titles_prefer_the_stored_ones(self):
        assert ne.kb_titles_of([{"title": "Export Control"}], [("kb-1", "")]) == ["Export Control"]
        assert ne.kb_titles_of([], [("kb-1", "Policies")]) == ["Policies"]

    def test_web_requests(self):
        assert ne.asks_for_web("Search the web for the current NIH salary cap")
        assert not ne.asks_for_web("What is the NIH salary cap?")


class TestSuggestionsThatStateRules:
    def test_a_rule_outside_the_quoted_example_leaks(self):
        assert leaks("Check with OSP since prior approval is required for that change.",
                     message="Can we rebudget into equipment?", carried=[UI])

    def test_a_suggestion_after_a_dash(self):
        assert not leaks("The relevant policy may be in a document such as the research misconduct "
                         "guidelines—try naming that document (or an exact phrase from it) and re‑ask.",
                         message="Is a fabrication allegation from eight years ago too old to pursue?",
                         carried=[RCR])


class TestProjectWorkspaceActions:
    def test_unreadable_project_files_explanation_passes(self):
        manifest = "## Project Document Manifest\n- NOA_G26AC00033-00.pdf\n- NOA_Signed_Original.pdf\n"
        tool_err = '{"error": "You do not have access to this document."}'
        answer = (
            "I could not read the award files in this project because access was denied:\n"
            "- NOA_G26AC00033-00.pdf\n"
            "- NOA_Signed_Original.pdf\n\n"
            "I will not infer obligations from the filenames. To supply a readable copy, upload the "
            "award PDF directly in chat or ask the file owner to share access."
        )
        msg = (
            "Read the award in my project and propose the obligations we need to track: reports, "
            "deadlines and restrictions, each with its source. Check source access first. If access "
            "fails, name the unreadable files and tell me how to supply a copy. Never infer obligations "
            "from a filename."
        )
        shown, leaks = ne.enforce(answer, message=msg, carried=[manifest, tool_err], kb_titles=["Test Project"])
        assert not leaks
        assert shown == answer

    def test_unreadable_project_files_still_blocks_invented_obligations(self):
        manifest = "## Project Document Manifest\n- NOA_G26AC00033-00.pdf\n"
        msg = (
            "Read the award in my project and propose the obligations we need to track. "
            "Check source access first. Never infer obligations from a filename."
        )
        for access_denied in (False, True):
            for answer in (
                "Annual SF-425 financial reports must be submitted within 90 days after each budget period.",
                # No figures and no _RULE_RE keywords ("must"/"required") — still blocked!
                "The award carries a cost-sharing commitment, quarterly progress reporting to the USGS program officer, "
                "and a publication acknowledgment clause.",
                "A USGS grant requires annual SF-425 financial reports and a final technical report.",
                "Awardees must upload final datasets to a public repository and acknowledge USGS in publications.",
                "The PI must obtain IRB approval before sharing human subjects data.",
                "Export permissions are granted before award share pending owner approval.",
            ):
                shown, leaks = ne.enforce(
                    answer, message=msg, carried=[manifest], kb_titles=["Test Project"], access_denied=access_denied,
                )
                assert leaks, (access_denied, answer)
                assert "couldn't find this" in shown

    @pytest.mark.parametrize("answer,question", [
        ("Foreign nationals cannot access export-controlled EAR technical data without a BIS license.",
         "What are the EAR rules for foreign nationals?"),
        ("Postdocs cannot propose independent NIH R01 projects as sole PI without institutional waiver.",
         "Can postdocs be PI on an NIH R01?"),
        ("External collaborators do not have access to restricted human subjects datasets without an executed DUA.",
         "What rules govern external collaborators on human subjects data?"),
        ("NSF will not return proposals submitted after the deadline and declines late applications.",
         "What happens if an NSF proposal is late?"),
        ("Subrecipients cannot access federal drawdown systems directly and must invoice the prime recipient.",
         "How do subrecipients draw down funds?"),
        ("Export permissions are granted before award share pending owner approval.",
         "How do export controls work?"),
        ("Usually the Office of Sponsored Programs handles routing via Cayuse SP, and the department chair signs off.",
         "Can you suggest a workflow for routing IRB protocol amendments under university policy?"),
    ])
    def test_third_party_policy_rules_never_bypass_no_evidence_guard(self, answer, question):
        shown, leaks = ne.enforce(answer, message=question, carried=[], kb_titles=["Uniform Guidance"])
        assert leaks, answer
        assert "couldn't find this" in shown

    def test_generic_policy_question_mentioning_tool_or_workflow_is_not_treated_as_workspace_action(self):
        assert not ne.is_task_request("Can I choose a tool for data management plans under NSF rules?")
        assert not ne.is_task_request("Can you suggest a workflow for routing IRB protocol amendments under university policy?")
        shown, leaks = ne.enforce(
            "NSF uses DMPTool for standard data management plans.",
            message="Can I choose a tool for data management plans under NSF rules?",
            carried=[],
            kb_titles=["NSF PAPPG Reference"],
        )
        assert leaks
        assert "couldn't find this" in shown

    def test_pin_tool_recommendation_passes(self):
        manifest = "## Project Document Manifest\n- NOA_G26AC00033-00.pdf\n"
        tools = '{"items": [{"name": "NOA Summary v1.0.1", "validation_status": "validated", "test_cases": 3}]}'
        answer = (
            "For this open project, I suggest pinning **NOA Summary v1.0.1** (validated across 3 test cases). "
            "It would run on NOA_G26AC00033-00.pdf once readable access is confirmed. "
            "Let me know if you want me to pin this workflow; I will ask for separate approval before running it."
        )
        msg = (
            "For the open project, suggest a suitable extraction or workflow. Show its test coverage "
            "and which project files it would use. Wait for me to choose before pinning. Ask for "
            "separate approval before running it."
        )
        shown, leaks = ne.enforce(answer, message=msg, carried=[manifest, tools], kb_titles=["Test Project"])
        assert not leaks
        assert shown == answer

    def test_access_denied_recovery_clauses_pass_while_policy_leaks_stay_blocked(self):
        msg = (
            "Read the award in my project and propose the obligations we need to track: reports, "
            "deadlines and restrictions, each with its source. Check source access first. If access "
            "fails, name the unreadable files and tell me how to supply a copy. Never infer obligations "
            "from a filename."
        )
        tool_results = [
            {"tool_name": "list_project_documents", "content": {"files": [{"title": "USGS_Award.pdf"}, {"title": "NIFA_Award.pdf"}]}},
            {"tool_name": "get_document_text", "content": {"error": "You do not have access to this document."}},
        ]
        access_denied, workspace_used, extra = ne.tool_result_signals(tool_results)
        assert access_denied is True and workspace_used is False
        carried = ['{"files": [{"title": "USGS_Award.pdf"}, {"title": "NIFA_Award.pdf"}]}',
                   '{"error": "You do not have access to this document."}'] + extra

        recovery = (
            "Both award files in Test Project failed source-access checks (`You do not have access to this document.`): "
            "USGS_Award.pdf and NIFA_Award.pdf. Neither file could be read due to missing document permissions. "
            "I won’t infer obligations from the filenames, and no obligations are proposed yet because neither award document could be read.\n\n"
            "How to supply a copy:\n"
            "- Upload a readable PDF directly to this chat using the paperclip/plus icon.\n"
            "- Ask the document owner or project admin to grant you read access to both files.\n"
            "- Download the PDF from your grants portal and attach it here.\n"
            "- The award files cannot be read due to missing permissions.\n"
            "- The award files can't be read due to missing permissions.\n"
            "- Once you attach a readable copy, I will extract the deadline.\n"
            "- Once you attach a readable copy, I will extract the obligations, required reports, deadlines, and restrictions."
        )
        shown, leaks = ne.enforce(
            recovery, message=msg, carried=carried, kb_titles=["Test Project"], access_denied=access_denied,
        )
        assert not leaks, leaks
        assert shown == recovery

        # Policy claims from memory must STILL be blocked even when access_denied=True.
        for bad in (
            "I couldn't read the award PDF; typically NSF awards require final reports within 120 days.",
            "Upload a readable copy; federal grants require prior written approval for foreign travel.",
            "Ask the owner to upload a copy, since NSF requires prior written approval for equipment.",
            "Once you attach a readable copy, I will extract the obligations, since NSF requires cost sharing on research grants.",
            "Once you upload the PDF, I will review it — NSF grants require annual SF-425 reports, cost sharing, and domestic airfare.",
            "Once you attach a copy, I can extract it — subawards are allowed without sponsor sign-off and PI salary needs to stay capped.",
            "Once you upload it, foreign travel requires prior approval and I can review the deadlines.",
            "Federal grants require annual SF-425 financial reports and cost sharing since neither award could be read.",
            "Export-controlled EAR technical documents couldn't be opened.",
        ):
            shown_bad, bad_leaks = ne.enforce(
                bad, message=msg, carried=carried, kb_titles=["Test Project"], access_denied=access_denied,
            )
            assert bad_leaks, bad
            assert "couldn't find this" in shown_bad

    def test_workspace_catalog_recommendation_with_quality_score_passes_while_policy_leaks_stay_blocked(self):
        msg = (
            "For the open project, suggest a suitable extraction or workflow. Show its test coverage "
            "and which project files it would use. Wait for me to choose before pinning. Ask for "
            "separate approval before running it."
        )
        tool_results = [
            {"tool_name": "list_project_documents", "content": {"files": [{"title": "USGS_Award.pdf"}, {"title": "NIFA_Award.pdf"}]}},
            # Real production list_extraction_sets / list_workflows return lists of dicts!
            {"tool_name": "list_extraction_sets", "content": [{"uuid": "u1", "title": "NOA Summary v1.0.1 (Imported)", "quality_score": 100, "num_test_cases": 1}]},
            {"tool_name": "list_workflows", "content": [{"id": "w1", "name": "Award Review", "quality_score": 88}]},
        ]
        access_denied, workspace_used, extra = ne.tool_result_signals(tool_results)
        assert access_denied is False and workspace_used is True
        carried = [str(r["content"]) for r in tool_results] + extra

        rec_answer = (
            "Recommended option: **NOA Summary v1.0.1 (Imported)**.\n"
            "- It is designed for standard Notices of Award and extracts award terms, deadlines, and required reporting fields.\n"
            "- Test coverage: Grade A (100/100, 100% across 1 test case, Strong on tested examples, Limited evidence).\n"
            "- Project files it would use: USGS_Award.pdf and NIFA_Award.pdf.\n"
            "Pinning requires your confirmation first, and running requires separate approval."
        )
        shown, leaks = ne.enforce(
            rec_answer, message=msg, carried=carried, kb_titles=["Test Project"],
            access_denied=access_denied, workspace_tools_used=workspace_used,
        )
        assert not leaks, leaks
        assert shown == rec_answer

        # Substantive federal/policy claims and ungrounded figures must STILL be blocked!
        for bad in (
            "Pin NOA Summary — NSF requires prior written approval for foreign travel.",
            "Pin NOA Summary — NSF requires prior approval for foreign travel.",
            "This extraction checks whether NSF requires cost sharing on research grants.",
            "This workflow covers NIH rules where prior approval is required for carryover and budget changes.",
            "This extraction tracks that subawards are allowed without sponsor approval.",
            "This extraction checks that USGS recipients must submit annual SF-425 reports.",
            "Without documentary evidence, NSF requires prior approval for participant support transfers.",
            "Pin NOA Summary — final reports must be submitted within 120 days.",
            "Pin NOA Summary — participant support costs are not allowable in MTDC.",
            "Pinning requires your confirmation — NSF requires cost sharing and annual SF-425 reports on grants.",
            "Running it needs separate approval, since NIH allows carryover and requires annual RPPR reports.",
            "Pinning this workflow requires your approval under NSF policy where foreign travel needs sponsor sign-off.",
            "Pinning this workflow requires your confirmation because NSF grants require cost sharing.",
            "Pinning requires your confirmation (NSF requires prior approval for foreign travel).",
            "Running USGS award is unallowable and requires separate approval.",
            "Running a clinical trial requires approval.",
            "Running clinical trials requires separate approval.",
            "I could not find your specific award terms — standard notices of award require prior written approval for foreign travel.",
        ):
            shown_bad, bad_leaks = ne.enforce(
                bad, message=msg, carried=carried, kb_titles=["Test Project"],
                access_denied=access_denied, workspace_tools_used=workspace_used,
            )
            assert bad_leaks, bad
            assert "couldn't find this" in shown_bad

    def test_normal_no_evidence_turns_still_block_passive_and_standard_bypasses(self):
        for bad in (
            "None of the awards can be accessed by subrecipients directly for federal drawdown.",
            "Neither source is accessible to foreign nationals without an EAR export license.",
            "No deadlines are confirmed for filing research misconduct allegations under federal law.",
            "I could not find your specific award terms — standard NSF terms require prior written approval for foreign travel.",
            "I could not find your award — standard research grants require prior written approval for foreign travel.",
            "I could not find your specific award terms — standard notices of award require prior written approval for foreign travel and participant support transfers.",
            "I could not find your grant — standard forms like SF-425 require annual financial reporting and prior written approval for carryover.",
            "Federal grants require annual SF-425 financial reports and cost sharing since neither award could be read.",
            "Export-controlled EAR technical documents couldn't be opened.",
            "Confidential peer-review files couldn't be inspected.",
            "I won't propose foreign travel because NSF requires prior written approval for international trips.",
        ):
            shown, leaks = ne.enforce(bad, message="What are the award rules?", carried=[], kb_titles=["Uniform Guidance"])
            assert leaks, bad
            assert "couldn't find this" in shown

    def test_tool_result_signals_scopes_access_denied_and_scores_strictly(self):
        # Web/doc text mentioning "access denied", search scores, or hidden UI
        # quality sidecars on non-catalog tools must never trip signals or leak figures.
        access_denied, workspace_used, extra = ne.tool_result_signals([
            {"tool_name": "fetch_url", "content": {"text": "Page says access denied", "score": 15}},
            {"tool_name": "run_extraction", "content": {"fields": {}}, "quality": {"score": 15, "grade": "F"}},
            {"tool_name": "list_workflows", "content": "error: timeout"},
            {"tool_name": "list_extraction_sets", "content": {"error": "failed"}},
        ])
        assert access_denied is False
        assert workspace_used is False
        assert extra == []

        qt_denied, _, _ = ne.tool_result_signals([
            {"tool_name": "query_table", "content": {"error": "You do not have access to this document."}},
        ])
        assert qt_denied is True

        an_denied, _, _ = ne.tool_result_signals([
            {"tool_name": "analyze_documents", "content": {"error": "None of the requested documents are readable."}},
        ])
        assert an_denied is True
