/**
 * The file types this deployment accepts, in one place.
 *
 * Mirrors ``ALLOWED_EXTS`` in ``backend/app/utils/file_validation.py`` — the
 * server rejects anything else, so every surface that offers a file type
 * (upload inputs, pickers, the folder-watch automation filter) must offer
 * exactly this set. They used to keep private copies, and drifted: the
 * automation filter offered `html`, which no upload can produce, while `md`
 * uploaded fine but couldn't be filtered on.
 */
export const SUPPORTED_EXTENSIONS = ['pdf', 'doc', 'docx', 'xls', 'xlsx', 'csv', 'txt', 'md', 'png', 'jpg', 'jpeg']

/**
 * Formats only Apple's own apps open. They are refused like any unsupported
 * type, but with the export to use instead of the generic list (#1289).
 *
 * Mirrors ``APPLE_EXPORT_HINTS`` in ``backend/app/utils/file_validation.py``;
 * ``backend/tests/test_image_uploads.py`` reads this object and fails when the
 * two differ, so keep one entry per line.
 */
export const APPLE_EXPORT_HINTS: Record<string, string> = {
  numbers: "Apple Numbers files can't be read. In Numbers, choose File → Export To → Excel, and upload the .xlsx.",
  pages: "Apple Pages files can't be read. In Pages, choose File → Export To → PDF or Word, and upload the .pdf or .docx.",
  key: "Apple Keynote files can't be read. In Keynote, choose File → Export To → PDF, and upload the .pdf.",
  heic: "HEIC photos can't be read. Open the photo in Preview, choose File → Export, pick JPEG or PNG, and upload that copy.",
  heif: "HEIF photos can't be read. Open the photo in Preview, choose File → Export, pick JPEG or PNG, and upload that copy.",
}

/** The export to use for an Apple-only format; null for every other type. */
export function appleExportHint(ext: string): string | null {
  const key = ext.toLowerCase().replace(/^\./, '')
  return Object.hasOwn(APPLE_EXPORT_HINTS, key) ? APPLE_EXPORT_HINTS[key] : null
}

/** Value for a file input's `accept` attribute (".pdf,.doc,…"). */
export const SUPPORTED_ACCEPT_ATTR = SUPPORTED_EXTENSIONS.map(e => `.${e}`).join(',')

export function isSupportedExtension(ext: string): boolean {
  return SUPPORTED_EXTENSIONS.includes(ext.toLowerCase().replace(/^\./, ''))
}
