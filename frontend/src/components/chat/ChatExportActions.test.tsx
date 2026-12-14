import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ChatExportActions } from './ChatExportActions'
import { exportChat } from '../../api/chat'
import { saveChatArtifact } from '../../api/artifacts'
import type { ChatMessage } from '../../types/chat'

vi.mock('../../api/chat', () => ({ exportChat: vi.fn() }))
vi.mock('../../api/artifacts', () => ({ saveChatArtifact: vi.fn() }))
const messages: ChatMessage[] = [
  { role: 'user', content: 'Review the award' },
  { role: 'assistant', content: 'Stale text', segments: [{ kind: 'text', content: 'The award is $10.' }], interruption: 'stopped', unsupported_figures: ['$10'] },
]

beforeEach(() => {
  vi.mocked(saveChatArtifact).mockReset()
  vi.mocked(exportChat).mockReset().mockResolvedValue(new Blob(['file']))
  vi.stubGlobal('URL', { createObjectURL: vi.fn(() => 'blob:test'), revokeObjectURL: vi.fn() })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: vi.fn().mockResolvedValue(undefined) } })
})

describe('shared chat export actions', () => {
  it('saves the conversation when pointer activation blurs the menu without a new focus target', async () => {
    vi.mocked(saveChatArtifact).mockResolvedValue({ uuid: 'saved-conversation' } as Awaited<ReturnType<typeof saveChatArtifact>>)
    const source = { conversation_uuid: 'conversation-1', project_uuid: 'project-1' }
    render(<ChatExportActions messages={messages} scope="conversation" artifactSource={source} />)
    fireEvent.click(screen.getByRole('button', { name: 'Export conversation' }))
    const item = screen.getByRole('menuitem', { name: 'Save transcript as page' })
    fireEvent.pointerDown(item)
    fireEvent.mouseDown(item)
    fireEvent.blur(document.activeElement!, { relatedTarget: null })
    fireEvent.mouseUp(item)
    fireEvent.click(screen.getByRole('menuitem', { name: 'Save transcript as page' }))
    expect(await screen.findByRole('link', { name: 'Open saved page' })).toHaveAttribute('href', '/pages/saved-conversation')
    expect(saveChatArtifact).toHaveBeenCalledWith([
      expect.objectContaining({ role: 'user', content: 'Review the award' }),
      expect.objectContaining({ role: 'assistant', content: 'The award is $10.' }),
    ], expect.any(String), source)
  })

  it('dismisses when keyboard focus moves outside the export menu', () => {
    render(<ChatExportActions messages={messages} />)
    fireEvent.click(screen.getByRole('button', { name: 'Export message' }))
    fireEvent.blur(document.activeElement!, { relatedTarget: screen.getByRole('button', { name: 'Copy message' }) })
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })

  it('offers the same saved Page after reopening instead of reporting another copy', async () => {
    const saved = { uuid: 'same-transcript', title: 'NIH subaward conversation', reused: false } as Awaited<ReturnType<typeof saveChatArtifact>>
    vi.mocked(saveChatArtifact).mockResolvedValueOnce(saved).mockResolvedValueOnce({ ...saved, reused: true })
    const source = { conversation_uuid: 'nih-chat' }
    const first = render(<ChatExportActions messages={messages} scope="conversation" artifactSource={source} />)
    fireEvent.click(screen.getByRole('button', { name: 'Export conversation' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Save transcript as page' }))
    expect(await screen.findByRole('link', { name: 'Open saved page' })).toHaveAttribute('href', '/pages/same-transcript')
    first.unmount()
    render(<ChatExportActions messages={messages} scope="conversation" artifactSource={source} />)
    fireEvent.click(screen.getByRole('button', { name: 'Export conversation' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Save transcript as page' }))
    expect(await screen.findByText('This transcript is already saved.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open saved page' })).toHaveAttribute('href', '/pages/same-transcript')
    const calls = vi.mocked(saveChatArtifact).mock.calls
    expect(calls[0][0]).toEqual(calls[1][0])
    expect(calls[0][1]).not.toBe(calls[1][1]) // The server identity survives a new browser request.
    expect(calls[1][2]).toEqual(source)
  })

  it('saves only the selected bubble as a private artifact and reuses the retry identity', async () => {
    vi.mocked(saveChatArtifact).mockRejectedValueOnce(new Error('Connection lost')).mockResolvedValueOnce({ uuid: 'artifact1' } as Awaited<ReturnType<typeof saveChatArtifact>>)
    render(<ChatExportActions messages={[messages[1]]} />)
    fireEvent.click(screen.getByRole('button', { name: 'Export message' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Save transcript as page' }))
    await screen.findByRole('alert')
    fireEvent.click(screen.getByRole('button', { name: 'Export message' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Save transcript as page' }))
    expect(await screen.findByRole('link', { name: 'Open saved page' })).toHaveAttribute('href', '/pages/artifact1')
    const calls = vi.mocked(saveChatArtifact).mock.calls
    expect(calls[0][0]).toHaveLength(1)
    expect(calls[0][0][0].content).toBe('The award is $10.')
    expect(calls[0][1]).toBe(calls[1][1])
  })
  it.each([['HTML transcript', 'html'], ['Word (.docx)', 'docx'], ['Excel (.xlsx)', 'xlsx']])('downloads %s for only the selected bubble', async (label, format) => {
    render(<ChatExportActions messages={[messages[1]]} />)
    fireEvent.click(screen.getByRole('button', { name: 'Export message' }))
    fireEvent.click(screen.getByRole('menuitem', { name: label }))
    await waitFor(() => expect(exportChat).toHaveBeenCalledOnce())
    expect(exportChat).toHaveBeenCalledWith(format, [{ role: 'assistant', content: 'The award is $10.', tools: [], evidence: expect.stringContaining('partial output') }])
    expect(vi.mocked(exportChat).mock.calls[0][1][0].evidence).toContain('Unconfirmed figures: $10')
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument())
  })

  it('formats print evidence and math instead of exposing raw Markdown', async () => {
    const printable: ChatMessage[] = [{
      role: 'assistant',
      content: '$$200,000 \\times 0.25 = 50,000$$',
      citations: [{
        document_title: 'sponsor-notice.pdf',
        page: 3,
        content_preview: '**FICTIONAL QA MATERIAL — NOT REAL INSTITUTIONAL DATA**',
      }],
    }]
    render(<ChatExportActions messages={printable} />)
    fireEvent.click(screen.getByRole('button', { name: 'Export message' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'PDF' }))
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledOnce())
    const blob = vi.mocked(URL.createObjectURL).mock.calls[0][0] as Blob
    const html = await blob.text()
    expect(html).not.toContain('**FICTIONAL QA MATERIAL')
    expect(html).toContain('<strong>FICTIONAL QA MATERIAL')
    expect(html).not.toContain('$$')
    expect(html).not.toContain('\\times')
    expect(html).toContain('200,000 × 0.25 = 50,000')
  })

  it('exports and copies the full conversation in order', async () => {
    render(<ChatExportActions messages={messages} scope="conversation" />)
    fireEvent.click(screen.getByRole('button', { name: 'Copy conversation' }))
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith(expect.stringMatching(/User:\nReview the award[\s\S]*Assistant:\nThe award is \$10\./)))
    fireEvent.click(screen.getByRole('button', { name: 'Export conversation' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Excel (.xlsx)' }))
    await waitFor(() => expect(exportChat).toHaveBeenCalledWith('xlsx', [expect.objectContaining({ content: 'Review the award' }), expect.objectContaining({ content: 'The award is $10.' })]))
  })

  it('supports keyboard navigation and Escape restores focus', () => {
    render(<ChatExportActions messages={messages} />)
    const trigger = screen.getByRole('button', { name: 'Export message' })
    fireEvent.click(trigger)
    expect(screen.getByRole('menuitem', { name: 'HTML transcript' })).toHaveFocus()
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' })
    expect(screen.getByRole('menuitem', { name: 'Word (.docx)' })).toHaveFocus()
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  it('prevents duplicate requests while busy and permits retry after an error', async () => {
    let reject!: (reason: Error) => void
    vi.mocked(exportChat).mockReturnValueOnce(new Promise((_, fail) => { reject = fail }))
    render(<ChatExportActions messages={messages} />)
    fireEvent.click(screen.getByRole('button', { name: 'Export message' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'HTML transcript' }))
    expect(screen.getByRole('button', { name: 'Export message' })).toBeDisabled()
    expect(screen.getByRole('status')).toHaveTextContent('Preparing export')
    await act(async () => reject(new Error('Export is too large.')))
    expect(screen.getByRole('alert')).toHaveTextContent('Export is too large.')
    expect(screen.getByRole('button', { name: 'Export message' })).toBeEnabled()
  })

  it('disables copy and export while a conversation is streaming', () => {
    render(<ChatExportActions messages={messages} scope="conversation" disabled />)
    expect(screen.getByRole('button', { name: 'Copy conversation' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Export conversation' })).toBeDisabled()
  })
})

it('keeps copy on user messages without offering individual downloads', async () => {
  render(<ChatExportActions messages={[{ role: 'user', content: 'Review the grant packet.' }]} />)
  expect(screen.queryByRole('button', { name: 'Export message' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Copy message' }))
  await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('Review the grant packet.'))
})

// Support ticket #1200: chat wrote an email summary of an award, and the only
// way to send it on was copy and paste.
describe('email a chat reply', () => {
  const reply = (content: string): ChatMessage[] => [{ role: 'assistant', content }]
  const opened = () => vi.mocked(HTMLAnchorElement.prototype.click).mock.contexts.map(a => decodeURIComponent((a as HTMLAnchorElement).href))

  it('opens the reply as a draft in the person\u2019s own email app', () => {
    render(<ChatExportActions messages={reply('**Subject:** Award highlights\n\nHello,\n\nThe award is **$148,500**.')} />)
    fireEvent.click(screen.getByRole('button', { name: 'Email message' }))
    expect(opened()).toEqual(['mailto:?subject=Award highlights&body=Hello,\r\n\r\nThe award is $148,500.'])
  })

  it('copies a reply too long for an email link and says so', async () => {
    const long = 'The award terms. '.repeat(200)
    render(<ChatExportActions messages={reply(long)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Email message' }))
    expect(await screen.findByRole('status')).toHaveTextContent('too long to pass to your email app, so it was copied')
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(long.trim())
    expect(opened()).toEqual(['mailto:'])
  })

  it('is offered on a reply, not on a user message or the whole conversation', () => {
    const { unmount } = render(<ChatExportActions messages={[{ role: 'user', content: 'Review the award' }]} />)
    expect(screen.queryByRole('button', { name: 'Email message' })).toBeNull()
    unmount()
    render(<ChatExportActions messages={messages} scope="conversation" />)
    expect(screen.queryByRole('button', { name: 'Email message' })).toBeNull()
  })
})
