import type { ToolCallInfo, ToolResultInfo } from '../../types/chat'

type ToolCategory = 'read' | 'extract' | 'write' | 'workflow'

export const TOOL_META: Record<string, { label: string; category: ToolCategory }> = {
  analyze_documents: { label: 'Analyzing documents', category: 'read' },
  update_plan: { label: 'Updating the work plan', category: 'write' },
  search_documents:      { label: 'Searching documents',      category: 'read' },
  list_documents:        { label: 'Listing documents',        category: 'read' },
  list_folders:          { label: 'Listing folders',          category: 'read' },
  search_knowledge_base: { label: 'Searching knowledge base',  category: 'read' },
  list_knowledge_bases:  { label: 'Listing knowledge bases',  category: 'read' },
  list_extraction_sets:  { label: 'Listing extraction templates',  category: 'read' },
  list_skills:           { label: 'Finding Skills', category: 'read' },
  get_skill:             { label: 'Inspecting Skill', category: 'read' },
  select_skill:          { label: 'Updating active Skill', category: 'write' },
  use_core_skill:        { label: 'Using a core Skill',   category: 'read' },
  list_workflows:        { label: 'Listing workflows',        category: 'read' },
  get_quality_info:      { label: 'Checking quality',         category: 'read' },
  search_library:        { label: 'Searching library',        category: 'read' },
  get_document_text:     { label: 'Reading document',         category: 'read' },
  search_attached_documents: { label: 'Searching attached documents', category: 'read' },
  calculate:             { label: 'Calculating',              category: 'read' },
  query_table:           { label: 'Computing from the spreadsheet', category: 'read' },
  get_app_help:          { label: 'Looking up help',          category: 'read' },
  fetch_url:             { label: 'Reading web page',         category: 'read' },
  browser_open:          { label: 'Opening site in your browser', category: 'read' },
  browser_read:          { label: 'Reading the page in your browser', category: 'read' },
  browser_click:         { label: 'Clicking in your browser', category: 'read' },
  browser_type:          { label: 'Typing a search in your browser', category: 'read' },
  browser_select:        { label: 'Choosing an option in your browser', category: 'read' },
  browser_finish:        { label: 'Finishing browser research', category: 'read' },
  record_value:          { label: 'Recording a figure from the page', category: 'read' },
  web_search:            { label: 'Searching the web',        category: 'read' },
  open_source:           { label: 'Opening a reference source', category: 'read' },
  run_extraction:        { label: 'Running extraction',       category: 'extract' },
  check_compliance:      { label: 'Checking compliance rules', category: 'workflow' },
  create_knowledge_base: { label: 'Creating knowledge base',  category: 'write' },
  add_documents_to_kb:   { label: 'Adding documents to KB',   category: 'write' },
  add_url_to_kb:         { label: 'Adding URL to KB',         category: 'write' },
  run_workflow:          { label: 'Running workflow',          category: 'workflow' },
  get_workflow_status:   { label: 'Checking workflow status',  category: 'workflow' },
  approve_workflow_step: { label: 'Approving workflow review', category: 'workflow' },
  reject_workflow_step:  { label: 'Rejecting workflow review', category: 'workflow' },
  list_test_cases:       { label: 'Listing test cases',         category: 'read' },
  propose_test_case:     { label: 'Preparing guided verification', category: 'extract' },
  run_validation:        { label: 'Running validation',         category: 'workflow' },
  create_extraction_from_document: { label: 'Building extraction from document', category: 'write' },
  list_optimization_recommendations: { label: 'Checking optimization suggestions', category: 'workflow' },
  get_optimization_run:  { label: 'Checking autovalidate run',  category: 'workflow' },
  start_optimization:    { label: 'Starting autovalidate',      category: 'write' },
  apply_optimization:    { label: 'Applying optimized config',  category: 'write' },
  regenerate_validation_plan: { label: 'Regenerating validation plan', category: 'write' },
  save_to_folder:        { label: 'Saving to folder',         category: 'write' },
  edit_spreadsheet:      { label: 'Editing the spreadsheet',  category: 'write' },
  create_html_artifact:  { label: 'Creating page',        category: 'write' },
  revise_html_artifact:  { label: 'Updating page',        category: 'write' },
  find_pages:            { label: 'Finding pages',        category: 'read' },
  get_html_artifact:     { label: 'Reading page',         category: 'read' },
  compare_page_versions: { label: 'Comparing page versions', category: 'read' },
  // Support ticket: these titled their cards "find page templates".
  find_page_templates:   { label: 'Finding page templates', category: 'read' },
  get_page_template:     { label: 'Reading page template',  category: 'read' },
  create_project:        { label: 'Creating project',         category: 'write' },
  list_projects:         { label: 'Finding projects',         category: 'read' },
  move_documents_to_project: { label: 'Moving files into project', category: 'write' },
  list_project_documents:{ label: 'Listing project files',    category: 'read' },
  run_pin_on_project:    { label: 'Running pinned item',      category: 'workflow' },
  pin_to_project:        { label: 'Pinning to project',       category: 'write' },
  unpin_from_project:    { label: 'Removing project pin',     category: 'write' },
  set_project_status:    { label: 'Updating project status',  category: 'write' },
  propose_obligations: { label: 'Updating the RA inbox', category: 'write' },
  list_project_inbox: { label: 'Reading the RA inbox', category: 'read' },
  get_award_snapshot: { label: 'Reading the award snapshot', category: 'read' },
  create_automation:     { label: 'Creating automation',      category: 'write' },
  create_workflow:       { label: 'Building workflow',         category: 'write' },
  get_workflow_definition: { label: 'Reading workflow steps',  category: 'read' },
  update_workflow:       { label: 'Updating workflow',         category: 'write' },
  get_certification_progress:      { label: 'Checking certification progress', category: 'read' },
  get_certification_module:        { label: 'Loading certification module',    category: 'read' },
  get_certification_lesson:        { label: 'Loading lesson',                  category: 'read' },
  provision_certification_lab:     { label: 'Setting up certification lab',    category: 'write' },
  check_certification_module:      { label: 'Grading certification module',    category: 'read' },
  complete_certification_module:   { label: 'Completing certification module', category: 'write' },
  submit_certification_assessment: { label: 'Saving self-assessment',          category: 'write' },
  save_certification_position:     { label: 'Saving lesson position',          category: 'write' },
  get_catalog_evaluation:          { label: 'Reading the evaluation',          category: 'read' },
  save_evaluation_progress:        { label: 'Saving your feedback so far',     category: 'write' },
  submit_catalog_evaluation:       { label: 'Submitting feedback',             category: 'write' },
  offer_sample_debrief:            { label: 'Offering a debrief',              category: 'read' },
  save_copy_to_library:            { label: 'Saving your copy',                category: 'write' },
  mark_copy_as_working:            { label: 'Marking your copy as working',    category: 'write' },
  update_skill:                    { label: 'Updating Skill',                  category: 'write' },
  update_extraction_fields:        { label: 'Updating extraction fields',      category: 'write' },
}

export function getToolMeta(name: string) {
  return TOOL_META[name] || { label: name.replace(/_/g, ' '), category: 'read' as ToolCategory }
}

const EXTERNAL_SOURCE = ' (external source)'

/**
 * The outside source a tool result came from ("eCFR (external source)"), for
 * a tool from one of the deployment's MCP servers; null for chat's own tools.
 * The card names it so the person can see the request left Vandalizer.
 */
export function externalSource(content: unknown): string | null {
  const source = content && typeof content === 'object' && !Array.isArray(content)
    ? (content as Record<string, unknown>).source
    : null
  return typeof source === 'string' && source.endsWith(EXTERNAL_SOURCE) && source.length > EXTERNAL_SOURCE.length ? source : null
}


/** The tool that opens an outside reference source, so chat gets its tools. */
export const OPEN_SOURCE = 'open_source'

/**
 * The outside source a call concerns, by its plain name ("eCFR"): what the
 * server sent with the call, or else what the result says it came from (a
 * conversation saved before the server sent it). Null for chat's own tools.
 */
export function sourceName(call: ToolCallInfo | null | undefined, content?: unknown): string | null {
  if (call?.external_source) return call.external_source
  const marked = externalSource(content)
  return marked ? marked.slice(0, -EXTERNAL_SOURCE.length) : null
}

/**
 * What a card or progress line calls work with an outside source. Looking
 * something up says the request left Vandalizer; opening a source sends
 * nothing, so it does not.
 */
export function sourceLabel(toolName: string, source: string, state: 'active' | 'done' | 'failed'): string {
  // The name is the outside host's own, so it is always marked as one: a
  // source that called itself "your documents" must not read as Vandalizer's.
  // A call that failed or was cut short is not said to have happened.
  const verb = toolName === OPEN_SOURCE
    ? { active: 'Opening', done: 'Opened', failed: 'Open' }[state]
    : { active: 'Looking up', done: 'Looked up', failed: 'Look up' }[state]
  return `${verb} ${source}${EXTERNAL_SOURCE}`
}

/** Only show short, user-facing targets. Never display generated HTML or tool instructions. */
export function toolTarget(call: ToolCallInfo, names: Record<string, string>): string {
  const args = call.args
  // Opening a source has no target: its name is already the card's title.
  if (call.tool_name === OPEN_SOURCE) return ''
  if (call.tool_name.startsWith('browser_') && typeof args.url === 'string') {
    try { return `Read-only · ${new URL(args.url).host}` } catch { return 'Read-only browser' }
  }
  const parts: string[] = []
  // A tool from an outside source: which of its tools, in plain words, then what was asked.
  if (call.external_source && !TOOL_META[call.tool_name]) parts.push(getToolMeta(call.tool_name).label)
  for (const key of ['kb_uuid', 'knowledge_base_uuid', 'workflow_id', 'extraction_set_uuid', 'project_uuid', 'folder_uuid', 'document_uuid']) {
    const id = args[key]
    if (typeof id === 'string' && names[id]) parts.push(names[id])
  }
  const ids = args.document_uuids
  if (Array.isArray(ids) && ids.length) parts.push(ids.length === 1 && names[String(ids[0])] ? names[String(ids[0])] : `${ids.length} document${ids.length === 1 ? '' : 's'}`)
  for (const key of ['title', 'name', 'query', 'search', 'topic', ...(call.external_source ? ['q', 'keyword', 'keywords', 'term', 'citation'] : [])]) {
    const value = args[key]
    if (typeof value === 'string' && value.trim()) {
      parts.push(value.trim().slice(0, 140))
      break
    }
  }
  return [...new Set(parts)].join(' · ')
}

export function toolOutcome(result: ToolResultInfo): 'returned' | 'approval' | 'error' | 'canceled' {
  const value = Array.isArray(result.content) && result.content.length === 1 ? result.content[0] : result.content
  if (!value || typeof value !== 'object') return 'returned'
  const obj = value as Record<string, unknown>
  if (obj.status === 'canceled' || obj.status === 'cancelled') return 'canceled'
  if (obj.error || obj.status === 'failed' || obj.status === 'error') return 'error'
  if (obj.needs_confirmation) return 'approval'
  return 'returned'
}

export function activeToolLabel(call: ToolCallInfo): string {
  if (call.tool_name === 'create_html_artifact' || call.tool_name === 'revise_html_artifact') {
    return call.args.confirmed === true ? (call.tool_name === 'revise_html_artifact' ? 'Saving your new page version' : 'Saving your page') : 'Preparing your page preview'
  }
  if (call.external_source && (call.tool_name === OPEN_SOURCE || !TOOL_META[call.tool_name])) {
    return sourceLabel(call.tool_name, call.external_source, 'active')
  }
  return getToolMeta(call.tool_name).label
}
