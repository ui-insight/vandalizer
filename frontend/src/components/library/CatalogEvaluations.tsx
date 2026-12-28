import { useCallback, useRef, useState, type FormEvent } from 'react'
import { ClipboardCheck, Copy, FileText, House, Mail, MessagesSquare, X } from 'lucide-react'
import { FocusTrap } from '../shared/PanelFocusTrap'
import { usePanelEffect } from '../shared/usePanelEffect'
import { useAdminQuery } from '../admin/shared/useAdminQuery'
import { DocumentPickerDialog } from '../shared/DocumentPickerDialog'
import { useToast } from '../../contexts/ToastContext'
import { useConfirm } from '../shared/useConfirm'
import { queryClient } from '../../lib/queryClient'
import {
  HOME_EVALUATION_REQUESTS_KEY, createEvaluationInvite, createEvaluationRequest, getEvaluationSettings, listEvaluationInvites, removeEvaluationCredit, replyToEvaluator, resendEvaluationInvite,
  revokeEvaluationInvite, saveEvaluationSettings,
  type CatalogEvaluation, type EvaluationDocumentMode, type EvaluationInvite, type EvaluationInviteStatus,
} from '../../api/catalogEvaluations'
import { EvaluationReportBody, VERDICT_LABELS } from './EvaluationReportBody'
import { ChangeFollowups, EvaluationTranscriptPanel, ItemSummaryTable } from './EvaluationAudit'
import type { VerifiedCatalogItem } from '../../types/library'

/** How an invite and its results refer to a catalog row. */
export function evaluationTarget(item: VerifiedCatalogItem) {
  const isSkill = item.kind === 'search_set' && item.set_type === 'prompt'
  return {
    inviteKind: item.kind as 'workflow' | 'search_set' | 'knowledge_base',
    // Invites store what chat tools take: a workflow's id, otherwise the uuid.
    ref: item.kind === 'workflow' ? item.item_id : (item.source_uuid || item.item_id),
    evaluationKind: isSkill ? 'skill' : item.kind,
  }
}

const STATUS_LABELS: Record<EvaluationInviteStatus, string> = {
  created: 'Not emailed', sent: 'Sent', in_progress: 'In progress', submitted: 'Submitted', expired: 'Expired', revoked: 'Turned off',
  open: 'On Home',
}
const STATUS_STYLES: Record<EvaluationInviteStatus, string> = {
  created: 'bg-amber-50 text-amber-800 border-amber-200', sent: 'bg-gray-50 text-gray-700 border-gray-200',
  in_progress: 'bg-blue-50 text-blue-700 border-blue-200', submitted: 'bg-green-50 text-green-700 border-green-200',
  expired: 'bg-gray-50 text-gray-500 border-gray-200', revoked: 'bg-gray-50 text-gray-500 border-gray-200',
  open: 'bg-blue-50 text-blue-700 border-blue-200',
}

const AUDIENCE_CARD = 'flex min-w-0 flex-col rounded-lg border border-gray-200 bg-white'

function Modal({ label, onClose, busy = false, children, wide = false }: {
  label: string; onClose: () => void; busy?: boolean; children: React.ReactNode; wide?: boolean
}) {
  const dialogRef = useRef<HTMLDivElement>(null)
  usePanelEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => { if (e.key === 'Escape' && !busy) onClose() }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [onClose, busy])
  return (
    <div className="fixed inset-0 bg-black/40 flex items-center justify-center p-4" style={{ zIndex: 700 }}>
      <FocusTrap focusTrapOptions={{ allowOutsideClick: true, escapeDeactivates: false, fallbackFocus: () => dialogRef.current!, tabbableOptions: { displayCheck: 'none' } }}>
        <div ref={dialogRef} tabIndex={-1} role="dialog" aria-modal="true" aria-label={label}
          className={`bg-white rounded-lg shadow-xl w-full max-h-[90dvh] min-w-0 flex flex-col ${wide ? 'max-w-3xl' : 'max-w-xl'}`}>
          <div className="flex items-center justify-between px-5 py-4 border-b border-gray-200">
            <h3 className="text-base font-semibold text-gray-900">{label}</h3>
            <button type="button" disabled={busy} onClick={onClose} aria-label="Close" className="p-1 rounded hover:bg-gray-100 text-gray-500">
              <X className="h-5 w-5" />
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-5 pb-8">{children}</div>
        </div>
      </FocusTrap>
    </div>
  )
}

function InviteForm({ item, onInvited, audience = 'person' }: {
  item: VerifiedCatalogItem; onInvited: (invite: EvaluationInvite) => void
  /** 'everyone': add the item to the evaluation requests on Home instead of emailing one person. */
  audience?: 'person' | 'everyone'
}) {
  const forEveryone = audience === 'everyone'
  const isKB = item.kind === 'knowledge_base'
  const { toast } = useToast()
  const target = evaluationTarget(item)
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [note, setNote] = useState('')
  const [mode, setMode] = useState<EvaluationDocumentMode>(isKB ? 'none' : 'upload')
  const [docs, setDocs] = useState<{ uuid: string; title: string }[]>([])
  const [picking, setPicking] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const pending = useRef(false)
  const needsDocs = mode === 'provided' || mode === 'synthetic'
  const modeOptions: [EvaluationDocumentMode, string][] = isKB
    ? [
        ['none', 'No document needed (ask questions directly)'],
        ['upload', forEveryone ? 'People use their own' : 'They upload their own'],
        ['provided', 'A document I choose'],
        ['synthetic', 'A synthetic document I choose'],
      ]
    : [
        ['upload', forEveryone ? 'People use their own' : 'They upload their own'],
        ['provided', 'A document I choose'],
        ['synthetic', 'A synthetic document I choose'],
      ]

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (pending.current) return
    if (needsDocs && docs.length === 0) { setError(forEveryone ? 'Choose a document, or let people use their own.' : 'Choose a document, or ask them to upload their own.'); return }
    pending.current = true; setSending(true); setError(null)
    try {
      if (forEveryone) {
        const request = await createEvaluationRequest({
          item_kind: target.inviteKind, item_id: item.item_id, note: note.trim(), document_mode: mode,
          document_uuids: needsDocs ? docs.map(d => d.uuid) : [],
        })
        toast('Added to the evaluation requests on Home.', 'success')
        void queryClient.invalidateQueries({ queryKey: HOME_EVALUATION_REQUESTS_KEY })
        setNote(''); setDocs([])
        onInvited(request)
        return
      }
      const invite = await createEvaluationInvite({
        item_kind: target.inviteKind, item_id: item.item_id, invitee_email: email.trim(), invitee_name: name.trim(),
        note: note.trim(), document_mode: mode, document_uuids: needsDocs ? docs.map(d => d.uuid) : [],
      })
      toast(invite.email_sent_at ? `Invite emailed to ${invite.invitee_email}.` : 'Invite created, but the email was not sent. Copy the link below.', invite.email_sent_at ? 'success' : 'info')
      setEmail(''); setName(''); setNote(''); setDocs([])
      onInvited(invite)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The invite could not be created.')
    } finally { pending.current = false; setSending(false) }
  }

  const field = 'w-full min-w-0 rounded-md border border-gray-300 bg-white px-2.5 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-slate-600'
  return (
    <form onSubmit={submit} className="flex flex-1 flex-col gap-3 p-4">
      {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
      {!forEveryone && <div className="grid gap-2 min-[400px]:grid-cols-[3fr_2fr]">
        <label className="min-w-0 text-sm text-gray-700">Email
          <input type="email" required value={email} onChange={e => setEmail(e.target.value)} disabled={sending} className={`${field} mt-1 block`} />
        </label>
        <label className="min-w-0 text-sm text-gray-700">Name (optional)
          <input type="text" value={name} onChange={e => setName(e.target.value)} disabled={sending} className={`${field} mt-1 block`} />
        </label>
      </div>}
      <fieldset className="text-sm text-gray-700" disabled={sending}>
        <legend className="mb-1 font-medium text-gray-900">Document to try it on</legend>
        {modeOptions.map(([value, label]) => (
          <label key={value} className="flex items-start gap-2 py-0.5">
            <input type="radio" name={`evaluation-document-mode-${audience}`} value={value} checked={mode === value} onChange={() => setMode(value)}
              className="mt-0.5 shrink-0 accent-slate-700" />
            {label}
          </label>
        ))}
      </fieldset>
      {needsDocs && (
        <div className="rounded-md border border-gray-200 bg-gray-50 p-3 text-sm">
          {docs.length === 0 ? <p className="text-gray-500">No document chosen.</p> : (
            <ul className="space-y-1">
              {docs.map(d => (
                <li key={d.uuid} className="flex items-center justify-between gap-2">
                  <span className="flex min-w-0 items-center gap-1.5"><FileText className="h-4 w-4 shrink-0 text-gray-400" /><span className="truncate">{d.title}</span></span>
                  <button type="button" className="text-xs text-gray-500 underline" onClick={() => setDocs(prev => prev.filter(x => x.uuid !== d.uuid))}>Remove</button>
                </li>
              ))}
            </ul>
          )}
          <button type="button" className="mt-2 text-sm underline" onClick={() => setPicking(true)} disabled={sending}>Choose documents</button>
          <p className="mt-2 text-xs text-gray-500">{forEveryone
            ? 'Everyone who can see the request can open these documents. Each person who tries it gets their own copy.'
            : 'Anyone with the link can open the evaluation and read these documents. The evaluator gets their own copy.'}</p>
        </div>
      )}
      <label className="block text-sm text-gray-700">{forEveryone ? 'Note shown with the request (optional)' : 'Note to them (optional)'}
        <textarea value={note} onChange={e => setNote(e.target.value)} rows={2} maxLength={2000} disabled={sending} className={`${field} mt-1 block resize-none`} />
      </label>
      <div className="mt-auto pt-1 shrink-0">
        <button type="submit" disabled={sending}
          className="rounded-md bg-gray-900 px-3 py-2 text-left text-sm font-medium text-white enabled:hover:bg-gray-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-600 disabled:opacity-50">
          {sending ? (forEveryone ? 'Adding...' : 'Sending...') : (forEveryone ? 'Add to evaluation requests' : 'Send invite')}
        </button>
      </div>
      {picking && (
        <DocumentPickerDialog
          title="Choose documents for the evaluation"
          zIndex={800}
          excludeUuids={docs.map(d => d.uuid)}
          onClose={() => setPicking(false)}
          onSelect={chosen => { setDocs(prev => [...prev, ...chosen.map(d => ({ uuid: d.uuid, title: d.title }))].slice(0, 10)); setPicking(false) }}
        />
      )}
    </form>
  )
}

/** Write back to the evaluator: a thank-you, or what changed because of their report. */
function EvaluationReplies({ evaluation, onChanged }: { evaluation: CatalogEvaluation; onChanged?: () => void }) {
  const { toast } = useToast()
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const [replies, setReplies] = useState(evaluation.replies ?? [])
  if (evaluation.status !== 'submitted') return null
  const send = async (e: FormEvent) => {
    e.preventDefault()
    if (!text.trim()) return
    setSending(true)
    try {
      const updated = await replyToEvaluator(evaluation.uuid, text.trim())
      setReplies(updated.replies); setText(''); onChanged?.()
      toast(updated.replies.at(-1)?.emailed ? 'Sent. They got it by email and in Vandalizer.' : 'Sent in Vandalizer. The email could not be sent.', 'success')
    } catch (err) { toast(err instanceof Error ? err.message : 'Could not send.', 'error') }
    finally { setSending(false) }
  }
  const who = evaluation.evaluator_name || evaluation.evaluator_email
  return (
    <div className="border-t border-gray-100 pt-3">
      {replies.length > 0 && (
        <ul className="mb-2 space-y-1 text-sm">
          {replies.map((r, i) => <li key={i}><span className="text-xs text-gray-500">{r.by_name} wrote:</span> {r.text}</li>)}
        </ul>
      )}
      <form onSubmit={send}>
        <label htmlFor={`reply-${evaluation.uuid}`} className="text-xs font-semibold text-gray-700">Write back to {who}</label>
        <textarea id={`reply-${evaluation.uuid}`} value={text} onChange={e => setText(e.target.value)} rows={2} maxLength={2000}
          placeholder="Thank them, or tell them what you changed because of their report."
          className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm" />
        <div className="flex justify-end">
          <button type="submit" disabled={sending || !text.trim()} className="rounded-md bg-gray-900 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50">
            {sending ? 'Sending...' : 'Send'}
          </button>
        </div>
      </form>
    </div>
  )
}

/** The name an evaluator chose to show on the item, and the catalog team's way to take it off. */
function EvaluationCreditLine({ evaluation, onChanged }: { evaluation: CatalogEvaluation; onChanged?: () => void }) {
  const [removed, setRemoved] = useState(evaluation.credit_removed === true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  if (removed) return <p className="text-xs text-gray-600">Their name was taken off this item by the catalog team.</p>
  if (!evaluation.credit_opt_in || !evaluation.credit_label) return null
  const remove = async () => {
    setBusy(true); setError(null)
    try {
      await removeEvaluationCredit(evaluation.uuid)
      setRemoved(true); onChanged?.()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'That name wasn’t removed. Try again.')
    } finally {
      setBusy(false)
    }
  }
  return (
    <p className="text-xs text-gray-600">
      They chose to be named on this item as “{evaluation.credit_label}”. Everyone about to use the item sees it.{' '}
      <button type="button" disabled={busy} onClick={() => { void remove() }} className="font-medium text-red-700 underline disabled:opacity-60">
        {busy ? 'Removing…' : 'Remove name'}
      </button>
      {error && <span role="alert" className="ml-1 text-red-700">{error}</span>}
    </p>
  )
}

function hasReportContent(report: CatalogEvaluation['report'] | undefined): boolean {
  if (!report) return false
  return Boolean(
    report.verdict
    || report.current_practice?.text
    || report.what_worked?.text
    || report.what_was_wrong?.text
    || report.what_is_missing?.text
    || report.verdict_reason?.text
    || report.task_frequency
    || (report.corrections?.length ?? 0) > 0
    || (report.suggested_changes?.length ?? 0) > 0
    || (report.open_questions?.length ?? 0) > 0,
  )
}

function formatEvaluationDate(iso: string | null | undefined): string | null {
  if (!iso) return null
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? null : date.toLocaleDateString()
}

export function EvaluationReportView({ evaluation, onChanged }: { evaluation: CatalogEvaluation; onChanged?: () => void }) {
  const emptyInProgress = evaluation.status !== 'submitted' && !hasReportContent(evaluation.report)
  const startedLabel = formatEvaluationDate(evaluation.started_at)
  const updatedLabel = formatEvaluationDate(evaluation.updated_at)
  return (
    <div className="space-y-3">
      {evaluation.item_problem && (
        <p className="rounded border border-amber-200 bg-amber-50 px-2 py-1 text-xs text-amber-800">
          The item didn't run for them: {evaluation.item_problem}
        </p>
      )}
      {evaluation.prior_run_note && (
        <div className="rounded border border-slate-200 bg-slate-50 px-2 py-1 text-xs text-slate-700">
          <p className="font-medium">What chat said the item produced in their own chat</p>
          <p className="whitespace-pre-wrap wrap-anywhere">{evaluation.prior_run_note}</p>
          <p className="text-slate-500">Chat's account, written before the debrief. It is not a record of the run.</p>
        </div>
      )}
      {emptyInProgress ? (
        <p className="text-sm text-gray-500">
          In progress{startedLabel ? ` · started ${startedLabel}` : ''}{updatedLabel && updatedLabel !== startedLabel ? ` · last active ${updatedLabel}` : ''} — no answers saved yet.
        </p>
      ) : (
        <EvaluationReportBody report={evaluation.report}
          changesSlot={evaluation.status === 'submitted' ? <ChangeFollowups evaluation={evaluation} /> : undefined} />
      )}
      <EvaluationTranscriptPanel evaluation={evaluation} />
      <EvaluationCreditLine evaluation={evaluation} onChanged={onChanged} />
      {evaluation.status !== 'submitted' && evaluation.progress_note && (
        <p className="text-xs text-gray-500">Not submitted yet. Next step: {evaluation.progress_note}</p>
      )}
      <EvaluationReplies evaluation={evaluation} onChanged={onChanged} />
    </div>
  )
}

export function EvaluationInviteList({ invites, onChanged, showItem = false, focusEvaluation }: {
  invites: EvaluationInvite[]; onChanged: () => void; showItem?: boolean
  /** A report to open on arrival (a notification links to it). */
  focusEvaluation?: string
}) {
  const { toast } = useToast()
  const confirm = useConfirm()
  const [open, setOpen] = useState<string | null>(focusEvaluation ?? null)
  const [busy, setBusy] = useState<string | null>(null)

  const copyLink = async (invite: EvaluationInvite) => {
    if (!invite.url) return
    try { await navigator.clipboard.writeText(invite.url); toast('Evaluation link copied.', 'success') }
    catch { toast('Could not copy the link.', 'error') }
  }
  const act = async (invite: EvaluationInvite, action: 'resend' | 'revoke') => {
    if (busy) return
    const isRequest = invite.audience === 'everyone'
    if (action === 'revoke' && !await confirm(isRequest ? {
      title: 'Take this request off Home?', message: <>Nobody new will be able to start it. People partway through can still finish, and reports already submitted are kept.</>,
      confirmLabel: 'Take off Home', destructive: true,
    } : {
      title: 'Turn off this link?', message: <>Nobody will be able to start or resume this evaluation from it. Reports already submitted are kept.</>,
      confirmLabel: 'Turn off', destructive: true,
    })) return
    setBusy(invite.uuid)
    try {
      if (action === 'resend') {
        const result = await resendEvaluationInvite(invite.uuid)
        toast(result.sent ? `Invite emailed to ${invite.invitee_email}.` : (result.email_error || 'The email was not sent.'), result.sent ? 'success' : 'error')
      } else {
        await revokeEvaluationInvite(invite.uuid)
        if (isRequest) void queryClient.invalidateQueries({ queryKey: HOME_EVALUATION_REQUESTS_KEY })
      }
      onChanged()
    } catch (reason) {
      toast(reason instanceof Error ? reason.message : 'That did not work. Try again.', 'error')
    } finally { setBusy(null) }
  }

  if (invites.length === 0) return <p role="status" className="py-6 text-center text-sm text-gray-500">No evaluations yet.</p>
  return (
    <ul className="divide-y divide-gray-100">
      {invites.map(invite => {
        const usable = invite.status !== 'expired' && invite.status !== 'revoked'
        // A Home request and an item's debriefs are both one row with many evaluators.
        const isDebrief = invite.audience === 'debrief'
        const isRequest = invite.audience === 'everyone' || isDebrief
        const status = <span className={`rounded border px-1.5 py-0.5 text-xs ${STATUS_STYLES[invite.status]}`}>{STATUS_LABELS[invite.status]}</span>
        const created = new Date(invite.created_at).toLocaleDateString()
        return (
          <li key={invite.uuid} className="py-3">
            <div className={isRequest ? 'rounded-lg border border-slate-200 bg-slate-50 p-3 sm:p-4' : undefined}>
              {isRequest ? (
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex w-full min-w-0 items-start gap-3 sm:w-auto sm:flex-1">
                    <div className="grid h-9 w-9 shrink-0 place-items-center rounded-md border border-slate-200 bg-white text-slate-600">
                      {isDebrief ? <MessagesSquare className="h-4 w-4" aria-hidden="true" /> : <House className="h-4 w-4" aria-hidden="true" />}
                    </div>
                    <div className="min-w-0 wrap-anywhere">
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        <span className="text-sm font-semibold text-gray-900">{showItem ? invite.item_name : isDebrief ? 'Debriefs from people’s own chats' : 'Evaluation request'}</span>
                        <span className="text-xs font-medium text-slate-600">{isDebrief ? (showItem ? 'Debriefs from people’s own chats' : '') : STATUS_LABELS[invite.status]}</span>
                      </div>
                      <p className="mt-1 text-xs text-slate-600">
                        {invite.evaluations.length === 1 ? '1 person' : `${invite.evaluations.length} people`} {isDebrief ? 'used it and chose to report back · first' : 'tried it ·'} {created}
                      </p>
                    </div>
                  </div>
                  {usable && !isDebrief && (
                    <button type="button" disabled={busy !== null} onClick={() => act(invite, 'revoke')}
                      className="ml-12 shrink-0 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 enabled:hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-600 disabled:opacity-50 sm:ml-0">
                      Take off Home
                    </button>
                  )}
                </div>
              ) : (
                <div className="flex flex-wrap items-center gap-2">
                  {status}
                  {showItem && <span className="text-sm font-medium text-gray-900">{invite.item_name}</span>}
                  <span className="text-sm text-gray-700">{invite.invitee_name || invite.invitee_email}</span>
                  <span className="text-xs text-gray-500">{created}</span>
                  <span className="ml-auto flex items-center gap-2 text-xs">
                    {invite.url && <button type="button" className="inline-flex items-center gap-1 underline" onClick={() => copyLink(invite)}><Copy className="h-3 w-3" />Copy link</button>}
                    {usable && invite.evaluations.length === 0 && <button type="button" disabled={busy !== null} className="underline" onClick={() => act(invite, 'resend')}>Resend</button>}
                    {usable && <button type="button" disabled={busy !== null} className="text-red-700 underline" onClick={() => act(invite, 'revoke')}>Turn off</button>}
                  </span>
                </div>
              )}
              {invite.email_error && <p className="mt-1 text-xs text-amber-700">{invite.email_error}</p>}
              {invite.organization_limited && invite.evaluations.length === 0 && (
                <p className="mt-1 text-xs text-amber-700">This item is limited to certain organizations; someone outside them can&apos;t open the evaluation.</p>
              )}
              {invite.evaluations.length > 0 && (
                <ul aria-label={isDebrief ? 'People who debriefed this item' : isRequest ? 'Evaluators for the Home request' : undefined}
                  className={isRequest ? 'mt-3 divide-y divide-slate-200 rounded-md border border-slate-200 bg-white' : undefined}>
                  {invite.evaluations.map(evaluation => (
                    <li key={evaluation.uuid} className={isRequest ? 'p-3' : 'mt-2 rounded border border-gray-200 p-3'}>
                      <button type="button" aria-expanded={open === evaluation.uuid}
                        className="flex w-full flex-wrap items-center gap-2 rounded-sm text-left text-sm wrap-anywhere focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-600"
                        onClick={() => setOpen(prev => prev === evaluation.uuid ? null : evaluation.uuid)}>
                        <span className="font-medium">{evaluation.evaluator_name || evaluation.evaluator_email}</span>
                        {!isRequest && evaluation.evaluator_email && evaluation.evaluator_email.toLowerCase() !== invite.invitee_email.toLowerCase() && (
                          <span className="text-xs text-amber-700">(not the invitee: the link was forwarded)</span>
                        )}
                        <span className="text-xs text-gray-500">
                          {evaluation.status === 'submitted'
                            ? (() => {
                                const submitted = formatEvaluationDate(evaluation.submitted_at)
                                return submitted ? `Submitted ${submitted}` : 'Submitted'
                              })()
                            : (() => {
                                const started = formatEvaluationDate(evaluation.started_at)
                                const updated = formatEvaluationDate(evaluation.updated_at)
                                return `In progress${started ? ` · started ${started}` : ''}${updated && updated !== started ? ` · updated ${updated}` : ''}`
                              })()}
                        </span>
                        {evaluation.report.verdict && <span className="text-xs">{VERDICT_LABELS[evaluation.report.verdict]}</span>}
                        {evaluation.used_own_documents && <span className="text-xs text-gray-500">· also tried their own document</span>}
                        {evaluation.item_problem && <span className="text-xs text-amber-700">· item didn't run</span>}
                        <span className="ml-auto text-xs underline">{open === evaluation.uuid ? 'Hide report' : 'Show report'}</span>
                      </button>
                      {open === evaluation.uuid && <div className="mt-3"><EvaluationReportView evaluation={evaluation} onChanged={onChanged} /></div>}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </li>
        )
      })}
    </ul>
  )
}

/** Invite evaluators and see their reports for a catalog item. */
export function ItemEvaluationsDialog({ item, onClose }: { item: VerifiedCatalogItem; onClose: () => void }) {
  const target = evaluationTarget(item)
  const request = useCallback(() => listEvaluationInvites({ item_kind: target.evaluationKind, item_ref: target.ref }), [target.evaluationKind, target.ref])
  const { data, error, loading, load } = useAdminQuery(request)
  const activeRequest = (data ?? []).find(invite => invite.audience === 'everyone' && invite.status === 'open')
  const byEmail = (
    <section key="email" aria-label="Invite someone by email" className={AUDIENCE_CARD}>
      <div className="rounded-t-lg border-b border-gray-200 bg-gray-50 p-4">
        <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
          <Mail className="h-4 w-4 shrink-0 text-slate-600" aria-hidden="true" />
          Invite someone by email
        </h4>
        <p className="mt-1 text-sm text-gray-600">Send one person a link. They can create an account from it.</p>
      </div>
      <InviteForm item={item} onInvited={() => load()} />
    </section>
  )
  const evaluations = (
    <section key="evaluations" className={activeRequest ? undefined : 'mt-2 border-t border-gray-200 pt-4 sm:col-span-2'} aria-label="Evaluations of this item">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <h4 className="text-sm font-semibold text-gray-900">Evaluations of this item</h4>
        {activeRequest && <section aria-label="Ask everyone to try it" className="text-xs text-slate-600">
          People with access can try this item from Home.
        </section>}
      </div>
      {error ? <p role="alert" className="text-sm text-red-800">{error} <button onClick={load} className="underline">Retry</button></p>
        : loading && !data ? <p role="status" className="py-4 text-sm text-gray-500">Loading...</p>
          : <EvaluationInviteList invites={data ?? []} onChanged={load} />}
    </section>
  )
  return (
    <Modal label={`Evaluate ${item.display_name || item.name}`} onClose={onClose} wide>
      <p className="mb-4 max-w-prose text-sm text-gray-600">
        {item.kind === 'knowledge_base'
          ? 'The evaluator asks this knowledge base real questions from their work, tells the assistant how well the answers held up, and files a report here after approving it.'
          : 'The assistant runs the tool on a document, asks how well it worked, and files a report here after the evaluator approves it.'}
      </p>
      <div className={activeRequest ? 'grid gap-4' : 'grid gap-3 sm:grid-cols-2'}>
        {!activeRequest && <section aria-label="Ask everyone to try it" className={AUDIENCE_CARD}>
          <div className="rounded-t-lg border-b border-gray-200 bg-gray-50 p-4">
            <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
              <House className="h-4 w-4 shrink-0 text-slate-600" aria-hidden="true" />
              Ask everyone to try it
            </h4>
            <p className="mt-1 text-sm text-gray-600">Post this item on Home so people with access can choose to try it.</p>
          </div>
          <InviteForm item={item} audience="everyone" onInvited={() => load()} />
        </section>}
        {activeRequest ? [evaluations, byEmail] : [byEmail, evaluations]}
      </div>
    </Modal>
  )
}

export function EvaluateButton({ onClick }: { onClick: () => void }) {
  return (
    <button onClick={onClick} className="p-1.5 rounded hover:bg-gray-100 text-gray-500" title="Invite to evaluate" aria-label="Invite to evaluate">
      <ClipboardCheck className="h-4 w-4" />
    </button>
  )
}

/** Every evaluation across the catalog, newest first. */
/** What evaluators are told about their documents: on the link page, and by chat when they ask. */
function DataStatement() {
  const { toast } = useToast()
  const { data, load } = useAdminQuery(getEvaluationSettings)
  const [draft, setDraft] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  if (!data) return null
  const text = draft ?? data.data_statement
  const save = async () => {
    setSaving(true)
    try { await saveEvaluationSettings(text); setDraft(null); load(); toast('Saved. Evaluators see this from now on.', 'success') }
    catch (e) { toast(e instanceof Error ? e.message : 'Could not save.', 'error') }
    finally { setSaving(false) }
  }
  return (
    <details className="mb-4 rounded-md border border-gray-200 p-3">
      <summary className="cursor-pointer text-sm font-medium text-gray-800">
        What evaluators are told about their documents{!data.data_statement && <span className="ml-1.5 font-normal text-amber-700">(not written yet)</span>}
      </summary>
      <p className="mt-2 text-xs text-gray-600">
        Shown on the evaluation link page, and used by the assistant when someone asks who sees their files or whether anything trains a model.
        Until it's written, the assistant says it doesn't have that policy and points them to you.
      </p>
      {data.can_edit ? (
        <>
          <label htmlFor="evaluation-data-statement" className="sr-only">What evaluators are told about their documents</label>
          <textarea id="evaluation-data-statement" value={text} maxLength={2000} rows={4} onChange={e => setDraft(e.target.value)}
            placeholder="For example: Documents you upload stay in your own files. Our admins can see files for support. Models are hosted by …, which does not train on your data."
            className="mt-2 w-full rounded-md border border-gray-300 px-3 py-2 text-sm" />
          <div className="mt-2 flex justify-end">
            <button type="button" onClick={save} disabled={saving || draft === null}
              className="rounded-md bg-gray-900 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50">{saving ? 'Saving...' : 'Save'}</button>
          </div>
        </>
      ) : <p className="mt-2 whitespace-pre-wrap text-sm text-gray-800">{data.data_statement || 'An admin hasn’t written this yet.'}</p>}
    </details>
  )
}

export function CatalogEvaluationsTab({ focusEvaluation }: { focusEvaluation?: string } = {}) {
  const { data, error, loading, load } = useAdminQuery(listEvaluationInvites)
  const [filter, setFilter] = useState<'all' | 'submitted' | 'in_progress' | 'waiting'>('all')
  const [view, setView] = useState<'reports' | 'items'>('reports')
  const [item, setItem] = useState<{ ref: string; name: string } | null>(null)
  const invites = (data ?? []).filter(invite => !item || invite.item_ref === item.ref).filter(invite =>
    filter === 'all' ? true
      : filter === 'waiting' ? invite.status === 'sent' || invite.status === 'created'
        // A debrief row stays "open" however many reports it holds, so it is
        // matched by what its reports are.
        : invite.status === filter || invite.evaluations.some(evaluation => evaluation.status === filter))
  return (
    <div>
      <p className="mb-3 text-sm text-gray-600">
        Invite people to evaluate an item from the Catalog tab (the clipboard button on each item). Their reports appear here.
      </p>
      <DataStatement />
      <div className="mb-3 flex gap-1 border-b border-gray-200" role="tablist" aria-label="Evaluations view">
        {([['reports', 'Reports'], ['items', 'By item']] as const).map(([value, label]) => (
          <button key={value} type="button" role="tab" aria-selected={view === value} onClick={() => setView(value)}
            className={`-mb-px border-b-2 px-3 py-1.5 text-sm ${view === value ? 'border-gray-900 font-medium text-gray-900' : 'border-transparent text-gray-500'}`}>{label}</button>
        ))}
      </div>
      {view === 'items' ? <ItemSummaryTable onPick={(ref, name) => { setItem({ ref, name }); setFilter('all'); setView('reports') }} /> : <>
      {item && (
        <p className="mb-2 text-sm">Showing <strong>{item.name}</strong> <button type="button" className="ml-1 underline" onClick={() => setItem(null)}>Show all</button></p>
      )}
      <div className="mb-3 flex flex-wrap gap-2">
        {([['all', 'All'], ['submitted', 'Submitted'], ['in_progress', 'In progress'], ['waiting', 'Not started']] as const).map(([value, label]) => (
          <button key={value} aria-pressed={filter === value} onClick={() => setFilter(value)}
            className={`px-3 py-1 rounded-full text-xs font-medium border ${filter === value ? 'bg-gray-900 text-white border-gray-900' : 'bg-white text-gray-600 border-gray-300 hover:bg-gray-50'}`}>
            {label}
          </button>
        ))}
      </div>
      {error ? <p role="alert" className="text-sm text-red-800">{error} <button onClick={load} className="underline">Retry</button></p>
        : loading && !data ? <p role="status" className="py-8 text-center text-sm text-gray-500">Loading...</p>
          : <EvaluationInviteList invites={invites} onChanged={load} showItem focusEvaluation={focusEvaluation} />}
      </>}
    </div>
  )
}
