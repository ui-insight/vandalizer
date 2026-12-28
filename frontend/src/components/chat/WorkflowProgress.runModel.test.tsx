import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { WorkflowProgress } from './ToolCallDisplay'
import { getWorkflowStatus } from '../../api/workflows'
import type { WorkflowStatus } from '../../types/workflow'

vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => ({ openWorkflow: vi.fn() }) }))
vi.mock('./CertificationCards', () => ({ useCertificationSync: vi.fn(), CertCheckCard: () => null }))
vi.mock('../../api/workflows', () => ({ getWorkflowStatus: vi.fn() }))
vi.mock('../../contexts/CertificationPanelContext', () => ({ useCertificationPanelOptional: () => ({ refresh: vi.fn() }) }))

const status = (changes: Partial<WorkflowStatus>): WorkflowStatus => ({
  status: 'completed', num_steps_completed: 2, num_steps_total: 2, current_step_name: null,
  current_step_detail: null, current_step_preview: null, final_output: 'Done', steps_output: null,
  output_step_names: [], approval_request_id: null, ...changes,
})

beforeEach(() => { vi.clearAllMocks() })

describe('a chat-started workflow run names its model (ticket)', () => {
  it('shows the model the steps ran on', async () => {
    vi.mocked(getWorkflowStatus).mockResolvedValue(status({ model: 'moonshotai/kimi-k3', models_used: ['moonshotai/kimi-k3'] }))
    render(<WorkflowProgress sessionId="s-1" workflowId="wf-1" />)
    expect(await screen.findByText('Model: moonshotai/kimi-k3')).toBeInTheDocument()
  })

  it('lists both models when a step set its own', async () => {
    vi.mocked(getWorkflowStatus).mockResolvedValue(status({ model: 'moonshotai/kimi-k3', models_used: ['moonshotai/kimi-k3', 'VandalAI'] }))
    render(<WorkflowProgress sessionId="s-2" />)
    expect(await screen.findByText('Models: moonshotai/kimi-k3, VandalAI')).toBeInTheDocument()
  })

  it('hides internal default-* model aliases while keeping named models visible', async () => {
    vi.mocked(getWorkflowStatus).mockResolvedValue(status({ model: 'default-agent-large', models_used: ['default-agent-large'] }))
    const { unmount } = render(<WorkflowProgress sessionId="s-def" />)
    expect(await screen.findByText('Workflow complete · 2/2 steps completed')).toBeInTheDocument()
    expect(screen.queryByText(/default-agent-large/)).toBeNull()
    unmount()

    vi.mocked(getWorkflowStatus).mockResolvedValue(status({ model: 'default-agent-large', models_used: ['default-agent-large', 'moonshotai/kimi-k3'] }))
    render(<WorkflowProgress sessionId="s-mix" />)
    expect(await screen.findByText('Model: moonshotai/kimi-k3')).toBeInTheDocument()
  })
})

// Ticket: an NOA Summary run from chat was hard to read on a laptop. The
// report scrolled in a 480px box of its own inside the chat's scroll.
describe('a finished chat-started run shows its whole report', () => {
  it('does not put the report in a scroll box of its own', async () => {
    vi.mocked(getWorkflowStatus).mockResolvedValue(status({ final_output: '## Part 1: Key Personnel & Contacts\n\nPI: Jordan Sample' }))
    render(<WorkflowProgress sessionId="s-3" workflowId="wf-1" />)
    const report = (await screen.findByText('Part 1: Key Personnel & Contacts')).closest('.chat-markdown') as HTMLElement
    expect(report).not.toBeNull()
    expect(report.style.maxHeight).toBe('')
    expect(report.style.overflow).toBe('')
    expect(screen.getByText('PI: Jordan Sample')).toBeInTheDocument()
  })
})
