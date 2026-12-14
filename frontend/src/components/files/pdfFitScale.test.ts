import { describe, expect, it } from 'vitest'
import { fitPdfScale, initialPdfScale } from './DocumentViewer'


describe('fitPdfScale', () => {
  it('fits a letter-width PDF inside a narrow phone viewer with its margins', () => {
    const scale = fitPdfScale(612, 334)
    expect(scale).toBeCloseTo(314 / 612)
    expect(612 * scale + 20).toBeCloseTo(334)
  })

  it('does not shrink a PDF when the viewport already fits at 100%', () => {
    expect(fitPdfScale(612, 900)).toBe(1)
  })

  it('keeps manual zoom semantics for fractional fit scales', () => {
    const scale = fitPdfScale(612, 390)
    expect(scale).toBeGreaterThan(0.5)
    expect(scale).toBeLessThan(0.75)
  })

  it('falls back safely when dimensions are unavailable', () => {
    expect(fitPdfScale(0, 390)).toBe(1)
    expect(fitPdfScale(612, 0)).toBe(1)
  })

  it('uses readable citation zoom on a phone but keeps ordinary browsing fitted', () => {
    expect(initialPdfScale(612, 334, false)).toBeCloseTo(314 / 612)
    expect(initialPdfScale(612, 334, true)).toBe(1)
  })

  it('does not increase desktop citation zoom beyond its fitted scale', () => {
    expect(initialPdfScale(612, 900, true)).toBe(1)
  })
})
