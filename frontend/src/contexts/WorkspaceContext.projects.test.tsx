import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { WorkspaceProvider, useWorkspace } from './WorkspaceContext'
import type { ProjectOverview } from '../types/project'
import { openedFromProjects, rememberOpenedFromProjects } from '../lib/projectOrigin'

const mocks = vi.hoisted(() => ({ search: {} as Record<string, string>, navigate: vi.fn(), getProject: vi.fn(), getKnowledgeBase: vi.fn(), resolveTitles: vi.fn(), toast: vi.fn(), team: { uuid: 'team-1' }, teamsLoading: false }))
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => mocks.navigate, useSearch: () => mocks.search }))
vi.mock('../hooks/useTeams', () => ({ useTeams: () => ({ currentTeam: mocks.team, loading: mocks.teamsLoading }) }))
vi.mock('./ToastContext', () => ({ useToast: () => ({ toast: mocks.toast }) }))
vi.mock('../api/projects', () => ({ getProject: mocks.getProject }))
vi.mock('../api/knowledge', () => ({ getKnowledgeBase: mocks.getKnowledgeBase }))
vi.mock('../api/documents', () => ({ resolveTitles: mocks.resolveTitles }))
const project = (uuid: string): ProjectOverview => ({ uuid, title: `Project ${uuid}`, root_folder_uuid: `root-${uuid}`, team_id: 'team-1', role: 'editor' } as ProjectOverview)
const setup = () => renderHook(() => useWorkspace(), { wrapper: WorkspaceProvider })
beforeEach(() => { localStorage.clear(); vi.clearAllMocks(); mocks.search = {}; mocks.teamsLoading = false; mocks.team = { uuid: 'team-1' } })

describe('Project scope boundaries', () => {
  it('records deliberate section/tool navigation and keeps old mode-less entries stable', () => {
    const { result, rerender } = setup()
    expect(result.current.workspaceMode).toBe('chat')
    act(() => result.current.setWorkspaceMode('files'))
    let options = mocks.navigate.mock.lastCall![0]
    expect(options.replace).toBe(false)
    expect(options.search({}).mode).toBe('files')
    rerender()
    expect(result.current.workspaceMode).toBe('chat')
    act(() => result.current.setWorkspaceMode('chat'))
    options = mocks.navigate.mock.lastCall![0]
    expect(options.search({}).mode).toBe('chat')
    act(() => result.current.openWorkflow('workflow-1'))
    expect(mocks.navigate.mock.lastCall![0].replace).toBe(false)
    act(() => result.current.resetToHome())
    expect(mocks.navigate.mock.lastCall![0].search({}).mode).toBe('chat')
  })

  it('clamps stored panel sizes and keeps navigation usable when storage writes fail', () => {
    localStorage.setItem('workspace:panelSplit', '1000')
    const { result } = setup()
    expect(result.current.panelSplit).toBe(80)
    const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('Storage unavailable') })
    try {
      act(() => { result.current.setPanelSplit(NaN); result.current.toggleRailDocked(); result.current.setWorkspaceMode('files') })
      expect(result.current.panelSplit).toBe(60)
      expect(result.current.railDocked).toBe(false)
      expect(mocks.navigate).toHaveBeenCalled()
    } finally { write.mockRestore() }
  })

  it('opening the project picker outside a project preserves the current attachments', () => {
    const { result } = setup()
    act(() => result.current.setSelectedDocUuids(['doc-a']))
    const before = result.current.newChatSignal
    act(() => result.current.deactivateProject())
    expect(result.current.selectedDocUuids).toEqual(['doc-a'])
    expect(result.current.newChatSignal).toBe(before)
  })
  it('clears chat, KBs, files, pending messages and persisted scope on exit', () => {
    const { result } = setup()
    act(() => result.current.activateProject('a', 'A'))
    act(() => {
      result.current.attachKBs([{ uuid: 'kb-a', title: 'KB A' }])
      result.current.setSelectedDocUuids(['doc-a'])
      result.current.setSelectedFolderUuids(['folder-a'])
      result.current.sendChatMessage('Old project question')
    })
    const before = result.current.newChatSignal
    act(() => result.current.deactivateProject())
    expect(result.current.activeProjectUuid).toBeNull()
    expect(result.current.activeKBs).toEqual([])
    expect(result.current.selectedDocUuids).toEqual([])
    expect(result.current.selectedFolderUuids).toEqual([])
    expect(result.current.pendingChatMessage).toBeNull()
    expect(result.current.newChatSignal).toBe(before + 1)
    expect(localStorage.getItem('workspace:project')).toBeNull()
  })
  it('ignores a slow project link after a newer project has opened', async () => {
    let finishA!: (value: ProjectOverview) => void
    mocks.getProject.mockImplementation((uuid: string) => uuid === 'a' ? new Promise(resolve => { finishA = resolve }) : Promise.resolve(project(uuid)))
    mocks.search = { project: 'a' }
    const { result, rerender } = setup()
    await waitFor(() => expect(mocks.getProject).toHaveBeenCalledWith('a'))
    mocks.search = { project: 'b' }; rerender()
    await waitFor(() => expect(result.current.activeProjectUuid).toBe('b'))
    await act(async () => { finishA(project('a')) })
    expect(result.current.activeProjectRootFolder).toBe('root-b')
    expect(localStorage.getItem('workspace:project')).toBe('b')
  })
  it('does not restore an old project or metadata after leaving', async () => {
    let finish!: (value: ProjectOverview) => void
    localStorage.setItem('workspace:project', 'a')
    mocks.getProject.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    const { result } = setup()
    await waitFor(() => expect(mocks.getProject).toHaveBeenCalledWith('a'))
    act(() => result.current.deactivateProject())
    await act(async () => { finish(project('a')) })
    expect(result.current.activeProjectUuid).toBeNull()
    expect(result.current.activeProjectRootFolder).toBeNull()
  })
  it('ignores metadata refreshes started before or invoked after a project switch', async () => {
    const { result } = setup()
    act(() => result.current.activateProject('a', 'A'))
    const refreshA = result.current.refreshActiveProject
    let finish!: (value: ProjectOverview) => void
    mocks.getProject.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    act(() => refreshA())
    await waitFor(() => expect(mocks.getProject).toHaveBeenCalledWith('a'))
    act(() => result.current.activateProject('b', 'B'))
    await act(async () => { finish(project('a')) })
    expect(result.current.activeProjectTitle).toBe('B')
    expect(result.current.activeProjectRootFolder).toBeNull()
    act(() => refreshA())
    expect(mocks.getProject).toHaveBeenCalledTimes(1)
  })
  it('does not reset navigation when the initial team finishes loading', () => {
    mocks.teamsLoading = true
    mocks.search = { mode: 'projects' }
    const { result, rerender } = setup()
    mocks.teamsLoading = false
    rerender()
    expect(result.current.workspaceMode).toBe('projects')
    expect(mocks.navigate).not.toHaveBeenCalled()
  })
  it('clears selection and conversation when the team changes', () => {
    const { result, rerender } = setup()
    act(() => { result.current.activateProject('a', 'A'); result.current.setSelectedDocUuids(['a']) })
    const before = result.current.newChatSignal
    mocks.team = { uuid: 'team-2' }; rerender()
    expect(result.current.activeProjectUuid).toBeNull()
    expect(result.current.selectedDocUuids).toEqual([])
    expect(result.current.newChatSignal).toBe(before + 1)
  })
  it('reports inaccessible project links and clears the previous scope', async () => {
    const { result, rerender } = setup()
    act(() => result.current.activateProject('a', 'A'))
    mocks.getProject.mockRejectedValue(new Error('Forbidden'))
    mocks.search = { project: 'forbidden' }; rerender()
    await waitFor(() => expect(mocks.toast).toHaveBeenCalledWith(expect.stringContaining('Could not open this project'), 'error'))
    expect(result.current.activeProjectUuid).toBeNull()
  })
})

it('reports one unavailable setup-link document without leaking metadata or clearing prior scope', async () => {
  mocks.resolveTitles.mockResolvedValue({ documents: [], folders: [] })
  const { result, rerender } = setup()
  act(() => {
    result.current.setSelectedDocUuids(['existing-document'])
    result.current.setSelectedDocNames({ 'existing-document': 'Existing safe document' })
  })
  mocks.search = { docs: 'private-document-uuid' }
  rerender()
  rerender()

  await waitFor(() => expect(mocks.toast).toHaveBeenCalledWith(
    // v5's wording (describeLinkFailure) is kept.
    'The document in this link isn’t shared with you, so this chat won’t use it. Ask the person who sent the link to share it with you.',
    'error',
  ))
  expect(mocks.resolveTitles).toHaveBeenCalledWith(['private-document-uuid'], [])
  expect(mocks.resolveTitles).toHaveBeenCalledTimes(1)
  expect(mocks.toast).toHaveBeenCalledTimes(1)
  expect(result.current.selectedDocUuids).toEqual(['existing-document'])
  expect(result.current.selectedDocNames).toEqual({ 'existing-document': 'Existing safe document' })
  expect(mocks.toast.mock.calls[0][0]).not.toContain('private-document-uuid')
  expect(mocks.navigate.mock.lastCall![0].search({ docs: 'private-document-uuid' })).toEqual(
    expect.objectContaining({ docs: undefined }),
  )
})

it('opens a page source conversation and consumes its navigation parameter', async () => {
  mocks.search = { conversation: 'origin-chat' }
  const { result } = setup()
  await waitFor(() => expect(result.current.loadConversationId).toBe('origin-chat'))
  expect(mocks.navigate.mock.lastCall![0].search(mocks.search)).toEqual(expect.objectContaining({ conversation: undefined, mode: 'chat' }))
  expect(result.current.pendingChatMessage).toBeNull()
})

it('waits for the project scope before handing a pinned Skill to chat', async () => {
  let finish!: (value: ProjectOverview) => void
  mocks.getProject.mockImplementation(() => new Promise(resolve => { finish = resolve }))
  mocks.search = { project: 'a', skill: 'skill-a' }
  const { result } = setup()
  expect(result.current.pendingChatMessage).toBeNull()
  await waitFor(() => expect(mocks.getProject).toHaveBeenCalledWith('a'))
  await act(async () => { finish(project('a')) })
  await waitFor(() => expect(result.current.pendingChatMessage).toEqual(expect.objectContaining({ message: '', skillUuid: 'skill-a', skillSelectionOnly: true })))
  expect(result.current.activeProjectUuid).toBe('a')
})

it('retains a page source workflow run until the editor consumes it once', () => {
  mocks.search = { workflow: 'workflow-a', run: 'run-a', mode: 'files' }
  const { result } = setup()
  expect(result.current.consumeWorkflowSession()).toBe('run-a')
  expect(result.current.consumeWorkflowSession()).toBeNull()
})

// Support ticket: Exit project on a project opened from the Projects list went
// to Home in chat (Files on the left, a new empty chat), not back to the list.
describe('Exit project returns to where the project was opened from', () => {
  beforeEach(() => { sessionStorage.clear(); mocks.getProject.mockImplementation((uuid: string) => Promise.resolve(project(uuid))) })
  const exitMode = () => mocks.navigate.mock.lastCall![0].search({}).mode

  it('goes back to the Projects list when the list opened it', async () => {
    rememberOpenedFromProjects('a')
    mocks.search = { project: 'a' }
    const { result } = setup()
    await waitFor(() => expect(result.current.activeProjectUuid).toBe('a'))
    act(() => result.current.exitProject())
    expect(result.current.activeProjectUuid).toBeNull()
    expect(exitMode()).toBe('projects')
    expect(mocks.navigate.mock.lastCall![0].search({ workflow: 'w1', mode: 'chat' }).workflow).toBeUndefined()
    expect(localStorage.getItem('workspace:mode')).toBe('projects')
    expect(openedFromProjects('a')).toBe(false)
  })

  it('still goes back to the list after a reload of the open project', async () => {
    rememberOpenedFromProjects('a')
    localStorage.setItem('workspace:project', 'a')
    const { result } = setup()
    await waitFor(() => expect(result.current.activeProjectUuid).toBe('a'))
    act(() => result.current.exitProject())
    expect(exitMode()).toBe('projects')
  })

  it('goes Home when the project was opened from a chat or a link', async () => {
    mocks.search = { project: 'a' }
    const { result } = setup()
    await waitFor(() => expect(result.current.activeProjectUuid).toBe('a'))
    act(() => result.current.exitProject())
    expect(result.current.activeProjectUuid).toBeNull()
    expect(exitMode()).toBe('chat')
  })

  it('a list visit to one project does not carry over to another opened by link', async () => {
    rememberOpenedFromProjects('a')
    mocks.search = { project: 'b' }
    const { result } = setup()
    await waitFor(() => expect(result.current.activeProjectUuid).toBe('b'))
    act(() => result.current.exitProject())
    expect(exitMode()).toBe('chat')
    expect(openedFromProjects('a')).toBe(false)
  })
})
