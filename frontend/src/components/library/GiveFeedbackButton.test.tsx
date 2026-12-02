import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ start: vi.fn(), navigate: vi.fn(), toast: vi.fn() }))
vi.mock('../../api/catalogEvaluations', () => ({ startOwnEvaluation: api.start }))
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => api.navigate }))
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast: api.toast }) }))

import { GiveFeedbackButton } from './GiveFeedbackButton'
import { takeEvaluationKickoff } from '../../lib/evaluationKickoff'
import type { VerifiedCatalogItem } from '../../types/library'

const item = { id: 'li-1', item_id: 'oid-1', kind: 'workflow', name: 'NOA Summary' } as unknown as VerifiedCatalogItem

beforeEach(() => { vi.clearAllMocks(); sessionStorage.clear() })

it('starts an evaluation and opens its chat with the kickoff waiting', async () => {
  api.start.mockResolvedValue({ conversation_uuid: 'conv-1', started: false, created: true, documents: [] })
  render(<GiveFeedbackButton item={item} />)
  fireEvent.click(screen.getByRole('button', { name: 'Try it & give feedback' }))
  await waitFor(() => expect(api.navigate).toHaveBeenCalled())
  expect(api.start).toHaveBeenCalledWith('workflow', 'oid-1')
  expect(api.navigate.mock.calls[0][0].search).toMatchObject({ mode: 'chat', conversation: 'conv-1' })
  expect(takeEvaluationKickoff('conv-1')).not.toBeNull()
})

it('says why when the item cannot be evaluated', async () => {
  api.start.mockRejectedValue(new Error("This item isn't working right now, so it can't be evaluated."))
  render(<GiveFeedbackButton item={item} />)
  fireEvent.click(screen.getByRole('button', { name: 'Try it & give feedback' }))
  await waitFor(() => expect(api.toast).toHaveBeenCalledWith("This item isn't working right now, so it can't be evaluated.", 'error'))
  expect(api.navigate).not.toHaveBeenCalled()
})
