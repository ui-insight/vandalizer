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
 * One reload per RELOAD_WINDOW_MS per tab: if the new build can't load the
 * page either (the server is down, a file is genuinely missing), the error
 * shows as before rather than reloading forever. The error itself is left
 * alone, so the app behaves as it did whenever it doesn't reload.
 */
export const RELOAD_KEY = 'vandalizer:stale-build-reload'
export const RELOAD_WINDOW_MS = 10_000

export function reloadForNewBuild(
  storage: Pick<Storage, 'getItem' | 'setItem'>,
  reload: () => void,
  now: number = Date.now(),
): boolean {
  try {
    const last = Number(storage.getItem(RELOAD_KEY) || 0)
    if (now - last < RELOAD_WINDOW_MS) return false
    storage.setItem(RELOAD_KEY, String(now))
  } catch {
    // No session storage (blocked by the browser): without a guard a reload
    // could repeat, so show the error instead.
    return false
  }
  reload()
  return true
}

export function installStaleBuildReload() {
  window.addEventListener('vite:preloadError', () => {
    reloadForNewBuild(window.sessionStorage, () => window.location.reload())
  })
}
