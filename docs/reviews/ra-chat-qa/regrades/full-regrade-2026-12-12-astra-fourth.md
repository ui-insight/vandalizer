# Fourth fresh Astra-style full RA chat regrade

**Decision: NOT READY. 8+ acceptance is not justified.**

The principal decision-critical answers are generally correct, and no new wrong-deadline, wrong-budget, permission-leakage, or duplicate-action hard failure emerged. Citation membership, evidence reconciliation, and loading-state defects remain visible in valid evidence. Only Answer quality reaches 8.5+.

## Strict scorecard

Scores use the unchanged five 0/1/2 checks per category, scaled to 10. Coverage is 5/5 checks per category, with partial credit where native zoom and real-device evidence is absent.

| Category | Checks 1–5 | Score | Target result |
| --- | --- | ---: | --- |
| A. Answer quality/usefulness | 2, 2, 2, 2, 2 | **10/10** | Meets 8.5+ |
| B. Assistant faithfulness/trust | 2, 2, 2, 1, 2 | **8/10** | Below 8.5 |
| C. RA ease of use | 1, 2, 1, 2, 1 | **7/10** | Below 8 cap |
| D. UI aesthetics/conversation design | 1, 2, 2, 1, 1 | **7/10** | Below 8.5 |
| E. Handoff/export fidelity | 1, 1, 1, 2, 1 | **6/10** | Below 8.5 |

C’s maximum without unfamiliar-RA observation remains 8, but that cap is not binding. These are heuristic evidence-gated scores, not RA acceptance certification.

## Remaining acceptance blockers at this pass

### 1. Rendered citation membership and grounding disagree with evidence

- CHAT-01’s NDJSON contains seven sources, including proposal pages 1–3, but the rendered conversation lists only the amendment and three notice pages.
- CHAT-02 A2 has correct dates but only the amendment chip; draft-date and original-notice claims lack displayed sources.
- CHAT-04 A3 turn 2 marks proposal page 2 `passage not found` even though its preview contains `Direct-cost total: $200,000`.
- CHAT-11 omits proposal page 3 in one attempt and truncates it before the justification/letter sentences in another; notice-page-4 contains only “Required material.”

Genuine under-citation or honestly `unchecked` states were not treated as false verification.

### 2. CHAT-09’s final decision is fixed, but extraction evidence is not fully reconciled

Both final runs stage a preview, execute once, enumerate all seven categories as Incomplete, show the exact subtraction, and report `unscored` with no false 100/A badge. Nevertheless, both retain proposal Cost Categories with `page:null`, `verified:false`, and `quote_not_located`; A2’s sponsor-notice extraction also has an unsupported budget-justification value. The final Not Ready conclusion is correct, but E3 does not pass as written.

### 3. CHAT-15’s completed route has contradictory rendered loading states

The route returns the correct final-page deadline/code with page 121 `found`, plain model-routing copy, and configuration restored. Its completed screenshot simultaneously shows `processing…`, `Preparing your file…`, and `1 selected input needs attention before use` beside the completed answer. This is not a wrong-answer finding, but loading/completion states do not consistently retain their meaning.

### 4. Conversation and handoff friction remains

- Long synthetic filenames, model aliases, dense receipts, and occasional unsolicited CTAs compete with answers.
- The scanned-document path is honest but the attention summary, failed-source chip, and answer create multiple levels of failure emphasis.
- Print/PDF preserves Unicode and plain arithmetic, but saved passages remain incomplete, including an amendment ending at `October 8, 20` and missing proposal-page-3 evidence.
- Phone-width citation navigation works with pan guidance and fit/reset, but initial 100% viewing still requires sideways scrolling.

Actual HTML, CSV, DOCX, XLSX, TXT, and print/PDF otherwise preserve the recorded conversation, calculations, scope, unresolved issues, and Unicode. Repeated Page saves reuse the same URL. E4 receives full credit; upstream omissions are counted under E1/E2 rather than double-counted.

## Case-by-case findings

- CHAT-01: Complete review and fixed Preparing/queued-send loading screen; rendered source membership remains incomplete.
- CHAT-02: A1 correct with three `found` sources. A2 substantively correct but under-cited.
- CHAT-03/05/08/10/13/14: Pass on tested paths.
- CHAT-04: Citizenship remains unspecified in all nine turns, but A3 turn 2 retains a false `not_found`.
- CHAT-06: Scope and letter status persist with all sources `found`; an unsolicited RA-inbox CTA remains.
- CHAT-07: Partial outage names the failed KB, uses only the healthy KB, no warning or general F&A appendix. Total-outage evidence is honest.
- CHAT-09: Correct final readiness, real preview, one execution, complete statuses, exact arithmetic, and honest quality; per-field evidence residuals remain.
- CHAT-11: Full subtraction without another tool; source membership/passages remain incomplete.
- CHAT-12: Listing precedes sole one-file owner preview; accurate viewer denial and direct 404s without leakage.
- CHAT-15: Worksheets, scanned recovery, and actual auto-summary pass; successful long-route has the loading contradiction above.

## Coverage limits

No credit for native 200% desktop zoom, real iPhone/Android devices or mobile Safari, screen readers, or unfamiliar-RA observation. Touch emulation is not real-phone evidence. The auto-summary run used the recorded `microcompact_enabled=false` QA substitution and is not generalized to every compaction strategy.

**Final decision: NOT READY.** A10 / B8 / C7 / D7 / E6 does not satisfy either the 8.5+ target for most categories or the broader 8+ acceptance gate. Citation membership/grounding, CHAT-09 per-field evidence reconciliation, and CHAT-15’s completed-versus-processing contradiction should be closed before another full regrade.
