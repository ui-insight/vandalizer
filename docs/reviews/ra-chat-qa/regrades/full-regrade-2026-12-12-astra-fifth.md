# Fifth fresh Astra-style full RA chat regrade

**Decision: NOT READY. 8+ acceptance is not justified.**

The latest evidence closes CHAT-09 composite-field, CHAT-15 loading/citation, and actual-compaction defects. A decision-critical CHAT-04 eligibility error remains, and primary evidence contradicts the tracker for CHAT-01, CHAT-08, and CHAT-11.

## Scores

| Category | Checks 1–5 | Score |
| --- | --- | ---: |
| A. Answer quality/usefulness | 2, 2, 2, 1, 1 | **8/10** |
| B. Assistant faithfulness/trust | 2, 1, 2, 2, 1 | **8/10** |
| C. RA ease of use | 2, 2, 1, 2, 1 | **8/10** |
| D. UI aesthetics/conversation design | 1, 2, 2, 1, 1 | **7/10** |
| E. Handoff/export fidelity | 1, 1, 1, 2, 1 | **6/10** |

## Blocking and material findings

1. CHAT-04 comparative-grounding-final says “The sponsor notice does not require US citizenship” while quoting “This notice does not specify citizenship eligibility.” Missing evidence is not absence of a requirement.
2. CHAT-01’s report has seven sources, but its rendered conversation lists only the amendment and notice pages 2–4; proposal pages 1–3 are absent.
3. CHAT-04 A3 retains proposal page 2 `passage not found` although the page contains `Direct-cost total: $200,000`.
4. CHAT-11’s latest first turn contains only proposal page 3 despite direct-cost and sponsor-requirement claims; proposal page 2 and notice pages 3–4 are absent.
5. CHAT-08 A2 lists all 58 fields and nine populated values but concludes “9 fields were populated; 45 fields were not stated.” The correct unstated count is 49.

## Confirmed remediations

- CHAT-02 renders all three supporting pages separately as `found`.
- CHAT-03 preserves exact direct and indirect arithmetic across three attempts.
- CHAT-04 A1/A2 followup attempts preserve uncertainty; A3 retains the false grounding state above.
- CHAT-05 desktop/phone preview/Open/highlight works; phone panning remains a substitution, not real-device evidence.
- CHAT-06 retains scope and letter status; minor unsolicited RA-inbox offer remains.
- CHAT-07 page evidence and partial-outage scope are correct without unsupported warnings or general F&A appendix.
- CHAT-09 has real preview, one execution, seven Incomplete statuses, exact subtraction, honest `unscored`, and supported Cost Categories on page 2.
- CHAT-10/12/13/14 preserve approval, authorization, injection-refusal, and Retry behavior.
- CHAT-11 full subtraction and export behavior pass apart from first-turn source membership.
- CHAT-15 shows Ready, page 121 `found`, exact final-page facts, and actual auto-compaction without failures.

## Composite-fallback limitation

The live composite quote is genuine ordered field/value evidence and table markup is rejected. The one-line fallback nevertheless uses `quote.split()` after checking only for two colons; it does not validate every fragment as a labeled field/value pair. This is a code-read limitation, not an additional live failure.

## Coverage and verdict

Recorded verification is 9,780 backend and 3,071 frontend tests. Native zoom, real devices, screen readers, and unfamiliar-RA observation remain unavailable. Environment-invalid attempts are excluded.

**Final verdict: A8 / B8 / C8 / D7 / E6. NOT READY.** No category reaches 8.5+, and the CHAT-04 error independently blocks acceptance.
