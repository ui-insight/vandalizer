import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ToolStatusLine, toolResultExportText } from './ToolCallDisplay'
import { externalSource } from './toolActivity'

vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => ({}) }))
vi.mock('./CertificationCards', () => ({ useCertificationSync: vi.fn(), CertCheckCard: () => null }))
vi.mock('../../contexts/CertificationPanelContext', () => ({ useCertificationPanelOptional: () => null }))

// A tool from one of the deployment's MCP servers: the card has no entry for
// its name, so it must say which outside source the request went to.
const call = { tool_name: 'ecfr_search', tool_call_id: 'c1', args: { query: 'participant support costs' } }
const result = (content: unknown) => ({ tool_name: 'ecfr_search', tool_call_id: 'c1', content, quality: null })
const SOURCE = 'eCFR (external source)'

describe('a tool from an outside source', () => {
  it('names the source on the card', () => {
    render(<ToolStatusLine call={call} result={result({ source: SOURCE, result: '{"hits": 2}' })} />)
    expect(screen.getByText(/eCFR \(external source\) · ecfr search/)).toBeInTheDocument()
  })

  it('shows the error without workflow recovery wording', () => {
    const { container } = render(
      <ToolStatusLine call={call} result={result({ source: SOURCE, error: 'eCFR could not be reached: Timed out after 45s.' })} onConfirm={vi.fn()} />,
    )
    expect(container).toHaveTextContent('eCFR could not be reached: Timed out after 45s.')
    expect(screen.queryByRole('button', { name: 'Review recovery options' })).not.toBeInTheDocument()
    expect(container).not.toHaveTextContent(/Tell the user|Do not answer from memory/)
  })

  it('says when a long result was cut off', () => {
    const { container } = render(<ToolStatusLine call={call} result={result({ source: SOURCE, result: 'x', truncated: true, note: 'model note' })} />)
    expect(container).toHaveTextContent('This result was cut off because it was long.')
    expect(container).not.toHaveTextContent('model note')
  })

  it('is named in a conversation export, not called workspace data', () => {
    expect(toolResultExportText('ecfr_search', { source: SOURCE, result: 'x' })).toMatch(/^Looked up eCFR \(external source\)/)
    expect(toolResultExportText('some_tool', { rows: 1 })).toMatch(/^Looked up workspace data/)
  })

  it('is recognised only by the marker the server adds', () => {
    expect(externalSource({ source: SOURCE })).toBe(SOURCE)
    for (const content of [null, 'x', [{ source: SOURCE }], { source: 'Budget.xlsx' }, { source: ' (external source)' }, { source: 5 }]) {
      expect(externalSource(content)).toBeNull()
    }
  })

  it('keeps the usual recovery help for a failed tool of chat’s own', () => {
    render(<ToolStatusLine call={{ ...call, tool_name: 'run_workflow' }} result={{ tool_name: 'run_workflow', tool_call_id: 'c1', content: { error: 'Workflow failed', hint: 'Try again.' }, quality: null }} onConfirm={vi.fn()} />)
    expect(screen.getByRole('button', { name: 'Review recovery options' })).toBeInTheDocument()
  })
})
