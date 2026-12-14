import { describe, expect, it } from 'vitest'
import { isDocReady } from './processingStatus'

describe('isDocReady', () => {
  it('accepts the poll_status status field', () => {
    expect(isDocReady({ status: 'complete', processing: false })).toBe(true)
    expect(isDocReady({ status: 'readying', processing: false })).toBe(false)
    expect(isDocReady({ status: 'error', processing: false })).toBe(true)
  })

  it('keeps task_status behavior and processing authoritative', () => {
    expect(isDocReady({ task_status: 'complete' })).toBe(true)
    expect(isDocReady({ task_status: 'readying' })).toBe(false)
    expect(isDocReady({ status: 'complete', processing: true })).toBe(false)
  })
})
