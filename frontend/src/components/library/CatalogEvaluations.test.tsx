import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  reply: vi.fn(), defaults: vi.fn(), summary: vi.fn(), create: vi.fn(), list: vi.fn(), resend: vi.fn(), revoke: vi.fn(), toast: vi.fn(), settings: vi.fn(), saveSettings: vi.fn(),
}))
vi.mock('../../api/catalogEvaluations', () => ({
  createEvaluationInvite: api.create, listEvaluationInvites: api.list,
  resendEvaluationInvite: api.resend, revokeEvaluationInvite: api.revoke,
  getEvaluationSettings: api.settings, saveEvaluationSettings: api.saveSettings, replyToEvaluator: api.reply, getInviteDefaults: api.defaults, listEvaluationSummaries: api.summary,
}))
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast: api.toast }) }))
vi.mock('../shared/useConfirm', () => ({ useConfirm: () => () => Promise.resolve(true) }))
vi.mock('../shared/PanelFocusTrap', () => ({ FocusTrap: ({ children }: { children: React.ReactNode }) => <>{children}</> }))
vi.mock('../shared/DocumentPickerDialog', () => ({
  DocumentPickerDialog: ({ onSelect }: { onSelect: (docs: { uuid: string; title: string }[]) => void }) => (
    <button type="button" onClick={() => onSelect([{ uuid: 'doc-1', title: 'Sample award.pdf' }])}>Pick sample</button>
  ),
}))

import { CatalogEvaluationsTab, EvaluationInviteList, ItemEvaluationsDialog, evaluationTarget } from './CatalogEvaluations'
import type { EvaluationInvite } from '../../api/catalogEvaluations'
import type { VerifiedCatalogItem } from '../../types/library'

const skill = { id: 'li-1', item_id: 'oid-1', kind: 'search_set', set_type: 'prompt', source_uuid: 'ss-uuid', name: 'Award summary', display_name: null } as unknown as VerifiedCatalogItem
const workflow = { id: 'li-2', item_id: 'wf-oid', kind: 'workflow', source_uuid: 'wf-oid', name: 'Budget review' } as unknown as VerifiedCatalogItem

function invite(overrides: Partial<EvaluationInvite> = {}): EvaluationInvite {
  return {
    uuid: 'inv-1', item_kind: 'skill', item_ref: 'ss-uuid', item_name: 'Award summary', item_version: null,
    document_mode: 'upload', document_count: 0, invitee_email: 'ra@other.test', invitee_name: '', note: '',
    created_at: '2026-12-01T00:00:00Z', expires_at: null, revoked_at: null, email_sent_at: '2026-12-01T00:00:00Z',
    email_error: null, status: 'submitted', url: 'https://v.test/evaluate?token=t', evaluations: [], organization_limited: false, ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.list.mockResolvedValue([])
  api.settings.mockResolvedValue({ data_statement: '', can_edit: true })
  api.defaults.mockResolvedValue({ document_mode: null, documents: [] })
})

describe('catalog evaluations', () => {
  it('targets Skills and workflows the way chat tools refer to them', () => {
    expect(evaluationTarget(skill)).toEqual({ inviteKind: 'search_set', ref: 'ss-uuid', evaluationKind: 'skill' })
    expect(evaluationTarget(workflow)).toEqual({ inviteKind: 'workflow', ref: 'wf-oid', evaluationKind: 'workflow' })
  })

  it('lists this item’s evaluations and needs a document unless they upload their own', async () => {
    api.create.mockResolvedValue(invite({ status: 'sent' }))
    render(<ItemEvaluationsDialog item={skill} onClose={vi.fn()} />)
    await waitFor(() => expect(api.list).toHaveBeenCalledWith({ item_kind: 'skill', item_ref: 'ss-uuid' }))

    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'ra@other.test' } })
    fireEvent.click(screen.getByLabelText('A synthetic document I choose'))
    fireEvent.click(screen.getByRole('button', { name: 'Send invite' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Choose a document')
    expect(api.create).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Choose documents' }))
    fireEvent.click(screen.getByRole('button', { name: 'Pick sample' }))
    fireEvent.click(screen.getByRole('button', { name: 'Send invite' }))
    await waitFor(() => expect(api.create).toHaveBeenCalledWith({
      item_kind: 'search_set', item_id: 'oid-1', invitee_email: 'ra@other.test', invitee_name: '', note: '',
      document_mode: 'synthetic', document_uuids: ['doc-1'],
    }))
    await waitFor(() => expect(api.list).toHaveBeenCalledTimes(2))
  })

  it('starts from the documents the last invite for this item used, and keeps them for the next person', async () => {
    api.defaults.mockResolvedValue({ document_mode: 'synthetic', documents: [{ uuid: 'doc-7', title: 'Synthetic NoA.pdf' }] })
    api.create.mockResolvedValue(invite({ status: 'sent' }))
    render(<ItemEvaluationsDialog item={skill} onClose={vi.fn()} />)
    expect(await screen.findByText('The documents last used for this item.')).toBeInTheDocument()
    expect(api.defaults).toHaveBeenCalledWith('search_set', 'oid-1')
    expect(screen.getByLabelText('A synthetic document I choose')).toBeChecked()
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'ra@other.test' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send invite' }))
    await waitFor(() => expect(api.create).toHaveBeenCalledWith(expect.objectContaining({ document_mode: 'synthetic', document_uuids: ['doc-7'] })))
    await waitFor(() => expect(screen.getByLabelText('Email')).toHaveValue(''))
    expect(screen.getByText('Synthetic NoA.pdf')).toBeInTheDocument()
  })

  it('says when the item did not run for the evaluator', () => {
    render(<EvaluationInviteList onChanged={vi.fn()} invites={[invite({ evaluations: [{
      uuid: 'ev-2', evaluator_email: 'ra@other.test', evaluator_name: '', status: 'in_progress',
      started_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', submitted_at: null,
      progress_note: '', conversation_uuid: 'c2', used_own_documents: false,
      item_problem: 'The knowledge base can\'t answer questions yet.', replies: [],
      report: { current_practice: null, what_worked: null, what_was_wrong: null, corrections: [], what_is_missing: null,
        verdict: null, verdict_reason: null, task_frequency: '', suggested_changes: [], open_questions: [] },
    }] })]} />)
    expect(screen.getByText("· item didn't run")).toBeInTheDocument()
  })

  it('shows a report, marks what the assistant drafted, and flags a forwarded link', () => {
    render(<EvaluationInviteList onChanged={vi.fn()} invites={[invite({ evaluations: [{
      uuid: 'ev-1', evaluator_email: 'someone@else.test', evaluator_name: 'Sam', status: 'submitted',
      started_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', submitted_at: '2026-12-02T00:00:00Z',
      progress_note: '', conversation_uuid: 'c1', used_own_documents: false, item_problem: '', replies: [],
      report: {
        current_practice: { text: 'A spreadsheet', source: 'evaluator' }, what_worked: null,
        what_was_wrong: { text: 'Missed the sponsor', source: 'drafted' }, corrections: [{ field: 'Sponsor', produced: 'NSF', correct: 'NIH' }],
        what_is_missing: null, verdict: 'needs_fixes', verdict_reason: null, task_frequency: 'weekly',
        suggested_changes: [{ tag: 'fix', text: 'Read the sponsor from the header' }], open_questions: [],
      },
    }] })]} />)
    expect(screen.getByText('(not the invitee: the link was forwarded)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Show report/ }))
    const wrong = screen.getByText('What was wrong').closest('div')!
    expect(within(wrong).getByText('(drafted by the assistant, not confirmed)')).toBeInTheDocument()
    expect(screen.getAllByText('Useful once fixed')).toHaveLength(2) // row summary and report
    expect(screen.getByText('NIH')).toBeInTheDocument()
    expect(screen.getByText('Read the sponsor from the header')).toBeInTheDocument()
  })

  it('turns a link off', async () => {
    api.revoke.mockResolvedValue(invite({ status: 'revoked' }))
    const onChanged = vi.fn()
    render(<EvaluationInviteList onChanged={onChanged} invites={[invite({ status: 'sent' })]} />)
    fireEvent.click(screen.getByRole('button', { name: 'Turn off' }))
    await waitFor(() => expect(api.revoke).toHaveBeenCalledWith('inv-1'))
    expect(onChanged).toHaveBeenCalled()
  })
})


describe('what evaluators are told about their documents', () => {
  it('an admin writes it once on the Evaluations tab', async () => {
    api.saveSettings.mockResolvedValue({ data_statement: 'Uploads stay private.', can_edit: true })
    render(<CatalogEvaluationsTab />)
    expect(await screen.findByText('(not written yet)')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('What evaluators are told about their documents'), { target: { value: 'Uploads stay private.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(api.saveSettings).toHaveBeenCalledWith('Uploads stay private.'))
  })

  it('an examiner reads it but cannot change it', async () => {
    api.settings.mockResolvedValue({ data_statement: 'Uploads stay private.', can_edit: false })
    render(<CatalogEvaluationsTab />)
    expect(await screen.findByText('Uploads stay private.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
  })
})


it('the catalog team writes back to the evaluator from the report', async () => {
  const evaluation = {
    uuid: 'ev-9', evaluator_email: 'ra@other.test', evaluator_name: 'Rae', status: 'submitted' as const,
    started_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', submitted_at: '2026-12-02T00:00:00Z',
    progress_note: '', conversation_uuid: 'c9', used_own_documents: false, item_problem: '', replies: [],
    report: { current_practice: null, what_worked: null, what_was_wrong: null, corrections: [], what_is_missing: null,
      verdict: 'needs_fixes' as const, verdict_reason: null, task_frequency: '', suggested_changes: [], open_questions: [] },
  }
  api.reply.mockResolvedValue({ ...evaluation, replies: [{ text: 'We added the F&A rate field.', by_name: 'Ada', sent_at: '2026-12-03T00:00:00Z', emailed: true }] })
  render(<EvaluationInviteList onChanged={vi.fn()} invites={[invite({ evaluations: [evaluation] })]} focusEvaluation="ev-9" />)
  fireEvent.change(screen.getByLabelText('Write back to Rae'), { target: { value: 'We added the F&A rate field.' } })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  await waitFor(() => expect(api.reply).toHaveBeenCalledWith('ev-9', 'We added the F&A rate field.'))
  expect(await screen.findByText('We added the F&A rate field.')).toBeInTheDocument()
  expect(api.toast).toHaveBeenCalledWith('Sent. They got it by email and in Vandalizer.', 'success')
})


it('By item shows where the work is, and opens that item\'s reports', async () => {
  api.summary.mockResolvedValue([{
    item_kind: 'search_set', item_ref: 'ss-uuid', item_name: 'Award summary', invited: 3, in_progress: 1, submitted: 2,
    item_problems: 0, verdicts: { useful: 0, needs_fixes: 2, not_useful: 0 }, median_minutes: 32.5, minutes_count: 2,
    suggested_changes: 5, last_submitted_at: '2026-12-02T00:00:00Z',
  }])
  api.list.mockResolvedValue([invite(), invite({ uuid: 'inv-2', item_ref: 'other', item_name: 'Budget review' })])
  render(<CatalogEvaluationsTab />)
  fireEvent.click(await screen.findByRole('tab', { name: 'By item' }))
  expect(await screen.findByText('32.5 min')).toBeInTheDocument()
  expect(screen.getByText('(median of 2)')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Award summary' }))
  expect(await screen.findByText('Showing')).toBeInTheDocument()
  expect(screen.queryByText('Budget review')).not.toBeInTheDocument()
})
