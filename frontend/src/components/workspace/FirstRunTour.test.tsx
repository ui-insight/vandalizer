import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { WorkspaceTourProvider, useWorkspaceTour } from '../../contexts/WorkspaceTourContext'
import { ORIENTATION_STEPS } from './FirstRunTour'

function Launcher() {
  const open = useWorkspaceTour()
  return <button onClick={() => open?.()}>Take a quick tour</button>
}

beforeEach(() => localStorage.clear())

describe('optional workspace tour', () => {
  it('opens only on request, supports all steps and returns focus after finishing', async () => {
    render(<WorkspaceTourProvider><Launcher /></WorkspaceTourProvider>)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    const trigger = screen.getByRole('button', { name: 'Take a quick tour' })
    trigger.focus(); fireEvent.click(trigger)
    await waitFor(() => expect(screen.getByRole('heading', { name: "What's where in Vandalizer" })).toHaveFocus())
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByRole('heading', { name: 'Chat' })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(screen.getByRole('heading', { name: "What's where in Vandalizer" })).toHaveFocus()
    for (let index = 0; index < ORIENTATION_STEPS.length - 1; index++) fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(screen.getByRole('button', { name: 'Get started' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(trigger).toHaveFocus())
  })

  it('dismisses with Escape, never reopens on remount and allows a deliberate restart', async () => {
    const renderTour = () => <WorkspaceTourProvider><Launcher /></WorkspaceTourProvider>
    const view = render(renderTour())
    const trigger = screen.getByRole('button', { name: 'Take a quick tour' })
    trigger.focus(); fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
    await waitFor(() => expect(trigger).toHaveFocus())
    view.unmount()
    render(renderTour())
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Take a quick tour' }))
    expect(screen.getByRole('heading', { name: "What's where in Vandalizer" })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Skip tour' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('gives every section its own card, saying where it is and what it is for', () => {
    render(<WorkspaceTourProvider><Launcher /></WorkspaceTourProvider>)
    fireEvent.click(screen.getByRole('button', { name: 'Take a quick tour' }))
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    const seen: string[] = []
    for (let index = 0; index < ORIENTATION_STEPS.length; index++) {
      const step = ORIENTATION_STEPS[index]
      expect(screen.getByRole('heading', { name: step.title })).toHaveFocus()
      expect(dialog).toHaveTextContent(`What's where · ${index + 1} of ${ORIENTATION_STEPS.length}`)
      expect(dialog).toHaveAccessibleDescription(`${step.where ? `${step.where} ` : ''}${step.body}`)
      seen.push(step.title)
      if (index < ORIENTATION_STEPS.length - 1) fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    }
    expect(seen.slice(1, -1)).toEqual(['Chat', 'Library', 'Files', 'Projects', 'Automations', 'Knowledge', 'Activity'])
    // A section card says where the section is; only the first and last cards do not.
    expect(ORIENTATION_STEPS.filter(step => !step.where).map(step => step.title)).toEqual([seen[0], seen[seen.length - 1]])
  })
})
