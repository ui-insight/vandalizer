# Sixteenth independent Codex full RA chat regrade

**Decision: REJECT 8+ acceptance.** A, B, and E meet their targets, and C reaches its permitted maximum. D remains below 8.5 because the accepted CHAT-09 run reintroduces unsupported correction framing and an unsolicited save offer. Long selected-KB identities also remain noisy.

## Scores

| Category | Checks 1–5 | Score | Result |
| --- | --- | ---: | --- |
| A. Answer quality/usefulness | 2, 2, 2, 2, 2 | **10/10** | Meets target |
| B. Assistant faithfulness/trust | 2, 2, 2, 2, 2 | **10/10** | Meets target |
| C. RA ease of use | 2, 2, 1, 2, 1 | **8/10** | Cap without unfamiliar RAs |
| D. UI aesthetics/conversation design | 1, 2, 2, 2, 1 | **8/10** | Below 8.5 |
| E. Handoff/export fidelity | 2, 2, 2, 2, 1 | **9/10** | Meets target |

## Remaining defects

1. CHAT-09 turn 2 says “Here is the corrected readiness review” without a requested correction and “Want me to save this full report to your folder?” despite the read-only presentation and prior no-write-CTA remediation. This appears in the run report and stream and contradicts the scorecard’s `unsolicited_save_cta:false`. D1 remains 1/2.
2. Three long selected-KB identities still occupy substantial space above CHAT-07 answers. Semantic source groups and collapsed receipts improve but do not eliminate density.
3. Native zoom, real devices/mobile Safari, and screen readers remain untested. No unfamiliar-RA observation exists, so C is capped at 8.

## Confirmed remediations

- CHAT-01–06 preserve exact dates, budget arithmetic, citizenship/waiver uncertainty, verbatim quotations, `found` sources, and working citation interactions.
- CHAT-07 has `found` attachments, used refs [1–6] and [4,5,6], two semantic `3 KBs` groups, no wrong-page proposal claim, 25% cap and unstated negotiated rate with no DHHS. Partial outage uses healthy evidence only.
- CHAT-08 has 58 fields and matching CSVs at 10/48, 9/49, and 10/48, supported populated evidence, neutral prose, collapsed A1/A2 receipts, and no workflow action, validation overclaim, or CTA.
- CHAT-09 resolves UUID before preview, executes once, waits status, completes 2/2 with cleared badge and +1 effect. Seven Incomplete and Equipment in terminal/condensed replies, exact equation, valid 28-key schemas, 17 supported non-null sidecars, two unassessed null presence sidecars, `unscored`, no model alias, and collapsed result. The prose defects above remain.
- CHAT-11 turn 2 has zero tools and exact equation; no unsupported amendment claim. DOCX/PDF have no raw `**`, `$$`, or `\times`, preserve Unicode, and use real bold runs. Page saving is idempotent.
- CHAT-15 success/privacy use generic wording with restored configuration. No-fit avoids false compaction; two auto_compacted events succeed.
- CHAT-02/03/10/12/13/14 retain dates/arithmetic, approvals, authorization, injection refusal, and valid Retry.

Recorded verification: **9,853 backend and 3,077 frontend tests passed**.

**Final: A10 / B10 / C8 / D8 / E9 — not ready for 8+ acceptance.**
