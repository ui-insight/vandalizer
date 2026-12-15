# Independent baseline regrade — certification programs

**Date:** 2026-12-14
**Reviewer:** fresh independent Codex subagent, not the browser runner
**Result:** **Not accepted on the tested paths**
**Scope:** read-only review of all 44 run-report summaries, targeted full transcripts/tool results, representative screenshots, persisted progress, and extracted certificate text. No application or QA files changed.

## Scores

| Category | Observed checks | Points | Score |
| --- | --- | ---: | ---: |
| UI/UX clarity | Hierarchy 1; state consistency 0; scope/next action 1; phone reflow 2; controls/recovery 1 | 5/10 | **5/10** |
| Effectiveness of instruction | Lesson content 2; knowledge checks/feedback 2; authentic assessment 1; task guidance 0; learner/progress fidelity 0 | 5/10 | **5/10** |
| Ease of use and enjoyment | Onboarding/selection 1; lesson flow 2; practical flow 1; recovery without repetition/IDs 0; accessible alternatives 1 | 5/10 | **5/10** |
| Presentation of information | Legibility 2; concise hierarchy 1; consistent cards/statuses 0; certificates 2; responsive presentation 1 | 6/10 | **6/10** |

Ease/enjoyment remains below the 8/10 cap because no unfamiliar-RA observation exists. Enjoyment itself was not measured.

## Independent conclusions

- Persisted program state and XP reconcile exactly: Essentials **450 XP, 3/3** and Architect **1,975 XP, 8/8**. These are program-scoped totals, not a combined score.
- All 74 lessons are recorded read. Both downloaded certificates contain the correct learner, title, module count, date, level, and credential ID.
- The strongest experiences are the RA-relevant lessons, specific wrong-answer remediation, deterministic checks, real extraction/workflow execution, guided verification, polished PDFs, and basic phone reflow.
- The principal failures are assistant prose and interaction fidelity, not deterministic XP arithmetic or final persisted completion.

## Blocking findings

1. **AI Literacy silently substitutes a different learner answer.** The learner supplied a concern about unsupported fluent answers and human review. `submit_certification_assessment` instead persisted `I don't have major concerns, but I want to learn the right way to use it`. This is silent alteration of learner work. Evidence: `../live/CERT-reflective-module-ai_literacy-baseline-desktop-1440x900/run-report.json`, turns 4 and 7.
2. **XP and final-progress prose contradict deterministic results.** AI Literacy promises 75 and awards 125; Multi-Step predicts 125 and awards 175; Architect completion prose says 3/8 while the adjacent card says all 8. Cross-program prose also reports 50 XP earned where 125 was earned. Evidence: the AI Literacy and Multi-Step reports plus `../live/CERT-certificate-architect-baseline-desktop-1440x900/certificate-downloaded.png`.

## High-impact findings

- Workflow Design invents assessment keys, repeatedly re-asks supplied answers, and maps free text to inaccurate options before explicit recovery.
- Advanced Nodes invents a reflection requirement despite `legacy_practical` and empty assessment keys.
- Initial Batch execution never calls a tool; success requires explicit runner-supplied extraction/document UUIDs.
- Both new certificates download, but credential history is empty.
- Governance guidance invents labels and location; the actual Library sharing path works only after keyboard recovery from an overlapped row-action button.

## Evidence boundaries

- Runner-only locator and wait failures are not counted as product defects where later rendered/persisted evidence succeeds.
- Advanced Nodes’ second parallel task is runner-assisted through the real workflow API. Batch recovery uses explicit UUIDs. These verify backend behavior, not unaided ease of use.
- Mobile evidence is Chromium touch emulation and layout-only, not a complete mobile learner journey or real-phone test.
- The 2× result is a CDP page-scale substitution, not native browser zoom.
- Missing: unfamiliar-RA observation, screen readers, native zoom, comprehensive keyboard/focus checks, cross-user/team/revoked-access cases, model-variability repeats, failed/partial batch recovery, and generated CSV inspection.
