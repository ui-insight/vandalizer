import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { getModels } from '../../api/config'
import type { ModelInfo } from '../../types/workflow'
import { ChatInput } from './ChatInput'

vi.mock('../../api/config', () => ({
  getModels: vi.fn(() => new Promise(() => {})),
}))

vi.mock('../../contexts/BrandingContext', () => ({
  useBranding: () => ({ orgName: 'Vandalizer' }),
}))

describe('ChatInput', () => {
  it('offers existing files directly in Add without opening a computer upload', () => {
    const add = vi.fn(), upload = vi.fn(), send = vi.fn()
    render(<ChatInput onSend={send} onAttachFile={upload} onAddExistingFiles={add} />)
    fireEvent.click(screen.getByRole('button', { name: /Add a source/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /^Add from my files/ }))
    expect(add).toHaveBeenCalledOnce()
    expect(upload).not.toHaveBeenCalled()
    expect(send).not.toHaveBeenCalled()
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })
  it('adds a prepared task once, preserves an existing draft, and waits for Send', () => {
    const send = vi.fn(), changed = vi.fn()
    const view = render(<ChatInput onSend={send} onDraftChange={changed} initialDraft="Keep my notes." />)
    view.rerender(<ChatInput onSend={send} onDraftChange={changed} draftInsertion={{ id: 1, text: 'Review the selected award.' }} />)
    expect(screen.getByRole('textbox', { name: 'Message input' })).toHaveValue('Keep my notes.\n\nReview the selected award.')
    expect(changed).toHaveBeenLastCalledWith('Keep my notes.\n\nReview the selected award.')
    view.rerender(<ChatInput onSend={send} onDraftChange={changed} draftInsertion={{ id: 1, text: 'Review the selected award.' }} />)
    expect(changed).toHaveBeenCalledOnce()
    expect(send).not.toHaveBeenCalled()
  })
  it('blocks both Enter and Send until the two comparison files are available', () => {
    const onSend = vi.fn(), onAddExistingFiles = vi.fn()
    const props = { onSend, onAddExistingFiles, initialDraft: 'Old notes',
      draftInsertion: { id: 1, text: 'Compare.', source: 'pair' as const, replace: true } }
    const view = render(<ChatInput {...props} documentCount={1} />)
    const input = screen.getByRole('textbox', { name: 'Message input' })
    expect(input).toHaveValue('Compare.')
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onSend).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
    fireEvent.click(screen.getByText('My files'))
    expect(onAddExistingFiles).toHaveBeenCalledOnce()
    view.rerender(<ChatInput {...props} documentCount={2} />)
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onSend).toHaveBeenCalledExactlyOnceWith('Compare.')
  })

  it('counts an attached folder as files, since its documents reach the model', () => {
    const onSend = vi.fn()
    const props = { onSend, draftInsertion: { id: 1, text: 'Compare.', source: 'pair' as const } }
    const view = render(<ChatInput {...props} />)
    expect(screen.getByRole('status')).toHaveTextContent('Select at least two files · 0 selected')
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
    view.rerender(<ChatInput {...props} hasFolders />)
    expect(screen.queryByText(/Select at least two files/)).toBeNull()
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message input' }), { key: 'Enter' })
    expect(onSend).toHaveBeenCalledExactlyOnceWith('Compare.')
  })

  it('announces a source requirement through a live region that is already mounted', () => {
    const view = render(<ChatInput onSend={vi.fn()} />)
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent('')
    view.rerender(<ChatInput onSend={vi.fn()} draftInsertion={{ id: 1, text: 'Summarize.', source: 'file' }} />)
    expect(screen.getByRole('status')).toBe(status)
    expect(status).toHaveTextContent('Add a document to continue')
  })

  it('requires a knowledge base even when documents are attached and allows opting out', () => {
    const onSend = vi.fn(), onAddKnowledge = vi.fn()
    render(<ChatInput onSend={onSend} onAddKnowledge={onAddKnowledge} documentCount={1}
      draftInsertion={{ id: 1, text: 'Find gaps.', source: 'knowledge' }} />)
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
    fireEvent.click(screen.getByText('Choose knowledge base'))
    expect(onAddKnowledge).toHaveBeenCalledOnce()
    fireEvent.click(screen.getByText('Edit as plain message'))
    expect(screen.getByRole('button', { name: 'Send message' })).toBeEnabled()
    expect(onSend).not.toHaveBeenCalled()
  })

  it('reports source-requirement changes as a boolean without redundant calls on intermediate pair counts', () => {
    const onSourceNeedChange = vi.fn()
    const props = {
      onSend: vi.fn(),
      onSourceNeedChange,
      draftInsertion: { id: 1, text: 'Compare.', source: 'pair' as const },
    }
    const view = render(<ChatInput {...props} documentCount={0} />)
    expect(onSourceNeedChange).toHaveBeenLastCalledWith(true)
    const callsAtZero = onSourceNeedChange.mock.calls.length

    // 0 -> 1 selected on a pair idea keeps needsSource === true, so no redundant callback.
    view.rerender(<ChatInput {...props} documentCount={1} />)
    expect(onSourceNeedChange.mock.calls.length).toBe(callsAtZero)

    // 2nd file satisfies the pair requirement -> flips to false.
    view.rerender(<ChatInput {...props} documentCount={2} />)
    expect(onSourceNeedChange).toHaveBeenLastCalledWith(false)

    // Removing a file flips back to true.
    view.rerender(<ChatInput {...props} documentCount={1} />)
    expect(onSourceNeedChange).toHaveBeenLastCalledWith(true)

    // Attaching a folder satisfies a file/pair requirement.
    view.rerender(<ChatInput {...props} documentCount={1} hasFolders />)
    expect(onSourceNeedChange).toHaveBeenLastCalledWith(false)

    // Switching to a knowledge requirement flips to true, then Edit as plain message flips to false.
    view.rerender(<ChatInput {...props} documentCount={1} hasFolders={false} hasKnowledge={false}
      draftInsertion={{ id: 2, text: 'Find gaps.', source: 'knowledge', replace: true }} />)
    expect(onSourceNeedChange).toHaveBeenLastCalledWith(true)
    fireEvent.click(screen.getByText('Edit as plain message'))
    expect(onSourceNeedChange).toHaveBeenLastCalledWith(false)

    // Clearing the draft also clears a pending source requirement.
    view.rerender(<ChatInput {...props} documentCount={0}
      draftInsertion={{ id: 3, text: 'Summarize.', source: 'file', replace: true }} />)
    expect(onSourceNeedChange).toHaveBeenLastCalledWith(true)
    fireEvent.change(screen.getByRole('textbox', { name: 'Message input' }), { target: { value: '' } })
    expect(onSourceNeedChange).toHaveBeenLastCalledWith(false)
  })

  it('keeps the one-line composer from producing a horizontal scrollbar', () => {
    render(<ChatInput onSend={vi.fn()} />)

    const input = screen.getByRole('textbox', { name: 'Message input' })
    expect(input).toHaveAttribute('wrap', 'soft')
    expect(input).toHaveClass('overflow-x-hidden', 'overflow-y-auto')
    expect(input.style.minHeight).toBe('24px')
    expect(input.style.lineHeight).toBe('1.5')

    fireEvent.change(input, { target: { value: 'Check the budget total.' } })
    expect(input).toHaveStyle({ height: '24px' })
  })

  it('uses singular placeholder for one attached document and plural for multiple', () => {
    const view = render(<ChatInput onSend={vi.fn()} hasDocuments documentCount={1} singleDocument />)
    expect(screen.getByPlaceholderText('Ask about this document…')).toBeInTheDocument()
    view.rerender(<ChatInput onSend={vi.fn()} hasDocuments documentCount={2} singleDocument={false} />)
    expect(screen.getByPlaceholderText('Ask about these documents…')).toBeInTheDocument()
    // Omitted singleDocument falls back to documentCount === 1 && !hasFolders
    view.rerender(<ChatInput onSend={vi.fn()} hasDocuments documentCount={1} hasFolders={false} />)
    expect(screen.getByPlaceholderText('Ask about this document…')).toBeInTheDocument()
    view.rerender(<ChatInput onSend={vi.fn()} hasDocuments documentCount={1} hasFolders />)
    expect(screen.getByPlaceholderText('Ask about these documents…')).toBeInTheDocument()
    // Explicit singleDocument={false} overrides documentCount={1} (e.g. 1 doc + 1 link)
    view.rerender(<ChatInput onSend={vi.fn()} hasDocuments documentCount={1} singleDocument={false} />)
    expect(screen.getByPlaceholderText('Ask about these documents…')).toBeInTheDocument()
  })
})


it('keeps typing and the draft while transfer blocks Enter and Send', () => {
  const onSend = vi.fn()
  const view = render(<ChatInput onSend={onSend} sendDisabled />)
  const input = screen.getByRole('textbox', { name: 'Message input' })
  fireEvent.change(input, { target: { value: 'Use the uploaded document.' } })
  fireEvent.keyDown(input, { key: 'Enter' })
  expect(onSend).not.toHaveBeenCalled()
  expect(input).toHaveValue('Use the uploaded document.')
  expect(input).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
  view.rerender(<ChatInput onSend={onSend} />)
  fireEvent.keyDown(input, { key: 'Enter', shiftKey: true })
  expect(onSend).not.toHaveBeenCalled()
  fireEvent.keyDown(input, { key: 'Enter' })
  expect(onSend).toHaveBeenCalledExactlyOnceWith('Use the uploaded document.')
})


it('does not send Enter used to confirm composed text', () => {
  const onSend = vi.fn()
  render(<ChatInput onSend={onSend} />)
  const input = screen.getByRole('textbox', { name: 'Message input' })
  fireEvent.change(input, { target: { value: 'Check this text' } })
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true })
  expect(onSend).not.toHaveBeenCalled()
  expect(input).toHaveValue('Check this text')
})


it('keeps a failed queued draft and exposes the same action to touch users', async () => {
  const send = vi.fn().mockRejectedValueOnce(new Error('Queue unavailable')).mockResolvedValueOnce(undefined)
  render(<ChatInput onSend={send} isStreaming onStop={vi.fn()} />)
  const input = screen.getByRole('textbox', { name: 'Message input' })
  fireEvent.change(input, { target: { value: 'Review the budget first.' } })
  fireEvent.click(screen.getByRole('button', { name: 'Queue message' }))
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Queue unavailable'))
  expect(input).toHaveValue('Review the budget first.')
  expect(screen.getByRole('button', { name: 'Stop response' })).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: 'Queue message' }))
  await waitFor(() => expect(input).toHaveValue(''))
  expect(send).toHaveBeenCalledTimes(2)
})

it('serializes sends while retaining a new draft typed during a pending submission', async () => {
  let finish!: () => void
  const send = vi.fn(() => new Promise<void>(resolve => { finish = resolve }))
  render(<ChatInput onSend={send} />)
  const input = screen.getByRole('textbox', { name: 'Message input' })
  fireEvent.change(input, { target: { value: 'First message' } })
  fireEvent.keyDown(input, { key: 'Enter' }); fireEvent.keyDown(input, { key: 'Enter' })
  expect(send).toHaveBeenCalledTimes(1)
  fireEvent.change(input, { target: { value: 'Next message' } })
  await act(async () => finish())
  expect(input).toHaveValue('Next message')
})

it('recovers model-loading failure and supports arrow selection without losing the draft', async () => {
  vi.mocked(getModels).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce([
    { tag: 'first', name: 'First model' }, { tag: 'second', name: 'Second model' },
  ] as ModelInfo[])
  const change = vi.fn()
  render(<ChatInput onSend={vi.fn()} selectedModel="first" onModelChange={change} />)
  fireEvent.change(screen.getByRole('textbox', { name: 'Message input' }), { target: { value: 'Keep this draft' } })
  fireEvent.click(screen.getByRole('button', { name: 'Choose chat model: first' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Retry models' })).toBeInTheDocument())
  fireEvent.click(screen.getByRole('button', { name: 'Retry models' }))
  const first = await screen.findByRole('radio', { name: 'first' })
  fireEvent.keyDown(first, { key: 'ArrowDown' })
  expect(change).toHaveBeenCalledWith('second')
  expect(screen.queryByRole('dialog', { name: 'Choose chat model' })).not.toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Message input' })).toHaveValue('Keep this draft')
})

describe('composer controls explain themselves (#1014 items 45, 47)', () => {
  it('names what Add adds and what each source does', () => {
    render(<ChatInput onSend={vi.fn()} onAddKnowledge={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /Add a source to this conversation/ }))
    expect(screen.getByRole('menuitem', { name: /Upload files.*From your computer/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Add a website.*Paste a link to read/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Add a knowledge base.*with references/ })).toBeInTheDocument()
    // The upload limits moved out of the row but are still stated.
    expect(screen.getByText(/^Uploads: /)).toBeInTheDocument()
  })

  it.each(['Search the web', 'Build a workflow', 'Create an extraction', 'Create a page'])('starts a request from the + menu without sending it: %s', name => {
    const send = vi.fn()
    render(<ChatInput onSend={send} initialDraft="Keep my notes." />)
    fireEvent.click(screen.getByRole('button', { name: /Add a source to this conversation/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: new RegExp(`^${name}`) }))
    const draft = (screen.getByRole('textbox', { name: 'Message input' }) as HTMLTextAreaElement).value
    expect(draft).toMatch(/^Keep my notes\.\n\n\S/)
    expect(draft.length).toBeGreaterThan('Keep my notes.'.length + 30)
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(send).not.toHaveBeenCalled()
  })
})


const openMore = () => fireEvent.click(screen.getByRole('button', { name: /^More chat options/ }))

it('offers New chat under More once the conversation has messages', () => {
  // Support ticket: with the activity rail collapsed, its New chat was an
  // unlabeled icon and the chat window had no way to start over.
  const newChat = vi.fn()
  const view = render(<ChatInput onSend={vi.fn()} onNewChat={newChat} hasMessages={false} />)
  openMore()
  expect(screen.queryByRole('button', { name: 'New chat' })).toBeNull()
  view.rerender(<ChatInput onSend={vi.fn()} onNewChat={newChat} hasMessages />)
  fireEvent.click(screen.getByRole('button', { name: 'New chat' }))
  expect(newChat).toHaveBeenCalledOnce()
  // Choosing it closes the menu.
  expect(screen.queryByRole('group', { name: 'More chat options' })).toBeNull()
})

it('shows the hand cursor on New chat (v5 retest ticket)', () => {
  // Tailwind v4 gives buttons the arrow cursor unless they ask for the hand.
  render(<ChatInput onSend={vi.fn()} onNewChat={vi.fn()} hasMessages />)
  openMore()
  expect(screen.getByRole('button', { name: 'New chat' })).toHaveClass('cursor-pointer')
})

describe('composer keeps only per-message controls in view', () => {
  const bar = (hasMessages: boolean, extra: Partial<Parameters<typeof ChatInput>[0]> = {}) => render(
    <ChatInput
      onSend={vi.fn()} onModelChange={vi.fn()} onNewChat={vi.fn()} hasMessages={hasMessages}
      memoryControl={<button type="button">Memory</button>}
      activityControl={<button type="button">Activity</button>}
      exportActions={<><button type="button">Copy chat</button><button type="button">Download chat</button></>}
      contextMeter={<button type="button">Context usage</button>}
      {...extra}
    />,
  )
  const secondary = ['New chat', 'Activity', 'Memory', 'Copy chat', 'Download chat', 'Context usage']

  it('shows Add, the model, More and Send, and keeps everything else in the More menu', () => {
    bar(true)
    for (const name of [/Add a source/, /Choose chat model/, /^More chat options/, 'Send message']) expect(screen.getByRole('button', { name })).toBeInTheDocument()
    for (const name of secondary) expect(screen.queryByRole('button', { name })).toBeNull()
    openMore()
    const menu = screen.getByRole('group', { name: 'More chat options' })
    for (const name of secondary) expect(menu).toContainElement(screen.getByRole('button', { name }))
    expect(menu).not.toContainElement(screen.getByRole('button', { name: 'Send message' }))
  })

  it('keeps Memory but leaves out Activity, New chat and the exports before the first message', () => {
    bar(false)
    openMore()
    expect(screen.getByRole('button', { name: 'Memory' })).toBeInTheDocument()
    for (const name of ['Activity', 'New chat', 'Copy chat', 'Download chat']) expect(screen.queryByRole('button', { name })).toBeNull()
  })

  it('closes More on Escape and on a click elsewhere, but not on Escape inside a dialog it opened', () => {
    bar(true, { memoryControl: <div role="dialog" aria-label="Memory details"><button type="button">Forget</button></div> })
    openMore()
    fireEvent.keyDown(screen.getByRole('button', { name: 'Forget' }), { key: 'Escape' })
    expect(screen.getByRole('group', { name: 'More chat options' })).toBeInTheDocument()
    fireEvent.keyDown(screen.getByRole('button', { name: 'Activity' }), { key: 'Escape' })
    expect(screen.queryByRole('group', { name: 'More chat options' })).toBeNull()
    openMore()
    fireEvent.click(document.body)
    expect(screen.queryByRole('group', { name: 'More chat options' })).toBeNull()
  })

  it('brings the context meter out of the menu once the conversation is filling up', () => {
    bar(true, { contextNearLimit: true })
    expect(screen.getByRole('button', { name: 'Context usage' })).toBeInTheDocument()
    openMore()
    expect(screen.getByRole('group', { name: 'More chat options' })).not.toContainElement(screen.getByRole('button', { name: 'Context usage' }))
  })

  it('marks More when something in it needs attention', () => {
    const view = bar(true)
    expect(screen.getByRole('button', { name: 'More chat options' })).toBeInTheDocument()
    view.unmount()
    bar(true, { moreAttention: true })
    expect(screen.getByRole('button', { name: 'More chat options. Something needs your attention.' })).toBeInTheDocument()
  })

  it('moves the controls under the draft once it has more than one line, until it is cleared', () => {
    const { container } = bar(true)
    const editor = container.querySelector('.chat-composer-editor')!
    const input = screen.getByRole('textbox', { name: 'Message input' })
    expect(editor).not.toHaveAttribute('data-multiline')
    fireEvent.change(input, { target: { value: 'First line\nSecond line' } })
    expect(editor).toHaveAttribute('data-multiline')
    fireEvent.change(input, { target: { value: 'Short again' } })
    expect(editor).toHaveAttribute('data-multiline')
    fireEvent.change(input, { target: { value: '' } })
    expect(editor).not.toHaveAttribute('data-multiline')
  })
})
