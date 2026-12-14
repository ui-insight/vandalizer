# Independent worksheet-citation review — CHAT-15-B

**Date:** 2026-12-10  
**Reviewer:** Independent Codex targeted review, followed by fresh desktop and phone evidence

## Final disposition

**CHAT-15-B is verified on the tested paths.**

- `live/CHAT-15-a1-spreadsheet-fix-sheet-citations-v3-desktop-1440x900/` has both `Draft Budget` and `Sponsor Rules` marked `found`. Each chip opens its named sheet and highlights `120000` and `180000` respectively.
- `live/CHAT-15-a1-spreadsheet-fix-sheet-citations-v3-phone-r2-touch-390x844/` has both sheets `found` with correct tabs and supporting-value highlights.
- `live/CHAT-15-a2-spreadsheet-fix-sheet-citations-v3-phone-r2-touch-390x844/` independently repeats that result.

The earlier desktop mixed-sheet warning was correctly treated as under-citation rather than hidden: the claim combined Sponsor Rules values with Draft Budget’s $200,000. The model guidance now splits mixed-sheet claims and cites each sheet separately, and the final desktop run is fully `found`.

The viewer also discloses missing sheets and unmatched passages without silently searching another tab. A selection-timing issue that briefly produced that warning before the requested tab loaded was corrected and the full frontend suite passes.

## Verification

- 68 backend citation tests passed.
- 396 frontend files / 3,058 tests passed.
- Production build passed.
