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
 * Two limits:
 * - Only right after moving to another page. A lazy piece inside the page
 *   being worked on (an Admin tab, the document viewer) fails the same way,
 *   but a reload there would throw away unsaved work, so its error shows as
 *   before.
 * - Once per missing file per tab. If the new build can't load it either
 *   (the server is down, a file is genuinely missing), the error shows
 *   instead of reloading again. A later deploy names its files anew, so it
 *   gets its own reload. When the browser's error doesn't name the file
 *   (Safari), the page's address stands in for it.
 */
export const RELOAD_KEY = 'vandalizer:stale-build-reloads'
const MAX_REMEMBERED = 20

type Store = Pick<Storage, 'getItem' | 'setItem'>

/** The build this tab is running: its entry script, whose name has the build's hash. */
function currentBuild(): string {
  return document.querySelector<HTMLScriptElement>('script[type="module"][src]')?.src ?? ''
}

/** What failed to load: the file's address when the error names one, else
 *  the page in this build, so the next deploy gets its own reload. */
export function missingFileKey(error: unknown, pathname: string, build: string = currentBuild()): string {
  const message = error instanceof Error ? error.message : String(error ?? '')
  const file = message.match(/(?:https?:\/\/[^\s'"]+|\/assets\/[^\s'"]+)/)
  return file ? file[0] : `page:${pathname}@${build}`
}

export function reloadForNewBuild({ storage, reload, key, pathname, workingPath }: {
  storage: Store
  reload: () => void
  key: string
  /** Where the app is now. */
  pathname: string
  /** Where the reader last clicked or typed: the page they were working on. */
  workingPath: string | null
}): boolean {
  if (workingPath !== null && workingPath === pathname) return false
  try {
    const done: string[] = JSON.parse(storage.getItem(RELOAD_KEY) || '[]')
    if (done.includes(key)) return false
    storage.setItem(RELOAD_KEY, JSON.stringify([...done, key].slice(-MAX_REMEMBERED)))
  } catch {
    // No session storage (blocked by the browser): without a guard a reload
    // could repeat, so show the error instead.
    return false
  }
  reload()
  return true
}

/** Returns the function that removes the listeners again. */
export function installStaleBuildReload(reload: () => void = () => window.location.reload()): () => void {
  let workingPath: string | null = null
  const working = () => { workingPath = window.location.pathname }
  const onPreloadError = (event: Event) => {
    const pathname = window.location.pathname
    reloadForNewBuild({
      storage: window.sessionStorage,
      reload,
      key: missingFileKey((event as Event & { payload?: unknown }).payload, pathname),
      pathname,
      workingPath,
    })
  }
  window.addEventListener('pointerdown', working, true)
  window.addEventListener('keydown', working, true)
  window.addEventListener('vite:preloadError', onPreloadError)
  return () => {
    window.removeEventListener('pointerdown', working, true)
    window.removeEventListener('keydown', working, true)
    window.removeEventListener('vite:preloadError', onPreloadError)
  }
}
