/**
 * The built-in pool of ideas the chat home deals from, until an administrator
 * edits the list in Admin → Config → Ideas to try. Choosing one sends it, unless
 * it has a blank for the person to fill in, written as text in (parentheses):
 * that one lands in the composer to finish and send.
 */

export const IDEA_CATEGORIES = ['Documents', 'Extract', 'Workflows', 'Knowledge', 'Research', 'Projects', 'Pages', 'Automate', 'Quality', 'Learn'] as const
export type IdeaCategory = (typeof IDEA_CATEGORIES)[number]

export interface HomeIdea {
  id: string
  category: IdeaCategory
  title: string
  teaser: string
  prompt: string
}

/** True when the request has a (blank) the person must fill in before sending. */
export const ideaHasBlank = (idea: HomeIdea) => /\([^)]+\)/.test(idea.prompt)

export const HOME_IDEAS: HomeIdea[] = [
  // Documents
  { id: 'review-solicitation', category: 'Documents', title: 'Review a solicitation', teaser: 'Eligibility, deadlines and materials', prompt: 'Review the solicitation I attach. Identify eligibility, deadlines with time zones, required materials, and submission instructions. Cite the source passages and flag missing or ambiguous information.' },
  { id: 'summarize-award', category: 'Documents', title: 'Summarize an award', teaser: 'Funding, terms and next steps', prompt: 'Summarize the award notice I attach: funding, project period, reporting requirements, restrictions, and next actions. Cite the source passages and distinguish explicit requirements from your interpretation.' },
  { id: 'check-budget', category: 'Documents', title: 'Check a budget', teaser: 'Totals, rates and limits', prompt: 'Review the budget I attach. Check totals, units, rates, and stated limits against the supplied evidence. Show the arithmetic, cite sources, and identify any missing rules or documents needed to finish the review.' },
  { id: 'find-requirements', category: 'Documents', title: 'Find the requirements', teaser: 'Required actions and their sources', prompt: 'Find the requirements in the document I attach. Group required actions and materials, identify responsible parties and deadlines where stated, and cite each source passage. Flag ambiguities and missing information.' },
  { id: 'compare-versions', category: 'Documents', title: 'Compare two versions', teaser: 'What was added, cut or reworded', prompt: 'Compare the two documents I attach and list what changed: added, removed and reworded requirements. Cite the passages on both sides.' },
  { id: 'plain-language', category: 'Documents', title: 'Explain an agreement plainly', teaser: 'What a PI must and must not do', prompt: 'Explain the agreement I attach in plain language for a principal investigator: what they must do, what they cannot do, and what needs sign-off. Cite the clauses.' },
  { id: 'every-date', category: 'Documents', title: 'Pull out every date', teaser: 'Each deadline, who owns it, and where it says so', prompt: 'List every date and deadline in the document I attach, with what is due, who is responsible and the time zone if stated. Cite each one and flag any that are ambiguous.' },
  { id: 'ask-across-files', category: 'Documents', title: 'Ask one question of many files', teaser: 'Which ones mention it, and which are silent', prompt: 'Across the documents I select, which ones address (your topic)? Quote the passage from each and tell me which ones do not mention it.' },
  { id: 'compliance-check', category: 'Documents', title: 'Check a proposal against the rules', teaser: 'Met, not met or unclear, with evidence', prompt: 'Check the proposal I attach against the solicitation\'s formatting and content requirements. List each requirement as met, not met or unclear, with the evidence.' },
  { id: 'unusual-terms', category: 'Documents', title: 'Spot terms worth negotiating', teaser: 'Publication, IP, indemnification, termination', prompt: 'Read the agreement I attach and flag terms a research office would want to negotiate: publication restrictions, intellectual property, indemnification, termination and payment terms. Quote each clause.' },

  // Extract
  { id: 'build-extraction', category: 'Extract', title: 'Turn a document into an extraction', teaser: 'Capture the same fields from every similar file', prompt: 'Create an extraction set from the document I attach: propose the fields worth capturing, show me the values you found, and save it so I can reuse it on similar documents.' },
  { id: 'run-extraction', category: 'Extract', title: 'Run an extraction on a stack of files', teaser: 'One table, a source quote for each value', prompt: 'List my extraction sets, then help me run the right one on the documents I select. Show the results as one table with a source quote for each value.' },
  { id: 'key-personnel', category: 'Extract', title: 'List the key personnel', teaser: 'Names, roles, institutions and effort', prompt: 'From the proposal I attach, extract every named person with their role, institution and percent effort into a table. Cite where each appears.' },
  { id: 'budget-table', category: 'Extract', title: 'Put budget lines in a table', teaser: 'By category and year, with totals checked', prompt: 'Extract the budget lines from the document I attach into a table by category and year, and check that the totals add up.' },
  { id: 'reporting-schedule', category: 'Extract', title: 'Build a reporting schedule', teaser: 'Every report an award asks for', prompt: 'From the award I attach, list each report that is due: type, due date, recipient and how to submit it. Cite the terms.' },
  { id: 'side-by-side', category: 'Extract', title: 'Compare proposals side by side', teaser: 'Sponsor, amount, period, PI, deadline', prompt: 'Compare the documents I select side by side: sponsor, amount requested, project period, principal investigator and deadline. Put them in one table and note anything missing.' },

  // Workflows
  { id: 'recurring-task', category: 'Workflows', title: 'Turn a recurring task into a workflow', teaser: 'Describe it once, reuse it every time', prompt: 'Help me turn a recurring task into a workflow. Ask me what goes in, what should come out and who reviews it, then build it.' },
  { id: 'award-intake', category: 'Workflows', title: 'Build an award intake workflow', teaser: 'Extract terms, check them, draft a setup summary', prompt: 'Build a workflow that takes a new award notice, extracts the key terms, checks them against our requirements and drafts a setup summary for review.' },
  { id: 'explain-workflow', category: 'Workflows', title: 'See what a workflow does', teaser: 'A step-by-step walk through, in plain language', prompt: 'List my workflows and walk me through what one of them does, step by step, in plain language.' },
  { id: 'improve-workflow', category: 'Workflows', title: 'Improve a workflow', teaser: 'Unclear steps, missing checks, places for review', prompt: 'Look at one of my workflows and suggest improvements: unclear steps, missing checks, and places a human review would help. Show me the changes before making them.' },
  { id: 'run-workflow', category: 'Workflows', title: 'Run a workflow and report back', teaser: 'Start it, follow it, summarize the output', prompt: 'Run one of my workflows on the documents I select, tell me when it finishes and summarize the output.' },
  { id: 'approval-step', category: 'Workflows', title: 'Add a review step', teaser: 'Nothing goes out before someone checks it', prompt: 'Add a human approval step to one of my workflows so nothing goes out before someone checks it. Show me where you would put it and why.' },

  // Knowledge
  { id: 'create-kb', category: 'Knowledge', title: 'Build a knowledge base', teaser: 'Ask across a set of documents, with citations', prompt: 'Create a knowledge base from the documents I select so I can ask questions across all of them with citations.' },
  { id: 'kb-from-web', category: 'Knowledge', title: 'Add web guidance to a knowledge base', teaser: 'Make a sponsor\'s page something you can question', prompt: 'Add this sponsor guidance page to a knowledge base so I can ask questions about it: (paste the link)' },
  { id: 'ask-policies', category: 'Knowledge', title: 'Ask your policies a question', teaser: 'Quoted sources, and where they disagree', prompt: 'Using my knowledge bases, what is our policy on (your topic)? Quote the sources and tell me if they disagree.' },
  { id: 'kb-gaps', category: 'Knowledge', title: 'Find the gaps in a knowledge base', teaser: 'What it covers well and what it cannot answer', prompt: 'Look at one of my knowledge bases and tell me what it covers well and which common research administration questions it could not answer.' },
  { id: 'draft-faq', category: 'Knowledge', title: 'Draft an FAQ from your policies', teaser: 'Ten questions a new administrator would ask', prompt: 'Using my knowledge base, draft ten frequently asked questions with answers a new research administrator would need, each with its source.' },

  // Research
  { id: 'find-funding', category: 'Research', title: 'Look for funding opportunities', teaser: 'Sponsor, deadline, award size and a link', prompt: 'Search the web for current funding opportunities on (your topic) and list the sponsor, deadline, award size and a link for each.' },
  { id: 'read-web-page', category: 'Research', title: 'Have a web page read for you', teaser: 'What it asks of applicants', prompt: 'Read this page and summarize what it requires of applicants: (paste the link)' },
  { id: 'guidance-changes', category: 'Research', title: 'Check what changed in sponsor guidance', teaser: 'Recent updates, with links', prompt: 'Search for recent changes to (sponsor)\'s proposal guidance and summarize what is different, with links.' },
  { id: 'indirect-costs', category: 'Research', title: 'Look up an indirect cost policy', teaser: 'The current rule and the page it comes from', prompt: 'Find (sponsor)\'s current policy on indirect costs and cite the page it comes from.' },
  { id: 'document-vs-live-rules', category: 'Research', title: 'Check a document against live rules', teaser: 'Find what has gone out of date', prompt: 'Compare the document I attach with the sponsor\'s current guidance at this link and list anything out of date: (paste the link)' },

  // Projects
  { id: 'start-project', category: 'Projects', title: 'Start a project for a proposal', teaser: 'One place for its documents and deadlines', prompt: 'Create a project for a new proposal, and help me decide which documents belong in it.' },
  { id: 'obligations', category: 'Projects', title: 'Turn an award into obligations', teaser: 'Reports, deadlines and restrictions to track', prompt: 'Read the award in my project and propose the obligations we need to track: reports, deadlines and restrictions, each with its source.' },
  { id: 'award-snapshot', category: 'Projects', title: 'Get an award snapshot', teaser: 'Funding, period, key terms, what is due next', prompt: 'Give me a snapshot of the award in my project: funding, period, key terms and what is due next.' },
  { id: 'needs-attention', category: 'Projects', title: 'See what needs your attention', teaser: 'Everything waiting on you, by urgency', prompt: 'What is waiting on me across my projects? List it by urgency.' },
  { id: 'sort-documents', category: 'Projects', title: 'Sort loose documents into projects', teaser: 'Suggestions first, moves once you agree', prompt: 'Look at my recent documents and suggest which project each belongs in. Move them once I agree.' },
  { id: 'pin-a-tool', category: 'Projects', title: 'Pin a tool to a project', teaser: 'Keep the right extraction or workflow one step away', prompt: 'Pin one of my extractions or workflows to a project, then run it on that project\'s documents and show me the results.' },

  // Pages
  { id: 'status-page', category: 'Pages', title: 'Make a project status page', teaser: 'Key dates, obligations and open items to share', prompt: 'Create a page that summarizes my project: key dates, obligations and open items, laid out to share with the team.' },
  { id: 'checklist-page', category: 'Pages', title: 'Make a submission checklist', teaser: 'A solicitation, turned into a page of boxes to tick', prompt: 'Turn the solicitation I attach into a submission checklist page, grouped by section, with each item\'s source.' },
  { id: 'timeline-page', category: 'Pages', title: 'Draw a timeline of deadlines', teaser: 'Every date in your documents on one page', prompt: 'Create a timeline page of every deadline in the documents I select.' },
  { id: 'comparison-page', category: 'Pages', title: 'Build a comparison page', teaser: 'Documents side by side, differences marked', prompt: 'Create a page comparing the documents I select side by side, with the differences highlighted.' },
  { id: 'pi-briefing', category: 'Pages', title: 'Write a one-page PI briefing', teaser: 'What they must do, by when, and what needs approval', prompt: 'Write a one-page briefing for the principal investigator on the award I attach: what they must do, by when, and what needs approval. Make it a page I can share.' },

  // Automate
  { id: 'folder-automation', category: 'Automate', title: 'Run something when a file arrives', teaser: 'New document in a folder, extraction already done', prompt: 'Set up an automation that runs one of my extractions whenever a new document lands in a folder. Walk me through the options first.' },
  { id: 'save-to-folder', category: 'Automate', title: 'File the results for you', teaser: 'A summary, saved where you choose', prompt: 'Summarize the document I attach and save the summary to a folder I choose.' },
  { id: 'plan-a-job', category: 'Automate', title: 'Hand over a multi-step job', teaser: 'A plan you approve, then worked through in order', prompt: 'I need to (describe the job). Make a plan, show it to me, then work through it step by step.' },

  // Quality
  { id: 'test-cases', category: 'Quality', title: 'Create test cases', teaser: 'Documents where you already know the right answer', prompt: 'Propose test cases for one of my extraction sets from documents where I know the right answers, so we can measure its accuracy.' },
  { id: 'measure-accuracy', category: 'Quality', title: 'Measure an extraction\'s accuracy', teaser: 'Which fields are reliable and which are not', prompt: 'Run validation on one of my extraction sets and explain the score: which fields are reliable and which are not.' },
  { id: 'improve-accuracy', category: 'Quality', title: 'Make an extraction more accurate', teaser: 'See each recommended change before it is applied', prompt: 'Look at the optimization recommendations for one of my extraction sets and explain what each would change before applying anything.' },
  { id: 'untested-tools', category: 'Quality', title: 'Find tools nobody has tested', teaser: 'Which have a quality score and which never did', prompt: 'Which of my extractions and workflows have quality scores, and which have never been tested?' },

  // Learn
  { id: 'which-tool', category: 'Learn', title: 'Learn which tool fits which job', teaser: 'Knowledge bases, extractions and workflows compared', prompt: 'How do knowledge bases, extractions and workflows differ, and when should I use each?' },
  { id: 'browse-library', category: 'Learn', title: 'Browse the library', teaser: 'Three ready-made tools worth trying', prompt: 'Search the library for extractions and workflows built for research administration and recommend three worth trying.' },
  { id: 'list-skills', category: 'Learn', title: 'See what skills chat has', teaser: 'With an example of when each one helps', prompt: 'List the skills you can use and give me one example of when each helps.' },
  { id: 'five-things', category: 'Learn', title: 'Five things to do with one document', teaser: 'Attach anything and pick what looks useful', prompt: 'I will attach one document. Show me five different useful things you can do with it, and let me pick.' },
]

export const IDEAS_PER_VISIT = 4
const SEEN_KEY = 'vandalizer:home:ideas-seen'
const HIDDEN_KEY = 'vandalizer:home:ideas-hidden'

// Storage can be unavailable (private mode, blocked site data). The home then
// still deals a fresh hand each visit; it just cannot avoid repeats.
function readSeen(): string[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(SEEN_KEY) || '[]')
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === 'string') : []
  } catch { return [] }
}

export function readIdeasHidden(): boolean {
  try { return localStorage.getItem(HIDDEN_KEY) === '1' } catch { return false }
}

export function writeIdeasHidden(hidden: boolean) {
  try { if (hidden) localStorage.setItem(HIDDEN_KEY, '1'); else localStorage.removeItem(HIDDEN_KEY) } catch { /* keep the in-page choice */ }
}

function shuffled<T>(items: T[], random: () => number): T[] {
  const out = [...items]
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(random() * (i + 1))
    ;[out[i], out[j]] = [out[j], out[i]]
  }
  return out
}

/**
 * Picks a hand of ideas the person has not been shown yet, from different
 * categories where it can. Once every idea has been shown the pool starts
 * over. `exclude` keeps a shuffle from re-dealing the hand on screen.
 */
export function pickIdeas(seen: string[], random: () => number = Math.random, exclude: string[] = [], count = IDEAS_PER_VISIT, all: HomeIdea[] = HOME_IDEAS): HomeIdea[] {
  const skip = new Set([...seen, ...exclude])
  let pool = all.filter(idea => !skip.has(idea.id))
  if (pool.length < count) pool = all.filter(idea => !exclude.includes(idea.id))
  // A list too short to deal a different hand shows what it has.
  if (pool.length < count) pool = all
  const deck = shuffled(pool, random)
  const hand: HomeIdea[] = []
  for (const idea of deck) {
    if (hand.length === count) break
    if (!hand.some(other => other.category === idea.category)) hand.push(idea)
  }
  for (const idea of deck) {
    if (hand.length === count) break
    if (!hand.includes(idea)) hand.push(idea)
  }
  return hand
}

/** Deals the next hand and remembers it, so later visits show other ideas. */
export function dealIdeas(exclude: string[] = [], random: () => number = Math.random, all: HomeIdea[] = HOME_IDEAS): HomeIdea[] {
  const seen = readSeen()
  const hand = pickIdeas(seen, random, exclude, IDEAS_PER_VISIT, all)
  const unseenBefore = all.filter(idea => !seen.includes(idea.id)).length
  // A hand drawn after the pool ran out starts a new round.
  const next = unseenBefore < hand.length ? hand.map(idea => idea.id) : [...seen, ...hand.map(idea => idea.id)]
  try { localStorage.setItem(SEEN_KEY, JSON.stringify(next)) } catch { /* repeats are acceptable */ }
  return hand
}

/** What the server holds, made safe to deal: an unknown category falls back. */
export function toHomeIdeas(items: { id: string; category: string; title: string; teaser: string; prompt: string }[]): HomeIdea[] {
  return items.map(item => ({
    ...item,
    category: (IDEA_CATEGORIES as readonly string[]).includes(item.category) ? item.category as IdeaCategory : 'Documents',
  }))
}

// The list in use, kept for the session so returning to the home deals at
// once. Undefined until the first answer arrives (and after a test resets it).
let sessionPool: HomeIdea[] | undefined
export const recalledIdeaPool = () => sessionPool
export function rememberIdeaPool(pool: HomeIdea[] | undefined) { sessionPool = pool }
