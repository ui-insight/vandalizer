import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { HomeIdeas } from './HomeIdeas'
import { HOME_IDEAS, IDEAS_PER_VISIT, dealIdeas, pickIdeas } from './ideaPool'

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
  it('puts the chosen idea in the composer without sending anything', () => {
    const onUse = vi.fn()
    render(<HomeIdeas onUse={onUse} />)
    const [title] = shownTitles()
    fireEvent.click(screen.getByRole('button', { name: title! }))
    expect(onUse).toHaveBeenCalledExactlyOnceWith(HOME_IDEAS.find(idea => idea.title === title)!.prompt)
  })

  it('shows different ideas on the next visit and on shuffle', () => {
    const first = render(<HomeIdeas onUse={vi.fn()} />)
    const visitOne = shownTitles()
    expect(visitOne).toHaveLength(IDEAS_PER_VISIT)
    first.unmount()
    render(<HomeIdeas onUse={vi.fn()} />)
    const visitTwo = shownTitles()
    expect(visitTwo.some(title => visitOne.includes(title))).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Show different ideas' }))
    const shuffledHand = shownTitles()
    expect(shuffledHand).toHaveLength(IDEAS_PER_VISIT)
    expect(shuffledHand.some(title => [...visitOne, ...visitTwo].includes(title))).toBe(false)
  })

  it('stays hidden across visits until it is shown again', () => {
    const first = render(<HomeIdeas onUse={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /^Hide ideas/ }))
    expect(screen.queryByRole('region', { name: 'Ideas to try' })).not.toBeInTheDocument()
    first.unmount()
    render(<HomeIdeas onUse={vi.fn()} />)
    expect(screen.queryByRole('region', { name: 'Ideas to try' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show ideas to try' }))
    expect(shownTitles()).toHaveLength(IDEAS_PER_VISIT)
  })

  it('disables the ideas while chat actions are unavailable', () => {
    render(<HomeIdeas disabled onUse={vi.fn()} />)
    for (const title of shownTitles()) expect(screen.getByRole('button', { name: title! })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Show different ideas' })).toBeEnabled()
  })
})
