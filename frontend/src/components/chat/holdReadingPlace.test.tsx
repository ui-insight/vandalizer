import { render } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useHoldReadingPlace } from './holdReadingPlace'

// jsdom has no layout or ResizeObserver: the test drives both by hand.
let resize: (() => void) | null = null
class FakeResizeObserver {
  constructor(callback: () => void) { resize = callback }
  observe() {}
  disconnect() { resize = null }
}

function Card() {
  const ref = useRef<HTMLElement>(null)
  useHoldReadingPlace(ref)
  return <div data-testid="scroller" style={{ overflowY: 'auto' }}><section data-testid="card" ref={ref} /></div>
}

function setup({ cardTop, scrollerTop, height }: { cardTop: number; scrollerTop: number; height: number }) {
  // The hook reads the card's height as it mounts, so stub it before render.
  let h = height
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
    return this.dataset.testid === 'card' ? h : 0
  })
  const view = render(<Card />)
  const card = view.getByTestId('card')
  const scroller = view.getByTestId('scroller')
  card.getBoundingClientRect = () => ({ top: cardTop } as DOMRect)
  scroller.getBoundingClientRect = () => ({ top: scrollerTop } as DOMRect)
  scroller.scrollTop = 1000
  const onScroll = vi.fn()
  scroller.addEventListener('scroll', onScroll)
  return { scroller, card, onScroll, grow: (next: number) => { h = next; resize?.() } }
}

beforeEach(() => { vi.stubGlobal('ResizeObserver', FakeResizeObserver) })
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); resize = null })

describe('a chat card that grows on its own', () => {
  it('keeps the view in place when the whole card was above it', () => {
    // Height 0 when the hook mounts; the card is 40px tall and ends above the view.
    const { scroller, onScroll, grow } = setup({ cardTop: -500, scrollerTop: 0, height: 0 })
    grow(40)
    expect(scroller.scrollTop).toBe(1040)
    grow(2040)
    expect(scroller.scrollTop).toBe(3040)
    expect(onScroll).toHaveBeenCalledTimes(2)
  })

  it('grows in place when the reader can see it, and still re-checks the arrow', () => {
    const { scroller, onScroll, grow } = setup({ cardTop: 100, scrollerTop: 0, height: 0 })
    grow(2000)
    expect(scroller.scrollTop).toBe(1000)
    expect(onScroll).toHaveBeenCalledTimes(1)
  })

  it('keeps the view in place for a card that straddles its top edge', () => {
    // Reopening a conversation: the reader sees the card's buttons, and the
    // newest message below them must not be pushed away by its report.
    const { scroller, grow } = setup({ cardTop: -100, scrollerTop: 0, height: 200 })
    grow(1200)
    expect(scroller.scrollTop).toBe(2000)
  })

  it('lets the card grow in place when the reader just clicked in it', () => {
    // Opening "Completed step results" on a card that starts above the view.
    const { scroller, card, grow } = setup({ cardTop: -100, scrollerTop: 0, height: 200 })
    card.dispatchEvent(new Event('pointerdown'))
    grow(900)
    expect(scroller.scrollTop).toBe(1000)
  })

  it('holds the view again once the click is old', () => {
    const now = vi.spyOn(performance, 'now').mockReturnValue(10_000)
    const { scroller, card, grow } = setup({ cardTop: -100, scrollerTop: 0, height: 200 })
    card.dispatchEvent(new Event('keydown'))
    now.mockReturnValue(11_500)
    grow(900)
    expect(scroller.scrollTop).toBe(1700)
  })
})
