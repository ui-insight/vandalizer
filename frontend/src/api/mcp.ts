import { apiFetch } from './client'

/** One server from the deployment's MCP index, as the server last read it. */
export interface McpServerRow {
  name: string
  label: string
  description: string
  institution: string | null
  /** Switched on for chat by an administrator. */
  enabled: boolean
  /** False once the index stops listing it; shown only while it is still switched on. */
  listed: boolean
  /** Why chat cannot use it at all (it needs each person's own key), or null. */
  unavailable_reason: string | null
  /** The Assistant-page capability a person must have on to get this server, or null. */
  needs_capability: string | null
  /** An administrator switched that capability off for everyone, so chat is not given this server. */
  capability_off: boolean
  /** The tools chat can use from it right now; empty unless it is switched on, answering and within the limit. */
  tools: string[]
  /** The tool names the index says the server has. */
  index_tools: string[]
  /** Switched on and answering, but by itself it has more than one conversation can hold, so none are given. */
  over_limit: boolean
  /** Tools chat is not given: ones that can write, or whose name chat already uses. */
  withheld_tools: string[]
  /** How many more tools the server listed than are read from one server; chat cannot be given those. */
  unread_tools: number
  status: 'unknown' | 'ok' | 'down'
  last_checked_at: string | null
  last_error: string | null
}

export interface McpServersPage {
  base_url: string
  /** The most tools one conversation has open at a time. */
  tool_limit: number
  /** With this many tools or fewer in all, chat has them in every message; over it, chat opens a server when a question needs it. */
  direct_tool_limit: number
  /** How many different tools chat can use in all; two servers can list the same one. */
  chat_tool_count: number
  /** Whether chat has them in every message, for a person with nothing switched off. */
  chat_tools_direct: boolean
  /** The most tools read from any one server. */
  server_tool_limit: number
  /** Whether administrators are emailed when a source breaks or recovers. On when absent. */
  alert_email?: boolean
  /** Set while the address itself has stopped answering scheduled checks. */
  index_problem?: string | null
  servers: McpServerRow[]
  /** Present after a save or a check: whether the address could be read. */
  refresh?: { ok: boolean; servers?: number; error?: string }
}

export function getMcpServers() {
  return apiFetch<McpServersPage>('/api/admin/mcp')
}

export function updateMcpServers(data: { base_url?: string; enabled?: string[]; alert_email?: boolean }) {
  return apiFetch<McpServersPage>('/api/admin/mcp', { method: 'PUT', body: JSON.stringify(data) })
}

export function refreshMcpServers() {
  return apiFetch<McpServersPage>('/api/admin/mcp/refresh', { method: 'POST' })
}
