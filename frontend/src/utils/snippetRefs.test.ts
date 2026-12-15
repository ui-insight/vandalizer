import { describe, it, expect } from 'vitest'
import { expandSnippetRefs, markUsed, normalizeHybridRefs, snippetNumbers } from './snippetRefs'
import type { Citation } from '../types/chat'

const cites: Citation[] = [
  { document_title: 'PAPPG.pdf', ref: 1, cite_label: 'PAPPG.pdf, p. ~54' },
  { document_title: 'PAPPG.pdf', ref: 2, cite_label: 'PAPPG.pdf, p. ~139' },
  { document_title: 'NIH_GPS.pdf', ref: 3, cite_label: 'NIH_GPS.pdf, p. 88' },
]

describe('expandSnippetRefs', () => {
  it('shows a snippet number as the citation it stands for', () => {
    expect(expandSnippetRefs('Up to 12 months [S2].', cites))
      .toBe('Up to 12 months [Source: PAPPG.pdf, p. ~139].')
  })

  it('expands grouped references', () => {
    expect(expandSnippetRefs('Both agree [S1, S3].', cites))
      .toBe('Both agree [Source: PAPPG.pdf, p. ~54; NIH_GPS.pdf, p. 88].')
  })

  it('expands a number the model bolded or wrote in parentheses', () => {
    expect(expandSnippetRefs('Up to 12 months [**S2**].', cites))
      .toBe('Up to 12 months [Source: PAPPG.pdf, p. ~139].')
    expect(expandSnippetRefs('Up to 12 months (S2).', cites))
      .toBe('Up to 12 months [Source: PAPPG.pdf, p. ~139].')
  })

  it('leaves a number no snippet carries as written', () => {
    expect(expandSnippetRefs('Odd [S9].', cites)).toBe('Odd [S9].')
  })

  it('normalizes hybrid labels before expanding them', () => {
    const hybrid: Citation[] = [{ document_title: 'sponsor-amendment.pdf', ref: 1, cite_label: 'sponsor-amendment.pdf, p. 1' }]
    expect(expandSnippetRefs('Deadline [S1: sponsor-amendment.pdf, p. 1].', hybrid))
      .toBe('Deadline [Source: sponsor-amendment.pdf, p. 1].')
  })

  it('normalizes page locators inside snippet references', () => {
    const hybrid: Citation[] = [
      { document_title: 'sponsor-amendment.pdf', ref: 1, cite_label: 'sponsor-amendment.pdf, p. 1' },
      { document_title: 'sponsor-notice.pdf', ref: 4, cite_label: 'sponsor-notice.pdf, p. 2' },
    ]
    expect(expandSnippetRefs('Amended [S1, p. 1] and original [S1, p. 1; S4, p. 2].', hybrid))
      .toBe('Amended [Source: sponsor-amendment.pdf, p. 1] and original [Source: sponsor-amendment.pdf, p. 1; sponsor-notice.pdf, p. 2].')
  })

  it('leaves text alone when there are no numbered snippets', () => {
    expect(expandSnippetRefs('Plain [S1].', [])).toBe('Plain [S1].')
  })
})

describe('markUsed', () => {
  it('marks only the cited numbers as used', () => {
    expect(markUsed(cites, [2]).map(c => c.used)).toEqual([false, true, false])
  })

  it('marks everything unused when nothing was cited', () => {
    expect(markUsed(cites, []).every(c => c.used === false)).toBe(true)
  })
})

describe('snippet numbers (#1268 review)', () => {
  it('reads a page inside a ref as a page, not a snippet number', () => {
    expect(snippetNumbers('[S1, p. 2]')).toEqual([1])
    expect(expandSnippetRefs('Cap [S1, p. 2].', cites)).toBe('Cap [Source: PAPPG.pdf, p. ~54].')
  })

  it('keeps a bare number after a separator as the next snippet', () => {
    expect(snippetNumbers('[S1, 3]')).toEqual([1, 3])
    expect(expandSnippetRefs('Both [S1, 3].', cites)).toBe('Both [Source: PAPPG.pdf, p. ~54; NIH_GPS.pdf, p. 88].')
  })

  it('keeps every ref of a hybrid group', () => {
    expect(normalizeHybridRefs('Cap [S1: PAPPG.pdf, p. 54; S3: NIH_GPS.pdf].')).toBe('Cap [S1, S3].')
  })
})
