import { AlertTriangle, BadgeCheck, CircleDashed, ExternalLink, FileSearch, Handshake, PencilLine, Sparkles, Users } from 'lucide-react'
import type { ReactNode } from 'react'

/** What the server knows about an item before it is used in chat
 *  (backend `catalog_provenance.describe`). The wording is the server's. */
/** An evaluation made outside this site (backend `external_evaluation_service.view`):
 *  someone else's result on their own documents, in their words. */
export interface OutsideEvaluation {
  uuid?: string
  issuer: string
  lines: string[]
  /** Empty for a record nobody here stands behind: its links are not shown. */
  links: { label: string; url: string }[]
  /** False when the evaluation is not about what runs here now. */
  current?: boolean
  /** Why not: the item was edited after it was evaluated… */
  changed?: boolean
  /** …or an optimizer result is applied here that they did not evaluate. */
  overridden?: boolean
  confirmed?: boolean
}

export interface Provenance {
  status: 'evaluated' | 'mixed' | 'weak' | 'outdated' | 'works' | 'evaluated_elsewhere' | 'tried' | 'not_useful' | 'working_copy' | 'sample' | 'unreviewed' | 'under_review'
  headline: string
  lines: string[]
  in_sample_library?: boolean
  credit?: string | null
  test_cases?: number | null
  tried_by?: number
  /** People or teams who saved their own copy and said it works for them. */
  kept_by?: number
  evaluations?: OutsideEvaluation[]
  /** Who evaluated it elsewhere, when that is all that is known about it. */
  evaluated_by?: string | null
}

const STATUSES = ['evaluated', 'mixed', 'weak', 'outdated', 'works', 'evaluated_elsewhere', 'tried', 'not_useful', 'working_copy', 'sample', 'unreviewed', 'under_review']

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
  // Someone else's result on their own documents: not the tick either.
  evaluated_elsewhere: <FileSearch size={15} aria-hidden="true" />,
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
  const lines = strings(raw.lines)
  return { ...(raw as unknown as Provenance), lines, evaluations: readEvaluations(raw.evaluations) }
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((line): line is string => typeof line === 'string' && !!line) : []
}

/** Only https links, whatever was sent: these open in a new tab. */
function readEvaluations(value: unknown): OutsideEvaluation[] {
  if (!Array.isArray(value)) return []
  return value.flatMap(entry => {
    if (!entry || typeof entry !== 'object') return []
    const raw = entry as Record<string, unknown>
    const lines = strings(raw.lines)
    if (typeof raw.issuer !== 'string' || !lines.length) return []
    const links = (Array.isArray(raw.links) ? raw.links : []).flatMap(link => {
      const { label, url } = (link ?? {}) as Record<string, unknown>
      return typeof label === 'string' && label && typeof url === 'string' && /^https:\/\/[^\s\\]+$/.test(url) ? [{ label, url }] : []
    })
    return [{ uuid: typeof raw.uuid === 'string' ? raw.uuid : undefined, issuer: raw.issuer, lines, links, current: raw.current !== false, changed: raw.changed === true, overridden: raw.overridden === true, confirmed: raw.confirmed === true }]
  })
}

/** The one fact worth reading without opening the pill. */
function brief(provenance: Provenance): string {
  const parts: string[] = []
  if (provenance.test_cases) parts.push(`${provenance.test_cases} ${provenance.test_cases === 1 ? 'example' : 'examples'}`)
  if (provenance.tried_by) parts.push(`tried by ${provenance.tried_by}`)
  if (provenance.kept_by) parts.push(`kept by ${provenance.kept_by}`)
  if (!parts.length && provenance.status === 'evaluated_elsewhere' && provenance.evaluated_by) parts.push(`by ${provenance.evaluated_by}`)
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
      {(provenance.evaluations ?? []).map((evaluation, index) => (
        <section key={evaluation.uuid ?? index} className="provenance-outside" aria-label={`Evaluation made elsewhere by ${evaluation.issuer}`}>
          <h4>Evaluated elsewhere{evaluation.overridden ? ' · without the optimizer result applied here' : evaluation.current === false ? ' · earlier version' : ''}</h4>
          <ul>
            {evaluation.lines.map(line => <li key={line}>{line}</li>)}
          </ul>
          {evaluation.links.length > 0 && (
            <p className="provenance-outside-links">
              {evaluation.links.map(link => (
                <a key={link.url} href={link.url} target="_blank" rel="noopener noreferrer">
                  {link.label}<ExternalLink size={12} aria-hidden="true" /><span className="sr-only"> (opens in a new tab)</span>
                </a>
              ))}
            </p>
          )}
        </section>
      ))}
    </details>
  )
}
