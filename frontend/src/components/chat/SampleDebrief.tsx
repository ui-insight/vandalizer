import { useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { MessagesSquare } from 'lucide-react'
import { openSampleDebrief, setEvaluationCredit, type EvaluationItemKind } from '../../api/catalogEvaluations'
import { parkEvaluationKickoff } from '../../lib/evaluationKickoff'

const KINDS: EvaluationItemKind[] = ['workflow', 'search_set', 'skill', 'knowledge_base']

export interface DebriefOfferInfo {
  item_kind: EvaluationItemKind
  item_ref: string
  item_name: string
  resume: boolean
  document_uuids: string[]
  what_it_produced: string
}

/** The tool result's `debrief_offer`, or null when it isn't one this card can act on. */
export function readDebriefOffer(value: unknown): DebriefOfferInfo | null {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  if (typeof raw.item_ref !== 'string' || !raw.item_ref || typeof raw.item_name !== 'string') return null
  if (!KINDS.includes(raw.item_kind as EvaluationItemKind)) return null
  return {
    item_kind: raw.item_kind as EvaluationItemKind,
    item_ref: raw.item_ref,
    item_name: raw.item_name,
    resume: raw.resume === true,
    document_uuids: Array.isArray(raw.document_uuids) ? raw.document_uuids.filter((u): u is string => typeof u === 'string') : [],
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

  const start = async () => {
    if (opening) return
    setOpening(true)
    setError(null)
    try {
      const opened = await openSampleDebrief({
        item_kind: offer.item_kind, item_ref: offer.item_ref,
        document_uuids: offer.document_uuids, what_it_produced: offer.what_it_produced,
      })
      if (!opened.started) parkEvaluationKickoff(opened.conversation_uuid, opened.documents)
      navigate({
        to: '/',
        search: {
          mode: 'chat', tab: undefined, workflow: undefined, extraction: undefined, automation: undefined,
          kb: undefined, project: undefined, workflow_share_token: undefined, conversation: opened.conversation_uuid,
        },
      })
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
          It opens as a separate conversation that the catalog team can read. This conversation stays private.
        </p>
        {error && <p role="alert">{error}</p>}
      </div>
      <button type="button" onClick={start} disabled={opening}>
        {opening ? 'Opening…' : offer.resume ? 'Continue the debrief' : 'Tell us how it went'}
      </button>
    </section>
  )
}

/**
 * On the Submit feedback card: the evaluator's choice to be named on the
 * item. Saved by the box itself, straight away, so it is theirs and not
 * something chat can set; it can be changed after submitting too.
 */
export function CreditChoice({ evaluationUuid, initial, creditAs }: { evaluationUuid: string; initial: boolean; creditAs: string }) {
  const [checked, setChecked] = useState(initial)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const change = async (next: boolean) => {
    if (saving) return
    setSaving(true)
    setError(null)
    setChecked(next)
    try {
      const saved = await setEvaluationCredit(evaluationUuid, next)
      setChecked(saved.credit_opt_in)
    } catch (reason) {
      setChecked(!next)
      setError(reason instanceof Error ? reason.message : 'That choice wasn’t saved. Try again.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="credit-choice">
      <label>
        <input type="checkbox" checked={checked} disabled={saving} onChange={event => { void change(event.target.checked) }} />
        <span>
          Show my name on this item{creditAs ? <> as “{creditAs}”</> : null}
          <small>People deciding whether to use it will see you helped improve it. Left unticked, you are counted but not named.</small>
        </span>
      </label>
      {error && <p role="alert">{error}</p>}
    </div>
  )
}
