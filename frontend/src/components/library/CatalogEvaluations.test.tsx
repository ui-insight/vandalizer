import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  reply: vi.fn(), create: vi.fn(), createRequest: vi.fn(), list: vi.fn(), resend: vi.fn(), revoke: vi.fn(), toast: vi.fn(), settings: vi.fn(), saveSettings: vi.fn(),
}))
vi.mock('../../api/catalogEvaluations', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/catalogEvaluations')>(),
  createEvaluationInvite: api.create, createEvaluationRequest: api.createRequest, listEvaluationInvites: api.list,
  resendEvaluationInvite: api.resend, revokeEvaluationInvite: api.revoke,
  getEvaluationSettings: api.settings, saveEvaluationSettings: api.saveSettings, replyToEvaluator: api.reply,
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
    document_mode: 'upload', document_count: 0, audience: 'person', invitee_email: 'ra@other.test', invitee_name: '', note: '',
    created_at: '2026-12-01T00:00:00Z', expires_at: null, revoked_at: null, email_sent_at: '2026-12-01T00:00:00Z',
    email_error: null, status: 'submitted', url: 'https://v.test/evaluate?token=t', evaluations: [], organization_limited: false, ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.list.mockResolvedValue([])
  api.settings.mockResolvedValue({ data_statement: '', can_edit: true })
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
    const byEmail = within(screen.getByRole('region', { name: 'Invite someone by email' }))

    fireEvent.change(byEmail.getByLabelText('Email'), { target: { value: 'ra@other.test' } })
    fireEvent.click(byEmail.getByLabelText('A synthetic document I choose'))
    fireEvent.click(byEmail.getByRole('button', { name: 'Send invite' }))
    expect(await byEmail.findByRole('alert')).toHaveTextContent('Choose a document')
    expect(api.create).not.toHaveBeenCalled()

    fireEvent.click(byEmail.getByRole('button', { name: 'Choose documents' }))
    fireEvent.click(screen.getByRole('button', { name: 'Pick sample' }))
    fireEvent.click(byEmail.getByRole('button', { name: 'Send invite' }))
    await waitFor(() => expect(api.create).toHaveBeenCalledWith({
      item_kind: 'search_set', item_id: 'oid-1', invitee_email: 'ra@other.test', invitee_name: '', note: '',
      document_mode: 'synthetic', document_uuids: ['doc-1'],
    }))
    await waitFor(() => expect(api.list).toHaveBeenCalledTimes(2))
  })

  it('adds the item to the evaluation requests on Home, without an address or an email', async () => {
    api.createRequest.mockResolvedValue(invite({ audience: 'everyone', invitee_email: '', status: 'open' }))
    render(<ItemEvaluationsDialog item={skill} onClose={vi.fn()} />)
    await waitFor(() => expect(api.list).toHaveBeenCalled())
    const everyone = within(screen.getByRole('region', { name: 'Ask everyone to try it' }))
    expect(everyone.queryByLabelText('Email')).not.toBeInTheDocument()
    fireEvent.change(everyone.getByLabelText('Note shown with the request (optional)'), { target: { value: 'Try it on a recent award.' } })
    fireEvent.click(everyone.getByRole('button', { name: 'Add to evaluation requests' }))
    await waitFor(() => expect(api.createRequest).toHaveBeenCalledWith({
      item_kind: 'search_set', item_id: 'oid-1', note: 'Try it on a recent award.', document_mode: 'upload', document_uuids: [],
    }))
    expect(api.create).not.toHaveBeenCalled()
    expect(api.toast).toHaveBeenCalledWith(expect.stringContaining('on Home'), 'success')
  })

  it('says an item is already on Home and offers to take it off, not to resend', async () => {
    const people = [1, 2].map(n => ({ uuid: `ev-${n}`, evaluator_email: `p${n}@x.test`, evaluator_name: `Person ${n}`, status: 'in_progress', report: {}, replies: [] }))
    api.list.mockResolvedValue([invite({ audience: 'everyone', invitee_email: '', status: 'open', evaluations: people as never })])
    render(<ItemEvaluationsDialog item={skill} onClose={vi.fn()} />)
    await screen.findByText('On Home')
    const everyone = within(screen.getByRole('region', { name: 'Ask everyone to try it' }))
    expect(everyone.getByText('People with access can try this item from Home.')).toBeInTheDocument()
    expect(everyone.queryByRole('button', { name: 'Add to evaluation requests' })).not.toBeInTheDocument()
    expect(screen.getByText(/2 people tried it/)).toBeInTheDocument()
    const evaluators = within(screen.getByRole('list', { name: 'Evaluators for the Home request' }))
    expect(evaluators.getByText('Person 1')).toBeInTheDocument()
    expect(evaluators.getByText('Person 2')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Resend' })).not.toBeInTheDocument()
    expect(screen.queryByText(/the link was forwarded/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Take off Home' }))
    await waitFor(() => expect(api.revoke).toHaveBeenCalledWith('inv-1'))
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

it('defaults knowledge base evaluations to no document needed and submits document_mode none', async () => {
  const kb = { id: 'li-kb', item_id: 'kb-oid', kind: 'knowledge_base', source_uuid: 'kb-uuid', name: 'NSF PAPPG Reference', display_name: null } as unknown as VerifiedCatalogItem
  api.createRequest.mockResolvedValue(invite({ item_kind: 'knowledge_base', item_ref: 'kb-uuid', item_name: 'NSF PAPPG Reference', document_mode: 'none', audience: 'everyone', invitee_email: '', status: 'open' }))
  render(<ItemEvaluationsDialog item={kb} onClose={vi.fn()} />)
  await waitFor(() => expect(api.list).toHaveBeenCalledWith({ item_kind: 'knowledge_base', item_ref: 'kb-uuid' }))
  expect(screen.getByText(/asks this knowledge base real questions/)).toBeInTheDocument()
  const everyone = within(screen.getByRole('region', { name: 'Ask everyone to try it' }))
  expect(everyone.getByLabelText('No document needed (ask questions directly)')).toBeChecked()
  fireEvent.click(everyone.getByRole('button', { name: 'Add to evaluation requests' }))
  await waitFor(() => expect(api.createRequest).toHaveBeenCalledWith({
    item_kind: 'knowledge_base', item_id: 'kb-oid', note: '', document_mode: 'none', document_uuids: [],
  }))
})

it('keeps blank DataStatement collapsed by default and explains empty in-progress reports clearly', async () => {
  api.list.mockResolvedValue([invite({ evaluations: [{
    uuid: 'ev-empty', evaluator_email: 'ra@other.test', evaluator_name: 'Sam', status: 'in_progress',
    started_at: '2026-12-10T12:00:00Z', updated_at: '2026-12-10T12:00:00Z', submitted_at: null,
    progress_note: '', conversation_uuid: 'c-empty', used_own_documents: false, item_problem: '', replies: [],
    report: { current_practice: null, what_worked: null, what_was_wrong: null, corrections: [], what_is_missing: null,
      verdict: null, verdict_reason: null, task_frequency: '', suggested_changes: [], open_questions: [] },
  }] })])
  render(<CatalogEvaluationsTab />)
  const badge = await screen.findByText('(not written yet)')
  expect(badge.closest('details')).not.toHaveAttribute('open')
  fireEvent.click(await screen.findByRole('button', { name: /Show report/ }))
  expect(screen.getByText(/no answers saved yet\./)).toBeInTheDocument()
  expect(screen.queryByText('No verdict yet')).not.toBeInTheDocument()
})
