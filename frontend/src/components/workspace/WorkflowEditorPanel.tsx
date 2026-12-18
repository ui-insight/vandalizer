import { qualityPresentation } from '../../lib/qualityLabels'
import { ProjectContextRunOption } from '../projects/ProjectContextRunOption'
import { ValidationNav, type ValidationStage } from '../shared/ValidationNav'
import { workflowTaskLabel, workflowTaskTitle } from './workflowTaskLabels'
import './workflow-builder.css'
import { PanelEditorSurface } from '../shared/PanelEditorSurface'
import React, { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  X, Play, Square, Loader2, Plus, Trash2, Pencil, SlidersHorizontal,
  FileText, Filter, Outdent, Globe, Image, Code,
  Bug, Search, Zap, Download, Package, CheckCircle, XCircle,
  MousePointerClick, PenTool, ClipboardCheck, Flag,
  ChevronDown, ChevronRight, ArrowUp, ArrowDown, GripVertical,
  Circle, MinusCircle, Hand, Keyboard, Sparkles, ShieldCheck, Type,
  ArrowRight, Pause, TrendingUp, RefreshCw,
  Clock, Copy, Check, FolderInput, Link2, Info, AlertTriangle,
  Cpu, GitBranch, ScanSearch, FolderPlus, CalendarClock, LayoutDashboard,
} from 'lucide-react'
import { useWorkspace } from '../../contexts/WorkspaceContext'
import { useToast } from '../../contexts/ToastContext'
import { useAuth } from '../../hooks/useAuth'
import { useValidationDraftSave } from '../../hooks/useValidationDraftSave'
import { withAdminRemedy } from '../../utils/truncationWarning'
import { useShareLink } from '../../lib/shareLink'
import { runModelLabel } from '../../lib/runModel'
import { useConfirm } from '../shared/useConfirm'
import { getProjectDocuments } from '../../api/projects'
import {
  getWorkflow, addStep, deleteStep, addTask, deleteTask, updateTask,
  updateWorkflow, updateStep, downloadResults, downloadBatchResults, testStep, getTestStepStatus,
  reorderSteps, validateWorkflow, runWorkflow, streamWorkflowStatus, createTempDocuments,
  getWorkflowQualityHistory, getWorkflowImprovementSuggestions, getWorkflowQualityStatus,
  getValidationPlan, updateValidationPlan, generateValidationPlan, validationReportUrl,
  getValidationInputs, updateValidationInputs,
  proposeTestCases, synthesizeTestCase, acceptTestCases,
  getExpectedOutputs, deleteExpectedOutput,
  exportWorkflowUrl, importIntoWorkflow, getWorkflowHistory, duplicateWorkflow,
  improvePrompt, suggestKbQueries,
} from '../../api/workflows'
import { RunHistoryTab } from './RunHistoryTab'
import { WorkflowVersionsTab } from './WorkflowVersionsTab'
import { useOnWorkflowEdited } from '../../lib/workflowEdits'
import { StalePlanBanner } from './StalePlanBanner'
import { WorkflowAutovalidatePanel } from './WorkflowAutovalidatePanel'
import { isTaskDraft, newTaskDraft, saveTaskEdit, type TaskEdit } from './taskDraft'
import type { ValidationCheck, ValidationCheckDefinition, ValidationInputDefinition, QualityHistoryRun, BatchStatus, WorkflowQualityStatus, PromptImprovement, KbQuerySuggestion } from '../../api/workflows'
import { ItemPickerModal } from './ItemPickerModal'
import { getFeatureFlags, getModels } from '../../api/config'
import { searchDocuments, pollStatus as pollDocumentStatus } from '../../api/documents'
import { convertDocumentsToKB } from '../../api/knowledge'
import { useAdminQuery } from '../admin/shared/useAdminQuery'
import { listCredentials } from '../../api/credentials'
import type { CredentialType } from '../../types/credential'
import { CredentialQuickCreateModal } from './CredentialQuickCreateModal'
import { listKnowledgeBases } from '../../api/knowledge'
import { listAllFolders } from '../../api/folders'
import type { KnowledgeBase } from '../../types/knowledge'
import { listItems as listSearchSetItems, suggestFields, getSearchSet } from '../../api/extractions'
import { inlineExtractionFields, withInlineExtractionFields, withoutInlineExtractionFields } from '../../lib/extractionFields'
import { useWorkflowRunner } from '../../hooks/useWorkflowRunner'
import { useLastWorkflowRun } from '../../hooks/useLastWorkflowRun'
import { WorkflowLastRunNotice } from './WorkflowLastRunNotice'
import { ApiError } from '../../api/client'
import { MAX_NAME_LENGTH, normalizeName } from '../../utils/nameValidation'
import { computeReorderedIds } from '../../utils/reorder'
import { formatPageLocator } from '../../utils/pageLocator'
import type { Workflow, WorkflowStep, WorkflowTask, WorkflowStatus, WorkflowCitation, ModelInfo, SearchSetItem, KbGroundingConfig, WorkflowSourcing } from '../../types/workflow'
import { describeUnfinishedSteps, findUnfinishedSteps, promptTaskIsEmpty } from './workflowStepIssues'
import { DocumentPickerDialog } from '../shared/DocumentPickerDialog'
import { CollapsibleSection } from '../shared/CollapsibleSection'
import { FixedDocumentsZone, stripFixedDocumentFlags, type FixedDocument } from './FixedDocumentsZone'
import { StepInputSources } from './StepInputSources'
import { CitedMarkdown, citationLocator, useCitationPopover } from './CitedMarkdown'
import { DocumentCitationChip, citationFromFieldSource, citationFromFillReport } from './DocumentCitation'
import { SourcedJson, structuredLeafSpan, textLeafSpan, useSourcing } from './Sourcing'
import { fieldSupportState, type ExtractionFieldSource } from '../../api/extractions'
import {
  DEFAULT_STEP_INPUT, deriveStepInput, INPUT_SOURCE_LABELS, inputValuePatch,
  readInputValue, taskOverridesStepInput, TASK_INPUT_OVERRIDE_KEY,
  type StepInputValue, type TaskInputSource,
} from './stepInputConfig'
import { FileOutputCard } from './FileOutputCard'
import { summarizeFilePayload } from './outputFilePayload'
import { EmailOutputButton } from './EmailOutputButton'
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { LineChart, Line, XAxis, YAxis, Tooltip, CartesianGrid, ResponsiveContainer } from 'recharts'
import { QualityBadge } from '../library/QualityBadge'
import { QualitySparkline } from '../library/QualitySparkline'
import { SaveWorkflowOutputDialog } from './SaveWorkflowOutputDialog'
import { WorkflowArtifactAction } from './WorkflowArtifactAction'
import { useQualitySparkline } from '../../hooks/useQualitySparkline'
import { relativeTime } from '../../utils/time'
import { EditorShareCallout } from '../library/EditorShareCallout'
import { getReview, approveReview, rejectReview } from '../../api/reviews'
import { useMyReviewCount } from '../../hooks/useMyReviewCount'
import type { ReviewDetail } from '../../api/reviews'
import { ColdStartHero } from '../shared/ColdStartHero'
import { TermDef } from '../shared/TermDef'
import { splitFieldTerms } from '../../utils/extractionTerms'
import { assertedTierNote } from '../../lib/qualityLabels'

// ---------------------------------------------------------------------------
// Types & constants
// ---------------------------------------------------------------------------

type Tab = 'design' | 'input' | 'validate' | 'advanced' | 'versions' | 'history'
type TaskCategory = 'all' | 'text' | 'files' | 'web' | 'output' | 'workspace'
// Task types that can be grounded in knowledge bases (`kb_grounding`), a
// per-task setting independent of the step's input (backend: every node that
// builds its context through _build_combined_context or the extraction
// engine's reference context).
const GROUNDABLE_TASKS = ['Prompt', 'Extraction', 'Formatter', 'Format', 'ResearchNode', 'FormFiller']

interface TaskTypeDef {
  name: string
  label: string
  icon: typeof Filter
  color: string
  categories: TaskCategory[]
  enabled: boolean
  description: string
}

export const TASK_TYPES: TaskTypeDef[] = [
  { name: 'Extraction', label: 'Extractions', icon: Filter, color: '#b91c1c', categories: ['all', 'text'], enabled: true,
    description: 'Pulls structured fields out of the step input (names, dates, amounts, etc.) using prompts you define per field.' },
  { name: 'Prompt', label: 'Prompts', icon: MousePointerClick, color: '#1d4ed8', categories: ['all', 'text'], enabled: true,
    description: 'Write instructions to summarize, rewrite, or analyze the input.' },
  { name: 'Formatter', label: 'Format', icon: Outdent, color: '#15803d', categories: ['all', 'text'], enabled: true,
    description: 'Reformats the step input into a target shape (markdown, JSON, table, etc.) without further analysis.' },
  { name: 'Browser', label: 'Browser Automation', icon: Globe, color: '#1d4ed8', categories: ['all', 'web'], enabled: false,
    description: 'Drives a real browser to interact with web pages: click, type, scroll, capture results.' },
  { name: 'AddDocument', label: 'Add Document', icon: FileText, color: '#7c3aed', categories: ['all', 'files'], enabled: true,
    description: 'Pulls a document from your library or files into the workflow as input for later steps.' },
  { name: 'AddWebsite', label: 'Add Website', icon: Globe, color: '#0891b2', categories: ['all', 'web'], enabled: true,
    description: 'Fetches a single web page and adds its contents as input for later steps.' },
  { name: 'DescribeImage', label: 'Describe Image', icon: Image, color: '#ec4899', categories: ['all', 'web'], enabled: false,
    description: 'Sends an image to a vision model and returns a written description of what it shows.' },
  { name: 'CodeNode', label: 'Code Node', icon: Code, color: '#f59e0b', categories: ['all', 'web'], enabled: false,
    description: 'Runs a small block of code against the step input for custom transforms.' },
  { name: 'CrawlerNode', label: 'Crawler Node', icon: Bug, color: '#84cc16', categories: ['all', 'web'], enabled: true,
    description: 'Recursively follows links from a starting URL and collects page contents for downstream steps.' },
  { name: 'ResearchNode', label: 'Deep Analysis', icon: Search, color: '#8b5cf6', categories: ['all', 'text'], enabled: true,
    description: 'Find key points in your documents and turn them into a research report.' },
  { name: 'WebSearch', label: 'Web Search', icon: ScanSearch, color: '#0d9488', categories: ['all', 'web'], enabled: true,
    description: 'Searches the web and passes the results, each with its URL, to later steps. Needs a web search provider set up by an administrator.' },
  { name: 'KnowledgeBaseQuery', label: 'Knowledge Base Query', icon: Sparkles, color: '#0ea5e9', categories: ['all', 'text'], enabled: true,
    description: 'Get a cited answer or matching passages from a knowledge base.' },
  { name: 'APINode', label: 'API Node', icon: Zap, color: '#f97316', categories: ['all', 'web'], enabled: true,
    description: 'Calls an external HTTP API and returns the parsed response for downstream steps to use.' },
  { name: 'DocumentRenderer', label: 'Document Renderer', icon: FileText, color: '#0d9488', categories: ['all', 'output'], enabled: true,
    description: 'Renders the step output into a downloadable file — PDF, Word (DOCX), Markdown or plain text — and saves it to the workflow result.' },
  { name: 'FormFiller', label: 'Form Filler', icon: MousePointerClick, color: '#e11d48', categories: ['all', 'output'], enabled: true,
    description: 'Maps the step output into the fields of a target form template and produces the filled form.' },
  { name: 'DataExport', label: 'Data Export', icon: Download, color: '#059669', categories: ['all', 'output'], enabled: true,
    description: 'Export structured data as a downloadable JSON or CSV file.' },
  { name: 'PackageBuilder', label: 'Package Builder', icon: Package, color: '#6366f1', categories: ['all', 'output'], enabled: false,
    description: 'Bundles multiple workflow outputs together into a single zip package.' },
  { name: 'Approval', label: 'Approval Gate', icon: Hand, color: '#a855f7', categories: ['all', 'output'], enabled: true,
    description: 'Pauses the workflow until a designated reviewer approves or rejects the result so far.' },
  // Workspace steps: an RA routine ("New subaward intake") in one run. They
  // change the workspace only in real runs; put an Approval Gate before them
  // to review once first.
  { name: 'CreateProject', label: 'Create Project', icon: FolderPlus, color: '#0f766e', categories: ['all', 'workspace'], enabled: true,
    description: 'Creates a project named from the document and moves the run\'s files into it. A file already in a project reuses that project.' },
  { name: 'InboxDeadlines', label: 'Add Deadlines to RA Inbox', icon: CalendarClock, color: '#b45309', categories: ['all', 'workspace'], enabled: true,
    description: 'Reads the files for reporting deadlines, required material and sponsor limits, checks each against its quoted page, and adds the ones that pass to the project\'s RA inbox. Put it after Create Project.' },
  { name: 'AwardSnapshotPage', label: 'Award Snapshot Page', icon: LayoutDashboard, color: '#4338ca', categories: ['all', 'workspace'], enabled: true,
    description: 'Builds the project\'s award snapshot (key facts with sources, deadlines, status) and saves it as a project Page. Put it after Create Project.' },
]

const CATEGORIES: { key: TaskCategory; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'text', label: 'Text' },
  { key: 'files', label: 'Files' },
  { key: 'web', label: 'Web & Code' },
  { key: 'output', label: 'Output' },
  { key: 'workspace', label: 'Workspace' },
]

const TABS: { key: Tab; label: string; icon: typeof PenTool }[] = [
  { key: 'design', label: 'Design', icon: PenTool },
  { key: 'input', label: 'Inputs & outputs', icon: Zap },
  { key: 'validate', label: 'Validate', icon: ClipboardCheck },
  { key: 'advanced', label: 'Advanced', icon: SlidersHorizontal },
  { key: 'versions', label: 'Versions', icon: GitBranch },
  { key: 'history', label: 'History', icon: Clock },
]

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function getTaskColor(name: string): string {
  const found = TASK_TYPES.find(t => t.name === name)
  if (found) return found.color
  if (name === 'Format') return '#15803d'
  return '#6b7280'
}

function getTaskIcon(name: string) {
  const found = TASK_TYPES.find(t => t.name === name)
  if (found) return found.icon
  if (name === 'Format') return Outdent
  return FileText
}


const TEST_MESSAGES = [
  'Preparing document...',
  'Running your task...',
  'Processing with AI...',
  'Still working...',
  'Almost there...',
]

// Task types where Test Step is meaningful and safe. Excludes:
//   - Approval: backend test handler doesn't support it
//   - BrowserAutomation, CodeNode: real side effects make "test" misleading
// KnowledgeBaseQuery is read-only (a vector lookup), so it is safe to test.
// APINode is included because issuing the configured request is exactly what
// users need to test/debug — the tooltip already warns of real network calls.
const TEST_STEP_SUPPORTED_TYPES = new Set([
  'Extraction', 'Prompt', 'Formatter', 'Format', 'AddWebsite', 'AddDocument',
  'DescribeImage', 'CrawlerNode', 'ResearchNode', 'DocumentRenderer',
  'FormFiller', 'DataExport', 'PackageBuilder', 'KnowledgeBaseQuery', 'APINode', 'WebSearch',
  // Tested as a preview: Test Step never changes the workspace.
  'CreateProject', 'InboxDeadlines', 'AwardSnapshotPage',
])

// Steps whose test input is their own configuration — a URL, an endpoint, a
// knowledge-base question — rather than the run's documents. Testing one with
// no document selected is the normal case, not a missing prerequisite.
const TEST_STEP_NO_DOCUMENT_TYPES = new Set([
  'APINode', 'CrawlerNode', 'AddWebsite', 'KnowledgeBaseQuery', 'WebSearch',
])

const TEST_STEP_NEEDS_DOCUMENT_HINT =
  'Select a document in the library first — this step is tested against one selected document.'

function testStepTooltip(usesDocument: boolean): string {
  return [
    'Tests this step in isolation: prior steps are NOT run.',
    'If this step references earlier step output, that input will be empty.',
    '',
    'What it does:',
    '• Runs only this step with its current configuration',
    ...(usesDocument ? ['• Uses one document as input — the one chosen under "Test against"'] : []),
    '• Makes real LLM / network calls (spends real tokens)',
    '• Shows the raw output below',
    '',
    "What it doesn't do:",
    '• Run upstream steps to build context',
    ...(usesDocument ? ['• Iterate over all selected documents (one test, one document)'] : []),
    '• Persist the result; close the panel and it’s gone',
  ].join('\n')
}

// ---------------------------------------------------------------------------
// Main component
// ---------------------------------------------------------------------------

export function WorkflowEditorPanel() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { user } = useAuth()
  const shareLink = useShareLink()
  const confirm = useConfirm()
  const { openWorkflowId, workflowOpenSignal, openWorkflowShareToken, openWorkflow, closeWorkflow, consumeWorkflowSession, selectedDocUuids, selectedFolderUuids, bumpActivitySignal, activeProjectUuid } = useWorkspace()
  const [workflow, setWorkflow] = useState<Workflow | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [activeTab, setActiveTab] = useState<Tab>('design')
  const [editingStepId, setEditingStepId] = useState<string | null>(null)
  const [showTaskPicker, setShowTaskPicker] = useState(false)
  const [taskPickerCategory, setTaskPickerCategory] = useState<TaskCategory>('all')
  const [showNewStepModal, setShowNewStepModal] = useState(false)
  const [newStepName, setNewStepName] = useState('')
  const [editingTitle, setEditingTitle] = useState(false)
  const [titleValue, setTitleValue] = useState('')
  const [editingDesc, setEditingDesc] = useState(false)
  const [descValue, setDescValue] = useState('')
  const [showDownloadPopup, setShowDownloadPopup] = useState(false)
  const [editingTask, setEditingTask] = useState<TaskEdit | null>(null)
  const runner = useWorkflowRunner()
  // Set by a restore (which clears the Output box) until the next run starts.
  const [restoredSinceRun, setRestoredSinceRun] = useState(false)
  useEffect(() => { if (runner.sessionId || runner.batchId) setRestoredSinceRun(false) }, [runner.sessionId, runner.batchId])
  useEffect(() => { setRestoredSinceRun(false) }, [openWorkflowId])
  const [batchMode, setBatchMode] = useState(false)
  const [useProjectContext, setUseProjectContext] = useState(false)
  useEffect(() => { setUseProjectContext(false) }, [activeProjectUuid, openWorkflowId])
  const [runElapsed, setRunElapsed] = useState(0)
  const [textInput, setTextInput] = useState('')
  const [qualityStatus, setQualityStatus] = useState<WorkflowQualityStatus | null>(null)
  const { scores: sparklineScores, refresh: refreshSparkline } = useQualitySparkline('workflow', openWorkflowId ?? undefined)
  const [nudgeDismissed, setNudgeDismissed] = useState(false)
  // Per-step output from the most recent run, fetched lazily so a step's last
  // output is viewable even on a fresh editor open (no run started this session).
  const lastRun = useLastWorkflowRun(openWorkflowId, openWorkflowShareToken ?? undefined)
  const lastRunStepsOutput = (lastRun.status?.steps_output ?? null) as Record<string, unknown> | null
  const lastRunMeta = lastRun.lastRun ? { finishedAt: lastRun.lastRun.finished_at, status: lastRun.lastRun.status } : null
  const lastRunSourcing = lastRun.sourcing
  const runTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const titleInputRef = useRef<HTMLInputElement>(null)
  const descInputRef = useRef<HTMLTextAreaElement>(null)
  const newStepInputRef = useRef<HTMLInputElement>(null)
  const importInputRef = useRef<HTMLInputElement>(null)
  const tabBarRef = useRef<HTMLDivElement>(null)
  const editorRef = useRef<HTMLDivElement>(null)
  const revealSessionRef = useRef<string | null>(null)
  const [tabsCompact, setTabsCompact] = useState(false)

  useEffect(() => {
    if (!runner.status || runner.sessionId !== revealSessionRef.current) return
    const output = editorRef.current?.querySelector<HTMLElement>('[data-workflow-results]')
    if (!output) return
    revealSessionRef.current = null
    output.scrollIntoView({ block: 'start' })
    output.focus({ preventScroll: true })
  }, [runner.sessionId, runner.status, activeTab])

  useEffect(() => {
    const el = tabBarRef.current
    if (!el) return
    const observer = new ResizeObserver(entries => {
      for (const entry of entries) {
        setTabsCompact(entry.contentRect.width < 520)
      }
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [loading])

  const editingStep = editingStepId
    ? workflow?.steps.find(s => s.id === editingStepId) ?? null
    : null

  // Per-step output to show in the step editor: prefer a run started this session
  // (freshest); otherwise fall back to the lazily-fetched most-recent run.
  // A run of another version (before a restore or chat edit) ran different
  // steps, so its per-step output isn't shown against this version's steps.
  const ranThisVersion = (status: WorkflowStatus | null | undefined) =>
    !status || status.workflow_version == null || workflow?.version == null || status.workflow_version === workflow.version
  const liveStepsOutput = ranThisVersion(runner.status) ? (runner.status?.steps_output ?? null) as Record<string, unknown> | null : null
  const hasLiveStepsOutput = !!liveStepsOutput && Object.keys(liveStepsOutput).length > 0
  const effectiveStepsOutput = hasLiveStepsOutput ? liveStepsOutput : ranThisVersion(lastRun.status) ? lastRunStepsOutput : null
  const effectiveRunMeta = hasLiveStepsOutput
    ? { finishedAt: null, status: runner.status?.status ?? 'running' }
    : ranThisVersion(lastRun.status) ? lastRunMeta : null
  const effectiveSourcing = hasLiveStepsOutput
    ? (runner.status?.sourcing ?? null)
    : ranThisVersion(lastRun.status) ? lastRunSourcing : null

  // --- data fetching ---

  const refresh = useCallback(async () => {
    if (!openWorkflowId) return
    setLoading(true)
    setLoadError(null)
    try {
      const wf = await getWorkflow(openWorkflowId, openWorkflowShareToken ?? undefined)
      setWorkflow(wf)
    } catch (reason) {
      setWorkflow(null)
      setLoadError(reason instanceof Error ? reason.message : 'Could not load this workflow.')
    } finally {
      setLoading(false)
    }
    refreshSparkline()
    getWorkflowQualityStatus(openWorkflowId).then(setQualityStatus).catch(() => {})
  }, [openWorkflowId, openWorkflowShareToken, refreshSparkline])

  useEffect(() => { refresh() }, [refresh])
  // Chat's update_workflow replaces this workflow's steps; reload so the
  // editor never edits steps that no longer exist.
  useOnWorkflowEdited(openWorkflowId, () => {
    void queryClient.invalidateQueries({ queryKey: ['workflows'] })
    return refresh()
  })

  // Load results from a pending session (e.g. clicking a completed activity).
  // workflowOpenSignal reruns this when a rail click re-opens the workflow
  // that's already on screen (switching between two runs of it), since
  // openWorkflowId alone doesn't change in that case.
  useEffect(() => {
    const sid = consumeWorkflowSession()
    if (sid) {
      runner.loadSession(sid)
    }
  }, [openWorkflowId, workflowOpenSignal]) // eslint-disable-line react-hooks/exhaustive-deps

  // Fetch quality status on mount
  useEffect(() => {
    if (!openWorkflowId) return
    getWorkflowQualityStatus(openWorkflowId).then(setQualityStatus).catch(() => {})
    const key = `quality-nudge-dismissed-wf-${openWorkflowId}`
    setNudgeDismissed(!!localStorage.getItem(key))
  }, [openWorkflowId])

  // --- run elapsed timer ---

  useEffect(() => {
    if (runner.running) {
      setRunElapsed(0)
      runTimerRef.current = setInterval(() => setRunElapsed(e => e + 1), 1000)
    } else if (runTimerRef.current) {
      clearInterval(runTimerRef.current)
      runTimerRef.current = null
    }
    return () => { if (runTimerRef.current) clearInterval(runTimerRef.current) }
  }, [runner.running])

  // --- focus helpers ---

  useEffect(() => {
    if (editingTitle && titleInputRef.current) {
      titleInputRef.current.focus()
      titleInputRef.current.select()
    }
  }, [editingTitle])

  useEffect(() => {
    if (editingDesc && descInputRef.current) {
      descInputRef.current.focus()
      descInputRef.current.select()
    }
  }, [editingDesc])

  useEffect(() => {
    if (showNewStepModal && newStepInputRef.current) {
      newStepInputRef.current.focus()
    }
  }, [showNewStepModal])

  // --- handlers ---

  // Block edits on shared/verified workflows. If blocked, offer to make a copy.
  // Returns true if the edit should not proceed on the current workflow.
  const confirmCopyOnEdit = (): boolean => {
    const isVerified = !!(workflow as Workflow & { verified?: boolean })?.verified
    const verifiedBlock = isVerified && !user?.is_examiner
    const sharedBlock = workflow?.can_manage === false
    if (!verifiedBlock && !sharedBlock) return false
    const message = verifiedBlock
      ? (
        <>
          This workflow is accepted for sharing. Make an independent copy to edit it.
          <br /><br />
          Your independent copy will be saved to {user?.current_team ? 'your current team’s Library' : 'Mine in Library'}. Later edits stay separate.
        </>
      )
      : (
        <>
          This workflow is shared with you. Make a copy to edit?
          <br /><br />
          Your independent copy will be saved to {user?.current_team ? 'your current team’s Library' : 'Mine in Library'}. Later edits stay separate.
        </>
      )
    void confirm({ message, confirmLabel: 'Make a copy' }).then((ok) => {
      if (ok) void handleMakeCopy()
    })
    return true
  }

  const handleTitleSave = async () => {
    const cleanName = normalizeName(titleValue)
    if (!openWorkflowId || !cleanName) {
      setEditingTitle(false)
      return
    }
    if (confirmCopyOnEdit()) {
      setEditingTitle(false)
      return
    }
    try {
      await updateWorkflow(openWorkflowId, { name: cleanName })
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Failed to rename workflow', 'error')
    }
    setEditingTitle(false)
    refresh()
  }

  const handleDescSave = async () => {
    if (!openWorkflowId) {
      setEditingDesc(false)
      return
    }
    if (confirmCopyOnEdit()) {
      setEditingDesc(false)
      return
    }
    const cleanDesc = descValue.trim()
    // No-op if unchanged, so a stray click-then-blur doesn't fire a needless PATCH.
    if (cleanDesc === (workflow?.description ?? '').trim()) {
      setEditingDesc(false)
      return
    }
    // Send an empty string (not undefined) so a cleared description actually clears
    // server-side — the backend only writes the field when it's not None.
    await updateWorkflow(openWorkflowId, { description: cleanDesc })
    setEditingDesc(false)
    refresh()
  }

  const handleAddStep = async () => {
    if (!openWorkflowId || !newStepName.trim()) return
    if (confirmCopyOnEdit()) {
      setShowNewStepModal(false)
      return
    }
    try {
      const result = (await addStep(openWorkflowId, { name: newStepName.trim() })) as { id?: string }
      setShowNewStepModal(false)
      setNewStepName('')
      await refresh()
      if (result?.id) setEditingStepId(result.id)
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Failed to add step', 'error')
      setShowNewStepModal(false)
      refresh()
    }
  }

  const handleDeleteStep = async (stepId: string) => {
    setEditingStepId(null)
    setShowTaskPicker(false)
    await deleteStep(stepId)
    refresh()
  }

  const handleAddTask = (taskType: TaskTypeDef) => {
    if (!editingStepId) return
    if (confirmCopyOnEdit()) {
      setShowTaskPicker(false)
      return
    }
    // Nothing is saved yet: the task is created when its details are saved
    // (support ticket: an abandoned pick left an empty task in the step).
    setShowTaskPicker(false)
    setEditingTask(newTaskDraft(editingStepId, taskType.name))
  }

  // X on a new task goes back to the task list, with nothing added.
  const handleCloseTaskEditor = () => {
    const draft = isTaskDraft(editingTask)
    setEditingTask(null)
    if (draft) setShowTaskPicker(true)
  }

  const handleDeleteTask = async (taskId: string) => {
    await deleteTask(taskId)
    refresh()
  }

  const handleEditTask = (task: WorkflowTask) => {
    setEditingTask({ ...task, data: { ...task.data } })
  }

  const handleSaveTask = async (_taskId: string, data: Record<string, unknown>) => {
    if (!editingTask) return
    try {
      await saveTaskEdit(editingTask, data, { addTask, updateTask })
    } catch (err) {
      const fallback = isTaskDraft(editingTask) ? 'Failed to add task' : 'Failed to save task'
      toast(err instanceof Error ? err.message : fallback, 'error')
      return
    }
    setEditingTask(null)
    refresh()
  }

  // Input lives on the step: one PATCH writes it for every task in the step.
  // For a step authored back when input was per-task and whose tasks disagree,
  // the odd ones out are pinned to the advanced per-task override in the same
  // save, so lifting the shared answer never silently repoints a task.
  const handleStepInputSave = async (
    step: WorkflowStep,
    value: StepInputValue,
    divergentTasks: WorkflowTask[],
  ) => {
    try {
      await updateStep(step.id, { data: { ...step.data, ...inputValuePatch(value) } })
      for (const task of divergentTasks) {
        await updateTask(task.id, {
          data: { ...task.data, [TASK_INPUT_OVERRIDE_KEY]: true },
        })
      }
    } catch (err) {
      toast(err instanceof Error ? err.message : "Couldn't save this step's input", 'error')
      return
    }
    refresh()
  }

  const handleStepNameSave = async (stepId: string, newName: string) => {
    if (!newName.trim()) return
    await updateStep(stepId, { name: newName.trim() })
    refresh()
  }

  const handleToggleOutput = async (stepId: string, isOutput: boolean) => {
    await updateStep(stepId, { is_output: isOutput })
    refresh()
  }

  const handleMoveStep = async (stepIndex: number, direction: 'up' | 'down') => {
    if (!workflow || !openWorkflowId) return
    const steps = [...workflow.steps]
    const newIndex = direction === 'up' ? stepIndex - 1 : stepIndex + 1
    if (newIndex < 0 || newIndex >= steps.length) return
    ;[steps[stepIndex], steps[newIndex]] = [steps[newIndex], steps[stepIndex]]
    await reorderSteps(openWorkflowId, steps.map(s => s.id))
    refresh()
  }

  // Drag-and-drop reorder: move dragId to sit before/after targetId. Operates
  // on the full steps array (including hidden empty "Document" trigger steps)
  // so hidden steps keep their position in the persisted order.
  const handleDropStep = async (dragId: string, targetId: string, position: 'before' | 'after') => {
    if (!workflow || !openWorkflowId) return
    const ids = computeReorderedIds(workflow.steps.map(s => s.id), dragId, targetId, position)
    if (!ids) return
    await reorderSteps(openWorkflowId, ids)
    refresh()
  }

  const isTextInput = workflow?.input_config?.trigger_type === 'text_input'
  const isNoInput = workflow?.input_config?.trigger_type === 'no_input'
  // Whether the run is blocked for lack of required input. "No input"
  // workflows never require input; text needs non-empty text; otherwise a doc
  // — unless a project is active, in which case the run falls back to all of
  // the project's files.
  // Fixed documents (Input tab) are merged into every run by the loader, so
  // they satisfy the selection on their own; a project does the same.
  const fixedDocCount = workflow?.input_config?.fixed_documents?.length ?? 0
  const runInput = describeRunInput({
    triggerType: workflow?.input_config?.trigger_type as string | undefined,
    selectedCount: selectedDocUuids.length,
    selectedFolderCount: selectedFolderUuids.length,
    fixedCount: fixedDocCount,
    hasProject: !!activeProjectUuid,
    textInput,
  })
  const missingInput = runInput.missing
  // A workflow with nothing to do still "runs": it completes in milliseconds
  // and hands back the input document's uuid as its output. The empty
  // "Document" step is the run's own input placeholder — the canvas hides it,
  // so a workflow carrying only that one reads as empty and is treated as
  // such here too.
  const hasSteps = (workflow?.steps ?? []).some(s => !(s.name === 'Document' && s.tasks.length === 0))
  // A step that can't do anything (a Prompt task with no instructions) used
  // to run anyway: the engine sent a placeholder to the model and the run
  // completed green with "The context does not contain a prompt to enter."
  // as its deliverable. The engine now fails such a step; block the run here
  // so the user is pointed at the step instead of at a failed run.
  const unfinishedSteps = findUnfinishedSteps(workflow?.steps ?? [])
  const unfinishedStepsMessage = describeUnfinishedSteps(unfinishedSteps)
  const runBlocked = runner.running || missingInput || !hasSteps || unfinishedSteps.length > 0

  const handleRun = async () => {
    if (!openWorkflowId || !hasSteps || unfinishedSteps.length > 0) return

    // The workflow-level model (canvas selector). Empty → backend picks the
    // system default. The engine applies it to steps without their own model.
    const runModel = (workflow?.input_config?.default_model as string) || undefined

    // Ticked folders go to the server, which runs on the documents inside
    // them (subfolders included), as "Run workflow on folder" and chat do.
    const startRun = (uuids: string[], batch: boolean) => runner.start(
      openWorkflowId, uuids, runModel, batch,
      useProjectContext && activeProjectUuid ? activeProjectUuid : undefined,
      runFolderUuids(workflow?.input_config?.trigger_type as string | undefined, selectedFolderUuids),
    )
    try {
      if (isNoInput) {
        // Run with no documents and no text — the steps generate/fetch their
        // own content (e.g. API calls, KB queries, static prompts).
        setActiveTab('design')
        await startRun([], false)
      } else if (isTextInput) {
        if (!textInput.trim()) return
        // Convert text to temp document, then combine with any selected docs
        const { document_uuids: textUuids } = await createTempDocuments(openWorkflowId, [
          { text: textInput.trim(), label: 'Text input' },
        ])
        const allUuids = [...textUuids, ...selectedDocUuids]
        setActiveTab('design')
        await startRun(allUuids, false)
      } else {
        // Default to the whole project when nothing is explicitly selected;
        // failing that, the fixed documents alone (the run loader merges them
        // in, so an empty explicit selection is a valid run).
        let uuids = selectedDocUuids
        if (uuids.length === 0 && selectedFolderUuids.length === 0) {
          if (activeProjectUuid) {
            uuids = (await getProjectDocuments(activeProjectUuid)).document_uuids
            if (uuids.length === 0 && fixedDocCount === 0) {
              toast('No files in this project to run on yet', 'info')
              return
            }
          } else if (fixedDocCount === 0) {
            return
          }
        }
        setActiveTab('design')
        await startRun(uuids, batchMode)
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to run workflow'
      toast(msg, 'error')
      // If the workflow was deleted out from under us, refresh so the panel
      // flips to its "Workflow not found." state instead of acting alive.
      if (err instanceof ApiError && err.status === 404) {
        refresh()
      }
    }
  }

  const canManage = workflow?.can_manage !== false
  // Validation authoring is a step below managing: an examiner reviewing a
  // submission may build its plan and test data and run validation without
  // being able to edit the workflow. Older payloads omit the flag.
  const canValidate = workflow?.can_validate ?? canManage
  const [duplicating, setDuplicating] = useState(false)

  // Persist the workflow-level default model (applied to every step that has no
  // model of its own). Optimistic: reflect the choice immediately, then save.
  const handleSetDefaultModel = async (model: string) => {
    if (!openWorkflowId || !workflow) return
    const nextInputConfig = { ...(workflow.input_config || {}), default_model: model }
    setWorkflow({ ...workflow, input_config: nextInputConfig })
    try {
      await updateWorkflow(openWorkflowId, { input_config: nextInputConfig })
    } catch {
      toast('Failed to save model', 'error')
      refresh()
    }
  }

  const duplicatingRef = useRef(false)
  const handleMakeCopy = async () => {
    if (!openWorkflowId || duplicatingRef.current) return
    duplicatingRef.current = true
    setDuplicating(true)
    try {
      const copy = (await duplicateWorkflow(openWorkflowId, openWorkflowShareToken ?? undefined)) as { id?: string }
      if (copy?.id) {
        toast('Copied workflow. Opening your editable version.', 'success')
        openWorkflow(copy.id)
      } else {
        toast('Failed to copy workflow', 'error')
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to copy workflow'
      toast(msg, 'error')
    } finally {
      duplicatingRef.current = false
      setDuplicating(false)
    }
  }

  // --- loading / error ---

  if (loading) {
    return (
      <div className="flex h-full flex-col" style={{ backgroundColor: '#fff' }}>
        <PanelHeader title="Loading..." onClose={closeWorkflow} />
        <div role="status" style={{ padding: 40, textAlign: 'center', color: '#59616b', fontSize: 'var(--workspace-font-control)' }}>Loading workflow...</div>
      </div>
    )
  }

  if (!workflow) {
    return (
      <div className="flex h-full flex-col" style={{ backgroundColor: '#fff' }}>
        <PanelHeader title="Workflow" onClose={closeWorkflow} />
        <div role="alert" style={{ padding: 'var(--workspace-space-24)', textAlign: 'center', color: '#b91c1c', fontSize: 'var(--workspace-font-control)' }}><p>{loadError || 'Workflow unavailable.'}</p><button type="button" onClick={() => void refresh()} style={{ marginTop: 'var(--workspace-space-12)' }}>Retry workflow</button><p style={{ marginTop: 'var(--workspace-space-12)', color: '#59616b' }}>Close this panel to return to your Library.</p></div>
      </div>
    )
  }

  // --- tab badge counts ---
  const inputBadge = 0

  // --- render ---

  return (
    <div ref={editorRef} className="workflow-editor flex h-full flex-col" style={{ backgroundColor: '#fff', position: 'relative', containerType: 'inline-size' }}>
      {/* Keep a usable canvas when enlarged text makes the header/run controls
          taller than the pane. The whole setup can scroll; editors still cover
          the visible pane rather than an off-screen part of that scroll area. */}
      <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0, overflowY: 'auto' }}>
      {/* ===== HEADER ===== */}
      <div className="workflow-editor__header" style={{ padding: "var(--workspace-space-16) var(--workspace-space-24)", borderBottom: "1px solid var(--workspace-border)", flexShrink: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          {editingTitle ? (
            <input
              aria-label="Workflow name"
              ref={titleInputRef}
              value={titleValue}
              maxLength={MAX_NAME_LENGTH}
              onChange={e => setTitleValue(e.target.value)}
              onBlur={handleTitleSave}
              onKeyDown={e => {
                if (e.key === 'Enter') handleTitleSave()
                if (e.key === 'Escape') setEditingTitle(false)
              }}
              style={{
                fontSize: 'var(--workspace-font-section-title)', fontWeight: 600, color: '#202124', border: "1px solid var(--workspace-border)",
                borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-2) var(--workspace-space-8)", fontFamily: 'inherit', outline: 'none',
                flex: 1, marginRight: 'var(--workspace-space-8)',
              }}
            />
          ) : (
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', flex: 1 }}>
              <span style={{ fontSize: 'var(--workspace-font-section-title)', fontWeight: 600, color: '#202124', letterSpacing: '-0.01em' }}>
                {workflow.name}
              </span>
              <button
                type="button"
                aria-label="Rename workflow"
                title="Rename workflow"
                onClick={() => { setTitleValue(workflow.name); setEditingTitle(true) }}
                style={{ background: 'none', border: 'none', padding: 0, cursor: 'pointer', display: 'flex', flexShrink: 0 }}
              >
                <Pencil style={{ width: 14, height: 14, color: '#526071' }} />
              </button>
              {((workflow as Workflow & { verified?: boolean }).verified || !canManage) && (
                <span
                  title={
                    (workflow as Workflow & { verified?: boolean }).verified
                      ? 'Shared with everyone: make a copy to edit'
                      : 'Shared with you: make a copy to edit'
                  }
                  style={{ display: 'inline-flex', alignItems: 'center' }}
                >
                  <ShieldCheck style={{ width: 14, height: 14, color: '#b45309' }} />
                </span>
              )}
              {qualityStatus && (
                <>
                  <QualityBadge
                    tier={qualityStatus.tier}
                    score={qualityStatus.score ?? null}
                    regressionPending={qualityStatus.regression_pending_review}
                    outdated={qualityStatus.stale || qualityStatus.config_changed || !!qualityStatus.model_changed || !!qualityStatus.test_cases_changed}
                    lastValidatedAt={qualityStatus.last_validated_at}
                    testCaseCount={qualityStatus.num_test_cases}
                  />
                  {sparklineScores.length >= 2 && <QualitySparkline scores={sparklineScores} />}
                </>
              )}
              {qualityStatus?.last_validated_at && (
                <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', whiteSpace: 'nowrap' }}>
                  Validated {relativeTime(qualityStatus.last_validated_at)}
                </span>
              )}
            </div>
          )}
          <input
            aria-label="Import workflow JSON file"
            ref={importInputRef}
            type="file"
            accept=".json"
            style={{ display: 'none' }}
            onChange={async (e) => {
              const f = e.target.files?.[0]
              if (!f) return
              e.target.value = ''
              if (!workflow) return
              const hasContent = (workflow.steps?.length ?? 0) > 0
              if (hasContent && !(await confirm({
                title: 'Import workflow?',
                message: (
                  <>
                    This will replace all steps and configuration in <strong>{workflow.name}</strong> with the contents of the imported file. This cannot be undone. Continue?
                  </>
                ),
                confirmLabel: 'Import',
                destructive: true,
              }))) {
                return
              }
              try {
                await importIntoWorkflow(workflow.id, f)
                await queryClient.invalidateQueries({ queryKey: ['workflows'] })
                await refresh()
                toast('Workflow imported successfully', 'success')
              } catch (err: unknown) {
                toast(err instanceof Error ? err.message : 'Import failed', 'error')
              }
            }}
          />
          {canManage && (
            <button
              type="button"
              aria-label="Copy share link"
              onClick={() => shareLink('workflow', workflow.id, workflow.name)}
              title="Copy share link"
              style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', borderRadius: 'var(--workspace-radius-small)', color: '#5f6368', display: 'flex', flexShrink: 0 }}
            >
              <Link2 style={{ width: 18, height: 18 }} />
            </button>
          )}
          <button
            type="button"
            aria-label="Close workflow"
            onClick={closeWorkflow}
            style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', borderRadius: 'var(--workspace-radius-small)', color: '#5f6368', display: 'flex', flexShrink: 0 }}
          >
            <X style={{ width: 20, height: 20 }} />
          </button>
        </div>
        {(activeTab === 'design' || editingDesc) && (editingDesc ? (
          <textarea
            aria-label="Workflow description"
            ref={descInputRef}
            value={descValue}
            rows={2}
            placeholder="A one sentence description of the workflow's purpose."
            onChange={e => setDescValue(e.target.value)}
            onBlur={handleDescSave}
            onKeyDown={e => {
              // Enter saves; Shift+Enter inserts a newline. Escape cancels.
              if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); handleDescSave() }
              if (e.key === 'Escape') setEditingDesc(false)
            }}
            style={{
              fontSize: 'var(--workspace-font-control)', color: '#202124', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
              padding: "var(--workspace-space-4) var(--workspace-space-8)", fontFamily: 'inherit', outline: 'none', resize: 'vertical',
              width: '100%', marginTop: 'var(--workspace-space-6)',
            }}
          />
        ) : workflow.description ? (
          <div style={{ display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-6)', fontSize: 'var(--workspace-font-control)', color: '#5f6368', marginTop: 'var(--workspace-space-4)' }}>
            <span>{workflow.description}</span>
            <button
              type="button"
              aria-label="Edit description"
              title="Edit description"
              onClick={() => { setDescValue(workflow.description ?? ''); setEditingDesc(true) }}
              style={{ background: 'none', border: 'none', padding: 0, cursor: 'pointer', display: 'flex', flexShrink: 0, marginTop: 'var(--workspace-space-2)' }}
            >
              <Pencil style={{ width: 12, height: 12, color: '#526071' }} />
            </button>
          </div>
        ) : canManage ? (
          <button
            type="button"
            onClick={() => { setDescValue(''); setEditingDesc(true) }}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)', cursor: 'pointer', fontSize: 'var(--workspace-font-control)', color: '#526071', marginTop: 'var(--workspace-space-4)', background: 'none', border: 'none', padding: 0, fontFamily: 'inherit' }}
          >
            <Pencil style={{ width: 12, height: 12 }} />
            <span>Add a description</span>
          </button>
        ) : null)}
      </div>

      {/* ===== TAB BAR ===== */}
      {!runner.sessionId && !runner.batchId && !runner.running && <WorkflowLastRunNotice
        run={lastRun.lastRun} error={lastRun.error} onRetry={lastRun.retry}
        onShow={async sessionId => {
          revealSessionRef.current = sessionId
          setActiveTab('design')
          const loaded = await runner.loadSession(sessionId)
          if (!loaded) {
            revealSessionRef.current = null
            toast('Could not open this run. Try Show last run again.', 'error')
          }
        }}
      />}
      <div ref={tabBarRef} role="tablist" aria-label="Workflow editor sections" style={{ display: 'flex', flexWrap: 'wrap', borderBottom: "1px solid var(--workspace-border)", padding: tabsCompact ? '0 8px' : '0 24px', backgroundColor: '#fff', flexShrink: 0 }}>
        {TABS.map(tab => {
          const TabIcon = tab.icon
          const badge = tab.key === 'input' ? inputBadge : 0
          // Colored dot for validate tab
          let tabDot: string | null = null
          if (tab.key === 'validate' && qualityStatus) {
            if (qualityStatus.status === 'unvalidated') tabDot = '#9ca3af'
            else if (qualityStatus.stale || qualityStatus.drift_reasons?.length) tabDot = '#eab308'
            else if (qualityStatus.score != null && qualityStatus.score < 50) tabDot = '#b91c1c'
          }
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              id={`wf-tab-${tab.key}`}
              aria-selected={activeTab === tab.key}
              aria-controls="wf-tabpanel"
              tabIndex={activeTab === tab.key ? 0 : -1}
              onClick={() => setActiveTab(tab.key)}
              title={tab.label}
              aria-label={tab.label}
              onKeyDown={event => {
                const index = TABS.findIndex(item => item.key === tab.key)
                const next = event.key === 'ArrowRight' ? (index + 1) % TABS.length : event.key === 'ArrowLeft' ? (index + TABS.length - 1) % TABS.length : event.key === 'Home' ? 0 : event.key === 'End' ? TABS.length - 1 : -1
                if (next < 0) return
                event.preventDefault()
                setActiveTab(TABS[next].key)
                tabBarRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus()
              }}
              style={{
                padding: tabsCompact ? '10px 8px' : '12px 20px', fontSize: 'var(--workspace-font-control)',
                fontWeight: activeTab === tab.key ? 700 : 500,
                fontFamily: 'inherit', background: 'none', border: 'none',
                borderBottom: activeTab === tab.key
                  ? '3px solid var(--highlight-color, #eab308)'
                  : '3px solid transparent',
                color: activeTab === tab.key
                  ? '#111827'
                  : '#6b7280',
                cursor: 'pointer',
                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                position: 'relative',
              }}
            >
              <TabIcon style={{ width: 14, height: 14 }} />
              {tab.label}
              {tabDot && (
                <span style={{
                  width: 6, height: 6, borderRadius: '50%',
                  backgroundColor: tabDot, display: 'inline-block',
                }} />
              )}
              {badge > 0 && (
                <span style={{
                  minWidth: 18, height: 18, borderRadius: 9, fontSize: 'var(--workspace-font-meta)', fontWeight: 700,
                  backgroundColor: 'var(--highlight-color, #eab308)',
                  color: 'var(--highlight-text-color, #000)',
                  display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                  padding: "0 var(--workspace-space-6)",
                }}>
                  {badge}
                </span>
              )}
            </button>
          )
        })}
      </div>

      {/* ===== TAB CONTENT ===== */}
      <div id="wf-tabpanel" role="tabpanel" aria-labelledby={`wf-tab-${activeTab}`} style={{ flex: '1 0 240px', overflowY: 'auto', minHeight: 240 }}>
        {activeTab === 'design' && (
          <>
            {!canManage && <p style={{ margin: '12px 24px', padding: 12, border: '1px solid #cbd5e1', borderRadius: 8, color: '#334155', fontSize: 12 }}>This shared workflow is view-only. Running uses its current shared version. Save an independent copy to {user?.current_team ? 'Team Library' : 'Mine'} to edit; later changes to the original will not update your copy.</p>}
            <DesignCanvas
              workflow={workflow}
              selectedDocCount={selectedDocUuids.length}
              selectedFolderCount={selectedFolderUuids.length}
              runnerStatus={runner.status}
              runnerRunning={runner.running}
              runnerSessionId={runner.sessionId}
              runnerBatchId={runner.batchId}
              batchStatus={runner.batchStatus}
              runElapsed={runElapsed}
              showDownloadPopup={showDownloadPopup}
              setShowDownloadPopup={setShowDownloadPopup}
              restoredSinceRun={restoredSinceRun && !runner.sessionId && !runner.batchId}
              onClickStep={setEditingStepId}
              onEditInput={() => setActiveTab('input')}
              onAddStep={() => { setNewStepName(''); setShowNewStepModal(true) }}
              onMoveStep={handleMoveStep}
              onDropStep={handleDropStep}
              canManage={canManage}
              defaultModel={(workflow.input_config?.default_model as string) || ''}
              onSetDefaultModel={handleSetDefaultModel}
            />
            {/* Quality Pulse card */}
            {qualityStatus && openWorkflowId && (
              <div style={{ padding: "0 var(--workspace-space-24) var(--workspace-space-24)" }}>
                {qualityStatus.status === 'unvalidated' ? (
                  workflow.num_executions > 0 ? (
                    <div style={{
                      padding: 'var(--workspace-space-16)', border: "1px solid var(--workspace-border)",
                      borderRadius: 'var(--workspace-radius-medium)', backgroundColor: '#fafafa',
                      display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)',
                    }}>
                      <ShieldCheck style={{ width: 20, height: 20, color: '#526071', flexShrink: 0 }} />
                      <div style={{ flex: 1 }}>
                        <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>No validation data yet</div>
                        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>
                          Run validation to check workflow output quality
                        </div>
                        {assertedTierNote(qualityStatus.tier_asserted) && (
                          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>
                            {assertedTierNote(qualityStatus.tier_asserted)}
                          </div>
                        )}
                      </div>
                      <button
                        onClick={() => setActiveTab('validate')}
                        style={{
                          padding: "var(--workspace-space-6) var(--workspace-space-16)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                          borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                          color: '#374151', cursor: 'pointer', whiteSpace: 'nowrap',
                        }}
                      >
                        Validate
                      </button>
                    </div>
                  ) : null
                ) : (
                  <div style={{
                    padding: 'var(--workspace-space-16)',
                    border: qualityStatus.config_changed ? '1px solid #fde68a' : '1px solid #e5e7eb',
                    borderRadius: 'var(--workspace-radius-medium)',
                    backgroundColor: qualityStatus.config_changed ? '#fffbeb' : '#fafafa',
                    display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)',
                  }}>
                    <ShieldCheck style={{
                      width: 20, height: 20, flexShrink: 0,
                      color: '#59616b',
                    }} />
                    <div style={{ flex: 1 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
                        <QualityBadge
                          tier={qualityStatus.tier}
                          score={qualityStatus.score}
                          regressionPending={qualityStatus.regression_pending_review}
                          outdated={qualityStatus.stale || qualityStatus.config_changed || !!qualityStatus.model_changed || !!qualityStatus.test_cases_changed}
                          lastValidatedAt={qualityStatus.last_validated_at}
                          testCaseCount={qualityStatus.num_test_cases}
                        />
                        {qualityStatus.last_validated_at && (
                          <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                            {relativeTime(qualityStatus.last_validated_at)}
                          </span>
                        )}
                      </div>
                      {qualityStatus.config_changed && (
                        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#92400e', marginTop: 'var(--workspace-space-4)' }}>
                          Workflow changed since last validation. Re-validate for accurate results.
                        </div>
                      )}
                      {qualityStatus.drift_reasons?.length ? (
                        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#92400e', marginTop: 'var(--workspace-space-4)' }}>
                          The score may not describe current runs: {qualityStatus.drift_reasons.join('; ')}. Re-validate to measure it again.
                        </div>
                      ) : null}
                      {qualityStatus.stale && !qualityStatus.config_changed && (
                        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#92400e', marginTop: 'var(--workspace-space-4)' }}>
                          Last validated over 2 weeks ago. Consider re-validating.
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}
          </>
        )}

        {activeTab === 'input' && <InputTab workflow={workflow} openWorkflowId={openWorkflowId} canManage={canManage} onRefresh={refresh} />}
        {activeTab === 'validate' && (
          hasSteps ? (
            <ValidateTab
              key={openWorkflowId}
              workflowId={openWorkflowId}
              itemTitle={workflow?.name}
              selectedDocUuids={selectedDocUuids}
              bumpActivitySignal={bumpActivitySignal}
              canValidate={canValidate}
              canApply={canManage}
              verified={!!(workflow as Workflow & { verified?: boolean })?.verified}
              onValidated={() => {
                refreshSparkline()
                if (openWorkflowId) getWorkflowQualityStatus(openWorkflowId).then(setQualityStatus).catch(() => {})
              }}
            />
          ) : (
            <NoStepsNotice
              headline="Add a step before validating"
              body="Validation grades what this workflow produces against a checklist drawn from its steps. With no steps there is nothing to run, grade, or improve yet."
              actionLabel={canManage ? 'Go to Design' : undefined}
              onAction={canManage ? () => setActiveTab('design') : undefined}
            />
          )
        )}
        {activeTab === 'advanced' && (
          <AdvancedTab
            workflowId={workflow.id}
            hasSteps={hasSteps}
            onImportDefinition={() => importInputRef.current?.click()}
            onExportDefinition={() => window.open(exportWorkflowUrl(workflow.id), '_blank')}
          />
        )}
        {activeTab === 'versions' && (
          <WorkflowVersionsTab workflowId={workflow.id} onRestored={() => {
            void queryClient.invalidateQueries({ queryKey: ['workflows'] })
            // The Output box showed the replaced version's run. Clear it so
            // it can't pass for a result of the restored steps.
            if (!runner.running) {
              runner.reset()
              setRestoredSinceRun(true)
            }
            return refresh()
          }} />
        )}
        {activeTab === 'history' && openWorkflowId && (
          <RunHistoryTab
            fetchHistory={() => getWorkflowHistory(openWorkflowId)}
            historyKey={openWorkflowId}
            type="workflow"
          />
        )}
      </div>

      {/* Nudge banner for unvalidated workflows after run */}
      {activeTab === 'design' && !nudgeDismissed && qualityStatus?.status === 'unvalidated' && runner.status?.status === 'completed' && (
        <div style={{
          padding: "var(--workspace-space-8) var(--workspace-space-24)", backgroundColor: '#eff6ff', borderTop: '1px solid #dbeafe',
          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', flexShrink: 0,
        }}>
          <ShieldCheck style={{ width: 14, height: 14, color: '#1d4ed8', flexShrink: 0 }} />
          <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#1e40af', flex: 1 }}>
            Check output quality with validation
          </span>
          <button
            onClick={() => setActiveTab('validate')}
            style={{
              fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#1d4ed8', background: 'none',
              border: 'none', cursor: 'pointer', fontFamily: 'inherit', padding: "var(--workspace-space-2) var(--workspace-space-6)",
            }}
          >
            Validate
          </button>
          <button
            type="button"
            aria-label="Dismiss"
            onClick={() => {
              setNudgeDismissed(true)
              if (openWorkflowId) localStorage.setItem(`quality-nudge-dismissed-wf-${openWorkflowId}`, '1')
            }}
            style={{
              background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-2)',
              color: '#526071', display: 'flex',
            }}
          >
            <X style={{ width: 12, height: 12 }} />
          </button>
        </div>
      )}

      {/* Keep the run controls with task setup; validation and history have their own actions. */}
      {(activeTab === 'design' || activeTab === 'input' || runner.running) && <div style={{ flexShrink: 0, padding: 15, backgroundColor: '#fff', boxShadow: '0 0px 23px -8px rgb(211,211,211)' }}>
        {isTextInput ? (
          <div style={{ marginBottom: 'var(--workspace-space-12)' }}>
            <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
              <Type style={{ width: 14, height: 14 }} />
              Text Input
            </div>
            <textarea
              aria-label="Text to process"
              value={textInput}
              onChange={e => setTextInput(e.target.value)}
              placeholder="Paste or type the text to process..."
              rows={4}
              style={{
                width: '100%', fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-8) var(--workspace-space-12)",
                resize: 'vertical', boxSizing: 'border-box',
              }}
            />
            {(selectedDocUuids.length > 0 || selectedFolderUuids.length > 0) && (
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)' }}>
                <FileText style={{ width: 12, height: 12 }} />
                {/* Ticked folders' documents are sent with the text too. */}
                + {selectedFolderUuids.length > 0
                  ? describeSelectionCount(selectedDocUuids.length, selectedFolderUuids.length)
                  : `${selectedDocUuids.length} document${selectedDocUuids.length !== 1 ? 's' : ''} selected`}
              </div>
            )}
          </div>
        ) : (
          (selectedDocUuids.length > 1 || selectedFolderUuids.length > 0) && (
            <label style={{
              display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-12)',
              fontSize: 'var(--workspace-font-control)', color: '#374151', cursor: 'pointer', userSelect: 'none',
            }}>
              <input
                type="checkbox"
                checked={batchMode}
                onChange={e => setBatchMode(e.target.checked)}
                style={{ accentColor: 'var(--highlight-color, #eab308)' }}
              />
              {selectedFolderUuids.length > 0 ? 'Run per document (one run for each document in the selection)' : `Run per document (${selectedDocUuids.length} runs)`}
            </label>
          )
        )}
        {activeProjectUuid && <ProjectContextRunOption projectUuid={activeProjectUuid} checked={useProjectContext} onChange={setUseProjectContext} disabled={runner.running} />}
        {!hasSteps && (
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-12)', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)' }}>
            <Info style={{ width: 12, height: 12 }} />
            Add a step below — there is nothing for this workflow to do yet
          </div>
        )}
        {hasSteps && runInput.hint && (
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-12)', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)' }}>
            <FileText style={{ width: 12, height: 12 }} />
            {runInput.hint}
          </div>
        )}
        {isNoInput && (
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-12)', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)' }}>
            <Play style={{ width: 12, height: 12 }} />
            No input required, runs directly
          </div>
        )}
        {hasSteps && unfinishedStepsMessage && (
          <div role="alert" style={{ fontSize: 'var(--workspace-font-meta)', color: '#92400e', marginBottom: 'var(--workspace-space-12)', display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-4)' }}>
            <AlertTriangle style={{ width: 12, height: 12, flexShrink: 0, marginTop: 'var(--workspace-space-2)' }} />
            <span>{unfinishedStepsMessage}</span>
          </div>
        )}
        {runner.running && (runner.batchId || runner.sessionId) ? (
          // Run in progress (single or batch) — offer an active STOP (red,
          // matches the app's destructive-action convention; same geometry as
          // RUN). For a batch this cancels every per-document run.
          <button
            onClick={runner.stop}
            disabled={runner.cancelling}
            style={{
              width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-16)", fontSize: 'var(--workspace-font-body)', fontWeight: 700,
              fontFamily: 'inherit', borderRadius: 'var(--ui-radius, 8px)', border: 'none',
              backgroundColor: '#b91c1c', color: '#fff',
              cursor: runner.cancelling ? 'wait' : 'pointer',
              opacity: runner.cancelling ? 0.7 : 1,
              textTransform: 'uppercase', letterSpacing: '0.05em',
              display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 'var(--workspace-space-8)',
            }}
          >
            {runner.cancelling ? (
              <>
                <Loader2 aria-hidden="true" style={{ width: 16, height: 16, animation: 'spin 1s linear infinite' }} />
                STOPPING
              </>
            ) : (
              <>
                <Square style={{ width: 14, height: 14, fill: '#fff' }} />
                STOP
              </>
            )}
          </button>
        ) : (
          <button
            onClick={handleRun}
            disabled={runBlocked}
            title={!hasSteps
              ? 'Add at least one step before running this workflow'
              : unfinishedStepsMessage ?? undefined}
            style={{
              width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-16)", fontSize: 'var(--workspace-font-body)', fontWeight: 700,
              fontFamily: 'inherit', borderRadius: 'var(--ui-radius, 8px)', border: 'none',
              backgroundColor: 'var(--highlight-color, #eab308)',
              color: 'var(--highlight-text-color, #000)',
              cursor: runBlocked ? 'not-allowed' : 'pointer',
              opacity: runBlocked && !runner.running ? 0.5 : 1,
              textTransform: 'uppercase', letterSpacing: '0.05em',
              display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 'var(--workspace-space-8)',
            }}
          >
            {runner.running ? (
              <>
                <Loader2 aria-hidden="true" style={{ width: 16, height: 16, animation: 'spin 1s linear infinite' }} />
                {runner.batchId ? 'BATCH RUNNING' : 'WORKFLOW RUNNING'}
              </>
            ) : (
              <>
                <Play style={{ width: 16, height: 16 }} />
                RUN
              </>
            )}
          </button>
        )}
        {/* Shared / verified workflows are view-only (can_manage === false). Beyond
            running them, offer a clear way to keep an editable copy — saved to the
            viewer's own team library via the existing share-token duplicate flow. */}
        {!canManage && (
          <button
            onClick={() => void handleMakeCopy()}
            disabled={duplicating}
            style={{
              width: '100%', marginTop: 'var(--workspace-space-8)', padding: "var(--workspace-space-12) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600,
              fontFamily: 'inherit', borderRadius: 'var(--ui-radius, 8px)',
              border: "1px solid var(--workspace-border)", backgroundColor: '#fff', color: '#374151',
              cursor: duplicating ? 'wait' : 'pointer', opacity: duplicating ? 0.7 : 1,
              display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 'var(--workspace-space-8)',
            }}
          >
            {duplicating ? (
              <>
                <Loader2 aria-hidden="true" style={{ width: 14, height: 14, animation: 'spin 1s linear infinite' }} />
                Saving copy…
              </>
            ) : (
              <>
                <Copy style={{ width: 14, height: 14 }} />
                Save a copy to {user?.current_team ? 'Team Library' : 'Mine'}
              </>
            )}
          </button>
        )}
      </div>}

      </div>

      {/* ===== EDIT STEP OVERLAY ===== */}
      {editingStep && (
        <EditStepOverlay
          step={editingStep}
          onClose={() => { setEditingStepId(null); setShowTaskPicker(false) }}
          onDeleteStep={() => handleDeleteStep(editingStep.id)}
          onAddTask={() => { setTaskPickerCategory('all'); setShowTaskPicker(true) }}
          onEditTask={handleEditTask}
          onDeleteTask={handleDeleteTask}
          onStepNameSave={handleStepNameSave}
          onToggleOutput={handleToggleOutput}
          onStepInputSave={handleStepInputSave}
          showTaskPicker={showTaskPicker}
          taskPickerCategory={taskPickerCategory}
          setTaskPickerCategory={setTaskPickerCategory}
          onSelectTaskType={handleAddTask}
          onCloseTaskPicker={() => setShowTaskPicker(false)}
          canManage={canManage}
          stepsOutput={effectiveStepsOutput}
          sourcing={effectiveSourcing}
          lastRunMeta={effectiveRunMeta}
          workflowId={openWorkflowId}
          workflowInputConfig={workflow?.input_config as Record<string, unknown> | undefined}
          onRefreshWorkflow={refresh}
        />
      )}

      {/* ===== TASK EDIT MODAL ===== */}
      {editingTask && (
        <TaskEditModal
          task={editingTask}
          step={editingStep}
          selectedDocUuids={selectedDocUuids}
          workflow={workflow}
          workflowId={openWorkflowId}
          isNew={isTaskDraft(editingTask)}
          onClose={handleCloseTaskEditor}
          onSave={handleSaveTask}
          onRefreshWorkflow={refresh}
          canManage={canManage}
        />
      )}

      {/* ===== NEW STEP MODAL ===== */}
      {showNewStepModal && (
        <div style={{
          position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, zIndex: 1000,
          backgroundColor: 'rgba(0,0,0,0.4)', display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}>
          <div style={{
            backgroundColor: '#fff', borderRadius: 'var(--ui-radius, 8px)', padding: 'var(--workspace-space-24)',
            width: 340, boxShadow: '0 20px 60px rgba(0,0,0,0.15)',
          }}>
            <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: '#202124', marginBottom: 'var(--workspace-space-16)' }}>New Step</div>
            <input
              aria-label="Step name"
              ref={newStepInputRef}
              value={newStepName}
              onChange={e => setNewStepName(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter') handleAddStep() }}
              placeholder="Step name..."
              style={{
                width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-12)", fontSize: 'var(--workspace-font-body)', fontFamily: 'inherit',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', outline: 'none', boxSizing: 'border-box',
              }}
            />
            <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', marginTop: 'var(--workspace-space-16)', justifyContent: 'flex-end' }}>
              <button
                onClick={() => setShowNewStepModal(false)}
                style={{
                  padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
                  border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                  cursor: 'pointer', color: '#374151',
                }}
              >
                Cancel
              </button>
              <button
                onClick={handleAddStep}
                disabled={!newStepName.trim()}
                style={{
                  padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
                  border: 'none', borderRadius: 'var(--workspace-radius-small)',
                  backgroundColor: 'var(--highlight-color, #eab308)',
                  color: 'var(--highlight-text-color, #000)',
                  cursor: newStepName.trim() ? 'pointer' : 'not-allowed',
                  opacity: newStepName.trim() ? 1 : 0.5,
                }}
              >
                Create
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Keyframe animations */}
      <style>{`
        @keyframes shimmer {
          0% { background-position: -200% 0; }
          100% { background-position: 200% 0; }
        }
        @keyframes spin {
          from { transform: rotate(0deg); }
          to { transform: rotate(360deg); }
        }
        @keyframes pulse-dot {
          0%, 100% { opacity: 0.4; }
          50% { opacity: 1; }
        }
      `}</style>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Simple header for loading/error states
// ---------------------------------------------------------------------------

function PanelHeader({ title, onClose }: { title: string; onClose: () => void }) {
  return (
    <div style={{
      display: 'flex', alignItems: 'center', justifyContent: 'space-between',
      padding: "var(--workspace-space-16) var(--workspace-space-24)", borderBottom: "1px solid var(--workspace-border)", backgroundColor: '#fff', flexShrink: 0,
    }}>
      <div style={{ fontSize: 'var(--workspace-font-section-title)', fontWeight: 600, color: '#202124', letterSpacing: '-0.01em' }}>{title}</div>
      <button
        type="button"
        aria-label="Close"
        onClick={onClose}
        style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', borderRadius: 'var(--workspace-radius-small)', color: '#5f6368', display: 'flex' }}
      >
        <X style={{ width: 20, height: 20 }} />
      </button>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Design canvas — checkerboard + vertical step chain
// ---------------------------------------------------------------------------

function DesignCanvas({
  workflow,
  selectedDocCount,
  selectedFolderCount,
  runnerStatus,
  runnerRunning,
  runnerSessionId,
  runnerBatchId,
  batchStatus,
  runElapsed,
  showDownloadPopup,
  setShowDownloadPopup,
  restoredSinceRun,
  onClickStep,
  onEditInput,
  onAddStep,
  onMoveStep,
  onDropStep,
  canManage,
  defaultModel,
  onSetDefaultModel,
}: {
  restoredSinceRun?: boolean
  workflow: Workflow
  selectedDocCount: number
  selectedFolderCount: number
  runnerStatus: WorkflowStatus | null
  runnerRunning: boolean
  runnerSessionId: string | null
  runnerBatchId: string | null
  batchStatus: BatchStatus | null
  runElapsed: number
  showDownloadPopup: boolean
  setShowDownloadPopup: (v: boolean) => void
  onEditInput: () => void
  onClickStep: (stepId: string) => void
  onAddStep: () => void
  onMoveStep: (stepIndex: number, direction: 'up' | 'down') => void
  onDropStep: (dragId: string, targetId: string, position: 'before' | 'after') => void
  canManage: boolean
  defaultModel: string
  onSetDefaultModel: (model: string) => void
}) {
  const [draggingStepId, setDraggingStepId] = useState<string | null>(null)
  const [dropTarget, setDropTarget] = useState<{ stepId: string; position: 'before' | 'after' } | null>(null)
  const canDrag = canManage && !runnerRunning
  const [models, setModels] = useState<ModelInfo[]>([])

  useEffect(() => {
    getModels().then(setModels).catch(() => {})
  }, [])

  return (
    <div className="workflow-canvas">
      <section aria-label="Workflow run overview" className="workflow-overview">
        <strong>{workflow.steps.length} {workflow.steps.length === 1 ? 'step' : 'steps'}</strong>
        <details><summary>Outputs & review</summary>
          <p>Deliverable steps: {(workflow.steps.some(step => step.is_output) ? workflow.steps.filter(step => step.is_output) : workflow.steps.filter(step => step.tasks.length > 0).slice(-1)).map(step => step.name).join(', ') || 'None configured'}.</p>
          <p>{workflow.steps.some(step => step.tasks.some(task => task.name === 'Approval')) ? `Pauses for human review in: ${workflow.steps.filter(step => step.tasks.some(task => task.name === 'Approval')).map(step => step.name).join(', ')}.` : 'No human-review step is configured.'}</p>
        </details>
        <details><summary>How steps and tasks work</summary><p>Steps run in order. Tasks in a step run together on the same input. Open a step to choose its sources, tasks and deliverables.</p></details>
      </section>
      <div className="workflow-input-summary">
        <FileText size={16} aria-hidden="true" />
        <strong>{workflow.input_config?.trigger_type === 'no_input' ? 'Run directly' : workflow.input_config?.trigger_type === 'text_input' ? 'Text input' : 'Documents'}</strong>
        <span>{workflow.input_config?.trigger_type === 'no_input' ? 'No input needed' : workflow.input_config?.trigger_type === 'text_input' ? 'Provided when you run' : `${describeSelectionCount(selectedDocCount, selectedFolderCount)} · ${workflow.input_config?.fixed_documents?.length || 0} fixed`}</span>
        <button type="button" onClick={onEditInput}>Configure</button>
      </div>
      <details className="workflow-model">
        <summary>Model: {defaultModel || 'Automatic'} · change</summary>
        <label htmlFor="workflow-default-model" style={{
          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)',
          fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)',
        }}>
          <Cpu style={{ width: 15, height: 15, color: 'var(--highlight-color, #eab308)' }} />
          Model
          <span style={{ fontWeight: 400, color: '#526071' }}>— all steps</span>
        </label>
        <select
          id="workflow-default-model"
          aria-label="Workflow model for all steps"
          value={defaultModel}
          disabled={!canManage}
          onChange={e => onSetDefaultModel(e.target.value)}
          style={{
            width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', borderRadius: 'var(--workspace-radius-small)',
            border: "1px solid var(--workspace-border)", background: '#fff', color: '#374151',
            cursor: canManage ? 'pointer' : 'not-allowed',
          }}
        >
          <option value="">Automatic (system default)</option>
          {models.map(m => {
            const hints = [m.speed, m.tier ? `${m.tier} tier` : ''].filter(Boolean).join(', ')
            const label = (m.tag || m.name) + (m.external ? ' (External)' : '') + (hints ? ` - ${hints}` : '')
            return <option key={m.name} value={m.name}>{label}</option>
          })}
        </select>
        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)' }}>
          Runs every step on this model. A step with its own model override keeps it.
        </div>
      </details>

      {/* Step cards — filter out empty "Document" trigger steps (auto-prepended at execution time) */}
      {(() => {
        const visibleSteps = workflow.steps
          .map((step, originalIdx) => ({ step, originalIdx }))
          .filter(({ step }) => !(step.name === 'Document' && step.tasks.length === 0))
        const hasExplicitOutput = visibleSteps.some(({ step }) => step.is_output)
        const lastDisplayIdx = visibleSteps.length - 1
        // Insertion point relative to the hovered card's midpoint (used by
        // both dragover highlight and drop).
        const dropPositionFor = (e: React.DragEvent<HTMLDivElement>): 'before' | 'after' => {
          const rect = e.currentTarget.getBoundingClientRect()
          return e.clientY < rect.top + rect.height / 2 ? 'before' : 'after'
        }
        return visibleSteps.map(({ step, originalIdx }, displayIdx) => (
          <div
            key={step.id}
            onDragOver={(e) => {
              if (!draggingStepId || draggingStepId === step.id) return
              e.preventDefault()
              e.dataTransfer.dropEffect = 'move'
              const position = dropPositionFor(e)
              setDropTarget(prev =>
                prev?.stepId === step.id && prev.position === position ? prev : { stepId: step.id, position })
            }}
            onDragLeave={(e) => {
              // Ignore transitions between this wrapper's own children
              if (e.currentTarget.contains(e.relatedTarget as Node)) return
              setDropTarget(prev => (prev?.stepId === step.id ? null : prev))
            }}
            onDrop={(e) => {
              if (!draggingStepId || draggingStepId === step.id) return
              e.preventDefault()
              onDropStep(draggingStepId, step.id, dropPositionFor(e))
              setDraggingStepId(null)
              setDropTarget(null)
            }}
          >
            <ConnectionLine />
            <StepCard
              step={step}
              index={displayIdx}
              totalSteps={visibleSteps.length}
              isImplicitOutput={!hasExplicitOutput && displayIdx === lastDisplayIdx}
              isActive={runnerRunning && runnerStatus?.current_step_name === step.name}
              onClick={() => onClickStep(step.id)}
              onMoveUp={() => onMoveStep(originalIdx, 'up')}
              onMoveDown={() => onMoveStep(originalIdx, 'down')}
              draggable={canDrag}
              isDragging={draggingStepId === step.id}
              dropIndicator={dropTarget?.stepId === step.id ? dropTarget.position : null}
              onDragStart={() => setDraggingStepId(step.id)}
              onDragEnd={() => { setDraggingStepId(null); setDropTarget(null) }}
            />
          </div>
        ))
      })()}

      {/* +ADD STEP */}
      {canManage && !runnerRunning && (
        <>
          <ConnectionLine />
          <div style={{ display: 'flex', justifyContent: 'center' }}>
            <button
              onClick={onAddStep}
              style={{
                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', padding: "var(--workspace-space-12) var(--workspace-space-24)",
                backgroundColor: 'var(--highlight-color, #eab308)',
                color: 'var(--highlight-text-color, #000)',
                border: 'none', borderRadius: 'var(--ui-radius, 8px)',
                fontSize: 'var(--workspace-font-control)', fontWeight: 700, cursor: 'pointer',
              }}
            >
              <Plus style={{ width: 16, height: 16 }} />
              ADD STEP
            </button>
          </div>
        </>
      )}

      {/* Workflow output (during/after run) */}
      {(runnerRunning || runnerStatus) && !batchStatus && (
        <div data-workflow-results role="region" aria-label="Workflow run results" tabIndex={-1}>
          <ConnectionLine />
          <WorkflowOutputCard
            status={runnerStatus}
            sessionId={runnerSessionId}
            workflowName={workflow?.name}
            currentVersion={workflow?.version}
            running={runnerRunning}
            runElapsed={runElapsed}
            showDownloadPopup={showDownloadPopup}
            setShowDownloadPopup={setShowDownloadPopup}
          />
        </div>
      )}

      {restoredSinceRun && !runnerRunning && !runnerStatus && !batchStatus && (
        <div role="status" aria-label="Workflow run results">
          <ConnectionLine />
          <div style={{
            backgroundColor: '#fff', borderRadius: 'var(--ui-radius, 8px)', border: '2px dashed #d1d5db',
            padding: 'var(--workspace-space-20)', fontSize: 'var(--workspace-font-control)', color: '#4b5563',
          }}>
            <div style={{ fontWeight: 600, fontSize: 'var(--workspace-font-body)', color: '#202124', marginBottom: 'var(--workspace-space-4)' }}>Output</div>
            Run the workflow to see results for {workflow.version ? `version ${workflow.version}` : 'this version'}. The earlier result came from the version you replaced; it's still in History.
          </div>
        </div>
      )}

      {/* Batch output (during/after batch run) */}
      {batchStatus && (
        <>
          <ConnectionLine />
          <BatchOutputCard
            batchId={runnerBatchId}
            batchStatus={batchStatus}
            running={runnerRunning}
            runElapsed={runElapsed}
          />
        </>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Connection line + semicircle connector
// ---------------------------------------------------------------------------

function ConnectionLine() {
  return (
    <div style={{ display: 'flex', justifyContent: 'center' }}>
      <div style={{ width: 2, height: 12, backgroundColor: '#bcbcbc' }} />
    </div>
  )
}

// ---------------------------------------------------------------------------
// Step card
// ---------------------------------------------------------------------------

function StepCard({ step, index, totalSteps, isImplicitOutput, isActive, onClick, onMoveUp, onMoveDown, draggable, isDragging, dropIndicator, onDragStart, onDragEnd }: {
  step: WorkflowStep
  index: number
  totalSteps: number
  isImplicitOutput: boolean
  isActive: boolean
  onClick: () => void
  onMoveUp: () => void
  onMoveDown: () => void
  draggable: boolean
  isDragging: boolean
  dropIndicator: 'before' | 'after' | null
  onDragStart: () => void
  onDragEnd: () => void
}) {
  const isExplicitOutput = step.is_output
  const isDeliverable = isExplicitOutput || isImplicitOutput
  const cardRef = useRef<HTMLDivElement>(null)
  return (
    <div
      ref={cardRef}
      className="workflow-step-card"
      style={{
        position: 'relative',
        backgroundColor: '#fff',
        boxShadow: '0 1px 3px rgba(0,0,0,0.03)',
        borderRadius: 'var(--ui-radius, 8px)',
        padding: 15, cursor: 'pointer',
        border: isActive
          ? '2px solid var(--highlight-color, #eab308)'
          : isImplicitOutput
            ? '1px solid #c4b8df'
            : '1px solid #d7dde5',
        transition: 'border-color 0.2s',
        marginTop: 0, marginBottom: 0,
        opacity: isDragging ? 0.4 : 1,
      }}
    >
      <button type="button" className="card-open-action" aria-label={`Open step: ${step.name}`} onClick={onClick} />
      {dropIndicator && (
        <div style={{
          position: 'absolute', left: 8, right: 8,
          [dropIndicator === 'before' ? 'top' : 'bottom']: -8,
          height: 4, borderRadius: 2,
          backgroundColor: 'var(--highlight-color, #eab308)',
          pointerEvents: 'none',
        }} />
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)' }}>
        {draggable && (
          <div
            draggable
            aria-hidden="true"
            title="Drag to reorder"
            onClick={e => e.stopPropagation()}
            onDragStart={(e) => {
              e.stopPropagation()
              e.dataTransfer.effectAllowed = 'move'
              // Custom type: document drop zones in this file read text/plain
              // as a doc uuid, so a step drag must not populate it.
              e.dataTransfer.setData('application/x-vandalizer-step', step.id)
              if (cardRef.current) {
                const rect = cardRef.current.getBoundingClientRect()
                e.dataTransfer.setDragImage(cardRef.current, e.clientX - rect.left, e.clientY - rect.top)
              }
              onDragStart()
            }}
            onDragEnd={onDragEnd}
            style={{
              position: 'relative', zIndex: 2, display: 'flex', alignItems: 'center', cursor: 'grab',
              color: '#526071',
              flexShrink: 0, marginLeft: -6, marginRight: -6,
            }}
          >
            <GripVertical style={{ width: 16, height: 16 }} />
          </div>
        )}
        <div style={{
          width: 36, height: 36, borderRadius: 'var(--workspace-radius-small)',
          backgroundColor: isDeliverable ? '#f0ebf8' : '#f3f4f6',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          flexShrink: 0,
        }}>
          {isDeliverable ? (
            <Flag style={{ width: 18, height: 18, color: '#624397' }} />
          ) : (
            <span style={{ fontSize: 'var(--workspace-font-section-title)', fontWeight: 700, color: '#374151' }}>{index + 1}</span>
          )}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontWeight: 600, fontSize: 'var(--workspace-font-body)', color: '#202124' }}>
            {step.name}
            {isDeliverable && (
              <span style={{
                marginLeft: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-meta)', fontWeight: 700, letterSpacing: '0.05em',
                padding: "var(--workspace-space-2) var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)',
                color: '#624397',
                backgroundColor: '#f0ebf8',
              }}>
                {isExplicitOutput ? 'DELIVERABLE' : 'DELIVERABLE (DEFAULT)'}
              </span>
            )}
            {isActive && (
              <Loader2 aria-hidden="true" style={{
                width: 14, height: 14, marginLeft: 'var(--workspace-space-8)',
                animation: 'spin 1s linear infinite',
                display: 'inline', verticalAlign: 'middle',
                color: isExplicitOutput ? '#fff' : 'var(--highlight-color, #eab308)',
              }} />
            )}
          </div>
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>
            {step.tasks.length ? `${step.tasks.slice(0, 3).map(workflowTaskTitle).join(' · ')}${step.tasks.length > 3 ? ` · +${step.tasks.length - 3} more` : ''}` : 'Choose a task to get started'}
          </div>
        </div>
        {/* Move up/down buttons */}
        <div style={{ position: 'relative', zIndex: 2, display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-2)', flexShrink: 0 }}>
          <button
            type="button"
            aria-label="Move step up"
            onClick={onMoveUp}
            disabled={index === 0}
            style={{
              background: 'none', border: 'none', cursor: index === 0 ? 'default' : 'pointer',
              padding: 5, display: 'flex', minWidth: 26, minHeight: 26,
              color: '#526071',
              opacity: index === 0 ? 0.3 : 1,
            }}
          >
            <ArrowUp style={{ width: 14, height: 14 }} />
          </button>
          <button
            type="button"
            aria-label="Move step down"
            onClick={onMoveDown}
            disabled={index === totalSteps - 1}
            style={{
              background: 'none', border: 'none', cursor: index === totalSteps - 1 ? 'default' : 'pointer',
              padding: 5, display: 'flex', minWidth: 26, minHeight: 26,
              color: '#526071',
              opacity: index === totalSteps - 1 ? 0.3 : 1,
            }}
          >
            <ArrowDown style={{ width: 14, height: 14 }} />
          </button>
        </div>
        <SlidersHorizontal className="workflow-step-settings-icon" style={{
          width: 16, height: 16,
          color: '#526071',
          flexShrink: 0,
        }} />
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Read-only "last run output" for a single step
// ---------------------------------------------------------------------------

// Mirror of backend sanitize_step_name (workflow_engine.py) — steps_output keys
// are sanitized step names.
function sanitizeStepName(name: string): string {
  const s = name
    .replace(/[.$]/g, '_')
    .trim()
    .replace(/^_+|_+$/g, '')
    .replace(/\s+/g, '_')
    .replace(/_+/g, '_')
  return s || 'step'
}

function StepLastRunOutput({ step, stepsOutput, sourcing, lastRunMeta }: {
  step: WorkflowStep
  stepsOutput?: Record<string, unknown> | null
  sourcing?: WorkflowSourcing | null
  lastRunMeta?: { finishedAt: string | null; status: string } | null
}) {
  const { user } = useAuth()
  const isAdmin = user?.is_admin === true
  const [expanded, setExpanded] = useState(true)

  // Find this step's entry: match on the original step_name stored in the
  // payload, falling back to the sanitized key used in steps_output. The key
  // names the step's sourcing target.
  let entry: Record<string, unknown> | null = null
  let entryKey: string | null = null
  if (stepsOutput) {
    for (const [key, val] of Object.entries(stepsOutput)) {
      if (val && typeof val === 'object' && (val as Record<string, unknown>).step_name === step.name) {
        entry = val as Record<string, unknown>
        entryKey = key
        break
      }
    }
    if (!entry) {
      const byKey = stepsOutput[sanitizeStepName(step.name)]
      if (byKey && typeof byKey === 'object') {
        entry = byKey as Record<string, unknown>
        entryKey = sanitizeStepName(step.name)
      }
    }
  }
  const src = useSourcing(sourcing, `step:${entryKey ?? ''}`)

  // The combined/aggregated value across this step's parallel tasks
  // (mirror backend _step_output_value: formatted_output || output).
  const value = entry ? (entry.formatted_output ?? entry.output) : undefined
  // The stored warning names only remedies any user can act on; admins also
  // see the System Config remedy for an output-cap cut-off.
  const warning = entry && typeof entry.warning === 'string' ? withAdminRemedy(entry.warning as string, isAdmin) : null
  const fillReport = entry && Array.isArray(entry.fill_report) ? (entry.fill_report as FillReportField[]) : null
  const traced = entry ? tracedValueRows(entry.output, entry.field_sources) : []
  const hasValue = value !== undefined && value !== null && value !== ''
  const taskCount = step.tasks.length

  return (
    <div style={{ marginTop: 'var(--workspace-space-24)' }}>
      <div
        role="button"
        tabIndex={0}
        aria-expanded={expanded}
        aria-controls="last-run-output-panel"
        onClick={() => setExpanded(e => !e)}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setExpanded(x => !x) } }}
        style={{
          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', cursor: 'pointer',
          fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071',
          textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-12)',
        }}
      >
        {expanded ? <ChevronDown style={{ width: 14, height: 14 }} /> : <ChevronRight style={{ width: 14, height: 14 }} />}
        Last run output
      </div>

      {expanded && (
        <div id="last-run-output-panel" style={{
          border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa',
        }}>
          {/* Caption */}
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: hasValue || warning ? 12 : 0 }}>
            Combined output{taskCount > 0 ? ` · ${taskCount} task${taskCount !== 1 ? 's' : ''}` : ''}
            {lastRunMeta?.finishedAt && <> · from last run {relativeTime(lastRunMeta.finishedAt)}</>}
          </div>

          {warning && (
            <div style={{
              fontSize: 'var(--workspace-font-meta)', color: '#92400e', backgroundColor: '#fffbeb',
              border: '1px solid #fde68a', borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-8) var(--workspace-space-12)", marginBottom: 'var(--workspace-space-12)',
            }}>
              {warning}
            </div>
          )}

          {hasValue && !isFileDownloadPayload(value) && src.summary}
          {hasValue ? (
            isFileDownloadPayload(value) ? (
              <FileOutputChip payload={value} />
            ) : typeof value === 'string' ? (
              <CitedMarkdown
                markdown={value}
                sources={entry && Array.isArray(entry.retrieved_sources) ? (entry.retrieved_sources as WorkflowCitation[]) : []}
                style={{ fontSize: 'var(--workspace-font-control)', color: '#202124', lineHeight: 1.6, wordBreak: 'break-word' }}
                sourcing={src.text}
              />
            ) : src.target?.format === 'json' ? (
              <SourcedJson
                value={value}
                rows={src.target.statements}
                sources={src.sources}
                showUntraced={src.showUntraced}
                onOpen={src.open}
                leafSpan={structuredLeafSpan}
                style={LAST_RUN_JSON_STYLE}
              />
            ) : (
              <pre style={LAST_RUN_JSON_STYLE}>
                {JSON.stringify(value, null, 2)}
              </pre>
            )
          ) : (
            <div style={{ fontSize: 'var(--workspace-font-control)', color: '#526071' }}>
              {stepsOutput
                ? 'This step produced no output on the last run.'
                : "This step hasn't produced output yet. Run the workflow to see its last output here."}
            </div>
          )}
          {fillReport && fillReport.length > 0 && <FillReportTable fields={fillReport} />}
          <TracedValuesTable rows={traced} />
          {src.popover}
        </div>
      )}
    </div>
  )
}

const LAST_RUN_JSON_STYLE: CSSProperties = {
  margin: 0, fontSize: 'var(--workspace-font-meta)', fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
  color: '#202124', whiteSpace: 'pre-wrap', wordBreak: 'break-word',
  maxHeight: 320, overflowY: 'auto',
}

// ---------------------------------------------------------------------------
// Edit step overlay (with inline step name editing)
// ---------------------------------------------------------------------------

type StepTab = 'basic' | 'input' | 'output'

const STEP_TABS: { key: StepTab; label: string }[] = [
  { key: 'basic', label: 'Tasks' },
  { key: 'input', label: 'Input' },
  { key: 'output', label: 'Output' },
]

function EditStepOverlay({
  step, onClose, onDeleteStep, onAddTask, onEditTask, onDeleteTask,
  onStepNameSave, onToggleOutput, onStepInputSave,
  showTaskPicker, taskPickerCategory, setTaskPickerCategory,
  onSelectTaskType, onCloseTaskPicker,
  canManage, stepsOutput, sourcing, lastRunMeta,
  workflowId, workflowInputConfig, onRefreshWorkflow,
}: {
  step: WorkflowStep
  onClose: () => void
  onDeleteStep: () => void
  onAddTask: () => void
  onEditTask: (task: WorkflowTask) => void
  onDeleteTask: (taskId: string) => void
  onStepNameSave: (stepId: string, newName: string) => void
  onToggleOutput: (stepId: string, isOutput: boolean) => void
  onStepInputSave: (step: WorkflowStep, value: StepInputValue, divergentTasks: WorkflowTask[]) => void
  showTaskPicker: boolean
  taskPickerCategory: TaskCategory
  setTaskPickerCategory: (cat: TaskCategory) => void
  onSelectTaskType: (type: TaskTypeDef) => void
  onCloseTaskPicker: () => void
  canManage: boolean
  stepsOutput?: Record<string, unknown> | null
  sourcing?: WorkflowSourcing | null
  lastRunMeta?: { finishedAt: string | null; status: string } | null
  workflowId: string | null
  workflowInputConfig: Record<string, unknown> | undefined
  onRefreshWorkflow: () => void
}) {
  const [editingName, setEditingName] = useState(false)
  const [nameValue, setNameValue] = useState(step.name)
  const [stepTab, setStepTab] = useState<StepTab>('basic')
  const nameInputRef = useRef<HTMLInputElement>(null)

  // Input is a step-level setting. Steps authored before it moved here have
  // nothing stored, so seed from the tasks — see deriveStepInput.
  const derived = deriveStepInput(step)
  const [inputValue, setInputValue] = useState<StepInputValue>(derived.value)
  const overriddenTasks = step.tasks.filter(taskOverridesStepInput)

  const handleInputChange = (next: StepInputValue) => {
    setInputValue(next)
    onStepInputSave(step, next, derived.fromStep ? [] : derived.divergentTasks)
  }

  useEffect(() => {
    if (editingName && nameInputRef.current) {
      nameInputRef.current.focus()
      nameInputRef.current.select()
    }
  }, [editingName])

  const handleNameSave = () => {
    if (nameValue.trim() && nameValue.trim() !== step.name) {
      onStepNameSave(step.id, nameValue.trim())
    }
    setEditingName(false)
  }

  const sectionHeading: CSSProperties = {
    fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071',
    textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-12)',
  }

  return (
    <PanelEditorSurface label={`Edit step: ${step.name}`} onClose={onClose} layer={1000}>
      <p style={{ margin: 0, padding: '12px 24px 0', color: '#59616b', fontSize: 12 }}>Workflow design → Step settings</p>
      {/* Header */}
      <div style={{ padding: "var(--workspace-space-16) var(--workspace-space-24) 0", borderBottom: "1px solid var(--workspace-border)", flexShrink: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          {editingName ? (
            <input
              aria-label="Step name"
              ref={nameInputRef}
              value={nameValue}
              onChange={e => setNameValue(e.target.value)}
              onBlur={handleNameSave}
              onKeyDown={e => {
                if (e.key === 'Enter') handleNameSave()
                if (e.key === 'Escape') { setNameValue(step.name); setEditingName(false) }
              }}
              style={{
                fontSize: 'var(--workspace-font-section-title)', fontWeight: 600, color: '#202124', border: "1px solid var(--workspace-border)",
                borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-2) var(--workspace-space-8)", fontFamily: 'inherit', outline: 'none',
                flex: 1, marginRight: 'var(--workspace-space-8)',
              }}
            />
          ) : (
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', flex: 1 }}>
              <span style={{ fontSize: 'var(--workspace-font-section-title)', fontWeight: 600, color: '#202124' }}>{step.name}</span>
              {canManage && (
                <button
                  type="button"
                  aria-label="Rename step"
                  title="Rename step"
                  onClick={() => { setNameValue(step.name); setEditingName(true) }}
                  style={{ background: 'none', border: 'none', padding: 0, cursor: 'pointer', display: 'flex', flexShrink: 0 }}
                >
                  <Pencil style={{ width: 14, height: 14, color: '#526071' }} />
                </button>
              )}
            </div>
          )}
          <button type="button" aria-label="Close" onClick={onClose} style={{
            background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#5f6368', display: 'flex',
          }}>
            <X style={{ width: 20, height: 20 }} />
          </button>
        </div>
        <div style={{ fontSize: 'var(--workspace-font-control)', color: '#5f6368', marginTop: 'var(--workspace-space-4)' }}>Build this step of the workflow</div>

        {/* Step tab bar */}
        <div role="tablist" aria-label="Step settings" style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-4)', marginTop: 'var(--workspace-space-12)' }}>
          {STEP_TABS.map(t => (
            <button
              key={t.key}
              type="button"
              role="tab"
              id={`step-tab-${t.key}`}
              aria-controls="step-tabpanel"
              aria-selected={stepTab === t.key}
              tabIndex={stepTab === t.key ? 0 : -1}
              onClick={() => setStepTab(t.key)}
              style={{
                padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-meta)', fontWeight: stepTab === t.key ? 700 : 500,
                fontFamily: 'inherit', background: 'none', border: 'none', cursor: 'pointer',
                borderBottom: stepTab === t.key
                  ? '2px solid var(--highlight-color, #eab308)'
                  : '2px solid transparent',
                color: stepTab === t.key ? 'var(--highlight-on-light, #806600)' : '#6b7280',
              }}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {/* Scrollable content */}
      <div
        id="step-tabpanel"
        role="tabpanel"
        aria-labelledby={`step-tab-${stepTab}`}
        style={{ flex: '1 0 240px', minHeight: 240, overflowY: 'auto', padding: 'var(--workspace-space-24)' }}
      >
        {stepTab === 'basic' && (
          <>
            <div style={sectionHeading}>Tasks</div>
            <div style={{
              fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-12)', lineHeight: 1.5,
            }}>
              What this step does. Every task here gets the same input — set once on the
              Input tab — and they run at the same time, so a task only configures its own
              work.
            </div>

            {/* Tasks run in parallel on the step input. */}
            <div style={{
              backgroundColor: '#f7f8fa',
              border: '1px solid var(--workspace-border)',
              borderRadius: 'var(--ui-radius, 8px)',
              padding: 'var(--workspace-space-12)',
            }}>
              {step.tasks.map(task => {
                const color = getTaskColor(task.name)
                const Icon = getTaskIcon(task.name)
                return (
                  <div
                    key={task.id}
                    style={{
                      position: 'relative', backgroundColor: '#fff', borderRadius: 'var(--ui-radius, 8px)',
                      padding: 'var(--workspace-space-12)', marginBottom: 'var(--workspace-space-8)',
                      border: '1px solid var(--workspace-border)',
                      display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)',
                      cursor: 'pointer',
                    }}
                  >
                    <button type="button" className="card-open-action" aria-label={`Edit task: ${workflowTaskTitle(task)}`} onClick={() => onEditTask(task)} />
                    <div style={{
                      width: 32, height: 32, borderRadius: 'var(--workspace-radius-small)',
                      backgroundColor: color + '18',
                      display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0,
                    }}>
                      <Icon style={{ width: 16, height: 16, color }} />
                    </div>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#202124', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
                        <span>{workflowTaskTitle(task)}</span>
                        {promptTaskIsEmpty(task.name, task.data) && (
                          <span
                            title="This step has no prompt — open it and add instructions"
                            style={{
                              display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                              fontSize: 'var(--workspace-font-meta)', fontWeight: 700, letterSpacing: '0.03em',
                              padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)',
                              color: '#92400e', backgroundColor: '#fef3c7',
                            }}
                          >
                            <AlertTriangle style={{ width: 10, height: 10 }} />
                            NO PROMPT
                          </span>
                        )}
                        {taskOverridesStepInput(task) && (
                          <span
                            title="This task uses its own input instead of the step's"
                            style={{
                              display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                              fontSize: 'var(--workspace-font-meta)', fontWeight: 700, letterSpacing: '0.03em',
                              padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)',
                              color: '#3730a3', backgroundColor: '#e0e7ff',
                            }}
                          >
                            OWN INPUT
                          </span>
                        )}
                      </div>
                      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 1 }}>
                        {describeTaskType(task.name)}
                      </div>
                    </div>
                    {canManage && (
                      <button type="button" aria-label="Delete task" onClick={(e) => { e.stopPropagation(); onDeleteTask(task.id) }} style={{
                        position: 'relative', zIndex: 2, background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#526071', display: 'flex',
                      }}>
                        <Trash2 style={{ width: 14, height: 14 }} />
                      </button>
                    )}
                    <KnowledgeBaseBadge count={taskKnowledgeBaseCount(task.name, task.data)} />
                  </div>
                )
              })}

              {/* Add task button — hidden when the workflow is read-only */}
              {canManage && (
                <button type="button"
                  onClick={onAddTask}
                  style={{
                    width: '100%', border: 'none', fontFamily: 'inherit', backgroundColor: 'var(--color-panel-dark)', color: '#fff',
                    borderRadius: 'var(--ui-radius, 8px)',
                    padding: 'var(--workspace-space-16)', cursor: 'pointer',
                    display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)',
                    marginTop: step.tasks.length > 0 ? 8 : 0,
                  }}
                >
                  <Plus style={{ width: 18, height: 18 }} />
                  <span style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600 }}>
                    {step.tasks.length > 0 ? 'ADD A TASK' : 'ADD YOUR FIRST TASK'}
                  </span>
                </button>
              )}
            </div>
          </>
        )}

        {stepTab === 'input' && (
          <>
            <div style={sectionHeading}>Input</div>
            <div style={{
              display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-8)',
              padding: "var(--workspace-space-12) var(--workspace-space-12)", marginBottom: 'var(--workspace-space-16)',
              backgroundColor: '#f3f4f6', borderRadius: 'var(--workspace-radius-small)',
              border: "1px solid var(--workspace-border)",
            }}>
              <Info style={{ width: 14, height: 14, color: '#526071', flexShrink: 0, marginTop: 1 }} />
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#374151', lineHeight: 1.5 }}>
                <strong>Set once for the whole step.</strong> {step.tasks.length === 1
                  ? 'This step\u2019s task receives what you pick here.'
                  : `All ${step.tasks.length} tasks in this step receive the same copy of what you pick here.`}
                {' '}<strong>The step runs once per workflow run</strong> — selected inputs are
                combined into a single call, so if an upstream step produced 5 results this
                step receives one combined payload, not five separate executions. Lists are
                stringified before reaching prompts.
              </div>
            </div>

            {!derived.fromStep && derived.divergentTasks.length > 0 && (
              <div style={{
                display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-8)',
                padding: "var(--workspace-space-12) var(--workspace-space-12)", marginBottom: 'var(--workspace-space-16)',
                backgroundColor: '#fffbeb', borderRadius: 'var(--workspace-radius-small)', border: '1px solid #fde68a',
              }}>
                <AlertTriangle style={{ width: 14, height: 14, color: '#b45309', flexShrink: 0, marginTop: 1 }} />
                <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#92400e', lineHeight: 1.5 }}>
                  This step was built when input was set per task, and its tasks disagree.
                  Shown below is what <strong>{step.tasks.find(t => !derived.divergentTasks.includes(t))?.data?.name as string || step.tasks[0]?.name}</strong> uses.
                  Changing it here keeps {derived.divergentTasks.length === 1 ? 'the other task' : `the other ${derived.divergentTasks.length} tasks`} on
                  their own input, marked as an override — open{' '}
                  {derived.divergentTasks.map(t => (t.data?.name as string) || t.name).join(', ')} to change or clear that.
                </div>
              </div>
            )}

            {overriddenTasks.length > 0 && (
              <div style={{
                padding: "var(--workspace-space-12) var(--workspace-space-12)", marginBottom: 'var(--workspace-space-16)',
                backgroundColor: '#eef2ff', borderRadius: 'var(--workspace-radius-small)', border: '1px solid #c7d2fe',
                fontSize: 'var(--workspace-font-meta)', color: '#3730a3', lineHeight: 1.5,
              }}>
                {overriddenTasks.length === 1 ? 'One task overrides' : `${overriddenTasks.length} tasks override`} this
                step's input and will ignore what you set here:{' '}
                {overriddenTasks.map(t => (t.data?.name as string) || t.name).join(', ')}.
              </div>
            )}

            <StepInputSources
              value={inputValue}
              onChange={handleInputChange}
              workflowId={workflowId}
              workflowInputConfig={workflowInputConfig}
              onRefreshWorkflow={onRefreshWorkflow}
              disabled={!canManage}
            />
          </>
        )}

        {stepTab === 'output' && (
          <>
            <div style={sectionHeading}>Output</div>
            <StepOutputExplainer step={step} />

            {/* Deliverable toggle — multiple steps can be marked; their outputs are bundled at download */}
            <label style={{
              display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', margin: "var(--workspace-space-16) 0",
              cursor: 'pointer', padding: "var(--workspace-space-12) var(--workspace-space-16)",
              border: step.is_output ? '2px solid #7c3aed' : '1px solid #e5e7eb',
              borderRadius: 'var(--workspace-radius-medium)', backgroundColor: step.is_output ? '#f5f3ff' : '#fff',
            }}>
              <input
                aria-label="Mark step as workflow output"
                type="checkbox"
                checked={step.is_output}
                disabled={!canManage}
                onChange={e => onToggleOutput(step.id, e.target.checked)}
                style={{ accentColor: '#7c3aed' }}
              />
              <div>
                <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: step.is_output ? '#7c3aed' : '#374151' }}>
                  Include in deliverables
                </div>
                <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 1 }}>
                  When set, this step's output is included in the download. Mark multiple steps to bundle them as a ZIP.
                  If no step is marked, the last step is used by default.
                </div>
              </div>
            </label>

            {/* Read-only output this step produced on the most recent run */}
            <StepLastRunOutput step={step} stepsOutput={stepsOutput} sourcing={sourcing} lastRunMeta={lastRunMeta} />
          </>
        )}
      </div>

      {/* Bottom toolbar */}
      <div style={{
        flexShrink: 0, padding: 15, backgroundColor: '#fff',
        boxShadow: '0 0px 23px -8px rgb(211,211,211)',
        display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-8)', justifyContent: 'space-between',
      }}>
        {canManage ? (
          <button
            onClick={onDeleteStep}
            style={{
              padding: "var(--workspace-space-12) var(--workspace-space-20)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
              border: '1px solid #fca5a5', borderRadius: 'var(--ui-radius, 8px)',
              backgroundColor: '#fff', color: '#b91c1c', cursor: 'pointer',
            }}
          >
            Delete Step
          </button>
        ) : <div />}
        <button
          onClick={onClose}
          style={{
            padding: "var(--workspace-space-12) var(--workspace-space-24)", fontSize: 'var(--workspace-font-control)', fontWeight: 700, fontFamily: 'inherit',
            border: 'none', borderRadius: 'var(--ui-radius, 8px)',
            backgroundColor: 'var(--highlight-color, #eab308)',
            color: 'var(--highlight-text-color, #000)',
            cursor: 'pointer', textTransform: 'uppercase',
          }}
        >
          DONE
        </button>
      </div>

      {/* Task type picker overlay (nested) */}
      {showTaskPicker && (
        <TaskTypePicker
          category={taskPickerCategory}
          setCategory={setTaskPickerCategory}
          onSelect={onSelectTaskType}
          onClose={onCloseTaskPicker}
        />
      )}
    </PanelEditorSurface>
  )
}


/**
 * How this step's tasks turn into the one value the next step receives.
 *
 * The combination is not configurable — it is what MultiTaskNode does — so this
 * describes the actual mechanics against the step's real task list rather than
 * offering settings that do not exist.
 */
function StepOutputExplainer({ step }: { step: WorkflowStep }) {
  const count = step.tasks.length

  if (count === 0) {
    return (
      <div style={{
        padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa', border: "1px solid var(--workspace-border)",
        borderRadius: 'var(--workspace-radius-medium)', fontSize: 'var(--workspace-font-control)', color: '#526071',
      }}>
        This step has no tasks yet, so it produces no output. Add one on the Tasks tab.
      </div>
    )
  }

  return (
    <div style={{
      border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa',
    }}>
      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#374151', lineHeight: 1.6, marginBottom: count > 1 ? 12 : 0 }}>
        {count === 1 ? (
          <>This step runs one task and passes its output straight to the next step.</>
        ) : (
          <>
            All {count} tasks run at the same time on the same input, and their outputs are
            collected <strong>in the order listed below</strong> into a single list. That list is
            what the next step receives as its Step Input.
          </>
        )}
      </div>

      {count > 1 && (
        <ol style={{ margin: 0, paddingLeft: 'var(--workspace-space-20)', display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-4)' }}>
          {step.tasks.map(task => (
            <li key={task.id} style={{ fontSize: 'var(--workspace-font-meta)', color: '#374151' }}>
              <strong>{workflowTaskTitle(task)}</strong>
              <span style={{ color: '#526071' }}> — {describeTaskType(task.name)}</span>
              {typeof task.data?.post_process_prompt === 'string' && (task.data.post_process_prompt as string).trim() !== '' && (
                <span style={{ color: '#526071' }}> · post-processed before it joins the list</span>
              )}
            </li>
          ))}
        </ol>
      )}

      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', lineHeight: 1.6, marginTop: 'var(--workspace-space-12)' }}>
        Warnings, citations and errors from every task are merged onto the step's result.
        Post-processing a single task's output is set on that task, under Design.
      </div>
    </div>
  )
}


/** One-line description of what a task type does, for task lists and summaries. */
function describeTaskType(name: string): string {
  switch (name) {
    case 'Extraction': return 'Extraction'
    case 'Prompt': return 'LLM prompt task'
    case 'Formatter':
    case 'Format': return 'Format output'
    case 'AddWebsite': return 'Fetch URL text'
    case 'AddDocument': return 'Add document text'
    case 'DescribeImage': return 'AI image description'
    case 'CodeNode': return 'Run Python code'
    case 'CrawlerNode': return 'Web crawler'
    case 'ResearchNode': return 'Two-pass document analysis'
    case 'KnowledgeBaseQuery': return 'Search knowledge base'
    case 'WebSearch': return 'Search the web'
    case 'APINode': return 'HTTP API request'
    case 'DocumentRenderer': return 'Render document'
    case 'FormFiller': return 'Fill template'
    case 'DataExport': return 'Export data'
    case 'PackageBuilder': return 'Build zip package'
    case 'Approval': return 'Approval gate'
    case 'CreateProject': return 'Create project'
    case 'InboxDeadlines': return 'Add deadlines to RA inbox'
    case 'AwardSnapshotPage': return 'Award snapshot page'
    default: return name
  }
}


// ---------------------------------------------------------------------------
// Task type picker (categorized)
// ---------------------------------------------------------------------------

function TaskTypePicker({ category, setCategory, onSelect, onClose }: {
  category: TaskCategory
  setCategory: (cat: TaskCategory) => void
  onSelect: (type: TaskTypeDef) => void
  onClose: () => void
}) {
  const searchRef = useRef<HTMLInputElement>(null)
  const [search, setSearch] = useState('')
  const matches = TASK_TYPES.filter(task => task.enabled && (category === 'all' || task.categories.includes(category))
    && `${workflowTaskLabel(task.name)} ${task.description}`.toLowerCase().includes(search.trim().toLowerCase()))
  return <PanelEditorSurface label="Add a task" onClose={onClose} layer={1001}>
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '16px 20px', borderBottom: '1px solid var(--workspace-border)' }}>
      <strong style={{ fontSize: 18 }}>Add a task</strong>
      <button type="button" aria-label="Close" onClick={onClose} style={{ padding: 8, border: 0, background: 'none', cursor: 'pointer' }}><X size={20} /></button>
    </div>
    <div className="workflow-task-picker">
      <input ref={searchRef} className="workflow-task-search" type="search" aria-label="Search tasks" placeholder="What should this step do?" value={search} onChange={e => setSearch(e.target.value)} />
      <div className="workflow-task-categories" role="group" aria-label="Task categories">
        {CATEGORIES.map(cat => <button key={cat.key} type="button" aria-pressed={category === cat.key} onClick={() => setCategory(cat.key)}>{cat.label}</button>)}
      </div>
      <div className="workflow-task-options">
        <div className="workflow-task-list">
          {matches.map(task => <button type="button" className="workflow-task-option" key={task.name} aria-label={workflowTaskLabel(task.name)} onClick={() => onSelect(task)}>
            <span className="workflow-task-icon"><task.icon size={20} color={task.color} aria-hidden="true" /></span>
            <span><strong>{workflowTaskLabel(task.name)}</strong><small>{task.description}</small></span>
          </button>)}
        </div>
        {matches.length === 0 && <div role="status"><p>No tasks match this search.</p><button type="button" onClick={() => { setSearch(''); setCategory('all'); searchRef.current?.focus() }}>Clear filters</button></div>}
        <details className="workflow-task-unavailable"><summary>Coming soon · 4 tasks</summary>
          {TASK_TYPES.filter(task => !task.enabled).map(task => <p key={task.name}>{workflowTaskLabel(task.name)}</p>)}
        </details>
      </div>
    </div>
  </PanelEditorSurface>
}

// ---------------------------------------------------------------------------
// Tag/chip input for extraction fields
// ---------------------------------------------------------------------------

function ExtractionTagInput({ tags, onChange }: { tags: string[]; onChange: (tags: string[]) => void }) {
  const [inputValue, setInputValue] = useState('')
  const inputRef = useRef<HTMLInputElement>(null)

  const addTag = (value: string) => {
    const newTags = splitFieldTerms(value, tags)
    if (newTags.length) onChange([...tags, ...newTags])
    setInputValue('')
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter' || e.key === ',') {
      e.preventDefault()
      addTag(inputValue)
    } else if (e.key === 'Backspace' && !inputValue && tags.length > 0) {
      onChange(tags.slice(0, -1))
    }
  }

  const handlePaste = (e: React.ClipboardEvent<HTMLInputElement>) => {
    const pasted = e.clipboardData.getData('text')
    if (pasted.includes(',')) {
      e.preventDefault()
      const newTags = splitFieldTerms(pasted, tags)
      if (newTags.length) onChange([...tags, ...newTags])
    }
  }

  const removeTag = (index: number) => {
    onChange(tags.filter((_, i) => i !== index))
  }

  return (
    <div
      onClick={() => inputRef.current?.focus()}
      style={{
        display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-4)', padding: "var(--workspace-space-6) var(--workspace-space-8)",
        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
        cursor: 'text', minHeight: 38, alignItems: 'center', boxSizing: 'border-box',
      }}
    >
      {tags.map((tag, i) => (
        <span
          key={i}
          style={{
            display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
            backgroundColor: '#f3f4f6', border: "1px solid var(--workspace-border)",
            borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-2) var(--workspace-space-8)", fontSize: 'var(--workspace-font-control)',
            color: '#374151', lineHeight: '22px',
          }}
        >
          {tag}
          <button
            type="button"
            aria-label="Remove tag"
            onClick={(e) => { e.stopPropagation(); removeTag(i) }}
            style={{
              background: 'none', border: 'none', cursor: 'pointer', padding: 0,
              color: '#526071', display: 'flex', alignItems: 'center',
            }}
          >
            <X style={{ width: 12, height: 12 }} />
          </button>
        </span>
      ))}
      <input
        aria-label="Add extraction field"
        ref={inputRef}
        type="text"
        value={inputValue}
        onChange={e => setInputValue(e.target.value)}
        onKeyDown={handleKeyDown}
        onPaste={handlePaste}
        onBlur={() => { if (inputValue.trim()) addTag(inputValue) }}
        placeholder={tags.length === 0 ? 'Type a field name and press Enter' : ''}
        style={{
          border: 'none', outline: 'none', fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
          flex: 1, minWidth: 120, padding: "var(--workspace-space-2) var(--workspace-space-4)", backgroundColor: 'transparent',
        }}
      />
    </div>
  )
}

// ---------------------------------------------------------------------------
// Task edit modal (with Design/Input/Output sub-tabs + test step)
// ---------------------------------------------------------------------------

/**
 * Whether a run has the input it needs, and the hint to show when it doesn't.
 *
 * Fixed documents count as the selection in Manual mode: the run loader merges
 * them into every run, so a workflow with a fixed document has something to
 * run on even with nothing selected — pre-assigning was meant to avoid that
 * selection, and the button used to demand it anyway (support ticket).
 */
export function describeRunInput(input: {
  triggerType: string | undefined
  selectedCount: number
  /** Folders ticked in Files: the run uses the documents inside them. */
  selectedFolderCount?: number
  fixedCount: number
  hasProject: boolean
  textInput: string
}): { missing: boolean; hint: string | null } {
  const { triggerType, selectedCount, selectedFolderCount = 0, fixedCount, hasProject, textInput } = input
  if (triggerType === 'no_input') return { missing: false, hint: null }
  if (triggerType === 'text_input') return { missing: !textInput.trim(), hint: null }
  // Ticked folders count as a selection, as they do in chat. They used to be
  // ignored: Files said "2 selected", the workflow "0 selected", and Run
  // stayed disabled with no reason given (support ticket).
  if (selectedFolderCount > 0) {
    const folders = selectedFolderCount === 1 ? 'the selected folder' : `the ${selectedFolderCount} selected folders`
    return { missing: false, hint: `Will run on the documents in ${folders}, including subfolders` }
  }
  if (selectedCount > 0) return { missing: false, hint: null }
  if (hasProject) return { missing: false, hint: 'Will run on all files in this project' }
  if (fixedCount > 0) {
    return {
      missing: false,
      hint: `Will run on its ${fixedCount} fixed document${fixedCount !== 1 ? 's' : ''} — select more to add to them`,
    }
  }
  return { missing: true, hint: 'Select a document to run this workflow' }
}

/** The folders ticked in Files that a run sends: every trigger that takes
 * documents (a document run, or a text-input run, which takes documents
 * alongside the text). A no-input run takes none. */
export function runFolderUuids(triggerType: string | undefined, selectedFolderUuids: string[]): string[] {
  return triggerType === 'no_input' ? [] : selectedFolderUuids
}

/** The Documents line's count: "2 selected", or "2 folders, 1 document selected". */
export function describeSelectionCount(docCount: number, folderCount: number): string {
  if (folderCount === 0) return `${docCount} selected`
  const parts = [`${folderCount} folder${folderCount !== 1 ? 's' : ''}`]
  if (docCount > 0) parts.push(`${docCount} document${docCount !== 1 ? 's' : ''}`)
  return `${parts.join(', ')} selected`
}

/** Which document a Test Step result came from, shown under its heading. */
function TestedAgainst({ title }: { title: string }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', margin: '-2px 0 8px', fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
      <FileText style={{ width: 12, height: 12, flexShrink: 0 }} />
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
        Tested against <b style={{ color: '#374151' }}>{title}</b>
      </span>
    </div>
  )
}

/**
 * The documents a step test should run on, and the hint to show when it can't
 * run for lack of one.
 *
 * Test Step used to demand an explicit library selection from every step type,
 * so an API Node — whose whole input is the URL, headers and body configured
 * on the step — sat greyed out and unclickable in a workflow that has no
 * documents at all, with a tooltip that never said why (support ticket). A
 * step is testable when the input it actually consumes is available: nothing
 * at all for the self-contained types, and otherwise the selection, falling
 * back to the workflow's fixed documents the way a run does.
 */
export function describeTestStepInput(input: {
  taskName: string
  triggerType: string | undefined
  selectedDocUuids: string[]
  fixedDocUuids: string[]
  /** The document picked under "Test against"; ignored once it is no longer a candidate. */
  chosenDocUuid?: string | null
  pinnedDocUuid?: string
}): { docUuids: string[]; candidates: string[]; blockedHint: string | null } {
  const { taskName, triggerType, selectedDocUuids, fixedDocUuids, chosenDocUuid, pinnedDocUuid } = input
  // A test runs on one document, so it stays one cheap call however many are
  // selected. It used to be silently the first, and with several selected
  // people went looking for the other results (support ticket); the author now
  // picks which, defaulting to the first. The fixed documents stand in for a
  // selection exactly as they do for the Run button.
  const candidates = pinnedDocUuid ? [pinnedDocUuid] : selectedDocUuids.length > 0 ? selectedDocUuids : fixedDocUuids
  const docUuids = chosenDocUuid && candidates.includes(chosenDocUuid)
    ? [chosenDocUuid]
    : candidates.slice(0, 1)
  if (TEST_STEP_NO_DOCUMENT_TYPES.has(taskName)) return { docUuids, candidates, blockedHint: null }
  // A "no input" workflow never has documents, so asking for one is a demand
  // the author cannot meet. The step runs on an empty input, which is what it
  // will get in a real run too.
  if (triggerType === 'no_input') return { docUuids, candidates, blockedHint: null }
  if (docUuids.length > 0) return { docUuids, candidates, blockedHint: null }
  return { docUuids, candidates, blockedHint: TEST_STEP_NEEDS_DOCUMENT_HINT }
}

// Explain a failed input/output-config save. The backend answers PATCH on a
// workflow the viewer can see but not manage (shared or verified) with a 404,
// so surfacing the raw "Workflow not found" would read as if the workflow
// vanished — say what actually happened instead.
function describeConfigSaveError(err: unknown, what: string): string {
  if (err instanceof ApiError && (err.status === 403 || err.status === 404)) {
    return `Couldn't save ${what} — you don't have permission to edit this workflow. Save a copy to your library to make an editable version.`
  }
  return err instanceof Error && err.message ? err.message : `Couldn't save ${what}. Please try again.`
}

/**
 * The message to show instead of saving when a step is missing a field it
 * cannot run without, or null when it can be saved. A step saved blank used
 * to run "successfully" and hand the next step nothing — the run finished
 * Completed and the only trace was the missing content downstream. The
 * backend now fails such a run, but refusing the save is where the author
 * actually is when the mistake happens.
 */
/**
 * Detach a saved prompt or formatter from a step, keeping an editable copy of
 * the text it was running.
 *
 * Linking deletes the inline body — while linked, the saved item is the source
 * of truth and is resolved at runtime — so dropping the link on its own left a
 * named step with no instruction text at all. ``body`` is the resolved saved
 * body the editor already loaded for its preview; an empty one (a saved prompt
 * with no content yet) leaves the field alone rather than writing "".
 */
export function unlinkSavedItem(
  data: Record<string, unknown>,
  linkField: 'saved_prompt_uuid' | 'saved_formatter_uuid',
  bodyField: 'prompt' | 'format_template',
  body: string,
): Record<string, unknown> {
  const next = { ...data }
  delete next[linkField]
  if (body) next[bodyField] = body
  return next
}


/** One knowledge base in the grounding editor: its queries are kept as the
 *  textarea's text (one per line) until save. */
export interface GroundingTargetDraft {
  kb_uuid: string
  queries: string
}

export interface GroundingDraft {
  targets: GroundingTargetDraft[]
  k: string
  max_passages: string
  min_similarity: string
}

/** Non-empty, trimmed lines of a queries textarea. */
export function splitLines(text: string): string[] {
  return text.split('\n').map(s => s.trim()).filter(Boolean)
}

/** Read a saved `kb_grounding` block into editor state. Reads the per-base
 *  form (`knowledge_bases: [{kb_uuid, queries}]`), the older flat form
 *  (`knowledge_bases: string[]` plus one shared `queries`, which every base
 *  then gets), and a legacy single `kb_uuid` / `query`. */
export function readGroundingDraft(raw: unknown): GroundingDraft {
  const empty: GroundingDraft = { targets: [], k: '4', max_passages: '8', min_similarity: '0' }
  if (!raw || typeof raw !== 'object') return empty
  const data = raw as Record<string, unknown>
  const lines = (value: unknown): string[] => {
    if (Array.isArray(value)) return value.filter((s): s is string => typeof s === 'string').map(s => s.trim()).filter(Boolean)
    return typeof value === 'string' ? splitLines(value) : []
  }
  const shared = lines(data.queries).length > 0 ? lines(data.queries) : lines(data.query)
  const entries: unknown[] = Array.isArray(data.knowledge_bases)
    ? data.knowledge_bases
    : (typeof data.kb_uuid === 'string' && data.kb_uuid ? [data.kb_uuid] : [])
  const targets: GroundingTargetDraft[] = []
  for (const entry of entries) {
    let uuid = ''
    let queries: string[] = []
    if (entry && typeof entry === 'object') {
      const e = entry as Record<string, unknown>
      uuid = typeof e.kb_uuid === 'string' ? e.kb_uuid : (typeof e.uuid === 'string' ? e.uuid : '')
      queries = lines(e.queries).length > 0 ? lines(e.queries) : shared
    } else if (typeof entry === 'string') {
      uuid = entry
      queries = shared
    }
    uuid = uuid.trim()
    if (!uuid || targets.some(t => t.kb_uuid === uuid)) continue
    targets.push({ kb_uuid: uuid, queries: queries.join('\n') })
  }
  const num = (value: unknown, fallback: string) =>
    (typeof value === 'number' && Number.isFinite(value)) || (typeof value === 'string' && value.trim() !== '')
      ? String(value) : fallback
  return {
    targets,
    k: num(data.k, '4'),
    max_passages: num(data.max_passages, '8'),
    min_similarity: num(data.min_similarity, '0'),
  }
}

/** A Knowledge Base Query task's bases and queries (one per line): its own
 *  lists, else the legacy single `kb_uuid` / `query`. */
export function readKbQueryDraft(data: Record<string, unknown>): { kbs: string[]; queries: string } {
  const kbs = Array.isArray(data.knowledge_bases)
    ? data.knowledge_bases.filter((v): v is string => typeof v === 'string' && v.trim() !== '')
    : []
  const queries = Array.isArray(data.queries)
    ? data.queries.filter((s): s is string => typeof s === 'string')
    : []
  return {
    kbs: kbs.length > 0 ? kbs : (typeof data.kb_uuid === 'string' && data.kb_uuid.trim() !== '' ? [data.kb_uuid] : []),
    queries: queries.length > 0 ? queries.join('\n') : (typeof data.query === 'string' ? data.query : ''),
  }
}

/** How many knowledge bases a saved task reads: a Knowledge Base Query's own
 *  list (or legacy single `kb_uuid`), or a grounded task's `kb_grounding`.
 *  Drives the step card's KB badge. */
export function taskKnowledgeBaseCount(taskName: string, data: Record<string, unknown>): number {
  if (taskName === 'KnowledgeBaseQuery') return readKbQueryDraft(data).kbs.length
  if (!GROUNDABLE_TASKS.includes(taskName)) return 0
  return readGroundingDraft(data.kb_grounding).targets.length
}

/** The step card's "n KB" badge, so a grounded task reads as one at a glance. */
function KnowledgeBaseBadge({ count }: { count: number }) {
  if (count <= 0) return null
  return (
    <span
      title={`Reads passages from ${count} knowledge base${count === 1 ? '' : 's'}`}
      style={{
        display: 'inline-flex', alignItems: 'center', gap: 3,
        fontSize: 10, fontWeight: 700, letterSpacing: '0.03em',
        padding: '1px 6px', borderRadius: 4,
        color: '#075985', backgroundColor: '#e0f2fe',
      }}
    >
      <Sparkles style={{ width: 10, height: 10 }} />
      {count} KB
    </span>
  )
}

/** What an import could not rebind, shown beside the picker that fixes it. */
function ImportNote({ text }: { text: string }) {
  return (
    <div role="note" style={{
      padding: '8px 12px', backgroundColor: '#fffbeb', border: '1px solid #fde68a',
      borderRadius: 6, fontSize: 12, color: '#92400e', marginBottom: 8, lineHeight: 1.5,
    }}>
      {text}
    </div>
  )
}

/** `text` re-indented when it is a JSON object or array, else null. */
export function prettyJson(text: string): string | null {
  const t = text.trim()
  if (!t.startsWith('{') && !t.startsWith('[')) return null
  try {
    const parsed: unknown = JSON.parse(t)
    return parsed && typeof parsed === 'object' ? JSON.stringify(parsed, null, 2) : null
  } catch {
    return null
  }
}

export function requiredFieldMessage(taskName: string, data: Record<string, unknown>): string | null {
  const text = (key: string) => (typeof data[key] === 'string' ? (data[key] as string) : '').trim()
  if (taskName === 'AddWebsite' && !text('url')) {
    return 'Enter the URL of the page to fetch before saving this step.'
  }
  if (taskName === 'WebSearch' && !text('query')) {
    return 'Enter what to search for before saving this step.'
  }
  if (taskName === 'APINode' && !text('url')) {
    return 'Enter the endpoint URL before saving this step.'
  }
  if (taskName === 'FormFiller') {
    const source = text('template_source') || 'text'
    if (source === 'pdf' && !text('template_document_uuid')) {
      return 'Choose the fillable PDF form to use as the template before saving this step.'
    }
    if (source === 'text' && !text('template')) {
      return 'Enter the template text before saving this step.'
    }
  }
  return null
}

// ---------------------------------------------------------------------------
// Form Filler: fill report + file outputs
// ---------------------------------------------------------------------------

/** One row of a Form Filler step's `fill_report` (see backend form_fill.py). */
export interface FillReportField {
  name: string
  value?: unknown
  status: 'supported' | 'unsupported' | 'missing' | 'not_written'
  method?: string
  document_uuid?: string | null
  document_title?: string | null
  page?: number | null
  page_approximate?: boolean
  quote?: string
  label?: string
  reason?: string
}

export function isFileDownloadPayload(value: unknown): value is {
  type: 'file_download'; filename?: string; file_type?: string; data_b64?: string
} {
  return !!value && typeof value === 'object' && (value as Record<string, unknown>).type === 'file_download'
}

/** "budget-filled.pdf (PDF, 41 KB)" — what to show instead of a base64 blob. */
export function fileDownloadSummary(payload: { filename?: string; file_type?: string; data_b64?: string }): string {
  const name = payload.filename || 'output'
  const kind = (payload.file_type || name.split('.').pop() || 'file').toUpperCase()
  const bytes = Math.round(((payload.data_b64 ?? '').length * 3) / 4)
  const size = bytes >= 1024 * 1024
    ? `${(bytes / (1024 * 1024)).toFixed(1)} MB`
    : `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${name} (${kind}, ${size})`
}

export function fillReportSummary(fields: FillReportField[]): string {
  const filled = fields.filter(f => f.status !== 'missing')
  const supported = fields.filter(f => f.status === 'supported').length
  const unsupported = fields.filter(f => f.status === 'unsupported').length
  const notWritten = fields.filter(f => f.status === 'not_written').length
  const missing = fields.length - filled.length
  const parts = [`${supported} of ${filled.length} filled value${filled.length !== 1 ? 's' : ''} found in the input`]
  if (unsupported) parts.push(`${unsupported} not in the input`)
  if (notWritten) parts.push(`${notWritten} not written`)
  if (missing) parts.push(`${missing} unfilled`)
  return parts.join(' · ')
}

function fillValueText(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'string') return value
  try { return JSON.stringify(value) } catch { return String(value) }
}

const FILL_STATUS_STYLE: Record<FillReportField['status'], { label: string; color: string; bg: string; border: string }> = {
  supported: { label: 'Found in input', color: '#166534', bg: '#f0fdf4', border: '#bbf7d0' },
  unsupported: { label: 'Not in input', color: '#991b1b', bg: '#fef2f2', border: '#fecaca' },
  missing: { label: 'Not provided', color: '#4b5563', bg: '#f3f4f6', border: "var(--workspace-border)" },
  not_written: { label: 'Not written', color: '#92400e', bg: '#fffbeb', border: '#fde68a' },
}

/**
 * Per-field table for a Form Filler step: the value written, where it came
 * from (document · page, with the surrounding passage on hover), and whether
 * it was actually found in the input. A value the check could not find is
 * the step's hallucination signal and is the row to look at first.
 */
function FillReportTable({ fields }: { fields: FillReportField[] }) {
  if (!fields.length) return null
  const hasSource = fields.some(f => f.document_title)
  return (
    <div style={{ marginTop: 'var(--workspace-space-12)' }}>
      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-6)' }}>{fillReportSummary(fields)}</div>
      <div style={{ overflowX: 'auto', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--workspace-font-meta)' }}>
          <thead>
            <tr style={{ backgroundColor: '#f9fafb', color: '#526071', textAlign: 'left' }}>
              <th style={{ padding: "var(--workspace-space-6) var(--workspace-space-12)", fontWeight: 600 }}>Field</th>
              <th style={{ padding: "var(--workspace-space-6) var(--workspace-space-12)", fontWeight: 600 }}>Value</th>
              {hasSource && <th style={{ padding: "var(--workspace-space-6) var(--workspace-space-12)", fontWeight: 600 }}>Source</th>}
              <th style={{ padding: "var(--workspace-space-6) var(--workspace-space-12)", fontWeight: 600 }}>Check</th>
            </tr>
          </thead>
          <tbody>
            {fields.map(f => {
              const style = FILL_STATUS_STYLE[f.status] ?? FILL_STATUS_STYLE.missing
              const locator = formatPageLocator(f.page, f.page_approximate)
              const source = f.document_title ? (locator ? `${f.document_title} · ${locator}` : f.document_title) : ''
              // A value found in a document opens there; one found only in
              // the previous step's output has no document to open.
              const cite = citationFromFillReport(f)
              const check = f.status === 'not_written' && f.reason ? `${style.label} — ${f.reason}` : style.label
              return (
                <tr key={f.name} style={{ borderTop: '1px solid #f3f4f6', verticalAlign: 'top' }}>
                  <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-12)", color: '#111827', fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', whiteSpace: 'nowrap' }}>
                    {f.name}
                    {f.label && <div style={{ fontFamily: 'inherit', fontSize: 'var(--workspace-font-meta)', color: '#526071', whiteSpace: 'normal' }}>{f.label}</div>}
                  </td>
                  <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-12)", color: '#374151', wordBreak: 'break-word', maxWidth: 320 }}>
                    {f.status === 'missing' ? <span style={{ color: '#9ca3af' }}>—</span> : fillValueText(f.value)}
                  </td>
                  {hasSource && (
                    <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-12)", color: '#374151', whiteSpace: 'nowrap' }} title={cite ? undefined : f.quote || undefined}>
                      {cite ? <DocumentCitationChip citation={cite} maxWidth={170} /> : source || <span style={{ color: '#9ca3af' }}>—</span>}
                    </td>
                  )}
                  <td style={{ padding: "var(--workspace-space-6) var(--workspace-space-12)" }}>
                    <span style={{
                      display: 'inline-block', padding: "1px var(--workspace-space-8)", borderRadius: 999, fontSize: 'var(--workspace-font-meta)', fontWeight: 600,
                      color: style.color, backgroundColor: style.bg, border: `1px solid ${style.border}`,
                    }}>
                      {check}
                    </span>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Extraction: where each value came from
// ---------------------------------------------------------------------------

/** One extracted value with the source the engine traced for it. */
export interface TracedValueRow {
  /** 1-based position of the record (entity) the value belongs to. */
  record: number
  field: string
  value: unknown
  source: ExtractionFieldSource
}

/**
 * The traced values of a step, from its output and the `field_sources`
 * sidecar beside it (backend ExtractionNode / MultiTaskNode): index i holds
 * the sources for output i, and a step with one output stores it unwrapped.
 */
export function tracedValueRows(output: unknown, fieldSources: unknown): TracedValueRow[] {
  if (!Array.isArray(fieldSources)) return []
  const outputs = Array.isArray(output) ? output : [output]
  const rows: TracedValueRow[] = []
  fieldSources.forEach((sources, i) => {
    if (!sources || typeof sources !== 'object' || Array.isArray(sources)) return
    const entity = outputs[i]
    const record = entity && typeof entity === 'object' && !Array.isArray(entity) ? entity as Record<string, unknown> : null
    for (const [field, source] of Object.entries(sources as Record<string, unknown>)) {
      if (!source || typeof source !== 'object') continue
      rows.push({ record: i + 1, field, value: record?.[field], source: source as ExtractionFieldSource })
    }
  })
  return rows
}

export function tracedValuesSummary(rows: TracedValueRow[]): string {
  const traced = rows.filter(r => citationFromFieldSource(r.source, r.value) !== null).length
  return `${traced} of ${rows.length} value${rows.length !== 1 ? 's' : ''} traced to a passage in a document`
}

/** What a value without a chip shows instead — the extraction panel's states,
 *  with an unmatched value presented as unconfirmed, as it is there. */
function UntracedSource({ source }: { source: ExtractionFieldSource }) {
  const state = fieldSupportState(source) === 'unverified'
    ? { label: 'No source found', title: "This value couldn't be traced back to the document — double-check it before relying on it", color: '#92400e' }
    : { label: 'Not confirmed', title: 'A passage was located, but this value could not be automatically confirmed against it', color: '#526071' }
  return <span title={state.title} style={{ fontSize: 11, color: state.color }}>{state.label}</span>
}

/**
 * Per-field table for an Extraction step: each value and where in the
 * documents it came from. A value whose quoted passage was found in a
 * document and contains it gets a chip that opens the document there.
 */
function TracedValuesTable({ rows }: { rows: TracedValueRow[] }) {
  if (!rows.length) return null
  const manyRecords = rows.some(r => r.record > 1)
  return (
    <div style={{ marginTop: 12 }}>
      <div style={{ fontSize: 12, color: '#526071', marginBottom: 6 }}>{tracedValuesSummary(rows)}</div>
      <div style={{ overflowX: 'auto', border: '1px solid #e5e7eb', borderRadius: 6, backgroundColor: '#fff' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
          <thead>
            <tr style={{ backgroundColor: '#f9fafb', color: '#526071', textAlign: 'left' }}>
              {manyRecords && <th style={{ padding: '6px 10px', fontWeight: 600 }}>#</th>}
              <th style={{ padding: '6px 10px', fontWeight: 600 }}>Field</th>
              <th style={{ padding: '6px 10px', fontWeight: 600 }}>Value</th>
              <th style={{ padding: '6px 10px', fontWeight: 600 }}>Source</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(r => {
              const cite = citationFromFieldSource(r.source, r.value)
              return (
                <tr key={`${r.record}:${r.field}`} style={{ borderTop: '1px solid #f3f4f6', verticalAlign: 'top' }}>
                  {manyRecords && <td style={{ padding: '6px 10px', color: '#526071' }}>{r.record}</td>}
                  {/* A saved set's field can be a whole sentence ("Funding
                      Opportunity Number / ID (e.g., …)"): it wraps, so the
                      values keep room to read. */}
                  <td style={{ padding: '6px 10px', color: '#111827', fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', wordBreak: 'break-word', minWidth: 100, maxWidth: 220 }}>
                    {r.field}
                  </td>
                  <td style={{ padding: '6px 10px', color: '#374151', wordBreak: 'break-word', minWidth: 100, maxWidth: 320 }}>
                    {fillValueText(r.value) || <span style={{ color: '#9ca3af' }}>—</span>}
                  </td>
                  <td style={{ padding: '6px 10px', whiteSpace: 'nowrap' }}>
                    {cite ? <DocumentCitationChip citation={cite} maxWidth={170} /> : <UntracedSource source={r.source} />}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function FileOutputChip({ payload }: { payload: { filename?: string; file_type?: string; data_b64?: string } }) {
  return (
    <div style={{
      display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-8)', padding: "var(--workspace-space-8) var(--workspace-space-12)",
      border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff', fontSize: 'var(--workspace-font-control)', color: '#374151',
    }}>
      <FileText style={{ width: 16, height: 16, color: '#526071', flexShrink: 0 }} />
      <span style={{ fontWeight: 600 }}>{fileDownloadSummary(payload)}</span>
      <span style={{ color: '#526071', fontSize: 'var(--workspace-font-meta)' }}>— use Download to save it</span>
    </div>
  )
}

/** Library search narrowed to PDFs, for choosing a fillable form as a Form Filler template. */
function PdfTemplatePicker({ value, onChange }: {
  value: { uuid: string; title: string }
  onChange: (doc: { uuid: string; title: string } | null) => void
}) {
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<{ uuid: string; title: string }[]>([])
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!open) return
    const q = query.trim()
    const t = setTimeout(async () => {
      try {
        const res = await searchDocuments(q, 20)
        setResults(res.items
          .filter(d => (d.extension || '').toLowerCase() === 'pdf')
          .map(d => ({ uuid: d.uuid, title: d.title })))
      } catch (err) {
        console.error('Document search failed', err)
        setResults([])
      }
    }, q ? 250 : 0)
    return () => clearTimeout(t)
  }, [query, open])

  return (
    <div>
      {value.uuid ? (
        <div style={{
          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', padding: "var(--workspace-space-8) var(--workspace-space-12)",
          backgroundColor: '#f3f4f6', borderRadius: 'var(--workspace-radius-small)', fontSize: 'var(--workspace-font-control)', color: '#374151',
        }}>
          <FileText style={{ width: 14, height: 14, color: '#526071', flexShrink: 0 }} />
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: 1 }}>
            {value.title || value.uuid}
          </span>
          <button
            type="button"
            aria-label="Change template PDF"
            onClick={() => { onChange(null); setOpen(true) }}
            style={{ background: 'none', border: 'none', cursor: 'pointer', fontSize: 'var(--workspace-font-meta)', color: '#1d4ed8', fontFamily: 'inherit', padding: 0 }}
          >
            Change
          </button>
        </div>
      ) : (
        <div style={{ position: 'relative' }}>
          <input
            aria-label="Template PDF"
            aria-required="true"
            type="text"
            value={query}
            onChange={e => setQuery(e.target.value)}
            onFocus={() => setOpen(true)}
            onBlur={() => setTimeout(() => setOpen(false), 200)}
            placeholder="Search your library for a fillable PDF form…"
            style={{
              width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', outline: 'none', boxSizing: 'border-box',
            }}
          />
          {open && (
            <div role="listbox" aria-label="PDF documents" style={{
              position: 'absolute', top: '100%', left: 0, right: 0, marginTop: 'var(--workspace-space-4)',
              backgroundColor: '#fff', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
              boxShadow: '0 8px 24px rgba(0,0,0,0.12)', zIndex: 10, maxHeight: 200, overflowY: 'auto',
            }}>
              {results.length === 0 ? (
                <div style={{ padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', color: '#526071' }}>No PDF documents found</div>
              ) : results.map(doc => (
                <div
                  key={doc.uuid}
                  role="option"
                  aria-selected={false}
                  onMouseDown={() => { onChange(doc); setOpen(false); setQuery('') }}
                  style={{ padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)' }}
                >
                  <FileText style={{ width: 14, height: 14, color: '#526071', flexShrink: 0 }} />
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{doc.title}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function TaskEditModal({ task, isNew = false, step, selectedDocUuids, workflow, workflowId, onClose, onSave, onRefreshWorkflow, canManage }: {
  task: WorkflowTask
  /** Not saved yet: Save creates it, and closing adds nothing. */
  isNew?: boolean
  /** The step this task belongs to — it owns the input the task will receive. */
  step: WorkflowStep | null
  selectedDocUuids: string[]
  workflow: Workflow | null
  workflowId: string | null
  onClose: () => void
  onSave: (taskId: string, data: Record<string, unknown>) => Promise<void>
  onRefreshWorkflow: () => void
  canManage: boolean
}) {
  const { user } = useAuth()
  const [taskData, setTaskData] = useState<Record<string, unknown>>({ ...task.data })
  const [saving, setSaving] = useState(false)

  // Input belongs to the step: this task receives whatever the step provides,
  // unless it carries the advanced per-task override.
  const inputCfg = (workflow as unknown as Record<string, unknown>)?.input_config as Record<string, unknown> | undefined
  const stepInput = step ? deriveStepInput(step).value : { ...DEFAULT_STEP_INPUT }
  const [documentPickerOpen, setDocumentPickerOpen] = useState(false)
  const [pinnedDocumentTitle, setPinnedDocumentTitle] = useState('')
  const [inputOverride, setInputOverride] = useState(() => taskOverridesStepInput(task))
  const [showInputOverride, setShowInputOverride] = useState(false)
  const [overrideInput, setOverrideInput] = useState<StepInputValue>(() => readInputValue(task.data))
  useEffect(() => {
    if (task.name !== 'AddDocument' || !overrideInput.selectedDocUuid) return
    let current = true
    pollDocumentStatus(overrideInput.selectedDocUuid).then(doc => {
      if (current && doc.title) setPinnedDocumentTitle(doc.title)
    }).catch(() => {})
    return () => { current = false }
  }, [task.name, overrideInput.selectedDocUuid])
  const effectiveInput = inputOverride ? overrideInput : stepInput
  const inputSource: TaskInputSource = effectiveInput.sources[0] || 'step_input'
  const stepInputSummary = stepInput.sources
    .map(src => INPUT_SOURCE_LABELS[src])
    .join(' + ')
  const fixedDocuments = (inputCfg?.fixed_documents as FixedDocument[]) || []
  const fixedDocUuids = fixedDocuments.map(d => d.uuid)
  const { selectedDocNames } = useWorkspace()

  // Knowledge-base grounding: a property of this task, independent of the
  // step's data sources above. Each selected base carries its own retrieval
  // queries (one per line), persisted as `kb_grounding`.
  const [initialGrounding] = useState(() => readGroundingDraft(task.data.kb_grounding))
  const [groundingEnabled, setGroundingEnabled] = useState<boolean>(initialGrounding.targets.length > 0)
  const [groundingTargets, setGroundingTargets] = useState<GroundingTargetDraft[]>(initialGrounding.targets)
  const [groundingK, setGroundingK] = useState<string>(initialGrounding.k)
  const [groundingMax, setGroundingMax] = useState<string>(initialGrounding.max_passages)
  const [groundingMin, setGroundingMin] = useState<string>(initialGrounding.min_similarity)
  const [groundingAdvanced, setGroundingAdvanced] = useState(false)
  // Which base a Suggest request is running for, if any.
  const [suggestingFor, setSuggestingFor] = useState<string | null>(null)
  const [suggestQueriesError, setSuggestQueriesError] = useState<string | null>(null)
  const [querySuggestion, setQuerySuggestion] = useState<{ kb_uuid: string; suggestion: KbQuerySuggestion } | null>(null)
  const toggleGroundingKb = (uuid: string) => {
    // A suggestion drafted for a base that is now unticked must not come back
    // when it is ticked again.
    if (querySuggestion?.kb_uuid === uuid) setQuerySuggestion(null)
    setSuggestQueriesError(null)
    setGroundingTargets(prev => (
      prev.some(t => t.kb_uuid === uuid)
        ? prev.filter(t => t.kb_uuid !== uuid)
        : [...prev, { kb_uuid: uuid, queries: '' }]
    ))
  }
  const setTargetQueries = (uuid: string, queries: string) => {
    setGroundingTargets(prev => prev.map(t => (t.kb_uuid === uuid ? { ...t, queries } : t)))
  }
  const groundingConfigDraft = (): KbGroundingConfig => {
    const k = parseInt(groundingK, 10)
    const maxPassages = parseInt(groundingMax, 10)
    const minSim = parseFloat(groundingMin)
    return {
      knowledge_bases: groundingTargets.map(t => ({ kb_uuid: t.kb_uuid, queries: splitLines(t.queries) })),
      k: Number.isFinite(k) && k > 0 ? k : 4,
      max_passages: Number.isFinite(maxPassages) && maxPassages > 0 ? maxPassages : 8,
      min_similarity: Number.isFinite(minSim) && minSim > 0 ? minSim : 0,
    }
  }

  // Knowledge Base Query task: several bases and several queries per step.
  // `kb_uuid` / `query` stay populated with the first of each for older
  // readers of the saved config.
  const [kbQueryKbs, setKbQueryKbs] = useState<string[]>(() => readKbQueryDraft(task.data).kbs)
  const [kbQueryQueries, setKbQueryQueries] = useState<string>(() => readKbQueryDraft(task.data).queries)
  const toggleKbQueryKb = (uuid: string) => {
    setKbQueryKbs(prev => (prev.includes(uuid) ? prev.filter(u => u !== uuid) : [...prev, uuid]))
  }
  const importNote = typeof task.data._import_note === 'string' ? task.data._import_note : null

  // The knowledge-base fields as the editor shows them: what Save writes and
  // what Test Step runs, so a test never uses a stale saved choice.
  const kbDraftPatch = (): Record<string, unknown> => {
    if (GROUNDABLE_TASKS.includes(task.name)) {
      return { kb_grounding: groundingEnabled ? groundingConfigDraft() : undefined }
    }
    if (task.name === 'KnowledgeBaseQuery') {
      const list = splitLines(kbQueryQueries)
      return { knowledge_bases: kbQueryKbs, kb_uuid: kbQueryKbs[0] || '', queries: list, query: list[0] || '' }
    }
    return {}
  }

  // Credentials (API Node auth_strategy picker)
  const credentialRequest = useCallback(() => task.name === 'APINode' ? listCredentials() : Promise.resolve([]), [task.name])
  const { data: credentials, error: credentialError, loading: credentialsLoading, load: reloadCredentials } = useAdminQuery(credentialRequest)
  const [credentialModalOpen, setCredentialModalOpen] = useState(false)

  // Team members (Approval Gate assignee picker)
  const [approvalTeamMembers, setApprovalTeamMembers] = useState<{ user_id: string; name: string | null; email: string | null; role: string }[]>([])
  useEffect(() => {
    if (task.name !== 'Approval') return
    const teamUuid = user?.current_team_uuid
    if (!teamUuid) { setApprovalTeamMembers([]); return }
    let cancelled = false
    import('../../api/teams').then(({ getTeamMembers }) =>
      getTeamMembers(teamUuid)
        .then(list => { if (!cancelled) setApprovalTeamMembers(list) })
        .catch(() => { if (!cancelled) setApprovalTeamMembers([]) })
    ).catch(() => { if (!cancelled) setApprovalTeamMembers([]) })
    return () => { cancelled = true }
  }, [task.name, user?.current_team_uuid])

  // Output post-process
  const [postProcessEnabled, setPostProcessEnabled] = useState(
    !!(task.data.post_process_prompt)
  )
  const [postProcessPrompt, setPostProcessPrompt] = useState(
    (task.data.post_process_prompt as string) || ''
  )

  // Extraction set picker
  const [showSetPicker, setShowSetPicker] = useState(false)

  // Items from the linked SearchSet — fetched so the editor can show fields
  // without forcing the user to run the workflow first.
  const linkedSearchSetUuid = (taskData.search_set_uuid as string | undefined) || null
  const [linkedSetItems, setLinkedSetItems] = useState<SearchSetItem[]>([])
  const [linkedSetLoading, setLinkedSetLoading] = useState(false)
  useEffect(() => {
    if (task.name !== 'Extraction' || !linkedSearchSetUuid) {
      setLinkedSetItems([])
      return
    }
    let cancelled = false
    setLinkedSetLoading(true)
    listSearchSetItems(linkedSearchSetUuid, workflowId)
      .then(items => { if (!cancelled) setLinkedSetItems(items) })
      .catch(() => { if (!cancelled) setLinkedSetItems([]) })
      .finally(() => { if (!cancelled) setLinkedSetLoading(false) })
    return () => { cancelled = true }
  }, [task.name, linkedSearchSetUuid, workflowId])

  // Saved Prompt / Formatter pickers. Prompt and Formatter steps can link a
  // standalone Library prompt/formatter (a SearchSet with set_type
  // 'prompt'/'formatter'); the body is resolved at runtime so edits to the
  // saved item propagate to every workflow that links it.
  const [showPromptPicker, setShowPromptPicker] = useState(false)
  const [showFormatterPicker, setShowFormatterPicker] = useState(false)
  const savedPromptUuid = (taskData.saved_prompt_uuid as string | undefined) || null
  const savedFormatterUuid = (taskData.saved_formatter_uuid as string | undefined) || null
  const linkedSavedUuid = task.name === 'Prompt' ? savedPromptUuid
    : (task.name === 'Formatter' || task.name === 'Format') ? savedFormatterUuid
    : null
  const [linkedSavedBody, setLinkedSavedBody] = useState('')
  const [linkedSavedLoading, setLinkedSavedLoading] = useState(false)
  useEffect(() => {
    if (!linkedSavedUuid) { setLinkedSavedBody(''); return }
    let cancelled = false
    setLinkedSavedLoading(true)
    // Body source mirrors the runtime resolver: the first SearchSetItem's
    // searchphrase if one exists (materialized on edit), otherwise
    // extraction_config.content (set at creation).
    ;(async () => {
      try {
        const items = await listSearchSetItems(linkedSavedUuid, workflowId)
        if (cancelled) return
        if (items.length > 0 && items[0].searchphrase) {
          setLinkedSavedBody(items[0].searchphrase)
          return
        }
        const ss = await getSearchSet(linkedSavedUuid, workflowId)
        if (cancelled) return
        const content = (ss.extraction_config as Record<string, unknown> | undefined)?.content
        setLinkedSavedBody(typeof content === 'string' ? content : '')
      } catch {
        if (!cancelled) setLinkedSavedBody('')
      } finally {
        if (!cancelled) setLinkedSavedLoading(false)
      }
    })()
    return () => { cancelled = true }
  }, [linkedSavedUuid, workflowId])

  // Model override for LLM tasks
  const LLM_TASKS = ['Extraction', 'Prompt', 'Formatter', 'DescribeImage', 'ResearchNode', 'FormFiller', 'Browser']
  const [models, setModels] = useState<ModelInfo[]>([])

  // Knowledge base list for KnowledgeBaseQuery and groundable tasks
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([])
  // Until the list arrives, a selected base is not "missing".
  const [knowledgeBasesLoaded, setKnowledgeBasesLoaded] = useState(false)

  // Test step
  const [testing, setTesting] = useState(false)
  const [testProgress, setTestProgress] = useState(0)
  const [testMessage, setTestMessage] = useState('')
  const [testResult, setTestResult] = useState<unknown>(null)
  const [testWarning, setTestWarning] = useState<string | null>(null)
  const [testError, setTestError] = useState<string | null>(null)
  // Picked under "Test against"; the document the shown result came from.
  const [testDocUuid, setTestDocUuid] = useState<string | null>(null)
  const [testedDocTitle, setTestedDocTitle] = useState<string | null>(null)
  // Passages a Knowledge Base Query or a grounded task retrieved during the
  // test, shown as citation chips under the output.
  const [testSources, setTestSources] = useState<WorkflowCitation[]>([])
  // Where each value came from in the documents: a Form Filler's fill report
  // and an Extraction's traced values, shown as in the run view.
  const [testFillReport, setTestFillReport] = useState<FillReportField[]>([])
  const [testTraced, setTestTraced] = useState<TracedValueRow[]>([])
  // Where each statement of the test output came from, traced by a separate
  // task after the test returns (target "test").
  const [testSourcing, setTestSourcing] = useState<WorkflowSourcing | null>(null)
  const testSrc = useSourcing(testSourcing, 'test')
  // Set by handleUpdate when a required field is blank; cleared on the next save attempt.
  const [saveError, setSaveError] = useState<string | null>(null)
  const testIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const testMsgRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const testTraceRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const color = getTaskColor(task.name)
  const taskIcon = getTaskIcon(task.name)

  // Load models for LLM task types (KB Query needs them for answer mode)
  useEffect(() => {
    if (LLM_TASKS.includes(task.name) || task.name === 'KnowledgeBaseQuery') {
      getModels().then(setModels).catch(() => {})
    }
  }, [task.name])

  // Whether this deployment has a web search provider; a Web Search step
  // fails its run without one, so the editor says so up front.
  const [webSearchEnabled, setWebSearchEnabled] = useState<boolean | null>(null)
  useEffect(() => {
    if (task.name !== 'WebSearch') return
    let cancelled = false
    getFeatureFlags()
      .then(f => { if (!cancelled) setWebSearchEnabled(f.web_search_enabled ?? null) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [task.name])

  // Load knowledge bases for KnowledgeBaseQuery tasks and for any task that
  // can be grounded in one.
  useEffect(() => {
    if (task.name === 'KnowledgeBaseQuery' || GROUNDABLE_TASKS.includes(task.name)) {
      listKnowledgeBases().then(setKnowledgeBases).catch(() => {}).finally(() => setKnowledgeBasesLoaded(true))
    }
  }, [task.name])

  // Cleanup test intervals on unmount
  useEffect(() => {
    return () => {
      if (testIntervalRef.current) clearInterval(testIntervalRef.current)
      if (testMsgRef.current) clearInterval(testMsgRef.current)
      if (testTraceRef.current) clearInterval(testTraceRef.current)
    }
  }, [])

  // Poll the task tracing the test output's sources; a trace has a
  // ten-minute budget, so give up after that.
  const watchTestSourcing = (taskId: string) => {
    if (testTraceRef.current) clearInterval(testTraceRef.current)
    setTestSourcing({ status: 'running' })
    let polls = 0
    testTraceRef.current = setInterval(async () => {
      const stop = (s: WorkflowSourcing) => {
        if (testTraceRef.current) { clearInterval(testTraceRef.current); testTraceRef.current = null }
        setTestSourcing(s)
      }
      if (polls++ > 220) { stop({ status: 'failed', error: 'Sources could not be traced in time.' }); return }
      try {
        const res = await getTestStepStatus(taskId)
        if (res.status === 'completed' && res.result && typeof res.result === 'object') stop(res.result as WorkflowSourcing)
        else if (res.status === 'failed' || res.status === 'error') stop({ status: 'failed', error: 'Sources could not be traced for this test.' })
      } catch {
        // Keep polling
      }
    }, 3000)
  }

  // The same condition that disables Improve. Update, Test Step and Run all
  // used to ignore it, so an empty Prompt step saved without a word and then
  // ran against a hidden placeholder, completing green with nonsense.
  const promptMissing = promptTaskIsEmpty(task.name, taskData)
  const PROMPT_MISSING_HINT = 'This step needs a prompt before it can be saved, tested, or run.'

  const testInput = describeTestStepInput({
    taskName: task.name,
    triggerType: inputCfg?.trigger_type as string | undefined,
    selectedDocUuids,
    fixedDocUuids,
    chosenDocUuid: testDocUuid,
    pinnedDocUuid: effectiveInput.sources.length === 1 && effectiveInput.sources[0] === 'select_document' ? effectiveInput.selectedDocUuid : undefined,
  })
  const testUsesDocument = !TEST_STEP_NO_DOCUMENT_TYPES.has(task.name)
  const testDocTitle = (uuid: string) =>
    (uuid === overrideInput.selectedDocUuid && pinnedDocumentTitle)
    || selectedDocNames[uuid]
    || fixedDocuments.find(d => d.uuid === uuid)?.title
    || `Document ${testInput.candidates.indexOf(uuid) + 1}`
  // Whichever reason applies is what the button's tooltip says — a disabled
  // control that doesn't explain itself is the ticket this came from.
  const testBlockedHint = promptMissing ? PROMPT_MISSING_HINT : testInput.blockedHint
  const testDisabled = testing || testBlockedHint !== null

  const handleUpdate = async () => {
    if (promptMissing) return
    setSaveError(null)
    const missing = requiredFieldMessage(task.name, taskData)
    if (missing) {
      setSaveError(missing)
      return
    }
    if (groundingEnabled && GROUNDABLE_TASKS.includes(task.name)) {
      if (groundingTargets.length === 0) {
        setSaveError('Knowledge Bases is on but no knowledge base is selected. Pick at least one, or turn it off.')
        return
      }
      const unqueried = groundingTargets.filter(t => splitLines(t.queries).length === 0)
      if (unqueried.length > 0) {
        const names = unqueried
          .map(t => knowledgeBases.find(kb => kb.uuid === t.kb_uuid)?.title || t.kb_uuid)
          .join(', ')
        setSaveError(`Give every selected knowledge base at least one retrieval query (missing for: ${names}).`)
        return
      }
    }
    const kbQueryList = splitLines(kbQueryQueries)
    if (task.name === 'KnowledgeBaseQuery') {
      if (kbQueryKbs.length === 0) {
        setSaveError('Pick at least one knowledge base for this step to search.')
        return
      }
      if (kbQueryList.length === 0) {
        setSaveError('Enter at least one retrieval query (one per line) before saving this step.')
        return
      }
    }
    setSaving(true)
    try {
      // Input keys are only written here when this task overrides its step.
      // Without an override they are left untouched: on a workflow authored
      // before input moved to the step, the task's own keys are still what the
      // engine falls back to, and clearing them would silently repoint the task
      // at the previous step's output.
      const finalData: Record<string, unknown> = {
        ...taskData,
        [TASK_INPUT_OVERRIDE_KEY]: inputOverride ? true : undefined,
        ...(inputOverride ? inputValuePatch(overrideInput) : {}),
        ...(postProcessEnabled ? { post_process_prompt: postProcessPrompt } : { post_process_prompt: undefined }),
        ...kbDraftPatch(),
      }
      // Bound now — the import note asked for exactly this.
      const bound = GROUNDABLE_TASKS.includes(task.name)
        ? groundingEnabled && groundingTargets.length > 0
        : task.name === 'KnowledgeBaseQuery' && kbQueryKbs.length > 0
      if (bound) finalData._import_note = undefined
      await onSave(task.id, finalData)
    } finally {
      setSaving(false)
    }
  }

  // Draft retrieval queries for ONE knowledge base, from this task's
  // instructions and that base's description — so Uniform Guidance and the
  // institution's policy base each get queries in their own vocabulary.
  const handleSuggestQueries = async (kbUuid: string) => {
    // An Extraction task's "instructions" are the fields it extracts; a
    // linked saved prompt keeps its body out of the task's own data.
    const inlineKeys = Array.isArray(taskData.searchphrases)
      ? taskData.searchphrases.filter((s): s is string => typeof s === 'string')
      : []
    const extractionFields = task.name === 'Extraction'
      ? [...linkedSetItems.map(i => i.title || i.searchphrase), ...inlineKeys].join('\n')
      : ''
    const instruction = getTextValue('prompt') || getTextValue('format_template')
      || getTextValue('question') || getTextValue('template') || linkedSavedBody || extractionFields
    if (!instruction.trim()) {
      setSuggestQueriesError(task.name === 'Extraction'
        ? 'Choose the fields to extract first — the queries are drafted from them.'
        : "Write this task's instructions first — the queries are drafted from them.")
      return
    }
    const kb = knowledgeBases.find(k => k.uuid === kbUuid)
    setSuggestingFor(kbUuid)
    setSuggestQueriesError(null)
    setQuerySuggestion(null)
    try {
      const result = await suggestKbQueries({
        prompt: instruction,
        task_name: task.name,
        knowledge_bases: kb ? [{ title: kb.title, description: kb.description }] : [],
      })
      setQuerySuggestion({ kb_uuid: kbUuid, suggestion: result })
    } catch (err) {
      setSuggestQueriesError(err instanceof Error ? err.message : 'Failed to suggest queries')
    } finally {
      setSuggestingFor(null)
    }
  }

  const acceptQuerySuggestion = () => {
    if (querySuggestion) setTargetQueries(querySuggestion.kb_uuid, querySuggestion.suggestion.queries.join('\n'))
    setQuerySuggestion(null)
  }

  const handleTestStep = async () => {
    if (testBlockedHint !== null) return
    setTesting(true)
    setTestProgress(0)
    setTestResult(null)
    setTestWarning(null)
    setTestError(null)
    // Captured now, so the label stays right if the selection changes after.
    setTestedDocTitle(testUsesDocument && testInput.docUuids[0] ? testDocTitle(testInput.docUuids[0]) : null)
    setTestSources([])
    setTestFillReport([])
    setTestTraced([])
    if (testTraceRef.current) { clearInterval(testTraceRef.current); testTraceRef.current = null }
    setTestSourcing(null)
    setTestMessage(TEST_MESSAGES[0])

    // Cycle messages
    let msgIdx = 0
    testMsgRef.current = setInterval(() => {
      msgIdx = (msgIdx + 1) % TEST_MESSAGES.length
      setTestMessage(TEST_MESSAGES[msgIdx])
    }, 3000)

    try {
      // Test what the editor currently shows, including unsaved grounding
      // and Knowledge Base Query choices — the same shape handleUpdate saves.
      const testData: Record<string, unknown> = { ...taskData, ...kbDraftPatch() }
      const { task_id } = await testStep({
        task_name: task.name,
        // The step owns the input, so the test has to be told what it is —
        // otherwise a task whose own data predates the move would be tested
        // against a source the real run no longer uses.
        task_data: { ...testData, ...inputValuePatch(effectiveInput) },
        document_uuids: testInput.docUuids,
        // So a step set to "Use workflow default" is tested on that default.
        workflow_id: workflow?.id,
      })

      // Poll for test result
      testIntervalRef.current = setInterval(async () => {
        try {
          const res = await getTestStepStatus(task_id)
          if (res.status === 'completed' || res.status === 'error' || res.status === 'failed') {
            if (testIntervalRef.current) { clearInterval(testIntervalRef.current); testIntervalRef.current = null }
            if (testMsgRef.current) { clearInterval(testMsgRef.current); testMsgRef.current = null }
            setTesting(false)
            setTestProgress(100)
            if (res.status === 'completed') {
              setTestResult(res.result)
              setTestWarning(res.warning || null)
              setTestSources(Array.isArray(res.retrieved_sources) ? res.retrieved_sources : [])
              setTestFillReport(Array.isArray(res.fill_report) ? res.fill_report as FillReportField[] : [])
              setTestTraced(tracedValueRows(res.field_values ?? res.result, res.field_sources))
              if (res.sourcing_task_id) watchTestSourcing(res.sourcing_task_id)
            } else {
              setTestError(res.error || 'Test failed. Please check your configuration.')
            }
          } else {
            setTestProgress(prev => Math.min(prev + 8, 90))
          }
        } catch {
          // Keep polling
        }
      }, 2000)
    } catch (err) {
      setTesting(false)
      setTestError(err instanceof Error ? err.message : 'Failed to start test')
      if (testMsgRef.current) { clearInterval(testMsgRef.current); testMsgRef.current = null }
    }
  }

  // Download the in-memory Test Step output. Test runs have no WorkflowResult /
  // session, so there's no server download endpoint — build the file
  // client-side from the result already in state.
  //
  // What arrives here is the return of _format_final_output, which stringifies
  // everything *except* a {type: "file_download"} payload, which it passes
  // through as a dict. So a "is it a string?" split gets both cases backwards:
  // a genuinely structured result has already been json.dumps'd server-side and
  // is a string, while the only non-string is the one payload that must not be
  // written as JSON. DocumentRenderer, DataExport and PackageBuilder steps are
  // all testable and all produce it — saving a rendered .docx as a JSON blob of
  // base64 is not a download of anything the user asked for. The server's own
  // multi-output path (_zip_member_for_step) decodes it, and so does this.
  const handleDownloadTestResult = () => {
    // The label shown in the editor, which is what the user is looking at.
    // task.name is the node *type*, so three differently-named Prompt steps
    // would all download as "Prompt-test.txt".
    const label = (taskData.name as string) || task.name || 'step'
    const plan = planTestResultDownload(testResult, label)
    if (!plan) return

    const blob = plan.kind === 'file'
      ? new Blob([base64ToBytes(plan.content)], { type: plan.mime })
      : new Blob([plan.content], { type: plan.mime })

    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = plan.filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  }

  const getTextValue = (key: string): string => {
    const val = taskData[key]
    if (typeof val === 'string') return val
    return ''
  }

  const setTextValue = (key: string, value: string) => {
    setTaskData(prev => ({ ...prev, [key]: value }))
  }

  // Prompt improvement (Prompt task)
  const [improving, setImproving] = useState(false)
  const [improvement, setImprovement] = useState<PromptImprovement | null>(null)
  const [improveError, setImproveError] = useState<string | null>(null)

  const handleImprovePrompt = async () => {
    const currentPrompt = getTextValue('prompt')
    if (!currentPrompt.trim()) {
      setImproveError('Write a prompt first.')
      return
    }
    setImproving(true)
    setImproveError(null)
    setImprovement(null)
    try {
      const result = await improvePrompt({
        prompt: currentPrompt,
        input_source: inputSource,
      })
      setImprovement(result)
    } catch (err) {
      setImproveError(err instanceof Error ? err.message : 'Failed to generate suggestion')
    } finally {
      setImproving(false)
    }
  }

  const acceptImprovement = () => {
    if (improvement) setTextValue('prompt', improvement.improved_prompt)
    setImprovement(null)
    setImproveError(null)
  }

  const rejectImprovement = () => {
    setImprovement(null)
    setImproveError(null)
  }

  const handleSelectSavedSet = (id: string, name: string) => {
    // Linking a saved set must clear any manual fields the user had typed.
    // The UI hides them once linked, and the engine ignores them at runtime
    // (saved-set keys win) — leaving them in state silently drops the user's
    // manual work the next time they unlink. Make state match what the UI shows.
    setTaskData(prev => {
      // Older field lists (`searchphrases`, `keys`) go too: the engine reads
      // them before the saved set's fields, so one left behind would win.
      return { ...withoutInlineExtractionFields(prev), search_set_uuid: id, name: name || prev.name }
    })
    setShowSetPicker(false)
  }

  const handleUnlinkSavedSet = () => {
    setTaskData(prev => {
      const next = { ...prev }
      delete (next as Record<string, unknown>).search_set_uuid
      return next
    })
  }

  const handleSelectSavedPrompt = (id: string, name: string) => {
    // Linking clears the inline prompt — the saved body is the source of truth
    // and is resolved at runtime. Keep state matching what the UI shows.
    setTaskData(prev => {
      const next = { ...prev, saved_prompt_uuid: id, name: name || prev.name }
      delete (next as Record<string, unknown>).prompt
      return next
    })
    setShowPromptPicker(false)
  }

  const handleUnlinkSavedPrompt = () => {
    // Unlink means "detach into an editable copy". Linking deleted the inline
    // prompt (the saved body is the source of truth while linked), so dropping
    // the link alone left a named step with no instruction text at all. Carry
    // the resolved body across — it is already loaded for the preview above.
    setTaskData(prev => unlinkSavedItem(prev, 'saved_prompt_uuid', 'prompt', linkedSavedBody))
  }

  const handleSelectSavedFormatter = (id: string, name: string) => {
    setTaskData(prev => {
      const next = { ...prev, saved_formatter_uuid: id, name: name || prev.name }
      delete (next as Record<string, unknown>).format_template
      return next
    })
    setShowFormatterPicker(false)
  }

  const handleUnlinkSavedFormatter = () => {
    // Same as the prompt above: keep the template the step was running.
    setTaskData(prev => unlinkSavedItem(prev, 'saved_formatter_uuid', 'format_template', linkedSavedBody))
  }

  // AI: suggest extraction fields from the workspace's selected document(s).
  const [suggestingFields, setSuggestingFields] = useState(false)
  const [suggestError, setSuggestError] = useState<string | null>(null)
  const handleSuggestFields = async () => {
    if (selectedDocUuids.length === 0 || suggestingFields) return
    setSuggestingFields(true)
    setSuggestError(null)
    try {
      const { entities } = await suggestFields(selectedDocUuids.slice(0, 1))
      if (entities.length === 0) {
        setSuggestError('No fields suggested. Document text may be empty.')
        return
      }
      setTaskData(prev => {
        const existing = inlineExtractionFields(prev)
        const seen = new Set(existing.map(s => s.toLowerCase()))
        const merged = [...existing]
        for (const name of entities) {
          if (!seen.has(name.toLowerCase())) {
            merged.push(name)
            seen.add(name.toLowerCase())
          }
        }
        return withInlineExtractionFields(prev, merged)
      })
    } catch (err) {
      setSuggestError(err instanceof Error ? err.message : 'Failed to suggest fields')
    } finally {
      setSuggestingFields(false)
    }
  }

  return (
    <PanelEditorSurface label={`${isNew ? 'New task' : 'Edit task'}: ${workflowTaskTitle(task)}`} onClose={onClose} layer={1002}>
      <p style={{ margin: 0, padding: '12px 20px 0', color: '#59616b', fontSize: 12, overflowWrap: 'anywhere' }}>Step: {step?.name || 'Current step'} → Task settings</p>
      {documentPickerOpen && <DocumentPickerDialog single title="Choose a document" zIndex={1003} excludeUuids={[]} onClose={() => setDocumentPickerOpen(false)} onSelect={docs => {
        const doc = docs[0]
        if (doc) { setInputOverride(true); setOverrideInput({ ...overrideInput, sources: ['select_document'], selectedDocUuid: doc.uuid }); setPinnedDocumentTitle(doc.title) }
        setDocumentPickerOpen(false)
      }} />}
      {/* Header */}
      <div style={{
        padding: "var(--workspace-space-16) var(--workspace-space-20)", borderBottom: "1px solid var(--workspace-border)", flexShrink: 0,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)' }}>
            <div style={{
              width: 32, height: 32, borderRadius: 'var(--workspace-radius-small)',
              backgroundColor: color + '18',
              display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0,
            }}>
              {React.createElement(taskIcon, { style: { width: 16, height: 16, color } })}
            </div>
            <div>
              <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: '#202124' }}>{workflowTaskLabel(task.name)}</div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 1 }}>
                {task.name === 'Extraction' ? 'Extract specific information from text using AI'
                  : task.name === 'Prompt' ? 'Uses AI to perform your instructions on text'
                  : task.name === 'Formatter' || task.name === 'Format' ? 'Format and structure output data'
                  : task.name === 'AddWebsite' ? 'Fetch a URL and pass its text downstream'
                  : task.name === 'AddDocument' ? 'Insert a document\'s text mid-workflow'
                  : task.name === 'DescribeImage' ? 'Describe an image using AI'
                  : task.name === 'CodeNode' ? 'Run Python code on input data'
                  : task.name === 'CrawlerNode' ? 'Crawl multiple pages from a starting URL'
                  : task.name === 'ResearchNode' ? 'Two-pass AI analysis of the step input'
                  : task.name === 'KnowledgeBaseQuery' ? 'Search a knowledge base and inject results as context'
                  : task.name === 'WebSearch' ? 'Search the web and pass results with their URLs downstream'
                  : task.name === 'APINode' ? 'Make HTTP API requests'
                  : task.name === 'DocumentRenderer' ? 'Render output as a downloadable file'
                  : task.name === 'FormFiller' ? 'Fill a template with data'
                  : task.name === 'DataExport' ? 'Export structured data as a file'
                  : task.name === 'PackageBuilder' ? 'Bundle outputs into a zip'
                  : task.name === 'Approval' ? 'Pause for human review before continuing'
                  : task.name === 'CreateProject' ? 'Create a project and move the run\'s files into it'
                  : task.name === 'InboxDeadlines' ? 'Add checked deadlines and required material to the project\'s RA inbox'
                  : task.name === 'AwardSnapshotPage' ? 'Save the project\'s award snapshot as a Page'
                  : 'Configure this task'}
              </div>
            </div>
          </div>
          <button type="button" aria-label="Close" onClick={onClose} style={{
            background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#5f6368', display: 'flex',
          }}>
            <X style={{ width: 20, height: 20 }} />
          </button>
        </div>

      </div>

      {/* Body — a task configures only what it does. */}
      <div className="workflow-task-form" style={{ flex: 1, overflowY: 'auto', padding: 20 }}>
        <div className="workflow-source-preview"><strong>Input</strong><span>{effectiveInput.sources.map(src => INPUT_SOURCE_LABELS[src]).join(' + ')}</span><ArrowRight size={14} aria-hidden="true" /><strong>{workflowTaskLabel(task.name)}</strong><ArrowRight size={14} aria-hidden="true" /><span>Step result</span></div>
        {/* ===== DESIGN — what this task does ===== */}
          <div>
            {task.name === 'Extraction' && (
              <div>
                {/* Extraction set picker */}
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    Use Saved Extraction Set
                  </label>
                  <button
                    onClick={() => setShowSetPicker(true)}
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                      border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                      color: getTextValue('search_set_uuid') ? '#374151' : '#6b7280',
                      cursor: 'pointer', textAlign: 'left', display: 'flex',
                      alignItems: 'center', justifyContent: 'space-between',
                    }}
                  >
                    <span>{getTextValue('name') && getTextValue('search_set_uuid') ? getTextValue('name') : 'Browse extractions...'}</span>
                    <ChevronDown style={{ width: 14, height: 14, color: '#526071', flexShrink: 0 }} />
                  </button>
                  {showSetPicker && (
                    <ItemPickerModal
                      kind="extraction"
                      currentId={getTextValue('search_set_uuid') || undefined}
                      onSelect={handleSelectSavedSet}
                      onClose={() => setShowSetPicker(false)}
                      inline
                    />
                  )}
                </div>

                {linkedSearchSetUuid ? (
                  <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                    <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-6)', gap: 'var(--workspace-space-8)' }}>
                      <label style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
                        Extraction fields
                      </label>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)' }}>
                        <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                          From saved set, edit in the Extractions library
                        </span>
                        <button
                          type="button"
                          onClick={handleUnlinkSavedSet}
                          title="Unlink this saved set and enter fields manually"
                          style={{
                            fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-2) var(--workspace-space-8)", border: "1px solid var(--workspace-border)",
                            borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff', color: '#374151',
                            cursor: 'pointer', fontFamily: 'inherit',
                          }}
                        >
                          Unlink
                        </button>
                      </div>
                    </div>
                    <div
                      style={{
                        display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-4)', padding: "var(--workspace-space-6) var(--workspace-space-8)",
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#f9fafb',
                        minHeight: 38, alignItems: 'center', boxSizing: 'border-box',
                      }}
                    >
                      {linkedSetLoading && linkedSetItems.length === 0 && (
                        <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', padding: "var(--workspace-space-4) var(--workspace-space-6)" }}>Loading fields…</span>
                      )}
                      {!linkedSetLoading && linkedSetItems.length === 0 && (
                        <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', padding: "var(--workspace-space-4) var(--workspace-space-6)" }}>No fields in this saved set</span>
                      )}
                      {linkedSetItems.map(item => (
                        <span
                          key={item.id}
                          title={item.searchphrase}
                          style={{
                            display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                            backgroundColor: '#f3f4f6', border: "1px solid var(--workspace-border)",
                            borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-2) var(--workspace-space-8)", fontSize: 'var(--workspace-font-control)',
                            color: '#374151', lineHeight: '22px',
                          }}
                        >
                          {item.title || item.searchphrase}
                        </span>
                      ))}
                    </div>
                  </div>
                ) : (
                  <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-6)', gap: 'var(--workspace-space-8)' }}>
                      <label style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
                        Extraction fields
                      </label>
                      <button
                        type="button"
                        onClick={handleSuggestFields}
                        disabled={suggestingFields || selectedDocUuids.length === 0}
                        title={selectedDocUuids.length === 0
                          ? 'Select a document in the workspace to use AI-suggested fields'
                          : 'Use AI to suggest extraction fields from the selected document'}
                        style={{
                          display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                          fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-4) var(--workspace-space-8)",
                          border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                          backgroundColor: '#fff', color: '#374151',
                          cursor: (suggestingFields || selectedDocUuids.length === 0) ? 'not-allowed' : 'pointer',
                          opacity: (suggestingFields || selectedDocUuids.length === 0) ? 0.6 : 1,
                          fontFamily: 'inherit',
                        }}
                      >
                        {suggestingFields ? (
                          <Loader2 aria-hidden="true" style={{ width: 11, height: 11 }} className="animate-spin" />
                        ) : (
                          <Sparkles style={{ width: 11, height: 11 }} />
                        )}
                        {suggestingFields ? 'Suggesting…' : 'Suggest from document'}
                      </button>
                    </div>
                    <ExtractionTagInput
                      tags={inlineExtractionFields(taskData)}
                      onChange={(tags) => setTaskData(prev => withInlineExtractionFields(prev, tags))}
                    />
                    {suggestError && (
                      <div role="alert" style={{ marginTop: 'var(--workspace-space-6)', fontSize: 'var(--workspace-font-meta)', color: '#b91c1c' }}>
                        {suggestError}
                      </div>
                    )}
                    {!suggestError && selectedDocUuids.length === 0 && (
                      <div style={{ marginTop: 'var(--workspace-space-6)', fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                        Tip: select a document in the workspace to enable AI-suggested fields.
                      </div>
                    )}
                  </div>
                )}

                <div>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    Extraction Name
                  </label>
                  <input
                    aria-label="Extraction task name"
                    type="text"
                    value={getTextValue('name')}
                    onChange={e => setTextValue('name', e.target.value)}
                    placeholder="Name for this extraction task"
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                </div>
              </div>
            )}

            {task.name === 'Prompt' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-12)' }}>
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    Prompt Name
                  </label>
                  <input
                    aria-label="Prompt task name"
                    type="text"
                    value={getTextValue('name')}
                    onChange={e => setTextValue('name', e.target.value)}
                    placeholder="Name for this prompt task"
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                </div>
                {/* Saved prompt picker */}
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    Use Saved Prompt
                  </label>
                  <button
                    onClick={() => setShowPromptPicker(true)}
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                      border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                      color: savedPromptUuid ? '#374151' : '#6b7280',
                      cursor: 'pointer', textAlign: 'left', display: 'flex',
                      alignItems: 'center', justifyContent: 'space-between',
                    }}
                  >
                    <span>{savedPromptUuid && getTextValue('name') ? getTextValue('name') : 'Browse prompts...'}</span>
                    <ChevronDown style={{ width: 14, height: 14, color: '#526071', flexShrink: 0 }} />
                  </button>
                  {showPromptPicker && (
                    <ItemPickerModal
                      kind="prompt"
                      currentId={savedPromptUuid || undefined}
                      onSelect={handleSelectSavedPrompt}
                      onClose={() => setShowPromptPicker(false)}
                      inline
                    />
                  )}
                </div>
                {savedPromptUuid ? (
                <div>
                  <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-6)', gap: 'var(--workspace-space-8)' }}>
                    <label style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
                      Prompt
                    </label>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)' }}>
                      <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                        From saved Skill, edit in the Library
                      </span>
                      <button
                        type="button"
                        onClick={handleUnlinkSavedPrompt}
                        disabled={linkedSavedLoading}
                        title={linkedSavedLoading
                          ? 'Loading the saved prompt…'
                          : 'Unlink this saved prompt and keep an editable copy of its text'}
                        style={{
                          fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-2) var(--workspace-space-8)", border: "1px solid var(--workspace-border)",
                          borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff', color: '#374151',
                          cursor: 'pointer', fontFamily: 'inherit',
                        }}
                      >
                        Unlink
                      </button>
                    </div>
                  </div>
                  <div style={{
                    padding: "var(--workspace-space-12) var(--workspace-space-12)", border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                    backgroundColor: '#f9fafb', fontSize: 'var(--workspace-font-control)', color: '#374151',
                    whiteSpace: 'pre-wrap', lineHeight: 1.5, minHeight: 38,
                  }}>
                    {linkedSavedLoading
                      ? <span style={{ color: '#526071' }}>Loading prompt…</span>
                      : linkedSavedBody || <span style={{ color: '#526071' }}>This saved prompt has no content yet.</span>}
                  </div>
                </div>
                ) : (
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-8)' }}>
                    <label style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
                      Prompt
                    </label>
                    <button
                      type="button"
                      onClick={handleImprovePrompt}
                      disabled={improving || !getTextValue('prompt').trim()}
                      style={{
                        display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                        padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 500,
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                        background: improving ? '#f3f4f6' : 'white',
                        color: '#374151',
                        cursor: improving || !getTextValue('prompt').trim() ? 'not-allowed' : 'pointer',
                        opacity: !getTextValue('prompt').trim() ? 0.5 : 1,
                      }}
                      title="Have the LLM suggest an improved version of this prompt"
                    >
                      {improving
                        ? <Loader2 aria-hidden="true" size={12} style={{ animation: 'spin 1s linear infinite' }} />
                        : <Sparkles size={12} />}
                      {improving ? 'Thinking…' : 'Improve'}
                    </button>
                  </div>
                  <textarea
                    aria-label="Prompt instructions"
                    value={getTextValue('prompt')}
                    onChange={e => setTextValue('prompt', e.target.value)}
                    placeholder="e.g., Summarize this for me into a todo list"
                    rows={10}
                    style={{
                      width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-12)", fontSize: 'var(--workspace-font-body)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', resize: 'vertical', boxSizing: 'border-box',
                      lineHeight: 1.5,
                    }}
                  />
                  {promptMissing && (
                    <div role="status" style={{
                      marginTop: 'var(--workspace-space-8)', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                      fontSize: 'var(--workspace-font-meta)', color: '#92400e',
                    }}>
                      <AlertTriangle style={{ width: 12, height: 12, flexShrink: 0 }} />
                      {PROMPT_MISSING_HINT}
                    </div>
                  )}
                  {improveError && (
                    <div role="alert" style={{
                      marginTop: 'var(--workspace-space-8)', padding: "var(--workspace-space-8) var(--workspace-space-12)", background: '#fef2f2',
                      border: '1px solid #fecaca', borderRadius: 'var(--workspace-radius-small)', fontSize: 'var(--workspace-font-meta)', color: '#991b1b',
                    }}>
                      {improveError}
                    </div>
                  )}
                  {improvement && (
                    <div style={{
                      marginTop: 'var(--workspace-space-12)', border: '1px solid #c7d2fe', background: '#eef2ff',
                      borderRadius: 'var(--workspace-radius-medium)', overflow: 'hidden',
                    }}>
                      <div style={{
                        padding: "var(--workspace-space-12) var(--workspace-space-12)", borderBottom: '1px solid #c7d2fe',
                        display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                        fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#3730a3',
                      }}>
                        <Sparkles size={14} />
                        Suggested rewrite
                      </div>
                      <div style={{ padding: 'var(--workspace-space-12)', background: 'white' }}>
                        <pre style={{
                          margin: 0, padding: 'var(--workspace-space-12)', background: '#f9fafb',
                          border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                          fontFamily: 'inherit', fontSize: 'var(--workspace-font-control)', lineHeight: 1.5,
                          whiteSpace: 'pre-wrap', color: '#111827',
                        }}>
                          {improvement.improved_prompt}
                        </pre>
                        {improvement.rationale.length > 0 && (
                          <div style={{ marginTop: 'var(--workspace-space-12)' }}>
                            <div style={{
                              fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)',
                            }}>
                              What changed
                            </div>
                            <ul style={{
                              margin: 0, paddingLeft: 'var(--workspace-space-20)', fontSize: 'var(--workspace-font-control)', lineHeight: 1.5, color: '#374151',
                            }}>
                              {improvement.rationale.map((b, i) => (
                                <li key={i} style={{ marginBottom: 'var(--workspace-space-4)' }}>{b}</li>
                              ))}
                            </ul>
                          </div>
                        )}
                        <div style={{
                          display: 'flex', gap: 'var(--workspace-space-8)', marginTop: 'var(--workspace-space-12)', justifyContent: 'flex-end',
                        }}>
                          <button
                            type="button"
                            onClick={rejectImprovement}
                            style={{
                              padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontWeight: 500,
                              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                              background: 'white', color: '#374151', cursor: 'pointer',
                            }}
                          >
                            Discard
                          </button>
                          <button
                            type="button"
                            onClick={acceptImprovement}
                            style={{
                              padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontWeight: 500,
                              border: '1px solid #4f46e5', borderRadius: 'var(--workspace-radius-small)',
                              background: '#4f46e5', color: 'white', cursor: 'pointer',
                            }}
                          >
                            Use this prompt
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
                )}
              </div>
            )}

            {(task.name === 'Formatter' || task.name === 'Format') && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-12)' }}>
                {/* Saved formatter picker */}
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    Use Saved Formatter
                  </label>
                  <button
                    onClick={() => setShowFormatterPicker(true)}
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                      border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                      color: savedFormatterUuid ? '#374151' : '#6b7280',
                      cursor: 'pointer', textAlign: 'left', display: 'flex',
                      alignItems: 'center', justifyContent: 'space-between',
                    }}
                  >
                    <span>{savedFormatterUuid && getTextValue('name') ? getTextValue('name') : 'Browse formatters...'}</span>
                    <ChevronDown style={{ width: 14, height: 14, color: '#526071', flexShrink: 0 }} />
                  </button>
                  {showFormatterPicker && (
                    <ItemPickerModal
                      kind="formatter"
                      currentId={savedFormatterUuid || undefined}
                      onSelect={handleSelectSavedFormatter}
                      onClose={() => setShowFormatterPicker(false)}
                      inline
                    />
                  )}
                </div>
                {savedFormatterUuid ? (
                <div>
                  <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-6)', gap: 'var(--workspace-space-8)' }}>
                    <label style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
                      Format Template
                    </label>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)' }}>
                      <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                        From saved formatter, edit in the Library
                      </span>
                      <button
                        type="button"
                        onClick={handleUnlinkSavedFormatter}
                        disabled={linkedSavedLoading}
                        title={linkedSavedLoading
                          ? 'Loading the saved formatter…'
                          : 'Unlink this saved formatter and keep an editable copy of its template'}
                        style={{
                          fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-2) var(--workspace-space-8)", border: "1px solid var(--workspace-border)",
                          borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff', color: '#374151',
                          cursor: 'pointer', fontFamily: 'inherit',
                        }}
                      >
                        Unlink
                      </button>
                    </div>
                  </div>
                  <div style={{
                    padding: "var(--workspace-space-12) var(--workspace-space-12)", border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                    backgroundColor: '#f9fafb', fontSize: 'var(--workspace-font-control)', color: '#374151',
                    whiteSpace: 'pre-wrap', lineHeight: 1.5, minHeight: 38,
                  }}>
                    {linkedSavedLoading
                      ? <span style={{ color: '#526071' }}>Loading formatter…</span>
                      : linkedSavedBody || <span style={{ color: '#526071' }}>This saved formatter has no content yet.</span>}
                  </div>
                </div>
                ) : (
                <div>
                  <label style={{
                    display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)',
                  }}>
                    Format Template
                  </label>
                  {!getTextValue('format_template') && !getTextValue('prompt') && <div className="workflow-starters" role="group" aria-label="Format starters">
                    <span>Start with</span>
                    {[
                      ['Markdown', 'Format the input as a readable Markdown document. Use headings and lists to preserve its structure. Keep all facts and values; do not add information.'],
                      ['JSON', 'Return only valid JSON. Use the field names and values in the input. Preserve all records. Use null for missing values; do not invent information.'],
                      ['Table', 'Format the input records as a Markdown table. Use the input field names as column headings. Include every record and leave missing cells blank.'],
                    ].map(([label, template]) => <button key={label} type="button" onClick={() => { setTextValue('format_template', template); requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>('textarea[aria-label="Format template"]')?.focus()) }}>{label}</button>)}
                  </div>}
                  <textarea
                    aria-label="Format template"
                    value={getTextValue('format_template') || getTextValue('prompt')}
                    onChange={e => setTextValue('format_template', e.target.value)}
                    placeholder="Enter your format template..."
                    rows={10}
                    style={{
                      width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-12)", fontSize: 'var(--workspace-font-body)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', resize: 'vertical', boxSizing: 'border-box',
                      lineHeight: 1.5,
                    }}
                  />
                </div>
                )}
              </div>
            )}

            {task.name === 'Browser' && (
              <BrowserAutomationDesign taskData={taskData} setTextValue={setTextValue} getTextValue={getTextValue} setTaskData={setTaskData} />
            )}

            {task.name === 'AddWebsite' && (
              <div>
                <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                  URL <span style={{ color: '#b91c1c' }} aria-hidden="true">*</span>
                </label>
                <input
                  aria-label="URL"
                  aria-required="true"
                  aria-invalid={saveError ? true : undefined}
                  type="text"
                  value={getTextValue('url')}
                  onChange={e => setTextValue('url', e.target.value)}
                  placeholder="https://example.com"
                  style={{
                    width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                    fontFamily: 'inherit', border: `1px solid ${saveError ? '#b91c1c' : '#d1d5db'}`, borderRadius: 'var(--workspace-radius-small)',
                    outline: 'none', boxSizing: 'border-box',
                  }}
                />
              </div>
            )}

            {(task.name === 'CreateProject' || task.name === 'InboxDeadlines' || task.name === 'AwardSnapshotPage') && (
              <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                <div role="note" style={{
                  padding: 'var(--workspace-space-12)', marginBottom: 'var(--workspace-space-16)', backgroundColor: '#f0fdfa',
                  border: '1px solid #99f6e4', borderRadius: 'var(--workspace-radius-small)',
                  fontSize: 'var(--workspace-font-control)', color: '#134e4a', lineHeight: 1.5,
                }}>
                  This step changes your workspace when the workflow runs: it {task.name === 'CreateProject' ? 'creates a project and moves the files into it'
                    : task.name === 'InboxDeadlines' ? 'adds items to the project\'s RA inbox' : 'saves a project Page'}. Test Step and validation
                  only describe what it would do. Put an Approval Gate before the workspace steps to review the run once first.
                  {task.name !== 'CreateProject' && ' It works in the project an earlier Create Project step made.'}
                </div>
                {task.name === 'CreateProject' && <>
                  <label htmlFor="create-project-name" style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    Project name
                  </label>
                  <input
                    id="create-project-name"
                    value={getTextValue('name_template') || '{document}'}
                    onChange={e => setTextValue('name_template', e.target.value)}
                    maxLength={120}
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#6b7280', marginTop: 'var(--workspace-space-4)' }}>
                    {'{document}'} is the file's name without its extension, e.g. “Intake — {'{document}'}”.
                  </div>
                </>}
              </div>
            )}

            {task.name === 'WebSearch' && (
              <div>
                {webSearchEnabled === false && (
                  <div role="status" style={{
                    padding: 'var(--workspace-space-12)', marginBottom: 'var(--workspace-space-16)', backgroundColor: '#fffbeb',
                    border: '1px solid #fde68a', borderRadius: 'var(--workspace-radius-small)',
                    fontSize: 'var(--workspace-font-control)', color: '#92400e', lineHeight: 1.5,
                  }}>
                    Web search isn't set up on this deployment, so this step will stop the run. An administrator can
                    choose a provider in System Config.
                  </div>
                )}
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    Search for <span style={{ color: '#dc2626' }} aria-hidden="true">*</span>
                  </label>
                  <textarea
                    aria-label="Web search query"
                    aria-required="true"
                    aria-invalid={saveError ? true : undefined}
                    value={getTextValue('query')}
                    onChange={e => setTextValue('query', e.target.value)}
                    placeholder="e.g., {{ inputs.output }} proposal page limit"
                    rows={3}
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: `1px solid ${saveError ? '#dc2626' : 'var(--workspace-border)'}`, borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', resize: 'vertical', boxSizing: 'border-box', lineHeight: 1.5,
                    }}
                  />
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#6b7280', marginTop: 'var(--workspace-space-4)' }}>
                    Supports {'{{ inputs.output }}'} to search with the previous step's output, e.g. the sponsor an
                    earlier step extracted. The search goes to a third-party provider: search for the public rule, not
                    names, award numbers or figures from your documents.
                  </div>
                </div>
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    Results
                  </label>
                  <input
                    aria-label="Web search results"
                    type="number"
                    min={1}
                    max={10}
                    value={getTextValue('max_results') || '5'}
                    onChange={e => setTextValue('max_results', e.target.value)}
                    style={{
                      width: 80, padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                </div>
              </div>
            )}

            {task.name === 'AddDocument' && (
              <div className="validation-details">
                <strong>Document source</strong>
                <p style={{ fontSize: 13, color: '#526071' }}>{inputOverride && overrideInput.selectedDocUuid ? `Pinned document: ${pinnedDocumentTitle || selectedDocNames[overrideInput.selectedDocUuid] || fixedDocuments.find(doc => doc.uuid === overrideInput.selectedDocUuid)?.title || 'Selected document'}` : `Using the step’s input: ${stepInputSummary}`}</p>
                <button type="button" className="validation-primary" disabled={!canManage} onClick={() => setDocumentPickerOpen(true)}>Choose document</button>
                {inputOverride && <button type="button" disabled={!canManage} onClick={() => { setInputOverride(false); setTaskData(prev => ({ ...prev, ...inputValuePatch(stepInput) })) }} style={{ marginLeft: 12, padding: 10, background: '#fff', border: '1px solid #dce1e7', borderRadius: 8 }}>Use step input</button>}
                <p style={{ fontSize: 12, color: '#526071' }}>A pinned document is used by this task on every run. Other tasks keep their current input. Save changes to apply your selection.</p>
              </div>
            )}

            {task.name === 'DescribeImage' && (
              <div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Image URL
                  </label>
                  <input
                    aria-label="Image URL"
                    type="text"
                    value={getTextValue('image_url')}
                    onChange={e => setTextValue('image_url', e.target.value)}
                    placeholder="https://example.com/image.png"
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                </div>
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Description Prompt
                  </label>
                  <textarea
                    aria-label="Description prompt"
                    value={getTextValue('prompt')}
                    onChange={e => setTextValue('prompt', e.target.value)}
                    placeholder="Describe this image in detail."
                    rows={4}
                    style={{
                      width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-12)", fontSize: 'var(--workspace-font-body)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', resize: 'vertical', boxSizing: 'border-box', lineHeight: 1.5,
                    }}
                  />
                </div>
              </div>
            )}

            {task.name === 'CodeNode' && (
              <div>
                <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                  Python Code
                </label>
                <textarea
                  aria-label="Python code"
                  value={getTextValue('code')}
                  onChange={e => setTextValue('code', e.target.value)}
                  placeholder={'# Input data is available as `data`\n# Set `result` to your output\n\nresult = str(data).upper()'}
                  rows={12}
                  style={{
                    width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                    fontFamily: 'monospace', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                    outline: 'none', resize: 'vertical', boxSizing: 'border-box', lineHeight: 1.5,
                  }}
                />
                <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)' }}>
                  The input from the previous step is available as <code style={{ backgroundColor: '#f3f4f6', padding: "1px var(--workspace-space-4)", borderRadius: 3 }}>data</code>.
                  Set the <code style={{ backgroundColor: '#f3f4f6', padding: "1px var(--workspace-space-4)", borderRadius: 3 }}>result</code> variable to produce output.
                  Available modules: json, re, math, datetime.
                </div>
              </div>
            )}

            {task.name === 'CrawlerNode' && (
              <div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Starting URL
                  </label>
                  <input
                    aria-label="Starting URL"
                    type="text"
                    value={getTextValue('start_url')}
                    onChange={e => setTextValue('start_url', e.target.value)}
                    placeholder="https://example.com"
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                </div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Max Pages
                  </label>
                  <input
                    aria-label="Maximum pages"
                    type="number"
                    value={getTextValue('max_pages') || '5'}
                    onChange={e => setTextValue('max_pages', e.target.value)}
                    min={1}
                    max={50}
                    style={{
                      width: 100, padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                </div>
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Allowed Domains
                  </label>
                  <input
                    aria-label="Allowed domains"
                    type="text"
                    value={getTextValue('allowed_domains')}
                    onChange={e => setTextValue('allowed_domains', e.target.value)}
                    placeholder="example.com, example.com/section"
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-4)' }}>
                    Comma-separated list. Include a path (e.g. example.com/docs) to limit
                    the crawl to that section. Defaults to the starting URL's domain.
                  </div>
                </div>
              </div>
            )}

            {task.name === 'ResearchNode' && (
              <div>
                <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                  Analysis Question / Topic
                </label>
                <textarea
                  aria-label="Analysis question or topic"
                  value={getTextValue('question')}
                  onChange={e => setTextValue('question', e.target.value)}
                  placeholder="e.g., What are the main themes and conclusions in this data?"
                  rows={6}
                  style={{
                    width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-12)", fontSize: 'var(--workspace-font-body)',
                    fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                    outline: 'none', resize: 'vertical', boxSizing: 'border-box', lineHeight: 1.5,
                  }}
                />
              </div>
            )}

            {task.name === 'KnowledgeBaseQuery' && (
              <div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    Knowledge Bases
                  </label>
                  {importNote && <ImportNote text={importNote} />}
                  {knowledgeBasesLoaded && knowledgeBases.length === 0 && kbQueryKbs.length === 0 ? (
                    <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                      No knowledge bases are available to you yet. Create one under Knowledge, or adopt one from the catalog.
                    </div>
                  ) : (
                    <div style={{
                      display: 'flex', flexDirection: 'column', gap: 2, maxHeight: 200, overflowY: 'auto',
                      border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
                      padding: 'var(--workspace-space-6) var(--workspace-space-12)', backgroundColor: '#fff',
                    }}>
                      {knowledgeBases.map(kb => (
                        <label key={kb.uuid} style={{
                          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-control)',
                          color: '#374151', padding: '3px 0', cursor: 'pointer',
                        }}>
                          <input
                            type="checkbox"
                            aria-label={`Search ${kb.title}`}
                            checked={kbQueryKbs.includes(kb.uuid)}
                            onChange={() => toggleKbQueryKb(kb.uuid)}
                          />
                          <span>{kb.title}{kb.status !== 'ready' ? ` (${kb.status})` : ''}</span>
                        </label>
                      ))}
                      {/* A selected base that was deleted or unshared has no row
                          of its own, yet the step still searches it. */}
                      {knowledgeBasesLoaded && kbQueryKbs.filter(u => !knowledgeBases.some(kb => kb.uuid === u)).map(uuid => (
                        <label key={uuid} style={{
                          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-control)',
                          color: '#b91c1c', padding: '3px 0', cursor: 'pointer',
                        }}>
                          <input
                            type="checkbox"
                            aria-label="Stop searching an unavailable knowledge base"
                            checked
                            onChange={() => toggleKbQueryKb(uuid)}
                          />
                          <span>Unavailable knowledge base (deleted or no longer shared) — untick to remove</span>
                        </label>
                      ))}
                    </div>
                  )}
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#6b7280', marginTop: 'var(--workspace-space-4)' }}>
                    Pick one or more. Each is searched with every query below; the passages are merged
                    and labelled by knowledge base.
                  </div>
                </div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    Return
                  </label>
                  <div style={{ position: 'relative' }}>
                    <select
                      aria-label="Return type"
                      value={getTextValue('mode') || 'passages'}
                      onChange={e => setTextValue('mode', e.target.value)}
                      style={{
                        width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                        color: '#374151', appearance: 'none', paddingRight: 'var(--workspace-space-32)',
                      }}
                    >
                      <option value="answer">Synthesized answer: LLM answers the question, with citations</option>
                      <option value="passages">Matching passages: raw retrieved chunks for the next step</option>
                      <option value="augment">Previous output + passages: keep the prior step's output and append the passages</option>
                    </select>
                    <ChevronDown style={{
                      position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)',
                      width: 14, height: 14, color: '#526071', pointerEvents: 'none',
                    }} />
                  </div>
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-4)' }}>
                    Use passages when a later step needs the raw evidence (extraction, form filling);
                    use a synthesized answer when this step should resolve the question itself.
                  </div>
                </div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                    {(getTextValue('mode') || 'passages') === 'answer' ? 'Questions · one per line' : 'Retrieval queries · one per line'}
                  </label>
                  <textarea
                    aria-label="Search query"
                    value={kbQueryQueries}
                    onChange={e => setKbQueryQueries(e.target.value)}
                    placeholder={'cost sharing or matching requirements\nindirect cost rate limitation and waiver'}
                    rows={3}
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', resize: 'vertical', boxSizing: 'border-box', lineHeight: 1.5,
                    }}
                  />
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#6b7280', marginTop: 'var(--workspace-space-4)' }}>
                    Short and one topic each; every line runs as its own search. Supports{' '}
                    {'{{ inputs.output }}'} to query with the previous step's output, e.g. the sponsor
                    name an earlier step extracted; a long rendered value is condensed before searching
                    rather than cut off.
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 'var(--workspace-space-16)' }}>
                  <div>
                    <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                      Results to retrieve
                    </label>
                    <input
                      aria-label="Results to retrieve"
                      type="number"
                      min={1}
                      max={20}
                      value={getTextValue('k') || '8'}
                      onChange={e => setTextValue('k', e.target.value)}
                      style={{
                        width: 80, padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                        fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                        outline: 'none', boxSizing: 'border-box',
                      }}
                    />
                  </div>
                  <div>
                    <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                      Minimum relevance
                    </label>
                    <input
                      aria-label="Minimum relevance"
                      type="number"
                      min={0}
                      max={1}
                      step={0.05}
                      value={getTextValue('min_similarity') || '0'}
                      onChange={e => setTextValue('min_similarity', e.target.value)}
                      style={{
                        width: 80, padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                        fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                        outline: 'none', boxSizing: 'border-box',
                      }}
                    />
                    <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-4)' }}>
                      Drop passages below this similarity (0–1; 0 keeps all).
                    </div>
                  </div>
                </div>
              </div>
            )}

            {task.name === 'APINode' && (
              <div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    URL
                  </label>
                  <input
                    aria-label="URL"
                    type="text"
                    value={getTextValue('url')}
                    onChange={e => setTextValue('url', e.target.value)}
                    placeholder="https://api.example.com/endpoint"
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                  <p style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)', lineHeight: 1.5 }}>
                    Insert the previous step's output with <code style={{ color: '#4b5563', fontFamily: 'monospace', background: '#f3f4f6', padding: "1px var(--workspace-space-4)", borderRadius: 'var(--workspace-radius-small)' }}>{'{{ inputs.output }}'}</code>, e.g.
                    {' '}<code style={{ color: '#4b5563', fontFamily: 'monospace', background: '#f3f4f6', padding: "1px var(--workspace-space-4)", borderRadius: 'var(--workspace-radius-small)' }}>{'.../records/{{ inputs.output.id }}'}</code>. Works in URL, Headers, and Request Body.
                  </p>
                </div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    HTTP Method
                  </label>
                  <div style={{ position: 'relative' }}>
                    <select
                      aria-label="HTTP method"
                      value={getTextValue('method') || 'GET'}
                      onChange={e => setTextValue('method', e.target.value)}
                      style={{
                        width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                        color: '#374151', appearance: 'none', paddingRight: 'var(--workspace-space-32)',
                      }}
                    >
                      <option value="GET">GET</option>
                      <option value="POST">POST</option>
                      <option value="PUT">PUT</option>
                      <option value="PATCH">PATCH</option>
                      <option value="DELETE">DELETE</option>
                    </select>
                    <ChevronDown style={{
                      position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)',
                      width: 14, height: 14, color: '#526071', pointerEvents: 'none',
                    }} />
                  </div>
                </div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Authentication
                  </label>
                  <div style={{ position: 'relative', marginBottom: 'var(--workspace-space-8)' }}>
                    <select
                      aria-label="Authentication"
                      value={(getTextValue('auth_strategy') || 'none')}
                      onChange={e => {
                        const strategy = e.target.value
                        setTaskData(prev => ({
                          ...prev,
                          auth_strategy: strategy,
                          ...(strategy === 'none' ? { credential_id: '' } : {}),
                        }))
                      }}
                      style={{
                        width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                        color: '#374151', appearance: 'none', paddingRight: 'var(--workspace-space-32)',
                      }}
                    >
                      <option value="none">None / inline headers</option>
                      <option value="static_header">Static header (from credentials)</option>
                      <option value="oauth_client_credentials">OAuth client_credentials (JWT)</option>
                    </select>
                    <ChevronDown style={{
                      position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)',
                      width: 14, height: 14, color: '#526071', pointerEvents: 'none',
                    }} />
                  </div>
                  {getTextValue('auth_strategy') && getTextValue('auth_strategy') !== 'none' && (() => {
                    const strategy = getTextValue('auth_strategy') as CredentialType
                    const matching = (credentials || []).filter(c => c.type === strategy)
                    return (
                      <div>
                        <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', alignItems: 'stretch' }}>
                          <div style={{ position: 'relative', flex: 1, minWidth: 0 }}>
                            <select
                              aria-label="Credential"
                              disabled={credentialsLoading || !!credentialError}
                              value={getTextValue('credential_id') || ''}
                              onChange={e => setTextValue('credential_id', e.target.value)}
                              style={{
                                width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                                color: '#374151', appearance: 'none', paddingRight: 'var(--workspace-space-32)',
                              }}
                            >
                              <option value="">{credentialsLoading ? 'Loading credentials…' : credentialError ? 'Credentials unavailable' : 'Select a credential…'}</option>
                              {getTextValue('credential_id') && !matching.some(c => c.id === getTextValue('credential_id')) && <option value={getTextValue('credential_id')}>Configured connection unavailable</option>}
                              {matching.map(c => (
                                <option key={c.id} value={c.id}>{c.name}</option>
                              ))}
                            </select>
                            <ChevronDown style={{
                              position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)',
                              width: 14, height: 14, color: '#526071', pointerEvents: 'none',
                            }} />
                          </div>
                          <button
                            type="button"
                            onClick={() => setCredentialModalOpen(true)}
                            title="Create a new credential for this API"
                            style={{
                              display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                              padding: "0 var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontWeight: 500,
                              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                              background: '#fff', color: '#374151', cursor: 'pointer',
                              whiteSpace: 'nowrap',
                            }}
                          >
                            <Plus style={{ width: 14, height: 14 }} />
                            New
                          </button>
                        </div>
                        {credentialError && <p role="alert" className="mt-2 text-sm text-red-800">{credentialError} <button type="button" onClick={reloadCredentials} className="underline">Retry credentials</button></p>}
                        {!credentialsLoading && !credentialError && getTextValue('credential_id') && !matching.some(c => c.id === getTextValue('credential_id')) && <p role="alert" className="mt-2 text-sm text-red-800">This workflow references a connection that is unavailable to your account or no longer exists. Ask the integration maintainer to restore access or choose a replacement before running it.</p>}
                        {!credentialError && credentials && matching.length === 0 && (
                          <p style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)' }}>
                            No matching credentials yet. Click <strong>New</strong> to create one.
                          </p>
                        )}
                      </div>
                    )
                  })()}
                  <CredentialQuickCreateModal
                    open={credentialModalOpen}
                    initialType={(getTextValue('auth_strategy') as CredentialType) || 'static_header'}
                    onClose={() => setCredentialModalOpen(false)}
                    onCreated={async (cred) => {
                      setCredentialModalOpen(false)
                      await reloadCredentials()
                      setTextValue('credential_id', cred.id)
                    }}
                  />
                </div>
                <details className="validation-details" open={!!(getTextValue('headers') || getTextValue('body')) || undefined}>
                  <summary>Headers &amp; request body · optional</summary>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Headers (JSON)
                  </label>
                  <textarea
                    aria-label="Headers JSON"
                    value={getTextValue('headers')}
                    onChange={e => setTextValue('headers', e.target.value)}
                    placeholder={'{"Content-Type": "application/json"}'}
                    rows={3}
                    style={{
                      width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'monospace', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', resize: 'vertical', boxSizing: 'border-box', lineHeight: 1.5,
                    }}
                  />
                  <p style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)', lineHeight: 1.5 }}>
                    A JSON Request Body is sent with <code style={{ color: '#4b5563', fontFamily: 'monospace', background: '#f3f4f6', padding: "1px var(--workspace-space-4)", borderRadius: 'var(--workspace-radius-small)' }}>Content-Type: application/json</code> automatically. Add it here only to override.
                  </p>
                </div>
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Request Body
                  </label>
                  <textarea
                    aria-label="Request body"
                    value={getTextValue('body')}
                    onChange={e => setTextValue('body', e.target.value)}
                    placeholder={'{"records": {{ inputs.output }}}'}
                    rows={4}
                    style={{
                      width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'monospace', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', resize: 'vertical', boxSizing: 'border-box', lineHeight: 1.5,
                    }}
                  />
                  <p style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)', lineHeight: 1.5 }}>
                    Wrap the previous step's output with <code style={{ color: '#4b5563', fontFamily: 'monospace', background: '#f3f4f6', padding: "1px var(--workspace-space-4)", borderRadius: 'var(--workspace-radius-small)' }}>{'{{ inputs.output }}'}</code>, and it's inserted as JSON, so
                    {' '}<code style={{ color: '#4b5563', fontFamily: 'monospace', background: '#f3f4f6', padding: "1px var(--workspace-space-4)", borderRadius: 'var(--workspace-radius-small)' }}>{'{"records": {{ inputs.output }}}'}</code> stays valid. Don't add your own quotes around it.
                    {' '}Leave this blank on a POST/PUT/PATCH and the upstream output is sent as the body automatically.
                  </p>
                </div>
                </details>
              </div>
            )}

            {task.name === 'DocumentRenderer' && (
              <div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Output Format
                  </label>
                  <div style={{ position: 'relative' }}>
                    <select
                      aria-label="Output format"
                      value={getTextValue('format') || 'md'}
                      onChange={e => setTextValue('format', e.target.value)}
                      style={{
                        width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                        color: '#374151', appearance: 'none', paddingRight: 'var(--workspace-space-32)',
                      }}
                    >
                      <option value="pdf">PDF (.pdf)</option>
                      <option value="docx">Word (.docx)</option>
                      <option value="md">Markdown (.md)</option>
                      <option value="txt">Plain Text (.txt)</option>
                    </select>
                    <ChevronDown style={{
                      position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)',
                      width: 14, height: 14, color: '#526071', pointerEvents: 'none',
                    }} />
                  </div>
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)' }}>
                    PDF and Word render the previous step&apos;s markdown as a formatted document (headings, lists, tables);
                    structured output becomes a table. Markdown and plain text save the text as-is.
                  </div>
                </div>
                {(getTextValue('format') || 'md') === 'pdf' && (
                  <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                    <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                      Document title <span style={{ fontWeight: 400, color: '#526071' }}>(optional — defaults to the filename)</span>
                    </label>
                    <input
                      aria-label="Document title"
                      type="text"
                      value={getTextValue('title')}
                      onChange={e => setTextValue('title', e.target.value)}
                      placeholder="Award Summary"
                      style={{
                        width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                        fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                        outline: 'none', boxSizing: 'border-box',
                      }}
                    />
                  </div>
                )}
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Filename
                  </label>
                  <input
                    aria-label="Filename"
                    type="text"
                    value={getTextValue('filename') || 'output'}
                    onChange={e => setTextValue('filename', e.target.value)}
                    placeholder="output"
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                </div>
              </div>
            )}

            {task.name === 'FormFiller' && (
              <div>
                <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                  Template
                </label>
                <div role="radiogroup" aria-label="Template source" style={{ display: 'flex', gap: 'var(--workspace-space-6)', marginBottom: 'var(--workspace-space-12)' }}>
                  {([['text', 'Text template'], ['pdf', 'Fillable PDF form']] as const).map(([v, label]) => {
                    const active = (getTextValue('template_source') || 'text') === v
                    return (
                      <button
                        key={v}
                        type="button"
                        role="radio"
                        aria-checked={active}
                        onClick={() => setTextValue('template_source', v)}
                        style={{
                          padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                          border: `1px solid ${active ? 'var(--highlight-color, #eab308)' : '#d1d5db'}`,
                          borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
                          backgroundColor: active ? '#fefce8' : '#fff', color: '#374151',
                        }}
                      >
                        {label}
                      </button>
                    )
                  })}
                </div>
                {(getTextValue('template_source') || 'text') === 'pdf' ? (
                  <div>
                    <PdfTemplatePicker
                      value={{ uuid: getTextValue('template_document_uuid'), title: getTextValue('template_document_title') }}
                      onChange={doc => setTaskData(prev => ({
                        ...prev,
                        template_document_uuid: doc?.uuid ?? '',
                        template_document_title: doc?.title ?? '',
                      }))}
                    />
                    <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)' }}>
                      The form&apos;s own fields are filled and the step&apos;s output is the filled PDF.
                      Values are copied verbatim from the input; a field the input doesn&apos;t answer is left blank.
                      Every value is checked against the input and listed with its source document and page on the run result.
                    </div>
                  </div>
                ) : (
                  <div>
                    <textarea
                      aria-label="Template"
                      value={getTextValue('template')}
                      onChange={e => setTextValue('template', e.target.value)}
                      placeholder={'Dear {{name}},\n\nThank you for your {{item}}.\n\nBest regards,\n{{sender}}'}
                      rows={10}
                      style={{
                        width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-12)", fontSize: 'var(--workspace-font-body)',
                        fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                        outline: 'none', resize: 'vertical', boxSizing: 'border-box', lineHeight: 1.5,
                      }}
                    />
                    <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)' }}>
                      Use <code style={{ backgroundColor: '#f3f4f6', padding: "1px var(--workspace-space-4)", borderRadius: 3 }}>{'{{placeholder}}'}</code> syntax.
                      Values are copied verbatim from the input and everything outside the placeholders is kept exactly as written.
                      A placeholder the input doesn&apos;t answer is marked <code style={{ backgroundColor: '#f3f4f6', padding: "1px var(--workspace-space-4)", borderRadius: 3 }}>[Not provided: name]</code> in the form and listed in the step&apos;s warning — a &quot;not provided&quot; sentence from the model is treated the same way, never written into the form.
                      Every value is checked against the input and listed with its source document and page on the run result.
                    </div>
                  </div>
                )}
              </div>
            )}

            {task.name === 'DataExport' && (
              <div>
                <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Export Format
                  </label>
                  <div style={{ position: 'relative' }}>
                    <select
                      aria-label="Export format"
                      value={getTextValue('format') || 'json'}
                      onChange={e => setTextValue('format', e.target.value)}
                      style={{
                        width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                        color: '#374151', appearance: 'none', paddingRight: 'var(--workspace-space-32)',
                      }}
                    >
                      <option value="json">JSON (.json)</option>
                      <option value="csv">CSV (.csv)</option>
                    </select>
                    <ChevronDown style={{
                      position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)',
                      width: 14, height: 14, color: '#526071', pointerEvents: 'none',
                    }} />
                  </div>
                </div>
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    Filename
                  </label>
                  <input
                    aria-label="Filename"
                    type="text"
                    value={getTextValue('filename') || 'export'}
                    onChange={e => setTextValue('filename', e.target.value)}
                    placeholder="export"
                    style={{
                      width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                      fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none', boxSizing: 'border-box',
                    }}
                  />
                </div>
              </div>
            )}

            {task.name === 'PackageBuilder' && (
              <div>
                <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                  Package Name
                </label>
                <input
                  aria-label="Package name"
                  type="text"
                  value={getTextValue('package_name') || 'package'}
                  onChange={e => setTextValue('package_name', e.target.value)}
                  placeholder="package"
                  style={{
                    width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                    fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                    outline: 'none', boxSizing: 'border-box',
                  }}
                />
                <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)' }}>
                  Creates a .zip containing output.json and output.txt from the input data.
                </div>
              </div>
            )}

            {task.name === 'Approval' && (() => {
              const assigneeRole = (taskData.assignee_role as string) || 'specific_users'
              const assignedIds = (taskData.assigned_to_user_ids as string[] | undefined) || []
              const slaDays = (taskData.sla_days as number | undefined) ?? 0
              const timeoutAction = (taskData.timeout_action as string) || 'none'
              const escalationIds = (taskData.escalation_user_ids as string[] | undefined) || []

              const toggleAssigned = (uid: string) => {
                const next = assignedIds.includes(uid)
                  ? assignedIds.filter(x => x !== uid)
                  : [...assignedIds, uid]
                setTaskData(prev => ({ ...prev, assigned_to_user_ids: next }))
              }
              const toggleEscalation = (uid: string) => {
                const next = escalationIds.includes(uid)
                  ? escalationIds.filter(x => x !== uid)
                  : [...escalationIds, uid]
                setTaskData(prev => ({ ...prev, escalation_user_ids: next }))
              }

              const memberLabel = (m: { user_id: string; name: string | null; email: string | null; role: string }) =>
                `${m.name || m.user_id}${m.email ? ` (${m.email})` : ''}${m.role !== 'member' ? ` - ${m.role}` : ''}`

              return (
                <div>
                  <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                    <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                      Review instructions
                    </label>
                    <textarea
                      aria-label="Review instructions"
                      value={getTextValue('review_instructions')}
                      onChange={e => setTextValue('review_instructions', e.target.value)}
                      rows={4}
                      placeholder="What should the reviewer check?"
                      style={{
                        width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', resize: 'vertical', boxSizing: 'border-box',
                      }}
                    />
                  </div>

                  <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                    <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                      Who reviews?
                    </label>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-6)' }}>
                      {[
                        { v: 'specific_users', l: 'Specific people' },
                        { v: 'workflow_owner', l: 'Workflow owner' },
                        { v: 'team_admins', l: 'Team admins' },
                      ].map(opt => (
                        <label key={opt.v} style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-control)', color: '#374151', cursor: 'pointer' }}>
                          <input
                            type="radio"
                            name="approval_assignee_role"
                            checked={assigneeRole === opt.v}
                            onChange={() => setTaskData(prev => ({ ...prev, assignee_role: opt.v }))}
                          />
                          {opt.l}
                        </label>
                      ))}
                    </div>
                  </div>

                  {assigneeRole === 'specific_users' && (
                    <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                      <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                        Reviewers
                      </label>
                      {approvalTeamMembers.length === 0 ? (
                        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                          No team members available. Use Workflow owner or Team admins, or add members in Team Settings.
                        </div>
                      ) : (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-6)', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: 'var(--workspace-space-8)', maxHeight: 200, overflowY: 'auto' }}>
                          {approvalTeamMembers.map(m => (
                            <label key={m.user_id} style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-control)', color: '#374151', cursor: 'pointer' }}>
                              <input
                                type="checkbox"
                                checked={assignedIds.includes(m.user_id)}
                                onChange={() => toggleAssigned(m.user_id)}
                              />
                              {memberLabel(m)}
                            </label>
                          ))}
                        </div>
                      )}
                    </div>
                  )}

                  <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                    <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                      Deadline (days)
                    </label>
                    <input
                      aria-label="Deadline in days"
                      type="number"
                      min={0}
                      step={1}
                      value={slaDays}
                      onChange={e => setTaskData(prev => ({ ...prev, sla_days: Number(e.target.value) || 0 }))}
                      style={{
                        width: 120, padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', boxSizing: 'border-box',
                      }}
                    />
                    <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)' }}>
                      0 = no deadline. The timeout action below fires once this many days elapse.
                    </div>
                  </div>

                  <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                    <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                      If the deadline passes
                    </label>
                    <select
                      aria-label="If the deadline passes"
                      value={timeoutAction}
                      onChange={e => setTaskData(prev => ({ ...prev, timeout_action: e.target.value }))}
                      style={{
                        width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', background: '#fff', color: '#374151',
                      }}
                    >
                      <option value="none">Mark expired (workflow stays paused)</option>
                      <option value="approve">Auto-approve and continue</option>
                      <option value="reject">Auto-reject and fail the workflow</option>
                      <option value="escalate">Escalate to additional reviewers</option>
                    </select>
                  </div>

                  {timeoutAction === 'escalate' && (
                    <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
                      <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
                        Escalate to
                      </label>
                      {approvalTeamMembers.length === 0 ? (
                        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>No team members available.</div>
                      ) : (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-6)', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: 'var(--workspace-space-8)', maxHeight: 200, overflowY: 'auto' }}>
                          {approvalTeamMembers.map(m => (
                            <label key={m.user_id} style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-control)', color: '#374151', cursor: 'pointer' }}>
                              <input
                                type="checkbox"
                                checked={escalationIds.includes(m.user_id)}
                                onChange={() => toggleEscalation(m.user_id)}
                              />
                              {memberLabel(m)}
                            </label>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )
            })()}

            {/* Knowledge-base grounding — per task, independent of the step's input */}
            {GROUNDABLE_TASKS.includes(task.name) && (
              <div style={{
                marginTop: 16, border: groundingEnabled ? '2px solid var(--highlight-color, #eab308)' : '1px solid #e5e7eb',
                borderRadius: 8, padding: 12, backgroundColor: '#fff',
              }}>
                {/* Outside the toggle: an import that bound none of the bases
                    leaves grounding off, and the note is what says so. */}
                {importNote && <ImportNote text={importNote} />}
                <label style={{ display: 'flex', alignItems: 'flex-start', gap: 10, cursor: canManage ? 'pointer' : 'default' }}>
                  <input
                    type="checkbox"
                    aria-label="Ground this task in knowledge bases"
                    checked={groundingEnabled}
                    disabled={!canManage}
                    onChange={e => setGroundingEnabled(e.target.checked)}
                    style={{ marginTop: 2 }}
                  />
                  <div>
                    <div style={{ fontSize: 13, fontWeight: 600, color: '#202124', display: 'flex', alignItems: 'center', gap: 6 }}>
                      <Sparkles style={{ width: 14, height: 14, color: '#0ea5e9' }} />
                      Knowledge Bases
                    </div>
                    <div style={{ fontSize: 12, color: '#526071', marginTop: 2 }}>
                      Ground this task in policy and guidance passages retrieved for its own questions.
                      Each base gets its own queries, so a budget task and a red-flags task in the same
                      step read different rules. The passages sit after the step's input as reference material.
                    </div>
                  </div>
                </label>

                {groundingEnabled && (
                  <div style={{ marginTop: 12 }}>
                    <div style={{ fontSize: 11, fontWeight: 600, color: '#526071', marginBottom: 4, textTransform: 'uppercase', letterSpacing: 0.5 }}>
                      Knowledge bases to search
                    </div>
                    {knowledgeBasesLoaded && knowledgeBases.length === 0 ? (
                      <div style={{ fontSize: 12, color: '#526071', marginBottom: 8 }}>
                        No knowledge bases are available to you yet. Create one under Knowledge, or adopt one from the catalog.
                      </div>
                    ) : (
                      <div style={{
                        display: 'flex', flexDirection: 'column', gap: 2, maxHeight: 176, overflowY: 'auto',
                        border: '1px solid #e5e7eb', borderRadius: 6, padding: '6px 8px',
                      }}>
                        {knowledgeBases.map(kb => (
                          <label key={kb.uuid} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, color: '#374151', padding: '3px 0', cursor: canManage ? 'pointer' : 'default' }}>
                            <input
                              type="checkbox"
                              aria-label={`Search ${kb.title}`}
                              checked={groundingTargets.some(t => t.kb_uuid === kb.uuid)}
                              disabled={!canManage}
                              onChange={() => toggleGroundingKb(kb.uuid)}
                            />
                            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                              {kb.title}{kb.status !== 'ready' ? ` (${kb.status})` : ''}
                            </span>
                          </label>
                        ))}
                      </div>
                    )}

                    {groundingTargets.map(target => {
                      const kb = knowledgeBases.find(k => k.uuid === target.kb_uuid)
                      // Deleted or no longer shared: it has no row in the list
                      // above, so this card is the only place to remove it.
                      const missing = !kb && knowledgeBasesLoaded
                      const title = kb?.title || (missing ? 'an unavailable knowledge base' : target.kb_uuid)
                      const busy = suggestingFor === target.kb_uuid
                      return (
                        <div key={target.kb_uuid} style={{
                          marginTop: 10, border: `1px solid ${missing ? '#fca5a5' : '#e5e7eb'}`, borderRadius: 6,
                          padding: '8px 10px', backgroundColor: missing ? '#fef2f2' : '#f9fafb',
                        }}>
                          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 4 }}>
                            <div style={{ fontSize: 12, fontWeight: 600, color: '#374151', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                              Queries for {title}
                              <span style={{ fontWeight: 400, color: '#526071' }}> · one per line</span>
                            </div>
                            {missing && canManage && (
                              <button
                                type="button"
                                onClick={() => toggleGroundingKb(target.kb_uuid)}
                                title="This knowledge base was deleted or is no longer shared with you; the task fails on it until it is removed."
                                style={{
                                  marginLeft: 'auto', flexShrink: 0, padding: '3px 8px', fontSize: 11, fontWeight: 600,
                                  fontFamily: 'inherit', border: '1px solid #fca5a5', borderRadius: 6,
                                  backgroundColor: '#fff', color: '#b91c1c', cursor: 'pointer',
                                }}
                              >
                                Remove
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => handleSuggestQueries(target.kb_uuid)}
                              disabled={suggestingFor !== null || !canManage}
                              title={`Draft up to three short queries for ${title} from this task's instructions. You can edit them before saving.`}
                              style={{
                                display: 'inline-flex', alignItems: 'center', gap: 4, flexShrink: 0,
                                padding: '3px 8px', fontSize: 11, fontWeight: 600, fontFamily: 'inherit',
                                border: '1px solid #d1d5db', borderRadius: 6, backgroundColor: '#fff',
                                color: '#374151', cursor: busy ? 'wait' : 'pointer',
                                opacity: suggestingFor !== null && !busy ? 0.6 : 1,
                              }}
                            >
                              <Sparkles style={{ width: 12, height: 12 }} />
                              {busy ? 'Suggesting…' : 'Suggest'}
                            </button>
                          </div>
                          <textarea
                            aria-label={`Retrieval queries for ${title}`}
                            value={target.queries}
                            disabled={!canManage}
                            onChange={e => setTargetQueries(target.kb_uuid, e.target.value)}
                            placeholder={'cost sharing or matching requirements\nindirect cost rate limitation and waiver'}
                            rows={3}
                            style={{
                              width: '100%', padding: '8px 12px', fontSize: 12,
                              fontFamily: 'inherit', border: '1px solid #d1d5db', borderRadius: 6,
                              outline: 'none', resize: 'vertical', boxSizing: 'border-box', lineHeight: 1.5,
                              backgroundColor: '#fff',
                            }}
                          />
                          {querySuggestion?.kb_uuid === target.kb_uuid && (
                            <div style={{ marginTop: 8, padding: '8px 12px', backgroundColor: '#f0f9ff', border: '1px solid #bae6fd', borderRadius: 6 }}>
                              <div style={{ fontSize: 12, fontWeight: 600, color: '#0369a1', marginBottom: 6 }}>Suggested queries for {title}</div>
                              <ul style={{ margin: '0 0 8px', paddingLeft: 18, fontSize: 12, color: '#374151', lineHeight: 1.5 }}>
                                {querySuggestion.suggestion.queries.map((q, i) => (
                                  <li key={i}>
                                    <span style={{ fontFamily: 'monospace' }}>{q}</span>
                                    {querySuggestion.suggestion.rationale[i] && (
                                      <span style={{ color: '#526071' }}> — {querySuggestion.suggestion.rationale[i]}</span>
                                    )}
                                  </li>
                                ))}
                              </ul>
                              <div style={{ display: 'flex', gap: 8 }}>
                                <button
                                  type="button"
                                  onClick={acceptQuerySuggestion}
                                  style={{
                                    padding: '4px 10px', fontSize: 12, fontWeight: 600, fontFamily: 'inherit',
                                    border: 'none', borderRadius: 6, backgroundColor: '#0369a1', color: '#fff', cursor: 'pointer',
                                  }}
                                >
                                  Use these
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setQuerySuggestion(null)}
                                  style={{
                                    padding: '4px 10px', fontSize: 12, fontWeight: 600, fontFamily: 'inherit',
                                    border: '1px solid #d1d5db', borderRadius: 6, backgroundColor: '#fff', color: '#374151', cursor: 'pointer',
                                  }}
                                >
                                  Dismiss
                                </button>
                              </div>
                            </div>
                          )}
                        </div>
                      )
                    })}

                    <div style={{ fontSize: 11, color: '#526071', marginTop: 8 }}>
                      Short and one topic each — a query that lists several topics retrieves none of them
                      well. Supports {'{{ inputs.output }}'} to read the previous step's output.
                    </div>
                    {suggestQueriesError && (
                      <div role="alert" style={{ fontSize: 12, color: '#dc2626', marginTop: 6 }}>{suggestQueriesError}</div>
                    )}

                    <button
                      type="button"
                      onClick={() => setGroundingAdvanced(a => !a)}
                      aria-expanded={groundingAdvanced}
                      style={{
                        display: 'inline-flex', alignItems: 'center', gap: 4, marginTop: 10, padding: 0,
                        background: 'transparent', border: 'none', cursor: 'pointer',
                        fontSize: 12, fontWeight: 600, color: '#374151', fontFamily: 'inherit',
                      }}
                    >
                      <ChevronRight
                        size={12}
                        style={{ transform: groundingAdvanced ? 'rotate(90deg)' : 'rotate(0deg)', transition: 'transform 0.15s' }}
                      />
                      Advanced
                    </button>
                    {groundingAdvanced && (
                      <div style={{ display: 'flex', gap: 16, marginTop: 8, flexWrap: 'wrap' }}>
                        <div>
                          <div style={{ fontSize: 12, fontWeight: 600, color: '#374151', marginBottom: 4 }}>Passages per base, per query</div>
                          <input
                            aria-label="Passages per knowledge base per query"
                            type="number" min={1} max={20}
                            value={groundingK}
                            disabled={!canManage}
                            onChange={e => setGroundingK(e.target.value)}
                            style={{ width: 80, padding: '6px 10px', fontSize: 12, fontFamily: 'inherit', border: '1px solid #d1d5db', borderRadius: 6, outline: 'none', boxSizing: 'border-box' }}
                          />
                        </div>
                        <div>
                          <div style={{ fontSize: 12, fontWeight: 600, color: '#374151', marginBottom: 4 }}>Total passages</div>
                          <input
                            aria-label="Total passages"
                            type="number" min={1} max={40}
                            value={groundingMax}
                            disabled={!canManage}
                            onChange={e => setGroundingMax(e.target.value)}
                            style={{ width: 80, padding: '6px 10px', fontSize: 12, fontFamily: 'inherit', border: '1px solid #d1d5db', borderRadius: 6, outline: 'none', boxSizing: 'border-box' }}
                          />
                        </div>
                        <div>
                          <div style={{ fontSize: 12, fontWeight: 600, color: '#374151', marginBottom: 4 }}>Minimum relevance</div>
                          <input
                            aria-label="Minimum relevance for grounding"
                            type="number" min={0} max={1} step={0.05}
                            value={groundingMin}
                            disabled={!canManage}
                            onChange={e => setGroundingMin(e.target.value)}
                            style={{ width: 80, padding: '6px 10px', fontSize: 12, fontFamily: 'inherit', border: '1px solid #d1d5db', borderRadius: 6, outline: 'none', boxSizing: 'border-box' }}
                          />
                          <div style={{ fontSize: 11, color: '#526071', marginTop: 4 }}>0 uses each knowledge base's tuned floor.</div>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}

            {/* Model override for LLM tasks (KB Query only calls an LLM in answer mode) */}
            {(LLM_TASKS.includes(task.name)
              || (task.name === 'KnowledgeBaseQuery' && (getTextValue('mode') || 'passages') === 'answer'))
              && models.length > 0 && (
              <details className="validation-details" open={!!taskData.model || !!taskData.max_output_tokens || undefined} style={{ marginTop: 'var(--workspace-space-16)' }}>
                <summary>
                  Model · {String(taskData.model || 'Workflow default')}
                  {typeof taskData.max_output_tokens === 'number' && taskData.max_output_tokens > 0
                    ? ` · ${taskData.max_output_tokens.toLocaleString()} output tokens`
                    : ''}
                </summary>
                <select
                  aria-label="Model override"
                  value={(taskData.model as string) || ''}
                  onChange={e => setTaskData(prev => ({ ...prev, model: e.target.value }))}
                  style={{
                    width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', borderRadius: 'var(--workspace-radius-small)',
                    border: "1px solid var(--workspace-border)", background: '#fff', color: '#374151',
                  }}
                >
                  <option value="">Use workflow default</option>
                  {models.map(m => {
                    const hints = [m.speed, m.tier ? `${m.tier} tier` : ''].filter(Boolean).join(', ')
                    const label = (m.tag || m.name) + (m.external ? ' (External)' : '') + (hints ? ` - ${hints}` : '')
                    return <option key={m.name} value={m.name}>{label}</option>
                  })}
                </select>
                <label
                  htmlFor="task-max-output-tokens"
                  style={{ display: 'block', marginTop: 'var(--workspace-space-12)', fontSize: 'var(--workspace-font-control)', color: '#374151', fontWeight: 600 }}
                >
                  Max output tokens
                </label>
                <input
                  id="task-max-output-tokens"
                  type="number"
                  min={1}
                  step={1024}
                  value={typeof taskData.max_output_tokens === 'number' && taskData.max_output_tokens > 0 ? taskData.max_output_tokens : ''}
                  onChange={e => {
                    const v = parseInt(e.target.value, 10)
                    setTaskData(prev => ({ ...prev, max_output_tokens: Number.isFinite(v) && v > 0 ? v : undefined }))
                  }}
                  placeholder="Model default"
                  style={{
                    width: 160, marginTop: 'var(--workspace-space-6)', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                    borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", boxSizing: 'border-box',
                  }}
                />
                <p style={{ fontSize: 12, color: '#526071', margin: 'var(--workspace-space-6) 0 0' }}>
                  How long this task’s answer may run. Raise it for long, structured output such as an extraction with supporting quotes.
                  It comes out of the room left for input, and is capped at half the model’s context window. Blank uses the model’s setting.
                </p>
              </details>
            )}

            {/* Test result display */}
            {testResult !== null && (
              <div style={{ marginTop: 'var(--workspace-space-16)' }}>
                <div style={{
                  display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', marginBottom: 'var(--workspace-space-8)',
                  fontSize: 'var(--workspace-font-control)', color: testWarning ? '#b45309' : '#15803d', fontWeight: 600,
                }}>
                  {testWarning
                    ? <AlertTriangle style={{ width: 14, height: 14 }} />
                    : <CheckCircle style={{ width: 14, height: 14 }} />}
                  {testWarning ? 'Test Completed with warnings' : 'Test Completed'}
                  <button
                    type="button"
                    onClick={handleDownloadTestResult}
                    // A step can complete having produced nothing —
                    // _format_final_output(None) is "" — and the block above
                    // still renders. Offering a button that writes a 0-byte
                    // file is worse than saying there is nothing to save.
                    disabled={testResult === '' || testResult === undefined}
                    title={
                      testResult === '' || testResult === undefined
                        ? 'This step produced no output'
                        : 'Download this output'
                    }
                    style={{
                      marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                      padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                      border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      backgroundColor: '#fff', color: '#374151',
                      cursor: testResult === '' || testResult === undefined ? 'not-allowed' : 'pointer',
                      opacity: testResult === '' || testResult === undefined ? 0.5 : 1,
                    }}
                  >
                    <Download style={{ width: 13, height: 13 }} />
                    Download
                  </button>
                </div>
                {testedDocTitle && <TestedAgainst title={testedDocTitle} />}
                {testWarning && (
                  <div role="status" style={{
                    display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-8)',
                    border: '1px solid #fde68a', backgroundColor: '#fffbeb', borderRadius: 'var(--workspace-radius-small)',
                    padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', color: '#92400e',
                  }}>
                    <AlertTriangle style={{ width: 14, height: 14, flexShrink: 0, marginTop: 1 }} />
                    <div>{withAdminRemedy(testWarning, user?.is_admin === true)}</div>
                  </div>
                )}
                {!summarizeFilePayload(testResult) && testSrc.summary}
                {(() => {
                  // A file-producing step's test result is the same payload a
                  // run ends with; show the file, not its base64.
                  const file = summarizeFilePayload(testResult)
                  if (file) return <FileOutputCard summary={file} onDownload={handleDownloadTestResult} maxHeight={200} />
                  const traced = testSrc.target
                  if (typeof testResult === 'string' && traced?.format === 'text') {
                    // Sources traced: underline each statement where it is
                    // shown. A JSON reply is shown pretty-printed, so its
                    // statements are placed by path; text by its own spans.
                    if (prettyJson(testResult) !== null) {
                      return (
                        <SourcedJson
                          value={JSON.parse(testResult.trim())}
                          rows={traced.statements}
                          sources={testSrc.sources}
                          showUntraced={testSrc.showUntraced}
                          onOpen={testSrc.open}
                          leafSpan={textLeafSpan}
                          style={{
                            margin: 0, backgroundColor: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 6,
                            padding: 12, fontSize: 12, fontFamily: 'monospace', whiteSpace: 'pre-wrap',
                            maxHeight: 260, overflowY: 'auto', color: '#374151', wordBreak: 'break-word',
                          }}
                        />
                      )
                    }
                    return testSources.length > 0 ? (
                      <CitedMarkdown
                        markdown={testResult}
                        sources={testSources}
                        className="chat-markdown"
                        style={{
                          backgroundColor: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 6,
                          padding: 12, fontSize: 12, lineHeight: 1.6,
                          maxHeight: 260, overflowY: 'auto', color: '#374151', wordBreak: 'break-word',
                        }}
                        sourcing={testSrc.text}
                      />
                    ) : (
                      <CitedMarkdown
                        markdown={testResult}
                        sources={[]}
                        format="text"
                        style={{
                          backgroundColor: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 6,
                          padding: 12, fontSize: 12, fontFamily: 'monospace', whiteSpace: 'pre-wrap',
                          maxHeight: 200, overflowY: 'auto', color: '#374151',
                        }}
                        sourcing={testSrc.text}
                      />
                    )
                  }
                  if (typeof testResult === 'string' && testSources.length > 0) {
                    // Grounded output: render it so its citations become chips
                    // that open the passage — the point of testing the step. A
                    // JSON fragment stays a monospace block, as it is ungrounded.
                    const json = prettyJson(testResult)
                    return json !== null ? (
                      <CitedMarkdown
                        markdown={json}
                        sources={testSources}
                        format="text"
                        style={{
                          backgroundColor: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 6,
                          padding: 12, fontSize: 12, fontFamily: 'monospace', whiteSpace: 'pre-wrap',
                          maxHeight: 260, overflowY: 'auto', color: '#374151', wordBreak: 'break-word',
                        }}
                      />
                    ) : (
                      <CitedMarkdown
                        markdown={testResult}
                        sources={testSources}
                        className="chat-markdown"
                        style={{
                          backgroundColor: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 6,
                          padding: 12, fontSize: 12, lineHeight: 1.6,
                          maxHeight: 260, overflowY: 'auto', color: '#374151', wordBreak: 'break-word',
                        }}
                      />
                    )
                  }
                  return (
                    <div style={{
                      backgroundColor: '#f9fafb', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                      padding: 'var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', fontFamily: 'monospace', whiteSpace: 'pre-wrap',
                      maxHeight: 200, overflowY: 'auto', color: '#374151',
                    }}>
                      {typeof testResult === 'string' ? testResult : JSON.stringify(testResult, null, 2)}
                    </div>
                  )
                })()}
                {testSrc.popover}
                {testFillReport.length > 0 && <FillReportTable fields={testFillReport} />}
                <TracedValuesTable rows={testTraced} />
                {testSources.length > 0 && <WorkflowSourcesPanel sources={testSources} />}
              </div>
            )}

            {testError && (
              <div role="alert" style={{ marginTop: 'var(--workspace-space-16)' }}>
                <div style={{
                  display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  fontSize: 'var(--workspace-font-control)', color: '#b91c1c', fontWeight: 600,
                }}>
                  <XCircle style={{ width: 14, height: 14 }} />
                  {testError}
                </div>
                {testedDocTitle && <TestedAgainst title={testedDocTitle} />}
              </div>
            )}
          </div>

        {/* Post-processing is genuinely per-task: it rewrites this one task's
            output before it joins the step's combined result. */}
        <details className="validation-details" open={postProcessEnabled || undefined}>
          <summary>Post-processing <span style={{ fontWeight: 400 }}>· optional</span></summary>
          <p style={{ fontSize: 12, color: '#526071' }}>Rewrite this task’s output before it joins the step result.</p>
          <label style={{
            display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', cursor: 'pointer', marginBottom: 'var(--workspace-space-12)',
          }}>
            <input
              type="checkbox"
              checked={postProcessEnabled}
              onChange={e => setPostProcessEnabled(e.target.checked)}
            />
            <span style={{ fontSize: 'var(--workspace-font-control)', color: '#374151' }}>Post-process output with a prompt</span>
          </label>

          {postProcessEnabled && (
            <textarea
              aria-label="Post-processing prompt"
              value={postProcessPrompt}
              onChange={e => setPostProcessPrompt(e.target.value)}
              placeholder="e.g., Summarize the extracted data into bullet points"
              rows={6}
              style={{
                width: '100%', padding: "var(--workspace-space-12) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                fontFamily: 'inherit', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                outline: 'none', resize: 'vertical', boxSizing: 'border-box',
                lineHeight: 1.5,
              }}
            />
          )}
        </details>

        {/* Advanced: the escape hatch for a task that genuinely needs a
            different source than the rest of its step. Collapsed by default —
            the step's Input tab is the way to configure input. */}
        <div style={{ borderTop: "1px solid var(--workspace-border)", paddingTop: 'var(--workspace-space-16)', marginTop: 'var(--workspace-space-20)' }}>
          <button
            type="button"
            aria-expanded={showInputOverride}
            aria-controls="task-input-override"
            onClick={() => setShowInputOverride(v => !v)}
            style={{
              display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', background: 'none', border: 'none',
              padding: 0, cursor: 'pointer', fontFamily: 'inherit',
              fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071',
            }}
          >
            {showInputOverride ? <ChevronDown style={{ width: 14, height: 14 }} /> : <ChevronRight style={{ width: 14, height: 14 }} />}
            Advanced
            {inputOverride && (
              <span style={{
                fontSize: 'var(--workspace-font-meta)', fontWeight: 700, letterSpacing: '0.03em',
                padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)', color: '#3730a3', backgroundColor: '#e0e7ff',
              }}>
                OWN INPUT
              </span>
            )}
          </button>

          {showInputOverride && (
            <div id="task-input-override" style={{ marginTop: 'var(--workspace-space-12)' }}>
              <label style={{ display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-8)', cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={inputOverride}
                  disabled={!canManage}
                  onChange={e => { setInputOverride(e.target.checked); if (!e.target.checked) setTaskData(prev => ({ ...prev, ...inputValuePatch(stepInput) })) }}
                  style={{ marginTop: 'var(--workspace-space-2)' }}
                />
                <div>
                  <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
                    Give this task a different input from the rest of the step
                  </div>
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>
                    Rarely needed. Every task in a step normally receives the same input,
                    set once on the step's Input tab{stepInputSummary ? ` — currently ${stepInputSummary}` : ''}.
                  </div>
                </div>
              </label>

              {inputOverride && (
                <div style={{ marginTop: 'var(--workspace-space-12)' }}>
                  <StepInputSources
                    value={overrideInput}
                    onChange={setOverrideInput}
                    workflowId={workflowId}
                    workflowInputConfig={inputCfg}
                    onRefreshWorkflow={onRefreshWorkflow}
                    disabled={!canManage}
                  />
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Test progress bar */}
      {testing && (
        <div role="status" aria-live="polite" style={{
          padding: "var(--workspace-space-12) var(--workspace-space-20)", borderTop: "1px solid var(--workspace-border)", backgroundColor: '#fafafa',
          flexShrink: 0,
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-8)' }}>
            <Loader2 aria-hidden="true" style={{ width: 14, height: 14, color: 'var(--highlight-color, #eab308)', animation: 'spin 1s linear infinite' }} />
            <span style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 500, color: '#374151' }}>{testMessage}</span>
          </div>
          <div style={{
            height: 4, borderRadius: 2, backgroundColor: '#e5e7eb', overflow: 'hidden',
          }}>
            <div style={{
              height: '100%', borderRadius: 2,
              backgroundColor: 'var(--highlight-color, #eab308)',
              width: `${testProgress}%`,
              transition: 'width 0.5s ease',
            }} />
          </div>
        </div>
      )}

      {saveError && (
        <div role="alert" style={{
          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', padding: "var(--workspace-space-8) var(--workspace-space-20)",
          borderTop: "1px solid var(--workspace-border)", fontSize: 'var(--workspace-font-control)', color: '#b91c1c', fontWeight: 600,
        }}>
          <XCircle style={{ width: 14, height: 14, flexShrink: 0 }} />
          {saveError}
        </div>
      )}

      {TEST_STEP_SUPPORTED_TYPES.has(task.name) && testUsesDocument && testInput.candidates.length > 1 && (
        <label style={{
          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', padding: "var(--workspace-space-12) var(--workspace-space-20) 0",
          borderTop: "1px solid var(--workspace-border)", fontSize: 'var(--workspace-font-meta)', color: '#374151', fontWeight: 600,
        }}>
          Test against
          <select
            value={testInput.docUuids[0] ?? ''}
            onChange={e => setTestDocUuid(e.target.value)}
            disabled={testing}
            style={{
              flex: 1, minWidth: 0, padding: "var(--workspace-space-6) var(--workspace-space-8)", fontSize: 'var(--workspace-font-meta)', fontFamily: 'inherit',
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff', color: '#374151',
            }}
          >
            {testInput.candidates.map(uuid => (
              <option key={uuid} value={uuid}>{testDocTitle(uuid)}</option>
            ))}
          </select>
          <span style={{ fontWeight: 400, color: '#526071', whiteSpace: 'nowrap' }}>
            1 of {testInput.candidates.length} documents
          </span>
        </label>
      )}

      {/* Bottom toolbar */}
      <div style={{
        padding: "var(--workspace-space-12) var(--workspace-space-20)", flexShrink: 0, display: 'flex', gap: 'var(--workspace-space-8)',
        borderTop: TEST_STEP_SUPPORTED_TYPES.has(task.name) && testUsesDocument && testInput.candidates.length > 1
          ? undefined : '1px solid #e5e7eb',
      }}>
        {TEST_STEP_SUPPORTED_TYPES.has(task.name) && (
          <button
            onClick={handleTestStep}
            disabled={testDisabled}
            title={testBlockedHint ?? testStepTooltip(testUsesDocument)}
            style={{
              flex: 1, padding: "var(--workspace-space-12) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
              cursor: testDisabled ? 'not-allowed' : 'pointer',
              color: '#374151',
              opacity: testDisabled ? 0.5 : 1,
            }}
          >
            {testing ? 'Testing...' : 'Test Step'}
          </button>
        )}
        {canManage ? (
          <button
            onClick={handleUpdate}
            disabled={saving || promptMissing}
            title={promptMissing ? PROMPT_MISSING_HINT : undefined}
            style={{
              flex: 1, padding: "var(--workspace-space-12) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 700, fontFamily: 'inherit',
              border: 'none', borderRadius: 'var(--workspace-radius-small)',
              backgroundColor: 'var(--highlight-color, #eab308)',
              color: 'var(--highlight-text-color, #000)',
              cursor: saving || promptMissing ? 'not-allowed' : 'pointer',
              opacity: saving || promptMissing ? 0.6 : 1,
            }}
          >
            {saving ? 'Saving…' : isNew ? 'Add task' : 'Save task'}
          </button>
        ) : (
          <div style={{
            flex: 1, padding: "var(--workspace-space-12) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600,
            border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#f9fafb',
            color: '#526071', textAlign: 'center',
          }}>
            View-only — use "Save a copy to {user?.current_team ? 'Team Library' : 'Mine'}" to edit this workflow
          </div>
        )}
      </div>
    </PanelEditorSurface>
  )
}

// ---------------------------------------------------------------------------
// Workflow output card (shown in design canvas during/after run)
// ---------------------------------------------------------------------------

export function WorkflowOutputCard({ status, sessionId, workflowName, currentVersion, running, runElapsed, showDownloadPopup, setShowDownloadPopup }: {
  status: WorkflowStatus | null
  sessionId: string | null
  workflowName?: string
  /** The workflow's current version; a result from another one is labelled and not offered for saving. */
  currentVersion?: number
  running: boolean
  runElapsed: number
  showDownloadPopup: boolean
  setShowDownloadPopup: (v: boolean) => void
}) {
  // Same as the batch card: a share-link recipient authorizes with the token.
  const { openWorkflowShareToken } = useWorkspace()
  const shareToken = openWorkflowShareToken ?? undefined
  const isCompleted = status?.status === 'completed'
  const isError = status?.status === 'error' || status?.status === 'failed'
  const isCanceled = status?.status === 'canceled'
  const isPendingApproval = status?.status === 'pending_approval'
  const isDone = isCompleted || isError || isCanceled
  const runVersion = status?.workflow_version
  const otherVersion = !running && runVersion != null && currentVersion != null && runVersion !== currentVersion

  const [approval, setApproval] = useState<ReviewDetail | null>(null)
  const [approvalComments, setApprovalComments] = useState('')
  const [approvalProcessing, setApprovalProcessing] = useState(false)
  const [approvalError, setApprovalError] = useState<string | null>(null)
  const [approvalLoadError, setApprovalLoadError] = useState<string | null>(null)
  const approvalRequestVersion = useRef(0)
  const approvalDecisionPending = useRef(false)
  const [showSaveToFolder, setShowSaveToFolder] = useState(false)
  const downloadButtonRef = useRef<HTMLButtonElement>(null)
  const { toast } = useToast()
  // Deciding here clears the same queue the nav badge counts.
  const { refresh: refreshReviewCount } = useMyReviewCount()

  const approvalId = isPendingApproval ? status?.approval_request_id : undefined
  const loadApproval = useCallback(() => {
    const version = ++approvalRequestVersion.current
    setApproval(null)
    setApprovalLoadError(null)
    if (!approvalId) return
    getReview(approvalId).then(result => {
      if (version === approvalRequestVersion.current) setApproval(result)
    }).catch(reason => {
      if (version === approvalRequestVersion.current) setApprovalLoadError(reason instanceof Error ? reason.message : 'Unable to load the review.')
    })
  }, [approvalId])
  useEffect(() => {
    const guard = approvalRequestVersion
    setApprovalComments('')
    setApprovalError(null)
    loadApproval()
    return () => { guard.current++ }
  }, [loadApproval])

  const handleApprove = async () => {
    if (!approval || approval.status !== 'pending' || approvalDecisionPending.current) return
    approvalDecisionPending.current = true
    approvalRequestVersion.current++
    const version = approvalRequestVersion.current
    setApprovalProcessing(true)
    setApprovalError(null)
    try {
      await approveReview(approval.uuid, { comments: approvalComments })
      if (version === approvalRequestVersion.current) setApproval({ ...approval, status: 'approved' })
      void refreshReviewCount()
    } catch (e) {
      if (version === approvalRequestVersion.current) setApprovalError(e instanceof Error ? e.message : 'Failed to approve')
    } finally {
      approvalDecisionPending.current = false
      setApprovalProcessing(false)
    }
  }

  const handleReject = async () => {
    if (!approval || approval.status !== 'pending' || approvalDecisionPending.current) return
    approvalDecisionPending.current = true
    approvalRequestVersion.current++
    const version = approvalRequestVersion.current
    setApprovalProcessing(true)
    setApprovalError(null)
    try {
      await rejectReview(approval.uuid, approvalComments)
      if (version === approvalRequestVersion.current) setApproval({ ...approval, status: 'rejected' })
      void refreshReviewCount()
    } catch (e) {
      if (version === approvalRequestVersion.current) setApprovalError(e instanceof Error ? e.message : 'Failed to reject')
    } finally {
      approvalDecisionPending.current = false
      setApprovalProcessing(false)
    }
  }

  const finalOutput = status?.final_output as Record<string, unknown> | null
  const output = finalOutput?.output ?? finalOutput
  // Where each statement of the deliverable came from, once traced.
  const finalSourcing = useSourcing(status?.sourcing, 'final')
  // A file-producing final step (Document Renderer, Data Export, Package
  // Builder) hands back {type: "file_download", data_b64, …}. Rendered through
  // the generic path that is a JSON block of internal fields and base64 shown
  // as the user's result. Show it as a file instead; the server download
  // route already returns the file's own bytes for this payload whatever
  // format is asked for, so one direct link replaces the format picker.
  const fileSummary = summarizeFilePayload(output)
  const fileDownloadHref = fileSummary && sessionId ? downloadResults(sessionId, 'text', { shareToken }) : undefined

  // API nodes attach a redacted snapshot of the request they sent under
  // steps_output[step].request. Surface it so authors can debug what actually
  // went on the wire (malformed body, missing header, etc.).
  const apiRequests = Object.entries((status?.steps_output ?? {}) as Record<string, unknown>)
    .map(([step, val]) => {
      const req = val && typeof val === 'object' ? (val as Record<string, unknown>).request : undefined
      return req && typeof req === 'object' ? { step, req: req as Record<string, unknown> } : null
    })
    .filter((x): x is { step: string; req: Record<string, unknown> } => x !== null)

  const formatApiRequest = (req: Record<string, unknown>): string => {
    const headers = (req.headers ?? {}) as Record<string, unknown>
    const headerLines = Object.entries(headers).map(([k, v]) => `  ${k}: ${String(v)}`).join('\n')
    const body = String(req.body ?? '')
    const bytes = typeof req.body_bytes === 'number' ? req.body_bytes : 0
    return [
      `${String(req.method ?? '')} ${String(req.url ?? '')}`.trim(),
      headerLines ? `Headers:\n${headerLines}` : 'Headers: (none)',
      `Body (${bytes} bytes):`,
      body || '(empty)',
    ].join('\n')
  }

  const { user } = useAuth()
  const isAdmin = user?.is_admin === true
  // Steps can attach a warning under steps_output[step].warning (e.g. a KB
  // query that matched nothing, or a misconfigured lookup). Surface it so a
  // run that "succeeded" on thin context doesn't read as a clean pass.
  const stepWarnings = Object.entries((status?.steps_output ?? {}) as Record<string, unknown>)
    .map(([step, val]) => {
      const warning = val && typeof val === 'object' ? (val as Record<string, unknown>).warning : undefined
      return typeof warning === 'string' && warning ? { step, warning: withAdminRemedy(warning, isAdmin) } : null
    })
    .filter((x): x is { step: string; warning: string } => x !== null)

  const stepWarningsPanel = stepWarnings.length > 0 ? (
    <div style={{ marginTop: 'var(--workspace-space-12)' }}>
      {stepWarnings.map(({ step, warning }) => (
        <div key={step} style={{
          display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-8)',
          border: '1px solid #fde68a', backgroundColor: '#fffbeb', borderRadius: 'var(--workspace-radius-small)',
          padding: "var(--workspace-space-8) var(--workspace-space-12)", marginBottom: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-meta)', color: '#92400e',
        }}>
          <AlertTriangle style={{ width: 14, height: 14, flexShrink: 0, marginTop: 1 }} />
          <div>
            <span style={{ fontWeight: 600 }}>{step}:</span> {warning}
          </div>
        </div>
      ))}
    </div>
  ) : null

  // A Form Filler step attaches steps_output[step].fill_report: every value
  // it wrote, where it came from, and whether it was found in the input.
  const fillReports = Object.entries((status?.steps_output ?? {}) as Record<string, unknown>)
    .map(([step, val]) => {
      const report = val && typeof val === 'object' ? (val as Record<string, unknown>).fill_report : undefined
      return Array.isArray(report) && report.length > 0 ? { step, fields: report as FillReportField[] } : null
    })
    .filter((x): x is { step: string; fields: FillReportField[] } => x !== null)

  const fillReportPanel = fillReports.length > 0 ? (
    <div style={{ marginTop: 'var(--workspace-space-12)' }}>
      {fillReports.map(({ step, fields }) => (
        <details key={step} open style={{
          border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-8) var(--workspace-space-12)", marginBottom: 'var(--workspace-space-8)', backgroundColor: '#fff',
        }}>
          <summary style={{ cursor: 'pointer', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
            Filled values — {step}
          </summary>
          <FillReportTable fields={fields} />
        </details>
      ))}
    </div>
  ) : null

  // An Extraction step attaches steps_output[step].field_sources: the passage
  // each value was traced to, which opens the document there.
  const tracedValues = Object.entries((status?.steps_output ?? {}) as Record<string, unknown>)
    .map(([step, val]) => {
      const entry = val && typeof val === 'object' ? val as Record<string, unknown> : null
      const rows = entry ? tracedValueRows(entry.output, entry.field_sources) : []
      return rows.length > 0 ? { step, rows } : null
    })
    .filter((x): x is { step: string; rows: TracedValueRow[] } => x !== null)

  const tracedValuesPanel = tracedValues.length > 0 ? (
    <div style={{ marginTop: 12 }}>
      {tracedValues.map(({ step, rows }) => (
        <details key={step} open style={{
          border: '1px solid #e5e7eb', borderRadius: 6, padding: '8px 12px', marginBottom: 8, backgroundColor: '#fff',
        }}>
          <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600, color: '#374151' }}>
            Extracted values — {step}
          </summary>
          <TracedValuesTable rows={rows} />
        </details>
      ))}
    </div>
  ) : null

  const apiRequestPanel = apiRequests.length > 0 ? (
    <div style={{ marginTop: 'var(--workspace-space-12)' }}>
      {apiRequests.map(({ step, req }) => (
        <details key={step} style={{
          border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-8) var(--workspace-space-12)",
          marginBottom: 'var(--workspace-space-8)', backgroundColor: '#fff',
        }}>
          <summary style={{ cursor: 'pointer', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
            API request sent: {step}
          </summary>
          <pre style={{
            marginTop: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-meta)', fontFamily: 'monospace', whiteSpace: 'pre-wrap',
            wordBreak: 'break-word', color: '#374151', backgroundColor: '#f9fafb',
            border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: 'var(--workspace-space-12)',
            maxHeight: '40vh', overflow: 'auto',
          }}>
            {formatApiRequest(req)}
          </pre>
          <p style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-6)' }}>
            Sensitive header values are redacted.
          </p>
        </details>
      ))}
    </div>
  ) : null

  const renderOutput = (data: unknown): string => {
    if (data === null || data === undefined) return ''
    let md: string
    if (typeof data === 'string') {
      md = data
    } else if (isFileDownloadPayload(data)) {
      md = `**${fileDownloadSummary(data)}** — use Download to save it.`
    } else {
      try { md = '```json\n' + JSON.stringify(data, null, 2) + '\n```' } catch { md = String(data) }
    }
    return DOMPurify.sanitize(marked.parse(md) as string)
  }

  return (
    <div style={{
      backgroundColor: '#fff', borderRadius: 'var(--ui-radius, 8px)',
      boxShadow: '0 6px 18px rgba(0,0,0,0.05)', padding: 'var(--workspace-space-20)',
      border: isDone
        ? (isError ? '2px solid #fca5a5' : isCanceled ? '2px solid #d1d5db' : '2px solid #86efac')
        : isPendingApproval ? '2px solid #fbbf24'
        : '2px solid #e5e7eb',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-8)', gap: 'var(--workspace-space-8)' }}>
        <div role="status" aria-live="polite" style={{ fontWeight: 600, fontSize: 'var(--workspace-font-body)', color: '#202124' }}>
          {running ? 'Workflow Running' : otherVersion ? `Result from version ${runVersion}` : isCompleted ? 'Output' : isCanceled ? 'Stopped' : isError ? 'Error' : isPendingApproval ? 'Awaiting Approval' : 'View Output'}
        </div>
        {isPendingApproval && status?.approval_request_id && (
          <a
            href={`/reviews/${status.approval_request_id}`}
            style={{ fontSize: 'var(--workspace-font-meta)', color: '#0369a1', textDecoration: 'underline' }}
          >
            Open full review →
          </a>
        )}
      </div>

      {/* Pending approval state */}
      {isPendingApproval && (
        <div>
          {approval ? (
            <>
              {approval.status !== 'pending' ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', fontSize: 'var(--workspace-font-control)', fontWeight: 500,
                  color: approval.status === 'approved' ? '#15803d' : '#991b1b' }}>
                  {approval.status === 'approved'
                    ? <><CheckCircle style={{ width: 16, height: 16 }} /> Approval recorded. Waiting for the workflow status to update.</>
                    : <><XCircle style={{ width: 16, height: 16 }} /> {approval.status === 'rejected' ? 'Rejected' : approval.status === 'expired' ? 'Review expired' : 'Review escalated'}</>
                  }
                </div>
              ) : (
                <>
                  <div style={{ fontSize: 'var(--workspace-font-control)', color: '#374151', marginBottom: 'var(--workspace-space-8)' }}>
                    <span style={{ fontWeight: 500 }}>Step:</span> {approval.step_name}
                  </div>
                  {approval.review_instructions && (
                    <div style={{ fontSize: 'var(--workspace-font-control)', color: '#374151', marginBottom: 'var(--workspace-space-12)',
                      backgroundColor: '#fefce8', border: '1px solid #fde68a',
                      borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-8) var(--workspace-space-12)" }}>
                      {approval.review_instructions}
                    </div>
                  )}
                  {Object.keys(approval.data_for_review).length > 0 && (
                    <div style={{ marginBottom: 'var(--workspace-space-12)' }}>
                      <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', marginBottom: 'var(--workspace-space-4)' }}>Data for Review</div>
                      <div role="region" aria-label="Approval data for review" className="workflow-review-data">
                        <dl>{Object.entries(approval.data_for_review).map(([key, value]) => <div key={key}>
                          <dt>{key.replaceAll('_', ' ')}</dt>
                          <dd>{typeof value === 'string' ? value : <pre>{JSON.stringify(value, null, 2)}</pre>}</dd>
                        </div>)}</dl>
                      </div>
                      <details className="validation-details"><summary>View raw JSON</summary><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', fontSize: 12 }}>{JSON.stringify(approval.data_for_review, null, 2)}</pre></details>
                    </div>
                  )}
                  <div style={{ marginBottom: 'var(--workspace-space-12)' }}>
                    <label style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', display: 'block', marginBottom: 'var(--workspace-space-4)' }}>
                      Comments (optional)
                    </label>
                    <textarea
                      aria-label="Comments"
                      disabled={approvalProcessing}
                      value={approvalComments}
                      onChange={e => setApprovalComments(e.target.value)}
                      rows={2}
                      placeholder="Add reviewer comments..."
                      style={{ width: '100%', fontSize: 'var(--workspace-font-control)', border: "1px solid var(--workspace-border)",
                        borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-6) var(--workspace-space-12)", fontFamily: 'inherit',
                        resize: 'vertical', boxSizing: 'border-box' }}
                    />
                  </div>
                  {approvalError && (
                    <div role="alert" style={{ fontSize: 'var(--workspace-font-meta)', color: '#b91c1c', marginBottom: 'var(--workspace-space-8)' }}>{approvalError}</div>
                  )}
                  <div style={{ display: 'flex', gap: 'var(--workspace-space-8)' }}>
                    <button
                      onClick={handleApprove}
                      disabled={approvalProcessing}
                      style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                        padding: "7px var(--workspace-space-16)", borderRadius: 'var(--workspace-radius-small)', border: 'none',
                        backgroundColor: '#15803d', color: '#fff',
                        fontSize: 'var(--workspace-font-control)', fontWeight: 600, cursor: approvalProcessing ? 'not-allowed' : 'pointer',
                        opacity: approvalProcessing ? 0.6 : 1, fontFamily: 'inherit' }}
                    >
                      <CheckCircle style={{ width: 14, height: 14 }} />
                      Approve
                    </button>
                    <button
                      onClick={handleReject}
                      disabled={approvalProcessing}
                      style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                        padding: "7px var(--workspace-space-16)", borderRadius: 'var(--workspace-radius-small)', border: 'none',
                        backgroundColor: '#b91c1c', color: '#fff',
                        fontSize: 'var(--workspace-font-control)', fontWeight: 600, cursor: approvalProcessing ? 'not-allowed' : 'pointer',
                        opacity: approvalProcessing ? 0.6 : 1, fontFamily: 'inherit' }}
                    >
                      <XCircle style={{ width: 14, height: 14 }} />
                      Reject
                    </button>
                  </div>
                </>
              )}
            </>
          ) : (
            <div style={{ fontSize: 'var(--workspace-font-control)', color: '#59616b' }}>{approvalLoadError ? <><p role="alert">{approvalLoadError}</p><button type="button" onClick={loadApproval} style={{ textDecoration: 'underline' }}>Retry approval details</button></> : 'Loading approval details…'}</div>
          )}
        </div>
      )}

      {/* Running state */}
      {running && (
        <div>
          <div style={{ fontSize: 'var(--workspace-font-control)', color: '#526071', marginBottom: 'var(--workspace-space-4)' }}>
            {status?.current_step_name || 'Preparing...'}
          </div>
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
            {runElapsed}s elapsed
            {status && status.num_steps_total > 0 && (
              <> - Step {status.num_steps_completed + 1} of {status.num_steps_total}</>
            )}
            {runModelLabel(status) && <> - {runModelLabel(status)}</>}
          </div>
          <div style={{
            marginTop: 'var(--workspace-space-8)', height: 4, borderRadius: 2,
            backgroundColor: '#e5e7eb', overflow: 'hidden',
          }}>
            <div style={{
              height: '100%', borderRadius: 2,
              backgroundColor: 'var(--highlight-color, #eab308)',
              width: status && status.num_steps_total > 0
                ? `${(status.num_steps_completed / status.num_steps_total) * 100}%`
                : '10%',
              transition: 'width 0.3s',
              backgroundImage: 'linear-gradient(90deg, transparent, rgba(255,255,255,0.4), transparent)',
              backgroundSize: '200% 100%',
              animation: 'shimmer 1.5s infinite',
            }} />
          </div>
        </div>
      )}

      {otherVersion && isDone && (
        <p role="note" style={{
          margin: '0 0 var(--workspace-space-8)', padding: 'var(--workspace-space-8) var(--workspace-space-12)',
          backgroundColor: '#fffbeb', border: '1px solid #fde68a', borderRadius: 'var(--workspace-radius-small)',
          fontSize: 'var(--workspace-font-control)', color: '#92400e',
        }}>
          This result is from version {runVersion}, before the workflow changed to version {currentVersion}. Run the workflow to see results for the current version.
        </p>
      )}
      {/* Completed */}
      {isCompleted && (
        <div>
          {/* A run that completed with step warnings (fields a Form Filler
              could not fill, an empty input, …) is not a clean pass: say so
              in the header, in amber, before the output and the Download /
              Save buttons that offer it as a finished deliverable. */}
          <div style={{
            display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', marginBottom: 'var(--workspace-space-8)',
            fontSize: 'var(--workspace-font-control)', color: stepWarnings.length > 0 ? '#b45309' : '#15803d', fontWeight: 500,
          }}>
            {stepWarnings.length > 0
              ? <AlertTriangle style={{ width: 16, height: 16 }} />
              : <CheckCircle style={{ width: 16, height: 16 }} />}
            {stepWarnings.length > 0
              ? `Completed with ${stepWarnings.length} warning${stepWarnings.length === 1 ? '' : 's'} — check the output before using it`
              : 'Completed'}
            {runModelLabel(status) && (
              <span style={{ marginLeft: 'auto', color: '#526071', fontWeight: 400, fontSize: 'var(--workspace-font-meta)' }}>
                {runModelLabel(status)}
              </span>
            )}
          </div>
          {!fileSummary && finalSourcing.summary}
          {fileSummary ? (
            <FileOutputCard summary={fileSummary} downloadHref={fileDownloadHref} />
          ) : typeof output === 'string' ? (
            // A citation in the text becomes a chip beside the claim; clicking
            // it shows the knowledge-base passage the claim rests on. A
            // statement traced to a source is underlined, and opens it.
            <CitedMarkdown
              markdown={output}
              sources={status?.retrieved_sources ?? []}
              className="chat-markdown"
              style={{
                backgroundColor: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 6,
                padding: 12, fontSize: 13, lineHeight: 1.6,
                maxHeight: '60vh', overflowY: 'auto', overflowX: 'auto',
                color: '#374151', wordBreak: 'break-word',
              }}
              sourcing={finalSourcing.text}
            />
          ) : (
            <div
              role="region" aria-label="Workflow output" tabIndex={0}
              className="chat-markdown"
              style={{
                backgroundColor: '#f9fafb', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                padding: 'var(--workspace-space-12)', fontSize: 'var(--workspace-font-control)', lineHeight: 1.6,
                maxHeight: '60vh', overflowY: 'auto', overflowX: 'auto',
                color: '#374151', wordBreak: 'break-word',
              }}
              dangerouslySetInnerHTML={{ __html: renderOutput(output) }}
            />
          )}
          {finalSourcing.popover}
          {stepWarningsPanel}
          {fillReportPanel}
          {tracedValuesPanel}
          {apiRequestPanel}
          {!otherVersion && <>
          <div style={{ marginTop: 'var(--workspace-space-12)', display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-8)', alignItems: 'flex-start' }}>
          {fileSummary ? (
            <a
              href={fileDownloadHref}
              download={fileSummary.filename}
              aria-disabled={!fileDownloadHref}
              style={{
                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', padding: "var(--workspace-space-8) var(--workspace-space-16)",
                fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit', textDecoration: 'none',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                backgroundColor: '#fff', cursor: fileDownloadHref ? 'pointer' : 'not-allowed',
                color: '#374151', opacity: fileDownloadHref ? 1 : 0.5,
              }}
            >
              <Download style={{ width: 14, height: 14 }} />
              Download {fileSummary.filename}
            </a>
          ) : (
          <div onKeyDown={event => { if (event.key === 'Escape') { setShowDownloadPopup(false); downloadButtonRef.current?.focus() } }} style={{ minWidth: 0, maxWidth: '100%' }}>
            <button
              ref={downloadButtonRef}
              aria-expanded={showDownloadPopup}
              onClick={() => setShowDownloadPopup(!showDownloadPopup)}
              style={{
                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', padding: "var(--workspace-space-8) var(--workspace-space-16)",
                fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                backgroundColor: '#fff', cursor: 'pointer', color: '#374151',
              }}
            >
              <Download style={{ width: 14, height: 14 }} />
              Download
            </button>
            {showDownloadPopup && sessionId && (
              <div style={{
                maxHeight: '45vh', overflowY: 'auto', marginTop: 'var(--workspace-space-4)',
                backgroundColor: '#fff', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)',
                boxShadow: '0 8px 24px rgba(0,0,0,0.12)', minWidth: 0, width: '100%', maxWidth: 320,
                padding: "var(--workspace-space-4) 0",
              }}>
                {([
                  { fmt: 'json', label: 'JSON', desc: 'Structured data', parseStructured: false },
                  { fmt: 'csv', label: 'CSV', desc: 'Spreadsheet format', parseStructured: false },
                  { fmt: 'csv', label: 'CSV (parse structured)', desc: 'Detect JSON/tables in prompt output', parseStructured: true },
                  { fmt: 'pdf', label: 'PDF', desc: 'Printable report', parseStructured: false },
                  { fmt: 'docx', label: 'Word (.docx)', desc: 'Editable document', parseStructured: false },
                  { fmt: 'markdown', label: 'Markdown', desc: 'Formatted text (.md)', parseStructured: false },
                  { fmt: 'text', label: 'Plain Text', desc: 'Raw text output', parseStructured: false },
                ] as const).map(({ fmt, label, desc, parseStructured }) => (
                  <a
                    key={label}
                    href={downloadResults(sessionId, fmt, { parseStructured, shareToken })}
                    onClick={() => setShowDownloadPopup(false)}
                    style={{
                      display: 'flex', flexDirection: 'column', gap: 1,
                      padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 500,
                      color: '#374151', textDecoration: 'none',
                      transition: 'background-color 0.1s',
                    }}
                    onMouseEnter={e => { e.currentTarget.style.backgroundColor = '#f3f4f6' }}
                    onMouseLeave={e => { e.currentTarget.style.backgroundColor = '#fff' }}
                  >
                    <span>{label}</span>
                    <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', fontWeight: 400 }}>{desc}</span>
                  </a>
                ))}
              </div>
            )}
          </div>
          )}
            {/* A text result (a Form Filler's filled email, a Prompt's
                summary) opens as a draft in the person's own email app. */}
            {!fileSummary && typeof output === 'string' && output.trim() !== '' && (
              <EmailOutputButton text={output} subject={workflowName} />
            )}
            <button
              onClick={() => setShowSaveToFolder(true)}
              disabled={!sessionId}
              style={{
                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', padding: "var(--workspace-space-8) var(--workspace-space-16)",
                fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                backgroundColor: '#fff',
                cursor: sessionId ? 'pointer' : 'not-allowed',
                color: '#374151', opacity: sessionId ? 1 : 0.5,
              }}
            >
              <FolderInput style={{ width: 14, height: 14 }} />
              Save to folder
            </button>
          </div>
          {sessionId && <WorkflowArtifactAction key={sessionId} sessionId={sessionId} />}
          </>}
          {showSaveToFolder && sessionId && (
            <SaveWorkflowOutputDialog
              sessionId={sessionId}
              workflowName={workflowName}
              outputPreview={output}
              onClose={() => setShowSaveToFolder(false)}
              onSaved={() => toast('Saved to folder', 'success')}
            />
          )}
        </div>
      )}

      {/* Error */}
      {isError && (
        <div role="alert" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-control)', color: '#b91c1c', fontWeight: 500 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
            <XCircle style={{ width: 16, height: 16 }} />
            {status?.error || 'Failed'}
          </div>
          {status?.error_payload?.suggested_action === 'convert_to_kb' && (status?.error_payload?.oversize_documents?.length ?? 0) > 0 && (
            <ConvertWorkflowDocsButton
              docs={status.error_payload?.oversize_documents ?? []}
            />
          )}
          {stepWarningsPanel}
          {apiRequestPanel}
        </div>
      )}

      {/* Sources from KB query steps */}
      {(status?.retrieved_sources?.length ?? 0) > 0 && (
        <WorkflowSourcesPanel sources={status?.retrieved_sources ?? []} />
      )}
    </div>
  )
}

export function WorkflowSourcesPanel({ sources }: { sources: WorkflowCitation[] }) {
  const [expanded, setExpanded] = useState(false)
  // Same popover the inline chips open, so the numbered chip here and the
  // numbered citation in the text lead to the same passage.
  const { anchor, openAt, popover } = useCitationPopover(sources)
  return (
    <div style={{ marginTop: 'var(--workspace-space-4)', borderTop: "1px solid var(--workspace-border)", paddingTop: 'var(--workspace-space-8)' }}>
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded(e => !e)}
        style={{
          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)', padding: 0,
          background: 'transparent', border: 'none', cursor: 'pointer',
          fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#374151', fontFamily: 'inherit',
        }}
      >
        <ChevronRight
          size={14}
          style={{ transform: expanded ? 'rotate(90deg)' : 'rotate(0deg)', transition: 'transform 0.15s' }}
        />
        Sources ({sources.length})
      </button>
      {expanded && (
        <div style={{ marginTop: 'var(--workspace-space-8)', display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-6)' }}>
          {sources.map((c, i) => {
            const locator = citationLocator(c)
            const base = locator ? `${c.document_title} · ${locator}` : c.document_title
            // Several knowledge bases in one run: say which one a passage came from.
            const label = c.kb_title ? `${base} — ${c.kb_title}` : base
            const relevance = typeof c.similarity === 'number' ? `${Math.round(c.similarity * 100)}% match` : null
            // A web result opens its page; a knowledge-base passage has no
            // address of its own, so its chip opens the passage instead.
            if (c.url) {
              const tooltip = [relevance, c.content_preview || null].filter(Boolean).join(' - ')
              return (
                <a
                  key={`${c.url}-${i}`} href={c.url} target="_blank" rel="noopener noreferrer" title={tooltip || c.url}
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                    padding: "var(--workspace-space-2) var(--workspace-space-8)", fontSize: 'var(--workspace-font-meta)', fontWeight: 500,
                    backgroundColor: '#f3f4f6', color: '#374151',
                    border: "1px solid var(--workspace-border)", borderRadius: 999,
                    cursor: 'pointer', textDecoration: 'none',
                  }}
                >
                  <Globe size={12} aria-hidden="true" />
                  {label}
                </a>
              )
            }
            const open = anchor?.index === i
            return (
              <button
                type="button"
                key={`${i}:${c.chunk_id ?? ''}`}
                className="kb-cite-chip"
                aria-haspopup="dialog"
                title={[relevance, 'Click to see the passage'].filter(Boolean).join(' — ')}
                aria-expanded={open}
                onClick={e => openAt(i, e.currentTarget)}
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: '2px 8px 2px 3px', fontSize: 'var(--workspace-font-meta)', fontWeight: 500, fontFamily: 'inherit',
                  backgroundColor: open ? '#e0f2fe' : '#f3f4f6', color: open ? '#075985' : '#374151',
                  border: `1px solid ${open ? '#7dd3fc' : 'var(--workspace-border)'}`, borderRadius: 999,
                  cursor: 'pointer', textAlign: 'left',
                }}
              >
                <span style={{
                  display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                  minWidth: 16, height: 16, padding: '0 4px', borderRadius: 999,
                  backgroundColor: open ? '#0369a1' : '#526071', color: '#fff', fontSize: 10, fontWeight: 700,
                }}>
                  {i + 1}
                </span>
                {label}
              </button>
            )
          })}
        </div>
      )}
      {popover}
    </div>
  )
}

function ConvertWorkflowDocsButton({
  docs,
}: { docs: Array<{ uuid: string; title: string; token_count: number }> }) {
  const [converting, setConverting] = useState(false)
  const [convertedKB, setConvertedKB] = useState<{ uuid: string; title: string } | null>(null)
  const { toast } = useToast()

  const handleConvert = async () => {
    setConverting(true)
    try {
      const kb = await convertDocumentsToKB(docs.map(d => d.uuid))
      setConvertedKB({ uuid: kb.uuid, title: kb.title })
      toast(
        `Created Knowledge Base "${kb.title}". Add a Knowledge Base Query step to use it.`,
        'success',
      )
    } catch (e) {
      toast(
        e instanceof Error ? e.message : 'Could not convert documents to a Knowledge Base.',
        'error',
      )
    } finally {
      setConverting(false)
    }
  }

  if (convertedKB) {
    return (
      <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 400, color: '#374151' }}>
        Knowledge Base <strong>{convertedKB.title}</strong> is being built. Edit the workflow:
        replace the oversized document(s) with a <strong>Knowledge Base Query</strong> step
        targeting it.
      </div>
    )
  }

  return (
    <button
      onClick={handleConvert}
      disabled={converting}
      style={{
        alignSelf: 'flex-start',
        display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
        padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
        border: '1px solid #b91c1c', borderRadius: 'var(--workspace-radius-small)',
        backgroundColor: '#b91c1c', color: '#fff',
        cursor: converting ? 'not-allowed' : 'pointer',
        opacity: converting ? 0.6 : 1,
      }}
    >
      {converting ? 'Converting…' : 'Convert to Knowledge Base'}
    </button>
  )
}

// ---------------------------------------------------------------------------
// Batch output card
// ---------------------------------------------------------------------------

export type TestDownloadPlan = {
  kind: 'file' | 'json' | 'text'
  filename: string
  /** Base64 payload for kind 'file'; the text to write otherwise. */
  content: string
  mime: string
}

/** Decide what a Test Step result should be saved as.
 *
 * The result is the return of the engine's _format_final_output, which
 * stringifies everything *except* a {type: "file_download"} payload — that one
 * comes through as an object. So "is it a string?" gets both cases backwards:
 * a genuinely structured result is already JSON text, while the sole non-string
 * is the payload that must not be written as JSON.
 */
export function planTestResultDownload(
  result: unknown, label: string,
): TestDownloadPlan | null {
  if (result === null || result === undefined || result === '') return null

  const safeName =
    (label || 'step').replace(/[^A-Za-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '') || 'step'

  if (typeof result === 'object') {
    const payload = result as Record<string, unknown>
    if (payload.type === 'file_download') {
      return {
        kind: 'file',
        filename: (payload.filename as string) || `${safeName}-test.bin`,
        content: String(payload.data_b64 ?? ''),
        mime: 'application/octet-stream',
      }
    }
    return {
      kind: 'json',
      filename: `${safeName}-test.json`,
      content: JSON.stringify(payload, null, 2),
      mime: 'application/json',
    }
  }

  const text = String(result)
  const looksJson = /^[[{]/.test(text.trimStart()) && (() => {
    try { JSON.parse(text); return true } catch { return false }
  })()
  return {
    kind: looksJson ? 'json' : 'text',
    filename: `${safeName}-test.${looksJson ? 'json' : 'txt'}`,
    content: text,
    mime: looksJson ? 'application/json' : 'text/plain',
  }
}

// Decode a base64 payload to bytes. File-producing steps hand back their
// artifact as data_b64, and writing that string into a Blob would save the
// base64 text rather than the file it encodes.
function base64ToBytes(b64: string): Uint8Array<ArrayBuffer> {
  const binary = atob(b64)
  // Back the view with a concrete ArrayBuffer: since TS 5.7 Uint8Array is
  // generic over its buffer, and only Uint8Array<ArrayBuffer> satisfies
  // BlobPart — a bare `new Uint8Array(n)` widens to ArrayBufferLike.
  const buffer = new ArrayBuffer(binary.length)
  const bytes = new Uint8Array(buffer)
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
  return bytes
}

function BatchOutputCard({ batchId, batchStatus, running, runElapsed }: {
  batchId: string | null
  batchStatus: BatchStatus
  running: boolean
  runElapsed: number
}) {
  // A recipient who reached this workflow through a share link authorizes with
  // the token, not team membership — without it both downloads 404 on a batch
  // they just watched run.
  const { openWorkflowShareToken } = useWorkspace()
  const shareToken = openWorkflowShareToken ?? undefined
  const isCompleted = batchStatus.status === 'completed'
  const isError = batchStatus.status === 'failed'
  const isCanceled = batchStatus.status === 'canceled'
  const [expandedIdx, setExpandedIdx] = useState<number | null>(null)
  const completedCount = batchStatus.items.filter(it => it.status === 'completed').length

  const renderOutput = (data: unknown): string => {
    if (data === null || data === undefined) return ''
    let md: string
    if (typeof data === 'string') {
      md = data
    } else if (isFileDownloadPayload(data)) {
      md = `**${fileDownloadSummary(data)}** — use Download to save it.`
    } else {
      try { md = '```json\n' + JSON.stringify(data, null, 2) + '\n```' } catch { md = String(data) }
    }
    return DOMPurify.sanitize(marked.parse(md) as string)
  }

  return (
    <div style={{
      backgroundColor: '#fff', borderRadius: 'var(--ui-radius, 8px)',
      boxShadow: '0 6px 18px rgba(0,0,0,0.05)', padding: 'var(--workspace-space-20)',
      border: isError ? '2px solid #fca5a5'
        : isCompleted ? '2px solid #86efac'
        : '2px solid #e5e7eb',
    }}>
      <div style={{ fontWeight: 600, fontSize: 'var(--workspace-font-body)', color: '#202124', marginBottom: 'var(--workspace-space-8)' }}>
        {running ? 'Batch Running' : isCompleted ? 'Batch Complete' : isError ? 'Batch Failed' : isCanceled ? 'Batch Stopped' : 'Batch Output'}
      </div>

      {/* Progress summary */}
      <div style={{ fontSize: 'var(--workspace-font-control)', color: '#526071', marginBottom: 'var(--workspace-space-8)' }}>
        {batchStatus.completed} of {batchStatus.total} completed
        {batchStatus.failed > 0 && <span style={{ color: '#b91c1c' }}> ({batchStatus.failed} failed)</span>}
        {(batchStatus.canceled ?? 0) > 0 && (
          <span style={{ color: '#b45309' }}> ({batchStatus.canceled} stopped)</span>
        )}
        {running && <span> - {runElapsed}s elapsed</span>}
      </div>

      {/* Progress bar */}
      <div style={{
        height: 4, borderRadius: 2, backgroundColor: '#e5e7eb',
        overflow: 'hidden', marginBottom: 'var(--workspace-space-12)',
      }}>
        <div style={{
          height: '100%', borderRadius: 2,
          backgroundColor: batchStatus.failed > 0 && !running ? '#fca5a5' : 'var(--highlight-color, #eab308)',
          width: batchStatus.total > 0
            ? `${((batchStatus.completed + batchStatus.failed) / batchStatus.total) * 100}%`
            : '0%',
          transition: 'width 0.3s',
        }} />
      </div>

      {/* Per-document items */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-6)' }}>
        {batchStatus.items.map((item, idx) => {
          const itemDone = item.status === 'completed'
          const itemFailed = item.status === 'error' || item.status === 'failed'
          const itemRunning = item.status === 'running'
          // Without its own state a stopped run falls through to the gray dot
          // used for "queued", so a halted 20-document batch shows 17 identical
          // dots and no way to tell which ones actually ran — which is the
          // question someone asks immediately after pressing STOP.
          const itemCanceled = item.status === 'canceled'
          const isExpanded = expandedIdx === idx

          return (
            <div key={item.session_id} style={{
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', overflow: 'hidden',
            }}>
              <div
                role="button"
                tabIndex={0}
                aria-expanded={isExpanded}
                onClick={() => setExpandedIdx(isExpanded ? null : idx)}
                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setExpandedIdx(isExpanded ? null : idx) } }}
                style={{
                  display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', padding: "var(--workspace-space-8) var(--workspace-space-12)",
                  cursor: itemDone ? 'pointer' : 'default',
                  backgroundColor: itemDone ? '#f0fdf4' : itemFailed ? '#fef2f2' : itemCanceled ? '#fffbeb' : '#fff',
                }}
              >
                {itemDone && <CheckCircle style={{ width: 14, height: 14, color: '#15803d', flexShrink: 0 }} />}
                {itemFailed && <XCircle style={{ width: 14, height: 14, color: '#b91c1c', flexShrink: 0 }} />}
                {itemRunning && <Loader2 aria-hidden="true" style={{ width: 14, height: 14, color: '#526071', flexShrink: 0, animation: 'spin 1s linear infinite' }} />}
                {itemCanceled && <MinusCircle aria-label="Stopped" style={{ width: 14, height: 14, color: '#b45309', flexShrink: 0 }} />}
                {!itemDone && !itemFailed && !itemRunning && !itemCanceled && <Circle style={{ width: 14, height: 14, color: '#d1d5db', flexShrink: 0 }} />}
                <span style={{ fontSize: 'var(--workspace-font-control)', color: '#374151', flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {item.document_title || item.session_id}
                </span>
                {itemRunning && item.current_step_name && (
                  <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', flexShrink: 0 }}>{item.current_step_name}</span>
                )}
                {itemDone && (
                  <a
                    href={downloadResults(item.session_id, 'json', { shareToken })}
                    onClick={e => e.stopPropagation()}
                    // The row cancels Enter/Space to toggle itself, which would
                    // swallow the link's own activation for a keyboard user.
                    onKeyDown={e => e.stopPropagation()}
                    title="Download this output (JSON)"
                    aria-label={`Download output for ${item.document_title || item.session_id}`}
                    style={{
                      display: 'flex', alignItems: 'center', flexShrink: 0,
                      color: '#526071', textDecoration: 'none',
                    }}
                    onMouseEnter={e => { e.currentTarget.style.color = '#111827' }}
                    onMouseLeave={e => { e.currentTarget.style.color = '#6b7280' }}
                  >
                    <Download style={{ width: 14, height: 14 }} />
                  </a>
                )}
                {itemDone && (
                  <ChevronDown style={{
                    width: 14, height: 14, color: '#526071', flexShrink: 0,
                    transition: 'transform 0.15s',
                    transform: isExpanded ? 'rotate(180deg)' : 'rotate(0deg)',
                  }} />
                )}
              </div>
              {isExpanded && itemDone && Boolean(item.final_output) && (
                <div
                  className="chat-markdown"
                  style={{
                    borderTop: "1px solid var(--workspace-border)", padding: 'var(--workspace-space-12)',
                    backgroundColor: '#f9fafb', fontSize: 'var(--workspace-font-control)', lineHeight: 1.6,
                    maxHeight: '40vh', overflowY: 'auto', overflowX: 'auto',
                    color: '#374151', wordBreak: 'break-word',
                  }}
                >
                  {(() => {
                    const value = (item.final_output as Record<string, unknown>)?.output ?? item.final_output
                    const file = summarizeFilePayload(value)
                    return file
                      ? <FileOutputCard summary={file} downloadHref={downloadResults(item.session_id, 'text', { shareToken })} maxHeight="40vh" />
                      : <div dangerouslySetInnerHTML={{ __html: renderOutput(value) }} />
                  })()}
                </div>
              )}
            </div>
          )
        })}
      </div>

      {/* Download all completed outputs as a ZIP of JSON files. Shown as soon as
          any run finishes, so completed outputs are grabbable mid-batch. */}
      {batchId && completedCount > 0 && (
        <div style={{ marginTop: 'var(--workspace-space-12)', display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-8)', alignItems: 'flex-start' }}>
          <a
            href={downloadBatchResults(batchId, 'json', { shareToken })}
            style={{
              display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', padding: "var(--workspace-space-8) var(--workspace-space-16)",
              fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
              backgroundColor: '#fff', cursor: 'pointer', color: '#374151', textDecoration: 'none',
            }}
          >
            <Package style={{ width: 14, height: 14 }} />
            Download all (.zip)
            {completedCount < batchStatus.total && <span style={{ fontWeight: 400, color: '#526071' }}>({completedCount})</span>}
          </a>
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Browser Automation task design UI
// ---------------------------------------------------------------------------

const BROWSER_ACTION_TYPES = [
  { type: 'navigate', label: 'Navigate', icon: ArrowRight, color: '#1d4ed8', description: 'Go to a URL' },
  { type: 'click', label: 'Click', icon: Hand, color: '#7c3aed', description: 'Click an element' },
  { type: 'fill_form', label: 'Fill Form', icon: Keyboard, color: '#15803d', description: 'Enter text into fields' },
  { type: 'extract', label: 'Extract', icon: Download, color: '#ea580c', description: 'Extract data from page' },
  { type: 'smart_action', label: 'Smart Action', icon: Sparkles, color: '#ec4899', description: 'AI-driven action' },
  { type: 'login_pause', label: 'Login Pause', icon: Pause, color: '#854d0e', description: 'Wait for manual login' },
  { type: 'verify', label: 'Verify', icon: ShieldCheck, color: '#0d9488', description: 'Assert a condition' },
] as const

function BrowserAutomationDesign({ taskData, setTextValue, getTextValue, setTaskData }: {
  taskData: Record<string, unknown>
  setTextValue: (key: string, value: string) => void
  getTextValue: (key: string) => string
  setTaskData: React.Dispatch<React.SetStateAction<Record<string, unknown>>>
}) {
  const [baTab, setBaTab] = useState<'record' | 'manual'>('manual')
  const actions = (taskData.actions as Array<{ type: string; config: Record<string, string> }>) || []

  const addAction = (type: string) => {
    const newActions = [...actions, { type, config: {} }]
    setTaskData(prev => ({ ...prev, actions: newActions }))
  }

  const removeAction = (idx: number) => {
    const newActions = actions.filter((_, i) => i !== idx)
    setTaskData(prev => ({ ...prev, actions: newActions }))
  }

  const updateActionConfig = (idx: number, key: string, value: string) => {
    const newActions = [...actions]
    newActions[idx] = { ...newActions[idx], config: { ...newActions[idx].config, [key]: value } }
    setTaskData(prev => ({ ...prev, actions: newActions }))
  }

  const summarizeEnabled = !!(taskData.summarization as Record<string, unknown>)?.enabled
  const summaryPrompt = ((taskData.summarization as Record<string, unknown>)?.prompt_template as string) || ''

  return (
    <div>
      {/* Tab bar */}
      <div role="tablist" aria-label="Browser automation mode" style={{ display: 'flex', gap: 0, marginBottom: 'var(--workspace-space-16)', borderBottom: "1px solid var(--workspace-border)" }}>
        {([
          { key: 'record' as const, label: 'Record Actions' },
          { key: 'manual' as const, label: 'Build Manually' },
        ]).map(t => (
          <button
            key={t.key}
            type="button"
            role="tab"
            id={`ba-tab-${t.key}`}
            aria-selected={baTab === t.key}
            aria-controls={`ba-tabpanel-${t.key}`}
            tabIndex={baTab === t.key ? 0 : -1}
            onClick={() => setBaTab(t.key)}
            style={{
              padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-meta)', fontWeight: baTab === t.key ? 700 : 500,
              fontFamily: 'inherit', background: 'none', border: 'none',
              borderBottom: baTab === t.key ? '2px solid var(--highlight-color, #eab308)' : '2px solid transparent',
              color: baTab === t.key ? 'var(--highlight-color, #eab308)' : '#6b7280',
              cursor: 'pointer',
            }}
          >
            {t.label}
          </button>
        ))}
      </div>

      {baTab === 'record' && (
        <div id="ba-tabpanel-record" role="tabpanel" aria-labelledby="ba-tab-record">
          {/* Connection status */}
          <div style={{
            display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', padding: 'var(--workspace-space-12)',
            border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', marginBottom: 'var(--workspace-space-12)',
          }}>
            <Circle style={{ width: 10, height: 10, fill: '#d1d5db', color: '#d1d5db' }} />
            <span style={{ fontSize: 'var(--workspace-font-control)', color: '#526071' }}>Extension not connected</span>
          </div>
          <div style={{
            padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa', border: "1px solid var(--workspace-border)",
            borderRadius: 'var(--workspace-radius-medium)', textAlign: 'center',
          }}>
            <div style={{ fontSize: 'var(--workspace-font-control)', color: '#526071', marginBottom: 'var(--workspace-space-12)' }}>
              Install the Chrome extension and connect to start recording browser actions.
            </div>
            <button
              disabled
              style={{
                padding: "var(--workspace-space-8) var(--workspace-space-20)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
                borderRadius: 'var(--workspace-radius-small)', border: 'none',
                backgroundColor: '#e5e7eb', color: '#526071', cursor: 'not-allowed',
              }}
            >
              Start Recording
            </button>
          </div>
        </div>
      )}

      {baTab === 'manual' && (
        <div id="ba-tabpanel-manual" role="tabpanel" aria-labelledby="ba-tab-manual">
          {/* Starting URL */}
          <div style={{ marginBottom: 'var(--workspace-space-12)' }}>
            <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
              Starting URL (optional)
            </label>
            <input
              aria-label="Starting URL"
              type="text"
              value={getTextValue('start_url')}
              onChange={e => setTextValue('start_url', e.target.value)}
              placeholder="https://example.com"
              style={{
                width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', outline: 'none', boxSizing: 'border-box',
              }}
            />
          </div>

          {/* Allowed domains */}
          <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
            <label style={{ display: 'block', fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>
              Allowed Domains (comma-separated, optional)
            </label>
            <input
              aria-label="Allowed domains"
              type="text"
              value={getTextValue('allowed_domains')}
              onChange={e => setTextValue('allowed_domains', e.target.value)}
              placeholder="example.com, app.example.com"
              style={{
                width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', outline: 'none', boxSizing: 'border-box',
              }}
            />
          </div>

          {/* Actions list */}
          <div style={{
            fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071',
            textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-8)',
          }}>
            Actions ({actions.length})
          </div>

          {actions.map((action, idx) => {
            const def = BROWSER_ACTION_TYPES.find(a => a.type === action.type)
            const Icon = def?.icon || Globe
            return (
              <div key={idx} style={{
                display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-12)', padding: 'var(--workspace-space-12)',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', marginBottom: 'var(--workspace-space-8)', backgroundColor: '#fff',
              }}>
                <div style={{
                  width: 28, height: 28, borderRadius: 'var(--workspace-radius-small)',
                  backgroundColor: (def?.color || '#6b7280') + '15',
                  display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, marginTop: 'var(--workspace-space-2)',
                }}>
                  <Icon style={{ width: 14, height: 14, color: def?.color || '#6b7280' }} />
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-4)' }}>
                    {idx + 1}. {def?.label || action.type}
                  </div>
                  {(action.type === 'navigate' || action.type === 'click' || action.type === 'fill_form' || action.type === 'extract' || action.type === 'smart_action' || action.type === 'verify') && (
                    <input
                      aria-label="Action value"
                      type="text"
                      value={action.config.value || ''}
                      onChange={e => updateActionConfig(idx, 'value', e.target.value)}
                      placeholder={
                        action.type === 'navigate' ? 'URL to navigate to' :
                        action.type === 'click' ? 'CSS selector or description' :
                        action.type === 'fill_form' ? 'selector=value (e.g., #email=test@example.com)' :
                        action.type === 'extract' ? 'CSS selector or description' :
                        action.type === 'smart_action' ? 'Describe what to do in natural language' :
                        'Condition to verify'
                      }
                      style={{
                        width: '100%', padding: "var(--workspace-space-6) var(--workspace-space-8)", fontSize: 'var(--workspace-font-meta)', fontFamily: 'inherit',
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', outline: 'none', boxSizing: 'border-box',
                      }}
                    />
                  )}
                </div>
                <button type="button" aria-label="Remove action" onClick={() => removeAction(idx)} style={{
                  background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#526071', display: 'flex', flexShrink: 0,
                }}>
                  <Trash2 style={{ width: 13, height: 13 }} />
                </button>
              </div>
            )
          })}

          {/* Add action buttons */}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-6)', marginTop: 'var(--workspace-space-8)' }}>
            {BROWSER_ACTION_TYPES.map(at => {
              const Icon = at.icon
              return (
                <button
                  key={at.type}
                  onClick={() => addAction(at.type)}
                  style={{
                    display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)', padding: "var(--workspace-space-6) var(--workspace-space-12)",
                    fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                    border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#fff',
                    cursor: 'pointer', color: '#374151',
                  }}
                >
                  <Icon style={{ width: 12, height: 12, color: at.color }} />
                  {at.label}
                </button>
              )
            })}
          </div>

          {/* AI summarization */}
          <div style={{ marginTop: 'var(--workspace-space-16)' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', cursor: 'pointer', marginBottom: 'var(--workspace-space-8)' }}>
              <input
                type="checkbox"
                checked={summarizeEnabled}
                onChange={e => setTaskData(prev => ({
                  ...prev,
                  summarization: { enabled: e.target.checked, prompt_template: summaryPrompt },
                }))}
              />
              <span style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>Summarize results with AI</span>
            </label>
            {summarizeEnabled && (
              <textarea
                aria-label="Summary prompt"
                value={summaryPrompt}
                onChange={e => setTaskData(prev => ({
                  ...prev,
                  summarization: { enabled: true, prompt_template: e.target.value },
                }))}
                placeholder="Summarize the extracted data focusing on..."
                rows={2}
                style={{
                  width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                  border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', outline: 'none',
                  resize: 'vertical', boxSizing: 'border-box',
                }}
              />
            )}
          </div>
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Input Tab — trigger configuration with folder watch
// ---------------------------------------------------------------------------


const VIEW_ONLY_HINT = 'This workflow is view-only. Save a copy to your library to change its input and output settings.'

function InputTab({ workflow, openWorkflowId, canManage, onRefresh }: {
  workflow: Workflow
  openWorkflowId: string | null
  canManage: boolean
  onRefresh: () => void
}) {
  const { toast } = useToast()
  const inputCfg = (workflow as unknown as Record<string, unknown>)?.input_config as Record<string, unknown> | undefined
  const [triggerType, setTriggerType] = useState((inputCfg?.trigger_type as string) || 'manual')
  const [saving, setSaving] = useState(false)
  const [fixedDocs, setFixedDocs] = useState<FixedDocument[]>(
    () => ((inputCfg?.fixed_documents as FixedDocument[]) || [])
  )

  // Keep local UI in sync with the persisted config when the workflow
  // refreshes — both after a successful save and when a rejected save leaves
  // the server value standing (so the dropdown can't lie about what's saved).
  useEffect(() => {
    const cfg = (workflow as unknown as Record<string, unknown>)?.input_config as Record<string, unknown> | undefined
    setFixedDocs((cfg?.fixed_documents as { uuid: string; title: string }[]) || [])
    setTriggerType((cfg?.trigger_type as string) || 'manual')
  }, [workflow])

  const persistInputConfig = async (patch: Record<string, unknown>) => {
    if (!openWorkflowId) return
    const current = (workflow as unknown as Record<string, unknown>)?.input_config as Record<string, unknown> | undefined
    await updateWorkflow(openWorkflowId, { input_config: { ...(current || {}), ...patch } })
    onRefresh()
  }

  const handleTriggerChange = async (value: string) => {
    const previous = triggerType
    setTriggerType(value)  // optimistic — refresh() reconciles on success
    setSaving(true)
    try {
      await persistInputConfig({ trigger_type: value })
    } catch (err) {
      // Roll the dropdown back so it reflects what's actually saved, and say why.
      setTriggerType(previous)
      toast(describeConfigSaveError(err, 'the input type'), 'error')
    } finally {
      setSaving(false)
    }
  }

  const saveFixedDocs = async (docs: FixedDocument[]) => {
    const previous = fixedDocs
    setFixedDocs(docs)  // optimistic — refresh() reconciles on success
    try {
      await persistInputConfig({ fixed_documents: docs.map(stripFixedDocumentFlags) })
    } catch (err) {
      // Roll back so the list only shows what's actually saved. Without this
      // the rejection escaped every caller (add-selected button, remove ×,
      // drop zone) as an unhandled promise rejection.
      setFixedDocs(previous)
      toast(describeConfigSaveError(err, 'fixed documents'), 'error')
    }
  }

  const addFixedDocs = async (docs: FixedDocument[]) => {
    const existing = new Set(fixedDocs.map(d => d.uuid))
    const merged = [...fixedDocs]
    for (const d of docs) {
      if (!existing.has(d.uuid)) {
        merged.push(d)
        existing.add(d.uuid)
      }
    }
    if (merged.length !== fixedDocs.length) await saveFixedDocs(merged)
  }

  const removeFixedDoc = (uuid: string) => {
    void saveFixedDocs(fixedDocs.filter(d => d.uuid !== uuid))
  }

  const triggerLabel = triggerType === 'text_input' ? 'Text input'
    : triggerType === 'no_input' ? 'No input'
    : 'Select documents'
  const inputSummary = fixedDocs.length > 0
    ? `${triggerLabel} · ${fixedDocs.length} fixed document${fixedDocs.length === 1 ? '' : 's'}`
    : triggerLabel
  const oc = (workflow as unknown as Record<string, unknown>)?.output_config as Record<string, unknown> | undefined
  const storage = (oc?.storage || {}) as Record<string, unknown>
  const storageEnabled = Boolean(storage.enabled)
  const outputSummary = storageEnabled
    ? `Saving to ${(storage.destination_folder as string) || 'library root'} as ${(storage.format as string) || 'markdown'}`
    : 'Not saved to the library'

  return (
    <div style={{ padding: 'var(--workspace-space-24)', display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-16)' }}>
      {/* Each section folds to one line with a summary of what it is set to,
          so the tab can be worked through a section at a time. Input starts
          open (it is what the tab is for); Output starts open only when
          something is configured there. */}
      <CollapsibleSection title="Input Configuration" summary={inputSummary} testId="input-config-section">
      {!canManage && (
        <div
          role="note"
          style={{
            fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-16)', padding: "var(--workspace-space-8) var(--workspace-space-12)",
            border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', backgroundColor: '#f9fafb',
          }}
        >
          {VIEW_ONLY_HINT}
        </div>
      )}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-16)' }}>
        {/* Input type selector */}
        <div>
          <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-6)' }}>Input Type</div>
          <select
            aria-label="Input type"
            value={triggerType}
            onChange={e => handleTriggerChange(e.target.value)}
            disabled={saving || !canManage}
            style={{
              width: '100%', fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-8) var(--workspace-space-12)",
              backgroundColor: '#fff', color: '#374151',
            }}
          >
            <option value="manual">Manual (Select Documents)</option>
            <option value="text_input">Text Input</option>
            <option value="no_input">No Input (Run Directly)</option>
          </select>
        </div>

        {/* Manual */}
        {triggerType === 'manual' && (
          <div style={{
            border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa',
          }}>
            <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-4)' }}>
              Fixed Documents
            </div>
            <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-12)' }}>
              Pre-assign documents that will always be included when this workflow runs — pick them from your Vandalizer library or upload from your computer.
              They count as the selection: with a fixed document, Run works without selecting anything else,
              and any documents you do select are added alongside them.
            </div>
            <FixedDocumentsZone
              fixedDocs={fixedDocs}
              onAddDocs={addFixedDocs}
              onRemoveDoc={removeFixedDoc}
              readOnly={!canManage}
            />
          </div>
        )}

        {/* Text Input */}
        {triggerType === 'text_input' && (
          <>
            <div style={{
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa',
            }}>
              <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-4)' }}>
                Text Input
              </div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                Provide text directly when running this workflow. A text area will appear in the run panel below.
                You can also select documents to include alongside the text.
              </div>
            </div>
            <div style={{
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa',
            }}>
              <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-4)' }}>
                Fixed Documents (optional)
              </div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-12)' }}>
                Pre-assign documents to always include alongside the text input.
              </div>
              <FixedDocumentsZone
                fixedDocs={fixedDocs}
                onAddDocs={addFixedDocs}
                onRemoveDoc={removeFixedDoc}
                readOnly={!canManage}
              />
            </div>
          </>
        )}

        {/* No Input */}
        {triggerType === 'no_input' && (
          <div style={{
            border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa',
          }}>
            <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151', marginBottom: 'var(--workspace-space-4)' }}>
              No Input
            </div>
            <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
              The workflow runs with no documents or text. Use this for steps that
              generate or fetch their own content: API calls, knowledge-base
              queries, or static prompts. Just press Run.
            </div>
          </div>
        )}

      </div>
      </CollapsibleSection>

      <CollapsibleSection title="Output Configuration" summary={outputSummary} defaultOpen={storageEnabled} testId="output-config-section">
        <OutputConfigCard
          workflow={workflow}
          openWorkflowId={openWorkflowId}
          canManage={canManage}
          onRefresh={onRefresh}
        />
      </CollapsibleSection>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Output config card — saves workflow result to the library so chained
// workflows can consume it as input.
// ---------------------------------------------------------------------------

function OutputConfigCard({
  workflow,
  openWorkflowId,
  canManage,
  onRefresh,
}: {
  workflow: Workflow
  openWorkflowId: string | null
  canManage: boolean
  onRefresh: () => void
}) {
  const { toast } = useToast()
  const oc = (workflow as unknown as Record<string, unknown>)?.output_config as Record<string, unknown> | undefined
  const storage = (oc?.storage || {}) as Record<string, unknown>
  const enabled = (storage.enabled as boolean) || false
  const destinationFolder = (storage.destination_folder as string) || ''
  const format = (storage.format as string) || 'markdown'
  const fileNaming = (storage.file_naming as string) || '{workflow_name}_{date}_{time}'
  const onRerun = (storage.on_rerun as string) || 'new'
  const skipIngest = (storage.skip_semantic_ingestion as boolean) || false

  const [folders, setFolders] = useState<{ uuid: string; path: string }[]>([])

  useEffect(() => {
    listAllFolders()
      .then(list => setFolders(list.map(f => ({ uuid: f.uuid, path: f.path }))))
      .catch(() => {})
  }, [])

  const persistStorage = async (patch: Record<string, unknown>) => {
    if (!openWorkflowId) return
    const current = (workflow as unknown as Record<string, unknown>)?.output_config as Record<string, unknown> | undefined
    const nextStorage = { ...storage, ...patch }
    try {
      await updateWorkflow(openWorkflowId, {
        output_config: { ...(current || {}), storage: nextStorage },
      })
      onRefresh()
    } catch (err) {
      // Controls render from the persisted workflow, so there's nothing to roll
      // back — just say why the change didn't stick.
      toast(describeConfigSaveError(err, 'the output settings'), 'error')
    }
  }

  return (
    <fieldset disabled={!canManage} style={{ padding: 'var(--workspace-space-16)', backgroundColor: '#f9fafb', borderRadius: 'var(--workspace-radius-medium)', border: "1px solid var(--workspace-border)", margin: 0, minWidth: 0 }}>
      <label className="mb-4 flex items-center gap-2 text-sm font-medium"><input type="checkbox" checked={!!(oc?.artifact as { enabled?: boolean } | undefined)?.enabled} onChange={async e => {
        if (!openWorkflowId) return
        try { await updateWorkflow(openWorkflowId, { output_config: { ...(oc || {}), artifact: { enabled: e.target.checked } } }); onRefresh() }
        catch (error) { toast(describeConfigSaveError(error, 'page output'), 'error') }
      }} />Create a private page after each completed run</label>
      <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', cursor: 'pointer', marginBottom: enabled ? 12 : 0 }}>
        <input
          type="checkbox"
          checked={enabled}
          onChange={e => persistStorage({ enabled: e.target.checked })}
          style={{ width: 16, height: 16, accentColor: '#3b82f6' }}
        />
        <span style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
          Save workflow output as a document
        </span>
      </label>
      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginLeft: 'var(--workspace-space-24)', marginTop: -4, marginBottom: enabled ? 12 : 0 }}>
        Each run writes the output to the chosen folder so downstream workflows can pick it up as input.
      </div>

      {enabled && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-12)', paddingLeft: 'var(--workspace-space-24)' }}>
          <div>
            <label style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', display: 'block', marginBottom: 'var(--workspace-space-4)' }}>
              Destination Folder
            </label>
            <select
              aria-label="Destination folder"
              value={destinationFolder}
              onChange={e => persistStorage({ destination_folder: e.target.value })}
              style={{
                width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', fontFamily: 'inherit',
                backgroundColor: '#fff', color: '#202124', outline: 'none',
              }}
            >
              <option value="">Select folder</option>
              {folders.map(f => (
                <option key={f.uuid} value={f.uuid}>{f.path}</option>
              ))}
            </select>
          </div>

          <div>
            <label style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', display: 'block', marginBottom: 'var(--workspace-space-4)' }}>
              Format
            </label>
            <select
              aria-label="Format"
              value={format}
              onChange={e => persistStorage({ format: e.target.value })}
              style={{
                width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', fontFamily: 'inherit',
                backgroundColor: '#fff', color: '#202124', outline: 'none',
              }}
            >
              <option value="markdown">Markdown</option>
              <option value="text">Plain Text</option>
              <option value="json">JSON</option>
              <option value="csv">CSV</option>
              <option value="pdf">PDF</option>
              <option value="docx">Word (.docx)</option>
            </select>
            <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-4)' }}>
              Markdown is the most chainable format. PDF, Word, and CSV files are saved as-is but their text content is rendered as Markdown for downstream workflows.
            </div>
          </div>

          <div>
            <label style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', display: 'block', marginBottom: 'var(--workspace-space-4)' }}>
              File Naming Pattern
            </label>
            <input
              aria-label="File naming pattern"
              type="text"
              defaultValue={fileNaming}
              onBlur={e => persistStorage({ file_naming: e.target.value })}
              placeholder="{workflow_name}_{date}_{time}"
              style={{
                width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', outline: 'none', boxSizing: 'border-box',
              }}
            />
            <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-4)' }}>
              Variables: {'{workflow_name}'}, {'{date}'}, {'{time}'}, {'{workflow_id}'}, {'{run_id}'}
            </div>
          </div>

          <div>
            <label style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', display: 'block', marginBottom: 'var(--workspace-space-6)' }}>
              On Re-run
            </label>
            <div style={{ display: 'flex', gap: 'var(--workspace-space-16)' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', fontSize: 'var(--workspace-font-control)', color: '#374151', cursor: 'pointer' }}>
                <input
                  type="radio"
                  name="on_rerun"
                  value="new"
                  checked={onRerun === 'new'}
                  onChange={() => persistStorage({ on_rerun: 'new' })}
                />
                Save as new document
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', fontSize: 'var(--workspace-font-control)', color: '#374151', cursor: 'pointer' }}>
                <input
                  type="radio"
                  name="on_rerun"
                  value="overwrite"
                  checked={onRerun === 'overwrite'}
                  onChange={() => persistStorage({ on_rerun: 'overwrite' })}
                />
                Overwrite previous output
              </label>
            </div>
          </div>

          <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={skipIngest}
              onChange={e => persistStorage({ skip_semantic_ingestion: e.target.checked })}
              style={{ width: 14, height: 14, accentColor: '#3b82f6' }}
            />
            <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#374151' }}>
              Skip semantic ingestion (saved doc won&apos;t appear in chat search)
            </span>
          </label>
        </div>
      )}
    </fieldset>
  )
}

// ---------------------------------------------------------------------------
// Validate Tab — run validation with grade + check results
// ---------------------------------------------------------------------------

const GRADE_COLORS: Record<string, { bg: string; text: string }> = {
  A: { bg: '#dcfce7', text: '#15803d' },
  B: { bg: '#dbeafe', text: '#1d4ed8' },
  C: { bg: '#fef3c7', text: '#854d0e' },
  D: { bg: '#fed7aa', text: '#ea580c' },
  F: { bg: '#fee2e2', text: '#b91c1c' },
}

const CHECK_STATUS_STYLES: Record<string, { bg: string; text: string; label: string }> = {
  PASS: { bg: '#dcfce7', text: '#166534', label: 'PASS' },
  FAIL: { bg: '#fee2e2', text: '#991b1b', label: 'FAIL' },
  WARN: { bg: '#fef3c7', text: '#92400e', label: 'WARN' },
  SKIP: { bg: '#f3f4f6', text: '#4b5563', label: 'SKIP' },
}


function ValidateTab({
  workflowId,
  itemTitle,
  selectedDocUuids,
  bumpActivitySignal,
  onValidated,
  canValidate,
  canApply,
  verified,
}: {
  workflowId: string | null
  itemTitle?: string
  selectedDocUuids: string[]
  bumpActivitySignal: () => void
  onValidated?: () => void
  /** May author the plan / test data and start validation runs. */
  canValidate: boolean
  /** May write an optimization winner back to the workflow (manage rights). */
  canApply: boolean
  /** Verified items are already shared; the share callout hides. */
  verified?: boolean
}) {
  const { toast } = useToast()
  const confirm = useConfirm()

  // Plan state
  const [planChecks, setPlanChecks] = useState<ValidationCheckDefinition[]>([])
  const [planLoading, setPlanLoading] = useState(false)
  const [generating, setGenerating] = useState(false)

  // Stale-plan detection: the plan was generated against an older version of
  // the workflow (definition hash drift) or has checks targeting steps that
  // no longer exist. Saving or regenerating the plan clears it.
  const [planStale, setPlanStale] = useState(false)
  const [orphanedCheckIds, setOrphanedCheckIds] = useState<string[]>([])
  const [confirmingPlanFresh, setConfirmingPlanFresh] = useState(false)
  // Whether the most recent validation run was graded against a stale plan.
  const [resultPlanStale, setResultPlanStale] = useState(false)

  // Plan editing state
  const [editingIdx, setEditingIdx] = useState<number | null>(null)
  const [editName, setEditName] = useState('')
  const [editDesc, setEditDesc] = useState('')
  const [addingCheck, setAddingCheck] = useState(false)
  const [newName, setNewName] = useState('')
  const [newDesc, setNewDesc] = useState('')
  const [newCategory, setNewCategory] = useState('content')

  // Test inputs state
  const [inputs, setInputs] = useState<ValidationInputDefinition[]>([])
  const [inputsLoading, setInputsLoading] = useState(false)
  const [showDocPicker, setShowDocPicker] = useState(false)

  // Expected-output (test case) state — these are the workflow OUTPUTS that
  // the optimizer scores trial configurations against. Without them, the
  // optimizer hard-errors with "No test inputs available". The generator
  // proposes candidates from past runs so users don't have to mark each one
  // manually.
  type ExpectedOutputEntry = {
    id: string
    session_id?: string
    label?: string
    output_text?: string
    source?: string
  }
  type TestCaseProposalView = {
    session_id: string
    suggested_label: string
    output_preview: string
    output_length: number
    confidence: number
    why: string
    created_at: string | null
    selected: boolean
    editedLabel: string
  }
  const [expectedOutputs, setExpectedOutputs] = useState<ExpectedOutputEntry[]>([])
  const [proposalsOpen, setProposalsOpen] = useState(false)
  const [proposalsLoading, setProposalsLoading] = useState(false)
  const [proposals, setProposals] = useState<TestCaseProposalView[]>([])
  const [proposalsNote, setProposalsNote] = useState<string | null>(null)
  const [proposalsError, setProposalsError] = useState<string | null>(null)
  const [synthesizing, setSynthesizing] = useState(false)

  // Combined run & validate state
  const [runPhase, setRunPhase] = useState<'idle' | 'running' | 'validating'>('idle')
  const [runProgress, setRunProgress] = useState('')
  const cleanupRef = useRef<(() => void) | null>(null)

  // Validation results state
  const [validating, setValidating] = useState(false)
  const [checks, setChecks] = useState<ValidationCheck[]>([])
  const [gradeInfo, setGradeInfo] = useState<{ grade: string; summary: string; variancePts: number | null } | null>(null)
  // Phase 2A diagnostic: the no-workflow baseline + lift readout. Stored separately
  // from gradeInfo so older code paths that only update grade continue to work.
  const [baselineInfo, setBaselineInfo] = useState<{
    baselineScore: number
    workflowScore: number
    lift: number
  } | null>(null)
  // Phase 2A diagnostic: per-step pass/warn/fail breakdown. Empty array =
  // single-step workflow, no breakdown to render.
  const [stepBreakdown, setStepBreakdown] = useState<Array<{
    step: string
    score: number
    pass: number
    warn: number
    fail: number
    skip: number
    total: number
    evaluated: number
    variance?: number | null
  }>>([])
  // Deterministic structural + runtime diagnostics — surfaced as a card
  // above the LLM-judged scoring so blockers (dangling refs, hallucinations,
  // empty steps) jump out before users debate the grade.
  const [staticDiagnostics, setStaticDiagnostics] = useState<Array<{
    code: string
    level: 'error' | 'warning' | 'info'
    message: string
    target_step?: string | null
    details?: Record<string, unknown>
  }>>([])
  const [error, setError] = useState<string | null>(null)

  // Quality history & suggestions
  const [qualityHistory, setQualityHistory] = useState<QualityHistoryRun[]>([])
  const [suggestions, setSuggestions] = useState<string | null>(null)
  const [loadingSuggestions, setLoadingSuggestions] = useState(false)
  const [historyExpanded, setHistoryExpanded] = useState(false)
  const [expandedRunId, setExpandedRunId] = useState<string | null>(null)

  // Unified-flow layout: "Validate & improve" (autovalidate) leads the tab;
  // test data and the per-check diagnostic run are collapsible support
  // sections so first-time users see exactly one button.
  const [stage, setStage] = useState<ValidationStage>('examples')

  // A stale plan needs user attention — pop the setup section open so the
  // StalePlanBanner inside it isn't hidden behind the collapse.
  useEffect(() => {
    if (planStale) setStage('examples')
  }, [planStale])

  // Progress tracking for Run & Validate
  const [runElapsedValidate, setRunElapsedValidate] = useState(0)
  const runStartRef = useRef<number | null>(null)
  const runElapsedTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)

  // Track elapsed time during run & validate phases
  useEffect(() => {
    if (runPhase !== 'idle') {
      if (!runStartRef.current) runStartRef.current = Date.now()
      runElapsedTimerRef.current = setInterval(() => {
        if (runStartRef.current) setRunElapsedValidate(Math.round((Date.now() - runStartRef.current) / 1000))
      }, 1000)
    } else {
      if (runElapsedTimerRef.current) clearInterval(runElapsedTimerRef.current)
      runElapsedTimerRef.current = null
      runStartRef.current = null
      setRunElapsedValidate(0)
    }
    return () => { if (runElapsedTimerRef.current) clearInterval(runElapsedTimerRef.current) }
  }, [runPhase])

  const persistPlan = useCallback(async (draft: ValidationCheckDefinition[]) => {
    if (!workflowId) return
    await updateValidationPlan(workflowId, draft)
    setPlanStale(false)
    setOrphanedCheckIds([])
  }, [workflowId])
  const persistInputs = useCallback(async (draft: ValidationInputDefinition[]) => {
    if (workflowId) await updateValidationInputs(workflowId, draft)
  }, [workflowId])
  const planSave = useValidationDraftSave(persistPlan)
  const inputSave = useValidationDraftSave(persistInputs)
  const savePlan = (draft: ValidationCheckDefinition[]) => {
    setPlanChecks(draft)
    planSave.save(draft)
  }
  const saveInputs = (draft: ValidationInputDefinition[]) => {
    setInputs(draft)
    inputSave.save(draft)
  }
  const flushDrafts = async () => {
    const results = await Promise.all([planSave.flush(), inputSave.flush()])
    return results.every(Boolean)
  }
  const selectStage = async (next: ValidationStage) => {
    if (next !== 'examples' && (editingIdx !== null || addingCheck)) {
      setError('Save or cancel your quality-check edits before leaving Examples. Your draft is still here.')
      return
    }
    setError(null)
    if (next === 'improve' && !await flushDrafts()) return
    setStage(next)
  }

  // Load plan, inputs, and quality history on mount — auto-generate plan if empty
  useEffect(() => {
    if (!workflowId) return
    setPlanLoading(true)
    setInputsLoading(true)
    getValidationPlan(workflowId)
      .then(r => {
        setPlanChecks(r.checks)
        setPlanStale(r.plan_stale ?? false)
        setOrphanedCheckIds(r.orphaned_check_ids ?? [])
        // Auto-generate plan if empty (zero-friction onboarding)
        if (r.checks.length === 0 && canValidate) {
          setGenerating(true)
          generateValidationPlan(workflowId)
            .then(gen => setPlanChecks(gen.checks))
            .catch(() => {})
            .finally(() => setGenerating(false))
        }
      })
      .catch(() => {})
      .finally(() => setPlanLoading(false))
    getValidationInputs(workflowId)
      .then(r => setInputs(r.inputs))
      .catch(() => {})
      .finally(() => setInputsLoading(false))
    getWorkflowQualityHistory(workflowId)
      .then(r => setQualityHistory(r.runs))
      .catch(() => {})
    refreshExpectedOutputs()
  }, [workflowId, canValidate])

  const refreshExpectedOutputs = useCallback(async () => {
    if (!workflowId) return
    try {
      const data = await getExpectedOutputs(workflowId)
      setExpectedOutputs(data.expected_outputs || [])
    } catch {
      /* non-fatal — empty list */
    }
  }, [workflowId])

  const handleProposeTestCases = async () => {
    if (!workflowId || !canValidate) return
    setProposalsOpen(true)
    setProposalsLoading(true)
    setProposalsError(null)
    setProposalsNote(null)
    try {
      const res = await proposeTestCases(workflowId, 5)
      setProposalsNote(res.note ?? null)
      setProposals(
        res.proposals.map(p => ({
          session_id: p.session_id,
          suggested_label: p.suggested_label,
          output_preview: p.output_preview,
          output_length: p.output_length,
          confidence: p.confidence,
          why: p.why,
          created_at: p.created_at,
          selected: p.confidence >= 0.6,  // pre-select the ones the LLM was confident about
          editedLabel: p.suggested_label,
        })),
      )
    } catch (err) {
      setProposalsError(err instanceof Error ? err.message : 'Failed to propose test cases')
    } finally {
      setProposalsLoading(false)
    }
  }

  const handleAcceptProposals = async () => {
    if (!workflowId) return
    const picked = proposals.filter(p => p.selected)
    if (picked.length === 0) {
      setProposalsOpen(false)
      return
    }
    setProposalsLoading(true)
    setProposalsError(null)
    try {
      const labels: Record<string, string> = {}
      for (const p of picked) {
        if (p.editedLabel && p.editedLabel !== p.suggested_label) {
          labels[p.session_id] = p.editedLabel
        } else {
          labels[p.session_id] = p.suggested_label
        }
      }
      await acceptTestCases(workflowId, picked.map(p => p.session_id), labels)
      await refreshExpectedOutputs()
      setProposalsOpen(false)
    } catch (err) {
      setProposalsError(err instanceof Error ? err.message : 'Failed to save test cases')
    } finally {
      setProposalsLoading(false)
    }
  }

  const handleSynthesizeSeed = async () => {
    if (!workflowId) return
    setSynthesizing(true)
    setError(null)
    try {
      const res = await synthesizeTestCase(workflowId)
      const newInput: ValidationInputDefinition = {
        id: `synth-${Date.now()}`,
        type: 'text',
        label: res.label,
        text: res.text,
      }
      saveInputs([...inputs, newInput])
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to synthesize seed input')
    } finally {
      setSynthesizing(false)
    }
  }

  const handleDeleteExpectedOutput = async (expectedId: string) => {
    if (!workflowId) return
    if (!(await confirm({
      title: 'Remove expected output?',
      message: 'Remove this expected output? Validation and tuning will no longer score against it.',
      confirmLabel: 'Remove',
      destructive: true,
    }))) return
    setError(null)
    try {
      await deleteExpectedOutput(workflowId, expectedId)
      await refreshExpectedOutputs()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to remove expected output')
    }
  }

  // Cleanup SSE stream on unmount
  useEffect(() => {
    return () => { cleanupRef.current?.() }
  }, [])

  const handleGenerate = async () => {
    if (!workflowId) return
    // Regeneration replaces auto-generated checks; checks the user added by
    // hand are preserved by the backend. Confirm so that's not a surprise.
    const manualCount = planChecks.filter(c => c.source === 'manual').length
    if (manualCount > 0 && !(await confirm({
      title: 'Regenerate plan?',
      message: `Regenerate plan? Your ${manualCount} custom check${manualCount === 1 ? '' : 's'} will be kept; the auto-generated checks will be replaced.`,
      confirmLabel: 'Regenerate',
    }))) return
    setGenerating(true)
    setError(null)
    try {
      const res = await generateValidationPlan(workflowId)
      setPlanChecks(res.checks)
      setPlanStale(false)
      setOrphanedCheckIds([])
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to generate plan')
    } finally {
      setGenerating(false)
    }
  }

  // "Plan is still correct" — re-saves the plan unchanged, which re-stamps
  // the definition hash on the backend (blessing the current workflow).
  const handleConfirmPlanFresh = async () => {
    if (!workflowId) return
    setConfirmingPlanFresh(true)
    try {
      planSave.save(planChecks)
      if (!await planSave.flush()) return
      setPlanStale(false)
      setOrphanedCheckIds([])
    } catch {
      toast('Could not update the plan. Please try again.', 'error')
    } finally {
      setConfirmingPlanFresh(false)
    }
  }

  const handleDownloadReport = (format: 'md' | 'json') => {
    if (!workflowId) return
    // GET download; cookie auth carries through window.open (like exportWorkflowUrl).
    window.open(validationReportUrl(workflowId, format), '_blank')
  }

  const handleValidate = async () => {
    if (!workflowId || planChecks.length === 0) return
    setValidating(true)
    setError(null)
    setSuggestions(null)
    try {
      if (!await flushDrafts()) return
      const res = await validateWorkflow(workflowId)
      setChecks(res.checks)
      setGradeInfo({
        grade: res.grade,
        summary: res.summary,
        // Phase 2A: confidence interval on the grade. 1.96σ = 95% CI half-width
        // in points. Null when variance not measurable.
        variancePts: res.judge_variance != null ? res.judge_variance * 1.96 * 100 : null,
      })
      setBaselineInfo(
        res.baseline_no_workflow_score != null && res.quality_score != null
          ? {
              baselineScore: res.baseline_no_workflow_score,
              workflowScore: res.quality_score,
              lift: res.lift_vs_no_workflow ?? (res.quality_score - res.baseline_no_workflow_score),
            }
          : null
      )
      setStepBreakdown(res.step_breakdown ?? [])
      setStaticDiagnostics(res.static_diagnostics ?? [])
      setResultPlanStale(res.plan_stale ?? false)
      getWorkflowQualityHistory(workflowId)
        .then(r => setQualityHistory(r.runs))
        .catch(() => {})
      onValidated?.()
      // Auto-fetch improvement suggestions when grade is not A
      if (res.grade !== 'A') {
        setLoadingSuggestions(true)
        getWorkflowImprovementSuggestions(workflowId)
          .then(r => setSuggestions(r.suggestions))
          .catch(() => {})
          .finally(() => setLoadingSuggestions(false))
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Validation failed')
    } finally {
      setValidating(false)
    }
  }

  // Combined Run & Validate flow
  const handleRunAndValidate = async () => {
    if (!workflowId || planChecks.length === 0 || inputs.length === 0) return
    setError(null)
    setSuggestions(null)
    setRunPhase('running')
    setRunProgress('Preparing inputs...')

    try {
      if (!await flushDrafts()) return
      // Collect document UUIDs from document inputs, skipping any whose
      // source document was deleted (those would 404 the run).
      const docUuids: string[] = inputs
        .filter(i => i.type === 'document' && i.document_uuid && i.document_exists !== false)
        .map(i => i.document_uuid!)

      // Create temp documents from text inputs
      const textInputs = inputs.filter(i => i.type === 'text' && i.text)
      if (textInputs.length > 0) {
        setRunProgress('Creating temp documents...')
        const tempResult = await createTempDocuments(
          workflowId,
          textInputs.map(i => ({ text: i.text!, label: i.label || 'Text input' })),
        )
        docUuids.push(...tempResult.document_uuids)
      }

      if (docUuids.length === 0) {
        setError('No valid inputs to run the workflow with.')
        setRunPhase('idle')
        return
      }

      // Run the workflow
      setRunProgress('Starting workflow...')
      const { session_id } = await runWorkflow(workflowId, { document_uuids: docUuids })
      if (!session_id) {
        throw new Error('Workflow session did not start')
      }
      bumpActivitySignal()

      // Stream status until complete
      await new Promise<void>((resolve, reject) => {
        const cleanup = streamWorkflowStatus(
          session_id,
          (status) => {
            const step = status.current_step_name || ''
            const detail = status.current_step_detail || ''
            setRunProgress(
              step
                ? `Running: ${step}${detail ? ` - ${detail}` : ''} (${status.num_steps_completed}/${status.num_steps_total})`
                : `Running... (${status.num_steps_completed}/${status.num_steps_total} steps)`
            )
            if (status.status === 'completed') {
              resolve()
            } else if (status.status === 'error' || status.status === 'failed') {
              reject(new Error('Workflow execution failed'))
            }
          },
          (err) => reject(err),
        )
        cleanupRef.current = cleanup
      })

      // Now validate
      setRunPhase('validating')
      setRunProgress('Evaluating output...')
      const res = await validateWorkflow(workflowId)
      setChecks(res.checks)
      setGradeInfo({
        grade: res.grade,
        summary: res.summary,
        // Phase 2A: confidence interval on the grade. 1.96σ = 95% CI half-width
        // in points. Null when variance not measurable.
        variancePts: res.judge_variance != null ? res.judge_variance * 1.96 * 100 : null,
      })
      setBaselineInfo(
        res.baseline_no_workflow_score != null && res.quality_score != null
          ? {
              baselineScore: res.baseline_no_workflow_score,
              workflowScore: res.quality_score,
              lift: res.lift_vs_no_workflow ?? (res.quality_score - res.baseline_no_workflow_score),
            }
          : null
      )
      setStepBreakdown(res.step_breakdown ?? [])
      setStaticDiagnostics(res.static_diagnostics ?? [])
      setResultPlanStale(res.plan_stale ?? false)
      getWorkflowQualityHistory(workflowId)
        .then(r => setQualityHistory(r.runs))
        .catch(() => {})
      onValidated?.()
      // Auto-fetch improvement suggestions when grade is not A
      if (res.grade !== 'A') {
        setLoadingSuggestions(true)
        getWorkflowImprovementSuggestions(workflowId)
          .then(r => setSuggestions(r.suggestions))
          .catch(() => {})
          .finally(() => setLoadingSuggestions(false))
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Run & Validate failed')
    } finally {
      setRunPhase('idle')
      setRunProgress('')
      cleanupRef.current = null
    }
  }

  const handleGetSuggestions = async () => {
    if (!workflowId) return
    setLoadingSuggestions(true)
    try {
      const res = await getWorkflowImprovementSuggestions(workflowId)
      setSuggestions(res.suggestions)
    } catch {
      setSuggestions('Failed to generate suggestions. Please try again.')
    } finally {
      setLoadingSuggestions(false)
    }
  }

  // Test inputs handlers
  const addDocuments = (docs: { uuid: string; title: string }[]) => {
    const newInputs: ValidationInputDefinition[] = docs.map(d => ({
      id: crypto.randomUUID?.() || Math.random().toString(36).slice(2),
      type: 'document' as const,
      document_uuid: d.uuid,
      document_title: d.title,
    }))
    saveInputs([...inputs, ...newInputs])
  }

  const addTextInput = () => {
    const newInput: ValidationInputDefinition = {
      id: crypto.randomUUID?.() || Math.random().toString(36).slice(2),
      type: 'text',
      text: '',
      label: '',
    }
    saveInputs([...inputs, newInput])
  }

  const addCurrentDocuments = async () => {
    if (selectedDocUuids.length === 0) return
    const existingUuids = new Set(inputs.filter(i => i.document_uuid).map(i => i.document_uuid!))
    const newUuids = selectedDocUuids.filter(u => !existingUuids.has(u))
    if (newUuids.length === 0) return

    // Look up titles via search
    const titleMap: Record<string, string> = {}
    try {
      const res = await searchDocuments('', 100)
      for (const doc of res.items) {
        titleMap[doc.uuid] = doc.title
      }
    } catch { /* use fallback titles */ }

    const newInputs: ValidationInputDefinition[] = newUuids.map(uuid => ({
      id: crypto.randomUUID?.() || Math.random().toString(36).slice(2),
      type: 'document' as const,
      document_uuid: uuid,
      document_title: titleMap[uuid] || `Document ${uuid.slice(0, 8)}...`,
    }))
    saveInputs([...inputs, ...newInputs])
  }

  const updateTextInput = (id: string, field: 'text' | 'label', value: string) => {
    const updated = inputs.map(i => i.id === id ? { ...i, [field]: value } : i)
    saveInputs(updated)
  }

  const removeInput = (id: string) => {
    saveInputs(inputs.filter(i => i.id !== id))
  }

  // Plan editing handlers
  const handleStartEdit = (idx: number) => {
    setEditingIdx(idx)
    setEditName(planChecks[idx].name)
    setEditDesc(planChecks[idx].description)
  }

  const handleSaveEdit = (idx: number) => {
    const updated = [...planChecks]
    updated[idx] = { ...updated[idx], name: editName, description: editDesc }
    setEditingIdx(null)
    savePlan(updated)
  }

  const handleDeletePlanCheck = (idx: number) => {
    const updated = planChecks.filter((_, i) => i !== idx)
    if (editingIdx === idx) setEditingIdx(null)
    else if (editingIdx !== null && editingIdx > idx) setEditingIdx(editingIdx - 1)
    savePlan(updated)
  }

  const handleAddPlanCheck = () => {
    if (!newName.trim()) return
    const id = crypto.randomUUID?.() || Math.random().toString(36).slice(2)
    const updated = [...planChecks, { id, name: newName.trim(), description: newDesc.trim(), category: newCategory, source: 'manual' as const }]
    setNewName('')
    setNewDesc('')
    setNewCategory('content')
    setAddingCheck(false)
    savePlan(updated)
  }

  const CATEGORY_COLORS: Record<string, { bg: string; text: string }> = {
    completeness: { bg: '#dbeafe', text: '#1d4ed8' },
    formatting: { bg: '#fae8ff', text: '#a21caf' },
    content: { bg: '#dcfce7', text: '#15803d' },
    accuracy: { bg: '#fef3c7', text: '#854d0e' },
  }

  const resultQuality = qualityPresentation({ grade: gradeInfo?.grade, outdated: resultPlanStale, needsReview: checks.some(check => check.status === 'FAIL') || staticDiagnostics.some(d => d.level === 'error'), limitedEvidence: checks.some(check => check.status === 'SKIP') })
  const hasInputs = inputs.length > 0
  const hasChecks = planChecks.length > 0
  const isBusy = runPhase !== 'idle' || validating

  return (
    <div className="validation-workspace" style={{ padding: 'var(--workspace-space-24)' }}>
      <ValidationNav active={stage} onChange={next => void selectStage(next)} running={isBusy}
        summary={stage === 'examples' ? `${inputs.length} inputs · ${expectedOutputs.length} expected outputs · ${planChecks.length} quality checks`
          : stage === 'check' ? 'Check the current workflow against your examples. Review failures first.'
          : 'Compare alternative settings, then review changes before applying them.'} />
      {(planSave.saving || inputSave.saving) && <p role="status">Saving validation examples and checks…</p>}
      {(planSave.error || inputSave.error) && <div role="alert" className="validation-save-error">
        <strong>Validation changes are not saved.</strong>
        <p>{planSave.error || inputSave.error} Your edits are kept here. Save them before running a check or improving this workflow.</p>
        <button type="button" onClick={() => void flushDrafts()}>Retry saving validation changes</button>
      </div>}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {error && (
          <div role="alert" style={{
            padding: 'var(--workspace-space-12)', backgroundColor: '#fee2e2', border: '1px solid #fca5a5',
            borderRadius: 'var(--workspace-radius-medium)', fontSize: 'var(--workspace-font-control)', color: '#b91c1c',
          }}>
            {error}
          </div>
        )}

        <section hidden={stage !== 'examples'} aria-label="Workflow examples">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {/* ---- Test Inputs Section ---- */}
        <div style={{
          border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-8)' }}>
            <div>
              <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>Test Inputs</div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>
                Documents or text blocks to run the workflow against during validation.
              </div>
            </div>
            <div style={{ display: 'flex', gap: 'var(--workspace-space-6)', flexWrap: 'wrap' }}>
              {selectedDocUuids.length > 0 && (
                <button
                  onClick={addCurrentDocuments}
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                    padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                    borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                    color: '#374151', cursor: 'pointer',
                  }}
                >
                  <Plus style={{ width: 11, height: 11 }} /> Add Current Doc
                </button>
              )}
              <button
                onClick={() => setShowDocPicker(true)}
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                  padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                  color: '#374151', cursor: 'pointer',
                }}
              >
                <FileText style={{ width: 11, height: 11 }} /> Add Document
              </button>
              <button
                onClick={addTextInput}
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                  padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                  color: '#374151', cursor: 'pointer',
                }}
              >
                <Type style={{ width: 11, height: 11 }} /> Add Text
              </button>
              <button
                onClick={handleSynthesizeSeed}
                disabled={synthesizing}
                title="Have the LLM draft a realistic seed input for this workflow"
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                  padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                  color: synthesizing ? '#9ca3af' : '#374151', cursor: synthesizing ? 'wait' : 'pointer',
                  opacity: synthesizing ? 0.7 : 1,
                }}
              >
                {synthesizing
                  ? <Loader2 aria-hidden="true" style={{ width: 11, height: 11, animation: 'spin 1s linear infinite' }} />
                  : <Sparkles style={{ width: 11, height: 11 }} />
                } Synthesize
              </button>
            </div>
          </div>

          {inputsLoading ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', padding: 'var(--workspace-space-16)', justifyContent: 'center' }}>
              <Loader2 aria-hidden="true" style={{ width: 14, height: 14, animation: 'spin 1s linear infinite', color: '#526071' }} />
              <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>Loading inputs...</span>
            </div>
          ) : inputs.length === 0 ? (
            <div style={{
              display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 'var(--workspace-space-8)',
              padding: "var(--workspace-space-16)", border: "2px dashed var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', marginTop: 'var(--workspace-space-4)',
            }}>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', textAlign: 'center' }}>
                Add a representative document or text example to test the workflow.
              </div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                Without inputs, validation evaluates the last execution's output.
              </div>
            </div>
          ) : (
            <div style={{
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', overflow: 'hidden', marginTop: 'var(--workspace-space-4)',
              backgroundColor: '#fff',
            }}>
              {inputs.map((input, idx) => (
                <div
                  key={input.id}
                  style={{
                    display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-12)', padding: "var(--workspace-space-12) var(--workspace-space-12)",
                    borderBottom: idx < inputs.length - 1 ? '1px solid #f3f4f6' : 'none',
                  }}
                >
                  {/* Type badge */}
                  <span style={{
                    padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)', fontSize: 'var(--workspace-font-meta)', fontWeight: 700,
                    letterSpacing: '0.05em', textTransform: 'uppercase',
                    backgroundColor: input.type === 'document' ? '#dbeafe' : '#f3e8ff',
                    color: input.type === 'document' ? '#1d4ed8' : '#7c3aed',
                    whiteSpace: 'nowrap', marginTop: 'var(--workspace-space-4)',
                  }}>
                    {input.type === 'document' ? 'DOC' : 'TEXT'}
                  </span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    {input.type === 'document' ? (
                      <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 500, color: '#202124', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
                        <FileText style={{ width: 13, height: 13, color: '#526071', flexShrink: 0 }} />
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {input.document_title || input.document_uuid}
                        </span>
                        {input.document_exists === false && (
                          <span
                            style={{
                              fontSize: 'var(--workspace-font-meta)', fontWeight: 600, letterSpacing: '0.04em', textTransform: 'uppercase',
                              padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)',
                              backgroundColor: '#fee2e2', color: '#b91c1c', flexShrink: 0,
                            }}
                            title="The source document was deleted. Remove this input or re-add the document before running the workflow."
                          >
                            Deleted
                          </span>
                        )}
                      </div>
                    ) : (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-4)' }}>
                        <input
                          aria-label="Label"
                          value={input.label || ''}
                          onChange={e => updateTextInput(input.id, 'label', e.target.value)}
                          placeholder="Label (optional)..."
                          style={{
                            fontSize: 'var(--workspace-font-meta)', fontWeight: 500, color: '#202124',
                            border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-4) var(--workspace-space-8)",
                            fontFamily: 'inherit', outline: 'none', width: '100%', boxSizing: 'border-box',
                          }}
                        />
                        <textarea
                          aria-label="Test content"
                          value={input.text || ''}
                          onChange={e => updateTextInput(input.id, 'text', e.target.value)}
                          placeholder="Paste or type test content..."
                          style={{
                            fontSize: 'var(--workspace-font-meta)', color: '#374151',
                            border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-6) var(--workspace-space-8)",
                            fontFamily: 'inherit', outline: 'none', width: '100%', boxSizing: 'border-box',
                            resize: 'vertical', minHeight: 60,
                          }}
                        />
                      </div>
                    )}
                  </div>
                  <button
                    type="button"
                    aria-label="Remove input"
                    onClick={() => removeInput(input.id)}
                    style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#526071', display: 'flex', flexShrink: 0 }}
                    title="Remove input"
                  >
                    <Trash2 style={{ width: 13, height: 13 }} />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* ---- Expected Outputs Section ---- */}
        {/* These are the workflow OUTPUTS that the optimizer scores trial
            configurations against. The optimizer hard-errors with "No test
            inputs available" until at least one is saved — the generator
            removes that gate by proposing past runs as candidates. */}
        <div style={{
          border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-8)' }}>
            <div>
              <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>Expected Outputs</div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>
                Saved outputs from past runs. The optimizer compares trial configurations against these.
              </div>
            </div>
            {canValidate && (
              <button
                onClick={handleProposeTestCases}
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                  padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                  color: '#374151', cursor: 'pointer',
                }}
              >
                <Sparkles style={{ width: 11, height: 11 }} /> Suggest from history
              </button>
            )}
          </div>

          {expectedOutputs.length === 0 ? (
            <div style={{
              display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 'var(--workspace-space-6)',
              padding: "var(--workspace-space-16) var(--workspace-space-16)", border: "2px dashed var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', marginTop: 'var(--workspace-space-4)',
            }}>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', textAlign: 'center' }}>
                {canValidate
                  ? 'None saved yet. Run the workflow at least once, then "Suggest from history" to nominate candidates.'
                  : 'None saved yet. Only the workflow owner, a team admin, or an examiner reviewing it can add expected outputs.'}
              </div>
            </div>
          ) : (
            <div style={{
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', overflow: 'hidden', marginTop: 'var(--workspace-space-4)',
              backgroundColor: '#fff',
            }}>
              {expectedOutputs.map((eo, idx) => (
                <div
                  key={eo.id}
                  style={{
                    display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-12)', padding: "var(--workspace-space-8) var(--workspace-space-12)",
                    borderBottom: idx < expectedOutputs.length - 1 ? '1px solid #f3f4f6' : 'none',
                  }}
                >
                  <span style={{
                    padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)', fontSize: 'var(--workspace-font-meta)', fontWeight: 700,
                    letterSpacing: '0.05em', textTransform: 'uppercase',
                    backgroundColor: eo.source === 'test_case_generator' ? '#dcfce7' : '#dbeafe',
                    color: eo.source === 'test_case_generator' ? '#15803d' : '#1d4ed8',
                    whiteSpace: 'nowrap', marginTop: 'var(--workspace-space-4)',
                  }}>
                    {eo.source === 'test_case_generator' ? 'AUTO' : 'GOLD'}
                  </span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 500, color: '#202124' }}>
                      {eo.label || `Test case ${eo.id.slice(0, 8)}`}
                    </div>
                    {eo.output_text && (
                      <div style={{
                        fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)',
                        overflow: 'hidden', textOverflow: 'ellipsis',
                        display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical',
                      }}>
                        {eo.output_text.slice(0, 200)}
                      </div>
                    )}
                  </div>
                  {canValidate && (
                    <button
                      type="button"
                      aria-label="Remove expected output"
                      onClick={() => handleDeleteExpectedOutput(eo.id)}
                      style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#526071', display: 'flex', flexShrink: 0 }}
                      title="Remove expected output"
                    >
                      <Trash2 style={{ width: 13, height: 13 }} />
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* ---- Validation Plan Section ---- */}
        <div style={{
          border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fafafa',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-8)' }}>
            <div>
              <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>Validation Plan</div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>
                Quality checks evaluated against the workflow's actual output.
              </div>
            </div>
            {planChecks.length > 0 && canValidate && (
              <button
                onClick={handleGenerate}
                disabled={generating}
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                  padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                  color: '#526071', cursor: generating ? 'not-allowed' : 'pointer',
                  opacity: generating ? 0.6 : 1,
                }}
              >
                <RefreshCw style={{ width: 11, height: 11 }} /> Regenerate
              </button>
            )}
          </div>

          {planStale && !planLoading && !generating && planChecks.length > 0 && (
            <StalePlanBanner
              orphanedCount={orphanedCheckIds.length}
              canManage={canValidate}
              generating={generating}
              confirming={confirmingPlanFresh}
              onRegenerate={handleGenerate}
              onConfirmFresh={handleConfirmPlanFresh}
            />
          )}

          {planLoading ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', padding: 'var(--workspace-space-16)', justifyContent: 'center' }}>
              <Loader2 aria-hidden="true" style={{ width: 14, height: 14, animation: 'spin 1s linear infinite', color: '#526071' }} />
              <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>Loading plan...</span>
            </div>
          ) : planChecks.length === 0 && !generating ? (
            <div style={{ marginTop: 'var(--workspace-space-8)' }}>
              <ColdStartHero
                theme="light"
                headline="Get a quality grade for this workflow, and a checklist of fixes"
                body={
                  <>
                    A validation plan is a checklist of things the output should
                    get right. We propose it from your workflow's structure;
                    you review and edit before any grading runs. <b>Nothing about
                    your workflow changes.</b>
                  </>
                }
                whatHappensNext={[
                  "We'll propose a checklist of quality checks from your steps",
                  'You review, edit, or remove any check you disagree with',
                  "When you run the workflow, each check gets a pass / warn / fail, plus structural diagnostics that don't need a judge",
                ]}
                benefits={[
                  'See which step is the weakest link',
                  'Catch structural mistakes (missing data, broken JSON) automatically',
                  'Compare against a no-workflow baseline to prove the workflow earns its complexity',
                ]}
                ctaLabel="Generate Plan"
                onStart={handleGenerate}
                disabled={generating || !canValidate}
                disabledReason={canValidate ? undefined : 'Only the workflow owner, a team admin, or an examiner reviewing it can create a validation plan'}
              />
            </div>
          ) : generating ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', padding: 'var(--workspace-space-16)', justifyContent: 'center' }}>
              <Loader2 aria-hidden="true" style={{ width: 14, height: 14, animation: 'spin 1s linear infinite', color: '#526071' }} />
              <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>Generating quality checks...</span>
            </div>
          ) : (
            /* Editable check list */
            <div style={{
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', overflow: 'hidden', marginTop: 'var(--workspace-space-8)',
              backgroundColor: '#fff',
            }}>
              {planChecks.map((check, idx) => {
                const catColor = CATEGORY_COLORS[check.category || 'content'] || CATEGORY_COLORS.content
                const isEditing = editingIdx === idx
                return (
                  <div
                    key={check.id}
                    style={{
                      display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-12)', padding: "var(--workspace-space-12) var(--workspace-space-12)",
                      borderBottom: idx < planChecks.length - 1 ? '1px solid #f3f4f6' : 'none',
                    }}
                  >
                    {/* Category badge */}
                    <span style={{
                      padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)', fontSize: 'var(--workspace-font-meta)', fontWeight: 700,
                      letterSpacing: '0.05em', textTransform: 'uppercase',
                      backgroundColor: catColor.bg, color: catColor.text,
                      whiteSpace: 'nowrap', marginTop: 'var(--workspace-space-4)',
                    }}>
                      {check.category || 'content'}
                    </span>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      {isEditing ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-4)' }}>
                          <input
                            aria-label="Check name"
                            value={editName}
                            onChange={e => setEditName(e.target.value)}
                            style={{
                              fontSize: 'var(--workspace-font-control)', fontWeight: 500, color: '#202124',
                              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-4) var(--workspace-space-8)",
                              fontFamily: 'inherit', outline: 'none', width: '100%', boxSizing: 'border-box',
                            }}
                            onKeyDown={e => { if (e.key === 'Enter') handleSaveEdit(idx) }}
                          />
                          <textarea
                            aria-label="Check description"
                            value={editDesc}
                            onChange={e => setEditDesc(e.target.value)}
                            placeholder="What should the evaluator look for..."
                            style={{
                              fontSize: 'var(--workspace-font-meta)', color: '#526071',
                              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-4) var(--workspace-space-8)",
                              fontFamily: 'inherit', outline: 'none', width: '100%', boxSizing: 'border-box',
                              resize: 'vertical', minHeight: 40,
                            }}
                          />
                        </div>
                      ) : (
                        <>
                          <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 500, color: '#202124', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
                            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{check.name}</span>
                            {orphanedCheckIds.includes(check.id) && (
                              <span
                                style={{
                                  fontSize: 'var(--workspace-font-meta)', fontWeight: 700, letterSpacing: '0.04em', textTransform: 'uppercase',
                                  padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)',
                                  backgroundColor: '#fef3c7', color: '#92400e', flexShrink: 0, whiteSpace: 'nowrap',
                                }}
                                title={`This check targets the step "${check.target_step}", which no longer exists in the workflow. It will SKIP during validation. Regenerate the plan or edit the check.`}
                              >
                                step no longer exists
                              </span>
                            )}
                          </div>
                          {check.description && (
                            <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>{check.description}</div>
                          )}
                        </>
                      )}
                    </div>
                    <div style={{ display: 'flex', gap: 'var(--workspace-space-4)', flexShrink: 0 }}>
                      {isEditing ? (
                        <>
                        <button type="button" aria-label="Cancel check edits" title="Cancel check edits"
                          onClick={() => { setEditingIdx(null); setError(null) }}
                          style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#526071' }}>
                          <X aria-hidden="true" style={{ width: 14, height: 14 }} />
                        </button>
                        <button
                          onClick={() => handleSaveEdit(idx)}
                          style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#15803d', display: 'flex' }}
                          title="Save"
                        >
                          <CheckCircle style={{ width: 14, height: 14 }} />
                        </button>
                        </>
                      ) : (
                        <button
                          type="button"
                          aria-label="Edit check"
                          onClick={() => handleStartEdit(idx)}
                          style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#526071', display: 'flex' }}
                          title="Edit check"
                        >
                          <Pencil style={{ width: 13, height: 13 }} />
                        </button>
                      )}
                      <button
                        type="button"
                        aria-label="Remove check"
                        onClick={() => handleDeletePlanCheck(idx)}
                        style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', color: '#526071', display: 'flex' }}
                        title="Remove check"
                      >
                        <X style={{ width: 14, height: 14 }} />
                      </button>
                    </div>
                  </div>
                )
              })}

              {/* Add check row */}
              {addingCheck ? (
                <div style={{ padding: "var(--workspace-space-12) var(--workspace-space-12)", borderTop: '1px solid #f3f4f6' }}>
                  <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', alignItems: 'center', marginBottom: 'var(--workspace-space-6)' }}>
                    <select
                      aria-label="Check category"
                      value={newCategory}
                      onChange={e => setNewCategory(e.target.value)}
                      style={{
                        padding: "var(--workspace-space-4) var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)', fontSize: 'var(--workspace-font-meta)', fontWeight: 600,
                        border: "1px solid var(--workspace-border)", cursor: 'pointer', fontFamily: 'inherit',
                      }}
                    >
                      <option value="completeness">completeness</option>
                      <option value="formatting">formatting</option>
                      <option value="content">content</option>
                      <option value="accuracy">accuracy</option>
                    </select>
                    <input
                      aria-label="Check name"
                      value={newName}
                      onChange={e => setNewName(e.target.value)}
                      placeholder="Check name..."
                      autoFocus
                      style={{
                        flex: 1, fontSize: 'var(--workspace-font-control)', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                        padding: "var(--workspace-space-4) var(--workspace-space-8)", fontFamily: 'inherit', outline: 'none',
                      }}
                      onKeyDown={e => { if (e.key === 'Enter' && newName.trim()) handleAddPlanCheck() }}
                    />
                  </div>
                  <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', alignItems: 'center' }}>
                    <input
                      aria-label="Check description"
                      value={newDesc}
                      onChange={e => setNewDesc(e.target.value)}
                      placeholder="Description: what should the evaluator look for..."
                      style={{
                        flex: 1, fontSize: 'var(--workspace-font-meta)', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)',
                        padding: "var(--workspace-space-4) var(--workspace-space-8)", fontFamily: 'inherit', outline: 'none',
                      }}
                      onKeyDown={e => { if (e.key === 'Enter' && newName.trim()) handleAddPlanCheck() }}
                    />
                    <button
                      onClick={handleAddPlanCheck}
                      disabled={!newName.trim()}
                      style={{
                        padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                        border: 'none', borderRadius: 'var(--workspace-radius-small)', cursor: newName.trim() ? 'pointer' : 'not-allowed',
                        backgroundColor: '#15803d', color: '#fff', opacity: newName.trim() ? 1 : 0.5,
                      }}
                    >
                      Add
                    </button>
                    <button
                      onClick={() => { setAddingCheck(false); setNewName(''); setNewDesc(''); setNewCategory('content') }}
                      style={{
                        padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
                        backgroundColor: '#fff', color: '#374151',
                      }}
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              ) : (
                <button
                  onClick={() => setAddingCheck(true)}
                  style={{
                    display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', padding: "var(--workspace-space-8) var(--workspace-space-12)",
                    width: '100%', background: 'none', border: 'none', borderTop: '1px solid #f3f4f6',
                    cursor: 'pointer', fontSize: 'var(--workspace-font-meta)', color: '#526071', fontFamily: 'inherit',
                  }}
                >
                  <Plus style={{ width: 13, height: 13 }} /> Add Check
                </button>
              )}
            </div>
          )}
        </div>

          </div>
          <div className="validation-continue"><button type="button" onClick={() => void selectStage('check')}>Continue to run &amp; results →</button></div>
        </section>
        <section hidden={stage !== 'check'} aria-label="Workflow run and results" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {/* ---- Run Buttons ---- */}
        <div style={{ display: 'flex', gap: 'var(--workspace-space-8)' }}>
          {hasInputs && hasChecks ? (
            <button
              onClick={handleRunAndValidate}
              disabled={isBusy}
              style={{
                flex: 1, padding: "var(--workspace-space-12) var(--workspace-space-20)", fontSize: 'var(--workspace-font-control)', fontWeight: 700, fontFamily: 'inherit',
                border: 'none', borderRadius: 'var(--workspace-radius-small)',
                cursor: isBusy ? 'not-allowed' : 'pointer',
                backgroundColor: 'var(--highlight-color, #eab308)',
                color: 'var(--highlight-text-color, #000)',
                opacity: isBusy ? 0.7 : 1,
                display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 'var(--workspace-space-8)',
              }}
            >
              {runPhase !== 'idle' && <Loader2 aria-hidden="true" style={{ width: 14, height: 14, animation: 'spin 1s linear infinite' }} />}
              {runPhase === 'running' ? runProgress
                : runPhase === 'validating' ? 'Evaluating output...'
                : 'Run check'}
            </button>
          ) : (
            <button
              onClick={handleValidate}
              disabled={isBusy || !workflowId || !hasChecks}
              style={{
                flex: 1, padding: "var(--workspace-space-12) var(--workspace-space-20)", fontSize: 'var(--workspace-font-control)', fontWeight: 700, fontFamily: 'inherit',
                border: 'none', borderRadius: 'var(--workspace-radius-small)',
                cursor: isBusy || !hasChecks ? 'not-allowed' : 'pointer',
                backgroundColor: 'var(--highlight-color, #eab308)',
                color: 'var(--highlight-text-color, #000)',
                opacity: isBusy || !hasChecks ? 0.5 : 1,
                display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 'var(--workspace-space-8)',
              }}
            >
              {validating && <Loader2 aria-hidden="true" style={{ width: 14, height: 14, animation: 'spin 1s linear infinite' }} />}
              {validating ? 'Evaluating output...' : 'Check latest run'}
            </button>
          )}
        </div>
        {!hasChecks && !planLoading && !generating && (
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', textAlign: 'center', marginTop: -8 }}>
            <button type="button" onClick={() => setStage('examples')}>Set up examples and quality checks</button>
          </div>
        )}

        {/* ---- Progress Display ---- */}
        {runPhase !== 'idle' && (
          <div aria-live="off" style={{
            border: '1px solid #dbeafe', borderRadius: 'var(--workspace-radius-large)', padding: 'var(--workspace-space-20)',
            backgroundColor: '#f0f5ff',
          }}>
            {/* Single terse live region — announces the phase only, not the whole ticking panel */}
            <span className="sr-only" role="status" aria-live="polite">
              {runPhase === 'running' ? 'Running workflow' : 'Evaluating quality checks'}
            </span>
            {/* Progress bar */}
            <div style={{
              height: 6, borderRadius: 3, backgroundColor: '#dbeafe',
              marginBottom: 'var(--workspace-space-16)', overflow: 'hidden',
            }}>
              <div style={{
                height: '100%', borderRadius: 3,
                backgroundColor: '#3b82f6',
                width: runPhase === 'validating' ? '90%' : '50%',
                transition: 'width 1s ease',
              }} />
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)', marginBottom: 'var(--workspace-space-12)' }}>
              <Loader2 aria-hidden="true" style={{ width: 16, height: 16, color: '#3b82f6', animation: 'spin 1s linear infinite', flexShrink: 0 }} />
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#1e40af' }}>
                  {runPhase === 'running' ? 'Running workflow' : 'Evaluating quality checks'}
                </div>
                <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#3b5998', marginTop: 'var(--workspace-space-2)' }}>
                  {runProgress}
                </div>
              </div>
            </div>

            <div style={{ display: 'flex', gap: 'var(--workspace-space-6)', flexWrap: 'wrap' }}>
              <span style={{
                fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-4) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)',
                backgroundColor: '#dbeafe', color: '#1e40af', fontWeight: 500,
              }}>
                {inputs.length} {inputs.length === 1 ? 'input' : 'inputs'}
              </span>
              <span style={{
                fontSize: 'var(--workspace-font-meta)', padding: "var(--workspace-space-4) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)',
                backgroundColor: '#dbeafe', color: '#1e40af', fontWeight: 500,
              }}>
                {planChecks.length} {planChecks.length === 1 ? 'check' : 'checks'}
              </span>
            </div>

            <div style={{ marginTop: 'var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
              Elapsed: {runElapsedValidate < 60 ? `${runElapsedValidate}s` : `${Math.floor(runElapsedValidate / 60)}m ${runElapsedValidate % 60}s`}
            </div>
          </div>
        )}

        {/* ---- Validation Results ---- */}
        {gradeInfo && (
          <>
            <section aria-label="Workflow validation review summary" className="validation-review-summary">
              <strong>{resultQuality.label} · {checks.filter(check => check.status === 'FAIL').length} failed · {checks.filter(check => check.status === 'WARN').length} need review · {checks.filter(check => check.status === 'SKIP').length} skipped</strong>
              <p>Compare failed checks with the expected output and source. Skipped checks provide no correctness evidence.</p>
            </section>
            {/* Check results */}
            <div style={{ border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', overflow: 'hidden' }}>
              <div style={{
                padding: "var(--workspace-space-12) var(--workspace-space-16)", backgroundColor: '#f9fafb',
                borderBottom: "1px solid var(--workspace-border)",
                fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#374151',
                textTransform: 'uppercase', letterSpacing: '0.05em',
              }}>
                Check Results
              </div>
              {[...checks].sort((a, b) => ['FAIL', 'WARN', 'SKIP', 'PASS'].indexOf(a.status) - ['FAIL', 'WARN', 'SKIP', 'PASS'].indexOf(b.status)).map((check, idx) => {
                const statusStyle = CHECK_STATUS_STYLES[check.status] || CHECK_STATUS_STYLES.SKIP
                return (
                  <div
                    key={check.check_id || idx}
                    style={{
                      display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-12)', padding: "var(--workspace-space-12) var(--workspace-space-16)",
                      borderBottom: idx < checks.length - 1 ? '1px solid #f3f4f6' : 'none',
                    }}
                  >
                    <span style={{
                      padding: "var(--workspace-space-2) var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)',
                      fontSize: 'var(--workspace-font-meta)', fontWeight: 700, letterSpacing: '0.05em',
                      backgroundColor: statusStyle.bg, color: statusStyle.text,
                      whiteSpace: 'nowrap', marginTop: 'var(--workspace-space-2)',
                    }}>
                      {check.status}
                    </span>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 500, color: '#202124' }}>{check.name}</div>
                      {check.detail && (
                        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)', lineHeight: 1.5 }}>{check.detail}</div>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
            {/* Evaluation summary */}
            <div style={{
              display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-16)', padding: 'var(--workspace-space-16)',
              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', backgroundColor: '#fff',
            }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#202124' }}>{resultQuality.label}</div>
                <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-2)' }}>{gradeInfo.summary}</div>
                <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-4)', lineHeight: 1.4 }}>
                  A <TermDef term="judge" theme="light">judge</TermDef> compared each step's output to your expected answers. Review the failed and skipped checks before using this workflow.
                </div>
                {resultPlanStale && (
                  <div
                    data-testid="stale-grade-caveat"
                    style={{
                      display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', marginTop: 'var(--workspace-space-6)',
                      fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#92400e',
                    }}
                  >
                    <AlertTriangle style={{ width: 12, height: 12, color: '#d97706', flexShrink: 0 }} />
                    Evaluated against an outdated plan. Regenerate the plan above and evaluate again.
                  </div>
                )}
              </div>
              <details className="validation-details">
                <summary>Scoring details</summary>
                <p>Recorded rubric grade: {gradeInfo.grade}</p>
                {gradeInfo.variancePts != null && (
                <div style={{
                  fontSize: 'var(--workspace-font-meta)', color: '#526071', whiteSpace: 'nowrap',
                  padding: "var(--workspace-space-4) var(--workspace-space-8)", backgroundColor: '#f3f4f6',
                  borderRadius: 'var(--workspace-radius-small)', fontFamily: 'inherit',
                }}
                title="95% confidence interval: how much the grade could swing on a re-evaluation, based on how often check verdicts flipped when re-judged.">
                  ± {gradeInfo.variancePts.toFixed(1)} pts
                </div>
              )}</details>
              <div style={{ display: 'flex', gap: 'var(--workspace-space-6)', flexShrink: 0 }}>
                <button
                  onClick={() => handleDownloadReport('md')}
                  title="Download the full validation report (Markdown)"
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                    padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                    borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                    color: '#374151', cursor: 'pointer',
                  }}
                >
                  <Download style={{ width: 13, height: 13 }} /> Report
                </button>
                <button
                  onClick={() => handleDownloadReport('json')}
                  title="Download the validation report data (JSON)"
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                    padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                    borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
                    color: '#526071', cursor: 'pointer',
                  }}
                >
                  JSON
                </button>
              </div>
            </div>

            {/* Deterministic diagnostics — surface structural problems the
                LLM judge can't reliably catch BEFORE the user debates the
                grade. Rendered above the LLM-derived cards so blockers
                jump out first. */}
            {staticDiagnostics.length > 0 && (
              <StaticDiagnosticsCard diagnostics={staticDiagnostics} />
            )}

            {/* No-workflow baseline lift — answers "is this workflow worth its complexity?" */}
            {baselineInfo && (
              <NoWorkflowLiftCard info={baselineInfo} />
            )}

            {/* Per-step breakdown — answers "which step is dragging the score?" */}
            {stepBreakdown.length > 0 && (
              <div id="step-breakdown">
                <StepBreakdownCard steps={stepBreakdown} />
              </div>
            )}

            {/* Improvement Suggestions */}
            {(checks.some(check => check.status === 'FAIL' || check.status === 'WARN') || !['A', 'B'].includes(gradeInfo.grade)) && (
              <div style={{
                border: '1px solid #fde68a', borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fffbeb',
              }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: (suggestions || loadingSuggestions) ? 12 : 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
                    <Sparkles style={{ width: 14, height: 14, color: '#d97706' }} />
                    <span style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#92400e' }}>Improvement Suggestions</span>
                  </div>
                  {!suggestions && !loadingSuggestions && (
                    <button
                      onClick={handleGetSuggestions}
                      disabled={loadingSuggestions}
                      style={{
                        display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                        padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                        borderRadius: 'var(--workspace-radius-small)', border: '1px solid #fde68a', backgroundColor: '#fff',
                        color: '#92400e', cursor: 'pointer',
                      }}
                    >
                      Get AI Suggestions
                    </button>
                  )}
                </div>
                {loadingSuggestions && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-control)', color: '#92400e' }}>
                    <Loader2 aria-hidden="true" style={{ width: 14, height: 14, animation: 'spin 1s linear infinite' }} />
                    Analyzing validation results...
                  </div>
                )}
                {suggestions && (
                  <div style={{ fontSize: 'var(--workspace-font-control)', color: '#78350f', lineHeight: 1.6, whiteSpace: 'pre-wrap' }}>
                    {suggestions}
                  </div>
                )}
              </div>
            )}

            {/* ---- Quality History Chart ---- */}
            {qualityHistory.length > 1 && (() => {
              const chartData = [...qualityHistory].reverse().map(r => ({
                date: new Date(r.created_at).toLocaleDateString(),
                score: Math.round(r.score),
                grade: r.grade || '?',
                passed: r.checks_passed,
                failed: r.checks_failed,
              }))
              const latestScore = chartData.length > 0 ? chartData[chartData.length - 1].score : 0
              const lineColor = latestScore >= 90 ? '#15803d' : latestScore >= 70 ? '#d97706' : '#b91c1c'
              return (
                <div style={{
                  border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: 'var(--workspace-space-16)', backgroundColor: '#fff',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', marginBottom: 'var(--workspace-space-12)' }}>
                    <TrendingUp style={{ width: 14, height: 14, color: '#526071' }} />
                    <span style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#202124' }}>Quality History</span>
                    <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>({qualityHistory.length} runs)</span>
                  </div>
                  <div style={{ width: '100%', height: 200 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={chartData} margin={{ top: 8, right: 8, bottom: 0, left: -20 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
                        <XAxis dataKey="date" tick={{ fontSize: 'var(--workspace-font-meta)', fill: '#6b7280' }} interval="preserveStartEnd" />
                        <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} interval={0} tick={{ fontSize: 'var(--workspace-font-meta)', fill: '#6b7280' }} />
                        <Tooltip
                          contentStyle={{ fontSize: 'var(--workspace-font-meta)', borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)" }}
                          formatter={(value, name) => {
                            if (name === 'score') return [`${Number(value ?? 0)}%`, 'Quality']
                            return [value, name]
                          }}
                          labelFormatter={(label, payload) => {
                            const item = payload?.[0]?.payload
                            if (item) return `${label} · ${qualityPresentation({ grade: item.grade }).label} (${item.passed}/${item.passed + item.failed} passed)`
                            return label
                          }}
                        />
                        <Line type="monotone" dataKey="score" stroke={lineColor} strokeWidth={2} dot={{ r: 2 }} name="score" />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>

                  {/* Expand toggle for run details */}
                  <button
                    type="button"
                    aria-expanded={historyExpanded}
                    onClick={() => setHistoryExpanded(!historyExpanded)}
                    style={{
                      display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)', marginTop: 'var(--workspace-space-8)',
                      fontSize: 'var(--workspace-font-meta)', color: '#526071', background: 'none', border: 'none',
                      cursor: 'pointer', padding: "var(--workspace-space-4) 0", fontFamily: 'inherit',
                    }}
                  >
                    {historyExpanded
                      ? <ChevronDown style={{ width: 12, height: 12 }} />
                      : <ChevronRight style={{ width: 12, height: 12 }} />}
                    {historyExpanded ? 'Hide run details' : 'Show all runs'}
                  </button>

                  {/* Collapsible run comparison table */}
                  {historyExpanded && (
                    <table style={{ width: '100%', fontSize: 'var(--workspace-font-meta)', borderCollapse: 'collapse', marginTop: 'var(--workspace-space-4)' }}>
                      <thead>
                        <tr style={{ borderBottom: "1px solid var(--workspace-border)" }}>
                          <th style={{ width: 20, padding: "var(--workspace-space-4) var(--workspace-space-2)" }} />
                          <th style={{ textAlign: 'left', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Date</th>
                          <th style={{ textAlign: 'right', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Score</th>
                          <th style={{ textAlign: 'center', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Grade</th>
                          <th style={{ textAlign: 'right', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Checks</th>
                          <th style={{ textAlign: 'left', padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontWeight: 500 }}>Model</th>
                        </tr>
                      </thead>
                      <tbody>
                        {qualityHistory.map((run) => {
                          const scoreColor = run.score >= 90 ? '#059669' : run.score >= 70 ? '#d97706' : '#b91c1c'
                          const gc = run.grade ? (GRADE_COLORS[run.grade] || GRADE_COLORS.F) : GRADE_COLORS.F
                          const isExpanded = expandedRunId === run.uuid
                          return (
                            <React.Fragment key={run.uuid}>
                              <tr
                                tabIndex={0}
                                aria-expanded={isExpanded}
                                style={{ borderBottom: '1px solid #f3f4f6', cursor: 'pointer' }}
                                onClick={() => setExpandedRunId(isExpanded ? null : run.uuid)}
                                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setExpandedRunId(isExpanded ? null : run.uuid) } }}
                              >
                                <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-2)", color: '#526071' }}>
                                  {isExpanded
                                    ? <ChevronDown style={{ width: 12, height: 12 }} />
                                    : <ChevronRight style={{ width: 12, height: 12 }} />}
                                </td>
                                <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#374151' }}>
                                  {new Date(run.created_at).toLocaleDateString()}
                                </td>
                                <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", textAlign: 'right', fontWeight: 600, color: scoreColor }}>
                                  {Math.round(run.score)}
                                </td>
                                <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", textAlign: 'center' }}>
                                  <span style={{
                                    display: 'inline-block', padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)',
                                    backgroundColor: gc.bg, color: gc.text, fontSize: 'var(--workspace-font-meta)', fontWeight: 700,
                                  }}>
                                    {run.grade || '-'}
                                  </span>
                                </td>
                                <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", textAlign: 'right', color: '#374151' }}>
                                  {run.checks_passed}/{run.checks_passed + run.checks_failed}
                                </td>
                                <td style={{ padding: "var(--workspace-space-4) var(--workspace-space-6)", color: '#526071', fontSize: 'var(--workspace-font-meta)' }}>
                                  {run.model || '-'}
                                </td>
                              </tr>
                              {isExpanded && (
                                <tr>
                                  <td colSpan={6} style={{ padding: "var(--workspace-space-8) var(--workspace-space-6) var(--workspace-space-12) var(--workspace-space-24)", backgroundColor: '#f9fafb' }}>
                                    <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', lineHeight: 1.6 }}>
                                      <div><strong>Checks passed:</strong> {run.checks_passed}</div>
                                      <div><strong>Checks failed:</strong> {run.checks_failed}</div>
                                      <div><strong>Total checks:</strong> {run.num_checks}</div>
                                      {run.model && <div><strong>Model:</strong> {run.model}</div>}
                                    </div>
                                  </td>
                                </tr>
                              )}
                            </React.Fragment>
                          )
                        })}
                      </tbody>
                    </table>
                  )}
                </div>
              )
            })()}

            {/* Share — offered at any score; the server takes any score */}
            {workflowId && (
              <EditorShareCallout
                itemKind="workflow"
                itemId={workflowId}
                itemTitle={itemTitle}
                kindNoun="workflow"
                score={qualityHistory.length > 0 ? qualityHistory[0].score : null}
                verified={verified}
              />
            )}

          </>
        )}

        </section>
        <section hidden={stage !== 'improve'} aria-label="Advanced: tune workflow">
          <h3 style={{ fontWeight: 600 }}>Improve workflow</h3>
          <p style={{ fontSize: 'var(--workspace-font-meta)', color: '#59616b', marginBlock: 8 }}>Optional: compare alternative settings using additional model calls. Review the wizard’s budget, grader and application options before starting. Routine checks above evaluate current settings and record quality history. Tuning can propose or apply different settings according to the options you choose.</p>
        {workflowId && (
          <WorkflowAutovalidatePanel
            workflowId={workflowId}
            canManage={canValidate}
            canApply={canApply}
            testDataSummary={{
              inputs: inputs.length,
              expectedOutputs: expectedOutputs.length,
              checks: planChecks.length,
            }}
            onOpenTestData={() => setStage('examples')}
          />
        )}

        </section>
      </div>

      {/* Document Picker Dialog */}
      {showDocPicker && (
        <DocumentPickerDialog
          onSelect={addDocuments}
          onClose={() => setShowDocPicker(false)}
          excludeUuids={inputs.filter(i => i.document_uuid).map(i => i.document_uuid!)}
        />
      )}

      {/* ---- Test-case proposal modal ---- */}
      {proposalsOpen && (
        <div
          onClick={() => !proposalsLoading && setProposalsOpen(false)}
          style={{
            position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.5)',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            zIndex: 100,
          }}
        >
          <div
            onClick={e => e.stopPropagation()}
            style={{
              background: '#fff', borderRadius: 'var(--workspace-radius-large)', padding: 'var(--workspace-space-24)',
              maxWidth: 720, width: '90%', maxHeight: '85vh', overflowY: 'auto',
              boxShadow: '0 20px 25px -5px rgb(0 0 0 / 0.1)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 'var(--workspace-space-12)' }}>
              <div>
                <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: '#111827' }}>
                  Suggest test cases from past runs
                </div>
                <div style={{ fontSize: 'var(--workspace-font-control)', color: '#526071', marginTop: 'var(--workspace-space-4)' }}>
                  Select the runs you want to keep as expected outputs. The optimizer will
                  score trial configurations against each one.
                </div>
              </div>
              <button
                type="button"
                aria-label="Close"
                onClick={() => !proposalsLoading && setProposalsOpen(false)}
                disabled={proposalsLoading}
                style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#526071', padding: 'var(--workspace-space-4)' }}
              >
                <X style={{ width: 18, height: 18 }} />
              </button>
            </div>

            {proposalsError && (
              <div role="alert" style={{
                padding: "var(--workspace-space-8) var(--workspace-space-12)", background: '#fee2e2', color: '#991b1b',
                borderRadius: 'var(--workspace-radius-small)', fontSize: 'var(--workspace-font-control)', marginBottom: 'var(--workspace-space-12)',
              }}>
                {proposalsError}
              </div>
            )}

            {proposalsLoading && proposals.length === 0 ? (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 'var(--workspace-space-32)', gap: 'var(--workspace-space-8)', color: '#526071' }}>
                <Loader2 aria-hidden="true" style={{ width: 16, height: 16, animation: 'spin 1s linear infinite' }} />
                <span style={{ fontSize: 'var(--workspace-font-control)' }}>Scoring candidates…</span>
              </div>
            ) : proposalsNote ? (
              <div style={{
                padding: 'var(--workspace-space-16)', background: '#f9fafb', borderRadius: 'var(--workspace-radius-medium)',
                fontSize: 'var(--workspace-font-control)', color: '#526071',
              }}>
                {proposalsNote}
              </div>
            ) : proposals.length === 0 ? (
              <div style={{ padding: 'var(--workspace-space-16)', fontSize: 'var(--workspace-font-control)', color: '#526071' }}>
                No candidates found.
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-12)' }}>
                {proposals.map((p, idx) => (
                  <div
                    key={p.session_id}
                    style={{
                      border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: 'var(--workspace-space-12)',
                      backgroundColor: p.selected ? '#f0fdf4' : '#fff',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-12)' }}>
                      <input
                        aria-label="Select test case"
                        type="checkbox"
                        checked={p.selected}
                        onChange={e => {
                          const next = [...proposals]
                          next[idx] = { ...p, selected: e.target.checked }
                          setProposals(next)
                        }}
                        style={{ marginTop: 'var(--workspace-space-4)' }}
                      />
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', alignItems: 'center', marginBottom: 'var(--workspace-space-4)' }}>
                          <input
                            aria-label="Test case label"
                            value={p.editedLabel}
                            onChange={e => {
                              const next = [...proposals]
                              next[idx] = { ...p, editedLabel: e.target.value }
                              setProposals(next)
                            }}
                            style={{
                              flex: 1, fontSize: 'var(--workspace-font-control)', fontWeight: 500, color: '#111827',
                              border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-4) var(--workspace-space-8)",
                              fontFamily: 'inherit', outline: 'none',
                            }}
                          />
                          <span style={{
                            fontSize: 'var(--workspace-font-meta)', fontWeight: 700, letterSpacing: '0.05em', textTransform: 'uppercase',
                            padding: "var(--workspace-space-2) var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)',
                            background: p.confidence >= 0.7 ? '#dcfce7' : p.confidence >= 0.4 ? '#fef3c7' : '#fee2e2',
                            color: p.confidence >= 0.7 ? '#15803d' : p.confidence >= 0.4 ? '#92400e' : '#991b1b',
                          }}>
                            {Math.round(p.confidence * 100)}% confidence
                          </span>
                        </div>
                        {p.why && (
                          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', fontStyle: 'italic', marginBottom: 'var(--workspace-space-6)' }}>
                            {p.why}
                          </div>
                        )}
                        <div style={{
                          fontSize: 'var(--workspace-font-meta)', color: '#374151', background: '#f9fafb',
                          padding: "var(--workspace-space-6) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-small)', fontFamily: 'monospace',
                          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'pre-wrap',
                          display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical',
                        }}>
                          {p.output_preview.slice(0, 400)}
                        </div>
                        <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-4)' }}>
                          {p.output_length} chars · session {p.session_id.slice(0, 8)}
                        </div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 'var(--workspace-space-8)', marginTop: 'var(--workspace-space-16)' }}>
              <button
                onClick={() => setProposalsOpen(false)}
                disabled={proposalsLoading}
                style={{
                  padding: "var(--workspace-space-6) var(--workspace-space-16)", borderRadius: 'var(--workspace-radius-small)',
                  background: '#fff', color: '#374151', border: "1px solid var(--workspace-border)",
                  fontSize: 'var(--workspace-font-control)', fontWeight: 500, cursor: proposalsLoading ? 'wait' : 'pointer',
                }}
              >
                Cancel
              </button>
              {proposals.length > 0 && (
                <button
                  onClick={handleAcceptProposals}
                  disabled={proposalsLoading || proposals.filter(p => p.selected).length === 0}
                  style={{
                    padding: "var(--workspace-space-6) var(--workspace-space-16)", borderRadius: 'var(--workspace-radius-small)',
                    background: '#15803d', color: '#fff', border: 'none',
                    fontSize: 'var(--workspace-font-control)', fontWeight: 600,
                    cursor: proposalsLoading || proposals.filter(p => p.selected).length === 0 ? 'not-allowed' : 'pointer',
                    opacity: proposalsLoading || proposals.filter(p => p.selected).length === 0 ? 0.6 : 1,
                  }}
                >
                  {proposalsLoading
                    ? 'Saving…'
                    : `Save ${proposals.filter(p => p.selected).length} test case${proposals.filter(p => p.selected).length === 1 ? '' : 's'}`}
                </button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

/* ── Advanced Tab ── */

function AdvancedToolCard({
  title,
  description,
  onClick,
  disabled = false,
  disabledReason,
  style,
}: {
  title: string
  description: string
  onClick: () => void
  disabled?: boolean
  disabledReason?: string
  style?: CSSProperties
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      title={disabled ? disabledReason : undefined}
      style={{
        display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-6)', padding: 'var(--workspace-space-16)',
        border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)',
        backgroundColor: disabled ? '#f9fafb' : '#fff',
        cursor: disabled ? 'not-allowed' : 'pointer',
        opacity: disabled ? 0.6 : 1,
        textAlign: 'left', fontFamily: 'inherit',
        transition: 'box-shadow 0.15s', ...style,
      }}
    >
      <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#202124' }}>{title}</div>
      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#5f6368', lineHeight: 1.4 }}>
        {disabled && disabledReason ? disabledReason : description}
      </div>
    </button>
  )
}

function AdvancedTab({
  workflowId,
  hasSteps,
  onImportDefinition,
  onExportDefinition,
}: {
  workflowId: string
  hasSteps: boolean
  onImportDefinition: () => void
  onExportDefinition: () => void
}) {
  return (
    <div style={{ padding: 'var(--workspace-space-24)', display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-16)' }}>
      {/* Import / Export Definition — import stays available with no steps,
          since importing is one way to fill an empty workflow. */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 'var(--workspace-space-16)' }}>
        <AdvancedToolCard
          title="Import Definition"
          description="Replace this workflow's steps and configuration with the contents of an exported JSON file"
          onClick={onImportDefinition}
        />
        <AdvancedToolCard
          title="Export Definition"
          description="Download as a shareable JSON file"
          onClick={onExportDefinition}
          disabled={!hasSteps}
          disabledReason="Add at least one step before exporting — there is nothing to share yet"
        />
      </div>

      {hasSteps ? (
        <WorkflowApiSection workflowId={workflowId} />
      ) : (
        <div style={{
          padding: 'var(--workspace-space-16)', backgroundColor: '#f9fafb', borderRadius: 'var(--workspace-radius-medium)',
          border: "1px solid var(--workspace-border)", display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)',
        }}>
          <Info style={{ width: 16, height: 16, color: '#526071', flexShrink: 0 }} />
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', lineHeight: 1.5 }}>
            Add at least one step to run this workflow via the API. Instructions
            and code samples appear here once it does something.
          </div>
        </div>
      )}
    </div>
  )
}

/* Shown in place of a tab whose whole purpose needs steps to exist. */
function NoStepsNotice({
  headline,
  body,
  actionLabel,
  onAction,
}: {
  headline: string
  body: string
  actionLabel?: string
  onAction?: () => void
}) {
  return (
    <div style={{ padding: 'var(--workspace-space-24)' }}>
      <div style={{
        padding: 'var(--workspace-space-24)', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)',
        backgroundColor: '#fafafa', display: 'flex', gap: 'var(--workspace-space-12)', alignItems: 'flex-start',
      }}>
        <ClipboardCheck style={{ width: 20, height: 20, color: '#526071', flexShrink: 0, marginTop: 'var(--workspace-space-2)' }} />
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#202124' }}>{headline}</div>
          <div style={{ fontSize: 'var(--workspace-font-control)', color: '#5f6368', marginTop: 'var(--workspace-space-6)', lineHeight: 1.5 }}>{body}</div>
          {actionLabel && onAction && (
            <button
              type="button"
              onClick={onAction}
              style={{
                marginTop: 'var(--workspace-space-16)', padding: "var(--workspace-space-6) var(--workspace-space-16)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600,
                fontFamily: 'inherit', borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)",
                backgroundColor: '#fff', color: '#374151', cursor: 'pointer',
              }}
            >
              {actionLabel}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

function WorkflowApiSection({ workflowId }: { workflowId: string }) {
  const [lang, setLang] = useState<'python' | 'curl'>('python')
  const [copied, setCopied] = useState<string | null>(null)

  const baseUrl = window.location.origin
  const endpoint = `${baseUrl}/api/workflows/run-integrated`
  const statusEndpoint = `${baseUrl}/api/workflows/status?session_id={session_id}`

  const copyToClipboard = (text: string, id: string) => {
    navigator.clipboard.writeText(text)
    setCopied(id)
    setTimeout(() => setCopied(null), 2000)
  }

  const pythonFileSnippet = `import requests

response = requests.post(
    "${endpoint}",
    headers={"x-api-key": "YOUR_API_KEY"},
    data={"workflow_id": "${workflowId}"},
    files=[
        ("files", ("document.pdf", open("document.pdf", "rb"), "application/pdf")),
        # Add more files as needed
    ],
)
print(response.json())`

  const curlFileSnippet = `# Use an absolute path for the file. With a bare filename, curl resolves
# the path against your current working directory — if the file isn't there
# curl prints a warning to stderr but still POSTs an empty body, which the
# server will reject as a 400.
curl -X POST "${endpoint}" \\
  -H "x-api-key: YOUR_API_KEY" \\
  -F "workflow_id=${workflowId}" \\
  -F "files=@/absolute/path/to/document.pdf"`

  const statusSnippet = lang === 'python'
    ? `# Poll workflow status using the session_id returned above
response = requests.get(
    "${baseUrl}/api/workflows/status",
    headers={"x-api-key": "YOUR_API_KEY"},
    params={"session_id": "SESSION_ID_FROM_RESPONSE"},
)
print(response.json())`
    : `curl "${baseUrl}/api/workflows/status?session_id=SESSION_ID_FROM_RESPONSE" \\
  -H "x-api-key: YOUR_API_KEY"`

  const responseExample = `{
  "status": "queued",
  "activity_id": "...",
  "session_id": "..."
}`

  const codeBlockStyle: CSSProperties = {
    padding: "var(--workspace-space-16) var(--workspace-space-16)", backgroundColor: '#1a1a2e', borderRadius: 'var(--workspace-radius-small)',
    fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
    fontSize: 'var(--workspace-font-meta)', color: '#e2e8f0', whiteSpace: 'pre', overflowX: 'auto',
    lineHeight: 1.6, position: 'relative',
  }

  const tabStyle = (active: boolean): CSSProperties => ({
    padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
    borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer', border: 'none',
    backgroundColor: active ? '#1d4ed8' : '#e5e7eb',
    color: active ? '#fff' : '#4b5563',
  })

  return (
    <div style={{ padding: 'var(--workspace-space-16)', backgroundColor: '#f9fafb', borderRadius: 'var(--workspace-radius-medium)', border: "1px solid var(--workspace-border)" }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-12)' }}>
        <label style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: '#374151' }}>
          Run this workflow via API
        </label>
        <div role="tablist" aria-label="Code sample language" style={{ display: 'flex', gap: 'var(--workspace-space-4)' }}>
          <button type="button" role="tab" id="api-lang-python" aria-selected={lang === 'python'} aria-controls="api-tabpanel" tabIndex={lang === 'python' ? 0 : -1} onClick={() => setLang('python')} style={tabStyle(lang === 'python')}>Python</button>
          <button type="button" role="tab" id="api-lang-curl" aria-selected={lang === 'curl'} aria-controls="api-tabpanel" tabIndex={lang === 'curl' ? 0 : -1} onClick={() => setLang('curl')} style={tabStyle(lang === 'curl')}>cURL</button>
        </div>
      </div>

      <div id="api-tabpanel" role="tabpanel" aria-labelledby={`api-lang-${lang}`}>

      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-16)', lineHeight: 1.6 }}>
        Trigger this workflow directly from any HTTP client. The endpoint queues the run asynchronously
        and returns a <code>session_id</code> you can poll for status. Requires an API key; generate one from{' '}
        <strong>My Account</strong> in the top-right menu. Rate-limited to 10 requests/minute.
      </div>

      <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
        <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-6)' }}>
          Endpoint
        </div>
        <div style={{ ...codeBlockStyle, whiteSpace: 'nowrap' }}>
          <span style={{ color: '#22d3ee' }}>POST</span>{' '}{endpoint}
        </div>
      </div>

      <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
        <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-6)' }}>
          This workflow's ID
        </div>
        <div style={{ ...codeBlockStyle, whiteSpace: 'nowrap' }}>
          {workflowId}
        </div>
      </div>

      <WorkflowApiCodeBlock
        title="Upload files"
        code={lang === 'python' ? pythonFileSnippet : curlFileSnippet}
        id="files"
        copied={copied}
        onCopy={copyToClipboard}
        style={codeBlockStyle}
      />

      <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
        <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-6)' }}>
          Response
        </div>
        <div style={codeBlockStyle}>{responseExample}</div>
      </div>

      <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
        <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 'var(--workspace-space-6)' }}>
          Status lookup
        </div>
        <div style={{ ...codeBlockStyle, whiteSpace: 'nowrap', marginBottom: 'var(--workspace-space-8)' }}>
          <span style={{ color: '#22d3ee' }}>GET</span>{' '}{statusEndpoint}
        </div>
        <WorkflowApiCodeBlock
          title="Poll a session"
          code={statusSnippet}
          id="status"
          copied={copied}
          onCopy={copyToClipboard}
          style={codeBlockStyle}
        />
      </div>

      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', lineHeight: 1.6, marginTop: 'var(--workspace-space-8)' }}>
        Parameters: <code>workflow_id</code> (required) and one or more <code>files</code> (multipart uploads).
        At least one file must be provided.
      </div>

      <div style={{ fontSize: 11, color: '#6b7280', lineHeight: 1.6, marginTop: 8 }}>
        Every status field, including <code>run_metadata</code> (the models and settings each run used), is
        described in the{' '}
        <a
          href="https://github.com/ui-insight/vandalizer/blob/main/docs/api.md#get-apiworkflowsstatus"
          target="_blank"
          rel="noopener noreferrer"
          style={{ color: '#2563eb' }}
        >
          workflow API reference
        </a>.
      </div>
      </div>
    </div>
  )
}

function WorkflowApiCodeBlock({ title, code, id, copied, onCopy, style }: {
  title: string; code: string; id: string; copied: string | null;
  onCopy: (text: string, id: string) => void; style: CSSProperties;
}) {
  return (
    <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--workspace-space-6)' }}>
        <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#526071', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
          {title}
        </div>
        <button
          onClick={() => onCopy(code, id)}
          style={{
            display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)', padding: "var(--workspace-space-2) var(--workspace-space-8)", fontSize: 'var(--workspace-font-meta)',
            fontWeight: 500, fontFamily: 'inherit', borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
            border: "1px solid var(--workspace-border)", backgroundColor: '#fff',
            color: copied === id ? '#15803d' : '#6b7280',
          }}
        >
          {copied === id ? <Check style={{ width: 12, height: 12 }} /> : <Copy style={{ width: 12, height: 12 }} />}
          {copied === id ? 'Copied' : 'Copy'}
        </button>
      </div>
      <div style={style}>{code}</div>
    </div>
  )
}


/**
 * No-workflow baseline lift card. Answers "is this workflow worth its complexity?"
 *
 * Positive lift = workflow earns its complexity. Zero or negative = a single
 * LLM prompt does about as well, suggesting the workflow may not be pulling
 * its weight. We don't propose deleting — just surface the number so the
 * user can decide.
 */
function NoWorkflowLiftCard({
  info,
}: {
  info: { baselineScore: number; workflowScore: number; lift: number }
}) {
  const { baselineScore, workflowScore, lift } = info
  const liftPositive = lift > 5
  const liftNeutral = lift >= -5 && lift <= 5
  const liftColor = liftPositive ? '#15803d' : liftNeutral ? '#d97706' : '#b91c1c'
  const liftBg = liftPositive ? '#f0fdf4' : liftNeutral ? '#fffbeb' : '#fef2f2'
  const liftBorder = liftPositive ? '#bbf7d0' : liftNeutral ? '#fde68a' : '#fecaca'

  const verdict = liftPositive
    ? 'Your workflow is earning its complexity'
    : liftNeutral
      ? 'A single LLM prompt does about as well'
      : 'A single LLM prompt is doing better'
  const explanation = liftPositive
    ? 'The multi-step workflow scores meaningfully better than just asking the AI directly. The orchestration is doing real work.'
    : liftNeutral
      ? "For this validation run, the workflow and a single prompt land in the same range. Consider whether the workflow's complexity is worth maintaining."
      : 'A single LLM prompt scored higher than your workflow on this validation run. Worth investigating: the workflow may have a step that hurts more than it helps.'

  return (
    <div style={{
      padding: 'var(--workspace-space-16)', border: `1px solid ${liftBorder}`, borderRadius: 'var(--workspace-radius-medium)',
      backgroundColor: liftBg,
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-12)' }}>
        <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: liftColor }}>
          {verdict}
        </div>
        <span style={{
          marginLeft: 'auto', fontSize: 'var(--workspace-font-section-title)', fontWeight: 800, color: liftColor,
        }}>
          {lift > 0 ? '+' : ''}{lift.toFixed(0)} pts
        </span>
      </div>
      <div style={{ display: 'flex', gap: 'var(--workspace-space-20)', marginBottom: 'var(--workspace-space-12)' }}>
        <ScoreRow label="Your workflow" score={workflowScore} color="#3b82f6" />
        <ScoreRow label="No workflow (single prompt)" score={baselineScore} color="#9ca3af" />
      </div>
      <p style={{ margin: "0 0 var(--workspace-space-12) 0", fontSize: 'var(--workspace-font-meta)', color: '#4b5563', lineHeight: 1.5 }}>
        {explanation}
      </p>
      <button
        onClick={() => {
          const el = document.getElementById('step-breakdown')
          if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
        }}
        style={{
          background: 'transparent', border: 'none', padding: 0,
          fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
          color: liftColor, cursor: 'pointer',
          textDecoration: 'underline dotted', textUnderlineOffset: 3,
        }}
      >
        See per-step quality →
      </button>
    </div>
  )
}


function ScoreRow({ label, score, color }: { label: string; score: number; color: string }) {
  return (
    <div>
      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginBottom: 'var(--workspace-space-2)' }}>{label}</div>
      <div style={{ fontSize: 'var(--workspace-font-section-title)', fontWeight: 700, color }}>
        {score.toFixed(0)}%
      </div>
    </div>
  )
}


/**
 * Per-step quality breakdown card. Surfaces which step is weakest so the user
 * has a focused starting point for fixes, instead of a single grade with no
 * actionable target.
 *
 * Each row: step name + score bar + status counts (pass / warn / fail / skip).
 * Score color follows the same green / amber / red banding as the overall grade.
 */

/**
 * Deterministic diagnostics card — structural and runtime issues the LLM
 * judge can't reliably catch (dangling search-set refs, prompt-references-
 * unproduced-field, empty / error-shaped step outputs, claimed-JSON that
 * doesn't parse, plan staleness, hallucinated extractions).
 *
 * Ordered: errors first (blockers), warnings second (drift / advisories).
 * Each item shows the level, the message, and the affected step when
 * available. Friendlier copy than the raw code so the panel reads like
 * a checklist instead of a log dump.
 */
function StaticDiagnosticsCard({
  diagnostics,
}: {
  diagnostics: Array<{
    code: string
    level: 'error' | 'warning' | 'info'
    message: string
    target_step?: string | null
  }>
}) {
  const errors = diagnostics.filter(d => d.level === 'error')
  const warnings = diagnostics.filter(d => d.level === 'warning')
  const info = diagnostics.filter(d => d.level === 'info')
  const ordered = [...errors, ...warnings, ...info]
  const headerColor = errors.length > 0 ? '#b91c1c' : warnings.length > 0 ? '#d97706' : '#6b7280'
  const headerBg = errors.length > 0 ? '#fef2f2' : warnings.length > 0 ? '#fffbeb' : '#f9fafb'
  const headerBorder = errors.length > 0 ? '#fecaca' : warnings.length > 0 ? '#fde68a' : '#e5e7eb'
  const headerText = errors.length > 0
    ? `${errors.length} blocker${errors.length === 1 ? '' : 's'}${warnings.length ? `, ${warnings.length} warning${warnings.length === 1 ? '' : 's'}` : ''}`
    : warnings.length > 0
      ? `${warnings.length} warning${warnings.length === 1 ? '' : 's'}`
      : `${info.length} note${info.length === 1 ? '' : 's'}`

  return (
    <div style={{
      padding: 'var(--workspace-space-16)', border: `1px solid ${headerBorder}`, borderRadius: 'var(--workspace-radius-medium)',
      backgroundColor: headerBg,
    }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-12)' }}>
        <span style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: headerColor }}>
          Structural diagnostics
        </span>
        <span style={{ fontSize: 'var(--workspace-font-meta)', color: headerColor }}>
          {headerText}: these are deterministic checks, independent of the LLM judge.
        </span>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-8)' }}>
        {ordered.map((d, i) => (
          <DiagnosticRow key={`${d.code}-${i}`} diagnostic={d} />
        ))}
      </div>
    </div>
  )
}


// Plain-language title + suggested fix for each diagnostic code. The backend
// emits prose messages that are already specific (step names, field names);
// these complement that with a short label the eye lands on first, and a
// concrete "what to do" so a beginner has a forward path beyond "ask AI".
const DIAGNOSTIC_GUIDE: Record<string, { title: string; howToFix: string }> = {
  dangling_search_set: {
    title: 'Step points at a search set that no longer exists',
    howToFix: 'Open the extraction step and re-select a current search set, or remove the step.',
  },
  prompt_unproduced_field: {
    title: "Step references data that isn't created yet",
    howToFix: 'Add or reorder an extraction step earlier in the workflow that produces these fields, or remove the reference from the prompt.',
  },
  invalid_json_output: {
    title: "Step said it returned JSON, but the output isn't valid JSON",
    howToFix: 'Tighten the prompt to insist on raw JSON only (no prose, no markdown fences), or switch to a model better at structured output.',
  },
  ungrounded_extracted_value: {
    title: "Output value doesn't appear in the source document",
    howToFix: 'Spot-check this field against the source. If the value is wrong, the model is guessing, so try a stricter prompt or a more capable model.',
  },
  low_source_grounding: {
    title: 'Many output values are missing from the source: likely guessing',
    howToFix: 'Treat this step as unreliable until investigated. Inspect a few documents, then tighten the prompt or change the model.',
  },
  plan_stale_target_step: {
    title: 'Validation plan was written for an older version of this workflow',
    howToFix: 'Click Regenerate to refresh the plan against your current steps.',
  },
  plan_substantially_stale: {
    title: 'Validation plan is out of date with the workflow',
    howToFix: 'Click Regenerate. Most of your checks point at steps that no longer exist.',
  },
  empty_step_output: {
    title: 'Step produced an empty output',
    howToFix: 'Re-run the workflow with logging on, or test the step in isolation. The judge cannot tell empty from missing.',
  },
  error_shaped_step_output: {
    title: 'Step output looks like an error message, not a real result',
    howToFix: 'Check the model or API for failures. The step almost certainly errored at runtime.',
  },
}

function DiagnosticRow({
  diagnostic,
}: {
  diagnostic: {
    code: string
    level: 'error' | 'warning' | 'info'
    message: string
    target_step?: string | null
  }
}) {
  const [expanded, setExpanded] = useState(false)
  const color = diagnostic.level === 'error' ? '#b91c1c' : diagnostic.level === 'warning' ? '#d97706' : '#1d4ed8'
  const Icon = diagnostic.level === 'error' ? XCircle : diagnostic.level === 'warning' ? AlertTriangle : Info
  const guide = DIAGNOSTIC_GUIDE[diagnostic.code]
  return (
    <div style={{
      display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-12)',
      padding: "var(--workspace-space-8) var(--workspace-space-12)", backgroundColor: '#fff',
      border: `1px solid ${color}33`, borderRadius: 'var(--workspace-radius-small)',
    }}>
      <Icon style={{ width: 16, height: 16, color, flexShrink: 0, marginTop: 'var(--workspace-space-2)' }} />
      <div style={{ flex: 1, minWidth: 0 }}>
        {guide ? (
          <>
            <div style={{ fontSize: 'var(--workspace-font-control)', color: '#1f2937', fontWeight: 600, lineHeight: 1.4 }}>
              {guide.title}
            </div>
            <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#4b5563', marginTop: 'var(--workspace-space-4)', lineHeight: 1.5 }}>
              {diagnostic.message}
            </div>
          </>
        ) : (
          <div style={{ fontSize: 'var(--workspace-font-control)', color: '#1f2937', lineHeight: 1.5 }}>
            {diagnostic.message}
          </div>
        )}
        {diagnostic.target_step && (
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071', marginTop: 'var(--workspace-space-4)' }}>
            Step: {diagnostic.target_step}
          </div>
        )}
        {guide && (
          <>
            <button
              type="button"
              onClick={() => setExpanded(v => !v)}
              style={{
                marginTop: 'var(--workspace-space-6)', padding: 0, background: 'transparent', border: 'none',
                color: '#7c3aed', fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
              }}
              aria-expanded={expanded}
            >
              {expanded ? <ChevronDown style={{ width: 11, height: 11 }} /> : <ChevronRight style={{ width: 11, height: 11 }} />}
              How to fix
            </button>
            {expanded && (
              <div style={{
                marginTop: 'var(--workspace-space-4)', padding: "var(--workspace-space-6) var(--workspace-space-12)",
                fontSize: 'var(--workspace-font-meta)', color: '#374151', lineHeight: 1.5,
                background: '#f9fafb', borderRadius: 'var(--workspace-radius-small)',
                border: "1px solid var(--workspace-border)",
              }}>
                {guide.howToFix}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}


function StepBreakdownCard({
  steps,
}: {
  steps: Array<{
    step: string
    score: number
    pass: number
    warn: number
    fail: number
    skip: number
    total: number
    evaluated: number
    variance?: number | null
  }>
}) {
  // Highlight the worst step so the user knows where to look first
  const worst = steps.reduce((a, b) => (a.score <= b.score ? a : b))
  const allStrong = steps.every(s => s.score >= 85)

  return (
    <div style={{
      padding: 'var(--workspace-space-16)', border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)',
      backgroundColor: '#fff',
    }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-12)' }}>
        <span style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#202124' }}>
          Per-step quality
        </span>
        <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
          {allStrong
            ? 'Every step is performing well.'
            : `Weakest: ${worst.step}`}
        </span>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-8)' }}>
        {steps.map(s => (
          <StepRow key={s.step} step={s} isWorst={!allStrong && s.step === worst.step} />
        ))}
      </div>
    </div>
  )
}


function StepRow({
  step, isWorst,
}: {
  step: { step: string; score: number; pass: number; warn: number; fail: number; skip: number; evaluated: number; variance?: number | null }
  isWorst: boolean
}) {
  const color = scoreColorForStep(step.score)
  // 95% CI in points — same conversion as the workflow-level badge.
  const variancePts = step.variance != null ? step.variance * 1.96 * 100 : null
  return (
    <div style={{
      display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)',
      padding: "var(--workspace-space-8) var(--workspace-space-12)",
      backgroundColor: isWorst ? '#fef2f2' : '#f9fafb',
      border: '1px solid ' + (isWorst ? '#fecaca' : '#e5e7eb'),
      borderRadius: 'var(--workspace-radius-small)',
    }}>
      <div style={{ minWidth: 140, fontSize: 'var(--workspace-font-control)', fontWeight: 500, color: '#1f2937' }}>
        {step.step}
      </div>
      {/* Score bar */}
      <div style={{ flex: 1, height: 8, backgroundColor: '#f3f4f6', borderRadius: 'var(--workspace-radius-small)', overflow: 'hidden' }}>
        <div style={{
          width: `${Math.max(2, step.score)}%`, height: '100%',
          backgroundColor: color, transition: 'width 0.3s',
        }} />
      </div>
      <div style={{ minWidth: 42, fontSize: 'var(--workspace-font-control)', fontWeight: 700, color, textAlign: 'right' }}>
        {step.score.toFixed(0)}%
      </div>
      {/* Per-step CI: how much this step's score could swing on a re-judge */}
      {variancePts != null && variancePts > 0 && (
        <div
          style={{
            fontSize: 'var(--workspace-font-meta)', color: '#526071', whiteSpace: 'nowrap',
            padding: "var(--workspace-space-2) var(--workspace-space-6)", backgroundColor: '#f3f4f6', borderRadius: 'var(--workspace-radius-small)',
            minWidth: 50, textAlign: 'center',
          }}
          title="95% confidence interval for this step: how much its score could swing on a re-evaluation."
        >
          ±{variancePts.toFixed(1)}
        </div>
      )}
      {/* Status counts */}
      <div style={{ display: 'flex', gap: 'var(--workspace-space-4)', minWidth: 110, fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
        {step.pass > 0 && <Pill label={`${step.pass} pass`} color="#15803d" />}
        {step.warn > 0 && <Pill label={`${step.warn} warn`} color="#d97706" />}
        {step.fail > 0 && <Pill label={`${step.fail} fail`} color="#b91c1c" />}
        {step.skip > 0 && <Pill label={`${step.skip} skip`} color="#9ca3af" />}
      </div>
    </div>
  )
}


function Pill({ label, color }: { label: string; color: string }) {
  return (
    <span style={{
      padding: "var(--workspace-space-2) var(--workspace-space-6)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600,
      color, backgroundColor: `${color}1a`, borderRadius: 'var(--workspace-radius-small)',
      whiteSpace: 'nowrap',
    }}>
      {label}
    </span>
  )
}


function scoreColorForStep(s: number): string {
  if (s >= 85) return '#15803d'
  if (s >= 60) return '#d97706'
  return '#b91c1c'
}
