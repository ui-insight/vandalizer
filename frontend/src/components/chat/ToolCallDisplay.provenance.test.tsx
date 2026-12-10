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

it("shows an office's own mark on its copy as its word, not the examiner's tick", () => {
  card({
    status: 'works', headline: 'Works for our office', kept_by: 0,
    lines: ['A copy of the sample "Award setup".', 'Rae RA marked this copy as working for your office on Dec 8, 2026.'],
  })
  const pill = document.querySelector('.provenance-pill')
  expect(pill).toHaveAttribute('data-status', 'works')
  expect(screen.getByText('Works for our office')).toBeInTheDocument()
  expect(screen.getByText(/Rae RA marked this copy as working/)).toBeInTheDocument()
})

it('says a copy is still being worked on, and how many kept a sample', () => {
  const { unmount } = card({ status: 'working_copy', headline: 'Working copy', lines: ['A copy of the sample "Award setup".'] })
  expect(screen.getByText('Working copy')).toBeInTheDocument()
  unmount()
  card({ status: 'tried', headline: 'Tried by others', kept_by: 2, lines: ['2 people or teams saved their own copy and said it works for them.'] })
  expect(screen.getByText('kept by 2')).toBeInTheDocument()
})

it('shows the whole new text on the card that asks to change a Skill', () => {
  render(<ToolStatusLine
    call={{ tool_name: 'update_skill', tool_call_id: 'c2', args: { skill_uuid: 's1' } }}
    result={{ tool_name: 'update_skill', tool_call_id: 'c2', quality: null, content: {
      needs_confirmation: true, approval_label: 'Update Skill', title: 'Budget review',
      preview: 'Change the instructions of your Skill "Budget review".',
      skill_instructions: 'Check every cost line against the sponsor cap.', when_to_use: 'Reviewing a budget',
    } }}
    onConfirm={vi.fn()}
  />)
  const approval = screen.getByLabelText('Review proposed action')
  expect(within(approval).getByLabelText('New Skill instructions')).toHaveTextContent('Check every cost line against the sponsor cap.')
  expect(within(approval).getByText('Reviewing a budget')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Update Skill' })).toBeInTheDocument()
})

it('shows an evaluation made elsewhere under what is known here, with its cautions and links', () => {
  card({
    status: 'evaluated_elsewhere', headline: 'Evaluated elsewhere', evaluated_by: 'AI4RA', lines: ['It is in the sample library.'],
    evaluations: [{
      uuid: 'e1', issuer: 'AI4RA', current: true, confirmed: true,
      lines: ['AI4RA evaluated outside this site on Dec 4, 2026: 15 documents × 5 runs, with moonshotai/kimi-k3.', 'They caution: The answer keys have not had RA review.'],
      links: [{ label: 'Results', url: 'https://evidence.ai4ra.uidaho.edu/prior-approval' }],
    }],
  })
  expect(screen.getByText('by AI4RA')).toBeInTheDocument()
  const outside = screen.getByRole('region', { name: 'Evaluation made elsewhere by AI4RA' })
  expect(within(outside).getByText(/They caution: The answer keys have not had RA review/)).toBeInTheDocument()
  const link = within(outside).getByRole('link', { name: /Results/ })
  expect(link).toHaveAttribute('href', 'https://evidence.ai4ra.uidaho.edu/prior-approval')
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  // What was known here stays in its own list.
  expect(within(outside).queryByText('It is in the sample library.')).toBeNull()
})

it('never links anywhere but an https address, and marks an evaluation of an earlier version', () => {
  card({
    status: 'unreviewed', headline: 'Not yet evaluated', lines: [],
    evaluations: [
      { issuer: 'Someone', current: false, confirmed: true, lines: ['Someone evaluated outside this site.'], links: [
        { label: 'Script', url: 'javascript:alert(1)' }, { label: 'Plain', url: 'http://example.edu/x' }, { label: 'Sly', url: 'https://evil.example\\.example.edu/x' }, { label: 'Fine', url: 'https://example.edu/x' },
      ] },
      { issuer: 'Tuned', current: false, overridden: true, confirmed: true, lines: ['An optimizer result is applied to this workflow here.'], links: [] },
      { issuer: 'No lines', lines: [], links: [] },
      'not an evaluation',
    ],
  })
  expect(screen.getByText('Evaluated elsewhere · earlier version')).toBeInTheDocument()
  expect(screen.getAllByRole('link').map(a => a.getAttribute('href'))).toEqual(['https://example.edu/x'])
  expect(screen.getAllByRole('region', { name: /^Evaluation made elsewhere/ })).toHaveLength(2)
  // Not edited: an optimizer result is applied here. Not headed "earlier version".
  expect(screen.getByText('Evaluated elsewhere · without the optimizer result applied here')).toBeInTheDocument()
  // Not the headline: only a current, confirmed evaluation is named on the pill itself.
  expect(screen.getByText('Not yet evaluated')).toBeInTheDocument()
})

const KNOWN = { status: 'evaluated', headline: 'Formally evaluated', test_cases: 12, lines: ['Tested on 12 examples, last on Dec 2, 2026.'] }

it('shows what is known about an extraction template with the result of running it', () => {
  render(<ToolStatusLine
    call={{ tool_name: 'run_extraction', tool_call_id: 'e1', args: { extraction_set_uuid: 's1' } }}
    result={{ tool_name: 'run_extraction', tool_call_id: 'e1', quality: null, content: {
      extraction_set: 'Award fields', entities: [{ 'Award number': 'R01-123' }], documents_processed: 1, provenance: KNOWN,
    } }}
  />)
  expect(screen.getByText('Formally evaluated')).toBeInTheDocument()
  expect(screen.getByText('Tested on 12 examples, last on Dec 2, 2026.')).toBeInTheDocument()
})

it('shows what is known about a knowledge base with its search results, without counting it as a passage', () => {
  render(<ToolStatusLine
    call={{ tool_name: 'search_knowledge_base', tool_call_id: 'k1', args: { query: 'cost share' } }}
    result={{ tool_name: 'search_knowledge_base', tool_call_id: 'k1', quality: null, content: [
      { content: 'Cost share is required.', source_name: 'PAPPG.pdf', knowledge_base_provenance: KNOWN },
      { content: 'It must be documented.', source_name: 'PAPPG.pdf' },
    ] }}
  />)
  expect(screen.getByText('Formally evaluated')).toBeInTheDocument()
  expect(document.querySelectorAll('.provenance-pill')).toHaveLength(1)
})

it('shows no pill with a failed extraction or a search that sent none', () => {
  const { unmount } = render(<ToolStatusLine
    call={{ tool_name: 'run_extraction', tool_call_id: 'e2', args: {} }}
    result={{ tool_name: 'run_extraction', tool_call_id: 'e2', quality: null, content: { error: 'Extraction timed out.', provenance: KNOWN } }}
  />)
  expect(document.querySelector('.provenance-pill')).toBeNull()
  unmount()
  render(<ToolStatusLine
    call={{ tool_name: 'search_knowledge_base', tool_call_id: 'k2', args: { query: 'x' } }}
    result={{ tool_name: 'search_knowledge_base', tool_call_id: 'k2', quality: null, content: [{ content: 'A passage.', source_name: 'S' }] }}
  />)
  expect(document.querySelector('.provenance-pill')).toBeNull()
})
