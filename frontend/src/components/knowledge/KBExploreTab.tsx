import { CatalogUsage } from '../library/CatalogUsage'
import { useState } from 'react'
import {
  Search, ShieldCheck, BookOpen, FolderOpen, Star, X,
  ArrowUpDown, ArrowLeft, Loader2, Tag, Sparkles, User as UserIcon, Mail,
} from 'lucide-react'
import { QualityBadge } from '../library/QualityBadge'
import { KB_QUALITY_SCORE_HOVER } from './kbScoreFormula'
import { ItemDetailModal } from '../library/ExploreTab'
import { CatalogSignals } from '../library/CatalogSignals'
import { useCatalogBrowser, SORT_OPTIONS, QUALITY_FILTER_OPTIONS, type QualityFilter, type SortOption } from '../library/useCatalogBrowser'
import { adoptKnowledgeBase } from '../../api/knowledge'
import { ApiError } from '../../api/client'
import type {
  VerifiedCatalogItem, VerifiedCollection, AuthorRef,
} from '../../types/library'
import { useToast } from '../../contexts/ToastContext'
import { useWorkspace } from '../../contexts/WorkspaceContext'



// Shared workspace surface and text tokens.
const C = {
  bg: 'var(--workspace-canvas)',
  panel: 'var(--workspace-surface)',
  card: 'var(--workspace-surface)',
  cardHover: 'var(--workspace-hover)',
  border: 'var(--workspace-border)',
  borderHover: 'var(--workspace-border)',
  text: 'var(--workspace-text)',
  textMuted: 'var(--workspace-muted)',
  textDim: 'var(--workspace-muted)',
  textFaint: 'var(--workspace-muted)',
}

// ---------------------------------------------------------------------------
// Dark-mode author chip (the shared AuthorChip is built for light backgrounds)
// ---------------------------------------------------------------------------

function DarkAuthorChip({ author, size = 'sm' }: { author: AuthorRef | null | undefined; size?: 'sm' | 'md' }) {
  if (!author) return null
  const display = author.name || author.email || author.user_id
  const fontSize = 'var(--workspace-font-meta)'
  const iconSize = size === 'sm' ? 10 : 12
  const mailto = author.email ? `mailto:${author.email}?subject=${encodeURIComponent('Question about your knowledge base')}` : null

  const body = (
    <>
      <UserIcon size={iconSize} style={{ flexShrink: 0 }} />
      <span style={{ fontWeight: 500 }}>{display}</span>
      {mailto && <Mail size={iconSize} style={{ flexShrink: 0, opacity: 0.6 }} />}
    </>
  )
  const style: React.CSSProperties = {
    display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
    fontSize, color: 'var(--workspace-muted)',
    background: 'var(--workspace-canvas)',
    padding: "var(--workspace-space-2) var(--workspace-space-8)", borderRadius: 999, lineHeight: 1.4,
    whiteSpace: 'nowrap', maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis',
  }
  if (mailto) {
    return (
      <a href={mailto} onClick={(e) => e.stopPropagation()} style={{ ...style, textDecoration: 'none', cursor: 'pointer' }}>
        {body}
      </a>
    )
  }
  return <span style={style}>{body}</span>
}

// ---------------------------------------------------------------------------
// Tier styling
// ---------------------------------------------------------------------------

// Keyed on the tiers compute_quality_tier emits — the only vocabulary a
// measured item can carry. Colours track QualityBadge's for the same tiers.
const TIER_RING = {
  excellent: '1px solid rgba(74, 222, 128, 0.45)',
  good: '1px solid rgba(96, 165, 250, 0.45)',
  fair: '1px solid rgba(250, 204, 21, 0.4)',
} as const

const TIER_ICON = {
  excellent: 'var(--workspace-success)',
  good: 'var(--workspace-info)',
  fair: 'var(--workspace-warning)',
} as const


// ---------------------------------------------------------------------------
// Featured collection card
// ---------------------------------------------------------------------------

function FeaturedCollectionCard({ collection, onClick }: { collection: VerifiedCollection; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="group"
      style={{
        display: 'flex', flexDirection: 'column', textAlign: 'left',
        padding: 'var(--workspace-space-16)', borderRadius: 'var(--workspace-radius-large)',
        backgroundColor: C.card, border: `1px solid ${C.border}`,
        cursor: 'pointer', transition: 'all 0.15s', fontFamily: 'inherit',
      }}
      onMouseEnter={e => {
        e.currentTarget.style.backgroundColor = C.cardHover
        e.currentTarget.style.borderColor = C.borderHover
      }}
      onMouseLeave={e => {
        e.currentTarget.style.backgroundColor = C.card
        e.currentTarget.style.borderColor = C.border
      }}
    >
      <div style={{ display: 'flex', alignItems: 'start', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-6)' }}>
        <div style={{
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          height: 32, width: 32, borderRadius: 'var(--workspace-radius-medium)',
          backgroundColor: 'rgba(234, 179, 8, 0.15)', color: 'var(--workspace-warning)', flexShrink: 0,
        }}>
          <Star size={16} fill="currentColor" />
        </div>
        <h3 style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 700, color: C.text, flex: 1, minWidth: 0, margin: 0, lineHeight: 1.3 }}>
          {collection.title}
        </h3>
      </div>
      {collection.description && (
        <p style={{ fontSize: 'var(--workspace-font-meta)', color: C.textDim, margin: "0 0 var(--workspace-space-12) 0", lineHeight: 1.4 }}>
          {collection.description}
        </p>
      )}
      <span style={{ marginTop: 'auto', fontSize: 'var(--workspace-font-meta)', fontWeight: 500, color: C.textFaint }}>
        {(collection.visible_count ?? collection.item_ids.length)} item{(collection.visible_count ?? collection.item_ids.length) !== 1 ? 's' : ''}
      </span>
    </button>
  )
}

// ---------------------------------------------------------------------------
// Catalog card (KB-specific)
// ---------------------------------------------------------------------------

function KBCatalogCard({
  item, onTagClick, onClick,
}: {
  item: VerifiedCatalogItem
  onTagClick: (tag: string) => void
  onClick: () => void
}) {
  // An asserted tier gets neither ring nor colour: the badge renders
  // assertions in neutral and the card must not out-claim it.
  const measuredTier = item.quality_tier && !item.quality_asserted && !item.regression_pending_review
    ? (item.quality_tier as keyof typeof TIER_RING)
    : null
  const tierBorder = (measuredTier && TIER_RING[measuredTier]) || `1px solid ${C.border}`
  const tierIconColor = (measuredTier && TIER_ICON[measuredTier]) || C.textFaint

  return (
    <article
      style={{
        display: 'flex', flexDirection: 'column', textAlign: 'left',
        padding: 'var(--workspace-space-16)', borderRadius: 'var(--workspace-radius-large)',
        backgroundColor: C.card, border: tierBorder,
        cursor: 'pointer', transition: 'all 0.15s', fontFamily: 'inherit',
      }}
      onMouseEnter={e => {
        e.currentTarget.style.backgroundColor = C.cardHover
      }}
      onMouseLeave={e => {
        e.currentTarget.style.backgroundColor = C.card
      }}
    >
      <div style={{ display: 'flex', alignItems: 'start', gap: 'var(--workspace-space-6)', marginBottom: 'var(--workspace-space-6)' }}>
        <ShieldCheck size={14} style={{ color: tierIconColor, flexShrink: 0, marginTop: 'var(--workspace-space-2)' }} />
        <button type="button" onClick={onClick} style={{ minHeight: 'var(--workspace-control-height)', fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: C.text, flex: 1, minWidth: 0, lineHeight: 1.3, textAlign: 'left', background: 'transparent', border: 0, padding: 0, cursor: 'pointer' }}>
          {item.display_name || item.name}
        </button>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', flexWrap: 'wrap', marginBottom: 'var(--workspace-space-8)' }}>
        <span style={{
          display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
          fontSize: 'var(--workspace-font-meta)', padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-small)',
          backgroundColor: 'rgba(56, 189, 248, 0.12)', color: 'var(--workspace-info)',
          border: '1px solid rgba(56, 189, 248, 0.25)',
        }}>
          <BookOpen size={11} />
          Knowledge Base
        </span>
        <QualityBadge
          tier={item.quality_tier}
          score={item.quality_score}
          testCaseCount={item.test_case_count}
          lastValidatedAt={item.last_validated_at}
          title={KB_QUALITY_SCORE_HOVER}
          asserted={item.quality_asserted}
          regressionPending={item.regression_pending_review}
          variant="catalog"
        />
        <CatalogSignals item={item} style={{ fontSize: 'var(--workspace-font-meta)', color: C.textFaint }} />
      </div>

      <p style={{ fontSize: 'var(--workspace-font-control)', color: 'var(--workspace-muted)', margin: "0 0 var(--workspace-space-12)", lineHeight: 1.5 }}>{item.description || 'Purpose not described.'}</p>
      <CatalogUsage item={item} compact />

      {item.created_by && (
        <div style={{ marginBottom: 'var(--workspace-space-8)' }}>
          <DarkAuthorChip author={item.created_by} />
        </div>
      )}

      {(item.total_sources != null || item.total_chunks != null) && (
        <div style={{ display: 'flex', gap: 'var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', color: C.textFaint, marginBottom: 'var(--workspace-space-8)' }}>
          {item.total_sources != null && (
            <span>{item.total_sources} source{item.total_sources !== 1 ? 's' : ''}</span>
          )}
          {item.total_chunks != null && (
            <span>{item.total_chunks.toLocaleString()} chunks</span>
          )}
        </div>
      )}

      {item.tags.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-4)', marginTop: 'auto', paddingTop: 'var(--workspace-space-6)' }}>
          {item.tags.slice(0, 4).map((tag, i) => (
            <button type="button"
              key={i}
              onClick={(e) => { e.stopPropagation(); onTagClick(tag) }}
              style={{
                fontSize: 'var(--workspace-font-meta)', padding: "1px var(--workspace-space-6)", borderRadius: 999,
                backgroundColor: 'var(--workspace-canvas)', color: 'var(--workspace-muted)',
                cursor: 'pointer', transition: 'background-color 0.15s',
              }}
            >
              {tag}
            </button>
          ))}
          {item.tags.length > 4 && (
            <span style={{ fontSize: 'var(--workspace-font-meta)', color: C.textFaint }}>+{item.tags.length - 4}</span>
          )}
        </div>
      )}
    </article>
  )
}

// ---------------------------------------------------------------------------
// Sidebar collection link
// ---------------------------------------------------------------------------

function CollectionLink({
  collection, active, onClick,
}: {
  collection: VerifiedCollection
  active: boolean
  onClick: () => void
}) {
  return (
    <button
      aria-pressed={active}
      onClick={onClick}
      style={{
        width: '100%', textAlign: 'left', padding: "var(--workspace-space-8) var(--workspace-space-12)", borderRadius: 'var(--workspace-radius-medium)',
        fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
        backgroundColor: active ? 'var(--workspace-canvas)' : 'transparent',
        color: active ? 'var(--workspace-text)' : C.textMuted,
        border: 'none', cursor: 'pointer',
        display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-6)',
        transition: 'background-color 0.15s',
      }}
      onMouseEnter={e => { if (!active) e.currentTarget.style.backgroundColor = 'var(--workspace-canvas)' }}
      onMouseLeave={e => { if (!active) e.currentTarget.style.backgroundColor = 'transparent' }}
    >
      <FolderOpen size={13} style={{ color: active ? 'var(--workspace-muted)' : C.textFaint, flexShrink: 0, marginTop: 'var(--workspace-space-2)' }} />
      <span style={{ flex: 1, minWidth: 0, lineHeight: 1.3 }}>{collection.title}</span>
      {collection.featured && (
        <Star size={11} fill="currentColor" style={{ color: active ? 'var(--workspace-warning)' : 'var(--workspace-warning)', flexShrink: 0, marginTop: 'var(--workspace-space-4)' }} />
      )}
      <span style={{ fontSize: 'var(--workspace-font-meta)', color: active ? 'var(--workspace-muted)' : C.textFaint, flexShrink: 0, marginTop: 1 }}>
        {collection.visible_count ?? collection.item_ids.length}
      </span>
    </button>
  )
}

// ---------------------------------------------------------------------------
// Main KBExploreTab
// ---------------------------------------------------------------------------

interface KBExploreTabProps {
  /** Called after a verified KB has been adopted into the user's library, so the parent can refresh its My KBs list. */
  onAdopted?: () => void
}

export function KBExploreTab({ onAdopted }: KBExploreTabProps) {
  const { toast } = useToast()
  const { activateKB } = useWorkspace()

  const {
    items, total, allTotal, featuredCollections, regularCollections,
    loading, loadingMore, error, collectionsError, retryCollections,
    searchQuery, setSearchQuery, qualityFilter, setQualityFilter,
    tagFilter, setTagFilter, sortOption, setSortOption, selectedCollectionId, setSelectedCollectionId,
    refresh, handleLoadMore, hasMore, activeCollection, clearFilters, hasActiveFilters, showHero,
    topItems, topRatedCount, otherItems,
  } = useCatalogBrowser({
    lockedKind: 'knowledge_base',
    loadErrorMessage: 'Failed to load knowledge bases. Please try again.',
    onLoadMoreError: (m) => toast(m, 'error'),
  })

  const [detailItem, setDetailItem] = useState<VerifiedCatalogItem | null>(null)

  const handleAdoptKB = async (kbUuid: string) => {
    try {
      await adoptKnowledgeBase(kbUuid)
      toast('Added to your knowledge bases', 'success')
      onAdopted?.()
    } catch (err) {
      // A true re-adopt returns 200 with the existing bookmark, so any error
      // here is a real failure — never report it as "already added".
      const message = err instanceof ApiError && err.message
        ? err.message
        : 'Could not add this knowledge base — please try again.'
      throw new Error(message)
    }
  }

  const handleTryIt = (item: VerifiedCatalogItem) => {
    if (!item.source_uuid) return
    setDetailItem(null)
    activateKB(item.source_uuid, item.display_name || item.name)
  }


  return (
    <>
      <div style={{
        display: 'flex', flex: 1, minHeight: 0,
        backgroundColor: C.bg, color: C.text,
      }}>
        {/* Sidebar: Collections */}
        {featuredCollections.length + regularCollections.length > 0 && <div style={{
          width: 224, flexShrink: 0,
          borderRight: `1px solid ${C.border}`,
          backgroundColor: C.panel,
          overflowY: 'auto', padding: 'var(--workspace-space-12)',
        }}
          className="hidden md:block"
        >
          <button
            aria-pressed={!selectedCollectionId}
            onClick={() => setSelectedCollectionId(null)}
            style={{
              width: '100%', textAlign: 'left', padding: "var(--workspace-space-8) var(--workspace-space-12)", borderRadius: 'var(--workspace-radius-medium)',
              fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
              backgroundColor: !selectedCollectionId ? 'var(--workspace-canvas)' : 'transparent',
              color: !selectedCollectionId ? 'var(--workspace-text)' : C.textMuted,
              border: 'none', cursor: 'pointer', marginBottom: 'var(--workspace-space-4)',
              display: 'flex', alignItems: 'center', justifyContent: 'space-between',
            }}
          >
            <span>All Knowledge Bases</span>
            <span style={{ fontSize: 'var(--workspace-font-meta)', color: !selectedCollectionId ? 'var(--workspace-muted)' : C.textFaint }}>{allTotal ?? total}</span>
          </button>

          {featuredCollections.length > 0 && (
            <div style={{ marginTop: 'var(--workspace-space-16)', marginBottom: 'var(--workspace-space-8)' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)', padding: "0 var(--workspace-space-12)", marginBottom: 'var(--workspace-space-6)' }}>
                <Star size={10} fill="currentColor" style={{ color: 'var(--workspace-warning)' }} />
                <span style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 700, color: C.textFaint, textTransform: 'uppercase', letterSpacing: '0.08em' }}>
                  Featured
                </span>
              </div>
              {featuredCollections.map(col => (
                <CollectionLink
                  key={col.id}
                  collection={col}
                  active={selectedCollectionId === col.id}
                  onClick={() => setSelectedCollectionId(selectedCollectionId === col.id ? null : col.id)}
                />
              ))}
            </div>
          )}

          {regularCollections.length > 0 && (
            <div style={{ marginTop: 'var(--workspace-space-16)', marginBottom: 'var(--workspace-space-8)' }}>
              <span style={{
                fontSize: 'var(--workspace-font-meta)', fontWeight: 700, color: C.textFaint,
                textTransform: 'uppercase', letterSpacing: '0.08em', padding: "0 var(--workspace-space-12)",
              }}>
                Collections
              </span>
              <div style={{ marginTop: 'var(--workspace-space-6)', display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-2)' }}>
                {regularCollections.map(col => (
                  <CollectionLink
                    key={col.id}
                    collection={col}
                    active={selectedCollectionId === col.id}
                    onClick={() => setSelectedCollectionId(selectedCollectionId === col.id ? null : col.id)}
                  />
                ))}
              </div>
            </div>
          )}
        </div>}

        {/* Main content */}
        <div style={{ flex: 1, minWidth: 0, overflowY: 'auto' }}>
          <div className="catalog-content" style={{ padding: 'var(--workspace-space-24)', maxWidth: 1024, margin: '0 auto' }}>
            {/* Hero header */}
            {showHero && !activeCollection && (
              <div style={{ marginBottom: 'var(--workspace-space-24)' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)', marginBottom: 'var(--workspace-space-6)' }}>
                  <div style={{
                    display: 'flex', alignItems: 'center', justifyContent: 'center',
                    height: 40, width: 40, borderRadius: 'var(--workspace-radius-large)',
                    background: 'var(--workspace-canvas)',
                    color: 'var(--workspace-text)',
                  }}>
                    <Sparkles size={20} />
                  </div>
                  <div>
                    <h2 style={{ fontSize: 'var(--workspace-font-page-title)', fontWeight: 700, color: 'var(--workspace-text)', margin: 0 }}>
                      Sample knowledge bases
                    </h2>
                    <p style={{ fontSize: 'var(--workspace-font-control)', color: C.textDim, margin: "var(--workspace-space-2) 0 0" }}>
                      Starting points shared with everyone. Review a knowledge base's sources and measured quality, then try it in chat and keep your own copy.
                    </p>
                    <p style={{ fontSize: 'var(--workspace-font-meta)', color: C.textFaint, margin: "var(--workspace-space-4) 0 0" }}>
                      Built one that works for you? Share it from Mine — it doesn't need to be finished.
                    </p>
                  </div>
                </div>
              </div>
            )}

            {/* Collection header */}
            {activeCollection && (
              <div style={{ marginBottom: 'var(--workspace-space-20)' }}>
                <button
                  onClick={() => setSelectedCollectionId(null)}
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                    fontSize: 'var(--workspace-font-meta)', color: C.textDim, background: 'transparent',
                    border: 'none', cursor: 'pointer', marginBottom: 'var(--workspace-space-6)', fontFamily: 'inherit',
                  }}
                >
                  <ArrowLeft size={12} /> All Knowledge Bases
                </button>
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)' }}>
                  <FolderOpen size={18} style={{ color: C.textDim }} />
                  <h2 style={{ fontSize: 'var(--workspace-font-section-title)', fontWeight: 700, color: 'var(--workspace-text)', margin: 0 }}>
                    {activeCollection.title}
                  </h2>
                  {activeCollection.featured && (
                    <Star size={14} fill="currentColor" style={{ color: 'var(--workspace-warning)' }} />
                  )}
                </div>
                {activeCollection.description && (
                  <p style={{ fontSize: 'var(--workspace-font-control)', color: C.textDim, marginTop: 'var(--workspace-space-4)', marginLeft: 26 }}>
                    {activeCollection.description}
                  </p>
                )}
              </div>
            )}

            {/* Search + Filters */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)', marginBottom: 'var(--workspace-space-16)', flexWrap: 'wrap' }}>
              <div style={{ position: 'relative', flex: 1, minWidth: 200, maxWidth: 360 }}>
                <Search size={16} style={{
                  position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)',
                  color: C.textFaint, pointerEvents: 'none',
                }} aria-hidden="true" />
                <input
                  type="search"
                  aria-label="Search knowledge bases"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search knowledge bases..."
                  style={{
                    width: '100%', padding: "7px var(--workspace-space-12) 7px var(--workspace-space-32)",
                    fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
                    backgroundColor: C.card, color: C.text,
                    border: `1px solid ${C.border}`, borderRadius: 'var(--workspace-radius-medium)',
                    boxSizing: 'border-box',
                  }}
                />
              </div>

              <select
                aria-label="Filter by quality tier"
                value={qualityFilter}
                onChange={(e) => setQualityFilter(e.target.value as QualityFilter)}
                style={{
                  padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 500, fontFamily: 'inherit',
                  border: `1px solid ${C.border}`, borderRadius: 'var(--workspace-radius-medium)',
                  backgroundColor: C.card, color: C.textMuted, cursor: 'pointer',
                }}
              >
                {QUALITY_FILTER_OPTIONS.map(([val, label]) => (
                  <option key={val} value={val}>{label}</option>
                ))}
              </select>

              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)' }}>
                <ArrowUpDown size={13} style={{ color: C.textFaint }} aria-hidden="true" />
                <select
                  aria-label="Sort knowledge bases"
                  value={sortOption}
                  onChange={(e) => setSortOption(e.target.value as SortOption)}
                  style={{
                    padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 500, fontFamily: 'inherit',
                    border: `1px solid ${C.border}`, borderRadius: 'var(--workspace-radius-medium)',
                    backgroundColor: C.card, color: C.textMuted, cursor: 'pointer',
                  }}
                >
                  {SORT_OPTIONS.map(([val, label]) => (
                    <option key={val} value={val}>{label}</option>
                  ))}
                </select>
              </div>
            </div>

            {/* Active filter chips */}
            {hasActiveFilters && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-16)', flexWrap: 'wrap' }}>
                {tagFilter && (
                  <span style={{
                    display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                    padding: "var(--workspace-space-4) var(--workspace-space-12)", borderRadius: 999, fontSize: 'var(--workspace-font-meta)',
                    backgroundColor: 'rgba(56, 189, 248, 0.12)', color: 'var(--workspace-info)',
                    border: '1px solid rgba(56, 189, 248, 0.25)',
                  }}>
                    <Tag size={10} aria-hidden="true" /> {tagFilter}
                    <button
                      type="button"
                      aria-label={`Remove tag filter ${tagFilter}`}
                      onClick={() => setTagFilter('')}
                      style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'inherit', marginLeft: 'var(--workspace-space-2)', display: 'flex', padding: 0 }}
                    >
                      <X size={11} aria-hidden="true" />
                    </button>
                  </span>
                )}
                {selectedCollectionId && activeCollection && (
                  <span style={{
                    display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                    padding: "var(--workspace-space-4) var(--workspace-space-12)", borderRadius: 999, fontSize: 'var(--workspace-font-meta)',
                    backgroundColor: 'var(--workspace-canvas)', color: C.text,
                  }}>
                    <FolderOpen size={10} aria-hidden="true" /> {activeCollection.title}
                    <button
                      type="button"
                      aria-label={`Remove collection filter ${activeCollection.title}`}
                      onClick={() => setSelectedCollectionId(null)}
                      style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'inherit', marginLeft: 'var(--workspace-space-2)', display: 'flex', padding: 0 }}
                    >
                      <X size={11} aria-hidden="true" />
                    </button>
                  </span>
                )}
                <button
                  onClick={clearFilters}
                  style={{
                    fontSize: 'var(--workspace-font-meta)', color: C.textDim, background: 'transparent',
                    border: 'none', cursor: 'pointer', textDecoration: 'underline', fontFamily: 'inherit',
                  }}
                >
                  Clear all
                </button>
                <span role="status" aria-live="polite" style={{ fontSize: 'var(--workspace-font-meta)', color: C.textFaint, marginLeft: 'auto' }}>
                  {loading ? 'Loading…' : error ? 'Results unavailable' : `${total} result${total !== 1 ? 's' : ''}`}
                </span>
              </div>
            )}

            {collectionsError && <div role="alert" style={{ color: '#b91c1c', background: '#fef2f2', padding: 'var(--workspace-space-12)', borderRadius: 'var(--workspace-radius-medium)', marginBottom: 'var(--workspace-space-12)' }}>{collectionsError} <button onClick={retryCollections} style={{ textDecoration: 'underline', fontWeight: 600 }}>Retry collections</button></div>}
            {/* Error state */}
            {error && (
              <div role="alert" style={{
                borderRadius: 'var(--workspace-radius-medium)', padding: "var(--workspace-space-12) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)',
                color: 'var(--workspace-danger)', backgroundColor: 'rgba(239, 68, 68, 0.1)',
                border: '1px solid rgba(239, 68, 68, 0.25)', marginBottom: 'var(--workspace-space-16)',
              }}>
                {error}
                <button
                  type="button"
                  onClick={refresh}
                  style={{
                    marginLeft: 'var(--workspace-space-8)', textDecoration: 'underline', fontWeight: 500,
                    color: 'inherit', background: 'transparent', border: 'none', cursor: 'pointer', fontFamily: 'inherit',
                  }}
                >
                  Retry
                </button>
              </div>
            )}

            {/* Loading */}
            {loading ? (
              <div role="status" aria-live="polite" style={{
                display: 'flex', flexDirection: 'column', alignItems: 'center',
                justifyContent: 'center', padding: '80px 0', color: C.textFaint,
              }}>
                <Loader2 size={28} style={{ animation: 'spin 1s linear infinite', marginBottom: 'var(--workspace-space-12)' }} aria-hidden="true" />
                <p style={{ fontSize: 'var(--workspace-font-control)', margin: 0 }}>Loading knowledge bases...</p>
              </div>
            ) : error ? null : items.length === 0 ? (
              <div role="status" aria-live="polite" style={{ textAlign: 'center', padding: "80px var(--workspace-space-16)" }}>
                <BookOpen size={48} style={{ color: '#404040', margin: "0 auto var(--workspace-space-16)" }} aria-hidden="true" />
                <h3 style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: C.text, marginBottom: 'var(--workspace-space-4)' }}>
                  {hasActiveFilters ? 'No matching knowledge bases' : 'No knowledge bases shared yet'}
                </h3>
                <p style={{ fontSize: 'var(--workspace-font-control)', color: C.textDim, maxWidth: 340, margin: '0 auto' }}>
                  {hasActiveFilters
                    ? 'Try broadening your search or removing some filters.'
                    : 'Knowledge bases that have been reviewed and approved by examiners will appear here.'}
                </p>
                {hasActiveFilters && (
                  <button
                    type="button"
                    onClick={clearFilters}
                    style={{
                      marginTop: 'var(--workspace-space-16)', padding: "var(--workspace-space-6) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
                      color: C.text, backgroundColor: C.card,
                      border: `1px solid ${C.border}`, borderRadius: 'var(--workspace-radius-medium)', cursor: 'pointer',
                    }}
                  >
                    Clear filters
                  </button>
                )}
              </div>
            ) : (
              <>
                {/* Featured collections (hero landing only) */}
                {showHero && !activeCollection && featuredCollections.length > 0 && (
                  <div style={{ marginBottom: 28 }}>
                    <h3 style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 700, color: C.text, marginBottom: 'var(--workspace-space-12)' }}>
                      Featured Collections
                    </h3>
                    <div style={{ display: 'grid', gap: 'var(--workspace-space-12)', gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 260px), 1fr))' }}>
                      {featuredCollections.map(col => (
                        <FeaturedCollectionCard
                          key={col.id}
                          collection={col}
                          onClick={() => setSelectedCollectionId(col.id)}
                        />
                      ))}
                    </div>
                  </div>
                )}

                {/* Top-tier spotlight */}
                {showHero && !activeCollection && topItems.length > 0 && (
                  <div style={{ marginBottom: 28 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-12)' }}>
                      <div style={{
                        height: 14, width: 14, borderRadius: 999,
                        background: 'var(--workspace-canvas)',
                      }} />
                      <h3 style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 700, color: C.text, margin: 0 }}>
                        Strong on tested examples
                      </h3>
                      <span style={{ fontSize: 'var(--workspace-font-meta)', color: C.textFaint }}>
                        {topRatedCount} items with strong measured results
                      </span>
                    </div>
                    <div style={{ display: 'grid', gap: 'var(--workspace-space-12)', gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 260px), 1fr))' }}>
                      {topItems.map(item => (
                        <KBCatalogCard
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
                <div style={{ marginBottom: 'var(--workspace-space-6)' }}>
                  {showHero && !activeCollection && topItems.length > 0 && (
                    <h3 style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 700, color: C.text, marginBottom: 'var(--workspace-space-12)' }}>All Items</h3>
                  )}
                  {!showHero && !loading && (
                    <div role="status" aria-live="polite" style={{ fontSize: 'var(--workspace-font-meta)', color: C.textFaint, marginBottom: 'var(--workspace-space-12)' }}>
                      {total} item{total !== 1 ? 's' : ''}
                    </div>
                  )}
                </div>

                <div style={{ display: 'grid', gap: 'var(--workspace-space-12)', gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 260px), 1fr))' }}>
                  {(showHero && !activeCollection ? otherItems : items).map(item => (
                    <KBCatalogCard
                      key={item.id}
                      item={item}
                      onTagClick={setTagFilter}
                      onClick={() => setDetailItem(item)}
                    />
                  ))}
                </div>

                {hasMore && (
                  <div style={{ textAlign: 'center', marginTop: 28 }}>
                    <button
                      type="button"
                      onClick={handleLoadMore}
                      disabled={loadingMore}
                      style={{
                        display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-8)',
                        padding: "var(--workspace-space-8) var(--workspace-space-20)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
                        color: C.text, backgroundColor: C.card,
                        border: `1px solid ${C.border}`, borderRadius: 'var(--workspace-radius-medium)',
                        cursor: loadingMore ? 'default' : 'pointer',
                        opacity: loadingMore ? 0.6 : 1,
                      }}
                    >
                      {loadingMore ? (
                        <>
                          <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} aria-hidden="true" />
                          Loading...
                        </>
                      ) : `Load more (${total - items.length} remaining)`}
                    </button>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>

      {detailItem && (
        <ItemDetailModal
          item={detailItem}
          onClose={() => setDetailItem(null)}
          onAddToLibrary={() => {}}
          onAdoptKB={handleAdoptKB}
          onTryIt={handleTryIt}
        />
      )}
    </>
  )
}
