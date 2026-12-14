import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useChat } from './useChat'
import { streamChat, stopChatTurn } from '../api/chat'
import type { StreamChunk } from '../types/chat'

vi.mock('../api/chat', () => ({ streamChat: vi.fn(), getHistory: vi.fn(), queueChatMessage: vi.fn(), stopChatTurn: vi.fn() }))

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(stopChatTurn).mockResolvedValue({ success: true })
})

describe('RA QA first-turn network rejection', () => {
  it('re-emits the first request when no chunk or identity was accepted', async () => {
    vi.mocked(streamChat)
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValue({ conversationUuid: 'first-conversation', activityId: 'first-activity' })
    const { result } = renderHook(() => useChat())
    await act(async () => { await result.current.send('First question', ['sponsor'], 'default-llm-large') })
    expect(result.current.error).toBeTruthy()
    act(() => result.current.retry())
    await waitFor(() => expect(result.current.isStreaming).toBe(false))
    expect(streamChat).toHaveBeenCalledTimes(2)
    expect(vi.mocked(streamChat).mock.lastCall?.[0]).toBe('First question')
    expect(vi.mocked(streamChat).mock.lastCall?.[1]).toEqual(['sponsor'])
    expect(vi.mocked(streamChat).mock.lastCall?.[15]).toBe(false)
    expect(result.current.messages.filter(message => message.role === 'user')).toHaveLength(1)
  })

  it('keeps same-page citations from different documents distinct', async () => {
    vi.mocked(streamChat).mockImplementation(async (_m, _d, _a, onChunk) => {
      onChunk?.({
        kind: 'sources', content: '',
        sources: ['notice', 'amendment', 'proposal'].map(document_uuid => ({
          document_uuid, document_title: `${document_uuid}.pdf`, page: 1,
          content_preview: 'FICTIONAL QA MATERIAL — NOT REAL INSTITUTIONAL DATA',
        })),
      })
      onChunk?.({ kind: 'text', content: 'All three pages support different claims.' })
      return { conversationUuid: 'citation-membership', activityId: 'citation-activity' }
    })
    const { result } = renderHook(() => useChat())
    await act(async () => { await result.current.send('Compare all three documents', ['notice', 'amendment', 'proposal'], 'default-llm-large') })
    const citations = result.current.messages.flatMap(message => message.citations ?? [])
    expect(citations.map(citation => citation.document_uuid)).toEqual(['notice', 'amendment', 'proposal'])
  })

  it('clears the rejected request meter when conversion is the recovery path', async () => {
    vi.mocked(streamChat).mockImplementation(async (_m, _d, _a, onChunk) => {
      onChunk?.({
        kind: 'context_meter', content: '',
        meter: {
          estimated_tokens: 175000, context_window: 1000, effective_window: 1,
          warn_threshold: 1, compact_threshold: 1, block_threshold: 1,
          state: 'blocked', percent_until_compact: 0, estimate_source: 'token_count',
        },
      } as StreamChunk)
      onChunk?.({ kind: 'error', content: 'Convert the document to a Knowledge Base.', code: 'context_over_budget_convertible' })
      return { conversationUuid: 'oversize', activityId: 'oversize-activity' }
    })
    const { result } = renderHook(() => useChat())
    await act(async () => { await result.current.send('Read the appendix', ['long-document'], 'default-llm-large') })
    expect(result.current.contextMeter).toBeNull()
    expect(result.current.contextTokens).toBe(0)
    expect(result.current.errorDetails?.code).toBe('context_over_budget_convertible')
  })
})
