import { useId, useState } from 'react'
import {
  BookOpen, FileSearch, FolderKanban, Gauge, Globe, GraduationCap, LayoutTemplate, Lightbulb, Shuffle, Table2, Workflow, Zap,
  type LucideIcon,
} from 'lucide-react'
import { dealIdeas, ideaHasBlank, readIdeasHidden, writeIdeasHidden, type HomeIdea, type IdeaCategory } from './ideaPool'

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

/**
 * A few ideas for what to ask, different on every visit. Choosing one sends
 * it right away, so something visibly happens even when the composer is
 * scrolled out of view. An idea with a blank to fill in goes to the composer
 * instead. The section can be hidden, and stays hidden on this browser until
 * shown.
 */
export function HomeIdeas({ disabled, onSend, onPrepare }: {
  disabled?: boolean
  onSend: (prompt: string) => void
  /** Puts a request that still needs a detail in the composer to finish. */
  onPrepare: (prompt: string) => void
}) {
  const descriptionId = useId()
  const [hidden, setHidden] = useState(readIdeasHidden)
  // Nothing is dealt while hidden, so hiding does not use up unseen ideas.
  const [ideas, setIdeas] = useState<HomeIdea[]>(() => (readIdeasHidden() ? [] : dealIdeas()))
  // Bumped on every deal so the cards replay their entrance.
  const [round, setRound] = useState(0)

  const deal = () => { setIdeas(dealIdeas(ideas.map(idea => idea.id))); setRound(value => value + 1) }
  const hide = () => { writeIdeasHidden(true); setHidden(true) }
  const show = () => { writeIdeasHidden(false); setHidden(false); if (ideas.length === 0) deal() }

  if (hidden) {
    return <div className="home-ideas-collapsed">
      <button type="button" className="home-text-action" onClick={show}><Lightbulb size={14} aria-hidden="true" /> Show ideas to try</button>
    </div>
  }

  return <section className="home-ideas" aria-label="Ideas to try">
    <div className="home-section-heading">
      <h3>Ideas to try <span>New each visit</span></h3>
      <div className="home-ideas-controls">
        <button type="button" className="home-text-action" onClick={deal} aria-label="Show different ideas"><Shuffle size={14} aria-hidden="true" /> Shuffle</button>
        <button type="button" className="home-text-action" onClick={hide} aria-label="Hide ideas. You can show them again from the same place.">Hide</button>
      </div>
    </div>
    <div className="home-idea-cards" key={round}>{ideas.map((idea, index) => {
      const Icon = CATEGORY_ICONS[idea.category]
      return <button type="button" key={idea.id} data-category={idea.category} style={{ animationDelay: `${index * 50}ms` }} aria-label={idea.title} aria-describedby={`${descriptionId}-${index}`} disabled={disabled} onClick={() => (ideaHasBlank(idea) ? onPrepare : onSend)(idea.prompt)}>
        <em><Icon size={14} aria-hidden="true" /> {idea.category}</em>
        <strong>{idea.title}</strong>
        <span id={`${descriptionId}-${index}`}>{idea.teaser}</span>
      </button>
    })}</div>
  </section>
}
