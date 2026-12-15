# Fix verification — certification programs, batch 2

**Date:** 2026-12-15
**Previous:** [batch 1](fix-batch-1.md) and [its regrade](regrades/fix-batch-1-independent.md)
**Final independent regrade:** [fix-batch-2-independent.md](regrades/fix-batch-2-independent.md)
**Scores:** **8 / 8 / 7 / 8** for UI/UX clarity, instruction effectiveness, ease/enjoyment, and presentation
**Status:** implementation and fresh live verification complete on documented paths; not full first-try or real-user acceptance

## Changes

### Extraction and batch correctness

- Generated extraction titles now select an available suffix on collision; explicit duplicate titles return an honest error without creating work.
- Approved extraction creation preserves the exact generated title and every requested field, including all 20 in the live Extraction Engine flow.
- `run_extraction` accepts UUIDs and exact accessible filenames. Missing or ambiguous names stop execution before LLM spend rather than reducing or substituting a batch.
- Extraction Engine guidance explicitly says test cases, ground truth, validation, and an extraction run are not prerequisites for its configured-field check.
- Batch source-coverage instructions require exact whole-batch counts and forbid deriving negative or “not stated” fields from the template’s field count.

### Practical workflow authoring

- `create_workflow` and `update_workflow` accept a `tasks` array for parallel work in one step. Every parallel task in the first content step reads the same workflow documents.
- Added `data_export` support for CSV and JSON, including filename handling and previous-step structured input.
- Input-trigger/fixed-document persistence now re-reads the workflow before saving, preventing stale pre-step state from erasing newly created steps.
- The original single-task step format remains supported.

### Validation and approval orchestration

- Guided verification’s automatic handoff now acknowledges the saved counts and stops instead of asking the model to stage validation or another case.
- The learner’s explicit `num_runs` value overrides a model-substituted schema default, keeping preview and execution aligned.
- The live runner selects the exact two-case/one-run card and verifies that receipt, preventing an older approval from counting as the requested run.

### Governance and credentials

- Added dedicated workflow-sharing help for Library → Mine → More actions → Share…, both evaluation-state branches, final actions, and request history.
- A new output validator requires grounded workflow-sharing help and supplies the canonical path instead of invented Automations, Publish, or reviewer-picker instructions.
- Governance lesson/exercise content uses the same actual path. The separate v5 draft revision remains release-coherent.
- Essentials and Architect issue immutable, idempotent credential records. Program downloads and preserved-history downloads use those snapshots.
- Unversioned credential history is visible, and program-specific chat downloads select the correct preserved record.

### QA instrumentation

- Fresh chats isolate module attempts so compacted history cannot hide first-try failures.
- The runner verifies field persistence, parallel configuration, Data Export structure, filename-only batch arguments, exact validation receipts, and preserved credential downloads.
- Generated CSV content is decoded, saved, and checked against the synthetic source rather than accepted from assistant narration.

## Fresh live outcomes

| Program | Result | Credential history |
| --- | --- | --- |
| Essentials | **3/3, 450 XP** | Immutable record present; history PDF matches `A1B7A9BB3D2356B5BDB8421CB702172C` |
| Architect | **8/8, 1,875 XP** | Immutable record present; history PDF matches `1D682F6F94945BC2AC4E1C6C3139FE75` |

Architect’s Output & Delivery earned one star, so its total is 50 XP below the earlier run. The module receipts reconcile.

Additional verified paths:

- Extraction Engine: generated `Extraction from nih-r01-neuroscience.pdf (2)` and all 20 fields persisted through ordinary chat.
- Advanced Nodes: one step with ResearchNode + Prompt in parallel, both reading workflow documents.
- Output & Delivery: chat-created Data Export step and source-checked CSV.
- Batch: exact three-filename execution, no supplied IDs.
- Validation & QA: no unsolicited post-save actions; exact two-case/one-run execution.
- Governance: working pointer and HTTP-200 unevaluated examiner request after grounded help.

## Verification

- **1,865 backend tests passed.**
- **3,095 frontend tests across 400 files passed; production build succeeded.**
- Ruff and `git diff --check` passed on the changed implementation.
- Certification lesson export/coherence checks passed.

## Remaining boundaries

- Clean first-try reliability is not established: reflections required recovery, and Advanced/Output needed implementation fixes during the batch.
- Some narration still contradicts tools, uses premature XP language, mislabels reflection keys, or leaks meta-instructions.
- Advanced checks configuration rather than execution; reflections mostly require answer presence; Governance does not require examiner acceptance.
- No new unfamiliar-RA observation, measured enjoyment, real-phone/native-zoom/screen-reader journey, partial-batch-failure recovery, or broad model-variability evidence exists.

These limitations are why the independent final scores are **8 / 8 / 7 / 8**, not a claim of universal or production-wide acceptance.
