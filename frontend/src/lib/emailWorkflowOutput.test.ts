import { describe, expect, it } from 'vitest'
import { emailDraftFromOutput } from './emailWorkflowOutput'
import { mailtoUrl, MAILTO_SAFE_LENGTH } from './emailChatReply'

const whole = (text: string) => ({ subject: '', body: text })

// A workflow result is a deliverable: its text is not lost or rewritten on
// the way to the draft (review of #1324).
describe('emailDraftFromOutput', () => {
  it('lifts a Subject line that opens the result, and removes it once', () => {
    expect(emailDraftFromOutput('Subject: Award set up\n\nDear X,\nBody\nSubject: Two'))
      .toEqual({ subject: 'Award set up', body: 'Dear X,\nBody\nSubject: Two' })
    expect(emailDraftFromOutput('\n\n**Subject:** Award set up\n\nDear X,'))
      .toEqual({ subject: 'Award set up', body: 'Dear X,' })
  })

  it('keeps every line when Subject is a field further down', () => {
    const summary = '# Award Summary\n\nSponsor: NSF\nPI: Dr. Okafor\nSubject: Climate modeling\nAmount: $148,500'
    expect(emailDraftFromOutput(summary)).toEqual(whole(summary))
    expect(emailDraftFromOutput('# Award Summary\n\n**Sponsor:** NSF\n**PI:** Dr. Okafor\n**Subject:** Climate modeling\n**Amount:** $148,500'))
      .toEqual(whole(summary))
    expect(emailDraftFromOutput('Dear X,\n\nSubject: Biology\nMore text')).toEqual(whole('Dear X,\n\nSubject: Biology\nMore text'))
  })

  it('keeps a first-line Subject that is one field among others', () => {
    for (const text of ['Subject: Climate modeling\nAmount: $148,500', 'Subject matter: physics\n\nBody', '- Subject: x\n- Other: y', 'Subject:\n\nBody']) {
      expect(emailDraftFromOutput(text)).toEqual(whole(text))
    }
  })

  it('takes the subject from a To/Subject header in either order and leaves the To line in the body', () => {
    expect(emailDraftFromOutput('To: pi@example.edu\nSubject: Award set up\n\nDear X,'))
      .toEqual({ subject: 'Award set up', body: 'To: pi@example.edu\n\nDear X,' })
    expect(emailDraftFromOutput('Subject: Award set up\nTo: pi@example.edu\n\nDear X,'))
      .toEqual({ subject: 'Award set up', body: 'To: pi@example.edu\n\nDear X,' })
  })

  it('never takes a recipient from the result', () => {
    const { subject, body } = emailDraftFromOutput('To: pi@example.edu\nSubject: Award set up\n\nDear X,')
    expect(mailtoUrl(subject, body).startsWith('mailto:?subject=')).toBe(true)
  })

  it.each([
    'Sincerely,\n\n____________________\nDr. Okafor',
    'Name: _______ Date: _______',
    'Fill in: __ / __ / ____',
    '_Note:_ this is _important_ and __very__ so',
    '# of employees: 12\n#1 priority\nAward # 24-0193',
    '## Terms\n\n# Heading',
    '[Not provided: phone](ext. 5)',
    '[Not provided: name]([Not provided: title])',
    'Regards,\n[Not provided: sender_name]',
    'See [policy](https://example.org/p) and `uv_sync`',
    'Hello\n\n---\n\nBye\n***\n- - -',
    '* Required\n+ plus\n| Item | Cost |\n|---|---|',
    'Rate is 2**3**4 and a ** b ** c',
    'Run:\n```\nx = **kw** here\n```',
    'Dear X,\n\n\n\nBye',
    'Dear X,\n\n    indented line\n\tTabbed',
    '[ACTION:x]y[/ACTION]',
  ])('keeps the text exactly: %j', (text) => {
    expect(emailDraftFromOutput(text)).toEqual(whole(text))
  })

  it('removes bold marks and nothing else', () => {
    expect(emailDraftFromOutput('**Amount:** $148,500 (**final**), **not** _this_.'))
      .toEqual(whole('Amount: $148,500 (final), not _this_.'))
  })

  it('reads Windows line endings as line endings', () => {
    expect(emailDraftFromOutput('Subject: Hi\r\n\r\nDear **X**,\r\n\r\n\r\nBye\r\n'))
      .toEqual({ subject: 'Hi', body: 'Dear X,\n\n\nBye' })
  })

  it('does not lift a subject that a lone carriage return runs into another header', () => {
    const { subject, body } = emailDraftFromOutput('Subject: Hi\rBcc: evil@example.org\n\nBody')
    expect(subject).toBe('')
    expect(body).toBe('Subject: Hi\nBcc: evil@example.org\n\nBody')
  })

  it('has no body for a blank result or one that is only a subject', () => {
    for (const text of ['', '  \n\n ', 'Subject: Only', 'Subject: Only\n\n']) expect(emailDraftFromOutput(text).body).toBe('')
  })

  // Second review of #1324: "**" inside code is an operator, not bold.
  it.each([
    'Run:\n~~~\npower = base **exp** more\nf(**kwargs)\n~~~\nEnd',
    'Notes\n```\nvalue = a **b** c\nstill code **x**',
    'Example:\n\n    total = rate **years** n\n\nEnd',
    'Example:\n\ttotal = rate **years** n',
    'Call `f(**kwargs)` or `**opts**` or ` **x** ` here',
    'Use ``a ` **b** ` c`` there',
    '``` **notfence** text\nbody **b** here\n```',
    '~~~\n```\n**a** b\n~~~~',
  ])('keeps code exactly: %j', (text) => {
    expect(emailDraftFromOutput(text)).toEqual(whole(text))
  })

  it('removes bold marks around code, not inside it', () => {
    expect(emailDraftFromOutput('````\n```\ninner **x** here\n```\n````\nafter **y** z'))
      .toEqual(whole('````\n```\ninner **x** here\n```\n````\nafter y z'))
    expect(emailDraftFromOutput('~~~\n**in** it\n~~~\n**out** of it, `**code**` and **bold** again, one ` tick'))
      .toEqual(whole('~~~\n**in** it\n~~~\nout of it, `**code**` and bold again, one ` tick'))
    expect(emailDraftFromOutput('```` **bold** ```` then ```\n**still bold** here'))
      .toEqual(whole('```` **bold** ```` then ```\nstill bold here'))
  })

  it('leaves a subject too long for an email link in the body', () => {
    const long = `Subject: ${'word '.repeat(600).trim()}\n\nBody`
    expect(emailDraftFromOutput(long)).toEqual(whole(long))
    const fits = 'w'.repeat(MAILTO_SAFE_LENGTH - 'mailto:?subject='.length)
    expect(emailDraftFromOutput(`Subject: ${fits}\n\nBody`)).toEqual({ subject: fits, body: 'Body' })
    expect(emailDraftFromOutput(`Subject: ${fits}w\n\nBody`)).toEqual(whole(`Subject: ${fits}w\n\nBody`))
  })
})

