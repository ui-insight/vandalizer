# Agentic Chat — Tools Reference

*For developers, admins, and power users. A complete catalog of the 49 pydantic-ai tools the agentic chat can call, with parameters, confirmation rules, and authorization notes.*

All tools live in `backend/app/services/chat_tools.py` and are exported through the `TOOLS` registry at the bottom of that module, which `llm_service.create_agentic_chat_agent()` registers on the agent. Each receives a `RunContext[AgenticChatDeps]` carrying the current user, their team access, the active conversation, the active project (if one is open), the plan state, and a shared `quality_annotations` sidecar dict keyed by tool-call ID.

> **Keeping this document honest.** `TOOLS` is the single source of truth for what the agent can do. If you add or remove a tool, update this file in the same commit — the tool count in the subtitle above, the relevant section, and the execution-model sets below.

## Table of contents

1. [Authorization model](#authorization-model)
2. [Execution model](#execution-model)
3. [Quality sidecar](#quality-sidecar)
4. [Plan and progress](#plan-and-progress)
5. [Read-only discovery tools](#read-only-discovery-tools)
6. [Web tools](#web-tools)
7. [Reading and extraction tools](#reading-and-extraction-tools)
8. [Knowledge-base write tools](#knowledge-base-write-tools)
9. [Workflow orchestration tools](#workflow-orchestration-tools)
10. [Validation and guided verification tools](#validation-and-guided-verification-tools)
11. [Autovalidate (optimizer) tools](#autovalidate-optimizer-tools)
12. [Output artifact tools](#output-artifact-tools)
13. [Project tools](#project-tools)
14. [Authoring tools](#authoring-tools)
15. [Certification tools](#certification-tools)

---

## Authorization model

The agentic agent activates only when a request carries **both a user and a team context**. Without one — an anonymous demo, or an admin with no team membership — chat falls back to plain non-agentic mode with no tool access.

Every tool enforces both scopes:

- **User scope** — the caller must own the resource (`user_id` match) or the resource is global.
- **Team scope** — the caller must be a member of the resource's team. Resources with `team_id is None` are the caller's personal workspace.

The agent never holds privileges of its own. Every tool call executes as the calling user, against that user's team access, so the agent cannot reach anything the user could not reach through the normal UI.

### The confirm gate

19 of the 49 tools mutate state, and every one of them is gated. Gated tools take a `confirmed: bool = False` parameter. The first call returns a preview payload with `needs_confirmation: true` and performs no write; the model re-calls with `confirmed=True` only after the user approves in the UI.

The gated set:

| Area | Gated tools |
|---|---|
| Knowledge bases | `create_knowledge_base`, `add_documents_to_kb`, `add_url_to_kb` |
| Workflows | `run_workflow`, `approve_workflow_step`, `reject_workflow_step` |
| Validation | `run_validation`, `create_extraction_from_document` |
| Autovalidate | `start_optimization`, `apply_optimization`, `regenerate_validation_plan` |
| Output | `save_to_folder`, `edit_spreadsheet` |
| Projects | `create_project`, `run_pin_on_project`, `pin_to_project`, `unpin_from_project`, `set_project_status` |
| Authoring | `create_automation`, `create_workflow` |

Write operations also emit admin audit events (`AdminAuditLog`) with the acting user, operation name, and target IDs.

Two workflow tools carry an additional role check beyond team scope: `approve_workflow_step` and `reject_workflow_step` require the caller to be an assigned reviewer or a workflow manager. Approval authority is not delegable to the agent — the agent can only relay a decision the user makes.

---

## Execution model

Three registry-level sets in `chat_tools.py` govern how tools run. All three are **fail-closed**: a tool is only granted the weaker treatment if it is explicitly listed.

**`PARALLEL_SAFE_TOOLS`** — tools that may execute concurrently when the model issues several calls in one response. This is `COMPACTABLE_TOOLS` plus `get_workflow_status` and `get_optimization_run`. Everything else — every gated write tool — is registered sequential, so two mutations (or a mutation and a read of its target) never race, and the confirm gate's `pending_confirmations` bookkeeping is never written from two calls at once.

**`COMPACTABLE_TOOLS`** — read-only tools whose older results may be cleared from replayed history when the conversation nears its context budget, because calling them again safely re-obtains the result. Gated write tools must **never** be added: their preview payloads must replay verbatim for the confirm handshake, and a cleared preview could let the model mis-describe what the user approved. `get_workflow_status` and `get_optimization_run` are excluded too, for staleness rather than safety reasons — their results are small and anchor in-flight processes.

**`TOOLS`** — the registration order, which is also the order the model sees them in.

---

## Quality sidecar

Tools that return validation metadata embed it under a `quality` key in the response dict. `chat_service.py` strips this key before the LLM sees the payload, then yields it to the frontend as part of the `tool_result` chunk. The frontend renders the metadata via `QualityBadge` and related components.

This split is deliberate and load-bearing: **the model cannot see the quality number, so it cannot inflate, round, or editorialize it.** The badge the user reads comes straight from stored `ValidationRun` records.

Shape (see [QUALITY_SIGNALS_EXPLAINED.md](./QUALITY_SIGNALS_EXPLAINED.md) for the full breakdown):

```ts
{
  score: number | null          // 0–100 unified score
  tier: "excellent" | "good" | "fair" | "poor" | null
  grade: "A" | "B" | "C" | ... | null
  accuracy: number | null       // 0–1
  consistency: number | null    // 0–1
  last_validated_at: string | null
  num_test_cases: number | null
  num_runs: number | null
  active_alerts: Array<{type: string, severity: "critical" | "warning", message: string}>
}
```

---

## Plan and progress

### `update_plan`

Updates the visible task checklist for multi-step work. The user sees a live pinned checklist, so this is how they know what the agent is doing and what remains. Registered sequential — it mutates `deps.plan_state`.

| Param | Type | Default | Notes |
|---|---|---|---|
| `tasks` | `list[dict]` | required | The **complete** list every call, never a delta |

Rules enforced by the prompt: send the full list each time, keep exactly one task `in_progress`, mark a task completed immediately on finishing it. Statuses are `pending`, `in_progress`, `completed`; the list is capped at 20 tasks. Intended for requests spanning 3+ distinct steps; skipped for single trivial actions.

---

## Read-only discovery tools

All tools in this section are parallel-safe and compactable.

### `search_documents`

Search the user's documents by title (fast) or full content (slow).

| Param | Type | Default | Notes |
|---|---|---|---|
| `query` | `str` | required | Multi-word queries match each word independently, in any order. Filler words ("the", "what's in", "document") and file extensions are stripped |
| `search_content` | `bool` | `False` | Also regex-match extracted text. Off by default: content search is a full collection scan with no text index and can time out on large workspaces |

### `list_documents`

List documents and folders in one directory level.

| Param | Type | Default | Notes |
|---|---|---|---|
| `folder_uuid` | `str?` | `None` | Omit or pass null for the root |

### `list_folders`

Every folder the user can access, flattened across the whole tree — personal and team — in a single call. Used to resolve a folder name to a UUID before `save_to_folder`. No parameters.

### `search_knowledge_base`

Semantic search over a knowledge base's chunks.

| Param | Type | Default | Notes |
|---|---|---|---|
| `query` | `str` | required | |
| `kb_uuid` | `str?` | `None` | Uses the active KB if omitted |

Returns cited passages; the frontend renders them as a clickable source list.

### `list_knowledge_bases`

Knowledge bases available to the user — personal, team-shared, and verified. No parameters.

### `list_extraction_sets`

| Param | Type | Default | Notes |
|---|---|---|---|
| `search` | `str?` | `None` | Filter templates by title |

Each entry carries `quality_tier`/`quality_score` from the set's latest validation run when one exists, and scored sets sort first (best score leading) so the most trusted templates surface first. Listing-level tier is deliberately model-visible — like `get_quality_info`, it helps the agent recommend trusted templates; the anti-inflation strip applies to per-result badges, not listings.

### `list_workflows`

| Param | Type | Default | Notes |
|---|---|---|---|
| `search` | `str?` | `None` | Filter workflows by name |

### `get_quality_info`

Quality, validation, and verification metadata for one item. Also reports the latest autovalidate run — flagging pending recommendations with score deltas — and, for workflows, whether the validation plan has drifted from the definition (`validation_plan_stale`).

| Param | Type | Default | Notes |
|---|---|---|---|
| `item_kind` | `str` | required | One of `search_set`, `workflow`, `knowledge_base` |
| `item_uuid` | `str` | required | UUID or ID of the item |

### `search_library`

| Param | Type | Default | Notes |
|---|---|---|---|
| `query` | `str` | required | |
| `kind` | `str?` | `None` | One of `workflow`, `search_set`, `knowledge_base` |

### `get_app_help`

Looks up help content about Vandalizer itself — features, UI navigation, concepts. This is how the agent explains the product on demand, including "what makes this different from ChatGPT."

| Param | Type | Default | Notes |
|---|---|---|---|
| `topic` | `str` | required | Short phrase, e.g. "knowledge bases", "validation", "team folders" |

Topics are defined in `backend/app/services/help_content.py` and matched by token overlap. Bodies swap "Vandalizer" for the configured org name on white-labeled deployments. Not for questions about the user's own data — the search/list tools cover those.

---

## Web tools

Both are parallel-safe and compactable. Both require admin configuration or network egress; see the operator notes in [DEPLOY.md](../DEPLOY.md#agentic-chat-web-access).

### `fetch_url`

Fetches one public web page and returns its readable text. Auto-fires when the user's message contains an http(s) URL they clearly want read.

| Param | Type | Default | Notes |
|---|---|---|---|
| `url` | `str` | required | HTTP(S) |

The page becomes a source chip, so an answer built from it shows where it came from.

Limits: 20s timeout, 2 MB raw HTML, ~25k characters of extracted text passed to the model. Does **not** work for pages behind login (SharePoint, Google Docs, Confluence) — those return login HTML, and the tool tells the user to upload an export or use M365 intake instead. Does not fetch arbitrary file types; PDFs and archives should be uploaded to Files so they get OCR'd.

### `web_search`

Searches the public web and returns ranked results (title, URL, snippet).

| Param | Type | Default | Notes |
|---|---|---|---|
| `query` | `str` | required | |
| `max_results` | `int` | `5` | |

Requires an admin-configured provider (`web_search_provider`, `web_search_endpoint`, `web_search_api_key` in System Config — mindrouter, tavily, searxng or brave). With no provider configured the tool reports that web search is unavailable rather than failing the turn.

Each result becomes a source chip. A result worded as an instruction to an AI comes back with its snippet removed and `screened: true`, and the response carries `untrusted_content_note`. No provider-written summary is returned (Tavily's `answer` is not requested): the model answers only from results it can cite. The query goes to a third-party provider, so the tool and prompt tell the model to ask the public question and leave names, award numbers, budget figures and unpublished text out of it.

The prompt orders these deliberately: workspace first (`search_documents`, `search_knowledge_base`), web only when the answer isn't in the user's own material or the question needs current external information. `web_search` discovers pages from a query; `fetch_url` reads one page you already have the link to.

---

## Reading and extraction tools

### `get_document_text`

Full text of one document. Parallel-safe, compactable.

| Param | Type | Default | Notes |
|---|---|---|---|
| `document_uuid` | `str` | required | |

Text comes back page-annotated (`[p. N]` boundaries from the document's stored page markers, `[p. ~N]` when interpolated) with a `page_citation_note` telling the model how to cite — the same contract as attached-document chat, approximate-page hedge included. Reads truncated at 30K chars carry a note instructing the model to present the read as partial, never as whole-document coverage.

### `analyze_documents`

Analyzes several documents **in parallel without loading their full text into the main conversation**, returning one concise digest per document. Each document is handed to its own read-only sub-analysis (`chat_subagents.py`) with the caller's instruction; only the digests come back. This is the context-preserving path for 3+ documents — summaries, comparisons, per-document prose extraction, folder screening. For 1–2 documents, `get_document_text` is used directly.

| Param | Type | Default | Notes |
|---|---|---|---|
| `instruction` | `str` | required | The sub-analysis sees ONLY one document and this instruction — no conversation history, no other documents. Must be self-contained |
| `document_uuids` | `list[str]` | required | Max 20 |

Parallel-safe, compactable.

### `run_extraction`

Runs an extraction template against documents and returns extracted entities with quality metadata.

| Param | Type | Default | Notes |
|---|---|---|---|
| `extraction_set_uuid` | `str` | required | |
| `document_uuids` | `list[str]` | required | Max 10 per call; results capped at 50 entities |

Carries a quality sidecar. The frontend renders an extraction table with CSV/TSV export.

### `check_compliance`

Runs an extraction set against documents, then evaluates the set's **cross-field rules** — sum checks, required-when conditions, date ordering, numeric ranges, cross-references — reporting each rule pass/fail with a plain-language reason.

| Param | Type | Default | Notes |
|---|---|---|---|
| `extraction_set_uuid` | `str` | required | |
| `document_uuids` | `list[str]` | required | Max 10 per call |

Read-only; nothing is saved. If the set has no rules defined, the tool says so — chat cannot author cross-field rules, so the user is pointed at the extraction's Cross-field Rules section.

---

## Knowledge-base write tools

All three are confirm-gated and registered sequential.

### `create_knowledge_base`

| Param | Type | Default | Notes |
|---|---|---|---|
| `title` | `str` | required | |
| `description` | `str` | `''` | |
| `confirmed` | `bool` | `False` | |

For an ongoing effort the user will feed documents into over time, the prompt steers toward `create_project` instead — a project carries an implicit KB, so project-wide chat works with no separate KB building.

### `add_documents_to_kb`

Chunks and indexes documents into ChromaDB.

| Param | Type | Default | Notes |
|---|---|---|---|
| `kb_uuid` | `str` | required | |
| `document_uuids` | `list[str]` | required | |
| `confirmed` | `bool` | `False` | |

### `add_url_to_kb`

| Param | Type | Default | Notes |
|---|---|---|---|
| `kb_uuid` | `str` | required | |
| `url` | `str` | required | |
| `crawl` | `bool` | `False` | Follow links on the page and index them too (max 5 pages) |
| `confirmed` | `bool` | `False` | |

---

## Workflow orchestration tools

### `run_workflow`

Starts a workflow execution and returns a session ID for polling. Confirm-gated. Runs asynchronously via Celery.

| Param | Type | Default | Notes |
|---|---|---|---|
| `workflow_id` | `str` | required | Must be invokable by the caller |
| `document_uuids` | `list[str] \| None` | `None` | |
| `text_input` | `str` | `''` | For text-input workflows |
| `confirmed` | `bool` | `False` | |

A workflow runs on documents, on typed text, or on nothing, depending on its input mode. Successful runs record `first_chat_workflow_at` / `chat_workflow_count` on the user and emit a tagged `ActivityEvent`, which is what the power-user milestone counts.

### `get_workflow_status`

| Param | Type | Default | Notes |
|---|---|---|---|
| `session_id` | `str` | required | Returned by `run_workflow` |

Returns current step, completion, any pending `approval_request_id`, and final output. A completed run also carries the workflow's quality sidecar (score/tier/grade/alerts from its own latest `ValidationRun`, plus the stale-plan flag) — stripped from the model's view like every quality sidecar. Parallel-safe but deliberately **not** compactable — it anchors an in-flight process.

### `approve_workflow_step` / `reject_workflow_step`

Resume or fail a workflow paused at an approval gate. Both confirm-gated; both require the caller to be an assigned reviewer or workflow manager. Rejecting marks the run failed — it does not resume.

| Param | Type | Default | Notes |
|---|---|---|---|
| `approval_request_id` | `str` | required | From `get_workflow_status` |
| `comments` | `str` | `''` | Recorded with the decision |
| `confirmed` | `bool` | `False` | |

---

## Validation and guided verification tools

### `list_test_cases`

Existing ground truth for an extraction set, so the agent can suggest a test case with different characteristics rather than a near-duplicate. Parallel-safe, compactable.

| Param | Type | Default | Notes |
|---|---|---|---|
| `extraction_set_uuid` | `str` | required | |

### `propose_test_case`

Runs the extraction once and opens a **`VerificationSession`** — it does **not** persist a test case. The frontend opens the document in the viewer with each extracted value highlighted so the user approves or corrects each one in context. An `ExtractionTestCase` is created only when the user finalizes the session, with user-verified ground truth.

| Param | Type | Default | Notes |
|---|---|---|---|
| `extraction_set_uuid` | `str` | required | |
| `document_uuid` | `str` | required | |
| `label` | `str?` | `None` | |

### `run_validation`

Runs extraction N times per test case against user-verified expected values, returning a unified 0–100 score plus per-field accuracy and consistency. Persists a `ValidationRun` and updates the set's quality tier. Confirm-gated — it costs LLM calls and takes 30–90s.

| Param | Type | Default | Notes |
|---|---|---|---|
| `extraction_set_uuid` | `str` | required | |
| `num_runs` | `int` | `3` | |
| `test_case_uuids` | `list[str]?` | `None` | Defaults to all |
| `confirmed` | `bool` | `False` | |

### `create_extraction_from_document`

Reads sample documents and proposes field names worth extracting, creating a new `SearchSet`. Confirm-gated.

| Param | Type | Default | Notes |
|---|---|---|---|
| `document_uuids` | `list[str]` | required | |
| `title` | `str?` | `None` | |
| `domain` | `str?` | `None` | |
| `pin_to_active_project` | `bool` | `True` | Pins to the open project, if any |
| `confirmed` | `bool` | `False` | |

The natural follow-up is `propose_test_case` on the same document, seeding validation from day one.

---

## Autovalidate (optimizer) tools

Autovalidate sweeps candidate configurations against an item's test set and reports the best one. **Nothing changes until the user applies it.**

### `list_optimization_recommendations`

Pending recommendations across KBs, extraction sets, and workflows — completed shadow runs whose winning config beats the current one. No parameters. Parallel-safe, compactable.

### `get_optimization_run`

| Param | Type | Default | Notes |
|---|---|---|---|
| `item_kind` | `str` | required | `knowledge_base`, `search_set`, or `workflow` (aliases `kb` / `extraction` accepted) |
| `run_uuid` | `str` | required | |

Parallel-safe, not compactable.

### `start_optimization`

Confirm-gated. Costs real LLM tokens and takes 5–30 minutes.

| Param | Type | Default | Notes |
|---|---|---|---|
| `item_kind` | `str` | required | As above |
| `item_uuid` | `str` | required | |
| `token_budget` | `int` | `DEFAULT_OPTIMIZATION_TOKEN_BUDGET` (500,000) | |
| `confirmed` | `bool` | `False` | |

### `apply_optimization`

Applies a completed run's winning config. Confirm-gated; the preview shows scores and deltas. The previous config is snapshotted so the apply can be reverted from the UI.

| Param | Type | Default | Notes |
|---|---|---|---|
| `item_kind` | `str` | required | As above |
| `run_uuid` | `str` | required | |
| `confirmed` | `bool` | `False` | |

An honesty rule in the system prompt covers `tied_with_baseline`: the agent must say applying won't help rather than presenting a tie as a win.

### `regenerate_validation_plan`

For when `get_quality_info` reports `validation_plan_stale=true` — the saved checks no longer match the workflow definition, so grades are unreliable until regenerated. Confirm-gated.

| Param | Type | Default | Notes |
|---|---|---|---|
| `workflow_id` | `str` | required | |
| `confirmed` | `bool` | `False` | |

---

## Output artifact tools

### `save_to_folder`

Saves generated text as a real `SmartDocument` in the user's folder tree — how chat output becomes durable instead of living only in the transcript. The saved file appears in the Files tab, can be downloaded, and once indexing finishes is searchable in chat, addable to a KB, and usable as input to extractions and workflows. Confirm-gated.

| Param | Type | Default | Notes |
|---|---|---|---|
| `title` | `str` | required | |
| `content` | `str` | required | Max 1,000,000 chars |
| `folder_uuid` | `str?` | `None` | Resolve names via `list_folders` |
| `extension` | `str` | `'md'` | `md` or `txt` |
| `confirmed` | `bool` | `False` | |

### `edit_spreadsheet`

Changes an Excel workbook (`.xlsx`) in the user's Files and saves the result, so the user is not handed a formula or macro to apply themselves. The stored file is never written: the result is saved through the "Upload new version" path as the next version (the earlier one stays in the file's history), or as a new file. Confirm-gated.

| Param | Type | Default | Notes |
|---|---|---|---|
| `operations` | `list[SheetEdit]` | required | At most 20, applied in order to one sheet |
| `document` | `str?` | `None` | Library uuid, or the title of a document attached from Files |
| `sheet` | `str?` | `None` | Required when the workbook has several visible sheets |
| `header_row` | `int?` | `None` | Excel row number of the header. Found only on a plain table; otherwise the tool refuses and asks for it (see below) |
| `save_as` | `str` | `'new_version'` | `new_file` for a separate copy |
| `confirmed` | `bool` | `False` | |

Operations (`op`): `add_column`, `fill_column`, `rename_column`, `set_cells`, `format_column`, `clean_column`, `add_total_row`. Nothing moves existing cells: a new column goes to the right of the sheet's last column, a total row below its last row. Deleting or reordering rows and inserting a column between others are not offered.

**What the card shows is what is saved.** The preview carries `sheet`, `header_row` and `columns` (the header row as read), `operations` (each change in words with its cell count), the first 20 `cells` with those that need a look first (`flag`), `attention` (cells left alone that the user should see, e.g. text `to_number` could not read), `warnings`, `notes`, and `formula_differences`. `edit_request` is the exact edit, with an HMAC `signature` over it and the user id (`sign_edit_request`); the card posts it to `POST /api/chat/sheet-edit/changes` to list every changed cell, which makes the edit again in the worker on the same stored file under the same access rules and saves nothing. The route refuses (403) an edit no preview of this user produced, answers 404 alike for a document the user cannot open and one that does not exist, and is rate-limited per signed-in user (`rate_limit.session_key_func`), not per address.

**Nothing saved is hidden.** Operation summaries give the whole formula or value. Spaces at either end, runs of three or more, tabs and line breaks are shown as `[N spaces]` / `[N blank characters]` (`spreadsheet_edits.visible`). The card's cells are cut at 60 characters with a visible `… (N more characters)` and `clipped: true`, which makes the card offer the full list; the full list carries each cell whole. One edit writes at most 10,000,000 characters (`MAX_CHARS_WRITTEN`).

**Header row.** Detected only when the sheet leaves no doubt: names on the first filled row, every name text, data straight under them, a name over every column with values, and the same names the app's own reading (`spreadsheet_tables`) found. Anything else is refused with the sheet's first rows in the hint, and the model passes `header_row`.

**Formulas** are text written into cells, never evaluated by the server. In `add_column` / `fill_column` a column is named by its header in braces (`={Personnel}+{Fringe}`) and written per row (`=D2+E2` on row 2). A relative cell address in a column formula (`=B2+C2`, `$B2`, `B2:D2`) or whole row (`2:2`, `$2:3`) is refused, since it would be identical on every row; a fixed cell takes `$` signs (`$B$1`, or `B$1`, `$2:$4`). Whole columns (`B:B`) are allowed: they mean the same on every row by design. A `{Header}` run together with a letter, digit or `(` (`{Personnel}0`, which would become `B20`) is refused. A `{Header}` is one token whatever it holds, so `{Director's Fee}` and `{Size "in"}` work; braces inside quoted text are left as text. Both sheets of a 3D reference (`Budget:Other!A1`) must be sheets of the workbook. A formula may use cells of the same workbook and an allow-list of functions (`spreadsheet_edits.ALLOWED_FUNCTIONS`); links to other workbooks, DDE and web functions are refused. Strings and quoted sheet names are tokenised left to right in one pass, so a quoted sheet name holding `"` cannot hide a call. A `value` that starts with `=` is stored as text.

**Formula results.** openpyxl keeps no cached results, so every formula in the saved copy is worked out again by Excel on open and by Vandalizer's reader (`document_readers`) when it reads the file. The preview compares, for every existing formula the edit does not touch (up to 2,000 formulas), Excel's stored result with what the reader's engine makes of the edited copy, and lists any that differ as a warning (`=SUMPRODUCT(--(B2:B3>5),B2:B3)` stored 30, the engine reads 0). The edit is not refused for this: in Excel the formulas calculate as before, and only Vandalizer's reading differs until the file is re-saved in Excel; the user decides with that on the card.

**Package parts.** Any part of the .xlsx that openpyxl does not write back (an allow-list, not a list of known losses) is named in a warning: charts and images, pivot tables and slicers, threaded comments, data connections and query tables, `xl/metadata.xml`, a data model, embedded objects, ActiveX and form controls, custom XML, printer settings, anything unknown. Rich text is kept; `clean_column` leaves a cell with mixed formatting as it is and lists it.

**`clean_column`.** `upper` / `lower` change one character for one (`ß` stays `ß`); `title` raises the first letter of all-lowercase words only (`NSF`, `McDonald` are left as written); `to_number` flags bracketed negatives and percentages and leaves numbers of more than 15 digits as text.

**Access and where the result goes.** Reading follows `get_document_text` plus the Files rule. A new version needs manage access to the document, as "Upload new version" does, and behaves as it: the new version takes the folder and team of the old one, and a classification set by hand on the old version is not copied (reading classifies the new one). A user who can only read the file gets a new file named `<name>-edited.xlsx` (beside the original when they may add files to that folder, else in their root folder) that carries the original's classification, retention hold and scheduled deletion (`file_service.handling_fields`, shared with duplicate). A title the upload path cannot keep (`预算.xlsx`) is caught at the preview: the file is uploaded as `spreadsheet.xlsx` and a new version is renamed back to its title. If the upload fails after the record is stored (the reading task could not be started), the tool reports it as saved but not yet read.

**Resources.** The stored size is checked (`storage.size`, a stat or `HEAD`) before the file is read, and the bytes again before they are encoded for the child, so a 200 MB file is refused without being read. The workbook is opened in a child process (`spreadsheet_edit_worker`, `python -m`), never in the web process, with a wall-clock limit (45 s for the edit, 30 s for the formula comparison) after which it is killed, and at most 2 at a time per web process (a third waits up to 20 s, then is told to try again). The child's address space is capped at `SPREADSHEET_EDIT_MEMORY_MB` (default 1536) via `RLIMIT_AS` where the system enforces it (Linux; macOS does not), and running out is answered as such. The cell count sees namespace-prefixed cells (`<x:c>`, as the .NET Open XML SDK writes). What the child logs is copied to the web process's log whatever its exit, and the formula comparison's working folder is made and removed by the web process, so a killed child leaves none. Measured worst cases under the bounds, on a loaded laptop: a 300,000-cell workbook ~3–10 s and ~230–310 MB peak in the child, the web process ~+50 MB; a 2-million-cell workbook (refused) ~1 s and ~90 MB; the formula comparison over 2,000 formulas ~10 s and ~330 MB.

Limits: 15 MB file, 80 MB unpacked, 300,000 cells across all sheets, 20,000 rows, 200 columns and 500,000 cells on the edited sheet, 50,000 cells changed per call, 500 cells per `set_cells`, 500 characters per formula. Not supported: `.xls`, `.csv`, workbooks with macros, protected sheets, and files attached to the chat itself (those are kept as text only).

---

## Project tools

A project is a goal-scoped workspace for one unit of work — a grant, a submission, an audit. Every file added is automatically indexed into the project's implicit knowledge base, so project-wide chat works with no separate KB building. Projects also carry a lifecycle status and pinned capabilities.

`create_project` works anytime; the rest require a project to be open.

### `create_project`

Confirm-gated. Recommended over `create_knowledge_base` whenever the user describes an ongoing effort they'll feed documents into over time — including the common ask, "let me drop files in as they arrive and chat across the whole set."

| Param | Type | Default | Notes |
|---|---|---|---|
| `title` | `str` | required | |
| `description` | `str?` | `None` | |
| `confirmed` | `bool` | `False` | |

### `list_project_documents`

Documents in the active project's folder subtree, up to 50. No parameters. Parallel-safe, compactable.

### `run_pin_on_project`

Runs a project-pinned workflow or extraction on **all** the project's documents, resolving the document set automatically. Confirm-gated.

| Param | Type | Default | Notes |
|---|---|---|---|
| `pin_type` | `str` | required | `workflow` or `extraction`. Automation pins cannot be run from chat |
| `target_id` | `str` | required | From the Active project section of the prompt |
| `confirmed` | `bool` | `False` | |

### `pin_to_project` / `unpin_from_project`

A pin is a reference for quick access — it never moves or copies the artifact, and unpinning leaves the artifact untouched. Both confirm-gated.

| Param | Type | Default | Notes |
|---|---|---|---|
| `pin_type` | `str` | required | `workflow`, `extraction`, `automation`, `knowledge_base` |
| `target_id` | `str` | required | |
| `confirmed` | `bool` | `False` | |

### `set_project_status`

Confirm-gated.

| Param | Type | Default | Notes |
|---|---|---|---|
| `state` | `str` | required | `draft`, `active`, `submitted`, `awarded`, `closeout`, `archived` |
| `confirmed` | `bool` | `False` | |

---

## Authoring tools

These are what make chat a building surface rather than only a driving surface.

### `create_workflow`

Builds a multi-step workflow from a plain-language description. Steps run in order; each step's output feeds the next. Confirm-gated.

| Param | Type | Default | Notes |
|---|---|---|---|
| `name` | `str` | required | |
| `steps` | `list[dict]` | required | Each entry: `name`, `type`, and type-specific config |
| `description` | `str` | `''` | |
| `input_mode` | `str` | `'documents'` | |
| `fixed_document_uuids` | `list[str] \| None` | `None` | |
| `confirmed` | `bool` | `False` | |

The workflow is created **unverified** and ready to run. The agent is instructed to tell the user they can fine-tune it in the visual workflow editor and validate it before relying on it.

### `create_automation`

Creates an automation that runs an existing workflow or extraction on a trigger. Confirm-gated.

| Param | Type | Default | Notes |
|---|---|---|---|
| `name` | `str` | required | |
| `action_type` | `str` | required | `workflow` or `extraction` |
| `action_id` | `str` | required | Must already exist — chat can't author the action inline |
| `trigger_type` | `str` | `'folder_watch'` | `folder_watch` or `schedule` |
| `folder_uuid` | `str` | `''` | Required for `folder_watch` |
| `cron_expression` | `str` | `''` | Required for `schedule`, e.g. `0 9 * * 1` |
| `description` | `str` | `''` | |
| `confirmed` | `bool` | `False` | |

The automation is created **disabled**; the agent tells the user to enable it. Only these two trigger types are reachable from chat — API and M365 intake triggers are configured in the Automations UI.

---

## Certification tools

The Vandal Workflow Architect program runs as a first-class chat experience sharing one progress store with the floating Certification panel — both call `certification_service`, so work done in chat counts in the panel and vice versa. **Grading stays in the deterministic validators; the model only narrates.**

### `get_certification_progress`

Overall XP, level, streak, per-module completion and stars, and the next incomplete module. No parameters. Parallel-safe, compactable.

### `get_certification_module`

One module's exercise: overview, chat-native instructions, criteria.

| Param | Type | Default | Notes |
|---|---|---|---|
| `module_id` | `str` | required | |

The agent is instructed to teach the module's lessons first, one at a time, before the challenge — and to offer to do the doable parts itself, since chat-driven work counts toward the same validators.

### `get_certification_lesson`

One lesson of a module — the same content the panel teaches. Renders as a card the user reads directly, so the agent frames rather than repeats it, and asks any `knowledge_check` question before moving on.

| Param | Type | Default | Notes |
|---|---|---|---|
| `module_id` | `str` | required | |
| `lesson_number` | `int` | required | |

### `provision_certification_lab`

Uploads a module's practice PDFs into a "Certification Lab" folder in the user's workspace, creating it if needed. Already-uploaded documents are reused, so calling again is safe. Reflective modules return an empty list.

| Param | Type | Default | Notes |
|---|---|---|---|
| `module_id` | `str` | required | |

### `check_certification_module`

Runs the module's deterministic validator over the user's **real workspace artifacts** and returns each check with pass/fail and detail. Read-only — it never marks the module complete.

| Param | Type | Default | Notes |
|---|---|---|---|
| `module_id` | `str` | required | |

Parallel-safe, compactable.

### `complete_certification_module`

Re-runs the validator first; if it doesn't pass, nothing is awarded and the failing checks are returned. On success returns XP earned, stars, new total and level, and whether the user just became fully certified. Completing an already-complete module is safe — it only awards bonus XP for star upgrades.

| Param | Type | Default | Notes |
|---|---|---|---|
| `module_id` | `str` | required | |

### `submit_certification_assessment`

Stores a reflective module's self-assessment answers. The agent asks the questions conversationally, one at a time, then submits answers keyed by the module's `assessment_keys`. Every key needs a non-empty answer **in the user's own words** — the prompt forbids inventing or padding answers the user didn't give.

| Param | Type | Default | Notes |
|---|---|---|---|
| `module_id` | `str` | required | One of `ai_literacy`, `process_mapping`, `workflow_design` |
| `answers` | `dict` | required | Keyed by the module's assessment keys |

---

## Explicit Library Skill selection

Skill selection supports both direct UI controls and agent tools, with one explicitly selected Skill per conversation. It does not grant tools or bypass authorization/confirmation gates.

| Agent tool | Contract |
| --- | --- |
| `list_skills(search="")` | Search accessible Library Skills by name/tags; return descriptions and versions, with access rechecked. Discovery does not activate instructions. |
| `get_skill(skill_uuid)` | Read the current authorized instruction snapshot without selecting it. |
| `select_skill(skill_uuid, confirmed=false)` | Preview selection/replacement, or removal with `null`. Approval on a later user turn pins the exact reviewed snapshot, rechecks access, updates the composer, and applies it to subsequent model requests in the same turn and later turns. Does not change a project's default. |

Skills are reusable guidance for flexible chat work. Extractions are typed document schemas with validation. Workflows are explicit processing stages with defined inputs/outputs. Extraction listings exclude Skills and formatters; generic Library search retains legacy `set_type` labels (`prompt` means Skill).

| API | Contract |
| --- | --- |
| `GET /api/chat/skills/{uuid}` | Authorize an existing Library prompt and return its instruction snapshot for preview |
| `PUT /api/chat/history/{uuid}/skill` | Select the latest version using `skill_uuid`, or remove it with `null`; requires conversation ownership and no running/queued chat turn; attachment-only chats can select a Skill |
| `POST /api/chat` | Omitted `skill_uuid` retains the existing pin; `null` removes it; a different UUID authorizes and snapshots that Skill |
| `GET /api/chat/history/{uuid}` | Includes the saved `active_skill`; historical messages retain the snapshot that guided them |

Snapshots contain `uuid`, `title`, `instructions`, and a SHA-256 content `version`. The server resolves instructions; the client cannot submit a trusted instruction body. Supplying `skill_version` on a chat request rejects a changed selection with HTTP 409 before saving a message or calling the model. Reselecting through the selection endpoint explicitly adopts Library edits. Every turn rechecks access to the original Library item; removal remains possible after access is revoked.

Legacy storage remains `SearchSet.set_type = "prompt"`. Edited `SearchSetItem.searchphrase` takes precedence over creation-time `extraction_config.content`, including deliberately empty edits. No bulk database rename is needed, and existing identifiers, links, workflow references, and sharing rules remain intact. Empty instructions and instructions over 32,000 characters cannot activate. Only Library prompt records qualify; extraction/formatter records are not silently promoted.

The initial active snapshot is counted before model routing and context budgeting. Runtime instructions resolve the current pin on every model request, independently of replayed message history. It survives compaction; changing/removing it invalidates cached context estimates. Application rules and the user's current request take precedence over Skill guidance. Automatic activation, multi-Skill composition, and resources/scripts are not supported.

Certification release work must distinguish Library Skills from workflow Prompt nodes. This initial implementation does not modify published course packages, change grading requirements, transfer credit, or reset enrollments. Review the visible controls against supported courses before release, then author new Skill/artifact competencies through the existing versioned course process.

## Chat downloads

`POST /api/chat/export` accepts an authenticated request with `format: html | docx | xlsx` and an ordered `messages` array of `{role: user | assistant, content, tools: string[], evidence}`. The client normalizes visible messages, removes thinking blocks, and includes recorded provenance and warnings. The server deterministically renders those supplied contents; it does not load conversations, retrieve files, call a model, or publish anything. This is a transcript download, not a verified record of database history.

Limits: 1–1,000 messages, 500,000 total characters, 100 tables, 20,000 table cells, and 100 columns per table. The endpoint is rate limited to 10 requests/minute. Unsupported control characters and oversized content return 422; responses use `Cache-Control: no-store` and attachment disposition. Rendering runs outside the event loop.

HTML disables raw HTML and remote images and includes a restrictive CSP. Word stores readable link destinations. Excel uses literal text cells for formula-like values and keeps the transcript plus every Markdown table; plain decimals up to 15 digits become numeric cells, while leading-zero and longer identifiers remain text. Transcript cells split at 30,000 characters; oversized table cells return 422 rather than truncate. Legacy TXT/CSV downloads and feedback APIs remain compatible with older clients; the current UI no longer submits chat ratings.

## See also

- [HTML_ARTIFACTS.md](./HTML_ARTIFACTS.md) — hosted static pages; `create_html_artifact`, `get_html_artifact`, `revise_html_artifact`; workflow output delivery; revision and sharing contracts; deployment requirements

- [AGENTIC_CHAT_USER_GUIDE.md](./AGENTIC_CHAT_USER_GUIDE.md) — end-user guide to what the chat can do
- [QUALITY_SIGNALS_EXPLAINED.md](./QUALITY_SIGNALS_EXPLAINED.md) — the trust layer in depth
- [DEPLOY.md](../DEPLOY.md#agentic-chat-web-access) — operator configuration for web search and URL fetching
- [AUTHORIZATION_MATRIX.md](../AUTHORIZATION_MATRIX.md) — platform-wide permission model
