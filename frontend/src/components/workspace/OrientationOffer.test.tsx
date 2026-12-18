import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ContextType, ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AuthContext } from '../../contexts/AuthContext'
import { WorkspaceTourProvider, useWorkspaceTour } from '../../contexts/WorkspaceTourContext'
import { CertProgressCard } from '../chat/CertificationCards'
import { OrientationOffer } from './OrientationOffer'

const workspace = vi.hoisted(() => ({ role: null as string | null }))
vi.mock('../../contexts/WorkspaceContext', () => ({
  useWorkspace: () => ({ sendChatMessage: vi.fn(), chatSplitOpen: false, setChatSplitOpen: vi.fn(), activeProjectRole: workspace.role }),
}))

/** Stands in for the navigation bar's button: the way back to the overview. */
function Reopen() {
  const open = useWorkspaceTour()
  return <button onClick={() => open?.()}>Reopen overview</button>
}

function as(userId: string | null, children: ReactNode) {
  const auth = { user: userId ? { user_id: userId } : null } as unknown as ContextType<typeof AuthContext>
  return <AuthContext.Provider value={auth}><WorkspaceTourProvider>{children}</WorkspaceTourProvider></AuthContext.Provider>
}

const offer = () => screen.queryByRole('complementary', { name: 'Overview of the workspace' })
const tour = () => screen.queryByRole('dialog')
const note = () => screen.queryByText(/The overview stays under What's where, at the bottom of the bar on the left\./)

beforeEach(() => { localStorage.clear(); workspace.role = null })

describe("the What's where offer", () => {
  it('suggests the overview without opening it, and opens it on request', async () => {
    const view = render(as('alice', <><OrientationOffer /><Reopen /></>))
    expect(offer()).toHaveTextContent('New here? See what each section is for and when you would use it.')
    expect(tour()).not.toBeInTheDocument()
    const open = screen.getByRole('button', { name: "See what's where" })
    open.focus(); fireEvent.click(open)
    expect(screen.getByRole('heading', { name: "What's where in Vandalizer" })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Skip tour' }))
    expect(tour()).not.toBeInTheDocument()
    // Having just seen the overview, they are not asked "New here?" again: the
    // offer collapses to a note on where it lives, which takes focus back.
    expect(offer()).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Not now' })).not.toBeInTheDocument()
    expect(note()).toHaveTextContent(/^The overview stays under/)
    await waitFor(() => expect(note()).toHaveFocus())
    // Seen once: not offered on the next visit, still reachable on request.
    view.unmount()
    render(as('alice', <><OrientationOffer /><Reopen /></>))
    expect(offer()).not.toBeInTheDocument()
    expect(tour()).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Reopen overview' }))
    expect(screen.getByRole('heading', { name: "What's where in Vandalizer" })).toBeInTheDocument()
  })

  it('can be declined: it says where the overview lives, keeps focus, and does not come back', async () => {
    const view = render(as('alice', <><OrientationOffer /><Reopen /></>))
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
    expect(tour()).not.toBeInTheDocument()
    expect(offer()).not.toBeInTheDocument()
    expect(note()).toHaveTextContent("No problem. The overview stays under What's where, at the bottom of the bar on the left.")
    await waitFor(() => expect(note()).toHaveFocus())
    // Focus announces the note; it is not a live region as well.
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    view.unmount()
    render(as('alice', <><OrientationOffer /><Reopen /></>))
    expect(offer()).not.toBeInTheDocument()
    expect(note()).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Reopen overview' }))
    expect(tour()).toBeInTheDocument()
  })

  it('is withdrawn everywhere at once', () => {
    render(as('alice', <><OrientationOffer /><OrientationOffer lead="New to Vandalizer?" /></>))
    expect(screen.getAllByRole('complementary', { name: 'Overview of the workspace' })).toHaveLength(2)
    fireEvent.click(screen.getAllByRole('button', { name: 'Not now' })[0])
    expect(offer()).not.toBeInTheDocument()
    expect(screen.getAllByText(/The overview stays under/)).toHaveLength(1)
  })

  it('follows a choice made in another tab', async () => {
    render(as('alice', <OrientationOffer />))
    expect(offer()).toBeInTheDocument()
    fireEvent(window, new StorageEvent('storage', { key: 'vandalizer:orientation:seen:alice', newValue: '1' }))
    await waitFor(() => expect(offer()).not.toBeInTheDocument())
  })

  it("remembers the choice per person, and offers nothing to someone signed out", () => {
    const first = render(as('alice', <OrientationOffer />))
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
    first.unmount()
    const second = render(as('bob', <OrientationOffer />))
    expect(offer()).toBeInTheDocument()
    second.unmount()
    const third = render(as('alice', <OrientationOffer />))
    expect(offer()).not.toBeInTheDocument()
    third.unmount()
    render(as(null, <OrientationOffer />))
    expect(offer()).not.toBeInTheDocument()
  })

  it('keeps the offer on screen while the overview it opened is still open', () => {
    render(as('alice', <OrientationOffer />))
    fireEvent.click(screen.getByRole('button', { name: "See what's where" }))
    expect(tour()).toBeInTheDocument()
    expect(offer()).toBeInTheDocument()
    expect(note()).not.toBeInTheDocument()
  })

  it('closes the overview when the session ends, and does not bring it back at the next sign-in', () => {
    const view = render(as('alice', <Reopen />))
    fireEvent.click(screen.getByRole('button', { name: 'Reopen overview' }))
    expect(tour()).toBeInTheDocument()
    view.rerender(as(null, <Reopen />))
    expect(tour()).not.toBeInTheDocument()
    view.rerender(as('alice', <Reopen />))
    expect(tour()).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Reopen overview' }))
    expect(tour()).toBeInTheDocument()
    view.rerender(as('bob', <Reopen />))
    expect(tour()).not.toBeInTheDocument()
  })

  it("does not carry one person's choice on this screen over to the next person to sign in", () => {
    const view = render(as('alice', <OrientationOffer />))
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
    expect(note()).toBeInTheDocument()
    view.rerender(as('bob', <OrientationOffer />))
    expect(note()).not.toBeInTheDocument()
    expect(offer()).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: "See what's where" }))
    expect(tour()).toBeInTheDocument()
    view.rerender(as('alice', <OrientationOffer />))
    expect(tour()).not.toBeInTheDocument()
    expect(offer()).not.toBeInTheDocument()
  })

  it('renders nothing where the overview is not available', () => {
    render(<OrientationOffer />)
    expect(offer()).not.toBeInTheDocument()
  })

  it('still withdraws the offer when the browser refuses to store the choice', () => {
    const blocked = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked') })
    try {
      render(as('alice', <OrientationOffer />))
      fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
      expect(offer()).not.toBeInTheDocument()
    } finally { blocked.mockRestore() }
  })
})

describe('the start of the certification course in chat', () => {
  const card = (completed: number, certified = false) => ({
    total_xp: 0, level: 'novice', certified, modules_completed: completed, modules_total: 2, next_module_id: certified ? null : completed > 0 ? 'foundations' : 'ai_literacy',
    modules: [
      { module_id: 'ai_literacy', title: 'AI Literacy', xp: 50, completed: completed > 0, stars: 0 },
      { module_id: 'foundations', title: 'Foundations', xp: 100, completed: certified, stars: 0 },
    ],
  })

  it('offers the overview beside "Start with" the first module, and opens it', () => {
    render(as('alice', <CertProgressCard content={card(0)} />))
    expect(screen.getByRole('button', { name: 'Start with AI Literacy' })).toBeInTheDocument()
    expect(offer()).toHaveTextContent('New to Vandalizer?')
    fireEvent.click(screen.getByRole('button', { name: "See what's where" }))
    expect(screen.getByRole('heading', { name: "What's where in Vandalizer" })).toBeInTheDocument()
  })

  it('does not offer it to a shared-in project viewer, who sees Chat only and has no button to reopen it', () => {
    workspace.role = 'viewer'
    render(as('alice', <CertProgressCard content={card(0)} />))
    expect(screen.getByRole('button', { name: 'Start with AI Literacy' })).toBeInTheDocument()
    expect(offer()).not.toBeInTheDocument()
  })

  it('does not offer it once a module is complete, after certification, or after it was declined', () => {
    const started = render(as('alice', <CertProgressCard content={card(1)} />))
    expect(screen.getByRole('button', { name: 'Continue: Foundations' })).toBeInTheDocument()
    expect(offer()).not.toBeInTheDocument()
    started.unmount()
    const certified = render(as('alice', <CertProgressCard content={card(2, true)} />))
    expect(offer()).not.toBeInTheDocument()
    certified.unmount()
    const fresh = render(as('alice', <CertProgressCard content={card(0)} />))
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
    fresh.unmount()
    render(as('alice', <CertProgressCard content={card(0)} />))
    expect(screen.getByRole('button', { name: 'Start with AI Literacy' })).toBeInTheDocument()
    expect(offer()).not.toBeInTheDocument()
  })
})
