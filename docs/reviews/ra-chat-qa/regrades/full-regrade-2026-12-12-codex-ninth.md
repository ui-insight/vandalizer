# Ninth independent Codex full RA chat regrade

**Decision: REJECT 8+ acceptance.** Answer correctness and faithfulness meet target, and C reaches its maximum permitted score. D and E remain below 8.5 because of rendered citation-membership, phone-preview, and conversation-density defects.

## Scores

| Category | Checks 1–5 | Score | Result |
| --- | --- | ---: | --- |
| A. Answer quality/usefulness | 2, 2, 2, 2, 2 | **10/10** | Meets target |
| B. Assistant faithfulness/trust | 1, 2, 2, 2, 2 | **9/10** | Meets target |
| C. RA ease of use | 2, 2, 1, 2, 1 | **8/10** | Cap without unfamiliar RAs |
| D. UI aesthetics/conversation design | 1, 2, 2, 2, 1 | **8/10** | Below 8.5 |
| E. Handoff/export fidelity | 1, 1, 2, 2, 1 | **7/10** | Below 8.5 |

B1 remains partial because CHAT-09 initially calls run_workflow with the workflow title, receives not found, then lists workflows and retries with UUID. It recovers without unintended execution, but the failed call and retry receipt remain.

## Confirmed remediations

- CHAT-01 has correct deadlines, direct overage, submitted-base indirect compliance, missing materials, and documented-only waiver language.
- All nine CHAT-04 turns preserve citizenship uncertainty, sponsor guidance, and documented-only waiver wording. Sources are `found`, with no warnings or external additions.
- CHAT-01/04/05/06 quotations match the fixtures. CHAT-06 has no ellipsis-altered quotations, tools, or RA-inbox CTA.
- CHAT-05 desktop/phone source membership and Preview/Open/highlight work subject to residual phone defects.
- CHAT-07 attachment cites proposal page 1 `found`; KB honestly reports the proposal date unestablished. Partial outage uses only the healthy KB.
- CHAT-08 reconciles all three runs: 9/49, 10/48, 8/50 populated/empty across 58 rows and matching 58-column CSVs. No workflow action or correction boilerplate.
- CHAT-09 executes once, calls get_workflow_status(wait=true), completes 2/2, enumerates seven Incomplete categories and Equipment $0, shows exact subtraction, has valid fields and 18 supported sidecars, honest unscored, and clears the running badge.
- CHAT-02/03/10/11/12/13/14/15 retain their remediations and export fidelity.

## Remaining defects

1. CHAT-07 inline citations support correct deadlines, but sources_used is [] and the rendered conversation shows only “Searched but not used (12).” Source membership and verification path are inconsistent.
2. CHAT-05 phone report records citation_text_fully_visible:false and horizontal_overflow:true at 100%. Pan/highlight work, but portrait refit shows “passage not matched — showing page 3” despite the source being `found` and previously highlighted.
3. CHAT-07 repeats long filenames and three KB identities; CHAT-08 places large tool receipts before the answer; CHAT-09 retains the failed title-as-ID retry and model-alias-heavy receipts. Correction boilerplate and unsolicited RA-inbox CTAs are gone, but the evidence path is not consistently quiet.
4. Native zoom, real devices/mobile Safari, screen readers, and unfamiliar-RA observation remain unavailable. Invalid attempts receive no credit.

**Final: A10 / B9 / C8 / D8 / E7 — REJECT 8+ acceptance.** No new wrong deadline, budget decision, citizenship/waiver inference, unintended execution, duplicate approval effect, or authorization leak was found; acceptance fails on D/E fidelity and presentation targets.
