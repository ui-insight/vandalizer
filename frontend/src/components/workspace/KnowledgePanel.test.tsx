import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react'
import { KnowledgePanel } from './KnowledgePanel'
import type { KnowledgeBaseDetail } from '../../types/knowledge'

const detail: { current: Partial<KnowledgeBaseDetail> } = { current: {} }
const tabCounts: { current: { mine: number | null; team: number | null; explore: number | null } } = {
  current: { mine: null, team: null, explore: null },
}
const getKnowledgeBase = vi.fn(async (_uuid: string) => detail.current as KnowledgeBaseDetail)

vi.mock('../../contexts/WorkspaceContext', () => ({
  useWorkspace: () => ({
    activateKB: vi.fn(),
    activeProjectUuid: null,
    activeProjectTitle: null,
    activeProjectRole: null,
  }),
}))

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    user: { id: '1', user_id: 'viewer', email: 'viewer@example.com', name: 'Viewer', is_admin: false, is_examiner: false, current_team: null },
    loading: false,
  }),
}))

vi.mock('../../hooks/useTeams', () => ({
  useTeams: () => ({ teams: [], currentTeam: null, loading: false }),
}))

vi.mock('../../contexts/ToastContext', () => ({
  useToast: () => ({ toast: vi.fn() }),
}))

vi.mock('../shared/useConfirm', () => ({
  useConfirm: () => vi.fn().mockResolvedValue(true),
}))

vi.mock('../../hooks/useKnowledgeBases', () => ({
  useKBTabCounts: () => tabCounts.current,
  useKnowledgeBases: () => ({
    knowledgeBases: [],
    loading: false,
    refresh: vi.fn(),
    create: vi.fn(),
    remove: vi.fn(),
    transferToTeam: vi.fn(),
  }),
  useScopedKnowledgeBases: () => ({
    knowledgeBases: [],
    total: 0,
    loading: false,
    refresh: vi.fn(),
    create: vi.fn(),
    remove: vi.fn(),
    transferToTeam: vi.fn(),
    adopt: vi.fn(),
    removeRef: vi.fn(),
  }),
}))

vi.mock('../../hooks/useProjectPins', () => ({
  useProjectPins: () => ({
    pins: [],
    loading: false,
    refresh: vi.fn(),
    idsByType: () => [],
    isPinned: () => false,
    pin: vi.fn(),
    unpin: vi.fn(),
  }),
}))

const refreshKBSource = vi.fn().mockResolvedValue({ ok: true, status: 'queued', source_uuid: 'src-1' })
const reprocessKBSource = vi.fn().mockResolvedValue({ ok: true, status: 'queued', mode: 'reindex', source_uuid: 'src-2' })
const cloneKnowledgeBase = vi.fn().mockResolvedValue({ uuid: 'kb-copy', title: 'Export Control Regulations (copy)' })
const renameKBSource = vi.fn()

vi.mock('../../api/knowledge', () => ({
  getKnowledgeBase: (uuid: string) => getKnowledgeBase(uuid),
  getKBQuality: vi.fn().mockResolvedValue({}),
  getKBSourceHealth: vi.fn().mockResolvedValue({}),
  refreshKBSource: (uuid: string, sourceUuid: string) => refreshKBSource(uuid, sourceUuid),
  reprocessKBSource: (uuid: string, sourceUuid: string) => reprocessKBSource(uuid, sourceUuid),
  cloneKnowledgeBase: (uuid: string) => cloneKnowledgeBase(uuid),
  renameKBSource: (...args: unknown[]) => renameKBSource(...args),
}))

vi.mock('../../api/organizations', () => ({
  listOrganizationsFlat: vi.fn().mockResolvedValue({ organizations: [] }),
}))

// The list view is irrelevant here; stub it down to a button that opens the
// detail pane for a fixed KB uuid.
vi.mock('../knowledge/KBGridView', () => ({
  KBGridView: ({ onSelect }: { onSelect: (uuid: string) => void }) => (
    <><button onClick={() => onSelect('kb-1')}>open-kb</button><button onClick={() => onSelect('kb-2')}>open-other-kb</button></>
  ),
}))

vi.mock('../knowledge/KBValidationPanel', () => ({ KBValidationPanel: ({ kbUuid, onRunCompleted }: { kbUuid: string; onRunCompleted: (uuid: string) => void }) => <button onClick={() => onRunCompleted(kbUuid)}>Complete validation fixture</button> }))
vi.mock('../knowledge/KBExploreTab', () => ({ KBExploreTab: () => null }))
vi.mock('../knowledge/KBSourceInspectorModal', () => ({ KBSourceInspectorModal: () => null }))
vi.mock('../knowledge/CreateKBModal', () => ({ CreateKBModal: () => null }))
vi.mock('../knowledge/DocumentPickerModal', () => ({ DocumentPickerModal: () => null }))
vi.mock('../knowledge/AddUrlsModal', () => ({ AddUrlsModal: () => null }))
vi.mock('./KnowledgeExplainer', () => ({ KnowledgeExplainer: () => null }))
vi.mock('./AutomationsPanel', () => ({ ExplainerPill: () => null }))
vi.mock('../library/ShareWithTeamDialog', () => ({ ShareWithTeamDialog: () => null }))
vi.mock('../shared/SharedKBDeleteDialog', () => ({ SharedKBDeleteDialog: () => null }))

function makeDetail(overrides: Partial<KnowledgeBaseDetail> = {}): Partial<KnowledgeBaseDetail> {
  return {
    uuid: 'kb-1',
    title: 'Export Control Regulations',
    description: 'Catalog KB',
    status: 'ready',
    shared_with_team: false,
    team_owned: false,
    verified: true,
    organization_ids: [],
    tags: [],
    team_id: null,
    total_sources: 3,
    sources_ready: 3,
    sources_failed: 0,
    total_chunks: 120,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    sources: [],
    ...overrides,
  }
}

async function openDetail() {
  render(<KnowledgePanel />)
  fireEvent.click(screen.getByText('open-kb'))
  // The panel is a large tree; jsdom's first render of it is slow, so allow
  // well past the 5s default.
  await waitFor(
    () => expect(screen.getByText('Add Documents')).toBeInTheDocument(),
    { timeout: 20000 },
  )
}

describe('KnowledgePanel add-source permissions', () => {
  beforeEach(() => {
    getKnowledgeBase.mockClear()
  })

  it('disables Add Documents and Add URLs when the user cannot manage the KB', async () => {
    detail.current = makeDetail({ can_manage: false })
    await openDetail()

    expect(screen.getByText('Add Documents').closest('button')).toBeDisabled()
    expect(screen.getByText('Add URLs').closest('button')).toBeDisabled()
    // Disabled buttons can't be hovered by keyboard/touch users, so the reason
    // is also stated visibly.
    expect(
      screen.getByText(/You don't have permission to manage this knowledge base/),
    ).toBeInTheDocument()
  }, 30000)

  it('enables them when the user can manage the KB', async () => {
    detail.current = makeDetail({ can_manage: true })
    await openDetail()

    expect(screen.getByText('Add Documents').closest('button')).not.toBeDisabled()
    expect(screen.getByText('Add URLs').closest('button')).not.toBeDisabled()
    expect(
      screen.queryByText(/You don't have permission to manage this knowledge base/),
    ).not.toBeInTheDocument()
  }, 30000)

  it('treats a missing can_manage (older API response) as manageable', async () => {
    detail.current = makeDetail()
    await openDetail()

    expect(screen.getByText('Add Documents').closest('button')).not.toBeDisabled()
    expect(screen.getByText('Add URLs').closest('button')).not.toBeDisabled()
  }, 30000)

  // Every other write action in this pane hits a manage-gated endpoint too, so
  // none of them may be offered to a viewer.
  it('hides the rename, description, share and per-source edit actions', async () => {
    detail.current = makeDetail({
      can_manage: false,
      sources: [{
        uuid: 'src-1',
        source_type: 'url',
        url: 'https://example.gov/rule',
        url_title: 'A Rule',
        status: 'ready',
        chunk_count: 4,
        created_at: '2026-01-01T00:00:00Z',
      }],
    })
    await openDetail()

    expect(screen.queryByLabelText('Edit title')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Edit description')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Rename source')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Refresh source')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Remove source')).not.toBeInTheDocument()
    expect(screen.getByText('Share with Team').closest('button')).toBeDisabled()
    // Read-only actions stay available.
    expect(screen.getByText('Chat with this KB').closest('button')).not.toBeDisabled()
    expect(screen.getByText('Export').closest('button')).not.toBeDisabled()
  }, 30000)

  it('offers those actions to a user who can manage the KB', async () => {
    detail.current = makeDetail({
      can_manage: true,
      sources: [{
        uuid: 'src-1',
        source_type: 'url',
        url: 'https://example.gov/rule',
        url_title: 'A Rule',
        status: 'ready',
        chunk_count: 4,
        created_at: '2026-01-01T00:00:00Z',
      }],
    })
    await openDetail()

    expect(screen.getByLabelText('Edit title')).toBeInTheDocument()
    expect(screen.getByLabelText('Edit description')).toBeInTheDocument()
    expect(screen.getByLabelText('Rename source')).toBeInTheDocument()
    expect(screen.getByLabelText('Refresh source')).toBeInTheDocument()
    expect(screen.getByLabelText('Remove source')).toBeInTheDocument()
    expect(screen.getByText('Share with Team').closest('button')).toBeDisabled()
    expect(screen.getByText('Share with Team').closest('button')).toHaveAttribute('title', 'Join or select a team before sharing.')
  }, 30000)

  // Support ticket: a URL source's snapshot was years stale and re-adding the
  // URL was a silent no-op. Refresh re-fetches the page in place.
  it('re-fetches a URL source from the Refresh button', async () => {
    detail.current = makeDetail({
      can_manage: true,
      sources: [{
        uuid: 'src-1',
        source_type: 'url',
        url: 'https://example.gov/rule',
        url_title: 'A Rule',
        status: 'ready',
        chunk_count: 4,
        created_at: '2026-01-01T00:00:00Z',
        processed_at: '2026-04-27T00:00:00Z',
      }],
    })
    await openDetail()

    fireEvent.click(screen.getByLabelText('Refresh source'))
    await waitFor(() => expect(refreshKBSource).toHaveBeenCalledWith('kb-1', 'src-1'))
  }, 30000)

  it('offers no Refresh on document sources', async () => {
    detail.current = makeDetail({
      can_manage: true,
      sources: [{
        uuid: 'src-2',
        source_type: 'document',
        document_uuid: 'doc-1',
        document_title: 'Uploaded policy.pdf',
        status: 'ready',
        chunk_count: 4,
        created_at: '2026-01-01T00:00:00Z',
      }],
    })
    await openDetail()

    expect(screen.queryByLabelText('Refresh source')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Remove source')).toBeInTheDocument()
  }, 30000)

  // Support ticket: rebuilding one source meant deleting and re-adding it.
  it('reprocesses a document source in place', async () => {
    reprocessKBSource.mockClear()
    detail.current = makeDetail({
      can_manage: true,
      sources: [{
        uuid: 'src-2',
        source_type: 'document',
        document_uuid: 'doc-1',
        document_title: 'Uploaded policy.pdf',
        status: 'ready',
        chunk_count: 4,
        created_at: '2026-01-01T00:00:00Z',
      }],
    })
    await openDetail()

    fireEvent.click(screen.getByLabelText('Reprocess source'))
    await waitFor(() => expect(reprocessKBSource).toHaveBeenCalledWith('kb-1', 'src-2'))
  }, 30000)

  it('offers Try again on a failed source, and nothing to a viewer', async () => {
    reprocessKBSource.mockClear()
    const failed = {
      uuid: 'src-2',
      source_type: 'document' as const,
      document_uuid: 'doc-1',
      document_title: 'Scanned award.pdf',
      status: 'error' as const,
      error_message: 'Document has no extractable text',
      chunk_count: 0,
      created_at: '2026-01-01T00:00:00Z',
    }
    detail.current = makeDetail({ can_manage: true, sources: [failed] })
    await openDetail()

    expect(screen.getByText('Document has no extractable text')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(reprocessKBSource).toHaveBeenCalledWith('kb-1', 'src-2'))
  }, 30000)

  it('hides Reprocess and Try again from a viewer', async () => {
    detail.current = makeDetail({
      can_manage: false,
      sources: [{
        uuid: 'src-2',
        source_type: 'document',
        document_uuid: 'doc-1',
        document_title: 'Scanned award.pdf',
        status: 'error',
        error_message: 'Document has no extractable text',
        chunk_count: 0,
        created_at: '2026-01-01T00:00:00Z',
      }],
    })
    await openDetail()

    expect(screen.queryByLabelText('Reprocess source')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
  }, 30000)
})

// Support ticket: deleting a document from Files left its KB source showing a
// bare UUID, with nothing to say the file was gone — while the KB kept
// answering from the chunks it had already indexed.
describe('KnowledgePanel source whose document was deleted', () => {
  beforeEach(() => {
    getKnowledgeBase.mockClear()
  })

  it('keeps the filename and marks it deleted', async () => {
    detail.current = makeDetail({
      can_manage: true,
      sources: [{
        uuid: 'src-3',
        source_type: 'document',
        document_uuid: '12423A16EF3F476BA92B57F5301C2EFF',
        document_title: 'Award Letter.pdf',
        document_exists: false,
        status: 'ready',
        chunk_count: 7,
        created_at: '2026-01-01T00:00:00Z',
      }],
    })
    await openDetail()

    expect(screen.getByText('Award Letter.pdf')).toBeInTheDocument()
    expect(screen.getByText(/source deleted/i)).toBeInTheDocument()
    expect(screen.queryByText('12423A16EF3F476BA92B57F5301C2EFF')).not.toBeInTheDocument()
  }, 30000)

  it('says nothing about deletion while the document is still there', async () => {
    detail.current = makeDetail({
      can_manage: true,
      sources: [{
        uuid: 'src-4',
        source_type: 'document',
        document_uuid: 'doc-9',
        document_title: 'Award Letter.pdf',
        document_exists: true,
        status: 'ready',
        chunk_count: 7,
        created_at: '2026-01-01T00:00:00Z',
      }],
    })
    await openDetail()

    expect(screen.getByText('Award Letter.pdf')).toBeInTheDocument()
    expect(screen.queryByText(/source deleted/i)).not.toBeInTheDocument()
  }, 30000)
})

// Support ticket: Clone was on the KB cards but nowhere on the page you land
// on after opening a KB — which is where someone decides they want a copy.
describe('KnowledgePanel clone on an open KB', () => {
  beforeEach(() => {
    getKnowledgeBase.mockClear()
    cloneKnowledgeBase.mockClear()
  })

  it('offers Clone and copies the open knowledge base', async () => {
    detail.current = makeDetail({ can_manage: true, total_sources: 2 })
    await openDetail()

    fireEvent.click(screen.getByRole('button', { name: /^Clone$/ }))
    await waitFor(() => expect(cloneKnowledgeBase).toHaveBeenCalledWith('kb-1'))
  }, 30000)

  it('disables Clone on a knowledge base with nothing to copy', async () => {
    detail.current = makeDetail({
      can_manage: true, total_sources: 0, sources_ready: 0, total_chunks: 0, status: 'empty',
    })
    await openDetail()

    const clone = screen.getByRole('button', { name: /^Clone$/ })
    expect(clone).toBeDisabled()
    fireEvent.click(clone)
    expect(cloneKnowledgeBase).not.toHaveBeenCalled()
  }, 30000)
})

// Support ticket: an empty KB disabled Chat and the whole validation family,
// but Export happily downloaded a file with no sources in it.
describe('KnowledgePanel export on an empty KB', () => {
  beforeEach(() => {
    getKnowledgeBase.mockClear()
  })

  it('disables Export until the KB has a source, and says why', async () => {
    detail.current = makeDetail({
      status: 'empty',
      total_sources: 0,
      sources_ready: 0,
      total_chunks: 0,
      sources: [],
    })
    await openDetail()

    const exportButton = screen.getByText('Export').closest('button')
    expect(exportButton).toBeDisabled()
    expect(exportButton).toHaveAttribute(
      'title',
      'Add at least one source to this knowledge base first',
    )
  }, 30000)

  it('enables Export once a source exists', async () => {
    detail.current = makeDetail({
      status: 'ready',
      total_sources: 1,
      sources: [{
        uuid: 'src-1',
        source_type: 'url',
        url: 'https://example.gov/rule',
        url_title: 'A Rule',
        status: 'ready',
        chunk_count: 4,
        created_at: '2026-01-01T00:00:00Z',
      }],
    })
    await openDetail()

    expect(screen.getByText('Export').closest('button')).not.toBeDisabled()
  }, 30000)

  // Support ticket: evaluators needed refresh/ingestion provenance per source
  // to verify currency without comparing every source to its original.
  it('shows what is served when the last refresh failed, and the content hash', async () => {
    detail.current = makeDetail({
      can_manage: true,
      sources: [{
        uuid: 'src-1',
        source_type: 'url',
        url: 'https://example.gov/rule',
        url_title: 'A Rule',
        status: 'ready',
        chunk_count: 4,
        created_at: '2026-01-01T00:00:00Z',
        processed_at: '2026-06-24T09:00:00Z',
        error_message: 'Refresh failed — previous content kept: HTTP 503',
        currency: {
          status: 'retained_previous',
          last_refresh_attempted_at: '2026-08-27T15:30:00Z',
          last_retrieved_at: '2026-06-24T09:00:00Z',
          last_ingested_at: '2026-06-24T09:00:00Z',
          content_retrieved_at: '2026-06-24T09:00:00Z',
          content_hash: 'abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789',
          content_hash_algorithm: 'sha256',
          content_hash_recorded: true,
          last_refresh_outcome: 'retrieval_failed',
          last_refresh_error: 'HTTP 503',
        },
      }],
    })
    await openDetail()

    const line = screen.getByTestId('source-currency')
    expect(line.textContent).toContain('4 chunks')
    expect(line.textContent).toContain('Refresh failed')
    expect(line.textContent).toContain('serving text from')
    expect(line.textContent).toContain('abcdef012345')
  }, 30000)

  // Support ticket: a PAPPG whose converted text held the Introduction,
  // Chapter II and Chapter XII and none of I, III, IV or V sat in the KB
  // behind a green check. The pipeline had recorded the partial conversion
  // on the document; the KB row never said so.
  it('marks a source whose document was only partly converted as incomplete, not ready', async () => {
    detail.current = makeDetail({
      can_manage: true,
      sources: [{
        uuid: 'src-1',
        source_type: 'document',
        document_uuid: 'doc-1',
        document_title: 'nsf24_1.pdf',
        document_exists: true,
        status: 'ready',
        chunk_count: 120,
        created_at: '2026-01-01T00:00:00Z',
        ingestion_warnings: ['partial_ocr'],
        ingestion_warning_text: 'only part of this document could be converted',
      }],
    })
    await openDetail()

    expect(screen.getByLabelText('Source document was only partly converted')).toBeInTheDocument()
    // The visible line carries the pipeline's own clause, not only a hover.
    expect(screen.getByText(/Only part of this document is indexed — only part of this document could be converted/)).toBeInTheDocument()
  }, 30000)
})


describe('KnowledgePanel validation summary', () => {
  it('refreshes the persisted summary after a run and stays on Validation', async () => {
    detail.current = makeDetail({ can_manage: true })
    await openDetail()
    fireEvent.click(screen.getByRole('tab', { name: 'Validation' }))
    expect(screen.getByText('Not evaluated')).toBeVisible()
    detail.current = makeDetail({ can_manage: true, last_validation_score: 0.9, last_validation_baseline_score: 0.4, last_validation_lift: 0.5 })
    fireEvent.click(screen.getByRole('button', { name: 'Complete validation fixture' }))
    await waitFor(() => expect(screen.getByText('Improved on tested questions')).toBeVisible())
    fireEvent.click(screen.getByText('View evaluation'))
    expect(screen.getByText('Difference: +50 pts on tested questions')).toBeVisible()
    expect(screen.getByRole('tab', { name: 'Validation' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByText('Not evaluated')).not.toBeInTheDocument()
  }, 30000)
})

describe('source action recovery and navigation', () => {
  const source = { uuid: 'src-1', source_type: 'url' as const, url: 'https://example.org/policy', url_title: 'Policy source', status: 'ready' as const, chunk_count: 4, created_at: '2026-01-01T00:00:00Z' }
  it('disables duplicate source submissions and ignores a late completion after changing KB', async () => {
    let finish!: (value: Awaited<ReturnType<typeof refreshKBSource>>) => void
    refreshKBSource.mockClear()
    refreshKBSource.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    detail.current = makeDetail({ can_manage: true, sources: [source] })
    await openDetail()
    const button = screen.getByLabelText('Refresh source')
    fireEvent.click(button)
    fireEvent.click(button)
    expect(button).toBeDisabled()
    expect(refreshKBSource).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByLabelText('Back to knowledge bases'))
    detail.current = makeDetail({ uuid: 'kb-2', title: 'Other knowledge base', can_manage: true })
    fireEvent.click(screen.getByText('open-other-kb'))
    await screen.findByText('Other knowledge base')
    const reads = getKnowledgeBase.mock.calls.length
    await act(async () => finish({ ok: true, status: 'queued', source_uuid: 'src-1' }))
    expect(getKnowledgeBase.mock.calls.length).toBe(reads)
    expect(screen.getByText('Other knowledge base')).toBeInTheDocument()
    expect(screen.queryByText('Policy source')).not.toBeInTheDocument()
  })

  it('retains a failed rename draft and saves the exact source on retry', async () => {
    renameKBSource.mockRejectedValueOnce(new Error('Temporary failure')).mockResolvedValueOnce({ custom_name: 'Reviewed policy' })
    detail.current = makeDetail({ can_manage: true, sources: [source] })
    await openDetail()
    fireEvent.click(screen.getByLabelText('Rename source'))
    fireEvent.change(screen.getByLabelText('Source name'), { target: { value: 'Reviewed policy' } })
    fireEvent.click(screen.getByLabelText('Save name'))
    expect(await screen.findByRole('alert')).toHaveTextContent('Your draft is preserved')
    expect(screen.getByLabelText('Source name')).toHaveValue('Reviewed policy')
    fireEvent.click(screen.getByLabelText('Save name'))
    await waitFor(() => expect(screen.queryByLabelText('Source name')).not.toBeInTheDocument())
    expect(renameKBSource).toHaveBeenLastCalledWith('kb-1', 'src-1', 'Reviewed policy')
    expect(screen.getByRole('button', { name: 'Inspect source: Reviewed policy' })).toBeInTheDocument()
  })

  it('keeps a refresh failure visible beside the source and permits retry', async () => {
    refreshKBSource.mockRejectedValueOnce(new Error('Temporary failure'))
    detail.current = makeDetail({ can_manage: true, sources: [source] })
    await openDetail()
    fireEvent.click(screen.getByLabelText('Refresh source'))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not refresh “Policy source”')
    expect(screen.getByLabelText('Refresh source')).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Inspect source: Policy source' })).toBeInTheDocument()
  })
})

describe('KnowledgePanel tab counts', () => {
  it('shows how many knowledge bases each tab holds', () => {
    tabCounts.current = { mine: 12, team: 3, explore: 40 }
    render(<KnowledgePanel />)
    expect(screen.getByRole('tab', { name: 'Mine 12' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Team 3' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Sample library 40' })).toBeInTheDocument()
  })

  it('leaves a count off while it is loading', () => {
    tabCounts.current = { mine: 0, team: null, explore: null }
    render(<KnowledgePanel />)
    expect(screen.getByRole('tab', { name: 'Mine 0' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Team' })).toBeInTheDocument()
  })
})
