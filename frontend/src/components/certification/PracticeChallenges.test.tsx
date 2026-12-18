import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import * as api from '../../api/certificationPractice'
import { PracticeChallenges } from './PracticeChallenges'

vi.mock('../../api/certificationPractice', () => ({ listPracticeChallenges: vi.fn(), checkPracticeChallenge: vi.fn() }))

const challenge = {
  id: 'project_deadline', title: 'Give a project its first deadline', feature: 'Projects and the Due and needed list', minutes: '5 minutes',
  summary: 'A project keeps one award’s files, chats and deadlines together.',
  steps: ['Click **Projects** in the left bar, then **New project**.', 'Click **Add deadline**.'],
  check_looks_for: 'A project you own has a deadline you added by hand.', clean_up: 'Use **Delete** on the row.',
  available: true, unavailable_reason: '',
}
const note = 'Practice is optional. It is not graded, gives no XP or stars, and does not count toward any module or certificate.'

function open() {
  const section = screen.getByLabelText('Practice challenges') as HTMLDetailsElement
  section.open = true
  fireEvent(section, new Event('toggle'))
}

beforeEach(() => vi.resetAllMocks())

it('loads nothing until the learner opens the practice section', async () => {
  vi.mocked(api.listPracticeChallenges).mockResolvedValue({ note, challenges: [challenge] })
  render(<PracticeChallenges onTryInWorkspace={() => {}} />)
  expect(screen.getByText(/Practice challenges \(optional\)/)).toBeInTheDocument()
  expect(api.listPracticeChallenges).not.toHaveBeenCalled()
  open()
  expect(await screen.findByText(note)).toBeInTheDocument()
  open()
  expect(api.listPracticeChallenges).toHaveBeenCalledTimes(1)
})

it('shows the steps with their labels in bold, and what the check looks for', async () => {
  vi.mocked(api.listPracticeChallenges).mockResolvedValue({ note, challenges: [challenge] })
  render(<PracticeChallenges onTryInWorkspace={() => {}} />)
  open()
  expect(await screen.findByText('Give a project its first deadline')).toBeInTheDocument()
  expect(screen.getByText('Projects and the Due and needed list · 5 minutes')).toBeInTheDocument()
  expect(screen.getByText('New project').tagName).toBe('STRONG')
  expect(screen.queryByText(/\*\*/)).not.toBeInTheDocument()
  expect(screen.getByText(/The check looks for: A project you own has a deadline you added by hand\./)).toBeInTheDocument()
  expect(screen.getByText('Delete').tagName).toBe('STRONG')
})

it('checks a challenge and says nothing was saved, whether or not it is complete', async () => {
  vi.mocked(api.listPracticeChallenges).mockResolvedValue({ note, challenges: [challenge] })
  vi.mocked(api.checkPracticeChallenge)
    .mockResolvedValueOnce({ challenge_id: 'project_deadline', complete: false, feedback: ['You own a project, but none has a deadline you added by hand.'], saved: false, credit_awarded: false })
    .mockResolvedValueOnce({ challenge_id: 'project_deadline', complete: true, feedback: ['Found the deadline “Final technical report”.'], saved: false, credit_awarded: false })
  render(<PracticeChallenges onTryInWorkspace={() => {}} />)
  open()
  const check = await screen.findByRole('button', { name: 'Check this challenge' })
  fireEvent.click(check)
  expect(await screen.findByText('Not yet.')).toBeInTheDocument()
  expect(screen.getByText('You own a project, but none has a deadline you added by hand.')).toBeInTheDocument()
  expect(screen.getByText('Practice only: nothing was saved and no credit changed.')).toBeInTheDocument()
  expect(api.checkPracticeChallenge).toHaveBeenCalledWith('project_deadline')
  fireEvent.click(check)
  expect(await screen.findByText('Practice complete.')).toBeInTheDocument()
  expect(screen.getByText(/5 minutes · Checked: complete/)).toBeInTheDocument()
  expect(screen.getByText('Practice only: nothing was saved and no credit changed.')).toBeInTheDocument()
})

it('explains a challenge this site cannot offer', async () => {
  vi.mocked(api.listPracticeChallenges).mockResolvedValue({ note, challenges: [{ ...challenge, available: false, unavailable_reason: 'This site has no built-in knowledge bases installed.' }] })
  render(<PracticeChallenges onTryInWorkspace={() => {}} />)
  open()
  expect(await screen.findByRole('note')).toHaveTextContent('This site has no built-in knowledge bases installed.')
})

it('reports a failed load or check without marking anything complete', async () => {
  vi.mocked(api.listPracticeChallenges).mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ note, challenges: [challenge] })
  vi.mocked(api.checkPracticeChallenge).mockRejectedValue(new Error('offline'))
  render(<PracticeChallenges onTryInWorkspace={() => {}} />)
  open()
  expect(await screen.findByRole('alert')).toHaveTextContent('The practice challenges could not be loaded.')
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Check this challenge' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('The challenge could not be checked. Try again.')
  expect(screen.queryByText('Practice complete.')).not.toBeInTheDocument()
})

it('returns to the workspace from a challenge', async () => {
  vi.mocked(api.listPracticeChallenges).mockResolvedValue({ note, challenges: [challenge] })
  const leave = vi.fn()
  render(<PracticeChallenges onTryInWorkspace={leave} />)
  open()
  fireEvent.click(await screen.findByRole('button', { name: 'Try in the workspace' }))
  expect(leave).toHaveBeenCalledTimes(1)
})
