import { describe, it, expect } from 'vitest'
import { FALLBACK_UPLOAD_POLICY, uploadFileError } from './uploadPolicy'
import type { UploadPolicy } from '../api/files'

const policy: UploadPolicy = { extensions: FALLBACK_UPLOAD_POLICY.extensions, max_size_bytes: 10 }
const file = (name: string, content = 'x') => new File([content], name)

describe('uploadFileError', () => {
  it('accepts PNG and JPEG images (#1289)', () => {
    for (const name of ['dashboard.png', 'scan.JPG', 'photo.jpeg']) {
      expect(uploadFileError(file(name), policy)).toBeNull()
    }
  })

  it('still accepts every type it accepted before', () => {
    for (const ext of ['pdf', 'doc', 'docx', 'xls', 'xlsx', 'csv', 'txt', 'md']) {
      expect(uploadFileError(file(`report.${ext}`), policy)).toBeNull()
    }
  })

  it('tells a Numbers user which export to upload instead', () => {
    expect(uploadFileError(file('Budget.numbers'), policy)).toBe(
      "Apple Numbers files can't be read. In Numbers, choose File → Export To → Excel, and upload the .xlsx.",
    )
  })

  it('gives Pages, Keynote and HEIC files their own export', () => {
    expect(uploadFileError(file('Narrative.pages'), policy)).toContain('In Pages, choose File → Export To → PDF or Word')
    expect(uploadFileError(file('Deck.KEY'), policy)).toContain('In Keynote, choose File → Export To → PDF')
    expect(uploadFileError(file('IMG_0042.heic'), policy)).toContain('pick JPEG or PNG')
  })

  it('keeps the generic message, with the supported list, for other types', () => {
    expect(uploadFileError(file('logo.svg'), policy)).toBe(
      `Unsupported file type (.svg) — supported: ${policy.extensions.join(', ')}`,
    )
    expect(uploadFileError(file('setup.exe'), policy)).toMatch(/^Unsupported file type \(\.exe\) — supported: pdf, /)
    expect(uploadFileError(file('README'), policy)).toMatch(/^Unsupported file type \(\.readme\) — supported: /)
  })

  it('does not mistake a file merely named "numbers" for a Numbers file', () => {
    expect(uploadFileError(file('numbers'), policy)).toMatch(/^Unsupported file type \(\.numbers\) — supported: /)
  })

  it('refuses an image when the server policy does not list images', () => {
    const older: UploadPolicy = { extensions: ['pdf', 'txt'], max_size_bytes: 10 }
    expect(uploadFileError(file('chart.png'), older)).toBe('Unsupported file type (.png) — supported: pdf, txt')
  })

  it('applies the size limit to images as to any file', () => {
    expect(uploadFileError(file('big.png', '01234567890'), policy)).toMatch(/per-file limit/)
  })
})
