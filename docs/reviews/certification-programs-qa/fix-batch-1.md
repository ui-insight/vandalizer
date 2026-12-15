# Fix verification — certification programs, batch 1

**Date:** 2026-12-14
**Baseline:** [2026-12-14-certification-programs-qa.md](../2026-12-14-certification-programs-qa.md)
**Status:** implementation, deterministic verification, and live regrade complete on documented paths
**Live scores:** **6 / 7 / 6 / 8** for UI/UX clarity, instruction effectiveness, ease/enjoyment, and presentation
**Scope:** CERT-01, CERT-02, CERT-03, CERT-04, CERT-06, CERT-07, plus carried-credit and historical-XP presentation fixes

This is a tested-path improvement, not full acceptance. API-assisted practical setup and the remaining gaps below are explicitly excluded from unassisted-chat claims. See [independent live regrade](regrades/fix-batch-1-independent.md).

## Live addendum

The initial provider attempts failed because the QA backend had been restarted with the wrong database and missing encryption configuration. After restoring the isolated database and provider configuration, live attempts completed.

- AI Literacy: exact free-form answers saved, named check passes, **125 XP** consistently before and after approval.
- Workflow Design: all four exact answers advance without invented keys or repeated questions; persisted at **175 XP**, next Extraction Engine.
- Extraction Engine: **200 XP** after an explicitly API-assisted 20-field template setup.
- Multi-Step Workflows: live workflow creation, approval, execution, and **175 XP** completion.
- Advanced Nodes: no reflection gate; parallel configuration inspected and **225 XP** awarded.
- Output & Delivery: real extraction-to-CSV configuration and execution, **275 XP**.
- Validation & QA: two guided-verification cases and a real validation run, **275 XP** at one star.
- Batch Processing: one three-document extraction, **275 XP**.
- Governance: examiner request returned HTTP 200; final module **325 XP** and Architect certified at **1,925 XP**.
- Unevaluated editor sharing and an isolated Library pointer activation pass are rendered in `live/CERT-sharing-ui-ai_literacy-fix-batch-1-r4-desktop-1440x900/`.

Final regression results: **1,685 backend tests** and **3,091 frontend tests** passed; production build succeeded. `git diff --check` passed.

The independent regrade keeps scores conservative because of recovery attempts, API-assisted setup, incorrect Governance guidance, inconsistent full-run pointer evidence, empty credential history, and missing fresh coverage for Foundations, Thinking in Workflows, generated CSV contents, native zoom, real phones, screen readers, and unfamiliar RAs.

## Implemented

### CERT-01 — exact learner answers

- Reflection saves are limited to the next unanswered key.
- The learner’s exact current free text is preserved, including punctuation and concern wording.
- Explicit option selection is supported without fuzzy substitution.
- Bulk saves require an exact learner-supplied keyed object; duplicated substrings and reconstructed history cannot ground answers.
- Unknown keys, blank answers, meaning reversals, out-of-order answers, and overwrites are rejected before storage.
- Chat merges incremental answers; the panel retains its intentional whole-form replacement behavior.
- Assessment completion timestamps are server-owned.

### CERT-02 — deterministic XP and progress

- Passing checks expose projected base XP, star bonus, total award, total-after, module count-after, and certification-after.
- Approval previews use those projections and fence on checked stars/attempt state.
- Confirmed receipts expose actual base/bonus breakdown and completed/total modules.
- Progress and module reads expose saved `xp_earned` and `xp_carried`.
- Narration validators retry contradictory claims and use a canonical fallback if needed. Failed checks and ambiguous multi-module/program turns are intentionally not rewritten.
- Completed cards distinguish actual earned XP, carried XP, and historical base-only XP.

### CERT-03 — incremental, non-repetitive reflections

- Saved answers and the exact next question/options are returned in the tool result.
- `CertReflectionCard` renders that saved state instead of relying on assistant memory.
- Saved questions advance once; no complete-object requirement remains.
- Frontend and backend contracts reject inconsistent saved-answer states.

### CERT-04 — operation-aware course flow

- Guided steps distinguish `legacy_reflection`, `legacy_practical`, and `selected_saved_outcomes`.
- Practical modules explicitly prohibit invented reflection questions.
- Named checks require `check_certification_module` for that module; combined check-and-complete requires both operations.
- Practical “no reflection questions” statements are not false positives.

### CERT-06 — sharing before evaluation

`WorkflowEditorPanel` renders `EditorShareCallout` independently of `gradeInfo`, so unevaluated workflows can ask an examiner to test them.

Rendered evidence: `live/CERT-sharing-ui-ai_literacy-fix-batch-1-r4-desktop-1440x900/unevaluated-editor-share.png` and `unevaluated-editor-share-wizard.png`.

### CERT-07 — reachable Library actions

Library rows now use separate name, last-used, and action tracks. Absolute action overlap and narrow negative margins were removed; coarse pointers keep actions visible.

Rendered evidence: `live/CERT-sharing-ui-ai_literacy-fix-batch-1-r4-desktop-1440x900/library-actions-open.png` and `library-share-wizard.png`. An ordinary pointer click opens the menu; no keyboard workaround was used.

## Independent review follow-ups

Two read-only code reviews were run. Their findings were addressed before final verification:

- duplicated/out-of-order reflection answers;
- false positives on “no reflection questions”;
- check-only completion of combined requests;
- failed-check, multi-program, current-total, and denominator narration;
- carried XP omitted from cards;
- caller-supplied assessment timestamps;
- missing cross-field validation.

Final independent result: **no release-blocking correctness issue remains in this batch**. Residual evidence limitation: narration checks are phrase-based and must still be exercised with fresh live models.

## Verification

| Check | Result |
| --- | --- |
| Full backend certification/chat suite | **1,682 passed** |
| Full frontend suite | **3,091 passed across 400 files** |
| Disposable MongoDB integration subset | **38 passed** |
| Focused backend review/contract tests | **136 passed** |
| Focused frontend card/sharing tests | **167 passed** |
| Frontend typecheck | Passed |
| Frontend production build | Passed |
| Backend Ruff on changed services | Passed |
| Frontend ESLint on changed components | No errors; two pre-existing hook warnings in `WorkflowEditorPanel.tsx` |
| QA runner syntax / `git diff --check` | Passed |

Real-agent scripted-model tests verify that a missing named check is retried into the correct tool and that stale XP narration is corrected from the projected result.

## Live-model status and next regrade

Provider probes failed before any tool call. No live-model score is assigned to this batch and the baseline remains **5 / 5 / 5 / 6** for UI/UX clarity, instruction effectiveness, ease/enjoyment, and presentation.

When the provider is available, run fresh AI Literacy, Workflow Design, Advanced Nodes, and final-program completion attempts. Mechanically assert:

1. one exact saved answer per turn with no re-asked question;
2. practical modules never introduce reflection questions;
3. named checks call the matching check tool;
4. every XP/base/bonus/module count agrees with the current payload before and after approval;
5. unevaluated sharing and Library actions work by pointer and keyboard;
6. fresh independent Codex and Astra regrades replace baseline scores only on the tested paths.
