import { afterEach, describe, expect, it, vi } from 'vitest'

const init = vi.fn()

vi.mock('@sentry/react', () => ({
  init: (...args: unknown[]) => init(...args),
  browserTracingIntegration: () => ({ name: 'BrowserTracing' }),
}))

describe('initSentry', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
    init.mockReset()
  })

  it('does not collect user info, so Sentry never infers IP addresses', async () => {
    vi.stubEnv('VITE_SENTRY_DSN', 'https://key@example.invalid/1')
    const { initSentry } = await import('./sentry')
    initSentry()
    expect(init).toHaveBeenCalledTimes(1)
    expect(init.mock.calls[0][0].dataCollection).toEqual({ userInfo: false })
  })
})
