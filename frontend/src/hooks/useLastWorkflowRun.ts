import { useCallback, useEffect, useState } from 'react'
import { getWorkflowHistory, getWorkflowStatus, type RunHistoryEntry } from '../api/workflows'
import type { WorkflowSourcing, WorkflowStatus } from '../types/workflow'

/** How often, and for how long, the hook asks again while a run's sources
 *  are still being traced (a trace has a ten-minute budget). */
const SOURCING_POLL_MS = 2000
const SOURCING_MAX_POLLS = 300
/** A run whose record has no sourcing yet may be about to queue it. */
const SOURCING_GRACE_POLLS = 3

/** Read persisted history on every editor mount, including after a refresh.
 *  The run's sourcing (where each statement came from) is traced after the
 *  run completes, so it is followed until it has landed. */
export function useLastWorkflowRun(workflowId: string | null, shareToken?: string) {
  const [lastRun, setLastRun] = useState<RunHistoryEntry | null>(null)
  const [status, setStatus] = useState<WorkflowStatus | null>(null)
  const [sourcing, setSourcing] = useState<WorkflowSourcing | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const retry = useCallback(() => setAttempt(n => n + 1), [])
  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | null = null
    setLastRun(null); setStatus(null); setSourcing(null); setError(null)
    if (!workflowId) return
    void (async () => {
      try {
        const { runs } = await getWorkflowHistory(workflowId, 1)
        if (cancelled) return
        const latest = runs.find(run => run.session_id) ?? null
        setLastRun(latest)
        if (!latest?.session_id) return
        const sessionId = latest.session_id
        // A missing preview must not hide the action to reopen the saved run.
        const detail = await getWorkflowStatus(sessionId, shareToken)
        if (cancelled) return
        setStatus(detail)
        setSourcing(detail.sourcing ?? null)
        let polls = 0
        const follow = (s: WorkflowSourcing | null | undefined) => {
          const waiting = s ? s.status === 'pending' || s.status === 'running' : polls < SOURCING_GRACE_POLLS
          if (cancelled || !waiting || polls++ >= SOURCING_MAX_POLLS) return
          timer = setTimeout(async () => {
            try {
              const next = await getWorkflowStatus(sessionId, shareToken)
              if (cancelled) return
              setSourcing(next.sourcing ?? null)
              follow(next.sourcing)
            } catch {
              follow(s)
            }
          }, SOURCING_POLL_MS)
        }
        follow(detail.sourcing)
      } catch {
        if (!cancelled) setError('Could not load your last run.')
      }
    })()
    return () => { cancelled = true; if (timer) clearTimeout(timer) }
  }, [workflowId, shareToken, attempt])
  return { lastRun, status, sourcing, error, retry }
}
