import { useEffect, useId, useRef, useState } from 'react'
import {
  BookOpen, FileSearch, FolderKanban, Gauge, Globe, GraduationCap, LayoutTemplate, Lightbulb, Shuffle, Table2, Workflow, Zap,
  type LucideIcon,
} from 'lucide-react'
import { HomeIdeaDialog } from './HomeIdeaDialog'
import { getHomeIdeas } from '../../api/config'
import { HOME_IDEAS, dealIdeas, ideaHasBlank, readIdeasHidden, recalledIdeaPool, rememberIdeaPool, toHomeIdeas, writeIdeasHidden, ideaPlan, type IdeaSource, type HomeIdea, type IdeaCategory } from './ideaPool'

const CATEGORY_ICONS: Record<IdeaCategory, LucideIcon> = {
  Documents: FileSearch,
  Extract: Table2,
  Workflows: Workflow,
  Knowledge: BookOpen,
  Research: Globe,
  Projects: FolderKanban,
  Pages: LayoutTemplate,
  Automate: Zap,
  Quality: Gauge,
  Learn: GraduationCap,
}

/** The ideas to deal from: the administrator's list, else the built-in one.
 *  Undefined while loading; a failed load falls back to the built-in list. */
function useIdeaPool(): HomeIdea[] | undefined {
  const [pool, setPool] = useState(recalledIdeaPool)
  useEffect(() => {
    let current = true
    getHomeIdeas()
      .then(result => (result.ideas ? toHomeIdeas(result.ideas) : HOME_IDEAS))
      .catch(() => recalledIdeaPool() ?? HOME_IDEAS)
      .then(next => { rememberIdeaPool(next); if (current) setPool(previous => previous ?? next) })
    return () => { current = false }
  }, [])
  return pool
}

function actionLabel(idea: HomeIdea, hasDraft: boolean) {
  const { source, picker } = ideaPlan(idea)
  if (picker === 'catalog') return 'View samples'
  if (picker) return `Choose ${picker}`
  if (ideaHasBlank(idea)) return 'Add details'
  if (hasDraft) return 'Review draft'
  if (source === 'knowledge') return 'Choose sources'
  if (source) return source === 'pair' ? 'Add two files' : 'Add files'
  return 'Send now'
}

export function HomeIdeas({ disabled, onSend, onPrepare, hasDraft = false }: {
  disabled?: boolean
  hasDraft?: boolean
  onSend: (prompt: string) => void
  onPrepare: (prompt: string, source?: IdeaSource) => void
}) {
  const [selected, setSelected] = useState<HomeIdea | null>(null)
  const [browse, setBrowse] = useState(false)
  const [search, setSearch] = useState('')
  const choose = (idea: HomeIdea) => {
    const { source, picker } = ideaPlan(idea)
    if (picker || ideaHasBlank(idea) || hasDraft) setSelected(idea)
    else if (source) onPrepare(idea.prompt, source)
    else onSend(idea.prompt)
  }
  const descriptionId = useId()
  const pool = useIdeaPool()
  const [hidden, setHidden] = useState(readIdeasHidden)
  const [ideas, setIdeas] = useState<HomeIdea[]>([])
  // Bumped on every deal so the cards replay their entrance.
  const [round, setRound] = useState(0)

  const deal = (from: HomeIdea[]) => { setIdeas(dealIdeas(ideas.map(idea => idea.id), Math.random, from)); setRound(value => value + 1) }
  const hide = () => { writeIdeasHidden(true); setHidden(true) }
  const show = () => { writeIdeasHidden(false); setHidden(false); if (pool && ideas.length === 0) deal(pool) }

  // The first hand, once the list is known. Nothing is dealt while hidden, so
  // hiding does not use up unseen ideas.
  const dealt = useRef(false)
  useEffect(() => {
    if (!pool || dealt.current) return
    dealt.current = true
    if (!readIdeasHidden()) { setIdeas(dealIdeas([], Math.random, pool)); setRound(value => value + 1) }
  }, [pool])

  // Waiting for the list, or an administrator removed every idea.
  if (!pool || pool.length === 0) return null
  // The first hand is dealt just after the list arrives; no empty heading meanwhile.
  if (!hidden && ideas.length === 0) return null

  if (hidden) {
    return <div className="home-ideas-collapsed">
      <button type="button" className="home-text-action" onClick={show}><Lightbulb size={14} aria-hidden="true" /> Show ideas to try</button>
    </div>
  }

  const visible = browse ? pool.filter(idea =>
    [idea.title, idea.teaser, idea.category].some(text => text.toLowerCase().includes(search.trim().toLowerCase()))
  ) : ideas
  return <section className="home-ideas" aria-label="Ideas to try">
    <div className="home-section-heading">
      <h3>Ideas to try</h3>
      <div className="home-ideas-controls">
        {pool.length > ideas.length && <button type="button" className="home-text-action" aria-expanded={browse} onClick={() => setBrowse(!browse)}>{browse ? 'Show fewer' : `All ${pool.length}`}</button>}
        {!browse && <button type="button" className="home-text-action" onClick={() => deal(pool)} aria-label="Show different ideas"><Shuffle size={14} aria-hidden="true" /> Shuffle</button>}
        <button type="button" className="home-text-action" onClick={hide} aria-label="Hide ideas. You can show them again from the same place.">Hide</button>
      </div>
    </div>
    {browse && <input type="search" className="idea-search" aria-label="Search ideas" placeholder="Search by task or category" value={search} onChange={e => setSearch(e.target.value)} />}
    {!visible.length && <p role="status">No matching ideas. Try another task or category.</p>}
    <div className="home-idea-cards" key={round}>{visible.map((idea, index) => {
      const Icon = CATEGORY_ICONS[idea.category]
      return <button type="button" key={idea.id} data-category={idea.category} style={{ animationDelay: browse ? undefined : `${index * 50}ms` }} aria-label={idea.title} aria-describedby={`${descriptionId}-${index} ${descriptionId}-action-${index}`} disabled={disabled} onClick={() => choose(idea)}>
        <em><Icon size={14} aria-hidden="true" /> {idea.category}</em>
        <strong>{idea.title}</strong>
        <span id={`${descriptionId}-${index}`}>{idea.teaser}</span>
        <b id={`${descriptionId}-action-${index}`}>{actionLabel(idea, hasDraft)} <span aria-hidden="true">→</span></b>
      </button>
    })}</div>
    {selected && <HomeIdeaDialog idea={selected} hasDraft={hasDraft} disabled={disabled} onClose={() => setSelected(null)} onPrepare={onPrepare} />}
  </section>
}
