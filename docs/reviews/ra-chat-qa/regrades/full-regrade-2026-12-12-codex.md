# Independent Codex full RA chat regrade — first pass

**Date:** 2026-12-12  
**Scope:** Unchanged rubric, baseline, current run reports/streams/screenshots, and downloaded exports, including December 12 CHAT-07, CHAT-11, CHAT-12, and CHAT-15 evidence. No files edited and no live calls or tests run.

## Decision

**Not ready for 8+ acceptance.** No category reached 8.5; C was 7/10 against its maximum possible 8 without unfamiliar-RA observation.

| Category | Check scores (0–2) | Score | Decision |
| --- | --- | ---: | --- |
| A. Answer quality/usefulness | 1, 1, 1, 2, 1 | **6/10** | Below 8.5 |
| B. Assistant faithfulness/trust | 1, 1, 2, 1, 1 | **6/10** | Below 8.5 |
| C. RA ease of use | 1, 2, 1, 2, 1 | **7/10** | Below target |
| D. UI aesthetics/conversation design | 1, 1, 2, 1, 1 | **6/10** | Below 8.5 |
| E. Handoff/export fidelity | 1, 2, 2, 1, 1 | **7/10** | Below 8.5 |

Coverage was 5/5 checks per category, but C5, D5, and E5 received only partial credit because native browser zoom remained untested. No unfamiliar-RA observation was claimed.

## Open blocking failure at this pass

CHAT-09 still produced unsupported readiness completions:

- Investigator Information was marked Complete while Co-PIs/roles/affiliations were missing.
- Budget compared the $250,000 total request with the $180,000 direct-cost cap instead of the $200,000 direct-cost base.
- Project Narrative was marked Complete although Abstract was null and the context only said a narrative was attached.

The named Sponsor & Program Identification fix worked and both status runs called `get_workflow_status` and executed once, but overall readiness was not trustworthy.

## Principal remaining deductions

- CHAT-01 required a fresh post-date-fix run because older responses had wrong countdowns and internal-date reassignment.
- Correct citation states varied across CHAT-01/02/06/07/11/15, including the successful long-document route’s exact final page marked `not_found`.
- CHAT-12’s owner pinned-extraction request stopped at “Shall I proceed?” with no real tool preview.
- CHAT-04 omitted sponsor-guidance next steps; the latest CHAT-11 follow-up omitted the actual subtraction.
- Long-document failure screens mixed a valid recovery error with contradictory compaction wording and multiple notices.
- Long synthetic filenames, model aliases, token-budget internals, dense receipts, truncated saved passages, and awkward tool-source names weakened handoff and reading sequence.

Invalid attempts were excluded: CHAT-04 429, unavailable-model CHAT-07, filename-locator CHAT-14, and failed page-scale/native-zoom experiments. Native 200% browser zoom, real phones/mobile Safari, screen readers, actual context compaction, and unfamiliar-RA sessions remained untested. Recorded test totals did not override rendered/transcript defects.
