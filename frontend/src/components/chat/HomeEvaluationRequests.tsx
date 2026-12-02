import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { ClipboardCheck } from 'lucide-react'
import { listHomeEvaluationRequests, openEvaluationRequest, type HomeEvaluationRequest } from '../../api/catalogEvaluations'
import { parkEvaluationKickoff } from '../../lib/evaluationKickoff'

const HIDDEN_KEY = 'home:evaluationRequests:hidden'
const SHOWN = 3

function readHidden(): string[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(HIDDEN_KEY) || '[]')
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === 'string') : []
  } catch { return [] }
}

function writeHidden(uuids: string[]) {
  try { localStorage.setItem(HIDDEN_KEY, JSON.stringify(uuids)) } catch { /* Hiding lasts for this visit only. */ }
}

/**
 * Catalog items the team would like feedback on, offered on Home for anyone
 * to try. Picking one opens the same evaluation chat an emailed invite does:
 * the assistant runs the item, asks a few short questions, and files the
 * report once the person approves it. Renders nothing when there is nothing
 * left to try.
 */
export function HomeEvaluationRequests({ disabled }: { disabled?: boolean }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [hidden, setHidden] = useState(readHidden)
  const [opening, setOpening] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const { data: requests = [] } = useQuery<HomeEvaluationRequest[]>({
    queryKey: ['home-evaluation-requests'],
    queryFn: listHomeEvaluationRequests,
    staleTime: 60_000,
  })

  // Started ones first, so "Continue" is never buried; finished ones drop off.
  const open = requests
    .filter(r => r.status !== 'submitted')
    .sort((a, b) => Number(b.status === 'in_progress') - Number(a.status === 'in_progress'))
  const visible = open.filter(r => r.status === 'in_progress' || !hidden.includes(r.uuid))
  const hiddenCount = open.length - visible.length
  // Everything set aside: stay out of the way until something new is added.
  if (visible.length === 0) return null

  const hide = (uuid: string) => {
    const next = [...hidden, uuid]
    writeHidden(next)
    setHidden(next)
  }
  const showHidden = () => { writeHidden([]); setHidden([]) }

  const start = async (request: HomeEvaluationRequest) => {
    if (opening) return
    setOpening(request.uuid)
    setError(null)
    try {
      const opened = await openEvaluationRequest(request.uuid)
      if (!opened.started) parkEvaluationKickoff(opened.conversation_uuid, opened.documents)
      void queryClient.invalidateQueries({ queryKey: ['home-evaluation-requests'] })
      try { localStorage.setItem('workspace:mode', 'chat') } catch { /* URL navigation remains available. */ }
      navigate({
        to: '/',
        search: {
          mode: 'chat', tab: undefined, workflow: undefined, extraction: undefined, automation: undefined,
          kb: undefined, project: undefined, workflow_share_token: undefined, conversation: opened.conversation_uuid,
        },
      })
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'That didn’t open. Try again in a moment.')
    } finally {
      setOpening(null)
    }
  }

  const row = (request: HomeEvaluationRequest) => {
    const started = request.status === 'in_progress'
    return (
      <li key={request.uuid}>
        <ClipboardCheck size={18} aria-hidden="true" />
        <div>
          <strong>{request.item_name}</strong>
          <p>
            {started ? 'You started this one. Pick up where you left off.' : request.description || `A ${request.item_kind_label} to try.`}
            {!started && (request.document_mode === 'upload' ? ' You’ll try it on one of your own documents.' : ' A sample document is ready for you.')}
          </p>
          {request.note && !started && <p className="home-meta">“{request.note}”</p>}
        </div>
        <span className="home-request-actions">
          {!started && (
            <button type="button" className="home-text-action" disabled={disabled || opening !== null} onClick={() => hide(request.uuid)}
              aria-label={`Not now: ${request.item_name}`}>
              Not now
            </button>
          )}
          <button type="button" className="home-text-action" disabled={disabled || opening !== null} onClick={() => start(request)}
            aria-label={`${started ? 'Continue' : 'Try it'}: ${request.item_name}`}>
            {opening === request.uuid ? 'Opening…' : started ? 'Continue' : 'Try it'}
          </button>
        </span>
      </li>
    )
  }

  return (
    <section className="home-activity home-evaluation-requests" aria-label="Help us test new tools">
      <h3>Help us test new tools</h3>
      <p className="home-meta">
        We’re trying out new tools for research administration and would value your take. Pick one that fits work you do,
        and the assistant will walk you through it and ask a few quick questions about how it went. About 15 minutes,
        and you can stop and come back anytime.
      </p>
      {error && <p role="alert" className="home-meta">{error}</p>}
      <ul>{visible.slice(0, SHOWN).map(row)}</ul>
      {visible.length > SHOWN && (
        <details className="home-other-actions">
          <summary>More to try ({visible.length - SHOWN})</summary>
          <ul>{visible.slice(SHOWN).map(row)}</ul>
        </details>
      )}
      {hiddenCount > 0 && (
        <button type="button" className="home-text-action" onClick={showHidden}>
          Show {hiddenCount === 1 ? 'the one' : `the ${hiddenCount}`} you set aside
        </button>
      )}
    </section>
  )
}
