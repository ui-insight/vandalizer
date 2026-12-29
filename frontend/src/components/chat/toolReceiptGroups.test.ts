import { describe, expect, it } from 'vitest'
import type { StreamSegment, ToolCallInfo, ToolResultInfo } from '../../types/chat'
import { isCompletedLookupReceipt, isInterruptedAssistantMessage, partitionMessageSegments, summarizeLookupReceipts } from './toolReceiptGroups'

const kbCall = (id: string, query = 'cost principles'): ToolCallInfo => ({
  tool_name: 'search_knowledge_base',
  tool_call_id: id,
  args: { query },
})

const kbResult = (id: string, count: number): ToolResultInfo => ({
  tool_name: 'search_knowledge_base',
  tool_call_id: id,
  quality: null,
  content: count === 0
    ? [{ no_results: true, note: 'No content matched.' }]
    : Array.from({ length: count }, (_, i) => ({ content: `Passage ${i + 1}`, source_name: 'Subpart E' })),
})

describe('toolReceiptGroups', () => {
  it('folds completed KB searches into lookupReceipts and summarizes counts', () => {
    const calls = [kbCall('s1', 'proposals'), kbCall('s2', 'deadlines'), kbCall('s3', 'retention')]
    const results = [kbResult('s1', 8), kbResult('s2', 4), kbResult('s3', 0)]
    const segments: StreamSegment[] = [
      ...calls.flatMap((call, i) => [
        { kind: 'tool_call' as const, call },
        { kind: 'tool_result' as const, result: results[i] },
      ]),
      { kind: 'text', content: 'Here are ten FAQs.' },
    ]
    const resultMap = new Map(results.map(r => [r.tool_call_id, r]))
    const partitioned = partitionMessageSegments(segments, resultMap, new Set(), new Map())

    expect(partitioned.hasText).toBe(true)
    expect(partitioned.primary).toEqual([{ kind: 'text', content: 'Here are ten FAQs.' }])
    expect(partitioned.foregroundReceipts).toEqual([])
    expect(partitioned.lookupReceipts).toEqual(calls)
    expect(summarizeLookupReceipts(partitioned.lookupReceipts, resultMap))
      .toBe('Searched knowledge base · 3 searches · 12 passages')
  })

  it('keeps unrecovered failed lookups in primary while folding recovered ones', () => {
    const failedCall = kbCall('bad', 'x')
    const recoveredCall = kbCall('retried', 'y')
    const okCall = kbCall('ok', 'z')
    const failedResult: ToolResultInfo = { tool_name: 'search_knowledge_base', tool_call_id: 'bad', quality: null, content: [{ error: 'KB unavailable' }] }
    const recoveredResult: ToolResultInfo = { tool_name: 'search_knowledge_base', tool_call_id: 'retried', quality: null, content: [{ error: 'Transient error' }] }
    const okResult = kbResult('ok', 2)
    const segments: StreamSegment[] = [
      { kind: 'tool_call', call: failedCall },
      { kind: 'tool_call', call: recoveredCall },
      { kind: 'tool_call', call: okCall },
    ]
    const resultMap = new Map([
      ['bad', failedResult],
      ['retried', recoveredResult],
      ['ok', okResult],
    ])
    const partitioned = partitionMessageSegments(segments, resultMap, new Set(['retried']), new Map())

    expect(partitioned.primary.map(s => (s.kind === 'tool_call' ? s.call.tool_call_id : s.kind))).toEqual(['bad'])
    expect(partitioned.lookupReceipts.map(c => c.tool_call_id)).toEqual(['retried', 'ok'])
  })

  it('never hides external MCP source lookups, confirmations, or deliverables in lookupReceipts', () => {
    const externalCall: ToolCallInfo = { tool_name: 'search_knowledge_base', tool_call_id: 'ext', args: {}, external_source: 'eCFR' }
    const externalResult: ToolResultInfo = { tool_name: 'search_knowledge_base', tool_call_id: 'ext', quality: null, content: { source: 'eCFR (external source)', result: 'ok' } }
    const extractionCall: ToolCallInfo = { tool_name: 'run_extraction', tool_call_id: 'ex1', args: {} }
    const extractionResult: ToolResultInfo = { tool_name: 'run_extraction', tool_call_id: 'ex1', quality: null, content: { entities: [] } }
    const confirmCall: ToolCallInfo = { tool_name: 'save_to_folder', tool_call_id: 'cf1', args: {} }
    const confirmResult: ToolResultInfo = { tool_name: 'save_to_folder', tool_call_id: 'cf1', quality: null, content: { needs_confirmation: true } }

    expect(isCompletedLookupReceipt(externalCall, externalResult, new Set())).toBe(false)
    expect(isCompletedLookupReceipt(extractionCall, extractionResult, new Set())).toBe(false)
    expect(isCompletedLookupReceipt(confirmCall, confirmResult, new Set())).toBe(false)

    const resultMap = new Map([
      ['ext', externalResult],
      ['ex1', extractionResult],
      ['cf1', confirmResult],
    ])
    const partitioned = partitionMessageSegments(
      [
        { kind: 'tool_call', call: externalCall },
        { kind: 'tool_call', call: extractionCall },
        { kind: 'tool_call', call: confirmCall },
      ],
      resultMap,
      new Set(),
      new Map(),
    )
    expect(partitioned.lookupReceipts).toEqual([])
    expect(partitioned.primary.map(s => (s.kind === 'tool_call' ? s.call.tool_call_id : s.kind))).toEqual(['cf1'])
    expect(partitioned.foregroundReceipts.map(s => (s.kind === 'tool_call' ? s.call.tool_call_id : s.kind))).toEqual(['ext', 'ex1'])
  })

  it('keeps an active browser run together in primary and moves a completed one to foregroundReceipts', () => {
    const openCall: ToolCallInfo = { tool_name: 'browser_open', tool_call_id: 'b1', args: { url: 'https://nsf.gov' } }
    const readCall: ToolCallInfo = { tool_name: 'browser_read', tool_call_id: 'b2', args: {} }
    const openResult: ToolResultInfo = { tool_name: 'browser_open', tool_call_id: 'b1', quality: null, content: { ok: true } }
    const readResult: ToolResultInfo = { tool_name: 'browser_read', tool_call_id: 'b2', quality: null, content: { ok: true } }
    const segments: StreamSegment[] = [
      { kind: 'tool_call', call: openCall },
      { kind: 'tool_result', result: openResult },
      { kind: 'tool_call', call: readCall },
    ]
    const activePartition = partitionMessageSegments(segments, new Map([['b1', openResult]]), new Set(), new Map())
    expect(activePartition.primary).toHaveLength(1)
    expect(activePartition.primary[0].kind).toBe('browser_group')
    expect(activePartition.foregroundReceipts).toEqual([])

    const donePartition = partitionMessageSegments(
      [...segments, { kind: 'tool_result', result: readResult }],
      new Map([['b1', openResult], ['b2', readResult]]),
      new Set(),
      new Map(),
    )
    expect(donePartition.primary).toEqual([])
    expect(donePartition.foregroundReceipts).toHaveLength(1)
    expect(donePartition.foregroundReceipts[0].kind).toBe('browser_group')
  })

  it('does not treat think-only text segments as visible answer text', () => {
    const partitioned = partitionMessageSegments(
      [{ kind: 'text', content: '<think>planning searches</think>' }],
      new Map(),
      new Set(),
      new Map(),
    )
    expect(partitioned.hasText).toBe(false)
  })

  it('formats natural summaries for single, mixed, document, and web lookups', () => {
    const oneKb = kbCall('k1')
    expect(summarizeLookupReceipts([oneKb], new Map([['k1', kbResult('k1', 5)]]))).toBe('Searched knowledge base · 5 passages')
    expect(summarizeLookupReceipts([oneKb], new Map([['k1', kbResult('k1', 0)]]))).toBe('Searched knowledge base · no matching passages')

    const listKb: ToolCallInfo = { tool_name: 'list_knowledge_bases', tool_call_id: 'l1', args: {} }
    expect(summarizeLookupReceipts(
      [listKb, oneKb],
      new Map([['l1', { tool_name: 'list_knowledge_bases', tool_call_id: 'l1', quality: null, content: {} }], ['k1', kbResult('k1', 4)]]),
    )).toBe('Research steps · 2 lookups (1 knowledge base search)')

    const web1: ToolCallInfo = { tool_name: 'web_search', tool_call_id: 'w1', args: {} }
    const web2: ToolCallInfo = { tool_name: 'fetch_url', tool_call_id: 'w2', args: {} }
    expect(summarizeLookupReceipts([web1, web2], new Map())).toBe('Web research · 2 steps')

    const doc1: ToolCallInfo = { tool_name: 'search_documents', tool_call_id: 'd1', args: {} }
    const doc2: ToolCallInfo = { tool_name: 'get_document_text', tool_call_id: 'd2', args: {} }
    expect(summarizeLookupReceipts([doc1, doc2], new Map())).toBe('Checked documents · 2 steps')
  })

  it('folds transient read-only lookup failures into lookupReceipts once a settled turn recovers with prose', () => {
    const failedFetch: ToolCallInfo = { tool_name: 'fetch_url', tool_call_id: 'f1', args: { url: 'https://nsf.gov/403' } }
    const okSearch: ToolCallInfo = { tool_name: 'web_search', tool_call_id: 'w1', args: { query: 'NSF PAPPG' } }
    const resultMap = new Map<string, ToolResultInfo>([
      ['f1', { tool_name: 'fetch_url', tool_call_id: 'f1', quality: null, content: { error: 'Page returned HTTP 403.' } }],
      ['w1', { tool_name: 'web_search', tool_call_id: 'w1', quality: null, content: { results: [{ title: 'NSF' }] } }],
    ])
    const segments: StreamSegment[] = [
      { kind: 'tool_call', call: okSearch },
      { kind: 'tool_call', call: failedFetch },
      { kind: 'text', content: 'Here are the current NSF updates.' },
    ]
    const partitioned = partitionMessageSegments(segments, resultMap, new Set(), new Map(), { settled: true })
    expect(partitioned.primary).toEqual([{ kind: 'text', content: 'Here are the current NSF updates.' }])
    expect(partitioned.lookupReceipts.map(c => c.tool_call_id)).toEqual(['w1', 'f1'])
    expect(summarizeLookupReceipts(partitioned.lookupReceipts, resultMap)).toBe('Web research · 2 steps · 1 unavailable')
    expect(summarizeLookupReceipts(partitioned.lookupReceipts, resultMap, new Set(['f1']))).toBe('Web research · 2 steps')

    // Never fold when unsettled, when no internal lookup succeeded, or for external MCP errors.
    const unsettled = partitionMessageSegments(segments, resultMap, new Set(), new Map(), { settled: false })
    expect(unsettled.primary.some(s => s.kind === 'tool_call' && s.call.tool_call_id === 'f1')).toBe(true)

    const onlyFailed = partitionMessageSegments(
      [{ kind: 'tool_call', call: failedFetch }, { kind: 'text', content: 'Could not read page.' }],
      resultMap, new Set(), new Map(), { settled: true },
    )
    expect(onlyFailed.primary.some(s => s.kind === 'tool_call' && s.call.tool_call_id === 'f1')).toBe(true)

    const canceledCall: ToolCallInfo = { tool_name: 'web_search', tool_call_id: 'c1', args: { query: 'NSF' } }
    const withCanceledOnly = partitionMessageSegments(
      [{ kind: 'tool_call', call: canceledCall }, { kind: 'tool_call', call: failedFetch }, { kind: 'text', content: 'Stopped.' }],
      new Map([...resultMap, ['c1', { tool_name: 'web_search', tool_call_id: 'c1', quality: null, content: { status: 'canceled' } }]]),
      new Set(), new Map(), { settled: true },
    )
    expect(withCanceledOnly.primary.some(s => s.kind === 'tool_call' && s.call.tool_call_id === 'f1')).toBe(true)

    const failedKb = kbCall('kb-err', 'equipment')
    const failedKbMap = new Map<string, ToolResultInfo>([
      ['kb-err', { tool_name: 'search_knowledge_base', tool_call_id: 'kb-err', quality: null, content: [{ error: 'KB unavailable' }] }],
    ])
    expect(summarizeLookupReceipts([failedKb], failedKbMap)).toBe('Searched knowledge base · 1 unavailable')
  })

  it('detects live error flags, interruption markers, and persisted interrupted bodies', () => {
    expect(isInterruptedAssistantMessage({ ended_with_error: true })).toBe(true)
    expect(isInterruptedAssistantMessage({ interruption: 'stopped' })).toBe(true)
    expect(isInterruptedAssistantMessage({ content: 'Partial.\n\n_(response interrupted — usage limit)_' })).toBe(true)
    expect(isInterruptedAssistantMessage({ content: 'Partial.\n\n_(response interrupted — Gateway timeout (504))_' })).toBe(true)
    expect(isInterruptedAssistantMessage({ content: '_(no response — connection dropped)_' })).toBe(true)
    expect(isInterruptedAssistantMessage({ content: 'Please confirm this file list.' })).toBe(false)
  })

  it('folds completed save_evaluation_progress into lookupReceipts and keeps failures visible', () => {
    const saveCall: ToolCallInfo = { tool_name: 'save_evaluation_progress', tool_call_id: 'sp-1', args: {} }
    const okResult: ToolResultInfo = { tool_name: 'save_evaluation_progress', tool_call_id: 'sp-1', quality: null, content: { status: 'saved' } }
    const errResult: ToolResultInfo = { tool_name: 'save_evaluation_progress', tool_call_id: 'sp-1', quality: null, content: { error: 'Could not save' } }

    const ok = partitionMessageSegments(
      [{ kind: 'tool_call', call: saveCall }, { kind: 'text', content: 'What worked best?' }],
      new Map([['sp-1', okResult]]),
      new Set(),
      new Map(),
    )
    expect(ok.foregroundReceipts).toEqual([])
    expect(ok.lookupReceipts).toEqual([saveCall])
    expect(summarizeLookupReceipts(ok.lookupReceipts, new Map([['sp-1', okResult]]))).toBe('Saved feedback progress')
    expect(summarizeLookupReceipts(
      [kbCall('kb-m', 'policy'), saveCall],
      new Map([['kb-m', kbResult('kb-m', 2)], ['sp-1', okResult]]),
    )).toBe('Research steps · 1 lookup (1 knowledge base search) · saved feedback')

    const failed = partitionMessageSegments(
      [
        { kind: 'tool_call', call: kbCall('kb-ok', 'policy') },
        { kind: 'tool_call', call: saveCall },
        { kind: 'text', content: 'Try again.' },
      ],
      new Map([['kb-ok', kbResult('kb-ok', 2)], ['sp-1', errResult]]),
      new Set(),
      new Map(),
      { settled: true },
    )
    expect(failed.lookupReceipts.map(c => c.tool_call_id)).toEqual(['kb-ok'])
    expect(failed.primary.some(s => s.kind === 'tool_call' && s.call.tool_call_id === 'sp-1')).toBe(true)

    // A successful save_evaluation_progress must not count as a successful read lookup for folding failed lookups.
    const failedKb = kbCall('kb-fail', 'policy')
    const mixedFail = partitionMessageSegments(
      [{ kind: 'tool_call', call: saveCall }, { kind: 'tool_call', call: failedKb }, { kind: 'text', content: 'Saved.' }],
      new Map([
        ['sp-1', okResult],
        ['kb-fail', { tool_name: 'search_knowledge_base', tool_call_id: 'kb-fail', quality: null, content: [{ error: 'KB down' }] }],
      ]),
      new Set(),
      new Map(),
      { settled: true },
    )
    expect(mixedFail.primary.some(s => s.kind === 'tool_call' && s.call.tool_call_id === 'kb-fail')).toBe(true)
  })

  it('folds redundant get_workflow_status for matching session (including unscored placeholder) while keeping pause, other session, or substantive quality signals visible', () => {
    const runCall: ToolCallInfo = { tool_name: 'run_workflow', tool_call_id: 'rw-1', args: {} }
    const sameStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-same', args: { session_id: 's1' } }
    const unscoredStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-unscored', args: { session_id: 's1' } }
    const unmeasuredOutdatedStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-unmeasured-outdated', args: { session_id: 's1' } }
    const otherStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-other', args: { session_id: 's2' } }
    const pausedStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-paused', args: { session_id: 's1' } }
    const qualityStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-qual', args: { session_id: 's1' } }
    const zeroScoreStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-zero', args: { session_id: 's1' } }
    const flaggedStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-flagged', args: { session_id: 's1' } }
    const planStaleStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-plan-stale', args: { session_id: 's1' } }
    const optPendingStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-opt', args: { session_id: 's1' } }
    const alertStatus: ToolCallInfo = { tool_name: 'get_workflow_status', tool_call_id: 'gs-alert', args: { session_id: 's1' } }
    const resultMap = new Map<string, ToolResultInfo>([
      ['rw-1', { tool_name: 'run_workflow', tool_call_id: 'rw-1', quality: null, content: { session_id: 's1', status: 'running' } }],
      ['gs-same', { tool_name: 'get_workflow_status', tool_call_id: 'gs-same', quality: null, content: { status: 'completed', output: 'Done' } }],
      ['gs-unscored', { tool_name: 'get_workflow_status', tool_call_id: 'gs-unscored', quality: { score: null, tier: 'unscored', grade: null, last_validated_at: null, num_test_cases: 0, active_alerts: [] }, content: { status: 'completed', output: 'Done' } }],
      ['gs-unmeasured-outdated', { tool_name: 'get_workflow_status', tool_call_id: 'gs-unmeasured-outdated', quality: { score: null, tier: 'unscored', grade: null, last_validated_at: null, outdated: true, stale: true }, content: { status: 'completed', output: 'Done' } }],
      ['gs-other', { tool_name: 'get_workflow_status', tool_call_id: 'gs-other', quality: null, content: { status: 'completed', output: 'Other' } }],
      ['gs-paused', { tool_name: 'get_workflow_status', tool_call_id: 'gs-paused', quality: null, content: { status: 'paused', awaiting_approval: true } }],
      ['gs-qual', { tool_name: 'get_workflow_status', tool_call_id: 'gs-qual', quality: { grade: 'A', score: 95, tier: 'excellent', last_validated_at: '2026-12-01T00:00:00Z' }, content: { status: 'completed', output: 'Scored' } }],
      ['gs-zero', { tool_name: 'get_workflow_status', tool_call_id: 'gs-zero', quality: { grade: null, score: 0, tier: 'poor', last_validated_at: '2026-12-01T00:00:00Z' }, content: { status: 'completed', output: 'Zero score' } }],
      ['gs-flagged', { tool_name: 'get_workflow_status', tool_call_id: 'gs-flagged', quality: { score: null, tier: 'unscored', grade: null, last_validated_at: null, needs_review: true }, content: { status: 'completed', output: 'Needs review' } }],
      ['gs-plan-stale', { tool_name: 'get_workflow_status', tool_call_id: 'gs-plan-stale', quality: { score: null, tier: 'unscored', grade: null, last_validated_at: null, outdated: false, plan_stale: true }, content: { status: 'completed', output: 'Stale plan' } }],
      ['gs-opt', { tool_name: 'get_workflow_status', tool_call_id: 'gs-opt', quality: { score: null, tier: 'unscored', grade: null, last_validated_at: null, optimization: { status: 'completed', run_uuid: 'o1', pending_recommendation: true } }, content: { status: 'completed', output: 'Opt pending' } }],
      ['gs-alert', { tool_name: 'get_workflow_status', tool_call_id: 'gs-alert', quality: { score: null, tier: 'unscored', grade: null, last_validated_at: null, active_alerts: [{ type: 'accuracy_floor', severity: 'warning', message: 'Drop' }] }, content: { status: 'completed', output: 'Alert' } }],
    ])
    const partitioned = partitionMessageSegments(
      [
        { kind: 'tool_call', call: runCall },
        { kind: 'tool_call', call: sameStatus },
        { kind: 'tool_call', call: unscoredStatus },
        { kind: 'tool_call', call: unmeasuredOutdatedStatus },
        { kind: 'tool_call', call: otherStatus },
        { kind: 'tool_call', call: pausedStatus },
        { kind: 'tool_call', call: qualityStatus },
        { kind: 'tool_call', call: zeroScoreStatus },
        { kind: 'tool_call', call: flaggedStatus },
        { kind: 'tool_call', call: planStaleStatus },
        { kind: 'tool_call', call: optPendingStatus },
        { kind: 'tool_call', call: alertStatus },
        { kind: 'text', content: 'Finished.' },
      ],
      resultMap,
      new Set(),
      new Map(),
    )
    expect(partitioned.lookupReceipts.map(c => c.tool_call_id)).toEqual(['gs-same', 'gs-unscored', 'gs-unmeasured-outdated'])
    expect(partitioned.foregroundReceipts.map(s => (s.kind === 'tool_call' ? s.call.tool_call_id : s.kind))).toEqual([
      'rw-1', 'gs-other', 'gs-paused', 'gs-qual', 'gs-zero', 'gs-flagged', 'gs-plan-stale', 'gs-opt', 'gs-alert',
    ])
  })
})
