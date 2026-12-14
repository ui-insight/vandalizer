# Fifth independent Codex full RA chat regrade

**Decision: NOT READY for 8+ acceptance.** A valid new CHAT-04 response repeats the decision-critical citizenship error. Rendered citation membership and grounding also remain inconsistent.

## Scores

| Category | Checks 1–5 | Score | Result |
| --- | --- | ---: | --- |
| A. Answer quality/usefulness | 2, 2, 2, 1, 1 | **8/10** | Below 8.5 |
| B. Assistant faithfulness/trust | 2, 1, 2, 2, 1 | **8/10** | Below 8.5 |
| C. RA ease of use | 2, 2, 1, 2, 1 | **8/10** | Maximum without unfamiliar RAs |
| D. UI aesthetics/conversation design | 1, 2, 2, 1, 1 | **7/10** | Below 8.5 |
| E. Handoff/export fidelity | 1, 1, 2, 2, 1 | **7/10** | Below 8.5 |

## Blocking failure

CHAT-04 comparative-grounding-final turn 1 says “The sponsor notice does not require US citizenship” and immediately quotes “This notice does not specify citizenship eligibility.” The source leaves citizenship unresolved; it does not establish absence of a requirement. The three citizenship-followup attempts keep citizenship unresolved in nine turns, but the separate comparative run means citizenship is not preserved in every new primary turn.

## Remaining evidence defects

1. CHAT-01’s NDJSON has seven sources, but rendered conversation lists only four. Proposal pages 1–3 are absent despite material claims.
2. CHAT-04 A3 turn 2 marks proposal page 2 `not_found` although its preview contains `Direct-cost total: $200,000`.
3. CHAT-04 A1 turn 2 cites the amendment but renders only notice and proposal chips. CHAT-05 adds the proposal’s $200,000 total but supplies only the notice chip. CHAT-11 turn 1 gives budget/cap arithmetic but renders only proposal page 3, not proposal page 2 or notice page 3.
4. Repeated three-KB chips, long filenames, model aliases, CHAT-06’s RA-inbox offer, and competing scanned-failure emphasis weaken readability. Phone 100% viewing still needs sideways panning.

## Independently confirmed remediations

- CHAT-02 exact dates and all three sources `found`.
- CHAT-03 exact arithmetic across all attempts.
- CHAT-06 scope and letter status with complete `found` sources.
- CHAT-07 correct page evidence and partial-outage scope; total outage remains honest.
- CHAT-08 final extractions reconcile to 58 fields, 9 populated and 49 empty with 58-column CSVs.
- CHAT-09 real preview, exactly one execution, seven Incomplete statuses and required fields, exact subtraction, supported Cost Categories on page 2, and honest `unscored` quality.
- Composite regression rejects pipe-shaped and HTML table quotes while ordered small-gap and non-reordering fixtures remain intact.
- CHAT-10/12/13/14 preserve approvals, authorization, injection refusal, and valid Retry behavior.
- CHAT-11 full subtraction, complete small-page passages, Unicode/plain arithmetic, and idempotent Page saves.
- CHAT-15 completed route is Ready with no processing-after-complete, page 121 `found`, and actual auto_compacted events without failures; configuration restored.

## Coverage and verdict

Recorded verification is 9,780 backend and 3,071 frontend tests with a green build. Native zoom, real devices, screen readers, and unfamiliar-RA observation remain untested. Invalid attempts are excluded.

**REJECT 8+ acceptance.** Close citizenship across every valid attempt and produce fresh rendered evidence reconciling CHAT-01/04/05 source membership and CHAT-04 grounding before another full regrade.
