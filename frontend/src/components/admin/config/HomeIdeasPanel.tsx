import { useCallback, useEffect, useRef, useState } from 'react'
import { Lightbulb, Pencil, Plus, Trash2 } from 'lucide-react'
import { getHomeIdeas, updateHomeIdeas } from '../../../api/config'
import { HOME_IDEAS, IDEA_CATEGORIES, IDEAS_PER_VISIT, ideaHasBlank, rememberIdeaPool, toHomeIdeas, type HomeIdea } from '../../chat/ideaPool'
import { useConfirm } from '../../shared/useConfirm'
import { useConfigDraft } from './configDrafts'
import { hintStyle, inputStyle, labelStyle, sectionBodyStyle, sectionHeaderStyle, sectionStyle } from './styles'

const TITLE_MAX = 60
const TEASER_MAX = 80
const PROMPT_MAX = 2000

const buttonStyle = {
  display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 12px', borderRadius: 'var(--ui-radius, 12px)',
  border: '1px solid #d1d5db', background: '#fff', color: '#374151', fontSize: 13, fontWeight: 500, cursor: 'pointer',
} as const
const primaryStyle = { ...buttonStyle, border: 'none', background: '#111827', color: '#fff', fontWeight: 600, padding: '8px 20px' } as const

const newId = () => `idea-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`
const problemWith = (idea: HomeIdea) => (!idea.title.trim() ? 'needs a title' : !idea.prompt.trim() ? 'needs a prompt' : null)

/**
 * The "Ideas to try" cards on the chat home: each has a title and the prompt
 * it sends. Until the list is saved here the home deals from the built-in
 * ideas, which this panel starts from.
 */
export function HomeIdeasPanel() {
  const confirm = useConfirm()
  const [ideas, setIdeas] = useState<HomeIdea[] | null>(null)
  // True once an administrator's list is stored; false while built-in.
  const [customized, setCustomized] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const savePending = useRef(false)
  const draft = useConfigDraft('Ideas to try', ideas, ideas !== null)
  // The stored list (trimmed by the save) replaces the draft; it becomes the
  // saved baseline on the render that shows it.
  const markStored = useRef(false)
  useEffect(() => {
    if (!markStored.current) return
    markStored.current = false
    draft.markSaved()
  })

  const load = useCallback(() => {
    setLoadError(null)
    getHomeIdeas()
      .then(result => { setIdeas(result.ideas ? toHomeIdeas(result.ideas) : HOME_IDEAS); setCustomized(result.ideas !== null) })
      .catch(e => setLoadError(e instanceof Error ? e.message : 'The ideas could not be loaded.'))
  }, [])
  useEffect(() => { load() }, [load])

  const header = <div style={sectionHeaderStyle}><Lightbulb size={18} color="#6b7280" /> Ideas to try</div>
  if (loadError) return <div id="cfg-ideas" style={sectionStyle}>{header}<p role="alert" style={sectionBodyStyle}>{loadError} Ideas cannot be edited until the saved list loads. <button onClick={load} style={{ textDecoration: 'underline' }}>Retry ideas</button></p></div>
  if (ideas === null) return <div id="cfg-ideas" style={sectionStyle}>{header}<p role="status" style={sectionBodyStyle}>Loading ideas…</p></div>

  const change = (id: string, patch: Partial<HomeIdea>) => { setSaved(false); setIdeas(list => list!.map(idea => (idea.id === id ? { ...idea, ...patch } : idea))) }
  const add = () => {
    const idea: HomeIdea = { id: newId(), category: 'Documents', title: '', teaser: '', prompt: '' }
    setSaved(false)
    setIdeas(list => [idea, ...list!])
    setEditingId(idea.id)
  }
  const remove = (id: string) => { setSaved(false); setIdeas(list => list!.filter(idea => idea.id !== id)); if (editingId === id) setEditingId(null) }

  const save = async () => {
    if (savePending.current) return
    const invalid = ideas.find(problemWith)
    if (invalid) {
      setError(`"${invalid.title.trim() || 'The new idea'}" ${problemWith(invalid)}. Finish or delete it before saving.`)
      setEditingId(invalid.id)
      return
    }
    savePending.current = true
    setSaving(true)
    setError(null)
    try {
      const result = await updateHomeIdeas(ideas.map(idea => ({ ...idea, title: idea.title.trim(), teaser: idea.teaser.trim(), prompt: idea.prompt.trim() })))
      const stored = toHomeIdeas(result.ideas ?? [])
      setIdeas(stored)
      rememberIdeaPool(stored)
      setCustomized(true)
      markStored.current = true
      setSaved(true)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The ideas could not be saved.')
    } finally { savePending.current = false; setSaving(false) }
  }
  const restore = async () => {
    if (savePending.current) return
    if (!await confirm({
      title: 'Restore the built-in ideas?',
      message: `This replaces your list with the ${HOME_IDEAS.length} built-in ideas. Ideas you added or changed are removed.`,
      confirmLabel: 'Restore built-in ideas', cancelLabel: 'Keep my list', destructive: true,
    })) return
    savePending.current = true
    setSaving(true)
    setError(null)
    try {
      await updateHomeIdeas(null)
      setIdeas(HOME_IDEAS)
      rememberIdeaPool(HOME_IDEAS)
      setCustomized(false)
      setEditingId(null)
      markStored.current = true
      setSaved(true)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The built-in ideas could not be restored.')
    } finally { savePending.current = false; setSaving(false) }
  }

  return (
    <div id="cfg-ideas" style={sectionStyle}>
      <div style={sectionHeaderStyle}>
        <Lightbulb size={18} color="#6b7280" /> Ideas to try
        <span style={{ fontSize: 12, fontWeight: 400, color: '#4b5563' }}>{ideas.length} {ideas.length === 1 ? 'idea' : 'ideas'} · {customized ? 'your list' : 'built-in list'}</span>
        <div style={{ flex: 1 }} />
        <button type="button" onClick={add} disabled={saving} style={buttonStyle}><Plus size={14} aria-hidden="true" /> Add idea</button>
      </div>
      <div style={{ ...sectionBodyStyle, display: 'flex', flexDirection: 'column', gap: 14 }}>
        <p style={{ ...hintStyle, marginTop: 0 }}>
          The chat home shows {IDEAS_PER_VISIT} of these on each visit. Each card shows whether it sends now, asks for details or needs a source.
          A prompt with a blank in (parentheses), such as (your topic), asks for the missing detail before preparing a draft.
          {ideas.length === 0 && ' With no ideas, the section is not shown on the home.'}
        </p>
        {/* Locked while a save is in flight: the stored list replaces the draft. */}
        <fieldset disabled={saving} style={{ border: 'none', margin: 0, padding: 0, minWidth: 0 }}>
        <ul aria-label="Ideas" style={{ listStyle: 'none', margin: 0, padding: 0, display: 'flex', flexDirection: 'column', gap: 8 }}>
          {ideas.map(idea => {
            const name = idea.title.trim() || 'new idea'
            const editing = editingId === idea.id
            return <li key={idea.id} style={{ border: '1px solid #e5e7eb', borderRadius: 'var(--ui-radius, 12px)', padding: '12px 14px' }}>
              {editing ? <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div>
                  <label htmlFor={`idea-title-${idea.id}`} style={labelStyle}>Title</label>
                  <input id={`idea-title-${idea.id}`} autoFocus={!idea.title} value={idea.title} maxLength={TITLE_MAX} onChange={e => change(idea.id, { title: e.target.value })} style={inputStyle} />
                </div>
                <div>
                  <label htmlFor={`idea-prompt-${idea.id}`} style={labelStyle}>Prompt</label>
                  <textarea id={`idea-prompt-${idea.id}`} rows={4} value={idea.prompt} maxLength={PROMPT_MAX} onChange={e => change(idea.id, { prompt: e.target.value })} style={{ ...inputStyle, resize: 'vertical', fontFamily: 'inherit' }} />
                  {ideaHasBlank(idea) && <p style={hintStyle}>This prompt has a blank, so it goes to the message box after the user fills it in.</p>}
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12 }}>
                  <div style={{ flex: '2 1 260px', minWidth: 0 }}>
                    <label htmlFor={`idea-teaser-${idea.id}`} style={labelStyle}>Line under the title (optional)</label>
                    <input id={`idea-teaser-${idea.id}`} value={idea.teaser} maxLength={TEASER_MAX} onChange={e => change(idea.id, { teaser: e.target.value })} style={inputStyle} />
                  </div>
                  <div style={{ flex: '1 1 160px', minWidth: 0 }}>
                    <label htmlFor={`idea-category-${idea.id}`} style={labelStyle}>Label and icon</label>
                    <select id={`idea-category-${idea.id}`} value={idea.category} onChange={e => change(idea.id, { category: e.target.value as HomeIdea['category'] })} style={inputStyle}>
                      {IDEA_CATEGORIES.map(category => <option key={category} value={category}>{category}</option>)}
                    </select>
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button type="button" onClick={() => setEditingId(null)} style={buttonStyle}>Done</button>
                  <button type="button" onClick={() => remove(idea.id)} aria-label={`Delete idea: ${name}`} style={{ ...buttonStyle, color: '#991b1b' }}><Trash2 size={14} aria-hidden="true" /> Delete</button>
                </div>
              </div> : <div style={{ display: 'flex', alignItems: 'flex-start', gap: 12 }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 14, fontWeight: 600, color: '#111827' }}>{idea.title || <em style={{ fontWeight: 400, color: '#991b1b' }}>Untitled idea</em>}</div>
                  <p style={{ margin: '4px 0 0', fontSize: 13, color: '#4b5563', lineHeight: 1.5 }}>{idea.prompt || <em style={{ color: '#991b1b' }}>No prompt yet</em>}</p>
                </div>
                <button type="button" onClick={() => setEditingId(idea.id)} aria-label={`Edit idea: ${name}`} style={buttonStyle}><Pencil size={14} aria-hidden="true" /> Edit</button>
                <button type="button" onClick={() => remove(idea.id)} aria-label={`Delete idea: ${name}`} style={{ ...buttonStyle, color: '#991b1b' }}><Trash2 size={14} aria-hidden="true" /> Delete</button>
              </div>}
            </li>
          })}
        </ul>
        </fieldset>
        {error && <p role="alert" style={{ margin: 0, fontSize: 13, color: '#991b1b' }}>{error}</p>}
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
          <button type="button" onClick={() => void save()} disabled={saving} style={{ ...primaryStyle, opacity: saving ? 0.6 : 1 }}>{saving ? 'Saving...' : 'Save Ideas'}</button>
          {customized && <button type="button" onClick={() => void restore()} disabled={saving} style={buttonStyle}>Restore built-in ideas</button>}
          {saved && !draft.dirty && <span role="status" aria-live="polite" style={{ fontSize: 13, color: '#15803d' }}>Saved!</span>}
          {draft.dirty && <span style={{ fontSize: 13, color: '#92400e' }}>Unsaved changes. Use Save Ideas.</span>}
        </div>
      </div>
    </div>
  )
}
