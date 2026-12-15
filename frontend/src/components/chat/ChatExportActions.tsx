import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, Copy, Download, Mail } from 'lucide-react'
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import type { ChatMessage } from '../../types/chat'
import { exportChat } from '../../api/chat'
import { saveChatArtifact } from '../../api/artifacts'
import { conversationToCsv, conversationToText, copyMessages, exportMessages } from './conversationExport'
import { openPrintPage, readableMathMarkup } from '../../lib/printPage'
import { announceWorkspaceWrite } from '../../lib/chatWrites'
import { emailDraftFromReply, mailtoUrl, MAILTO_SAFE_LENGTH, openMailto } from '../../lib/emailChatReply'

function download(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

const formats = [ ['html', 'HTML transcript'], ['docx', 'Word (.docx)'], ['xlsx', 'Excel (.xlsx)'], ['pdf', 'PDF'], ['csv', 'CSV'], ['text', 'Text'], ['artifact', 'Save transcript as page'] ] as const

export function ChatExportActions({ messages, scope = 'message', names = {}, disabled = false, artifactSource }: {
  messages: ChatMessage[]
  scope?: 'message' | 'conversation'
  names?: Record<string, string>
  artifactSource?: { project_uuid?: string; conversation_uuid?: string }
  disabled?: boolean
}) {
  const canExport = scope === 'conversation' || messages.some(message => message.role !== 'user')
  const actionClass = scope === 'conversation'
    ? 'chat-composer-tool disabled:opacity-50'
    : 'rounded p-1.5 hover:bg-black/10 disabled:opacity-50'
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)
  const [error, setError] = useState('')
  const [emailNote, setEmailNote] = useState('')
  const [savedArtifact, setSavedArtifact] = useState<string | null>(null)
  const [reusedArtifact, setReusedArtifact] = useState(false)
  const artifactRequest = useRef<{ content: string; id: string } | null>(null)
  const button = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const [position, setPosition] = useState({ top: 0, left: 0 })
  const running = useRef(false)
  const close = () => { setOpen(false); button.current?.focus() }
  useLayoutEffect(() => {
    if (!open || !button.current || !menu.current) return
    const rect = button.current.getBoundingClientRect()
    const height = menu.current.offsetHeight
    const width = menu.current.offsetWidth
    setPosition({
      left: Math.max(8, Math.min(window.innerWidth - width - 8, rect.right - width)),
      top: rect.top >= height + 8 ? rect.top - height - 8 : Math.max(8, Math.min(rect.bottom + 8, window.innerHeight - height - 8)),
    })
    menu.current.querySelector('button')?.focus()
  }, [open])
  useEffect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => {
      if (!menu.current?.contains(event.target as Node) && !button.current?.contains(event.target as Node)) setOpen(false)
    }
    const dismiss = () => setOpen(false)
    document.addEventListener('pointerdown', outside)
    window.addEventListener('resize', dismiss)
    return () => { document.removeEventListener('pointerdown', outside); window.removeEventListener('resize', dismiss) }
  }, [open])
  const run = async (format: string) => {
    if (running.current || disabled) return
    running.current = true
    close()
    setBusy(true)
    setError('')
    try {
      if (format === 'artifact') {
        setSavedArtifact(null)
        setReusedArtifact(false)
        const normalized = exportMessages(messages, names)
        const content = JSON.stringify({ normalized, artifactSource })
        if (artifactRequest.current?.content !== content) artifactRequest.current = { content, id: crypto.randomUUID() }
        const artifact = await saveChatArtifact(normalized, artifactRequest.current.id, artifactSource)
        setSavedArtifact(artifact.uuid)
        setReusedArtifact(artifact.reused === true)
        announceWorkspaceWrite('pages')
      } else if (format === 'html' || format === 'docx' || format === 'xlsx') {
        download(await exportChat(format, exportMessages(messages, names)), `${scope}.${format}`)
      } else if (format === 'pdf') {
        const render = (text: string) => DOMPurify.sanitize(
          marked.parse(readableMathMarkup(text), { async: false }),
          { FORBID_TAGS: ['img', 'style', 'iframe'] },
        )
        const content = exportMessages(messages, names).map(m => {
          const evidence = [...m.tools, m.evidence].filter(Boolean).join('\n\n')
          return `<section><h2>${m.role === 'user' ? 'User' : 'Assistant'}</h2>${render(m.content)}${evidence ? `<div class="evidence">${render(evidence)}</div>` : ''}</section>`
        }).join('')
        openPrintPage(`<html><head><title>Chat export</title><style>body{font:14px/1.5 sans-serif;max-width:900px;margin:auto;padding:24px}section{margin-bottom:24px;overflow-wrap:anywhere}.evidence{white-space:normal;overflow-wrap:anywhere}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:6px}</style></head><body>${content}</body></html>`)
      } else {
        download(new Blob([format === 'csv' ? conversationToCsv(messages, names) : conversationToText(messages, names)], { type: format === 'csv' ? 'text/csv;charset=utf-8' : 'text/plain;charset=utf-8' }), `${scope}.${format === 'csv' ? 'csv' : 'txt'}`)
      }
    } catch (err) {
      setError(err instanceof Error && err.name !== 'AbortError' ? err.message : 'Export timed out. Please try again.')
    } finally { running.current = false; setBusy(false) }
  }
  // The conversation's actions are rows in the composer's More menu, so they carry their names.
  const label = (text: string) => scope === 'conversation' ? <span className="chat-composer-tool-label">{text}</span> : null
  return <div className={`relative flex flex-wrap items-center gap-1 text-inherit${scope === 'conversation' ? ' chat-export-conversation' : ''}`}>
    <button type="button" className={actionClass} aria-label={`Copy ${scope}`} title={`Copy ${scope}`} disabled={disabled || busy} onClick={async () => {
      setError('')
      try {
        await navigator.clipboard.writeText(copyMessages(messages, names, scope === 'conversation'))
        setCopied(true)
        setTimeout(() => setCopied(false), 2000)
      } catch { setError('Could not copy. Select the text to copy it, or try again.') }
    }}>{copied ? <Check size={16} /> : <Copy size={16} />}{label(copied ? 'Copied' : 'Copy conversation')}</button>
    {canExport && scope === 'message' && <button type="button" className={actionClass} aria-label="Email message" title="Email message" disabled={disabled || busy} onClick={async () => {
      // Opens the person's own email app with the reply as a draft. Nothing is sent from here.
      setError('')
      setEmailNote('')
      const { subject, body } = emailDraftFromReply(exportMessages(messages, names).map(m => m.content).filter(Boolean).join('\n\n'))
      const url = mailtoUrl(subject, body)
      if (url.length <= MAILTO_SAFE_LENGTH) { openMailto(url); return }
      // Too long for a mailto: link, which email apps cut short. Copy it instead.
      try {
        await navigator.clipboard.writeText(body)
        setEmailNote('This reply is too long to pass to your email app, so it was copied. Paste it into the email.')
        openMailto(mailtoUrl(subject))
      } catch { setError('This reply is too long to pass to your email app. Use Copy, then paste it into an email.') }
    }}><Mail size={16} /></button>}
    {canExport && <button ref={button} type="button" className={actionClass} aria-label={`Export ${scope}`} title={`Export ${scope}`} aria-haspopup="menu" aria-expanded={open} disabled={disabled || busy} onClick={() => setOpen(!open)}><Download size={16} />{label('Export conversation')}</button>}
    {busy && <span role="status" className="text-xs">Preparing export…</span>}
    {emailNote && <p role="status" className="w-full text-xs">{emailNote}</p>}
    {canExport && open && createPortal(<div ref={menu} role="menu" style={position} className="fixed z-[1000] w-[236px] max-h-[90vh] overflow-auto rounded-lg border bg-white p-1.5 text-gray-800 shadow-lg" aria-label={`Export ${scope} format`} onBlur={e => {
      // A pointer click in Safari can blur without focusing the selected
      // button. Keep it mounted until click; outside pointers dismiss above.
      if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget as Node)) setOpen(false)
    }} onKeyDown={e => {
      if (e.key === 'Escape') { e.stopPropagation(); close() }
      if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) {
        e.preventDefault()
        const items = Array.from(e.currentTarget.querySelectorAll('button'))
        const index = items.indexOf(document.activeElement as HTMLButtonElement)
        items[e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : (index + (e.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length]?.focus()
      }
    }}>
      <div className="chat-export-heading"><strong>{scope === 'conversation' ? 'Export conversation' : 'Export message'}</strong><span>Text and source references</span></div>
      {formats.map(([format, label]) => <button key={format} type="button" role="menuitem" disabled={disabled} className={`block min-h-10 w-full rounded px-3 py-2 text-left text-sm hover:bg-gray-100 focus:bg-gray-100 disabled:opacity-50 ${format === 'artifact' ? 'mt-1 border-t border-slate-200 pt-3' : ''}`} onClick={() => void run(format)}>{label}</button>)}
    </div>, document.body)}
    {error && <p role="alert" className="w-full text-xs">{error}</p>}
    {savedArtifact && <>{reusedArtifact && <span role="status" className="text-xs">This transcript is already saved.</span>}<a className="text-xs underline" href={`/pages/${savedArtifact}`} target="_blank" rel="noreferrer">Open saved page</a></>}
  </div>
}
