import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { AttachKBModal } from './AttachKBModal'
import { RetainedPanel } from '../shared/PanelVisibility'
import { listKnowledgeBasesV2 } from '../../api/knowledge'

vi.mock('focus-trap-react', () => ({
  FocusTrap: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}))
vi.mock('../../api/knowledge', () => ({ listKnowledgeBasesV2: vi.fn() }))

const mockList = vi.mocked(listKnowledgeBasesV2)

function kb(uuid: string, title: string, status = 'ready') {
  return { uuid, title, status, description: null, total_sources: 1, total_chunks: 4 }
}

beforeEach(() => {
  mockList.mockReset()
  mockList.mockResolvedValue({
    items: [
      kb('kb-1', 'Export Control'),
      kb('kb-2', 'Uniform Guidance'),
      kb('kb-3', 'Broken bookmark', 'unavailable'),
    ],
    total: 3,
  } as never)
})

describe('AttachKBModal', () => {
  it('attaches several knowledge bases at once', async () => {
    const onAttach = vi.fn()
    const onClose = vi.fn()
    render(
      <AttachKBModal attachedUuids={[]} maxAttached={3} onAttach={onAttach} onClose={onClose} />,
    )

    fireEvent.click(await screen.findByRole('button', { name: /Export Control/ }))
    fireEvent.click(screen.getByRole('button', { name: /Uniform Guidance/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Attach 2' }))

    expect(onAttach).toHaveBeenCalledWith([
      { uuid: 'kb-1', title: 'Export Control' },
      { uuid: 'kb-2', title: 'Uniform Guidance' },
    ])
    expect(onClose).toHaveBeenCalled()
  })

  it('hides a broken bookmark, which has no KB behind it to search', async () => {
    render(
      <AttachKBModal attachedUuids={[]} maxAttached={3} onAttach={vi.fn()} onClose={vi.fn()} />,
    )

    await screen.findByRole('button', { name: /Export Control/ })
    expect(screen.queryByText('Broken bookmark')).not.toBeInTheDocument()
  })

  it('will not exceed the attachment limit', async () => {
    render(
      <AttachKBModal
        attachedUuids={['kb-9', 'kb-8']}
        maxAttached={3}
        onAttach={vi.fn()}
        onClose={vi.fn()}
      />,
    )

    // One slot left: taking it disables the other option.
    fireEvent.click(await screen.findByRole('button', { name: /Export Control/ }))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /Uniform Guidance/ })).toBeDisabled(),
    )
    expect(screen.getByText(/reached the limit/i)).toBeInTheDocument()
  })

  it('marks a knowledge base already attached to the chat', async () => {
    render(
      <AttachKBModal
        attachedUuids={['kb-1']}
        maxAttached={3}
        onAttach={vi.fn()}
        onClose={vi.fn()}
      />,
    )

    const row = await screen.findByRole('button', { name: /Export Control/ })
    expect(row).toBeDisabled()
    expect(row.textContent).toMatch(/attached/)
  })
})

it('keeps the search and prior selection when a scope load fails and retries', async () => {
  const onAttach = vi.fn()
  render(<AttachKBModal attachedUuids={[]} maxAttached={3} onAttach={onAttach} onClose={vi.fn()} />)
  fireEvent.click(await screen.findByRole('button', { name: /Export Control/ }))
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Guidance' } })
  mockList.mockRejectedValueOnce(new Error('Offline'))
  fireEvent.click(screen.getByRole('button', { name: 'Team' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Retry knowledge bases' }))
  await screen.findByRole('button', { name: /Uniform Guidance/ })
  expect(screen.getByRole('textbox')).toHaveValue('Guidance')
  fireEvent.click(screen.getByRole('button', { name: 'Attach' }))
  expect(onAttach).toHaveBeenCalledWith([{ uuid: 'kb-1', title: 'Export Control' }])
  expect(mockList).toHaveBeenLastCalledWith({ scope: 'team', limit: 100 })
})

it('shows accurate source counts, error/partial/held/building warnings, Escape & drag isolation, safe backdrop click, and RetainedPanel hiding', async () => {
  mockList.mockResolvedValueOnce({
    items: [
      { uuid: 'kb-a', title: 'Single Ready', status: 'ready', description: '', total_sources: 1, sources_ready: 1, sources_failed: 0, total_chunks: 4 },
      { uuid: 'kb-b', title: 'Multi Ready', status: 'ready', description: '', total_sources: 5, sources_ready: 5, sources_failed: 0, total_chunks: 20 },
      { uuid: 'kb-c', title: 'Building KB', status: 'building', description: '', total_sources: 2, sources_ready: 0, sources_failed: 0, total_chunks: 0 },
      { uuid: 'kb-c2', title: 'Building With Fail', status: 'building', description: '', total_sources: 3, sources_ready: 1, sources_failed: 1, total_chunks: 4 },
      { uuid: 'kb-d', title: 'Empty KB', status: 'empty', description: '', total_sources: 0, sources_ready: 0, sources_failed: 0, total_chunks: 0 },
      { uuid: 'kb-e', title: 'Broken KB', status: 'error', description: '', total_sources: 3, sources_ready: 0, sources_failed: 3, total_chunks: 0 },
      { uuid: 'kb-f', title: 'Partial KB', status: 'ready', description: '', total_sources: 3, sources_ready: 1, sources_failed: 2, total_chunks: 4 },
      { uuid: 'kb-g', title: 'Held KB', status: 'ready', description: '', total_sources: 3, sources_ready: 1, sources_failed: 0, total_chunks: 4 },
      { uuid: 'kb-h', title: 'Unknown Ready Fail', status: 'ready', description: '', total_sources: 3, sources_failed: 1, total_chunks: 4 },
    ],
    total: 9,
  } as never)
  const onClose = vi.fn()
  const parentDrag = vi.fn()
  const view = (active: boolean) => (
    <div onDragEnter={parentDrag} onDrop={parentDrag}>
      <RetainedPanel active={active}>
        <AttachKBModal attachedUuids={[]} maxAttached={3} onAttach={vi.fn()} onClose={onClose} />
      </RetainedPanel>
    </div>
  )
  const { rerender } = render(view(true))

  expect(await screen.findByRole('button', { name: /Single Ready 1 source/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Multi Ready 5 sources/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Building KB Building…/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Building With Fail Building… · 1 failed/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Empty KB Empty/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Broken KB Needs attention/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Partial KB 1\/3 ready · 2 failed/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Held KB 1\/3 ready/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Unknown Ready Fail 1 of 3 failed/ })).toBeInTheDocument()

  // Drag events do not bubble to parent drop zone; Escape closes.
  const dialog = screen.getByRole('dialog')
  const backdrop = dialog.parentElement!
  fireEvent.dragEnter(dialog)
  fireEvent.drop(dialog)
  expect(parentDrag).not.toHaveBeenCalled()
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(onClose).toHaveBeenCalledOnce()

  // Drag from inside dialog onto backdrop does not close; direct backdrop click closes.
  onClose.mockClear()
  fireEvent.mouseDown(dialog)
  fireEvent.click(backdrop)
  expect(onClose).not.toHaveBeenCalled()
  fireEvent.mouseDown(backdrop)
  fireEvent.click(backdrop)
  expect(onClose).toHaveBeenCalledOnce()

  // Inactive RetainedPanel hides portaled modal cleanly.
  rerender(view(false))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  rerender(view(true))
  expect(screen.getByRole('dialog')).toBeInTheDocument()
})
