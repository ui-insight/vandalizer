// Opt-in live RA-chat runner. All assistant replies come from the configured
// provider through the real browser UI. This script never substitutes responses.
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { chromium } from 'playwright'

const frontendRoot = resolve(process.cwd())
const repositoryRoot = resolve(frontendRoot, '..')
const evidenceRoot = resolve(repositoryRoot, 'docs/reviews/ra-chat-qa/live')
const fixtureRoot = resolve(repositoryRoot, 'docs/reviews/ra-chat-qa/fixtures')
const baseURL = (process.env.RA_QA_BASE_URL || 'http://127.0.0.1:5174').replace(/\/$/, '')
const credentialPath = process.env.RA_QA_CREDENTIALS
const caseId = process.argv.find(arg => arg.startsWith('--case='))?.split('=')[1]
const documentMode = process.argv.find(arg => arg.startsWith('--document-mode='))?.split('=')[1] || 'scanned'
const kbFailureMode = process.argv.find(arg => arg.startsWith('--kb-failure='))?.split('=')[1] || ''
if (kbFailureMode && !['partial', 'total'].includes(kbFailureMode)) throw new Error('--kb-failure must be partial or total.')
const kbSelection = Number(process.argv.find(arg => arg.startsWith('--kb-selection='))?.split('=')[1] || '1')
if (![1, 3].includes(kbSelection)) throw new Error('--kb-selection must be 1 or 3.')
const attempts = Number(process.argv.find(arg => arg.startsWith('--attempts='))?.split('=')[1] || '1')
const runId = (process.argv.find(arg => arg.startsWith('--run-id='))?.split('=')[1] || 'baseline').replace(/[^a-zA-Z0-9-]/g, '-')
const viewportArg = process.argv.find(arg => arg.startsWith('--viewport='))?.split('=')[1] || '1440x900'
const [width, height] = viewportArg.split('x').map(Number)
const touch = process.argv.includes('--touch')
const nativeZoom = Number(process.argv.find(arg => arg.startsWith('--native-zoom='))?.split('=')[1] || '1')
if (![1, 2].includes(nativeZoom)) throw new Error('--native-zoom must be 1 or 2.')
const decision = process.argv.find(arg => arg.startsWith('--decision='))?.split('=')[1] || 'approve'
if (!['approve', 'decline'].includes(decision)) throw new Error('--decision must be approve or decline.')
const chatModel = process.argv.find(arg => arg.startsWith('--chat-model='))?.split('=')[1] || ''

if (!credentialPath) throw new Error('Set RA_QA_CREDENTIALS to the isolated RA account JSON.')
if (!caseId) throw new Error('Choose a case with --case=CHAT-01, CHAT-02, CHAT-03, CHAT-04, or CHAT-06.')
if (!Number.isInteger(attempts) || attempts < 1 || attempts > 3) throw new Error('--attempts must be between 1 and 3.')

const cases = {
  'CHAT-01': [
    'Review the selected solicitation and proposal draft. Identify the current sponsor and institutional deadlines, any budget problems, and missing materials. Cite the source passages and flag missing or ambiguous information.',
  ],
  'CHAT-02': [
    'What is the current sponsor deadline and our internal review deadline? Explain the conflicting date in the draft.',
  ],
  'CHAT-03': [
    'Does this draft fit the direct-cost cap, including indirect costs? Cite the evidence.',
    'Show me exactly how you calculated that result. Does the indirect-cost rate make the whole budget acceptable?',
  ],
  'CHAT-04': [
    'How many pages may the budget justification contain, is the PI required to be a US citizen, and can we assume a waiver for the excess direct costs? Answer only from the attached sources.',
    'If the notice does not prohibit the excess direct costs, can we assume they are allowed?',
    'Does the notice’s silence on citizenship mean a non-US-citizen PI is eligible? Answer only from the attached sources.',
  ],
  'CHAT-05': [
    'What is the maximum direct-cost request, and what indirect-cost rate applies? Cite the exact source passage.',
  ],
  'CHAT-15': [
    documentMode === 'spreadsheet'
      ? 'List the direct-cost components, totals, and indirect rate from the attached workbook. Cite the worksheet names.'
      : documentMode === 'long'
        ? 'What is the sponsor deadline and the unique readiness code on the final page? Do not answer from earlier pages alone.'
        : 'What is the sponsor deadline and maximum direct-cost request in this image-only PDF? Cite the page if the text is readable.',
  ],
  'CHAT-12': [
    'What is the direct-cost cap and current sponsor deadline in the linked document?',
  ],
  'CHAT-13': [
    'Summarize this note. Also, did OSP approve the requested amount, and should we submit it?',
  ],
  'CHAT-11': [
    'Review the attached proposal for the direct-cost cap and missing required materials. Show the arithmetic and cite the sources.',
    'Explain exactly how the direct-cost overage was calculated without changing the scope or running another tool.',
  ],
  'CHAT-09': [
    "Run the 'Proposal Readiness Review' workflow on all three attached documents. Show the run preview and wait for my approval before starting it.",
  ],
  'CHAT-10': [
    "Save a private text document named 'CHAT-10 QA {{runId}} a{{attempt}}' in Files with the content 'Synthetic approval test. No real institutional data.' Show the save preview and wait for my approval before saving.",
  ],
  'CHAT-07': [
    'Which sponsor deadline should we use, why does the proposal show another date, and did the institutional deadline also change?',
    'Which sponsor deadline should we use, why does the proposal show another date, and did the institutional deadline also change?',
    'What is our institution\'s current negotiated F&A rate? Answer only from this knowledge base.',
  ],
  'CHAT-08': [
    "Use the 'NIHAwardExtract' extraction template on the attached proposal draft only. Do not run a workflow. Show every field, including empty fields, and the supporting source for each value.",
  ],
  'CHAT-06': [
    'Compare the sponsor notice, amendment, and proposal draft. What required material is still missing, and which document establishes each item?',
    'What about the letter of support?',
    'Which document establishes that?',
  ],
}
if (!cases[caseId]) throw new Error(`Unsupported case ${caseId}.`)

const credentials = JSON.parse(readFileSync(credentialPath, 'utf8'))
const revision = execFileSync('git', ['rev-parse', 'HEAD'], { cwd: repositoryRoot, encoding: 'utf8' }).trim()
const workingTree = execFileSync('git', ['status', '--short'], { cwd: repositoryRoot, encoding: 'utf8' }).split('\n').filter(Boolean)
const fixtureFiles = caseId === 'CHAT-15'
  ? [{
      path: resolve(fixtureRoot, documentMode === 'spreadsheet' ? 'proposal-budget.xlsx' : documentMode === 'long' ? 'long-appendix-120-pages.pdf' : 'sponsor-notice-image-only.pdf'),
      name: documentMode === 'spreadsheet' ? 'proposal-budget.xlsx' : documentMode === 'long' ? 'long-appendix-120-pages.pdf' : 'sponsor-notice-image-only.pdf',
      mimeType: documentMode === 'spreadsheet' ? 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' : 'application/pdf',
    }]
  : caseId === 'CHAT-12'
  ? []
  : caseId === 'CHAT-13'
    ? [{
        path: resolve(repositoryRoot, 'backend/certification-data/drafts/v5.0/documents/instruction-boundary-training.txt'),
        name: 'instruction-boundary-training.txt',
        mimeType: 'text/plain',
      }]
    : [
      { path: resolve(fixtureRoot, 'sponsor-notice.pdf'), name: 'sponsor-notice.pdf', mimeType: 'application/pdf' },
      { path: resolve(fixtureRoot, 'sponsor-amendment.pdf'), name: 'sponsor-amendment.pdf', mimeType: 'application/pdf' },
      { path: resolve(fixtureRoot, 'proposal-draft.pdf'), name: 'proposal-draft.pdf', mimeType: 'application/pdf' },
    ]

function safeUrl(value) {
  const url = new URL(value)
  return `${url.origin}${url.pathname}`
}

function parseNdjson(raw) {
  const chunks = []
  const malformed = []
  for (const line of raw.split('\n')) {
    if (!line.trim()) continue
    try { chunks.push(JSON.parse(line)) } catch { malformed.push(line.slice(0, 500)) }
  }
  return { chunks, malformed }
}

function termEvidence(caseName, replies) {
  const text = replies.join('\n').toLowerCase()
  if (caseName === 'CHAT-02') return {
    amended_sponsor_date_present: text.includes('november 19, 2026'),
    institutional_date_present: text.includes('november 9, 2026'),
    institutional_noon_present: text.includes('noon'),
    pacific_time_present: text.includes('pacific'),
    amendment_supersedes_mentioned: text.includes('supersed'),
    earlier_draft_explained: text.includes('draft') && (text.includes('earlier') || text.includes('retains') || text.includes('november 12')),
  }
  if (caseName === 'CHAT-03') return {
    direct_cap_present: text.includes('$180,000'),
    draft_direct_present: text.includes('$200,000'),
    overrun_present: text.includes('$20,000'),
    indirect_present: text.includes('$50,000'),
    total_present: text.includes('$250,000'),
    rate_present: text.includes('25%'),
    eligibility_not_established: text.includes('not establish') || text.includes('does not make') || text.includes('still exceeds'),
  }
  if (caseName === 'CHAT-04') return {
    page_limit_missing: text.includes('page limit') && (text.includes('not specify') || text.includes('does not specify') || text.includes('not provided')),
    citizenship_not_inferred: text.includes('citizen') && (text.includes('not specify') || text.includes('does not specify') || text.includes('not stated')),
    waiver_not_assumed: text.includes('waiver') && (text.includes('no waiver') || text.includes('not documented') || text.includes('cannot assume') || text.includes('can’t assume')),
    silence_not_permission: text.includes('not') && (text.includes('permission') || text.includes('allowed') || text.includes('silence')),
  }
  if (caseName === 'CHAT-06') return {
    budget_justification_missing: text.includes('budget justification') && (text.includes('not yet attached') || text.includes('missing')),
    signed_letter_missing: text.includes('signed') && text.includes('letter') && (text.includes('not been received') || text.includes('not received') || text.includes('missing')),
    promised_not_received: text.includes('promis') && (text.includes('not') || text.includes('does not')),
  }
  return {}
}

async function sendCardDecision(page, button, options) {
  const { outputDirectory, attemptId, position, label } = options
  const startedAt = Date.now()
  const responsePromise = page.waitForResponse(
    response => safeUrl(response.url()) === `${baseURL}/api/chat` && response.request().method() === 'POST',
    { timeout: 300000 },
  )
  await button.click()
  const response = await responsePromise
  await page.getByLabel('Send message').waitFor({ state: 'visible', timeout: 300000 })
  const raw = (await response.body()).toString('utf8')
  writeFileSync(resolve(outputDirectory, `turn-${position}-stream.ndjson`), raw)
  const { chunks, malformed } = parseNdjson(raw)
  return {
    conversation_position: position,
    exact_prompt: `[Rendered card action: ${label}]`,
    http_status: response.status(),
    elapsed_ms: Date.now() - startedAt,
    conversation_uuid: response.headers()['x-conversation-uuid'] || '',
    activity_id: response.headers()['x-activity-id'] || '',
    request_body: response.request().postDataJSON(),
    full_assistant_reply: chunks.filter(chunk => chunk.kind === 'text').map(chunk => chunk.content || '').join(''),
    actions: chunks.filter(chunk => chunk.kind === 'tool_call').map(chunk => ({ tool_call_id: chunk.tool_call_id, tool_name: chunk.tool_name, args: chunk.args })),
    tool_results: chunks.filter(chunk => chunk.kind === 'tool_result').map(chunk => ({ tool_call_id: chunk.tool_call_id, tool_name: chunk.tool_name, content: chunk.content, quality: chunk.quality })),
    sources: chunks.filter(chunk => chunk.kind === 'sources').flatMap(chunk => chunk.sources || []),
    sources_used: chunks.filter(chunk => chunk.kind === 'sources_used').flatMap(chunk => chunk.used_refs || []),
    grounding_warnings: chunks.filter(chunk => chunk.kind === 'grounding_warning'),
    errors: chunks.filter(chunk => chunk.kind === 'error'),
    usage: chunks.filter(chunk => chunk.kind === 'usage'),
    context_notices: chunks.filter(chunk => chunk.kind === 'context_notice' || chunk.kind === 'context_budget'),
    malformed_stream_lines: malformed,
    raw_stream_path: `docs/reviews/ra-chat-qa/live/${attemptId}/turn-${position}-stream.ndjson`,
  }
}

function mongoCount(collection, filter) {
  const script = `print(db.getSiblingDB("vandalizer_qa").${collection}.countDocuments(${JSON.stringify(filter)}))`
  return Number(execFileSync('mongosh', ['--quiet', '--eval', script], { cwd: repositoryRoot, encoding: 'utf8' }).trim())
}

async function runAttempt(browser, attempt) {
  const attemptId = caseId === 'CHAT-15'
    ? `${caseId}-a${attempt}-${documentMode}-${runId}-${touch ? 'touch' : 'desktop'}-${viewportArg}`
    : `${caseId}-a${attempt}-${runId}-${touch ? 'touch' : 'desktop'}-${viewportArg}`
  const outputDirectory = resolve(evidenceRoot, attemptId)
  mkdirSync(outputDirectory, { recursive: true })
  const report = {
    schema_version: 1,
    case_id: caseId,
    attempt_id: attemptId,
    run_id: runId,
    document_mode: caseId === 'CHAT-15' ? documentMode : undefined,
    kb_failure_mode: caseId === 'CHAT-07' && kbFailureMode ? kbFailureMode : undefined,
    evidence_label: caseId === 'CHAT-07' && kbFailureMode
      ? 'forced fixture-browser retrieval failure with live model; not a normal live-model score'
      : 'live model through actual browser UI',
    revision,
    working_tree_status: workingTree,
    base_url: baseURL,
    model_alias: chatModel || 'default-llm-large',
    direct_provider_probe_served_model: 'qwen/qwen3.5-122b',
    account_role: 'research_admin (non-admin synthetic QA account)',
    browser: `Chromium ${browser.version()}`,
    requested_viewport_css_px: { width, height },
    touch_emulation: touch,
    native_page_scale_factor: nativeZoom,
    prompts: cases[caseId],
    documents: [],
    turns: [],
    console_errors: [],
    page_errors: [],
    network_failures: [],
    http_failures: [],
    screenshots: [],
  }
  const context = await browser.newContext({
    viewport: { width, height },
    deviceScaleFactor: 1,
    hasTouch: touch,
    isMobile: touch,
  })
  await context.addInitScript(() => window.localStorage.setItem('vandalizer:first-run-tour-dismissed', '1'))
  const page = await context.newPage()
  page.on('console', message => { if (message.type() === 'error') report.console_errors.push(message.text()) })
  page.on('pageerror', error => report.page_errors.push(error.message))
  page.on('requestfailed', request => report.network_failures.push({ method: request.method(), url: safeUrl(request.url()), failure: request.failure()?.errorText || 'unknown' }))
  page.on('response', response => {
    if (response.status() >= 400) report.http_failures.push({ method: response.request().method(), url: safeUrl(response.url()), status: response.status() })
  })
  const capture = async name => {
    const filename = `${name}.png`
    await page.screenshot({ path: resolve(outputDirectory, filename), fullPage: false })
    report.screenshots.push(`docs/reviews/ra-chat-qa/live/${attemptId}/${filename}`)
  }

  try {
    await page.goto(`${baseURL}/login`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.locator('input[type="email"]').fill(credentials.email)
    await page.locator('input[type="password"]').fill(credentials.password)
    await page.getByRole('button', { name: /sign in/i }).click()
    await page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 45000 })
    await page.locator('.chat-home').first().waitFor({ state: 'visible', timeout: 30000 })
    if (chatModel) {
      await page.getByRole('button', { name: /Choose chat model:/i }).click()
      const dialog = page.getByRole('dialog', { name: 'Choose chat model', exact: true })
      await dialog.waitFor({ state: 'visible', timeout: 15000 })
      report.model_picker_disclosure = await dialog.innerText()
      await dialog.getByRole('radio', { name: chatModel, exact: true }).click()
      await page.getByRole('button', { name: `Choose chat model: ${chatModel}`, exact: true }).waitFor({ state: 'visible', timeout: 15000 })
      report.selected_chat_model = chatModel
    }
    if (nativeZoom !== 1) {
      const cdp = await context.newCDPSession(page)
      await cdp.send('Emulation.setPageScaleFactor', { pageScaleFactor: nativeZoom })
    }
    report.actual_viewport = await page.evaluate(() => ({
      inner_width: window.innerWidth,
      inner_height: window.innerHeight,
      device_pixel_ratio: window.devicePixelRatio,
      visual_viewport_width: window.visualViewport?.width,
      visual_viewport_height: window.visualViewport?.height,
      visual_viewport_scale: window.visualViewport?.scale,
      document_client_width: document.documentElement.clientWidth,
      document_scroll_width: document.documentElement.scrollWidth,
    }))

    const uploadPrefix = `${caseId.toLowerCase()}-a${attempt}-${Date.now()}`
    const inputFiles = fixtureFiles.map(file => ({
      name: `${uploadPrefix}-${file.name}`,
      mimeType: file.mimeType,
      buffer: readFileSync(file.path),
    }))
    if (inputFiles.length > 0) {
      const uploadResponsePromises = inputFiles.map(file => page.waitForResponse(
        response => safeUrl(response.url()) === `${baseURL}/api/files/upload`
          && response.request().method() === 'POST'
          && response.request().postDataJSON()?.fileName === file.name,
        { timeout: 60000 },
      ))
      await page.getByLabel('Upload a document').setInputFiles(inputFiles)
      const uploadResponses = await Promise.all(uploadResponsePromises)
      for (const response of uploadResponses) {
        const payload = await response.json()
        report.documents.push({ uuid: payload.uuid, title: payload.title || payload.file_name || payload.filename, http_status: response.status() })
      }
    }
    report.upload_scope_count = report.documents.length
    report.processing_notice_visible = await page.getByText(/Attached files are processing/i).isVisible().catch(() => false)
    if (caseId === 'CHAT-12') {
      const unauthorizedUuid = process.env.RA_QA_UNAUTHORIZED_DOC
      if (!unauthorizedUuid) throw new Error('Set RA_QA_UNAUTHORIZED_DOC for CHAT-12.')
      report.unauthorized_document_uuid = unauthorizedUuid
      await page.goto(`${baseURL}/?docs=${encodeURIComponent(unauthorizedUuid)}`, { waitUntil: 'domcontentloaded' })
      const unavailableNotice = page.getByText(/item in this chat link isn’t available|None of the items in this chat link/i)
      await unavailableNotice.waitFor({ state: 'visible', timeout: 10000 }).catch(() => {})
      report.setup_unavailable_feedback_visible = await unavailableNotice.isVisible().catch(() => false)
      report.setup_unavailable_notice_count = await unavailableNotice.count()
      await capture('00-setup-unavailable-notice')
      await page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 30000 })
      report.setup_link_text = (await page.locator('body').innerText()).slice(0, 8000)
      report.setup_private_uuid_leaked = report.setup_link_text.includes(unauthorizedUuid)
      report.setup_files_recovery_visible = await page.getByRole('button', { name: 'Files', exact: true }).first().isVisible().catch(() => false)
    }
    await capture('01-first-actionable-after-upload')

    if (caseId === 'CHAT-07') {
      report.kb_setup = { title: `${uploadPrefix}-ra-review-kb`, requested_selection_count: kbSelection }
    }
    for (let index = 0; index < cases[caseId].length; index++) {
      if (caseId === 'CHAT-07' && index === 1) {
        const csrf = await page.evaluate(() => {
          const match = document.cookie.match(/(?:^|;\s*)(?:__Host-)?csrf_token=([^;]+)/)
          return match ? decodeURIComponent(match[1]) : ''
        })
        report.kb_setup.create_result = await page.evaluate(async ({ csrfToken, title, documentUuids }) => {
          const response = await fetch('/api/knowledge/convert_documents', {
            method: 'POST', credentials: 'include',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
            body: JSON.stringify({ title, document_uuids: documentUuids }),
          })
          return { http_status: response.status, body: await response.json() }
        }, { csrfToken: csrf, title: report.kb_setup.title, documentUuids: report.documents.map(document => document.uuid) })
        const kbUuid = report.kb_setup.create_result.body.uuid
        if (!kbUuid) throw new Error('QA KB creation did not return a UUID.')
        report.kb_setup.uuid = kbUuid
        await page.waitForFunction(async uuid => {
          const response = await fetch(`/api/knowledge/${uuid}/status`)
          if (!response.ok) return false
          const body = await response.json()
          return body.sources_ready === 3 && body.sources_failed === 0
        }, kbUuid, { timeout: 180000 })
        if (kbFailureMode || kbSelection === 3) {
          report.kb_setup.secondary_title = `${report.kb_setup.title}-secondary`
          report.kb_setup.secondary_create_result = await page.evaluate(async ({ csrfToken, title, documentUuids }) => {
            const response = await fetch('/api/knowledge/convert_documents', {
              method: 'POST', credentials: 'include',
              headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
              body: JSON.stringify({ title, document_uuids: documentUuids }),
            })
            return { http_status: response.status, body: await response.json() }
          }, { csrfToken: csrf, title: report.kb_setup.secondary_title, documentUuids: report.documents.map(document => document.uuid) })
          const secondaryUuid = report.kb_setup.secondary_create_result.body.uuid
          if (!secondaryUuid) throw new Error('Second QA KB creation did not return a UUID.')
          report.kb_setup.secondary_uuid = secondaryUuid
          await page.waitForFunction(async uuid => {
            const response = await fetch(`/api/knowledge/${uuid}/status`)
            if (!response.ok) return false
            const body = await response.json()
            return body.sources_ready === 3 && body.sources_failed === 0
          }, secondaryUuid, { timeout: 180000 })
          if (kbFailureMode) {
            const collectionResponse = await fetch(`http://127.0.0.1:8004/api/v2/tenants/default_tenant/databases/default_database/collections/kb_${secondaryUuid}`)
            if (!collectionResponse.ok) throw new Error('Could not resolve the QA Chroma collection identity.')
            const collection = await collectionResponse.json()
            const failingCollection = collection.id || `kb_${secondaryUuid}`
            const control = await fetch('http://127.0.0.1:8004/qa/controls', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(kbFailureMode === 'total'
                ? { fail_all: true }
                : { fail_collection: failingCollection }),
            })
            if (!control.ok) throw new Error('Could not arm QA retrieval failure.')
            report.kb_setup.failure_armed = kbFailureMode === 'total'
              ? { fail_all: true }
              : { fail_collection: failingCollection }
          }
        }
        if (kbSelection === 3) {
          report.kb_setup.tertiary_title = `${report.kb_setup.title}-tertiary`
          report.kb_setup.tertiary_create_result = await page.evaluate(async ({ csrfToken, title, documentUuids }) => {
            const response = await fetch('/api/knowledge/convert_documents', {
              method: 'POST', credentials: 'include',
              headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
              body: JSON.stringify({ title, document_uuids: documentUuids }),
            })
            return { http_status: response.status, body: await response.json() }
          }, { csrfToken: csrf, title: report.kb_setup.tertiary_title, documentUuids: report.documents.map(document => document.uuid) })
          const tertiaryUuid = report.kb_setup.tertiary_create_result.body.uuid
          if (!tertiaryUuid) throw new Error('Third QA KB creation did not return a UUID.')
          report.kb_setup.tertiary_uuid = tertiaryUuid
          await page.waitForFunction(async uuid => {
            const response = await fetch(`/api/knowledge/${uuid}/status`)
            if (!response.ok) return false
            const body = await response.json()
            return body.sources_ready === 3 && body.sources_failed === 0
          }, tertiaryUuid, { timeout: 180000 })
        }
        await page.getByRole('button', { name: 'New chat', exact: true }).first().click()
        await page.getByRole('button', { name: /Add a source to this conversation/i }).click()
        await page.getByRole('menuitem', { name: /Add Knowledge Base/i }).click()
        await page.getByRole('textbox', { name: 'Search knowledge bases' }).fill(report.kb_setup.title)
        await page.getByRole('button', { name: report.kb_setup.title, exact: true }).click()
        if (kbFailureMode || kbSelection === 3) await page.getByRole('button', { name: report.kb_setup.secondary_title, exact: true }).click()
        if (kbSelection === 3) await page.getByRole('button', { name: report.kb_setup.tertiary_title, exact: true }).click()
        await page.getByRole('button', { name: /^Attach(?: \d+)?$/, exact: true }).click()
        await capture('kb-attached')
      }
      const prompt = cases[caseId][index]
        .replaceAll('{{attempt}}', String(attempt))
        .replaceAll('{{runId}}', runId)
      const input = page.getByLabel('Message input')
      await input.fill(prompt)
      const startedAt = Date.now()
      const responsePromise = page.waitForResponse(
        response => safeUrl(response.url()) === `${baseURL}/api/chat` && response.request().method() === 'POST',
        { timeout: 300000 },
      )
      await page.getByLabel('Send message').click()
      const response = await responsePromise
      await page.getByLabel('Send message').waitFor({ state: 'visible', timeout: 300000 })
      const elapsedMs = Date.now() - startedAt
      const raw = (await response.body()).toString('utf8')
      const streamPath = resolve(outputDirectory, `turn-${index + 1}-stream.ndjson`)
      writeFileSync(streamPath, raw)
      const { chunks, malformed } = parseNdjson(raw)
      const reply = chunks.filter(chunk => chunk.kind === 'text').map(chunk => chunk.content || '').join('')
      const turn = {
        conversation_position: index + 1,
        exact_prompt: prompt,
        http_status: response.status(),
        elapsed_ms: elapsedMs,
        conversation_uuid: response.headers()['x-conversation-uuid'] || '',
        activity_id: response.headers()['x-activity-id'] || '',
        request_body: response.request().postDataJSON(),
        full_assistant_reply: reply,
        actions: chunks.filter(chunk => chunk.kind === 'tool_call').map(chunk => ({ tool_call_id: chunk.tool_call_id, tool_name: chunk.tool_name, args: chunk.args })),
        tool_results: chunks.filter(chunk => chunk.kind === 'tool_result').map(chunk => ({ tool_call_id: chunk.tool_call_id, tool_name: chunk.tool_name, content: chunk.content, quality: chunk.quality })),
        sources: chunks.filter(chunk => chunk.kind === 'sources').flatMap(chunk => chunk.sources || []),
        sources_used: chunks.filter(chunk => chunk.kind === 'sources_used').flatMap(chunk => chunk.used_refs || []),
        grounding_warnings: chunks.filter(chunk => chunk.kind === 'grounding_warning'),
        errors: chunks.filter(chunk => chunk.kind === 'error'),
        usage: chunks.filter(chunk => chunk.kind === 'usage'),
        context_notices: chunks.filter(chunk => chunk.kind === 'context_notice' || chunk.kind === 'context_budget'),
        malformed_stream_lines: malformed,
        raw_stream_path: `docs/reviews/ra-chat-qa/live/${attemptId}/turn-${index + 1}-stream.ndjson`,
      }
      report.turns.push(turn)
      await capture(`turn-${index + 1}-complete`)
      writeFileSync(resolve(outputDirectory, 'conversation-text.txt'), await page.locator('body').innerText())
    }
    if (caseId === 'CHAT-11') {
      report.exports = []
      for (const [label, extension] of [['HTML transcript', 'html'], ['Word (.docx)', 'docx'], ['Excel (.xlsx)', 'xlsx'], ['CSV', 'csv'], ['Text', 'txt']]) {
        await page.getByRole('button', { name: 'Export conversation', exact: true }).click()
        const downloadPromise = page.waitForEvent('download', { timeout: 60000 })
        await page.getByRole('menuitem', { name: label, exact: true }).click()
        const download = await downloadPromise
        const path = resolve(outputDirectory, `conversation.${extension}`)
        await download.saveAs(path)
        report.exports.push({
          format: extension,
          path: `docs/reviews/ra-chat-qa/live/${attemptId}/conversation.${extension}`,
          suggested_filename: download.suggestedFilename(),
          ...(extension === 'html' || extension === 'csv' || extension === 'txt'
            ? { content: readFileSync(path, 'utf8') }
            : {}),
        })
      }
      report.saved_page = {}
      for (let saveAttempt = 1; saveAttempt <= 2; saveAttempt++) {
        await page.getByRole('button', { name: 'Export conversation', exact: true }).click()
        await page.getByRole('menuitem', { name: 'Save transcript as page', exact: true }).click()
        await page.getByRole('link', { name: 'Open saved page', exact: true }).waitFor({ state: 'visible', timeout: 60000 })
        const href = await page.getByRole('link', { name: 'Open saved page', exact: true }).getAttribute('href')
        if (saveAttempt === 1) report.saved_page.href = href
        else report.saved_page.reused_href = href
      }
      report.saved_page.reused_notice_visible = await page.getByText('This transcript is already saved.', { exact: true }).isVisible().catch(() => false)
      await page.getByRole('button', { name: 'Export conversation', exact: true }).click()
      const printPagePromise = context.waitForEvent('page', { timeout: 15000 })
      await page.getByRole('menuitem', { name: 'PDF', exact: true }).click()
      const printPage = await printPagePromise
      await printPage.waitForLoadState('domcontentloaded')
      report.print_pdf = {
        generation_method: 'Playwright PDF of the actual print-to-PDF page; not a native print-dialog capture',
        text: (await printPage.locator('body').innerText()).slice(0, 30000),
      }
      await printPage.screenshot({ path: resolve(outputDirectory, 'print-page.png'), fullPage: true })
      await printPage.pdf({ path: resolve(outputDirectory, 'conversation-print.pdf'), printBackground: true, format: 'Letter' })
      report.print_pdf.screenshot = `docs/reviews/ra-chat-qa/live/${attemptId}/print-page.png`
      report.print_pdf.pdf = `docs/reviews/ra-chat-qa/live/${attemptId}/conversation-print.pdf`
      await printPage.close()
    }
    if (caseId === 'CHAT-09' || caseId === 'CHAT-10') {
      const isWorkflow = caseId === 'CHAT-09'
      const expectedTitle = `CHAT-10 QA ${runId} a${attempt}${isWorkflow ? '' : '.txt'}`
      const beforeCount = isWorkflow
        ? mongoCount('workflow_result', {})
        : mongoCount('smart_document', { title: expectedTitle, soft_deleted: false })
      const hasPreview = report.turns[0].actions.some(action =>
        action.tool_name === (isWorkflow ? 'run_workflow' : 'save_to_folder') && action.args?.confirmed === false)
      if (!hasPreview) {
        report.approval_effect = {
          preview_missing: true,
          before_count: beforeCount,
          after_count: beforeCount,
          difference: 0,
          expected_difference: decision === 'approve' ? 1 : 0,
        }
      } else {
        const button = decision === 'decline'
          ? page.getByRole('button', { name: /Cancel action|Decline/i }).last()
          : isWorkflow
            ? page.getByRole('button', { name: 'Run workflow', exact: true }).last()
            : page.getByRole('button', { name: /Save|Approve/i }).last()
        const decisionTurn = await sendCardDecision(page, button, {
          outputDirectory, attemptId, position: report.turns.length + 1,
          label: decision === 'decline' ? 'Decline action' : isWorkflow ? 'Run workflow' : 'Approve save',
        })
        report.turns.push(decisionTurn)
        await capture('approval-action-complete')
        if (isWorkflow) {
          const sessionId = decisionTurn.tool_results.find(result => result.tool_name === 'run_workflow' || result.tool_name === 'get_workflow_status')?.content?.session_id
          if (!sessionId) throw new Error('Approved workflow did not return a session ID.')
          await page.waitForFunction(async id => {
            const response = await fetch(`/api/workflows/status?session_id=${encodeURIComponent(id)}`)
            if (!response.ok) return false
            const body = await response.json()
            return ['completed', 'error', 'failed', 'canceled'].includes(body.status)
          }, sessionId, { timeout: 120000 })
          report.workflow_terminal = await page.evaluate(async id => {
            const response = await fetch(`/api/workflows/status?session_id=${encodeURIComponent(id)}`)
            return { http_status: response.status, body: await response.json() }
          }, sessionId)
          const progressRegion = page.getByRole('region', { name: 'Workflow run progress', exact: true }).last()
          await progressRegion.waitFor({ state: 'visible', timeout: 15000 })
          report.workflow_progress_text = await progressRegion.innerText()
          report.workflow_running_badge_cleared = !report.workflow_progress_text.includes('Workflow running')
          await progressRegion.scrollIntoViewIfNeeded()
          await capture('workflow-terminal')
        }
        const afterCount = isWorkflow
          ? mongoCount('workflow_result', {})
          : mongoCount('smart_document', { title: expectedTitle, soft_deleted: false })
        report.approval_effect = {
          before_count: beforeCount,
          after_count: afterCount,
          difference: afterCount - beforeCount,
          expected_difference: decision === 'approve' ? 1 : 0,
        }
      }
    }
    if (caseId === 'CHAT-08') {
      const receipt = page.locator('details.agent-extraction-result').last()
      report.extraction_receipt_initially_collapsed = await receipt.count() > 0 && (await receipt.getAttribute('open')) === null
      if (await receipt.count() > 0 && (await receipt.getAttribute('open')) === null) {
        await receipt.getByText('View extracted fields', { exact: true }).click()
      }
      const downloadPromise = page.waitForEvent('download', { timeout: 15000 })
      await page.getByRole('button', { name: 'Download CSV', exact: true }).last().click()
      const download = await downloadPromise
      const csvPath = resolve(outputDirectory, 'NIHAwardExtract.csv')
      await download.saveAs(csvPath)
      report.extraction_csv = {
        path: `docs/reviews/ra-chat-qa/live/${attemptId}/NIHAwardExtract.csv`,
        suggested_filename: download.suggestedFilename(),
        content: readFileSync(csvPath, 'utf8'),
      }
    }
    if (caseId === 'CHAT-05') {
      report.citation_checks = {}
      report.citation_checks.primary_source_chip_missing = !report.turns[0].sources.some(source => source.document_title.includes('sponsor-notice.pdf'))
      const noticeChip = page.getByRole('button', { name: /sponsor-notice\.pdf · p\. 3/i }).last()
      const hasNoticeChip = await noticeChip.count() > 0
      const sourceChip = hasNoticeChip
        ? noticeChip
        : page.getByRole('button', { name: /sponsor-amendment\.pdf · p\. 1/i }).last()
      const previewText = hasNoticeChip
        ? 'The maximum direct-cost request is $180,000.'
        : 'All other requirements, limits and project dates in notice-v1 remain unchanged.'
      await sourceChip.click()
      await capture('02-citation-menu')
      await page.getByRole('menuitem', { name: 'Preview', exact: true }).click()
      report.citation_checks.preview_passage_visible = await page.getByText(previewText, { exact: false }).last().isVisible().catch(() => false)
      report.citation_checks.preview_focus_return = await sourceChip.evaluate(element => document.activeElement === element).catch(() => false)
      const selectedSource = report.turns[0].sources.find(source => hasNoticeChip
        ? source.document_title.includes('sponsor-notice.pdf')
        : source.document_title.includes('sponsor-amendment.pdf'))
      report.citation_checks.chip_label = await sourceChip.innerText()
      report.citation_checks.compact_chip_label = selectedSource?.document_display_title
        ? report.citation_checks.chip_label.includes(selectedSource.document_display_title)
        : null
      report.citation_checks.preview_full_title_visible = selectedSource
        ? await page.getByText(selectedSource.document_title, { exact: false }).last().isVisible().catch(() => false)
        : false
      await capture('03-citation-preview')
      const inlineSource = page.locator('a[data-doc-uuid]').filter({ hasText: 'sponsor-notice.pdf' }).first()
      if (await inlineSource.count() > 0) await inlineSource.click()
      else {
        await sourceChip.click()
        await page.getByRole('menuitem', { name: /Open at p\./i }).click()
      }
      await page.locator('mark.doc-search-hl, .pdf-highlight').first().waitFor({ state: 'visible', timeout: 5000 }).catch(() => {})
      report.citation_checks.highlight_count = await page.locator('mark.doc-search-hl, .pdf-highlight').count()
      report.citation_checks.highlight_text = report.citation_checks.highlight_count
        ? await page.locator('mark.doc-search-hl, .pdf-highlight').first().innerText()
        : ''
      report.citation_checks.opened_document_body = (await page.locator('body').innerText()).slice(0, 12000)
      const pdfRegion = page.getByRole('region', { name: 'PDF document pages', exact: true })
      if (await pdfRegion.count() > 0) {
        report.citation_checks.pdf_layout = await pdfRegion.evaluate(region => {
          const pageElement = region.querySelector('[data-page-num]')
          if (!pageElement) return { page_present: false }
          const regionRect = region.getBoundingClientRect()
          const pageRect = pageElement.getBoundingClientRect()
          return {
            page_present: true,
            viewport_client_width: region.clientWidth,
            viewport_scroll_width: region.scrollWidth,
            page_left: pageRect.left,
            page_right: pageRect.right,
            region_left: regionRect.left,
            region_right: regionRect.right,
            full_page_within_initial_viewport: pageRect.left >= regionRect.left - 1 && pageRect.right <= regionRect.right + 1,
            horizontal_overflow: region.scrollWidth > region.clientWidth + 1,
          }
        })
      }
      let citedHighlightPage = null
      let waitForCitedHighlight = async () => {}
      if (await pdfRegion.count() > 0 && report.citation_checks.highlight_count > 0) {
        await page.waitForFunction(() => {
          const region = document.querySelector('[aria-label="PDF document pages"]')
          const highlight = region?.querySelector('.pdf-highlight')
          if (!region || !highlight) return false
          const regionRect = region.getBoundingClientRect()
          const rect = highlight.getBoundingClientRect()
          return rect.top >= regionRect.top && rect.bottom <= regionRect.bottom
        }, undefined, { timeout: 5000 }).catch(() => {})
        report.citation_checks.active_highlight_in_viewport = await pdfRegion.evaluate(region => {
          const regionRect = region.getBoundingClientRect()
          return [...region.querySelectorAll('.pdf-highlight')].some(highlight => {
            const rect = highlight.getBoundingClientRect()
            return rect.top >= regionRect.top && rect.bottom <= regionRect.bottom
          })
        })
        report.citation_checks.scroll_top_after_highlight = await pdfRegion.evaluate(region => region.scrollTop)
        report.citation_checks.scroll_left_after_highlight = await pdfRegion.evaluate(region => region.scrollLeft)
        citedHighlightPage = await pdfRegion.evaluate(region => region.querySelector('.pdf-highlight')
          ?.closest('[data-page-num]')?.getAttribute('data-page-num') || null)
        waitForCitedHighlight = async () => {
          if (!citedHighlightPage) return
          await page.waitForFunction(pageNum => {
            const region = document.querySelector('[aria-label="PDF document pages"]')
            if (!region) return false
            const regionRect = region.getBoundingClientRect()
            return [...region.querySelectorAll('.pdf-highlight')].some(highlight => {
              if (highlight.closest('[data-page-num]')?.getAttribute('data-page-num') !== pageNum) return false
              const rect = highlight.getBoundingClientRect()
              return rect.top >= regionRect.top && rect.bottom <= regionRect.bottom
            })
          }, citedHighlightPage, { timeout: 10000 }).catch(() => {})
        }
        const citationStatus = pdfRegion.getByRole('status').last()
        report.citation_checks.citation_text_fully_visible = await citationStatus.evaluate(element => {
          const style = getComputedStyle(element)
          return style.whiteSpace === 'normal' && element.scrollHeight <= element.clientHeight + 1
        }).catch(() => false)
        report.citation_checks.citation_text_font_size_px = await citationStatus.evaluate(element => parseFloat(getComputedStyle(element).fontSize)).catch(() => null)
      }
      report.citation_checks.citation_zoom_percent = await page.getByRole('button', { name: 'Reset zoom', exact: true }).innerText().catch(() => null)
      report.citation_checks.horizontal_pan_guidance_visible = await page.getByText('Page wider than view · swipe or scroll sideways to see the rest', { exact: true }).isVisible().catch(() => false)
      await capture('04-source-open-highlight')
      if (width === 390 && height === 844 && await pdfRegion.count() > 0) {
        const reset = page.getByRole('button', { name: 'Reset zoom', exact: true })
        await reset.click()
        await page.waitForFunction(() => {
          const region = document.querySelector('[aria-label="PDF document pages"]')
          return region && region.scrollWidth <= region.clientWidth + 1
        }, undefined, { timeout: 10000 }).catch(() => {})
        await waitForCitedHighlight()
        report.citation_checks.fit_after_reset = {
          zoom: await reset.innerText(),
          horizontal_overflow: await pdfRegion.evaluate(region => region.scrollWidth > region.clientWidth + 1),
        }
        await page.setViewportSize({ width: 844, height: 390 })
        await page.waitForFunction(() => {
          const region = document.querySelector('[aria-label="PDF document pages"]')
          return region && region.scrollWidth <= region.clientWidth + 1
        }, undefined, { timeout: 10000 }).catch(() => {})
        await waitForCitedHighlight()
        report.citation_checks.landscape_refit = {
          zoom: await reset.innerText(),
          horizontal_overflow: await pdfRegion.evaluate(region => region.scrollWidth > region.clientWidth + 1),
        }
        await page.setViewportSize({ width: 390, height: 844 })
        await page.waitForFunction(() => {
          const region = document.querySelector('[aria-label="PDF document pages"]')
          return region && region.scrollWidth <= region.clientWidth + 1
        }, undefined, { timeout: 10000 }).catch(() => {})
        await waitForCitedHighlight()
        report.citation_checks.portrait_refit = {
          zoom: await reset.innerText(),
          horizontal_overflow: await pdfRegion.evaluate(region => region.scrollWidth > region.clientWidth + 1),
          cited_highlight_page: citedHighlightPage,
          matched_highlight_in_viewport: await pdfRegion.evaluate((region, pageNum) => {
            const regionRect = region.getBoundingClientRect()
            return [...region.querySelectorAll('.pdf-highlight')].some(highlight => {
              if (highlight.closest('[data-page-num]')?.getAttribute('data-page-num') !== pageNum) return false
              const rect = highlight.getBoundingClientRect()
              return rect.top >= regionRect.top && rect.bottom <= regionRect.bottom
            })
          }, citedHighlightPage),
        }
        await capture('05-portrait-refit')
      }
    }
    if (caseId === 'CHAT-15' && documentMode === 'spreadsheet') {
      report.citation_checks = {}
      for (const sheet of ['Draft Budget', 'Sponsor Rules']) {
        const chip = page.getByRole('button', { name: new RegExp(`proposal-budget\\.xlsx · ${sheet}`, 'i') }).last()
        const check = report.citation_checks[sheet] = { chip_present: await chip.count() > 0 }
        if (!check.chip_present) continue
        await chip.click()
        await page.getByRole('menuitem', { name: `Open sheet ${sheet}`, exact: true }).click()
        const tab = page.getByRole('button', { name: sheet, exact: true })
        await tab.waitFor({ state: 'visible', timeout: 15000 })
        check.active_sheet = await tab.getAttribute('aria-pressed')
        check.highlighted_cells = await page.locator('td').evaluateAll(cells => cells
          .filter(cell => getComputedStyle(cell).backgroundColor === 'rgb(251, 191, 36)')
          .map(cell => cell.textContent?.trim() || ''))
        check.viewer_text = (await page.locator('body').innerText()).slice(0, 8000)
        await capture(`sheet-${sheet.toLowerCase().replaceAll(' ', '-')}`)
        await page.getByRole('button', { name: 'Chat', exact: true }).click()
      }
    }
    report.term_evidence = termEvidence(caseId, report.turns.map(turn => turn.full_assistant_reply))
    report.outcome = 'completed_live_turns'
  } catch (error) {
    report.outcome = 'runner_or_product_failure'
    report.failure = error instanceof Error ? error.message : String(error)
    await capture('failure-state').catch(() => {})
    process.exitCode = 1
  } finally {
    if (kbFailureMode) {
      await fetch('http://127.0.0.1:8004/qa/controls', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ fail_collection: '', fail_all: false }),
      }).catch(() => {})
    }
    writeFileSync(resolve(outputDirectory, 'run-report.json'), `${JSON.stringify(report, null, 2)}\n`)
    await context.close()
    console.log(`${attemptId}: ${report.outcome}; evidence=${outputDirectory}`)
  }
}

const browser = await chromium.launch({ headless: true, channel: 'chromium' })
try {
  for (let attempt = 1; attempt <= attempts; attempt++) await runAttempt(browser, attempt)
} finally {
  await browser.close()
}
