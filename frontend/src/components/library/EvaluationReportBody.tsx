import type { ReactNode } from 'react'
import type { EvaluationReport, ReportSection } from '../../api/catalogEvaluations'

/** One evaluation report, as the catalog team sees it and as the evaluator approves it. */

export const VERDICT_LABELS: Record<string, string> = { useful: 'Useful as it is', needs_fixes: 'Useful once fixed', not_useful: 'Not useful' }

type Audience = 'team' | 'evaluator'

const SECTION_LABELS: Record<Audience, [keyof EvaluationReport, string][]> = {
  team: [
    ['current_practice', 'How they do this today'], ['what_worked', 'What worked'], ['what_was_wrong', 'What was wrong'],
    ['what_is_missing', 'What is missing'], ['verdict_reason', 'Why that verdict'],
  ],
  evaluator: [
    ['current_practice', 'How you do this today'], ['what_worked', 'What worked'], ['what_was_wrong', 'What was wrong'],
    ['what_is_missing', 'What is missing'], ['verdict_reason', 'Why'],
  ],
}

function Section({ label, section, audience }: { label: string; section: ReportSection | null | undefined; audience: Audience }) {
  if (!section?.text) return null
  return (
    <div>
      <p className="text-xs font-semibold text-gray-700">
        {label}{section.source === 'drafted' && <span className="ml-1.5 font-normal text-amber-700">
          {audience === 'team' ? '(drafted by the assistant, not confirmed)' : '(written by the assistant, not confirmed by you)'}
        </span>}
      </p>
      <p className="whitespace-pre-wrap text-sm text-gray-800">{section.text}</p>
    </div>
  )
}

export function EvaluationReportBody({ report, audience = 'team', changesSlot }: {
  report: Partial<EvaluationReport>; audience?: Audience
  /** Shown in place of the plain list of suggested changes (the catalog team's follow-up on each). */
  changesSlot?: ReactNode
}) {
  const corrections = report.corrections ?? []
  const changes = report.suggested_changes ?? []
  const questions = report.open_questions ?? []
  return (
    <div className="space-y-3">
      <p className="text-sm">
        <strong>{report.verdict ? VERDICT_LABELS[report.verdict] : 'No verdict yet'}</strong>
        {report.task_frequency && <span className="text-gray-600"> · How often: {report.task_frequency}</span>}
      </p>
      {SECTION_LABELS[audience].map(([key, label]) => <Section key={key} label={label} section={report[key] as ReportSection | null | undefined} audience={audience} />)}
      {corrections.length > 0 && (
        <div>
          <p className="text-xs font-semibold text-gray-700">Corrected values</p>
          <table className="mt-1 w-full text-left text-xs">
            <thead><tr className="text-gray-500"><th className="pr-2 font-medium">Field</th><th className="pr-2 font-medium">It produced</th><th className="font-medium">Correct</th></tr></thead>
            <tbody>{corrections.map((c, i) => <tr key={i} className="align-top"><td className="pr-2">{c.field}</td><td className="pr-2 text-gray-600">{c.produced}</td><td>{c.correct}</td></tr>)}</tbody>
          </table>
        </div>
      )}
      {changes.length > 0 && (changesSlot ?? (
        <div>
          <p className="text-xs font-semibold text-gray-700">Suggested changes</p>
          <ul className="mt-1 space-y-0.5 text-sm">{changes.map((c, i) => <li key={i}><span className="mr-1.5 rounded bg-gray-100 px-1 text-xs uppercase text-gray-600">{c.tag}</span>{c.text}</li>)}</ul>
        </div>
      ))}
      {questions.length > 0 && (
        <div>
          <p className="text-xs font-semibold text-gray-700">Open questions</p>
          <ol className="mt-1 list-decimal space-y-0.5 pl-5 text-sm">{questions.map((q, i) => <li key={i}>{q.text}{q.owner && <span className="text-gray-500"> ({q.owner})</span>}</li>)}</ol>
        </div>
      )}
    </div>
  )
}
