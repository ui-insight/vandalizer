import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { MessagesSquare } from 'lucide-react'
import { getEvaluationCredit, openSampleDebrief, setEvaluationCredit, type EvaluationItemKind } from '../../api/catalogEvaluations'
import { parkEvaluationKickoff } from '../../lib/evaluationKickoff'

const KINDS: EvaluationItemKind[] = ['workflow', 'search_set', 'skill', 'knowledge_base']

export interface DebriefOfferInfo {
  item_kind: EvaluationItemKind
  item_ref: string
  item_name: string
  resume: boolean
  document_uuids: string[]
  /** The person's documents the item was used on, by title, so the card can say what would go along. */
  documents: { uuid: string; title: string }[]
  what_it_produced: string
}

/** The tool result's `debrief_offer`, or null when it isn't one this card can act on. */
export function readDebriefOffer(value: unknown): DebriefOfferInfo | null {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  if (typeof raw.item_ref !== 'string' || !raw.item_ref || typeof raw.item_name !== 'string') return null
  if (!KINDS.includes(raw.item_kind as EvaluationItemKind)) return null
  const uuids = Array.isArray(raw.document_uuids) ? raw.document_uuids.filter((u): u is string => typeof u === 'string') : []
  const titled = Array.isArray(raw.documents)
    ? raw.documents.flatMap(d => (d && typeof d === 'object' && typeof (d as { uuid?: unknown }).uuid === 'string'
      ? [{ uuid: (d as { uuid: string }).uuid, title: typeof (d as { title?: unknown }).title === 'string' ? (d as { title: string }).title : 'Untitled' }]
      : []))
    : []
  return {
    item_kind: raw.item_kind as EvaluationItemKind,
    item_ref: raw.item_ref,
    item_name: raw.item_name,
    resume: raw.resume === true,
    document_uuids: uuids,
    // An offer made before titles were sent still lists its files, unnamed.
    documents: titled.length ? titled : uuids.map((uuid, index) => ({ uuid, title: `File ${index + 1}` })),
    what_it_produced: typeof raw.what_it_produced === 'string' ? raw.what_it_produced : '',
  }
}

/**
 * Offered by chat after a sample-library item was used in this conversation.
 * Clicking is the person's choice to debrief, and to have that conversation
 * read by the catalog team, so the card says so before the button. The
 * debrief opens as its own conversation; this one stays private.
 */
export function DebriefOffer({ offer }: { offer: DebriefOfferInfo }) {
  const navigate = useNavigate()
  const [opening, setOpening] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // Chat's summary of this conversation goes to the catalog team only if the
  // person, having read it, leaves it in.
  const [withSummary, setWithSummary] = useState(true)
  // Shown on a "continue" card too: if that debrief's conversation has since
  // been deleted, a new one starts, and it should not start empty. A debrief
  // that really is resumed ignores them.
  const summary = offer.what_it_produced
  // Their files go along only if they leave them in: the debrief's chat can
  // read them, and the catalog team can read that chat.
  const documents = offer.documents
  const [withDocuments, setWithDocuments] = useState(true)

  const start = async () => {
    if (opening) return
    setOpening(true)
    setError(null)
    try {
      const opened = await openSampleDebrief({
        item_kind: offer.item_kind, item_ref: offer.item_ref,
        document_uuids: withDocuments ? documents.map(d => d.uuid) : [],
        what_it_produced: withSummary ? summary : '',
      })
      if (!opened.started) parkEvaluationKickoff(opened.conversation_uuid, opened.documents)
      navigate({
        to: '/',
        search: {
          mode: 'chat', tab: undefined, workflow: undefined, extraction: undefined, automation: undefined,
          kb: undefined, project: undefined, workflow_share_token: undefined, conversation: opened.conversation_uuid,
        },
      })
      // The card stays in this conversation: it can open the debrief again.
      setOpening(false)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'That didn’t open. Try again in a moment.')
      setOpening(false)
    }
  }

  return (
    <section className="debrief-offer" aria-label={`Tell us how ${offer.item_name} went`}>
      <span className="debrief-offer-icon"><MessagesSquare size={18} aria-hidden="true" /></span>
      <div className="debrief-offer-copy">
        <strong>How did “{offer.item_name}” work for you?</strong>
        <p>
          It’s a sample, meant to be tried and adapted. Tell us what worked and what you’d change: about ten minutes
          of short questions, and you can stop and come back.
        </p>
        <p className="debrief-offer-notice">
          It opens as a separate conversation that the catalog team can read.
          {summary || documents.length ? ' This conversation stays private, apart from what you leave ticked below.' : ' This conversation stays private.'}
        </p>
        {documents.length > 0 && (
          <div className="debrief-offer-summary">
            <label>
              <input type="checkbox" checked={withDocuments} disabled={opening} onChange={event => setWithDocuments(event.target.checked)} />
              <span>Attach {documents.length === 1 ? 'the file' : `the ${documents.length} files`} it was used on</span>
            </label>
            <ul aria-label="The files that would be attached">
              {documents.map(doc => <li key={doc.uuid}>{doc.title}</li>)}
            </ul>
            <small>Chat in the debrief can read and quote {documents.length === 1 ? 'it' : 'them'}, in a conversation the catalog team can read.</small>
          </div>
        )}
        {summary && (
          <div className="debrief-offer-summary">
            <label>
              <input type="checkbox" checked={withSummary} disabled={opening} onChange={event => setWithSummary(event.target.checked)} />
              <span>Send the catalog team chat’s summary of what it produced here</span>
            </label>
            <blockquote aria-label="The summary that would be sent">{summary}</blockquote>
            <small>The catalog team can read it as soon as the debrief opens, before you submit anything.</small>
          </div>
        )}
        {error && <p role="alert">{error}</p>}
        <div className="debrief-offer-actions">
          <button type="button" onClick={start} disabled={opening}>
            {opening ? 'Opening…' : offer.resume ? 'Continue the debrief' : 'Tell us how it went'}
          </button>
        </div>
      </div>
    </section>
  )
}

/**
 * The evaluator's choice to be named on the item. Saved by the box itself,
 * straight away, so it is theirs and not something chat can set. Shown on
 * the Submit feedback card before and after it is decided, so the name can
 * be taken back. The card keeps the answer it was made with, so the box
 * shows the saved choice, read when it appears, and nothing until then.
 */
export function CreditChoice({ evaluationUuid, creditAs }: { evaluationUuid: string; creditAs: string }) {
  const [state, setState] = useState<{ checked: boolean; as: string; removed: boolean } | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setError(null)
    try {
      const saved = await getEvaluationCredit(evaluationUuid)
      setState({ checked: saved.credit_opt_in, as: saved.credit_opt_in ? saved.credit_label : saved.credit_as, removed: saved.credit_removed })
    } catch {
      setError('Your current choice couldn’t be read.')
    }
  }, [evaluationUuid])
  useEffect(() => { void load() }, [load])

  const change = async (next: boolean) => {
    if (saving || !state) return
    setSaving(true)
    setError(null)
    try {
      const saved = await setEvaluationCredit(evaluationUuid, next)
      setState({ checked: saved.credit_opt_in, as: saved.credit_opt_in ? saved.credit_label : saved.credit_as, removed: saved.credit_removed })
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'That choice wasn’t saved. Try again.')
    } finally {
      setSaving(false)
    }
  }

  if (state?.removed) {
    return <div className="credit-choice"><p>The catalog team took your name off this item. You are counted, not named.</p></div>
  }
  const shownAs = state?.as || creditAs
  return (
    <div className="credit-choice">
      {state ? (
        <label>
          <input type="checkbox" checked={state.checked} disabled={saving} onChange={event => { void change(event.target.checked) }} />
          <span>
            Show my name on this item{shownAs ? <> as “{shownAs}”</> : null}
            <small>
              {state.checked
                ? 'People deciding whether to use it see you helped improve it. Untick to take your name off; it comes off at once.'
                : 'People deciding whether to use it will see you helped improve it. Left unticked, you are counted but not named.'}
            </small>
          </span>
        </label>
      ) : !error && <p aria-live="polite">Checking whether your name is shown on this item…</p>}
      {error && <p role="alert">{error} {!state && <button type="button" onClick={() => { void load() }}>Try again</button>}</p>}
    </div>
  )
}
