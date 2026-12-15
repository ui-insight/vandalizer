import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Workflow } from '../../types/workflow'

const sparklineRefresh = vi.hoisted(() => vi.fn())

vi.mock('../../contexts/WorkspaceContext', () => ({
  useWorkspace: () => ({
    openWorkflowId: 'wf-1',
    workflowOpenSignal: 0,
    openWorkflowShareToken: null,
    openWorkflow: vi.fn(),
    closeWorkflow: vi.fn(),
    consumeWorkflowSession: () => null,
    selectedDocUuids: [],
    bumpActivitySignal: vi.fn(),
    activeProjectUuid: null,
  }),
}))
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast: vi.fn() }) }))
vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({ user: { name: 'QA Learner', email: 'learner@example.com', current_team: null } }),
}))
vi.mock('../shared/useConfirm', () => ({ useConfirm: () => vi.fn() }))
vi.mock('../../hooks/useQualitySparkline', () => ({
  useQualitySparkline: () => ({ scores: [], refresh: sparklineRefresh }),
}))
vi.mock('../../hooks/useLastWorkflowRun', () => ({
  useLastWorkflowRun: () => ({ status: null, lastRun: null, error: null, retry: vi.fn() }),
}))
vi.mock('../../hooks/useWorkflowRunner', () => ({
  useWorkflowRunner: () => ({
    sessionId: null,
    batchId: null,
    running: false,
    status: null,
    batchStatus: null,
    loadSession: vi.fn(),
    reset: vi.fn(),
    start: vi.fn(),
  }),
}))
vi.mock('../../lib/workflowEdits', () => ({ useOnWorkflowEdited: vi.fn() }))
vi.mock('./WorkflowAutovalidatePanel', () => ({ WorkflowAutovalidatePanel: () => null }))
vi.mock('../../api/config', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/config')>(),
  getModels: vi.fn(),
}))
vi.mock('../../api/library', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/library')>(),
  submitForVerification: vi.fn(),
}))
vi.mock('../../api/workflows', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/workflows')>(),
  getWorkflow: vi.fn(),
  getWorkflowQualityStatus: vi.fn(),
  getModels: vi.fn(),
  getValidationPlan: vi.fn(),
  getValidationInputs: vi.fn(),
  getWorkflowQualityHistory: vi.fn(),
  getExpectedOutputs: vi.fn(),
}))

const { WorkflowEditorPanel } = await import('./WorkflowEditorPanel')
const workflowApi = await import('../../api/workflows')
const configApi = await import('../../api/config')
const libraryApi = await import('../../api/library')

beforeEach(() => {
  vi.clearAllMocks()
  vi.stubGlobal('ResizeObserver', class {
    observe() {}
    unobserve() {}
    disconnect() {}
  })

  const workflow = {
    id: 'wf-1',
    uuid: 'wf-1',
    user_id: 'learner-1',
    name: 'Governance review',
    description: 'Review a draft with an examiner',
    steps: [{ id: 'step-1', name: 'Review', tasks: [], data: {}, is_output: true }],
    input_config: { trigger_type: 'no_input' },
    can_manage: true,
    can_validate: true,
    num_executions: 0,
    version: 1,
  } as Workflow
  vi.mocked(workflowApi.getWorkflow).mockResolvedValue(workflow)
  vi.mocked(workflowApi.getWorkflowQualityStatus).mockResolvedValue({
    status: 'unvalidated', tier: null, score: null,
  } as Awaited<ReturnType<typeof workflowApi.getWorkflowQualityStatus>>)
  vi.mocked(workflowApi.getValidationPlan).mockResolvedValue({
    checks: [{ id: 'check-1', name: 'Complete review', description: 'The review is complete', category: 'content', source: 'manual' }],
    plan_stale: false,
  } as Awaited<ReturnType<typeof workflowApi.getValidationPlan>>)
  vi.mocked(workflowApi.getValidationInputs).mockResolvedValue({ inputs: [] })
  vi.mocked(workflowApi.getWorkflowQualityHistory).mockResolvedValue({ runs: [] })
  vi.mocked(workflowApi.getExpectedOutputs).mockResolvedValue({ expected_outputs: [] })
  vi.mocked(configApi.getModels).mockResolvedValue([])
  vi.mocked(libraryApi.submitForVerification).mockResolvedValue({} as Awaited<ReturnType<typeof libraryApi.submitForVerification>>)
})

describe('Workflow editor sharing before evaluation', () => {
  it('shows one share callout without grade results and submits one examiner request', async () => {
    const queryClient = new QueryClient()
    render(
      <QueryClientProvider client={queryClient}>
        <WorkflowEditorPanel />
      </QueryClientProvider>,
    )

    fireEvent.click(await screen.findByRole('tab', { name: 'Validate' }))
    fireEvent.click(await screen.findByRole('button', { name: /Run & results/ }))

    expect(await screen.findByText(/Not evaluated yet\? An examiner can test it for you/)).toBeVisible()
    expect(screen.getAllByRole('button', { name: 'Share with everyone' })).toHaveLength(1)
    expect(screen.queryByLabelText('Workflow validation review summary')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Share with everyone' }))
    expect(await screen.findByRole('dialog', { name: 'Share this workflow' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: /I haven't validated it yet — ask an examiner to test it/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    const submit = screen.getByRole('button', { name: 'Ask for a look' })
    fireEvent.click(submit)
    fireEvent.click(submit)

    await waitFor(() => expect(vi.mocked(libraryApi.submitForVerification)).toHaveBeenCalledTimes(1))
    expect(vi.mocked(libraryApi.submitForVerification)).toHaveBeenCalledWith(expect.objectContaining({
      item_kind: 'workflow',
      item_id: 'wf-1',
      summary: 'Governance review',
      skip_validation: true,
    }))
    expect(await screen.findByText('Sent to the examiners')).toBeVisible()
  })
})
