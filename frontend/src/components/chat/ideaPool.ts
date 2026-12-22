/** Built-in ideas, used until an administrator saves a custom list. */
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
  { id: 'summarize-award', category: 'Documents', title: 'Summarize an award', teaser: 'Funding, terms and next steps', prompt: 'Summarize the award notice I attach: funding, project period, reporting requirements, restrictions, and next actions. Lead with the award ceiling, amount obligated and next report. Cite the source passages and distinguish explicit requirements from your interpretation.' },
  { id: 'check-budget', category: 'Documents', title: 'Check a budget', teaser: 'Totals, rates and limits', prompt: 'Review the budget I attach. Check totals, units, rates, and stated limits against the supplied evidence. Show the arithmetic, cite sources, and identify any missing rules or documents needed to finish the review. Lead with any discrepancy and corrected total. Show a compact table of arithmetic, findings and source lines. Explain any uncomputed step that could affect the result.' },
  { id: 'find-requirements', category: 'Documents', title: 'Find the requirements', teaser: 'Required actions and their sources', prompt: 'Find the requirements in the document I attach. Group required actions and materials, identify responsible parties and deadlines where stated, and cite each source passage. Flag ambiguities and missing information. Separate recommendations from requirements. Keep relative deadlines tied to the actual trigger.' },
  { id: 'compare-versions', category: 'Documents', title: 'Compare two versions', teaser: 'What was added, cut or reworded', prompt: 'Compare the two documents I attach and list what changed: added, removed and reworded requirements. Cite the passages on both sides. Ask which version is newer if the order is unclear. Use a compact before-and-after table and call out changed dates or amounts first.' },
  { id: 'plain-language', category: 'Documents', title: 'Explain an agreement plainly', teaser: 'What a PI must and must not do', prompt: 'Explain the agreement I attach in plain language for a principal investigator: what they must do, what they cannot do, and what needs sign-off. Cite the clauses. Keep timing and approval language exact, including any qualifiers.' },
  { id: 'every-date', category: 'Documents', title: 'Pull out every date', teaser: 'Each deadline, who owns it, and where it says so', prompt: 'List every date and deadline in the document I attach, with what is due, who is responsible and the time zone if stated. Cite each one and flag any that are ambiguous. Separate active deadlines, reference dates and superseded terms.' },
  { id: 'ask-across-files', category: 'Documents', title: 'Ask one question of many files', teaser: 'Which ones mention it, and which are silent', prompt: 'Across the documents I select, which ones address (your topic)? Quote the passage from each and tell me which ones do not mention it.' },
  { id: 'compliance-check', category: 'Documents', title: 'Check a proposal against the rules', teaser: 'Met, not met or unclear, with evidence', prompt: 'Check the proposal I attach against the solicitation\'s formatting and content requirements. List each requirement as met, not met or unclear, with the evidence. Lead with counts of unmet and unclear requirements, then show the evidence table.' },
  { id: 'unusual-terms', category: 'Documents', title: 'Spot terms worth negotiating', teaser: 'Publication, IP, indemnification, termination', prompt: 'Read the agreement I attach and flag terms a research office would want to negotiate: publication restrictions, intellectual property, indemnification, termination and payment terms. Quote each clause. Put the most consequential issues first and keep suggested edits separate from the quotes.' },

  // Extract
  { id: 'build-extraction', category: 'Extract', title: 'Turn a document into an extraction', teaser: 'Capture the same fields from every similar file', prompt: 'From the attached document, propose a reusable extraction set. First reply with a table of proposed fields, extracted values and supporting passages, and wait for my confirmation before calling the extraction builder. If no source is readable, ask for it and stop. Never substitute a Markdown file or save a placeholder.' },
  { id: 'run-extraction', category: 'Extract', title: 'Run an extraction on a stack of files', teaser: 'One table, a source quote for each value', prompt: 'Recommend up to three suitable extraction sets for the selected files, with their test coverage. Wait for my choice before running. Report document, field, value and source quote in one table.' },
  { id: 'key-personnel', category: 'Extract', title: 'List the key personnel', teaser: 'Names, roles, institutions and effort', prompt: 'From the proposal I attach, extract every named person with their role, institution and percent effort into a table. Cite where each appears. Merge repeated mentions. Keep missing effort unknown, even for unpaid roles.' },
  { id: 'budget-table', category: 'Extract', title: 'Put budget lines in a table', teaser: 'By category and year, with totals checked', prompt: 'Extract the budget lines from the document I attach into a table by category and year, and check that the totals add up. Highlight the first discrepancy, then reconcile category, year and grand totals.' },
  { id: 'reporting-schedule', category: 'Extract', title: 'Build a reporting schedule', teaser: 'Every report an award asks for', prompt: 'From the award I attach, list each report that is due: type, due date, recipient and how to submit it. Cite the terms. Show the original timing rule and a separately labeled calculated date when the trigger is known.' },
  { id: 'side-by-side', category: 'Extract', title: 'Compare proposals side by side', teaser: 'Sponsor, amount, period, PI, deadline', prompt: 'Compare the documents I select side by side: sponsor, amount requested, project period, principal investigator and deadline. Put them in one table and note anything missing.' },

  // Workflows
  { id: 'recurring-task', category: 'Workflows', title: 'Turn a recurring task into a workflow', teaser: 'Describe it once, reuse it every time', prompt: 'Help me turn a recurring task into a workflow. Ask me what goes in, what should come out and who reviews it, then build it.' },
  { id: 'award-intake', category: 'Workflows', title: 'Build an award intake workflow', teaser: 'Extract terms, check them, draft a setup summary', prompt: 'Build a workflow that takes a new award notice, extracts the key terms, checks them against our requirements and drafts a setup summary for review. Ask which sponsor and institutional rules apply before proposing the workflow. Identify any missing sources. Use short step names and show the proposed review point.' },
  { id: 'explain-workflow', category: 'Workflows', title: 'See what a workflow does', teaser: 'A step-by-step walk through, in plain language', prompt: 'Explain the chosen workflow in plain language. Lead with its input and result, walk through each step, and flag what it cannot verify.' },
  { id: 'improve-workflow', category: 'Workflows', title: 'Improve a workflow', teaser: 'Unclear steps, missing checks, places for review', prompt: 'Review the chosen workflow for unclear steps, missing checks and places a human review would help. Show a concise before-and-after comparison and wait for my decision.' },
  { id: 'run-workflow', category: 'Workflows', title: 'Run a workflow and report back', teaser: 'Start it, follow it, summarize the output', prompt: 'Check the chosen workflow and selected files for missing inputs before running. If anything is missing, ask me first. Otherwise show the proposed run for approval, follow its progress and summarize the results.' },
  { id: 'approval-step', category: 'Workflows', title: 'Add a review step', teaser: 'Nothing goes out before someone checks it', prompt: 'Show where you would insert a human approval step in the chosen workflow before anything goes out. Explain why, show the updated step order and wait for my approval.' },

  // Knowledge
  { id: 'create-kb', category: 'Knowledge', title: 'Build a knowledge base', teaser: 'Ask across a set of documents, with citations', prompt: 'Show the selected documents and suggest a knowledge base name. Confirm the file list with me before creating anything. After indexing, show which sources are ready for cited questions.' },
  { id: 'kb-from-web', category: 'Knowledge', title: 'Add web guidance to a knowledge base', teaser: 'Make a sponsor\'s page something you can question', prompt: 'I want to add this guidance to a knowledge base: (paste the link). List my writable destinations and let me choose an existing or new one. Do not create a base or add the link before I choose.' },
  { id: 'ask-policies', category: 'Knowledge', title: 'Ask your policies a question', teaser: 'Quoted sources, and where they disagree', prompt: 'Using my knowledge bases, what is our policy on (your topic)? Quote the sources and tell me if they disagree. Lead with any gaps in institutional coverage. Distinguish local rules from sponsor rules, keep quotations brief and stay concise.' },
  { id: 'kb-gaps', category: 'Knowledge', title: 'Find the gaps in a knowledge base', teaser: 'What it covers well and what it cannot answer', prompt: 'Assess the attached knowledge base. Give a concise list of topics covered and gaps, with representative questions, a brief finding in every table row, short source citations and a clear distinction between missing evidence and an absent rule.' },
  { id: 'draft-faq', category: 'Knowledge', title: 'Draft an FAQ from your policies', teaser: 'Ten questions a new administrator would ask', prompt: 'Use the attached knowledge base to draft ten numbered FAQs for a new research administrator. Give each a short practical answer and a compact source reference. Identify any answer the sources cannot support.' },

  // Research
  { id: 'find-funding', category: 'Research', title: 'Look for funding opportunities', teaser: 'Sponsor, deadline, award size and a link', prompt: 'Find up to three current funding opportunities for (your topic). Prioritize official listings. Return a short table with sponsor, deadline, award size and link. Mark unverified fields in their cells. After three searches and up to three page reads, return what you have and offer to search further.' },
  { id: 'read-web-page', category: 'Research', title: 'Have a web page read for you', teaser: 'What it asks of applicants', prompt: 'Read this page and summarize what it requires of applicants: (paste the link). Start with what you could verify on the page. Keep the summary concise, group required actions, dates and exceptions using clean bullet lists, and disclose any partial read.' },
  { id: 'guidance-changes', category: 'Research', title: 'Check what changed in sponsor guidance', teaser: 'Recent updates, with links', prompt: 'Search for recent changes to (sponsor)\'s proposal guidance and summarize what is different, with links. Lead with a short table of effective dates, changes and actions. Distinguish proposed guidance from effective rules.' },
  { id: 'indirect-costs', category: 'Research', title: 'Look up an indirect cost policy', teaser: 'The current rule and the page it comes from', prompt: 'Find (sponsor)\'s current policy on indirect costs and cite the page it comes from. Lead with the applicable rule and exceptions. Identify the effective version and flag anything not verified on an official page.' },
  { id: 'document-vs-live-rules', category: 'Research', title: 'Check a document against live rules', teaser: 'Find what has gone out of date', prompt: 'Compare the document I attach with the sponsor\'s current guidance at this link and list anything out of date: (paste the link).' },

  // Projects
  { id: 'start-project', category: 'Projects', title: 'Start a project for a proposal', teaser: 'One place for its documents and deadlines', prompt: 'Help me organize a new proposal project named (project name). Name every relevant file you find in your reply and show a preview before creating the project or moving anything.' },
  { id: 'obligations', category: 'Projects', title: 'Turn an award into obligations', teaser: 'Reports, deadlines and restrictions to track', prompt: 'Read the award in my project and propose the obligations we need to track: reports, deadlines and restrictions, each with its source. Check source access first. If access fails, name the unreadable files and tell me how to supply a copy. Never infer obligations from a filename.' },
  { id: 'award-snapshot', category: 'Projects', title: 'Get an award snapshot', teaser: 'Funding, period, key terms, what is due next', prompt: 'Give me a snapshot of the award in my project: funding, period, key terms and what is due next. If the snapshot is missing, give just the Build snapshot step and any missing prerequisites. Distinguish an empty inbox from verified absence of obligations.' },
  { id: 'needs-attention', category: 'Projects', title: 'See what needs your attention', teaser: 'Everything waiting on you, by urgency', prompt: 'What is waiting on me across my projects? List it by urgency.' },
  { id: 'sort-documents', category: 'Projects', title: 'Sort loose documents into projects', teaser: 'Suggestions first, moves once you agree', prompt: 'Look at my recent documents and suggest which project each belongs in. Move them once I agree. Show the grouped suggestions directly in your reply rather than collapsing them under Show details, clearly separating existing and proposed projects, and ask me which moves to approve.' },
  { id: 'pin-a-tool', category: 'Projects', title: 'Pin a tool to a project', teaser: 'Keep the right extraction or workflow one step away', prompt: 'For the open project, suggest a suitable extraction or workflow. Show its test coverage and which project files it would use. Wait for me to choose before pinning. Ask for separate approval before running it.' },

  // Pages
  { id: 'status-page', category: 'Pages', title: 'Make a project status page', teaser: 'Key dates, obligations and open items to share', prompt: 'Create a page that summarizes my project: key dates, obligations and open items, laid out to share with the team.' },
  { id: 'checklist-page', category: 'Pages', title: 'Make a submission checklist', teaser: 'A solicitation, turned into a page of boxes to tick', prompt: 'Turn the solicitation I attach into a submission checklist page, grouped by section, with each item\'s source. Use a real, labeled checkbox for each item, separate optional items and state that ticks are temporary.' },
  { id: 'timeline-page', category: 'Pages', title: 'Draw a timeline of deadlines', teaser: 'Every date in your documents on one page', prompt: 'Create a timeline page of every deadline in the documents I select. Keep undated actions separate. Show derived dates alongside the source timing rules when the trigger is known.' },
  { id: 'comparison-page', category: 'Pages', title: 'Build a comparison page', teaser: 'Documents side by side, differences marked', prompt: 'Create a page comparing the documents I select side by side, with the differences highlighted.' },
  { id: 'pi-briefing', category: 'Pages', title: 'Write a one-page PI briefing', teaser: 'What they must do, by when, and what needs approval', prompt: 'Write a one-page briefing for the principal investigator on the award I attach: what they must do, by when, and what needs approval. Make it a page I can share. Give every action its own clause reference, owner and deadline.' },

  // Automate
  { id: 'folder-automation', category: 'Automate', title: 'Run something when a file arrives', teaser: 'New document in a folder, extraction already done', prompt: 'Set up an automation that runs one of my extractions whenever a new document lands in a folder. Walk me through the options first. Start with the extraction, watched folder and suggested defaults. Ask before creating anything, and keep it paused until I approve activation.' },
  { id: 'save-to-folder', category: 'Automate', title: 'File the results for you', teaser: 'A summary, saved where you choose', prompt: 'Summarize the attached document. Show the summary and suggested filename. Ask for a destination folder and wait for my approval before saving.' },
  { id: 'plan-a-job', category: 'Automate', title: 'Hand over a multi-step job', teaser: 'Review a plan before any work starts', prompt: 'I need to (describe the job). Show a short numbered plan only. Stop and wait for my approval before carrying out any step.' },

  // Quality
  { id: 'test-cases', category: 'Quality', title: 'Create test cases', teaser: 'Documents where you already know the right answer', prompt: 'Suggest up to three known-answer documents for testing the chosen extraction set. Explain the match and ask me which to verify before creating test cases.' },
  { id: 'measure-accuracy', category: 'Quality', title: 'Measure an extraction\'s accuracy', teaser: 'Which fields are reliable and which are not', prompt: 'Show the selected extraction’s test coverage and total planned runs before asking to validate. If there are no cases, explain how to add one. After validation, identify reliable and unreliable fields.' },
  { id: 'improve-accuracy', category: 'Quality', title: 'Make an extraction more accurate', teaser: 'See each recommended change before it is applied', prompt: 'Explain pending optimization recommendations for the chosen extraction set only, with evidence for each change. If there are none, suggest a next test. Do not change anything.' },
  { id: 'untested-tools', category: 'Quality', title: 'Find tools nobody has tested', teaser: 'Which have a quality score and which never did', prompt: 'Which of my extractions and workflows have quality scores, and which have never been tested? Start with counts and any listing limits. Show test case count and last run per tool where available. Mark unknowns and offer another page for longer lists. Separate scores without recorded test cases from measured evaluations. Only call something untested if its history supports that.' },

  // Learn
  { id: 'which-tool', category: 'Learn', title: 'Learn which tool fits which job', teaser: 'Knowledge bases, extractions and workflows compared', prompt: 'How do knowledge bases, extractions and workflows differ, and when should I use each?' },
  { id: 'browse-library', category: 'Learn', title: 'Browse the library', teaser: 'Open up to three sample tools', prompt: 'Show up to three examples from the Sample library with their purpose and an option to open each one.' },
  { id: 'list-skills', category: 'Learn', title: 'See what skills chat has', teaser: 'With an example of when each one helps', prompt: 'List the Skills available to me in plain language. Briefly explain what Skills are, summarize what each one helps with from its saved scope or instructions without quoting raw prompt instructions, give one short concrete scenario of when to use each where its saved instructions support one without repeating the summary, and tell me how to turn one on in chat.' },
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

export type IdeaSource = 'file' | 'pair' | 'knowledge'
type IdeaPicker = 'catalog' | 'project' | 'workflow' | 'extraction'
export interface IdeaPlan { source?: IdeaSource; picker?: IdeaPicker }

// Keep setup out of the editable prompt. Custom prompts retain their author's
// behavior, including when an administrator repurposes a built-in card.
export function ideaPlan(idea: HomeIdea): IdeaPlan {
  if (!HOME_IDEAS.some(item => item.id === idea.id && item.prompt === idea.prompt)) return {}
  switch (idea.id) {
    case 'browse-library': return { picker: 'catalog' }
    case 'pin-a-tool': case 'award-snapshot': case 'obligations': case 'status-page':
      return { picker: 'project' }
    case 'explain-workflow': case 'improve-workflow': case 'approval-step':
      return { picker: 'workflow' }
    case 'run-workflow': return { picker: 'workflow', source: 'file' }
    case 'test-cases': case 'measure-accuracy': case 'improve-accuracy':
      return { picker: 'extraction' }
    case 'draft-faq': case 'kb-gaps': case 'ask-policies':
      return { source: 'knowledge' }
    case 'compare-versions': case 'compliance-check': case 'comparison-page':
    case 'side-by-side': case 'ask-across-files':
      return { source: 'pair' }
    case 'five-things': case 'create-kb': case 'save-to-folder': case 'document-vs-live-rules':
      return { source: 'file' }
    default:
      return ['Documents', 'Extract', 'Pages'].includes(idea.category) ? { source: 'file' } : {}
  }
}
