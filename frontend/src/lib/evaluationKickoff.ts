// The first message of a catalog evaluation chat.
//
// The evaluation link page opens the evaluation, parks this for its
// conversation, and navigates to the workspace; the workspace sends it once
// that conversation has loaded, so chat runs the item without the evaluator
// having to type. Session storage keeps it to the tab that opened the link,
// and it is removed when read so a reload doesn't send it twice.

const KEY_PREFIX = 'vandalizer:evaluationKickoff:'
const MAX_AGE_MS = 5 * 60 * 1000

export const EVALUATION_KICKOFF_MESSAGE = "I'm ready to start the evaluation."

export interface EvaluationKickoff {
  message: string
  documentUuids: string[]
  documentNames: Record<string, string>
}

export function parkEvaluationKickoff(conversationUuid: string, documents: { uuid: string; title: string }[]): void {
  try {
    sessionStorage.setItem(KEY_PREFIX + conversationUuid, JSON.stringify({
      at: Date.now(),
      documentUuids: documents.map(d => d.uuid),
      documentNames: Object.fromEntries(documents.map(d => [d.uuid, d.title])),
    }))
  } catch {
    // Storage unavailable: the chat opens and the evaluator starts it by typing.
  }
}

export function takeEvaluationKickoff(conversationUuid: string): EvaluationKickoff | null {
  const key = KEY_PREFIX + conversationUuid
  try {
    const raw = sessionStorage.getItem(key)
    if (!raw) return null
    sessionStorage.removeItem(key)
    const parked = JSON.parse(raw) as { at?: number; documentUuids?: unknown; documentNames?: unknown }
    if (typeof parked.at !== 'number' || Date.now() - parked.at > MAX_AGE_MS) return null
    const documentUuids = Array.isArray(parked.documentUuids) ? parked.documentUuids.filter((u): u is string => typeof u === 'string') : []
    const names = parked.documentNames && typeof parked.documentNames === 'object' ? parked.documentNames as Record<string, string> : {}
    return { message: EVALUATION_KICKOFF_MESSAGE, documentUuids, documentNames: names }
  } catch {
    return null
  }
}
