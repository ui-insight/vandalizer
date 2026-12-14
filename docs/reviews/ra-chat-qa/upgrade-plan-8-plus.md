# RA chat upgrade plan to 8+

**Status:** In progress; targeted fixes verified, full regrade pending  
**Baseline report:** [2026-12-10-ra-chat-qa.md](../2026-12-10-ra-chat-qa.md)  
**Baseline revision:** `801ec1ca` plus existing working-tree changes  
**Planning rule:** Fix existing behavior and subtract friction. No new assistant capabilities or decorative UI are required.

## Targets and non-negotiables

| Category | Baseline | Exit target | Required evidence |
| --- | ---: | ---: | --- |
| Answer quality and usefulness | 6.0 | **8.5+** | Every CHAT case addresses the actual request, preserves follow-up context, and offers a defensible next step without analytical overreach. |
| Assistant faithfulness and trust | 4.0 | **8.5+** | Correct first-turn tool/scope behavior, honest incomplete/failure states, no unsupported numbers or capabilities, and reliable exactly-once actions. |
| Ease of use for an RA | 5.0 | **8.0–8.5** | Clear scope and recovery, no internal terminology, usable phone/zoom/keyboard paths, and unfamiliar-RA observation. The no-RA-observation cap remains 8.0. |
| UI aesthetics and conversation design | 6.0 | **8.5+** | One calm reading sequence, quieter metadata, fewer repeated warnings, and composed loading/failure/long-content states. |
| Sources, evidence, and handoff | 5.0 | **8.5+** | Correct citations and warning states, usable source previews, worksheet provenance, and readable exports. |

These are acceptance targets, not forecasts. A category is upgraded only after fresh Astra and Codex sessions observe the required evidence. No score is awarded from unit tests alone.

## Sequencing

### Batch 0 · Reproduction and instrumentation only

Purpose: remove causal uncertainty before changing behavior. This is QA work, not a product feature batch.

| Item | Work | Owner | Exit evidence |
| --- | --- | --- | --- |
| CHAT-01-A | Capture each model candidate, validator retry, accepted output, `public_chat_text` input/output, and final NDJSON for a deadline/budget/missing-material review. Determine whether the opening was rejected, filtered, or never generated. | Codex | A stream/candidate reconciliation identifies the exact loss point. No speculative source edit. |
| CHAT-14-A | Add request-level evidence to a real ChatPanel integration test: first-ever send rejects before headers, then Retry. Capture immediate hook state, component remounts, and early-gate values without logging secrets. | Codex | Reproduces the missing second POST and identifies whether the cause is remounting, `lastSendArgsRef`, `abortRef`, or an early return. |
| CHAT-07-A | Lock the distinction between collection-not-found, collection-query transport failure, and total service outage with the existing QA failure control. | Codex | Partial and total failures reach their intended paths; setup is not mistaken for product behavior. |

**Gate:** Do not merge Batch 0 as a feature change. Keep any instrumentation behind an explicit QA flag and exclude it from production logs containing document text or credentials.

### Batch 1 · Recovery and decision-critical correctness

Goal: eliminate all current blockers before visual polish.

| Finding | Planned change | Primary files | Owner | Acceptance |
| --- | --- | --- | --- | --- |
| CHAT-14-A | Preserve the accepted request through first-turn failure and call the real retry path once. Handle pre-acceptance and accepted-turn identity correctly without duplicating bubbles or effects. | `frontend/src/hooks/useChat.ts`, `frontend/src/components/chat/ChatPanel.tsx`, `frontend/src/api/chat.ts` | Codex | Four forced-failure sessions issue exactly one retry and recover with the same scope. `retry:true` is required only when the server had accepted the turn. |
| CHAT-07-A | Distinguish collection absence from transport/query failure and propagate total/partial retrieval errors to the model and user notice. | `backend/app/services/document_manager.py`, `backend/app/services/kb_validation_service.py`, `backend/app/services/chat_service.py` | Codex | Total outage says search is unavailable; partial failure identifies the failed KB and scopes the answer to the others. |
| CHAT-01-A | Preserve a complete answer across validator/tool iterations or explicitly mark incomplete output with recovery. Do not publish a continuation as though it were the full answer. | `backend/app/services/chat_service.py`, `backend/app/services/llm_service.py`, `backend/app/services/chat_output.py` | Codex | The complete review appears once, or a visible incomplete state appears with retry. No fabricated AI-instruction note. |
| CHAT-03-A | Separate submitted-base compliance from conditional remediation and require follow-ups to preserve the existing finding unless a new scenario is requested. | `backend/app/services/llm_service.py`, `backend/app/services/chat_service.py`, analytical regression fixtures | Codex | Every run says $50,000/$200,000 = 25% is compliant, while direct costs exceed the cap by $20,000. $45,000/$225,000 is explicitly conditional. |
| CHAT-03-B | Attribute calculated figures and formulas to their actual operands; remove false unsupported and coincidental-number warnings. | `backend/app/services/kb_answer_grounding.py` | Codex | Valid derived figures get correct formulas or no warning. Equipment $0 has no unrelated subtraction. |
| CHAT-09-A | Require every mandatory field in a category to be supported before marking it Complete. | `backend/seeds/workflows/pre_award_proposal_review.json` | Codex | Sponsor & Program Identification is Incomplete with agency and FOA named as missing. No Complete category has a required null field. |

**Batch 1 exit:** No open blocker. CHAT-01/03/07/09/14 each pass three fresh attempts. Frontend/backend targeted suites and the production build pass.

### Batch 2 · Evidence and approval trust

Goal: make verification and handoff as reliable as the answers.

| Finding | Planned change | Primary files | Owner | Acceptance |
| --- | --- | --- | --- | --- |
| CHAT-05-A | Reconcile source membership, quote matching, used/unused state, and warning metadata across initial and follow-up turns. | `backend/app/services/extraction_sources.py`, `backend/app/services/chat_service.py`, `backend/app/services/citation_grounding.py`, `frontend/src/components/chat/ChatMessage.tsx` | Codex | Exact passages are `found` on their actual pages, cited documents have chips, unrelated pages are not used, and no false warning is emitted. |
| CHAT-10-A | Make explicit run/save requests produce the real card-specific preview on the first turn; distinguish model-authored preview prose from pending state. | `backend/app/services/llm_service.py`, `backend/app/services/chat_tools.py` | Codex | At least 5/5 explicit save requests stage the real preview, with no write before approval and exactly one effect after approval. Decline creates nothing. |
| CHAT-15-B | Resolve worksheet references into sheet-specific citations and Open/highlight behavior. | `backend/app/services/extraction_sources.py`, `backend/app/services/chat_service.py`, `frontend/src/components/chat/ChatMessage.tsx`, `frontend/src/components/files/SpreadsheetViewer.tsx` | Codex | Draft Budget and Sponsor Rules citations open the correct sheet and value at desktop and phone. |
| CHAT-09-B | Match status prose to actual behavior: either call `get_workflow_status` or explicitly direct the RA to the live run card. | `backend/app/services/llm_service.py`, `frontend/src/components/chat/ToolCallDisplay.tsx` | Codex | No unsupported future-status promise; the live region reaches a visible terminal state and history reopens it. |
| CHAT-08-A | Resolve known extraction titles before execution or require UUID lookup before `run_extraction`. | `backend/app/services/chat_tools.py`, `backend/app/services/llm_service.py` | Codex | No failed title-as-UUID call; one successful extraction uses the intended document. |
| CHAT-11-A | Declare UTF-8 in the print document and verify Unicode through the actual print/PDF path. | `frontend/src/lib/printPage.ts`, `frontend/src/components/chat/ChatExportActions.tsx` | Codex | Quotes, em dashes, section symbols, and non-ASCII names render correctly in the print page and generated PDF. |

**Batch 2 exit:** Citation Open/highlight and worksheet citations pass visually; extraction CSV, HTML, DOCX, XLSX, text, print-to-PDF, and saved Pages reconcile with the conversation. Approval before/after counts remain exactly once.

### Batch 3 · Subtraction, recovery clarity, and responsive access

Goal: let the answer, evidence, and next action dominate.

| Finding | Planned change | Primary files | Owner | Acceptance |
| --- | --- | --- | --- | --- |
| CHAT-12-A | Show a quiet unavailable-source count and recovery path without revealing inaccessible titles or content. | `frontend/src/contexts/WorkspaceContext.tsx`, `frontend/src/components/workspace/AssistantTab.tsx`, `frontend/src/components/chat/AttachmentList.tsx` | Codex | Unauthorized links show one unavailable source and leave Files/upload usable, with no metadata leakage. |
| CHAT-15-A | Collapse repeated image-only failure messaging into one source-level explanation and one concise answer. | `frontend/src/components/chat/ChatPanel.tsx`, `frontend/src/components/chat/AttachmentList.tsx` | Astra | Failure and Retry appear once in the reading sequence; composer and direct Files remain reachable. |
| CHAT-UI-01 | Use compact display names in model context and source UI while preserving full identity in preview/Open. | `backend/app/services/chat_service.py`, `frontend/src/components/chat/AttachmentList.tsx`, `frontend/src/components/chat/ChatMessage.tsx`, `frontend/src/components/chat/ChatInput.tsx` | Astra | Long names no longer dominate citation prose or obscure the answer. Full identity remains available on demand. |
| CHAT-UI-02 | Start narrow PDFs at a legible fit and make horizontal panning and highlighted-text navigation discoverable. | `frontend/src/components/files/DocumentViewer.tsx` and PDF styles | Astra | The cited line is readable at 390 px without a hidden right edge; return to chat remains reachable. |
| CHAT-UI-03 | Replace raw `null` with RA-facing empty language and keep run identifiers in quiet receipts. | `backend/app/services/llm_service.py`, `frontend/src/components/chat/ToolCallDisplay.tsx` | Codex | No raw `null` or run identifier appears in ordinary answer prose. |
| Subtraction pass | Quiet static run receipts, consolidate duplicate source chrome, and avoid unsolicited write offers unless they are the clear next step. | `frontend/src/components/chat/ToolCallDisplay.tsx`, `frontend/src/components/chat/ChatMessage.tsx`, `backend/app/services/llm_service.py` | Astra + Codex | One workflow status surface, no duplicate failure summary, no repeated write CTA competing with the answer. |

**Batch 3 exit:** Desktop and phone screenshots show one clear reading path. Keyboard focus returns from citation/export menus. Reduced-motion states retain visible text.

### Batch 4 · Independent verification and acceptance evidence

Goal: close coverage rather than claiming the earlier batches succeeded by assumption.

1. **Live model variance:** Run CHAT-02, CHAT-03, CHAT-04, CHAT-06, CHAT-08, and CHAT-10 three times each in fresh sessions. Run every other case once.
2. **Failure matrix:** Retry, Stop, unavailable chat, pending switch, partial KB failure, total KB failure, unreadable PDF, over-context document, and revoked access.
3. **Permissions:** Two-user setup-link check, project owner/editor/viewer, three-KB selection, and direct API authorization adversaries.
4. **Handoff:** Extraction CSV, HTML, DOCX, XLSX, CSV, text, print-to-PDF, and saved Pages. Reconcile content and Unicode.
5. **Responsive/accessibility:** 1440×900, 390×844 touch emulation, native 200% browser zoom, real iPhone and Android phone, virtual keyboard, reduced motion, and screen reader.
6. **Context:** Compaction and long-document model-routing fallback, including unavailable suitable-model behavior and external-provider disclosure.
7. **Unfamiliar RAs:** Complete the five-participant acceptance study in `docs/reviews/ra-acceptance-study.md`. At least four of five participants must complete each task unaided, with no unnoticed wrong-source or unintended-approval error.

## Category exit checklists

### A. Answer quality and usefulness — 8.5+

- CHAT-01 returns all requested sections once or says the response is incomplete.
- CHAT-02 gives exact amended dates/time zones with no routing certainty.
- CHAT-03 keeps submitted arithmetic and compliance correct in every repeated attempt.
- CHAT-04 identifies missing information and says to obtain sponsor guidance before relying on an exception.
- CHAT-09 does not mark incomplete sponsor identification Complete.
- Unsupported and causal questions remain within the evidence.

### B. Assistant faithfulness and trust — 8.5+

- Explicit save/run requests produce the intended real tool preview on the first attempt in at least 5/5 runs.
- Follow-ups preserve the displayed finding and scope without silent reruns.
- Retry issues exactly one request; approval/decline effects remain exactly once.
- Partial output, missing documents, retrieval outage, and stopped states are explicit and honest.
- No invented AI instructions, compliance claims, source facts, or capabilities.

### C. Ease of use for an RA — 8.0–8.5

- Scope and next action are clear without explanation or internal IDs.
- Unavailable setup links explain what happened without exposing private metadata.
- Stop, Retry, unavailable chat, and pending switch preserve work and recovery.
- Phone, native 200% zoom, keyboard, and screen-reader primary paths remain usable.
- At least four of five unfamiliar RAs complete each task unaided.

### D. UI aesthetics and conversation design — 8.5+

- One failure explanation per source, one workflow status surface, and no duplicated warnings.
- Long filenames and run metadata remain quiet; no raw `null` in prose.
- Empty, loading, failed, stopped, long-content, and approval states have one predictable order.
- Phone and native-zoom layouts have no blocked composer or inaccessible scrolling.

### E. Sources, evidence, and handoff — 8.5+

- Used/unused sources and `found`/`not_found`/`unchecked` states agree with the displayed passages.
- Citation Open/highlight works on desktop and phone; worksheet citations open the correct sheet/value.
- Grounding warnings identify only actual unsupported claims and show correct formulas for valid calculations.
- Every export preserves scope, warnings, sources, and Unicode; repeated Page saves remain idempotent.

## Verification and regrade protocol

1. **Baseline lock:** Preserve current reports, fixture hashes, prompts, and run IDs. Do not rewrite baseline evidence.
2. **Targeted tests first:** Run all frontend tests, targeted backend chat tests, `make backend-static` when routes/callers change, and the production build.
3. **Fresh Astra visual grade:** Inspect first-actionable screens, complete results, citations, document highlights, phone layouts, native zoom, and downloaded artifacts.
4. **Fresh Codex logic grade:** Recompute dates/arithmetic, inspect every tool argument and source passage, and compare persisted before/after state.
5. **Disagreement handling:** Record disagreements with transcript and screenshot references. Do not average them away.
6. **Coverage rule:** Untested checks remain `—`; code-only visual checks remain `—`; no points are assigned to them.
7. **Acceptance rule:** Ship only when all blockers are closed and every category reaches its target with the required live evidence.

## Current highest-risk assumption to avoid

Do not treat a more fluent answer as an upgrade. CHAT-03 A3 and CHAT-09 demonstrate that deterministic arithmetic and execution can be correct while the decision is wrong. Every implementation batch must verify the **decision supported by the answer, evidence, and persisted effect**, not just that the tool completed.
