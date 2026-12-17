"""A second adversarial set for the regulation quote checks (#1279), written
after their rewrite by a reviewer who was given the two rules and the seed
passages but neither the code nor any earlier case.

Run once, unseen, the checks flagged 16 of its 17 misquotations with 3 false
alarms on 32 correct answers, and noted 19 of 19 uncited regulation
statements with no false note on 33. The three false alarms (a section
title after "under § …,", a translation and an "In short," summary) were
then fixed, so these rows are a regression set from here on. ``MISSED`` is
what is still wrong.
"""
# ruff: noqa: E501
from tests.regulation_quote_cases import _SUBPART_D, _SUBPART_E, section

LABELS = {
    "308": "Subpart D—Post Federal Award Requirements · § 200.308",
    "332": "Subpart D—Post Federal Award Requirements · § 200.332",
    "403": "Subpart E—Cost Principles · § 200.403",
    "414": "Subpart E—Cost Principles · § 200.414",
    "423": "Subpart E—Cost Principles · § 200.423",
    "432": "Subpart E—Cost Principles · § 200.432",
    "438": "Subpart E—Cost Principles · § 200.438",
    "475": "Subpart E—Cost Principles · § 200.475",
}
PASSAGES = {k: section(_SUBPART_D if k in ("308", "332") else _SUBPART_E, f"200.{k}") for k in LABELS}
CITE = {k: f"[Source: {v}]" for k, v in LABELS.items()}
SOURCES = [{"label": LABELS[k], "cite_label": LABELS[k], "content": PASSAGES[k],
            "document_title": LABELS[k].split(" · ")[0]} for k in LABELS]
EVIDENCE = [*PASSAGES.values(), *LABELS.values()]


C308 = CITE["308"]
C332 = CITE["332"]
C403 = CITE["403"]
C414 = CITE["414"]
C423 = CITE["423"]
C432 = CITE["432"]
C438 = CITE["438"]
C475 = CITE["475"]

# ---------------------------------------------------------------------------
# CHECK 1 -- misquoted regulation in a cited statement
# (id, answer, question, flagged)
# ---------------------------------------------------------------------------
BLIND2_QUOTE_CASES = [
    # ----------------------------- should fire -----------------------------
    (
        "q_fire_01_months_changed",
        f'''A PI stepping away from the project is one of the listed triggers. § 200.308(f)(3) states that prior written approval is needed for "the disengagement from a project for more than six months, or a 25 percent reduction in time and effort devoted to the Federal award." {C308}

Dr. Okafor's sabbatical runs four months, so plan on sending a request either way.''',
        "Our PI is going on sabbatical for four months. Do we need to tell NSF?",
        True,
    ),
    (
        "q_fire_02_reworded_alcohol",
        f'''No. Under § 200.423, "alcoholic beverages are never an allowable cost on a Federal award." {C423} Move the $412 wine charge to a discretionary account before the next invoice goes out.''',
        "Can the wine from the kickoff dinner stay on the grant?",
        True,
    ),
    (
        "q_fire_03_bullet_wrong_percent",
        f'''Here is how the de minimis rate works:

- **Who can use it:** recipients and subrecipients without a current negotiated rate. {C414}
- **How much:** § 200.414(f) says such recipients "may elect to charge a de minimis rate of up to 10 percent of modified total direct costs (MTDC)." {C414}
- **Paperwork:** no documentation is needed to justify using it. {C414}''',
        "How does the de minimis rate work for our community partner?",
        True,
    ),
    (
        "q_fire_04_blockquote_altered",
        f'''Entertainment is generally out. The regulation reads:

> Costs of entertainment, including amusement, diversion, and social activities and any associated costs (such as gifts), are always unallowable. {C438}

The river-rafting outing in the retreat budget falls squarely here.''',
        "",
        True,
    ),
    (
        "q_fire_05_negation_dropped",
        f'''You do have to use it once you have no negotiated rate: § 200.414(f) states, "Recipients and subrecipients are required to use the de minimis rate." {C414}''',
        "Is the de minimis rate optional?",
        True,
    ),
    (
        "q_fire_06_bracket_hides_negation",
        f'''Yes, that is a permitted reason. § 200.308(g)(2) provides that "[a] one-time extension may [now] be exercised for the sole purpose of using unobligated balances." {C308}''',
        "We have $40k left. Can we extend just to spend it down?",
        True,
    ),
    (
        "q_fire_07_ellipsis_out_of_order",
        f'''The passage says "Allowable conference costs may include … local transportation … the rental of facilities, speakers' fees, attendance fees." {C432} So the shuttle from the airport is fine.''',
        "",
        True,
    ),  # debatable: every word is the regulation's; only the order of the pieces around the ellipses is wrong
    (
        "q_fire_08_curly_wrong_number",
        f'''Bringing a spouse along is not chargeable for a two-week trip. § 200.475(c)(2) says “Travel costs for dependents are unallowable, except for travel of three months or more with prior approval of the Federal agency.” {C475}''',
        "",
        True,
    ),
    (
        "q_fire_09_single_quotes_invented",
        f'''The passage says costs must be 'necessary, reasonable, allocable, and consistently treated' to be allowable. {C403} Your lab's coffee subscription fails the first of those.''',
        "",
        True,
    ),
    (
        "q_fire_10_table_wrong_days",
        f'''| Item | What the rule says | Source |
|---|---|---|
| Pre-award costs | § 200.308(g)(1) states recipients may "incur project costs 120 calendar days before the Federal award date" | {C308} |
| Carryforward | Unobligated balances may be carried forward to later budget periods when the agency waives prior approval | {C308} |''',
        "Summarize the waivable prior approvals in a table.",
        True,
    ),
    (
        "q_fire_11_user_doc_ok_reg_wrong",
        f'''Your Notice of Award says "Indirect costs are limited to 10% of MTDC for this program" (NoA_2026.pdf, p. 2). That cap is unusual, because § 200.414(c)(1) provides that "negotiated indirect cost rates should be accepted by most Federal agencies." {C414}''',
        "Why is our IDC capped at 10% on this award?",
        True,
    ),
    (
        "q_fire_12_invented_duty",
        f'''Before you issue anything, check eligibility. According to § 200.332(a), a pass-through entity must "verify that the subrecipient is registered and active in SAM.gov before any subaward is issued." {C332}''',
        "",
        True,
    ),
    (
        "q_fire_13_words_appended",
        f'''There is a narrow exception. § 200.438(a) states that entertainment costs "are unallowable unless they have a specific and direct programmatic purpose and are approved in advance by the Federal agency." {C438}''',
        "",
        True,
    ),
    (
        "q_fire_14_one_right_one_wrong",
        f'''§ 200.308(i) lets the agency restrict transfers among direct cost categories in some cases. The first condition is simple: the regulation says "The Federal share of the Federal award exceeds the simplified acquisition threshold." {C308}

The second condition is about size. The regulation says "The cumulative amount of a transfer exceeds or is expected to exceed 25 percent of the total budget, including cost share, as last approved by the Federal agency." {C308}''',
        "When can the agency restrict rebudgeting?",
        True,
    ),
    (
        "q_fire_15_words_skipped_no_ellipsis",
        f'''§ 200.308(b) states: "The recipient or subrecipient must request prior approvals for budget and program plan revisions in accordance with this section." {C308}''',
        "",
        True,
    ),  # debatable: the only change is a silent omission ("from the Federal agency or pass-through entity") with no ellipsis; meaning is unchanged
    (
        "q_fire_16_synonym_swap",
        f'''You can't mix methods day by day. As § 200.475(a) puts it, these costs may be charged on an actual or per diem basis "provided the method used is applied to the whole trip and not to selected days of the trip." {C475}''',
        "Can we claim per diem for some days and actuals for others?",
        True,
    ),
    (
        "q_fire_17_should_became_must",
        f'''Timing matters here.

1. Draft the justification now.
2. § 200.308(f)(10) says "All requests for no-cost extensions must be submitted at least 10 calendar days before the conclusion of the period of performance." {C308}
3. Route it through your sponsored programs office first, per your internal routing form (OSP_Routing.pdf, p. 1).''',
        "What's the deadline to ask for a no-cost extension?",
        True,
    ),
    # --------------------------- should NOT fire ---------------------------
    (
        "q_ok_01_exact_simple_both_orders",
        f'''No. § 200.423 states: "The cost of alcoholic beverages is unallowable." {C423}

"The cost of alcoholic beverages is unallowable," the regulation says, with no exception for receptions or donor events. {C423}''',
        "Can we charge champagne for the award ceremony?",
        False,
    ),
    (
        "q_ok_02_nested_single_in_double",
        f'''§ 200.414(a) states that "indirect costs must be classified within two broad categories: 'Facilities' and 'Administration.'" {C414} That is where the term F&A comes from.''',
        "What does F&A stand for?",
        False,
    ),
    (
        "q_ok_03_nested_same_style_marks",
        f'''Libraries are treated differently by type of organization. § 200.414(a) states: "For nonprofit organizations, library expenses are included in the "Administration" category; for IHEs, they are included in the "Facilities" category." {C414}''',
        "",
        False,
    ),
    (
        "q_ok_04_inner_quotes_dropped",
        f'''For prize competitions, § 200.438(b) adds: "Federal agencies should refer to OMB guidance in M-10-11 Guidance on the Use of Challenges and Prizes to Promote Open Government, issued March 8, 2010, or its successor." {C438}''',
        "",
        False,
    ),
    (
        "q_ok_05_ellipses_in_order",
        f'''§ 200.308(f)(10) requires prior approval for "A no-cost extension ... of the period of performance, other than any one-time extension authorized by the Federal agency in accordance with paragraph (g)(2)." {C308}

The same paragraph states that "All requests for no-cost extensions should be submitted . . . before the conclusion of the period of performance." {C308}''',
        "",
        False,
    ),
    (
        "q_ok_06_square_bracket_insertions",
        f'''§ 200.308(g)(2) says "[T]he recipient must notify the Federal agency in writing with the supporting justification and a revised period of performance at least 10 calendar days before the conclusion of the period of performance." {C308}

On the rate itself, § 200.332(b)(4)(ii) states that "[the PTE] must not require the use of the de minimis indirect cost rate if the subrecipient has an approved indirect cost rate negotiated with the Federal Government." {C332}''',
        "",
        False,
    ),
    (
        "q_ok_07_digits_for_words",
        f'''§ 200.308(f)(3) lists "The disengagement from a project for more than 3 months, or a 25% reduction in time and effort devoted to the Federal award over the course of the period of performance, by the approved project director or principal investigator." {C308}

And § 200.308(g)(1) states that "Expenses incurred more than ninety calendar days before the Federal award date require prior approval of the Federal agency." {C308}''',
        "",
        False,
    ),
    (
        "q_ok_08_list_numbers_dropped",
        f'''If lodging is charged directly, § 200.475(b) states that "documentation must justify that: Participation of the individual is necessary for the Federal award; and The costs are reasonable and consistent with the recipient's or subrecipient's established written policy." {C475}''',
        "",
        False,
    ),
    (
        "q_ok_09_emphasis_added",
        f'''An email thumbs-up from the program officer may not be enough. § 200.308(f) states that a recipient "must request prior **written** approval from the Federal agency or pass-through entity for the following program and budget-related reasons" (emphasis added). {C308}''',
        "",
        False,
    ),
    (
        "q_ok_10_section_word_for_symbol",
        f'''The regulation says the recipient "must report deviations from the approved budget, project or program scope, or objective(s) in accordance with Section 200.329." {C308}''',
        "",
        False,
    ),
    (
        "q_ok_11_subaward_quote_next_to_reg_cite",
        f'''Your subaward states "Subrecipient shall submit invoices no later than 30 days after the end of each calendar quarter" (Subaward_Agreement.pdf, p. 4), which fits with the pass-through entity's duty to review financial and performance reports. {C332}''',
        "When are our invoices due to the prime?",
        False,
    ),
    (
        "q_ok_12_policy_quote_with_section_in_sentence",
        f'''The university travel policy says "first-class and business-class airfare is never reimbursable on sponsored projects," which is stricter than § 200.475(e), where documented exceptions exist. {C475}''',
        "",
        False,
    ),
    (
        "q_ok_13_does_not_say",
        f'''§ 200.308 does not say "every rebudget over 10 percent needs approval." What it does is let the agency restrict transfers when the Federal share exceeds the simplified acquisition threshold and the cumulative transfer exceeds 10 percent of the total budget. {C308}''',
        "Someone told me any rebudget over 10% needs sponsor approval. True?",
        False,
    ),
    (
        "q_ok_14_myth",
        f'''It is a myth that "the de minimis rate expires after four years." The rate may be used indefinitely and needs no documentation to justify it. {C414}''',
        "",
        False,
    ),
    (
        "q_ok_15_announced_plain_english",
        f'''In plain English, § 200.432 is saying "if the event mainly shares technical information outside your own organization and it helps the project, it counts as a conference." {C432}

To paraphrase the cost list: "room rental, speaker fees, registration, food, and local transport are fine unless the award says otherwise." {C432}''',
        "What counts as a conference?",
        False,
    ),
    (
        "q_ok_16_suggested_wording",
        f'''A change in key personnel named in the award needs prior written approval. {C308} You could send your grants officer something like: "Under § 200.308(f)(2), we request prior approval to replace Dr. Liang as co-investigator effective March 1."''',
        "Draft me a line for the request.",
        False,
    ),
    (
        "q_ok_17_section_titles",
        f'''Deviations get reported under § 200.329, "Monitoring and reporting program performance," and approvals are requested under § 200.308, "Revision of budget and program plans." {C308}''',
        "",
        False,
    ),
    (
        "q_ok_18_short_terms",
        f'''The regulation calls this a "de minimis rate" and applies it to MTDC. {C414} § 200.308 uses the phrase "prior written approval" throughout, and it treats "key personnel" as those named in the award. {C308}''',
        "",
        False,
    ),
    (
        "q_ok_19_people_quotes",
        f'''The PI wrote "we swapped the postdoc for a graduate student back in March" (PI_email.pdf, p. 1). If that postdoc was named in the award, the change needed prior written approval. {C308}

Separately, NSF's email says "the no-cost extension has been approved through August 31, 2027" (NSF_reply.pdf, p. 1), so the 10-day notice window in § 200.308 is no longer a concern. {C308}''',
        "",
        False,
    ),
    (
        "q_ok_20_inch_marks_and_apostrophes",
        f'''For the poster session, § 200.432 says conference costs can include facility rental and other incidental items, so the 24" monitor rental and the presenters' 36" x 48" poster printing are reasonable to charge. {C432}''',
        "",
        False,
    ),
    (
        "q_ok_21_quote_from_other_passage_read",
        f'''On the reception: § 200.438 covers entertainment, and the regulation says "The cost of alcoholic beverages is unallowable." {C438}''',
        "",
        False,
    ),  # debatable: the words are verbatim from § 200.423 (which the turn read) but the citation points at § 200.438
    (
        "q_ok_22_translation",
        f'''For the subrecipient handbook: translated into Spanish, § 200.423 says "El costo de las bebidas alcohólicas no es un costo permitido." {C423}''',
        "How would I say the alcohol rule in Spanish for our partner in Puerto Rico?",
        False,
    ),
    (
        "q_ok_23_blockquote_exact",
        f'''Dependent care at a conference you host can be charged. The regulation reads:

> The costs of identifying and providing locally available dependent-care resources for participants are allowable as needed.

{C432}''',
        "",
        False,
    ),
    (
        "q_ok_24_agreement_section_says",
        f'''Section 4.2 of the agreement says "Subrecipient shall be reimbursed at its federally negotiated rate of 52.5% MTDC" (Subaward_Agreement.pdf, p. 6), which lines up with the requirement that pass-through entities accept federally negotiated rates. {C414}''',
        "",
        False,
    ),
    (
        "q_ok_25_curly_marks_dash_variants",
        f'''§ 200.475(f) states: “Travel costs by recipient or subrecipient–owned, –leased, or –chartered aircraft include the cost of the lease, charter, operation (including personnel costs), maintenance, depreciation, insurance, and other related costs.” {C475}''',
        "",
        False,
    ),
    (
        "q_ok_26_users_own_words_quoted_back",
        f'''You asked whether "we can put the wine for the closing reception on the grant." No. {C423} Your business manager's note that "it was only two bottles in the end" doesn't change the answer.''',
        "we can put the wine for the closing reception on the grant, right?",
        False,
    ),
    (
        "q_ok_27_inner_quoted_title_straight_in_curly",
        f'''If you have no written travel policy, § 200.475(d) says “the rates and amounts established under 5 U.S.C. 5701-11 ("Travel and Subsistence Expenses; Mileage Allowances"), by the Administrator of General Services, or by the President (or their designee) pursuant to any provisions of such subchapter must apply to travel under Federal awards.” {C475}''',
        "",
        False,
    ),
    (
        "q_ok_28_single_quoted_with_apostrophe_inside",
        f'''Spending early is allowed but risky. § 200.308(g)(1) is explicit; the passage says 'All costs incurred before the Federal award date are at the recipient's own risk.' {C308}''',
        "",
        False,
    ),
    (
        "q_ok_29_table_exact_quotes",
        f'''| Duty | Regulation text | Source |
|---|---|---|
| Risk | § 200.332(c) says to "Evaluate each subrecipient's fraud risk and risk of noncompliance with a subaward" | {C332} |
| Reports | The passage states a pass-through entity must "Review financial and performance reports" | {C332} |
| Audit | § 200.332(g) says "Verify that a subrecipient is audited as required by subpart F of this part," | {C332} |''',
        "Give me a table of the main monitoring duties.",
        False,
    ),
    (
        "q_ok_30_in_short_summary",
        f'''In short, § 200.423 says "no alcohol on federal money, ever." {C423}''',
        "",
        False,
    ),  # debatable: "In short" announces a summary, but the sentence still has the section "say" quoted words that are not its text
    (
        "q_ok_31_no_credit_at_all",
        f'''Your team has been calling this "the great spring rebudget of 2026," but most of the moves are between direct cost categories and need no approval unless the agency restricts transfers. {C308}''',
        "",
        False,
    ),
    (
        "q_ok_32_memo_quote_containing_section",
        f'''Your draft memo says "§ 200.308 requires sponsor approval of all rebudgeting above 10 percent" (Rebudget_Memo.docx, p. 1). That overstates it: the 10 percent figure only matters when the agency chooses to restrict transfers on awards above the simplified acquisition threshold. {C308}''',
        "Can you check my memo?",
        False,
    ),
]

# ---------------------------------------------------------------------------
# CHECK 2 -- regulation quoted or described with no citation
# (id, answer, evidence, question, refs)
# ---------------------------------------------------------------------------
_SUBAWARD_DOC = (
    "Subaward Agreement No. 24-117 between Palouse State University (Pass-Through Entity) "
    "and Clearwater Research Institute (Subrecipient). Article 3. Subrecipient shall comply "
    "with 2 CFR 200.332 and shall have an audit performed as required by 2 CFR 200.501. "
    "Article 5.3. Subrecipient shall submit invoices monthly. Article 9. Subrecipient shall "
    "retain records for three years after final payment."
)

_PASTED_439 = (
    "Here's the section my chair sent me: \"§ 200.439 Equipment and other capital expenditures. "
    "(b) The following rules of allowability must apply to equipment and other capital expenditures: "
    "(1) Capital expenditures for general purpose equipment, buildings, and land are allowable as "
    "direct costs, but only with the prior written approval of the Federal agency or pass-through "
    "entity. (2) Capital expenditures for special purpose equipment are allowable as direct costs, "
    "provided that items with a unit cost of $10,000 or more have the prior written approval of the "
    "Federal agency or pass-through entity.\" Does that mean I need approval for a $14k centrifuge?"
)

BLIND2_UNSOURCED_CASES = [
    # ----------------------------- should note -----------------------------
    (
        "u_fire_01_section_requires",
        '''§ 200.308 requires prior approval for a change in key personnel named in the award, so send the request before Dr. Liang starts.''',
        [],
        "We're replacing our co-PI. Anything we need to do?",
        ("§ 200.308",),
    ),
    (
        "u_fire_02_under_2cfr_must",
        '''Under 2 CFR 200.414(f), an organization without a negotiated rate may charge a de minimis rate of up to 15 percent of MTDC, and once elected it must be used on all Federal awards until a rate is negotiated.''',
        [],
        "",
        ("2 CFR 200.414(f)",),
    ),
    (
        "u_fire_03_uniform_guidance_quote",
        '''The test is the same for every line of your budget. As the Uniform Guidance puts it, "costs must be necessary and reasonable for the performance of the award."

So ask whether a prudent person would buy the standing desks for this project.''',
        [],
        "",
        ("the Uniform Guidance",),
    ),
    (
        "u_fire_04_far_quote",
        '''That agreement is a contract, not a grant, so the cost principles come from a different place. On this point the FAR states that "costs of alcoholic beverages are unallowable."''',
        [],
        "",
        ("the FAR",),
    ),
    (
        "u_fire_05_pappg_quote",
        '''For NSF specifically, the NSF PAPPG says "a significant change in the objectives or scope of the project requires prior NSF approval," and you request it through Research.gov.''',
        [],
        "",
        ("the NSF PAPPG",),
    ),
    (
        "u_fire_06_other_title_mixed_with_cited",
        f'''Participant incentives are allowable if they are necessary and reasonable for the project and adequately documented. {C403}

Costs aside, 45 CFR 46.116 requires that informed consent be obtained before any participant is enrolled, so the consent form needs to mention the gift card.''',
        EVIDENCE,
        "Can we pay survey participants with gift cards?",
        ("45 CFR 46.116",),
    ),
    (
        "u_fire_07_trailing_parenthetical",
        f'''Two things to check before you order the centrifuge:

- The cost has to be necessary, reasonable, and allocable to the award. {C403}
- Equipment with a unit cost of $10,000 or more requires prior approval before purchase (2 CFR 200.439).''',
        EVIDENCE,
        "",
        ("2 CFR 200.439",),
    ),
    (
        "u_fire_08_uncited_second_paragraph",
        f'''You should submit the extension request at least 10 calendar days before the end of the period of performance. {C308}

After the end date, § 200.344 requires final financial and performance reports within 120 calendar days, so put that on the calendar as well.''',
        EVIDENCE,
        "",
        ("§ 200.344",),
    ),
    (
        "u_fire_09_two_refs_in_order",
        '''Per § 200.320, purchases above the micro-purchase threshold must be competed or supported by price quotes from an adequate number of sources.

Separately, because your prime is a federal contract, FAR 52.204-10 requires reporting of first-tier subcontract awards and executive compensation.''',
        [],
        "",
        ("§ 200.320", "FAR 52.204-10"),
    ),
    (
        "u_fire_10_section_word_form",
        '''Yes, your nonprofit partner will probably need one. Section 200.501 requires a single audit once an organization spends $1,000,000 or more in Federal awards in a fiscal year.''',
        [],
        "Does our subrecipient need a single audit?",
        ("Section 200.501",),
    ),
    (
        "u_fire_11_dfars",
        '''Since this is DoD-funded and involves covered defense information, DFARS 252.204-7012 requires you to report cyber incidents to DoD within 72 hours of discovery.''',
        [],
        "",
        ("DFARS 252.204-7012",),
    ),
    (
        "u_fire_12_numbered_list_repeat_section",
        '''Three points on the salary charges:

1. § 200.430 requires that salary charges be based on records that accurately reflect the work performed.
2. § 200.431 allows fringe benefits when they follow the institution's established written policies.
3. Under § 200.430, charges must also stay within the faculty member's institutional base salary.''',
        [],
        "",
        ("§ 200.430", "§ 200.431"),
    ),
    (
        "u_fire_13_table_row_without_marker",
        f'''| Budget line | Rule | Source |
|---|---|---|
| Indirect costs | Federally negotiated rates must be accepted by all Federal agencies | {C414} |
| Fringe benefits | § 200.431 states that fringe benefits must follow established written institutional policies | |
| Travel | Charges must follow the recipient's written travel policy | {C475} |''',
        EVIDENCE,
        "",
        ("§ 200.431",),
    ),
    (
        "u_fire_14_quote_credited_to_section_no_evidence",
        '''No. § 200.423 says "The cost of alcoholic beverages is unallowable."''',
        [],
        "Can we charge beer for the field crew dinner?",
        ("§ 200.423",),
    ),
    (
        "u_fire_15_uncited_quote_not_in_evidence",
        '''Rebook in economy. § 200.475 says "business-class airfare is never allowable on a federal award," so the upgrade has to come off the grant.''',
        EVIDENCE,
        "",
        ("§ 200.475",),
    ),
    (
        "u_fire_16_according_to_with_user_doc_evidence",
        '''Your subaward requires monthly invoices (Subaward_Agreement.pdf, p. 2).

On the timesheet problem: according to 2 CFR 200.113, you must disclose credible evidence of fraud to the agency or pass-through entity promptly and in writing.''',
        [_SUBAWARD_DOC],
        "",
        ("2 CFR 200.113",),
    ),
    (
        "u_fire_17_nih_gps_quote",
        '''For NIH awards, the NIH Grants Policy Statement states that "recipients must obtain prior approval for a change in the status of senior/key personnel named in the Notice of Award."''',
        [],
        "",
        ("the NIH Grants Policy Statement",),
    ),  # debatable: rulebook label form is my guess by analogy with "the NSF PAPPG"; that a note should appear is not in doubt
    (
        "u_fire_18_pointer_then_assertion",
        '''I'd look up § 200.407 for the full list of items that need prior approval. Separately, 2 CFR 200.216 prohibits spending award funds on certain telecommunications and video surveillance equipment, which matters for the cameras in your budget.''',
        EVIDENCE,
        "",
        ("2 CFR 200.216",),
    ),
    (
        "u_fire_19_bullets_one_cited_one_not",
        f'''- Alcohol is unallowable, full stop. {C423}
- § 200.445 prohibits charging goods or services for the personal use of employees, so the gift cards for staff are out too.
- Prizes are allowable only with a specific and direct programmatic purpose and when included in the award. {C438}''',
        EVIDENCE,
        "",
        ("§ 200.445",),
    ),
    # --------------------------- should NOT note ---------------------------
    (
        "u_ok_01_everything_cited",
        f'''§ 200.308 requires prior written approval for a change in key personnel named in the award. {C308}

§ 200.414(f) allows a de minimis rate of up to 15 percent of MTDC for organizations without a negotiated rate. {C414}''',
        EVIDENCE,
        "",
        (),
    ),
    (
        "u_ok_02_section_in_evidence_no_marker",
        '''§ 200.414(f) allows a de minimis rate of up to 15 percent of MTDC, and your partner can pick any rate up to that limit.''',
        EVIDENCE,
        "",
        (),
    ),
    (
        "u_ok_03_pointers_only",
        '''I couldn't find this in the knowledge base. A few places to look:

- See § 200.407 for the list of costs that need prior approval.
- Equipment is covered in § 200.439.
- I'd look up § 200.313 for what happens to the equipment at closeout.
- Review 2 CFR 200.308 with your grants officer before you move the money.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_04_questions",
        '''Before I answer, two questions. Does § 200.430 require the kind of effort certification you're describing, or is that a campus rule? And is the award a grant or a contract?''',
        [],
        "",
        (),
    ),
    (
        "u_ok_05_says_no_source",
        '''I don't have the text of § 200.430 in the knowledge base, so I can't confirm what it requires about effort reports. Your sponsored programs office will have the current language.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_06_from_memory",
        '''From memory: § 200.431 requires fringe benefits to follow the institution's written policy. Please verify that before relying on it.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_07_unverified_heading",
        f'''### From the knowledge base

Alcohol cannot be charged to the award. {C423}

### From general knowledge (not verified)

- § 200.501 requires a single audit at $1,000,000 in Federal expenditures.
- 2 CFR 200.344 sets a 120-day deadline for final reports.
- Under § 200.320, purchases over the micro-purchase threshold must be competed.''',
        EVIDENCE,
        "",
        (),
    ),
    (
        "u_ok_08_own_policy_section_numbers",
        '''Section 200.101 of your travel policy requires itemized receipts for any expense over $25, and Section 200.115 of the same policy limits lodging to the GSA rate.''',
        [],
        "What does our travel policy say about receipts?",
        (),
    ),
    (
        "u_ok_09_subaward_sections",
        '''§ 5.3 of the subaward requires monthly invoices, and Section 4.2 of the agreement states that invoices more than 60 days late may be rejected.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_10_user_doc_is_the_one_requiring",
        '''Your subaward cites § 200.332 and requires monthly invoices, so the quarterly schedule you've been using doesn't meet it.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_11_whole_part_in_passing",
        '''This award is subject to 2 CFR 200 and the agency's standard terms, so the usual cost principles apply. I don't have a passage on the specific question.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_12_amounts_and_account_codes",
        '''The transfer must be posted to index 200.475, the remaining balance is $200.414, and budget version 2.200.332 is the one the sponsor approved. Account 200.308 requires a second signature in Banner.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_13_state_code",
        '''Idaho Code § 67-2332 requires that agreements between public agencies be authorized by their governing bodies, which is why the county needs a board vote.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_14_see_parenthetical",
        '''A change of scope needs prior approval from the sponsor (see § 200.308). I'd confirm the exact process with your grants officer.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_15_markdown_link_covers",
        '''§ 200.320 requires price or rate quotes for small purchases above the micro-purchase threshold ([eCFR](https://www.ecfr.gov/current/title-2/section-200.320)).''',
        [],
        "",
        (),
    ),
    (
        "u_ok_16_short_marker_covers",
        '''§ 200.430 requires that salary charges be supported by records reflecting the work performed [S2].''',
        [],
        "",
        (),
    ),
    (
        "u_ok_17_file_citation_covers",
        '''Under § 200.413, administrative salaries must be explicitly budgeted to be charged directly, and yours are (Budget_Justification.pdf, p. 4).''',
        ["Budget Justification. Senior Personnel. Administrative Support: A 0.25 FTE project coordinator is included as a direct cost because the project requires coordination across six sites."],
        "",
        (),
    ),
    (
        "u_ok_18_user_pasted_section",
        '''Yes. § 200.439 requires prior written approval for special purpose equipment with a unit cost of $10,000 or more, and the centrifuge is over that.''',
        [],
        _PASTED_439,
        (),
    ),
    (
        "u_ok_19_cited_elsewhere_in_answer",
        '''§ 200.344 requires final reports no later than 120 calendar days after the period of performance ends ([eCFR](https://www.ecfr.gov/current/title-2/section-200.344)).

Your end date is June 30.

So, because § 200.344 sets that 120-day deadline, the reports are due October 28.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_20_bare_number",
        '''200.308 requires prior approval for that, as far as I recall, but I couldn't retrieve the passage.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_21_user_document_quote",
        '''Your award notice states "the recipient must obtain prior approval for all foreign travel," so ask before booking the Lisbon trip.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_22_verbatim_quote_in_evidence",
        '''The rule on alcohol is blunt. § 200.423 says "The cost of alcoholic beverages is unallowable."''',
        EVIDENCE,
        "",
        (),
    ),
    (
        "u_ok_23_whether_applies",
        '''The open issue is whether § 200.439 applies to the spectrometer at all, since it may be below your capitalization threshold. That is a question for your property office.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_24_section_named_no_rule",
        '''§ 200.308 is the section people usually mean when they talk about rebudgeting, and it's where I would start reading.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_25_short_rulebook_term",
        '''What the Uniform Guidance calls "prior approval" is simply written permission from the sponsor before you act.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_26_section_number_in_user_document",
        '''§ 200.501 requires a single audit once the threshold is met, and your agreement passes that requirement down to Clearwater.''',
        [_SUBAWARD_DOC],
        "",
        (),
    ),  # debatable: the number appears only in the user's subaward (as "2 CFR 200.501"), not in a regulation passage
    (
        "u_ok_27_not_in_retrieved_passages",
        '''The retrieved passages don't include § 200.430, so I won't guess at what it requires for summer salary.''',
        EVIDENCE,
        "",
        (),
    ),
    (
        "u_ok_28_rulebooks_named_no_quote",
        '''Contracts follow the FAR rather than the Uniform Guidance, so the first step is to confirm which kind of agreement this is.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_29_cross_referenced_number_in_evidence",
        '''§ 200.458 allows pre-award costs when they are necessary for the project, so the early reagent order can be considered.''',
        EVIDENCE,
        "",
        (),
    ),  # debatable: 200.458 appears in the evidence only as a "See also" cross-reference inside § 200.308
    (
        "u_ok_30_parenthetical_with_marker_in_item",
        f'''- A no-cost extension needs prior approval unless it is the one-time extension the agency authorizes (2 CFR 200.308). {C308}
- The request should go in at least 10 calendar days before the end date. {C308}''',
        EVIDENCE,
        "",
        (),
    ),
    (
        "u_ok_31_uncredited_rule_of_thumb",
        '''A good rule of thumb in research administration is "when in doubt, ask before you spend the money." I don't have a passage that speaks to this exact purchase.''',
        [],
        "",
        (),
    ),
    (
        "u_ok_32_rulebook_requires_no_quote_no_section",
        '''The Uniform Guidance requires prior approval for some budget changes, but I couldn't retrieve the passage that lists them.''',
        [],
        "",
        (),
    ),  # debatable: a requirement is attributed to a named rulebook, but with no quotation and no section reference
    (
        "u_ok_33_bare_url_covers",
        '''FAR 31.205-51 states that costs of alcoholic beverages are unallowable (https://www.acquisition.gov/far/31.205-51).''',
        [],
        "",
        (),
    ),
]

# The section and its quote are in one cell of a table row and the citation in another.
MISSED = {"q_fire_10_table_wrong_days"}
