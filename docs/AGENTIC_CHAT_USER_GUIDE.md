# Agentic Chat — User Guide

*For research administrators and anyone new to Vandalizer 5.0.*

This guide walks through everything the chat can do for you. If you've used ChatGPT or Copilot, the interface will feel familiar — the difference is what the chat is allowed to do on your behalf, and how transparent it is about doing it.

---

## What makes this chat different

Vandalizer's agentic chat is built on the same conversational interface you already know, with three things generic AI chat can't give you:

1. **Validated answers.** Extractions and workflows that have validation runs carry a quality score, accuracy %, and the number of test cases behind it — and anything unvalidated is labeled **Not evaluated** rather than dressed up. The agent can't see the number, so it can't talk it up; the badge comes straight from your stored validation runs.
2. **Cited sources.** Knowledge-base answers show the exact passages used. Click any passage to jump to the source document.
3. **Confirmation on writes.** Creating knowledge bases, running workflows, building automations, or promoting results into validated templates always previews first, then waits for your approval.

You can still ask the chat free-form questions. The difference shows up when the answer matters.

**You never have to use chat.** Every editor — workflows, extractions, knowledge bases, automations — is still there and still the precision surface. Chat is a faster way in, not a replacement.

---

## Choosing what chat can use

Open **Assistant settings** from **Settings** in the chat composer's **More** (…) menu or from the account menu.

Under **What chat can use for you**, switches show your saved choices. Turning one off removes that feature from your chats from your next message. If a feature is blocked by an administrator or has not been set up, the row explains why. You can still change your saved choice for when it becomes available. Chat still asks before it creates, changes or shares anything. **Always on: files, Skills, plans, help and certification** expands to show the features without switches. The certification exercises also need **Extractions and compliance checks** and **Workflows** on.

These switches control chat's direct actions. Workflows you run still follow their saved steps, including web searches. Existing automations and work already running are not stopped. With **Knowledge bases** off, chat does not look up attached or built-in knowledge bases. A project's pinned workflow and a new automation need **Workflows** (or **Extractions**) on, adding a URL to a knowledge base needs **Read a web page** on, and **Save** on a Page preview needs **Pages** on. A waiting approval card is cancelled when its feature is turned off.

**Core Skills** are your usual checklists and writing instructions from Library. Add up to five, such as your office's award review checklist. Chat uses one when your request matches its **When to use** description. A Skill needs that description before it can be added. Choose a Skill in the picker, review its instructions, then choose **Add this core Skill**. Only the version you reviewed is accepted. A Skill selected for a conversation, including a project's default Skill, replaces all core Skills for that conversation.

If anyone edits a core Skill, it pauses. Chat shows a notice and the Settings button shows a count of paused Skills. Follow the notice, open **Review updated instructions**, and choose **Use this version** after reviewing the changes. If it changes again during review, load and review the latest instructions. A team's Skill applies only in that team; its availability refreshes when you switch teams. Deleted Skills, lost sharing access and missing **When to use** descriptions are also explained in settings.

The used-Skill step in chat names the Skill **for this reply**. Expand **View instructions** to inspect the exact instructions recorded for that reply; **Version details** contains its identifier. **Manage core Skills** opens settings.

Administrators can expand **Settings for all users — administrators** to block a feature for everyone on this Vandalizer site. Allowing it again lets each person's saved choice apply. This does not turn it on for people who saved an Off choice.

Changes show a saving message followed by confirmation. If a response is lost, the page checks what is saved. If that check also fails, the values are marked **Unconfirmed** and cannot be changed until **Refresh settings** succeeds.

## Reusing instructions with Skills

Library **Skills** replace the former Library Prompts. Existing saved instructions keep their content, links, and sharing. Workflow **Prompt** nodes remain reasoning steps in the workflow editor.

Open **Library → Skills** and click a Skill to preview it: its name, its **When to use** line and its instructions. Choose **Run Skill** to start it in the current chat with your selected sources; the request appears in the conversation so you can follow up naturally. **Edit** in the preview, or the Skill’s **More actions → Edit** menu, changes the instructions. Closing the preview runs nothing.

A Skill can carry an optional **When to use** line, such as "reviewing a new award notice against our intake checklist". Add it when you create the Skill or from **More actions → Edit**. The Assistant reads the line when it lists your Skills and searches it when you ask for one, so a clear line helps it suggest the right Skill. Changing the line creates a new Skill version, like editing the instructions; existing chats keep the version they selected.

One Skill can be selected for a conversation at a time. The conversation keeps the selected instruction version across follow-up messages and reopening. Editing the Library item does not change an existing chat's version; run it again to use the edits. New chats start without a selected Skill unless a project supplies a default; otherwise core Skills remain available when a request matches. If access is removed or the item is deleted, run another Skill or ask the Assistant to stop using it before continuing.

Skills guide the Assistant's use of its existing tools. They do not grant access to additional documents, approve actions, or install executable scripts. Ask chat to find Skills, inspect one, and use it. Chat previews the exact instructions and shows an approval card (**Use Skill** or **Remove Skill**) before selecting, replacing, or removing the active Skill. Confirmed selection guides the rest of the response and later turns; reading a Skill alone never activates it. Create and edit Skills in the Library. Bundled resources and scripts are not supported.

Choose a **Skill** for a reusable review method, checklist, or writing standard that guides flexible chat work. Choose an **extraction template** for consistent typed fields and validation against expected answers. Choose a **workflow** for a repeatable sequence with defined step inputs and outputs; an automation can trigger it. A Skill can guide chat's use of an extraction or workflow without becoming either one.

In project details, **Skills → Pin a Skill** keeps reusable instructions close to the work. **Use in chat** runs it immediately in the conversation. Project owners and editors can select and save one **Default Skill** for new project chats. Each new chat loads the accessible current version; existing conversations keep their selected version, including an explicit removal. Changing or removing a default never rewrites earlier chats. If the default is unavailable, retry, choose another Skill, or explicitly continue without one. Project membership and pinning do not grant access to a private Skill.

## Copying and exporting chats

Each completed message has **Copy** and **Export** controls. The composer's **More** (…) menu offers these controls for the full conversation. Choose **HTML transcript**, **Word (.docx)**, or **Excel (.xlsx)**; PDF, CSV, and Text remain available. Conversation exports are available once the response finishes or is stopped.

HTML is a standalone downloadable transcript. Word preserves headings, lists, tables, code, and readable link destinations. Excel includes the full transcript on a Conversation sheet and each Markdown table on its own numbered sheet. Plain numeric table values become numbers; identifiers with leading zeros and formula-like text remain text. Long transcript entries are split into numbered parts. Very long table cells return a clear error so you can choose HTML or Word instead.

Exports include readable tool summaries, recorded sources, and warnings about unconfirmed claims or interrupted responses. They omit thinking traces and hidden Skill instructions. Exporting uses no model credits and creates no public link.

The rating buttons have been removed. Use the existing **Support** control for help; historical ratings remain in Support Center.

## Pages

Choose **Export → Save transcript as page**, or ask the Assistant to create an HTML report. The Assistant previews the page and asks for approval before saving it privately. Ask for changes to create a new revision. Open the saved card to inspect, edit, download, or share it; find saved pages through **Files → Pages**. Search, sort, and paginate to return to older pages. Project details include their own Pages section, and owners see links back to a recorded originating chat or workflow run. Adding a page to a project preserves its existing access restrictions.

Private links require sign-in and your permission. You can grant one team read access, or explicitly publish the selected revision for anyone with its public link. New edits do not change the published revision until you publish again. **Remove public link** disables the main public URL; a separate version link has its own **Remove version N link**. Downloads and already loaded copies cannot be recalled.

Workflows also offer **Save as page** on completed results and an output setting that creates a private page after each run. Pages support static HTML/CSS and embedded raster images; scripts, forms, and remote assets are blocked. See [Pages](./HTML_ARTIFACTS.md) for limits and sharing details.

## What you can ask the chat to do

The chat has tools for the tasks below. You don't need to know the tool names — describing what you want is enough.

### Finding things

| Ask… | The agent will… |
|---|---|
| *"What documents do I have about NSF proposals?"* | Search your workspace by title, or by content when a title search comes up empty |
| *"Show me the files in the Grants folder."* | List folders and documents |
| *"What knowledge bases are available to my team?"* | Return your accessible KBs with chunk counts and verification status |
| *"What extraction templates exist for NIH proposals?"* | List extraction sets with field counts, domains, and quality tiers |
| *"What workflows can I run?"* | List workflows with step counts and verification badges |

### Reading and summarizing

| Ask… | The agent will… |
|---|---|
| *"Summarize the NIH R01 proposal on my desk."* | Fetch the document text and summarize |
| *"Compare these 8 proposals on budget and scope."* | Analyze them in parallel and return a digest per document, without flooding the conversation with full text |
| *"What does our OSP handbook say about subaward budgets?"* | Query the relevant knowledge base and return cited passages |
| *"Find the deadline in the RFP."* | Search the document and extract the answer |

### Looking things up on the web

| Ask… | The agent will… |
|---|---|
| *"What's the current NIH salary cap?"* | Check your own documents first, then search the web if the answer isn't there — citing the source URL |
| *"Read this page: https://…"* | Fetch the page and answer questions about it |
| *"Add that page to my Funding KB."* | Chunk and index it so you can query it later with citations |

Your institution's own policy always outranks a search result — the agent is instructed to check your material first. If web search isn't available, your administrator hasn't configured a provider yet.

### Extracting structured data

| Ask… | The agent will… |
|---|---|
| *"Extract PI name, budget, and deadline from this proposal."* | Run the right extraction template and return a table with CSV download |
| *"Build an extraction template from this RFP."* | Read the document, propose fields, and create the template on your confirm |
| *"Run the NIH Compliance extraction on these 5 proposals."* | Execute extraction across a batch, returning a combined table with quality sidebar |
| *"Does this proposal follow our budget rules?"* | Run the template's cross-field rules and report each pass/fail with a reason |

Cross-field rules are *evaluated* from chat but *authored* in the extraction editor's Cross-field Rules section.

### Running and building workflows

| Ask… | The agent will… |
|---|---|
| *"Run the NIH compliance check on this proposal."* | Dispatch the verified workflow, stream step-by-step progress, and show output |
| *"What's the status of the workflow I just ran?"* | Poll and return current step, completion %, approval gates, or final output |
| *"Approve the review step."* | Resume a paused workflow — if you're an assigned reviewer or workflow manager |
| *"Build a workflow that extracts the budget, checks it against policy, then drafts a summary."* | Lay out the steps, preview them, and create a real workflow on your confirm |
| *"Run that on every PDF added to my Intake folder."* | Preview an automation with PDF-only filtering, then create it Paused after approval; enable it from Automations |

A workflow built in chat starts **unverified**. It's ready to run, but fine-tune it in the visual editor and validate it before relying on it for real decisions.

### Working in projects

To reuse files already in Vandalizer, click **+** → **Add from my files** in chat, search, select files, and click **Attach**. This adds them to the conversation without moving or re-uploading them.

In a project's **Files** tab, choose **Add → From my files** to move existing files into the displayed folder. Review the selected files and destination, then click **Move files here**. The originals leave their current folders and become accessible to project members; no copies are uploaded. You need permission to move the source files and add to the destination. Moves across personal/team ownership boundaries are not supported.

You can also ask chat to move an attached or named file into a project. It previews the files and destination and waits for approval before moving them. Creating a project alone does not move attached files.

| Ask… | The agent will… |
|---|---|
| *"Start a project for the Smith R01."* | Create a goal-scoped workspace — folder, knowledge base, pinned tools, and chat in one place |
| *"What's in this project?"* | List the project's documents |
| *"Run the intake workflow on everything in this project."* | Resolve the file set itself and run the pinned capability across all of it |
| *"Pin the compliance extraction to this project."* | Add a quick-access reference (nothing is moved or copied) |
| *"Mark this project submitted."* | Move it through its lifecycle: draft → active → submitted → awarded → closeout → archived |

Every file added to a project is auto-indexed in the background. Once indexing finishes, project-wide chat can use it—**there's no knowledge base to build or maintain.**

### Building knowledge bases

| Ask… | The agent will… |
|---|---|
| *"Create a knowledge base called 'OSP Policy 2026'."* | Preview the KB, then create on confirmation |
| *"Add these 10 handbook PDFs to the OSP KB."* | Chunk and index the documents into ChromaDB (confirmation required) |
| *"Ingest the NIH grants.gov page into the Funding KB."* | Fetch and index a URL (with optional crawl) |

If you'll be feeding documents in over time rather than indexing a fixed corpus, the agent will suggest a **project** instead.

### Building trust in your templates

| Ask… | The agent will… |
|---|---|
| *"List the test cases for my NSF extractor."* | Return the ground-truth set |
| *"Propose a test case from this proposal."* | Run extraction once and open the guided verification modal so you can confirm each value before saving |
| *"Validate the NSF extractor."* | Run extraction repeatedly against test cases, compute unified accuracy/consistency, update the quality tier |
| *"Can this template be more accurate?"* | Run autovalidate — sweeping candidate configs and reporting the winner |
| *"Any optimization suggestions?"* | List pending recommendations across your KBs, templates, and workflows |

Autovalidate **never changes anything until you apply it**, it tells you honestly when a candidate merely ties the baseline, and every apply is snapshotted so it can be reverted.

### Keeping the output

| Ask… | The agent will… |
|---|---|
| *"Save that summary to my Grants folder."* | Write it as a real document — browsable, downloadable, and reusable as workflow input |

### Learning the platform

| Ask… | The agent will… |
|---|---|
| *"What is a knowledge base?"* / *"Why not just use ChatGPT?"* | Explain the product itself |
| *"Start the certification course."* | Start or resume your selected certification course; learn in chat and use the Certification panel for its saved evidence, learner decisions and assessment actions |

Certification progress is shared with the Certification panel (account menu → **Certification**), so work done in either place counts in both.

---

## What the results look like

Every tool call the agent makes is shown in real time:

- **Spinner + tool label** while the tool runs ("Searching documents for 'budget'", "Running extraction on 5 files"…).
- **Result summary** when it completes ("Found 12 matches", "Extracted 20 fields · 94% accuracy").
- **Rich content block** below the summary when appropriate — an extraction table with CSV download, a KB passage list with clickable sources, a workflow step tracker, a verification launcher, or a certification card.
- **Quality badge** inline when the result comes from a validated template.

For work that takes several steps, the agent keeps a **live checklist pinned above the conversation** so you can see what's done and what's left.

You can **keep typing while the agent works.** Your messages queue and get picked up in order — no need to wait for a long extraction to finish before adding a follow-up.

If a tool will write (create a KB, run a workflow, build an automation, save a document), the agent previews what it's about to do and **waits for you to confirm** before executing.

---

## Quality badges — what they mean

When a result carries a `QualityBadge`, it summarizes how much you should trust that answer at a glance. See [QUALITY_SIGNALS_EXPLAINED.md](./QUALITY_SIGNALS_EXPLAINED.md) for the full breakdown.

Shortcut version:

- **Excellent** (90+) and **Good** (75–89) — the badge reads **Strong on tested examples** (green). Review before acting on high-stakes decisions.
- **Fair** (50–74) — the badge reads **Mixed results** (amber). Use with care; consider adding test cases to raise the tier.
- **Poor** (<50) — the badge reads **Needs improvement** (orange). Needs attention before you rely on it.

Click the badge to see accuracy, consistency, test-case count, last validation date, and any active alerts.

---

## Troubleshooting

**"The agent didn't use the tool I expected."**
Describe the tool outcome, not the tool name. *"Run my NIH compliance workflow"* works better than *"invoke run_workflow."*

**"The agent asked me to confirm, but I don't see a confirm button."**
Some writes require two steps: a preview response followed by the agent running again once approved. If you see a preview, just reply *"go ahead"* or *"confirm."*

**"The chat fell back to generic mode."**
The agentic agent only activates when you're logged in and have a team context. If you're in a demo without a team, or an admin without team membership, you'll see plain chat. Switch to a team to get tool access back.

**"I don't see a quality badge."**
Not every extraction template has validation runs yet. Ask the agent to *"propose a test case from this document"* to start building ground truth, then *"run validation"* to generate the first score.

**"It says web search isn't available."**
Your administrator hasn't configured a search provider. Reading a URL you paste in directly works either way.

**"It couldn't read a link I sent."**
Login-gated pages (SharePoint, Google Docs, Confluence) return a login screen rather than content, and PDFs and other downloads aren't fetched. Upload those through the Files tab instead so they get OCR'd and indexed.

**"A long conversation seems to have forgotten earlier details."**
Very long conversations get compacted to stay within the model's context. Recent turns are kept verbatim; older read-only results may be dropped and re-fetched on demand. If something important scrolled far back, restate it or save it to a document.

---

## Next steps

- Ask the chat to *"start the certification course"* or open the **Certification** panel. Follow your selected course’s requirements and saved results; reading a lesson does not itself award assessment credit. Offered upgrades are optional and preserve the original course history and earned certificates.
- Read [QUALITY_SIGNALS_EXPLAINED.md](./QUALITY_SIGNALS_EXPLAINED.md) for the full trust-signal explainer.
- Dev/admin teams: see [AGENTIC_CHAT_TOOLS_REFERENCE.md](./AGENTIC_CHAT_TOOLS_REFERENCE.md) for the tool catalog and auth rules, and [DEPLOY.md](../DEPLOY.md#agentic-chat) for configuration.
