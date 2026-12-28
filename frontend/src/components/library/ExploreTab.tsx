import { usePanelEffect } from '../shared/usePanelEffect'
import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from '../shared/panelPortal'
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import {
  Braces, Search, ShieldCheck, BookOpen, Workflow, FileSearch, MessageSquare,
  FolderOpen, Star, X, Plus, ArrowUpDown,
  Bookmark, ArrowLeft, Loader2, Tag, ExternalLink, Link2, Users,
  Pin, PinOff,
} from 'lucide-react'
import { useNavigate } from '@tanstack/react-router'
import { useQueryClient } from '@tanstack/react-query'
import { FocusTrap } from '../shared/PanelFocusTrap'
import { QualityBadge } from './QualityBadge'
import { CatalogUsage } from './CatalogUsage'
import { CatalogSignals, CatalogEvidence } from './CatalogSignals'
import { useCatalogBrowser, SORT_OPTIONS, QUALITY_FILTER_OPTIONS, type KindFilter, type QualityFilter, type SortOption } from './useCatalogBrowser'
import { AddToLibraryDialog } from './AddToLibraryDialog'
import { AuthorChip } from '../shared/AuthorChip'
import { listLibraries } from '../../api/library'
import { adoptKnowledgeBase } from '../../api/knowledge'
import { ApiError } from '../../api/client'
import { listTeams } from '../../api/teams'
import type { VerifiedCatalogItem, VerifiedCollection, Library, LibraryItemKind } from '../../types/library'
import { useAuth } from '../../hooks/useAuth'
import { useProjectPins } from '../../hooks/useProjectPins'
import { useWorkspace } from '../../contexts/WorkspaceContext'
import { useToast } from '../../contexts/ToastContext'
import { useShareLink } from '../../lib/shareLink'

// Catalog kinds → project pin types. Extractions are `search_set` in the
// catalog but `extraction` as a pin; KBs and workflows map straight through.
const KIND_TO_PIN_TYPE: Record<string, string> = {
  workflow: 'workflow',
  search_set: 'extraction',
  knowledge_base: 'knowledge_base',
}

marked.setOptions({ breaks: true, gfm: true })


// ---------------------------------------------------------------------------
// Markdown renderer
// ---------------------------------------------------------------------------

function Markdown({ text }: { text: string }) {
  const html = useMemo(
    () => DOMPurify.sanitize(marked.parse(text) as string),
    [text],
  )
  return (
    <div
      className="chat-markdown text-sm text-gray-700"
      dangerouslySetInnerHTML={{ __html: html }}
    />
  )
}

// ---------------------------------------------------------------------------
// Kind helpers
// ---------------------------------------------------------------------------

const KIND_CONFIG = {
  workflow: {
    label: 'Workflow',
    icon: Workflow,
    bg: 'bg-purple-50', text: 'text-purple-700', border: 'border-purple-200',
    heroBg: 'from-purple-500 to-purple-700',
  },
  search_set: {
    label: 'Extraction',
    icon: FileSearch,
    bg: 'bg-teal-50', text: 'text-teal-700', border: 'border-teal-200',
    heroBg: 'from-teal-500 to-teal-700',
  },
  prompt: {
    label: 'Skill', icon: MessageSquare,
    bg: 'bg-gray-50', text: 'text-gray-700', border: 'border-gray-200',
    heroBg: 'from-gray-600 to-gray-800',
  },
  formatter: {
    label: 'Formatter', icon: Braces,
    bg: 'bg-gray-50', text: 'text-gray-700', border: 'border-gray-200',
    heroBg: 'from-gray-600 to-gray-800',
  },
  knowledge_base: {
    label: 'Knowledge Base',
    icon: BookOpen,
    bg: 'bg-sky-50', text: 'text-sky-700', border: 'border-sky-200',
    heroBg: 'from-sky-500 to-sky-700',
  },
} as const

function KindBadge({ kind }: { kind: string }) {
  const c = KIND_CONFIG[kind as keyof typeof KIND_CONFIG]
  if (!c) return null
  const Icon = c.icon
  return (
    <span className={`inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded ${c.bg} ${c.text} border ${c.border}`}>
      <Icon className="h-3 w-3" />
      {c.label}
    </span>
  )
}

// ---------------------------------------------------------------------------
// Quality tier styling
// ---------------------------------------------------------------------------

// Keyed on the tiers compute_quality_tier emits — the only vocabulary a
// measured item can carry. Matches the colours QualityBadge uses for them.
const TIER_STYLES = {
  excellent: { ring: 'ring-green-300', glow: 'shadow-green-100', accent: 'text-green-700', bg: 'bg-green-50' },
  good: { ring: 'ring-blue-300', glow: 'shadow-blue-100', accent: 'text-blue-700', bg: 'bg-blue-50' },
  fair: { ring: 'ring-yellow-300', glow: 'shadow-yellow-100', accent: 'text-yellow-700', bg: 'bg-yellow-50' },
} as const

// ---------------------------------------------------------------------------
// Item Detail Modal
// ---------------------------------------------------------------------------

export function ItemDetailModal({
  item,
  onClose,
  onAddToLibrary,
  onAdoptKB,
  onTryIt,
  currentTeamId,
  currentTeamName,
  projectTitle,
  isPinnedToProject,
  onTogglePinToProject,
}: {
  item: VerifiedCatalogItem
  onClose: () => void
  onAddToLibrary: (item: VerifiedCatalogItem) => void
  onAdoptKB?: (kbUuid: string, teamId?: string | null) => void | Promise<void>
  onTryIt?: (item: VerifiedCatalogItem) => void
  currentTeamId?: string | null
  currentTeamName?: string | null
  // Present only when a project is active and the viewer can pin to it.
  projectTitle?: string | null
  isPinnedToProject?: boolean
  onTogglePinToProject?: (item: VerifiedCatalogItem) => void
}) {
  const [adopting, setAdopting] = useState<string | null>(null)
  const adoptingRef = useRef(false)
  const [adopted, setAdopted] = useState<Set<string>>(new Set())
  const [adoptError, setAdoptError] = useState<string | null>(null)
  const adopt = async (teamId: string | null) => {
    const destination = teamId || 'personal'
    if (!onAdoptKB || !item.source_uuid || adoptingRef.current || adopted.has(destination)) return
    adoptingRef.current = true; setAdopting(destination); setAdoptError(null)
    try {
      await onAdoptKB(item.source_uuid, teamId)
      setAdopted(previous => new Set([...previous, destination]))
    } catch (error) {
      setAdoptError(error instanceof Error ? error.message : 'Could not add this knowledge base. Try again.')
    } finally { adoptingRef.current = false; setAdopting(null) }
  }
  const tierStyle = item.quality_asserted || item.regression_pending_review ? undefined : TIER_STYLES[(item.quality_tier || '') as keyof typeof TIER_STYLES]
  const isSkill = item.kind === 'search_set' && item.set_type === 'prompt'
  const kindConf = KIND_CONFIG[(item.kind === 'search_set' && (item.set_type === 'prompt' || item.set_type === 'formatter') ? item.set_type : item.kind) as keyof typeof KIND_CONFIG]
  const shareLink = useShareLink()
  const shareKind: 'workflow' | 'extraction' | 'kb' | null =
    item.kind === 'workflow' ? 'workflow'
    : item.kind === 'search_set' ? 'extraction'
    : item.kind === 'knowledge_base' ? 'kb'
    : null

  usePanelEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => { if (e.key === 'Escape' && !adoptingRef.current) onClose() }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  return createPortal(
    <div className="fixed inset-0 z-[9990] flex items-start justify-center pt-[5vh] bg-black/40" onClick={() => { if (!adoptingRef.current) onClose() }}>
      <FocusTrap focusTrapOptions={{ allowOutsideClick: true, escapeDeactivates: false, tabbableOptions: { displayCheck: 'none' } }}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={item.display_name || item.name}
        className="w-[calc(100%-24px)] max-w-2xl max-h-[85vh] overflow-y-auto bg-white rounded-2xl shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header bar */}
        <div className="px-6 py-5 bg-gray-50 text-gray-900 rounded-t-2xl border-b border-gray-200">
          <div className="flex items-start justify-between">
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 mb-2">
                <ShieldCheck className="h-5 w-5 text-gray-700" />
                <span className="text-xs font-medium text-gray-600 uppercase tracking-wide">
                  Shared {kindConf?.label || item.kind}
                </span>
              </div>
              <h2 className="text-xl font-bold">{item.display_name || item.name}</h2>
              <p className="mt-1.5 text-sm text-gray-700">{item.description || 'The author has not described the task. Open the setup and inspect its inputs and output before saving or running it.'}</p>
            </div>
            <button type="button" disabled={!!adopting} onClick={onClose} aria-label="Close" className="p-1 rounded-lg hover:bg-gray-200 text-gray-600 hover:text-gray-900">
              <X className="h-5 w-5" />
            </button>
          </div>

          {/* Stats row */}
          <div className="flex flex-wrap items-center gap-3 mt-4 text-sm">
            <QualityBadge
              tier={item.quality_tier}
              score={item.quality_score}
              testCaseCount={item.test_case_count}
              lastValidatedAt={item.last_validated_at}
              asserted={item.quality_asserted}
              regressionPending={item.regression_pending_review}
              variant="catalog"
            />
            <CatalogSignals item={item} className="text-gray-600" />
            {item.validation_run_count > 0 && (
              <span className="text-gray-600">{item.validation_run_count} validation{item.validation_run_count !== 1 ? 's' : ''}</span>
            )}
            {item.kind === 'knowledge_base' && item.total_sources != null && (
              <span className="text-gray-600">{item.total_sources} source{item.total_sources !== 1 ? 's' : ''}</span>
            )}
            {item.kind === 'knowledge_base' && item.total_chunks != null && (
              <span className="text-gray-600">{item.total_chunks.toLocaleString()} chunks</span>
            )}
            {(item.submitted_by || item.credit || item.created_by) && (
              <AuthorChip author={item.submitted_by || item.credit || item.created_by} size="md" label="by" tone="on-dark" />
            )}
          </div>
        </div>

        {/* Body */}
        <div className="px-6 py-5">
          <CatalogUsage item={item} />
          {/* Tags */}
          {item.tags.length > 0 && (
            <div className="flex flex-wrap gap-1.5 mb-5">
              {item.tags.map((tag, i) => (
                <span key={i} className="inline-flex items-center gap-1 text-xs px-2 py-1 rounded-full bg-gray-100 text-gray-600">
                  <Tag className="h-2.5 w-2.5" />
                  {tag}
                </span>
              ))}
            </div>
          )}

          <CatalogEvidence item={item} />

          {/* Markdown documentation */}
          {item.markdown && (
            <div className={`rounded-xl p-5 mb-5 ${tierStyle?.bg || 'bg-gray-50'} border border-gray-100`}>
              <Markdown text={item.markdown} />
            </div>
          )}

          {adoptError && <p role="alert" className="mb-3 rounded-lg bg-red-50 p-3 text-sm text-red-800">{adoptError} Try adding it again.</p>}
          {adopted.size > 0 && <p role="status" className="mb-3 rounded-lg bg-green-50 p-3 text-sm text-green-800">Available in {adopted.has('personal') ? 'My Knowledge Bases' : `${currentTeamName || 'Team'} Knowledge Bases`}. You can open it in Chat below.</p>}
          {/* Actions */}
          <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-gray-100">
            {item.kind === 'knowledge_base' && onAdoptKB && item.source_uuid && (
              <button
                disabled={!!adopting || adopted.has('personal')}
                onClick={() => { void adopt(null) }}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-blue-700 bg-blue-50 hover:bg-blue-100 transition-colors"
              >
                <Bookmark className="h-4 w-4" />
                {adopting === 'personal' ? 'Adding…' : adopted.has('personal') ? 'Added to My Knowledge Bases' : 'Add to My Knowledge Bases'}
              </button>
            )}
            {item.kind === 'knowledge_base' && onAdoptKB && item.source_uuid && currentTeamId && (
              <button
                disabled={!!adopting || adopted.has(currentTeamId)}
                onClick={() => { void adopt(currentTeamId) }}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-blue-700 bg-blue-50 hover:bg-blue-100 transition-colors"
                title={`Share with ${currentTeamName || 'your team'}`}
              >
                <Users className="h-4 w-4" />
                {adopting === currentTeamId ? 'Adding…' : `${adopted.has(currentTeamId) ? 'Added' : 'Add'} to ${currentTeamName || 'Team'} Knowledge Bases`}
              </button>
            )}
            {item.kind === 'knowledge_base' && item.source_uuid && onTryIt && (
              <button
                onClick={() => onTryIt(item)}
                disabled={item.total_chunks === 0}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-gray-700 bg-gray-100 hover:bg-gray-200 transition-colors disabled:opacity-50 disabled:pointer-events-none"
              >
                <ExternalLink className="h-4 w-4" />
                Open in Chat
              </button>
            )}
            {isSkill && item.source_uuid && onTryIt && (
              <button
                onClick={() => onTryIt(item)}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-white bg-gray-900 hover:bg-gray-800 transition-colors"
              >
                <MessageSquare className="h-4 w-4" />
                Try in chat
              </button>
            )}
            {item.kind !== 'knowledge_base' && (
              <button
                onClick={() => onAddToLibrary(item)}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-gray-700 bg-gray-100 hover:bg-gray-200 transition-colors"
              >
                <Plus className="h-4 w-4" />
                Save to Library
              </button>
            )}
            {((item.kind === 'search_set' && !isSkill) || item.kind === 'workflow') && item.source_uuid && onTryIt && (
              <button
                onClick={() => onTryIt(item)}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-gray-700 bg-gray-100 hover:bg-gray-200 transition-colors"
              >
                <ExternalLink className="h-4 w-4" />
                Open
              </button>
            )}
            {onTogglePinToProject && item.source_uuid && KIND_TO_PIN_TYPE[item.kind] && (
              <button
                onClick={() => onTogglePinToProject(item)}
                title={isPinnedToProject
                  ? `Unpin from ${projectTitle || 'this project'}`
                  : `Pin to ${projectTitle || 'this project'}`}
                className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium transition-colors ${
                  isPinnedToProject
                    ? 'text-amber-800 bg-amber-100 hover:bg-amber-200'
                    : 'text-gray-700 bg-gray-100 hover:bg-gray-200'
                }`}
              >
                {isPinnedToProject ? <Pin className="h-4 w-4" /> : <PinOff className="h-4 w-4" />}
                {isPinnedToProject ? 'Pinned to Project' : 'Pin to Project'}
              </button>
            )}
            {shareKind && item.source_uuid && (
              <button
                onClick={() => shareLink(shareKind, item.source_uuid!, item.display_name || item.name)}
                className="ml-auto inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-gray-700 bg-gray-100 hover:bg-gray-200 transition-colors"
                title="Copy share link"
              >
                <Link2 className="h-4 w-4" />
                Share
              </button>
            )}
          </div>
          {/* A disabled button's tooltip is unreachable by keyboard and touch,
              so say once, visibly, why chat is inert. */}
          {item.kind === 'knowledge_base' && item.total_chunks === 0 && (
            <p className="mt-2 text-xs text-gray-500">
              This knowledge base has no indexed content yet, so chat is unavailable.
            </p>
          )}
        </div>
      </div>
      </FocusTrap>
    </div>,
    document.body,
  )
}

// ---------------------------------------------------------------------------
// Featured Collection Card
// ---------------------------------------------------------------------------

function FeaturedCollectionCard({
  collection,
  onClick,
}: {
  collection: VerifiedCollection
  onClick: () => void
}) {
  return (
    <button
      onClick={onClick}
      className="group flex flex-col rounded-xl border border-gray-200 bg-white p-5 text-left hover:border-gray-300 hover:shadow-md transition-all"
    >
      <div className="flex items-start gap-2 mb-2">
        <div className="flex items-center justify-center h-8 w-8 rounded-lg bg-yellow-50 text-yellow-600 shrink-0">
          <Star className="h-4 w-4 fill-current" />
        </div>
        <h3 className="text-sm font-bold text-gray-900 group-hover:text-blue-700 transition-colors flex-1 min-w-0">
          {collection.title}
        </h3>
      </div>
      {collection.description && (
        <p className="text-xs text-gray-500 mb-3">{collection.description}</p>
      )}
      <span className="mt-auto text-xs font-medium text-gray-500">
        {collection.visible_count ?? collection.item_ids.length} item{(collection.visible_count ?? collection.item_ids.length) !== 1 ? 's' : ''}
      </span>
    </button>
  )
}

// ---------------------------------------------------------------------------
// Catalog Card (compact, in grid)
// ---------------------------------------------------------------------------

function CatalogCard({
  item,
  onTagClick,
  onClick,
}: {
  item: VerifiedCatalogItem
  onTagClick: (tag: string) => void
  onClick: () => void
}) {
  // An asserted tier gets no ring: the ring is the card-level version of the
  // badge colour, and the badge renders assertions in neutral.
  const tierStyle = item.quality_asserted || item.regression_pending_review ? undefined : TIER_STYLES[(item.quality_tier || '') as keyof typeof TIER_STYLES]

  return (
    <article
      style={{ overflowWrap: 'anywhere', minWidth: 0 }}
      className={`library-catalog-card group flex flex-col rounded-xl border bg-white p-4 text-left transition-all hover:shadow-md ${
        tierStyle ? `ring-1 ${tierStyle.ring} hover:${tierStyle.glow}` : 'border-gray-200 hover:border-gray-300'
      }`}
    >
      <div className="flex items-start justify-between gap-2 mb-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-start gap-1.5 mb-1">
            <ShieldCheck className={`h-3.5 w-3.5 shrink-0 mt-0.5 ${tierStyle ? tierStyle.accent : 'text-gray-400'}`} />
            <button type="button" onClick={onClick} className="min-h-9 text-base font-semibold text-gray-900 flex-1 min-w-0 text-left group-hover:text-blue-700 transition-colors">
              {item.display_name || item.name}
            </button>
          </div>
          <div className="flex items-center gap-1.5 flex-wrap">
            <KindBadge kind={item.kind === 'search_set' && (item.set_type === 'prompt' || item.set_type === 'formatter') ? item.set_type : item.kind} />
          </div>
        </div>
      </div>

      <p className="library-catalog-description text-sm text-gray-700 mb-3">{item.description || 'No description yet. Review the setup before use.'}</p>
      <CatalogUsage item={item} compact />
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <QualityBadge
              tier={item.quality_tier}
              score={item.quality_score}
              testCaseCount={item.test_case_count}
              lastValidatedAt={item.last_validated_at}
              asserted={item.quality_asserted}
              regressionPending={item.regression_pending_review}
              variant="catalog"
            />
            <CatalogSignals item={item} className="text-xs text-gray-500" />
      </div>

      {(item.submitted_by || item.credit || item.created_by) && (
        <div className="mb-2">
          <AuthorChip author={item.submitted_by || item.credit || item.created_by} />
        </div>
      )}

      {item.kind === 'knowledge_base' && (item.total_sources != null || item.total_chunks != null) && (
        <div className="flex items-center gap-3 text-xs text-gray-500 mb-2">
          {item.total_sources != null && <span>{item.total_sources} source{item.total_sources !== 1 ? 's' : ''}</span>}
          {item.total_chunks != null && <span>{item.total_chunks.toLocaleString()} chunks</span>}
        </div>
      )}

      {item.tags.length > 0 && (
        <div className="flex flex-wrap gap-1 mt-auto pt-2">
          {item.tags.slice(0, 4).map((tag, i) => (
            <button type="button"
              key={i}
              onClick={(e) => { e.stopPropagation(); onTagClick(tag) }}
              className="text-xs px-1.5 py-0.5 rounded-full bg-gray-100 text-gray-600 hover:bg-gray-200 hover:text-gray-700 cursor-pointer transition-colors"
            >
              {tag}
            </button>
          ))}
          {item.tags.length > 4 && (
            <span className="text-xs text-gray-500">+{item.tags.length - 4}</span>
          )}
        </div>
      )}
    </article>
  )
}

// ---------------------------------------------------------------------------
// Collection sidebar link
// ---------------------------------------------------------------------------

function CollectionLink({
  collection,
  active,
  onClick,
}: {
  collection: VerifiedCollection
  active: boolean
  onClick: () => void
}) {
  return (
    <button
      aria-pressed={active}
      onClick={onClick}
      className={`w-full text-left px-3 py-2 rounded-lg text-sm transition-colors flex items-start gap-2 ${
        active
          ? 'bg-gray-900 text-white'
          : 'text-gray-700 hover:bg-gray-100'
      }`}
    >
      <FolderOpen className={`h-3.5 w-3.5 shrink-0 mt-0.5 ${active ? 'text-gray-300' : 'text-gray-500'}`} />
      <span className="line-clamp-2 flex-1 min-w-0 text-left leading-snug">{collection.title}</span>
      {collection.featured && (
        <Star className={`h-3 w-3 shrink-0 fill-current ${active ? 'text-yellow-300' : 'text-yellow-400'}`} />
      )}
      <span className={`text-xs shrink-0 ${active ? 'text-gray-300' : 'text-gray-500'}`}>
        {collection.visible_count ?? collection.item_ids.length}
      </span>
    </button>
  )
}

// ---------------------------------------------------------------------------
// Main ExploreTab
// ---------------------------------------------------------------------------

export function ExploreTab() {
  const [collectionsOpen, setCollectionsOpen] = useState(false)
  const { user } = useAuth()
  const { toast } = useToast()
  const { activeProjectUuid, activeProjectTitle, activeProjectRole } = useWorkspace()
  const projectPins = useProjectPins(activeProjectUuid)
  const canPinToProject = !!activeProjectUuid && activeProjectRole !== 'viewer'

  const isItemPinned = (item: VerifiedCatalogItem) => {
    const pinType = KIND_TO_PIN_TYPE[item.kind]
    return !!(pinType && item.source_uuid && projectPins.isPinned(pinType, item.source_uuid))
  }

  const handleTogglePinToProject = async (item: VerifiedCatalogItem) => {
    const pinType = KIND_TO_PIN_TYPE[item.kind]
    if (!pinType || !item.source_uuid) return
    try {
      if (projectPins.isPinned(pinType, item.source_uuid)) {
        await projectPins.unpin(pinType, item.source_uuid)
        toast('Unpinned from project', 'success')
      } else {
        await projectPins.pin(pinType, item.source_uuid)
        toast(`Pinned to ${activeProjectTitle || 'project'}`, 'success')
      }
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Failed to update pin', 'error')
    }
  }

  const browser = useCatalogBrowser({
    loadErrorMessage: 'Failed to load catalog items. Please try again.',
    onLoadMoreError: (m) => toast(m, 'error'),
  })
  const {
    items, total, allTotal, collections, featuredCollections,
    loading, loadingMore, error, collectionsError, retryCollections,
    searchQuery, setSearchQuery, kindFilter, setKindFilter, qualityFilter, setQualityFilter,
    tagFilter, setTagFilter, sortOption, setSortOption, selectedCollectionId, setSelectedCollectionId,
    refresh, handleLoadMore, hasMore, activeCollection, clearFilters, hasActiveFilters, showHero,
    topItems, topRatedCount, otherItems,
  } = browser
  const [libraries, setLibraries] = useState<Library[]>([])
  const [currentTeamName, setCurrentTeamName] = useState<string | null>(null)

  // Detail + dialogs
  const [detailItem, setDetailItem] = useState<VerifiedCatalogItem | null>(null)
  const [addToLibraryItem, setAddToLibraryItem] = useState<VerifiedCatalogItem | null>(null)

  // Load user libraries
  useEffect(() => {
    const teamId = user?.current_team ?? undefined
    listLibraries(teamId).then(setLibraries).catch(() => {})
  }, [user?.current_team])

  // Resolve the current team's name, used to label the "Add to Team" action
  useEffect(() => {
    if (!user?.current_team_uuid) {
      setCurrentTeamName(null)
      return
    }
    listTeams()
      .then(teams => setCurrentTeamName(teams.find(t => t.uuid === user.current_team_uuid)?.name ?? null))
      .catch(() => {})
  }, [user?.current_team_uuid])

  const navigate = useNavigate()
  const queryClient = useQueryClient()

  // Saving a verified workflow/extraction from Explore creates a reference
  // to the verified item — not a copy. The reference carries the verified
  // mark and validation history. Editing requires making a copy from the
  // editor banner.
  const handleAddToLibrary = (item: VerifiedCatalogItem) => {
    setAddToLibraryItem(item)
  }

  const handleAdoptKB = async (kbUuid: string, teamId?: string | null) => {
    try {
      await adoptKnowledgeBase(kbUuid, undefined, teamId ?? undefined)
      // The My/Team KB lists are TanStack Query-cached (useKnowledgeBases /
      // useScopedKnowledgeBases) — without invalidation the new bookmark only
      // appears after a full page reload.
      queryClient.invalidateQueries({ queryKey: ['knowledgeBases'] })
      toast(
        teamId ? 'Added to your team’s knowledge bases' : 'Added to your knowledge bases',
        'success',
      )
    } catch (err) {
      // A true re-adopt returns 200 with the existing bookmark, so any error
      // here is a real failure — never report it as "already added".
      const message = err instanceof ApiError && err.message
        ? err.message
        : 'Could not add this knowledge base — please try again.'
      throw new Error(message)
    }
  }

  // Keep tab: 'library' so closing the opened item returns to this Explore
  // view instead of falling back to the default Assistant tab.
  const handleTryIt = (item: VerifiedCatalogItem) => {
    if (!item.source_uuid) return
    setDetailItem(null)
    if (item.kind === 'workflow') {
      navigate({
        to: '/',
        search: { mode: undefined, tab: 'library', workflow: item.source_uuid, extraction: undefined, automation: undefined, kb: undefined, project: undefined, workflow_share_token: undefined },
      })
    } else if (item.kind === 'search_set' && item.set_type === 'prompt') {
      // Skills are reusable chat instructions, not field-extraction schemas:
      // open them directly in Chat with the Skill active.
      navigate({
        to: '/',
        search: { mode: 'chat', tab: undefined, workflow: undefined, extraction: undefined, automation: undefined, kb: undefined, project: undefined, workflow_share_token: undefined, skill: item.source_uuid },
      })
    } else if (item.kind === 'search_set') {
      navigate({
        to: '/',
        search: { mode: undefined, tab: 'library', workflow: undefined, extraction: item.source_uuid, automation: undefined, kb: undefined, project: undefined, workflow_share_token: undefined },
      })
    } else if (item.kind === 'knowledge_base') {
      navigate({
        to: '/',
        search: { mode: undefined, tab: 'library', workflow: undefined, extraction: undefined, automation: undefined, kb: item.source_uuid, project: undefined, workflow_share_token: undefined },
      })
    }
  }

  const kindFilters: [KindFilter, string][] = [
    ['', 'All'],
    ['workflow', 'Workflows'],
    ['search_set', 'Extractions & text tools'],
    ['skill', 'Skills'],
    ['knowledge_base', 'Knowledge Bases'],
  ]

  return (
    <>
      <div className="explore-workspace">
        <button type="button" className="explore-collections-toggle" aria-expanded={collectionsOpen} aria-controls="explore-collections" onClick={() => setCollectionsOpen(open => !open)}>{collectionsOpen ? 'Hide collections' : 'Browse collections'}</button>
        <div className="explore-body flex flex-1 min-h-0">
        {/* Sidebar: Collections */}
        <div id="explore-collections" className="explore-collections w-56 shrink-0 border-r border-gray-200 bg-gray-50/50 overflow-y-auto p-3" data-open={collectionsOpen}>
          <button
            aria-pressed={!selectedCollectionId}
            onClick={() => { setSelectedCollectionId(null); setCollectionsOpen(false) }}
            className={`w-full text-left px-3 py-2 rounded-lg text-sm font-medium transition-colors mb-1 ${
              !selectedCollectionId
                ? 'bg-gray-900 text-white'
                : 'text-gray-700 hover:bg-gray-100'
            }`}
          >
            All Items
            <span className={`ml-1.5 text-xs ${!selectedCollectionId ? 'text-gray-300' : 'text-gray-500'}`}>
              {allTotal ?? total}
            </span>
          </button>

          {featuredCollections.length > 0 && (
            <div className="mt-4 mb-2">
              <div className="flex items-center gap-1 px-3 mb-1.5">
                <Star className="h-3 w-3 text-yellow-400 fill-current" />
                <span className="text-xs font-bold text-gray-500 uppercase tracking-wider">Featured</span>
              </div>
              {featuredCollections.map(col => (
                <CollectionLink
                  key={col.id}
                  collection={col}
                  active={selectedCollectionId === col.id}
                  onClick={() => { setSelectedCollectionId(selectedCollectionId === col.id ? null : col.id); setCollectionsOpen(false) }}
                />
              ))}
            </div>
          )}

          {collections.filter(c => !featuredCollections.some(f => f.id === c.id)).length > 0 && (
            <div className="mt-4 mb-2">
              <span className="text-xs font-bold text-gray-500 uppercase tracking-wider px-3">Collections</span>
              <div className="mt-1.5 space-y-0.5">
                {collections
                  .filter(c => !featuredCollections.some(f => f.id === c.id))
                  .map(col => (
                    <CollectionLink
                      key={col.id}
                      collection={col}
                      active={selectedCollectionId === col.id}
                      onClick={() => { setSelectedCollectionId(selectedCollectionId === col.id ? null : col.id); setCollectionsOpen(false) }}
                    />
                  ))}
              </div>
            </div>
          )}
        </div>

        {/* Main content */}
        <div className="min-w-0 flex-1 overflow-y-auto">
          <div className="explore-content p-6 max-w-5xl mx-auto">
            {/* Hero header (no filters active) */}
            {showHero && !activeCollection && (
              <div className="mb-4">
                <div className="flex items-center gap-3 mb-2">
                  <div>
                    <h2 className="text-xl font-bold text-gray-900">Sample library</h2>
                    <p className="text-sm text-gray-500">Starting points, not finished tools. Try one in chat. Saving one here keeps a link to the original; make a copy to change it until it fits your office.</p>
                  </div>
                </div>
              </div>
            )}

            {/* Collection header */}
            {activeCollection && (
              <div className="mb-6">
                <button
                  onClick={() => { setSelectedCollectionId(null); setCollectionsOpen(false) }}
                  className="inline-flex items-center gap-1 text-xs text-gray-500 hover:text-gray-700 mb-2"
                >
                  <ArrowLeft className="h-3 w-3" /> All Items
                </button>
                <div className="flex items-center gap-2">
                  <FolderOpen className="h-5 w-5 text-gray-500" />
                  <h2 className="text-lg font-bold text-gray-900">{activeCollection.title}</h2>
                  {activeCollection.featured && <Star className="h-4 w-4 text-yellow-400 fill-current" />}
                </div>
                {activeCollection.description && (
                  <p className="text-sm text-gray-500 mt-1 ml-7">{activeCollection.description}</p>
                )}
              </div>
            )}

            {/* Search + Filters */}
            <div className="library-catalog-filters">
              <div className="library-catalog-search relative flex-1 min-w-0 basis-[200px] max-w-sm">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-gray-500" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search items..."
                  aria-label="Search catalog items"
                  className="w-full pl-9 pr-3 py-2 text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-200 focus:border-blue-400"
                />
              </div>

              <select className="library-catalog-kind-select" aria-label="Filter catalog by type" value={kindFilter} onChange={event => setKindFilter(event.target.value as KindFilter)}>
                {kindFilters.map(([value, label]) => <option key={value} value={value}>{value === '' ? 'All types' : label}</option>)}
              </select>
              <div className="library-catalog-kind-chips flex flex-wrap items-center gap-1.5">
                {kindFilters.map(([val, label]) => (
                  <button
                    key={val}
                    aria-pressed={kindFilter === val}
                    onClick={() => setKindFilter(val)}
                    className={`px-3 py-1.5 rounded-full text-xs font-medium border transition-colors ${
                      kindFilter === val
                        ? 'bg-gray-900 text-white border-gray-900'
                        : 'bg-white text-gray-600 border-gray-300 hover:bg-gray-50'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <select
                value={qualityFilter}
                onChange={(e) => setQualityFilter(e.target.value as QualityFilter)}
                aria-label="Filter by quality"
                className="px-3 py-1.5 text-xs font-medium border border-gray-300 rounded-lg bg-white text-gray-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-highlight"
              >
                {QUALITY_FILTER_OPTIONS.map(([val, label]) => (
                  <option key={val} value={val}>{label}</option>
                ))}
              </select>

              <div className="library-catalog-sort flex items-center gap-1">
                <ArrowUpDown className="h-3.5 w-3.5 text-gray-500" />
                <select
                  value={sortOption}
                  onChange={(e) => setSortOption(e.target.value as SortOption)}
                  aria-label="Sort items"
                  className="px-2 py-1.5 text-xs font-medium border border-gray-300 rounded-lg bg-white text-gray-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-highlight"
                >
                  {SORT_OPTIONS.map(([val, label]) => (
                    <option key={val} value={val}>{label}</option>
                  ))}
                </select>
              </div>
            </div>

            {/* Active filter chips */}
            {hasActiveFilters && (
              <div className="flex items-center gap-2 mb-4 flex-wrap">
                {tagFilter && (
                  <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs bg-blue-50 text-blue-700 border border-blue-200">
                    <Tag className="h-2.5 w-2.5" /> {tagFilter}
                    <button type="button" onClick={() => setTagFilter('')} aria-label="Remove tag filter" className="hover:text-blue-900 ml-0.5"><X className="h-3 w-3" /></button>
                  </span>
                )}
                {selectedCollectionId && activeCollection && (
                  <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs bg-gray-100 text-gray-700">
                    <FolderOpen className="h-2.5 w-2.5" /> {activeCollection.title}
                    <button type="button" onClick={() => { setSelectedCollectionId(null); setCollectionsOpen(false) }} aria-label="Remove collection filter" className="hover:text-gray-900 ml-0.5"><X className="h-3 w-3" /></button>
                  </span>
                )}
                <button onClick={clearFilters} className="text-xs text-gray-500 hover:text-gray-700 underline">
                  Clear all
                </button>
                <span role="status" aria-live="polite" className="text-xs text-gray-500 ml-auto">{loading ? 'Loading…' : error ? 'Results unavailable' : `${total} result${total !== 1 ? 's' : ''}`}</span>
              </div>
            )}

            {collectionsError && <div role="alert" style={{ color: '#b91c1c', background: '#fef2f2', padding: 'var(--workspace-space-12)', borderRadius: 'var(--workspace-radius-medium)', marginBottom: 'var(--workspace-space-12)' }}>{collectionsError} <button onClick={retryCollections} style={{ textDecoration: 'underline', fontWeight: 600 }}>Retry collections</button></div>}
            {/* Error state */}
            {error && (
              <div role="alert" className="rounded-lg bg-red-50 border border-red-200 px-4 py-3 text-sm text-red-700 mb-4">
                {error}
                <button onClick={refresh} className="ml-2 underline font-medium">Retry</button>
              </div>
            )}

            {/* Loading */}
            {loading ? (
              <div role="status" aria-live="polite" className="flex flex-col items-center justify-center py-20 text-gray-500">
                <Loader2 className="h-8 w-8 animate-spin mb-3" aria-hidden="true" />
                <p className="text-sm">Loading catalog...</p>
              </div>
            ) : error ? null : items.length === 0 ? (
              /* Empty state */
              <div className="text-center py-20">
                <ShieldCheck className="h-14 w-14 text-gray-200 mx-auto mb-4" />
                <h3 className="text-base font-semibold text-gray-700 mb-1">
                  {hasActiveFilters ? 'No matching items' : 'Nothing shared yet'}
                </h3>
                <p className="text-sm text-gray-500 max-w-sm mx-auto">
                  {hasActiveFilters
                    ? 'Try broadening your search or removing some filters.'
                    : 'Workflows, extractions, and knowledge bases that have been reviewed and approved by examiners will appear here.'}
                </p>
                {hasActiveFilters && (
                  <button
                    onClick={clearFilters}
                    className="mt-4 px-4 py-2 text-sm font-medium text-gray-700 bg-white border border-gray-300 rounded-lg hover:bg-gray-50"
                  >
                    Clear filters
                  </button>
                )}
              </div>
            ) : (
              <>
                {/* Featured collections (hero landing only) */}
                {showHero && !activeCollection && featuredCollections.length > 0 && (
                  <details className="library-featured-collections mb-4">
                    <summary className="text-sm font-semibold text-gray-700">Featured collections <span>{featuredCollections.length}</span></summary>
                    <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 260px), 1fr))' }}>
                      {featuredCollections.map(col => (
                        <FeaturedCollectionCard
                          key={col.id}
                          collection={col}
                          onClick={() => { setSelectedCollectionId(col.id); setCollectionsOpen(false) }}
                        />
                      ))}
                    </div>
                  </details>
                )}

                {/* Top-tier spotlight (hero landing only) */}
                {showHero && !activeCollection && topItems.length > 0 && (
                  <div className="mb-8">
                    <div className="flex items-center gap-2 mb-3">
                      <div className="h-4 w-4 rounded-full bg-gradient-to-br from-green-400 to-green-600" />
                      <h3 className="text-sm font-bold text-gray-900">Strong on tested examples</h3>
                      <span className="text-xs text-gray-500">{topRatedCount} items with strong measured results</span>
                    </div>
                    <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 260px), 1fr))' }}>
                      {topItems.map(item => (
                        <CatalogCard
                          key={item.id}
                          item={item}
                          onTagClick={setTagFilter}
                          onClick={() => setDetailItem(item)}
                        />
                      ))}
                    </div>
                  </div>
                )}

                {/* Main grid */}
                <div className="mb-2">
                  {showHero && !activeCollection && topItems.length > 0 && (
                    <h3 className="text-sm font-bold text-gray-900 mb-3">All Items</h3>
                  )}
                  {!showHero && !loading && (
                    <div className="text-xs text-gray-500 mb-3">{total} item{total !== 1 ? 's' : ''}</div>
                  )}
                </div>

                <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 260px), 1fr))' }}>
                  {(showHero && !activeCollection ? otherItems : items).map(item => (
                    <CatalogCard
                      key={item.id}
                      item={item}
                      onTagClick={setTagFilter}
                      onClick={() => setDetailItem(item)}
                    />
                  ))}
                </div>

                {hasMore && (
                  <div className="text-center mt-8">
                    <button
                      onClick={handleLoadMore}
                      disabled={loadingMore}
                      className="inline-flex items-center gap-2 px-6 py-2.5 text-sm font-medium text-gray-700 bg-white border border-gray-300 rounded-lg hover:bg-gray-50 disabled:opacity-50 transition-colors"
                    >
                      {loadingMore ? <><Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> Loading...</> : `Load more (${total - items.length} remaining)`}
                    </button>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>

      </div>
      {/* Item detail modal */}
      {detailItem && (
        <ItemDetailModal
          item={detailItem}
          onClose={() => setDetailItem(null)}
          onAddToLibrary={(itm) => { setDetailItem(null); handleAddToLibrary(itm) }}
          onAdoptKB={handleAdoptKB}
          onTryIt={handleTryIt}
          currentTeamId={user?.current_team ?? null}
          currentTeamName={currentTeamName}
          projectTitle={activeProjectTitle}
          isPinnedToProject={isItemPinned(detailItem)}
          onTogglePinToProject={canPinToProject ? handleTogglePinToProject : undefined}
        />
      )}

      {/* Add to library dialog */}
      {addToLibraryItem && (
        <AddToLibraryDialog
          libraries={libraries.filter(l => l.scope !== 'verified')}
          itemId={addToLibraryItem.item_id}
          itemName={addToLibraryItem.display_name || addToLibraryItem.name}
          onOpen={addToLibraryItem.source_uuid ? () => { const item = addToLibraryItem; setAddToLibraryItem(null); handleTryIt(item) } : undefined}
          kind={addToLibraryItem.kind as LibraryItemKind}
          onClose={() => { setDetailItem(addToLibraryItem); setAddToLibraryItem(null) }}
          onAdded={library => { toast(`Saved to ${library.title}`, 'success') }}
        />
      )}
    </>
  )
}
