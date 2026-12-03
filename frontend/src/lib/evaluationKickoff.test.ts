import { afterEach, describe, expect, it, vi } from 'vitest'
import { EVALUATION_KICKOFF_MESSAGE, parkEvaluationKickoff, takeEvaluationKickoff } from './evaluationKickoff'

afterEach(() => { sessionStorage.clear(); vi.useRealTimers() })

describe('evaluation kickoff', () => {
  it('hands the documents to the conversation it was parked for, once', () => {
    parkEvaluationKickoff('conv-1', [{ uuid: 'd1', title: 'Award.pdf' }])
    expect(takeEvaluationKickoff('conv-2')).toBeNull()
    expect(takeEvaluationKickoff('conv-1')).toEqual({
      message: EVALUATION_KICKOFF_MESSAGE, documentUuids: ['d1'], documentNames: { d1: 'Award.pdf' },
    })
    // A reload of the same chat must not run the item again.
    expect(takeEvaluationKickoff('conv-1')).toBeNull()
  })

  it('drops a kickoff left over from long ago', () => {
    vi.useFakeTimers()
    parkEvaluationKickoff('conv-1', [])
    vi.advanceTimersByTime(6 * 60 * 1000)
    expect(takeEvaluationKickoff('conv-1')).toBeNull()
  })

  it('ignores stored junk', () => {
    sessionStorage.setItem('vandalizer:evaluationKickoff:conv-1', '{not json')
    expect(takeEvaluationKickoff('conv-1')).toBeNull()
  })
})
