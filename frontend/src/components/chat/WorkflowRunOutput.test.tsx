import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { WorkflowProgress, unwrapWorkflowOutput } from './ToolCallDisplay'
import { getWorkflowStatus } from '../../api/workflows'
import type { WorkflowStatus } from '../../types/workflow'

vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => ({ openWorkflow: vi.fn() }) }))
vi.mock('./CertificationCards', () => ({ useCertificationSync: vi.fn(), CertCheckCard: () => null }))
vi.mock('../../api/workflows', () => ({ getWorkflowStatus: vi.fn() }))
vi.mock('../../contexts/CertificationPanelContext', () => ({ useCertificationPanelOptional: () => ({ refresh: vi.fn() }) }))

// What a Prompt → Approval run stored as its final output before the resume
// fix: the review's {"value": …} wrapper, serialized by the engine.
const WRAPPED = JSON.stringify({ value: '## Document Summary\n\nThis is an NIH R01 (July 2024 – June 2029).' }, null, 2)

describe('workflow run card output', () => {
  it('shows the text inside an approval-gate wrapper, not the JSON', async () => {
    const completed: WorkflowStatus = {
      status: 'completed', num_steps_completed: 2, num_steps_total: 2, current_step_name: null,
      current_step_detail: null, current_step_preview: null, final_output: { output: WRAPPED },
      steps_output: {}, output_step_names: [], approval_request_id: null,
    }
    vi.mocked(getWorkflowStatus).mockResolvedValue(completed)
    render(<WorkflowProgress sessionId="session-1" />)
    expect(await screen.findByRole('heading', { name: 'Document Summary' })).toBeInTheDocument()
    expect(screen.getByText(/July 2024 – June 2029/)).toBeInTheDocument()
    expect(document.body.textContent).not.toContain('"value"')
  })

  // Issue #1286: a filled email template could only leave by copy and paste.
  it('opens a text result as a draft in the email app, beside Copy', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    vi.mocked(getWorkflowStatus).mockResolvedValue({
      status: 'completed', num_steps_completed: 2, num_steps_total: 2, current_step_name: null,
      current_step_detail: null, current_step_preview: null, steps_output: {}, output_step_names: [], approval_request_id: null,
      final_output: { output: 'Subject: Award set up\n\nDear Dr. Okafor,\n\nSigned,\n[Not provided: sender]' },
    })
    render(<WorkflowProgress sessionId="session-2" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Email workflow output' }))
    expect(screen.getByRole('button', { name: 'Copy workflow output' })).toBeInTheDocument()
    expect(decodeURIComponent((click.mock.contexts[0] as HTMLAnchorElement).href))
      .toBe('mailto:?subject=Award set up&body=Dear Dr. Okafor,\r\n\r\nSigned,\r\n[Not provided: sender]')
    click.mockRestore()
  })

  it('offers no email draft for structured output', async () => {
    vi.mocked(getWorkflowStatus).mockResolvedValue({
      status: 'completed', num_steps_completed: 1, num_steps_total: 1, current_step_name: null,
      current_step_detail: null, current_step_preview: null, steps_output: {}, output_step_names: [], approval_request_id: null,
      final_output: { output: { rate: '47%' } },
    })
    render(<WorkflowProgress sessionId="session-3" />)
    expect(await screen.findByRole('button', { name: 'Copy workflow output' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Email workflow output' })).toBeNull()
  })

  it('leaves other JSON output alone', () => {
    const structured = JSON.stringify({ value: 'x', total: 3 })
    expect(unwrapWorkflowOutput({ output: structured })).toBe(structured)
    expect(unwrapWorkflowOutput(JSON.stringify({ value: 42 }))).toBe('{"value":42}')
    expect(unwrapWorkflowOutput('{ not json')).toBe('{ not json')
  })
})
