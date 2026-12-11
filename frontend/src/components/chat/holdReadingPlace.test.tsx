import { render } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CHAT_CONTENT_RESIZED, useHoldReadingPlace } from './holdReadingPlace'

// jsdom has no layout, ResizeObserver or elementFromPoint: the test drives
// them by hand. `tops` is where each element sits on screen.
let resize: (() => void) | null = null
class FakeResizeObserver {
  constructor(callback: () => void) { resize = callback }
  observe() {}
  disconnect() { resize = null }
}

function Chat() {
  const ref = useRef<HTMLElement>(null)
  useHoldReadingPlace(ref)
  return (
    <div data-testid="scroller" style={{ overflowY: 'auto' }}>
      <section data-testid="card" ref={ref}><p data-testid="status">Workflow complete</p></section>
      <p data-testid="newest">Newest message</p>
    </div>
  )
}

let tops: Record<string, number>
let atTopEdge: string
let visible: boolean

function setup() {
  const view = render(<Chat />)
  const scroller = view.getByTestId('scroller')
  scroller.scrollTop = 1000
  const events: string[] = []
  scroller.addEventListener('scroll', () => events.push('scroll'))
  scroller.addEventListener(CHAT_CONTENT_RESIZED, () => events.push('resized'))
  return { scroller, events, view }
}

beforeEach(() => {
  tops = { scroller: 0, status: -400, newest: 0 }
  atTopEdge = 'newest'
  visible = true
  vi.stubGlobal('ResizeObserver', FakeResizeObserver)
  vi.spyOn(HTMLElement.prototype, 'offsetParent', 'get').mockImplementation(() => (visible ? document.body : null))
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return { top: tops[this.dataset.testid ?? ''] ?? 0, left: 0, width: 400 } as DOMRect
  })
  document.elementFromPoint = () => document.querySelector(`[data-testid="${atTopEdge}"]`)
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); resize = null })

describe('a chat card that grows on its own', () => {
  it('keeps the message the reader sees in place when a report loads above it', () => {
    // Reopened conversation: the view is at the newest message, an earlier
    // run's report loads and pushes it 2000px down.
    const { scroller, events } = setup()
    tops.newest = 2000
    resize?.()
    expect(scroller.scrollTop).toBe(3000)
    expect(events).toEqual(['resized'])
  })

  it('grows in place below the line the reader is on', () => {
    // The reader is watching the card's status line; the report appears under it.
    atTopEdge = 'status'
    tops.status = 0
    const { scroller, events } = setup()
    tops.newest = 2500
    resize?.()
    expect(scroller.scrollTop).toBe(1000)
    expect(events).toEqual(['resized'])
  })

  it('anchors to where the reader scrolled to, not where they started', () => {
    const { scroller } = setup()
    atTopEdge = 'status'
    tops.status = 0
    scroller.dispatchEvent(new Event('scroll'))
    tops.newest = 2500
    resize?.()
    expect(scroller.scrollTop).toBe(1000)
  })

  it('still corrects a growth when a scroll event lands before the observer reports it', () => {
    // Two earlier runs' reports load together: the first card's correction
    // fires a scroll event after the second card grew but before its observer
    // ran. That event must not take the grown layout as the starting point.
    let height = 100
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
      return this.dataset.testid === 'card' ? height : 0
    })
    const { scroller } = setup()
    height = 2100
    tops.newest = 2000
    scroller.dispatchEvent(new Event('scroll'))
    resize?.()
    expect(scroller.scrollTop).toBe(3000)
  })

  it('does nothing while the chat is hidden behind another pane', () => {
    const { scroller, events } = setup()
    visible = false
    tops.newest = -3000   // the card collapsed to nothing
    resize?.()
    expect(scroller.scrollTop).toBe(1000)
    expect(events).toEqual([])
  })

  it('never sends a scroll event of its own, which would close an open citation', () => {
    const { events } = setup()
    tops.newest = 500
    resize?.()
    expect(events).not.toContain('scroll')
  })
})
