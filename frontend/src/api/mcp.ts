import { apiFetch } from './client'

/** One server from the deployment's MCP index, as the server last read it. */
export interface McpServerRow {
  name: string
  label: string
  description: string
  institution: string | null
  /** Switched on for chat by an administrator. */
  enabled: boolean
  /** Why chat cannot use it at all (it needs each person's own key), or null. */
  unavailable_reason: string | null
  /** The tools chat gets; before the server is switched on, the names its index lists. */
  tools: string[]
  /** Tools chat is not given: ones that can write, or whose name chat already uses. */
  withheld_tools: string[]
  status: 'unknown' | 'ok' | 'down'
  last_checked_at: string | null
  last_error: string | null
}

export interface McpServersPage {
  base_url: string
  servers: McpServerRow[]
  /** Present after a save or a check: whether the address could be read. */
  refresh?: { ok: boolean; servers?: number; error?: string }
}

export function getMcpServers() {
  return apiFetch<McpServersPage>('/api/admin/mcp')
}

export function updateMcpServers(data: { base_url?: string; enabled?: string[] }) {
  return apiFetch<McpServersPage>('/api/admin/mcp', { method: 'PUT', body: JSON.stringify(data) })
}

export function refreshMcpServers() {
  return apiFetch<McpServersPage>('/api/admin/mcp/refresh', { method: 'POST' })
}
