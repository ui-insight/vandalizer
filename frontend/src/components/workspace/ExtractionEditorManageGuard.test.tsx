import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/client'

// Only an extraction's creator or a team admin can change it. A teammate
// gets no rename / add-field / Delete controls, and anything that still
// reaches an edit says why instead of failing with "SearchSet not found".

const NOT_YOURS = "Only this extraction's creator or a team admin can change it. Make a copy to edit your own."

// Hook mocks return the same objects on every render, as the real hooks do;
// fresh ones each render would re-run the panel's effects forever.
const m = vi.hoisted(() => {
  const toast = vi.fn()
  const closeExtraction = vi.fn()
  const remove = vi.fn()
  return {
    toast, closeExtraction, remove,
    toastCtx: { toast },
    workspace: {
      openExtractionId: 'ss-1', extractionOpenSignal: 0, openExtraction: vi.fn(), closeExtraction,
      selectedDocUuids: [], selectedDocNames: {}, setSelectedDocUuids: vi.fn(), setSelectedDocNames: vi.fn(),
      setHighlightTerms: vi.fn(), viewDocument: vi.fn(), bumpActivitySignal: vi.fn(),
      consumeExtractionResults: () => null, activeProjectUuid: null, activeProjectRootFolder: null,
    },
    auth: { user: { user_id: 'member', is_examiner: false } },
    shareLink: vi.fn(),
    confirm: vi.fn(),
    sparkline: { scores: [], refresh: vi.fn() },
    items: {
      items: [{ id: 'i1', searchphrase: 'Award amount', searchset: 'ss-1', searchtype: 'extraction', title: 'Award amount', is_optional: false, enum_values: [] }],
      loading: false, refresh: vi.fn(), add: vi.fn(), remove, update: vi.fn(), reorder: vi.fn(),
    },
  }
})
const { toast, closeExtraction, remove } = m
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => m.toastCtx }))
vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => m.workspace }))
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => m.auth }))
vi.mock('../../lib/shareLink', () => ({ useShareLink: () => m.shareLink }))
vi.mock('../shared/useConfirm', () => ({ useConfirm: () => m.confirm }))
vi.mock('../../hooks/useQualitySparkline', () => ({ useQualitySparkline: () => m.sparkline }))
vi.mock('../../hooks/useExtractions', () => ({ useSearchSetItems: () => m.items }))
vi.mock('../extractions/ExtractionAutovalidatePanel', () => ({ ExtractionAutovalidatePanel: () => null }))
vi.mock('../extractions/CrossFieldRulesSection', () => ({ CrossFieldRulesSection: () => null }))
vi.mock('./ExtractionTutorial', () => ({ ExtractionTutorial: () => null }))
vi.mock('./RunHistoryTab', () => ({ RunHistoryTab: () => null }))
vi.mock('../../api/config', () => ({ getModels: vi.fn().mockResolvedValue([]) }))

const api = vi.hoisted(() => ({
  getSearchSet: vi.fn(),
  deleteSearchSet: vi.fn(),
  getQualityStatus: vi.fn(),
  listTestCases: vi.fn(),
  getExtractionQualityHistory: vi.fn(),
  getExtractionHistory: vi.fn(),
}))
vi.mock('../../api/extractions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api/extractions')>()),
  ...api,
}))

import { ExtractionEditorPanel } from './ExtractionEditorPanel'

function searchSet(can_manage: boolean) {
  return {
    id: 'oid', uuid: 'ss-1', title: 'Award terms', status: 'active', set_type: 'extraction',
    user_id: 'owner1', team_id: 'team-1', is_global: false, verified: false, item_count: 1,
    extraction_config: {}, can_manage,
  }
}

function renderPanel() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><ExtractionEditorPanel /></QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  m.confirm.mockResolvedValue(true)
  api.getQualityStatus.mockResolvedValue({ status: 'unvalidated' })
  api.listTestCases.mockResolvedValue([])
  api.getExtractionQualityHistory.mockResolvedValue({ runs: [] })
  api.getExtractionHistory.mockResolvedValue([])
})

describe("Extraction editor on a teammate's extraction", () => {
  it('shows the notice and hides rename, add field and Delete', async () => {
    api.getSearchSet.mockResolvedValue(searchSet(false))
    renderPanel()
    expect(await screen.findByRole('note')).toHaveTextContent('only its creator or a team admin can change it')
    expect(screen.queryByRole('button', { name: 'Edit title' })).toBeNull()
    expect(screen.queryByLabelText('Add term to extract')).toBeNull()
    fireEvent.click(screen.getByRole('tab', { name: /Tools/ }))
    expect(screen.queryByText('Delete')).toBeNull()
    expect(screen.getByText('Clone')).toBeTruthy()
  }, 60000)

  it('refuses a field edit with a clear message instead of calling the server', async () => {
    api.getSearchSet.mockResolvedValue(searchSet(false))
    renderPanel()
    fireEvent.click(await screen.findByRole('button', { name: 'Remove Award amount' }))
    expect(toast).toHaveBeenCalledWith(NOT_YOURS, 'error')
    expect(remove).not.toHaveBeenCalled()
  }, 30000)
})

describe('Extraction editor for whoever can manage it', () => {
  it('keeps rename, add field and Delete', async () => {
    api.getSearchSet.mockResolvedValue(searchSet(true))
    renderPanel()
    expect(await screen.findByRole('button', { name: 'Edit title' })).toBeTruthy()
    expect(screen.getByLabelText('Add term to extract')).toBeTruthy()
    expect(screen.queryByRole('note')).toBeNull()
  }, 30000)

  it('says so when a delete is refused, and keeps the editor open', async () => {
    api.getSearchSet.mockResolvedValue(searchSet(true))
    api.deleteSearchSet.mockRejectedValue(new ApiError(404, 'SearchSet not found'))
    renderPanel()
    await screen.findByRole('button', { name: 'Edit title' })
    fireEvent.click(screen.getByRole('tab', { name: /Tools/ }))
    fireEvent.click(screen.getByText('Delete'))
    await waitFor(() => expect(toast).toHaveBeenCalledWith(NOT_YOURS, 'error'))
    expect(closeExtraction).not.toHaveBeenCalled()
  }, 30000)
})
