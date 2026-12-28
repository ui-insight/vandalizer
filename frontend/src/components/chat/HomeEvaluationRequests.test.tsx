import type { ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import type { HomeEvaluationRequest } from '../../api/catalogEvaluations'

const api = vi.hoisted(() => ({ list: vi.fn(), open: vi.fn(), navigate: vi.fn(), userId: 'reader' }))
vi.mock('../../api/catalogEvaluations', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/catalogEvaluations')>(),
  listHomeEvaluationRequests: api.list,
  openEvaluationRequest: api.open,
}))
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => api.navigate }))
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ user: { id: api.userId } }) }))

import { HomeEvaluationRequests } from './HomeEvaluationRequests'
import { takeEvaluationKickoff } from '../../lib/evaluationKickoff'

function request(overrides: Partial<HomeEvaluationRequest> = {}): HomeEvaluationRequest {
  return {
    uuid: 'req-1', item_name: 'NIH award fields', item_kind: 'search_set', item_kind_label: 'extraction',
    description: 'Pulls the award number and dates from an NIH notice of award.', note: '', document_mode: 'provided',
    created_at: '2026-12-01T00:00:00Z', status: 'not_started', conversation_uuid: null, ...overrides,
  }
}

function renderHome() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  return render(<HomeEvaluationRequests />, { wrapper })
}

beforeEach(() => {
  vi.clearAllMocks()
  api.userId = 'reader'
  localStorage.clear()
  sessionStorage.clear()
})

it('offers each request in plain words and opens the evaluation chat on "Try it"', async () => {
  api.list.mockResolvedValue([request({ note: 'Try it on a recent award.' })])
  api.open.mockResolvedValue({ evaluation_uuid: 'ev-1', conversation_uuid: 'conv-1', created: true, started: false, documents: [{ uuid: 'd1', title: 'Award.pdf' }] })
  renderHome()
  const section = await screen.findByRole('region', { name: 'Help us test new tools' })
  expect(within(section).getByText(/About 15 minutes, and you can stop and come back anytime/)).toBeInTheDocument()
  expect(within(section).getByText(/Pulls the award number/)).toBeInTheDocument()
  expect(within(section).getByText('Sample document ready')).toBeInTheDocument()
  expect(within(section).getByText('“Try it on a recent award.”')).toBeInTheDocument()

  fireEvent.click(within(section).getByRole('button', { name: 'Try it: NIH award fields' }))
  await waitFor(() => expect(api.navigate).toHaveBeenCalled())
  expect(api.open).toHaveBeenCalledWith('req-1')
  expect(api.navigate.mock.calls[0][0].search).toMatchObject({ mode: 'chat', conversation: 'conv-1' })
  // The chat starts itself, as it does from an emailed link.
  expect(takeEvaluationKickoff('conv-1')?.documentUuids).toEqual(['d1'])
})

it('puts one already started first, as "Continue", without starting the chat over', async () => {
  api.list.mockResolvedValue([request({ uuid: 'req-2', item_name: 'Budget review' }), request({ status: 'in_progress', conversation_uuid: 'conv-1' })])
  api.open.mockResolvedValue({ evaluation_uuid: 'ev-1', conversation_uuid: 'conv-1', created: false, started: true, documents: [] })
  renderHome()
  const rows = await screen.findAllByRole('listitem')
  expect(rows[0]).toHaveTextContent('In progress · Pick up where you left off.')
  expect(within(rows[0]).queryByRole('button', { name: /Not now/ })).not.toBeInTheDocument()
  fireEvent.click(within(rows[0]).getByRole('button', { name: 'Continue: NIH award fields' }))
  await waitFor(() => expect(api.navigate).toHaveBeenCalled())
  expect(takeEvaluationKickoff('conv-1')).toBeNull()
})

it('"Not now" sets one aside for good, and the section goes away when nothing is left', async () => {
  api.list.mockResolvedValue([request(), request({ uuid: 'req-2', item_name: 'Budget review' })])
  renderHome()
  fireEvent.click(await screen.findByRole('button', { name: 'Not now: NIH award fields' }))
  expect(screen.queryByText('NIH award fields')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Show the one you set aside' })).toBeInTheDocument()
  expect(JSON.parse(localStorage.getItem('home:evaluationRequests:hidden:reader') || '[]')).toEqual(['req-1'])
  fireEvent.click(screen.getByRole('button', { name: 'Not now: Budget review' }))
  expect(screen.queryByRole('region', { name: 'Help us test new tools' })).not.toBeInTheDocument()
})

it('loads each account’s requests and remembers its dismissals separately', async () => {
  api.list.mockResolvedValueOnce([request(), request({ uuid: 'req-2', item_name: 'Restricted workflow' })])
    .mockResolvedValueOnce([request()])
  const { rerender } = renderHome()
  fireEvent.click(await screen.findByRole('button', { name: 'Not now: NIH award fields' }))
  expect(screen.getByText('Restricted workflow')).toBeInTheDocument()

  api.userId = 'another-reader'
  rerender(<HomeEvaluationRequests />)
  expect(screen.queryByText('Restricted workflow')).not.toBeInTheDocument()
  expect(await screen.findByRole('button', { name: 'Try it: NIH award fields' })).toBeInTheDocument()
})

it('shows nothing when there are no requests, or only ones already submitted', async () => {
  api.list.mockResolvedValue([request({ status: 'submitted' })])
  renderHome()
  await waitFor(() => expect(api.list).toHaveBeenCalled())
  expect(screen.queryByRole('region', { name: 'Help us test new tools' })).not.toBeInTheDocument()
})

it('says so when a request can no longer be opened', async () => {
  api.list.mockResolvedValue([request()])
  api.open.mockRejectedValue(new Error('That evaluation request was taken down.'))
  renderHome()
  fireEvent.click(await screen.findByRole('button', { name: 'Try it: NIH award fields' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('taken down')
  expect(api.navigate).not.toHaveBeenCalled()
})

it('shows item-kind pills, KB question-only mode, recency, Hide on in-progress rows, and never buries 4+ in-progress items', async () => {
  api.list.mockResolvedValue([
    request({ uuid: 'ip-1', item_name: 'Workflow A', item_kind: 'workflow', item_kind_label: 'workflow', status: 'in_progress', conversation_uuid: 'c1', updated_at: '2026-12-20T12:00:00Z' }),
    request({ uuid: 'ip-2', item_name: 'Skill B', item_kind: 'skill', item_kind_label: 'Skill', status: 'in_progress', conversation_uuid: 'c2' }),
    request({ uuid: 'ip-3', item_name: 'Extract C', item_kind: 'search_set', item_kind_label: 'extraction', status: 'in_progress', conversation_uuid: 'c3' }),
    request({ uuid: 'ip-4', item_name: 'KB D', item_kind: 'knowledge_base', item_kind_label: 'knowledge base', status: 'in_progress', conversation_uuid: 'c4' }),
    request({ uuid: 'kb-new', item_name: 'NSF PAPPG Reference', item_kind: 'knowledge_base', item_kind_label: 'knowledge base', document_mode: 'none', status: 'not_started' }),
  ])
  renderHome()
  const section = await screen.findByRole('region', { name: 'Help us test new tools' })
  // All 4 in-progress rows are directly visible above "More to try (1)".
  expect(within(section).getByText('Workflow A')).toBeInTheDocument()
  expect(within(section).getByText('KB D')).toBeInTheDocument()
  expect(within(section).getByText('More to try (1)')).toBeInTheDocument()
  expect(within(section).getByText('Workflow')).toBeInTheDocument()
  expect(within(section).getByText('Skill')).toBeInTheDocument()
  expect(within(section).getByText('Extraction')).toBeInTheDocument()
  expect(within(section).getByText(/Updated Dec 20\./)).toBeInTheDocument()
  expect(within(section).getByText('Ask your own questions')).toBeInTheDocument()

  // An in-progress row can be hidden from Home via "Hide" and restored later.
  fireEvent.click(within(section).getByRole('button', { name: 'Hide: Workflow A' }))
  expect(within(section).queryByText('Workflow A')).not.toBeInTheDocument()
  expect(within(section).getByRole('button', { name: 'Show the one you set aside' })).toBeInTheDocument()
})

it('keeps a restore control when the sole in-progress evaluation is hidden, and does not hide a reset request', async () => {
  api.list.mockResolvedValue([request({ uuid: 'ip-only', item_name: 'Solo eval', status: 'in_progress', conversation_uuid: 'c-solo' })])
  const { unmount } = renderHome()
  fireEvent.click(await screen.findByRole('button', { name: 'Hide: Solo eval' }))
  expect(screen.queryByText('Solo eval')).not.toBeInTheDocument()
  expect(screen.getByText(/You hid 1 in-progress evaluation from Home/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Show the one you set aside' }))
  expect(screen.getByText('Solo eval')).toBeInTheDocument()

  // Hiding in_progress keys by conversation_uuid, so abandoning & restarting with a new conversation never auto-hides it.
  fireEvent.click(screen.getByRole('button', { name: 'Hide: Solo eval' }))
  unmount()
  api.list.mockResolvedValue([request({ uuid: 'ip-only', item_name: 'Solo eval', status: 'not_started', conversation_uuid: null })])
  const r2 = renderHome()
  expect(await screen.findByRole('button', { name: 'Try it: Solo eval' })).toBeInTheDocument()
  r2.unmount()

  api.list.mockResolvedValue([request({ uuid: 'ip-only', item_name: 'Solo eval', status: 'in_progress', conversation_uuid: 'c-new' })])
  const r3 = renderHome()
  expect(await screen.findByRole('button', { name: 'Continue: Solo eval' })).toBeInTheDocument()
  r3.unmount()

  // Mixed hidden banner keeps counts consistent when both an in-progress and a not-started item are hidden.
  localStorage.clear()
  api.list.mockResolvedValue([
    request({ uuid: 'ip-mix', item_name: 'Started item', status: 'in_progress', conversation_uuid: 'c-mix' }),
    request({ uuid: 'ns-mix', item_name: 'New item', status: 'not_started', conversation_uuid: null }),
  ])
  renderHome()
  fireEvent.click(await screen.findByRole('button', { name: 'Hide: Started item' }))
  fireEvent.click(screen.getByRole('button', { name: 'Not now: New item' }))
  expect(screen.getByText(/You set aside 2 evaluation requests \(including 1 in progress\)/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Show the 2 you set aside' })).toBeInTheDocument()
})
