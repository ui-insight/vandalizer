# Ninth fresh Astra-style full RA chat regrade

**Decision: NOT READY. 8+ acceptance is not justified.**

Primary evidence closes most eighth-pass failures, but two evidence-reconciliation defects remain, and conversation/responsive design still misses target.

## Scores

| Category | Checks 1–5 | Score | Result |
| --- | --- | ---: | --- |
| A. Answer quality/usefulness | 2, 2, 2, 2, 2 | **10/10** | Meets target |
| B. Assistant faithfulness/trust | 2, 1, 2, 2, 2 | **8/10** | Below 8.5 |
| C. RA ease of use | 2, 2, 1, 2, 1 | **8/10** | Cap without unfamiliar RAs |
| D. UI aesthetics/conversation design | 1, 2, 2, 1, 1 | **7/10** | Below target |
| E. Handoff/export fidelity | 1, 1, 1, 2, 1 | **6/10** | Below target |

## Remaining blockers

1. CHAT-09 sponsor-notice extraction sets Budget Justification Present to “Include a project narrative, an itemized budget, a budget justification and one signed community-partner letter.” Its sidecar marks that requirement sentence verified/value_supported/supported. This verifies a requirement, not attachment presence, and conflicts with the final checklist’s correct missing conclusion. The assistant’s condensed checklist also omits cost categories/Equipment although full terminal output includes them. B2/E3 affected.
2. CHAT-07’s KB turn emits sources_used with used_refs: [] and places all 12 sources under Searched but not used. The cited amendment and notice receive no used-source chips/Open path. The old wrong-page claim is gone, but used/unused membership and citation usability remain wrong. E1/E2 affected.

## Design and responsive failures

- CHAT-09 retains failed title-as-workflow-ID and noisy Running workflow · Retried receipt before the real preview.
- Long filenames, repeated three-KB chips, dense receipts, and model aliases compete with answers. Scanned failure and total outage retain multiple emphasis levels.
- CHAT-05 phone has citation_text_fully_visible:false and horizontal_overflow:true at initial 100%. Fit/reset and pan guidance work, but initial reading is not fully composed.
- Print/PDF preserves content and Unicode, but saved passages expose raw Markdown markers.

## Confirmed remediations

- CHAT-01/02/03 preserve dates, arithmetic, and source membership.
- All nine CHAT-04 turns preserve citizenship uncertainty, sponsor guidance, and documented-only waiver wording with `found` sources and no external additions.
- CHAT-05 source membership includes required pages with exact quotations and working interactions.
- CHAT-06 quotations are verbatim, with no tools or RA-inbox CTA.
- CHAT-07 outage handling names failed KBs and uses only healthy evidence.
- CHAT-08 reconciles 58 fields/CSVs at 9/49, 10/48, and 8/50 with no workflow action or correction boilerplate.
- CHAT-09 executes once, calls status, completes 2/2 with seven Incomplete categories, Equipment $0, exact subtraction, honest unscored, and cleared badge.
- CHAT-10/11/12/13/14/15 retain their approval, export, authorization, injection, Retry, routing, worksheet, and compaction remediations.

**Final: A10 / B8 / C8 / D7 / E6 — reject 8+ acceptance.** Reconcile CHAT-09 presence evidence and CHAT-07 used-source membership, and close D/E target failures.
