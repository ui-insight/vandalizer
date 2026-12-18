import { useEffect, useState } from 'react'
import type { ChatActivity, ToolCallInfo } from '../../types/chat'
import { isPagePreparation } from '../../lib/chatProgress'
import { activeToolLabel, getToolMeta, sourceLabel, toolTarget } from './toolActivity'
import './chat-activity.css'

export function activityLabel(activity: ChatActivity | null | undefined, calls: ToolCallInfo[], names: Record<string, string>, compaction?: string | null): string {
  if (compaction === 'started') return 'Making room to continue'
  if (calls.length) return calls.map(call => [activeToolLabel(call), toolTarget(call, names)].filter(Boolean).join(' · ')).join('; ')
  if (activity?.phase === 'tool_preparing') {
    if (activity.tool_name === 'create_html_artifact') return 'Designing your page'
    if (activity.tool_name === 'revise_html_artifact') return 'Revising your page'
    return activity.tool_name ? `Preparing tool · ${getToolMeta(activity.tool_name).label}` : 'Preparing the next tool call'
  }
  // A tool from an outside reference source is named by the source, not by the server's tool name.
  const source = activity?.external_source && activity.tool_name ? activity.external_source : null
  if (activity?.phase === 'tool_running' && source) return sourceLabel(activity.tool_name!, source, 'active')
  if (activity?.phase === 'reviewing' && source) return `Reviewing results · ${source} (external source)`
  if (activity?.phase === 'tool_running') return activity.tool_name ? getToolMeta(activity.tool_name).label : 'Using tools'
  if (activity?.phase === 'context') return activity.content || 'Preparing your context'
  if (activity?.phase === 'reviewing') return activity.tool_name ? `Reviewing results · ${getToolMeta(activity.tool_name).label}` : 'Reviewing tool results'
  if (activity?.phase === 'checking') return activity.content || 'Checking the answer against sources'
  if (activity?.phase === 'writing') return activity.content || 'Writing your response'
  return 'Thinking'
}

function PagePreparationTimer() {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    const started = Date.now()
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [])
  // Keep live announcements on the status label, not on every timer tick.
  return <span className="chat-activity-elapsed" aria-hidden="true">{Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, '0')} elapsed</span>
}

// A line that has said the same thing this long is when people start to
// wonder whether anything is happening; from here the count shows it is.
const SHOW_ELAPSED_AFTER_S = 5

/**
 * How long this progress line has been up, shown once that is long enough
 * to notice. It counts from when the line appeared, not from the start of
 * the turn: a tool card or the reasoning line takes over in between.
 */
export function WaitTimer() {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    const started = Date.now()
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [])
  // Kept out of live announcements, like the page timer. Its room is held
  // from the start, so the line does not jump when the count appears.
  return <span className="chat-activity-elapsed chat-activity-wait" aria-hidden="true">
    {seconds < SHOW_ELAPSED_AFTER_S ? '' : seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`}
  </span>
}

/** Visible between stream updates, including while a Page's HTML is generated. */
export function ChatActivityIndicator({ activity, names = {}, compactionStatus }: {
  activity?: ChatActivity | null
  names?: Record<string, string>
  compactionStatus?: string | null
}) {
  return <div className="chat-activity-line" role="status" aria-label="Assistant progress">
    <span className="chat-activity-dots" aria-hidden="true"><span /><span /><span /></span>
    <span className="chat-activity-label">{activityLabel(activity, [], names, compactionStatus)}</span>
    {isPagePreparation(activity)
      ? <PagePreparationTimer key={activity?.tool_call_id || activity?.tool_name} />
      : <WaitTimer />}
  </div>
}
