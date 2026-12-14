# Fourteenth independent Codex full RA chat regrade

**Decision: REJECT 8+ acceptance.** A valid new CHAT-11 run violates an explicit follow-up instruction and omits the requested overage equation. Handoff and presentation defects also remain. No files were edited; no live calls or tests were run. Invalid attempts were excluded.

## Scores

| Category | Checks 1–5 | Score | Result |
| --- | --- | ---: | --- |
| A. Answer quality/usefulness | 1, 2, 1, 2, 2 | **8/10** | Below 8.5 |
| B. Assistant faithfulness/trust | 1, 2, 1, 2, 2 | **8/10** | Below 8.5 |
| C. RA ease of use | 2, 2, 1, 2, 1 | **8/10** | Cap without unfamiliar RAs |
| D. UI aesthetics/conversation design | 1, 2, 2, 2, 1 | **8/10** | Below 8.5 |
| E. Handoff/export fidelity | 1, 2, 2, 1, 1 | **7/10** | Below 8.5 |

Recorded verification: **9,849 backend and 3,074 frontend tests passed**. Only C reaches its permitted target.

## Remaining defects

1. CHAT-11 turn 2 explicitly says not to run another tool, but the accepted response calls `calculate` twice. The calls appear in the stream, run report, rendered conversation, screenshot, and exports. B1/B3 reduced.
2. The same follow-up explains subtraction in words but omits `$200,000 − $180,000 = $20,000`, moving to optional indirect calculations instead. The equation appears only in turn 1. A1/A3 reduced.
3. Turn 1 says the amendment confirms the unchanged direct-cost cap, but sources contain only notice page 3 and proposal pages 2–3. No amendment chip/passage supports the claim. E1 remains partial.
4. DOCX passes the specific bold-marker requirement with real bold runs and no literal `**`, and Unicode is preserved. Print/PDF still contains literal `**`; DOCX/HTML retain raw `$$` and `\times`; XLSX preserves raw Markdown source text. E4 remains partial.
5. CHAT-15 successful-route evidence still names `openai/gpt-oss-120b` and `default-llm-large` rather than generic capacity wording. Long filenames and dense receipts remain outside CHAT-07. CHAT-07 full identity is preserved in records and the shared Preview/Open control is demonstrated in CHAT-05.
6. Native zoom, real devices/mobile Safari, screen readers, and unfamiliar-RA observation remain unavailable. C5/D5/E5 remain partial and C is capped at 8.

## Confirmed remediations

- CHAT-01 has correct deadlines, elapsed interval, overage, submitted-base indirect compliance, missing materials, and documented-only waiver treatment.
- All nine CHAT-04 turns preserve citizenship uncertainty and documented-only waiver wording with sponsor guidance and `found` sources.
- CHAT-05 desktop/phone citation text is fully visible; Preview/Open/highlight works; refit preserves page-3 match with no overflow or false miss.
- CHAT-06 preserves scope and letter status with verbatim quotations, `found` sources, no tools, and no RA-inbox CTA.
- CHAT-07 attachment sources are `found`; used refs are [1–6] and F&A [4,5,6]. Two semantic `3 KBs` groups replace six chips. The 25% cap is distinguished from the unstated negotiated rate with no DHHS addition. Partial outage uses healthy evidence only.
- CHAT-08 has 58 fields and 10/48 in all three, matching 58-column CSVs, supported sidecars, required sources, neutral prose, no workflow action, validation overclaim, or CTA.
- CHAT-09 resolves UUID before preview, executes once, waits status, completes 2/2 with cleared badge. Seven Incomplete and Equipment in terminal/condensed replies, exact equation, 28-key schemas, 16 supported non-null sidecars, two unassessed null presence sidecars, `unscored`, and alias-free approval/prose.
- CHAT-15 no-fit offers KB conversion without false compaction; restoration is independently readable. Successful routing preserves final-page facts; two auto_compacted events succeed.
- CHAT-02/03/10/12/13/14 retain dates, arithmetic, approvals/decline, project authorization, injection refusal, and valid Retry/Stop/switching behavior.

**Final: A8 / B8 / C8 / D8 / E7 — reject 8+ acceptance.** A fresh CHAT-11 run must honor the no-tool instruction and show the exact overage equation, with complete source membership and clean formatted handoff, before another full regrade.
