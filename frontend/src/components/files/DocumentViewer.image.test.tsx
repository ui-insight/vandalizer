import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { pollStatus, retryExtraction } from '../../api/documents'
import { DocumentViewer } from './DocumentViewer'

vi.mock('pdfjs-dist/legacy/build/pdf.mjs', () => ({ GlobalWorkerOptions: {}, getDocument: vi.fn() }))
vi.mock('../../api/documents', () => ({ pollStatus: vi.fn(), retryExtraction: vi.fn() }))
vi.mock('../../api/files', () => ({ downloadFileUrl: (id: string) => `/files/${id}` }))

const imageResponse = () => new Response(new Blob(['png-bytes'], { type: 'image/png' }), { headers: { 'content-type': 'image/png' } })

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => imageResponse()))
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:image-1')
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

describe('an uploaded image in the viewer (#1289)', () => {
  it('is painted by an <img>, never loaded into a frame', async () => {
    vi.mocked(pollStatus).mockResolvedValue({ complete: true, status: 'completed', raw_text: 'Awards FY24: 412' } as never)
    const { container } = render(<DocumentViewer docUuid="chart" />)
    const image = await screen.findByRole('img', { name: 'Uploaded image' })
    expect(image.getAttribute('src')).toBe('blob:image-1')
    expect(container.querySelector('iframe')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('says so when no text could be read from the image', async () => {
    const message = 'No readable text was found in this image. Text in a picture is read by text recognition (OCR), which returned nothing for it.'
    vi.mocked(pollStatus).mockResolvedValue({ complete: true, status: 'error', raw_text: '', error_message: message } as never)
    render(<DocumentViewer docUuid="blank" />)
    expect((await screen.findByRole('alert')).textContent).toContain(message)
    expect(screen.getByRole('img', { name: 'Uploaded image' })).toBeTruthy()
  })

  it('offers Retry beside the message when reading again could help', async () => {
    vi.mocked(pollStatus).mockResolvedValue({ complete: true, status: 'error', raw_text: '', error_message: 'No readable text was found in this image.', error_retryable: true } as never)
    vi.mocked(retryExtraction).mockResolvedValue({ ok: true } as never)
    render(<DocumentViewer docUuid="faint" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Retry extraction' }))
    await waitFor(() => expect(retryExtraction).toHaveBeenCalledWith('faint'))
    expect(await screen.findByText('Reading the text in this image again...')).toBeTruthy()
    expect(screen.getByRole('img', { name: 'Uploaded image' })).toBeTruthy()
  })

  it('offers no Retry when the image itself is the problem', async () => {
    vi.mocked(pollStatus).mockResolvedValue({ complete: true, status: 'error', raw_text: '', error_message: 'This image has no readable text: it looks blank.', error_retryable: false } as never)
    render(<DocumentViewer docUuid="blank" />)
    expect((await screen.findByRole('alert')).textContent).toContain('it looks blank')
    expect(screen.queryByRole('button', { name: 'Retry extraction' })).toBeNull()
  })

  it('does not report a failure while the image is still being read', async () => {
    vi.mocked(pollStatus).mockResolvedValue({ complete: false, status: 'error', raw_text: '', error_message: 'stale' } as never)
    render(<DocumentViewer docUuid="reading" processing />)
    await screen.findByRole('img', { name: 'Uploaded image' })
    expect(pollStatus).not.toHaveBeenCalled()
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
