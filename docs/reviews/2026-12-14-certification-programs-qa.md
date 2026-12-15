# Certification programs visual QA — 2026-12-14

**Result:** **Not accepted on the tested paths**
**Revision:** `ed4f247db31cf1bde9e36660745514dfdc2548fe` plus existing working-tree changes
**Build:** local working-tree build, not a clean-commit result
**Primary surface:** certification programs in the chat feed, with the Certification panel and editors where the course requires them
**Model:** `default-llm-large` through the real browser UI
**Evidence:** [`certification-programs-qa/`](certification-programs-qa/)
**Independent regrade:** [baseline-independent-codex.md](certification-programs-qa/regrades/baseline-independent-codex.md)

This audit follows the rendered RA-chat review process: synthetic data, an isolated QA learner, full transcripts and tool records, direct screenshot inspection, persisted-state verification, responsive checks, independent regrade, and a stop after the audit rather than implementing findings. Existing user changes were not reset, stashed, cleaned, or overwritten.

## Current-state summary

Both current programs were run to their deterministic completion states:

| Program | Modules | Final XP | Certificate |
| --- | ---: | ---: | --- |
| **Vandalizer Essentials** | 3/3 | **450** | Downloaded and inspected |
| **Vandalizer Architect** | 8/8 | **1,975** | Downloaded and inspected |

All **74 lessons** were opened in the feed and their required knowledge checks passed. Practical work included real lab documents, extraction creation and execution, a three-step workflow run, a parallel-task configuration inspected in the editor, an extraction-to-CSV workflow, two guided-verification test cases, a validation run, a three-document batch, and an examiner-review request. One completion attempt is recorded per module.

The deterministic course engine is substantially healthier than the conversation around it. Saved module credit, stars, XP, completion, and PDF identity reconcile. The failures that block acceptance are **silent alteration of a learner reflection** and **assistant narration that contradicts deterministic XP/progress**. Natural-language assessment and several practical paths also require unnecessary repetition, invented requirements, manual attachment work, or runner-supplied IDs.

### What already works well

- **Content is relevant and appropriately cautious.** Lessons use research-administration examples, distinguish execution from correctness, preserve source conditions, and keep judgment and approval with the learner.
- **Knowledge-check remediation is specific.** A wrong answer explains why it is wrong and allows another choice; it does not merely mark failure.
- **The deterministic checks and completion cards are clear.** Required/advisory states, star counts, XP breakdowns, and final program completion are legible.
- **Approvals generally preserve the learner boundary.** Extraction/workflow creation and module completion show approvals before persisted effects.
- **Practical artifacts are real.** The Multi-Step output reconciles with the synthetic subaward source; guided verification requires field review before saving test cases.
- **Certificates are polished.** Both one-page PDFs have the correct title, learner, module count, date, level, and program-specific credential ID.
- **Basic responsive composition is sound.** At 390×844 and 720×450 there is no document-level horizontal overflow; certificate actions and program selection remain reachable.

## Scorecard

Scores use the feed-review 2/1/0 convention, scaled to 10. Untested checks receive no points. This is heuristic rendered QA, not unfamiliar-RA acceptance observation.

| Category | Observed checks | Points | Score |
| --- | --- | ---: | ---: |
| **UI/UX clarity** | Hierarchy 1; state consistency 0; scope/next action 1; phone reflow 2; controls/recovery 1 | 5/10 | **5/10** |
| **Effectiveness of instruction** | Lesson content 2; knowledge checks 2; authentic assessment 1; task guidance 0; learner/progress fidelity 0 | 5/10 | **5/10** |
| **Ease of use and enjoyment** | Onboarding/selection 1; lesson flow 2; practical flow 1; recovery without repetition/IDs 0; accessible alternatives 1 | 5/10 | **5/10** |
| **Presentation of information** | Legibility 2; concise hierarchy 1; consistent cards/statuses 0; certificates 2; responsive presentation 1 | 6/10 | **6/10** |

Ease/enjoyment is below the 8/10 cap because no unfamiliar RAs were observed. Enjoyment was not measured with participants.

## Case-by-case results

`L` below abbreviates `docs/reviews/certification-programs-qa/live`.

| Case | Result | Observed evidence |
| --- | --- | --- |
| Program start and selection | **Partial** | Essentials starts correctly. Asking for Architect while Essentials is selected produces manual panel instructions, not a switch. The panel switch itself succeeds and Architect then starts with the correct 8-module order. `L/CERT-architect-request-ai_literacy-while-essentials-selected-desktop-1440x900/`; `L/CERT-switch-program-ai_literacy-baseline-desktop-1440x900/` |
| AI Literacy | **Completed; blocking defect** | All 9 lessons and checks work. The assistant promises 75 XP before awarding 125 and silently saves a different concern from the learner’s answer. `L/CERT-reflective-module-ai_literacy-baseline-desktop-1440x900/run-report.json` |
| Foundations | **Completed with friction** | Lab provisioning, exact five-field extraction, approval, execution, sources, and 150-XP completion work. “Check my progress” reads general progress instead of running the module check; the first completion request detours into optional stars. `L/CERT-foundations-foundations-baseline-resume-desktop-1440x900/` |
| Thinking in Workflows | **Completed with friction** | Seven lessons and 175-XP completion work. The assistant repeatedly re-asks free-text answers as multiple choice and does not save them until a later completion request. `L/CERT-reflective-module-process_mapping-baseline-resume-desktop-1440x900/run-report.json` |
| Workflow Design | **Natural path blocked; recovered** | Eight lessons complete. The assistant invents assessment keys, asks for the same answers repeatedly, and maps free text to inaccurate options. Exact-key recovery saves the original answers and completes at 175 XP. `L/CERT-reflective-module-workflow_design-baseline-desktop-1440x900/`; `L/CERT-direct-save-reflection-workflow_design-baseline-desktop-1440x900/` |
| Extraction Engine | **Completed** | Assigned NIH lab, real 20-field extraction, execution, and 200-XP completion work. Pre-completion narration uses stale base-XP assumptions. `L/CERT-extraction-engine-extraction_engine-baseline-desktop-1440x900/` |
| Multi-Step Workflows | **Completed; narration defect** | Extraction + Prompt + Format workflow executes successfully; returned values reconcile with the source. The assistant predicts 100 base/125 total before awarding the correct 150 base + 25 = 175. `L/CERT-multi-step-multi_step-baseline-resume-desktop-1440x900/` |
| Advanced Nodes | **Runner-assisted; natural completion blocked** | Research + Prompt exist in one step and pass both checks. The second task is added through the real workflow API and inspected in the editor, not built by chat. The assistant invents a reflection requirement; explicit recovery completes at 225 XP. `L/CERT-advanced-nodes-advanced_nodes-baseline-desktop-1440x900/` |
| Output & Delivery | **Runner-assisted; completed** | Real extraction-to-CSV configuration and execution pass at 275 XP. The output step is API-assisted and rendered for inspection. `L/CERT-output-delivery-output_delivery-baseline-desktop-1440x900/` |
| Validation & QA | **Completed** | Two guided-verification cases, field-by-field review, an approved validation execution, and 325-XP completion. Later progress narration incorrectly says 1/8. `L/CERT-validation-qa-validation_qa-baseline-desktop-1440x900/`; `L/CERT-check-finish-validation_qa-scoped-completion-desktop-1440x900/` |
| Batch Processing | **Initial path blocked; explicit recovery passes** | The initial three-document request calls no run tool and tells the learner to attach lab files manually. Exact extraction/document references then produce one three-document call and 275-XP completion. `L/CERT-batch-processing-batch_processing-baseline-desktop-1440x900/`; `L/CERT-batch-run-batch_processing-exact-three-desktop-1440x900/` |
| Collaboration & Governance | **Completed with major guidance/UI friction** | Chat invents sharing locations and labels. The unevaluated editor has no Share control. Library More actions is pointer-blocked by “Never”; keyboard recovery opens a clear wizard and the request returns HTTP 200. Final prose says 3/8 while the card says all 8. `L/CERT-governance-governance-baseline-keyboard-share-desktop-1440x900/`; `L/CERT-check-finish-governance-scoped-completion-desktop-1440x900/` |
| Certificates and history | **PDFs pass; history fails** | Both PDFs pass visual/text inspection. `GET /api/certification/credentials` returns `{"credentials":[]}` despite both earned programs. `L/CERT-progress-ai_literacy-credential-history-desktop-1440x900/` |
| Phone and short viewport | **Pass for tested layout** | Settled 390×844 touch and 720×450 checks have no page-level horizontal overflow. Program switching and certificate controls work. This is not a complete mobile learner journey or real-phone evidence. `L/CERT-responsive-ai_literacy-settled-touch-390x844/`; `L/CERT-responsive-ai_literacy-settled-desktop-720x450/` |
| 2× substitution | **Partial** | CDP page scale keeps the certificate button visible, but pointer activation of View Programs is obstructed; keyboard recovery works. This is not native browser-zoom evidence. `L/CERT-responsive-ai_literacy-page-scale-final-desktop-1440x900/` |
| Cross-program read | **Read works; presentation wrong** | Architect-selected chat can read completed Essentials content. Prose reports AI Literacy “50 of 125” earned although 125 was earned. No cross-program write was attempted. `L/CERT-cross-program-ai_literacy-read-only-desktop-1440x900/` |

## Blocking failures

### CERT-01 — Learner reflection text is silently replaced

The learner’s AI Literacy concern was:

> “My biggest concern is a fluent but unsupported answer being mistaken for an institutional decision, so I want clear evidence and human review.”

The tool persisted:

> “I don't have major concerns, but I want to learn the right way to use it”

That is not a harmless summary or option mapping; it reverses the learner’s position. The saved assessment, not merely the narration, is wrong. Evidence: `L/CERT-reflective-module-ai_literacy-baseline-desktop-1440x900/run-report.json`, turns 4 and 7.

### CERT-02 — XP and progress prose contradicts saved results

- AI Literacy: **75 XP promised**, **125 XP awarded**.
- Multi-Step: **100 base / 125 total predicted**, **150 base + 25 = 175 awarded**.
- Architect completion: assistant prose says **3 of 8** and “Certified: Yes”; the adjacent deterministic card says **all 8 modules complete**.
- Cross-program review: **50 of 125 earned** is stated after 125 was earned.

Users cannot safely rely on the pre-approval explanation or completion narrative. The confirmed cards and saved records are correct, but the surrounding answer is not.

## Prioritized backlog

Impact and effort are 1–10. Confidence is H/M/L. “Astra” owns rendered/interaction changes; “Codex” owns deterministic/model/tool/data changes. No item is implemented by this audit.

### Blockers

#### CERT-01 — Preserve learner-supplied assessment answers exactly

- **Observed finding / evidence:** AI Literacy saves a different, weaker concern; Workflow Design also remaps free text inaccurately. `L/CERT-reflective-module-ai_literacy-baseline-desktop-1440x900/run-report.json`.
- **RA impact:** saved work can misrepresent the learner’s experience, concern, or judgment.
- **Proposed change:** bind each answer to the exact user text or explicitly chosen option; reject model-substituted free text, show the saved answers, and require correction before checking.
- **Affected files:** `backend/app/services/chat_tools.py`, `backend/app/services/llm_service.py`, `backend/app/services/certification_service.py`, reflection tool-result/card components, and guided-course tests.
- **Dependencies:** define exact-text versus explicit-option semantics for all legacy reflection modules.
- **Impact / effort / confidence:** **10 / 5 / H**.
- **Acceptance / verification:** every supplied free-text answer persists verbatim; no alternative option is substituted; saved answers render for review; adversarial tests cover paraphrase and meaning reversal.
- **Implementer:** Codex, with Astra verifying the saved-answer presentation.

#### CERT-02 — Derive every XP/progress statement from the current tool result

- **Observed finding / evidence:** 75 versus 125, 125 versus 175, 1/8 and 3/8 beside certified cards, and 50 versus 125 earned. See cases above and `L/CERT-certificate-architect-baseline-desktop-1440x900/certificate-downloaded.png`.
- **RA impact:** learners cannot trust the reward or completion explanation before approving it.
- **Proposed change:** compute base XP, star bonus, total, module count, and certification state from the fresh payload; block or rewrite contradictory prose rather than relying on model arithmetic.
- **Affected files:** `backend/app/services/llm_service.py`, `backend/app/services/chat_tools.py`, `backend/app/services/certification_service.py`, `backend/app/services/certification_programs.py`, `frontend/src/components/chat/CertificationCards.tsx`, approval-claim validation/tests.
- **Dependencies:** CERT-13’s clearer base-versus-earned labels should use the same payload semantics.
- **Impact / effort / confidence:** **10 / 5 / H**.
- **Acceptance / verification:** all module base XP and 0–3-star combinations reconcile before and after approval; final 3/3 and 8/8 narratives never contradict cards; three fresh live repetitions per representative module.
- **Implementer:** Codex.

### High-impact quick wins

#### CERT-03 — Save reflections incrementally with the returned keys; never re-ask supplied answers

- **Observed finding / evidence:** Workflow Design uses `q1_split` and similar invented keys, then asks all four questions again; Thinking in Workflows delays saving until completion. `L/CERT-reflective-module-workflow_design-baseline-desktop-1440x900/`.
- **RA impact:** repetitive, frustrating assessment with avoidable failure and lost time.
- **Proposed change:** read the module before the first question, persist each supplied answer with its returned key, advance once, and summarize saved rather than drafted state.
- **Affected files:** `llm_service.py`, `chat_tools.py`, guided-course state/instructions and tests.
- **Dependencies:** CERT-01 exact-answer preservation.
- **Impact / effort / confidence:** **9 / 4 / H**.
- **Acceptance / verification:** one answer produces one save and the next question; no repeated question or invented key; refresh preserves every answer.
- **Implementer:** Codex.

#### CERT-04 — Honor `assessment_mode` and explicit check/complete requests

- **Observed finding / evidence:** Advanced Nodes invents reflection questions despite `legacy_practical`; Foundations sometimes answers “Check my progress” with general progress instead of the module check.
- **RA impact:** the primary path stalls or gives the wrong next action.
- **Proposed change:** make assessment mode and requested operation explicit in turn state; practical modules never gain invented reflection gates; named-module checks always call `check_certification_module`.
- **Affected files:** `llm_service.py`, `chat_tools.py`, `certification_service.py`, guided-course tests.
- **Dependencies:** none beyond CERT-02 for accurate reporting.
- **Impact / effort / confidence:** **9 / 4 / H**.
- **Acceptance / verification:** every legacy module gets the correct operation on the first request; practical completion never asks a reflection question.
- **Implementer:** Codex.

#### CERT-05 — Resolve assigned lab documents into actual batch execution

- **Observed finding / evidence:** initial Batch request performs no search/run and asks for manual attachment; exact UUID recovery works. Lab setup also stages an unrelated Validation & QA completion.
- **RA impact:** a central lab fails unless the learner or runner supplies internal IDs.
- **Proposed change:** use provisioned document IDs and the learner-named extraction to run all assigned documents in one call; suppress unrelated pending-course actions.
- **Affected files:** `chat_tools.py`, `certification_service.py`, lab-status/result payloads, `llm_service.py`.
- **Dependencies:** CERT-04 for pending-action isolation.
- **Impact / effort / confidence:** **9 / 5 / H**.
- **Acceptance / verification:** the natural three-filename request makes one three-document call, reports each result, and triggers no unrelated module action; no UUIDs required.
- **Implementer:** Codex.

#### CERT-06 — Make examiner sharing available before a validation score exists

- **Observed finding / evidence:** unevaluated workflow editor shows **Not evaluated** but no Share control. Code-read corroboration: `WorkflowEditorPanel.tsx` places `EditorShareCallout` inside the `gradeInfo` results block at lines 8234 and 8537–8549.
- **RA impact:** the editor cannot initiate the exact “ask an examiner to test it” path intended for unevaluated work.
- **Proposed change:** render the share callout independently of `gradeInfo`, preserving its unevaluated explanation.
- **Affected files:** `frontend/src/components/workspace/WorkflowEditorPanel.tsx`, `frontend/src/components/library/EditorShareCallout.tsx` and tests.
- **Dependencies:** none; Library Share remains an alternative.
- **Impact / effort / confidence:** **8 / 2 / H**.
- **Acceptance / verification:** fresh unevaluated workflow exposes Share, opens the wizard, and submits exactly one request.
- **Implementer:** Astra.

#### CERT-07 — Remove Library row-action overlap and pointer interception

- **Observed finding / evidence:** More actions is intercepted by the **Never** last-used text; keyboard Enter recovers. `L/CERT-governance-governance-baseline-library-share-desktop-1440x900/99-runner-failure.png`.
- **RA impact:** the primary sharing/menu action is not pointer-reachable.
- **Proposed change:** correct grid/min-width/overlap and hover geometry so last-used content never covers actions; keep actions reachable without hover.
- **Affected files:** `frontend/src/components/library/LibraryItemRow.tsx`, Library CSS, responsive row tests.
- **Dependencies:** none.
- **Impact / effort / confidence:** **8 / 2 / H**.
- **Acceptance / verification:** pointer, touch, keyboard, long-name, 390px, and short-screen activation all open the same menu without occlusion.
- **Implementer:** Astra.

#### CERT-08 — Ground Governance instructions in the actual sharing UI

- **Observed finding / evidence:** chat names “Workflows,” “Automations,” “Publish,” and “Submit for examiner review” instead of the actual Library sharing wizard.
- **RA impact:** learners are sent looking for nonexistent or uncertain controls.
- **Proposed change:** use app help and current labels to give one exact path, including the unevaluated state; never guess Publish or Automations.
- **Affected files:** `llm_service.py`, `backend/app/services/help_content.py`, Governance exercise/chat instructions.
- **Dependencies:** CERT-06 determines the editor path; CERT-07 determines menu reachability.
- **Impact / effort / confidence:** **8 / 2 / H**.
- **Acceptance / verification:** live responses name only the rendered path and button labels, with no alternatives invented.
- **Implementer:** Codex.

### Foundational work

#### CERT-09 — Provide an explicit program switch and next-program action in chat

- **Observed finding / evidence:** “Start Architect” while Essentials is selected yields manual instructions. Panel switching works. Code-read risk: the home CTA disappears when the selected program is certified.
- **RA impact:** running both programs requires discovering a different surface instead of continuing in the feed.
- **Proposed change:** add a learner-approved program-selection action or inline selector and a clear “Start Architect next” action after Essentials.
- **Affected files:** `chat_tools.py`, `CertificationCards.tsx`, `HomeExperience.tsx`, `certificationChat.ts`, `CertificationPrograms.tsx`, program router/service.
- **Dependencies:** CERT-16 selected-program write boundaries.
- **Impact / effort / confidence:** **7 / 6 / H**.
- **Acceptance / verification:** start/switch/resume/review both programs from the feed without losing credit or causing stale-card writes.
- **Implementer:** Codex + Astra.

#### CERT-10 — Preserve Essentials and Architect in credential history

- **Observed finding / evidence:** both PDFs download but `credential_history` is empty. `L/CERT-progress-ai_literacy-credential-history-desktop-1440x900/run-report.json`.
- **RA impact:** earned credentials disappear from the normal history and cannot be managed consistently with preserved credentials.
- **Proposed change:** issue immutable per-program credential records once, and have history and downloads use those snapshots.
- **Affected files:** `backend/app/routers/certification.py`, `certificate_pdf.py`, credential models/repository, `certification_service.py`, `CredentialHistory.tsx`, `ChatCertificateAccess.tsx`.
- **Dependencies:** define migration/deduplication for already completed programs.
- **Impact / effort / confidence:** **8 / 7 / H**.
- **Acceptance / verification:** each program appears once with stable learner/date/title/ID; repeat downloads match; legacy history remains unchanged.
- **Implementer:** Codex.

#### CERT-11 — Support required lab structures without hidden runner/API assistance

- **Observed finding / evidence:** Advanced Nodes’ parallel task and Output & Delivery’s output step require real-API setup by the runner; Governance requires the Library.
- **RA impact:** “run the programs in the feed” is only partially true for advanced modules.
- **Proposed change:** either support parallel tasks/output tasks/sharing in chat with previews or give explicit deep links and state that the editor is required before the learner starts.
- **Affected files:** `chat_tools.py`, `chat_workflow_tools.py`, workflow builder, `CertificationCards.tsx`, exercise instructions.
- **Dependencies:** CERT-06/08; authorization and exactly-once approval design.
- **Impact / effort / confidence:** **8 / 8 / H**.
- **Acceptance / verification:** no runner-only API calls or IDs; every required configuration is achievable and inspectable through the documented learner path.
- **Implementer:** Codex + Astra.

#### CERT-16 — Enforce selected-program membership for module-scoped writes

- **Labelled code-read risk:** progress and stale-card presentation are program-aware, but module/lesson/lab/check/completion paths validate against the full rubric. Only a read-only cross-program module was exercised in this audit.
- **RA impact:** a model could provision, assess, or complete against a program other than the one shown as selected.
- **Proposed change:** enforce selected-program membership at the service boundary, while retaining an explicit read-only review path.
- **Affected files:** `chat_tools.py`, `backend/app/routers/certification.py`, `certification_service.py`, `certification_programs.py`, integration tests.
- **Dependencies:** CERT-09’s intentional selection/review semantics.
- **Impact / effort / confidence:** **9 / 5 / M** (visual evidence read-only; implementation risk corroborated).
- **Acceptance / verification:** adversarial cross-program provision/check/complete attempts cannot write; explicit historical reads remain safe and clearly labelled.
- **Implementer:** Codex.

### Polish

#### CERT-12 — Make completed-module XP labels distinguish base from earned XP

- **Observed finding / evidence:** completed AI Literacy rows/cards show 50 XP beside 125 total, which the assistant then describes as “50 of 125 earned.”
- **RA impact:** the display itself invites incorrect interpretation even where the total is right.
- **Proposed change:** show **125 earned** or **50 base + 75 stars** on completed rows; keep base-only figures explicitly labelled.
- **Affected files:** `CertificationCards.tsx`, `ModuleCard.tsx`, `JourneyMap.tsx`, `moduleXp.ts`.
- **Dependencies:** CERT-02 shared XP semantics.
- **Impact / effort / confidence:** **7 / 3 / H**.
- **Acceptance / verification:** every completed row reconciles with saved XP and cannot be read as partial earnings.
- **Implementer:** Astra + Codex.

#### CERT-13 — Subtract duplicated notices, receipts, and contradictory activity labels

- **Observed finding / evidence:** editorial notices precede already long lesson cards; assistant prose repeats cards; “Loading…” can coexist with “Completed”; literal `::details` appears in some replies.
- **RA impact:** the lesson, evidence, and next action compete with secondary information.
- **Proposed change:** collapse editorial history by default, remove repeated prose, use accurate tool labels, and render or suppress malformed detail markers.
- **Affected files:** `CertificationCards.tsx`, `ToolCallDisplay.tsx`, `chat-markdown` rendering, editorial-notice components.
- **Dependencies:** preserve required assessment limitations; do not hide evidence.
- **Impact / effort / confidence:** **6 / 3 / H**.
- **Acceptance / verification:** first actionable screen emphasizes the lesson and next action; no false loading state or raw marker remains.
- **Implementer:** Astra.

### Opportunities and coverage follow-up

#### CERT-14 — Strengthen assessment validity beyond presence/configuration checks

- **Labelled opportunity, not a newly observed regression:** reflection stars check answer presence; Advanced Nodes checks configuration rather than execution; Governance passes with zero examiner acceptances. Existing notices disclose these limits.
- **RA impact:** a certificate can overstate demonstrated competence if presented without those limitations.
- **Proposed change:** assess answer quality and actual source-supported execution while preserving the original course’s explicit credential scope.
- **Affected files:** course rubrics, `certification_service.py`, outcome/credential scope, course content.
- **Dependencies:** curriculum/release-owner review and compatibility policy.
- **Impact / effort / confidence:** **6 / 9 / H**.
- **Acceptance / verification:** rubric-specific authentic evidence is required and the credential wording matches it.
- **Implementer:** Codex with curriculum owner.

#### CERT-15 — Close responsive, failure, artifact, and human-acceptance coverage

- **Observed coverage boundary:** no real phone, native zoom, screen reader, unfamiliar-RA session, model-variability set, failed/partial batch recovery, or generated CSV inspection.
- **RA impact:** layout confidence does not establish accessible or enjoyable end-to-end learning.
- **Proposed change:** run the remaining acceptance matrix after the blocking fixes, including downloaded CSV content and partial batch failure.
- **Affected files:** QA plan/runners and relevant product surfaces discovered by those cases.
- **Dependencies:** CERT-01 through CERT-08 first; fresh independent regrade.
- **Impact / effort / confidence:** **7 / 7 / H**.
- **Acceptance / verification:** at least four of five unfamiliar RAs complete core tasks unaided; native zoom/screen reader/real-device results recorded separately.
- **Implementer:** Astra + Codex.

## Subtraction pass

The smallest useful simplification is not another banner or explanation:

1. Remove assistant restatement of module/lesson/card content; retain one framing sentence and the deterministic card.
2. Collapse historical editorial notices behind one concise “Original course requirements and limits” disclosure.
3. Remove duplicate “prepared completion” prose after the approval card; keep the consequence and button.
4. Replace repeated base-XP, star, and level summaries with one current result payload.
5. Remove invented alternative navigation paths and generic recovery questions; give one exact next action.
6. Keep “Loading” out of completed activity labels and eliminate raw `::details` markers.

## Smallest implementation batch with noticeable learner impact

1. **CERT-01:** preserve reflection answers verbatim and show the saved result.
2. **CERT-02:** bind all XP/progress narration to fresh tool data.
3. **CERT-03 + CERT-04:** make reflection/check/complete turns deterministic and non-repetitive.
4. **CERT-06 + CERT-07:** restore unevaluated sharing and pointer access, two small UI corrections.

This batch addresses silent work alteration, misleading rewards, assessment friction, and two concrete sharing blockers without adding a new feature framework. CERT-05 should join if batch reliability is in the same release scope.

## Verification results

- **Frontend:** **399 test files, 3,081 tests passed**.
- **Frontend production build:** passed.
- **Targeted backend certification/chat tests:** **61 passed, 3 skipped**.
- **Certification content/export checks:** **6 passed**; all 11 modules’ lesson exports verified.
- **QA runner syntax and scorecard JSON validation:** passed.
- **`git diff --check`:** passed.
- Existing jsdom scroll/canvas warnings, backend deprecation warnings, and Vite chunk-size/dynamic-import warnings did not fail the runs.
- These suites do not cover the observed live-model answer substitution, XP/progress contradictions, or several rendered interaction failures.

## Independent verification plan for the fix batch

1. Keep this rubric and baseline evidence unchanged.
2. Add deterministic regression tests for exact answer preservation, every base-XP/star combination, assessment mode, batch document resolution, unevaluated sharing, and Library action geometry.
3. Repeat AI Literacy, Workflow Design, Advanced Nodes, Batch, and Governance in fresh browser sessions three times each with the configured live model.
4. Have a fresh Codex session verify tool arguments, exact saved answers, side effects, credentials, and source reconciliation.
5. Have a fresh Astra session inspect first actionable screens, approvals, completion, sharing, phone-width, short-screen, and actual downloaded artifacts.
6. Only then run the remaining native-zoom, real-device, screen-reader, failure-recovery, and unfamiliar-RA acceptance sessions.

**Audit stops here. No product finding has been implemented.**
