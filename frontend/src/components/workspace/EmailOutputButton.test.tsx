import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { EmailOutputButton } from './EmailOutputButton'

const opened = () => vi.mocked(HTMLAnchorElement.prototype.click).mock.contexts.map(a => decodeURIComponent((a as HTMLAnchorElement).href))
const writeText = vi.fn()

beforeEach(() => {
  vi.restoreAllMocks()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  writeText.mockReset().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
})

// Issue #1286: a Form Filler's filled email could only leave by copy and paste.
describe('email a workflow output', () => {
  it('opens the filled template as a draft, its Subject line as the subject', () => {
    render(<EmailOutputButton text={'Subject: Award 24-0193 set up\n\nDear Dr. Okafor,\n\nYour award of **$148,500** is set up.\n\nRegards,\n[Not provided: sender]'} subject="Award email" />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    expect(opened()).toEqual(['mailto:?subject=Award 24-0193 set up&body=Dear Dr. Okafor,\r\n\r\nYour award of $148,500 is set up.\r\n\r\nRegards,\r\n[Not provided: sender]'])
    expect(writeText).not.toHaveBeenCalled()
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('uses the workflow name as the subject when the output has none, on one line', () => {
    render(<EmailOutputButton text="The award is set up." subject={'Award\r\nBcc: someone@example.org'} />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    expect(opened()).toEqual(['mailto:?subject=Award Bcc: someone@example.org&body=The award is set up.'])
  })

  it('never puts a recipient or extra header in the link, whatever the output says', () => {
    render(<EmailOutputButton text={'Subject: Hi&bcc=x@example.org&body=gone\n\nTo: a@example.org?cc=b@example.org\nSee you & yours #1'} />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    const href = (vi.mocked(HTMLAnchorElement.prototype.click).mock.contexts[0] as HTMLAnchorElement).href
    expect(href.startsWith('mailto:?subject=')).toBe(true)
    const params = new URLSearchParams(href.slice('mailto:?'.length))
    expect([...params.keys()]).toEqual(['subject', 'body'])
    expect(params.get('subject')).toBe('Hi&bcc=x@example.org&body=gone')
    expect(params.get('body')).toBe('To: a@example.org?cc=b@example.org\r\nSee you & yours #1')
  })

  it('copies an output too long for an email link, opens an empty draft and says so', async () => {
    const long = 'Award terms and conditions. '.repeat(150)
    render(<EmailOutputButton text={long} subject="Award email" />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    expect(await screen.findByRole('status')).toHaveTextContent('too long to pass to your email app, so it was copied')
    expect(writeText).toHaveBeenCalledWith(long.trim())
    expect(opened()).toEqual(['mailto:?subject=Award email'])
  })

  it('says to copy by hand when a long output cannot be copied, and opens nothing', async () => {
    writeText.mockRejectedValue(new Error('denied'))
    render(<EmailOutputButton text={'Award terms and conditions. '.repeat(150)} variant="icon" />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Copy it, then paste it into an email')
    expect(opened()).toEqual([])
  })

  // Review of #1324.
  it('puts no line break in the subject, from the output or the workflow name', () => {
    const hrefs = () => vi.mocked(HTMLAnchorElement.prototype.click).mock.contexts.map(a => (a as HTMLAnchorElement).getAttribute('href') ?? '')
    const { unmount } = render(<EmailOutputButton text={'Subject: Hi\rBcc: evil@example.org\n\nBody'} subject={'Award\rBcc: evil@example.org'} />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    unmount()
    render(<EmailOutputButton text={'Subject: Hi\u0085there\u000bnow\n\nBody'} />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    expect(hrefs()).toHaveLength(2)
    for (const href of hrefs()) {
      const subject = href.slice('mailto:?subject='.length, href.indexOf('&body='))
      expect(subject).not.toMatch(/%0[A-D]|%C2%85/i)
      expect([...new URLSearchParams(href.slice('mailto:?'.length)).keys()]).toEqual(['subject', 'body'])
    }
    expect(decodeURIComponent(hrefs()[1])).toBe('mailto:?subject=Hi there now&body=Body')
  })

  it('keeps a summary whole when Subject is one of its fields', () => {
    render(<EmailOutputButton text={'# Award Summary\n\n**Sponsor:** NSF\n**Subject:** Climate modeling\n**Amount:** $148,500\n\nSigned: __________'} subject="Award summary" />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    expect(opened()).toEqual(['mailto:?subject=Award summary&body=# Award Summary\r\n\r\nSponsor: NSF\r\nSubject: Climate modeling\r\nAmount: $148,500\r\n\r\nSigned: __________'])
  })

  it('is not offered when there is nothing to put in the draft', () => {
    for (const text of ['', '  \n ', 'Subject: Only']) {
      const { unmount } = render(<EmailOutputButton text={text} subject="Award email" />)
      expect(screen.queryByRole('button', { name: 'Email workflow output' })).toBeNull()
      unmount()
    }
  })

  it('opens marks-only output as it is, never an empty draft', () => {
    for (const text of ['---', '***', '```\n```', '# ', '[ACTION:x]y[/ACTION]']) {
      const { unmount } = render(<EmailOutputButton text={text} />)
      fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
      unmount()
    }
    expect(opened()).toEqual(['mailto:?body=---', 'mailto:?body=***', 'mailto:?body=```\r\n```', 'mailto:?body=#', 'mailto:?body=[ACTION:x]y[/ACTION]'])
  })

  it('drops the copied note when the output changes', async () => {
    const { rerender } = render(<EmailOutputButton text={'x '.repeat(1500)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    await screen.findByRole('status')
    rerender(<EmailOutputButton text="short new output" />)
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('reports a failure when the email app cannot be opened after a copy', async () => {
    vi.mocked(HTMLAnchorElement.prototype.click).mockImplementation(() => { throw new Error('blocked') })
    render(<EmailOutputButton text={'x '.repeat(1500)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Copy it, then paste it into an email')
  })

  it('caps a workflow name used as the subject at 200 characters, and not the output\u2019s own subject', () => {
    const { unmount } = render(<EmailOutputButton text="Body" subject={'W'.repeat(3000)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    unmount()
    render(<EmailOutputButton text={`Subject: ${'S'.repeat(300)}\n\nBody`} subject="Award email" />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    expect(opened()).toEqual([`mailto:?subject=${'W'.repeat(200)}&body=Body`, `mailto:?subject=${'S'.repeat(300)}&body=Body`])
  })

  it('copies a long subject with the rest of the output instead of lifting it', async () => {
    const text = `Subject: ${'word '.repeat(600).trim()}\n\nBody`
    render(<EmailOutputButton text={text} subject="Award email" />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    await screen.findByRole('status')
    expect(writeText).toHaveBeenCalledWith(text)
    expect(opened()).toEqual(['mailto:?subject=Award email'])
  })

  it('sends a JSON string result as written', () => {
    render(<EmailOutputButton text={'{"subject": "x", "note": "a_b"}'} />)
    fireEvent.click(screen.getByRole('button', { name: 'Email workflow output' }))
    expect(opened()).toEqual(['mailto:?body={"subject": "x", "note": "a_b"}'])
  })
})
