import { hasPendingPageApproval, pageDecision } from '../lib/pageApprovals'
import { isPagePreparation } from '../lib/chatProgress'
import { getProjectDefaultSkill } from '../api/projects'
import { useState, useCallback, useEffect, useRef } from 'react'
import { streamChat, getHistory, acceptSkill, previewSkill, selectConversationSkill, stopChatTurn, postBrowserResult, type ChatHistory, type SkillPreview } from '../api/chat'
import { BROWSER_TOOL_NAMES, detectBrowserExtension, isBrowserExtensionReady, runBrowserTool } from '../lib/browserExtension'
import { ApiError } from '../api/client'
import { MissingDocumentsError } from '../api/chatErrors'
import type { CardDecision, ChatActivity, SkillSnapshot } from '../types/chat'
import { expandSnippetRefs, markUsed } from '../utils/snippetRefs'
import { completedSkillSelection } from '../lib/skillSelection'
import { chatQaTrace } from '../lib/chatQaTrace'
import type { AnswerCheck, ChatMessage, Citation, ClaimChecks, ContextBudgetPlan, ContextMeterInfo, OversizeDocument, PlanTask, StreamChunk, StreamSegment, SuggestedModel, ToolCallInfo, ToolResultInfo } from '../types/chat'

export interface ContextNotice {
  action: string
  detail: string
  tokens_dropped: number
}

export interface ChatError {
  message: string
  code?: string
  suggestedAction?: 'convert_to_kb' | 'continue'
  oversizeDocuments?: OversizeDocument[]
  /** code "document_missing": the attached files the server could not find. */
  missingDocuments?: string[]
  missingReason?: 'deleted' | 'unavailable'
}

/** Longest Stop waits for the server to record it before aborting anyway. */
const STOP_NOTICE_WAIT_MS = 1500

const THINK_BLOCK_RE = /<think(?:ing)?>[\s\S]*?<\/think(?:ing)?>\n?/g
const THINK_TRAILING_RE = /<think(?:ing)?>[\s\S]*$/

/** Stable identity for a citation so repeated `sources` chunks don't duplicate chips. */
function citationKey(c: Citation): string {
  return (
    c.chunk_id ||
    `${c.document_uuid ?? c.document_id ?? ''}|${c.page ?? ''}|${c.sheet ?? ''}|${(c.content_preview ?? '').slice(0, 40)}`
  )
}

/** Map raw fetch/stream failures to a message a first-time user can act on. */
function toFriendlyError(e: unknown): string {
  if (e instanceof Error) {
    const m = e.message || ''
    if (/failed to fetch|load failed|networkerror|network error|err_|connection|stalled/i.test(m)) {
      return m && /stalled/i.test(m)
        ? m
        : 'Connection lost before the response finished. Check your network and try again.'
    }
    return m || 'Chat failed'
  }
  return 'Chat failed'
}

/** The Skill as chat pins it, without the review flag. */
function snapshotOf({ uuid, title, version, instructions, when_to_use }: SkillPreview): SkillSnapshot {
  return when_to_use === undefined ? { uuid, title, version, instructions } : { uuid, title, version, instructions, when_to_use }
}

type SendArgs = [
  message: string,
  documentUuids?: string[],
  model?: string,
  knowledgeBaseUuids?: string[],
  includeOnboardingContext?: boolean,
  folderUuids?: string[],
  isFirstSession?: boolean,
  runDemo?: boolean,
  projectUuid?: string,
  skillUuid?: string,
  pageApproval?: string,
  cardDecision?: CardDecision,
]

interface ChatEvents {
  /** Called only from the incoming stream, never while loading/replaying history. */
  onLiveToolResult?: (result: ToolResultInfo) => void
}

export function useChat({ onLiveToolResult }: ChatEvents = {}) {
  const liveResultHandler = useRef(onLiveToolResult)
  liveResultHandler.current = onLiveToolResult
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [streamingContent, setStreamingContent] = useState('')
  const [thinkingContent, setThinkingContent] = useState('')
  const [thinkingDuration, setThinkingDuration] = useState<number | null>(null)
  const [isStreaming, setIsStreaming] = useState(false)
  const [activity, setActivityProgress] = useState<ChatActivity | null>(null)
  const [conversationUuid, setConversationUuid] = useState<string | null>(null)
  const [activityId, setActivityId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [activeToolCalls, setActiveToolCalls] = useState<ToolCallInfo[]>([])
  const [toolResults, setToolResults] = useState<ToolResultInfo[]>([])
  const [segments, setSegments] = useState<StreamSegment[]>([])
  const [errorDetails, setErrorDetails] = useState<ChatError | null>(null)
  const [contextTokens, setContextTokens] = useState(0)
  const [contextMode, setContextMode] = useState<'full' | 'truncated' | 'compacted'>('full')
  const [contextCutoffIndex, setContextCutoffIndex] = useState(0)
  const [contextPlan, setContextPlan] = useState<ContextBudgetPlan | null>(null)
  // Null unless the server found a larger model that fits and passes its
  // privacy rule. The context dialog offers it only when it is set.
  const [suggestedModel, setSuggestedModel] = useState<SuggestedModel | null>(null)
  const [contextNotices, setContextNotices] = useState<ContextNotice[]>([])
  // Latest backend-computed meter. Deliberately NOT cleared on send — the new
  // turn's meter arrives within the first stream chunks and replacing beats a
  // flash of "no meter" every turn.
  const [contextMeter, setContextMeter] = useState<ContextMeterInfo | null>(null)
  // Auto-compaction lifecycle for the in-flight turn ('started' while the
  // backend summarizes older messages — can take a while, so the UI shows a
  // status line instead of dead air).
  const [compactionStatus, setCompactionStatus] = useState<'started' | 'done' | 'failed' | null>(null)
  // Live checklist from update_plan (Phase 8). Survives across turns of the
  // same conversation (a follow-up "continue" resumes it); cleared on reset
  // and seeded from history on load.
  const [planTasks, setPlanTasks] = useState<PlanTask[] | null>(null)
  // Approval cards the plan's reply left waiting (end-of-reply plan_update).
  const [planWaiting, setPlanWaiting] = useState(0)
  // Busy-chat submissions become separate turns after the current stream
  // completes. Never inject a new request into an older model response.
  const [queuedMessages, setQueuedMessages] = useState<string[]>([])
  const queuedRequestsRef = useRef<SendArgs[]>([])
  const [queuePaused, setQueuePaused] = useState(false)
  const awaitingPageApproval = hasPendingPageApproval(messages)
  const [isLoadingHistory, setIsLoadingHistory] = useState(false)
  const historyLoadVersion = useRef(0)
  const [activeSkill, setActiveSkill] = useState<SkillSnapshot | null>(null)
  const [isSelectingSkill, setIsSelectingSkill] = useState(false)
  const skillSelectionVersion = useRef(0)
  const manualSkillSelection = useRef(false)
  const projectDefaultScope = useRef<string | null | undefined>(undefined)
  const [projectSkillBlocked, setProjectSkillBlocked] = useState(false)

  // A Skill someone else wrote is read and accepted before chat uses it, and
  // again after an edit (suggestion ticket). The dialog resolves one decision.
  const [skillReview, setSkillReview] = useState<{ skill: SkillPreview; accepting: boolean; error: string | null } | null>(null)
  const reviewRef = useRef<SkillPreview | null>(null)
  // Resolves with the version the user accepted (newer than the one first shown
  // when it was edited during review), or null when they cancelled.
  const reviewDecision = useRef<((accepted: SkillSnapshot | null) => void) | null>(null)
  const askToAccept = useCallback((skill: SkillPreview) => new Promise<SkillSnapshot | null>(resolve => {
    reviewDecision.current?.(null)
    reviewDecision.current = resolve
    reviewRef.current = skill
    setSkillReview({ skill, accepting: false, error: null })
  }), [])
  const finishReview = useCallback((accepted: boolean) => {
    const decide = reviewDecision.current
    const shown = reviewRef.current
    reviewDecision.current = null
    reviewRef.current = null
    setSkillReview(null)
    decide?.(accepted && shown ? snapshotOf(shown) : null)
  }, [])
  const cancelSkillReview = useCallback(() => finishReview(false), [finishReview])
  const acceptReviewedSkill = useCallback(async () => {
    const skill = reviewRef.current
    if (!skill) return
    setSkillReview({ skill, accepting: true, error: null })
    try {
      await acceptSkill(skill.uuid, skill.version)
      // Closed (reset, another chat) while accepting: don't decide a newer review.
      if (reviewRef.current === skill) finishReview(true)
    } catch (e) {
      if (reviewRef.current !== skill) return
      if (e instanceof ApiError && e.status === 409) {
        // Edited while the dialog was open: show the new text to review.
        try {
          const latest = await previewSkill(skill.uuid)
          if (reviewRef.current !== skill) return
          reviewRef.current = latest
          setSkillReview({ skill: latest, accepting: false, error: 'This Skill changed while you were reviewing it. Review the updated instructions.' })
          return
        } catch { /* fall through to the original error */ }
      }
      setSkillReview({ skill, accepting: false, error: toFriendlyError(e) })
    }
  }, [finishReview])
  /** The Skill once it may be used (the user's own, already accepted, or
   * accepted now), or null when the user cancelled its review. */
  const ensureReviewed = useCallback(async (uuid: string): Promise<SkillSnapshot | null> => {
    const preview = await previewSkill(uuid)
    return preview.needs_review ? askToAccept(snapshotOf(preview)) : snapshotOf(preview)
  }, [askToAccept])

  const initializeProjectSkill = useCallback(async (projectUuid: string | null, retry = false) => {
    if (conversationUuid || messages.length || isLoadingHistory || manualSkillSelection.current) return
    if (!retry && projectDefaultScope.current === projectUuid) return
    projectDefaultScope.current = projectUuid
    const version = ++skillSelectionVersion.current
    setActiveSkill(null); setProjectSkillBlocked(false)
    setIsSelectingSkill(!!projectUuid)
    if (!projectUuid) return
    setError(null)
    try {
      const { active_skill, needs_review } = await getProjectDefaultSkill(projectUuid)
      if (version !== skillSelectionVersion.current) return
      // A default someone else wrote is reviewed first; cancelling continues without it.
      const accepted = active_skill && needs_review ? await askToAccept(active_skill) : active_skill
      if (version === skillSelectionVersion.current) setActiveSkill(accepted)
    } catch {
      if (version === skillSelectionVersion.current) {
        setProjectSkillBlocked(true)
        setError('Could not load the project default Skill. Retry, choose a Skill, or continue without one.')
      }
    } finally {
      if (version === skillSelectionVersion.current) setIsSelectingSkill(false)
    }
  }, [conversationUuid, messages.length, isLoadingHistory, askToAccept])

  /** True when selected, false on failure, null when the user cancelled its review. */
  const selectSkill = useCallback(async (uuid: string | null): Promise<boolean | null> => {
    if (isStreaming || isLoadingHistory || isSelectingSkill) return false
    manualSkillSelection.current = true
    const version = ++skillSelectionVersion.current
    setIsSelectingSkill(true)
    setError(null)
    try {
      const reviewed = uuid ? await ensureReviewed(uuid) : null
      if (uuid && !reviewed) return null
      if (version !== skillSelectionVersion.current) return false
      const skill = conversationUuid
        ? (await selectConversationSkill(conversationUuid, uuid)).active_skill
        : reviewed
      if (version !== skillSelectionVersion.current) return false
      setActiveSkill(skill)
      setProjectSkillBlocked(false)
      return true
    } catch (e) {
      if (version === skillSelectionVersion.current) setError(e instanceof Error ? e.message : 'Could not select Skill')
      return false
    } finally {
      if (version === skillSelectionVersion.current) setIsSelectingSkill(false)
    }
  }, [conversationUuid, isStreaming, isLoadingHistory, isSelectingSkill, ensureReviewed])

  const streamingRef = useRef('')
  const thinkingRef = useRef('')
  const thinkingDurationRef = useRef<number | null>(null)
  const toolCallsRef = useRef<ToolCallInfo[]>([])
  const toolResultsRef = useRef<ToolResultInfo[]>([])
  const segmentsRef = useRef<StreamSegment[]>([])
  const abortRef = useRef<AbortController | null>(null)
  // Turns the person pressed Stop on; their queued browser calls are dropped.
  const stoppedTurnsRef = useRef(new WeakSet<AbortController>())
  const citationsRef = useRef<Citation[]>([])
  const lastSendArgsRef = useRef<SendArgs | null>(null)
  const lastSendAcceptedRef = useRef(false)
  const unsupportedFiguresRef = useRef<string[]>([])
  const calculatedFiguresRef = useRef<NonNullable<ChatMessage['calculated_figures']>>([])
  const silenceInferencesRef = useRef<string[]>([])
  const unsupportedCitationsRef = useRef<string[]>([])
  const unconfirmedWebFactsRef = useRef<string[]>([])
  const claimChecksRef = useRef<ClaimChecks | null>(null)
  const answerCheckRef = useRef<AnswerCheck | null>(null)
  const streamErrorRef = useRef<string | null>(null)

  /** Drop the streaming turn's live display and release Stop's handle. */
  const clearLiveTurn = useCallback(() => {
    abortRef.current = null
    setIsStreaming(false)
    setActivityProgress(null)
    setStreamingContent('')
    setThinkingContent('')
    setThinkingDuration(null)
    setActiveToolCalls([])
    setToolResults([])
    setSegments([])
  }, [])

  // Approval cards the server still has waiting (preview tool call ids):
  // exactly these stay clickable, whatever was clicked or typed since.
  const [pendingApprovals, setPendingApprovals] = useState<string[]>([])

  const queueMessage = useCallback(async (...args: SendArgs) => {
    const text = args[0].trim()
    if (!text) throw new Error('Message is empty')
    if (queuedRequestsRef.current.length >= 10) throw new Error('Queue is full. Wait for a reply before adding another message.')
    // Callers may supply the current selection. Otherwise retain source/model
    // context, but never repeat a demo, Skill selection or page approval.
    const previous = lastSendArgsRef.current
    const next: SendArgs = args.length > 1 ? [...args] : [text,
      previous?.[1], previous?.[2], previous?.[3], undefined, previous?.[5],
      undefined, undefined, previous?.[8]]
    next[0] = text
    next[1] = [...(next[1] ?? [])]
    next[3] = next[3] ? [...next[3]] : undefined
    next[5] = next[5] ? [...next[5]] : undefined
    queuedRequestsRef.current.push(next)
    setQueuedMessages(queuedRequestsRef.current.map(request => request[0]))
  }, [])

  const send = useCallback(
    async (message: string, documentUuids: string[] = [], model?: string, knowledgeBaseUuids?: string[], includeOnboardingContext?: boolean, folderUuids?: string[], isFirstSession?: boolean, runDemo?: boolean, projectUuid?: string, skillUuid?: string, pageApproval?: string, cardDecision?: CardDecision, retry = false) => {
      chatQaTrace('send-enter', {
        retry, hasAbort: !!abortRef.current, awaitingPageApproval, isLoadingHistory,
        isSelectingSkill, projectSkillBlocked, hasConversation: !!conversationUuid,
        hasActivity: !!activityId, messageChars: message.length,
      })
      if (abortRef.current || (awaitingPageApproval && !pageApproval && !pageDecision(message) && !retry)) {
        chatQaTrace('send-queued', { retry, hasAbort: !!abortRef.current, awaitingPageApproval })
        await queueMessage(message, documentUuids, model, knowledgeBaseUuids, includeOnboardingContext, folderUuids, isFirstSession, runDemo, projectUuid, skillUuid, pageApproval, cardDecision)
        return
      }
      if (isLoadingHistory || isSelectingSkill || (projectSkillBlocked && !skillUuid)) {
        chatQaTrace('send-blocked', { reason: 'loading-or-skill', isLoadingHistory, isSelectingSkill, projectSkillBlocked })
        return
      }
      if (conversationUuid && !activityId) {
        chatQaTrace('send-blocked', { reason: 'missing-activity' })
        setError('This conversation could not be resumed. Reopen it from Activity before sending.')
        return
      }
      let turnSkill = activeSkill
      if (skillUuid) {
        // Resolve and run in one operation: React state updates from selection
        // must not make this turn use the previous Skill's snapshot.
        manualSkillSelection.current = true
        const version = ++skillSelectionVersion.current
        setIsSelectingSkill(true)
        setError(null)
        try {
          // Cancelling the review sends nothing.
          const reviewed = await ensureReviewed(skillUuid)
          if (!reviewed || version !== skillSelectionVersion.current) return
          turnSkill = conversationUuid
            ? (await selectConversationSkill(conversationUuid, skillUuid)).active_skill
            : reviewed
          if (version !== skillSelectionVersion.current) return
          if (!turnSkill) throw new Error('Could not load Skill')
          setActiveSkill(turnSkill)
          setProjectSkillBlocked(false)
          message = message.trim() || `Run the ${turnSkill.title} skill.`
        } catch (e) {
          if (version === skillSelectionVersion.current) setError(toFriendlyError(e))
          return
        } finally {
          if (version === skillSelectionVersion.current) setIsSelectingSkill(false)
        }
      }
      const deliveredResults = new Set<string>()
      lastSendArgsRef.current = [message, documentUuids, model, knowledgeBaseUuids, includeOnboardingContext, folderUuids, isFirstSession, runDemo, projectUuid, skillUuid, pageApproval, cardDecision]
      if (!retry) lastSendAcceptedRef.current = false
      setError(null)
      setPlanTasks(null) // The previous turn's plan must not label this new action.
      setPlanWaiting(0)
      setErrorDetails(null)
      setIsStreaming(true)
      setActivityProgress({ phase: 'starting' })
      setStreamingContent('')
      setThinkingContent('')
      setThinkingDuration(null)
      setActiveToolCalls([])
      setToolResults([])
      setSegments([])
      setContextPlan(null)
      setContextNotices([])
      setCompactionStatus(null)
      streamingRef.current = ''
      thinkingRef.current = ''
      thinkingDurationRef.current = null
      toolCallsRef.current = []
      toolResultsRef.current = []
      segmentsRef.current = []
      citationsRef.current = []
      unsupportedFiguresRef.current = []
      calculatedFiguresRef.current = []
      silenceInferencesRef.current = []
      unsupportedCitationsRef.current = []
      unconfirmedWebFactsRef.current = []
      claimChecksRef.current = null
      answerCheckRef.current = null
      streamErrorRef.current = null

      // Capture the invocation before tool results can change turnSkill.
      const invokedSkill = turnSkill
      // Add user message immediately
      if (!retry) setMessages((prev) => [...prev, { role: 'user', content: message, ...(invokedSkill ? { active_skill: invokedSkill } : {}),
        ...(cardDecision && 'approve' in cardDecision ? { approval_for: cardDecision.approve } : {}),
        ...(cardDecision && 'decline' in cardDecision ? { decline_for: cardDecision.decline } : {}), request_scope: { documents: [...documentUuids], folders: [...(folderUuids ?? [])], knowledgeBases: [...(knowledgeBaseUuids ?? [])], ...(projectUuid ? { project: projectUuid } : {}) } }])

      // Build and append an assistant message from whatever has accumulated so
      // far. Shared by the normal-completion, user-stop, and network-failure
      // paths so a partial response is never silently discarded.
      const commitAssistantMessage = (interruption?: 'stopped' | 'connection') => {
        // Expanded the same way the server stores it, so a reload reads the same.
        const finalContent = expandSnippetRefs(
          streamingRef.current.replace(THINK_BLOCK_RE, '').trim(),
          citationsRef.current,
        )
        if (!finalContent && toolResultsRef.current.length === 0 && toolCallsRef.current.length === 0) return
        const assistantMsg: ChatMessage = { role: 'assistant', content: finalContent, ...(turnSkill ? { active_skill: turnSkill } : {}), ...(interruption ? { interruption } : {}) }
        if (thinkingRef.current) {
          assistantMsg.thinking = thinkingRef.current
          if (thinkingDurationRef.current != null) {
            assistantMsg.thinking_duration = thinkingDurationRef.current
          }
        }
        if (toolCallsRef.current.length > 0 || toolResultsRef.current.length > 0) {
          assistantMsg.tool_calls = [
            ...toolCallsRef.current,
            ...toolResultsRef.current.map((r) => ({
              tool_name: r.tool_name,
              tool_call_id: r.tool_call_id,
              args: {},
            })),
          ]
          assistantMsg.tool_results = [...toolResultsRef.current]
        }
        if (segmentsRef.current.length > 0) {
          assistantMsg.segments = segmentsRef.current
            .map((seg) =>
              seg.kind === 'text'
                ? { ...seg, content: expandSnippetRefs(seg.content.replace(THINK_BLOCK_RE, '').replace(THINK_TRAILING_RE, ''), citationsRef.current) }
                : seg,
            )
            .filter((seg) => seg.kind !== 'text' || seg.content.trim().length > 0)
        }
        if (citationsRef.current.length) {
          assistantMsg.citations = citationsRef.current
        }
        if (unsupportedFiguresRef.current.length) {
          assistantMsg.unsupported_figures = unsupportedFiguresRef.current
        }
        if (calculatedFiguresRef.current.length) {
          assistantMsg.calculated_figures = calculatedFiguresRef.current
        }
        if (silenceInferencesRef.current.length) {
          assistantMsg.silence_inferences = silenceInferencesRef.current
        }
        if (unconfirmedWebFactsRef.current.length) {
          assistantMsg.unconfirmed_web_facts = unconfirmedWebFactsRef.current
        }
        if (unsupportedCitationsRef.current.length) {
          assistantMsg.unsupported_citations = unsupportedCitationsRef.current
        }
        if (claimChecksRef.current) {
          assistantMsg.claim_checks = claimChecksRef.current
        }
        if (answerCheckRef.current) {
          assistantMsg.answer_check = answerCheckRef.current
        }
        if (streamErrorRef.current) {
          assistantMsg.ended_with_error = streamErrorRef.current
        }
        setMessages((prev) => [...prev, assistantMsg])
      }

      const controller = new AbortController()
      abortRef.current = controller
      // Opening another conversation detaches this stream (abortRef moves on)
      // without aborting it, so the server still finishes this turn in its own
      // conversation. Nothing a detached stream does may touch the open chat.
      const ownsView = () => abortRef.current === controller

      // Browser tool calls run in the extension one at a time, in the order
      // the agent made them; the server waits for each result.
      // A newly injected bridge announces itself without a page reload.
      const browserAvailable = isBrowserExtensionReady()
      let browserConversation = conversationUuid || undefined
      let browserQueue: Promise<unknown> = Promise.resolve()
      try {
        chatQaTrace('stream-start', { retry, acceptedBeforeStart: lastSendAcceptedRef.current })
        const result = await streamChat(
          message,
          documentUuids,
          activityId,
          (chunk: StreamChunk) => {
            // Before the view check: a detached turn still needs its results.
            // Only calls the server marked: it waits for those, and a withheld
            // tool or bad arguments must never reach the person's browser.
            if (chunk.kind === 'tool_call' && chunk.relay === true && chunk.tool_name && chunk.tool_call_id && BROWSER_TOOL_NAMES.has(chunk.tool_name)) {
              const { tool_name: tool, tool_call_id: callId, args, browser_allowed_hosts: allowedHosts } = chunk
              browserQueue = browserQueue
                .then(async () => {
                  // After Stop, calls still queued must not open or click anything.
                  if (stoppedTurnsRef.current.has(controller) || controller.signal.aborted) return
                  const outcome = await runBrowserTool(tool, args ?? {}, allowedHosts, browserConversation)
                  await postBrowserResult(callId, outcome)
                })
                .catch(() => { /* the server reports a timeout to the agent */ })
            }
            if (!ownsView()) return
            if (chunk.kind === 'activity') {
              if (chunk.activity) setActivityProgress(chunk.activity)
            } else if (chunk.kind === 'text') {
              setActivityProgress(previous => isPagePreparation(previous) || previous?.phase === 'writing' ? previous : { phase: 'writing' })
              streamingRef.current += chunk.content
              // Strip any residual think tags the backend parser missed
              const display = streamingRef.current
                .replace(THINK_BLOCK_RE, '')
                .replace(THINK_TRAILING_RE, '')
              setStreamingContent(expandSnippetRefs(display, citationsRef.current))

              // Build ordered segments
              const segs = segmentsRef.current
              const last = segs[segs.length - 1]
              if (last && last.kind === 'text') {
                last.content += chunk.content
              } else {
                segs.push({ kind: 'text', content: chunk.content })
              }
              setSegments([...segs])
            } else if (chunk.kind === 'thinking') {
              setActivityProgress(previous => isPagePreparation(previous) || previous?.phase === 'model' ? previous : { phase: 'model' })
              thinkingRef.current += chunk.content
              setThinkingContent(thinkingRef.current)
            } else if (chunk.kind === 'thinking_done') {
              thinkingDurationRef.current = chunk.duration ?? null
              setThinkingDuration(chunk.duration ?? null)
            } else if (chunk.kind === 'tool_call') {
              setActivityProgress({
                phase: 'tool_running', tool_name: chunk.tool_name, tool_call_id: chunk.tool_call_id,
                ...(chunk.external_source ? { external_source: chunk.external_source } : {}),
              })
              // update_plan renders as the pinned checklist (plan_update
              // chunk), not as a tool status line.
              if (chunk.tool_name === 'update_plan') return
              const call: ToolCallInfo = {
                tool_name: chunk.tool_name!,
                tool_call_id: chunk.tool_call_id!,
                args: chunk.args || {},
                ...(chunk.external_source ? { external_source: chunk.external_source } : {}),
              }
              toolCallsRef.current = [...toolCallsRef.current, call]
              setActiveToolCalls([...toolCallsRef.current])
              segmentsRef.current.push({ kind: 'tool_call', call })
              setSegments([...segmentsRef.current])
            } else if (chunk.kind === 'tool_result') {
              const reviewed = toolCallsRef.current.find(call => call.tool_call_id === chunk.tool_call_id)?.external_source
              setActivityProgress({
                phase: 'reviewing', tool_name: chunk.tool_name, tool_call_id: chunk.tool_call_id,
                ...(reviewed ? { external_source: reviewed } : {}),
              })
              if (chunk.tool_name === 'update_plan') return
              const res: ToolResultInfo = {
                tool_name: chunk.tool_name!,
                tool_call_id: chunk.tool_call_id!,
                content: chunk.content,
                quality: chunk.quality || null,
                ...(chunk.sources?.length ? { sources: chunk.sources } : {}),
              }
              if (res.tool_name === 'select_skill' && res.content && typeof res.content === 'object') {
                const skill = completedSkillSelection(res.content)
                if (skill !== undefined) {
                  turnSkill = skill
                  manualSkillSelection.current = true
                  setActiveSkill(skill)
                  setContextTokens(0)
                }
              }
              // Dispatch before rendering: React may batch the call, result and
              // end-of-stream into one mount. Transcript replay never enters here.
              const eventKey = JSON.stringify([res.tool_name, res.tool_call_id, res.content])
              if (!deliveredResults.has(eventKey)) {
                deliveredResults.add(eventKey)
                liveResultHandler.current?.(res)
              }
              toolResultsRef.current = [...toolResultsRef.current, res]
              setToolResults([...toolResultsRef.current])
              // Remove from active calls
              toolCallsRef.current = toolCallsRef.current.filter(
                (c) => c.tool_call_id !== chunk.tool_call_id,
              )
              setActiveToolCalls([...toolCallsRef.current])
              segmentsRef.current.push({ kind: 'tool_result', result: res })
              setSegments([...segmentsRef.current])
            } else if (chunk.kind === 'usage') {
              setContextTokens(chunk.request_tokens ?? 0)
            } else if (chunk.kind === 'context_budget') {
              setSuggestedModel(chunk.suggested_model ?? null)
              if (chunk.plan) {
                setContextPlan(chunk.plan)
                // Use the planner's estimate until the real usage chunk arrives.
                if (chunk.plan.total_input_tokens) {
                  setContextTokens(chunk.plan.total_input_tokens)
                }
              }
            } else if (chunk.kind === 'context_meter') {
              if (chunk.meter) {
                setContextMeter(chunk.meter)
              }
            } else if (chunk.kind === 'compaction') {
              setCompactionStatus(chunk.status ?? null)
            } else if (chunk.kind === 'plan_update') {
              if (chunk.plan_tasks) {
                setPlanTasks(chunk.plan_tasks)
              }
              setPlanWaiting(chunk.waiting_approvals ?? 0)
            } else if (chunk.kind === 'queue_consumed') {
              const consumed = chunk.content
              // Legacy server queues can still be replayed by older clients.
              // They are separate from this view's pending next turns.
              setMessages((prev) => [...prev, { role: 'user', content: consumed }])
            } else if (chunk.kind === 'sources') {
              if (chunk.sources?.length) {
                const seen = new Set(citationsRef.current.map(citationKey))
                const merged = [...citationsRef.current]
                for (const s of chunk.sources) {
                  const k = citationKey(s)
                  if (!seen.has(k)) {
                    seen.add(k)
                    merged.push(s)
                  }
                }
                citationsRef.current = merged
              }
            } else if (chunk.kind === 'sources_used') {
              citationsRef.current = markUsed(citationsRef.current, chunk.used_refs ?? [])
            } else if (chunk.kind === 'pending_approvals') {
              setPendingApprovals(chunk.call_ids ?? [])
            } else if (chunk.kind === 'grounding_warning') {
              unsupportedFiguresRef.current = chunk.unsupported_figures ?? []
              calculatedFiguresRef.current = chunk.calculated_figures ?? []
              silenceInferencesRef.current = chunk.silence_inferences ?? []
              unsupportedCitationsRef.current = chunk.unsupported_citations ?? []
              unconfirmedWebFactsRef.current = chunk.unconfirmed_web_facts ?? []
              // The answer check (chat_answer_repair / chat_doc_answer_check):
              // the answer streamed after it, so only the record is kept here.
              answerCheckRef.current = chunk.answer_check ?? null
            } else if (chunk.kind === 'claim_checks') {
              claimChecksRef.current = chunk.claim_checks ?? null
            } else if (chunk.kind === 'context_notice') {
              setContextNotices((prev) => [
                ...prev,
                {
                  action: chunk.action ?? 'notice',
                  detail: chunk.content,
                  tokens_dropped: chunk.tokens_dropped ?? 0,
                },
              ])
            } else if (chunk.kind === 'error') {
              streamErrorRef.current = chunk.content
              setError(chunk.content)
              if (chunk.code === 'context_over_budget_convertible') {
                // The conversion card is the recovery UI. Do not leave a 100%
                // meter describing the same rejected request beside it.
                setContextMeter(null)
                setContextTokens(0)
              }
              setErrorDetails({
                message: chunk.content,
                code: chunk.code,
                suggestedAction: chunk.suggested_action,
                oversizeDocuments: chunk.oversize_documents,
              })
            }
          },
          model,
          knowledgeBaseUuids,
          includeOnboardingContext,
          folderUuids,
          isFirstSession,
          runDemo,
          controller.signal,
          projectUuid,
          identity => {
            browserConversation = identity.conversationUuid
            if (controller.signal.aborted || !ownsView()) return
            chatQaTrace('stream-identity', { retry })
            lastSendAcceptedRef.current = true
            setConversationUuid(identity.conversationUuid)
            setActivityId(identity.activityId)
          },
          turnSkill?.uuid ?? null,
          turnSkill?.version,
          retry && lastSendAcceptedRef.current && !!activityId,
          pageApproval,
          cardDecision,
          browserAvailable,
        )
        if (!ownsView()) return

        lastSendAcceptedRef.current = true
        setConversationUuid(result.conversationUuid)
        setActivityId(result.activityId)

        // Add assistant message from accumulated stream
        commitAssistantMessage()
      } catch (e) {
        chatQaTrace('stream-error', {
          retry, ownsView: ownsView(), errorName: e instanceof Error ? e.name : typeof e,
          accepted: lastSendAcceptedRef.current,
        })
        if (!ownsView()) return
        const wasAborted =
          (e instanceof DOMException && e.name === 'AbortError') ||
          (e instanceof Error && e.name === 'AbortError')
        if (wasAborted) {
          // Keep partial output locally. Stopping the stream does not establish
          // whether an already-started server action completed or was canceled.
          commitAssistantMessage('stopped')
        } else if (e instanceof MissingDocumentsError) {
          // Refused before anything ran. The same request can't succeed, so
          // the panel takes the files off the chat instead of offering Retry.
          setError(e.message)
          setErrorDetails({ message: e.message, code: 'document_missing', missingDocuments: e.documentUuids, missingReason: e.reason })
        } else {
          // Network drop or stalled stream. Preserve the partial response (same
          // as the Stop path) so the user doesn't lose a half-written answer,
          // then surface a recoverable, plain-language error.
          commitAssistantMessage('connection')
          const friendly = toFriendlyError(e)
          setError(friendly)
          setErrorDetails({ message: friendly })
        }
      } finally {
        chatQaTrace('stream-finally', { retry, ownsView: ownsView() })
        if (ownsView()) clearLiveTurn()
      }
    },
    [activityId, conversationUuid, isLoadingHistory, isSelectingSkill, projectSkillBlocked, activeSkill, clearLiveTurn, queueMessage, awaitingPageApproval, ensureReviewed],
  )

  // The extension's bridge announces itself as the page loads, possibly before
  // this listener exists, so ask once; sends then read the answer instantly.
  useEffect(() => { void detectBrowserExtension(1000) }, [])

  useEffect(() => {
    if (isStreaming || abortRef.current || isLoadingHistory || isSelectingSkill || projectSkillBlocked || error || queuePaused || awaitingPageApproval) return
    if (conversationUuid && !activityId) return
    const next = queuedRequestsRef.current.shift()
    if (!next) return
    setQueuedMessages(queuedRequestsRef.current.map(request => request[0]))
    void send(...next)
  }, [queuedMessages, isStreaming, isLoadingHistory, isSelectingSkill, projectSkillBlocked, error, queuePaused, awaitingPageApproval, conversationUuid, activityId, send])

  const resumeQueuedMessages = useCallback(() => {
    if (awaitingPageApproval) return
    setError(null)
    setErrorDetails(null)
    setQueuePaused(false)
  }, [awaitingPageApproval])

  /** Hand the view over to another conversation. The in-flight stream keeps
   * running server-side and its turn is saved there; it just stops writing
   * into this hook's state. */
  const detachLiveTurn = useCallback(() => {
    clearLiveTurn()
    queuedRequestsRef.current = []
    setQueuedMessages([])
    setQueuePaused(false)
  }, [clearLiveTurn])

  const stop = useCallback(() => {
    setQueuePaused(true)
    const controller = abortRef.current
    if (!controller) return
    // Before the server is told: browser calls still queued stop now.
    stoppedTurnsRef.current.add(controller)
    // Tell the server first, so the turn is saved as stopped rather than as a
    // lost connection. Don't let a slow or failed request hold up the abort.
    const told = conversationUuid
      ? Promise.race([
          stopChatTurn(conversationUuid).catch(() => undefined),
          new Promise((resolve) => setTimeout(resolve, STOP_NOTICE_WAIT_MS)),
        ])
      : Promise.resolve()
    void told.then(() => controller.abort())
  }, [conversationUuid])

  // Resolves to the loaded history so the caller can restore what the
  // conversation was attached to; null on failure, or when another chat was
  // opened before this one's history arrived.
  const loadHistory = useCallback(async (uuid: string): Promise<ChatHistory | null> => {
    const version = ++historyLoadVersion.current
    manualSkillSelection.current = true
    setProjectSkillBlocked(false)
    skillSelectionVersion.current += 1
    finishReview(false) // A review opened for the previous chat no longer applies.
    setIsSelectingSkill(false)
    setActiveSkill(null)
    detachLiveTurn()
    setIsLoadingHistory(true)
    setError(null)
    setErrorDetails(null)
    setActivityId(null)
    setConversationUuid(uuid)
    setMessages([])
    lastSendArgsRef.current = null
    try {
      const data = await getHistory(uuid)
      if (version !== historyLoadVersion.current) return null
      setMessages(data.messages)
      setPendingApprovals(data.pending_approvals ?? [])
      setActivityId(data.activity_id ?? null)
      setContextMode(data.context_mode ?? 'full')
      setContextCutoffIndex(data.context_cutoff_index ?? 0)
      setPlanTasks(data.active_plan ?? null)
      setActiveSkill(data.active_skill ?? null)
      return data
    } catch (e) {
      if (version === historyLoadVersion.current) {
        setError(e instanceof Error ? e.message : 'Failed to load history')
      }
      return null
    } finally {
      if (version === historyLoadVersion.current) setIsLoadingHistory(false)
    }
  }, [detachLiveTurn, finishReview])

  const reset = useCallback(() => {
    manualSkillSelection.current = false
    projectDefaultScope.current = undefined
    setProjectSkillBlocked(false)
    historyLoadVersion.current += 1
    skillSelectionVersion.current += 1
    finishReview(false)
    setIsSelectingSkill(false)
    setActiveSkill(null)
    detachLiveTurn()
    setIsLoadingHistory(false)
    setMessages([])
    setPendingApprovals([])
    setConversationUuid(null)
    setActivityId(null)
    setError(null)
    setErrorDetails(null)
    setContextTokens(0)
    setContextMode('full')
    setContextCutoffIndex(0)
    setContextPlan(null)
    setContextNotices([])
    setContextMeter(null)
    setCompactionStatus(null)
    setPlanTasks(null)
    setPlanWaiting(0)
  }, [detachLiveTurn, finishReview])

  const clearError = useCallback(() => {
    setError(null)
    setErrorDetails(null)
  }, [])

  /** Re-send without discarding a partial reply or its completed artifacts. */
  const retry = useCallback(() => {
    const args = lastSendArgsRef.current
    chatQaTrace('retry-click', { hasArgs: !!args, hasAbort: !!abortRef.current })
    if (!args) return
    void send(...args, true)
  }, [send])

  /** Re-send the last message without files that can no longer be read. */
  const retryWithoutDocuments = useCallback((uuids: string[]) => {
    const args = lastSendArgsRef.current
    if (!args) return
    const gone = new Set(uuids)
    const next = [...args] as SendArgs
    next[1] = (next[1] ?? []).filter(uuid => !gone.has(uuid))
    void send(...next, true)
  }, [send])

  /** Resume a turn that stopped at the tool budget (usage_limit_resumable).
   * Unlike retry(), this keeps the partial exchange — the backend armed a
   * one-shot "resume directly, no recap" instruction for the next turn. */
  const continueRun = useCallback(() => {
    const args = lastSendArgsRef.current
    if (!args) return
    const [, ...contextArgs] = args
    setError(null)
    setErrorDetails(null)
    // "Continue" is not a card's decision; only the click itself is.
    contextArgs[10] = undefined
    send('Continue', ...contextArgs)
  }, [send])

  const setActivity = useCallback((newActivityId: string, newConversationUuid: string) => {
    setActivityId(newActivityId)
    setConversationUuid(newConversationUuid)
  }, [])

  return {
    activeSkill,
    initializeProjectSkill,
    projectSkillBlocked,
    selectSkill,
    skillReview,
    acceptReviewedSkill,
    cancelSkillReview,
    isSelectingSkill,
    messages,
    setMessages,
    streamingContent,
    thinkingContent,
    thinkingDuration,
    isStreaming,
    activity,
    conversationUuid,
    activityId,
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
    contextPlan,
    suggestedModel,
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
    setContextTokens,
    setContextMode,
    setContextCutoffIndex,
    send,
    stop,
    loadHistory,
    isLoadingHistory,
    reset,
    setActivity,
  }
}
