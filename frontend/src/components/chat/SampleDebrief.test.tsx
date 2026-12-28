import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { ToolStatusLine } from './ToolCallDisplay'
import { takeEvaluationKickoff } from '../../lib/evaluationKickoff'

const navigate = vi.fn()
const openSampleDebrief = vi.fn()
const setEvaluationCredit = vi.fn()
const getEvaluationCredit = vi.fn()

vi.mock('@tanstack/react-router', () => ({ useNavigate: () => navigate }))
vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => ({}) }))
vi.mock('../../contexts/CertificationPanelContext', () => ({ useCertificationPanelOptional: () => null }))
vi.mock('../../api/catalogEvaluations', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/catalogEvaluations')>(),
  openSampleDebrief: (...args: unknown[]) => openSampleDebrief(...args),
  setEvaluationCredit: (...args: unknown[]) => setEvaluationCredit(...args),
  getEvaluationCredit: (...args: unknown[]) => getEvaluationCredit(...args),
}))

beforeEach(() => { navigate.mockReset(); openSampleDebrief.mockReset(); setEvaluationCredit.mockReset(); getEvaluationCredit.mockReset(); sessionStorage.clear() })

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
  expect(screen.getByText(/This conversation stays private, apart from what you leave ticked below/)).toBeInTheDocument()
  // What chat wrote about this conversation is shown before it can go anywhere.
  expect(screen.getByLabelText('The summary that would be sent')).toHaveTextContent('Filled 9 of 12 fields.')
  expect(screen.getByRole('checkbox', { name: /Send the catalog team chat’s summary/ })).toBeChecked()
  expect(openSampleDebrief).not.toHaveBeenCalled()

  fireEvent.click(screen.getByRole('button', { name: 'Tell us how it went' }))
  await waitFor(() => expect(navigate).toHaveBeenCalled())
  expect(openSampleDebrief).toHaveBeenCalledWith({
    item_kind: 'workflow', item_ref: 'w1', document_uuids: ['d1'], what_it_produced: 'Filled 9 of 12 fields.',
  })
  expect(navigate.mock.calls[0][0].search).toMatchObject({ mode: 'chat', conversation: 'c-debrief' })
  expect(takeEvaluationKickoff('c-debrief')?.documentUuids).toEqual(['d1'])
})

it('sends no summary of this conversation when the person takes it out', async () => {
  openSampleDebrief.mockResolvedValue({ conversation_uuid: 'c-debrief', started: false, documents: [] })
  offer()
  fireEvent.click(screen.getByRole('checkbox', { name: /Send the catalog team chat’s summary/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Tell us how it went' }))
  await waitFor(() => expect(navigate).toHaveBeenCalled())
  expect(openSampleDebrief.mock.calls[0][0].what_it_produced).toBe('')
})

it('says the conversation stays private when chat wrote no summary and no files go along', () => {
  offer({ what_it_produced: '', document_uuids: [] })
  expect(screen.getByText(/This conversation stays private\.$/)).toBeInTheDocument()
  expect(screen.queryByRole('checkbox')).toBeNull()
})

it('offers to continue one already started, and does not restart a chat that has begun', async () => {
  openSampleDebrief.mockResolvedValue({ conversation_uuid: 'c-debrief', started: true, documents: [] })
  offer({ resume: true })
  fireEvent.click(screen.getByRole('button', { name: 'Continue the debrief' }))
  await waitFor(() => expect(navigate).toHaveBeenCalled())
  expect(takeEvaluationKickoff('c-debrief')).toBeNull()
  // If that debrief's conversation was deleted, a new one starts: it gets the summary and files too.
  expect(openSampleDebrief.mock.calls[0][0]).toMatchObject({ document_uuids: ['d1'], what_it_produced: 'Filled 9 of 12 fields.' })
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

const SAVED = { credit_opt_in: false, credit_label: '', credit_as: 'Rae RA, Boise State', credit_removed: false }

it('leaves the name box unticked, and saves the choice the moment it changes', async () => {
  getEvaluationCredit.mockResolvedValue(SAVED)
  setEvaluationCredit.mockResolvedValue({ ...SAVED, credit_opt_in: true, credit_label: 'Rae RA, Boise State' })
  submitCard({ evaluation_uuid: 'e1', credit_opt_in: false, credit_as: 'Rae RA, Boise State' })
  const box = await screen.findByRole('checkbox', { name: /Show my name on this item as “Rae RA, Boise State”/ })
  expect(box).not.toBeChecked()
  expect(screen.getByText(/you are counted but not named/)).toBeInTheDocument()
  fireEvent.click(box)
  await waitFor(() => expect(setEvaluationCredit).toHaveBeenCalledWith('e1', true))
  await waitFor(() => expect(box).toBeChecked())
  expect(screen.getByText(/Untick to take your name off/)).toBeInTheDocument()
})

it('shows the saved choice, not the one the card was made with', async () => {
  // Ticked earlier, then the page was reloaded: the card still says false.
  getEvaluationCredit.mockResolvedValue({ ...SAVED, credit_opt_in: true, credit_label: 'Rae RA, Boise State' })
  submitCard({ evaluation_uuid: 'e1', credit_opt_in: false, credit_as: 'Rae RA, Boise State' })
  // No box at all until the saved choice is known: never an unticked one that is wrong.
  expect(screen.queryByRole('checkbox')).toBeNull()
  expect(await screen.findByRole('checkbox')).toBeChecked()
  expect(getEvaluationCredit).toHaveBeenCalledWith('e1')
})

it('shows no box it cannot vouch for when the saved choice cannot be read, and lets them retry', async () => {
  getEvaluationCredit.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(SAVED)
  submitCard({ evaluation_uuid: 'e1', credit_opt_in: false, credit_as: '' })
  expect(await screen.findByRole('alert')).toHaveTextContent('Your current choice couldn’t be read.')
  expect(screen.queryByRole('checkbox')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('checkbox')).not.toBeChecked()
})

it('keeps the box as it was when the choice could not be saved', async () => {
  getEvaluationCredit.mockResolvedValue({ ...SAVED, credit_as: '' })
  setEvaluationCredit.mockRejectedValue(new Error('Add your name to your account first, so there is a name to show.'))
  submitCard({ evaluation_uuid: 'e1', credit_opt_in: false, credit_as: '' })
  const box = await screen.findByRole('checkbox')
  fireEvent.click(box)
  expect(await screen.findByRole('alert')).toHaveTextContent('Add your name to your account first')
  expect(box).not.toBeChecked()
})

it('lets the name be taken back after the report is filed', async () => {
  getEvaluationCredit.mockResolvedValue({ ...SAVED, credit_opt_in: true, credit_label: 'Rae RA, Boise State' })
  setEvaluationCredit.mockResolvedValue(SAVED)
  render(<ToolStatusLine
    call={{ tool_name: 'submit_catalog_evaluation', tool_call_id: 's1', args: {} }}
    result={{ tool_name: 'submit_catalog_evaluation', tool_call_id: 's1', quality: null, content: {
      needs_confirmation: true, approval_label: 'Submit feedback', preview: 'Useful as it is.', evaluation_uuid: 'e1',
      evaluation_report: { verdict: 'useful', corrections: [], suggested_changes: [], open_questions: [] },
    } }}
    approvalHistory={{ label: 'Approved', detail: 'Feedback submitted.' }}
  />)
  const box = await screen.findByRole('checkbox', { name: /Show my name on this item/ })
  expect(box).toBeChecked()
  fireEvent.click(box)
  await waitFor(() => expect(setEvaluationCredit).toHaveBeenCalledWith('e1', false))
  await waitFor(() => expect(box).not.toBeChecked())
})

it('says so when the catalog team took the name off, with no box to put it back', async () => {
  getEvaluationCredit.mockResolvedValue({ ...SAVED, credit_removed: true })
  submitCard({ evaluation_uuid: 'e1', credit_as: 'Rae RA' })
  expect(await screen.findByText(/The catalog team took your name off this item/)).toBeInTheDocument()
  expect(screen.queryByRole('checkbox')).toBeNull()
})

it('shows no name box on a card from before the choice existed', () => {
  submitCard({})
  expect(screen.queryByRole('checkbox')).toBeNull()
  expect(screen.getByRole('button', { name: 'Submit feedback' })).toBeInTheDocument()
})


it('lists the files that would go along and sends none when the person takes them out', async () => {
  openSampleDebrief.mockResolvedValue({ conversation_uuid: 'c-debrief', started: true, documents: [] })
  offer({ documents: [{ uuid: 'd1', title: 'Award notice.pdf' }] })
  expect(screen.getByLabelText('The files that would be attached')).toHaveTextContent('Award notice.pdf')
  fireEvent.click(screen.getByRole('checkbox', { name: /Attach the file it was used on/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Tell us how it went' }))
  await waitFor(() => expect(openSampleDebrief).toHaveBeenCalled())
  expect(openSampleDebrief.mock.calls[0][0]).toMatchObject({ document_uuids: [] })
})

it('can open the debrief again from the same card', async () => {
  openSampleDebrief.mockResolvedValue({ conversation_uuid: 'c-debrief', started: true, documents: [] })
  offer()
  fireEvent.click(screen.getByRole('button', { name: 'Tell us how it went' }))
  await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1))
  const again = await screen.findByRole('button', { name: 'Tell us how it went' })
  expect(again).toBeEnabled()
  fireEvent.click(again)
  await waitFor(() => expect(navigate).toHaveBeenCalledTimes(2))
})

it('uses singular grammar for one file, plural for multiple, and renders cleanly without an outer tool card', () => {
  const { container, unmount } = offer({ documents: [{ uuid: 'd1', title: 'Award.pdf' }] })
  expect(screen.getByText(/read and quote it, in a conversation/)).toBeInTheDocument()
  expect(container.querySelector('.agent-tool-card')).toBeNull()
  unmount()

  offer({ documents: [{ uuid: 'd1', title: 'Award.pdf' }, { uuid: 'd2', title: 'Budget.xlsx' }] })
  expect(screen.getByText(/read and quote them, in a conversation/)).toBeInTheDocument()
})

it('renders nothing for non-offered debrief statuses and hides CreditChoice on Replaced submit cards', () => {
  const { container } = render(<ToolStatusLine
    call={{ tool_name: 'offer_sample_debrief', tool_call_id: 'o2', args: {} }}
    result={{ tool_name: 'offer_sample_debrief', tool_call_id: 'o2', quality: null, content: { status: 'not_ready' } }}
  />)
  expect(container).toBeEmptyDOMElement()

  render(<ToolStatusLine
    call={{ tool_name: 'submit_catalog_evaluation', tool_call_id: 's-old', args: {} }}
    result={{ tool_name: 'submit_catalog_evaluation', tool_call_id: 's-old', quality: null, content: {
      needs_confirmation: true, approval_label: 'Submit feedback', preview: 'Old report.', evaluation_uuid: 'e1',
      evaluation_report: { verdict: 'useful', corrections: [], suggested_changes: [], open_questions: [] },
    } }}
    approvalHistory={{ label: 'Replaced', detail: 'Updated after your changes.' }}
  />)
  expect(screen.getByText('Updated after your changes.')).toBeInTheDocument()
  expect(getEvaluationCredit).not.toHaveBeenCalled()
})

it('auto-expands extraction results when expand_results is set in an evaluation chat', () => {
  const { container } = render(<ToolStatusLine
    call={{ tool_name: 'run_extraction', tool_call_id: 'ex-1', args: {} }}
    result={{ tool_name: 'run_extraction', tool_call_id: 'ex-1', quality: null, content: {
      extraction_set: 'NIHAwardExtract',
      fields: ['Award Number'],
      entities: [{ 'Award Number': 'R01-GM123456' }],
      expand_results: true,
    } }}
  />)
  const details = container.querySelector('details.agent-extraction-result') as HTMLDetailsElement | null
  expect(details).not.toBeNull()
  expect(details?.open).toBe(true)
})
