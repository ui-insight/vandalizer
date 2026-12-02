import { useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { MessageSquareText } from 'lucide-react'
import { startOwnEvaluation } from '../../api/catalogEvaluations'
import { parkEvaluationKickoff } from '../../lib/evaluationKickoff'
import { useToast } from '../../contexts/ToastContext'
import type { VerifiedCatalogItem } from '../../types/library'

/** "Try it & give feedback": an evaluation of a catalog item, without an invite. */
export function GiveFeedbackButton({ item }: { item: VerifiedCatalogItem }) {
  const navigate = useNavigate()
  const { toast } = useToast()
  const [starting, setStarting] = useState(false)
  if (!['workflow', 'search_set', 'knowledge_base'].includes(item.kind)) return null
  const start = async () => {
    setStarting(true)
    try {
      const opened = await startOwnEvaluation(item.kind as 'workflow' | 'search_set' | 'knowledge_base', item.item_id)
      if (!opened.started) parkEvaluationKickoff(opened.conversation_uuid, opened.documents)
      navigate({
        to: '/',
        search: {
          mode: 'chat', tab: undefined, workflow: undefined, extraction: undefined,
          automation: undefined, kb: undefined, project: undefined, workflow_share_token: undefined,
          conversation: opened.conversation_uuid,
        },
      })
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Could not start the evaluation.', 'error')
      setStarting(false)
    }
  }
  return (
    <button type="button" onClick={start} disabled={starting}
      title="Run it, then tell the catalog team how well it works for you"
      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-gray-700 bg-gray-100 hover:bg-gray-200 transition-colors disabled:opacity-50">
      <MessageSquareText className="h-4 w-4" />
      {starting ? 'Starting…' : 'Try it & give feedback'}
    </button>
  )
}
