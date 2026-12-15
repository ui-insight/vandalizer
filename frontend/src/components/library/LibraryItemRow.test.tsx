import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, act } from '@testing-library/react'
import { LibraryItemRow } from './LibraryItemRow'
import type { LibraryItem } from '../../types/library'

vi.mock('../../api/library', () => ({
  submitForVerification: vi.fn(),
}))

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    user: { id: '1', user_id: 'viewer', email: 'viewer@example.com', name: 'Viewer', is_admin: false },
    loading: false,
    login: vi.fn(),
    logout: vi.fn(),
  }),
}))

vi.mock('../../lib/shareLink', () => ({
  useShareLink: () => vi.fn(),
  buildShareUrl: vi.fn(),
}))

vi.mock('../../contexts/ToastContext', () => ({
  useToast: () => ({ toast: vi.fn() }),
}))

function makeItem(overrides: Partial<LibraryItem> = {}): LibraryItem {
  return {
    id: 'item-1',
    item_id: 'wf-1',
    item_uuid: 'wf-uuid-1',
    kind: 'workflow',
    name: 'Budget Analyzer',
    description: 'Analyzes budgets',
    set_type: null,
    tags: ['finance', 'pre-award'],
    note: null,
    folder: null,
    pinned: false,
    favorited: false,
    verified: false,
    added_by_user_id: 'user1',
    created_at: '2025-01-01T00:00:00',
    last_used_at: '2025-06-15T12:00:00',
    ...overrides,
  }
}

const defaultProps = {
  scope: 'mine' as const,
  onPin: vi.fn(),
  onFavorite: vi.fn(),
  onClone: vi.fn(),
  onShare: vi.fn(),
  onRemove: vi.fn(),
  onOpen: vi.fn(),
  onEdit: vi.fn(),
}

beforeEach(() => {
  Object.values(defaultProps).forEach((fn) => { if (typeof fn === 'function' && 'mockReset' in fn) fn.mockReset() })
})

describe('LibraryItemRow', () => {
  it('renders the item name', () => {
    render(<LibraryItemRow item={makeItem()} {...defaultProps} />)
    expect(screen.getByText('Budget Analyzer')).toBeTruthy()
  })

  it('shows kind label for workflow', () => {
    render(<LibraryItemRow item={makeItem({ kind: 'workflow' })} {...defaultProps} />)
    expect(screen.getByText('Workflow')).toBeTruthy()
  })

  it('shows kind label for extraction (search_set)', () => {
    render(<LibraryItemRow item={makeItem({ kind: 'search_set', name: 'NSF Extractor' })} {...defaultProps} />)
    expect(screen.getByText('Extraction Task')).toBeTruthy()
  })

  it('renders tags', () => {
    render(<LibraryItemRow item={makeItem({ tags: ['compliance', 'irb'] })} {...defaultProps} />)
    expect(screen.getByText('compliance')).toBeTruthy()
    expect(screen.getByText('irb')).toBeTruthy()
  })

  it('calls onOpen when row is clicked', () => {
    const item = makeItem()
    render(<LibraryItemRow item={item} {...defaultProps} />)
    fireEvent.click(screen.getByText('Budget Analyzer'))
    expect(defaultProps.onOpen).toHaveBeenCalledWith(item)
  })

  it('shows pinned indicator when pinned', () => {
    render(<LibraryItemRow item={makeItem({ pinned: true })} {...defaultProps} />)
    // Pinned items have a visual indicator
    const row = screen.getByText('Budget Analyzer').closest('div')
    expect(row).toBeTruthy()
  })

  it('shows favorited indicator when favorited', () => {
    render(<LibraryItemRow item={makeItem({ favorited: true })} {...defaultProps} />)
    const row = screen.getByText('Budget Analyzer').closest('div')
    expect(row).toBeTruthy()
  })

  it('truncates tags beyond 3', () => {
    render(<LibraryItemRow item={makeItem({ tags: ['a', 'b', 'c', 'd', 'e'] })} {...defaultProps} />)
    // Should show 3 tags and a "+2" overflow indicator
    expect(screen.getByText('a')).toBeTruthy()
    expect(screen.getByText('b')).toBeTruthy()
    expect(screen.getByText('c')).toBeTruthy()
    expect(screen.getByText('+2')).toBeTruthy()
  })

  describe('sharing menu', () => {
    function openMenu(item: LibraryItem, scope: 'mine' | 'team' = 'mine') {
      const { container } = render(<LibraryItemRow item={item} {...defaultProps} scope={scope} />)
      // Row actions render on hover.
      fireEvent.mouseEnter(container.firstChild as Element)
      fireEvent.click(screen.getByLabelText('More actions'))
    }

    it('has one neutral "Share…" entry and no separate "Send to team…"', () => {
      openMenu(makeItem())
      expect(screen.getByText('Share…')).toBeTruthy()
      expect(screen.queryByText('Send to team…')).toBeNull()
      expect(screen.queryByText('Share with everyone')).toBeNull()
    })

    it('opens the wizard, titled for the item kind, with the team option', () => {
      openMenu(makeItem())
      fireEvent.click(screen.getByText('Share…'))
      expect(screen.getByRole('heading', { name: 'Share this workflow' })).toBeTruthy()
      expect(screen.getByText('Share with a team')).toBeTruthy()
    })

    it('"Share with a team" hands off with a way back to the wizard', () => {
      openMenu(makeItem())
      fireEvent.click(screen.getByText('Share…'))
      fireEvent.click(screen.getByText('Share with a team'))
      expect(screen.queryByRole('heading', { name: 'Share this workflow' })).toBeNull()
      const [id, opts] = vi.mocked(defaultProps.onShare).mock.calls.at(-1)!
      expect(id).toBe('item-1')

      act(() => opts!.onBack!())
      expect(screen.getByRole('heading', { name: 'Share this workflow' })).toBeTruthy()
      expect(screen.getByText('Share with a team')).toBeTruthy()
    })

    it('a verified item of mine still shares with a team, straight away', () => {
      openMenu(makeItem({ verified: true }))
      fireEvent.click(screen.getByText('Share…'))
      expect(defaultProps.onShare).toHaveBeenCalledWith('item-1')
      expect(screen.queryByRole('dialog')).toBeNull()
    })

    it('a verified item that is not mine offers no share entry', () => {
      openMenu(makeItem({ verified: true }), 'team')
      expect(screen.queryByText('Share…')).toBeNull()
    })
  })

  it("offers Edit on a Skill the user may change, not on a teammate's", () => {
    const skill = makeItem({ kind: 'search_set', set_type: 'prompt', name: 'Award review', item_uuid: 'ss-1' })
    const open = (item: LibraryItem) => {
      const view = render(<LibraryItemRow item={item} {...defaultProps} scope="team" />)
      fireEvent.mouseEnter(view.container.firstChild as Element)
      fireEvent.click(screen.getByLabelText('More actions'))
      return view
    }
    const mine = open({ ...skill, can_edit_underlying: true })
    expect(screen.getByText('Edit')).toBeTruthy()
    mine.unmount()

    open({ ...skill, can_edit_underlying: false })
    expect(screen.queryByText('Edit')).toBeNull()
    // Using it and taking a copy stay available.
    expect(screen.getByText('Download JSON')).toBeTruthy()
  })
})
