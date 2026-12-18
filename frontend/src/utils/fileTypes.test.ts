import { describe, it, expect } from 'vitest'
import { SUPPORTED_EXTENSIONS, SUPPORTED_ACCEPT_ATTR, appleExportHint, isSupportedExtension } from './fileTypes'

/**
 * The upload list and the automation file-type filter drifted apart once
 * already: the filter offered `html` (which no upload can produce, so the
 * automation could never fire) and omitted `md` (which uploads fine).
 *
 * Parity with the server's ALLOWED_EXTS — the only real gate — is asserted
 * from the backend suite (``backend/tests/test_file_type_parity.py``), which
 * can read both files. This side stays free of filesystem access: the frontend
 * has no @types/node, so a node:fs import fails the typecheck and the build.
 */
describe('supported file types', () => {
  it('offers md and does not offer html', () => {
    expect(SUPPORTED_EXTENSIONS).toContain('md')
    expect(SUPPORTED_EXTENSIONS).not.toContain('html')
  })

  it('covers every extension the uploader accepts', () => {
    expect([...SUPPORTED_EXTENSIONS].sort()).toEqual(
      ['csv', 'doc', 'docx', 'jpeg', 'jpg', 'md', 'pdf', 'png', 'txt', 'xls', 'xlsx'],
    )
  })

  it('offers PNG and JPEG images and no other image type', () => {
    for (const ext of ['png', 'jpg', 'jpeg', '.PNG']) expect(isSupportedExtension(ext)).toBe(true)
    // SVG is a script-capable document, not a picture: it must stay out.
    for (const ext of ['svg', 'gif', 'webp', 'heic', 'tiff', 'bmp']) expect(isSupportedExtension(ext)).toBe(false)
    expect(SUPPORTED_ACCEPT_ATTR.split(',')).toEqual(expect.arrayContaining(['.png', '.jpg', '.jpeg']))
  })

  it('builds an accept attribute of dotted extensions', () => {
    expect(SUPPORTED_ACCEPT_ATTR.split(',')).toEqual(
      SUPPORTED_EXTENSIONS.map(e => `.${e}`),
    )
  })

  it('normalizes case and a leading dot', () => {
    expect(isSupportedExtension('.PDF')).toBe(true)
    expect(isSupportedExtension('html')).toBe(false)
  })
})

describe('Apple format export hints', () => {
  it('tells a Numbers user to export to Excel', () => {
    expect(appleExportHint('numbers')).toBe(
      "Apple Numbers files can't be read. In Numbers, choose File → Export To → Excel, and upload the .xlsx.",
    )
  })

  it('names the export for Pages, Keynote and HEIC photos', () => {
    expect(appleExportHint('.PAGES')).toContain('PDF or Word')
    expect(appleExportHint('key')).toContain('Keynote')
    expect(appleExportHint('heic')).toContain('JPEG or PNG')
    expect(appleExportHint('heif')).toContain('JPEG or PNG')
  })

  it('gives no hint for any other type, supported or not', () => {
    for (const ext of ['pdf', 'png', 'exe', 'zip', 'svg', 'html', '', 'constructor', 'toString']) {
      expect(appleExportHint(ext)).toBeNull()
    }
  })

  it('never hints for a type that uploads', () => {
    for (const ext of SUPPORTED_EXTENSIONS) expect(appleExportHint(ext)).toBeNull()
  })
})
