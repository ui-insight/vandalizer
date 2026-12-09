import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ transcript: vi.fn(), followup: vi.fn(), summaries: vi.fn(), list: vi.fn(), settings: vi.fn() }))
vi.mock('../../api/catalogEvaluations', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/catalogEvaluations')>(),
  getEvaluationTranscript: api.transcript, setChangeFollowup: api.followup, listEvaluationSummaries: api.summaries,
  listEvaluationInvites: api.list, getEvaluationSettings: api.settings,
}))
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast: vi.fn() }) }))
vi.mock('../shared/useConfirm', () => ({ useConfirm: () => () => Promise.resolve(true) }))

import { CatalogEvaluationsTab, EvaluationReportView } from './CatalogEvaluations'
import type { CatalogEvaluation, EvaluationInvite } from '../../api/catalogEvaluations'

function evaluation(overrides: Partial<CatalogEvaluation> = {}): CatalogEvaluation {
  return {
    uuid: 'ev-1', evaluator_email: 'ra@x.test', evaluator_name: 'Rae RA', status: 'submitted', started_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-02T00:00:00Z', submitted_at: '2026-12-02T00:00:00Z', progress_note: '', conversation_uuid: 'c-1',
    used_own_documents: true, item_problem: '', transcript_notice: true, replies: [], followups: [],
    report: {
      current_practice: null, what_worked: null, what_was_wrong: null, corrections: [], what_is_missing: null,
      verdict: 'needs_fixes', verdict_reason: null, task_frequency: '',
      suggested_changes: [{ tag: 'fix', text: 'Read the PI from page 2' }, { tag: 'cut', text: 'Drop the fax field' }],
      open_questions: [],
    },
    ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.settings.mockResolvedValue({ data_statement: '', can_edit: false })
  api.list.mockResolvedValue([])
})

it('opens the debrief conversation only when asked, and says the open is recorded', async () => {
  api.transcript.mockResolvedValue({
    evaluation_uuid: 'ev-1', item_name: 'NIH award fields', evaluator_name: 'Rae RA', prior_run_note: '', truncated: false,
    messages: [
      { role: 'user', text: 'It missed the PI name.', steps: [], at: null },
      { role: 'assistant', text: 'Where is the PI named?', steps: ['save_catalog_evaluation_progress'], at: null },
    ],
  })
  render(<EvaluationReportView evaluation={evaluation()} />)
  const panel = within(screen.getByRole('region', { name: 'The debrief conversation' }))
  expect(panel.getByText(/Each time it is opened is recorded in the audit log/)).toBeInTheDocument()
  expect(api.transcript).not.toHaveBeenCalled()
  fireEvent.click(panel.getByRole('button', { name: 'Read the conversation' }))
  const messages = within(await panel.findByRole('list', { name: 'Messages in the conversation' }))
  expect(api.transcript).toHaveBeenCalledWith('ev-1')
  expect(messages.getByText('It missed the PI name.')).toBeInTheDocument()
  expect(messages.getByText('Steps run: save_catalog_evaluation_progress')).toBeInTheDocument()
  expect(panel.getByText(/What a step returned is not shown/)).toBeInTheDocument()
})

it('offers no conversation for an evaluation whose person was not told it could be read', () => {
  render(<EvaluationReportView evaluation={evaluation({ transcript_notice: false })} />)
  expect(screen.queryByRole('region', { name: 'The debrief conversation' })).toBeNull()
})

it('says why when the conversation cannot be opened', async () => {
  api.transcript.mockRejectedValue(new Error('The person deleted this conversation. Their report is still here.'))
  render(<EvaluationReportView evaluation={evaluation()} />)
  fireEvent.click(screen.getByRole('button', { name: 'Read the conversation' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('The person deleted this conversation')
})

it('records what was done about a suggested change, with who and when', async () => {
  const onChanged = vi.fn()
  api.followup.mockResolvedValue(evaluation({
    followups: [{ index: 0, change_text: 'Read the PI from page 2', status: 'done', note: 'Now reads page 2.', by_name: 'Ex Aminer', at: '2026-12-08T00:00:00Z' }],
  }))
  const report = evaluation()
  const { unmount } = render(<EvaluationReportView evaluation={report} onChanged={onChanged} />)
  const list = within(screen.getByRole('list', { name: 'Suggested changes and what was done about them' }))
  expect(list.getAllByRole('listitem')).toHaveLength(2)
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()  // nothing to save until something changes
  fireEvent.change(list.getByLabelText('What was done about: Read the PI from page 2'), { target: { value: 'done' } })
  fireEvent.change(list.getByLabelText('Note on: Read the PI from page 2'), { target: { value: ' Now reads page 2. ' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(api.followup).toHaveBeenCalledWith('ev-1', 0, 'done', 'Now reads page 2.'))
  expect(await list.findByText(/Ex Aminer,/)).toBeInTheDocument()
  // The list is not reloaded: that would close the report and drop edits on its other changes.
  expect(onChanged).not.toHaveBeenCalled()
  // Closed and reopened, the report still shows what was saved.
  unmount()
  render(<EvaluationReportView evaluation={report} />)
  expect(await screen.findByText(/Ex Aminer,/)).toBeInTheDocument()
})

it('shows a saved follow-up and keeps the plain list for a report not yet filed', () => {
  const { unmount } = render(<EvaluationReportView evaluation={evaluation({
    followups: [{ index: 1, change_text: 'Drop the fax field', status: 'declined', note: 'Some sponsors use fax.', by_name: 'Ex Aminer', at: '2026-12-08T00:00:00Z' }],
  })} />)
  expect(screen.getByLabelText('What was done about: Drop the fax field')).toHaveValue('declined')
  expect(screen.getByLabelText('Note on: Drop the fax field')).toHaveValue('Some sponsors use fax.')
  unmount()
  render(<EvaluationReportView evaluation={evaluation({ status: 'in_progress', submitted_at: null })} />)
  expect(screen.queryByRole('list', { name: 'Suggested changes and what was done about them' })).toBeNull()
  expect(screen.getByText('Drop the fax field')).toBeInTheDocument()
})

it('lists items worst first with open changes and copies kept, and opens an item’s reports', async () => {
  api.summaries.mockResolvedValue([
    {
      item_kind: 'search_set', item_ref: 'ss-1', item_name: 'NIH award fields', in_progress: 1, submitted: 2, item_problems: 1,
      verdicts: { useful: 1, needs_fixes: 1, not_useful: 0 }, changes: { asked: 3, done: 1, declined: 0, open: 2 },
      last_submitted_at: '2026-12-02T00:00:00Z', copies_kept: 2, copies_working: 1,
      copies: [
        { name: 'NIH award fields (Copy)', scope: 'team', team_name: 'Sponsored Programs', works: true, marked_at: '2026-12-08T00:00:00Z', created_at: '2026-12-08T00:00:00Z', from_evaluation: true },
        { name: 'My award fields', scope: 'personal', team_name: '', works: false, marked_at: null, created_at: '2026-12-08T00:00:00Z', from_evaluation: false },
      ],
    },
    {
      item_kind: 'workflow', item_ref: 'wf-1', item_name: 'Award setup', in_progress: 0, submitted: 0, item_problems: 0,
      verdicts: { useful: 0, needs_fixes: 0, not_useful: 0 }, changes: { asked: 0, done: 0, declined: 0, open: 0 },
      last_submitted_at: null, copies_kept: 0, copies_working: 0, copies: [],
    },
  ])
  const invite = (ref: string, name: string) => ({
    uuid: `inv-${ref}`, item_kind: 'search_set', item_ref: ref, item_name: name, item_version: null, document_mode: 'upload', document_count: 0,
    audience: 'person', invitee_email: 'ra@x.test', invitee_name: '', note: '', created_at: '2026-12-01T00:00:00Z', expires_at: null, revoked_at: null,
    email_sent_at: null, email_error: null, status: 'sent', evaluations: [], organization_limited: false,
  }) as unknown as EvaluationInvite
  api.list.mockResolvedValue([invite('ss-1', 'NIH award fields'), invite('ss-2', 'Budget review')])
  render(<CatalogEvaluationsTab />)
  expect(await screen.findByText('Budget review')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('tab', { name: 'By item' }))
  const rows = await screen.findAllByRole('row')
  expect(rows[1]).toHaveTextContent('NIH award fields')
  expect(rows[1]).toHaveTextContent('didn’t run for 1')
  expect(rows[1]).toHaveTextContent('2 open of 3 · 1 done, 0 not doing')
  // An item with no reports is named, not linked: there is nothing to open.
  expect(within(rows[2]).queryByRole('button', { name: 'Award setup' })).toBeNull()
  fireEvent.click(within(rows[1]).getByRole('button', { name: '2, 1 said it works' }))
  const copies = within(screen.getByRole('list', { name: 'Copies kept of NIH award fields' }))
  expect(copies.getByText(/Sponsored Programs team · said it works/)).toBeInTheDocument()
  expect(copies.getByText(/someone’s own library · working copy, not marked yet/)).toBeInTheDocument()
  fireEvent.click(within(rows[1]).getByRole('button', { name: 'NIH award fields' }))
  expect(await screen.findByText('Showing')).toBeInTheDocument()
  expect(screen.queryByText('Budget review')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Show all' }))
  expect(screen.getByText('Budget review')).toBeInTheDocument()
})
