import { createRootRoute, createRoute, createRouter, createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react'
import { ConfigTab } from './ConfigTab'
import type { SystemConfigData } from '../../api/admin'

// ---------------------------------------------------------------------------
// Characterization tests for ConfigTab (plan 013, Step 1).
//
// These pin down what the component does *today*, before the Available
// Models / Authentication / UI Theme panels are extracted into
// `components/admin/config/`. They are the safety net for that move: each
// one covers behavior an earlier plan established and a careless extraction
// would silently break.
//
//   1. every panel heading renders                — "nothing vanished" guard
//   2. the load-failure guard (plan 003)          — no form, no Save, on a failed GET
//   3. the "***" API-key sentinel (plans 003/011) — Save never sends an empty key
//   4. the auth-methods floor (plan 003)          — last method's checkbox is disabled
//   5. models are addressed by id (plan 011)      — delete sends the model's id
//   6. theme save hits the theme endpoint         — not the general config endpoint
//
// Assertions are on user-visible text and on request payloads, never on
// component internals, so they survive the panels moving into their own files.
// ---------------------------------------------------------------------------

const mockGetSystemConfig = vi.fn()
const mockUpdateSystemConfig = vi.fn()
const mockUpdateCompliancePolicyConfig = vi.fn()
const mockAddModel = vi.fn()
const mockUpdateModel = vi.fn()
const mockDeleteModel = vi.fn()
const mockSetDefaultModel = vi.fn()
const mockTestOcr = vi.fn()
const mockTestWebSearch = vi.fn()
const mockTestModel = vi.fn()
const mockTestPrompt = vi.fn()
const mockProbeModel = vi.fn()
const mockGetReadiness = vi.fn()
const mockProbeOcrReadiness = vi.fn()
const mockAddOAuthProvider = vi.fn()
const mockUpdateOAuthProvider = vi.fn()
const mockDeleteOAuthProvider = vi.fn()
const mockUpdateAuthMethods = vi.fn()
const mockParseSamlMetadata = vi.fn()

vi.mock('../../api/admin', () => ({
  getSystemConfig: (...a: unknown[]) => mockGetSystemConfig(...a),
  updateSystemConfig: (...a: unknown[]) => mockUpdateSystemConfig(...a),
  updateCompliancePolicyConfig: (...a: unknown[]) => mockUpdateCompliancePolicyConfig(...a),
  addModel: (...a: unknown[]) => mockAddModel(...a),
  updateModel: (...a: unknown[]) => mockUpdateModel(...a),
  deleteModel: (...a: unknown[]) => mockDeleteModel(...a),
  setDefaultModel: (...a: unknown[]) => mockSetDefaultModel(...a),
  testOcr: (...a: unknown[]) => mockTestOcr(...a),
  testWebSearch: (...a: unknown[]) => mockTestWebSearch(...a),
  testModel: (...a: unknown[]) => mockTestModel(...a),
  testPrompt: (...a: unknown[]) => mockTestPrompt(...a),
  probeModel: (...a: unknown[]) => mockProbeModel(...a),
  getReadiness: (...a: unknown[]) => mockGetReadiness(...a),
  probeOcrReadiness: (...a: unknown[]) => mockProbeOcrReadiness(...a),
  addOAuthProvider: (...a: unknown[]) => mockAddOAuthProvider(...a),
  updateOAuthProvider: (...a: unknown[]) => mockUpdateOAuthProvider(...a),
  deleteOAuthProvider: (...a: unknown[]) => mockDeleteOAuthProvider(...a),
  updateAuthMethods: (...a: unknown[]) => mockUpdateAuthMethods(...a),
  parseSamlMetadata: (...a: unknown[]) => mockParseSamlMetadata(...a),
}))

const mockGetThemeConfig = vi.fn()
const mockUpdateThemeConfig = vi.fn()

vi.mock('../../api/mcp', () => ({
  getMcpServers: () => Promise.resolve({ base_url: '', tool_limit: 50, servers: [] }),
  updateMcpServers: vi.fn(),
  refreshMcpServers: vi.fn(),
}))

vi.mock('../../api/config', () => ({
  getThemeConfig: (...a: unknown[]) => mockGetThemeConfig(...a),
  updateThemeConfig: (...a: unknown[]) => mockUpdateThemeConfig(...a),
  getHomeIdeas: async () => ({ ideas: null }),
  updateHomeIdeas: async (ideas: unknown) => ({ ideas }),
}))

const mockConfirm = vi.fn()

vi.mock('../shared/useConfirm', () => ({
  useConfirm: () => mockConfirm,
}))

const mockBrandingRefresh = vi.fn()

vi.mock('../../contexts/BrandingContext', () => ({
  useBranding: () => ({ refresh: mockBrandingRefresh }),
  DEFAULT_ORG_NAME: 'Vandalizer',
  DEFAULT_ICON_URL: '/images/joevandal.png',
}))

// ---------------------------------------------------------------------------
// Fixture
// ---------------------------------------------------------------------------

const THEME = {
  highlight_color: '#eab308',
  highlight_text_color: '#000000',
  highlight_complement: '#1e40af',
  ui_radius: '12px',
  org_name: '',
  app_name: '',
  logo_data_url: '',
  icon_data_url: '',
  icon_hide_in_nav: false,
}

/** A full, realistic system config. `ocr_api_key` holds the backend's "***"
 *  sentinel, which is what a real successful load always returns. */
function makeConfig(overrides: Partial<SystemConfigData> = {}): SystemConfigData {
  return {
    extraction_config: {
      mode: 'one_pass',
      one_pass: { thinking: true, structured_output: true, model: 'gpt-4o' },
      chunking: { enabled: false, max_keys_per_chunk: 10 },
      repetition: { enabled: false },
      use_images: false,
    },
    quality_config: {
      verification_gates: {
        require_validation: false,
        min_extraction_accuracy: 0.7,
        min_extraction_consistency: 0.8,
        min_workflow_grade: 'C',
      },
      quality_tiers: { excellent: { min_score: 90 }, good: { min_score: 70 }, fair: { min_score: 50 } },
    },
    auth_methods: ['password', 'oauth'],
    oauth_providers: [
      { id: 'prov-1', provider: 'azure', display_name: 'Campus Azure', client_id: 'client-abc', redirect_uri: '', tenant_id: 'tenant-1' },
    ],
    available_models: [
      { id: 'model-alpha', name: 'gpt-4o', tag: 'openai', external: true, thinking: false, api_protocol: 'openai', endpoint: 'https://api.openai.com/v1', api_key: '***', context_window: 128000 },
      { id: 'model-beta', name: 'llama3.1', tag: 'ollama', external: false, thinking: false, api_protocol: 'ollama', endpoint: 'http://localhost:11434/v1', context_window: 32768 },
    ],
    default_model: 'gpt-4o',
    ocr_endpoint: 'https://ocr.example.edu',
    outbound_url_allowed_hosts: [],
    ocr_api_key: '***',
    web_search_provider: '',
    web_search_endpoint: '',
    web_search_api_key: '',
    ocr_provider: 'raw' as const,
    ocr_options: {},
    ocr_async: false,
    ocr_timeout_seconds: 120,
    llm_endpoint: '',
    highlight_color: '#eab308',
    ui_radius: '12px',
    default_team_id: '',
    compliance_config: { enabled: false, check_on_upload: true, rules: '', chunk_size: 8000, chunk_overlap: 200 },
    retention_config: { enabled: false, policies: {} },
    ...overrides,
  }
}

/** Render and wait until the loaded form (not the spinner) is on screen. */
async function renderConfigTab(section?: string) {
  const utils = render(<ConfigTab />)
  await screen.findByText('Available Models')
  if (section) openSection(section)
  return utils
}

/** Shows one settings area, as choosing it in the section list does. A section
 *  with unsaved edits has ", unsaved changes" after its name. */
function openSection(label: string) {
  fireEvent.click(screen.getByRole('link', { name: new RegExp(`^${label}(, unsaved changes)?$`) }))
}

/** Queries scoped to the Available Models panel. Model names also appear in
 *  the Prompt Playground's model picker, so panel-scoped queries are needed to
 *  talk about the model *list*. `cfg-models` is the setup-checklist jump
 *  target, so the id is part of the panel's contract. */
function modelsPanel() {
  const el = document.getElementById('cfg-models')
  if (!el) throw new Error('Available Models panel (#cfg-models) not found')
  return within(el)
}

// jsdom applies a fragment navigation a task later, so a section link clicked
// at the end of one test would change the address under the next. Section
// links still run their handler; tests that need an address set it directly.
document.addEventListener('click', event => {
  if ((event.target as Element).closest?.('a[href^="#"]')) event.preventDefault()
})

beforeEach(() => {
  window.history.replaceState(null, '', window.location.pathname)
  mockGetSystemConfig.mockReset().mockResolvedValue(makeConfig())
  mockUpdateSystemConfig.mockReset().mockResolvedValue({ status: 'ok' })
  mockUpdateCompliancePolicyConfig.mockReset().mockResolvedValue({ enabled: false, check_on_upload: true, rules: '' })
  mockAddModel.mockReset().mockResolvedValue({ status: 'ok', models: [] })
  mockUpdateModel.mockReset().mockResolvedValue({ status: 'ok', models: [] })
  mockDeleteModel.mockReset().mockResolvedValue({ status: 'ok' })
  mockSetDefaultModel.mockReset().mockResolvedValue({ status: 'ok', default_model: '' })
  mockTestOcr.mockReset().mockResolvedValue({
    ok: true, summary: 'OCR is working — converted a test page in 812 ms.',
    endpoint: 'https://ocr.example', provider: 'raw',
    convert_url: 'https://ocr.example', checks: [], chars: 76, latency_ms: 812,
  })
  mockTestModel.mockReset().mockResolvedValue({ ok: true, checks: [], summary: 'Connected' })
  mockTestPrompt.mockReset()
  mockProbeModel.mockReset()
  mockGetReadiness.mockReset().mockResolvedValue({ ready: true, blockers_remaining: 0, items: [] })
  mockProbeOcrReadiness.mockReset().mockResolvedValue({ item: null, probe: { ok: true } })
  mockAddOAuthProvider.mockReset().mockResolvedValue({ status: 'ok' })
  mockUpdateOAuthProvider.mockReset().mockResolvedValue({ status: 'ok' })
  mockDeleteOAuthProvider.mockReset().mockResolvedValue({ status: 'ok' })
  mockUpdateAuthMethods.mockReset().mockResolvedValue({ status: 'ok' })
  mockParseSamlMetadata.mockReset()
  mockGetThemeConfig.mockReset().mockResolvedValue({ ...THEME })
  mockUpdateThemeConfig.mockReset().mockResolvedValue({ ...THEME })
  mockConfirm.mockReset().mockResolvedValue(true)
  mockBrandingRefresh.mockReset().mockResolvedValue(undefined)
})

// ---------------------------------------------------------------------------
// 0. One settings area at a time
// ---------------------------------------------------------------------------

describe('ConfigTab — section navigation', () => {
  const shownSections = () => [...document.querySelectorAll<HTMLElement>('[data-config-section]')]
    .filter(el => !el.hidden).map(el => el.dataset.configSection)

  it('opens on Models and shows only the chosen area', async () => {
    await renderConfigTab()
    expect(shownSections()).toEqual(['models'])
    expect(screen.getByRole('link', { name: 'Models' })).toHaveAttribute('aria-current', 'page')
    expect(document.querySelectorAll('[data-config-section]')).toHaveLength(12)

    openSection('Retention')
    expect(shownSections()).toEqual(['retention'])
    expect(screen.getByRole('link', { name: 'Retention' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Models' })).not.toHaveAttribute('aria-current')
  })

  it('groups the areas and gives each a link to its own address', async () => {
    await renderConfigTab()
    const nav = screen.getByRole('navigation', { name: 'Configuration sections' })
    expect(within(nav).getAllByRole('group').map(group => group.getAttribute('aria-label'))).toEqual(['AI', 'Connections', 'Policy', 'Organization'])
    for (const link of within(nav).getAllByRole('link')) {
      const id = link.getAttribute('href')!.slice(1)
      expect(document.getElementById(id)?.closest('[data-config-section]')).not.toBeNull()
    }
  })

  it('offers Save Processing Settings only on the areas it saves', async () => {
    await renderConfigTab()
    expect(screen.queryByRole('button', { name: 'Save Processing Settings' })).not.toBeInTheDocument()
    for (const label of ['OCR and search', 'Extraction', 'Quality gates']) {
      openSection(label)
      expect(screen.getAllByRole('button', { name: 'Save Processing Settings' }).length).toBeGreaterThan(0)
    }
    openSection('Branding')
    expect(screen.queryByRole('button', { name: 'Save Processing Settings' })).not.toBeInTheDocument()
  })

  it('marks the area that holds unsaved changes, and only that one', async () => {
    await renderConfigTab('Quality gates')
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Excellent score threshold' }), { target: { value: '95' } })
    expect(await screen.findByRole('link', { name: 'Quality gates, unsaved changes' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Extraction' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'OCR and search' })).toBeInTheDocument()

    openSection('Compliance checks')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Activate compliance checks' }))
    expect(await screen.findByRole('link', { name: 'Compliance checks, unsaved changes' })).toBeInTheDocument()

    openSection('Quality gates')
    fireEvent.click(screen.getAllByRole('button', { name: 'Save Processing Settings' })[0])
    expect(await screen.findByRole('link', { name: 'Quality gates' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Compliance checks, unsaved changes' })).toBeInTheDocument()
  })

  it('opens the area named in the address, and the area holding a linked field', async () => {
    window.history.replaceState(null, '', '#cfg-retention')
    await renderConfigTab()
    await waitFor(() => expect(shownSections()).toEqual(['retention']))
    window.history.replaceState(null, '', '#cfg-extraction-advanced')
    fireEvent(window, new HashChangeEvent('hashchange'))
    await waitFor(() => expect(shownSections()).toEqual(['extraction']))
  })

  it('switches to the area with an invalid value when a save is refused', async () => {
    await renderConfigTab('Quality gates')
    const field = screen.getByRole('spinbutton', { name: 'Excellent score threshold' })
    fireEvent.change(field, { target: { value: '150' } })
    openSection('Extraction')
    fireEvent.click(screen.getAllByRole('button', { name: 'Save Processing Settings' })[0])
    await waitFor(() => expect(shownSections()).toEqual(['quality']))
    expect(field).toHaveFocus()
    expect(mockUpdateSystemConfig).not.toHaveBeenCalled()
  })
})

// ---------------------------------------------------------------------------
// 1. Every panel renders
// ---------------------------------------------------------------------------

describe('ConfigTab — panel inventory', () => {
  it('renders every configuration panel heading', async () => {
    await renderConfigTab()

    for (const heading of [
      'Available Models',
      'Prompt Playground',
      'Authentication',
      'Endpoints',
      'UI Theme & Branding',
      'Ideas to try',
      'Extraction Configuration',
      'Quality & Verification Gates',
      'Support Contacts',
      'Document Compliance Checks',
      'Document Retention Policy',
    ]) {
      expect(await screen.findByText(heading, { selector: 'div, summary' })).toBeInTheDocument()
    }
  })

  it('includes the MCP servers panel and links to it from the section nav', async () => {
    await renderConfigTab()
    expect(await screen.findByLabelText('MCP address')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'MCP servers' })).toHaveAttribute('href', '#cfg-mcp')
    expect(document.getElementById('cfg-mcp')).not.toBeNull()
  })

  it('renders each configured model and OAuth provider', async () => {
    await renderConfigTab()

    expect(modelsPanel().getByText('gpt-4o', { selector: 'span' })).toBeInTheDocument()
    expect(modelsPanel().getByText('llama3.1', { selector: 'span' })).toBeInTheDocument()
    expect(screen.getByText('Campus Azure')).toBeInTheDocument()
  })
})

// ---------------------------------------------------------------------------
// 1b. OCR provider selection (Docling-Serve support)
// ---------------------------------------------------------------------------

describe('ConfigTab — OCR provider', () => {
  const selectProvider = (value: string) =>
    fireEvent.change(screen.getByLabelText('OCR Service Type'), { target: { value } })

  it('hides the Docling-only fields until Docling is selected', async () => {
    await renderConfigTab()

    expect(screen.queryByLabelText('Conversion Options (JSON)')).not.toBeInTheDocument()

    selectProvider('docling')

    expect(screen.getByLabelText('Conversion Options (JSON)')).toBeInTheDocument()
    expect(screen.getByLabelText('Request Timeout (seconds)')).toBeInTheDocument()
    expect(screen.getByLabelText('Use async conversion API')).toBeInTheDocument()
  })

  it('saves the provider, parsed options, async flag and timeout', async () => {
    await renderConfigTab('OCR and search')

    selectProvider('docling')
    fireEvent.change(screen.getByLabelText('Conversion Options (JSON)'), {
      target: { value: '{"ocr_engine": "easyocr", "ocr_lang": ["fr", "en"]}' },
    })
    fireEvent.change(screen.getByLabelText('Request Timeout (seconds)'), { target: { value: '600' } })
    fireEvent.click(screen.getByLabelText('Use async conversion API'))
    fireEvent.click(screen.getAllByRole('button', { name: /Save Processing Settings/i })[0])

    await waitFor(() => expect(mockUpdateSystemConfig).toHaveBeenCalledTimes(1))
    const payload = mockUpdateSystemConfig.mock.calls[0][0] as Record<string, unknown>
    expect(payload.ocr_provider).toBe('docling')
    expect(payload.ocr_options).toEqual({ ocr_engine: 'easyocr', ocr_lang: ['fr', 'en'] })
    expect(payload.ocr_async).toBe(true)
    expect(payload.ocr_timeout_seconds).toBe(600)
  })

  it('blocks the save on malformed options JSON instead of dropping them', async () => {
    await renderConfigTab('OCR and search')

    selectProvider('docling')
    fireEvent.change(screen.getByLabelText('Conversion Options (JSON)'), {
      target: { value: '{"do_ocr": tru' },
    })
    fireEvent.click(screen.getAllByRole('button', { name: /Save Processing Settings/i })[0])

    await screen.findByText(/^OCR options:/)
    expect(mockUpdateSystemConfig).not.toHaveBeenCalled()
  })

  it('round-trips saved Docling options back into the form', async () => {
    mockGetSystemConfig.mockResolvedValue(makeConfig({
      ocr_provider: 'docling',
      ocr_options: { do_ocr: true, table_mode: 'accurate' },
      ocr_async: true,
      ocr_timeout_seconds: 300,
    }))
    await renderConfigTab()

    const options = screen.getByLabelText('Conversion Options (JSON)') as HTMLTextAreaElement
    expect(JSON.parse(options.value)).toEqual({ do_ocr: true, table_mode: 'accurate' })
    expect((screen.getByLabelText('Request Timeout (seconds)') as HTMLInputElement).value).toBe('300')
    expect((screen.getByLabelText('Use async conversion API') as HTMLInputElement).checked).toBe(true)
  })

  it('sends the provider with the connection test and surfaces a failing verdict', async () => {
    // The regression: a GET-based probe called this endpoint healthy because
    // it answered at all. The verdict now comes from a real conversion.
    mockTestOcr.mockResolvedValue({
      ok: false,
      summary: 'OCR service returned HTTP 500',
      endpoint: 'https://ocr.example', provider: 'docling',
      convert_url: 'https://ocr.example/v1/convert/file',
      checks: [
        { label: 'Live conversion', ok: false, detail: 'OCR service returned HTTP 500 (after 210 ms).' },
      ],
      error: {
        category: 'service', title: 'OCR service returned HTTP 500',
        why: 'The endpoint is reachable but the service failed to convert the page.',
        fix: 'Report the error to whoever operates the OCR service.',
        raw: 'HTTP 500: Internal server error',
      },
    })
    await renderConfigTab('OCR and search')

    selectProvider('docling')
    fireEvent.click(screen.getByRole('button', { name: /Test Connection/i }))

    await screen.findAllByText(/OCR service returned HTTP 500/)
    // The step that failed, and what to do about it, are both on screen.
    await screen.findByText(/Live conversion/)
    await screen.findByText(/Report the error to whoever operates the OCR service/)
    expect(mockTestOcr.mock.calls[0][0]).toMatchObject({ ocr_provider: 'docling' })
  })

  it('shows a broken OCR service in the setup checklist without being asked', async () => {
    // The outage's real cost: nobody clicked Test for a month. The checklist
    // probes on its own and turns the row red.
    mockGetReadiness.mockResolvedValue({
      ready: true,
      blockers_remaining: 0,
      items: [{
        key: 'ocr', title: 'Enable OCR for scanned PDFs', severity: 'recommended',
        status: 'configured', summary: 'OCR endpoint configured (raw provider).',
        unlocks: 'High-quality text from scanned and image-only PDFs.',
        action_label: 'Configure OCR', action_target: 'ocr',
      }],
    })
    mockProbeOcrReadiness.mockResolvedValue({
      item: {
        key: 'ocr', title: 'Enable OCR for scanned PDFs', severity: 'recommended',
        status: 'broken', summary: 'OCR service returned HTTP 500',
        unlocks: 'High-quality text from scanned and image-only PDFs.',
        action_label: 'Diagnose OCR', action_target: 'ocr',
      },
      probe: { ok: false },
    })

    await renderConfigTab()

    await screen.findByText('Not working')
    await screen.findByText('OCR service returned HTTP 500')
  })

  // Support ticket: .ics links on vandalizer-dev went to localhost. The fix is
  // a line in backend/.env, so the row says it and offers no jump button.
  it('flags a localhost site address with the line to set and no dead button', async () => {
    mockGetReadiness.mockResolvedValue({
      ready: true,
      blockers_remaining: 0,
      items: [{
        key: 'site_url', title: 'Set the site address for links', severity: 'recommended',
        status: 'missing',
        summary: 'Links point to http://localhost:5173. Set FRONTEND_URL=https://vz.example.edu in backend/.env.',
        unlocks: 'Calendar files and emails that open.', action_label: '', action_target: '',
      }],
    })

    await renderConfigTab()

    const row = (await screen.findByText('Set the site address for links')).closest('div[style]')!.parentElement!.parentElement!
    expect(row.textContent).toContain('FRONTEND_URL=https://vz.example.edu')
    expect(row.querySelector('button')).toBeNull()
    expect(mockGetReadiness).toHaveBeenCalled()
  })
})

// ---------------------------------------------------------------------------
// 1c. Allowed private hosts (SSRF exemptions managed in-app)
// ---------------------------------------------------------------------------

describe('ConfigTab — allowed private hosts', () => {
  it('round-trips the stored list one host per line and shows the operator env list read-only', async () => {
    mockGetSystemConfig.mockResolvedValue(makeConfig({
      outbound_url_allowed_hosts: ['mindrouter.example.edu', 'data-api.example.edu'],
      outbound_url_env_allowed_hosts: ['legacy.example.edu'],
    }))
    await renderConfigTab()

    const field = screen.getByLabelText('Allowed private hosts') as HTMLTextAreaElement
    expect(field.value).toBe('mindrouter.example.edu\ndata-api.example.edu')
    expect(screen.getByText(/Also allowed by the server operator/)).toHaveTextContent('legacy.example.edu')
  })

  it('saves the hosts as a trimmed list, accepting newline or comma separators', async () => {
    await renderConfigTab('OCR and search')

    fireEvent.change(screen.getByLabelText('Allowed private hosts'), {
      target: { value: ' mindrouter.example.edu \n\ndata-api.example.edu, third.example.edu\n' },
    })
    fireEvent.click(screen.getAllByRole('button', { name: /Save Processing Settings/i })[0])

    await waitFor(() => expect(mockUpdateSystemConfig).toHaveBeenCalledTimes(1))
    const payload = mockUpdateSystemConfig.mock.calls[0][0] as Record<string, unknown>
    expect(payload.outbound_url_allowed_hosts).toEqual([
      'mindrouter.example.edu', 'data-api.example.edu', 'third.example.edu',
    ])
  })

  it('does not mention the env list when the operator set none', async () => {
    await renderConfigTab()
    expect(screen.queryByText(/Also allowed by the server operator/)).not.toBeInTheDocument()
  })
})

describe('ConfigTab — browser allowed sites', () => {
  it('shows the saved domains one per line and saves an edited list', async () => {
    mockGetSystemConfig.mockResolvedValue(makeConfig({ browser_allowed_domains: ['example.edu', 'grants.gov'] }))
    await renderConfigTab('OCR and search')

    const field = screen.getByLabelText('Browser allowed sites') as HTMLTextAreaElement
    expect(field.value).toBe('example.edu\ngrants.gov')
    fireEvent.change(field, { target: { value: ' example.edu \n\nnsf.gov, grants.gov\n' } })
    fireEvent.click(screen.getAllByRole('button', { name: /Save Processing Settings/i })[0])

    await waitFor(() => expect(mockUpdateSystemConfig).toHaveBeenCalledTimes(1))
    const payload = mockUpdateSystemConfig.mock.calls[0][0] as Record<string, unknown>
    expect(payload.browser_allowed_domains).toEqual(['example.edu', 'nsf.gov', 'grants.gov'])
  })

  it('saves an empty list when the field is cleared, which removes the limit', async () => {
    mockGetSystemConfig.mockResolvedValue(makeConfig({ browser_allowed_domains: ['example.edu'] }))
    await renderConfigTab('OCR and search')
    fireEvent.change(screen.getByLabelText('Browser allowed sites'), { target: { value: '' } })
    fireEvent.click(screen.getAllByRole('button', { name: /Save Processing Settings/i })[0])
    await waitFor(() => expect(mockUpdateSystemConfig).toHaveBeenCalledTimes(1))
    expect((mockUpdateSystemConfig.mock.calls[0][0] as Record<string, unknown>).browser_allowed_domains).toEqual([])
  })
})

// ---------------------------------------------------------------------------
// 2. Load-failure guard (plan 003)
// ---------------------------------------------------------------------------

describe('ConfigTab — load-failure guard (plan 003)', () => {
  it('renders an error instead of the form, with no reachable Save control', async () => {
    mockGetSystemConfig.mockRejectedValue(new Error('boom'))

    render(<ConfigTab />)
    await screen.findByText('Could not load configuration')

    expect(screen.queryByText('Available Models')).not.toBeInTheDocument()
    expect(screen.queryByText('Authentication')).not.toBeInTheDocument()
    expect(screen.queryByText('UI Theme & Branding')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Save Processing Settings/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Save Theme/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Update Methods/i })).not.toBeInTheDocument()
    // Retry is the only control offered.
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })
})

// ---------------------------------------------------------------------------
// 3. The "***" API-key sentinel (plans 003 / 011)
// ---------------------------------------------------------------------------

describe('ConfigTab — "***" API-key sentinel (plans 003 / 011)', () => {
  it('tests the web search values on screen, before they are saved', async () => {
    // The Test button used to run the saved settings, so a test before saving
    // checked the old provider. It sends the form's values; an untouched key
    // field holds the "***" sentinel, meaning the saved key.
    mockGetSystemConfig.mockResolvedValue(makeConfig({ web_search_provider: 'tavily', web_search_api_key: '***' }))
    mockTestWebSearch.mockResolvedValue({ status: 'ok', result_count: 3, message: 'Web search returned 3 result(s).' })
    await renderConfigTab('OCR and search')

    fireEvent.change(screen.getByLabelText('Web search provider'), { target: { value: 'searxng' } })
    fireEvent.change(screen.getByLabelText('Web search endpoint'), { target: { value: 'https://searx.campus.edu' } })
    fireEvent.click(screen.getByRole('button', { name: /Test Search/i }))

    await screen.findByText('Web search returned 3 result(s).')
    expect(mockTestWebSearch).toHaveBeenCalledWith({
      web_search_provider: 'searxng', web_search_endpoint: 'https://searx.campus.edu', web_search_api_key: '***',
    })
    expect(mockUpdateSystemConfig).not.toHaveBeenCalled()
  })

  it('never sends an empty OCR key for an untouched field, and sends an edited one', async () => {
    await renderConfigTab('OCR and search')

    fireEvent.click(screen.getAllByRole('button', { name: /Save Processing Settings/i })[0])
    await waitFor(() => expect(mockUpdateSystemConfig).toHaveBeenCalledTimes(1))

    const untouched = mockUpdateSystemConfig.mock.calls[0][0] as Record<string, unknown>
    // The stored key must never be clobbered: not blanked...
    expect(untouched.ocr_api_key).not.toBe('')
    // ...and today it is omitted entirely, because the field was never edited.
    expect('ocr_api_key' in untouched).toBe(false)
    // The rest of the sticky-save payload still goes out.
    expect(untouched.ocr_endpoint).toBe('https://ocr.example.edu')

    // Once the admin actually types a key, it is sent verbatim.
    fireEvent.change(screen.getByPlaceholderText('Bearer token...'), { target: { value: 'new-ocr-secret' } })
    fireEvent.click(screen.getAllByRole('button', { name: /Save Processing Settings/i })[0])
    await waitFor(() => expect(mockUpdateSystemConfig).toHaveBeenCalledTimes(2))

    const edited = mockUpdateSystemConfig.mock.calls[1][0] as Record<string, unknown>
    expect(edited.ocr_api_key).toBe('new-ocr-secret')
  })

  it('prefills an edited OAuth provider secret with the sentinel and echoes it back', async () => {
    await renderConfigTab('Authentication')

    fireEvent.click(screen.getByRole('button', { name: 'Edit provider' }))
    const secret = await screen.findByLabelText('Client Secret')
    // The real secret is never delivered to the browser — the form shows "***".
    expect(secret).toHaveValue('***')

    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }))
    await waitFor(() => expect(mockUpdateOAuthProvider).toHaveBeenCalledTimes(1))

    const [providerId, payload] = mockUpdateOAuthProvider.mock.calls[0] as [string, Record<string, unknown>]
    expect(providerId).toBe('prov-1')
    // Echoing "***" is what tells the backend to keep the stored secret.
    expect(payload.client_secret).toBe('***')
  })
})

// ---------------------------------------------------------------------------
// 4. Auth-methods floor (plan 003)
// ---------------------------------------------------------------------------

describe('ConfigTab — auth-methods floor (plan 003)', () => {
  it('disables the last enabled method so it cannot be unchecked', async () => {
    mockGetSystemConfig.mockResolvedValue(makeConfig({ auth_methods: ['password'] }))
    await renderConfigTab()

    const password = screen.getByLabelText('password')
    const oauth = screen.getByLabelText('OAuth / SAML')
    expect(password).toBeChecked()
    expect(password).toBeDisabled()
    expect(oauth).not.toBeChecked()
    expect(oauth).not.toBeDisabled()
  })

  it('leaves both methods enabled when two are configured', async () => {
    await renderConfigTab()

    expect(screen.getByLabelText('password')).not.toBeDisabled()
    expect(screen.getByLabelText('OAuth / SAML')).not.toBeDisabled()
  })

  it('sends the selected methods to the auth-methods endpoint', async () => {
    await renderConfigTab('Authentication')

    fireEvent.click(screen.getByRole('button', { name: 'Update Methods' }))
    await waitFor(() => expect(mockUpdateAuthMethods).toHaveBeenCalledWith(['password', 'oauth']))
  })
})

// ---------------------------------------------------------------------------
// 5. Models are addressed by stable id (plan 011)
// ---------------------------------------------------------------------------

describe('ConfigTab — models addressed by id (plan 011)', () => {
  it('deletes the clicked model by its id, not its list position', async () => {
    await renderConfigTab()

    fireEvent.click(screen.getAllByTitle('Delete model')[1])
    await waitFor(() => expect(mockDeleteModel).toHaveBeenCalledWith('model-beta'))
    expect(mockDeleteModel).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(modelsPanel().queryByText('llama3.1')).not.toBeInTheDocument())
    expect(modelsPanel().getByText('gpt-4o', { selector: 'span' })).toBeInTheDocument()
  })

  it('tests the clicked model by its id', async () => {
    await renderConfigTab()

    fireEvent.click(screen.getAllByTitle('Test model')[1])
    await waitFor(() => expect(mockTestModel).toHaveBeenCalledWith('model-beta'))
  })
})

// ---------------------------------------------------------------------------
// 6. Theme save
// ---------------------------------------------------------------------------

describe('ConfigTab — theme save', () => {
  it('saves the theme through the theme endpoint, not the config endpoint', async () => {
    await renderConfigTab('Branding')

    // Two bound inputs show the colour (a native picker and a hex field).
    const hexField = await screen.findByRole('textbox', { name: 'Highlight color' })
    fireEvent.change(hexField, { target: { value: '#123456' } })

    fireEvent.click(screen.getByRole('button', { name: 'Save Theme' }))
    await waitFor(() => expect(mockUpdateThemeConfig).toHaveBeenCalledTimes(1))

    expect(mockUpdateThemeConfig).toHaveBeenCalledWith(expect.objectContaining({
      highlight_color: '#123456',
      ui_radius: '12px',
    }))
    expect(mockUpdateSystemConfig).not.toHaveBeenCalled()
    await waitFor(() => expect(mockBrandingRefresh).toHaveBeenCalled())
  })
})


describe('ConfigTab — support contact recovery', () => {
  it('retains a failed addition and applies the saved contact only after retry succeeds', async () => {
    await renderConfigTab('Support contacts')
    fireEvent.click(screen.getByRole('button', { name: 'Add Contact' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Support contact name' }), { target: { value: 'Research support' } })
    fireEvent.change(screen.getByRole('textbox', { name: 'Support contact user ID' }), { target: { value: 'research-support' } })
    mockUpdateSystemConfig.mockRejectedValueOnce(new Error('Support contacts unavailable'))
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    await screen.findByText(/Support contacts unavailable/)
    expect(screen.getByRole('textbox', { name: 'Support contact name' })).toHaveValue('Research support')
    expect(screen.queryByRole('button', { name: 'Remove support contact Research support' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    await screen.findByRole('button', { name: 'Remove support contact Research support' })
    mockUpdateSystemConfig.mockRejectedValueOnce(new Error('Removal unavailable'))
    fireEvent.click(screen.getByRole('button', { name: 'Remove support contact Research support' }))
    await screen.findByText(/Removal unavailable/)
    expect(screen.getByRole('button', { name: 'Remove support contact Research support' })).toBeInTheDocument()
  }, 15000)
})


it('does not permit blank branding defaults to overwrite a failed read', async () => {
  mockGetThemeConfig.mockRejectedValueOnce(new Error('Branding unavailable'))
  await renderConfigTab('Branding')
  const retry = await screen.findByRole('button', { name: 'Retry branding settings' })
  expect(screen.queryByRole('button', { name: 'Save Theme' })).not.toBeInTheDocument()
  expect(mockUpdateThemeConfig).not.toHaveBeenCalled()
  fireEvent.click(retry)
  await screen.findByRole('button', { name: 'Save Theme' })
  expect(screen.getByRole('textbox', { name: 'Highlight color' })).toHaveValue(THEME.highlight_color)
})


it('retries only the list after an accepted provider edit fails to refresh', async () => {
  await renderConfigTab('Authentication')
  fireEvent.click(screen.getByRole('button', { name: 'Edit provider' }))
  fireEvent.change(await screen.findByLabelText('Display Name'), { target: { value: 'Updated campus identity' } })
  mockGetSystemConfig.mockRejectedValueOnce(new Error('Provider list unavailable'))
  fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }))
  const retry = await screen.findByRole('button', { name: 'Retry provider list' })
  expect(mockUpdateOAuthProvider).toHaveBeenCalledTimes(1)
  fireEvent.click(retry)
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Retry provider list' })).not.toBeInTheDocument())
  expect(mockUpdateOAuthProvider).toHaveBeenCalledTimes(1)
})


describe('ConfigTab — save scope and draft protection (#1010)', () => {
  it('keeps compliance dirty after saving processing settings, then clears only its own successful save', async () => {
    await renderConfigTab('Compliance checks')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Activate compliance checks' }))
    await screen.findByText(/Unsaved changes: Compliance/)
    openSection('Extraction')
    fireEvent.click(screen.getAllByRole('button', { name: 'Save Processing Settings' })[0])
    await screen.findAllByText('Processing settings saved.')
    expect(mockUpdateCompliancePolicyConfig).not.toHaveBeenCalled()
    expect(mockUpdateSystemConfig.mock.calls[0][0]).not.toHaveProperty('compliance_config')
    expect(screen.getByText(/Unsaved changes: Compliance/)).toBeInTheDocument()
    openSection('Compliance checks')
    fireEvent.click(screen.getByRole('button', { name: 'Save Compliance Settings' }))
    await waitFor(() => expect(screen.queryByText(/Unsaved changes:/)).not.toBeInTheDocument())
    expect(mockUpdateCompliancePolicyConfig).toHaveBeenCalledWith(expect.objectContaining({ enabled: true }))
  })

  it.each(['150', '-1', ''])('blocks invalid excellent threshold %s and focuses its field', async value => {
    await renderConfigTab('Quality gates')
    const field = screen.getByRole('spinbutton', { name: 'Excellent score threshold' })
    fireEvent.change(field, { target: { value } })
    fireEvent.click(screen.getAllByRole('button', { name: 'Save Processing Settings' })[0])
    expect(mockUpdateSystemConfig).not.toHaveBeenCalled()
    expect(field).toHaveFocus()
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(field).toHaveAccessibleDescription('Excellent threshold must be a number between 0 and 100.')
  })

  it('rejects inverted tier ordering and allows a corrected save', async () => {
    await renderConfigTab('Quality gates')
    const good = screen.getByRole('spinbutton', { name: 'Good score threshold' })
    fireEvent.change(good, { target: { value: '95' } })
    fireEvent.click(screen.getAllByRole('button', { name: 'Save Processing Settings' })[0])
    expect(mockUpdateSystemConfig).not.toHaveBeenCalled()
    expect(good).toHaveFocus()
    fireEvent.change(good, { target: { value: '75' } })
    fireEvent.click(screen.getAllByRole('button', { name: 'Save Processing Settings' })[0])
    await waitFor(() => expect(mockUpdateSystemConfig).toHaveBeenCalledTimes(1))
    expect(mockUpdateSystemConfig.mock.calls[0][0].quality_config.quality_tiers.good.min_score).toBe(75)
    expect(good).not.toHaveAttribute('aria-invalid')
  })

  it('retains unsaved edits made while a save request is pending', async () => {
    let finish!: (value: unknown) => void
    mockUpdateSystemConfig.mockReturnValue(new Promise(resolve => { finish = resolve }))
    await renderConfigTab('OCR and search')
    const endpoint = screen.getByRole('textbox', { name: 'OCR endpoint' })
    fireEvent.change(endpoint, { target: { value: 'https://first.example.test' } })
    fireEvent.click(screen.getAllByRole('button', { name: 'Save Processing Settings' })[0])
    fireEvent.change(endpoint, { target: { value: 'https://newer.example.test' } })
    await act(async () => finish({ status: 'ok' }))
    expect(screen.getByText(/Unsaved changes: Processing settings/)).toBeInTheDocument()
    expect(screen.queryByText('Processing settings saved.')).not.toBeInTheDocument()
    expect(endpoint).toHaveValue('https://newer.example.test')
  })

  it('warns on page unload only while a draft differs from its saved values', async () => {
    await renderConfigTab('OCR and search')
    const initial = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(initial)
    expect(initial.defaultPrevented).toBe(false)
    const endpoint = screen.getByRole('textbox', { name: 'OCR endpoint' })
    fireEvent.change(endpoint, { target: { value: 'https://draft.example.test' } })
    const dirty = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(dirty)
    expect(dirty.defaultPrevented).toBe(true)
    fireEvent.change(endpoint, { target: { value: 'https://ocr.example.edu' } })
    const restored = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(restored)
    expect(restored.defaultPrevented).toBe(false)
  })

  it('keeps edits when leaving is canceled and navigates only after explicit discard', async () => {
    const root = createRootRoute()
    const config = createRoute({ getParentRoute: () => root, path: '/config', component: ConfigTab })
    const other = createRoute({ getParentRoute: () => root, path: '/other', component: () => <p>Other section</p> })
    const router = createRouter({ routeTree: root.addChildren([config, other]), history: createMemoryHistory({ initialEntries: ['/config'] }) })
    render(<RouterProvider router={router} />)
    await screen.findByText('Available Models')
    openSection('OCR and search')
    const endpoint = screen.getByRole('textbox', { name: 'OCR endpoint' })
    fireEvent.change(endpoint, { target: { value: 'https://draft.example.test' } })
    await screen.findByText(/Unsaved changes: Processing settings/)
    mockConfirm.mockResolvedValueOnce(false)
    await act(async () => { router.history.push('/other') })
    expect(endpoint).toHaveValue('https://draft.example.test')
    expect(screen.queryByText('Other section')).not.toBeInTheDocument()
    expect(mockConfirm).toHaveBeenCalledWith(expect.objectContaining({ confirmLabel: 'Discard and leave', cancelLabel: 'Keep editing' }))
    mockConfirm.mockResolvedValueOnce(true)
    await act(async () => { router.history.push('/other') })
    await screen.findByText('Other section')
  })
})


it('rejects compliance overlap that is larger than its chunk', async () => {
  await renderConfigTab('Compliance checks')
  fireEvent.click(screen.getByRole('checkbox', { name: 'Activate compliance checks' }))
  fireEvent.change(screen.getByRole('spinbutton', { name: 'Compliance chunk size' }), { target: { value: '500' } })
  const overlap = screen.getByRole('spinbutton', { name: 'Compliance chunk overlap' })
  fireEvent.change(overlap, { target: { value: '600' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save Compliance Settings' }))
  expect(mockUpdateCompliancePolicyConfig).not.toHaveBeenCalled()
  expect(overlap).toHaveFocus()
  expect(overlap).toHaveAccessibleDescription('Compliance chunk overlap must be smaller than chunk size.')
})

describe('ConfigTab — advanced settings', () => {
  it('keeps advanced drafts when collapsed and opens invalid fields before focusing them', async () => {
    await renderConfigTab('Extraction')
    const details = document.getElementById('cfg-extraction-advanced') as HTMLDetailsElement
    expect(details.open).toBe(false)
    fireEvent.click(screen.getByText('Advanced extraction: chunking, consensus and images'))
    fireEvent.click(screen.getByLabelText('Enable Chunking'))
    const field = screen.getByRole('spinbutton', { name: 'Maximum fields per chunk' })
    fireEvent.change(field, { target: { value: '150' } })
    fireEvent.click(screen.getByText('Advanced extraction: chunking, consensus and images'))
    expect(details.open).toBe(false)
    fireEvent.click(screen.getAllByRole('button', { name: 'Save Processing Settings' })[0])
    await waitFor(() => expect(details.open).toBe(true))
    expect(field).toHaveValue(150)
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(field).toHaveFocus()
    expect(mockUpdateSystemConfig).not.toHaveBeenCalled()
  })
  it('opens collapsed settings when following a section anchor', async () => {
    await renderConfigTab()
    const details = document.getElementById('cfg-playground') as HTMLDetailsElement
    expect(details.open).toBe(false)
    window.location.hash = '#cfg-playground'
    fireEvent(window, new HashChangeEvent('hashchange'))
    await waitFor(() => expect(details.open).toBe(true))
    window.location.hash = ''
  })
})
