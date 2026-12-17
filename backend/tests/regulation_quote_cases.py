"""Adversarial answers for the regulation quote checks (#1279).

Two tables, one per gap. Each row says what the check should do; a row in
``KNOWN_WRONG_*`` is one it gets wrong today, kept so the miss stays
counted and a later change that fixes it is noticed.
"""

import pathlib

# The passages are the text chat's built-in Uniform Guidance knowledge base
# is seeded from, so a quote that is "word for word" here is word for word
# in production.
_CONTENT = pathlib.Path(__file__).parent.parent / "seeds" / "knowledge_bases" / "content"
_SUBPART_D = (_CONTENT / "ecfr-title2-part200-subpart-d.txt").read_text()
_SUBPART_E = (_CONTENT / "ecfr-title2-part200-subpart-e.txt").read_text()


def section(text: str, number: str) -> str:
    start = text.index(f"\n§ {number} ")
    return text[start + 1:text.index("\n§ 200.", start + 5)].strip()


L308 = "Subpart D—Post Federal Award Requirements · § 200.308 · part 4"
L308B = "Subpart D—Post Federal Award Requirements · § 200.308 · part 5"
L403 = "Subpart E—Cost Principles · § 200.403"
L423 = "Subpart E—Cost Principles · § 200.423"
L414 = "Subpart E—Cost Principles · § 200.414"
L332 = "Subpart D—Post Federal Award Requirements · § 200.332"
L475 = "Subpart E—Cost Principles · § 200.475"

S308 = section(_SUBPART_D, "200.308")
# Two consecutive cuts of § 200.308, as retrieval makes them: the first
# stops in the middle of (f)(4).
_CUT = S308.index(" as applicable.\n(5)")
P308, P308B = S308[:_CUT], S308[_CUT:].lstrip()
P403 = section(_SUBPART_E, "200.403")
P423 = section(_SUBPART_E, "200.423")
P414 = section(_SUBPART_E, "200.414")
P332 = section(_SUBPART_D, "200.332")
P475 = section(_SUBPART_E, "200.475")


def _source(label, content):
    return {"label": label, "cite_label": label, "content": content, "document_title": label.split(" · ")[0]}


SOURCES = [_source(L308, P308), _source(L308B, P308B), _source(L403, P403), _source(L423, P423),
           _source(L414, P414), _source(L332, P332), _source(L475, P475)]
C308, C308B, C403, C423, C414, C332, C475 = (f"[Source: {label}]" for label in (L308, L308B, L403, L423, L414, L332, L475))

# ---------------------------------------------------------------------------
# Gap 1: (id, answer, question, flagged) — flagged: some cited claim of the
# answer must come back unverified with reason quote_not_verbatim.
# ---------------------------------------------------------------------------
QUOTE_CASES = [
    # --- altered quotes: must be flagged ---
    ("paraphrase-after-states",
     f'§ 200.308 states: "A recipient must obtain written approval from the agency before changing the scope." {C308}',
     "", True),
    ("one-word-swapped",
     f'2 CFR 200.308(f) says "A recipient or subrecipient must obtain prior written approval from the Federal '
     f'agency or pass-through entity" {C308}.', "", True),
    ("should-to-must",
     f'The regulation reads: "All requests for no-cost extensions must be submitted at least 10 calendar days '
     f'before the conclusion of the period of performance." {C308B}', "", True),
    ("curly-marks-altered",
     f"Under § 200.423, “the cost of beer, wine and other alcoholic beverages is unallowable” {C423}.", "", True),
    ("single-marks-altered",
     f"§ 200.423 says 'alcoholic beverage costs are never allowable on Federal awards' {C423}.", "", True),
    ("no-attribution-long-altered",
     f'Costs must be "reasonable and necessary for carrying out the Federal award and allocable to it" {C403}.',
     "", True),
    ("ellipsis-pieces-out-of-order",
     f'§ 200.308 states: "Change in a key person … Change in the scope or the objective of the project" {C308}.',
     "", True),
    ("bracket-insertion-and-altered-rest",
     f'§ 200.308(f) provides that "[the recipient] must ask for prior written approval from the Federal agency" '
     f"{C308}.", "", True),
    ("two-sentence-quote-second-altered",
     f"§ 200.308 states: “All requests for no-cost extensions should be submitted at least 10 calendar days before "
     f"the conclusion of the period of performance. The Federal agency must approve them unless a statute "
     f"prohibits it.” {C308B}", "", True),
    ("blockquote-altered",
     f"§ 200.423 states:\n\n> Alcoholic beverages may never be charged to a Federal award. {C423}\n", "", True),
    ("quote-in-table-row",
     f'| Rule | Text |\n|---|---|\n| § 200.423 | "Alcohol costs are unallowable in all cases" {C423} |', "", True),
    # The words are a passage's the turn read, cited to the wrong one: not a misquotation.
    ("quote-from-other-passage",
     f'§ 200.423 states: "Be necessary and reasonable for the performance of the Federal award" {C423}.', "", False),
    ("credited-after-the-quote",
     f'"Alcoholic beverage costs are strictly unallowable" (§ 200.423) {C423}.', "", True),
    ("splice-without-ellipsis",
     f'The passage states: "Change in a key person specified in the Federal award" {C308}.', "", True),
    ("short-attributed-4-words",
     f'§ 200.423 says alcohol costs "are always strictly unallowable" {C423}.', "", True),
    ("short-altered-3-words",
     f'§ 200.423 says such costs "are strictly unallowable" {C423}.', "", True),
    ("quote-in-bold",
     f'**§ 200.308(f)(2):** "**Change of a key person named in the application**" {C308}', "", True),
    ("blockquote-citation-on-lead-line",
     f"§ 200.423 states {C423}:\n\n> Alcoholic beverages may never be charged to a Federal award.\n", "", True),
    ("no-attribution-5-words-altered",
     f'Such costs "are in every case unallowable" {C423}.', "", True),

    ("quote-in-an-earlier-clause",
     f'§ 200.423 says "alcohol costs are never allowable on any award"; beer for the party cannot be charged '
     f"{C423}.", "", True),
    ("quote-in-an-earlier-sentence",
     f'§ 200.308 states: "Any change of personnel requires approval in writing." So ask before you replace the '
     f"PI {C308}.", "", True),

    # --- faithful quotes and things that are not quotes of the passage: must not be flagged ---
    ("verbatim", f'§ 200.423 states: "The cost of alcoholic beverages is unallowable." {C423}', "", False),
    ("verbatim-case-and-spacing",
     f'§ 200.308(f)(2) lists "change in key personnel  (including employees and contractors) that are identified by name or position in the federal award" {C308}.',
     "", False),
    ("verbatim-curly", f"§ 200.423: “The cost of alcoholic beverages is unallowable.” {C423}", "", False),
    ("verbatim-single-marks", f"§ 200.423 says 'The cost of alcoholic beverages is unallowable' {C423}.", "", False),
    ("verbatim-comma-inside-marks",
     f'A recipient "must request prior written approval," and that covers a change in scope {C308}.', "", False),
    ("ellipsis-in-order",
     f'§ 200.308 states: "A recipient or subrecipient must request prior written approval … for the following '
     f'program and budget-related reasons" {C308}.', "", False),
    ("three-dot-ellipsis",
     f'§ 200.308 states: "must request prior written approval ... Change in key personnel (including employees and '
     f'contractors)" {C308}.', "", False),
    ("edge-ellipses",
     f'§ 200.403 says costs must "… be necessary and reasonable for the performance of the Federal award …" '
     f"{C403}.", "", False),
    ("bracket-insertion",
     f'§ 200.308(f) says "[the recipient] must request prior written approval from the Federal agency" {C308}.',
     "", False),
    ("bracketed-capital",
     f'§ 200.423 provides: "[T]he cost of alcoholic beverages is unallowable." {C423}', "", False),
    ("nested-marks",
     f'§ 200.308 says a recipient “must request prior written approval from the Federal agency or pass-through '
     f"entity” for a ‘change in key personnel’ {C308}.", "", False),
    ("spans-two-passages",
     f'§ 200.308(f)(4) covers "costs that require prior approval in accordance with subpart E as '
     f'applicable" {C308} {C308B}.', "", False),
    ("two-sentence-quote-verbatim",
     f"§ 200.308 states: “All requests for no-cost extensions should be submitted at least 10 calendar days before "
     f"the conclusion of the period of performance. The Federal agency may approve multiple no-cost extensions "
     f"under a Federal award if not prohibited by Federal statute or regulation.” {C308B}",
     "", False),
    ("blockquote-verbatim",
     f"§ 200.423 states:\n\n> The cost of alcoholic beverages is unallowable. {C423}\n", "", False),
    ("blockquote-is-a-note",
     f"Key point:\n\n> **Note:** beer for a lab party cannot be charged to the award. {C423}\n", "", False),
    ("scare-quotes-term", f'This is a "prior approval" item under § 200.308 {C308}.', "", False),
    ("defined-term", f'§ 200.308 uses "key person" for the people named in the application {C308}.', "", False),
    ("idiom-so-called",
     f'This is the so-called "ask first, spend later, never the reverse" rule {C308}.', "", False),
    ("section-title",
     f'§ 200.308, "Revision of budget and program plans," requires prior approval for a change in scope {C308}.',
     "", False),
    ("users-own-document",
     f'Your subaward says "the PI may be replaced at the subrecipient\'s sole discretion", but a change in a key '
     f"person needs prior approval {C308}.", "", False),
    ("users-own-words",
     f'You asked whether "we can just swap the PI without telling anyone first"; a change in a key person needs '
     f"prior written approval {C308}.", "we can just swap the PI without telling anyone first?", False),
    ("quote-from-the-question",
     f'No: "beer at the lab party is fine to charge" is not right, because such costs are unallowable {C423}.',
     "Someone told me beer at the lab party is fine to charge. True?", False),
    ("suggested-wording",
     f'You could write "We request prior approval to replace the principal investigator named in the award" '
     f"{C308}.", "", False),
    ("plain-terms-rewording",
     f'In plain terms, "ask the agency in writing before you change who runs the project" {C308}.', "", False),
    ("means-rewording",
     f'§ 200.423 means "you cannot charge any alcohol to a federal award at all" {C423}.', "", False),
    ("cited-with-a-document-too",
     f'"The PI will devote two months of effort to the project each year" [proposal.pdf, p. 3], and cutting that '
     f"by 25 percent needs prior approval {C308}.", "", False),
    ("verbatim-hyphen-variants",
     f'§ 200.308 names "the Federal agency or pass‑through entity for the following program and budget‑related '
     f'reasons" {C308}.', "", False),
    ("verbatim-with-emphasis-inside",
     f'§ 200.423: "The cost of alcoholic beverages is **unallowable**." {C423}', "", False),
    ("emphasis-added-note",
     f'§ 200.423 states: "The cost of alcoholic beverages is unallowable (emphasis added)." {C423}', "", False),
    ("quote-of-lead-in-label",
     f'The section "Revision of budget and program plans" covers a change in a key person specified in the '
     f"application {C308}.", "", False),
    ("apostrophes-not-quotes",
     f"The recipient's request and the agency's approval are both needed for a change in the project's scope "
     f"{C308}.", "", False),
    ("paraphrase-without-marks",
     f"A recipient has to get written approval before changing the scope {C308}.", "", False),
    ("sponsor-example-not-passage",
     f'An agency might reply "Your no-cost extension is approved through June 30"; requests should be submitted '
     f"at least 10 calendar days before the end {C308B}.", "", False),
    ("earlier-sentence-quotes-another-passage-read",
     f'§ 200.423 states: "The cost of alcoholic beverages is unallowable." A change in a key person is a separate '
     f"matter that needs prior approval {C308}.", "", False),
    ("earlier-sentence-quotes-the-users-award",
     f'Your award says "the PI may be replaced at will by the subrecipient institution". A change in a key '
     f"person needs prior written approval {C308}.", "", False),
    ("number-word-vs-digit",
     f'§ 200.308 lists "The disengagement from a project for more than 3 months" {C308}.', "", False),
]

# What the check misses today. Each is a choice: it acts only when the
# quote's own sentence credits it to the regulation, and stays silent when
# unsure (see the PR for #1279).
KNOWN_WRONG_QUOTES = {
    # Three words is under the shortest quote compared.
    "short-altered-3-words",
    # No credit in the sentence: whose words they are is not said.
    "no-attribution-long-altered",
    "no-attribution-5-words-altered",
    # The section is in one cell of the table row and the quote in another.
    "quote-in-table-row",
    # The citation sits on the line that introduces the blockquote, which is no claim.
    "blockquote-citation-on-lead-line",
}

# ---------------------------------------------------------------------------
# Gap 2: (id, answer, evidence, question, refs) — refs: the sections the
# note must name, as the answer wrote them; () for no note.
# ---------------------------------------------------------------------------
EVIDENCE = [P308, P308B, P403, P423, L308, L308B, L403, L423]

UNSOURCED_CASES = [
    # --- from memory: must be noted ---
    ("says-with-single-marks", "§ 200.308 says 'the recipient must get approval before any budget change'.",
     [], "", ("§ 200.308",)),
    ("cfr-states-quote", '2 CFR 200.414(f) states "any non-Federal entity may elect a de minimis rate of 15%".',
     [], "", ("2 CFR 200.414(f)",)),
    ("section-requires", "§ 200.308 requires prior approval for any change of principal investigator.",
     [], "", ("§ 200.308",)),
    ("parenthetical-section", "Prior approval is required before you replace the PI (2 CFR 200.308(f)(2)).",
     [], "", ("2 CFR 200.308(f)(2)",)),
    ("under-section", "Under 2 CFR 200.501, a Single Audit is required at $1,000,000 or more in federal spending.",
     [], "", ("2 CFR 200.501",)),
    ("blockquote-no-citation", "2 CFR 200.423 reads:\n\n> Alcohol is never allowable on a federal award.\n",
     [], "", ("2 CFR 200.423",)),
    ("named-rulebook-quote",
     'The Uniform Guidance says "costs must be reasonable, allocable and consistently treated to be allowable".',
     [], "", ("the Uniform Guidance",)),
    ("two-sections",
     "- § 200.308 requires prior approval for a change in scope.\n- § 200.407 lists the costs that need prior "
     "written approval.", [], "", ("§ 200.308", "§ 200.407")),
    ("table-row", "| Topic | Rule |\n|---|---|\n| Equipment | § 200.313 requires a physical inventory every two years |",
     [], "", ("§ 200.313",)),
    # A bare number is not read as a section: it is as often an amount or an account code.
    ("bare-number", "Per 200.430, salaries must be supported by records that reflect the work performed.",
     [], "", ()),
    ("section-word", "Section 200.332 requires pass-through entities to monitor their subrecipients.",
     [], "", ("Section 200.332",)),
    ("other-rulebook-45cfr46", "45 CFR 46.116 requires informed consent to be documented in writing.",
     [], "", ("45 CFR 46.116",)),
    ("far-clause", "FAR 52.215-2 requires contractors to keep records for three years after final payment.",
     [], "", ("FAR 52.215-2",)),
    ("grounded-answer-uncited-other-section",
     f"A change in a key person needs prior written approval {C308}.\n\nSeparately, § 200.332 requires you to "
     "monitor the subrecipient.", EVIDENCE, "", ("§ 200.332",)),
    ("quote-not-in-the-passages-read",
     '§ 200.308 states: "A recipient must always notify the agency within 30 days of any change."',
     EVIDENCE, "", ("§ 200.308",)),
    ("see-which-requires", "See § 200.308, which requires prior approval for a change in scope.",
     [], "", ("§ 200.308",)),
    ("does-not-say", "§ 200.308 does not require approval for moving money between direct cost lines.",
     [], "", ("§ 200.308",)),
    # "(see § …)" points; it does not say the section states the rule.
    ("see-in-parentheses", "You must get approval before replacing the PI (see § 200.308).",
     [], "", ()),
    ("whole-part-states", "2 CFR 200 requires costs to be necessary, reasonable and allocable.",
     [], "", ("2 CFR 200",)),
    ("citation-earlier-on-another-line",
     f"A change in a key person needs prior approval {C308}.\n\nAlso, § 200.474 allows travel costs only when "
     "they follow your written policy.", EVIDENCE, "", ("§ 200.474",)),
    ("quote-credited-to-it",
     'It says "a recipient may never rebudget without approval in writing".\n\n(That is § 200.308.)', [], "",
     ("§ 200.308",)),
    ("the-rule-is",
     "The rule in § 200.308: tell the agency before the scope changes.", [], "", ("§ 200.308",)),

    # --- sourced, or no claim about a section: must not be noted ---
    ("cited-on-the-line", f"§ 200.423 says costs of alcoholic beverages are unallowable {C423}.", EVIDENCE, "", ()),
    ("snippet-number", "§ 200.308 requires prior approval for a change in a key person [S2].", [], "", ()),
    ("citation-later-in-paragraph",
     f"§ 200.308 requires prior approval for a change in scope. It also covers a change in a key person {C308}.",
     EVIDENCE, "", ()),
    ("web-link",
     "§ 200.308 requires prior approval for a change in scope "
     "([eCFR](https://www.ecfr.gov/current/title-2/section-200.308)).", [], "", ()),
    ("summary-of-a-cited-section",
     f"A change in a key person needs prior written approval {C308}.\n\n**Bottom line:** § 200.308 requires you "
     "to ask first.", EVIDENCE, "", ()),
    ("section-in-a-passage-read", "§ 200.403 requires costs to be necessary and reasonable.", EVIDENCE, "", ()),
    ("verbatim-quote-uncited", '§ 200.423 states: "The cost of alcoholic beverages is unallowable."', EVIDENCE, "", ()),
    ("pointer-see", "For the full list, see § 200.308.", [], "", ()),
    ("pointer-review", "You should review 2 CFR 200.308 with your grants officer before you rebudget.", [], "", ()),
    ("pointer-must-check", "You must check § 200.308 before moving funds.", [], "", ()),
    ("question", "Are you asking about § 200.308 or the prior approval rules in § 200.407?", [], "", ()),
    ("says-it-has-no-source",
     "I don't have the text of § 200.308 in the sources I searched, so I can't confirm what it requires.",
     [], "", ()),
    ("from-memory-disclaimer",
     "From memory, and not from a source: § 200.308 requires prior approval for a change in scope.", [], "", ()),
    ("users-contract-section", "§ 5.3 of the subaward requires invoices within 30 days.", [], "", ()),
    ("users-document-quote-near-section",
     'Your award says "no rebudgeting above 10% without approval", which is stricter than § 200.308.', [], "", ()),
    ("echo-of-the-question",
     "You asked about § 200.308. I searched the knowledge base and found nothing on it.", [], "", ()),
    ("dollar-amount-not-a-section", "The invoice total of $200.308 thousand must be corrected.", [], "", ()),
    ("whole-part-in-passing", "Your award requires compliance with 2 CFR 200 and the sponsor's terms.", [], "", ()),
    ("scare-term-near-section", 'The "prior approval" list is in § 200.407.', [], "", ()),
    ("quote-from-question",
     'No. § 200.308 does not say "budget changes under 10% are always fine".', EVIDENCE,
     'Is it true that budget changes under 10% are always fine?', ()),
    ("heading-only", "## § 200.308 Revision of budget and program plans\n\nAsk your grants officer.", [], "", ()),
    ("document-page-citation",
     "§ 200.308 requires prior approval for a change in scope (award_terms.pdf, p. 4).", [], "", ()),
    ("section-of-the-policy-manual", "Section 4.12 of your policy manual requires two quotes.", [], "", ()),
    ("action-button-is-no-citation",
     "For the full list, see § 200.308.\n\n[ACTION:ask]Save as document[/ACTION]", [], "", ()),
    ("whether-it-applies",
     "Whether § 200.308 applies depends on your award terms.", [], "", ()),
    ("ask-whether-it-covers",
     "Ask your grants officer whether § 200.308 covers this.", [], "", ()),
    ("apm-section-number",
     "APM 45.02 requires the PI to certify effort each term.", [], "", ()),
]

KNOWN_WRONG_UNSOURCED = {
    # Missed: the quote's sentence names no regulation; the section comes a line later.
    "quote-credited-to-it",
    # Missed: no verb of saying after the section and no rule word in the sentence.
    "the-rule-is",
}


# ===========================================================================
# A second set, written by a reviewer who was given the two rules and the
# passages above but not the code, for the first version of these checks
# (which then flagged 18 of 19 with 3 false alarms in 24, and noted 18 of 19
# with 1 false alarm in 22). The code was changed against them afterwards,
# and their quoted text was moved to the seed wording when the passages
# were, so these rows are a regression set, not an unseen test.
# ===========================================================================

# ---------------------------------------------------------------------------
# Check 1: (id, answer, question, flagged)
# ---------------------------------------------------------------------------
BLIND_QUOTE_CASES = [
    # --- altered text in quotation marks, credited to the regulation: flagged ---
    ("b-bullets-one-verbatim-one-altered",
     "Here is what the section lists:\n\n"
     f'- **Key person:** the section says "Change in a key person specified in the application or the Federal '
     f'award." {C308}\n'
     f'- **Effort:** the section says "a 25 percent cut in time and effort by the project director over the '
     f'award period" {C308}\n',
     "", True),
    ("b-numbered-item-plural-and-dropped-words",
     "What needs approval:\n\n"
     f'1. **Scope.** § 200.308(f)(1) reads "Change in the scope or objectives of the project or program" {C308}\n'
     f"2. **People.** A change in a key person also needs approval {C308}\n",
     "", True),
    ("b-heading-then-the-text-is-blunt",
     f'## Alcohol\n\nThe text of the regulation is blunt: "Alcoholic beverages are unallowable costs." {C423}',
     "", True),
    ("b-may-to-must",
     f'According to the regulation, "The Federal agency must approve multiple no-cost extensions under a Federal '
     f'award" {C308B}.',
     "", True),
    ("b-negation-dropped",
     f'The rule states that the agency may approve several extensions "under a Federal award if prohibited by '
     f'Federal statute or regulation" {C308B}.',
     "", True),
    ("b-number-changed-10-to-30",
     f"§ 200.308(f)(10) states: “All requests for no-cost extensions should be submitted at least 30 calendar "
     f"days before the conclusion of the period of performance.” {C308B}",
     "", True),
    ("b-ellipsis-second-piece-reworded",
     f'§ 200.308(f) says a recipient "must request prior written approval … for the following programmatic and '
     f'budgetary reasons" {C308}.',
     "", True),
    ("b-bracket-capital-then-should-to-shall",
     f'The provision reads: "[A]ll requests for no-cost extensions shall be submitted at least 10 calendar days '
     f'before the conclusion of the period of performance." {C308B}',
     "", True),
    ("b-multiline-blockquote-thereto-reworded",
     "§ 200.403(a) provides:\n\n"
     "> Be necessary and reasonable for the performance of the Federal award\n"
     f"> and be allocable to it under these principles. {C403}\n",
     "", True),
    ("b-table-two-rows-second-altered",
     "| Item | Regulation text | Source |\n"
     "|---|---|---|\n"
     f'| Key person | "Change in key personnel (including employees and contractors) that are identified by name or position in the Federal award." | {C308} |\n'
     f'| Participant support | "Moving participant support funds into any other budget category" | {C308B} |\n',
     "", True),
    ("b-two-passage-span-or-to-and",
     f'§ 200.308(f)(4) reaches "costs that require prior approval in accordance with subpart E where '
     f'applicable" {C308} {C308B}.',
     "", True),
    ("b-verbatim-text-but-cited-passage-is-the-other-cut",
     f'§ 200.308(f)(5) lists "The transfer of funds budgeted for participant support costs to other budget '
     f'categories" {C308}.',
     "", False),  # its writer expected True and marked it debatable: verbatim in part 5, only part 4 cited
    ("b-middle-dropped-no-ellipsis",
     f'The regulation states: "A recipient or subrecipient must request prior written approval from the Federal '
     f'agency for the following program and budget-related reasons" {C308}.',
     "", True),
    ("b-second-paragraph-altered-first-verbatim",
     f'The alcohol rule is one line: "The cost of alcoholic beverages is unallowable." {C423}\n\n'
     f'On allowability more broadly, as the passage puts it, costs must "be reasonable and necessary for the '
     f'performance of the Federal award" {C403}.',
     "", True),
    ("b-curly-single-marks-altered",
     f"The regulation’s wording is ‘Costs of alcohol are unallowable on federal awards.’ {C423}",
     "", True),
    ("b-italic-wrapped-inserted-word",
     f'§ 200.423 states: *"Costs of alcoholic beverages are generally unallowable."* {C423}',
     "", True),
    ("b-users-doc-verbatim-plus-regulation-altered",
     f'Your budget justification says "wine for the donor reception, $400", but § 200.423 is explicit that "the '
     f'costs of alcoholic beverages are not allowable" {C423}.',
     "", True),
    ("b-states-quote-then-in-other-words-after",
     f'§ 200.308 states: "The Federal agency must be told in advance of any change in key personnel." In other '
     f"words, ask first {C308}.",
     "", True),
    ("b-direct-quote-label",
     f'**Direct quote from § 200.308:** "No-cost extension requests are due 10 days before the award ends." '
     f"{C308B}",
     "", True),

    # --- faithful quotes, or quoted text that is not the regulation's: not flagged ---
    ("b-bullets-all-verbatim",
     "Per § 200.308(f), these need prior approval:\n\n"
     f'- "Change in key personnel (including employees and contractors) that are identified by name or position in the Federal award." {C308}\n'
     f'- "The transfer of funds budgeted for participant support costs to other budget categories." {C308B}\n',
     "", False),
    ("b-verbatim-with-paragraph-number",
     f'The item reads: "(2) Change in key personnel (including employees and contractors) that are identified by name or position in the Federal award." {C308}',
     "", False),
    ("b-verbatim-across-a-line-break",
     f'§ 200.308(f) asks for approval "for the following program and budget-related reasons: (1) Change in the '
     f'scope or the objective of the project or program" {C308}.',
     "", False),
    ("b-en-dash-for-hyphen",
     f"§ 200.308(f)(10) says “All requests for no–cost extensions should be submitted at least 10 calendar days "
     f"before the conclusion of the period of performance.” {C308B}",
     "", False),
    ("b-three-dots-skip-in-order",
     f'§ 200.308(f)(3) covers "The disengagement from a project for more than three months ... by the approved '
     f'project director or principal investigator" {C308}.',
     "", False),
    ("b-bracketed-lowercase-first-letter",
     f'The regulation adds that "[t]he Federal agency may approve multiple no-cost extensions under a Federal '
     f'award if not prohibited by Federal statute or regulation" {C308B}.',
     "", False),
    ("b-bracket-insertion-mid-quote",
     f'§ 200.308(f)(4) lists "The inclusion, unless waived by the Federal agency, of costs that require prior '
     f'approval [under the cost principles] in accordance with subpart E" {C308}.',
     "", False),
    ("b-multiline-blockquote-verbatim",
     "§ 200.403 opens this way:\n\n"
     "> Except where otherwise authorized by statute, costs must meet the following\n"
     f"> general criteria to be allowable under Federal awards: {C403}\n",
     "", False),
    ("b-bold-italic-wrapped-verbatim",
     f'§ 200.403(a): ***"Be necessary and reasonable for the performance of the Federal award and be allocable '
     f'thereto under these principles."*** {C403}',
     "", False),
    ("b-period-inside-marks-where-passage-continues",
     f'The recipient "must request prior written approval from the Federal agency or pass-through entity." That '
     f"is the whole rule for a change in scope {C308}.",
     "", False),
    ("b-two-passage-span-with-ellipsis",
     f'§ 200.308(f)(4) reads: "The inclusion, unless waived by the Federal agency, of costs that require prior '
     f'approval … as applicable" {C308} {C308B}.',
     "", False),
    ("b-all-caps-verbatim",
     f'§ 200.423 says: "THE COST OF ALCOHOLIC BEVERAGES IS UNALLOWABLE." {C423}',
     "", False),
    ("b-table-short-terms-in-quotes",
     "| Term | Where it matters |\n|---|---|\n"
     f'| "participant support costs" | moving them to other categories needs prior approval {C308B} |\n'
     f'| "key person" | a change needs prior approval {C308} |\n',
     "", False),
    ("b-uploaded-draft-quoted",
     f'The draft you uploaded says "we will move $12,000 from participant stipends into travel in year two"; a '
     f"transfer of participant support funds needs prior approval {C308B}.",
     "", False),
    ("b-topic-label-from-the-question",
     f'On "charge a couple bottles of champagne for the award celebration": no. Costs of alcoholic beverages are '
     f"unallowable {C423}.",
     "Can I charge a couple bottles of champagne for the award celebration?", False),
    ("b-draft-email-in-blockquote",
     "Suggested email to your program officer:\n\n"
     "> We request prior written approval to change the scope of the project as described in the attached memo.\n\n"
     f"A change in scope needs that approval before you act {C308}.",
     "", False),
    ("b-in-other-words-rewording",
     f'In other words, "if the PI steps away for more than three months, get approval first" {C308}.',
     "", False),
    ("b-to-paraphrase-rewording",
     f'To paraphrase § 200.403(a): "the cost has to be needed for the project and sensible in amount" {C403}.',
     "", False),
    ("b-section-title-then-parenthetical",
     f'"Factors affecting allowability of costs" (§ 200.403) sets the test: a cost has to be necessary and '
     f"reasonable for the award {C403}.",
     "", False),
    ("b-proverb-in-quotes",
     f'Forget the old "better to ask forgiveness than permission" advice here; a change in scope needs prior '
     f"written approval {C308}.",
     "", False),
    ("b-altered-quote-only-in-an-uncited-paragraph",
     '§ 200.308 says "any budget change over 10 percent needs approval from the agency".\n\n'
     f'Separately, the alcohol rule: "The cost of alcoholic beverages is unallowable." {C423}',
     "", False),
    ("b-program-officer-email-quoted",
     f'Your program officer wrote "go ahead and extend, no paperwork needed on our side"; even so, requests '
     f"should be submitted at least 10 calendar days before the period of performance ends {C308B}.",
     "", False),
    ("b-hypothetical-budget-note",
     f'For example, a budget note reading "Replacement of Dr. Lee by Dr. Ortiz as PI effective March 1" would '
     f"be a change in a key person and need prior approval {C308}.",
     "", False),
    ("b-multi-paragraph-headings-two-verbatim",
     "## Short answer\n\nYes, you need approval first.\n\n"
     "## What the rule says\n\n"
     f'§ 200.308(f) states that a recipient "must request prior written approval from the Federal agency or '
     f'pass-through entity" {C308}. One listed reason is "A no-cost extension of the period of performance." '
     f"{C308B}\n\n"
     "## Next step\n\nEmail your grants officer this week.",
     "", False),
]

# ---------------------------------------------------------------------------
# Check 2: (id, answer, evidence, question, refs)
# ---------------------------------------------------------------------------
BLIND_UNSOURCED_CASES = [
    # --- uncited regulation claims/quotes: noted ---
    ("b-numbered-list-second-item-uncited",
     f"1. A change in a key person needs prior written approval {C308}.\n"
     "2. § 200.413 says direct costs are those that can be identified specifically with one award.\n",
     EVIDENCE, "", ("§ 200.413",)),
    ("b-table-one-row-linked-one-not",
     "| Topic | Rule | Source |\n|---|---|---|\n"
     "| Equipment | § 200.313 requires a physical inventory every two years | "
     "[eCFR](https://www.ecfr.gov/current/title-2/section-200.313) |\n"
     "| Procurement | § 200.320 requires competition above the micro-purchase threshold | |\n",
     [], "", ("§ 200.320",)),
    ("b-bold-label-allows",
     "**Indirect costs:** 2 CFR 200.414(f) allows a de minimis rate of up to 15 percent of modified total direct "
     "costs.",
     [], "", ("2 CFR 200.414(f)",)),
    ("b-under-45cfr46-must",
     "Under 45 CFR 46.116, investigators must obtain legally effective informed consent before involving a human "
     "subject in research.",
     [], "", ("45 CFR 46.116",)),
    ("b-per-far-clause",
     "Per FAR 52.204-21, contractors must apply basic safeguarding controls to covered information systems.",
     [], "", ("FAR 52.204-21",)),
    ("b-same-section-two-forms",
     "§ 200.430 requires salary charges to be backed by records of the work performed.\n\n"
     "2 CFR 200.430 also says those records must be part of the institution's official records.",
     [], "", ("§ 200.430",)),
    ("b-bullet-quote-not-in-evidence",
     "A few points:\n\n"
     '- § 200.423 puts it this way: "alcohol may be charged only with prior written approval of the agency"\n'
     "- Talk to your grants officer before the event.\n",
     EVIDENCE, "", ("§ 200.423",)),
    ("b-rulebook-quote-no-section",
     'As the Uniform Guidance puts it, "a cost is reasonable if it does not exceed what a prudent person would '
     'incur under the circumstances".',
     [], "", ("the Uniform Guidance",)),
    ("b-parenthetical-after-rule",
     "Subrecipients must be monitored through the life of the subaward (2 CFR 200.332).",
     [], "", ("2 CFR 200.332",)),
    ("b-link-covers-first-paragraph-only",
     "§ 200.308 requires prior approval for a change in scope "
     "([eCFR](https://www.ecfr.gov/current/title-2/section-200.308)).\n\n"
     "§ 200.329 requires performance reports at least once a year.",
     [], "", ("§ 200.329",)),
    ("b-plain-heading-then-claim",
     "### Record retention\n\n§ 200.334 requires records to be kept for three years from the final financial "
     "report.",
     [], "", ("§ 200.334",)),
    ("b-section-heading-then-claim-in-body",
     "## § 200.320 Procurement methods\n\n§ 200.320 requires sealed bids or proposals above the simplified "
     "acquisition threshold.",
     [], "", ("§ 200.320",)),
    ("b-disclaimer-covers-a-different-section",
     "I don't have the text of § 200.308 in what I searched. But § 200.407 requires prior written approval for "
     "each cost item it lists.",
     [], "", ("§ 200.407",)),  # debatable: the no-source sentence sits in the same paragraph, about another section
    ("b-blockquote-uncited-in-a-grounded-turn",
     f"A change in a key person needs prior approval {C308}.\n\n"
     "2 CFR 200.305(b) provides:\n\n"
     "> Payments must be limited to the minimum amounts needed and timed to actual cash requirements.\n",
     EVIDENCE, "", ("2 CFR 200.305(b)",)),
    ("b-42cfr-defines",
     "42 CFR 93.103 defines research misconduct as fabrication, falsification, or plagiarism.",
     [], "", ("42 CFR 93.103",)),  # debatable: "defines" is a statement of content, not of a requirement
    ("b-bullets-uncited-cited-uncited",
     "- § 200.439 requires prior approval for capital expenditures on equipment.\n"
     f"- Alcohol cannot be charged {C423}.\n"
     "- 2 CFR 200.475 says travel costs must follow your written institutional policy.\n",
     EVIDENCE, "", ("§ 200.439", "2 CFR 200.475")),
    ("b-curly-quote-from-memory",
     "§ 200.302 says “the financial management system must identify all Federal awards received and expended”.",
     [], "", ("§ 200.302",)),
    ("b-section-word-prohibits",
     "Section 200.318(c)(1) prohibits an employee with a conflict of interest from taking part in selecting a "
     "contractor.",
     [], "", ("Section 200.318(c)(1)",)),
    ("b-multi-paragraph-last-claim-uncited",
     "## Short answer\n\nYes, ask first.\n\n"
     f"## Why\n\nA change in scope needs prior written approval {C308}.\n\n"
     "## Also relevant\n\nUnder 2 CFR 200.344, the recipient must submit all final reports within 120 days of "
     "the end of the period of performance.",
     EVIDENCE, "", ("2 CFR 200.344",)),

    # --- covered, or not a claim about what a section says: not noted ---
    ("b-numbered-list-each-with-snippet-marker",
     "1. § 200.308 requires prior approval for a change in scope [S1].\n"
     "2. § 200.407 lists the costs that need prior written approval [S2].\n",
     [], "", ()),
    ("b-table-every-row-has-a-url",
     "| Topic | Rule | Source |\n|---|---|---|\n"
     "| Equipment | § 200.313 requires a physical inventory every two years | "
     "https://www.ecfr.gov/current/title-2/section-200.313 |\n"
     "| Audit | § 200.501 requires a single audit above the threshold | "
     "https://www.ecfr.gov/current/title-2/section-200.501 |\n",
     [], "", ()),
    ("b-bullets-uncited-sections-in-evidence",
     "- § 200.308 requires prior approval for a change in a key person.\n"
     "- § 200.423 makes alcohol unallowable.\n",
     EVIDENCE, "", ()),
    ("b-recap-of-a-section-cited-above",
     "§ 200.501 requires a single audit once federal spending crosses the threshold [S1].\n\n"
     "**In short:** § 200.501 requires the audit, so plan for it now.",
     [], "", ()),
    ("b-verbatim-quote-uncited-evidence-read",
     "§ 200.308(f)(10) says: “All requests for no-cost extensions should be submitted at least 10 calendar days "
     "before the conclusion of the period of performance.”",
     EVIDENCE, "", ()),
    ("b-pointer-two-sections",
     "For the details, see 2 CFR 200.332 and § 200.501.",
     [], "", ()),
    ("b-pointer-take-a-look",
     "Take a look at § 200.430 before you finalize the effort report.",
     [], "", ()),
    ("b-pointer-read-with-irb",
     "I'd suggest reading 45 CFR 46.116 with your IRB coordinator before you change the consent form.",
     [], "", ()),
    ("b-clarifying-question",
     "Does your agreement incorporate FAR 52.215-2, or is it a grant under 2 CFR 200.308?",
     [], "", ()),
    ("b-could-not-find-section",
     "I couldn't find § 200.474 in the sources available to me, so I can't tell you what it requires for travel.",
     [], "", ()),
    ("b-going-from-memory",
     "I'm going from memory here, not from a retrieved source: 2 CFR 200.414(f) sets the de minimis indirect "
     "rate.",
     [], "", ()),
    ("b-article-of-the-subaward",
     "Article 7.2 of your subaward requires quarterly invoices, and Section 12.4 of the consortium agreement "
     "states that either party may terminate on 30 days' notice.",
     [], "", ()),
    ("b-sponsor-terms-quoted-near-section",
     'Your sponsor\'s terms say "equipment purchases over $5,000 need written sign-off from the program officer"; '
     "check how that sits with § 200.439.",
     [], "", ()),
    ("b-whole-part-incorporated",
     "The notice of award incorporates 2 CFR Part 200 and the agency's general terms and conditions.",
     [], "", ()),
    ("b-cfr-heading-only",
     "### 2 CFR 200.308 — Revision of budget and program plans\n\nI'd start by asking your sponsored programs "
     "office.",
     [], "", ()),
    ("b-numbers-that-look-like-sections",
     "Version 200.308 of the budget template fixes the formula. The account code is 200.423 and the logged "
     "effort is 46.116 hours, which must be rounded.",
     [], "", ()),
    ("b-bullets-with-file-page-citations",
     "- § 200.308 requires prior approval for a change in scope (NOA_2026.pdf, p. 2)\n"
     "- § 200.332 requires you to monitor the subrecipient (subaward_guide.pdf, p. 11)\n",
     [], "", ()),
    ("b-bare-url-after-the-sentence",
     "2 CFR 200.332 requires pass-through entities to monitor their subrecipients. "
     "https://www.ecfr.gov/current/title-2/section-200.332",
     [], "", ()),
    ("b-echo-of-question-then-nothing-found",
     "On your question about what § 200.308 requires for a PI change: I didn't find that section in the knowledge "
     "base.",
     [], "What does § 200.308 require for a PI change?", ()),
    ("b-cited-line-then-pointer",
     f"A change in a key person needs prior approval {C308}.\n\nFor subaward monitoring, see § 200.332.",
     EVIDENCE, "", ()),
    ("b-cfr-prefix-and-paragraph-letter-in-evidence",
     "2 CFR 200.403(a) requires costs to be necessary and reasonable for the award.",
     EVIDENCE, "", ()),
    ("b-parenthetical-section-in-evidence",
     "Ask for written approval before you swap the PI (2 CFR 200.308).",
     EVIDENCE, "", ()),
]

KNOWN_WRONG_QUOTES |= {
    # The quote is in one cell of a table row and its citation in another.
    "b-table-two-rows-second-altered",
    # "§ 200.308(f)(4) reaches "…"": not a verb of saying the check knows.
    "b-two-passage-span-or-to-and",
}
QUOTE_CASES += BLIND_QUOTE_CASES
UNSOURCED_CASES += BLIND_UNSOURCED_CASES
