import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import type { CertificationProgress } from '../../types/certification'
import { WorkspaceTourProvider } from '../../contexts/WorkspaceTourContext'

// The panel's course overview, where someone starts the certification course
// from the Activity badge, the account menu or the /certification address.
const panelState: { progress: CertificationProgress | null } = { progress: null }

vi.mock('../../contexts/CertificationPanelContext', () => ({
  useCertificationPanelOptional: () => null,
  useCertificationPanel: () => ({
    isOpen: true, mode: 'floating', closePanel: vi.fn(), setMode: vi.fn(),
    progress: panelState.progress, course: undefined, programsRequest: 0,
    assessmentDestination: undefined, consumeAssessmentDestination: vi.fn(), loading: false,
    refresh: vi.fn().mockResolvedValue(undefined), refreshAfterWrite: vi.fn().mockResolvedValue(undefined),
    validate: vi.fn(), complete: vi.fn(), provision: vi.fn(), getExercise: vi.fn().mockResolvedValue(null), submitAssessment: vi.fn(),
  }),
}))
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ user: { user_id: 'alice' } }) }))
vi.mock('../../contexts/ToastContext', () => ({ useToast: () => ({ toast: vi.fn() }) }))
vi.mock('@tanstack/react-query', () => ({ useQueryClient: () => ({ invalidateQueries: vi.fn() }) }))
vi.mock('./ModuleDetail', () => ({ ModuleDetail: () => <p>Module detail</p> }))
vi.mock('./CelebrationOverlay', () => ({ CelebrationOverlay: () => null }))

import { CertificationPanel } from './CertificationPanel'

function progress(completed: boolean): CertificationProgress {
  return {
    id: 'p1', user_id: 'alice',
    modules: { foundations: { completed, stars: 0, completed_at: null, attempts: 0, xp_earned: 0 } },
    total_xp: 0, level: 'novice', certified: false, certified_at: null, last_activity_date: null, unlocked: true,
  }
}

const offer = () => screen.queryByRole('complementary', { name: 'Overview of the workspace' })

beforeEach(() => { localStorage.clear() })

it('offers the overview on the course overview before any module is complete, and opens it above the panel', () => {
  panelState.progress = progress(false)
  render(<WorkspaceTourProvider><CertificationPanel /></WorkspaceTourProvider>)
  expect(screen.getByText('Training Modules')).toBeInTheDocument()
  expect(offer()).toHaveTextContent('New to Vandalizer?')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: "See what's where" }))
  const tour = screen.getByRole('dialog')
  expect(tour).toHaveAccessibleName("What's where in Vandalizer")
  // The panel is fixed at z-index 9000; the overview has to sit above it.
  expect(tour.closest('.fixed')?.className).toContain('z-[9500]')
  fireEvent.keyDown(tour, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  // Escape closed the overview only: the course is still open behind it.
  expect(screen.getByText('Training Modules')).toBeInTheDocument()
})

it('does not offer it again once declined, or to someone who has completed a module', () => {
  panelState.progress = progress(false)
  const first = render(<WorkspaceTourProvider><CertificationPanel /></WorkspaceTourProvider>)
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
  first.unmount()
  const second = render(<WorkspaceTourProvider><CertificationPanel /></WorkspaceTourProvider>)
  expect(screen.getByText('Training Modules')).toBeInTheDocument()
  expect(offer()).not.toBeInTheDocument()
  second.unmount()
  localStorage.clear()
  panelState.progress = progress(true)
  render(<WorkspaceTourProvider><CertificationPanel /></WorkspaceTourProvider>)
  expect(screen.getByText('Training Modules')).toBeInTheDocument()
  expect(offer()).not.toBeInTheDocument()
})
