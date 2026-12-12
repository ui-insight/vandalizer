import { afterEach, describe, expect, it, vi } from 'vitest'
import { RELOAD_KEY, deployedBuild, entryScript, installStaleBuildReload, reloadIfNewBuild } from './staleBuild'

const BASE = 'https://vandalizer.example.edu'
const OLD = `${BASE}/assets/index-OLD.js`
const NEW = `${BASE}/assets/index-NEW.js`

function memoryStorage(initial: Record<string, string> = {}) {
  const data = { ...initial }
  return { getItem: (k: string) => data[k] ?? null, setItem: (k: string, v: string) => { data[k] = v }, data }
}

/** The server's page, as Vite builds it. */
const page = (entry: string) => () => Promise.resolve(new Response(
  `<!doctype html><html><head><script type="module" crossorigin src="${entry}"></script></head><body><div id="root"></div></body></html>`,
  { status: 200, headers: { 'content-type': 'text/html' } },
))
const offline = () => Promise.reject(new TypeError('Failed to fetch'))

// Support ticket: after a redeploy, an open tab's settings button opened an
// error page because the page's old code file was gone.
describe('reloading for a new build', () => {
  it('reloads once when the server has a new build', async () => {
    const storage = memoryStorage()
    const reload = vi.fn()
    expect(await reloadIfNewBuild({ storage, reload, running: OLD, fetchPage: page('/assets/index-NEW.js'), base: BASE })).toBe(true)
    expect(reload).toHaveBeenCalledTimes(1)
    expect(JSON.parse(storage.data[RELOAD_KEY])).toEqual([NEW])
  })

  it('does not reload when the build is the same: a network hiccup or a file genuinely missing', async () => {
    const reload = vi.fn()
    expect(await reloadIfNewBuild({ storage: memoryStorage(), reload, running: OLD, fetchPage: page('/assets/index-OLD.js'), base: BASE })).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })

  it('does not reload when offline, which would land on the browser\'s offline page', async () => {
    const reload = vi.fn()
    expect(await reloadIfNewBuild({ storage: memoryStorage(), reload, running: OLD, fetchPage: offline, base: BASE })).toBe(false)
    expect(await reloadIfNewBuild({ storage: memoryStorage(), reload, running: OLD, fetchPage: () => Promise.resolve(new Response('', { status: 502 })), base: BASE })).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })

  it('does not reload twice for the same new build (a cache served the old page again)', async () => {
    const storage = memoryStorage({ [RELOAD_KEY]: JSON.stringify([NEW]) })
    const reload = vi.fn()
    expect(await reloadIfNewBuild({ storage, reload, running: OLD, fetchPage: page('/assets/index-NEW.js'), base: BASE })).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })

  it('reloads again for a later deploy', async () => {
    const storage = memoryStorage({ [RELOAD_KEY]: JSON.stringify([NEW]) })
    const reload = vi.fn()
    expect(await reloadIfNewBuild({ storage, reload, running: NEW, fetchPage: page('/assets/index-NEWER.js'), base: BASE })).toBe(true)
  })

  it('does not reload when it cannot tell which build is running (the dev server)', async () => {
    const reload = vi.fn()
    expect(await reloadIfNewBuild({ storage: memoryStorage(), reload, running: null, fetchPage: page('/assets/index-NEW.js'), base: BASE })).toBe(false)
  })

  it('does not reload when the browser blocks session storage', async () => {
    const reload = vi.fn()
    const blocked = { getItem: () => { throw new Error('denied') }, setItem: () => {} }
    expect(await reloadIfNewBuild({ storage: blocked, reload, running: OLD, fetchPage: page('/assets/index-NEW.js'), base: BASE })).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })
})

describe('reading a page\'s build', () => {
  it('takes the entry script, whatever order its attributes come in', async () => {
    expect(await deployedBuild(page('/assets/index-NEW.js'), BASE)).toBe(NEW)
    const reordered = () => Promise.resolve(new Response('<script src="/assets/index-X.js" crossorigin type="module"></script>'))
    expect(await deployedBuild(reordered, BASE)).toBe(`${BASE}/assets/index-X.js`)
  })

  it('reads this tab\'s own build from its document', () => {
    const doc = new DOMParser().parseFromString('<script type="module" crossorigin src="/assets/index-OLD.js"></script>', 'text/html')
    expect(entryScript(doc, BASE)).toBe(OLD)
  })
})

describe('the app listens for Vite\'s failed page load', () => {
  let uninstall = () => {}
  afterEach(() => { uninstall(); window.sessionStorage.clear(); document.head.querySelectorAll('script[data-test]').forEach(s => s.remove()) })

  function running(entry: string) {
    const script = Object.assign(document.createElement('script'), { type: 'module', src: entry })
    script.setAttribute('data-test', '')
    document.head.append(script)
  }

  it('checks the server once for several failed files, reloads for a new build, and leaves the error alone', async () => {
    running('/assets/index-OLD.js')
    const reload = vi.fn()
    const fetchPage = vi.fn(page('/assets/index-NEW.js'))
    uninstall = installStaleBuildReload(reload, fetchPage)
    const first = new Event('vite:preloadError', { cancelable: true })
    window.dispatchEvent(first)
    window.dispatchEvent(new Event('vite:preloadError', { cancelable: true }))
    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1))
    expect(fetchPage).toHaveBeenCalledTimes(1)
    expect(first.defaultPrevented).toBe(false)
  })

  it('does not reload when the server still has this build', async () => {
    running('/assets/index-OLD.js')
    const reload = vi.fn()
    const fetchPage = vi.fn(page('/assets/index-OLD.js'))
    uninstall = installStaleBuildReload(reload, fetchPage)
    window.dispatchEvent(new Event('vite:preloadError', { cancelable: true }))
    await vi.waitFor(() => expect(fetchPage).toHaveBeenCalled())
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(reload).not.toHaveBeenCalled()
  })
})
