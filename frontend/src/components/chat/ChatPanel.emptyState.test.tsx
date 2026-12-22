import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ChatPanel } from './ChatPanel'
import type { OnboardingStatus } from '../../api/config'
import type { IdeaSource } from './ideaPool'

const mocks = vi.hoisted(() => ({
  send: vi.fn(),
  status: null as OnboardingStatus | null,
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
    documentReadiness: {} as Record<string, { state: string }>,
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
vi.mock('../../hooks/useOnboarding', () => ({ useOnboarding: () => ({ pills: [], isFirstSession: false, loading: false, status: mocks.status }) }))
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
vi.mock('../../api/knowledge', () => ({ getKnowledgeBase: async () => ({ sources_ready: 1, total_sources: 1 }) }))
vi.mock('../../lib/shareLink', async importOriginal => ({ ...await importOriginal<typeof import('../../lib/shareLink')>(), useShareLink: () => vi.fn() }))
vi.mock('./RAInbox', () => ({
  RAInbox: ({ projectUuid }: { projectUuid?: string | null }) => (
    <div data-testid="ra-inbox">{projectUuid ? `Inbox for ${projectUuid}` : 'Nothing due or missing in your project.'}</div>
  ),
}))
vi.mock('../projects/ProjectSuggestedActions', () => ({
  ProjectSuggestedActions: () => <button type="button">Project suggested action</button>,
}))
vi.mock('./HomeExperience', () => ({
  FirstSessionHome: () => <div>First session</div>,
  ReturningHome: ({ onPrepareTask }: { onPrepareTask?: (prompt: string, source?: IdeaSource) => void }) => (
    <div>
      <button type="button" onClick={() => onPrepareTask?.('Compare the two files I attach.', 'pair')}>Stage pair idea</button>
    </div>
  ),
}))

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
})

describe('ChatPanel contextual empty state', () => {
  it('shows a clean Ready to send state without RAInbox, competing pills, or Getting started when a draft is staged with a file', () => {
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': '10-outdated-nsf-memo.md' }

    renderPanel({
      initialDraft: 'Write a one-page briefing for the principal investigator on the award I attach.',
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

  it('tracks two-file pair transitions: Almost ready -> Ready to send -> Almost ready, Edit as plain message, and clearing draft', () => {
    const { rerenderPanel } = renderPanel()

    // Click a two-file idea from Home, then attach 1 of 2 files.
    fireEvent.click(screen.getByRole('button', { name: 'Stage pair idea' }))
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'v1.pdf' }
    rerenderPanel()

    expect(screen.getByText('Almost ready')).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()
    expect(screen.queryByTestId('ra-inbox')).not.toBeInTheDocument()
    expect(screen.queryByText(/Summarize this in 5 bullet points/i)).not.toBeInTheDocument()

    // Attach the 2nd file -> flips cleanly to Ready to send.
    mocks.workspace.selectedDocUuids = ['doc-1', 'doc-2']
    mocks.workspace.selectedDocNames = { 'doc-1': 'v1.pdf', 'doc-2': 'v2.pdf' }
    rerenderPanel()

    expect(screen.getByText('Ready to send')).toBeInTheDocument()
    expect(screen.getByText(/Your documents are ready/)).toBeInTheDocument()

    // Removing the 2nd file flips cleanly back to Almost ready.
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'v1.pdf' }
    rerenderPanel()
    expect(screen.getByText('Almost ready')).toBeInTheDocument()

    // Opting out with "Edit as plain message" clears the source gate -> Ready to send.
    fireEvent.click(screen.getByRole('button', { name: 'Edit as plain message' }))
    expect(screen.getByText('Ready to send')).toBeInTheDocument()

    // Clearing the draft returns cleanly to the normal single-document empty state.
    fireEvent.change(screen.getByRole('textbox', { name: 'Message input' }), { target: { value: '' } })
    expect(screen.getByText('Document ready for analysis')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Summarize this in 5 bullet points' })).toBeInTheDocument()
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

  it('keeps RAInbox visible while typing freehand in an open project, but hides it when a draft is staged', () => {
    mocks.workspace.activeProjectUuid = 'proj-1'
    mocks.workspace.activeProjectTitle = 'Test Project'

    const { rerenderPanel } = renderPanel()

    expect(screen.getByText('Ask about this project')).toBeInTheDocument()
    expect(screen.getByTestId('ra-inbox')).toHaveTextContent('Inbox for proj-1')
    expect(screen.getByRole('button', { name: 'Project suggested action' })).toBeInTheDocument()

    // Freehand typing must NOT unmount RAInbox while the user reads obligations to ask about.
    fireEvent.change(screen.getByRole('textbox', { name: 'Message input' }), {
      target: { value: 'Tell me about the first deadline' },
    })
    expect(screen.getByText('Ask about this project')).toBeInTheDocument()
    expect(screen.getByTestId('ra-inbox')).toHaveTextContent('Inbox for proj-1')

    // A staged Idea/draftOnly prompt replaces the project inbox with the clean Ready to send card.
    rerenderPanel({
      pendingMessage: { message: 'Read the award in my project and propose obligations.', draftOnly: true },
    })
    expect(screen.getByText('Ready to send')).toBeInTheDocument()
    expect(screen.getByText(/Your draft is ready for Test Project/)).toBeInTheDocument()
    expect(screen.queryByTestId('ra-inbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Project suggested action' })).not.toBeInTheDocument()
  })

  it('distinguishes failed, stopped, mixed, and partial extraction failures without falsely claiming Ready to send', () => {
    // Single failed file
    mocks.workspace.selectedDocUuids = ['broken-1']
    mocks.workspace.selectedDocNames = { 'broken-1': 'scan.pdf' }
    mocks.workspace.documentReadiness = { 'broken-1': { state: 'failed' } }
    const { rerenderPanel } = renderPanel({ initialDraft: 'Brief the PI on this award.' })
    expect(screen.getByRole('alert')).toHaveTextContent('Document needs attention')
    expect(screen.getByText(/Text extraction failed for the attached file\./)).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()

    // Single stopped file
    mocks.workspace.documentReadiness = { 'broken-1': { state: 'stopped' } }
    rerenderPanel({ initialDraft: 'Brief the PI on this award.' })
    expect(screen.getByText(/Text extraction was stopped for the attached file\./)).toBeInTheDocument()

    // Mixed failed + stopped files
    mocks.workspace.selectedDocUuids = ['broken-1', 'broken-2']
    mocks.workspace.selectedDocNames = { 'broken-1': 'scan1.pdf', 'broken-2': 'scan2.pdf' }
    mocks.workspace.documentReadiness = { 'broken-1': { state: 'failed' }, 'broken-2': { state: 'stopped' } }
    rerenderPanel({ initialDraft: 'Compare these two awards.' })
    expect(screen.getByText('Documents need attention')).toBeInTheDocument()
    expect(screen.getByText(/Text extraction failed or was stopped for the attached files\./)).toBeInTheDocument()

    // Partial failure (1 ready + 1 failed) with a staged draft must NOT claim Ready to send
    mocks.workspace.selectedDocUuids = ['good-1', 'broken-1']
    mocks.workspace.selectedDocNames = { 'good-1': 'v1.pdf', 'broken-1': 'v2-scan.pdf' }
    mocks.workspace.documentReadiness = { 'good-1': { state: 'ready' }, 'broken-1': { state: 'failed' } }
    rerenderPanel({ initialDraft: 'Compare these two awards.' })
    expect(screen.getByText('Review attached files before sending')).toBeInTheDocument()
    expect(screen.getByText(/1 attached file has no readable text/)).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()

    // Partial failure without a staged draft must NOT claim Documents ready for analysis
    fireEvent.change(screen.getByRole('textbox', { name: 'Message input' }), { target: { value: '' } })
    expect(screen.getByText('Some attached files need attention')).toBeInTheDocument()
    expect(screen.queryByText('Documents ready for analysis')).not.toBeInTheDocument()
  })

  it('never claims Ready to send while uploading, selecting a Skill, or blocked on a project default Skill', () => {
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'award.pdf' }
    mocks.uploads.uploading = true

    const { rerenderPanel } = renderPanel({ initialDraft: 'Summarize this award.' })
    expect(screen.getByText('Uploading attachment…')).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()

    mocks.uploads.uploading = false
    mocks.chat.isSelectingSkill = true
    rerenderPanel({ initialDraft: 'Summarize this award.' })
    expect(screen.getByText('Loading Skill…')).toBeInTheDocument()
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()

    mocks.chat.isSelectingSkill = false
    mocks.chat.projectSkillBlocked = true
    rerenderPanel({ initialDraft: 'Summarize this award.' })
    expect(screen.getByRole('alert')).toHaveTextContent('Default Skill needs review')
    expect(screen.queryByText('Ready to send')).not.toBeInTheDocument()
  })

  it('does not apply full-height vertical centering when a lower error banner is shown, and stays centered during processing', () => {
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'award.pdf' }
    mocks.chat.error = 'Could not load project Skill.'

    const { rerenderPanel } = renderPanel({ initialDraft: 'Summarize this award.' })
    const bannerCard = screen.getByText('Ready to send').closest('div[style*="max-width"]') as HTMLElement
    expect(bannerCard.style.minHeight).not.toBe('100%')
    expect(screen.getByText('Could not load project Skill.')).toBeInTheDocument()

    // Without errors, stays vertically centered even while a dropped doc is processing (no jump on completion).
    mocks.chat.error = null
    mocks.workspace.selectedDocsProcessing = [{ uuid: 'doc-1', title: 'award.pdf', status: 'processing' }]
    rerenderPanel({ initialDraft: 'Summarize this award.' })
    const conversation = screen.getByRole('region', { name: 'Conversation' })
    const processingWrapper = conversation.querySelector('div[style*="max-width"]') as HTMLElement
    expect(processingWrapper.style.minHeight).toBe('100%')
    expect(processingWrapper).not.toHaveTextContent('Ready to send')
  })

  it('uses grammatical singular/plural copy for untitled single KB, multiple KBs, and mixed source kinds', () => {
    mocks.workspace.activeKBs = [{ uuid: 'kb-1', title: '' }]
    mocks.workspace.activeKBUuid = 'kb-1'
    mocks.workspace.activeKBTitle = ''

    const { rerenderPanel } = renderPanel({ initialDraft: 'Find the gaps in this knowledge base.' })
    expect(screen.getByText(/Your knowledge base is attached\./)).toBeInTheDocument()
    expect(screen.queryByText(/1 knowledge bases/)).not.toBeInTheDocument()

    mocks.workspace.activeKBs = [{ uuid: 'kb-1', title: 'Policies' }, { uuid: 'kb-2', title: 'Guides' }]
    mocks.workspace.activeKBTitle = 'Policies'
    rerenderPanel({ initialDraft: 'Find the gaps in these knowledge bases.' })
    expect(screen.getByText(/2 knowledge bases are attached\./)).toBeInTheDocument()

    // Mixed folder + doc -> "Your sources are ready."
    mocks.workspace.activeKBs = []
    mocks.workspace.activeKBUuid = null
    mocks.workspace.activeKBTitle = null
    mocks.workspace.selectedDocUuids = ['doc-1']
    mocks.workspace.selectedDocNames = { 'doc-1': 'award.pdf' }
    mocks.workspace.selectedFolderUuids = ['folder-1']
    mocks.workspace.selectedFolderNames = { 'folder-1': 'Subawards' }
    rerenderPanel({ initialDraft: 'Compare these sources.' })
    expect(screen.getByText(/Your sources are ready\./)).toBeInTheDocument()
  })
})
