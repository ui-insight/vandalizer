# Fresh Astra-style full RA chat regrade — first pass

**Date:** 2026-12-12  
**Scope:** Current dirty working tree at `801ec1ca`, using existing live reports, NDJSON streams, screenshots, direct-API record, and downloaded artifacts. No files edited and no live models called.

**Historical baseline remains unchanged:** A6 / B4 / C5 / D6 / E5.

## Verdict

**Not ready for 8+ acceptance.** Targeted fixes materially improved the product, but fresh inspection found decision-critical deadline prose, false citation states, extraction/workflow reconciliation errors, and contradictory context-status messaging. Only Answer quality reached 8; none reached 8.5.

| Category | Score | Check scores (0–2) | ≥8? |
| --- | ---: | --- | --- |
| A. Answer quality/usefulness | **8/10** | 2, 1, 2, 2, 1 | Yes, below 8.5 |
| B. Assistant faithfulness/trust | **7/10** | 2, 1, 2, 1, 1 | No |
| C. RA ease of use | **7/10** | 1, 2, 1, 2, 1 | No |
| D. UI aesthetics/conversation design | **7/10** | 1, 2, 2, 1, 1 | No |
| E. Handoff/export fidelity | **7/10** | 2, 1, 1, 2, 1 | No |

Scores are heuristic and evidence-gated, not RA acceptance certification. Native zoom, real-device, and screen-reader paths received no credit.

## Key remaining defects at this pass

1. CHAT-01 wrong elapsed-deadline arithmetic and sponsor/internal-date role confusion.
2. Correct KB answers received unsupported-citation warnings; the correct long-document final-page source was marked `not_found`.
3. Extraction summaries reported incorrect field totals; workflow completeness and direct-versus-total budget reasoning varied.
4. Loading/context states contradicted reality, including “Context was compacted” with no dropped tokens and no answer.
5. Conversation subtraction and handoff readability remained incomplete, including raw LaTeX/Markdown and long filenames.

## Case-specific blockers

- CHAT-01 A1 said November 9 was “4 days from today (Dec 10)” while also saying it passed; A3 recommended changing the internal tracking deadline to the sponsor’s November 19 date.
- CHAT-09 marked Investigator Information Complete while Co-PIs/roles/affiliations were missing and compared the $250k total request with the $180k direct cap.
- CHAT-08 A1 said 9 of 47 fields and A2 said 10 populated plus 40 unstated although CSV had 58 columns.
- CHAT-15 marked page 121 `passage not found` despite exact quoted facts, and privacy-refusal screens claimed compaction with zero dropped tokens.
- CHAT-11 preserved Unicode but still exposed raw LaTeX/Markdown in print/PDF.

Invalid login/model attempts and the erroneous Retry-locator diagnosis were excluded rather than treated as product passes. Unfamiliar-RA observation was unavailable, so C remained capped at 8. Successful context compaction was not demonstrated.
