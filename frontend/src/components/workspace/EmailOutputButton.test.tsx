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
})
