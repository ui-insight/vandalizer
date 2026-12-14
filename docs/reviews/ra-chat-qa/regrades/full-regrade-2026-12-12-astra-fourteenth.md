# Fourteenth fresh Astra-style full RA chat regrade

**Decision: NOT READY. 8+ acceptance is not justified under the unchanged rubric.** Primary evidence contradicts the fourteenth addendum on CHAT-11. The latest formatted-handoff run reruns a tool despite an explicit prohibition, omits the requested direct-cost subtraction, and still prints raw Markdown markers. Conversation design remains below target.

## Scores

| Category | Checks 1–5 | Score | Result |
| --- | --- | ---: | --- |
| A. Answer quality/usefulness | 1, 2, 1, 2, 2 | **8/10** | Below 8.5 |
| B. Assistant faithfulness/trust | 1, 2, 1, 2, 2 | **8/10** | Below 8.5 |
| C. RA ease of use | 2, 2, 1, 2, 1 | **8/10** | Cap without unfamiliar RAs |
| D. UI aesthetics/conversation design | 1, 2, 2, 1, 1 | **7/10** | Below target |
| E. Handoff/export fidelity | 2, 2, 2, 2, 1 | **9/10** | Meets target; coverage partial |

## Acceptance blockers

1. CHAT-11 turn 2 explicitly prohibits another tool but calls `calculate` twice for indirect-cost calculations. The follow-up does not show `$200,000 − $180,000 = $20,000`; it describes subtraction and adds optional calculations. Earlier correct runs do not prove stability. A1/A3 and B1/B3 reduced.
2. DOCX has zero raw `**` markers and real bold runs; HTML uses `<strong>`. Print/PDF and `print-page.png` still show `Saved passage: **FICTIONAL QA MATERIAL…**`. Content and Unicode survive, so this is principally a D4 presentation failure.
3. CHAT-15 successful-route screenshot still names both model aliases. Current generic routing code has no fresh rendered route-success artifact; this is an evidence gap preventing full presentation credit.
4. Extraction/workflow receipts remain substantial, scanned failure has competing emphasis, workflow progress exposes model metadata, and initial phone viewing requires panning with small 51% refit. Native zoom and real-device evidence remain absent. D1/D4/D5 remain partial.

## Confirmed remediations

- CHAT-01–03 preserve exact dates, sources, quotations, overage, and submitted-base indirect compliance.
- All nine CHAT-04 turns preserve citizenship uncertainty and documented-only waiver language with sponsor guidance and `found` sources.
- CHAT-05 citation status is visible; Preview/Open/highlight works; refit preserves page-3 match with no overflow or false miss.
- CHAT-06 preserves letter status and scope with verbatim quotations, `found` sources, no tools, and no RA-inbox CTA.
- CHAT-07 has `found` attachments, used refs [1–6] and [4,5,6], two semantic `3 KBs` groups, full source identity, 25% sponsor cap, unresolved negotiated rate, and no DHHS claim. Partial outage uses healthy evidence only.
- CHAT-08 has 58 fields at 10/48 in all three, matching tool entities and 58-column CSVs, supported populated sources, neutral prose, and no correction history, workflow action, validation overclaim, or CTA.
- CHAT-09 resolves title before preview, executes once, waits status, completes 2/2 with cleared badge and +1 effect. Seven Incomplete and Equipment in terminal/condensed summaries, exact subtraction, valid 28-key schemas, supported non-null sidecars, null/unassessed presence, `unscored`, and alias-free approval/prose.
- CHAT-10/12/13/14 retain approvals, project authorization, injection refusal, and valid Retry behavior.
- CHAT-15 returns page-121 facts; no-fit offers KB conversion without compaction claim; restoration is independently readable; two actual auto_compacted events succeed.

Recorded verification: **9,849 backend and 3,074 frontend tests passed**; not rerun during this review. Environment-invalid attempts receive no product credit or penalty.

**Final: A8 / B8 / C8 / D7 / E9.** CHAT-11 regresses a prior behavioral remediation, D remains below target, and native-zoom, real-device/mobile-Safari, screen-reader, and unfamiliar-RA evidence is still missing.
