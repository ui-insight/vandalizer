import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate } from '@tanstack/react-router'
import { AlertTriangle, CalendarClock, CalendarPlus, Check, ChevronDown, ChevronRight, EyeOff, FileText, Inbox, Pencil, Plus, Trash2 } from 'lucide-react'
import { addDeadlineByHand, deleteDeadlineByHand, downloadDeadlineCalendar, editDeadlineByHand, getInbox, plainQuote, quoteSearchTerms, setObligationDismissed, setObligationDone, setObligationKept } from '../../api/obligations'
import type { Obligation } from '../../api/obligations'
import { useWorkspace } from '../../contexts/WorkspaceContext'

// The RA inbox (#999): what each proposal or award needs, from its own
// documents, every row cited to its page. Done is shared with the project;
// Dismiss and Hide inbox only change this person's Home.
//
// Hide inbox collapses the box to a "Due and needed (N) · Show inbox" bar in
// the same place (support ticket: it used to turn the inbox off for the
// account, leaving nothing on screen to bring it back). Collapsed is
// remembered in this browser; Account → Home turns the inbox off for good.
//
// Inside a project, Add deadline records a deadline by hand (support ticket:
// chat refuses a deadline it can't verify in the document and pointed people
// here, where nothing could be added). Such a row says it was added by hand
// and shows the person's note instead of a cited page. It is the one kind of
// row with Edit and Delete (#1165): a typo in a title or date had no fix, and
// Dismiss or Done left it reminding everyone else or listed as done.

const COLLAPSED_KEY = 'home:ra-inbox-collapsed'

function readCollapsed(): boolean {
  try { return localStorage.getItem(COLLAPSED_KEY) === '1' } catch { return false }
}

function storeCollapsed(collapsed: boolean) {
  try {
    if (collapsed) localStorage.setItem(COLLAPSED_KEY, '1')
    else localStorage.removeItem(COLLAPSED_KEY)
  } catch { /* Collapsing still works for this visit. */ }
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

function dueLabel(item: Obligation): string {
  if (!item.due_at) return ''
  const [y, m, d] = item.due_at.slice(0, 10).split('-').map(Number)
  const date = `${MONTHS[m - 1]} ${d}, ${y}`
  return item.due_text ? `${date}, ${item.due_text}` : date
}

function daysUntil(item: Obligation): number | null {
  if (!item.due_at) return null
  const [y, m, d] = item.due_at.slice(0, 10).split('-').map(Number)
  const due = Date.UTC(y, m - 1, d)
  const now = new Date()
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())
  return Math.round((due - today) / 86_400_000)
}

function money(value: number | null, unit: string | null): string {
  if (value == null) return ''
  if (unit === '%') return `${value}%`
  if (unit !== '$') return value.toLocaleString('en-US')
  // Whole dollars as "$9,555"; anything with cents as "$9,555.50".
  return `$${value.toLocaleString('en-US', Number.isInteger(value) ? undefined : { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

function summary(item: Obligation): string {
  if (item.kind === 'deadline') return dueLabel(item)
  if (item.kind === 'limit') {
    // A limit with nothing to compare it with is just the limit.
    if (item.observed_value == null) return `${money(item.limit_value, item.unit)} limit`
    const verdict = item.in_conflict ? 'exceeds' : 'within'
    return `${money(item.observed_value, item.unit)} ${verdict} the ${money(item.limit_value, item.unit)} limit`
  }
  return 'Still needed'
}

function urgency(item: Obligation): string | null {
  const days = daysUntil(item)
  if (days == null) return null
  if (days < 0) return `${-days} day${days === -1 ? '' : 's'} past`
  if (days === 0) return 'today'
  if (days <= 14) return `in ${days} day${days === 1 ? '' : 's'}`
  return null
}

const SOURCE_ROLES: Record<string, string> = {
  limit: 'Limit', observed: 'Observed value', timing: 'Timing rule',
  period_of_performance: 'Period of Performance', budget_period: 'Budget period',
}

// Home stays open while people work elsewhere; recheck when they come back to
// it so an item done or added from chat or another tab doesn't stay stale.
const REFRESH_MS = 60_000

const BUTTON = {
  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
  padding: 'var(--workspace-space-4) var(--workspace-space-8)', fontSize: 'var(--workspace-font-meta)',
  fontFamily: 'inherit', borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
  border: '1px solid var(--workspace-border)', backgroundColor: '#fff', color: '#374151',
} as const
// Row actions read as actions without a box each: the source button is the
// one bordered control a row needs.
const QUIET = { ...BUTTON, border: '1px solid transparent', color: '#374151' } as const

// Upcoming groups, in the order they are shown. Dated deadlines only; undated
// ones, required material and limits follow under "Needed".
const GROUPS = [
  { key: 'overdue', label: 'Overdue' },
  { key: 'this_week', label: 'Due this week' },
  { key: 'next_30_days', label: 'Next 30 days' },
  { key: 'later', label: 'Later' },
  { key: 'needed', label: 'Needed and limits' },
] as const
type GroupKey = typeof GROUPS[number]['key']

export function upcomingGroup(item: Obligation): GroupKey {
  const days = item.kind === 'deadline' ? daysUntil(item) : null
  if (days == null) return 'needed'
  if (days < 0) return 'overdue'
  if (days <= 6) return 'this_week'
  if (days <= 30) return 'next_30_days'
  return 'later'
}

type RowChange = 'done' | 'dismissed' | 'kept' | 'deleted' | { edited: Obligation }

function InboxRow({ item, focused, onChanged, onError }: {
  item: Obligation
  focused: boolean
  onChanged: (uuid: string, change: RowChange) => void
  onError: (message: string) => void
}) {
  const navigate = useNavigate()
  const { viewDocument } = useWorkspace()
  const [busy, setBusy] = useState(false)
  const [mode, setMode] = useState<'view' | 'edit' | 'delete'>('view')
  const editButton = useRef<HTMLButtonElement>(null)
  const deleteButton = useRef<HTMLButtonElement>(null)
  const backTo = (button: typeof editButton) => {
    setMode('view')
    window.setTimeout(() => button.current?.focus(), 0)
  }
  const rowRef = useRef<HTMLLIElement>(null)
  // A reminder's link lands here: bring the item into view.
  useEffect(() => { if (focused) rowRef.current?.scrollIntoView?.({ block: 'nearest' }) }, [focused])
  const soon = urgency(item)
  const Icon = item.kind === 'deadline' ? CalendarClock : item.kind === 'limit' ? AlertTriangle : FileText
  const alert = item.in_conflict || (soon != null && (daysUntil(item) ?? 99) <= 7)

  // A cited file was deleted and nobody has decided what to do with the item.
  const undecided = !!item.source_deleted && !item.kept_without_source

  const act = async (change: 'done' | 'dismissed' | 'kept' | 'deleted', fn: () => Promise<unknown>) => {
    if (busy) return
    setBusy(true)
    try {
      await fn()
      onChanged(item.uuid, change)
    } catch (e) {
      onError(e instanceof Error ? e.message : 'That change could not be saved.')
    } finally {
      setBusy(false)
    }
  }

  if (mode === 'edit') return (
    <li ref={rowRef} style={{ listStyle: 'none', paddingBottom: 'var(--workspace-space-8)' }}>
      <AddDeadlineForm projectUuid={item.project_uuid} item={item}
        onAdded={edited => {
          onChanged(item.uuid, { edited })
          setMode('view')
          // A new date can move the row to another group, which remounts it:
          // find its Edit button again instead of trusting this row's ref.
          window.setTimeout(() => document.querySelector<HTMLElement>(`[data-edit-deadline="${item.uuid}"]`)?.focus(), 0)
        }}
        onCancel={() => backTo(editButton)} />
    </li>
  )

  return (
    <li ref={rowRef} aria-current={focused ? 'true' : undefined} style={{
      display: 'flex', gap: 'var(--workspace-space-8)', padding: 'var(--workspace-space-8) var(--workspace-space-12)', borderRadius: 'var(--workspace-radius-medium)', listStyle: 'none',
      ...(focused ? { outline: '2px solid #f1b300', backgroundColor: '#fffbeb' } : {}),
    }}>
      <Icon size={16} aria-hidden style={{ flexShrink: 0, marginTop: 2, color: alert ? '#b45309' : '#6b7280' }} />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: 'var(--workspace-font-control)', color: '#111827', fontWeight: 500 }}>
          {item.title}
          {soon && <span style={{ marginLeft: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-meta)', color: alert ? '#b45309' : '#6b7280', fontWeight: 600 }}>{soon}</span>}
        </div>
        <div style={{ fontSize: 'var(--workspace-font-meta)', color: item.in_conflict ? '#92400e' : '#4b5563' }}>
          {summary(item)}
        </div>
        {item.entered_by_hand && <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#6b7280' }}>
          Added by hand · not checked against a document{item.source_note ? <> · Source: {item.source_note}</> : null}
        </div>}
        {item.deadline_calculation && <details style={{ fontSize: 'var(--workspace-font-meta)', color: '#4b5563' }}>
          <summary>How this date was calculated</summary>
          <p>{item.deadline_calculation.rule}</p>
          <p>{item.deadline_calculation.formula}</p>
          <p>Calendar days; anchor day excluded. No weekend or holiday adjustment.</p>
        </details>}
        {undecided && <div role="group" aria-label={`Source file deleted for "${item.title}"`} style={{
          display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--workspace-space-6)', marginTop: 'var(--workspace-space-4)',
          padding: 'var(--workspace-space-4) var(--workspace-space-8)', borderRadius: 'var(--workspace-radius-small)',
          backgroundColor: '#fffbeb', border: '1px solid #fcd34d', fontSize: 'var(--workspace-font-meta)', color: '#78350f',
        }}>
          <AlertTriangle size={12} aria-hidden style={{ flexShrink: 0 }} />
          <span style={{ flex: 1, minWidth: '12rem' }}>
            Source file deleted. {item.kind === 'deadline' && item.due_at ? 'Reminders are paused. ' : ''}Keep this item or dismiss it?
          </span>
          <button type="button" style={BUTTON} disabled={busy}
            aria-label={`Keep "${item.title}" for everyone on the project`}
            onClick={() => act('kept', () => setObligationKept(item.uuid, true))}>
            Keep
          </button>
          <button type="button" style={BUTTON} disabled={busy}
            aria-label={`Dismiss "${item.title}" from your Home`}
            onClick={() => act('dismissed', () => setObligationDismissed(item.uuid, true))}>
            Dismiss
          </button>
        </div>}
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--workspace-space-6)', marginTop: 'var(--workspace-space-4)' }}>
          <button type="button" style={{ ...BUTTON, border: 'none', padding: 0, color: '#2563eb', textDecoration: 'underline' }}
            onClick={() => navigate({ to: '/', search: { project: item.project_uuid } as never })}>
            {item.project_title || 'Project'}
          </button>
          {item.sources.map((source, i) => {
            // A limit cites the sponsor's limit and the figure that breaks it,
            // often in different documents; both open at their passage.
            const role = SOURCE_ROLES[source.role]
            const where = `${source.document_title}${source.page ? ` at page ${source.page}` : ''}`
            // Nothing to open, and opening would attach a missing file to chat.
            if (source.deleted) return (
              <span key={`${source.document_uuid}-${source.page}-${i}`} title={plainQuote(source.quote)}
                style={{ ...BUTTON, cursor: 'default', color: '#6b7280', borderStyle: 'dashed' }}>
                {role && <span style={{ fontWeight: 600 }}>{role}:</span>}
                <span style={{ textDecoration: 'line-through' }}>{source.document_title}</span> · file deleted
              </span>
            )
            return (
              <button key={`${source.document_uuid}-${source.page}-${i}`} type="button" title={plainQuote(source.quote)} style={BUTTON}
                aria-label={role ? `Open the ${role.toLowerCase()} in ${where}` : `Open ${where}`}
                onClick={() => viewDocument(source.document_uuid, source.document_title, {
                  terms: [quoteSearchTerms(source.quote)],
                  page: source.page,
                })}>
                {role && <span style={{ fontWeight: 600 }}>{role}:</span>}
                {source.document_title}{source.page ? ` · p. ${source.page}` : ''}
              </button>
            )
          })}
          <span style={{ flex: 1 }} />
          {item.kind === 'deadline' && item.due_at && <button type="button" style={QUIET} disabled={busy}
            aria-label={`Add "${item.title}" to your calendar`}
            onClick={() => { downloadDeadlineCalendar({ obligation: item.uuid }).catch((e: unknown) => onError(e instanceof Error ? e.message : 'The calendar file could not be downloaded.')) }}>
            <CalendarPlus size={12} aria-hidden /> Add to calendar
          </button>}
          {item.editable && <button ref={editButton} type="button" style={QUIET} disabled={busy} data-edit-deadline={item.uuid}
            aria-label={`Edit "${item.title}"`} onClick={() => setMode('edit')}>
            <Pencil size={12} aria-hidden /> Edit
          </button>}
          {item.editable && <button ref={deleteButton} type="button" style={QUIET} disabled={busy} aria-expanded={mode === 'delete'}
            aria-label={`Delete "${item.title}"`} onClick={() => setMode('delete')}>
            <Trash2 size={12} aria-hidden /> Delete
          </button>}
          <button type="button" style={QUIET} disabled={busy}
            aria-label={`Mark "${item.title}" done for everyone on the project`}
            onClick={() => act('done', () => setObligationDone(item.uuid, true))}>
            <Check size={12} aria-hidden /> Done
          </button>
          <button type="button" style={QUIET} disabled={busy}
            aria-label={`Hide "${item.title}" from your Home`}
            onClick={() => act('dismissed', () => setObligationDismissed(item.uuid, true))}>
            <EyeOff size={12} aria-hidden /> Dismiss
          </button>
        </div>
        {mode === 'delete' && <div role="group" aria-label={`Delete "${item.title}"`}
          onKeyDown={e => { if (e.key === 'Escape') backTo(deleteButton) }} style={{
          display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--workspace-space-6)', marginTop: 'var(--workspace-space-4)',
          padding: 'var(--workspace-space-4) var(--workspace-space-8)', borderRadius: 'var(--workspace-radius-small)',
          backgroundColor: '#fef2f2', border: '1px solid #fecaca', fontSize: 'var(--workspace-font-meta)', color: '#7f1d1d',
        }}>
          <span style={{ flex: 1, minWidth: '12rem' }}>
            Delete this deadline for everyone on the project? Its reminders stop. This can't be undone.
          </span>
          <button type="button" style={BUTTON} disabled={busy} autoFocus onClick={() => backTo(deleteButton)}>Cancel</button>
          <button type="button" style={{ ...BUTTON, backgroundColor: '#b91c1c', color: '#fff', borderColor: '#b91c1c' }} disabled={busy}
            onClick={() => act('deleted', () => deleteDeadlineByHand(item.uuid))}>
            {busy ? 'Deleting…' : 'Delete deadline'}
          </button>
        </div>}
      </div>
    </li>
  )
}

const FIELD = {
  padding: 'var(--workspace-space-4) var(--workspace-space-8)', fontSize: 'var(--workspace-font-control)',
  fontFamily: 'inherit', borderRadius: 'var(--workspace-radius-small)', border: '1px solid var(--workspace-border)',
} as const

/** Add a deadline the documents don't let chat verify: title, date, optional note on where it comes from.
 * With *item*, the same form corrects that hand-entered deadline instead. */
export function AddDeadlineForm({ projectUuid, item, onAdded, onCancel }: {
  projectUuid: string
  item?: Obligation
  onAdded: (item: Obligation) => void
  onCancel: () => void
}) {
  const [title, setTitle] = useState(item?.title ?? '')
  const [dueDate, setDueDate] = useState(item?.due_at?.slice(0, 10) ?? '')
  const [note, setNote] = useState(item?.source_note ?? '')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const titleRef = useRef<HTMLInputElement>(null)
  useEffect(() => { titleRef.current?.focus() }, [])

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (saving) return
    if (!title.trim()) { setError('Give the deadline a title.'); return }
    if (!dueDate) { setError('Choose the due date.'); return }
    setSaving(true)
    setError(null)
    try {
      onAdded(item
        ? await editDeadlineByHand(item.uuid, title.trim(), dueDate, note.trim() || undefined)
        : await addDeadlineByHand(projectUuid, title.trim(), dueDate, note.trim() || undefined))
    } catch (err) {
      setError(err instanceof Error ? err.message : item ? 'The deadline could not be saved.' : 'The deadline could not be added.')
      setSaving(false)
    }
  }

  return (
    <form aria-label={item ? `Edit "${item.title}"` : 'Add deadline'} onSubmit={submit} onKeyDown={e => { if (e.key === 'Escape') onCancel() }} style={{
      display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-6)', margin: 'var(--workspace-space-8) var(--workspace-space-12) 0',
      padding: 'var(--workspace-space-8) var(--workspace-space-12)', borderRadius: 'var(--workspace-radius-medium)',
      border: '1px solid var(--workspace-border)', backgroundColor: '#f9fafb', fontSize: 'var(--workspace-font-meta)', color: '#374151',
    }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-8)' }}>
        <label style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-4)', flex: '2 1 14rem' }}>
          Title
          <input ref={titleRef} type="text" value={title} maxLength={200} required style={FIELD}
            placeholder="Final technical report" onChange={e => setTitle(e.target.value)} />
        </label>
        <label style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-4)', flex: '1 1 9rem' }}>
          Due date
          <input type="date" value={dueDate} required style={FIELD} min="1900-01-01" max="2999-12-31"
            onChange={e => setDueDate(e.target.value)} />
        </label>
      </div>
      <label style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-4)' }}>
        Source (optional)
        <input type="text" value={note} maxLength={300} style={FIELD}
          placeholder="Subaward agreement, section 5" onChange={e => setNote(e.target.value)} />
      </label>
      <p style={{ margin: 0, color: '#6b7280' }}>Saved as added by hand. It isn't checked against a document.</p>
      {error && <p role="alert" style={{ margin: 0, color: '#b91c1c' }}>{error}</p>}
      <div style={{ display: 'flex', gap: 'var(--workspace-space-6)', justifyContent: 'flex-end' }}>
        <button type="button" style={BUTTON} onClick={onCancel} disabled={saving}>Cancel</button>
        <button type="submit" style={{ ...BUTTON, backgroundColor: '#111827', color: '#fff', borderColor: '#111827' }} disabled={saving}>
          {item ? (saving ? 'Saving…' : 'Save changes') : (saving ? 'Adding…' : 'Add deadline')}
        </button>
      </div>
    </form>
  )
}

/** "Due and needed": Home's list across your projects, or, inside a project,
 * only that project's (support ticket: a project chat listed another
 * project's deadlines above its own). */
export function RAInbox({ projectUuid }: { projectUuid?: string | null } = {}) {
  const { focusedObligationUuid } = useWorkspace()
  const [items, setItems] = useState<Obligation[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [hidden, setHidden] = useState(false)
  const [projectCount, setProjectCount] = useState(0)
  const [showDismissed, setShowDismissed] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const addButton = useRef<HTMLButtonElement>(null)
  const [collapsed, setCollapsed] = useState(readCollapsed)
  // Keep focus on the toggle as the box collapses or expands.
  const toggleFocus = useRef<'show' | 'hide' | null>(null)
  const showButton = useRef<HTMLButtonElement>(null)
  const hideButton = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    const target = toggleFocus.current === 'show' ? showButton.current : toggleFocus.current === 'hide' ? hideButton.current : null
    toggleFocus.current = null
    target?.focus()
  }, [collapsed])
  const setInboxCollapsed = (next: boolean) => {
    toggleFocus.current = next ? 'show' : 'hide'
    storeCollapsed(next)
    setCollapsed(next)
  }

  const loaded = useRef(false)
  const load = useCallback(async (includeDismissed: boolean) => {
    try {
      const data = await getInbox(includeDismissed, projectUuid)
      loaded.current = true
      setLoadError(false)
      setItems(data.items)
      setHidden(data.inbox_hidden)
      setProjectCount(data.project_count ?? 0)
    } catch {
      // A failed background refresh keeps what is on screen; only a first
      // load that fails is shown as an error, never as an empty inbox.
      if (!loaded.current) setLoadError(true)
    }
  }, [projectUuid])

  useEffect(() => { void load(showDismissed) }, [load, showDismissed])

  useEffect(() => {
    const refresh = () => { if (document.visibilityState === 'visible') void load(showDismissed) }
    window.addEventListener('focus', refresh)
    document.addEventListener('visibilitychange', refresh)
    const timer = window.setInterval(refresh, REFRESH_MS)
    return () => {
      window.removeEventListener('focus', refresh)
      document.removeEventListener('visibilitychange', refresh)
      window.clearInterval(timer)
    }
  }, [load, showDismissed])

  if (loadError) return <p role="status" className="home-meta" style={projectUuid ? { marginTop: 'var(--workspace-space-12)' } : undefined}>Project obligations could not be loaded. <button type="button" className="home-text-action" onClick={() => void load(showDismissed)}>Retry obligations</button></p>
  if (items == null) return <p role="status" className="home-meta" style={projectUuid ? { marginTop: 'var(--workspace-space-12)' } : undefined}>Loading project obligations…</p>
  // Turned off in Account → Home: gone for good until turned back on there.
  if (hidden) return null
  const visible = showDismissed ? items : items.filter(i => !i.dismissed)
  const dismissedCount = items.filter(i => i.dismissed).length
  const open = visible.filter(i => !i.dismissed)
  const dismissed = visible.filter(i => i.dismissed)
  const focusMissing = focusedObligationUuid != null && !items.some(i => i.uuid === focusedObligationUuid && !i.dismissed)
  const openCount = items.filter(i => !i.dismissed).length
  // Collapse is Home's; inside a project the inbox is that project's list.
  if (collapsed && !projectUuid) {
    if (openCount === 0 && projectCount === 0) return null
    return (
      <div role="group" aria-label="RA inbox (hidden)" style={{
        display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', marginTop: 'var(--workspace-space-12)',
        padding: 'var(--workspace-space-4) var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', color: '#4b5563',
      }}>
        <Inbox size={14} aria-hidden style={{ color: '#6b7280' }} />
        <span style={{ fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em' }}>Due and needed ({openCount})</span>
        <span aria-hidden>·</span>
        <button ref={showButton} type="button" aria-expanded={false} className="home-text-action"
          style={{ display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)', padding: 0, fontSize: 'inherit' }}
          onClick={() => setInboxCollapsed(false)}>
          <ChevronRight size={12} aria-hidden /> Show inbox
        </button>
      </div>
    )
  }
  // With projects to cover, an empty inbox says what it checked: silence
  // would read as "nothing is due", which it can't know about unsaved work.
  // Inside a project the box stays, so Add deadline is there when it's empty.
  const empty = visible.length === 0 && !showDismissed
  if (empty && !projectUuid) {
    if (projectCount === 0) return null
    return <p role="status" className="home-meta">
      {`Nothing due or missing in your ${projectCount === 1 ? 'project' : `${projectCount} projects`}. Only deadlines and materials saved to a project appear here.`}
    </p>
  }

  // Done leaves the inbox for everyone; Dismiss only hides it here, so it
  // stays countable under "Show dismissed".
  const changed = (uuid: string, change: RowChange) => {
    setError(null)
    applyChange(uuid, change)
  }
  const applyChange = (uuid: string, change: RowChange) => setItems(current =>
    change === 'done' || change === 'deleted'
      ? (current ?? []).filter(i => i.uuid !== uuid)
      : (current ?? []).map(i => (i.uuid !== uuid ? i
        : typeof change === 'object' ? { ...change.edited, dismissed: i.dismissed }
          : { ...i, ...(change === 'kept' ? { kept_without_source: true } : { dismissed: true }) })))
  const closeAdd = () => {
    setAdding(false)
    window.setTimeout(() => addButton.current?.focus(), 0)
  }
  const added = (item: Obligation) => {
    setItems(current => [...(current ?? []), item])
    setError(null)
    closeAdd()
  }
  const restore = async (uuid: string) => {
    try {
      await setObligationDismissed(uuid, false)
      setItems(current => (current ?? []).map(i => (i.uuid === uuid ? { ...i, dismissed: false } : i)))
    } catch {
      setError('That item could not be restored. Try again.')
    }
  }

  return (
    <section aria-label="RA inbox" style={{
      padding: 'var(--workspace-space-12) var(--workspace-space-8)', borderRadius: 'var(--ui-radius, 12px)',
      backgroundColor: '#fff', border: '1px solid var(--workspace-border)', marginTop: 'var(--workspace-space-12)',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', padding: '0 var(--workspace-space-12)' }}>
        <Inbox size={14} aria-hidden style={{ color: '#6b7280' }} />
        <h2 style={{ margin: 0, fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#4b5563', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
          Due and needed
        </h2>
        <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#6b7280' }}>{projectUuid ? 'This project' : 'All your projects'}</span>
        <span style={{ flex: 1 }} />
        {(dismissedCount > 0 || showDismissed) && (
          <button type="button" style={{ ...BUTTON, border: 'none' }} onClick={() => setShowDismissed(v => !v)}>
            {showDismissed ? 'Hide dismissed' : `Show dismissed (${dismissedCount})`}
          </button>
        )}
        {visible.some(i => i.kind === 'deadline' && i.due_at && !i.dismissed) && (
          <button type="button" style={{ ...BUTTON, border: 'none' }}
            aria-label={projectUuid ? "Download a calendar file with this project's open deadlines" : 'Download a calendar file with all your open deadlines'}
            onClick={() => { downloadDeadlineCalendar(projectUuid ? { project: projectUuid } : 'all').catch((e: unknown) => setError(e instanceof Error ? e.message : 'The calendar file could not be downloaded.')) }}>
            <CalendarPlus size={12} aria-hidden /> Calendar
          </button>
        )}
        {projectUuid && <button ref={addButton} type="button" style={{ ...BUTTON, border: 'none' }} aria-expanded={adding}
          onClick={() => setAdding(true)} disabled={adding}>
          <Plus size={12} aria-hidden /> Add deadline
        </button>}
        <Link to="/account" hash="deadline-reminders" style={{ ...BUTTON, border: 'none', textDecoration: 'none' }}
          aria-label="Deadline reminder settings">
          Reminders
        </Link>
        {!projectUuid && <button ref={hideButton} type="button" aria-expanded style={{ ...BUTTON, border: 'none' }} onClick={() => setInboxCollapsed(true)}
          title="Collapse to one line. To turn the inbox off for good, use Account → Home.">
          <ChevronDown size={12} aria-hidden /> Hide inbox
        </button>}
      </div>
      {error && <p role="alert" style={{ margin: 'var(--workspace-space-4) var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', color: '#b91c1c' }}>{error}</p>}
      {adding && projectUuid && <AddDeadlineForm projectUuid={projectUuid} onAdded={added} onCancel={closeAdd} />}
      {empty && <p role="status" className="home-meta" style={{ margin: 'var(--workspace-space-8) var(--workspace-space-12) 0' }}>
        Nothing due or missing in this project. Only deadlines and materials saved to it appear here.
      </p>}
      {focusMissing && <p role="status" style={{ margin: 'var(--workspace-space-4) var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', color: '#4b5563' }}>
        The deadline from that reminder is no longer open here: it was marked done, replaced by an amendment, dismissed, or deleted.
      </p>}
      {GROUPS.map(group => {
        const rows = open.filter(i => upcomingGroup(i) === group.key)
        if (!rows.length) return null
        return <div key={group.key} role="group" aria-label={group.label}>
          <h3 style={{ margin: 'var(--workspace-space-8) var(--workspace-space-12) 0', fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: group.key === 'overdue' ? '#b45309' : '#6b7280' }}>
            {group.label} <span style={{ fontWeight: 400 }}>({rows.length})</span>
          </h3>
          <ul style={{ margin: 'var(--workspace-space-4) 0 0', padding: 0 }}>
            {rows.map(item => <InboxRow key={item.uuid} item={item} focused={item.uuid === focusedObligationUuid} onChanged={changed} onError={setError} />)}
          </ul>
        </div>
      })}
      {showDismissed && dismissed.length > 0 && <div role="group" aria-label="Dismissed">
        <h3 style={{ margin: 'var(--workspace-space-8) var(--workspace-space-12) 0', fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#6b7280' }}>Dismissed</h3>
        <ul style={{ margin: 'var(--workspace-space-4) 0 0', padding: 0 }}>
          {dismissed.map(item => (
            <li key={item.uuid} style={{ listStyle: 'none', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', padding: 'var(--workspace-space-6) var(--workspace-space-12)', color: '#6b7280', fontSize: 'var(--workspace-font-meta)' }}>
              <span style={{ flex: 1 }}>{item.title} · {item.project_title}</span>
              <button type="button" style={BUTTON} onClick={() => restore(item.uuid)}>Restore</button>
            </li>
          ))}
        </ul>
      </div>}
    </section>
  )
}
