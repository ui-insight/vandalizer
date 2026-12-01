import { render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { ToolStatusLine } from './ToolCallDisplay'

vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => ({}) }))
vi.mock('../../contexts/CertificationPanelContext', () => ({ useCertificationPanelOptional: () => null }))

it('shows the whole evaluation report on the Submit feedback card, not a one-line count', () => {
  render(<ToolStatusLine
    call={{ tool_name: 'submit_catalog_evaluation', tool_call_id: 'submit', args: {} }}
    result={{ tool_name: 'submit_catalog_evaluation', tool_call_id: 'submit', quality: null, content: {
      needs_confirmation: true, approval_label: 'Submit feedback',
      preview: 'Useful once fixed: NIHAwardExtract. 1 suggested change(s).',
      evaluation_report: {
        verdict: 'needs_fixes', task_frequency: 'about 15 a month',
        current_practice: { text: 'Excel setup sheet, then Banner. About 25 minutes.', source: 'evaluator' },
        what_was_wrong: { text: 'Never reported on export control terms.', source: 'drafted' },
        corrections: [], suggested_changes: [{ tag: 'add', text: 'F&A rate and base as fields' }], open_questions: [],
      },
    } }}
    onConfirm={vi.fn()}
  />)
  const report = screen.getByLabelText('Report to submit')
  expect(within(report).getByText('This is exactly what the catalog team will receive.')).toBeInTheDocument()
  expect(within(report).getByText('Useful once fixed')).toBeInTheDocument()
  expect(within(report).getByText('How you do this today')).toBeInTheDocument()
  expect(within(report).getByText('Excel setup sheet, then Banner. About 25 minutes.')).toBeInTheDocument()
  expect(within(report).getByText('Never reported on export control terms.')).toBeInTheDocument()
  expect(within(report).getByText('(written by the assistant, not confirmed by you)')).toBeInTheDocument()
  expect(within(report).getByText('F&A rate and base as fields')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Submit feedback' })).toBeInTheDocument()
})
