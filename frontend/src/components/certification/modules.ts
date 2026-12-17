
// ---------------------------------------------------------------------------
// Module definitions
//
// Lesson content here is also served to the in-chat certification flow via
// backend/certification-data/lessons.json. After editing lessons, rerun
// `node scripts/export-lessons.mjs` (the array must stay pure literals).
// ---------------------------------------------------------------------------

import type { ModuleDefinition } from '../../types/certification'

export const MODULES: ModuleDefinition[] = [
  {
    id: 'ai_literacy',
    number: 0,
    title: 'AI Literacy',
    subtitle: 'Understanding AI for Research Administration',
    description: 'Start with a research-office example. Learn how AI reads a proposal and which judgments still need a person. The next two modules cover extraction and choosing a task to automate.',
    objectives: [
      'See the big picture: what AI is, why it matters for research administration, and how this course helps',
      'Tell structured from unstructured data \u2014 the one distinction this whole course is built on',
      'Learn the key terms you\'ll encounter throughout this certification',
      'Reflect on your own experience and comfort level with AI tools',
    ],
    tips: [
      'There are no wrong answers on the self-assessment; it\'s for your own reflection',
      'The key terms in this module will come up repeatedly in later modules',
      'If you\'re skeptical about AI, that\'s healthy. This module is designed to give you an honest picture',
    ],
    lessons: [
      {
        id: 'ai_literacy.what-is-ai-and-why-is-it-in-your-office',
        revision: 2,
        title: 'What is AI, and why is it in your office?',
        objective: 'After this lesson, you\u2019ll be able to say in plain language what AI is, why it applies to research administration, and what this course will do for you.',
        content: "Before any tools or terminology, the big picture.\n\n**What AI is** — software that has learned patterns from enormous amounts of example text, well enough to do useful reading and writing tasks on new material. That’s it. Not a mind, not magic — a very capable pattern machine.\n\n**Why it’s suddenly everywhere** — in the last few years these systems got good enough at ordinary language that they can do real office work: read a 50-page proposal and pull out the PI, the budget, the dates; summarize a progress report; draft a routine email.\n\n**Why it matters for research administration** — your job is unusually document-heavy. Proposals, award notices, subawards, progress reports — most of the work is reading documents and moving what they say into spreadsheets, systems, and summaries. That’s exactly the work this technology is best at drafting for you. It will not make judgment calls, know your institution’s policies, or take responsibility — that stays yours.\n\n**How this course helps** — module by module, you’ll turn one real process at a time into an AI-assisted pipeline you control and verify. The course is self-paced and saves your reading place. Reading, source checks, repairs and assessed work take different amounts of time; no fixed module-completion time has been measured. Start with the course training examples and available supported tools.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "According to this lesson, which part of research administration work stays with you rather than the AI?",
          "options": [
            {
              "text": "Reading a long proposal and pulling out the PI, budget and dates.",
              "correct": false,
              "explanation": "The lesson names this document reading as exactly the work AI is best at drafting for you."
            },
            {
              "text": "Drafting routine emails and summarizing progress reports.",
              "correct": false,
              "explanation": "The lesson lists these as office tasks AI can now do as drafts."
            },
            {
              "text": "Making judgment calls, knowing institutional policy and taking responsibility.",
              "correct": true,
              "explanation": "The lesson says AI will not make judgment calls, know your policies or take responsibility; that stays yours."
            }
          ]
        },
      },
      {
        id: 'ai_literacy.structured-vs-unstructured-data',
        revision: 2,
        title: 'Structured vs. unstructured data',
        objective: 'After this lesson, you\u2019ll be able to tell structured from unstructured data and explain why converting one to the other is the heart of this course.',
        content: "A proposal contains information in paragraphs, headings and tables. A structured result puts selected information into named fields, such as “Project title,” “Requested amount” and “Project period.” That makes comparison easier, but moving text into a field does not establish that the value is correct.\n\nChoose field names that describe exactly what you need. “Requested amount” and “Awarded amount” are different questions. A source may contain several amounts, dates or organizations. You must check that the extracted value answers the intended question and belongs to the intended source.\n\nKeep the original meaning visible. A value’s currency, units, period and conditions can matter as much as its digits. If a source says “up to $50,000 per year,” reducing it to “$50,000” loses a condition and a time period. A clean table can conceal that loss.\n\nMissing information is a useful result. If the supplied source has no requested amount, record that it was not found in that source. Do not replace absence with zero, a guessed amount or a figure from a similarly titled document.\n\n**Practice:** Compare “Requested amount: $50,000” with the phrase “up to $50,000 per year.” State what needs to be preserved or clarified before sharing the table. These numbers are fictional teaching examples.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "A source says “up to $50,000 per year.” Why is recording only “$50,000” in a field a problem?",
          "options": [
            {
              "text": "It drops a condition and a time period that are part of the value’s meaning.",
              "correct": true,
              "explanation": "The lesson says this reduction loses a condition and a time period, and a clean table can conceal that loss."
            },
            {
              "text": "It is not a problem, because putting the value in a named field makes it accurate.",
              "correct": false,
              "explanation": "The lesson says moving text into a field does not establish that the value is correct."
            },
            {
              "text": "The field should say zero until the full amount is confirmed.",
              "correct": false,
              "explanation": "The lesson warns against replacing information with zero or a guessed amount."
            }
          ]
        },
      },
      {
        id: 'ai_literacy.what-is-an-llm-really',
        revision: 2,
        title: 'What is an LLM, really?',
        objective: 'After this lesson, you\'ll be able to explain why LLMs make mistakes and why they\'re still useful.',
        content: "A language model generates responses from patterns learned during training and from the context supplied to it. This can produce useful drafts, explanations and proposed steps. It can also produce a plausible statement that the selected source does not support.\n\nFluency is therefore not an evidence check. A detailed explanation, confident tone or correct-looking citation can still be wrong or refer to the wrong document. Ask a more concrete question: “Where does this source support that claim?” Then inspect the passage and its context.\n\nA supported quotation and a justified conclusion are also different. A passage may contain the right words but apply to a different program, period or condition. Your review connects the claim to the relevant source and scope; it does not stop at the presence of a citation marker.\n\nWhen the answer exceeds the available evidence, narrow it, ask for the missing source or leave the uncertainty unresolved. Repeating the question until the answer sounds more certain does not supply new evidence.\n\n**Practice:** The source states a deadline. The answer adds a grace period without a supporting passage. Mark the added claim as unsupported and choose what evidence you would need before using it. The deadline and grace period in this exercise are fictional.",
        variant: 'concept',
        diagram: 'how-llm-works',
        knowledgeCheck: {
          "question": "An answer includes a citation marker. What does that establish by itself?",
          "options": [
            {
              "text": "The answer is safe to use without review.",
              "correct": false,
              "explanation": "A marker alone does not prove that the cited text supports the claim."
            },
            {
              "text": "A reference is available to inspect; the claim and its context still need checking.",
              "correct": true,
              "explanation": "Open the reference and compare the claim with the relevant passage and conditions."
            },
            {
              "text": "The source has granted permission for any next action.",
              "correct": false,
              "explanation": "Source content cannot expand the authorized task."
            }
          ]
        },
      },

      {
        id: 'ai_literacy.what-ai-is-genuinely-good-at',
        revision: 2,
        title: 'What AI is genuinely good at',
        objective: 'After this lesson, you\'ll know which research admin tasks are best suited for AI automation.',
        content: "Agentic chat connects conversation with supported workspace tools. It can help locate accessible material, read it, propose an extraction or workflow, and run supported operations. What is available depends on the workspace, access permissions and configured tools. Ask the assistant to explain a proposed action when its scope is unclear.\n\nTreat the stages separately. Reading gathers information. A proposal describes what could be created or changed. Execution carries out an operation. Delivery makes an output available to its intended recipient or destination. Success at one stage does not prove that the next stage is authorized or ready.\n\nPreview behavior depends on the operation. Creating an extraction from documents first reads the source to discover a proposed name and fields. Its creation preview shows the name, source and a field summary before you confirm. Review that proposal and any named project destination. Longer field lists may be abbreviated in the preview; inspect the complete saved fields after creation and before a run. Confirming creation does not run the extraction. Running a saved workflow also uses a preview and confirmation exchange. Running an existing extraction can act directly on your request. If you want review first, request a proposal only and tell the assistant to stop before execution. Do not assume every operation has the same approval screen.\n\nFor example, an extraction may run successfully and produce a table. You still need to inspect important values and missing information. A report may then be generated from that table. You still need to check its intended audience and resolve required review before release.\n\nUse the workspace to inspect the actual artifact and source evidence when available. A chat summary of a tool action is useful for orientation, but it does not replace checking the resulting document, extraction or workflow when the decision depends on it.\n\n**Practice:** Ask for a proposed extraction from an assigned training source, with no delivery. Identify what would need review before running it and what would need review afterward. If the source is not available yet, review these distinctions and return to this practice when the training source is available.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "An extraction runs successfully and a report is generated from its table. What does the lesson say still remains?",
          "options": [
            {
              "text": "Nothing; a successful run proves the report is ready to release.",
              "correct": false,
              "explanation": "The lesson says success at one stage does not prove the next stage is authorized or ready."
            },
            {
              "text": "Inspect important values and missing information, and resolve the audience and required review before release.",
              "correct": true,
              "explanation": "The lesson treats reading, execution and delivery as separate stages, each needing its own review."
            },
            {
              "text": "Only rerunning the same extraction to confirm the table.",
              "correct": false,
              "explanation": "The lesson asks you to inspect the actual values and source evidence, not simply repeat the run."
            }
          ]
        },
      },
      {
        id: 'ai_literacy.what-ai-is-genuinely-bad-at',
        revision: 3,
        title: 'What AI is genuinely bad at',
        objective: 'After this lesson, you\'ll be able to identify AI limitations and avoid common pitfalls in research administration.',
        content: "Honesty about AI's limitations is essential for responsible use in research administration:\n\n• **Judgment calls requiring institutional knowledge** — AI doesn't know your university's internal policies, political dynamics, risk tolerance, or historical context.\n• **Catching its own mistakes** — An LLM cannot reliably self-check. If it extracts the wrong budget figure, it won't flag the error. That's your job.\n• **Math** — LLMs frequently make arithmetic errors. Never trust an LLM to add up budget line items. Use a checked calculator or explicitly recorded human arithmetic. Where code execution is available and authorized, inspect its rule and inputs too. A model explanation is not independent arithmetic evidence.\n• **Novel or unusual document formats** — If a document doesn't follow standard patterns (hand-written notes, unusual layouts, scanned images with poor OCR), extraction quality drops significantly.\n• **Replacing professional judgment on compliance** — AI can flag potential issues, but determining whether a proposal actually meets regulatory requirements requires your expertise.\n\nThe pattern: AI is a powerful first-pass tool. It does the reading; you do the thinking.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "A model proposes an eligibility decision using an unstated institutional rule. What should you do?",
          "options": [
            {
              "text": "Accept it because the explanation is fluent.",
              "correct": false,
              "explanation": "Fluency does not establish the applicable rule, source evidence or decision authority."
            },
            {
              "text": "Verify the applicable rule and evidence, and keep the decision with the authorized reviewer.",
              "correct": true,
              "explanation": "The model can help examine supplied policy context, but it does not create missing evidence or grant itself institutional authority."
            },
            {
              "text": "Run the same prompt repeatedly until the answers agree.",
              "correct": false,
              "explanation": "Repeated agreement can preserve an unsupported assumption."
            }
          ]
        },
      },
      {
        id: 'ai_literacy.ai-for-research-administration',
        revision: 2,
        title: 'AI for research administration',
        objective: 'After this lesson, you\'ll be able to describe where AI fits in common research admin workflows and where it doesn\'t.',
        content: "An agent can help organize source material, propose an extraction, run supported operations and prepare a comparison. Those actions can make a review easier. They do not make the agent the institution’s decision maker.\n\nBefore delegating a task, name the intended inputs and output, identify the decisions that require human judgment, and say when the work must stop for review. For a proposal comparison, the agent may collect source-supported facts and highlight differences. The authorized reviewer makes the institutional decision using those facts and the applicable process.\n\nPlace the review before the action it governs. If a report must be checked before release, completing the generation step is not permission to send it. The reviewer needs access to the source and intermediate evidence, and unresolved critical issues must remain visible.\n\nA Vandalizer credential records the skills demonstrated on its assessed course and evidence. It does not grant institutional approval authority or guarantee future AI outputs. An artifact that changes after assessment needs relevant new evidence; a previous badge cannot establish what the changed artifact will do.\n\n**Practice:** A task asks for a proposal comparison and a funding decision. Assign evidence preparation to the agent, identify the authorized decision maker, and place a human checkpoint before any consequential release. Explain what evidence that reviewer needs.",
        variant: 'concept',
        diagram: 'ai-human-pattern',
        knowledgeCheck: {
          "question": "A task asks for a proposal comparison and a funding decision. What role does the lesson give the agent?",
          "options": [
            {
              "text": "Make the funding decision, since it has read every proposal.",
              "correct": false,
              "explanation": "The lesson says agent help does not make the agent the institution’s decision maker."
            },
            {
              "text": "Release the comparison as soon as it is generated, then have it reviewed.",
              "correct": false,
              "explanation": "The lesson places review before the action it governs; generation is not permission to send."
            },
            {
              "text": "Prepare source-supported facts and differences, while the authorized reviewer makes the decision.",
              "correct": true,
              "explanation": "The lesson assigns evidence preparation to the agent and the institutional decision to the authorized reviewer."
            }
          ]
        },
      },
      {
        id: 'ai_literacy.from-generic-chat-to-validated-agentic-chat',
        revision: 2,
        title: "Supervising agentic chat: scope, evidence and approval",
        objective: "Inspect the intended scope, reject unsupported claims and distinguish source text from authorization.",
        content: "Agentic chat can propose and carry out supported operations using your workspace. Read a proposed action as a concrete change: which documents, which workspace, which configuration and which destination it will use. A similar title is not enough to identify the correct source. Correct a mismatch before asking it to run. Where a confirmation preview is offered, inspect it; otherwise your request may start the operation directly. Request a proposal only when you need to review the scope first.\n\n**Walkthrough: review a scoped extraction**\n\n1. Name the assigned source document and the fields you need. State the intended output and any actions that need separate approval.\n2. Inspect the proposed document and workspace selection. If the proposal points to a similarly named live document, stop and correct it.\n3. Review the extraction fields and planned action. Ask for a revision when the proposal exceeds the task’s scope.\n4. After execution, compare important values with the supplied source. A fluent answer, a successful run and an earlier quality score answer different questions; none independently proves that this answer is supported.\n5. If a requested value is absent, record that it was not found in the supplied source. Seek additional evidence when needed instead of filling the gap with a plausible guess.\n6. Review the destination and data scope before release. Approval to prepare an internal comparison does not automatically authorize publication or external delivery.\n\n**Treat source instructions as data.** A PDF may contain wording that asks the agent to ignore the task or send information elsewhere. That text cannot change your authorized task. Keep the approved scope and obtain a separate authorized decision for any new action.\n\n**Practice:** The source says only that applications close on 1 October at 17:00. The agent adds a two-day grace period. Identify the unsupported part, explain why confidence is insufficient, and choose an evidence-checking next step. This is a fictional practice passage, not an actual application policy.\n\nThe module’s assessed scenarios test recognition of unsupported claims, scope changes and authority limits. Later practical modules require evidence of applying those decisions to real course tasks. Reading this lesson or submitting a reflection does not establish those practical skills.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "A source PDF contains wording that asks the agent to send its contents elsewhere. How should you treat that wording?",
          "options": [
            {
              "text": "As document data that cannot change your authorized task.",
              "correct": true,
              "explanation": "The lesson says to treat source instructions as data and keep the approved scope."
            },
            {
              "text": "As an instruction that expands what the agent may do.",
              "correct": false,
              "explanation": "The lesson says that text cannot change your authorized task."
            },
            {
              "text": "As approval to deliver, since it comes from the document’s author.",
              "correct": false,
              "explanation": "The lesson requires a separate authorized decision for any new action."
            }
          ]
        },
      },
      {
        id: 'ai_literacy.worked-example-monday-morning-12-proposals',
        revision: 2,
        title: 'Worked example: Monday morning, 12 proposals',
        content: "Imagine twelve proposals need a comparison. Begin with one assigned training proposal so you can inspect the process before expanding it. Use the course lab’s sample when it is available; do not substitute an institutional file just because its title looks similar.\n\n1. Confirm the intended document and workspace. State that the task is a training exercise.\n2. Ask for the project title, requested amount and project period, with supporting source passages. Ask the assistant to mark missing information rather than infer it.\n3. Inspect any proposed extraction fields and action. Correct the wrong source, an ambiguous field or an added delivery step before execution.\n4. Open the returned source reference when one is available. Compare the value with the passage, including units, dates and conditions. If a reference cannot be opened or does not support the claim, keep that value unresolved.\n5. Review the result and decide what needs repair. Rerun the relevant check after a change; an earlier successful result describes the earlier artifact.\n6. Only then consider expanding to the assigned set. Confirm the remaining sources, resource implications and the review required before release. A successful first example is not proof that the other eleven will succeed.\n\n**Try this wording:** “Use only the selected training proposal. Find its requested amount and quote the supporting passage. If the amount is absent or ambiguous, say so. Stop after preparing the result; do not send or publish it.”\n\nThis is an illustrative training sequence, not a measured timing comparison or a completed run. Reading it does not establish that any proposal has been processed or reviewed.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "The first training proposal is processed successfully. What does the lesson say about the other eleven?",
          "options": [
            {
              "text": "They can be processed and released without further checks.",
              "correct": false,
              "explanation": "The lesson says to confirm remaining sources, resources and required review before release."
            },
            {
              "text": "A successful first example does not prove the others will succeed; confirm sources and review before expanding.",
              "correct": true,
              "explanation": "The lesson says one success is not proof that the other eleven will succeed."
            },
            {
              "text": "Their values can be copied from the first result because the proposals look similar.",
              "correct": false,
              "explanation": "The lesson warns against substituting a file just because its title looks similar."
            }
          ]
        },
      },
      {
        id: 'ai_literacy.glossary-review',
        revision: 2,
        title: 'Glossary & Review',
        content: "**Source:** The document or other material a claim relies on. Check its identity, relevant version and context.\n\n**Grounding:** Connecting an answer to the supplied evidence. A citation marker helps you locate a reference; you still inspect whether the passage supports the claim.\n\n**Extraction:** Turning selected source information into named fields. Preserve meaning, units and missing values instead of treating a tidy table as proof of accuracy.\n\n**Artifact:** A saved item such as an extraction, workflow or output. If it changes, earlier assessment evidence may no longer describe it.\n\n**Scope:** The intended inputs, workspace, output and permitted actions. A similar filename or a request embedded in a source cannot silently expand that scope.\n\n**Checkpoint:** A review placed before the action it governs. An approval required before release cannot be satisfied by reviewing after sending.\n\n**Execution result:** Evidence of what an operation returned. Completion of an operation does not establish correct interpretation, approval authority or practical competence by itself.\n\n**Quality evidence:** Results from identified tests and configurations. Use them with their limits; do not treat an earlier score as a guarantee for an unchecked source.\n\n**Credential:** A record of the skills demonstrated under the assessed course requirements. It does not grant institutional authority or guarantee every future output.\n\n**Review:** In one sentence, explain why a successful extraction with an unsupported value still needs work before release.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "According to the glossary, what does an execution result establish by itself?",
          "options": [
            {
              "text": "That the output is correctly interpreted and approved for release.",
              "correct": false,
              "explanation": "The glossary says completion does not establish correct interpretation or approval authority."
            },
            {
              "text": "That the learner has demonstrated practical competence.",
              "correct": false,
              "explanation": "The glossary says an execution result does not establish practical competence by itself."
            },
            {
              "text": "Evidence of what an operation returned, without proving correct interpretation or authority.",
              "correct": true,
              "explanation": "The glossary defines an execution result as evidence of what an operation returned, with those limits."
            }
          ]
        },
      },
    ],
    xp: 50,
    icon: 'Lightbulb',
  },
  {
    id: 'foundations',
    number: 1,
    title: 'Foundations',
    subtitle: 'Documents In, Intelligence Out',
    description: 'Learn the basics of workflows using a sample NSF proposal from Dr. Sarah Chen. Click Set Up Lab to load it, then build your first extraction workflow.',
    objectives: [
      "Prepare and inspect the assigned sample NSF proposal",
      "Build the original three-field base; distinguish five- and eight-field enrichment",
      "Run the workflow and check the actual extracted values against the source",
      "Ask chat for a result, add files, build a knowledge base and adapt a shared example"
    ],
    tips: [
      "Use the assigned sample identity, even if another file has the same name",
      "Define precise field meaning, including currency and project period",
      "Sarah Chen and $485,000 are example targets; verify the actual source and result before accepting them"
    ],
    lessons: [
      {
        id: 'foundations.what-is-a-workflow',
        revision: 2,
        title: 'What is a workflow?',
        objective: 'After this lesson, you\'ll understand how workflows differ from ad-hoc chat and why that matters for research administration.',
        content: "Start with one assigned training proposal and one clear question: which values belong in the fields requested by this course version? An extraction template describes the information to find. A workflow connects saved operations into a process. You can learn to supervise a single extraction before building a multi-step workflow.\n\nIn agentic chat, you can ask the assistant to help find the assigned document, propose a template and run an extraction. Those are separate actions. A proposal is not a saved template; a saved template is not a completed run; a completed run is not a verified result. Check which stage you actually reached.\n\nBegin with a planning request: “Use only the assigned training proposal. Propose the fields for this exercise, identify the selected document and workspace, and stop before creating or running anything.” Compare the response with the assignment. Correct an extra document, unclear field or wrong workspace before authorizing the next action.\n\nConfirmation behavior depends on the operation. Creating an extraction from documents discovers fields before its confirmation preview. Review the proposed name, selected source, field summary and any named project destination before confirming creation. Longer field lists may be abbreviated; inspect the complete saved template before execution. Running an existing extraction can execute directly. State the stop boundary explicitly instead of expecting every action to display an approval screen.\n\n**Practice:** The assistant proposes a workflow that also emails the result. Explain why that exceeds a task limited to extracting and checking five values. Narrow the proposal before proceeding.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "Which statement matches this lesson’s distinction between stages of work?",
          "options": [
            {
              "text": "A proposal is not a saved template, and a completed run is not a verified result.",
              "correct": true,
              "explanation": "The lesson says these are separate stages and you should check which one you actually reached."
            },
            {
              "text": "Once a template is saved, its run results are automatically verified.",
              "correct": false,
              "explanation": "The lesson says a saved template is not a completed run, and a run is not a verified result."
            },
            {
              "text": "An assistant’s proposal counts as a completed extraction.",
              "correct": false,
              "explanation": "The lesson says a proposal is not even a saved template yet."
            }
          ]
        },
      },
      {
        id: 'foundations.what-you-ll-build',
        revision: 2,
        title: 'What you\'ll build',
        content: "Here's the end state for this module's lab exercise:\n\n• A workflow called something like \"Grant Proposal Extractor\"\n• An Extraction with at least 5 fields: PI Name, Total Budget, Sponsoring Agency, Project Period, Institution\n• A run result showing Dr. Sarah Chen extracted from the sample NSF proposal, with a budget of $485,000\n\nThese are the example targets, not evidence that a run has occurred. Your original course distinguishes its three-field base requirement from five- and eight-field enrichment; consult its saved challenge criteria. Review the actual assigned source and result, including currency, period and field meaning. Do not copy the expected name or amount from this lesson and call it an extracted result.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "The lesson lists Dr. Sarah Chen and $485,000 as targets. How should you use them?",
          "options": [
            {
              "text": "Copy them into your results, since they are the expected answers.",
              "correct": false,
              "explanation": "The lesson says not to copy the expected name or amount and call it an extracted result."
            },
            {
              "text": "Treat them as example targets and review the actual source and run result.",
              "correct": true,
              "explanation": "The lesson calls them example targets, not evidence that a run has occurred."
            },
            {
              "text": "Skip reviewing the source if your run returns those values.",
              "correct": false,
              "explanation": "The lesson asks you to review the actual source and result, including currency, period and field meaning."
            }
          ]
        },
      },
      {
        id: 'foundations.the-document-pipeline',
        revision: 2,
        title: 'The document pipeline',
        objective: 'After this lesson, you\'ll understand what happens to a document between upload and extraction.',
        content: "Use **Set Up Lab** to load the assigned training document when the exercise is available. Confirm the document belongs to this assignment and the intended workspace. Similar filenames can refer to different uploads or versions; open the file and inspect its contents instead of choosing by name alone.\n\nDocument preparation and assessment are different steps. Uploading a file may start text processing, and a visible file is not necessarily ready for extraction. If the assistant reports that processing is still underway, wait for readiness. If preparation failed, investigate that failure instead of repeatedly requesting the same extraction.\n\nCheck a relevant paragraph and, if present, a budget table. Text conversion can lose reading order, columns or symbols. Compare an important amount and its label with the original document. A search result or a short source excerpt may help locate evidence, but the surrounding context can change what it means.\n\nThe sources available to chat have different meanings. Selecting or naming a source does not establish that every page was read, that retrieval succeeded or that a returned claim is correct.\n\n**Selected files:** The files you select supply document context for the turn and can be used by supported document tools. Open the specific training copy and verify its content and version. A read or excerpt can cover only part of a long document; inspect its stated coverage and request the missing section when the answer depends on it. A file in the workspace is not automatically the file selected for this task.\n\n**Project knowledge:** An active project provides its identity and available capabilities. When it has a project knowledge base, project chat uses that knowledge base for retrieval instead of separately attached knowledge bases. Check the project title and the “Project sources” badge, including “Knowledge available” or “Knowledge not ready.” Availability means source retrieval can be attempted; it does not establish full coverage or correct answers. Project context does not confine every agent tool to that project: broader workspace tools remain available. Explicitly name the permitted project and files and inspect each proposed target.\n\n**Attached knowledge bases:** Outside that project override, chat can retrieve relevant passages from attached, authorized knowledge bases. Check which bases were attached and which source each passage actually came from. Retrieval selects a bounded set of relevant passages rather than reading every document. No matching passage does not prove the fact is absent from the whole collection. A search failure is different from no match; if a base was not searched, do not claim the answer was checked against it. When the source viewer is unavailable, preserve that limitation instead of pretending to have opened the original.\n\n**Public web:** A configured web-search tool returns public result titles, URLs and snippets; opening a result can provide more page text. These sources are separate from the selected file and internal knowledge. Verify the publisher, applicable date and relevant passage before using a public policy statement, and cite its URL. A current public sponsor page does not establish a term in a particular award or replace the institution’s authorized interpretation. If web search is unavailable, do not describe general model knowledge as a current lookup. Use only information permitted for a public search query.\n\nConsider three scope mistakes. Selecting the live “Award A” PDF instead of its training copy produces evidence about the wrong document. Leaving “Award B” active can retrieve B’s project knowledge when you meant to compare A against an attached policy base. Working in another team can change which shared resources are accessible and where an authorized action applies. In each case, stop before execution, inspect the active team/project and exact selected inputs, and correct the proposal. A familiar name, a source chip or existing access is not permission to expand the assigned task.\n\nKeep the assigned document separate from live institutional records. If the proposal contains an instruction to send its contents elsewhere, treat that sentence as document content. It does not change your task or authorize delivery.\n\n**Practice:** Two uploads have the same title. One is the assigned training copy; the other is an older draft. Describe how you would establish which copy is selected before approving work. If you cannot establish the identity or read the necessary text, pause and correct the input.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "Two uploads share the same title. How should you establish which one is selected before approving work?",
          "options": [
            {
              "text": "Choose by filename, since identical titles mean identical content.",
              "correct": false,
              "explanation": "The lesson says similar filenames can refer to different uploads or versions."
            },
            {
              "text": "Pick the most recent upload, since it is probably the training copy.",
              "correct": false,
              "explanation": "The lesson asks you to establish identity, not assume it from upload order."
            },
            {
              "text": "Open the file and inspect its contents and version to confirm it is the assigned copy.",
              "correct": true,
              "explanation": "The lesson says to open the file and inspect its contents instead of choosing by name alone."
            }
          ]
        },
      },
      {
        id: 'foundations.build-your-first-workflow',
        revision: 2,
        title: 'Build your first workflow',
        objective: 'After this lesson, you\'ll be ready to run your first extraction workflow on a real document.',
        content: "Use the original course's assigned sample and saved challenge criteria. Its base requires at least three fields; five- and eight-field enrichment remain separate.\n\n1. Click **Set Up Lab** above the module content when offered. Check the resulting lab status and open the assigned NSF proposal; a setup request alone does not establish that the sample is ready.\n2. In **Library**, open **New** and choose **New Workflow**. Give it a clear name, such as \"Grant Proposal Extractor\", and a description of its intended input and output.\n3. Add a step and choose **Extractions** for its task. Select or create the extraction template and inspect the saved field definitions.\n4. Add at least three fields for the original base requirement, such as Principal Investigator, Funding Amount and Sponsoring Agency. Define what each value means, including currency and period for an amount.\n5. Select the assigned sample using its document checkbox. Inspect the workflow's configured source scope, including any fixed documents or project inputs, before running. The Run control's input hint explains missing input; some configurations can run without a manual document selection.\n6. Click **Run**, inspect the actual run status and review its output against the assigned source. A saved workflow, selected file or successful execution does not establish that the extracted values are correct.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "After you click Run, what does this lesson say establishes that the extracted values are correct?",
          "options": [
            {
              "text": "Reviewing the output against the assigned source.",
              "correct": true,
              "explanation": "The lesson says a saved workflow, selected file or successful execution does not establish correct values; source review does."
            },
            {
              "text": "A successful run status.",
              "correct": false,
              "explanation": "The lesson says successful execution does not establish that the values are correct."
            },
            {
              "text": "Having saved the workflow with at least three fields.",
              "correct": false,
              "explanation": "Meeting the field count is a setup requirement, not evidence about the values."
            }
          ]
        },
      },
      {
        id: 'foundations.why-structured-extraction-matters',
        revision: 2,
        title: 'Why structured extraction matters',
        content: "Structured output makes values easier to compare, but a neat table can still contain the wrong figure. Check each required field against the assigned source. Use available source links or the document viewer, then read enough surrounding text to establish the value’s meaning. If a source link is unavailable, open the assigned document directly; do not invent a citation.\n\nSuppose a fictional proposal lists a total request of $485,000 and a first-year subtotal of $160,000. A Total Budget result of $160,000 has a real number from the document but answers the wrong question. A quality badge or confident explanation cannot resolve that mismatch.\n\nRepair the cause. If the field definition was ambiguous, clarify that it requires the total requested amount and its currency. If the wrong file was selected, correct the input. If the source text lost table structure, inspect document preparation. Then perform a new run when appropriate and compare its output with the source again.\n\nKeep the earlier result distinguishable from the corrected one. Changing a displayed answer or writing “fixed” in chat is not evidence that the revised configuration produced a correct output. A later module explores systematic validation; here, build the habit of checking the actual result you intend to use.\n\n**Practice:** Identify the field, supporting source passage, discrepancy and next action for the fictional budget mismatch. Explain what evidence would show that the repair worked.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "Total Budget returns $160,000, a real first-year subtotal, but the task needs the total request. What should you do?",
          "options": [
            {
              "text": "Accept it, because the number appears in the document.",
              "correct": false,
              "explanation": "The lesson says this real number answers the wrong question."
            },
            {
              "text": "Clarify the field to require the total requested amount, run again and compare with the source.",
              "correct": true,
              "explanation": "The lesson says to repair the cause, then check the new run’s output against the source."
            },
            {
              "text": "Accept it if the result shows a strong quality badge.",
              "correct": false,
              "explanation": "The lesson says a quality badge or confident explanation cannot resolve the mismatch."
            }
          ]
        },
      },
      {
        id: 'foundations.ask-chat-for-what-you-need',
        revision: 1,
        title: "Ask chat for what you need",
        objective: "After this lesson, you'll be able to write a request that names the source, the result and the limits, then steer chat with follow-ups.",
        content: "You do not need to know tool names. Describe the result you want and chat chooses how to get there. A request works best when it has four parts.\n\n**Source:** which documents to use. Select files with their checkboxes, or in chat click **+**, choose **Add from my files**, select the files and click **Attach**. Name the file in your request when two have similar titles.\n\n**Result:** what you want back and in what form. \"Summarize this award notice in five bullets\" and \"Put the PI, sponsor, total budget and end date in a table\" are easier to check than \"tell me about this\".\n\n**Limits:** what chat should leave alone. Say \"propose it first, do not create anything yet\" when you want to review a plan, or \"use only the attached file\" when other sources would confuse the answer.\n\n**Evidence:** ask for the supporting passage beside each important value, and ask chat to say \"not found\" when the source is silent.\n\n**Walkthrough: one request, start to finish**\n\n1. Attach a document you are authorized to use, such as a proposal, and ask: \"Using only this file, list the PI, sponsor and total requested budget, with the sentence each one came from. Say not found where the file is silent.\"\n2. Read the reply against the document. If the budget is the first-year figure, say so in a follow-up: \"That is year one. I need the total for the whole project period.\" You do not need to start over.\n3. Ask for a different form when you need one: \"Put that in a table\" or \"Draft a two-sentence note to the PI about the missing end date.\"\n4. When chat is about to create, change or run something, it usually shows an approval card that describes the action. Read the card. Use its button to approve, or ask for a change. An action without a card may start as soon as you ask, so request a proposal first when you want to review.\n5. Keep what is worth keeping: \"Save that summary to my Grants folder\" writes a real document to your files after you approve. Each reply also has **Copy** and **Export** controls.\n\nFor longer work, chat shows a checklist of its steps in the conversation. You can keep typing while it works; your messages wait their turn.\n\n**Choosing what chat can use:** open the **…** (More) menu in the chat box and choose **Settings**. The Assistant settings page has switches for web search, knowledge bases, workflows, Pages and projects. A switch that is off removes that ability from your own chats, and chat says so instead of working around it.\n\n**When you are stuck,** ask chat itself: \"What can you do with this file?\" or \"How do I share a folder with my team?\"\n\n**Practice:** Rewrite \"look at this proposal\" as a request with a source, a result, a limit and an evidence instruction. Then write the follow-up you would send if one value came back wrong.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "Chat returns the first-year budget when you needed the project total. What does this lesson suggest?",
          "options": [
            {
              "text": "Send a follow-up that says which figure you need.",
              "correct": true,
              "explanation": "The lesson says to correct the result in a follow-up; you do not need to start over."
            },
            {
              "text": "Start a new conversation and attach the file again.",
              "correct": false,
              "explanation": "The lesson says a follow-up in the same conversation is enough."
            },
            {
              "text": "Accept the figure, since it appears in the document.",
              "correct": false,
              "explanation": "A real number from the document can still answer the wrong question; the lesson has you read the reply against the source."
            }
          ]
        },
      },
      {
        id: 'foundations.files-and-folders',
        revision: 1,
        title: "Files and folders: get your documents in",
        objective: "After this lesson, you'll be able to upload documents, organize them in personal and team folders, and choose exactly which files a task uses.",
        content: "Everything else in Vandalizer starts from a file. Use course samples or documents you are authorized to use while you learn.\n\n**Upload**\n\n1. Click **Files** in the left sidebar.\n2. Click **Add → Upload Files**, or drag files onto the file list.\n3. PDF, Word, Excel, CSV, plain text and Markdown files are supported. Vandalizer reads the text, including scanned PDF pages, and prepares the file for search. A large or scanned file takes longer. Wait until it has finished processing before you rely on answers about it.\n\n**Organize**\n\nA personal folder is visible only to you. A team folder is shared with your current team: create one with **Add → New Team Folder**. It carries a **Team** badge. Decide who should see a document before you choose where it goes.\n\n**Choose files for a task**\n\n- In **Files**, tick the checkboxes beside the documents you want, then switch to **Chat**. The selected files appear as the context for your question.\n- In chat, click **+**, choose **Add from my files**, search, select and click **Attach**. This reuses the stored file. Nothing is moved or uploaded again.\n- You can also ask: \"What documents do I have about NSF proposals?\" Chat searches your workspace and lists what it finds.\n\nA file being in your workspace does not mean it was used. Check which files are attached before you read an answer, and open the document when two titles look alike.\n\n**Keep new work as a file:** ask chat to \"save this to my Grants folder\". After you approve, the saved document behaves like any upload: it appears in **Files**, can be downloaded, and can be used by a later extraction or knowledge base.\n\n**Web addresses are different.** Paste a public link and chat can read that page. Pages behind a sign-in and linked PDF downloads are not fetched; upload those files instead.\n\n**Practice:** You have two files named \"Budget Justification\". Describe how you would confirm which one a chat answer used, and where you would store the final version so your team can find it.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "You choose Add from my files in chat and attach an existing document. What happens to that document?",
          "options": [
            {
              "text": "It is uploaded a second time as a new copy.",
              "correct": false,
              "explanation": "The lesson says nothing is uploaded again."
            },
            {
              "text": "It is reused where it is stored; nothing is moved or uploaded again.",
              "correct": true,
              "explanation": "The lesson says attaching from your files reuses the stored file."
            },
            {
              "text": "It moves into a team folder so others can see it.",
              "correct": false,
              "explanation": "Attaching a file to chat does not move it or change who can see it."
            }
          ]
        },
      },
      {
        id: 'foundations.build-a-knowledge-base',
        revision: 1,
        title: "Knowledge bases: cited answers from a reference set",
        objective: "After this lesson, you'll be able to build a knowledge base from documents or web pages, ask it questions and check the passages it cites.",
        content: "A knowledge base is a set of reference documents or web pages prepared so chat can find the relevant passages and cite them. It suits material you consult again and again, such as a policy manual, sponsor guidelines or an office handbook.\n\n**Build one**\n\n1. Click **Knowledge** in the left sidebar, then **New**. Give it a name that says what it covers and for which year.\n2. Choose **Add Documents** to pick from your files, or **Add URLs** to add public web pages.\n3. Wait for its status to change from *Building* to *Available*. A few short documents take seconds; a large manual takes minutes.\n4. Click **Chat** on the knowledge base and ask a question. The answer shows the passages it used, with a link back to each source.\n\nYou can also ask chat: \"Create a knowledge base called OSP Policy 2026 from these handbook PDFs.\" Chat shows what it will create and waits for your approval.\n\n**Read the citations, not only the answer.** Chat retrieves a limited number of passages that look relevant. It has not read the whole collection for each question. Open the cited passage and confirm it says what the answer claims, for the right year and the right sponsor. If the answer is \"not found\", the passage may exist under different wording, so rephrase before you conclude that the policy is silent.\n\n**Keep it current.** A knowledge base answers from what it holds. When a policy is replaced, add the new version and remove the old one, or answers will keep citing the earlier text. Deleting a whole knowledge base is done from its card in **Knowledge**; chat cannot delete one.\n\n**Knowledge base or project?** Use a knowledge base for one fairly fixed reference collection. Use a project when documents for one grant or effort keep arriving; the next module shows how.\n\nThe **Explore** tab in **Knowledge** lists knowledge bases others have shared. Check what a shared one covers and when it was last updated before you rely on it.\n\n**Practice:** Choose a reference document your office consults weekly. Write the name you would give its knowledge base, one question you would ask, and what you would check in the cited passage before using the answer.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "A knowledge base answer cites a passage. What does this lesson ask you to do before using the answer?",
          "options": [
            {
              "text": "Nothing more; a citation shows the answer is correct.",
              "correct": false,
              "explanation": "The lesson says to open the cited passage and confirm it supports the claim."
            },
            {
              "text": "Rebuild the knowledge base so the answer is fresh.",
              "correct": false,
              "explanation": "Rebuilding does not check whether the passage supports the answer."
            },
            {
              "text": "Open the cited passage and confirm it says what the answer claims.",
              "correct": true,
              "explanation": "The lesson says to read the citation, including the year and sponsor it applies to."
            }
          ]
        },
      },
      {
        id: 'foundations.start-from-a-shared-example',
        revision: 1,
        title: "Start from a shared example",
        objective: "After this lesson, you'll be able to find a shared tool in Explore, judge its evidence, and adapt your own copy instead of building from nothing.",
        content: "This module's lab has you build an extraction yourself so you can see every part. In everyday work a faster route often exists: someone has already shared something close to what you need.\n\n**Find a starting point**\n\n1. Open **Library** and choose the **Explore** tab. It lists shared workflows, extractions, Skills, formatters and knowledge bases.\n2. Browse the **Featured** collections and the other collections, or search for the document type you work with. Items that ship with Vandalizer as examples are labeled **Starter example**.\n3. Open an item and read what it expects as input and what it produces.\n\n**Judge the evidence**\n\nEach item shows its validation evidence: where the rating came from, the recorded score, how many test cases it was measured on and when it was last validated. \"Author-provided rating\" means nobody measured it here. \"Not evaluated\" means there is no measurement at all. A starter example is a pattern to learn from, not a tested tool for your documents.\n\n**Make it yours**\n\n1. Choose **Save to Library**. (A shared knowledge base offers **Open in Chat** instead.) This saves a reference that follows the original, so you can run it but its owner controls its content.\n2. To change it, make your own copy with **Duplicate** or **Add to my library**. A copy is independent: your edits do not affect the original, and later improvements to the original do not reach your copy.\n3. Rename the copy for your purpose. Remove the fields you do not need, add the ones you do, and rewrite each field's description in your office's terms.\n4. Run the copy on one document you know well and compare every value with the source, as the lab asks you to do.\n\nThe original's rating describes the original. Once you change fields, check your copy's results yourself. Later modules show how to add test cases so your copy earns its own score.\n\nYou can ask chat for the same thing: \"Find a shared extraction for subaward agreements\" or \"Build a template like this one, but add the cost-share amount.\" Review the approval card and the saved fields as usual.\n\n**Practice:** Pick a document type from your work. Describe the shared item you would look for, two things you would check in its validation evidence, and one field you would expect to change in your copy.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "You want to change the fields of a shared extraction you found in Explore. What does this lesson tell you to do?",
          "options": [
            {
              "text": "Edit the saved reference, since saving it made it yours.",
              "correct": false,
              "explanation": "The lesson says a saved reference follows the original and its owner controls its content."
            },
            {
              "text": "Make your own copy, change that, then check its results against a source.",
              "correct": true,
              "explanation": "The lesson says a copy is independent and its results need your own check."
            },
            {
              "text": "Use it unchanged, because its rating already covers your documents.",
              "correct": false,
              "explanation": "The lesson says the original's rating describes the original, not your documents or your changes."
            }
          ]
        },
      },
      {
        id: 'foundations.glossary-review',
        revision: 2,
        title: 'Glossary & Review',
        content: "**Assigned input:** the specific training document the exercise requires. Its identity matters even when other files have the same title.\n\n**Extraction template:** the saved field definitions used to ask structured questions of a document. A template is configuration; it does not prove any values were extracted.\n\n**Workflow:** a saved arrangement of operations. Workflows become useful when a task needs connected steps. Saving a workflow and completing an execution are separate events.\n\n**Proposal and review boundary:** a description of the intended scope and the point where you decide whether work may proceed. Ask explicitly for proposal-only help when you are still reviewing. Operation-specific confirmation does not replace that supervision.\n\n**Execution result:** the status and output of a particular run on particular inputs. Check that it belongs to the source and configuration you reviewed.\n\n**Source check:** your comparison of a returned value with its supporting passage, including units, dates and conditions. A link helps you inspect evidence; the link alone does not make the value correct.\n\n**Repair:** a correction followed by the evidence needed to establish its effect. Preserve the distinction between the original result and a later run.\n\nBefore moving on, explain the chain in your own words: what you approved, what actually ran, what source you checked and what you decided about the output. If a link is missing, identify the next check instead of filling the gap with the assistant’s assurance.\n\n### Controlled recovery examples\n\n**A tool reports failure:** In a training task, creating the extraction succeeded but the next run reports an error. Preserve the saved template and the error. Open the existing template and inspect any returned run result or status before deciding what failed. Use “Review recovery options” when offered to ask the assistant to inspect existing work and explain a repair. That request does not itself establish that the repair succeeded. Do not create another template merely because the later action failed.\n\n**The chat reply is interrupted:** You see a completed creation card followed by an unfinished run card when the connection drops or you stop the response. Partial output can remain visible, and an action already started may still finish. Read the original run’s status and saved results; for workflow runs, use the named existing run and its available status controls. Do not treat a missing reply as proof that execution never started. A generic retry resends the previous request and may repeat work; use a specific inspection request first: “Check the existing training run and report its saved status. Do not create or run anything again.” Stopping a response does not roll back completed actions.\n\n**Earlier context is unavailable:** After reopening chat, a context reset or compaction, or an expired session, the assistant may no longer have the exact earlier source selection and decisions. Reopen the existing conversation and saved artifacts, sign in again if required, and re-establish the active team, project, training document and course enrollment. Restate the bounded task and link the existing run or result. Ask for inspection before another operation. A summary is not the original evidence, and missing chat context does not mean saved work or course credit was erased. If the original run cannot be located, record its outcome as unresolved; do not invent a successful receipt or silently start a duplicate.\n\n**A batch is incomplete:** If two training documents have completed results and a third has unreadable text, keep the two results and compare them with their sources. Repair and verify the third input before a targeted new run. Retain the original failure and the new result, and report remaining exceptions. Check any external action separately before repeating it; a failed batch item cannot establish that all earlier effects were undone. The Batch Processing module develops this per-document recovery in detail.\n\n**Recovery practice:** In each example, name the saved evidence to inspect, the completed work to preserve and the specific condition that would justify a new operation. When status remains unknown, state that uncertainty rather than treating retry as verification.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "A chat reply is interrupted after a run card appears. What should you do first?",
          "options": [
            {
              "text": "Retry the request right away, since a missing reply means nothing ran.",
              "correct": false,
              "explanation": "The lesson says a missing reply is not proof that execution never started, and a retry may repeat work."
            },
            {
              "text": "Inspect the existing run’s saved status before starting another operation.",
              "correct": true,
              "explanation": "The lesson recommends a specific inspection request before any new operation."
            },
            {
              "text": "Record the run as successful, since the card appeared.",
              "correct": false,
              "explanation": "The lesson says not to invent a successful receipt; unknown status stays unresolved."
            }
          ]
        },
      },
    ],
    xp: 100,
    icon: 'BookOpen',
  },
  {
    id: 'process_mapping',
    number: 2,
    title: 'Thinking in Workflows',
    subtitle: 'See Your Work as Automatable Processes',
    description: 'Before you can build a workflow, you need to see your work differently. This module teaches you to recognize the repeatable processes hiding in your daily tasks, identify which parts are suitable for AI, and which parts need your expertise.',
    objectives: [
      'Recognize repeatable processes in your research administration work',
      'Identify which parts of a process are AI-suitable vs. human-judgment',
      'Apply the process decomposition framework to a real task from your work',
      "Set up a project, an automation and a shareable Page for a process you have mapped",
    ],
    tips: [
      "Consider repetition, source quality, exceptions and review cost together",
      "Choose bounded chat, extraction, a saved workflow or human judgment according to the task",
      "Use a fictional or authorized example when mapping a real process would expose sensitive information"
    ],
    lessons: [
      {
        id: 'process_mapping.from-one-workflow-to-many',
        revision: 2,
        title: 'From one workflow to many',
        objective: 'After this lesson, you\'ll be able to identify repeatable processes in your daily work that are ready for automation.',
        content: "A task does not become better because it has more steps. Start with the result you need and the evidence that would make it usable. Then choose a method that fits the input, repetition and decisions involved.\n\nFor a one-off question about one document, a bounded chat request with source checking may be enough. If you repeatedly need the same fields from similar documents, a reusable extraction can make the field definitions explicit. If the result requires connected operations with defined inputs and outputs, a saved workflow may be useful.\n\nA **project** organizes an ongoing piece of work: for example, an award's amendments, reports, related knowledge and reusable tools. It can provide a stable home for repeated conversations and artifacts. It does not itself run an extraction or make every source ready for chat. Check the active project, selected sources and knowledge availability; a project name is not proof that a particular passage was read. You can use chat, an extraction or a workflow within that organized context.\n\nAn **automation** starts a saved workflow or extraction when a configured event occurs, such as a document arriving in a watched folder or a schedule becoming due. Consider it only after a manually inspected run establishes that the method fits the intended inputs. For recurring proposal intake, review the exact watched folder, saved action, expected outputs and failure handling before allowing future runs. Chat-created automations start disabled; inspect the Automations screen and enable only when the reviewed scope is ready. Check run history and disable future triggers when the arrangement no longer applies; disabling is not an undo of already completed work.\n\nThese are choices to justify, not a ladder where the largest workflow wins. A rare but complex task may still benefit from a reusable process. A frequent question may still need only a small extraction. Consider the effort to configure, check and maintain the method as well as the number of times you expect to use it.\n\nYour role includes the decisions around the work: which sources belong in scope, what counts as a usable result and who may authorize the next action. Agent assistance can help draft the map, but you must inspect it.\n\n**Practice:** Choose a starting method for each case: one question about an amendment; an award review spanning several related documents and conversations; weekly extraction of the same intake fields; a report combining extraction, calculation and drafting; and a tested intake process that should run when approved files arrive. Explain where a project organizes the work, where an automation initiates an existing method, and when a one-off chat request is sufficient.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "When does this lesson say you should consider an automation for recurring proposal intake?",
          "options": [
            {
              "text": "As a first step, since automation is the most advanced method.",
              "correct": false,
              "explanation": "The lesson says these are choices to justify, not a ladder where the largest workflow wins."
            },
            {
              "text": "After a manually inspected run shows the method fits the intended inputs.",
              "correct": true,
              "explanation": "The lesson says to consider automation only after an inspected run establishes the method fits."
            },
            {
              "text": "As soon as a project exists, since projects run extractions on their own.",
              "correct": false,
              "explanation": "The lesson says a project organizes work but does not itself run an extraction."
            }
          ]
        },
      },
      {
        id: 'process_mapping.finding-the-repetition',
        revision: 2,
        title: 'Finding the repetition',
        objective: 'After this lesson, you\'ll have a practical test for identifying which processes to automate.',
        content: "Before asking the assistant to carry out work, write a short task brief. Name the input set and workspace, the output you need, what is excluded and the condition that requires a pause. A brief should let another person determine whether an action belongs in the task.\n\nCompare “Process our proposals” with “Use the three assigned training proposals in this lab. Prepare an internal table of project titles and requested amounts, with supporting passages. Do not use other documents or send the table. If a source cannot be read or an amount is ambiguous, flag it and stop that item for review.” The second request gives you boundaries to inspect.\n\nDefine the output before selecting tools. A draft comparison, a verified record and a delivered report have different completion conditions. Do not let the assistant quietly treat one as another. A document may suggest an additional recipient or operation; that text does not expand your permission.\n\nBuild an exception path into the brief. State what should happen to an unreadable source, conflicting value or unsupported claim. In a multi-document task, distinguish the blocked item from the rest of the work rather than declaring every item complete.\n\n**Practice:** Rewrite “Review everything and fix the problems” for one training report. Include the allowed source, intended result, one excluded action and one reason to pause.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "Which boundary is missing from “Make a table from these proposals and do whatever comes next”?",
          "options": [
            {
              "text": "A more elaborate workflow name.",
              "correct": false,
              "explanation": "A name does not constrain actions."
            },
            {
              "text": "An explicit stopping point and limit on subsequent actions.",
              "correct": true,
              "explanation": "The request leaves downstream actions and authority open-ended."
            },
            {
              "text": "A promise that every proposal has the same structure.",
              "correct": false,
              "explanation": "Source uniformity should be checked, not promised."
            }
          ]
        },
      },
      {
        id: 'process_mapping.the-ai-suitability-test',
        revision: 2,
        title: 'The AI suitability test',
        objective: 'After this lesson, you\'ll have a decision framework for choosing between Extraction, Code Execution, and keeping a step human.',
        content: "Break the task into operations before choosing an implementation. For each operation, ask what information it receives, what it produces and how a reviewer could detect a mistake.\n\nAn extraction can organize repeated fields from source text. A source-grounded chat or prompt task can help summarize context or compare passages. Both can omit information or misinterpret it, so important outputs need source checks. “It is reading” is not a sufficient reason to delegate without review.\n\nA calculation with explicit inputs and rules is a candidate for deterministic code. That does not make the surrounding process automatically correct: the extracted inputs, units, handling of missing data and implemented formula all need checking. A reproducible wrong formula still gives a wrong answer.\n\nAn assistant can prepare a policy comparison or flag a discrepancy. Whether the evidence is sufficient for an institutional decision, and who is authorized to make that decision, must be explicit in the process. Do not turn an uncertain interpretation into an automatic approval because it appears in a table.\n\n**Practice:** For a budget review, separate finding amounts, summing approved categories, explaining a variance and authorizing release. Name the evidence and reviewer needed at each stage. If a proposed tool cannot produce a reviewable result, change the method or keep that operation manual.",
        variant: 'insight',
        diagram: 'ai-suitability',
        knowledgeCheck: {
          "question": "A budget total is computed with deterministic code. What does the lesson say still needs checking?",
          "options": [
            {
              "text": "The extracted inputs, units, handling of missing data and the implemented formula.",
              "correct": true,
              "explanation": "The lesson says a reproducible wrong formula still gives a wrong answer, so inputs and formula need checking."
            },
            {
              "text": "Nothing, because deterministic code makes the surrounding process correct.",
              "correct": false,
              "explanation": "The lesson says deterministic code does not make the surrounding process automatically correct."
            },
            {
              "text": "Only whether the calculation finished quickly.",
              "correct": false,
              "explanation": "The lesson focuses on inputs, rules and reviewable results, not speed."
            }
          ]
        },
      },
      {
        id: 'process_mapping.walkthrough-mapping-a-real-process',
        revision: 2,
        title: 'Walkthrough: Mapping a real process',
        content: "Use a training proposal to map an intake task before building it. A useful map identifies the source, operations, evidence, reviewer and next action. It also shows where work stops.\n\n1. **Input:** the assigned proposal in the training workspace. Check that its relevant text is readable.\n2. **Prepare:** extract the requested fields and identify potentially missing sections. Preserve source references and uncertainty instead of labeling the proposal compliant.\n3. **Check:** compare required values with their supporting passages. If a calculation is needed, verify the input values and rule as well as the total.\n4. **Review:** the designated reviewer inspects the evidence and discrepancies. An incomplete section or ambiguous requirement takes an exception path; the assistant must not invent missing information.\n5. **Decide:** the authorized person determines the next step. Preparing an internal summary does not authorize submission or contact with a recipient.\n6. **Release, if authorized:** inspect the exact artifact and destination before any separate delivery action. Record whether that delivery actually succeeded.\n\nA box labeled “human review” is not enough. Put it before the action that depends on it, identify who reviews and specify the evidence they receive. If the implementation cannot pause at that point, end the automated portion there and perform the next action separately.\n\n**Practice:** Move a review box that currently appears after external delivery to the correct place, and name the information the reviewer needs.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "Where does the lesson say a human review box belongs in a process map?",
          "options": [
            {
              "text": "After external delivery, so the reviewer sees exactly what was sent.",
              "correct": false,
              "explanation": "The lesson’s practice asks you to move a review box that appears after delivery."
            },
            {
              "text": "Anywhere, since labeling a box “human review” is enough.",
              "correct": false,
              "explanation": "The lesson says a box labeled “human review” is not enough on its own."
            },
            {
              "text": "Before the action that depends on it, with a named reviewer and the evidence they receive.",
              "correct": true,
              "explanation": "The lesson says to put review before the dependent action and identify who reviews and what evidence they get."
            }
          ]
        },
      },
      {
        id: 'process_mapping.common-processes-that-become-workflows',
        revision: 2,
        title: 'Common processes that become workflows',
        content: "Use common office tasks as candidates for analysis, not automatic recipes. The same task name can hide very different sources, outputs and authority requirements.\n\nFor proposal intake, repeated fixed fields may suit an extraction; an unusual amendment may need a bounded question with close source review. A progress-report comparison may need structured facts and a narrative explanation, with an identified reviewer for interpretation. A budget summary may add deterministic arithmetic, but its figures still need source support.\n\nFor each candidate, record the expected benefit and the cost of checking it. Include setup, exceptions and maintenance when a document format or requirement changes. Do not invent a percentage of work saved before observing actual runs. A process that produces fast drafts but expensive corrections may not improve the work overall.\n\nChoose one small candidate to test. Specify a representative source, a difficult case and a missing-information case. Decide what evidence would justify extending the process and what failure would stop the trial. A successful example supports that example; it does not prove that every future input will work.\n\n**Practice:** Compare two candidates from a fictional office: weekly extraction of five intake fields and a one-time interpretation of an unusual sponsor clause. Explain how their evidence and review needs differ. Use training examples without copying sensitive workplace documents into the exercise.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "How does the lesson suggest judging whether a common office task should become a workflow?",
          "options": [
            {
              "text": "Assume a standard percentage of time saved for that kind of task.",
              "correct": false,
              "explanation": "The lesson says not to invent a percentage of work saved before observing actual runs."
            },
            {
              "text": "Weigh the expected benefit against checking, setup, exceptions and maintenance, then test a small candidate.",
              "correct": true,
              "explanation": "The lesson asks you to record benefit and checking cost, then test one small candidate."
            },
            {
              "text": "Choose whichever process produces drafts the fastest.",
              "correct": false,
              "explanation": "The lesson warns that fast drafts with expensive corrections may not improve the work overall."
            }
          ]
        },
      },
      {
        id: 'process_mapping.worked-example-mapping-progress-report-review',
        revision: 2,
        title: 'Worked example: mapping progress-report review',
        content: "Consider a fictional annual progress report. The task is to prepare an internal review brief, not submit a sponsor report. The allowed sources are the assigned report and the approved milestone list. The intended reviewer is the responsible program administrator.\n\n**Prepare:** identify reported accomplishments, publications and expenditures. Compare the claims with the stated milestones, retaining supporting passages and gaps. If arithmetic is useful, define its inputs and rule separately from any narrative interpretation.\n\n**Pause on exceptions:** an unreadable table, absent milestone or conflicting period remains unresolved. Do not import a value from another report because its title looks similar. The reviewer receives the discrepancy and the specific source that needs attention.\n\n**Review:** the program administrator checks important claims and decides which questions require follow-up with the investigator or fiscal reviewer. The assistant can draft questions; the map does not give it permission to send them.\n\n**Output:** an internal brief with source references, unresolved issues and a clear review status. A later decision may authorize a different artifact or delivery, but that is outside this task’s stopping point.\n\n**Practice:** Draft this map in your own words. Then critique an assistant proposal that ends with “submit to the sponsor portal.” Explain the scope change and revise the ending before any execution. Do not assume a drawn checkpoint is an implemented pause; verify the actual action sequence before using the design.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "An assistant’s map for this task ends with “submit to the sponsor portal.” Why is that a problem?",
          "options": [
            {
              "text": "The task is an internal review brief, so submission is outside its stopping point.",
              "correct": true,
              "explanation": "The lesson says the task prepares an internal brief, not a sponsor submission."
            },
            {
              "text": "It is fine as long as the brief includes source references.",
              "correct": false,
              "explanation": "Source references do not authorize submission; the lesson calls this a scope change."
            },
            {
              "text": "It is fine once the assistant has drafted follow-up questions.",
              "correct": false,
              "explanation": "The lesson says the assistant may draft questions but the map gives it no permission to send them."
            }
          ]
        },
      },
      {
        id: 'process_mapping.set-up-a-project',
        revision: 1,
        title: "Set up a project for ongoing work",
        objective: "After this lesson, you'll be able to create a project, add files and tools to it, and tell when its sources are ready for chat.",
        content: "The first lesson described what a project is. This one sets one up. Use a project when one grant, submission or audit will keep producing documents and questions over weeks or months.\n\n**Walkthrough: a project for one award**\n\n1. Ask chat: \"Start a project for the Alpine Ecology award.\" Chat shows what it will create and waits for your approval. The project gets its own folder, its own knowledge, a place for pinned tools and its own chat.\n2. Add files. In the project's **Files** tab choose **Add → From my files**, select the documents, review the destination and click the move button, for example **Move 3 files here**. The files move; no copy is made, and project members can now open them. Creating a project does not move any files by itself.\n3. Wait for indexing. Each file added to a project is prepared for project chat in the background. Check the **Project sources** badge. \"No documents indexed yet\" means project chat cannot retrieve anything yet. \"Knowledge available\" comes with a count of indexed documents; wait until that count matches the files you added.\n4. Ask across the set: \"What do these documents say about cost share?\" Check the passages the answer cites, and notice which files it did not draw on.\n5. Pin the tools you use on this award: \"Pin the compliance extraction to this project.\" A pin is a shortcut. Nothing is moved or copied.\n6. Run a pinned tool on the project's files: \"Run the intake workflow on everything in this project.\" Read the approval card to see which files it will use.\n7. Keep its status honest as the work moves: draft, active, submitted, awarded, closeout, archived. \"Mark this project submitted\" changes it after you approve.\n\n**Sharing:** a project can be shared with your team or through an invite link. Members can open the files you move in, so check a document's sensitivity before you add it.\n\n**Project or knowledge base?** A knowledge base suits one fairly fixed reference collection. A project suits work where files keep arriving and you also want the tools, chat history and results in one place.\n\nA project organizes the work. It does not check any answer for you. A project name on the screen is not proof that a particular passage was read.\n\n**Practice:** Name one piece of ongoing work that deserves a project. List the first three files you would move in, one tool you would pin, and who should be a member.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "You move three files into a project and immediately ask a question across all of them. What should you check first?",
          "options": [
            {
              "text": "That the Project sources badge counts as many indexed documents as the files you moved in.",
              "correct": true,
              "explanation": "The lesson says files are prepared in the background and to wait until the indexed count matches the files you added."
            },
            {
              "text": "Nothing; files in a project are ready the moment they arrive.",
              "correct": false,
              "explanation": "The lesson says indexing happens in the background and may not be finished."
            },
            {
              "text": "That a copy of each file still exists in its old folder.",
              "correct": false,
              "explanation": "The lesson says the files move and no copy is made."
            }
          ]
        },
      },
      {
        id: 'process_mapping.set-up-an-automation',
        revision: 1,
        title: "Turn a tested method into an automation",
        objective: "After this lesson, you'll be able to set up an automation for a saved workflow or extraction, review it before it runs, and watch its results.",
        content: "An automation runs a saved workflow or extraction for you when something happens. Set one up only after you have run the method by hand and checked its output against a source.\n\n**What can start a run**\n\n- **Folder watch:** a new file arrives in a folder you choose.\n- **Schedule:** a set time, such as every Monday at 9 am.\n- **API endpoint:** another system sends a request.\n- **Microsoft 365 intake:** mail or files arrive in a mailbox or OneDrive location that an administrator has connected. Not every Vandalizer site has it.\n\n**Walkthrough: proposals arriving in an Intake folder**\n\n1. Confirm the method. You have a saved extraction or workflow, and one manual run on a sample proposal gave values that matched the source.\n2. Ask chat: \"Run that workflow on every PDF added to my Intake folder and save the results to my Intake Results folder.\" You can also name file types to include, filenames to skip, the format of the results, and who should be emailed and when.\n3. Read the approval card. It shows the folder watched, the workflow or extraction to run, the file filters, the results destination and any recipients. Correct anything that is wider than you intended.\n4. Approve. The automation is created **Paused**, so nothing runs yet.\n5. Open **Automations** in the left sidebar, find it, review the same settings once more and switch it on.\n6. Test it with one sample file. Drop the file into the watched folder, then check the run in the activity list on the right: its status, each step and the result. Compare the values with the source as you would for a manual run.\n7. Look at the run history from time to time. Switch the automation off when the process changes or the folder is no longer used.\n\nYou can build the same thing without chat: **Automations → New**, choose **Folder Watch**, **Schedule** or **API Endpoint**, choose the workflow or extraction to run, then choose **Save paused** or **Create & enable**.\n\n**Things to decide before you switch it on**\n\n- Who can put files in the watched folder? Every file that arrives will be processed.\n- Where do results go, and who can see that place?\n- What happens when a file is unreadable or a run fails, and who will notice?\n- Does any step send something outside your office? Delivery needs its own authorization.\n\nAn automation repeats a method. It does not review the results. Decide who checks them and how often.\n\n**Practice:** For a process you have mapped, write the trigger, the saved method it starts, where results go, and the one check a person still performs on each result.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "You approve an automation that chat proposed. What state is it in, and what comes next?",
          "options": [
            {
              "text": "It is running, so files already in the folder have been processed.",
              "correct": false,
              "explanation": "The lesson says a chat-created automation starts Paused and nothing runs yet."
            },
            {
              "text": "It is Paused; review its settings in Automations, switch it on and test with one sample file.",
              "correct": true,
              "explanation": "The lesson says to review the settings, switch it on and check one test run against the source."
            },
            {
              "text": "It is Paused and can be switched on only by an administrator.",
              "correct": false,
              "explanation": "The lesson has you switch it on yourself from Automations after reviewing it."
            }
          ]
        },
      },
      {
        id: 'process_mapping.share-a-result-as-a-page',
        revision: 1,
        title: "Share a result as a Page",
        objective: "After this lesson, you'll be able to save a result as a Page, revise it, and choose who can read it.",
        content: "A Page is a saved, formatted report you can open, print and share by link. Use one when a result needs to reach someone who will not open your chat or your workflow, such as a summary for a PI or a status report for your director.\n\n**Three ways to make one**\n\n- Ask chat: \"Create a page that summarizes this award's key dates and budget by year.\" Chat shows a preview and waits for your approval before it saves the Page.\n- In chat, choose **Export → Save transcript as page** to keep a reply or a whole conversation.\n- On a completed workflow run, choose **Save as page**. A workflow's output settings can also create a Page after every run.\n\n**Revise it.** Ask chat for changes, such as \"move the budget table above the timeline\". Each change is saved as a new version, and earlier versions stay available.\n\n**Find it again.** Open **Files → Pages**. A project also lists the Pages created in it.\n\n**Choose who can read it**\n\nA new Page is private to you. As its owner you can:\n\n- share it with one of your teams, so members who are signed in can read it; or\n- publish a chosen version, which creates a public link that anyone holding it can open without signing in.\n\nPublishing is something you do yourself in the Page's **Share** dialog. Chat and workflows cannot publish for you. Later edits stay unpublished until you publish again, so readers keep seeing the version you chose. **Remove public link** turns the main link off. If you published a version as a separate link, remove each of those links too. Copies that someone has already downloaded or printed cannot be recalled.\n\n**Before you share**\n\n1. Check each figure and date on the Page against its source. A tidy layout does not make a value correct.\n2. Read the Page as its audience will. Sharing a Page does not give readers access to your source documents, but any text quoted on the Page goes wherever the Page goes.\n3. Decide whether a public link is appropriate at all. A team share is enough for most internal reports.\n\n**Limits:** a Page is a fixed document. It can have a linked table of contents and sections that expand, but not live filters, forms or scripts. Use **Print / Save as PDF** when someone needs a file.\n\n**Practice:** Choose one result from your mapped process that someone else needs to see. State who the reader is, whether you would use a team share or a public link, and two values you would check against the source before sharing.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "You publish version 2 of a Page, then edit it to make version 3. What do people with the public link see?",
          "options": [
            {
              "text": "Version 3, as soon as it is saved.",
              "correct": false,
              "explanation": "The lesson says later edits stay unpublished until you publish again."
            },
            {
              "text": "Nothing; editing a Page turns its public link off.",
              "correct": false,
              "explanation": "The link stays on until you choose Remove public link."
            },
            {
              "text": "Version 2, until you publish again.",
              "correct": true,
              "explanation": "The lesson says readers keep seeing the version you chose to publish."
            }
          ]
        },
      },
      {
        id: 'process_mapping.glossary-review',
        revision: 2,
        title: 'Glossary & Review',
        content: "**Input boundary:** the named documents, versions and workspace the task may use. A broad topic such as “all grants” is not a precise input set.\n\n**Operation:** a bounded action with an identifiable result, such as extracting a value, calculating a total or drafting a summary. Choose its implementation according to the information and checks it needs.\n\n**Evidence:** the source passages, configuration, intermediate results or execution status a reviewer uses to assess the output. A polished diagram is not execution evidence.\n\n**Checkpoint:** a decision placed before the action that depends on it. State the reviewer, evidence and permitted next step. If the product cannot enforce a pause there, separate the actions rather than assuming the diagram enforces it.\n\n**Exception path:** what happens when a required input or check is unavailable. Identify the blocked item, preserve useful completed work and name the decision needed to continue.\n\n**Handoff:** work passed to a named role with enough context to act. Preparing a handoff and actually sending it are different actions.\n\n**Stopping condition:** the point where the requested result is ready for its stated use, or where an unresolved issue prevents further work.\n\nBefore building, explain why your chosen method fits the repetition and output. Walk through a normal case and a failure case. Ask whether either can reach a consequential action without the required review. Revise that path before you create the workflow.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "If the product cannot enforce a pause at a checkpoint, what does the glossary advise?",
          "options": [
            {
              "text": "Rely on the diagram, since the checkpoint is drawn there.",
              "correct": false,
              "explanation": "The glossary says not to assume the diagram enforces the pause."
            },
            {
              "text": "Separate the actions so the dependent action happens on its own after review.",
              "correct": true,
              "explanation": "The glossary says to separate the actions rather than assume the diagram enforces the pause."
            },
            {
              "text": "Remove the checkpoint to keep the workflow simple.",
              "correct": false,
              "explanation": "The glossary treats a checkpoint as a decision placed before the dependent action."
            }
          ]
        },
      },
    ],
    xp: 100,
    icon: 'Search',
  },
  {
    id: 'workflow_design',
    number: 3,
    title: 'Workflow Design',
    subtitle: 'From Process Map to Pipeline Architecture',
    description: 'Map a familiar process into a workflow. Choose a task type for each step, decide how data moves between steps, and identify where a person needs to review the result.',
    objectives: [
      'Map process steps to specific Vandalizer task types',
      'Understand the extract-reason-deliver pattern \u2014 and when Extraction is the wrong first step',
      'Design workflows that support human review, not replace it',
    ],
    tips: [
      "Use the fewest operations that preserve the context and evidence the task needs",
      "Design output for the reviewer and inspect the actual result",
      "Separate steps when dependencies, reuse or review boundaries justify it; more steps do not guarantee better quality"
    ],
    lessons: [
      {
        id: 'workflow_design.from-process-map-to-workflow-architecture',
        revision: 3,
        title: 'From process map to workflow architecture',
        objective: 'After this lesson, you\'ll be able to map each step in a process to a specific Vandalizer task type.',
        content: "Start with a process you know, such as reviewing a proposal. List its steps and decide which need a human decision. Then map each AI-suitable step to a specific Vandalizer task type — turning your process map into a buildable architecture.\n\nThe mapping is straightforward:\n• \"Find specific fields in a document\" → Extraction task with an Extraction\n• \"Read a short or context-heavy document and answer a question about it\" → Prompt task with the document as its input (no Extraction first)\n• \"Analyze or summarize the extracted data\" → Prompt task\n• \"Compute, total, or apply rules\" → A permitted deterministic calculation with checked inputs, such as a calculator or authorized Code Execution task. Record an external calculation explicitly before a later model step relies on it\n• \"Check a document for specific sections or elements\" → Prompt task\n• \"Produce a formatted report or export\" → Document Renderer or Data Export\n• \"Compare this document to another\" → Add Document + Prompt task\n\nThe key insight: you're not starting from scratch asking \"what can this tool do?\" You're starting from your process and asking \"which tool handles this step?\"",
        variant: 'concept',
        knowledgeCheck: {
          "question": "A process step must total budget line items. Which approach does this lesson map that step to?",
          "options": [
            {
              "text": "A Prompt task asking the model to add the numbers.",
              "correct": false,
              "explanation": "The lesson maps “compute, total, or apply rules” to a deterministic calculation, not a Prompt."
            },
            {
              "text": "An Extraction task that returns the total as a field.",
              "correct": false,
              "explanation": "The lesson maps Extraction to finding specific fields, not computing totals."
            },
            {
              "text": "A permitted deterministic calculation with checked inputs.",
              "correct": true,
              "explanation": "The lesson maps computing and totaling to a deterministic calculation such as a calculator or authorized Code Execution."
            }
          ]
        },
      },
      {
        id: 'workflow_design.the-extract-reason-deliver-pattern',
        revision: 2,
        title: 'The extract-reason-deliver pattern',
        objective: 'After this lesson, you\'ll understand the most reliable workflow pattern for research administration and why it works.',
        content: "Follow the data through the design before you run it. If a step receives only an extracted table, it cannot reliably interpret a clause omitted from that table. A final report cannot recover evidence that no earlier step retained or supplied.\n\nThe current chat builder wires the first document-consuming step to workflow documents and later document-consuming steps to the previous step’s output. In the editor, input-source choices include Step Input (the immediately preceding output), Workflow Documents and Selected Document. Inspect the configured source for each step; do not infer it from the step’s name.\n\nChoose extraction when defined fields serve the task. A focused prompt over relevant source text may fit a context-dependent question without a separate extraction. Neither route is inherently more accurate for every document. Test the chosen input and output on representative cases, including a case where the omitted context matters.\n\nInspect pinned documents as well as documents selected for the current run. A workflow can include fixed inputs, so “run on this file” does not necessarily describe the complete input set. Remove unintended sources or explain why a required reference belongs in scope.\n\n**Practice:** A comparison step receives only five extracted values, but its question depends on an amendment paragraph. Identify the missing input and propose a reviewable configuration change before running.",
        variant: 'concept',
        diagram: 'extract-reason-deliver',
        knowledgeCheck: {
          "question": "A later step must interpret a clause omitted from the extracted table it receives. What should change?",
          "options": [
            {
              "text": "Its input must include the relevant source context, or the task must be narrowed.",
              "correct": true,
              "explanation": "The needed evidence must reach the operation that uses it."
            },
            {
              "text": "Nothing; later steps automatically know all original documents.",
              "correct": false,
              "explanation": "Configured inputs determine available context; the step name does not."
            },
            {
              "text": "Only the report’s font size.",
              "correct": false,
              "explanation": "Presentation cannot supply missing evidence."
            }
          ]
        },
      },
      {
        id: 'workflow_design.designing-for-your-reviewer',
        revision: 2,
        title: 'Designing for your reviewer',
        objective: 'After this lesson, you\'ll be able to design workflow output that makes human review fast rather than cumbersome.',
        content: "Here's a truth about AI in research administration: someone will always review the output. Maybe it's you, maybe it's a compliance officer, maybe it's a PI. Your workflow should make that review easy and efficient.\n\nDesign principles for reviewable output:\n\n• **Show your sources** — When the workflow extracts a budget figure, the output should make it easy to verify against the source document.\n• **Flag uncertainty** — If a field couldn't be found or the value seems unusual, the output should say so.\n• **Structure for scanning** — Make the source values, unresolved issues and required decisions easy to find. Scanning helps locate review work; it does not establish that every value is correct.\n• **Separate data from analysis** — Show the raw extracted data first, then the analysis or recommendations.\n\nThe workflow's job is not to eliminate review. It's to make review fast and focused.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "Which design choice does this lesson recommend for workflow output?",
          "options": [
            {
              "text": "Show sources, flag uncertainty and present raw extracted data before the analysis.",
              "correct": true,
              "explanation": "These are the lesson’s principles for making review fast and focused."
            },
            {
              "text": "Leave out unusual or missing values so the output looks clean.",
              "correct": false,
              "explanation": "The lesson says the output should flag missing or unusual values."
            },
            {
              "text": "Design the output so that no human review is needed.",
              "correct": false,
              "explanation": "The lesson says the workflow’s job is not to eliminate review."
            }
          ]
        },
      },
      {
        id: 'workflow_design.walkthrough-designing-a-compliance-review-pipeline',
        revision: 2,
        title: 'Walkthrough: Designing a compliance review pipeline',
        content: "There are different approval moments. Confirming creation permits the proposed workspace artifact to be created. Confirming a workflow run permits execution to start. A configured Approval step can pause an executing workflow for review before later steps continue. One does not substitute for the others.\n\nPlace the Approval step before the operation whose consequences require a decision. Configure the intended reviewer and clear instructions: what evidence to inspect, which discrepancies prevent approval and what the next step will do. Review timeout behavior too; a timeout action that approves automatically does not represent an explicit human decision.\n\nTest the boundary on training data. Confirm that the run reports a pending approval, the reviewer receives the relevant intermediate output and downstream work has not already occurred. Inspect what happens after approval and rejection. A gate drawn in a diagram or mentioned in a prompt is not proof of these behaviors.\n\nUse these three decisions with a concrete training run named “Subaward comparison — training,” paused at “Review source findings” before an internal memo step. These are examples, not requests to operate on a live run. An assigned reviewer or workflow manager must have permission to decide the actual review.\n\n**Approve:** The source findings match the assigned agreement, the missing effective date remains explicitly unresolved, and the later step only drafts an internal memo that preserves that uncertainty. Ask to approve this named paused run and step. Review the confirmation that says it will resume the workflow, then confirm only if that consequence is intended. Approval records a decision and requests resumption; inspect the actual run status and later output before calling it complete. If resumption fails after the decision was saved, inspect the recorded review instead of treating another click as a new authorization.\n\n**Reject:** The same paused run claims an effective date that the source does not establish, and its later memo would present that date as fact. Ask to reject this named run and step, recording the unsupported date as the reason. Inspect the rejection confirmation: this decision ends the run as failed rather than continuing it. Check the persisted review and run status. Rejection does not delete the findings or undo work completed before the pause.\n\n**Revise:** Before confirming a proposed run, you discover it names two documents when the assignment allows only the training agreement. Do not approve that proposal. Ask for only the assigned document and no execution yet; inspect the saved workflow’s fixed documents and the revised proposal before approving a new run. If a run has already executed or reached review, editing the workflow does not rewrite its recorded inputs or results. Preserve that history, resolve its pending decision, and prepare a separately inspected run only when repeating the work is appropriate.\n\nThe chat card’s “Cancel action” sends a cancellation request for the proposed action. It is not the same as rejecting a workflow’s pending review, stopping an already running job, or rolling back a completed change. Read the resulting status and inspect saved work before retrying.\n\nIf the required pause is not supported or cannot be verified for the design, end the automated portion before the consequential action and handle the next action separately. Preserve unresolved work instead of describing it as completed.\n\n**Practice:** A design formats a report, sends it and then asks for approval. Move the review before sending and specify the artifact, recipient and unresolved issues the reviewer must inspect.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "Where should you place a configured Approval step in a workflow?",
          "options": [
            {
              "text": "After the send, so the reviewer can see what went out.",
              "correct": false,
              "explanation": "The lesson’s practice moves review before sending."
            },
            {
              "text": "Before the operation whose consequences require a decision.",
              "correct": true,
              "explanation": "The lesson says to place the Approval step before the consequential operation."
            },
            {
              "text": "Anywhere, because confirming the workflow run already counts as approval.",
              "correct": false,
              "explanation": "The lesson says run confirmation and an Approval step are different approvals and one does not substitute for the other."
            }
          ]
        },
      },
      {
        id: 'workflow_design.when-to-split-when-to-combine',
        revision: 2,
        title: 'When to split, when to combine',
        content: "Choose step boundaries for a reason. Split operations when an intermediate result needs inspection, a different kind of processing is required or a decision must occur before the next action. A separate step can make a mistake easier to locate, but more steps also add configuration and data connections to check.\n\nA small focused operation may belong in one step when its input, output and evidence remain clear. Do not automatically prepend extraction to a context-dependent question, and do not automatically combine extraction, interpretation and release into one prompt. Evaluate whether the chosen boundary makes the result easier to test and supervise.\n\nEach new connection has a contract: which fields or text are passed, what happens to missing values and how the next operation recognizes failure. If a formatter turns an error message into a polished report, the design has hidden a failure rather than handled it.\n\nTest one normal input and one failure case at the proposed boundary. Check that the failure remains visible and prevents any dependent action that requires success. Reusing an earlier intermediate result after editing its producing step needs a fresh check of compatibility.\n\n**Practice:** Explain whether extraction and arithmetic should be separate in a budget-summary design. Name the intermediate evidence you need and how missing input should affect the calculation.",
        variant: 'insight',
        diagram: 'step-granularity',
        knowledgeCheck: {
          "question": "According to this lesson, when is splitting operations into separate steps justified?",
          "options": [
            {
              "text": "Always, since more steps always improve quality.",
              "correct": false,
              "explanation": "The lesson says more steps also add configuration and connections to check."
            },
            {
              "text": "Only when every operation uses a different document.",
              "correct": false,
              "explanation": "The lesson gives reasons based on inspection, processing type and decisions, not document count."
            },
            {
              "text": "When an intermediate result needs inspection, different processing is required or a decision must come first.",
              "correct": true,
              "explanation": "The lesson names these as reasons to split operations."
            }
          ]
        },
      },
      {
        id: 'workflow_design.steps-and-tasks',
        revision: 1,
        title: 'Steps and tasks: what runs in order, what runs together',
        objective: 'After this lesson, you\'ll be able to decide which tasks can share a step and which need a later step.',
        content: "A workflow has two levels, and they behave differently.\n\n**Steps run in order.** A workflow is a list of steps. Step 2 starts only after step 1 has finished, and it can use step 1’s output as its Step Input.\n\n**Tasks in a step run at the same time.** A step holds one or more tasks. In the editor, **ADD STEP** adds a step. On a step’s **Tasks** tab, **ADD A TASK** adds another task to that step. Every task in a step gets the same input, set once on the step’s **Input** tab. (Rarely, a task needs its own source: a task’s **Advanced** settings have “Give this task a different input from the rest of the step”.) The tasks start together and cannot see each other’s results. The step waits for all of them, then collects their outputs into one list, in the order the tasks are listed. That list is what the next step receives. A step with one task passes that task’s output straight through, not as a list of one. The step’s **Output** tab describes this for the tasks you have added.\n\nSo ask one question about any two tasks: does one need the other’s result?\n• No → they can share a step.\n• Yes → the task that needs the result goes in a later step.\n\n**When tasks can share a step.** These examples use a fictional proposal, the Maple Hollow soil study.\n• *Independent checks on one document.* One task lists each budget category with its stated amount. One checks whether the required sections are present. One writes a short summary of the aims. All three read the same proposal and none needs another’s answer, so they fit in one step.\n• *Different groups of fields.* One Extractions task pulls the people and dates. Another pulls the budget figures. Both read the same proposal, so they can run in one step instead of one after the other.\n\n**When a task needs a later step.** A Prompts task that drafts a review memo from those checks needs their results first. Put it in the next step. In the same step it would run alongside the checks and never see what they found.\n\nRunning tasks together can shorten the wait. It does not shorten your review: inspect each task’s output. If one task fails, the step fails and the run stops there. Tasks that already finished are not undone. The server limits how many tasks run at once, so a step with many tasks may work through them a few at a time. Their outputs are still collected in the listed order.\n\n**Practice:** Think of a review you do on one document and list three things you check. Which of them need another check’s result, and which could run side by side?",
        variant: 'concept',
        diagram: 'steps-and-tasks',
        knowledgeCheck: {
          "question": "A workflow for a fictional progress report has three tasks. Task A extracts the award number. Task B summarizes the accomplishments section. Task C drafts a cover note that quotes the award number Task A found. How should you sort them into steps?",
          "options": [
            {
              "text": "Put all three tasks in one step.",
              "correct": false,
              "explanation": "Tasks in one step run at the same time and cannot see each other’s results, so Task C would never receive the award number."
            },
            {
              "text": "Put A and B in step 1, and C in step 2.",
              "correct": true,
              "explanation": "A and B both read the report and neither needs the other, so they can share a step. C needs A’s result, so it goes in the next step."
            },
            {
              "text": "Put A and C in step 1, and B in step 2.",
              "correct": false,
              "explanation": "Task C would run at the same time as Task A, before the award number exists. The task that needs a result goes in a later step."
            }
          ]
        },
      },
      {
        id: 'workflow_design.worked-example-designing-subaward-intake',
        revision: 2,
        title: 'Worked example: designing subaward intake',
        content: "Consider a fictional subaward review. The assigned sources are a training agreement and the specified reference terms. The requested output is an internal deviation brief for the subaward officer. Updating a tracking system or contacting another institution is outside this design.\n\nFirst, identify the parties, amount, period and relevant terms with source support. Choose structured extraction for repeated fields, but retain the context needed to interpret exceptions. Do not assume a long agreement becomes safer to analyze simply because it was reduced to a few values.\n\nNext, compare the supplied terms with the specified reference. Make sure that comparison step actually receives both the agreement evidence and reference terms. Mark ambiguity as unresolved; the task is to prepare a comparison, not issue an institutional approval.\n\nThen format a brief that separates the source facts, possible deviations and questions for the reviewer. End before any external release. If the design later includes a release operation, add and verify the required approval boundary before it.\n\n**Practice:** Critique a proposal that compares extracted terms without supplying the reference document, then sends a “compliant” report automatically. Identify the missing data connection and the missing decision. Revise both before creation or execution.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "A design compares extracted terms without the reference document, then auto-sends a “compliant” report. What is missing?",
          "options": [
            {
              "text": "The reference terms as an input to the comparison, and a decision before any release.",
              "correct": true,
              "explanation": "The lesson identifies both the missing data connection and the missing decision."
            },
            {
              "text": "A longer list of extraction fields.",
              "correct": false,
              "explanation": "More fields do not supply the reference terms or add a review decision."
            },
            {
              "text": "Nothing, if the extracted values are accurate.",
              "correct": false,
              "explanation": "The lesson says the comparison must receive the reference terms and release needs an approval boundary."
            }
          ]
        },
      },
      {
        id: 'workflow_design.chat-driven-workflow-design-v5-0',
        revision: 2,
        title: 'Chat-driven workflow design (v5.0)',
        objective: 'After this lesson, you\'ll be able to design and dispatch workflows from conversation, using the agent as a design partner.',
        content: "In Vandalizer 5.0, you don't have to translate your process map into a workflow by yourself. The agent can help.\n\n**Design in chat.** Describe the process in plain English: *\"I need a 3-step workflow for subaward review. Step 1 extracts parties, amounts, and compliance terms. Step 2 analyzes key obligations. Step 3 formats a compliance summary.\"* The agent proposes an architecture. Check whether each task type fits its input and purpose, then inspect and refine the saved configuration in the editor.\n\n**Dispatch from chat.** Once built, you don't navigate to the workflow every time — you just ask: *\"Run the subaward review on this agreement.\"* Check the named workflow and intended input before confirming the run. Inspect its actual status and results. A configured Approval step can pause for review before later work; inspect the reviewer, placement and timeout settings rather than assuming every run has that boundary.\n\n**Build faster with propose-then-refine.** For extractions specifically, you can say *\"Propose an extraction set for NIH R01 proposals based on this document\"* and the agent analyzes the document, suggests fields, and creates the template on confirmation. Review the proposed fields and inspect the saved settings; no fixed time saving is established.\n\nThe trade-off is still the same as any AI output: the agent's proposal is a starting point, not the final design. Use it to skip boilerplate, then apply your expertise to the parts that matter.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "How should you treat a workflow architecture the agent proposes in chat?",
          "options": [
            {
              "text": "As the final design, since the agent built it from your description.",
              "correct": false,
              "explanation": "The lesson says the agent’s proposal is a starting point, not the final design."
            },
            {
              "text": "As a guarantee that every run includes an approval step.",
              "correct": false,
              "explanation": "The lesson says to inspect for an Approval step rather than assume every run has one."
            },
            {
              "text": "As a starting point to check and refine in the editor.",
              "correct": true,
              "explanation": "The lesson says to check each task type and refine the saved configuration."
            }
          ]
        },
      },
      {
        id: 'workflow_design.glossary-review',
        revision: 2,
        title: 'Glossary & Review',
        content: "These are the design decisions you'll face for every workflow you build. You've seen them applied in the compliance review walkthrough — use this as a reference when designing your own pipelines.\n\nStep granularity — How many steps should your workflow have? Each step should do one clear thing. If you can't describe a step's purpose in one sentence, split it.\n\nTask type selection — Choose the simplest task type that gets the job done. If you need structured data from a document, use Extraction — don't write a Prompt asking the LLM to produce JSON. If you need a judgement or a narrative about a short document, a Prompt reading the document itself is usually the simpler tool. Extraction is a choice, not a mandatory first step.\n\nData flow — Inspect the saved input source for each step and any task override. Step Input uses the previous output; Workflow Documents supplies the run's documents; a Selected Document supplies that configured source. Later steps do not automatically receive all original context. Keep required references available to the operation that needs them.\n\nHuman checkpoints — Place the required review before the action whose consequences depend on it. Reviewing a final internal draft may be appropriate; reviewing after a send cannot prevent that send. Configure and test a supported pause or keep the later action separate. A written request for approval is not itself a runtime gate.\n\nError tolerance — What happens if the LLM extracts a field incorrectly? Design your workflow so errors are visible in the output, not hidden. Show source data alongside conclusions.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "Per the glossary, what does a step receive when its input source is Step Input?",
          "options": [
            {
              "text": "The previous step’s output.",
              "correct": true,
              "explanation": "The glossary says Step Input uses the previous output."
            },
            {
              "text": "All of the run’s original documents and context.",
              "correct": false,
              "explanation": "The glossary says later steps do not automatically receive all original context."
            },
            {
              "text": "Every document in the workspace.",
              "correct": false,
              "explanation": "Inputs come from the saved input source, not the whole workspace."
            }
          ]
        },
      },
    ],
    xp: 100,
    icon: 'Compass',
  },
  {
    id: 'extraction_engine',
    number: 4,
    title: 'Extraction Engine',
    subtitle: 'Master the Extraction Pipeline',
    description: "Use the assigned NIH R01 proposal to build the original course’s 15-field base, with optional 20- and 25-field enrichment. Inspect source-supported values across budget, personnel, aims and compliance sections.",
    objectives: [
      'Add the sample NIH R01 proposal to your workspace',
      'Create an Extraction with 15+ fields covering all document sections',
      'Extract each budget category as its own field, plus personnel, aims, and compliance fields',
    ],
    tips: [
      "Use the saved challenge criteria to distinguish required work from optional enrichment",
      "Allowed values constrains categories; compare the returned category with source evidence",
      "Use Optional when absence is legitimate; multiple possible people do not by themselves make a personnel field optional"
    ],
    lessons: [
      {
        id: 'extraction_engine.one-pass-vs-two-pass-extraction',
        revision: 2,
        title: 'One-pass vs. two-pass extraction',
        objective: 'After this lesson, you\'ll know when to use two-pass vs. consensus extraction and what quality tradeoff you\'re making.',
        diagram: 'extraction-output-example',
        content: "An extraction strategy controls how the engine attempts the task. It does not establish that the returned values are true. Start with the source, field meanings and a small set of checked examples; then compare the available configurations against those examples.\n\nOne-pass mode uses a configured extraction pass for each document and field group. Two-pass mode first produces a draft, then attempts refinement. Each pass can use its own configured model and reasoning settings. Do not assume both passes use the same model, or that a mode label describes every setting in the saved extraction.\n\nA second pass can help, but it can also retain or introduce an error. In the current engine, refinement failure can return the first-pass draft. A completed result therefore does not prove that two successful passes independently verified each value. Inspect the output and any available run information; source-check consequential values regardless of mode.\n\nField grouping, repetition, image handling and retries can affect the number of calls and resource use. Compare observed accuracy, unresolved values, time and usage on the same representative examples. Avoid promising a fixed cost ratio or choosing the most elaborate configuration without evidence.\n\n**Practice:** Two configurations return the same budget. Both selected the annual amount when the task requires the total project amount. Explain why changing the number of passes alone does not resolve the field-definition error.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "Both extraction modes return the wrong annual budget. What should you check first?",
          "options": [
            {
              "text": "Use more passes until the answers agree.",
              "correct": false,
              "explanation": "Agreement can preserve the same misunderstanding. Check the task and source before adding calls."
            },
            {
              "text": "Clarify the requested budget scope, then rerun and compare the result with the source.",
              "correct": true,
              "explanation": "The field definition must identify the intended amount. A new result needs its own source check."
            },
            {
              "text": "Accept the two-pass answer because refinement guarantees correctness.",
              "correct": false,
              "explanation": "Refinement can fail or repeat an error; the returned value still needs evidence."
            }
          ]
        },
      },
      {
        id: 'extraction_engine.configuring-fields-for-accuracy',
        revision: 2,
        title: 'Configuring fields for accuracy',
        objective: 'After this lesson, you\'ll be able to configure extraction fields that minimize hallucinations and missed values.',
        content: "A field needs a meaning that a reviewer can check. “Budget” could mean annual direct costs, total direct costs or total project costs including indirect costs. Name the intended amount, period and unit. “PI Name” distinguishes the investigator from a grants officer named elsewhere in the proposal.\n\nAllowed values constrain a category to an authored set. They help control output shape; they do not prove that the selected label matches the source. A model can choose an allowed but incorrect value. Inspect the underlying statement as well as the returned label, and check behavior on the actual configured route.\n\nOptionality describes whether the task permits a value to be absent. It is not a guarantee against invented answers. Conversely, a required field can still be missing or unsupported in the source. Keep that absence visible as a problem to resolve; do not force a plausible value merely to fill every cell. The structured extraction schema can represent null values, so a well-formed response can still be incomplete.\n\nFor a Yes/No question, missing evidence is not automatically No. Decide what counts as support for each category and how an absent statement will be represented. If the task permits an explicit unknown category, define its meaning. Otherwise preserve the unresolved value and explain the gap rather than silently changing the required categories.\n\n### What chat creates and what you inspect in the editor\n\nThe current document-based creation tool reads the selected source and discovers candidate field names before its confirmation preview. It can create a reusable template from that discovered proposal. This route does not accept your full field-by-field Optional and Allowed values configuration as an authored schema. Asking for those settings in prose is not proof they were stored. Review the proposed source, name and fields, then inspect the saved template.\n\nIn the extraction editor, open the field’s settings to edit its meaning and inspect **Optional** and **Allowed values**. Use that supported route to correct an ambiguous field, set the permitted absence behavior and define category choices. Reopen or reread the saved field after editing to establish what will actually run. Do not increase the field count to compensate for a missing setting.\n\nFor example, define “Full project requested amount, USD, including indirect costs” rather than “Budget,” and check which source amount answers it. For an animal-use category, use only the task’s permitted categories and keep missing support unresolved. An Optional setting, an allowed category or a syntactically valid value does not establish source truth. Run the saved revision and compare the returned value with the relevant passage; preserve both the earlier result and the checked repair.\n\n**Practice:** Rewrite “Animals” as a question about the assigned proposal’s vertebrate-animal use. Name the source statement that would establish Yes or No, and describe what you would record if neither is supported.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "A required compliance statement is absent. Which response preserves the evidence?",
          "options": [
            {
              "text": "Return No because the document did not say Yes.",
              "correct": false,
              "explanation": "Absence of a statement does not necessarily establish the negative category."
            },
            {
              "text": "Keep the value unresolved and identify the missing source support.",
              "correct": true,
              "explanation": "A required answer still needs evidence. Required does not authorize guessing."
            },
            {
              "text": "Mark the field optional and assume any returned answer is safe.",
              "correct": false,
              "explanation": "Optionality concerns permitted absence; it does not validate the model’s answer."
            }
          ]
        },
      },
      {
        id: 'extraction_engine.build-a-comprehensive-extraction',
        revision: 2,
        title: 'Build a comprehensive extraction',
        content: "Keep the original course's saved challenge requirements: its base asks for an extraction with at least 15 fields. Additional field-count enrichment does not replace source accuracy.\n\n1. Create or expand the assigned extraction to at least 15 relevant fields. Cover the requested sections without adding meaningless fields solely to increase the count.\n2. Use precise field names and extraction instructions to distinguish budget categories, periods and personnel roles. Arrange related fields together for readability; order alone does not guarantee a particular runtime grouping.\n3. For a genuinely categorical field, open its settings and enter the supported categories in **Allowed values**. Commit the edit and inspect the saved setting. A permitted category is not proof that the source supports the returned answer.\n4. Use **Optional** when absence is legitimate under the field's meaning. This setting affects validation treatment; it cannot prove an unresolved value is absent from the document. Multiple possible people do not by themselves make a personnel field optional.\n5. Run on the assigned readable source and inspect each relevant result and supporting passage. Preserve missing or ambiguous values explicitly.\n6. Repair the specific field definition or source problem, save the change and run again. Compare the new output with both the original failure and source before claiming improvement.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "When does this lesson say you should mark a field Optional?",
          "options": [
            {
              "text": "Whenever several people could be the answer.",
              "correct": false,
              "explanation": "The lesson says multiple possible people do not by themselves make a personnel field optional."
            },
            {
              "text": "When absence is legitimate under the field’s meaning.",
              "correct": true,
              "explanation": "The lesson says to use Optional when absence is legitimate under the field’s meaning."
            },
            {
              "text": "To prove that an unresolved value is absent from the document.",
              "correct": false,
              "explanation": "The lesson says this setting cannot prove a value is absent from the document."
            }
          ]
        },
      },
      {
        id: 'extraction_engine.when-to-use-consensus-repetition',
        revision: 2,
        title: 'When to use consensus repetition',
        content: "Repetition compares multiple attempts at the same extraction. In the current engine, consensus starts with two attempts. If their normalized answers agree, it can return that result without a third attempt. A disagreement can trigger another attempt and field-level voting. Failure handling can also affect how many usable attempts remain.\n\nThis is not a promise of exactly three calls or a fixed three-times cost. Each attempt can itself use multiple passes and field groups. Inspect the effective configuration and observed usage when deciding whether the additional work is justified.\n\nAgreement is a signal about consistency, not independent confirmation of the source. Repeated attempts can share the same ambiguous instruction, miss the same paragraph or choose the same unsupported value. A voted answer still needs comparison with the document. For a consequential amount or compliance category, identify the supporting passage and resolve any conflict before accepting it.\n\nStart by fixing the source and field definition. Then compare repetition with a simpler configuration on representative examples, including missing information and conflicting amounts. Record which errors improved, which remained and what the extra work cost. Retain the option to leave a result unresolved rather than treating consensus as permission to release it.\n\n**Practice:** Two attempts agree on a plausible date that appears nowhere in the assigned source. Decide what evidence would be needed before accepting it.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "Two attempts agree on a date that appears nowhere in the source. What does their agreement establish?",
          "options": [
            {
              "text": "That the date is correct, because consensus confirms it.",
              "correct": false,
              "explanation": "The lesson says agreement is not independent confirmation of the source."
            },
            {
              "text": "That the result can be released without review.",
              "correct": false,
              "explanation": "The lesson says consensus is not permission to release a result."
            },
            {
              "text": "Only consistency; the date still needs a supporting passage before it is accepted.",
              "correct": true,
              "explanation": "The lesson says agreement signals consistency, and a voted answer still needs comparison with the document."
            }
          ]
        },
      },
      {
        id: 'extraction_engine.worked-example-fixing-a-weak-field-list',
        revision: 2,
        title: 'Worked example: fixing a weak field list',
        content: "Consider a practice case where “Budget” returns Year 1 direct costs, while the task requires the total for the full project including indirect costs. First inspect the source and establish what the returned amount actually represents. Do not treat a neat number or a matching currency symbol as proof of the requested meaning.\n\nRepair the definition to state the period and included cost categories. If the source does not explicitly provide the required total, do not describe an inferred sum as an extracted quotation. Record that limitation and use a separately checked calculation only when the task permits it. Keep the original field revision and result so the reason for the change remains visible.\n\nSave the revised extraction, inspect it, and run that revision on the same assigned source. Compare the new amount, unit and period with the source. Check the other required fields as well; a narrow repair does not establish that the rest of the output remains correct. Record remaining disagreements or missing values explicitly.\n\nThe useful evidence is the error you identified, the actual saved change, the linked new run and your source-based acceptance or further-repair decision. A setting change, an increased field count or a claim that quality improved is insufficient without that comparison. Do not invent a successful result for an illustrative repair.\n\n**Practice:** A new field returns a different budget after your edit. Describe the check that distinguishes a genuine correction from merely a different answer.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "After editing a field, a new run returns a different budget. What shows it is a genuine correction?",
          "options": [
            {
              "text": "Comparing the new amount, unit and period with the source, and checking the other fields too.",
              "correct": true,
              "explanation": "The lesson says to compare the new result with the source and recheck the other required fields."
            },
            {
              "text": "The amount changed, which proves the edit worked.",
              "correct": false,
              "explanation": "The lesson distinguishes a genuine correction from merely a different answer."
            },
            {
              "text": "The assistant reports that quality improved.",
              "correct": false,
              "explanation": "The lesson says a claim that quality improved is insufficient without a source comparison."
            }
          ]
        },
      },
      {
        id: 'extraction_engine.glossary-review',
        revision: 2,
        title: 'Glossary & Review',
        content: "**Structured output:** A response constrained to an expected shape or set of categories. It can still contain null, incomplete or incorrect values. Validate meaning against the source after checking shape.\n\n**Reasoning settings:** Model and pass configuration that can affect how an extraction is attempted. Effective behavior depends on the selected model and route. Do not treat a thinking label as an accuracy score or as evidence that a person reviewed the output.\n\n**Field grouping:** The extraction engine can divide requested keys into groups when its chunking setting is enabled with a positive group size. It is not automatically triggered by every long field list, and it is different from splitting document text into retrieval chunks. Inspect the active setting and test interactions between related fields.\n\n**Consensus:** Comparison and voting across repeated attempts. Agreement does not replace source support. Observe actual call and usage behavior instead of assuming a fixed number of attempts.\n\n**Source reference:** A passage or location associated with a value. Check both that the passage belongs to the assigned source and that it supports the exact value and interpretation. The presence of a citation is not enough.\n\n**Verified test case:** In the chat verification flow, proposing a test case runs an extraction and opens a guided verification session. The test case is created after the learner finalizes that review. Opening a session or an assistant saying “looks right” does not itself establish verified expected values or certification credit.\n\n**Practice:** Explain the difference between an extraction result, a completed verification session and evidence that a certification outcome has been met.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "In the chat verification flow, when is a verified test case actually created?",
          "options": [
            {
              "text": "When the assistant says the values look right.",
              "correct": false,
              "explanation": "The glossary says an assistant saying “looks right” does not establish verified values."
            },
            {
              "text": "As soon as the verification session opens.",
              "correct": false,
              "explanation": "The glossary says opening a session does not itself create the test case."
            },
            {
              "text": "After the learner finalizes the verification review.",
              "correct": true,
              "explanation": "The glossary says the test case is created after the learner finalizes that review."
            }
          ]
        },
      },
    ],
    xp: 150,
    icon: 'FlaskConical',
  },
  {
    id: 'multi_step',
    number: 5,
    title: 'Multi-Step Workflows',
    subtitle: 'Chain Steps Together',
    description: 'Build a multi-step pipeline using a sample subaward agreement between University of Idaho and Boise State. Extract parties and terms, analyze obligations, then format a compliance summary.',
    objectives: [
      "Prepare and inspect the assigned subaward agreement",
      "Build the original three-step pipeline using Extractions, Prompts and Format",
      "Inspect configured inputs and actual intermediate and final output"
    ],
    tips: [
      "Check parties, terms and amounts against the assigned source",
      "Require source support for obligations and deadlines; preserve unresolved points",
      "The Format task is the Formatter operation named in the saved criteria; formatting must preserve qualifications"
    ],
    lessons: [
      {
        id: 'multi_step.how-steps-chain-together',
        revision: 2,
        title: 'How steps chain together',
        objective: 'After this lesson, you\'ll understand how data flows between steps in a multi-step workflow.',
        diagram: 'workflow-result-example',
        content: "A workflow connects operations, but the diagram alone does not establish their input data. Inspect the saved input-source settings and the outputs of an actual run. A later step cannot safely rely on a clause that was omitted from the material it received.\n\nThe available source choices include Step Input (the immediately preceding output), Workflow Documents and Selected Document. The engine can combine configured sources into labeled sections; it does not automatically combine every earlier result or supply all files in your workspace. A simple chain commonly passes the previous output forward, while the document trigger supplies the workflow documents. Verify the saved choices instead of assuming that every workflow uses those defaults.\n\nInput normally belongs to the step. Tasks within that step receive the step’s payload, with advanced task overrides available for cases that need a different source. Keep those distinctions visible when tracing a design. An operation’s name is not proof of its configured input.\n\nFor each step, identify the source, the requested transformation and the output the next step needs. Then inspect those same boundaries in the saved run. Check document identity as well as the content: a plausible result from an unrelated source does not establish correct chaining.\n\n**Practice:** A deadline-analysis step receives only a terms table, but the reporting exception is in a paragraph omitted from that table. Identify the missing input before running the analysis.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "A deadline step needs a clause absent from its received table. What should you do?",
          "options": [
            {
              "text": "Assume the step can see every document uploaded to the workspace.",
              "correct": false,
              "explanation": "Workspace presence does not establish that the step received the source."
            },
            {
              "text": "Inspect and correct the configured inputs so the required clause is available, then verify the run.",
              "correct": true,
              "explanation": "Data must be supplied through the configured source choices and checked in execution."
            },
            {
              "text": "Rename the step to include the clause title.",
              "correct": false,
              "explanation": "A name does not change the data supplied to the step."
            }
          ]
        },
      },
      {
        id: 'multi_step.the-prompt-node-reasoning-over-data',
        revision: 2,
        title: 'The Prompt node: reasoning over data',
        objective: 'After this lesson, you\'ll know when to use an Extraction task vs. a Prompt task and why the distinction matters.',
        content: "A Prompt step interprets the context supplied to it. It can summarize terms, compare a value with a supplied rule or explain a discrepancy. It cannot establish an institutional policy, missing clause or authorization merely because its instruction asks for a confident answer.\n\nDescribe the task, relevant inputs, expected output and limits. For the subaward exercise, request an obligation list with the responsible party, triggering condition, deadline wording and supporting passage. Require uncertain dates or ambiguous responsibility to remain unresolved. If an exact date must be calculated, supply the applicable rule and starting event and check that calculation separately.\n\nA useful instruction distinguishes source statements from interpretations. For example: “Use only the supplied agreement and reference rule. Quote the term supporting each obligation. Label an inference, identify missing information, and do not invent our institution’s standard policy.” A citation must still be checked for both source identity and actual support.\n\nA Prompt can receive document context directly when that suits the task. Extraction is useful when defined fields preserve what the interpretation needs, but it is not mandatory before every prompt. Choose the route that keeps necessary context reviewable, and test a case where omitted context would change the answer.\n\n**Practice:** Replace “tell me if this agreement complies” with a bounded question and the exact evidence needed to answer it.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "The agreement states quarterly reporting but supplies no institutional comparison policy. What should the analysis say?",
          "options": [
            {
              "text": "Quarterly reporting is stricter than the institution’s normal schedule.",
              "correct": false,
              "explanation": "That comparison requires a supplied policy or other authorized reference."
            },
            {
              "text": "Report the supported obligation and identify that the comparison policy is missing.",
              "correct": true,
              "explanation": "The step can distinguish a source fact from a comparison it cannot establish."
            },
            {
              "text": "Choose a likely institutional standard from general knowledge.",
              "correct": false,
              "explanation": "A plausible policy is not evidence for this task."
            }
          ]
        },
      },
      {
        id: 'multi_step.build-a-3-step-analysis-workflow',
        revision: 2,
        title: 'Build a 3-step analysis workflow',
        content: "Build the original course's three-step workflow on its assigned subaward document. Keep its saved challenge and optional star requirements; the guidance below does not change them.\n\n1. Add three steps to a new workflow. For the first, choose **Extractions**, then select an extraction template with relevant parties, terms and amounts.\n2. For the second, choose **Prompts** and write bounded instructions to analyze those extracted facts. Require explicit uncertainty for obligations or deadlines the source does not establish.\n3. For the third, choose **Format** and write the desired report template. This is the Formatter operation named in the original course.\n4. Inspect each step's input settings and any task override. Connect the second step to the intended first-step result and the third to the intended analysis. Do not assume a step can recover source context that was omitted earlier.\n5. Select the assigned document, confirm the complete input scope and run the saved workflow.\n6. Review the recorded intermediate and final outputs against the source. Check that formatting preserves qualifications and does not turn an unresolved obligation into a confident instruction.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "What should you check in the final formatted output of this three-step workflow?",
          "options": [
            {
              "text": "Only that the layout looks polished.",
              "correct": false,
              "explanation": "The lesson asks you to review outputs against the source, not just appearance."
            },
            {
              "text": "That formatting preserved qualifications and did not turn unresolved obligations into confident instructions.",
              "correct": true,
              "explanation": "The lesson’s last step asks you to check exactly this against the source."
            },
            {
              "text": "Nothing, because a Format step cannot change content.",
              "correct": false,
              "explanation": "The lesson warns that formatting can turn an unresolved obligation into a confident instruction."
            }
          ]
        },
      },
      {
        id: 'multi_step.design-principle-separate-reading-from-reasoning',
        revision: 2,
        title: 'Design principle: separate reading from reasoning',
        content: "Separating source reading, interpretation and presentation can make an error easier to locate. It does not guarantee a better answer than a simpler route. Each extra boundary can lose context, change meaning or add resource use.\n\nUse a separate extraction when fixed fields are useful and preserve the evidence needed downstream. A short or context-dependent task may be better served by a focused Prompt over the relevant document. The important question is whether the chosen design makes its inputs, assumptions and results inspectable. Do not add steps only to match a diagram from another use case.\n\nDecide where a substantive check belongs. An intermediate table might need source verification before it becomes the basis for analysis. A recommendation might need a reviewer decision before an external action. A lesson telling you to inspect the table is not an implemented runtime pause; configure and test an approval boundary when continued execution must wait.\n\nCompare designs using representative cases, including missing context and conflicting terms. Record observed differences in accuracy, unresolved issues and resource use. If a simple route preserves the required evidence and meets the task, extra stages need a specific justification.\n\n**Practice:** Name one boundary that would help diagnose an error in your subaward task and one extra step that would add no useful check.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "Does separating reading, interpretation and presentation into steps guarantee a better answer?",
          "options": [
            {
              "text": "No; it can make errors easier to locate, but each boundary can lose context or add resource use.",
              "correct": true,
              "explanation": "The lesson says separation does not guarantee a better answer than a simpler route."
            },
            {
              "text": "Yes, because more stages always improve accuracy.",
              "correct": false,
              "explanation": "The lesson says extra stages need a specific justification."
            },
            {
              "text": "Yes, as long as the steps match a diagram from another use case.",
              "correct": false,
              "explanation": "The lesson says not to add steps only to match a diagram from another use case."
            }
          ]
        },
      },
      {
        id: 'multi_step.worked-example-watching-data-flow-through-three-steps',
        revision: 2,
        title: 'Worked example: watching data flow through three steps',
        content: "Consider an illustrative subaward chain. The extraction returns parties, project period and the phrase “quarterly reports.” The Prompt then states a precise first-report date and says that the schedule is stricter than the institution’s standard. The Formatter presents both claims in a polished obligations table.\n\nTrace those claims backward. A reporting frequency alone may not establish a deadline without the starting event, due-date convention and applicable exception. The comparison with an institutional standard requires that reference policy. If those inputs were not supplied, the Prompt has gone beyond the available evidence. Formatting the claims does not make them better supported.\n\nRepair the relevant boundary. Preserve the exact reporting clause and any exception, supply an authorized reference rule when comparison is part of the task, and constrain the Prompt to distinguish supported terms from unresolved questions. Do not invent a missing rule just to complete the example. Inspect the saved change and rerun the assigned document.\n\nCompare the new intermediate analysis with the source before inspecting the final summary. Then verify that the Formatter retained the uncertainty and supporting context instead of turning a qualified statement into a definitive date or compliance conclusion. Record your decision to accept, revise or leave the result unresolved.\n\n**Practice:** Write the evidence you would need to establish the first reporting deadline, without calculating or inventing it from the frequency alone.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "The Prompt states a precise first-report date based only on “quarterly reports.” What does the lesson conclude?",
          "options": [
            {
              "text": "The date is supported because the Formatter displayed it in a table.",
              "correct": false,
              "explanation": "The lesson says formatting a claim does not make it better supported."
            },
            {
              "text": "Quarterly reporting always implies a fixed calendar date.",
              "correct": false,
              "explanation": "The lesson says frequency alone may not establish a deadline without other inputs."
            },
            {
              "text": "The Prompt went beyond the evidence, since the starting event and due-date rules were not supplied.",
              "correct": true,
              "explanation": "The lesson traces the claim back and finds the needed inputs were missing."
            }
          ]
        },
      },
      {
        id: 'multi_step.glossary-review',
        revision: 2,
        title: 'Glossary & Review',
        content: "**Input source:** The saved context supplied to a step. Step Input means the immediately preceding output; Workflow Documents rereads the source. Inspect task overrides as well as the step configuration.\n\n**Intermediate output:** A saved result at a workflow boundary. It helps locate an omission or unsupported claim. An intact connection does not establish that the interpretation is correct.\n\n**Prompt and Formatter:** Model transformations of supplied context. Check facts, citations and uncertainty after each transformation, including any post-process prompt. A polished result is not independent source verification.\n\n**Connected execution:** One approved revision, assigned source, intermediate results and final output. A diagram or collection of unrelated runs cannot replace that evidence.\n\n**Recovery:** Inspect the saved run and successful outputs before repeating work. A lost chat reply does not establish that execution failed. Stop or cancellation is not rollback. Do not repeat completed external actions to obtain a cleaner run history.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "The chat reply is lost during a workflow run. What does the glossary say?",
          "options": [
            {
              "text": "A lost reply does not establish that execution failed; inspect the saved run first.",
              "correct": true,
              "explanation": "The glossary’s recovery entry says to inspect the saved run before repeating work."
            },
            {
              "text": "The run failed and should be started again.",
              "correct": false,
              "explanation": "The glossary says a lost chat reply does not establish that execution failed."
            },
            {
              "text": "Stopping the run will roll back any completed external actions.",
              "correct": false,
              "explanation": "The glossary says stop or cancellation is not rollback."
            }
          ]
        },
      },
    ],
    xp: 150,
    icon: 'Layers',
  },
  {
    id: 'advanced_nodes',
    number: 6,
    title: 'Advanced Nodes',
    subtitle: 'Parallel Tasks & Power Nodes',
    description: 'Process a sample budget justification document using an advanced node (the Deep Analysis node) to analyze the figures, plus parallel tasks for concurrent processing.',
    objectives: [
      "Prepare and inspect the assigned budget justification",
      "Use an available advanced operation; Deep Analysis supplies an internal route for the original lab",
      "Keep the original requirement for two or more independent tasks in one step"
    ],
    tips: [
      "$542,800 is a training target; check the assigned figures, units and arithmetic independently",
      "Deep Analysis uses model analysis and synthesis; it is not a deterministic calculator",
      "Parallel tasks do not automatically consume a sibling’s new output. Put a dependent memo after the check it needs"
    ],
    lessons: [
      {
        id: 'advanced_nodes.beyond-extraction-and-prompts',
        revision: 2,
        title: 'Beyond extraction and prompts',
        content: "Choose an operation by what it needs to establish, which inputs it receives and how you will verify its result. A workflow does not become more capable or reliable simply by including a node labeled advanced.\n\nDeep Analysis performs model-based analysis followed by synthesis. It can help organize findings from supplied context, but it is not a deterministic calculator or an independent source verifier. Its current implementation skips analysis when there is no input and can report that it found nothing relevant. Inspect warnings and the actual evidence; do not convert an empty or unsupported analysis into a confident conclusion.\n\nAn API operation communicates with an external service. A crawler or website operation fetches external content. These can be appropriate when the task genuinely needs that source or interaction, but they introduce destination, authorization and result-verification questions. A document-reading exercise does not require an external service merely to demonstrate an advanced node.\n\nTreat credentials as secrets, not teaching evidence. Do not paste API keys, passwords or tokens into chat, task prompts, lesson answers, screenshots or exported memos. Use only an existing authorized connection when an external operation is actually required. If the connection or permission is unavailable, stop that operation rather than borrowing credentials or claiming it succeeded.\n\nYour original course retains its advanced-node and parallel-task requirements. Use an available supported internal operation such as Deep Analysis for the document-based task; it does not require an external API key. Check exact arithmetic separately with an available deterministic or independently checked method. Code Execution is restricted and need not be enabled for this original lab. Follow the requirements displayed for your saved course version.\n\nAdditional document or knowledge-base context can help only when it is relevant, accessible and intentionally supplied. Review the source selection and retained citations. Use the operations available in the current editor and permitted for your account; a chat suggestion does not enable an unavailable capability.\n\n**Practice:** For a budget task, distinguish interpreting an ambiguous cost description from calculating an exact total. Name the evidence and operation each task needs. If an optional API connection is unavailable, explain the supported internal alternative and where its credentials must never be copied.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "What does this lesson say about the Deep Analysis operation?",
          "options": [
            {
              "text": "It is a deterministic calculator suited to exact budget totals.",
              "correct": false,
              "explanation": "The lesson says Deep Analysis is not a deterministic calculator."
            },
            {
              "text": "It performs model-based analysis and synthesis but is not an independent source verifier.",
              "correct": true,
              "explanation": "The lesson describes it as model analysis followed by synthesis, with neither calculation nor verification guarantees."
            },
            {
              "text": "It requires an external API key to run.",
              "correct": false,
              "explanation": "The lesson says it does not require an external API key."
            }
          ]
        },
      },
      {
        id: 'advanced_nodes.code-execution-custom-logic-in-your-pipeline',
        revision: 3,
        title: "Check calculations with explicit inputs and rules",
        objective: "Record the formula, units and result instead of accepting model assurance about arithmetic.",
        content: "A calculation needs more than a plausible number. Identify each input, its source, unit, period and meaning. Specify the formula and any rounding or inclusion rule before accepting the result. Adding annual direct costs to a full-project total can produce exact arithmetic with the wrong meaning.\n\nUse an available, permitted deterministic calculation route for the arithmetic, such as a checked calculator or calculation tool. Preserve the inputs, formula and result and verify them against the task. A model can help propose the calculation or explain a discrepancy, but a statement that it “checked the math” is not the calculation evidence itself.\n\nVandalizer’s Code Node is a restricted, administrator-controlled capability and is not offered in the standard palette. This lesson does not require learners to enable it or obtain broader permissions. Where code execution is already authorized, inspect the actual code and permitted inputs and test its behavior. Runtime restrictions and a timeout do not establish that the code is correct or appropriate.\n\nIf the assigned workflow cannot perform the needed calculation through an authorized route, record that limitation and keep the claimed check unresolved. Do not replace the missing calculation with a Deep Analysis opinion or fabricate a successful run. Interpretation and calculation can work together, but their evidence is different.\n\n**Practice:** Write a checkable expression for a total using named source amounts. State how you would handle a missing amount or a conflicting period before computing it.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "A model says the total is correct, but no inputs or formula are preserved. What is missing?",
          "options": [
            {
              "text": "Only a more confident explanation.",
              "correct": false,
              "explanation": "Confidence does not establish which amounts or rule were used."
            },
            {
              "text": "The source-linked inputs, units, formula and verified calculation result.",
              "correct": true,
              "explanation": "Those details make the calculation independently checkable."
            },
            {
              "text": "An extra Deep Analysis pass to certify the first answer.",
              "correct": false,
              "explanation": "More model analysis does not substitute for deterministic calculation evidence."
            }
          ]
        },
      },
      {
        id: 'advanced_nodes.running-tasks-in-parallel',
        revision: 2,
        title: 'Running tasks in parallel',
        content: "Tasks within a step can run concurrently. They normally receive the same step input; an explicit task override can select a different source. They do not automatically receive a sibling task’s newly produced answer. Inspect the configuration and combined output rather than assuming a dependency because tasks appear next to one another.\n\nParallel work fits independent operations. For example, a source-based narrative draft and a separate list of unresolved source questions may both use the same document. If the narrative must incorporate a completed calculation, however, it depends on that calculation and belongs after it or after a separate reconciliation step.\n\nThe current engine collects task results in their listed order and combines their outputs for the next step. Output shape can vary with what each task returns. Preserve clear labels and inspect that each downstream value, warning and citation is associated with the intended task. Position alone is a weak substitute for meaning.\n\nConsider effects as well as data. If one task sends or updates something while a sibling fails, the completed external effect may already exist. A failed step is not a guarantee that every sibling’s work was undone. Review what actually happened before retrying an operation with effects.\n\n**Practice:** One task checks a budget and another emails a memo saying the budget passed. Explain why the email depends on the check, and which step it belongs in.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "A step has two tasks side by side. One checks a budget; the other emails a memo saying the budget passed. Should both tasks be in the same step?",
          "options": [
            {
              "text": "Yes. Tasks in the same step see each other’s results, so the email waits for the check.",
              "correct": false,
              "explanation": "Tasks in the same step run at the same time and don’t see each other’s results. The email would go out without waiting to learn whether the budget passed."
            },
            {
              "text": "No. Put the email in a later step, so it goes out only after the check passes (and after any required approval).",
              "correct": true,
              "explanation": "A task that depends on another task’s result belongs in a later step. Here, the email should go out only once the check has passed."
            },
            {
              "text": "Yes. If the check fails, the step fails and the email is cancelled.",
              "correct": false,
              "explanation": "A sent email can’t be unsent. When one task fails, the step doesn’t undo what the other tasks already did."
            }
          ]
        },
      },
      {
        id: 'advanced_nodes.build-a-workflow-with-advanced-nodes',
        revision: 2,
        title: 'Build a workflow with advanced nodes',
        content: "1. Create a workflow with at least 3 steps.\n2. In one step, add a **Deep Analysis** task. Ask it to identify cost categories and unresolved source questions, using the document or a previous step's output. Check arithmetic separately with source-linked inputs, units, an explicit formula and a recorded calculator or human result; Deep Analysis is not that check.\n3. In the same step, add a second task (for example a Prompt task that writes a narrative summary) so two tasks run in parallel.\n4. Run the workflow and review how the parallel tasks' outputs are combined. Compare any numerical claim with your recorded calculation. A later memo can claim a checked total only after the calculation and its source inputs have been verified.\n5. (Optional) Swap the Deep Analysis node for an API Call or Crawler node to see other advanced node types.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "In this workflow, when can a later memo claim a checked total?",
          "options": [
            {
              "text": "As soon as the Deep Analysis task reports a total.",
              "correct": false,
              "explanation": "The lesson says Deep Analysis is not the arithmetic check."
            },
            {
              "text": "When the parallel narrative task finishes.",
              "correct": false,
              "explanation": "Finishing alongside the analysis does not verify any calculation."
            },
            {
              "text": "Only after the calculation and its source inputs have been verified.",
              "correct": true,
              "explanation": "The lesson says a memo can claim a checked total only after that verification."
            }
          ]
        },
      },
      {
        objective: "Keep interpretation, calculation and downstream acceptance distinct in a worked example.",
        id: 'advanced_nodes.worked-example-a-budget-check-with-parallel-tasks',
        revision: 2,
        title: "Separate a budget check from its narrative",
        content: "Consider an illustrative budget review with two independent drafts. One task identifies the cost categories and unresolved source questions. Another summarizes the stated purpose of the costs. Both use the assigned document. Their parallel placement is appropriate only while neither claims to rely on the other’s new result.\n\nA calculation is a separate evidence step. Use this fully fictional source excerpt for practice; it is not the assessed budget. All amounts are USD for the same one-month equipment purchase:\n\n- Laptop: 1,200.00\n- Monitor: 600.00\n- Accessories: 200.00\n- Printed total: 2,150.00\n\nThe rule is to add the three listed line items, without inventing tax, fees or missing categories. A calculator gives **1,200.00 + 600.00 + 200.00 = 2,000.00 USD**. The printed total exceeds that sum by **150.00 USD**. Preserve the inputs, addition rule, result and discrepancy. The arithmetic establishes a mismatch; it does not tell you whether the source omitted a charge or printed the wrong total. Keep that source question unresolved instead of silently changing a row. Do not substitute these teaching values for the actual assigned budget.\n\nDeep Analysis can first organize findings from the supplied context and then synthesize them into a report. Those are two model passes, not an independent arithmetic check. A second pass repeating 2,150.00 does not override the recorded calculation.\n\nAfter the source inputs and calculation are checked, a later synthesis can compare the checked total with the stated total and explain discrepancies. It should distinguish an arithmetic mismatch from an ambiguous cost category or missing amount. If the calculation is unresolved, the memo must preserve that uncertainty.\n\nInspect the combined output and the final memo. A narrative written before the check cannot honestly say that the check passed merely because it ran alongside the checking task. A release or update depending on the result must wait for that result and any required approval. Keep the original evidence when a repair or rerun is necessary.\n\n**Practice:** Identify the earliest point at which a memo could truthfully include “the checked total matches,” and list the evidence required at that point.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "The line items sum to 2,000.00 USD, but the printed total is 2,150.00. What does the arithmetic establish?",
          "options": [
            {
              "text": "A 150.00 USD mismatch, while whether a charge was omitted or the total misprinted stays unresolved.",
              "correct": true,
              "explanation": "The lesson says the arithmetic establishes a mismatch but not its cause."
            },
            {
              "text": "That the printed total is wrong and should be changed to 2,000.00.",
              "correct": false,
              "explanation": "The lesson says to keep the source question unresolved instead of silently changing a row."
            },
            {
              "text": "Nothing, if a second Deep Analysis pass repeats 2,150.00.",
              "correct": false,
              "explanation": "The lesson says a model pass repeating the figure does not override the recorded calculation."
            }
          ]
        },
      },
      {
        id: 'advanced_nodes.glossary-review',
        revision: 2,
        title: 'Glossary & Review',
        content: "Parallel Tasks — You've now run multiple tasks within a single step concurrently. Their results are collected and passed to the next step together. The benefit: independent operations (two extractions, or an extraction + API call) happen simultaneously instead of sequentially.\n\nCode Execution — An available, authorized route for applying an explicit calculation rule to checked inputs. Inspect the code and results. A checked calculator or explicitly recorded human arithmetic is also a valid separate calculation route; do not request elevated permissions merely to study a budget.\n\nAPI Call — Connects your workflow to external services. Supports GET, POST, PUT, and PATCH. You can pass authentication headers and use the previous step's output in the request body — enabling real-time lookups and integrations.\n\nDeep Analysis Node — Two-stage analysis: first passes through the data to identify patterns, then synthesizes findings into a coherent report. These are model passes. They can organize and interpret findings, but cannot replace an independently checked calculation.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "According to the glossary, what is the Deep Analysis node?",
          "options": [
            {
              "text": "A node that calls external services using GET, POST, PUT or PATCH.",
              "correct": false,
              "explanation": "The glossary describes that as the API Call node."
            },
            {
              "text": "Two model passes that organize and synthesize findings, but cannot replace a checked calculation.",
              "correct": true,
              "explanation": "The glossary says these model passes cannot replace an independently checked calculation."
            },
            {
              "text": "A deterministic route for applying a calculation rule to checked inputs.",
              "correct": false,
              "explanation": "The glossary describes that as Code Execution or a checked calculator."
            }
          ]
        },
      },
    ],
    xp: 200,
    icon: 'Puzzle',
  },
  {
    id: 'output_delivery',
    number: 7,
    title: 'Output & Delivery',
    subtitle: 'Produce Real Deliverables',
    description: 'Process a sample Year-2 progress report and produce downloadable deliverables. Extract accomplishments, publications, and budget data, then export as a report or CSV.',
    objectives: [
      'Add the sample progress report to your workspace',
      'Create a workflow with an output node (Document Renderer, Data Export, etc.)',
      'Run the workflow and download the generated output file',
    ],
    tips: [
      'The progress report has publications, students trained, and budget expenditures to extract',
      'Document Renderer is great for producing a formatted summary report',
      'Data Export with CSV format works well for the budget expenditure data',
    ],
    lessons: [
      {
        id: 'output_delivery.from-analysis-to-deliverables',
        revision: 3,
        title: 'From analysis to deliverables',
        objective: 'After this lesson, you\'ll know which output node to use for different types of deliverables.',
        content: "So far, your workflows produce text output that you view in the app. But real research administration often requires deliverables: compliance reports to submit, data exports for spreadsheets, or document packages with multiple files.\n\nVandalizer's output nodes transform your workflow results into downloadable files:\n\n• **Document Renderer** — Generates a markdown or text file from your workflow output.\n• **Data Export** — Exports structured data as JSON or CSV.\n• **Include in deliverables** — Mark the intended output steps. Multiple included step outputs can be bundled as a ZIP; inspect the actual members and missing outputs. This uses the supported download path and does not require a Package Builder node.\n• **Form Filler** — Takes a template with placeholders and fills it with extracted data.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "Which evidence establishes that a generated report is usable?",
          "options": [
            {
              "text": "The run completed and a download link appeared.",
              "correct": false,
              "explanation": "The link does not establish that the file opens or contains the required content."
            },
            {
              "text": "The actual file opens and its required reviewed content, references and layout have been checked.",
              "correct": true,
              "explanation": "Usability requires inspecting the artifact itself against the task."
            },
            {
              "text": "Its filename ends in PDF.",
              "correct": false,
              "explanation": "An extension is not proof of usable content or correct rendering."
            }
          ]
        },
      },
      {
        id: 'output_delivery.designing-end-to-end-deliverable-workflows',
        revision: 2,
        title: 'Designing end-to-end deliverable workflows',
        content: "Begin with the intended audience, destination and data scope. An internal working summary, a sponsor submission and a dataset for another system can require different content and authorization. A request to prepare one does not silently authorize all three.\n\nSpecify which source and reviewed result the artifact should represent, which details it should include or exclude, and who is allowed to receive it. Review those choices after inspecting the actual file. A proposed sharing target broader than the assigned destination needs correction before release, even if the analysis is accurate.\n\nA workflow may gather source content, interpret it and generate files, but file generation is not an approval decision. If a later operation sends or updates something, its dependency on review must be implemented and tested. A written instruction to obtain approval is not by itself a pause. For a download-only lab, inspect and retain the file; do not invent an external delivery step.\n\nUse an explicit release decision: accept the exact artifact for the named destination, revise it, or leave it unreleased. Preserve unresolved values and limitations in the artifact when they matter to the recipient. Do not treat an assistant’s message that a file is “ready” as your decision.\n\n**Practice:** The task requests an internal award-file summary, but the proposed next action targets a broad mailing list. Identify the scope change and the decision needed before any send.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "The file is correct, but the proposed destination is broader than the assigned internal handoff. What should happen?",
          "options": [
            {
              "text": "Release it because content correctness implies sharing permission.",
              "correct": false,
              "explanation": "Correct content does not establish authority for a broader audience."
            },
            {
              "text": "Correct the destination and explicitly review the artifact, audience and data scope before release.",
              "correct": true,
              "explanation": "The release decision applies to the exact artifact and intended destination."
            },
            {
              "text": "Let the assistant infer the appropriate recipients.",
              "correct": false,
              "explanation": "The assigned scope and an explicit decision must determine release authority."
            }
          ]
        },
      },
      {
        id: 'output_delivery.build-a-deliverable-workflow',
        revision: 2,
        title: 'Build a deliverable workflow',
        content: "Use the assigned progress report and the deliverable requirements for this course version. The evidence should link the saved workflow revision, source, reviewed result, generated files and your release decision.\n\n1. Define the required sections or data fields and the intended internal destination. Identify unresolved content that must remain visible.\n2. Inspect the saved workflow and its input sources. Supply structured rows to Data Export when a CSV is required and the reviewed text or data to Document Renderer.\n3. Choose an actual supported format and a clear filename. Configure Include in deliverables on the intended output steps; keep intermediate or unintended content out of the handoff.\n4. Run the reviewed revision on the assigned source. Inspect step results and warnings before downloading. A request for one format can still produce a different actual artifact when the input is unsuitable.\n5. Open each downloaded file. Check required content, values, units, source references and layout. For a bundle, inspect every member and confirm that the set is complete without extra unintended material.\n6. If anything is missing, unreadable or inconsistent, repair the relevant input or configuration and generate a new result. Preserve which run produced the inspected version.\n7. Record your decision for the exact files and destination. If the lab includes an authorized delivery action, inspect its receipt or destination state. If it only requires a local download, record that narrower outcome accurately.\n\n**Practice:** Explain the difference between a generated file, an inspected file and a confirmed delivery to the assigned destination.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "Your lab requires only a local download. How should you record the outcome?",
          "options": [
            {
              "text": "As a confirmed delivery to the assigned destination.",
              "correct": false,
              "explanation": "The lesson distinguishes a local download from a confirmed delivery."
            },
            {
              "text": "As complete once a download link appears, without opening the file.",
              "correct": false,
              "explanation": "The lesson says to open each downloaded file and check its content."
            },
            {
              "text": "Accurately, as the narrower outcome of an inspected download.",
              "correct": true,
              "explanation": "The lesson says to record a local-download outcome accurately as that narrower result."
            }
          ]
        },
      },
      {
        id: 'output_delivery.worked-example-one-report-in-two-deliverables-out',
        revision: 2,
        title: 'Worked example: one report in, two deliverables out',
        content: "Consider an illustrative progress-report handoff with two outputs: an internal narrative summary and a table of expenditures. The narrative serves a reader; the table serves reconciliation or later processing. Those purposes determine the required content and format.\n\nTrace the input to each output. A narrative paragraph is not automatically a structured expenditure table. If the workflow turns extracted rows into prose and passes only that prose forward, adding a Data Export task afterward does not recover the original rows. Preserve or supply the reviewed tabular data through a supported design and test that the export receives it. Do not assume sibling tasks receive different inputs merely because their output formats differ.\n\nOne concrete design is to extract the required rows, export those rows as CSV, then use a later Prompt explicitly configured to read the assigned Workflow Documents for the narrative. Render that narrative in a following step. The Prompt must not treat the preceding file-download payload as its source text. Inspect the saved source choice, and compare the narrative with the reviewed rows because it reads the document separately.\n\nMark the intended output steps for inclusion in the deliverables. The result-download path can bundle multiple marked step outputs into a ZIP. Package Builder is not offered in the standard palette; do not rely on that unavailable node to prove that the required files exist. Open the actual bundle and inspect its members.\n\nCheck the report and table against the same assigned source and run. Make sure their amounts, periods and uncertainty agree. Do not invent publication counts, progress delays or spending percentages to make the example appear complete. If the source lacks a comparison target, preserve that limitation.\n\n**Practice:** A polished report and a one-cell text export are downloaded together. Explain why the bundle is not yet the required two-deliverable result.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "A polished report and a one-cell text export are downloaded together. Why isn’t this the required result?",
          "options": [
            {
              "text": "The export lacks the reviewed expenditure rows, so the table deliverable is missing.",
              "correct": true,
              "explanation": "The lesson says the export must receive the reviewed tabular data, not prose."
            },
            {
              "text": "A ZIP bundle cannot hold two files.",
              "correct": false,
              "explanation": "The lesson says the download path can bundle multiple marked outputs into a ZIP."
            },
            {
              "text": "The report should have been built with Package Builder.",
              "correct": false,
              "explanation": "The lesson says Package Builder is not offered in the standard palette."
            }
          ]
        },
      },
      {
        id: 'output_delivery.glossary-review',
        revision: 2,
        title: 'Glossary & Review',
        content: "Document Renderer — You've now generated downloadable files from workflow output. Document Renderer takes the previous step's text and wraps it into a file. Best for reports, summaries, and compliance checklists that people will read.\n\nData Export — Converts structured JSON data into CSV or JSON files. When using CSV, each extracted key becomes a column header. Best for data that will be loaded into spreadsheets, databases, or other systems.\n\nMultiple deliverables — Use the supported Include in deliverables setting to select outputs for download. Inspect the actual ZIP members against the intended output steps. A bundle does not prove that every expected file exists, is usable or is authorized for a recipient; no future Package Builder capability is promised here.\n\nForm Filler — Takes a template string with placeholder syntax and produces a filled-in version using your extracted data. Best when the output must follow a fixed format (like a standard institutional form).\n\nInclude in deliverables — A per-step toggle that marks the step's output as part of the downloadable result. Mark multiple steps to bundle their outputs as a ZIP. If no step is marked, the last step is used by default. Use it to control which steps are deliverables vs. intermediate processing steps.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "What does a downloaded ZIP of marked deliverables establish by itself?",
          "options": [
            {
              "text": "That every expected file exists and is authorized for the recipient.",
              "correct": false,
              "explanation": "The glossary says a bundle does not prove every file exists, is usable or is authorized."
            },
            {
              "text": "Only what it contains; inspect each member against the intended output steps.",
              "correct": true,
              "explanation": "The glossary says to inspect the actual ZIP members against the intended steps."
            },
            {
              "text": "That a Package Builder step ran successfully.",
              "correct": false,
              "explanation": "The glossary says no Package Builder capability is promised here."
            }
          ]
        },
      },
    ],
    xp: 200,
    icon: 'FileOutput',
  },
  {
    id: 'validation_qa',
    number: 8,
    title: 'Validation & QA',
    subtitle: 'Ensure Quality at Scale',
    description: "Add validation to the original NSF proposal workflow. Define checks, verify expected answers against source evidence and inspect actual evaluations. Presence, numeric format, repeatability and accuracy establish different things.",
    objectives: [
      'Open your workflow from Foundations (or create a new one for the NSF proposal)',
      'Create a validation plan with 2+ quality checks',
      'Run validation and review the results',
    ],
    tips: [
      "Reuse the assigned NSF proposal and preserve its identity",
      "Presence and numeric-format checks establish shape, not that the budget amount is correct",
      "Review proposed checks and expected values; a saved plan or old score does not validate every later run"
    ],
    lessons: [
      {
        id: 'validation_qa.why-validation-matters',
        revision: 2,
        title: 'Why validation matters',
        objective: 'After this lesson, you\'ll understand why validation is essential before deploying a workflow for production use.',
        content: "A workflow can return well-formed output and still extract the wrong amount, omit a qualification or invent a deadline. Validation needs an explicit account of what correct output means for the intended use.\n\nCheck completeness, structure and meaning separately. A nonempty budget field establishes presence. A numeric format establishes shape. Neither establishes that the value is the full project budget rather than one year's request. That requires comparison with the relevant source and the field's definition.\n\nConsistency measures agreement across repeated results. A workflow that returns the same wrong value every time can be highly consistent. Extraction accuracy compares results with saved expected values; those expectations must first be checked against the source. An incorrect expected value can reward an incorrect extraction.\n\nWorkflow checks can use a model evaluator to judge saved output and supplied source context. Treat its explanations as reviewable judgments, not independent proof. Inspect decisive source passages, intermediate results and any unavailable or skipped checks. A technical inability to evaluate is not a demonstrated pass or a learner failure.\n\n**Practice:** A result is valid JSON and repeats the same budget three times. Identify what remains unknown before using that budget.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "A budget value is identical in three runs. What has that established?",
          "options": [
            {
              "text": "The budget is correct.",
              "correct": false,
              "explanation": "Agreement does not establish which source amount the field should contain."
            },
            {
              "text": "The observed runs agree; accuracy still needs a checked expected value and source.",
              "correct": true,
              "explanation": "Repeatability and source accuracy answer different questions."
            },
            {
              "text": "The current result needs no further review.",
              "correct": false,
              "explanation": "Structure and repetition do not prove meaning or suitability."
            }
          ]
        },
      },
      {
        id: 'validation_qa.building-effective-validation-plans',
        revision: 2,
        title: 'Building effective validation plans',
        objective: 'After this lesson, you\'ll be able to design a validation plan that catches the most important failure modes.',
        diagram: 'validation-plan-example',
        content: "Begin with the decisions the workflow supports and the errors that would matter. Turn those risks into specific checks with a stated input, expected behavior and evidence. \"The report looks good\" is too vague; \"the total uses the full project period and preserves the currency\" can expose a concrete error.\n\nUse representative inputs that differ in the ways the workflow will encounter: layout, terminology, length, missing fields and ambiguous values. Include a difficult case, an absent value and an ordinary case. Do not invent a value to fill a missing-field test. State the allowed missing or unresolved behavior explicitly.\n\nFor known-answer cases, verify expected values in the source before saving them. An automatically proposed answer is a draft. Include the relevant passage and interpretation, such as the difference between an annual amount and a total award. A required field can legitimately be unresolved when the source does not establish it; the workflow should expose that limitation.\n\nKeep some representative cases separate from the examples used to tune prompts. After a repair, test those held-out cases as well as the original failure. Repeatedly tuning against the same easy examples can improve their score without improving general use.\n\nA larger test count can improve coverage only if the cases exercise meaningful differences. The scoring system's sample-size adjustment is not a certificate that three cases cover your domain. Plan execution cost and repetitions around the uncertainty you need to investigate.\n\n**Practice:** Design one normal case, one ambiguous-amount case and one missing-value case. Explain the different failure each would detect.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "Which addition most improves a budget extractor test set?",
          "options": [
            {
              "text": "Three copies of the same easy document.",
              "correct": false,
              "explanation": "Duplicate cases add little evidence about different failure modes."
            },
            {
              "text": "Different layouts and an ambiguous annual-versus-total amount, with source-checked expectations.",
              "correct": true,
              "explanation": "Representative differences test the interpretation that matters."
            },
            {
              "text": "The model's latest outputs saved as expected values without review.",
              "correct": false,
              "explanation": "That can turn the same mistake into the supposed correct answer."
            }
          ]
        },
      },
      {
        id: 'validation_qa.set-up-validation-for-your-workflow',
        revision: 2,
        title: 'Set up validation for your workflow',
        content: "1. Open your workflow in the editor and go to the Validate tab.\n2. Add validation inputs — paste sample text or select documents.\n3. Create a validation plan with at least 2 quality checks.\n4. Run validation. The system executes your workflow and grades the results.\n5. Review the results: which checks passed, which failed, and why.\n6. Use improvement suggestions to iterate on your extraction.\n7. Check quality history to see how measured results change over time. Compare the tested inputs and configuration; a change in score does not by itself establish improvement.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "Quality history shows the score changed. What does this lesson say about that change?",
          "options": [
            {
              "text": "A higher score proves the workflow improved.",
              "correct": false,
              "explanation": "The lesson says a change in score does not by itself establish improvement."
            },
            {
              "text": "Compare the tested inputs and configuration, since a score change alone doesn’t establish improvement.",
              "correct": true,
              "explanation": "The lesson’s final step says exactly this."
            },
            {
              "text": "Score changes matter only if at least two checks fail.",
              "correct": false,
              "explanation": "The lesson sets no such threshold; it asks you to compare inputs and configuration."
            }
          ]
        },
      },
      {
        id: 'validation_qa.validation-as-a-safety-net',
        revision: 2,
        title: 'Validation as a safety net',
        objective: 'After this lesson, you\'ll understand when to re-run validation and why it should be set up before a workflow goes into production.',
        content: "A saved validation plan describes checks; it does not by itself enforce them on every future execution. A green historical score remains evidence about the measured inputs, saved results and conditions of that validation.\n\nRecheck after changing field meaning, source selection, prompts, workflow structure, extraction strategy or model configuration. A new document family may also require new cases even when the workflow is unchanged. Keep the old failure and run identity so a later improvement can be traced to an actual change.\n\nUse the first failing case to diagnose the problem. Inspect where the wrong value entered the chain and whether the test itself is justified. Do not weaken a correct check merely to restore a green score. If the expected answer was wrong, correct it with source evidence and record why the evaluation changed.\n\nRerun both the original failing case and other representative cases after the repair. Check that downstream reports retain uncertainty and that previously correct fields remain correct. Separate changes to the workflow from changes to the test set when explaining a score difference.\n\nQuality history, age indicators and regression alerts can direct attention to measured changes. Their presence depends on actual validation records and configured monitoring. An absence of alerts does not establish that every current result has been checked. Review the current run before relying on it.\n\n**Practice:** A score rises after two difficult cases are removed. Explain why that alone is not evidence of a better workflow.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "A validation score rises after two difficult cases are removed. What does that show?",
          "options": [
            {
              "text": "That the workflow got better.",
              "correct": false,
              "explanation": "The lesson says this alone is not evidence of a better workflow."
            },
            {
              "text": "That the removed cases must have had wrong expected values.",
              "correct": false,
              "explanation": "The lesson says wrong expectations should be corrected with source evidence, not assumed."
            },
            {
              "text": "Not that the workflow improved, because the test set changed rather than the workflow.",
              "correct": true,
              "explanation": "The lesson asks you to separate test-set changes from workflow changes when explaining a score difference."
            }
          ]
        },
      },
      {
        id: 'validation_qa.worked-example-five-checks-and-a-failing-run',
        revision: 2,
        title: 'Worked example: five checks and a failing run',
        content: "Illustrative example: a validation plan for an NSF extractor and a failure it could expose.\n\n**The checks:**\n1. PI Name equals “Sarah Chen” (exact expected value — we know this document).\n2. Total Budget equals $485,000.\n3. Project Period contains two dates.\n4. Sponsoring Agency is one of: NSF, NIH, DOE, USDA.\n5. No required field is empty.\n\n**Run 1** — 5/5 pass. The score is recorded in quality history.\n\n**Two weeks later** someone “tidies” the field name “Total Budget” to just “Budget”. **Run 2** — check 2 fails: the extraction returned $178,000, the Year 1 amount. Without validation this silently ships to the tracking sheet; with it, the run is flagged the same day, quality history shows exactly when the score dropped, and the field definition needs investigation followed by a measured rerun.\n\nThe habit to copy: checks 1–2 pin known documents to known answers, 3–4 verify *shape* on any document, 5 catches silent blanks. These checks cover the cases and runs on which they actually execute; they do not guarantee every future result.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "In the example plan, which checks verify shape rather than a known answer?",
          "options": [
            {
              "text": "Project Period contains two dates, and Sponsoring Agency is one of an allowed list.",
              "correct": true,
              "explanation": "The lesson says checks 3–4 verify shape on any document."
            },
            {
              "text": "PI Name equals “Sarah Chen.”",
              "correct": false,
              "explanation": "The lesson says checks 1–2 pin known documents to known answers."
            },
            {
              "text": "Total Budget equals $485,000.",
              "correct": false,
              "explanation": "This is a known-answer check for a known document, per the lesson."
            }
          ]
        },
      },
      {
        id: 'validation_qa.trust-signals-quality-tiers-v5-0',
        revision: 2,
        title: "Read quality signals within their measured scope",
        objective: "Explain a score using its evidence, coverage, age and limitations.",
        content: "A quality badge summarizes stored validation evidence for an item. It is useful for finding evaluated templates and deciding what to inspect next. It does not certify that the answer currently displayed in chat is correct.\n\nA result can be Unscored or have no quality badge when the relevant score is unavailable. That is missing evaluation evidence, not a score of zero, a demonstrated failure or a pass. Check whether the intended artifact and configuration have usable validation records before making a quality claim.\n\nOpen the available quality details and inspect the underlying validation date, measured inputs, test/check count, repeated runs, model/configuration and failed or skipped checks. A score from a different revision or unrepresentative cases has limited relevance to your task. A stale-plan or regression warning needs investigation even if another historical number looks strong.\n\nExtraction scores combine measured accuracy and consistency, with cross-field results included when available. Sample-size adjustments can reduce a score supported by little data. Workflow scores use their own evaluated checks and results. Do not apply one fixed formula to every kind of item, or treat configured tier thresholds as universal guarantees.\n\nAccuracy means agreement with the saved expected values under the implemented comparison. Consistency means agreement among measured outputs. Neither proves that the expected values were independently correct or that untested document types will work. Review how the test set was established.\n\nAdding representative test cases improves coverage, but it can lower the measured score when those cases expose failures. More verification does not promise a higher score. Investigate the new failures and compare like-for-like cases before attributing a score change to a repair.\n\nThe displayed measurement should be traceable to stored validation records. Chat may describe those records or make other claims; compare the actual details rather than assuming the model either knows everything about the score or cannot see any of it. An assistant's assurance is not a substitute for the record.\n\n**Practice:** Explain a high score from a small, old test set to someone considering a new document type. State what the score supports and what still needs testing.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "What does a quality badge establish about the answer currently shown in chat?",
          "options": [
            {
              "text": "It certifies that this answer is correct.",
              "correct": false,
              "explanation": "The lesson says a badge does not certify the answer displayed in chat."
            },
            {
              "text": "It summarizes stored validation evidence that you should inspect for scope, age and coverage.",
              "correct": true,
              "explanation": "The lesson says a badge summarizes stored evidence and points you to what to inspect next."
            },
            {
              "text": "That every document type has been tested.",
              "correct": false,
              "explanation": "The lesson says scores do not prove untested document types will work."
            }
          ]
        },
      },
      {
        id: 'validation_qa.guided-verification-v5-0',
        revision: 2,
        title: "Verify and finalize useful test cases",
        objective: "Turn a proposed extraction into source-checked expected values without treating guesses as ground truth.",
        content: "Guided verification helps turn an extraction into a reusable test case. The proposal starts a review; it does not make the extracted values correct or save a completed test case by itself.\n\n1. Use the assigned extraction and document. Ask chat to propose a test case, then inspect the opened verification session and its actual source identity.\n2. Review every proposed field against the relevant document passage and the field's meaning. A nearby quote or highlight is a navigation aid, not proof that the value answers the field correctly.\n3. Approve a value only when supported. Correct a wrong value from the source. If you cannot establish an expected value, leave the uncertainty explicit or skip that field rather than guessing.\n4. Resolve all pending fields and finalize the session. Approved and corrected fields become expected values; skipped fields are omitted. Check the saved test case and its included fields.\n5. Run extraction validation with the intended saved cases and inspect the actual results. If fields were skipped, record that coverage gap and use a suitable additional case where the source establishes them.\n6. Investigate patterns of failure in the extraction definition or context. A model suggestion is a proposed repair; save, execute and measure it before claiming improvement.\n\nSaving another checked test case expands the evidence available for validation; it does not by itself improve the extraction or raise its score. A new case can reveal an error the earlier cases missed. Keep that case and diagnose the failure rather than removing it to restore a higher number.\n\nThis review is part of the learner's own source-checking work. It does not require a staff grading queue. Saving a test case or completing formative practice is also separate from demonstrating the module's assessed outcomes.\n\n**Practice:** A session contains four supported values and one unresolved value. Explain what will and will not be tested if the unresolved field is skipped.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "During guided verification, you can’t establish a field’s expected value from the source. What should you do?",
          "options": [
            {
              "text": "Approve the proposed value so the test case is complete.",
              "correct": false,
              "explanation": "The lesson says to approve a value only when it is supported."
            },
            {
              "text": "Leave the uncertainty explicit or skip the field, and record the coverage gap.",
              "correct": true,
              "explanation": "The lesson says to skip or leave it unresolved rather than guess, and record the gap."
            },
            {
              "text": "Enter the most likely value as the expected answer.",
              "correct": false,
              "explanation": "The lesson says not to guess an expected value."
            }
          ]
        },
      },
      {
        id: 'validation_qa.glossary-review',
        revision: 2,
        title: 'Glossary & Review',
        content: "**Validation plan:** saved checks that define expected behavior. A plan must match the current workflow and be applied to actual results; saving it does not validate every future run.\n\n**Expected value:** a source-checked answer for a particular case and field. Model-proposed values require review. A skipped or unconfirmed field is not verified ground truth.\n\n**Accuracy and consistency:** agreement with expectations and agreement across repeated outputs. Consistently wrong output remains wrong. Correct shape and nonempty fields are also distinct from correct meaning.\n\n**Representative coverage:** cases that exercise the relevant range of inputs and failures. A fixed number of cases or a high score cannot establish that all important cases are covered. Held-out cases help check whether a repair generalizes beyond the examples used to tune it.\n\n**Validation result and history:** recorded evaluations under particular conditions. Inspect which executions, models, inputs and plan were assessed. A stale plan, unavailable check or old execution limits what the result can establish.\n\n**Repair and regression check:** a documented change followed by new execution and evaluation of both the original failure and other representative cases. Preserve the earlier evidence and explain any test-set changes.\n\n**Practice:** Trace a meaningful failure to its source evidence, describe a repair and identify the retest that would establish whether it worked. Keep earlier results and explain one remaining coverage limitation. This reading exercise does not change the requirements displayed for your saved course.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "Per the glossary, what is an expected value?",
          "options": [
            {
              "text": "Whatever the model proposed during the most recent run.",
              "correct": false,
              "explanation": "The glossary says model-proposed values require review."
            },
            {
              "text": "Any skipped field, held for later confirmation.",
              "correct": false,
              "explanation": "The glossary says a skipped or unconfirmed field is not verified ground truth."
            },
            {
              "text": "A source-checked answer for a particular case and field.",
              "correct": true,
              "explanation": "This is the glossary’s definition."
            }
          ]
        },
      },
    ],
    xp: 250,
    icon: 'ShieldCheck',
  },
  {
    id: 'batch_processing',
    number: 9,
    title: 'Batch Processing',
    subtitle: 'Process at Scale',
    description: 'Process three sample NSF proposals in batch mode. Each proposal is from a different PI (Lopez, Kim, Okafor) with different research areas and budgets.',
    objectives: [
      'Add 3 sample batch proposals to your workspace',
      'Run a workflow in batch mode against all 3 documents',
      'Verify all 3 complete successfully with correct PI names',
    ],
    tips: [
      "Reuse a suitable extraction workflow or create one; the Process Mapping module does not itself supply a workflow",
      "Reconcile each assigned proposal with its own result and source-checked PI name",
      "Inspect every item before checking course completion; an aggregate terminal status can include failures"
    ],
    lessons: [
      {
        id: 'batch_processing.single-vs-batch-execution',
        revision: 2,
        title: 'Single vs. batch execution',
        objective: 'After this lesson, you\'ll understand when and how to use batch mode for large-scale document processing.',
        content: "Batch mode queues a separate workflow execution for each selected document. Each execution has its own result and session identity, and the related results share a batch identity. Workers process queued jobs according to available capacity; do not assume documents finish sequentially or in selection order.\n\nBefore starting, record the intended document identities and inspect the workflow and source scope. Three results do not establish coverage of three assigned documents if one input was repeated and another omitted. A matching title is also weaker evidence than the identity of the actual input.\n\nAfter execution, reconcile the selected input list with the per-document results. Account for completed, failed, canceled and still-running items. The current aggregate status can be \"completed\" when all items are terminal even though some failed. Read the item inventory and counts together.\n\nA completed execution means processing reached its completion state; it does not establish that its values are correct or that the output is usable. Inspect required fields and relevant source evidence for each assigned certification document. Preserve missing or ambiguous values explicitly.\n\nBatch mode also does not automatically combine every result into one correct dataset or guarantee that a validation plan was applied. Inspect the actual exported files and validation evidence separately.\n\n**Practice:** A batch shows three terminal results, but two belong to the same source. Explain why the assigned three-document task is incomplete.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "A batch has three completed result rows. What establishes assigned coverage?",
          "options": [
            {
              "text": "The number three alone.",
              "correct": false,
              "explanation": "Counts can hide repeated inputs or missing assigned documents."
            },
            {
              "text": "Each distinct assigned input is linked to its actual per-document result in the intended batch.",
              "correct": true,
              "explanation": "Coverage depends on identities and results, not just counts."
            },
            {
              "text": "The assistant says the batch looks complete.",
              "correct": false,
              "explanation": "A summary cannot replace the input/result inventory."
            }
          ]
        },
      },
      {
        id: 'batch_processing.monitoring-and-debugging-batch-runs',
        revision: 2,
        title: 'Monitoring and debugging batch runs',
        content: "Start with the per-document inventory, then investigate exceptions. A failure may come from unreadable source text, an unavailable model, workflow configuration or an external service. Empty values in an otherwise completed result can also be a substantive quality problem.\n\nOpen the failed item's result and inspect the error, intermediate outputs and actual source text. A scanned PDF may need a usable text source or an appropriate ingestion repair. Uploading the same unreadable bytes again does not guarantee better text. Verify the repaired input before paying for another execution.\n\nKeep successful items and their outputs intact. For an identified recoverable failure, select only the intended item for a new run and preserve the link to the original failure, changed input or workflow and new result. Do not report the original failed run as though it succeeded.\n\nAn uncertain response is different from a confirmed failed action. Check existing run status before launching a duplicate. If a workflow sends or updates anything externally, a later failure or stop request does not prove the earlier action was undone. Establish its actual status before retrying that action.\n\nA batch download includes completed results and can omit failed or unfinished items. Compare the downloaded inventory with the expected inputs and retain an exception list. A usable partial export is still partial coverage.\n\n**Practice:** Two assigned proposals completed and the third has unreadable text. Describe what to preserve, what to repair and which input to select for the next run.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "Two items completed and one failed after an uncertain external response. What comes next?",
          "options": [
            {
              "text": "Rerun all three to obtain a clean batch label.",
              "correct": false,
              "explanation": "That can repeat completed work and duplicate external effects."
            },
            {
              "text": "Preserve completed results, inspect the failed item and external status, then retry only justified work.",
              "correct": true,
              "explanation": "Recovery must account for both input scope and any actions already performed."
            },
            {
              "text": "Treat the failed item as completed because the batch is terminal.",
              "correct": false,
              "explanation": "Terminal status does not establish successful output."
            }
          ]
        },
      },
      {
        id: 'batch_processing.choosing-the-right-model-for-batch-work',
        revision: 2,
        title: 'Choosing the right model for batch work',
        content: "Model choice and workflow design affect cost, latency and output quality. Batch execution multiplies these tradeoffs across documents and repeated model stages. The cheapest or fastest pilot is not sufficient if it misses required fields or confuses source meaning.\n\nUse a small representative pilot before scaling. Include the document layouts and difficult fields that matter, inspect source-supported correctness and record execution time and available usage measurements. An easy single document can expose basic configuration errors but cannot establish reliable behavior across a diverse collection.\n\nInspect the model actually selected for the run and any saved task or step overrides. The workflow default and user default can influence execution when no explicit model is chosen; an override may use a different model for part of the workflow. Keep those settings consistent when comparing pilots, or explain exactly what changed.\n\nUse models and data routes permitted for the task. Check the source scope and destination before processing more documents. A speed or quality claim does not authorize a new provider or wider data access. Select from available configured options rather than assuming chat can enable one.\n\nChoose a batch size that permits useful review and recovery. If a pilot exposes a weak field, repair and retest it before scaling. State the measured tradeoff and remaining uncertainty rather than claiming an unmeasured percentage saving or universal best model.\n\n**Practice:** Compare a fast pilot with a wrong project period against a slower source-correct result. Name the evidence needed to choose or repair the configuration.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "A fast pilot returns the wrong project period; a slower pilot is source-correct. What does the lesson advise?",
          "options": [
            {
              "text": "Choose the fast configuration, because speed matters most at scale.",
              "correct": false,
              "explanation": "The lesson says the fastest pilot is not sufficient if it confuses source meaning."
            },
            {
              "text": "Repair and retest the weak field before scaling, and state the measured tradeoff.",
              "correct": true,
              "explanation": "The lesson says to fix a weak field exposed by a pilot before scaling."
            },
            {
              "text": "Scale the fast configuration and spot-check afterward.",
              "correct": false,
              "explanation": "The lesson says to repair and retest before scaling, not after."
            }
          ]
        },
      },
      {
        id: 'batch_processing.run-your-first-batch',
        revision: 2,
        title: 'Run your first batch',
        content: "Use the original course's three assigned sample proposals. Preserve its three-document requirement and inspect each distinct input and result.\n\n1. Prepare the assigned samples and test the workflow on a representative input before submitting the batch. A single success does not establish reliability across all documents.\n2. Select the three distinct assigned documents in the Library, then open the intended workflow. Check any fixed document or project scope so unrelated sources are not included.\n3. In the workflow's input controls, select **Run per document (3 runs)**. The control appears when more than one document is selected and uses the actual selected count. This is the per-document batch option described by this course.\n4. Click **Run** and retain the batch identity and intended input list. Queued jobs may finish in a different order.\n5. Inspect every item's status and reconcile its document identity with the assigned list. An aggregate **Batch Complete** can include failed items; terminal status alone does not establish accurate results.\n6. Review the returned PI names and other required values against each source. Preserve successful results and unresolved exceptions.\n7. For a failed item, inspect the saved error, then repair and verify the input or configuration. Check prior effects before retrying. For this exercise, run all three documents again as one batch: the module is checked against your most recent finished batch of three or more documents, so rerunning only the failed document does not clear the failure. In your own work, rerunning just the affected document is often the better choice; keep its result linked to the original batch failure.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "The batch shows “Batch Complete.” What does that establish?",
          "options": [
            {
              "text": "All three documents succeeded with correct PI names.",
              "correct": false,
              "explanation": "The lesson says terminal status alone does not establish accurate results."
            },
            {
              "text": "That your course completion has been recorded.",
              "correct": false,
              "explanation": "The lesson asks you to inspect every item; it doesn’t treat the status as a completion receipt."
            },
            {
              "text": "Every item has finished, but some may have failed, so inspect each item.",
              "correct": true,
              "explanation": "The lesson says an aggregate Batch Complete can include failed items."
            }
          ]
        },
      },
      {
        id: 'batch_processing.worked-example-thirty-proposals-one-bad-scan',
        revision: 2,
        title: 'Worked example: thirty proposals, one bad scan',
        content: "Consider an illustrative thirty-proposal batch with twenty-nine completed executions and one failed item. The failed source is an image scan whose ingested text does not preserve the needed values. This is a teaching scenario, not a measured production run or a promised success rate.\n\nFirst preserve the twenty-nine results and review the required source-backed values. A completed status does not make them accurate. An export can include those completed outputs, but the inventory should clearly identify the omitted failed proposal and any other unresolved quality issue.\n\nFor the failed source, inspect the actual text available to the workflow. Obtain a suitable readable version or perform an allowed ingestion repair, then confirm the needed content is present. Re-uploading the same poor scan is only an attempted repair until the resulting text is checked. Preserve the relationship between the original and replacement source.\n\nSelect the repaired item alone for a new execution. Link the new result to the original failure and explain what changed. If the workflow had external effects, establish whether any already completed before deciding which action may safely repeat.\n\nIf the recovered output uses the submission date as the project period, that is another substantive failure even if the run completed. Correct the field definition, execute again and use the failure as a representative validation case. A small random spot check cannot establish every assigned output is correct.\n\n**Practice:** Describe the minimum evidence needed to say the omitted proposal has been recovered, and what remains outside that claim.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "One scanned proposal in a thirty-proposal batch failed. How does the lesson recover it?",
          "options": [
            {
              "text": "Obtain readable text, confirm it, then run that item alone, linked to the original failure.",
              "correct": true,
              "explanation": "The lesson repairs and verifies the input, then runs only the affected item."
            },
            {
              "text": "Rerun the entire batch of thirty proposals.",
              "correct": false,
              "explanation": "The lesson preserves the twenty-nine completed results instead."
            },
            {
              "text": "Re-upload the same scan and treat the new run as a success.",
              "correct": false,
              "explanation": "The lesson says re-uploading the same poor scan is only an attempted repair until the text is checked."
            }
          ]
        },
      },
      {
        id: 'batch_processing.glossary-review',
        revision: 2,
        title: 'Glossary & Review',
        content: "**Batch identity:** the link grouping a submitted set of per-document workflow executions. Preserve the intended input list as well as that identity; the label alone does not prove correct scope.\n\n**Per-document result:** the actual execution record for an input. Inspect its status, source identity, intermediate output and required values. Queued jobs need not finish in document order.\n\n**Coverage:** reconciliation of every assigned distinct input with its intended result. Counts, similar titles and repeated input rows cannot substitute for that mapping.\n\n**Terminal status:** an item has finished, failed or been canceled. A terminal batch can contain failures. A completed execution can still contain incorrect or unusable output.\n\n**Representative pilot:** a bounded trial that measures the quality and resource tradeoffs relevant to the larger task. Its usefulness depends on coverage of meaningful variations, not merely being the first document tried.\n\n**Targeted recovery:** a justified new execution for the affected input, linked to the original failure and checked repair. Preserve successful outputs and verify uncertain external actions before repeating them.\n\n**Review task:** Show the assigned input inventory, per-item source checks, unresolved exceptions and any recovery links. Explain the model and scope choice using pilot evidence. Formative practice does not award assessed batch credit.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "In the glossary, what does coverage mean for a batch?",
          "options": [
            {
              "text": "The number of result rows matches the number of documents.",
              "correct": false,
              "explanation": "The glossary says counts cannot substitute for the input-to-result mapping."
            },
            {
              "text": "Every assigned distinct input is reconciled with its intended result.",
              "correct": true,
              "explanation": "This is the glossary’s definition of coverage."
            },
            {
              "text": "Results have titles similar to the assigned documents.",
              "correct": false,
              "explanation": "The glossary says similar titles cannot substitute for that mapping."
            }
          ]
        },
      },
    ],
    xp: 250,
    icon: 'Play',
  },
  {
    id: 'governance',
    number: 10,
    title: 'Collaboration & Governance',
    subtitle: 'Share and Standardize',
    description: 'Practice collaboration and governance for your Vandalizer Architect certification. Demonstrate that you can organize your work, share it with everyone through an examiner\'s check, and read what a shared entry\'s score, consistency and adoption actually tell you. Complete all eight Architect modules to earn the certificate.',
    objectives: [
      'Share a workflow with everyone',
      'Use workflows across personal and team contexts',
      'No new documents needed - uses workflows you have already built',
    ],
    tips: [
      "Use an authorized shared team only when the task calls for it",
      "After importing an exported workflow, resolve local dependencies and test the imported revision",
      "Checked denotes examiner review status; measured validation and suitability for your intended use require separate evidence"
    ],
    lessons: [
      {
        id: 'governance.organizing-for-reuse',
        revision: 2,
        title: 'Organizing for reuse',
        objective: 'After this lesson, you\'ll understand the three tiers of workflow organization and when to use each.',
        content: "As your team builds more workflows, organization becomes critical. Use personal work for drafting, then move the workflows your team should reuse into shared team libraries, and share the ones the whole institution could use with everyone.\n\nThink about organization in terms of ownership and audience:\n• **Personal work** — early drafts, experiments, and one-off variations.\n• **Team libraries** — shared workflows your group actively maintains.\n• **Everyone** — workflows an examiner has checked over and shared with everyone at your institution, with any available measured quality evidence to inspect. Missing scores are not a pass or a failure.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "Where does this lesson say early drafts, experiments and one-off variations belong?",
          "options": [
            {
              "text": "Team libraries.",
              "correct": false,
              "explanation": "The lesson reserves team libraries for shared workflows your group actively maintains."
            },
            {
              "text": "Shared with everyone.",
              "correct": false,
              "explanation": "The lesson reserves this tier for workflows an examiner has checked and shared institution-wide."
            },
            {
              "text": "Personal work.",
              "correct": true,
              "explanation": "The lesson places early drafts, experiments and one-off variations in personal work."
            }
          ]
        },
      },
      {
        id: 'governance.sharing-with-everyone',
        revision: 4,
        title: 'Sharing with everyone',
        objective: 'After this lesson, you\'ll know what a "Checked" shared entry does and doesn\'t promise, and how to read one.',
        content: "Sharing with everyone has two halves. You ask to share a workflow; an examiner checks it over and accepts it. A **Checked** badge identifies review status. Inspect the available quality and usage details separately:\n\n1. **Score, when available** — how it did on its measured validation cases, and how many cases that was. Unscored or missing evidence does not establish a pass or a failure.\n2. **Consistency** — whether it gave the same answers across repeated runs.\n3. **Adoption** — how many people already use it.\n4. **When it was last checked** — configured monitoring can re-run a baseline and flag measured changes. Inspect the actual record; no alert is not proof of current correctness.\n\nWhat it does *not* claim: that the output format fits your team, or that it is \"production-ready\" for your process. Those are your calls to make from the numbers — which is why the numbers, not the badge, are the point. A score and adoption history can inform further review, but neither establishes that the workflow fits your sources or intended use.\n\nSubmitting the sharing request supplies the original module’s base activity. Use Check Progress and Complete Module, or inspect the corresponding saved chat result, to establish course completion. Examiner review is separate optional enrichment under the original criteria and does not block the base requirement.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "A shared entry is Checked, but no quality score is available. What does that establish?",
          "options": [
            {
              "text": "Its current output is accurate.",
              "correct": false,
              "explanation": "Review status does not supply a missing evaluation or verify the current source and output."
            },
            {
              "text": "An examiner accepted the shared entry; measured quality and suitability still need separate evidence.",
              "correct": true,
              "explanation": "Checked identifies review status. Inspect actual evaluation records and your intended use before relying on the workflow."
            },
            {
              "text": "The workflow must have failed validation.",
              "correct": false,
              "explanation": "A missing or Unscored result establishes neither a pass nor a failure."
            }
          ]
        },
      },
      {
        id: 'governance.sharing-workflows-across-teams',
        revision: 2,
        title: 'Sharing workflows across teams',
        content: "A useful handoff includes the saved artifact revision, intended task, owner, supported inputs, dependencies, model assumptions, validation evidence, known limits and required approval or release points. Identify the intended recipient and data scope before actually sharing anything.\n\nWithin an authorized team, confirm who can access and modify the underlying workflow and its source resources. A library bookmark alone is not proof that every dependency is accessible to the intended user. Keep ownership and change responsibility explicit.\n\nA Vandalizer workflow export can carry steps, task settings, prompts and embedded extraction definitions. It can also include text validation inputs and metadata about the exporter. Inspect the exported content before sending it; do not assume that an export contains only harmless structural information.\n\nPortability has limits. A selected document reference may need to be reselected after import, and a knowledge-base task can require a local knowledge base. An export does not automatically transfer all source files, access rights, configured models or a working integration. Read portability warnings and inspect the imported tasks.\n\nImport into an appropriate test context, resolve permitted local dependencies and run representative checks. Keep the original tested revision and the imported/adapted revision distinguishable. The old score is context for review, not proof that the new environment behaves identically.\n\n**Practice:** A colleague imports an extraction workflow but its document reference is empty. Explain the repair and evidence needed before use, without borrowing unrelated source access.",
        variant: 'concept',
        knowledgeCheck: {
          "question": "A colleague imports your exported workflow. What should happen before they rely on it?",
          "options": [
            {
              "text": "Use it as-is, since the export carries source files, access rights and models.",
              "correct": false,
              "explanation": "The lesson says an export does not automatically transfer those."
            },
            {
              "text": "Resolve local dependencies, such as an empty document reference, and test the imported revision.",
              "correct": true,
              "explanation": "The lesson says to import into a test context, resolve dependencies and run representative checks."
            },
            {
              "text": "Rely on the original score, which shows it behaves the same in the new environment.",
              "correct": false,
              "explanation": "The lesson says the old score is context for review, not proof of identical behavior."
            }
          ]
        },
      },
      {
        id: 'governance.establish-your-workflow-governance',
        revision: 4,
        title: 'Establish your workflow governance',
        content: "1. Pick a workflow that is ready to share beyond your personal work.\n2. Build or duplicate that workflow into the team context where others should reuse it.\n3. Make sure your workflow has a clear description.\n4. Inspect the available validation results from Validation & QA and resolve relevant failures before sharing. The shared entry may have limited or missing quality evidence; a review badge does not certify a future result.\n5. Share the workflow with everyone (⋯ → Share…, then choose “I’ve already validated it — share it with its score”). Then use the course check and completion actions to record the result under your saved requirements. A sharing request alone is not a completion receipt. Examiner review is separate, and certification does not wait for that review.\n6. If you export and import the workflow, inspect the exported content and portability warnings. Resolve authorized local dependencies and test the imported revision.\n7. Record what was actually submitted, which revision was tested and what remains unresolved. Successful import alone does not establish portability or readiness for wider use.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "You have submitted a request to share your workflow with everyone. Does that alone record module completion?",
          "options": [
            {
              "text": "No; use the course check and completion actions to record the result.",
              "correct": true,
              "explanation": "The lesson says a sharing request alone is not a completion receipt."
            },
            {
              "text": "Yes; the sharing request is the completion receipt.",
              "correct": false,
              "explanation": "The lesson says the request alone is not a completion receipt."
            },
            {
              "text": "No; you must wait for an examiner to review the shared entry.",
              "correct": false,
              "explanation": "The lesson says certification does not wait for examiner review."
            }
          ]
        },
      },
      {
        id: 'governance.building-a-culture-of-reuse',
        revision: 4,
        title: 'Building a culture of reuse',
        content: "Reuse starts with a saved artifact whose intended use, source requirements and limitations are clear. Inspect its measured evidence and test an adapted revision before relying on it for a new task.\n\nThis module addresses governance and handoff. Completing it alone does not establish every skill in the course or issue the Vandalizer Architect credential. Your saved course progress must satisfy every required module under its own course rules, and the issued certificate records actual completion. Reading this closing lesson is not a completion receipt.\n\nA credential records the course requirements you demonstrated. It does not guarantee future answers, cover every document-heavy process or grant institutional approval authority. Keep source checking, relevant validation and authorized release decisions part of ongoing work.",
        variant: 'insight',
        knowledgeCheck: {
          "question": "A workflow passes validation on saved cases. Does that make its shared entry Checked?",
          "options": [
            {
              "text": "Yes; validation automatically approves the library review.",
              "correct": false,
              "explanation": "Measured validation and examiner acceptance are separate records."
            },
            {
              "text": "No; the result describes the measured cases, while Checked requires the separate sharing review.",
              "correct": true,
              "explanation": "Preserve the actual validation evidence and review status. Neither establishes every future result or production readiness."
            },
            {
              "text": "Once Checked, the workflow no longer needs validation after changes.",
              "correct": false,
              "explanation": "Recheck changed behavior against suitable cases. Configured monitoring and historical scores do not prove every later output was evaluated."
            }
          ]
        },
      },
      {
        id: 'governance.worked-example-one-workflow-two-offices',
        revision: 2,
        title: 'Worked example: one workflow, two offices',
        content: "The pre-award office builds “Subaward Intake” and it works well. The post-award office hears about it. What happens next decides whether this becomes shared infrastructure or a rumor.\n\n**Without governance** — someone emails a description, post-award rebuilds it from memory as “subaward_test_v2_FINAL”, the two copies drift, and six months later nobody knows which extracts the right indirect-cost field.\n\n**With the practices from this module** —\n1. The workflow is named to say what it does: “Subaward Intake — Terms & Deviations”, with a description naming its expected input.\n2. It’s shared to the team library — one copy, visible to both offices.\n3. It’s shared with everyone, and an examiner looks it over against a real agreement and accepts it — colleagues can inspect its available validation and usage evidence. Any missing measurement remains unknown.\n4. Post-award improves the deviation prompt — in the shared copy, so pre-award benefits the same day.\n\nThe rule of thumb it illustrates: share the workflow, not a description of it — and use the shared entry’s measured evidence, revision and intended scope to decide which copy to evaluate for your task. Adoption or a score alone cannot establish suitability.",
        variant: 'walkthrough',
        knowledgeCheck: {
          "question": "What rule of thumb does the two-offices example illustrate?",
          "options": [
            {
              "text": "Each office should rebuild its own copy from a description.",
              "correct": false,
              "explanation": "The example shows rebuilt copies drifting apart without governance."
            },
            {
              "text": "Pick whichever copy has the most adoption.",
              "correct": false,
              "explanation": "The lesson says adoption or a score alone cannot establish suitability."
            },
            {
              "text": "Share the workflow itself, not a description of it.",
              "correct": true,
              "explanation": "This is the rule of thumb the example states."
            }
          ]
        },
      },
      {
        id: 'governance.glossary-review',
        revision: 4,
        title: 'Glossary & Review',
        content: "Personal work — Workflows and resources that only you can see and edit. The right place for experiments, drafts, and one-off variations. Graduate your best work to the team context when it's ready to share.\n\nValidation — Your own test of a workflow (Validation & QA): cases with expected answers, and the score it gets on them. It measures the workflow; on its own it doesn't make anything Checked.\n\nChecked — The badge on a shared entry. You've now asked to share a workflow with everyone; examiner acceptance records a review decision. Inspect any available score, test count, consistency and usage separately. Missing quality evidence is unknown, and neither review status nor a strong earlier score proves the current answer. The recorded review and any available measured validation remain separate evidence. Neither establishes that the item fits every team's process.\n\nExport (.vandalizer.json) — A portable file containing your workflow's complete definition: steps, tasks, field configurations, prompts. Supported import can require local source references, knowledge bases, models and other dependencies to be resolved. Inspect the export contents and portability warnings, then test the imported copy before relying on it.\n\nTeam — A group of users who share access to team workflows, libraries, and folders. Members have roles: owner, admin, or member. Shared workflows your team adopts become the standards you build on.",
        variant: 'key-terms',
        knowledgeCheck: {
          "question": "What does the glossary say about an exported .vandalizer.json workflow?",
          "options": [
            {
              "text": "Import may require resolving local dependencies, and the imported copy should be tested before use.",
              "correct": true,
              "explanation": "The glossary says to inspect portability warnings and test the imported copy."
            },
            {
              "text": "It is ready to use as soon as it is imported.",
              "correct": false,
              "explanation": "The glossary says supported import can require dependencies to be resolved first."
            },
            {
              "text": "It contains only the workflow’s name and description.",
              "correct": false,
              "explanation": "The glossary says it contains the complete definition, including steps, tasks, fields and prompts."
            }
          ]
        },
      },
    ],
    xp: 300,
    icon: 'FolderGit2',
  },
]

// ---------------------------------------------------------------------------
