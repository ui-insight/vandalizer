import { ValidationNav, type ValidationStage } from '../shared/ValidationNav'
import { ExtractionFieldInstructions } from '../extractions/ExtractionFieldInstructions'
import { useTestCaseSave } from '../../hooks/useTestCaseSave'
import React, { Fragment, useCallback, useEffect, useId, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ExtractionInputs } from './ExtractionInputs'
import './extraction-workspace.css'
import { X, Pencil, Loader2, Copy, Trash2, GripVertical, Plus, ChevronDown, ChevronRight, ChevronUp, Play, TrendingUp, Sparkles, FileText, AlertTriangle, AlertCircle, Eye, Shield, ShieldCheck, Download, Check, PenTool, Wrench, ClipboardCheck, SlidersHorizontal, Clock, Link2, FolderInput } from 'lucide-react'
import { useWorkspace } from '../../contexts/WorkspaceContext'
import { useToast } from '../../contexts/ToastContext'
import { useAuth } from '../../hooks/useAuth'
import { useShareLink } from '../../lib/shareLink'
import { useConfirm } from '../shared/useConfirm'
import { splitFieldTerms } from '../../utils/extractionTerms'
import { useSearchSetItems } from '../../hooks/useExtractions'
import { getProjectDocuments } from '../../api/projects'
import { uploadFile } from '../../api/files'
import {
  getSearchSet,
  updateSearchSet,
  cloneSearchSet,
  deleteSearchSet,
  runExtractionSync,
  buildFromDocument,
  runValidationV2,
  getExtractionQualityHistory,
  getExtractionImprovementSuggestions,
  listTestCases,
  createTestCase,
  deleteTestCase,
  uploadPdfTemplate,
  exportExtractionPdf,
  generateExampleTemplate,
  exportSearchSetUrl,
  downloadValidationResults,
  importSearchSet,
  getExtractionHistory,
} from '../../api/extractions'
import { RunHistoryTab } from './RunHistoryTab'
import { ApiError } from '../../api/client'
import type { ValidationV2Result, QualityHistoryRun, ValidationSource, ExtractionRunHistoryEntry, ExtractionFieldSource, ExtractionSourceMap, CrossFieldRunReport, FieldSupportState, DocumentWarning } from '../../api/extractions'
import { fieldSupportState } from '../../api/extractions'
import { DocumentPickerDialog } from '../shared/DocumentPickerDialog'
import { EditorShareCallout } from '../library/EditorShareCallout'
import { ExtractionAutovalidatePanel } from '../extractions/ExtractionAutovalidatePanel'
import { ExtractionNeedsFieldsNotice } from '../extractions/ExtractionNeedsFieldsNotice'
import { CrossFieldRulesSection } from '../extractions/CrossFieldRulesSection'
import { CrossFieldViolationsPanel } from '../extractions/CrossFieldViolationsPanel'
import { getModels } from '../../api/config'
import { MAX_NAME_LENGTH, normalizeName } from '../../utils/nameValidation'
import { formatPageLocator } from '../../utils/pageLocator'
import type { SearchSet, ModelInfo } from '../../types/workflow'
import { LineChart, Line, XAxis, YAxis, Tooltip, CartesianGrid, ResponsiveContainer } from 'recharts'
import { QualityBadge } from '../library/QualityBadge'
import { QualitySparkline } from '../library/QualitySparkline'
import { QualityRunResults } from './QualityRunResults'
import { qualityChartData } from './qualityChartData'
import { useQualitySparkline } from '../../hooks/useQualitySparkline'
import { getQualityStatus } from '../../api/extractions'
import type { QualityStatus } from '../../api/extractions'
import { relativeTime } from '../../utils/time'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { assertedTierNote } from '../../lib/qualityLabels'
import { saveGeneratedFile, unappliedUploadMessage } from '../../lib/duplicateUpload'
import { conflictFields, expectedValuesFromRun, labelResults, markConflicts, mergeExpectedValues, warningsFromSnapshot } from './extractionRunResults'

marked.setOptions({ breaks: true, gfm: true })

const sleep = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms))

// When the sync run request dies (client timeout, proxy cutoff) the backend
// keeps working and records the run as an activity event. Poll run history
// until that run leaves 'running' and hand back its final record so the panel
// can show the results (or the error) instead of going silent. Returns null
// if the run is still going after 30 minutes.
async function recoverRunFromHistory(searchSetUuid: string): Promise<ExtractionRunHistoryEntry | null> {
  const deadline = Date.now() + 30 * 60_000
  let runId: string | null = null
  while (Date.now() < deadline) {
    try {
      const { runs } = await getExtractionHistory(searchSetUuid, 5)
      // The request that just timed out started the newest run.
      if (!runId) runId = runs[0]?.id ?? null
      const run = runs.find(r => r.id === runId)
      if (run && run.status !== 'running') return run
    } catch {
      // transient fetch failure — keep polling
    }
    await sleep(5000)
  }
  return null
}

type Tab = 'design' | 'tools' | 'validate' | 'advanced' | 'history'

const TABS: { key: Tab; label: string; icon: typeof PenTool }[] = [
  { key: 'design', label: 'Design', icon: PenTool },
  { key: 'tools', label: 'Tools', icon: Wrench },
  { key: 'validate', label: 'Validate', icon: ClipboardCheck },
  { key: 'advanced', label: 'Advanced', icon: SlidersHorizontal },
  { key: 'history', label: 'History', icon: Clock },
]

interface ExtractionConfig {
  mode?: 'one_pass' | 'two_pass'
  one_pass?: { thinking?: boolean; structured?: boolean; model?: string }
  two_pass?: {
    pass1?: { thinking?: boolean; structured?: boolean; model?: string }
    pass2?: { thinking?: boolean; structured?: boolean; model?: string }
  }
  key_chunking?: { enabled?: boolean; max_keys?: number }
  repetition?: { enabled?: boolean }
}

/** Shown on a teammate's extraction: it can be run, not changed (#1164). */
export function NotYoursNotice({ cloning, onClone }: { cloning: boolean; onClone: () => void }) {
  return (
    <div role="note" style={{
      margin: '0 var(--workspace-space-24) var(--workspace-space-8)', padding: 'var(--workspace-space-8) var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', color: '#1f2937',
      backgroundColor: '#f3f4f6', borderRadius: 'var(--workspace-radius-small)', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)',
      border: '1px solid #d1d5db',
    }}>
      <span style={{ flex: 1 }}>
        You can run this extraction, but only its creator or a team admin can change it. Changes you make here won't be saved. Make a copy to edit your own.
      </span>
      <button type="button" onClick={onClone} disabled={cloning} style={{
        padding: 'var(--workspace-space-4) var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', fontWeight: 700, fontFamily: 'inherit',
        borderRadius: 'var(--workspace-radius-small)', border: '1px solid #4b5563', backgroundColor: '#fff', color: '#1f2937',
        cursor: 'pointer', whiteSpace: 'nowrap', opacity: cloning ? 0.6 : 1,
      }}>
        {cloning ? 'Copying...' : 'Make a copy to edit'}
      </button>
    </div>
  )
}

export function ExtractionEditorPanel() {
  const queryClient = useQueryClient()
  const { openExtractionId, extractionOpenSignal, openExtraction, closeExtraction, selectedDocUuids, selectedDocNames, setSelectedDocUuids, setSelectedDocNames, setHighlightTerms, viewDocument, bumpActivitySignal, consumeExtractionResults, activeProjectUuid, activeProjectRootFolder } = useWorkspace()
  const { toast } = useToast()
  const { user } = useAuth()
  const shareLink = useShareLink()
  const confirm = useConfirm()
  const [searchSet, setSearchSet] = useState<SearchSet | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [activeTab, setActiveTab] = useState<Tab>('design')
  const [editingTitle, setEditingTitle] = useState(false)
  const [titleDraft, setTitleDraft] = useState('')
  const [newTerm, setNewTerm] = useState('')
  const [addingFields, setAddingFields] = useState(false)
  const [addError, setAddError] = useState<string | null>(null)
  const addingFieldsRef = useRef(false)
  const [running, setRunning] = useState(false)
  const runPending = useRef(false)
  const [runError, setRunError] = useState<string | null>(null)
  const [resultSets, setResultSets] = useState<Record<string, string>[]>([])
  // Per-field source info, index-aligned with resultSets.
  const [resultSourceSets, setResultSourceSets] = useState<ExtractionSourceMap[]>([])
  const [resultDocNames, setResultDocNames] = useState<string[]>([])
  // The models the shown run used — the CSV export's Model column.
  const [resultModels, setResultModels] = useState<string[]>([])
  const [activeResultIdx, setActiveResultIdx] = useState(0)
  const [combinedContext, setCombinedContext] = useState(false)
  // Cross-field rule outcomes for the last run. null = the set defines no
  // rules; an empty-failure report is a different thing from no report.
  // Index-aligned with resultSets. The strip shows the report for the set the
  // user is actually looking at — a single merged report over a multi-document
  // run describes the last document and nothing else.
  const [crossFieldSets, setCrossFieldSets] = useState<(CrossFieldRunReport | null)[]>([])
  // Per-document caveats about the INPUT this run read (partial OCR, sparse
  // or garbled text, a document that contributed nothing). Computed, stored
  // and API-served since partial-OCR disclosure shipped, but never rendered —
  // an extraction over a half-converted package looked identical to one over
  // a clean document (#803).
  const [documentWarnings, setDocumentWarnings] = useState<DocumentWarning[]>([])

  const results = resultSets[activeResultIdx] ?? {}
  const resultSources = resultSourceSets[activeResultIdx] ?? {}
  const [attachingTemplate, setAttachingTemplate] = useState(false)
  const [generatingTemplate, setGeneratingTemplate] = useState(false)
  const [exportingPdf, setExportingPdf] = useState(false)
  const templateInputRef = useRef<HTMLInputElement>(null)
  const importDefInputRef = useRef<HTMLInputElement>(null)
  const tabBarRef = useRef<HTMLDivElement>(null)
  const [tabsCompact, setTabsCompact] = useState(false)

  useEffect(() => {
    const el = tabBarRef.current
    if (!el) return
    const observer = new ResizeObserver(entries => {
      for (const entry of entries) {
        setTabsCompact(entry.contentRect.width < 640)
      }
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [loading])

  const [qualityStatus, setQualityStatus] = useState<QualityStatus | null>(null)
  const [nudgeDismissed, setNudgeDismissed] = useState(false)
  const { scores: sparklineScores, refresh: refreshSparkline } = useQualitySparkline('search_set', openExtractionId ?? undefined)

  const { items, loading: itemsLoading, refresh: refreshItems, add, remove, update, reorder } =
    useSearchSetItems(openExtractionId)

  // Background refresh — does NOT set loading:true so ValidateTab state is preserved
  const refresh = useCallback(async () => {
    if (!openExtractionId) return
    setLoadError(null)
    try {
      const ss = await getSearchSet(openExtractionId)
      setSearchSet(ss)
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load this extraction.')
      // silent — don't clear searchSet on refresh failure
    }
    refreshSparkline()
    getQualityStatus(openExtractionId).then(setQualityStatus).catch(() => {})
  }, [openExtractionId, refreshSparkline])

  // Initial load — shows spinner and restores any pending results from activity rail.
  // extractionOpenSignal reruns this when a rail click re-opens the extraction
  // that's already on screen (e.g. switching between two runs of it), since
  // openExtractionId alone doesn't change in that case.
  useEffect(() => {
    if (!openExtractionId) return
    setLoading(true)
    setLoadError(null)
    const pending = consumeExtractionResults()
    const pendingValues = pending && Object.keys(pending.values).length > 0
    setResultSets(pending && pendingValues
      ? [markConflicts(pending.values, conflictFields(pending.documentWarnings ?? [], null))]
      : [])
    setResultSourceSets(pending && pendingValues ? [pending.sources ?? {}] : [])
    setResultDocNames([])
    setResultModels([])
    setActiveResultIdx(0)
    // A previous run's rule outcomes must not sit under a new run's values —
    // the run path already resets this; the open path (rail click, or a
    // different set entirely) did not, so a red "2 of 3 failed" strip survived
    // onto a run that never produced it. A run reopened from the rail carries
    // its own verdict in the same snapshot as its values, so restore that
    // rather than clearing to nothing: values without the strip re-open a run
    // that failed a rule looking exactly like one that passed.
    setCrossFieldSets(pending?.crossFieldSets ?? [])
    // Same rule as the strip above: a previous run's caveats must not sit
    // over a different run's values. Restored from the handoff when the run
    // is being reopened, so its disclosure comes back with its values.
    setDocumentWarnings(pending?.documentWarnings ?? [])
    setActiveTab('design')
    getSearchSet(openExtractionId)
      .then(setSearchSet)
      .catch(reason => { setSearchSet(null); setLoadError(reason instanceof Error ? reason.message : 'Could not load this extraction.') })
      .finally(() => setLoading(false))
    refreshSparkline()
    getQualityStatus(openExtractionId).then(setQualityStatus).catch(() => {})
  }, [openExtractionId, extractionOpenSignal, refreshSparkline])

  // Nudge dismissal state
  useEffect(() => {
    if (!openExtractionId) return
    const key = `quality-nudge-dismissed-${openExtractionId}`
    setNudgeDismissed(!!localStorage.getItem(key))
  }, [openExtractionId])

  // Block edits on verified extractions for non-examiners. Returns true if blocked.
  const blockedByVerified = (): boolean => {
    if (searchSet?.verified && !user?.is_examiner) {
      toast('This extraction is shared with everyone — make a copy to edit', 'error')
      return true
    }
    return false
  }

  // --- Title editing ---
  const startEditTitle = () => {
    if (blockedByVerified()) return
    setTitleDraft(searchSet?.title ?? '')
    setEditingTitle(true)
  }

  const saveTitle = async () => {
    setEditingTitle(false)
    const cleanTitle = normalizeName(titleDraft)
    if (!openExtractionId || cleanTitle === searchSet?.title) return
    if (blockedByVerified()) return
    try {
      await updateSearchSet(openExtractionId, { title: cleanTitle || searchSet?.title })
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Failed to rename', 'error')
    }
    refresh()
  }

  // --- Add item ---
  // Commas separate fields, as in the workflow task's field input, so a pasted
  // "PI Name, Institution, Total Budget" becomes three fields.
  const addTerms = async (text: string) => {
    if (!text.trim() || addingFieldsRef.current) return
    if (blockedByVerified()) return
    const terms = splitFieldTerms(text, items.map(i => i.searchphrase))
    if (terms.length === 0) {
      toast('Already in this extraction', 'info')
      return
    }
    addingFieldsRef.current = true
    setAddingFields(true)
    setAddError(null)
    let completed = 0
    try {
      for (const term of terms) { await add(term); completed++ }
      setNewTerm('')
    } catch (reason) {
      setNewTerm(terms.slice(completed).join(', '))
      setAddError(reason instanceof Error ? reason.message : 'Could not save these fields. Try Add again.')
    } finally {
      addingFieldsRef.current = false
      setAddingFields(false)
    }
  }

  const handleAddItem = () => addTerms(newTerm)

  // --- Run ---
  const handleRun = async () => {
    if (!openExtractionId || runPending.current) return
    runPending.current = true
    setRunning(true)
    setRunError(null)
    // Default to the whole project when nothing is explicitly selected, so you
    // can run an extraction "on the project" without hand-picking files.
    let docUuids = selectedDocUuids
    if (docUuids.length === 0) {
      if (!activeProjectUuid) { runPending.current = false; setRunning(false); return }
      try {
        docUuids = (await getProjectDocuments(activeProjectUuid)).document_uuids
      } catch (reason) {
        setRunError(reason instanceof Error ? reason.message : 'Could not load project files. Try again.')
        runPending.current = false
        setRunning(false)
        return
      }
      if (docUuids.length === 0) {
        toast('No files in this project to run on yet', 'info')
        runPending.current = false
        setRunning(false)
        return
      }
    }
    setRunning(true)
    // Bump activity signal now so the side rail starts polling immediately and
    // picks up the running record the backend creates — otherwise no entry
    // shows until this sync request returns.
    bumpActivitySignal()
    // A previous run's rule outcomes must not sit under a new run's values.
    setCrossFieldSets([])
    setDocumentWarnings([])
    // Snapshot doc names at run time so exports stay correct if the user
    // changes selection afterward.
    const runDocNames: string[] = combinedContext && docUuids.length > 1
      ? [`Combined (${docUuids.length} docs)`]
      : docUuids.map(uuid => selectedDocNames[uuid] ?? uuid)
    try {
      const resp = await runExtractionSync({
        search_set_uuid: openExtractionId,
        document_uuids: docUuids,
        combined_context: combinedContext,
      })
      // Build result sets — one per entity object returned. `sources` from
      // the backend is index-aligned with `results`.
      const sets: Record<string, string>[] = []
      const srcSets: ExtractionSourceMap[] = []
      // Named by the document each result came from, not by position: a
      // document can return no result or several (#1280).
      const names = labelResults({
        count: resp.results?.length ?? 0,
        resultDocuments: resp.result_documents,
        docUuids,
        nameOf: uuid => selectedDocNames[uuid] ?? uuid,
        combinedLabel: combinedContext && docUuids.length > 1 ? runDocNames[0] : null,
      })
      const setNames: string[] = []
      if (resp.results && resp.results.length > 0) {
        resp.results.forEach((entity, i) => {
          if (typeof entity === 'object' && entity !== null) {
            const map: Record<string, string> = {}
            for (const [k, v] of Object.entries(entity as Record<string, unknown>)) {
              map[k] = v === null ? 'N/A' : String(v)
            }
            // A field a spreadsheet's parts disagreed on reads as a
            // conflict, not as "N/A".
            sets.push(markConflicts(map, conflictFields(resp.document_warnings ?? [], resp.result_documents?.[i] ?? null)))
            srcSets.push(resp.sources?.[i] ?? {})
            setNames.push(names[i] ?? `Result ${i + 1}`)
          }
        })
      }
      const finalSets = sets.length > 0 ? sets : [{}]
      if (sets.length === 0) {
        // A run that returned nothing is recorded as failed (with this reason)
        // in History — say that, rather than pointing at details that aren't
        // there.
        toast(resp.error || 'Extraction returned no values. The run is recorded as failed in the History tab.', 'error')
      }
      setResultSets(finalSets)
      setResultSourceSets(sets.length > 0 ? srcSets : [{}])
      setResultDocNames(sets.length > 0 ? setNames : [runDocNames.length === 1 ? runDocNames[0] : 'Result 1'])
      setCrossFieldSets(resp.cross_field_sets ?? (resp.cross_field ? [resp.cross_field] : []))
      setDocumentWarnings(resp.document_warnings ?? [])
      setResultModels(resp.models ?? [])
      setActiveResultIdx(0)
    } catch (err) {
      if (err instanceof ApiError && err.status === 0) {
        // The request timed out but the backend run is still going. Keep the
        // progress UI up and recover the results from run history so they
        // land here instead of only in the History tab.
        const run = await recoverRunFromHistory(openExtractionId)
        if (run?.status === 'completed') {
          const snap = run.result_snapshot as { normalized?: Record<string, unknown>; sources?: ExtractionSourceMap; cross_field?: CrossFieldRunReport | null; cross_field_sets?: (CrossFieldRunReport | null)[] } | undefined
          const map: Record<string, string> = {}
          for (const [k, v] of Object.entries(snap?.normalized ?? {})) {
            map[k] = v === null ? 'N/A' : String(v)
          }
          setResultSets([markConflicts(map, conflictFields(warningsFromSnapshot(snap), null))])
          setResultSourceSets([snap?.sources ?? {}])
          setCrossFieldSets(
            snap?.cross_field_sets ?? (snap?.cross_field ? [snap.cross_field] : []),
          )
          // The caveats stored with the values come back with them: a run
          // recovered this way is as likely as any to be a spreadsheet read
          // in parts, since that is what takes long enough to time out.
          setDocumentWarnings(warningsFromSnapshot(snap))
          // The history snapshot merges all documents into one value map, so
          // a multi-doc run recovers as a single combined result set.
          setResultDocNames([docUuids.length > 1 ? `Combined (${docUuids.length} docs)` : runDocNames[0] ?? 'Result 1'])
          setResultModels(run.models ?? [])
          setActiveResultIdx(0)
        } else if (run) {
          toast(`Extraction failed: ${run.error || 'unknown error'}`, 'error')
        } else {
          toast('This run is taking unusually long — it is still working, and results will appear in the History tab when it finishes', 'info')
        }
      } else {
        setRunError(err instanceof Error ? err.message : 'Extraction failed. Your selection is kept; try again.')
      }
    } finally {
      runPending.current = false
      setRunning(false)
      bumpActivitySignal()
    }
  }

  // Inspect evidence independently of copying a value. Older runs fall back
  // to a text search; a located passage is not a guarantee of correctness.
  const handleValueClick = (field: string, value: string) => {
    const src: ExtractionFieldSource | undefined = resultSources[field]
    const support = src ? fieldSupportState(src) : undefined
    if (support === 'quote_unsupported' && src?.quote) {
      // The passage is real, so still take the reader to it — seeing the
      // sentence that does NOT say what the value claims is the fastest way
      // to catch the error.
      const highlight = {
        terms: [src.quote],
        page: src.page ?? null,
        pageApproximate: src.page_approximate ?? false,
      }
      if (src.document_uuid) {
        viewDocument(src.document_uuid, src.document_title ?? 'Document', highlight)
      } else {
        setHighlightTerms(highlight.terms, highlight.page, highlight.pageApproximate)
      }
      // Same phase gate as the badge: while the check's false-positive rate is
      // unmeasured, this says the automatic check could not confirm the value,
      // not that the passage contradicts it.
      toast(
        ALARM_ON_UNSUPPORTED_QUOTE
          ? "The cited passage doesn't contain this value — check it before relying on it"
          : "This value couldn't be confirmed against the cited passage — read it and check",
        ALARM_ON_UNSUPPORTED_QUOTE ? 'error' : 'info',
      )
      return
    }
    if (src && src.verified && src.quote) {
      const highlight = {
        terms: [src.quote],
        page: src.page ?? null,
        // The badge the user just clicked already reads "p. ~12" when the page
        // is interpolated; the viewer must not then assert it as fact.
        pageApproximate: src.page_approximate ?? false,
      }
      if (src.document_uuid) {
        // Routes through the open-document request so this works even when
        // the source document isn't the one currently in the viewer.
        viewDocument(src.document_uuid, src.document_title ?? 'Document', highlight)
      } else {
        setHighlightTerms(highlight.terms, highlight.page, highlight.pageApproximate)
      }
      return
    }
    if (src) {
      setHighlightTerms([])
      // Derive the message from the same state the badge renders. A sidecar
      // carrying verified=true with no quote used to land here and toast "No
      // source found" while the badge beside it read "unconfirmed" — two
      // surfaces giving contradictory reasons for the same field.
      toast(
        support === 'unverified' || support === undefined
          ? "No source found — this value couldn't be traced back to the document, so double-check it before relying on it"
          : "This value couldn't be confirmed against the document — double-check it before relying on it",
        'info',
      )
      return
    }
    // Legacy run without source data — search for the value's own wording,
    // minus any markdown emphasis the model wrapped it in.
    setHighlightTerms([value.replace(/^[\s*_`]+|[\s*_`]+$/g, '')])
  }

  // --- Export ---
  const buildBatchPayload = () =>
    resultSets.map((set, i) => ({
      document: resultDocNames[i] ?? `Result ${i + 1}`,
      values: set,
    }))

  const handleExportCopy = () => {
    const payload = resultSets.length > 1 ? buildBatchPayload() : results
    navigator.clipboard.writeText(JSON.stringify(payload, null, 2))
      .then(() => toast('Results copied to clipboard', 'success'))
      .catch(() => toast('Failed to copy to clipboard', 'error'))
  }

  const handleExportJSON = () => {
    const exportData = resultSets.length > 1 ? buildBatchPayload() : results
    const blob = new Blob([JSON.stringify(exportData, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `extraction-${searchSet?.title || 'results'}-${new Date().toISOString().slice(0, 10)}.json`
    a.click()
    URL.revokeObjectURL(url)
    toast('JSON downloaded', 'success')
  }

  const buildResultsCSV = (): string => {
    const escape = (v: string) => `"${v.replace(/"/g, '""')}"`
    const allSets = resultSets.length > 0 ? resultSets : [results]
    // Union of keys across all sets, preserving the first set's order.
    const seen = new Set<string>()
    const keys: string[] = []
    for (const set of allSets) {
      for (const k of Object.keys(set)) {
        if (!seen.has(k)) { seen.add(k); keys.push(k) }
      }
    }
    // One row per document, fields as columns, with a leading Document column
    // and, when the run recorded it, the model that produced the values.
    const model = resultModels.join('; ')
    const header = [escape('Document'), ...(model ? [escape('Model')] : []), ...keys.map(escape)].join(',')
    const rows = allSets.map((set, i) => {
      const docName = resultDocNames[i] ?? (allSets.length === 1 ? '' : `Result ${i + 1}`)
      return [escape(docName), ...(model ? [escape(model)] : []), ...keys.map(k => escape(String(set[k] ?? '')))].join(',')
    })
    return header + '\n' + rows.join('\n') + '\n'
  }

  const handleExportCSV = () => {
    const blob = new Blob([buildResultsCSV()], { type: 'text/csv' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `extraction-${searchSet?.title || 'results'}-${new Date().toISOString().slice(0, 10)}.csv`
    a.click()
    URL.revokeObjectURL(url)
    toast('CSV downloaded', 'success')
  }

  // Save results back into the project as a CSV file. It rides the normal
  // upload pipeline → gets indexed → becomes answerable in project chat.
  // This closes the extraction half of the enrich flywheel.
  const handleSaveToProject = async () => {
    if (!activeProjectRootFolder) return
    try {
      const base64 = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve((reader.result as string).split(',')[1] ?? '')
        reader.onerror = reject
        reader.readAsDataURL(new Blob([buildResultsCSV()], { type: 'text/csv' }))
      })
      const stem = `${searchSet?.title || 'extraction'}-results-${new Date().toISOString().slice(0, 10)}`
      // A second save on the same day carried new results and said "Saved"
      // while the project kept the morning's CSV (the server keeps an
      // existing file of the same name and stores nothing).
      const saved = await saveGeneratedFile(
        fileName => uploadFile({ contentAsBase64String: base64, fileName, extension: 'csv', folder: activeProjectRootFolder }),
        stem, 'csv',
      )
      if (saved.outcome === 'refused') {
        toast(unappliedUploadMessage(saved.fileName, saved.result), 'error')
        return
      }
      if (saved.outcome === 'identical') {
        toast('These results are already saved in the project. Nothing was changed.', 'info')
        return
      }
      toast('Saved to project. Indexing for chat…', 'success')
      bumpActivitySignal()
    } catch (e) {
      toast(e instanceof Error ? e.message : 'Failed to save to project', 'error')
    }
  }

  // --- Tools ---
  const [cloning, setCloning] = useState(false)
  const handleClone = async () => {
    if (!openExtractionId || cloning) return
    setCloning(true)
    try {
      const cloned = await cloneSearchSet(openExtractionId)
      openExtraction(cloned.uuid)
      toast('Extraction cloned', 'success')
    } catch {
      toast('Failed to clone extraction', 'error')
    } finally {
      setCloning(false)
    }
  }

  const handleDelete = async () => {
    if (!openExtractionId) return
    const ok = await confirm({
      title: 'Delete extraction?',
      message: (
        <>
          Are you sure you want to delete <strong>{searchSet?.title || 'this extraction'}</strong>? This action cannot be undone.
        </>
      ),
      confirmLabel: 'Delete',
      destructive: true,
    })
    if (!ok) return
    await deleteSearchSet(openExtractionId)
    closeExtraction()
  }

  const [buildingFromDoc, setBuildingFromDoc] = useState(false)
  const [buildError, setBuildError] = useState<string | null>(null)
  const handleBuildFromDocument = async () => {
    if (!openExtractionId || selectedDocUuids.length === 0) return
    setBuildingFromDoc(true)
    setBuildError(null)
    try {
      await buildFromDocument(openExtractionId, selectedDocUuids)
      refreshItems()
      setActiveTab('design')
    } catch (reason) {
      setBuildError(reason instanceof Error ? reason.message : 'Could not build fields. Try again.')
    } finally {
      setBuildingFromDoc(false)
    }
  }

  // Persisted next to the Attach Template card: the failure explanation is
  // two sentences long, which a toast doesn't hold on screen long enough for.
  const [templateError, setTemplateError] = useState<string | null>(null)
  const handleAttachTemplate = async (file: File) => {
    if (!openExtractionId) return
    setTemplateError(null)
    setAttachingTemplate(true)
    try {
      const ss = await uploadPdfTemplate(openExtractionId, file)
      setSearchSet(ss)
      refreshItems()
      setActiveTab('design')
      toast(
        ss.item_count
          ? `Template attached — ${ss.item_count} field${ss.item_count === 1 ? '' : 's'} generated from the PDF form`
          : 'Template attached',
        'success',
      )
    } catch (err) {
      // The common failure is a PDF with no form fields (422). It used to
      // reject silently: nothing awaited this promise, so the button just sat
      // there and the upload looked broken.
      const message = err instanceof ApiError ? err.message : 'Could not attach the template'
      setTemplateError(message)
    } finally {
      setAttachingTemplate(false)
    }
  }

  const handleGenerateTemplate = async () => {
    if (!openExtractionId) return
    setGeneratingTemplate(true)
    setTemplateError(null)
    try {
      await generateExampleTemplate(openExtractionId)
      await refresh()
      refreshItems()
    } catch (reason) {
      setTemplateError(reason instanceof Error ? reason.message : 'Could not generate the template. Try again.')
    } finally {
      setGeneratingTemplate(false)
    }
  }

  const handleExportPdf = async () => {
    if (!openExtractionId) return
    setExportingPdf(true)
    try {
      await exportExtractionPdf(openExtractionId, results, [])
    } catch (err) {
      toast(err instanceof Error ? err.message : 'PDF export failed', 'error')
    } finally {
      setExportingPdf(false)
    }
  }

  // --- Advanced config ---
  const config: ExtractionConfig = (searchSet?.extraction_config as ExtractionConfig) ?? {}

  const useDefaults = Object.keys(searchSet?.extraction_config ?? {}).length === 0

  const saveConfig = async (next: ExtractionConfig) => {
    if (!openExtractionId) return
    await updateSearchSet(openExtractionId, { extraction_config: next as Record<string, unknown> })
    refresh()
  }

  const setUseDefaults = (checked: boolean) => {
    if (checked) {
      saveConfig({} as ExtractionConfig)
    } else {
      saveConfig({ mode: 'one_pass' })
    }
  }

  // --- Render ---
  if (loading) {
    return (
      <div className="flex h-full flex-col" style={{ backgroundColor: '#fff' }}>
        <PanelHeader title="Loading..." onClose={closeExtraction} />
        <div role="status" style={{ padding: 40, textAlign: 'center', color: '#59616b', fontSize: 'var(--workspace-font-control)' }}>
          Loading extraction...
        </div>
      </div>
    )
  }

  if (!searchSet) {
    return (
      <div className="flex h-full flex-col" style={{ backgroundColor: '#fff' }}>
        <PanelHeader title="Extraction" onClose={closeExtraction} />
        <div role="alert" style={{ padding: 'var(--workspace-space-24)', textAlign: 'center', color: '#b91c1c', fontSize: 'var(--workspace-font-control)' }}><p>{loadError || 'Extraction unavailable.'}</p><button type="button" onClick={async () => { setLoading(true); await refresh(); setLoading(false) }} style={{ marginTop: 'var(--workspace-space-12)' }}>Retry extraction</button><p style={{ marginTop: 'var(--workspace-space-12)', color: '#59616b' }}>Close this panel to return to your Library.</p></div>
      </div>
    )
  }

  const hasResults = Object.keys(results).length > 0

  return (
    <div className={`extraction-editor flex h-full min-w-0 flex-col${tabsCompact ? ' extraction-compact' : ''}`} style={{ backgroundColor: '#fff' }}>
      {/* Header */}
      <div
        className="extraction-header"
        style={{
          display: 'flex',
          flexWrap: tabsCompact ? 'wrap' : undefined,
          gap: tabsCompact ? 6 : 0,
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: tabsCompact ? 12 : "var(--workspace-space-16) var(--workspace-space-24) var(--workspace-space-8)",
          backgroundColor: '#fff',
          flexShrink: 0,
        }}
      >
        <div className="extraction-heading" style={{ flex: 1, minWidth: 0 }}>
          {editingTitle ? (
            <input
              autoFocus
              aria-label="Extraction title"
              value={titleDraft}
              maxLength={MAX_NAME_LENGTH}
              onChange={(e) => setTitleDraft(e.target.value)}
              onBlur={saveTitle}
              onKeyDown={(e) => e.key === 'Enter' && saveTitle()}
              style={{
                fontSize: tabsCompact ? 16 : 'var(--workspace-font-section-title)',
                fontWeight: 600,
                color: '#202124',
                border: "1px solid var(--workspace-border)",
                borderRadius: 'var(--workspace-radius-small)',
                padding: "var(--workspace-space-4) var(--workspace-space-8)",
                outline: 'none',
                width: '100%',
                fontFamily: 'inherit',
              }}
            />
          ) : (
            <div className="extraction-title-row" style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--workspace-space-8)' }}>
              <span className="extraction-title" title={searchSet.title}
                style={{
                  fontSize: tabsCompact ? 16 : 'var(--workspace-font-section-title)',
                  fontWeight: 600,
                  color: '#202124',
                  letterSpacing: '-0.01em',
                  minWidth: 0, overflowWrap: 'anywhere',
                }}
              >
                {searchSet.title}
              </span>
              <button
                type="button"
                onClick={startEditTitle}
                aria-label="Edit title"
                title="Edit title"
                style={{
                  background: 'none',
                  border: 'none',
                  cursor: 'pointer',
                  padding: 'var(--workspace-space-4)',
                  color: '#526071',
                  display: 'flex',
                  flexShrink: 0,
                }}
              >
                <Pencil style={{ width: 14, height: 14 }} aria-hidden="true" />
              </button>
              <QualityBadge
                tier={qualityStatus ? qualityStatus.tier : searchSet.quality_tier}
                score={qualityStatus ? qualityStatus.score : searchSet.quality_score ?? null}
                asserted={!!qualityStatus?.tier_asserted}
                regressionPending={qualityStatus?.regression_pending_review ?? searchSet.regression_pending_review}
                lastValidatedAt={qualityStatus?.last_validated_at ?? searchSet.last_validated_at}
                testCaseCount={qualityStatus?.num_test_cases}
                outdated={qualityStatus?.stale || qualityStatus?.config_changed || qualityStatus?.model_changed || qualityStatus?.test_cases_changed}
              />
              {sparklineScores.length >= 2 && <QualitySparkline scores={sparklineScores} />}
              {searchSet.last_validated_at && (
                <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', whiteSpace: 'nowrap' }}>
                  Validated {relativeTime(searchSet.last_validated_at)}
                </span>
              )}
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={() => shareLink('extraction', searchSet.uuid, searchSet.title)}
          title="Copy share link"
          aria-label="Copy share link"
          className="extraction-share"
          style={{
            background: 'none',
            border: 'none',
            cursor: 'pointer',
            padding: 'var(--workspace-space-4)',
            borderRadius: 'var(--workspace-radius-small)',
            color: '#5f6368',
            display: 'flex',
            flexShrink: 0,
          }}
        >
          <Link2 style={{ width: 18, height: 18 }} aria-hidden="true" />
        </button>
        <button
          type="button"
          onClick={closeExtraction}
          aria-label="Close extraction"
          className="extraction-close"
          title="Close"
          style={{
            background: 'none',
            border: 'none',
            cursor: 'pointer',
            padding: 'var(--workspace-space-4)',
            borderRadius: 'var(--workspace-radius-small)',
            color: '#5f6368',
            display: 'flex',
            flexShrink: 0,
          }}
        >
          <X style={{ width: 20, height: 20 }} aria-hidden="true" />
        </button>
      </div>

      {/* Verified extraction notice */}
      {searchSet.verified && (
        <div style={{
          margin: "0 var(--workspace-space-24) var(--workspace-space-8)", padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', color: '#78350f',
          backgroundColor: '#fef3c7', borderRadius: 'var(--workspace-radius-small)', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)',
          border: '1px solid #fde68a',
        }}>
          <ShieldCheck style={{ width: 14, height: 14, flexShrink: 0, color: '#b45309' }} />
          <span style={{ flex: 1 }}>
            This is a verified extraction. Make a copy to edit it; your edits won't affect the verified version.
          </span>
          <button
            onClick={handleClone}
            disabled={cloning}
            style={{
              padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 700, fontFamily: 'inherit',
              borderRadius: 'var(--workspace-radius-small)', border: '1px solid #b45309',
              backgroundColor: '#fff7ed', color: '#78350f', cursor: 'pointer',
              whiteSpace: 'nowrap', opacity: cloning ? 0.6 : 1,
            }}
          >
            {cloning ? 'Copying...' : 'Make a copy to edit'}
          </button>
        </div>
      )}

      {!searchSet.verified && searchSet.can_manage === false && (
        <NotYoursNotice cloning={cloning} onClone={handleClone} />
      )}

      {/* Tab bar */}
      <div
        ref={tabBarRef}
        className="extraction-tabs"
        role="tablist"
        aria-label="Extraction editor sections"
        style={{
          display: 'flex',
          gap: 0,
          flexWrap: 'wrap',
          borderBottom: "1px solid var(--workspace-border)",
          paddingLeft: tabsCompact ? 8 : 24,
          flexShrink: 0,
        }}
      >
        {TABS.map(({ key: tab, label, icon: TabIcon }) => {
          const isActive = activeTab === tab
          // Colored dot for validate tab
          let tabDot: string | null = null
          if (tab === 'validate' && qualityStatus) {
            if (qualityStatus.status === 'unvalidated') tabDot = '#9ca3af'
            else if (qualityStatus.stale || qualityStatus.drift_reasons?.length) tabDot = '#eab308'
            else if (qualityStatus.score != null && qualityStatus.score < 50) tabDot = '#b91c1c'
          }
          return (
            <button
              key={tab}
              type="button"
              role="tab"
              id={`extraction-tab-${tab}`}
              aria-selected={isActive}
              aria-controls={`extraction-tabpanel-${tab}`}
              tabIndex={isActive ? 0 : -1}
              onClick={() => setActiveTab(tab)}
              onKeyDown={(e) => {
                const keys = TABS.map(t => t.key)
                const idx = keys.indexOf(tab)
                let next = idx
                if (e.key === 'ArrowRight') next = (idx + 1) % keys.length
                else if (e.key === 'ArrowLeft') next = (idx - 1 + keys.length) % keys.length
                else if (e.key === 'Home') next = 0
                else if (e.key === 'End') next = keys.length - 1
                else return
                e.preventDefault()
                setActiveTab(keys[next])
                tabBarRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus()
              }}
              title={label}
              aria-label={label}
              style={{
                padding: tabsCompact ? '8px 6px' : '10px 16px',
                fontSize: tabsCompact ? 12 : 'var(--workspace-font-control)',
                fontWeight: isActive ? 600 : 400,
                fontFamily: 'inherit',
                color: isActive ? '#202124' : '#5f6368',
                background: 'none',
                border: 'none',
                borderBottom: isActive ? '2px solid #202124' : '2px solid transparent',
                cursor: 'pointer',
                transition: 'color 0.15s',
                display: 'flex',
                alignItems: 'center',
                gap: 'var(--workspace-space-6)',
              }}
            >
              {!tabsCompact && <TabIcon style={{ width: 14, height: 14 }} aria-hidden="true" />}
              {label}
              {tabDot && !tabsCompact && (
                <span aria-hidden="true" style={{
                  width: 6, height: 6, borderRadius: '50%',
                  backgroundColor: tabDot, display: 'inline-block',
                }} />
              )}
            </button>
          )
        })}
      </div>

      {/* Tab content — all tabs stay mounted to preserve state */}
      <div role="tabpanel" tabIndex={0} id="extraction-tabpanel-design" aria-labelledby="extraction-tab-design" hidden={activeTab !== 'design'} style={{ flex: 1, overflowY: 'auto', minHeight: 0, display: activeTab === 'design' ? undefined : 'none' }}>
        <ExtractionInputs
          documents={selectedDocUuids.map(uuid => ({ uuid, title: selectedDocNames[uuid] ?? uuid }))}
          usesProjectFiles={Boolean(activeProjectUuid)}
          combined={combinedContext}
          onCombinedChange={setCombinedContext}
          onAdd={documents => {
            setSelectedDocUuids(previous => [...new Set([...previous, ...documents.map(doc => doc.uuid)])])
            setSelectedDocNames(previous => ({ ...previous, ...Object.fromEntries(documents.map(doc => [doc.uuid, doc.title])) }))
          }}
          onRemove={uuid => setSelectedDocUuids(previous => previous.filter(id => id !== uuid))}
        />
        <DesignTab
          items={items}
          onAddFields={addTerms}
          onOpenTools={() => setActiveTab('tools')}
          onValidate={() => setActiveTab('validate')}
          itemsLoading={itemsLoading}
          results={results}
          hasResults={hasResults}
          running={running}
          config={config}
          docCount={selectedDocUuids.length}
          onExportCSV={handleExportCSV}
          onExportJSON={handleExportJSON}
          onExportCopy={handleExportCopy}
          onSaveToProject={activeProjectRootFolder ? handleSaveToProject : undefined}
          onRemoveItem={remove}
          onUpdateItem={update}
          onReorder={reorder}
          searchSetUuid={openExtractionId ?? undefined}
          onValueClick={handleValueClick}
          sources={resultSources}
          crossField={crossFieldSets[activeResultIdx] ?? null}
          documentWarnings={documentWarnings}
          resultSets={resultSets}
          resultDocNames={resultDocNames}
          activeResultIdx={activeResultIdx}
          onSetActiveResultIdx={setActiveResultIdx}
        />
      </div>
      {/* Hidden file inputs — kept outside tab panels so they remain mounted regardless of active tab */}
      <input
        ref={templateInputRef}
        type="file"
        accept=".pdf"
        aria-label="Attach template PDF"
        style={{ display: 'none' }}
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) handleAttachTemplate(f)
          e.target.value = ''
        }}
      />
      <input
        ref={importDefInputRef}
        type="file"
        accept=".json"
        aria-label="Import extraction definition JSON"
        style={{ display: 'none' }}
        onChange={async (e) => {
          const f = e.target.files?.[0]
          if (!f) return
          e.target.value = ''
          try {
            const result = await importSearchSet(f, openExtractionId ?? undefined)
            await queryClient.invalidateQueries({ queryKey: ['searchSets'] })
            if (openExtractionId) {
              await refresh()
              await refreshItems()
            } else {
              openExtraction(result.uuid)
            }
            toast('Extraction imported successfully', 'success')
          } catch (err: unknown) {
            toast(err instanceof Error ? err.message : 'Import failed', 'error')
          }
        }}
      />
      <div role="tabpanel" id="extraction-tabpanel-tools" aria-labelledby="extraction-tab-tools" hidden={activeTab !== 'tools'} style={{ flex: 1, overflowY: 'auto', minHeight: 0, display: activeTab === 'tools' ? undefined : 'none' }}>
        <ToolsTab
          onClone={handleClone}
          onDelete={handleDelete}
          onAttachTemplate={() => templateInputRef.current?.click()}
          onGenerateTemplate={handleGenerateTemplate}
          onExportPdf={handleExportPdf}
          onBuildFromDocument={handleBuildFromDocument}
          buildingFromDoc={buildingFromDoc}
          buildError={buildError}
          attachingTemplate={attachingTemplate}
          templateError={templateError}
          generatingTemplate={generatingTemplate}
          exportingPdf={exportingPdf}
          hasDocuments={selectedDocUuids.length > 0}
          hasResults={Object.keys(results).length > 0}
          hasTemplate={!!searchSet?.fillable_pdf_url}
          hasItems={items.length > 0}
        />
      </div>
      {openExtractionId && (
        <div role="tabpanel" id="extraction-tabpanel-validate" aria-labelledby="extraction-tab-validate" hidden={activeTab !== 'validate'} style={{ flex: 1, overflowY: 'auto', minHeight: 0, display: activeTab === 'validate' ? undefined : 'none' }}>
          <ValidateTab
            searchSetUuid={openExtractionId}
            itemTitle={searchSet?.title}
            items={items}
            extractionConfig={config}
            onUpdateItem={update}
            onValidationComplete={refresh}
            onSaveConfig={saveConfig}
            portability={searchSet?.validation_portability ?? null}
            canManage={searchSet?.can_manage !== false}
            onAddFields={() => setActiveTab('design')}
            verified={!!searchSet?.verified}
          />
        </div>
      )}
      <div role="tabpanel" id="extraction-tabpanel-advanced" aria-labelledby="extraction-tab-advanced" hidden={activeTab !== 'advanced'} style={{ flex: 1, overflowY: 'auto', minHeight: 0, display: activeTab === 'advanced' ? undefined : 'none' }}>
        <AdvancedTab
          config={config}
          useDefaults={useDefaults}
          onSetUseDefaults={setUseDefaults}
          onSaveConfig={saveConfig}
          searchSetUuid={openExtractionId ?? undefined}
          hasFields={items.length > 0}
          onExportDefinition={() => openExtractionId && window.open(exportSearchSetUrl(openExtractionId), '_blank')}
          onImportDefinition={() => importDefInputRef.current?.click()}
        />
      </div>
      <div role="tabpanel" id="extraction-tabpanel-history" aria-labelledby="extraction-tab-history" hidden={activeTab !== 'history'} style={{ flex: 1, overflowY: 'auto', minHeight: 0, display: activeTab === 'history' ? undefined : 'none' }}>
        {openExtractionId && (
          <RunHistoryTab
            fetchHistory={() => getExtractionHistory(openExtractionId)}
            historyKey={openExtractionId}
            type="extraction"
          />
        )}
      </div>

      {/* Nudge banner for unvalidated items */}
      {activeTab === 'design' && !nudgeDismissed && searchSet.validation_run_count === 0 && Object.keys(results).length > 0 && (
        <div style={{
          padding: "var(--workspace-space-8) var(--workspace-space-24)", backgroundColor: '#eff6ff', borderTop: '1px solid #dbeafe',
          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', flexShrink: 0,
        }}>
          <Shield style={{ width: 14, height: 14, color: '#2563eb', flexShrink: 0 }} aria-hidden="true" />
          <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#1e40af', flex: 1 }}>
            Check reliability with validation
          </span>
          <button
            type="button"
            onClick={() => setActiveTab('validate')}
            style={{
              fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#2563eb', background: 'none',
              border: 'none', cursor: 'pointer', fontFamily: 'inherit', padding: "var(--workspace-space-2) var(--workspace-space-6)",
            }}
          >
            Validate
          </button>
          <button
            type="button"
            aria-label="Dismiss"
            title="Dismiss"
            onClick={() => {
              setNudgeDismissed(true)
              if (openExtractionId) localStorage.setItem(`quality-nudge-dismissed-${openExtractionId}`, '1')
            }}
            style={{
              background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-2)',
              color: '#526071', display: 'flex',
            }}
          >
            <X style={{ width: 12, height: 12 }} aria-hidden="true" />
          </button>
        </div>
      )}

      {/* Field entry and primary run action */}
      {activeTab === 'design' && (
        <div
          className="extraction-run-toolbar"
          style={{
            flexShrink: 0,
            borderTop: "1px solid var(--workspace-border)",
            padding: tabsCompact ? 12 : "var(--workspace-space-12) var(--workspace-space-24)",
            backgroundColor: '#fff',
            display: 'flex',
            flexWrap: 'wrap',
            gap: 'var(--workspace-space-8)',
            alignItems: 'center',
          }}
        >
          <div className="extraction-field-entry" style={{ flex: '1 1 200px', minWidth: 0, position: 'relative' }}>
            <input
              value={newTerm}
              disabled={addingFields}
              aria-label="Add field to extract"
              onChange={(e) => setNewTerm(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleAddItem()}
              onPaste={(e) => {
                const pasted = e.clipboardData.getData('text')
                if (!pasted.includes(',')) return
                e.preventDefault()
                const { selectionStart: start, selectionEnd: end } = e.currentTarget
                addTerms(newTerm.slice(0, start ?? newTerm.length) + pasted + newTerm.slice(end ?? newTerm.length))
              }}
              placeholder="Add a field…"
              style={{
                width: '100%',
                padding: "var(--workspace-space-12) 70px var(--workspace-space-12) var(--workspace-space-16)",
                fontSize: 'var(--workspace-font-control)',
                fontFamily: 'inherit',
                border: "1px solid var(--workspace-border)",
                borderRadius: 'var(--workspace-radius-medium)',
                outline: 'none',
                boxSizing: 'border-box',
              }}
            />
            <button
              type="button"
              onClick={handleAddItem}
              disabled={!newTerm.trim() || addingFields}
              style={{
                position: 'absolute',
                right: 4,
                top: '50%',
                transform: 'translateY(-50%)',
                padding: "var(--workspace-space-6) var(--workspace-space-16)",
                fontSize: 'var(--workspace-font-meta)',
                fontWeight: 700,
                fontFamily: 'inherit',
                borderRadius: 'var(--workspace-radius-small)',
                border: 'none',
                backgroundColor: 'var(--color-panel-dark)',
                color: '#fff',
                cursor: 'pointer',
              }}
            >
              {addingFields ? 'Adding…' : 'Add'}
            </button>
          </div>
          {addError && <p role="alert" style={{ flexBasis: '100%', color: '#991b1b', fontSize: 12 }}>{addError} Your remaining fields are kept above.</p>}
          <span className="extraction-run-hint">{items.length === 0 ? 'Add your first field to begin' : selectedDocUuids.length === 0 && !activeProjectUuid ? 'Choose documents above to run' : `${items.length} field${items.length === 1 ? '' : 's'} · ${selectedDocUuids.length || 'Project'} ${selectedDocUuids.length === 1 ? 'document' : 'documents'}`}</span>
          {runError && <div role="alert" style={{ flexBasis: '100%', color: '#991b1b', fontSize: 'var(--workspace-font-control)' }}>{runError} Your selection is kept; use Run to retry.</div>}
          <button
            type="button"
            onClick={handleRun}
            // No fields means nothing to extract: the run would finish in
            // milliseconds with no values and (before the backend refused it)
            // left a green "completed" run in History with nothing to open.
            disabled={running || items.length === 0 || (selectedDocUuids.length === 0 && !activeProjectUuid)}
            title={
              items.length === 0
                ? 'Add at least one field before running this extraction'
                : selectedDocUuids.length === 0
                ? (activeProjectUuid
                    ? 'Run this extraction on all files in this project'
                    : 'Select one or more documents to run an extraction')
                : selectedDocUuids.length === 1
                  ? 'Run this extraction on the selected document'
                  : combinedContext
                    ? `Merge all ${selectedDocUuids.length} selected documents into one context and run a single extraction over the combined text`
                    : `Run this extraction once per document (${selectedDocUuids.length} separate runs). Results appear as numbered tabs.`
            }
            className="bg-highlight text-highlight-text font-bold hover:brightness-90 disabled:opacity-50 disabled:cursor-not-allowed"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 'var(--workspace-space-6)',
              padding: "var(--workspace-space-12) var(--workspace-space-20)",
              fontSize: 'var(--workspace-font-control)',
              fontFamily: 'inherit',
              borderRadius: 'var(--ui-radius, 8px)',
              border: 'none',
              cursor: running || (selectedDocUuids.length === 0 && !activeProjectUuid) ? 'not-allowed' : 'pointer',
              whiteSpace: 'nowrap',
              flexShrink: 0,
            }}
          >
            {running ? (
              <>
                <Loader2 style={{ width: 14, height: 14, animation: 'spin 1s linear infinite' }} aria-hidden="true" />
                RUNNING...
              </>
            ) : (
              'RUN'
            )}
          </button>
        </div>
      )}

    </div>
  )
}

/* ── Design Tab ── */

const AI_TIPS: { text: string; condition?: (ctx: { mode: string; chunking: boolean; repetition: boolean; docCount: number; itemCount: number }) => boolean }[] = [
  { text: 'The AI is reading through your documents and identifying the requested fields...' },
  { text: 'Each extraction field is matched against the document content using natural language understanding.' },
  { text: 'Two-pass mode uses a draft pass to reason about the document, then a structured pass to produce clean results.', condition: (c) => c.mode === 'two_pass' },
  { text: 'Pass 1 lets the model "think" freely about the document before committing to final values.', condition: (c) => c.mode === 'two_pass' },
  { text: 'Key chunking splits large field lists into smaller batches so the AI can focus on each group.', condition: (c) => c.chunking },
  { text: 'Repetition mode runs the extraction multiple times and uses consensus to improve accuracy.', condition: (c) => c.repetition },
  { text: 'Structured output mode constrains the AI to return valid JSON, reducing formatting errors.' },
  { text: 'The AI processes each document independently so results stay isolated and accurate.', condition: (c) => c.docCount > 1 },
  { text: 'Longer documents may take more time. The AI is reading the full text to find your fields.' },
  { text: 'Tip: You can customize thinking and structured modes per extraction in the Advanced tab.' },
  { text: 'The model maps each field name to the most relevant passage in your document.' },
  { text: 'Extraction results are generated in a single structured response for consistency.' },
]

function useRotatingTip(running: boolean, config: ExtractionConfig, docCount: number, itemCount: number) {
  const [tipIdx, setTipIdx] = useState(0)

  const mode = config.mode ?? 'one_pass'
  const chunking = config.key_chunking?.enabled ?? false
  const repetition = config.repetition?.enabled ?? false
  const ctx = { mode, chunking, repetition, docCount, itemCount }

  const applicable = AI_TIPS.filter(t => !t.condition || t.condition(ctx))

  useEffect(() => {
    if (!running) { setTipIdx(0); return }
    const interval = setInterval(() => {
      setTipIdx(prev => (prev + 1) % applicable.length)
    }, 5000)
    return () => clearInterval(interval)
  }, [running, applicable.length])

  return running && applicable.length > 0 ? applicable[tipIdx % applicable.length].text : null
}

/** Cross-field rule outcomes for the run just shown, above the values.
 *
 * These checks used to live behind a separate button in the Validate tab, so a
 * production extraction shipped with none of them applied. A failure is the
 * loudest thing on the panel because it is the one signal here that says a
 * number is wrong rather than merely untraced. `null` means the set defines no
 * rules and nothing is claimed either way; `unparseable` counts are shown
 * rather than folded into "passed", because a rule the parser could not
 * evaluate is not a rule that passed.
 */
function CrossFieldRunStrip({ report }: { report: CrossFieldRunReport | null }) {
  if (!report || !report.results.length) return null
  const { summary } = report
  const failures = report.results.filter(r => r.status === 'fail')
  const failed = failures.length > 0
  // No rule reached a verdict — every one was unparseable. "All 0 checks
  // passed" in green is the exact claim this strip exists to avoid: the
  // checks did not run, and a budget that came back as "TBD" is the case
  // that produces it. Absent is not passing.
  const decisive = summary.pass + summary.fail
  const inconclusive = decisive === 0
  return (
    <div
      role={failed ? 'alert' : undefined}
      style={{
        margin: "var(--workspace-space-8) 0",
        padding: "var(--workspace-space-8) var(--workspace-space-12)",
        borderRadius: 'var(--workspace-radius-small)',
        fontSize: 'var(--workspace-font-meta)',
        border: `1px solid ${failed ? '#fca5a5' : inconclusive ? '#e5e7eb' : '#bbf7d0'}`,
        background: failed ? '#fef2f2' : inconclusive ? '#f9fafb' : '#f0fdf4',
        color: failed ? '#991b1b' : inconclusive ? '#4b5563' : '#166534',
      }}
    >
      <div style={{ fontWeight: 600 }}>
        {failed
          ? `${summary.fail} of ${decisive} cross-field check${decisive === 1 ? '' : 's'} failed`
          : inconclusive
            ? `No cross-field check could be evaluated on these values`
            : `All ${summary.pass} cross-field check${summary.pass === 1 ? '' : 's'} passed`}
        {summary.unparseable > 0 && (
          <span style={{ fontWeight: 400, color: '#526071' }}>
            {' '}· {summary.unparseable} could not be evaluated
          </span>
        )}
      </div>
      {failed && (
        <ul style={{ margin: "var(--workspace-space-6) 0 0", paddingLeft: 'var(--workspace-space-20)' }}>
          {failures.map((r, i) => (
            <li key={r.rule_id ?? i} style={{ marginBottom: 'var(--workspace-space-2)' }}>{r.message}</li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** How each support state renders beside a value.
 *
 * Four states, not two. The old badge had only "traced to p. N" and
 * "no source", which forced the two genuinely different failures —
 * "we could not find the passage" and "we found the passage and it does not
 * say this" — to share a colour with each other or with success. The second
 * is the hallucination signal and gets its own, loudest treatment.
 */
// `value_supported` is recorded but its false-positive rate has never been
// measured. `extraction_sources.value_supported_by_quote` says so in its own
// docstring — "the distribution can be measured before any of this drives a
// badge" — and names the cases it gets wrong: a multi-part value assembled
// from a sentence ("Jane Smith, Department of Chemistry" out of "Dr. Jane
// Smith of the Department of Chemistry will serve as PI") reads as
// unsupported, as does any judgement-shaped value on a field that declares no
// enum_values.
//
// A red "quote doesn't match" on a correct value is the fastest way to teach a
// grants officer to ignore the badge entirely, which costs more than the
// over-trust it was meant to fix. So until the distribution is measured, this
// state presents as neutral "unconfirmed" — the state stays distinct in
// storage, which is what makes the measurement possible. Flip this to true in
// Phase 3, with the numbers behind it.
const ALARM_ON_UNSUPPORTED_QUOTE = false

/** Presentation state: what the reader is shown, which is not always the same
 * as the recorded state (see ALARM_ON_UNSUPPORTED_QUOTE). */
function presentedSupport(state: FieldSupportState): FieldSupportState {
  if (state === 'quote_unsupported' && !ALARM_ON_UNSUPPORTED_QUOTE) return 'unassessed'
  return state
}

const SUPPORT_BADGES: Record<
  FieldSupportState,
  { label: (locator: string | null) => string; title: string; color: string; background: string }
> = {
  supported: {
    label: (locator) => locator ?? 'sourced',
    // "an automatic check found" rather than "this is confirmed": the check
    // tests whether the value appears in the passage, not whether the passage
    // assigns it to this field — a "Direct Costs" value matches a quote that
    // labels the same figure indirect, and a year (2024) matches "$2,024".
    title: 'An automatic check found this value in the cited passage. Click to show it in the document',
    color: '#1d4ed8',
    background: '#eff6ff',
  },
  quote_unsupported: {
    label: () => "quote doesn't match",
    title:
      'The cited passage is real, but this value does not appear in it. Check it before relying on it',
    color: '#b91c1c',
    background: '#fee2e2',
  },
  unassessed: {
    label: (locator) => (locator ? `${locator} · unconfirmed` : 'unconfirmed'),
    // Covers both recorded states this presents: a value that is a judgement
    // about the passage rather than a span of it, and one the automatic check
    // could not match. Both mean the same thing to a reader — the passage is
    // there, the value was not confirmed against it — so the copy says that
    // rather than asserting which of the two it was.
    title:
      'A passage was located, but this value could not be automatically confirmed against it. Click to read the passage and check it yourself',
    color: '#4b5563',
    background: '#f3f4f6',
  },
  unverified: {
    label: () => 'no source',
    title:
      "This value couldn't be traced back to the document — double-check it before relying on it",
    color: '#92400e',
    background: '#fef3c7',
  },
}

/** Caveats about the documents a run READ — distinct from the cross-field
 * strip, which judges the values it produced. A run over a package whose OCR
 * gave up at page 30 used to look exactly like a run over a clean document.
 * The words come from the backend so the code→text map has one owner. */
export function DocumentWarningsStrip({ warnings }: { warnings: DocumentWarning[] }) {
  if (!warnings.length) return null
  // A spreadsheet too large for the model is read in full, in parts of rows
  // (#1280). "Not read in full" would be wrong for it; the caveat is that no
  // single request saw the whole sheet.
  const inPartsOnly = warnings.every(
    w => w.codes.length > 0 && w.codes.every(code => code === 'spreadsheet_read_in_parts'),
  )
  return (
    <div
      role="status"
      style={{
        display: 'flex', gap: 'var(--workspace-space-8)', alignItems: 'flex-start',
        padding: "var(--workspace-space-8) var(--workspace-space-12)", margin: "var(--workspace-space-8) 0",
        background: '#fffbeb', border: '1px solid #fcd34d',
        borderRadius: 'var(--workspace-radius-small)', fontSize: 'var(--workspace-font-control)', color: '#78350f',
      }}
    >
      <AlertCircle className="h-4 w-4" style={{ flexShrink: 0, marginTop: 1 }} />
      <div style={{ minWidth: 0 }}>
        <strong>
          {inPartsOnly
            ? (warnings.length === 1
              ? 'One spreadsheet was read in parts.'
              : `${warnings.length} spreadsheets were read in parts.`)
            : (warnings.length === 1
              ? 'One document was not read in full.'
              : `${warnings.length} documents were not read in full.`)}
        </strong>{' '}
        {inPartsOnly
          ? 'Every row was read, but check any value below that depends on the whole sheet.'
          : 'Values below may be missing or wrong because of what the extraction could not see.'}
        <ul style={{ margin: "var(--workspace-space-4) 0 0", paddingLeft: 'var(--workspace-space-20)' }}>
          {warnings.map(w => (
            <li key={w.document_uuid}>
              <span style={{ fontWeight: 500 }}>{w.title}</span>
              {w.text ? ` — ${w.text}` : null}
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}

export function DesignTab({
  onAddFields,
  onOpenTools,
  onValidate,
  items,
  itemsLoading,
  results,
  hasResults,
  running,
  config,
  docCount,
  onExportCSV,
  onExportJSON,
  onExportCopy,
  onSaveToProject,
  onRemoveItem,
  onUpdateItem,
  onReorder,
  searchSetUuid,
  onValueClick,
  sources,
  crossField,
  documentWarnings,
  resultSets,
  resultDocNames,
  activeResultIdx,
  onSetActiveResultIdx,
}: {
  onAddFields: (text: string) => Promise<void>
  onOpenTools: () => void
  onValidate: () => void
  items: { id: string; title?: string | null; searchphrase: string; is_optional: boolean; enum_values: string[]; description?: string | null }[]
  itemsLoading: boolean
  results: Record<string, string>
  hasResults: boolean
  running: boolean
  config: ExtractionConfig
  docCount: number
  onExportCSV: () => void
  onExportJSON: () => void
  onExportCopy: () => void
  onSaveToProject?: () => void
  onRemoveItem: (id: string) => void
  onUpdateItem: (id: string, data: { searchphrase?: string; title?: string; is_optional?: boolean; enum_values?: string[]; description?: string }) => Promise<unknown> | void
  onReorder: (itemIds: string[]) => void
  searchSetUuid?: string
  onValueClick: (field: string, value: string) => void
  sources: ExtractionSourceMap
  crossField: CrossFieldRunReport | null
  documentWarnings: DocumentWarning[]
  resultSets: Record<string, string>[]
  resultDocNames: string[]
  activeResultIdx: number
  onSetActiveResultIdx: (idx: number) => void
}) {
  const { toast } = useToast()
  const [dragIdx, setDragIdx] = useState<number | null>(null)
  const [overIdx, setOverIdx] = useState<number | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editDraft, setEditDraft] = useState('')
  const [expandedSettingsId, setExpandedSettingsId] = useState<string | null>(null)
  const [exportMenuOpen, setExportMenuOpen] = useState(false)
  const exportMenuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!exportMenuOpen) return
    const handler = (e: MouseEvent) => {
      if (exportMenuRef.current && !exportMenuRef.current.contains(e.target as Node)) {
        setExportMenuOpen(false)
      }
    }
    exportMenuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus()
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [exportMenuOpen])
  const [enumDraft, setEnumDraft] = useState('')
  const [descriptionDraft, setDescriptionDraft] = useState('')
  const tip = useRotatingTip(running, config, docCount, items.length)
  const toggleSettings = (item: { id: string; enum_values: string[]; description?: string | null }) => {
    setExpandedSettingsId(prev => {
      const opening = prev !== item.id
      if (opening) {
        setEnumDraft(item.enum_values.join(', '))
        setDescriptionDraft(item.description ?? '')
      }
      return opening ? item.id : null
    })
  }

  const handleDragStart = (idx: number) => {
    setDragIdx(idx)
  }

  const handleDragOver = (e: React.DragEvent, idx: number) => {
    e.preventDefault()
    setOverIdx(idx)
  }

  const handleDrop = (idx: number) => {
    if (dragIdx === null || dragIdx === idx) {
      setDragIdx(null)
      setOverIdx(null)
      return
    }
    const reordered = [...items]
    const [moved] = reordered.splice(dragIdx, 1)
    reordered.splice(idx, 0, moved)
    onReorder(reordered.map(i => i.id))
    setDragIdx(null)
    setOverIdx(null)
  }

  const handleDragEnd = () => {
    setDragIdx(null)
    setOverIdx(null)
  }

  // Keyboard-accessible reorder (drag-and-drop is not keyboard operable)
  const moveItem = (idx: number, dir: -1 | 1) => {
    const target = idx + dir
    if (target < 0 || target >= items.length) return
    const reordered = [...items]
    const [moved] = reordered.splice(idx, 1)
    reordered.splice(target, 0, moved)
    onReorder(reordered.map(i => i.id))
  }

  return (
    <div className="extraction-design" style={{ padding: 'var(--workspace-space-24)' }}>
      {/* Section header */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginBottom: 'var(--workspace-space-16)',
        }}
      >
        <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#202124' }}>{hasResults ? 'Results' : 'Fields to extract'} <span className="extraction-field-count">{items.length}</span></div>
        {hasResults && (
          <div ref={exportMenuRef} style={{ position: 'relative' }} onKeyDown={event => {
            if (event.key === 'Escape') { event.preventDefault(); setExportMenuOpen(false); exportMenuRef.current?.querySelector<HTMLButtonElement>('button')?.focus() }
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
              event.preventDefault()
              const buttons = [...(exportMenuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])]
              const index = buttons.indexOf(document.activeElement as HTMLButtonElement)
              buttons[(index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length]?.focus()
            }
          }}>
            <button
              type="button"
              onClick={() => setExportMenuOpen(v => !v)}
              aria-haspopup="menu"
              aria-expanded={exportMenuOpen}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 'var(--workspace-space-4)',
                background: 'none',
                border: 'none',
                cursor: 'pointer',
                fontSize: 'var(--workspace-font-meta)',
                color: '#2563eb',
                fontFamily: 'inherit',
                padding: 0,
              }}
            >
              <Download style={{ width: 12, height: 12 }} aria-hidden="true" />
              Export
              <ChevronDown style={{ width: 10, height: 10 }} aria-hidden="true" />
            </button>
            {exportMenuOpen && (
              <div
                role="menu"
                style={{
                  position: 'absolute',
                  right: 0,
                  top: '100%',
                  marginTop: 'var(--workspace-space-4)',
                  background: '#fff',
                  border: "1px solid var(--workspace-border)",
                  borderRadius: 'var(--workspace-radius-medium)',
                  boxShadow: '0 4px 12px rgba(0,0,0,0.1)',
                  zIndex: 50,
                  minWidth: 160,
                  overflow: 'hidden',
                }}
              >
                {[
                  ...(onSaveToProject ? [{ label: 'Save to project', icon: <FolderInput style={{ width: 13, height: 13 }} />, action: onSaveToProject }] : []),
                  { label: 'Download CSV', icon: <Download style={{ width: 13, height: 13 }} />, action: onExportCSV },
                  { label: 'Download JSON', icon: <Download style={{ width: 13, height: 13 }} />, action: onExportJSON },
                  { label: 'Copy to Clipboard', icon: <Copy style={{ width: 13, height: 13 }} />, action: onExportCopy },
                ].map(opt => (
                  <button
                    key={opt.label}
                    type="button"
                    role="menuitem"
                    onClick={() => { setExportMenuOpen(false); opt.action() }}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 'var(--workspace-space-8)',
                      width: '100%',
                      padding: "var(--workspace-space-8) var(--workspace-space-12)",
                      background: 'none',
                      border: 'none',
                      cursor: 'pointer',
                      fontSize: 'var(--workspace-font-meta)',
                      color: '#374151',
                      fontFamily: 'inherit',
                      textAlign: 'left',
                    }}
                    onMouseEnter={e => (e.currentTarget.style.background = '#f3f4f6')}
                    onMouseLeave={e => (e.currentTarget.style.background = 'none')}
                  >
                    {opt.icon}
                    {opt.label}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Running status banner */}
      {running && tip && (
        <div
          role="status"
          aria-live="polite"
          style={{
            display: 'flex',
            alignItems: 'flex-start',
            gap: 'var(--workspace-space-12)',
            padding: "var(--workspace-space-16) var(--workspace-space-16)",
            marginBottom: 'var(--workspace-space-16)',
            backgroundColor: '#f0f4ff',
            border: '1px solid #dbeafe',
            borderRadius: 'var(--workspace-radius-medium)',
          }}
        >
          <Loader2
            aria-hidden="true"
            style={{
              width: 16,
              height: 16,
              color: '#3b82f6',
              animation: 'spin 1s linear infinite',
              flexShrink: 0,
              marginTop: 1,
            }}
          />
          <div>
            <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#1e40af', marginBottom: 'var(--workspace-space-4)' }}>
              Extracting...
            </div>
            <div
              key={tip}
              style={{
                fontSize: 'var(--workspace-font-control)',
                color: '#3b5998',
                lineHeight: 1.45,
                animation: 'fadeIn 0.4s ease',
              }}
            >
              {tip}
            </div>
          </div>
          <style>{`@keyframes fadeIn { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: translateY(0); } }`}</style>
        </div>
      )}

      <DocumentWarningsStrip warnings={documentWarnings} />

      <CrossFieldRunStrip report={crossField} />

      {/* Result set selector for multi-document extractions */}
      {resultSets.length > 1 && (
        <div style={{
          display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--workspace-space-6)',
          padding: "var(--workspace-space-8) 0", borderBottom: "1px solid var(--workspace-border)",
        }}>
          <span id="result-set-selector-label" style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', fontWeight: 500 }}>
            Document:
          </span>
          <div
            role="radiogroup"
            aria-labelledby="result-set-selector-label"
            style={{ display: 'flex', flexWrap: 'wrap', minWidth: 0, alignItems: 'center', gap: 'var(--workspace-space-6)' }}
            onKeyDown={(e) => {
              let next = activeResultIdx
              if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (activeResultIdx + 1) % resultSets.length
              else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (activeResultIdx - 1 + resultSets.length) % resultSets.length
              else if (e.key === 'Home') next = 0
              else if (e.key === 'End') next = resultSets.length - 1
              else return
              e.preventDefault()
              onSetActiveResultIdx(next)
              e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next]?.focus()
            }}
          >
            {resultSets.map((_, i) => (
              <button
                key={i}
                type="button"
                role="radio"
                aria-checked={i === activeResultIdx}
                aria-label={`Document ${i + 1}: ${resultDocNames[i] ?? `Result ${i + 1}`}`}
                tabIndex={i === activeResultIdx ? 0 : -1}
                onClick={() => onSetActiveResultIdx(i)}
                style={{
                  padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600,
                  maxWidth: '100%', overflowWrap: 'anywhere', textAlign: 'left',
                  fontFamily: 'inherit', borderRadius: 'var(--workspace-radius-large)', border: 'none',
                  cursor: 'pointer', transition: 'all 0.15s',
                  backgroundColor: i === activeResultIdx ? 'var(--highlight-color, #eab308)' : '#f3f4f6',
                  color: i === activeResultIdx ? 'var(--highlight-text-color, #000)' : '#374151',
                }}
              >
                {i + 1}. {resultDocNames[i] ?? `Result ${i + 1}`}
              </button>
            ))}
          </div>
          <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginLeft: 'var(--workspace-space-4)' }}>
            {resultSets.length} result{resultSets.length !== 1 ? 's' : ''}
          </span>
        </div>
      )}

      {hasResults && <p style={{ fontSize: 12, color: '#4b5563', overflowWrap: 'anywhere' }}>Results for <strong>{resultDocNames[activeResultIdx] ?? `Result ${activeResultIdx + 1}`}</strong>. CSV, JSON and clipboard exports contain values only; source passages, page references and warnings are not included. Check evidence here before sharing.</p>}

      {itemsLoading ? (
        <div style={{ textAlign: 'center', color: '#888', fontSize: 'var(--workspace-font-control)', padding: "var(--workspace-space-24) 0" }}>
          Loading...
        </div>
      ) : items.length === 0 ? (
        <div className="extraction-empty">
          <FileText size={28} aria-hidden="true" />
          <h3>What do you want to find?</h3>
          <p>Add a field below, or start with a common set. You can refine each field’s instructions afterward.</p>
          <button type="button" onClick={() => void onAddFields('Award amount, Principal investigator, End date')}>Add award details <Plus size={14} aria-hidden="true" /></button>
          <button type="button" onClick={onOpenTools}>Build from a document or PDF form <ChevronRight size={14} aria-hidden="true" /></button>
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 0 }}>
          {items.map((item, idx) => {
            const fieldName = item.title || item.searchphrase
            const resultVal = results[item.searchphrase]
            const isDragging = dragIdx === idx
            const isOver = overIdx === idx && dragIdx !== idx
            return (
              <div
                key={item.id}
                draggable
                onDragStart={() => handleDragStart(idx)}
                onDragOver={(e) => handleDragOver(e, idx)}
                onDrop={() => handleDrop(idx)}
                onDragEnd={handleDragEnd}
                style={{
                  padding: "var(--workspace-space-12) 0",
                  borderBottom: '1px solid #f0f0f0',
                  opacity: isDragging ? 0.4 : 1,
                  borderTop: isOver ? '2px solid var(--highlight-color, #eab308)' : '2px solid transparent',
                  transition: 'opacity 0.15s',
                }}
              >
                <div className="extraction-field-heading" style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
                  <GripVertical
                    aria-hidden="true"
                    style={{
                      width: 14,
                      height: 14,
                      color: '#d1d5db',
                      cursor: 'grab',
                      flexShrink: 0,
                    }}
                  />
                  <span
                    style={{
                      fontSize: 'var(--workspace-font-meta)',
                      fontWeight: 500,
                      color: '#526071',
                      width: 20,
                      textAlign: 'right',
                      flexShrink: 0,
                      marginRight: 'var(--workspace-space-4)',
                    }}
                  >
                    {idx + 1}
                  </span>
                  {editingId === item.id ? (
                    <>
                    {expandedSettingsId === item.id
                      ? <ChevronDown style={{ width: 12, height: 12, color: '#526071', flexShrink: 0 }} aria-hidden="true" />
                      : <ChevronRight style={{ width: 12, height: 12, color: '#526071', flexShrink: 0 }} aria-hidden="true" />
                    }
                    <input
                      autoFocus
                      aria-label="Edit field name"
                      value={editDraft}
                      onChange={(e) => setEditDraft(e.target.value)}
                      onBlur={() => {
                        const trimmed = editDraft.trim()
                        if (trimmed && trimmed !== fieldName) {
                          onUpdateItem(item.id, { title: trimmed, ...(item.searchphrase === fieldName ? { searchphrase: trimmed } : {}) })
                        }
                        setEditingId(null)
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
                        if (e.key === 'Escape') setEditingId(null)
                      }}
                      style={{
                        flex: '1 1 12rem', minWidth: 0,
                        fontSize: 'var(--workspace-font-body)',
                        fontFamily: 'inherit',
                        color: '#202124',
                        border: "1px solid var(--workspace-border)",
                        borderRadius: 'var(--workspace-radius-small)',
                        padding: "var(--workspace-space-2) var(--workspace-space-6)",
                        outline: 'none',
                      }}
                    />
                    </>
                  ) : (
                    <button
                      type="button"
                      onClick={() => toggleSettings(item)}
                      aria-expanded={expandedSettingsId === item.id}
                      aria-controls={`field-settings-${item.id}`}
                      title="Edit field settings"
                      style={{
                        background: 'none', border: 'none', padding: 0, margin: 0,
                        // With a result shown, the name is the label and the
                        // value below is what people read, check and copy.
                        fontFamily: 'inherit', fontSize: 'var(--workspace-font-body)', color: resultVal !== undefined ? '#4b5563' : '#202124', flex: 1,
                        minWidth: 0, cursor: 'pointer', textAlign: 'left',
                        display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                      }}
                    >
                      {expandedSettingsId === item.id
                        ? <ChevronDown style={{ width: 12, height: 12, color: '#526071', flexShrink: 0 }} aria-hidden="true" />
                        : <ChevronRight style={{ width: 12, height: 12, color: '#526071', flexShrink: 0 }} aria-hidden="true" />
                      }
                      {fieldName}
                      {item.is_optional && (
                        <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#4b5563', background: '#f3f4f6', borderRadius: 3, padding: "1px var(--workspace-space-4)", fontWeight: 500 }}>opt</span>
                      )}
                      {item.enum_values.length > 0 && (
                        <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#7c3aed', background: '#f5f3ff', borderRadius: 3, padding: "1px var(--workspace-space-4)", fontWeight: 500 }}>{item.enum_values.length}</span>
                      )}
                    </button>
                  )}
                </div>
                {hasResults && resultVal === undefined && <p style={{ margin: '4px 0 0 42px', fontSize: 12, color: '#92400e' }}>No value returned for this field. Check the source.</p>}
                {resultVal !== undefined && (() => {
                  const src = sources[item.searchphrase]
                  const clickable = !!resultVal && resultVal !== 'N/A'
                  // The badge keys off support, not `verified`. A located quote
                  // proves the passage exists, not that it says what the value
                  // claims — certifying the weaker proposition is how a
                  // hallucinated figure earned a blue "traced" chip.
                  const support = fieldSupportState(src)
                  const badge = support ? SUPPORT_BADGES[presentedSupport(support)] : undefined
                  const locator = formatPageLocator(src?.page, src?.page_approximate)
                  const clickTitle = !clickable
                    ? undefined
                    : badge
                      ? `${badge.title}${locator && support !== 'unverified' ? ` (${locator})` : ''}`
                      : 'Click to highlight in PDF'
                  return (
                    <div className="extraction-field-value" style={{ marginTop: 6, marginLeft: 42, fontSize: 'var(--workspace-font-control)', color: '#202124', overflowWrap: 'anywhere' }}>
                      {/* Support ticket: values were smaller than their field
                          names with nothing setting them apart, so in a list
                          of 24 they read as the least prominent text. */}
                      <div className="extraction-field-value-text" style={{
                        fontSize: 'var(--workspace-font-body)', fontWeight: 600, lineHeight: 1.55, whiteSpace: 'pre-wrap',
                        color: clickable ? '#0f172a' : '#4b5563',
                        background: clickable ? '#eff6ff' : '#f9fafb',
                        border: `1px solid ${clickable ? '#bfdbfe' : 'var(--workspace-border)'}`,
                        borderLeft: `3px solid ${clickable ? '#2563eb' : '#9ca3af'}`,
                        borderRadius: 'var(--workspace-radius-small)',
                        padding: '8px 12px',
                      }}>{resultVal || 'No value returned'}</div>
                      {(!resultVal || resultVal === 'N/A') && <p style={{ margin: '4px 0', color: '#92400e' }}>No confirmed value. Check the source; this does not establish that the information is absent.</p>}
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 4 }}>
                        {clickable && <button type="button"
                          aria-label={`Inspect source for ${fieldName}`}
                          title={clickTitle}
                          onClick={() => onValueClick(item.searchphrase, resultVal)}
                          style={{ display: 'inline-flex', alignItems: 'center', gap: 6, border: '1px solid #cbd5e1', borderRadius: 6, padding: '4px 8px', background: '#fff', color: '#334155', font: 'inherit' }}>
                          <Eye size={14} aria-hidden="true" /> Inspect source
                          {badge && <span style={{ color: badge.color, background: badge.background, padding: '1px 4px', borderRadius: 3 }}>{badge.label(locator)}</span>}
                        </button>}
                        <button type="button" aria-label={`Copy value for ${fieldName}`}
                          onClick={() => { void navigator.clipboard.writeText(resultVal).then(() => toast('Value copied', 'success')).catch(() => toast('Could not copy value. Select the text to copy it.', 'error')) }}
                          style={{ display: 'inline-flex', alignItems: 'center', gap: 6, border: '1px solid #cbd5e1', borderRadius: 6, padding: '4px 8px', background: '#fff', color: '#334155', font: 'inherit' }}>
                          <Copy size={14} aria-hidden="true" /> Copy value
                        </button>
                      </div>
                    </div>
                  )
                })()}
                {expandedSettingsId === item.id && (
                  <div id={`field-settings-${item.id}`} style={{
                    marginTop: 'var(--workspace-space-6)',
                    marginLeft: 0,
                    padding: "var(--workspace-space-8) var(--workspace-space-12)",
                    background: '#f9fafb',
                    borderRadius: 'var(--workspace-radius-small)',
                    border: "1px solid var(--workspace-border)",
                    fontSize: 'var(--workspace-font-meta)',
                  }}>
                    <div className="extraction-field-actions">
                      <button type="button" onClick={() => { setEditingId(item.id); setEditDraft(fieldName) }} aria-label={`Rename ${fieldName}`}><Pencil size={14} aria-hidden="true" /> Rename</button>
                  <button
                    type="button"
                    onClick={() => moveItem(idx, -1)}
                    disabled={idx === 0}
                    aria-label={`Move ${fieldName} up`}
                    title="Move up"
                    style={{
                      background: 'none',
                      border: 'none',
                      cursor: idx === 0 ? 'default' : 'pointer',
                      marginLeft: 'auto',
                      padding: 'var(--workspace-space-4)',
                      color: '#526071',
                      opacity: idx === 0 ? 0.4 : 1,
                      display: 'flex',
                      flexShrink: 0,
                    }}
                  >
                    <ChevronUp style={{ width: 14, height: 14 }} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    onClick={() => moveItem(idx, 1)}
                    disabled={idx === items.length - 1}
                    aria-label={`Move ${fieldName} down`}
                    title="Move down"
                    style={{
                      background: 'none',
                      border: 'none',
                      cursor: idx === items.length - 1 ? 'default' : 'pointer',
                      padding: 'var(--workspace-space-4)',
                      color: '#526071',
                      opacity: idx === items.length - 1 ? 0.4 : 1,
                      display: 'flex',
                      flexShrink: 0,
                    }}
                  >
                    <ChevronDown style={{ width: 14, height: 14 }} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    onClick={() => onRemoveItem(item.id)}
                    aria-label={`Remove ${fieldName}`}
                    title="Remove"
                    style={{
                      background: 'none',
                      border: 'none',
                      cursor: 'pointer',
                      padding: 'var(--workspace-space-4)',
                      color: '#526071',
                      display: 'flex',
                      flexShrink: 0,
                    }}
                  >
                    <X style={{ width: 14, height: 14 }} aria-hidden="true" />
                  </button>
                    </div>
                    <ExtractionFieldInstructions fieldName={fieldName} instruction={item.searchphrase} onSave={value => onUpdateItem(item.id, { searchphrase: value })} />
                    <label style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--workspace-space-6)', cursor: 'pointer', marginBlock: 'var(--workspace-space-8)' }}>
                      <input
                        type="checkbox"
                        checked={item.is_optional}
                        onChange={() => onUpdateItem(item.id, { is_optional: !item.is_optional })}
                        style={{ accentColor: '#2563eb' }}
                      />
                      <span style={{ color: '#374151', fontWeight: 500 }}>Optional</span>
                      <span style={{ color: '#526071' }}>skip accuracy penalty when not found</span>
                    </label>
                    <div>
                      <label htmlFor={`allowed-values-${item.id}`} style={{ display: 'block', color: '#374151', fontWeight: 500, marginBottom: 'var(--workspace-space-4)' }}>Allowed values</label>
                      <input
                        id={`allowed-values-${item.id}`}
                        value={enumDraft}
                        onChange={(e) => setEnumDraft(e.target.value)}
                        onBlur={() => {
                          const vals = enumDraft.split(',').map(v => v.trim()).filter(Boolean)
                          if (vals.length !== item.enum_values.length || vals.some((value, index) => value !== item.enum_values[index])) {
                            onUpdateItem(item.id, { enum_values: vals })
                          }
                        }}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
                        }}
                        placeholder="e.g. USD, EUR, GBP"
                        style={{
                          width: '100%',
                          fontSize: 'var(--workspace-font-meta)',
                          fontFamily: 'inherit',
                          color: '#202124',
                          border: "1px solid var(--workspace-border)",
                          borderRadius: 'var(--workspace-radius-small)',
                          padding: "var(--workspace-space-4) var(--workspace-space-8)",
                          outline: 'none',
                          boxSizing: 'border-box',
                        }}
                      />
                      <div style={{ color: '#526071', fontSize: 'var(--workspace-font-meta)', marginTop: 'var(--workspace-space-4)' }}>
                        Comma-separated. LLM will pick from these values.
                      </div>
                    </div>
                    <div style={{ marginTop: 'var(--workspace-space-8)' }}>
                      <label htmlFor={`field-description-${item.id}`} style={{ display: 'block', color: '#374151', fontWeight: 500, marginBottom: 'var(--workspace-space-4)' }}>Meaning and other labels</label>
                      <textarea
                        id={`field-description-${item.id}`}
                        aria-describedby={`field-description-help-${item.id}`}
                        value={descriptionDraft}
                        rows={2}
                        onChange={(e) => setDescriptionDraft(e.target.value)}
                        onBlur={() => {
                          const next = descriptionDraft.trim()
                          if (next !== (item.description ?? '')) onUpdateItem(item.id, { description: next })
                        }}
                        placeholder="e.g. Also labelled Direct-cost total or Subtotal direct costs"
                        style={{
                          width: '100%',
                          fontSize: 'var(--workspace-font-meta)',
                          fontFamily: 'inherit',
                          color: '#202124',
                          border: "1px solid var(--workspace-border)",
                          borderRadius: 'var(--workspace-radius-small)',
                          padding: "var(--workspace-space-4) var(--workspace-space-8)",
                          boxSizing: 'border-box',
                          resize: 'vertical',
                        }}
                      />
                      <div id={`field-description-help-${item.id}`} style={{ color: '#526071', fontSize: 'var(--workspace-font-meta)', marginTop: 'var(--workspace-space-4)' }}>
                        Sent to the model with the field name, so it finds the value under the document's own wording. The field keeps its name.
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      {/* Quality Pulse card */}
      <div className="extraction-quality-link"><QualityPulse searchSetUuid={searchSetUuid} itemCount={items.length} />{items.length > 0 && <button type="button" onClick={onValidate}>Check reliability <ChevronRight size={14} aria-hidden="true" /></button>}</div>

    </div>
  )
}

/* ── Quality Pulse Card ── */

function QualityPulse({ searchSetUuid, itemCount = 0 }: { searchSetUuid?: string; itemCount?: number }) {
  const [status, setStatus] = useState<QualityStatus | null>(null)

  useEffect(() => {
    if (!searchSetUuid) return
    getQualityStatus(searchSetUuid).then(setStatus).catch(() => {})
  }, [searchSetUuid])

  if (!status || !searchSetUuid) return null

  if (status.status === 'unvalidated') {
    if (itemCount === 0) return null
    return (
      <div style={{
        marginTop: 'var(--workspace-space-20)', padding: 'var(--workspace-space-16)', border: "1px solid var(--workspace-border)",
        borderRadius: 'var(--workspace-radius-medium)', backgroundColor: '#fafafa',
        display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)',
      }}>
        <Shield aria-hidden="true" style={{ width: 20, height: 20, color: '#526071', flexShrink: 0 }} />
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>No validation data yet</div>
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>
            Run validation to check extraction reliability
          </div>
                        {assertedTierNote(status.tier_asserted) && (
                          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>
                            {assertedTierNote(status.tier_asserted)}
                          </div>
                        )}
        </div>
      </div>
    )
  }

  return (
    <div style={{
      marginTop: 'var(--workspace-space-20)', padding: 'var(--workspace-space-16)',
      border: status.config_changed ? '1px solid #fde68a' : '1px solid #e5e7eb',
      borderRadius: 'var(--workspace-radius-medium)',
      backgroundColor: status.config_changed ? '#fffbeb' : '#fafafa',
      display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)',
    }}>
      <Shield style={{
        width: 20, height: 20, flexShrink: 0,
        color: '#59616b',
      }} />
      <div style={{ flex: 1 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
          <QualityBadge
            tier={status.tier}
            score={status.score}
            regressionPending={status.regression_pending_review}
            outdated={status.stale || status.config_changed || !!status.model_changed || !!status.test_cases_changed}
            lastValidatedAt={status.last_validated_at}
            testCaseCount={status.num_test_cases}
          />
          {status.last_validated_at && (
            <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
              {relativeTime(status.last_validated_at)}
            </span>
          )}
        </div>
        {status.config_changed && (
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#92400e', marginTop: 'var(--workspace-space-4)' }}>
            Config changed since last validation. Re-validate for accurate results.
          </div>
        )}
        {status.drift_reasons?.length ? (
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#92400e', marginTop: 'var(--workspace-space-4)' }}>
            The score may not describe current runs: {status.drift_reasons.join('; ')}. Re-validate to measure it again.
          </div>
        ) : null}
      </div>
    </div>
  )
}

/* ── Tools Tab ── */

export function ToolsTab({
  onClone,
  onDelete,
  onAttachTemplate,
  onGenerateTemplate,
  onExportPdf,
  onBuildFromDocument,
  buildingFromDoc,
  buildError,
  attachingTemplate,
  templateError,
  generatingTemplate,
  exportingPdf,
  hasDocuments,
  hasResults,
  hasTemplate,
  hasItems,
}: {
  onClone: () => void
  onDelete: () => void
  onAttachTemplate: () => void
  onGenerateTemplate: () => void
  onExportPdf: () => void
  onBuildFromDocument: () => void
  buildingFromDoc: boolean
  buildError?: string | null
  attachingTemplate: boolean
  templateError: string | null
  generatingTemplate: boolean
  exportingPdf: boolean
  hasDocuments: boolean
  hasResults: boolean
  hasTemplate: boolean
  hasItems: boolean
}) {
  return (
    <div className="extraction-tools" style={{ padding: 'var(--workspace-space-24)' }}>
      <p className="extraction-section-intro">Build fields, prepare a PDF, or reuse this extraction.</p>
      <div className="extraction-tools-grid"
        style={{
          display: 'grid',
          gridTemplateColumns: '1fr 1fr',
          gap: 'var(--workspace-space-16)',
        }}
      >
        {/* From Document */}
        <ToolCard
          title={buildingFromDoc ? 'Building...' : 'From Document'}
          description={
            !hasDocuments
              ? 'Select a document first, then use AI to generate extraction fields'
              : 'Build extraction fields from a selected document using AI — works with any document'
          }
          onClick={onBuildFromDocument}
          disabled={buildingFromDoc || !hasDocuments}
          error={buildError}
        />
        {/* Attach Template */}
        <ToolCard
          title={attachingTemplate ? 'Attaching...' : hasTemplate ? 'Replace Template' : 'Attach Template'}
          description={
            hasTemplate
              ? 'A fillable PDF template is attached. Click to replace it.'
              : 'Upload a fillable PDF — one with form fields in it — to auto-generate matching extraction fields and enable PDF export. For a regular document, use From Document.'
          }
          onClick={onAttachTemplate}
          disabled={attachingTemplate || generatingTemplate}
          error={templateError}
          secondaryAction={{
            label: generatingTemplate ? 'Generating...' : 'Generate example from fields →',
            onClick: onGenerateTemplate,
            disabled: generatingTemplate || attachingTemplate || !hasItems,
          }}
          style={{ gridColumn: '1 / -1' }}
        />
        {/* Export PDF */}
        <ToolCard
          title={exportingPdf ? 'Exporting...' : 'Export PDF'}
          description={
            hasTemplate
              ? 'Download a filled copy of the PDF template with extracted values'
              : 'Download extraction results as a PDF report'
          }
          onClick={onExportPdf}
          disabled={exportingPdf || !hasResults}
          style={{ gridColumn: '1 / -1' }}
        />
        {/* Clone */}
        <ToolCard
          title="Clone"
          description="Create a copy of this extraction"
          onClick={onClone}
        />
        {/* Delete */}
        <ToolCard
          title="Delete"
          description="Permanently delete this extraction"
          danger
          onClick={onDelete}
          style={{ gridColumn: '1 / -1' }}
        />
      </div>
    </div>
  )
}

function ToolCard({
  title,
  description,
  disabled,
  danger,
  onClick,
  style,
  secondaryAction,
  error,
}: {
  title: string
  description: string
  disabled?: boolean
  danger?: boolean
  onClick: () => void
  style?: React.CSSProperties
  secondaryAction?: { label: string; onClick: () => void; disabled?: boolean }
  error?: string | null
}) {
  return (
    <div className={`extraction-tool-card${danger ? ' extraction-tool-danger' : ''}`} style={style}>
      <button type="button" role="button" disabled={disabled} aria-disabled={disabled || undefined} tabIndex={disabled ? -1 : 0} onClick={onClick}>
        <span className="extraction-tool-title">{danger && <Trash2 size={16} aria-hidden="true" />}{title}</span>
        <span className="extraction-tool-description">{description}</span>
      </button>
      {error && <div role="alert" className="extraction-tool-error">{error}</div>}
      {secondaryAction && <button type="button" className="extraction-tool-secondary" disabled={secondaryAction.disabled} onClick={secondaryAction.onClick}>{secondaryAction.label}</button>}
    </div>
  )
}

/* ── Advanced Tab ── */

export function AdvancedTab({
  config,
  useDefaults,
  onSetUseDefaults,
  onSaveConfig,
  searchSetUuid,
  hasFields,
  onExportDefinition,
  onImportDefinition,
}: {
  config: ExtractionConfig
  useDefaults: boolean
  onSetUseDefaults: (v: boolean) => void
  onSaveConfig: (c: ExtractionConfig) => void
  searchSetUuid?: string
  hasFields: boolean
  onExportDefinition: () => void
  onImportDefinition: () => void
}) {
  const mode = config.mode ?? 'one_pass'
  const [models, setModels] = useState<ModelInfo[]>([])

  useEffect(() => {
    if (!useDefaults && models.length === 0) {
      getModels().then(setModels).catch(() => {})
    }
  }, [useDefaults, models.length])

  const updateField = (patch: Partial<ExtractionConfig>) => {
    onSaveConfig({ ...config, ...patch })
  }

  const cardStyle: React.CSSProperties = {
    padding: 'var(--workspace-space-16)', backgroundColor: '#f9fafb', borderRadius: 'var(--workspace-radius-medium)', border: "1px solid var(--workspace-border)",
  }

  return (
    <div className="extraction-advanced" style={{ padding: 'var(--workspace-space-24)', display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-16)' }}>
      {/* Import / Export Definition. Import is at its most useful on an empty
          extraction, so it stays available; export has nothing to write out
          until there is at least one field. */}
      <div className="extraction-tools-grid" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 'var(--workspace-space-16)' }}>
        <ToolCard
          title="Import Definition"
          description="Load fields and settings from an exported JSON file"
          onClick={onImportDefinition}
        />
        <ToolCard
          title="Export Definition"
          description={hasFields
            ? 'Download as a shareable JSON file'
            : 'Add a field first — there is nothing to export yet'}
          disabled={!hasFields}
          onClick={onExportDefinition}
        />
      </div>

      <div style={{ ...cardStyle, display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-20)' }}>
        <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
          Extraction Settings
        </div>

        {/* Use system defaults */}
        <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={useDefaults}
            onChange={(e) => onSetUseDefaults(e.target.checked)}
          />
          <span style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 500, color: '#202124' }}>
            Use system defaults
          </span>
        </label>

        {!useDefaults && (
          <>
          {/* Mode selector */}
          <div>
            <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#202124', marginBottom: 'var(--workspace-space-6)' }}>
              Mode
            </div>
            <select
              aria-label="Mode"
              value={mode}
              onChange={(e) =>
                updateField({ mode: e.target.value as 'one_pass' | 'two_pass' })
              }
              style={{
                fontSize: 'var(--workspace-font-control)',
                fontFamily: 'inherit',
                border: "1px solid var(--workspace-border)",
                borderRadius: 'var(--workspace-radius-small)',
                padding: "var(--workspace-space-6) var(--workspace-space-12)",
                backgroundColor: '#fff',
              }}
            >
              <option value="one_pass">One Pass</option>
              <option value="two_pass">Two Pass</option>
            </select>
          </div>

          {/* One-pass settings */}
          {mode === 'one_pass' && (
            <PassSettings
              label="One-Pass Settings"
              value={config.one_pass ?? {}}
              onChange={(v) => updateField({ one_pass: v })}
              models={models}
            />
          )}

          {/* Two-pass settings */}
          {mode === 'two_pass' && (
            <>
              <PassSettings
                label="Pass 1 - Draft"
                value={config.two_pass?.pass1 ?? {}}
                onChange={(v) =>
                  updateField({
                    two_pass: { ...config.two_pass, pass1: v },
                  })
                }
                models={models}
              />
              <PassSettings
                label="Pass 2 - Final"
                value={config.two_pass?.pass2 ?? {}}
                onChange={(v) =>
                  updateField({
                    two_pass: { ...config.two_pass, pass2: v },
                  })
                }
                models={models}
              />
            </>
          )}

          {/* Key Chunking */}
          <div>
            <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#202124', marginBottom: 'var(--workspace-space-6)' }}>
              Key Chunking
            </div>
            <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={config.key_chunking?.enabled ?? false}
                onChange={(e) =>
                  updateField({
                    key_chunking: {
                      ...config.key_chunking,
                      enabled: e.target.checked,
                    },
                  })
                }
              />
              <span style={{ fontSize: 'var(--workspace-font-control)', color: '#374151' }}>Enable key chunking</span>
            </label>
            {config.key_chunking?.enabled && (
              <div style={{ marginTop: 'var(--workspace-space-8)', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)' }}>
                <label htmlFor="max-keys-per-chunk" style={{ fontSize: 'var(--workspace-font-control)', color: '#5f6368' }}>Max keys per chunk:</label>
                <input
                  id="max-keys-per-chunk"
                  type="number"
                  min={1}
                  value={config.key_chunking?.max_keys ?? 10}
                  onChange={(e) =>
                    updateField({
                      key_chunking: {
                        ...config.key_chunking,
                        enabled: true,
                        max_keys: parseInt(e.target.value) || 10,
                      },
                    })
                  }
                  style={{
                    width: 60,
                    fontSize: 'var(--workspace-font-control)',
                    fontFamily: 'inherit',
                    border: "1px solid var(--workspace-border)",
                    borderRadius: 'var(--workspace-radius-small)',
                    padding: "var(--workspace-space-4) var(--workspace-space-8)",
                  }}
                />
              </div>
            )}
          </div>

          {/* Repetition / Consensus */}
          <div>
            <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#202124', marginBottom: 'var(--workspace-space-6)' }}>
              Repetition / Consensus
            </div>
            <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={config.repetition?.enabled ?? false}
                onChange={(e) =>
                  updateField({
                    repetition: { enabled: e.target.checked },
                  })
                }
              />
              <span style={{ fontSize: 'var(--workspace-font-control)', color: '#374151' }}>Enable repetition</span>
            </label>
            <div style={{ marginTop: 'var(--workspace-space-4)', fontSize: 'var(--workspace-font-meta)', color: '#5f6368' }}>
              Run the extraction multiple times and use consensus to improve accuracy.
            </div>
          </div>
          </>
        )}
      </div>

      {/* The endpoint would accept a call against a fieldless extraction and
          return nothing useful, so hold the copy-ready snippets back and say
          why rather than grey out a section that is only informational. */}
      {searchSetUuid && (hasFields ? (
        <details className="extraction-api-disclosure"><summary>API access &amp; examples</summary><ApiTab searchSetUuid={searchSetUuid} /></details>
      ) : (
        <div style={cardStyle}>
          <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
            Run this extraction via API
          </div>
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', lineHeight: 1.6 }}>
            Add at least one field to this extraction and the endpoint, its UUID, and ready-to-copy
            Python and cURL examples will appear here.
          </div>
        </div>
      ))}
    </div>
  )
}

function ApiTab({ searchSetUuid }: { searchSetUuid: string }) {
  const [lang, setLang] = useState<'python' | 'curl'>('python')
  const [copied, setCopied] = useState<string | null>(null)

  const baseUrl = window.location.origin
  const endpoint = `${baseUrl}/api/extractions/run-integrated`
  const statusEndpoint = `${baseUrl}/api/extractions/status/{activity_id}`

  const copyToClipboard = (text: string, id: string) => {
    navigator.clipboard.writeText(text)
    setCopied(id)
    setTimeout(() => setCopied(null), 2000)
  }

  const pythonFileSnippet = `import requests

response = requests.post(
    "${endpoint}",
    headers={"x-api-key": "YOUR_API_KEY"},
    data={"search_set_uuid": "${searchSetUuid}"},
    files=[
        ("files", ("document.pdf", open("document.pdf", "rb"), "application/pdf")),
        # Add more files as needed
    ],
)
print(response.json())`

  const pythonDocUuidSnippet = `import requests

response = requests.post(
    "${endpoint}",
    headers={"x-api-key": "YOUR_API_KEY"},
    data={
        "search_set_uuid": "${searchSetUuid}",
        "document_uuids": "UUID1,UUID2",
    },
)
print(response.json())`

  const curlFileSnippet = `# Use an absolute path for the file. With a bare filename, curl resolves
# the path against your current working directory. If the file isn't there
# curl prints a warning to stderr but still POSTs an empty body, which the
# server will reject as a 400.
curl -X POST "${endpoint}" \\
  -H "x-api-key: YOUR_API_KEY" \\
  -F "search_set_uuid=${searchSetUuid}" \\
  -F "files=@/absolute/path/to/document.pdf"`

  const curlDocUuidSnippet = `curl -X POST "${endpoint}" \\
  -H "x-api-key: YOUR_API_KEY" \\
  -F "search_set_uuid=${searchSetUuid}" \\
  -F "document_uuids=UUID1,UUID2"`

  const pythonTextSnippet = `import requests

response = requests.post(
    "${endpoint}",
    headers={"x-api-key": "YOUR_API_KEY"},
    data={
        "search_set_uuid": "${searchSetUuid}",
        "text": "Paste or stream the document text you want to extract from here.",
        # Optional: "text_title": "Invoice #1234",
    },
)
print(response.json())`

  const curlTextSnippet = `curl -X POST "${endpoint}" \\
  -H "x-api-key: YOUR_API_KEY" \\
  -F "search_set_uuid=${searchSetUuid}" \\
  -F "text=Paste or stream the document text you want to extract from here." \\
  -F "text_title=Invoice #1234"`

  const statusSnippet = lang === 'python'
    ? `# Check extraction status by activity_id
response = requests.get(
    "${baseUrl}/api/extractions/status/ACTIVITY_ID_FROM_RESPONSE",
    headers={"x-api-key": "YOUR_API_KEY"},
)
print(response.json())`
    : `curl "${baseUrl}/api/extractions/status/ACTIVITY_ID_FROM_RESPONSE" \\
  -H "x-api-key: YOUR_API_KEY"`

  const responseExample = `{
  "status": "completed",
  "activity_id": "...",
  "results": [
    { "field_name": "extracted value", ... }
  ],
  "documents": [
    {
      "uuid": "...",
      "title": "document.pdf",
      "task_status": "complete",  // or "extracting" / "error"
      "processing": false,
      "raw_text_len": 12345,       // 0 means no text was extracted
      "error_message": null
    }
  ]
}`

  const codeBlockStyle: React.CSSProperties = {
    padding: "var(--workspace-space-16) var(--workspace-space-16)", backgroundColor: '#1a1a2e', borderRadius: 'var(--workspace-radius-small)', fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
    fontSize: 'var(--workspace-font-meta)', color: '#e2e8f0', whiteSpace: 'pre', overflowX: 'auto', lineHeight: 1.6, position: 'relative',
  }

  const tabStyle = (active: boolean): React.CSSProperties => ({
    padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
    borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer', border: 'none',
    backgroundColor: active ? '#1d4ed8' : '#e5e7eb',
    color: active ? '#fff' : '#374151',
  })

  return (
    <div style={{ padding: 'var(--workspace-space-16)', backgroundColor: '#f9fafb', borderRadius: 'var(--workspace-radius-medium)', border: "1px solid var(--workspace-border)" }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-12)' }}>
        <label style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
          Run this extraction via API
        </label>
          <div
            role="radiogroup"
            aria-label="API example language"
            style={{ display: 'flex', gap: 'var(--workspace-space-4)' }}
            onKeyDown={(e) => {
              if (e.key === 'ArrowRight' || e.key === 'ArrowLeft' || e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault()
                const next = lang === 'python' ? 'curl' : 'python'
                setLang(next)
                e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next === 'python' ? 0 : 1]?.focus()
              }
            }}
          >
            <button type="button" role="radio" aria-checked={lang === 'python'} tabIndex={lang === 'python' ? 0 : -1} onClick={() => setLang('python')} style={tabStyle(lang === 'python')}>Python</button>
            <button type="button" role="radio" aria-checked={lang === 'curl'} tabIndex={lang === 'curl' ? 0 : -1} onClick={() => setLang('curl')} style={tabStyle(lang === 'curl')}>cURL</button>
          </div>
        </div>

        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-16)', lineHeight: 1.6 }}>
          Call this extraction directly from any HTTP client. No automation required. The endpoint runs synchronously
          and returns results in the response. Requires an API key; generate one from <strong>My Account</strong> in
          the top-right menu. Rate-limited to 10 requests/minute.
        </div>

        <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
          <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-6)' }}>
            Endpoint
          </div>
          <div tabIndex={0} style={{ ...codeBlockStyle, whiteSpace: 'nowrap' }}>
            <span style={{ color: '#22d3ee' }}>POST</span>{' '}{endpoint}
          </div>
        </div>

        <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
          <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-6)' }}>
            This extraction's UUID
          </div>
          <div tabIndex={0} style={{ ...codeBlockStyle, whiteSpace: 'nowrap' }}>
            {searchSetUuid}
          </div>
        </div>

        <ApiCodeBlock
          title="Upload files"
          code={lang === 'python' ? pythonFileSnippet : curlFileSnippet}
          id="files"
          copied={copied}
          onCopy={copyToClipboard}
          style={codeBlockStyle}
        />

        <ApiCodeBlock
          title="Use existing documents"
          code={lang === 'python' ? pythonDocUuidSnippet : curlDocUuidSnippet}
          id="docs"
          copied={copied}
          onCopy={copyToClipboard}
          style={codeBlockStyle}
        />

        <ApiCodeBlock
          title="Submit raw text"
          code={lang === 'python' ? pythonTextSnippet : curlTextSnippet}
          id="text"
          copied={copied}
          onCopy={copyToClipboard}
          style={codeBlockStyle}
        />

        <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
          <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-6)' }}>
            Response
          </div>
          <div tabIndex={0} style={codeBlockStyle}>
            {responseExample}
          </div>
        </div>

        <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
          <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-6)' }}>
            Status lookup (optional)
          </div>
          <div tabIndex={0} style={{ ...codeBlockStyle, whiteSpace: 'nowrap', marginBottom: 'var(--workspace-space-8)' }}>
            <span style={{ color: '#22d3ee' }}>GET</span>{' '}{statusEndpoint}
          </div>
          <ApiCodeBlock
            title="Check an older run"
            code={statusSnippet}
            id="status"
            copied={copied}
            onCopy={copyToClipboard}
            style={codeBlockStyle}
          />
        </div>

      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', lineHeight: 1.6, marginTop: 'var(--workspace-space-8)' }}>
        Parameters: <code>search_set_uuid</code> (required), <code>files</code> (optional, multipart uploads),{' '}
        <code>document_uuids</code> (optional, comma-separated UUIDs of existing documents),{' '}
        <code>text</code> (optional, raw text to extract from) with an optional{' '}
        <code>text_title</code>. At least one of <code>files</code>, <code>document_uuids</code>, or{' '}
        <code>text</code> must be provided.
      </div>

      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', lineHeight: 1.6, marginTop: 'var(--workspace-space-8)' }}>
        <strong style={{ color: '#526071' }}>Empty <code>results</code>?</strong>{' '}
        Check the <code>documents</code> array in the response. <code>raw_text_len: 0</code>{' '}
        with <code>task_status: "complete"</code> usually means a scanned PDF where the OCR
        service couldn't extract text. <code>task_status: "error"</code> means text extraction
        failed; see <code>error_message</code>. <code>processing: true</code> means the
        worker didn't finish in time; retry the request or increase the timeout.
      </div>
    </div>
  )
}

function ApiCodeBlock({ title, code, id, copied, onCopy, style }: {
  title: string; code: string; id: string; copied: string | null;
  onCopy: (text: string, id: string) => void; style: React.CSSProperties;
}) {
  return (
    <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-6)' }}>
        <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
          {title}
        </div>
        <button
          type="button"
          onClick={() => onCopy(code, id)}
          style={{
            display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)', padding: "var(--workspace-space-2) var(--workspace-space-8)", fontSize: 'var(--workspace-font-meta)',
            fontWeight: 500, fontFamily: 'inherit', borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
            border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
            color: copied === id ? '#166534' : '#4b5563',
          }}
        >
          {copied === id ? <Check style={{ width: 12, height: 12 }} aria-hidden="true" /> : <Copy style={{ width: 12, height: 12 }} aria-hidden="true" />}
          {copied === id ? 'Copied' : 'Copy'}
        </button>
      </div>
      <div tabIndex={0} role="region" aria-label={`${title} code`} style={style}>{code}</div>
    </div>
  )
}

function PassSettings({
  label,
  value,
  onChange,
  models,
}: {
  label: string
  value: { thinking?: boolean; structured?: boolean; model?: string }
  onChange: (v: { thinking?: boolean; structured?: boolean; model?: string }) => void
  models: ModelInfo[]
}) {
  const modelSelectId = useId()
  return (
    <div>
      <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#202124', marginBottom: 'var(--workspace-space-8)' }}>
        {label}
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-8)', paddingLeft: 'var(--workspace-space-4)' }}>
        <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={value.thinking ?? false}
            onChange={(e) => onChange({ ...value, thinking: e.target.checked })}
          />
          <span style={{ fontSize: 'var(--workspace-font-control)', color: '#374151' }}>Thinking</span>
        </label>
        <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={value.structured ?? false}
            onChange={(e) => onChange({ ...value, structured: e.target.checked })}
          />
          <span style={{ fontSize: 'var(--workspace-font-control)', color: '#374151' }}>Structured</span>
        </label>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)' }}>
          <label htmlFor={modelSelectId} style={{ fontSize: 'var(--workspace-font-control)', color: '#5f6368' }}>Model:</label>
          <select
            id={modelSelectId}
            value={value.model ?? ''}
            onChange={(e) => onChange({ ...value, model: e.target.value || undefined })}
            style={{
              width: 220,
              fontSize: 'var(--workspace-font-control)',
              fontFamily: 'inherit',
              border: "1px solid var(--workspace-border)",
              borderRadius: 'var(--workspace-radius-small)',
              padding: "var(--workspace-space-6) var(--workspace-space-12)",
              backgroundColor: '#fff',
            }}
          >
            <option value="">System Default</option>
            {models.map(m => (
              <option key={m.tag} value={m.name}>
                {m.tag || m.name}{m.external ? ' (External)' : ''}
              </option>
            ))}
          </select>
        </div>
      </div>
    </div>
  )
}

/* ── Validation Progress ── */

interface ValidationProgressState {
  sourceIndex: number
  runIndex: number
  phase: string
  pct: number
  elapsed: number
}

function useValidationProgress(
  validating: boolean,
  numSources: number,
  numRuns: number,
  numFields: number,
  config: ExtractionConfig,
): ValidationProgressState {
  const [state, setState] = useState<ValidationProgressState>({
    sourceIndex: 0, runIndex: 0, phase: '', pct: 0, elapsed: 0,
  })
  const startRef = useCallback(() => Date.now(), [])

  useEffect(() => {
    if (!validating) {
      // Brief 100% flash before reset so the bar doesn't jump from 99→0
      if (state.pct > 0) {
        setState(prev => ({ ...prev, pct: 100, phase: 'Complete' }))
        const t = setTimeout(() => setState({ sourceIndex: 0, runIndex: 0, phase: '', pct: 0, elapsed: 0 }), 600)
        return () => clearTimeout(t)
      }
      return
    }

    const start = startRef()
    const mode = config.mode ?? 'one_pass'
    const passCount = mode === 'two_pass' ? 2 : 1
    const hasConsensus = config.repetition?.enabled ?? false
    const consensusMultiplier = hasConsensus ? 3 : 1

    // Each source×run = one "step". Each step has sub-phases.
    const totalSteps = numSources * numRuns
    const secsPerStep = passCount * consensusMultiplier * 12 // ~12s per LLM call (conservative)
    const extractionEstSecs = totalSteps * secsPerStep

    // Never-stalling progress: linear to 90% over the estimated time,
    // then a perpetual slow crawl toward 99% that keeps visibly moving.
    const interval = setInterval(() => {
      const elapsed = (Date.now() - start) / 1000

      let rawPct: number
      if (elapsed < extractionEstSecs) {
        // Linear phase: steady progress up to 90%
        rawPct = (elapsed / extractionEstSecs) * 0.90
      } else {
        // Overtime: logarithmic crawl from 90% toward 99%.
        // Keeps moving ~1% every 30s of overtime so it never looks stuck.
        const overtime = elapsed - extractionEstSecs
        rawPct = 0.90 + 0.09 * (overtime / (overtime + 60))
      }
      rawPct = Math.min(0.99, rawPct)

      // Map pct to source/run indices
      const stepProgress = Math.min(rawPct / 0.90, 1) * totalSteps
      const currentStep = Math.min(Math.floor(stepProgress), totalSteps - 1)
      const si = Math.floor(currentStep / numRuns)
      const ri = currentStep % numRuns

      // Phase label
      let phase: string
      if (elapsed >= extractionEstSecs) {
        phase = 'Waiting for LLM responses...'
      } else {
        const stepFrac = stepProgress - currentStep
        if (mode === 'two_pass') {
          if (stepFrac < 0.4) phase = 'Pass 1: Draft extraction'
          else if (stepFrac < 0.8) phase = 'Pass 2: Structured extraction'
          else phase = 'Computing field metrics'
        } else {
          if (stepFrac < 0.7) phase = 'Extracting fields'
          else phase = 'Computing field metrics'
        }
        if (hasConsensus && stepFrac < 0.7) {
          phase = 'Consensus extraction (3x)'
        }
      }

      setState({
        sourceIndex: si,
        runIndex: ri,
        phase,
        pct: Math.round(rawPct * 100),
        elapsed: Math.round(elapsed),
      })
    }, 400)

    return () => clearInterval(interval)
  }, [validating, numSources, numRuns, numFields, config.mode, config.repetition?.enabled, startRef])

  return state
}

function ValidationProgressDisplay({
  progress,
  sources,
  numRuns,
  numFields,
  config,
}: {
  progress: ValidationProgressState
  sources: SourceLocal[]
  numRuns: number
  numFields: number
  config: ExtractionConfig
}) {
  const mode = config.mode ?? 'one_pass'
  const modeLabel = mode === 'two_pass' ? 'Two-Pass' : 'One-Pass'
  const hasThinking = mode === 'two_pass'
    ? (config.two_pass?.pass1?.thinking ?? false)
    : (config.one_pass?.thinking ?? false)
  const hasStructured = mode === 'two_pass'
    ? (config.two_pass?.pass2?.structured ?? false)
    : (config.one_pass?.structured ?? false)
  const hasConsensus = config.repetition?.enabled ?? false
  const hasChunking = config.key_chunking?.enabled ?? false
  const modelName = (mode === 'two_pass' ? config.two_pass?.pass1?.model : config.one_pass?.model) || 'system default'

  return (
    <div aria-live="off" style={{
      border: '1px solid #dbeafe', borderRadius: 'var(--workspace-radius-large)', padding: 'var(--workspace-space-20)',
      backgroundColor: '#f0f5ff',
    }}>
      {/* Single terse live region — announces the phase only, not the whole ticking panel */}
      <span className="sr-only" role="status" aria-live="polite">{progress.phase}</span>
      {/* Progress bar */}
      <div
        role="progressbar"
        aria-valuenow={progress.pct}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label="Validation progress"
        style={{
          height: 6, borderRadius: 3, backgroundColor: '#dbeafe',
          marginBottom: 'var(--workspace-space-16)', overflow: 'hidden',
        }}
      >
        <div style={{
          height: '100%', borderRadius: 3,
          backgroundColor: '#3b82f6',
          width: `${progress.pct}%`,
          transition: 'width 0.4s ease',
        }} />
      </div>

      {/* Current operation */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)', marginBottom: 'var(--workspace-space-16)' }}>
        <Loader2 aria-hidden="true" style={{ width: 16, height: 16, color: '#3b82f6', animation: 'spin 1s linear infinite', flexShrink: 0 }} />
        <div>
          <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#1e40af' }}>
            Running {sources.length} {sources.length === 1 ? 'source' : 'sources'} &times; {numRuns} {numRuns === 1 ? 'replicate' : 'replicates'}
          </div>
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#3b5998', marginTop: 'var(--workspace-space-2)' }}>
            {progress.phase}
          </div>
        </div>
        <div style={{ marginLeft: 'auto', fontSize: 'var(--workspace-font-page-title)', fontWeight: 700, color: '#3b82f6' }}>
          {progress.pct}%
        </div>
      </div>

      {/* Config details */}
      <div style={{ display: 'flex', gap: 'var(--workspace-space-6)', flexWrap: 'wrap' }}>
        <span style={{
          fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-4) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)',
          backgroundColor: '#dbeafe', color: '#1e40af', fontWeight: 500,
        }}>
          {modeLabel}
        </span>
        <span style={{
          fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-4) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)',
          backgroundColor: '#dbeafe', color: '#1e40af', fontWeight: 500,
        }}>
          Model: {modelName}
        </span>
        <span style={{
          fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-4) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)',
          backgroundColor: '#dbeafe', color: '#1e40af', fontWeight: 500,
        }}>
          {numFields} fields
        </span>
        {hasThinking && (
          <span style={{ fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-4) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#e0e7ff', color: '#4338ca', fontWeight: 500 }}>
            Thinking
          </span>
        )}
        {hasStructured && (
          <span style={{ fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-4) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#e0e7ff', color: '#4338ca', fontWeight: 500 }}>
            Structured
          </span>
        )}
        {hasConsensus && (
          <span style={{ fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-4) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fef3c7', color: '#92400e', fontWeight: 500 }}>
            Consensus
          </span>
        )}
        {hasChunking && (
          <span style={{ fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-4) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fef3c7', color: '#92400e', fontWeight: 500 }}>
            Chunking
          </span>
        )}
      </div>

      {/* Elapsed time */}
      <div style={{ marginTop: 'var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
        Elapsed: {progress.elapsed < 60 ? `${progress.elapsed}s` : `${Math.floor(progress.elapsed / 60)}m ${progress.elapsed % 60}s`}
      </div>
    </div>
  )
}

/* ── Validate Tab ── */

function downloadValidationCSV(results: ValidationV2Result) {
  const csvEscape = (v: string) => {
    if (v.includes(',') || v.includes('"') || v.includes('\n')) {
      return `"${v.replace(/"/g, '""')}"`
    }
    return v
  }

  // Build header: fixed columns + one column per run
  const numRuns = results.num_runs
  const runHeaders = Array.from({ length: numRuns }, (_, i) => `Run ${i + 1}`)
  const headers = [
    'Source', 'Field', 'Expected',
    ...runHeaders,
    'Most Common Value', 'Distinct Values',
    'Accuracy %', 'Consistency %',
    'Accuracy Issues', 'Reproducibility Issues',
  ]

  const rows: string[][] = []

  for (const source of results.sources) {
    for (const field of source.fields) {
      // Accuracy annotation
      const accIssues: string[] = []
      const errorEntries = Object.entries(field.error_types).filter(([, v]) => v > 0)
      if (errorEntries.length > 0) {
        for (const [errType, count] of errorEntries) {
          accIssues.push(`${errType.replace('_', ' ')} (${count}/${numRuns} runs)`)
        }
      }
      if (field.accuracy !== null && field.accuracy < 1) {
        accIssues.push(`${Math.round(field.accuracy * 100)}% accurate`)
      }

      // Reproducibility annotation
      const reproIssues: string[] = []
      if (field.distinct_value_count > 1) {
        reproIssues.push(`${field.distinct_value_count} distinct values across ${numRuns} runs`)
      }
      if (field.consistency < 1) {
        reproIssues.push(`${Math.round(field.consistency * 100)}% consistent`)
      }

      const row = [
        source.source_label,
        field.field_name,
        field.expected ?? '',
        ...field.extracted_values.map(v => v ?? ''),
        field.most_common_value ?? '',
        String(field.distinct_value_count),
        field.accuracy !== null ? String(Math.round(field.accuracy * 100)) : 'N/A',
        String(Math.round(field.consistency * 100)),
        accIssues.join('; '),
        reproIssues.join('; '),
      ]
      rows.push(row)
    }
  }

  const csv = [headers, ...rows].map(row => row.map(csvEscape).join(',')).join('\n')
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `validation-results-${new Date().toISOString().slice(0, 10)}.csv`
  a.click()
  URL.revokeObjectURL(url)
}

interface SourceLocal {
  id: string
  source_type: 'document' | 'text'
  document_uuid?: string
  document_title?: string
  document_exists?: boolean | null
  source_text?: string
  expected_values: Record<string, string>
  expanded: boolean
}

/** "Fill from extraction" on a run that carries caveats (a spreadsheet read
 * in parts, #1280): the caveats and the proposed values, and nothing saved
 * until the user keeps them. */
export function FillProposalNotice({ text, values, onKeep, onDiscard }: {
  text: string
  values: Record<string, string>
  onKeep: () => void
  onDiscard: () => void
}) {
  const entries = Object.entries(values)
  return (
    <div role="status" style={{ fontSize: 'var(--workspace-font-meta)', color: '#78350f', background: '#fffbeb', border: '1px solid #fcd34d', borderRadius: 'var(--workspace-radius-small)', padding: 'var(--workspace-space-6) var(--workspace-space-8)', marginBottom: 'var(--workspace-space-6)' }}>
      <p style={{ margin: 0 }}>{text}</p>
      <p style={{ margin: 'var(--workspace-space-4) 0' }}>
        Nothing has been saved yet. {entries.length > 0
          ? `Proposed: ${entries.map(([k, v]) => `${k}: ${v}`).join('; ')}.`
          : 'No field has a value to keep.'}
      </p>
      <div style={{ display: 'flex', gap: 'var(--workspace-space-6)' }}>
        <button type="button" onClick={onKeep}>Keep these values</button>
        <button type="button" onClick={onDiscard}>Discard</button>
      </div>
    </div>
  )
}

function ValidateTab({
  searchSetUuid,
  itemTitle,
  items,
  extractionConfig,
  onUpdateItem,
  onValidationComplete,
  portability,
  canManage = true,
  onAddFields,
  verified,
}: {
  searchSetUuid: string
  itemTitle?: string
  items: { id: string; searchphrase: string; is_optional: boolean; enum_values: string[] }[]
  extractionConfig: ExtractionConfig
  onUpdateItem: (id: string, data: { is_optional?: boolean; enum_values?: string[] }) => void
  onValidationComplete?: () => void
  onSaveConfig?: (config: ExtractionConfig) => Promise<void>
  portability?: { test_case_count: number; text_count: number; document_count: number; missing_snapshot_count: number } | null
  canManage?: boolean
  /** Where fields get added (the Design tab) — offered when there are none. */
  onAddFields?: () => void
  /** Verified items are already shared; the share callout hides. */
  verified?: boolean
}) {
  const { selectedDocUuids, viewDocument } = useWorkspace()
  const { toast } = useToast()
  const [stage, setStage] = useState<ValidationStage>('examples')
  const [sources, setSources] = useState<SourceLocal[]>([])
  const [loadingSources, setLoadingSources] = useState(true)
  const [sourceLoadError, setSourceLoadError] = useState<string | null>(null)
  const [sourceLoadAttempt, setSourceLoadAttempt] = useState(0)
  const [numRuns, setNumRuns] = useState(3)
  const [validating, setValidating] = useState(false)
  const [results, setResults] = useState<ValidationV2Result | null>(null)
  const [showDocPicker, setShowDocPicker] = useState(false)
  const [pendingDocs, setPendingDocs] = useState<{ uuid: string; title: string }[] | null>(null)
  const [autoFilling, setAutoFilling] = useState(false)
  const [creatingSources, setCreatingSources] = useState(false)
  const [sourceCreateError, setSourceCreateError] = useState<string | null>(null)
  const creatingSourcesRef = useRef(false)
  const retrySourcesRef = useRef<(() => Promise<void>) | null>(null)
  const [expandedSource, setExpandedSource] = useState<string | null>(null)
  const [qualityHistory, setQualityHistory] = useState<QualityHistoryRun[]>([])
  const [expandedRunId, setExpandedRunId] = useState<string | null>(null)
  const [historyExpanded, setHistoryExpanded] = useState(false)
  const [suggestions, setSuggestions] = useState<string | null>(null)
  const [loadingSuggestions, setLoadingSuggestions] = useState(false)
  const [sourcesCollapsed, setSourcesCollapsed] = useState(false)
  const [fillingSourceId, setFillingSourceId] = useState<string | null>(null)
  const [fillError, setFillError] = useState<string | null>(null)
  // A fill whose run carries caveats (a spreadsheet read in parts) waits
  // here, unsaved, until the user has read them and keeps the values.
  const [fillProposal, setFillProposal] = useState<{ sourceId: string; text: string; values: Record<string, string> } | null>(null)
  const fillAbortRef = useRef<AbortController | null>(null)
  const [downloadingResults, setDownloadingResults] = useState(false)

  const handleDownloadResults = async () => {
    if (downloadingResults) return
    setDownloadingResults(true)
    try {
      await downloadValidationResults(searchSetUuid)
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Download failed', 'error')
    } finally {
      setDownloadingResults(false)
    }
  }
  const progress = useValidationProgress(validating, sources.length, numRuns, items.length, extractionConfig)

  const testCaseSave = useTestCaseSave()
  const [validationError, setValidationError] = useState<string | null>(null)
  const validationPending = useRef(false)

  // Load persisted test cases; a failed request is not an empty test suite.
  useEffect(() => {
    let current = true
    setLoadingSources(true)
    setSourceLoadError(null)
    listTestCases(searchSetUuid)
      .then(cases => {
        if (!current) return
        const mapped = cases.map(tc => ({
          id: tc.uuid,
          source_type: tc.source_type as 'document' | 'text',
          document_uuid: tc.document_uuid ?? undefined,
          document_title: tc.label || undefined,
          document_exists: tc.document_exists ?? undefined,
          source_text: tc.source_text ?? undefined,
          expected_values: tc.expected_values,
          expanded: false,
        }))
        setSources(mapped)
        setSourcesCollapsed(false)
      })
      .catch(reason => { if (current) setSourceLoadError(reason instanceof Error ? reason.message : 'Could not load test cases.') })
      .finally(() => { if (current) setLoadingSources(false) })
    return () => { current = false }
  }, [searchSetUuid, sourceLoadAttempt])

  const reloadQualityHistory = useCallback(() => {
    return getExtractionQualityHistory(searchSetUuid)
      .then(r => setQualityHistory(r.runs))
      .catch(() => {})
  }, [searchSetUuid])

  useEffect(() => { void reloadQualityHistory() }, [reloadQualityHistory])

  const handleGetSuggestions = async () => {
    setLoadingSuggestions(true)
    try {
      const res = await getExtractionImprovementSuggestions(searchSetUuid)
      setSuggestions(res.suggestions)
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Unknown error'
      setSuggestions(`Failed to generate suggestions: ${msg}`)
    } finally {
      setLoadingSuggestions(false)
    }
  }

  const addDocuments = async (docs: { uuid: string; title: string }[], autoFill: boolean = false) => {
    if (creatingSourcesRef.current) return
    creatingSourcesRef.current = true
    setCreatingSources(true)
    setSourceCreateError(null)
    try {
      const outcomes = await Promise.allSettled(docs.map(d => createTestCase({
        search_set_uuid: searchSetUuid, label: d.title, source_type: 'document',
        document_uuid: d.uuid, expected_values: {},
      })))
      const failed: typeof docs = []
      const created: SourceLocal[] = []
      outcomes.forEach((outcome, i) => {
        if (outcome.status === 'rejected') { failed.push(docs[i]); return }
        const tc = outcome.value
        created.push({ id: tc.uuid, source_type: 'document', document_uuid: docs[i].uuid,
          document_title: docs[i].title, document_exists: tc.document_exists ?? true,
          expected_values: {}, expanded: false })
      })
      setSources(prev => [...prev, ...created])
      if (failed.length) {
        setSourceCreateError(`${failed.length} test document${failed.length === 1 ? '' : 's'} could not be added. Successfully added cases are kept; retry only the failed documents.`)
        retrySourcesRef.current = () => addDocuments(failed, autoFill)
      } else retrySourcesRef.current = null
      if (autoFill && created.length) {
        setAutoFilling(true)
        for (const source of created) await fillFromExtraction(source)
      }
    } finally {
      creatingSourcesRef.current = false
      setCreatingSources(false)
      setAutoFilling(false)
    }
  }

  const addTextSource = async () => {
    if (creatingSourcesRef.current) return
    creatingSourcesRef.current = true
    setCreatingSources(true)
    setSourceCreateError(null)
    try {
      const tc = await createTestCase({ search_set_uuid: searchSetUuid, label: 'Text Chunk',
        source_type: 'text', source_text: '', expected_values: {} })
      setSources(prev => [...prev, { id: tc.uuid, source_type: 'text', source_text: '', expected_values: {}, expanded: true }])
      retrySourcesRef.current = null
    } catch (reason) {
      setSourceCreateError(reason instanceof Error ? reason.message : 'Could not add a text test case.')
      retrySourcesRef.current = addTextSource
    } finally {
      creatingSourcesRef.current = false
      setCreatingSources(false)
    }
  }

  const removeSource = async (id: string) => {
    if (!await testCaseSave.retry()) return
    try {
      await deleteTestCase(id)
      setSources(prev => prev.filter(s => s.id !== id))
    } catch (reason) {
      toast(reason instanceof Error ? reason.message : 'Could not remove test case. Try again.', 'error')
    }
  }

  const toggleExpanded = (id: string) => {
    setSources(prev => prev.map(s => s.id === id ? { ...s, expanded: !s.expanded } : s))
  }

  const updateSourceText = (id: string, text: string) => {
    setSources(prev => prev.map(s => s.id === id ? { ...s, source_text: text } : s))
    void testCaseSave.save(id, { source_text: text })
  }

  const updateExpectedValue = (sourceId: string, field: string, value: string) => {
    const source = sources.find(s => s.id === sourceId)
    if (!source) return
    const expected_values = { ...source.expected_values, [field]: value }
    setSources(prev => prev.map(s => s.id === sourceId ? { ...s, expected_values } : s))
    void testCaseSave.save(sourceId, { expected_values })
  }

  const keepFilledValues = async (sourceId: string, filled: Record<string, string>) => {
    setFillProposal(null)
    // Over what the test case had: a field the fill left out keeps its value.
    const newValues = mergeExpectedValues(sources.find(s => s.id === sourceId)?.expected_values, filled)
    setSources(prev => prev.map(s => {
      if (s.id !== sourceId) return s
      return { ...s, expected_values: newValues, expanded: true }
    }))
    await testCaseSave.save(sourceId, { expected_values: newValues })
  }

  const fillFromExtraction = async (src: SourceLocal) => {
    if (!src.document_uuid) return
    // Abort any previous in-flight request
    fillAbortRef.current?.abort()
    const abort = new AbortController()
    fillAbortRef.current = abort
    // 2-minute timeout
    const timeout = setTimeout(() => abort.abort(), 120_000)
    setFillingSourceId(src.id)
    setFillError(null)
    setFillProposal(null)
    try {
      const resp = await runExtractionSync({
        search_set_uuid: searchSetUuid,
        document_uuids: [src.document_uuid],
      }, abort.signal)
      // Expected values are ground truth: the run's caveats are shown with
      // them, and a field a spreadsheet's parts disagreed on is not kept.
      const fill = expectedValuesFromRun(resp)
      if (fill.error || !fill.values) {
        setFillError(fill.error ?? 'Extraction returned no results. Make sure the document has been processed.')
        return
      }
      if (fill.notice) {
        // Not saved yet: the caveats are read first, and the user keeps the
        // values or not (#1280).
        setFillProposal({ sourceId: src.id, text: fill.notice, values: fill.values })
        setSources(prev => prev.map(s => (s.id === src.id ? { ...s, expanded: true } : s)))
        return
      }
      await keepFilledValues(src.id, fill.values)
    } catch (e) {
      if (abort.signal.aborted) {
        setFillError('Extraction timed out. The LLM call may be too slow. Try a faster model.')
      } else {
        setFillError(e instanceof Error ? e.message : 'Failed to run extraction')
      }
    } finally {
      clearTimeout(timeout)
      fillAbortRef.current = null
      setFillingSourceId(null)
    }
  }

  const handleRunValidation = async () => {
    if (validationPending.current) return
    validationPending.current = true
    setValidationError(null)
    setValidating(true)
    setSuggestions(null)
    try {
      if (!await testCaseSave.retry()) return
      const apiSources: ValidationSource[] = sources.map((s, i) => {
        // For document sources, only send label if it's a real title (not a UUID)
        const isUuidLike = s.document_title && /^[0-9a-f-]{20,}$/i.test(s.document_title)
        const label = isUuidLike ? undefined
          : s.document_title || (s.source_type === 'text' ? `Text Chunk ${i + 1}` : undefined)
        return {
          source_type: s.source_type,
          document_uuid: s.document_uuid,
          label,
          source_text: s.source_text,
          expected_values: s.expected_values,
        }
      })
      const res = await runValidationV2({
        search_set_uuid: searchSetUuid,
        sources: apiSources,
        num_runs: numRuns,
      })
      setResults(res)
      getExtractionQualityHistory(searchSetUuid)
        .then(r => setQualityHistory(r.runs))
        .catch(() => {})
    } catch (reason) {
      setValidationError(reason instanceof Error ? reason.message : 'Validation failed. Your test cases are kept; try again.')
    } finally {
      validationPending.current = false
      setValidating(false)
      onValidationComplete?.()
    }
  }

  const existingUuids = sources.filter(s => s.document_uuid).map(s => s.document_uuid!)

  // No fields: every section on this tab scores fields, so tuning could only
  // fail ("Optimization failed - No extraction fields defined", a few seconds
  // in) and test cases / cross-field rules / detailed validation have nothing
  // to work against. Say what to do first instead of showing the controls.
  // (After the hooks above — the tab must not change its hook order when
  // fields appear.)
  if (items.length === 0) {
    return (
      <div style={{ padding: 'var(--workspace-space-24)', display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-20)' }}>
        <div>
          <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#202124', marginBottom: 'var(--workspace-space-4)' }}>
            Validate & Improve
          </div>
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', lineHeight: 1.5 }}>
            Choose representative sources and enter the expected values before checking the extraction.
          </div>
        </div>
        <ExtractionNeedsFieldsNotice
          savedTestCaseCount={loadingSources ? 0 : sources.length}
          canManage={canManage}
          onAddFields={onAddFields}
        />
      </div>
    )
  }

  const reviewFields = results?.sources.flatMap((source, sourceIndex) => source.fields
    .filter(field => field.accuracy == null || field.accuracy < 1 || field.consistency < 1)
    .map(field => ({ source, sourceIndex, field }))) ?? []

  return (
    <div className="validation-workspace" style={{ padding: 'var(--workspace-space-24)' }}>
      <ValidationNav active={stage} onChange={async next => {
        if (next === 'improve' && !await testCaseSave.retry()) return
        setStage(next)
      }} running={validating}
        summary={stage === 'examples' ? `${sources.length} test sources · ${items.length} fields. Save expected values to measure accuracy.`
          : stage === 'check' ? 'Compare extracted values with your examples. Each repeat checks consistency.'
          : 'Compare alternative settings, then review changes before applying them.'} />
      {creatingSources && <p role="status">{autoFilling ? 'Adding expected values…' : 'Adding test cases…'}</p>}
      {sourceCreateError && <div role="alert">{sourceCreateError} <button type="button" disabled={creatingSources} onClick={() => void retrySourcesRef.current?.()}>Retry adding test cases</button></div>}
      {sourceLoadError && <div role="alert">{sourceLoadError} <button type="button" onClick={() => setSourceLoadAttempt(n => n + 1)}>Retry loading test cases</button></div>}
      {testCaseSave.saving && <p role="status">Saving test-case changes…</p>}
      {testCaseSave.error && <div role="alert">{testCaseSave.error} <button type="button" onClick={() => void testCaseSave.retry()}>Retry saving test cases</button></div>}
      {validationError && <div role="alert">{validationError} <button type="button" disabled={validating} onClick={() => void handleRunValidation()}>Retry validation</button></div>}

      <section hidden={stage !== 'examples'} aria-label="Extraction examples">
      {/* Test cases — the shared input to tuning + detailed validation. */}
      <div>
        <div
          role={sources.length > 0 ? 'button' : undefined}
          tabIndex={sources.length > 0 ? 0 : undefined}
          aria-expanded={sources.length > 0 ? !sourcesCollapsed : undefined}
          aria-controls={sources.length > 0 ? 'test-cases-content' : undefined}
          style={{
            display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', marginBottom: sourcesCollapsed ? 0 : 12,
            cursor: sources.length > 0 ? 'pointer' : 'default',
            userSelect: 'none',
          }}
          onClick={() => sources.length > 0 && setSourcesCollapsed(c => !c)}
          onKeyDown={(e) => {
            if (sources.length > 0 && (e.key === 'Enter' || e.key === ' ')) {
              e.preventDefault()
              setSourcesCollapsed(c => !c)
            }
          }}
        >
          {sources.length > 0 && (
            sourcesCollapsed
              ? <ChevronRight style={{ width: 14, height: 14, color: '#526071' }} aria-hidden="true" />
              : <ChevronDown style={{ width: 14, height: 14, color: '#526071' }} aria-hidden="true" />
          )}
          <span style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#202124' }}>
            Test cases
          </span>
          {sources.length > 0 && sourcesCollapsed && (
            <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', fontWeight: 400 }}>
              ({sources.length} source{sources.length !== 1 ? 's' : ''})
            </span>
          )}
        </div>

        {/* Portability note — surfaces when test cases reference documents. */}
        {portability && portability.document_count > 0 && (
          portability.missing_snapshot_count > 0 ? (
            <div style={{
              display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-12)',
              padding: "var(--workspace-space-12) var(--workspace-space-16)", borderRadius: 'var(--workspace-radius-medium)', marginBottom: 'var(--workspace-space-12)',
              backgroundColor: '#fef2f2', border: '1px solid #fecaca',
            }}>
              <AlertTriangle style={{ width: 16, height: 16, color: '#b91c1c', flexShrink: 0, marginTop: 1 }} />
              <div style={{ flex: 1, fontSize: 'var(--workspace-font-meta)', color: '#7f1d1d', lineHeight: 1.5 }}>
                <strong>{portability.missing_snapshot_count} of {portability.document_count} document-bound test case{portability.document_count !== 1 ? 's' : ''} {portability.missing_snapshot_count === 1 ? 'has' : 'have'} no saved text snapshot.</strong>
                {' '}They will only run for users with access to the original document.
              </div>
            </div>
          ) : (
            <div style={{
              display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-12)',
              padding: "var(--workspace-space-8) var(--workspace-space-16)", borderRadius: 'var(--workspace-radius-medium)', marginBottom: 'var(--workspace-space-12)',
              backgroundColor: '#f0f9ff', border: '1px solid #bae6fd',
            }}>
              <Shield style={{ width: 14, height: 14, color: '#0369a1', flexShrink: 0, marginTop: 'var(--workspace-space-2)' }} />
              <div style={{ flex: 1, fontSize: 'var(--workspace-font-meta)', color: '#075985', lineHeight: 1.5 }}>
                {portability.document_count} test case{portability.document_count !== 1 ? 's' : ''} reference{portability.document_count === 1 ? 's' : ''} a document. Validation runs from the saved text snapshot, so anyone who copies this extraction can re-run validation, and they won't need the original documents.
              </div>
            </div>
          )
        )}

        {/* Sample size penalty alert — always visible, even when collapsed */}
        {qualityHistory.length > 0 && qualityHistory[0].score_breakdown && qualityHistory[0].score_breakdown.sample_size_penalty > 0 && (() => {
          const bd = qualityHistory[0].score_breakdown!
          // Hide alert if user has already addressed the issues
          const needMoreDocs = bd.test_cases_needed > 0 && sources.length < 3
          const needMoreRuns = bd.runs_needed > 0 && numRuns < 3
          if (!needMoreDocs && !needMoreRuns) {
            return (
              <div style={{
                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)',
                padding: "var(--workspace-space-8) var(--workspace-space-16)", borderRadius: 'var(--workspace-radius-medium)', marginTop: sourcesCollapsed ? 10 : 0, marginBottom: sourcesCollapsed ? 0 : 12,
                backgroundColor: '#ecfdf5', border: '1px solid #a7f3d0',
              }}>
                <ShieldCheck style={{ width: 14, height: 14, color: '#15803d', flexShrink: 0 }} />
                <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#065f46' }}>
                  Sample size requirements met. Run validation again to update your score.
                </span>
              </div>
            )
          }
          return (
            <div style={{
              display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-12)',
              padding: "var(--workspace-space-12) var(--workspace-space-16)", borderRadius: 'var(--workspace-radius-medium)', marginTop: sourcesCollapsed ? 10 : 0, marginBottom: sourcesCollapsed ? 0 : 12,
              backgroundColor: '#fffbeb', border: '1px solid #fde68a',
            }}>
              <AlertTriangle style={{ width: 16, height: 16, color: '#92400e', flexShrink: 0, marginTop: 1 }} />
              <div style={{ flex: 1, fontSize: 'var(--workspace-font-meta)', color: '#92400e', lineHeight: 1.5 }}>
                <strong>Quality score reduced due to low sample size.</strong>
                {' '}
                Raw score: <strong>{Math.round(bd.raw_score)}%</strong>, final: <strong>{Math.round(bd.final_score)}%</strong>
                <div style={{ marginTop: 'var(--workspace-space-4)', fontSize: 'var(--workspace-font-meta)', color: '#78350f' }}>
                  {needMoreDocs && <>Add <strong>{3 - sources.length}</strong> more test document{3 - sources.length !== 1 ? 's' : ''} (need 3 total). </>}
                  {needMoreRuns && <>Increase to <strong>3</strong> runs per validation (currently {numRuns}).</>}
                </div>
              </div>
            </div>
          )
        })()}

        {sourcesCollapsed ? null : loadingSources ? (
          <div role="status" style={{
            textAlign: 'center', color: '#888', fontSize: 'var(--workspace-font-control)', padding: "var(--workspace-space-24) 0",
            border: "1px dashed var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)',
          }}>
            <Loader2 aria-hidden="true" style={{ width: 14, height: 14, animation: 'spin 1s linear infinite', display: 'inline-block' }} /> Loading sources...
          </div>
        ) : sourceLoadError ? null : sources.length === 0 ? (
          <div style={{
            textAlign: 'center', padding: "var(--workspace-space-32) var(--workspace-space-16)",
            border: "1px dashed var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)',
          }}>
            <Shield aria-hidden="true" style={{ width: 32, height: 32, color: '#526071', margin: "0 auto var(--workspace-space-12)" }} />
            <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-4)' }}>
              Validate your extraction
            </div>
            <div style={{ fontSize: 'var(--workspace-font-control)', color: '#526071', marginBottom: 'var(--workspace-space-16)', lineHeight: 1.5 }}>
              Add documents with expected values to measure accuracy and consistency across multiple runs.
            </div>
            <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', justifyContent: 'center' }}>
              <button
                type="button"
                onClick={() => setShowDocPicker(true)}
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600,
                  fontFamily: 'inherit', borderRadius: 'var(--workspace-radius-medium)', border: 'none',
                  backgroundColor: 'var(--color-panel-dark)', color: '#fff', cursor: 'pointer',
                }}
              >
                <Plus style={{ width: 14, height: 14 }} aria-hidden="true" /> Add Documents
              </button>
              <button
                type="button"
                onClick={addTextSource}
                disabled={creatingSources || loadingSources || !!sourceLoadError}
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 500,
                  fontFamily: 'inherit', borderRadius: 'var(--workspace-radius-medium)',
                  border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                  color: '#374151', cursor: 'pointer',
                }}
              >
                Add Text
              </button>
            </div>
          </div>
        ) : (
          <div id="test-cases-content" style={{ display: 'flex', flexDirection: 'column', gap: 0 }}>
            {sources.map((src, i) => {
              const isUuidLike = src.document_title && /^[0-9a-f-]{20,}$/i.test(src.document_title)
              const label = (!isUuidLike && src.document_title) || (src.source_type === 'text' ? `Text Chunk ${i + 1}` : `Document ${i + 1}`)
              const docMissing = src.source_type === 'document' && src.document_uuid && src.document_exists === false
              return (
                <div key={src.id} style={{ padding: "var(--workspace-space-12) 0", borderBottom: '1px solid #f0f0f0' }}>
                  <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--workspace-space-8)' }}>
                    <FileText aria-hidden="true" style={{ width: 14, height: 14, color: '#526071', flexShrink: 0 }} />
                    <span style={{ fontSize: 'var(--workspace-font-control)', color: '#202124', flex: '1 1 120px', minWidth: 0, overflowWrap: 'anywhere' }}>
                      {label}
                    </span>
                    {docMissing && (
                      <span
                        style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', fontStyle: 'italic', flexShrink: 0 }}
                        title="The source document was deleted. Validation still runs against the saved snapshot."
                      >
                        source deleted
                      </span>
                    )}
                    <span style={{
                      fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-2) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)',
                      backgroundColor: src.source_type === 'text' ? '#eff6ff' : '#fef3c7',
                      color: src.source_type === 'text' ? '#1d4ed8' : '#92400e',
                    }}>
                      {src.source_type}
                    </span>
                    {src.source_type === 'document' && src.document_uuid && src.document_exists !== false && (
                      <button
                        type="button"
                        onClick={() => viewDocument(src.document_uuid!, src.document_title || label)}
                        style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#526071', display: 'flex' }}
                        title="View document"
                        aria-label={`View document ${label}`}
                      >
                        <Eye style={{ width: 12, height: 12 }} aria-hidden="true" />
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => toggleExpanded(src.id)}
                      style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#526071', display: 'flex' }}
                      title="Expected Values"
                      aria-label={`Expected values for ${label}`}
                      aria-expanded={!!src.expanded}
                      aria-controls={`source-expected-${src.id}`}
                    >
                      {src.expanded
                        ? <ChevronDown style={{ width: 12, height: 12 }} aria-hidden="true" />
                        : <ChevronRight style={{ width: 12, height: 12 }} aria-hidden="true" />
                      }
                    </button>
                    <button
                      type="button"
                      onClick={() => removeSource(src.id)}
                      style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#526071', display: 'flex' }}
                      aria-label={`Remove ${label}`}
                      title="Remove"
                    >
                      <X style={{ width: 12, height: 12 }} aria-hidden="true" />
                    </button>
                  </div>

                  {src.expanded && (
                    <div id={`source-expected-${src.id}`} className="extraction-expected-values" style={{ marginTop: 'var(--workspace-space-8)', marginLeft: 22 }}>
                      {/* Text input for text sources */}
                      {src.source_type === 'text' && (
                        <div style={{ marginBottom: 'var(--workspace-space-8)' }}>
                          <textarea
                            value={src.source_text ?? ''}
                            aria-label="Source text"
                            onChange={e => updateSourceText(src.id, e.target.value)}
                            placeholder="Paste the text to extract from..."
                            rows={3}
                            style={{
                              width: '100%', fontSize: 'var(--workspace-font-meta)', fontFamily: 'inherit',
                              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-6) var(--workspace-space-8)",
                              resize: 'vertical', outline: 'none', boxSizing: 'border-box',
                            }}
                          />
                        </div>
                      )}
                      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-6)' }}>
                        <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#5f6368' }}>
                          Expected Values (optional)
                        </div>
                        {src.source_type === 'document' && src.document_uuid && src.document_exists !== false && (
                          <button
                            type="button"
                            onClick={() => fillFromExtraction(src)}
                            disabled={fillingSourceId === src.id}
                            style={{
                              display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                              padding: "var(--workspace-space-2) 7px", fontSize: 'var(--workspace-font-meta)', fontFamily: 'inherit',
                              borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                              color: fillingSourceId === src.id ? '#6b7280' : '#5f6368',
                              cursor: fillingSourceId === src.id ? 'not-allowed' : 'pointer',
                            }}
                          >
                            {fillingSourceId === src.id ? (
                              <><Loader2 aria-hidden="true" style={{ width: 10, height: 10, animation: 'spin 1s linear infinite' }} /> Filling...</>
                            ) : (
                              <><Sparkles aria-hidden="true" style={{ width: 10, height: 10 }} /> Fill from extraction</>
                            )}
                          </button>
                        )}
                      </div>
                      <p style={{ fontSize: 'var(--workspace-font-meta)', color: '#59616b', marginBottom: 8 }}>Check expected values against the original source. Blank expectations measure consistency, not correctness; auto-filled values still need human review.</p>
                      {fillError && !fillingSourceId && (
                        <div role="alert" style={{ fontSize: 'var(--workspace-font-meta)', color: '#b91c1c', marginBottom: 'var(--workspace-space-6)' }}>
                          {fillError}
                        </div>
                      )}
                      {fillProposal && fillProposal.sourceId === src.id && !fillingSourceId && (
                        <FillProposalNotice
                          text={fillProposal.text}
                          values={fillProposal.values}
                          onKeep={() => void keepFilledValues(src.id, fillProposal.values)}
                          onDiscard={() => setFillProposal(null)}
                        />
                      )}
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-6)' }}>
                        {items.map(item => (
                          <div key={item.id} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-2)' }}>
                            <div className="extraction-expected-row" style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
                              <span style={{
                                fontSize: 'var(--workspace-font-meta)', color: '#374151', width: 120, flexShrink: 0,
                                overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                              }}>
                                {item.searchphrase}
                                {item.is_optional && (
                                  <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#4b5563', background: '#f3f4f6', borderRadius: 3, padding: "0px var(--workspace-space-4)", fontWeight: 500 }}>opt</span>
                                )}
                              </span>
                              <input
                                value={src.expected_values[item.searchphrase] ?? ''}
                                aria-label={`Expected value for ${item.searchphrase}`}
                                onChange={e => updateExpectedValue(src.id, item.searchphrase, e.target.value)}
                                placeholder={item.is_optional ? 'Expected value (optional field)' : 'Expected value'}
                                style={{
                                  flex: '1 1 120px', minWidth: 0, maxWidth: '100%', fontSize: 'var(--workspace-font-meta)', fontFamily: 'inherit',
                                  border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-4) var(--workspace-space-6)",
                                  outline: 'none',
                                  backgroundColor: item.is_optional && !src.expected_values[item.searchphrase] ? '#fafafa' : '#fff',
                                }}
                              />
                              <label
                                title={item.is_optional ? 'Field is optional. No accuracy penalty when blank.' : 'Mark as optional'}
                                style={{ display: 'flex', alignItems: 'center', flexShrink: 0, cursor: 'pointer' }}
                              >
                                <input
                                  type="checkbox"
                                  checked={item.is_optional}
                                  aria-label={`Mark ${item.searchphrase} as optional`}
                                  onChange={() => onUpdateItem(item.id, { is_optional: !item.is_optional })}
                                  style={{ accentColor: '#2563eb', width: 12, height: 12 }}
                                />
                              </label>
                            </div>
                            {item.enum_values.length > 0 && (
                              <div style={{ marginLeft: 126, fontSize: 'var(--workspace-font-meta)', color: '#7c3aed' }}>
                                Allowed: {item.enum_values.join(', ')}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}

        {/* Add buttons */}
        {!sourcesCollapsed && !loadingSources && !sourceLoadError && sources.length > 0 && (
          <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', marginTop: 'var(--workspace-space-12)' }}>
            <button
              type="button"
              onClick={() => setShowDocPicker(true)}
              style={{
                display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                color: '#202124', cursor: 'pointer',
              }}
            >
              <Plus style={{ width: 12, height: 12 }} aria-hidden="true" /> Add Documents
            </button>
            <button
              type="button"
              onClick={addTextSource}
                disabled={creatingSources || loadingSources || !!sourceLoadError}
              style={{
                display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                color: '#202124', cursor: 'pointer',
              }}
            >
              <Plus style={{ width: 12, height: 12 }} aria-hidden="true" /> Add Text
            </button>
          </div>
        )}

        {/* Quick add selected docs */}
        {!sourcesCollapsed && selectedDocUuids.length > 0 && (
          <button
            type="button"
            onClick={() => {
              // We don't have titles here, so use UUIDs as labels
              const newDocs = selectedDocUuids
                .filter(uuid => !existingUuids.includes(uuid))
                .map(uuid => ({ uuid, title: `Document ${uuid.slice(0, 8)}...` }))
              if (newDocs.length > 0) setPendingDocs(newDocs)
            }}
            style={{
              marginTop: 'var(--workspace-space-8)', display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
              padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 500, fontFamily: 'inherit',
              borderRadius: 'var(--workspace-radius-small)', border: '1px dashed #93c5fd', backgroundColor: '#eff6ff',
              color: '#1d4ed8', cursor: 'pointer',
            }}
          >
            Add {selectedDocUuids.filter(u => !existingUuids.includes(u)).length} selected document{selectedDocUuids.filter(u => !existingUuids.includes(u)).length !== 1 ? 's' : ''}
          </button>
        )}
      </div>

      {/* Cross-field rules — feed into the optimizer's fitness function */}
      <CrossFieldRulesSection
        searchSetUuid={searchSetUuid}
        canManage={canManage}
        fieldNames={items.map(i => i.searchphrase)}
      />

      <div className="validation-continue"><button type="button" onClick={() => setStage('check')}>Continue to run &amp; results →</button></div>
      </section>
      <section hidden={stage !== 'check'} aria-label="Extraction run and results">
      {/* Check current settings before considering optional tuning. */}
      <div style={{ borderTop: "1px solid var(--workspace-border)", paddingTop: 'var(--workspace-space-16)' }}>
        <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#202124', marginBottom: 'var(--workspace-space-4)' }}>
          Detailed validation
        </div>
        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-12)' }}>
          Each repeat checks every example and uses model calls. Three repeats help measure consistency.
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--workspace-space-12)' }}>
          <label htmlFor="detailed-validation-replicates" style={{ fontSize: 'var(--workspace-font-control)', color: '#5f6368' }}>Repeats:</label>
          <input
            id="detailed-validation-replicates"
            type="number"
            min={1}
            max={10}
            value={numRuns}
            onChange={e => setNumRuns(Math.min(10, Math.max(1, parseInt(e.target.value) || 1)))}
            style={{
              width: 50, fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-6) var(--workspace-space-8)",
            }}
          />
          <button
            type="button"
            onClick={handleRunValidation}
            disabled={validating || loadingSources || !!sourceLoadError || sources.length === 0}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
              padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 700, fontFamily: 'inherit',
              borderRadius: 'var(--workspace-radius-medium)', border: 'none',
              backgroundColor: 'var(--color-panel-dark)', color: '#fff',
              cursor: validating || sources.length === 0 ? 'not-allowed' : 'pointer',
              opacity: validating || sources.length === 0 ? 0.5 : 1,
            }}
          >
            {validating ? (
              <><Loader2 aria-hidden="true" style={{ width: 14, height: 14, animation: 'spin 1s linear infinite' }} /> Validating...</>
            ) : (
              <><Play aria-hidden="true" style={{ width: 14, height: 14 }} /> Run check</>
            )}
          </button>
        </div>

        {/* Progress display */}
        {validating && (
          <div style={{ marginTop: 'var(--workspace-space-16)' }}>
            <ValidationProgressDisplay
              progress={progress}
              sources={sources}
              numRuns={numRuns}
              numFields={items.length}
              config={extractionConfig}
            />
          </div>
        )}
      </div>

      {/* 4. Results — Executive Summary */}
      {results && (
        <div style={{ borderTop: "1px solid var(--workspace-border)", paddingTop: 'var(--workspace-space-16)', display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-16)' }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', justifyContent: 'space-between' }}>
            <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#202124' }}>Detailed breakdown</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)' }}>
              <button
                type="button"
                onClick={() => downloadValidationCSV(results)}
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                  color: '#374151', cursor: 'pointer',
                }}
              >
                <Download style={{ width: 13, height: 13 }} aria-hidden="true" /> Download CSV
              </button>
              <button
                type="button"
                onClick={handleDownloadResults}
                disabled={downloadingResults}
                title="Download the raw results (JSON + CSV): every replicate's extracted value for every document, for archival and cross-model comparison"
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                  color: '#374151', cursor: downloadingResults ? 'wait' : 'pointer',
                  opacity: downloadingResults ? 0.6 : 1,
                }}
              >
                {downloadingResults
                  ? <Loader2 aria-hidden="true" style={{ width: 13, height: 13, animation: 'spin 1s linear infinite' }} />
                  : <Download style={{ width: 13, height: 13 }} aria-hidden="true" />}
                Download raw data
              </button>
            </div>
          </div>

          <section aria-label="Extraction validation review summary" className="validation-review-summary">
            <strong>{reviewFields.length} {reviewFields.length === 1 ? 'result needs' : 'results need'} review</strong>
            <p>{results.num_sources} {results.num_sources === 1 ? 'source' : 'sources'} · {results.num_runs} runs per source. Compare flagged values with their expected answer.</p>
            <details><summary>How to interpret this result</summary><p>Consistency measures repeated answers, including consistently wrong answers. Fields without expected values have no measured accuracy. These results describe the saved test cases and do not apply tuning settings.</p></details>
          </section>

          <div className="validation-evidence-list" role="region" aria-label="Fields needing review">
            {reviewFields.map(({ source, sourceIndex, field }) => (
              <article className="validation-field-evidence" key={`${sourceIndex}-${field.field_name}`}>
                <header><strong>{field.field_name}</strong><span>{field.accuracy == null ? 'Ungraded' : field.accuracy < 1 ? 'Check answer' : 'Inconsistent'}</span></header>
                <p>{source.source_label}</p>
                <dl><div><dt>Expected</dt><dd>{field.expected || 'No expected value saved'}</dd></div>
                  <div><dt>Extracted</dt><dd>{[...new Set(field.extracted_values)].join(' · ') || 'No value returned'}</dd></div></dl>
              </article>
            ))}
          </div>
          <details className="validation-details"><summary>Metrics &amp; improvement suggestions</summary>
          {/* Raw accuracy and consistency explain individual failures; the saved quality score may also include sample-size penalties. */}

          {/* Executive Summary Card */}
          <div style={{
            display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 120px), 1fr))', gap: 'var(--workspace-space-12)',
            padding: "var(--workspace-space-12) var(--workspace-space-16)", borderRadius: 'var(--workspace-radius-medium)', backgroundColor: '#f9fafb',
            border: "1px solid var(--workspace-border)",
          }}>
            <div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#5f6368', marginBottom: 'var(--workspace-space-2)' }}>Mean Accuracy</div>
              <div style={{ fontSize: 'var(--workspace-font-page-title)', fontWeight: 700, color: _scoreColor(results.executive_summary.mean_accuracy) }}>
                {results.executive_summary.mean_accuracy !== null ? `${Math.round(results.executive_summary.mean_accuracy * 100)}%` : 'N/A'}
              </div>
            </div>
            <div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#5f6368', marginBottom: 'var(--workspace-space-2)' }}>Mean Consistency</div>
              <div style={{ fontSize: 'var(--workspace-font-page-title)', fontWeight: 700, color: _scoreColor(results.executive_summary.mean_consistency) }}>
                {Math.round(results.executive_summary.mean_consistency * 100)}%
              </div>
            </div>
            <div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#5f6368', marginBottom: 'var(--workspace-space-2)' }}>Perfect Fields</div>
              <div style={{ fontSize: 'var(--workspace-font-page-title)', fontWeight: 700, color: '#202124' }}>
                {results.executive_summary.perfect_fields_count}/{results.executive_summary.total_fields_count}
              </div>
            </div>
            <div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#5f6368', marginBottom: 'var(--workspace-space-2)' }}>Std Dev</div>
              <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: '#374151' }}>
                {results.executive_summary.run_to_run_std_dev.toFixed(2)}
              </div>
            </div>
            <div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#5f6368', marginBottom: 'var(--workspace-space-2)' }}>Best Run</div>
              <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#15803d' }}>
                Src {results.executive_summary.best_run.source_index + 1}, Run {results.executive_summary.best_run.run_index + 1} ({results.executive_summary.best_run.correct} correct)
              </div>
            </div>
            <div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#5f6368', marginBottom: 'var(--workspace-space-2)' }}>Worst Run</div>
              <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#b91c1c' }}>
                Src {results.executive_summary.worst_run.source_index + 1}, Run {results.executive_summary.worst_run.run_index + 1} ({results.executive_summary.worst_run.correct} correct)
              </div>
            </div>
          </div>

          {/* Cross-Field rule outcomes — shows fails inline with "False alarm" mark-up */}
          <CrossFieldViolationsPanel
            searchSetUuid={searchSetUuid}
            canManage={canManage}
            summary={results.cross_field_summary}
            results={results.cross_field_results}
          />

          {/* LLM Improvement Suggestions */}
          {(suggestions || loadingSuggestions || (
            (results.aggregate_accuracy !== null && results.aggregate_accuracy < 0.95) ||
            results.aggregate_consistency < 0.95
          )) && (
            <div style={{
              border: '1px solid #fde68a', borderRadius: 'var(--workspace-radius-medium)', padding: "var(--workspace-space-12) var(--workspace-space-16)",
              backgroundColor: '#fffbeb',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
                  <Sparkles aria-hidden="true" style={{ width: 14, height: 14, color: '#92400e' }} />
                  <span style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#92400e' }}>Improvement Suggestions</span>
                </div>
                {!suggestions && !loadingSuggestions && (
                  <button
                    type="button"
                    onClick={handleGetSuggestions}
                    disabled={loadingSuggestions}
                    style={{
                      display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                      padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                      borderRadius: 'var(--workspace-radius-small)', border: '1px solid #fde68a', backgroundColor: '#fff',
                      color: '#92400e', cursor: 'pointer',
                    }}
                  >
                    Get AI Suggestions (uses model calls)
                  </button>
                )}
              </div>
              {loadingSuggestions && (
                <div role="status" aria-live="polite" style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-control)', color: '#92400e', marginTop: 'var(--workspace-space-8)' }}>
                  <Loader2 aria-hidden="true" style={{ width: 14, height: 14, animation: 'spin 1s linear infinite' }} />
                  Analyzing validation results...
                </div>
              )}
              {suggestions && (
                <div
                  className="chat-markdown"
                  style={{ fontSize: 'var(--workspace-font-control)', color: '#78350f', lineHeight: 1.6, marginTop: 'var(--workspace-space-8)' }}
                  dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(marked.parse(suggestions) as string) }}
                />
              )}
            </div>
          )}

          {/* 5. Per-Run Reproducibility */}
          {results.executive_summary.per_run_reproducibility.length > 0 && (
            <div style={{ border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-12)', backgroundColor: '#fff' }}>
              <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#202124', marginBottom: 'var(--workspace-space-8)' }}>Per-Run Reproducibility</div>
              <table style={{ width: '100%', fontSize: 'var(--workspace-font-meta)', borderCollapse: 'collapse' }}>
                <thead>
                  <tr style={{ borderBottom: "1px solid var(--workspace-border)" }}>
                    <th style={{ textAlign: 'left', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#5f6368', fontWeight: 600 }}>Run #</th>
                    {results.executive_summary.per_run_reproducibility.map(pr => (
                      <th key={pr.source_label} style={{ textAlign: 'center', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#5f6368', fontWeight: 600, maxWidth: 100, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {pr.source_label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {Array.from({ length: numRuns }).map((_, runIdx) => (
                    <tr key={runIdx} style={{ borderBottom: '1px solid #f0f0f0' }}>
                      <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#374151', fontWeight: 500 }}>Run {runIdx + 1}</td>
                      {results.executive_summary.per_run_reproducibility.map(pr => {
                        const correct = pr.runs[runIdx] ?? 0
                        const total = items.length
                        const ratio = total > 0 ? correct / total : 0
                        return (
                          <td key={pr.source_label} style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", textAlign: 'center' }}>
                            <span style={{
                              padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)', fontSize: 'var(--workspace-font-meta)',
                              backgroundColor: _scoreBg(ratio), color: _scoreColor(ratio),
                            }}>
                              {correct}
                            </span>
                          </td>
                        )
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          </details>
          {/* 6. Per-Source Expandable Details */}
          {results.sources.map((sr, si) => (
            <div key={si} style={{ border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', overflow: 'hidden' }}>
              <button
                type="button"
                onClick={() => setExpandedSource(expandedSource === `${si}` ? null : `${si}`)}
                aria-expanded={expandedSource === `${si}`}
                aria-controls={`source-detail-${si}`}
                style={{
                  width: '100%', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)',
                  padding: "var(--workspace-space-12) var(--workspace-space-16)", border: 'none', backgroundColor: '#fafafa',
                  cursor: 'pointer', fontFamily: 'inherit', textAlign: 'left',
                }}
              >
                {expandedSource === `${si}`
                  ? <ChevronDown style={{ width: 14, height: 14, color: '#5f6368', flexShrink: 0 }} aria-hidden="true" />
                  : <ChevronRight style={{ width: 14, height: 14, color: '#5f6368', flexShrink: 0 }} aria-hidden="true" />
                }
                <span style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#202124', flex: 1 }}>{sr.source_label}</span>
                <span style={{ fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-2) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: _scoreBg(sr.overall_accuracy), color: _scoreColor(sr.overall_accuracy) }}>
                  {sr.overall_accuracy !== null ? `${Math.round(sr.overall_accuracy * 100)}% acc` : 'N/A'}
                </span>
                <span style={{ fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-2) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: _scoreBg(sr.overall_consistency), color: _scoreColor(sr.overall_consistency) }}>
                  {Math.round(sr.overall_consistency * 100)}% cons
                </span>
              </button>

              {expandedSource === `${si}` && (
                <div id={`source-detail-${si}`} style={{ padding: "0 var(--workspace-space-16) var(--workspace-space-16)" }}>
                  <table style={{ width: '100%', fontSize: 'var(--workspace-font-meta)', borderCollapse: 'collapse', marginTop: 'var(--workspace-space-8)' }}>
                    <thead>
                      <tr style={{ borderBottom: "1px solid var(--workspace-border)" }}>
                        <th style={{ textAlign: 'left', padding: "var(--workspace-space-6) var(--workspace-space-4)", color: '#5f6368', fontWeight: 600 }}>Field</th>
                        <th style={{ textAlign: 'left', padding: "var(--workspace-space-6) var(--workspace-space-4)", color: '#5f6368', fontWeight: 600 }}>Expected</th>
                        <th style={{ textAlign: 'left', padding: "var(--workspace-space-6) var(--workspace-space-4)", color: '#5f6368', fontWeight: 600 }}>Extracted</th>
                        <th style={{ textAlign: 'center', padding: "var(--workspace-space-6) var(--workspace-space-4)", color: '#5f6368', fontWeight: 600 }}>Distinct</th>
                        <th style={{ textAlign: 'center', padding: "var(--workspace-space-6) var(--workspace-space-4)", color: '#5f6368', fontWeight: 600 }}>Cons</th>
                        <th style={{ textAlign: 'center', padding: "var(--workspace-space-6) var(--workspace-space-4)", color: '#5f6368', fontWeight: 600 }}>Acc</th>
                        <th style={{ textAlign: 'center', padding: "var(--workspace-space-6) var(--workspace-space-4)", color: '#5f6368', fontWeight: 600 }}>Errors</th>
                      </tr>
                    </thead>
                    <tbody>
                      {sr.fields.map(f => {
                        const errorEntries = Object.entries(f.error_types).filter(([, v]) => v > 0)
                        return (
                          <tr key={f.field_name} style={{ borderBottom: '1px solid #f0f0f0' }}>
                            <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-4)", color: '#202124', fontWeight: 500 }}>{f.field_name}</td>
                            <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-4)", color: '#5f6368', maxWidth: 120, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{f.expected ?? '-'}</td>
                            <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-4)", color: '#202124', maxWidth: 140, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                              {f.most_common_value ?? 'null'}
                            </td>
                            <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-4)", textAlign: 'center', color: '#374151' }}>{f.distinct_value_count}</td>
                            <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-4)", textAlign: 'center' }}>
                              <span style={{ padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: _scoreBg(f.consistency), color: _scoreColor(f.consistency), fontSize: 'var(--workspace-font-meta)' }}>
                                {Math.round(f.consistency * 100)}%
                              </span>
                            </td>
                            <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-4)", textAlign: 'center' }}>
                              {f.accuracy !== null ? (
                                <span style={{ padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: _scoreBg(f.accuracy), color: _scoreColor(f.accuracy), fontSize: 'var(--workspace-font-meta)' }}>
                                  {Math.round(f.accuracy * 100)}%
                                </span>
                              ) : (
                                <span style={{ color: '#526071', fontSize: 'var(--workspace-font-meta)' }}>N/A</span>
                              )}
                            </td>
                            <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-4)", textAlign: 'center', fontSize: 'var(--workspace-font-meta)' }}>
                              {errorEntries.length > 0
                                ? errorEntries.map(([t, c]) => `${t}:${c}`).join(', ')
                                : <span style={{ color: '#526071' }}>-</span>
                              }
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          ))}

          {/* 8. Error Type Summary */}
          {Object.keys(results.error_type_summary).length > 0 && (
            <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', flexWrap: 'wrap' }}>
              {Object.entries(results.error_type_summary).map(([type, count]) => (
                <span key={type} style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                  padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', borderRadius: 'var(--workspace-radius-small)',
                  backgroundColor: type === 'missing' ? '#fef2f2' : type === 'wrong_value' ? '#fef2f2' : type === 'format_difference' ? '#fffbeb' : '#eff6ff',
                  color: type === 'missing' ? '#b91c1c' : type === 'wrong_value' ? '#b91c1c' : type === 'format_difference' ? '#92400e' : '#1d4ed8',
                  fontWeight: 600,
                }}>
                  {type.replace('_', ' ')}: {count}
                </span>
              ))}
            </div>
          )}

        </div>
      )}

      {/* 3. Quality History — graph only, expandable run table */}
      {qualityHistory.length > 1 && (
        <div style={{
          border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)',
          backgroundColor: '#fff',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', marginBottom: 'var(--workspace-space-12)' }}>
            <TrendingUp aria-hidden="true" style={{ width: 14, height: 14, color: '#526071' }} />
            <span style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#202124' }}>Quality History</span>
            <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>({qualityHistory.length} runs)</span>
          </div>
          <QualityHistoryChart runs={qualityHistory} />

          {/* Expand toggle for run details */}
          <button
            type="button"
            onClick={() => setHistoryExpanded(!historyExpanded)}
            aria-expanded={historyExpanded}
            aria-controls="quality-history-run-table"
            style={{
              display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)', marginTop: 'var(--workspace-space-8)',
              fontSize: 'var(--workspace-font-meta)', color: '#526071', background: 'none', border: 'none',
              cursor: 'pointer', padding: "var(--workspace-space-4) 0", fontFamily: 'inherit',
            }}
          >
            {historyExpanded
              ? <ChevronDown style={{ width: 12, height: 12 }} aria-hidden="true" />
              : <ChevronRight style={{ width: 12, height: 12 }} aria-hidden="true" />}
            {historyExpanded ? 'Hide run details' : 'Show all runs'}
          </button>

          {/* Collapsible run comparison table */}
          {historyExpanded && (
            <table id="quality-history-run-table" style={{ width: '100%', fontSize: 'var(--workspace-font-meta)', borderCollapse: 'collapse', marginTop: 'var(--workspace-space-4)' }}>
              <thead>
                <tr style={{ borderBottom: "1px solid var(--workspace-border)" }}>
                  <th style={{ width: 20, padding: "var(--workspace-space-4) var(--workspace-space-2)" }} />
                  <th style={{ textAlign: 'left', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Date</th>
                  <th style={{ textAlign: 'right', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Score</th>
                  <th style={{ textAlign: 'right', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Acc</th>
                  <th style={{ textAlign: 'right', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Cons</th>
                  <th style={{ textAlign: 'left', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Config</th>
                  <th style={{ textAlign: 'left', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Model</th>
                </tr>
              </thead>
              <tbody>
                {qualityHistory.map((run) => {
                  const scoreColor = run.score >= 90 ? '#15803d' : run.score >= 70 ? '#92400e' : '#b91c1c'
                  const isExpanded = expandedRunId === run.uuid
                  return (
                    <Fragment key={run.uuid}>
                      <tr
                        role="button"
                        tabIndex={0}
                        aria-expanded={isExpanded}
                        aria-label={`Run from ${new Date(run.created_at).toLocaleDateString()}, score ${Math.round(run.score)}`}
                        style={{ borderBottom: '1px solid #f3f4f6', cursor: 'pointer' }}
                        onClick={() => setExpandedRunId(isExpanded ? null : run.uuid)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault()
                            setExpandedRunId(isExpanded ? null : run.uuid)
                          }
                        }}
                      >
                        <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-2)", color: '#526071' }}>
                          {isExpanded
                            ? <ChevronDown style={{ width: 12, height: 12 }} aria-hidden="true" />
                            : <ChevronRight style={{ width: 12, height: 12 }} aria-hidden="true" />}
                        </td>
                        <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#374151' }}>
                          {new Date(run.created_at).toLocaleDateString()}
                        </td>
                        <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", textAlign: 'right', fontWeight: 600, color: scoreColor }}>
                          {Math.round(run.score)}
                          {run.score_breakdown && run.score_breakdown.sample_size_penalty > 0 && (
                            <span title={`Raw score: ${Math.round(run.score_breakdown.raw_score)} (reduced due to small sample size)`}
                              style={{ color: '#92400e', fontSize: 'var(--workspace-font-meta)', marginLeft: 'var(--workspace-space-2)', verticalAlign: 'super' }}>*</span>
                          )}
                        </td>
                        <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", textAlign: 'right', color: '#374151' }}>
                          {run.accuracy != null ? `${Math.round(run.accuracy * 100)}%` : '-'}
                        </td>
                        <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", textAlign: 'right', color: '#374151' }}>
                          {run.consistency != null ? `${Math.round(run.consistency * 100)}%` : '-'}
                        </td>
                        <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)" }}>
                          <span style={{
                            display: 'inline-block', padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)',
                            backgroundColor: '#f3f4f6', color: '#4b5563', fontSize: 'var(--workspace-font-meta)',
                          }}>
                            {_summarizeConfig(run.extraction_config)}
                          </span>
                        </td>
                        <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontSize: 'var(--workspace-font-meta)' }}>
                          {run.model || '-'}
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr>
                          <td colSpan={7} style={{ padding: "var(--workspace-space-8) var(--workspace-space-6) var(--workspace-space-12) var(--workspace-space-24)", backgroundColor: '#f9fafb' }}>
                            {run.score_breakdown && run.score_breakdown.sample_size_penalty > 0 && (
                              <div style={{
                                display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-8)',
                                padding: "var(--workspace-space-8) var(--workspace-space-12)", marginBottom: 'var(--workspace-space-8)', borderRadius: 'var(--workspace-radius-small)',
                                backgroundColor: '#fffbeb', border: '1px solid #fde68a',
                              }}>
                                <AlertTriangle style={{ width: 14, height: 14, color: '#92400e', flexShrink: 0, marginTop: 1 }} />
                                <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#92400e', lineHeight: 1.5 }}>
                                  <strong>Score reduced by sample size confidence penalty</strong>
                                  <br />
                                  Raw score: <strong>{Math.round(run.score_breakdown.raw_score)}</strong> → Final: <strong>{Math.round(run.score_breakdown.final_score)}</strong> ({`-${Math.round(run.score_breakdown.sample_size_penalty)} pts`})
                                  <br />
                                  <span style={{ color: '#78350f' }}>
                                    {run.score_breakdown.test_cases_needed > 0 && run.score_breakdown.runs_needed > 0
                                      ? `Add ${run.score_breakdown.test_cases_needed} more test case${run.score_breakdown.test_cases_needed > 1 ? 's' : ''} and increase to ${3} runs per test case to reach full confidence.`
                                      : run.score_breakdown.test_cases_needed > 0
                                        ? `Add ${run.score_breakdown.test_cases_needed} more test case${run.score_breakdown.test_cases_needed > 1 ? 's' : ''} to reach full confidence.`
                                        : `Increase to ${3} runs per test case to reach full confidence.`
                                    }
                                  </span>
                                </div>
                              </div>
                            )}
                            <div style={{ fontWeight: 600, color: '#4b5563', marginBottom: 'var(--workspace-space-4)' }}>Field results</div>
                            {searchSetUuid && <QualityRunResults searchSetUuid={searchSetUuid} runUuid={run.uuid} />}
                            <div style={{ fontWeight: 600, color: '#4b5563', margin: 'var(--workspace-space-12) 0 var(--workspace-space-4)' }}>Extraction settings</div>
                            {_renderConfigDetails(run.extraction_config)}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          )}
        </div>
      )}

      {/* Share — offered at any score; the server takes any score */}
      <EditorShareCallout
        itemKind="search_set"
        itemId={searchSetUuid}
        itemTitle={itemTitle}
        kindNoun="extraction"
        score={
          qualityHistory.length > 0
            ? qualityHistory[0].score
            : results
              // No quality record yet: the same estimate this run's summary uses
              ? Math.round((results.executive_summary.mean_accuracy ?? 0) * 60 + (results.executive_summary.mean_consistency ?? 0) * 40)
              : null
        }
        verified={verified}
      />

      </section>
      <section hidden={stage !== 'improve'} aria-label="Advanced: tune extraction">
        <h3 style={{ fontWeight: 600 }}>Improve extraction</h3>
        <p style={{ fontSize: 'var(--workspace-font-meta)', color: '#59616b', marginBlock: 8 }}>Optional: compare alternative settings using additional model calls. Review the wizard’s budget and application options before starting. Detailed validation above checks current settings and records quality history without changing extraction settings. Tuning can propose or apply different settings according to the options you choose.</p>
      {/* Applying tuning writes the shared ValidationRun / quality tile. */}
      <ExtractionAutovalidatePanel
        searchSetUuid={searchSetUuid}
        canManage={canManage}
        onApplied={() => { onValidationComplete?.(); void reloadQualityHistory() }}
      />

      </section>

      {showDocPicker && (
        <DocumentPickerDialog
          onSelect={(docs) => {
            setShowDocPicker(false)
            setPendingDocs(docs)
          }}
          onClose={() => setShowDocPicker(false)}
          excludeUuids={existingUuids}
        />
      )}

      {/* Auto-populate prompt after selecting documents */}
      {pendingDocs && (
        <div style={{
          position: 'fixed', inset: 0, backgroundColor: 'rgba(0,0,0,0.4)',
          display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000,
        }}>
          <div style={{
            backgroundColor: '#fff', borderRadius: 'var(--workspace-radius-large)', padding: 'var(--workspace-space-24)', maxWidth: 440, width: '90%',
            boxShadow: '0 20px 60px rgba(0,0,0,0.15)',
          }}>
            <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 700, color: '#202124', marginBottom: 'var(--workspace-space-8)' }}>
              Auto-populate expected values?
            </div>
            <div style={{ fontSize: 'var(--workspace-font-control)', color: '#5f6368', lineHeight: 1.6, marginBottom: 'var(--workspace-space-20)' }}>
              Run extraction on {pendingDocs.length === 1 ? 'this document' : `these ${pendingDocs.length} documents`} and
              use the results as expected values. You can review and correct them afterwards.
            </div>
            <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', justifyContent: 'flex-end' }}>
              <button
                type="button"
                disabled={autoFilling}
                onClick={() => {
                  const docs = pendingDocs
                  setPendingDocs(null)
                  addDocuments(docs, false)
                }}
                style={{
                  padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-medium)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                  color: '#374151', cursor: 'pointer',
                }}
              >
                No, add empty
              </button>
              <button
                type="button"
                disabled={autoFilling}
                onClick={() => {
                  const docs = pendingDocs
                  setPendingDocs(null)
                  addDocuments(docs, true)
                }}
                style={{
                  padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 700, fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-medium)', border: 'none',
                  backgroundColor: 'var(--color-panel-dark)', color: '#fff',
                  cursor: autoFilling ? 'not-allowed' : 'pointer',
                  opacity: autoFilling ? 0.6 : 1,
                }}
              >
                {autoFilling ? 'Extracting...' : 'Yes, auto-populate'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function QualityHistoryChart({ runs }: { runs: QualityHistoryRun[] }) {
  const data = qualityChartData(runs)
  const showRaw = data.some(d => d.raw != null)
  const latestScore = data.length > 0 ? data[data.length - 1].score : 0
  const lineColor = latestScore >= 90 ? '#16a34a' : latestScore >= 70 ? '#92400e' : '#b91c1c'

  return (
    <div>
      {/* Tall enough that 85 and 100 don't land on the same pixel row. */}
      <div style={{ width: '100%', height: 200 }}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -20 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
            <XAxis dataKey="label" tick={{ fontSize: 'var(--workspace-font-meta)', fill: '#6b7280' }} interval="preserveStartEnd" />
            <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} interval={0} tick={{ fontSize: 'var(--workspace-font-meta)', fill: '#6b7280' }} />
            <Tooltip
              contentStyle={{ fontSize: 'var(--workspace-font-meta)', borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)" }}
              formatter={(value, name) => [`${Number(value ?? 0)}`, name === 'raw' ? 'Before sample-size penalty' : 'Score']}
            />
            <Line type="monotone" dataKey="score" stroke={lineColor} strokeWidth={2} dot={{ r: 3 }} name="score" isAnimationActive={false} />
            {showRaw && (
              <Line type="monotone" dataKey="raw" stroke="#9ca3af" strokeWidth={1.5} strokeDasharray="4 3" dot={{ r: 2 }} name="raw" connectNulls isAnimationActive={false} />
            )}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-4)' }}>
        <span><span aria-hidden="true" style={{ display: 'inline-block', width: 14, borderTop: `2px solid ${lineColor}`, verticalAlign: 'middle', marginRight: 4 }} />Score (as in the run table)</span>
        {showRaw && (
          <span><span aria-hidden="true" style={{ display: 'inline-block', width: 14, borderTop: '2px dashed #9ca3af', verticalAlign: 'middle', marginRight: 4 }} />Before the sample-size penalty</span>
        )}
      </div>
    </div>
  )
}

function _summarizeConfig(config?: Record<string, unknown> | null): string {
  if (!config || Object.keys(config).length === 0) return 'default'
  if (config.mode === 'two_pass') return 'two_pass'
  if (config.mode === 'one_pass') return 'one_pass'
  return 'default'
}

function _renderConfigDetails(config?: Record<string, unknown> | null): React.ReactNode {
  if (!config || Object.keys(config).length === 0) {
    return <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', fontStyle: 'italic' }}>System defaults were used</span>
  }

  const kvStyle: React.CSSProperties = {
    display: 'grid', gridTemplateColumns: 'auto 1fr', gap: "var(--workspace-space-2) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)',
  }
  const labelStyle: React.CSSProperties = { color: '#526071', fontWeight: 500 }
  const valStyle: React.CSSProperties = { color: '#374151' }
  const sectionStyle: React.CSSProperties = { fontWeight: 600, color: '#4b5563', fontSize: 'var(--workspace-font-meta)', marginTop: 'var(--workspace-space-6)', marginBottom: 'var(--workspace-space-2)' }

  const mode = (config.mode as string) || 'one_pass'
  const onePass = config.one_pass as Record<string, unknown> | undefined
  const twoPass = config.two_pass as Record<string, unknown> | undefined
  const chunking = config.chunking as Record<string, unknown> | undefined
  const repetition = config.repetition as Record<string, unknown> | undefined

  const bool = (v: unknown) => v ? 'Yes' : 'No'

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-4)' }}>
      <div style={kvStyle}>
        <span style={labelStyle}>Mode</span>
        <span style={valStyle}>{mode}</span>
      </div>

      {mode === 'one_pass' && onePass && (
        <>
          <div style={sectionStyle}>One-pass settings</div>
          <div style={kvStyle}>
            <span style={labelStyle}>Thinking</span>
            <span style={valStyle}>{bool(onePass.thinking)}</span>
            <span style={labelStyle}>Structured</span>
            <span style={valStyle}>{bool(onePass.structured)}</span>
            {typeof onePass.model === 'string' && <>
              <span style={labelStyle}>Model override</span>
              <span style={valStyle}>{String(onePass.model)}</span>
            </>}
          </div>
        </>
      )}

      {mode === 'two_pass' && twoPass && (() => {
        const p1 = twoPass.pass_1 as Record<string, unknown> | undefined
        const p2 = twoPass.pass_2 as Record<string, unknown> | undefined
        return (
          <>
            {p1 && (
              <>
                <div style={sectionStyle}>Pass 1 (draft)</div>
                <div style={kvStyle}>
                  <span style={labelStyle}>Thinking</span>
                  <span style={valStyle}>{bool(p1.thinking)}</span>
                  <span style={labelStyle}>Structured</span>
                  <span style={valStyle}>{bool(p1.structured)}</span>
                  {typeof p1.model === 'string' && <>
                    <span style={labelStyle}>Model</span>
                    <span style={valStyle}>{String(p1.model)}</span>
                  </>}
                </div>
              </>
            )}
            {p2 && (
              <>
                <div style={sectionStyle}>Pass 2 (final)</div>
                <div style={kvStyle}>
                  <span style={labelStyle}>Thinking</span>
                  <span style={valStyle}>{bool(p2.thinking)}</span>
                  <span style={labelStyle}>Structured</span>
                  <span style={valStyle}>{bool(p2.structured)}</span>
                  {typeof p2.model === 'string' && <>
                    <span style={labelStyle}>Model</span>
                    <span style={valStyle}>{String(p2.model)}</span>
                  </>}
                </div>
              </>
            )}
          </>
        )
      })()}

      {chunking && (
        <>
          <div style={sectionStyle}>Chunking</div>
          <div style={kvStyle}>
            <span style={labelStyle}>Enabled</span>
            <span style={valStyle}>{bool(chunking.enabled)}</span>
            {chunking.max_keys_per_chunk != null && <>
              <span style={labelStyle}>Max keys/chunk</span>
              <span style={valStyle}>{String(chunking.max_keys_per_chunk)}</span>
            </>}
          </div>
        </>
      )}

      {repetition && (
        <>
          <div style={sectionStyle}>Repetition</div>
          <div style={kvStyle}>
            <span style={labelStyle}>Enabled</span>
            <span style={valStyle}>{bool(repetition.enabled)}</span>
          </div>
        </>
      )}
    </div>
  )
}

function _scoreColor(score: number | null): string {
  if (score === null) return '#9ca3af'
  if (score >= 0.9) return '#15803d'
  if (score >= 0.7) return '#92400e'
  return '#b91c1c'
}

function _scoreBg(score: number | null): string {
  if (score === null) return '#f3f4f6'
  if (score >= 0.9) return '#ecfdf5'
  if (score >= 0.7) return '#fffbeb'
  return '#fef2f2'
}

/* ── Shared ── */

function PanelHeader({ title, onClose }: { title: string; onClose: () => void }) {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: "var(--workspace-space-16) var(--workspace-space-24)",
        borderBottom: "1px solid var(--workspace-border)",
        backgroundColor: '#fff',
        flexShrink: 0,
      }}
    >
      <div style={{ fontSize: 'var(--workspace-font-section-title)', fontWeight: 600, color: '#202124', letterSpacing: '-0.01em' }}>
        {title}
      </div>
      <button
        type="button"
        aria-label="Close extraction"
        onClick={onClose}
        style={{
          background: 'none',
          border: 'none',
          cursor: 'pointer',
          padding: 'var(--workspace-space-4)',
          borderRadius: 'var(--workspace-radius-small)',
          color: '#5f6368',
          display: 'flex',
        }}
      >
        <X style={{ width: 20, height: 20 }} />
      </button>
    </div>
  )
}
