import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useChat } from './useChat'
import { streamChat } from '../api/chat'
vi.mock('../api/chat', () => ({ streamChat: vi.fn(), getHistory: vi.fn(), queueChatMessage: vi.fn(), stopChatTurn: vi.fn() }))

// A turn that ran out of tool calls showed its notice only in the banner, so
// Copy pasted the turn as a bare run of tool results with no reason it stopped.
beforeEach(() => vi.clearAllMocks())

const notice = 'This response hit its tool budget before finishing. Press Continue to pick up where it left off, or refine the request into smaller steps.'

describe('a turn that ends with an error', () => {
  it('keeps the notice on the message, and the next turn starts without it', async () => {
    vi.mocked(streamChat).mockImplementationOnce(async (_m, _d, _a, onChunk) => {
      onChunk?.({ kind: 'tool_call', tool_name: 'get_quality_info', tool_call_id: 't1', args: {}, content: '' })
      onChunk?.({ kind: 'tool_result', tool_name: 'get_quality_info', tool_call_id: 't1', content: { score: null }, quality: null } as never)
      onChunk?.({ kind: 'error', code: 'usage_limit_resumable', suggested_action: 'continue', content: notice } as never)
      return { conversationUuid: 'c', activityId: 'a' }
    }).mockImplementationOnce(async (_m, _d, _a, onChunk) => {
      onChunk?.({ kind: 'text', content: 'Done.' })
      return { conversationUuid: 'c', activityId: 'a' }
    })
    const { result } = renderHook(() => useChat())
    await act(async () => { await result.current.send('Which templates have scores?') })
    expect(result.current.messages.at(-1)?.ended_with_error).toBe(notice)

    await act(async () => { await result.current.send('Continue') })
    expect(result.current.messages.at(-1)?.content).toBe('Done.')
    expect(result.current.messages.at(-1)?.ended_with_error).toBeUndefined()
  })
})
