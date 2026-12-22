import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { HomeIdeas } from './HomeIdeas'
import { HOME_IDEAS, IDEAS_PER_VISIT, dealIdeas, ideaHasBlank, pickIdeas, rememberIdeaPool, type HomeIdea } from './ideaPool'

const mocks = vi.hoisted(() => ({
  openWorkflow: vi.fn(), openExtraction: vi.fn(), activateProject: vi.fn(), sendChatMessage: vi.fn(),
  listVerifiedItems: vi.fn(), listProjects: vi.fn(), listWorkflows: vi.fn(), listSearchSets: vi.fn(),
}))
vi.mock('../../contexts/WorkspaceContext', () => ({ useWorkspace: () => mocks }))
vi.mock('../../api/library', () => mocks)
vi.mock('../../api/projects', () => mocks)
vi.mock('../../api/workflows', () => mocks)
vi.mock('../../api/extractions', () => mocks)
const mockGetHomeIdeas = vi.fn()
vi.mock('../../api/config', () => ({ getHomeIdeas: (...args: unknown[]) => mockGetHomeIdeas(...args) }))

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open') }
  vi.clearAllMocks()
  mocks.listVerifiedItems.mockResolvedValue({ items: [] })
  mocks.listProjects.mockResolvedValue([])
  mocks.listWorkflows.mockResolvedValue({ items: [] })
  mocks.listSearchSets.mockResolvedValue([])
  localStorage.clear()
  rememberIdeaPool(undefined)
  mockGetHomeIdeas.mockReset().mockResolvedValue({ ideas: null })
})

/** Renders the section and waits for its list to load. */
async function renderIdeas(ui: React.ReactElement) {
  const view = render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>)
  await waitFor(() => expect(mockGetHomeIdeas).toHaveBeenCalled())
  await screen.findByRole('button', { name: /Show different ideas|Show ideas to try/ })
  return view
}

const shownTitles = () => within(screen.getByRole('region', { name: 'Ideas to try' })).getAllByRole('button')
  .map(button => button.getAttribute('aria-label')).filter(label => HOME_IDEAS.some(idea => idea.title === label))

describe('the idea pool', () => {
  it('holds about fifty distinct, complete ideas', () => {
    expect(HOME_IDEAS.length).toBeGreaterThanOrEqual(50)
    expect(new Set(HOME_IDEAS.map(idea => idea.id)).size).toBe(HOME_IDEAS.length)
    expect(new Set(HOME_IDEAS.map(idea => idea.title)).size).toBe(HOME_IDEAS.length)
    for (const idea of HOME_IDEAS) {
      expect(idea.title.length).toBeLessThanOrEqual(40)
      expect(idea.teaser.length).toBeLessThanOrEqual(60)
      expect(idea.prompt.length).toBeGreaterThan(30)
    }
  })

  it('deals a hand from different categories', () => {
    for (let run = 0; run < 25; run++) {
      const hand = pickIdeas([])
      expect(hand).toHaveLength(IDEAS_PER_VISIT)
      expect(new Set(hand.map(idea => idea.category)).size).toBe(IDEAS_PER_VISIT)
    }
  })

  it('shows every idea once before repeating any', () => {
    const shown: string[] = []
    const visits = Math.floor(HOME_IDEAS.length / IDEAS_PER_VISIT)
    for (let visit = 0; visit < visits; visit++) shown.push(...dealIdeas().map(idea => idea.id))
    expect(new Set(shown).size).toBe(shown.length)
    // The pool is nearly spent; the next hands still come back full.
    expect(dealIdeas()).toHaveLength(IDEAS_PER_VISIT)
    expect(dealIdeas()).toHaveLength(IDEAS_PER_VISIT)
  })

  it('never re-deals the hand on screen, even when the pool starts over', () => {
    const everything = HOME_IDEAS.map(idea => idea.id)
    const onScreen = everything.slice(0, IDEAS_PER_VISIT)
    const hand = pickIdeas(everything, Math.random, onScreen)
    expect(hand).toHaveLength(IDEAS_PER_VISIT)
    expect(hand.some(idea => onScreen.includes(idea.id))).toBe(false)
  })

  it('still deals when storage is unavailable or holds junk', () => {
    localStorage.setItem('vandalizer:home:ideas-seen', '{not json')
    expect(dealIdeas()).toHaveLength(IDEAS_PER_VISIT)
    const blocked = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked') })
    expect(dealIdeas()).toHaveLength(IDEAS_PER_VISIT)
    blocked.mockRestore()
  })
})

describe('HomeIdeas', () => {
  async function allIdeas(hasDraft = false) {
    const onSend = vi.fn(), onPrepare = vi.fn()
    await renderIdeas(<HomeIdeas {...{ hasDraft, onSend, onPrepare }} />)
    fireEvent.click(screen.getByRole('button', { name: 'All 54' }))
    const cards = [...document.querySelectorAll<HTMLButtonElement>('.home-idea-cards button')]
    expect(cards).toHaveLength(HOME_IDEAS.length)
    const card = (id: string) => cards[HOME_IDEAS.findIndex(item => item.id === id)]
    return { card, onSend, onPrepare }
  }

  it('routes all 54 ideas without submitting placeholders or requests missing a source', async () => {
    const { card, onSend, onPrepare } = await allIdeas()
    const immediate = ['recurring-task', 'award-intake', 'needs-attention', 'sort-documents', 'folder-automation',
      'untested-tools', 'which-tool', 'list-skills']
    const pickers = ['browse-library', 'pin-a-tool', 'award-snapshot', 'obligations', 'status-page',
      'explain-workflow', 'improve-workflow', 'approval-step', 'run-workflow',
      'test-cases', 'measure-accuracy', 'improve-accuracy']
    for (const idea of HOME_IDEAS) {
      const { id, title, prompt } = idea
      expect(card(id)).toHaveAccessibleName(title)
      onSend.mockClear()
      onPrepare.mockClear()
      fireEvent.click(card(id))
      if (immediate.includes(id)) {
        expect(onSend).toHaveBeenCalledExactlyOnceWith(prompt)
        expect(onPrepare).not.toHaveBeenCalled()
        continue
      }
      expect(onSend, id).not.toHaveBeenCalled()
      if (ideaHasBlank(idea) || pickers.includes(id)) {
        const dialog = screen.getByRole('dialog', { name: title })
        fireEvent.click(within(dialog).getByText('Cancel'))
        expect(onPrepare).not.toHaveBeenCalled()
      } else {
        const pair = ['compare-versions', 'compliance-check', 'comparison-page', 'side-by-side'].includes(id)
        const knowledge = ['draft-faq', 'kb-gaps'].includes(id)
        expect(onPrepare, id).toHaveBeenCalledExactlyOnceWith(prompt, pair ? 'pair' : knowledge ? 'knowledge' : 'file')
      }
    }
  })

  it('filters the full list and requires a real topic before continuing to file selection', async () => {
    const { card, onPrepare, onSend } = await allIdeas()
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'one question' } })
    expect(shownTitles()).toEqual(['Ask one question of many files'])
    fireEvent.click(card('ask-across-files'))
    const field = screen.getByLabelText('Your topic')
    fireEvent.change(field, { target: { value: '   ' } })
    expect(screen.getByText('Continue to sources')).toBeDisabled()
    fireEvent.change(field, { target: { value: ' data privacy ' } })
    fireEvent.click(screen.getByText('Continue to sources'))
    expect(onPrepare).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('address data privacy?'), 'pair')
    expect(onSend).not.toHaveBeenCalled()
  })

  it('asks before replacing a draft, even on an immediate idea', async () => {
    const { card, onPrepare, onSend } = await allIdeas(true)
    fireEvent.click(card('list-skills'))
    fireEvent.click(screen.getByText('Cancel'))
    expect(onPrepare).not.toHaveBeenCalled()
    fireEvent.click(card('list-skills'))
    fireEvent.click(screen.getByText('Replace draft'))
    expect(onPrepare).toHaveBeenCalledExactlyOnceWith(HOME_IDEAS.find(i => i.id === 'list-skills')!.prompt, undefined)
    expect(onSend).not.toHaveBeenCalled()
  })

  it('offers only openable verified samples, and shows an honest empty state', async () => {
    const { card, onSend } = await allIdeas()
    fireEvent.click(card('browse-library'))
    await screen.findByText(/No matching items available/)
    fireEvent.click(screen.getByText('Cancel'))
    const sample = { kind: 'search_set', name: 'Budget', verified: true, source_uuid: 'original' }
    mocks.listVerifiedItems.mockResolvedValueOnce({ items: [sample, { ...sample, name: 'Private', verified: false },
      { ...sample, name: 'Broken', regression_pending_review: true }, { ...sample, name: 'Missing', source_uuid: null }] })
    fireEvent.click(card('browse-library'))
    const budget = await screen.findByText('Budget')
    expect(within(screen.getByRole('dialog')).queryByText(/Private|Broken|Missing/)).toBeNull()
    fireEvent.click(budget)
    expect(mocks.openExtraction).toHaveBeenCalledExactlyOnceWith('original')
    expect(onSend).not.toHaveBeenCalled()
  })

  it('prepares the chosen workflow and requires files before a run', async () => {
    mocks.listWorkflows.mockResolvedValue({ items: [{ id: 'abc', uuid: 'different', name: 'Screen award' }] })
    const { card, onPrepare, onSend } = await allIdeas()
    fireEvent.click(card('run-workflow'))
    expect(await screen.findByRole('button', { name: /Screen award.*Choose workflow$/ })).toBeVisible()
    fireEvent.click(screen.getByText('Screen award'))
    expect(onPrepare).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('"Screen award" (ID: abc)'), 'file')
    expect(onSend).not.toHaveBeenCalled()
  })

  it('uses the extraction UUID for test cases and skips other set types', async () => {
    mocks.listSearchSets.mockResolvedValue([
      { id: 'empty', uuid: 'empty-id', title: 'test (Copy)', item_count: 0, validation_run_count: 0 },
      { id: 'other', uuid: 'abc', title: 'Staffing', item_count: 2, validation_run_count: 0 },
      { uuid: 'def', title: 'Formatter', set_type: 'formatter' },
    ])
    const { card, onPrepare, onSend } = await allIdeas()
    fireEvent.click(card('test-cases'))
    const target = await screen.findByText('Staffing')
    expect(screen.getByText('2 fields · 0 validation runs')).toBeVisible()
    expect(screen.queryByText('Formatter')).toBeNull()
    const choiceButtons = within(screen.getByRole('dialog')).getAllByRole('button', { name: /Choose extraction$/ })
    expect(choiceButtons[0]).toHaveAccessibleName(/Staffing.*Choose extraction$/)
    expect(choiceButtons[1]).toHaveAccessibleName(/test \(Copy\).*Choose extraction$/)
    fireEvent.click(target)
    expect(onPrepare).toHaveBeenCalledWith(expect.stringContaining('"Staffing" (ID: abc)'), undefined)
    expect(onSend).not.toHaveBeenCalled()
  })

  it('ranks extractions for improve-accuracy by review/run history and tolerates nullish counts', async () => {
    mocks.listSearchSets.mockResolvedValue([
      { uuid: 'zero', title: 'Zero stub', item_count: 0, validation_run_count: 0 },
      { uuid: 'fields', title: 'Has fields', item_count: 4, validation_run_count: 0 },
      { uuid: 'runs', title: 'Has runs', item_count: 4, validation_run_count: 3 },
      { uuid: 'review', title: 'Needs review set', item_count: undefined, validation_run_count: undefined, regression_pending_review: true },
    ])
    const { card } = await allIdeas()
    fireEvent.click(card('improve-accuracy'))
    await screen.findByText('Needs review set')
    const buttons = within(screen.getByRole('dialog')).getAllByRole('button', { name: /Choose extraction$/ })
    expect(buttons.map(b => b.textContent)).toEqual([
      expect.stringContaining('Needs review set'),
      expect.stringContaining('Has runs'),
      expect.stringContaining('Has fields'),
      expect.stringContaining('Zero stub'),
    ])
    // Nullish item_count must not render "undefined fields"
    expect(screen.queryByText(/undefined|null/)).toBeNull()
  })

  it('opens a selected project with an editable request', async () => {
    mocks.listProjects.mockResolvedValue([{ uuid: '123', title: 'River project' }])
    const { card, onSend } = await allIdeas()
    fireEvent.click(card('obligations'))
    expect(await screen.findByRole('button', { name: /River project.*Open project$/ })).toBeVisible()
    fireEvent.click(screen.getByText('River project'))
    expect(mocks.activateProject).toHaveBeenCalledWith('123', 'River project')
    expect(mocks.sendChatMessage).toHaveBeenCalledWith(expect.stringContaining('obligations'), { draftOnly: true })
    expect(onSend).not.toHaveBeenCalled()
  })

  it('shows different ideas on the next visit and on shuffle', async () => {
    const first = await renderIdeas(<HomeIdeas onSend={vi.fn()} onPrepare={vi.fn()} />)
    const visitOne = shownTitles()
    expect(visitOne).toHaveLength(IDEAS_PER_VISIT)
    first.unmount()
    await renderIdeas(<HomeIdeas onSend={vi.fn()} onPrepare={vi.fn()} />)
    const visitTwo = shownTitles()
    expect(visitTwo.some(title => visitOne.includes(title))).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Show different ideas' }))
    const shuffledHand = shownTitles()
    expect(shuffledHand).toHaveLength(IDEAS_PER_VISIT)
    expect(shuffledHand.some(title => [...visitOne, ...visitTwo].includes(title))).toBe(false)
  })

  it('stays hidden across visits until it is shown again', async () => {
    const first = await renderIdeas(<HomeIdeas onSend={vi.fn()} onPrepare={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /^Hide ideas/ }))
    expect(screen.queryByRole('region', { name: 'Ideas to try' })).not.toBeInTheDocument()
    first.unmount()
    await renderIdeas(<HomeIdeas onSend={vi.fn()} onPrepare={vi.fn()} />)
    expect(screen.queryByRole('region', { name: 'Ideas to try' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show ideas to try' }))
    expect(shownTitles()).toHaveLength(IDEAS_PER_VISIT)
  })

  it('disables the ideas while chat actions are unavailable', async () => {
    await renderIdeas(<HomeIdeas disabled onSend={vi.fn()} onPrepare={vi.fn()} />)
    for (const title of shownTitles()) expect(screen.getByRole('button', { name: title! })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Show different ideas' })).toBeEnabled()
  })

  it('deals from the list an administrator saved', async () => {
    const custom: HomeIdea[] = [
      { id: 'one', category: 'Documents', title: 'Check an NSF budget', teaser: '', prompt: 'Check the NSF budget I attach.' },
      { id: 'two', category: 'Learn', title: 'Ask about (a topic)', teaser: 'Fill in the blank', prompt: 'Tell me about (your topic).' },
    ]
    mockGetHomeIdeas.mockResolvedValue({ ideas: custom })
    const onSend = vi.fn()
    const onPrepare = vi.fn()
    await renderIdeas(<HomeIdeas onSend={onSend} onPrepare={onPrepare} />)
    expect(screen.getAllByRole('button', { name: /Check an NSF budget|Ask about/ })).toHaveLength(2)
    expect(shownTitles()).toEqual([])
    fireEvent.click(screen.getByRole('button', { name: 'Check an NSF budget' }))
    expect(onSend).toHaveBeenCalledExactlyOnceWith('Check the NSF budget I attach.')
    fireEvent.click(screen.getByRole('button', { name: 'Ask about (a topic)' }))
    fireEvent.change(screen.getByLabelText('Your topic'), { target: { value: 'NIH' } })
    fireEvent.click(screen.getByText('Review in chat'))
    expect(onPrepare).toHaveBeenCalledExactlyOnceWith('Tell me about NIH.', undefined)
    // A list shorter than a hand keeps showing what it has.
    fireEvent.click(screen.getByRole('button', { name: 'Show different ideas' }))
    expect(screen.getAllByRole('button', { name: /Check an NSF budget|Ask about/ })).toHaveLength(2)
  })

  it('shows nothing when an administrator removed every idea', async () => {
    mockGetHomeIdeas.mockResolvedValue({ ideas: [] })
    const view = render(<HomeIdeas onSend={vi.fn()} onPrepare={vi.fn()} />)
    await waitFor(() => expect(mockGetHomeIdeas).toHaveBeenCalled())
    await waitFor(() => expect(view.container).toBeEmptyDOMElement())
  })

  it('falls back to the built-in ideas when the saved list cannot be loaded', async () => {
    mockGetHomeIdeas.mockRejectedValue(new Error('offline'))
    await renderIdeas(<HomeIdeas onSend={vi.fn()} onPrepare={vi.fn()} />)
    expect(shownTitles()).toHaveLength(IDEAS_PER_VISIT)
  })
})
