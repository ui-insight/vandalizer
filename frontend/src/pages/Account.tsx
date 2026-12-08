import { useEffect, useRef, useState } from 'react'
import { User, KeyRound, Save, Eye, EyeOff, Copy, Check, RefreshCw, Trash2, Code, Brain, Mail } from 'lucide-react'
import { PageLayout } from '../components/layout/PageLayout'
import { useAuth } from '../hooks/useAuth'
import { useConfirm } from '../components/shared/useConfirm'
import {
  generateApiToken,
  revokeApiToken,
  getApiTokenStatus,
  updateProfile,
  getEmailPreferences,
  updateEmailPreferences,
  type EmailPreferences,
} from '../api/auth'
import { getUserMemory, clearUserMemory, type UserMemoryResponse } from '../api/chat'
import { HomeInboxSetting } from '../components/account/HomeInboxSetting'
import { AssistantSettingsAnchor } from '../components/assistant/AssistantSettingsLink'
import { DeadlineReminderSettings } from '../components/account/DeadlineReminderSettings'

export default function Account() {
  const { user, refreshUser } = useAuth()
  const confirm = useConfirm()

  // Editable profile state
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [currentPassword, setCurrentPassword] = useState('')
  const [profileSaving, setProfileSaving] = useState(false)
  const profilePending = useRef(false)
  const [profileMessage, setProfileMessage] = useState<string | null>(null)

  useEffect(() => {
    setName(user?.name || '')
    setEmail(user?.email || '')
  }, [user?.name, user?.email])

  // SSO-linked accounts get their email from the identity provider on every
  // sign-in, so a local edit would be silently overwritten — lock the field.
  const emailManagedBySso = Boolean(user?.sso_provider)

  // Changing the email requires re-authentication, so reveal a password prompt
  // as soon as the field diverges from the saved address.
  const emailChanged = !emailManagedBySso &&
    email.trim().toLowerCase() !== (user?.email || '').toLowerCase()

  const handleSaveProfile = async () => {
    if (profilePending.current) return
    if (emailChanged && !currentPassword) {
      setProfileMessage('Enter your current password to change your email.')
      return
    }
    profilePending.current = true
    setProfileSaving(true)
    setProfileMessage(null)
    try {
      await updateProfile({
        name,
        ...(emailManagedBySso ? {} : { email }),
        ...(emailChanged ? { current_password: currentPassword } : {}),
      })
      await refreshUser()
      setCurrentPassword('')
      setProfileMessage('Profile saved')
    } catch (err) {
      setProfileMessage(err instanceof Error ? err.message : 'Failed to save')
    } finally {
      profilePending.current = false
      setProfileSaving(false)
    }
  }

  // Keep saved preferences authoritative; a failed read is not a default choice.
  const [emailPrefs, setEmailPrefs] = useState<EmailPreferences | null>(null)
  const [prefsSaving, setPrefsSaving] = useState<string | null>(null)
  const prefsPending = useRef(false)
  const [prefsError, setPrefsError] = useState<string | null>(null)
  const [prefsAttempt, setPrefsAttempt] = useState(0)
  useEffect(() => {
    let current = true
    setPrefsError(null)
    getEmailPreferences().then(value => { if (current) setEmailPrefs(value) })
      .catch(reason => { if (current) setPrefsError(reason instanceof Error ? reason.message : 'Could not load email preferences.') })
    return () => { current = false }
  }, [prefsAttempt])

  const togglePref = async (key: keyof EmailPreferences) => {
    if (!emailPrefs || prefsPending.current) return
    prefsPending.current = true
    const previous = emailPrefs
    const next = { ...previous, [key]: !previous[key] }
    setEmailPrefs(next); setPrefsSaving(key); setPrefsError(null)
    try {
      const saved = await updateEmailPreferences({ [key]: next[key] })
      setEmailPrefs(saved)
    } catch (reason) {
      setEmailPrefs(previous)
      setPrefsError(`${reason instanceof Error ? reason.message : 'Could not save the preference.'} Your last saved preferences have been restored. Try the change again.`)
    } finally { prefsPending.current = false; setPrefsSaving(null) }
  }

  // API Token state
  const [hasToken, setHasToken] = useState(false)
  const [tokenCreatedAt, setTokenCreatedAt] = useState<string | null>(null)
  const [newToken, setNewToken] = useState<string | null>(null)
  const [tokenVisible, setTokenVisible] = useState(false)
  const [tokenCopied, setTokenCopied] = useState(false)
  const [tokenLoading, setTokenLoading] = useState(true)
  const [tokenGenerating, setTokenGenerating] = useState(false)
  const [tokenRevoking, setTokenRevoking] = useState(false)
  const tokenPending = useRef(false)
  const [tokenStatusKnown, setTokenStatusKnown] = useState(false)
  const [tokenAttempt, setTokenAttempt] = useState(0)
  const [tokenCopyError, setTokenCopyError] = useState<string | null>(null)
  const [tokenError, setTokenError] = useState<string | null>(null)

  useEffect(() => {
    let current = true
    setTokenLoading(true); setTokenError(null)
    getApiTokenStatus().then(status => {
      if (current) { setHasToken(status.has_token); setTokenCreatedAt(status.created_at); setTokenStatusKnown(true) }
    }).catch(reason => { if (current) setTokenError(reason instanceof Error ? reason.message : 'Could not load token status.') })
      .finally(() => { if (current) setTokenLoading(false) })
    return () => { current = false }
  }, [tokenAttempt])

  const handleGenerateToken = async () => {
    if (tokenPending.current || !tokenStatusKnown) return
    tokenPending.current = true
    try {
      if (hasToken && !await confirm({ title: 'Replace existing token?', message: 'Generating a new token will revoke your existing one. Any scripts or integrations using it will stop working immediately.', confirmLabel: 'Generate new token', destructive: true })) return
      setTokenGenerating(true); setTokenError(null); setTokenCopyError(null); setTokenCopied(false)
      const result = await generateApiToken()
      setNewToken(result.api_token); setHasToken(true); setTokenCreatedAt(result.created_at); setTokenVisible(true)
    } catch (reason) { setTokenError(reason instanceof Error ? reason.message : 'Could not generate a token.') }
    finally { tokenPending.current = false; setTokenGenerating(false) }
  }

  const handleRevokeToken = async () => {
    if (tokenPending.current) return
    tokenPending.current = true
    try {
      if (!await confirm({ title: 'Revoke API token?', message: 'Any scripts or integrations using this token will stop working immediately.', confirmLabel: 'Revoke', destructive: true })) return
      setTokenRevoking(true); setTokenError(null)
      await revokeApiToken()
      setHasToken(false); setTokenCreatedAt(null); setNewToken(null); setTokenCopied(false)
    } catch (reason) { setTokenError(reason instanceof Error ? reason.message : 'Could not revoke the token.') }
    finally { tokenPending.current = false; setTokenRevoking(false) }
  }

  const handleCopyToken = async () => {
    if (!newToken) return
    setTokenCopied(false); setTokenCopyError(null)
    try { await navigator.clipboard.writeText(newToken); setTokenCopied(true) }
    catch { setTokenCopyError('Could not copy the token. Select the token text and copy it manually.') }
  }

  // Chat memory state
  const [memory, setMemory] = useState<UserMemoryResponse | null>(null)
  const [memoryLoading, setMemoryLoading] = useState(true)
  const [memoryClearing, setMemoryClearing] = useState(false)
  const memoryPending = useRef(false)
  const memoryScope = useRef(user?.current_team)
  memoryScope.current = user?.current_team
  const [memoryAttempt, setMemoryAttempt] = useState(0)
  const [memoryError, setMemoryError] = useState<string | null>(null)

  useEffect(() => {
    let current = true
    setMemoryLoading(true); setMemoryError(null); setMemory(null)
    getUserMemory().then(value => { if (current) setMemory(value) })
      .catch(reason => { if (current) setMemoryError(reason instanceof Error ? reason.message : 'Could not load assistant memory.') })
      .finally(() => { if (current) setMemoryLoading(false) })
    return () => { current = false }
  }, [memoryAttempt, user?.current_team])

  const handleClearMemory = async () => {
    if (memoryPending.current) return
    memoryPending.current = true
    const scope = memoryScope.current
    try {
      if (!await confirm({ title: 'Clear assistant memory', message: "Clear what the assistant remembers? This only affects suggestions, not your documents, templates, or workflows.", confirmLabel: 'Clear memory', destructive: true })) return
      if (memoryScope.current !== scope) return
      setMemoryClearing(true); setMemoryError(null)
      await clearUserMemory()
      if (memoryScope.current === scope) setMemory({ extractions: [], workflows: [], kbs: [] })
    } catch (reason) { if (memoryScope.current === scope) setMemoryError(reason instanceof Error ? reason.message : 'Could not clear memory. Your saved memory is unchanged.') }
    finally { memoryPending.current = false; setMemoryClearing(false) }
  }

  const hasMemoryItems =
    !!memory && (memory.extractions.length + memory.workflows.length + memory.kbs.length) > 0

  // API code sample tab
  const [apiTab, setApiTab] = useState<'python' | 'bash'>('python')
  const baseUrl = window.location.origin

  const pythonSample = `import requests

BASE_URL = "${baseUrl}"
API_TOKEN = "YOUR_API_TOKEN"
HEADERS = {"x-api-key": API_TOKEN}

# --- Run an extraction ---
with open("document.pdf", "rb") as f:
    resp = requests.post(
        f"{BASE_URL}/api/extractions/run-integrated",
        headers=HEADERS,
        data={"search_set_uuid": "YOUR_SEARCH_SET_UUID"},
        files={"files": ("document.pdf", f, "application/pdf")},
    )
activity_id = resp.json()["activity_id"]
print("Queued:", activity_id)

# --- Check status ---
status = requests.get(
    f"{BASE_URL}/api/extractions/status/{activity_id}",
    headers=HEADERS,
).json()
print("Status:", status["status"])

# --- Run a workflow ---
with open("document.pdf", "rb") as f:
    resp = requests.post(
        f"{BASE_URL}/api/workflows/run-integrated",
        headers=HEADERS,
        data={"workflow_id": "YOUR_WORKFLOW_ID"},
        files={"files": ("document.pdf", f, "application/pdf")},
    )
print("Queued:", resp.json()["activity_id"])`

  const bashSample = `BASE_URL="${baseUrl}"
API_TOKEN="YOUR_API_TOKEN"

# --- Run an extraction ---
curl -X POST "$BASE_URL/api/extractions/run-integrated" \\
  -H "x-api-key: $API_TOKEN" \\
  -F "search_set_uuid=YOUR_SEARCH_SET_UUID" \\
  -F "files=@document.pdf"

# --- Check status ---
curl "$BASE_URL/api/extractions/status/ACTIVITY_ID" \\
  -H "x-api-key: $API_TOKEN"

# --- Run a workflow ---
curl -X POST "$BASE_URL/api/workflows/run-integrated" \\
  -H "x-api-key: $API_TOKEN" \\
  -F "workflow_id=YOUR_WORKFLOW_ID" \\
  -F "files=@document.pdf"`

  return (
    <PageLayout>
      <div className="mx-auto max-w-2xl space-y-6">
        <h1 className="text-xl font-semibold text-gray-900">My Account</h1>

        {/* Account Information — editable */}
        <div className="rounded-lg border border-gray-200 bg-white">
          <div className="flex items-center gap-2 border-b border-gray-200 px-4 py-3">
            <User className="h-4 w-4 text-gray-600" />
            <h3 className="font-medium text-gray-900">Account Information</h3>
          </div>
          <div className="p-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-4">
              <div>
                <label className="block text-xs font-medium uppercase text-gray-500 mb-1">User ID</label>
                <p className="text-sm font-mono text-gray-900">{user?.user_id || '-'}</p>
              </div>
              <div>
                <label className="block text-xs font-medium uppercase text-gray-500 mb-1">Account access</label>
                <p className="text-sm text-gray-900">{user?.is_admin ? 'Administrator' : user?.is_staff ? 'Staff' : 'Member'}</p>
                <p className="mt-1 text-xs text-gray-600">System access is separate from your role in each team.</p>
              </div>
              <div>
                <label htmlFor="account-name" className="block text-xs font-medium uppercase text-gray-500 mb-1">Display Name</label>
                <input
                  disabled={profileSaving}
                  id="account-name"
                  type="text"
                  autoComplete="name"
                  value={name}
                  onChange={e => { setName(e.target.value); setProfileMessage(null) }}
                  className="w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-highlight focus:outline-none focus:ring-1 focus:ring-highlight"
                  placeholder="Your name"
                />
              </div>
              <div>
                <label htmlFor="account-email" className="block text-xs font-medium uppercase text-gray-500 mb-1">Email</label>
                <input
                  id="account-email"
                  type="email"
                  autoComplete="email"
                  value={email}
                  onChange={e => { setEmail(e.target.value); setProfileMessage(null) }}
                  disabled={emailManagedBySso || profileSaving}
                  className="w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-highlight focus:outline-none focus:ring-1 focus:ring-highlight disabled:bg-gray-50 disabled:text-gray-500"
                  placeholder="you@example.com"
                />
                {emailManagedBySso && (
                  <p className="mt-1 text-xs text-gray-500">
                    Managed by your sign-in provider and updated automatically when you sign in.
                  </p>
                )}
              </div>
              {emailChanged && (
                <div className="sm:col-span-2">
                  <label htmlFor="account-current-password" className="block text-xs font-medium uppercase text-gray-500 mb-1">
                    Current Password
                  </label>
                  <input
                    disabled={profileSaving}
                    id="account-current-password"
                    type="password"
                    autoComplete="current-password"
                    value={currentPassword}
                    onChange={e => setCurrentPassword(e.target.value)}
                    className="w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-highlight focus:outline-none focus:ring-1 focus:ring-highlight"
                    placeholder="Confirm your password to change your email"
                  />
                  <p className="mt-1 text-xs text-gray-500">
                    Changing your email requires your current password. We'll email your old address to confirm the change.
                  </p>
                </div>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-3 mt-4">
              <button
                onClick={handleSaveProfile}
                disabled={profileSaving}
                className="flex items-center gap-1.5 rounded-md bg-highlight px-4 py-2 text-sm font-bold text-highlight-text hover:brightness-90 disabled:opacity-50"
              >
                <Save className="h-4 w-4" />
                {profileSaving ? 'Saving...' : 'Save Profile'}
              </button>
              {profileMessage && (
                <span role={profileMessage === 'Profile saved' ? 'status' : 'alert'} className={`text-sm ${profileMessage === 'Profile saved' ? 'text-green-700' : 'text-red-700'}`}>
                  {profileMessage}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Chat Memory */}
        <div className="rounded-lg border border-gray-200 bg-white">
          <div className="flex items-center gap-2 border-b border-gray-200 px-4 py-3">
            <Brain className="h-4 w-4 text-gray-600" />
            <h3 className="font-medium text-gray-900">What the assistant remembers</h3>
          </div>
          <div className="p-4 space-y-4">
            <p className="text-sm text-gray-600">
              To personalize its suggestions, the chat assistant tracks which extraction
              templates, workflows, and knowledge bases you use most often in this team.
              It doesn't read your conversations. It just counts what you run.
            </p>

            {memoryError && (
              <div className="rounded-md border border-red-200 bg-red-50 p-3">
                <p role="alert" className="text-sm text-red-700">{memoryError}</p>
                {!memory && <button type="button" onClick={() => setMemoryAttempt(value => value + 1)} className="mt-2 text-sm underline">Retry assistant memory</button>}
              </div>
            )}

            {memoryLoading ? (
              <p className="text-sm text-gray-600">Loading...</p>
            ) : memoryError && !memory ? null : hasMemoryItems ? (
              <>
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  {([
                    { label: 'Extraction templates', items: memory!.extractions },
                    { label: 'Workflows', items: memory!.workflows },
                    { label: 'Knowledge bases', items: memory!.kbs },
                  ] as const).map(group => (
                    <div key={group.label}>
                      <p className="text-xs font-medium uppercase text-gray-600 mb-2">{group.label}</p>
                      {group.items.length === 0 ? (
                        <p className="text-sm text-gray-600">-</p>
                      ) : (
                        <ul className="space-y-1">
                          {group.items.map(item => (
                            <li key={item.title} className="text-sm text-gray-900">
                              {item.title}
                              <span className="ml-1 text-xs text-gray-600">
                                ({item.count}×)
                              </span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  ))}
                </div>
                <button
                  onClick={handleClearMemory}
                  disabled={memoryClearing}
                  className="flex items-center gap-1.5 rounded-md border border-gray-300 px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  {memoryClearing ? 'Clearing...' : 'Clear and start fresh'}
                </button>
              </>
            ) : (
              <div className="rounded-md border border-blue-100 bg-blue-50 p-3">
                <p className="text-sm text-blue-700">
                  Nothing yet. Once you run extraction templates, workflows, or query knowledge
                  bases, the assistant will remember your patterns here.
                </p>
              </div>
            )}
          </div>
        </div>

        <HomeInboxSetting />

        <p className="mb-4 text-sm"><AssistantSettingsAnchor browser className="underline">Set up Vandalizer Browser to read websites in chat</AssistantSettingsAnchor></p>
        <DeadlineReminderSettings />

        {/* Email Preferences */}
        <div className="rounded-lg border border-gray-200 bg-white">
          <div className="flex items-center gap-2 border-b border-gray-200 px-4 py-3">
            <Mail className="h-4 w-4 text-gray-600" />
            <h3 className="font-medium text-gray-900">Email Preferences</h3>
          </div>
          <div className="p-4 space-y-4">
            <p className="text-sm text-gray-600">
              Choose which emails we send you. Failure alerts, review requests, and
              security emails are always delivered.
            </p>
            {prefsError && <p role="alert" className="text-sm text-red-800">{prefsError}{!emailPrefs && <button type="button" onClick={() => setPrefsAttempt(value => value + 1)} className="ml-2 underline">Retry email preferences</button>}</p>}
            {!emailPrefs ? (
              prefsError ? null : <p role="status" className="text-sm text-gray-600">Loading...</p>
            ) : (
              <div className="space-y-3">
                {([
                  {
                    key: 'onboarding' as const,
                    label: 'Onboarding & tutorials',
                    hint: 'Step-by-step guides when you sign up, including the 5-part agentic-chat tutorial.',
                  },
                  {
                    key: 'nudges' as const,
                    label: 'Activity nudges',
                    hint: "Reminders when there's something new in the catalog and you haven't logged in for a while.",
                  },
                  {
                    key: 'announcements' as const,
                    label: 'Product announcements',
                    hint: 'Major release notes and feature launches. We keep these rare.',
                  },
                  // Sent to administrators only, so only they are given the choice.
                  ...(emailPrefs.mcp_alerts === undefined ? [] : [{
                    key: 'mcp_alerts' as const,
                    label: 'Reference source alerts',
                    hint: 'When a chat reference source (an MCP server) stops working or is available again. You still get the notification in Vandalizer.',
                  }]),
                ]).map(({ key, label, hint }) => (
                  <label key={key} className="flex items-start gap-3 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={emailPrefs[key] ?? true}
                      disabled={prefsSaving !== null}
                      onChange={() => togglePref(key)}
                      className="mt-1 h-4 w-4 rounded border-gray-300 text-highlight focus:ring-highlight"
                    />
                    <div className="flex-1">
                      <div className="text-sm font-medium text-gray-900">{label}</div>
                      <div className="text-xs text-gray-500">{hint}</div>
                    </div>
                    {prefsSaving === key && (
                      <span className="text-xs text-gray-600">Saving...</span>
                    )}
                  </label>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* API Token */}
        <div className="rounded-lg border border-gray-200 bg-white">
          <div className="flex items-center gap-2 border-b border-gray-200 px-4 py-3">
            <KeyRound className="h-4 w-4 text-gray-600" />
            <h3 className="font-medium text-gray-900">API Token</h3>
          </div>
          <div className="p-4 space-y-4">
            <p className="text-sm text-gray-600">
              Use an API token to access Vandalizer from external integrations.
              Keep it secure. It provides full access to your account.
            </p>

            {tokenError && (
              <div className="rounded-md border border-red-200 bg-red-50 p-3">
                <p role="alert" className="text-sm text-red-700">{tokenError}</p>
              </div>
            )}

            {tokenLoading ? (
              <p className="text-sm text-gray-500">Loading token status...</p>
            ) : !tokenStatusKnown ? <button type="button" onClick={() => setTokenAttempt(value => value + 1)} className="text-sm underline">Retry token status</button> : hasToken ? (
              <>
                {/* Active token status */}
                <div className="flex items-center gap-2">
                  <span className="inline-flex items-center gap-1 rounded-full bg-green-100 px-2.5 py-0.5 text-xs font-semibold text-green-700">
                    <Check className="h-3 w-3" /> Active
                  </span>
                  {tokenCreatedAt && (
                    <span className="text-xs text-gray-500">
                      Created {new Date(tokenCreatedAt).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}
                    </span>
                  )}
                </div>

                {/* Show token if just generated */}
                {newToken && (
                  <div className="rounded-md border border-yellow-200 bg-yellow-50 p-3">
                    <p className="text-xs font-medium text-yellow-800 mb-2">
                      Copy your token now. It won't be shown again.
                    </p>
                    <div className="flex items-center gap-2">
                      <input
                        aria-label="API token"
                        type={tokenVisible ? 'text' : 'password'}
                        value={newToken}
                        readOnly
                        className="min-w-0 flex-1 rounded-md border border-gray-300 bg-white px-3 py-2 text-sm font-mono focus:outline-none"
                      />
                      <button
                        onClick={() => setTokenVisible(!tokenVisible)}
                        className="rounded-md border border-gray-300 p-2 text-gray-500 hover:bg-gray-50"
                        aria-label={tokenVisible ? 'Hide token' : 'Show token'}
                        title={tokenVisible ? 'Hide token' : 'Show token'}
                      >
                        {tokenVisible ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                      </button>
                      <button
                        onClick={handleCopyToken}
                        className="rounded-md border border-gray-300 p-2 text-gray-500 hover:bg-gray-50"
                        aria-label={tokenCopied ? 'Token copied' : 'Copy token'}
                        title="Copy to clipboard"
                      >
                        {tokenCopied ? <Check className="h-4 w-4 text-green-600" /> : <Copy className="h-4 w-4" />}
                      </button>
                    </div>
                  </div>
                )}

                {tokenCopyError && <p role="alert" className="text-sm text-red-800">{tokenCopyError}</p>}

                {/* Actions */}
                <div className="flex flex-wrap gap-2">
                  <button
                    onClick={handleGenerateToken}
                    disabled={tokenGenerating || tokenRevoking}
                    className="flex items-center gap-1.5 rounded-md border border-gray-300 px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    {tokenGenerating ? 'Regenerating...' : 'Regenerate'}
                  </button>
                  <button
                    onClick={handleRevokeToken}
                    disabled={tokenGenerating || tokenRevoking}
                    className="flex items-center gap-1.5 rounded-md border border-red-200 px-3 py-1.5 text-sm font-medium text-red-600 hover:bg-red-50 disabled:opacity-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    {tokenRevoking ? 'Revoking...' : 'Revoke Token'}
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="rounded-md border border-blue-100 bg-blue-50 p-3">
                  <p className="text-sm text-blue-700">
                    You haven't generated an API token yet. Generate one to use with external integrations.
                  </p>
                </div>
                <button
                  onClick={handleGenerateToken}
                  disabled={tokenGenerating || tokenRevoking}
                  className="flex items-center gap-1.5 rounded-md bg-highlight px-4 py-2 text-sm font-bold text-highlight-text hover:brightness-90 disabled:opacity-50"
                >
                  <KeyRound className="h-4 w-4" />
                  {tokenGenerating ? 'Generating...' : 'Generate API Token'}
                </button>
              </>
            )}

          </div>
        </div>

        {/* API Integration */}
        {hasToken && (
          <div className="rounded-lg border border-gray-200 bg-white">
            <div className="flex items-center gap-2 border-b border-gray-200 px-4 py-3">
              <Code className="h-4 w-4 text-gray-600" />
              <h3 className="font-medium text-gray-900">API Integration</h3>
            </div>
            <div className="p-4 space-y-4">
              <p className="text-sm text-gray-600">
                Use these code samples to integrate Vandalizer into your applications.
                Replace <code className="text-xs bg-gray-100 px-1 py-0.5 rounded">YOUR_API_TOKEN</code> with your token above.
                See <a href="/api/docs" className="text-blue-700 underline" target="_blank">/api/docs</a> for the full Swagger reference.
              </p>

              {/* Tabs */}
              <div className="flex gap-1 border-b border-gray-200">
                {(['python', 'bash'] as const).map(tab => (
                  <button
                    key={tab}
                    aria-pressed={apiTab === tab}
                    onClick={() => setApiTab(tab)}
                    className={`px-3 py-1.5 text-sm font-medium border-b-2 -mb-px transition-colors ${
                      apiTab === tab
                        ? 'border-highlight text-gray-900'
                        : 'border-transparent text-gray-500 hover:text-gray-700'
                    }`}
                  >
                    {tab === 'python' ? 'Python' : 'Bash / cURL'}
                  </button>
                ))}
              </div>

              {/* Code block */}
              <pre tabIndex={0} role="region" aria-label="API integration example" className="overflow-x-auto rounded-md bg-gray-900 p-4 text-xs text-gray-100 leading-relaxed">
                <code>{apiTab === 'python' ? pythonSample : bashSample}</code>
              </pre>
            </div>
          </div>
        )}
      </div>
    </PageLayout>
  )
}
