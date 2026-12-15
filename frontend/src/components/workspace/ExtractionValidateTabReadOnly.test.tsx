import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/client'

// A teammate can read an extraction's test cases but only its creator or a
// team admin can change them.

const toast = vi.fn()
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast }) }))
vi.mock('../../contexts/WorkspaceContext', () => ({
  useWorkspace: () => ({ selectedDocUuids: ['doc-new'], viewDocument: vi.fn() }),
}))
vi.mock('../extractions/ExtractionAutovalidatePanel', () => ({ ExtractionAutovalidatePanel: () => null }))
vi.mock('../extractions/CrossFieldRulesSection', () => ({ CrossFieldRulesSection: () => null }))

const api = vi.hoisted(() => ({
  listTestCases: vi.fn(),
  updateTestCase: vi.fn(),
  deleteTestCase: vi.fn(),
  getExtractionQualityHistory: vi.fn(),
}))
vi.mock('../../api/extractions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api/extractions')>()),
  ...api,
}))

import { ValidateTab } from './ExtractionEditorPanel'

const testCase = {
  uuid: 'tc-1', search_set_uuid: 'ss-1', label: 'Award letter', source_type: 'document',
  document_uuid: 'doc-1', document_exists: true, source_text: null,
  expected_values: { 'Award amount': '$100' },
}

const props = {
  searchSetUuid: 'ss-1',
  items: [{ id: 'i1', searchphrase: 'Award amount', is_optional: false, enum_values: [] }],
  extractionConfig: {},
  onUpdateItem: vi.fn(),
}

async function openCase(canManage: boolean) {
  render(<ValidateTab {...props} canManage={canManage} />)
  // Saved test cases load collapsed: open the section, then the row.
  fireEvent.click(await screen.findByText('Test cases'))
  fireEvent.click(await screen.findByRole('button', { name: 'Expected values for Award letter' }))
}

beforeEach(() => {
  vi.clearAllMocks()
  api.listTestCases.mockResolvedValue([testCase])
  api.getExtractionQualityHistory.mockResolvedValue({ runs: [] })
})

describe('Validate tab test cases', () => {
  it("are read-only on a teammate's extraction", async () => {
    await openCase(false)
    expect(screen.getByLabelText('Expected value for Award amount')).toHaveAttribute('readonly')
    expect(screen.getByLabelText('Mark Award amount as optional')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Remove Award letter' })).toBeNull()
    expect(screen.queryByText('Fill from extraction')).toBeNull()
    expect(screen.queryByText('Add Documents')).toBeNull()
    expect(screen.queryByText(/selected document/)).toBeNull()
    expect(screen.getByRole('button', { name: /Run detailed validation/ })).toBeDisabled()
  }, 60000)

  it('stay editable for whoever can manage it', async () => {
    await openCase(true)
    expect(screen.getByLabelText('Expected value for Award amount')).not.toHaveAttribute('readonly')
    expect(screen.getByRole('button', { name: 'Remove Award letter' })).toBeTruthy()
    expect(screen.getByText('Fill from extraction')).toBeTruthy()
  })

  it('puts a removed row back and says why when the server refuses', async () => {
    api.deleteTestCase.mockRejectedValue(new ApiError(404, 'SearchSet not found'))
    await openCase(true)
    fireEvent.click(screen.getByRole('button', { name: 'Remove Award letter' }))
    await waitFor(() => expect(toast).toHaveBeenCalledWith(
      "Only this extraction's creator or a team admin can change its test cases.", 'error',
    ))
    // Reloaded from the server, so the row is still listed.
    await waitFor(() => expect(api.listTestCases).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('Award letter')).toBeTruthy()
  })

  it('reloads the stored value when an edit is refused', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      api.updateTestCase.mockRejectedValue(new ApiError(404, 'SearchSet not found'))
      await openCase(true)
      fireEvent.change(screen.getByLabelText('Expected value for Award amount'), { target: { value: '$999' } })
      await act(async () => { vi.advanceTimersByTime(1000) })
      await waitFor(() => expect(toast).toHaveBeenCalledWith(
        "Only this extraction's creator or a team admin can change its test cases.", 'error',
      ))
      await waitFor(() => expect(api.listTestCases).toHaveBeenCalledTimes(2))
    } finally {
      vi.useRealTimers()
    }
  })
})
