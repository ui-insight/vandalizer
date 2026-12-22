import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { listProjects } from '../../api/projects'
import { listSearchSets } from '../../api/extractions'
import { listWorkflows } from '../../api/workflows'
import { listVerifiedItems } from '../../api/library'
import { useWorkspace } from '../../contexts/WorkspaceContext'
import { ideaPlan, type HomeIdea, type IdeaPlan, type IdeaSource } from './ideaPool'

interface Props {
  idea: HomeIdea
  hasDraft: boolean
  disabled?: boolean
  onClose: () => void
  onPrepare: (prompt: string, source?: IdeaSource) => void
}

type Picker = NonNullable<IdeaPlan['picker']>
interface Choice { id: string; name: string; detail?: string; kind?: 'workflow' | 'extraction' }

async function choices(picker: Picker, search: string, ideaId?: string): Promise<Choice[]> {
  if (picker === 'project') {
    return (await listProjects()).filter(p => p.title.toLowerCase().includes(search.toLowerCase()))
      .map(p => ({ id: p.uuid, name: p.title, detail: p.description || p.state }))
  }
  if (picker === 'workflow') {
    // Chat's workflow tools take the database id. Extractions use the UUID.
    const page = await listWorkflows({ search, limit: 25 })
    return page.items.map(w => ({ id: w.id, name: w.name, detail: w.description || undefined }))
  }
  if (picker === 'extraction') {
    const sets = (await listSearchSets({ search })).filter(s => !s.set_type || s.set_type === 'extraction')
    // Rank real extractions with fields (and for optimization, those with validation
    // history or pending review) above empty 0-field stubs, keeping stable order within tiers.
    const rank = (s: (typeof sets)[number]) => {
      const hasFields = (s.item_count ?? 0) > 0 ? 1 : 0
      if (ideaId === 'improve-accuracy') {
        const needsReview = s.regression_pending_review ? 4 : 0
        const hasRuns = (s.validation_run_count ?? 0) > 0 ? 2 : 0
        return needsReview + hasRuns + hasFields
      }
      return hasFields
    }
    return [...sets]
      .sort((a, b) => rank(b) - rank(a))
      .map(s => {
        const runs = s.validation_run_count
        const detail = [
          s.item_count != null && `${s.item_count} field${s.item_count === 1 ? '' : 's'}`,
          runs == null ? 'Test history unavailable' : `${runs} validation run${runs === 1 ? '' : 's'}`,
          s.regression_pending_review && 'Needs review',
        ].filter(Boolean).join(' · ')
        return { id: s.uuid, name: s.title, detail }
      })
  }
  // Use the same org-filtered listing and source identifiers as Sample library.
  // Only offer items we can open. Never fill an empty slot with a guessed name.
  const pages = await Promise.all(['search_set', 'workflow'].map(kind =>
    listVerifiedItems({ kind, search, sort: 'adoption', limit: 30 })))
  const tools: Choice[] = []
  for (const page of pages) {
    for (const item of page.items) {
      if (!item.verified || !item.source_uuid || item.regression_pending_review) continue
      if (item.kind !== 'workflow' && !(item.kind === 'search_set' && (!item.set_type || item.set_type === 'extraction'))) continue
      const kind = item.kind === 'workflow' ? 'workflow' : 'extraction'
      tools.push({ id: item.source_uuid, name: item.display_name || item.name, kind,
        detail: item.description || item.usage?.output })
    }
  }
  // Include both kinds when available, and fill all three slots even if
  // the organization only has one kind of sample.
  const workflow = tools.findIndex(tool => tool.kind === 'workflow')
  if (workflow > 1) tools.splice(1, 0, ...tools.splice(workflow, 1))
  return tools.slice(0, 3)
}

function IdeaChoices({ picker, idea, disabled, onClose, onPrepare, hasDraft }: Props & { picker: Picker }) {
  const { openWorkflow, openExtraction, activateProject, sendChatMessage } = useWorkspace()
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 200)
    return () => clearTimeout(timer)
  }, [search])
  const results = useQuery({
    queryKey: ['idea-choices', picker, idea.id, query], queryFn: () => choices(picker, query, idea.id),
    retry: false, gcTime: 0,
  })
  const pick = (choice: Choice) => {
    onClose()
    if (picker === 'catalog') {
      if (choice.kind === 'workflow') openWorkflow(choice.id)
      else openExtraction(choice.id)
    } else if (picker === 'project') {
      activateProject(choice.id, choice.name)
      sendChatMessage(idea.prompt, { draftOnly: true })
    } else {
      onPrepare(`${idea.prompt}\nSelected ${picker}: ${JSON.stringify(choice.name)} (ID: ${choice.id}).`, ideaPlan(idea).source)
    }
  }
  const opens = picker === 'catalog' || picker === 'project'
  const emptyHint = {
    catalog: 'Try another search or browse the Sample library.',
    workflow: 'Try another name or create a workflow in your Library.',
    extraction: 'Try another name or create an extraction in your Library.',
    project: 'Try another name or start a project in Projects.',
  }[picker]
  return <>
    <p>{picker === 'catalog' ? 'Popular samples you can open and inspect before running.'
      : picker === 'project' ? 'Choose a project to add this request to its chat draft.'
      : `Choose ${picker === 'extraction' ? 'an extraction' : 'a workflow'} to ${hasDraft ? 'replace your draft' : 'prepare a request'}. Nothing runs until you send.`}</p>
    <input type="search" aria-label="Search choices" placeholder={picker === 'catalog' ? 'Search sample tools' : `Search by ${picker} name`} value={search} onChange={e => setSearch(e.target.value)} />
    <div className="idea-choices">
      {results.isPending || query !== search.trim() ? <p role="status">Finding matches…</p>
        : results.isError ? <p role="alert">Could not load choices. <button type="button" className="home-text-action" onClick={() => void results.refetch()}>Retry</button></p>
        : !results.data.length ? <p role="status">No matching items available. {emptyHint}</p>
        : results.data.map(choice => <button key={choice.id} type="button" disabled={disabled} onClick={() => pick(choice)}>
          <span className="idea-choice-copy"><strong>{choice.name}</strong>{choice.detail && <small>{choice.detail}</small>}</span>
          <b>{opens ? 'Open' : 'Choose'} {choice.kind ?? picker}</b>
        </button>)}
    </div>
  </>
}

export function HomeIdeaDialog(props: Props) {
  const { idea, hasDraft, disabled, onClose, onPrepare } = props
  const { picker, source } = ideaPlan(idea)
  const title = useId()
  const dialog = useRef<HTMLDialogElement>(null)
  const blanks = [...idea.prompt.matchAll(/\(([^)]+)\)/g)]
  const [values, setValues] = useState<string[]>([])
  const complete = blanks.every((_, i) => values[i]?.trim())
  let index = 0
  const prompt = idea.prompt.replace(/\(([^)]+)\)/g, original => values[index++]?.trim() || original)
  useLayoutEffect(() => {
    const node = dialog.current!
    node.showModal()
    node.querySelector('input')?.focus()
    return () => node.close()
  }, [])
  return <dialog className="idea-dialog" ref={dialog} aria-labelledby={title} onCancel={onClose}>
    <div className="home-section-heading">
      <h3 id={title}>{idea.title}</h3>
      <button type="button" className="home-text-action" onClick={onClose}>Cancel</button>
    </div>
    {picker ? <IdeaChoices {...props} picker={picker} /> :
      <form onSubmit={event => {
        event.preventDefault()
        if (!complete || disabled) return
        onClose()
        onPrepare(prompt, source)
      }}>
        {blanks.map((blank, i) => <label key={blank.index}>
          {blank[1] === 'paste the link' ? 'Public web address' : blank[1][0].toUpperCase() + blank[1].slice(1)}
          <input required type={blank[1] === 'paste the link' ? 'url' : 'text'}
            pattern={blank[1] === 'paste the link' ? 'https?://.+' : undefined}
            placeholder={blank[1] === 'paste the link' ? 'https://…' : undefined}
            value={values[i] ?? ''} onChange={e => { const next = values.slice(); next[i] = e.target.value; setValues(next) }} />
        </label>)}
        <p className="idea-request">{prompt}</p>
        {hasDraft && <p>Your current draft will be replaced. Cancel to keep it.</p>}
        <button type="submit" className="idea-primary" disabled={disabled || !complete}>
          {hasDraft ? 'Replace draft' : source ? 'Continue to sources' : 'Review in chat'}
        </button>
      </form>}
  </dialog>
}
