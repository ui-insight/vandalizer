import { render } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CHAT_CONTENT_RESIZED, useHoldReadingPlace } from './holdReadingPlace'

// jsdom has no layout or ResizeObserver: the test drives both by hand.
// `layout` is each element's [top, height] on screen; the view's top edge is 0.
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
      <div data-testid="list">
        <div data-testid="popover" style={{ position: 'absolute' }}>Citation</div>
        <div data-testid="run-message">
          <section data-testid="card" ref={ref}>
            <p data-testid="status">Workflow complete</p>
            <div data-testid="report">Report</div>
            <div data-testid="save">Keep this result as a page</div>
          </section>
        </div>
        <div data-testid="newest">Newest message</div>
      </div>
    </div>
  )
}

let layout: Record<string, [number, number]>
let visible: boolean
let cardHeight: number

/** Grow the card's report by `px`: everything after it moves down. */
function growReport(px: number) {
  cardHeight += px
  layout.card[1] += px
  layout['run-message'][1] += px
  layout.list[1] += px
  layout.report[1] += px
  layout.save[0] += px
  layout.newest[0] += px
  resize?.()
}

function setup() {
  const view = render(<Chat />)
  const scroller = view.getByTestId('scroller')
  scroller.scrollTop = 1000
  const events: string[] = []
  scroller.addEventListener('scroll', () => events.push('scroll'))
  scroller.addEventListener(CHAT_CONTENT_RESIZED, () => events.push('resized'))
  return { scroller, events }
}

beforeEach(() => {
  // The reader is at the newest message; the run card ends above the view.
  layout = {
    scroller: [0, 700], list: [-500, 1300], popover: [0, 40], 'run-message': [-500, 400],
    card: [-500, 380], status: [-500, 40], report: [-460, 200], save: [-260, 140], newest: [-100, 900],
  }
  cardHeight = 380
  visible = true
  vi.stubGlobal('ResizeObserver', FakeResizeObserver)
  vi.spyOn(HTMLElement.prototype, 'offsetParent', 'get').mockImplementation(() => (visible ? document.body : null))
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
    return this.dataset.testid === 'card' ? cardHeight : 0
  })
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    const [top, height] = layout[this.dataset.testid ?? ''] ?? [0, 0]
    return { top, bottom: top + height, height, width: height ? 400 : 0, left: 0 } as DOMRect
  })
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); resize = null })

describe('a chat card that grows on its own', () => {
  it('keeps the message the reader sees in place when a report loads above it', () => {
    const { scroller, events } = setup()
    growReport(2000)
    expect(scroller.scrollTop).toBe(3000)
    expect(events).toEqual(['resized'])
  })

  it('anchors to the message below when the view starts in a gap between messages', () => {
    layout['run-message'] = [-500, 380]   // ends at -120
    layout.newest = [16, 900]             // the top edge falls in the gap
    const { scroller } = setup()
    growReport(2000)
    expect(scroller.scrollTop).toBe(3000)
  })

  it('grows in place below the line the reader is on', () => {
    // The reader is watching the card's status line; the report appears under it.
    Object.assign(layout, { list: [-10, 1300], 'run-message': [-10, 400], card: [-10, 380], status: [-10, 40], report: [30, 200], save: [230, 140], newest: [390, 900] })
    const { scroller, events } = setup()
    growReport(2500)
    expect(scroller.scrollTop).toBe(1000)
    expect(events).toEqual(['resized'])
  })

  it('keeps the card\'s own controls in place when the report loads above them', () => {
    // Reopened conversation: the view starts at the card's "Keep this result" box.
    Object.assign(layout, { list: [-300, 1300], 'run-message': [-300, 400], card: [-300, 380], status: [-300, 40], report: [-260, 200], save: [-60, 140], newest: [100, 900] })
    const { scroller } = setup()
    growReport(1500)
    expect(scroller.scrollTop).toBe(2500)
  })

  it('anchors to where the reader scrolled to, not where they started', () => {
    const { scroller } = setup()
    Object.assign(layout, { list: [-10, 1300], 'run-message': [-10, 400], card: [-10, 380], status: [-10, 40], report: [30, 200], save: [230, 140], newest: [390, 900] })
    scroller.dispatchEvent(new Event('scroll'))
    growReport(2500)
    expect(scroller.scrollTop).toBe(1000)
  })

  it('still corrects a growth when a scroll event lands before the observer reports it', () => {
    // Two earlier runs' reports load together: the first card's correction
    // fires a scroll event after this card grew but before its observer ran.
    const { scroller } = setup()
    cardHeight += 2000
    layout.newest[0] += 2000
    scroller.dispatchEvent(new Event('scroll'))
    cardHeight -= 2000
    layout.newest[0] -= 2000
    growReport(2000)
    expect(scroller.scrollTop).toBe(3000)
  })

  it('ignores an open popover at the top of the view', () => {
    // The absolute popover sits on the top edge; the anchor is still the message.
    const { scroller } = setup()
    growReport(800)
    expect(scroller.scrollTop).toBe(1800)
  })

  it('does nothing while the chat is hidden behind another pane', () => {
    const { scroller, events } = setup()
    visible = false
    growReport(-380)   // the card collapsed to nothing
    expect(scroller.scrollTop).toBe(1000)
    expect(events).toEqual([])
  })

  it('never sends a scroll event of its own, which would close an open citation', () => {
    const { events } = setup()
    growReport(500)
    expect(events).not.toContain('scroll')
  })
})
