import type { ChatMessage, ToolCallInfo, ToolResultInfo } from '../../types/chat'
import { completedSkillSelection } from '../../lib/skillSelection'

export type ApprovalRecord = { label: string; detail: string }

function calls(message: ChatMessage): ToolCallInfo[] {
  return [...new Map([...(message.tool_calls ?? []), ...(message.segments?.flatMap(s => s.kind === 'tool_call' ? [s.call] : []) ?? [])].map(call => [call.tool_call_id, call])).values()]
}
function results(message: ChatMessage): ToolResultInfo[] {
  return [...new Map([...(message.tool_results ?? []), ...(message.segments?.flatMap(s => s.kind === 'tool_result' ? [s.result] : []) ?? [])].map(result => [result.tool_call_id, result])).values()]
}
function object(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? value as Record<string, unknown> : {}
}
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`
  if (value && typeof value === 'object') return `{${Object.entries(value).sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => `${JSON.stringify(k)}:${canonical(v)}`).join(',')}}`
  return JSON.stringify(value) ?? 'undefined'
}
function actionKey(call: ToolCallInfo): string {
  const args = Object.fromEntries(Object.entries(call.args).filter(([key]) => key !== 'confirmed'))
  return `${call.tool_name}:${canonical(args)}`
}

/** What a decided card says under its label, in plain words. The old text
 * ("A matching confirmed action has a result below…") described the matching,
 * not the outcome (support ticket). */
function decidedDetail(label: string): string {
  switch (label) {
    case 'Approved': return 'The workflow continued from the approval step.'
    case 'Rejected': return 'The run was stopped and marked failed. It will not continue.'
    case 'Failed': return "This didn't complete. The error is shown below."
    case 'Canceled': return 'This was canceled. Nothing further will run.'
    case 'Queued':
    case 'Running': return 'This has started. Its progress is shown below.'
    case 'Submitted': return 'Your feedback was submitted to the catalog team.'
    default: return 'Done. The result is shown below.'
  }
}

/** Whether *message* holds an approval card the server still has waiting. */
export function hasWaitingCard(message: ChatMessage, pending: readonly string[]): boolean {
  if (!pending.length) return false
  const waiting = new Set(pending)
  return results(message).some(result => waiting.has(result.tool_call_id) && object(result.content).needs_confirmation === true)
}

/** The last click on this card was an approval, that turn is over, and no
 * reply in it ran the action. */
function approvedWithoutRunning(id: string, toolName: string | undefined, following: ChatMessage[], turnActive: boolean): boolean {
  let last = -1
  following.forEach((m, i) => { if (m.role === 'user' && (m.approval_for === id || m.decline_for === id)) last = i })
  if (last < 0 || following[last].approval_for !== id) return false
  const after = following.slice(last + 1)
  const end = after.findIndex(m => m.role === 'user')
  if (turnActive && end < 0) return false
  const replies = (end < 0 ? after : after.slice(0, end)).filter(m => m.role === 'assistant')
  if (replies.some(m => m.interruption)) return false
  return !replies.some(m => calls(m).some(call => call.tool_name === toolName && call.args.confirmed === true))
}

/** Associate an execution with a preview in the next turn by matching its
 * arguments, a stored Page preview ID, or a successful Skill receipt's target.
 * A later unrelated run must never make an old approval look completed.
 *
 * `turnActive` is true while the newest turn is still streaming: until it
 * ends, an approval with no result yet is only "requested". Once it ends, an
 * approval the Assistant never acted on says nothing was done. Support
 * ticket: clicking Create extraction when the Assistant couldn't respond
 * (tokens ran out) left the card at "Approval requested" with nothing created
 * and nothing saying the click was lost. */
export function approvalHistoryFor(message: ChatMessage, following: ChatMessage[], turnActive = false, pending: readonly string[] = []): Record<string, ApprovalRecord> {
  if (!following.length) return {}
  const waiting = new Set(pending)
  const previews = results(message).filter(result => object(result.content).needs_confirmation === true)
  const output: Record<string, ApprovalRecord> = {}
  for (const preview of previews) {
    const original = calls(message).find(call => call.tool_call_id === preview.tool_call_id)
    const previewId = object(preview.content).preview_id
    const storedPage = typeof previewId === 'string' && ['create_html_artifact', 'revise_html_artifact'].includes(original?.tool_name ?? '')
    let record: ApprovalRecord = { label: 'Earlier action preview', detail: 'This preview is no longer actionable. See the later messages for the decision and outcome.' }
    // A card's button decides that card only (support ticket: one click ran
    // every waiting card). Turns that decided other cards are skipped; a typed
    // message, or one saved before cards named themselves, decides them all
    // as before.
    const id = preview.tool_call_id
    // Still armed on the server and no click decided it: still clickable,
    // even after a typed reply or another card's decision.
    const clicked = following.some(m => m.role === 'user' && (m.approval_for === id || m.decline_for === id))
    if (waiting.has(id) && !clicked) continue
    // Approved, but the turn ended without the action running, and the server
    // still has it armed: it can be approved again. Support ticket: the card
    // was locked as "no longer actionable" while the project it was meant to
    // create did not exist, leaving no way to carry it out.
    if (waiting.has(id) && approvedWithoutRunning(id, original?.tool_name, following, turnActive)) continue
    // Prefer an explicit button decision targeting this card (taking the latest
    // click if retried) over an earlier untagged clarifying question, so asking
    // a question before clicking Submit/Cancel still resolves the real outcome.
    let explicitUser = -1
    following.forEach((m, index) => {
      if (m.role === 'user' && (m.approval_for === id || m.decline_for === id)) explicitUser = index
    })
    const nextUser = explicitUser >= 0
      ? explicitUser
      : following.findIndex(m => m.role === 'user' && !m.approval_for && !m.decline_for)
    if (nextUser < 0 && following.some(m => m.role === 'user')) continue
    if (nextUser >= 0) {
      const decider = following[nextUser]
      const decision = decider.approval_for === id ? 'Yes, go ahead' : decider.decline_for === id ? 'No, cancel that' : decider.content.trim()
      if (decision === 'Yes, go ahead') record = { label: 'Approval requested', detail: 'You sent approval. Execution is not confirmed by this preview.' }
      if (decision === 'No, cancel that') record = { label: 'Cancellation requested', detail: 'You asked the Assistant to cancel this action. This preview cannot be approved again.' }
      const nextTurn = following.slice(nextUser + 1)
      const end = nextTurn.findIndex(m => m.role === 'user')
      const responses = end < 0 ? nextTurn : nextTurn.slice(0, end)
      const settled = !(turnActive && end < 0)
      if (decision === 'Yes, go ahead' && settled && original) {
        const replies = responses.filter(m => m.role === 'assistant')
        const tried = replies.some(m => calls(m).some(call => call.tool_name === original.tool_name && call.args.confirmed === true))
        const interrupted = replies.some(m => m.interruption)
        if (storedPage && (!replies.length || (!tried && !interrupted))) record = { label: 'Save not confirmed', detail: 'No save result reached this chat. Check Pages or retry this approval; retrying the same preview will not create an extra version.' }
        else if (!replies.length) record = { label: 'Not done', detail: "The Assistant couldn't respond to your approval, so nothing was created or changed. Ask it to try again when you're ready." }
        else if (!tried && !interrupted) record = { label: 'Not done', detail: 'The Assistant replied without carrying out this action, so nothing was created or changed. Ask it to go ahead again if you still want it.' }
      }
      for (const response of responses) {
        const execution = original && calls(response).find(call => call.args.confirmed === true && (
          storedPage
            ? call.tool_name === original.tool_name && call.args.preview_id === previewId
            : actionKey(call) === actionKey(original)
        ))
        const result = execution && results(response).find(r => r.tool_call_id === execution.tool_call_id)
        if (!result) continue
        const content = object(result.content)
        // "Still waiting on its own card" is a refusal, not this action running.
        if (content.needs_confirmation || content.still_waiting) continue
        const status = content.status
        const failed = Boolean(content.error) || status === 'failed' || status === 'error'
        const label = status === 'canceled' || status === 'cancelled' ? 'Canceled'
          : failed ? 'Failed'
          : result.tool_name === 'approve_workflow_step' && status === 'approved' ? 'Approved'
          : result.tool_name === 'reject_workflow_step' && status === 'rejected' ? 'Rejected'
          : status === 'queued' || status === 'pending' ? 'Queued'
          : status === 'running' ? 'Running'
          : status === 'completed' ? 'Completed'
          : result.tool_name === 'create_workflow' && content.workflow_id ? 'Workflow created'
          : result.tool_name === 'update_workflow' && content.workflow_id ? 'Workflow updated'
          : result.tool_name === 'run_workflow' && content.session_id ? 'Run accepted'
          : result.tool_name === 'submit_catalog_evaluation' && status === 'submitted' ? 'Submitted'
          : 'Result recorded'
        record = { label, detail: decidedDetail(label) }
        // Retry reuses the user message; the last receipt in this turn wins.
        if (!storedPage) break
      }
      if (preview.tool_name === 'propose_obligations') {
        // The model may omit rejected items or reorder accepted ones. Match
        // the server's write fingerprint, not the model's original arguments.
        const key = object(preview.content).approval_key
        if (typeof key === 'string' && key) {
          for (const response of responses) {
            const saved = results(response).some(result => {
              const receipt = object(result.content)
              return result.tool_name === 'propose_obligations' && receipt.approval_key === key
                && receipt.ok === true && !receipt.error && !receipt.needs_confirmation
                && Array.isArray(receipt.added) && receipt.added.length > 0
            })
            if (saved) record = { label: 'Added to inbox', detail: 'The reviewed items were saved. This preview is retained as history; see the result below.' }
          }
        }
      }
      if (preview.tool_name === 'select_skill') {
        // Old/replayed transcripts may omit a call or its confirmed flag.
        // A successful server receipt for the exact target is stronger evidence.
        const target = Object.hasOwn(object(preview.content), 'skill_uuid')
          ? object(preview.content).skill_uuid : original?.args.skill_uuid
        if (record.label === 'Not done') record = {
          label: 'Change not confirmed',
          detail: 'No matching Skill change result reached this chat. Check the active Skill above the composer before trying again.',
        }
        for (const response of responses) {
          for (const result of results(response)) {
            if (result.tool_name !== 'select_skill') continue
            const selected = completedSkillSelection(result.content)
            if (selected === undefined || (selected?.uuid ?? null) !== target) continue
            record = {
              label: selected === null ? 'Skill removed' : 'Skill selected',
              detail: 'The matching Skill change completed. This preview is retained as history; see the result below.',
            }
          }
        }
      }
    }
    // Only mark an evaluation Submit feedback card as Replaced when it was not
    // explicitly canceled and did not produce an execution outcome (Submitted /
    // Failed / Canceled), and a newer Submit feedback preview appeared later.
    if (
      preview.tool_name === 'submit_catalog_evaluation'
      && !waiting.has(id)
      && record.label === 'Earlier action preview'
      && following.some(m => m.role === 'assistant' && results(m).some(
        r => r.tool_name === 'submit_catalog_evaluation' && object(r.content).needs_confirmation === true,
      ))
    ) {
      record = {
        label: 'Replaced',
        detail: 'Updated after your changes. Review and submit the newer report below.',
      }
    }
    output[preview.tool_call_id] = record
  }
  return output
}
