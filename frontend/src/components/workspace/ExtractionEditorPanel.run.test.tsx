/** The extraction editor's wiring for a spreadsheet read in parts (#1280):
 * results named by the document they came from, the caveats kept on the
 * timeout-recovery path, conflicts not shown as "N/A", and "Fill from
 * extraction" saving nothing until the user keeps the values. The API is
 * mocked; no request leaves the test. */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/client'

const mocks = vi.hoisted(() => ({
  workspace: {} as Record<string, unknown>,
  runExtractionSync: vi.fn(),
  getExtractionHistory: vi.fn(),
  listTestCases: vi.fn(),
  save: vi.fn(),
  toast: vi.fn(),
  // Hooks return the same objects every render, as the real ones do; a new
  // function each render re-runs the panel's effects without end.
  stable: {
    shareLink: vi.fn(), confirm: vi.fn(), sparkline: { scores: [], refresh: vi.fn() }, retry: vi.fn(),
    user: { user: { user_id: 'u1', is_examiner: false, is_admin: false } },
    items: null as unknown,
  },
}))

vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => mocks.workspace }))
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast: mocks.toast }) }))
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => mocks.stable.user }))
vi.mock('../../lib/shareLink', () => ({ useShareLink: () => mocks.stable.shareLink }))
vi.mock('../shared/useConfirm', () => ({ useConfirm: () => mocks.stable.confirm }))
vi.mock('../../hooks/useQualitySparkline', () => ({ useQualitySparkline: () => mocks.stable.sparkline }))
vi.mock('../../hooks/useTestCaseSave', () => {
  const value = { save: (...args: unknown[]) => mocks.save(...args), retry: async () => true, saving: false, error: null }
  return { useTestCaseSave: () => value }
})
vi.mock('../../hooks/useExtractions', () => {
  const value = {
    items: [
      { id: 'i1', searchphrase: 'Sponsor', searchset: 'ss-1', searchtype: 'extraction', title: null, is_optional: false, enum_values: [] },
      { id: 'i2', searchphrase: 'Vendor', searchset: 'ss-1', searchtype: 'extraction', title: null, is_optional: false, enum_values: [] },
    ],
    loading: false, refresh: vi.fn(), add: vi.fn(), remove: vi.fn(), update: vi.fn(), reorder: vi.fn(),
  }
  return { useSearchSetItems: () => value }
})
vi.mock('../../api/config', () => ({ getModels: vi.fn().mockResolvedValue([]) }))
vi.mock('../../api/extractions', async importOriginal => {
  const actual = await importOriginal<typeof import('../../api/extractions')>()
  const pending = () => new Promise(() => {})  // never settles: no effect follows
  const stubbed = Object.fromEntries(
    Object.entries(actual).map(([name, value]) => [name, typeof value === 'function' && /^[a-z]/.test(name) ? vi.fn(pending) : value]),
  )
  return {
    ...stubbed,
    fieldSupportState: actual.fieldSupportState,
    getSearchSet: vi.fn().mockResolvedValue({
      id: 'ss-1', uuid: 'ss-1', title: 'Award', status: 'active', set_type: 'extraction', user_id: 'u1', team_id: null,
      is_global: false, verified: false, item_count: 2, extraction_config: {}, can_manage: true,
    }),
    getQualityStatus: vi.fn().mockResolvedValue(null),
    runExtractionSync: mocks.runExtractionSync,
    getExtractionHistory: mocks.getExtractionHistory,
    listTestCases: mocks.listTestCases,
    getExtractionQualityHistory: vi.fn().mockResolvedValue({ runs: [] }),
  }
})

import { ExtractionEditorPanel } from './ExtractionEditorPanel'

const readInParts = {
  document_uuid: 'sheet', title: 'budget.xlsx', codes: ['spreadsheet_read_in_parts'],
  text: 'this spreadsheet is too large to read in one piece, so it was read in 4 parts', conflict_fields: ['Vendor'],
}

function workspace(overrides: Record<string, unknown> = {}) {
  mocks.workspace = {
    openExtractionId: 'ss-1', extractionOpenSignal: 0, openExtraction: vi.fn(), closeExtraction: vi.fn(),
    selectedDocUuids: ['sheet', 'pdf'], selectedDocNames: { sheet: 'budget.xlsx', pdf: 'award.pdf' },
    setSelectedDocUuids: vi.fn(), setSelectedDocNames: vi.fn(), setHighlightTerms: vi.fn(), viewDocument: vi.fn(),
    bumpActivitySignal: vi.fn(), consumeExtractionResults: () => null, activeProjectUuid: null, activeProjectRootFolder: null,
    ...overrides,
  }
}

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}><ExtractionEditorPanel /></QueryClientProvider>)
}

async function run() {
  renderPanel()
  const button = await screen.findByRole('button', { name: /^run$/i }, { timeout: 20000 })
  await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false))
  await act(async () => { fireEvent.click(button) })
}

beforeEach(() => {
  for (const mock of [mocks.runExtractionSync, mocks.getExtractionHistory, mocks.listTestCases, mocks.save, mocks.toast]) mock.mockReset()
  mocks.listTestCases.mockResolvedValue([])
  mocks.getExtractionHistory.mockResolvedValue({ runs: [] })
  mocks.save.mockResolvedValue(true)
  // Charts measure their container; jsdom has no ResizeObserver.
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver
  workspace()
})

describe('a run with a spreadsheet read in parts before another document', () => {
  it('names each result by the document it came from', async () => {
    mocks.runExtractionSync.mockResolvedValue({
      results: [{ Sponsor: null, Vendor: 'A' }, { Sponsor: null, Vendor: 'B' }, { Sponsor: 'DOE', Vendor: null }],
      sources: [{}, {}, {}],
      result_documents: ['sheet', 'sheet', 'pdf'],
      document_warnings: [{ ...readInParts, conflict_fields: [] }],
    })
    await run()
    expect(await screen.findByRole('radio', { name: /Document 3: award\.pdf/ }, { timeout: 20000 })).toBeTruthy()
    expect(screen.getByRole('radio', { name: /Document 1: budget\.xlsx · result 1 of 2/ })).toBeTruthy()
    expect(screen.queryByRole('radio', { name: /Document 2: award\.pdf/ })).toBeNull()
  }, 60000)

  it('shows a field the parts disagreed on as a conflict, not as N/A', async () => {
    workspace({ selectedDocUuids: ['sheet'], selectedDocNames: { sheet: 'budget.xlsx' } })
    mocks.runExtractionSync.mockResolvedValue({
      results: [{ Sponsor: 'NSF', Vendor: null }], sources: [{}], result_documents: ['sheet'], document_warnings: [readInParts],
    })
    await run()
    expect(await screen.findByText('Conflicting values (see the note above)', {}, { timeout: 20000 })).toBeTruthy()
    expect(screen.getByText(/One spreadsheet was read in parts/)).toBeTruthy()
  }, 60000)
})

describe('a run recovered from History after the request timed out', () => {
  it('keeps the caveats stored with the run', async () => {
    workspace({ selectedDocUuids: ['sheet'], selectedDocNames: { sheet: 'budget.xlsx' } })
    mocks.runExtractionSync.mockRejectedValue(new ApiError(0, 'timed out'))
    mocks.getExtractionHistory.mockResolvedValue({
      runs: [{ id: 'run-1', status: 'completed', models: [], result_snapshot: { normalized: { Sponsor: 'NSF', Vendor: null }, document_warnings: [readInParts] } }],
    })
    await run()
    expect(await screen.findByText(/One spreadsheet was read in parts/, {}, { timeout: 20000 })).toBeTruthy()
    expect(screen.getByText('Conflicting values (see the note above)')).toBeTruthy()
  }, 60000)
})

describe('Fill from extraction on a test case', () => {
  it('saves nothing until the values are kept, and keeps a typed value for a conflicted field', async () => {
    workspace({ selectedDocUuids: [], selectedDocNames: {} })
    mocks.listTestCases.mockResolvedValue([{
      uuid: 'tc-1', source_type: 'document', document_uuid: 'sheet', label: 'budget.xlsx', document_exists: true,
      expected_values: { Vendor: 'Acme (typed)' },
    }])
    mocks.runExtractionSync.mockResolvedValue({
      results: [{ Sponsor: 'NSF', Vendor: null }], sources: [{}], result_documents: ['sheet'], document_warnings: [readInParts],
    })
    renderPanel()
    fireEvent.click(await screen.findByText('Validate', {}, { timeout: 20000 }))
    fireEvent.click(await screen.findByRole('button', { name: /Expected values for/ }, { timeout: 20000 }))
    const fill = await screen.findByRole('button', { name: /Fill from extraction/ }, { timeout: 20000 })
    await act(async () => { fireEvent.click(fill) })
    expect(await screen.findByText(/Nothing has been saved yet/, {}, { timeout: 20000 })).toBeTruthy()
    expect(mocks.save).not.toHaveBeenCalled()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Keep these values' })) })
    expect(mocks.save).toHaveBeenCalledWith('tc-1', { expected_values: { Vendor: 'Acme (typed)', Sponsor: 'NSF' } })
  }, 60000)
})
