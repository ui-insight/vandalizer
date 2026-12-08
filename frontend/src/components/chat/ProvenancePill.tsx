import { AlertTriangle, BadgeCheck, CircleDashed, Handshake, PencilLine, Sparkles, Users } from 'lucide-react'
import type { ReactNode } from 'react'

/** What the server knows about an item before it is used in chat
 *  (backend `catalog_provenance.describe`). The wording is the server's. */
export interface Provenance {
  status: 'evaluated' | 'mixed' | 'weak' | 'outdated' | 'works' | 'tried' | 'not_useful' | 'working_copy' | 'sample' | 'unreviewed' | 'under_review'
  headline: string
  lines: string[]
  in_sample_library?: boolean
  credit?: string | null
  test_cases?: number | null
  tried_by?: number
  /** People or teams who saved their own copy and said it works for them. */
  kept_by?: number
}

const STATUSES = ['evaluated', 'mixed', 'weak', 'outdated', 'works', 'tried', 'not_useful', 'working_copy', 'sample', 'unreviewed', 'under_review']

const ICONS: Record<Provenance['status'], ReactNode> = {
  evaluated: <BadgeCheck size={15} aria-hidden="true" />,
  // Tested, and it did not do well: never the tick.
  mixed: <AlertTriangle size={15} aria-hidden="true" />,
  weak: <AlertTriangle size={15} aria-hidden="true" />,
  // Its score is about an earlier version; people tried it and did not find it useful.
  outdated: <AlertTriangle size={15} aria-hidden="true" />,
  not_useful: <AlertTriangle size={15} aria-hidden="true" />,
  // The office's own word about its own copy: not the examiner's tick.
  works: <Handshake size={15} aria-hidden="true" />,
  tried: <Users size={15} aria-hidden="true" />,
  working_copy: <PencilLine size={15} aria-hidden="true" />,
  sample: <Sparkles size={15} aria-hidden="true" />,
  unreviewed: <CircleDashed size={15} aria-hidden="true" />,
  under_review: <AlertTriangle size={15} aria-hidden="true" />,
}

/** The card's `provenance` value, or null when it isn't one this pill can show. */
export function readProvenance(value: unknown): Provenance | null {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  if (typeof raw.status !== 'string' || !STATUSES.includes(raw.status) || typeof raw.headline !== 'string') return null
  const lines = Array.isArray(raw.lines) ? raw.lines.filter((line): line is string => typeof line === 'string' && !!line) : []
  return { ...(raw as unknown as Provenance), lines }
}

/** The one fact worth reading without opening the pill. */
function brief(provenance: Provenance): string {
  const parts: string[] = []
  if (provenance.test_cases) parts.push(`${provenance.test_cases} ${provenance.test_cases === 1 ? 'example' : 'examples'}`)
  if (provenance.tried_by) parts.push(`tried by ${provenance.tried_by}`)
  if (provenance.kept_by) parts.push(`kept by ${provenance.kept_by}`)
  if (!parts.length && provenance.credit) parts.push(`by ${provenance.credit}`)
  return parts.join(' · ')
}

export function ProvenancePill({ provenance }: { provenance: Provenance }) {
  const detail = brief(provenance)
  return (
    <details className="provenance-pill" data-status={provenance.status}>
      <summary aria-label={`${provenance.headline}${detail ? `, ${detail}` : ''}. Show what is known about it`}>
        <span className="provenance-pill-icon">{ICONS[provenance.status]}</span>
        <span className="provenance-pill-headline">{provenance.headline}</span>
        {detail && <span className="provenance-pill-brief">{detail}</span>}
      </summary>
      {provenance.lines.length > 0 && (
        <ul aria-label="What is known about it">
          {provenance.lines.map(line => <li key={line}>{line}</li>)}
        </ul>
      )}
    </details>
  )
}
