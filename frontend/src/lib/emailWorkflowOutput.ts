// A workflow result as an email draft (issue #1286). A result is a
// deliverable: a filled form, a letter, a summary someone will send on. The
// rules for a chat reply (emailChatReply) drop markdown freely, which cost a
// deliverable real text: a signature line of underscores, the "#" in
// "# of employees", every line above a "Subject:" field. So the text here is
// kept as written, with two exceptions that lose no words.

import { mailtoUrl, MAILTO_SAFE_LENGTH } from './emailChatReply'

// "**Amount:**" is bold. "2**3**4" and "a ** b ** c" are arithmetic: the
// marks must hug their words and stand apart from the text around them.
const BOLD_RE = /(^|[\s(["'])\*\*(?=\S)([^*\n]+?)(?<=\S)\*\*(?=[\s).,;:!?"'\]]|$)/gm
const FENCE_RE = /^ {0,3}(`{3,}|~{3,})(.*)$/
const INDENTED_RE = /^(?: {4}|\t)/
// An inline code span: a run of backticks, closed by a run of the same length.
const CODE_SPAN_RE = /(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)/g
const HEADER_RE = /^\s*(to|subject)\s*:/i
const SUBJECT_RE = /^\s*subject\s*:\s*(\S.*)$/i

const unbold = (text: string) => text.replace(BOLD_RE, '$1$2')

/** The text with its bold marks removed. Code is left exactly as written,
 * since "**" there is an operator: a fenced block (``` or ~~~, closed only by
 * a fence of the same mark at least as long), a line indented four spaces or
 * a tab, and an inline `code span`. Nothing else is touched: headings keep
 * their "#", underscores and "[Not provided: x]" markers stay as written,
 * and blank lines are not closed up. */
function withoutBoldMarks(text: string): string {
  let fence: { mark: string; length: number } | null = null
  return text.split('\n').map(line => {
    const found = FENCE_RE.exec(line)
    if (fence) {
      if (found && found[1][0] === fence.mark && found[1].length >= fence.length && found[2].trim() === '') fence = null
      return line
    }
    // A backtick fence's info text holds no backtick; with one, it is a code span.
    if (found && !(found[1][0] === '`' && found[2].includes('`'))) {
      fence = { mark: found[1][0], length: found[1].length }
      return line
    }
    if (INDENTED_RE.test(line)) return line
    let out = ''
    let from = 0
    for (const span of line.matchAll(CODE_SPAN_RE)) {
      out += unbold(line.slice(from, span.index)) + span[0]
      from = span.index + span[0].length
    }
    return out + unbold(line.slice(from))
  }).join('\n')
}

/** Subject and body for a workflow's text result.
 *
 * The subject is lifted only from an email header at the very top: "To:" and
 * "Subject:" lines, in either order, starting on the first line that is not
 * blank and followed by a blank line or the end. That Subject line leaves
 * the body, once. A "To:" line stays in the body, since no recipient is ever
 * taken from a result. A "Subject:" anywhere else is a field of the result,
 * and the whole text is kept, as is a subject too long for an email link. */
export function emailDraftFromOutput(text: string): { subject: string; body: string } {
  const lines = withoutBoldMarks(text.replace(/\r\n?/g, '\n')).split('\n')
  const first = lines.findIndex(line => line.trim() !== '')
  if (first === -1) return { subject: '', body: '' }
  let end = first
  while (end < lines.length && HEADER_RE.test(lines[end])) end++
  const at = lines.slice(first, end).findIndex(line => SUBJECT_RE.test(line))
  const closed = end === lines.length || lines[end].trim() === ''
  let subject = ''
  if (at !== -1 && closed) {
    const found = lines[first + at].match(SUBJECT_RE)![1].trim()
    // A subject too long for a link stays in the body, which is copied whole;
    // lifted, it would be in neither the copy nor, reliably, the draft.
    if (mailtoUrl(found).length <= MAILTO_SAFE_LENGTH) {
      subject = found
      lines.splice(first + at, 1)
    }
  }
  // Blank lines around the text are dropped; those inside it are the form's own spacing.
  return { subject, body: lines.join('\n').replace(/^(?:[ \t]*\n)+/, '').trimEnd() }
}
