import { useCallback, useEffect, useRef, useState } from 'react'
import { cancelBatch, cancelWorkflow, getBatchStatus, getWorkflowStatus, runWorkflow } from '../api/workflows'
import type { BatchStatus } from '../api/workflows'
import { useWorkspace } from '../contexts/WorkspaceContext'
import type { WorkflowStatus } from '../types/workflow'

export function useWorkflowRunner() {
  // openWorkflowShareToken is set when the open workflow was reached via a share
  // link. Threading it through run/poll/cancel lets a recipient who isn't on the
  // owner's team run the workflow (against their own docs) and poll its status —
  // without it, every execution call would 404 with "Workflow not found".
  const { bumpActivitySignal, openWorkflowShareToken } = useWorkspace()
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [batchId, setBatchId] = useState<string | null>(null)
  const [status, setStatus] = useState<WorkflowStatus | null>(null)
  const [batchStatus, setBatchStatus] = useState<BatchStatus | null>(null)
  const [running, setRunning] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)
  // Polls spent waiting for sources after the run itself finished.
  const tracePollsRef = useRef(0)

  const stopPolling = useCallback(() => {
    if (intervalRef.current) {
      clearInterval(intervalRef.current)
      intervalRef.current = null
    }
  }, [])

  const shareToken = openWorkflowShareToken ?? undefined

  const poll = useCallback(async (sid: string) => {
    try {
      const s = await getWorkflowStatus(sid, shareToken)
      setStatus(s)
      const terminal = s.status === 'completed' || s.status === 'error' || s.status === 'failed' || s.status === 'canceled'
      const paused = s.status === 'pending_approval'
      setRunning(!terminal && !paused)
      // A completed run's sources are traced afterwards: keep polling until
      // they arrive (bounded by the trace's ten-minute budget), without
      // showing the run as running. The run is saved completed a moment
      // before its trace is queued; a poll in between sees no sourcing yet,
      // so look a few more times before deciding there is none.
      const tracing = s.status === 'completed' && (s.sourcing?.status === 'pending' || s.sourcing?.status === 'running')
      const queuing = s.status === 'completed' && !s.sourcing && tracePollsRef.current < 5
      if (terminal && (!(tracing || queuing) || tracePollsRef.current++ > 300)) stopPolling()
    } catch {
      // Keep polling on transient errors
    }
  }, [stopPolling, shareToken])

  const pollBatch = useCallback(async (bid: string) => {
    try {
      const s = await getBatchStatus(bid, shareToken)
      setBatchStatus(s)
      if (s.status === 'completed' || s.status === 'failed' || s.status === 'canceled') {
        setRunning(false)
        stopPolling()
      }
    } catch {
      // Keep polling on transient errors
    }
  }, [stopPolling, shareToken])

  const start = useCallback(async (workflowId: string, documentUuids: string[], model?: string, batchMode?: boolean, projectContextUuid?: string, folderUuids?: string[]) => {
    setRunning(true)
    setStatus(null)
    setBatchStatus(null)
    setBatchId(null)
    setSessionId(null)

    let result: Awaited<ReturnType<typeof runWorkflow>>
    try {
      result = await runWorkflow(workflowId, {
        document_uuids: documentUuids,
        model,
        batch_mode: batchMode,
        ...(folderUuids?.length ? { folder_uuids: folderUuids } : {}),
        ...(projectContextUuid ? { project_context_uuid: projectContextUuid } : {}),
      }, shareToken)
    } catch (err) {
      setRunning(false)
      throw err
    }
    bumpActivitySignal()

    if (result.batch_id) {
      setBatchId(result.batch_id)
      pollBatch(result.batch_id)
      intervalRef.current = setInterval(() => pollBatch(result.batch_id!), 2000)
    } else if (result.session_id) {
      setSessionId(result.session_id)
      tracePollsRef.current = 0
      poll(result.session_id)
      intervalRef.current = setInterval(() => poll(result.session_id!), 2000)
    } else {
      setRunning(false)
    }
  }, [poll, pollBatch, bumpActivitySignal, shareToken])

  // Stop an in-flight run — a batch (every per-document run) or a single run.
  // After the request returns, poll once so the UI flips to its terminal state
  // immediately rather than waiting for the next tick.
  const stop = useCallback(async () => {
    setCancelling(true)
    try {
      if (batchId) {
        await cancelBatch(batchId, shareToken)
        await pollBatch(batchId)
      } else if (sessionId) {
        await cancelWorkflow(sessionId, shareToken)
        await poll(sessionId)
      }
    } catch {
      // Leave the run as-is on failure; the poller keeps the UI honest.
    } finally {
      setCancelling(false)
    }
  }, [sessionId, batchId, poll, pollBatch, shareToken])

  const loadSession = useCallback(async (sid: string) => {
    stopPolling()
    setStatus(null)
    setRunning(false)
    setSessionId(sid)
    setBatchId(null)
    setBatchStatus(null)
    try {
      const s = await getWorkflowStatus(sid, shareToken)
      setStatus(s)
      const isTerminal = s.status === 'completed' || s.status === 'error' || s.status === 'failed' || s.status === 'canceled'
      const isPaused = s.status === 'pending_approval'
      const tracing = s.status === 'completed' && (s.sourcing?.status === 'pending' || s.sourcing?.status === 'running')
      const queuing = s.status === 'completed' && !s.sourcing
      setRunning(!isTerminal && !isPaused)
      tracePollsRef.current = 0
      if (!isTerminal || tracing || queuing) {
        intervalRef.current = setInterval(() => poll(sid), 2000)
      }
      return true
    } catch {
      setSessionId(null)
      setStatus(null)
      setRunning(false)
      return false
    }
  }, [poll, stopPolling, shareToken])

  const reset = useCallback(() => {
    setSessionId(null)
    setBatchId(null)
    setStatus(null)
    setBatchStatus(null)
    setRunning(false)
    setCancelling(false)
    stopPolling()
  }, [stopPolling])

  // Cleanup on unmount
  useEffect(() => {
    return () => stopPolling()
  }, [stopPolling])

  return { sessionId, batchId, status, batchStatus, running, cancelling, start, stop, loadSession, reset }
}
