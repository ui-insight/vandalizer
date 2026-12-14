import { apiFetch, rawFetch } from './client'
import { filenameFromDisposition } from '../utils/contentDisposition'
import type { KnowledgeBase, KnowledgeBaseDetail, KnowledgeBaseSourceDetail, KBListResponse, KBReference, KBScope, KBSourceVersionCompare, KBSourceVersionDetail, KBSourceVersionList, URLRefreshInterval } from '../types/knowledge'

export function listKnowledgeBases() {
  return apiFetch<KnowledgeBase[]>('/api/knowledge/list')
}

export function listKnowledgeBasesV2(params?: {
  scope?: KBScope
  search?: string
  skip?: number
  limit?: number
}) {
  const sp = new URLSearchParams()
  if (params?.scope) sp.set('scope', params.scope)
  if (params?.search) sp.set('search', params.search)
  if (params?.skip) sp.set('skip', String(params.skip))
  if (params?.limit) sp.set('limit', String(params.limit))
  const qs = sp.toString()
  return apiFetch<KBListResponse>(`/api/knowledge/list/v2${qs ? `?${qs}` : ''}`)
}

export function adoptKnowledgeBase(uuid: string, note?: string, teamId?: string) {
  return apiFetch<KBReference>(`/api/knowledge/${uuid}/adopt`, {
    method: 'POST',
    body: JSON.stringify({ note, team_id: teamId }),
  })
}

export function removeKBReference(refUuid: string) {
  return apiFetch<{ ok: boolean }>(`/api/knowledge/reference/${refUuid}`, {
    method: 'DELETE',
  })
}

export function createKnowledgeBase(title: string, description?: string) {
  return apiFetch<KnowledgeBase>('/api/knowledge/create', {
    method: 'POST',
    body: JSON.stringify({ title, description }),
  })
}

export function getKnowledgeBase(uuid: string) {
  return apiFetch<KnowledgeBaseDetail>(`/api/knowledge/${uuid}`)
}

export function updateKnowledgeBase(uuid: string, data: {
  title?: string
  description?: string
  tags?: string[]
  /** 'off' clears it. */
  url_refresh_interval?: 'off' | URLRefreshInterval
}) {
  return apiFetch<{ ok: boolean }>(`/api/knowledge/${uuid}/update`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export function deleteKnowledgeBase(uuid: string, mode?: 'unshare_and_delete') {
  const qs = mode ? `?mode=${mode}` : ''
  return apiFetch<{ ok: boolean }>(`/api/knowledge/${uuid}${qs}`, { method: 'DELETE' })
}

export function transferKnowledgeBaseToTeam(uuid: string) {
  return apiFetch<{ ok: boolean; team_owned: boolean }>(`/api/knowledge/${uuid}/transfer-to-team`, {
    method: 'POST',
  })
}

export function addDocumentsToKB(uuid: string, documentUuids: string[], folderUuids?: string[]) {
  return apiFetch<{ ok: boolean; added: number }>(`/api/knowledge/${uuid}/add_documents`, {
    method: 'POST',
    body: JSON.stringify({ document_uuids: documentUuids, folder_uuids: folderUuids ?? [] }),
  })
}

export function addFolderToKB(uuid: string, folderUuid: string, includeSubfolders = true) {
  return apiFetch<{ ok: boolean; added: number }>(`/api/knowledge/${uuid}/add_folder`, {
    method: 'POST',
    body: JSON.stringify({ folder_uuid: folderUuid, include_subfolders: includeSubfolders }),
  })
}

export function convertDocumentsToKB(documentUuids: string[], title?: string) {
  return apiFetch<KnowledgeBase>('/api/knowledge/convert_documents', {
    method: 'POST',
    body: JSON.stringify({ document_uuids: documentUuids, title }),
  })
}

export interface AddUrlsResult {
  ok: boolean
  /** URLs actually queued for fetching. */
  added: number
  /** URLs the KB already held — not re-fetched (use refreshKBSource for that). */
  skipped?: number
  skipped_urls?: string[]
}

export function addUrlsToKB(
  uuid: string,
  urls: string[],
  crawlEnabled = false,
  maxCrawlPages = 5,
  allowedDomains = '',
) {
  return apiFetch<AddUrlsResult>(`/api/knowledge/${uuid}/add_urls`, {
    method: 'POST',
    body: JSON.stringify({
      urls,
      crawl_enabled: crawlEnabled,
      max_crawl_pages: maxCrawlPages,
      allowed_domains: allowedDomains,
    }),
  })
}

/** What adding one previewed page would do. Only `addable` pages can be kept. */
export type UrlPreviewVerdict = 'good' | 'low' | 'empty' | 'error' | 'duplicate' | 'navigation'

export interface UrlPreviewPage {
  page_id: string
  url: string
  final_url: string | null
  title: string | null
  /** The URL this page was crawled from; null for a URL the user entered. */
  parent_url: string | null
  verdict: UrlPreviewVerdict
  addable: boolean
  reason: string | null
  /** The start of the extracted text; fetch the rest with getUrlPreviewPageText. */
  excerpt: string
  char_count: number
  chunk_count: number
  truncated: boolean
  warnings: string[]
}

export interface UrlPreview {
  preview_uuid: string
  status: 'running' | 'ready' | 'error' | 'canceled' | 'committing' | 'committed'
  error_message: string | null
  crawl_enabled: boolean
  /** Still running, but the worker hasn't started or hasn't fetched a page in a while. */
  stalled?: boolean
  stall_message?: string | null
  /** No worker is consuming the preview's queue, so Retry would stall the same way. */
  workers_down?: boolean
  pages: UrlPreviewPage[]
}

/** Fetch (and crawl) URLs for review; nothing is added until commitUrlPreview. */
export function previewUrlsForKB(
  uuid: string,
  urls: string[],
  crawlEnabled = false,
  maxCrawlPages = 5,
  allowedDomains = '',
) {
  return apiFetch<{ preview_uuid: string; status: string }>(`/api/knowledge/${uuid}/add_urls/preview`, {
    method: 'POST',
    body: JSON.stringify({
      urls,
      crawl_enabled: crawlEnabled,
      max_crawl_pages: maxCrawlPages,
      allowed_domains: allowedDomains,
    }),
  })
}

export interface SourceSuggestion {
  url: string
  title: string
  snippet: string
  host: string
  /** Why the page fits the topic; null when ranking was unavailable. */
  reason: string | null
}

export interface SourceSuggestionsResult {
  available: boolean
  /** The web searches that were run. */
  queries: string[]
  suggestions: SourceSuggestion[]
  /** Pages the searches found that the KB already holds (left out). */
  already_in_kb: number
  error: string | null
}

/** Whether topic search can run: it needs web search configured. */
export function getSourceSuggestionsAvailable(uuid: string) {
  return apiFetch<{ available: boolean }>(`/api/knowledge/${uuid}/suggest-sources`)
}

/** Web pages for a described topic. Nothing is added; approve with addUrlsToKB. */
export function suggestSources(uuid: string, topic: string) {
  return apiFetch<SourceSuggestionsResult>(`/api/knowledge/${uuid}/suggest-sources`, {
    method: 'POST',
    body: JSON.stringify({ topic }),
  })
}

export interface SitemapPage {
  url: string
  lastmod: string | null
  /** The KB already holds this page. */
  in_kb: boolean
}

export interface SitemapResult {
  /** The sitemap that was read (found via robots.txt or the usual names). */
  sitemap_url: string
  pages: SitemapPage[]
  sitemaps_read: number
  /** More pages or child sitemaps than the reader takes. */
  truncated: boolean
  /** Child sitemaps that could not be read. */
  errors: string[]
}

/** The pages a site's sitemap lists. Takes a sitemap or any address on the site. */
export function readSitemap(uuid: string, url: string) {
  return apiFetch<SitemapResult>(`/api/knowledge/${uuid}/sitemap`, {
    method: 'POST',
    body: JSON.stringify({ url }),
  })
}

export function getUrlPreview(uuid: string, previewUuid: string) {
  return apiFetch<UrlPreview>(`/api/knowledge/${uuid}/add_urls/preview/${previewUuid}`)
}

export function getUrlPreviewPageText(uuid: string, previewUuid: string, pageId: string) {
  return apiFetch<{ page_id: string; text: string }>(
    `/api/knowledge/${uuid}/add_urls/preview/${previewUuid}/pages/${pageId}`,
  )
}

/** Stop a preview that is still fetching; nothing it fetched is added. */
export function cancelUrlPreview(uuid: string, previewUuid: string) {
  return apiFetch<{ ok: boolean; canceled: boolean }>(
    `/api/knowledge/${uuid}/add_urls/preview/${previewUuid}/cancel`,
    { method: 'POST' },
  )
}

/** Add the kept pages, indexed from the text the preview showed. */
export function commitUrlPreview(uuid: string, previewUuid: string, pageIds: string[]) {
  return apiFetch<{ ok: boolean; queued: number }>(
    `/api/knowledge/${uuid}/add_urls/preview/${previewUuid}/commit`,
    { method: 'POST', body: JSON.stringify({ page_ids: pageIds }) },
  )
}

export function removeKBSource(uuid: string, sourceUuid: string) {
  return apiFetch<{ ok: boolean }>(`/api/knowledge/${uuid}/source/${sourceUuid}`, {
    method: 'DELETE',
  })
}

/** Re-fetch every web source in the KB, each as its own Refresh would (background). */
export function refreshKBWebSources(uuid: string) {
  return apiFetch<{ ok: boolean; queued: number; in_progress: number }>(
    `/api/knowledge/${uuid}/refresh-web-sources`,
    { method: 'POST' },
  )
}

/** Re-fetch a URL source from its page and rebuild its chunks in place (background). */
export function refreshKBSource(uuid: string, sourceUuid: string) {
  return apiFetch<{ ok: boolean; status: string; source_uuid: string }>(
    `/api/knowledge/${uuid}/source/${sourceUuid}/refresh`,
    { method: 'POST' },
  )
}

/** Add a held web page anyway, after reviewing what was found (background re-fetch). */
export function acceptKBSourceReview(uuid: string, sourceUuid: string) {
  return apiFetch<{ ok: boolean; status: string; source_uuid: string }>(
    `/api/knowledge/${uuid}/source/${sourceUuid}/accept_review`,
    { method: 'POST' },
  )
}

/** The model that grades this KB's validation runs (one system-wide setting). */
export type KBValidationGrader = {
  model: string | null
  /** False when it is the default model because no grader was chosen. */
  configured: boolean
  /** Set when the chosen grader is no longer configured and the default grades instead. */
  fallback: { configured: string; used: string; reason?: string } | null
}

export function getKBValidationGrader(uuid: string) {
  return apiFetch<KBValidationGrader>(`/api/knowledge/${uuid}/validation-grader`)
}

/** What a Reprocess queued: a web page re-fetch, a re-index of a document's
 *  text, a re-read of a document with no usable text, or a wait on an
 *  extraction that is already running. */
export type KBSourceReprocessMode = 'refetch' | 'reindex' | 'reextract' | 'waiting'

/** Run one source through extraction, chunking and embedding again, in place (background). */
export function reprocessKBSource(uuid: string, sourceUuid: string) {
  return apiFetch<{ ok: boolean; status: string; mode: KBSourceReprocessMode; source_uuid: string }>(
    `/api/knowledge/${uuid}/source/${sourceUuid}/reprocess`,
    { method: 'POST' },
  )
}

export function getKBSource(uuid: string, sourceUuid: string) {
  return apiFetch<KnowledgeBaseSourceDetail>(`/api/knowledge/${uuid}/source/${sourceUuid}`)
}

/** A URL source's dated version history, newest first. With `at`, also says
 *  which version was in effect at that moment. */
export function listKBSourceVersions(uuid: string, sourceUuid: string, at?: string) {
  const qs = at ? `?at=${encodeURIComponent(at)}` : ''
  return apiFetch<KBSourceVersionList>(`/api/knowledge/${uuid}/source/${sourceUuid}/versions${qs}`)
}

/** One version of a source, with the full text it held. */
export function getKBSourceVersion(uuid: string, sourceUuid: string, versionUuid: string) {
  return apiFetch<KBSourceVersionDetail>(`/api/knowledge/${uuid}/source/${sourceUuid}/versions/${versionUuid}`)
}

/** A line diff from `base` to `target`. */
export function compareKBSourceVersions(uuid: string, sourceUuid: string, base: string, target: string) {
  const qs = `?base=${encodeURIComponent(base)}&target=${encodeURIComponent(target)}`
  return apiFetch<KBSourceVersionCompare>(`/api/knowledge/${uuid}/source/${sourceUuid}/versions/compare${qs}`)
}

export interface KBSourceResponse {
  uuid: string
  source_type: 'document' | 'url'
  document_uuid?: string | null
  document_title?: string | null
  url?: string | null
  url_title?: string | null
  custom_name?: string | null
  // User-verifiable provenance (origin URL / citation); shown as "Source: …".
  source_reference?: string | null
  amends_source_uuids?: string[]
  status: 'pending' | 'processing' | 'ready' | 'error'
  error_message?: string | null
  chunk_count: number
  truncated?: boolean
  created_at?: string | null
  processed_at?: string | null
  currency?: import('../types/knowledge').SourceCurrency | null
}

/** Set or clear the user-provided label for a KB source. Pass `""` to clear. */
export function renameKBSource(uuid: string, sourceUuid: string, customName: string) {
  return apiFetch<KBSourceResponse>(`/api/knowledge/${uuid}/source/${sourceUuid}`, {
    method: 'PATCH',
    body: JSON.stringify({ custom_name: customName }),
  })
}

/** Set or clear the verifiable provenance ("Source: …") for a KB source. Pass `""` to clear. */
export function setKBSourceReference(uuid: string, sourceUuid: string, sourceReference: string) {
  return apiFetch<KBSourceResponse>(`/api/knowledge/${uuid}/source/${sourceUuid}`, {
    method: 'PATCH',
    body: JSON.stringify({ source_reference: sourceReference }),
  })
}

/** Replace the list of sources in this KB that a source amends. Pass `[]` to clear. */
export function setKBSourceAmends(uuid: string, sourceUuid: string, amendsSourceUuids: string[]) {
  return apiFetch<KBSourceResponse>(`/api/knowledge/${uuid}/source/${sourceUuid}`, {
    method: 'PATCH',
    body: JSON.stringify({ amends_source_uuids: amendsSourceUuids }),
  })
}

export function shareKnowledgeBase(uuid: string, sharedWithTeam: boolean, comment?: string) {
  return apiFetch<{ ok: boolean; shared_with_team: boolean }>(`/api/knowledge/${uuid}/share`, {
    method: 'POST',
    body: JSON.stringify({ shared_with_team: sharedWithTeam, comment: comment || undefined }),
  })
}

export function submitKBForVerification(kbUuid: string, data: {
  summary?: string
  description?: string
  category?: string
}) {
  return apiFetch<Record<string, unknown>>('/api/verification/submit', {
    method: 'POST',
    body: JSON.stringify({
      item_kind: 'knowledge_base',
      item_id: kbUuid,
      ...data,
    }),
  })
}

export function setKBOrganizations(uuid: string, organizationIds: string[]) {
  return apiFetch<{ ok: boolean }>(`/api/knowledge/${uuid}/update`, {
    method: 'POST',
    body: JSON.stringify({ organization_ids: organizationIds }),
  })
}

export function getKBStatus(uuid: string) {
  return apiFetch<{
    uuid: string
    status: string
    total_sources: number
    sources_ready: number
    sources_failed: number
    total_chunks: number
    sources: { uuid: string; status: string; error_message: string; chunk_count: number }[]
  }>(`/api/knowledge/${uuid}/status`)
}

// Validation

export type KBValidationMode = 'judge' | 'judge+baseline'

export type KBJudgeVerdict = {
  score: number
  verdict: 'PASS' | 'FAIL' | 'WARN' | 'SKIPPED'
  confidence: number
  reasoning: string
  evidence: string
  missing_facts: string[]
  hallucinated_facts: string[]
  // Statements in the answer that contradict the expected answer. Absent on
  // runs judged before the judge reported them.
  contradicted_facts?: string[]
  // The answer contradicts the expected answer, but a retrieved excerpt
  // (conflict_evidence) supports it. Scored against the expected answer and
  // left for a reviewer to decide which one is out of date.
  expected_conflict?: boolean
  conflict_evidence?: string
}

export type KBValidationDetail = {
  /** Expected answer saved with the run; never substitute today’s edited test question. */
  expected_answer?: string | null
  query_uuid?: string
  query: string
  category?: string | null
  precision?: number
  retrieved_sources?: string[]
  expected_sources?: string[]
  answer_match?: boolean | null
  actual_answer?: string
  /** Stored text is shorter than what the judge scored (storage cap). */
  actual_answer_truncated?: boolean
  /** The model stopped at its output cap — the judge scored an incomplete answer. */
  generation_truncated?: boolean
  baseline_answer?: string | null
  baseline_answer_truncated?: boolean
  baseline_generation_truncated?: boolean
  judge?: KBJudgeVerdict | null
  baseline_judge?: KBJudgeVerdict | null
  lift?: number | null
  discrimination?: 'useful' | 'redundant' | 'failing' | 'other' | null
}

export type KBValidationResult = {
  kb_uuid: string
  kb_title: string
  raw_score: number
  num_test_queries: number
  num_sources: number
  mode?: KBValidationMode
  judge_model?: string | null
  /** Set when the run covered hand-picked queries only ("Run selected").
   *  ``selected`` is what ran; ``requested`` (newer runs) is what was asked
   *  for — the route now refuses a mismatch, so they agree on new rows. */
  query_selection?: { selected: number; requested?: number; total: number } | null
  /** The model that generated the graded answers (absent on older runs). */
  answer_model?: string | null
  /** Set when the KB's applied override named a model System Config no
   *  longer has, so the user's model answered instead of the tuned one. */
  answer_model_fallback?: { configured: string; used: string; reason?: string } | null
  /** Set when the configured grader was unavailable and the default graded. */
  judge_model_fallback?: { configured: string; used: string; reason?: string } | null
  /** The exact questions the run measured, frozen at run time. Two runs with
   *  different fingerprints scored different questions or expectations.
   *  Absent on runs from before it was recorded. */
  question_set?: KBQuestionSet | null
  source_health: {
    total: number
    healthy: number
    unhealthy: number
    ratio: number
    details: { uuid: string; name: string; status: string; error?: string }[]
  }
  chunk_coverage: {
    total: number
    with_chunks: number
    without_chunks: number
    ratio: number
    total_chunks: number
  }
  retrieval_precision: {
    total_queries: number
    avg_precision: number
    avg_judge_score?: number | null
    // Questions whose answer conflicts with the expected answer but is backed
    // by a retrieved excerpt; included in avg_judge_score at their (low)
    // score. Absent on runs judged before conflicts were scored apart.
    num_expected_conflicts?: number
    avg_judge_score_excluding_conflicts?: number | null
    avg_baseline_score?: number | null
    avg_lift?: number | null
    num_queries_judged?: number
    num_queries_baselined?: number
    judge_variance?: number | null
    judge_variance_meta?: { sigma: number | null; n: number; sampled_query_uuids: string[] } | null
    discrimination_summary?: { useful: number; redundant: number; failing: number; other: number }
    details: KBValidationDetail[]
  }
  // How raw_score was assembled: the overall score is a weighted composite of
  // answer accuracy, retrieval precision, source health, and chunk coverage —
  // NOT the judge's answer accuracy (that is retrieval_precision.avg_judge_score).
  // Absent on runs recorded before this was persisted; see kbScoreFormula.ts.
  score_formula?: string | null
  score_components?: {
    key: 'judge' | 'retrieval_precision' | 'source_health' | 'chunk_coverage'
    label: string
    weight: number
    value: number
  }[] | null
  // Certified quality score (raw_score after the low-sample-size discount),
  // matching the persisted quality tile shown later.
  score?: number | null
  quality_tier?: string | null
  score_breakdown?: {
    raw_score: number
    final_score: number
    sample_size_factor: number
    sample_size_penalty: number
    num_test_cases: number
    num_runs: number
    test_cases_needed: number
    runs_needed: number
  } | null
}

export type KBValidationRunOptions = {
  mode?: KBValidationMode
  skip_judge?: boolean
  /** Run only these test queries — a smoke test. The run lands in history
   *  and exports like any other but never becomes the KB's quality score. */
  query_uuids?: string[]
}

export function runKBValidation(
  uuid: string,
  options?: KBValidationRunOptions,
) {
  return apiFetch<KBValidationResult>(`/api/knowledge/${uuid}/validate`, {
    method: 'POST',
    body: JSON.stringify(options ?? {}),
  })
}

export function runKBValidationAsync(
  uuid: string,
  options?: KBValidationRunOptions & { request_id?: string },
) {
  return apiFetch<{ task_id: string; status: 'queued'; resumed?: boolean; options?: KBValidationRunOptions }>(`/api/knowledge/${uuid}/validate`, {
    method: 'POST',
    body: JSON.stringify({ ...(options ?? {}), async: true }),
  })
}

export type KBValidationTaskStatus = {
  task_id: string
  status: 'queued' | 'running' | 'retrying' | 'unknown' | 'failed' | 'completed'
  delayed?: boolean
  message?: string
  run_uuid?: string
  result?: KBValidationResult
}

export function getActiveKBValidationTask(uuid: string) {
  return apiFetch<{ task: (KBValidationTaskStatus & { options: KBValidationRunOptions }) | null }>(`/api/knowledge/${uuid}/validation-tasks/active`)
}

export function getKBValidationTask(uuid: string, taskId: string) {
  return apiFetch<KBValidationTaskStatus>(`/api/knowledge/${uuid}/validation-tasks/${taskId}`)
}

export function getKBSourceHealth(uuid: string) {
  return apiFetch<{
    total: number
    healthy: number
    unhealthy: number
    ratio: number
    details: { uuid: string; source_type: string; name: string; status: string; error?: string }[]
  }>(`/api/knowledge/${uuid}/source-health`)
}

export function getKBQuality(uuid: string) {
  return apiFetch<{
    history: Record<string, unknown>[]
    contract: Record<string, unknown>
    /** What chat reports for this KB (quality_service.kb_quality_status). */
    badge?: { score: number | null; tier: string | null }
  }>(`/api/knowledge/${uuid}/quality`)
}

export type KBFeedbackImpact = {
  /** ISO timestamp of the most recent ``applied_at`` on a winning run. Null
   * when no optimization has been applied to this KB yet (no before/after split). */
  applied_at: string | null
  /** 0..1 thumbs-up rate over chat answers grounded in this KB BEFORE apply. */
  thumbs_up_rate_before: number | null
  /** 0..1 thumbs-up rate AFTER apply. */
  thumbs_up_rate_after: number | null
  n_before: number
  n_after: number
  /** Overall thumbs-up rate (used pre-apply when there's no before/after to split). */
  thumbs_up_rate_overall: number | null
  n_overall: number
}

export function getKBFeedbackImpact(uuid: string) {
  return apiFetch<KBFeedbackImpact>(`/api/knowledge/${uuid}/feedback-impact`)
}

// Test queries

export type KBTestQuery = {
  uuid: string
  query: string
  expected_source_labels: string[]
  expected_answer_contains: string | null
  expected_answer: string | null
  category: string | null
  notes: string | null
  external_id: string | null
  /** The bulk import that last wrote this row (null for manual and generated
   *  rows). Lets the Run tab validate one imported file on its own. */
  import_batch_id?: string | null
  import_batch_label?: string | null
  import_batch_at?: string | null
  auto_generated: boolean
  source_chunk_ids: string[]
  last_judged_score: number | null
  last_judged_at: string | null
  created_at: string | null
  updated_at: string | null
}

export function listKBTestQueries(uuid: string) {
  return apiFetch<{ test_queries: KBTestQuery[] }>(
    `/api/knowledge/${uuid}/test-queries`,
  )
}

export function createKBTestQuery(uuid: string, data: {
  query: string
  expected_source_labels?: string[]
  expected_answer_contains?: string
  expected_answer?: string
  category?: string
  notes?: string
  external_id?: string
}) {
  return apiFetch<KBTestQuery>(`/api/knowledge/${uuid}/test-queries`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export function updateKBTestQuery(uuid: string, queryUuid: string, data: {
  query?: string
  expected_source_labels?: string[]
  expected_answer_contains?: string | null
  expected_answer?: string | null
  category?: string | null
  notes?: string | null
  external_id?: string | null
}) {
  return apiFetch<KBTestQuery>(`/api/knowledge/${uuid}/test-queries/${queryUuid}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export function deleteKBTestQuery(uuid: string, queryUuid: string) {
  return apiFetch<{ ok: boolean }>(`/api/knowledge/${uuid}/test-queries/${queryUuid}`, {
    method: 'DELETE',
  })
}

/**
 * Delete several test queries in one request. Ids that no longer exist (or
 * belong to another KB) are skipped server-side, so a stale list still
 * removes what it can; the response reports how many were actually deleted.
 */
export function bulkDeleteKBTestQueries(uuid: string, queryUuids: string[]) {
  return apiFetch<{ deleted: number }>(`/api/knowledge/${uuid}/test-queries/bulk-delete`, {
    method: 'POST',
    body: JSON.stringify({ query_uuids: queryUuids }),
  })
}


export type KBQuestionSet = {
  fingerprint: string
  count: number
  category_counts: Record<string, number>
  questions?: {
    query_uuid: string
    external_id: string | null
    query: string
    expected_answer: string | null
    expected_answer_contains: string | null
    category: string | null
    expected_source_labels: string[]
    import_batch_label: string | null
  }[]
}

export type KBTestQueryImportResult = {
  created: number
  updated: number
  skipped: number
  total_rows: number
  errors: { row: number; error: string }[]
  /**
   * Expected-source labels that match no source in this KB. They import fine,
   * but a validation run can never credit them, so each one silently scores 0
   * retrieval precision on every question that carries it.
   */
  unmatched_source_labels?: { label: string; questions: number }[]
  /** The batch every row this file wrote was tagged with; null when the file
   *  wrote nothing. */
  import_batch_id?: string | null
}

/**
 * Bulk-import test queries from a CSV/XLSX file. Rows carrying a stable ID
 * that matches an existing query's external_id update it in place; ID-less
 * rows duplicating an existing question are skipped.
 */
export async function importKBTestQueries(uuid: string, file: File) {
  const bytes = new Uint8Array(await file.arrayBuffer())
  // btoa takes a binary string; build it in chunks to stay under the
  // argument-count limit String.fromCharCode hits on large arrays.
  let binary = ''
  const CHUNK = 0x8000
  for (let i = 0; i < bytes.length; i += CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(i, i + CHUNK))
  }
  return apiFetch<KBTestQueryImportResult>(
    `/api/knowledge/${uuid}/test-queries/import`,
    {
      method: 'POST',
      body: JSON.stringify({ filename: file.name, content_base64: btoa(binary) }),
    },
  )
}

export function generateKBTestQueries(
  uuid: string,
  options?: { coverage?: 'quick' | 'standard' | 'exhaustive'; async?: boolean },
) {
  return apiFetch<
    | { created: number; test_queries: KBTestQuery[] }
    | { task_id: string; status: 'queued' }
  >(`/api/knowledge/${uuid}/test-queries/generate`, {
    method: 'POST',
    body: JSON.stringify(options ?? {}),
  })
}

export function getKBTestQueryGenerationStatus(uuid: string, taskId: string) {
  return apiFetch<{
    status: string
    created?: number
    test_queries?: KBTestQuery[]
    error?: string
  }>(
    `/api/knowledge/${uuid}/test-queries/generate/status?task_id=${encodeURIComponent(taskId)}`,
  )
}

/**
 * Generate test queries on a background worker and wait for the result.
 *
 * The inline generation path runs the LLM call inside the HTTP request, which
 * can exceed the proxy's gateway timeout on larger KBs or slower models and
 * surfaces as a 502 for the user. Dispatching to a Celery worker and polling
 * the task status keeps the request short and avoids the gateway timeout.
 */
export async function generateKBTestQueriesAndWait(
  uuid: string,
  options: {
    coverage?: 'quick' | 'standard' | 'exhaustive'
    intervalMs?: number
    timeoutMs?: number
  } = {},
): Promise<{ created: number; test_queries: KBTestQuery[] }> {
  const { coverage, intervalMs = 3000, timeoutMs = 5 * 60 * 1000 } = options
  const res = await generateKBTestQueries(uuid, { coverage, async: true })
  // Small KBs may still run inline — use the returned set directly.
  if ('test_queries' in res) {
    return { created: res.created, test_queries: res.test_queries }
  }
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, intervalMs))
    const status = await getKBTestQueryGenerationStatus(uuid, res.task_id)
    if (status.status === 'completed') {
      return { created: status.created ?? 0, test_queries: status.test_queries ?? [] }
    }
    if (status.status === 'failed') {
      throw new Error(status.error || 'Question generation failed.')
    }
  }
  throw new Error(
    'Generation is taking longer than expected. It will keep running in the ' +
    'background. Check the Test Queries tab again shortly.',
  )
}

// ---------------------------------------------------------------------------
// KB Autovalidate (optimizer)
// ---------------------------------------------------------------------------

export type OptimizationStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
export type OptimizationCoverage = 'quick' | 'standard' | 'exhaustive'

export type PerQueryResult = {
  query_uuid: string
  query: string
  category?: string | null
  score: number
  verdict?: 'PASS' | 'WARN' | 'FAIL' | 'SKIPPED' | null
  confidence?: number | null
  reasoning?: string
  missing_facts?: string[]
  hallucinated_facts?: string[]
  actual_answer?: string
  retrieved_sources?: string[]
}

export type TrialConfig = {
  k: number
  model: string | null
  prompt_variant: string
  query_rewriting: boolean
  source_label_visibility: boolean
  // LLM reranking sweep axis (backend RERANK_VALUES). Older runs may omit it;
  // the backend default is 'off'.
  rerank?: string
  // Answer-generation temperature sweep axis (backend ANSWER_TEMPERATURE_VALUES).
  // Older runs may omit it; the backend default is 0.0.
  answer_temperature?: number
}

export type OptimizationTrial = {
  trial_id: string
  config: TrialConfig
  // Blended quality score (judge 0.40 + retrieval 0.25 + health 0.20 + coverage 0.15)
  // on the same 0..1 scale the validation header reports.
  score: number
  // Raw judge mean for this trial — kept separately so lift CI and cross-judge
  // audit operate on judge units (the blended score's variance is dominated by
  // the judge component since retrieval/health/coverage are config-invariant).
  judge_score?: number | null
  lift_vs_default: number | null
  num_queries_judged?: number
  discrimination_summary?: { useful: number; redundant: number; failing: number; other: number } | null
  per_query_results?: PerQueryResult[]
  tokens_used: number
  status: 'completed' | 'early_stopped' | 'failed'
  error?: string
  started_at?: string
  duration_seconds?: number
  // Why an early_stopped trial bailed: 'below_no_kb' (worse than no knowledge
  // base at all) or 'below_best' (trailing the current leader). Present only on
  // early_stopped trials.
  early_stop_reason?: 'below_no_kb' | 'below_best'
}

export type TestQuerySnapshot = {
  total: number
  query_uuids: string[]
  expected_answer_hashes: Record<string, string>
  auto_generated_count: number
  user_authored_count: number
  categories: Record<string, number>
  sources_covered: string[]
  total_sources: number
}

export type JudgeVarianceMeta = {
  sigma: number | null
  n: number
  sampled_query_uuids: string[]
}

export type LiftCI = {
  lift: number
  lower: number
  upper: number
  p_value: number
  n_queries: number
  n_iterations: number
  method: 'paired_bootstrap'
  confidence_level: number
}

export type CrossJudge = {
  model: string
  score: number
  delta: number
  tokens_used: number
}

export type OptimizationSuggestion = {
  kind: 'low_lift_baseline' | 'coverage_gap' | 'saturated' | 'retrieval_bottleneck' | string
  severity: 'info' | 'warning' | 'critical'
  message: string
  source_uuid?: string
}

export type KBOptimizationRun = {
  uuid: string
  kb_uuid: string
  status: OptimizationStatus
  phase: string
  progress_message: string
  current_trial_index: number
  total_trials_planned: number
  best_score_so_far: number | null
  best_config_so_far: OptimizationTrial['config'] | null
  token_budget: number
  tokens_used: number
  estimated_cost_usd: number | null
  actual_cost_usd: number | null
  // All "score" fields below are on the blended quality scale (judge 40% +
  // retrieval 25% + health 20% + coverage 15%) — same as the validation header.
  // Exception: baseline_no_kb_score is raw judge (no KB → nothing to blend).
  baseline_no_kb_score: number | null
  baseline_default_score: number | null
  optimized_score: number | null
  // Config-invariant components cached once per run; surfacing them lets the UI
  // show "blended = judge × 0.40 + invariants × 0.60" breakdowns.
  baseline_retrieval_score?: number | null
  baseline_health_score?: number | null
  baseline_coverage_score?: number | null
  // Raw default-config judge score (pre-blending) — used by per-query lift CI
  // displays that need to stay in judge units.
  baseline_default_judge_score?: number | null
  judge_variance: number | null
  judge_model: string | null
  // Snapshot of the default RAGConfig (incl. any live override) used to compute
  // baseline_default_score. Surfaced so BestConfigCard can render a diff vs winner.
  default_config?: OptimizationTrial['config'] | null
  best_config: OptimizationTrial['config'] | null
  trials: OptimizationTrial[]
  default_per_query_results?: PerQueryResult[]
  no_kb_per_query_results?: PerQueryResult[]
  rng_seed?: number | null
  judge_prompt_version?: string | null
  judge_temperature?: number | null
  test_query_snapshot?: TestQuerySnapshot | null
  judge_variance_meta?: JudgeVarianceMeta | null
  lift_ci?: LiftCI | null
  cross_judge?: CrossJudge | null
  optimized_score_train?: number | null
  holdout_default_score?: number | null
  // Non-null iff the winner's holdout re-score succeeded — i.e. optimized_score
  // is the holdout number. Pair holdout_default_score only against this.
  holdout_optimized_score?: number | null
  train_query_uuids?: string[]
  holdout_query_uuids?: string[]
  overfitting_warning?: boolean
  stopped_reason?: string | null
  data_source_suggestions: OptimizationSuggestion[]
  options: Record<string, unknown>
  error_message: string | null
  // Structured failure code for actionable banner remediation. Stable codes
  // mirror the backend (kb_not_found, test_set_too_small, judge_unavailable,
  // baselines_failed, budget_exhausted, unknown). Older runs without
  // classification leave this null and the banner falls back to error_message.
  error_code?: string | null
  error_context?: Record<string, unknown> | null
  started_at: string | null
  completed_at: string | null
  // Server-computed elapsed seconds (started_at → completed_at|now). Drives the
  // live timer skew-free; the client ticks forward from this base. Optional so
  // older payloads fall back to the started_at delta.
  elapsed_seconds?: number | null
  cancel_requested: boolean
  // Apply/revert lifecycle (Phase 1 loop closure).
  previous_override?: OptimizationTrial['config'] | null
  applied_at?: string | null
  reverted_at?: string | null
  tied_with_baseline?: boolean
  // Apply-preview rollup (Phase 2 loop closure).
  apply_preview?: ApplyPreview | null
  // Who judged, who answered today, who competed. Absent on older runs.
  judge_source?: 'validation_grader' | 'selected' | null
  judge_model_fallback?: { configured: string; used: string; reason: string } | null
  current_model?: string | null
  challenger_models?: string[]
  judge_family_excluded_models?: string[]
  current_shares_judge_family?: boolean
  /** 'current' when no trial beat the current settings by more than the
   * noise; 'challenger' when one did. Null on runs that predate the field. */
  winner?: 'current' | 'challenger' | null
}

export type ApplyPreviewItem = {
  item_id: string | null
  label: string | null
  baseline: number
  winner: number
  delta: number
  within_noise: boolean
  is_regression: boolean
  significant: boolean
}

export type ApplyPreview = {
  total: number
  will_change: number
  improvements: number
  regressions: number
  significant_regressions: number
  net_delta: number
  noise_sigma: number | null
  items: ApplyPreviewItem[]
}

/** How the tuning run's evaluation set is assembled in the Test-set wizard step:
 * reuse the KB's saved questions, generate a fresh set, or combine both. */
export type TestSetBuildMode = 'existing' | 'generate' | 'combined'

export type StartOptimizationOptions = {
  token_budget: number
  include_indexing_track?: boolean
  apply_on_finish?: boolean
  autogen_coverage?: OptimizationCoverage
  test_set_build_mode?: TestSetBuildMode
  /** The exact reviewed test-question UUIDs to grade against — authoritative
   * when present so "generate only" / "combine" scope the run precisely. */
  test_query_uuids?: string[]
  /** Omit to judge with the admin's Validation grader. */
  judge_model?: string
  /** Omit to let every eligible model compete. */
  challenger_models?: string[]
}

export type KBOptimizationModelPlan = {
  judge_model: string
  judge_source: 'validation_grader' | 'selected'
  judge_model_fallback: { configured: string; used: string; reason: string } | null
  validation_grader: string
  current_model: string
  challenger_models: string[]
  current_shares_judge_family: boolean
  models: {
    name: string
    family: string
    is_current: boolean
    eligible: boolean
    ineligible_reason: string | null
  }[]
}

/** The judge / current / challenger plan a tuning run would use. Eligibility
 * depends on the judge, so pass ``judgeModel`` to preview another one. */
export function getKBOptimizationModels(uuid: string, judgeModel?: string | null) {
  const qs = judgeModel ? `?judge_model=${encodeURIComponent(judgeModel)}` : ''
  return apiFetch<KBOptimizationModelPlan>(`/api/knowledge/${uuid}/optimize/models${qs}`)
}

export function startKBOptimization(uuid: string, opts: StartOptimizationOptions) {
  return apiFetch<{ run_uuid: string; status: 'queued' }>(`/api/knowledge/${uuid}/optimize`, {
    method: 'POST',
    body: JSON.stringify(opts),
  })
}

export function getActiveKBOptimization(uuid: string) {
  return apiFetch<{ run: KBOptimizationRun | null }>(`/api/knowledge/${uuid}/optimize/active`)
}

export function getKBOptimization(uuid: string, runUuid: string) {
  return apiFetch<KBOptimizationRun>(`/api/knowledge/${uuid}/optimize/${runUuid}`)
}

export function cancelKBOptimization(uuid: string, runUuid: string) {
  return apiFetch<{ ok: boolean; status: string; note?: string }>(
    `/api/knowledge/${uuid}/optimize/${runUuid}/cancel`,
    { method: 'POST' },
  )
}

export function applyKBOptimization(uuid: string, runUuid: string) {
  return apiFetch<{
    ok: boolean
    applied_config: OptimizationTrial['config']
    previous_override: OptimizationTrial['config'] | null
    applied_at: string
  }>(
    `/api/knowledge/${uuid}/optimize/${runUuid}/apply`,
    { method: 'POST' },
  )
}

export function revertKBOptimization(uuid: string, runUuid: string) {
  return apiFetch<{
    ok: boolean
    restored_config: OptimizationTrial['config'] | null
    reverted_at: string
  }>(
    `/api/knowledge/${uuid}/optimize/${runUuid}/revert`,
    { method: 'POST' },
  )
}

export type KBBaselineProbeResult = {
  no_kb_score: number | null
  num_queries_judged: number
  sample_query_ids: string[]
  tokens_used: number
  duration_ms: number
}

/** Cheap pre-flight: run no-KB judge on a small sample of test queries so the
 * tuning wizard can show the user the floor before committing a budget. */
export function getKBBaselineProbe(
  uuid: string,
  opts?: { sample_size?: number; query_uuids?: string[] },
) {
  return apiFetch<KBBaselineProbeResult>(`/api/knowledge/${uuid}/baseline-probe`, {
    method: 'POST',
    body: JSON.stringify(opts ?? {}),
  })
}

export type KBOptimizationRunSummary = {
  uuid: string
  kb_uuid: string
  status: OptimizationStatus
  started_at: string | null
  completed_at: string | null
  token_budget: number
  tokens_used: number
  baseline_no_kb_score: number | null
  baseline_default_score: number | null
  optimized_score: number | null
  judge_model: string | null
  num_trials: number
  best_config: OptimizationTrial['config'] | null
  options: Record<string, unknown>
  error_message: string | null
  eval_set_size?: number | null
  judge_prompt_version?: string | null
  lift_ci?: LiftCI | null
}

export function listKBOptimizationHistory(
  uuid: string,
  options?: { limit?: number; skip?: number },
) {
  const params = new URLSearchParams()
  if (options?.limit !== undefined) params.set('limit', String(options.limit))
  if (options?.skip !== undefined) params.set('skip', String(options.skip))
  const qs = params.toString()
  return apiFetch<{
    items: KBOptimizationRunSummary[]
    skip: number
    limit: number
    count: number
  }>(`/api/knowledge/${uuid}/optimize${qs ? `?${qs}` : ''}`)
}

// Cost estimate helper. Uses System Config's per-model `cost_per_1m_input` /
// `cost_per_1m_output` if available. Falls back to tokens-only display when
// the cost fields aren't populated. The caller passes the available models
// and the chosen budget; this returns a string the modal can render.
export function formatBudgetEstimate(
  tokens: number,
  modelEntry?: { cost_per_1m_input?: number | null; cost_per_1m_output?: number | null } | null,
): { tokens_label: string; cost_label: string | null } {
  const tokens_label = tokens >= 1_000_000
    ? `≈${(tokens / 1_000_000).toFixed(1)}M tokens`
    : tokens >= 1_000
    ? `≈${(tokens / 1_000).toFixed(0)}k tokens`
    : `≈${tokens} tokens`

  if (!modelEntry) return { tokens_label, cost_label: null }
  const inputRate = modelEntry.cost_per_1m_input
  const outputRate = modelEntry.cost_per_1m_output
  if (typeof inputRate !== 'number' || typeof outputRate !== 'number') {
    return { tokens_label, cost_label: null }
  }
  // Assume ~70/30 input/output split for RAG + judge calls.
  const dollars = (tokens / 1_000_000) * (inputRate * 0.7 + outputRate * 0.3)
  // Round up conservatively so we don't undersell cost.
  const rounded = Math.ceil(dollars * 100) / 100
  return { tokens_label, cost_label: `≈$${rounded.toFixed(2)}` }
}

// Clone

export function cloneKnowledgeBase(uuid: string, title?: string) {
  return apiFetch<Record<string, unknown>>(`/api/knowledge/${uuid}/clone`, {
    method: 'POST',
    body: JSON.stringify({ title }),
  })
}

// Export / Import

export interface KBExportPayload {
  format_version: number
  exported_at?: string | null
  title: string
  description?: string | null
  sources: {
    source_type: 'document' | 'url'
    document_uuid?: string | null
    document_title?: string | null
    url?: string | null
    url_title?: string | null
    custom_name?: string | null
    content?: string | null
    crawl_enabled?: boolean
    max_crawl_pages?: number
    parent_source_uuid?: string | null
    crawled_urls?: string[] | null
    // Read-only provenance (ignored on import): status, size and currency.
    source_reference?: string | null
    status?: string
    chunk_count?: number
    truncated?: boolean
    created_at?: string | null
    currency?: import('../types/knowledge').SourceCurrency | null
  }[]
}

/** Fetch an export payload for a knowledge base. Caller can serialize and save it. */
export async function fetchKBExport(uuid: string): Promise<KBExportPayload> {
  return apiFetch<KBExportPayload>(`/api/knowledge/${uuid}/export`)
}

/** Download a knowledge base as a .kb.json file in the browser. */
export async function downloadKBExport(uuid: string, fallbackTitle = 'knowledge_base'): Promise<void> {
  const payload = await fetchKBExport(uuid)
  const title = payload.title || fallbackTitle
  const safeTitle = title.replace(/[^A-Za-z0-9_.-]+/g, '_').replace(/^_+|_+$/g, '') || 'knowledge_base'
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${safeTitle}.kb.json`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

export type KBValidationExportFormat = 'csv' | 'xlsx' | 'json'

/** Download the per-query results of a validation run (CSV / Excel / JSON).
 * Pass ``runUuid = 'latest'`` for the most recent full run. */
export async function downloadKBValidationRunExport(
  kbUuid: string,
  runUuid: string,
  format: KBValidationExportFormat,
): Promise<void> {
  const res = await rawFetch(
    `/api/knowledge/${kbUuid}/validation-runs/${runUuid}/export?format=${format}`,
  )
  if (!res.ok) {
    let detail = 'Export failed'
    try {
      const body = await res.json() as { detail?: string }
      if (body.detail) detail = body.detail
    } catch { /* non-JSON error body — keep the generic message */ }
    throw new Error(detail)
  }
  // Honor the server-provided filename (KB title + run timestamp + run id).
  const filename = filenameFromDisposition(res.headers.get('Content-Disposition'), `kb-validation-results.${format}`)
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export function importKnowledgeBase(payload: KBExportPayload, title?: string) {
  return apiFetch<{ uuid: string; title: string; imported_sources: number }>(
    '/api/knowledge/import',
    {
      method: 'POST',
      body: JSON.stringify({ payload, title }),
      // Importing may involve many re-embed calls; allow more time.
      timeoutMs: 300_000,
    },
  )
}

// Suggestions

export function submitKBSuggestion(uuid: string, data: {
  suggestion_type: string
  url?: string
  document_uuid?: string
  note?: string
}) {
  return apiFetch<Record<string, unknown>>(`/api/knowledge/${uuid}/suggestions`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export function listKBSuggestions(uuid: string) {
  return apiFetch<{
    suggestions: {
      uuid: string
      suggestion_type: string
      url: string | null
      document_uuid: string | null
      note: string | null
      status: string
      suggested_by_name: string | null
      suggested_by_user_id: string
      reviewed_by_user_id: string | null
      reviewed_at: string | null
      created_at: string | null
    }[]
  }>(`/api/knowledge/${uuid}/suggestions`)
}

export function reviewKBSuggestion(kbUuid: string, suggestionUuid: string, accept: boolean) {
  return apiFetch<Record<string, unknown>>(`/api/knowledge/${kbUuid}/suggestions/${suggestionUuid}`, {
    method: 'PATCH',
    body: JSON.stringify({ accept }),
  })
}
