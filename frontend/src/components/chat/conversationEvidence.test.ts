import { describe, expect, it } from 'vitest'
import { conversationEvidence } from './conversationEvidence'
describe('conversation export evidence', () => {
  it('keeps the notice a turn ended with, which only the banner showed', () => {
    const text = conversationEvidence({ role: 'assistant', content: '', ended_with_error: 'This response hit its tool budget before finishing.' })
    expect(text).toContain('Response ended early: This response hit its tool budget before finishing.')
    expect(conversationEvidence({ role: 'assistant', content: 'Done.' })).not.toContain('ended early')
  })
  it('exports recorded browser fields with their actual sources in streamed and saved messages', () => {
    const value = { recorded: true, label: 'Version', value: 'Synopsis 8', url: 'https://grants.example/opportunity', captured_at: '2026-11-23T20:00:00Z' }
    const results = [
      { tool_name: 'record_value', tool_call_id: '1', content: value, quality: null },
      { tool_name: 'record_value', tool_call_id: '2', content: { ...value, recorded: false, value: 'Unsupported' }, quality: null },
    ]
    const saved = conversationEvidence({ role: 'assistant', content: '', tool_results: results })
    const streamed = conversationEvidence({ role: 'assistant', content: '', segments: results.map(result => ({ kind: 'tool_result', result })) })
    expect(streamed).toEqual(saved)
    expect(saved).toContain('Version: Synopsis 8\nhttps://grants.example/opportunity')
    expect(saved).toContain(value.captured_at)
    expect(saved).not.toMatch(/Unsupported|No source references/)
  })
  it('retains approximate pages, quoted evidence and source names without upgrading support', () => {
    const text = conversationEvidence({ role: 'assistant', content: 'Budget is 200.', interruption: 'connection', unsupported_figures: ['200'], citations: [{ document_title: 'Budget.pdf', document_uuid: 'doc-1', page: 2, page_end: 3, page_approximate: true, kb_title: 'Sponsor rules', kb_uuid: 'kb-1', url: 'https://example.test/rules', content_preview: 'Budget is 150.', source_reference: 'Section 4' }] })
    for (const value of ['partial output', 'Unconfirmed figures: 200', 'p. ~2–3', 'Budget is 150.', 'Budget.pdf', 'Knowledge base: Sponsor rules', 'https://example.test/rules', 'Section 4']) expect(text).toContain(value)
    // A source with a name is named, not identified.
    expect(text).not.toContain('doc-1')
    expect(text).not.toContain('kb-1')
  })
  it('names each source by the line chat showed when the answer carries one', () => {
    const text = conversationEvidence({ role: 'assistant', content: 'Advertising is allowable for recruitment.', citations: [
      { document_title: 'Subpart E', label: 'Subpart E · § 200.421', kb_title: 'OMB UG', content_preview: 'Advertising costs…' },
      { document_title: 'Subpart E', label: 'Subpart E · Appendix III · part 4', content_preview: 'Rate agreements…' },
      { document_title: 'budget.xlsx', label: 'budget.xlsx · Sheet1', sheet: 'Sheet1', content_preview: 'Travel 4,000' },
    ] })
    expect(text).toContain('[1] Subpart E · § 200.421\nKnowledge base: OMB UG')
    expect(text).toContain('[2] Subpart E · Appendix III · part 4\n')
    // The line already names the sheet.
    expect(text).toContain('[3] budget.xlsx · Sheet1\n')
    expect(text).not.toContain('Sheet: Sheet1')
  })
  it('falls back to the ID only for a source that has no name', () => {
    const text = conversationEvidence({ role: 'assistant', content: 'x', citations: [{ document_title: '', document_uuid: 'doc-9', content_preview: 'p' }] })
    expect(text).toContain('Document ID: doc-9')
  })
  it('names the recorded turn scope and leaves unnamed items counted, not identified', () => {
    // Support ticket: every message ended "Scope when sent: Document IDs: None
    // selected / Folder IDs: None selected / …".
    const text = conversationEvidence(
      { role: 'user', content: 'Question', request_scope: { documents: ['doc-1', 'doc-2'], folders: [], knowledgeBases: ['kb-1'], project: 'project-1' } },
      { 'doc-1': 'Budget.xlsx', 'kb-1': 'Subaward Policies', 'project-1': 'Grant X' },
    )
    expect(text).toContain('Selected when sent:')
    expect(text).toContain('Documents: Budget.xlsx and 1 other')
    expect(text).toContain('Knowledge bases: Subaward Policies')
    expect(text).toContain('Project: Grant X')
    expect(text).not.toMatch(/Folders|None selected|doc-2|ID/)
  })
  it('says nothing about scope when nothing was selected or none was recorded', () => {
    expect(conversationEvidence({ role: 'user', content: 'Question', request_scope: { documents: [], folders: [], knowledgeBases: [] } })).toBe('')
    expect(conversationEvidence({ role: 'user', content: 'Old question' })).toBe('')
    expect(conversationEvidence({ role: 'user', content: 'Old question', source_documents: [{ uuid: 'old-1', title: 'Deleted document' }, { truncated: 2 }] })).toContain('2 additional documents were not recorded.')
  })
  it('does not invent citation evidence for an ungrounded answer', () => {
    expect(conversationEvidence({ role: 'assistant', content: 'An answer' })).toBe('No source references were recorded for this answer.')
  })
})
