import { expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import type { LessonSection } from '../../types/certification'
import { LessonStepper } from './LessonStepper'

// #1283: a lesson added to a module a gated learner had already read sits
// before lessons they passed. Those stay open to reread; a lesson they have
// not read still opens only after the checks before it.

vi.mock('../../api/certification', () => ({
  markLessonRead: vi.fn(() => Promise.resolve({})),
  answerLessonCheck: vi.fn(() => Promise.resolve({})),
}))
vi.mock('../../api/certificationJourney', () => ({ observeCertificationJourney: vi.fn() }))
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ user: { user_id: 'learner' } }) }))
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast: vi.fn() }) }))
vi.mock('../../contexts/CertificationPanelContext', () => ({
  useCertificationPanelOptional: () => ({
    progress: {
      lesson_checks_required: { module: true },
      // Read before the new lesson was added after the first.
      lessons_read: { module: ['module.first', 'module.third'] },
    },
    noteLessonsRead: vi.fn(),
  }),
}))
vi.mock('./LessonContent', () => ({ LessonContent: ({ section }: { section: LessonSection }) => <h4>{section.title}</h4> }))

const check = { question: 'Q?', options: [{ text: 'A', correct: true, explanation: 'Yes' }, { text: 'B', correct: false, explanation: 'No' }] }
const lessons: LessonSection[] = [
  { id: 'module.first', revision: 1, title: 'First lesson', content: 'First body', variant: 'concept' },
  { id: 'module.new', revision: 1, title: 'New lesson', content: 'New body', variant: 'concept', knowledgeCheck: check },
  { id: 'module.third', revision: 1, title: 'Third lesson', content: 'Third body', variant: 'concept' },
  { id: 'module.fourth', revision: 1, title: 'Fourth lesson', content: 'Fourth body', variant: 'concept' },
]

it('reopens a lesson already passed past the new one, and keeps an unread one closed', () => {
  render(<LessonStepper lessons={lessons} moduleId="module" onGoToChallenge={vi.fn()} />)
  expect(screen.getByRole('button', { name: /^Lesson 2: New lesson$/ })).toBeEnabled()
  const third = screen.getByRole('button', { name: /^Lesson 3: Third lesson, passed$/ })
  expect(third).toBeEnabled()
  expect(screen.getByRole('button', { name: /^Lesson 4: Fourth lesson, opens after/ })).toBeDisabled()

  fireEvent.click(third)
  expect(screen.getByRole('heading', { name: 'Third lesson' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^Lesson 4: Fourth lesson/ }))
  expect(screen.queryByRole('heading', { name: 'Fourth lesson' })).not.toBeInTheDocument()
})
