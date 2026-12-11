import { afterEach, describe, expect, it, vi } from 'vitest'
import { RELOAD_KEY, RELOAD_WINDOW_MS, installStaleBuildReload, reloadForNewBuild } from './staleBuild'

function memoryStorage(initial: Record<string, string> = {}) {
  const data = { ...initial }
  return { getItem: (k: string) => data[k] ?? null, setItem: (k: string, v: string) => { data[k] = v }, data }
}

// Support ticket: after a redeploy, an open tab's settings button opened an
// error page because the page's old code file was gone.
describe('reloading for a new build', () => {
  it('reloads once when a page\'s code is missing', () => {
    const storage = memoryStorage()
    const reload = vi.fn()
    expect(reloadForNewBuild(storage, reload, 50_000)).toBe(true)
    expect(reload).toHaveBeenCalledTimes(1)
    expect(storage.data[RELOAD_KEY]).toBe('50000')
  })

  it('does not reload again straight after reloading, so an outage shows its error', () => {
    const storage = memoryStorage({ [RELOAD_KEY]: '50000' })
    const reload = vi.fn()
    expect(reloadForNewBuild(storage, reload, 50_000 + RELOAD_WINDOW_MS - 1)).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })

  it('reloads for a later deploy', () => {
    const storage = memoryStorage({ [RELOAD_KEY]: '50000' })
    const reload = vi.fn()
    expect(reloadForNewBuild(storage, reload, 50_000 + RELOAD_WINDOW_MS)).toBe(true)
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('does not reload when the browser blocks session storage', () => {
    const reload = vi.fn()
    const blocked = { getItem: () => { throw new Error('denied') }, setItem: () => {} }
    expect(reloadForNewBuild(blocked, reload)).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })
})

describe('the app listens for Vite\'s failed page load', () => {
  afterEach(() => { vi.restoreAllMocks(); window.sessionStorage.clear() })

  it('reloads on vite:preloadError and leaves the error alone', () => {
    const reload = vi.fn()
    vi.spyOn(window, 'location', 'get').mockReturnValue({ ...window.location, reload } as Location)
    installStaleBuildReload()
    const event = new Event('vite:preloadError', { cancelable: true })
    window.dispatchEvent(event)
    expect(reload).toHaveBeenCalledTimes(1)
    expect(event.defaultPrevented).toBe(false)
  })
})
