/**
 * Reload once when a page's code is missing because the site was redeployed.
 *
 * Pages load their code the first time someone opens them, from files named
 * for the build. A deploy replaces those files, so a tab opened before it asks
 * for files that no longer exist the first time it opens another page, and
 * the app showed "Something went wrong" (support ticket: the chat's settings
 * button opened an error page). Vite reports the failed load as
 * `vite:preloadError`; reloading fetches the new build and opens the page the
 * reader asked for, since the address already changed.
 *
 * A failed load is not always a deploy: the network can drop, or the reader
 * can be offline, and a reload then lands on the browser's offline page. So
 * the app first asks the server for its current page and reloads only if that
 * names a different build than the one this tab is running. If it can't tell
 * (offline, an error), it doesn't reload, and the error shows as before.
 *
 * At most one reload per new build per tab: if a cache hands the reload the
 * old page again, the next failure doesn't reload a second time. The error
 * event is left alone, so whenever the app doesn't reload, it behaves as it
 * did before.
 */
export const RELOAD_KEY = 'vandalizer:stale-build-reloads'
const MAX_REMEMBERED = 20

type Store = Pick<Storage, 'getItem' | 'setItem'>

/** The build a page runs: its entry script, whose name has the build's hash. */
export function entryScript(doc: Document, base: string): string | null {
  const src = doc.querySelector<HTMLScriptElement>('script[type="module"][src]')?.getAttribute('src')
  return src ? new URL(src, base).href : null
}

/** The build the server has now, from a fresh copy of its page; null if it can't tell. */
export async function deployedBuild(fetchPage: () => Promise<Response>, base: string): Promise<string | null> {
  try {
    const response = await fetchPage()
    if (!response.ok) return null
    return entryScript(new DOMParser().parseFromString(await response.text(), 'text/html'), base)
  } catch {
    return null
  }
}

export async function reloadIfNewBuild({ storage, reload, running, fetchPage, base }: {
  storage: Store
  reload: () => void
  /** The build this tab is running. */
  running: string | null
  fetchPage: () => Promise<Response>
  base: string
}): Promise<boolean> {
  if (!running) return false
  const deployed = await deployedBuild(fetchPage, base)
  if (!deployed || deployed === running) return false
  try {
    const done: string[] = JSON.parse(storage.getItem(RELOAD_KEY) || '[]')
    if (done.includes(deployed)) return false
    storage.setItem(RELOAD_KEY, JSON.stringify([...done, deployed].slice(-MAX_REMEMBERED)))
  } catch {
    // No session storage (blocked by the browser): without a guard a reload
    // could repeat, so show the error instead.
    return false
  }
  reload()
  return true
}

/** Returns the function that removes the listener again. */
export function installStaleBuildReload(
  reload: () => void = () => window.location.reload(),
  fetchPage: () => Promise<Response> = () => fetch('/', { cache: 'no-store', credentials: 'same-origin' }),
): () => void {
  let checking = false
  const onPreloadError = () => {
    // One page can fail several files at once: one check is enough.
    if (checking) return
    checking = true
    void reloadIfNewBuild({
      storage: window.sessionStorage,
      reload,
      running: entryScript(document, window.location.origin),
      fetchPage,
      base: window.location.origin,
    }).finally(() => { checking = false })
  }
  window.addEventListener('vite:preloadError', onPreloadError)
  return () => window.removeEventListener('vite:preloadError', onPreloadError)
}
