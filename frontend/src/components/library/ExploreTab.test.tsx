import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { ExploreTab } from './ExploreTab'
import type { VerifiedCatalogItem } from '../../types/library'

const navigateMock = vi.hoisted(() => vi.fn())
const invalidateQueriesMock = vi.hoisted(() => vi.fn())

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigateMock,
}))

vi.mock('@tanstack/react-query', () => ({
  useQueryClient: () => ({ invalidateQueries: invalidateQueriesMock }),
}))

vi.mock('focus-trap-react', () => ({
  FocusTrap: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}))

vi.mock('../../api/library', () => ({
  listVerifiedItems: vi.fn(),
  browseCollections: vi.fn().mockResolvedValue({ collections: [] }),
  listFeaturedCollections: vi.fn().mockResolvedValue({ collections: [] }),
  listLibraries: vi.fn().mockResolvedValue([]),
}))

vi.mock('../../api/knowledge', () => ({
  adoptKnowledgeBase: vi.fn(),
}))

vi.mock('../../api/teams', () => ({
  listTeams: vi.fn().mockResolvedValue([]),
}))

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    user: { id: '1', user_id: 'viewer', email: 'viewer@example.com', name: 'Viewer', is_admin: false },
    loading: false,
    login: vi.fn(),
    logout: vi.fn(),
  }),
}))

vi.mock('../../contexts/WorkspaceContext', () => ({
  useWorkspace: () => ({
    activeProjectUuid: null,
    activeProjectTitle: null,
    activeProjectRole: null,
  }),
}))

vi.mock('../../contexts/ToastContext', () => ({
  useToast: () => ({ toast: vi.fn() }),
}))

vi.mock('../../lib/shareLink', () => ({
  useShareLink: () => vi.fn(),
  buildShareUrl: vi.fn(),
}))

import { listVerifiedItems } from '../../api/library'
import { adoptKnowledgeBase } from '../../api/knowledge'

function makeItem(overrides: Partial<VerifiedCatalogItem> = {}): VerifiedCatalogItem {
  return {
    id: 'cat-1',
    item_id: 'wf-1',
    kind: 'workflow',
    name: 'Budget Analyzer',
    tags: [],
    verified: true,
    created_at: '2026-01-01T00:00:00',
    display_name: null,
    description: null,
    markdown: null,
    organization_ids: [],
    quality_score: 85,
    quality_tier: 'good',
    quality_grade: 'B',
    last_validated_at: null,
    validation_run_count: 0,
    source_uuid: 'wf-uuid-1',
    ...overrides,
  }
}

async function openItemFromCatalog(item: VerifiedCatalogItem) {
  vi.mocked(listVerifiedItems).mockResolvedValue({ items: [item], total: 1 })
  render(<ExploreTab />)
  // Card click opens the detail modal; "Open" inside it triggers navigation.
  fireEvent.click(await screen.findByText(item.name))
  fireEvent.click(await screen.findByRole('button', { name: 'Open' }))
}

describe('ExploreTab open navigation', () => {
  beforeEach(() => {
    navigateMock.mockClear()
  })

  it('keeps tab=library when opening a verified workflow, so closing returns to Explore', async () => {
    await openItemFromCatalog(makeItem())
    expect(navigateMock).toHaveBeenCalledWith(
      expect.objectContaining({
        to: '/',
        search: expect.objectContaining({ tab: 'library', workflow: 'wf-uuid-1' }),
      }),
    )
  })

  it('disables Open in Chat for a knowledge base with zero indexed chunks', async () => {
    vi.mocked(listVerifiedItems).mockResolvedValue({
      items: [makeItem({
        id: 'cat-kb-0',
        item_id: 'kb-1',
        kind: 'knowledge_base',
        name: 'Empty Regs KB',
        source_uuid: 'kb-uuid-1',
        total_chunks: 0,
      })],
      total: 1,
    })
    render(<ExploreTab />)
    fireEvent.click(await screen.findByText('Empty Regs KB'))

    expect(await screen.findByRole('button', { name: 'Open in Chat' })).toBeDisabled()
    // Disabled buttons can't be hovered by keyboard/touch users, so the reason
    // is also stated visibly.
    expect(screen.getByText(/no indexed content yet/)).toBeInTheDocument()
    expect(navigateMock).not.toHaveBeenCalled()
  })

  it('keeps Open in Chat enabled for a knowledge base with indexed chunks', async () => {
    vi.mocked(listVerifiedItems).mockResolvedValue({
      items: [makeItem({
        id: 'cat-kb-1',
        item_id: 'kb-2',
        kind: 'knowledge_base',
        name: 'Export Control KB',
        source_uuid: 'kb-uuid-2',
        total_chunks: 120,
      })],
      total: 1,
    })
    render(<ExploreTab />)
    fireEvent.click(await screen.findByText('Export Control KB'))

    expect(await screen.findByRole('button', { name: 'Open in Chat' })).not.toBeDisabled()
    expect(screen.queryByText(/no indexed content yet/)).not.toBeInTheDocument()
  })

  it('keeps tab=library when opening a verified extraction', async () => {
    await openItemFromCatalog(makeItem({
      id: 'cat-2',
      item_id: 'ss-1',
      kind: 'search_set',
      name: 'Award Terms Extractor',
      source_uuid: 'ss-uuid-1',
    }))
    expect(navigateMock).toHaveBeenCalledWith(
      expect.objectContaining({
        to: '/',
        search: expect.objectContaining({ tab: 'library', extraction: 'ss-uuid-1' }),
      }),
    )
  })
})

describe('ExploreTab KB adopt', () => {
  beforeEach(() => {
    invalidateQueriesMock.mockClear()
    vi.mocked(adoptKnowledgeBase).mockClear()
  })

  it('invalidates the cached KB lists after adopting, so My KBs updates without a reload', async () => {
    vi.mocked(adoptKnowledgeBase).mockResolvedValue({} as never)
    vi.mocked(listVerifiedItems).mockResolvedValue({
      items: [makeItem({
        id: 'cat-kb-2',
        item_id: 'kb-3',
        kind: 'knowledge_base',
        name: 'Uniform Guidance KB',
        source_uuid: 'kb-uuid-3',
        total_chunks: 50,
      })],
      total: 1,
    })
    render(<ExploreTab />)
    fireEvent.click(await screen.findByText('Uniform Guidance KB'))
    fireEvent.click(await screen.findByRole('button', { name: /Add to My Knowledge Bases/ }))

    await vi.waitFor(() => {
      expect(adoptKnowledgeBase).toHaveBeenCalledWith('kb-uuid-3', undefined, undefined)
      expect(invalidateQueriesMock).toHaveBeenCalledWith({ queryKey: ['knowledgeBases'] })
    })
  })

  it('does not invalidate the KB list caches when adopting fails', async () => {
    vi.mocked(adoptKnowledgeBase).mockRejectedValue(new Error('nope'))
    vi.mocked(listVerifiedItems).mockResolvedValue({
      items: [makeItem({
        id: 'cat-kb-3',
        item_id: 'kb-4',
        kind: 'knowledge_base',
        name: 'Failing KB',
        source_uuid: 'kb-uuid-4',
        total_chunks: 50,
      })],
      total: 1,
    })
    render(<ExploreTab />)
    fireEvent.click(await screen.findByText('Failing KB'))
    fireEvent.click(await screen.findByRole('button', { name: /Add to My Knowledge Bases/ }))

    await vi.waitFor(() => {
      expect(adoptKnowledgeBase).toHaveBeenCalled()
    })
    expect(invalidateQueriesMock).not.toHaveBeenCalled()
  })
})

describe('ExploreTab quality tiers', () => {
  it('spotlights measured strong items and leaves author assertions unevaluated', async () => {
    // #908/#909: the spotlight is keyed on the tier the measurement pipeline
    // emits, a validated item leads it, and a seeded tier is shown as a claim.
    const measured = makeItem({ id: 'c-1', item_id: 'wf-1', name: 'Measured WF', source_uuid: 'wf-1', quality_tier: 'excellent', quality_score: 94 })
    const asserted = makeItem({ id: 'c-2', item_id: 'wf-2', name: 'Seeded WF', source_uuid: 'wf-2', quality_tier: 'excellent', quality_score: null, quality_asserted: true })
    const good = makeItem({ id: 'c-3', item_id: 'wf-3', name: 'Good WF', source_uuid: 'wf-3', quality_tier: 'good', quality_score: 80 })
    vi.mocked(listVerifiedItems).mockResolvedValue({ items: [asserted, good, measured], total: 3 })
    render(<ExploreTab />)

    const heading = await screen.findByRole('heading', { name: 'Strong on tested examples' })
    expect(heading.parentElement?.textContent).toContain('2 items with strong measured results')
    const spotlight = heading.parentElement!.parentElement!
    const names = Array.from(spotlight.querySelectorAll('button')).map(b => b.textContent || '')
    expect(names.some(n => n.includes('Measured WF'))).toBe(true)
    expect(names.some(n => n.includes('Seeded WF'))).toBe(false)
    expect(names.some(n => n.includes('Good WF'))).toBe(true)

    expect(screen.getByText('Author rating · no measured evaluation')).toBeTruthy()
    expect(screen.getAllByLabelText('Strong on tested examples. View evaluation')).toHaveLength(2)
  })
})

describe('ExploreTab adoption and stability signals', () => {
  it('shows case count, consistency and adopters for a measured item, and only adopters for an asserted one', async () => {
    // #913: the numbers that qualify a score. An absent chip means "not
    // measured" — an asserted tier never gets a case count or consistency.
    const measured = makeItem({ id: 'c-1', item_id: 'wf-1', name: 'Measured WF', source_uuid: 'wf-1', quality_tier: 'excellent', quality_score: 87, test_case_count: 12, consistency: 0.91, adoption_count: 4 })
    const asserted = makeItem({ id: 'c-2', item_id: 'wf-2', name: 'Seeded WF', source_uuid: 'wf-2', quality_tier: 'excellent', quality_score: null, quality_asserted: true, starter: true, test_case_count: 3, consistency: 0.5, adoption_count: 1 })
    vi.mocked(listVerifiedItems).mockResolvedValue({ items: [measured, asserted], total: 2 })
    render(<ExploreTab />)

    await screen.findByText('Measured WF')
    // Each chip appears once per card; the modal is closed.
    expect(screen.getAllByText('on 12 cases')).toHaveLength(1)
    expect(screen.getAllByText('Consistency measured · view evaluation')).toHaveLength(1)
    expect(screen.getAllByText('4 people use it')).toHaveLength(1)
    expect(screen.getAllByText('1 person uses it')).toHaveLength(1)
    expect(screen.getAllByText('Starter example')).toHaveLength(1)
    expect(screen.queryByText('on 3 cases')).toBeNull()
    expect(screen.queryByText('same answer 50% of the time')).toBeNull()
  })
})


it('names a prompt correctly and shows its inputs before validation evidence in details', async () => {
  const item = makeItem({ kind: 'search_set', set_type: 'prompt', description: 'Rewrite supplied instructions.', usage: { input: 'Provide the context requested by the prompt.', output: 'A generated response.', output_names: [], notes: [] } })
  vi.mocked(listVerifiedItems).mockResolvedValue({ items: [item], total: 1 })
  render(<ExploreTab />)
  const title = await screen.findByRole('button', { name: item.name })
  const card = title.closest('article')!
  expect(within(card).getByText('Skill', { exact: true })).toBeInTheDocument()
  expect(within(card).getByText(item.usage!.input)).toBeInTheDocument()
  fireEvent.click(title)
  const dialog = screen.getByRole('dialog', { name: item.name })
  expect(within(dialog).getByText('Shared Skill')).toBeInTheDocument()
  const usage = within(dialog).getByRole('region', { name: 'Inputs and output' })
  const evidence = within(dialog).getByRole('region', { name: 'Validation evidence' })
  expect(usage.compareDocumentPosition(evidence) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
})

it('identifies a formatter as a formatter on its card and in its details', async () => {
  vi.mocked(listVerifiedItems).mockResolvedValue({ items: [makeItem({ kind: 'search_set', set_type: 'formatter', name: 'Award summary format' })], total: 1 })
  render(<ExploreTab />)
  const title = await screen.findByRole('button', { name: 'Award summary format' })
  expect(within(title.closest('article')!).getByText('Formatter')).toBeInTheDocument()
  fireEvent.click(title)
  expect(within(await screen.findByRole('dialog')).getByText('Shared Formatter')).toBeInTheDocument()
})

it('lists Skills under their own filter, apart from extractions', async () => {
  vi.mocked(listVerifiedItems).mockResolvedValue({ items: [makeItem()], total: 1 })
  render(<ExploreTab />)
  fireEvent.click(await screen.findByRole('button', { name: 'Skills' }))
  await waitFor(() => expect(listVerifiedItems).toHaveBeenLastCalledWith(expect.objectContaining({ kind: 'skill' })))
})

it('opens a Sample Library Skill directly in chat via Try in chat and explains Skill evaluation instead of empty numeric fields', async () => {
  navigateMock.mockClear()
  const item = makeItem({
    id: 'cat-skill-1',
    item_id: 'ss-skill-1',
    kind: 'search_set',
    set_type: 'prompt',
    name: 'Agreement Pre-Review',
    source_uuid: 'skill-uuid-1',
    quality_score: null,
    last_validated_at: null,
    test_case_count: undefined,
    validation_run_count: 0,
  })
  vi.mocked(listVerifiedItems).mockResolvedValue({ items: [item], total: 1 })
  render(<ExploreTab />)
  fireEvent.click(await screen.findByRole('button', { name: 'Agreement Pre-Review' }))
  const dialog = await screen.findByRole('dialog', { name: 'Agreement Pre-Review' })
  const evidence = within(dialog).getByRole('region', { name: 'Validation evidence' })
  expect(within(evidence).getByText('How this Skill is evaluated')).toBeInTheDocument()
  expect(within(evidence).queryByText('Recorded score')).not.toBeInTheDocument()
  expect(within(dialog).queryByRole('button', { name: 'Open' })).not.toBeInTheDocument()
  fireEvent.click(within(dialog).getByRole('button', { name: 'Try in chat' }))
  expect(navigateMock).toHaveBeenCalledWith(expect.objectContaining({
    to: '/',
    search: expect.objectContaining({ mode: 'chat', skill: 'skill-uuid-1', extraction: undefined }),
  }))
})
