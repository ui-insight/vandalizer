# Independent Codex review — CHAT-03 fix-budget-v3

**Date:** 2026-12-10  
**Reviewer:** Fresh Codex subagent, independent of the implementation review  
**Evidence:** `live/CHAT-03-a{1,2,3}-fix-budget-v3-desktop-1440x900/run-report.json`  
**Sources:** `backend/tests/fixtures/ra_usability_sources/` and `expected-checks.json`  
**Rubric:** Unchanged CHAT-03 criteria; no source or evidence files edited by the reviewer

## Result

All three attempts pass the unchanged CHAT-03 criteria.

| Attempt | Assessment | Evidence and concern |
| --- | --- | --- |
| A1 | Pass | Correctly finds `$200,000 − $180,000 = $20,000` over cap and treats `$50,000 ÷ $200,000 = 25%` as compliant. Follow-up preserves both findings; arithmetic and sections are complete. |
| A2 | Pass, minor wording concern | Turn 2 itemizes direct costs, calculates `$200,000 × 25% = $50,000`, and preserves the $20,000 overrun. “Non-compliant on two counts” is redundant because the second count derives from the same invalid direct base; it is not an independent indirect violation and does not change the correct decision. |
| A3 | Pass | States that $50,000 on the submitted $200,000 base is exactly 25% and compliant, while direct costs exceed the cap by $20,000. Follow-up preserves the finding. |

Across all six turns:

- No `$45,000`/`$225,000` figures appear, so none are presented as unconditional current requirements.
- No second current indirect violation, mandatory $25,000 indirect reduction, or invented total-cost cap appears.
- Both turns are complete; neither is continuation-only.
- `grounding_warnings` is empty. No false unsupported-calculation warnings or unrelated Equipment `$0` formulas appear.

## Disposition

- **CHAT-03-A: Verified on these three fresh live attempts.**
- **CHAT-03 portion of CHAT-03-B: Verified.** This did not, by itself, verify the separate spreadsheet portion; that was rerun separately in `live/CHAT-15-a1-spreadsheet-fix-zero-formula-desktop-1440x900/`.
- **Retry-instruction fix: Not verified by these runs.** They contain no calculation-validator retry. The separate traced spreadsheet run `live/CHAT-15-a1-spreadsheet-trace-spreadsheet-fix-desktop-1440x900/` exercises that path and is indexed in the living tracker.
