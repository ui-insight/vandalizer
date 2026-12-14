import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { InputReadinessNotice } from './InputReadinessNotice'
import type { DocumentReadiness } from '../../utils/documentReadiness'

const viewDocument = vi.fn()
let readiness: Record<string, DocumentReadiness> = {}

vi.mock('../../contexts/WorkspaceContext', () => ({
  useWorkspace: () => ({
    selectedDocUuids: ['failed', 'warning'],
    documentReadiness: readiness,
    viewDocument,
  }),
}))

describe('InputReadinessNotice', () => {
  beforeEach(() => {
    viewDocument.mockReset()
    readiness = {
      failed: {
        uuid: 'failed', title: 'image-only.pdf', state: 'failed',
        message: 'Text extraction failed. Open the file to retry extraction.',
      },
      warning: {
        uuid: 'warning', title: 'partial.pdf',
        message: 'Text may be incomplete. Inspect the original.',
      },
    }
  })

  it('does not repeat failed input state in a third top-level warning', () => {
    render(<InputReadinessNotice />)
    expect(screen.queryByText(/2 selected inputs need attention/)).not.toBeInTheDocument()
    expect(screen.getByText(/1 selected input needs attention/)).toBeInTheDocument()
    expect(screen.queryByText(/image-only.pdf:/)).not.toBeInTheDocument()
    expect(screen.getByText(/partial.pdf:/)).toBeInTheDocument()
  })

  it('retains inspection for remaining readiness caveats', () => {
    readiness = { failed: readiness.failed }
    const { rerender } = render(<InputReadinessNotice />)
    expect(screen.queryByRole('region', { name: 'Selected document readiness' })).not.toBeInTheDocument()
    rerender(<InputReadinessNotice />)
    expect(viewDocument).not.toHaveBeenCalled()

    readiness = {
      warning: {
        uuid: 'warning', title: 'partial.pdf',
        message: 'Text may be incomplete. Inspect the original.',
      },
    }
    rerender(<InputReadinessNotice />)
    fireEvent.click(screen.getByRole('button', { name: 'Inspect input: partial.pdf' }))
    expect(viewDocument).toHaveBeenCalledWith('warning', 'partial.pdf', undefined, { preserveChatScope: true })
  })
})
