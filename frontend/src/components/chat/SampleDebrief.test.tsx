import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { ToolStatusLine } from './ToolCallDisplay'
import { takeEvaluationKickoff } from '../../lib/evaluationKickoff'

const navigate = vi.fn()
const openSampleDebrief = vi.fn()
const setEvaluationCredit = vi.fn()

vi.mock('@tanstack/react-router', () => ({ useNavigate: () => navigate }))
vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => ({}) }))
vi.mock('../../contexts/CertificationPanelContext', () => ({ useCertificationPanelOptional: () => null }))
vi.mock('../../api/catalogEvaluations', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/catalogEvaluations')>(),
  openSampleDebrief: (...args: unknown[]) => openSampleDebrief(...args),
  setEvaluationCredit: (...args: unknown[]) => setEvaluationCredit(...args),
}))

beforeEach(() => { navigate.mockReset(); openSampleDebrief.mockReset(); setEvaluationCredit.mockReset(); sessionStorage.clear() })

function offer(overrides: Record<string, unknown> = {}) {
  return render(<ToolStatusLine
    call={{ tool_name: 'offer_sample_debrief', tool_call_id: 'o1', args: {} }}
    result={{ tool_name: 'offer_sample_debrief', tool_call_id: 'o1', quality: null, content: {
      status: 'offered',
      debrief_offer: {
        item_kind: 'workflow', item_ref: 'w1', item_name: 'Award setup', resume: false,
        document_uuids: ['d1'], what_it_produced: 'Filled 9 of 12 fields.', ...overrides,
      },
    } }}
  />)
}

it('says who can read the debrief before the button, and opens it as its own conversation', async () => {
  openSampleDebrief.mockResolvedValue({ conversation_uuid: 'c-debrief', started: false, documents: [{ uuid: 'd1', title: 'Award.pdf' }] })
  offer()
  expect(screen.getByText(/separate conversation that the catalog team can read/)).toBeInTheDocument()
  expect(screen.getByText(/This conversation stays private/)).toBeInTheDocument()
  expect(openSampleDebrief).not.toHaveBeenCalled()

  fireEvent.click(screen.getByRole('button', { name: 'Tell us how it went' }))
  await waitFor(() => expect(navigate).toHaveBeenCalled())
  expect(openSampleDebrief).toHaveBeenCalledWith({
    item_kind: 'workflow', item_ref: 'w1', document_uuids: ['d1'], what_it_produced: 'Filled 9 of 12 fields.',
  })
  expect(navigate.mock.calls[0][0].search).toMatchObject({ mode: 'chat', conversation: 'c-debrief' })
  expect(takeEvaluationKickoff('c-debrief')?.documentUuids).toEqual(['d1'])
})

it('offers to continue one already started, and does not restart a chat that has begun', async () => {
  openSampleDebrief.mockResolvedValue({ conversation_uuid: 'c-debrief', started: true, documents: [] })
  offer({ resume: true })
  fireEvent.click(screen.getByRole('button', { name: 'Continue the debrief' }))
  await waitFor(() => expect(navigate).toHaveBeenCalled())
  expect(takeEvaluationKickoff('c-debrief')).toBeNull()
})

it('says so when the debrief does not open and lets them try again', async () => {
  openSampleDebrief.mockRejectedValue(new Error('This item is no longer in the shared catalog.'))
  offer()
  fireEvent.click(screen.getByRole('button', { name: 'Tell us how it went' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('no longer in the shared catalog')
  expect(navigate).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Tell us how it went' })).toBeEnabled()
})

it('shows no card for an offer it cannot act on', () => {
  offer({ item_kind: 'automation' })
  expect(screen.queryByRole('button', { name: 'Tell us how it went' })).toBeNull()
})

function submitCard(content: Record<string, unknown>) {
  return render(<ToolStatusLine
    call={{ tool_name: 'submit_catalog_evaluation', tool_call_id: 's1', args: {} }}
    result={{ tool_name: 'submit_catalog_evaluation', tool_call_id: 's1', quality: null, content: {
      needs_confirmation: true, approval_label: 'Submit feedback', preview: 'Useful as it is: Award setup.',
      evaluation_report: { verdict: 'useful', corrections: [], suggested_changes: [], open_questions: [] }, ...content,
    } }}
    onConfirm={vi.fn()}
  />)
}

it('leaves the name box unticked, and saves the choice the moment it changes', async () => {
  setEvaluationCredit.mockResolvedValue({ credit_opt_in: true, credit_label: 'Rae RA, Boise State' })
  submitCard({ evaluation_uuid: 'e1', credit_opt_in: false, credit_as: 'Rae RA, Boise State' })
  const box = screen.getByRole('checkbox', { name: /Show my name on this item as “Rae RA, Boise State”/ })
  expect(box).not.toBeChecked()
  expect(screen.getByText(/you are counted but not named/)).toBeInTheDocument()
  fireEvent.click(box)
  await waitFor(() => expect(setEvaluationCredit).toHaveBeenCalledWith('e1', true))
  await waitFor(() => expect(box).toBeChecked())
})

it('unticks the box again when the choice could not be saved', async () => {
  setEvaluationCredit.mockRejectedValue(new Error('Add your name to your account first, so there is a name to show.'))
  submitCard({ evaluation_uuid: 'e1', credit_opt_in: false, credit_as: '' })
  const box = screen.getByRole('checkbox')
  fireEvent.click(box)
  expect(await screen.findByRole('alert')).toHaveTextContent('Add your name to your account first')
  expect(box).not.toBeChecked()
})

it('shows no name box on a card from before the choice existed', () => {
  submitCard({})
  expect(screen.queryByRole('checkbox')).toBeNull()
  expect(screen.getByRole('button', { name: 'Submit feedback' })).toBeInTheDocument()
})
