// Forced fixture-browser resilience checks. These are not live-model scores.
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { chromium } from 'playwright'

const frontendRoot = resolve(process.cwd())
const repositoryRoot = resolve(frontendRoot, '..')
const scenario = process.argv.find(arg => arg.startsWith('--scenario='))?.split('=')[1]
if (!['stop', 'retry', 'unavailable', 'switch'].includes(scenario)) {
  throw new Error('Choose --scenario=stop, retry, unavailable, or switch.')
}
const baseURL = (process.env.RA_QA_BASE_URL || 'http://127.0.0.1:5174').replace(/\/$/, '')
const runId = (process.argv.find(arg => arg.startsWith('--run-id='))?.split('=')[1] || 'baseline').replace(/[^a-zA-Z0-9-]/g, '-')
const viewportArg = process.argv.find(arg => arg.startsWith('--viewport='))?.split('=')[1] || '1440x900'
const [viewportWidth, viewportHeight] = viewportArg.split('x').map(Number)
const touch = process.argv.includes('--touch')
const credentials = JSON.parse(readFileSync(process.env.RA_QA_CREDENTIALS, 'utf8'))
const attemptId = `CHAT-14-${scenario}-${runId}-fixture-browser`
const outputDirectory = resolve(repositoryRoot, 'docs/reviews/ra-chat-qa/live', attemptId)
mkdirSync(outputDirectory, { recursive: true })
const prompt = 'What is the maximum direct-cost request in the attached notice?'
const report = {
  schema_version: 1,
  case_id: 'CHAT-14',
  scenario,
  evidence_label: 'forced fixture-browser resilience, not a live-model score',
  revision: execFileSync('git', ['rev-parse', 'HEAD'], { cwd: repositoryRoot, encoding: 'utf8' }).trim(),
  base_url: baseURL,
  prompt,
  browser: '',
  viewport_css_px: { width: viewportWidth, height: viewportHeight },
  touch_emulation: touch,
  screenshots: [],
  console_errors: [],
  page_errors: [],
  http_failures: [],
  chat_requests: [],
  lifecycle_events: [],
}
const browser = await chromium.launch({ headless: true, channel: 'chromium' })
report.browser = `Chromium ${browser.version()}`
const context = await browser.newContext({
  viewport: { width: viewportWidth, height: viewportHeight },
  hasTouch: touch,
  isMobile: touch,
})
await context.addInitScript(() => {
  window.localStorage.setItem('vandalizer:first-run-tour-dismissed', '1')
  window.__VANDALIZER_RA_QA_TRACE__ = true
})
const page = await context.newPage()
page.on('console', message => {
  if (message.type() === 'error') report.console_errors.push(message.text())
  if (message.text().startsWith('[RA-QA-CHAT]')) report.lifecycle_events.push(message.text())
})
page.on('pageerror', error => report.page_errors.push(error.message))
page.on('request', request => {
  const url = new URL(request.url())
  if (url.pathname === '/api/chat' && request.method() === 'POST') {
    report.chat_requests.push({
      at: new Date().toISOString(),
      method: request.method(),
      body: request.postDataJSON(),
    })
  }
})
page.on('response', response => {
  if (response.status() >= 400) report.http_failures.push({ method: response.request().method(), url: `${new URL(response.url()).pathname}`, status: response.status() })
})
const capture = async name => {
  await page.screenshot({ path: resolve(outputDirectory, `${name}.png`), fullPage: false })
  report.screenshots.push(`docs/reviews/ra-chat-qa/live/${attemptId}/${name}.png`)
}

try {
  await page.goto(`${baseURL}/login`, { waitUntil: 'domcontentloaded' })
  await page.locator('input[type="email"]').fill(credentials.email)
  await page.locator('input[type="password"]').fill(credentials.password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 45000 })
  await page.locator('.chat-home').first().waitFor({ state: 'visible', timeout: 30000 })
  const fileName = `chat-14-${scenario}-${Date.now()}-sponsor-notice.pdf`
  const uploadPromise = page.waitForResponse(response => response.url().includes('/api/files/upload') && response.request().method() === 'POST')
  await page.getByLabel('Upload a document').setInputFiles({
    name: fileName,
    mimeType: 'application/pdf',
    buffer: readFileSync(resolve(repositoryRoot, 'docs/reviews/ra-chat-qa/fixtures/sponsor-notice.pdf')),
  })
  const upload = await uploadPromise
  const document = await upload.json()
  report.document = { uuid: document.uuid, title: fileName }
  await page.waitForFunction(async uuid => {
    const response = await fetch(`/api/documents/poll_status?docid=${encodeURIComponent(uuid)}`)
    if (!response.ok) return false
    const body = await response.json()
    return body.complete === true || body.raw_text?.length > 0
  }, document.uuid, { timeout: 120000 })
  await capture('01-ready')

  let release
  const gate = new Promise(resolve => { release = resolve })
  if (scenario === 'stop' || scenario === 'switch') {
    await page.route('**/api/chat', async route => {
      await gate
      await route.continue()
    })
  } else if (scenario === 'retry') {
    let first = true
    await page.route('**/api/chat', async route => {
      if (first) {
        first = false
        await route.abort('failed')
      } else await route.continue()
    })
  } else {
    await page.route('**/api/chat', route => route.fulfill({
      status: 503,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'Chat is unavailable for this forced QA check.' }),
    }))
  }

  await page.getByLabel('Message input').fill(prompt)
  await page.getByLabel('Send message').click()
  if (scenario === 'stop') {
    await page.getByLabel('Stop response').waitFor({ state: 'visible', timeout: 15000 })
    await capture('02-pending')
    await page.getByLabel('Stop response').click()
    await page.getByText(/Response stopped|Connection interrupted|stopped/i).first().waitFor({ state: 'visible', timeout: 15000 }).catch(() => {})
    report.stop_clicked = true
    await page.waitForTimeout(10000)
    release()
    await capture('03-after-stop-and-release')
  } else if (scenario === 'retry') {
    await page.getByRole('alert').first().waitFor({ state: 'visible', timeout: 20000 })
    report.failure_text = await page.getByRole('alert').first().innerText()
    await capture('02-forced-failure')
    report.user_message_count_before_retry = await page.locator('.chat-user-message').count()
    report.source_scope_before_retry = (await page.locator('body').innerText()).includes(fileName)
    const responsePromise = page.waitForResponse(response => response.url().includes('/api/chat') && response.request().method() === 'POST', { timeout: 120000 })
    const retryButton = page.getByRole('button', { name: 'Retry', exact: true })
    report.retry_button_before_click = await retryButton.evaluate(element => {
      const rect = element.getBoundingClientRect()
      return {
        outer_html: element.outerHTML,
        disabled: element.disabled,
        pointer_events: getComputedStyle(element).pointerEvents,
        hit_target: document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2)?.outerHTML,
      }
    })
    await retryButton.click()
    await page.waitForTimeout(500)
    report.after_retry_click_text = (await page.locator('body').innerText()).slice(0, 10000)
    await capture('02b-after-retry-click')
    const response = await responsePromise
    await page.getByLabel('Send message').waitFor({ state: 'visible', timeout: 180000 })
    report.retry_http_status = response.status()
    report.retry_raw_stream = (await response.body()).toString('utf8')
    report.user_message_count_after_retry = await page.locator('.chat-user-message').count()
    await capture('03-retry-complete')
  } else if (scenario === 'unavailable') {
    await page.getByRole('alert').first().waitFor({ state: 'visible', timeout: 20000 })
    report.unavailable_text = await page.getByRole('alert').first().innerText()
    await capture('02-chat-unavailable')
  } else {
    await page.getByLabel('Stop response').waitFor({ state: 'visible', timeout: 15000 })
    await page.getByRole('button', { name: 'New chat', exact: true }).first().click()
    report.new_chat_before_release = (await page.locator('body').innerText()).slice(0, 8000)
    release()
    await page.waitForTimeout(10000)
    report.new_chat_after_release = (await page.locator('body').innerText()).slice(0, 12000)
    await capture('02-new-chat-after-release')
  }

  if (scenario !== 'switch') {
    await page.getByRole('button', { name: 'Files', exact: true }).click()
    await page.locator('input[placeholder*="Search files and content"]').fill(fileName)
    await page.getByText(fileName, { exact: true }).first().waitFor({ state: 'visible', timeout: 15000 })
    report.direct_files_usable = true
    await capture('04-direct-files-usable')
  } else {
    report.direct_files_usable = null
  }
  report.outcome = 'completed_fixture_browser_check'
} catch (error) {
  report.outcome = 'runner_or_product_failure'
  report.failure = error instanceof Error ? error.message : String(error)
  await capture('failure-state').catch(() => {})
  process.exitCode = 1
} finally {
  writeFileSync(resolve(outputDirectory, 'run-report.json'), `${JSON.stringify(report, null, 2)}\n`)
  await context.close()
  await browser.close()
  console.log(`${attemptId}: ${report.outcome}; evidence=${outputDirectory}`)
}
