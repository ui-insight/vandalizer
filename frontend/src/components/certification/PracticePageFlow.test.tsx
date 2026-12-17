import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ChatInput } from '../chat/ChatInput'
import { ChatExportActions } from '../chat/ChatExportActions'
import { saveChatArtifact } from '../../api/artifacts'
import type { ChatMessage } from '../../types/chat'

// The "Export a chat and save it as a Page" practice challenge (#1284), walked
// with the real composer and export menu: what the learner sees after
// choosing Save transcript as page is what step 4 tells them.

vi.mock('../../api/config', () => ({ getModels: vi.fn(() => new Promise(() => {})) }))
vi.mock('../../contexts/BrandingContext', () => ({ useBranding: () => ({ orgName: 'Vandalizer' }) }))
vi.mock('../../api/chat', () => ({ exportChat: vi.fn() }))
vi.mock('../../api/artifacts', () => ({ saveChatArtifact: vi.fn() }))

const messages: ChatMessage[] = [
  { role: 'user', content: 'What is the de minimis rate?' },
  { role: 'assistant', content: 'It is 15 percent [1].' },
]

beforeEach(() => {
  vi.mocked(saveChatArtifact).mockReset().mockResolvedValue({ uuid: 'page-1' } as Awaited<ReturnType<typeof saveChatArtifact>>)
})

describe('practice challenge: save a chat transcript as a page', () => {
  it('closes the More menu on choosing the format; reopening it shows Open saved page', async () => {
    render(<ChatInput onSend={vi.fn()} hasMessages exportActions={<ChatExportActions messages={messages} scope="conversation" />} />)
    const more = screen.getByRole('button', { name: 'More chat options' })
    const panel = document.getElementById(more.getAttribute('aria-controls')!)!

    fireEvent.click(more)
    expect(panel).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Export conversation' }))
    const item = screen.getByRole('menuitem', { name: 'Save transcript as page' })
    fireEvent.pointerDown(item)
    fireEvent.click(item)

    await waitFor(() => expect(saveChatArtifact).toHaveBeenCalledOnce())
    // The export menu is portalled out of the composer, so the click closes More.
    expect(panel).not.toBeVisible()
    const link = await screen.findByRole('link', { name: 'Open saved page', hidden: true })
    expect(link).not.toBeVisible()

    fireEvent.click(more)
    expect(panel).toBeVisible()
    expect(screen.getByRole('link', { name: 'Open saved page' })).toHaveAttribute('href', '/pages/page-1')
  })
})
