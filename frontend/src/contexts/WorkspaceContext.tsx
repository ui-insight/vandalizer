import type { DocumentReadiness } from '../utils/documentReadiness'
import { forgetProjectOrigin, openedFromProjects } from '../lib/projectOrigin'
import { validPanelSplit } from '../utils/workspaceLayout'
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode, type Dispatch, type SetStateAction } from 'react'
import { useNavigate, useSearch } from '@tanstack/react-router'
import { getObligation, quoteSearchTerms } from '../api/obligations'
import type { VerificationSession } from '../api/verificationSessions'
import { useTeams } from '../hooks/useTeams'
import { useToast } from './ToastContext'
import { parseIdList } from '../lib/shareLink'
import { takeEvaluationKickoff } from '../lib/evaluationKickoff'
import { describeLinkFailure, describePartialLink, isAccessRefusal } from '../lib/chatLinkAccess'
import type { CrossFieldRunReport, ExtractionSourceMap, DocumentWarning } from '../api/extractions'

type RightTab = 'assistant' | 'library'
export type WorkspaceMode = 'chat' | 'files' | 'automations' | 'knowledge' | 'projects'

export interface VerificationCompletion {
  sessionId: string
  extractionSetUuid: string
  documentTitle: string
  testCaseUuid: string | null
  outcome: 'finalized' | 'cancelled'
  approvedCount: number
  correctedCount: number
  skippedCount: number
}

// Cross-panel "open this document" request; `highlight` optionally carries
// terms + page to apply once the viewer opens (extraction source tracking),
// instead of the default highlight-clearing behavior.
export interface ViewDocumentRequest {
  uuid: string
  title: string
  highlight?: { terms: string[]; page: number | null; pageApproximate?: boolean; sheet?: string | null }
  preserveChatScope?: boolean
}

export interface PendingExtractionResults {
  values: Record<string, string>
  sources?: ExtractionSourceMap
  /** Cross-field rule outcomes for the restored run. The panel clears its
   * strip on open so a previous run's verdict can't sit under new values;
   * without carrying these, reopening a completed run from the Activity rail
   * restored the values and the page badges but silently dropped the "1 of 2
   * cross-field checks failed" strip that ran with them. */
  crossFieldSets?: (CrossFieldRunReport | null)[]
  /** Caveats about the documents the restored run READ. Same reasoning as
   * crossFieldSets above: values that outlive the caveat attached to them
   * reopen looking like values from a document read whole. */
  documentWarnings?: DocumentWarning[]
}

// ---------------------------------------------------------------------------
// 1. Navigation Context — URL-synced panels, mode, tab
// ---------------------------------------------------------------------------

interface NavigationContextValue {
  workspaceMode: WorkspaceMode
  setWorkspaceMode: (mode: WorkspaceMode) => void
  activeRightTab: RightTab
  setActiveRightTab: (tab: RightTab) => void
  openWorkflowId: string | null
  openWorkflowShareToken: string | null
  openWorkflow: (id: string, sessionId?: string) => void
  closeWorkflow: () => void
  consumeWorkflowSession: () => string | null
  // Bumped on every openWorkflow call so panels reload run data even when
  // the workflow id in the URL is unchanged (e.g. switching between two
  // runs of the same workflow in the Activity rail).
  workflowOpenSignal: number
  openExtractionId: string | null
  openExtraction: (uuid: string, initialResults?: Record<string, string>, initialSources?: ExtractionSourceMap, initialCrossFieldSets?: (CrossFieldRunReport | null)[], initialDocumentWarnings?: DocumentWarning[]) => void
  closeExtraction: () => void
  consumeExtractionResults: () => PendingExtractionResults | null
  // Same as workflowOpenSignal, for the extraction panel.
  extractionOpenSignal: number
  openAutomationId: string | null
  openAutomation: (id: string) => void
  closeAutomation: () => void
  resetToHome: () => void
  // The inbox item a deadline reminder's link points at (?deadline=…).
  focusedObligationUuid: string | null
}

const NavigationContext = createContext<NavigationContextValue | null>(null)

// ---------------------------------------------------------------------------
// 2. Chat State Context — conversation, KB, messages, signals
// ---------------------------------------------------------------------------

export interface PendingChatMessage {
  message: string
  draftOnly?: boolean
  skillUuid?: string
  skillSelectionOnly?: boolean
  documentUuids?: string[]
  /** Titles for documentUuids, so a draft can show the files it attaches. */
  documentNames?: Record<string, string>
  /** Draft only: detach these (e.g. the file version documentUuids replaces). */
  detachDocumentUuids?: string[]
  folderUuids?: string[]
  /** Send only once this conversation is loaded (an evaluation's kickoff),
   * never into whatever chat happens to be open. */
  conversationUuid?: string
}

interface ChatStateContextValue {
  loadConversationId: string | null
  setLoadConversationId: (id: string | null) => void
  // UUID of the conversation currently displayed in ChatPanel. Surfaced
  // upward so other UI (e.g. ActivityRail delete) can tell whether a
  // deleted activity is the one the user is looking at right now.
  currentConversationUuid: string | null
  setCurrentConversationUuid: (uuid: string | null) => void
  newChatSignal: number
  triggerNewChat: () => void
  /** Called by the chat after it loads a conversation's saved scope. An
   *  unsent attachment restored on return to the workspace is newer than that
   *  scope, so it is applied again over it (once, for that conversation). */
  reapplyRestoredAttachments: (conversationUuid: string) => void
  // Bumped to ask the ChatPanel to reveal itself and focus the composer
  // (e.g. the file browser's "Ask about folder" action) without starting a
  // new conversation.
  focusChatSignal: number
  focusChat: () => void
  pendingChatMessage: PendingChatMessage | null
  sendChatMessage: (
    message: string,
    options?: { documentUuids?: string[]; documentNames?: Record<string, string>; detachDocumentUuids?: string[]; folderUuids?: string[]; skillUuid?: string; skillSelectionOnly?: boolean; draftOnly?: boolean; conversationUuid?: string },
  ) => void
  clearPendingChatMessage: () => void
  // Knowledge bases attached to the chat. Several can be attached at once;
  // retrieval fans out across them. activeKBUuid/Title are the first one,
  // kept for the surfaces that only ever deal with a single KB.
  activeKBs: AttachedKB[]
  activeKBUuid: string | null
  activeKBTitle: string | null
  // Replace whatever is attached with this KB and start a fresh chat — what
  // "Chat with this KB" does from the knowledge surfaces.
  activateKB: (uuid: string, title: string) => void
  // Add KBs to the current chat without disturbing it. Attaches in one update
  // — a per-KB call that reported success from inside its own state updater
  // could not: React defers the updater once one is queued, so attaching a
  // batch mis-reported the second onwards and skipped the rest. Already
  // attached and past MAX_ATTACHED_KBS are dropped silently; the caller knows
  // the capacity (activeKBs.length) and warns before calling.
  attachKBs: (kbs: AttachedKB[]) => void
  // Replace the attached KBs without starting a fresh chat — what reopening
  // a conversation does to restore the KBs it was asked against.
  replaceKBs: (kbs: AttachedKB[]) => void
  detachKB: (uuid: string) => void
  deactivateKB: () => void
  // Project scope — the whole workspace (files, chat, …) re-scoped to one project.
  activeProjectUuid: string | null
  activeProjectTitle: string | null
  activeProjectRootFolder: string | null
  activeProjectTeamId: string | null
  activeProjectRole: string | null // owner|editor|viewer — gates mutating UI
  activateProject: (uuid: string, title: string) => void
  deactivateProject: () => void
  // Exit project: back to the Projects list when the project was opened from
  // it, otherwise Home (deactivateProject).
  exitProject: () => void
  // Re-pull the active project's metadata (title/role/team) into the context
  // bar after an in-workspace edit (rename, share, make-personal) — without
  // resetting the chat the way activateProject does.
  refreshActiveProject: () => void
  processingDoc: { title: string; status: string | null } | null
  setProcessingDoc: (doc: { title: string; status: string | null } | null) => void
  // Subset of selectedDocUuids that are still being processed by the upload
  // pipeline. Populated by the file browser so the chat banner can avoid
  // claiming "ready for analysis" while OCR/indexing is still running.
  documentReadiness: Record<string, DocumentReadiness>
  updateDocumentReadiness: (docs: DocumentReadiness[]) => void
  selectedDocsProcessing: Array<{ uuid: string; title: string; status: string | null }>
  setSelectedDocsProcessing: (docs: Array<{ uuid: string; title: string; status: string | null }>) => void
}

const ChatStateContext = createContext<ChatStateContextValue | null>(null)

// ---------------------------------------------------------------------------
// 3. UI State Context — selections, layout, highlights
// ---------------------------------------------------------------------------

interface UIStateContextValue {
  selectedDocUuids: string[]
  setSelectedDocUuids: React.Dispatch<React.SetStateAction<string[]>>
  selectedDocNames: Record<string, string>
  setSelectedDocNames: Dispatch<SetStateAction<Record<string, string>>>
  selectedFolderUuids: string[]
  setSelectedFolderUuids: (uuids: string[]) => void
  selectedFolderNames: Record<string, string>
  setSelectedFolderNames: Dispatch<SetStateAction<Record<string, string>>>
  railDocked: boolean
  toggleRailDocked: () => void
  panelSplit: number
  setPanelSplit: (pct: number, skipPersist?: boolean) => void
  // Chat split view — shows the file browser beside the chat (chat mode
  // normally collapses the left panel to zero width). Persisted so a user
  // working through e.g. the certification program keeps their layout.
  chatSplitOpen: boolean
  setChatSplitOpen: (open: boolean) => void
  highlightTerms: string[]
  // Page hint for the current highlight terms (1-based, from extraction
  // source tracking) — lets the viewer jump to the right page even when the
  // passage itself can't be text-matched.
  highlightPage: number | null
  // True when that page was interpolated from OCR text rather than read from
  // the document's own structure, so the viewer can hedge instead of asserting
  // it. Travels with the page for the same reason the page travels with the
  // terms: a stale flag on a new highlight would be worse than none.
  highlightPageApproximate: boolean
  highlightSheet: string | null
  setHighlightTerms: (
    terms: string[], page?: number | null, pageApproximate?: boolean, sheet?: string | null,
  ) => void
  activitySignal: number
  bumpActivitySignal: () => void
  viewDocumentRequest: ViewDocumentRequest | null
  viewDocument: (uuid: string, title: string, highlight?: ViewDocumentRequest['highlight'], options?: { preserveChatScope?: boolean }) => void
  clearViewDocumentRequest: () => void
  verificationSession: VerificationSession | null
  setVerificationSession: (s: VerificationSession | null) => void
  verificationCompletion: VerificationCompletion | null
  setVerificationCompletion: (c: VerificationCompletion | null) => void
  // The document the file viewer currently holds (null when it is showing the
  // browser instead). Panels that link into the viewer read this to tell
  // "open it" from "it is already open" — see the chat citation menu.
  openDocumentUuid: string | null
  setOpenDocumentUuid: (uuid: string | null) => void
}

const UIStateContext = createContext<UIStateContextValue | null>(null)

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function getStoredBool(key: string, fallback: boolean): boolean {
  try {
    const v = localStorage.getItem(key)
    if (v === null) return fallback
    return v === 'true' ? true : v === 'false' ? false : fallback
  } catch {
    return fallback
  }
}

function getStoredString<T extends string>(key: string, fallback: T, valid: T[]): T {
  try {
    const v = localStorage.getItem(key)
    if (v !== null && valid.includes(v as T)) return v as T
    return fallback
  } catch {
    return fallback
  }
}

function getStoredNumber(key: string, fallback: number): number {
  try {
    const v = localStorage.getItem(key)
    if (v === null) return fallback
    const n = v.trim() ? Number(v) : NaN
    return Number.isFinite(n) ? n : fallback
  } catch {
    return fallback
  }
}

/** Read a free-form stored value (e.g. an active project/KB uuid). */
function getStoredRaw(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

/** Persist (or, with null, clear) a free-form stored value. */
function setStoredRaw(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
  } catch {
    /* storage unavailable (private mode / quota) — scope just won't persist */
  }
}

const PROJECT_STORAGE_KEY = 'workspace:project'
const KB_STORAGE_KEY = 'workspace:kb'
// The files and folders attached to chat, for this browser tab. Leaving the
// workspace (Assistant settings, Library, a full reload) unmounts the
// provider; the draft survives in session storage, so the files it is about
// must too. Only uuids are kept; titles are re-resolved, which also drops
// anything deleted or no longer shared in the meantime.
const ATTACHMENTS_STORAGE_KEY = 'vandalizer:chat-attachments'

type StoredAttachments = { team: string | null; project: string | null; conversation: string | null; documents: string[]; folders: string[] }

function readStoredAttachments(): StoredAttachments | null {
  try {
    const parsed = JSON.parse(sessionStorage.getItem(ATTACHMENTS_STORAGE_KEY) || 'null') as Partial<StoredAttachments> | null
    if (!parsed || typeof parsed !== 'object') return null
    const uuids = (value: unknown) => Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : []
    const documents = uuids(parsed.documents)
    const folders = uuids(parsed.folders)
    if (!documents.length && !folders.length) return null
    return {
      team: typeof parsed.team === 'string' ? parsed.team : null,
      project: typeof parsed.project === 'string' ? parsed.project : null,
      conversation: typeof parsed.conversation === 'string' ? parsed.conversation : null,
      documents,
      folders,
    }
  } catch {
    return null
  }
}

function writeStoredAttachments(value: StoredAttachments | null): void {
  try {
    if (value) sessionStorage.setItem(ATTACHMENTS_STORAGE_KEY, JSON.stringify(value))
    else sessionStorage.removeItem(ATTACHMENTS_STORAGE_KEY)
  } catch {
    /* storage unavailable — the attachment just won't survive leaving the workspace */
  }
}

export interface AttachedKB {
  uuid: string
  title: string
}

// Each attached KB is retrieved separately before the results are merged, so
// the ceiling is about how long a turn takes and what it costs. Mirrors
// MAX_CHAT_KNOWLEDGE_BASES in backend/app/routers/chat.py, which enforces it.
export const MAX_ATTACHED_KBS = 3

/**
 * The attachment after adding `incoming`: already-attached uuids are ignored
 * and anything past `max` is dropped. Pure and batch-shaped on purpose — the
 * first version decided per KB *inside* a React state updater and reported
 * back from there, which React defers once an update is queued, so attaching
 * three at once mis-reported the second and skipped the third.
 */
export function mergeAttachedKBs(
  prev: AttachedKB[], incoming: AttachedKB[], max: number = MAX_ATTACHED_KBS,
): AttachedKB[] {
  const next = [...prev]
  for (const kb of incoming) {
    if (next.length >= max) break
    if (!next.some(existing => existing.uuid === kb.uuid)) next.push(kb)
  }
  return next.length === prev.length ? prev : next
}

function storedKBValue(kbs: AttachedKB[]): string {
  return JSON.stringify(kbs.map(kb => kb.uuid))
}

/** Attached-KB uuids from storage, tolerating the pre-multi-KB single uuid. */
function parseStoredKBs(raw: string | null): string[] {
  if (!raw) return []
  try {
    const parsed = JSON.parse(raw)
    if (Array.isArray(parsed)) {
      return parsed.filter((u): u is string => typeof u === 'string' && !!u)
    }
  } catch {
    // Not JSON: a single uuid written before chat took more than one KB.
  }
  return [raw]
}

type WorkspaceSearchState = {
  mode: WorkspaceMode | undefined
  tab: RightTab | undefined
  workflow: string | undefined
  workflow_share_token: string | undefined
  extraction: string | undefined
  automation: string | undefined
  kb: string | undefined
  docs?: string
  folders?: string
  project: string | undefined
}

function emptyWorkspaceSearch(): WorkspaceSearchState {
  return {
    mode: undefined,
    tab: undefined,
    workflow: undefined,
    workflow_share_token: undefined,
    extraction: undefined,
    automation: undefined,
    kb: undefined,
    docs: undefined,
    folders: undefined,
    project: undefined,
  }
}

// ---------------------------------------------------------------------------
// Provider — wraps all three contexts
// ---------------------------------------------------------------------------

export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate({ from: '/' })
  const { toast } = useToast()
  const search = useSearch({ from: '/' })
  const { currentTeam, loading: teamsLoading } = useTeams()

  // ── URL-derived state ───────────────────────────────────────────────────
  // An old history entry without a mode keeps its original fallback; a later
  // section choice must not rewrite what browser Back means.
  const [initialWorkspaceMode] = useState<WorkspaceMode>(() => getStoredString('workspace:mode', 'chat', ['chat', 'files', 'automations', 'knowledge', 'projects']))
  const workspaceMode: WorkspaceMode = search.mode ?? initialWorkspaceMode

  const openWorkflowId: string | null = search.workflow ?? null
  const openWorkflowShareToken: string | null = search.workflow_share_token ?? null
  const openExtractionId: string | null = search.extraction ?? null
  const openAutomationId: string | null = search.automation ?? null
  const activeRightTab: RightTab = search.tab ?? 'assistant'

  // ── Ephemeral React state ───────────────────────────────────────────────
  const [selectedDocUuids, setSelectedDocUuids] = useState<string[]>([])
  const [selectedDocNames, setSelectedDocNames] = useState<Record<string, string>>({})
  const setupLinkKeyRef = useRef('')
  const [selectedFolderUuids, setSelectedFolderUuids] = useState<string[]>([])
  const [selectedFolderNames, setSelectedFolderNames] = useState<Record<string, string>>({})
  const [railDocked, setRailDocked] = useState(() => getStoredBool('workspace:railDocked', true))
  const [panelSplit, _setPanelSplit] = useState(() => validPanelSplit(getStoredNumber('workspace:panelSplit', 60)))
  const [chatSplitOpen, _setChatSplitOpen] = useState(() => getStoredBool('workspace:chatSplit', false))
  const [loadConversationId, setLoadConversationId] = useState<string | null>(null)
  const [currentConversationUuid, setCurrentConversationUuid] = useState<string | null>(null)
  const [newChatSignal, setNewChatSignal] = useState(0)
  const [focusChatSignal, setFocusChatSignal] = useState(0)
  const [pendingChatMessage, setPendingChatMessage] = useState<PendingChatMessage | null>(null)
  const [highlightTerms, _setHighlightTerms] = useState<string[]>([])
  const [highlightPage, setHighlightPage] = useState<number | null>(null)
  const [highlightPageApproximate, setHighlightPageApproximate] = useState(false)
  const [highlightSheet, setHighlightSheet] = useState<string | null>(null)
  // Terms, their page/sheet hint and whether that page is an estimate always
  // move together — a stale value from a previous highlight must never survive
  // a new set/clear.
  const setHighlightTerms = useCallback((
    terms: string[], page?: number | null, pageApproximate?: boolean, sheet?: string | null,
  ) => {
    _setHighlightTerms(terms)
    setHighlightPage(page ?? null)
    setHighlightPageApproximate(Boolean(pageApproximate))
    setHighlightSheet(sheet ?? null)
  }, [])
  const [activitySignal, setActivitySignal] = useState(0)
  const [processingDoc, setProcessingDoc] = useState<{ title: string; status: string | null } | null>(null)
  const [documentReadiness, setDocumentReadiness] = useState<Record<string, DocumentReadiness>>({})
  const updateDocumentReadiness = useCallback((docs: DocumentReadiness[]) => {
    setDocumentReadiness(previous => {
      const changed = docs.filter(doc => previous[doc.uuid]?.title !== doc.title || previous[doc.uuid]?.message !== doc.message || previous[doc.uuid]?.state !== doc.state)
      if (!changed.length) return previous
      return { ...previous, ...Object.fromEntries(changed.map(doc => [doc.uuid, doc])) }
    })
  }, [])
  const [selectedDocsProcessing, _setSelectedDocsProcessing] = useState<Array<{ uuid: string; title: string; status: string | null }>>([])
  // Wrap the setter so consumers passing a fresh array each render don't
  // trigger needless re-renders of every chat consumer when the contents
  // are identical (this gets called on every documents poll).
  const setSelectedDocsProcessing = useCallback(
    (next: Array<{ uuid: string; title: string; status: string | null }>) => {
      _setSelectedDocsProcessing(prev => {
        if (prev.length !== next.length) return next
        for (let i = 0; i < prev.length; i++) {
          if (prev[i].uuid !== next[i].uuid || prev[i].status !== next[i].status) return next
        }
        return prev
      })
    },
    [],
  )
  const [activeKBs, setActiveKBs] = useState<AttachedKB[]>([])
  const kbsHydratedRef = useRef(false)
  // Restoring chat attachments on return (see the restore effect below).
  const attachmentEpoch = useRef(0)
  const restoredAttachments = useRef<{ conversation: string; documents: { uuid: string; title: string }[]; folders: { uuid: string; title: string }[] } | null>(null)
  // False while a stored project is being re-fetched on mount: until then the
  // active project is unknown, and the attachment must not be read or written
  // against the wrong scope.
  const [projectSettled, setProjectSettled] = useState(() => {
    try { return !localStorage.getItem(PROJECT_STORAGE_KEY) } catch { return true }
  })
  const activeKBUuid = activeKBs[0]?.uuid ?? null
  const activeKBTitle = activeKBs[0]?.title ?? null
  // Invalidates asynchronous scope reads after another navigation or team change.
  const projectScopeVersion = useRef(0)
  const [activeProjectUuid, setActiveProjectUuid] = useState<string | null>(null)
  const activeProjectUuidRef = useRef(activeProjectUuid)
  activeProjectUuidRef.current = activeProjectUuid
  const [activeProjectTitle, setActiveProjectTitle] = useState<string | null>(null)
  const [activeProjectRootFolder, setActiveProjectRootFolder] = useState<string | null>(null)
  const [activeProjectTeamId, setActiveProjectTeamId] = useState<string | null>(null)
  const [activeProjectRole, setActiveProjectRole] = useState<string | null>(null)
  const [viewDocumentRequest, setViewDocumentRequest] = useState<ViewDocumentRequest | null>(null)
  const [verificationSession, setVerificationSession] = useState<VerificationSession | null>(null)
  const [verificationCompletion, setVerificationCompletion] = useState<VerificationCompletion | null>(null)
  const [openDocumentUuid, setOpenDocumentUuid] = useState<string | null>(null)
  const pendingExtractionResultsRef = useRef<PendingExtractionResults | null>(null)
  const pendingWorkflowSessionRef = useRef<string | null>(search.run ?? null)
  const [workflowOpenSignal, setWorkflowOpenSignal] = useState(0)
  const [extractionOpenSignal, setExtractionOpenSignal] = useState(0)

  const updateSearch = useCallback(
    (updater: (prev: WorkspaceSearchState) => WorkspaceSearchState, replace = true) => {
      navigate({
        search: (prev) => updater({ ...emptyWorkspaceSearch(), ...prev }),
        replace,
      })
    },
    [navigate],
  )

  // ── Navigation callbacks ────────────────────────────────────────────────

  const setWorkspaceMode = useCallback((mode: WorkspaceMode) => {
    setStoredRaw('workspace:mode', mode)
    updateSearch((prev) => ({ ...prev, mode }), false)
  }, [updateSearch])

  const setActiveRightTab = useCallback((tab: RightTab) => {
    updateSearch((prev) => ({ ...prev, tab: tab === 'assistant' ? undefined : tab }), false)
  }, [updateSearch])

  const openWorkflow = useCallback((id: string, sessionId?: string) => {
    pendingWorkflowSessionRef.current = sessionId ?? null
    setWorkflowOpenSignal(prev => prev + 1)
    updateSearch((prev) => ({
      ...prev,
      workflow: id,
      workflow_share_token: undefined,
      extraction: undefined,
      automation: undefined,
    }), false)
  }, [updateSearch])

  const closeWorkflow = useCallback(() => {
    pendingWorkflowSessionRef.current = null
    updateSearch((prev) => ({ ...prev, workflow: undefined, workflow_share_token: undefined }))
  }, [updateSearch])

  const consumeWorkflowSession = useCallback((): string | null => {
    const s = pendingWorkflowSessionRef.current
    pendingWorkflowSessionRef.current = null
    return s
  }, [])

  const openExtraction = useCallback((uuid: string, initialResults?: Record<string, string>, initialSources?: ExtractionSourceMap, initialCrossFieldSets?: (CrossFieldRunReport | null)[], initialDocumentWarnings?: DocumentWarning[]) => {
    // A run that produced no values can still carry caveats (a spreadsheet
    // whose parts disagreed on every field): they are restored without values.
    pendingExtractionResultsRef.current = initialResults || initialDocumentWarnings?.length
      ? { values: initialResults ?? {}, sources: initialSources, crossFieldSets: initialCrossFieldSets, documentWarnings: initialDocumentWarnings }
      : null
    setExtractionOpenSignal(prev => prev + 1)
    updateSearch((prev) => ({ ...prev, extraction: uuid, workflow: undefined, automation: undefined }), false)
  }, [updateSearch])

  const consumeExtractionResults = useCallback((): PendingExtractionResults | null => {
    const r = pendingExtractionResultsRef.current
    pendingExtractionResultsRef.current = null
    return r
  }, [])

  const closeExtraction = useCallback(() => {
    updateSearch((prev) => ({ ...prev, extraction: undefined }))
  }, [updateSearch])

  const openAutomation = useCallback((id: string) => {
    updateSearch((prev) => ({ ...prev, automation: id, workflow: undefined, extraction: undefined }), false)
  }, [updateSearch])

  const closeAutomation = useCallback(() => {
    updateSearch((prev) => ({ ...prev, automation: undefined }))
  }, [updateSearch])

  // Selected documents/folders live at the workspace level (not inside
  // ChatPanel), so remounting the chat on "New chat" does NOT clear them.
  // Every fresh-chat entry point must drop them explicitly, or a document
  // attached to the previous chat stays attached in the new one.
  const clearChatAttachments = useCallback(() => {
    // An explicit clear (New chat, scope change) cancels a pending restore.
    attachmentEpoch.current += 1
    restoredAttachments.current = null
    setSelectedDocUuids([])
    setSelectedDocNames({})
    setSelectedFolderUuids([])
    setSelectedFolderNames({})
    setProcessingDoc(null)
    setSelectedDocsProcessing([])
  }, [setSelectedDocsProcessing])

  const resetToHome = useCallback(() => {
    projectScopeVersion.current += 1
    updateSearch(() => ({ ...emptyWorkspaceSearch(), mode: 'chat' }))
    setStoredRaw('workspace:mode', 'chat')
    clearChatAttachments()
    setNewChatSignal(prev => prev + 1)
    setLoadConversationId(null)
    setPendingChatMessage(null)
    setViewDocumentRequest(null)
    setVerificationSession(null)
    setVerificationCompletion(null)
    setProcessingDoc(null)
    setSelectedDocsProcessing([])
    setHighlightTerms([])
    setStoredRaw(KB_STORAGE_KEY, null)
    setActiveKBs([])
    setStoredRaw(PROJECT_STORAGE_KEY, null)
    forgetProjectOrigin()
    setActiveProjectUuid(null)
    setActiveProjectTitle(null)
    setActiveProjectRootFolder(null)
    setActiveProjectTeamId(null)
    setActiveProjectRole(null)
  }, [updateSearch, clearChatAttachments, setHighlightTerms, setSelectedDocsProcessing])

  // ── Chat callbacks ──────────────────────────────────────────────────────

  const triggerNewChat = useCallback(() => {
    clearChatAttachments()
    setNewChatSignal(prev => prev + 1)
    updateSearch((prev) => ({ ...prev, workflow: undefined, extraction: undefined, automation: undefined, tab: undefined }))
  }, [updateSearch, clearChatAttachments])

  const focusChat = useCallback(() => {
    // Clear any right-panel overlay so the chat is visible, but keep the
    // current conversation intact (unlike triggerNewChat).
    updateSearch((prev) => ({ ...prev, workflow: undefined, extraction: undefined, automation: undefined, tab: undefined }))
    setFocusChatSignal(prev => prev + 1)
  }, [updateSearch])

  const sendChatMessage = useCallback((
    message: string,
    options?: { documentUuids?: string[]; documentNames?: Record<string, string>; detachDocumentUuids?: string[]; folderUuids?: string[]; skillUuid?: string; skillSelectionOnly?: boolean; draftOnly?: boolean; conversationUuid?: string },
  ) => {
    updateSearch((prev) => ({ ...prev, workflow: undefined, extraction: undefined, automation: undefined, tab: undefined }))
    setPendingChatMessage({
      message,
      skillUuid: options?.skillUuid,
      skillSelectionOnly: options?.skillSelectionOnly,
      draftOnly: options?.draftOnly,
      documentUuids: options?.documentUuids,
      documentNames: options?.documentNames,
      detachDocumentUuids: options?.detachDocumentUuids,
      folderUuids: options?.folderUuids,
      conversationUuid: options?.conversationUuid,
    })
  }, [updateSearch])

  const clearPendingChatMessage = useCallback(() => {
    setPendingChatMessage(null)
  }, [])

  const activateKB = useCallback((uuid: string, title: string) => {
    setStoredRaw(KB_STORAGE_KEY, storedKBValue([{ uuid, title }]))
    setActiveKBs([{ uuid, title }])
    clearChatAttachments()
    setNewChatSignal(prev => prev + 1)
    setStoredRaw('workspace:mode', 'chat')
    updateSearch((prev) => ({ ...prev, mode: 'chat', workflow: undefined, extraction: undefined, automation: undefined, tab: undefined }))
  }, [updateSearch, clearChatAttachments])

  const attachKBs = useCallback((kbs: AttachedKB[]) => {
    setActiveKBs(prev => mergeAttachedKBs(prev, kbs))
  }, [])

  const replaceKBs = useCallback((kbs: AttachedKB[]) => {
    setActiveKBs(mergeAttachedKBs([], kbs))
  }, [])

  const detachKB = useCallback((uuid: string) => {
    setActiveKBs(prev => prev.filter(kb => kb.uuid !== uuid))
  }, [])

  const deactivateKB = useCallback(() => {
    setStoredRaw(KB_STORAGE_KEY, null)
    setActiveKBs([])
  }, [])

  const activateProject = useCallback((uuid: string, title: string) => {
    projectScopeVersion.current += 1
    setActiveProjectRootFolder(null)
    setActiveProjectTeamId(null)
    setActiveProjectRole(null)
    // Persist the scope so a reload re-enters the project (see rehydrate effect).
    // We store only the uuid — title/role/root are re-fetched on rehydrate so a
    // renamed or re-shared project never shows stale chrome.
    setStoredRaw(PROJECT_STORAGE_KEY, uuid)
    forgetProjectOrigin()
    setActiveProjectUuid(uuid)
    setActiveProjectTitle(title)
    // Entering a project starts a fresh, project-scoped chat.
    setStoredRaw(KB_STORAGE_KEY, null)
    setActiveKBs([])
    clearChatAttachments()
    setNewChatSignal(prev => prev + 1)
    setStoredRaw('workspace:mode', 'chat')
    updateSearch((prev) => ({ ...prev, mode: 'chat', workflow: undefined, extraction: undefined, automation: undefined, tab: undefined }))
  }, [updateSearch, clearChatAttachments])

  const deactivateProject = useCallback(() => {
    if (activeProjectUuid || search.project || getStoredRaw(PROJECT_STORAGE_KEY)) resetToHome()
    else projectScopeVersion.current += 1
  }, [activeProjectUuid, search.project, resetToHome])

  const exitProject = useCallback(() => {
    const backToList = openedFromProjects(activeProjectUuid)
    deactivateProject()
    if (!backToList) return
    // Back to the list it was opened from: the same clean slate as Home, with
    // the Projects list showing instead of chat.
    setStoredRaw('workspace:mode', 'projects')
    updateSearch(() => ({ ...emptyWorkspaceSearch(), mode: 'projects' }))
  }, [activeProjectUuid, deactivateProject, updateSearch])

  const refreshActiveProject = useCallback(() => {
    if (!activeProjectUuid || activeProjectUuidRef.current !== activeProjectUuid) return
    const version = projectScopeVersion.current
    import('../api/projects').then(({ getProject }) => {
      getProject(activeProjectUuid)
        .then((project) => {
          if (projectScopeVersion.current !== version) return
          setActiveProjectTitle(project.title)
          setActiveProjectRootFolder(project.root_folder_uuid)
          setActiveProjectTeamId(project.team_id ?? null)
          setActiveProjectRole(project.role)
        })
        .catch(() => {})
    }).catch(() => {})
  }, [activeProjectUuid])

  // Open a chat setup from the URL: /?kb=<uuid>[,<uuid>…][&docs=…][&folders=…].
  // A single ?kb= is the knowledge base chip's share link; the lists come from
  // "Copy chat setup link", so a co-worker gets the same knowledge bases,
  // documents and folders attached without rebuilding the chat (support
  // ticket). The link grants nothing: each item attaches only if the opener
  // can already see it, and the ones that don't are counted, never named.
  useEffect(() => {
    const kbUuids = parseIdList(search.kb).slice(0, MAX_ATTACHED_KBS)
    const docUuids = parseIdList(search.docs)
    const folderUuids = parseIdList(search.folders)
    if (!kbUuids.length && !docUuids.length && !folderUuids.length) {
      setupLinkKeyRef.current = ''
      return
    }
    const setupKey = `${kbUuids.join(',')}|${docUuids.join(',')}|${folderUuids.join(',')}`
    if (setupLinkKeyRef.current === setupKey) return
    setupLinkKeyRef.current = setupKey
    const clearParams = (openChat: boolean) => navigate({
      search: (prev) => ({
        ...emptyWorkspaceSearch(), ...prev, kb: undefined, docs: undefined, folders: undefined,
        ...(openChat ? { mode: 'chat', workflow: undefined, extraction: undefined, automation: undefined, tab: undefined } : {}),
      }),
      replace: true,
    })
    Promise.all([import('../api/knowledge'), import('../api/documents')]).then(async ([{ getKnowledgeBase }, { resolveTitles }]) => {
      // A refusal (the item isn't shared with this person) and a failure to
      // ask at all (offline, server error) need different messages: telling
      // someone to request access they already have sends them in a circle.
      let loadFailed = false
      const [kbResults, titles] = await Promise.all([
        Promise.allSettled(kbUuids.map(uuid => getKnowledgeBase(uuid))),
        docUuids.length || folderUuids.length
          ? resolveTitles(docUuids, folderUuids).catch(() => { loadFailed = true; return { documents: [], folders: [] } })
          : Promise.resolve({ documents: [], folders: [] }),
      ])
      const kbs: AttachedKB[] = []
      kbResults.forEach((res, i) => {
        if (res.status === 'fulfilled') kbs.push({ uuid: kbUuids[i], title: res.value.title })
        else if (!isAccessRefusal(res.reason)) loadFailed = true
      })
      const attached = kbs.length + titles.documents.length + titles.folders.length
      const requested = kbUuids.length + docUuids.length + folderUuids.length
      if (attached === 0) {
        // Always said, and as an error so it stays until dismissed: opening a
        // link and landing in an ordinary chat with no word looked like the
        // knowledge base was attached, and the answers that followed quietly
        // didn't use it.
        toast(describeLinkFailure({ kbs: kbUuids.length, docs: docUuids.length, folders: folderUuids.length, loadFailed }), 'error')
        clearParams(false)
        return
      }
      // The link replaces whatever was attached: it is a setup, not an addition.
      setStoredRaw(KB_STORAGE_KEY, kbs.length ? storedKBValue(kbs) : null)
      setActiveKBs(kbs)
      setSelectedDocUuids(titles.documents.map(d => d.uuid))
      setSelectedDocNames(Object.fromEntries(titles.documents.map(d => [d.uuid, d.title])))
      setSelectedFolderUuids(titles.folders.map(f => f.uuid))
      setSelectedFolderNames(Object.fromEntries(titles.folders.map(f => [f.uuid, f.title])))
      setStoredRaw('workspace:mode', 'chat')
      if (attached < requested) {
        toast(describePartialLink({ attached, requested, loadFailed }), 'info')
      }
      clearParams(true)
    }).catch(() => {
      // Chunk load failure for the lazy import — don't leak an unhandled
      // rejection; clear the params so the URL doesn't keep retrying.
      clearParams(false)
    })
  }, [search.kb, search.docs, search.folders, navigate, toast])

  // Activate a project scope from URL param (e.g. /?project=<uuid>)
  useEffect(() => {
    const projectParam = search.project
    if (!projectParam) return
    // Opened from the Projects list only when the list marked this project.
    forgetProjectOrigin(projectParam)
    const version = ++projectScopeVersion.current
    let cancelled = false
    const isCurrent = () => !cancelled && projectScopeVersion.current === version
    const failed = () => {
      if (!isCurrent()) return
      resetToHome()
      toast('Could not open this project. It may be unavailable or no longer shared with you. Open Projects to retry.', 'error')
    }
    import('../api/projects').then(({ getProject }) => {
      getProject(projectParam)
        .then((project) => {
          if (!isCurrent()) return
          setStoredRaw(PROJECT_STORAGE_KEY, projectParam)
          setActiveProjectUuid(projectParam)
          setActiveProjectTitle(project.title)
          setActiveProjectRootFolder(project.root_folder_uuid)
          setActiveProjectTeamId(project.team_id ?? null)
          setActiveProjectRole(project.role)
          setStoredRaw(KB_STORAGE_KEY, null)
          setActiveKBs([])
          clearChatAttachments()
          setLoadConversationId(null)
          setPendingChatMessage(null)
          setViewDocumentRequest(null)
          setVerificationSession(null)
          setVerificationCompletion(null)
          setHighlightTerms([])
          setNewChatSignal(prev => prev + 1)
          // Land in whatever mode was requested (e.g. ?project=X&mode=files),
          // defaulting to chat. Viewers (shared-in PIs) are chat-only.
          const requestedMode = project.role === 'viewer' ? 'chat' : (search.mode ?? 'chat')
          setStoredRaw('workspace:mode', requestedMode)
          navigate({
            // Preserve any editor param so a pinned tool (e.g. ?project=X&workflow=Y)
            // opens inside the scoped project rather than being wiped.
            search: () => ({
              ...emptyWorkspaceSearch(),
              mode: requestedMode,
              workflow: project.role === 'viewer' ? undefined : search.workflow,
              extraction: project.role === 'viewer' ? undefined : search.extraction,
              automation: project.role === 'viewer' ? undefined : search.automation,
              project: undefined,
            }),
            replace: true,
          })
        })
        .catch(failed)
    }).catch(failed)
    return () => { cancelled = true }
  }, [search.project, search.mode, search.workflow, search.extraction, search.automation, navigate, clearChatAttachments, resetToHome, setHighlightTerms, toast])

  // Rehydrate the active project/KB scope on a fresh load (e.g. browser reload).
  // Scope lives in ephemeral React state, so without this a refresh would drop
  // it. We persist only the uuid and re-fetch here, so title/role/root are
  // always current and a deleted/revoked scope self-heals by clearing storage.
  // An inbound ?project=/?kb= deep link owns activation, so we defer to it.
  const didRehydrateScope = useRef(false)
  useEffect(() => {
    if (didRehydrateScope.current) return
    didRehydrateScope.current = true

    const deepLink = !!(search.project || search.kb || search.docs || search.folders)
    const storedProject = deepLink ? null : getStoredRaw(PROJECT_STORAGE_KEY)
    const storedKBUuids = deepLink || storedProject
      ? []
      : parseStoredKBs(getStoredRaw(KB_STORAGE_KEY))

    // KB persistence is parked in exactly one situation: a restore is in
    // flight and about to overwrite the attachment from storage. Decided once,
    // here, rather than armed per branch below — a path that forgot to arm it
    // silently stopped writing attach/detach for the rest of the session, and
    // a reload then resurrected a KB the user had detached.
    kbsHydratedRef.current = storedKBUuids.length === 0

    if (deepLink) { setProjectSettled(true); return }

    const version = projectScopeVersion.current
    if (!storedProject) setProjectSettled(true)
    if (storedProject) {
      import('../api/projects').then(({ getProject }) => {
        getProject(storedProject)
          .then((project) => {
            if (projectScopeVersion.current !== version) return
            setActiveProjectUuid(storedProject)
            setActiveProjectTitle(project.title)
            setActiveProjectRootFolder(project.root_folder_uuid)
            setActiveProjectTeamId(project.team_id ?? null)
            setActiveProjectRole(project.role)
          })
          .catch(() => { if (projectScopeVersion.current === version) setStoredRaw(PROJECT_STORAGE_KEY, null) })
          .finally(() => setProjectSettled(true))
      }).catch(() => setProjectSettled(true))
      return
    }

    if (storedKBUuids.length) {
      import('../api/knowledge').then(({ getKnowledgeBase }) => {
        // Titles are re-fetched rather than persisted, so a renamed KB never
        // shows stale chrome. A KB that no longer resolves is dropped; the
        // rest of the attachment survives.
        Promise.allSettled(storedKBUuids.map(uuid => getKnowledgeBase(uuid)))
          .then(results => {
            if (projectScopeVersion.current !== version) return
            const restored: AttachedKB[] = []
            let lostAccess = 0
            results.forEach((res, i) => {
              if (res.status === 'fulfilled') {
                restored.push({ uuid: storedKBUuids[i], title: res.value.title })
              } else if (isAccessRefusal(res.reason)) {
                lostAccess++
              }
            })
            // The chip would otherwise just vanish, and the next answers
            // would quietly stop using the knowledge base.
            if (lostAccess) {
              toast(
                lostAccess === 1
                  ? 'A knowledge base that was attached to your chat is no longer available to you, so it was removed. Answers won\u2019t use it.'
                  : `${lostAccess} knowledge bases that were attached to your chat are no longer available to you, so they were removed. Answers won\u2019t use them.`,
                'error',
              )
            }
            setActiveKBs(restored)
            setStoredRaw(KB_STORAGE_KEY, restored.length ? storedKBValue(restored) : null)
          })
          // Whatever happens to the restore, persistence has to come back on.
          .finally(() => { kbsHydratedRef.current = true })
      }).catch(() => { kbsHydratedRef.current = true })
    }
    // Run once on mount; search params are read for the deep-link guard only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Persist the attachment whenever it changes. Deliberately an effect, not a
  // write inside the state updaters: StrictMode double-invokes those, and a
  // reducer with a side effect in it is a trap for the next reader. Held off
  // until the mount-time restore has finished, so an empty initial state can't
  // clear storage before the stored uuids have been resolved.
  useEffect(() => {
    if (!kbsHydratedRef.current) return
    setStoredRaw(KB_STORAGE_KEY, activeKBs.length ? storedKBValue(activeKBs) : null)
  }, [activeKBs])

  // Restore the chat's attached files and folders when the workspace opens
  // again, so returning from Assistant settings (or reloading) keeps what the
  // unsent draft is about. It waits for the team and for a stored project to
  // finish loading, and applies only to that same team and project, so a
  // project that no longer opens never leaks its files into Home. A deep link
  // that sets up its own scope or attachment owns the restore; New chat or a
  // scope change made meanwhile cancels it.
  const [mountScope] = useState(() => ({
    deepLink: !!(search.project || search.kb || search.docs || search.folders),
    stored: readStoredAttachments(),
  }))
  const [attachmentsHydrated, setAttachmentsHydrated] = useState(() => !mountScope.stored || mountScope.deepLink)
  useEffect(() => {
    if (attachmentsHydrated || teamsLoading || !projectSettled) return
    const stored = mountScope.stored
    if (!stored || stored.team !== (currentTeam?.uuid ?? null) || stored.project !== activeProjectUuid) {
      setAttachmentsHydrated(true)
      return
    }
    const epoch = attachmentEpoch.current
    let cancelled = false
    import('../api/documents')
      .then(({ resolveTitles }) => resolveTitles(stored.documents, stored.folders))
      .then(titles => {
        if (cancelled || attachmentEpoch.current !== epoch) return
        setSelectedDocUuids(titles.documents.map(d => d.uuid))
        setSelectedDocNames(Object.fromEntries(titles.documents.map(d => [d.uuid, d.title])))
        setSelectedFolderUuids(titles.folders.map(f => f.uuid))
        setSelectedFolderNames(Object.fromEntries(titles.folders.map(f => [f.uuid, f.title])))
        // The chat reopens the scope's conversation on return and applies its
        // saved scope; if that lands after this, it re-applies the restore.
        restoredAttachments.current = stored.conversation
          ? { conversation: stored.conversation, documents: titles.documents, folders: titles.folders }
          : null
      })
      .catch(() => { /* titles unavailable: start without the attachment rather than show unverified names */ })
      .finally(() => { if (!cancelled) setAttachmentsHydrated(true) })
    return () => { cancelled = true }
  }, [attachmentsHydrated, teamsLoading, projectSettled, currentTeam?.uuid, activeProjectUuid, mountScope])

  const reapplyRestoredAttachments = useCallback((conversationUuid: string) => {
    const restored = restoredAttachments.current
    restoredAttachments.current = null
    if (!restored || restored.conversation !== conversationUuid) return
    setSelectedDocUuids(restored.documents.map(d => d.uuid))
    setSelectedDocNames(Object.fromEntries(restored.documents.map(d => [d.uuid, d.title])))
    setSelectedFolderUuids(restored.folders.map(f => f.uuid))
    setSelectedFolderNames(Object.fromEntries(restored.folders.map(f => [f.uuid, f.title])))
  }, [])

  // Persist once the restore has settled and the scope is known, so neither
  // the empty initial state nor a not-yet-loaded project is written over it.
  useEffect(() => {
    if (!attachmentsHydrated || teamsLoading || !projectSettled) return
    writeStoredAttachments(selectedDocUuids.length || selectedFolderUuids.length
      ? { team: currentTeam?.uuid ?? null, project: activeProjectUuid, conversation: currentConversationUuid, documents: selectedDocUuids, folders: selectedFolderUuids }
      : null)
  }, [attachmentsHydrated, teamsLoading, projectSettled, currentTeam?.uuid, activeProjectUuid, currentConversationUuid, selectedDocUuids, selectedFolderUuids])

  // Projects and knowledge bases are team-scoped. Switching the current team
  // (which happens live, without a reload) must drop any active scope so we
  // never leave the user pointed at a project they can no longer access.
  const prevTeamUuidRef = useRef<string | null | undefined>(undefined)
  useEffect(() => {
    if (teamsLoading) return
    const teamUuid = currentTeam?.uuid ?? null
    if (prevTeamUuidRef.current === undefined) {
      // First resolution of the current team — establish the baseline, don't
      // clear (this is the team the rehydrated scope already belongs to).
      prevTeamUuidRef.current = teamUuid
      return
    }
    if (prevTeamUuidRef.current === teamUuid) return
    prevTeamUuidRef.current = teamUuid
    resetToHome()
  }, [currentTeam?.uuid, teamsLoading, resetToHome])

  // ── UI callbacks ────────────────────────────────────────────────────────

  const bumpActivitySignal = useCallback(() => {
    setActivitySignal(prev => prev + 1)
  }, [])

  const toggleRailDocked = useCallback(() => {
    setRailDocked(prev => {
      const next = !prev
      setStoredRaw('workspace:railDocked', String(next))
      return next
    })
  }, [])

  const setPanelSplit = useCallback((pct: number, skipPersist?: boolean) => {
    const clamped = validPanelSplit(pct)
    _setPanelSplit(clamped)
    if (!skipPersist) {
      setStoredRaw('workspace:panelSplit', String(clamped))
    }
  }, [])

  const setChatSplitOpen = useCallback((open: boolean) => {
    _setChatSplitOpen(open)
    try { setStoredRaw('workspace:chatSplit', String(open)) } catch {}
  }, [])

  const viewDocument = useCallback((uuid: string, title: string, highlight?: ViewDocumentRequest['highlight'], options?: { preserveChatScope?: boolean }) => {
    setViewDocumentRequest({ uuid, title, highlight, preserveChatScope: options?.preserveChatScope })
  }, [])

  const clearViewDocumentRequest = useCallback(() => {
    setViewDocumentRequest(null)
  }, [])

  // A deadline reminder links to /?deadline=<uuid>: Home, with that item
  // highlighted in the inbox and its source passage open (support ticket).
  const [focusedObligationUuid, setFocusedObligationUuid] = useState<string | null>(null)
  const handledDeadline = useRef('')
  useEffect(() => {
    const id = search.deadline
    if (!id || handledDeadline.current === id) return
    handledDeadline.current = id
    resetToHome()
    setFocusedObligationUuid(id)
    void getObligation(id).then((item) => {
      const source = item.sources[0]
      // A deleted file has nothing to open; the inbox row says so.
      if (source && !source.deleted) viewDocument(source.document_uuid, source.document_title, { terms: [quoteSearchTerms(source.quote)], page: source.page })
    }).catch(() => { /* The inbox says when the item is no longer open. */ })
  }, [search.deadline, resetToHome, viewDocument])

  // Source links and project Skill links are navigation only; they never send a prompt.
  const handledResourceLink = useRef('')
  useEffect(() => {
    if (search.project && activeProjectUuid !== search.project) return
    const identity = `${search.project ?? ''}:${search.conversation ?? ''}:${search.skill ?? ''}:${search.editPage ?? ''}`
    if (!search.conversation && !search.skill && !search.editPage) {
      // The link was handled and cleared: the same one may be opened again.
      handledResourceLink.current = ''
      return
    }
    if (handledResourceLink.current === identity) return
    handledResourceLink.current = identity
    if (search.conversation) {
      setLoadConversationId(search.conversation)
      // An evaluation link parks its kickoff here: the chat runs the item as
      // soon as the evaluation's conversation has loaded.
      const kickoff = takeEvaluationKickoff(search.conversation)
      if (kickoff) {
        sendChatMessage(kickoff.message, { conversationUuid: search.conversation, documentUuids: kickoff.documentUuids, documentNames: kickoff.documentNames })
      }
    }
    if (search.skill) {
      if (!search.conversation) {
        setLoadConversationId(null)
        triggerNewChat()
      }
      sendChatMessage('', { skillUuid: search.skill, skillSelectionOnly: true })
    }
    if (search.editPage) {
      let request = ''
      try { request = sessionStorage.getItem(`pages:edit-request:${search.editPage}`) || ''; sessionStorage.removeItem(`pages:edit-request:${search.editPage}`) } catch { /* A draft can still be prepared without stored details. */ }
      // "Update page" for a revised source also attaches the new file version.
      let attach: { uuids?: string[]; names?: Record<string, string>; detach?: string[] } = {}
      try { attach = JSON.parse(sessionStorage.getItem(`pages:edit-documents:${search.editPage}`) || '{}'); sessionStorage.removeItem(`pages:edit-documents:${search.editPage}`) } catch { /* Attach the file by hand if storage is unavailable. */ }
      const documentUuids = Array.isArray(attach.uuids) ? attach.uuids.filter(u => typeof u === 'string').slice(0, 20) : []
      sendChatMessage(`Update this page: ${window.location.origin}/pages/${search.editPage}\n\n${request.slice(0, 8000)}\n\nShow me the proposed update before saving.`,
        { draftOnly: true, ...(documentUuids.length ? { documentUuids, documentNames: attach.names ?? {}, detachDocumentUuids: Array.isArray(attach.detach) ? attach.detach : [] } : {}) })
    }
    updateSearch(prev => ({ ...prev, mode: 'chat', tab: undefined, conversation: undefined, skill: undefined, editPage: undefined }))
  }, [search.project, search.conversation, search.skill, search.editPage, activeProjectUuid, sendChatMessage, triggerNewChat, updateSearch])

  // ── Memoized context values ─────────────────────────────────────────────

  const navValue = useMemo<NavigationContextValue>(() => ({
    workspaceMode, setWorkspaceMode,
    activeRightTab, setActiveRightTab,
    openWorkflowId, openWorkflowShareToken, openWorkflow, closeWorkflow, consumeWorkflowSession,
    workflowOpenSignal,
    openExtractionId, openExtraction, closeExtraction,
    consumeExtractionResults,
    extractionOpenSignal,
    openAutomationId, openAutomation, closeAutomation,
    resetToHome,
    focusedObligationUuid,
  }), [
    workspaceMode, setWorkspaceMode,
    activeRightTab, setActiveRightTab,
    openWorkflowId, openWorkflowShareToken, openWorkflow, closeWorkflow, consumeWorkflowSession,
    workflowOpenSignal,
    openExtractionId, openExtraction, closeExtraction,
    consumeExtractionResults,
    extractionOpenSignal,
    openAutomationId, openAutomation, closeAutomation,
    resetToHome,
    focusedObligationUuid,
  ])

  const chatValue = useMemo<ChatStateContextValue>(() => ({
    loadConversationId, setLoadConversationId,
    currentConversationUuid, setCurrentConversationUuid,
    newChatSignal, triggerNewChat, reapplyRestoredAttachments,
    focusChatSignal, focusChat,
    pendingChatMessage, sendChatMessage, clearPendingChatMessage,
    activeKBs, activeKBUuid, activeKBTitle, activateKB, attachKBs, replaceKBs, detachKB, deactivateKB,
    activeProjectUuid, activeProjectTitle, activeProjectRootFolder, activeProjectTeamId, activeProjectRole, activateProject, deactivateProject, exitProject, refreshActiveProject,
    processingDoc, setProcessingDoc,
    selectedDocsProcessing, setSelectedDocsProcessing,
    documentReadiness, updateDocumentReadiness,
  }), [
    loadConversationId, currentConversationUuid,
    newChatSignal, triggerNewChat, reapplyRestoredAttachments,
    focusChatSignal, focusChat,
    pendingChatMessage, sendChatMessage, clearPendingChatMessage,
    activeKBs, activeKBUuid, activeKBTitle, activateKB, attachKBs, replaceKBs, detachKB, deactivateKB,
    activeProjectUuid, activeProjectTitle, activeProjectRootFolder, activeProjectTeamId, activeProjectRole, activateProject, deactivateProject, exitProject, refreshActiveProject,
    processingDoc,
    selectedDocsProcessing, setSelectedDocsProcessing,
    documentReadiness, updateDocumentReadiness,
  ])

  const uiValue = useMemo<UIStateContextValue>(() => ({
    selectedDocUuids, setSelectedDocUuids,
    selectedDocNames, setSelectedDocNames,
    selectedFolderUuids, setSelectedFolderUuids,
    selectedFolderNames, setSelectedFolderNames,
    railDocked, toggleRailDocked,
    panelSplit, setPanelSplit,
    chatSplitOpen, setChatSplitOpen,
    highlightTerms, highlightPage, highlightPageApproximate, highlightSheet, setHighlightTerms,
    activitySignal, bumpActivitySignal,
    viewDocumentRequest, viewDocument, clearViewDocumentRequest,
    verificationSession, setVerificationSession,
    verificationCompletion, setVerificationCompletion,
    openDocumentUuid, setOpenDocumentUuid,
  }), [
    selectedDocUuids, selectedDocNames, selectedFolderUuids, selectedFolderNames,
    railDocked, toggleRailDocked,
    panelSplit, setPanelSplit,
    chatSplitOpen, setChatSplitOpen,
    highlightTerms, highlightPage, highlightPageApproximate, highlightSheet, setHighlightTerms,
    activitySignal, bumpActivitySignal,
    viewDocumentRequest, viewDocument, clearViewDocumentRequest,
    verificationSession, verificationCompletion,
    openDocumentUuid,
  ])

  return (
    <NavigationContext.Provider value={navValue}>
      <ChatStateContext.Provider value={chatValue}>
        <UIStateContext.Provider value={uiValue}>
          {children}
        </UIStateContext.Provider>
      </ChatStateContext.Provider>
    </NavigationContext.Provider>
  )
}

// ---------------------------------------------------------------------------
// Focused hooks — use these for minimal rerenders
// ---------------------------------------------------------------------------

export function useWorkspaceNavigation() {
  const ctx = useContext(NavigationContext)
  if (!ctx) throw new Error('useWorkspaceNavigation must be used within WorkspaceProvider')
  return ctx
}

export function useWorkspaceChatState() {
  const ctx = useContext(ChatStateContext)
  if (!ctx) throw new Error('useWorkspaceChatState must be used within WorkspaceProvider')
  return ctx
}

export function useWorkspaceUI() {
  const ctx = useContext(UIStateContext)
  if (!ctx) throw new Error('useWorkspaceUI must be used within WorkspaceProvider')
  return ctx
}

// ---------------------------------------------------------------------------
// Backwards-compatible facade — combines all three contexts
// Components can incrementally migrate to focused hooks above.
// ---------------------------------------------------------------------------

export function useWorkspace() {
  const nav = useContext(NavigationContext)
  const chat = useContext(ChatStateContext)
  const ui = useContext(UIStateContext)
  if (!nav || !chat || !ui) throw new Error('useWorkspace must be used within WorkspaceProvider')
  return { ...nav, ...chat, ...ui }
}

export function useOptionalWorkspace() {
  const nav = useContext(NavigationContext)
  const chat = useContext(ChatStateContext)
  const ui = useContext(UIStateContext)
  if (!nav || !chat || !ui) return null
  return { ...nav, ...chat, ...ui }
}
