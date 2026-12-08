import { useCallback, useContext, useEffect, useState } from 'react'
import { Plug } from 'lucide-react'
import { getMcpServers, refreshMcpServers, updateMcpServers } from '../../../api/mcp'
import type { McpServerRow, McpServersPage } from '../../../api/mcp'
import { ConfigDraftContext } from './configDrafts'
import { sectionStyle, sectionHeaderStyle, sectionBodyStyle, labelStyle, inputStyle, checkStyle, hintStyle } from './styles'

// ──────────────────────────────────────────
// MCP servers chat may use
// ──────────────────────────────────────────

// One address (an MCP index such as ui-insight/ai4ra-mcp) and a switch per
// server it lists. Saves through its own endpoint, apart from the page's Save
// button: saving also re-reads the address, and the answer is the new list.
//
// What a row says about a server (working, how many tools chat has) is always
// the saved state. A switch that has been flipped but not saved says so
// instead of borrowing a status it has not earned.

const count = (n: number) => `${n} ${n === 1 ? 'tool' : 'tools'}`

function status(server: McpServerRow): { text: string; color: string } {
  if (!server.listed) return { text: 'No longer listed', color: '#b91c1c' }
  if (server.unavailable_reason) return { text: 'Not available', color: '#6b7280' }
  if (!server.enabled) return { text: 'Off', color: '#6b7280' }
  if (server.status === 'ok') return { text: 'Working', color: '#15803d' }
  if (server.status === 'down') return { text: 'Not responding', color: '#b91c1c' }
  return { text: 'Not checked yet', color: '#92400e' }
}

function checkedAt(value: string | null): string {
  const date = value ? new Date(value) : null
  return date && !Number.isNaN(date.getTime()) ? ` Checked ${date.toLocaleString()}.` : ''
}

const buttonStyle = {
  padding: '8px 20px', borderRadius: 'var(--ui-radius, 12px)', border: 'none',
  background: '#111827', color: '#fff', fontSize: 13, fontWeight: 600, cursor: 'pointer',
} as const

export function McpServersPanel() {
  const [page, setPage] = useState<McpServersPage | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [address, setAddress] = useState('')
  const [enabled, setEnabled] = useState<string[]>([])
  const [alertEmail, setAlertEmail] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  /** Show the saved state, replacing whatever was being edited. */
  const show = useCallback((next: McpServersPage) => {
    setPage(next)
    setAddress(next.base_url)
    setEnabled(next.servers.filter(s => s.enabled).map(s => s.name).sort())
    setAlertEmail(next.alert_email !== false)
  }, [])

  const load = useCallback(() => {
    setLoadError(null)
    getMcpServers().then(show).catch(e => setLoadError(e instanceof Error ? e.message : 'Could not load the MCP servers.'))
  }, [show])

  useEffect(() => { load() }, [load])

  const save = async () => {
    setBusy(true); setError(null); setNotice(null)
    try {
      const next = await updateMcpServers({
        base_url: address.trim(), enabled, ...(emailChanged ? { alert_email: alertEmail } : {}),
      })
      show(next)
      if (next.refresh && !next.refresh.ok) {
        setError(`Saved, but the address could not be read: ${next.refresh.error || 'no answer'}`)
      } else {
        setNotice(next.base_url ? 'Saved.' : 'Saved. Chat is disconnected from MCP servers.')
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'That did not save. Try again.')
    } finally {
      setBusy(false)
    }
  }

  /** Re-read the saved address. Updates what the rows report; edits in progress stay. */
  const check = async () => {
    setBusy(true); setError(null); setNotice(null)
    try {
      const next = await refreshMcpServers()
      // Another administrator changed the address meanwhile: what was being
      // edited here belongs to the old one, so show what is saved now.
      if (page && next.base_url !== page.base_url) show(next)
      else setPage(next)
      if (next.refresh && !next.refresh.ok) setError(next.refresh.error || 'The MCP address could not be read.')
      else setNotice('Checked.')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'That did not work. Try again.')
    } finally {
      setBusy(false)
    }
  }

  const toggle = (name: string) => {
    setNotice(null)
    setEnabled(current => (current.includes(name) ? current.filter(n => n !== name) : [...current, name].sort()))
  }

  const ready = page !== null
  const servers = page?.servers ?? []
  const given = servers.reduce((n, s) => n + s.tools.length, 0)
  const addressChanged = ready && address.trim() !== page.base_url
  // Unsaved edits, measured against what the server last answered (not a
  // remembered snapshot: the answer to a save can differ from what was sent,
  // as when a new address switches every server off). Reported to the Config
  // tab so leaving with edits in progress asks first, as its other sections do.
  const saved = servers.filter(s => s.enabled).map(s => s.name).sort()
  const emailChanged = ready && alertEmail !== (page.alert_email !== false)
  const dirty = ready && (addressChanged || emailChanged || enabled.join('\n') !== saved.join('\n'))
  const report = useContext(ConfigDraftContext)?.report
  useEffect(() => { report?.('MCP servers', dirty) }, [report, dirty])
  useEffect(() => () => report?.('MCP servers', false), [report])

  return (
    <div id="cfg-mcp" style={sectionStyle}>
      <div style={sectionHeaderStyle}>
        <Plug size={18} color="#6b7280" /> MCP servers
      </div>
      <div style={sectionBodyStyle}>
        {loadError && (
          <div role="alert" style={{ fontSize: 13, color: '#b91c1c', marginBottom: 12 }}>
            The MCP settings could not be loaded: {loadError}{' '}
            <button type="button" onClick={load} style={{ textDecoration: 'underline', fontSize: 13 }}>Try again</button>
          </div>
        )}
        <label style={labelStyle} htmlFor="mcp-address">MCP address</label>
        <input
          id="mcp-address" type="url" spellCheck={false} value={address} disabled={!ready || busy}
          onChange={e => { setAddress(e.target.value); setNotice(null) }}
          placeholder="https://mcp.example.edu/mcp/"
          style={{ ...inputStyle, maxWidth: 500 }}
        />
        <div style={hintStyle}>
          The address of an MCP index, such as a deployment of ai4ra-mcp. Chat gets read-only tools from the servers
          you switch on below: regulations, funding opportunities, award records and the like. Chat sends the
          person’s request to these servers when it uses one. Leave the address empty to disconnect.
        </div>
        {page?.index_problem && !addressChanged && (
          <div role="status" style={{ ...hintStyle, color: '#b91c1c' }}>
            This address has stopped answering scheduled checks ({page.index_problem}). Chat still offers the
            servers it last read, but calls to them may fail.
          </div>
        )}
        {addressChanged && servers.length > 0 && (
          <div style={{ ...hintStyle, color: '#92400e' }}>
            Saving a different address switches every server off. You choose again from the new address’s list.
          </div>
        )}

        {servers.length > 0 && (
          <fieldset style={{ marginTop: 20, border: 'none', padding: 0, minWidth: 0 }} disabled={busy || addressChanged}>
            <legend style={{ ...labelStyle, padding: 0 }}>Servers chat may use</legend>
            <div style={hintStyle}>
              {given <= (page?.direct_tool_limit ?? 0) ? (
                <>Chat can use {count(given)} from these servers now, and has them in every message.</>
              ) : (
                <>
                  Chat can use {count(given)} from these servers now. That is more than it is handed at once, so it
                  is told what each server holds and opens one when a question needs it, with at most{' '}
                  {page?.tool_limit} tools open in a conversation.
                </>
              )}{' '}
              Switch on the ones relevant to your office: chat chooses better from a shorter list.
            </div>
            <ul role="list" style={{ listStyle: 'none', margin: '12px 0 0', padding: 0, display: 'flex', flexDirection: 'column', gap: 10 }}>
              {servers.map(server => {
                const on = enabled.includes(server.name)
                const state = status(server)
                const pending = on !== server.enabled
                const usable = server.listed && !server.unavailable_reason
                const live = server.enabled && server.status === 'ok' && usable && !server.capability_off
                const detailsId = `mcp-server-${server.name}-details`
                return (
                  <li key={server.name} style={{ display: 'flex', gap: 4, alignItems: 'flex-start' }}>
                    <input
                      id={`mcp-server-${server.name}`} type="checkbox" style={{ ...checkStyle, marginTop: 3 }}
                      checked={on}
                      // A server chat cannot use can still be switched off if it was on.
                      disabled={!usable && !on}
                      aria-describedby={detailsId}
                      onChange={() => toggle(server.name)}
                    />
                    <div style={{ minWidth: 0 }}>
                      <label htmlFor={`mcp-server-${server.name}`} style={{ fontSize: 14, fontWeight: 500, color: '#111827' }}>
                        {server.label}
                      </label>
                      {server.institution && <span style={{ fontSize: 12, color: '#6b7280', marginLeft: 8 }}>{server.institution}</span>}
                      <div id={detailsId} style={{ fontSize: 12, color: '#4b5563', lineHeight: 1.5 }}>
                        <span style={{ color: state.color, fontWeight: 500 }}>{state.text}.</span>
                        {pending && <span style={{ color: '#92400e' }}> Will be switched {on ? 'on' : 'off'} when you save.</span>}
                        {server.enabled && usable && checkedAt(server.last_checked_at)}
                        {!server.listed && <> The address no longer lists this server, so chat is not given it. Switch it off, or leave it on if it is expected back.</>}
                        {' '}{server.description}
                        {live && !server.over_limit && <> Chat can use {count(server.tools.length)} from it.</>}
                        {!live && server.index_tools.length > 0 && <> Lists {count(server.index_tools.length)}.</>}
                        {server.over_limit && (
                          <span style={{ color: '#b91c1c' }}>
                            {' '}Not given to chat: by itself it has more tools, or longer tool descriptions, than one
                            conversation can hold.
                          </span>
                        )}
                        {server.unavailable_reason && <> {server.unavailable_reason}</>}
                        {server.needs_capability && !server.capability_off && (
                          <> Only for people who have “{server.needs_capability}” on in their Assistant settings.</>
                        )}
                        {server.capability_off && (
                          <span style={{ color: '#b91c1c' }}>
                            {' '}Not given to chat: “{server.needs_capability}” is switched off for everyone.
                          </span>
                        )}
                        {server.enabled && usable && server.status === 'down' && server.last_error && (
                          <span style={{ color: '#b91c1c' }}> {server.last_error}</span>
                        )}
                        {server.withheld_tools.length > 0 && <> Not given to chat: {server.withheld_tools.join(', ')}.</>}
                        {server.unread_tools > 0 && (
                          <span style={{ color: '#b91c1c' }}>
                            {' '}It lists {server.unread_tools} more than the {page?.server_tool_limit} read from one
                            server; chat cannot use those.
                          </span>
                        )}
                      </div>
                    </div>
                  </li>
                )
              })}
            </ul>
          </fieldset>
        )}

        {page?.base_url && (
          <div style={{ marginTop: 20 }}>
            <label style={{ display: 'flex', alignItems: 'flex-start', gap: 8, fontSize: 14, color: '#111827' }}>
              <input
                type="checkbox" checked={alertEmail} disabled={busy} style={{ marginTop: 3 }}
                onChange={e => { setAlertEmail(e.target.checked); setNotice(null) }}
              />
              <span>Email administrators when a server stops working or recovers</span>
            </label>
            <div style={hintStyle}>
              Servers are checked every ten minutes. A server that fails two checks in a row, leaves the address’s
              list or starts needing a personal key is withheld from chat, and administrators get a notification
              in the bell: once when it breaks, and once after it has passed three checks in a row again.
            </div>
          </div>
        )}

        <div style={{ marginTop: 20, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 12 }}>
          <button
            type="button" disabled={!ready || busy} onClick={save}
            style={{ ...buttonStyle, opacity: !ready || busy ? 0.6 : 1, cursor: !ready || busy ? 'default' : 'pointer' }}
          >
            {busy ? 'Working...' : 'Save MCP servers'}
          </button>
          {page?.base_url && (
            <button
              type="button" disabled={busy || addressChanged} onClick={check}
              title={addressChanged ? 'Save the new address first' : undefined}
              style={{ textDecoration: 'underline', fontSize: 13, opacity: busy || addressChanged ? 0.5 : 1 }}
            >
              Check servers now
            </button>
          )}
          {dirty && !busy && <span style={{ fontSize: 13, color: '#92400e' }}>Not saved yet.</span>}
          {notice && <span role="status" aria-live="polite" style={{ fontSize: 13, color: '#15803d' }}>{notice}</span>}
          {error && <span role="alert" style={{ fontSize: 13, color: '#b91c1c' }}>{error}</span>}
        </div>
      </div>
    </div>
  )
}
