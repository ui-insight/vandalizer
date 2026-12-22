import { useEffect, useId, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { X, FileText, Loader2, AlertTriangle } from 'lucide-react'
import { FocusTrap } from '../shared/PanelFocusTrap'
import { createPortal } from '../shared/panelPortal'
import { searchDocuments, type SearchResult } from '../../api/documents'
import { moveFile } from '../../api/files'
import { announceWorkspaceWrite } from '../../lib/chatWrites'
import { isDocReady } from '../../utils/processingStatus'

export type ExistingFile = Pick<SearchResult, 'uuid' | 'title'> & Partial<Pick<
  SearchResult,
  'processing' | 'task_status' | 'valid' | 'validation_feedback' | 'extraction_low_quality' | 'ingestion_warning_text' | 'extraction_stopped'
>>

function toExistingFile(file: SearchResult): ExistingFile {
  return {
    uuid: file.uuid,
    title: file.title,
    ...(file.processing !== undefined ? { processing: file.processing } : {}),
    ...(file.task_status !== undefined ? { task_status: file.task_status } : {}),
    ...(file.valid !== undefined ? { valid: file.valid } : {}),
    ...(file.validation_feedback !== undefined ? { validation_feedback: file.validation_feedback } : {}),
    ...(file.extraction_low_quality !== undefined ? { extraction_low_quality: file.extraction_low_quality } : {}),
    ...(file.ingestion_warning_text !== undefined ? { ingestion_warning_text: file.ingestion_warning_text } : {}),
    ...(file.extraction_stopped !== undefined ? { extraction_stopped: file.extraction_stopped } : {}),
  }
}

interface Props {
  attachedUuids?: string[]
  destination?: { uuid: string; title: string }
  selectionHint?: string
  onAttach?: (files: ExistingFile[]) => void
  onClose: () => void
}

/** Reuse existing documents: chat attaches references; a folder receives a move. */
export function ExistingFilesDialog({ attachedUuids = [], destination, selectionHint, onAttach, onClose }: Props) {
  const qc = useQueryClient()
  const titleId = useId()
  const [search, setSearch] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [items, setItems] = useState<SearchResult[]>([])
  const [loading, setLoading] = useState(true)
  const [searchError, setSearchError] = useState('')
  const [picked, setPicked] = useState<Record<string, ExistingFile>>({})
  const [moved, setMoved] = useState<string[]>([])
  const [errors, setErrors] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const pending = useRef(false)
  const backdropMouseDown = useRef(false)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setSearchError('')
    const timer = setTimeout(() => {
      searchDocuments(search.trim(), 100).then(result => {
        if (!cancelled) setItems(result.items)
      }).catch(() => {
        if (!cancelled) setSearchError('Could not load your files.')
      }).finally(() => { if (!cancelled) setLoading(false) })
    }, search ? 250 : 0)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [search, attempt])

  const selected = Object.values(picked).filter(file => !attachedUuids.includes(file.uuid) && !moved.includes(file.uuid))
  const submit = async () => {
    if (pending.current || !selected.length) return
    if (!destination) { onAttach?.(selected); onClose(); return }
    pending.current = true
    setBusy(true)
    setErrors([])
    try {
      const results = await Promise.allSettled(selected.map(async file => {
        const result = await moveFile(file.uuid, destination.uuid)
        if (!result.ok) throw new Error('The file could not be moved.')
      }))
      const succeeded = selected.filter((_, index) => results[index].status === 'fulfilled').map(file => file.uuid)
      const failures = selected.flatMap((file, index) => {
        const result = results[index]
        return result.status === 'rejected' ? [`${file.title}: ${result.reason instanceof Error ? result.reason.message : 'Could not move this file.'}`] : []
      })
      if (succeeded.length) {
        setMoved(previous => [...previous, ...succeeded])
        setPicked(previous => Object.fromEntries(Object.entries(previous).filter(([uuid]) => !succeeded.includes(uuid))))
        void qc.invalidateQueries({ queryKey: ['documents'] })
        void qc.invalidateQueries({ queryKey: ['project'] })
        void qc.invalidateQueries({ queryKey: ['projects'] })
        announceWorkspaceWrite('documents', 'projects', 'knowledgeBases')
      }
      if (failures.length) setErrors(failures)
      else onClose()
    } finally { pending.current = false; setBusy(false) }
  }

  const stopDrag = (event: React.DragEvent) => { event.stopPropagation() }
  const modal = <div
    className="fixed inset-0 flex items-center justify-center bg-black/50 p-4"
    style={{ zIndex: 1100 }}
    onMouseDown={event => { backdropMouseDown.current = event.target === event.currentTarget }}
    onClick={event => {
      const startedOnBackdrop = backdropMouseDown.current
      backdropMouseDown.current = false
      if (startedOnBackdrop && event.target === event.currentTarget && !pending.current) onClose()
    }}
    onKeyDown={event => { if (event.key === 'Escape' && !pending.current) { event.stopPropagation(); onClose() } }}
    onDragEnter={stopDrag}
    onDragOver={stopDrag}
    onDragLeave={stopDrag}
    onDrop={stopDrag}
  >
    <FocusTrap focusTrapOptions={{ allowOutsideClick: true, escapeDeactivates: false, tabbableOptions: { displayCheck: 'none' } }}>
      <div role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1} className="flex max-h-[85dvh] w-full max-w-lg flex-col overflow-hidden rounded-xl bg-white shadow-2xl focus:outline-none">
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-gray-200 px-5 py-3.5">
          <h3 id={titleId} className="text-base font-semibold text-gray-900">From my files</h3>
          <button type="button" disabled={busy} onClick={onClose} aria-label="Close file picker" className="rounded-md p-1 text-gray-500 hover:bg-gray-100 hover:text-gray-700 disabled:opacity-50"><X className="h-5 w-5" /></button>
        </div>
        <div className="shrink-0 space-y-3 border-b border-gray-100 px-5 py-3.5 text-sm">
          <p className="text-gray-600">{destination ? <>Move existing files into <strong>{destination.title}</strong>. They leave their current folder and become available to people who can access this project. No duplicate is created.</> : 'Attach existing Vandalizer files to this chat. Their location and sharing stay the same.'}</p>
          {selectionHint && !destination && <p className="rounded-lg bg-slate-50 px-3 py-2 text-xs font-medium text-slate-700">{selectionHint}</p>}
          <label className="block text-xs font-medium text-gray-700">Search my files<input type="search" value={search} disabled={busy} onChange={event => setSearch(event.target.value)} className="mt-1.5 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm font-normal text-gray-900 placeholder:text-gray-400 focus:border-highlight focus:outline-none focus:ring-2 focus:ring-highlight-on-light" placeholder="Search titles or content" /></label>
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-5 py-3 text-sm">
          {!!moved.length && <p role="status" className="text-xs text-gray-600">{moved.length} file{moved.length === 1 ? '' : 's'} moved. Only the remaining selections will be retried.</p>}
          {!!errors.length && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-700"><p className="font-medium">Some files could not be moved:</p><ul className="mt-1 list-disc pl-4">{errors.map(error => <li key={error}>{error}</li>)}</ul></div>}
          {loading ? <p role="status" className="py-6 text-center text-gray-500">Loading files…</p> : searchError ? <p role="alert" className="py-4 text-red-700">{searchError} <button type="button" onClick={() => setAttempt(value => value + 1)} className="underline">Retry files</button></p> : <>
            {!items.length && <p className="py-6 text-center text-gray-500">No files found. Try another search.</p>}
            <ul className="space-y-1.5">{items.map(file => {
              const already = attachedUuids.includes(file.uuid) || moved.includes(file.uuid) || (!!destination && file.folder === destination.uuid)
              const checked = !!picked[file.uuid]
              const isProcessing = !isDocReady(file)
              const hasFailedCheck = file.valid === false && !isProcessing
              const isStopped = file.task_status === 'error' && file.extraction_stopped === true && !isProcessing && !hasFailedCheck
              const hasNoText = file.task_status === 'error' && !isProcessing && !hasFailedCheck && !isStopped
              return <li key={file.uuid}><label className={`flex items-center gap-3 rounded-lg border px-3 py-2.5 transition-colors ${already ? 'cursor-default border-gray-100 bg-gray-50 text-gray-500' : checked ? 'cursor-pointer border-slate-400 bg-slate-50 text-gray-900' : 'cursor-pointer border-gray-200 bg-white text-gray-900 hover:bg-gray-50'}`}>
                <input type="checkbox" className="h-4 w-4 shrink-0 rounded accent-gray-900" checked={already || checked} disabled={already || busy} onChange={event => {
                  const nextChecked = event.target.checked
                  setPicked(previous => {
                    const next = { ...previous }
                    if (nextChecked) next[file.uuid] = toExistingFile(file)
                    else delete next[file.uuid]
                    return next
                  })
                }} />
                <FileText className="h-4 w-4 shrink-0 text-gray-400" aria-hidden="true" />
                <span className="min-w-0 flex-1 break-words font-medium">{file.title}{already && <>{' '}<span className="ml-2 text-xs font-normal text-gray-500">{destination ? 'Already in this folder' : 'Already attached'}</span></>}</span>
                {!already && isProcessing && <>{' '}<span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-gray-100 px-2 py-0.5 text-xs text-gray-600"><Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />Processing</span></>}
                {!already && hasFailedCheck && <>{' '}<span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-xs text-amber-800"><AlertTriangle className="h-3 w-3" aria-hidden="true" />Failed check</span></>}
                {!already && isStopped && <>{' '}<span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-gray-100 px-2 py-0.5 text-xs text-gray-700">Stopped</span></>}
                {!already && hasNoText && <>{' '}<span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-xs text-amber-800"><AlertTriangle className="h-3 w-3" aria-hidden="true" />No text</span></>}
              </label></li>
            })}</ul>
            {items.length >= 100 && <p className="mt-3 text-xs text-gray-500">Showing up to 100 files. Search by name to narrow the results.</p>}
          </>}
        </div>
        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-gray-200 px-5 py-3">
          <div className="min-w-0 flex-1 truncate text-xs text-gray-600" title={selected.map(file => file.title).join(', ')}>
            {selected.length > 0 ? `Selected: ${selected.map(file => file.title).join(', ')}` : ''}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button type="button" disabled={busy} onClick={onClose} className="rounded-md px-3 py-1.5 text-sm text-gray-700 hover:bg-gray-100 disabled:opacity-50">Cancel</button>
            <button type="button" disabled={busy || !selected.length} onClick={() => void submit()} className="rounded-md bg-gray-900 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-gray-800 disabled:opacity-40">{busy ? 'Moving files…' : destination ? (selected.length ? `Move ${selected.length} file${selected.length === 1 ? '' : 's'} here` : 'Move files here') : (selected.length ? `Attach ${selected.length} file${selected.length === 1 ? '' : 's'}` : 'Attach files')}</button>
          </div>
        </div>
      </div>
    </FocusTrap>
  </div>
  return typeof document === 'undefined' ? modal : createPortal(modal, document.body)
}
