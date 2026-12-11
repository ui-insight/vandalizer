import { useEffect, type RefObject } from 'react'

/** Sent to the chat's scroll region when a card resized, so the chat can
 *  re-check its "new content below" arrow. Not a `scroll` event: open
 *  popovers (citations) close on any scroll. */
export const CHAT_CONTENT_RESIZED = 'chatcontentresized'

/** The nearest ancestor that scrolls vertically: the chat's message list. */
function scrollParent(el: HTMLElement): HTMLElement | null {
  let node = el.parentElement
  while (node && node !== document.body) {
    const { overflowY } = getComputedStyle(node)
    if (overflowY === 'auto' || overflowY === 'scroll') return node
    node = node.parentElement
  }
  return null
}

interface Anchor { node: Element; top: number }

/**
 * The element the reader's view starts at, for holding a card's growth.
 *
 * Walks down from the scroll region: at each level, the first child that
 * reaches the top edge of the view (so a gap between two messages resolves
 * to the message below it). It stops at the first such element that does not
 * contain the card. That is the shallowest element whose position the card's
 * growth can move: a message's container, a sibling after the card, or a
 * section of the card itself. Shallow elements outlive a streamed reply's
 * re-rendered paragraphs. Overlays (an absolute or fixed popover, menu or
 * toast) and anything not laid out are skipped, so an open popover is never
 * the anchor.
 */
function readAnchor(scroller: HTMLElement, card: HTMLElement): Anchor | null {
  const edge = scroller.getBoundingClientRect().top
  let parent: Element = scroller
  for (;;) {
    let hit: Element | null = null
    for (const child of Array.from(parent.children)) {
      const box = child.getBoundingClientRect()
      if (box.bottom <= edge || (box.width === 0 && box.height === 0)) continue
      const { position } = getComputedStyle(child)
      if (position === 'absolute' || position === 'fixed') continue
      hit = child
      break
    }
    if (!hit) return null
    if (!hit.contains(card)) return { node: hit, top: hit.getBoundingClientRect().top }
    parent = hit
  }
}

/**
 * Keep the reader in place when a chat card changes height on its own.
 *
 * A workflow run card fetches its status after it mounts and then renders the
 * run's whole report, which can be thousands of pixels. The chat's scroll
 * region turns browser scroll anchoring off (it replaces markdown nodes on
 * every streamed delta), so nothing else holds the view: reopening a
 * conversation jumps to its newest message, then every older report that
 * loads pushes that message down and the reader lands mid-report.
 *
 * This does the anchoring for the card. It remembers the element the view
 * starts at (readAnchor); when the card resizes and that element has moved,
 * the scroll position moves with it. So a report loading above what the reader
 * sees doesn't move it, and a report appearing below the line they are
 * reading (the card's own status line, or a section they just opened) grows
 * in place. Then the chat is told to re-check its scroll-down arrow.
 */
export function useHoldReadingPlace(ref: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const scroller = scrollParent(el)
    if (!scroller) return
    // A hidden chat (a source or editor pane open in its place) lays out at
    // zero size: nothing there to anchor, and its own restore handles return.
    const hidden = () => scroller.offsetParent === null || el.offsetParent === null
    let anchor: Anchor | null = null
    let height = el.offsetHeight
    const remember = () => {
      if (hidden()) return
      anchor = readAnchor(scroller, el)
      height = el.offsetHeight
    }
    // The reader scrolled. But a scroll event can land after the card grew
    // and before the observer reports it (another card's correction fires
    // one): reading the anchor then would take the grown layout as the
    // starting point and the growth would never be corrected.
    const onScroll = () => { if (el.offsetHeight === height) remember() }
    remember()
    scroller.addEventListener('scroll', onScroll, { passive: true })
    const observer = new ResizeObserver(() => {
      if (hidden()) return
      if (anchor && anchor.node.isConnected) {
        const moved = anchor.node.getBoundingClientRect().top - anchor.top
        if (moved) scroller.scrollTop += moved
      }
      remember()
      scroller.dispatchEvent(new Event(CHAT_CONTENT_RESIZED))
    })
    observer.observe(el)
    return () => {
      observer.disconnect()
      scroller.removeEventListener('scroll', onScroll)
    }
  }, [ref])
}
