import { useEffect, useRef, useState } from 'react'
import { FocusTrap } from '../shared/PanelFocusTrap'
import { ChevronLeft, ChevronRight, X } from 'lucide-react'

/**
 * The "What's where" overview: one card per section of the workspace, named
 * exactly as the navigation shows it. `where` says where to find the section;
 * FirstRunTour.test.tsx checks the names against the real navigation.
 */
export const ORIENTATION_STEPS: { title: string; where?: string; body: string }[] = [
  {
    title: "What's where in Vandalizer",
    body: 'Three parts of the screen do most of the work. The dark bar on the left switches between sections: Projects, Chat, Files, Automations and Knowledge. The middle is where you work, with Assistant and Library buttons at the top. Activity, on the right, lists your recent chats and runs (on a small screen it opens from a button at the top). The next cards take these one at a time. Skip whenever you like.',
  },
  {
    title: 'Chat',
    where: 'In the bar on the left. This is where you start.',
    body: 'Chat is where you ask the Assistant a question or give it a task in plain language. Use it when you want an answer, a summary or a draft, or when you are not sure where else to begin. Attach a document when your question is about one, then open the source references in the answer to check it against the original.',
  },
  {
    title: 'Library',
    where: 'The Library button, beside Assistant at the top of the work area.',
    body: 'The Library holds reusable tools: Workflows, Extractions, Skills and Formatters. Use it when you do the same task more than once, such as pulling the same details out of every proposal. Mine and Team show what you and your team have saved. Sample library shows starting points shared with everyone.',
  },
  {
    title: 'Files',
    where: 'In the bar on the left.',
    body: 'Files holds the documents you upload, in folders. Use it to add, organize and open documents, and to select the ones a Library tool should run on. Its Documents tab is your uploads. Pages holds finished work you saved to revisit or share. Templates holds Page designs you want to use again.',
  },
  {
    title: 'Projects',
    where: 'At the top of the bar on the left.',
    body: 'A project keeps everything for one piece of work together: its files, a knowledge base, and the workflows, extractions and automations that act on them. Use one when a proposal, award or review involves many documents or more than one person. While a project is open, Chat, Files and the other sections work inside that project.',
  },
  {
    title: 'Automations',
    where: 'In the bar on the left.',
    body: 'An automation runs a workflow or extraction for you, for example when new files arrive in a folder or on a schedule, and puts the results where you asked. Use it once a tool works well when you run it by hand and you no longer want to start it yourself.',
  },
  {
    title: 'Knowledge',
    where: 'In the bar on the left.',
    body: 'Knowledge holds knowledge bases: sets of documents and web pages the Assistant can search and quote from. Use one for reference material you ask about again and again, such as policies or sponsor guidance. Choose a knowledge base in Chat and answers come with references back to the source.',
  },
  {
    title: 'Activity',
    where: 'The panel on the right.',
    body: 'Activity lists your recent chats and runs, with their status. Use it to pick up an earlier conversation, see whether a run has finished, or start a New chat. The certification course opens from the button at the bottom of this panel.',
  },
  {
    title: 'Come back any time',
    body: "This overview stays under What's where, at the bottom of the bar on the left. Support, at the top right, is where to ask for help. The certification course is a guided, hands-on way to learn each section when you are ready.",
  },
]
const STEPS = ORIENTATION_STEPS

/** Opened only when asked for (an offer, the navigation bar, the home link). Never opens by itself. */
export function FirstRunTour({ onDismiss }: { onDismiss: () => void }) {
  const [step, setStep] = useState(0)
  const headingRef = useRef<HTMLHeadingElement>(null)
  const contentRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    headingRef.current?.focus({ preventScroll: true })
    contentRef.current?.scrollTo?.(0, 0)
  }, [step])
  const current = STEPS[step]
  return (
    <div className="fixed inset-0 z-[9500] flex items-center justify-center bg-black/50 p-4">
      <FocusTrap focusTrapOptions={{ initialFocus: '#first-run-tour-title', escapeDeactivates: false, tabbableOptions: { displayCheck: 'none' } }}>
        <div role="dialog" aria-modal="true" aria-labelledby="first-run-tour-title" aria-describedby="first-run-tour-body"
          className="flex max-h-[calc(100dvh-32px)] w-full max-w-md flex-col overflow-hidden rounded-xl border border-gray-200 bg-white text-gray-900 shadow-xl"
          onKeyDown={event => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); onDismiss() } }}>
          <div className="flex shrink-0 items-center justify-between gap-3 border-b border-gray-200 px-4 py-3">
            <span className="text-sm font-semibold">What&apos;s where · {step + 1} of {STEPS.length}</span>
            <button type="button" onClick={onDismiss} aria-label="Dismiss tour" className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-gray-600 hover:bg-gray-100"><X className="h-5 w-5" /></button>
          </div>
          <div ref={contentRef} className="min-h-0 overflow-y-auto p-5">
            <h2 ref={headingRef} tabIndex={-1} id="first-run-tour-title" className="mb-3 text-xl font-semibold">{current.title}</h2>
            <div id="first-run-tour-body">
              {current.where && <p className="mb-2 text-sm font-medium text-gray-900">{current.where}</p>}
              <p className="text-sm leading-relaxed text-gray-700">{current.body}</p>
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-gray-200 p-4">
            <button type="button" onClick={onDismiss} className="min-h-9 rounded-md px-2 text-sm text-gray-700 hover:bg-gray-100">Skip tour</button>
            <div className="flex gap-2">
              {step > 0 && <button type="button" onClick={() => setStep(value => value - 1)} className="inline-flex min-h-9 items-center gap-1 rounded-md border border-gray-300 px-3 text-sm hover:bg-gray-100"><ChevronLeft className="h-4 w-4" />Back</button>}
              <button type="button" onClick={() => step === STEPS.length - 1 ? onDismiss() : setStep(value => value + 1)} className="inline-flex min-h-9 items-center gap-1 rounded-md bg-highlight px-3 text-sm font-semibold text-highlight-text hover:bg-highlight-hover">
                {step === STEPS.length - 1 ? 'Get started' : <>Next<ChevronRight className="h-4 w-4" /></>}
              </button>
            </div>
          </div>
        </div>
      </FocusTrap>
    </div>
  )
}
