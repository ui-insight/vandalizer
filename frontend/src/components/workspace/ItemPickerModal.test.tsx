import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { RetainedPanel } from '../shared/PanelVisibility'
import { ItemPickerModal } from './ItemPickerModal'
import type { LibraryItem } from '../../types/library'
import React from 'react'

vi.mock('focus-trap-react', () => ({
  FocusTrap: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}))

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    user: { id: '1', user_id: 'viewer', email: 'viewer@example.com', name: 'Viewer', is_admin: false, current_team: null },
    loading: false,
    login: vi.fn(),
    logout: vi.fn(),
  }),
}))

const makeItem = (overrides: Partial<LibraryItem>): LibraryItem => ({
  id: 'li-1',
  item_id: 'wf-1',
  item_uuid: null,
  kind: 'workflow',
  name: 'Workflow',
  description: null,
  set_type: null,
  tags: [],
  note: null,
  folder: null,
  pinned: false,
  favorited: false,
  verified: false,
  added_by_user_id: 'viewer',
  created_at: null,
  last_used_at: null,
  ...overrides,
})

const listItems = vi.fn()

vi.mock('../../api/library', () => ({
  listLibraries: () => Promise.resolve([
    { id: 'lib-1', scope: 'personal', title: 'My Library', description: null, owner_user_id: 'viewer', team_id: null, item_count: 3, created_at: null, updated_at: null },
  ]),
  listItems: (...args: unknown[]) => listItems(...args),
  listVerifiedItems: vi.fn().mockResolvedValue({ items: [] }),
}))

describe('ItemPickerModal pin/favorite ordering', () => {
  beforeEach(() => {
    listItems.mockReset()
  })

  it('sorts pinned first, then favorited, then the rest, with icons', async () => {
    listItems.mockResolvedValue([
      makeItem({ id: 'li-plain', item_id: 'wf-plain', name: 'Plain Workflow' }),
      makeItem({ id: 'li-fav', item_id: 'wf-fav', name: 'Favorited Workflow', favorited: true }),
      makeItem({ id: 'li-pin', item_id: 'wf-pin', name: 'Pinned Workflow', pinned: true }),
    ])

    render(<ItemPickerModal kind="workflow" onSelect={vi.fn()} onClose={vi.fn()} />)

    await waitFor(() => expect(screen.getByText('Pinned Workflow')).toBeTruthy())

    const dialog = screen.getByRole('dialog')
    const names = Array.from(dialog.querySelectorAll('button'))
      .map(b => b.textContent ?? '')
      .filter(t => t.includes('Workflow') && !t.includes('Search'))
    expect(names[0]).toContain('Pinned Workflow')
    expect(names[1]).toContain('Favorited Workflow')
    expect(names[2]).toContain('Plain Workflow')

    expect(screen.getByLabelText('Pinned')).toBeTruthy()
    expect(screen.getByLabelText('Favorited')).toBeTruthy()
  })

  it('keeps original order among unpinned, unfavorited items', async () => {
    listItems.mockResolvedValue([
      makeItem({ id: 'li-a', item_id: 'wf-a', name: 'Alpha Workflow' }),
      makeItem({ id: 'li-b', item_id: 'wf-b', name: 'Beta Workflow' }),
      makeItem({ id: 'li-p', item_id: 'wf-p', name: 'Pinned Workflow', pinned: true }),
    ])

    render(<ItemPickerModal kind="workflow" onSelect={vi.fn()} onClose={vi.fn()} />)

    await waitFor(() => expect(screen.getByText('Pinned Workflow')).toBeTruthy())

    const dialog = screen.getByRole('dialog')
    const names = Array.from(dialog.querySelectorAll('button'))
      .map(b => b.textContent ?? '')
      .filter(t => t.includes('Workflow') && !t.includes('Search'))
    expect(names).toEqual([
      expect.stringContaining('Pinned Workflow'),
      expect.stringContaining('Alpha Workflow'),
      expect.stringContaining('Beta Workflow'),
    ])
  })
})


describe('ItemPickerModal recovery', () => {
  it('keeps a failed request distinct from empty results and retries without closing or selecting', async () => {
    listItems.mockReset().mockRejectedValueOnce(new Error('Offline')).mockResolvedValueOnce([
      makeItem({ name: 'Recovered workflow', item_id: 'recovered' }),
    ])
    const onSelect = vi.fn()
    render(<ItemPickerModal kind="workflow" currentId="recovered" onSelect={onSelect} onClose={vi.fn()} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load items')
    expect(screen.queryByText(/No workflows saved/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry loading' }))
    const item = await screen.findByRole('button', { name: /Recovered workflow/ })
    expect(item).toHaveAttribute('aria-pressed', 'true')
    expect(onSelect).not.toHaveBeenCalled()
    fireEvent.click(item)
    expect(onSelect).toHaveBeenCalledWith('recovered', 'Recovered workflow')
  })
})


it('consumes picker Escape before a parent window handler can dismiss its draft', async () => {
  listItems.mockReset().mockResolvedValue([])
  const onClose = vi.fn()
  const parentEscape = vi.fn()
  window.addEventListener('keydown', parentEscape)
  try {
    render(<ItemPickerModal kind="workflow" onSelect={vi.fn()} onClose={onClose} />)
    await screen.findByText('No workflows saved in your library yet.')
    const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    fireEvent(screen.getByLabelText('Search workflows'), event)
    expect(onClose).toHaveBeenCalledOnce()
    expect(event.defaultPrevented).toBe(true)
    expect(parentEscape).not.toHaveBeenCalled()
  } finally {
    window.removeEventListener('keydown', parentEscape)
  }
})


describe('picker overlay placement', () => {
  it('renders viewport dialogs outside workspace stacking contexts and removes them on unmount', async () => {
    listItems.mockResolvedValue([])
    const { container, unmount } = render(<div style={{ position: 'relative', zIndex: 1 }}><ItemPickerModal kind="workflow" onSelect={vi.fn()} onClose={vi.fn()} /></div>)
    const dialog = await screen.findByRole('dialog', { name: 'Select Workflow' })
    expect(container.contains(dialog)).toBe(false)
    expect(document.body.contains(dialog)).toBe(true)
    unmount()
    expect(document.body.contains(dialog)).toBe(false)
  })
})


it('hides a portaled picker when its retained workspace panel becomes inactive', async () => {
  listItems.mockResolvedValue([])
  const picker = <ItemPickerModal kind="workflow" onSelect={vi.fn()} onClose={vi.fn()} />
  const { rerender } = render(<RetainedPanel active>{picker}</RetainedPanel>)
  await screen.findByRole('dialog', { name: 'Select Workflow' })
  rerender(<RetainedPanel active={false}>{picker}</RetainedPanel>)
  expect(screen.queryByRole('dialog', { name: 'Select Workflow' })).not.toBeInTheDocument()
  rerender(<RetainedPanel active>{picker}</RetainedPanel>)
  expect(screen.getByRole('dialog', { name: 'Select Workflow' })).toBeInTheDocument()
})

describe('ItemPickerModal catalog tab', () => {
  const catalogRow = (name: string, set_type: string | null) => ({ id: name, item_id: name, source_uuid: name, name, set_type })

  it.each([
    ['prompt', 'skill', ['Award summary skill']],
    ['extraction', 'extraction', ['Award fields', 'Legacy fields']],
  ] as const)('a %s picker asks the catalog for %s and shows what it returns', async (kind, catalogKind, shown) => {
    listItems.mockReset().mockResolvedValue([])
    const { listVerifiedItems } = await import('../../api/library')
    // The catalog narrows search sets server-side, before its limit, so a
    // page of 50 is 50 of the picker's own type.
    const byKind: Record<string, ReturnType<typeof catalogRow>[]> = {
      skill: [catalogRow('Award summary skill', 'prompt')],
      extraction: [catalogRow('Award fields', 'extraction'), catalogRow('Legacy fields', null)],
    }
    vi.mocked(listVerifiedItems).mockReset().mockImplementation(async params => {
      const items = byKind[params?.kind ?? ''] ?? []
      return { items, total: items.length } as never
    })
    render(<ItemPickerModal kind={kind} onSelect={vi.fn()} onClose={vi.fn()} />)
    fireEvent.click(await screen.findByRole('button', { name: /Sample library/ }))
    await waitFor(() => expect(listVerifiedItems).toHaveBeenLastCalledWith(expect.objectContaining({ kind: catalogKind, limit: 50 })))
    for (const name of shown) expect(await screen.findByText(name)).toBeInTheDocument()
  })

  it('offers no catalog tab to a formatter picker', async () => {
    listItems.mockReset().mockResolvedValue([])
    render(<ItemPickerModal kind="formatter" onSelect={vi.fn()} onClose={vi.fn()} />)
    await screen.findByRole('dialog')
    expect(screen.queryByRole('button', { name: /Sample library/ })).not.toBeInTheDocument()
  })
})
