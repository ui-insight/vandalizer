import { isPagePreparation } from '../../lib/chatProgress'
import { ChatActivityIndicator } from './ChatActivityIndicator'
import { conversationNearMemoryLimit } from '../../lib/contextNudge'
import { approvalHistoryFor, hasWaitingCard } from './approvalHistory'
import { ApprovalQueueContext, typedApprovalTarget, whichOneQuestion, type WaitingAction } from './approvalSteps'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, useCallback, type DragEvent } from 'react'
import { Loader2, BookOpen, X, ArrowDown, Upload, Zap, Sparkles, FolderKanban, AlertTriangle } from 'lucide-react'
import { useQueryClient, useQueries } from '@tanstack/react-query'
import { ChatMessage } from './ChatMessage'
import { ChatScrollRegion } from './ChatScrollRegion'
import { useFollowCardResizes } from './announceResize'
import { ChatInput, type DraftInsertion } from './ChatInput'
import type { IdeaSource } from './ideaPool'
import { AttachmentList } from './AttachmentList'
import { ChatSkillDialog } from './ChatSkillDialog'
import { SkillReviewDialog } from './SkillReviewDialog'
import { AssistantSettingsLink } from '../assistant/AssistantSettingsLink'
import { BrowserDiscovery } from '../assistant/BrowserDiscovery'
import { CoreSkillsNotice } from '../assistant/CoreSkillsNotice'
import { useCoreSkills } from '../../hooks/useCoreSkills'
import { coreSkillsNeedingAttention } from '../../api/assistant'
import { ExistingFilesDialog } from '../files/ExistingFilesDialog'
import { FileProcessingCell, type ProcessingCellDoc } from './FileProcessingCell'
import { LIST_PRIOR_APPROVALS, looksLikeAward } from './awardSuggestions'
import { ChatExportActions } from './ChatExportActions'
import { TrialTopUpDialog } from '../trial/TrialTopUpDialog'
import { UnverifiedEmailAction } from '../trial/UnverifiedEmailAction'
import { FirstSessionHome, ReturningHome } from './HomeExperience'
import { RAInbox } from './RAInbox'
import { HomeWorkQueue } from './HomeWorkQueue'
import { ContextMeter } from './ContextMeter'
import { ContextLimitDialog } from './ContextLimitDialog'
import { PlanChecklist } from './PlanChecklist'
import { isInterruptedAssistantMessage } from './toolReceiptGroups'
import { MemoryPanel } from './MemoryPanel'
import { ChatActivityPanel } from './ChatActivityPanel'
import { ProjectChatBadge } from './ProjectChatBadge'
import { ProjectSuggestedActions } from '../projects/ProjectSuggestedActions'
import { AttachKBModal } from './AttachKBModal'
import { useChat } from '../../hooks/useChat'
import { useCertificationPanelOptional } from '../../contexts/CertificationPanelContext'
import { isCertificationWriteResult } from '../../lib/certificationEvents'
import { useChatWriteAnnouncer } from '../../lib/chatWrites'
import { CertificationRefreshNotice } from '../certification/CertificationRefreshNotice'
import { CertificationChatRecovery } from '../certification/CertificationChatRecovery'
import { useProject } from '../../hooks/useProjects'
import { useOnboarding } from '../../hooks/useOnboarding'
import { useOpenActivity } from '../../hooks/useOpenActivity'
import { useWorkspace, MAX_ATTACHED_KBS, type PendingChatMessage } from '../../contexts/WorkspaceContext'
import { useToast } from '../../contexts/ToastContext'
import { useBranding } from '../../contexts/BrandingContext'
import { buildChatSetupUrl, useShareLink } from '../../lib/shareLink'
import { addLink, removeDocument, removeLink, truncateContext, compactContext, clearContext } from '../../api/chat'
import { useChatUploads } from '../../hooks/useChatUploads'
import { pollStatus } from '../../api/documents'
import { convertDocumentsToKB, getKnowledgeBase } from '../../api/knowledge'
import { markFirstSessionComplete } from '../../api/config'
import type { CardDecision, FileAttachment, UrlAttachment } from '../../types/chat'
import { useChatModelPreference } from '../../hooks/useChatModelPreference'
import { stageCopy, isDocReady } from '../../utils/processingStatus'
import { documentReadinessMessage, documentReadinessState } from '../../utils/documentReadiness'
import { partitionNewFiles } from './attachmentDedup'
import { missingFilesMessage } from './missingFiles'
import { shouldAutoContinueAfterAttach } from './autoContinue'
import { chatQaTrace } from '../../lib/chatQaTrace'
import { ApiError } from '../../api/client'

interface ChatPanelProps {
  workspaceLabel?: string
  initialDraft?: string
  initialDraftStaged?: boolean
  initialDraftSource?: IdeaSource
  onDraftChange?: (draft: string, staged?: boolean, source?: IdeaSource) => void
  conversationToLoad?: string | null
  pendingMessage?: PendingChatMessage | null
  onPendingMessageConsumed?: () => void
}

function computeNeedsSource(
  source: IdeaSource | undefined,
  docCount: number,
  folderCount: number,
  kbCount: number,
): boolean {
  return Boolean(source && (source === 'knowledge' ? kbCount === 0 : folderCount === 0 && docCount < (source === 'pair' ? 2 : 1)))
}

export function ChatPanel({ conversationToLoad, pendingMessage, onPendingMessageConsumed, initialDraft, initialDraftStaged = false, initialDraftSource, onDraftChange, workspaceLabel }: ChatPanelProps) {
  useEffect(() => {
    chatQaTrace('panel-mount')
    return () => chatQaTrace('panel-unmount')
  }, [])
  const coreSkills = useCoreSkills()
  const certification = useCertificationPanelOptional()
  const announceChatWrite = useChatWriteAnnouncer()
  const branding = useBranding()
  const brandIcon = branding.iconUrl
  const {
    messages,
    streamingContent,
    activity,
    thinkingContent,
    thinkingDuration,
    isStreaming,
    isLoadingHistory,
    activityId,
    conversationUuid,
    error,
    activeToolCalls,
    toolResults,
    segments,
    errorDetails,
    clearError,
    retry,
    retryWithoutDocuments,
    continueRun,
    contextTokens,
    contextMode,
    contextCutoffIndex,
    contextNotices,
    contextMeter,
    compactionStatus,
    planTasks,
    planWaiting,
    queuedMessages,
    awaitingPageApproval,
    pendingApprovals,
    queueMessage,
    resumeQueuedMessages,
    suggestedModel,
    setContextTokens,
    setContextMode,
    setContextCutoffIndex,
    send,
    stop,
    loadHistory,
    activeSkill,
    initializeProjectSkill,
    projectSkillBlocked,
    selectSkill,
    skillReview,
    acceptReviewedSkill,
    cancelSkillReview,
    isSelectingSkill,
    setActivity,
  } = useChat({ onLiveToolResult: result => {
    if (isCertificationWriteResult(result)) void certification?.refreshAfterWrite()
    announceChatWrite(result)
  } })

  const { setWorkspaceMode, workspaceMode, activeRightTab, openWorkflowId, openExtractionId, openAutomationId, bumpActivitySignal, processingDoc, selectedDocsProcessing, selectedDocUuids, setSelectedDocUuids, selectedDocNames, setSelectedDocNames, selectedFolderUuids, setSelectedFolderUuids, selectedFolderNames, setSelectedFolderNames, activeKBs, activeKBUuid, activeKBTitle, activateKB, attachKBs, replaceKBs, detachKB, activeProjectUuid, activeProjectTitle, activeProjectRole, exitProject, setCurrentConversationUuid, focusChatSignal, focusChat, triggerNewChat, reapplyRestoredAttachments } = useWorkspace()

  // When scoped to a project, surface its file/index status so the empty state
  // reflects the project (not a generic assistant) and sets honest expectations.
  const { project: scopedProject } = useProject(activeProjectUuid ?? '')
  useEffect(() => {
    if (!conversationToLoad && !pendingMessage?.skillUuid) void initializeProjectSkill(activeProjectUuid)
  }, [activeProjectUuid, conversationToLoad, pendingMessage?.skillUuid, initializeProjectSkill])

  const projectFileCount = scopedProject?.capabilities?.files.count ?? 0
  const projectIndexed = scopedProject?.capabilities?.knowledge.documents ?? 0
  const projectEmpty = !!activeProjectUuid && projectFileCount === 0
  const projectIndexing = !!activeProjectUuid && projectFileCount > 0 && projectIndexed < projectFileCount
  const kbHealth = useQueries({ queries: activeKBs.map(kb => ({
    queryKey: ['knowledge-base-health', kb.uuid], queryFn: () => getKnowledgeBase(kb.uuid),
    staleTime: 30_000, refetchInterval: 30_000, retry: false,
  })) })
  const knowledgeHealth = Object.fromEntries(activeKBs.map((kb, index) => {
    const query = kbHealth[index]
    const data = query.data
    return [kb.uuid, data ? `${data.sources_ready}/${data.total_sources} sources ready${data.sources_failed ? ` · ${data.sources_failed} need attention` : ''}` : query.isError ? 'Source status unavailable' : 'Checking sources…']
  }))
  const [convertingToKB, setConvertingToKB] = useState(false)
  const { toast } = useToast()
  const { openActivityById } = useOpenActivity()
  const shareLink = useShareLink()
  const { pills: onboardingPills, isFirstSession, loading: onboardingLoading, status: onboardingStatus } = useOnboarding()
  // Lock the first-session flag once it's set so remounts/refetches can't
  // flip it mid-conversation (markFirstSessionComplete fires early).
  const lockedFirstSession = useRef<boolean | null>(null)
  if (lockedFirstSession.current === null && !onboardingLoading) {
    lockedFirstSession.current = isFirstSession
  }
  const effectiveFirstSession = lockedFirstSession.current ?? isFirstSession
  const firstSessionMarked = useRef(false)
  const [fileAttachments, setFileAttachments] = useState<FileAttachment[]>([])
  const [urlAttachments, setUrlAttachments] = useState<UrlAttachment[]>([])
  const [linkLoading, setLinkLoading] = useState(false)
  const modelPreference = useChatModelPreference()
  const { selectedModel, models: modelsList } = modelPreference
  const [showAttachKB, setShowAttachKB] = useState(false)
  const [showExistingFiles, setShowExistingFiles] = useState(false)
  const [skillDialog, setSkillDialog] = useState<'change' | 'inspect' | null>(null)
  const [draftInsertion, setDraftInsertion] = useState<DraftInsertion>()
  const [hasDraft, setHasDraft] = useState(!!initialDraft?.trim())
  const draftTextRef = useRef(initialDraft ?? '')
  const initialSource = initialDraftStaged && initialDraft?.trim() ? initialDraftSource : undefined
  const [stagedDraft, setStagedDraft] = useState(Boolean(initialDraftStaged && initialDraft?.trim()))
  const stagedDraftRef = useRef(stagedDraft)
  stagedDraftRef.current = stagedDraft
  const [stagedSource, setStagedSource] = useState<IdeaSource | undefined>(initialSource)
  const stagedSourceRef = useRef<IdeaSource | undefined>(initialSource)
  stagedSourceRef.current = stagedSource
  const [pendingSourceNeed, setPendingSourceNeed] = useState(() =>
    computeNeedsSource(initialSource, selectedDocUuids.length, selectedFolderUuids.length, activeKBs.length),
  )
  const [showContextDialog, setShowContextDialog] = useState(false)
  const [showContextNudge, setShowContextNudge] = useState(false)
  const contextNudgeShownRef = useRef(false)
  const scrollContainerRef = useRef<HTMLDivElement>(null)
  const streamingMessageRef = useRef<HTMLDivElement>(null)
  const latestAssistantRef = useRef<HTMLDivElement>(null)
  const awaitingLiveAnswer = useRef(false)
  const readingPosition = useRef(0)
  const restoringReadingPosition = useRef(false)
  // Docs dropped this session — shown as "processing…" until the docs poll
  // confirms readiness, so a freshly dropped file's chip reflects state at once.
  const [justDroppedUuids, setJustDroppedUuids] = useState<Set<string>>(new Set())
  // Latest poll'd task_status per dropped uuid, so the in-chat processing cell
  // can show the live stage ("Reading text…", "Indexing…") and progress.
  const [dropStatusByUuid, setDropStatusByUuid] = useState<Record<string, string | null>>({})
  const [documentErrors, setDocumentErrors] = useState<Record<string, string>>({})
  // What Files knows about each file's text, so a chip for a file whose
  // extraction failed or was stopped does not read "Ready" (support ticket).
  const { documentReadiness = {}, updateDocumentReadiness } = useWorkspace()
  const updateDocumentReadinessRef = useRef(updateDocumentReadiness)
  updateDocumentReadinessRef.current = updateDocumentReadiness
  const selectedDocNamesRef = useRef(selectedDocNames)
  selectedDocNamesRef.current = selectedDocNames
  const documentStates = useMemo(
    () => Object.fromEntries(selectedDocUuids.map(uuid => [uuid, documentReadiness[uuid]?.state])),
    [selectedDocUuids, documentReadiness],
  )
  useEffect(() => {
    // A retry started in Files supersedes the previous processing failure.
    const resumed = selectedDocsProcessing.filter(doc => doc.status && !/error|fail/i.test(doc.status))
    setDocumentErrors(prev => {
      if (!resumed.some(doc => doc.uuid in prev)) return prev
      const next = { ...prev }
      resumed.forEach(doc => { delete next[doc.uuid] })
      return next
    })
  }, [selectedDocsProcessing])
  // Dropped uuids that just finished, kept briefly so the cell shows a clear
  // "Ready" / "Couldn't process" confirmation before fading out.
  const [recentlyReady, setRecentlyReady] = useState<Record<string, 'ready' | 'error'>>({})
  const readyTimers = useRef<Record<string, ReturnType<typeof setTimeout>>>({})
  useEffect(() => () => { Object.values(readyTimers.current).forEach(clearTimeout) }, [])
  // A message sent while attached docs are still processing; auto-fires once ready.
  const [heldMessage, setHeldMessage] = useState<{ message: string; includeOnboardingContext?: boolean } | null>(null)
  // A typed yes with several cards waiting: ask which one instead of sending it.
  const [whichOne, setWhichOne] = useState<WaitingAction[] | null>(null)
  const approvalQueue = useMemo(() => ({ pending: pendingApprovals, plan: planTasks }), [pendingApprovals, planTasks])
  useEffect(() => { setWhichOne(null) }, [pendingApprovals])
  const lastLoadedConvo = useRef<string | null>(null)
  const prevStreamingRef = useRef(false)
  const [showScrollDown, setShowScrollDown] = useState(false)
  const [dragOver, setDragOver] = useState(false)
  const dragCounter = useRef(0)


  // Derive the context window size for the currently selected model
  const contextWindow = (() => {
    const match = modelsList.find(
      m => m.tag === selectedModel || m.name === selectedModel,
    )
    return match?.context_window ?? 128000
  })()

  // When context runs low, show a dismissible inline nudge rather than a
  // blocking modal — far less jarring for a first-time user mid-conversation.
  // The backend meter (warn/compact/block ladder) is authoritative when
  // present; the local 90%-of-window ratio is the fallback before the first
  // context_meter chunk arrives.
  useEffect(() => {
    const low = conversationNearMemoryLimit(contextMeter, contextTokens, contextWindow)
    if (low && !contextNudgeShownRef.current) {
      contextNudgeShownRef.current = true
      setShowContextNudge(true)
    } else if (!low) {
      contextNudgeShownRef.current = false
      setShowContextNudge(false)
    }
  }, [contextTokens, contextWindow, contextMeter])

  const handleModelChange = (model: string) => {
    modelPreference.select(model)
  }

  const handleTruncate = async () => {
    if (!conversationUuid) return
    const result = await truncateContext(conversationUuid)
    setContextMode('truncated')
    setContextCutoffIndex(result.context_cutoff_index)
    setContextTokens(0)
  }

  const handleCompact = async () => {
    if (!conversationUuid) return
    const result = await compactContext(conversationUuid)
    setContextMode('compacted')
    setContextCutoffIndex(result.context_cutoff_index)
    setContextTokens(0)
  }

  const handleClearContext = async () => {
    if (!conversationUuid) return
    const result = await clearContext(conversationUuid)
    setContextMode('truncated')
    setContextCutoffIndex(result.context_cutoff_index)
    setContextTokens(0)
  }

  // Switching model keeps the whole conversation — nothing is dropped or
  // summarised — so unlike the other options there is no context state to
  // reset. It sticks for the rest of the conversation, which is what the
  // model picker already does.
  const handleUseSuggestedModel = async (name: string) => {
    modelPreference.select(name, false)
  }

  // Files the server could not find (deleted, or access changed) come off the
  // chat, and the error names them: a chip that still reads "Ready" would
  // fail the next message the same way (support ticket).
  const [missingFilesNotice, setMissingFilesNotice] = useState<string | null>(null)
  useEffect(() => {
    if (errorDetails?.code !== 'document_missing') {
      setMissingFilesNotice(null)
      return
    }
    const gone = new Set(errorDetails.missingDocuments ?? [])
    const attached = selectedDocUuids.filter(uuid => gone.has(uuid))
    // Nothing left to remove: either already done, or the server named none.
    if (!attached.length) return
    setMissingFilesNotice(missingFilesMessage(
      attached.map(uuid => selectedDocNames[uuid]).filter(Boolean), gone.size, errorDetails.missingReason,
    ))
    setSelectedDocUuids(selectedDocUuids.filter(uuid => !gone.has(uuid)))
    setSelectedDocNames(Object.fromEntries(Object.entries(selectedDocNames).filter(([uuid]) => !gone.has(uuid))))
  }, [errorDetails, selectedDocUuids, selectedDocNames, setSelectedDocUuids, setSelectedDocNames])

  const handleConvertToKB = async () => {
    const docs = errorDetails?.oversizeDocuments ?? []
    if (!docs.length) return
    setConvertingToKB(true)
    try {
      const kb = await convertDocumentsToKB(docs.map(d => d.uuid))
      // Detach the now-oversized docs from the message so retrying with the KB
      // doesn't immediately re-trigger the same error.
      const oversizeUuids = new Set(docs.map(d => d.uuid))
      setSelectedDocUuids(selectedDocUuids.filter(u => !oversizeUuids.has(u)))
      const remainingNames: Record<string, string> = {}
      for (const [uuid, name] of Object.entries(selectedDocNames)) {
        if (!oversizeUuids.has(uuid)) remainingNames[uuid] = name
      }
      setSelectedDocNames(remainingNames)
      activateKB(kb.uuid, kb.title)
      clearError()
      toast('Converted to Knowledge Base. Ask your question again.', 'success')
    } catch (e) {
      toast(
        e instanceof Error ? e.message : 'Could not convert the documents to a Knowledge Base.',
        'error',
      )
    } finally {
      setConvertingToKB(false)
    }
  }

  // Remember handoff position without rendering during a native control's
  // click/key capture phase. A render there can restore its old checked value
  // before React receives the change event.
  const rememberReadingPosition = useCallback(() => {
    const el = scrollContainerRef.current
    if (el && el.offsetParent !== null && !restoringReadingPosition.current) readingPosition.current = el.scrollTop
  }, [])

  const handleScroll = useCallback(() => {
    const el = scrollContainerRef.current
    if (!el || el.offsetParent === null || restoringReadingPosition.current) return
    readingPosition.current = el.scrollTop
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    setShowScrollDown(distFromBottom > 80)
  }, [])

  // A card can grow after it renders (a chat-started run's report arrives
  // when its status loads), which the scroll checks below don't see.
  //
  // Reopening a conversation jumps to its newest message, then each earlier
  // run card loads its report above it. Until the reader scrolls, clicks,
  // taps or types in the conversation (or sends a message), the view stays
  // pinned to the newest message; after that a card's growth only re-checks
  // the scroll-down arrow, like any other incoming content.
  const newestPin = useFollowCardResizes(scrollContainerRef, setShowScrollDown)

  // Hiding a panel can clamp its scroll position as its dimensions collapse.
  // Restore the last visible reading position when returning from a source or editor.
  // While the view is pinned to the newest message, that is where it returns:
  // reports that loaded while the chat was hidden grew it, and the old
  // position would put the reader back above them (code review).
  useLayoutEffect(() => {
    const el = scrollContainerRef.current
    if (!el || el.offsetParent === null) return
    const target = () => newestPin.held() ? el.scrollHeight : readingPosition.current
    restoringReadingPosition.current = true
    el.scrollTo({ top: target(), behavior: 'instant' })
    const frame = requestAnimationFrame(() => {
      el.scrollTo({ top: target(), behavior: 'instant' })
      restoringReadingPosition.current = false
    })
    return () => { cancelAnimationFrame(frame); restoringReadingPosition.current = false }
  }, [workspaceMode, activeRightTab, openWorkflowId, openExtractionId, openAutomationId, newestPin])

  // Incoming content never auto-scrolls the view — it accumulates below the
  // fold and the scroll-down arrow appears, so reading isn't interrupted.
  useEffect(() => {
    const el = scrollContainerRef.current
    if (!el) return
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    if (distFromBottom > 80) {
      setShowScrollDown(true)
    }
  }, [messages, streamingContent, thinkingContent, segments])


  const prevConvoRef = useRef(conversationUuid)
  useEffect(() => {
    if (conversationUuid !== prevConvoRef.current) {
      prevConvoRef.current = conversationUuid
      awaitingLiveAnswer.current = false
      newestPin.release()
      setShowScrollDown(false)
    }
  }, [conversationUuid, newestPin])

  const hasLiveAnswerText = isStreaming && (
    streamingContent.trim().length > 0
    || segments.some(seg => seg.kind === 'text' && seg.content.trim().length > 0)
  )

  // If the user scrolled down past the top of an in-progress reply while tools
  // ran, the answer appears at the top of that reply above completed receipts.
  // Bring the start of the answer into view once when it first lands — never
  // if the reader scrolled UP to an earlier message (target below viewport).
  useEffect(() => {
    if (isStreaming && !hasLiveAnswerText) {
      awaitingLiveAnswer.current = true
      return
    }
    if (!awaitingLiveAnswer.current) return
    const lastMsg = messages[messages.length - 1]
    const committedAssistant = !isStreaming
      && messages !== historyMessages.current
      && lastMsg?.role === 'assistant'
      && Boolean(
        lastMsg.content?.trim()
        || lastMsg.segments?.some(seg => seg.kind === 'text' && seg.content.trim().length > 0),
      )
    if (!hasLiveAnswerText && !committedAssistant) {
      if (!isStreaming) awaitingLiveAnswer.current = false
      return
    }
    awaitingLiveAnswer.current = false
    const scroller = scrollContainerRef.current
    const target = hasLiveAnswerText ? streamingMessageRef.current : latestAssistantRef.current
    if (!scroller || !target || scroller.offsetParent === null) return
    const scrollerRect = scroller.getBoundingClientRect()
    const targetRect = target.getBoundingClientRect()
    if (targetRect.top < scrollerRect.top) {
      const top = Math.max(0, scroller.scrollTop + (targetRect.top - scrollerRect.top) - 12)
      const reduced = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
      if (typeof scroller.scrollTo === 'function') {
        scroller.scrollTo({ top, left: 0, behavior: reduced ? 'instant' : 'smooth' })
      } else {
        scroller.scrollTop = top
      }
    }
  }, [isStreaming, hasLiveAnswerText, messages])

  // Mirror the active conversation into workspace context so ActivityRail
  // can clear the chat when the user deletes the currently-open activity.
  useEffect(() => {
    setCurrentConversationUuid(conversationUuid)
    return () => setCurrentConversationUuid(null)
  }, [conversationUuid, setCurrentConversationUuid])

  // The messages a reopened conversation's history brought (the same array
  // useChat sets): they are not a message the user just sent, even when the
  // last one is theirs (an interrupted reply), whenever React renders them.
  const historyMessages = useRef<unknown[] | null>(null)
  const prevMsgCount = useRef(messages.length)
  useEffect(() => {
    if (messages.length > prevMsgCount.current && messages !== historyMessages.current) {
      const lastMsg = messages[messages.length - 1]
      if (lastMsg?.role === 'user') {
        newestPin.release()
        setShowScrollDown(false)
        const el = scrollContainerRef.current
        if (el) el.scrollTop = el.scrollHeight
      }
    }
    prevMsgCount.current = messages.length
  }, [messages, newestPin])

  const scrollToBottom = useCallback(() => {
    setShowScrollDown(false)
    const el = scrollContainerRef.current
    if (el) requestAnimationFrame(() => el.scrollTo({ top: el.scrollHeight, left: 0, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' }))
  }, [])

  useEffect(() => {
    if (isStreaming !== prevStreamingRef.current) {
      prevStreamingRef.current = isStreaming
      bumpActivitySignal()
    }
  }, [isStreaming, bumpActivitySignal])

  // Files a draft attaches ("Update page" adds a file's new version and drops
  // the old one). Merged into the scope, and re-applied if the conversation's
  // own scope finishes loading afterwards, so neither overwrites the other.
  const draftAttach = useRef<{ add: string[]; names: Record<string, string>; detach: string[] } | null>(null)
  const applyDraftAttach = useCallback(() => {
    const attach = draftAttach.current
    if (!attach) return
    setSelectedDocUuids(prev => [...prev.filter(u => !attach.detach.includes(u) && !attach.add.includes(u)), ...attach.add])
    setSelectedDocNames(prev => ({ ...prev, ...attach.names }))
  }, [setSelectedDocUuids, setSelectedDocNames])
  useEffect(() => {
    if (conversationToLoad && conversationToLoad !== lastLoadedConvo.current) {
      lastLoadedConvo.current = conversationToLoad
      // The scope remembers a new conversation after the response headers arrive.
      // A later parent render must not reload that same live conversation and
      // detach its stream (for example when resizing or refreshing project data).
      if (conversationToLoad === conversationUuid) return
      draftAttach.current = null
      loadHistory(conversationToLoad).then((data) => {
        if (data) {
          historyMessages.current = data.messages
          // Re-attach what the conversation was asked against (support
          // ticket): without it a follow-up went out with no document context.
          setFileAttachments(data.file_attachments ?? [])
          setUrlAttachments(data.url_attachments ?? [])
          const scope = data.scope
          if (scope?.documents) {
            setSelectedDocUuids(scope.documents.map(d => d.uuid))
            setSelectedDocNames(Object.fromEntries(scope.documents.map(d => [d.uuid, d.title])))
          }
          applyDraftAttach()
          if (scope?.folders) {
            setSelectedFolderUuids(scope.folders.map(f => f.uuid))
            setSelectedFolderNames(Object.fromEntries(scope.folders.map(f => [f.uuid, f.title])))
          }
          if (scope?.knowledge_bases) replaceKBs(scope.knowledge_bases)
          // An attachment the user made before leaving the workspace and has
          // not sent yet is newer than the conversation's saved scope.
          reapplyRestoredAttachments?.(conversationToLoad)
          if (scope?.unavailable) {
            const n = scope.unavailable
            toast(
              `${n} item${n === 1 ? '' : 's'} this conversation used ${n === 1 ? 'is' : 'are'} no longer available to you and ${n === 1 ? 'wasn\u2019t' : 'weren\u2019t'} re-attached.`,
              'info',
            )
          }
        }
        // Earlier runs' reports may still be loading: stay at the newest
        // message as they arrive, until the reader takes over. Armed now, so
        // a scroll or a switch of conversation in the next 50ms cancels it.
        const pinToNewest = data ? newestPin.arm() : null
        setTimeout(() => {
          const el = scrollContainerRef.current
          if (el) el.scrollTop = el.scrollHeight
          if (lastLoadedConvo.current === conversationToLoad) pinToNewest?.()
        }, 50)
      }).catch(() => {
        // loadHistory sets its own error state; swallow here so a failed
        // history fetch doesn't surface as an unhandled promise rejection.
      })
    }
  }, [conversationToLoad, conversationUuid, loadHistory, setSelectedDocUuids, setSelectedDocNames, setSelectedFolderUuids, setSelectedFolderNames, replaceKBs, toast, applyDraftAttach, reapplyRestoredAttachments, newestPin])

  const pendingHandled = useRef<PendingChatMessage | null>(null)
  useEffect(() => {
    // A message bound to a conversation waits until that conversation is the
    // loaded one (its activity id arrives with its history).
    const boundReady = !pendingMessage?.conversationUuid || (pendingMessage.conversationUuid === conversationUuid && !!activityId)
    if (pendingMessage && pendingMessage !== pendingHandled.current && boundReady && (!projectSkillBlocked || !!pendingMessage.skillUuid) && !isStreaming && !isLoadingHistory && !isSelectingSkill) {
      pendingHandled.current = pendingMessage
      const docs = pendingMessage.documentUuids ?? selectedDocUuids
      const folders = pendingMessage.folderUuids ?? selectedFolderUuids
      if (pendingMessage.draftOnly) {
        if (pendingMessage.documentUuids?.length) {
          draftAttach.current = { add: pendingMessage.documentUuids, names: pendingMessage.documentNames ?? {}, detach: pendingMessage.detachDocumentUuids ?? [] }
          applyDraftAttach()
        }
        if (pendingMessage.message.trim()) {
          stagedDraftRef.current = true
          stagedSourceRef.current = undefined
          setStagedDraft(true)
          setStagedSource(undefined)
          setPendingSourceNeed(false)
        }
        setDraftInsertion(previous => ({ id: (previous?.id ?? 0) + 1, text: pendingMessage.message }))
        focusChat()
      } else if (pendingMessage.skillUuid && pendingMessage.skillSelectionOnly) {
        void selectSkill(pendingMessage.skillUuid)
        focusChat()
      } else if (pendingMessage.skillUuid) {
        void send(pendingMessage.message, docs, selectedModel || undefined,
          activeKBs.map(kb => kb.uuid), undefined, folders, undefined, undefined,
          activeProjectUuid || undefined, pendingMessage.skillUuid)
        focusChat()
      } else {
        send(pendingMessage.message, docs, undefined, undefined, undefined, folders)
      }
      onPendingMessageConsumed?.()
    }
  }, [pendingMessage, projectSkillBlocked, isStreaming, isLoadingHistory, isSelectingSkill, focusChat, send, selectSkill, onPendingMessageConsumed, selectedDocUuids, selectedFolderUuids, selectedModel, activeKBs, activeProjectUuid, applyDraftAttach, conversationUuid, activityId])

  const hasDocContext = fileAttachments.length > 0 || urlAttachments.length > 0 || selectedDocUuids.length > 0 || selectedFolderUuids.length > 0

  // For the banner / pills: prefer the doc the user is actively viewing, but
  // fall back to any selected-but-still-processing doc so the chat doesn't
  // claim "ready for analysis" while OCR/indexing is still in flight.
  // Only a dropped file still attached counts: a deselected or deleted one
  // must not hold the banner (and with it the returning home) on "processing".
  const attachedDroppedUuids = [...justDroppedUuids].filter(u => selectedDocUuids.includes(u))
  const firstDroppedUuid = attachedDroppedUuids[0]
  const bannerProcessingDoc = processingDoc ?? (selectedDocsProcessing.length > 0
    ? { title: selectedDocsProcessing[0].title, status: selectedDocsProcessing[0].status }
    : firstDroppedUuid
      ? { title: selectedDocNames[firstDroppedUuid] || 'Document', status: dropStatusByUuid[firstDroppedUuid] || 'processing' }
      : null)
  const processingCount = processingDoc ? 1 : Math.max(selectedDocsProcessing.length, attachedDroppedUuids.length)

  // Per-document readiness: a selected doc is "processing" if FileBrowser
  // reports it not-ready, or it was just dropped and hasn't been reported yet.
  // Drives the live chip state and the send gate (Phase 4).
  const processingByUuid: Record<string, boolean> = {}
  for (const d of selectedDocsProcessing) {
    processingByUuid[d.uuid] = !isDocReady({ task_status: d.status })
  }
  for (const uuid of justDroppedUuids) {
    if (!(uuid in processingByUuid)) processingByUuid[uuid] = true
  }
  const anySelectedProcessing = selectedDocUuids.some(u => processingByUuid[u])

  // Build the in-chat processing cell: every attached doc still working, plus
  // any that just finished (kept briefly via recentlyReady) so the user gets a
  // visible "Ready" beat. Best-known stage comes from the poll, falling back to
  // FileBrowser's report. Skips docs the user has since removed.
  const statusFor = (u: string): string | null => {
    if (u in dropStatusByUuid) return dropStatusByUuid[u]
    const d = selectedDocsProcessing.find(x => x.uuid === u)
    return d ? d.status : null
  }
  const processingCellDocs: ProcessingCellDoc[] = []
  for (const u of selectedDocUuids) {
    if (processingByUuid[u]) {
      processingCellDocs.push({ uuid: u, name: selectedDocNames[u] || 'Document', status: statusFor(u), phase: 'processing' })
    }
  }
  for (const [u, phase] of Object.entries(recentlyReady)) {
    // Extraction failures already have a quiet attachment state, the assistant's
    // answer, and a Files retry path. Do not add a generic processing card and
    // a repeated red alert for the same failure.
    if (phase === 'error') continue
    if (!processingByUuid[u] && selectedDocUuids.includes(u) && !processingCellDocs.some(d => d.uuid === u)) {
      processingCellDocs.push({ uuid: u, name: selectedDocNames[u] || 'Document', status: statusFor(u), phase })
    }
  }

  // Poll just-dropped docs to authoritative readiness. FileBrowser only reports
  // status for docs selected *in the browser*, so a chat-dropped doc may never
  // appear in selectedDocsProcessing — poll_status is the source of truth here.
  // A file removed from the chat is no longer waited on.
  useEffect(() => {
    setJustDroppedUuids(prev => {
      const kept = [...prev].filter(u => selectedDocUuids.includes(u))
      return kept.length === prev.size ? prev : new Set(kept)
    })
  }, [selectedDocUuids])

  // Clears each uuid once text extraction completes (or fails), which both
  // stops its chip spinning and releases any held message.
  useEffect(() => {
    if (justDroppedUuids.size === 0) return
    let cancelled = false
    const tick = async () => {
      const uuids = [...justDroppedUuids]
      const gone: string[] = []
      const results = await Promise.all(
        uuids.map(u => pollStatus(u).then(r => ({ u, r })).catch((err: unknown) => {
          // A deleted document never finishes: stop waiting for it.
          if (err instanceof ApiError && err.status === 404) gone.push(u)
          return null
        })),
      )
      if (cancelled) return
      if (gone.length) {
        setJustDroppedUuids(prev => {
          const next = new Set(prev)
          gone.forEach(u => next.delete(u))
          return next
        })
      }
      const ok = results.filter(
        (x): x is { u: string; r: Awaited<ReturnType<typeof pollStatus>> } => x !== null,
      )
      // Capture the live stage so the in-chat cell can name what's happening.
      setDropStatusByUuid(prev => {
        const next = { ...prev }
        for (const { u, r } of ok) next[u] = r.status
        return next
      })
      const done = ok.filter(({ r }) => r.complete || !!r.raw_text || !!r.error_message)
      if (done.length) {
        setDocumentErrors(prev => {
          const next = { ...prev }
          for (const { u, r } of done) {
            if (r.error_message) next[u] = r.error_message
            else delete next[u]
          }
          return next
        })
        updateDocumentReadinessRef.current?.(done.map(({ u, r }) => {
          const isErr = Boolean(r.error_message) || r.status === 'error'
          const docInfo = {
            processing: isErr ? false : (r.complete ? Boolean(r.processing) : false),
            task_status: isErr ? 'error' : (r.complete ? (r.status ?? 'complete') : 'complete'),
            valid: r.valid ?? true,
            validation_feedback: r.validation_feedback,
            extraction_low_quality: r.extraction_low_quality,
            extraction_stopped: r.extraction_stopped,
          }
          return {
            uuid: u,
            title: r.title || selectedDocNamesRef.current[u] || 'Document',
            message: documentReadinessMessage(docInfo),
            state: documentReadinessState(docInfo),
          }
        }))
        // Flag each finished doc as ready/errored for a brief grace window, then
        // clear it so the cell can collapse once the user has seen the result.
        setRecentlyReady(prev => {
          const next = { ...prev }
          for (const { u, r } of done) next[u] = r.error_message ? 'error' : 'ready'
          return next
        })
        for (const { u } of done) {
          if (readyTimers.current[u]) clearTimeout(readyTimers.current[u])
          readyTimers.current[u] = setTimeout(() => {
            setRecentlyReady(prev => { const n = { ...prev }; delete n[u]; return n })
            setDropStatusByUuid(prev => { const n = { ...prev }; delete n[u]; return n })
            delete readyTimers.current[u]
          }, 4000)
        }
        setJustDroppedUuids(prev => {
          const next = new Set(prev)
          done.forEach(({ u }) => next.delete(u))
          return next
        })
      }
    }
    tick()
    const id = setInterval(tick, 2500)
    return () => { cancelled = true; clearInterval(id) }
  }, [justDroppedUuids])

  const handleSend = (message: string, includeOnboardingContext?: boolean, pageApproval?: string, cardDecision?: CardDecision) => {
    if (isLoadingHistory || isStreaming || isSelectingSkill || projectSkillBlocked) return false
    if (conversationUuid && !activityId) {
      toast('Reopen this conversation from Activity before sending.', 'info')
      return false
    }
    if (chatUploads.uploading || linkLoading) {
      toast('Wait for the attachment transfer to finish before sending.', 'info')
      return false
    }
    // Auto-hold: if the user attached document(s) that aren't readable yet,
    // don't fire a question at a file the model can't see. Queue it and let the
    // readiness effect below auto-send once text extraction finishes.
    if (anySelectedProcessing && !pageApproval) {
      setHeldMessage({ message, includeOnboardingContext })
      return true
    }
    // Use the locked ref so remounts / refetches can't flip this mid-conversation.
    const firstSession = effectiveFirstSession && !hasDocContext && !activeKBUuid && !activeProjectUuid
    send(message, selectedDocUuids, selectedModel || undefined, activeKBs.map(kb => kb.uuid), includeOnboardingContext, selectedFolderUuids, firstSession || undefined, undefined, activeProjectUuid || undefined, undefined, pageApproval, cardDecision)
    // Defer markFirstSessionComplete until the user has had enough exchanges
    // to experience the value discovery (at least 3 user messages).
    // messages.length counts both user + assistant; 4 = 2 full exchanges done.
    if (firstSession && !firstSessionMarked.current && messages.length >= 4) {
      firstSessionMarked.current = true
      markFirstSessionComplete().catch(() => {})
    }
    return true
  }

  /** A bare "yes" approves the current step, exactly as if its button were
   * clicked (typedApprovalTarget). Returns true when handled here. */
  const sendTypedApproval = (message: string): boolean => {
    const target = typedApprovalTarget(message, messages, pendingApprovals)
    if (target === null) return false
    if ('ask' in target) {
      setWhichOne(target.ask)
      return true
    }
    if (!handleSend(message, undefined, target.approve.pageApproval, { approve: target.approve.id })) {
      throw new Error('Message was not sent. Check the current conversation and attachments, then try again.')
    }
    return true
  }

  // Keep the latest handleSend in a ref so the auto-fire effect can call it
  // without re-subscribing on every render (handleSend isn't memoized).
  const handleSendRef = useRef(handleSend)
  handleSendRef.current = handleSend

  // When the user attaches content right after the assistant asked for it, keep
  // the conversation moving instead of leaving the assistant idle. We queue a
  // brief acknowledgement as a held message; the effect above sends it once any
  // freshly-uploaded doc finishes processing. Guards keep it unobtrusive: only
  // when the assistant spoke last (it's waiting on the user), nothing is already
  // streaming, and the user hasn't queued their own message (which takes
  // precedence — handleSend overwrites this held message).
  const maybeContinueAfterAttach = (what: string) => {
    const last = messages[messages.length - 1]
    if (!shouldAutoContinueAfterAttach({
      lastMessageRole: last?.role, isStreaming, hasHeldMessage: !!heldMessage,
    })) return
    setHeldMessage({ message: `I've attached ${what}.` })
  }

  const handleRunDemo = () => {
    // Once the user brings their own sources, demonstrate value on those
    // sources through the normal send path (including processing readiness).
    if (hasDocContext || activeKBs.length > 0 || activeProjectUuid || activeSkill) {
      handleSend('Show me what you can do with the content attached to this chat. Start with a brief summary, extract the most useful facts or action items, and cite the sources. Suggest a relevant next step based on what you find.')
      return
    }
    if (isLoadingHistory) return false
    if (chatUploads.uploading || linkLoading) {
      toast('Wait for the attachment transfer to finish before sending.', 'info')
      return false
    }
    send(
      `Show me what ${branding.appName} can do`,
      selectedDocUuids,
      selectedModel || undefined,
      undefined, // knowledgeBaseUuids
      undefined, // includeOnboardingContext
      undefined, // folderUuids
      undefined, // isFirstSession
      true, // runDemo
    )
  }


  const queryClient = useQueryClient()

  const chatUploads = useChatUploads((uuid, file) => {
    setSelectedDocUuids(prev => prev.includes(uuid) ? prev : [...prev, uuid])
    setSelectedDocNames(prev => ({ ...prev, [uuid]: file.name }))
    setJustDroppedUuids(prev => new Set([...prev, uuid]))
    void queryClient.invalidateQueries({ queryKey: ['documents'] })
    maybeContinueAfterAttach(`"${file.name}"`)
  })
  // Auto-fire a held message once all attached docs are readable. A doc that
  // errored out counts as "ready" (isDocReady), so the turn fires and the
  // backend explains the failure rather than the message hanging forever.
  useEffect(() => {
    if (!heldMessage || projectSkillBlocked || anySelectedProcessing || chatUploads.uploading || linkLoading || isStreaming || isSelectingSkill || isLoadingHistory) return
    const { message, includeOnboardingContext } = heldMessage
    setHeldMessage(null)
    handleSendRef.current(message, includeOnboardingContext)
  }, [heldMessage, projectSkillBlocked, anySelectedProcessing, chatUploads.uploading, linkLoading, isStreaming, isSelectingSkill, isLoadingHistory])

  const attachLoading = chatUploads.uploading || linkLoading
  const handleAttachFile = (files: File[]) => {
    const { toUpload: uploadNames, dupes } = partitionNewFiles(
      files.map(file => file.name),
      [...selectedDocUuids.map(uuid => selectedDocNames[uuid]).filter(Boolean), ...chatUploads.uploads.map(item => item.file.name)],
    )
    const uploadSet = new Set(uploadNames)
    const seen = new Set<string>()
    const toUpload = files.filter(file => {
      if (!uploadSet.has(file.name) || seen.has(file.name)) return false
      seen.add(file.name)
      return true
    })
    if (dupes.length) toast(`${dupes[0]}${dupes.length > 1 ? ` and ${dupes.length - 1} more` : ''} already added. Retry failed uploads below.`, 'info')
    chatUploads.add(toUpload)
  }

  // Share what this chat is looking at, so a co-worker doesn't rebuild it
  // (support ticket). Only library items travel: a file uploaded into this chat
  // or an attached web link belongs to this conversation, not the library.
  const handleShareSetup = async () => {
    const url = buildChatSetupUrl({
      kbUuids: activeKBs.map(kb => kb.uuid),
      docUuids: selectedDocUuids,
      folderUuids: selectedFolderUuids,
      skillUuid: activeSkill?.uuid,
    })
    const parts = [
      activeKBs.length && `${activeKBs.length} knowledge base${activeKBs.length === 1 ? '' : 's'}`,
      selectedDocUuids.length && `${selectedDocUuids.length} document${selectedDocUuids.length === 1 ? '' : 's'}`,
      selectedFolderUuids.length && `${selectedFolderUuids.length} folder${selectedFolderUuids.length === 1 ? '' : 's'}`,
      activeSkill && `Skill: ${activeSkill.title}`,
    ].filter(Boolean)
    const leftOut = fileAttachments.length + urlAttachments.length > 0
      ? ' Files uploaded into this chat and web links aren\u2019t included.'
      : ''
    try {
      await navigator.clipboard.writeText(url)
      toast(`Chat setup link copied: ${parts.join(', ')}. Whoever opens it needs access to each one.${leftOut}`, 'success')
    } catch {
      toast('Could not copy link to clipboard.', 'error')
    }
  }

  const handleAttachLink = async (url: string) => {
    setLinkLoading(true)
    try {
      const result = await addLink(url, activityId)
      setUrlAttachments((prev) => [
        ...prev,
        {
          id: result.attachment_id,
          url,
          title: result.title,
          created_at: new Date().toISOString(),
        },
      ])
      if (result.activity_id && result.conversation_uuid) {
        setActivity(result.activity_id, result.conversation_uuid)
      }
      maybeContinueAfterAttach(result.title ? `"${result.title}"` : url)
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Failed to add website', 'error')
    } finally {
      setLinkLoading(false)
    }
  }

  const handleRemoveFile = async (id: string) => {
    try {
      await removeDocument(id)
      setFileAttachments((prev) => prev.filter((a) => a.id !== id))
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Failed to remove file', 'error')
    }
  }

  const handleRemoveUrl = async (id: string) => {
    try {
      await removeLink(id)
      setUrlAttachments((prev) => prev.filter((a) => a.id !== id))
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Failed to remove link', 'error')
    }
  }

  const handleDragEnter = useCallback((e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    dragCounter.current++
    if (e.dataTransfer.types.includes('Files')) setDragOver(true)
  }, [])

  const handleDragOver = useCallback((e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
  }, [])

  const handleDragLeave = useCallback((e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    dragCounter.current--
    if (dragCounter.current <= 0) {
      dragCounter.current = 0
      setDragOver(false)
    }
  }, [])

  const handleDrop = (e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    dragCounter.current = 0
    setDragOver(false)
    if (e.dataTransfer.files.length > 0) {
      const files = Array.from(e.dataTransfer.files)
      handleAttachFile(files)
    }
  }

  // Titles of everything selected this session, by ID, so an export can name
  // what each message was sent with after the selection has changed. It only
  // grows: an ID's title doesn't change by being deselected.
  // The out-of-tokens notice's top-up: on success the blocked message is sent again.
  const [topUpOpen, setTopUpOpen] = useState(false)
  const scopeNamesRef = useRef<Record<string, string>>({})
  useEffect(() => {
    Object.assign(scopeNamesRef.current, selectedDocNames, selectedFolderNames)
    for (const kb of activeKBs) if (kb.title) scopeNamesRef.current[kb.uuid] = kb.title
    if (activeProjectUuid && activeProjectTitle) scopeNamesRef.current[activeProjectUuid] = activeProjectTitle
  }, [selectedDocNames, selectedFolderNames, activeKBs, activeProjectUuid, activeProjectTitle])

  const homeActionsDisabled = isLoadingHistory || attachLoading || !!processingDoc
  const showFirstSessionHome = workspaceMode === 'chat' && effectiveFirstSession && !hasDocContext && !activeKBUuid && !activeProjectUuid && !stagedDraft && messages.length === 0 && !isStreaming && !isLoadingHistory && !onboardingLoading
  const showReturningHome = workspaceMode === 'chat' && !effectiveFirstSession
    && messages.length === 0
    && !isStreaming
    && !onboardingLoading
    && !isLoadingHistory
    && !bannerProcessingDoc
    && !activeProjectUuid
    && !activeKBUuid
    && !hasDocContext
    && !stagedDraft
  const showSupportingHome = workspaceMode !== 'chat' && !hasDocContext && !activeKBUuid && !activeProjectUuid && !stagedDraft && messages.length === 0 && !isStreaming && !isLoadingHistory && !onboardingLoading
  const showContextualEmptyState = (!effectiveFirstSession || hasDocContext || !!activeKBUuid || !!activeProjectUuid || stagedDraft)
    && messages.length === 0
    && !isStreaming
    && !onboardingLoading
    && !isLoadingHistory
    && !showFirstSessionHome
    && !showReturningHome
    && !showSupportingHome

  const attachedDocCount = new Set([...selectedDocUuids, ...fileAttachments.map(file => file.id)]).size
  const isSingleDocOnly = attachedDocCount === 1 && selectedFolderUuids.length === 0 && urlAttachments.length === 0
  const docTarget = isSingleDocOnly ? 'this document' : 'selected documents'
  const failedDocCount = selectedDocUuids.filter(u => Boolean(documentErrors[u] || documentStates[u] === 'failed' || documentStates[u] === 'stopped')).length
  const allAttachedDocsFailed = selectedDocUuids.length > 0
    && fileAttachments.length === 0
    && selectedFolderUuids.length === 0
    && urlAttachments.length === 0
    && !activeKBUuid
    && !activeProjectUuid
    && failedDocCount === selectedDocUuids.length
  const allAttachedDocsStopped = allAttachedDocsFailed
    && selectedDocUuids.every(u => !documentErrors[u] && documentStates[u] === 'stopped')
  const hasStoppedAndFailed = allAttachedDocsFailed
    && !allAttachedDocsStopped
    && selectedDocUuids.some(u => !documentErrors[u] && documentStates[u] === 'stopped')
  const partialFailedDocs = failedDocCount > 0 && !allAttachedDocsFailed
  const attachedSourceKinds = [attachedDocCount > 0, selectedFolderUuids.length > 0, urlAttachments.length > 0].filter(Boolean).length
  const hasLowerContent = Boolean(error || heldMessage || queuedMessages.length > 0 || contextNotices.length > 0 || (planTasks && planTasks.length > 0))
  const centerStagedEmptyState = stagedDraft && !hasLowerContent
  const emptyStateBanner: { title: string; message: string; attention?: boolean; alert?: boolean } = (() => {
    if (bannerProcessingDoc) {
      return {
        title: processingCount > 1 ? `Preparing ${processingCount} documents…` : stageCopy(bannerProcessingDoc.status).title,
        message: processingCount > 1
          ? "We'll be ready as soon as each document finishes processing."
          : stageCopy(bannerProcessingDoc.status).message,
      }
    }
    if (attachLoading) {
      return {
        title: chatUploads.uploading ? 'Uploading attachment…' : 'Adding website…',
        message: stagedDraft
          ? `Wait for the ${chatUploads.uploading ? 'upload' : 'website'} to finish, then review your draft below and press Send.`
          : `Your ${chatUploads.uploading ? 'attachment is transferring' : 'website is being added'}. Send becomes available once it finishes.`,
      }
    }
    if (isSelectingSkill) {
      return {
        title: 'Loading Skill…',
        message: 'Applying the selected Skill to this chat. Send becomes available in a moment.',
      }
    }
    if (projectSkillBlocked) {
      return {
        title: 'Could not load default Skill',
        message: 'Choose Retry default Skill or Continue without Skill below before sending.',
        attention: true,
        alert: !error,
      }
    }
    if (allAttachedDocsFailed) {
      return {
        title: isSingleDocOnly ? 'Document needs attention' : 'Documents need attention',
        message: allAttachedDocsStopped
          ? isSingleDocOnly
            ? 'Text extraction was stopped for the attached file. Retry extraction in Files or attach a different copy before sending.'
            : 'Text extraction was stopped for the attached files. Retry extraction in Files or attach different copies before sending.'
          : hasStoppedAndFailed
            ? 'Text extraction failed or was stopped for the attached files. Retry extraction in Files or attach different copies before sending.'
            : isSingleDocOnly
              ? 'Text extraction failed for the attached file. Retry extraction in Files or attach a different copy before sending.'
              : 'Text extraction failed for the attached files. Retry extraction in Files or attach different copies before sending.',
        attention: true,
        alert: true,
      }
    }
    if (stagedDraft) {
      if (pendingSourceNeed) {
        const sourceHint = stagedSource === 'knowledge'
          ? 'Choose a knowledge base below, then review your draft and press Send.'
          : stagedSource === 'pair'
            ? attachedDocCount === 1
              ? 'Add one more file below, then review your draft and press Send.'
              : 'Select at least two files below, then review your draft and press Send.'
            : stagedSource === 'file'
              ? 'Add a document below, then review your draft and press Send.'
              : 'Finish adding your sources below, then review your draft and press Send.'
        return {
          title: 'Almost ready',
          message: sourceHint,
        }
      }
      if (partialFailedDocs) {
        return {
          title: 'Review attached files before sending',
          message: `${failedDocCount === 1 ? '1 attached file has' : `${failedDocCount} attached files have`} no readable text. Retry in Files or remove ${failedDocCount === 1 ? 'it' : 'them'} above before sending your draft.`,
          attention: true,
        }
      }
      let readyMessage = 'Review or edit your draft below, then press Enter or Send.'
      if (activeProjectUuid) {
        readyMessage = `Your draft is ready for ${activeProjectTitle || 'this project'}. Review or edit it below, then press Enter or Send.`
      } else if (activeKBUuid && hasDocContext) {
        readyMessage = 'Your sources are ready. Review or edit your draft below, then press Enter or Send.'
      } else if (activeKBUuid) {
        readyMessage = activeKBs.length === 1
          ? `${activeKBTitle ? `“${activeKBTitle}”` : 'Your knowledge base'} is attached. Review or edit your draft below, then press Enter or Send.`
          : `${activeKBs.length} knowledge bases are attached. Review or edit your draft below, then press Enter or Send.`
      } else if (hasDocContext) {
        if (attachedSourceKinds > 1) {
          readyMessage = 'Your sources are ready. Review or edit your draft below, then press Enter or Send.'
        } else if (selectedFolderUuids.length > 0) {
          readyMessage = `${selectedFolderUuids.length === 1 ? 'Your folder is attached' : `Your ${selectedFolderUuids.length} folders are attached`}. Review or edit your draft below, then press Enter or Send.`
        } else if (urlAttachments.length > 0) {
          readyMessage = `${urlAttachments.length === 1 ? 'Your link is attached' : `Your ${urlAttachments.length} links are attached`}. Review or edit your draft below, then press Enter or Send.`
        } else {
          readyMessage = `${isSingleDocOnly ? 'Your document is ready' : 'Your documents are ready'}. Review or edit your draft below, then press Enter or Send.`
        }
      }
      return { title: 'Ready to send', message: readyMessage }
    }
    if (activeProjectUuid) {
      if (partialFailedDocs) {
        return {
          title: 'Ask about this project',
          message: `${failedDocCount === 1 ? '1 attached file has' : `${failedDocCount} attached files have`} no readable text. Retry in Files or remove ${failedDocCount === 1 ? 'it' : 'them'} above, or ask across this project.`,
          attention: true,
        }
      }
      return {
        title: 'Ask about this project',
        message: projectEmpty
          ? 'No files in this project yet. Add files in the Files tab and I’ll answer from them. You can still ask me anything.'
          : projectIndexing
            ? 'Indexing this project’s files. You can chat now; answers get better as indexing finishes.'
            : `Ask questions across every file in this project (${projectFileCount} ${projectFileCount === 1 ? 'file' : 'files'}).`,
      }
    }
    if (activeKBUuid) {
      return {
        title: activeKBs.length > 1
          ? `${activeKBs.length} knowledge bases attached`
          : activeKBTitle
            ? `Knowledge Base: ${activeKBTitle}`
            : 'Knowledge Base',
        message: partialFailedDocs
          ? `${failedDocCount === 1 ? '1 attached file has' : `${failedDocCount} attached files have`} no readable text. Retry in Files or remove ${failedDocCount === 1 ? 'it' : 'them'} above, or ask across your remaining sources.`
          : 'Ask questions grounded in your indexed documents and sources.',
        attention: partialFailedDocs,
      }
    }
    if (hasDocContext) {
      if (partialFailedDocs) {
        return {
          title: 'Some attached files need attention',
          message: `${failedDocCount === 1 ? '1 attached file has' : `${failedDocCount} attached files have`} no readable text. Retry in Files or remove ${failedDocCount === 1 ? 'it' : 'them'} above, or ask about the remaining sources.`,
          attention: true,
        }
      }
      if (attachedDocCount === 0 && attachedSourceKinds === 1 && selectedFolderUuids.length > 0) {
        return {
          title: selectedFolderUuids.length === 1 ? 'Folder ready for analysis' : 'Folders ready for analysis',
          message: selectedFolderUuids.length === 1
            ? 'Summarize, extract data, or ask anything about the files in this folder.'
            : 'Summarize, extract data, compare, or ask anything about the files in these folders.',
        }
      }
      if (attachedDocCount === 0 && attachedSourceKinds === 1 && urlAttachments.length > 0) {
        return {
          title: urlAttachments.length === 1 ? 'Link ready for analysis' : 'Links ready for analysis',
          message: urlAttachments.length === 1
            ? 'Summarize or ask anything about this web page.'
            : 'Summarize, compare, or ask anything about these web pages.',
        }
      }
      return {
        title: isSingleDocOnly ? 'Document ready for analysis' : 'Documents ready for analysis',
        message: isSingleDocOnly
          ? 'Summarize, extract data, or ask anything about this document.'
          : 'Summarize, extract data, compare, or ask anything about your selected documents.',
      }
    }
    return {
      title: onboardingStatus?.maturity_stage && onboardingStatus.maturity_stage !== 'newcomer'
        ? 'Welcome back'
        : 'What would you like to work on?',
      message: (onboardingStatus?.recent_activity?.length ?? 0) > 0
        ? 'Here\'s what\'s been happening in your workspace.'
        : 'Select documents to analyze, activate a knowledge base, or ask me anything.',
    }
  })()
  const quickActionsDisabled = !!bannerProcessingDoc || attachLoading || isSelectingSkill
  const demoActionDisabled = homeActionsDisabled || isSelectingSkill
  const topExtractionName = onboardingStatus?.top_extraction_set_name?.trim() || ''
  const topWorkflowName = onboardingStatus?.top_workflow_name?.trim() || ''
  const showHome = showFirstSessionHome || showReturningHome

  return (
    <div
      className={`chat-pane flex h-full min-h-0 flex-col${showHome ? ' chat-pane--home' : ''}`}
      onDragEnter={handleDragEnter}
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      style={{ position: 'relative' }}
    >
      {/* Drop overlay */}
      {dragOver && (
        <div
          style={{
            position: 'absolute',
            inset: 0,
            zIndex: 1000,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 'var(--workspace-space-8)',
            backgroundColor: 'color-mix(in srgb, var(--highlight-color, #eab308) 6%, rgba(255,255,255,0.95))',
            border: '2px dashed var(--highlight-color, #eab308)',
            borderRadius: 'var(--ui-radius, 12px)',
            pointerEvents: 'none',
          }}
        >
          <Upload size={32} style={{ color: 'var(--highlight-on-light, #806600)' }} />
          <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: 'var(--highlight-on-light, #806600)' }}>
            Drop files to add to chat &amp; files
          </div>
          <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#6b7280' }}>
            pdf, doc, docx, xls, xlsx, csv, txt, md, png, jpg, jpeg
          </div>
        </div>
      )}

      {/* Attachments bar */}
      {showExistingFiles && <ExistingFilesDialog
        attachedUuids={selectedDocUuids}
        selectionHint={
          pendingSourceNeed
            ? stagedSource === 'pair'
              ? attachedDocCount === 1
                ? 'Select at least 1 more file to continue.'
                : 'Select at least 2 files to continue.'
              : stagedSource === 'file'
                ? 'Select a file to continue.'
                : undefined
            : undefined
        }
        onAttach={files => {
          setSelectedDocUuids(previous => [...new Set([...previous, ...files.map(file => file.uuid)])])
          setSelectedDocNames(previous => ({ ...previous, ...Object.fromEntries(files.map(file => [file.uuid, file.title])) }))
          const readinessUpdates = files
            .filter(file => file.processing !== undefined || file.task_status !== undefined || file.valid !== undefined)
            .map(file => {
              // In-progress files are already tracked by justDroppedUuids (chip spinner + banner + pollStatus);
              // clear any stale failed/stopped entry without planting a sticky "Indexing…" InputReadinessNotice.
              if (!isDocReady(file)) {
                return { uuid: file.uuid, title: file.title, message: null, state: undefined }
              }
              return {
                uuid: file.uuid,
                title: file.title,
                message: documentReadinessMessage({
                  processing: Boolean(file.processing),
                  task_status: file.task_status ?? null,
                  valid: file.valid ?? true,
                  validation_feedback: file.validation_feedback,
                  extraction_low_quality: file.extraction_low_quality,
                  ingestion_warning_text: file.ingestion_warning_text,
                  extraction_stopped: file.extraction_stopped,
                }),
                state: documentReadinessState(file),
              }
            })
          if (readinessUpdates.length) updateDocumentReadiness?.(readinessUpdates)
          const stillProcessing = files.filter(file => !isDocReady(file))
          if (stillProcessing.length) {
            setJustDroppedUuids(previous => {
              const next = new Set(previous)
              stillProcessing.forEach(file => next.add(file.uuid))
              return next
            })
            setDropStatusByUuid(previous => ({
              ...previous,
              ...Object.fromEntries(stillProcessing.map(file => [file.uuid, file.task_status || 'processing'])),
            }))
          }
          focusChat()
        }}
        onClose={() => setShowExistingFiles(false)}
      />}
      <AttachmentList
        activeSkill={activeSkill}
        skillBusy={isStreaming || isLoadingHistory || isSelectingSkill}
        onChangeSkill={() => setSkillDialog('change')}
        onRemoveSkill={() => void selectSkill(null)}
        onInspectSkill={() => setSkillDialog('inspect')}
        fileAttachments={fileAttachments}
        urlAttachments={urlAttachments}
        selectedDocUuids={selectedDocUuids}
        selectedDocNames={selectedDocNames}
        processingByUuid={processingByUuid}
        documentErrors={documentErrors}
        documentStates={documentStates}
        selectedFolderUuids={selectedFolderUuids}
        selectedFolderNames={selectedFolderNames}
        knowledgeBases={activeKBs}
        knowledgeHealth={knowledgeHealth}
        onDetachKB={detachKB}
        onShareKB={(kb) => shareLink('kb', kb.uuid, kb.title || undefined)}
        onShareSetup={
          activeSkill || activeKBs.length + selectedDocUuids.length + selectedFolderUuids.length > 0
            ? handleShareSetup
            : undefined
        }
        onDeselectFolder={(uuid) => {
          setSelectedFolderUuids(selectedFolderUuids.filter(u => u !== uuid))
          const next = { ...selectedFolderNames }
          delete next[uuid]
          setSelectedFolderNames(next)
        }}
        onRemoveFile={handleRemoveFile}
        onRemoveUrl={handleRemoveUrl}
        onDeselectDoc={(uuid) => {
          setSelectedDocUuids(selectedDocUuids.filter(u => u !== uuid))
          const next = { ...selectedDocNames }
          delete next[uuid]
          setSelectedDocNames(next)
        }}
      />

      {skillDialog && activeSkill && <ChatSkillDialog
        mode={skillDialog}
        skill={activeSkill}
        disabled={isStreaming || isLoadingHistory || isSelectingSkill}
        onSelect={selectSkill}
        onClose={() => setSkillDialog(null)}
      />}
      {skillReview && <SkillReviewDialog
        skill={skillReview.skill}
        accepting={skillReview.accepting}
        error={skillReview.error}
        onAccept={() => void acceptReviewedSkill()}
        onCancel={cancelSkillReview}
      />}

      {chatUploads.uploads.length > 0 && (
        <div className="chat-upload-list" aria-label="File uploads">
          {chatUploads.uploads.map(upload => (
            <div key={upload.id} className="chat-upload-item">
              <div role="status"><strong>{upload.file.name}</strong><span>
                {upload.status === 'uploading' ? 'Uploading… It will be attached to your next question. Nothing runs until you send it.' : upload.status === 'canceled' ? 'Upload canceled. Check Files before retrying if the transfer had already reached the server.' : `Upload failed: ${upload.error}`}
              </span></div>
              {upload.status === 'uploading'
                ? <button type="button" onClick={() => chatUploads.cancel(upload.id)} aria-label={`Cancel upload: ${upload.file.name}`}>Cancel upload</button>
                : <><button type="button" onClick={() => chatUploads.retry(upload)} aria-label={`Retry upload: ${upload.file.name}`}>Retry</button><button type="button" onClick={() => chatUploads.dismiss(upload.id)} aria-label={`Dismiss upload: ${upload.file.name}`}>Dismiss</button></>}
            </div>
          ))}
        </div>
      )}

      {linkLoading && <div role="status" className="px-4 py-2 text-sm text-gray-600">Adding website…</div>}
      {effectiveFirstSession && hasDocContext && (
        <div className="first-task-progress" role="status">
          <strong>{messages.some(message => message.role === 'assistant') ? '3. Check the evidence' : '2. Ask a question'}</strong>
          <span>{messages.some(message => message.role === 'assistant') ? 'Open source references in the answer to compare it with the original document. Then use Export conversation for handoff, or ask the assistant to turn this task into a reusable workflow.' : 'Your document is attached. Ask a specific question, such as “What are the key deadlines?”'}</span>
        </div>
      )}
      {isLoadingHistory && <div role="status" className="px-4 py-3 text-sm text-gray-600">Loading conversation…</div>}
      {/* Keep one composer mounted across home, source selection, and chat. */}
      <div className="chat-composer-slot">
        {/* Floats centered over the end of the conversation, just above the composer. */}
        {showScrollDown && !showHome && <button type="button" onClick={scrollToBottom} aria-label="Scroll to bottom" title="Latest message" className="chat-scroll-down"><ArrowDown size={20} aria-hidden="true" /></button>}
        {projectSkillBlocked && <div className="flex gap-3 px-4 py-2 text-sm"><button className="underline" onClick={() => void initializeProjectSkill(activeProjectUuid, true)}>Retry default Skill</button><button className="underline" onClick={() => void selectSkill(null)}>Continue without Skill</button></div>}
        {showHome && <div className="home-compose-heading">
          <p className="home-eyebrow">{branding.orgName}{workspaceLabel ? ` · ${workspaceLabel}` : ''}</p>
          <h2>What would you like to get done?</h2>
        </div>}
        {(attachLoading || anySelectedProcessing || isLoadingHistory) && <div role="status" className="px-4 py-2 text-xs text-gray-600">{attachLoading ? 'Attachments are transferring. Keep typing; Send becomes available when the transfer finishes.' : isLoadingHistory ? 'Loading this conversation. Keep typing; Send becomes available when it has loaded.' : 'Attached files are processing. Send will queue your question until processing finishes.'}</div>}
        {/* Busy-chat submissions wait for their own turn. */}
        {modelPreference.error && <div role="alert" className="px-4 py-2 text-sm text-red-800">{modelPreference.error} <button type="button" onClick={modelPreference.retry} className="underline">Retry model preference</button></div>}
        {modelPreference.saving && <p role="status" className="px-4 py-1 text-xs text-gray-600">Saving default model…</p>}
        {!showHome && <CertificationRefreshNotice />}
        {whichOne && whichOne.length > 1 && (
          <div role="alert" className="chat-which-one" style={{ margin: '0 16px 8px', padding: '8px 12px', border: '1px solid #fcd34d', background: '#fffbeb', borderRadius: 6, fontSize: 13 }}>
            <p style={{ margin: '0 0 6px' }}>{whichOne.length} steps are waiting. {whichOneQuestion(whichOne)}</p>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {whichOne.map(action => (
                <button key={action.id} type="button" className="chat-action-btn" title={action.detail}
                  onClick={() => { setWhichOne(null); handleSend('Yes, go ahead', undefined, action.pageApproval, { approve: action.id }) }}>
                  {action.label}
                </button>
              ))}
              <button type="button" className="chat-action-btn" onClick={() => setWhichOne(null)}>Not now</button>
            </div>
          </div>
        )}
        <CoreSkillsNotice page={coreSkills.page} error={coreSkills.error} selectedSkill={activeSkill?.title} />
        <ChatInput
          initialDraft={initialDraft}
          initialSource={initialSource}
          draftInsertion={draftInsertion}
          onDraftChange={text => {
            draftTextRef.current = text
            const nonEmpty = !!text.trim()
            setHasDraft(nonEmpty)
            if (!nonEmpty) {
              stagedDraftRef.current = false
              stagedSourceRef.current = undefined
              setStagedDraft(false)
              setStagedSource(undefined)
              setPendingSourceNeed(false)
            }
            onDraftChange?.(text, nonEmpty && stagedDraftRef.current, nonEmpty && stagedDraftRef.current ? stagedSourceRef.current : undefined)
          }}
          onSourceNeedChange={setPendingSourceNeed}
          onSourceChange={nextSource => {
            if (stagedSourceRef.current === nextSource) return
            stagedSourceRef.current = nextSource
            setStagedSource(nextSource)
            if (stagedDraftRef.current && draftTextRef.current.trim()) {
              onDraftChange?.(draftTextRef.current, true, nextSource)
            }
          }}
          documentCount={attachedDocCount}
          singleDocument={isSingleDocOnly}
          sourcePlaceholder={
            attachedDocCount === 0 && attachedSourceKinds === 1 && urlAttachments.length > 0
              ? urlAttachments.length === 1 ? 'Ask about this link…' : 'Ask about these links…'
              : attachedDocCount === 0 && attachedSourceKinds === 1 && selectedFolderUuids.length > 0
                ? selectedFolderUuids.length === 1 ? 'Ask about this folder…' : 'Ask about these folders…'
                : undefined
          }
          hasFolders={selectedFolderUuids.length > 0}
          hasKnowledge={activeKBs.length > 0}
          onSend={async (msg) => {
            if (!isStreaming && sendTypedApproval(msg)) return
            if (isStreaming) await queueMessage(msg, selectedDocUuids, selectedModel || undefined, activeKBs.map(kb => kb.uuid), undefined, selectedFolderUuids, undefined, undefined, activeProjectUuid || undefined)
            else if (!handleSend(msg)) throw new Error('Message was not sent. Check the current conversation and attachments, then try again.')
          }}
          onAttachFile={handleAttachFile}
          onAddExistingFiles={() => setShowExistingFiles(true)}
          onAttachLink={handleAttachLink}
          onAddKnowledge={() => setShowAttachKB(true)}
          disabled={false}
          sendDisabled={attachLoading || isLoadingHistory || isSelectingSkill || projectSkillBlocked}
          isStreaming={isStreaming}
          onStop={stop}
          selectedModel={selectedModel}
          onModelChange={handleModelChange}
          onModelsLoaded={modelPreference.setModels}
          exportActions={<ChatExportActions messages={messages} scope="conversation" names={scopeNamesRef.current} artifactSource={{ conversation_uuid: conversationUuid ?? undefined, project_uuid: activeProjectUuid ?? undefined }} disabled={isStreaming || isLoadingHistory} />}
          onNewChat={() => { triggerNewChat(); focusChat() }}
          hasMessages={messages.length > 0}
          hasDocuments={fileAttachments.length > 0 || urlAttachments.length > 0 || selectedDocUuids.length > 0 || selectedFolderUuids.length > 0}
          memoryControl={<>
            <MemoryPanel />
            <AssistantSettingsLink pausedCount={coreSkillsNeedingAttention(coreSkills.page).length} unavailable={!!coreSkills.error} />
          </>}
          activityControl={<ChatActivityPanel conversationUuid={conversationUuid ?? null} refreshKey={`${messages.length}:${pendingApprovals.join(',')}`} busy={isStreaming || isLoadingHistory} onDecide={(m, pageApproval, decision) => handleSend(m, undefined, pageApproval, decision)} />}
          focusSignal={focusChatSignal}
          contextNearLimit={contextMeter?.state ? contextMeter.state !== 'ok' : contextWindow > 0 && contextTokens / contextWindow >= 0.7}
          moreAttention={pendingApprovals.length > 0 || !!coreSkills.error || coreSkillsNeedingAttention(coreSkills.page).length > 0}
          contextMeter={
            messages.length > 0 && errorDetails?.code !== 'context_over_budget_convertible' && (contextMeter || contextTokens > 0) ? (
              <ContextMeter
                tokensUsed={contextMeter?.estimated_tokens ?? contextTokens}
                contextWindow={contextMeter?.context_window ?? contextWindow}
                state={contextMeter?.state}
                percentUntilCompact={contextMeter?.percent_until_compact}
                onClick={() => setShowContextDialog(true)}
              />
            ) : null
          }
        />
        {showHome && !hasDraft && <BrowserDiscovery />}
      </div>

      {/* Messages area */}
      <ChatScrollRegion
        scrollRef={scrollContainerRef}
        isStreaming={isStreaming}
        conversationUuid={conversationUuid}
        role="region"
        aria-label="Conversation"
        tabIndex={0}
        onScroll={handleScroll}
        // Focus can scroll a citation just before it opens another pane,
        // before the browser has delivered its scroll event. Save that final
        // visible position before the action changes the workspace.
        onClickCapture={rememberReadingPosition}
        onKeyDownCapture={rememberReadingPosition}
        className="chat-conversation min-h-0 flex-1 overflow-y-auto hide-scrollbar"
        style={{ padding: "var(--workspace-space-20) var(--workspace-space-20) var(--workspace-space-24)", position: 'relative' }}
      >
        {showSupportingHome && <div className="supporting-assistant-home">
          <h2>Ask about your work</h2>
          <p>Select files or a knowledge base, then ask a question. Your current work stays open.</p>
          <button type="button" onClick={focusChat}>Start a conversation</button>
          <button type="button" onClick={() => setShowAttachKB(true)}>Choose a knowledge base</button>
        </div>}
        {/* First-session guidance in the main Chat workspace. */}
        {showFirstSessionHome && (
          <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
            <FirstSessionHome
              embedded
              orgName={branding.orgName}
              brandIcon={brandIcon}
              disabled={homeActionsDisabled}
              onRunDemo={handleRunDemo}
              onAttachFiles={handleAttachFile}
              onFocusComposer={focusChat}
              onChooseKnowledgeBase={() => setShowAttachKB(true)}
              onSendMessage={(msg) => handleSend(msg)}
            />
          </div>
        )}

        {showReturningHome && (
          <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
            <ReturningHome
              embedded
              orgName={branding.orgName}
              brandIcon={brandIcon}
              disabled={homeActionsDisabled}
              onAttachFiles={handleAttachFile}
              onFocusComposer={focusChat}
              onSendMessage={(msg) => handleSend(msg)}
              onOpenActivity={openActivityById}
              status={onboardingStatus}
              suggestionPills={onboardingPills}
              workQueue={<HomeWorkQueue />}
              workspaceLabel={workspaceLabel}
              onOpenProjects={() => setWorkspaceMode('projects')}
              hasDraft={hasDraft}
              onPrepareTask={(prompt, source) => {
                if (prompt.trim()) {
                  stagedDraftRef.current = true
                  stagedSourceRef.current = source
                  setStagedDraft(true)
                  setStagedSource(source)
                  setPendingSourceNeed(computeNeedsSource(source, attachedDocCount, selectedFolderUuids.length, activeKBs.length))
                }
                setDraftInsertion(previous => ({ id: (previous?.id ?? 0) + 1, text: prompt, replace: true, source }))
                focusChat()
              }}
            />
          </div>
        )}

        {/* Empty state: clean staged-draft confirmation when a prompt is already
            in the composer; otherwise contextual banner + scoped actions. */}
        {showContextualEmptyState && (
          <div
            style={
              centerStagedEmptyState
                ? { maxWidth: 640, width: '100%', margin: '0 auto', minHeight: '100%', display: 'flex', flexDirection: 'column', justifyContent: 'center' }
                : { maxWidth: 640, margin: '0 auto' }
            }
          >
            <div
              className="relative overflow-hidden"
              role={emptyStateBanner.alert ? 'alert' : undefined}
              style={{
                padding: "var(--workspace-space-20) var(--workspace-space-20)",
                borderRadius: 'var(--ui-radius, 12px)',
                background: emptyStateBanner.attention ? '#fffbeb' : '#f6f8fa',
                color: '#30363d',
                border: emptyStateBanner.attention ? '1px solid #fcd34d' : '1px solid var(--workspace-border)',
                transition: 'filter 0.3s ease',
              }}
            >
              <div className="relative z-[1] flex items-center gap-4">
                <div className="shrink-0">
                  {bannerProcessingDoc || attachLoading || isSelectingSkill ? (
                    <Loader2 className="h-7 w-7 opacity-90 animate-spin" aria-hidden="true" />
                  ) : emptyStateBanner.attention ? (
                    <AlertTriangle className="h-7 w-7 text-amber-700" aria-hidden="true" />
                  ) : activeProjectUuid ? (
                    <FolderKanban className="h-7 w-7 opacity-90" />
                  ) : activeKBUuid ? (
                    <BookOpen className="h-7 w-7 opacity-90" />
                  ) : brandIcon ? (
                    <img src={brandIcon} alt={branding.orgName} style={{ width: 22, height: 35, objectFit: 'contain' }} className="opacity-90" />
                  ) : (
                    <Sparkles className="h-7 w-7 opacity-90" />
                  )}
                </div>
                <div className="min-w-0 flex-1">
                  <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, lineHeight: 1.3 }}>
                    {emptyStateBanner.title}
                  </div>
                  <div style={{ fontSize: 'var(--workspace-font-control)', opacity: 0.8, marginTop: 'var(--workspace-space-2)', fontWeight: 400 }}>
                    {emptyStateBanner.message}
                  </div>
                </div>
                {stagedDraft && !bannerProcessingDoc && !attachLoading && !isSelectingSkill && (
                  <button
                    type="button"
                    className="home-text-action shrink-0"
                    onClick={() => {
                      stagedDraftRef.current = false
                      stagedSourceRef.current = undefined
                      draftTextRef.current = ''
                      setHasDraft(false)
                      setStagedDraft(false)
                      setStagedSource(undefined)
                      setPendingSourceNeed(false)
                      setDraftInsertion(previous => ({ id: (previous?.id ?? 0) + 1, text: '', replace: true }))
                      focusChat()
                    }}
                  >
                    {workspaceMode === 'chat' && !activeProjectUuid && !hasDocContext && !activeKBUuid ? 'Back to Home' : 'Clear draft'}
                  </button>
                )}
              </div>
              {bannerProcessingDoc && (
                <div className="relative z-[1]" style={{ marginTop: 'var(--workspace-space-16)', height: 4, borderRadius: 2, backgroundColor: '#dfe3e6', overflow: 'hidden' }}>
                  <div
                    className="animate-pulse"
                    style={{
                      height: '100%', borderRadius: 2, backgroundColor: '#806600',
                      width: `${Math.round(stageCopy(bannerProcessingDoc.status).progress * 100)}%`,
                      transition: 'width 0.5s ease',
                    }}
                  />
                </div>
              )}
            </div>

            {/* Project deadlines & materials inbox: only when a project is open and
                no staged draft is replacing the workspace empty state (keeps inbox
                visible while typing freehand questions about listed obligations). */}
            {activeProjectUuid && !stagedDraft && <RAInbox projectUuid={activeProjectUuid} />}

            {/* Suppress competing quick-send pills while a staged Idea-card draft is
                waiting in the composer, or when sending/attached files are blocked. */}
            {!stagedDraft && !allAttachedDocsFailed && !projectSkillBlocked && (
            <div style={{ marginTop: 'var(--workspace-space-16)', display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-8)' }}>
              {/* Inside a project, surface project-specific actions (run pinned
                  tools, summarize, gaps) instead of generic onboarding/demo. */}
              {activeProjectUuid && (
                <ProjectSuggestedActions
                  projectUuid={activeProjectUuid}
                  role={activeProjectRole}
                  disabled={quickActionsDisabled}
                  onSend={(msg) => handleSend(msg)}
                />
              )}
              {/* Demonstrate on attached sources; use the sample only without a scope. */}
              {!activeProjectUuid && !(onboardingStatus?.has_run_workflow || onboardingStatus?.is_certified || (onboardingStatus?.has_extraction_sets && onboardingStatus?.has_workflows) || (onboardingStatus?.maturity_stage && ['practitioner', 'builder', 'architect'].includes(onboardingStatus.maturity_stage))) && (
              <button
                disabled={demoActionDisabled}
                onClick={handleRunDemo}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-8) var(--workspace-space-16)",
                  fontSize: 'var(--workspace-font-control)',
                  fontWeight: 500,
                  fontFamily: 'inherit',
                  border: "1px solid color-mix(in srgb, var(--highlight-color, #eab308) 40%, var(--workspace-border))",
                  borderRadius: 20,
                  backgroundColor: 'color-mix(in srgb, var(--highlight-color, #eab308) 6%, white)',
                  color: '#374151',
                  cursor: demoActionDisabled ? 'default' : 'pointer',
                  transition: 'all 0.15s',
                  opacity: demoActionDisabled ? 0.5 : 1,
                }}
                onMouseEnter={e => {
                  if (demoActionDisabled) return
                  e.currentTarget.style.borderColor = 'var(--highlight-color, #eab308)'
                  e.currentTarget.style.backgroundColor = 'color-mix(in srgb, var(--highlight-color, #eab308) 12%, white)'
                }}
                onMouseLeave={e => {
                  e.currentTarget.style.borderColor = 'color-mix(in srgb, var(--highlight-color, #eab308) 40%, #e5e7eb)'
                  e.currentTarget.style.backgroundColor = 'color-mix(in srgb, var(--highlight-color, #eab308) 6%, white)'
                }}
              >
                <Zap size={13} style={{ color: 'var(--highlight-color, #eab308)' }} />
                Show me what you can do
              </button>
              )}
              {/* Contextual suggestion pills (suppressed inside a project — the
                  project actions above take their place) */}
              {!activeProjectUuid && (activeKBUuid ? [
                'Summarize the key points across all sources',
                'What are the most important facts and figures?',
                'List every topic covered',
              ] : hasDocContext ? [
                // An award's prior approvals are what people ask for first and
                // didn't know they could (support ticket).
                ...(selectedDocUuids.some(uuid => looksLikeAward(selectedDocNames[uuid])) ? [LIST_PRIOR_APPROVALS] : []),
                'Summarize this in 5 bullet points',
                ...(topExtractionName
                  ? [`Run extraction “${topExtractionName}” on ${docTarget}`]
                  : ['Extract all names, dates, and numbers']),
                ...(topWorkflowName
                  ? [`Run workflow “${topWorkflowName}” on ${docTarget}`]
                  : ['List every action item and deadline']),
              ] : onboardingPills).map(suggestion => (
                <button
                  key={suggestion}
                  disabled={quickActionsDisabled}
                  onClick={() => {
                    // Server-generated action pills don't need onboarding context injection —
                    // the workspace inventory in the system prompt provides the context.
                    const hasServerPills = (onboardingStatus?.suggestion_pills?.length ?? 0) > 0
                    const needsOnboardingContext = !activeKBUuid && !hasDocContext && !hasServerPills
                    handleSend(suggestion, needsOnboardingContext)
                  }}
                  style={{
                    padding: "var(--workspace-space-8) var(--workspace-space-16)",
                    fontSize: 'var(--workspace-font-control)',
                    fontWeight: 500,
                    fontFamily: 'inherit',
                    border: "1px solid var(--workspace-border)",
                    borderRadius: 20,
                    backgroundColor: '#fff',
                    color: '#374151',
                    cursor: quickActionsDisabled ? 'default' : 'pointer',
                    transition: 'all 0.15s',
                    opacity: quickActionsDisabled ? 0.5 : 1,
                  }}
                  onMouseEnter={e => {
                    if (quickActionsDisabled) return
                    e.currentTarget.style.borderColor = 'var(--highlight-color, #eab308)'
                    e.currentTarget.style.backgroundColor = 'color-mix(in srgb, var(--highlight-color, #eab308) 8%, white)'
                  }}
                  onMouseLeave={e => {
                    e.currentTarget.style.borderColor = '#e5e7eb'
                    e.currentTarget.style.backgroundColor = '#fff'
                  }}
                >
                  {suggestion}
                </button>
              ))}
            </div>
            )}
          </div>
        )}

        {/* Chat messages — centered column for readability */}
        <div style={{ maxWidth: 640, margin: '0 auto' }}>
          {messages.map((msg, i) => {
            const isExcluded = contextMode !== 'full' && contextCutoffIndex > 0 && i < contextCutoffIndex
            const showBoundary = contextMode !== 'full' && contextCutoffIndex > 0 && i === contextCutoffIndex
            return (
              <div key={i}>
                {showBoundary && (
                  <div style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 'var(--workspace-space-12)',
                    margin: "var(--workspace-space-12) 0",
                    fontSize: 'var(--workspace-font-meta)',
                    color: '#6b7280',
                    userSelect: 'none',
                  }}>
                    <div style={{ flex: 1, height: 1, background: '#e5e7eb' }} />
                    <span>{contextMode === 'compacted' ? 'Context compacted above' : 'Context starts here'}</span>
                    <div style={{ flex: 1, height: 1, background: '#e5e7eb' }} />
                  </div>
                )}
                <div
                  ref={msg.role === 'assistant' && i === messages.length - 1 ? latestAssistantRef : undefined}
                  style={isExcluded ? { opacity: 0.5 } : undefined}
                >
                  <ApprovalQueueContext.Provider value={approvalQueue}>
                  <ChatMessage
                artifactSource={{ conversation_uuid: conversationUuid ?? undefined, project_uuid: activeProjectUuid ?? undefined }}
                    message={msg}
                    exportNames={scopeNamesRef.current}
                    approvalHistory={approvalHistoryFor(msg, messages.slice(i + 1), isStreaming, pendingApprovals)}
                    // The latest answer, and any earlier one with an approval
                    // card the server still has waiting: one click decides
                    // one card, so the others must stay clickable.
                    onSendMessage={msg.role === 'assistant' && !isStreaming && (i === messages.length - 1 || hasWaitingCard(msg, pendingApprovals))
                      ? (m, pageApproval, cardDecision) => handleSend(m, undefined, pageApproval, cardDecision) : undefined}
                  />
                  </ApprovalQueueContext.Provider>
                </div>
              </div>
            )
          })}

        {/* Live file-processing cell: in-stream visibility for dropped/attached
            files during a conversation (the empty-state banner covers the
            no-messages case). Flips to a "Ready" beat before fading out. */}
        {(messages.length > 0 || isStreaming) && (
          <FileProcessingCell docs={processingCellDocs} />
        )}

        {/* Keep the same live message when thinking becomes text/tools, so
            expanded reasoning and its height survive the transition. */}
        {isStreaming && (thinkingContent || streamingContent || segments.length > 0) && (
          <div ref={streamingMessageRef}>
            <ChatMessage
                  artifactSource={{ conversation_uuid: conversationUuid ?? undefined, project_uuid: activeProjectUuid ?? undefined }}
              message={{ role: 'assistant', content: streamingContent }}
              exportNames={scopeNamesRef.current}
              activity={activity}
              compactionStatus={compactionStatus}
              streamingThinking={thinkingContent || undefined}
              thinkingDuration={thinkingDuration}
              activeToolCalls={activeToolCalls}
              toolResults={toolResults}
              streamSegments={segments}
              isStreaming
            />
          </div>
        )}

        {isStreaming && !activeToolCalls?.length && (!thinkingContent || activity?.phase === 'writing' || activity?.phase === 'checking' || isPagePreparation(activity)) && <ChatActivityIndicator activity={activity} names={scopeNamesRef.current} compactionStatus={compactionStatus} />}

        {/* Held message: queued while attached docs finish processing. Renders
            as the user's bubble with a waiting note; auto-sends when ready. */}
        {heldMessage && !isStreaming && (() => {
          const names = selectedDocUuids
            .filter(u => processingByUuid[u])
            .map(u => selectedDocNames[u] || 'document')
          const joined = names.slice(0, 2).join(', ') + (names.length > 2 ? `, +${names.length - 2}` : '')
          return (
            <div style={{
              padding: 15, marginBottom: 'var(--workspace-space-12)', color: 'white', backgroundColor: '#191919',
              borderLeft: '7px solid var(--highlight-color, #f1b300)', borderRadius: 'var(--ui-radius, 12px)',
              opacity: 0.85,
            }}>
              <div className="whitespace-pre-wrap break-words text-sm leading-relaxed">{heldMessage.message}</div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', marginTop: 'var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', color: '#d1d5db' }}>
                <Loader2 size={13} className="animate-spin" style={{ color: 'var(--highlight-color, #f1b300)' }} />
                <span style={{ flex: 1 }}>Waiting for {joined || 'your file'} to finish processing…</span>
                <button
                  onClick={() => setHeldMessage(null)}
                  className="rounded px-2 py-0.5 text-xs text-gray-300 hover:text-white"
                  style={{ border: '1px solid #4b5563', background: 'transparent' }}
                >
                  Cancel
                </button>
              </div>
            </div>
          )
        })()}

        {error && (
          <div role="alert" className="mt-2 rounded-md bg-red-50 px-3 py-2 text-sm text-red-700 border border-red-200">
            <div className="flex items-start gap-2">
              <div className="flex-1">
                {missingFilesNotice ?? error}
                {errorDetails?.code === 'context_over_budget_convertible' && contextNotices
                  .filter(n => n.action === 'model_routed' || n.action === 'model_not_routed')
                  .map((n, i) => <div key={i} className="mt-1 text-xs text-red-600/80">{n.detail}</div>)}
              </div>
              <button
                onClick={clearError}
                aria-label="Dismiss error"
                className="flex shrink-0 items-center justify-center rounded p-0.5 text-red-400 hover:text-red-600"
              >
                <X size={14} />
              </button>
            </div>
            {errorDetails?.suggestedAction === 'convert_to_kb' && (errorDetails.oversizeDocuments?.length ?? 0) > 0 ? (
              <div className="mt-2 flex items-center gap-2">
                <button
                  onClick={handleConvertToKB}
                  disabled={convertingToKB}
                  className="inline-flex items-center gap-1.5 rounded-md bg-red-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-red-700 disabled:opacity-60 disabled:cursor-not-allowed"
                >
                  {convertingToKB ? (
                    <>
                      <Loader2 size={12} className="animate-spin" />
                      Converting…
                    </>
                  ) : (
                    <>
                      <BookOpen size={12} />
                      Convert to Knowledge Base
                    </>
                  )}
                </button>
                <span className="text-xs text-red-600/80">
                  Builds a searchable index so chat can read the document a chunk at a time.
                </span>
              </div>
            ) : errorDetails?.code === 'document_missing' ? (
              // Retry would send the same missing file again; this sends the
              // message without it. Offered even when the file has no chip
              // here (a queued or handed-over message carried it).
              (errorDetails.missingDocuments?.length ?? 0) > 0 && (
                <div className="mt-2">
                  <button
                    onClick={() => retryWithoutDocuments(errorDetails.missingDocuments ?? [])}
                    className="inline-flex items-center gap-1.5 rounded-md bg-red-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-red-700"
                  >
                    {(errorDetails.missingDocuments?.length ?? 0) > 1 ? 'Send without them' : 'Send without it'}
                  </button>
                </div>
              )
            ) : errorDetails?.code === 'trial_budget_exhausted' ? (
              <div className="mt-2 flex items-center gap-2">
                <button
                  onClick={() => setTopUpOpen(true)}
                  className="inline-flex items-center gap-1.5 rounded-md bg-red-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-red-700"
                >
                  Top up and retry
                </button>
                <span className="text-xs text-red-600/80">
                  Your last message wasn't carried out. Top up here and it's sent again, including an approval or button you just clicked.
                </span>
              </div>
            ) : errorDetails?.code === 'trial_email_unverified' ? (
              <UnverifiedEmailAction onRetry={retry} />
            ) : errorDetails?.suggestedAction === 'continue' ? (
              <div className="mt-2 flex items-center gap-2">
                <button
                  onClick={continueRun}
                  className="inline-flex items-center gap-1.5 rounded-md bg-red-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-red-700"
                >
                  Continue
                </button>
                <span className="text-xs text-red-600/80">
                  Picks up where the response left off — completed work is kept.
                </span>
              </div>
            ) : (
              <div className="mt-2">
                <button
                  onClick={() => { chatQaTrace('panel-retry-click'); retry() }}
                  className="inline-flex items-center gap-1.5 rounded-md bg-red-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-red-700"
                >
                  Retry
                </button>
              </div>
            )}
            <CertificationChatRecovery messages={messages} toolCalls={activeToolCalls} toolResults={toolResults} />
            <TrialTopUpDialog open={topUpOpen} onClose={() => setTopUpOpen(false)} onToppedUp={retry} />
          </div>
        )}

        {showContextNudge && (
          <div className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800 border border-amber-200">
            <div className="flex items-start gap-2">
              <div className="flex-1">
                This conversation is getting long and is close to the model's memory limit.
                You can trim or summarize older messages so replies stay sharp.
              </div>
              <button
                onClick={() => setShowContextNudge(false)}
                aria-label="Dismiss"
                className="flex shrink-0 items-center justify-center rounded p-0.5 text-amber-500 hover:text-amber-700"
              >
                <X size={14} />
              </button>
            </div>
            <div className="mt-2">
              <button
                onClick={() => { setShowContextNudge(false); setShowContextDialog(true) }}
                className="inline-flex items-center gap-1.5 rounded-md bg-amber-500 px-2.5 py-1 text-xs font-medium text-gray-950 hover:bg-amber-400"
              >
                Manage memory
              </button>
            </div>
          </div>
        )}

        {/* Pending requests wait for their own turns. */}
        {queuedMessages.length > 0 && (
          <div className="mt-2 space-y-1">
            {!isStreaming && <div className="text-xs text-gray-600">{awaitingPageApproval
              ? <p role="status">Queued messages are waiting for your Page decision. Save or cancel the preview above before continuing. If saving failed, retry the save first.</p>
              : <><p>These messages have not been sent yet.</p><button type="button" className="underline" onClick={resumeQueuedMessages}>Send queued messages</button></>}</div>}
            {queuedMessages.map((m, i) => (
              <div key={`${i}-${m.slice(0, 24)}`} className="flex justify-end">
                <div className="max-w-[80%] rounded-lg border border-dashed border-gray-300 bg-gray-50 px-3 py-1.5 text-sm text-gray-600">
                  {m}
                  <span className="ml-2 text-xs font-medium uppercase tracking-wide text-gray-600">
                    {isStreaming ? 'Queued' : awaitingPageApproval ? 'Waiting for Page decision' : 'Waiting for next turn'}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Live task checklist for multi-step agent work (Phase 8). */}
        {planTasks && planTasks.length > 0 && (() => {
          const lastMsg = messages[messages.length - 1]
          const lastAssistant = [...messages].reverse().find(m => m.role === 'assistant')
          const endedWithError = Boolean(
            error
            || (!isStreaming && lastMsg && lastMsg.role !== 'assistant')
            || isInterruptedAssistantMessage(lastAssistant),
          )
          return (
            <PlanChecklist
              tasks={planTasks}
              isStreaming={isStreaming}
              waitingApprovals={planWaiting}
              endedWithError={endedWithError}
            />
          )
        })()}

        {/* Auto-compaction can take a while — show progress instead of dead
            air; the context_notice that follows reports the outcome. */}
        {compactionStatus === 'started' && (
          <div className="mt-2 rounded-md bg-blue-50 px-3 py-2 text-xs text-blue-800 border border-blue-200">
            Summarizing earlier conversation to free up memory…
          </div>
        )}

        {/* Notices are keyed by `action` so a trust warning never wears the
            "Context was compacted" label. Unknown actions fall into a neutral
            bucket rather than borrowing the compaction heading. */}
        {(() => {
          const notReady = contextNotices.filter(n => n.action === 'documents_not_ready')
          // A failed file whose chip already says so needs no second alert;
          // one reached through a folder has no chip, so the notice is its
          // only report. The notice names a count, not uuids: show it when it
          // reports more failures than the chips do.
          const chipFailures = selectedDocUuids.filter(u => (
            documentErrors[u] || documentStates[u] === 'failed' || documentStates[u] === 'stopped'
          )).length
          const failed = contextNotices.filter(n => {
            if (n.action !== 'documents_extraction_failed') return false
            const reported = Number(/^\s*(\d+)\s/.exec(n.detail)?.[1] ?? NaN)
            return !Number.isFinite(reported) || reported > chipFailures
          })
          const lowQuality = contextNotices.filter(n => n.action === 'documents_low_quality')
          const kbFailed = contextNotices.filter(n => n.action === 'kb_retrieval_failed')
          const builtin = contextNotices.filter(n => n.action === 'builtin_kbs_consulted')
          const routing = errorDetails?.code === 'context_over_budget_convertible'
            ? []
            : contextNotices.filter(
              n => n.action === 'model_routed' || n.action === 'model_not_routed',
            )
          const partlySent = contextNotices.filter(
            n => n.action === 'documents_trimmed' || n.action === 'attachments_trimmed',
          )
          const COMPACTION_ACTIONS = new Set([
            'auto_compacted', 'autocompact_unavailable', 'history_trimmed',
          ])
          const HANDLED = new Set([
            'documents_not_ready', 'documents_extraction_failed',
            'documents_low_quality', 'kb_retrieval_failed',
            'model_routed', 'model_not_routed',
            'documents_trimmed', 'attachments_trimmed', 'builtin_kbs_consulted', 'over_budget',
          ])
          const compacted = contextNotices.filter(n => (
            COMPACTION_ACTIONS.has(n.action) && (n.action === 'auto_compacted' || n.tokens_dropped > 0)
          ))
          const overBudget = errorDetails?.code === 'context_over_budget_convertible'
            ? []
            : contextNotices.filter(n => n.action === 'over_budget')
          const other = contextNotices.filter(n => (
            (!HANDLED.has(n.action) && !COMPACTION_ACTIONS.has(n.action))
            || (COMPACTION_ACTIONS.has(n.action) && n.action !== 'auto_compacted' && n.tokens_dropped <= 0)
          ))
          return (
            <>
              {notReady.length > 0 && (
                <div className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800 border border-amber-200">
                  <div className="font-medium mb-1">Still processing</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {notReady.map((n, i) => <li key={i}>{n.detail}</li>)}
                  </ul>
                  <div className="mt-2">
                    <button
                      onClick={retry}
                      className="inline-flex items-center gap-1.5 rounded-md bg-amber-500 px-2.5 py-1 text-xs font-medium text-gray-950 hover:bg-amber-400"
                    >
                      Resend now
                    </button>
                  </div>
                </div>
              )}
              {failed.length > 0 && (
                <div className="mt-2 rounded-md bg-red-50 px-3 py-2 text-xs text-red-700 border border-red-200">
                  <div className="font-medium mb-1">Couldn't read these files</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {failed.map((n, i) => <li key={i}>{n.detail}</li>)}
                  </ul>
                  <div className="mt-2 text-red-600/80">
                    This usually means the file is scanned/image-only, password-protected,
                    or in an unsupported format. Try re-saving it as a text-based PDF or
                    DOCX and re-uploading from the Files tab — or paste the relevant text
                    here directly.
                  </div>
                </div>
              )}
              {lowQuality.length > 0 && (
                <div role="alert" className="mt-2 rounded-md bg-red-50 px-3 py-2 text-xs text-red-700 border border-red-200">
                  <div className="font-medium mb-1">Answers about these documents may be unreliable</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {lowQuality.map((n, i) => <li key={i}>{n.detail}</li>)}
                  </ul>
                </div>
              )}
              {kbFailed.length > 0 && (
                <div role="alert" className="mt-2 rounded-md bg-red-50 px-3 py-2 text-xs text-red-700 border border-red-200">
                  <div className="font-medium mb-1">This answer is not grounded in your documents</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {kbFailed.map((n, i) => <li key={i}>{n.detail}</li>)}
                  </ul>
                </div>
              )}
              {builtin.length > 0 && (
                <div role="status" className="mt-2 rounded-md bg-blue-50 px-3 py-2 text-xs text-blue-800 border border-blue-200">
                  <div className="font-medium mb-1">Searched a built-in knowledge base</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {builtin.map((n, i) => <li key={i}>{n.detail}</li>)}
                  </ul>
                </div>
              )}
              {routing.length > 0 && (
                <div className="mt-2 rounded-md bg-blue-50 px-3 py-2 text-xs text-blue-800 border border-blue-200">
                  <div className="font-medium mb-1">Model note</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {routing.map((n, i) => <li key={i}>{n.detail}</li>)}
                  </ul>
                </div>
              )}
              {partlySent.length > 0 && (
                <div className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800 border border-amber-200">
                  <div className="font-medium mb-1">Only part of a large file was sent</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {partlySent.map((n, i) => <li key={i}>{n.detail}</li>)}
                  </ul>
                </div>
              )}
              {overBudget.length > 0 && (
                <div className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800 border border-amber-200">
                  <div className="font-medium mb-1">Request exceeds this model's context</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {overBudget.map((n, i) => <li key={i}>{n.detail}</li>)}
                  </ul>
                </div>
              )}
              {compacted.length > 0 && (
                <div className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800 border border-amber-200">
                  <div className="font-medium mb-1">Context was compacted to fit the model:</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {compacted.map((n, i) => <li key={i}>{n.detail}</li>)}
                  </ul>
                </div>
              )}
              {other.length > 0 && (
                <div className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800 border border-amber-200">
                  <div className="font-medium mb-1">Notices</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {other.map((n, i) => <li key={i}>{n.detail}</li>)}
                  </ul>
                </div>
              )}
            </>
          )
        })()}
        </div>{/* end centering wrapper */}

      </ChatScrollRegion>

      {/* Project active badge — entering a project clears the KB, so normally
          only one of these shows; render project-first for deterministic order. */}
      {activeProjectUuid && (
        <ProjectChatBadge
          projectUuid={activeProjectUuid}
          fallbackTitle={activeProjectTitle}
          onExit={exitProject}
        />
      )}


      {showAttachKB && (
        <AttachKBModal
          attachedUuids={activeKBs.map(kb => kb.uuid)}
          maxAttached={MAX_ATTACHED_KBS}
          onAttach={(kbs) => {
            // Capacity is decided here, against the attachment as rendered —
            // the modal already blocks over-selection, so this only fires if
            // something was attached from elsewhere while it was open.
            const room = MAX_ATTACHED_KBS - activeKBs.length
            if (kbs.length > room) {
              toast(`Chat can search at most ${MAX_ATTACHED_KBS} knowledge bases`, 'error')
            }
            attachKBs(kbs)
          }}
          onClose={() => setShowAttachKB(false)}
        />
      )}


      {/* Context limit dialog */}
      <ContextLimitDialog
        open={showContextDialog}
        onClose={() => setShowContextDialog(false)}
        onTruncate={handleTruncate}
        onCompact={handleCompact}
        onClear={handleClearContext}
        suggestedModel={suggestedModel}
        onUseModel={handleUseSuggestedModel}
        percent={
          contextMeter
            ? Math.round((contextMeter.estimated_tokens / contextMeter.effective_window) * 100)
            : contextWindow > 0
              ? Math.round((contextTokens / contextWindow) * 100)
              : 0
        }
      />
    </div>
  )
}
