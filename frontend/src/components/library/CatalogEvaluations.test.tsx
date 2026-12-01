import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ create: vi.fn(), list: vi.fn(), resend: vi.fn(), revoke: vi.fn(), toast: vi.fn() }))
vi.mock('../../api/catalogEvaluations', () => ({
  createEvaluationInvite: api.create, listEvaluationInvites: api.list,
  resendEvaluationInvite: api.resend, revokeEvaluationInvite: api.revoke,
}))
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast: api.toast }) }))
vi.mock('../shared/useConfirm', () => ({ useConfirm: () => () => Promise.resolve(true) }))
vi.mock('../shared/PanelFocusTrap', () => ({ FocusTrap: ({ children }: { children: React.ReactNode }) => <>{children}</> }))
vi.mock('../shared/DocumentPickerDialog', () => ({
  DocumentPickerDialog: ({ onSelect }: { onSelect: (docs: { uuid: string; title: string }[]) => void }) => (
    <button type="button" onClick={() => onSelect([{ uuid: 'doc-1', title: 'Sample award.pdf' }])}>Pick sample</button>
  ),
}))

import { EvaluationInviteList, ItemEvaluationsDialog, evaluationTarget } from './CatalogEvaluations'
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

  it('says when the item did not run for the evaluator', () => {
    render(<EvaluationInviteList onChanged={vi.fn()} invites={[invite({ evaluations: [{
      uuid: 'ev-2', evaluator_email: 'ra@other.test', evaluator_name: '', status: 'in_progress',
      started_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', submitted_at: null,
      progress_note: '', conversation_uuid: 'c2', used_own_documents: false,
      item_problem: 'The knowledge base can\'t answer questions yet.',
      report: { current_practice: null, what_worked: null, what_was_wrong: null, corrections: [], what_is_missing: null,
        verdict: null, verdict_reason: null, task_frequency: '', suggested_changes: [], open_questions: [] },
    }] })]} />)
    expect(screen.getByText("· item didn't run")).toBeInTheDocument()
  })

  it('shows a report, marks what the assistant drafted, and flags a forwarded link', () => {
    render(<EvaluationInviteList onChanged={vi.fn()} invites={[invite({ evaluations: [{
      uuid: 'ev-1', evaluator_email: 'someone@else.test', evaluator_name: 'Sam', status: 'submitted',
      started_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', submitted_at: '2026-12-02T00:00:00Z',
      progress_note: '', conversation_uuid: 'c1', used_own_documents: false, item_problem: '',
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
