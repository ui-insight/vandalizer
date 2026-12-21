import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { PlanChecklist } from './PlanChecklist'
import type { PlanTask } from '../../types/chat'

const tasks: PlanTask[] = [
  { content: 'Run extraction', active_form: 'Running extraction', status: 'completed' },
  { content: 'Check compliance', active_form: 'Checking compliance', status: 'in_progress' },
  { content: 'Save summary', active_form: 'Saving summary', status: 'pending' },
]

describe('PlanChecklist', () => {
  it('renders nothing for an empty plan', () => {
    const { container } = render(<PlanChecklist tasks={[]} />)
    expect(container.firstChild).toBeNull()
  })

  it('shows progress count and per-status forms', () => {
    render(<PlanChecklist tasks={tasks} />)
    expect(screen.getByText('Plan · 1 of 3 done')).toBeInTheDocument()
    // Completed and pending show the imperative content…
    expect(screen.getByText('Run extraction')).toBeInTheDocument()
    expect(screen.getByText('Save summary')).toBeInTheDocument()
    // …the in-progress task shows its active form.
    expect(screen.getByText('Checking compliance')).toBeInTheDocument()
    expect(screen.queryByText('Check compliance')).not.toBeInTheDocument()
  })

  it('collapses to a done line when everything is completed', () => {
    render(
      <PlanChecklist
        tasks={tasks.map((t) => ({ ...t, status: 'completed' as const }))}
      />,
    )
    expect(screen.getByText('All 3 steps completed')).toBeInTheDocument()
    expect(screen.queryByText(/Plan ·/)).not.toBeInTheDocument()
  })

  it('preserves completed steps and labels unfinished work without a running indicator after Stop', () => {
    const { container } = render(<PlanChecklist tasks={tasks} isStreaming={false} />)
    expect(screen.getByRole('status')).toHaveTextContent('1 of 3 done · response ended')
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(screen.getAllByText('Not confirmed')).toHaveLength(2)
    expect(container.querySelector('.animate-spin')).toBeNull()
    expect(screen.getByText('Run extraction')).toBeInTheDocument()
  })

  it('labels cleanly paused plans as waiting for your reply instead of response ended', () => {
    const paused: PlanTask[] = [
      { content: 'Confirm file list and name', active_form: 'Confirming', status: 'pending' },
      { content: 'Create knowledge base', active_form: 'Creating', status: 'pending' },
    ]
    render(<PlanChecklist tasks={paused} isStreaming={false} />)
    expect(screen.getByRole('status')).toHaveTextContent('0 of 2 done · waiting for your reply')
    expect(screen.getByText('Next')).toBeInTheDocument()
    expect(screen.getByText('Planned')).toBeInTheDocument()
    expect(screen.queryByText('Not confirmed')).not.toBeInTheDocument()
  })

  it('still reports response ended when endedWithError is true', () => {
    const paused: PlanTask[] = [
      { content: 'Confirm file list', active_form: 'Confirming', status: 'pending' },
    ]
    render(<PlanChecklist tasks={paused} isStreaming={false} endedWithError />)
    expect(screen.getByRole('status')).toHaveTextContent('0 of 1 done · response ended')
    expect(screen.getByText('Not confirmed')).toBeInTheDocument()
  })
})
