/** What the extraction editor does with a run's response, kept apart from the
 * panel so it can be tested: which document each result belongs to, and what
 * a test case may take from a run as its expected values (#1280). */
import type { DocumentWarning } from '../../api/extractions'

export const READ_IN_PARTS = 'spreadsheet_read_in_parts'

/** A name for each result of a run.
 *
 * A document can return no result or several (a spreadsheet read in parts
 * that lists its rows), so result *i* is not document *i*. The server says
 * which document each result came from (`result_documents`); the names follow
 * that. Without it (an older server), position is trusted only when there is
 * exactly one result per document. */
export function labelResults(opts: {
  count: number
  resultDocuments?: (string | null)[] | null
  docUuids: string[]
  nameOf: (uuid: string) => string
  /** Set for a combined-context run: every result is about all documents. */
  combinedLabel?: string | null
}): string[] {
  const { count, resultDocuments, docUuids, nameOf, combinedLabel } = opts
  if (combinedLabel) {
    return Array.from({ length: count }, (_, i) => (count === 1 ? combinedLabel : `${combinedLabel} · result ${i + 1} of ${count}`))
  }
  if (!resultDocuments || resultDocuments.length !== count) {
    if (count === docUuids.length) return docUuids.map(nameOf)
    return Array.from({ length: count }, (_, i) => `Result ${i + 1}`)
  }
  const perDocument = new Map<string, number>()
  for (const uuid of resultDocuments) {
    if (uuid) perDocument.set(uuid, (perDocument.get(uuid) ?? 0) + 1)
  }
  const seen = new Map<string, number>()
  return resultDocuments.map((uuid, i) => {
    if (!uuid) return `Result ${i + 1}`
    const total = perDocument.get(uuid) ?? 1
    const nth = (seen.get(uuid) ?? 0) + 1
    seen.set(uuid, nth)
    return total === 1 ? nameOf(uuid) : `${nameOf(uuid)} · result ${nth} of ${total}`
  })
}

/** The caveats stored with a run, for any place that shows its stored values. */
export function warningsFromSnapshot(snapshot: unknown): DocumentWarning[] {
  const warnings = (snapshot as { document_warnings?: unknown } | null | undefined)?.document_warnings
  return Array.isArray(warnings) ? (warnings as DocumentWarning[]) : []
}

export interface ExpectedValuesFill {
  /** The values to keep as the test case's expected values. */
  values?: Record<string, string>
  /** Said beside the values: how the document was read, what was left out. */
  notice?: string
  /** Why nothing was filled. */
  error?: string
}

/** What "Fill from extraction" may save as a test case's expected values.
 *
 * Expected values are ground truth, so a run's caveats are shown before they
 * are kept, a field the parts of a spreadsheet disagreed on is not saved as
 * a value (not even as "N/A": it was found, more than once, differently),
 * and a spreadsheet that came back as a list of row results has no single
 * set of values to save. */
export function expectedValuesFromRun(resp: {
  results?: unknown[]
  document_warnings?: DocumentWarning[]
  error?: string
}): ExpectedValuesFill {
  // The run says it produced no values (every field empty, or every field
  // one a spreadsheet's parts disagreed on): there is nothing to propose.
  if (resp.error) return { error: resp.error }
  const results = resp.results ?? []
  if (results.length === 0) {
    return { error: 'Extraction returned no results. Make sure the document has been processed.' }
  }
  const warnings = resp.document_warnings ?? []
  const inParts = warnings.filter(w => w.codes.includes(READ_IN_PARTS))
  const notice = warnings.map(w => w.text).filter(Boolean).join(' ') || undefined
  if (inParts.length > 0 && results.length > 1) {
    return {
      error: `This spreadsheet was too large to read in one piece and came back as ${results.length} separate results, `
        + 'so there is no single set of expected values to fill in. Enter the expected values by hand.',
    }
  }
  const first = results[0]
  if (typeof first !== 'object' || first === null) return { error: 'Extraction returned no results. Make sure the document has been processed.' }
  const conflicted = new Set(inParts.flatMap(w => w.conflict_fields ?? []))
  const values: Record<string, string> = {}
  for (const [k, v] of Object.entries(first as Record<string, unknown>)) {
    if (conflicted.has(k)) continue
    values[k] = v === null ? 'N/A' : String(v)
  }
  if (!notice) return { values }
  const left = conflicted.size > 0
    ? ` Not filled in, because the parts gave different values: ${[...conflicted].join(', ')}. Enter ${conflicted.size === 1 ? 'it' : 'them'} by hand.`
    : ''
  return { values, notice: `Check these values before relying on them: ${notice}.${left}` }
}

/** A test case's expected values after "Fill from extraction": the filled
 * values over the ones it had. A field the fill left out (one a
 * spreadsheet's parts disagreed on) keeps what was there, so a value typed by
 * hand is never deleted by a fill that could not say what it should be. */
export function mergeExpectedValues(
  existing: Record<string, string> | undefined,
  filled: Record<string, string>,
): Record<string, string> {
  return { ...(existing ?? {}), ...filled }
}

/** Shown in place of a value the parts of a spreadsheet disagreed on, in the
 * results and in exports, so it is not read as "not found". */
export const CONFLICT_MARKER = 'Conflicting values (see the note above)'

/** Fields left empty because a spreadsheet's parts disagreed on them, from
 * the run's caveats: those of one document, or of every document when the
 * values shown are a merged view (`docUuid` null). */
export function conflictFields(warnings: DocumentWarning[], docUuid: string | null): Set<string> {
  return new Set(
    warnings
      .filter(w => docUuid === null || w.document_uuid === docUuid)
      .flatMap(w => w.conflict_fields ?? []),
  )
}

/** The display values with every conflicted field that came back empty
 * marked as a conflict instead of showing as "N/A". */
export function markConflicts(values: Record<string, string>, conflicted: Set<string>): Record<string, string> {
  if (conflicted.size === 0) return values
  const marked = { ...values }
  for (const field of conflicted) {
    const value = marked[field]
    if (value === undefined || value === '' || value === 'N/A') marked[field] = CONFLICT_MARKER
  }
  return marked
}
