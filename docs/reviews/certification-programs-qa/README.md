# Certification programs QA evidence index

**Baseline date:** 2026-12-14
**Baseline result:** **Not accepted on tested paths**
**Current batch-2 result:** **8 / 8 / 7 / 8**, improved on current tested paths but not first-try or real-user acceptance
**Main report:** [2026-12-14-certification-programs-qa.md](../2026-12-14-certification-programs-qa.md)
**Machine scorecard:** [baseline-scorecard.json](baseline-scorecard.json)
**Independent regrade:** [baseline-independent-codex.md](regrades/baseline-independent-codex.md)
**Batch 1:** [fix-batch-1.md](fix-batch-1.md) · [fix-verified-scorecard.json](fix-verified-scorecard.json) · [independent live regrade](regrades/fix-batch-1-independent.md) (**6 / 7 / 6 / 8**)
**Batch 2:** [fix-batch-2.md](fix-batch-2.md) · [fix-batch-2-scorecard.json](fix-batch-2-scorecard.json) · [independent live regrade](regrades/fix-batch-2-independent.md) (**8 / 8 / 7 / 8**)

## Scope and build

- Revision `ed4f247db31cf1bde9e36660745514dfdc2548fe` plus existing working-tree changes.
- Local frontend `http://127.0.0.1:5174` proxying to the isolated QA backend on port 8002.
- Synthetic non-admin learner and synthetic certification documents only. No production data, real institutional documents, real emails, external submissions, or credentials are included in the evidence.
- Actual browser UI and configured `default-llm-large`; assistant replies were not scripted or substituted.
- Existing working-tree changes were preserved. The audit changed QA materials only.

## Evidence labels

- **Live:** real model and rendered browser interaction, with stream, tool record, screenshot, and persisted result.
- **Runner-assisted:** real product API/state used to construct a required configuration, then rendered and checked. The baseline and batch-1 Advanced Nodes and Output & Delivery configurations are in this category. Batch 2 authors those configurations through ordinary chat instead.
- **Fixture/substitute:** Chromium touch emulation, short viewport, and CDP page-scale substitution. These are not real-phone or native-browser-zoom evidence.
- **Code-read:** used only to explain or bound an observed result, not to award visual points.
- **Runner error:** locator, timeout, or evidence-runner mistakes are not product findings when later rendered/persisted evidence succeeds.

## Final persisted outcome

| Program | Result |
| --- | --- |
| Vandalizer Essentials | 3/3 modules, 450 XP, certified; PDF inspected |
| Vandalizer Architect | 8/8 modules, 1,875 XP, certified; PDF inspected |

Current batch-2 progress: [`live/CERT-progress-ai_literacy-fix-batch-2-final-desktop-1440x900/run-report.json`](live/CERT-progress-ai_literacy-fix-batch-2-final-desktop-1440x900/run-report.json). Output & Delivery has one star in this run.

## Key evidence

| Topic | Evidence |
| --- | --- |
| First Essentials launch | `live/CERT-essentials-start-baseline-desktop-1440x900/` |
| AI Literacy lessons, answer substitution, and 75/125 XP contradiction | `live/CERT-reflective-module-ai_literacy-baseline-desktop-1440x900/` |
| Foundations lab and extraction | `live/CERT-foundations-foundations-baseline-resume-desktop-1440x900/` |
| Thinking in Workflows | `live/CERT-reflective-module-process_mapping-baseline-resume-desktop-1440x900/` |
| Workflow Design reflection failure and exact-key recovery | `live/CERT-reflective-module-workflow_design-baseline-desktop-1440x900/`; `live/CERT-direct-save-reflection-workflow_design-baseline-desktop-1440x900/` |
| Extraction Engine | `live/CERT-extraction-engine-extraction_engine-baseline-desktop-1440x900/` |
| Multi-Step source-reconciled run and XP contradiction | `live/CERT-multi-step-multi_step-baseline-resume-desktop-1440x900/` |
| Advanced Nodes editor state and invented reflection gate | `live/CERT-advanced-nodes-advanced_nodes-baseline-desktop-1440x900/` |
| Output & Delivery | `live/CERT-output-delivery-output_delivery-baseline-desktop-1440x900/` |
| Guided verification and Validation & QA | `live/CERT-validation-qa-validation_qa-baseline-desktop-1440x900/` |
| Initial Batch failure and exact-three recovery | `live/CERT-batch-processing-batch_processing-baseline-desktop-1440x900/`; `live/CERT-batch-run-batch_processing-exact-three-desktop-1440x900/` |
| Governance sharing guidance, pointer failure, wizard, and completion | `live/CERT-governance-governance-baseline-desktop-1440x900/`; `live/CERT-governance-governance-baseline-keyboard-share-desktop-1440x900/`; `live/CERT-check-finish-governance-scoped-completion-desktop-1440x900/` |
| Program switching | `live/CERT-switch-program-ai_literacy-baseline-desktop-1440x900/` |
| Essentials certificate | `live/CERT-certificate-essentials-baseline-desktop-1440x900/` (also retained at `live/CERT-certificate-ai_literacy-baseline-desktop-1440x900/`) |
| Architect certificate and 3/8-versus-all-8 screenshot | `live/CERT-certificate-architect-baseline-desktop-1440x900/` |
| Empty credential history | `live/CERT-progress-ai_literacy-credential-history-desktop-1440x900/` |
| Settled phone touch emulation | `live/CERT-responsive-ai_literacy-settled-touch-390x844/` |
| Settled short viewport | `live/CERT-responsive-ai_literacy-settled-desktop-720x450/` |
| 2× CDP page-scale substitution | `live/CERT-responsive-ai_literacy-page-scale-final-desktop-1440x900/` |
| Read-only cross-program check | `live/CERT-cross-program-ai_literacy-read-only-desktop-1440x900/` |

Each attempt directory contains a `run-report.json` and screenshots. Model turns have NDJSON streams. Downloaded certificates include the PDF, extracted text, and rendered PNG.

## Runner

QA-only Playwright runner: `frontend/scripts/certification-programs-qa.mjs`.

It requires a local synthetic credential JSON through `CERT_QA_CREDENTIALS`; credentials are never copied into run reports. Optional settings include `CERT_QA_BASE_URL` and `CERT_QA_CHROMIUM`.

Example shape (not a command with real credentials):

```bash
cd frontend
CERT_QA_CREDENTIALS=/secure/local/synthetic-learner.json \
  node scripts/certification-programs-qa.mjs \
  --probe=progress --program=architect --conversation=<conversation-id> --run-id=<run-id>
```

Useful probes include `essentials-start`, `reflective-module`, `foundations`, `extraction-engine`, `multi-step`, `advanced-nodes`, `output-delivery`, `validation-qa`, `batch-processing`, `governance`, `certificate`, `responsive`, `progress`, and `cross-program`. The runner records its working-tree status and labels page-scale evidence explicitly.

## Verification

- 399 frontend files / 3,081 tests passed.
- Frontend production build passed.
- 61 targeted backend tests passed, 3 skipped.
- 6 certification content/export checks passed; all 11 modules verified.
- `git diff --check` passed.

## Remaining coverage

No unfamiliar-RA observation, real phone/mobile Safari, native browser zoom, screen-reader session, complete mobile learner journey, model-variability matrix, failed/partial batch recovery, cross-user/team/revoked-access matrix, or generated CSV content inspection. These gaps receive no passing credit.
