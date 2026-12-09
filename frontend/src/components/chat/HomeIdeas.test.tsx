import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { HomeIdeas } from './HomeIdeas'
import { HOME_IDEAS, IDEAS_PER_VISIT, dealIdeas, ideaHasBlank, pickIdeas } from './ideaPool'

beforeEach(() => localStorage.clear())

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
  it('sends a complete idea at once, and puts one with a blank in the composer', () => {
    // Shuffle until both kinds have been chosen.
    const seen = { sent: false, prepared: false }
    const onSend = vi.fn()
    const onPrepare = vi.fn()
    render(<HomeIdeas onSend={onSend} onPrepare={onPrepare} />)
    for (let round = 0; round < 40 && !(seen.sent && seen.prepared); round++) {
      for (const title of shownTitles()) {
        const idea = HOME_IDEAS.find(item => item.title === title)!
        const [expected, other] = ideaHasBlank(idea) ? [onPrepare, onSend] : [onSend, onPrepare]
        expected.mockClear(); other.mockClear()
        fireEvent.click(screen.getByRole('button', { name: title! }))
        expect(expected).toHaveBeenCalledExactlyOnceWith(idea.prompt)
        expect(other).not.toHaveBeenCalled()
        seen[ideaHasBlank(idea) ? 'prepared' : 'sent'] = true
      }
      fireEvent.click(screen.getByRole('button', { name: 'Show different ideas' }))
    }
    expect(seen).toEqual({ sent: true, prepared: true })
  })

  it('treats only requests with a (blank) as needing the composer', () => {
    const blanks = HOME_IDEAS.filter(ideaHasBlank)
    expect(blanks.length).toBeGreaterThan(0)
    expect(blanks.length).toBeLessThan(HOME_IDEAS.length / 2)
    for (const idea of blanks) expect(idea.prompt).toMatch(/\((your topic|paste the link|sponsor|describe the job)\)/)
  })

  it('shows different ideas on the next visit and on shuffle', () => {
    const first = render(<HomeIdeas onSend={vi.fn()} onPrepare={vi.fn()} />)
    const visitOne = shownTitles()
    expect(visitOne).toHaveLength(IDEAS_PER_VISIT)
    first.unmount()
    render(<HomeIdeas onSend={vi.fn()} onPrepare={vi.fn()} />)
    const visitTwo = shownTitles()
    expect(visitTwo.some(title => visitOne.includes(title))).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Show different ideas' }))
    const shuffledHand = shownTitles()
    expect(shuffledHand).toHaveLength(IDEAS_PER_VISIT)
    expect(shuffledHand.some(title => [...visitOne, ...visitTwo].includes(title))).toBe(false)
  })

  it('stays hidden across visits until it is shown again', () => {
    const first = render(<HomeIdeas onSend={vi.fn()} onPrepare={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /^Hide ideas/ }))
    expect(screen.queryByRole('region', { name: 'Ideas to try' })).not.toBeInTheDocument()
    first.unmount()
    render(<HomeIdeas onSend={vi.fn()} onPrepare={vi.fn()} />)
    expect(screen.queryByRole('region', { name: 'Ideas to try' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show ideas to try' }))
    expect(shownTitles()).toHaveLength(IDEAS_PER_VISIT)
  })

  it('disables the ideas while chat actions are unavailable', () => {
    render(<HomeIdeas disabled onSend={vi.fn()} onPrepare={vi.fn()} />)
    for (const title of shownTitles()) expect(screen.getByRole('button', { name: title! })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Show different ideas' })).toBeEnabled()
  })
})
