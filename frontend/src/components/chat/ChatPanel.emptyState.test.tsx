import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ChatPanel } from './ChatPanel'
import type { OnboardingStatus } from '../../api/config'
import type { IdeaSource } from './ideaPool'
import type { DocumentReadiness } from '../../utils/documentReadiness'
import type { SearchResult } from '../../api/documents'

const mocks = vi.hoisted(() => ({
  send: vi.fn(),
  status: null as OnboardingStatus | null,
  isFirstSession: false,
  searchItems: [] as SearchResult[],
  pollStatus: vi.fn(),
  uploads: { uploading: false },
  chat: {
    error: null as string | null,
    isSelectingSkill: false,
    projectSkillBlocked: false,
  },
  workspace: {
    workspaceMode: 'chat',
    bumpActivitySignal: vi.fn(),
    focusChat: vi.fn(),
    triggerNewChat: vi.fn(),
    setWorkspaceMode: vi.fn(),
    setActiveRightTab: vi.fn(),
    selectedDocUuids: [] as string[],
    selectedDocNames: {} as Record<string, string>,
    selectedFolderUuids: [] as string[],
    selectedFolderNames: {} as Record<string, string>,
    selectedDocsProcessing: [] as { uuid: string; title: string; status: string }[],
    activeKBs: [] as { uuid: string; title: string }[],
    activeKBUuid: null as string | null,
    activeKBTitle: null as string | null,
    activeProjectUuid: null as string | null,
    activeProjectTitle: null as string | null,
    activeProjectRole: null as string | null,
    documentReadiness: {} as Record<string, DocumentReadiness>,
    updateDocumentReadiness: vi.fn(),
    setSelectedDocUuids: vi.fn(),
    setSelectedDocNames: vi.fn(),
    setSelectedFolderUuids: vi.fn(),
    setSelectedFolderNames: vi.fn(),
    setCurrentConversationUuid: vi.fn(),
    activateKB: vi.fn(),
    attachKBs: vi.fn(),
    replaceKBs: vi.fn(),
    detachKB: vi.fn(),
    exitProject: vi.fn(),
    reapplyRestoredAttachments: vi.fn(),
  },
}))

vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => mocks.workspace }))
vi.mock('../../contexts/BrandingContext', () => ({ useBranding: () => ({ appName: 'Vandalizer', orgName: 'University of Idaho' }) }))
vi.mock('../../contexts/CertificationPanelContext', () => ({ useCertificationPanelOptional: () => null }))
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast: vi.fn() }) }))
vi.mock('../../hooks/useCoreSkills', () => ({ useCoreSkills: () => ({ page: null, error: '' }) }))
vi.mock('../../hooks/useProjects', () => ({ useProject: () => ({ project: null }) }))
vi.mock('../../hooks/useOnboarding', () => ({ useOnboarding: () => ({ pills: [], isFirstSession: mocks.isFirstSession, loading: false, status: mocks.status }) }))
vi.mock('../../hooks/useUploadPolicy', () => ({ useUploadPolicy: () => ({ maxFileSizeMB: 50, allowedExtensions: ['.pdf', '.md'] }) }))
vi.mock('../../hooks/useChatModelPreference', () => ({
  useChatModelPreference: () => ({ selectedModel: 'kimi', models: [], setModels: vi.fn(), setSelectedModel: vi.fn(), saving: false, error: null, retry: vi.fn() }),
}))
vi.mock('../../hooks/useChatUploads', () => ({
  useChatUploads: () => ({ uploads: [], uploading: mocks.uploads.uploading, add: vi.fn(), cancel: vi.fn(), retry: vi.fn(), dismiss: vi.fn() }),
}))
vi.mock('../../hooks/useChat', () => ({
  useChat: () => ({
    activity: null, streamingContent: '', toolResults: [], messages: [], activityId: null, segments: [],
    thinkingContent: '', activeToolCalls: [], queuedMessages: [], awaitingPageApproval: false,
    error: mocks.chat.error,
    planTasks: [], pendingApprovals: [], contextNotices: [], activeSkill: null,
    isSelectingSkill: mocks.chat.isSelectingSkill,
    projectSkillBlocked: mocks.chat.projectSkillBlocked,
    conversationUuid: null, isStreaming: false, loadHistory: vi.fn(),
    contextTokens: 0, initializeProjectSkill: vi.fn(), send: mocks.send, selectSkill: vi.fn(),
    resumeQueuedMessages: vi.fn(),
  }),
}))
vi.mock('../../api/config', () => ({
  getUserConfig: async () => ({}),
  getModels: async () => [],
  markFirstSessionComplete: async () => {},
}))
vi.mock('../../api/documents', () => ({
  searchDocuments: async () => ({ items: mocks.searchItems, total: mocks.searchItems.length }),
  pollStatus: (...args: unknown[]) => mocks.pollStatus(...args),
}))
vi.mock('../../api/knowledge', () => ({ getKnowledgeBase: async () => ({ sources_ready: 1, total_sources: 1 }) }))
vi.mock('../../lib/shareLink', async importOriginal => ({ ...await importOriginal<typeof import('../../lib/shareLink')>(), useShareLink: () => vi.fn() }))
vi.mock('../assistant/BrowserDiscovery', () => ({
  BrowserDiscovery: () => <div data-testid="browser-discovery">Read from your websites</div>,
}))
vi.mock('./RAInbox', () => ({
  RAInbox: ({ projectUuid }: { projectUuid?: string | null }) => (
    <div data-testid="ra-inbox">{projectUuid ? `Inbox for ${projectUuid}` : 'Nothing due or missing in your project.'}</div>
  ),
}))
vi.mock('../projects/ProjectSuggestedActions', () => ({
  ProjectSuggestedActions: () => <button type="button">Project suggested action</button>,
}))
vi.mock('./HomeExperience', () => ({
  FirstSessionHome: () => <div data-testid="first-session-home">First session</div>,
  ReturningHome: ({ onPrepareTask }: { onPrepareTask?: (prompt: string, source?: IdeaSource) => void }) => (
    <div>
      <button type="button" onClick={() => onPrepareTask?.('Compare the two files I attach.', 'pair')}>Stage pair idea</button>
      <button type="button" onClick={() => onPrepareTask?.('Summarize the file I attach.', 'file')}>Stage file idea</button>
      <button type="button" onClick={() => onPrepareTask?.('Find gaps in this knowledge base.', 'knowledge')}>Stage kb idea</button>
      <button type="button" onClick={() => onPrepareTask?.('Read this page: https://nsf.gov.', undefined)}>Stage blank-filled idea</button>
    </div>
  ),
}))

function readiness(uuid: string, state?: 'failed' | 'stopped'): DocumentReadiness {
  return { uuid, title: `${uuid}.pdf`, message: state ? 'Unavailable' : null, state }
}

function renderPanel(props: Partial<Parameters<typeof ChatPanel>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <ChatPanel {...props} />
    </QueryClientProvider>,
  )
  return {
    ...view,
    rerenderPanel: (nextProps: Partial<Parameters<typeof ChatPanel>[0]> = props) =>
      view.rerender(
        <QueryClientProvider client={client}>
          <ChatPanel {...nextProps} />
        </QueryClientProvider>,
      ),
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  mocks.isFirstSession = false
  mocks.searchItems = []
  mocks.pollStatus.mockReset().mockResolvedValue({
    status: 'readying',
    status_messages: [],
    complete: false,
    raw_text: '',
    validation_feedback: null,
    valid: true,
    path: null,
    error_message: null,
    processing: true,
    title: 'indexing.pdf',
  })
  mocks.uploads.uploading = false
  mocks.chat.error = null
  mocks.chat.isSelectingSkill = false
  mocks.chat.projectSkillBlocked = false
  mocks.status = {
    is_first_session: false,
    has_documents: true,
    has_chatted_with_docs: false,
    has_extraction_sets: true,
    has_workflows: true,
    has_run_workflow: false,
    is_certified: false,
    maturity_stage: 'explorer',
    top_extraction_set_name: 'test',
    top_workflow_name: 'This is a workflow (Copy)',
    suggestion_pills: [],
    recent_activity: [],
  } as unknown as OnboardingStatus
  mocks.workspace.workspaceMode = 'chat'
  mocks.workspace.selectedDocUuids = []
  mocks.workspace.selectedDocNames = {}
  mocks.workspace.selectedFolderUuids = []
  mocks.workspace.selectedFolderNames = {}
  mocks.workspace.selectedDocsProcessing = []
  mocks.workspace.activeKBs = []
  mocks.workspace.activeKBUuid = null
  mocks.workspace.activeKBTitle = null
  mocks.workspace.activeProjectUuid = null
  mocks.workspace.activeProjectTitle = null
  mocks.workspace.documentReadiness = {}
  mocks.workspace.setSelectedDocUuids.mockImplementation((updater: string[] | ((prev: string[]) => string[])) => {
    mocks.workspace.selectedDocUuids = typeof updater === 'function' ? updater(mocks.workspace.selectedDocUuids) : updater
  })
  mocks.workspace.setSelectedDocNames.mockImplementation((updater: Record<string, string> | ((prev: Record<string, string>) => Record<string, string>)) => {
    mocks.workspace.selectedDocNames = typeof updater === 'function' ? updater(mocks.workspace.selectedDocNames) : updater
  })
  mocks.workspace.updateDocumentReadiness.mockImplementation((docs: DocumentReadiness[]) => {
    mocks.workspace.documentReadiness = {
      ...mocks.workspace.documentReadiness,
      ...Object.fromEntries(docs.map(doc => [doc.uuid, doc])),
    }
  })
})

describe('ChatPanel contextual empty state', () => {
  it('shows a clean Ready to send state without RAInbox, competing pills, or Getting started when a staged draft has a file', () => {
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': '10-outdated-nsf-memo.md' }

    renderPanel({
      initialDraft: 'Write a one-page briefing for the principal investigator on the award I attach.',
      initialDraftStaged: true,
    })

    expect(screen.getByText('Ready to send')).toBeInTheDocument()
    expect(screen.getByText(/Your document is ready\. Review or edit your draft below/)).toBeInTheDocument()
    expect(screen.queryByTestId('ra-inbox')).not.toBeInTheDocument()
    expect(screen.queryByText(/Summarize this in 5 bullet points/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Run extraction/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Run workflow/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Getting started/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Documents ready for analysis/i)).not.toBeInTheDocument()
  })

  it('tracks two-file pair transitions: Almost ready -> Ready to send -> Almost ready, selectionHint in My files, Edit as plain message, and Clear draft', () => {
    const onDraftChange = vi.fn()
    const { rerenderPanel } = renderPanel({ onDraftChange })

    fireEvent.click(screen.getByRole('button', { name: 'Stage pair idea' }))
    expect(screen.getByText('Almost ready')).toBeInTheDocument()
    expect(screen.getByText(/Select at least two files below/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Back to Home' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Stage pair idea' })).not.toBeInTheDocument()
    expect(onDraftChange).toHaveBeenLastCalledWith('Compare the two files I attach.', true, 'pair')

    fireEvent.click(screen.getByRole('button', { name: 'My files' }))
    expect(screen.getByText('Select at least 2 files to continue.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Close file picker' }))

    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'v1.pdf' }
    rerenderPanel({ onDraftChange })

    expect(screen.getByText('Almost ready')).toBeInTheDocument()
    expect(screen.getByText(/Add one more file below/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Clear draft' })).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()
    expect(screen.queryByTestId('ra-inbox')).not.toBeInTheDocument()

    mocks.workspace.selectedDocUuids = ['doc-1', 'doc-2']
    mocks.workspace.selectedDocNames = { 'doc-1': 'v1.pdf', 'doc-2': 'v2.pdf' }
    rerenderPanel({ onDraftChange })

    expect(screen.getByText('Ready to send')).toBeInTheDocument()
    expect(screen.getByText(/Your documents are ready/)).toBeInTheDocument()

    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'v1.pdf' }
    rerenderPanel({ onDraftChange })
    expect(screen.getByText('Almost ready')).toBeInTheDocument()
    expect(screen.getByText(/Add one more file below/)).toBeInTheDocument()

    // Opting out with "Edit as plain message" clears the source gate and notifies parent once with source=undefined.
    fireEvent.click(screen.getByRole('button', { name: 'Edit as plain message' }))
    expect(screen.getByText('Ready to send')).toBeInTheDocument()
    expect(onDraftChange).toHaveBeenLastCalledWith('Compare the two files I attach.', true, undefined)

    // Clearing via Clear draft emits a single empty onDraftChange and returns cleanly.
    onDraftChange.mockClear()
    fireEvent.click(screen.getByRole('button', { name: 'Clear draft' }))
    expect(screen.getByText('Document ready for analysis')).toBeInTheDocument()
    expect(onDraftChange).toHaveBeenCalledExactlyOnceWith('', false, undefined)
  })

  it('restores persisted source requirements on remount so reload never unlocks Send prematurely', () => {
    // 0 files attached on a restored 'pair' draft -> stays Almost ready with Send disabled.
    const first = renderPanel({
      initialDraft: 'Compare the two documents I attach.',
      initialDraftStaged: true,
      initialDraftSource: 'pair',
    })
    expect(screen.getByText('Almost ready')).toBeInTheDocument()
    expect(screen.getByText(/Select at least two files below/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
    first.unmount()

    // 1 of 2 files attached on a restored 'pair' draft -> stays Almost ready ("Add one more file").
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'v1.pdf' }
    const second = renderPanel({
      initialDraft: 'Compare the two documents I attach.',
      initialDraftStaged: true,
      initialDraftSource: 'pair',
    })
    expect(screen.getByText('Almost ready')).toBeInTheDocument()
    expect(screen.getByText(/Add one more file below/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
    second.unmount()

    // 0 KBs attached on a restored 'knowledge' draft -> stays Almost ready.
    mocks.workspace.selectedDocUuids = []
    mocks.workspace.selectedDocNames = {}
    renderPanel({
      initialDraft: 'Assess the attached knowledge base.',
      initialDraftStaged: true,
      initialDraftSource: 'knowledge',
    })
    expect(screen.getByText('Almost ready')).toBeInTheDocument()
    expect(screen.getByText(/Choose a knowledge base below/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
  })

  it('preserves failed and processing readiness when attaching subfolder files via From my files', async () => {
    mocks.searchItems = [
      { uuid: 'broken-sub', title: 'broken-scan.pdf', extension: '.pdf', snippet: '', num_pages: 1, created_at: null, updated_at: null, processing: false, valid: true, task_status: 'error', extraction_stopped: false, folder: 'sub-1', token_count: 0 },
      { uuid: 'indexing-sub', title: 'indexing.pdf', extension: '.pdf', snippet: '', num_pages: 2, created_at: null, updated_at: null, processing: false, valid: true, task_status: 'readying', folder: 'sub-1', token_count: 100 },
    ]
    const { rerenderPanel } = renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Stage file idea' }))
    fireEvent.click(screen.getByRole('button', { name: 'My files' }))

    // Attach the broken file from a subfolder without pre-seeding mocks.workspace.documentReadiness.
    fireEvent.click(await screen.findByRole('checkbox', { name: /broken-scan\.pdf No text/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Attach 1 file' }))
    rerenderPanel()

    expect(mocks.workspace.updateDocumentReadiness).toHaveBeenCalledWith([
      expect.objectContaining({ uuid: 'broken-sub', state: 'failed' }),
    ])
    expect(screen.getByRole('alert')).toHaveTextContent('Document needs attention')
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()
    // Clear draft stays available even when the attached file failed.
    expect(screen.getByRole('button', { name: 'Clear draft' })).toBeInTheDocument()

    // Reset and attach an indexing ('readying') file -> banner shows Almost Ready… without planting a sticky
    // "Indexing…" InputReadinessNotice, and syncs final readiness cleanly when polling completes.
    let finishPoll!: (value: Record<string, unknown>) => void
    mocks.pollStatus.mockImplementationOnce(() => new Promise(resolve => { finishPoll = resolve }))
    mocks.workspace.selectedDocUuids = []
    mocks.workspace.selectedDocNames = {}
    mocks.workspace.documentReadiness = {}
    mocks.workspace.updateDocumentReadiness.mockClear()
    rerenderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'My files' }))
    fireEvent.click(await screen.findByRole('checkbox', { name: /indexing\.pdf Processing/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Attach 1 file' }))
    rerenderPanel()

    expect(screen.getByText('Almost Ready…')).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()
    expect(mocks.workspace.documentReadiness['indexing-sub']?.message).toBeNull()

    await act(async () => {
      finishPoll({
        status: 'complete',
        status_messages: [],
        complete: true,
        raw_text: 'Extracted proposal text',
        validation_feedback: null,
        valid: true,
        path: null,
        error_message: null,
        processing: false,
        title: 'indexing.pdf',
        extraction_low_quality: true,
      })
    })
    await waitFor(() => expect(mocks.workspace.documentReadiness['indexing-sub']?.message).toMatch(/Text may be incomplete/))
    rerenderPanel()
    expect(screen.getByText('Ready to send')).toBeInTheDocument()
  })

  it('shows tailored Almost ready hints for single-file and knowledge ideas and hides BrowserDiscovery while drafting on Home', () => {
    const view = renderPanel()
    expect(screen.getByTestId('browser-discovery')).toBeInTheDocument()

    fireEvent.change(screen.getByRole('textbox', { name: 'Message input' }), { target: { value: 'Quick question' } })
    expect(screen.queryByTestId('browser-discovery')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Stage file idea' })).toBeInTheDocument()

    fireEvent.change(screen.getByRole('textbox', { name: 'Message input' }), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Stage file idea' }))
    expect(screen.getByText(/Add a document below/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'My files' }))
    expect(screen.getByText('Select a file to continue.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Close file picker' }))
    fireEvent.click(screen.getByRole('button', { name: 'Back to Home' }))

    fireEvent.click(screen.getByRole('button', { name: 'Stage kb idea' }))
    expect(screen.getByText(/Choose a knowledge base below/)).toBeInTheDocument()
    view.unmount()
  })

  it('keeps staged drafts mutually exclusive with FirstSessionHome and supporting workspace modes', () => {
    mocks.isFirstSession = true
    const first = renderPanel({
      pendingMessage: { message: 'Update this page: /pages/1.', draftOnly: true },
    })
    expect(screen.getByText('Ready to send')).toBeInTheDocument()
    expect(screen.queryByTestId('first-session-home')).not.toBeInTheDocument()
    first.unmount()

    mocks.isFirstSession = false
    const { rerenderPanel } = renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Stage pair idea' }))
    mocks.workspace.workspaceMode = 'files'
    rerenderPanel()
    expect(screen.getByText('Almost ready')).toBeInTheDocument()
    expect(screen.queryByText('Ask about your work')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Clear draft' })).toBeInTheDocument()
  })

  it('transitions staged no-source ideas into Ready to send with Back to Home recovery, while restored freehand drafts stay on Home', () => {
    const restored = renderPanel({ initialDraft: 'Half-written question from before switching tabs' })
    expect(screen.getByRole('button', { name: 'Stage blank-filled idea' })).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()
    restored.unmount()

    const onDraftChange = vi.fn()
    renderPanel({ onDraftChange })
    fireEvent.click(screen.getByRole('button', { name: 'Stage blank-filled idea' }))
    expect(screen.getByText('Ready to send')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Back to Home' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Stage blank-filled idea' })).not.toBeInTheDocument()
    expect(onDraftChange).toHaveBeenLastCalledWith('Read this page: https://nsf.gov.', true, undefined)

    onDraftChange.mockClear()
    fireEvent.click(screen.getByRole('button', { name: 'Back to Home' }))
    expect(screen.getByRole('button', { name: 'Stage blank-filled idea' })).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Message input' })).toHaveValue('')
    expect(onDraftChange).toHaveBeenCalledExactlyOnceWith('', false, undefined)
  })

  it('omits RAInbox, ConceptStrip, and Getting started on single-document empty chats and uses singular quoted tool labels', () => {
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': '10-outdated-nsf-memo.md' }

    renderPanel()

    expect(screen.getByText('Document ready for analysis')).toBeInTheDocument()
    expect(screen.queryByTestId('ra-inbox')).not.toBeInTheDocument()
    expect(screen.queryByText(/Getting started/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/New here\? Tap a term/i)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Summarize this in 5 bullet points' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Run extraction “test” on this document' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Run workflow “This is a workflow (Copy)” on this document' })).toBeInTheDocument()
  })

  it('keeps RAInbox visible while typing or restoring a freehand draft in an open project, surfaces partial file failures, and hides RAInbox when staged', () => {
    mocks.workspace.activeProjectUuid = 'proj-1'
    mocks.workspace.activeProjectTitle = 'Test Project'

    const { rerenderPanel } = renderPanel({ initialDraft: 'Draft question about deadline' })
    expect(screen.getByText('Ask about this project')).toBeInTheDocument()
    expect(screen.getByTestId('ra-inbox')).toHaveTextContent('Inbox for proj-1')
    expect(screen.getByRole('button', { name: 'Project suggested action' })).toBeInTheDocument()

    // Partial failed file attached inside an open project warns cleanly.
    mocks.workspace.selectedDocUuids = ['broken-1']
    mocks.workspace.selectedDocNames = { 'broken-1': 'scan.pdf' }
    mocks.workspace.documentReadiness = { 'broken-1': readiness('broken-1', 'failed') }
    rerenderPanel({ initialDraft: 'Draft question about deadline' })
    expect(screen.getByText(/1 attached file has no readable text/)).toBeInTheDocument()

    mocks.workspace.selectedDocUuids = []
    mocks.workspace.selectedDocNames = {}
    mocks.workspace.documentReadiness = {}
    rerenderPanel({
      pendingMessage: { message: 'Read the award in my project and propose obligations.', draftOnly: true },
    })
    expect(screen.getByText('Ready to send')).toBeInTheDocument()
    expect(screen.getByText(/Your draft is ready for Test Project/)).toBeInTheDocument()
    expect(screen.queryByTestId('ra-inbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Project suggested action' })).not.toBeInTheDocument()
  })

  it('distinguishes failed, stopped, mixed, and partial extraction failures without falsely claiming Ready to send', () => {
    mocks.workspace.selectedDocUuids = ['broken-1']
    mocks.workspace.selectedDocNames = { 'broken-1': 'scan.pdf' }
    mocks.workspace.documentReadiness = { 'broken-1': readiness('broken-1', 'failed') }
    const { rerenderPanel } = renderPanel({ initialDraft: 'Brief the PI on this award.', initialDraftStaged: true })
    expect(screen.getByRole('alert')).toHaveTextContent('Document needs attention')
    expect(screen.getByText(/Text extraction failed for the attached file\./)).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()

    mocks.workspace.documentReadiness = { 'broken-1': readiness('broken-1', 'stopped') }
    rerenderPanel({ initialDraft: 'Brief the PI on this award.', initialDraftStaged: true })
    expect(screen.getByText(/Text extraction was stopped for the attached file\./)).toBeInTheDocument()

    mocks.workspace.selectedDocUuids = ['broken-1', 'broken-2']
    mocks.workspace.selectedDocNames = { 'broken-1': 'scan1.pdf', 'broken-2': 'scan2.pdf' }
    mocks.workspace.documentReadiness = {
      'broken-1': readiness('broken-1', 'failed'),
      'broken-2': readiness('broken-2', 'stopped'),
    }
    rerenderPanel({ initialDraft: 'Compare these two awards.', initialDraftStaged: true })
    expect(screen.getByText('Documents need attention')).toBeInTheDocument()
    expect(screen.getByText(/Text extraction failed or was stopped for the attached files\./)).toBeInTheDocument()

    mocks.workspace.selectedDocUuids = ['good-1', 'broken-1']
    mocks.workspace.selectedDocNames = { 'good-1': 'v1.pdf', 'broken-1': 'v2-scan.pdf' }
    mocks.workspace.documentReadiness = {
      'good-1': readiness('good-1', undefined),
      'broken-1': readiness('broken-1', 'failed'),
    }
    rerenderPanel({ initialDraft: 'Compare these two awards.', initialDraftStaged: true })
    expect(screen.getByText('Review attached files before sending')).toBeInTheDocument()
    expect(screen.getByText(/1 attached file has no readable text/)).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()

    fireEvent.change(screen.getByRole('textbox', { name: 'Message input' }), { target: { value: '' } })
    expect(screen.getByText('Some attached files need attention')).toBeInTheDocument()
    expect(screen.queryByText('Documents ready for analysis')).not.toBeInTheDocument()
  })

  it('never claims Ready to send while uploading, selecting a Skill, or blocked on a project default Skill, and avoids duplicate alerts', () => {
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'award.pdf' }
    mocks.uploads.uploading = true

    const uploadingView = renderPanel({ initialDraft: 'Summarize this award.', initialDraftStaged: true })
    expect(screen.getByText('Uploading attachment…')).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()
    uploadingView.unmount()

    // While selecting a Skill without a staged draft, Show me what you can do is disabled along with other quick actions.
    mocks.uploads.uploading = false
    mocks.chat.isSelectingSkill = true
    mocks.status = { ...(mocks.status as OnboardingStatus), has_extraction_sets: false, has_workflows: false }
    const selectingView = renderPanel()
    expect(screen.getByText('Loading Skill…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Show me what you can do/ })).toBeDisabled()
    selectingView.unmount()

    // projectSkillBlocked + error renders accurate load-error copy without stacking two role="alert" banners on the card.
    mocks.chat.isSelectingSkill = false
    mocks.chat.projectSkillBlocked = true
    mocks.chat.error = 'Could not load the project default Skill.'
    renderPanel({ initialDraft: 'Summarize this award.', initialDraftStaged: true })
    expect(screen.getByText('Could not load default Skill')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Clear draft' })).toBeInTheDocument()
    expect(screen.getByText('Could not load default Skill').closest('[role="alert"]')).toBeNull()
    expect(screen.getByText('Could not load the project default Skill.')).toBeInTheDocument()
  })

  it('does not apply full-height vertical centering when a lower error banner is shown, and stays centered during processing', () => {
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'award.pdf' }
    mocks.chat.error = 'Could not load project Skill.'

    const { rerenderPanel } = renderPanel({ initialDraft: 'Summarize this award.', initialDraftStaged: true })
    const bannerCard = screen.getByText('Ready to send').closest('div[style*="max-width"]') as HTMLElement
    expect(bannerCard.style.minHeight).not.toBe('100%')
    expect(screen.getByText('Could not load project Skill.')).toBeInTheDocument()

    mocks.chat.error = null
    mocks.workspace.selectedDocsProcessing = [{ uuid: 'doc-1', title: 'award.pdf', status: 'processing' }]
    rerenderPanel({ initialDraft: 'Summarize this award.', initialDraftStaged: true })
    const conversation = screen.getByRole('region', { name: 'Conversation' })
    const processingWrapper = conversation.querySelector('div[style*="max-width"]') as HTMLElement
    expect(processingWrapper.style.minHeight).toBe('100%')
    expect(processingWrapper).not.toHaveTextContent('Ready to send')
  })

  it('uses grammatical singular/plural copy for untitled single KB, multiple KBs, folder-only, and mixed source kinds', () => {
    mocks.workspace.activeKBs = [{ uuid: 'kb-1', title: '' }]
    mocks.workspace.activeKBUuid = 'kb-1'
    mocks.workspace.activeKBTitle = ''

    const kbView = renderPanel({ initialDraft: 'Find the gaps in this knowledge base.', initialDraftStaged: true })
    expect(screen.getByText(/Your knowledge base is attached\./)).toBeInTheDocument()
    expect(screen.queryByText(/1 knowledge bases/)).not.toBeInTheDocument()

    mocks.workspace.activeKBs = [{ uuid: 'kb-1', title: 'Policies' }, { uuid: 'kb-2', title: 'Guides' }]
    mocks.workspace.activeKBTitle = 'Policies'
    kbView.rerenderPanel({ initialDraft: 'Find the gaps in these knowledge bases.', initialDraftStaged: true })
    expect(screen.getByText(/2 knowledge bases are attached\./)).toBeInTheDocument()
    kbView.unmount()

    // Unstaged folder-only empty state uses folder copy and placeholder.
    mocks.workspace.activeKBs = []
    mocks.workspace.activeKBUuid = null
    mocks.workspace.activeKBTitle = null
    mocks.workspace.selectedFolderUuids = ['folder-1']
    mocks.workspace.selectedFolderNames = { 'folder-1': 'Subawards' }
    const folderView = renderPanel()
    expect(screen.getByText('Folder ready for analysis')).toBeInTheDocument()
    expect(screen.getByPlaceholderText('Ask about this folder…')).toBeInTheDocument()
    folderView.unmount()

    // Mixed folder + doc staged -> "Your sources are ready."
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'award.pdf' }
    renderPanel({ initialDraft: 'Compare these sources.', initialDraftStaged: true })
    expect(screen.getByText(/Your sources are ready\./)).toBeInTheDocument()
  })
})
