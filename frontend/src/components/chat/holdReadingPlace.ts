import { useEffect, type RefObject } from 'react'

/** How long after the reader clicks or types in a card its growth is theirs. */
const OWN_ACTION_MS = 1000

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
 * When the card's top is above the visible area, the scroll position moves by
 * the same amount as the card, so what the reader sees below it stays put. A
 * card whose top the reader can see grows in place, and so does one the
 * reader just clicked or typed in (opening its step results, saving it as a
 * page): that growth is theirs and they are looking at it. Either way the
 * scroll region gets a scroll event, so the chat re-checks whether to show
 * its "new content below" arrow.
 */
export function useHoldReadingPlace(ref: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let height = el.offsetHeight
    let ownActionAt = -Infinity
    const markOwnAction = () => { ownActionAt = performance.now() }
    el.addEventListener('pointerdown', markOwnAction, true)
    el.addEventListener('keydown', markOwnAction, true)
    const observer = new ResizeObserver(() => {
      const next = el.offsetHeight
      const delta = next - height
      height = next
      if (!delta) return
      const scroller = scrollParent(el)
      if (!scroller) return
      const ownAction = performance.now() - ownActionAt < OWN_ACTION_MS
      if (!ownAction && el.getBoundingClientRect().top < scroller.getBoundingClientRect().top) {
        scroller.scrollTop += delta
      }
      scroller.dispatchEvent(new Event('scroll'))
    })
    observer.observe(el)
    return () => {
      observer.disconnect()
      el.removeEventListener('pointerdown', markOwnAction, true)
      el.removeEventListener('keydown', markOwnAction, true)
    }
  }, [ref])
}
