import { useEffect, useRef, type RefObject } from 'react'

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

/** The chat's hold on its newest message after opening a conversation. */
export interface NewestPin {
  /** Call when the jump to the newest message is scheduled. Returns the
   *  function that pins, which does nothing if the reader took over (or the
   *  pin was released) in between. */
  arm(): () => void
  /** The reader took over, sent a message or switched conversation. */
  release(): void
  /** Whether the view is pinned to the newest message now. */
  held(): boolean
}

/**
 * The chat's side: follow the cards' resizes in its scroll region.
 *
 * After the chat jumps to the newest message of a conversation it just
 * opened, it pins there: a card's growth (an earlier run's report loading
 * above) keeps the view at the newest message. The reader scrolling, clicking,
 * tapping or typing in the conversation releases the pin, and so does any
 * scroll that leaves the bottom (find in page, a screen reader, keys pressed
 * outside the region). The pin's own scrolls don't count, even when another
 * card has grown by the time their scroll event arrives.
 * Unpinned, a resize only re-checks the scroll-down arrow, like any other
 * incoming content.
 */
export function useFollowCardResizes(
  scrollRef: RefObject<HTMLElement | null>,
  setShowScrollDown: (show: boolean) => void,
): NewestPin {
  const pinned = useRef(false)
  const generation = useRef(0)
  // Where the pin last put the view. Its scroll event arrives a frame later,
  // when another card may already have grown: still the pin's own scroll.
  const ownTop = useRef<number | null>(null)
  const pin = useRef<NewestPin>({
    arm() {
      const armedAt = generation.current
      return () => {
        if (generation.current !== armedAt) return
        pinned.current = true
        ownTop.current = scrollRef.current?.scrollTop ?? null
      }
    },
    release() {
      pinned.current = false
      generation.current += 1
    },
    held() {
      return pinned.current
    },
  })
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const { release } = pin.current
    const fromBottom = () => el.scrollHeight - el.scrollTop - el.clientHeight
    const onResized = () => {
      if (pinned.current && el.offsetParent !== null) {
        el.scrollTop = el.scrollHeight
        ownTop.current = el.scrollTop
        setShowScrollDown(false)
        return
      }
      setShowScrollDown(fromBottom() > 80)
    }
    const onScroll = () => { if (pinned.current && el.scrollTop !== ownTop.current && fromBottom() > 80) release() }
    el.addEventListener(CHAT_CONTENT_RESIZED, onResized)
    el.addEventListener('scroll', onScroll, { passive: true })
    for (const type of READER_INPUT) el.addEventListener(type, release, { capture: true, passive: true })
    return () => {
      el.removeEventListener(CHAT_CONTENT_RESIZED, onResized)
      el.removeEventListener('scroll', onScroll)
      for (const type of READER_INPUT) el.removeEventListener(type, release, { capture: true })
    }
  }, [scrollRef, setShowScrollDown])
  return pin.current
}

const READER_INPUT = ['wheel', 'touchstart', 'pointerdown', 'keydown'] as const
