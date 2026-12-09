import { WorkspaceSectionHeader } from '../shared/WorkspaceSectionHeader'
import { SavedScopeHint } from '../shared/SavedScopeHint'
import { useState, useEffect, useCallback, useRef } from 'react'
import { Plus, Loader2, ArrowLeft, X, FileText, Globe, MessageSquare, AlertCircle, AlertTriangle, CheckCircle2, Users, ShieldCheck, Send, Tag, Check, Download, Upload, HelpCircle, Pencil, Pin, PinOff, FolderKanban, ChevronDown, ChevronRight, RefreshCw, RotateCcw, Copy, ShieldAlert } from 'lucide-react'
import { useKBTabCounts, useKnowledgeBases, useScopedKnowledgeBases } from '../../hooks/useKnowledgeBases'
import { describeSourceCurrency, formatCurrencyDateTime, shortHash } from '../knowledge/sourceCurrency'
import { WebSourceRefreshBar } from '../knowledge/WebSourceRefreshBar'
import { useProjectPins } from '../../hooks/useProjectPins'
import { useWorkspace } from '../../contexts/WorkspaceContext'
import { useAuth } from '../../hooks/useAuth'
import { useTeams } from '../../hooks/useTeams'
import * as api from '../../api/knowledge'
import { listOrganizationsFlat } from '../../api/organizations'
import { MAX_NAME_LENGTH, normalizeName } from '../../utils/nameValidation'
import type { Organization } from '../../api/organizations'
import type { KnowledgeBase, KnowledgeBaseDetail, KnowledgeBaseSource, KBScope } from '../../types/knowledge'
import { inFlightText, isInFlight, settleReprocesses, startMessage, type TrackedReprocess } from '../knowledge/kbSourceReprocess'
import { AddUrlsModal } from '../knowledge/AddUrlsModal'
import { KBSourceReviewFindings } from '../knowledge/KBSourceReviewFindings'
import { DocumentPickerModal } from '../knowledge/DocumentPickerModal'
import { KBSearchBar } from '../knowledge/KBSearchBar'
import { describeKBAvailability } from '../knowledge/kbAvailability'
import { KBGridView } from '../knowledge/KBGridView'
import { KBValidationPanel } from '../knowledge/KBValidationPanel'
import { KBSourceInspectorModal } from '../knowledge/KBSourceInspectorModal'
import { sourceDisplayName } from '../knowledge/sourceName'
import { KBExploreTab } from '../knowledge/KBExploreTab'
import { CreateKBModal } from '../knowledge/CreateKBModal'
import { KBTrustBanner } from '../knowledge/KBTrustBanner'
import { KnowledgeExplainer } from './KnowledgeExplainer'
import { ExplainerPill } from './AutomationsPanel'
import { ShareWithTeamDialog } from '../library/ShareWithTeamDialog'
import { useToast } from '../../contexts/ToastContext'
import { ShareLabel } from '../../lib/catalogLabels'
import { useConfirm } from '../shared/useConfirm'
import { SharedKBDeleteDialog, type SharedKBDeleteChoice } from '../shared/SharedKBDeleteDialog'
import { OptimizedBadge, VerifiedBadge } from '../knowledge/KBTrustBadges'

type TabKey = 'mine' | 'team' | 'explore'
const TABS: { key: TabKey; label: string }[] = [
  { key: 'mine', label: 'Mine' },
  { key: 'team', label: 'Team' },
  { key: 'explore', label: 'Sample library' },
]

const STATUS_BADGE: Record<string, { label: string; color: string; bg: string }> = {
  empty: { label: 'Empty', color: '#4b5563', bg: '#f3f4f6' },
  building: { label: 'Building', color: '#92400e', bg: '#fef3c7' },
  ready: { label: 'Available', color: '#15803d', bg: '#dcfce7' },
  error: { label: 'Error', color: '#b91c1c', bg: '#fef2f2' },
}

const SOURCE_STATUS: Record<string, { icon: typeof CheckCircle2; color: string }> = {
  pending: { icon: Loader2, color: '#6b7280' },
  processing: { icon: Loader2, color: 'var(--workspace-warning)' },
  ready: { icon: CheckCircle2, color: '#15803d' },
  error: { icon: AlertCircle, color: '#b91c1c' },
  held: { icon: ShieldAlert, color: '#d97706' },
}

export function KnowledgePanel() {
  const { activateKB, activeProjectUuid, activeProjectTitle, activeProjectRole } = useWorkspace()
  const { user } = useAuth()
  const { teams, currentTeam } = useTeams()
  const { toast, toasts, dismiss } = useToast()
  const { knowledgeBases, create, remove, transferToTeam, refresh } = useKnowledgeBases()
  const projectPins = useProjectPins(activeProjectUuid)
  // Inside a project, default to showing only the KBs pinned to it; "Show all"
  // escapes the scope. Reset to scoped when the project changes.
  const [projectScoped, setProjectScoped] = useState(true)
  useEffect(() => { setProjectScoped(true) }, [activeProjectUuid])
  const canPin = !!activeProjectUuid && activeProjectRole !== 'viewer'
  const isProjectScoped = !!activeProjectUuid && projectScoped

  const handleTogglePin = async (canonicalUuid: string) => {
    try {
      if (projectPins.isPinned('knowledge_base', canonicalUuid)) {
        await projectPins.unpin('knowledge_base', canonicalUuid)
        toast('Unpinned from project', 'success')
      } else {
        await projectPins.pin('knowledge_base', canonicalUuid)
        toast('Pinned to project', 'success')
      }
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Failed to update pin', 'error')
    }
  }
  const [sharedDeleteTarget, setSharedDeleteTarget] = useState<KnowledgeBase | null>(null)
  const confirm = useConfirm()
  const [activeTab, setActiveTab] = useState<TabKey>('mine')
  const [search, setSearch] = useState('')
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([])
  const handleTabKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    let nextIndex = index
    if (e.key === 'ArrowRight') nextIndex = (index + 1) % TABS.length
    else if (e.key === 'ArrowLeft') nextIndex = (index - 1 + TABS.length) % TABS.length
    else if (e.key === 'Home') nextIndex = 0
    else if (e.key === 'End') nextIndex = TABS.length - 1
    else return
    e.preventDefault()
    setActiveTab(TABS[nextIndex].key)
    setSearch('')
    tabRefs.current[nextIndex]?.focus()
  }
  const [creating, setCreating] = useState(false)
  const [allOrgs, setAllOrgs] = useState<Organization[]>([])
  const [showOrgsModal, setShowOrgsModal] = useState(false)
  const [savingOrgs, setSavingOrgs] = useState(false)
  const [selectedOrgIds, setSelectedOrgIds] = useState<string[]>([])

  // Used for adopt/removeRef in the scoped views
  const scopedMine = useScopedKnowledgeBases({ scope: 'mine' })
  const tabCounts = useKBTabCounts(isProjectScoped ? projectPins.idsByType('knowledge_base') : undefined)

  const isExaminerOrAdmin = !!(user?.is_examiner || user?.is_admin)

  // Load orgs for badges/assignment
  useEffect(() => {
    if (isExaminerOrAdmin) {
      listOrganizationsFlat().then(data => setAllOrgs(data.organizations)).catch(() => {})
    }
  }, [isExaminerOrAdmin])
  const [error, setError] = useState<string | null>(null)
  const [selectedKB, setSelectedKB] = useState<KnowledgeBaseDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const detailRequest = useRef(0)
  const detailTarget = useRef<string | null>(null)
  const sourceRequests = useRef(new Set<string>())
  const [pendingSources, setPendingSources] = useState(new Set<string>())
  const [sourceActionError, setSourceActionError] = useState<string | null>(null)
  const closeDetail = () => {
    detailTarget.current = null
    detailRequest.current++
    setSelectedKB(null)
    setDetailLoading(false)
  }
  const [showUrlModal, setShowUrlModal] = useState(false)
  const [showDocPicker, setShowDocPicker] = useState(false)
  const [showExplainer, setShowExplainer] = useState(false)
  const [addingDocs, setAddingDocs] = useState(false)
  const [addingUrls, setAddingUrls] = useState(false)
  const [editingTitle, setEditingTitle] = useState(false)
  const [titleDraft, setTitleDraft] = useState('')
  const [editingDescription, setEditingDescription] = useState(false)
  const [descriptionDraft, setDescriptionDraft] = useState('')
  const [savingDescription, setSavingDescription] = useState(false)
  const [inspectingSource, setInspectingSource] = useState<KnowledgeBaseSource | null>(null)
  const [showCreateModal, setShowCreateModal] = useState(false)
  // Collapsible detail sections. Collapsing Validation also lifts the inner
  // scroll cap on the Sources list so long source lists become fully visible.
  const [detailView, setDetailView] = useState<'sources' | 'validation'>('sources')
  const [sourcesCollapsed, setSourcesCollapsed] = useState(false)
  const [sourceSearch, setSourceSearch] = useState('')
  const [sourceFilter, setSourceFilter] = useState<'all' | 'attention'>('all')
  const titleInputRef = useRef<HTMLInputElement | null>(null)
  const cancelTitleEdit = useRef(false)
  // Single commit path for the inline KB title editor: every exit from edit
  // mode (Enter, the check button, or tabbing/clicking away) routes through the
  // input's onBlur to here, so the edit is saved instead of silently discarded.
  // Escape sets cancelTitleEdit to bail out without saving.
  const commitTitle = async () => {
    setEditingTitle(false)
    if (cancelTitleEdit.current) {
      cancelTitleEdit.current = false
      return
    }
    const t = normalizeName(titleDraft)
    if (selectedKB && t && t !== selectedKB.title) {
      try {
        await api.updateKnowledgeBase(selectedKB.uuid, { title: t })
        setSelectedKB(prev => prev && prev.uuid === selectedKB?.uuid ? { ...prev, title: t } : prev)
        toast('Title updated', 'success')
        refresh()
      } catch (err) {
        console.error('Failed to rename KB:', err)
        toast(err instanceof Error ? err.message : 'Failed to rename', 'error')
      }
    }
  }

  const handleCreate = async (title: string, description: string) => {
    setCreating(true)
    setError(null)
    try {
      const kb = await create(title, description || undefined)
      // Created from inside a project: auto-pin so it shows in the project's
      // Knowledge tab (pins are the only project↔KB link). A fresh KB is never
      // a reference, so its own uuid is the canonical pin target.
      if (canPin) {
        try {
          await projectPins.pin('knowledge_base', kb.uuid)
        } catch (err) {
          console.error('Failed to pin new KB to project:', err)
        }
      }
      setShowCreateModal(false)
      loadDetail(kb.uuid)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create')
      throw err
    } finally {
      setCreating(false)
    }
  }

  const loadDetail = useCallback(async (uuid: string) => {
    const request = ++detailRequest.current
    detailTarget.current = uuid
    setDetailLoading(true)
    setVerificationSubmitted(false)
    try {
      const detail = await api.getKnowledgeBase(uuid)
      if (request === detailRequest.current) setSelectedKB(detail)
    } catch (err) {
      console.error('Failed to load KB:', err)
      if (request === detailRequest.current) toast(err instanceof Error ? err.message : 'Failed to open knowledge base', 'error')
    } finally {
      if (request === detailRequest.current) setDetailLoading(false)
    }
  }, [toast])

  useEffect(() => () => { detailTarget.current = null; detailRequest.current++ }, [])

  // Mutation completion refreshes only the KB still being viewed. It must
  // not behave like navigation when a user has opened a different KB.
  const refreshSelectedDetail = useCallback(async (uuid: string) => {
    if (detailTarget.current !== uuid) return
    try {
      const detail = await api.getKnowledgeBase(uuid)
      if (detailTarget.current === uuid) setSelectedKB(current => current?.uuid === uuid ? detail : current)
    } catch {
      if (detailTarget.current === uuid) setSourceActionError('The change was accepted, but source details could not refresh. Reopen this KB to refresh its status.')
    }
  }, [])

  // Refresh server-derived quality without closing the active validation view.
  const refreshValidationSummary = useCallback(async (uuid: string) => {
    try {
      const detail = await api.getKnowledgeBase(uuid)
      setSelectedKB(current => current?.uuid === uuid ? detail : current)
      refresh()
    } catch {
      toast('Results are ready, but the summary could not refresh. Reopen this knowledge base to retry.', 'error')
    }
  }, [refresh, toast])

  // A different KB starts with both detail sections expanded
  useEffect(() => {
    setDetailView('sources')
    setSourcesCollapsed(false)
    setSourceSearch('')
    setSourceFilter('all')
    setSourceActionError(null)
    setRenamingSourceUuid(null)
    setRenameDraft('')
    setInspectingSource(null)
  }, [selectedKB?.uuid])

  // Sources still being chunked and embedded by a worker. Tracked separately
  // from kb.status because a KB can report "ready" from an earlier build while
  // newly added sources are still pending.
  const inFlightSources = (selectedKB?.sources ?? []).filter(isInFlight)
  const inFlightCount = inFlightSources.length

  // Sources the user reprocessed (or refreshed) here, followed until they
  // settle so the outcome is announced — the row alone changes quietly.
  const [reprocessing, setReprocessing] = useState<Record<string, TrackedReprocess>>({})
  useEffect(() => { setReprocessing({}) }, [selectedKB?.uuid])
  useEffect(() => {
    if (!selectedKB || Object.keys(reprocessing).length === 0) return
    const { remaining, settled } = settleReprocesses(reprocessing, selectedKB.sources ?? [])
    if (settled.length === 0) return
    setReprocessing(remaining)
    for (const r of settled) {
      const chunks = `${r.chunkCount} ${r.chunkCount === 1 ? 'chunk' : 'chunks'}`
      if (r.held) {
        toast(`“${r.name}” was held again — the page has hidden or AI-addressed text you haven’t reviewed. It was not indexed.`, 'error')
      } else if (r.unchanged) {
        toast(`“${r.name}” re-fetched — the page is unchanged, so its ${chunks} were kept.`, 'success')
      } else if (r.ok) {
        toast(`“${r.name}” reprocessed — ${chunks}, indexed just now.`, 'success')
      } else if (r.keptPrevious) {
        setSourceActionError(`Re-fetching “${r.name}” failed: ${r.error}. It still answers from its previous text; use Refresh to try again.`)
      } else {
        setSourceActionError(`Reprocessing “${r.name}” failed: ${r.error}. Use Try again on the source to retry.`)
      }
    }
  }, [selectedKB, reprocessing, toast])

  // A page held for review is announced once, when it settles held, so the
  // user who added it hears about it even if the row is scrolled away.
  const heldSeen = useRef<Set<string> | null>(null)
  useEffect(() => { heldSeen.current = null }, [selectedKB?.uuid])
  const kbSources = selectedKB?.sources
  useEffect(() => {
    const sources = kbSources
    if (!sources) return
    const held = sources.filter(s => (s.review_findings?.length ?? 0) > 0)
    if (heldSeen.current === null) {
      // First load of this KB: already-held rows speak for themselves.
      heldSeen.current = new Set(held.map(s => s.uuid))
      return
    }
    const fresh = held.filter(s => !heldSeen.current!.has(s.uuid) && !reprocessing[s.uuid])
    for (const s of held) heldSeen.current.add(s.uuid)
    if (fresh.length === 1) {
      const name = fresh[0].custom_name || fresh[0].url_title || fresh[0].url || 'A page'
      toast(`“${name}” was held for review: it contains hidden or AI-addressed text. Review it in the sources list before adding it.`, 'error')
    } else if (fresh.length > 1) {
      toast(`${fresh.length} pages were held for review: they contain hidden or AI-addressed text. Review them in the sources list before adding them.`, 'error')
    }
  }, [kbSources, reprocessing, toast])

  // Poll while the KB is building or any source is still indexing
  const pollingKbUuid = selectedKB?.uuid
  const pollingKbStatus = selectedKB?.status
  useEffect(() => {
    if (!pollingKbUuid) return
    if (pollingKbStatus !== 'building' && inFlightCount === 0) return
    let cancelled = false
    const interval = setInterval(async () => {
      try {
        const detail = await api.getKnowledgeBase(pollingKbUuid)
        if (cancelled || detailTarget.current !== pollingKbUuid) return
        setSelectedKB(current => current?.uuid === pollingKbUuid ? detail : current)
        if (detail.status !== 'building') {
          refresh()
        }
      } catch { /* ignore */ }
    }, 3000)
    return () => { cancelled = true; clearInterval(interval) }
  }, [pollingKbUuid, pollingKbStatus, inFlightCount, refresh])

  const handleDelete = async (uuid: string) => {
    const kb = scopedMine.knowledgeBases.find((k: KnowledgeBase) => k.uuid === uuid)
    if (kb?.shared_with_team) {
      setSharedDeleteTarget(kb)
      return
    }
    const ok = await confirm({
      title: 'Delete knowledge base?',
      message: (
        <>
          Are you sure you want to delete <strong>{kb?.title || 'this knowledge base'}</strong>? Indexed content will be removed and chats referencing it may lose context. This cannot be undone.
        </>
      ),
      confirmLabel: 'Delete',
      destructive: true,
    })
    if (!ok) return
    try {
      await remove(uuid)
      if (detailTarget.current === uuid) closeDetail()
      toast('Knowledge base deleted', 'success')
    } catch (err) {
      console.error('Failed to delete KB:', err)
      toast(err instanceof Error ? err.message : 'Failed to delete knowledge base', 'error')
    }
  }

  // Clone lands an owned, editable copy in My Knowledge Bases (sources re-ingest in the
  // background, so it opens in 'building' status).
  const handleClone = async (uuid: string) => {
    if (cloning) return
    setCloning(true)
    try {
      const clone = await api.cloneKnowledgeBase(uuid)
      const newUuid = (clone as { uuid?: string }).uuid
      toast('Knowledge base cloned — sources are re-indexing', 'success')
      refresh()
      if (newUuid) {
        setActiveTab('mine')
        loadDetail(newUuid)
      }
    } catch (err) {
      console.error('Failed to clone KB:', err)
      toast(err instanceof Error ? err.message : 'Failed to clone knowledge base', 'error')
    } finally {
      setCloning(false)
    }
  }

  const handleSharedDeleteChoice = async (choice: SharedKBDeleteChoice) => {
    const kb = sharedDeleteTarget
    if (!kb) return
    try {
      if (choice === 'transfer') {
        await transferToTeam(kb.uuid)
        if (detailTarget.current === kb.uuid) closeDetail()
        toast('Moved to Team Library', 'success')
      } else {
        await remove(kb.uuid, 'unshare_and_delete')
        if (detailTarget.current === kb.uuid) closeDetail()
        toast('Knowledge base deleted', 'success')
      }
      setSharedDeleteTarget(null)
    } catch (err) {
      console.error('Failed to delete/transfer KB:', err)
      toast(err instanceof Error ? err.message : 'Operation failed', 'error')
    }
  }

  const handleAddDocuments = async (docUuids: string[]) => {
    if (!selectedKB || docUuids.length === 0) return
    setAddingDocs(true)
    try {
      const result = await api.addDocumentsToKB(selectedKB.uuid, docUuids)
      const n = result?.added ?? docUuids.length
      if (n === 0) {
        toast('Those documents are already in this knowledge base', 'info')
      } else {
        toast(`Added ${n} document${n === 1 ? '' : 's'} — indexing in background`, 'success')
      }
      await refreshSelectedDetail(selectedKB.uuid)
      refresh()
    } catch (err) {
      console.error('Failed to add documents:', err)
      throw err
    } finally {
      setAddingDocs(false)
    }
  }

  const handleAddFolder = async (folderUuid: string, includeSubfolders: boolean) => {
    if (!selectedKB) return
    setAddingDocs(true)
    try {
      const result = await api.addFolderToKB(selectedKB.uuid, folderUuid, includeSubfolders)
      const n = result?.added ?? 0
      if (n === 0) {
        toast('No new documents found in that folder', 'info')
      } else {
        toast(`Added ${n} document${n === 1 ? '' : 's'} from folder — indexing in background`, 'success')
      }
      await refreshSelectedDetail(selectedKB.uuid)
      refresh()
    } catch (err) {
      console.error('Failed to add folder:', err)
      throw err
    } finally {
      setAddingDocs(false)
    }
  }

  const handleAddUrls = async (urls: string[], crawlEnabled = false, maxCrawlPages = 5, allowedDomains = '') => {
    if (!selectedKB) return
    setAddingUrls(true)
    return api.addUrlsToKB(selectedKB.uuid, urls, crawlEnabled, maxCrawlPages, allowedDomains)
      .then((result) => {
        const n = result?.added ?? urls.length
        const skipped = result?.skipped ?? 0
        const plural = (c: number) => (c === 1 ? '' : 's')
        if (n === 0 && skipped > 0) {
          // Nothing was fetched: re-adding an existing URL is a no-op. Say so —
          // a silent "Added 2" here sent one user on a fruitless refresh loop.
          toast(
            `${skipped} URL${plural(skipped)} already in this KB — nothing was fetched. Use the ↻ button on a source to re-fetch its page.`,
            'info',
          )
        } else if (skipped > 0) {
          toast(
            `Queued ${n} URL${plural(n)} for retrieval${crawlEnabled ? " and crawling" : ""}. ${skipped} already in this KB and not re-fetched.`,
            'success',
          )
        } else {
          toast(`Queued ${n} URL${plural(n)} for retrieval${crawlEnabled ? " and crawling" : ""}.`, 'success')
        }
        refreshSelectedDetail(selectedKB.uuid)
        refresh()
      })
      .catch(err => {
        console.error('Failed to add URLs:', err)
        throw err
      })
      .finally(() => setAddingUrls(false))
  }

  // Add URLs' "Fetch & check" path: the reviewed pages were queued from the
  // text the user saw (#1022), not fetched again.
  const handleUrlsCommitted = (added: number) => {
    if (!selectedKB) return
    // Optimistically set status to building so the poller starts
    setSelectedKB(prev => prev ? { ...prev, status: 'building' } : prev)
    toast(`Adding ${added} page${added === 1 ? '' : 's'} — indexing in the background`, 'success')
    refreshSelectedDetail(selectedKB.uuid)
    refresh()
  }

  const sourceName = (source: KnowledgeBaseSource) =>
    source.custom_name || source.document_title || source.url_title || source.url || 'Source'

  const runSourceAction = async (source: KnowledgeBaseSource, action: 'refresh' | 'reprocess' | 'remove') => {
    if (!selectedKB) return
    const kbUuid = selectedKB.uuid
    const key = `${kbUuid}:${source.uuid}`
    if (sourceRequests.current.has(key)) return
    sourceRequests.current.add(key)
    setPendingSources(new Set(sourceRequests.current))
    setSourceActionError(null)
    try {
      if (action === 'remove') {
        await api.removeKBSource(kbUuid, source.uuid)
        toast(`Removed “${sourceName(source)}” from this KB.`, 'success')
      } else {
        let mode: api.KBSourceReprocessMode
        if (action === 'refresh') {
          await api.refreshKBSource(kbUuid, source.uuid)
          mode = 'refetch'
        } else mode = (await api.reprocessKBSource(kbUuid, source.uuid)).mode
        if (detailTarget.current === kbUuid) {
          setSelectedKB(prev => prev?.uuid === kbUuid ? {
            ...prev, status: 'building',
            sources: prev.sources.map(s => s.uuid === source.uuid ? { ...s, status: 'pending' as const, error_message: undefined } : s),
          } : prev)
          setReprocessing(prev => ({ ...prev, [source.uuid]: { mode, name: sourceName(source) } }))
        }
        toast(startMessage(mode, sourceName(source)), 'info')
      }
      await refreshSelectedDetail(kbUuid)
      refresh()
    } catch (err) {
      const message = `Could not ${action} “${sourceName(source)}”: ${err instanceof Error ? err.message : 'Source service unavailable'}`
      if (detailTarget.current === kbUuid) setSourceActionError(message)
      else toast(message, 'error')
    } finally {
      sourceRequests.current.delete(key)
      setPendingSources(new Set(sourceRequests.current))
    }
  }

  const handleReprocessSource = (source: KnowledgeBaseSource) => runSourceAction(source, 'reprocess')
  const handleRefreshSource = (source: KnowledgeBaseSource) => runSourceAction(source, 'refresh')
  const handleRemoveSource = (source: KnowledgeBaseSource) => runSourceAction(source, 'remove')

  /** Add a page held for review (hidden or AI-addressed text) anyway. */
  const handleAcceptReview = async (source: KnowledgeBaseSource) => {
    if (!selectedKB) return
    const kbUuid = selectedKB.uuid
    try {
      await api.acceptKBSourceReview(kbUuid, source.uuid)
      setSelectedKB(prev => prev?.uuid === kbUuid ? {
        ...prev,
        status: 'building',
        sources: prev.sources.map(s => s.uuid === source.uuid
          ? { ...s, status: 'pending' as const, review_findings: [] } : s),
      } : prev)
      setReprocessing(prev => ({ ...prev, [source.uuid]: { mode: 'refetch', name: sourceName(source) } }))
      toast('Adding the page — it is fetched again and indexed as it is now', 'success')
      await refreshSelectedDetail(kbUuid)
      refresh()
    } catch (err) {
      console.error('Failed to accept source review:', err)
      toast(err instanceof Error ? err.message : 'Failed to add the page', 'error')
    }
  }

  const [renamingSourceUuid, setRenamingSourceUuid] = useState<string | null>(null)
  const [renameDraft, setRenameDraft] = useState('')
  const [savingRename, setSavingRename] = useState(false)

  const beginRenameSource = (source: KnowledgeBaseSource) => {
    const current =
      source.custom_name
      || (source.source_type === 'url' ? (source.url_title || source.url || '') : (source.document_title || ''))
    setSourceActionError(null)
    setRenamingSourceUuid(source.uuid)
    setRenameDraft(current || '')
  }

  const cancelRenameSource = () => {
    setRenamingSourceUuid(null)
    setRenameDraft('')
    setSavingRename(false)
  }

  const handleRenameSource = async () => {
    if (!selectedKB || !renamingSourceUuid || savingRename) return
    const sourceUuid = renamingSourceUuid
    const current = selectedKB.sources.find(s => s.uuid === sourceUuid)
    const previous = current?.custom_name || ''
    const next = renameDraft.trim()
    if (next === previous) {
      cancelRenameSource()
      return
    }
    setSavingRename(true)
    setSourceActionError(null)
    // Optimistic update so the row reflects the new name immediately
    setSelectedKB(prev => prev && prev.uuid === selectedKB?.uuid ? {
      ...prev,
      sources: prev.sources.map(s => s.uuid === sourceUuid ? { ...s, custom_name: next || null } : s),
    } : prev)
    try {
      const updated = await api.renameKBSource(selectedKB.uuid, sourceUuid, next)
      setSelectedKB(prev => prev && prev.uuid === selectedKB?.uuid ? {
        ...prev,
        sources: prev.sources.map(s => s.uuid === sourceUuid ? {
          ...s,
          custom_name: updated.custom_name ?? null,
        } : s),
      } : prev)
      toast(next ? 'Source renamed' : 'Custom name cleared', 'success')
      if (detailTarget.current === selectedKB.uuid) cancelRenameSource()
    } catch (err) {
      console.error('Failed to rename source:', err)
      if (detailTarget.current === selectedKB.uuid) setSourceActionError(`Could not rename this source: ${err instanceof Error ? err.message : 'Service unavailable'}. Your draft is preserved; retry Save name.`)
      // Revert on failure
      setSelectedKB(prev => prev && prev.uuid === selectedKB?.uuid ? {
        ...prev,
        sources: prev.sources.map(s => s.uuid === sourceUuid ? { ...s, custom_name: previous || null } : s),
      } : prev)
    } finally {
      setSavingRename(false)
    }
  }

  const handleChat = () => {
    if (!selectedKB) return
    activateKB(selectedKB.uuid, selectedKB.title)
  }

  const [shareDialogKB, setShareDialogKB] = useState<KnowledgeBase | null>(null)
  const sharingRequest = useRef(false)
  const [sharing, setSharing] = useState(false)
  // Sharing a KB flips its flag within the team that owns it — there is no
  // destination to choose, but the dialog should still say which team. Same
  // resolution as the backend's notification: the KB's team, else current.
  const shareTeamName = (kb: KnowledgeBase) =>
    kb.team_id
      ? teams.find((t) => t.id === kb.team_id || t.uuid === kb.team_id)?.name
      : currentTeam?.name

  const setTeamSharing = async (kb: KnowledgeBase, desired: boolean, comment?: string) => {
    if (sharingRequest.current || kb.can_manage === false) return
    sharingRequest.current = true
    const version = detailRequest.current
    setSharing(true)
    try {
      const result = await api.shareKnowledgeBase(kb.uuid, desired, comment)
      if (version === detailRequest.current) setSelectedKB(prev => prev?.uuid === kb.uuid ? { ...prev, shared_with_team: result.shared_with_team } : prev)
      if (detailTarget.current === kb.uuid) void refreshSelectedDetail(kb.uuid)
      void refresh()
    } finally {
      sharingRequest.current = false
      setSharing(false)
    }
  }

  const handleToggleShare = async (kb: KnowledgeBase) => {
    if (sharingRequest.current || kb.can_manage === false || kb.team_owned) return
    if (!kb.shared_with_team) {
      setShareDialogKB(kb)
      return
    }
    try {
      await setTeamSharing(kb, false)
      toast('Unshared from team', 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Failed to update team sharing. Try again.', 'error')
    }
  }

  const confirmShareKB = async (comment: string) => {
    if (!shareDialogKB) return
    // Reject to the dialog so a failed request retains its note and destination.
    await setTeamSharing(shareDialogKB, true, comment || undefined)
    const teamName = shareTeamName(shareDialogKB)
    toast(teamName ? `Shared with ${teamName}` : 'Shared with team', 'success')
    setShareDialogKB(null)
  }

  useEffect(() => {
    detailTarget.current = null
    detailRequest.current++
    setSelectedKB(null)
    setDetailLoading(false)
    setShareDialogKB(null)
    setShowUrlModal(false)
    setShowDocPicker(false)
    setInspectingSource(null)
  }, [user?.user_id, user?.current_team])

  const handleOpenOrgsModal = () => {
    if (!selectedKB) return
    setSelectedOrgIds(selectedKB.organization_ids || [])
    setShowOrgsModal(true)
  }

  const handleSaveOrgs = async () => {
    if (!selectedKB) return
    setSavingOrgs(true)
    try {
      await api.setKBOrganizations(selectedKB.uuid, selectedOrgIds)
      toast('Org visibility updated', 'success')
      refreshSelectedDetail(selectedKB.uuid)
      refresh()
      setShowOrgsModal(false)
    } catch (err) {
      console.error('Failed to update org visibility:', err)
      toast(err instanceof Error ? err.message : 'Failed to update org visibility', 'error')
    } finally {
      setSavingOrgs(false)
    }
  }

  // Export / Import state
  const [exporting, setExporting] = useState(false)
  const [cloning, setCloning] = useState(false)
  const [importing, setImporting] = useState(false)
  const importInputRef = useRef<HTMLInputElement | null>(null)

  const handleExport = async () => {
    if (!selectedKB) return
    setExporting(true)
    try {
      await api.downloadKBExport(selectedKB.uuid, selectedKB.title)
    } catch (err) {
      console.error('Failed to export KB:', err)
      toast(err instanceof Error ? err.message : 'Failed to export knowledge base', 'error')
    } finally {
      setExporting(false)
    }
  }

  const handleImportFile = async (file: File) => {
    setImporting(true)
    try {
      const text = await file.text()
      let payload: api.KBExportPayload
      try {
        payload = JSON.parse(text) as api.KBExportPayload
      } catch {
        throw new Error('Invalid JSON file')
      }
      if (!payload || typeof payload !== 'object' || !Array.isArray(payload.sources)) {
        throw new Error('File is not a valid knowledge base export')
      }
      const result = await api.importKnowledgeBase(payload)
      toast(`Imported "${result.title}" with ${result.imported_sources} source${result.imported_sources === 1 ? '' : 's'}`, 'success')
      refresh()
      loadDetail(result.uuid)
    } catch (err) {
      console.error('Failed to import KB:', err)
      toast(err instanceof Error ? err.message : 'Failed to import knowledge base', 'error')
    } finally {
      setImporting(false)
      if (importInputRef.current) importInputRef.current.value = ''
    }
  }

  // Verification modal state
  const [verifyKB, setVerifyKB] = useState<KnowledgeBase | null>(null)
  const [verifySummary, setVerifySummary] = useState('')
  const [verifyDescription, setVerifyDescription] = useState('')
  const [verifyCategory, setVerifyCategory] = useState('')
  const [submittingVerify, setSubmittingVerify] = useState(false)
  const [verificationSubmitted, setVerificationSubmitted] = useState(false)

  const openVerifyModal = (kb: KnowledgeBase) => {
    setVerifySummary('')
    setVerifyDescription('')
    setVerifyCategory('')
    setVerifyKB(kb)
  }

  const handleSubmitVerification = async () => {
    if (!verifyKB) return
    const kbUuid = verifyKB.uuid
    setSubmittingVerify(true)
    try {
      await api.submitKBForVerification(kbUuid, {
        summary: verifySummary || undefined,
        description: verifyDescription || undefined,
        category: verifyCategory || undefined,
      })
      setVerifyKB(null)
      setVerifySummary('')
      setVerifyDescription('')
      setVerifyCategory('')
      setVerificationSubmitted(true)
      toast('Sent — an examiner will look it over', 'success')
      if (detailTarget.current === kbUuid) refreshSelectedDetail(kbUuid)
      refresh()
    } catch (err) {
      console.error('Failed to share with everyone:', err)
      toast(err instanceof Error ? err.message : 'Failed to share with everyone', 'error')
    } finally {
      setSubmittingVerify(false)
    }
  }

  const shareDialogJSX = shareDialogKB ? (
    <ShareWithTeamDialog
      busy={sharing}
      itemName={shareDialogKB.title}
      teamName={shareTeamName(shareDialogKB)}
      onCancel={() => setShareDialogKB(null)}
      onConfirm={confirmShareKB}
    />
  ) : null

  const verifyModalJSX = verifyKB ? (
    <div style={{
      position: 'fixed', inset: 0, backgroundColor: 'rgba(0,0,0,0.5)',
      display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000,
    }}>
      <div style={{
        backgroundColor: 'var(--workspace-canvas)', borderRadius: 'var(--workspace-radius-large)', padding: 'var(--workspace-space-24)', width: 400,
        border: '1px solid var(--workspace-border)', maxHeight: '80vh', overflowY: 'auto',
      }}>
        <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: 'var(--workspace-text)', marginBottom: 'var(--workspace-space-4)' }}>
          <ShareLabel />
        </div>
        <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)', marginBottom: 'var(--workspace-space-16)' }}>
          {verifyKB.title}
        </div>
        <label htmlFor="verify-summary" style={{ display: 'block', fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: 'var(--workspace-muted)', marginBottom: 'var(--workspace-space-4)' }}>Summary</label>
        <input
          id="verify-summary"
          value={verifySummary}
          onChange={e => setVerifySummary(e.target.value)}
          placeholder="Brief summary of this knowledge base"
          style={{
            width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
            backgroundColor: 'var(--workspace-surface)', border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
            color: 'var(--workspace-text)', marginBottom: 'var(--workspace-space-12)', boxSizing: 'border-box',
          }}
        />
        <label htmlFor="verify-description" style={{ display: 'block', fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: 'var(--workspace-muted)', marginBottom: 'var(--workspace-space-4)' }}>Description</label>
        <textarea
          id="verify-description"
          value={verifyDescription}
          onChange={e => setVerifyDescription(e.target.value)}
          placeholder="Detailed description, intended use, etc."
          rows={3}
          style={{
            width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
            backgroundColor: 'var(--workspace-surface)', border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
            color: 'var(--workspace-text)', marginBottom: 'var(--workspace-space-12)', resize: 'vertical',
            boxSizing: 'border-box',
          }}
        />
        <label htmlFor="verify-category" style={{ display: 'block', fontSize: 'var(--workspace-font-meta)', fontWeight: 600, color: 'var(--workspace-muted)', marginBottom: 'var(--workspace-space-4)' }}>Category</label>
        <input
          id="verify-category"
          value={verifyCategory}
          onChange={e => setVerifyCategory(e.target.value)}
          placeholder="e.g. Legal, Medical, Research"
          style={{
            width: '100%', padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit',
            backgroundColor: 'var(--workspace-surface)', border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
            color: 'var(--workspace-text)', marginBottom: 'var(--workspace-space-16)', boxSizing: 'border-box',
          }}
        />
        <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', justifyContent: 'flex-end' }}>
          <button
            onClick={() => setVerifyKB(null)}
            style={{
              padding: "var(--workspace-space-6) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
              color: 'var(--workspace-muted)', backgroundColor: 'transparent', border: '1px solid var(--workspace-border)',
              borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
            }}
          >
            Cancel
          </button>
          <button
            onClick={handleSubmitVerification}
            disabled={submittingVerify}
            style={{
              padding: "var(--workspace-space-6) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
              color: 'var(--highlight-text-color, #000)',
              backgroundColor: 'var(--highlight-color, #eab308)',
              border: 'none', borderRadius: 'var(--workspace-radius-small)',
              cursor: submittingVerify ? 'default' : 'pointer',
              opacity: submittingVerify ? 0.6 : 1,
            }}
          >
            {submittingVerify ? 'Submitting...' : 'Submit'}
          </button>
        </div>
      </div>
    </div>
  ) : null

  // Detail view
  if (selectedKB) {
    const badge = STATUS_BADGE[selectedKB.status] || STATUS_BADGE.empty
    // Manage rights come from the backend's own gate (owner / examiner on a
    // verified KB / team manager / admin). Without this, a viewer on e.g. an
    // adopted verified catalog KB could walk the whole add-source flow and only
    // hit "You don't have permission to manage this knowledge base." on submit.
    const canManageKB = selectedKB.can_manage !== false
    const shareDisabledReason = !canManageKB ? "You don't have permission to manage this knowledge base."
      : selectedKB.team_owned ? 'Team-owned knowledge bases remain shared with their team.'
      : !selectedKB.team_id && !currentTeam ? 'Join or select a team before sharing.' : undefined
    const noManageReason = "You don't have permission to manage this knowledge base."
    // A ready KB with zero indexed chunks has nothing to retrieve — chatting
    // with it only produces a misleading "still indexing" reply.
    // Indexed text answers whatever else is going on: a source being
    // refreshed (or whose refresh failed) keeps its previous chunks, so a
    // "building" KB with chunks is still worth asking.
    const canChatKB = selectedKB.total_chunks > 0 && selectedKB.status !== 'empty'
    // Export serializes the KB's sources. With none it downloads a file nobody
    // can use — the backend refuses it now, so say why before the click.
    const hasSources = selectedKB.total_sources > 0
    const needsAttention = (source: KnowledgeBaseSource) => source.status !== 'ready'
      || !!source.truncated || !!source.ingestion_warning_text
      || source.document_exists === false || !!source.currency?.last_refresh_error
    const attentionCount = selectedKB.sources.filter(needsAttention).length
    const sourceQuery = sourceSearch.trim().toLowerCase()
    const visibleSources = selectedKB.sources.filter(source =>
      (sourceFilter === 'all' || needsAttention(source)) &&
      [source.custom_name, source.document_title, source.url_title, source.url, source.source_reference, source.uuid]
        .some(value => value?.toLowerCase().includes(sourceQuery)))

    return (
      <>
      <div className="knowledge-surface" style={{ height: '100%', display: 'flex', flexDirection: 'column', background: 'var(--workspace-canvas)', position: 'relative' }}>
        {/* Header */}
        <div
          style={{
            flexWrap: 'wrap',
            minHeight: 54,
            backgroundColor: 'var(--workspace-surface)',
            boxShadow: '0 0px 23px -8px rgb(211, 211, 211)',
            padding: "var(--workspace-space-12) var(--workspace-space-12)",
            display: 'flex',
            alignItems: 'center',
            gap: 'var(--workspace-space-8)',
            flexShrink: 0,
            zIndex: 300,
            position: 'relative',
          }}
        >
          <button
            type="button"
            aria-label="Back to knowledge bases"
            onClick={() => { closeDetail(); setEditingTitle(false); refresh() }}
            style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', display: 'flex' }}
          >
            <ArrowLeft size={18} style={{ color: 'var(--workspace-muted)' }} />
          </button>
          {editingTitle ? (
            <div
              style={{ flex: '1 1 140px', display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-4)', minWidth: 0 }}
            >
              <input
                ref={titleInputRef}
                autoFocus
                aria-label="Knowledge base title"
                value={titleDraft}
                maxLength={MAX_NAME_LENGTH}
                onChange={e => setTitleDraft(e.target.value)}
                onBlur={commitTitle}
                onKeyDown={e => {
                  if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur() }
                  else if (e.key === 'Escape') { cancelTitleEdit.current = true; e.currentTarget.blur() }
                }}
                style={{
                  flex: 1, fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, fontFamily: 'inherit',
                  color: 'var(--workspace-text)', backgroundColor: 'var(--workspace-surface)',
                  border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
                  padding: "var(--workspace-space-2) var(--workspace-space-8)", minWidth: 0,
                }}
              />
              <button
                type="button"
                aria-label="Save title"
                // Keep focus on the input through mousedown, then blur on click so
                // the commit runs exactly once via onBlur (no double-save).
                onMouseDown={e => e.preventDefault()}
                onClick={() => titleInputRef.current?.blur()}
                style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-4)', display: 'flex' }}
              >
                <Check size={16} style={{ color: '#15803d' }} />
              </button>
            </div>
          ) : (
            <div style={{ flex: '1 1 140px', minWidth: 0, display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)' }}>
              <span
                onClick={canManageKB ? () => { setTitleDraft(selectedKB.title); setEditingTitle(true) } : undefined}
                title={canManageKB ? 'Click to rename' : noManageReason}
                style={{
                  fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: 'var(--workspace-text)',
                  overflowWrap: 'anywhere', whiteSpace: 'normal',
                  cursor: canManageKB ? 'text' : 'default', borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-2) 0",
                  minWidth: 0,
                }}
              >
                {selectedKB.title}
              </span>
              {canManageKB && (
                <button
                  type="button"
                  aria-label="Edit title"
                  onClick={() => { setTitleDraft(selectedKB.title); setEditingTitle(true) }}
                  title="Edit title"
                  style={{
                    background: 'transparent', border: 'none', cursor: 'pointer',
                    padding: 'var(--workspace-space-2)', display: 'flex', color: 'var(--workspace-muted)', flexShrink: 0,
                  }}
                >
                  <Pencil size={13} />
                </button>
              )}
            </div>
          )}
          {selectedKB.shared_with_team && (
            <span style={{
              fontSize: 'var(--workspace-font-meta)', fontWeight: 600, padding: "1px var(--workspace-space-6)", borderRadius: 'var(--workspace-radius-medium)',
              color: 'var(--workspace-success)', backgroundColor: 'var(--workspace-success-surface)',
            }}>
              Team
            </span>
          )}
          {selectedKB.verified && <VerifiedBadge />}
          <OptimizedBadge kb={selectedKB} withTime />
          <span
            style={{
              fontSize: 'var(--workspace-font-meta)', fontWeight: 600, padding: "var(--workspace-space-2) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-large)',
              color: badge.color, backgroundColor: badge.bg,
            }}
          >
            {badge.label}
          </span>
        </div>

        {detailLoading ? (
          <div role="status" aria-live="polite" style={{ textAlign: 'center', padding: 40, color: 'var(--workspace-muted)' }}>
            <Loader2 aria-hidden="true" style={{ width: 20, height: 20, margin: '0 auto', animation: 'spin 1s linear infinite' }} />
            <span style={{ position: 'absolute', width: 1, height: 1, padding: 0, margin: -1, overflow: 'hidden', clip: 'rect(0 0 0 0)', border: 0 }}>Loading knowledge base…</span>
          </div>
        ) : (
          <div style={{ flex: 1, overflowY: 'auto', padding: "var(--workspace-space-12) var(--workspace-space-12) 84px" }}>
            {/* Description */}
            <div style={{ marginBottom: 'var(--workspace-space-12)' }}>
              {editingDescription ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-6)' }}>
                  <textarea
                    autoFocus
                    aria-label="Knowledge base description"
                    value={descriptionDraft}
                    onChange={e => setDescriptionDraft(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === 'Escape') {
                        e.preventDefault()
                        setEditingDescription(false)
                      } else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                        e.preventDefault()
                        ;(e.currentTarget.form as HTMLFormElement | null)?.requestSubmit()
                      }
                    }}
                    placeholder="Describe what this knowledge base contains, who it's for, and how to use it."
                    rows={4}
                    maxLength={5000}
                    disabled={savingDescription}
                    style={{
                      width: '100%', fontSize: 'var(--workspace-font-control)', fontFamily: 'inherit', lineHeight: 1.5,
                      color: 'var(--workspace-text)', backgroundColor: 'var(--workspace-canvas)',
                      border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
                      padding: "var(--workspace-space-8) var(--workspace-space-12)",
                      resize: 'vertical', minHeight: 80,
                    }}
                  />
                  <div style={{ display: 'flex', gap: 'var(--workspace-space-6)', justifyContent: 'flex-end' }}>
                    <button
                      onClick={() => setEditingDescription(false)}
                      disabled={savingDescription}
                      style={{
                        padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontFamily: 'inherit',
                        color: 'var(--workspace-text)', background: 'transparent',
                        border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
                      }}
                    >
                      Cancel
                    </button>
                    <button
                      onClick={async () => {
                        const next = descriptionDraft.trim()
                        const current = selectedKB.description || ''
                        if (next === current) { setEditingDescription(false); return }
                        setSavingDescription(true)
                        try {
                          await api.updateKnowledgeBase(selectedKB.uuid, { description: next })
                          setSelectedKB(prev => prev && prev.uuid === selectedKB?.uuid ? { ...prev, description: next } : prev)
                          refresh()
                          setEditingDescription(false)
                        } catch (err) {
                          console.error('Failed to update description:', err)
                          toast('Failed to update description', 'error')
                        } finally {
                          setSavingDescription(false)
                        }
                      }}
                      disabled={savingDescription}
                      style={{
                        display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                        padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                        color: 'var(--highlight-text-color, #000)',
                        background: 'var(--highlight-color, #eab308)',
                        border: 'none', borderRadius: 'var(--workspace-radius-small)',
                        cursor: savingDescription ? 'default' : 'pointer',
                        opacity: savingDescription ? 0.7 : 1,
                      }}
                    >
                      {savingDescription ? <Loader2 size={11} style={{ animation: 'spin 1s linear infinite' }} /> : <Check size={11} />}
                      Save
                    </button>
                  </div>
                </div>
              ) : (
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: 'var(--workspace-space-6)' }}>
                  <div style={{
                    flex: 1, fontSize: 'var(--workspace-font-control)', lineHeight: 1.5,
                    color: selectedKB.description ? 'var(--workspace-muted)' : 'var(--workspace-muted)',
                    fontStyle: selectedKB.description ? 'normal' : 'italic',
                    whiteSpace: 'pre-wrap',
                  }}>
                    {selectedKB.description || (canManageKB
                      ? 'No description yet — add one to help others understand what this KB is for.'
                      : 'No description.')}
                  </div>
                  {canManageKB && (
                    <button
                      type="button"
                      aria-label="Edit description"
                      onClick={() => {
                        setDescriptionDraft(selectedKB.description || '')
                        setEditingDescription(true)
                      }}
                      title="Edit description"
                      style={{
                        background: 'transparent', border: 'none', cursor: 'pointer',
                        padding: 'var(--workspace-space-2)', display: 'flex', color: 'var(--workspace-muted)', flexShrink: 0,
                        marginTop: 'var(--workspace-space-2)',
                      }}
                    >
                      <Pencil size={13} />
                    </button>
                  )}
                </div>
              )}
            </div>

            <div className="kb-health-summary" data-attention={attentionCount > 0} role="status"><strong>{selectedKB.sources_ready} of {selectedKB.total_sources} sources ready</strong>{attentionCount > 0 && <span> · {attentionCount} need attention or are still processing</span>}<span className="kb-health-caption">{attentionCount > 0 ? 'Chat uses indexed text only. Inspect incomplete, unavailable or processing sources below.' : describeKBAvailability(selectedKB)} Answer quality is measured separately in Validation.</span></div>
            {/* Crawling / adding URLs progress banner */}
            {addingUrls && (
              <div role="status" aria-live="polite" style={{
                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)',
                padding: "var(--workspace-space-12) var(--workspace-space-16)", marginBottom: 'var(--workspace-space-16)', borderRadius: 'var(--workspace-radius-medium)',
                backgroundColor: 'rgba(217, 119, 6, 0.1)',
                border: '1px solid rgba(217, 119, 6, 0.25)',
              }}>
                <Loader2 size={16} aria-hidden="true" style={{ color: 'var(--workspace-warning)', animation: 'spin 1s linear infinite', flexShrink: 0 }} />
                <div>
                  <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: 'var(--workspace-text)' }}>
                    Adding URLs & crawling pages...
                  </div>
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)', marginTop: 'var(--workspace-space-2)' }}>
                    Sources will appear below as they are processed.
                  </div>
                </div>
              </div>
            )}

            {/* Indexing progress banner — covers the wait right after adding and
                the case where the user navigates back while work is still queued. */}
            {(addingDocs || inFlightCount > 0) && (
              <div role="status" aria-live="polite" style={{
                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)',
                padding: "var(--workspace-space-12) var(--workspace-space-16)", marginBottom: 'var(--workspace-space-16)', borderRadius: 'var(--workspace-radius-medium)',
                backgroundColor: 'rgba(217, 119, 6, 0.1)',
                border: '1px solid rgba(217, 119, 6, 0.25)',
              }}>
                <Loader2 size={16} aria-hidden="true" style={{ color: 'var(--workspace-warning)', animation: 'spin 1s linear infinite', flexShrink: 0 }} />
                <div>
                  <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: 'var(--workspace-text)' }}>
                    {inFlightCount > 0
                      ? `Indexing ${inFlightCount} source${inFlightCount === 1 ? '' : 's'}...`
                      : 'Adding documents...'}
                  </div>
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)', marginTop: 'var(--workspace-space-2)' }}>
                    Large documents can take a few minutes. Sources turn green below as they
                    finish — you can leave this page and come back.
                  </div>
                </div>
              </div>
            )}

            <div role="tablist" aria-label="Knowledge base views" className="kb-detail-tabs">
              {(['sources', 'validation'] as const).map(view => <button type="button" key={view} role="tab" id={`kb-view-${view}`} aria-selected={detailView === view} aria-controls={`kb-content-${view}`} tabIndex={detailView === view ? 0 : -1} onKeyDown={event => { if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) { event.preventDefault(); const next = event.key === 'Home' ? 'sources' : event.key === 'End' ? 'validation' : view === 'sources' ? 'validation' : 'sources'; setDetailView(next); document.getElementById(`kb-view-${next}`)?.focus() } }} onClick={() => setDetailView(view)}>{view === 'sources' ? `Sources (${selectedKB.total_sources})` : 'Validation'}</button>)}
            </div>
            <div role="tabpanel" id="kb-content-sources" aria-labelledby="kb-view-sources" hidden={detailView !== 'sources'}>
            {/* Action buttons */}
            <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', marginBottom: 'var(--workspace-space-16)', flexWrap: 'wrap' }}>
              <button
                onClick={() => setShowDocPicker(true)}
                disabled={addingDocs || !canManageKB}
                title={canManageKB ? undefined : noManageReason}
                style={{
                  display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  color: 'var(--workspace-text)',
                  backgroundColor: 'var(--workspace-surface)', border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
                  cursor: addingDocs || !canManageKB ? 'default' : 'pointer',
                  opacity: addingDocs || !canManageKB ? 0.5 : 1,
                }}
              >
                <FileText size={13} />
                {addingDocs ? 'Adding...' : 'Add Documents'}
              </button>
              <button
                onClick={() => setShowUrlModal(true)}
                disabled={!canManageKB}
                title={canManageKB ? undefined : noManageReason}
                style={{
                  display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  color: 'var(--workspace-text)', backgroundColor: 'var(--workspace-surface)', border: '1px solid var(--workspace-border)',
                  borderRadius: 'var(--workspace-radius-small)',
                  cursor: addingUrls || !canManageKB ? 'default' : 'pointer',
                  opacity: addingUrls || !canManageKB ? 0.5 : 1,
                }}
              >
                <Globe size={13} />
                Add URLs
              </button>
              <button
                onClick={handleChat}
                disabled={!canChatKB}
                title={!canChatKB
                  ? (selectedKB.status === 'ready' || selectedKB.status === 'building'
                      ? 'This knowledge base has no indexed content yet'
                      : undefined)
                  : selectedKB.status === 'building'
                    ? 'Some sources are still being indexed or refreshed; answers use the text indexed so far'
                    : undefined}
                style={{
                  display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  color: canChatKB ? 'var(--highlight-text-color, #000)' : 'var(--workspace-muted)',
                  backgroundColor: canChatKB ? 'var(--highlight-color, #eab308)' : 'var(--workspace-surface)',
                  border: canChatKB ? 'none' : '1px solid var(--workspace-border)',
                  borderRadius: 'var(--workspace-radius-small)',
                  cursor: canChatKB ? 'pointer' : 'default',
                  opacity: canChatKB ? 1 : 0.5,
                }}
              >
                <MessageSquare size={13} />
                Chat with this KB
              </button>
              <details className="kb-management"><summary>Manage knowledge base</summary><div className="kb-management-actions">
              {canPin && (() => {
                const pinned = projectPins.isPinned('knowledge_base', selectedKB.uuid)
                return (
                  <button
                    type="button"
                    role="switch"
                    aria-checked={pinned}
                    onClick={() => handleTogglePin(selectedKB.uuid)}
                    title={pinned ? `Unpin from ${activeProjectTitle || 'this project'}` : `Pin to ${activeProjectTitle || 'this project'}`}
                    style={{
                      display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                      padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                      color: pinned ? 'var(--highlight-text-color, #000)' : 'var(--workspace-text)',
                      backgroundColor: pinned ? 'var(--highlight-color, #eab308)' : 'var(--workspace-surface)',
                      border: pinned ? 'none' : '1px solid var(--workspace-border)',
                      borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
                    }}
                  >
                    {pinned ? <Pin size={13} fill="currentColor" /> : <PinOff size={13} />}
                    {pinned ? 'Pinned to Project' : 'Pin to Project'}
                  </button>
                )
              })()}
              <button
                type="button"
                role="switch"
                aria-checked={!!selectedKB.shared_with_team}
                onClick={() => handleToggleShare(selectedKB)}
                disabled={!!shareDisabledReason || sharing}
                title={shareDisabledReason}
                style={{
                  display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  color: selectedKB.shared_with_team ? 'var(--workspace-success)' : 'var(--workspace-text)',
                  backgroundColor: selectedKB.shared_with_team ? 'var(--workspace-success-surface)' : 'var(--workspace-surface)',
                  border: selectedKB.shared_with_team ? '1px solid rgba(0, 128, 128, 0.3)' : '1px solid var(--workspace-border)',
                  borderRadius: 'var(--workspace-radius-small)',
                  cursor: canManageKB ? 'pointer' : 'default',
                  opacity: canManageKB ? 1 : 0.5,
                }}
              >
                <Users size={13} />
                {sharing ? 'Updating sharing…' : selectedKB.team_owned ? 'Team owned' : selectedKB.shared_with_team ? 'Shared with Team' : 'Share with Team'}
              </button>
              <button
                onClick={handleExport}
                disabled={exporting || !hasSources}
                title={hasSources
                  ? 'Download this knowledge base as a JSON file'
                  : 'Add at least one source to this knowledge base first'}
                style={{
                  display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  color: 'var(--workspace-text)', backgroundColor: 'var(--workspace-surface)',
                  border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
                  cursor: exporting || !hasSources ? 'default' : 'pointer',
                  opacity: exporting || !hasSources ? 0.5 : 1,
                }}
              >
                {exporting ? <Loader2 size={13} style={{ animation: 'spin 1s linear infinite' }} /> : <Download size={13} />}
                {exporting ? 'Exporting...' : 'Export'}
              </button>
              {/* Clone lives on the KB cards too, but this is the page you are
                  on once you have opened a KB and decided you want a copy of
                  it — the support ticket was written from here. */}
              <button
                onClick={() => handleClone(selectedKB.uuid)}
                disabled={cloning || !hasSources}
                title={hasSources
                  ? 'Make an editable copy of this knowledge base'
                  : 'Add at least one source to this knowledge base first'}
                style={{
                  display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                  color: 'var(--workspace-text)', backgroundColor: 'var(--workspace-surface)',
                  border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
                  cursor: cloning || !hasSources ? 'default' : 'pointer',
                  opacity: cloning || !hasSources ? 0.5 : 1,
                }}
              >
                {cloning ? <Loader2 size={13} style={{ animation: 'spin 1s linear infinite' }} /> : <Copy size={13} />}
                {cloning ? 'Cloning...' : 'Clone'}
              </button>
              {selectedKB.status === 'ready' && !selectedKB.verified && (
                verificationSubmitted ? (
                  <span style={{
                    display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                    padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600,
                    color: '#059669',
                  }}>
                    <ShieldCheck size={13} />
                    Submitted for Verification
                  </span>
                ) : (
                  <button
                    onClick={() => openVerifyModal(selectedKB)}
                    style={{
                      display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                      padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                      color: 'var(--workspace-text)', backgroundColor: 'var(--workspace-surface)',
                      border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
                    }}
                  >
                    <Send size={13} />
                    <ShareLabel />
                  </button>
                )
              )}
              {selectedKB.verified && isExaminerOrAdmin && (
                <button
                  onClick={handleOpenOrgsModal}
                  style={{
                    display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                    padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
                    color: (selectedKB.organization_ids?.length ?? 0) > 0 ? '#2563eb' : 'var(--workspace-text)',
                    backgroundColor: (selectedKB.organization_ids?.length ?? 0) > 0 ? 'rgba(37, 99, 235, 0.1)' : 'var(--workspace-surface)',
                    border: (selectedKB.organization_ids?.length ?? 0) > 0 ? '1px solid rgba(37, 99, 235, 0.3)' : '1px solid var(--workspace-border)',
                    borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
                  }}
                >
                  <Tag size={13} />
                  Org Visibility
                </button>
              )}
              </div>
              <p style={{ color: 'var(--workspace-muted)', fontSize: 'var(--workspace-font-meta)' }}>{selectedKB.total_chunks} indexed chunks across {selectedKB.total_sources} sources. Chunks are searchable passages split from your sources.</p>
            {/* Tags editor */}
            <KBTagsEditor
              tags={selectedKB.tags || []}
              canManage={canManageKB}
              onSave={async (next) => {
                await api.updateKnowledgeBase(selectedKB.uuid, { tags: next })
                setSelectedKB(prev => prev && prev.uuid === selectedKB?.uuid ? { ...prev, tags: next } : prev)
                refresh()
              }}
            />

              </details>
            </div>

            {/* A disabled button's tooltip is unreachable by keyboard and touch,
                so say once, visibly, why the add-source actions are inert. */}
            {!canManageKB && (
              <div style={{
                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                marginTop: -8, marginBottom: 'var(--workspace-space-16)', fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)',
              }}>
                <ShieldCheck size={12} aria-hidden="true" style={{ flexShrink: 0 }} />
                <span>View only — {noManageReason}</span>
              </div>
            )}

            {/* Org visibility badges */}
            {(selectedKB.organization_ids?.length ?? 0) > 0 && (
              <div style={{ display: 'flex', gap: 'var(--workspace-space-6)', flexWrap: 'wrap', marginBottom: 'var(--workspace-space-16)' }}>
                {selectedKB.organization_ids.map(gid => {
                  const o = allOrgs.find(x => x.uuid === gid)
                  return (
                    <span
                      key={gid}
                      style={{
                        display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
                        fontSize: 'var(--workspace-font-meta)', fontWeight: 600, padding: "var(--workspace-space-2) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-medium)',
                        color: '#2563eb', backgroundColor: 'rgba(37, 99, 235, 0.1)',
                        border: '1px solid rgba(37, 99, 235, 0.2)',
                      }}
                    >
                      <Tag size={10} />
                      {o?.name || gid}
                    </span>
                  )
                })}
              </div>
            )}

            {/* Sources list */}
            <button
              type="button"
              onClick={() => setSourcesCollapsed(c => !c)}
              aria-expanded={!sourcesCollapsed}
              style={{
                display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)', width: '100%',
                padding: 0, marginBottom: sourcesCollapsed ? 0 : 8,
                background: 'transparent', border: 'none',
                fontFamily: 'inherit', cursor: 'pointer', color: 'var(--workspace-text)',
                textAlign: 'left',
              }}
            >
              {sourcesCollapsed ? <ChevronRight size={14} style={{ color: 'var(--workspace-muted)' }} /> : <ChevronDown size={14} style={{ color: 'var(--workspace-muted)' }} />}
              <span style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600 }}>Sources</span>
              <span style={{ marginLeft: 'auto', fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)' }}>
                {selectedKB.sources.length} {selectedKB.sources.length === 1 ? 'source' : 'sources'}
              </span>
            </button>
            {!sourcesCollapsed && (
              <details className="kb-refresh-settings"><summary>Web source refresh settings</summary>
              <WebSourceRefreshBar
                kbUuid={selectedKB.uuid}
                sources={selectedKB.sources}
                interval={selectedKB.url_refresh_interval}
                canManage={canManageKB}
                onChanged={message => {
                  if (message) toast(message, 'success')
                  refreshSelectedDetail(selectedKB.uuid)
                  refresh()
                }}
                onError={message => toast(message, 'error')}
              />
              </details>
            )}
            {!sourcesCollapsed && selectedKB.sources.length > 0 && <div className="kb-source-filters">
              <label>Find a source<input type="search" value={sourceSearch} onChange={event => setSourceSearch(event.target.value)} placeholder="Name or source URL" /></label>
              <label>Source status<select value={sourceFilter} onChange={event => setSourceFilter(event.target.value as 'all' | 'attention')}>
                <option value="all">All sources ({selectedKB.sources.length})</option>
                <option value="attention">Needs attention / processing ({attentionCount})</option>
              </select></label>
              <span role="status">Showing {visibleSources.length} of {selectedKB.sources.length}</span>
            </div>}
            {sourceActionError && <div role="alert" style={{ color: 'var(--workspace-danger)', fontSize: 'var(--workspace-font-control)', lineHeight: 1.6, margin: "var(--workspace-space-12) 0", overflowWrap: 'anywhere' }}>{sourceActionError}</div>}
            {sourcesCollapsed ? null : selectedKB.sources.length === 0 ? (
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)', padding: "var(--workspace-space-20) 0" }}>
                No sources added yet. Add documents or URLs above.
              </div>
            ) : visibleSources.length === 0 ? (
              <div className="kb-source-empty"><p>No sources match these filters.</p><button type="button" onClick={() => { setSourceSearch(''); setSourceFilter('all') }}>Clear source filters</button></div>
            ) : (
              <div style={{
                display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-6)',
                // With Validation collapsed the sources list gets the freed
                // space: no inner scroll cap, the full list is visible.
                maxHeight: undefined, overflowY: 'auto',
                paddingRight: 'var(--workspace-space-4)',
              }}>
                {visibleSources.map((source: KnowledgeBaseSource) => {
                  // A ready-but-truncated source is incomplete: the fetched page
                  // was cut off at the size cap, so it retrieves wrong answers
                  // for anything past the cut. Show an amber warning, not a
                  // clean green check.
                  const isTruncated = source.status === 'ready' && !!source.truncated
                  // Same shape for a document source: the pipeline recorded
                  // that the text it indexed is not the whole document.
                  const isPartial = source.status === 'ready' && !!source.ingestion_warning_text
                  const incompleteReason = isTruncated
                    ? 'Page too long — text was cut off; later sections aren’t in this source.'
                    : isPartial
                      ? `Incomplete — ${source.ingestion_warning_text}; answers from this source cover only part of it.`
                      : null
                  const st = (source.review_findings?.length ?? 0) > 0
                    ? SOURCE_STATUS.held
                    : incompleteReason || source.stalled
                    ? { icon: AlertTriangle, color: 'var(--workspace-warning)' }
                    : (SOURCE_STATUS[source.status] || SOURCE_STATUS.pending)
                  const StatusIcon = st.icon
                  const autoLabel = source.source_type === 'url'
                    ? (source.url_title || source.url || source.uuid)
                    : (source.document_title || source.document_uuid || source.uuid)
                  const displayLabel = source.custom_name || autoLabel
                  // The document was deleted from Files. Its chunks are still
                  // indexed and still answer questions, so the row stays — but
                  // it says so, the way an extraction test case does.
                  const docDeleted = source.source_type === 'document'
                    && !!source.document_uuid
                    && source.document_exists === false
                  // Verifiable provenance: an explicit source_reference, else the
                  // origin URL for url sources. Linkify http(s)/www, else show text.
                  const effectiveSource = source.source_reference || (source.source_type === 'url' ? (source.url || '') : '')
                  const sourceHref = effectiveSource
                    ? (/^https?:\/\//i.test(effectiveSource)
                        ? effectiveSource
                        : (/^www\./i.test(effectiveSource) ? `https://${effectiveSource}` : null))
                    : null
                  const isRenaming = renamingSourceUuid === source.uuid
                  const requestPending = pendingSources.has(`${selectedKB.uuid}:${source.uuid}`)
                  const canInspect = source.status !== 'pending' && !isRenaming
                  return (
                    <div
                      key={source.uuid}
                      style={{
                        display: 'flex', alignItems: 'flex-start', flexWrap: 'wrap', gap: 'var(--workspace-space-8)',
                        padding: "var(--workspace-space-8) var(--workspace-space-12)", backgroundColor: 'var(--workspace-surface)',
                        border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
                        cursor: canInspect ? 'pointer' : 'default',
                        transition: 'background-color 0.12s, border-color 0.12s',
                      }}
                      onMouseEnter={e => {
                        if (!canInspect) return
                        e.currentTarget.style.backgroundColor = 'var(--workspace-surface)'
                        e.currentTarget.style.borderColor = 'var(--workspace-border)'
                      }}
                      onMouseLeave={e => {
                        e.currentTarget.style.backgroundColor = 'var(--workspace-surface)'
                        e.currentTarget.style.borderColor = 'var(--workspace-border)'
                      }}
                    >
                      {source.source_type === 'document' ? (
                        <FileText size={14} style={{ color: 'var(--workspace-muted)', flexShrink: 0 }} />
                      ) : (
                        <Globe size={14} style={{ color: 'var(--workspace-muted)', flexShrink: 0 }} />
                      )}
                      <div style={{ flex: '1 1 140px', minWidth: 0 }}>
                        {isRenaming ? (
                          <input
                            autoFocus
                            aria-label="Source name"
                            value={renameDraft}
                            onChange={e => setRenameDraft(e.target.value)}
                            onClick={e => e.stopPropagation()}
                            onKeyDown={e => {
                              if (e.key === 'Enter') { e.preventDefault(); handleRenameSource() }
                              else if (e.key === 'Escape') { e.preventDefault(); cancelRenameSource() }
                            }}
                            placeholder={autoLabel || 'Custom name'}
                            maxLength={300}
                            disabled={savingRename}
                            style={{
                              width: '100%', fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-text)',
                              backgroundColor: 'var(--workspace-surface)', border: '1px solid var(--workspace-border)',
                              borderRadius: 'var(--workspace-radius-small)', padding: "var(--workspace-space-4) var(--workspace-space-6)", fontFamily: 'inherit',
                            }}
                          />
                        ) : (
                          <button type="button" disabled={!canInspect} onClick={() => { (toasts ?? []).filter(t => t.type !== 'error').forEach(t => dismiss(t.id)); setInspectingSource(source) }} aria-label={`Inspect source: ${displayLabel}`}
                            style={{ background: 'transparent', padding: 0, border: 0, fontFamily: 'inherit', textAlign: 'left', cursor: canInspect ? 'pointer' : 'default', fontSize: 'var(--workspace-font-body)', color: 'var(--workspace-text)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'normal', overflowWrap: 'anywhere' }}
                            title={source.custom_name
                              ? `${displayLabel} (original: ${autoLabel || (source.source_type === 'url' ? source.url : source.document_uuid) || ''})`
                              : (source.source_type === 'url' ? (source.url || '') : (source.document_uuid || ''))}
                          >
                            {displayLabel}
                            {source.custom_name && autoLabel && autoLabel !== source.custom_name && (
                              <span style={{ color: 'var(--workspace-muted)', marginLeft: 'var(--workspace-space-6)', fontStyle: 'italic' }}>
                                · {autoLabel}
                              </span>
                            )}
                            {docDeleted && (
                              <span
                                style={{ color: 'var(--workspace-warning)', marginLeft: 'var(--workspace-space-6)', fontStyle: 'italic' }}
                                title="The source document was deleted from Files. This knowledge base still answers from the text it indexed."
                              >
                                · source deleted
                              </span>
                            )}
                          </button>
                        )}
                        {!isRenaming && effectiveSource && (
                          <div
                            style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)', marginTop: 'var(--workspace-space-2)', overflowWrap: 'anywhere' }}
                            title={`Source: ${effectiveSource}`}
                          >
                            Source:{' '}
                            {sourceHref ? (
                              <a
                                href={sourceHref}
                                target="_blank"
                                rel="noreferrer"
                                onClick={e => e.stopPropagation()}
                                style={{ color: 'var(--workspace-info)', textDecoration: 'none' }}
                              >
                                {effectiveSource}
                              </a>
                            ) : (
                              <span style={{ color: 'var(--workspace-muted)' }}>{effectiveSource}</span>
                            )}
                          </div>
                        )}
                        {!isRenaming && (source.amends_source_uuids?.length ?? 0) > 0 && (() => {
                          const names = source.amends_source_uuids!
                            .map(u => selectedKB.sources.find(o => o.uuid === u))
                            .filter((o): o is KnowledgeBaseSource => !!o)
                            .map(sourceDisplayName)
                          return names.length > 0 ? (
                            <div
                              style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)', marginTop: 'var(--workspace-space-2)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                              title={`Amends: ${names.join('; ')}`}
                            >
                              Amends: <span style={{ color: 'var(--workspace-muted)' }}>{names.join('; ')}</span>
                            </div>
                          ) : null
                        })()}
                        {!isRenaming && <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)', marginTop: 'var(--workspace-space-4)' }}>{source.source_type === 'url' ? 'Web page' : 'Document'} · {requestPending ? 'Submitting change…' : (source.review_findings?.length ?? 0) > 0 || source.status === 'held' ? 'Held for review' : source.stalled ? 'Stopped' : source.status === 'ready' ? incompleteReason ? 'Partially indexed' : 'Ready' : source.status === 'error' ? 'Failed' : source.status === 'processing' ? 'Processing' : 'Queued'}</div>}
                        {!isRenaming && (source.review_findings?.length ?? 0) > 0 && (
                          <KBSourceReviewFindings
                            source={source}
                            canManage={canManageKB}
                            onAccept={() => handleAcceptReview(source)}
                            onRemove={() => handleRemoveSource(source)}
                          />
                        )}
                        {!isRenaming && source.error_message && !(source.review_findings?.length) && (
                          <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-danger)', marginTop: 'var(--workspace-space-2)' }}>
                            {source.error_message}
                            {canManageKB && source.status === 'error' && (
                              <button
                                type="button"
                                onClick={(e) => { e.stopPropagation(); handleReprocessSource(source) }}
                                disabled={requestPending}
                                title="Run this source through extraction, chunking and embedding again"
                                style={{
                                  marginLeft: 'var(--workspace-space-8)', padding: 0, background: 'transparent', border: 'none',
                                  fontSize: 'var(--workspace-font-meta)', fontFamily: 'inherit', fontWeight: 600,
                                  color: 'var(--workspace-info)', textDecoration: 'underline', cursor: 'pointer',
                                }}
                              >
                                Try again
                              </button>
                            )}
                          </div>
                        )}
                        {!isRenaming && isPartial && (
                          <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-warning)', marginTop: 'var(--workspace-space-2)' }}>
                            Only part of this document is indexed — {source.ingestion_warning_text}. Answers from it cover a fraction of the file.
                          </div>
                        )}
                        {!isRenaming && source.status === 'ready' && (() => {
                          // Currency beside the size: when the text was last
                          // actually obtained / indexed, whether the last
                          // refresh failed and what is being served instead,
                          // and a fingerprint of the indexed text — so an
                          // evaluator can check a source is current without
                          // opening the original.
                          const cur = describeSourceCurrency(source.currency)
                          const hash = source.currency?.content_hash
                          const toneColor = cur?.tone === 'warn' ? 'var(--workspace-warning)' : cur?.tone === 'error' ? 'var(--workspace-danger)' : 'var(--workspace-muted)'
                          return (
                            <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)', marginTop: 'var(--workspace-space-2)' }} data-testid="source-currency">
                              {source.chunk_count} chunks
                              {!cur && ' · Freshness not recorded'}
                              {cur && (
                                <>
                                  {' · '}
                                  <span style={{ color: toneColor }} title={[
                                    source.currency?.last_refresh_attempted_at ? `Last refresh attempted: ${formatCurrencyDateTime(source.currency.last_refresh_attempted_at)}` : null,
                                    source.currency?.last_retrieved_at ? `Last retrieved: ${formatCurrencyDateTime(source.currency.last_retrieved_at)}` : null,
                                    source.currency?.last_ingested_at ? `Last indexed: ${formatCurrencyDateTime(source.currency.last_ingested_at)}` : null,
                                    source.currency?.content_retrieved_at ? `Serving text retrieved: ${formatCurrencyDateTime(source.currency.content_retrieved_at)}` : null,
                                    source.currency?.last_refresh_error ? `Last refresh error: ${source.currency.last_refresh_error}` : null,
                                  ].filter(Boolean).join('\n')}>
                                    {cur.summary}
                                  </span>
                                </>
                              )}
                              {hash && (
                                <>
                                  {' · '}
                                  <span
                                    style={{ fontFamily: 'monospace' }}
                                    title={`${source.currency?.content_hash_algorithm ?? 'sha256'} of the indexed text: ${hash}${source.currency?.content_hash_recorded ? '' : ' (computed from the stored snapshot; recorded at the next refresh)'}`}
                                  >
                                    {shortHash(hash)}
                                  </span>
                                </>
                              )}
                            </div>
                          )
                        })()}
                        {!isRenaming && isInFlight(source) && (
                          <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-warning)', marginTop: 'var(--workspace-space-2)' }}>
                            {inFlightText(source.status, reprocessing[source.uuid]?.mode, source.source_type)}
                          </div>
                        )}
                        {!isRenaming && source.stalled && (
                          <div role="alert" style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-warning)', marginTop: 'var(--workspace-space-2)' }}>
                            {source.chunk_count > 0
                              ? 'This refresh stopped without finishing. The source still answers from its previous text.'
                              : 'Fetching this page stopped without finishing.'}
                            {canManageKB && (
                              <button
                                type="button"
                                disabled={requestPending}
                                onClick={(e) => {
                                  e.stopPropagation()
                                  if (source.source_type === 'url') handleRefreshSource(source)
                                  else handleReprocessSource(source)
                                }}
                                style={{
                                  marginLeft: 'var(--workspace-space-8)', padding: 0, background: 'transparent', border: 'none',
                                  fontSize: 'var(--workspace-font-meta)', fontFamily: 'inherit', fontWeight: 600,
                                  color: 'var(--workspace-text)', textDecoration: 'underline', cursor: 'pointer',
                                }}
                              >
                                Try again
                              </button>
                            )}
                          </div>
                        )}
                        {!isRenaming && isTruncated && (
                          <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-warning)', marginTop: 'var(--workspace-space-2)' }}>
                            Page too long — text was cut off; later sections aren’t in this source.
                          </div>
                        )}
                      </div>
                      <div className="kb-source-actions">
                      {isRenaming ? (
                        <>
                          <button
                            type="button"
                            aria-label="Save name"
                            onClick={(e) => { e.stopPropagation(); handleRenameSource() }}
                            disabled={savingRename}
                            title="Save name"
                            style={{ background: 'transparent', border: 'none', cursor: savingRename ? 'default' : 'pointer', padding: 'var(--workspace-space-2)', display: 'flex' }}
                          >
                            <Check size={14} style={{ color: 'var(--workspace-success)' }} />
                          </button>
                          <button
                            type="button"
                            aria-label="Cancel rename"
                            onClick={(e) => { e.stopPropagation(); cancelRenameSource() }}
                            disabled={savingRename}
                            title="Cancel"
                            style={{ background: 'transparent', border: 'none', cursor: savingRename ? 'default' : 'pointer', padding: 'var(--workspace-space-2)', display: 'flex' }}
                          >
                            <X size={14} style={{ color: 'var(--workspace-muted)' }} />
                          </button>
                        </>
                      ) : (
                        <>
                          <StatusIcon
                            size={14}
                            aria-label={isTruncated ? 'Source text was truncated' : isPartial ? 'Source document was only partly converted' : undefined}
                            style={{
                              color: st.color, flexShrink: 0,
                              ...(isInFlight(source) ? { animation: 'spin 1s linear infinite' } : {}),
                            }}
                          >
                            {incompleteReason && <title>{incompleteReason}</title>}
                          </StatusIcon>
                          {canManageKB && (
                            <>
                              <button
                                type="button"
                                aria-label="Rename source"
                                disabled={requestPending}
                                onClick={(e) => { e.stopPropagation(); beginRenameSource(source) }}
                                title={source.custom_name ? 'Rename (or clear to revert to original)' : 'Rename source'}
                                style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-2)', display: 'flex' }}
                              >
                                <Pencil size={12} style={{ color: 'var(--workspace-muted)' }} />
                              </button>
                              {source.source_type === 'url' && (
                                <button
                                  type="button"
                                  aria-label="Refresh source"
                                  onClick={(e) => { e.stopPropagation(); handleRefreshSource(source) }}
                                  disabled={requestPending || isInFlight(source)}
                                  title={
                                    source.processed_at
                                      ? `Re-fetch this page (last fetched ${new Date(source.processed_at).toLocaleDateString()})`
                                      : 'Re-fetch this page'
                                  }
                                  style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-2)', display: 'flex' }}
                                >
                                  <RefreshCw size={12} style={{ color: 'var(--workspace-muted)' }} />
                                </button>
                              )}
                              {source.source_type === 'document' && (
                                <button
                                  type="button"
                                  aria-label="Reprocess source"
                                  onClick={(e) => { e.stopPropagation(); handleReprocessSource(source) }}
                                  disabled={requestPending || isInFlight(source)}
                                  title={
                                    'Reprocess: re-chunk and re-embed this document (it is read again first if it has no readable text)'
                                    + (source.processed_at ? `. Last indexed ${new Date(source.processed_at).toLocaleString()}` : '')
                                  }
                                  style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-2)', display: 'flex' }}
                                >
                                  <RotateCcw size={12} style={{ color: 'var(--workspace-muted)' }} />
                                </button>
                              )}
                              <button
                                type="button"
                                aria-label="Remove source"
                                disabled={requestPending}
                                onClick={(e) => { e.stopPropagation(); handleRemoveSource(source) }}
                                title="Remove source"
                                style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: 'var(--workspace-space-2)', display: 'flex' }}
                              >
                                <X size={12} style={{ color: 'var(--workspace-muted)' }} />
                              </button>
                            </>
                          )}
                        </>
                      )}
                      </div>
                    </div>
                  )
                })}
              </div>
            )}

            </div>
            <div role="tabpanel" id="kb-content-validation" aria-labelledby="kb-view-validation" hidden={detailView !== 'validation'}>
            {/* Validation panel — gates on ready KB and management permission */}
            <KBValidationPanel
              key={selectedKB.uuid}
              kbUuid={selectedKB.uuid}
              onRunCompleted={refreshValidationSummary}
              kbReady={selectedKB.status === 'ready'}
              canManage={canManageKB}
              kbHasSources={hasSources}
              onCloned={(newUuid) => { refresh(); loadDetail(newUuid) }}
            />

            {/* AI Trust banner — headline answer to "is this KB worth using?" */}
            <KBTrustBanner
              score={selectedKB.last_validation_score}
              baseline={selectedKB.last_validation_baseline_score}
              lift={selectedKB.last_validation_lift}
              validatedAt={selectedKB.last_validated_at}
              metric={selectedKB.last_validation_metric}
              configState={selectedKB.last_validation_config_state}
            />

            </div>
            {/* "What are knowledge bases?" pill */}
            <div style={{ display: 'flex', justifyContent: 'center', marginTop: 'var(--workspace-space-24)', marginBottom: 'var(--workspace-space-4)' }}>
              <button
                onClick={() => setShowExplainer(true)}
                style={{
                  display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-6) var(--workspace-space-16)", fontSize: 'var(--workspace-font-meta)', fontWeight: 500, fontFamily: 'inherit',
                  color: 'var(--workspace-muted)',
                  backgroundColor: 'var(--workspace-surface)',
                  border: '1px solid var(--workspace-border)',
                  borderRadius: 999, cursor: 'pointer',
                  transition: 'all 0.15s',
                }}
                onMouseEnter={e => {
                  e.currentTarget.style.backgroundColor = 'var(--workspace-hover)'
                  e.currentTarget.style.color = 'var(--workspace-text)'
                  e.currentTarget.style.borderColor = 'var(--workspace-border)'
                }}
                onMouseLeave={e => {
                  e.currentTarget.style.backgroundColor = 'var(--workspace-surface)'
                  e.currentTarget.style.color = 'var(--workspace-muted)'
                  e.currentTarget.style.borderColor = 'var(--workspace-border)'
                }}
              >
                <HelpCircle size={13} />
                What are knowledge bases?
              </button>
            </div>
          </div>
        )}

        {showExplainer && <KnowledgeExplainer onClose={() => setShowExplainer(false)} />}

        {inspectingSource && selectedKB && (
          <KBSourceInspectorModal
            kbUuid={selectedKB.uuid}
            source={inspectingSource}
            otherSources={selectedKB.sources}
            canManage={canManageKB}
            onClose={() => setInspectingSource(null)}
            onUpdated={() => { if (selectedKB) refreshSelectedDetail(selectedKB.uuid) }}
          />
        )}

        {showUrlModal && (
          <AddUrlsModal
            kbUuid={selectedKB.uuid}
            onSubmit={handleAddUrls}
            onCommitted={handleUrlsCommitted}
            onClose={() => setShowUrlModal(false)}
          />
        )}
        {showDocPicker && (
          <DocumentPickerModal
            onSubmit={handleAddDocuments}
            onSubmitFolder={handleAddFolder}
            onClose={() => setShowDocPicker(false)}
            existingSourceUuids={selectedKB.sources
              .filter(s => s.source_type === 'document' && s.document_uuid)
              .map(s => s.document_uuid!)}
          />
        )}
        {showOrgsModal && (
          <div style={{
            position: 'fixed', inset: 0, backgroundColor: 'rgba(0,0,0,0.5)',
            display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000,
          }}>
            <div style={{
              backgroundColor: 'var(--workspace-canvas)', borderRadius: 'var(--workspace-radius-large)', padding: 'var(--workspace-space-24)', width: 400,
              border: '1px solid var(--workspace-border)', maxHeight: '80vh', overflowY: 'auto',
            }}>
              <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: 'var(--workspace-text)', marginBottom: 'var(--workspace-space-8)' }}>
                Organization Visibility
              </div>
              <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)', marginBottom: 'var(--workspace-space-16)' }}>
                No orgs selected = visible to everyone. Selected orgs restrict visibility to users in those orgs and below.
              </div>
              {allOrgs.length === 0 ? (
                <div style={{ fontSize: 'var(--workspace-font-control)', color: 'var(--workspace-muted)', padding: "var(--workspace-space-20) 0", textAlign: 'center' }}>
                  No organizations available. Set up the org hierarchy in the admin page.
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--workspace-space-6)', marginBottom: 'var(--workspace-space-16)' }}>
                  {allOrgs.map(org => (
                    <label
                      key={org.uuid}
                      style={{
                        display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)',
                        padding: "var(--workspace-space-8) var(--workspace-space-12)", borderRadius: 'var(--workspace-radius-small)',
                        backgroundColor: selectedOrgIds.includes(org.uuid) ? 'rgba(37, 99, 235, 0.1)' : 'var(--workspace-surface)',
                        border: selectedOrgIds.includes(org.uuid)
                          ? '1px solid rgba(37, 99, 235, 0.3)'
                          : '1px solid var(--workspace-border)',
                        cursor: 'pointer',
                      }}
                    >
                      <input
                        type="checkbox"
                        checked={selectedOrgIds.includes(org.uuid)}
                        onChange={() => {
                          setSelectedOrgIds(prev =>
                            prev.includes(org.uuid)
                              ? prev.filter(id => id !== org.uuid)
                              : [...prev, org.uuid]
                          )
                        }}
                        style={{ accentColor: '#2563eb' }}
                      />
                      <div>
                        <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: 'var(--workspace-text)' }}>{org.name}</div>
                        <div style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)' }}>{org.org_type}</div>
                      </div>
                    </label>
                  ))}
                </div>
              )}
              <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', justifyContent: 'flex-end' }}>
                <button
                  onClick={() => setShowOrgsModal(false)}
                  style={{
                    padding: "var(--workspace-space-6) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
                    color: 'var(--workspace-muted)', backgroundColor: 'transparent', border: '1px solid var(--workspace-border)',
                    borderRadius: 'var(--workspace-radius-small)', cursor: 'pointer',
                  }}
                >
                  Cancel
                </button>
                <button
                  onClick={handleSaveOrgs}
                  disabled={savingOrgs}
                  style={{
                    padding: "var(--workspace-space-6) var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit',
                    color: 'var(--highlight-text-color, #000)',
                    backgroundColor: 'var(--highlight-color, #eab308)',
                    border: 'none', borderRadius: 'var(--workspace-radius-small)',
                    cursor: savingOrgs ? 'default' : 'pointer',
                    opacity: savingOrgs ? 0.6 : 1,
                  }}
                >
                  {savingOrgs ? 'Saving...' : 'Save'}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      {shareDialogJSX}
      {verifyModalJSX}
      <SharedKBDeleteDialog
        open={!!sharedDeleteTarget}
        kbTitle={sharedDeleteTarget?.title ?? ''}
        onCancel={() => setSharedDeleteTarget(null)}
        onChoose={handleSharedDeleteChoice}
      />
      </>
    )
  }

  // Mine/team only — Explore renders its own KBExploreTab.
  const listScope: KBScope = activeTab === 'team' ? 'team' : 'mine'

  // List view
  return (
    <>
    <div className="knowledge-surface" style={{ height: '100%', display: 'flex', flexDirection: 'column', background: 'var(--workspace-canvas)', overflowY: 'auto' }}>
      <WorkspaceSectionHeader title="Knowledge" help={<ExplainerPill tone="light" label="What are knowledge bases?" onClick={() => setShowExplainer(true)} />} actions={
activeTab === 'mine' && (
          <div style={{ display: 'flex', gap: 'var(--workspace-space-8)', alignItems: 'center', flexShrink: 0, marginLeft: 'auto' }}>
            <input
              ref={importInputRef}
              type="file"
              aria-label="Upload files"
              accept=".json,application/json"
              style={{ display: 'none' }}
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) handleImportFile(f)
              }}
            />
            <button
              onClick={() => importInputRef.current?.click()}
              disabled={importing}
              title="Import a knowledge base from a .kb.json file"
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 'var(--workspace-space-6)',
                padding: "var(--workspace-space-6) var(--workspace-space-12)",
                fontSize: 'var(--workspace-font-control)',
                fontWeight: 600,
                fontFamily: 'inherit',
                color: 'var(--workspace-text)',
                backgroundColor: 'var(--workspace-surface)',
                border: '1px solid var(--workspace-border)',
                borderRadius: 'var(--workspace-radius-small)',
                cursor: importing ? 'default' : 'pointer',
                opacity: importing ? 0.6 : 1,
              }}
            >
              {importing ? <Loader2 style={{ width: 14, height: 14, animation: 'spin 1s linear infinite' }} /> : <Upload style={{ width: 14, height: 14 }} />}
              {importing ? 'Importing...' : 'Import'}
            </button>
            <button
              onClick={() => setShowCreateModal(true)}
              disabled={creating}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 'var(--workspace-space-6)',
                padding: "var(--workspace-space-6) var(--workspace-space-16)",
                fontSize: 'var(--workspace-font-control)',
                fontWeight: 600,
                fontFamily: 'inherit',
                color: 'var(--highlight-text-color, #000)',
                backgroundColor: 'var(--highlight-color, #eab308)',
                border: 'none',
                borderRadius: 'var(--workspace-radius-small)',
                cursor: creating ? 'default' : 'pointer',
                opacity: creating ? 0.6 : 1,
              }}
            >
              <Plus style={{ width: 14, height: 14 }} />
              New
            </button>
          </div>
        )      } />

      {/* Tabs */}
      <div
        role="tablist"
        aria-label="Knowledge base views"
        style={{
          display: 'flex', gap: 0,
          borderBottom: '1px solid var(--workspace-border)',
          backgroundColor: 'var(--workspace-surface)',
          flexShrink: 0,
        }}
      >
        {TABS.map((tab, index) => (
          <button
            key={tab.key}
            ref={el => { tabRefs.current[index] = el }}
            role="tab"
            type="button"
            id={`kb-tab-${tab.key}`}
            aria-selected={activeTab === tab.key}
            aria-controls="kb-tabpanel"
            tabIndex={activeTab === tab.key ? 0 : -1}
            onKeyDown={e => handleTabKeyDown(e, index)}
            onClick={() => { setActiveTab(tab.key); setSearch('') }}
            style={{
              flex: 1,
              padding: "var(--workspace-space-8) 0",
              fontSize: 'var(--workspace-font-meta)',
              fontWeight: 600,
              fontFamily: 'inherit',
              color: activeTab === tab.key ? 'var(--workspace-text)' : 'var(--workspace-muted)',
              backgroundColor: 'transparent',
              border: 'none',
              borderBottom: activeTab === tab.key ? '2px solid var(--highlight-color, #eab308)' : '2px solid transparent',
              cursor: 'pointer',
              transition: 'color 0.15s',
            }}
          >
            {tab.label}
            {/* The space keeps the tab's accessible name "My KBs 12", not "My KBs12". */}
            {tabCounts[tab.key] !== null && <>{' '}
              <span
                style={{
                  marginLeft: 'var(--workspace-space-2)', padding: '0 var(--workspace-space-6)', borderRadius: 'var(--workspace-radius-large)',
                  fontSize: 'var(--workspace-font-meta)', fontWeight: 600,
                  color: activeTab === tab.key ? 'var(--workspace-text)' : 'var(--workspace-muted)',
                  backgroundColor: 'var(--workspace-hover)',
                }}
              >
                {tabCounts[tab.key]}
              </span>
            </>}
          </button>
        ))}
      </div>

      <SavedScopeHint scope={activeTab} kind="knowledge bases" />
      {/* Project scope bar — flip between KBs pinned to this project and all of
          them. Only meaningful on the My/Team grids (Explore is the catalog). */}
      {activeProjectUuid && activeTab !== 'explore' && (
        <div style={{
          display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)',
          padding: "7px var(--workspace-space-12)",
          backgroundColor: 'var(--workspace-surface)',
          borderBottom: '1px solid var(--workspace-border)',
          flexShrink: 0,
        }}>
          <FolderKanban size={13} style={{ color: 'var(--workspace-accent-ink)', flexShrink: 0 }} />
          <span style={{ fontSize: 'var(--workspace-font-meta)', color: 'var(--workspace-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {projectScoped
              ? <>Pinned to <strong style={{ color: 'var(--workspace-text)' }}>{activeProjectTitle}</strong></>
              : <>All knowledge bases</>}
          </span>
          <button
            onClick={() => setProjectScoped(s => !s)}
            style={{
              marginLeft: 'auto', flexShrink: 0,
              padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', fontWeight: 600, fontFamily: 'inherit',
              color: 'var(--workspace-text)', backgroundColor: 'transparent',
              border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-large)', cursor: 'pointer',
            }}
          >
            {projectScoped ? 'Show all' : 'Show project only'}
          </button>
        </div>
      )}

      {/* Search (hidden on Explore — KBExploreTab has its own) */}
      {activeTab !== 'explore' && (
        <KBSearchBar value={search} onChange={setSearch} placeholder="Search..." />
      )}

      {/* Error */}
      {error && (
        <div role="alert" style={{
          margin: "var(--workspace-space-8) var(--workspace-space-12) 0", padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)',
          color: '#b91c1c', backgroundColor: '#fef2f2', borderRadius: 'var(--workspace-radius-small)',
          border: '1px solid #fecaca',
        }}>
          {error}
        </div>
      )}

      <div
        role="tabpanel"
        id="kb-tabpanel"
        aria-labelledby={`kb-tab-${activeTab}`}
        style={{ flex: '1 0 0', display: 'flex', flexDirection: 'column', minHeight: 'min(240px, 100%)' }}
      >
      {activeTab === 'explore' ? (
        <KBExploreTab onAdopted={refresh} />
      ) : (
        <div role="region" aria-label="Knowledge items" tabIndex={0} style={{ flex: 1, overflowY: 'auto', padding: "var(--workspace-space-12) var(--workspace-space-12) 84px", position: 'relative' }}>
          {isProjectScoped && projectPins.error ? (
            <div role="alert" style={{ color: '#991b1b', background: '#fef2f2', padding: 'var(--workspace-space-12)', borderRadius: 'var(--workspace-radius-medium)' }}>Could not load this project's knowledge bases. <button type="button" onClick={() => void projectPins.refresh()}>Retry project knowledge bases</button></div>
          ) : isProjectScoped && projectPins.loading ? (
            <p role="status" style={{ color: 'var(--workspace-text)' }}>Loading project knowledge bases…</p>
          ) : <KBGridView
            scope={listScope}
            search={search}
            allOrgs={allOrgs}
            onSelect={loadDetail}
            onChat={(uuid, title) => activateKB(uuid, title)}
            onEdit={loadDetail}
            onDelete={activeTab === 'mine' ? handleDelete : undefined}
            onClone={handleClone}
            onAdopt={activeTab === 'team'
              ? async (uuid) => {
                  try {
                    await scopedMine.adopt(uuid)
                    toast('Added to My Knowledge Bases', 'success')
                    refresh()
                  } catch (err) {
                    console.error('Failed to adopt KB:', err)
                    toast(err instanceof Error ? err.message : 'Failed to add to My Knowledge Bases', 'error')
                  }
                }
              : undefined}
            onRemoveRef={activeTab === 'mine'
              ? async (refUuid) => {
                  const kb = scopedMine.knowledgeBases.find((k: KnowledgeBase) => k.reference_uuid === refUuid)
                  const ok = await confirm({
                    title: 'Remove from My Knowledge Bases?',
                    message: (
                      <>
                        Remove <strong>{kb?.title || 'this knowledge base'}</strong> from My Knowledge Bases? This only removes your bookmark; the original knowledge base is unaffected, and you can add it again from the Sample library.
                      </>
                    ),
                    confirmLabel: 'Remove',
                  })
                  if (!ok) return
                  try {
                    await scopedMine.removeRef(refUuid)
                    toast('Removed from My Knowledge Bases', 'success')
                    refresh()
                  } catch (err) {
                    console.error('Failed to remove KB reference:', err)
                    toast(err instanceof Error ? err.message : 'Failed to remove', 'error')
                  }
                }
              : undefined}
            filterUuids={isProjectScoped ? projectPins.idsByType('knowledge_base') : undefined}
            pinnedUuids={canPin ? projectPins.idsByType('knowledge_base') : undefined}
            onTogglePin={canPin ? handleTogglePin : undefined}
            emptyComponent={!isProjectScoped && activeTab === 'mine' && !search ? <KnowledgeExplainer /> : undefined}
            emptyMessage={
              isProjectScoped
                ? `No knowledge bases pinned to ${activeProjectTitle || 'this project'}. Pin one here or from the Sample library, or switch to "Show all".`
                : activeTab === 'team'
                  ? 'No knowledge bases shared with your team yet.'
                  : 'No knowledge bases found.'
            }
          />}
        </div>
      )}
      </div>
    </div>

    {showCreateModal && (
      <CreateKBModal
        onClose={() => setShowCreateModal(false)}
        onCreate={handleCreate}
        existingTitles={knowledgeBases.filter((kb) => !kb.verified).map((kb) => kb.title)}
      />
    )}
    {showExplainer && <KnowledgeExplainer onClose={() => setShowExplainer(false)} />}
    {shareDialogJSX}
    {verifyModalJSX}
    <SharedKBDeleteDialog
      open={!!sharedDeleteTarget}
      kbTitle={sharedDeleteTarget?.title ?? ''}
      onCancel={() => setSharedDeleteTarget(null)}
      onChoose={handleSharedDeleteChoice}
    />
    </>
  )
}

// Inline tag editor — free-form labels (e.g. "v1.2", "draft", "2026-Q1").
// Owners and examiners/admins can add/remove; everyone else sees read-only chips.
function KBTagsEditor({
  tags, canManage, onSave,
}: {
  tags: string[]
  canManage: boolean
  onSave: (next: string[]) => Promise<void>
}) {
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)

  const normalize = (t: string) => t.trim().slice(0, 50)

  const addTag = async () => {
    const t = normalize(draft)
    if (!t) return
    if (tags.some(existing => existing.toLowerCase() === t.toLowerCase())) {
      setDraft('')
      return
    }
    if (tags.length >= 20) return
    setSaving(true)
    try {
      await onSave([...tags, t])
      setDraft('')
    } finally {
      setSaving(false)
    }
  }

  const removeTag = async (t: string) => {
    setSaving(true)
    try {
      await onSave(tags.filter(x => x !== t))
    } finally {
      setSaving(false)
    }
  }

  if (!canManage && tags.length === 0) return null

  return (
    <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
      <div style={{ fontSize: 'var(--workspace-font-control)', fontWeight: 600, color: 'var(--workspace-text)', marginBottom: 'var(--workspace-space-8)' }}>Tags</div>
      <div style={{ display: 'flex', gap: 'var(--workspace-space-6)', flexWrap: 'wrap', alignItems: 'center' }}>
        {tags.map(t => (
          <span
            key={t}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 'var(--workspace-space-4)',
              fontSize: 'var(--workspace-font-meta)', fontWeight: 600, padding: "var(--workspace-space-2) var(--workspace-space-4) var(--workspace-space-2) var(--workspace-space-8)", borderRadius: 'var(--workspace-radius-medium)',
              color: 'var(--workspace-muted)', backgroundColor: 'var(--workspace-hover)',
              border: '1px solid var(--workspace-border)',
            }}
          >
            {t}
            {canManage && (
              <button
                type="button"
                aria-label={`Remove tag ${t}`}
                onClick={() => removeTag(t)}
                disabled={saving}
                title="Remove tag"
                style={{
                  background: 'transparent', border: 'none',
                  cursor: saving ? 'default' : 'pointer',
                  padding: 0, display: 'flex', color: 'var(--workspace-muted)',
                }}
              >
                <X size={11} />
              </button>
            )}
          </span>
        ))}
        {canManage && tags.length < 20 && (
          <input
            aria-label="Add a tag"
            value={draft}
            onChange={e => setDraft(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') {
                e.preventDefault()
                addTag()
              } else if (e.key === 'Backspace' && !draft && tags.length > 0) {
                e.preventDefault()
                removeTag(tags[tags.length - 1])
              }
            }}
            onBlur={() => { if (draft.trim()) addTag() }}
            disabled={saving}
            placeholder={tags.length === 0 ? 'e.g. v1.2, draft' : 'Add tag…'}
            maxLength={50}
            style={{
              minWidth: 100, fontSize: 'var(--workspace-font-meta)', fontFamily: 'inherit',
              color: 'var(--workspace-text)', backgroundColor: 'var(--workspace-canvas)',
              border: '1px solid var(--workspace-border)', borderRadius: 'var(--workspace-radius-small)',
              padding: "var(--workspace-space-4) var(--workspace-space-8)",
            }}
          />
        )}
      </div>
    </div>
  )
}
