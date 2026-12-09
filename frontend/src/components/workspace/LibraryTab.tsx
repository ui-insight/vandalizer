import { useRouter } from '@tanstack/react-router'
import { BrowserSkillHelp } from '../assistant/BrowserSkillHelp'
import { browserSkillTemplate } from '../../lib/browserSkillTemplates'
import { TaskHelpLink } from '../shared/TaskHelpLink'
import { WorkspaceSectionHeader } from '../shared/WorkspaceSectionHeader'
import { WorkspaceSearchBar } from '../shared/WorkspaceSearchBar'
import './library-workspace.css'
import { useState, useRef, useEffect } from 'react'
import { createPortal } from '../shared/panelPortal'
import { FocusTrap } from '../shared/PanelFocusTrap'
import { useAuth } from '../../hooks/useAuth'
import { useTeams } from '../../hooks/useTeams'
import { useWorkspace } from '../../contexts/WorkspaceContext'
import { useToast } from '../../contexts/ToastContext'
import { useLibraries, useLibraryItems } from '../../hooks/useLibrary'
import { LibraryItemRow } from '../library/LibraryItemRow'
import { ExploreTab } from '../library/ExploreTab'
import { OrganizationHelp } from '../library/OrganizationHelp'
import { readStored, useLibrarySidebar, writeStored } from '../library/useLibrarySidebar'
import { ShareWithTeamDialog } from '../library/ShareWithTeamDialog'
import { useConfirm } from '../shared/useConfirm'

const KIND_LABEL: Record<string, string> = {
  workflow: 'workflow',
  search_set: 'extraction',
  automation: 'automation',
}
import { cloneToPersonal, shareToTeam, addItem as addItemToLibrary, touchItem, listCollections } from '../../api/library'
import { ApiError } from '../../api/client'
import { MAX_NAME_LENGTH, getNameError, isDuplicateName, normalizeName } from '../../utils/nameValidation'
import { createWorkflow, importWorkflow } from '../../api/workflows'
import { createSearchSet, importSearchSet, listItems as listSearchSetItems, updateSearchSet, updateItem as updateSearchSetItem, addItem as addSearchSetItem } from '../../api/extractions'
import {
  Layers,
  Star,
  Pin,
  Plus,
  Workflow,
  Filter,
  Terminal,
  Code,
  Folder,
  FolderOpen,
  FolderPlus,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import type { LibraryItem, VerifiedCollection } from '../../types/library'
import { useLibraryFolders } from '../../hooks/useLibrary'
import { useRefreshOnChatWrite } from '../../lib/chatWrites'

type ScopeTab = 'mine' | 'team' | 'explore'
type ViewFilter = 'all' | 'favorites' | 'pinned' | string  // string allows folder UUIDs
// Tasks/Prompts/Formatters are all stored as `search_set` items, distinguished
// by the underlying set_type. The filter chips split them out so each is
// browsable on its own (set_type defaults to 'extraction' when absent).
// Matches WHEN_TO_USE_MAX in backend/app/schemas/skills.py.
const WHEN_TO_USE_MAX = 500

type KindFilter = 'all' | 'workflow' | 'extraction' | 'prompt' | 'formatter'

function matchesKindFilter(item: { kind: string; set_type: string | null }, filter: KindFilter): boolean {
  if (filter === 'all') return true
  if (filter === 'workflow') return item.kind === 'workflow'
  if (item.kind !== 'search_set') return false
  return (item.set_type || 'extraction') === filter
}
const KIND_FILTERS = [
  { value: 'all', label: 'All types' },
  { value: 'workflow', label: 'Workflows' },
  { value: 'extraction', label: 'Extractions' },
  { value: 'prompt', label: 'Skills' },
  { value: 'formatter', label: 'Formatters' },
] as const

type SortOption = 'recent' | 'az'

export function LibraryTab() {
  const { openWorkflow, openExtraction, sendChatMessage, selectedDocUuids, selectedFolderUuids, openWorkflowId, openExtractionId, openAutomationId } = useWorkspace()
  const { toast } = useToast()
  const confirm = useConfirm()
  const { user } = useAuth()
  const teamId = user?.current_team ?? undefined
  const { teams } = useTeams()
  const { libraries, loading: libLoading, error, refresh } = useLibraries(teamId)

  const [scope, setScope] = useState('mine' as ScopeTab)
  const [search, setSearch] = useState('')
  const [viewsMenuOpen, setViewsMenuOpen] = useState(false)
  const [viewFilter, setViewFilter] = useState<ViewFilter>('all')
  const [kindFilter, setKindFilter] = useState<KindFilter>('all')
  const [sortOption, setSortOption] = useState<SortOption>('recent')
  const [newMenuOpen, setNewMenuOpen] = useState(false)
  const newMenuRef = useRef<HTMLDivElement>(null)

  // Resizable sidebar — width persists across sessions via localStorage.
  const SIDEBAR_MIN = 148
  const SIDEBAR_MAX = 420
  const [sidebarWidth, setSidebarWidth] = useState(() => {
    const stored = Number(readStored('library:sidebarWidth'))
    return stored >= SIDEBAR_MIN && stored <= SIDEBAR_MAX ? stored : SIDEBAR_MIN
  })
  const [resizing, setResizing] = useState(false)
  useEffect(() => {
    if (!resizing) return
    const onMove = (e: MouseEvent) => {
      const next = Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, e.clientX - sidebarLeftRef.current))
      setSidebarWidth(next)
    }
    const onUp = () => setResizing(false)
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
    // Stop text selection / cursor flicker while dragging.
    const prevUserSelect = document.body.style.userSelect
    const prevCursor = document.body.style.cursor
    document.body.style.userSelect = 'none'
    document.body.style.cursor = 'col-resize'
    return () => {
      document.removeEventListener('mousemove', onMove)
      document.removeEventListener('mouseup', onUp)
      document.body.style.userSelect = prevUserSelect
      document.body.style.cursor = prevCursor
    }
  }, [resizing])
  useEffect(() => {
    writeStored('library:sidebarWidth', String(sidebarWidth))
  }, [sidebarWidth])
  const sidebarRef = useRef<HTMLDivElement>(null)
  const sidebarLeftRef = useRef(0)

  // Folder system
  const folderScope = scope === 'team' ? 'team' : 'personal'
  const { folders, loading: foldersLoading, error: foldersError, refresh: refreshFolders, create: createFolder, rename: renameFolder, remove: removeFolder, moveItems: moveFolderItems } = useLibraryFolders(folderScope, teamId)
  // Collapsible on wide panels; starts collapsed when this scope has no folders.
  const sidebar = useLibrarySidebar({ scope: folderScope, teamId, folderCount: folders.length, loading: foldersLoading, error: !!foldersError })
  const viewsBarRef = useRef<HTMLDivElement>(null)
  const viewsToggleRef = useRef<HTMLButtonElement>(null)
  const sidebarExpandRef = useRef<HTMLButtonElement>(null)
  const sidebarCollapseRef = useRef<HTMLButtonElement>(null)
  // Keep focus on the control that toggled the sidebar, now in its new place.
  const focusAfterToggle = useRef<'expand' | 'collapse' | null>(null)
  const previousSidebar = useRef({ collapsed: sidebar.collapsed, loading: foldersLoading })
  useEffect(() => {
    const previous = previousSidebar.current
    previousSidebar.current = { collapsed: sidebar.collapsed, loading: foldersLoading }
    const target = focusAfterToggle.current
    focusAfterToggle.current = null
    if (target === 'expand') { sidebarExpandRef.current?.focus(); return }
    if (target === 'collapse') { sidebarCollapseRef.current?.focus(); return }
    if (sidebar.collapsed === previous.collapsed) return
    const isHidden = (element: Element | null) => !element || getComputedStyle(element).display === 'none'
    if (!sidebar.collapsed) {
      // Expanded on its own (a first folder): close a compact menu left open
      // behind the now-hidden bar, so it doesn't reappear open on collapse.
      if (isHidden(viewsBarRef.current)) setViewsMenuOpen(false)
      return
    }
    // Collapsed on its own (the last folder deleted). If that hid or removed
    // the focused control, move focus to the compact bar. Not on first load.
    if (previous.loading || foldersLoading) return
    const active = document.activeElement
    const lost = !active || active === document.body
      || (!!sidebarRef.current?.contains(active) && isHidden(sidebarRef.current))
    if (lost) viewsToggleRef.current?.focus()
  }, [sidebar.collapsed, foldersLoading])
  const collapseSidebar = (collapsed: boolean) => {
    setViewsMenuOpen(false)
    focusAfterToggle.current = collapsed ? 'expand' : 'collapse'
    sidebar.setCollapsed(collapsed)
  }
  const [folderMenuOpen, setFolderMenuOpen] = useState<string | null>(null)
  const [folderMenuPos, setFolderMenuPos] = useState<{ top: number; left: number }>({ top: 0, left: 0 }) // folder uuid with open menu
  const [renamingFolder, setRenamingFolder] = useState<string | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [newFolderMode, setNewFolderMode] = useState(false)
  const [newFolderName, setNewFolderName] = useState('')
  const folderMenuRef = useRef<HTMLDivElement>(null)
  const folderMenuTrigger = useRef<HTMLButtonElement>(null)
  const [folderSaving, setFolderSaving] = useState(false)
  const folderSavingRef = useRef(false)
  const [folderSaveError, setFolderSaveError] = useState<string | null>(null)
  const currentScope = useRef(`${scope}:${teamId}`)
  currentScope.current = `${scope}:${teamId}`
  const submitFolder = async (uuid?: string) => {
    const name = normalizeName(uuid ? renameValue : newFolderName)
    if (!name || folderSavingRef.current) return
    const scopeAtStart = currentScope.current
    folderSavingRef.current = true; setFolderSaving(true); setFolderSaveError(null)
    try {
      if (uuid) await renameFolder(uuid, name)
      else await createFolder(name)
      if (currentScope.current !== scopeAtStart) return
      setRenamingFolder(null); setNewFolderMode(false); setNewFolderName('')
    } catch (reason) {
      if (currentScope.current === scopeAtStart) setFolderSaveError(reason instanceof Error ? reason.message : 'Could not save this folder.')
    } finally { folderSavingRef.current = false; setFolderSaving(false) }
  }

  // Collections (Explore tab)
  const [collections, setCollections] = useState<VerifiedCollection[]>([])

  // Fetch collections when Explore tab is active
  useEffect(() => {
    if (scope !== 'explore') { setCollections([]); return }
    listCollections()
      .then(data => setCollections(data.collections))
      .catch(() => {})
  }, [scope])

  // Close + New menu on outside click
  useEffect(() => {
    if (!newMenuOpen) return
    const handler = (e: MouseEvent) => {
      if (newMenuRef.current && !newMenuRef.current.contains(e.target as Node)) {
        setNewMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [newMenuOpen])

  // Close folder context menu on outside click
  useEffect(() => {
    if (!folderMenuOpen) return
    folderMenuRef.current?.querySelector<HTMLButtonElement>('button')?.focus()
    const handler = (e: MouseEvent) => {
      if (folderMenuRef.current && !folderMenuRef.current.contains(e.target as Node)) {
        setFolderMenuOpen(null)
      }
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [folderMenuOpen])

  // Reset folder view when scope changes
  useEffect(() => {
    setViewFilter(current => ['all', 'favorites', 'pinned'].includes(current) ? current : 'all')
    setFolderMenuOpen(null)
    setRenamingFolder(null)
    setNewFolderMode(false)
    setFolderSaveError(null)
  }, [scope, teamId])

  // Find the library matching current scope
  const activeLibrary =
    scope === 'mine'
      ? libraries.find((l) => l.scope === 'personal') ?? null
      : scope === 'team'
        ? libraries.find((l) => l.scope === 'team') ?? null
        : libraries.find((l) => l.scope === 'verified') ?? null

  // Items — pass folder filter when a folder is selected
  const isCollectionFilter = viewFilter.startsWith('collection:')
  const selectedFolder = viewFilter !== 'all' && viewFilter !== 'favorites' && viewFilter !== 'pinned' && !isCollectionFilter ? viewFilter : undefined
  const { items, loading: itemsLoading, error: itemsError, refresh: refreshItems, update, remove } = useLibraryItems(
    activeLibrary?.id ?? null,
    {
      // Kind is filtered client-side so we can show per-kind counts on the filter chips.
      search: search.trim() || undefined,
      folder: selectedFolder,
    },
  )
  const hasActiveFilters = Boolean(search || viewFilter !== 'all' || kindFilter !== 'all')

  // The tab stays mounted (hidden) while a workflow/extraction/automation
  // editor is open in the right panel, so filters and search survive the
  // round-trip — but edits made in the editor (renames, deletes) won't be
  // reflected here. Refetch when the editor closes.
  const editorOpen = Boolean(openWorkflowId || openExtractionId || openAutomationId)
  const prevEditorOpen = useRef(editorOpen)
  useEffect(() => {
    if (prevEditorOpen.current && !editorOpen) {
      refreshItems()
      refreshFolders()
    }
    prevEditorOpen.current = editorOpen
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editorOpen])

  // Workflows and extractions the Assistant creates land in the personal library.
  useRefreshOnChatWrite('library', refreshItems)

  // Delete-choice dialog: set when the user can permanently delete the
  // underlying workflow/extraction (not just remove the bookmark).
  const [deleteTarget, setDeleteTarget] = useState<LibraryItem | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [itemAction, setItemAction] = useState<{ scope: string; label: string; pending: boolean; error: string | null; retry: () => void } | null>(null)
  const itemActionBusy = useRef(false)
  const performItemAction = async (itemId: string, verb: string, action: () => Promise<unknown>) => {
    if (itemActionBusy.current) return
    const actionScope = currentScope.current
    const label = `${verb}: ${items.find(item => item.id === itemId)?.name || 'Library item'}`
    const retry = () => { void performItemAction(itemId, verb, action) }
    itemActionBusy.current = true
    setItemAction({ scope: actionScope, label, pending: true, error: null, retry })
    try {
      await action()
      if (currentScope.current === actionScope) setItemAction({ scope: actionScope, label, pending: false, error: null, retry })
    } catch (reason) {
      if (currentScope.current === actionScope) setItemAction({ scope: actionScope, label, pending: false, error: reason instanceof Error ? reason.message : 'Could not update this item.', retry })
    } finally { itemActionBusy.current = false }
  }

  // Actions
  const handlePin = async (itemId: string, pinned: boolean) => {
    await performItemAction(itemId, pinned ? 'Pin item' : 'Unpin item', () => update(itemId, { pinned }))
  }
  const handleFavorite = async (itemId: string, favorited: boolean) => {
    await performItemAction(itemId, favorited ? 'Favorite item' : 'Unfavorite item', () => update(itemId, { favorited }))
  }
  const handleClone = async (itemId: string) => {
    await performItemAction(itemId, 'Copy to My Library', async () => { await cloneToPersonal(itemId); await refreshItems() })
  }
  const [shareDialogItem, setShareDialogItem] = useState<{ id: string; name: string; onBack?: () => void } | null>(null)
  // ``onBack`` is set when the share wizard handed off here, so the team
  // dialog can return to "What do you want?" instead of being a dead end.
  const handleShare = (itemId: string, opts?: { onBack?: () => void }) => {
    if (teams.length === 0) {
      toast('Join or create a team before sharing items.', 'info')
      opts?.onBack?.()
      return
    }
    const item = items.find((i) => i.id === itemId)
    setShareDialogItem({ id: itemId, name: item?.name ?? 'this item', onBack: opts?.onBack })
  }
  // The dialog lets the user pick any team they belong to (default: current
  // team), so the destination is always shown and never assumed.
  const confirmShare = async (comment: string, destTeamId?: string) => {
    const targetTeamId = destTeamId ?? teamId
    if (!shareDialogItem || !targetTeamId) return
    const { id, name } = shareDialogItem
    const teamName = teams.find((t) => t.id === targetTeamId)?.name ?? 'the team'
    try {
      await shareToTeam(id, targetTeamId, comment || undefined)
    } catch (err) {
      // Sharing again creates another independent copy, so retain the draft
      // while asking whether that is intended. Failures reach the open dialog.
      if (!(err instanceof ApiError) || err.status !== 409) throw err
      const ok = await confirm({
        title: 'Already shared to team',
        message: (
          <>
            <strong>{name}</strong> is already in {teamName}'s library. Sharing again
            creates a separate copy that can be edited independently of the first.
          </>
        ),
        confirmLabel: 'Share a copy',
      })
      if (!ok) return
      await shareToTeam(id, targetTeamId, comment || undefined, true)
    }
    setShareDialogItem(null)
    toast(`Shared to ${teamName}'s library`, 'success')
    void refreshItems()
  }
  // Prompts/formatters are search_set items — label them by set_type.
  const itemKindLabel = (item: { kind: string; set_type: string | null }) =>
    item.kind === 'search_set' ? (item.set_type === 'prompt' ? 'Skill' : item.set_type || 'extraction') : (KIND_LABEL[item.kind] ?? 'item')

  const handleRemove = async (itemId: string) => {
    const item = items.find((i) => i.id === itemId)
    // Removing a bookmark leaves the underlying workflow/extraction alive (and
    // its name reserved). When the user may delete the real object, open the
    // choice dialog; otherwise be honest that only the bookmark goes away.
    if (item?.can_delete_underlying) {
      setDeleteTarget(item)
      return
    }
    const kindLabel = item ? itemKindLabel(item) : 'item'
    const ok = await confirm({
      title: `Remove ${kindLabel} from library?`,
      message: (
        <>
          Remove <strong>{item?.name ?? 'this item'}</strong> from this library? Only the
          bookmark is removed — the {kindLabel} itself is kept by its owner.
        </>
      ),
      confirmLabel: 'Remove',
      destructive: true,
    })
    if (!ok) return
    try {
      await remove(itemId)
      refreshFolders()
    } catch (err) {
      toast(err instanceof ApiError ? err.message : 'Failed to remove from library', 'error')
    }
  }

  const handleDeleteChoice = async (deleteUnderlying: boolean) => {
    if (!deleteTarget || deleting) return
    const { id, name } = deleteTarget
    const kindLabel = itemKindLabel(deleteTarget)
    setDeleting(true)
    try {
      await remove(id, deleteUnderlying ? { deleteUnderlying: true } : undefined)
      setDeleteTarget(null)
      refreshFolders()
      toast(
        deleteUnderlying
          ? `Deleted "${name}" permanently`
          : `Removed "${name}" from library — the ${kindLabel} itself was kept`,
        'success',
      )
    } catch (err) {
      toast(err instanceof ApiError ? err.message : `Failed to delete ${kindLabel}`, 'error')
    } finally {
      setDeleting(false)
    }
  }
  const handleMoveToFolder = async (itemId: string, folderUuid: string | null) => {
    await performItemAction(itemId, folderUuid ? `Move to ${folders.find(folder => folder.uuid === folderUuid)?.name || 'folder'}` : 'Remove from folder', async () => {
      await moveFolderItems([itemId], folderUuid)
      await Promise.all([refreshItems(), refreshFolders()])
    })
  }

  // Apply view filter + sort (folder filtering is handled server-side via useLibraryItems)
  const selectedCollection = isCollectionFilter
    ? collections.find(c => viewFilter === `collection:${c.id}`)
    : null
  const collectionItemIds = selectedCollection ? new Set(selectedCollection.item_ids) : null

  // In the default "All Items" view, an item that has been moved into a folder
  // belongs to that folder only — it should not also appear in the root list.
  // Favorites/Pinned and folder views are intentionally left untouched: the
  // first two span folders, and folder views are already server-side scoped.
  const scopedItems = viewFilter === 'all' && !search.trim() ? items.filter((i) => !i.folder) : items

  const filtered = scopedItems.filter((item) => {
    if (!matchesKindFilter(item, kindFilter)) return false
    if (viewFilter === 'favorites') return item.favorited
    if (viewFilter === 'pinned') return item.pinned
    if (collectionItemIds) return collectionItemIds.has(item.item_id)
    return true
  })

  const kindCounts = {
    all: scopedItems.length,
    workflow: scopedItems.filter((i) => matchesKindFilter(i, 'workflow')).length,
    extraction: scopedItems.filter((i) => matchesKindFilter(i, 'extraction')).length,
    prompt: scopedItems.filter((i) => matchesKindFilter(i, 'prompt')).length,
    formatter: scopedItems.filter((i) => matchesKindFilter(i, 'formatter')).length,
  }

  const sorted = [...filtered].sort((a, b) => {
    if (sortOption === 'az') return a.name.localeCompare(b.name)
    // Pinned first, then favorited
    if (a.pinned !== b.pinned) return a.pinned ? -1 : 1
    if (a.favorited !== b.favorited) return a.favorited ? -1 : 1
    // Then used items by most recent use; never-used items after them,
    // newest first — a fresh item must not outrank one actually run.
    if (Boolean(a.last_used_at) !== Boolean(b.last_used_at)) return a.last_used_at ? -1 : 1
    const aTime = a.last_used_at || a.created_at || ''
    const bTime = b.last_used_at || b.created_at || ''
    if (aTime !== bTime) return bTime.localeCompare(aTime)
    return 0
  })

  // Creation modal state
  type ModalType = 'workflow' | 'extraction' | 'prompt' | 'formatter' | null
  const router = useRouter({ warn: false })
  const [starter] = useState(() => {
    const kind = new URLSearchParams(location.search).get('browserSkill')
    return kind === 'demo' || kind === 'starter' ? browserSkillTemplate(kind === 'demo') : null
  })
  useEffect(() => {
    if (!starter) return
    const url = new URL(window.location.href)
    url.searchParams.delete('browserSkill')
    if (router) router.history.replace(`${url.pathname}${url.search}${url.hash}`)
    else window.history.replaceState(window.history.state, '', url)
  }, [router, starter])
  const [createModalType, setCreateModalType] = useState<ModalType>(starter ? 'prompt' : null)
  const [createName, setCreateName] = useState(starter?.title ?? '')
  const [createDesc, setCreateDesc] = useState(starter?.instructions ?? '')
  const [createWhen, setCreateWhen] = useState(starter?.when ?? '')
  // The setup guide's example Skill arrives pre-filled; say where the text came from.
  const [createFromExample, setCreateFromExample] = useState(starter?.example ?? false)
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)

  const openCreateModal = (type: NonNullable<ModalType>) => {
    setCreateModalType(type)
    setCreateName('')
    setCreateDesc('')
    setCreateWhen('')
    setCreateFromExample(false)
    setCreateError(null)
  }

  const closeCreateModal = () => {
    setCreateModalType(null)
    setCreateName('')
    setCreateDesc('')
    setCreateWhen('')
    setCreateFromExample(false)
    setCreateError(null)
  }

  // Upload-from-JSON support inside the creation modal
  const uploadInputRef = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)

  const handleUploadDefinition = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file || !createModalType) return
    setUploading(true)
    setCreateError(null)
    const personalLib = libraries.find((l) => l.scope === 'personal')
    try {
      if (createModalType === 'workflow') {
        const wf = await importWorkflow(file)
        if (personalLib) {
          await addItemToLibrary(personalLib.id, { item_id: wf.id, kind: 'workflow' })
        }
        closeCreateModal()
        refreshItems()
        openWorkflow(wf.id)
      } else {
        const ss = await importSearchSet(file, undefined, { title: createName, kind: createModalType })
        if (personalLib) {
          await addItemToLibrary(personalLib.id, { item_id: ss.id, kind: 'search_set' })
        }
        closeCreateModal()
        refreshItems()
        if (createModalType === 'extraction') {
          openExtraction(ss.uuid)
        }
      }
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : String(err))
    } finally {
      setUploading(false)
    }
  }

  // Skill and formatter rows open a preview; both kinds keep their
  // instruction editor available from the row menu.
  const [editingItem, setEditingItem] = useState<import('../../types/library').LibraryItem | null>(null)
  const [editMode, setEditMode] = useState<'preview' | 'edit'>('preview')
  const [editTitle, setEditTitle] = useState('')
  const [editContent, setEditContent] = useState('')
  const [editWhen, setEditWhen] = useState('')
  // The line the window opened with. Update sends when_to_use only when the
  // field changed, so a line the list didn't deliver is never saved over as
  // empty (support ticket: every Edit → Update erased it).
  const editWhenLoaded = useRef('')
  const [editItemId, setEditItemId] = useState<string | null>(null) // SearchSetItem ID
  const [editLoading, setEditLoading] = useState(false)
  const [editSaving, setEditSaving] = useState(false)
  const [editError, setEditError] = useState<string | null>(null)
  const [editLoadError, setEditLoadError] = useState<string | null>(null)
  const editLoadVersion = useRef(0)

  const openPromptModal = async (item: import('../../types/library').LibraryItem, mode: 'preview' | 'edit') => {
    const version = ++editLoadVersion.current
    setEditingItem(item)
    setEditMode(mode)
    setEditTitle(item.name)
    // Freshly created prompts keep their body in extraction_config.content
    // (surfaced as `description`); edited ones store it on
    // SearchSetItem.searchphrase. Show the description while the
    // authoritative searchphrase loads.
    setEditContent(item.description || '')
    setEditWhen(item.when_to_use || '')
    editWhenLoaded.current = (item.when_to_use || '').trim()
    setEditError(null)
    setEditLoadError(null)
    setEditItemId(null)
    if (item.item_uuid) {
      setEditLoading(true)
      try {
        const items = await listSearchSetItems(item.item_uuid)
        if (version !== editLoadVersion.current) return
        if (items.length > 0) {
          setEditItemId(items[0].id)
          setEditContent(items[0].searchphrase)
        }
      } catch (reason) {
        if (version === editLoadVersion.current) setEditLoadError(reason instanceof Error ? reason.message : 'Could not load this item.')
      }
      if (version === editLoadVersion.current) setEditLoading(false)
    } else setEditLoading(false)
  }

  const closeEditModal = () => {
    if (editSaving) return
    editLoadVersion.current++
    setEditingItem(null)
    setEditTitle('')
    setEditContent('')
    setEditWhen('')
    setEditItemId(null)
    setEditError(null)
  }

  const markUsed = (libraryItemId: string) => {
    touchItem(libraryItemId).then(() => refreshItems()).catch(() => {})
  }

  const usePromptInAssistant = () => {
    if (!editingItem || editLoading || editLoadError) return
    if (editingItem.set_type === 'prompt' && !editingItem.item_uuid) return
    const content = editContent.trim()
    if (!content) return
    markUsed(editingItem.id)
    const docs = selectedDocUuids
    const folderUuids = selectedFolderUuids
    closeEditModal()
    if (editingItem.set_type === 'prompt' && editingItem.item_uuid) {
      sendChatMessage('', { documentUuids: docs, folderUuids, skillUuid: editingItem.item_uuid })
    } else {
      sendChatMessage(content, { documentUuids: docs, folderUuids })
    }
  }

  const handleEditSave = async () => {
    if (!editingItem?.item_uuid || editLoading || editLoadError || editSaving) return
    const titleError = getNameError(editTitle, 'Title')
    if (titleError) {
      setEditError(titleError)
      return
    }
    const cleanTitle = normalizeName(editTitle)
    const editKind = (editingItem.set_type || 'extraction') as 'extraction' | 'prompt' | 'formatter'
    const siblingNames = items
      .filter((i) => i.id !== editingItem.id && matchesKindFilter(i, editKind))
      .map((i) => i.name)
    if (isDuplicateName(cleanTitle, siblingNames)) {
      setEditError(`You already have a ${editKind === 'prompt' ? 'Skill' : editKind} named "${cleanTitle}". Choose a different name.`)
      return
    }
    setEditSaving(true)
    setEditError(null)
    try {
      const whenChanged = editKind === 'prompt' && editWhen.trim() !== editWhenLoaded.current
      await updateSearchSet(editingItem.item_uuid, whenChanged ? { title: cleanTitle, when_to_use: editWhen.trim() } : { title: cleanTitle })
      if (editItemId) {
        await updateSearchSetItem(editItemId, { searchphrase: editContent, title: cleanTitle })
      } else {
        // Prompts created via the create modal don't have a SearchSetItem yet —
        // their body lives only in extraction_config.content. Materialize one so
        // the body persists through edits and is readable everywhere.
        await addSearchSetItem(editingItem.item_uuid, {
          searchphrase: editContent,
          title: cleanTitle,
        })
      }
      closeEditModal()
      refreshItems()
    } catch (e) {
      setEditError(e instanceof Error ? e.message : String(e))
    } finally {
      setEditSaving(false)
    }
  }

  const handleCreate = async () => {
    const nameError = getNameError(createName)
    if (nameError) {
      setCreateError(nameError)
      return
    }
    const cleanName = normalizeName(createName)
    if (createModalType && isDuplicateName(cleanName, items.filter((i) => matchesKindFilter(i, createModalType)).map((i) => i.name))) {
      setCreateError(`You already have a ${createModalType === 'prompt' ? 'Skill' : createModalType} named "${cleanName}". Choose a different name.`)
      return
    }
    setCreating(true)
    setCreateError(null)
    const personalLib = libraries.find((l) => l.scope === 'personal')
    try {
      if (createModalType === 'workflow') {
        const wf = await createWorkflow({ name: cleanName, description: createDesc.trim() || undefined })
        if (personalLib) {
          await addItemToLibrary(personalLib.id, { item_id: wf.id, kind: 'workflow' })
        }
        closeCreateModal()
        refreshItems()
        openWorkflow(wf.id)
      } else {
        // extraction, Skill, or formatter — all stored as SearchSets
        const config = createDesc.trim() ? { content: createDesc.trim() } : undefined
        const when = createModalType === 'prompt' && createWhen.trim() ? { when_to_use: createWhen.trim() } : {}
        const ss = await createSearchSet({ title: cleanName, set_type: createModalType ?? 'extraction', extraction_config: config, ...when })
        if (personalLib) {
          await addItemToLibrary(personalLib.id, { item_id: ss.id, kind: 'search_set' })
        }
        closeCreateModal()
        refreshItems()
        if (createModalType === 'extraction') {
          openExtraction(ss.uuid)
        }
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      console.error('Failed to create item:', e)
      setCreateError(msg)
    } finally {
      setCreating(false)
    }
  }

  // Modal config per type
  const modalConfig: Record<NonNullable<ModalType>, { title: string; namePlaceholder: string; showDesc: boolean; descPlaceholder: string }> = {
    workflow: {
      title: 'Start a workflow',
      namePlaceholder: 'Name your workflow',
      showDesc: true,
      descPlaceholder: "A one sentence description of the workflow's purpose.",
    },
    extraction: {
      title: 'Name the extraction',
      namePlaceholder: 'Name your extraction',
      showDesc: false,
      descPlaceholder: '',
    },
    prompt: {
      title: 'Skill creation',
      namePlaceholder: 'Title your Skill',
      showDesc: true,
      descPlaceholder: 'Write your Skill instructions here',
    },
    formatter: {
      title: 'Formatter creation',
      namePlaceholder: 'Title your formatter',
      showDesc: true,
      descPlaceholder: 'Write your formatting instructions here',
    },
  }

  if (libLoading && !libraries.length) {
    return (
      <div className="flex items-center justify-center h-full" style={{ fontSize: 'var(--workspace-font-control)', color: '#666' }}>
        Loading...
      </div>
    )
  }

  if (error && !libraries.length) {
    return (
      <div className="flex flex-col items-center justify-center h-full p-4 gap-3" style={{ fontSize: 'var(--workspace-font-control)', color: '#666' }}>
        <p>{error}</p>
        <button
          onClick={refresh}
          style={{
            borderRadius: 'var(--ui-radius, 12px)',
            background: 'var(--highlight-color, #eab308)',
            color: 'var(--highlight-text-color, #000)',
            padding: "var(--workspace-space-6) var(--workspace-space-12)",
            fontSize: 'var(--workspace-font-control)',
            fontWeight: 700,
            border: 'none',
            cursor: 'pointer',
          }}
        >
          Retry
        </button>
      </div>
    )
  }

  return (
    <div
      className="library-workspace flex flex-col h-full overflow-y-auto"
      style={{
        position: 'relative',
        backgroundColor: '#fff',
        ['--library-highlight' as string]: 'var(--highlight-color, #eab308)',
        ['--library-highlight-ink' as string]: 'color-mix(in srgb, var(--library-highlight) 30%, #1f2937)',
        ['--library-highlight-soft' as string]: 'color-mix(in srgb, var(--library-highlight) 18%, #ffffff)',
        ['--library-highlight-muted' as string]: 'color-mix(in srgb, var(--library-highlight) 10%, #f8f9fa)',
      }}
    >
      <WorkspaceSectionHeader title="Library" actions={
<div ref={newMenuRef} onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); setNewMenuOpen(false); newMenuRef.current?.querySelector<HTMLButtonElement>('button')?.focus() } }} style={{ position: 'relative', flexShrink: 0 }}>
              <button
                aria-expanded={newMenuOpen}
                aria-controls="library-new-options"
                onClick={() => setNewMenuOpen(!newMenuOpen)}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 'var(--workspace-space-4)',
                  borderRadius: 30,
                  backgroundColor: 'var(--highlight-color, #eab308)',
                  border: 'none',
                  padding: "var(--workspace-space-6) var(--workspace-space-16)",
                  fontSize: 'var(--workspace-font-control)',
                  fontWeight: 700,
                  color: 'var(--highlight-text-color, #000)',
                  cursor: 'pointer',
                  whiteSpace: 'nowrap',
                  transition: 'filter 0.15s',
                }}
              >
                <Plus style={{ width: 14, height: 14 }} />
                New
              </button>

              {newMenuOpen && (
                <div id="library-new-options" className="library-new-options" role="group" aria-label="Create a tool"
                  style={{
                    position: 'absolute',
                    right: 0,
                    top: 'calc(100% + 6px)',
                    zIndex: 1000,
                    minWidth: 220,
                    borderRadius: 'var(--ui-radius, 12px)',
                    border: '1px solid rgba(0,0,0,0.14)',
                    background: '#fff',
                    boxShadow: '0 10px 28px rgba(0,0,0,0.16)',
                    padding: 'var(--workspace-space-6)',
                  }}
                >
                  <p className="library-new-destination">Create in Mine</p>
                  <NewMenuItem icon={<Workflow style={{ width: 18, height: 18 }} />} label="New Workflow" description="Connect steps into a repeatable process" onClick={() => { setNewMenuOpen(false); openCreateModal('workflow') }} />
                  <NewMenuItem icon={<Filter style={{ width: 18, height: 18 }} />} label="New Extraction" description="Pull structured fields from documents" onClick={() => { setNewMenuOpen(false); openCreateModal('extraction') }} />
                  <NewMenuItem icon={<Terminal style={{ width: 18, height: 18 }} />} label="New Skill" description="Reuse instructions in the Assistant" onClick={() => { setNewMenuOpen(false); openCreateModal('prompt') }} />
                  <NewMenuItem icon={<Code style={{ width: 18, height: 18 }} />} label="New Formatter" description="Give responses a consistent structure" onClick={() => { setNewMenuOpen(false); openCreateModal('formatter') }} />
                </div>
              )}
            </div>
      }>
        {/* Saved ownership views and shared discovery. */}
        <div role="group" aria-label="Library views" className="library-scope-tabs" style={{ display: 'flex', gap: 0, margin: 0 }}>
          {([
            { key: 'mine' as const, label: 'Mine' },
            { key: 'team' as const, label: 'Team' },
            { key: 'explore' as const, label: 'Sample library' },
          ]).map(({ key, label }) => {
            const active = scope === key
            return (
              <button
                key={key}
                aria-pressed={active}
                onClick={() => {
                  setScope(key)
                  setViewsMenuOpen(false)
                  setViewFilter('all')
                  setFolderMenuOpen(null)
                  setRenamingFolder(null)
                  setNewFolderMode(false)
                }}
                style={{
                  padding: "0 var(--workspace-space-16)",
                  fontWeight: 500,
                  fontSize: 'var(--workspace-font-body)',
                  fontFamily: 'inherit',
                  borderRadius: 0,
                  lineHeight: '1.2',
                  minHeight: 34,
                  background: 'none',
                  border: 'none',
                  borderBottom: active ? '2px solid var(--library-highlight, #eab308)' : '2px solid transparent',
                  color: active ? 'var(--library-highlight-ink, #665000)' : '#5f6368',
                  cursor: 'pointer',
                  transition: 'color 0.15s',
                  whiteSpace: 'nowrap',
                }}
              >
                {label}
              </button>
            )
          })}
        </div>

        <div className="library-scope-context">
        <p>{scope === 'mine' ? 'Your tools, saved and ready to reuse.' : scope === 'team' ? 'Tools owned by or shared with your team.' : 'Discover shared tools. Save useful ones to Mine.'}</p>
        {scope !== 'explore' && <details className="library-task-help text-sm text-gray-600" onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); event.currentTarget.open = false; event.currentTarget.querySelector('summary')?.focus() } }}>
          <summary className="cursor-pointer py-1">Choosing a tool</summary>
          <div className="library-task-help-content" role="region" aria-label="Choosing a Library tool" tabIndex={0}>
          <div className="mt-2 flex flex-wrap gap-2">
            {([{ label: 'Review requirements', query: 'review', kind: 'workflow' }, { label: 'Extract budget details', query: 'budget', kind: 'extraction' }, { label: 'Summarize award conditions', query: 'award', kind: 'prompt' }] as const).map(task => <button type="button" key={task.label} className="rounded border border-gray-300 bg-white px-2 py-1 text-left" onClick={event => { setSearch(task.query); setKindFilter(task.kind); event.currentTarget.closest('details')?.removeAttribute('open') }}>{task.label}</button>)}
          </div>
          <p className="mt-2">These search your current library. Review the tool’s inputs and description; matching a task name does not establish quality.</p>
          <p className="mt-2">Saved references follow the original. Duplicate and Add to my library create independent copies.</p>
          <TaskHelpLink topic="library-tools">Choosing and reusing a Library tool</TaskHelpLink>
          </div>
        </details>}
        </div>
        {scope !== 'explore' && <WorkspaceSearchBar value={search} onChange={setSearch} label="Search library" placeholder="Search library…" />}
        {/* Row 3: Filter chips + sort (Explore has its own) */}
        <div className="library-filters" style={{ display: scope === 'explore' ? 'none' : 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--workspace-space-12)', paddingBottom: 'var(--workspace-space-2)' }}>
          <select className="library-kind-select" aria-label="Filter library by type" value={kindFilter} onChange={event => setKindFilter(event.target.value as KindFilter)}>
            {KIND_FILTERS.map(({ value, label }) => <option key={value} value={value}>{label} ({kindCounts[value]})</option>)}
          </select>
          <div className="library-kind-chips" style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-12)', alignItems: 'center' }}>
            {KIND_FILTERS.map(({ value, label }) => {
              const active = kindFilter === value
              const count = kindCounts[value]
              return (
                <button
                  key={value}
                  aria-pressed={active}
                  onClick={() => setKindFilter(value)}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 'var(--workspace-space-6)',
                    height: 32,
                    padding: "0 var(--workspace-space-12)",
                    borderRadius: 16,
                    border: active ? '1px solid var(--library-highlight-soft)' : '1px solid #dadce0',
                    backgroundColor: active ? 'var(--library-highlight-soft)' : '#fff',
                    fontSize: 'var(--workspace-font-control)',
                    fontFamily: 'inherit',
                    color: active ? 'var(--library-highlight-ink)' : '#3c4043',
                    cursor: 'pointer',
                    userSelect: 'none',
                    transition: 'all 0.15s',
                  }}
                >
                  <span>{label}</span>
                  <span
                    style={{
                      fontSize: 'var(--workspace-font-meta)',
                      fontWeight: 500,
                      color: active ? 'var(--library-highlight-ink)' : '#666',
                      opacity: active ? 0.85 : 1,
                    }}
                  >
                    {count}
                  </span>
                </button>
              )
            })}
          </div>
          <div style={{ flexShrink: 0, display: 'flex', justifyContent: 'flex-end', minWidth: 150 }}>
            <select
              aria-label="Sort library items"
              value={sortOption}
              onChange={(e) => setSortOption(e.target.value as SortOption)}
              style={{
                borderRadius: 999,
                fontSize: 'var(--workspace-font-control)',
                fontFamily: 'inherit',
                padding: "0 var(--workspace-space-32) 0 var(--workspace-space-12)",
                height: 32,
                border: "1px solid var(--workspace-border)",
                background: '#fff',
                color: '#3c4043',
                cursor: 'pointer',
              }}
            >
              <option value="recent">Recently Used</option>
              <option value="az">A-Z</option>
            </select>
          </div>
        </div>
      </WorkspaceSectionHeader>

      {/* ── Body: Explore has its own view; mine/team keep sidebar + results ── */}
      {scope === 'explore' ? (
        <div style={{ display: 'flex', flexDirection: 'column', flex: '1 0 0', minHeight: 'min(320px, 100%)', overflow: 'hidden' }}>
          <ExploreTab />
        </div>
      ) : (
      <div className="library-body" data-sidebar={sidebar.collapsed ? 'collapsed' : 'expanded'} style={{ display: 'flex', flex: '1 0 0', minHeight: 'min(240px, 100%)', overflow: 'hidden' }}>
        {/* The compact bar: on narrow panels, and on wide ones while the sidebar is collapsed. */}
        <div ref={viewsBarRef} className="library-views-bar">
        <button ref={viewsToggleRef} type="button" className="library-views-toggle" aria-expanded={viewsMenuOpen} aria-controls="library-saved-views" onClick={() => setViewsMenuOpen(open => !open)}>{viewsMenuOpen ? 'Close views & folders' : `View: ${viewFilter === 'all' ? 'All items' : viewFilter === 'favorites' ? 'Favorites' : viewFilter === 'pinned' ? 'Pinned' : folders.find(folder => folder.uuid === selectedFolder)?.name || 'Folder'} · Change`}</button>
        <button ref={sidebarExpandRef} type="button" className="library-sidebar-expand" aria-label="Show views and folders" title="Show views and folders" aria-expanded={false} aria-controls="library-saved-views" onClick={() => collapseSidebar(false)}>
          <PanelLeftOpen aria-hidden="true" style={{ width: 16, height: 16 }} />
        </button>
        </div>
        {/* Sidebar */}
        <div
          ref={sidebarRef}
          id="library-saved-views"
          className="library-sidebar"
          data-open={viewsMenuOpen}
          onKeyDown={(event) => {
            // Escape closes the compact menu, except while naming a folder.
            if (event.key !== 'Escape' || !viewsMenuOpen || (event.target as HTMLElement).tagName === 'INPUT') return
            setViewsMenuOpen(false)
            viewsToggleRef.current?.focus()
          }}
          style={{
            width: sidebarWidth,
            flexShrink: 0,
            minHeight: 0,
            borderRight: '1px solid #f0f0f0',
            backgroundColor: '#fafafa',
            padding: "var(--workspace-space-16) 0",
            overflowY: 'auto',
          }}
        >
          {/* Saved Views */}
          <div
            style={{
              padding: "0 var(--workspace-space-8) 0 var(--workspace-space-12)",
              marginBottom: 'var(--workspace-space-6)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 'var(--workspace-space-4)',
            }}
          >
            <span style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 700, textTransform: 'uppercase', color: '#666', letterSpacing: '0.5px' }}>
              Saved Views
            </span>
            <button ref={sidebarCollapseRef} type="button" className="library-sidebar-collapse" aria-label="Hide views and folders" title="Hide views and folders" aria-expanded={true} aria-controls="library-saved-views" onClick={() => collapseSidebar(true)}>
              <PanelLeftClose aria-hidden="true" style={{ width: 15, height: 15 }} />
            </button>
          </div>

          {([
            { view: 'all' as const, icon: Layers, label: 'All Items' },
            { view: 'favorites' as const, icon: Star, label: 'Favorites' },
            { view: 'pinned' as const, icon: Pin, label: 'Pinned' },
          ]).map(({ view, icon: Icon, label }) => {
            const isActive = viewFilter === view
            const count =
              view === 'favorites'
                ? items.filter((i) => i.favorited).length
                : view === 'pinned'
                  ? items.filter((i) => i.pinned).length
                  : 0
            return (
              <button
                type="button"
                key={view}
                aria-pressed={isActive}
                onClick={() => { setViewFilter(view); setViewsMenuOpen(false) }}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  width: '100%', border: 0, textAlign: 'left', fontFamily: 'inherit',
                  padding: "var(--workspace-space-12) var(--workspace-space-12) var(--workspace-space-12) var(--workspace-space-12)",
                  cursor: 'pointer',
                  fontSize: 'var(--workspace-font-meta)',
                  fontWeight: isActive ? 600 : 500,
                  color: isActive ? 'var(--library-highlight-ink)' : '#4a4a4a',
                  backgroundColor: isActive ? 'var(--library-highlight-soft)' : 'transparent',
                  borderLeft: isActive ? '3px solid var(--library-highlight)' : '3px solid transparent',
                  transition: 'background 0.1s',
                }}
              >
                <Icon style={{ width: 13, height: 13, marginRight: 7, flexShrink: 0 }} />
                <span style={{ flex: 1 }}>{label}</span>
                {count > 0 && (
                  <span style={{ marginLeft: 'auto', fontSize: 'var(--workspace-font-meta)', color: '#6b7280', fontWeight: 400 }}>{count}</span>
                )}
              </button>
            )
          })}

          <OrganizationHelp />
          {/* Folders section — personal and team scopes */}
          {(
            <div style={{ marginTop: 'var(--workspace-space-16)' }}>
              {/* Folders header row */}
              <div
                style={{
                  padding: "0 var(--workspace-space-8) 0 var(--workspace-space-12)",
                  marginBottom: 'var(--workspace-space-4)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                }}
              >
                <span style={{ fontSize: 'var(--workspace-font-meta)', fontWeight: 700, textTransform: 'uppercase', color: '#666', letterSpacing: '0.5px' }}>
                  Folders
                </span>
                <button
                  type="button"
                  title="New folder"
                  aria-label="New folder"
                  disabled={folderSaving}
                  onClick={() => { setNewFolderMode(true); setNewFolderName(''); setFolderSaveError(null) }}
                  style={{
                    background: 'none',
                    border: 'none',
                    padding: "var(--workspace-space-2) var(--workspace-space-4)",
                    cursor: 'pointer',
                    color: '#6b7280',
                    display: 'flex',
                    alignItems: 'center',
                    borderRadius: 'var(--workspace-radius-small)',
                    lineHeight: 1,
                  }}
                  onMouseEnter={(e) => { e.currentTarget.style.color = '#555' }}
                  onMouseLeave={(e) => { e.currentTarget.style.color = '#6b7280' }}
                >
                  <FolderPlus style={{ width: 13, height: 13 }} />
                </button>
              </div>

              {foldersError && <div role="alert" style={{ padding: 'var(--workspace-space-12)', fontSize: 'var(--workspace-font-meta)', color: '#b91c1c' }}>Folders unavailable. {foldersError} <button type="button" onClick={() => void refreshFolders()}>Retry folders</button></div>}
              {folderSaveError && <p role="alert" style={{ padding: "0 var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', color: '#b91c1c' }}>{folderSaveError}</p>}
              {foldersLoading && <p role="status" style={{ padding: "0 var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)' }}>Loading folders…</p>}
              {/* New folder input */}
              {newFolderMode && (
                <div style={{ padding: "var(--workspace-space-4) var(--workspace-space-8) var(--workspace-space-4) var(--workspace-space-12)" }}>
                  <input
                    autoFocus
                    type="text"
                    aria-label="New Library folder name"
                    disabled={folderSaving}
                    value={newFolderName}
                    maxLength={MAX_NAME_LENGTH}
                    onChange={(e) => setNewFolderName(e.target.value)}
                    placeholder="Folder name"
                    onKeyDown={(e) => {
                      if (e.nativeEvent.isComposing) return
                      if (e.key === 'Enter' && newFolderName.trim()) {
                        e.preventDefault(); void submitFolder()
                      } else if (e.key === 'Escape' && !folderSaving) {
                        setNewFolderMode(false)
                        setNewFolderName('')
                      }
                    }}
                    style={{
                      width: '100%',
                      fontSize: 'var(--workspace-font-meta)',
                      padding: "var(--workspace-space-4) var(--workspace-space-6)",
                      border: "1px solid var(--workspace-border)",
                      borderRadius: 'var(--workspace-radius-small)',
                      outline: 'none',
                      fontFamily: 'inherit',
                      boxSizing: 'border-box',
                    }}
                  />
                  <div className="library-folder-form-actions"><button type="button" disabled={folderSaving || !newFolderName.trim()} onClick={() => void submitFolder()}>{folderSaving ? 'Saving…' : 'Create folder'}</button><button type="button" disabled={folderSaving} onClick={() => { setNewFolderMode(false); setFolderSaveError(null) }}>Cancel</button></div>
                </div>
              )}

              {/* Folder list */}
              {folders.length === 0 && !newFolderMode && !foldersLoading && !foldersError && (
                <div style={{ padding: "var(--workspace-space-4) var(--workspace-space-12)", fontSize: 'var(--workspace-font-meta)', color: '#6b7280', fontStyle: 'italic' }}>
                  No folders yet
                </div>
              )}
              {folders.map((folder) => {
                const isActive = viewFilter === folder.uuid
                const isRenaming = renamingFolder === folder.uuid
                const isMenuOpen = folderMenuOpen === folder.uuid
                return (
                  <div
                    key={folder.uuid}
                    style={{ position: 'relative' }}
                  >
                    {isRenaming ? (
                      <div style={{ padding: "var(--workspace-space-4) var(--workspace-space-8) var(--workspace-space-4) var(--workspace-space-12)" }}>
                        <input
                          autoFocus
                          type="text"
                          aria-label="Rename Library folder"
                          disabled={folderSaving}
                          value={renameValue}
                          maxLength={MAX_NAME_LENGTH}
                          onChange={(e) => setRenameValue(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.nativeEvent.isComposing) return
                            if (e.key === 'Enter' && renameValue.trim()) {
                              e.preventDefault(); void submitFolder(folder.uuid)
                            } else if (e.key === 'Escape' && !folderSaving) {
                              setRenamingFolder(null)
                            }
                          }}
                          style={{
                            width: '100%',
                            fontSize: 'var(--workspace-font-meta)',
                            padding: "var(--workspace-space-4) var(--workspace-space-6)",
                            border: "1px solid var(--workspace-border)",
                            borderRadius: 'var(--workspace-radius-small)',
                            outline: 'none',
                            fontFamily: 'inherit',
                            boxSizing: 'border-box',
                          }}
                        />
                        <div className="library-folder-form-actions"><button type="button" disabled={folderSaving || !renameValue.trim()} onClick={() => void submitFolder(folder.uuid)}>{folderSaving ? 'Saving…' : 'Save folder name'}</button><button type="button" disabled={folderSaving} onClick={() => { setRenamingFolder(null); setFolderSaveError(null) }}>Cancel</button></div>
                      </div>
                    ) : (
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          padding: "7px var(--workspace-space-6) 7px var(--workspace-space-12)",
                          cursor: 'pointer',
                          fontSize: 'var(--workspace-font-meta)',
                          fontWeight: isActive ? 600 : 500,
                          color: isActive ? 'var(--library-highlight-ink)' : '#4a4a4a',
                          backgroundColor: isActive ? 'var(--library-highlight-soft)' : 'transparent',
                          borderLeft: isActive ? '3px solid var(--library-highlight)' : '3px solid transparent',
                          transition: 'background 0.1s',
                          gap: 0,
                        }}
                        onMouseEnter={(e) => {
                          if (!isActive) e.currentTarget.style.backgroundColor = '#f0f0f0'
                          const btn = e.currentTarget.querySelector('.folder-menu-btn') as HTMLElement
                          if (btn) btn.style.opacity = '1'
                        }}
                        onMouseLeave={(e) => {
                          if (!isActive) e.currentTarget.style.backgroundColor = 'transparent'
                          if (!isMenuOpen) {
                            const btn = e.currentTarget.querySelector('.folder-menu-btn') as HTMLElement
                            if (btn) btn.style.opacity = '0'
                          }
                        }}
                      >
                        <button type="button" aria-label={`Open folder ${folder.name}`} aria-pressed={isActive} onClick={() => { setViewFilter(folder.uuid); setViewsMenuOpen(false) }} style={{ display: 'flex', alignItems: 'center', flex: 1, minWidth: 0, background: 'none', border: 0, padding: "var(--workspace-space-4) 0", textAlign: 'left', color: 'inherit', font: 'inherit', cursor: 'pointer' }}>
                        {isActive
                          ? <FolderOpen style={{ width: 13, height: 13, marginRight: 7, flexShrink: 0 }} />
                          : <Folder style={{ width: 13, height: 13, marginRight: 7, flexShrink: 0 }} />
                        }
                        <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {folder.name}
                        </span>
                        <span style={{ fontSize: 'var(--workspace-font-meta)', color: '#59616b', marginRight: 'var(--workspace-space-4)', flexShrink: 0 }}>
                          {folder.item_count}
                        </span>
                        </button>
                        <button
                          type="button"
                          aria-label={`Folder actions: ${folder.name}`}
                          aria-expanded={isMenuOpen}
                          className="folder-menu-btn"
                          onClick={(e) => {
                            e.stopPropagation()
                            folderMenuTrigger.current = e.currentTarget
                            if (!isMenuOpen) {
                              const rect = e.currentTarget.getBoundingClientRect()
                              setFolderMenuPos({ top: Math.min(rect.bottom + 4, window.innerHeight - 108), left: Math.min(rect.left, window.innerWidth - 160) })
                            }
                            setFolderMenuOpen(isMenuOpen ? null : folder.uuid)
                          }}
                          style={{
                            background: 'none',
                            border: 'none',
                            padding: "var(--workspace-space-2) var(--workspace-space-4)",
                            cursor: 'pointer',
                            color: '#666',
                            display: 'flex',
                            alignItems: 'center',
                            borderRadius: 'var(--workspace-radius-small)',
                            opacity: 1,
                            transition: 'opacity 0.1s',
                            flexShrink: 0,
                          }}
                        >
                          <MoreHorizontal style={{ width: 16, height: 16 }} />
                        </button>
                      </div>
                    )}

                    {/* Folder context menu — rendered via portal to escape overflow:hidden */}
                    {isMenuOpen && createPortal(
                      <div
                        ref={folderMenuRef}
                        role="group"
                        aria-label={`Actions for folder ${folder.name}`}
                        onKeyDown={e => {
                          if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); setFolderMenuOpen(null); folderMenuTrigger.current?.focus() }
                        }}
                        style={{
                          position: 'fixed',
                          left: folderMenuPos.left,
                          top: folderMenuPos.top,
                          zIndex: 9999,
                          minWidth: 140,
                          borderRadius: 'var(--workspace-radius-medium)',
                          border: '1px solid rgba(0,0,0,0.14)',
                          background: '#fff',
                          boxShadow: '0 6px 18px rgba(0,0,0,0.14)',
                          padding: 'var(--workspace-space-4)',
                        }}
                      >
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            setRenamingFolder(folder.uuid)
                            setRenameValue(folder.name)
                            setFolderSaveError(null)
                            setFolderMenuOpen(null)
                          }}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            gap: 'var(--workspace-space-8)',
                            width: '100%',
                            background: 'none',
                            border: 'none',
                            padding: "var(--workspace-space-8) var(--workspace-space-12)",
                            fontSize: 'var(--workspace-font-meta)',
                            color: '#1f2937',
                            cursor: 'pointer',
                            borderRadius: 'var(--workspace-radius-small)',
                            textAlign: 'left',
                          }}
                          onMouseEnter={(e) => { e.currentTarget.style.backgroundColor = '#f3f4f6' }}
                          onMouseLeave={(e) => { e.currentTarget.style.backgroundColor = 'transparent' }}
                        >
                          <Pencil style={{ width: 12, height: 12, color: '#6b7280' }} />
                          Rename
                        </button>
                        <button
                          onClick={async (e) => {
                            e.stopPropagation()
                            const ok = await confirm({
                              title: 'Delete folder?',
                              message: (
                                <>
                                  Are you sure you want to delete the folder <strong>{folder.name}</strong>? Items inside will be moved out of the folder (not deleted). This action cannot be undone.
                                </>
                              ),
                              confirmLabel: 'Delete',
                              destructive: true,
                            })
                            if (!ok) {
                              setFolderMenuOpen(null)
                              return
                            }
                            if (folderSavingRef.current) return
                            const scopeAtStart = currentScope.current
                            folderSavingRef.current = true; setFolderSaving(true); setFolderSaveError(null)
                            try {
                              await removeFolder(folder.uuid)
                              await refreshItems()
                              if (currentScope.current === scopeAtStart) {
                                setViewFilter(current => current === folder.uuid ? 'all' : current)
                                setFolderMenuOpen(null)
                              }
                            } catch (reason) {
                              if (currentScope.current === scopeAtStart) { setFolderSaveError(reason instanceof Error ? reason.message : 'Could not delete this folder.'); setFolderMenuOpen(null) }
                            } finally { folderSavingRef.current = false; setFolderSaving(false) }
                          }}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            gap: 'var(--workspace-space-8)',
                            width: '100%',
                            background: 'none',
                            border: 'none',
                            padding: "var(--workspace-space-8) var(--workspace-space-12)",
                            fontSize: 'var(--workspace-font-meta)',
                            color: '#dc2626',
                            cursor: 'pointer',
                            borderRadius: 'var(--workspace-radius-small)',
                            textAlign: 'left',
                          }}
                          onMouseEnter={(e) => { e.currentTarget.style.backgroundColor = '#fef2f2' }}
                          onMouseLeave={(e) => { e.currentTarget.style.backgroundColor = 'transparent' }}
                        >
                          <Trash2 style={{ width: 12, height: 12 }} />
                          Delete
                        </button>
                      </div>,
                      document.body,
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>

        {/* Drag handle — resize the sidebar */}
        <div className="library-sidebar-resizer"
          onMouseDown={(e) => {
            sidebarLeftRef.current = sidebarRef.current?.getBoundingClientRect().left ?? 0
            setResizing(true)
            e.preventDefault()
          }}
          onDoubleClick={() => setSidebarWidth(SIDEBAR_MIN)}
          title="Drag to resize · double-click to reset"
          style={{
            width: 6,
            flexShrink: 0,
            cursor: 'col-resize',
            backgroundColor: resizing ? 'var(--library-highlight)' : 'transparent',
            transition: resizing ? 'none' : 'background 0.15s',
            zIndex: 1,
          }}
          onMouseEnter={(e) => { if (!resizing) e.currentTarget.style.backgroundColor = '#e0e0e0' }}
          onMouseLeave={(e) => { if (!resizing) e.currentTarget.style.backgroundColor = 'transparent' }}
        />

        {/* Results pane */}
        <div className="library-results" style={{ flexGrow: 1, display: 'flex', flexDirection: 'column', minWidth: 0, minHeight: 0, overflow: 'hidden', backgroundColor: '#fff', borderRight: '1px solid #f0f0f0' }}>
          {/* Collection filter banner */}
          {selectedCollection && (
            <div style={{ padding: "var(--workspace-space-12) var(--workspace-space-24)", background: '#f8f9fa', borderBottom: '1px solid #f0f0f0', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexShrink: 0 }}>
              <div>
                <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, color: '#202124' }}>{selectedCollection.title}</div>
                {selectedCollection.description && (
                  <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#666', marginTop: 'var(--workspace-space-2)' }}>{selectedCollection.description}</div>
                )}
              </div>
              <button
                type="button"
                aria-label="Clear collection filter"
                onClick={() => setViewFilter('all')}
                style={{
                  background: 'none',
                  border: 'none',
                  padding: 'var(--workspace-space-4)',
                  cursor: 'pointer',
                  color: '#666',
                  display: 'flex',
                  alignItems: 'center',
                  borderRadius: 'var(--workspace-radius-small)',
                }}
                onMouseEnter={(e) => { e.currentTarget.style.color = '#333' }}
                onMouseLeave={(e) => { e.currentTarget.style.color = '#666' }}
              >
                <X style={{ width: 16, height: 16 }} />
              </button>
            </div>
          )}

          {/* List header */}
          <div className="library-list-header"
            style={{
              display: 'grid',
              gridTemplateColumns: '1fr 100px',
              padding: "var(--workspace-space-12) var(--workspace-space-24)",
              backgroundColor: '#fff',
              borderBottom: '1px solid #f0f0f0',
              fontSize: 'var(--workspace-font-meta)',
              fontWeight: 500,
              color: '#5f6368',
              textTransform: 'uppercase',
              letterSpacing: '0.5px',
            }}
          >
            <div>{folders.find(folder => folder.uuid === selectedFolder)?.name || (viewFilter === 'favorites' ? 'Favorites' : viewFilter === 'pinned' ? 'Pinned' : folders.length && !search.trim() ? 'Tools outside folders' : 'Tools')} <span className="library-result-count">{sorted.length}</span></div>
            <div style={{ textAlign: 'right' }}>Last Used</div>
          </div>

          {/* Items list */}
          <div role="region" aria-label="Saved Library items" style={{ flexGrow: 1, overflowY: 'auto', minHeight: 0, padding: 0 }}>
            <div className="library-recovery-feedback">
            {error && <div role="alert" className="library-feedback">{error} <button type="button" onClick={() => void refresh()}>Retry libraries</button></div>}
            {itemsError && <div role="alert" className="library-feedback">Items unavailable. {itemsError} <button type="button" onClick={() => void refreshItems()}>Retry items</button></div>}
            {itemAction?.scope === currentScope.current && <div role={itemAction.error ? 'alert' : 'status'} className="library-feedback">{itemAction.pending ? 'Saving… ' : itemAction.error ? 'Not saved. ' : 'Saved. '}{itemAction.label}{itemAction.error && <> — {itemAction.error} <button type="button" onClick={itemAction.retry}>Retry item action</button></>}</div>}
            {itemsLoading && items.length > 0 && <div role="status" className="library-feedback">Refreshing items…</div>}
            </div>
            {itemsLoading && !items.length ? (
              <div style={{ padding: 40, textAlign: 'center', color: '#666', fontSize: 'var(--workspace-font-control)' }}>Loading...</div>
            ) : itemsError && !items.length ? null : sorted.length === 0 ? (
              <div style={{ maxWidth: 360, margin: '0 auto', padding: "64px var(--workspace-space-32)", textAlign: 'center' }}>
                <h2 style={{ margin: 0, color: '#303030', fontSize: 'var(--workspace-font-card-title)', fontWeight: 700 }}>
                  {selectedFolder && !search.trim() && kindFilter === 'all' ? 'This folder is empty' : hasActiveFilters ? 'No items match these filters' : scope === 'team' ? 'Build a shared team library' : 'Your library is ready for its first tool'}
                </h2>
                <p style={{ margin: "var(--workspace-space-12) 0 var(--workspace-space-20)", color: '#5f6368', fontSize: 'var(--workspace-font-control)', lineHeight: 1.55 }}>
                  {hasActiveFilters
                    ? selectedFolder && !search.trim() && kindFilter === 'all' ? 'Move tools here from their item actions, or return to all items.' : 'Try clearing a filter or searching with a different term.'
                    : scope === 'team' ? 'Use Share in a tool’s actions in Mine to send a team copy. New tools start in Mine.' : 'Create a workflow, extraction, Skill, or formatter, or explore shared tools for a starting point.'}
                </p>
                {hasActiveFilters ? (
                  <button
                    type="button"
                    onClick={() => {
                      setSearch('')
                      setViewFilter('all')
                      setKindFilter('all')
                    }}
                    style={{ border: "1px solid var(--workspace-border)", borderRadius: 'var(--workspace-radius-medium)', padding: "var(--workspace-space-8) var(--workspace-space-12)", background: '#fff', color: '#303030', fontSize: 'var(--workspace-font-control)', fontWeight: 600, cursor: 'pointer' }}
                  >
                    Clear filters
                  </button>
                ) : (
                  <div style={{ display: 'flex', gap: 'var(--workspace-space-16)', justifyContent: 'center', alignItems: 'center', flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      onClick={() => scope === 'team' ? setScope('mine') : openCreateModal('workflow')}
                      style={{ border: 0, borderRadius: 'var(--workspace-radius-medium)', padding: "var(--workspace-space-8) var(--workspace-space-12)", background: 'var(--library-highlight, #eab308)', color: 'var(--highlight-text-color, #000)', fontSize: 'var(--workspace-font-control)', fontWeight: 700, cursor: 'pointer' }}
                    >
                      {scope === 'team' ? 'Choose from Mine' : 'Create a workflow'}
                    </button>
                    {/* Ready-made starting points live under Everyone (#961). */}
                    <button
                      type="button"
                      onClick={() => setScope('explore')}
                      style={{ border: 0, padding: 0, background: 'none', color: '#303030', fontSize: 'var(--workspace-font-control)', fontWeight: 600, fontFamily: 'inherit', cursor: 'pointer' }}
                    >
                      Browse the sample library →
                    </button>
                  </div>
                )}
              </div>
            ) : (
              sorted.map((item) => (
                <LibraryItemRow
                  key={item.id}
                  item={item}
                  busy={itemAction?.scope === currentScope.current && itemAction.pending}
                  scope={scope}
                  onPin={handlePin}
                  onFavorite={handleFavorite}
                  onClone={handleClone}
                  onShare={handleShare}
                  onRemove={handleRemove}
                  onEdit={(it) => openPromptModal(it, 'edit')}
                  onMoveToFolder={handleMoveToFolder}
                  folders={folders}
                  qualityTier={item.quality_tier}
                  qualityScore={item.quality_score}
                  regressionPending={item.regression_pending_review}
                  onOpen={(it) => {
                    // Opening is not using: a workflow's or extraction's
                    // last-used comes from its run history (server-side).
                    if (it.kind === 'workflow') {
                      openWorkflow(it.item_id)
                    } else if (it.set_type === 'prompt' || it.set_type === 'formatter') {
                      // A click shows what a Skill says before it runs; it
                      // starts in chat only from the preview's Run Skill.
                      openPromptModal(it, 'preview')
                    } else if (it.kind === 'search_set') {
                      openExtraction(it.item_uuid || it.item_id)
                    }
                  }}
                />
              ))
            )}
          </div>
        </div>
      </div>
      )}

      {/* Delete-choice Modal: remove bookmark vs. permanently delete the object */}
      {deleteTarget && (
        <div
          style={{
            position: 'absolute',
            inset: 0,
            zIndex: 2000,
            display: 'flex',
            alignItems: 'flex-start',
            justifyContent: 'center',
            paddingTop: '8%',
            backgroundColor: 'rgba(0,0,0,0.4)',
          }}
          onClick={() => { if (!deleting) setDeleteTarget(null) }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label={`Delete ${itemKindLabel(deleteTarget)}?`}
            style={{
              backgroundColor: '#fff',
              borderRadius: 'var(--ui-radius, 12px)',
              padding: "28px var(--workspace-space-32)",
              width: '90%',
              maxWidth: 480,
              boxShadow: '0 20px 60px rgba(0,0,0,0.2)',
            }}
          >
            <h2 style={{ margin: "0 0 var(--workspace-space-12)", fontSize: 'var(--workspace-font-page-title)', fontWeight: 600, color: '#202124', textAlign: 'left' }}>
              Delete {itemKindLabel(deleteTarget)}?
            </h2>
            <p style={{ margin: "0 0 var(--workspace-space-20)", fontSize: 'var(--workspace-font-body)', color: '#5f6368', lineHeight: 1.5 }}>
              <strong style={{ color: '#202124' }}>{deleteTarget.name}</strong> can be removed from
              this library only — it still exists, keeps its name, and can be added back later.
              Or delete it permanently, which removes the {itemKindLabel(deleteTarget)} and its run
              history everywhere and cannot be undone.
            </p>
            <div style={{ display: 'flex', gap: 'var(--workspace-space-12)', alignItems: 'center', flexWrap: 'wrap' }}>
              <button
                onClick={() => handleDeleteChoice(true)}
                disabled={deleting}
                style={{
                  padding: "var(--workspace-space-12) var(--workspace-space-20)",
                  fontSize: 'var(--workspace-font-body)',
                  fontWeight: 700,
                  fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-medium)',
                  border: 'none',
                  backgroundColor: '#dc2626',
                  color: '#fff',
                  cursor: deleting ? 'not-allowed' : 'pointer',
                  opacity: deleting ? 0.5 : 1,
                }}
              >
                {deleting ? 'Deleting...' : 'Delete permanently'}
              </button>
              <button
                onClick={() => handleDeleteChoice(false)}
                disabled={deleting}
                style={{
                  padding: "var(--workspace-space-12) var(--workspace-space-20)",
                  fontSize: 'var(--workspace-font-body)',
                  fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-medium)',
                  border: "1px solid var(--workspace-border)",
                  backgroundColor: '#fff',
                  color: '#202124',
                  cursor: deleting ? 'not-allowed' : 'pointer',
                  opacity: deleting ? 0.5 : 1,
                }}
              >
                Remove from library only
              </button>
              <button
                onClick={() => setDeleteTarget(null)}
                disabled={deleting}
                style={{
                  padding: "var(--workspace-space-12) var(--workspace-space-20)",
                  fontSize: 'var(--workspace-font-body)',
                  fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-medium)',
                  border: 'none',
                  backgroundColor: 'transparent',
                  color: '#5f6368',
                  cursor: deleting ? 'not-allowed' : 'pointer',
                }}
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Creation Modal (workflow / extraction / prompt / formatter) */}
      {createModalType && createPortal(
        <div
          style={{
            position: 'fixed',
            inset: 0,
            zIndex: 2000,
            display: 'flex',
            alignItems: 'flex-start',
            justifyContent: 'center',
            padding: 'max(24px, 8vh) 16px 24px',
            overflowY: 'auto',
            backgroundColor: 'rgba(0,0,0,0.4)',
          }}
          onClick={closeCreateModal}
        >
          <FocusTrap focusTrapOptions={{ allowOutsideClick: true, escapeDeactivates: false }}>
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="library-create-title"
            aria-describedby={createFromExample ? 'library-create-example-note' : undefined}
            onKeyDown={event => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); if (!creating && !uploading) closeCreateModal() } }}
            onClick={(e) => e.stopPropagation()}
            style={{
              backgroundColor: '#fff',
              borderRadius: 'var(--ui-radius, 12px)',
              padding: '24px',
              width: '100%',
              maxWidth: 480,
              boxShadow: '0 20px 60px rgba(0,0,0,0.2)',
            }}
          >
            <h2 id="library-create-title" style={{ margin: "0 0 var(--workspace-space-20)", fontSize: 'var(--workspace-font-page-title)', fontWeight: 600, color: '#202124', textAlign: 'left' }}>
              {modalConfig[createModalType].title}
            </h2>
            {createFromExample && (
              <p id="library-create-example-note" style={{ margin: "0 0 var(--workspace-space-16)", fontSize: 'var(--workspace-font-control)', lineHeight: 1.45, color: '#526071', textAlign: 'left' }}>
                This is an example Skill from Vandalizer. It reads two public University of Idaho pages. You can edit it before saving.
              </p>
            )}
            <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
              <input
                type="text"
                aria-label={modalConfig[createModalType].namePlaceholder}
                value={createName}
                onChange={(e) => { setCreateName(e.target.value); if (createError) setCreateError(null) }}
                placeholder={modalConfig[createModalType].namePlaceholder}
                autoFocus
                maxLength={MAX_NAME_LENGTH}
                style={{
                  width: '100%',
                  padding: "var(--workspace-space-12) var(--workspace-space-16)",
                  fontSize: 'var(--workspace-font-body)',
                  fontFamily: 'inherit',
                  border: "1px solid var(--workspace-border)",
                  borderRadius: 'var(--workspace-radius-medium)',
                  outline: 'none',
                  boxSizing: 'border-box',
                }}
                onKeyDown={(e) => e.key === 'Enter' && !modalConfig[createModalType].showDesc && handleCreate()}
              />
              <div style={{ marginTop: 'var(--workspace-space-4)', textAlign: 'right', fontSize: 'var(--workspace-font-meta)', color: createName.length >= MAX_NAME_LENGTH ? '#b91c1c' : '#526071' }}>
                {createName.length}/{MAX_NAME_LENGTH}
              </div>
            </div>
            {createModalType === 'prompt' && <BrowserSkillHelp onStart={!createDesc.trim() ? instructions => { setCreateDesc(instructions); setCreateFromExample(false) } : undefined} />}
            {createModalType === 'prompt' && (
              <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
              <label className="library-field-label" htmlFor="library-create-when">When to use (optional)</label>
              <input id="library-create-when"
                type="text"
                value={createWhen}
                onChange={(e) => setCreateWhen(e.target.value)}
                placeholder="For example: reviewing a new award notice against our intake checklist"
                maxLength={WHEN_TO_USE_MAX}
                aria-describedby="library-create-when-help"
                style={{
                  width: '100%',
                  padding: "var(--workspace-space-12) var(--workspace-space-16)",
                  fontSize: 'var(--workspace-font-body)',
                  fontFamily: 'inherit',
                  border: "1px solid var(--workspace-border)",
                  borderRadius: 'var(--workspace-radius-medium)',
                  outline: 'none',
                  boxSizing: 'border-box',
                }}
              />
              <div id="library-create-when-help" style={{ marginTop: 'var(--workspace-space-4)', fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                Describe the task this Skill is for. Chat uses this description to find a matching Skill. Required to add the Skill to Core Skills in Assistant settings; optional when choosing it for one conversation.
              </div>
              </div>
            )}
            {modalConfig[createModalType].showDesc && (
              <div style={{ marginBottom: 'var(--workspace-space-20)' }}>
                <textarea
                  aria-label={modalConfig[createModalType].descPlaceholder}
                  value={createDesc}
                  // Once the example's instructions are cleared, what follows is the person's own text.
                  onChange={(e) => { setCreateDesc(e.target.value); if (!e.target.value.trim()) setCreateFromExample(false) }}
                  placeholder={modalConfig[createModalType].descPlaceholder}
                  rows={createModalType === 'workflow' ? 5 : 10}
                  style={{
                    width: '100%',
                    padding: "var(--workspace-space-12) var(--workspace-space-16)",
                    fontSize: 'var(--workspace-font-body)',
                    fontFamily: 'inherit',
                    border: "1px solid var(--workspace-border)",
                    borderRadius: 'var(--workspace-radius-medium)',
                    outline: 'none',
                    resize: 'vertical',
                    boxSizing: 'border-box',
                  }}
                />
              </div>
            )}
            {createError && (
              <div role="alert" style={{ marginBottom: 'var(--workspace-space-12)', padding: "var(--workspace-space-12) var(--workspace-space-16)", backgroundColor: '#fef2f2', border: '1px solid #fecaca', borderRadius: 'var(--workspace-radius-medium)', fontSize: 'var(--workspace-font-control)', color: '#991b1b' }}>
                {createError}
              </div>
            )}
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-12)', alignItems: 'center' }}>
              <button
                onClick={handleCreate}
                disabled={creating || uploading || !createName.trim()}
                style={{
                  padding: "var(--workspace-space-12) var(--workspace-space-20)",
                  fontSize: 'var(--workspace-font-body)',
                  fontWeight: 700,
                  fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-medium)',
                  border: 'none',
                  backgroundColor: 'var(--highlight-color, #eab308)',
                  color: 'var(--highlight-text-color, #000)',
                  cursor: creating || uploading || !createName.trim() ? 'not-allowed' : 'pointer',
                  opacity: creating || uploading || !createName.trim() ? 0.5 : 1,
                }}
              >
                {creating
                  ? 'Creating...'
                  : createModalType === 'workflow' ? 'Create Workflow'
                  : createModalType === 'prompt' ? 'Create Skill'
                  : createModalType === 'formatter' ? 'Create Formatter'
                  : 'Create Extraction'}
              </button>
              <button
                onClick={closeCreateModal}
                style={{
                  padding: "var(--workspace-space-12) var(--workspace-space-20)",
                  fontSize: 'var(--workspace-font-body)',
                  fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-medium)',
                  border: "1px solid var(--workspace-border)",
                  backgroundColor: '#fff',
                  color: '#5f6368',
                  cursor: 'pointer',
                }}
              >
                Close
              </button>
              {createModalType && (
                <>
                  <button
                    onClick={() => uploadInputRef.current?.click()}
                    disabled={creating || uploading}
                    title={`Upload a ${createModalType === 'prompt' ? 'Skill' : createModalType} JSON definition`}
                    style={{
                      marginLeft: 'auto',
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 'var(--workspace-space-6)',
                      padding: "var(--workspace-space-6) var(--workspace-space-12)",
                      fontSize: 'var(--workspace-font-meta)',
                      fontFamily: 'inherit',
                      borderRadius: 'var(--workspace-radius-small)',
                      border: "1px solid var(--workspace-border)",
                      backgroundColor: '#fff',
                      color: '#5f6368',
                      cursor: creating || uploading ? 'not-allowed' : 'pointer',
                      opacity: creating || uploading ? 0.5 : 1,
                    }}
                  >
                    <Upload style={{ width: 14, height: 14 }} />
                    {uploading ? 'Uploading…' : 'Upload JSON'}
                  </button>
                  <input
                    ref={uploadInputRef}
                    type="file"
                    aria-label="Import library definition JSON"
                    accept=".json,application/json"
                    style={{ display: 'none' }}
                    onChange={handleUploadDefinition}
                  />
                </>
              )}
            </div>
          </div>
          </FocusTrap>
        </div>, document.body
      )}

      {/* Preview / Edit Modal (prompts / formatters) */}
      {editingItem && createPortal(
        <div
          style={{
            position: 'fixed',
            inset: 0,
            zIndex: 2000,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: 'var(--workspace-space-12)',
            backgroundColor: 'rgba(0,0,0,0.4)',
          }}
          onClick={closeEditModal}
        >
          <FocusTrap focusTrapOptions={{ escapeDeactivates: false, allowOutsideClick: true, tabbableOptions: { displayCheck: 'none' } }}>
          <div
            role="dialog"
            aria-modal="true"
            aria-label={`${editMode === 'edit' ? 'Edit' : 'Preview'} ${editingItem.name}`}
            onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeEditModal() } }}
            onClick={(e) => e.stopPropagation()}
            style={{
              backgroundColor: '#fff',
              borderRadius: 'var(--ui-radius, 12px)',
              padding: 'var(--workspace-space-20)',
              width: '100%',
              maxHeight: 'calc(100dvh - 24px)',
              overflowY: 'auto',
              maxWidth: 600,
              boxShadow: '0 20px 60px rgba(0,0,0,0.2)',
            }}
          >
            {editLoadError && <div role="alert" className="library-feedback">{editLoadError} <button type="button" onClick={() => void openPromptModal(editingItem, editMode)}>Retry item content</button></div>}
            {editMode === 'preview' ? (
              <>
                <h2 style={{ margin: "0 0 var(--workspace-space-4)", fontSize: 'var(--workspace-font-page-title)', fontWeight: 600, color: '#202124', overflowWrap: 'anywhere' }}>
                  {editingItem.name}
                </h2>
                <div style={{ fontSize: 'var(--workspace-font-meta)', color: '#70757a', marginBottom: 'var(--workspace-space-16)' }}>
                  {editingItem.set_type === 'formatter' ? 'Formatter · Shape the structure of an answer' : 'Skill · Reusable instructions that guide the Assistant'}
                </div>
                {editingItem.set_type === 'prompt' && editingItem.when_to_use && (
                  <p style={{ margin: "0 0 var(--workspace-space-16)", fontSize: 'var(--workspace-font-body)', color: '#3c4043', overflowWrap: 'anywhere' }}>
                    <strong>When to use:</strong> {editingItem.when_to_use}
                  </p>
                )}
                <div
                  role="region"
                  aria-label="Library item content"
                  tabIndex={0}
                  style={{
                    marginBottom: 'var(--workspace-space-20)',
                    padding: "var(--workspace-space-12) var(--workspace-space-16)",
                    fontSize: 'var(--workspace-font-body)',
                    lineHeight: 1.5,
                    color: '#3c4043',
                    backgroundColor: '#f8f9fa',
                    border: '1px solid #e8eaed',
                    borderRadius: 'var(--workspace-radius-medium)',
                    whiteSpace: 'pre-wrap',
                    overflowWrap: 'anywhere',
                    maxHeight: '45vh',
                    overflowY: 'auto',
                  }}
                >
                  {editLoading
                    ? 'Loading…'
                    : editContent.trim()
                      ? editContent
                      : `This ${editingItem.set_type === 'formatter' ? 'formatter' : 'Skill'} has no content yet — click Edit to add some.`}
                </div>
                <div style={{ display: 'flex', gap: 'var(--workspace-space-12)', flexWrap: 'wrap' }}>
                  <button
                    onClick={usePromptInAssistant}
                    disabled={editLoading || !!editLoadError || !editContent.trim() || (editingItem.set_type === 'prompt' && !editingItem.item_uuid)}
                    style={{
                      padding: "var(--workspace-space-12) var(--workspace-space-20)",
                      fontSize: 'var(--workspace-font-body)',
                      fontWeight: 700,
                      fontFamily: 'inherit',
                      borderRadius: 'var(--workspace-radius-medium)',
                      border: 'none',
                      backgroundColor: 'var(--highlight-color, #eab308)',
                      color: 'var(--highlight-text-color, #000)',
                      // Looks disabled whenever it is: a load error or a Skill
                      // with no identity can't run either.
                      cursor: editLoading || !!editLoadError || !editContent.trim() || (editingItem.set_type === 'prompt' && !editingItem.item_uuid) ? 'not-allowed' : 'pointer',
                      opacity: editLoading || !!editLoadError || !editContent.trim() || (editingItem.set_type === 'prompt' && !editingItem.item_uuid) ? 0.5 : 1,
                    }}
                  >
                    {editingItem.set_type === 'prompt' ? 'Run Skill' : 'Use in Assistant'}
                  </button>
                  {/* A teammate's Skill can be run and cloned, not changed (#1164). */}
                  {editingItem.can_edit_underlying !== false && <button
                    disabled={editLoading || !!editLoadError}
                    onClick={() => setEditMode('edit')}
                    style={{
                      padding: "var(--workspace-space-12) var(--workspace-space-20)",
                      fontSize: 'var(--workspace-font-body)',
                      fontFamily: 'inherit',
                      borderRadius: 'var(--workspace-radius-medium)',
                      border: "1px solid var(--workspace-border)",
                      backgroundColor: '#fff',
                      color: '#5f6368',
                      cursor: 'pointer',
                    }}
                  >
                    Edit
                  </button>}
                  <button
                    onClick={closeEditModal}
                    style={{
                      padding: "var(--workspace-space-12) var(--workspace-space-20)",
                      fontSize: 'var(--workspace-font-body)',
                      fontFamily: 'inherit',
                      borderRadius: 'var(--workspace-radius-medium)',
                      border: "1px solid var(--workspace-border)",
                      backgroundColor: '#fff',
                      color: '#5f6368',
                      cursor: 'pointer',
                    }}
                  >
                    Close
                  </button>
                </div>
              </>
            ) : (
              <>
            <h2 style={{ margin: "0 0 var(--workspace-space-20)", fontSize: 'var(--workspace-font-page-title)', fontWeight: 600, color: '#202124' }}>
              Edit {editingItem.set_type === 'formatter' ? 'Formatter' : 'Skill'}
            </h2>
            <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
              <label className="library-field-label" htmlFor="library-edit-title">Name</label>
              <input id="library-edit-title"
                type="text"
                value={editTitle}
                onChange={(e) => { setEditTitle(e.target.value); if (editError) setEditError(null) }}
                placeholder="Title"
                autoFocus
                aria-label="Library item title"
                disabled={editLoading || !!editLoadError || editSaving}
                maxLength={MAX_NAME_LENGTH}
                style={{
                  width: '100%',
                  padding: "var(--workspace-space-12) var(--workspace-space-16)",
                  fontSize: 'var(--workspace-font-body)',
                  fontFamily: 'inherit',
                  border: "1px solid var(--workspace-border)",
                  borderRadius: 'var(--workspace-radius-medium)',
                  outline: 'none',
                  boxSizing: 'border-box',
                }}
              />
            </div>
            {editingItem.set_type === 'prompt' && <BrowserSkillHelp />}
            {editingItem.set_type === 'prompt' && (
              <div style={{ marginBottom: 'var(--workspace-space-16)' }}>
              <label className="library-field-label" htmlFor="library-edit-when">When to use (optional)</label>
              <input id="library-edit-when"
                type="text"
                value={editWhen}
                onChange={(e) => setEditWhen(e.target.value)}
                placeholder="For example: reviewing a new award notice against our intake checklist"
                maxLength={WHEN_TO_USE_MAX}
                disabled={editLoading || !!editLoadError || editSaving}
                aria-describedby="library-edit-when-help"
                style={{
                  width: '100%',
                  padding: "var(--workspace-space-12) var(--workspace-space-16)",
                  fontSize: 'var(--workspace-font-body)',
                  fontFamily: 'inherit',
                  border: "1px solid var(--workspace-border)",
                  borderRadius: 'var(--workspace-radius-medium)',
                  outline: 'none',
                  boxSizing: 'border-box',
                }}
              />
              <div id="library-edit-when-help" style={{ marginTop: 'var(--workspace-space-4)', fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                Describe the task this Skill is for. Chat uses this description to find a matching Skill. Required to add the Skill to Core Skills in Assistant settings; optional when choosing it for one conversation.
              </div>
              {scope === 'team' && (
                // Your own edit stays in use as your core Skill; a teammate's
                // core copy pauses until they review it (support ticket).
                <div data-testid="team-core-skill-note" style={{ marginTop: 'var(--workspace-space-8)', fontSize: 'var(--workspace-font-meta)', color: '#526071' }}>
                  Teammates who use this as a core Skill will need to review the new text in Assistant settings before their chat uses it again.
                </div>
              )}
              </div>
            )}
            <div style={{ marginBottom: 'var(--workspace-space-20)' }}>
              <label className="library-field-label" htmlFor="library-edit-content">{editingItem.set_type === 'formatter' ? 'Formatting instructions' : 'Instructions'}</label>
              <textarea id="library-edit-content"
                aria-label="Library item content"
                disabled={editLoading || !!editLoadError || editSaving}
                value={editContent}
                onChange={(e) => setEditContent(e.target.value)}
                placeholder={editingItem.set_type === 'formatter' ? 'Write your formatting instructions here' : 'Write your Skill instructions here'}
                rows={10}
                style={{
                  width: '100%',
                  padding: "var(--workspace-space-12) var(--workspace-space-16)",
                  fontSize: 'var(--workspace-font-body)',
                  fontFamily: 'inherit',
                  border: "1px solid var(--workspace-border)",
                  borderRadius: 'var(--workspace-radius-medium)',
                  outline: 'none',
                  resize: 'vertical',
                  boxSizing: 'border-box',
                }}
              />
            </div>
            {editError && (
              <div role="alert" style={{ marginBottom: 'var(--workspace-space-12)', padding: "var(--workspace-space-12) var(--workspace-space-16)", backgroundColor: '#fef2f2', border: '1px solid #fecaca', borderRadius: 'var(--workspace-radius-medium)', fontSize: 'var(--workspace-font-control)', color: '#b91c1c' }}>
                {editError}
              </div>
            )}
            <div style={{ display: 'flex', gap: 'var(--workspace-space-12)', flexWrap: 'wrap' }}>
              <button
                onClick={handleEditSave}
                disabled={editLoading || !!editLoadError || editSaving || !editTitle.trim()}
                style={{
                  padding: "var(--workspace-space-12) var(--workspace-space-20)",
                  fontSize: 'var(--workspace-font-body)',
                  fontWeight: 700,
                  fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-medium)',
                  border: 'none',
                  backgroundColor: 'var(--highlight-color, #eab308)',
                  color: 'var(--highlight-text-color, #000)',
                  cursor: editSaving || !editTitle.trim() ? 'not-allowed' : 'pointer',
                  opacity: editSaving || !editTitle.trim() ? 0.5 : 1,
                }}
              >
                {editSaving ? 'Saving...' : 'Update'}
              </button>
              <button
                onClick={closeEditModal}
                style={{
                  padding: "var(--workspace-space-12) var(--workspace-space-20)",
                  fontSize: 'var(--workspace-font-body)',
                  fontFamily: 'inherit',
                  borderRadius: 'var(--workspace-radius-medium)',
                  border: "1px solid var(--workspace-border)",
                  backgroundColor: '#fff',
                  color: '#5f6368',
                  cursor: 'pointer',
                }}
              >
                Cancel
              </button>
            </div>
              </>
            )}
          </div>
          </FocusTrap>
        </div>, document.body
      )}

      {shareDialogItem && (
        <ShareWithTeamDialog
          createsIndependentCopy
          itemName={shareDialogItem.name}
          teams={teams.map((t) => ({ id: t.id, name: t.name }))}
          defaultTeamId={teamId}
          onBack={shareDialogItem.onBack && (() => {
            const back = shareDialogItem.onBack
            setShareDialogItem(null)
            back?.()
          })}
          onCancel={() => setShareDialogItem(null)}
          onConfirm={confirmShare}
        />
      )}
    </div>
  )
}

function NewMenuItem({ icon, label, description, onClick }: { icon: React.ReactNode; label: string; description: string; onClick: () => void }) {
  return (
    <button aria-label={label}
      onClick={onClick}
      style={{
        display: 'flex',
        width: '100%',
        alignItems: 'center',
        gap: 'var(--workspace-space-12)',
        borderRadius: 'var(--workspace-radius-medium)',
        padding: "var(--workspace-space-12) var(--workspace-space-12)",
        background: 'none',
        border: 'none',
        cursor: 'pointer',
        fontSize: 'var(--workspace-font-body)',
        color: '#1f2937',
        textAlign: 'left',
        minHeight: 40,
        transition: 'background 0.1s',
      }}
      onMouseEnter={(e) => { e.currentTarget.style.backgroundColor = 'rgba(0,0,0,0.04)' }}
      onMouseLeave={(e) => { e.currentTarget.style.backgroundColor = 'transparent' }}
    >
      <span style={{ width: 18, display: 'flex', justifyContent: 'center', flexShrink: 0, color: '#5f6368' }}>{icon}</span>
      <span><strong>{label}</strong><small>{description}</small></span>
    </button>
  )
}
