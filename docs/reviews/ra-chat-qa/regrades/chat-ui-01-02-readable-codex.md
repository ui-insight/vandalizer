# Independent Codex review — CHAT-UI-01/02

**Date:** 2026-12-11  
**Reviewer:** Independent Codex, second review after an initial fail

## Final verdict

- **CHAT-UI-01 — PASS.** Compact source chips preserve the full title in Preview and the full title/document UUID in Open. Assistant prose no longer repeatedly wraps the synthetic full filename. The extensionless compact-stem ambiguity found in the first review is fixed: all nearest matches are collected and multiple document UUIDs produce no citation rather than guessing. The prior failing reproduction now returns `[]`.
- **CHAT-UI-02 — PASS.** Readable citation mode uses 100% zoom, readable highlighted text, sideways-panning guidance, and a fully wrapped 14 px citation passage. Reset provides an optional whole-page fit mode at 51% with no horizontal overflow. Resize checks pass at 57% landscape and 51% portrait without overflow. `widestPdfPage()` covers mixed page widths; `ResizeObserver` refits only in fit mode and preserves manual/readable zoom.

## Evidence

- `live/CHAT-05-a1-fix-ui01-ui02-readable-verified-touch-390x844/run-report.json`
- `03-citation-preview.png`
- `04-source-open-highlight.png`
- `05-portrait-refit.png`
- Extensionless collision regression in `backend/tests/test_chat_sheet_citations.py`

Focused verification in the review: **45 backend tests**, **22 frontend tests**, and the standalone extensionless-ambiguity reproduction. Broad working-tree verification afterward: **483 backend tests**, **3,065 frontend tests**, and production build passed.

## Evidence limits

This is Chromium 390×844 touch emulation, not a real phone. Actual touch panning, mobile Safari, physical-device rotation, and touch-target ergonomics remain unverified. Component-level resize/highlight integration rests on the live emulated run rather than a unit test. Export and attachment-label behavior were not part of this pass.
