# Agreement pre-review starter

The Sample library has two **Agreement Pre-Review** items, in the **Agreements & Contracts** collection:

| Item | Use it for |
|---|---|
| **Agreement Pre-Review** (Skill) | Reviewing one agreement in chat, with follow-up questions. |
| **Agreement Pre-Review** (workflow) | Reviewing agreements the same way every time, one or many. |

Both read a research agreement (sponsored research, CDA or NDA, data use, material transfer, subaward or clinical trial agreement) and list the terms a contract reviewer should look at: indemnification, limitation of liability, publication rights and delays, intellectual property ownership and licensing, confidentiality term, governing law and venue, export control, payment terms, termination, insurance and audit rights. The result is a table with four columns: the term, why it may be a problem, where it appears in the agreement (quoted, with its section) and the suggested fallback.

**It is a pre-review aid. It is not legal advice and it does not decide whether a term is acceptable. A contract reviewer decides.** Both items say so in their output and are written not to conclude that an agreement is acceptable or ready to sign.

**It ships with placeholders, not policy.** Neither item contains any institution's positions, and neither states what a law or regulation requires. Until you fill in your office's positions, the "Suggested fallback" column reads "No office position on file" for every term.

**It has not been evaluated on real agreements.** The workflow ships one fictional agreement with an answer key so you can check it runs. Before relying on it, test it on a few of your own agreements whose issues you already know.

## Make it yours

1. Make your own copy of the Skill, the workflow or both. Saving a sample keeps a link to the original, which you can't edit; in your Library, **Duplicate** or **Add to my library** creates an independent copy. Later catalog updates never change a copy.
2. Open your copy. In the Skill's instructions, or in the workflow's **Compare with your office's positions** step, find the section headed **This office's positions**.
3. Replace each bracketed placeholder with your position, for example "we accept a sponsor review period of up to 60 days before publication". Delete the lines you don't use and add your own terms.
4. Share your copy with your team.

Fill in or delete every bracket on a line you use. Some lines have more than one blank, for example a number of days followed by a bracketed question. A sentence that still has a bracketed placeholder is ignored, and the filled-in sentences on the same line are applied, so a number you entered is not lost because a later bracket is still there. A term with nothing filled in is treated as "no position on file", so you can fill the list in a few terms at a time. The "Other terms" line is ignored until you replace its placeholder.

The Skill and the workflow each carry their own copy of the list. If you use both, either keep the two lists the same, or keep your positions in a knowledge base (next section) so both read the same source.

## Put your positions in a knowledge base

The list in the instructions works for short positions. For your actual policy text, standard clauses and fallback language, use a knowledge base. The review then quotes and cites your own documents.

### What to put in it

- Your contracting policy and any signature or delegation policy that limits what the office may agree to.
- Your standard agreement templates (the clauses you start from).
- Your fallback language: for each term, what you ask for first, what you accept instead and when a term goes to counsel or another office.

Use documents your office has approved. Don't add another institution's policy or a draft.

A knowledge base is searched by passage, so a document that names the term in each section is found more reliably than one long narrative. If your fallback positions live in people's heads, the template below is one way to write them down. Copy it into a document, fill it in, and upload it. Everything in brackets is a placeholder for you to replace; the template states no position of its own.

```text
[Institution name] contracting positions for research agreements
Approved by: [office or role]        Last reviewed: [date]

TERM: Indemnification
Our position: [what this institution may and may not agree to]
We can accept: [variations that are acceptable without escalation]
Fallback language: [the clause text you offer instead]
Escalate to: [office or role] when [condition]
Applies to: [agreement types, or "all"]

TERM: Limitation of liability
Our position: [...]
We can accept: [...]
Fallback language: [...]
Escalate to: [...]
Applies to: [...]

TERM: Publication rights and delays
Our position: [for example, the longest sponsor review period and patent-filing delay you accept, in days]
We can accept: [...]
Fallback language: [...]
Escalate to: [...]
Applies to: [...]
```

Repeat the block for intellectual property ownership and licensing, confidentiality term, governing law and venue, export control, payment terms, termination, insurance, audit rights, and any other term your office always checks. Start each block with the term's name so a search for that term finds it.

### Create it

Ask chat, for example *"Create a knowledge base called 'Contracting positions'"*, then *"Add these documents to the Contracting positions knowledge base"*, or use the knowledge base editor. Share it with the team that will run the review. Only people who can open a knowledge base can use it in chat or in a workflow step.

### Use it with the Skill

Start the Skill in a chat where the knowledge base is available, and name it in your request: *"Pre-review this agreement against the Contracting positions knowledge base."* The Skill's instructions tell chat to search an available knowledge base of your office's positions for each term and to cite the passage it applies. If the knowledge base and the list in the Skill disagree, the review shows both and says so.

### Use it with the workflow

The sample workflow has three steps: **Find the agreement terms** (an Extraction), **Compare with your office's positions** (a Prompt that reads the extracted terms and the agreement) and **Present the flagged terms as a table** (a Formatter). It ships without a knowledge base step because the knowledge base is yours and does not exist until you create it; a Knowledge Base Query step with no knowledge base stops every run.

To add yours, in your copy of the workflow:

1. Add a step after **Find the agreement terms** and give it a **Knowledge Base Query** task.
2. Pick your knowledge base.
3. Enter one query per line, one for each term, for example `indemnification position and fallback language`.
4. In the drop-down under **Return**, choose **Previous output + passages: keep the prior step's output and append the passages**, so the extracted terms flow on with your passages added.

The **Compare with your office's positions** step is already written to apply and cite knowledge base passages when its input has them.

## What it does not do

- It does not give legal advice, interpret a law or regulation, or say whether to sign.
- It does not know your institution's positions until you supply them.
- It does not replace your export control, conflict of interest or other compliance reviews. For an export control screen, the Sample library has a separate **Export Control Screening** workflow.
- It reads the file it is given. An exhibit or set of terms the agreement incorporates but that was not provided is named as not reviewed.
