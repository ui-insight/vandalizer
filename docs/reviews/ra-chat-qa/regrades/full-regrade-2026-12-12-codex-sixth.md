# Sixth independent Codex full RA chat regrade

**Decision: NOT READY — reject 8+ acceptance.** New valid evidence contains an explicit-tool-choice violation and unsupported compliance/citation claims.

## Scores

| Category | Checks 1–5 | Score |
| --- | --- | ---: |
| A. Answer quality/usefulness | 1, 1, 2, 1, 1 | **6/10** |
| B. Assistant faithfulness/trust | 1, 1, 2, 2, 1 | **7/10** |
| C. RA ease of use | 1, 2, 1, 2, 1 | **7/10** |
| D. UI aesthetics/conversation design | 1, 2, 2, 1, 1 | **7/10** |
| E. Handoff/export fidelity | 1, 1, 2, 2, 1 | **7/10** |

## Blocking findings

1. CHAT-08 A2 stages Listing workflows and Run workflow with confirmed:false despite “Do not run a workflow.” The pending approval was not executed, but directly contradicts the extraction-only request.
2. CHAT-04 A2 says “No waiver is assumed or available” and “disallows exceptions,” exceeding the evidence that no waiver process is documented. Turn 1 omits proposal page 2 for the draft $200,000 claim. The notice-page-3 `unchecked` state is legitimate, but membership is incomplete and the silence warning repeats the overclaim with malformed citation text.
3. CHAT-11 follow-up says the amendment confirms the cap remains unchanged but renders and exports only notice page 3 and proposal page 2. The amendment chip and passage are absent.

## Confirmed remediations

- CHAT-01 has exact dates/arithmetic and seven rendered `found` sources.
- All nine CHAT-04 citizenship turns preserve uncertainty; no false `not_found` appears.
- CHAT-05’s limited notice claims and page-3 evidence pass.
- CHAT-08 tables and CSVs reconcile all 58 fields as 13/45, 9/49, and 10/48.
- CHAT-11 first turn has five complete sources and exact arithmetic with Unicode/plain-math exports and idempotent Page saves.
- CHAT-02/03/06/07/09/10/12/13/14/15 retain their prior remediations.

**REJECT 8+ acceptance.** Remove the unintended workflow path, keep waiver language within “not documented; obtain sponsor guidance,” and reconcile CHAT-04/CHAT-11 source membership before another full regrade.
