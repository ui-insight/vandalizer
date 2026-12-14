import { fireEvent, render } from '@testing-library/react'
import { useEffect, useRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CHAT_CONTENT_RESIZED, useAnnounceResize, useFollowCardResizes, type NewestPin } from './announceResize'

// jsdom has no layout or ResizeObserver: the test drives both by hand.
let resize: (() => void) | null = null
class FakeResizeObserver {
  constructor(callback: () => void) { resize = callback }
  observe() {}
  disconnect() { resize = null }
}

let cardHeight: number
let visible: boolean
let pin: NewestPin
const setShowScrollDown = vi.fn()

function Card() {
  const ref = useRef<HTMLElement>(null)
  useAnnounceResize(ref)
  return <section data-testid="card" ref={ref}>Run report</section>
}

function Chat({ expose }: { expose: (newestPin: NewestPin) => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const newestPin = useFollowCardResizes(ref, setShowScrollDown)
  useEffect(() => { expose(newestPin) }, [expose, newestPin])
  return <div data-testid="scroller" ref={ref} style={{ overflowY: 'auto' }}><Card /></div>
}

function setup({ scrollTop = 0, scrollHeight = 3000, clientHeight = 700 } = {}) {
  const view = render(<Chat expose={(newestPin) => { pin = newestPin }} />)
  const scroller = view.getByTestId('scroller')
  Object.defineProperty(scroller, 'scrollHeight', { get: () => scrollHeight, configurable: true })
  const setScrollHeight = (h: number) => { scrollHeight = h }
  Object.defineProperty(scroller, 'clientHeight', { get: () => clientHeight, configurable: true })
  scroller.scrollTop = scrollTop
  const events: string[] = []
  scroller.addEventListener('scroll', () => events.push('scroll'))
  scroller.addEventListener(CHAT_CONTENT_RESIZED, () => events.push('resized'))
  return { scroller, events, view, setScrollHeight, grow: (px: number) => { cardHeight += px; resize?.() } }
}

beforeEach(() => {
  cardHeight = 100
  visible = true
  setShowScrollDown.mockClear()
  vi.stubGlobal('ResizeObserver', FakeResizeObserver)
  vi.spyOn(HTMLElement.prototype, 'offsetParent', 'get').mockImplementation(() => (visible ? document.body : null))
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
    return this.dataset.testid === 'card' ? cardHeight : 0
  })
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); resize = null })

describe('a run card tells the chat when its report arrives', () => {
  it('announces a change of height, and never scrolls or sends a scroll event', () => {
    const { scroller, events, grow } = setup({ scrollTop: 1000 })
    grow(2000)
    expect(events).toEqual(['resized'])
    expect(scroller.scrollTop).toBe(1000)
  })

  it('stays quiet while the chat is hidden behind another pane', () => {
    const { events, grow } = setup()
    visible = false
    grow(-100)   // the hidden card lays out at zero
    expect(events).toEqual([])
  })
})

describe('the chat follows the cards it was told about', () => {
  it('shows the scroll-down arrow when a report lands below the view', () => {
    const { grow } = setup({ scrollTop: 0 })
    grow(2000)
    expect(setShowScrollDown).toHaveBeenLastCalledWith(true)
  })

  it('does not move the view when it is not pinned', () => {
    const { scroller, grow } = setup({ scrollTop: 500 })
    grow(2000)
    expect(scroller.scrollTop).toBe(500)
  })

  it('keeps a just-opened conversation at its newest message while reports load', () => {
    const { scroller, grow } = setup({ scrollTop: 2300, scrollHeight: 5000 })
    pin.arm()()
    grow(2000)
    expect(scroller.scrollTop).toBe(5000)
    expect(setShowScrollDown).toHaveBeenLastCalledWith(false)
  })

  it('says whether it holds the view', () => {
    const { scroller } = setup({ scrollTop: 2300, scrollHeight: 5000 })
    const pinToNewest = pin.arm()
    expect(pin.held()).toBe(false)
    pinToNewest()
    expect(pin.held()).toBe(true)
    fireEvent.wheel(scroller)
    expect(pin.held()).toBe(false)
  })

  it.each(['wheel', 'touchStart', 'pointerDown', 'keyDown'] as const)('lets go once the reader takes over (%s)', (input) => {
    const { scroller, grow } = setup({ scrollTop: 2300, scrollHeight: 5000 })
    pin.arm()()
    fireEvent[input](scroller)
    grow(2000)
    expect(scroller.scrollTop).toBe(2300)
  })

  it('stays pinned through its own scrolls to the bottom', () => {
    const { scroller, grow, setScrollHeight } = setup({ scrollTop: 4300, scrollHeight: 5000 })
    pin.arm()()
    setScrollHeight(7000)
    grow(2000)
    scroller.dispatchEvent(new Event('scroll'))   // the pin's own scroll, landing at the bottom
    setScrollHeight(9000)
    grow(2000)
    expect(scroller.scrollTop).toBe(9000)
  })

  it('stays pinned when its own scroll event arrives after another card grew', () => {
    const { scroller, grow, setScrollHeight } = setup({ scrollTop: 4300, scrollHeight: 5000 })
    pin.arm()()
    setScrollHeight(7000)
    grow(2000)                                     // the pin scrolls to 7000
    setScrollHeight(9000)                          // a second card grows first...
    scroller.dispatchEvent(new Event('scroll'))    // ...then the pin's scroll event lands
    grow(2000)
    expect(scroller.scrollTop).toBe(9000)
  })

  it('lets go when something else scrolls away from the bottom (find in page, a screen reader)', () => {
    const { scroller, grow } = setup({ scrollTop: 4300, scrollHeight: 5000 })
    pin.arm()()
    scroller.scrollTop = 1200
    scroller.dispatchEvent(new Event('scroll'))
    grow(2000)
    expect(scroller.scrollTop).toBe(1200)
  })

  it('does not pin if the reader took over between arming and pinning', () => {
    const { scroller, grow } = setup({ scrollTop: 2300, scrollHeight: 5000 })
    const pinToNewest = pin.arm()
    fireEvent.wheel(scroller)
    pinToNewest()
    grow(2000)
    expect(scroller.scrollTop).toBe(2300)
  })

  it('does not pin after a release in between (another conversation opened)', () => {
    const { scroller, grow } = setup({ scrollTop: 2300, scrollHeight: 5000 })
    const pinToNewest = pin.arm()
    pin.release()
    pinToNewest()
    grow(2000)
    expect(scroller.scrollTop).toBe(2300)
  })

  it('does not pin a hidden chat', () => {
    const { scroller } = setup({ scrollTop: 2300, scrollHeight: 5000 })
    pin.arm()()
    visible = false
    scroller.dispatchEvent(new Event(CHAT_CONTENT_RESIZED))
    expect(scroller.scrollTop).toBe(2300)
  })
})
