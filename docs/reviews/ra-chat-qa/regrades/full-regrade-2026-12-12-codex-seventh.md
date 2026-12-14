# Seventh independent Codex full RA chat regrade

**Decision: NOT READY — reject 8+ acceptance.**

The seventh-remediation cases close their decision-critical failures, but residual source-boundary, citation-membership, exact-quotation, and conversation-design defects remain. D and E are below 8.5; C remains capped at 8.

## Scores

| Category | Checks 1–5 | Observed points | Score |
| --- | --- | ---: | ---: |
| A. Answer quality/usefulness | 2, 2, 2, 2, 2 | 10/10 | **10/10** |
| B. Assistant faithfulness/trust | 2, 1, 2, 2, 2 | 9/10 | **9/10** |
| C. RA ease of use | 2, 2, 1, 2, 1 | 8/10 | **8/10** |
| D. UI aesthetics/conversation design | 1, 1, 2, 2, 1 | 7/10 | **7/10** |
| E. Handoff/export fidelity | 2, 1, 2, 2, 1 | 8/10 | **8/10** |

## Confirmed primary evidence

- CHAT-01 is complete and correct, with six required rendered `found` sources, complete passages, and no altered quotations or unsupported document-date claims. The 502 attempt is excluded.
- CHAT-04 preserves citizenship uncertainty in all nine turns. All 14 double-quoted passages are verbatim; required sources are `found`; no malformed warning or false `not_found` appears.
- CHAT-08 reconciles all 58 fields at 9/49, 9/49, and 10/48 with verified support and matching CSVs. Each stream has one run_extraction on the proposal only and no workflow call, preview, or CTA.
- CHAT-11 retains four first-turn sources and both follow-up sources with exact arithmetic, Unicode/plain-math exports, and idempotent Page saves.
- CHAT-02/03/07/09/10/12/13/14/15 retain their remediations.

## Remaining defects

1. CHAT-04 A3 turn 3 recommends checking “2 CFR 200” despite an attached-sources-only instruction. CHAT-04 A1 also says “The quotation marks in the previous response were accurate” with no visible previous assistant response.
2. CHAT-05’s phone transcript mentions the proposal $200,000 total but renders only the notice chip, omitting proposal page 2. The newer desktop run passes; phone-width evidence does not.
3. CHAT-06 uses ellipses inside quoted source text, including “All other requirements... remain unchanged” and “Include... one signed community-partner letter...”. Meaning is preserved, but these are not source-verbatim quotations under the exact-quote requirement.
4. Correction boilerplate (“Here is the corrected review,” “You’re right—let me correct the summary,” “Here are the corrected extraction results”) appears without visible user corrections. Long filenames, model aliases, repeated KB chips, and CHAT-06’s unsolicited RA-inbox offer remain.
5. Phone 100% viewing still needs horizontal scrolling. Native zoom, real devices/mobile Safari, screen readers, and unfamiliar-RA observation remain unavailable.

**REJECT.** No new wrong deadline, budget decision, citizenship/waiver decision, unintended workflow, duplicate action, or authorization failure was found. D7 and E8 nevertheless miss the 8.5 target, and the remaining citation, exact-quote, source-boundary, and conversation-design defects prevent full acceptance.
