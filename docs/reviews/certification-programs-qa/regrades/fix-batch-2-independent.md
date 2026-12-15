# Independent live regrade — fix batch 2

**Final scores:** **UI/UX clarity 8/10, instruction effectiveness 8/10, ease/enjoyment 7/10, presentation 8/10**
**Previous:** baseline 5 / 5 / 5 / 6; batch 1: 6 / 7 / 6 / 8
**Status:** substantial improvement on current tested paths, not clean first-try or real-user acceptance

## Scorecard

| Category | Checks | Score |
| --- | --- | ---: |
| UI/UX clarity | Hierarchy 1; state consistency 1; scope/next action 2; phone reflow 2; controls/recovery 2 | **8** |
| Instruction effectiveness | Lesson content 2; knowledge checks 2; authentic assessment 1; task guidance 2; learner/progress fidelity 1 | **8** |
| Ease of use and enjoyment | Onboarding/selection 1; lesson flow 2; practical flow 2; recovery without repetition/IDs 1; accessible alternatives 1 | **7** |
| Presentation | Legibility 2; concise hierarchy 1; consistent cards/statuses 2; certificates 2; responsive presentation 1 | **8** |

Ease remains below the 8/10 cap because no unfamiliar research administrators were observed and enjoyment was not measured. Responsive credit is carried from earlier evidence, not newly expanded.

## Verified current behavior

- Fresh synthetic learner completes **Essentials 3/3 at 450 XP** and **Architect 8/8 at 1,875 XP**. Output & Delivery has one star, explaining the expected 50-XP reduction from the prior run.
- Both immutable credentials appear in preserved history. History downloads have matching learner, title, module count, date, level, filename, and credential ID.
- Ordinary chat creates a generated, suffixed extraction title and persists all 20 fields. Ground truth is explicitly not a prerequisite for the configured-field check.
- Multi-Step, Advanced parallel tasks, Output Data Export, Validation templates, and Batch templates are authored through chat and rendered approval rather than API-assisted writes.
- Advanced preserves one step with ResearchNode + Prompt, both reading workflow documents. The stale input-config save no longer erases steps.
- The generated Output CSV is saved and independently inspected: correct seven columns and source values; unsupported `2,840m` is absent.
- Batch calls `run_extraction` with exactly `proposal-batch-1.pdf`, `proposal-batch-2.pdf`, and `proposal-batch-3.pdf`; no supplied UUIDs.
- Guided verification now only acknowledges saved cases. Validation previews and executes exactly two cases at one run each, with no unrelated third case.
- Governance uses live `get_app_help` guidance, working Library pointer activation, and an HTTP-200 unevaluated examiner request. Output validation supplies the canonical path if help routing fails.

## Evidence boundaries and remaining issues

- AI Literacy required recovery attempts, and Advanced/Output needed implementation fixes during the batch. Clean first-try reliability is not established.
- Some assistant narration still contradicts tool results or leaks meta-instructions. Examples include a verification proposal saying “nothing has been created or run” after opening a session, premature “earned XP,” mislabeled reflection keys, and meta wording in Extraction Engine.
- Advanced assesses saved parallel configuration rather than actual parallel execution; reflections primarily assess answer presence; Governance requires submission rather than examiner acceptance.
- Partial/failed batch recovery, real phones, native browser zoom, screen readers, cross-program write boundaries, broader model variability, and unfamiliar-RA observation remain untested.
- A live Governance retry initially reused an already-shared workflow and returned HTTP 400. The final independent check uses a fresh chat-created workflow and returns HTTP 200.

## Final evidence

- `live/CERT-progress-ai_literacy-fix-batch-2-final-desktop-1440x900/run-report.json`
- `live/CERT-extraction-engine-extraction_engine-fix-batch-2-fresh-1-desktop-1440x900/run-report.json`
- `live/CERT-advanced-nodes-advanced_nodes-fix-batch-2-fresh-5-desktop-1440x900/run-report.json`
- `live/CERT-output-delivery-output_delivery-fix-batch-2-fresh-1-desktop-1440x900/run-report.json` and its `progress-report-year2-qa.csv`
- `live/CERT-batch-processing-batch_processing-fix-batch-2-fresh-1-desktop-1440x900/run-report.json`
- `live/CERT-validation-orchestration-validation_qa-fix-batch-2-final-check-5-desktop-1440x900/run-report.json`
- `live/CERT-governance-sharing-governance-fix-batch-2-final-check-6-desktop-1440x900/run-report.json`
- `live/CERT-certificate-essentials-fix-batch-2-fresh-4-desktop-1440x900/essentials-certificate.pdf`
- `live/CERT-certificate-architect-fix-batch-2-final-desktop-1440x900/architect-certificate.pdf`
