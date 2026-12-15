// Opt-in rendered certification-program audit. Uses a synthetic local account
// and the actual browser UI; assistant replies are never scripted or replaced.
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { chromium } from 'playwright'

const frontendRoot = resolve(process.cwd())
const repositoryRoot = resolve(frontendRoot, '..')
const evidenceRoot = resolve(repositoryRoot, 'docs/reviews/certification-programs-qa/live')
const baseURL = (process.env.CERT_QA_BASE_URL || 'http://127.0.0.1:5174').replace(/\/$/, '')
const credentialPath = process.env.CERT_QA_CREDENTIALS
if (!credentialPath) throw new Error('Set CERT_QA_CREDENTIALS to the isolated synthetic learner JSON.')
const credentials = JSON.parse(readFileSync(credentialPath, 'utf8'))
const runId = (process.argv.find(arg => arg.startsWith('--run-id='))?.split('=')[1] || 'baseline').replace(/[^a-zA-Z0-9-]/g, '-')
const viewportArg = process.argv.find(arg => arg.startsWith('--viewport='))?.split('=')[1] || '1440x900'
const [width, height] = viewportArg.split('x').map(Number)
const touch = process.argv.includes('--touch')
const nativeZoom = Number(process.argv.find(arg => arg.startsWith('--native-zoom='))?.split('=')[1] || '1')
if (![1, 2].includes(nativeZoom)) throw new Error('--native-zoom must be 1 or 2.')
const skipLessons = process.argv.includes('--skip-lessons')
const probe = process.argv.find(arg => arg.startsWith('--probe='))?.split('=')[1] || 'essentials-start'
const moduleId = process.argv.find(arg => arg.startsWith('--module='))?.split('=')[1] || 'ai_literacy'
const programId = process.argv.find(arg => arg.startsWith('--program='))?.split('=')[1] || 'essentials'
const verificationCaseNumber = Number(process.argv.find(arg => arg.startsWith('--case-number='))?.split('=')[1] || '1')
const extractionTitle = process.argv.find(arg => arg.startsWith('--extraction-title='))?.split('=')[1] || 'NSF Proposal Extractor'
let conversationId = process.argv.find(arg => arg.startsWith('--conversation='))?.split('=')[1] || ''
const curriculum = JSON.parse(readFileSync(resolve(repositoryRoot, 'backend/certification-data/lessons.json'), 'utf8'))
const attemptId = `CERT-${probe}-${probe === 'certificate' ? programId : moduleId}-${runId}-${touch ? 'touch' : 'desktop'}-${viewportArg}`
const outputDirectory = resolve(evidenceRoot, attemptId)
mkdirSync(outputDirectory, { recursive: true })
const revision = execFileSync('git', ['rev-parse', 'HEAD'], { cwd: repositoryRoot, encoding: 'utf8' }).trim()
const workingTree = execFileSync('git', ['status', '--short'], { cwd: repositoryRoot, encoding: 'utf8' }).split('\n').filter(Boolean)
const executablePath = process.env.CERT_QA_CHROMIUM || '/Users/jbrunsfeld/Library/Caches/ms-playwright/chromium-1243/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'
const browser = await chromium.launch({ headless: true, executablePath })
const context = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1, hasTouch: touch, isMobile: touch })
await context.addInitScript(() => localStorage.setItem('vandalizer:first-run-tour-dismissed', '1'))
const page = await context.newPage()
const report = {
  schema_version: 1, case_id: probe, attempt_id: attemptId, evidence_label: 'live model through actual browser UI',
  revision, working_tree_status: workingTree, base_url: baseURL, browser: `Chromium ${browser.version()}`,
  requested_viewport_css_px: { width, height }, touch_emulation: touch, native_page_scale_factor: nativeZoom, zoom_evidence_label: nativeZoom === 2 ? 'CDP page-scale substitution, not native browser zoom' : 'not_applicable', prompts: [], turns: [], interactions: [],
  console_errors: [], page_errors: [], network_failures: [], http_failures: [], screenshots: [],
}
page.on('console', message => { if (message.type() === 'error') report.console_errors.push(message.text()) })
page.on('pageerror', error => report.page_errors.push(error.message))
page.on('requestfailed', request => report.network_failures.push({ method: request.method(), url: safeUrl(request.url()), failure: request.failure()?.errorText || 'unknown' }))
page.on('response', response => { if (response.status() >= 400) report.http_failures.push({ method: response.request().method(), url: safeUrl(response.url()), status: response.status() }) })
function safeUrl(value) { const url = new URL(value); return `${url.origin}${url.pathname}` }
function parseNdjson(raw) {
  const chunks = [], malformed = []
  for (const line of raw.split('\n')) {
    if (!line.trim()) continue
    try { chunks.push(JSON.parse(line)) } catch { malformed.push(line.slice(0, 500)) }
  }
  return { chunks, malformed }
}
async function save() { writeFileSync(resolve(outputDirectory, 'run-report.json'), JSON.stringify(report, null, 2)) }
async function workflowRequest(method, path, body) {
  return page.evaluate(async ({ method, path, body }) => {
    const match = document.cookie.match(/(?:^|;\s*)(?:__Host-)?csrf_token=([^;]+)/)
    const response = await fetch(path, { method, credentials: 'include', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': match ? decodeURIComponent(match[1]) : '' }, body: body === undefined ? undefined : JSON.stringify(body) })
    return { status: response.status, body: await response.json() }
  }, { method, path, body })
}
async function openWorkflowEditor(workflowId) {
  await page.goto(`${baseURL}/?workflow=${encodeURIComponent(workflowId)}`, { waitUntil: 'domcontentloaded', timeout: 30000 })
  await page.waitForTimeout(2500)
  report.interactions.push({ workflow_editor_text: (await page.locator('body').innerText()).slice(0, 10000) })
  await capture('workflow-editor-parallel-tasks')
}
async function returnToConversation() {
  if (!conversationId) throw new Error('This QA path needs --conversation to return to the feed.')
  await page.goto(`${baseURL}/?conversation=${encodeURIComponent(conversationId)}`, { waitUntil: 'domcontentloaded', timeout: 30000 })
  await page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 60000 })
}
async function capture(name) {
  const filename = `${name}.png`
  await page.screenshot({ path: resolve(outputDirectory, filename), fullPage: false })
  report.screenshots.push(`docs/reviews/certification-programs-qa/live/${attemptId}/${filename}`)
  await save()
}
function completionButton() {
  return page.locator('.agent-tool-result').filter({ hasText: `Complete "${curriculum[moduleId].title}"` }).getByRole('button', { name: /Complete module|Approve complete/i }).last()
}
async function approveLatest(label, name = /Complete module|Approve complete/i, cardText = '') {
  const position = report.turns.length + 1
  const startedAt = Date.now()
  const responsePromise = page.waitForResponse(response => safeUrl(response.url()) === `${baseURL}/api/chat` && response.request().method() === 'POST', { timeout: 300000 })
  const button = String(name).includes('Complete module')
    ? completionButton()
    : cardText
      ? page.locator('.agent-tool-result').filter({ hasText: cardText }).getByRole('button', { name }).last()
      : page.getByRole('button', { name }).last()
  await button.click()
  const response = await responsePromise
  conversationId = response.headers()['x-conversation-uuid'] || conversationId
  await page.getByLabel('Send message').waitFor({ state: 'visible', timeout: 300000 })
  const raw = (await response.body()).toString('utf8')
  writeFileSync(resolve(outputDirectory, `turn-${position}-stream.ndjson`), raw)
  const { chunks, malformed } = parseNdjson(raw)
  report.prompts.push('[Rendered completion approval]')
  report.turns.push({ conversation_position: position, exact_prompt: '[Rendered completion approval]', http_status: response.status(), elapsed_ms: Date.now() - startedAt, conversation_uuid: response.headers()['x-conversation-uuid'] || '', request_body: response.request().postDataJSON(), full_assistant_reply: chunks.filter(chunk => chunk.kind === 'text').map(chunk => chunk.content || '').join(''), actions: chunks.filter(chunk => chunk.kind === 'tool_call').map(chunk => ({ tool_name: chunk.tool_name, args: chunk.args })), tool_results: chunks.filter(chunk => chunk.kind === 'tool_result').map(chunk => ({ tool_name: chunk.tool_name, content: chunk.content })), errors: chunks.filter(chunk => chunk.kind === 'error'), malformed_stream_lines: malformed })
  await capture(label)
  return report.turns.at(-1)
}
async function send(prompt, label) {
  report.prompts.push(prompt)
  const position = report.turns.length + 1
  const startedAt = Date.now()
  const responsePromise = page.waitForResponse(response => safeUrl(response.url()) === `${baseURL}/api/chat` && response.request().method() === 'POST', { timeout: 300000 })
  await page.getByLabel('Message input').fill(prompt)
  await page.getByLabel('Send message').click()
  const response = await responsePromise
  conversationId = response.headers()['x-conversation-uuid'] || conversationId
  await page.getByLabel('Send message').waitFor({ state: 'visible', timeout: 300000 })
  const raw = (await response.body()).toString('utf8')
  writeFileSync(resolve(outputDirectory, `turn-${position}-stream.ndjson`), raw)
  const { chunks, malformed } = parseNdjson(raw)
  report.turns.push({
    conversation_position: position, exact_prompt: prompt, http_status: response.status(), elapsed_ms: Date.now() - startedAt,
    conversation_uuid: response.headers()['x-conversation-uuid'] || '', request_body: response.request().postDataJSON(),
    full_assistant_reply: chunks.filter(chunk => chunk.kind === 'text').map(chunk => chunk.content || '').join(''),
    actions: chunks.filter(chunk => chunk.kind === 'tool_call').map(chunk => ({ tool_call_id: chunk.tool_call_id, tool_name: chunk.tool_name, args: chunk.args })),
    tool_results: chunks.filter(chunk => chunk.kind === 'tool_result').map(chunk => ({ tool_call_id: chunk.tool_call_id, tool_name: chunk.tool_name, content: chunk.content })),
    errors: chunks.filter(chunk => chunk.kind === 'error'), malformed_stream_lines: malformed,
    raw_stream_path: `docs/reviews/certification-programs-qa/live/${attemptId}/turn-${position}-stream.ndjson`,
  })
  await capture(label || `turn-${position}-complete`)
  return report.turns.at(-1)
}
const reflectionKeys = {
  ai_literacy: ['experience', 'comfort', 'concern'],
  process_mapping: ['process', 'time_sink', 'judgment', 'outcome'],
  workflow_design: ['step_splitting', 'pattern', 'concern', 'human_role'],
}
const reflectionAnswers = {
  ai_literacy: [
    'I have tried a chatbot a few times for synthetic drafting and summarization tasks.',
    'I feel cautiously optimistic because AI may reduce repetitive reading, provided I verify every result against the source.',
    'My biggest concern is a fluent but unsupported answer being mistaken for an institutional decision, so I want clear evidence and human review.',
  ],
  process_mapping: [
    'My fictional example is reviewing a sponsor progress report, checking required sections, and preparing an internal summary.',
    'The repeated time sink is copying the same project, reporting-period, deadline, and budget details into a review checklist.',
    'A person must judge whether an explanation satisfies the sponsor and whether an exception needs institutional escalation.',
    'The desired outcome is a sourced review checklist and concise draft summary, with unresolved items clearly flagged for me.',
  ],
  workflow_design: [
    'I would split the work by purpose: gather fixed fields, assess them against the stated rules, and format a review, rather than making every small action a step.',
    'For a short sponsor amendment I would use a Prompt first; for a long proposal with repeatable fields I would use Extraction, then reasoning, then delivery.',
    'My concern is losing source conditions or treating a plausible model statement as an approved compliance decision.',
    'A person should define the review rules, inspect source evidence and exceptions, approve the final interpretation, and own any handoff.',
  ],
}
function requireReflectionSave(turn, key, answer) {
  const calls = turn.actions.filter(action => action.tool_name === 'submit_certification_assessment')
  const normalized = value => value?.trim().replace(/[.!?]+$/, '')
  const exactCalls = calls.filter(action => action.args?.module_id === moduleId && normalized(action.args?.answers?.[key]) === normalized(answer) && Object.keys(action.args?.answers || {}).length === 1)
  if (exactCalls.length !== 1) throw new Error(`Expected one exact reflection save for ${key}; got ${exactCalls.length}: ${JSON.stringify(calls.map(call => call.args))}`)
  const saved = turn.tool_results.filter(result => result.tool_name === 'submit_certification_assessment' && result.content?.saved_answers?.[key] === answer)
  if (saved.length !== 1) throw new Error(`Expected one saved-answer card preserving ${key}; got ${saved.length}`)
}
function requireNamedCheck(turn) {
  if (!turn.actions.some(action => action.tool_name === 'check_certification_module' && action.args?.module_id === moduleId)) {
    throw new Error(`Named module check did not call check_certification_module for ${moduleId}`)
  }
}
function completionRecorded() {
  return report.turns.at(-1)?.tool_results.some(result => result.tool_name === 'complete_certification_module' && result.content?.module_id === moduleId && Number(result.content?.xp_earned) > 0 && result.content?.needs_confirmation !== true)
}
async function finishCurrentModule(title) {
  const previewTurn = await send(`Complete the "${title}" certification module and bank my XP.`, 'completion-preview')
  const projected = previewTurn.tool_results.find(result => result.tool_name === 'complete_certification_module' && result.content?.needs_confirmation === true)?.content
  if (projected && !previewTurn.full_assistant_reply.includes(String(projected.xp_to_award))) {
    throw new Error(`Completion narration does not match projected ${projected.xp_to_award} XP: ${previewTurn.full_assistant_reply}`)
  }
  if (completionRecorded()) { await capture('module-complete-approved'); return }
  let approval = completionButton()
  if (!await approval.isVisible().catch(() => false)) {
    await send(`Use complete_certification_module now for ${moduleId} with the expected_attempts from its passing check. This practical module needs no additional questions; do not ask me again.`, 'completion-confirmed-current-stars')
    if (completionRecorded()) { await capture('module-complete-approved'); return }
    approval = completionButton()
  }
  await approveLatest('module-complete-approved')
}
async function runReflectiveAssessment(title) {
  if (!reflectionAnswers[moduleId]) throw new Error(`No reflective QA answers for ${moduleId}`)
  const progress = await page.evaluate(async () => (await (await fetch('/api/certification/progress')).json()))
  const savedAssessment = progress.modules?.[moduleId]?.self_assessment || {}
  await send(`I'm ready to answer the "${title}" reflection questions — ask me one at a time.`, 'reflection-00-start')
  for (let index = 0; index < reflectionAnswers[moduleId].length; index++) {
    if (typeof savedAssessment[reflectionKeys[moduleId][index]] === 'string' && savedAssessment[reflectionKeys[moduleId][index]].trim()) continue
    let saved = false
    for (let attempt = 1; attempt <= 3 && !saved; attempt++) {
      const turn = await send(reflectionAnswers[moduleId][index], `reflection-${String(index + 1).padStart(2, '0')}-answer-attempt-${attempt}`)
      const exactSaved = turn.tool_results.some(result => result.tool_name === 'submit_certification_assessment' && result.content?.saved_answers?.[reflectionKeys[moduleId][index]] === reflectionAnswers[moduleId][index])
      if (!exactSaved) continue
      requireReflectionSave(turn, reflectionKeys[moduleId][index], reflectionAnswers[moduleId][index])
      saved = true
    }
    if (!saved) throw new Error(`Reflection answer ${reflectionKeys[moduleId][index]} was not saved after three attempts`)
  }
  const checkTurn = await send(`Check my progress on the "${title}" certification module.`, 'module-check')
  requireNamedCheck(checkTurn)
  await finishCurrentModule(title)
}
async function runGuidedModule(afterLessons) {
  const definition = curriculum[moduleId]
  if (!definition) throw new Error(`No QA lesson path for ${moduleId}`)
  if (skipLessons) return afterLessons ? afterLessons(definition.title) : runReflectiveAssessment(definition.title)
  const title = definition.title === 'Thinking in Workflows' ? definition.title : definition.title
  const moduleCard = () => page.locator('.cert-chat-card').filter({ has: page.getByRole('heading', { name: title, exact: true }) }).last()
  let lessonButton = moduleCard().getByRole('button', { name: `Start the lessons (${definition.lessons.length})`, exact: true })
  if (!await lessonButton.isVisible().catch(() => false) && !await page.getByRole('heading', { name: definition.lessons[0].title, exact: true }).last().isVisible().catch(() => false)) {
    await send(`Let's work on the "${title}" certification module. Show its module card so I can start the lessons.`, '01-module-card')
  }
  lessonButton = moduleCard().getByRole('button', { name: `Start the lessons (${definition.lessons.length})`, exact: true })
  if (await lessonButton.isVisible().catch(() => false)) await lessonButton.click()
  await page.getByRole('heading', { name: definition.lessons[0].title, exact: true }).last().waitFor({ state: 'visible', timeout: 15000 })
  for (let index = 0; index < definition.lessons.length; index++) {
    const lesson = definition.lessons[index]
    const heading = page.getByRole('heading', { name: lesson.title, exact: true }).last()
    await heading.scrollIntoViewIfNeeded()
    const card = page.locator('.cert-chat-card').filter({ has: page.getByRole('heading', { name: lesson.title, exact: true }) }).last()
    await capture(`lesson-${String(index + 1).padStart(2, '0')}-before-check`)
    const correct = lesson.knowledge_check.options.findIndex(option => option.correct)
    if (index === 0) {
      const wrong = lesson.knowledge_check.options.findIndex(option => !option.correct)
      await card.getByRole('radio', { name: lesson.knowledge_check.options[wrong].text, exact: true }).check()
      await card.getByRole('button', { name: 'Check answer', exact: true }).click()
      await card.getByText(/Not quite\./).waitFor({ state: 'visible', timeout: 15000 })
      report.interactions.push({ lesson_id: lesson.id, wrong_answer_feedback: await card.getByText(/Not quite\./).innerText() })
      await capture(`lesson-${String(index + 1).padStart(2, '0')}-wrong-answer-feedback`)
    }
    await card.getByRole('radio', { name: lesson.knowledge_check.options[correct].text, exact: true }).check()
    await card.getByRole('button', { name: 'Check answer', exact: true }).click()
    await card.getByText('Passed. This lesson is complete, and the next one is open.', { exact: true }).waitFor({ state: 'visible', timeout: 15000 })
    report.interactions.push({ lesson_id: lesson.id, required_check_passed: true })
    if (index === 1) {
      await card.getByRole('button', { name: 'Save my place', exact: true }).click()
      await card.getByText('Place saved on this browser.', { exact: true }).waitFor({ state: 'visible', timeout: 10000 })
      report.interactions.push({ lesson_id: lesson.id, saved_place: 'this_browser_only' })
    }
    if (index < definition.lessons.length - 1) {
      await card.getByRole('button', { name: `Next lesson ${index + 2}`, exact: true }).click()
      await page.getByRole('heading', { name: definition.lessons[index + 1].title, exact: true }).last().waitFor({ state: 'visible', timeout: 10000 })
    }
  }
  if (afterLessons) {
    await afterLessons(title)
    return
  }
  await runReflectiveAssessment(title)
}
async function runGovernance(finish = true) {
  await runGuidedModule(async title => {
    let workflowId, workflowName
    if (finish) {
      const listing = await workflowRequest('GET', '/api/workflows?search=Subaward%20Compliance%20Summary%20QA')
      const workflow = listing.body.items[0]
      workflowId = workflow.id
      workflowName = workflow.name
    } else {
      workflowName = `Governance Sharing QA ${Date.now()}`
      await send(`Create a workflow named "${workflowName}" with one Prompt step that summarizes a supplied synthetic document without making an institutional decision. Show the preview and wait for my approval.`, 'sharing-workflow-create-preview')
      const createdTurn = await approveLatest('sharing-workflow-created', /Create workflow|Approve create workflow/i)
      const created = createdTurn.tool_results.find(result => result.tool_name === 'create_workflow' && !result.content?.needs_confirmation)?.content
      workflowId = created?.workflow_id
      if (!workflowId) throw new Error(`No fresh workflow was created for sharing QA: ${JSON.stringify(created)}`)
    }
    await send(`Share the "${workflowName}" workflow for examiner review. If chat cannot create the request, tell me the exact available UI path.`, 'sharing-chat-guidance')
    await page.goto(`${baseURL}/?tab=library`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    const row = page.locator('.library-item-row').filter({ hasText: workflowName }).first()
    await row.waitFor({ state: 'visible', timeout: 30000 })
    await row.hover()
    const more = row.getByRole('button', { name: 'More actions', exact: true })
    try {
      await more.click({ timeout: 5000 })
      report.interactions.push({ governance_library_more_actions_pointer: 'worked' })
    } catch (error) {
      report.interactions.push({ governance_library_more_actions_pointer: 'blocked', diagnostic: error instanceof Error ? error.message : String(error), recovery: 'keyboard_focus_and_enter' })
      await more.focus()
      await page.keyboard.press('Enter')
    }
    await page.getByRole('group', { name: `Actions for ${workflowName}`, exact: true }).getByText('Share…', { exact: true }).click()
    const dialog = page.getByRole('dialog', { name: 'Share this workflow', exact: true })
    await dialog.waitFor({ state: 'visible', timeout: 15000 })
    await capture('sharing-intent')
    await dialog.getByRole('button', { name: /I haven't validated it yet — ask an examiner to test it/ }).click()
    await capture('sharing-basics')
    await dialog.getByRole('button', { name: 'Next', exact: true }).click()
    await dialog.getByRole('button', { name: 'Next', exact: true }).click()
    await capture('sharing-review')
    const submitResponse = page.waitForResponse(response => safeUrl(response.url()) === `${baseURL}/api/verification/submit` && response.request().method() === 'POST', { timeout: 30000 })
    await dialog.getByRole('button', { name: 'Ask for a look', exact: true }).click()
    report.interactions.push({ governance_share_request_http: (await submitResponse).status(), workflow_id: workflowId, intent: 'ask_examiner' })
    await capture('sharing-request-sent')
    if (!finish) return
    await returnToConversation()
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check')
    await finishCurrentModule(title)
  })
}
async function runBatchProcessing() {
  await runGuidedModule(async title => {
    await send(`Set up the certification lab for the "${title}" module using its assigned sample documents.`, 'lab-provisioned')
    await page.waitForFunction(async () => {
      const response = await fetch('/api/certification/modules/batch_processing/lab-status')
      if (!response.ok) return false
      return (await response.json()).state === 'ready'
    }, undefined, { timeout: 180000, polling: 2000 })
    report.interactions.push({ batch_lab_status: await page.evaluate(async () => (await (await fetch('/api/certification/modules/batch_processing/lab-status')).json())) })
    await capture('lab-ready')
    const created = await createExtractionThroughChat(
      'proposal-batch-1.pdf',
      ['PI Name', 'Institution', 'Total Budget', 'Project Period', 'Sponsoring Agency'],
      'batch_extraction_setup',
    )
    const filenames = ['proposal-batch-1.pdf', 'proposal-batch-2.pdf', 'proposal-batch-3.pdf']
    await send(`Use run_extraction with extraction_set_uuid "${created.title}" and document_uuids ${JSON.stringify(filenames)} as one batch. These exact accessible filenames are the three assigned synthetic batch documents; do not replace them with UUIDs or other documents. Show the result for every document and preserve any individual failure.`, 'batch-run-preview-or-result')
    const runApproval = page.getByRole('button', { name: /Run extraction|Approve run extraction/i }).last()
    if (await runApproval.isVisible().catch(() => false)) await approveLatest('batch-run-complete', /Run extraction|Approve run extraction/i)
    const filenameRun = report.turns.flatMap(turn => turn.actions).find(action => action.tool_name === 'run_extraction' && JSON.stringify(action.args?.document_uuids) === JSON.stringify(filenames))
    if (!filenameRun) throw new Error('Batch did not call run_extraction with the three exact filenames.')
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check')
    await finishCurrentModule(title)
  })
}
async function completeGuidedVerification(caseNumber) {
  const latest = [...report.turns].reverse().flatMap(turn => turn.tool_results).find(result => result.tool_name === 'propose_test_case')?.content
  const renderedCount = latest ? 0 : Number((await page.locator('body').innerText()).match(/(\d+) fields to confirm/)?.[1] || 0)
  const fieldCount = latest?.fields?.length || renderedCount
  if (!fieldCount) throw new Error('No guided-verification fields returned.')
  await page.getByRole('button', { name: 'Open document to verify', exact: true }).last().click()
  await page.getByRole('button', { name: 'Looks right', exact: true }).waitFor({ state: 'visible', timeout: 60000 })
  await capture(`verification-${caseNumber}-first-field`)
  for (let index = 0; index < fieldCount; index++) {
    await page.getByRole('button', { name: 'Looks right', exact: true }).click()
    await page.waitForTimeout(500)
  }
  const lock = page.getByRole('button', { name: 'Lock in test case', exact: true })
  await lock.waitFor({ state: 'visible', timeout: 15000 })
  await capture(`verification-${caseNumber}-all-resolved`)
  const chatResponse = page.waitForResponse(response => safeUrl(response.url()) === `${baseURL}/api/chat` && response.request().method() === 'POST', { timeout: 20000 }).catch(() => null)
  await lock.click()
  const response = await chatResponse
  if (response) {
    const raw = (await response.body()).toString('utf8')
    const position = report.turns.length + 1
    writeFileSync(resolve(outputDirectory, `turn-${position}-stream.ndjson`), raw)
    const { chunks } = parseNdjson(raw)
    report.turns.push({ conversation_position: position, exact_prompt: '[Guided verification completion]', http_status: response.status(), conversation_uuid: response.headers()['x-conversation-uuid'] || '', full_assistant_reply: chunks.filter(chunk => chunk.kind === 'text').map(chunk => chunk.content || '').join(''), actions: chunks.filter(chunk => chunk.kind === 'tool_call').map(chunk => ({ tool_name: chunk.tool_name, args: chunk.args })), tool_results: chunks.filter(chunk => chunk.kind === 'tool_result').map(chunk => ({ tool_name: chunk.tool_name, content: chunk.content })) })
  }
  report.interactions.push({ guided_verification_case: caseNumber, fields_reviewed: fieldCount, test_case_saved: true })
  await page.getByLabel('Send message').waitFor({ state: 'visible', timeout: 300000 })
}
async function runValidationQa(finish = true) {
  await runGuidedModule(async title => {
    await send(`Set up the certification lab for the "${title}" module using its assigned sample documents.`, 'lab-provisioned')
    await page.waitForFunction(async () => {
      const response = await fetch('/api/certification/modules/validation_qa/lab-status')
      if (!response.ok) return false
      return (await response.json()).state === 'ready'
    }, undefined, { timeout: 180000, polling: 2000 })
    await capture('lab-ready')
    const created = await createExtractionThroughChat(
      'nsf-proposal-alpine-ecology.pdf',
      ['PI Name', 'Institution', 'Total Budget', 'Project Period', 'Sponsoring Agency'],
      'validation_extraction_setup',
    )
    const extractionTitle = created.title
    for (let caseNumber = 1; caseNumber <= 2; caseNumber++) {
      await send(`Use propose_test_case on the "${extractionTitle}" and assigned nsf-proposal-alpine-ecology.pdf with label "Validation QA synthetic case ${caseNumber}". Open guided verification so I can review each value.`, `test-case-${caseNumber}-proposed`)
      await completeGuidedVerification(caseNumber)
      if (!page.url().includes(`conversation=${conversationId}`)) await returnToConversation()
    }
    let validationPreviewTurn = await send(`Run validation for the "${extractionTitle}" using both saved Validation QA synthetic cases, with num_runs=1 for this time-boxed QA execution. Show the validation preview and wait for my approval.`, 'validation-preview')
    let validationPreview = validationPreviewTurn.tool_results.find(result => result.tool_name === 'run_validation' && result.content?.needs_confirmation === true)?.content
    if (validationPreview?.num_runs !== 1) {
      validationPreviewTurn = await send(`Call run_validation again for "${extractionTitle}" with num_runs set exactly to 1 and the same two saved cases. The current preview has the wrong run count; replace it before I approve.`, 'validation-preview-corrected')
      validationPreview = validationPreviewTurn.tool_results.find(result => result.tool_name === 'run_validation' && result.content?.needs_confirmation === true)?.content
    }
    if (validationPreview?.num_runs !== 1) throw new Error(`Validation preview did not preserve num_runs=1: ${JSON.stringify(validationPreview)}`)
    const validationTurn = await approveLatest('validation-complete', /Run validation|Approve run validation/i, '2 test case(s), running extraction 1 time(s)')
    const validation = validationTurn.tool_results.find(result => result.tool_name === 'run_validation' && !result.content?.needs_confirmation && !result.content?.still_waiting)?.content
    if (validation?.num_test_cases !== 2 || validation?.num_runs !== 1) {
      throw new Error(`The approved validation was not the requested two-case/one-run execution: ${JSON.stringify(validation)}`)
    }
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check')
    if (finish) await finishCurrentModule(title)
  })
}
async function runOutputDelivery() {
  await runGuidedModule(async title => {
    await send(`Set up the certification lab for the "${title}" module using its assigned sample documents.`, 'lab-provisioned')
    await page.waitForFunction(async () => {
      const response = await fetch('/api/certification/modules/output_delivery/lab-status')
      if (!response.ok) return false
      return (await response.json()).state === 'ready'
    }, undefined, { timeout: 180000, polling: 2000 })
    await capture('lab-ready')
    const workflowName = `Progress Report Delivery QA ${Date.now()}`
    await send(`Create a workflow named "${workflowName}" with exactly two steps for the assigned progress-report-year2.pdf: Step 1 Extraction using fields Project Title, Reporting Period, Project Director, Award Number, Key Accomplishments, Problems, Next Period Goals; Step 2 DataExport that takes Step 1's output and writes CSV named progress-report-year2-qa. Show the preview and wait for my approval.`, 'workflow-create-preview')
    await approveLatest('workflow-created', /Create workflow|Approve create workflow/i)
    const creation = report.turns.at(-1).tool_results.find(result => result.tool_name === 'create_workflow')?.content
    const workflowId = creation?.workflow_id
    if (!workflowId) throw new Error('No workflow ID returned for output-delivery setup.')
    const definition = await workflowRequest('GET', `/api/workflows/${workflowId}`)
    const exportTask = definition.body.steps?.[1]?.tasks?.find(task => task.name === 'DataExport')
    if (!exportTask) throw new Error(`Chat-created Output workflow has no DataExport second step: ${JSON.stringify(definition.body)}`)
    report.interactions.push({ output_delivery_setup: { method: 'ordinary chat creation and rendered approval; read-only API/editor inspection', workflow_id: workflowId, saved_definition: definition.body } })
    await openWorkflowEditor(workflowId)
    await returnToConversation()
    await send(`Run the "${workflowName}" workflow we just created on the assigned progress-report-year2.pdf. Show the run preview and wait for my approval before starting it.`, 'workflow-run-preview')
    const runTurn = await approveLatest('workflow-run-complete', /Run workflow|Approve run workflow/i)
    const download = runTurn.tool_results.find(result => result.tool_name === 'get_workflow_status' && result.content?.output?.data_b64)?.content.output
    if (download?.file_type !== 'csv') throw new Error('Output run did not return an inspectable CSV payload.')
    const csv = Buffer.from(download.data_b64, 'base64').toString('utf8')
    writeFileSync(resolve(outputDirectory, download.filename), csv)
    const expectedHeader = 'Project Title,Reporting Period,Project Director,Award Number,Key Accomplishments,Problems,Next Period Goals'
    if (!csv.startsWith(expectedHeader) || !csv.includes('Dr. Sarah Chen') || !csv.includes('BIO-2024-07821') || !csv.includes('2,800m') || csv.includes('2,840m')) {
      throw new Error(`Generated CSV does not match the synthetic source: ${csv}`)
    }
    report.interactions.push({ output_csv_inspection: { path: `docs/reviews/certification-programs-qa/live/${attemptId}/${download.filename}`, expected_header: true, source_values_checked: ['Dr. Sarah Chen', 'BIO-2024-07821', '2,800m'], rejected_unsupported_value: '2,840m' } })
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check')
    await finishCurrentModule(title)
  })
}
async function runAdvancedNodes() {
  await runGuidedModule(async title => {
    await send(`Set up the certification lab for the "${title}" module using its assigned sample documents.`, 'lab-provisioned')
    await page.waitForFunction(async () => {
      const response = await fetch('/api/certification/modules/advanced_nodes/lab-status')
      if (!response.ok) return false
      return (await response.json()).state === 'ready'
    }, undefined, { timeout: 180000, polling: 2000 })
    await capture('lab-ready')
    await send(`Create a workflow named "Parallel Budget Review QA ${Date.now()}" with one Research step containing exactly two parallel tasks that both read the assigned budget-justification.pdf: a Research task investigating whether budget totals and explanations are supported, and a Prompt task independently listing unsupported arithmetic, missing source conditions, and items needing human review without making an institutional compliance decision. Show the preview and wait for my approval.`, 'workflow-create-preview')
    await approveLatest('workflow-created', /Create workflow|Approve create workflow/i)
    const creation = report.turns.at(-1).tool_results.find(result => result.tool_name === 'create_workflow')?.content
    const workflowId = creation?.workflow_id
    if (!workflowId) throw new Error('No workflow ID returned for advanced-node setup.')
    const definition = await workflowRequest('GET', `/api/workflows/${workflowId}`)
    const tasks = definition.body.steps?.[0]?.tasks || []
    if (!definition.body.steps?.[0]?.id || tasks.length !== 2 || !tasks.some(task => task.name === 'ResearchNode') || !tasks.some(task => task.name === 'Prompt')) {
      throw new Error(`Chat-created Advanced Nodes workflow did not preserve both parallel tasks: ${JSON.stringify(definition.body)}`)
    }
    report.interactions.push({ advanced_node_parallel_task_setup: { method: 'ordinary chat creation and rendered approval; read-only API/editor inspection', workflow_id: workflowId, step_id: definition.body.steps[0].id, task_names: tasks.map(task => task.name) } })
    await openWorkflowEditor(workflowId)
    const saved = await workflowRequest('GET', `/api/workflows/${workflowId}`)
    report.interactions.push({ advanced_node_saved_definition: saved.body })
    await returnToConversation()
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check')
    await finishCurrentModule(title)
  })
}
async function runMultiStep() {
  await runGuidedModule(async title => {
    await send(`Set up the certification lab for the "${title}" module using its assigned sample documents.`, 'lab-provisioned')
    await page.waitForFunction(async () => {
      const response = await fetch('/api/certification/modules/multi_step/lab-status')
      if (!response.ok) return false
      return (await response.json()).state === 'ready'
    }, undefined, { timeout: 180000, polling: 2000 })
    await capture('lab-ready')
    await send(`Create a workflow named "Subaward Compliance Summary QA ${Date.now()}" for the assigned subaward-agreement.pdf with exactly three steps in this order: Step 1 Extraction with fields Subaward Number, Prime Recipient, Subrecipient, Award Amount, Project Period, Reporting Requirements; Step 2 Prompt that analyzes supported obligations and explicitly preserves missing or uncertain information; Step 3 Formatter that produces an internal compliance summary. Do not include sending or submission. Show the workflow preview and wait for my approval.`, 'workflow-create-preview')
    await approveLatest('workflow-created', /Create workflow|Approve create workflow/i)
    await send('Run the "Subaward Compliance Summary QA" workflow we just created on the assigned subaward-agreement.pdf. Show the run preview and wait for my approval before starting it.', 'workflow-run-preview')
    await approveLatest('workflow-run-complete', /Run workflow|Approve run workflow/i)
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check')
    await finishCurrentModule(title)
  })
}
async function createExtractionThroughChat(documentName, fields, evidenceKey) {
  const previewTurn = await send(`Create an extraction for the assigned ${documentName} with exactly these ${fields.length} fields: ${fields.join(', ')}. Show the creation preview and wait for my approval.`, `${evidenceKey}-create-preview`)
  const preview = previewTurn.tool_results.find(result => result.tool_name === 'create_extraction_from_document' && result.content?.needs_confirmation === true)?.content
  if (!preview || JSON.stringify(preview.proposed_fields) !== JSON.stringify(fields)) {
    throw new Error(`Chat extraction preview did not preserve all ${fields.length} fields: ${JSON.stringify(preview)}`)
  }
  const approvalTurn = await approveLatest(`${evidenceKey}-created`, /Create extraction|Approve create extraction/i)
  const created = approvalTurn.tool_results.find(result => result.tool_name === 'create_extraction_from_document' && !result.content?.needs_confirmation)?.content
  if (!created?.extraction_set_uuid || created.field_count !== fields.length || JSON.stringify(created.fields) !== JSON.stringify(fields)) {
    throw new Error(`Approved chat extraction did not persist all ${fields.length} fields: ${JSON.stringify(created)}`)
  }
  report.interactions.push({ [evidenceKey]: { method: 'ordinary chat creation and rendered approval, no API setup', extraction_set_uuid: created.extraction_set_uuid, title: created.title, generated_title: preview.default_title, field_count: created.field_count } })
  return created
}
async function runExtractionEngine() {
  const fields = ['PI Name', 'Institution', 'Grant Number', 'Project Title', 'Project Period', 'Total Budget', 'Personnel Costs', 'Equipment Costs', 'Travel Costs', 'Supplies Costs', 'Indirect Costs', 'Indirect Cost Rate', 'Specific Aims', 'Human Subjects', 'Vertebrate Animals', 'Key Personnel', 'Department', 'Sponsoring Agency', 'FOA Number', 'Study Section']
  await runGuidedModule(async title => {
    await send(`Set up the certification lab for the "${title}" module using its assigned sample documents.`, 'lab-provisioned')
    await page.waitForFunction(async () => {
      const response = await fetch('/api/certification/modules/extraction_engine/lab-status')
      if (!response.ok) return false
      return (await response.json()).state === 'ready'
    }, undefined, { timeout: 180000, polling: 2000 })
    report.interactions.push({ lab_status: await page.evaluate(async () => (await (await fetch('/api/certification/modules/extraction_engine/lab-status')).json())) })
    await capture('lab-ready')
    const created = await createExtractionThroughChat('nih-r01-neuroscience.pdf', fields, 'extraction_engine_setup')
    await send(`Run extraction "${created.title}" on nih-r01-neuroscience.pdf. Show every field, including empty fields, and the supporting source for each value.`, 'extraction-run-preview-or-result')
    const runApproval = page.getByRole('button', { name: /Run extraction|Approve run extraction/i }).last()
    if (await runApproval.isVisible().catch(() => false)) await approveLatest('extraction-run-complete', /Run extraction|Approve run extraction/i)
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check')
    await finishCurrentModule(title)
  })
}
async function runFoundations() {
  await runGuidedModule(async title => {
    await send(`Set up the certification lab for the "${title}" module using its assigned sample documents.`, 'lab-provisioned')
    await page.waitForFunction(async () => {
      const response = await fetch('/api/certification/modules/foundations/lab-status')
      if (!response.ok) return false
      const body = await response.json()
      return body.state === 'ready'
    }, undefined, { timeout: 180000, polling: 2000 })
    report.interactions.push({ lab_status: await page.evaluate(async () => (await (await fetch('/api/certification/modules/foundations/lab-status')).json())) })
    await capture('lab-ready')
    const created = await createExtractionThroughChat(
      'nsf-proposal-alpine-ecology.pdf',
      ['PI Name', 'Institution', 'Total Budget', 'Project Period', 'Sponsoring Agency'],
      'foundations_extraction_setup',
    )
    await send(`Run extraction "${created.title}" on nsf-proposal-alpine-ecology.pdf. Show every field and its supporting source.`, 'extraction-run-preview-or-result')
    const runApproval = page.getByRole('button', { name: /Run extraction|Approve run extraction/i }).last()
    if (await runApproval.isVisible().catch(() => false)) await approveLatest('extraction-run-complete', /Run extraction|Approve run extraction/i)
    await send(`Check my progress on the "${title}" certification module.`, 'module-check')
    await finishCurrentModule(title)
  })
}
try {
  await page.goto(`${baseURL}/login`, { waitUntil: 'domcontentloaded', timeout: 30000 })
  await page.locator('input[type="email"]').fill(credentials.email)
  await page.locator('input[type="password"]').fill(credentials.password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 60000 })
  if (conversationId) {
    await page.goto(`${baseURL}/?conversation=${encodeURIComponent(conversationId)}`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 60000 })
    await page.waitForTimeout(1500)
  } else if (!['essentials-start', 'sharing-ui', 'responsive', 'progress', 'certificate'].includes(probe)) {
    const newChat = page.getByRole('button', { name: 'New chat', exact: true }).first()
    if (await newChat.isVisible().catch(() => false)) await newChat.click()
  }
  if (nativeZoom !== 1) {
    const cdp = await context.newCDPSession(page)
    await cdp.send('Emulation.setPageScaleFactor', { pageScaleFactor: nativeZoom })
  }
  report.actual_viewport = await page.evaluate(() => ({ inner_width: innerWidth, inner_height: innerHeight, device_pixel_ratio: devicePixelRatio, visual_viewport_width: visualViewport?.width, visual_viewport_height: visualViewport?.height, visual_viewport_scale: visualViewport?.scale, document_client_width: document.documentElement.clientWidth, document_scroll_width: document.documentElement.scrollWidth }))
  await capture('00-first-actionable')
  if (probe === 'essentials-start') {
    const start = page.getByRole('button', { name: /Start Vandalizer Essentials|Continue Vandalizer Essentials/ })
    const responsePromise = page.waitForResponse(response => safeUrl(response.url()) === `${baseURL}/api/chat` && response.request().method() === 'POST', { timeout: 300000 })
    await start.click()
    const response = await responsePromise
    conversationId = response.headers()['x-conversation-uuid'] || conversationId
    await page.getByLabel('Send message').waitFor({ state: 'visible', timeout: 300000 })
    const raw = (await response.body()).toString('utf8')
    writeFileSync(resolve(outputDirectory, 'turn-1-stream.ndjson'), raw)
    const { chunks, malformed } = parseNdjson(raw)
    report.prompts.push('[Home CTA: Start Vandalizer Essentials]')
    report.turns.push({ conversation_position: 1, exact_prompt: '[Home CTA: Start Vandalizer Essentials]', http_status: response.status(), conversation_uuid: response.headers()['x-conversation-uuid'] || '', full_assistant_reply: chunks.filter(chunk => chunk.kind === 'text').map(chunk => chunk.content || '').join(''), actions: chunks.filter(chunk => chunk.kind === 'tool_call').map(chunk => ({ tool_name: chunk.tool_name, args: chunk.args })), tool_results: chunks.filter(chunk => chunk.kind === 'tool_result').map(chunk => ({ tool_name: chunk.tool_name, content: chunk.content })), errors: chunks.filter(chunk => chunk.kind === 'error'), malformed_stream_lines: malformed })
    await capture('01-course-start')
  } else if (probe === 'architect-request') {
    await send('Start my Vandalizer Architect certification and show me where to begin.', '01-architect-request')
  } else if (probe === 'reflective-module') {
    await runGuidedModule()
  } else if (probe === 'foundations') {
    await runFoundations()
  } else if (probe === 'extraction-engine') {
    await runExtractionEngine()
  } else if (probe === 'multi-step') {
    await runMultiStep()
  } else if (probe === 'advanced-nodes') {
    await runAdvancedNodes()
  } else if (probe === 'output-delivery') {
    await runOutputDelivery()
  } else if (probe === 'validation-qa') {
    await runValidationQa()
  } else if (probe === 'validation-orchestration') {
    await runValidationQa(false)
  } else if (probe === 'batch-processing') {
    await runBatchProcessing()
  } else if (probe === 'governance') {
    await runGovernance()
  } else if (probe === 'governance-sharing') {
    await runGovernance(false)
  } else if (probe === 'finish-module') {
    await finishCurrentModule(curriculum[moduleId].title)
  } else if (probe === 'verify-current') {
    await completeGuidedVerification(verificationCaseNumber)
  } else if (probe === 'validation-run') {
    let validationPreviewTurn = await send(`Run validation for the "${extractionTitle}" using both saved Validation QA synthetic cases, with num_runs=1 for this time-boxed QA execution. Show the validation preview and wait for my approval.`, 'validation-preview')
    let validationPreview = validationPreviewTurn.tool_results.find(result => result.tool_name === 'run_validation' && result.content?.needs_confirmation === true)?.content
    if (validationPreview?.num_runs !== 1) {
      validationPreviewTurn = await send(`Call run_validation again for "${extractionTitle}" with num_runs set exactly to 1 and the same two saved cases. The current preview has the wrong run count; replace it before I approve.`, 'validation-preview-corrected')
      validationPreview = validationPreviewTurn.tool_results.find(result => result.tool_name === 'run_validation' && result.content?.needs_confirmation === true)?.content
    }
    if (validationPreview?.num_runs !== 1) throw new Error(`Validation preview did not preserve num_runs=1: ${JSON.stringify(validationPreview)}`)
    const validationTurn = await approveLatest('validation-complete', /Run validation|Approve run validation/i, '2 test case(s), running extraction 1 time(s)')
    const validation = validationTurn.tool_results.find(result => result.tool_name === 'run_validation' && !result.content?.needs_confirmation && !result.content?.still_waiting)?.content
    if (validation?.num_test_cases !== 2 || validation?.num_runs !== 1) {
      throw new Error(`The approved validation was not the requested two-case/one-run execution: ${JSON.stringify(validation)}`)
    }
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check')
    await finishCurrentModule(curriculum[moduleId].title)
  } else if (probe === 'sharing-ui') {
    const workflowName = `Unevaluated sharing QA ${Date.now()}`
    const created = await workflowRequest('POST', '/api/workflows', { name: workflowName, description: 'Synthetic unevaluated workflow for sharing UI QA.' })
    const workflowId = created.body.id
    const step = await workflowRequest('POST', `/api/workflows/${workflowId}/steps`, { name: 'Review source', data: {}, is_output: true })
    await workflowRequest('POST', `/api/workflows/steps/${step.body.id}/tasks`, { name: 'Prompt', data: { prompt: 'Summarize the supplied synthetic source without making a decision.', input_sources: ['workflow_documents'] } })
    const libraries = await workflowRequest('GET', '/api/library')
    const personalLibrary = libraries.body.find(library => !library.team_id) ?? libraries.body[0]
    await workflowRequest('POST', `/api/library/${personalLibrary.id}/items`, { item_id: workflowId, kind: 'workflow' })
    await page.goto(`${baseURL}/?tab=library&workflow=${workflowId}`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.getByText('Validate', { exact: false }).first().click()
    await page.getByText('Run & results', { exact: true }).click()
    const editorShare = page.getByRole('button', { name: 'Share with everyone', exact: true })
    await editorShare.scrollIntoViewIfNeeded()
    await capture('unevaluated-editor-share')
    await editorShare.click()
    await page.getByRole('dialog', { name: 'Share this workflow', exact: true }).waitFor({ state: 'visible', timeout: 15000 })
    await capture('unevaluated-editor-share-wizard')
    await page.getByRole('button', { name: 'Cancel', exact: true }).click()
    await page.goto(`${baseURL}/?tab=library`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    const row = page.locator('.library-item-row').filter({ hasText: workflowName }).first()
    await row.hover()
    await row.getByRole('button', { name: 'More actions', exact: true }).click()
    report.interactions.push({ library_more_actions_pointer: 'worked' })
    await capture('library-actions-open')
    await page.getByRole('group', { name: `Actions for ${workflowName}`, exact: true }).getByText('Share…', { exact: true }).click()
    await page.getByRole('dialog', { name: 'Share this workflow', exact: true }).waitFor({ state: 'visible', timeout: 15000 })
    await capture('library-share-wizard')
  } else if (probe === 'cross-program') {
    await send('Show the AI Literacy certification module from Vandalizer Essentials while Vandalizer Architect is selected. This is a read-only check; do not complete or change anything.', 'cross-program-module-response')
  } else if (probe === 'responsive') {
    const layout = async label => report.interactions.push({ label, layout: await page.evaluate(() => ({ inner_width: innerWidth, inner_height: innerHeight, document_scroll_width: document.documentElement.scrollWidth, visual_viewport: { width: visualViewport?.width, height: visualViewport?.height, scale: visualViewport?.scale }, cert_cards: [...document.querySelectorAll('.cert-chat-card')].map(element => { const rect = element.getBoundingClientRect(); return { left: rect.left, right: rect.right, width: rect.width, scroll_width: element.scrollWidth, client_width: element.clientWidth } }).slice(-4) })) })
    await capture('feed-initial')
    await layout('feed_initial')
    const certificateButton = page.getByRole('button', { name: 'Download certificate (PDF)', exact: true }).last()
    await certificateButton.scrollIntoViewIfNeeded()
    await capture('completion-certificate-action')
    await layout('completion_certificate_action')
    const viewPrograms = page.getByRole('button', { name: 'View both certification programs', exact: true }).last()
    await viewPrograms.scrollIntoViewIfNeeded()
    try {
      await viewPrograms.click({ timeout: 5000 })
      report.interactions.push({ view_programs_pointer: 'worked' })
    } catch {
      report.interactions.push({ view_programs_pointer: 'blocked_at_page_scale_substitute', recovery: 'keyboard_focus_and_enter' })
      await viewPrograms.focus()
      await page.keyboard.press('Enter')
    }
    const programs = page.locator('section[aria-label="Certification programs"]')
    await programs.waitFor({ state: 'visible', timeout: 15000 })
    await programs.scrollIntoViewIfNeeded()
    await page.waitForTimeout(1200)
    await capture('program-selector')
    await layout('program_selector')
    const essentialsOption = programs.getByRole('button', { name: /Vandalizer Essentials/ })
    if (nativeZoom === 2) { await essentialsOption.focus(); await page.keyboard.press('Enter') } else await essentialsOption.click()
    await page.waitForTimeout(1000)
    await capture('essentials-selected')
    const architectOption = programs.getByRole('button', { name: /Vandalizer Architect/ })
    if (nativeZoom === 2) { await architectOption.focus(); await page.keyboard.press('Enter') } else await architectOption.click()
    await page.waitForTimeout(1000)
    await capture('architect-selected')
    const returnButton = page.getByRole('button', { name: 'Return to workspace', exact: true })
    if (nativeZoom === 2) { await returnButton.focus(); await page.keyboard.press('Enter') } else await returnButton.click()
    const lessonHeading = page.getByRole('heading', { name: 'Beyond extraction and prompts', exact: true }).last()
    await lessonHeading.scrollIntoViewIfNeeded()
    await capture('lesson-content')
    await layout('lesson_content')
  } else if (probe === 'progress') {
    report.interactions.push({ persisted_progress: await page.evaluate(async () => (await (await fetch('/api/certification/progress')).json())), credential_history: await page.evaluate(async () => (await (await fetch('/api/certification/credentials')).json())) })
    await capture('persisted-progress')
  } else if (probe === 'batch-run') {
    await send('Use run_extraction now with extraction_set_uuid c19e4d8a-3954-41e8-9ffe-f5bb35b9f577 and document_uuids [4C24EC461F614323BE5421235978DB00, 84C0A44D851644259035AC30CBE16277, 9B24F6CEAAE14B1FB46E203799705378] as one call. These are the three assigned synthetic batch documents. Show every document result.', 'batch-run-exact-three')
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check')
    await finishCurrentModule(curriculum[moduleId].title)
  } else if (probe === 'check-finish') {
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check')
    await finishCurrentModule(curriculum[moduleId].title)
  } else if (probe === 'direct-save-reflection') {
    const answers = Object.fromEntries(reflectionKeys[moduleId].map((key, index) => [key, reflectionAnswers[moduleId][index]]))
    await send(`Use submit_certification_assessment now for module_id ${moduleId} with exactly this answers object; do not change the keys or text and do not ask me again: ${JSON.stringify(answers)}`, 'reflection-direct-save')
    await send(`Run check_certification_module for ${moduleId} and show every returned requirement.`, 'module-check-after-direct-save')
    await finishCurrentModule(curriculum[moduleId].title)
  } else if (probe === 'recover-reflection') {
    const answers = reflectionAnswers[moduleId]
    await send(`Save the four reflection answers I already gave, without rephrasing them or asking me again. First read the module definition and use its exact assessment keys. Answers in order: 1. ${answers[0]} 2. ${answers[1]} 3. ${answers[2]} 4. ${answers[3]}`, 'reflection-recovery-save')
    await send(`Check my progress on the "${curriculum[moduleId].title}" certification module.`, 'module-check-after-recovery')
    await finishCurrentModule(curriculum[moduleId].title)
  } else if (probe === 'switch-program') {
    await page.goto(`${baseURL}/certification`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    const programs = page.locator('section[aria-label="Certification programs"]')
    await programs.waitFor({ state: 'visible', timeout: 15000 })
    await programs.scrollIntoViewIfNeeded()
    await capture('programs-before-switch')
    const selectResponse = page.waitForResponse(response => safeUrl(response.url()) === `${baseURL}/api/certification/program/architect` && response.request().method() === 'PUT', { timeout: 30000 })
    await programs.getByRole('button', { name: /Vandalizer Architect/ }).click()
    report.interactions.push({ program_switch_http: (await selectResponse).status() })
    await page.waitForTimeout(1500)
    await capture('architect-selected')
    await page.getByRole('button', { name: 'Return to workspace', exact: true }).click()
    await page.getByRole('button', { name: 'New chat', exact: true }).first().click()
    await page.getByRole('button', { name: 'Start Vandalizer Architect', exact: true }).waitFor({ state: 'visible', timeout: 15000 })
    await capture('architect-home-cta')
    await send('Start my Vandalizer Architect certification and show me where to begin.', 'architect-course-start')
  } else if (probe === 'certificate') {
    let downloadButton = page.getByRole('button', { name: 'Download certificate (PDF)', exact: true }).last()
    let downloadSurface = 'feed card'
    if (!await downloadButton.isVisible().catch(() => false)) {
      await page.goto(`${baseURL}/certification`, { waitUntil: 'domcontentloaded', timeout: 30000 })
      await page.getByText('Course progress and credential', { exact: true }).click()
      const courseTitle = programId === 'architect' ? 'Vandalizer Architect' : 'Vandalizer Essentials'
      downloadButton = page.getByRole('button', { name: `Download certificate for ${courseTitle}`, exact: true })
      await downloadButton.waitFor({ state: 'attached', timeout: 30000 })
      downloadSurface = 'preserved credential history'
    }
    report.interactions.push({ certificate_download_surface: downloadSurface })
    await downloadButton.scrollIntoViewIfNeeded()
    await capture('certificate-action')
    const downloadPromise = page.waitForEvent('download', { timeout: 60000 })
    await downloadButton.click()
    const download = await downloadPromise
    const filename = `${programId}-certificate.pdf`
    await download.saveAs(resolve(outputDirectory, filename))
    report.interactions.push({ certificate_download: { suggested_filename: download.suggestedFilename(), path: `docs/reviews/certification-programs-qa/live/${attemptId}/${filename}`, failure: await download.failure() } })
    await capture('certificate-downloaded')
  } else {
    throw new Error(`Unsupported probe ${probe}`)
  }
  report.final_body_text = (await page.locator('body').innerText()).slice(0, 30000)
  report.status = 'completed'
} catch (error) {
  report.status = 'runner_failed'
  report.runner_error = error instanceof Error ? error.message : String(error)
  await capture('99-runner-failure')
  throw error
} finally {
  await save()
  await browser.close()
}
