import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { FirstRunTour } from '../components/workspace/FirstRunTour'
import { AuthContext } from './AuthContext'

/**
 * The "What's where" overview and whether it is still on offer.
 *
 * The overview never opens by itself. Until someone has opened it or said
 * "Not now", it is offered (a small notice with a button) to a first-session
 * user on the Assistant home and at the start of the certification course.
 * Either choice is remembered for that person in this browser, so the offer
 * does not come back; the navigation bar's "What's where" button always opens it.
 */
interface WorkspaceTourValue {
  start: () => void
  /** True until this person has opened the overview or declined the offer. */
  offered: boolean
  dismissOffer: () => void
}

const WorkspaceTourContext = createContext<WorkspaceTourValue | null>(null)

const SEEN_PREFIX = 'vandalizer:orientation:seen:'
function readSeen(key: string) {
  try { return localStorage.getItem(key) === '1' } catch { return false }
}

export function WorkspaceTourProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  // With no auth provider at all (unit tests) the choice is kept under a
  // shared key; signed out, there is nobody to offer the overview to.
  const auth = useContext(AuthContext)
  const userId = auth ? auth.user?.user_id ?? null : 'local'
  const storageKey = userId ? `${SEEN_PREFIX}${userId}` : null
  // Choices made in this tab, by storage key; storage is the fallback so a
  // change of signed-in user reads that person's own choice.
  const [chosen, setChosen] = useState<Record<string, boolean>>({})
  const seen = storageKey ? chosen[storageKey] ?? readSeen(storageKey) : true
  const markSeen = useCallback(() => {
    if (!storageKey) return
    setChosen(previous => previous[storageKey] ? previous : { ...previous, [storageKey]: true })
    try { localStorage.setItem(storageKey, '1') } catch { /* Still hidden for this visit. */ }
  }, [storageKey])
  useEffect(() => {
    if (!storageKey) return
    const sync = (event: StorageEvent) => {
      if (event.key === storageKey && event.newValue === '1') setChosen(previous => ({ ...previous, [storageKey]: true }))
    }
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [storageKey])
  const start = useCallback(() => { markSeen(); setOpen(true) }, [markSeen])
  const value = useMemo(() => ({ start, offered: !seen, dismissOffer: markSeen }), [start, seen, markSeen])
  return <WorkspaceTourContext.Provider value={value}>
    {children}
    {open && <FirstRunTour onDismiss={() => setOpen(false)} />}
  </WorkspaceTourContext.Provider>
}

/** Opens the overview; null outside the provider. */
export function useWorkspaceTour() { return useContext(WorkspaceTourContext)?.start ?? null }

/** The overview's offer state; null outside the provider. */
export function useOrientationOffer() { return useContext(WorkspaceTourContext) }
