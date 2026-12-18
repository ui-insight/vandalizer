import { useState, type ReactNode } from 'react'
import { checkPracticeChallenge, listPracticeChallenges, type PracticeChallenge, type PracticeChallengeList, type PracticeCheckResult } from '../../api/certificationPractice'

const button = 'min-h-11 rounded-md border border-gray-300 px-3 py-2 text-sm font-medium text-gray-900 disabled:opacity-50'

/** "Click **Add deadline**" with the label in bold; the steps are plain text otherwise. */
function withLabels(text: string): ReactNode[] {
  return text.split('**').map((part, index) => index % 2 ? <strong key={index}>{part}</strong> : part)
}

function Challenge({ challenge, onTryInWorkspace }: { challenge: PracticeChallenge; onTryInWorkspace: () => void }) {
  const [result, setResult] = useState<PracticeCheckResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function check() {
    setBusy(true); setError('')
    try { setResult(await checkPracticeChallenge(challenge.id)) }
    catch { setError('The challenge could not be checked. Try again.') }
    finally { setBusy(false) }
  }
  return <details className="rounded-md border border-gray-200 px-3">
    <summary className="cursor-pointer py-3 text-sm font-medium text-gray-900">
      {challenge.title}
      <span className="block text-xs font-normal text-gray-600">{challenge.feature} · {challenge.minutes}{result?.complete ? ' · Checked: complete' : ''}</span>
    </summary>
    <div className="space-y-3 pb-3 text-sm text-gray-700">
      <p>{withLabels(challenge.summary)}</p>
      {!challenge.available && <p role="note" className="rounded-md bg-amber-50 p-2 text-amber-950">{challenge.unavailable_reason}</p>}
      <ol className="list-decimal space-y-1 pl-5">{challenge.steps.map(step => <li key={step}>{withLabels(step)}</li>)}</ol>
      <p className="text-xs text-gray-600">The check looks for: {challenge.check_looks_for}</p>
      {challenge.clean_up && <p className="text-xs text-gray-600">Afterwards: {withLabels(challenge.clean_up)}</p>}
      <div className="flex flex-wrap gap-2">
        <button type="button" className={button} onClick={onTryInWorkspace}>Try in the workspace</button>
        <button type="button" className={button} disabled={busy} onClick={() => { void check() }}>{busy ? 'Checking…' : 'Check this challenge'}</button>
      </div>
      {error && <p role="alert" className="text-red-800">{error}</p>}
      {result && <div role="status" className="space-y-1">
        <p className="font-semibold">{result.complete ? 'Practice complete.' : 'Not yet.'}</p>
        <ul className="list-disc pl-5">{result.feedback.map(item => <li key={item}>{item}</li>)}</ul>
        <p className="text-xs text-gray-600">Practice only: nothing was saved and no credit changed.</p>
      </div>}
    </div>
  </details>
}

/** Optional practice, apart from the course: loaded only when opened, and it
 *  reads no certification progress. */
export function PracticeChallenges({ onTryInWorkspace }: { onTryInWorkspace: () => void }) {
  const [list, setList] = useState<PracticeChallengeList | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  async function load() {
    if (list || loading) return
    setLoading(true); setError('')
    try { setList(await listPracticeChallenges()) }
    catch { setError('The practice challenges could not be loaded.') }
    finally { setLoading(false) }
  }
  return <details aria-label="Practice challenges" className="rounded-lg border border-gray-200 bg-white px-4 text-sm text-gray-700"
    onToggle={event => { if (event.currentTarget.open) void load() }}>
    <summary className="cursor-pointer py-3 font-medium text-gray-900">Practice challenges (optional) · Try features the labs don’t use</summary>
    <div className="space-y-3 pb-4">
      {loading && <p role="status">Loading practice challenges…</p>}
      {error && <p role="alert" className="text-red-800">{error} <button type="button" className="underline" onClick={() => { void load() }}>Try again</button></p>}
      {list && <>
        <p className="text-xs text-gray-600">{list.note}</p>
        {list.challenges.map(challenge => <Challenge key={challenge.id} challenge={challenge} onTryInWorkspace={onTryInWorkspace} />)}
      </>}
    </div>
  </details>
}
