import { apiFetch } from './client'

export type EvaluationItemKind = 'workflow' | 'search_set' | 'skill' | 'knowledge_base'
export type EvaluationDocumentMode = 'provided' | 'synthetic' | 'upload'

export interface EvaluationInviteInfo {
  item_name: string
  item_kind: EvaluationItemKind
  item_kind_label: string
  inviter_name: string
  invitee_email: string
  invitee_name: string
  note: string
  document_mode: EvaluationDocumentMode
  document_count: number
  /** What this deployment tells evaluators about their documents; empty when not written. */
  data_statement: string
  /** Past its expiry: only someone who already started can open it, to resume. */
  expired?: boolean
}

export interface OpenedEvaluation {
  evaluation_uuid: string
  conversation_uuid: string
  created: boolean
  started: boolean
  status: 'in_progress' | 'submitted'
  item_name: string
  item_kind: EvaluationItemKind
  document_mode: EvaluationDocumentMode
  documents: { uuid: string; title: string }[]
}

export interface ReportSection { text: string; source: 'evaluator' | 'drafted' }

export interface EvaluationReport {
  current_practice: ReportSection | null
  what_worked: ReportSection | null
  what_was_wrong: ReportSection | null
  corrections: { field: string; produced: string; correct: string }[]
  what_is_missing: ReportSection | null
  verdict: 'useful' | 'needs_fixes' | 'not_useful' | null
  verdict_reason: ReportSection | null
  task_frequency: string
  /** Minutes the last one took them by hand, as they said it. */
  minutes_per_task?: number | null
  suggested_changes: { tag: 'fix' | 'add' | 'cut'; text: string }[]
  open_questions: { text: string; owner: string }[]
}

export interface CatalogEvaluation {
  uuid: string
  evaluator_email: string
  evaluator_name: string
  status: 'in_progress' | 'submitted'
  started_at: string
  updated_at: string
  submitted_at: string | null
  progress_note: string
  conversation_uuid: string
  used_own_documents: boolean
  /** Why the item couldn't run for them; empty when it ran. */
  item_problem: string
  /** Messages the catalog team sent the evaluator about this report. */
  replies: { text: string; by_name: string; sent_at: string; emailed: boolean }[]
  report: EvaluationReport
}

export type EvaluationInviteStatus = 'created' | 'sent' | 'in_progress' | 'submitted' | 'expired' | 'revoked'

export interface EvaluationInvite {
  uuid: string
  item_kind: EvaluationItemKind
  item_ref: string
  item_name: string
  item_version: string | null
  document_mode: EvaluationDocumentMode
  document_count: number
  invitee_email: string
  invitee_name: string
  note: string
  organization_limited: boolean
  /** Started by the evaluator from Explore rather than sent by an admin. */
  self_started?: boolean
  created_at: string
  expires_at: string | null
  revoked_at: string | null
  email_sent_at: string | null
  email_error: string | null
  status: EvaluationInviteStatus
  evaluations: CatalogEvaluation[]
  url?: string
}

export interface CreateEvaluationInviteRequest {
  item_kind: 'workflow' | 'search_set' | 'knowledge_base'
  item_id: string
  invitee_email: string
  invitee_name?: string
  note?: string
  document_mode: EvaluationDocumentMode
  document_uuids: string[]
  expires_in_days?: number
  send_email?: boolean
}

/** Public: shown on the link page before sign-in. */
export async function getEvaluationInvite(token: string): Promise<EvaluationInviteInfo> {
  const res = await fetch(`/api/catalog-evaluations/invite/${encodeURIComponent(token)}`)
  if (!res.ok) {
    throw new Error(res.status === 410
      ? 'This evaluation link has expired or was turned off. Ask the person who sent it for a new one.'
      : 'This evaluation link isn’t valid.')
  }
  return res.json()
}

export function openEvaluation(token: string) {
  return apiFetch<OpenedEvaluation>(`/api/catalog-evaluations/open/${encodeURIComponent(token)}`, { method: 'POST', timeoutMs: 120_000 })
}

/** Try a catalog item and give feedback on it, without an invite. */
export function startOwnEvaluation(itemKind: 'workflow' | 'search_set' | 'knowledge_base', itemId: string) {
  return apiFetch<OpenedEvaluation>('/api/catalog-evaluations/start', {
    method: 'POST', body: JSON.stringify({ item_kind: itemKind, item_id: itemId }), timeoutMs: 120_000,
  })
}

export function listEvaluationInvites(params?: { item_kind?: string; item_ref?: string }) {
  const sp = new URLSearchParams()
  if (params?.item_kind) sp.set('item_kind', params.item_kind)
  if (params?.item_ref) sp.set('item_ref', params.item_ref)
  const qs = sp.toString()
  return apiFetch<EvaluationInvite[]>(`/api/catalog-evaluations/invites${qs ? `?${qs}` : ''}`)
}

export function createEvaluationInvite(body: CreateEvaluationInviteRequest) {
  return apiFetch<EvaluationInvite>('/api/catalog-evaluations/invites', { method: 'POST', body: JSON.stringify(body) })
}

export function resendEvaluationInvite(inviteUuid: string) {
  return apiFetch<{ sent: boolean; email_error: string | null }>(`/api/catalog-evaluations/invites/${encodeURIComponent(inviteUuid)}/resend`, { method: 'POST' })
}

export interface EvaluationSettings { data_statement: string; can_edit: boolean }

export interface InviteDefaults { document_mode: EvaluationDocumentMode | null; documents: { uuid: string; title: string }[] }

export function getInviteDefaults(itemKind: string, itemId: string) {
  const sp = new URLSearchParams({ item_kind: itemKind, item_id: itemId })
  return apiFetch<InviteDefaults>(`/api/catalog-evaluations/invite-defaults?${sp.toString()}`)
}

export interface EvaluationItemSummary {
  item_kind: EvaluationItemKind
  item_ref: string
  item_name: string
  invited: number
  in_progress: number
  submitted: number
  item_problems: number
  verdicts: { useful: number; needs_fixes: number; not_useful: number }
  median_minutes: number | null
  minutes_count: number
  suggested_changes: number
  last_submitted_at: string | null
}

export function listEvaluationSummaries() {
  return apiFetch<EvaluationItemSummary[]>('/api/catalog-evaluations/summary')
}

export function getEvaluationSettings() {
  return apiFetch<EvaluationSettings>('/api/catalog-evaluations/settings')
}

export function saveEvaluationSettings(dataStatement: string) {
  return apiFetch<EvaluationSettings>('/api/catalog-evaluations/settings', { method: 'PUT', body: JSON.stringify({ data_statement: dataStatement }) })
}

export function replyToEvaluator(evaluationUuid: string, text: string) {
  return apiFetch<CatalogEvaluation>(`/api/catalog-evaluations/evaluations/${encodeURIComponent(evaluationUuid)}/reply`, { method: 'POST', body: JSON.stringify({ text }) })
}

export function revokeEvaluationInvite(inviteUuid: string) {
  return apiFetch<EvaluationInvite>(`/api/catalog-evaluations/invites/${encodeURIComponent(inviteUuid)}/revoke`, { method: 'POST' })
}
