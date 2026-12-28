import { apiFetch } from './client'

export type EvaluationItemKind = 'workflow' | 'search_set' | 'skill' | 'knowledge_base'
export type EvaluationDocumentMode = 'provided' | 'synthetic' | 'upload' | 'none'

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
  /** A debrief: what chat said the item produced in the person's own chat. Chat's account, not a record. */
  prior_run_note?: string
  /** The person was told the catalog team can read this conversation before it began. */
  transcript_notice?: boolean
  /** They chose to be named on the item, and how. */
  credit_opt_in?: boolean
  credit_label?: string
  /** An admin or examiner took their name off the item. */
  credit_removed?: boolean
  /** Messages the catalog team sent the evaluator about this report. */
  replies: { text: string; by_name: string; sent_at: string; emailed: boolean }[]
  /** What the catalog team did about each change the report asked for. A change with none is still open. */
  followups?: ChangeFollowup[]
  report: EvaluationReport
}

export interface ChangeFollowup {
  /** Position in `report.suggested_changes`. */
  index: number
  change_text: string
  status: 'done' | 'declined'
  note: string
  by_name: string
  at: string
}

export type ChangeFollowupStatus = 'open' | 'done' | 'declined'

export function setChangeFollowup(evaluationUuid: string, index: number, status: ChangeFollowupStatus, note: string) {
  return apiFetch<CatalogEvaluation>(
    `/api/catalog-evaluations/evaluations/${encodeURIComponent(evaluationUuid)}/changes/${index}`,
    { method: 'PUT', body: JSON.stringify({ status, note }) },
  )
}

export interface EvaluationTranscript {
  evaluation_uuid: string
  item_name: string
  evaluator_name: string
  prior_run_note: string
  truncated: boolean
  /** What was said, and the names of the steps chat ran. Not what the steps returned. */
  messages: { role: 'user' | 'assistant'; text: string; steps: string[]; at: string | null }[]
}

/** A debrief's conversation, read-only. The server records each open in the audit log. */
export function getEvaluationTranscript(evaluationUuid: string) {
  return apiFetch<EvaluationTranscript>(`/api/catalog-evaluations/evaluations/${encodeURIComponent(evaluationUuid)}/transcript`)
}

export interface EvaluationItemSummary {
  item_kind: EvaluationItemKind
  item_ref: string
  item_name: string
  in_progress: number
  submitted: number
  item_problems: number
  verdicts: { useful: number; needs_fixes: number; not_useful: number }
  changes: { asked: number; done: number; declined: number; open: number }
  last_submitted_at: string | null
  copies_kept: number
  copies_working: number
  /** Copies people kept of the sample. The team is shown, never the person. */
  copies: { name: string; scope: 'personal' | 'team'; team_name: string; works: boolean; marked_at: string | null; created_at: string; from_evaluation: boolean }[]
}

export function listEvaluationSummaries() {
  return apiFetch<EvaluationItemSummary[]>('/api/catalog-evaluations/summary')
}

export type EvaluationInviteStatus = 'created' | 'sent' | 'in_progress' | 'submitted' | 'expired' | 'revoked' | 'open'
/** 'person': emailed to one address. 'everyone': an evaluation request on everyone's Home.
 *  'debrief': started by people from their own chats after using the item there. */
export type EvaluationAudience = 'person' | 'everyone' | 'debrief'

export interface EvaluationInvite {
  uuid: string
  item_kind: EvaluationItemKind
  item_ref: string
  item_name: string
  item_version: string | null
  document_mode: EvaluationDocumentMode
  document_count: number
  audience: EvaluationAudience
  invitee_email: string
  invitee_name: string
  note: string
  organization_limited: boolean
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

/** A catalog item offered on Home for anyone to try and give feedback on. */
export interface HomeEvaluationRequest {
  uuid: string
  item_name: string
  item_kind: EvaluationItemKind
  item_kind_label: string
  description: string
  note: string
  document_mode: EvaluationDocumentMode
  created_at: string
  updated_at?: string | null
  /** Where the signed-in person is on it. */
  status: 'not_started' | 'in_progress' | 'submitted'
  conversation_uuid: string | null
}

export const HOME_EVALUATION_REQUESTS_KEY = ['home-evaluation-requests'] as const

export interface CreateEvaluationRequestBody {
  item_kind: 'workflow' | 'search_set' | 'knowledge_base'
  item_id: string
  note?: string
  document_mode: EvaluationDocumentMode
  document_uuids?: string[]
}

export function createEvaluationRequest(body: CreateEvaluationRequestBody) {
  return apiFetch<EvaluationInvite>('/api/catalog-evaluations/requests', { method: 'POST', body: JSON.stringify(body) })
}

export function listHomeEvaluationRequests() {
  return apiFetch<HomeEvaluationRequest[]>('/api/catalog-evaluations/requests/home')
}

export function openEvaluationRequest(requestUuid: string) {
  return apiFetch<OpenedEvaluation>(`/api/catalog-evaluations/requests/${encodeURIComponent(requestUuid)}/open`, { method: 'POST', timeoutMs: 120_000 })
}

/** Start or resume the signed-in person's debrief of a sample they used in their own chat. */
export function openSampleDebrief(body: {
  item_kind: EvaluationItemKind; item_ref: string; document_uuids?: string[]; what_it_produced?: string
}) {
  return apiFetch<OpenedEvaluation>('/api/catalog-evaluations/debrief', { method: 'POST', body: JSON.stringify(body), timeoutMs: 120_000 })
}

/** The evaluator's choice to be named: whether it is on, how they would appear, and whether the catalog team removed it. */
export interface EvaluationCredit { credit_opt_in: boolean; credit_label: string; credit_as: string; credit_removed: boolean }

/** The choice as it stands now. A card keeps the answer it was made with; this is the saved one. */
export function getEvaluationCredit(evaluationUuid: string) {
  return apiFetch<EvaluationCredit>(`/api/catalog-evaluations/mine/${encodeURIComponent(evaluationUuid)}/credit`)
}

/** An admin or examiner takes an evaluator's name off the item. */
export function removeEvaluationCredit(evaluationUuid: string) {
  return apiFetch<CatalogEvaluation>(`/api/catalog-evaluations/evaluations/${encodeURIComponent(evaluationUuid)}/credit`, { method: 'DELETE' })
}

/** The evaluator's own choice to be named on the item they reported on. */
export function setEvaluationCredit(evaluationUuid: string, showName: boolean) {
  return apiFetch<EvaluationCredit>(
    `/api/catalog-evaluations/mine/${encodeURIComponent(evaluationUuid)}/credit`,
    { method: 'PUT', body: JSON.stringify({ show_name: showName }) },
  )
}
