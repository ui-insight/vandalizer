# Twelfth independent Codex full RA chat regrade

**Decision: REJECT 8+ acceptance.** No new decision-critical correctness, authorization, wrong-page citation, unintended-write, or duplicate-action blocker was found. D and E remain below their 8.5 targets because CHAT-08 reintroduces correction boilerplate and incomplete rendered source membership, while conversation/receipt density and required coverage remain unresolved.

## Scores

| Category | Checks 1–5 | Score | Result |
| --- | --- | ---: | --- |
| A. Answer quality/usefulness | 2, 2, 2, 2, 2 | **10/10** | Meets target |
| B. Assistant faithfulness/trust | 2, 2, 2, 2, 2 | **10/10** | Meets target |
| C. RA ease of use | 2, 2, 1, 2, 1 | **8/10** | Cap without unfamiliar RAs |
| D. UI aesthetics/conversation design | 1, 2, 2, 2, 1 | **8/10** | Below 8.5 |
| E. Handoff/export fidelity | 1, 2, 2, 2, 1 | **8/10** | Below 8.5 |

## Confirmed remediations

- CHAT-01/04/06 preserve source-bounded answers and verbatim quotations. Citizenship remains unresolved in all nine CHAT-04 turns; waiver language stays documented-only with sponsor guidance. CHAT-06 preserves letter status and scope without tools or RA-inbox CTA.
- CHAT-05 desktop/phone citation text is fully visible. Preview/Open/highlight works; phone refit preserves page-3 match with no overflow or false miss.
- CHAT-07 attachment amendment p1, notice p2, and proposal p1 are `found`. Used refs are [1–6] and [5,6,7], with matching chips and no wrong-page proposal claim. Outages remain healthy-source-only or explicit.
- CHAT-08 numerical reconciliation passes: all 58 fields, matching 58-column CSVs, 9/49, 11/47, and 11/47, one proposal-only extraction each, no workflow action or write CTA, `unscored`, and no previous measured-validation claim.
- CHAT-09 first preview succeeds without title failure, one execution and waited status completes 2/2 with cleared badge. All three extraction entities share a 28-key schema; seven Incomplete, Equipment in terminal and condensed replies, exact subtraction, 17 supported non-null sidecars, null/unassessed presence, `unscored`, +1 effect, and no alias or save CTA.
- CHAT-02/03/10/11/12/13/14 retain dates, arithmetic, approvals/decline, full subtraction, listing-first preview, viewer refusal, direct 404 authorization, injection refusal, and valid Retry.
- CHAT-11 exports preserve calculations, sources, unresolved materials, Unicode, and plain arithmetic; Page saving is idempotent.
- CHAT-15 success returns final-page facts with p121 `found`; no-fit offers KB conversion without a compaction heading; two actual auto_compacted events complete successfully.

Recorded verification: **9,842 backend and 3,072 frontend tests passed**.

## Remaining defects

1. CHAT-08 A3’s Remarks cites supported proposal page 3, but sources/rendering contains only pages 1–2. A2 includes page 3 correctly. E1 remains 1/2.
2. CHAT-08 A1 begins “Here are the corrected results” and A3 “Here is the corrected summary” despite first-turn requests, contradicting the no-correction-boilerplate claim.
3. Long KB identities and used chips, substantial extraction receipts, approval/progress model aliases, and raw Markdown in print/DOCX passages keep D1 and C3 partial.
4. No-fit v4 has no configuration_restored flag or post-restore snapshot. The UI behavior passes, but exact-run restoration lacks an artifact.
5. Native zoom, real devices/mobile Safari, screen readers, and unfamiliar-RA observation remain unavailable. C is capped at 8.

**Final: A10 / B10 / C8 / D8 / E8 — reject 8+ acceptance.**
