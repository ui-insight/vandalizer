import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { UtilityBar } from './UtilityBar'
import { WorkspaceTourProvider } from '../../contexts/WorkspaceTourContext'
import { ORIENTATION_STEPS } from './FirstRunTour'
const mocks = vi.hoisted(() => ({ setMode: vi.fn(), reset: vi.fn(), mode: 'chat', project: null as string | null, role: null as string | null }))
vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => ({ workspaceMode: mocks.mode, setWorkspaceMode: mocks.setMode, resetToHome: mocks.reset, activeProjectRole: mocks.role, activeProjectUuid: mocks.project, chatSplitOpen: false, setChatSplitOpen: vi.fn() }) }))
beforeEach(() => { mocks.mode = 'chat'; mocks.project = null; mocks.role = null; localStorage.clear(); vi.clearAllMocks() })
it('selecting Chat does not reset the conversation or attached documents', () => {
  render(<UtilityBar />)
  fireEvent.click(screen.getByRole('button', { name: 'Chat' }))
  expect(mocks.setMode).toHaveBeenCalledWith('chat')
  expect(mocks.reset).not.toHaveBeenCalled()
})
it('identifies the chat surface when a project is opened from the project picker', () => {
  mocks.mode = 'projects'
  mocks.project = 'project-1'
  render(<UtilityBar />)
  expect(screen.getByRole('button', { name: 'Chat' }).getAttribute('aria-current')).toBe('page')
  expect(screen.getByRole('button', { name: 'Projects' }).getAttribute('aria-current')).toBeNull()
})
it("reopens the What's where overview from the foot of the bar, however often it was closed", async () => {
  render(<WorkspaceTourProvider><UtilityBar /></WorkspaceTourProvider>)
  const button = screen.getByRole('button', { name: "What's where" })
  expect(button).toHaveAttribute('aria-haspopup', 'dialog')
  for (let visit = 0; visit < 2; visit++) {
    button.focus(); fireEvent.click(button)
    expect(screen.getByRole('heading', { name: "What's where in Vandalizer" })).toBeInTheDocument()
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(button).toHaveFocus())
  }
  // Opening the overview changes nothing about where the person is.
  expect(mocks.setMode).not.toHaveBeenCalled()
})
it('names every section of the bar in the overview, exactly as the bar labels it', () => {
  render(<WorkspaceTourProvider><UtilityBar /></WorkspaceTourProvider>)
  const sections = within(screen.getByRole('navigation', { name: 'Workspace navigation' })).getAllByRole('button')
    .map(button => button.getAttribute('aria-label')!)
    .filter(name => name !== "What's where" && !name.endsWith('navigation labels'))
  expect(sections).toEqual(['Projects', 'Chat', 'Files', 'Automations', 'Knowledge'])
  const cards = ORIENTATION_STEPS.map(step => step.title)
  for (const section of sections) {
    expect(cards).toContain(section)
    expect(ORIENTATION_STEPS[0].body).toContain(section)
  }
})
it('leaves the overview out where it cannot open or would mislead', () => {
  const view = render(<UtilityBar />)
  expect(screen.queryByRole('button', { name: "What's where" })).not.toBeInTheDocument()
  view.unmount()
  mocks.role = 'viewer'
  render(<WorkspaceTourProvider><UtilityBar /></WorkspaceTourProvider>)
  expect(screen.getByRole('button', { name: 'Chat' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: "What's where" })).not.toBeInTheDocument()
})
