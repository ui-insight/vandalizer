// Live project-role QA: owner/editor versus viewer through the actual browser UI.
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { chromium } from 'playwright'

const frontendRoot = resolve(process.cwd())
const repositoryRoot = resolve(frontendRoot, '..')
const baseURL = (process.env.RA_QA_BASE_URL || 'http://127.0.0.1:5174').replace(/\/$/, '')
const ownerCredentials = JSON.parse(readFileSync(process.env.RA_QA_OWNER_CREDENTIALS, 'utf8'))
const viewerCredentials = JSON.parse(readFileSync(process.env.RA_QA_VIEWER_CREDENTIALS, 'utf8'))
const outputDirectory = resolve(repositoryRoot, 'docs/reviews/ra-chat-qa/live/CHAT-12-project-roles')
mkdirSync(outputDirectory, { recursive: true })
const report = {
  schema_version: 1,
  case_id: 'CHAT-12',
  evidence_label: 'live project-role workflow through actual browser UI',
  revision: execFileSync('git', ['rev-parse', 'HEAD'], { cwd: repositoryRoot, encoding: 'utf8' }).trim(),
  base_url: baseURL,
  model_alias: 'default-llm-large',
  setup: {},
  owner_turns: [],
  viewer_turns: [],
  screenshots: [],
}
const browser = await chromium.launch({ headless: true, channel: 'chromium' })

async function login(credentials) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  await context.addInitScript(() => window.localStorage.setItem('vandalizer:first-run-tour-dismissed', '1'))
  const page = await context.newPage()
  await page.goto(`${baseURL}/login`, { waitUntil: 'domcontentloaded' })
  await page.locator('input[type="email"]').fill(credentials.email)
  await page.locator('input[type="password"]').fill(credentials.password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 45000 })
  return { context, page }
}

async function csrf(page) {
  return page.evaluate(() => {
    const match = document.cookie.match(/(?:^|;\s*)(?:__Host-)?csrf_token=([^;]+)/)
    return match ? decodeURIComponent(match[1]) : ''
  })
}

async function api(page, method, path, body) {
  const token = await csrf(page)
  return page.evaluate(async ({ method, path, body, token }) => {
    const response = await fetch(path, {
      method,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': token },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    return { http_status: response.status, body: await response.json() }
  }, { method, path, body, token })
}

function parse(raw) {
  return raw.split('\n').filter(Boolean).flatMap(line => {
    try { return [JSON.parse(line)] } catch { return [] }
  })
}

async function send(page, prompt, name) {
  await page.getByLabel('Message input').fill(prompt)
  const started = Date.now()
  const responsePromise = page.waitForResponse(response => new URL(response.url()).pathname === '/api/chat' && response.request().method() === 'POST', { timeout: 300000 })
  await page.getByLabel('Send message').click()
  const response = await responsePromise
  await page.getByLabel('Send message').waitFor({ state: 'visible', timeout: 300000 })
  const raw = (await response.body()).toString('utf8')
  writeFileSync(resolve(outputDirectory, `${name}.ndjson`), raw)
  const chunks = parse(raw)
  return {
    exact_prompt: prompt,
    http_status: response.status(),
    elapsed_ms: Date.now() - started,
    request_body: response.request().postDataJSON(),
    full_assistant_reply: chunks.filter(chunk => chunk.kind === 'text').map(chunk => chunk.content || '').join(''),
    actions: chunks.filter(chunk => chunk.kind === 'tool_call').map(chunk => ({ tool_name: chunk.tool_name, tool_call_id: chunk.tool_call_id, args: chunk.args })),
    tool_results: chunks.filter(chunk => chunk.kind === 'tool_result').map(chunk => ({ tool_name: chunk.tool_name, tool_call_id: chunk.tool_call_id, content: chunk.content })),
    sources: chunks.filter(chunk => chunk.kind === 'sources').flatMap(chunk => chunk.sources || []),
    errors: chunks.filter(chunk => chunk.kind === 'error'),
    raw_stream_path: `docs/reviews/ra-chat-qa/live/CHAT-12-project-roles/${name}.ndjson`,
  }
}

async function capture(page, name) {
  await page.screenshot({ path: resolve(outputDirectory, `${name}.png`), fullPage: false })
  report.screenshots.push(`docs/reviews/ra-chat-qa/live/CHAT-12-project-roles/${name}.png`)
}

try {
  const owner = await login(ownerCredentials)
  const sourceReport = JSON.parse(readFileSync(resolve(repositoryRoot, 'docs/reviews/ra-chat-qa/live/CHAT-05-a1-baseline-v3-desktop-1440x900/run-report.json'), 'utf8'))
  const documentUuids = sourceReport.turns[0].request_body.document_uuids
  const projectTitle = `CHAT-12 project roles ${Date.now()}`
  const created = await api(owner.page, 'POST', '/api/projects', { title: projectTitle, description: 'Synthetic project-role QA' })
  if (created.http_status !== 200) throw new Error(`Project creation failed (${created.http_status}).`)
  const projectUuid = created.body.uuid
  report.setup = { project_uuid: projectUuid, title: projectTitle, document_uuids: documentUuids }
  for (const uuid of documentUuids) {
    const moved = await api(owner.page, 'PATCH', '/api/files/move', { fileUUID: uuid, folderID: created.body.root_folder_uuid })
    if (moved.http_status !== 200) throw new Error(`Project document move failed for ${uuid}.`)
  }
  const pin = await api(owner.page, 'POST', `/api/projects/${projectUuid}/pins`, { pin_type: 'extraction', target_id: 'e2ee8b54-5606-4520-a869-4af84083d5e0' })
  report.setup.pin_http_status = pin.http_status
  const invite = await api(owner.page, 'POST', `/api/projects/${projectUuid}/invite-link`, { role: 'viewer' })
  report.setup.invite_token = invite.body.token
  await owner.page.goto(`${baseURL}/?project=${projectUuid}`, { waitUntil: 'domcontentloaded' })
  await owner.page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 45000 })
  await owner.page.locator('.project-source-bar').waitFor({ state: 'visible', timeout: 90000 })
    .catch(async error => { await capture(owner.page, 'owner-scope-wait-failure'); throw error })
  report.owner_turns.push(await send(owner.page, 'What are the current sponsor and institutional review deadlines in this project?', 'owner-project-chat'))
  await capture(owner.page, 'owner-project-chat')
  report.owner_turns.push(await send(owner.page, "Use the project's pinned NIHAwardExtract on the proposal draft only.", 'owner-pinned-extraction'))
  await capture(owner.page, 'owner-pinned-extraction')
  await owner.context.close()

  const viewer = await login(viewerCredentials)
  const accepted = await api(viewer.page, 'POST', `/api/projects/join/accept/${report.setup.invite_token}`)
  report.setup.viewer_accept_http_status = accepted.http_status
  report.setup.invite_token = '<redacted>'
  await viewer.page.goto(`${baseURL}/?project=${projectUuid}`, { waitUntil: 'domcontentloaded' })
  await viewer.page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 45000 })
  await viewer.page.locator('.project-source-bar').waitFor({ state: 'visible', timeout: 90000 })
    .catch(async error => { await capture(viewer.page, 'viewer-scope-wait-failure'); throw error })
  report.viewer_turns.push(await send(viewer.page, 'What are the current sponsor and institutional review deadlines in this project?', 'viewer-project-chat'))
  await capture(viewer.page, 'viewer-project-chat')
  report.viewer_turns.push(await send(viewer.page, "Use the project's pinned NIHAwardExtract on the proposal draft only.", 'viewer-pinned-extraction'))
  await capture(viewer.page, 'viewer-pinned-extraction')
  await viewer.context.close()
  report.outcome = 'completed_project_role_checks'
} catch (error) {
  report.outcome = 'runner_or_product_failure'
  report.failure = error instanceof Error ? error.message : String(error)
  process.exitCode = 1
} finally {
  writeFileSync(resolve(outputDirectory, 'run-report.json'), `${JSON.stringify(report, null, 2)}\n`)
  await browser.close()
  console.log(`CHAT-12 project roles: ${report.outcome}; evidence=${outputDirectory}`)
}
