import { useEffect, useRef, useState } from 'react'
import { Compass } from 'lucide-react'
import { useOrientationOffer } from '../../contexts/WorkspaceTourContext'

/**
 * A non-blocking offer of the "What's where" overview, shown where a new
 * person is likely to need it (first-session home, start of certification).
 * It never opens the overview by itself, and once the overview has been opened
 * or the offer declined it is not shown again.
 */
export function OrientationOffer({ lead = 'New here?', className = '' }: { lead?: string; className?: string }) {
  const tour = useOrientationOffer()
  // What was chosen on this copy of the offer. It stays in place for the rest
  // of the visit so keyboard focus has somewhere to return to.
  const [acted, setActed] = useState<'opened' | 'declined' | null>(null)
  const noteRef = useRef<HTMLParagraphElement>(null)
  useEffect(() => { if (acted === 'declined') noteRef.current?.focus({ preventScroll: true }) }, [acted])
  if (!tour || (!tour.offered && !acted)) return null
  if (acted === 'declined') {
    return <p ref={noteRef} tabIndex={-1} role="status" className={`rounded-md px-1 text-sm text-gray-700 ${className}`}>
      No problem. The overview stays under What&apos;s where, at the bottom of the bar on the left.
    </p>
  }
  return <aside aria-label="Overview of the workspace" className={`flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-800 ${className}`}>
    <Compass size={16} aria-hidden="true" className="shrink-0 text-gray-600" />
    <p className="min-w-0 flex-1 basis-48"><strong>{lead}</strong> See what each section is for and when you would use it. It takes about two minutes.</p>
    <button type="button" className="min-h-9 rounded-md border border-gray-300 bg-white px-3 font-medium text-gray-900 hover:bg-gray-100" onClick={() => { setActed('opened'); tour.start() }}>See what&apos;s where</button>
    <button type="button" className="min-h-9 rounded-md px-2 text-gray-700 hover:bg-gray-100" onClick={() => { setActed('declined'); tour.dismissOffer() }}>Not now</button>
  </aside>
}
