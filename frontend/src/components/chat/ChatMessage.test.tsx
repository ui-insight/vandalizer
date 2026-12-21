import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { ChatMessage } from './ChatMessage'
import type { ChatMessage as ChatMessageType, Citation } from '../../types/chat'

vi.mock('../../api/workflows', () => ({
  getWorkflowStatus: vi.fn().mockResolvedValue({
    status: 'completed', num_steps_completed: 2, num_steps_total: 2,
    final_output: { output: 'Full workflow output' },
  }),
}))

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

  it('folds a long source trail while keeping unchecked citations visible', () => {
    const message = messageWith({})
    message.citations = Array.from({ length: 11 }, (_, i) => ({
      ...messageWith({}).citations![0], document_id: String(i), chunk_id: String(i),
      document_title: 'Document ' + i, grounding: i === 10 ? 'unchecked' : undefined,
    }))
    render(<ChatMessage message={message} />)
    expect(screen.getByText(/Document 10.*not checked/)).toBeVisible()
    expect(screen.queryByText(/Document 9/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show 2 more sources' }))
    expect(screen.getByText(/Document 9/)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Show fewer sources' }))
    expect(screen.queryByText(/Document 9/)).toBeNull()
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

  it.each(['Draft Budget', 'Sponsor Rules'])('Open sheet %s carries the worksheet and cell preview', sheet => {
    render(<ChatMessage message={messageWith({
      document_uuid: 'workbook-1', document_title: 'proposal-budget.xlsx',
      page: null, sheet, content_preview: '| Maximum direct-cost request | $180000 |',
    })} />)

    fireEvent.click(screen.getByRole('button', { name: /proposal-budget.xlsx/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: `Open sheet ${sheet}` }))

    const [uuid, title, highlight, options] = workspace.viewDocument.mock.calls[0]
    expect(uuid).toBe('workbook-1')
    expect(title).toBe('proposal-budget.xlsx')
    expect(highlight.sheet).toBe(sheet)
    expect(highlight.page).toBeNull()
    expect(highlight.terms[0]).toContain('180000')
    expect(options).toEqual({ preserveChatScope: true })
  })

  it('uses a compact chip label while preserving full identity in Preview and Open', () => {
    const fullTitle = 'chat-05-a1-1797028385771-sponsor-notice.pdf'
    const displayTitle = 'chat-05-a1-17969…sponsor-notice.pdf'
    render(<ChatMessage message={messageWith({
      document_uuid: 'notice-1', document_title: fullTitle, document_display_title: displayTitle,
    })} />)

    const chip = screen.getByRole('button', { name: `${displayTitle} · p. 12` })
    expect(chip).toHaveAttribute('title', expect.stringContaining(fullTitle))
    fireEvent.click(chip)
    fireEvent.click(screen.getByRole('menuitem', { name: 'Preview' }))
    expect(screen.getByText(fullTitle, { exact: false })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Open the source' }))
    expect(workspace.viewDocument).toHaveBeenCalledWith(
      'notice-1', fullTitle, expect.any(Object), { preserveChatScope: true },
    )
  })

  it('collapses duplicate document/page chips without losing KB identity', () => {
    const message = messageWith({ document_uuid: 'notice-1', document_title: 'sponsor-notice.pdf', page: 1, used: true })
    message.citations = [
      { ...message.citations![0], chunk_id: 'chunk-a', kb_title: 'Sponsor A' },
      { ...message.citations![0], chunk_id: 'chunk-b', kb_title: 'Sponsor B' },
      { ...message.citations![0], chunk_id: 'chunk-c', kb_title: 'Sponsor C' },
    ]
    render(<ChatMessage message={message} />)

    const chips = screen.getAllByRole('button', { name: /sponsor-notice.pdf · p. 1/ })
    expect(chips).toHaveLength(1)
    expect(chips[0]).toHaveTextContent('3 KBs')
    fireEvent.click(chips[0])
    expect(screen.getByRole('menuitem', { name: 'Preview' })).toBeTruthy()
  })

  it('keeps two different passages of one page as two chips', () => {
    const message = messageWith({ document_uuid: 'notice-1', document_title: 'sponsor-notice.pdf', page: 1, used: true })
    message.citations = [
      { ...message.citations![0], chunk_id: 'chunk-a', content_preview: 'The direct-cost cap is $180,000.' },
      { ...message.citations![0], chunk_id: 'chunk-b', content_preview: 'Letters of commitment are due October 5.' },
    ]
    render(<ChatMessage message={message} />)

    expect(screen.getAllByRole('button', { name: /sponsor-notice.pdf · p. 1/ })).toHaveLength(2)
  })

  it('places the answer before completed receipts and shows workflow output once', async () => {
    const message: ChatMessageType = {
      role: 'assistant',
      content: 'Readiness summary',
      segments: [
        { kind: 'tool_call', call: { tool_name: 'run_workflow', tool_call_id: 'run', args: {} } },
        { kind: 'tool_result', result: { tool_name: 'run_workflow', tool_call_id: 'run', content: { session_id: 'session-1', status: 'running' }, quality: null } },
        { kind: 'tool_call', call: { tool_name: 'get_workflow_status', tool_call_id: 'status', args: {} } },
        { kind: 'tool_result', result: { tool_name: 'get_workflow_status', tool_call_id: 'status', content: { status: 'completed', output: 'Full workflow output' }, quality: null } },
        { kind: 'text', content: 'Readiness summary' },
      ],
    }
    const { container } = render(<ChatMessage message={message} />)

    expect(await screen.findByText('View workflow result')).toBeInTheDocument()
    expect(screen.getAllByText('View workflow result')).toHaveLength(1)
    const text = container.textContent || ''
    expect(text.indexOf('Readiness summary')).toBeLessThan(text.indexOf('Workflow · Run accepted'))
  })

  it('keeps notices and Sources directly below the answer, with multi-search KB receipts collapsed underneath', () => {
    const searches = Array.from({ length: 6 }, (_, index) => ({
      call: { tool_name: 'search_knowledge_base', tool_call_id: `kb-${index}`, args: { query: `topic ${index + 1}` } },
      result: {
        tool_name: 'search_knowledge_base',
        tool_call_id: `kb-${index}`,
        quality: null,
        content: [
          { content: `Passage ${index + 1}A`, source_name: `Subpart ${index + 1}` },
          { content: `Passage ${index + 1}B`, source_name: `Subpart ${index + 1}` },
        ],
      },
    }))
    const message: ChatMessageType = {
      role: 'assistant',
      content: 'Ten FAQs for a New Research Administrator',
      answer_check: { version: 1, outcome: 'repaired' },
      citations: [{
        document_title: 'Subpart D',
        document_id: 'src-d',
        chunk_id: 'chunk-d',
        label: 'Subpart D · § 200.334',
        content_preview: 'Retain records for three years.',
        used: true,
      }],
      segments: [
        ...searches.flatMap(({ call, result }) => [
          { kind: 'tool_call' as const, call },
          { kind: 'tool_result' as const, result },
        ]),
        { kind: 'text', content: 'Ten FAQs for a New Research Administrator' },
      ],
    }

    const { container } = render(<ChatMessage message={message} />)
    const summary = screen.getByText('Searched knowledge base · 6 searches · 12 passages')
    const groupDetails = summary.closest('details')!
    expect(groupDetails.open).toBe(false)

    // Answer -> Corrected after checking -> Sources -> collapsed lookup receipt group.
    const text = container.textContent || ''
    const answerAt = text.indexOf('Ten FAQs for a New Research Administrator')
    const checkAt = text.indexOf('Corrected after checking')
    const sourcesAt = text.indexOf('Sources:')
    const lookupsAt = text.indexOf('Searched knowledge base · 6 searches · 12 passages')
    expect(answerAt).toBeLessThan(checkAt)
    expect(checkAt).toBeLessThan(sourcesAt)
    expect(sourcesAt).toBeLessThan(lookupsAt)

    // Expanding the group reveals the individual searches with opt-in passages.
    fireEvent.click(summary)
    expect(groupDetails.open).toBe(true)
    expect(screen.getAllByText('View retrieved passages')).toHaveLength(6)
    expect(container.querySelectorAll('details.agent-kb-passages[open]')).toHaveLength(0)
  })

  it('keeps active tool calls below completed lookups while streaming before answer text arrives', () => {
    const completedCall = { tool_name: 'search_knowledge_base', tool_call_id: 'kb-done', args: { query: 'first query' } }
    const completedResult = {
      tool_name: 'search_knowledge_base',
      tool_call_id: 'kb-done',
      quality: null,
      content: [{ content: 'First passage', source_name: 'Subpart E' }],
    }
    const activeCall = { tool_name: 'search_knowledge_base', tool_call_id: 'kb-live', args: { query: 'second query' } }
    const { container } = render(<ChatMessage
      message={{ role: 'assistant', content: '' }}
      isStreaming
      activeToolCalls={[activeCall]}
      toolResults={[completedResult]}
      streamSegments={[
        { kind: 'tool_call', call: completedCall },
        { kind: 'tool_result', result: completedResult },
        { kind: 'tool_call', call: activeCall },
      ]}
    />)

    const text = container.textContent || ''
    expect(text.indexOf('Searched knowledge base · 1 passage')).toBeLessThan(text.indexOf('second query'))
  })

  it('collapses long Sources lists past 8 chips with an inline toggle', () => {
    const citations: Citation[] = Array.from({ length: 12 }, (_, index) => ({
      document_title: `Policy ${index + 1}`,
      document_id: `doc-${index + 1}`,
      chunk_id: `chunk-${index + 1}`,
      label: `Policy ${index + 1} · part ${index + 1}`,
      content_preview: `Excerpt ${index + 1}`,
      used: true,
    }))
    render(<ChatMessage message={{ role: 'assistant', content: 'Long FAQ answer.', citations }} />)

    expect(screen.getByRole('button', { name: 'Policy 8 · part 8' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Policy 9 · part 9' })).toBeNull()
    const toggle = screen.getByRole('button', { name: 'Show 4 more sources' })
    fireEvent.click(toggle)
    expect(screen.getByRole('button', { name: 'Policy 12 · part 12' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Show fewer sources' })).toBeInTheDocument()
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
