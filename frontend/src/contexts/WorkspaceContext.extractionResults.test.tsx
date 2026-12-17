import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { WorkspaceProvider, useWorkspace } from './WorkspaceContext'

// A run reopened from History hands its stored values and caveats to the
// extraction editor through openExtraction / consumeExtractionResults (#1280).

const mocks = vi.hoisted(() => ({ search: {} as Record<string, string> }))
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => vi.fn(), useSearch: () => mocks.search }))
vi.mock('../hooks/useTeams', () => ({ useTeams: () => ({ currentTeam: { uuid: 'team-1' }, loading: false }) }))
vi.mock('./ToastContext', () => ({ useToast: () => ({ toast: vi.fn() }) }))
vi.mock('../api/documents', () => ({ resolveTitles: vi.fn().mockResolvedValue({ documents: [], folders: [] }) }))
vi.mock('../api/knowledge', () => ({ getKnowledgeBase: vi.fn() }))
vi.mock('../api/projects', () => ({ getProject: vi.fn() }))

const readInParts = { document_uuid: 'd1', title: 'budget.xlsx', codes: ['spreadsheet_read_in_parts'], text: 'read in 4 parts', conflict_fields: ['Vendor'] }

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
})

it('hands over the caveats of a reopened run that stored no values', () => {
  const { result } = renderHook(() => useWorkspace(), { wrapper: WorkspaceProvider })
  act(() => result.current.openExtraction('ss-1', undefined, undefined, undefined, [readInParts]))
  expect(result.current.consumeExtractionResults()).toEqual({
    values: {}, sources: undefined, crossFieldSets: undefined, documentWarnings: [readInParts],
  })
})

it('hands over values with their caveats, once', () => {
  const { result } = renderHook(() => useWorkspace(), { wrapper: WorkspaceProvider })
  act(() => result.current.openExtraction('ss-1', { Sponsor: 'NSF' }, undefined, undefined, [readInParts]))
  expect(result.current.consumeExtractionResults()?.documentWarnings).toEqual([readInParts])
  expect(result.current.consumeExtractionResults()).toBeNull()
})

it('has nothing to hand over for a plain open', () => {
  const { result } = renderHook(() => useWorkspace(), { wrapper: WorkspaceProvider })
  act(() => result.current.openExtraction('ss-1'))
  expect(result.current.consumeExtractionResults()).toBeNull()
})
