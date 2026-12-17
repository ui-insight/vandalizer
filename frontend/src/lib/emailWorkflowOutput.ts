// A workflow result as an email draft (issue #1286). A result is a
// deliverable: a filled form, a letter, a summary someone will send on. The
// rules for a chat reply (emailChatReply) drop markdown freely, which cost a
// deliverable real text: a signature line of underscores, the "#" in
// "# of employees", every line above a "Subject:" field. So the text here is
// kept as written, with two exceptions that lose no words.

// "**Amount:**" is bold. "2**3**4" and "a ** b ** c" are arithmetic: the
// marks must hug their words and stand apart from the text around them.
const BOLD_RE = /(^|[\s(["'])\*\*(?=\S)([^*\n]+?)(?<=\S)\*\*(?=[\s).,;:!?"'\]]|$)/gm
const FENCE_RE = /^\s{0,3}```/
const HEADER_RE = /^\s*(to|subject)\s*:/i
const SUBJECT_RE = /^\s*subject\s*:\s*(\S.*)$/i

/** The text with its bold marks removed, outside code fences. Nothing else
 * is touched: headings keep their "#", underscores and "[Not provided: x]"
 * markers stay exactly as written, and blank lines are not closed up. */
function withoutBoldMarks(text: string): string {
  let fenced = false
  return text.split('\n').map(line => {
    if (FENCE_RE.test(line)) { fenced = !fenced; return line }
    return fenced ? line : line.replace(BOLD_RE, '$1$2')
  }).join('\n')
}

/** Subject and body for a workflow's text result.
 *
 * The subject is lifted only from an email header at the very top: "To:" and
 * "Subject:" lines, in either order, starting on the first line that is not
 * blank and followed by a blank line or the end. That Subject line leaves
 * the body, once. A "To:" line stays in the body, since no recipient is ever
 * taken from a result. A "Subject:" anywhere else is a field of the result,
 * and the whole text is kept. */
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
    subject = lines[first + at].match(SUBJECT_RE)![1].trim()
    lines.splice(first + at, 1)
  }
  // Blank lines around the text are dropped; those inside it are the form's own spacing.
  return { subject, body: lines.join('\n').replace(/^(?:[ \t]*\n)+/, '').trimEnd() }
}
