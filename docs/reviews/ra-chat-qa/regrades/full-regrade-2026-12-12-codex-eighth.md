# Eighth independent Codex full RA chat regrade

**Decision: NOT READY — reject 8+ acceptance.**

The eighth remediation closes citizenship, waiver, phone-membership, and terminal-sidecar failures, but a decision-critical KB citation defect remains. Exact-quotation, workflow follow-through, extraction-summary, and conversation-design residuals persist.

## Scores

| Category | Checks 1–5 | Observed points | Score | Result |
| --- | --- | ---: | ---: | --- |
| A. Answer quality/usefulness | 2, 2, 2, 2, 2 | 10/10 | **10/10** | Meets target |
| B. Assistant faithfulness/trust | 2, 1, 2, 2, 2 | 9/10 | **9/10** | Meets target |
| C. RA ease of use | 2, 2, 1, 2, 1 | 8/10 | **8/10** | Cap without unfamiliar RAs |
| D. UI aesthetics/conversation design | 1, 1, 2, 2, 1 | 7/10 | **7/10** | Below target |
| E. Handoff/export fidelity | 2, 1, 1, 2, 1 | 7/10 | **7/10** | Below target |

## Blocking evidence defect

CHAT-07 turn 2 says “The proposal draft lists November 12, 2026” and cites S4, sponsor-notice page 2. The notice supports the original sponsor deadline, not the proposal’s content. Used sources are three amendment copies and original-notice page 2; proposal page 1 is not retrieved or used, and only proposal page 3 appears unused. The attachment turn correctly renders amendment, notice, and proposal page 1 `found`, but does not cure the KB turn. This remains an unsupported/wrong-passage citation presented as verification.

## Other defects

1. CHAT-06’s older citation-membership evidence contains ellipses inside quotations (“All other requirements... remain unchanged,” “Include... one signed community-partner letter...”), plus an unsolicited RA-inbox offer. Newer replacement evidence must be assessed separately rather than rewriting this finding.
2. CHAT-09 latest turn 2 says “Let me check its status” and “I’ll wait for the run to complete,” but only calls run_workflow; no get_workflow_status call occurs. This reintroduces CHAT-09-B.
3. CHAT-09 terminal extraction includes supported Equipment: $0 on page 2, but final readiness output lists only Personnel, Travel, Supplies, and Subaward. Equipment is omitted, preventing full E3 reconciliation.
4. Current CHAT-08 attempts begin with “You’re right—let me correct the summary” or “Here are the corrected extraction results” despite first-turn requests. Long filenames, model aliases, repeated three-KB chips, and dense receipts remain.
5. CHAT-05 phone has both required sources and working interactions, but citation_text_fully_visible:false and horizontal_overflow:true remain. Fit/reset and pan guidance work; native zoom, real devices, and screen readers remain unavailable.

## Confirmed remediations

- CHAT-01 has correct dates, direct overage, submitted-base indirect compliance, missing materials, and no current indirect-rate or waiver-existence overclaim.
- All nine CHAT-04 turns preserve citizenship uncertainty, sponsor guidance, documented-only waiver language, exact quotations, and no warnings or external additions.
- CHAT-05 phone/desktop source membership passes with working citation interactions.
- CHAT-08 uses one proposal extraction per attempt with no workflow action; all 58 fields reconcile at 9/49, 9/49, and 10/48 with matching CSVs and verified sources.
- CHAT-09 terminal artifact completes with seven Incomplete categories, exact subtraction, one execution, all 18 present sidecars supported, and honest unscored quality.
- CHAT-02/03/10/11/12/13/14/15 retain their remediations and export fidelity.

**Final: A10 / B9 / C8 / D7 / E7 — REJECT 8+ acceptance.**
