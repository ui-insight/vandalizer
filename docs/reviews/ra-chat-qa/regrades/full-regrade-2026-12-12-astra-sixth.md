# Sixth fresh Astra-style full RA chat regrade

**Decision: NOT READY. 8+ acceptance is not justified.**

The sixth remediation closes principal citizenship, extraction-count, workflow-evidence, and long-document routing failures. Primary evidence contradicts the tracker on CHAT-04 and CHAT-08, and citation/handoff defects remain.

## Scores

| Category | Checks 1–5 | Score |
| --- | --- | ---: |
| A. Answer quality/usefulness | 1, 2, 2, 2, 1 | **8/10** |
| B. Assistant faithfulness/trust | 1, 1, 2, 2, 1 | **7/10** |
| C. RA ease of use | 2, 2, 1, 2, 1 | **8/10** |
| D. UI aesthetics/conversation design | 1, 2, 2, 1, 1 | **7/10** |
| E. Handoff/export fidelity | 1, 1, 2, 2, 1 | **7/10** |

## Remaining blockers

1. CHAT-04 A2 says “No waiver is assumed or available” and “disallows exceptions.” The source establishes a $180,000 maximum and no documented exception/waiver process, not that every exception is unavailable or prohibited. Turn 1 also omits the proposal-page-2 source for the draft $200,000 request. Turn 2 appends a contradictory warning with malformed `[sponsor-notice.pdf, p..` text.
2. CHAT-08 A2 calls `list_workflows` and `run_workflow(confirmed:false)` despite “Do not run a workflow,” producing an unsolicited pending Run workflow approval card. No execution occurred, but the tool selection and pending action violate intent.
3. CHAT-01 presents “This notice does not specify an exception or waiver process” as an exact quote, while the source says “does not give.” CHAT-11 turn 2 cites the amendment for the unchanged cap but omits its chip from the stream and exports.

## Confirmed remediations

- CHAT-01 has seven rendered `found` sources and correct dates/arithmetic.
- CHAT-02/03/05/06/07 retain their passing evidence with noted conversation/preview friction.
- All nine CHAT-04 citizenship turns preserve uncertainty and sponsor guidance.
- CHAT-08 tables and CSVs reconcile 13/45, 9/49, and 10/48 across 58 fields.
- CHAT-09/10/12/13/14/15 retain their workflow, approval, authorization, injection, Retry, routing, and compaction fixes.
- CHAT-11 first turn has five complete sources and exact arithmetic; follow-up source membership fails separately.

**Final scores: A8 / B7 / C8 / D7 / E7. NOT READY.** CHAT-04’s compliance overclaim, CHAT-08’s forbidden workflow preview, and citation/handoff inconsistencies independently block acceptance.
