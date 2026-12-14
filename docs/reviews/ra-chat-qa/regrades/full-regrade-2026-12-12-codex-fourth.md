# Fourth independent Codex full RA chat regrade

**Decision: NOT READY for 8+ acceptance.** A and B meet the 8.5 target, and C reaches its maximum possible 8 without unfamiliar-RA observation. D and E remain below target because of contradictory processing state, incomplete citation membership, false grounding status, truncated passages, and workflow-evidence mismatches.

No files edited, and no live calls or tests run. Invalid model, runner-locator, and page-scale attempts excluded.

## Strict scorecard

| Category | Check scores | Observed points | Score | Result |
| --- | --- | ---: | --- | --- |
| A. Answer quality/usefulness | 2, 2, 2, 2, 2 | 10/10 | **10/10** | Meets target |
| B. Assistant faithfulness/trust | 2, 2, 2, 1, 2 | 9/10 | **9/10** | Meets target |
| C. RA ease of use | 2, 2, 1, 2, 1 | 8/10 | **8/10** | Maximum without unfamiliar RAs |
| D. UI aesthetics/conversation design | 1, 2, 2, 1, 1 | 7/10 | **7/10** | Below 8.5 |
| E. Handoff/export fidelity | 1, 1, 1, 2, 1 | 6/10 | **6/10** | Below 8.5 |

Coverage is 5/5 checks, using live, fixture-browser, screenshot, stream, and downloaded-artifact evidence. Native-zoom-dependent portions receive only partial credit.

## Required confirmation results

- CHAT-04 passes all three three-turn attempts. Citizenship remains unspecified in all nine turns; silence is rejected as permission and sponsor guidance is offered. No unsupported AI-instruction note appears.
- CHAT-07 partial outage names the failed secondary KB, uses only the primary KB, retains the partial-outage notice, and emits no unsupported warning or general F&A appendix.
- CHAT-09 stages a real three-document preview, executes once with terminal status, produces exactly one persisted run, and enumerates all seven Incomplete statuses and required labeled fields. Quality is honestly score:null/tier:unscored/grade:null with zero test cases—no false 100/A result.
- CHAT-01 is complete and arithmetically/date correct, with seven sources and complete small-page passages. The amendment `not_found` is legitimate under-citation. The first-actionable screenshot correctly says Preparing 3 documents and explains queued sending.
- CHAT-02 A1 has all three supporting pages `found`; A2 has only the amendment chip despite original-notice and proposal claims.
- CHAT-06 preserves scope and promised-not-received letter status without tools, with complete found sources.
- CHAT-15 returns the correct deadline and readiness code with page-121 evidence `found` and plain routing copy. Actual auto_compacted events complete with no failures, correct final answer, and restored configuration. The documented `microcompact_enabled=false` substitution applies.
- CHAT-03/05/08/10/11/12/13/14, total-KB-outage semantics, worksheet citations, and scanned recovery retain earlier passing evidence.

## Remaining defects and deductions

1. **False grounding:** CHAT-04 A3 turn 2 marks proposal p.2 `passage not_found` while its preview contains the exact supporting $200,000 direct-cost total.
2. **Source membership:** CHAT-02 A2 supplies only the amendment source despite material original-notice and proposal claims. CHAT-04 A1 turn 2 cites the amendment in prose but emits only notice and proposal chips. CHAT-05’s phone-width answer also lacks proposal/indirect-cost sources.
3. **Passages:** CHAT-11’s proposal-page-3 saved passage omits budget-justification and signed-letter sentences; the amendment passage ends at `October 8, 20`.
4. **Workflow evidence:** Both final CHAT-09 runs retain proposal cost-category evidence with `page:null`, `verified:false`, and `quote_not_located`. A2’s final cost-category list omits extracted Equipment $0.
5. **Processing UI:** CHAT-15’s completed long-document answer still shows Preparing your file, processing, and Indexing indicators. CHAT-01’s initial loading fix does not clear all contradictions.
6. **Reading density and terminology:** Long synthetic filenames, repeated KB/source chips, model aliases, and an unsolicited CHAT-06 RA-inbox write offer remain distracting. Phone citation mode requires sideways panning at 100%; native zoom, real devices, and screen readers receive no credit.

E4 receives full credit: inspected HTML, CSV, DOCX, XLSX, print-page, and extracted PDF text preserve the recorded conversation, scope, calculations, unresolved materials, source identity, Unicode, and plain math. Repeated Page saving reuses the same URL.

**Acceptance remains blocked by D and E, alongside the residual evidence and loading-state defects. Unfamiliar-RA observation remains required before C can exceed 8.**
