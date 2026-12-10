import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { HOME_IDEAS, recalledIdeaPool, rememberIdeaPool } from '../../chat/ideaPool'
import { HomeIdeasPanel } from './HomeIdeasPanel'

const mockGet = vi.fn()
const mockUpdate = vi.fn()
vi.mock('../../../api/config', () => ({
  getHomeIdeas: (...args: unknown[]) => mockGet(...args),
  updateHomeIdeas: (...args: unknown[]) => mockUpdate(...args),
}))
const mockConfirm = vi.fn()
vi.mock('../../shared/useConfirm', () => ({ useConfirm: () => mockConfirm }))

const CUSTOM = [
  { id: 'one', category: 'Documents', title: 'Check an NSF budget', teaser: '', prompt: 'Check the NSF budget I attach.' },
  { id: 'two', category: 'Learn', title: 'Learn the basics', teaser: 'A short tour', prompt: 'Give me a short tour.' },
]

beforeEach(() => {
  rememberIdeaPool(undefined)
  mockGet.mockReset().mockResolvedValue({ ideas: CUSTOM })
  mockUpdate.mockReset().mockImplementation(async (ideas: unknown) => ({ ideas }))
  mockConfirm.mockReset().mockResolvedValue(true)
})

const rows = () => within(screen.getByRole('list', { name: 'Ideas' })).getAllByRole('listitem')

async function renderPanel() {
  render(<HomeIdeasPanel />)
  await screen.findByRole('list', { name: 'Ideas' })
}

describe('HomeIdeasPanel', () => {
  it('lists each idea as a title with its prompt underneath', async () => {
    await renderPanel()
    expect(rows()).toHaveLength(2)
    expect(within(rows()[0]).getByText('Check an NSF budget')).toBeInTheDocument()
    expect(within(rows()[0]).getByText('Check the NSF budget I attach.')).toBeInTheDocument()
    expect(screen.getByText(/2 ideas · your list/)).toBeInTheDocument()
  })

  it('starts from the built-in ideas until a list is saved', async () => {
    mockGet.mockResolvedValue({ ideas: null })
    await renderPanel()
    expect(rows()).toHaveLength(HOME_IDEAS.length)
    expect(screen.getByText(new RegExp(`${HOME_IDEAS.length} ideas · built-in list`))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Restore built-in ideas' })).not.toBeInTheDocument()
  })

  it('edits a title and prompt and saves the whole list', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Edit idea: Check an NSF budget' }))
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: '  Check an NIH budget ' } })
    fireEvent.change(screen.getByLabelText('Prompt'), { target: { value: 'Check the NIH budget I attach.' } })
    expect(screen.getByText('Unsaved changes. Use Save Ideas.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save Ideas' }))
    await screen.findByText('Saved!')
    expect(mockUpdate).toHaveBeenCalledExactlyOnceWith([
      { ...CUSTOM[0], title: 'Check an NIH budget', prompt: 'Check the NIH budget I attach.' },
      CUSTOM[1],
    ])
    // The home deals from the saved list without a reload.
    expect(recalledIdeaPool()?.map(idea => idea.title)).toEqual(['Check an NIH budget', 'Learn the basics'])
  })

  it('adds a new idea at the top, open for editing', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Add idea' }))
    expect(rows()).toHaveLength(3)
    fireEvent.change(within(rows()[0]).getByLabelText('Title'), { target: { value: 'Draft a cover letter' } })
    fireEvent.change(within(rows()[0]).getByLabelText('Prompt'), { target: { value: 'Draft a cover letter for (sponsor).' } })
    expect(within(rows()[0]).getByText(/has a blank, so it goes to the message box/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save Ideas' }))
    await screen.findByText('Saved!')
    const sent = mockUpdate.mock.calls[0][0]
    expect(sent).toHaveLength(3)
    expect(sent[0]).toMatchObject({ category: 'Documents', title: 'Draft a cover letter', teaser: '', prompt: 'Draft a cover letter for (sponsor).' })
    expect(sent[0].id).toMatch(/^[A-Za-z0-9_-]+$/)
    expect(new Set(sent.map((idea: { id: string }) => idea.id)).size).toBe(3)
  })

  it('deletes an idea, and saves an empty list when all are deleted', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Delete idea: Check an NSF budget' }))
    expect(rows()).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Delete idea: Learn the basics' }))
    expect(screen.getByText(/With no ideas, the section is not shown/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save Ideas' }))
    await screen.findByText('Saved!')
    expect(mockUpdate).toHaveBeenCalledExactlyOnceWith([])
  })

  it('refuses to save an idea without a title or prompt, and opens it', async () => {
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Add idea' }))
    fireEvent.click(within(rows()[0]).getByRole('button', { name: 'Done' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save Ideas' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('"The new idea" needs a title')
    expect(within(rows()[0]).getByLabelText('Title')).toBeInTheDocument()
    expect(mockUpdate).not.toHaveBeenCalled()
  })

  it('keeps the edits when the save fails', async () => {
    mockUpdate.mockRejectedValueOnce(new Error('Ideas unavailable'))
    await renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Delete idea: Check an NSF budget' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save Ideas' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Ideas unavailable')
    expect(rows()).toHaveLength(1)
    expect(screen.getByText('Unsaved changes. Use Save Ideas.')).toBeInTheDocument()
  })

  it('restores the built-in ideas only after confirmation', async () => {
    await renderPanel()
    mockConfirm.mockResolvedValueOnce(false)
    fireEvent.click(screen.getByRole('button', { name: 'Restore built-in ideas' }))
    await waitFor(() => expect(mockConfirm).toHaveBeenCalledOnce())
    expect(mockUpdate).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Restore built-in ideas' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledExactlyOnceWith(null))
    await waitFor(() => expect(rows()).toHaveLength(HOME_IDEAS.length))
    expect(screen.queryByRole('button', { name: 'Restore built-in ideas' })).not.toBeInTheDocument()
  })

  it('does not offer an editable list when the saved one cannot be loaded', async () => {
    mockGet.mockRejectedValueOnce(new Error('Ideas unavailable'))
    render(<HomeIdeasPanel />)
    const retry = await screen.findByRole('button', { name: 'Retry ideas' })
    expect(screen.queryByRole('button', { name: 'Save Ideas' })).not.toBeInTheDocument()
    fireEvent.click(retry)
    await screen.findByRole('list', { name: 'Ideas' })
    expect(rows()).toHaveLength(2)
  })
})
