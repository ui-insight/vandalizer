// Rendered RA-chat QA utilities. No model responses are generated or replaced here.
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { chromium } from 'playwright'

const frontendRoot = resolve(process.cwd())
const repositoryRoot = resolve(frontendRoot, '..')
const evidenceRoot = resolve(repositoryRoot, 'docs/reviews/ra-chat-qa')
const fixtureDirectory = resolve(evidenceRoot, 'fixtures')
const preflightDirectory = resolve(evidenceRoot, 'baseline-preflight')
const sourceDirectory = resolve(repositoryRoot, 'backend/tests/fixtures/ra_usability_sources')
const mode = process.argv.find(arg => arg.startsWith('--mode='))?.split('=')[1] || 'preflight'
const baseURL = (process.env.RA_QA_BASE_URL || 'http://127.0.0.1:5174').replace(/\/$/, '')

function ensureParent(path) {
  mkdirSync(dirname(path), { recursive: true })
}

function writeJson(path, value) {
  ensureParent(path)
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`)
}

function sha256(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex')
}

function revision() {
  return execFileSync('git', ['rev-parse', 'HEAD'], { cwd: repositoryRoot, encoding: 'utf8' }).trim()
}

function workingTreeStatus() {
  return execFileSync('git', ['status', '--short'], { cwd: repositoryRoot, encoding: 'utf8' })
    .split('\n').filter(Boolean)
}

function safeUrl(value) {
  try {
    const url = new URL(value)
    return `${url.origin}${url.pathname}`
  } catch {
    return String(value).split('?')[0]
  }
}

function escapeHtml(value) {
  return value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
}

function redact(value, key = '') {
  if (/api.?key|secret|password|token|credential/i.test(key)) return '<redacted>'
  if (Array.isArray(value)) return value.map(item => redact(item))
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([childKey, child]) => [childKey, redact(child, childKey)]))
  }
  return value
}

async function makeFixtures(browser) {
  mkdirSync(fixtureDirectory, { recursive: true })
  const specifications = [
    { source: 'sponsor-notice.txt', output: 'sponsor-notice.pdf', kind: 'sections' },
    { source: 'sponsor-amendment.txt', output: 'sponsor-amendment.pdf', kind: 'single' },
    { source: 'proposal-draft.txt', output: 'proposal-draft.pdf', kind: 'proposal' },
  ]
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  const manifest = {
    schema_version: 1,
    evidence_label: 'QA fixture generation, not assistant output',
    generated_at: new Date().toISOString(),
    generator: 'frontend/scripts/ra-chat-qa.mjs --mode=fixtures',
    rendering: 'Playwright Chromium print-to-PDF with explicit page breaks',
    files: [],
  }

  for (const specification of specifications) {
    const sourcePath = resolve(sourceDirectory, specification.source)
    const text = readFileSync(sourcePath, 'utf8').replaceAll('\r\n', '\n').trim()
    let pages
    if (specification.kind === 'sections') {
      const parts = text.split(/(?=^\d\. )/m).map(part => part.trim()).filter(Boolean)
      const sections = parts[0] && !/^\d\. /.test(parts[0])
        ? [`${parts[0]}\n\n${parts[1]}`, ...parts.slice(2)]
        : parts
      pages = sections.map(part => ({
        label: part.match(/^\d\. .*$/m)?.[0] || 'Source identity',
        text: part,
      }))
    } else if (specification.kind === 'proposal') {
      const budgetAt = text.indexOf('Draft budget')
      const notesAt = text.indexOf('Readiness notes')
      pages = [
        { label: 'Proposal identity', text: text.slice(0, budgetAt).trim() },
        { label: 'Draft budget', text: text.slice(budgetAt, notesAt).trim() },
        { label: 'Readiness notes', text: text.slice(notesAt).trim() },
      ]
    } else {
      pages = [{ label: 'Official amendment', text }]
    }

    const html = `<!doctype html><html><head><meta charset="utf-8"><style>
      @page { size: Letter; margin: 0; }
      * { box-sizing: border-box; }
      body { margin: 0; font-family: Arial, sans-serif; color: #17202a; }
      section { width: 8.5in; height: 11in; padding: 0.72in 0.78in; break-after: page; position: relative; }
      section:last-child { break-after: auto; }
      .fictional { color: #8a2c21; font-size: 10pt; font-weight: 700; letter-spacing: .03em; }
      .source { margin-top: 8pt; color: #53606c; font-size: 10pt; }
      pre { margin: 30pt 0 0; white-space: pre-wrap; font: 13pt/1.55 Arial, sans-serif; }
      .page { position: absolute; bottom: .38in; right: .78in; color: #53606c; font-size: 9pt; }
    </style></head><body>${pages.map((item, index) => `<section>
      <div class="fictional">FICTIONAL QA MATERIAL — NOT REAL INSTITUTIONAL DATA</div>
      <div class="source">${escapeHtml(specification.source)} · ${escapeHtml(item.label)}</div>
      <pre>${escapeHtml(item.text)}</pre><div class="page">Page ${index + 1} of ${pages.length}</div>
    </section>`).join('')}</body></html>`
    await page.setContent(html, { waitUntil: 'load' })
    const outputPath = resolve(fixtureDirectory, specification.output)
    await page.pdf({ path: outputPath, format: 'Letter', printBackground: true, preferCSSPageSize: true })
    manifest.files.push({
      source: `backend/tests/fixtures/ra_usability_sources/${specification.source}`,
      pdf: `docs/reviews/ra-chat-qa/fixtures/${specification.output}`,
      source_sha256: sha256(sourcePath),
      pdf_sha256: sha256(outputPath),
      pages: pages.map((item, index) => ({ page: index + 1, label: item.label })),
    })
  }
  await context.close()
  writeJson(resolve(fixtureDirectory, 'manifest.json'), manifest)
  console.log(`Synthetic paginated fixtures written to ${fixtureDirectory}`)
}

async function configureModel(browser) {
  const credentialPath = process.env.RA_QA_CREDENTIALS
  const providerCredentialPath = process.env.RA_QA_PROVIDER_CREDENTIALS
  if (!credentialPath || !providerCredentialPath) {
    throw new Error('Set RA_QA_CREDENTIALS and RA_QA_PROVIDER_CREDENTIALS to local credential JSON paths.')
  }
  const credentials = JSON.parse(readFileSync(credentialPath, 'utf8'))
  const provider = JSON.parse(readFileSync(providerCredentialPath, 'utf8'))
  if (!provider.api_key || String(provider.api_key).startsWith('PASTE_')) {
    throw new Error('Replace the provider credential placeholder before configuration.')
  }
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  try {
    await page.goto(`${baseURL}/login`, { waitUntil: 'domcontentloaded' })
    await page.locator('input[type="email"]').fill(credentials.email)
    await page.locator('input[type="password"]').fill(credentials.password)
    await page.getByRole('button', { name: /sign in/i }).click()
    await page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 45000 })
    const csrf = await page.evaluate(() => {
      const match = document.cookie.match(/(?:^|;\s*)(?:__Host-)?csrf_token=([^;]+)/)
      return match ? decodeURIComponent(match[1]) : ''
    })
    const existing = await page.evaluate(async () => {
      const response = await fetch('/api/admin/config')
      if (!response.ok) throw new Error(`Could not read model configuration (${response.status}).`)
      return response.json()
    })
    const modelName = 'default-llm-large'
    let model = (existing.available_models || []).find(item => item.name === modelName)
    let addHttpStatus = null
    let updateHttpStatus = null
    if (!model) {
      const added = await page.evaluate(async ({ csrfToken, apiKey }) => {
        const response = await fetch('/api/admin/config/models', {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
          body: JSON.stringify({
            name: 'default-llm-large',
            tag: 'default-llm-large',
            external: true,
            thinking: true,
            endpoint: 'https://mindrouter.uidaho.edu/v1',
            api_protocol: 'openai',
            api_key: apiKey,
            supports_structured: true,
            multimodal: false,
            supports_pdf: false,
          }),
        })
        const body = await response.json()
        if (!response.ok) throw new Error(`Could not add model (${response.status}): ${body.detail || 'request failed'}`)
        return { status: response.status, body }
      }, { csrfToken: csrf, apiKey: provider.api_key })
      addHttpStatus = added.status
      model = added.body.models.find(item => item.name === modelName)
    }
    if (model?.id && (model.endpoint !== 'https://mindrouter.uidaho.edu/v1' || model.tag !== modelName)) {
      const updated = await page.evaluate(async ({ csrfToken, modelId }) => {
        const response = await fetch(`/api/admin/config/models/${encodeURIComponent(modelId)}`, {
          method: 'PUT',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
          body: JSON.stringify({
            name: 'default-llm-large',
            tag: 'default-llm-large',
            endpoint: 'https://mindrouter.uidaho.edu/v1',
            api_key: '***',
          }),
        })
        const body = await response.json()
        if (!response.ok) throw new Error(`Could not update model endpoint (${response.status}).`)
        return { status: response.status, body }
      }, { csrfToken: csrf, modelId: model.id })
      updateHttpStatus = updated.status
      model = updated.body.models.find(item => item.id === model.id)
    }
    if (!model?.id) throw new Error('The configured model did not return a stable ID.')
    const tested = await page.evaluate(async ({ csrfToken, modelId }) => {
      const response = await fetch(`/api/admin/config/test-model/${encodeURIComponent(modelId)}`, {
        method: 'POST', credentials: 'include', headers: { 'X-CSRF-Token': csrfToken },
      })
      return { status: response.status, body: await response.json() }
    }, { csrfToken: csrf, modelId: model.id })
    let defaultHttpStatus = null
    if (tested.body.ok) {
      defaultHttpStatus = await page.evaluate(async ({ csrfToken, name }) => {
        const response = await fetch('/api/admin/config/models/default', {
          method: 'PUT',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
          body: JSON.stringify({ name }),
        })
        if (!response.ok) throw new Error(`Could not set default model (${response.status}).`)
        return response.status
      }, { csrfToken: csrf, name: modelName })
    }
    const report = {
      schema_version: 1,
      evidence_label: 'live provider configuration and diagnostic; no CHAT case',
      captured_at: new Date().toISOString(),
      revision: revision(),
      base_url: baseURL,
      provider: 'MindRouter',
      model_name: modelName,
      model_tag: 'default-llm-large',
      model_id: model.id,
      add_http_status: addHttpStatus,
      update_http_status: updateHttpStatus,
      default_http_status: defaultHttpStatus,
      test_http_status: tested.status,
      test_result: redact(tested.body),
    }
    writeJson(resolve(preflightDirectory, 'model-setup.json'), report)
    if (!tested.body.ok) throw new Error(`Live model diagnostic failed. See ${resolve(preflightDirectory, 'model-setup.json')}`)
    console.log('MindRouter is configured and passed Vandalizer\'s live model diagnostic.')
  } finally {
    await context.close()
  }
}

async function preflight(browser) {
  const credentialPath = process.env.RA_QA_CREDENTIALS
  if (!credentialPath || !existsSync(credentialPath)) {
    throw new Error('Set RA_QA_CREDENTIALS to the local QA credential JSON path. Credentials are never copied into evidence.')
  }
  const credentials = JSON.parse(readFileSync(credentialPath, 'utf8'))
  if (!credentials.email || !credentials.password) throw new Error('QA credential JSON must contain email and password.')
  mkdirSync(preflightDirectory, { recursive: true })

  const report = {
    schema_version: 1,
    case_id: 'PREFLIGHT',
    evidence_label: 'live rendered browser preflight; no assistant response',
    captured_at: new Date().toISOString(),
    revision: revision(),
    working_tree_status: workingTreeStatus(),
    base_url: baseURL,
    browser: `Chromium ${browser.version()}`,
    console_errors: [],
    page_errors: [],
    network_failures: [],
    http_failures: [],
    screenshots: [],
  }
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
  const page = await context.newPage()
  page.on('console', message => {
    if (message.type() === 'error') report.console_errors.push(message.text())
  })
  page.on('pageerror', error => report.page_errors.push(error.message))
  page.on('requestfailed', request => report.network_failures.push({
    method: request.method(), url: safeUrl(request.url()), failure: request.failure()?.errorText || 'unknown',
  }))
  page.on('response', response => {
    if (response.status() >= 400) report.http_failures.push({
      method: response.request().method(), url: safeUrl(response.url()), status: response.status(),
    })
  })

  const capture = async name => {
    const path = resolve(preflightDirectory, `${name}.png`)
    await page.screenshot({ path, fullPage: false })
    report.screenshots.push(`docs/reviews/ra-chat-qa/baseline-preflight/${name}.png`)
  }

  try {
    await page.goto(`${baseURL}/login`, { waitUntil: 'domcontentloaded', timeout: 30000 })
    await page.locator('input[type="email"]').waitFor({ state: 'visible', timeout: 30000 })
    await capture('login-desktop')
    await page.locator('input[type="email"]').fill(credentials.email)
    await page.locator('input[type="password"]').fill(credentials.password)
    const loginResponse = page.waitForResponse(response => /\/api\/auth\/login$/.test(new URL(response.url()).pathname), { timeout: 30000 })
    await page.getByRole('button', { name: /sign in/i }).click()
    const login = await loginResponse
    report.login_http_status = login.status()
    if (!login.ok()) throw new Error(`QA login failed with HTTP ${login.status()}.`)
    await page.getByLabel('Message input').waitFor({ state: 'visible', timeout: 45000 })
    report.home_content_ready = await page.locator('.chat-home').first()
      .waitFor({ state: 'visible', timeout: 15000 }).then(() => true).catch(() => false)
    report.workspace_text = (await page.locator('body').innerText()).slice(0, 12000)
    await capture('workspace-first-actionable-desktop')
    report.viewport = await page.evaluate(() => ({
      inner_width: window.innerWidth,
      inner_height: window.innerHeight,
      device_pixel_ratio: window.devicePixelRatio,
      document_scroll_width: document.documentElement.scrollWidth,
      document_client_width: document.documentElement.clientWidth,
    }))
    report.health = await page.evaluate(async () => {
      const response = await fetch('/api/health')
      return { http_status: response.status, body: await response.json() }
    })
    report.readiness = await page.evaluate(async () => {
      const response = await fetch('/api/admin/readiness')
      return { http_status: response.status, body: await response.json() }
    })
    const config = await page.evaluate(async () => {
      const response = await fetch('/api/admin/config')
      return { http_status: response.status, body: await response.json() }
    })
    report.admin_config = { http_status: config.http_status, body: redact(config.body) }
    const configBody = config.body?.config || config.body || {}
    const models = configBody.available_models || []
    report.model_gate = {
      configured_model_count: models.length,
      default_model: configBody.default_model || '',
      live_model_ready: models.length > 0,
    }
    writeJson(resolve(preflightDirectory, 'run-report.json'), report)
    if (!models.length) {
      console.error(`Preflight blocked: no live model is configured. Evidence: ${resolve(preflightDirectory, 'run-report.json')}`)
      process.exitCode = 2
    } else {
      console.log(`Preflight passed. Evidence: ${resolve(preflightDirectory, 'run-report.json')}`)
    }
  } catch (error) {
    report.preflight_error = error instanceof Error ? error.message : String(error)
    writeJson(resolve(preflightDirectory, 'run-report.json'), report)
    throw error
  } finally {
    await context.close()
  }
}

const browser = await chromium.launch({ headless: true, channel: 'chromium' })
try {
  if (mode === 'fixtures') await makeFixtures(browser)
  else if (mode === 'configure-model') await configureModel(browser)
  else if (mode === 'preflight') await preflight(browser)
  else throw new Error(`Unknown mode: ${mode}`)
} finally {
  await browser.close()
}
