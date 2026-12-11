import { useEffect, useRef, type MutableRefObject, type RefObject } from 'react'

/** Sent to the chat's scroll region when a card in it resized on its own, so
 *  the chat can keep a just-opened conversation at its newest message and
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

/**
 * Tell the chat when this card changes height after it rendered.
 *
 * A workflow run card fetches its status after it mounts and then renders the
 * run's whole report, which can be thousands of pixels. The chat sees none of
 * that through its own state (messages and streaming), so the card reports
 * it. The card never scrolls anything itself.
 */
export function useAnnounceResize(ref: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let height = el.offsetHeight
    const observer = new ResizeObserver(() => {
      // A hidden chat (a source or editor pane open in its place) lays the
      // card out at zero: not a change worth reporting.
      if (el.offsetParent === null || el.offsetHeight === height) return
      height = el.offsetHeight
      scrollParent(el)?.dispatchEvent(new Event(CHAT_CONTENT_RESIZED))
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [ref])
}

/**
 * The chat's side: follow the cards' resizes in its scroll region.
 *
 * Returns the "pinned to newest" flag. The chat sets it after jumping to the
 * newest message of a conversation it just opened; while it is set, a card's
 * growth (an earlier run's report loading above) keeps the view at the
 * newest message. The reader scrolling, clicking, tapping or typing in the
 * conversation clears it, and so should the chat when the reader sends a
 * message or switches conversation. Unpinned, a resize only re-checks the
 * scroll-down arrow, like any other incoming content.
 */
export function useFollowCardResizes(
  scrollRef: RefObject<HTMLElement | null>,
  setShowScrollDown: (show: boolean) => void,
): MutableRefObject<boolean> {
  const pinned = useRef(false)
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const onResized = () => {
      if (pinned.current && el.offsetParent !== null) {
        el.scrollTop = el.scrollHeight
        setShowScrollDown(false)
        return
      }
      setShowScrollDown(el.scrollHeight - el.scrollTop - el.clientHeight > 80)
    }
    const unpin = () => { pinned.current = false }
    el.addEventListener(CHAT_CONTENT_RESIZED, onResized)
    for (const type of READER_INPUT) el.addEventListener(type, unpin, { capture: true, passive: true })
    return () => {
      el.removeEventListener(CHAT_CONTENT_RESIZED, onResized)
      for (const type of READER_INPUT) el.removeEventListener(type, unpin, { capture: true })
    }
  }, [scrollRef, setShowScrollDown])
  return pinned
}

const READER_INPUT = ['wheel', 'touchstart', 'pointerdown', 'keydown'] as const
