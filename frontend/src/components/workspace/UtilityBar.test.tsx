import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { UtilityBar } from './UtilityBar'
const mocks = vi.hoisted(() => ({ setMode: vi.fn(), reset: vi.fn(), deactivate: vi.fn(), mode: 'chat', project: null as string | null }))
vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => ({ workspaceMode: mocks.mode, setWorkspaceMode: mocks.setMode, resetToHome: mocks.reset, activeProjectRole: null, activeProjectUuid: mocks.project, deactivateProject: mocks.deactivate, chatSplitOpen: false, setChatSplitOpen: vi.fn() }) }))
beforeEach(() => { mocks.mode = 'chat'; mocks.project = null; vi.clearAllMocks() })
it('selecting Chat does not reset the conversation or attached documents', () => {
  render(<UtilityBar />)
  fireEvent.click(screen.getByRole('button', { name: 'Chat' }))
  expect(mocks.setMode).toHaveBeenCalledWith('chat')
  expect(mocks.reset).not.toHaveBeenCalled()
})
it('identifies Projects when a project is opened from the project picker', () => {
  mocks.mode = 'projects'
  mocks.project = 'project-1'
  render(<UtilityBar />)
  expect(screen.getByRole('button', { name: 'Projects' }).getAttribute('aria-current')).toBe('page')
  expect(screen.getByRole('button', { name: 'Chat' }).getAttribute('aria-current')).toBeNull()
})

it.each(['chat', 'files', 'automations', 'knowledge'])('in a project, marks Projects as the page and %s as the open mode', mode => {
  mocks.mode = mode; mocks.project = 'project-1'
  render(<UtilityBar />)
  expect(screen.getByRole('button', { name: 'Projects' })).toHaveAttribute('aria-current', 'page')
  const label = mode[0].toUpperCase() + mode.slice(1)
  expect(screen.getByRole('button', { name: label })).toHaveAttribute('aria-current', 'true')
  expect(screen.getAllByRole('button').filter(button => button.hasAttribute('aria-current'))).toHaveLength(2)
})

it('clicking Projects inside a project keeps the project scope', () => {
  mocks.mode = 'files'; mocks.project = 'project-1'
  render(<UtilityBar />)
  fireEvent.click(screen.getByRole('button', { name: 'Projects' }))
  expect(mocks.deactivate).not.toHaveBeenCalled()
  expect(mocks.setMode).not.toHaveBeenCalled()
})

it('clicking Projects outside a project opens the project picker', () => {
  render(<UtilityBar />)
  fireEvent.click(screen.getByRole('button', { name: 'Projects' }))
  expect(mocks.deactivate).toHaveBeenCalled()
  expect(mocks.setMode).toHaveBeenCalledWith('projects')
})
