# Tenth independent Codex full RA chat regrade

**Decision: REJECT 8+ acceptance.** Answer quality and faithfulness meet target, and C reaches its maximum permitted score. D remains below 8.5, and E remains below target because the primary CHAT-07 attachment contains a false `not_found` state and the phone citation path still has initial visibility/overflow defects.

## Scores

| Category | Checks 1–5 | Score | Result |
| --- | --- | ---: | --- |
| A. Answer quality/usefulness | 2, 2, 2, 2, 2 | **10/10** | Meets target |
| B. Assistant faithfulness/trust | 2, 2, 2, 2, 2 | **10/10** | Meets target |
| C. RA ease of use | 2, 2, 1, 2, 1 | **8/10** | Cap without unfamiliar RAs |
| D. UI aesthetics/conversation design | 1, 2, 2, 2, 1 | **8/10** | Below 8.5 |
| E. Handoff/export fidelity | 1, 1, 2, 2, 1 | **7/10** | Below target |

Citation metadata defects are scored under E rather than double-counted under B.

## Confirmed remediations

- CHAT-01 has complete deadlines, budget findings, missing materials, correct arithmetic, documented-only waiver language, and exact quotations.
- All nine CHAT-04 turns preserve citizenship uncertainty, reject silence-as-eligibility, use documented-only waiver language, request sponsor guidance, and have `found` sources without external additions.
- CHAT-05 has exact quotations and working Preview/Open/highlight. Portrait refit reaches 51%, preserves the match, has no false miss, and removes overflow.
- CHAT-06 preserves letter status and scope with verbatim quotations, no tools, altered ellipses, correction boilerplate, or RA-inbox CTA.
- CHAT-07 KB turn has `sources_used=[1,2,3,4,5,6]` and six used chips; the F&A turn uses refs 4–6. The proposal explanation is honestly bounded, and partial outage uses only the healthy KB.
- CHAT-08 reconciles 58 fields/CSVs at 9/49, 10/48, and 8/50 with no workflow action, correction boilerplate, or unsolicited CTA.
- CHAT-09 lists then previews once by UUID, executes once, calls status, completes 2/2, clears the badge, includes seven Incomplete categories and Equipment in terminal and condensed reply, shows exact subtraction, has valid 28-key schemas and honest `unscored`. All 17 non-null sidecars are supported; null presence fields are honestly unassessed.
- CHAT-02/03/10/11/12/13/14/15 retain their remediations. Exports preserve answers, sources, calculations, unresolved items, and Unicode; repeated Page saving reuses the same URL.

Recorded verification: **9,833 backend tests and 3,072 frontend tests passed**.

## Remaining defects

1. CHAT-07’s primary attachment run includes proposal page 1 with the exact internal-tracking-deadline passage but marks it `not_found` in the report, stream, and screenshot. The fact/page are correct, so this is not legitimate cross-document `unchecked`. E1 remains 1/2.
2. CHAT-05 still records `citation_text_fully_visible:false` and `horizontal_overflow:true` at initial 100%. The cited line is clipped and requires panning. Refit works, but initial reading prevents full E2 credit.
3. Long filenames across three KB identities and six used chips, substantial extraction receipts, multiple outage emphasis levels, and raw Markdown in saved/printed passages keep D1 and handoff polish below target.
4. Native zoom, real devices/mobile Safari, screen readers, and unfamiliar-RA observation remain unavailable. Invalid attempts receive no credit.

**Final: A10 / B10 / C8 / D8 / E7 — reject acceptance until the CHAT-07 grounding regression and residual D/E presentation targets are closed.**
