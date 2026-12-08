import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { McpServersPanel } from './McpServersPanel'
import { ConfigDraftContext } from './configDrafts'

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
  listed: true, unavailable_reason: null, needs_capability: null, capability_off: false, tools: [], index_tools: ['ecfr_search', 'ecfr_get_regulation'], withheld_tools: [], unread_tools: 0,
  over_limit: false, status: 'unknown', last_checked_at: null, last_error: null, ...over,
})

const ADDRESS = 'https://mcp.example.edu/mcp'
const PAGE = {
  base_url: ADDRESS, tool_limit: 50, direct_tool_limit: 12, server_tool_limit: 40,
  chat_tool_count: 2, chat_tools_direct: true,
  servers: [
    row({ enabled: true, status: 'ok', tools: ['ecfr_search', 'ecfr_get_regulation'], last_checked_at: '2026-12-07T18:00:00Z' }),
    row({ name: 'grants', label: 'Grants.gov', index_tools: ['grants_gov_search'], enabled: true, status: 'down', last_error: 'The MCP server answered HTTP 502.' }),
    row({ name: 'perdiem', label: 'GSA per diem', index_tools: ['gsa_perdiem_rates'], unavailable_reason: 'Needs each person’s own API key.' }),
    row({ name: 'general', label: 'General', index_tools: ['web_search', 'fetch_document'], status: 'ok', withheld_tools: ['web_search'], needs_capability: 'Read a web page', institution: 'University of Idaho' }),
    row({ name: 'nih', label: 'NIH RePORTER', enabled: true, status: 'ok', over_limit: true, unread_tools: 59, index_tools: ['nih_project'] }),
  ],
}

const details = (label: string) => document.getElementById(screen.getByLabelText(label).getAttribute('aria-describedby')!)!

describe('McpServersPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockGet.mockResolvedValue(PAGE)
  })

  it('shows each server’s saved state and what chat has from it', async () => {
    render(<McpServersPanel />)
    expect(await screen.findByLabelText('eCFR')).toBeChecked()
    expect(screen.getByLabelText('MCP address')).toHaveValue(ADDRESS)
    expect(details('eCFR')).toHaveTextContent(/Working\. Checked .+ Federal regulations\. Chat can use 2 tools from it\./)
    // A down server gives chat nothing: its index's tools are what it lists, not what chat has.
    expect(details('Grants.gov')).toHaveTextContent('Not responding.')
    expect(details('Grants.gov')).toHaveTextContent('Lists 1 tool.')
    expect(details('Grants.gov')).toHaveTextContent('The MCP server answered HTTP 502.')
    expect(details('Grants.gov')).not.toHaveTextContent('Chat can use')
    // A server that needs a personal key cannot be switched on.
    expect(screen.getByLabelText('GSA per diem')).toBeDisabled()
    expect(details('GSA per diem')).toHaveTextContent('Needs each person’s own API key.')
    expect(details('General')).toHaveTextContent('Not given to chat: web_search.')
    expect(details('General')).toHaveTextContent('Only for people who have “Read a web page” on in their Assistant settings.')
    expect(screen.getByText('University of Idaho')).toBeInTheDocument()
    expect(details('NIH RePORTER')).toHaveTextContent('by itself it has more tools, or longer tool descriptions, than one conversation can hold')
    // Tools past the per-server cut are counted, not dropped silently.
    expect(details('NIH RePORTER')).toHaveTextContent('It lists 59 more than the 40 read from one server; chat cannot use those.')
    expect(details('eCFR')).not.toHaveTextContent('read from one server')
    // Only what chat really has is counted.
    expect(screen.getByText(/Chat can use 2 tools from these servers now, and has them in every message\. Switch on the ones relevant to your office/)).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Servers chat may use' })).toBeInTheDocument()
  })

  it('says chat opens a server when a question needs it once there are more tools than it is handed at once', async () => {
    const many = Array.from({ length: 13 }, (_, i) => `nsf_${i}`)
    // The count and the mode are the server's: two servers can list the same tool, which is one tool.
    mockGet.mockResolvedValue({ ...PAGE, chat_tool_count: 15, chat_tools_direct: false, servers: [...PAGE.servers, row({ name: 'nsf', label: 'NSF awards', enabled: true, status: 'ok', tools: [...many, 'ecfr_search'] })] })
    render(<McpServersPanel />)
    expect(await screen.findByText(/Chat can use 15 tools from these servers now\. That is more than it is handed at once, so it is told what each server holds and opens one when a question needs it, with at most 50 tools open in a conversation\./)).toBeInTheDocument()
    expect(details('NSF awards')).toHaveTextContent('Chat can use 14 tools from it.')
  })

  it('lets a server chat can no longer use be switched off', async () => {
    mockGet.mockResolvedValue({
      ...PAGE, servers: [
        row({ enabled: true, status: 'unknown', unavailable_reason: 'Needs each person’s own API key.' }),
        row({ name: 'gone', label: 'Gone', enabled: true, listed: false, status: 'ok' }),
        row({ name: 'general', label: 'General', enabled: true, status: 'ok', needs_capability: 'Read a web page', capability_off: true }),
      ],
    })
    render(<McpServersPanel />)
    // Switched on before it started asking for a key: checked, and it can be unchecked.
    const keyed = await screen.findByLabelText('eCFR')
    expect(keyed).toBeChecked()
    expect(keyed).toBeEnabled()
    expect(details('eCFR')).toHaveTextContent('Not available.')
    expect(details('Gone')).toHaveTextContent('No longer listed. The address no longer lists this server, so chat is not given it.')
    expect(details('General')).toHaveTextContent('Not given to chat: “Read a web page” is switched off for everyone.')
    expect(details('General')).not.toHaveTextContent('Chat can use')
    fireEvent.click(keyed)
    fireEvent.click(screen.getByLabelText('Gone'))
    // Once off, a server chat cannot use cannot be switched back on.
    expect(screen.getByLabelText('eCFR')).toBeDisabled()
    mockUpdate.mockResolvedValue({ ...PAGE, servers: [], refresh: { ok: true, servers: 0 } })
    fireEvent.click(screen.getByRole('button', { name: 'Save MCP servers' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledWith({ base_url: ADDRESS, enabled: ['general'] }))
  })

  it('shows what is saved when the address was changed elsewhere during a check', async () => {
    mockRefresh.mockResolvedValueOnce({ base_url: 'https://other.example.org/mcp', tool_limit: 50, direct_tool_limit: 12, server_tool_limit: 40, servers: [], refresh: { ok: true, servers: 0 } })
    render(<McpServersPanel />)
    fireEvent.click(await screen.findByLabelText('General'))
    fireEvent.click(screen.getByRole('button', { name: 'Check servers now' }))
    await waitFor(() => expect(screen.getByLabelText('MCP address')).toHaveValue('https://other.example.org/mcp'))
    expect(screen.queryByText('Not saved yet.')).not.toBeInTheDocument()
  })

  it('emails administrators by default, and saves the switch only when it is changed', async () => {
    render(<McpServersPanel />)
    const email = await screen.findByLabelText('Email administrators when a server stops working or recovers')
    expect(email).toBeChecked()
    // Untouched, a save leaves the switch out, so it cannot overwrite another administrator's choice.
    mockUpdate.mockResolvedValue({ ...PAGE, refresh: { ok: true, servers: 3 } })
    fireEvent.click(screen.getByRole('button', { name: 'Save MCP servers' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][0]).not.toHaveProperty('alert_email')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save MCP servers' })).toBeEnabled())
    fireEvent.click(email)
    expect(screen.getByText('Not saved yet.')).toBeInTheDocument()
    mockUpdate.mockResolvedValue({ ...PAGE, alert_email: false, refresh: { ok: true, servers: 3 } })
    fireEvent.click(screen.getByRole('button', { name: 'Save MCP servers' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledWith(expect.objectContaining({ alert_email: false })))
    await waitFor(() => expect(screen.getByLabelText('Email administrators when a server stops working or recovers')).not.toBeChecked())
    expect(screen.queryByText('Not saved yet.')).not.toBeInTheDocument()
  })

  it('says when the address itself has stopped answering', async () => {
    mockGet.mockResolvedValue({ ...PAGE, index_problem: 'Timed out after 10s.' })
    render(<McpServersPanel />)
    expect(await screen.findByRole('status')).toHaveTextContent(
      'This address has stopped answering scheduled checks (Timed out after 10s.). Chat still offers the servers it last read, but calls to them may fail.',
    )
  })

  it('cannot save before the settings have loaded, or after they failed to', async () => {
    let answer: (page: typeof PAGE) => void = () => {}
    mockGet.mockReturnValueOnce(new Promise(resolve => { answer = resolve }))
    render(<McpServersPanel />)
    expect(screen.getByRole('button', { name: 'Save MCP servers' })).toBeDisabled()
    expect(screen.getByLabelText('MCP address')).toBeDisabled()
    answer(PAGE)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save MCP servers' })).toBeEnabled())
  })

  it('offers a retry instead of an empty form when loading fails', async () => {
    mockGet.mockRejectedValueOnce(new Error('Server error'))
    render(<McpServersPanel />)
    expect(await screen.findByRole('alert')).toHaveTextContent('The MCP settings could not be loaded: Server error')
    const save = screen.getByRole('button', { name: 'Save MCP servers' })
    expect(save).toBeDisabled()
    fireEvent.click(save)
    expect(mockUpdate).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByLabelText('eCFR')).toBeChecked()
    expect(screen.getByRole('button', { name: 'Save MCP servers' })).toBeEnabled()
  })

  it('marks a flipped switch as not saved instead of showing a status', async () => {
    render(<McpServersPanel />)
    fireEvent.click(await screen.findByLabelText('General'))
    // Its record says "ok" from an earlier check; it is still off for chat.
    expect(details('General')).toHaveTextContent('Off. Will be switched on when you save.')
    expect(details('General')).not.toHaveTextContent('Working')
    fireEvent.click(screen.getByLabelText('eCFR'))
    expect(details('eCFR')).toHaveTextContent('Working. Will be switched off when you save.')
    expect(screen.getByText('Not saved yet.')).toBeInTheDocument()
    expect(screen.getByText(/Chat can use 2 tools from these servers now/)).toBeInTheDocument()
  })

  it('saves the address and the servers switched on, then shows the answer', async () => {
    mockUpdate.mockResolvedValue({
      ...PAGE, servers: [row({ enabled: true, status: 'ok', tools: ['ecfr_search'] }), row({ name: 'general', label: 'General', enabled: true, status: 'ok', tools: ['fetch_document'] })],
      refresh: { ok: true, servers: 2 },
    })
    render(<McpServersPanel />)
    fireEvent.click(await screen.findByLabelText('Grants.gov'))
    fireEvent.click(screen.getByLabelText('General'))
    fireEvent.click(screen.getByRole('button', { name: 'Save MCP servers' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledWith({ base_url: ADDRESS, enabled: ['ecfr', 'general', 'nih'] }))
    expect(await screen.findByRole('status')).toHaveTextContent('Saved.')
    expect(screen.queryByLabelText('Grants.gov')).not.toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText('Not saved yet.')).not.toBeInTheDocument())
  })

  it('keeps edits in progress when the servers are checked', async () => {
    mockRefresh.mockResolvedValueOnce({
      ...PAGE, servers: PAGE.servers.map(s => (s.name === 'grants' ? { ...s, status: 'ok', last_error: null, tools: ['grants_gov_search'] } : s)),
      refresh: { ok: true, servers: 5 },
    })
    render(<McpServersPanel />)
    fireEvent.click(await screen.findByLabelText('General'))
    fireEvent.click(screen.getByRole('button', { name: 'Check servers now' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Checked.')
    expect(screen.getByLabelText('General')).toBeChecked()
    expect(details('General')).toHaveTextContent('Will be switched on when you save.')
    expect(details('Grants.gov')).toHaveTextContent('Working.')
  })

  it('checks only the saved address, and warns that a new one starts with everything off', async () => {
    render(<McpServersPanel />)
    await screen.findByLabelText('eCFR')
    fireEvent.change(screen.getByLabelText('MCP address'), { target: { value: 'https://other.example.org/mcp' } })
    expect(screen.getByRole('button', { name: 'Check servers now' })).toBeDisabled()
    expect(screen.getByText(/Saving a different address switches every server off/)).toBeInTheDocument()
    expect(screen.getByLabelText('eCFR')).toBeDisabled()
  })

  it('says when settings were saved but the address could not be read, and when a request fails', async () => {
    mockUpdate.mockResolvedValueOnce({ base_url: 'https://other.example.org/mcp', tool_limit: 50, direct_tool_limit: 12, server_tool_limit: 40, servers: [], refresh: { ok: false, error: 'Could not reach the MCP server: ConnectError' } })
    render(<McpServersPanel />)
    await screen.findByLabelText('eCFR')
    fireEvent.change(screen.getByLabelText('MCP address'), { target: { value: ' https://other.example.org/mcp ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save MCP servers' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Saved, but the address could not be read: Could not reach the MCP server: ConnectError')
    expect(mockUpdate).toHaveBeenCalledWith({ base_url: 'https://other.example.org/mcp', enabled: ['ecfr', 'grants', 'nih'] })
    expect(screen.queryByLabelText('eCFR')).not.toBeInTheDocument()

    mockUpdate.mockRejectedValueOnce(new Error('Admin access required'))
    fireEvent.click(screen.getByRole('button', { name: 'Save MCP servers' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Admin access required')
  })

  it('disconnects without an error when the address is cleared', async () => {
    mockUpdate.mockResolvedValueOnce({ base_url: '', tool_limit: 50, direct_tool_limit: 12, server_tool_limit: 40, servers: [], refresh: { ok: true, servers: 0 } })
    render(<McpServersPanel />)
    await screen.findByLabelText('eCFR')
    fireEvent.change(screen.getByLabelText('MCP address'), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save MCP servers' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Saved. Chat is disconnected from MCP servers.')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Check servers now' })).not.toBeInTheDocument()
  })

  it('reports unsaved edits to the Config tab’s unsaved-changes guard', async () => {
    const report = vi.fn()
    render(<ConfigDraftContext.Provider value={{ names: [], report }}><McpServersPanel /></ConfigDraftContext.Provider>)
    fireEvent.click(await screen.findByLabelText('General'))
    await waitFor(() => expect(report).toHaveBeenLastCalledWith('MCP servers', true))
    fireEvent.click(screen.getByLabelText('General'))
    await waitFor(() => expect(report).toHaveBeenLastCalledWith('MCP servers', false))
  })
})
