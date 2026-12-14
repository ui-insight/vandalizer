declare global {
  interface Window {
    __VANDALIZER_RA_QA_TRACE__?: boolean
  }
}

/** Metadata-only lifecycle tracing for the isolated forced-browser QA runner. */
export function chatQaTrace(event: string, details: Record<string, unknown> = {}) {
  if (typeof window === 'undefined' || !window.__VANDALIZER_RA_QA_TRACE__) return
  console.debug(`[RA-QA-CHAT] ${event} ${JSON.stringify(details)}`)
}
