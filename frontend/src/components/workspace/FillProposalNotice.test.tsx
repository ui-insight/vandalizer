import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { FillProposalNotice } from './ExtractionEditorPanel'

describe('FillProposalNotice (#1280)', () => {
  it('shows the caveats and the proposed values, and saves only when kept', () => {
    const onKeep = vi.fn()
    const onDiscard = vi.fn()
    render(
      <FillProposalNotice
        text="Check these values before relying on them: read in 4 parts. Not filled in, because the parts gave different values: Largest Vendor."
        values={{ Sponsor: 'NSF' }}
        onKeep={onKeep}
        onDiscard={onDiscard}
      />,
    )
    const status = screen.getByRole('status')
    expect(status.textContent).toMatch(/read in 4 parts/)
    expect(status.textContent).toMatch(/Largest Vendor/)
    expect(status.textContent).toMatch(/Nothing has been saved yet\. Proposed: Sponsor: NSF\./)
    expect(onKeep).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Keep these values' }))
    expect(onKeep).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }))
    expect(onDiscard).toHaveBeenCalledTimes(1)
  }, 60000)
})
