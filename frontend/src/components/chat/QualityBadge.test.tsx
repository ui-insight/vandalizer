import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { QualityBadge } from './QualityBadge'
import type { QualityMeta } from '../../types/chat'

it('opens readable evidence details and returns focus on Escape without implying live settings', () => {
  const quality = { tier: 'good', score: 80, num_test_cases: 2, last_validated_at: null, optimization: { pending_recommendation: true, optimized_score: 0.85, baseline_score: 0.7 } } as QualityMeta
  render(<QualityBadge quality={quality} />)
  const button = screen.getByRole('button', { name: /Strong on tested examples. Limited evidence/ })
  fireEvent.click(button)
  const details = screen.getByRole('region', { name: 'Tool quality details' })
  expect(details).toHaveFocus()
  // get_quality_info sends optimizer scores on a 0..1 scale.
  expect(details).toHaveTextContent('85% vs 70% baseline')
  expect(details).toHaveTextContent('do not establish correctness on new documents')
  fireEvent.keyDown(details, { key: 'Escape' })
  expect(screen.queryByRole('region', { name: 'Tool quality details' })).not.toBeInTheDocument()
  expect(button).toHaveFocus()
})

it('labels an extraction with no validation run Unscored (v5 retest ticket)', () => {
  const quality = { score: null, tier: 'unscored', grade: null, last_validated_at: null, num_test_cases: 0, active_alerts: [] } as QualityMeta
  render(<QualityBadge quality={quality} />)
  const button = screen.getByRole('button', { name: 'Not evaluated. No measured evaluation available. Show details.' })
  expect(button).toHaveTextContent('Not evaluated')
  fireEvent.click(button)
  expect(screen.getByRole('region', { name: 'Tool quality details' })).toHaveTextContent('Not evaluated')
})

// A saved quality record can flag its score while the score itself is high.
it('shows a flagged or outdated record score as such, not as strong', () => {
  const base = { tier: 'excellent', score: 94, grade: null, num_test_cases: 6, last_validated_at: null, active_alerts: [] }
  const { unmount } = render(<QualityBadge quality={{ ...base, needs_review: true } as QualityMeta} />)
  expect(screen.getByRole('button', { name: /^Needs review/ })).toBeInTheDocument()
  unmount()
  render(<QualityBadge quality={{ ...base, outdated: true } as QualityMeta} />)
  expect(screen.getByRole('button', { name: /^Evaluation outdated/ })).toBeInTheDocument()
})

// The label matches the item's own card: a stale plan or an alert is shown
// beside it, not folded into it.
it('keeps the label to what the item card shows', () => {
  const quality = { tier: 'good', score: 82, grade: null, num_test_cases: 6, last_validated_at: null, plan_stale: true,
    outdated: false, needs_review: false, active_alerts: [{ type: 'accuracy_floor', severity: 'critical', message: 'Accuracy fell below the floor' }] } as QualityMeta
  render(<QualityBadge quality={quality} />)
  const button = screen.getByRole('button', { name: /^Strong on tested examples/ })
  fireEvent.click(button)
  expect(screen.getByRole('region', { name: 'Tool quality details' })).toHaveTextContent('Accuracy fell below the floor')
})

// A result saved before the backend sent outdated keeps the label it had.
it('reads a saved result by the rule it was shown with', () => {
  const quality = { tier: 'good', score: 82, grade: null, num_test_cases: 6, last_validated_at: null, plan_stale: true, active_alerts: [] } as QualityMeta
  render(<QualityBadge quality={quality} />)
  expect(screen.getByRole('button', { name: /^Evaluation outdated/ })).toBeInTheDocument()
})
