import { apiFetch, errorDetailMessage, rawFetch } from './client'
import { MissingDocumentsError } from './chatErrors'
import type { CardDecision, ChatMessage, UrlAttachment, FileAttachment, PlanTask, StreamChunk, SkillSnapshot } from '../types/chat'

function browserTimeZone(): string | undefined {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined }
  catch { return undefined }
}

export interface ExportMessage {
  role: 'user' | 'assistant'
  content: string
  tools: string[]
  evidence: string
}

export async function exportChat(format: 'html' | 'docx' | 'xlsx', messages: ExportMessage[]): Promise<Blob> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 60_000)
  try {
    const res = await rawFetch('/api/chat/export', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ format, messages }), signal: controller.signal,
    })
    if (!res.ok) {
      const body = await res.json().catch(() => null)
      throw new Error(typeof body?.detail === 'string' ? body.detail : 'Could not export this chat. Try fewer messages or another format.')
    }
    return await res.blob()
  } finally { clearTimeout(timer) }
}

export async function streamChat(
  message: string,
  documentUuids: string[],
  activityId?: string | null,
  onChunk?: (chunk: StreamChunk) => void,
  model?: string,
  knowledgeBaseUuids?: string[],
  includeOnboardingContext?: boolean,
  folderUuids?: string[],
  isFirstSession?: boolean,
  runDemo?: boolean,
  signal?: AbortSignal,
  projectUuid?: string,
  onStarted?: (identity: { conversationUuid: string; activityId: string }) => void,
  skillUuid?: string | null,
  skillVersion?: string,
  retry = false,
  pageApproval?: string,
  cardDecision?: CardDecision,
  browserAvailable = false,
): Promise<{ conversationUuid: string; activityId: string }> {
  const res = await rawFetch('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    signal,
    body: JSON.stringify({
      message,
      client_timezone: browserTimeZone(),
      ...(retry ? { retry: true } : {}),
      ...(pageApproval ? { page_approval: pageApproval } : {}),
      // One click approves one card: name the preview it decides.
      ...(cardDecision && 'approve' in cardDecision ? { approval_for: cardDecision.approve } : {}),
      ...(cardDecision && 'decline' in cardDecision ? { decline_for: cardDecision.decline } : {}),
      ...(skillUuid !== undefined ? { skill_uuid: skillUuid } : {}),
      ...(skillVersion ? { skill_version: skillVersion } : {}),
      document_uuids: documentUuids,
      activity_id: activityId || null,
      // Several knowledge bases can be attached to one turn; retrieval fans
      // out across them server-side.
      knowledge_base_uuids: knowledgeBaseUuids || [],
      ...(model ? { model } : {}),
      ...(includeOnboardingContext ? { include_onboarding_context: true } : {}),
      ...(folderUuids?.length ? { folder_uuids: folderUuids } : {}),
      ...(isFirstSession ? { is_first_session: true } : {}),
      ...(runDemo ? { run_demo: true } : {}),
      ...(projectUuid ? { project_uuid: projectUuid } : {}),
      ...(browserAvailable ? { browser_available: true } : {}),
    }),
  })

  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: 'Chat request failed' }))
    // Structured details ({code, message}), such as a shared Skill awaiting review, carry their text in `message`.
    const message = errorDetailMessage(body?.detail, 'Chat request failed')
    if (res.headers.get('X-Chat-Error') === 'document_missing') {
      throw new MissingDocumentsError(
        message,
        (res.headers.get('X-Missing-Documents') || '').split(',').filter(Boolean),
        res.headers.get('X-Missing-Reason') === 'deleted' ? 'deleted' : 'unavailable',
      )
    }
    throw new Error(message)
  }

  const conversationUuid = res.headers.get('X-Conversation-UUID') || ''
  const returnedActivityId = res.headers.get('X-Activity-ID') || ''
  // Queueing and Stop need the accepted conversation identity before the body ends.
  if (conversationUuid && returnedActivityId) onStarted?.({ conversationUuid, activityId: returnedActivityId })

  const reader = res.body?.getReader()
  if (!reader) throw new Error('No response stream')

  const decoder = new TextDecoder()
  let buffer = ''

  // Watchdog: if the server goes silent for this long mid-stream, stop waiting
  // and surface a recoverable error instead of an indefinite "Thinking…" spinner.
  const IDLE_TIMEOUT_MS = 90_000

  try {
    while (true) {
      let timer: ReturnType<typeof setTimeout> | undefined
      const idle = new Promise<never>((_, reject) => {
        timer = setTimeout(
          () => reject(new Error('The response stalled. Check your connection and try again.')),
          IDLE_TIMEOUT_MS,
        )
      })
      let result: ReadableStreamReadResult<Uint8Array>
      try {
        result = await Promise.race([reader.read(), idle])
      } finally {
        clearTimeout(timer)
      }

      const { done, value } = result
      if (done) break

      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      buffer = lines.pop() || ''

      for (const line of lines) {
        if (!line.trim()) continue
        try {
          const chunk: StreamChunk = JSON.parse(line)
          onChunk?.(chunk)
        } catch {
          // skip malformed lines
        }
      }
    }
  } catch (e) {
    // Release the underlying connection before propagating (timeout or abort).
    reader.cancel().catch(() => {})
    throw e
  }

  // Process remaining buffer
  if (buffer.trim()) {
    try {
      const chunk: StreamChunk = JSON.parse(buffer)
      onChunk?.(chunk)
    } catch {
      // skip
    }
  }

  return { conversationUuid, activityId: returnedActivityId }
}

export function addLink(
  link: string,
  currentActivityId?: string | null,
) {
  return apiFetch<{
    success: boolean
    conversation_uuid: string
    attachment_id: string
    title: string
    content_preview: string
    activity_id: string
    attachment: Record<string, unknown>
  }>('/api/chat/add-link', {
    method: 'POST',
    body: JSON.stringify({
      link,
      current_activity_id: currentActivityId || null,
    }),
  })
}

export async function addDocument(
  files: File[],
  currentActivityId?: string | null,
) {
  const formData = new FormData()
  files.forEach((f) => formData.append('files', f))
  if (currentActivityId) formData.append('current_activity_id', currentActivityId)

  const res = await rawFetch('/api/chat/add-document', {
    method: 'POST',
    body: formData,
  })

  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: 'Upload failed' }))
    throw new Error(body.detail || 'Upload failed')
  }

  return res.json()
}

export function removeDocument(attachmentId: string) {
  return apiFetch<{ success: boolean }>(`/api/chat/remove-document/${attachmentId}`, {
    method: 'DELETE',
  })
}

export function removeLink(attachmentId: string) {
  return apiFetch<{ success: boolean }>(`/api/chat/remove-link/${attachmentId}`, {
    method: 'DELETE',
  })
}

export interface ConversationSummary {
  uuid: string
  title: string
  message_count: number
  created_at: string | null
  updated_at: string | null
}

export function listConversations(limit: number = 50) {
  return apiFetch<ConversationSummary[]>(`/api/chat/conversations?limit=${limit}`)
}

// What a reopened conversation was last asked against, re-authorized by the
// server. A null list was never recorded (older conversations): leave that
// part of the current selection alone. `unavailable` counts items deleted or
// no longer shared since, which are left out.
export interface ChatHistoryScope {
  documents: { uuid: string; title: string }[] | null
  folders: { uuid: string; title: string }[] | null
  knowledge_bases: { uuid: string; title: string }[] | null
  unavailable: number
}

export interface ChatHistory {
  active_skill?: SkillSnapshot | null
  messages: ChatMessage[]
  /** Approval cards still waiting: their previews' tool call ids. */
  pending_approvals?: string[]
  url_attachments: UrlAttachment[]
  file_attachments: FileAttachment[]
  context_mode?: 'full' | 'truncated' | 'compacted'
  context_cutoff_index?: number
  compact_summary?: string | null
  // The conversation's activity, which a follow-up must send to continue it.
  activity_id?: string | null
  scope?: ChatHistoryScope
  active_plan?: PlanTask[] | null
}

export function getHistory(conversationUuid: string) {
  return apiFetch<ChatHistory>(`/api/chat/history/${conversationUuid}`)
}

/** One row of a chat's approval timeline (backend: chat_activity_log). */
export interface ChatActivityEntry {
  id: string
  call_id: string
  action: string
  tool: string
  summary: string
  time: string | null
  decision: 'approved' | 'cancelled' | 'waiting'
  via: 'button' | 'typed' | null
  said?: string
  outcome: 'done' | 'partial' | 'not_run' | 'cancelled' | 'waiting' | 'no_result'
  detail: string
  approvals: number
  runs: number
  repeated: boolean
  preview_id?: string | null
}

export interface ChatActivityLog {
  conversation_uuid: string
  title: string | null
  entries: ChatActivityEntry[]
  waiting: number
  repeated: string[]
}

/** What the user approved in a chat, and what each approval did. */
export function getChatActivity(conversationUuid: string) {
  return apiFetch<ChatActivityLog>(`/api/chat/history/${encodeURIComponent(conversationUuid)}/activity`)
}

/** A Skill's current text; needs_review when it was shared with the user (or
 * edited since they accepted it) and must be accepted before chat uses it. */
export type SkillPreview = SkillSnapshot & { needs_review?: boolean }

export function previewSkill(skillUuid: string) {
  return apiFetch<SkillPreview>(`/api/chat/skills/${encodeURIComponent(skillUuid)}`)
}

/** Accept a shared Skill's instructions at the version the user was shown. */
export function acceptSkill(skillUuid: string, version: string) {
  return apiFetch<SkillPreview>(`/api/chat/skills/${encodeURIComponent(skillUuid)}/accept`, {
    method: 'POST',
    body: JSON.stringify({ version }),
  })
}

export function selectConversationSkill(conversationUuid: string, skillUuid: string | null) {
  return apiFetch<{ active_skill: SkillSnapshot | null }>(`/api/chat/history/${encodeURIComponent(conversationUuid)}/skill`, {
    method: 'PUT',
    body: JSON.stringify({ skill_uuid: skillUuid }),
  })
}

export function deleteHistory(conversationUuid: string) {
  return apiFetch<{ success: boolean }>(`/api/chat/history/${conversationUuid}`, {
    method: 'DELETE',
  })
}

/** Queue a message typed while a turn is streaming (uplift plan Phase 10).
 * The backend folds it into the running turn at its next drain point, or
 * into the next turn if the stream ends first. */
export function queueChatMessage(conversationUuid: string, message: string) {
  return apiFetch<{ success: boolean }>('/api/chat/queue', {
    method: 'POST',
    body: JSON.stringify({ conversation_uuid: conversationUuid, message }),
  })
}

/** Hand the browser extension's answer to the chat tool waiting for it. */
export function postBrowserResult(toolCallId: string, result: Record<string, unknown>) {
  return apiFetch<{ status: string }>('/api/chat/browser-results', {
    method: 'POST',
    body: JSON.stringify({ tool_call_id: toolCallId, result }),
  })
}

/** One cell an ``edit_spreadsheet`` edit changes, or leaves alone but flags. */
export interface SheetEditCell { cell: string; before: string; after: string; kind: string; op?: number; flag?: string }

/** Every cell an ``edit_spreadsheet`` preview's edit changes (the card holds
 * only the first ones). The server makes the edit again and saves nothing. */
export function getSheetEditChanges(request: Record<string, unknown>) {
  return apiFetch<{
    sheet: string
    header_row: number
    total: number
    cells: SheetEditCell[]
    attention: SheetEditCell[]
    attention_omitted: number
    operations: { summary: string; cells: number }[]
  }>('/api/chat/sheet-edit/changes', { method: 'POST', body: JSON.stringify(request) })
}

/** Record that the user pressed Stop, so the server saves the turn as stopped
 * (activity canceled) instead of as a dropped connection. */
export function stopChatTurn(conversationUuid: string) {
  return apiFetch<{ success: boolean }>('/api/chat/stop', {
    method: 'POST',
    body: JSON.stringify({ conversation_uuid: conversationUuid }),
  })
}

export function truncateContext(conversationUuid: string, cutoffIndex?: number) {
  return apiFetch<{ success: boolean; context_mode: string; context_cutoff_index: number }>(
    '/api/chat/truncate',
    {
      method: 'POST',
      body: JSON.stringify({
        conversation_uuid: conversationUuid,
        ...(cutoffIndex != null ? { cutoff_index: cutoffIndex } : {}),
      }),
    },
  )
}

export function compactContext(conversationUuid: string) {
  return apiFetch<{ success: boolean; context_mode: string; context_cutoff_index: number; summary: string }>(
    '/api/chat/compact',
    {
      method: 'POST',
      body: JSON.stringify({ conversation_uuid: conversationUuid }),
    },
  )
}

export function clearContext(conversationUuid: string) {
  return apiFetch<{ success: boolean; context_mode: string; context_cutoff_index: number }>(
    '/api/chat/clear-context',
    {
      method: 'POST',
      body: JSON.stringify({ conversation_uuid: conversationUuid }),
    },
  )
}

export interface MemoryItem {
  title: string
  count: number
  last_used: string
}

export interface UserMemoryResponse {
  extractions: MemoryItem[]
  workflows: MemoryItem[]
  kbs: MemoryItem[]
  /** Memory is turned off for this team: nothing recorded, nothing in the prompt. */
  paused?: boolean
}

export function getUserMemory() {
  return apiFetch<UserMemoryResponse>('/api/chat/memory')
}

export function setUserMemoryPaused(paused: boolean) {
  return apiFetch<{ paused: boolean }>('/api/chat/memory/paused', {
    method: 'PUT',
    body: JSON.stringify({ paused }),
  })
}

export function clearUserMemory() {
  return apiFetch<{ success: boolean; removed: boolean }>('/api/chat/memory', {
    method: 'DELETE',
  })
}
