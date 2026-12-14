import { afterEach, describe, expect, it, vi } from 'vitest'
import { openPrintPage, readableMathMarkup, withPrintOnLoad } from './printPage'

const PAGE = '<html><head><title>Conversation</title></head><body class="x"><div>hi</div></body></html>'

describe('withPrintOnLoad', () => {
  it('prints on load and says how to print without the script', () => {
    const html = withPrintOnLoad(PAGE)
    expect(html).toMatch(/<body class="x"><p class="print-hint">/)
    expect(html).toMatch(/<script>addEventListener\("load",function\(\)\{print\(\)\}\)<\/script><\/body>/)
    expect(html).toContain('@media print{.print-hint{display:none}}')
  })

  it('declares UTF-8 exactly once for print exports with Unicode text', () => {
    const html = withPrintOnLoad(PAGE)
    expect(html).toContain('<meta charset="utf-8">')
    expect(html.match(/<meta\s+charset\s*=/gi)).toHaveLength(1)
    expect(html).toContain('’')
  })

  it('preserves an existing charset declaration', () => {
    const html = withPrintOnLoad('<html><head><meta charset="utf-8"><title>x</title></head><body></body></html>')
    expect(html.match(/<meta\s+charset\s*=/gi)).toHaveLength(1)
  })
})

describe('readableMathMarkup', () => {
  it('turns chat LaTeX into plain arithmetic without losing currency or Unicode', () => {
    expect(readableMathMarkup('$$200,000 \\text{ (Requested)} - 180,000 \\text{ (Allowed)} = 20,000 \\text{ (Overage)}$$')).toBe(
      '200,000 (Requested) - 180,000 (Allowed) = 20,000 (Overage)',
    )
    expect(readableMathMarkup('25% \\times $180,000 = $45,000')).toBe('25% × $180,000 = $45,000')
    expect(readableMathMarkup('“Avery Example” — café')).toBe('“Avery Example” — café')
  })
})

describe('openPrintPage', () => {
  afterEach(() => vi.restoreAllMocks())

  it('opens the page in its own browsing context, never from the app', () => {
    const open = vi.spyOn(window, 'open')
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    URL.createObjectURL = vi.fn(() => 'blob:page')
    URL.revokeObjectURL = vi.fn()

    openPrintPage(PAGE)

    expect(open).not.toHaveBeenCalled()
    expect(click).toHaveBeenCalledOnce()
    const clicked = click.mock.contexts[0] as HTMLAnchorElement
    expect(clicked.href).toBe('blob:page')
    expect(clicked.target).toBe('_blank')
    expect(clicked.rel.split(' ')).toContain('noopener')
    expect(URL.revokeObjectURL).not.toHaveBeenCalled()
  })
})
