import { act, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { ChatActivityIndicator, activityLabel } from './ChatActivityIndicator'

it('names the actual tool before its arguments have finished streaming', () => {
  const { rerender } = render(<ChatActivityIndicator activity={{ phase: 'tool_preparing', tool_name: 'search_knowledge_base' }} />)
  expect(screen.getByRole('status')).toHaveTextContent('Preparing tool · Searching knowledge base')
  rerender(<ChatActivityIndicator activity={{ phase: 'tool_preparing', tool_name: 'run_extraction' }} />)
  expect(screen.getByRole('status')).toHaveTextContent('Running extraction')
  rerender(<ChatActivityIndicator activity={{ phase: 'context', content: 'Loading 3 attached documents.' }} />)
  expect(screen.getByRole('status')).toHaveTextContent('Loading 3 attached documents.')
  rerender(<ChatActivityIndicator activity={{ phase: 'writing', content: 'Drafting your response' }} />)
  expect(screen.getByRole('status')).toHaveTextContent('Drafting your response')
  rerender(<ChatActivityIndicator activity={{ phase: 'checking', content: 'Checking the answer against retrieved passages' }} />)
  expect(screen.getByRole('status')).toHaveTextContent('Checking the answer against retrieved passages')
  rerender(<ChatActivityIndicator activity={{ phase: 'checking' }} />)
  expect(screen.getByRole('status')).toHaveTextContent('Checking the answer against sources')
})

it('names an outside source in the progress line, not the server’s tool name', () => {
  const { rerender } = render(<ChatActivityIndicator activity={{ phase: 'tool_running', tool_name: 'ecfr_search', external_source: 'eCFR' }} />)
  expect(screen.getByRole('status')).toHaveTextContent('Looking up eCFR (external source)')
  rerender(<ChatActivityIndicator activity={{ phase: 'reviewing', tool_name: 'ecfr_search', external_source: 'eCFR' }} />)
  expect(screen.getByRole('status')).toHaveTextContent('Reviewing results · eCFR (external source)')
  rerender(<ChatActivityIndicator activity={{ phase: 'tool_running', tool_name: 'open_source', external_source: 'NSF awards' }} />)
  expect(screen.getByRole('status')).toHaveTextContent('Opening NSF awards (external source)')
  expect(activityLabel(null, [
    { tool_name: 'nsf_award_search', tool_call_id: 'a', args: { keyword: 'quantum sensing' }, external_source: 'NSF awards' },
  ], {})).toBe('Looking up NSF awards (external source) · nsf award search · quantum sensing')
})

it('names every parallel tool and its source without revealing generated arguments', () => {
  const label = activityLabel(null, [
    { tool_name: 'search_knowledge_base', tool_call_id: 'search', args: { kb_uuid: 'kb', query: 'eligibility' } },
    { tool_name: 'create_html_artifact', tool_call_id: 'page', args: { title: 'Grant readiness', html: '<script>hidden draft</script>' } },
  ], { kb: 'Research policies' })
  expect(label).toContain('Searching knowledge base · Research policies · eligibility')
  expect(label).toContain('Preparing your page preview · Grant readiness')
  expect(label).not.toContain('hidden draft')
})


it('moves, and counts the seconds once a wait is long enough to wonder about', () => {
  vi.useFakeTimers()
  try {
    const view = render(<ChatActivityIndicator activity={null} />)
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent(/^Thinking$/)
    // Three dots, hidden from assistive technology like the count.
    expect(status.querySelectorAll('.chat-activity-dots > span')).toHaveLength(3)
    expect(status.querySelector('.chat-activity-dots')).toHaveAttribute('aria-hidden', 'true')
    act(() => { vi.advanceTimersByTime(4000) })
    // Its room is held, empty, so the line does not jump when the count appears.
    expect(status.querySelector('.chat-activity-wait')).toBeEmptyDOMElement()
    act(() => { vi.advanceTimersByTime(1000) })
    expect(screen.getByText('5s')).toHaveAttribute('aria-hidden', 'true')
    act(() => { vi.advanceTimersByTime(60000) })
    expect(screen.getByText('1:05')).toBeInTheDocument()
    // The count belongs to the wait, not to the phase: a change of wording does not restart it.
    view.rerender(<ChatActivityIndicator activity={{ phase: 'writing' }} />)
    expect(status).toHaveTextContent('Writing your response')
    expect(screen.getByText('1:05')).toBeInTheDocument()
    view.unmount()
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    vi.useRealTimers()
  }
})

it('counts the wait on the reasoning line while that line owns progress', async () => {
  const { ThinkingTrace } = await import('./ThinkingTrace')
  vi.useFakeTimers()
  try {
    const view = render(<ThinkingTrace text="Weighing the options." duration={null} status="Reviewing tool results" />)
    const label = screen.getByText('Reviewing tool results')
    expect(label).toHaveClass('chat-activity-shimmer')
    act(() => { vi.advanceTimersByTime(12000) })
    expect(screen.getByText('12s')).toHaveAttribute('aria-hidden', 'true')
    // Once it is no longer the active line it shows how long the reasoning took, and stops counting.
    view.rerender(<ThinkingTrace text="Weighing the options." duration={14} />)
    expect(screen.getByText('Reasoning')).not.toHaveClass('chat-activity-shimmer')
    expect(screen.getByLabelText('Thinking time: 14s')).toBeInTheDocument()
    expect(screen.queryByText('12s')).toBeNull()
    expect(vi.getTimerCount()).toBe(0)
    view.unmount()
  } finally {
    vi.useRealTimers()
  }
})

it.each(['create_html_artifact', 'revise_html_artifact'])('keeps an elapsed timer during %s preparation and releases it on unmount', toolName => {
  vi.useFakeTimers()
  try {
    const activity = { phase: 'tool_preparing' as const, tool_name: toolName, tool_call_id: 'page' }
    const view = render(<ChatActivityIndicator activity={activity} />)
    expect(screen.getByText('0:00 elapsed')).toHaveAttribute('aria-hidden', 'true')
    act(() => { vi.advanceTimersByTime(65000) })
    expect(screen.getByText('1:05 elapsed')).toBeInTheDocument()
    view.rerender(<ChatActivityIndicator activity={{ ...activity }} />)
    expect(screen.getByText('1:05 elapsed')).toBeInTheDocument()
    view.rerender(<ChatActivityIndicator activity={{ ...activity, tool_call_id: 'another-page' }} />)
    expect(screen.getByText('0:00 elapsed')).toBeInTheDocument()
    view.unmount()
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    vi.useRealTimers()
  }
})
