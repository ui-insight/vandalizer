import { act, render, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import * as pdfjsLib from 'pdfjs-dist/legacy/build/pdf.mjs'
import { DocumentViewer } from './DocumentViewer'

vi.mock('pdfjs-dist/legacy/build/pdf.mjs', () => ({ GlobalWorkerOptions: {}, getDocument: vi.fn() }))
vi.mock('../../api/documents', () => ({ pollStatus: vi.fn(), retryExtraction: vi.fn() }))
vi.mock('../../api/files', () => ({ downloadFileUrl: (id: string) => `/files/${id}` }))

const PAGE_TEXT: Record<number, string> = { 1: 'alpha clause on the first page', 2: 'beta clause on the second page' }

// Every page render waits on this gate until the test opens it, so a second
// citation can arrive while the first render is still in flight.
let openGate!: () => void

function fakePdf() {
  const gate = new Promise<void>(resolve => { openGate = resolve })
  const page = (n: number) => ({
    getViewport: ({ scale }: { scale: number }) => ({
      width: 600 * scale, height: 800 * scale, scale,
      transform: [scale, 0, 0, -scale, 0, 800 * scale],
      convertToViewportPoint: (x: number, y: number) => [x, y],
    }),
    render: () => ({ promise: gate }),
    streamTextContent: () => {
      let sent = false
      return {
        getReader: () => ({
          read: async () => {
            if (sent) return { done: true, value: undefined }
            sent = true
            return { done: false, value: { items: [{ str: PAGE_TEXT[n], transform: [12, 0, 0, 12, 50, 700], width: 200, height: 12 }] } }
          },
          releaseLock: () => {},
        }),
      }
    },
    getAnnotations: async () => [],
  })
  const doc = { numPages: 2, getPage: async (n: number) => page(n) }
  return { promise: Promise.resolve(doc), destroy: vi.fn() }
}

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { headers: { 'content-type': 'application/pdf' } })))
  vi.mocked(pdfjsLib.getDocument).mockReturnValue(fakePdf() as never)
  Element.prototype.scrollTo = vi.fn() as never
  Element.prototype.scrollIntoView = vi.fn()
})
afterEach(() => vi.unstubAllGlobals())

it('highlights a citation chosen while the pages were still rendering', async () => {
  const { container, rerender } = render(
    <DocumentViewer docUuid="pdf-1" highlightTerms={['alpha clause']} highlightPage={1} />,
  )
  // The first render has started: its page wrappers exist, its canvases have not painted.
  await waitFor(() => expect(container.querySelector('[data-page-num="1"]')).toBeTruthy())

  rerender(<DocumentViewer docUuid="pdf-1" highlightTerms={['beta clause']} highlightPage={2} />)
  await act(async () => openGate())

  await waitFor(() => expect(container.querySelector('[data-page-num="2"] .pdf-highlight')).toBeTruthy())
  expect(container.querySelector('[data-page-num="1"] .pdf-highlight')).toBeNull()
})
