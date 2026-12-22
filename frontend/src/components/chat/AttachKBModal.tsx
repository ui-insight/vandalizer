import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { FocusTrap } from '../shared/PanelFocusTrap'
import { createPortal } from '../shared/panelPortal'
import { BookOpen, Check, Loader2, Search, X } from 'lucide-react'
import { listKnowledgeBasesV2 } from '../../api/knowledge'
import type { KnowledgeBase, KBScope } from '../../types/knowledge'

/**
 * Attach knowledge bases to the current chat.
 *
 * The "Add Knowledge Base" item in the chat's + menu used to switch the
 * workspace to the Knowledge panel, leaving the user to find the KB and press
 * "Chat with this KB" — which also replaced the conversation. This attaches in
 * place, several at a time, without leaving the chat.
 */

const SCOPES: { value: KBScope; label: string }[] = [
  { value: 'mine', label: 'Mine' },
  { value: 'team', label: 'Team' },
  { value: 'verified', label: 'Everyone' },
]

interface Props {
  attachedUuids: string[]
  maxAttached: number
  onAttach: (kbs: { uuid: string; title: string }[]) => void
  onClose: () => void
}

export function AttachKBModal({ attachedUuids, maxAttached, onAttach, onClose }: Props) {
  const titleId = useId()
  const [scope, setScope] = useState<KBScope>('mine')
  const [kbs, setKbs] = useState<KnowledgeBase[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [search, setSearch] = useState('')
  const [picked, setPicked] = useState<Record<string, string>>({})
  const backdropMouseDown = useRef(false)

  useEffect(() => {
    let cancelled = false
    setKbs(null)
    setError(null)
    listKnowledgeBasesV2({ scope, limit: 100 })
      .then(res => {
        if (cancelled) return
        // A broken bookmark ('unavailable') has no KB behind it to retrieve from.
        setKbs(res.items.filter(kb => kb.status !== 'unavailable'))
      })
      .catch(() => { if (!cancelled) setError('Could not load knowledge bases.') })
    return () => { cancelled = true }
  }, [scope, attempt])

  const pickedCount = Object.keys(picked).length
  const remaining = maxAttached - attachedUuids.length - pickedCount

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return kbs || []
    return (kbs || []).filter(kb => kb.title.toLowerCase().includes(q))
  }, [kbs, search])

  const toggle = (kb: KnowledgeBase) => {
    setPicked(prev => {
      if (prev[kb.uuid]) {
        const next = { ...prev }
        delete next[kb.uuid]
        return next
      }
      if (remaining <= 0) return prev
      return { ...prev, [kb.uuid]: kb.title }
    })
  }

  const confirm = () => {
    onAttach(Object.entries(picked).map(([uuid, title]) => ({ uuid, title })))
    onClose()
  }

  const stopDrag = (e: React.DragEvent) => { e.stopPropagation() }
  const modal = (
    <div
      className="fixed inset-0 flex items-center justify-center bg-black/50 p-4"
      style={{ zIndex: 1100 }}
      onMouseDown={e => { backdropMouseDown.current = e.target === e.currentTarget }}
      onClick={e => {
        const startedOnBackdrop = backdropMouseDown.current
        backdropMouseDown.current = false
        if (startedOnBackdrop && e.target === e.currentTarget) onClose()
      }}
      onKeyDown={e => { if (e.key === 'Escape') { e.stopPropagation(); onClose() } }}
      onDragEnter={stopDrag}
      onDragOver={stopDrag}
      onDragLeave={stopDrag}
      onDrop={stopDrag}
    >
      <FocusTrap focusTrapOptions={{ allowOutsideClick: true, escapeDeactivates: false, tabbableOptions: { displayCheck: 'none' } }}>
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          className="flex w-full max-w-md flex-col overflow-hidden rounded-xl bg-white shadow-2xl"
          style={{ maxHeight: '85dvh' }}
        >
          <div className="flex shrink-0 items-center justify-between border-b border-gray-200 px-5 py-3.5">
            <h3 id={titleId} className="text-base font-semibold text-gray-900">
              Attach knowledge bases
            </h3>
            <button type="button" onClick={onClose} aria-label="Close" className="rounded-md p-1 text-gray-500 hover:bg-gray-100 hover:text-gray-700">
              <X className="h-5 w-5" />
            </button>
          </div>

          <div className="px-5 pt-3.5">
            <p className="text-xs leading-relaxed text-gray-600">
              Attach up to {maxAttached} knowledge bases to search alongside any selected files.
              {remaining <= 0 && ' You have reached the limit — detach one to add another.'}
            </p>
            <div className="mt-3 flex gap-1.5">
              {SCOPES.map(s => (
                <button
                  key={s.value}
                  type="button"
                  aria-pressed={scope === s.value}
                  onClick={() => setScope(s.value)}
                  className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                    scope === s.value ? 'bg-gray-900 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'
                  }`}
                >
                  {s.label}
                </button>
              ))}
            </div>
            <div className="relative mt-3">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-gray-400" aria-hidden="true" />
              <input
                aria-label="Search knowledge bases"
                value={search}
                onChange={e => setSearch(e.target.value)}
                placeholder="Search knowledge bases"
                className="w-full rounded-lg border border-gray-300 py-2 pl-8 pr-3 text-sm focus:border-highlight focus:outline-none focus:ring-2 focus:ring-highlight-on-light"
              />
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-5 py-3">
            {error ? (
              <div role="alert" className="text-sm text-red-700">{error} <button type="button" onClick={() => setAttempt(value => value + 1)} className="ml-2 rounded border border-red-300 px-2 py-1 underline">Retry knowledge bases</button></div>
            ) : kbs === null ? (
              <div role="status" className="flex justify-center gap-2 py-6 text-gray-600">
                <span className="text-sm">Loading knowledge bases…</span>
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              </div>
            ) : visible.length === 0 ? (
              <p className="py-6 text-center text-sm text-gray-500">
                {search ? 'No knowledge base matches that.' : 'No knowledge bases here yet.'}
              </p>
            ) : (
              <ul className="flex flex-col gap-1.5">
                {visible.map(kb => {
                  const already = attachedUuids.includes(kb.uuid)
                  const selected = !!picked[kb.uuid]
                  const blocked = !already && !selected && remaining <= 0
                  const failed = kb.sources_failed ?? 0
                  const isError = kb.status === 'error' || (kb.total_sources > 0 && failed >= kb.total_sources)
                  const meta: { text: string; warning: boolean } | null = (() => {
                    if (kb.status === 'building') {
                      return failed > 0
                        ? { text: `Building… · ${failed} failed`, warning: true }
                        : { text: 'Building…', warning: false }
                    }
                    if (isError) return { text: 'Needs attention', warning: true }
                    if (kb.status === 'empty' || kb.total_sources === 0) return { text: 'Empty', warning: false }
                    if (failed > 0) {
                      return typeof kb.sources_ready === 'number'
                        ? { text: `${kb.sources_ready}/${kb.total_sources} ready · ${failed} failed`, warning: true }
                        : { text: `${failed} of ${kb.total_sources} failed`, warning: true }
                    }
                    if (typeof kb.sources_ready === 'number' && typeof kb.total_sources === 'number' && kb.sources_ready < kb.total_sources) {
                      return { text: `${kb.sources_ready}/${kb.total_sources} ready`, warning: true }
                    }
                    if (typeof kb.total_sources === 'number') {
                      return { text: `${kb.total_sources} ${kb.total_sources === 1 ? 'source' : 'sources'}`, warning: false }
                    }
                    return null
                  })()
                  return (
                    <li key={kb.uuid}>
                      <button
                        type="button"
                        disabled={already || blocked}
                        aria-pressed={selected}
                        onClick={() => toggle(kb)}
                        className={`flex w-full items-center gap-2.5 rounded-lg border px-3 py-2 text-left text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                          selected
                            ? 'border-slate-400 bg-slate-50'
                            : 'border-gray-200 bg-white hover:bg-gray-50'
                        }`}
                      >
                        <BookOpen className="h-4 w-4 shrink-0 text-gray-400" aria-hidden="true" />
                        <span className="min-w-0 flex-1 break-words font-medium text-gray-900">{kb.title}</span>
                        {meta && !already && (
                          <>{' '}<span className={`shrink-0 text-xs ${meta.warning ? 'font-medium text-amber-700' : 'text-gray-500'}`}>
                            {meta.text}
                          </span></>
                        )}
                        {already ? (
                          <>{' '}<span className="shrink-0 text-xs text-gray-500">attached</span></>
                        ) : selected ? (
                          <Check className="h-4 w-4 shrink-0 text-green-600" aria-hidden="true" />
                        ) : null}
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </div>

          <div className="flex items-center justify-end gap-2 border-t border-gray-200 px-5 py-3">
            <button
              type="button"
              onClick={onClose}
              className="rounded-md px-3 py-1.5 text-sm text-gray-700 hover:bg-gray-100"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={confirm}
              disabled={pickedCount === 0}
              className="rounded-md bg-gray-900 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-gray-800 disabled:opacity-40"
            >
              {pickedCount > 1 ? `Attach ${pickedCount}` : 'Attach'}
            </button>
          </div>
        </div>
      </FocusTrap>
    </div>
  )
  return typeof document === 'undefined' ? modal : createPortal(modal, document.body)
}
