import { afterEach, describe, expect, it, vi } from 'vitest'
import { RELOAD_KEY, installStaleBuildReload, missingFileKey, reloadForNewBuild } from './staleBuild'

function memoryStorage(initial: Record<string, string> = {}) {
  const data = { ...initial }
  return { getItem: (k: string) => data[k] ?? null, setItem: (k: string, v: string) => { data[k] = v }, data }
}

const CHROME_ERROR = new TypeError('Failed to fetch dynamically imported module: https://vandalizer-dev.example.edu/assets/Assistant-nOemBeYv.js')

// Support ticket: after a redeploy, an open tab's settings button opened an
// error page because the page's old code file was gone.
describe('reloading for a new build', () => {
  const opened = { pathname: '/assistant', workingPath: '/' }

  it('reloads once when the page just opened has lost its code', () => {
    const storage = memoryStorage()
    const reload = vi.fn()
    expect(reloadForNewBuild({ storage, reload, key: 'a.js', ...opened })).toBe(true)
    expect(reload).toHaveBeenCalledTimes(1)
    expect(JSON.parse(storage.data[RELOAD_KEY])).toEqual(['a.js'])
  })

  it('does not reload again for the same missing file, however much later', () => {
    const storage = memoryStorage({ [RELOAD_KEY]: JSON.stringify(['a.js']) })
    const reload = vi.fn()
    expect(reloadForNewBuild({ storage, reload, key: 'a.js', ...opened })).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })

  it('reloads for a later deploy, whose files have new names', () => {
    const storage = memoryStorage({ [RELOAD_KEY]: JSON.stringify(['a.js']) })
    const reload = vi.fn()
    expect(reloadForNewBuild({ storage, reload, key: 'b.js', ...opened })).toBe(true)
  })

  it('reloads when the tab was opened straight at the page', () => {
    const reload = vi.fn()
    expect(reloadForNewBuild({ storage: memoryStorage(), reload, key: 'a.js', pathname: '/assistant', workingPath: null })).toBe(true)
  })

  it('leaves the page being worked on alone: a reload would lose unsaved work', () => {
    // An Admin tab's lazy code fails while the admin edits settings on /admin.
    const reload = vi.fn()
    expect(reloadForNewBuild({ storage: memoryStorage(), reload, key: 'a.js', pathname: '/admin', workingPath: '/admin' })).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })

  it('does not reload when the browser blocks session storage', () => {
    const reload = vi.fn()
    const blocked = { getItem: () => { throw new Error('denied') }, setItem: () => {} }
    expect(reloadForNewBuild({ storage: blocked, reload, key: 'a.js', ...opened })).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })
})

describe('naming the missing file', () => {
  it('takes the file from the browser\'s error', () => {
    expect(missingFileKey(CHROME_ERROR, '/assistant')).toBe('https://vandalizer-dev.example.edu/assets/Assistant-nOemBeYv.js')
    expect(missingFileKey(new Error('Unable to preload CSS for /assets/Docs-abc.css'), '/docs')).toBe('/assets/Docs-abc.css')
  })

  it('falls back to the page in the running build when the error names no file (Safari)', () => {
    const safari = new TypeError('Importing a module script failed.')
    expect(missingFileKey(safari, '/assistant', '/assets/index-A.js')).toBe('page:/assistant@/assets/index-A.js')
    // The next deploy runs another build, so the same page gets its own reload.
    expect(missingFileKey(safari, '/assistant', '/assets/index-B.js')).not.toBe(missingFileKey(safari, '/assistant', '/assets/index-A.js'))
  })

  it('reads the running build from the entry script', () => {
    const script = Object.assign(document.createElement('script'), { type: 'module', src: '/assets/index-Abc123.js' })
    document.head.append(script)
    try {
      expect(missingFileKey(new TypeError('Importing a module script failed.'), '/docs')).toBe(`page:/docs@${script.src}`)
    } finally { script.remove() }
  })
})

describe('the app listens for Vite\'s failed page load', () => {
  let uninstall = () => {}
  afterEach(() => { uninstall(); window.sessionStorage.clear(); window.history.replaceState({}, '', '/') })

  function preloadError() {
    const event = Object.assign(new Event('vite:preloadError', { cancelable: true }), { payload: CHROME_ERROR })
    window.dispatchEvent(event)
    return event
  }

  it('reloads after a click opened another page, and leaves the error alone', () => {
    const reload = vi.fn()
    uninstall = installStaleBuildReload(reload)
    window.history.replaceState({}, '', '/workspace')
    window.dispatchEvent(new Event('pointerdown'))       // the settings button
    window.history.pushState({}, '', '/assistant')
    const event = preloadError()
    expect(reload).toHaveBeenCalledTimes(1)
    expect(event.defaultPrevented).toBe(false)
  })

  it('does not reload for a lazy piece of the page being worked on', () => {
    const reload = vi.fn()
    uninstall = installStaleBuildReload(reload)
    window.history.replaceState({}, '', '/admin')
    window.dispatchEvent(new KeyboardEvent('keydown'))   // editing a setting
    preloadError()
    expect(reload).not.toHaveBeenCalled()
  })
})
