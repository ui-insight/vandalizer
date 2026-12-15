import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ZoomIn, ZoomOut, ChevronLeft, ChevronRight, Loader2, X, Search, AlertCircle, RefreshCw, FileText, Download } from 'lucide-react'
import { downloadFileUrl } from '../../api/files'
import { FullViewButton, useFullView } from './viewerFullView'
import { pollStatus, retryExtraction } from '../../api/documents'
import { ApiError } from '../../api/client'
import { SpreadsheetViewer } from './SpreadsheetViewer'
import { DocumentSearchBar, useFindInDocumentHotkey } from './DocumentSearchBar'
import { stageCopy } from '../../utils/processingStatus'
import { normalizeWithMap } from '../../utils/textMatch'
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import * as pdfjsLib from 'pdfjs-dist/legacy/build/pdf.mjs'
import pdfjsWorker from 'pdfjs-dist/legacy/build/pdf.worker.mjs?url'

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfjsWorker

interface DocumentViewerProps {
  docUuid: string
  /** The file no longer exists (or can't be reached by this account). */
  onMissing?: () => void
  unavailableHelp?: string
  highlightTerms?: string[]
  // 1-based page hint for highlightTerms (extraction source tracking). Used
  // to prefer matches on that page, and to still jump the viewer there when
  // the passage can't be text-matched at all.
  highlightPage?: number | null
  /** The cited page was interpolated from OCR text, not read from the
   *  document's structure — so the viewer must not state it as fact. */
  highlightPageApproximate?: boolean
  highlightSheet?: string | null
  onClearHighlights?: () => void
  processing?: boolean
  taskStatus?: string | null
  hideHighlightNavBar?: boolean
}

const ZOOM_LEVELS = [0.5, 0.75, 1, 1.25, 1.5, 2]
const HIGHLIGHT_COLOR = '#eab308'
const PDF_PAGE_GUTTER = 20

/** Fit the whole page inside the scroll viewport, including its vertical margins. */
export function fitPdfScale(pageWidth: number, viewportWidth: number): number {
  if (!Number.isFinite(pageWidth) || pageWidth <= 0 || !Number.isFinite(viewportWidth) || viewportWidth <= 0) return 1
  return Math.min(1, Math.max(0.1, (viewportWidth - PDF_PAGE_GUTTER) / pageWidth))
}

/** A cited passage gets readable type and panning; ordinary browsing gets an overview. */
export function initialPdfScale(pageWidth: number, viewportWidth: number, hasHighlights: boolean): number {
  const fit = fitPdfScale(pageWidth, viewportWidth)
  return hasHighlights && fit < 0.75 ? 1 : fit
}

async function widestPdfPage(doc: pdfjsLib.PDFDocumentProxy): Promise<number> {
  let width = 0
  for (let pageNumber = 1; pageNumber <= doc.numPages; pageNumber++) {
    const page = await doc.getPage(pageNumber)
    width = Math.max(width, page.getViewport({ scale: 1 }).width)
  }
  return width
}

// Drive pdfjs's text stream with an explicit reader loop. Avoids
// `for await..of` on a ReadableStream, which throws on Safari versions
// lacking ReadableStream[Symbol.asyncIterator].
async function readTextItems(page: pdfjsLib.PDFPageProxy): Promise<unknown[]> {
  const stream = (page as unknown as { streamTextContent: () => ReadableStream }).streamTextContent()
  const reader = stream.getReader()
  const items: unknown[] = []
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      const chunkItems = (value as { items?: unknown[] } | undefined)?.items
      if (chunkItems && chunkItems.length > 0) items.push(...chunkItems)
    }
  } finally {
    try { reader.releaseLock() } catch { /* noop */ }
  }
  return items
}

// Walk text nodes under `root`, wrap occurrences of `query` (case-insensitive,
// whole-text-node only — no cross-node matching) in <mark.doc-search-hl>.
// Returns the number of matches inserted. Idempotent: prior marks from this
// helper are unwrapped first.
function highlightHtmlSearch(root: HTMLElement, query: string): number {
  // Unwrap prior marks
  const prior = root.querySelectorAll('mark.doc-search-hl')
  prior.forEach(mark => {
    const parent = mark.parentNode
    if (!parent) return
    while (mark.firstChild) parent.insertBefore(mark.firstChild, mark)
    parent.removeChild(mark)
  })
  // Coalesce adjacent text nodes left behind by the unwrap
  prior.forEach(mark => {
    const p = mark.parentNode as Element | null
    if (p && typeof p.normalize === 'function') p.normalize()
  })

  const trimmed = query.trim()
  if (!trimmed) return 0
  const needle = trimmed.toLowerCase()
  const needleLen = needle.length

  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) => {
      const parent = node.parentElement
      if (!parent) return NodeFilter.FILTER_REJECT
      const tag = parent.tagName
      if (tag === 'SCRIPT' || tag === 'STYLE') return NodeFilter.FILTER_REJECT
      return NodeFilter.FILTER_ACCEPT
    },
  })
  const nodes: Text[] = []
  let n: Node | null
  while ((n = walker.nextNode())) nodes.push(n as Text)

  let count = 0
  for (const node of nodes) {
    const text = node.nodeValue || ''
    const lower = text.toLowerCase()
    if (!lower.includes(needle)) continue

    const frag = document.createDocumentFragment()
    let cursor = 0
    let from = 0
    while (from < lower.length) {
      const idx = lower.indexOf(needle, from)
      if (idx === -1) break
      if (idx > cursor) frag.appendChild(document.createTextNode(text.slice(cursor, idx)))
      const mark = document.createElement('mark')
      mark.className = 'doc-search-hl'
      mark.dataset.searchIdx = String(count)
      mark.style.backgroundColor = '#fde68a'
      mark.style.color = 'inherit'
      mark.style.padding = '0'
      mark.style.borderRadius = '2px'
      mark.appendChild(document.createTextNode(text.slice(idx, idx + needleLen)))
      frag.appendChild(mark)
      cursor = idx + needleLen
      from = cursor
      count++
    }
    if (cursor < text.length) frag.appendChild(document.createTextNode(text.slice(cursor)))
    node.parentNode?.replaceChild(frag, node)
  }
  return count
}

/** What to say when the passage could not be found in the document.
 *
 * The page only gets stated as fact when it was *read* from the document's
 * structure. When it was interpolated from OCR text it is an estimate, and
 * this fallback fires hardest on exactly those documents — the quote came out
 * of the OCR text while the search runs against the PDF's own text layer, so
 * the two routinely disagree. Asserting the page here is the conflation the
 * "p. ~N" notation exists to prevent.
 */
export function highlightMissLabel(
  page: number | null | undefined, approximate: boolean,
): string {
  if (page == null) return 'not found in this document'
  return approximate
    ? `passage not matched — showing approximately page ${page}`
    : `passage not matched — showing page ${page}`
}

export function DocumentViewer({ docUuid, onMissing, highlightTerms = [], highlightPage = null, highlightPageApproximate = false, highlightSheet = null, onClearHighlights, processing, taskStatus, hideHighlightNavBar, unavailableHelp = 'The saved citation preview may describe an earlier version. Return to Chat to continue your conversation.' }: DocumentViewerProps) {
  const [zoom, setZoom] = useState(2) // index into ZOOM_LEVELS, default 100%
  const [pdfFitScale, setPdfFitScale] = useState<number | null>(null)
  const [pdfFitMode, setPdfFitMode] = useState(true)
  const [pdfPageWidth, setPdfPageWidth] = useState(0)
  const [pdfViewportWidth, setPdfViewportWidth] = useState(0)
  const [isPdf, setIsPdf] = useState<boolean | null>(null) // null = loading
  const [isSpreadsheet, setIsSpreadsheet] = useState(false)
  const [isDocx, setIsDocx] = useState(false)
  const [docxText, setDocxText] = useState<string | null>(null)
  const [extractionError, setExtractionError] = useState<string | null>(null)
  // False when the file itself is the problem: no Retry is offered then.
  const [extractionRetryable, setExtractionRetryable] = useState(true)
  const [retrying, setRetrying] = useState(false)
  const retryGeneration = useRef(0)
  const retryPending = useRef(false)
  const retryTimer = useRef<number | null>(null)
  const cancelRetryPolling = useCallback(() => {
    retryGeneration.current++
    retryPending.current = false
    if (retryTimer.current !== null) window.clearTimeout(retryTimer.current)
    retryTimer.current = null
  }, [])
  const [lowQuality, setLowQuality] = useState(false)
  const [blobUrl, setBlobUrl] = useState<string | null>(null) // for non-PDF iframe fallback
  const [previewUnavailable, setPreviewUnavailable] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  // Read through a ref so a new callback identity doesn't reload the file.
  const onMissingRef = useRef(onMissing)
  useEffect(() => { onMissingRef.current = onMissing }, [onMissing])
  const [loadAttempt, setLoadAttempt] = useState(0)
  const containerRef = useRef<HTMLDivElement>(null)
  const pdfDocRef = useRef<pdfjsLib.PDFDocumentProxy | null>(null)
  const renderingRef = useRef(false)
  const renderGenerationRef = useRef(0)
  const renderScaleRef = useRef<number | null>(null)
  const [totalHighlights, setTotalHighlights] = useState(0)
  const [currentHighlight, setCurrentHighlight] = useState(0)
  // True when highlight terms were requested but nothing matched — drives
  // the explicit "not found" feedback instead of silently doing nothing.
  const [highlightMiss, setHighlightMiss] = useState(false)

  // In-document find (Cmd/Ctrl+F)
  const rootRef = useRef<HTMLDivElement>(null)
  const fullView = useFullView()
  const [searchOpen, setSearchOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const docxContentRef = useRef<HTMLDivElement>(null)
  const [docxMatchCount, setDocxMatchCount] = useState(0)
  const [docxCurrentMatch, setDocxCurrentMatch] = useState(0)

  const zoomLevel = isPdf && pdfFitMode && pdfFitScale !== null ? pdfFitScale : ZOOM_LEVELS[zoom]
  const pdfHorizontalOverflow = pdfPageWidth > 0 && pdfViewportWidth > 0
    && pdfPageWidth * zoomLevel + PDF_PAGE_GUTTER > pdfViewportWidth + 1
  const narrowPdfViewport = pdfViewportWidth > 0 && pdfViewportWidth < 480
  // Two URLs for the same file:
  //  - `inlineUrl` asks the server to serve with `Content-Disposition: inline`
  //    so the browser will render the file (used by PDF.js and "open in tab").
  //  - `downloadUrl` retains the default `attachment` disposition for the
  //    user-facing Download button.
  const inlineUrl = downloadFileUrl(docUuid, { inline: true })
  const downloadUrl = downloadFileUrl(docUuid)

  const openSearch = useCallback(() => setSearchOpen(true), [])
  const closeSearch = useCallback(() => {
    setSearchOpen(false)
    setSearchQuery('')
  }, [])

  useFindInDocumentHotkey(rootRef, searchOpen, openSearch, closeSearch)

  // When the user types into the find bar, the typed query takes priority
  // over extraction-driven highlights. Closing the bar restores them.
  const effectiveTerms = useMemo(() => {
    if (searchOpen) {
      const q = searchQuery.trim()
      return q ? [q] : []
    }
    return highlightTerms
  }, [searchOpen, searchQuery, highlightTerms])

  // Page hint only applies to extraction-driven highlights, not the find bar.
  const effectivePage = searchOpen ? null : highlightPage
  const citationDisplayTerm = effectiveTerms[0] && effectiveTerms[0].length > 96
    ? `${effectiveTerms[0].slice(0, 93).trimEnd()}…`
    : effectiveTerms[0]
  const wrapCitationStatus = narrowPdfViewport || pdfHorizontalOverflow || citationDisplayTerm !== effectiveTerms[0]

  // Detect file type, then route to the right loader.
  //
  // For PDFs we deliberately skip pre-fetching the bytes: a HEAD picks the
  // type, then pdfjs streams pages via byte-range requests as the user
  // scrolls (the backend serves `Accept-Ranges: bytes`). For a 20 MB file
  // this paints the first page in seconds instead of waiting for the full
  // body to land.
  useEffect(() => {
    let cancelled = false
    let createdBlobUrl: string | null = null
    cancelRetryPolling()
    setRetrying(false)
    setIsPdf(null)
    setPdfFitScale(null)
    setPdfFitMode(true)
    setPdfPageWidth(0)
    setPdfViewportWidth(0)
    setLoadError(null)
    setExtractionError(null)
    setIsSpreadsheet(false)
    setIsDocx(false)
    setDocxText(null)
    setBlobUrl(null)
    setPreviewUnavailable(false)
    // Per-document too: a stale banner from the previous document would offer
    // "Retry extraction" on one that read fine when this poll rejects.
    setLowQuality(false)

    fetch(inlineUrl, { method: 'HEAD', credentials: 'include' })
      .then(async (resp) => {
        if (cancelled) return
        // A 404 here can also mean the stored file couldn't be read while the
        // document and its text are intact. Only report it gone when the
        // document itself is.
        if (resp.status === 404) {
          pollStatus(docUuid).catch((error: unknown) => {
            if (!cancelled && error instanceof ApiError && error.status === 404) onMissingRef.current?.()
          })
        }
        if (!resp.ok) throw new Error(resp.status === 401 || resp.status === 403 ? 'This source is not accessible with your current account. Ask its owner for access, then retry.' : resp.status === 404 ? 'This source is no longer available. It may have been removed or access may have changed.' : 'The source could not be loaded. Check your connection and retry.')
        const ct = resp.headers.get('content-type') || ''
        if (ct.includes('csv') || ct.includes('spreadsheet') || ct.includes('excel') || ct.includes('ms-excel')) {
          setIsSpreadsheet(true)
          setIsPdf(false)
        } else if (ct.includes('pdf')) {
          // PDF.js loads progressively from the URL — no full-body fetch
          setIsPdf(true)
        } else if (
          ct.includes('wordprocessingml') ||
          ct.includes('msword') ||
          ct.includes('markdown') ||
          ct.includes('text/plain')
        ) {
          setIsDocx(true)
          setIsPdf(false)
          pollStatus(docUuid).then(res => {
            if (cancelled) return
            setLowQuality(Boolean(res.extraction_low_quality))
            if (res.status === 'error' || (res.complete && !res.raw_text)) {
              setExtractionError(res.error_message || "We couldn't extract any text from this document.")
              setExtractionRetryable(res.error_retryable !== false)
              setDocxText('')
            } else {
              setExtractionError(null)
              setDocxText(res.raw_text || '')
            }
          }).catch(() => {
            if (!cancelled) setLoadError('The source text could not be loaded. Retry to reconnect.')
          })
        } else if (ct.startsWith('image/')) {
          // Fetch into a blob URL so the iframe inherits browser-side
          // caching and doesn't need a second auth round-trip.
          const fullResp = await fetch(inlineUrl, { credentials: 'include' })
          if (cancelled) return
          if (!fullResp.ok) throw new Error('The source image could not be loaded. Retry to reconnect.')
          const blob = await fullResp.blob()
          if (cancelled) return
          createdBlobUrl = URL.createObjectURL(blob)
          setBlobUrl(createdBlobUrl)
          setIsPdf(false)
        } else {
          // Unknown type: an iframe pointed at an unrenderable blob makes
          // the browser silently download a UUID-named file — show an
          // explicit "no preview" panel with a real download link instead.
          setPreviewUnavailable(true)
          setIsPdf(false)
        }
      })
      .catch((error) => {
        if (!cancelled) {
          setLoadError(error instanceof Error && !(error instanceof TypeError) ? error.message : 'The source could not be loaded. Check your connection and retry.')
          setIsPdf(false)
        }
      })

    return () => {
      cancelled = true
      cancelRetryPolling()
      if (createdBlobUrl) URL.revokeObjectURL(createdBlobUrl)
    }
  }, [inlineUrl, docUuid, loadAttempt, cancelRetryPolling])

  // Re-fetch docx text when processing completes
  useEffect(() => {
    if (!isDocx || processing) return
    let cancelled = false
    pollStatus(docUuid).then(res => {
      if (cancelled) return
      setLowQuality(Boolean(res.extraction_low_quality))
      if (res.status === 'error' || (res.complete && !res.raw_text)) {
        setExtractionError(res.error_message || "We couldn't extract any text from this document.")
        setExtractionRetryable(res.error_retryable !== false)
        setDocxText('')
      } else {
        setExtractionError(null)
        setDocxText(res.raw_text || '')
      }
    }).catch(() => {})
    return () => { cancelled = true }
  }, [isDocx, processing, docUuid])

  const handleRetryExtraction = useCallback(async () => {
    if (retryPending.current) return
    retryPending.current = true
    const generation = retryGeneration.current
    setRetrying(true)
    setExtractionError(null)
    const finish = () => { retryPending.current = false; setRetrying(false) }
    const poll = async () => {
      try {
        const res = await pollStatus(docUuid)
        if (generation !== retryGeneration.current) return
        if (res.complete || (!res.processing && res.status !== 'extracting' && res.status !== 'readying')) {
          setLowQuality(Boolean(res.extraction_low_quality))
          if (res.status === 'error' || (res.complete && !res.raw_text)) {
            setExtractionError(res.error_message || "We couldn't extract any text from this document.")
            setExtractionRetryable(res.error_retryable !== false)
            setDocxText('')
          } else { setDocxText(res.raw_text || ''); setExtractionError(null) }
          finish()
        } else retryTimer.current = window.setTimeout(poll, 3000)
      } catch {
        if (generation !== retryGeneration.current) return
        setLoadError('Processing status could not be loaded. Retry the source to reconnect; the extraction may still finish.')
        finish()
      }
    }
    try {
      await retryExtraction(docUuid)
      if (generation !== retryGeneration.current) return
      setDocxText(null)
      retryTimer.current = window.setTimeout(poll, 3000)
    } catch (err) {
      if (generation !== retryGeneration.current) return
      setExtractionError(err instanceof Error ? err.message : 'Retry failed.')
      finish()
    }
  }, [docUuid])

  // Load PDF document by streaming from the server. pdfjs issues byte-range
  // requests under the hood so we don't block on the full file; pages render
  // as they arrive instead of after a multi-minute arrayBuffer wait.
  useEffect(() => {
    if (isPdf !== true) return
    let cancelled = false

    // SECURITY: this viewer is deliberately built on the raw pdfjs API only.
    // CVE-2026-16633 (GHSA-hq66-cqwq-w95j, pdfjs-dist >=5.6.83 <6.2.108) lets a
    // malicious PDF run arbitrary JS in the hosting origin -- but only through
    // embedded-script execution, which lives in the annotation layer and the
    // bundled viewer, not here. `enableScripting` is not a getDocument option;
    // it is an AnnotationLayer/PDFViewer option defaulting to false in the API
    // (`params.enableScripting === true`) and true in the bundled viewer. We
    // render canvas + text layer ourselves, so pdf.sandbox is never loaded and
    // that path is unreachable.
    //
    // That CVE is remediated as of pdfjs-dist 6.2.108, which this project now
    // pins at or above. The caution still stands for the layers above: before
    // adding an annotation layer, switching to `pdfjs-dist/web/pdf_viewer`, or
    // wiring PDFScriptingManager, pass enableScripting: false explicitly.
    // Uploaded PDFs are untrusted and are rendered in other team members'
    // browsers, and no CSP is set.
    const loadTask = pdfjsLib.getDocument({
      url: inlineUrl,
      withCredentials: true,
    })
    loadTask.promise
      .then(async (doc) => {
        if (cancelled) {
          // pdfjs 6 removed PDFDocumentProxy.destroy(); tearing down the
          // loading task disposes the document and its worker together, and
          // the task is what we still hold here.
          void loadTask.destroy()
          return
        }
        pdfDocRef.current = doc
        const pageWidth = await widestPdfPage(doc)
        if (cancelled) return
        const viewportWidth = containerRef.current?.parentElement?.clientWidth || window.innerWidth
        const fitScale = fitPdfScale(pageWidth, viewportWidth)
        const initialScale = initialPdfScale(pageWidth, viewportWidth, effectiveTerms.length > 0)
        setPdfPageWidth(pageWidth)
        setPdfViewportWidth(viewportWidth)
        setPdfFitScale(fitScale)
        setPdfFitMode(initialScale === fitScale)
        setZoom(2)
        renderAllPages(doc, initialScale)
      })
      .catch(() => {
        if (!cancelled) { setLoadError('The PDF preview could not be loaded. Retry the preview or open the original file.'); setIsPdf(false) }
      })

    return () => {
      cancelled = true
      pdfDocRef.current = null
      void loadTask.destroy()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isPdf, inlineUrl])

  // Re-render pages when zoom changes
  useEffect(() => {
    if (isPdf !== true || !pdfDocRef.current) return
    renderAllPages(pdfDocRef.current)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [zoomLevel])

  // The terms and page a render in flight must highlight when it finishes. A
  // citation clicked mid-render can't highlight itself (applyHighlights waits
  // for the pages), and the render's own closure holds the earlier citation.
  const latestTermsRef = useRef(effectiveTerms)
  const latestPageRef = useRef(effectivePage)
  useEffect(() => {
    latestTermsRef.current = effectiveTerms
    latestPageRef.current = effectivePage
  }, [effectiveTerms, effectivePage])

  // Re-apply highlights when terms change
  useEffect(() => {
    if (isPdf !== true || !pdfDocRef.current) return
    applyHighlights(pdfDocRef.current, effectiveTerms, effectivePage).catch(err => {
      console.error('[DocumentViewer] applyHighlights failed:', err)
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [effectiveTerms, effectivePage])

  const renderAllPages = useCallback(async (doc: pdfjsLib.PDFDocumentProxy, scaleOverride?: number) => {
    const generation = ++renderGenerationRef.current
    renderScaleRef.current = scaleOverride ?? zoomLevel
    if (renderingRef.current) return
    renderingRef.current = true

    const container = containerRef.current
    if (!container) { renderingRef.current = false; return }

    // Clear existing pages
    container.innerHTML = ''
    const dpr = window.devicePixelRatio || 1
    const scale = renderScaleRef.current

    for (let i = 1; i <= doc.numPages; i++) {
      const page = await doc.getPage(i)
      const viewport = page.getViewport({ scale })

      // Page wrapper
      const wrapper = document.createElement('div')
      wrapper.style.position = 'relative'
      wrapper.style.width = `${Math.floor(viewport.width)}px`
      wrapper.style.margin = '10px auto'
      wrapper.style.boxShadow = '0 2px 8px rgba(0,0,0,0.15)'
      wrapper.style.backgroundColor = '#fff'
      wrapper.dataset.pageNum = String(i)

      // Canvas
      const canvas = document.createElement('canvas')
      canvas.width = Math.floor(viewport.width * dpr)
      canvas.height = Math.floor(viewport.height * dpr)
      canvas.style.width = `${Math.floor(viewport.width)}px`
      canvas.style.height = `${Math.floor(viewport.height)}px`
      canvas.style.display = 'block'

      // Overlay for highlights
      const overlay = document.createElement('div')
      overlay.className = 'pdf-overlay'
      overlay.style.position = 'absolute'
      overlay.style.left = '0'
      overlay.style.top = '0'
      overlay.style.width = canvas.style.width
      overlay.style.height = canvas.style.height
      overlay.style.pointerEvents = 'none'

      wrapper.appendChild(canvas)
      wrapper.appendChild(overlay)
      container.appendChild(wrapper)

      // Render page on canvas
      const ctx = canvas.getContext('2d')!
      await page.render({
        canvas,
        canvasContext: ctx,
        viewport,
        transform: [dpr, 0, 0, dpr, 0, 0],
      }).promise
    }

    renderingRef.current = false

    // A zoom/refit requested during this render was queued, not dropped. Run
    // the latest scale before applying highlights so both use the same pages.
    if (generation !== renderGenerationRef.current) {
      await renderAllPages(doc, renderScaleRef.current)
      return
    }

    // Apply the current highlights after rendering, not the ones this render
    // started with: a citation chosen meanwhile was skipped while rendering.
    const terms = latestTermsRef.current
    if (terms.length > 0) {
      applyHighlights(doc, terms, latestPageRef.current, scale).catch(err => {
        console.error('[DocumentViewer] applyHighlights failed:', err)
      })
    }
  }, [zoomLevel])

  const applyHighlights = useCallback(async (doc: pdfjsLib.PDFDocumentProxy, terms: string[], preferPage: number | null = null, scaleOverride?: number) => {
    const container = containerRef.current
    if (!container || renderingRef.current) return
    const generation = renderGenerationRef.current

    // Clear all existing highlights
    container.querySelectorAll('.pdf-highlight').forEach(el => el.remove())

    if (terms.length === 0) {
      setTotalHighlights(0)
      setCurrentHighlight(0)
      setHighlightMiss(false)
      // No passage to search for, but a caller can still know the page — a
      // citation whose preview text is empty, say. Honour it rather than
      // silently leaving the reader on page 1; there is no "miss" to report
      // because no search was attempted.
      if (preferPage != null) {
        requestAnimationFrame(() => {
          requestAnimationFrame(() => scrollToPage(preferPage))
        })
      }
      return
    }

    // PDFs break runs of text into many TextItems — a single visible phrase like
    // "University of Idaho" can span 1..N items. So instead of substring-matching
    // against each item independently, we concatenate the page's text into one
    // string (with a space between items so adjacent tokens don't fuse) and
    // keep a parallel map from each char position back to (itemIdx, localIdx).
    // We then search in the concatenated string and project matches back to
    // per-item rectangles.
    type TextItem = { str: string; transform: number[]; width: number; height: number }
    type CharRef = { itemIdx: number; localIdx: number } | null

    let matchCount = 0
    // First match found on the hinted page — becomes the initial scroll
    // target so a common value doesn't land the user on the wrong occurrence.
    let preferredMatchIdx = -1

    for (let i = 1; i <= doc.numPages; i++) {
      const page = await doc.getPage(i)
      if (generation !== renderGenerationRef.current) return
      const viewport = page.getViewport({ scale: scaleOverride ?? zoomLevel })
      // pdfjs's built-in getTextContent() uses `for await..of` on a
      // ReadableStream, which throws on Safari versions that don't implement
      // ReadableStream[Symbol.asyncIterator]. Drive the stream by hand.
      const textItems = await readTextItems(page)
      if (generation !== renderGenerationRef.current) return
      const wrapper = container.querySelector(`[data-page-num="${i}"]`)
      const overlay = wrapper?.querySelector('.pdf-overlay')
      if (!overlay) continue

      const items: TextItem[] = []
      for (const raw of textItems) {
        if (raw && typeof raw === 'object' && 'str' in raw) items.push(raw as TextItem)
      }

      const charRefs: CharRef[] = []
      let concat = ''
      for (let idx = 0; idx < items.length; idx++) {
        const s = items[idx].str
        for (let j = 0; j < s.length; j++) {
          charRefs.push({ itemIdx: idx, localIdx: j })
          concat += s[j]
        }
        if (s.length > 0 && idx < items.length - 1) {
          charRefs.push(null) // separator — not part of any item
          concat += ' '
        }
      }
      // Match in normalized space (case, unicode quotes/dashes, whitespace
      // runs) and project hits back onto real char positions, so verbatim
      // passages match even when the LLM and the PDF text layer disagree on
      // punctuation encoding.
      const { norm: concatNorm, map: normMap } = normalizeWithMap(concat)

      for (const term of terms) {
        if (!term) continue
        const needle = normalizeWithMap(term).norm
        if (!needle) continue

        let from = 0
        while (from < concatNorm.length) {
          const normStart = concatNorm.indexOf(needle, from)
          if (normStart === -1) break
          from = normStart + 1
          const matchStart = normMap[normStart]
          const matchEnd = normMap[normStart + needle.length - 1] + 1

          // Gather the span of each item that is covered by this match.
          const perItem = new Map<number, { start: number; end: number }>()
          for (let k = matchStart; k < matchEnd; k++) {
            const ref = charRefs[k]
            if (!ref) continue
            const existing = perItem.get(ref.itemIdx)
            if (!existing) {
              perItem.set(ref.itemIdx, { start: ref.localIdx, end: ref.localIdx })
            } else {
              if (ref.localIdx < existing.start) existing.start = ref.localIdx
              if (ref.localIdx > existing.end) existing.end = ref.localIdx
            }
          }

          for (const [itemIdx, span] of perItem) {
            const textItem = items[itemIdx]
            const textStr = textItem.str
            if (!textStr) continue

            const fontHeight = Math.sqrt(
              textItem.transform[2] * textItem.transform[2] +
              textItem.transform[3] * textItem.transform[3]
            ) || textItem.height || 10

            const tx = textItem.transform[4]
            const ty = textItem.transform[5]

            const vt = viewport.transform
            const vpX = vt[0] * tx + vt[2] * ty + vt[4]
            const vpY = vt[1] * tx + vt[3] * ty + vt[5]
            const fontHeightVp = fontHeight * viewport.scale

            const fullWidth = textItem.width * viewport.scale
            const charCount = textStr.length
            const xOffset = charCount > 0 ? (span.start / charCount) * fullWidth : 0
            const matchLen = span.end - span.start + 1
            const matchWidth = charCount > 0 ? (matchLen / charCount) * fullWidth : fullWidth

            const hl = document.createElement('div')
            hl.className = 'pdf-highlight'
            hl.dataset.highlightIndex = String(matchCount)
            Object.assign(hl.style, {
              position: 'absolute',
              left: `${vpX + xOffset}px`,
              top: `${vpY - fontHeightVp}px`,
              width: `${matchWidth}px`,
              height: `${fontHeightVp}px`,
              backgroundColor: HIGHLIGHT_COLOR,
              opacity: '0.45',
              pointerEvents: 'none',
              borderRadius: '2px',
            })
            overlay.appendChild(hl)
          }

          if (preferPage != null && i === preferPage && preferredMatchIdx === -1) {
            preferredMatchIdx = matchCount
          }
          matchCount++
        }
      }

      // Also search AcroForm / widget annotations — form-field values don't
      // appear in the page's text layer, but many extractions pull from them.
      try {
        const annotations = await page.getAnnotations()
        for (const ann of annotations) {
          const a = ann as { subtype?: string; fieldType?: string; fieldValue?: unknown; rect?: number[] }
          if (a.subtype !== 'Widget' || a.fieldType !== 'Tx') continue
          const rawValue = a.fieldValue
          if (rawValue === undefined || rawValue === null) continue
          const fieldVal = Array.isArray(rawValue) ? rawValue.join(' ') : String(rawValue)
          const fieldLower = fieldVal.toLowerCase().replace(/\s+/g, ' ').trim()
          if (!fieldLower || !a.rect || a.rect.length < 4) continue

          for (const term of terms) {
            if (!term) continue
            const termLower = term.toLowerCase().replace(/\s+/g, ' ').trim()
            if (!termLower || !fieldLower.includes(termLower)) continue

            // pdfjs 6 dropped convertToViewportRectangle; it transformed the
            // two corners, which is what convertToViewportPoint does one at a
            // time. The min/abs below already normalise the result, so the
            // corner order does not matter.
            const [rx1, ry1, rx2, ry2] = a.rect
            const [vx1, vy1] = viewport.convertToViewportPoint(rx1, ry1)
            const [vx2, vy2] = viewport.convertToViewportPoint(rx2, ry2)
            const left = Math.min(vx1, vx2)
            const top = Math.min(vy1, vy2)
            const width = Math.abs(vx2 - vx1)
            const height = Math.abs(vy2 - vy1)
            if (width <= 0 || height <= 0) continue

            const hl = document.createElement('div')
            hl.className = 'pdf-highlight'
            hl.dataset.highlightIndex = String(matchCount)
            Object.assign(hl.style, {
              position: 'absolute',
              left: `${left}px`,
              top: `${top}px`,
              width: `${width}px`,
              height: `${height}px`,
              backgroundColor: HIGHLIGHT_COLOR,
              opacity: '0.45',
              pointerEvents: 'none',
              borderRadius: '2px',
            })
            overlay.appendChild(hl)
            matchCount++
            break // one hit per field is enough
          }
        }
      } catch (err) {
        console.warn('[DocumentViewer] annotation search failed:', err)
      }
    }

    if (generation !== renderGenerationRef.current) return
    setTotalHighlights(matchCount)
    if (matchCount > 0) {
      setHighlightMiss(false)
      const initialIdx = preferredMatchIdx >= 0 ? preferredMatchIdx : 0
      setCurrentHighlight(initialIdx)
      // Double rAF ensures DOM layout is complete before scrolling
      requestAnimationFrame(() => {
        requestAnimationFrame(() => scrollToHighlightByIndex(initialIdx))
      })
    } else {
      // Nothing matched: say so instead of doing nothing, and at least jump
      // to the source page when we know it.
      setHighlightMiss(true)
      if (preferPage != null) {
        requestAnimationFrame(() => {
          requestAnimationFrame(() => scrollToPage(preferPage))
        })
      }
    }
  }, [zoomLevel])

  // Split-view resizing, rotation, and Full view change the available width.
  // Fit mode follows it; manual/readable zoom keeps its scale but updates the
  // horizontal-panning affordance.
  useEffect(() => {
    if (isPdf !== true || typeof ResizeObserver === 'undefined') return
    const scrollParent = containerRef.current?.parentElement
    if (!scrollParent) return
    let cancelled = false
    const observer = new ResizeObserver(entries => {
      const width = entries[0]?.contentRect.width || scrollParent.clientWidth
      setPdfViewportWidth(width)
      const doc = pdfDocRef.current
      if (!pdfFitMode || !doc || width <= 0) return
      void widestPdfPage(doc).then(pageWidth => {
        if (cancelled) return
        setPdfPageWidth(pageWidth)
        setPdfFitScale(fitPdfScale(pageWidth, width))
      })
    })
    observer.observe(scrollParent)
    return () => {
      cancelled = true
      observer.disconnect()
    }
  }, [isPdf, pdfFitMode])

  const scrollToPage = (pageNum: number) => {
    const container = containerRef.current
    if (!container) return
    const wrapper = container.querySelector(`[data-page-num="${pageNum}"]`) as HTMLElement | null
    const scrollParent = container.parentElement
    if (!wrapper || !scrollParent) return
    const targetRect = wrapper.getBoundingClientRect()
    const parentRect = scrollParent.getBoundingClientRect()
    const scrollTop = scrollParent.scrollTop + (targetRect.top - parentRect.top) - 20
    scrollParent.scrollTo({ top: Math.max(0, scrollTop), behavior: 'smooth' })
  }

  const scrollToHighlightByIndex = (index: number) => {
    const container = containerRef.current
    if (!container) return

    const allHighlights = container.querySelectorAll('.pdf-highlight')
    if (allHighlights.length === 0) return

    // A single match may have multiple rects (cross-text-item). Update opacity
    // by match index and scroll to the first rect of the active match.
    allHighlights.forEach((hl) => {
      const el = hl as HTMLElement
      const idx = Number(el.dataset.highlightIndex)
      el.style.opacity = idx === index ? '0.75' : '0.45'
    })

    const target = container.querySelector(
      `.pdf-highlight[data-highlight-index="${index}"]`
    ) as HTMLElement | null
    if (!target) return

    const scrollParent = container.parentElement
    if (!scrollParent) return

    const targetRect = target.getBoundingClientRect()
    const parentRect = scrollParent.getBoundingClientRect()
    const scrollTop = scrollParent.scrollTop + (targetRect.top - parentRect.top) - 150
    const targetLeft = scrollParent.scrollLeft + (targetRect.left - parentRect.left)
    const scrollLeft = targetRect.width > parentRect.width - 24
      ? targetLeft - 12
      : targetLeft - (parentRect.width - targetRect.width) / 2

    scrollParent.scrollTo({
      top: Math.max(0, scrollTop),
      left: Math.max(0, scrollLeft),
      behavior: 'smooth',
    })
  }

  const goToHighlight = useCallback((direction: 'next' | 'prev') => {
    if (totalHighlights === 0) return
    setCurrentHighlight(prev => {
      let next: number
      if (direction === 'next') {
        next = prev + 1 >= totalHighlights ? 0 : prev + 1
      } else {
        next = prev - 1 < 0 ? totalHighlights - 1 : prev - 1
      }
      requestAnimationFrame(() => scrollToHighlightByIndex(next))
      return next
    })
  }, [totalHighlights])

  // ----- DOCX/HTML search wiring -----

  const scrollDocxMatch = useCallback((index: number) => {
    const root = docxContentRef.current
    if (!root) return
    root.querySelectorAll<HTMLElement>('mark.doc-search-hl').forEach((el) => {
      const idx = Number(el.dataset.searchIdx)
      el.style.backgroundColor = idx === index ? '#fbbf24' : '#fde68a'
      el.style.outline = idx === index ? '2px solid #f59e0b' : 'none'
    })
    const target = root.querySelector<HTMLElement>(
      `mark.doc-search-hl[data-search-idx="${index}"]`,
    )
    if (target) target.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }, [])

  // Re-apply DOCX highlights when the query changes or the rendered HTML
  // is replaced (e.g. text re-poll after processing). effectiveTerms covers
  // both the find bar and extraction-driven highlights.
  useEffect(() => {
    if (!isDocx) return
    const root = docxContentRef.current
    if (!root) return
    const q = effectiveTerms[0] ?? ''
    const count = highlightHtmlSearch(root, q)
    setDocxMatchCount(count)
    setDocxCurrentMatch(0)
    setHighlightMiss(!!q && count === 0)
    if (count > 0) {
      requestAnimationFrame(() => scrollDocxMatch(0))
    }
  }, [isDocx, effectiveTerms, docxText, scrollDocxMatch])

  const goToDocxMatch = useCallback((direction: 'next' | 'prev') => {
    if (docxMatchCount === 0) return
    setDocxCurrentMatch(prev => {
      const next = direction === 'next'
        ? (prev + 1 >= docxMatchCount ? 0 : prev + 1)
        : (prev - 1 < 0 ? docxMatchCount - 1 : prev - 1)
      requestAnimationFrame(() => scrollDocxMatch(next))
      return next
    })
  }, [docxMatchCount, scrollDocxMatch])

  const zoomIn = useCallback(() => {
    setPdfFitMode(false)
    setZoom(prev => {
      const current = isPdf && pdfFitMode && pdfFitScale !== null ? pdfFitScale : ZOOM_LEVELS[prev]
      const next = ZOOM_LEVELS.findIndex(level => level > current + 0.001)
      return next < 0 ? ZOOM_LEVELS.length - 1 : next
    })
  }, [isPdf, pdfFitMode, pdfFitScale])

  const zoomOut = useCallback(() => {
    setPdfFitMode(false)
    setZoom(prev => {
      const current = isPdf && pdfFitMode && pdfFitScale !== null ? pdfFitScale : ZOOM_LEVELS[prev]
      for (let index = ZOOM_LEVELS.length - 1; index >= 0; index--) {
        if (ZOOM_LEVELS[index] < current - 0.001) return index
      }
      return 0
    })
  }, [isPdf, pdfFitMode, pdfFitScale])

  const resetZoom = useCallback(() => {
    if (!isPdf) {
      setZoom(2)
      return
    }
    const doc = pdfDocRef.current
    const viewportWidth = containerRef.current?.parentElement?.clientWidth || window.innerWidth
    if (!doc) {
      setPdfFitMode(true)
      return
    }
    void widestPdfPage(doc).then(pageWidth => {
      setPdfPageWidth(pageWidth)
      setPdfViewportWidth(viewportWidth)
      setPdfFitScale(fitPdfScale(pageWidth, viewportWidth))
      setPdfFitMode(true)
    })
  }, [isPdf])


  const btnStyle: React.CSSProperties = {
    display: 'flex', alignItems: 'center', justifyContent: 'center',
    width: 32, height: 32, borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)",
    background: '#fff', cursor: 'pointer', color: '#374151',
    fontSize: 'var(--workspace-font-control)', fontWeight: 500,
  }

  // Processing overlay - shown when document is still being processed
  const processingOverlay = processing ? (
    <div
      aria-live="polite"
      style={{
        position: 'absolute',
        top: 0,
        left: 0,
        right: 0,
        zIndex: 50,
        display: 'flex',
        justifyContent: 'center',
        padding: "var(--workspace-space-20) var(--workspace-space-24)",
      }}
    >
      <div style={{
        width: '100%',
        maxWidth: 420,
        padding: "var(--workspace-space-20) var(--workspace-space-24)",
        borderRadius: 'var(--ui-radius, 12px)',
        background: 'linear-gradient(135deg, var(--highlight-complement, #6a11cb), color-mix(in srgb, var(--highlight-color, #f1b300) 70%, #ffffff 30%))',
        color: '#fff',
        boxShadow: '0 4px 20px rgba(0,0,0,0.2)',
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)' }}>
          <div className="h-5 w-5 animate-spin rounded-full border-2 border-white/30 border-t-white shrink-0" />
          <div>
            <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600, lineHeight: 1.3 }}>
              {stageCopy(taskStatus).title}
            </div>
            <div style={{ fontSize: 'var(--workspace-font-meta)', opacity: 0.8, marginTop: 'var(--workspace-space-4)' }}>
              {stageCopy(taskStatus).message}
            </div>
          </div>
        </div>
        {/* Progress bar */}
        <div style={{
          marginTop: 'var(--workspace-space-16)',
          height: 4,
          borderRadius: 2,
          backgroundColor: 'rgba(255,255,255,0.2)',
          overflow: 'hidden',
        }}>
          <div
            className="animate-pulse"
            style={{
              height: '100%',
              borderRadius: 2,
              backgroundColor: 'rgba(255,255,255,0.7)',
              width: `${Math.round(stageCopy(taskStatus).progress * 100)}%`,
              transition: 'width 0.5s ease',
            }}
          />
        </div>
      </div>
    </div>
  ) : null

  // DOCX rendered HTML (must be before conditional returns for hooks rules)
  const docxHtml = useMemo(() => {
    if (!docxText) return ''
    return DOMPurify.sanitize(marked.parse(docxText) as string)
  }, [docxText])

  if (loadError) {
    return <div role="alert" style={{ padding: 'var(--workspace-space-24)', color: '#374151', fontSize: 'var(--workspace-font-body)', lineHeight: 1.6, overflowWrap: 'anywhere' }}>
      <h3 style={{ fontWeight: 600, marginBottom: 'var(--workspace-space-8)' }}>Source unavailable</h3>
      <p>{loadError}</p>
      <p style={{ marginTop: 'var(--workspace-space-8)' }}>{unavailableHelp}</p>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--workspace-space-12)', marginTop: 'var(--workspace-space-16)' }}>
        <button type="button" onClick={() => setLoadAttempt(value => value + 1)} style={{ padding: "var(--workspace-space-8) var(--workspace-space-16)", borderRadius: 'var(--workspace-radius-small)', border: '1px solid #9ca3af', background: '#fff', color: '#1f2937' }}>Retry source</button>
        <a href={inlineUrl} target="_blank" rel="noreferrer" style={{ padding: "var(--workspace-space-8) 0", color: '#1d4ed8' }}>Open original in new tab</a>
      </div>
    </div>
  }

  // Spreadsheet viewer for CSV / Excel
  if (isSpreadsheet) {
    return <SpreadsheetViewer docUuid={docUuid} processing={processing} taskStatus={taskStatus} highlightSheet={highlightSheet} highlightTerms={highlightTerms} />
  }

  // DOCX rendered markdown viewer
  if (isDocx) {
    return (
      <div ref={rootRef} {...fullView.rootProps} style={{ height: '100%', display: 'flex', flexDirection: 'column', position: 'relative', ...fullView.style }}>
        {processingOverlay}
        <div style={{
          display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'center', gap: 'var(--workspace-space-6)',
          padding: "var(--workspace-space-6) var(--workspace-space-12)", borderBottom: "1px solid var(--workspace-border)", backgroundColor: '#f9fafb',
          flexShrink: 0,
        }}>
          <button type="button" onClick={zoomOut} style={btnStyle} title="Zoom out" aria-label="Zoom out" disabled={zoom <= 0}>
            <ZoomOut size={16} />
          </button>
          <button type="button" onClick={resetZoom} style={{ ...btnStyle, width: 'auto', padding: "0 var(--workspace-space-12)" }} title="Reset zoom" aria-label="Reset zoom">
            {Math.round(zoomLevel * 100)}%
          </button>
          <button type="button" onClick={zoomIn} style={btnStyle} title="Zoom in" aria-label="Zoom in" disabled={zoom >= ZOOM_LEVELS.length - 1}>
            <ZoomIn size={16} />
          </button>
          <div style={{ width: 1, height: 20, backgroundColor: '#d1d5db', margin: "0 var(--workspace-space-4)" }} />
          <button type="button" onClick={openSearch} style={btnStyle} title="Find in document (⌘F / Ctrl+F)" aria-label="Find in document">
            <Search size={16} />
          </button>
          <FullViewButton expanded={fullView.expanded} onOpen={fullView.open} onClose={fullView.close} style={btnStyle} />
        </div>
        {searchOpen && (
          <DocumentSearchBar
            query={searchQuery}
            onQueryChange={setSearchQuery}
            currentMatch={docxMatchCount === 0 ? 0 : docxCurrentMatch + 1}
            totalMatches={docxMatchCount}
            onPrev={() => goToDocxMatch('prev')}
            onNext={() => goToDocxMatch('next')}
            onClose={closeSearch}
            autoFocus
          />
        )}
        {!searchOpen && highlightMiss && highlightTerms.length > 0 && (
          <div
            role="status"
            aria-live="polite"
            style={{
              display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-8)',
              padding: "var(--workspace-space-8) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', color: '#92400e',
              backgroundColor: '#fffbeb', borderBottom: '1px solid #fde68a',
              flexShrink: 0,
            }}
          >
            <AlertCircle size={15} style={{ flexShrink: 0 }} />
            <span style={{ flex: 1, overflow: 'hidden', whiteSpace: 'nowrap', textOverflow: 'ellipsis' }}>
              &ldquo;{highlightTerms[0]}&rdquo; not found in this document
            </span>
            {onClearHighlights && (
              <button
                type="button"
                onClick={onClearHighlights}
                aria-label="Dismiss"
                style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#92400e', display: 'flex', padding: 'var(--workspace-space-2)' }}
              >
                <X size={15} />
              </button>
            )}
          </div>
        )}
        <div role="region" aria-label="Extracted document text" tabIndex={0} style={{
          flex: 1, minHeight: 0, overflow: 'auto', backgroundColor: '#fff', position: 'relative',
        }}>
          {docxText === null ? (
            <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100%' }}>
              <Loader2 role="status" aria-label="Loading document" style={{ width: 32, height: 32, color: 'var(--highlight-on-light, #806600)', animation: 'spin 1s linear infinite' }} />
            </div>
          ) : extractionError ? (
            <div style={{
              display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
              gap: 'var(--workspace-space-16)', padding: 'var(--workspace-space-32)', height: '100%', textAlign: 'center',
            }}>
              <AlertCircle style={{ width: 40, height: 40, color: '#dc2626' }} />
              <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: '#111' }}>
                Text extraction failed
              </div>
              <div style={{ fontSize: 'var(--workspace-font-body)', color: '#555', maxWidth: 480, lineHeight: 1.5 }}>
                {extractionError}
              </div>
              {extractionRetryable && (
              <button
                type="button"
                onClick={handleRetryExtraction}
                disabled={retrying}
                style={{
                  display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
                  padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-body)', fontWeight: 500,
                  backgroundColor: retrying ? '#9ca3af' : 'var(--highlight-color)',
                  color: 'var(--highlight-text-color, #000)', border: 'none', borderRadius: 'var(--workspace-radius-small)',
                  cursor: retrying ? 'not-allowed' : 'pointer',
                }}
              >
                <RefreshCw
                  style={{
                    width: 14, height: 14,
                    animation: retrying ? 'spin 1s linear infinite' : undefined,
                  }}
                />
                {retrying ? 'Retrying...' : 'Retry extraction'}
              </button>
              )}
            </div>
          ) : (
            <div style={{
              padding: "var(--workspace-space-24) clamp(12px, 4vw, 48px)",
              maxWidth: 800,
              margin: '0 auto',
              fontSize: `calc(var(--workspace-font-body) * ${zoomLevel})`,
              lineHeight: 1.7,
              color: '#333',
            }}>
              {/* The extraction succeeded, so the error branch above never
                  runs — but the text below is mojibake, and Retry extraction
                  was only reachable from that branch. */}
              {lowQuality && (
                <div style={{
                  display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--workspace-space-12)',
                  padding: "var(--workspace-space-12) var(--workspace-space-12)", marginBottom: 'var(--workspace-space-16)',
                  fontSize: 'var(--workspace-font-control)', lineHeight: 1.4, color: '#92400e',
                  backgroundColor: '#fffbeb', border: '1px solid #fcd34d',
                  borderRadius: 'var(--workspace-radius-small)',
                }}>
                  <AlertCircle style={{ width: 16, height: 16, flexShrink: 0 }} />
                  <span style={{ flex: 1 }}>
                    Text extracted poorly &mdash; most of the stored text is unreadable.
                  </span>
                  <button
                    type="button"
                    onClick={handleRetryExtraction}
                    disabled={retrying}
                    style={{
                      display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)', flexShrink: 0,
                      padding: "var(--workspace-space-6) var(--workspace-space-12)", fontSize: 'var(--workspace-font-control)', fontWeight: 500,
                      backgroundColor: retrying ? '#9ca3af' : 'var(--highlight-color)',
                      color: 'var(--highlight-text-color, #000)', border: 'none', borderRadius: 'var(--workspace-radius-small)',
                      cursor: retrying ? 'not-allowed' : 'pointer',
                    }}
                  >
                    <RefreshCw
                      style={{
                        width: 13, height: 13,
                        animation: retrying ? 'spin 1s linear infinite' : undefined,
                      }}
                    />
                    {retrying ? 'Retrying...' : 'Retry extraction'}
                  </button>
                </div>
              )}
              <div
                ref={docxContentRef}
                className="chat-markdown"
                dangerouslySetInnerHTML={{ __html: docxHtml }}
              />
            </div>
          )}
        </div>
      </div>
    )
  }

  // Loading state
  if (isPdf === null) {
    return (
      <div style={{ height: '100%', display: 'flex', flexDirection: 'column', position: 'relative' }}>
        {processingOverlay}
        <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', backgroundColor: '#525659' }}>
          <div role="status" aria-live="polite" style={{ color: '#9ca3af', fontSize: 'var(--workspace-font-body)' }}>Loading document...</div>
        </div>
      </div>
    )
  }

  // Unknown format: no in-browser preview — offer the original for download.
  if (previewUnavailable) {
    return (
      <div style={{ height: '100%', display: 'flex', flexDirection: 'column', position: 'relative' }}>
        {processingOverlay}
        <div style={{
          flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center',
          justifyContent: 'center', gap: 'var(--workspace-space-16)', padding: 'var(--workspace-space-32)', textAlign: 'center',
          backgroundColor: '#f9fafb',
        }}>
          <FileText style={{ width: 40, height: 40, color: '#9ca3af' }} />
          <div style={{ fontSize: 'var(--workspace-font-card-title)', fontWeight: 600, color: '#111' }}>
            No preview available
          </div>
          <div style={{ fontSize: 'var(--workspace-font-body)', color: '#555', maxWidth: 420, lineHeight: 1.5 }}>
            This file is in a format the viewer can&rsquo;t display. You can download
            the original to open it in another application.
          </div>
          <a
            href={downloadUrl}
            style={{
              display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-6)',
              padding: "var(--workspace-space-8) var(--workspace-space-16)", fontSize: 'var(--workspace-font-body)', fontWeight: 500,
              backgroundColor: 'var(--highlight-color)', color: 'var(--highlight-text-color, #fff)',
              borderRadius: 'var(--workspace-radius-small)', textDecoration: 'none',
            }}
          >
            <Download style={{ width: 14, height: 14 }} />
            Download original
          </a>
        </div>
      </div>
    )
  }

  // Non-PDF fallback: iframe
  if (!isPdf) {
    return (
      <div {...fullView.rootProps} style={{ height: '100%', display: 'flex', flexDirection: 'column', position: 'relative', ...fullView.style }}>
        {processingOverlay}
        <div style={{
          display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'center', gap: 'var(--workspace-space-6)',
          padding: "var(--workspace-space-6) var(--workspace-space-12)", borderBottom: "1px solid var(--workspace-border)", backgroundColor: '#f9fafb',
          flexShrink: 0,
        }}>
          <button type="button" onClick={zoomOut} style={btnStyle} title="Zoom out" aria-label="Zoom out" disabled={zoom <= 0}>
            <ZoomOut size={16} />
          </button>
          <button type="button" onClick={resetZoom} style={{ ...btnStyle, width: 'auto', padding: "0 var(--workspace-space-12)" }} title="Reset zoom" aria-label="Reset zoom">
            {Math.round(zoomLevel * 100)}%
          </button>
          <button type="button" onClick={zoomIn} style={btnStyle} title="Zoom in" aria-label="Zoom in" disabled={zoom >= ZOOM_LEVELS.length - 1}>
            <ZoomIn size={16} />
          </button>
          <div style={{ width: 1, height: 20, backgroundColor: '#d1d5db', margin: "0 var(--workspace-space-4)" }} />
          <FullViewButton expanded={fullView.expanded} onOpen={fullView.open} onClose={fullView.close} style={btnStyle} />
        </div>
        <div style={{
          flex: 1, overflow: 'auto', display: 'flex', justifyContent: 'center',
          backgroundColor: '#525659',
        }}>
          <div style={{
            transform: `scale(${zoomLevel})`,
            transformOrigin: 'top center',
            width: `${100 / zoomLevel}%`,
            height: `${100 / zoomLevel}%`,
            minHeight: '100%',
          }}>
            {blobUrl ? (
              <iframe
                src={blobUrl}
                style={{ width: '100%', height: '100%', border: 'none' }}
                title="Document viewer"
              />
            ) : (
              <div role="status" aria-live="polite" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%', color: '#9ca3af', fontSize: 'var(--workspace-font-control)' }}>
                Loading...
              </div>
            )}
          </div>
        </div>
      </div>
    )
  }

  return (
    <div ref={rootRef} {...fullView.rootProps} style={{ height: '100%', display: 'flex', flexDirection: 'column', position: 'relative', ...fullView.style }}>
      {processingOverlay}

      {/* Toolbar */}
      <div style={{
        display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'center', gap: 'var(--workspace-space-6)',
        padding: "var(--workspace-space-6) var(--workspace-space-12)", borderBottom: "1px solid var(--workspace-border)", backgroundColor: '#f9fafb',
        flexShrink: 0,
      }}>
        <button type="button" onClick={zoomOut} style={btnStyle} title="Zoom out" aria-label="Zoom out" disabled={zoom <= 0}>
          <ZoomOut size={16} />
        </button>
        <button type="button" onClick={resetZoom} style={{ ...btnStyle, width: 'auto', padding: "0 var(--workspace-space-12)" }} title="Reset zoom" aria-label="Reset zoom">
          {Math.round(zoomLevel * 100)}%
        </button>
        <button type="button" onClick={zoomIn} style={btnStyle} title="Zoom in" aria-label="Zoom in" disabled={zoom >= ZOOM_LEVELS.length - 1}>
          <ZoomIn size={16} />
        </button>
        <div style={{ width: 1, height: 20, backgroundColor: '#d1d5db', margin: "0 var(--workspace-space-4)" }} />
        <button type="button" onClick={openSearch} style={btnStyle} title="Find in document (⌘F / Ctrl+F)" aria-label="Find in document">
          <Search size={16} />
        </button>
        <FullViewButton expanded={fullView.expanded} onOpen={fullView.open} onClose={fullView.close} style={btnStyle} />
      </div>

      {pdfHorizontalOverflow && (
        <div role="note" style={{
          padding: 'var(--workspace-space-4) var(--workspace-space-12)',
          fontSize: 'var(--workspace-font-meta)', color: '#526071', backgroundColor: '#f9fafb',
          borderBottom: '1px solid var(--workspace-border)', textAlign: 'center', flexShrink: 0,
        }}>
          Page wider than view · swipe or scroll sideways to see the rest
        </div>
      )}

      {searchOpen && (
        <DocumentSearchBar
          query={searchQuery}
          onQueryChange={setSearchQuery}
          currentMatch={totalHighlights === 0 ? 0 : currentHighlight + 1}
          totalMatches={totalHighlights}
          onPrev={() => goToHighlight('prev')}
          onNext={() => goToHighlight('next')}
          onClose={closeSearch}
          autoFocus
        />
      )}

      {/* PDF pages container */}
      <div role="region" aria-label="PDF document pages" tabIndex={0} style={{
        flex: 1, minHeight: 0, overflow: 'auto', backgroundColor: '#525659',
        position: 'relative',
      }}>
        <div ref={containerRef} style={{ paddingBottom: 'var(--workspace-space-20)' }} />

        {/* Highlight navigation bar — also shown in a "not found" state so a
            failed source lookup gives explicit feedback instead of nothing. */}
        {!searchOpen && !hideHighlightNavBar && (totalHighlights > 0 || (highlightMiss && highlightTerms.length > 0)) && (
          <div style={{
            position: 'sticky',
            bottom: 12,
            left: 0,
            right: 0,
            margin: "0 var(--workspace-space-24)",
            minHeight: 48,
            display: 'flex',
            alignItems: wrapCitationStatus ? 'flex-start' : 'center',
            gap: 'var(--workspace-space-8)',
            padding: wrapCitationStatus ? 'var(--workspace-space-8)' : "0 var(--workspace-space-8)",
            borderRadius: 'var(--workspace-radius-large)',
            border: "1px solid var(--workspace-border)",
            backdropFilter: 'blur(12px)',
            backgroundColor: 'rgba(255,255,255,0.85)',
            boxShadow: '0 2px 12px rgba(0,0,0,0.12)',
            zIndex: 100,
          }}>
            {totalHighlights > 0 && (
              <button
                type="button"
                onClick={() => goToHighlight('prev')}
                style={{
                  ...btnStyle,
                  width: 34, height: 34,
                  border: 'none',
                  background: 'none',
                }}
                title="Previous highlight"
                aria-label="Previous highlight"
              >
                <ChevronLeft size={18} />
              </button>
            )}
            <div
              role="status"
              aria-live="polite"
              style={{
                flex: 1,
                textAlign: wrapCitationStatus ? 'left' : 'center',
                fontSize: 'var(--workspace-font-body)',
                lineHeight: 1.4,
                color: '#374151',
                overflow: wrapCitationStatus ? 'auto' : 'hidden',
                maxHeight: undefined,
                whiteSpace: wrapCitationStatus ? 'normal' : 'nowrap',
                overflowWrap: wrapCitationStatus ? 'anywhere' : undefined,
                textOverflow: wrapCitationStatus ? undefined : 'ellipsis',
              }}
            >
              <span style={{ fontWeight: 700 }} title={effectiveTerms[0]}>
                &ldquo;{citationDisplayTerm}&rdquo;
              </span>
              {totalHighlights > 0 ? (
                <span style={{ marginLeft: wrapCitationStatus ? 0 : 'var(--workspace-space-6)', display: wrapCitationStatus ? 'block' : 'inline', color: '#6b7280', fontWeight: 400 }}>
                  {currentHighlight + 1} of {totalHighlights}
                </span>
              ) : (
                <span style={{ marginLeft: 'var(--workspace-space-6)', color: '#b45309', fontWeight: 500 }}>
                  {highlightMissLabel(effectivePage, highlightPageApproximate)}
                </span>
              )}
            </div>
            {totalHighlights > 0 && (
              <button
                type="button"
                onClick={() => goToHighlight('next')}
                style={{
                  ...btnStyle,
                  width: 34, height: 34,
                  border: 'none',
                  background: 'none',
                }}
                title="Next highlight"
                aria-label="Next highlight"
              >
                <ChevronRight size={18} />
              </button>
            )}
            {onClearHighlights && (
              <button
                type="button"
                onClick={onClearHighlights}
                style={{
                  ...btnStyle,
                  width: 34, height: 34,
                  border: 'none',
                  background: 'none',
                }}
                title="Clear highlights"
                aria-label="Clear highlights"
              >
                <X size={18} />
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
