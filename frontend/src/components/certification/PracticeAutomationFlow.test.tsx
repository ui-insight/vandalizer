import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import React from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AutomationCreationWizard } from '../workspace/AutomationCreationWizard'
import { createAutomation, updateAutomation } from '../../api/automations'

// The "Schedule a sample workflow and save it paused" practice challenge
// (#1284), walked with the real wizard by a learner who has no folders: the
// folder list would leave Next off, so the steps use Specific documents.

vi.mock('focus-trap-react', () => ({
  FocusTrap: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}))
vi.mock('../../api/automations', () => ({
  createAutomation: vi.fn(),
  updateAutomation: vi.fn(),
  previewSchedule: vi.fn().mockResolvedValue({
    cron_expression: '0 9 * * 0', timezone: 'UTC', next_runs: ['2026-12-21T09:00:00+00:00'],
  }),
}))
vi.mock('../workspace/ItemPickerModal', () => ({
  ItemPickerModal: ({ onSelect }: { onSelect: (id: string, name: string) => void }) => (
    <button type="button" onClick={() => onSelect('wf-sample', 'Sample intake check')}>pick sample workflow</button>
  ),
}))
vi.mock('../../api/folders', () => ({ createFolder: vi.fn() }))
vi.mock('../../api/config', () => ({ getFeatureFlags: vi.fn().mockResolvedValue({ m365_enabled: false }) }))
// No folders at all.
vi.mock('../../api/client', () => ({ apiFetch: vi.fn().mockResolvedValue([]) }))
vi.mock('../../api/documents', () => ({
  searchDocuments: vi.fn().mockResolvedValue({ items: [{ uuid: 'doc-1', title: 'NSF proposal.pdf' }], total: 1 }),
}))

beforeEach(() => vi.clearAllMocks())

describe('practice challenge: schedule a workflow and save it paused', () => {
  it('works with no folders by running on specific documents', async () => {
    vi.mocked(createAutomation).mockResolvedValue({ id: 'auto-practice' } as never)
    vi.mocked(updateAutomation).mockResolvedValue({} as never)
    const onCreate = vi.fn()
    render(<AutomationCreationWizard onClose={vi.fn()} onCreate={onCreate} />)

    fireEvent.change(screen.getByLabelText(/Name/i), { target: { value: 'Practice: weekly intake check' } })
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(screen.getByRole('radio', { name: /Schedule/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))

    fireEvent.click(screen.getByRole('radio', { name: 'Weekly' }))
    const next = screen.getByRole('button', { name: 'Next' })
    // A folder: the list has nothing to choose, so the learner is stuck.
    const folder = await screen.findByLabelText('Folder')
    expect(folder.querySelectorAll('option')).toHaveLength(1)
    expect(next).toBeDisabled()

    fireEvent.click(screen.getByRole('radio', { name: 'Specific documents' }))
    fireEvent.click(screen.getByRole('button', { name: 'Choose documents' }))
    fireEvent.click(await screen.findByRole('checkbox', { name: /NSF proposal\.pdf/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Add 1 Selected' }))
    expect(screen.getByText('NSF proposal.pdf')).toBeInTheDocument()
    expect(next).not.toBeDisabled()

    fireEvent.click(next)
    fireEvent.click(screen.getByRole('button', { name: /Select Workflow/i }))
    fireEvent.click(screen.getByRole('button', { name: 'pick sample workflow' }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByRole('button', { name: /Create & enable/ })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save paused' }))

    await waitFor(() => expect(onCreate).toHaveBeenCalledWith('auto-practice'))
    const body = vi.mocked(createAutomation).mock.calls[0][0]
    expect(body.trigger_type).toBe('schedule')
    expect(body.trigger_config).toMatchObject({ frequency: 'weekly', source: 'documents', document_uuids: ['doc-1'] })
    expect(updateAutomation).toHaveBeenLastCalledWith('auto-practice', expect.objectContaining({ enabled: false }))
  }, 30000)
})
