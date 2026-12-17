import { beforeEach, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ContextType, ReactNode } from 'react'
import type { CertificationProgress } from '../../types/certification'
import { AuthContext } from '../../contexts/AuthContext'
import { WorkspaceTourProvider } from '../../contexts/WorkspaceTourContext'

// The panel's course overview, where someone starts the certification course
// from the Activity badge, the account menu or the /certification address.
const state = vi.hoisted(() => ({ closePanel: vi.fn(), mode: 'floating' as string }))
const panelState: { progress: CertificationProgress | null } = { progress: null }

vi.mock('../../contexts/CertificationPanelContext', () => ({
  useCertificationPanelOptional: () => null,
  useCertificationPanel: () => ({
    isOpen: true, mode: state.mode, closePanel: state.closePanel, setMode: vi.fn(),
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

// The panel reads the user from useAuth (mocked above); the overview's
// provider reads AuthContext itself, so give it the same signed-in person.
function app(children: ReactNode) {
  const auth = { user: { user_id: 'alice' } } as unknown as ContextType<typeof AuthContext>
  return <AuthContext.Provider value={auth}><WorkspaceTourProvider>{children}</WorkspaceTourProvider></AuthContext.Provider>
}

const offer = () => screen.queryByRole('complementary', { name: 'Overview of the workspace' })
const note = () => screen.getByText(/The overview stays under What's where/)
const panel = () => document.querySelector<HTMLElement>('[data-cert-panel]')!
// jsdom does not move focus on Tab; focus-trap handles Tab itself only at the
// edges of the trap, and pulls focus back when it lands outside.
const tab = (shift = false) => fireEvent.keyDown(document.activeElement!, { key: 'Tab', code: 'Tab', keyCode: 9, shiftKey: shift })

beforeEach(() => { localStorage.clear(); state.closePanel.mockClear(); state.mode = 'floating'; panelState.progress = progress(false) })

it('offers the overview on the course overview before any module is complete, and opens it above the panel', () => {
  render(app(<CertificationPanel />))
  expect(screen.getByText('Training Modules')).toBeInTheDocument()
  expect(offer()).toHaveTextContent('New to Vandalizer?')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: "See what's where" }))
  // Remembered for the signed-in person, not under the no-auth test key.
  expect(localStorage.getItem('vandalizer:orientation:seen:alice')).toBe('1')
  expect(localStorage.getItem('vandalizer:orientation:seen:local')).toBeNull()
  const tour = screen.getByRole('dialog')
  expect(tour).toHaveAccessibleName("What's where in Vandalizer")
  // The panel is fixed at z-index 9000; the overview has to sit above it.
  expect(tour.closest('.fixed')?.className).toContain('z-[9500]')
  fireEvent.keyDown(tour, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  // Escape closed the overview only: the course is still open behind it.
  expect(state.closePanel).not.toHaveBeenCalled()
  expect(screen.getByText('Training Modules')).toBeInTheDocument()
})

it('does not offer it again once declined, or to someone who has completed a module', () => {
  const first = render(app(<CertificationPanel />))
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
  first.unmount()
  const second = render(app(<CertificationPanel />))
  expect(screen.getByText('Training Modules')).toBeInTheDocument()
  expect(offer()).not.toBeInTheDocument()
  second.unmount()
  localStorage.clear()
  panelState.progress = progress(true)
  render(app(<CertificationPanel />))
  expect(screen.getByText('Training Modules')).toBeInTheDocument()
  expect(offer()).not.toBeInTheDocument()
})

// The panel has its own focus trap when it fills the screen. The overview
// opens over it with a second trap; each must hold while it is on top, and
// the panel's must be live again once the overview closes.
it.each(['fullscreen', 'floating'])('keeps keyboard focus in the overview while it is open over the %s panel, then hands it back', async mode => {
  state.mode = mode
  render(app(<><button>Behind</button><CertificationPanel /></>))
  const behind = screen.getByRole('button', { name: 'Behind' })
  expect(panel()).toHaveAttribute('role', mode === 'fullscreen' ? 'dialog' : 'region')
  if (mode === 'fullscreen') await waitFor(() => expect(panel().contains(document.activeElement)).toBe(true))
  const open = screen.getByRole('button', { name: "See what's where" })
  act(() => open.focus())
  fireEvent.click(open)
  const tour = screen.getByRole('dialog', { name: "What's where in Vandalizer" })
  await waitFor(() => expect(screen.getByRole('heading', { name: "What's where in Vandalizer" })).toHaveFocus())

  // Tab wraps inside the overview at both ends.
  const next = screen.getByRole('button', { name: 'Next' })
  act(() => next.focus())
  tab()
  expect(screen.getByRole('button', { name: 'Dismiss tour' })).toHaveFocus()
  tab(true)
  expect(next).toHaveFocus()

  // Focus pushed to the panel behind, or the page behind that, comes back.
  for (const outside of [open, panel(), behind]) {
    act(() => { outside.focus() })
    await waitFor(() => expect(tour.contains(document.activeElement)).toBe(true))
  }

  fireEvent.click(screen.getByRole('button', { name: 'Next' }))
  expect(screen.getByRole('heading', { name: 'Chat' })).toHaveFocus()

  // Escape closes the overview only, and focus lands back inside the panel.
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
  expect(screen.queryByRole('dialog', { name: 'Chat' })).not.toBeInTheDocument()
  expect(state.closePanel).not.toHaveBeenCalled()
  expect(screen.getByText('Training Modules')).toBeInTheDocument()
  expect(offer()).not.toBeInTheDocument()
  await waitFor(() => expect(note()).toHaveFocus())
  expect(panel().contains(note())).toBe(true)

  if (mode === 'fullscreen') {
    // The panel's own trap is live again.
    act(() => { behind.focus() })
    await waitFor(() => expect(panel().contains(document.activeElement)).toBe(true))
  }
  fireEvent.keyDown(note(), { key: 'Escape' })
  expect(state.closePanel).toHaveBeenCalledTimes(1)
})

it('keeps focus inside the full-screen panel when the offer is declined', async () => {
  state.mode = 'fullscreen'
  render(app(<><button>Behind</button><CertificationPanel /></>))
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
  await waitFor(() => expect(note()).toHaveFocus())
  expect(panel().contains(note())).toBe(true)
  act(() => { screen.getByRole('button', { name: 'Behind' }).focus() })
  await waitFor(() => expect(panel().contains(document.activeElement)).toBe(true))
})
