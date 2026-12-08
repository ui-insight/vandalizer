import { render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { ToolStatusLine } from './ToolCallDisplay'

vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => ({}) }))
vi.mock('../../contexts/CertificationPanelContext', () => ({ useCertificationPanelOptional: () => null }))

function card(provenance: unknown, tool = 'run_workflow') {
  return render(<ToolStatusLine
    call={{ tool_name: tool, tool_call_id: 'c1', args: { workflow_id: 'w1' } }}
    result={{ tool_name: tool, tool_call_id: 'c1', quality: null, content: {
      needs_confirmation: true, approval_label: 'Run workflow', preview: 'Run workflow "Award setup" on 1 document(s)', provenance,
    } }}
    onConfirm={vi.fn()}
  />)
}

it('shows what is known about a workflow on the card that asks to run it', () => {
  card({
    status: 'evaluated', headline: 'Formally evaluated', test_cases: 12, tried_by: 3, credit: 'Jane Doe, University of Idaho',
    lines: ['Tested on 12 examples, last on Dec 2, 2026.', '3 people tried it and reported back: 2 useful as it is, 1 useful once fixed.'],
  })
  const approval = screen.getByLabelText('Review proposed action')
  expect(within(approval).getByText('Formally evaluated')).toBeInTheDocument()
  expect(within(approval).getByText('12 examples · tried by 3')).toBeInTheDocument()
  expect(within(approval).getByText('Tested on 12 examples, last on Dec 2, 2026.')).toBeInTheDocument()
  expect(within(approval).getByText(/2 useful as it is, 1 useful once fixed/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Run workflow' })).toBeInTheDocument()
})

it('says so when nothing is known, and names the author when that is all there is', () => {
  const { unmount } = card({ status: 'unreviewed', headline: 'Not yet evaluated', lines: ['This workflow has not been tested on examples or tried by other offices.'] })
  expect(screen.getByText('Not yet evaluated')).toBeInTheDocument()
  expect(screen.getByText(/has not been tested on examples/)).toBeInTheDocument()
  unmount()
  card({ status: 'sample', headline: 'Sample · not yet evaluated', credit: 'Jane Doe', lines: [] })
  expect(screen.getByText('by Jane Doe')).toBeInTheDocument()
})

it('shows the card without a pill when the server sent none or sent something else', () => {
  const { unmount } = card(undefined)
  expect(screen.getByRole('button', { name: 'Run workflow' })).toBeInTheDocument()
  expect(document.querySelector('.provenance-pill')).toBeNull()
  unmount()
  card({ status: 'made-up', headline: 'Trust me', lines: [] })
  expect(document.querySelector('.provenance-pill')).toBeNull()
})
