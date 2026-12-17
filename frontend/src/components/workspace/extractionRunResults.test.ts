import { describe, expect, it } from 'vitest'

import {
  CONFLICT_MARKER, conflictFields, expectedValuesFromRun, labelResults, markConflicts, mergeExpectedValues, warningsFromSnapshot,
} from './extractionRunResults'

const names: Record<string, string> = { sheet: 'budget.xlsx', pdf: 'award.pdf' }
const nameOf = (uuid: string) => names[uuid] ?? uuid

const inParts = (extra: Record<string, unknown> = {}) => ({
  document_uuid: 'sheet',
  title: 'budget.xlsx',
  codes: ['spreadsheet_read_in_parts'],
  text: 'this spreadsheet is too large to read in one piece, so it was read in 4 parts',
  ...extra,
})

describe('labelResults (#1280)', () => {
  it('names one result per document by the document it came from', () => {
    // A spreadsheet read in 4 parts comes back as one result, then the PDF's.
    expect(labelResults({
      count: 2, resultDocuments: ['sheet', 'pdf'], docUuids: ['sheet', 'pdf'], nameOf,
    })).toEqual(['budget.xlsx', 'award.pdf'])
  })

  it('keeps a document after a spreadsheet that listed its rows under its own name', () => {
    // Position would call the second row result "award.pdf".
    expect(labelResults({
      count: 4, resultDocuments: ['sheet', 'sheet', 'sheet', 'pdf'], docUuids: ['sheet', 'pdf'], nameOf,
    })).toEqual([
      'budget.xlsx · result 1 of 3', 'budget.xlsx · result 2 of 3', 'budget.xlsx · result 3 of 3', 'award.pdf',
    ])
  })

  it('does not shift names when a document returned nothing', () => {
    expect(labelResults({
      count: 1, resultDocuments: ['pdf'], docUuids: ['sheet', 'pdf'], nameOf,
    })).toEqual(['award.pdf'])
  })

  it('labels every result of a combined run as combined', () => {
    expect(labelResults({
      count: 1, resultDocuments: [null], docUuids: ['sheet', 'pdf'], nameOf, combinedLabel: 'Combined (2 docs)',
    })).toEqual(['Combined (2 docs)'])
  })

  it('trusts position only when an older server sends one result per document', () => {
    expect(labelResults({ count: 2, docUuids: ['sheet', 'pdf'], nameOf })).toEqual(['budget.xlsx', 'award.pdf'])
    expect(labelResults({ count: 3, docUuids: ['sheet', 'pdf'], nameOf })).toEqual(['Result 1', 'Result 2', 'Result 3'])
  })
})

describe('warningsFromSnapshot', () => {
  it('returns the caveats stored with a run', () => {
    expect(warningsFromSnapshot({ normalized: {}, document_warnings: [inParts()] })).toEqual([inParts()])
  })

  it('is empty for a snapshot without any', () => {
    expect(warningsFromSnapshot({ normalized: {} })).toEqual([])
    expect(warningsFromSnapshot(undefined)).toEqual([])
  })
})

describe('expectedValuesFromRun (#1280)', () => {
  it('takes the values of an ordinary run with no notice', () => {
    expect(expectedValuesFromRun({ results: [{ 'PI Name': 'Dr. Jane Smith', Total: null }] })).toEqual({
      values: { 'PI Name': 'Dr. Jane Smith', Total: 'N/A' },
    })
  })

  it('shows the read-in-parts notice with the values it fills', () => {
    const fill = expectedValuesFromRun({
      results: [{ 'PI Name': 'Dr. Jane Smith', 'Award Total': '987654.00' }],
      document_warnings: [inParts()],
    })
    expect(fill.values).toEqual({ 'PI Name': 'Dr. Jane Smith', 'Award Total': '987654.00' })
    expect(fill.notice).toMatch(/Check these values before relying on them/)
    expect(fill.notice).toMatch(/it was read in 4 parts/)
  })

  it('does not save a field the parts disagreed on, not even as N/A', () => {
    const fill = expectedValuesFromRun({
      results: [{ 'PI Name': 'Dr. Jane Smith', Vendor: null }],
      document_warnings: [inParts({ conflict_fields: ['Vendor'] })],
    })
    expect(fill.values).toEqual({ 'PI Name': 'Dr. Jane Smith' })
    expect(fill.notice).toMatch(/Not filled in, because the parts gave different values: Vendor/)
  })

  it('refuses a spreadsheet that came back as a list of row results', () => {
    const fill = expectedValuesFromRun({
      results: [{ Vendor: 'A' }, { Vendor: 'B' }, { Vendor: 'C' }],
      document_warnings: [inParts()],
    })
    expect(fill.values).toBeUndefined()
    expect(fill.error).toMatch(/came back as 3 separate results/)
  })

  it('reports a run with no results', () => {
    expect(expectedValuesFromRun({ results: [] }).error).toMatch(/returned no results/)
  })
})

describe('a run that says it produced no values', () => {
  it('proposes nothing, even with a result whose every field the parts disagreed on', () => {
    const fill = expectedValuesFromRun({
      results: [{ Vendor: null }],
      document_warnings: [inParts({ conflict_fields: ['Vendor'] })],
      error: 'Extraction returned no values.',
    })
    expect(fill.values).toBeUndefined()
    expect(fill.error).toBe('Extraction returned no values.')
  })
})

describe('mergeExpectedValues', () => {
  it('keeps a hand-entered value for a field the fill left out, and takes the filled ones', () => {
    expect(mergeExpectedValues({ Vendor: 'Acme (typed)', Sponsor: 'old' }, { Sponsor: 'NSF' })).toEqual({
      Vendor: 'Acme (typed)', Sponsor: 'NSF',
    })
  })
  it('works for a test case with no values yet', () => {
    expect(mergeExpectedValues(undefined, { Sponsor: 'NSF' })).toEqual({ Sponsor: 'NSF' })
  })
})

describe('conflict markers (#1280)', () => {
  const warnings = [inParts({ conflict_fields: ['Vendor'] }), { document_uuid: 'pdf', title: 'award.pdf', codes: ['x'], conflict_fields: ['Total'] }]
  it('takes the conflicts of the result\'s own document, or of all for a merged view', () => {
    expect([...conflictFields(warnings, 'sheet')]).toEqual(['Vendor'])
    expect([...conflictFields(warnings, null)].sort()).toEqual(['Total', 'Vendor'])
  })
  it('marks an empty conflicted field instead of showing N/A, and leaves values alone', () => {
    expect(markConflicts({ Vendor: 'N/A', Sponsor: 'N/A', Total: '5' }, new Set(['Vendor', 'Total']))).toEqual({
      Vendor: CONFLICT_MARKER, Sponsor: 'N/A', Total: '5',
    })
  })
})
