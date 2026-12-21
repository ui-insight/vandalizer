import { describe, expect, it } from 'vitest'
import { CITATION_CHIP_CSS, SECTION_RE, citationLabel, citationLocator, findHighlights, injectCitationChips, matchCitation, matchSectionReference, normalizeCitation, renderCitedMarkdown, renderCitedText, withCitationChips } from './CitedMarkdown'
import type { WorkflowCitation } from '../../types/workflow'

const UG: WorkflowCitation = {
  document_title: '2 CFR Part 200 Subpart F -- Audit Requirements',
  page: 12,
  kb_title: 'OMB Uniform Guidance (2 CFR 200)',
  label: 'OMB Uniform Guidance (2 CFR 200) — 2 CFR Part 200 Subpart F -- Audit Requirements · p. 12',
  content: '§ 200.501 Audit requirements. A non-Federal entity that expends $1,000,000 or more…',
  chunk_id: 'ug-1', similarity: 0.83,
}
const OSP: WorkflowCitation = {
  document_title: 'APM 45.05 Cost Share',
  page: 3, page_end: 4,
  kb_title: 'UI OSP',
  label: 'UI OSP — APM 45.05 Cost Share · p. 3–4',
  content: 'Cost share commitments require approval by the dean…',
  chunk_id: 'osp-1',
}
const NO_PAGE: WorkflowCitation = {
  document_title: 'PAPPG.pdf',
  label: 'PAPPG.pdf',
  content_preview: 'old run, preview only',
}
const SOURCES = [UG, OSP, NO_PAGE]

describe('citationLabel / normalizeCitation', () => {
  it('rebuilds the label the backend uses when a run did not store one', () => {
    expect(citationLabel({ document_title: 'Subpart E', page: 40, kb_title: 'OMB UG' })).toBe('OMB UG — Subpart E · p. 40')
    expect(citationLabel({ document_title: 'Subpart E', page: 2, page_end: 3 })).toBe('Subpart E · p. 2–3')
  })

  it('makes dash, separator, and page-marker variations compare equal', () => {
    expect(normalizeCitation('OMB UG — Subpart E · p. 40')).toBe(normalizeCitation('OMB UG - Subpart E, page 40'))
    expect(normalizeCitation('Subpart E · p. ~40')).toBe(normalizeCitation('Subpart E · p. 40'))
  })
})

describe('chat\'s "Source:" citations', () => {
  const short = (title: string, label: string): WorkflowCitation => ({ document_title: title, label, chunk_id: label })

  it('drops the prefix when normalizing', () => {
    expect(normalizeCitation('Source: UG · part 3')).toBe('ug · part 3')
    expect(normalizeCitation('source:Subpart E · § 200.423')).toBe(normalizeCitation('Subpart E · § 200.423'))
  })

  it('matches a label whose title is too short for the title fallback', () => {
    const sources = [short('UG', 'UG · part 2'), short('UG', 'UG · part 3'), short('FAR', 'FAR · § 31.205-6')]
    expect(matchCitation('Source: UG · part 3', sources)).toBe(1)
    expect(matchCitation('Source: FAR · § 31.205-6', sources)).toBe(2)
  })

  it('chips every passage of a "[Source: a; b]" bracket', () => {
    const sources = [short('UG', 'UG · part 2'), short('UG', 'UG · part 3')]
    const html = injectCitationChips('<p>Both [Source: UG · part 2; UG · part 3].</p>', sources)
    expect(html.match(/class="kb-cite"/g)).toHaveLength(2)
  })
})

describe('matchCitation', () => {
  it('matches the label exactly as the model was shown it', () => {
    expect(matchCitation(UG.label!, SOURCES)).toBe(0)
    expect(matchCitation(OSP.label!, SOURCES)).toBe(1)
  })

  it('tolerates a dropped knowledge-base title and a different page marker', () => {
    expect(matchCitation('2 CFR Part 200 Subpart F -- Audit Requirements, page 12', SOURCES)).toBe(0)
    expect(matchCitation('APM 45.05 Cost Share · p. 4', SOURCES)).toBe(1)
  })

  it('does not link a citation whose page the passage does not cover', () => {
    expect(matchCitation('2 CFR Part 200 Subpart F -- Audit Requirements · p. 99', SOURCES)).toBeNull()
  })

  it('ignores ordinary bracketed text and bare numbers', () => {
    expect(matchCitation('sic', SOURCES)).toBeNull()
    expect(matchCitation('3', SOURCES)).toBeNull()
    expect(matchCitation('see Appendix B', SOURCES)).toBeNull()
  })

  it('matches a document with no page by title alone', () => {
    expect(matchCitation('PAPPG.pdf', SOURCES)).toBe(2)
  })

  it('tells passages of a pageless source apart by their part', () => {
    const part = (n: number): WorkflowCitation => ({
      document_title: 'Subpart E—Cost Principles', kb_title: 'OMB UG', chunk_id: `e${n}`,
      label: `OMB UG — Subpart E—Cost Principles · part ${n}`, content: `passage ${n}`,
    })
    const parts = [part(9), part(45)]
    expect(matchCitation('OMB UG — Subpart E—Cost Principles · part 45', parts)).toBe(1)
    // Copied without the knowledge-base title, the part still decides.
    expect(matchCitation('Subpart E—Cost Principles · part 45', parts)).toBe(1)
    expect(matchCitation('Subpart E—Cost Principles · part 7', parts)).toBeNull()
  })

  it('tells a whole-section passage apart by its section', () => {
    const chunk: WorkflowCitation = {
      document_title: 'Subpart E—Cost Principles', kb_title: 'OMB UG', chunk_id: 'e10',
      label: 'OMB UG — Subpart E—Cost Principles · part 11', content: '… § 200.405 Allocable costs.',
    }
    const section = (n: string): WorkflowCitation => ({
      document_title: 'Subpart E—Cost Principles', kb_title: 'OMB UG', chunk_id: `s${n}`,
      label: `OMB UG — Subpart E—Cost Principles · § ${n}`, content: `§ ${n} …`,
    })
    const sources = [chunk, section('200.404'), section('200.405')]
    expect(matchCitation('OMB UG — Subpart E—Cost Principles · § 200.405', sources)).toBe(2)
    expect(matchCitation('Subpart E—Cost Principles · §200.405', sources)).toBe(2)
    expect(matchCitation('Subpart E—Cost Principles · § 200.406', sources)).toBeNull()
    const far: WorkflowCitation = { document_title: 'Part 31', chunk_id: 'f', label: 'FAR — Part 31 · § 31.205-6' }
    expect(matchCitation('Part 31 · § 31.205-6', [far])).toBe(0)
  })

  it('tells apart sections that are not regulation numbers (GPS, PAPPG, 15 CFR supplements, CCL entries)', () => {
    const src = (title: string, locator: string): WorkflowCitation => ({
      document_title: title, kb_title: 'KB', chunk_id: `${title}${locator}`, label: `KB — ${title} · ${locator}`,
    })
    const gps = 'NIH Grants Policy Statement (FY 2026 revision) — Chapter 8: Administrative Requirements'
    const pappg = 'NSF PAPPG (NSF 24-1) — Chapter VII: Award Administration'
    const ear = 'PART 744—CONTROL POLICY: END-USER AND END-USE BASED'
    const sources = [
      src(gps, '8.1.2.4 · part 2'), src(gps, '8.1.2.5 · part 2'),
      src(pappg, 'VII.B.2.a'), src(pappg, 'VII.B.2.b'),
      src(ear, 'Supplement No. 4 to Part 744 · part 11'), src(ear, 'Supplement No. 6 to Part 744 · part 11'),
      src('PART 774—THE COMMERCE CONTROL LIST', 'ECCN 3A001 · part 1'),
    ]
    expect(matchCitation(`${gps} · 8.1.2.5 · part 2`, sources)).toBe(1)
    expect(matchCitation(`${pappg} · VII.B.2.b`, sources)).toBe(3)
    expect(matchCitation(`${pappg} · VII.B.2.c`, sources)).toBeNull()
    expect(matchCitation(`${ear}, supplement no. 6 to part 744, part 11`, sources)).toBe(5)
    expect(matchCitation(`${ear} · Supplement No. 5 to Part 744 · part 11`, sources)).toBeNull()
    expect(matchCitation('PART 774—THE COMMERCE CONTROL LIST · ECCN 3A002 · part 1', sources)).toBeNull()
  })

  it('tells apart the numbered revisions of a PAPPG supplement', () => {
    const supp = 'NSF PAPPG (NSF 24-1) — Supplement 1 (NSF 26-200)'
    const src = (locator: string): WorkflowCitation => ({
      document_title: supp, kb_title: 'KB', chunk_id: locator, label: `KB — ${supp} · ${locator}`,
    })
    const sources = [src('Supplement 1 item 13'), src('Supplement 1 item 11 · part 2'), src('Supplement 1 contacts')]
    expect(matchCitation(`${supp} · Supplement 1 item 13`, sources)).toBe(0)
    expect(matchCitation(`${supp} · Supplement 1 item 11 · part 2`, sources)).toBe(1)
    expect(matchCitation(`${supp} · Supplement 1 item 12`, sources)).toBeNull()
    expect(matchCitation(`${supp} · Supplement 1 item 11 · part 3`, sources)).toBeNull()
    expect(matchCitation(`${supp} · Supplement 1 contacts`, sources)).toBe(2)
  })

  it('tells the parts of a section apart, and a part from the whole section', () => {
    const part = (section: string, n: number): WorkflowCitation => ({
      document_title: 'Subpart D—Post Federal Award Requirements', kb_title: 'OMB UG', chunk_id: `d${section}-${n}`,
      label: `OMB UG — Subpart D—Post Federal Award Requirements · § ${section} · part ${n}`, content: `passage ${n}`,
    })
    const appendix: WorkflowCitation = {
      document_title: '2 CFR Part 200 — Appendices I–XII', chunk_id: 'a4',
      label: '2 CFR Part 200 — Appendices I–XII · Appendix III · part 4', content: 'C. Determination…',
    }
    const sources = [part('200.306', 2), part('200.307', 2), part('200.307', 3), appendix]
    expect(matchCitation('OMB UG — Subpart D—Post Federal Award Requirements · § 200.307 · part 2', sources)).toBe(1)
    expect(matchCitation('Subpart D—Post Federal Award Requirements · §200.307 · part 3', sources)).toBe(2)
    // A bare part, or the whole section, is none of them.
    expect(matchCitation('Subpart D—Post Federal Award Requirements · part 2', sources)).toBeNull()
    expect(matchCitation('Subpart D—Post Federal Award Requirements · § 200.307', sources)).toBeNull()
    expect(matchCitation('2 CFR Part 200 — Appendices I–XII · Appendix III · part 4', sources)).toBe(3)
    expect(matchCitation('2 CFR Part 200 — Appendices I–XII · Appendix III · part 5', sources)).toBeNull()
    expect(citationLocator(sources[1])).toBe('§ 200.307 · part 2')
    expect(citationLocator(appendix)).toBe('Appendix III · part 4')
  })
})

describe('injectCitationChips', () => {
  it('turns a matching citation into a chip and leaves the rest of the text alone', () => {
    const html = '<p>Audits are required above $1M [OMB Uniform Guidance (2 CFR 200) — 2 CFR Part 200 Subpart F -- Audit Requirements · p. 12].</p>'
    const out = injectCitationChips(html, SOURCES)
    expect(out).toContain('<button type="button" class="kb-cite" data-cite="0"')
    expect(out).toContain('<span class="kb-cite-n">1</span>')
    expect(out).toContain('<span class="kb-cite-label">2 CFR Part 200 Subpart F -- Audit Requirements · p. 12</span></button>.')
    expect(out).toMatch(/^<p>Audits are required above \$1M <button/)
  })

  it('splits several citations in one bracket into several chips', () => {
    const html = `<p>Both apply [${UG.label}; ${OSP.label}].</p>`
    const out = injectCitationChips(html, SOURCES)
    expect(out).toContain('data-cite="0"')
    expect(out).toContain('data-cite="1"')
  })

  it('leaves an unmatched bracket, code, and links untouched', () => {
    const html = '<p>See [Appendix B] and <code>[x]</code> and <a href="#">[link]</a>.</p>'
    expect(injectCitationChips(html, SOURCES)).toBe(html)
    const mixed = `<p>[${UG.label}; Appendix B]</p>`
    expect(injectCitationChips(mixed, SOURCES)).toBe(mixed)
  })

  it('escapes passage data rather than injecting it as HTML', () => {
    const nasty: WorkflowCitation = { document_title: '<img src=x onerror=alert(1)>', page: 1, label: 'evil · p. 1' }
    const out = injectCitationChips('<p>[evil · p. 1]</p>', [nasty])
    expect(out).not.toContain('<img')
    expect(out).toContain('&lt;img')
  })
})

describe('section references', () => {
  const SEC_407: WorkflowCitation = {
    document_title: 'Subpart E—Cost Principles', page: 40, kb_title: 'OMB Uniform Guidance (2 CFR 200)',
    label: 'OMB Uniform Guidance (2 CFR 200) — Subpart E—Cost Principles · p. 40', chunk_id: 's407',
    content: '§ 200.407 Prior written approval (prior approval). Under any given Federal award, the reasonableness…',
  }
  const MENTIONS_407: WorkflowCitation = {
    document_title: 'Subpart C—Pre-Federal Award Requirements', page: 12, chunk_id: 'c1',
    label: 'Subpart C—Pre-Federal Award Requirements · p. 12',
    content: 'The recipient must request prior approvals from the Federal agency (see § 200.407 and § 200.308).',
  }
  const NO_TEXT: WorkflowCitation = { document_title: 'preview only', label: 'x', content_preview: '…' }

  it('finds section numbers in prose, with or without a CFR prefix', () => {
    const text = 'Prior approval is governed by 2 CFR 200.407(a) and § 200.308; amount 1240.00.'
    expect([...text.matchAll(SECTION_RE)].map(m => [m[0], m[1]])).toEqual([
      ['2 CFR 200.407(a)', '200.407'], ['§ 200.308', '200.308'], ['1240.00', '1240.00'],
    ])
  })

  it('links a named section to the passage that is that section, not one that cites it', () => {
    expect(matchSectionReference('200.407', [MENTIONS_407, SEC_407])).toBe(1)
    expect(matchSectionReference('200.308', [MENTIONS_407, SEC_407])).toBe(0)
    expect(matchSectionReference('200.999', [MENTIONS_407, SEC_407])).toBeNull()
    expect(matchSectionReference('200.407', [NO_TEXT])).toBeNull()
  })

  it('adds a compact chip after the reference and keeps the reference text', () => {
    const html = '<p>Prior approval is governed by 2 CFR 200.407(a) and § 200.308.</p>'
    const out = injectCitationChips(html, [MENTIONS_407, SEC_407])
    expect(out).toContain('2 CFR 200.407(a)<button type="button" class="kb-cite kb-cite-ref" data-cite="1"')
    expect(out).toContain('§ 200.308<button type="button" class="kb-cite kb-cite-ref" data-cite="0"')
    expect(out).toContain('<span class="kb-cite-n">2</span></button> and ')
  })

  it('does not link a number that is not a section in any passage', () => {
    const html = '<p>Amount 1240.00 on 2025-03-14; see 45 CFR 46.101.</p>'
    expect(injectCitationChips(html, [SEC_407])).toBe(html)
  })

  it('does not turn a bare figure into a chip because a passage contains the same number', () => {
    const RATE: WorkflowCitation = {
      document_title: 'F&A Rate Agreement', page: 2, chunk_id: 'r1', label: 'F&A Rate Agreement · p. 2',
      content: 'The negotiated on-campus research rate is 52.5 percent of MTDC.',
    }
    expect(injectCitationChips('<p>Charged at 52.5% of MTDC.</p>', [RATE])).toBe('<p>Charged at 52.5% of MTDC.</p>')
    // Named as a section, the same number links only to a passage that is one.
    expect(matchSectionReference('52.5', [RATE], { requireMarker: true })).toBeNull()
    expect(matchSectionReference('200.407', [SEC_407], { requireMarker: true })).toBe(0)
  })

  it('leaves a bracket citation alone when it already contains the section', () => {
    const html = `<p>Rule [${SEC_407.label}] applies.</p>`
    const out = injectCitationChips(html, [SEC_407])
    expect(out.match(/<button /g)).toHaveLength(1)
    expect(out).not.toContain('kb-cite-ref')
  })

  it('deduplicates consecutive identical citation chips separated by period or comma cleanly', () => {
    const html = `<p>Submitted via Research.gov [Source: ${UG.label}]. [Source: ${UG.label}]</p>`
    const out = injectCitationChips(html, SOURCES)
    expect(out.match(/class="kb-cite"/g)).toHaveLength(1)
    expect(out).toMatch(/<\/button>\.<\/p>$/)

    const commaHtml = `<p>Audits apply [Source: ${UG.label}], [Source: ${UG.label}].</p>`
    const commaOut = injectCitationChips(commaHtml, SOURCES)
    expect(commaOut.match(/<button /g)).toHaveLength(1)
    expect(commaOut).not.toContain(',.')
    expect(commaOut).toMatch(/<\/button>\.<\/p>$/)
  })

  it('preserves unverified warnings and checked chips over unchecked duplicates', () => {
    const html = `<p>Audits are required above $1M <button type="button" class="kb-cite kb-cite-unverified" data-cite="0" data-check="0"><span class="kb-cite-n">?</span></button>. [Source: ${UG.label}]</p>`
    const out = injectCitationChips(html, SOURCES)
    expect(out.match(/<button /g)).toHaveLength(1)
    expect(out).toContain('kb-cite-unverified')

    const reverseHtml = `<p>Audits are required above $1M [Source: ${UG.label}]. <button type="button" class="kb-cite kb-cite-unverified" data-cite="0" data-check="0"><span class="kb-cite-n">?</span></button></p>`
    const reverseOut = injectCitationChips(reverseHtml, SOURCES)
    expect(reverseOut.match(/<button /g)).toHaveLength(1)
    expect(reverseOut).toContain('kb-cite-unverified')
    expect(reverseOut).toContain('above $1M. <button ')
    expect(reverseOut).not.toContain(' .')
  })

  it('matches Source filename brackets carrying page-not-supplied notes without dropping unknown S-refs', () => {
    const mentionFirst: WorkflowCitation = {
      document_title: 'Subpart E—Cost Principles', page: 10, kb_title: 'OMB Uniform Guidance (2 CFR 200)',
      label: 'OMB Uniform Guidance (2 CFR 200) — Subpart E—Cost Principles · p. 10', chunk_id: 'm407',
      content: 'See § 200.407 for prior approval rules.',
    }
    const html = '<p>Equipment rule [Source filename: Subpart E — Cost Principles; § 200.407; page not supplied in retrieved excerpt].</p>'
    // Heading passage (SEC_407, index 1) beats mention-only passage (mentionFirst, index 0).
    const out = injectCitationChips(html, [mentionFirst, SEC_407])
    expect(out.match(/class="kb-cite"/g)).toHaveLength(1)
    expect(out).toContain('data-cite="1"')
    expect(out).not.toContain('page not supplied')

    const sec439: WorkflowCitation = {
      document_title: 'Subpart E—Cost Principles',
      kb_title: 'OMB Uniform Guidance (2 CFR 200)',
      label: 'OMB Uniform Guidance (2 CFR 200) — Subpart E—Cost Principles · § 200.439',
      chunk_id: 's439',
      content: '§ 200.439 Equipment and other capital expenditures.',
    }
    const liveHtml = '<p>Special-purpose equipment [S11; source filename: Subpart E—Cost Principles; § 200.439; page not supplied in retrieved excerpt].</p>'
    const liveOut = injectCitationChips(liveHtml, [sec439])
    expect(liveOut.match(/class="kb-cite"/g)).toHaveLength(1)
    expect(liveOut).not.toContain('page not supplied')

    // Never silently drop a stray unknown S-ref in a multi-source bracket.
    const unknownRef = `<p>[Source: ${UG.label}; S99]</p>`
    expect(injectCitationChips(unknownRef, SOURCES)).toBe(unknownRef)
  })
})

describe('renderCitedMarkdown', () => {
  it('renders markdown and then chips', () => {
    const out = renderCitedMarkdown(`**Cost share** is required [${OSP.label}].`, SOURCES)
    expect(out).toContain('<strong>Cost share</strong>')
    expect(out).toContain('data-cite="1"')
  })

  it('is plain sanitized markdown when there are no sources', () => {
    expect(renderCitedMarkdown('a [b] c', [])).toBe('<p>a [b] c</p>\n')
  })

  it('keeps model HTML sanitized next to a chip', () => {
    const out = renderCitedMarkdown(`<img src=x onerror="alert(1)"> Cost share [${OSP.label}].`, SOURCES)
    expect(out).toContain('data-cite="1"')
    expect(out).not.toContain('onerror')
  })
})

describe('findHighlights / citationLocator', () => {
  const passage = 'based on §§ 200.402 through 200.411.\n\n§ 200.404 Reasonable costs.\n\nA cost is reasonable if it does not exceed an amount that a prudent person would incur.'

  it('finds a verified excerpt across line breaks, dash and quote styles', () => {
    const [[a, b]] = findHighlights(passage, ['A cost is reasonable if it does not   exceed an amount'])
    expect(passage.slice(a, b)).toBe('A cost is reasonable if it does not exceed an amount')
    expect(findHighlights('the pre‑award costs “as approved”', ['pre-award costs "as approved"'])).toEqual([[4, 33]])
  })

  it('highlights each piece of an excerpt joined by an ellipsis', () => {
    const r = findHighlights(passage, ['§ 200.404 Reasonable costs. … a prudent person would incur'])
    expect(r.map(([a, b]) => passage.slice(a, b))).toEqual(['§ 200.404 Reasonable costs.', 'a prudent person would incur'])
  })

  it('merges overlapping excerpts and ignores ones not in the passage', () => {
    expect(findHighlights(passage, ['Reasonable costs.', '§ 200.404 Reasonable', 'not in here'])).toEqual([[38, 65]])
  })

  it('names a pageless passage by its part', () => {
    expect(citationLocator({ document_title: 'Subpart E', label: 'OMB UG — Subpart E · part 46' })).toBe('part 46')
    expect(citationLocator({ document_title: 'x.pdf', page: 4, label: 'x.pdf · p. 4' })).toBe('p. 4')
    expect(citationLocator({ document_title: 'x' })).toBeNull()
  })

  it('names a whole-section passage by its section, with its pages when it has them', () => {
    expect(citationLocator({ document_title: 'Subpart E', label: 'OMB UG — Subpart E · § 200.405' })).toBe('§ 200.405')
    expect(citationLocator({ document_title: 'UG.pdf', page: 7, page_end: 8, label: 'UG.pdf · § 200.405' })).toBe('§ 200.405 · p. 7–8')
    expect(citationLocator({ document_title: 'Part 31', label: 'Part 31 · § 31.205-6' })).toBe('§ 31.205-6')
  })

  it('marks a section chip with the section it names', () => {
    const SEC: WorkflowCitation = { document_title: 'Subpart E', label: 'Subpart E · part 46', content: '§ 200.421 Advertising and public relations.' }
    const out = injectCitationChips('<p>See 2 CFR 200.421.</p>', [SEC])
    expect(out).toContain('data-section="200.421"')
  })
})

describe('renderCitedText', () => {
  it('escapes the text, keeps it as written, and still adds chips', () => {
    const json = `{\n  "result": "<b>Allowable</b> [${OSP.label}]"\n}`
    const out = renderCitedText(json, SOURCES)
    expect(out).toContain('&lt;b&gt;Allowable&lt;/b&gt;')
    expect(out).toContain('{\n  "result"')
    expect(out).toContain('data-cite="1"')
  })
})

describe('bold markdown inside citations and parenthetical edition fallback', () => {
  const PAPPG_X_8: WorkflowCitation = {
    document_title: 'NSF PAPPG (NSF 24-1) — Chapter X: Allowability of Costs',
    label: 'NSF PAPPG (NSF 24-1) — Chapter X: Allowability of Costs · part 8',
    chunk_id: 'pappg-x-8',
    content: 'Equipment identified in the approved NSF budget...',
  }
  const PAPPG_IX_22: WorkflowCitation = {
    document_title: 'NSF PAPPG (NSF 24-1) — Chapter IX: Recipient Standards',
    label: 'NSF PAPPG (NSF 24-1) — Chapter IX: Recipient Standards · part 22',
    chunk_id: 'pappg-ix-22',
    content: 'Equipment must also be necessary...',
  }
  const SUBPART_E_439: WorkflowCitation = {
    document_title: 'Subpart E—Cost Principles',
    label: 'Subpart E—Cost Principles · § 200.439',
    chunk_id: 'ug-439',
    content: '§ 200.439 Equipment and other capital expenditures.',
  }
  const PAPPG_23_X_8: WorkflowCitation = {
    document_title: 'NSF PAPPG (NSF 23-1) — Chapter X: Allowability of Costs',
    label: 'NSF PAPPG (NSF 23-1) — Chapter X: Allowability of Costs · part 8',
    chunk_id: 'pappg-23-x-8',
    content: 'Prior edition text...',
  }

  it('chips bold-formatted bracketed citations without injecting a nested section chip', () => {
    const md = (
      'Special-purpose equipment needs approval [Source: **Subpart E—Cost Principles**, § 200.439].\n\n'
      + 'Budget approval covers listed items [Source: **NSF PAPPG — Chapter X: Allowability of Costs**, part 8] '
      + 'and equipment must be necessary [Source: **NSF PAPPG — Chapter IX: Recipient Standards**, part 22].'
    )
    const out = renderCitedMarkdown(md, [SUBPART_E_439, PAPPG_X_8, PAPPG_IX_22])
    expect(out.match(/class="kb-cite"/g)).toHaveLength(3)
    expect(out).not.toContain('kb-cite-ref')
    expect(out).not.toContain('[Source:')
    expect(out).toContain('data-cite="0"')
    expect(out).toContain('data-cite="1"')
    expect(out).toContain('data-cite="2"')
  })

  it('leaves non-matching bold brackets and prose before an unclosed bracket untouched', () => {
    const out = renderCitedMarkdown('Keep [**not a source**] formatted.', [SUBPART_E_439])
    expect(out).toContain('[<strong>not a source</strong>]')
    expect(out).not.toContain('kb-cite')

    const unclosed = injectCitationChips(
      '<p>See [note <strong>important</strong> [Source: Subpart E—Cost Principles, § 200.439].</p>',
      [SUBPART_E_439],
    )
    expect(unclosed).toContain('<strong>important</strong>')
    expect(unclosed).toContain('data-cite="0"')
  })

  it('preserves unverified claim-check warnings for bold **Source:** and italic _Title_ citations', () => {
    const checks = [
      {
        claim: 'Budget approval covers listed items',
        citations: ['**Source:** NSF PAPPG — Chapter X: Allowability of Costs, part 8'],
        cites: [0],
        status: 'unverified' as const,
      },
      {
        claim: 'Special-purpose equipment needs approval',
        citations: ['Source: _Subpart E—Cost Principles_, § 200.439'],
        cites: [0],
        status: 'unverified' as const,
      },
    ]
    const out1 = injectCitationChips(
      '<p>Budget approval covers listed items [<strong>Source:</strong> NSF PAPPG — Chapter X: Allowability of Costs, part 8].</p>',
      [PAPPG_X_8],
      checks,
    )
    expect(out1).toContain('kb-cite-unverified')
    expect(out1).toContain('>?</')

    const out2 = injectCitationChips(
      '<p>Special-purpose equipment needs approval [Source: <em>Subpart E—Cost Principles</em>, § 200.439].</p>',
      [SUBPART_E_439],
      checks,
    )
    expect(out2).toContain('kb-cite-unverified')
    expect(out2).toContain('>?</')
  })

  it('rejects conflicting parentheticals (any length), short-title false positives, and ambiguous multi-edition sources', () => {
    expect(matchCitation('Source: NSF PAPPG — Chapter X: Allowability of Costs, part 8', [PAPPG_X_8])).toBe(0)
    expect(matchCitation('Source: _Subpart E—Cost Principles_·§ 200.439', [SUBPART_E_439])).toBe(0)
    expect(matchCitation('Source: _Subpart E_—_Cost Principles_, § 200.439', [SUBPART_E_439])).toBe(0)
    expect(matchCitation('Source: "_Subpart E—Cost Principles_", § 200.439', [SUBPART_E_439])).toBe(0)
    expect(matchCitation('Source: _Subpart E_·_§ 200.439_', [SUBPART_E_439])).toBe(0)
    expect(normalizeCitation('Source: _Subpart E_—_Cost Principles_, § 200.439')).toBe(
      normalizeCitation('Source: Subpart E—Cost Principles, § 200.439'),
    )
    expect(matchCitation('Source: my_budget_file.pdf, p. 2', [{ document_title: 'my_budget_file.pdf', page: 2, label: 'my_budget_file.pdf · p. 2' }])).toBe(0)
    // Short stripped title must never substring-match an unrelated document title.
    expect(matchCitation('Source: University Travel Policy, p. 1', [{ document_title: 'Policy (Rev 2)', page: 1, label: 'Policy (Rev 2) · p. 1' }])).toBeNull()
    // Conflicting edition in citation (short or >40 chars) must never match NSF 24-1.
    expect(matchCitation('Source: NSF PAPPG (NSF 23-1) — Chapter X: Allowability of Costs, part 8', [PAPPG_X_8])).toBeNull()
    expect(matchCitation('Source: NSF PAPPG — Chapter X: Allowability of Costs (NSF 23-1 Previous Version Effective January 2023), part 8', [PAPPG_X_8])).toBeNull()
    // Ambiguous when both NSF 23-1 and NSF 24-1 are present and citation omits edition.
    expect(matchCitation('Source: NSF PAPPG — Chapter X: Allowability of Costs, part 8', [PAPPG_23_X_8, PAPPG_X_8])).toBeNull()
  })

  it('marks only dedicated flat citation-only table cells through DOMPurify and scopes 4-column table CSS', () => {
    const html = [
      '<table><thead><tr><th>Topic</th><th>Question</th><th>Brief finding</th><th>Short citation</th></tr></thead><tbody>',
      `<tr><td>Equipment</td><td>Prior approval?</td><td class="kb-cite-cell">Governed by 2 CFR 200.439 and [Source: ${SUBPART_E_439.label}].</td><td>[Source: ${SUBPART_E_439.label}].</td></tr>`,
      `<tr><td>Multi</td><td>Two sources?</td><td>See 2 CFR 200.439 for details.</td><td>[Source: ${SUBPART_E_439.label}; ${PAPPG_X_8.label}]</td></tr>`,
      `<tr><td>Link</td><td>Mixed?</td><td>2 CFR 200.439</td><td><a href="#">Open</a> [Source: ${SUBPART_E_439.label}]</td></tr>`,
      `<tr><td>List</td><td>Nested?</td><td>Indented list</td><td><ul><li>[Source: ${SUBPART_E_439.label}]</li></ul></td></tr>`,
      '<tr><td>Gap</td><td>Campus rate?</td><td>Not covered in KB.</td><td>None in KB</td></tr>',
      '</tbody></table>',
    ].join('')
    // Exercise full DOMPurify-sanitized entry points (withCitationChips & renderCitedMarkdown).
    const out = withCitationChips(html, [SUBPART_E_439, PAPPG_X_8])
    const doc = new DOMParser().parseFromString(out, 'text/html')
    const rows = Array.from(doc.querySelectorAll('tbody tr'))
    // Row 0: spoofed kb-cite-cell on prose col 3 is stripped; col 4 with trailing period IS kb-cite-cell.
    expect(rows[0].children[2].classList.contains('kb-cite-cell')).toBe(false)
    expect(rows[0].children[3].classList.contains('kb-cite-cell')).toBe(true)
    // Row 1: col 3 prose with .kb-cite-ref -> NOT kb-cite-cell; col 4 two full chips -> IS kb-cite-cell.
    expect(rows[1].children[2].classList.contains('kb-cite-cell')).toBe(false)
    expect(rows[1].children[3].classList.contains('kb-cite-cell')).toBe(true)
    // Row 2: col 3 only section ref -> NOT kb-cite-cell; col 4 has an <a> link -> NOT kb-cite-cell.
    expect(rows[2].children[2].classList.contains('kb-cite-cell')).toBe(false)
    expect(rows[2].children[3].classList.contains('kb-cite-cell')).toBe(false)
    // Row 3: indented <ul><li> inside td -> NOT kb-cite-cell (avoids horizontal overflow).
    expect(rows[3].children[3].classList.contains('kb-cite-cell')).toBe(false)
    // Row 4: plain text gap cell -> NOT kb-cite-cell.
    expect(rows[4].children[3].classList.contains('kb-cite-cell')).toBe(false)

    // Pre-existing kb-cite-cell is stripped even when sources is empty.
    const strippedEmpty = withCitationChips('<table><tbody><tr><td class="kb-cite-cell">Prose</td></tr></tbody></table>', [])
    expect(strippedEmpty).not.toContain('kb-cite-cell')

    // Markdown table path preserves kb-cite-cell through DOMPurify too.
    const mdOut = renderCitedMarkdown(
      `| A | B | C | D |\n|---|---|---|---|\n| 1 | 2 | Prose 2 CFR 200.439 | [Source: ${SUBPART_E_439.label}] |`,
      [SUBPART_E_439],
    )
    expect(mdOut).toContain('<td class="kb-cite-cell"><button')

    // CSS must scope 4+-column cell narrowing strictly to direct rows inside
    // .kb-cited-root td.kb-cite-cell, with font-size-safe calc() max-width and
    // vertical clearance for wrapped multi-chip cells.
    expect(CITATION_CHIP_CSS).toContain('td.kb-cite-cell { max-width: calc(11.5rem + 28px); line-height: 1.85; }')
    expect(CITATION_CHIP_CSS).toContain('margin: 2px 2px;')
    expect(CITATION_CHIP_CSS).toContain('table:has(> :is(thead, tbody, tfoot) > tr > :nth-child(4), > tr > :nth-child(4))')
    expect(CITATION_CHIP_CSS).not.toContain(':has(.kb-cite)')
    expect(CITATION_CHIP_CSS).not.toMatch(/td\.kb-cite-cell\s*\{[^}]*(?<!-)\bwidth:/)
  })
})
