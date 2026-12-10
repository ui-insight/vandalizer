import { apiFetch } from './client'

// Telemetry opt-in (installation-wide; global admin)

export interface TelemetryOptInStatus {
  effective_enabled: boolean
  decided: boolean
  organization: string
  show_banner: boolean
}

export function getTelemetryOptIn() {
  return apiFetch<TelemetryOptInStatus>('/api/admin/telemetry/optin')
}

export function setTelemetryOptIn(body: { enabled: boolean; organization?: string; contact_email?: string }) {
  return apiFetch<TelemetryOptInStatus>('/api/admin/telemetry/optin', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

// Fleet telemetry analytics (collector instance only)

export interface NamedDeployment {
  organization: string
  version: string
  environment: string
  last_seen: string
  active: boolean
}

export interface TelemetryAnalytics {
  total_instances: number
  active_instances_30d: number
  named_instances: number
  anonymous_instances: number
  by_version: Record<string, number>
  by_environment: Record<string, number>
  users_buckets: Record<string, number>
  named_deployments: NamedDeployment[]
}

export function getTelemetryAnalytics() {
  return apiFetch<TelemetryAnalytics>('/api/telemetry/analytics')
}

// Version / update check

export interface VersionStatus {
  current: string
  latest: string | null
  update_available: boolean
  released_at: string | null
  release_url: string | null
  check_disabled: boolean
}

export function getVersionStatus() {
  return apiFetch<VersionStatus>('/api/admin/system/version')
}

// Verified-catalog upgrade

export interface CatalogJob {
  state: 'running' | 'completed' | 'failed'
  target_version: string
  started_at?: string
  finished_at?: string
  by?: string
  prune?: boolean
  message?: string
  summary?: {
    created: number
    updated: number
    retired: number
    retired_items?: CatalogItem[]
  }
}

export interface CatalogStatus {
  applied_version: string | null
  bundled_version: string
  update_available: boolean
  job: CatalogJob | null
}

export interface CatalogItem {
  type: string
  label: string
  seed_id: string
  name: string
  id?: string
}

export interface CatalogPreview extends CatalogStatus {
  counts: { new: number; refreshed: number; retiring: number }
  new: CatalogItem[]
  retiring: CatalogItem[]
}

export function getCatalogStatus() {
  return apiFetch<CatalogStatus>('/api/admin/catalog/status')
}

export function getCatalogPreview() {
  return apiFetch<CatalogPreview>('/api/admin/catalog/preview')
}

export function applyCatalogUpgrade(prune: boolean) {
  return apiFetch<{ status: string; target_version: string; prune: boolean }>(
    '/api/admin/catalog/upgrade',
    { method: 'POST', body: JSON.stringify({ prune }) },
  )
}

// Usage

export interface UsageStats {
  period_start?: string | null
  period_end?: string | null
  conversations: number
  search_runs: number
  workflows_started: number
  workflows_completed: number
  workflows_failed: number
  tokens_in: number
  tokens_out: number
  active_users: number
  active_teams: number
}

export function getUsageStats(days: number = 30) {
  return apiFetch<UsageStats>(`/api/admin/usage?days=${days}`)
}

// Timeseries

export interface TimeseriesDayItem {
  date: string
  conversations: number
  search_runs: number
  workflows_started: number
  workflows_completed: number
  workflows_failed: number
  tokens_in: number
  tokens_out: number
  active_users: number
}

export interface TimeseriesResponse {
  days: TimeseriesDayItem[]
  previous_period: UsageStats
}

export function getUsageTimeseries(days: number = 30) {
  return apiFetch<TimeseriesResponse>(`/api/admin/usage/timeseries?days=${days}`)
}

// Users

export interface UserLeaderboardItem {
  user_id: string
  name: string | null
  email: string | null
  is_admin: boolean
  is_staff: boolean
  is_examiner: boolean
  tokens_total: number
  workflows_run: number
  conversations: number
  last_active: string | null
}

export interface UserLeaderboardResponse {
  items: UserLeaderboardItem[]
  total: number
  capped: boolean
}

export function getUserLeaderboard(days?: number, limit: number = 500, offset = 0) {
  const params = new URLSearchParams()
  if (days) params.set('days', String(days))
  params.set('limit', String(limit))
  params.set('offset', String(offset))
  return apiFetch<UserLeaderboardResponse>(`/api/admin/users?${params.toString()}`)
}

// Teams

export interface TeamLeaderboardItem {
  team_id: string
  name: string
  uuid: string
  tokens_total: number
  workflows_completed: number
  active_users: number
  member_count: number
  avg_latency_ms: number | null
}

export interface TeamLeaderboardResponse {
  items: TeamLeaderboardItem[]
  total: number
  capped: boolean
}

export function getTeamLeaderboard(days?: number, limit: number = 500, offset = 0) {
  const params = new URLSearchParams()
  if (days) params.set('days', String(days))
  params.set('limit', String(limit))
  params.set('offset', String(offset))
  return apiFetch<TeamLeaderboardResponse>(`/api/admin/teams?${params.toString()}`)
}

// Team Detail

export interface TeamDetailMember {
  user_id: string
  name: string | null
  email: string | null
  role: string
  tokens_total: number
  workflows_run: number
  conversations: number
  last_active: string | null
}

export interface TeamDetailResponse {
  team_id: string
  name: string
  uuid: string
  tokens_in: number
  tokens_out: number
  workflows_started: number
  workflows_completed: number
  workflows_failed: number
  conversations: number
  active_users: number
  document_count: number
  timeseries: TimeseriesDayItem[]
  previous_period: UsageStats
  members: TeamDetailMember[]
  recent_workflows: WorkflowEventItem[]
}

export function getTeamDetail(teamId: string, days: number = 30) {
  return apiFetch<TeamDetailResponse>(`/api/admin/teams/${teamId}/detail?days=${days}`)
}

// User Detail

export interface UserDetailResponse {
  user_id: string
  name: string | null
  email: string | null
  is_admin: boolean
  is_staff: boolean
  is_examiner: boolean
  /** A trial account that hasn't confirmed its email: AI features stay off until it does. */
  email_unverified?: boolean
  tokens_in: number
  tokens_out: number
  workflows_started: number
  workflows_completed: number
  workflows_failed: number
  conversations: number
  document_count: number
  timeseries: TimeseriesDayItem[]
  previous_period: UsageStats
  recent_workflows: WorkflowEventItem[]
}

export function getUserDetail(userId: string, days: number = 30) {
  return apiFetch<UserDetailResponse>(`/api/admin/users/${encodeURIComponent(userId)}/detail?days=${days}`)
}

// User Activity History (combined audit trail + activity telemetry)

export interface UserHistoryItem {
  timestamp: string | null
  source: 'audit' | 'activity'
  action: string
  title: string | null
  resource_type: string | null
  resource_id: string | null
  status: string | null
  ip_address: string | null
  detail: Record<string, unknown>
}

export interface UserHistoryResponse {
  items: UserHistoryItem[]
  total: number
  capped: boolean
}

export function getUserHistory(userId: string, days: number = 90, skip: number = 0, limit: number = 50) {
  return apiFetch<UserHistoryResponse>(
    `/api/admin/users/${encodeURIComponent(userId)}/history?days=${days}&skip=${skip}&limit=${limit}`,
  )
}

// Workflows

export interface WorkflowEventItem {
  id: string
  status: string
  title: string | null
  user_id: string
  user_name: string | null
  user_email: string | null
  team_id: string | null
  team_name: string | null
  started_at: string | null
  finished_at: string | null
  duration_ms: number | null
  tokens_in: number
  tokens_out: number
  steps_completed: number
  steps_total: number
  error: string | null
}

export interface WorkflowSummaryStats {
  total: number
  completed: number
  failed: number
  running: number
  success_rate: number
  avg_duration_ms: number | null
  total_tokens: number
}

export interface PaginatedWorkflows {
  items: WorkflowEventItem[]
  total: number
  page: number
  pages: number
  summary: WorkflowSummaryStats | null
}

export function getWorkflowEvents(page: number = 1, status?: string, search?: string, period?: { from?: string; until?: string }) {
  let url = `/api/admin/workflows?page=${page}&per_page=50`
  if (status) url += `&status=${encodeURIComponent(status)}`
  if (search) url += `&search=${encodeURIComponent(search)}`
  if (period?.from) url += `&started_after=${encodeURIComponent(period.from)}`
  if (period?.until) url += `&started_before=${encodeURIComponent(period.until)}`
  return apiFetch<PaginatedWorkflows>(url)
}

// Config

export interface CompliancePolicyConfig {
  enabled: boolean
  check_on_upload: boolean
  rules: string
  chunk_size?: number
  chunk_overlap?: number
}

/** Request/response contract the configured OCR endpoint speaks.
 *  `raw` — POST a file, the response body is the text.
 *  `docling` — docling-serve's convert API (multipart `files` + options, JSON reply). */
export type OcrProvider = 'raw' | 'docling'

export interface SystemConfigData {
  extraction_config: Record<string, unknown>
  quality_config: Record<string, unknown>
  auth_methods: string[]
  oauth_providers: Record<string, unknown>[]
  available_models: { id: string; name: string; tag: string; external: boolean; thinking: boolean; endpoint?: string; api_protocol?: string; api_key?: string; speed?: string; tier?: string; privacy?: string; supports_structured?: boolean; multimodal?: boolean; supports_pdf?: boolean; context_window?: number | null; context_window_source?: ContextWindowSource | null; context_window_status?: ContextWindowStatus; request_timeout_seconds?: number | null; response_reserve_tokens?: number | null; temperature?: number | null }[]
  default_model: string
  long_document_model?: string
  /** The model that grades every validation run; empty = the default model. */
  validation_judge_model?: string
  ocr_endpoint: string
  ocr_api_key: string
  web_search_endpoint: string
  web_search_api_key: string
  web_search_provider: string
  ocr_provider: OcrProvider
  ocr_options: Record<string, unknown>
  ocr_async: boolean
  ocr_timeout_seconds: number
  llm_endpoint: string
  highlight_color: string
  ui_radius: string
  default_team_id: string
  compliance_config: CompliancePolicyConfig
  retention_config: Record<string, unknown>
  /** Exact hostnames outbound steps may reach although they resolve to a private address. */
  outbound_url_allowed_hosts: string[]
  /** Read-only: the operator's OUTBOUND_URL_ALLOWED_HOSTS, merged with the list above. */
  outbound_url_env_allowed_hosts?: string[]
  /** Domains chat's browser tools may use (subdomains included); empty means no limit. */
  browser_allowed_domains?: string[]
  /** Sites whose links a workflow file's evaluation notes may show. */
  evaluation_link_hosts?: string[]
  external_evaluations_off?: boolean
}

export function getSystemConfig() {
  return apiFetch<SystemConfigData>('/api/admin/config')
}

export function updateSystemConfig(data: { extraction_config?: Record<string, unknown>; quality_config?: Record<string, unknown>; retention_config?: Record<string, unknown>; ocr_endpoint?: string; ocr_api_key?: string; web_search_endpoint?: string; web_search_api_key?: string; web_search_provider?: string; ocr_provider?: OcrProvider; ocr_options?: Record<string, unknown>; ocr_async?: boolean; ocr_timeout_seconds?: number; llm_endpoint?: string; default_team_id?: string; support_contacts?: { user_id: string; email: string; name: string }[]; outbound_url_allowed_hosts?: string[]; browser_allowed_domains?: string[]; evaluation_link_hosts?: string[]; external_evaluations_off?: boolean }) {
  return apiFetch<{ status: string }>('/api/admin/config', { method: 'PUT', body: JSON.stringify(data) })
}

export function getCompliancePolicyConfig() {
  return apiFetch<CompliancePolicyConfig>('/api/admin/config/compliance')
}

export function updateCompliancePolicyConfig(data: Partial<CompliancePolicyConfig>) {
  return apiFetch<CompliancePolicyConfig>('/api/admin/config/compliance', { method: 'PUT', body: JSON.stringify(data) })
}

// Admin Team Management

export interface AdminTeamItem {
  team_id: string
  uuid: string
  name: string
  owner_user_id: string
  member_count: number
  is_default: boolean
}

export interface AdminTeamListResponse {
  items: AdminTeamItem[]
  total: number
  capped: boolean
}

export interface IsolatedUserItem {
  user_id: string
  name: string | null
  email: string | null
}

export interface IsolatedUsersResponse {
  items: IsolatedUserItem[]
  total: number
  capped: boolean
}

export function adminListAllTeams(limit: number = 500, offset = 0, q = '') {
  return apiFetch<AdminTeamListResponse>(`/api/admin/teams/all?limit=${limit}&offset=${offset}&q=${encodeURIComponent(q)}`)
}

export function adminCreateTeam(name: string) {
  return apiFetch<AdminTeamItem>('/api/admin/teams/create', { method: 'POST', body: JSON.stringify({ name }) })
}

export function adminAddUserToTeam(teamUuid: string, userId: string, role: string = 'member') {
  return apiFetch<{ ok: boolean }>(`/api/admin/teams/${teamUuid}/members`, {
    method: 'POST',
    body: JSON.stringify({ user_id: userId, role }),
  })
}

export function adminRemoveUserFromTeam(teamUuid: string, userId: string) {
  return apiFetch<{ ok: boolean }>(`/api/admin/teams/${teamUuid}/members/${encodeURIComponent(userId)}`, { method: 'DELETE' })
}

export function getIsolatedUsers(limit: number = 500, offset = 0) {
  return apiFetch<IsolatedUsersResponse>(`/api/admin/users/isolated?limit=${limit}&offset=${offset}`)
}

export function updateUserRoles(userId: string, roles: { is_admin?: boolean; is_staff?: boolean; is_examiner?: boolean }) {
  return apiFetch<{ ok: boolean }>(`/api/admin/users/${encodeURIComponent(userId)}/roles`, {
    method: 'PUT',
    body: JSON.stringify(roles),
  })
}

/** Confirm a trial user's email address on their behalf, switching AI features on. */
export function markUserEmailVerified(userId: string) {
  return apiFetch<{ ok: boolean; email_unverified: boolean }>(
    `/api/admin/users/${encodeURIComponent(userId)}/verify-email`,
    { method: 'POST' },
  )
}

// Models

/** Where a model's context window came from. */
export type ContextWindowSource = 'detected' | 'entered'
/** Whether a saved model's context window is known (computed by the server).
 *  "unconfirmed" is a value with no recorded source, which is what the model
 *  form's old 128,000 placeholder saved; "missing" means no value at all. */
export type ContextWindowStatus = ContextWindowSource | 'unconfirmed' | 'missing'

export type ModelFormData = {
  name: string
  tag: string
  external?: boolean
  thinking?: boolean
  endpoint?: string
  api_protocol?: string
  api_key?: string
  speed?: string
  tier?: string
  privacy?: string
  supports_structured?: boolean
  multimodal?: boolean
  supports_pdf?: boolean
  context_window?: number
  context_window_source?: ContextWindowSource | ''
  request_timeout_seconds?: number | null
  response_reserve_tokens?: number | null
  temperature?: number | null
}

export function addModel(data: ModelFormData) {
  return apiFetch<{ status: string; models: SystemConfigData['available_models']; default_model?: string }>('/api/admin/config/models', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export function updateModel(modelId: string, data: ModelFormData) {
  return apiFetch<{ status: string; models: SystemConfigData['available_models'] }>(`/api/admin/config/models/${encodeURIComponent(modelId)}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
}

export type ProbeModelResult = {
  context_window: number | null
  source: string
  detail: string | null
  raw: Record<string, unknown> | null
}

export function probeModel(data: {
  name: string
  endpoint?: string
  api_protocol?: string
  api_key?: string
  existing_model_id?: string | null
}) {
  return apiFetch<ProbeModelResult>('/api/admin/config/probe-model', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

/** Probe a saved model's endpoint and record the window it reports. A window
 *  an admin entered is only replaced with force. */
export function probeSavedModelContextWindow(modelId: string, force = false) {
  return apiFetch<{
    probe: ProbeModelResult
    applied: boolean
    entered_differs: boolean
    models: SystemConfigData['available_models']
  }>(`/api/admin/config/models/${encodeURIComponent(modelId)}/context-window/probe`, {
    method: 'POST',
    body: JSON.stringify({ force }),
  })
}

export function deleteModel(modelId: string) {
  return apiFetch<{ status: string; default_model?: string }>(`/api/admin/config/models/${encodeURIComponent(modelId)}`, { method: 'DELETE' })
}

export function setLongDocumentModel(name: string) {
  return apiFetch<{ status: string; long_document_model: string }>('/api/admin/config/models/long-document', {
    method: 'PUT',
    body: JSON.stringify({ name }),
  })
}

/** Choose the model that grades every validation run ('' = the default model). */
export function setValidationJudgeModel(name: string) {
  return apiFetch<{ status: string; validation_judge_model: string }>('/api/admin/config/models/validation-judge', {
    method: 'PUT',
    body: JSON.stringify({ name }),
  })
}

export function setDefaultModel(name: string) {
  return apiFetch<{ status: string; default_model: string }>('/api/admin/config/models/default', {
    method: 'PUT',
    body: JSON.stringify({ name }),
  })
}

// Test connectivity

// The result of converting a generated one-page PDF through the OCR service.
// Not a reachability ping: the probe this replaced reported any HTTP response
// as success, which is how two dead OCR services sat behind a green badge for
// a month while every scanned upload failed.
export type OcrTestResult = {
  ok: boolean
  summary: string
  endpoint: string
  provider: string
  convert_url: string
  checks: ModelCheck[]
  latency_ms?: number
  status_code?: number | null
  chars?: number
  sample?: string
  error?: ModelDiagnosticError | null
}

export function testOcr(data: { ocr_endpoint: string; ocr_api_key: string; ocr_provider?: OcrProvider }) {
  return apiFetch<OcrTestResult>('/api/admin/config/test-ocr', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export function testWebSearch(data: { web_search_provider: string; web_search_endpoint: string; web_search_api_key: string }) {
  return apiFetch<{ status: string; result_count: number; message: string }>('/api/admin/config/test-web-search', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export type ModelCheck = { label: string; ok: boolean; detail: string }

export type ModelDiagnosticError = {
  category: string
  title: string
  why: string
  fix: string
  raw: string
}

export type ModelTestResult = {
  ok: boolean
  model?: string
  tag?: string
  protocol?: string
  endpoint?: string
  checks: ModelCheck[]
  latency_ms?: number
  tokens?: { request: number | null; response: number | null; total: number | null } | null
  response_preview?: string
  error?: ModelDiagnosticError | null
  summary: string
}

export function testModel(modelId: string) {
  return apiFetch<ModelTestResult>(`/api/admin/config/test-model/${encodeURIComponent(modelId)}`, { method: 'POST' })
}

// System readiness — the admin setup checklist

export type ReadinessSeverity = 'blocker' | 'recommended' | 'optional'
export type ReadinessStatus = 'missing' | 'incomplete' | 'configured' | 'broken'

export type ReadinessItem = {
  key: string
  title: string
  severity: ReadinessSeverity
  status: ReadinessStatus
  summary: string
  unlocks: string
  action_label: string
  action_target: string
}

export type ReadinessReport = {
  ready: boolean
  blockers_remaining: number
  items: ReadinessItem[]
}

/** ``viewedFrom`` (the page's origin) is checked against the address links use. */
export function getReadiness(viewedFrom = typeof window !== 'undefined' ? window.location.origin : '') {
  const query = viewedFrom ? `?viewed_from=${encodeURIComponent(viewedFrom)}` : ''
  return apiFetch<ReadinessReport>(`/api/admin/readiness${query}`)
}

// Live-probes the OCR service and returns the checklist's OCR row as it stands
// once the verdict is in. Split from getReadiness because a real conversion
// takes seconds and the checklist has to render on page load; the UI fetches
// this afterwards and upgrades the row in place.
export function probeOcrReadiness() {
  return apiFetch<{ item: ReadinessItem | null; probe: OcrTestResult }>('/api/admin/readiness/ocr')
}

export type TestPromptResult = {
  ok: boolean
  request: { model: string; system_prompt: string; user_prompt: string }
  response_text: string
  latency_ms: number
  tokens?: { request: number | null; response: number | null; total: number | null }
  error?: string
}

export function testPrompt(data: { model_name: string; system_prompt: string; user_prompt: string }) {
  return apiFetch<TestPromptResult>('/api/admin/config/test-prompt', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

// Auth

export function addOAuthProvider(data: Record<string, unknown>) {
  return apiFetch<{ status: string }>('/api/admin/config/auth/providers', { method: 'POST', body: JSON.stringify(data) })
}

export function updateOAuthProvider(providerId: string, data: Record<string, unknown>) {
  return apiFetch<{ status: string }>(`/api/admin/config/auth/providers/${encodeURIComponent(providerId)}`, { method: 'PUT', body: JSON.stringify(data) })
}

export function deleteOAuthProvider(providerId: string) {
  return apiFetch<{ status: string }>(`/api/admin/config/auth/providers/${encodeURIComponent(providerId)}`, { method: 'DELETE' })
}

export function updateAuthMethods(methods: string[]) {
  return apiFetch<{ status: string }>('/api/admin/config/auth/methods', { method: 'PUT', body: JSON.stringify({ methods }) })
}

export interface SamlIdpFields {
  idp_entity_id: string
  idp_sso_url: string
  idp_x509_cert: string
}

/** Parse an IdP's SAML metadata (from a URL or pasted XML) into the SAML fields. */
export function parseSamlMetadata(data: { metadata_url?: string; metadata_xml?: string }) {
  return apiFetch<SamlIdpFields>('/api/admin/config/auth/saml/parse-metadata', { method: 'POST', body: JSON.stringify(data) })
}

// Quality

export interface QualitySummary {
  avg_score: number
  total_runs: number
  items_validated: number
  total_verified: number
  items_below_threshold: number
}

export interface QualityTimelinePoint {
  date: string
  avg_score: number
  run_count: number
  items_validated: number
}

export interface RegressionItemResult {
  item_id: string
  kind: string
  name: string
  score: number | null
  grade: string | null
  prev_score: number | null
  delta: number | null
  status: string
}

export interface RegressionSuiteRunSummary {
  run_uuid: string
  status: 'running' | 'completed' | 'failed'
  model: string | null
  total_items: number
  completed_items: number
  succeeded: number
  failed: number
  mean_score: number | null
  error: string | null
  started_at: string | null
  finished_at: string | null
}

export interface RegressionSuiteRunDetail extends RegressionSuiteRunSummary {
  results: RegressionItemResult[]
}

export function getQualitySummary() {
  return apiFetch<QualitySummary>('/api/admin/quality/summary')
}

export interface ModelQualityRow {
  model: string | null
  run_count: number
  items_validated: number
  avg_score: number
  kinds: Record<string, { run_count: number; avg_score: number }>
  last_run_at: string | null
}

export function getQualityByModel(days = 90) {
  return apiFetch<{ models: ModelQualityRow[] }>(`/api/admin/quality/by-model?days=${days}`)
}

export function getQualityTimeline(days = 90, itemKind?: string) {
  let url = `/api/admin/quality/timeline?days=${days}`
  if (itemKind) url += `&item_kind=${encodeURIComponent(itemKind)}`
  return apiFetch<{ timeline: QualityTimelinePoint[] }>(url)
}

export function runRegressionSuite(model?: string) {
  const params = model ? `?model=${encodeURIComponent(model)}` : ''
  return apiFetch<{ run_uuid: string; status: string }>(
    `/api/admin/quality/regression-suite${params}`, { method: 'POST' })
}

export function getRegressionSuiteRuns(limit = 20) {
  return apiFetch<{ runs: RegressionSuiteRunSummary[] }>(
    `/api/admin/quality/regression-suite/runs?limit=${limit}`)
}

export function getRegressionSuiteRun(runUuid: string) {
  return apiFetch<RegressionSuiteRunDetail>(
    `/api/admin/quality/regression-suite/runs/${encodeURIComponent(runUuid)}`)
}

// Quality Alerts

export interface QualityAlert {
  uuid: string
  alert_type: 'regression' | 'stale' | 'config_changed' | 'baseline_drift'
  item_kind: string
  item_id: string
  item_name: string
  severity: 'info' | 'warning' | 'critical'
  message: string
  previous_score: number | null
  current_score: number | null
  previous_tier: string | null
  current_tier: string | null
  acknowledged: boolean
  created_at: string | null
}

export function getQualityAlerts(limit = 50, acknowledged = false) {
  return apiFetch<{ alerts: QualityAlert[] }>(`/api/admin/quality/alerts?limit=${limit}&acknowledged=${acknowledged}`)
}

// Judge calibration

export interface JudgeModelCalibration {
  judge_model: string
  calibrated: boolean
  kappa: number | null
  accuracy: number | null
  measured_at: string | null
  n_runs: number
  /** Whether THIS model has the 3 runs a trailing median needs. The drift
   * check is scoped to one model, so a pooled count would report a ledger of
   * one run each for three models as detectable when it can never fire. */
  drift_detectable: boolean
}

export interface JudgeSurfaceCalibration {
  surface: string
  /** The κ floor this surface publishes. Measured on the project's CI model. */
  published_floor: number | null
  min_accuracy: number | null
  fixture_path: string | null
  models: JudgeModelCalibration[]
  measured_models: string[]
  ledger_entries: number
  /** True when at least one model has enough of its own history for a
   * regression to be detectable. Not a count over the whole ledger: the check
   * never compares one model's κ against another's. */
  drift_detectable: boolean
}

export function getJudgeCalibration() {
  return apiFetch<{ surfaces: JudgeSurfaceCalibration[]; available_models: string[] }>(
    '/api/admin/quality/judge-calibration',
  )
}

export function acknowledgeAlert(uuid: string) {
  return apiFetch<{ ok: boolean }>(`/api/admin/quality/alerts/${uuid}/acknowledge`, { method: 'POST' })
}

// Quality Items (per-item drill-down)

export interface QualityItem {
  item_kind: string
  item_id: string
  display_name: string
  quality_score: number | null
  quality_tier: string | null
  last_validated_at: string | null
  validation_run_count: number
  trend: 'up' | 'down' | 'flat'
  stale: boolean
}

export interface QualityItemDetail {
  item_kind: string
  item_id: string
  history: {
    uuid: string
    score: number
    accuracy: number | null
    consistency: number | null
    grade: string | null
    model: string | null
    created_at: string
  }[]
  model_comparison: {
    model: string
    avg_score: number
    run_count: number
  }[]
}

export function getQualityItems(sort = 'score', order = 'asc', limit = 100) {
  return apiFetch<{ items: QualityItem[] }>(`/api/admin/quality/items?sort=${sort}&order=${order}&limit=${limit}`)
}

export function getQualityItemDetail(itemKind: string, itemId: string) {
  return apiFetch<QualityItemDetail>(`/api/admin/quality/items/${itemKind}/${itemId}`)
}

// Email analytics

export interface EmailDailyPoint {
  date: string
  sent: number
  failed: number
}

export interface EmailTypeRow {
  email_type: string
  sent: number
  failed: number
  success_rate: number
}

export interface EmailFailureRow {
  created_at: string
  recipient: string
  email_type: string
  provider: string
  subject: string
  error: string | null
}

export interface EmailAnalyticsResponse {
  window_days: number
  total_sent: number
  total_failed: number
  success_rate: number
  by_day: EmailDailyPoint[]
  by_type: EmailTypeRow[]
  recent_failures: EmailFailureRow[]
  providers: string[]
}

export function getEmailAnalytics(days: number = 30) {
  return apiFetch<EmailAnalyticsResponse>(`/api/admin/email-analytics?days=${days}`)
}

export interface V5AnnouncementTriggerResponse {
  sent: number
  eligible: number
  dry_run: boolean
}

export function triggerV5LaunchAnnouncement(batch_size: number, dry_run: boolean) {
  return apiFetch<V5AnnouncementTriggerResponse>('/api/admin/announcements/v5-launch', {
    method: 'POST',
    body: JSON.stringify({ batch_size, dry_run }),
  })
}

export interface AgenticDripBackfillResponse {
  enrolled: number
  eligible: number
  dry_run: boolean
}

export function backfillAgenticChatDrip(batch_size: number, dry_run: boolean) {
  return apiFetch<AgenticDripBackfillResponse>('/api/admin/announcements/backfill-agentic-drip', {
    method: 'POST',
    body: JSON.stringify({ batch_size, dry_run }),
  })
}

// Certifications

export interface CertificationProgressItem {
  user_id: string
  progress_id?: string
  enrollment_id?: string | null
  course_version?: string | null
  course_title?: string | null
  enrollment_state?: string | null
  is_active?: boolean | null
  /** A newer optional course is offered to this enrollment's course; null when unknown. */
  optional_update_available?: boolean | null
  can_unlock?: boolean
  progression_policy_id?: string | null
  learning_order?: string | null
  unlock_unavailable_reason?: string | null
  reconciliation_error?: string | null
  name: string | null
  email: string | null
  level: string
  total_xp: number
  modules_completed: number
  modules_total: number
  certified: boolean
  certified_at: string | null
  earned_certificates?: string[]
  last_activity_date: string | null
  unlocked: boolean
  updated_at: string | null
}

export interface CertificationProgressDetail extends CertificationProgressItem {
  support_summary?: CertificationSupportSummary | null
  modules: Record<string, {
    completed?: boolean
    stars?: number
    completed_at?: string | null
    attempts?: number
    xp_earned?: number
  }>
}

export interface CertificationSupportSummary {
  access_changes?: {
    state: 'recorded' | 'not_recorded' | 'unavailable'
    historical_unlocked: boolean
    older_available: boolean
    changes: { request_id: string; actor_user_id: string; previous_unlocked: boolean; unlocked: boolean; reason: string; recorded_at: string; credit_effect: 'none' }[]
  }
  operations?: CertificationSupportOperations | null
  observed_at: string
  read_only: true
  manifest_sha256?: string
  position_status: 'saved' | 'not_recorded' | 'unavailable'
  last_saved_lesson: { module_id: string; module_title: string; lesson_id: string; lesson_title: string; revision: number; saved_at: string | null } | null
  pending_credential: boolean
  explanation: string
  pending_completions: { attempt_id: string; module_id: string; module_title: string; state: string; in_flight: boolean; next_step: string }[]
  recent_completions: { attempt_id?: string; module_id?: string; module_title?: string; state: string; created_at?: string | null; next_step: string; selected_evidence?: { review_attempt_id?: string; scenario_attempt_id?: string }; failed_required_outcomes?: { outcome_id: string; statement: string }[] }[]
  older_completions_available: boolean
}

export interface CertificationSupportOperations {
  worker_marked_in_flight: boolean
  course_change_pending: boolean
  groups: {
    kind: 'automatic_review' | 'lab_run' | 'private_handoff'
    more_pending: boolean
    more_recent: boolean
    records: {
      request_id?: string
      module_id?: string
      module_title?: string
      state: string
      next_step: string
      references?: Record<string, string>
      failed_required_outcomes?: { outcome_id: string; statement: string }[]
    }[]
  }[]
}

export interface CertificationProgressListResponse {
  items: CertificationProgressItem[]
  total: number
  capped: boolean
}

export function getCertificationProgressList(limit: number = 500, offset = 0, q = '') {
  return apiFetch<CertificationProgressListResponse>(`/api/admin/certifications?limit=${limit}&offset=${offset}&q=${encodeURIComponent(q)}`)
}

export function getCertificationProgressDetail(userId: string, enrollmentId?: string) {
  return apiFetch<CertificationProgressDetail>(`/api/admin/certifications/${encodeURIComponent(userId)}${enrollmentId ? `?enrollment_id=${encodeURIComponent(enrollmentId)}` : ''}`)
}

export interface CertificationAccessRequest { request_id: string; unlocked: boolean; reason: string }

export function setCertificationUnlock(userId: string, request: CertificationAccessRequest, enrollmentId?: string) {
  return apiFetch<{ user_id: string; unlocked: boolean }>(
    `/api/admin/certifications/${encodeURIComponent(userId)}/unlock${enrollmentId ? `?enrollment_id=${encodeURIComponent(enrollmentId)}` : ''}`,
    { method: 'PUT', body: JSON.stringify(request) },
  )
}

// Compliance: classification + retention

export interface ClassificationLevel {
  name: string
  label: string
  color: string
  severity: number
}

export interface ClassificationConfig {
  enabled: boolean
  auto_classify_on_upload: boolean
  default_classification: string
  levels: ClassificationLevel[]
}

export interface RetentionPolicy {
  retention_days?: number
  soft_delete_grace_days?: number
  warning_days_before?: number
}

export interface RetentionConfig {
  enabled: boolean
  policies: Record<string, RetentionPolicy>
  activity_retention_days?: number
  chat_retention_days?: number
  workflow_result_retention_days?: number
  activity_stale_threshold_minutes?: number
}

export interface RecentClassification {
  uuid: string
  title: string | null
  classification: string | null
  confidence: number | null
  classified_at: string | null
  classified_by: string | null
}

export interface ClassificationDashboard {
  config: ClassificationConfig
  counts: Record<string, number>
  recent_classifications: RecentClassification[]
}

export interface RetentionDashboard {
  retention_config: RetentionConfig
  classification_config: ClassificationConfig
  document_counts: Record<string, number>
  pending_deletions: number
  soft_deleted: number
  retention_holds: number
}

export function getClassificationDashboard() {
  return apiFetch<ClassificationDashboard>('/api/admin/classification/dashboard')
}

export function getRetentionDashboard() {
  return apiFetch<RetentionDashboard>('/api/admin/retention/dashboard')
}

// Management API keys (/api/admin/api-keys)

export interface ApiKeyListItem {
  id: string
  name: string
  prefix: string
  scopes: string[]
  description: string | null
  created_by: string
  created_at: string
  expires_at: string | null
  revoked_at: string | null
  last_used_at: string | null
  last_used_ip: string | null
}

export interface CreateApiKeyResponse {
  id: string
  name: string
  prefix: string
  scopes: string[]
  expires_at: string | null
  created_at: string
  token: string
}

export interface CreateApiKeyRequest {
  name: string
  scopes: string[]
  description?: string
  expires_at?: string | null
}

export const MGMT_SCOPE_OPTIONS = [
  'metrics:read',
  'users:read',
  'teams:read',
  'workflows:read',
  'documents:read',
  'activity:read',
  'audit:read',
  'config:read',
  'validation:read',
  'workflows:export',
  'evaluations:read',
  'evaluations:write',
  'validation:write',
  'validation:run',
  'workflows:run',
  'extractions:run',
] as const

export function listApiKeys(includeRevoked = false) {
  const qs = includeRevoked ? '?include_revoked=true' : ''
  return apiFetch<ApiKeyListItem[]>(`/api/admin/api-keys${qs}`)
}

export function createApiKey(req: CreateApiKeyRequest) {
  return apiFetch<CreateApiKeyResponse>('/api/admin/api-keys', {
    method: 'POST',
    body: JSON.stringify(req),
  })
}

export function revokeApiKey(keyId: string) {
  return apiFetch<{ id: string; revoked: boolean }>(
    `/api/admin/api-keys/${keyId}`,
    { method: 'DELETE' },
  )
}

export function getApiKeyDocs() {
  return apiFetch<{ markdown: string }>('/api/admin/api-keys/docs')
}

/** URL for the downloadable Claude Code skill file (admin-gated, cookie auth). */
export const API_KEY_SKILL_DOWNLOAD_URL = '/api/admin/api-keys/skill'

// ──────────────────────────────────────────
// Knowledge Base inventory (org-wide, admin/staff read; rename is admin-only)
// ──────────────────────────────────────────

export interface AdminKBSummary {
  uuid: string
  title: string
  status: string
  verified: boolean
  tags: string[]
  total_sources: number
  total_chunks: number
  owner_id: string
  owner_email: string | null
  team_id: string | null
  team_name: string | null
  created_at: string | null
  updated_at: string | null
}

export interface AdminKBListResponse {
  total: number
  knowledge_bases: AdminKBSummary[]
}

/** Org-wide KB inventory for reviewing names/versions. Backend gates on
 * admin-or-staff; renaming a KB you don't own additionally requires full admin. */
export function getAdminKnowledgeBases(params?: { search?: string; status?: string; sort?: 'title' | 'updated'; limit?: number; offset?: number }) {
  const qs = new URLSearchParams()
  if (params?.search) qs.set('search', params.search)
  if (params?.status) qs.set('status', params.status)
  if (params?.sort) qs.set('sort', params.sort)
  if (params?.limit) qs.set('limit', String(params.limit))
  if (params?.offset) qs.set('offset', String(params.offset))
  const q = qs.toString()
  return apiFetch<AdminKBListResponse>(`/api/admin/knowledge-bases${q ? `?${q}` : ''}`)
}

// ──────────────────────────────────────────
// Optimizer activity (read-only operator view over all three optimizers)
// ──────────────────────────────────────────

export interface OptimizerActivityRun {
  surface: 'kb' | 'extraction' | 'workflow'
  run_uuid: string
  item_id: string
  /** Null when the tuned item has since been deleted. */
  item_name: string | null
  item_deleted: boolean
  user_id: string | null
  user_email: string | null
  status: string
  /** Null for user-launched runs; a signal name for auto-triggered ones. */
  trigger: string | null
  trigger_detail: Record<string, unknown>
  started_at: string | null
  completed_at: string | null
  baseline_score: number | null
  optimized_score: number | null
  tied_with_baseline: boolean
  tokens_used: number
  token_budget: number
  actual_cost_usd: number | null
  stopped_reason: string | null
  error_message: string | null
  error_code: string | null
  phase: string | null
  progress_message: string | null
  is_live: boolean
  dismissed_at: string | null
}

export interface OptimizerActivitySummary {
  window_days: number
  total: number
  by_status: Record<string, number>
  by_surface: Record<string, number>
  auto_triggered: number
  user_launched: number
  failed: number
  applied: number
  dismissed: number
  pending_review: number
  tokens_used: number
  failure_reasons: { reason: string; count: number }[]
  /** True when a per-surface fetch hit the limit, so counts are a floor. */
  truncated: boolean
}

export interface OptimizerActivityResponse {
  runs: OptimizerActivityRun[]
  summary: OptimizerActivitySummary
}

export function getOptimizerActivity(params?: {
  days?: number
  surface?: string
  status?: string
  trigger?: 'auto' | 'user'
  limit?: number
}) {
  const qs = new URLSearchParams()
  if (params?.days) qs.set('days', String(params.days))
  if (params?.surface) qs.set('surface', params.surface)
  if (params?.status) qs.set('status', params.status)
  if (params?.trigger) qs.set('trigger', params.trigger)
  if (params?.limit) qs.set('limit', String(params.limit))
  const q = qs.toString()
  return apiFetch<OptimizerActivityResponse>(`/api/admin/optimizer/activity${q ? `?${q}` : ''}`)
}

export interface CertificationRecoverySnapshot {
  user_id: string
  enrollment_id: string
  course_version: string
  course_title: string
  manifest_sha256: string
  selection_revision: number
  review_sha256: string
  kind: 'none' | 'worker' | 'attempt'
  write_id: string | null
  attempt_id: string | null
  module_id: string | null
  module_title: string | null
  attempt_state: string | null
  in_flight: boolean
  can_recover: boolean
  explanation: string
  operation: string | null
  started_at: string | null
  total_xp: number
  certified: boolean
}

export interface CertificationRecoveryReceipt {
  request_id: string
  enrollment_id: string
  status: 'no_assessment_started' | 'saved_result' | 'retry_saved_grade' | 'interrupted_before_grade' | 'review_changed'
  attempt_id: string | null
  reason: string
  actor_user_id: string
}

export interface CertificationRecoveryReview {
  review: CertificationRecoverySnapshot
  can_apply: boolean
  history: {
    request_id: string
    actor_user_id: string
    reason: string
    state: 'started' | 'completed'
    created_at: string
    attempt_id: string | null
    write_id: string | null
    review_sha256: string
    review: CertificationRecoverySnapshot
    can_resume: boolean
    result: CertificationRecoveryReceipt | null
  }[]
}

export interface CertificationRecoveryAction {
  request_id: string
  review_sha256: string
  reason: string
}

export function getCertificationRecovery(userId: string, enrollmentId: string) {
  return apiFetch<CertificationRecoveryReview>(`/api/admin/certifications/${encodeURIComponent(userId)}/recovery?enrollment_id=${encodeURIComponent(enrollmentId)}`)
}

export function recoverCertificationCompletion(userId: string, enrollmentId: string, body: CertificationRecoveryAction) {
  return apiFetch<CertificationRecoveryReceipt>(`/api/admin/certifications/${encodeURIComponent(userId)}/recovery?enrollment_id=${encodeURIComponent(enrollmentId)}`, { method: 'POST', body: JSON.stringify(body) })
}
