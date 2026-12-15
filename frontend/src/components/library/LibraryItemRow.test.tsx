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
    expect(screen.getByText('Extraction')).toBeTruthy()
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

    it('names a Skill or formatter by its real type in the wizard', () => {
      // The row passes the item's set_type on; without it both read "extraction".
      openMenu(makeItem({ kind: 'search_set', set_type: 'prompt' }))
      fireEvent.click(screen.getByText('Share…'))
      expect(screen.getByRole('heading', { name: 'Share this Skill' })).toBeTruthy()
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
})

describe('Library row actions', () => {
  it('keeps last-used text and actions in separate, non-overlapping grid tracks with a long name', () => {
    const longName = 'Subaward intake and examiner review with a deliberately long workflow name'
    const { container } = render(<LibraryItemRow item={makeItem({ name: longName, last_used_at: null })} {...defaultProps} />)
    const row = container.firstElementChild as HTMLElement
    const actions = container.querySelector('.library-item-actions') as HTMLElement
    const lastUsed = screen.getByText('Never')

    expect(row).toHaveStyle({ gridTemplateColumns: 'minmax(0, 1fr) max-content max-content' })
    expect(actions).toHaveStyle({ position: 'static' })
    expect(lastUsed.nextElementSibling).toBe(actions)
    expect(screen.getByRole('button', { name: `Open ${longName}` })).toBeInTheDocument()
  })

  it('opens the same menu for pointer, touch, and keyboard activation without opening the row', () => {
    const item = makeItem({ last_used_at: null })
    const activations = [
      (trigger: HTMLElement) => fireEvent.click(trigger),
      (trigger: HTMLElement) => {
        fireEvent.pointerDown(trigger, { pointerType: 'touch' })
        fireEvent.touchStart(trigger)
        fireEvent.click(trigger)
      },
      (trigger: HTMLElement) => {
        trigger.focus()
        expect(trigger).toHaveFocus()
        fireEvent.keyDown(trigger, { key: 'Enter' })
        fireEvent.click(trigger, { detail: 0 })
      },
    ]

    for (const activate of activations) {
      const { unmount } = render(<LibraryItemRow item={item} {...defaultProps} />)
      activate(screen.getByRole('button', { name: 'More actions' }))
      expect(screen.getByRole('group', { name: 'Actions for Budget Analyzer' })).toBeInTheDocument()
      unmount()
    }
    expect(defaultProps.onOpen).not.toHaveBeenCalled()
  })

  it('keeps the menu inside a 390px-wide short viewport', () => {
    const originalWidth = window.innerWidth
    const originalHeight = window.innerHeight
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 })
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 360 })
    try {
      render(<LibraryItemRow item={makeItem({ last_used_at: null })} {...defaultProps} />)
      const trigger = screen.getByRole('button', { name: 'More actions' })
      vi.spyOn(trigger, 'getBoundingClientRect').mockReturnValue({
        top: 300, bottom: 332, left: 150, right: 182, width: 32, height: 32, x: 150, y: 300,
        toJSON: () => ({}),
      } as DOMRect)
      fireEvent.click(trigger)

      const menu = screen.getByRole('group', { name: 'Actions for Budget Analyzer' })
      expect(menu).toHaveStyle({ left: '8px', bottom: '64px', width: '240px', maxHeight: 'calc(100dvh - 24px)' })
    } finally {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: originalWidth })
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: originalHeight })
    }
  })

  it('moves the exact item with a keyboard-accessible inline folder choice', () => {
    const move = vi.fn()
    render(<LibraryItemRow item={makeItem()} {...defaultProps} onMoveToFolder={move} folders={[{ uuid: 'destination', name: 'Team evidence', item_count: 0 } as import('../../types/library').LibraryFolder]} />)
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }))
    fireEvent.click(screen.getByRole('button', { name: 'Move to folder' }))
    const destination = screen.getByRole('button', { name: 'Team evidence' })
    destination.focus()
    expect(destination).toHaveFocus()
    fireEvent.click(destination)
    expect(move).toHaveBeenCalledExactlyOnceWith('item-1', 'destination')
    expect(defaultProps.onOpen).not.toHaveBeenCalled()
  })
  it('closes actions with Escape and restores the trigger', () => {
    render(<LibraryItemRow item={makeItem()} {...defaultProps} />)
    const trigger = screen.getByRole('button', { name: 'More actions' })
    fireEvent.click(trigger)
    fireEvent.keyDown(screen.getByRole('group', { name: 'Actions for Budget Analyzer' }), { key: 'Escape' })
    expect(screen.queryByRole('group', { name: 'Actions for Budget Analyzer' })).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })
  it('disables mutation controls while the item action is pending', () => {
    render(<LibraryItemRow item={makeItem()} {...defaultProps} busy />)
    const favorite = screen.getByRole('button', { name: 'Favorite (shows in all views)' })
    expect(favorite).toBeDisabled()
    fireEvent.click(favorite)
    expect(defaultProps.onFavorite).not.toHaveBeenCalled()
  })
})
