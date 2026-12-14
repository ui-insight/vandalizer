# Independent Codex review — CHAT-05-A citation fixes

**Date:** 2026-12-10  
**Reviewer:** Fresh independent Codex, with a follow-up recheck after two defects were corrected  
**Evidence:** CHAT-02/04/05/06 `fix-citations*` live reports, current-code replay, focused regression tests  
**Rubric:** Unchanged CHAT-05-A acceptance criteria

## Final verdict

**CHAT-05-A is verified on the tested paths.**

- Full citation groups and Markdown UUID destinations preserve the intended document identity.
- Shortened filenames resolve only when unique; ambiguous or stale/unknown filenames produce no chip rather than a content-attributed guess.
- Source-only lines inherit the preceding claim; metadata-first lines can use the following quotation.
- Closing quotes and bounded ellipses no longer create false `not_found` states.
- No-anchor inferential claims become `unchecked` instead of being falsely declared missing.
- Pronouns such as “a partner promised one” no longer become false numeric anchors.
- Wrong-file, wrong-page, altered-quote, and genuinely under-cited multi-fact claims remain failures or honest warnings.

The review initially found two remaining defects: over-broad anaphoric inheritance and unknown-filename fallback. Both were corrected and independently rechecked. The focused suite passed **37/37 tests** at final review; the repository’s combined citation suite subsequently reached **62 passing tests**.

## Fresh live confirmation

`live/CHAT-06-a1-fix-citations-review-desktop-1440x900/` has correct proposal, notice, and amendment membership. Amendment p.1 is `unchecked` on the inferential follow-up rather than false `not_found`.

`live/CHAT-02-a1-fix-citations-review-desktop-1440x900/` has amendment p.1 and proposal p.1 `found`, with notice p.2 `unchecked` rather than a false missing-passage result.

## Honest warnings retained

- CHAT-04 A1 retry turn 1: notice p.3 does not contain the draft’s $200,000.
- CHAT-06 final turn 2: the cited pages do not jointly support the combined Nov 19, Nov 9, and “today is December 10” claim.

## Separate open content defects

These are not citation-grounding failures:

- CHAT-02 A2 says Nov 9 is six days before Nov 19; it is **10 days**.
- CHAT-02 A3 calls the draft’s Nov 12 date the sponsor deadline; the fixture calls it **Internal tracking deadline**.
