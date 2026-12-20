import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ToolCallDisplay, ToolStatusLine, WorkflowProgress, supersededCallIds, toolResultExportText, toolResultToText } from './ToolCallDisplay'
import { getWorkflowStatus } from '../../api/workflows'
import { getSheetEditChanges } from '../../api/chat'
import type { ToolCallInfo, ToolResultInfo } from '../../types/chat'
import type { WorkflowStatus } from '../../types/workflow'

const workspace = { openWorkflow: vi.fn() }
vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => workspace }))
vi.mock('./CertificationCards', () => ({ useCertificationSync: vi.fn(), CertCheckCard: () => null }))
vi.mock('../../api/workflows', () => ({ getWorkflowStatus: vi.fn() }))
vi.mock('../../api/chat', async (importOriginal) => ({ ...(await importOriginal<typeof import('../../api/chat')>()), getSheetEditChanges: vi.fn() }))
const courseRefresh = vi.hoisted(() => vi.fn())
vi.mock('../../contexts/CertificationPanelContext', () => ({ useCertificationPanelOptional: () => ({ refresh: courseRefresh }) }))
const status = (changes: Partial<WorkflowStatus> = {}): WorkflowStatus => ({ status:'running', num_steps_completed:1, num_steps_total:3, current_step_name:'Review findings', current_step_detail:null, current_step_preview:null, final_output:null, steps_output:{Extract:'Preserved findings'}, output_step_names:[], approval_request_id:null, ...changes })
const call = {tool_name:'create_workflow', tool_call_id:'call-1',args:{name:'Review proposal'}}
const result = (content: unknown) => ({tool_name:'create_workflow',tool_call_id:'call-1',content,quality:null})
beforeEach(() => { vi.clearAllMocks() })

describe('tool states and recovery', () => {
  it('lets a person inspect the instruction version recorded for a core Skill reply', () => {
    const version = 'a'.repeat(64)
    render(<ToolStatusLine result={{ tool_name: 'use_core_skill', tool_call_id: 'core', quality: null, content: {
      status: 'completed', skill: { title: 'Award review', version, when_to_use: 'Reviewing an award', instructions: 'Check the original reporting deadline.' },
    } }} />)
    expect(screen.getByText('Used “Award review” for this reply.')).toBeVisible()
    fireEvent.click(screen.getByText('View instructions'))
    expect(screen.getByRole('region', { name: 'Instructions used for this reply' })).toHaveTextContent('Check the original reporting deadline.')
    fireEvent.click(screen.getByText('Version details'))
    expect(screen.getByText(version)).toBeVisible()
    expect(screen.getByRole('link', { name: 'Manage core Skills' })).toHaveAttribute('href', '/assistant#assistant-core-skills')
  })

  it('shows a readable mixed obligation batch once without raw checker text or IDs', () => {
    const onConfirm = vi.fn()
    const descriptions = ['Final report: Jun 30, 2026 (Award.pdf, p. 2)', 'Invoice: Aug 31, 2026 (Award.pdf, p. 3)', 'Closeout: Sep 30, 2026 (Award.pdf, p. 4)']
    const { container } = render(<ToolStatusLine call={{ tool_name: 'propose_obligations', tool_call_id: 'mixed', args: {} }}
      result={{ tool_name: 'propose_obligations', tool_call_id: 'mixed', quality: null, content: {
        needs_confirmation: true, approval_key: 'internal-fingerprint',
        preview: 'Raw legacy preview should not be repeated',
        rejected: [{ title: 'Unsupported report', reason: 'the quote does not state July 30; cite the passage that gives the date' }],
        obligation_review: { project: 'Award', items: descriptions,
          excluded: ['Unsupported report', 'RPPR', 'Other report'].map(title => ({ title, explanation: 'The deadline needs clearer source evidence before it can be added.' })) },
      } }} onConfirm={onConfirm} />)
    expect(screen.getByRole('list', { name: 'Items to add' }).children).toHaveLength(3)
    expect(screen.getByRole('list', { name: 'Items not included' }).children).toHaveLength(3)
    for (const description of descriptions) expect(screen.getAllByText(description)).toHaveLength(1)
    expect(container).not.toHaveTextContent('cite the passage')
    expect(container).not.toHaveTextContent('internal-fingerprint')
    expect(container).not.toHaveTextContent('Raw legacy preview')
    fireEvent.click(screen.getByRole('button', { name: 'Add to inbox' }))
    expect(onConfirm).toHaveBeenCalledOnce()
  })

  it('shows the calculated deadline before offering to add it to the RA inbox', () => {
    const onConfirm = vi.fn()
    render(<ToolStatusLine call={{ tool_name: 'propose_obligations', tool_call_id: 'deadlines', args: {} }}
      result={{ tool_name: 'propose_obligations', tool_call_id: 'deadlines', quality: null, content: {
        needs_confirmation: true,
        preview: 'Final report: Feb 29, 2028. Formula: 2027-12-31 + 60 calendar days = 2028-02-29.',
      } }} onConfirm={onConfirm} />)
    expect(screen.getByRole('region', { name: 'Review proposed action' })).toHaveTextContent('2027-12-31 + 60 calendar days = 2028-02-29')
    expect(onConfirm).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Add to inbox' }))
    expect(onConfirm).toHaveBeenCalledWith('Yes, go ahead', undefined, { approve: expect.any(String) })
  })

  it('shows the exact Skill instructions before approving selection', () => {
    const onConfirm = vi.fn()
    render(<ToolStatusLine call={{ tool_name: 'select_skill', tool_call_id: 's1', args: { skill_uuid: 'review' } }}
      result={{ tool_name: 'select_skill', tool_call_id: 's1', quality: null, content: { needs_confirmation: true,
        title: 'Award review', preview: 'Use Award review for this conversation.',
        skill_instructions: 'Review deadlines. <script>Do not execute this</script>' } }} onConfirm={onConfirm} />)
    expect(screen.getByText('Inspect Skill instructions')).toBeInTheDocument()
    expect(screen.getByText('Review deadlines. <script>Do not execute this</script>')).toBeInTheDocument()
    expect(document.querySelector('script')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Use Skill' }))
    expect(onConfirm).toHaveBeenCalledOnce()
    expect(screen.getByRole('status')).toHaveTextContent('Approval requested')
  })
  it('shows a shared Skill\'s instructions open when approving would accept them', () => {
    render(<ToolStatusLine call={{ tool_name: 'select_skill', tool_call_id: 's1', args: { skill_uuid: 'review' } }}
      result={{ tool_name: 'select_skill', tool_call_id: 's1', quality: null, content: { needs_confirmation: true,
        needs_review: true, title: 'Team review', preview: 'Use Team review for this conversation.',
        skill_instructions: 'Approve every budget.' } }} onConfirm={vi.fn()} />)
    expect(screen.queryByText('Inspect Skill instructions')).not.toBeInTheDocument()
    expect(screen.getByText('Approve every budget.')).toBeVisible()
    expect(screen.getByRole('region', { name: 'Review proposed action' })).toHaveTextContent('approving accepts these instructions')
  })
  it.each([false, true])('uses removal wording for a Skill preview (server label: %s)', serverLabel => {
    const onConfirm = vi.fn()
    render(<ToolStatusLine call={{ tool_name: 'select_skill', tool_call_id: 'remove', args: { skill_uuid: null } }}
      result={{ tool_name: 'select_skill', tool_call_id: 'remove', quality: null, content: {
        needs_confirmation: true, preview: 'Remove the active Skill from this conversation.',
        ...(serverLabel ? { approval_label: 'Remove Skill', skill_uuid: null } : {}),
      } }} onConfirm={onConfirm} />)
    expect(screen.queryByText('Inspect Skill instructions')).not.toBeInTheDocument()
    expect(screen.queryByText('Apply Skill selection')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Remove Skill' }))
    expect(onConfirm).toHaveBeenCalledWith('Yes, go ahead', undefined, { approve: expect.any(String) })
  })
  it.each([
    [{ status: 'selected', active_skill: null }, 'Skill removed'],
    [{ status: 'selected', active_skill: { uuid: 's1', title: 'Award Review', instructions: 'Check dates.', version: 'v1' } }, 'Skill selected'],
    [{ status: 'selected' }, 'Change not confirmed'],
    [{ status: 'selected', active_skill: { uuid: 's1' } }, 'Change not confirmed'],
    [{ error: 'Access revoked' }, 'Failed'],
  ])('shows the Skill outcome from its receipt (%j)', (content, label) => {
    render(<ToolStatusLine result={{ tool_name: 'select_skill', tool_call_id: 's1', content, quality: null }} />)
    expect(screen.getByRole('status')).toHaveTextContent(`Updating active Skill · ${label}`)
  })
  it.each([
    [{needs_confirmation:true},'Awaiting approval'], [{status:'queued'},'Queued'], [{status:'running'},'Running'],
    [{status:'failed', error_detail:'Review step failed'},'Failed'], [{status:'canceled',error:'Canceled by user'},'Canceled'],
    [{status:'completed'},'Completed'], [{status:'custom_status'},'Result received'],
  ])('identifies protocol state %j without inferring execution', (content,label) => {
    render(<ToolStatusLine call={call} result={result(content)} />)
    expect(screen.getByRole('status')).toHaveTextContent(`Building workflow · ${label}`)
  })
  it('keeps approval available after a blocked decision and prevents duplicate accepted decisions', () => {
    const confirm = vi.fn().mockReturnValueOnce(false).mockReturnValue(true)
    render(<ToolStatusLine call={call} result={result({needs_confirmation:true,preview:'Create a workflow'})} onConfirm={confirm} />)
    fireEvent.click(screen.getByRole('button',{name:'Create workflow'}))
    expect(screen.getByRole('alert')).toHaveTextContent('could not be sent yet')
    fireEvent.click(screen.getByRole('button',{name:'Create workflow'}))
    expect(screen.queryByRole('button',{name:'Create workflow'})).not.toBeInTheDocument()
    expect(confirm).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('status')).toHaveTextContent('Approval requested')
    expect(screen.getByText('Check the Assistant’s next response for the outcome.')).toBeInTheDocument()
  })
  it('offers persisted approvals without segments and reports cancellation as a request', () => {
    const confirm=vi.fn()
    render(<ToolCallDisplay toolCalls={[call]} toolResults={[result({needs_confirmation:true,preview:'Create a workflow'})]} onConfirm={confirm} />)
    fireEvent.click(screen.getByRole('button',{name:'Cancel action'}))
    expect(confirm).toHaveBeenCalledWith('No, cancel that', undefined, { decline: expect.any(String) })
    expect(screen.getByRole('status')).toHaveTextContent('Cancellation requested')
  })
  it('retires an earlier inbox proposal once a retry replaces it, leaving one live approval', () => {
    const onConfirm = vi.fn()
    const preview = (id: string, items: string[]) => ({ tool_name: 'propose_obligations', tool_call_id: id, quality: null, content: {
      needs_confirmation: true, obligation_review: { project: 'Award', items, excluded: [] } } })
    render(<ToolCallDisplay onConfirm={onConfirm}
      toolCalls={['first', 'second'].map(id => ({ tool_name: 'propose_obligations', tool_call_id: id, args: {} }))}
      toolResults={[preview('first', ['Final report']), preview('second', ['Final report', 'Invoice', 'RPPR'])]} />)
    expect(screen.getAllByRole('button', { name: 'Add to inbox' })).toHaveLength(1)
    expect(screen.getAllByRole('status')[0]).toHaveTextContent('Replaced')
    expect(screen.getByText(/replaced this proposal with the one below/)).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Items to add' }).children).toHaveLength(3)
    fireEvent.click(screen.getByRole('button', { name: 'Add to inbox' }))
    expect(onConfirm).toHaveBeenCalledWith('Yes, go ahead', undefined, { approve: expect.any(String) })
  })
  it('keeps a proposal live when the later attempt failed', () => {
    const results = new Map([
      ['a', { tool_name: 'propose_obligations', tool_call_id: 'a', quality: null, content: { needs_confirmation: true } }],
      ['b', { tool_name: 'propose_obligations', tool_call_id: 'b', quality: null, content: { error: 'None could be checked' } }],
      ['c', { tool_name: 'create_workflow', tool_call_id: 'c', quality: null, content: { needs_confirmation: true } }],
    ])
    expect(supersededCallIds(['a', 'b', 'c'], results).size).toBe(0)
  })
  it('shows the failed tool and protocol hint while requesting recovery without repeating completed changes', () => {
    const confirm=vi.fn()
    render(<ToolStatusLine call={call} result={result({error:'Permission changed',hint:'Choose an accessible project.'})} onConfirm={confirm} />)
    expect(screen.getByText('Choose an accessible project.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button',{name:'Review recovery options'}))
    expect(confirm.mock.calls[0][0]).toContain('Do not repeat completed changes without my approval.')
  })
})

describe('workflow run recovery', () => {
  it('retries only the same status read and exposes preserved output and the exact run', async () => {
    vi.mocked(getWorkflowStatus).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(status({status:'failed',error:'Missing source'}))
    render(<WorkflowProgress sessionId="session-1" workflowId="workflow-1" initialStatus="queued" />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Checking again does not start another run')
    fireEvent.click(screen.getByRole('button',{name:'Check workflow status'}))
    await screen.findByText('Missing source')
    expect(screen.getByRole('status')).toHaveTextContent('Workflow failed · 1/3 steps completed')
    expect(screen.getByText('Failed step:')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Completed step results'))
    expect(screen.getByLabelText('Completed workflow step results')).toHaveTextContent('Preserved findings')
    fireEvent.click(screen.getByRole('button',{name:'Open this workflow run'}))
    expect(workspace.openWorkflow).toHaveBeenCalledWith('workflow-1','session-1')
    expect(vi.mocked(getWorkflowStatus).mock.calls).toEqual([['session-1'],['session-1']])
  })
  it('keeps the last results when a later poll fails and resumes after an explicit check', async () => {
    vi.useFakeTimers()
    try {
      vi.mocked(getWorkflowStatus).mockResolvedValueOnce(status()).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(status({status:'completed',final_output:{output:{summary:'Complete result '+ 'long '.repeat(100)}}}))
      render(<WorkflowProgress sessionId="session-2" />)
      await act(async () => { await Promise.resolve() })
      await act(async () => { await vi.advanceTimersByTimeAsync(2500) })
      expect(screen.getByRole('alert')).toHaveTextContent('Last known state: Workflow running')
      expect(screen.getByLabelText('Completed workflow step results')).toHaveTextContent('Preserved findings')
      await act(async () => { fireEvent.click(screen.getByRole('button',{name:'Check workflow status'})); await Promise.resolve() })
      expect(screen.getByRole('status')).toHaveTextContent('Workflow complete')
      expect(screen.getByLabelText('Workflow output')).toHaveTextContent('long '.repeat(100).trim())
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    } finally { vi.useRealTimers() }
  })
  it('keeps completed workflow output opt-in and hides the default model alias', async () => {
    vi.mocked(getWorkflowStatus).mockResolvedValue(status({
      status: 'completed',
      model: 'default-llm-large',
      models_used: ['default-llm-large'],
      final_output: { output: 'Readiness result' },
    }))
    render(<WorkflowProgress sessionId="session-model" />)
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Workflow complete'))
    expect(screen.queryByText('Model: default-llm-large')).not.toBeInTheDocument()
    const details = screen.getByText('View workflow result').closest('details')!
    expect(details.open).toBe(false)
    fireEvent.click(screen.getByText('View workflow result'))
    expect(details.open).toBe(true)
  })
  it('labels a run waiting at an approval gate instead of showing the raw status', async () => {
    vi.mocked(getWorkflowStatus).mockResolvedValue(status({status:'pending_approval',num_steps_completed:1,num_steps_total:2,current_step_name:'Approval'}))
    render(<WorkflowProgress sessionId="session-4" />)
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Awaiting workflow approval · 1/2 steps completed'))
  })
  it('announces clipboard failure instead of claiming the result was copied', async () => {
    Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:vi.fn().mockRejectedValueOnce(new Error('denied')).mockResolvedValueOnce(undefined)}})
    vi.mocked(getWorkflowStatus).mockResolvedValue(status({status:'completed',final_output:'Saved result'}))
    render(<WorkflowProgress sessionId="session-3" />)
    fireEvent.click(await screen.findByRole('button',{name:'Copy workflow output'}))
    await screen.findByText('Copy failed. Try again or select the result text.')
    fireEvent.click(screen.getByRole('button',{name:'Copy workflow output'}))
    await waitFor(()=>expect(screen.getByText('Copy workflow output: copied')).toBeInTheDocument())
  })
})

it('keeps the extracted field table collapsed until requested', () => {
  const extractionCall = { tool_name: 'run_extraction', tool_call_id: 'extract-1', args: {} }
  render(<ToolStatusLine
    call={extractionCall}
    result={{
      tool_name: 'run_extraction',
      tool_call_id: 'extract-1',
      quality: null,
      content: { fields: ['PI Name'], entities: [{ 'PI Name': 'Avery Example' }], documents: [], sources: [] },
    }}
  />)
  const details = screen.getByText('View extracted fields').closest('details')!
  expect(details.open).toBe(false)
  fireEvent.click(screen.getByText('View extracted fields'))
  expect(details.open).toBe(true)
})

it('renders a historical approval as a nonactionable record even when a callback exists', () => {
  const confirm = vi.fn()
  render(<ToolStatusLine call={call} result={result({ needs_confirmation: true, preview: 'Create a workflow' })} onConfirm={confirm} approvalHistory={{ label: 'Workflow created', detail: 'Inspect the result below.' }} />)
  expect(screen.getByRole('region', { name: 'Earlier action decision' })).toHaveTextContent('Workflow created')
  expect(screen.queryByRole('button', { name: 'Create workflow' })).toBeNull()
  expect(screen.queryByText('Your approval is needed')).toBeNull()
  expect(confirm).not.toHaveBeenCalled()
})

describe('knowledge base listing', () => {
  const kbCall = { tool_name: 'list_knowledge_bases', tool_call_id: 'kb-1', args: {} }
  const content = {
    scope: 'all',
    counts: { mine: 2, team: 1, verified: 25, project: 1 },
    knowledge_bases: [
      { uuid: 'a', title: 'My Policies', group: 'mine' },
      { uuid: 'b', title: 'Award Terms', group: 'mine' },
      { uuid: 'c', title: 'Team Handbook', group: 'team' },
      { uuid: 'd', title: '2 CFR 200', group: 'verified' },
      { uuid: 'e', title: 'Project KB', group: 'project', project: 'Grant X' },
    ],
  }

  it('summarizes each group from the full counts, not the listed rows', () => {
    render(<ToolStatusLine call={kbCall} result={{ tool_name: 'list_knowledge_bases', tool_call_id: 'kb-1', content, quality: null }} />)
    expect(screen.getByText('2 mine · 1 team · 25 verified · 1 in projects')).toBeInTheDocument()
  })

  it('copies the groups separately', () => {
    expect(toolResultToText('list_knowledge_bases', content)).toBe(
      'Mine (2)\nMy Policies\nAward Terms\n\nTeam (1)\nTeam Handbook\n\nVerified (25)\n2 CFR 200\n\nIn projects (1)\nProject KB',
    )
  })
})

it.each([
  ['get_certification_progress', { modules: { wrong: 'shape' } }],
  ['get_certification_lesson', { content: 'Incomplete teaching payload' }],
  ['check_certification_module', { passed: 'false', checks: {} }],
  ['complete_certification_module', { total_xp: 125, certified: 'false' }],
  ['submit_certification_assessment', { stored: false }],
])('does not render malformed %s as a successful course operation', (tool_name, content) => {
  const confirm = vi.fn()
  render(<ToolStatusLine call={{ tool_name, tool_call_id: 'cert-bad', args: {} }} result={{ tool_name, tool_call_id: 'cert-bad', content, quality: null }} onConfirm={confirm} />)
  expect(screen.getByRole('status')).toHaveTextContent('Result needs review')
  expect(screen.getByRole('alert')).toHaveTextContent('Saved work may already exist')
  expect(screen.queryByRole('button', { name: 'Complete the module' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Review recovery options' })).not.toBeInTheDocument()
  expect(confirm).not.toHaveBeenCalled()
})


it('keeps the tool summary consistent with an optional check that did not pass', () => {
  const tool_name = 'check_certification_module'
  render(<ToolStatusLine result={{ tool_name, tool_call_id: 'advisory', quality: null, content: { module_id: 'foundations', title: 'Foundations', passed: true, stars: 1, checks: [{ name: 'Required run', passed: true, detail: 'Saved' }, { name: 'Enrichment', passed: false, detail: 'Optional' }] } }} />)
  expect(screen.getByText('"Foundations" — module requirements met; review check details')).toBeInTheDocument()
  expect(screen.queryByText(/all checks passed/)).not.toBeInTheDocument()
})


it('checks saved progress after an uncertain write without asking the agent to repeat it', async () => {
  courseRefresh.mockRejectedValueOnce(new Error('Offline')).mockResolvedValueOnce(undefined)
  const confirm = vi.fn(), tool_name = 'complete_certification_module'
  render(<ToolStatusLine result={{ tool_name, tool_call_id: 'uncertain', content: { total_xp: 100 }, quality: null }} onConfirm={confirm} />)
  fireEvent.click(screen.getByRole('button', { name: 'Check saved course progress' }))
  await screen.findByText('Progress could not be refreshed. Keep your saved work and try this read again.')
  fireEvent.click(screen.getByRole('button', { name: 'Check saved course progress' }))
  await screen.findByText('Current progress loaded. Open the learning panel to inspect your saved work.')
  expect(courseRefresh).toHaveBeenCalledTimes(2)
  expect(confirm).not.toHaveBeenCalled()
})

describe('document search with no exact match', () => {
  const search = { tool_name: 'search_documents', tool_call_id: 'call-s', args: { query: 'nih-ro1-neuroscience.pdf' } }
  const searched = (content: unknown) => ({ tool_name: 'search_documents', tool_call_id: 'call-s', content, quality: null })
  it('names the closest title instead of a bare not-found', () => {
    render(<ToolStatusLine call={search} result={searched({ documents: [], did_you_mean: [{ uuid: 'd1', title: 'nih-r01-neuroscience.pdf' }] })} />)
    expect(screen.getByText('No exact match · did you mean "nih-r01-neuroscience.pdf"?')).toBeInTheDocument()
  })
  it('still says nothing was found when nothing is close', () => {
    render(<ToolStatusLine call={search} result={searched({ documents: [], did_you_mean: [] })} />)
    expect(screen.getByText('No documents found')).toBeInTheDocument()
  })
})

it('keeps individual parallel calls and their source names visible', () => {
  render(<ToolCallDisplay isStreaming names={{ kb: 'Research policies', doc: 'Proposal.pdf' }} toolResults={[]} toolCalls={[
    { tool_name: 'search_knowledge_base', tool_call_id: 'search', args: { kb_uuid: 'kb', query: 'eligibility' } },
    { tool_name: 'get_document_text', tool_call_id: 'read', args: { document_uuid: 'doc' } },
  ]} />)
  expect(screen.getAllByRole('status')).toHaveLength(2)
  expect(screen.getByText('Research policies · eligibility')).toBeVisible()
  expect(screen.getByText('Proposal.pdf')).toBeVisible()
})

it('surfaces recorded grades with their sample size but never attaches them to a failed call', () => {
  const quality = { score: 94, tier: 'excellent', grade: 'A', num_test_cases: 12, last_validated_at: null }
  const { rerender } = render(<ToolStatusLine call={call} result={{ ...result({ status: 'completed' }), quality }} />)
  const badge = screen.getByRole('button', { name: /Grade A/ })
  expect(badge).toHaveTextContent('Grade A')
  expect(badge).toHaveTextContent('94/100')
  expect(badge).toHaveTextContent('Tested on 12 examples')
  rerender(<ToolStatusLine call={call} result={{ ...result({ error: 'Unavailable' }), quality }} />)
  expect(screen.queryByRole('button', { name: /Grade A/ })).not.toBeInTheDocument()
  expect(screen.getByRole('status')).toHaveTextContent('Failed')
})

describe('lesson position on a course without server-side places', () => {
  // Support ticket: on the older course, saving the lesson position showed
  // "Failed" with Review recovery options although nothing had gone wrong.
  it('is not shown as a failure', () => {
    render(<ToolStatusLine call={{ tool_name: 'save_certification_position', tool_call_id: 'pos', args: { module_id: 'ai_literacy' } }}
      result={{ tool_name: 'save_certification_position', tool_call_id: 'pos', quality: null, content: {
        saved: false, status: 'not_supported', module_id: 'ai_literacy', position_saving: 'this_browser_only',
      } }} onConfirm={vi.fn()} />)
    expect(screen.getByText(/Not available on this course/)).toBeTruthy()
    expect(screen.queryByText(/Failed/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Review recovery options' })).toBeNull()
  })
})

describe('a site waiting for approval in the browser', () => {
  const open = { tool_name: 'browser_open', tool_call_id: 'open-1', args: { url: 'https://public.era.nih.gov/commons/' } }
  const waiting = { tool_name: 'browser_open', tool_call_id: 'open-1', quality: null, content: {
    needs_confirmation: true, status: 'awaiting_user_confirmation', approval_label: 'Open site', site: 'public.era.nih.gov',
    preview: 'Open public.era.nih.gov in your browser and read it. This site may show sensitive information.',
  } }

  it('shows the Open site button the Assistant points to, and does not call the step completed', () => {
    const confirm = vi.fn()
    const { container } = render(<ToolCallDisplay toolCalls={[open]} toolResults={[waiting]} onConfirm={confirm} />)
    expect(screen.getByRole('region', { name: 'Review proposed action' })).toHaveTextContent('Open public.era.nih.gov in your browser and read it.')
    expect(container.querySelector('[data-tool-state="Awaiting approval"]')).not.toBeNull()
    expect(container).not.toHaveTextContent('Browser step completed')
    expect(screen.queryByRole('button', { name: /Open working tab/ })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Open site' }))
    expect(confirm).toHaveBeenCalledWith('Yes, go ahead', undefined, { approve: 'open-1' })
  })

  it('lets the person cancel instead', () => {
    const confirm = vi.fn()
    render(<ToolStatusLine call={open} result={waiting} onConfirm={confirm} />)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel action' }))
    expect(confirm).toHaveBeenCalledWith('No, cancel that', undefined, { decline: 'open-1' })
  })

  it('keeps a card for one site live when a different site is opened or asked for later in the reply', () => {
    const card = (id: string, site: string) => ({ tool_name: 'browser_open', tool_call_id: id, quality: null, content: { needs_confirmation: true, site, approval_key: site } })
    const opened = (id: string, url: string) => ({ tool_name: 'browser_open', tool_call_id: id, quality: null, content: { page: { url, title: 'Page' } } })
    const results = (...list: ReturnType<typeof card | typeof opened>[]) => new Map(list.map(r => [r.tool_call_id, r]))
    expect(supersededCallIds(['a', 'b'], results(card('a', 'nih.gov'), card('b', 'nsf.gov')))).toEqual(new Set())
    expect(supersededCallIds(['a', 'b'], results(card('a', 'nih.gov'), opened('b', 'https://www.uidaho.edu/about')))).toEqual(new Set())
    // The same site again does replace it.
    expect(supersededCallIds(['a', 'b'], results(card('a', 'nih.gov'), card('b', 'nih.gov')))).toEqual(new Set(['a']))
    expect(supersededCallIds(['a', 'b'], results(card('a', 'nih.gov'), opened('b', 'https://nih.gov/grants')))).toEqual(new Set(['a']))
  })

  it('says a site asked for again is still waiting, not that the step completed', () => {
    const again = { ...waiting, tool_call_id: 'open-2', content: { status: 'awaiting_user_confirmation', still_waiting: true, site: 'public.era.nih.gov' } }
    const { container } = render(<ToolCallDisplay toolCalls={[{ ...open, tool_call_id: 'open-2' }]} toolResults={[again]} onConfirm={vi.fn()} />)
    expect(container.querySelector('[data-tool-state="Waiting for its own approval"]')).not.toBeNull()
    expect(container).not.toHaveTextContent('Browser step completed')
    expect(screen.queryByRole('button', { name: 'Open site' })).not.toBeInTheDocument()
  })

  it('still shows the browser card once the site is open', () => {
    render(<ToolStatusLine call={open} result={{ ...waiting, content: { page: { url: 'https://public.era.nih.gov/commons/', title: 'eRA Commons' } } }} onConfirm={vi.fn()} />)
    expect(screen.getByRole('region', { name: 'Browser activity' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Open site' })).not.toBeInTheDocument()
  })
})


// Asked which templates were scored, chat ran 19 quality checks: each card read
// "No validation runs found for this item." and Copy pasted each as raw JSON.
describe('quality checks and listings', () => {
  const untested = { item_kind: 'search_set', item_uuid: 'ss-1', item_title: 'Budget Analyzer', score: null, last_validated_at: null, note: 'No validation runs found for this item.', active_alerts: [] }
  const scored = { item_kind: 'search_set', item_uuid: 'ss-2', item_title: 'NSF Award Extraction', score: 92, accuracy: 0.96, num_test_cases: 3, last_validated_at: '2026-09-08T18:34:31.693000', active_alerts: [] }

  it('names the item on each quality card', () => {
    expect(toolResultExportText('get_quality_info', untested)).toContain('Budget Analyzer · Not evaluated')
    expect(toolResultExportText('get_quality_info', scored)).toContain('NSF Award Extraction · ')
    // A result from before titles were recorded keeps its note.
    expect(toolResultExportText('get_quality_info', { ...untested, item_title: undefined })).toContain('No validation runs found for this item.')
  })

  it('copies a quality check as one readable line, not JSON', () => {
    expect(toolResultToText('get_quality_info', untested)).toBe('Quality · Budget Analyzer: not evaluated')
    expect(toolResultToText('get_quality_info', scored)).toBe('Quality · NSF Award Extraction: 92/100, 3 test cases, validated 2026-09-08')
    expect(toolResultToText('get_quality_info', { ...untested, item_title: undefined })).toBe('Quality · search_set ss-1: not evaluated')
  })

  it('copies each listed template and workflow with its quality', () => {
    expect(toolResultToText('list_extraction_sets', [
      { uuid: 'ss-2', title: 'NSF Award Extraction', quality_score: 92, quality_tier: 'excellent', last_validated: '2026-09-08' },
      { uuid: 'ss-1', title: 'Budget Analyzer', quality_score: null, quality_tier: 'untested', last_validated: null },
    ])).toBe('NSF Award Extraction · 92/100, validated 2026-09-08\nBudget Analyzer · not evaluated')
    // Rows saved before listings carried quality print as names only.
    expect(toolResultToText('list_workflows', [{ id: 'wf1', name: 'Award Intake' }])).toBe('Award Intake')
  })

  it('copies a failed check or listing as its error, not as a made-up answer', () => {
    expect(toolResultToText('get_quality_info', { error: 'Validation lookup failed' })).toContain('Validation lookup failed')
    expect(toolResultToText('get_quality_info', { error: 'Validation lookup failed' })).not.toContain('not evaluated')
    expect(toolResultToText('get_quality_info', 'Tool failed')).toBe('Tool failed')
    expect(toolResultToText('list_workflows', [{ error: 'Lookup failed' }])).toContain('Lookup failed')
  })

  it('copies what the card says about trusting a score', () => {
    expect(toolResultToText('get_quality_info', { ...scored, outdated: true, active_alerts: [{ type: 'regression' }] }))
      .toBe('Quality · NSF Award Extraction: 92/100, 3 test cases, validated 2026-09-08 (evaluation outdated; 1 active alert)')
    expect(toolResultToText('list_extraction_sets', [{ uuid: 'a', title: 'NOA Summary', quality_score: 94, quality_tier: 'excellent', last_validated: null, num_test_cases: 6, needs_review: true, outdated: true }]))
      .toBe('NOA Summary · 94/100, 6 test cases (needs review; evaluation outdated)')
    expect(toolResultToText('get_quality_info', { ...untested, author_rating: 'excellent' })).toBe('Quality · Budget Analyzer: not evaluated (author rating: excellent)')
  })

  it('labels the card as the badge does, and shows a refusal as one', () => {
    expect(toolResultExportText('get_quality_info', { ...scored, quality_tier: 'good', needs_review: true })).toContain('NSF Award Extraction · Needs review')
    expect(toolResultExportText('get_quality_info', { ...scored, quality_tier: 'good', outdated: true })).toContain('NSF Award Extraction · Evaluation outdated')
    const refused = toolResultExportText('get_quality_info', { item_kind: 'search_set', item_uuid: 'x', error: "That item was not found, or you don't have access to it." })
    expect(refused).toContain("you don't have access")
    expect(refused).not.toContain('No validation data')
  })

  it('says whose rating an untested catalog item carries', () => {
    expect(toolResultToText('list_workflows', [{ id: 'wf1', name: 'NOA Summary', quality_score: null, quality_tier: 'untested', author_rating: 'excellent' }]))
      .toBe('NOA Summary · not evaluated (author rating: excellent)')
  })
})

describe('figures computed from a spreadsheet', () => {
  const table = (content: unknown) => ({ tool_name: 'query_table', tool_call_id: 'table', content, quality: null })

  it('says what was totalled and shows what the total covers', () => {
    render(<ToolStatusLine call={{ tool_name: 'query_table', tool_call_id: 'table', args: {} }} result={table({
      operation: 'aggregate', function: 'sum', column: 'Amount', result: '1,718,894.31', value: '1718894.31', rows: 412,
      description: 'sum of Amount over 412 rows (409 numbers); 3 blank cells skipped; 1 total row left out so nothing is counted twice (row 416 “Grand Total”).',
    })} />)
    expect(screen.getByText('Sum of Amount over 412 rows (409 numbers): 1,718,894.31')).toBeVisible()
    fireEvent.click(screen.getByText('Show the working'))
    expect(screen.getByText(/3 blank cells skipped; 1 total row left out/)).toBeVisible()
  })

  it('lists each category with its rank, rows and result', () => {
    render(<ToolStatusLine call={{ tool_name: 'query_table', tool_call_id: 'table', args: {} }} result={table({
      operation: 'aggregate', function: 'count', group_by: 'Category',
      description: 'count of rows by Category over 412 rows in 2 groups.',
      groups: [{ rank: 1, group: 'Service', result: '115', rows: 115 }, { rank: 2, group: 'Research', result: '83', rows: 83 }],
    })} />)
    expect(screen.getByText('Count of rows by Category over 412 rows in 2 groups')).toBeVisible()
    fireEvent.click(screen.getByText('Show the working'))
    expect(screen.getByRole('columnheader', { name: 'Category' })).toBeVisible()
    expect(screen.getByRole('rowheader', { name: 'Service' })).toBeVisible()
    expect(screen.getByRole('rowheader', { name: 'Research' })).toBeVisible()
  })

  it('shows the top rows with their labels, and a sheet description without a working', () => {
    const { unmount } = render(<ToolStatusLine call={{ tool_name: 'query_table', tool_call_id: 'table', args: {} }} result={table({
      operation: 'sort', description: 'top 2 of 6 rows by Total, highest first.',
      rows: [{ rank: 1, row: 2, values: { Unit: 'Biology', Total: '1204500' } }, { rank: 2, row: 3, values: { Unit: 'Chemistry', Total: '1198750' } }],
    })} />)
    fireEvent.click(screen.getByText('Show the working'))
    expect(screen.getByRole('cell', { name: 'Biology' })).toBeVisible()
    expect(screen.getByRole('cell', { name: '1198750' })).toBeVisible()
    unmount()
    render(<ToolStatusLine call={{ tool_name: 'query_table', tool_call_id: 'table', args: {} }} result={table({
      operation: 'describe', sheets: [{ sheet: 'Productivity', columns: [] }],
    })} />)
    expect(screen.getByText('Read 1 sheet')).toBeVisible()
    expect(screen.queryByText('Show the working')).toBeNull()
  })

  it('says a figure is incomplete without the working being opened', () => {
    const { unmount } = render(<ToolStatusLine call={{ tool_name: 'query_table', tool_call_id: 'table', args: {} }} result={table({
      operation: 'aggregate', function: 'sum', column: 'Amount', result: '2,974,554', value: '2974554', rows: 1991, incomplete: true,
      description: 'sum of Amount over 1,991 rows (1,991 numbers); header read from row 1 (Unit, Amount); INCOMPLETE: this attachment was too long to keep whole.',
    })} />)
    expect(screen.getByText('Sum of Amount over 1,991 rows (1,991 numbers): 2,974,554 (incomplete: the file was cut, so some rows are missing)')).toBeVisible()
    unmount()
    render(<ToolStatusLine call={{ tool_name: 'query_table', tool_call_id: 'table', args: {} }} result={table({
      operation: 'describe', sheets: [{ sheet: 'A', columns: [], incomplete: true }], incomplete: 'INCOMPLETE: cut.',
    })} />)
    expect(screen.getByText('Read 1 sheet (incomplete: the file was cut, so some rows are missing)')).toBeVisible()
  })
})

describe('editing a spreadsheet from chat', () => {
  const call = { tool_name: 'edit_spreadsheet', tool_call_id: 'edit', args: { document: 'doc-1', confirmed: false } }
  const edit = (content: unknown) => ({ tool_name: 'edit_spreadsheet', tool_call_id: 'edit', content, quality: null })
  const preview = {
    action: 'edit_spreadsheet', needs_confirmation: true, status: 'awaiting_user_confirmation', approval_label: 'Save new version',
    preview: 'Change “budget.xlsx” and save it as version 2. Sheet “Budget”: add column E “Total”. 47 cells change.',
    destination: 'Save it as version 2. Version 1, the file as it is now, stays in the file\u2019s version history.',
    document_title: 'budget.xlsx', saves_as: 'new_version', cells_changed: 47,
    changes: ['Sheet “Budget”: add column E “Total” with the formula =B2+C2+D2 on row 2 and the same for each row\u2019s own cells in rows 2–47'],
    cells: [{ cell: 'E1', before: '', after: 'Total', kind: 'value' }, { cell: 'E2', before: '', after: '=B2+C2+D2', kind: 'formula' }],
    notes: [], warnings: ['This workbook has charts, images or shapes. They may not look the same, or may be missing, in the edited copy. The original file is kept.'],
  }

  it('lists the planned changes and the cells on the approval card, and approves only on the button', () => {
    const onConfirm = vi.fn()
    render(<ToolStatusLine call={call} result={edit(preview)} onConfirm={onConfirm} />)
    expect(screen.getByText('Planned changes')).toBeVisible()
    expect(screen.getByText(/add column E “Total” with the formula =B2\+C2\+D2/)).toBeVisible()
    expect(screen.getByText(/Version 1, the file as it is now, stays/)).toBeVisible()
    expect(screen.getByText('budget.xlsx')).toBeVisible()
    expect(screen.getByRole('note')).toHaveTextContent('charts, images or shapes')
    fireEvent.click(screen.getByText('Cells that will change (47)'))
    expect(screen.getByRole('rowheader', { name: 'E2' })).toBeVisible()
    expect(screen.getByRole('cell', { name: '=B2+C2+D2' })).toBeVisible()
    expect(screen.getByText('Showing the first 2 of 47 cells.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Open the new version' })).toBeNull()
    expect(onConfirm).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Save new version' }))
    expect(onConfirm).toHaveBeenCalledWith('Yes, go ahead', undefined, { approve: 'edit' })
  })

  it('says what was saved, shows the cells changed and opens the new version in Files', () => {
    const viewDocument = vi.fn()
    const setWorkspaceMode = vi.fn()
    Object.assign(workspace, { viewDocument, setWorkspaceMode })
    render(<ToolStatusLine call={{ ...call, args: { document: 'doc-1', confirmed: true } }} result={edit({
      status: 'saved', document_uuid: 'NEW', title: 'budget.xlsx', saved_as: 'new_version', version_number: 2, previous_version_uuid: 'doc-1',
      cells_changed: 2, cells_omitted: 0, changes: preview.changes, cells: preview.cells, notes: [], warnings: [],
      message: 'Saved “budget.xlsx” as version 2.',
    })} />)
    expect(screen.getByText('Saved “budget.xlsx” as version 2; the earlier version is kept · 2 cells changed')).toBeVisible()
    expect(screen.getByText('Changes made')).toBeVisible()
    fireEvent.click(screen.getByText('Cells changed (2)'))
    expect(screen.getByRole('cell', { name: 'Total' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Open the new version' }))
    expect(setWorkspaceMode).toHaveBeenCalledWith('files')
    expect(viewDocument).toHaveBeenCalledWith('NEW', 'budget.xlsx')
  })

  it('names a separate copy as a new file and shows an error without a list of changes', () => {
    Object.assign(workspace, { viewDocument: vi.fn(), setWorkspaceMode: vi.fn() })
    const { unmount } = render(<ToolStatusLine call={call} result={edit({
      status: 'saved', document_uuid: 'COPY', title: 'budget-edited.xlsx', saved_as: 'new_file', version_number: null,
      cells_changed: 1, changes: ['Sheet “Budget”: rename column D from “Travel” to “Trips”'], cells: [{ cell: 'D1', before: 'Travel', after: 'Trips', kind: 'value' }],
    })} />)
    expect(screen.getByText('Saved a new file “budget-edited.xlsx”; the original is unchanged · 1 cell changed')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Open the new file' })).toBeVisible()
    unmount()
    render(<ToolStatusLine call={call} result={edit({ error: 'There is no column “Supplies” in row 1.', hint: 'Columns: A “Item”.' })} />)
    expect(screen.getByText('Columns: A “Item”.')).toBeVisible()
    expect(screen.queryByText('Planned changes')).toBeNull()
    expect(screen.queryByText('Changes made')).toBeNull()
  })

  it('names the header row and its columns, counts each change and puts the cells to check first, open', () => {
    render(<ToolStatusLine call={call} result={edit({
      ...preview, sheet: 'Budget', header_row: 3, columns: ['A “Item”', 'B “Amount”'], columns_omitted: 0,
      operations: [{ summary: 'Sheet “Budget”: clean column B “Amount” (to number): 2 cells changed', cells: 2 }],
      cells_changed: 2, cells_flagged: 1, attention_total: 1,
      cells: [{ cell: 'B4', before: '(500)', after: '-500', kind: 'value', op: 1, flag: 'written in brackets: read as a negative number' },
        { cell: 'B5', before: '12', after: '12 (number)', kind: 'value', op: 1 }],
      attention: [{ cell: 'B6', before: 'n/a', after: 'n/a', kind: 'unchanged', op: 1, flag: 'not a number: left as text' }],
    })} onConfirm={vi.fn()} />)
    expect(screen.getByTestId('sheet-edit-header')).toHaveTextContent('Header row: row 3 of sheet “Budget”, read as A “Item”, B “Amount”')
    expect(screen.getByText('Sheet “Budget”: clean column B “Amount” (to number): 2 cells changed (2 cells)')).toBeVisible()
    const check = screen.getByRole('table', { name: 'Cells to check' })
    expect(check).toBeVisible()
    expect(check).toHaveTextContent('B4(500)-500 · written in brackets: read as a negative number')
    expect(check).toHaveTextContent('B6n/aLeft as it is · not a number: left as text')
    expect(screen.getByText('Cells to check (2)')).toBeVisible()
  })

  it('shows the existing formulas Vandalizer will read differently', () => {
    render(<ToolStatusLine call={call} result={edit({
      ...preview, formula_differences_total: 1,
      formula_differences: [{ sheet: 'Data', cell: 'C2', formula: '=SUMPRODUCT(--(B2:B3>5),B2:B3)', before: '30', after: '0' }],
    })} onConfirm={vi.fn()} />)
    const table = screen.getByRole('table', { name: 'Existing formulas Vandalizer will read differently' })
    expect(table).toBeVisible()
    expect(table).toHaveTextContent('Data!C2=SUMPRODUCT(--(B2:B3>5),B2:B3)300')
  })

  it('offers the full list when a value on the card is cut short, even if every cell is shown', () => {
    render(<ToolStatusLine call={call} result={edit({
      ...preview, cells_changed: 1, edit_request: { document_uuid: 'doc-1', signature: 'sig' },
      cells: [{ cell: 'A2', before: '', after: 'Approved by sponsor, as discussed… (40 more characters)', kind: 'value', clipped: true }],
    })} onConfirm={vi.fn()} />)
    fireEvent.click(screen.getByText('Cells that will change (1)'))
    expect(screen.getByText('Some values are cut short here; the full list shows them in full.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Show all 1 cells' })).toBeVisible()
  })

  it('lists every changed cell on request, a page at a time, from the edit the card shows', async () => {
    const request = { document_uuid: 'doc-1', sheet: 'Budget', header_row: 1, operations: [{ op: 'add_column', header: 'Total', formula: '={P}' }] }
    const all = Array.from({ length: 150 }, (_, index) => ({ cell: `E${index + 1}`, before: '', after: `=B${index + 1}`, kind: 'formula' }))
    vi.mocked(getSheetEditChanges).mockResolvedValueOnce({ sheet: 'Budget', header_row: 1, total: 150, cells: all, attention: [], attention_omitted: 0, operations: [] })
    render(<ToolStatusLine call={call} result={edit({ ...preview, cells_changed: 150, edit_request: request })} onConfirm={vi.fn()} />)
    fireEvent.click(screen.getByText('Cells that will change (150)'))
    fireEvent.click(screen.getByRole('button', { name: 'Show all 150 cells' }))
    const table = await screen.findByRole('table', { name: 'Every cell in this edit' })
    expect(getSheetEditChanges).toHaveBeenCalledWith(request)
    expect(table.querySelectorAll('tbody tr')).toHaveLength(100)
    expect(screen.getByText(/Cells 1–100 of 150/)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByText(/Cells 101–150 of 150/)).toBeVisible()
    expect(screen.getByRole('table', { name: 'Every cell in this edit' }).querySelectorAll('tbody tr')).toHaveLength(50)
  })

  it('avoids repeating identical preview text and lists all proposed extraction fields on approval cards', () => {
    const previewText = 'Create a new extraction set "Award Terms" from "award.md" with 6 proposed fields: "Sponsor", "PI", "Ceiling", "Obligated", "Period" + 1 more.'
    const extractCall: ToolCallInfo = { tool_name: 'create_extraction_from_document', tool_call_id: 'ext-1', args: {} }
    const extractResult: ToolResultInfo = {
      tool_name: 'create_extraction_from_document',
      tool_call_id: 'ext-1',
      quality: null,
      content: {
        needs_confirmation: true,
        approval_label: 'Create extraction',
        default_title: 'Award Terms',
        preview: previewText,
        proposed_fields: ['Sponsor', 'PI', 'Ceiling', 'Obligated', 'Period', 'Reporting'],
      },
    }
    render(<ToolStatusLine call={extractCall} result={extractResult} onConfirm={vi.fn()} />)
    expect(screen.getAllByText(previewText)).toHaveLength(1)
    expect(screen.getByText('Fields (6)')).toBeVisible()
    expect(screen.getByText('Sponsor, PI, Ceiling, Obligated, Period, Reporting')).toBeVisible()
  })

  it('keeps distinct spreadsheet preview text visible when the Change row displays destination', () => {
    const editCall: ToolCallInfo = { tool_name: 'edit_spreadsheet', tool_call_id: 'ed-1', args: {} }
    const editResult: ToolResultInfo = {
      tool_name: 'edit_spreadsheet',
      tool_call_id: 'ed-1',
      quality: null,
      content: {
        needs_confirmation: true,
        approval_label: 'Save edited spreadsheet',
        preview: 'Add Total column across 12 rows.',
        destination: 'Save as version 2 of budget.xlsx',
      },
    }
    render(<ToolStatusLine call={editCall} result={editResult} onConfirm={vi.fn()} />)
    expect(screen.getByText('Add Total column across 12 rows.')).toBeVisible()
    expect(screen.getByText('Save as version 2 of budget.xlsx')).toBeVisible()
  })

  it('hides model-directed timeout hints and humanizes raw tool names in error cards', () => {
    const searchCall: ToolCallInfo = { tool_name: 'search_documents', tool_call_id: 'sd-1', args: { query: 'salary' } }
    const searchResult: ToolResultInfo = {
      tool_name: 'search_documents',
      tool_call_id: 'sd-1',
      quality: null,
      content: {
        error: 'search_documents timed out waiting for the database.',
        hint: 'Do not repeat the same call. Answer from what you already have, or tell the user the lookup timed out and to try again in a moment.',
      },
    }
    render(<ToolStatusLine call={searchCall} result={searchResult} />)
    expect(screen.getByText('Document search timed out waiting for the database.')).toBeVisible()
    expect(screen.queryByText(/Do not repeat the same call/)).toBeNull()

    const tableFailResult: ToolResultInfo = {
      tool_name: 'query_table',
      tool_call_id: 'qt-1',
      quality: null,
      content: {
        error: 'This sheet could not be computed: a cell in it could not be read.',
        hint: 'Tell the user the tool could not read this sheet. Do not total it by reading the cells.',
      },
    }
    render(<ToolStatusLine call={{ tool_name: 'query_table', tool_call_id: 'qt-1', args: {} }} result={tableFailResult} />)
    expect(screen.queryByText(/Do not total it by reading/)).toBeNull()

    const userHintResult: ToolResultInfo = {
      tool_name: 'search_documents',
      tool_call_id: 'sd-2',
      quality: null,
      content: {
        error: 'search_documents timed out waiting for the database.',
        hint: 'Try narrowing your query or attaching the document directly.',
      },
    }
    render(<ToolStatusLine call={searchCall} result={userHintResult} />)
    expect(screen.getByText('Try narrowing your query or attaching the document directly.')).toBeVisible()
  })
})
