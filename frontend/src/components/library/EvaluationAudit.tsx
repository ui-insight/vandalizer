import { useState } from 'react'
import { useAdminQuery } from '../admin/shared/useAdminQuery'
import {
  getEvaluationTranscript, listEvaluationSummaries, setChangeFollowup,
  type CatalogEvaluation, type ChangeFollowupStatus, type EvaluationItemSummary, type EvaluationTranscript,
} from '../../api/catalogEvaluations'

/** What the catalog team sees of a sample's use beyond the report itself:
 *  the debrief conversation, what was done about each change asked for,
 *  and one row per item with the copies people kept. */

const FOLLOWUP_LABELS: Record<ChangeFollowupStatus, string> = { open: 'Open', done: 'Done', declined: 'Not doing' }

function ChangeRow({ evaluation, index }: { evaluation: CatalogEvaluation; index: number }) {
  const change = evaluation.report.suggested_changes[index]
  const [saved, setSaved] = useState(() => (evaluation.followups ?? []).find(f => f.index === index) ?? null)
  const [status, setStatus] = useState<ChangeFollowupStatus>(saved?.status ?? 'open')
  const [note, setNote] = useState(saved?.note ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const dirty = status !== (saved?.status ?? 'open') || (status !== 'open' && note.trim() !== (saved?.note ?? ''))

  const save = async () => {
    setBusy(true); setError(null)
    try {
      const next = await setChangeFollowup(evaluation.uuid, index, status, status === 'open' ? '' : note.trim())
      const mine = (next.followups ?? []).find(f => f.index === index) ?? null
      // The row shows what was saved. The list is not reloaded: that would
      // close this report and drop edits on its other changes.
      setSaved(mine); setNote(mine?.note ?? '')
      // The list's own copy of this report is brought up to date too, so the
      // row still shows what was saved when the report is closed and reopened.
      evaluation.followups = next.followups ?? []
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'That wasn’t saved. Try again.')
    } finally { setBusy(false) }
  }

  return (
    <li className="rounded border border-gray-200 p-2">
      <p className="text-sm wrap-anywhere"><span className="mr-1.5 rounded bg-gray-100 px-1 text-xs uppercase text-gray-600">{change.tag}</span>{change.text}</p>
      <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs">
        <label className="flex items-center gap-1">
          <span className="text-gray-600">What we did</span>
          <select aria-label={`What was done about: ${change.text}`} value={status} disabled={busy}
            onChange={event => setStatus(event.target.value as ChangeFollowupStatus)} className="rounded border border-gray-300 px-1.5 py-1">
            {(Object.keys(FOLLOWUP_LABELS) as ChangeFollowupStatus[]).map(value => <option key={value} value={value}>{FOLLOWUP_LABELS[value]}</option>)}
          </select>
        </label>
        {status !== 'open' && (
          <input aria-label={`Note on: ${change.text}`} value={note} maxLength={500} disabled={busy} onChange={event => setNote(event.target.value)}
            placeholder={status === 'done' ? 'What changed (optional)' : 'Why not (optional)'} className="min-w-40 flex-1 rounded border border-gray-300 px-2 py-1" />
        )}
        {dirty && <button type="button" disabled={busy} onClick={() => { void save() }} className="rounded bg-gray-900 px-2 py-1 font-medium text-white disabled:opacity-50">{busy ? 'Saving…' : 'Save'}</button>}
        {!dirty && saved && <span className="text-gray-500">{saved.by_name}, {new Date(saved.at).toLocaleDateString()}</span>}
      </div>
      {error && <p role="alert" className="mt-1 text-xs text-red-700">{error}</p>}
    </li>
  )
}

/** Each change a filed report asked for, with what the catalog team did about it. */
export function ChangeFollowups({ evaluation }: { evaluation: CatalogEvaluation }) {
  return (
    <div>
      <p className="text-xs font-semibold text-gray-700">Suggested changes</p>
      <ul aria-label="Suggested changes and what was done about them" className="mt-1 space-y-1.5">
        {evaluation.report.suggested_changes.map((change, index) => (
          <ChangeRow key={`${index}:${change.text}`} evaluation={evaluation} index={index} />
        ))}
      </ul>
    </div>
  )
}

/** The debrief's conversation, read-only, opened on request. */
export function EvaluationTranscriptPanel({ evaluation }: { evaluation: CatalogEvaluation }) {
  const [transcript, setTranscript] = useState<EvaluationTranscript | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  if (!evaluation.transcript_notice) return null

  const open = async () => {
    setBusy(true); setError(null)
    try { setTranscript(await getEvaluationTranscript(evaluation.uuid)) }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The conversation couldn’t be opened. Try again.') }
    finally { setBusy(false) }
  }

  return (
    <section aria-label="The debrief conversation" className="rounded border border-slate-200 bg-slate-50 p-2 text-xs text-slate-700">
      {transcript ? (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-medium">The conversation, read-only</p>
            <button type="button" className="underline" onClick={() => setTranscript(null)}>Hide</button>
          </div>
          <p className="text-slate-500">What was said and which steps chat ran. What a step returned is not shown: it can carry their document.</p>
          {transcript.messages.length === 0 && <p className="mt-2">Nothing was said in it.</p>}
          <ol className="mt-2 max-h-96 space-y-2 overflow-auto" aria-label="Messages in the conversation">
            {transcript.messages.map((message, index) => (
              <li key={index} className={`rounded border px-2 py-1.5 ${message.role === 'user' ? 'border-slate-300 bg-white' : 'border-slate-200 bg-slate-100'}`}>
                <p className="font-medium text-slate-600">{message.role === 'user' ? (transcript.evaluator_name || 'The person') : 'Chat'}</p>
                {message.text && <p className="whitespace-pre-wrap text-sm text-gray-800 wrap-anywhere">{message.text}</p>}
                {message.steps.length > 0 && <p className="text-slate-500">Steps run: {message.steps.join(', ')}</p>}
              </li>
            ))}
          </ol>
          {transcript.truncated && <p className="mt-1 text-slate-500">Only the first part of a long conversation is shown.</p>}
        </>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p>They were told the catalog team can read this conversation. Each time it is opened is recorded in the audit log.</p>
          <button type="button" disabled={busy} onClick={() => { void open() }}
            className="shrink-0 rounded border border-slate-300 bg-white px-2 py-1 font-medium text-slate-700 disabled:opacity-50">
            {busy ? 'Opening…' : 'Read the conversation'}
          </button>
        </div>
      )}
      {error && <p role="alert" className="mt-1 text-red-700">{error}</p>}
    </section>
  )
}

function Copies({ row }: { row: EvaluationItemSummary }) {
  if (!row.copies.length) return null
  return (
    <ul aria-label={`Copies kept of ${row.item_name}`} className="mt-1 space-y-0.5 text-xs text-gray-600">
      {row.copies.map((copy, index) => (
        <li key={index} className="wrap-anywhere">
          {copy.name} · {copy.scope === 'team' ? (copy.team_name ? `${copy.team_name} team` : 'a team') : 'someone’s own library'} ·{' '}
          {copy.works ? `said it works${copy.marked_at ? ` ${new Date(copy.marked_at).toLocaleDateString()}` : ''}` : 'working copy, not marked yet'}
        </li>
      ))}
      {row.copies_kept > row.copies.length && <li>and {row.copies_kept - row.copies.length} more</li>}
    </ul>
  )
}

/** One row per item people reported on or kept a copy of: where the catalog work is. */
export function ItemSummaryTable({ onPick }: { onPick: (itemRef: string, itemName: string) => void }) {
  const { data, error, loading, load } = useAdminQuery(listEvaluationSummaries)
  const [shown, setShown] = useState<string | null>(null)
  if (error) return <p role="alert" className="text-sm text-red-800">{error} <button onClick={load} className="underline">Retry</button></p>
  if (loading && !data) return <p role="status" className="py-8 text-center text-sm text-gray-500">Loading...</p>
  if (!data?.length) return <p className="py-8 text-center text-sm text-gray-500">Nobody has reported on an item or kept a copy of one yet.</p>
  return (
    <div className="overflow-x-auto">
      <p className="mb-2 text-xs text-gray-500">Items with changes nobody has answered come first, then those people found least useful.</p>
      <table className="w-full min-w-[640px] text-left text-sm">
        <thead><tr className="text-xs text-gray-500">
          <th className="py-1 pr-2 font-medium">Item</th><th className="pr-2 font-medium">Reports</th>
          <th className="pr-2 font-medium">Useful</th><th className="pr-2 font-medium">Once fixed</th><th className="pr-2 font-medium">Not useful</th>
          <th className="pr-2 font-medium">Changes asked for</th><th className="font-medium">Copies kept</th>
        </tr></thead>
        <tbody>{data.map(row => {
          const key = `${row.item_kind}:${row.item_ref}`
          return (
            <tr key={key} className="border-t border-gray-100 align-top">
              <td className="py-1.5 pr-2">
                {row.submitted + row.in_progress > 0
                  ? <button type="button" className="text-left underline" onClick={() => onPick(row.item_ref, row.item_name)}>{row.item_name}</button>
                  : row.item_name}
                {row.item_problems > 0 && <span className="ml-1.5 text-xs text-amber-700">didn’t run for {row.item_problems}</span>}
              </td>
              <td className="pr-2">{row.submitted}{row.in_progress > 0 && <span className="text-xs text-gray-500">, {row.in_progress} under way</span>}</td>
              <td className="pr-2">{row.verdicts.useful}</td><td className="pr-2">{row.verdicts.needs_fixes}</td><td className="pr-2">{row.verdicts.not_useful}</td>
              <td className="pr-2">
                {row.changes.asked === 0 ? '0' : <>
                  {row.changes.open > 0 ? <strong>{row.changes.open} open</strong> : 'none open'}
                  <span className="text-xs text-gray-500"> of {row.changes.asked} · {row.changes.done} done, {row.changes.declined} not doing</span>
                </>}
              </td>
              <td>
                {row.copies_kept === 0 ? '0' : (
                  <button type="button" aria-expanded={shown === key} className="text-left underline" onClick={() => setShown(prev => prev === key ? null : key)}>
                    {row.copies_kept}, {row.copies_working} said it works
                  </button>
                )}
                {shown === key && <Copies row={row} />}
              </td>
            </tr>
          )
        })}</tbody>
      </table>
    </div>
  )
}
