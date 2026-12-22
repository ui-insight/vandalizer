import { useState, useRef, useEffect, useLayoutEffect, useCallback, useId, type KeyboardEvent, type ReactNode } from 'react'
import { FocusTrap } from '../shared/PanelFocusTrap'
import { ArrowUp, Square, X, Plus, FolderOpen, Globe, BookOpen, ChevronDown, Ellipsis, SquarePen, Paperclip, Search, Workflow, Table2, LayoutTemplate } from 'lucide-react'
import { getModels } from '../../api/config'
import type { ModelInfo } from '../../types/workflow'
import { ModelEffortPicker } from '../ModelEffortPicker'
import { useBranding } from '../../contexts/BrandingContext'
import { useUploadPolicy } from '../../hooks/useUploadPolicy'
import type { IdeaSource } from './ideaPool'
import './chat-composer.css'

export interface DraftInsertion {
  id: number
  text: string
  replace?: boolean
  source?: IdeaSource
}

interface Props {
  initialDraft?: string
  initialSource?: IdeaSource
  draftInsertion?: DraftInsertion
  documentCount?: number
  singleDocument?: boolean
  /** Optional override when non-document sources (links/folders) are attached without documents. */
  sourcePlaceholder?: string
  /** An attached folder counts as files: its document count is not known
   *  here, and the model reads every document in it. */
  hasFolders?: boolean
  hasKnowledge?: boolean
  onDraftChange?: (draft: string) => void
  onSourceNeedChange?: (needsSource: boolean) => void
  onSourceChange?: (source: IdeaSource | undefined) => void
  onSend: (message: string) => void | Promise<void>
  onAttachFile?: (files: File[]) => void
  onAddExistingFiles?: () => void
  onAttachLink?: (url: string) => void
  // Opens the knowledge base screen so the user can pick a KB to chat with.
  onAddKnowledge?: () => void
  disabled?: boolean
  sendDisabled?: boolean
  isStreaming?: boolean
  onStop?: () => void
  selectedModel?: string
  onModelChange?: (model: string) => void
  onModelsLoaded?: (models: ModelInfo[]) => void
  exportActions?: ReactNode
  /** Starts a fresh conversation; shown once this one has messages. */
  onNewChat?: () => void
  hasMessages?: boolean
  hasDocuments?: boolean
  contextMeter?: ReactNode
  /** Shows the context meter beside the model once the conversation is filling up; before that it sits in the More menu. */
  contextNearLimit?: boolean
  /** Marks the More button when something in its menu is waiting on the person. */
  moreAttention?: boolean
  memoryControl?: ReactNode
  /** The chat's Activity button (approvals and what they did). */
  activityControl?: ReactNode
  // Bumped by the workspace to pull focus into the composer (e.g. the file
  // browser's "Ask about folder" action).
  focusSignal?: number
}

const MIN_COMPOSER_TEXT_HEIGHT = 24

// Requests the + menu can start. Text in (parentheses) is for the person to fill in.
const STARTERS = [
  { name: 'Search the web', description: 'Find current information, with links', icon: Search, prompt: 'Search the web for (your topic) and summarize what you find, with links.' },
  { name: 'Build a workflow', description: 'Turn a recurring task into steps', icon: Workflow, prompt: 'Help me turn a recurring task into a workflow. Ask me what goes in, what should come out and who reviews it, then build it.' },
  { name: 'Create an extraction', description: 'Capture the same fields from every file', icon: Table2, prompt: 'Create an extraction set from the document I attach: propose the fields worth capturing, show me the values you found, and save it so I can reuse it on similar documents.' },
  { name: 'Create a page', description: 'A summary, checklist or timeline to share', icon: LayoutTemplate, prompt: 'Create a page that (describe what it should show), laid out to share with the team.' },
]

export function ChatInput({
  onSend, onAttachFile, onAddExistingFiles, onAttachLink, onAddKnowledge, disabled, sendDisabled,
  isStreaming, onStop,
  selectedModel, onModelChange, onModelsLoaded, exportActions, onNewChat, hasMessages, hasDocuments,
  contextMeter, contextNearLimit, moreAttention, memoryControl, activityControl, focusSignal, initialDraft = '', initialSource, onDraftChange, onSourceNeedChange, onSourceChange, draftInsertion, documentCount = 0, singleDocument, sourcePlaceholder, hasFolders = false, hasKnowledge,
}: Props) {
  const branding = useBranding()
  const uploadPolicy = useUploadPolicy()
  const [message, setMessage] = useState(initialDraft)
  const messageRef = useRef(message)
  const [source, setSource] = useState<IdeaSource | undefined>(initialSource)
  const required = source === 'pair' ? 2 : 1
  const needsSource = !!source && (source === 'knowledge' ? !hasKnowledge : !hasFolders && documentCount < required)
  const sourceNeed = source === 'knowledge' ? 'Choose a knowledge base to continue'
    : required === 2 ? `Select at least two files · ${documentCount} selected` : 'Add a document to continue'
  const updateMessage = (value: string) => {
    const empty = !value.trim()
    if (empty) setSource(undefined)
    messageRef.current = value
    setMessage(value)
    onDraftChange?.(value)
    if (empty) sourceChangeRef.current?.(undefined)
  }
  const [showAddMenu, setShowAddMenu] = useState(false)
  // Adds a starter request after whatever is already drafted, and waits for Send.
  const startRequest = (prompt: string) => {
    updateMessage([messageRef.current, prompt].filter(Boolean).join('\n\n'))
    textareaRef.current?.focus()
  }
  const [showLinkInput, setShowLinkInput] = useState(false)
  const [linkUrl, setLinkUrl] = useState('')
  const [showModelMenu, setShowModelMenu] = useState(false)
  const [showMore, setShowMore] = useState(false)
  // One line while the draft fits beside the controls; once it wraps, the
  // controls move to their own row and stay there until the draft is cleared,
  // so the box does not flip back and forth as the text reflows.
  const [multiline, setMultiline] = useState(false)
  const [models, setModels] = useState<ModelInfo[]>([])
  const [modelError, setModelError] = useState(false)
  const [modelsLoading, setModelsLoading] = useState(true)
  const [sendError, setSendError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const sending = useRef(false)
  const modelRequest = useRef(0)
  const helpId = useId()
  const onModelsLoadedRef = useRef(onModelsLoaded)
  onModelsLoadedRef.current = onModelsLoaded
  const sourceRef = useRef<HTMLDivElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const addMenuRef = useRef<HTMLDivElement>(null)
  const moreRef = useRef<HTMLDivElement>(null)
  const modelMenuRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const draftChangeRef = useRef(onDraftChange)
  draftChangeRef.current = onDraftChange
  const sourceNeedChangeRef = useRef(onSourceNeedChange)
  sourceNeedChangeRef.current = onSourceNeedChange
  const sourceChangeRef = useRef(onSourceChange)
  sourceChangeRef.current = onSourceChange
  const insertedDraft = useRef<number | null>(null)

  useLayoutEffect(() => {
    sourceNeedChangeRef.current?.(needsSource)
  }, [needsSource])

  useLayoutEffect(() => {
    if (!draftInsertion || insertedDraft.current === draftInsertion.id) return
    insertedDraft.current = draftInsertion.id
    setSource(draftInsertion.source)
    sourceChangeRef.current?.(draftInsertion.source)
    const next = draftInsertion.replace ? draftInsertion.text : [messageRef.current, draftInsertion.text].filter(Boolean).join('\n\n')
    messageRef.current = next
    setMessage(next)
    draftChangeRef.current?.(next)
    if (next) {
      textareaRef.current?.focus()
      // The request may have been chosen far up the page: bring the composer
      // into view so it is clear where it went.
      textareaRef.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
    }
  }, [draftInsertion])

  // The source controls mount above the textarea, outside its focus target.
  useEffect(() => {
    if (needsSource) sourceRef.current?.scrollIntoView?.({ block: 'nearest' })
  }, [needsSource, draftInsertion])

  // Auto-grow the textarea to fit its content, capped by max-height (CSS).
  useEffect(() => {
    const ta = textareaRef.current
    if (!ta) return
    ta.style.height = 'auto'
    // A zero scrollHeight can occur briefly while the workspace is laying out
    // (and in a few browser/zoom combinations). Never let that collapse the
    // empty composer and hide its placeholder.
    ta.style.height = `${Math.max(ta.scrollHeight, MIN_COMPOSER_TEXT_HEIGHT)}px`
    if (!message) setMultiline(false)
    else if (message.includes('\n') || ta.scrollHeight > MIN_COMPOSER_TEXT_HEIGHT * 1.5) setMultiline(true)
    // Re-measured when the layout changes too: the text is wider once the controls move below it.
  }, [message, multiline])

  // Pull focus into the composer when the workspace requests it. Guard on the
  // initial 0 so the chat doesn't grab focus on first mount.
  useEffect(() => {
    if (focusSignal) textareaRef.current?.focus()
  }, [focusSignal])

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      const target = e.target as Node
      if (addMenuRef.current && !addMenuRef.current.contains(target)) setShowAddMenu(false)
      if (moreRef.current && !moreRef.current.contains(target)) setShowMore(false)
    }
    // Use 'click' instead of 'mousedown' so the handler fires AFTER React
    // onClick on dropdown items, avoiding event-ordering conflicts.
    document.addEventListener('click', handler)
    return () => document.removeEventListener('click', handler)
  }, [])

  const loadModels = useCallback(async () => {
    const request = ++modelRequest.current
    setModelsLoading(true)
    setModelError(false)
    try {
      const result = await getModels()
      if (request !== modelRequest.current) return
      setModels(result)
      onModelsLoadedRef.current?.(result)
    } catch {
      if (request === modelRequest.current) setModelError(true)
    } finally {
      if (request === modelRequest.current) setModelsLoading(false)
    }
  }, [])
  const cancelModelRead = useCallback(() => { modelRequest.current++ }, [])
  useEffect(() => { void loadModels(); return cancelModelRead }, [loadModels, cancelModelRead])

  const handleSend = async () => {
    const trimmed = message.trim()
    if (!trimmed || needsSource || disabled || sendDisabled || sending.current) return
    sending.current = true
    setSubmitting(true)
    setSendError(null)
    try {
      await onSend(trimmed)
      // A new draft typed during submission belongs to the next message.
      if (messageRef.current === message) updateMessage('')
    } catch (reason) {
      setSendError(reason instanceof Error ? reason.message : 'Could not send.')
    } finally {
      sending.current = false
      setSubmitting(false)
    }
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      handleSend()
    }
  }

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || [])
    if (files.length > 0) onAttachFile?.(files)
    e.target.value = ''
  }

  const handleLinkSubmit = () => {
    if (linkUrl.trim()) {
      onAttachLink?.(linkUrl.trim())
      setLinkUrl('')
      setShowLinkInput(false)
    }
  }

  // Deduplicate models by tag
  const uniqueModels = models.filter((m, i, arr) => arr.findIndex(x => x.tag === m.tag) === i)

  const displayModel = selectedModel
    ? (uniqueModels.find(m => m.tag === selectedModel)?.tag || selectedModel)
    : null

  return (
    <div
      className="chat-composer shrink-0 px-[15px] py-[10px] bg-white"
      style={{ boxShadow: '0 0px 23px -8px rgb(211, 211, 211)', zIndex: 500 }}
    >
      {/* Always mounted so screen readers announce the requirement when it appears. */}
      <span className="sr-only" role="status" aria-live="polite">{needsSource ? sourceNeed : ''}</span>
      {needsSource && <div ref={sourceRef} className="idea-source">
        <strong aria-hidden="true">{sourceNeed}</strong>
        {source === 'knowledge'
          ? <button type="button" onClick={onAddKnowledge}>Choose knowledge base</button>
          : <>
            <button type="button" onClick={onAddExistingFiles}>My files</button>
            <button type="button" onClick={() => fileInputRef.current?.click()}>Upload</button>
          </>}
        <button type="button" className="idea-detach" onClick={() => {
          setSource(undefined)
          sourceChangeRef.current?.(undefined)
          textareaRef.current?.focus()
        }}>Edit as plain message</button>
      </div>}
      {/* Link input row */}
      {showLinkInput && (
        <div className="mb-3 flex gap-2">
          <input
            type="url"
            value={linkUrl}
            onChange={(e) => setLinkUrl(e.target.value)}
            placeholder="Enter URL..."
            aria-label="Enter URL"
            className="flex-1 rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-highlight focus:outline-none focus:ring-2 focus:ring-highlight-on-light"
            onKeyDown={(e) => e.key === 'Enter' && handleLinkSubmit()}
          />
          <button
            onClick={handleLinkSubmit}
            className="rounded-[var(--ui-radius)] bg-highlight px-3 py-1.5 text-sm text-highlight-text font-bold hover:brightness-90"
          >
            Add
          </button>
          <button
            onClick={() => setShowLinkInput(false)}
            className="rounded-md px-3 py-1.5 text-sm text-gray-500 hover:text-gray-700"
          >
            Cancel
          </button>
        </div>
      )}

      {submitting && isStreaming && <p role="status" className="mb-2 text-sm text-gray-700">Queueing message…</p>}
      {sendError && <p role="alert" className="mb-2 text-sm text-red-800">{sendError} Your draft is kept; try again.</p>}
      <p id={helpId} className="sr-only">{isStreaming ? 'Enter queues your message for the current conversation.' : 'Enter sends your message.'} Shift+Enter adds a new line.</p>
      {/* Ask question container: one line until the draft wraps, then the controls sit below it. */}
      <div className="chat-composer-editor focus-within:ring-2 focus-within:ring-highlight-on-light" data-multiline={multiline || undefined}>
        {/* Add a source */}
        <div ref={addMenuRef} className="chat-composer-add relative">
          <button
            type="button"
            onClick={() => setShowAddMenu(!showAddMenu)}
            aria-expanded={showAddMenu}
            aria-haspopup="menu"
            aria-label="Add a source to this conversation: a document, a website or a knowledge base"
            title="Add a source: a document, a website or a knowledge base"
            className="chat-composer-tool chat-composer-icon"
          >
            <Plus aria-hidden="true" />
          </button>

          {showAddMenu && (
            <div
              role="menu"
              className="chat-add-menu"
              onKeyDown={(e) => {
                if (e.key === 'Escape') setShowAddMenu(false)
              }}
            >
              <button type="button" role="menuitem" onClick={() => { fileInputRef.current?.click(); setShowAddMenu(false) }}>
                <Paperclip aria-hidden="true" /><strong>Upload files</strong><span>From your computer</span>
              </button>
              {onAddExistingFiles && <button type="button" role="menuitem" onClick={() => { onAddExistingFiles(); setShowAddMenu(false) }}>
                <FolderOpen aria-hidden="true" /><strong>Add from my files</strong><span>Browse files already in {branding.appName}</span>
              </button>}
              <button type="button" role="menuitem" onClick={() => { setShowLinkInput(true); setShowAddMenu(false) }}>
                <Globe aria-hidden="true" /><strong>Add a website</strong><span>Paste a link to read</span>
              </button>
              {onAddKnowledge && <button type="button" role="menuitem" onClick={() => { onAddKnowledge(); setShowAddMenu(false) }}>
                <BookOpen aria-hidden="true" /><strong>Add a knowledge base</strong><span>Ask a collection, with references</span>
              </button>}
              <div role="separator" />
              {/* Things chat can do. Each puts an editable request in the draft; nothing is sent. */}
              {STARTERS.map(starter => <button type="button" role="menuitem" key={starter.name} onClick={() => { startRequest(starter.prompt); setShowAddMenu(false) }}>
                <starter.icon aria-hidden="true" /><strong>{starter.name}</strong><span>{starter.description}</span>
              </button>)}
              <p>Uploads: {uploadPolicy.description}</p>
            </div>
          )}
          <input
            ref={fileInputRef}
            type="file"
            multiple
            aria-label="Attach files"
            accept={uploadPolicy.accept}
            className="hidden"
            onChange={handleFileChange}
          />
        </div>

        {/* Text input area */}
        <div className="chat-composer-text cursor-text" onClick={() => textareaRef.current?.focus()}>
          <textarea
            ref={textareaRef}
            value={message}
            onChange={(e) => updateMessage(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              hasDocuments
                ? sourcePlaceholder ?? ((singleDocument ?? (documentCount === 1 && !hasFolders))
                  ? 'Ask about this document…'
                  : 'Ask about these documents…')
                : `Ask ${branding.appName}…`
            }
            aria-label="Message input"
            aria-describedby={helpId}
            rows={1}
            wrap="soft"
            className="block min-w-0 w-full resize-none overflow-x-hidden overflow-y-auto border-0 bg-transparent text-base font-medium caret-highlight placeholder:text-[#626a75] placeholder:font-medium focus:outline-none focus-visible:outline-none"
            style={{ fontSize: 'var(--workspace-font-card-title)', lineHeight: 1.5, minHeight: `${MIN_COMPOSER_TEXT_HEIGHT}px`, maxHeight: '25vh' }}
            disabled={disabled}
          />
        </div>

        <div className="chat-composer-actions">
          {contextNearLimit && contextMeter}

          {/* Model selector */}
          {onModelChange && (
            <div ref={modelMenuRef} className="chat-model-control relative">
              <button
                type="button"
                onClick={() => setShowModelMenu(!showModelMenu)}
                aria-expanded={showModelMenu}
                aria-haspopup="dialog"
                aria-label={`Choose chat model: ${displayModel || 'default'}`}
                className="chat-composer-tool chat-composer-model min-w-0"
              >
                <span className="chat-model-name truncate max-w-[28vw] sm:max-w-[160px]">{displayModel || 'Model'}</span>
                <ChevronDown aria-hidden="true" />
              </button>

              {showModelMenu && (
                <div className="fixed inset-0 z-[1000] flex items-center justify-center bg-black/20 p-4" onClick={e => { if (e.target === e.currentTarget) setShowModelMenu(false) }}>
                  <FocusTrap focusTrapOptions={{ escapeDeactivates: false, allowOutsideClick: true, tabbableOptions: { displayCheck: 'none' } }}>
                    <div role="dialog" aria-modal="true" aria-label="Choose chat model" className="w-full max-w-md overflow-y-auto rounded-xl border border-gray-300 bg-white p-3 shadow-xl" style={{ maxHeight: 'calc(100dvh - 32px)' }} onKeyDown={e => { if (e.key === 'Escape') { e.stopPropagation(); setShowModelMenu(false) } }}>
                      <div className="mb-2 flex items-center justify-between gap-3"><h2 className="text-base font-semibold text-gray-900">Choose chat model</h2><button type="button" aria-label="Close model picker" className="rounded p-2 text-gray-700" onClick={() => setShowModelMenu(false)}><X size={18} /></button></div>
                      <p className="mb-2 text-sm text-gray-700">The model writes this conversation's answers. Faster models suit quick questions; stronger ones suit long documents and careful comparisons. External models send your text to an outside provider. Your choice applies to new messages.</p>
                      {modelsLoading ? <p role="status" className="p-3 text-sm text-gray-700">Loading models…</p>
                        : modelError ? <div role="alert" className="p-3 text-sm text-red-800">Could not load available models. <button type="button" className="underline" onClick={() => void loadModels()}>Retry models</button></div>
                        : uniqueModels.length === 0 ? <p className="p-3 text-sm text-gray-700">No models are currently available. Contact your administrator or <button type="button" className="underline" onClick={() => void loadModels()}>Refresh models</button>.</p>
                        : <ModelEffortPicker models={uniqueModels} selectedModel={selectedModel ?? ''} onChange={tag => { onModelChange(tag); setShowModelMenu(false) }} />}
                    </div>
                  </FocusTrap>
                </div>
              )}
            </div>
          )}

          {/* Everything that is not needed for every message. It stays mounted
              while closed so a dialog opened from it is not torn down. */}
          <div ref={moreRef} className="chat-composer-more relative">
            <button
              type="button"
              onClick={() => setShowMore(!showMore)}
              aria-expanded={showMore}
              aria-controls={`${helpId}-more`}
              aria-label={moreAttention ? 'More chat options. Something needs your attention.' : 'More chat options'}
              title="More: activity, memory, settings, copy and export"
              className="chat-composer-tool chat-composer-icon"
            >
              <Ellipsis aria-hidden="true" />
              {moreAttention && <span className="chat-composer-attention" aria-hidden="true" />}
            </button>
            <div
              id={`${helpId}-more`}
              role="group"
              aria-label="More chat options"
              hidden={!showMore}
              className="chat-composer-more-panel"
              onKeyDown={e => { if (e.key === 'Escape' && !(e.target as Element).closest('[role="dialog"]')) setShowMore(false) }}
            >
              {/* The rail's New chat is an unlabeled icon when the rail is
                  collapsed, so the chat offers its own (support ticket). */}
              {hasMessages && onNewChat && (
                <button
                  type="button"
                  onClick={() => { setShowMore(false); onNewChat() }}
                  title="Start a new conversation"
                  className="chat-composer-tool chat-composer-new-chat cursor-pointer"
                >
                  <SquarePen aria-hidden="true" />
                  New chat
                </button>
              )}
              {hasMessages && activityControl}
              {memoryControl}
              {hasMessages && exportActions}
              {!contextNearLimit && contextMeter && <div className="chat-composer-more-meter"><span>Context used</span>{contextMeter}</div>}
            </div>
          </div>

            {/* A queued message is also available to touch users while Stop stays reachable. */}
            {isStreaming && onStop && message.trim() && <button type="button" onClick={() => void handleSend()} disabled={disabled || sendDisabled || submitting} aria-label="Queue message" title="Queue message" className="shrink-0 rounded border border-gray-400 bg-white p-2 text-xs text-gray-800 disabled:opacity-50">Queue</button>}
          {/* Send / Stop button */}
          {isStreaming && onStop ? (
            <button
              type="button"
              onClick={onStop}
              aria-label="Stop response"
              title="Stop"
              className="chat-composer-send bg-highlight text-highlight-text"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
            </button>
          ) : (
            <button
              type="button"
              onClick={handleSend}
              disabled={!message.trim() || needsSource || disabled || sendDisabled || submitting}
              aria-label="Send message"
              className="chat-composer-send bg-highlight text-highlight-text disabled:cursor-not-allowed disabled:opacity-50"
            >
              <ArrowUp className="h-[18px] w-[18px]" strokeWidth={2.25} />
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
