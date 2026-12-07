import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { McpServersPanel } from './McpServersPanel'

const mockGet = vi.fn()
const mockUpdate = vi.fn()
const mockRefresh = vi.fn()

vi.mock('../../../api/mcp', () => ({
  getMcpServers: (...a: unknown[]) => mockGet(...a),
  updateMcpServers: (...a: unknown[]) => mockUpdate(...a),
  refreshMcpServers: (...a: unknown[]) => mockRefresh(...a),
}))

const row = (over: Record<string, unknown>) => ({
  name: 'ecfr', label: 'eCFR', description: 'Federal regulations.', institution: null, enabled: false,
  unavailable_reason: null, tools: ['ecfr_search', 'ecfr_get_regulation'], withheld_tools: [],
  status: 'unknown', last_checked_at: null, last_error: null, ...over,
})

const PAGE = {
  base_url: 'https://mcp.example.edu/mcp',
  servers: [
    row({ enabled: true, status: 'ok' }),
    row({ name: 'grants', label: 'Grants.gov', tools: ['grants_gov_search'], enabled: true, status: 'down', last_error: 'The MCP server answered HTTP 502.' }),
    row({ name: 'perdiem', label: 'GSA per diem', unavailable_reason: 'Needs each person’s own API key.' }),
    row({ name: 'general', label: 'General', tools: ['fetch_document'], withheld_tools: ['web_search'] }),
  ],
}

describe('McpServersPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockGet.mockResolvedValue(PAGE)
  })

  it('shows each server, its state, and what chat is not given', async () => {
    render(<McpServersPanel />)
    expect(await screen.findByLabelText('eCFR')).toBeChecked()
    expect(screen.getByLabelText('MCP address')).toHaveValue('https://mcp.example.edu/mcp')
    expect(screen.getByText('Working')).toBeInTheDocument()
    expect(screen.getByText('Not responding')).toBeInTheDocument()
    expect(screen.getByText('The MCP server answered HTTP 502.')).toBeInTheDocument()
    // A server that needs a personal key cannot be switched on.
    expect(screen.getByLabelText('GSA per diem')).toBeDisabled()
    expect(screen.getByText('Needs each person’s own API key.')).toBeInTheDocument()
    expect(screen.getByText('Not given to chat: web_search.')).toBeInTheDocument()
    expect(screen.getByText(/^3 tools from the servers switched on/)).toBeInTheDocument()
  })

  it('saves the address and the servers switched on, then shows the answer', async () => {
    mockUpdate.mockResolvedValue({
      ...PAGE, servers: [row({ enabled: true, status: 'ok' }), row({ name: 'general', label: 'General', enabled: true, status: 'ok' })],
      refresh: { ok: true, servers: 2 },
    })
    render(<McpServersPanel />)
    fireEvent.click(await screen.findByLabelText('Grants.gov'))
    fireEvent.click(screen.getByLabelText('General'))
    fireEvent.click(screen.getByRole('button', { name: 'Save MCP servers' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledWith({
      base_url: 'https://mcp.example.edu/mcp', enabled: ['ecfr', 'general'],
    }))
    expect(await screen.findByRole('status')).toHaveTextContent('Saved.')
    expect(screen.queryByLabelText('Grants.gov')).not.toBeInTheDocument()
  })

  it('says when the address could not be read, and when a request fails', async () => {
    mockRefresh.mockResolvedValueOnce({ ...PAGE, refresh: { ok: false, error: 'Could not reach the MCP server: ConnectError' } })
    render(<McpServersPanel />)
    fireEvent.click(await screen.findByRole('button', { name: 'Check servers now' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not reach the MCP server: ConnectError')
    mockUpdate.mockRejectedValueOnce(new Error('Admin access required'))
    fireEvent.click(screen.getByRole('button', { name: 'Save MCP servers' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Admin access required')
  })

  it('offers only the address before one is set', async () => {
    mockGet.mockResolvedValue({ base_url: '', servers: [] })
    render(<McpServersPanel />)
    await waitFor(() => expect(mockGet).toHaveBeenCalled())
    expect(screen.getByLabelText('MCP address')).toHaveValue('')
    expect(screen.queryByRole('button', { name: 'Check servers now' })).not.toBeInTheDocument()
    expect(screen.queryByText('Servers chat may use')).not.toBeInTheDocument()
  })
})
