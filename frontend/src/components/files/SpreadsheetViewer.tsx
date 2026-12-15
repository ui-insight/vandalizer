import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ZoomIn, ZoomOut, Search, AlertCircle, RefreshCw, Download } from 'lucide-react'
import { downloadFileUrl, fetchSheetJson, type SheetJsonResponse } from '../../api/files'
import { pollStatus, retryExtraction } from '../../api/documents'
import { DocumentSearchBar, useFindInDocumentHotkey } from './DocumentSearchBar'
import { FullViewButton, useFullView } from './viewerFullView'

type ServerSheet = SheetJsonResponse['sheets'][number]

interface SpreadsheetViewerProps {
  docUuid: string
  processing?: boolean
  taskStatus?: string | null
  highlightSheet?: string | null
  highlightTerms?: string[]
}

function citationSearchTerms(terms: string[]): string[] {
  const out = terms.flatMap(term => term.includes('|')
    ? term.split('|').map(part => part.trim()).filter(part => part && !/^[-:\s]+$/.test(part))
    : [term.trim()],
  )
  return [...new Set(out.filter(Boolean))]
}

function normalizedCellText(text: string): string {
  return text.toLowerCase().replace(/[$,\s]/g, '')
}

// A citation's short or numeric term ("$0", "25%", "Y1") is a whole cell:
// as a substring "0" is in every amount with a zero in it.
function wholeCellTerm(term: string): boolean {
  return term.length <= 3 || /^[-+]?[\d.]+%?$/.test(term)
}

const ZOOM_LEVELS = [0.5, 0.75, 1, 1.25, 1.5, 2]

export function SpreadsheetViewer({ docUuid, processing, taskStatus: _taskStatus, highlightSheet = null, highlightTerms = [] }: SpreadsheetViewerProps) {
  const [zoom, setZoom] = useState(2)
  const [headers, setHeaders] = useState<string[]>([])
  const [rows, setRows] = useState<string[][]>([])
  const [sheets, setSheets] = useState<string[]>([])
  const [activeSheet, setActiveSheet] = useState(0)
  const [serverSheets, setServerSheets] = useState<ServerSheet[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [sheetError, setSheetError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadAttempt, setLoadAttempt] = useState(0)

  // Text extraction is separate from the preview: a workbook can render here
  // and still have failed extraction (so chat can't read it), or fail both.
  // Spreadsheets never reach DocumentViewer's error panel, so this viewer has
  // to say so itself, with Retry only when a retry can help.
  const [extractionFailure, setExtractionFailure] = useState<{ message: string; retryable: boolean } | null>(null)
  const [retrying, setRetrying] = useState(false)
  const [reloadKey, setReloadKey] = useState(0)

  // Find-in-document state
  const rootRef = useRef<HTMLDivElement>(null)
  const fullView = useFullView()
  const tableScrollRef = useRef<HTMLDivElement>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [currentMatchIdx, setCurrentMatchIdx] = useState(0)

  const openSearch = useCallback(() => setSearchOpen(true), [])
  const closeSearch = useCallback(() => {
    setSearchOpen(false)
    setSearchQuery('')
  }, [])
  useFindInDocumentHotkey(rootRef, searchOpen, openSearch, closeSearch)

  // Compute matches across the active sheet (header row uses r = -1). Typed
  // Find uses its query; a citation instead uses cell-level preview terms.
  const matches = useMemo(() => {
    const terms = searchOpen ? [searchQuery.trim()] : citationSearchTerms(highlightTerms)
    const queries = [...new Set(terms.filter(Boolean).map(normalizedCellText))].filter(Boolean)
    if (!queries.length) return [] as Array<{ r: number; c: number; terms: number[] }>
    const hits = (cell: string): number[] => {
      const normalized = normalizedCellText(cell)
      return queries.flatMap((query, t) => {
        const hit = !searchOpen && wholeCellTerm(query) ? normalized === query : normalized.includes(query)
        return hit ? [t] : []
      })
    }
    const out: Array<{ r: number; c: number; terms: number[] }> = []
    headers.forEach((h, c) => {
      const t = hits(h)
      if (t.length) out.push({ r: -1, c, terms: t })
    })
    rows.forEach((row, r) => {
      row.forEach((cell, c) => {
        const t = hits(cell)
        if (t.length) out.push({ r, c, terms: t })
      })
    })
    return out
  }, [searchOpen, searchQuery, highlightTerms, headers, rows])

  // A citation lands on the row that matches the most of its terms (label
  // and value: "| Equipment | $0 |" is the Equipment row), on that row's last
  // match, which favors the supporting value over its label.
  const citationMatchIdx = useMemo(() => {
    if (!matches.length) return 0
    const byRow = new Map<number, Set<number>>()
    for (const m of matches) {
      const seen = byRow.get(m.r) ?? new Set<number>()
      m.terms.forEach(t => seen.add(t))
      byRow.set(m.r, seen)
    }
    let best = 0
    let bestCount = 0
    matches.forEach((m, i) => {
      const count = byRow.get(m.r)!.size
      if (count >= bestCount) {
        best = i
        bestCount = count
      }
    })
    return best
  }, [matches])

  useEffect(() => {
    setCurrentMatchIdx(searchOpen ? 0 : citationMatchIdx)
  }, [matches, searchOpen, citationMatchIdx])

  // Map (r,c) → match index for fast cell lookup during render.
  const matchIndexByKey = useMemo(() => {
    const m = new Map<string, number>()
    matches.forEach((pos, i) => m.set(`${pos.r}:${pos.c}`, i))
    return m
  }, [matches])

  // Scroll the active match into view.
  useEffect(() => {
    if (matches.length === 0) return
    const target = matches[currentMatchIdx]
    if (!target) return
    const container = tableScrollRef.current
    if (!container) return
    const sel = `[data-cell-r="${target.r}"][data-cell-c="${target.c}"]`
    const el = container.querySelector<HTMLElement>(sel)
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' })
  }, [currentMatchIdx, matches])

  const goToMatch = useCallback((direction: 'next' | 'prev') => {
    if (matches.length === 0) return
    setCurrentMatchIdx(prev => {
      if (direction === 'next') return prev + 1 >= matches.length ? 0 : prev + 1
      return prev - 1 < 0 ? matches.length - 1 : prev - 1
    })
  }, [matches.length])

  const url = downloadFileUrl(docUuid)
  const zoomLevel = ZOOM_LEVELS[zoom]

  function showServerSheet(sheets: ServerSheet[], index: number) {
    const s = sheets[index]
    setHeaders(s?.headers ?? [])
    setRows(s?.rows ?? [])
    setActiveSheet(index)
  }

  // Load the spreadsheet. Parsing happens on the server for every format we
  // render — .xlsx, .xls and .csv — so the browser never runs a spreadsheet
  // parser over an untrusted upload. It used to: SheetJS handled .csv and .xls
  // here, and that package left npm at 0.18.5 carrying two HIGH CVEs with no
  // upgrade path, one of them prototype pollution on a crafted workbook.
  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    setServerSheets(null)

    fetchSheetJson(docUuid)
      .then((json) => {
        if (cancelled) return
        setServerSheets(json.sheets)
        setSheets(json.sheets.map(s => s.name))
        showServerSheet(json.sheets, 0)
        setLoading(false)
      })
      .catch((err) => {
        if (cancelled) return
        setError(
          err instanceof Error ? err.message : 'Failed to load spreadsheet',
        )
        setLoading(false)
      })

    return () => { cancelled = true }
  }, [docUuid, loadAttempt, reloadKey])

  // A citation chooses only its named worksheet. A missing sheet is disclosed;
  // it never triggers a search through unrelated tabs.
  useEffect(() => {
    if (!serverSheets) return
    const index = highlightSheet
      ? serverSheets.findIndex(sheet => sheet.name.toLowerCase() === highlightSheet.toLowerCase())
      : 0
    if (index < 0) {
      setSheetError(`Sheet “${highlightSheet}” was not found in this workbook.`)
      showServerSheet(serverSheets, 0)
      return
    }
    setSheetError(null)
    showServerSheet(serverSheets, index)
  }, [highlightSheet, serverSheets])

  useEffect(() => {
    if (processing) return
    let cancelled = false
    pollStatus(docUuid)
      .then((res) => {
        if (cancelled) return
        setExtractionFailure(
          res.status === 'error'
            ? {
                message: res.error_message || "We couldn't extract any text from this spreadsheet.",
                retryable: res.error_retryable !== false,
              }
            : null,
        )
      })
      .catch(() => {})
    return () => { cancelled = true }
  }, [docUuid, processing, reloadKey])

  const handleRetryExtraction = useCallback(async () => {
    setRetrying(true)
    try {
      await retryExtraction(docUuid)
      const interval = window.setInterval(async () => {
        try {
          const res = await pollStatus(docUuid)
          if (res.complete || (!res.processing && res.status !== 'extracting' && res.status !== 'readying')) {
            window.clearInterval(interval)
            setRetrying(false)
            setReloadKey(k => k + 1)
          }
        } catch {
          window.clearInterval(interval)
          setRetrying(false)
          setReloadKey(k => k + 1)
        }
      }, 3000)
    } catch (err) {
      setExtractionFailure({ message: err instanceof Error ? err.message : 'Retry failed.', retryable: true })
      setRetrying(false)
    }
  }, [docUuid])

  const requestedSheetSelected = !highlightSheet
    || sheets[activeSheet]?.toLowerCase() === highlightSheet.toLowerCase()
  const citationWarning = sheetError ?? (
    requestedSheetSelected && !searchOpen && highlightTerms.length > 0 && matches.length === 0
      ? `The cited passage was not found in ${sheets[activeSheet] || 'this sheet'}. The saved preview may describe an earlier version.`
      : null
  )

  const retryButton = (
    <button
      type="button"
      onClick={handleRetryExtraction}
      disabled={retrying}
      style={{
        display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0,
        padding: '6px 12px', fontSize: 13, fontWeight: 500,
        backgroundColor: retrying ? '#9ca3af' : 'var(--highlight-color)',
        color: '#fff', border: 'none', borderRadius: 6,
        cursor: retrying ? 'not-allowed' : 'pointer',
      }}
    >
      <RefreshCw style={{ width: 13, height: 13, animation: retrying ? 'spin 1s linear infinite' : undefined }} />
      {retrying ? 'Retrying...' : 'Retry extraction'}
    </button>
  )

  const handleSheetChange = (index: number) => {
    if (serverSheets) showServerSheet(serverSheets, index)
  }

  const btnStyle: React.CSSProperties = {
    display: 'flex', alignItems: 'center', justifyContent: 'center',
    width: 32, height: 32, borderRadius: 'var(--workspace-radius-small)', border: "1px solid var(--workspace-border)",
    background: '#fff', cursor: 'pointer', color: '#374151',
    fontSize: 'var(--workspace-font-control)', fontWeight: 500,
  }

  if (loading) {
    return (
      <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', backgroundColor: '#f9fafb' }}>
        <div role="status" aria-live="polite" style={{ color: '#59616b', fontSize: 'var(--workspace-font-body)' }}>Loading spreadsheet...</div>
      </div>
    )
  }

  if (error) {
    // The server's 404 text says nothing a user can act on; a 422 carries the
    // reason (a damaged workbook, a binary named .csv) and is shown as is.
    const previewReason = error === 'Sheet rendering not available' ? null : error
    // A damaged workbook fails the preview and extraction with one message.
    const showPreviewReason = previewReason && previewReason !== extractionFailure?.message
    return (
      <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', backgroundColor: '#f9fafb' }}>
        <div role="alert" style={{
          display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 12,
          maxWidth: 480, padding: 32, textAlign: 'center',
        }}>
          <AlertCircle style={{ width: 36, height: 36, color: '#dc2626' }} aria-hidden="true" />
          <div style={{ fontSize: 15, fontWeight: 600, color: '#111' }}>
            {extractionFailure ? "This spreadsheet couldn't be read" : "This spreadsheet can't be previewed"}
          </div>
          {showPreviewReason && (
            <div style={{ fontSize: 14, color: '#555', lineHeight: 1.5 }}>{previewReason}</div>
          )}
          {extractionFailure && (
            <div style={{ fontSize: 14, color: '#555', lineHeight: 1.5 }}>{extractionFailure.message}</div>
          )}
          {!previewReason && !extractionFailure && (
            <div style={{ fontSize: 14, color: '#555', lineHeight: 1.5 }}>
              Download it to open it in Excel.
            </div>
          )}
          <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
            {extractionFailure?.retryable && retryButton}
            {!extractionFailure && (
              <button type="button" className="workspace-action" onClick={() => setLoadAttempt(value => value + 1)}>Retry spreadsheet</button>
            )}
            <a
              href={url}
              download
              style={{
                display: 'flex', alignItems: 'center', gap: 6,
                padding: '6px 12px', fontSize: 13, fontWeight: 500,
                color: '#374151', border: '1px solid #d1d5db', borderRadius: 6,
                backgroundColor: '#fff', textDecoration: 'none',
              }}
            >
              <Download style={{ width: 13, height: 13 }} aria-hidden="true" />
              Download
            </a>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div ref={rootRef} {...fullView.rootProps} style={{ height: '100%', display: 'flex', flexDirection: 'column', position: 'relative', ...fullView.style }}>
      {/* Processing overlay */}
      {processing && (
        <div role="status" aria-live="polite" style={{
          position: 'absolute', top: 0, left: 0, right: 0, zIndex: 50,
          display: 'flex', justifyContent: 'center', padding: "var(--workspace-space-20) var(--workspace-space-24)",
        }}>
          <div style={{
            width: '100%', maxWidth: 420, padding: "var(--workspace-space-20) var(--workspace-space-24)", borderRadius: 'var(--ui-radius, 12px)',
            background: 'linear-gradient(135deg, var(--highlight-complement, #6a11cb), color-mix(in srgb, var(--highlight-color, #f1b300) 70%, #ffffff 30%))',
            color: '#fff', boxShadow: '0 4px 20px rgba(0,0,0,0.2)',
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--workspace-space-12)' }}>
              <div className="h-5 w-5 animate-spin rounded-full border-2 border-white/30 border-t-white shrink-0" />
              <div>
                <div style={{ fontSize: 'var(--workspace-font-body)', fontWeight: 600 }}>Processing Your Document...</div>
                <div style={{ fontSize: 'var(--workspace-font-meta)', opacity: 0.8, marginTop: 'var(--workspace-space-4)' }}>Please wait while we prepare your document.</div>
              </div>
            </div>
          </div>
        </div>
      )}

      {extractionFailure && (
        <div role="alert" style={{
          display: 'flex', alignItems: 'center', gap: 10, flexShrink: 0,
          padding: '10px 12px', fontSize: 13, lineHeight: 1.4, color: '#991b1b',
          backgroundColor: '#fef2f2', borderBottom: '1px solid #fecaca',
        }}>
          <AlertCircle style={{ width: 16, height: 16, flexShrink: 0 }} aria-hidden="true" />
          <span style={{ flex: 1 }}>
            <strong>Text extraction failed</strong> &mdash; chat and extraction can&rsquo;t read this spreadsheet. {extractionFailure.message}
          </span>
          {extractionFailure.retryable && retryButton}
        </div>
      )}

      {citationWarning && (
        <div role="alert" style={{
          display: 'flex', alignItems: 'center', gap: 10, flexShrink: 0,
          padding: '10px 12px', fontSize: 13, lineHeight: 1.4, color: '#92400e',
          backgroundColor: '#fffbeb', borderBottom: '1px solid #fde68a',
        }}>
          <AlertCircle style={{ width: 16, height: 16, flexShrink: 0 }} aria-hidden="true" />
          <span>{citationWarning}</span>
        </div>
      )}

      {/* Toolbar */}
      <div style={{
        display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'center', gap: 'var(--workspace-space-6)',
        padding: "var(--workspace-space-6) var(--workspace-space-12)", borderBottom: "1px solid var(--workspace-border)", backgroundColor: '#f9fafb',
        flexShrink: 0,
      }}>
        <button type="button" onClick={() => setZoom(prev => Math.max(prev - 1, 0))} style={btnStyle} title="Zoom out" aria-label="Zoom out" disabled={zoom <= 0}>
          <ZoomOut size={16} />
        </button>
        <button type="button" onClick={() => setZoom(2)} style={{ ...btnStyle, width: 'auto', padding: "0 var(--workspace-space-12)" }} title="Reset zoom" aria-label="Reset zoom">
          {Math.round(zoomLevel * 100)}%
        </button>
        <button type="button" onClick={() => setZoom(prev => Math.min(prev + 1, ZOOM_LEVELS.length - 1))} style={btnStyle} title="Zoom in" aria-label="Zoom in" disabled={zoom >= ZOOM_LEVELS.length - 1}>
          <ZoomIn size={16} />
        </button>
        <div style={{ width: 1, height: 20, backgroundColor: '#d1d5db', margin: "0 var(--workspace-space-4)" }} />
        <button type="button" onClick={openSearch} style={btnStyle} title="Find in document (⌘F / Ctrl+F)" aria-label="Find in document">
          <Search size={16} />
        </button>
        <FullViewButton expanded={fullView.expanded} onOpen={fullView.open} onClose={fullView.close} style={btnStyle} />
      </div>

      {/* Sheet tabs */}
      {sheets.length > 1 && (
        <div role="group" aria-label="Worksheets" style={{
          display: 'flex', gap: 0, borderBottom: "1px solid var(--workspace-border)",
          backgroundColor: '#f3f4f6', flexShrink: 0, overflowX: 'auto',
        }}>
          {sheets.map((name, i) => (
            <button
              key={name}
              type="button"
              aria-pressed={i === activeSheet}
              onClick={() => handleSheetChange(i)}
              style={{
                padding: "var(--workspace-space-6) var(--workspace-space-16)", fontSize: 'var(--workspace-font-meta)', fontWeight: i === activeSheet ? 600 : 400,
                color: i === activeSheet ? '#111827' : '#59616b',
                backgroundColor: i === activeSheet ? '#fff' : 'transparent',
                borderBottom: i === activeSheet ? '2px solid var(--highlight-color, #eab308)' : '2px solid transparent',
                border: 'none', borderRight: "1px solid var(--workspace-border)",
                cursor: 'pointer', whiteSpace: 'nowrap', fontFamily: 'inherit',
              }}
            >
              {name}
            </button>
          ))}
        </div>
      )}

      {searchOpen && (
        <DocumentSearchBar
          query={searchQuery}
          onQueryChange={setSearchQuery}
          currentMatch={matches.length === 0 ? 0 : currentMatchIdx + 1}
          totalMatches={matches.length}
          onPrev={() => goToMatch('prev')}
          onNext={() => goToMatch('next')}
          onClose={closeSearch}
          autoFocus
        />
      )}

      {/* Table */}
      <div ref={tableScrollRef} role="region" aria-label={`Spreadsheet: ${sheets[activeSheet] || 'data'}`} tabIndex={0} style={{ flex: 1, overflow: 'auto', backgroundColor: '#fff', position: 'relative' }}>
        <div style={{
          transform: `scale(${zoomLevel})`,
          transformOrigin: 'top left',
          width: `${100 / zoomLevel}%`,
        }}>
          {headers.length === 0 && rows.length === 0 ? (
            <div role="status" style={{ padding: 40, textAlign: 'center', color: '#59616b', fontSize: 'var(--workspace-font-body)' }}>
              This sheet is empty
            </div>
          ) : (
            <table style={{
              width: '100%', borderCollapse: 'collapse', fontSize: 'var(--workspace-font-control)',
            }}>
              {headers.length > 0 && (
                <thead>
                  <tr>
                    <th scope="col" style={{
                      padding: "var(--workspace-space-8) var(--workspace-space-12)", textAlign: 'center', fontSize: 'var(--workspace-font-meta)', fontWeight: 600,
                      color: '#59616b', backgroundColor: '#f9fafb',
                      borderBottom: "2px solid var(--workspace-border)", borderRight: "1px solid var(--workspace-border)",
                      position: 'sticky', top: 0, zIndex: 2, width: 44,
                    }}>
                      #
                    </th>
                    {headers.map((h, i) => {
                      const matchIdx = matchIndexByKey.get(`-1:${i}`) ?? -1
                      const isMatch = matchIdx >= 0
                      const isCurrent = matchIdx === currentMatchIdx
                      return (
                        <th key={i} scope="col"
                          data-cell-r={-1}
                          data-cell-c={i}
                          style={{
                            padding: "var(--workspace-space-8) var(--workspace-space-12)", textAlign: 'left', fontWeight: 600,
                            color: '#374151',
                            backgroundColor: isCurrent ? '#fbbf24' : isMatch ? '#fde68a' : '#f9fafb',
                            outline: isCurrent ? '2px solid #f59e0b' : 'none',
                            outlineOffset: '-2px',
                            borderBottom: "2px solid var(--workspace-border)", borderRight: '1px solid #f3f4f6',
                            position: 'sticky', top: 0, zIndex: 2,
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {h}
                        </th>
                      )
                    })}
                  </tr>
                </thead>
              )}
              <tbody>
                {rows.map((row, ri) => (
                  <tr key={ri} style={{ backgroundColor: ri % 2 === 0 ? '#fff' : '#fafafa' }}>
                    <td style={{
                      padding: "var(--workspace-space-6) var(--workspace-space-12)", textAlign: 'center', fontSize: 'var(--workspace-font-meta)',
                      color: '#59616b', borderBottom: '1px solid #f3f4f6',
                      borderRight: "1px solid var(--workspace-border)", backgroundColor: '#f9fafb',
                    }}>
                      {ri + 1}
                    </td>
                    {headers.map((_, ci) => {
                      const matchIdx = matchIndexByKey.get(`${ri}:${ci}`) ?? -1
                      const isMatch = matchIdx >= 0
                      const isCurrent = matchIdx === currentMatchIdx
                      const baseBg = ri % 2 === 0 ? '#fff' : '#fafafa'
                      return (
                        <td key={ci}
                          data-cell-r={ri}
                          data-cell-c={ci}
                          style={{
                            padding: "var(--workspace-space-6) var(--workspace-space-12)", color: '#374151',
                            backgroundColor: isCurrent ? '#fbbf24' : isMatch ? '#fde68a' : baseBg,
                            outline: isCurrent ? '2px solid #f59e0b' : 'none',
                            outlineOffset: '-2px',
                            borderBottom: '1px solid #f3f4f6',
                            borderRight: '1px solid #f3f4f6',
                            whiteSpace: 'nowrap', maxWidth: 300, overflow: 'hidden', textOverflow: 'ellipsis',
                          }}
                        >
                          {row[ci] ?? ''}
                        </td>
                      )
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  )
}
