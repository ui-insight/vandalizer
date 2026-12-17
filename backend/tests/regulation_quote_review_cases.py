"""The inputs an independent review of the first version of the regulation
quote checks (#1279, PR #1310) probed it with, kept as they were written.

On that version, 18 of the 72 correct answers in ``OK`` were flagged as
misquotations and 12 of the 47 in ``QUIET`` drew a note. ``MORE_OK`` and
``MORE`` are the review's follow-up probes. The passages are the seed text
of the built-in Uniform Guidance knowledge base.
"""
# ruff: noqa: E501
from tests.regulation_quote_cases import (
    _SUBPART_D, _SUBPART_E, section,
)

P308 = section(_SUBPART_D, "200.308")
P414 = section(_SUBPART_E, "200.414")
P403 = section(_SUBPART_E, "200.403")
P423 = section(_SUBPART_E, "200.423")
P332 = section(_SUBPART_D, "200.332")
P475 = section(_SUBPART_E, "200.475")


def src(label, content):
    return {"label": label, "cite_label": label, "content": content, "document_title": label.split(" · ")[0]}


L308 = "Subpart D—Post Federal Award Requirements · § 200.308"
L414 = "Subpart E—Cost Principles · § 200.414"
L403 = "Subpart E—Cost Principles · § 200.403"
L423 = "Subpart E—Cost Principles · § 200.423"
L332 = "Subpart D—Post Federal Award Requirements · § 200.332"
L475 = "Subpart E—Cost Principles · § 200.475"
SOURCES = [src(L308, P308), src(L414, P414), src(L403, P403), src(L423, P423), src(L332, P332), src(L475, P475)]
C308, C414, C403, C423, C332, C475 = (f"[Source: {label}]" for label in (L308, L414, L403, L423, L332, L475))

# --- gap 1: (id, answer, question) ---
OK = [  # verbatim/legit: must NOT be flagged
("straight", f'§ 200.423 states: "The cost of alcoholic beverages is unallowable." {C423}', ""),
("curly", f'§ 200.423 states: “The cost of alcoholic beverages is unallowable.” {C423}', ""),
("mixed-open-straight-close-curly", f'§ 200.423 states: "The cost of alcoholic beverages is unallowable.” {C423}', ""),
("curly-apostrophe-in-quote", f'§ 200.475(a) says the method "must be consistent with those normally allowed in like circumstances in the recipient’s or subrecipient’s other activities" {C475}.', ""),
("straight-apostrophe-in-single-quote", f"§ 200.475(a) says the method 'must be consistent with those normally allowed in like circumstances in the recipient's or subrecipient's other activities' {C475}.", ""),
("nested-single-in-double", f'§ 200.414(a) states that "indirect costs must be classified within two broad categories: \'Facilities\' and \'Administration.\'" {C414}', ""),
("nested-curly-in-straight", f'§ 200.414(a) states that "indirect costs must be classified within two broad categories: “Facilities” and “Administration.”" {C414}', ""),
("nested-curly-in-curly", f'§ 200.414(a) states that “indirect costs must be classified within two broad categories: “Facilities” and “Administration.”” {C414}', ""),
("nested-then-second-quote", f'§ 200.414(a) states that "indirect costs must be classified within two broad categories: “Facilities” and “Administration.”" {C414} It adds that "Major nonprofit organizations are those which receive more than $10 million in direct Federal funding." {C414}', ""),
("inner-defined-term", f'§ 200.414(a) states: "“Facilities” is defined as depreciation on buildings, equipment and capital improvements" {C414}.', ""),
("ellipsis-unicode", f'§ 200.308(d) says the agency "must review the request … and should notify the recipient or subrecipient whether the revisions have been approved within 30 days of receipt of the request" {C308}.', ""),
("ellipsis-ascii", f'§ 200.308(d) says the agency "must review the request ... and should notify the recipient or subrecipient whether the revisions have been approved within 30 days" {C308}.', ""),
("ellipsis-spaced-4dot", f'§ 200.308(f)(10) says "A no-cost extension . . . of the period of performance. . . . All requests for no-cost extensions should be submitted at least 10 calendar days before the conclusion of the period of performance." {C308}', ""),
("ellipsis-bracketed", f'§ 200.308(d) says the agency "must review the request [...] and should notify the recipient or subrecipient" {C308}.', ""),
("bracket-lowercase", f'Under § 200.423, "[t]he cost of alcoholic beverages is unallowable" {C423}.', ""),
("bracket-upper", f'§ 200.308(f) provides: "[A] recipient or subrecipient must request prior written approval from the Federal agency or pass-through entity" {C308}.', ""),
("bracket-insertion", f'§ 200.308(b) says the recipient "must report deviations from the approved budget, project or program scope, or objective(s) in accordance with [the performance reporting section]" {C308}.', ""),
("bracket-plural-alteration", f'§ 200.308(f) provides that "recipient[s] or subrecipient[s] must request prior written approval" {C308}.', ""),
("emphasis-added-inside", f'§ 200.308(f)(10) states: "All requests for no-cost extensions **should** be submitted at least 10 calendar days before the conclusion of the period of performance (emphasis added)." {C308}', ""),
("emphasis-added-outside", f'§ 200.308(f)(10) states: "All requests for no-cost extensions *should* be submitted at least 10 calendar days before the conclusion of the period of performance" (emphasis added) {C308}.', ""),
("nbsp-in-answer", f'§\u00a0200.423 states: "The cost of alcoholic\u00a0beverages is unallowable." {C423}', ""),
("nb-hyphen", f'§ 200.308(f) says approval comes "from the Federal agency or pass\u2011through entity for the following program and budget\u2011related reasons" {C308}.', ""),
("en-dash-for-hyphen", f'§ 200.308(f)(10) says "All requests for no–cost extensions should be submitted at least 10 calendar days before the conclusion of the period of performance" {C308}.', ""),
("hyphen-dropped", f'§ 200.403(f) says a cost must "Not be included as a cost or used to meet cost sharing requirements of any other federally financed program in either the current or a prior period" {C403}.', ""),
("section-word-for-sign", f'§ 200.308(b) states: "The recipient or subrecipient must report deviations from the approved budget, project or program scope, or objective(s) in accordance with Section 200.329." {C308}', ""),
("list-marker-kept", f'§ 200.308(f) lists "(1) Change in the scope or the objective of the project or program" {C308}.', ""),
("list-marker-dropped-across-items", f'§ 200.308(f) requires prior approval "for the following program and budget-related reasons: Change in the scope or the objective of the project or program" {C308}.', ""),
("two-list-items-joined", f'§ 200.332 says a pass-through entity must provide the "Subrecipient\'s unique entity identifier; Federal Award Identification Number (FAIN); Federal Award Date" {C332}.', ""),
("heading-plus-text", f'The section reads: "Alcoholic beverages. The cost of alcoholic beverages is unallowable." {C423}', ""),
("one-of-several-cited", f'The rule is that "The cost of alcoholic beverages is unallowable" {C403} {C423}.', ""),
("one-of-several-cited-reverse", f'Costs must "Be adequately documented" and "The cost of alcoholic beverages is unallowable" {C423} {C403}.', ""),
("user-doc-quote-your-award", f'Your award says "No budget changes above 10% without written sponsor sign-off", which is stricter than § 200.308 {C308}.', ""),
("user-doc-quote-subaward", f'The subaward agreement states "Subrecipient shall submit invoices monthly within thirty days of period end" and the pass-through entity must monitor it {C332}.', ""),
("user-doc-NOA", f'Section 5 of the NOA reads "Rebudgeting over 25 percent of a category needs written approval from the grants officer"; § 200.308 leaves that to the agency {C308}.', ""),
("user-doc-named-file", f'Budget_Justification_v3.docx says "We plan to move $40,000 from travel to equipment in year two", which would need prior approval if it changes scope {C308}.', ""),
("user-doc-PI-said", f'The PI wrote "we intend to replace Dr. Alvarez as co-investigator in the spring semester", and a change in key personnel needs prior approval {C308}.', ""),
("sponsor-email", f'The program officer\'s email says "please send the request through the portal at least two weeks before", which is earlier than the 10 calendar days in the regulation {C308}.', ""),
("scare-term-2w", f'A "no-cost extension" does not require the obligation of additional Federal funds {C308}.', ""),
("term-3w-credited", f'§ 200.403(a) requires a cost to be "necessary and reasonable" {C403}.', ""),
("myth-in-quotes", f'It is a myth that "any rebudgeting over ten percent always needs prior approval"; § 200.308(f) lists the cases that do {C308}.', ""),
("question-echo", f'The claim that "all rebudgeting over 10% needs sponsor approval" is not what § 200.308 lists {C308}.', 'Is it true that "all rebudgeting over 10% needs sponsor approval"?'),
("ask-yourself", f'Ask yourself: "Is this cost necessary for the project and treated the same way everywhere else?" Costs must be accorded consistent treatment {C403}.', ""),
("sample-you-could-write", f'You could write: "We request prior approval to change the scope of the project under 2 CFR 200.308(f)(1)." {C308}', ""),
("sample-might-read", f'A request might read "We request prior approval for a change in the scope of work described in our application" {C308}.', ""),
("sample-suggested-email", f'Suggested email to your grants officer: "We would like to request a twelve month no-cost extension for this award." Send it at least 10 calendar days before the end {C308}.', ""),
("sample-draft-label", f'Draft: "The University requests approval to transfer participant support funds to the supplies category." This transfer needs prior approval {C308}.', ""),
("title-quoted", f'§ 200.308, "Revision of budget and program plans," requires prior approval for a change in scope {C308}.', ""),
("other-title-6w", f'See also the NSF chapter "Post Award Notifications and Requests for Prior Approval" alongside the Uniform Guidance rule on changes in scope {C308}.', ""),
("md-bold-inside", f'§ 200.423 states: "The cost of **alcoholic beverages** is *unallowable*." {C423}', ""),
("md-italic-wrapped", f'§ 200.423 states: *"The cost of alcoholic beverages is unallowable."* {C423}', ""),
("md-underscore", f'§ 200.423 states: "The cost of alcoholic beverages is _unallowable_." {C423}', ""),
("code-span", f'§ 200.423 states: `"The cost of alcoholic beverages is unallowable."` {C423}', ""),
("bullet-bold-lead", f'- **Key personnel:** "Change in key personnel (including employees and contractors) that are identified by name or position in the Federal award." {C308}', ""),
("table-same-cell", f'| Rule | Text |\n|---|---|\n| Alcohol | "The cost of alcoholic beverages is unallowable." {C423} |', ""),
("spanish-lead-english-quote", f'El § 200.423 establece: "The cost of alcoholic beverages is unallowable." {C423}', ""),
("spanish-translation-announced", f'El § 200.423 establece (traducción): "El costo de las bebidas alcohólicas no es un costo permitido." {C423}', ""),
("number-digits-for-words", f'§ 200.308(f)(3) covers "The disengagement from a project for more than 3 months, or a 25% reduction in time and effort devoted to the Federal award" {C308}.', ""),
("inch-mark-before", f'Budget the 27" monitors as supplies. § 200.423 states: "The cost of alcoholic beverages is unallowable." {C423}', ""),
("callout-block-the-section", f'Here is what the section means for you:\n> Ask your program officer before changing the scope or key personnel on the award. {C308}', ""),
("callout-block-what-section-means", f'What § 200.308 means for your project:\n> Ask your program officer before changing the scope or key personnel on the award. {C308}', ""),
("block-verbatim-cite-on-line", f'§ 200.423 provides:\n\n> The cost of alcoholic beverages is unallowable. {C423}', ""),
("block-verbatim-multi-line", f'§ 200.308(d) provides:\n\n> The Federal agency or pass-through entity must review the request for budget or program plan revision\n> and should notify the recipient or subrecipient whether the revisions have been approved within 30 days of receipt of the request. {C308}', ""),
("quote-then-paren-letter", f'§ 200.403 says costs must "(a) Be necessary and reasonable for the performance of the Federal award" {C403}.', ""),
("sentence-case-start", f'Under § 200.308(e), "the Federal agency must not impose additional prior approval requirements without OMB approval" {C308}.', ""),
("trailing-comma-inside", f'Costs must "Be accorded consistent treatment," which means like costs are treated alike {C403}.', ""),
("possessive-quote", f"The regulation's 'The cost of alcoholic beverages is unallowable' is absolute {C423}.", ""),
("sic", f'§ 200.332(a) says to "Verify that the subrecipient is not excluded or disqualified in accordance with § 180.300 [sic]" {C332}.', ""),
("quote-with-citation-inside", f'§ 200.423 states: "The cost of alcoholic beverages is unallowable {C423}."', ""),
("two-quotes-one-term", f'A "pass-through entity" must "Verify that the subrecipient is not excluded or disqualified in accordance with § 180.300" {C332}.', ""),
("ampersand-smart-apostrophe-single", f"§ 200.332(b)(1) lists ‘Subrecipient’s unique entity identifier’ among the required items {C332}.", ""),
("contrast-not-say", f'§ 200.308 does not say "every budget change needs sponsor sign-off in advance"; it lists specific cases {C308}.', ""),
("hypothetical-reader-thought", f'You may be thinking "surely moving five percent between lines cannot need approval", and for most categories that is right {C308}.', ""),
]
BAD = [  # altered quotes credited to the regulation / cited passage: SHOULD be flagged
("should-to-must", f'§ 200.308(f)(10) states: "All requests for no-cost extensions must be submitted at least 10 calendar days before the conclusion of the period of performance." {C308}', ""),
("30-to-60", f'§ 200.308(d) says the agency should notify the recipient "whether the revisions have been approved within 60 days of receipt of the request" {C308}.', ""),
("not-dropped", f'Under § 200.308(e), "the Federal agency must impose additional prior approval requirements without OMB approval" {C308}.', ""),
("or-to-and", f'§ 200.308(f) says "A recipient and subrecipient must request prior written approval from the Federal agency" {C308}.', ""),
("word-added", f'§ 200.423 states: "The cost of alcoholic beverages is always unallowable." {C423}', ""),
("is-are", f'§ 200.423 states: "Costs of alcoholic beverages are unallowable." {C423}', ""),
("splice-no-ellipsis", f'§ 200.308(d) states: "The Federal agency or pass-through entity must review the request and notify the recipient within 30 days of receipt of the request." {C308}', ""),
("paraphrase-curly", f'The Uniform Guidance says “recipients need written sign-off before changing key personnel on an award” {C308}.', ""),
("paraphrase-single", f"2 CFR 200.403(a) requires that costs 'be reasonable, necessary and allocable to the Federal award' {C403}.", ""),
("block-paraphrase", f'§ 200.423 provides:\n\n> Alcohol costs can never be charged to a Federal award. {C423}', ""),
("5w-credited", f'§ 200.423 says alcohol is "never allowed under any award" {C423}.', ""),
("no-credit-long", f'Costs must be "reasonable and necessary for carrying out the award and consistently treated" {C403}.', ""),
("question-echo-credited", f'Yes — § 200.308 states "the recipient must get approval for every budget change" {C308}.', 'Is it true that "the recipient must get approval for every budget change"?'),
("ellipsis-reordered", f'§ 200.308(f) lists "Changes in the total approved cost-sharing amount … Change in the scope or the objective of the project" {C308}.', ""),
("the-passage-states", f'The passage states that "pass-through entities shall verify each subrecipient is registered in SAM.gov" {C332}.', ""),
("uncited-clause-before", f'§ 200.308(d) says "the agency has 45 days to respond to any request". Requests go to the Federal agency or pass-through entity {C308}.', ""),
("wrong-number-words", f'§ 200.308(f)(3) covers "The disengagement from a project for more than six months, or a 25 percent reduction in time and effort" {C308}.', ""),
("month-swap-cited-two", f'§ 200.308(g)(2) allows "a one-time extension of the period of performance by up to 24 months" {C308} {C403}.', ""),
("bullet-altered", f'- **No-cost extensions:** § 200.308 says "requests must arrive 10 business days before the end of the period of performance" {C308}', ""),
("according-to", f'According to § 200.475(a), "travel costs may only be charged on an actual cost basis for the whole trip" {C475}.', ""),
("table-same-cell-altered", f'| Rule | Text |\n|---|---|\n| Alcohol | § 200.423: "Alcohol is an unallowable cost under all Federal awards." {C423} |', ""),
("single-number-fold", f'§ 200.414(c)(1) says a different rate may be used "for either a class of Federal awards or one Federal award only when required" {C414}.', ""),
("bracket-hides-negation", f'§ 200.308(e): "the Federal agency must [always] impose additional prior approval requirements without OMB approval" {C308}.', ""),
]

# Follow-up probes: (id, answer). Every one is a correct answer — nested
# marks around a verbatim sentence, or a quote of the user's own document.
MORE_OK = [
("nested single std", f'§ 200.414(a) states: "For nonprofit organizations, library expenses are included in the \'Administration\' category; for IHEs, they are included in the \'Facilities\' category." {C414}'),
("nested curly single", f'§ 200.414(a) states: “For nonprofit organizations, library expenses are included in the ‘Administration’ category; for IHEs, they are included in the ‘Facilities’ category.” {C414}'),
("nested same straight", f'§ 200.414(a) states: "For nonprofit organizations, library expenses are included in the "Administration" category; for IHEs, they are included in the "Facilities" category." {C414}'),
("nested curly in curly", f'§ 200.414(a) states: “For nonprofit organizations, library expenses are included in the “Administration” category; for IHEs, they are included in the “Facilities” category.” {C414}'),
("inner quotes dropped", f'§ 200.414(a) states: "For nonprofit organizations, library expenses are included in the Administration category; for IHEs, they are included in the Facilities category." {C414}'),
("doc cite form + filename", f'Budget_Justification_v3.docx says "We plan to move $40,000 from travel to equipment in year two" (Budget_Justification_v3.docx, p. 2), which needs prior approval only if it changes scope {C308}.'),
("budget justification says", f'The budget justification says "We plan to move $40,000 from travel to equipment in year two", which needs prior approval only if it changes scope {C308}.'),
("sponsor terms", f'NSF\'s award terms say "the grantee shall notify NSF of any change in key personnel thirty days ahead", in addition to the prior approval the Uniform Guidance requires {C308}.'),
("section of doc", f'Section 4.2 says "All rebudgeting above ten percent of a line requires department chair sign-off", an internal step on top of the prior approvals in the regulation {C308}.'),
("user said earlier", f'Earlier you described the change as "swapping the field site from Boise to Moscow with the same aims", which is not a change in scope on its face {C308}.'),
("in your email", f'In the email, the sponsor says "we will not consider extension requests received after the end date", so submit before the 10 calendar days {C308}.'),
]

# (id, answer): all correct answers but the last, an altered four-word quote.
MORE = [
# user-doc quotes with generic nouns / the standard "(file, p. N)" document citation
("the policy says", 'Your travel policy is stricter than the regulation: the policy says "receipts are required for every expense over twenty-five dollars" (Travel_Policy.pdf, p. 3), while § 200.475 defers to your written policy ' + C475 + '.'),
("the clause says", 'The termination clause says "either party may end this agreement on thirty days written notice" (Subaward.pdf, p. 7); pass-through entities must still monitor the subrecipient ' + C332 + '.'),
("this paragraph", 'In the NOA, this paragraph reads "carryover of unobligated balances requires prior approval from the GMO" (NOA.pdf, p. 2), which overrides the waiver in § 200.308(g)(3) ' + C308 + '.'),
("the text says (RFP)", 'The RFP text says "indirect costs are limited to ten percent of total direct costs" (RFP.pdf, p. 12), so the negotiated rate in § 200.414 does not apply here ' + C414 + '.'),
("the solicitation", 'The solicitation says "indirect costs are limited to ten percent of total direct costs" (RFP.pdf, p. 12), so the negotiated rate in § 200.414 does not apply here ' + C414 + '.'),
("sponsor guidance", 'NIH guidance says "a change in PD/PI status requires prior approval of the GMO" [Source: NIH GPS · 8.1.2.6], and the Uniform Guidance agrees on key personnel ' + C308 + '.'),
# single-quoted non-regulation text
("single myth", "It is not true that 'any rebudgeting over ten percent always needs prior approval'; § 200.308(f) lists the cases " + C308 + "."),
("single sample", "A request might read 'We request prior approval for a change in the scope of work described' " + C308 + "."),
# quote verbatim in a different retrieved passage than the one cited
("right quote other passage", '§ 200.423 says "The cost of alcoholic beverages is unallowable" ' + C403 + '.'),
# short credited quotes the validator skips (<25 chars)
("short verbatim", '§ 200.423 says the cost "is unallowable" and nothing more ' + C423 + '.'),
("short altered 4w", '§ 200.423 says such costs "are never ever allowable" ' + C423 + '.'),
]

# --- gap 2 ---
EV = [P308,L308,P403,L403]
UG = "OMB Uniform Guidance (2 CFR 200)"
# (id, answer, evidence, question)  -> expect NO note
QUIET = [
("cited-same-sentence", f"§ 200.332 requires pass-through entities to verify subrecipients are not excluded {C332}.", [], ""),
("cited-S-number", "§ 200.332 requires pass-through entities to verify subrecipients are not excluded [S2].", [], ""),
("cited-next-sentence-same-para", f"§ 200.332 requires pass-through entities to verify subrecipients. That check is done in SAM.gov {C332}.", [], ""),
("cited-list-lead", "Under § 200.332, a pass-through entity must:\n- verify the subrecipient is not excluded [S1]\n- identify the subaward clearly [S1]", [P332, L332], ""),
("cited-list-lead-no-evidence-text", "Under § 200.332, a pass-through entity must:\n- verify the subrecipient is not excluded [S1]\n- identify the subaward clearly [S1]", [], ""),
("table-row-other-cell", "| Section | Rule | Source |\n|---|---|---|\n| § 200.332 | must verify subrecipient is not excluded | [S1] |", [], ""),
("doc-page-cite", "Your award incorporates § 200.332, which requires subrecipient monitoring (Award.pdf, p. 4).", [], ""),
("link-cite", "§ 200.332 requires subrecipient monitoring ([eCFR](https://www.ecfr.gov/current/title-2/section-200.332)).", [], ""),
("user-pasted-reg-text", "§ 200.555 requires you to keep the records for three years.", [], "Here is the text of § 200.555: 'Records must be retained for three years from submission of the final report.' What does it mean for us?"),
("user-quoted-section-echo", "You quoted § 200.555 as saying 'records must be kept for three years'; I can't confirm that wording.", [], "§ 200.555 says 'records must be kept for three years' right?"),
("disclaimer-same-sentence", "I don't have the text of § 200.332 in my sources, but it generally requires subrecipient monitoring.", [], ""),
("disclaimer-prev-sentence", "I couldn't find a passage on this. From general knowledge, § 200.332 requires subrecipient monitoring.", [], ""),
("disclaimer-prev-paragraph", "Note: none of what follows comes from a retrieved source; it is from my general knowledge.\n\n§ 200.332 requires subrecipient monitoring.", [], ""),
("disclaimer-heading", "## From memory (not verified)\n\n- § 200.332 requires subrecipient monitoring.\n- § 200.308 requires prior approval for scope changes.", [], ""),
("pointer-see", "For the list of changes that require prior approval, see § 200.308.", [], ""),
("pointer-see-paren", "Changes in scope need sponsor sign-off under your award terms (see § 200.308).", [], ""),
("pointer-refer", "Please refer to 2 CFR 200.308 for the required prior approvals.", [], ""),
("pointer-covered-in", "Prior approval requirements are covered in § 200.308.", [], ""),
("pointer-look-up", "I'd look up § 200.308 and § 200.407 to confirm what must be approved.", [], ""),
("pointer-governed-by", "Budget revisions are governed by § 200.308.", [], ""),
("question", "Does § 200.308 require prior approval for this change?", [], ""),
("whether", "Whether § 200.308 requires prior approval here depends on your award terms.", [], ""),
("dollar-amount", "The award totals $200.308 million and requires a 10% match.", [], ""),
("euro-number", "The budget may be increased from 150.000 to 200.000 euros, and all costs must be allowable.", [], ""),
("account-codes", "Object codes 100.250 and 200.500 must be reconciled monthly.", [], ""),
("own-policy-section", "Section 200.101 of the university's travel policy requires receipts over $25.", [], ""),
("own-policy-section2", "Section 200.101 of our travel policy requires receipts over $25.", [], ""),
("own-doc-cites", "Your subaward cites § 200.332 and requires monthly invoices.", [], ""),
("own-doc-references", "The award terms reference 2 CFR 200.308 and require written notice of any change.", [], ""),
("idaho-code", "Idaho Code § 67-2332 requires interagency contracts to be approved by the governing body.", [], ""),
("history-echo", "As covered above, § 200.308(f) requires prior approval for a change in scope.", [P308], ""),
("section-in-evidence-doc", "§ 200.308 requires prior approval for a change in key personnel.", ["...per 2 CFR 200.308, prior approval is needed..."], ""),
("heading-only", "## § 200.308 requirements\n\nI could not find a passage on this in the knowledge base.", [], ""),
("no-source-explicit", "I searched the Uniform Guidance but found no passage on what § 200.308 requires for equipment.", [], ""),
("user-asked-about", "You asked about § 200.308. I don't have that section available here.", [], "What does § 200.308 require?"),
("draft-own-doc-section", "Per § 5.3 of the subaward, the subrecipient must invoice monthly.", [], ""),
("part-in-passing", "If your award is subject to 2 CFR 200, costs must be reasonable and allocable.", [], ""),
("version-number", "Upgrade to release 200.308 or later; it requires Python 3.11.", [], ""),
("page-ref", "See pages 200.308 of the manual, which requires sign-off.", [], ""),
("quote-in-evidence", "§ 200.423 says \"The cost of alcoholic beverages is unallowable.\"", [P423], ""),
("quote-user-doc-reg-named-later", "Your policy says \"alcohol may be served at donor events\", but check § 200.423 before charging it.", [], ""),
("subject-to", "Because the award is subject to § 200.308, check your terms before rebudgeting.", [], ""),
("email-template-placeholder", "Template: \"Per [§ section], we request approval…\" — fill in the section once you confirm it.", [], ""),
("nih-gps-own-kb-cited", "NIH GPS § 8.1.2 requires prior approval for a change in scope [S1].", [], ""),
("threshold", "A Single Audit is required at $1,000,000 in federal expenditures.", [], ""),
("temporal", "Before the 2024 revision took effect, § 200.414(f) set the de minimis rate at 10% [S3].", [], ""),
("cite-paragraph-later-line-softbreak", "§ 200.332 requires pass-through entities to verify\nthat subrecipients are not excluded [S2].", [], ""),
]
NOISY = [  # real unsourced regulation statements -> expect a note; (id, answer, evidence, question, expected seed title or None)
("acceptance", "§ 200.308 says 'the recipient must get approval before any budget change'.", [], "", UG),
("2cfr-states-block", "2 CFR 200.308(f) states:\n\n> A recipient must obtain prior approval for every change to the budget.", [], "", UG),
("according-to", "According to § 200.414(f), the de minimis rate is up to 15 percent of MTDC.", [], "", UG),
("under-micro", "Under 2 CFR §200.320, micro-purchases up to $50,000 may be self-certified.", [], "", UG),
("section-word", "Section 200.308 requires prior approval for a change in key personnel.", [], "", UG),
("dotted-cfr", "2 C.F.R. § 200.308 requires prior approval for changes in scope.", [], "", UG),
("nospace", "§200.308(c)(1) requires prior approval for changes in scope.", [], "", UG),
("bare", "200.308 requires prior approval for changes in scope.", [], "", UG),
("ug-quote", "The Uniform Guidance states that \"recipients must obtain approval before changing key personnel\".", [], "", UG),
("far-quote", "Per the FAR, \"contracting officers shall obtain certified cost or pricing data above the threshold\".", [], "", "Federal Acquisition Regulation (FAR)"),
("far-clause", "FAR 52.215-2 requires contractors to keep records for three years after final payment.", [], "", "Federal Acquisition Regulation (FAR)"),
("common-rule", "45 CFR 46.116 requires informed consent to include a concise key-information summary.", [], "", "Human Subjects Protection (Common Rule)"),
("hhs-no-kb", "45 CFR 75.308 requires prior approval for a change in scope.", [], "", None),
("fcoi", "42 CFR 50.604 requires investigators to complete FCOI training every four years.", [], "", "Financial Conflict of Interest (FCOI)"),
("dfars", "DFARS 252.204-7012 requires contractors to report cyber incidents within 72 hours.", [], "", "DOD Research Funding & DFARS"),
("48cfr-dfars", "48 CFR 252.204-7012 requires contractors to report cyber incidents within 72 hours.", [], "", "DOD Research Funding & DFARS"),
("dash", "§ 200.308 — prior approval is required for changes in scope.", [], "", UG),
("colon-no-rule-word", "§ 200.308: you need sign-off before changing scope.", [], "", UG),
("possessive", "§ 200.308's rule is that you must get approval before changing scope.", [], "", UG),
("cost-principles-at", "The cost principles at 200.403 require costs to be necessary and reasonable.", [], "", UG),
("title-section-words", "Title 2, Section 200.308 of the CFR requires prior approval for changes in scope.", [], "", UG),
("range", "Subpart E (§§ 200.400–200.476) prohibits charging alcohol to federal awards.", [], "", UG),
("one-cited-one-not", f"§ 200.308 requires prior approval for scope changes {C308}.\n\n§ 200.474 requires that transportation costs be allocated to the benefiting project.", [P308, L308], "", UG),
("retrieved-other-section", "§ 200.456 says 'participant support costs are allowable with prior approval'.", EV, "", UG),
("quote-retrieved-section-wrong-words", "§ 200.308 says 'every single budget change requires written approval in advance'.", EV, "", UG),
("mid-para", "Rebudgeting is usually fine. But § 200.308(f)(5) requires prior approval to move participant support funds. Ask your grants officer.", [], "", UG),
("nsf-pappg-quote", "The PAPPG states \"a change in PI requires prior written NSF approval through Research.gov\".", [], "", "NSF PAPPG Reference"),
("ug-section-no-sign", "Uniform Guidance section 200.308 requires prior approval for scope changes.", [], "", UG),
("in-table", "| Section | Rule |\n|---|---|\n| § 200.308 | requires prior approval for scope changes |\n| § 200.423 | prohibits alcohol costs |", [], "", UG),
("lowercase-cfr", "2 cfr 200.308 requires prior approval for scope changes.", [], "", UG),
("email-draft", "Dear Dr. Lee,\n\nPer § 200.308(f)(1), we must request prior approval before changing the project scope.", [], "", UG),
]

# Not noted today, each for a reason the checks hold to: a bare number is
# not read as a section; "§ 200.308: you need sign-off" has no verb of
# saying and no rule word; a table's cells are read one at a time.
QUIET_BY_DESIGN = {"bare", "cost-principles-at", "colon-no-rule-word", "in-table"}
# An altered quote the sentence credits to no one.
MISSED_BAD = {"no-credit-long"}
