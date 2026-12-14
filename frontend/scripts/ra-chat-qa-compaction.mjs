// Live conversation-history compaction check through the actual browser UI.
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { chromium } from 'playwright'

const repositoryRoot = resolve(process.cwd(), '..')
const baseURL = (process.env.RA_QA_BASE_URL || 'http://127.0.0.1:5174').replace(/\/$/, '')
const credentials = JSON.parse(readFileSync(process.env.RA_QA_CREDENTIALS, 'utf8'))
const runId = process.argv.find(arg => arg.startsWith('--run-id='))?.split('=')[1] || 'history-compaction'
const turnCount = Number(process.argv.find(arg => arg.startsWith('--turns='))?.split('=')[1] || '4')
if (!Number.isInteger(turnCount) || turnCount < 4 || turnCount > 12) throw new Error('--turns must be an integer from 4 to 12.')
const outputDirectory = resolve(repositoryRoot, `docs/reviews/ra-chat-qa/live/CHAT-15-${runId}-desktop-1440x900`)
mkdirSync(outputDirectory, { recursive: true })
const report = {
  case_id: 'CHAT-15',
  evidence_label: 'live conversation-history compaction through actual browser UI',
  model_alias: 'default-llm-large',
  documents: [],
  turns: [],
  screenshots: [],
  errors: [],
}
const browser = await chromium.launch({ headless: true, channel: 'chromium' })
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
await context.addInitScript(() => window.localStorage.setItem('vandalizer:first-run-tour-dismissed', '1'))
const page = await context.newPage()
page.on('pageerror', error => report.errors.push(error.message))
const capture = async name => {
  await page.screenshot({ path: resolve(outputDirectory, `${name}.png`), fullPage: false })
  report.screenshots.push(`docs/reviews/ra-chat-qa/live/CHAT-15-${runId}-desktop-1440x900/${name}.png`)
}
const parse = raw => raw.split('\n').filter(Boolean).flatMap(line => {
  try { return [JSON.parse(line)] } catch { return [] }
})
const send = async (prompt, index) => {
  await page.getByLabel('Message input').fill(prompt)
  const responsePromise = page.waitForResponse(response => {
    const url = new URL(response.url())
    return url.pathname === '/api/chat' && response.request().method() === 'POST'
  }, { timeout: 300000 })
  await page.getByLabel('Send message').click()
  const response = await responsePromise
  await page.getByLabel('Send message').waitFor({ state: 'visible', timeout: 300000 })
  const raw = (await response.body()).toString('utf8')
  writeFileSync(resolve(outputDirectory, `turn-${index}-stream.ndjson`), raw)
  const chunks = parse(raw)
  const turn = {
    position: index,
    exact_prompt: prompt,
    http_status: response.status(),
    conversation_uuid: response.headers()['x-conversation-uuid'] || '',
    full_assistant_reply: chunks.filter(chunk => chunk.kind === 'text').map(chunk => chunk.content || '').join(''),
    notices: chunks.filter(chunk => chunk.kind === 'context_notice' || chunk.kind === 'compaction'),
    errors: chunks.filter(chunk => chunk.kind === 'error'),
  }
  report.turns.push(turn)
  await capture(`turn-${index}-complete`)
}
try {
  await page.goto(`${baseURL}/login`, { waitUntil: 'domcontentloaded' })
  await page.locator('input[type="email"]').fill(credentials.email)
  await page.locator('input[type="password"]').fill(credentials.password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 45000 })
  await page.locator('.chat-home').first().waitFor({ state: 'visible', timeout: 30000 })
  const fileName = `chat-15-history-compaction-${Date.now()}-sponsor-notice.pdf`
  const uploadPromise = page.waitForResponse(response => response.url().includes('/api/files/upload') && response.request().method() === 'POST')
  await page.getByLabel('Upload a document').setInputFiles({
    name: fileName,
    mimeType: 'application/pdf',
    buffer: readFileSync(resolve(repositoryRoot, 'docs/reviews/ra-chat-qa/fixtures/sponsor-notice.pdf')),
  })
  const upload = await uploadPromise
  const document = await upload.json()
  report.documents.push({ uuid: document.uuid, title: fileName })
  await page.waitForFunction(async uuid => {
    const response = await fetch(`/api/documents/poll_status?docid=${encodeURIComponent(uuid)}`)
    if (!response.ok) return false
    const body = await response.json()
    return body.complete === true || body.raw_text?.length > 0
  }, document.uuid, { timeout: 120000 })
  const filler = 'Synthetic background for compaction only. '.repeat(850)
  for (let index = 1; index <= turnCount; index++) {
    await send(`Reply only READY. Background: ${filler}`, index)
  }
  await send('What is the maximum direct-cost request in the attached notice? Cite the exact page.', turnCount + 1)
  report.outcome = 'completed_live_history_compaction'
} catch (error) {
  report.outcome = 'runner_or_product_failure'
  report.failure = error instanceof Error ? error.message : String(error)
  await capture('failure-state').catch(() => {})
  process.exitCode = 1
} finally {
  writeFileSync(resolve(outputDirectory, 'run-report.json'), `${JSON.stringify(report, null, 2)}\n`)
  await context.close()
  await browser.close()
  console.log(`CHAT-15 history compaction: ${report.outcome}; evidence=${outputDirectory}`)
}
