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

/** The element at the top edge of the visible area, and where it sits. */
function readAnchor(scroller: HTMLElement): Anchor | null {
  const box = scroller.getBoundingClientRect()
  const node = document.elementFromPoint(box.left + box.width / 2, box.top + 1)
  if (!node || node === scroller || !scroller.contains(node)) return null
  return { node, top: node.getBoundingClientRect().top }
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
 * This does the anchoring for the card. It remembers the element at the top
 * of the visible area; when the card resizes and that element has moved, the
 * scroll position moves with it. So a report loading above what the reader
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
      anchor = readAnchor(scroller)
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
