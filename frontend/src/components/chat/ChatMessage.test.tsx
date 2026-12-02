import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { ChatMessage } from './ChatMessage'
import type { ChatMessage as ChatMessageType, Citation } from '../../types/chat'

const workspace = {
  setWorkspaceMode: vi.fn(),
  viewDocument: vi.fn(),
  openDocumentUuid: null as string | null,
}

vi.mock('../../contexts/WorkspaceContext', () => ({
  useWorkspace: () => workspace,
}))

vi.mock('../../contexts/CertificationPanelContext', () => ({
  useCertificationPanel: () => ({ openPanel: vi.fn() }),
}))

// ChatMessage calls useToast on this branch; matches the idiom used by the
// other component suites.
vi.mock('../../contexts/ToastContext', () => ({
  useToast: () => ({ toast: vi.fn() }),
}))

vi.mock('../../api/feedback', () => ({
  submitChatFeedback: vi.fn(),
}))

const CHUNK =
  'Recipients must retain financial records for three years after submission '
  + 'of the final expenditure report, unless the awarding agency directs otherw'

it.each(['user', 'assistant'] as const)('offers role-appropriate actions for a %s bubble without rating controls', role => {
  render(<ChatMessage message={{ role, content: 'Hello' }} />)
  expect(screen.getByRole('button', { name: 'Copy message' })).toBeInTheDocument()
  if (role === 'user') expect(screen.queryByRole('button', { name: 'Export message' })).not.toBeInTheDocument()
  else expect(screen.getByRole('button', { name: 'Export message' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Good response' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Poor response' })).not.toBeInTheDocument()
})

it('offers export for a completed tool-only response but hides actions while streaming', () => {
  const message: ChatMessageType = { role: 'assistant', content: '', tool_results: [{ tool_name: 'some_tool', tool_call_id: 't1', content: { status: 'done' }, quality: null }] }
  const { rerender } = render(<ChatMessage message={message} />)
  expect(screen.getByRole('button', { name: 'Export message' })).toBeInTheDocument()
  rerender(<ChatMessage message={message} isStreaming />)
  expect(screen.queryByRole('button', { name: 'Export message' })).not.toBeInTheDocument()
})

function messageWith(citation: Partial<Citation>): ChatMessageType {
  return {
    role: 'assistant',
    content: 'Records are kept for three years.',
    citations: [{
      document_title: 'Uniform Guidance',
      document_id: 'src-1',
      chunk_id: 'chunk-1',
      page: 12,
      content_preview: CHUNK,
      ...citation,
    }],
  }
}

describe('ChatMessage source citations', () => {
  beforeEach(() => {
    workspace.setWorkspaceMode.mockClear()
    workspace.viewDocument.mockClear()
    workspace.openDocumentUuid = null
  })

  it('offers Preview and Open when the cited document can be opened', () => {
    render(<ChatMessage message={messageWith({ document_uuid: 'doc-1' })} />)

    fireEvent.click(screen.getByRole('button', { name: /Uniform Guidance/ }))

    expect(screen.getByRole('menuitem', { name: 'Preview' })).toBeTruthy()
    expect(screen.getByRole('menuitem', { name: 'Open at p. 12' })).toBeTruthy()
    // The chunk text is not shown until Preview is chosen.
    expect(screen.queryByText(/Recipients must retain/)).toBeNull()
  })

  it('Preview shows the chunk text without opening the document', () => {
    render(<ChatMessage message={messageWith({ document_uuid: 'doc-1' })} />)

    fireEvent.click(screen.getByRole('button', { name: /Uniform Guidance/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Preview' }))

    expect(screen.getByText(/Recipients must retain/)).toBeTruthy()
    expect(workspace.viewDocument).not.toHaveBeenCalled()
  })

  it('Open sends the viewer to the cited page with a whole-word anchor', () => {
    render(<ChatMessage message={messageWith({ document_uuid: 'doc-1' })} />)

    fireEvent.click(screen.getByRole('button', { name: /Uniform Guidance/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Open at p. 12' }))

    expect(workspace.setWorkspaceMode).toHaveBeenCalledWith('files')
    expect(workspace.viewDocument).toHaveBeenCalledTimes(1)
    const [uuid, title, highlight] = workspace.viewDocument.mock.calls[0]
    expect(workspace.viewDocument.mock.calls[0][3]).toEqual({ preserveChatScope: true })
    expect(uuid).toBe('doc-1')
    expect(title).toBe('Uniform Guidance')
    expect(highlight.page).toBe(12)
    expect(CHUNK.startsWith(highlight.terms[0])).toBe(true)
    // The server-truncated tail word never reaches the viewer.
    expect(highlight.terms[0].endsWith('otherw')).toBe(false)
  })

  it('keeps anchoring on the preview when the answer carries the whole passage', () => {
    // A passage whose opening differs from the preview's, only so the test can
    // tell which one the anchor came from; the server sends one text for both.
    render(<ChatMessage message={messageWith({
      document_uuid: 'doc-1',
      label: 'Uniform Guidance · p. 12',
      content: `§ 200.334 Record retention requirements. ${CHUNK}ise.`,
    })} />)

    fireEvent.click(screen.getByRole('button', { name: 'Uniform Guidance · p. 12' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Open at p. 12' }))

    const [, , highlight] = workspace.viewDocument.mock.calls[0]
    expect(highlight.page).toBe(12)
    expect(CHUNK.startsWith(highlight.terms[0])).toBe(true)
  })

  it('goes straight to Preview once that document is already open', () => {
    workspace.openDocumentUuid = 'doc-1'
    render(<ChatMessage message={messageWith({ document_uuid: 'doc-1' })} />)

    fireEvent.click(screen.getByRole('button', { name: /Uniform Guidance/ }))

    expect(screen.queryByRole('menuitem')).toBeNull()
    expect(screen.getByText(/Recipients must retain/)).toBeTruthy()
  })

  it('goes straight to Preview for a source with no document behind it', () => {
    render(<ChatMessage message={messageWith({ document_uuid: null, page: null })} />)

    fireEvent.click(screen.getByRole('button', { name: /Uniform Guidance/ }))

    expect(screen.queryByRole('menuitem')).toBeNull()
    expect(screen.getByText(/Recipients must retain/)).toBeTruthy()
  })
})


describe('citation menu keyboard navigation', () => {
  it('focuses the menu, supports arrow keys, and returns Escape focus to the citation', () => {
    workspace.openDocumentUuid = null
    render(<ChatMessage message={messageWith({ document_uuid: 'document-1', page_approximate: true })} />)
    const citation = screen.getByRole('button', { name: /Uniform Guidance · p. ~12/ })
    fireEvent.click(citation)
    expect(document.activeElement).toBe(screen.getByRole('menuitem', { name: 'Preview' }))
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' })
    expect(document.activeElement).toBe(screen.getByRole('menuitem', { name: 'Open at p. ~12' }))
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    expect(screen.queryByRole('menu')).toBeNull()
    expect(document.activeElement).toBe(citation)
  })
})

describe('document links in an answer', () => {
  beforeEach(() => {
    workspace.setWorkspaceMode.mockClear()
    workspace.viewDocument.mockClear()
  })

  it('opens the linked document and makes it the chat document', () => {
    // Support ticket: chat offered two NOA files by name, and neither could be
    // clicked. Picking one should open it and attach it, so "run it" uses it.
    render(<ChatMessage message={{
      role: 'assistant',
      content: 'Which one?\n\n- [NOA_G26AC00033-00.pdf](doc:doc-noa-1)\n- [Award.PDF](doc:doc-noa-2)',
    }} />)
    fireEvent.click(screen.getByRole('button', { name: 'NOA_G26AC00033-00.pdf' }))
    expect(workspace.setWorkspaceMode).toHaveBeenCalledWith('files')
    // No preserveChatScope: opening it replaces the chat's documents.
    expect(workspace.viewDocument.mock.calls).toEqual([['doc-noa-1', 'NOA_G26AC00033-00.pdf']])
  })
})

it('uses the existing thinking disclosure to name preparation without adding another indicator', () => {
  render(<ChatMessage message={{ role: 'assistant', content: '' }} streamingThinking="Plan the search" thinkingDuration={2} activity={{ phase: 'tool_preparing', tool_name: 'search_knowledge_base' }} isStreaming />)
  expect(screen.getByRole('button', { name: 'Expand thinking' })).toHaveTextContent('Preparing tool · Searching knowledge base')
  expect(screen.queryByRole('status', { name: 'Assistant progress' })).not.toBeInTheDocument()
})

it('keeps the trace open and readable when progress hands off to a tool', () => {
  const message: ChatMessageType = { role: 'assistant', content: '' }
  const trace = 'Check the project requirements.\n\nCompare the dates with the source document.'
  const { rerender } = render(<ChatMessage message={message} streamingThinking={trace} isStreaming />)
  const toggle = screen.getByRole('button', { name: 'Expand thinking' })
  expect(toggle).toHaveTextContent('Thinking')
  expect(screen.queryByText(/Compare the dates/)).not.toBeInTheDocument()
  fireEvent.click(toggle)
  const bodyId = toggle.getAttribute('aria-controls')!
  expect(document.getElementById(bodyId)).toHaveTextContent('Compare the dates')

  rerender(<ChatMessage message={message} streamingThinking={trace} thinkingDuration={2} isStreaming
    activity={{ phase: 'tool_running', tool_name: 'search_knowledge_base' }}
    activeToolCalls={[{ tool_call_id: 'search', tool_name: 'search_knowledge_base', args: { query: 'proposal eligibility' } }]} />)
  expect(screen.getByRole('button', { name: 'Collapse thinking' })).toHaveTextContent('Reasoning')
  expect(document.getElementById(bodyId)).toHaveTextContent('Compare the dates')
  expect(screen.queryByRole('status', { name: 'Assistant progress' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Collapse thinking' }))
  expect(document.getElementById(bodyId)).not.toBeVisible()
})

it('shows saved reasoning without suggesting that completed or interrupted work is still running', () => {
  render(<ChatMessage message={{ role: 'assistant', content: 'Partial answer', thinking: 'Review the sources.', thinking_duration: 0.4, interruption: 'stopped' }} />)
  expect(screen.getByRole('button', { name: 'Expand thinking' })).toHaveTextContent('Reasoning<1s')
  expect(screen.getByText(/Response stopped/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Expand thinking' }))
  expect(screen.getByText('Review the sources.')).toBeVisible()
})
