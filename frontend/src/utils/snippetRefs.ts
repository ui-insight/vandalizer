import type { Citation } from '../types/chat'

// A KB answer cites the snippets it used by number — "[S3]", "[S1, S3]" —
// because a filename can't say which of one document's several snippets was
// meant. The numbers mean nothing to a reader, so they are shown as the
// citation they stand for. Mirrors expand_snippet_refs in
// backend/app/services/kb_answer_grounding.py, which does the same to the
// stored answer.
// "[**S2**]": a model that bolds what it cites may bold the number too; and
// some write "(S1)", which otherwise stayed as text with no chip. A ref may
// carry its page, "[S1, p. 2]"; the page is not a snippet number.
const PAGE = String.raw`(?:\s*,\s*p{1,2}\.?\s*~?\s*\d+(?:\s*[–-]\s*\d+)?)?`
const BODY = String.raw`[*_]*\s*S\d+${PAGE}(?:\s*[,;]\s*S?\d+${PAGE})*\s*[*_]*`
const SNIPPET_REF_RE = new RegExp(String.raw`\[\s*${BODY}\s*\]|\(\s*${BODY}\s*\)`, 'gi')
// "[S1: notice.pdf, p. 2; S3: budget.xlsx]": every ref of the group is kept.
const HYBRID_SNIPPET_REF_RE = /\[\s*(S\d+):\s*[^\]]+\]/gi
// S-prefixed, or bare after a separator ("[S1, 3]"), never a page number.
const SNIPPET_NUMBER_RE = /(?:\bS|[,;]\s*S?)(\d+)\b/gi

export function snippetNumbers(ref: string): number[] {
  return [...ref.matchAll(SNIPPET_NUMBER_RE)].map(m => Number(m[1]))
}

export function normalizeHybridRefs(text: string): string {
  return text.replace(HYBRID_SNIPPET_REF_RE, (match, first: string) => {
    const refs = [...match.matchAll(/\b(S\d+)\s*:/gi)].map(m => m[1].toUpperCase())
    return `[${[...new Set(refs.length ? refs : [first.toUpperCase()])].join(', ')}]`
  })
}

export function expandSnippetRefs(text: string, citations: Citation[]): string {
  if (!citations.length) return text
  const byRef = new Map<number, Citation>()
  for (const c of citations) if (typeof c.ref === 'number') byRef.set(c.ref, c)
  if (!byRef.size) return text
  return normalizeHybridRefs(text).replace(SNIPPET_REF_RE, (match) => {
    const labels: string[] = []
    for (const n of snippetNumbers(match)) {
      const c = byRef.get(n)
      // A number no snippet carries is left as written, not erased.
      if (!c) return match
      labels.push(c.cite_label || c.document_title)
    }
    return `[Source: ${[...new Set(labels)].join('; ')}]`
  })
}

// Mark which snippets the finished answer cited. A citation without `used`
// predates the distinction and stays a source.
export function markUsed(citations: Citation[], usedRefs: number[]): Citation[] {
  const used = new Set(usedRefs)
  return citations.map(c => ({ ...c, used: typeof c.ref === 'number' ? used.has(c.ref) : true }))
}

export function isUsedCitation(c: Citation): boolean {
  return c.used !== false
}
