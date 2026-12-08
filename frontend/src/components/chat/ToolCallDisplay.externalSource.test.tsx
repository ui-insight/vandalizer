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
  it('names the source in plain words, with the tool and what was asked beside it', () => {
    const { container } = render(<ToolStatusLine call={{ ...call, external_source: 'eCFR' }} result={result({ source: SOURCE, result: '{"hits": 2}' })} />)
    expect(screen.getByText('Looked up eCFR (external source)')).toBeInTheDocument()
    expect(container.querySelector('.agent-tool-target')).toHaveTextContent('ecfr search · participant support costs')
  })

  it('names the source while the call is still running, before any result', () => {
    const { container } = render(<ToolStatusLine call={{ ...call, external_source: 'eCFR' }} isActive />)
    expect(screen.getByText('Looking up eCFR (external source)')).toBeInTheDocument()
    expect(container.querySelector('.agent-tool-target')).toHaveTextContent('ecfr search · participant support costs')
  })

  it('still names the source in a chat saved before the call carried it', () => {
    const { container } = render(<ToolStatusLine call={call} result={result({ source: SOURCE, result: 'x' })} />)
    expect(screen.getByText('Looked up eCFR (external source)')).toBeInTheDocument()
    expect(container.querySelector('.agent-tool-target')).toHaveTextContent('ecfr search · participant support costs')
  })

  it('says which source was opened, and that opening sent nothing to it', () => {
    const open = { tool_name: 'open_source', tool_call_id: 'o1', args: { source: 'nsf' }, external_source: 'NSF awards' }
    const view = render(<ToolStatusLine call={open} isActive />)
    expect(screen.getByText('Opening NSF awards (external source)')).toBeInTheDocument()
    // The slug chat passed is not shown beside the name.
    expect(view.container.querySelector('.agent-tool-target')).toBeNull()
    view.unmount()
    const { container } = render(<ToolStatusLine call={open} result={{ tool_name: 'open_source', tool_call_id: 'o1', quality: null, content: { opened: 'NSF awards', tools: ['a', 'b', 'c', 'd'], closed: ['eCFR'], note: 'model note' } }} />)
    expect(screen.getByText('Opened NSF awards (external source)')).toBeInTheDocument()
    expect(container).toHaveTextContent('4 tools ready. Nothing was sent to the source by opening it. Closed to make room: eCFR.')
    expect(container).not.toHaveTextContent(/model note/)
  })

  it('shows why a source could not be opened', () => {
    const open = { tool_name: 'open_source', tool_call_id: 'o1', args: { source: 'nope' } }
    const { container } = render(<ToolStatusLine call={open} result={{ tool_name: 'open_source', tool_call_id: 'o1', quality: null, content: { error: 'There is no such source. Use a name from the list in your instructions.' } }} />)
    expect(container).toHaveTextContent('Opening a reference source')
    expect(container).toHaveTextContent('There is no such source.')
  })

  it('does not say a source was read or opened when the call failed or never answered', () => {
    const named = { ...call, external_source: 'eCFR' }
    const failed = render(<ToolStatusLine call={named} result={result({ source: SOURCE, error: 'eCFR could not be reached: Timed out after 45s.' })} />)
    expect(screen.getByText('Look up eCFR (external source)')).toBeInTheDocument()
    expect(failed.container).not.toHaveTextContent('Looked up')
    failed.unmount()
    // Interrupted: the call was sent and no result came back.
    const cut = render(<ToolStatusLine call={named} />)
    expect(screen.getByText('Look up eCFR (external source)')).toBeInTheDocument()
    cut.unmount()
    const open = { tool_name: 'open_source', tool_call_id: 'o1', args: { source: 'nsf' }, external_source: 'NSF awards' }
    const { container } = render(<ToolStatusLine call={open} result={{ tool_name: 'open_source', tool_call_id: 'o1', quality: null, content: { error: 'Everything NSF awards offers is already among your tools, from another source.' } }} />)
    expect(screen.getByText('Open NSF awards (external source)')).toBeInTheDocument()
    expect(container).not.toHaveTextContent('Opened')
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
