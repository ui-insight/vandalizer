import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { BookOpen, FileSearch, Sparkles, Workflow } from 'lucide-react'
import { HOME_EVALUATION_REQUESTS_KEY, listHomeEvaluationRequests, openEvaluationRequest, type EvaluationItemKind, type HomeEvaluationRequest } from '../../api/catalogEvaluations'
import { useAuth } from '../../hooks/useAuth'
import { parkEvaluationKickoff } from '../../lib/evaluationKickoff'

const HIDDEN_KEY = 'home:evaluationRequests:hidden'
const SHOWN = 3
const ITEM_ICONS: Record<EvaluationItemKind, typeof Workflow> = { workflow: Workflow, search_set: FileSearch, skill: Sparkles, knowledge_base: BookOpen }
const KIND_PILLS: Record<EvaluationItemKind, string> = { workflow: 'Workflow', search_set: 'Extraction', skill: 'Skill', knowledge_base: 'Knowledge base' }

function formatShortDate(iso: string | null | undefined): string | null {
  if (!iso) return null
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return null
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

function documentModeLabel(request: HomeEvaluationRequest): string {
  if (request.document_mode === 'none' || (request.item_kind === 'knowledge_base' && request.document_mode === 'upload')) {
    return 'Ask your own questions'
  }
  return request.document_mode === 'upload' ? 'Uses your document' : 'Sample document ready'
}

function readHidden(key: string): string[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(key) || '[]')
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === 'string') : []
  } catch { return [] }
}

function writeHidden(key: string, uuids: string[]) {
  try { localStorage.setItem(key, JSON.stringify(uuids)) } catch { /* Hiding lasts for this visit only. */ }
}

/**
 * Catalog items the team would like feedback on, offered on Home for anyone
 * to try. Picking one opens the same evaluation chat an emailed invite does:
 * the assistant runs the item, asks a few short questions, and files the
 * report once the person approves it. Renders nothing when there is nothing
 * left to try.
 */
export function HomeEvaluationRequests({ disabled }: { disabled?: boolean }) {
  const { user } = useAuth()
  return user ? <EvaluationRequests key={user.id} userId={user.id} disabled={disabled} /> : null
}

function EvaluationRequests({ userId, disabled }: { userId: string; disabled?: boolean }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const hiddenKey = `${HIDDEN_KEY}:${userId}`
  const queryKey = [...HOME_EVALUATION_REQUESTS_KEY, userId]
  const [hidden, setHidden] = useState(() => readHidden(hiddenKey))
  const [opening, setOpening] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const { data: requests = [] } = useQuery<HomeEvaluationRequest[]>({
    queryKey,
    queryFn: listHomeEvaluationRequests,
    staleTime: 60_000,
    refetchOnMount: 'always',
  })

  // Started ones first, so "Continue" is never buried; finished ones drop off.
  const open = requests
    .filter(r => r.status !== 'submitted')
    .sort((a, b) => Number(b.status === 'in_progress') - Number(a.status === 'in_progress'))
  // Key hidden in-progress rows by conversation_uuid so deleting and restarting
  // an evaluation creates a fresh conversation that is never auto-hidden.
  const hiddenEntryFor = (r: HomeEvaluationRequest) => (
    r.status === 'in_progress' ? `in_progress:${r.conversation_uuid || r.uuid}` : r.uuid
  )
  const visible = open.filter(r => !hidden.includes(hiddenEntryFor(r)))
  const hiddenCount = open.length - visible.length
  const hiddenInProgressCount = open.filter(r => r.status === 'in_progress' && hidden.includes(hiddenEntryFor(r))).length
  // Everything set aside: stay out of the way for dismissed new requests, but
  // keep a compact restore control if an in-progress evaluation was hidden.
  if (visible.length === 0 && hiddenInProgressCount === 0) return null
  const shownCount = Math.max(SHOWN, visible.filter(r => r.status === 'in_progress').length)

  const hide = (request: HomeEvaluationRequest) => {
    const entry = hiddenEntryFor(request)
    if (hidden.includes(entry)) return
    const next = [...hidden, entry]
    writeHidden(hiddenKey, next)
    setHidden(next)
  }
  const showHidden = () => { writeHidden(hiddenKey, []); setHidden([]) }

  const start = async (request: HomeEvaluationRequest) => {
    if (opening) return
    setOpening(request.uuid)
    setError(null)
    try {
      const opened = await openEvaluationRequest(request.uuid)
      const staleKey = `in_progress:${opened.conversation_uuid}`
      if (hidden.includes(request.uuid) || hidden.includes(staleKey)) {
        const next = hidden.filter(k => k !== request.uuid && k !== staleKey)
        writeHidden(hiddenKey, next)
        setHidden(next)
      }
      if (!opened.started) parkEvaluationKickoff(opened.conversation_uuid, opened.documents)
      void queryClient.invalidateQueries({ queryKey })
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
    const ItemIcon = ITEM_ICONS[request.item_kind] ?? FileSearch
    const updatedLabel = started ? formatShortDate(request.updated_at) : null
    return (
      <li key={request.uuid}>
        <span className="home-request-icon"><ItemIcon size={18} aria-hidden="true" /></span>
        <div className="home-request-copy">
          <div className="home-request-title">
            <strong>{request.item_name}</strong>
            <span className="home-request-kind">{KIND_PILLS[request.item_kind] ?? request.item_kind_label}</span>
          </div>
          {started ? (
            <p className="home-request-progress">
              In progress <span>· Pick up where you left off.{updatedLabel ? ` Updated ${updatedLabel}.` : ''}</span>
            </p>
          ) : (
            <>
              <p className="home-request-desc">{request.description || `A ${request.item_kind_label} to try.`}</p>
              <p className="home-request-document">{documentModeLabel(request)}</p>
              {request.note && (
                <figure className="home-request-note">
                  <figcaption>Note from the catalog team</figcaption>
                  <blockquote>“{request.note}”</blockquote>
                </figure>
              )}
            </>
          )}
        </div>
        <div className="home-request-actions">
          <button type="button" className="home-text-action home-request-dismiss" disabled={disabled || opening !== null} onClick={() => hide(request)}
            title={started ? 'Hides this from Home without deleting your chat' : undefined}
            aria-label={`${started ? 'Hide' : 'Not now'}: ${request.item_name}`}>
            {started ? 'Hide' : 'Not now'}
          </button>
          <button type="button" className="home-text-action home-request-start" disabled={disabled || opening !== null} onClick={() => start(request)}
            aria-label={`${started ? 'Continue' : 'Try it'}: ${request.item_name}`}>
            {opening === request.uuid ? 'Opening…' : started ? 'Continue' : 'Try it'}
          </button>
        </div>
      </li>
    )
  }

  if (visible.length === 0) {
    const summary = hiddenCount === hiddenInProgressCount
      ? `You hid ${hiddenInProgressCount === 1 ? '1 in-progress evaluation' : `${hiddenInProgressCount} in-progress evaluations`} from Home. Your chats are still in History.`
      : `You set aside ${hiddenCount} evaluation requests (including ${hiddenInProgressCount} in progress). Your chats are still in History.`
    return (
      <section className="home-activity home-evaluation-requests" aria-label="Help us test new tools">
        <h3>Help us test new tools</h3>
        <p className="home-meta">
          {summary}{' '}
          <button type="button" className="home-text-action" onClick={showHidden}>
            Show {hiddenCount === 1 ? 'the one' : `the ${hiddenCount}`} you set aside
          </button>
        </p>
      </section>
    )
  }

  return (
    <section className="home-activity home-evaluation-requests" aria-label="Help us test new tools">
      <h3>Help us test new tools</h3>
      <p className="home-meta">
        Pick a tool that fits your work. The assistant will walk you through it and ask a few quick questions about how it went.
      </p>
      <p className="home-meta home-request-time">About 15 minutes, and you can stop and come back anytime.</p>
      {error && <p role="alert" className="home-meta">{error}</p>}
      <ul>{visible.slice(0, shownCount).map(row)}</ul>
      {visible.length > shownCount && (
        <details className="home-other-actions">
          <summary>More to try ({visible.length - shownCount})</summary>
          <ul>{visible.slice(shownCount).map(row)}</ul>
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
