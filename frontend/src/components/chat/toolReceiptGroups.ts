import type { QualityMeta, StreamSegment, ToolCallInfo, ToolResultInfo } from '../../types/chat'
import { badgeFlags, qualityPresentation } from '../../lib/qualityLabels'
import type { BrowserGroup } from './browserToolGroups'
import { groupBrowserSegments } from './browserToolGroups'
import { THINK_BLOCK_RE, THINK_TRAILING_RE } from './markdown'
import { externalSource, getToolMeta, OPEN_SOURCE } from './toolActivity'
import { kbPassages, listErrorEntry, toolResultFailed } from './ToolCallDisplay'

export type GroupedSegment = StreamSegment | BrowserGroup

function hasSubstantiveQuality(quality: QualityMeta | null | undefined): boolean {
  if (!quality) return false
  const flags = badgeFlags(quality)
  const presentation = qualityPresentation({ ...quality, testCaseCount: quality.num_test_cases, ...flags })
  return (
    presentation.measured
    || flags.needsReview
    || Boolean(quality.plan_stale)
    || Boolean(quality.optimization?.pending_recommendation)
    || (quality.active_alerts?.length ?? 0) > 0
  )
}

/** Read-only lookup tools whose completed receipts are background research
 *  behind an answer rather than primary deliverables or interactive cards. */
const LOOKUP_TOOL_NAMES = new Set([
  'search_knowledge_base',
  'list_knowledge_bases',
  'search_documents',
  'list_documents',
  'list_folders',
  'get_document_text',
  'search_attached_documents',
  'analyze_documents',
  'search_library',
  'list_extraction_sets',
  'list_workflows',
  'list_skills',
  'get_skill',
  'list_projects',
  'list_project_documents',
  'list_project_inbox',
  'list_test_cases',
  'find_pages',
  'get_html_artifact',
  'compare_page_versions',
  'find_page_templates',
  'get_page_template',
  'get_workflow_definition',
  'get_award_snapshot',
  'get_quality_info',
  'get_app_help',
  'get_catalog_evaluation',
  'web_search',
  'fetch_url',
])

const DOCUMENT_LOOKUP_TOOLS = new Set([
  'search_documents',
  'list_documents',
  'list_folders',
  'get_document_text',
  'search_attached_documents',
  'analyze_documents',
])

const WEB_LOOKUP_TOOLS = new Set(['web_search', 'fetch_url'])

const PERSISTED_INTERRUPTED_RE = /(?:^|\n)_\((?:response interrupted|no response)\s+—\s+[^\n]+\)_\s*$/

/** Whether an assistant turn ended in error, cancellation, or a persisted server interruption. */
export function isInterruptedAssistantMessage(
  message?: { ended_with_error?: boolean | string; interruption?: string; content?: string } | null,
): boolean {
  if (!message) return false
  return Boolean(
    message.ended_with_error
    || message.interruption
    || PERSISTED_INTERRUPTED_RE.test(message.content || ''),
  )
}

function isCanceledResult(result: ToolResultInfo): boolean {
  const obj = result.content as Record<string, unknown> | null | undefined
  return Boolean(
    obj && typeof obj === 'object'
    && (obj.canceled === true || obj.status === 'canceled' || obj.status === 'cancelled'),
  )
}

function isAwaitingConfirmation(result: ToolResultInfo): boolean {
  const obj = (listErrorEntry(result.content) ?? result.content) as Record<string, unknown> | null | undefined
  return Boolean(obj && typeof obj === 'object' && (obj.needs_confirmation === true || obj.still_waiting === true))
}

/** Whether a completed tool call is a background lookup that can collapse into
 *  the turn's compact research-steps disclosure instead of stacking full cards. */
export function isCompletedLookupReceipt(
  call: ToolCallInfo,
  result: ToolResultInfo | undefined,
  recoveredIds: ReadonlySet<string>,
): boolean {
  if (!result) return false
  const name = result.tool_name || call.tool_name
  if (!LOOKUP_TOOL_NAMES.has(name) || name === OPEN_SOURCE) return false
  // External MCP sources stay visible so the reader sees data left Vandalizer.
  if (call.external_source || externalSource(result.content)) return false
  if (isAwaitingConfirmation(result)) return false
  if (hasSubstantiveQuality(result.quality)) return false
  const failed = toolResultFailed(name, result.content)
  if (failed && !recoveredIds.has(call.tool_call_id)) return false
  return true
}

export interface PartitionedSegments {
  /** Answer text, queued user notes, active tools, approval cards, unrecovered errors. */
  primary: GroupedSegment[]
  /** Completed actionable/deliverable receipts (workflows, extractions, browser runs, external lookups, etc.). */
  foregroundReceipts: GroupedSegment[]
  /** Completed background lookup tool calls folded into a single compact disclosure. */
  lookupReceipts: ToolCallInfo[]
  /** Whether the message already contains visible assistant prose. */
  hasText: boolean
}

/** Partition a turn's segments so the answer and its sources lead, completed
 *  research lookups fold into one compact disclosure, and active/approval/error
 *  cards stay directly visible without jumping above finished work mid-stream. */
export function partitionMessageSegments(
  segments: StreamSegment[],
  resultMap: ReadonlyMap<string, ToolResultInfo>,
  recoveredIds: ReadonlySet<string>,
  suppressedConfirmCallIds: ReadonlyMap<string, string>,
  options?: { settled?: boolean },
): PartitionedSegments {
  const grouped = groupBrowserSegments(segments, resultMap)
  const primary: GroupedSegment[] = []
  const foregroundReceipts: GroupedSegment[] = []
  const lookupReceipts: ToolCallInfo[] = []
  let hasText = false

  // Detect whether the turn already has visible answer prose and at least one
  // successful background lookup, so a transient lookup failure (e.g. HTTP 403
  // on one web page or a DB search timeout) doesn't sit as a giant red error
  // card above a completely recovered answer.
  let hasSuccessfulLookup = false
  const runWorkflowSessionIds = new Set<string>()
  for (const seg of grouped) {
    if (seg.kind === 'text') {
      const visible = seg.content.replace(THINK_BLOCK_RE, '').replace(THINK_TRAILING_RE, '')
      if (visible.trim()) hasText = true
    } else if (seg.kind === 'tool_call') {
      const result = resultMap.get(seg.call.tool_call_id)
      const name = result?.tool_name || seg.call.tool_name
      const obj = result?.content && typeof result.content === 'object' ? result.content as Record<string, unknown> : null
      if (name === 'run_workflow' && result && !isAwaitingConfirmation(result) && typeof obj?.session_id === 'string') {
        runWorkflowSessionIds.add(obj.session_id)
      }
      const isInternal = LOOKUP_TOOL_NAMES.has(name) && name !== OPEN_SOURCE && !seg.call.external_source && !externalSource(result?.content)
      if (
        result
        && isInternal
        && !isAwaitingConfirmation(result)
        && !isCanceledResult(result)
        && !toolResultFailed(name, result.content)
      ) {
        hasSuccessfulLookup = true
      }
    }
  }
  const foldSettledLookupErrors = Boolean(options?.settled && hasText && hasSuccessfulLookup)

  for (const seg of grouped) {
    if (seg.kind === 'tool_result') continue
    if (seg.kind === 'text') {
      primary.push(seg)
      continue
    }
    if (seg.kind === 'queued_user') {
      primary.push(seg)
      continue
    }
    if (seg.kind === 'browser_group') {
      const allCompleted = seg.calls.every(call => resultMap.has(call.tool_call_id))
      if (allCompleted) foregroundReceipts.push(seg)
      else primary.push(seg)
      continue
    }
    if (seg.kind === 'tool_call') {
      if (seg.call.tool_name === 'update_plan') continue
      if (suppressedConfirmCallIds.has(seg.call.tool_call_id)) continue
      const result = resultMap.get(seg.call.tool_call_id)
      if (!result) {
        primary.push(seg)
        continue
      }
      if (isAwaitingConfirmation(result)) {
        primary.push(seg)
        continue
      }
      const name = result.tool_name || seg.call.tool_name
      const failed = toolResultFailed(name, result.content)
      const isInternalLookup = LOOKUP_TOOL_NAMES.has(name) && name !== OPEN_SOURCE && !seg.call.external_source && !externalSource(result.content)
      if (failed && !recoveredIds.has(seg.call.tool_call_id)) {
        if (foldSettledLookupErrors && isInternalLookup) {
          lookupReceipts.push(seg.call)
          continue
        }
        primary.push(seg)
        continue
      }
      const resultObj = result.content && typeof result.content === 'object' && !Array.isArray(result.content)
        ? result.content as Record<string, unknown>
        : null
      const isQuietEvalSave = (
        name === 'save_evaluation_progress'
        && !failed
        && !isAwaitingConfirmation(result)
        && !isCanceledResult(result)
        && !hasSubstantiveQuality(result.quality)
      )
      const isRedundantWorkflowStatus = (() => {
        if (name !== 'get_workflow_status' || runWorkflowSessionIds.size === 0) return false
        if (failed || isAwaitingConfirmation(result) || isCanceledResult(result) || hasSubstantiveQuality(result.quality)) return false
        const st = typeof resultObj?.status === 'string' ? resultObj.status : ''
        if (st === 'paused' || st === 'pending_approval' || resultObj?.awaiting_approval === true) return false
        const sid = typeof seg.call.args?.session_id === 'string'
          ? seg.call.args.session_id
          : typeof resultObj?.session_id === 'string'
            ? resultObj.session_id
            : null
        return sid !== null ? runWorkflowSessionIds.has(sid) : runWorkflowSessionIds.size === 1
      })()
      if (
        isCompletedLookupReceipt(seg.call, result, recoveredIds)
        || isQuietEvalSave
        || isRedundantWorkflowStatus
      ) {
        lookupReceipts.push(seg.call)
      } else {
        foregroundReceipts.push(seg)
      }
    }
  }

  return { primary, foregroundReceipts, lookupReceipts, hasText }
}

/** Concise one-line summary for a collapsed group of completed lookup steps. */
export function summarizeLookupReceipts(
  calls: ToolCallInfo[],
  resultMap: ReadonlyMap<string, ToolResultInfo>,
  recoveredIds?: ReadonlySet<string>,
): string {
  const count = calls.length
  if (count === 0) return ''

  const names = calls.map(call => resultMap.get(call.tool_call_id)?.tool_name || call.tool_name)
  const failedCount = calls.filter((call, index) => {
    if (recoveredIds?.has(call.tool_call_id)) return false
    const res = resultMap.get(call.tool_call_id)
    return Boolean(res && toolResultFailed(names[index], res.content))
  }).length
  const failedSuffix = failedCount > 0 ? ` · ${failedCount} unavailable` : ''
  const kbCalls = calls.filter((_call, index) => names[index] === 'search_knowledge_base')

  if (kbCalls.length === count) {
    const passages = kbCalls.reduce(
      (sum, call) => sum + kbPassages(resultMap.get(call.tool_call_id)?.content).length,
      0,
    )
    if (failedCount === count) {
      return `Searched knowledge base · ${failedCount} unavailable`
    }
    if (count === 1) {
      return passages === 0
        ? `Searched knowledge base · no matching passages${failedSuffix}`
        : `Searched knowledge base · ${passages} ${passages === 1 ? 'passage' : 'passages'}${failedSuffix}`
    }
    const passagePart = passages > 0 ? ` · ${passages} ${passages === 1 ? 'passage' : 'passages'}` : ''
    return `Searched knowledge base · ${count} searches${passagePart}${failedSuffix}`
  }

  if (names.every(name => WEB_LOOKUP_TOOLS.has(name))) {
    if (count === 1) return `${names[0] === 'web_search' ? 'Searched the web' : 'Read web page'}${failedSuffix}`
    return `Web research · ${count} steps${failedSuffix}`
  }

  if (names.every(name => DOCUMENT_LOOKUP_TOOLS.has(name))) {
    if (count === 1) return `${getToolMeta(names[0]).label}${failedSuffix}`
    return `Checked documents · ${count} steps${failedSuffix}`
  }

  if (names.every(name => name === 'save_evaluation_progress' || name === 'get_catalog_evaluation' || name === 'get_workflow_status')) {
    const savedOk = calls.some((call, index) => {
      if (names[index] !== 'save_evaluation_progress') return false
      const res = resultMap.get(call.tool_call_id)
      return Boolean(res && !toolResultFailed('save_evaluation_progress', res.content))
    })
    const label = savedOk
      ? 'Saved feedback progress'
      : names.every(name => name === 'get_workflow_status')
        ? 'Checked workflow status'
        : 'Checked evaluation details'
    return `${label}${failedSuffix}`
  }

  if (count === 1) {
    return `${getToolMeta(names[0]).label}${failedSuffix}`
  }

  const saveOkCount = calls.filter((call, index) => {
    if (names[index] !== 'save_evaluation_progress') return false
    const res = resultMap.get(call.tool_call_id)
    return Boolean(res && !toolResultFailed('save_evaluation_progress', res.content))
  }).length
  const lookupOnlyCount = count - calls.filter((_call, index) => names[index] === 'save_evaluation_progress').length
  const saveSuffix = saveOkCount > 0 ? ' · saved feedback' : ''

  if (kbCalls.length > 0) {
    return `Research steps · ${lookupOnlyCount} ${lookupOnlyCount === 1 ? 'lookup' : 'lookups'} (${kbCalls.length} knowledge base ${kbCalls.length === 1 ? 'search' : 'searches'})${saveSuffix}${failedSuffix}`
  }
  return `Research steps · ${lookupOnlyCount} ${lookupOnlyCount === 1 ? 'lookup' : 'lookups'}${saveSuffix}${failedSuffix}`
}
