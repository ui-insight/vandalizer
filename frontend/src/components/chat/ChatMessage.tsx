import { isPagePreparation } from '../../lib/chatProgress'
import './chat-message-actions.css'
import { activityLabel } from './ChatActivityIndicator'
import { ThinkingTrace } from './ThinkingTrace'
import type { ApprovalRecord } from './approvalHistory'
import { usePanelEffect } from '../shared/usePanelEffect'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { BookOpen, Check, ChevronRight, Eye, FileText, AlertTriangle } from 'lucide-react'
import { ChatExportActions } from './ChatExportActions'
import { useCertificationPanel } from '../../contexts/CertificationPanelContext'
import { certificationChatEntry } from '../../lib/certificationChat'
import { useWorkspace } from '../../contexts/WorkspaceContext'
import { ToolCallDisplay, ToolStatusLine, recoveredCallIds, supersededCallIds } from './ToolCallDisplay'
import { BrowserRun } from './BrowserRun'
import { isInterruptedAssistantMessage, partitionMessageSegments, summarizeLookupReceipts, type GroupedSegment } from './toolReceiptGroups'
import { renderMarkdown, THINK_BLOCK_RE, THINK_TRAILING_RE } from './markdown'
import { CitedHtml } from '../workspace/CitedMarkdown'
import type { WorkflowCitation } from '../../types/workflow'
import { routeActionClick } from './actionRoute'
import type { CardDecision, ChatActivity, ChatMessage as ChatMessageType, Citation, StreamSegment, ToolCallInfo, ToolResultInfo } from '../../types/chat'
import type { ReactNode } from 'react'
import { formatPageLocator } from '../../utils/pageLocator'
import { citationAnchor } from '../../utils/textMatch'
import { isUsedCitation } from '../../utils/snippetRefs'
import { semanticSourceTitle } from '../../utils/sourceLabels'

type IndexedCitation = { c: Citation; i: number }

/** Collapse only visual duplicates; the complete citation list is untouched. */
function collapseCitationChips(items: IndexedCitation[]): IndexedCitation[] {
  const groups = new Map<string, { item: IndexedCitation; kbTitles: Set<string> }>()
  for (const item of items) {
    const c = item.c
    const key = [
      c.document_uuid ?? c.document_id ?? item.i,
      c.page ?? '',
      c.page_end ?? '',
      c.page_approximate ? 'approx' : 'exact',
      c.sheet ?? '',
      c.grounding ?? '',
      // Two passages of one page are two sources; the same passage indexed
      // in several KBs is one chip (it lists the KBs).
      (c.content_preview ?? '').replace(/\s+/g, ' ').trim(),
    ].join('|')
    const existing = groups.get(key)
    if (existing) {
      if (c.kb_title) existing.kbTitles.add(c.kb_title)
      if (!existing.item.c.content_preview && c.content_preview) {
        existing.item.c.content_preview = c.content_preview
      }
      continue
    }
    const kbTitles = new Set<string>(c.kb_title ? [c.kb_title] : [])
    groups.set(key, { item: { ...item, c: { ...c } }, kbTitles })
  }
  return [...groups.values()].map(({ item, kbTitles }) => {
    const titles = [...kbTitles]
    if (titles.length > 1) {
      item.c.kb_title = `${titles.length} KBs`
    }
    return item
  })
}

function CitationMenuItem({ icon, label, onClick }: {
  icon: ReactNode
  label: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      role="menuitem"
      onClick={onClick}
      style={{
        display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', width: '100%',
        padding: "var(--workspace-space-6) var(--workspace-space-8)", border: 'none', borderRadius: 'var(--workspace-radius-small)',
        background: 'transparent', color: '#374151',
        fontSize: 'var(--workspace-font-meta)', fontFamily: 'inherit', textAlign: 'left',
        cursor: 'pointer', transition: 'background-color 0.15s',
      }}
      onMouseEnter={e => { e.currentTarget.style.backgroundColor = '#f3f4f6' }}
      onMouseLeave={e => { e.currentTarget.style.backgroundColor = 'transparent' }}
    >
      {icon}
      {label}
    </button>
  )
}


interface Props {
  message: ChatMessageType
  exportNames?: Record<string, string>
  artifactSource?: { project_uuid?: string; conversation_uuid?: string }
  activity?: ChatActivity | null
  compactionStatus?: string | null
  streamingThinking?: string
  thinkingDuration?: number | null
  isStreaming?: boolean
  activeToolCalls?: ToolCallInfo[]
  toolResults?: ToolResultInfo[]
  /** Ordered stream segments for interleaved rendering */
  streamSegments?: StreamSegment[]
  /** Callback to inject a message into the chat (used for confirmation buttons) */
  onSendMessage?: (message: string, pageApproval?: string, cardDecision?: CardDecision) => boolean | void
  approvalHistory?: Record<string, ApprovalRecord>
}

/** The nearest ancestor that clips its contents horizontally.
 *
 * A container with `overflow-y: auto` computes `overflow-x` to `auto` too, per
 * CSS — so the chat scroller clips sideways even though nothing asked it to,
 * and `hide-scrollbar` removes the scrollbar that would otherwise let a reader
 * reach what spilled out.
 */
function clippingAncestor(el: HTMLElement | null): HTMLElement | null {
  let node = el?.parentElement ?? null
  while (node && node !== document.body) {
    const { overflowX, overflowY } = getComputedStyle(node)
    if (overflowX !== 'visible' || overflowY !== 'visible') return node
    node = node.parentElement
  }
  return null
}

/** Align the menu to the pill's right edge when left-aligning would overflow.
 *
 * Returns the alignment to use. Flipping is only worth it if the menu actually
 * fits that way — otherwise it would be clipped on the other side instead, and
 * left-aligned at least keeps the first item reachable.
 */
export function menuAlignmentFor(
  pillLeft: number, pillRight: number, menuWidth: number,
  containerLeft: number, containerRight: number,
): 'left' | 'right' {
  const fitsLeftAligned = pillLeft + menuWidth <= containerRight
  if (fitsLeftAligned) return 'left'
  const fitsRightAligned = pillRight - menuWidth >= containerLeft
  return fitsRightAligned ? 'right' : 'left'
}

/** A source's line: the one the server sent, which a workflow run cites the
 *  same way and which, for a source without pages, says where the passage
 *  sits ("Subpart E · § 200.423", "… · part 3") so two passages of one eCFR
 *  subpart or web page read differently. Answers saved before it was sent
 *  rebuild it from the title and page or sheet. */
function sourceLine(c: Citation, fullTitle = false): string {
  const label = c.label?.trim()
  if (label) return label
  const locator = formatPageLocator(c.page, c.page_approximate, c.page_end) ?? (c.sheet || null)
  // A chip shows the shortened name chat lists the file under; Preview and
  // Open (fullTitle) keep the full one, so two similar files stay apart.
  const title = (!fullTitle && c.document_display_title) || c.document_title
  return locator ? `${title} · ${locator}` : title
}

// The whole passage can run to 5,000 characters: it scrolls inside the
// preview rather than stretching the chat.
const PASSAGE_SCROLL_STYLE = {
  maxHeight: 260, overflowY: 'auto', overscrollBehavior: 'contain', overflowWrap: 'anywhere',
} as const

// Answers that cite dozens of passages (e.g. a 10-question FAQ) would otherwise
// stack a full page of source chips at the bottom; show the first row(s) and
// let the reader reveal the rest with one click.
const VISIBLE_SOURCES_LIMIT = 8

export function ChatMessage({
  message, exportNames, artifactSource, streamingThinking, activity, compactionStatus,
  thinkingDuration, isStreaming: isStreamingProp, activeToolCalls,
  toolResults, streamSegments, onSendMessage, approvalHistory,
}: Props) {
  const isUser = message.role === 'user'
  const [openCitation, setOpenCitation] = useState<number | null>(null)
  const [showAllSources, setShowAllSources] = useState(false)
  const [showUnusedSources, setShowUnusedSources] = useState(false)
  // Citation whose Preview/Open chooser is showing (null = none).
  const [citationMenu, setCitationMenu] = useState<number | null>(null)
  // The menu is absolutely positioned inside the chat scroller, which clips
  // horizontally; in files mode the panel is ~half width, so the last pill on
  // a row opens a menu that runs off the edge with no scrollbar to reach it.
  const [menuAlign, setMenuAlign] = useState<'left' | 'right'>('left')
  const menuRef = useRef<HTMLDivElement | null>(null)
  const citationButtons = useRef(new Map<number, HTMLButtonElement>())
  const contentRef = useRef<HTMLDivElement>(null)
  const citationsRef = useRef<HTMLDivElement>(null)
  const certPanel = useCertificationPanel()
  const { setWorkspaceMode, viewDocument, openDocumentUuid } = useWorkspace()

  const thinkingText = streamingThinking || message.thinking || ''
  const duration = thinkingDuration ?? message.thinking_duration ?? null
  const hasThinking = thinkingText.length > 0

  // Determine which segments to use: streaming > persisted > none
  const segments = streamSegments || message.segments || null

  // What an answer's bracketed citations can point at: the passages this turn
  // retrieved, each with its source line and text. A citation that matches
  // none of them stays as written.
  const chipSources = useMemo(
    () => (message.citations ?? []) as WorkflowCitation[],
    [message.citations],
  )
  // Each cited claim checked against the passage it cites: a chip whose
  // passage does not state its claim is marked.
  const claimChecks = useMemo(
    () => message.claim_checks?.claims ?? [],
    [message.claim_checks],
  )

  // For non-segment fallback: full rendered HTML
  const renderedHtml = useMemo(() => {
    if (isUser || segments) return null
    return renderMarkdown(message.content)
  }, [message.content, isUser, segments])

  // Handle action button clicks via event delegation — robust across
  // streaming deltas and dangerouslySetInnerHTML remounts.
  const handleActionClick = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    // A document the assistant named: open it and make it the chat's
    // document, so "run it on this one" acts on the file just picked.
    const docLink = (e.target as HTMLElement).closest<HTMLElement>('[data-doc-uuid]')
    if (docLink) {
      setWorkspaceMode('files')
      viewDocument(docLink.getAttribute('data-doc-uuid')!, docLink.textContent || 'Document')
      return
    }
    const target = (e.target as HTMLElement).closest<HTMLElement>('[data-action]')
    if (!target) return
    const route = routeActionClick(target.getAttribute('data-action'), target.textContent || '')
    // The certification course runs in chat (cert tools + cards) — start or
    // continue it in this conversation, or via the workspace chat when this
    // message has no send pathway.
    if (route.kind === 'cert') {
      if (onSendMessage) onSendMessage(certificationChatEntry(certPanel.progress, certPanel.course).message)
      else certPanel.openInChat()
    }
    else if (route.kind === 'files') setWorkspaceMode('files')
    // Improvised action buttons (create-kb, build-workflow, …) have no dedicated
    // route; send their label so the assistant performs them via its tools
    // instead of the click dead-ending.
    else if (route.kind === 'send' && onSendMessage) onSendMessage(route.message)
  }, [certPanel, setWorkspaceMode, viewDocument, onSendMessage])

  // Open the cited document in the viewer and highlight the cited passage.
  // Close the citation chooser on an outside click or Escape, so it never
  // strands itself over the next message.
  usePanelEffect(() => {
    if (citationMenu === null) return
    const onPointerDown = (e: MouseEvent) => {
      if (!citationsRef.current?.contains(e.target as Node)) setCitationMenu(null)
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { setCitationMenu(null); citationButtons.current.get(citationMenu)?.focus() }
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [citationMenu])

  useEffect(() => {
    if (citationMenu === null) {
      setMenuAlign('left')
      return
    }
    const menu = menuRef.current
    const pill = menu?.parentElement
    if (!menu || !pill) return
    menu.querySelector<HTMLElement>('[role=menuitem]')?.focus()
    const container = clippingAncestor(menu)
    const bounds = container?.getBoundingClientRect()
    const left = bounds?.left ?? 0
    const right = bounds?.right ?? document.documentElement.clientWidth
    const pillRect = pill.getBoundingClientRect()
    setMenuAlign(menuAlignmentFor(
      pillRect.left, pillRect.right, menu.offsetWidth, left, right,
    ))
  }, [citationMenu])

  const toggleCitationPreview = (index: number) => {
    setCitationMenu(null)
    setOpenCitation(prev => (prev === index ? null : index))
  }

  // The menu's "Preview" item is a destination, not a switch: picking it must
  // show the preview whether or not one is already open. Toggling belongs to
  // the pill itself, where a second click reads as "put it away".
  const showCitationPreview = (index: number) => {
    citationButtons.current.get(index)?.focus()
    setCitationMenu(null)
    setOpenCitation(index)
  }

  // Open the cited document in the file viewer, landing on the passage the
  // chunk came from. Page numbers are a retrieval heuristic and can be wrong —
  // which is the whole reason to open the document — so the passage text is
  // the primary target and the page only breaks ties between matches.
  const openCitedDocument = (citation: Citation) => {
    if (!citation.document_uuid) return
    setCitationMenu(null)
    // The file panel is collapsed to nothing while chat has the workspace;
    // switch modes first or the document opens where nobody can see it.
    setWorkspaceMode('files')
    // From the preview even when the whole passage (`content`) is here: the
    // anchor is the passage's opening words either way, and older answers
    // carry only the preview.
    const anchor = citationAnchor(citation.content_preview)
    viewDocument(citation.document_uuid, citation.document_title, {
      terms: anchor ? [anchor] : [],
      page: citation.page ?? null,
      // Same reason as the extraction path: the chip says "p. ~N" for an
      // interpolated page, so the viewer's fallback must not drop the hedge.
      pageApproximate: citation.page_approximate ?? false,
      sheet: citation.sheet ?? null,
    }, { preserveChatScope: true })
  }

  // Build a result lookup from both streaming and persisted sources
  const resultMap = useMemo(() => {
    const map = new Map<string, ToolResultInfo>()
    for (const r of (toolResults || message.tool_results || [])) {
      map.set(r.tool_call_id, r)
    }
    // Also gather from segments
    if (segments) {
      for (const seg of segments) {
        if (seg.kind === 'tool_result') map.set(seg.result.tool_call_id, seg.result)
      }
    }
    return map
  }, [toolResults, message.tool_results, segments])

  // Failed steps a later call to the same tool fixed, shown as retried.
  const recoveredIds = useMemo(
    () => recoveredCallIds(
      (segments ?? []).flatMap(seg => (seg.kind === 'tool_call' ? [seg.call.tool_call_id] : [])),
      resultMap,
    ),
    [segments, resultMap],
  )

  // Active call IDs (no result yet)
  const activeCallIds = useMemo(() => {
    const ids = new Set<string>()
    for (const c of (activeToolCalls || [])) ids.add(c.tool_call_id)
    return ids
  }, [activeToolCalls])

  // Duplicate confirmation cards to suppress. A model may call the same write
  // tool more than once in a single turn (e.g. a preview followed by a
  // self-confirm the gate downgrades to another preview), which would render
  // two identical "Confirm / Cancel" cards for one action. Keep only the first
  // occurrence of each awaiting-confirmation action within this message.
  const suppressedConfirmCallIds = useMemo(() => {
    // Each hidden duplicate maps to the card that is kept in its place. The
    // first copy is kept: it is the call id the confirm gate keeps armed.
    const suppressed = new Map<string, string>()
    if (!segments) return suppressed
    const seen = new Map<string, string>()
    for (const seg of segments) {
      if (seg.kind !== 'tool_call') continue
      const content = resultMap.get(seg.call.tool_call_id)?.content as
        | Record<string, unknown>
        | undefined
      if (!content || content.needs_confirmation !== true) continue
      // The server's fingerprint of the action when it sends one: two cards
      // for the same action can differ in wording (e.g. which inbox items
      // were left out) yet approve exactly the same write.
      const key = typeof content.approval_key === 'string' && content.approval_key
        ? `${seg.call.tool_name}|${content.approval_key}`
        : `${seg.call.tool_name}|${String(content.preview ?? '')}|${JSON.stringify(content.automation_settings ?? null)}`
      const kept = seen.get(key)
      if (kept) suppressed.set(seg.call.tool_call_id, kept)
      else seen.set(key, seg.call.tool_call_id)
    }
    return suppressed
  }, [segments, resultMap])

  // Approval cards a later call to the same tool replaced. A kept card counts
  // as proposed where its latest duplicate was: in pdf → docx → pdf the .docx
  // revision is replaced and the .pdf card stays live. Counting the kept card
  // only at its first position retired it and left the .docx card approvable.
  const supersededIds = useMemo(() => {
    const order: string[] = []
    for (const seg of segments ?? []) {
      if (seg.kind !== 'tool_call') continue
      const id = suppressedConfirmCallIds.get(seg.call.tool_call_id) ?? seg.call.tool_call_id
      const at = order.indexOf(id)
      if (at >= 0) order.splice(at, 1)
      order.push(id)
    }
    return supersededCallIds(order, resultMap)
  }, [segments, resultMap, suppressedConfirmCallIds])

  // Partition inline (no memo): cheap O(n) over a turn's segments and stays in
  // sync even if a streaming test appends to the segments array in place.
  const partitioned = segments && segments.length > 0
    ? partitionMessageSegments(segments, resultMap, recoveredIds, suppressedConfirmCallIds, {
        settled: !isStreamingProp && !isInterruptedAssistantMessage(message),
      })
    : null
  const workflowResultAlreadyShown = segments?.some(seg => seg.kind === 'tool_call' && seg.call.tool_name === 'run_workflow') ?? false

  const renderSegment = (seg: GroupedSegment, key: string | number) => {
    if (seg.kind === 'browser_group') {
      return (
        <BrowserRun
          key={seg.calls[0].tool_call_id}
          calls={seg.calls}
          results={resultMap}
          running={isStreamingProp || seg.calls.some(call => activeCallIds.has(call.tool_call_id))}
        />
      )
    }
    if (seg.kind === 'text') {
      const cleaned = seg.content.replace(THINK_BLOCK_RE, '').replace(THINK_TRAILING_RE, '')
      if (!cleaned.trim()) return null
      return (
        <CitedHtml
          key={key}
          html={renderMarkdown(cleaned)}
          sources={chipSources}
          checks={claimChecks}
          className="select-text chat-markdown"
          style={{ fontSize: 'var(--workspace-font-body)', lineHeight: 1.6 }}
        />
      )
    }
    if (seg.kind === 'queued_user') {
      // A message the user sent while this reply was running
      // (Phase 10) — render as a user-side chip in-position.
      return (
        <div key={key} className="my-2 flex justify-end">
          <div className="max-w-[80%] rounded-lg bg-gray-100 border border-gray-200 px-3 py-1.5 text-sm text-gray-800">
            {seg.content}
          </div>
        </div>
      )
    }
    if (seg.kind === 'tool_call') {
      const result = resultMap.get(seg.call.tool_call_id)
      const isActive = !result && (isStreamingProp || activeCallIds.has(seg.call.tool_call_id))
      return (
        <div key={seg.call.tool_call_id} style={{ margin: "var(--workspace-space-4) 0" }}>
          <ToolStatusLine
            names={exportNames}
            call={seg.call}
            result={result}
            isActive={isActive}
            onConfirm={onSendMessage}
            approvalHistory={approvalHistory?.[seg.call.tool_call_id]}
            recovered={recoveredIds.has(seg.call.tool_call_id)}
            superseded={supersededIds.has(seg.call.tool_call_id)}
            workflowResultAlreadyShown={workflowResultAlreadyShown}
          />
        </div>
      )
    }
    return null
  }

  const unlistedActiveCalls = activeToolCalls?.filter(
    c => !(segments ?? []).some(s => s.kind === 'tool_call' && s.call.tool_call_id === c.tool_call_id),
  ) ?? []

  const lookupSummary = partitioned && partitioned.lookupReceipts.length > 0
    ? summarizeLookupReceipts(partitioned.lookupReceipts, resultMap, recoveredIds)
    : ''

  const renderLookupGroup = () => {
    if (!partitioned || partitioned.lookupReceipts.length === 0) return null
    return (
      <details className="agent-tool-group">
        <summary>
          <BookOpen size={14} className="agent-tool-group-icon" aria-hidden="true" />
          <span className="agent-tool-group-label">{lookupSummary}</span>
          <ChevronRight size={14} className="agent-tool-group-chevron" aria-hidden="true" />
        </summary>
        <div className="agent-tool-group-body">
          {partitioned.lookupReceipts.map(call => (
            <ToolStatusLine
              key={call.tool_call_id}
              names={exportNames}
              call={call}
              result={resultMap.get(call.tool_call_id)}
              isActive={false}
              onConfirm={onSendMessage}
              approvalHistory={approvalHistory?.[call.tool_call_id]}
              recovered={recoveredIds.has(call.tool_call_id)}
              superseded={supersededIds.has(call.tool_call_id)}
              workflowResultAlreadyShown={workflowResultAlreadyShown}
            />
          ))}
        </div>
      </details>
    )
  }

  return (
    <div
      className={isUser ? 'chat-user-message' : Array.from(resultMap.values()).some(result => result.tool_name.includes('certification')) ? 'cert-chat-message' : undefined}
      style={{
        padding: 15,
        paddingRight: isUser ? 52 : undefined,
        marginBottom: isUser ? 10 : 15,
        color: isUser ? 'white' : 'black',
        backgroundColor: isUser ? 'var(--color-panel-dark)' : '#00000008',
        borderLeft: isUser ? '7px solid var(--highlight-color, #f1b300)' : 'none',
        borderRadius: 'var(--ui-radius, 12px)',
      }}
    >
      {isUser ? (
        <div className="whitespace-pre-wrap break-words text-sm leading-relaxed select-text">
          {message.content}
        </div>
      ) : (
        <>
          {/* Collapsible thinking trace */}
          {hasThinking && (
            <ThinkingTrace
              text={thinkingText}
              duration={duration}
              status={isStreamingProp && !isPagePreparation(activity) && !activeToolCalls?.length && activity?.phase !== 'writing' && activity?.phase !== 'checking' && (activity || duration == null)
                ? activityLabel(activity, [], exportNames || {}, compactionStatus)
                : undefined}
            />
          )}

          {/* Interleaved segment rendering (streaming + persisted).
              While waiting for prose, completed lookups stay collapsed into one
              compact row above active tools so running calls never jump above
              finished work. Once the answer arrives, prose and its notices /
              sources lead, with completed receipts tucked neatly underneath. */}
          {partitioned ? (
            <div ref={contentRef} onClick={handleActionClick}>
              {!partitioned.hasText && renderLookupGroup()}
              {!partitioned.hasText && partitioned.foregroundReceipts.map((seg, i) => renderSegment(seg, `fg-pre-${i}`))}
              {partitioned.primary.map((seg, i) => renderSegment(seg, `primary-${i}`))}
              {unlistedActiveCalls.map(c => (
                <div key={c.tool_call_id} style={{ margin: "var(--workspace-space-4) 0" }}>
                  <ToolStatusLine names={exportNames} call={c} isActive />
                </div>
              ))}
            </div>
          ) : (
            /* Fallback: no segments (e.g. history loaded from backend) */
            message.content ? (
              <div ref={contentRef} onClick={handleActionClick}>
                <CitedHtml
                  html={renderedHtml!}
                  sources={chipSources}
                  checks={claimChecks}
                  className="select-text chat-markdown"
                  style={{ fontSize: 'var(--workspace-font-body)', lineHeight: 1.6 }}
                />
              </div>
            ) : null
          )}

          {/* Support ticket: correct sums and percentages from a budget table
              were flagged as "general knowledge". A calculated figure is
              labelled as one, with the formula that produced it. */}
          {message.calculated_figures && message.calculated_figures.length > 0 && (
            <details
              className="chat-calculated-figures"
              style={{
                marginTop: 8, padding: '6px 10px', backgroundColor: '#f1f5f9', borderRadius: 6,
                fontSize: 12, lineHeight: 1.5, color: '#334155',
              }}
            >
              <summary style={{ cursor: 'pointer' }}>
                Calculated from figures in the sources ({message.calculated_figures.length})
              </summary>
              <ul aria-label="Calculations" style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                {message.calculated_figures.map((c, i) => <li key={i}>{c.formula}</li>)}
              </ul>
            </details>
          )}

          {message.answer_check?.outcome === 'repaired' && (
            <div
              role="note"
              aria-label="Answer corrected after checking"
              style={{
                marginTop: 8, padding: '8px 10px', display: 'flex', gap: 8, alignItems: 'flex-start',
                backgroundColor: '#eff6ff', borderRadius: 6, fontSize: 12, lineHeight: 1.5, color: '#1e40af',
              }}
            >
              <Check aria-hidden style={{ width: 14, height: 14, flexShrink: 0, marginTop: 2, color: '#1d4ed8' }} />
              <span>
                {message.answer_check.kind === 'attached_documents'
                  ? 'Corrected after checking: a second reading of the attached documents found that the ' +
                    'answer gave a value they do not state for what was asked, and it was rewritten to say ' +
                    'what they do state.'
                  : 'Corrected after checking: a second reading of the retrieved passages found a sentence ' +
                    'that misstated them, and it was rewritten to say what the passages say.'}
              </span>
            </div>
          )}

          {message.unsupported_figures && message.unsupported_figures.length > 0 && (
            <div
              role="note"
              style={{
                marginTop: 8, padding: '8px 10px', display: 'flex', gap: 8, alignItems: 'flex-start',
                backgroundColor: '#fef3c7', borderRadius: 6, fontSize: 12, lineHeight: 1.5, color: '#92400e',
              }}
            >
              <AlertTriangle aria-hidden style={{ width: 14, height: 14, flexShrink: 0, marginTop: 2, color: '#b45309' }} />
              <span>
                Not in the retrieved sources: <strong>{message.unsupported_figures.join(', ')}</strong>.
                {' '}It may come from the model's general knowledge, which can be out of date.
                Check it against the source before relying on it. With a knowledge base, naming the
                section or document in your question usually retrieves the passage that states it.
              </span>
            </div>
          )}

          {message.unconfirmed_web_facts && message.unconfirmed_web_facts.length > 0 && (
            <div
              role="note"
              aria-label="Details not confirmed on a page"
              style={{
                marginTop: 8, padding: '8px 10px', display: 'flex', gap: 8, alignItems: 'flex-start',
                backgroundColor: '#fef3c7', borderRadius: 6, fontSize: 12, lineHeight: 1.5, color: '#92400e',
              }}
            >
              <AlertTriangle aria-hidden style={{ width: 14, height: 14, flexShrink: 0, marginTop: 2, color: '#b45309' }} />
              <span>
                Not confirmed on a page: <strong>{message.unconfirmed_web_facts.join(', ')}</strong>.
                {' '}This answer used web search results, which are short excerpts and can be out of
                date, and no page read for it states these details. Open the official source to check
                them, or ask the assistant to read that page.
              </span>
            </div>
          )}

          {message.silence_inferences && message.silence_inferences.length > 0 && (
            <div
              role="note"
              aria-label="Conclusion the sources don't support"
              style={{
                marginTop: 8, padding: '8px 10px', display: 'flex', gap: 8, alignItems: 'flex-start',
                backgroundColor: '#fef3c7', borderRadius: 6, fontSize: 12, lineHeight: 1.5, color: '#92400e',
              }}
            >
              <AlertTriangle aria-hidden style={{ width: 14, height: 14, flexShrink: 0, marginTop: 2, color: '#b45309' }} />
              <span>
                The sources don't say this either way:{' '}
                {message.silence_inferences.map((s, i) => <span key={i}>{i > 0 ? ' ' : ''}<q style={{ fontStyle: 'italic' }}>{s}</q></span>)}.
                {' '}A gap in the sources isn't a permission or a rule. Confirm with the sponsor or
                the governing guide before relying on it.
              </span>
            </div>
          )}

          {message.unsupported_citations && message.unsupported_citations.length > 0 && (
            <div
              role="note"
              style={{
                marginTop: 8, padding: '8px 10px', display: 'flex', gap: 8, alignItems: 'flex-start',
                backgroundColor: '#fef3c7', borderRadius: 6, fontSize: 12, lineHeight: 1.5, color: '#92400e',
              }}
            >
              <AlertTriangle aria-hidden style={{ width: 14, height: 14, flexShrink: 0, marginTop: 2, color: '#b45309' }} />
              <span>
                The retrieved text from <strong>{message.unsupported_citations.join(', ')}</strong> doesn't
                contain what this answer cites it for. That part likely comes from the model's general
                knowledge, not the knowledge base. Open the source to check it, and if it holds only a
                title or page navigation, re-add it with the full text.
              </span>
            </div>
          )}

          {message.citations && message.citations.length > 0 && (() => {
            const citations = message.citations
            const open = openCitation !== null ? citations[openCitation] : null
            // The passage itself when the answer carries it, else its opening.
            const openPassage = open?.content?.trim() || open?.content_preview?.trim() || ''
            // Only the snippets the answer cited are its sources. The rest
            // were retrieved and searched but not used — listing them as
            // sources made "the KB doesn't cover this" look sourced (support
            // ticket). They stay one click away for anyone checking.
            const indexed = citations.map((c, i) => ({ c, i }))
            const used = collapseCitationChips(indexed.filter(({ c }) => isUsedCitation(c)))
            const unused = collapseCitationChips(indexed.filter(({ c }) => !isUsedCitation(c)))
            const renderChip = (c: Citation, i: number, muted: boolean) => {
                    const base = sourceLine(c)
                    // With several knowledge bases attached, the filename
                    // alone doesn't say which one a claim came from.
                    const labelled = c.kb_title ? `${base} · ${semanticSourceTitle(c.kb_title)}` : base
                    // A page number the model wrote, not a retrieved passage:
                    // never dress it as a source unless the cited sentence
                    // was found on that page (#998).
                    const unverified = c.grounding === 'not_found' || c.grounding === 'unchecked'
                    const label = c.grounding === 'not_found' ? `${labelled} · passage not found`
                      : c.grounding === 'unchecked' ? `${labelled} · not checked` : labelled
                    const preview = c.content_preview || ''
                    const key = `${c.chunk_id ?? c.document_id ?? i}`
                    const chipBase = {
                      display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                      padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 500,
                      maxWidth: '100%', overflowWrap: 'anywhere', textAlign: 'left', borderRadius: 'var(--workspace-radius-large)', transition: 'all 0.15s',
                    } as const
                    // URL-backed KB source: link straight out to the origin.
                    if (c.url) {
                      return (
                        <a
                          key={key}
                          href={c.url}
                          target="_blank"
                          rel="noreferrer"
                          title={preview ? `${preview}\n\nOpens ${c.url}` : c.url}
                          style={{
                            ...chipBase,
                            backgroundColor: '#f3f4f6', color: '#374151',
                            border: "1px solid var(--workspace-border)",
                            cursor: 'pointer', textDecoration: 'none',
                          }}
                        >
                          {label}
                        </a>
                      )
                    }
                    const isOpen = openCitation === i
                    const menuOpen = citationMenu === i
                    // Only offer the chooser while there is somewhere to go:
                    // a source with no readable document behind it, or one
                    // already sitting in the viewer, goes straight to preview.
                    const offersOpen = !!c.document_uuid && c.document_uuid !== openDocumentUuid
                    const active = isOpen || menuOpen
                    return (
                      <span
                        key={`${c.chunk_id ?? c.document_id ?? i}`}
                        style={{ position: 'relative', display: 'inline-flex', maxWidth: '100%' }}
                      >
                        <button
                          type="button"
                          title={`${c.document_title}${preview ? `\n\n${preview}` : ''}`}
                          ref={node => { if (node) citationButtons.current.set(i, node); else citationButtons.current.delete(i) }}
                          aria-haspopup={offersOpen ? 'menu' : undefined}
                          aria-expanded={offersOpen ? menuOpen : isOpen}
                          onClick={() => offersOpen
                            ? setCitationMenu(menuOpen ? null : i)
                            : toggleCitationPreview(i)}
                          style={{
                            display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                            padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 500,
                            backgroundColor: unverified ? '#fffbeb' : active ? '#e0e7ff' : muted ? '#ffffff' : '#f3f4f6',
                            color: unverified ? '#92400e' : active ? '#3730a3' : muted ? '#6b7280' : '#374151',
                            border: unverified
                              ? `1px dashed ${active ? '#b45309' : '#d97706'}`
                              : `1px ${muted && !active ? 'dashed' : 'solid'} ${active ? '#c7d2fe' : muted ? '#d1d5db' : '#e5e7eb'}`,
                            borderRadius: 'var(--workspace-radius-large)', overflowWrap: 'anywhere', textAlign: 'left',
                            cursor: 'pointer', transition: 'all 0.15s',
                          }}
                        >
                          {label}
                        </button>
                        {menuOpen && (
                          <div
                            role="menu"
                            onKeyDown={event => {
                              const entries = [...event.currentTarget.querySelectorAll<HTMLElement>('[role=menuitem]')]
                              const index = entries.indexOf(document.activeElement as HTMLElement)
                              if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
                                event.preventDefault()
                                const next = event.key === 'Home' ? 0 : event.key === 'End' ? entries.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + entries.length) % entries.length
                                entries[next]?.focus()
                              } else if (event.key === 'Tab') setCitationMenu(null)
                            }}
                            ref={menuRef}
                            aria-label={`Source: ${label}`}
                            style={{
                              position: 'absolute', top: 'calc(100% + 4px)',
                              ...(menuAlign === 'right' ? { right: 0 } : { left: 0 }),
                              zIndex: 30, minWidth: 150, padding: 'var(--workspace-space-4)',
                              backgroundColor: '#fff', border: "1px solid var(--workspace-border)",
                              borderRadius: 'var(--workspace-radius-medium)', boxShadow: '0 4px 12px rgba(0,0,0,0.12)',
                            }}
                          >
                            <CitationMenuItem
                              icon={<Eye size={12} />}
                              label="Preview"
                              onClick={() => showCitationPreview(i)}
                            />
                            <CitationMenuItem
                              icon={<FileText size={12} />}
                              label={c.sheet ? `Open sheet ${c.sheet}` : typeof c.page === 'number' ? `Open at ${formatPageLocator(c.page, c.page_approximate, c.page_end)}` : 'Open document'}
                              onClick={() => openCitedDocument(c)}
                            />
                          </div>
                        )}
                      </span>
                    )
            }
            // Keep warnings in view even when a long list of references is folded.
            const foldedUsed = used.filter(({ c }, index) =>
              index < VISIBLE_SOURCES_LIMIT || c.grounding === 'not_found' || c.grounding === 'unchecked')
            const visibleUsed = showAllSources ? used : foldedUsed
            const hiddenUsedCount = used.length - foldedUsed.length
            return (
              <div style={{ marginTop: 'var(--workspace-space-8)' }} ref={citationsRef}>
                {used.length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-6)' }}>
                    <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#6b7280', alignSelf: 'center', marginRight: 'var(--workspace-space-2)' }}>
                      Sources:
                    </span>
                    {visibleUsed.map(({ c, i }) => renderChip(c, i, false))}
                    {hiddenUsedCount > 0 && (
                      <button
                        type="button"
                        aria-expanded={showAllSources}
                        onClick={() => {
                          setShowAllSources(v => !v)
                          setCitationMenu(null)
                          setOpenCitation(null)
                        }}
                        style={{
                          display: 'inline-flex', alignItems: 'center', gap: 2,
                          padding: "var(--workspace-space-6) var(--workspace-space-12)",
                          fontSize: 'var(--workspace-font-meta)', fontWeight: 500, color: '#4b5563',
                          backgroundColor: '#ffffff', border: '1px solid #d1d5db',
                          borderRadius: 'var(--workspace-radius-large)', cursor: 'pointer',
                        }}
                      >
                        {showAllSources ? 'Show fewer sources' : `Show ${hiddenUsedCount} more source${hiddenUsedCount === 1 ? '' : 's'}`}
                      </button>
                    )}
                  </div>
                )}
                {unused.length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-6)', marginTop: used.length ? 'var(--workspace-space-6)' : 0 }}>
                    <button
                      type="button"
                      aria-expanded={showUnusedSources}
                      onClick={() => setShowUnusedSources(v => !v)}
                      style={{
                        display: 'inline-flex', alignItems: 'center', gap: 2,
                        padding: 0, fontSize: 'var(--workspace-font-meta)', color: '#6b7280',
                        background: 'none', border: 'none', cursor: 'pointer',
                      }}
                    >
                      <ChevronRight
                        size={12}
                        style={{ transform: showUnusedSources ? 'rotate(90deg)' : undefined, transition: 'transform 0.15s' }}
                      />
                      Searched but not used ({unused.length})
                    </button>
                    {showUnusedSources && unused.map(({ c, i }) => renderChip(c, i, true))}
                  </div>
                )}
                {open && (
                  <div style={{
                    marginTop: 'var(--workspace-space-6)', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', lineHeight: 1.5,
                    color: '#374151', backgroundColor: '#f9fafb',
                    border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)',
                    whiteSpace: 'pre-wrap' as const,
                  }}>
                    <div style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: '#6b7280', marginBottom: 'var(--workspace-space-4)' }}>
                      {sourceLine(open, true)}
                    </div>
                    {open.attribution === 'content' && (
                      <p role="note" style={{ margin: '0 0 var(--workspace-space-6)', color: '#526071' }}>
                        The assistant gave this page number without naming a file. It is shown here because this is the only attached document whose page supports what the assistant said.
                      </p>
                    )}
                    {(open.grounding === 'not_found' || open.grounding === 'unchecked') && (
                      <p role="note" style={{ margin: '0 0 var(--workspace-space-6)', color: '#92400e', fontWeight: 500 }}>
                        {open.grounding === 'not_found'
                          ? 'The assistant cited this page, but what it said was not found there. Check the page before relying on it. Shown below is the top of the page, not a supporting passage.'
                          : 'The assistant cited this page without a figure, date, quote or wording that could be checked against it. Shown below is the top of the page, not a supporting passage.'}
                      </p>
                    )}
                    {openPassage
                      ? <div role="region" aria-label="Source passage" tabIndex={0} style={PASSAGE_SCROLL_STYLE}>{openPassage}</div>
                      : 'No preview was saved for this source.'}
                    {!open.document_uuid && !open.url && <p style={{ marginTop: 'var(--workspace-space-8)' }}>The original document is not linked to this citation. Ask the source owner for the file, or check the knowledge base’s Sources list.</p>}
                    {open.source_reference && (
                      <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#6b7280', marginTop: 'var(--workspace-space-6)' }}>
                        Source: {open.source_reference}
                      </div>
                    )}
                    {/* document_id is the KB source id, not a file: opening it 404s
                        as "Source unavailable". document_uuid is the readable file. */}
                    {open.document_uuid && (
                      <button
                        type="button"
                        onClick={() => openCitedDocument(open)}
                        style={{
                          display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                          marginTop: 'var(--workspace-space-8)', padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600,
                          fontFamily: 'inherit', backgroundColor: '#fff', color: '#374151',
                          border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
                        }}
                      >
                        Open the source
                      </button>
                    )}
                  </div>
                )}
              </div>
            )
          })()}

          {/* Completed supporting receipts sit below the answer and its sources
              so tool cards never wedge between the answer and its warnings or
              citations. */}
          {partitioned && partitioned.hasText && (partitioned.foregroundReceipts.length > 0 || partitioned.lookupReceipts.length > 0) && (
            <div style={{ marginTop: 'var(--workspace-space-8)' }} onClick={handleActionClick}>
              {partitioned.foregroundReceipts.map((seg, i) => renderSegment(seg, `fg-post-${i}`))}
              {renderLookupGroup()}
            </div>
          )}

          {!partitioned && (() => {
            const calls = activeToolCalls || message.tool_calls || []
            const results = toolResults || message.tool_results || []
            if (calls.length === 0 && results.length === 0) return null
            return (
              <div style={{ marginTop: 'var(--workspace-space-8)' }}>
                <ToolCallDisplay
                  names={exportNames}
                  toolCalls={calls}
                  toolResults={results}
                  isStreaming={isStreamingProp}
                  onConfirm={onSendMessage}
                  approvalHistory={approvalHistory}
                />
              </div>
            )
          })()}

          {message.interruption && <p role="status" style={{ marginTop: 'var(--workspace-space-12)', padding: "var(--workspace-space-12) var(--workspace-space-12)", background: '#fff8e6', border: '1px solid #ead4a0', borderRadius: 'var(--workspace-radius-medium)', fontSize: 'var(--workspace-font-control)', color: '#785411', lineHeight: 1.5 }}>
            {message.interruption === 'stopped' ? 'Response stopped.' : 'Connection interrupted.'} Partial output is preserved. An action already started may still finish; check its result before retrying.
          </p>}

        </>
      )}
      {!isStreamingProp && <div className={isUser ? "chat-user-actions" : "mt-3 flex justify-end border-t border-current/10 pt-2"}>
        <ChatExportActions messages={[{ ...message, segments: segments || undefined }]} names={exportNames} artifactSource={artifactSource} />
      </div>}
    </div>
  )
}
