# Independent live regrade — fix batch 1

**Result:** **UI/UX clarity 6/10, instruction effectiveness 7/10, ease/enjoyment 6/10, presentation 8/10**
**Baseline:** 5 / 5 / 5 / 6
**Status:** substantial improvement on tested paths, **not clean end-to-end acceptance**
**Evidence:** live `fix-verified*` attempts and final persisted state

## Scorecard

| Category | Checks | Points | Score |
| --- | --- | ---: | ---: |
| UI/UX clarity | Hierarchy 1; state consistency 1; scope/next action 1; phone reflow 2; controls/recovery 1 | 6/10 | **6** |
| Instruction effectiveness | Lesson content 2; knowledge checks 2; authentic assessment 1; task guidance 1; learner/progress fidelity 1 | 7/10 | **7** |
| Ease of use and enjoyment | Onboarding/selection 1; lesson flow 2; practical flow 1; recovery without repetition/IDs 1; accessible alternatives 1 | 6/10 | **6** |
| Presentation | Legibility 2; concise hierarchy 1; consistent cards/statuses 2; certificates 2; responsive presentation 1 | 8/10 | **8** |

Ease remains below the 8/10 cap because no unfamiliar RAs were observed and enjoyment was not measured.

## Verified improvements

- AI Literacy and Workflow Design preserve exact answers and advance reflections without re-asking saved questions.
- Natural named checks call `check_certification_module`; practical modules do not acquire reflection gates.
- XP/base/bonus/count receipts reconcile. Completion includes the correct next module on newly verified paths.
- Architect finishes **8/8 at 1,925 XP**, with Validation & QA at one star. This is expected, not a discrepancy.
- The Architect PDF has the correct learner, title, module count, date, level, and credential ID.
- Unevaluated sharing is visible and Governance submits one examiner request with HTTP 200.
- An isolated Library pointer check succeeds.

## Evidence boundaries and remaining issues

- Fresh first-try reliability is not proven: AI Literacy required multiple recovery attempts and Workflow Design needed a separate completion recovery.
- Extraction Engine, Advanced parallel tasks, Output configuration, Validation template, and Batch template include explicit API-assisted setup. These are not unassisted chat-authoring passes.
- Batch supplies extraction/document UUIDs; natural filename-only resolution is not demonstrated.
- Advanced Nodes and Output configuration were inspected but their downloaded CSV contents were not independently checked.
- AI Literacy’s earlier completion reply names Workflow Design instead of Essentials’ actual next module, Foundations. New payload/navigation checks were added afterward and Workflow Design correctly advances to Extraction Engine.
- Governance still gives incorrect sharing instructions, and full-run pointer behavior differs from the isolated pointer pass.
- Credential history remains empty despite Architect certification.
- Reflections assess presence, Advanced Nodes assess configuration rather than execution, and Governance requires no examiner acceptance.
- Foundations and Thinking in Workflows were not freshly rerun.
- No new real-phone, native-zoom, screen-reader, partial-batch-failure, cross-program-write, or unfamiliar-RA evidence exists.

## Recommended next batch

1. Make extraction creation and field persistence reliable under ordinary chat, including unique-title handling and accurate ground-truth guidance.
2. Ground Governance directions in the actual unevaluated Library path and verify pointer access in the full run.
3. Complete more practical flows without runner API setup or supplied internal IDs.
4. Persist earned program credentials into history.
5. Re-run fresh first-try paths and independently inspect generated CSV contents and failure recovery.
