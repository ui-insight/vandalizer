import { useState } from 'react'
import { X, FileText, ExternalLink, FolderOpen, BookOpen, Link2, Loader2, Check, Share2, Sparkles } from 'lucide-react'
import type { FileAttachment, UrlAttachment, SkillSnapshot } from '../../types/chat'
import type { AttachedKB } from '../../contexts/WorkspaceContext'
import { collisionSafeSourceTitles } from '../../utils/sourceLabels'

// Documents, folders and knowledge bases all answer the same question — what is
// this conversation looking at — so they share one chip row. Type is carried by
// icon *and* tag *and* tint together, never tint alone: --highlight-color is
// deploy-customizable, so a second semantic colour wouldn't survive theming,
// and colour alone is invisible to a colourblind reader either way.

const CHIP = 'flex max-w-full min-w-0 flex-wrap items-center gap-1.5 rounded-xl px-3 py-1 text-xs text-gray-700 shadow-sm border'
const TAG = 'shrink-0 text-xs font-semibold uppercase tracking-wide'
const ICON_BTN = 'ml-1 shrink-0 rounded p-1 text-gray-600 hover:text-red-700'

// Knowledge bases (capped at three) and folders set the conversation's scope, so
// they always render. Documents are unbounded — a heavy library selection would
// otherwise wrap far enough down to push the scope chips out of view.
const DOCS_SHOWN_COLLAPSED = 6

interface Props {
  activeSkill?: SkillSnapshot | null
  skillBusy?: boolean
  onChangeSkill?: () => void
  onRemoveSkill?: () => void
  onInspectSkill?: () => void
  fileAttachments?: FileAttachment[]
  urlAttachments?: UrlAttachment[]
  selectedDocUuids?: string[]
  selectedDocNames?: Record<string, string>
  /** uuid → true while a selected doc is still extracting text (OCR/indexing). */
  processingByUuid?: Record<string, boolean>
  documentErrors?: Record<string, string>
  /** Selected files with no usable text: extraction failed, or was stopped. */
  documentStates?: Record<string, 'failed' | 'stopped' | undefined>
  selectedFolderUuids?: string[]
  selectedFolderNames?: Record<string, string>
  knowledgeBases?: AttachedKB[]
  knowledgeHealth?: Record<string, string>
  onRemoveFile?: (id: string) => void
  onRemoveUrl?: (id: string) => void
  onDeselectDoc?: (uuid: string) => void
  onDeselectFolder?: (uuid: string) => void
  onDetachKB?: (uuid: string) => void
  onShareKB?: (kb: AttachedKB) => void
  /** Copy a link that opens a chat with these sources and Skill. */
  onShareSetup?: () => void
}

export function AttachmentList({
  activeSkill, skillBusy, onChangeSkill, onRemoveSkill, onInspectSkill,
  fileAttachments, urlAttachments, selectedDocUuids, selectedDocNames, processingByUuid, documentErrors, documentStates,
  selectedFolderUuids, selectedFolderNames, knowledgeBases, knowledgeHealth,
  onRemoveFile, onRemoveUrl, onDeselectDoc, onDeselectFolder, onDetachKB, onShareKB, onShareSetup,
}: Props) {
  const [expanded, setExpanded] = useState(false)
  const kbTitles = collisionSafeSourceTitles((knowledgeBases ?? []).map(kb => kb.title))
  const selectedTitles = collisionSafeSourceTitles((selectedDocUuids ?? []).map(uuid => selectedDocNames?.[uuid] || 'Document'))
  const fileTitles = collisionSafeSourceTitles((fileAttachments ?? []).map(att => att.filename))

  // Scope chips: bounded, always visible.
  const scopeChips = [
    ...(activeSkill ? [
      <div key="active-skill" className={`${CHIP} border-gray-300 bg-white`}>
        <Sparkles className="h-3 w-3 shrink-0" />
        <span className={TAG}>Skill</span>
        <span className="max-w-full break-words font-semibold">{activeSkill.title}</span>
        {onChangeSkill && <button type="button" disabled={skillBusy} onClick={onChangeSkill} className="rounded px-1 underline disabled:opacity-50">Change Skill</button>}
        {onRemoveSkill && <button type="button" disabled={skillBusy} onClick={onRemoveSkill} className="rounded px-1 underline hover:text-red-700 disabled:opacity-50">Remove Skill</button>}
        {onInspectSkill && <button type="button" onClick={onInspectSkill} className="rounded px-1 underline">Inspect instructions</button>}
      </div>,
    ] : []),
    ...(knowledgeBases ?? []).map((kb, index) => (
      <div
        key={`kb-${kb.uuid}`}
        className={`${CHIP} font-semibold`}
        style={{
          backgroundColor: 'color-mix(in srgb, var(--highlight-color, #eab308) 16%, white)',
          borderColor: "color-mix(in srgb, var(--highlight-color, #eab308) 45%, var(--workspace-border))",
          color: '#424a55',
        }}
      >
        <BookOpen className="h-3 w-3 shrink-0" />
        <span className={TAG}>KB</span>
        <span className="break-words" title={kb.title}>{kbTitles[index]}</span>
        <span className="text-xs font-normal">
          {knowledgeHealth?.[kb.uuid] ?? 'Source status unavailable'}
        </span>
        {onShareKB && (
          <button
            type="button"
            aria-label={`Copy share link for knowledge base: ${kb.title}`}
            title="Copy share link"
            onClick={() => onShareKB(kb)}
            className="ml-1 opacity-70 hover:opacity-100"
          >
            <Link2 className="h-3 w-3" />
          </button>
        )}
        {onDetachKB && (
          <button
            type="button"
            aria-label={`Detach knowledge base: ${kb.title}`}
            onClick={() => onDetachKB(kb.uuid)}
            className={ICON_BTN}
          >
            <X className="h-3 w-3" />
          </button>
        )}
      </div>
    )),
    ...(selectedFolderUuids ?? []).map(uuid => {
      const name = selectedFolderNames?.[uuid] || 'Untitled folder'
      return (
        <div key={`folder-${uuid}`} className={`${CHIP} border-gray-200 bg-white`}>
          <FolderOpen className="h-3 w-3 shrink-0 text-gray-500" />
          <span className={TAG}>Folder</span>
          <span className="max-w-full break-words">{name}</span>
          {onDeselectFolder && (
            <button
              type="button"
              aria-label={`Deselect folder: ${name}`}
              onClick={() => onDeselectFolder(uuid)}
              className={ICON_BTN}
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>
      )
    }),
  ]

  // Document chips: unbounded, collapsed past DOCS_SHOWN_COLLAPSED.
  const docChips = [
    // File browser selections
    ...(selectedDocUuids ?? []).map((uuid, index) => {
      const name = selectedDocNames?.[uuid] || 'Document'
      const displayName = selectedTitles[index]
      const processing = processingByUuid?.[uuid]
      return (
        <div
          key={`doc-${uuid}`}
          className={CHIP}
          style={{
            backgroundColor: 'color-mix(in srgb, var(--highlight-color, #eab308) 8%, white)',
            borderColor: "color-mix(in srgb, var(--highlight-color, #eab308) 30%, var(--workspace-border))",
          }}
        >
          {processing
            ? <Loader2 className="h-3 w-3 shrink-0 animate-spin" style={{ color: 'var(--highlight-color, #eab308)' }} />
            : <FileText className="h-3 w-3 shrink-0" style={{ color: 'var(--highlight-color, #eab308)' }} />}
          <span className="max-w-full break-words" title={name}>{displayName}</span>
          {documentErrors?.[uuid] ? <span className="text-xs text-red-700" title={documentErrors[uuid]}>Processing failed · open Files to retry</span> : processing
            ? <span className="text-xs italic text-gray-500">processing…</span>
            // A file whose text is missing is not "Ready", whatever stage it stopped at.
            : documentStates?.[uuid] === 'stopped' ? <span className="text-xs text-gray-600" title="Text extraction was stopped, so chat has no text to read from this file.">Stopped · open Files to retry</span>
            : documentStates?.[uuid] === 'failed' ? <span className="text-xs text-red-700" title="Text extraction failed, so chat has no text to read from this file.">Text extraction failed · open Files to retry</span>
            : processingByUuid && <span className="inline-flex items-center gap-1 text-xs text-green-700"><Check className="h-3 w-3 shrink-0" />Ready</span>}
          {onDeselectDoc && (
            <button
              type="button"
              aria-label={`Deselect ${name}`}
              onClick={() => onDeselectDoc(uuid)}
              className={ICON_BTN}
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>
      )
    }),
    // Chat file attachments
    ...(fileAttachments ?? []).map((att, index) => (
      <div key={att.id} className={`${CHIP} border-gray-200 bg-white`}>
        <FileText className="h-3 w-3 shrink-0 text-gray-500" />
        <span className="max-w-full break-words" title={att.filename}>{fileTitles[index]}</span>
        {onRemoveFile && (
          <button
            type="button"
            aria-label={`Remove ${att.filename}`}
            onClick={() => onRemoveFile(att.id)}
            className={ICON_BTN}
          >
            <X className="h-3 w-3" />
          </button>
        )}
      </div>
    )),
    // URL attachments
    ...(urlAttachments ?? []).map(att => (
      <div key={att.id} className={`${CHIP} border-gray-200 bg-white`}>
        <a
          href={att.url}
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center gap-1.5 text-gray-700 hover:text-gray-900"
        >
          <ExternalLink className="h-3 w-3 shrink-0 text-gray-500" />
          <span className="max-w-full break-words">{att.title || att.url}</span>
        </a>
        {onRemoveUrl && (
          <button
            type="button"
            aria-label={`Remove ${att.title || att.url}`}
            onClick={() => onRemoveUrl(att.id)}
            className={ICON_BTN}
          >
            <X className="h-3 w-3" />
          </button>
        )}
      </div>
    )),
  ]

  if (!scopeChips.length && !docChips.length) return null

  const hidden = expanded ? 0 : Math.max(0, docChips.length - DOCS_SHOWN_COLLAPSED)

  return (
    <div role="region" aria-label="Conversation sources" tabIndex={0} className="chat-attachment-list flex flex-wrap gap-2 border-b border-gray-200 bg-gray-50 px-4 py-2">
      {scopeChips}
      {hidden ? docChips.slice(0, DOCS_SHOWN_COLLAPSED) : docChips}
      {hidden > 0 && (
        <button
          type="button"
          onClick={() => setExpanded(true)}
          className={`${CHIP} border-gray-300 bg-white hover:bg-gray-100`}
        >
          +{hidden} more
        </button>
      )}
      {expanded && docChips.length > DOCS_SHOWN_COLLAPSED && (
        <button
          type="button"
          onClick={() => setExpanded(false)}
          className={`${CHIP} border-gray-300 bg-white hover:bg-gray-100`}
        >
          Show fewer
        </button>
      )}
      {onShareSetup && (
        <button
          type="button"
          onClick={onShareSetup}
          title="Copy a link that opens a new chat with these sources and Skill"
          className={`${CHIP} ml-auto border-gray-300 bg-white font-semibold hover:bg-gray-100`}
        >
          <Share2 className="h-3 w-3 shrink-0" />
          Share chat setup
        </button>
      )}
    </div>
  )
}
