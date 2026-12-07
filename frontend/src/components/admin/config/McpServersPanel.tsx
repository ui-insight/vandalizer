import { useCallback, useEffect, useState } from 'react'
import { Plug } from 'lucide-react'
import { getMcpServers, refreshMcpServers, updateMcpServers } from '../../../api/mcp'
import type { McpServerRow, McpServersPage } from '../../../api/mcp'
import { sectionStyle, sectionHeaderStyle, sectionBodyStyle, labelStyle, inputStyle, checkStyle, hintStyle } from './styles'

// ──────────────────────────────────────────
// MCP servers chat may use
// ──────────────────────────────────────────

// One address (an MCP index such as ui-insight/ai4ra-mcp) and a switch per
// server it lists. Saves through its own endpoint, apart from the page's Save
// button: saving also re-reads the address, and the answer is the new list.

function statusText(server: McpServerRow): { text: string; color: string } {
  if (server.unavailable_reason) return { text: 'Not available', color: '#6b7280' }
  if (!server.enabled) return { text: 'Off', color: '#6b7280' }
  if (server.status === 'ok') return { text: 'Working', color: '#15803d' }
  if (server.status === 'down') return { text: 'Not responding', color: '#b91c1c' }
  return { text: 'Not checked yet', color: '#92400e' }
}

const buttonStyle = {
  padding: '8px 20px', borderRadius: 'var(--ui-radius, 12px)', border: 'none',
  background: '#111827', color: '#fff', fontSize: 13, fontWeight: 600, cursor: 'pointer',
} as const

export function McpServersPanel() {
  const [page, setPage] = useState<McpServersPage | null>(null)
  const [address, setAddress] = useState('')
  const [enabled, setEnabled] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const show = useCallback((next: McpServersPage) => {
    setPage(next)
    setAddress(next.base_url)
    setEnabled(new Set(next.servers.filter(s => s.enabled).map(s => s.name)))
  }, [])

  useEffect(() => {
    let current = true
    getMcpServers()
      .then(next => { if (current) show(next) })
      .catch(e => { if (current) setError(e instanceof Error ? e.message : 'Could not load the MCP servers.') })
    return () => { current = false }
  }, [show])

  const run = async (request: () => Promise<McpServersPage>, done: string) => {
    setBusy(true); setError(null); setNotice(null)
    try {
      const next = await request()
      show(next)
      if (next.refresh && !next.refresh.ok) setError(next.refresh.error || 'The MCP address could not be read.')
      else setNotice(done)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'That did not work. Try again.')
    } finally {
      setBusy(false)
    }
  }

  const toggle = (name: string) => {
    setNotice(null)
    setEnabled(current => {
      const next = new Set(current)
      if (next.has(name)) next.delete(name)
      else next.add(name)
      return next
    })
  }

  const servers = page?.servers ?? []
  const toolCount = servers.filter(s => enabled.has(s.name) && !s.unavailable_reason).reduce((n, s) => n + s.tools.length, 0)

  return (
    <div id="cfg-mcp" style={sectionStyle}>
      <div style={sectionHeaderStyle}>
        <Plug size={18} color="#6b7280" /> MCP servers
      </div>
      <div style={sectionBodyStyle}>
        <label style={labelStyle} htmlFor="mcp-address">MCP address</label>
        <input
          id="mcp-address" type="url" spellCheck={false} value={address}
          onChange={e => { setAddress(e.target.value); setNotice(null) }}
          placeholder="https://mcp.example.edu/mcp/"
          style={{ ...inputStyle, maxWidth: 500 }}
        />
        <div style={hintStyle}>
          The address of an MCP index, such as a deployment of ai4ra-mcp. Chat gets read-only tools from the servers
          you switch on below: regulations, funding opportunities, award records and the like. Chat sends the
          person’s request to these servers when it uses one. Leave the address empty to disconnect.
        </div>

        {servers.length > 0 && (
          <div style={{ marginTop: 20 }}>
            <div style={labelStyle}>Servers chat may use</div>
            <div style={hintStyle}>
              {toolCount} {toolCount === 1 ? 'tool' : 'tools'} from the servers switched on. Chat chooses better
              from a short list, so switch on the ones your office uses.
            </div>
            <ul style={{ listStyle: 'none', margin: '12px 0 0', padding: 0, display: 'flex', flexDirection: 'column', gap: 10 }}>
              {servers.map(server => {
                const status = statusText({ ...server, enabled: enabled.has(server.name) })
                return (
                  <li key={server.name} style={{ display: 'flex', gap: 4, alignItems: 'flex-start' }}>
                    <input
                      id={`mcp-server-${server.name}`} type="checkbox" style={{ ...checkStyle, marginTop: 3 }}
                      checked={enabled.has(server.name) && !server.unavailable_reason}
                      disabled={busy || !!server.unavailable_reason}
                      onChange={() => toggle(server.name)}
                    />
                    <div style={{ minWidth: 0 }}>
                      <label htmlFor={`mcp-server-${server.name}`} style={{ fontSize: 14, fontWeight: 500, color: '#111827' }}>
                        {server.label}
                      </label>
                      <span style={{ fontSize: 12, color: status.color, marginLeft: 8 }}>{status.text}</span>
                      <div style={{ fontSize: 12, color: '#4b5563', lineHeight: 1.5 }}>
                        {server.description}
                        {server.tools.length > 0 && <> {server.tools.length} {server.tools.length === 1 ? 'tool' : 'tools'}.</>}
                      </div>
                      {server.unavailable_reason && (
                        <div style={{ fontSize: 12, color: '#6b7280' }}>{server.unavailable_reason}</div>
                      )}
                      {server.enabled && server.status === 'down' && server.last_error && (
                        <div style={{ fontSize: 12, color: '#b91c1c' }}>{server.last_error}</div>
                      )}
                      {server.withheld_tools.length > 0 && (
                        <div style={{ fontSize: 12, color: '#6b7280' }}>
                          Not given to chat: {server.withheld_tools.join(', ')}.
                        </div>
                      )}
                    </div>
                  </li>
                )
              })}
            </ul>
          </div>
        )}

        <div style={{ marginTop: 20, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 12 }}>
          <button
            type="button" disabled={busy} style={{ ...buttonStyle, opacity: busy ? 0.6 : 1 }}
            onClick={() => run(() => updateMcpServers({ base_url: address.trim(), enabled: [...enabled] }), 'Saved.')}
          >
            {busy ? 'Working...' : 'Save MCP servers'}
          </button>
          {page?.base_url && (
            <button
              type="button" disabled={busy} style={{ textDecoration: 'underline', fontSize: 13 }}
              onClick={() => run(refreshMcpServers, 'Checked.')}
            >
              Check servers now
            </button>
          )}
          {notice && <span role="status" aria-live="polite" style={{ fontSize: 13, color: '#15803d' }}>{notice}</span>}
          {error && <span role="alert" style={{ fontSize: 13, color: '#b91c1c' }}>{error}</span>}
        </div>
      </div>
    </div>
  )
}
