import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useChat } from './useChat'
import { streamChat } from '../api/chat'
vi.mock('../api/chat', () => ({ streamChat: vi.fn(), getHistory: vi.fn(), queueChatMessage: vi.fn(), stopChatTurn: vi.fn() }))

// The server holds the answer until it is checked (chat_answer_repair,
// chat_doc_answer_check), so the text that streams is already the corrected
// one; the check record arrives on the end-of-turn grounding_warning event and
// is kept on the message, as the server stores it, so the note shows at once.
beforeEach(() => vi.clearAllMocks())

describe('an answer check', () => {
  it('keeps the check record on the message with the answer as streamed', async () => {
    const check = { version: 1, outcome: 'repaired', original_answer: 'Requests must be sent 10 days ahead.' }
    vi.mocked(streamChat).mockImplementation(async (_m, _d, _a, onChunk) => {
      onChunk?.({ kind: 'tool_call', tool_name: 'search_knowledge_base', tool_call_id: 't1', args: {}, content: '' })
      onChunk?.({ kind: 'text', content: 'Requests should be sent 10 days ahead.' })
      onChunk?.({ kind: 'grounding_warning', content: '', answer_check: check })
      return { conversationUuid: 'c', activityId: 'a' }
    })
    const { result } = renderHook(() => useChat())
    await act(async () => { await result.current.send('When are extension requests due?') })

    const msg = result.current.messages.at(-1)
    expect(msg?.content).toBe('Requests should be sent 10 days ahead.')
    expect(msg?.segments?.map(s => s.kind)).toEqual(['tool_call', 'text'])
    expect(msg?.answer_check).toEqual(check)
  })

  it('leaves the check off a turn the server sent none for', async () => {
    vi.mocked(streamChat).mockImplementation(async (_m, _d, _a, onChunk) => {
      onChunk?.({ kind: 'text', content: 'Requests should be sent 10 days ahead.' })
      return { conversationUuid: 'c', activityId: 'a' }
    })
    const { result } = renderHook(() => useChat())
    await act(async () => { await result.current.send('When are extension requests due?') })

    expect(result.current.messages.at(-1)?.content).toBe('Requests should be sent 10 days ahead.')
    expect(result.current.messages.at(-1)?.answer_check).toBeUndefined()
  })
})
