import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useNavigate, useSearch } from '@tanstack/react-router'
import { useAuth } from '../hooks/useAuth'
import { getAuthConfig, type AuthConfig } from '../api/auth'
import { getEvaluationInvite, openEvaluation, type EvaluationInviteInfo } from '../api/catalogEvaluations'
import { parkEvaluationKickoff } from '../lib/evaluationKickoff'
import { rememberPendingNext } from '../lib/pendingNext'

type Status = 'loading' | 'ready' | 'opening' | 'error'

/** A catalog evaluation link: sign in or create an account, then open the evaluation chat. */
export default function EvaluationAccept() {
  const { user, loading: authLoading, login, register } = useAuth()
  const navigate = useNavigate()
  const search = useSearch({ strict: false }) as Record<string, string | undefined>
  const token = search?.token

  const [status, setStatus] = useState<Status>('loading')
  const [info, setInfo] = useState<EvaluationInviteInfo | null>(null)
  const [errorMsg, setErrorMsg] = useState('')
  const [authConfig, setAuthConfig] = useState<AuthConfig | null>(null)
  const [attempt, setAttempt] = useState(0)
  const openStarted = useRef(false)

  useEffect(() => {
    getAuthConfig().then(setAuthConfig).catch(() => setAuthConfig(null))
  }, [])

  useEffect(() => {
    if (!token) {
      setStatus('error')
      setErrorMsg('This link is missing its evaluation code.')
      return
    }
    let cancelled = false
    getEvaluationInvite(token)
      .then(data => { if (!cancelled) { setInfo(data); setStatus('ready') } })
      .catch(err => {
        if (cancelled) return
        setStatus('error')
        setErrorMsg(err instanceof Error ? err.message : 'This evaluation link isn’t valid.')
      })
    return () => { cancelled = true }
  }, [token, attempt])

  // Ref-gated: setStatus('opening') re-runs this effect, and the open must happen once.
  useEffect(() => {
    if (openStarted.current || authLoading || status !== 'ready' || !user || !token) return
    openStarted.current = true
    setStatus('opening')
    openEvaluation(token)
      .then(opened => {
        if (!opened.started) parkEvaluationKickoff(opened.conversation_uuid, opened.documents)
        navigate({
          to: '/',
          search: {
            mode: 'chat', tab: undefined, workflow: undefined, extraction: undefined,
            automation: undefined, kb: undefined, project: undefined, workflow_share_token: undefined,
            conversation: opened.conversation_uuid,
          },
          replace: true,
        })
      })
      .catch(err => {
        openStarted.current = false
        setStatus('error')
        setErrorMsg(err instanceof Error ? err.message : 'The evaluation could not be opened.')
      })
  }, [authLoading, user, token, status, navigate])

  if (status === 'loading' || authLoading) {
    return <CenteredCard><Spinner /><p className="mt-4 text-gray-300">Loading evaluation...</p></CenteredCard>
  }

  if (status === 'error') {
    return (
      <CenteredCard>
        <h2 className="text-lg font-semibold text-white">Evaluation unavailable</h2>
        <p role="alert" className="mt-2 text-sm text-gray-400">{errorMsg}</p>
        {token && (
          <button type="button" className="mt-4 rounded border border-white/30 px-4 py-2 text-sm text-white"
            onClick={() => { setErrorMsg(''); setStatus('loading'); setAttempt(n => n + 1) }}>
            Try again
          </button>
        )}
      </CenteredCard>
    )
  }

  if (status === 'opening') {
    return <CenteredCard><Spinner /><p className="mt-4 text-gray-300">Getting your evaluation ready...</p></CenteredCard>
  }

  if (!info || !token) return null

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#0a0a0a] p-4">
      <div className="w-full max-w-md rounded-xl border border-white/10 bg-[#171717] p-8 shadow-xl">
        <div className="text-center">
          <h1 className="text-2xl font-bold text-white">
            Try <span className="text-highlight-on-dark">{info.item_name}</span>
          </h1>
          <p className="mt-2 text-sm text-gray-400">
            {info.inviter_name ? `${info.inviter_name} would like` : 'You’re invited to give'} your feedback on this {info.item_kind_label}.
            {' '}{info.document_mode === 'none' || (info.item_kind === 'knowledge_base' && info.document_mode === 'upload')
              ? 'You’ll ask it real questions from your work — no document upload is needed.'
              : info.document_mode === 'upload'
                ? 'You’ll upload one of your own documents to try it on.'
                : 'A document to try it on is ready for you.'}
          </p>
          <p className="mt-2 text-sm text-gray-400">
            {info.document_mode === 'none' || (info.item_kind === 'knowledge_base' && info.document_mode === 'upload')
              ? 'The assistant answers your questions using this knowledge base, then asks a few short questions. About 15 minutes; this link brings you back if you stop.'
              : 'The assistant runs it for you, then asks a few short questions. About 15 minutes; this link brings you back if you stop.'}
          </p>
          {info.expired && (
            <p role="status" className="mt-4 rounded border border-amber-400/30 bg-amber-400/10 px-3 py-2 text-left text-sm text-amber-200">
              This link has expired. If you already started this evaluation, sign in to pick up where you left off.
            </p>
          )}
          {info.note && (
            <p className="mt-4 rounded border-l-2 border-highlight-on-dark bg-white/5 px-3 py-2 text-left text-sm text-gray-300">{info.note}</p>
          )}
          {info.data_statement && (
            <div className="mt-4 text-left text-sm text-gray-300">
              <p className="font-medium text-gray-200">About your documents</p>
              <p className="mt-1 whitespace-pre-wrap">{info.data_statement}</p>
            </div>
          )}
        </div>
        <div className="mt-8">
          <EvaluationAuth info={info} token={token} authConfig={authConfig} onLogin={login} onRegister={register} />
        </div>
      </div>
    </div>
  )
}

function EvaluationAuth({ info, token, authConfig, onLogin, onRegister }: {
  info: EvaluationInviteInfo
  token: string
  authConfig: AuthConfig | null
  onLogin: (userId: string, password: string) => Promise<void>
  onRegister: (userId: string, email: string, password: string, name?: string) => Promise<void>
}) {
  // An expired link only resumes an evaluation already started, so there is no account to create.
  const [mode, setMode] = useState<'register' | 'login'>(info.expired ? 'login' : 'register')
  const [email, setEmail] = useState(info.invitee_email)
  const [name, setName] = useState(info.invitee_name)
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const pending = useRef(false)

  const oauthEnabled = authConfig?.auth_methods.includes('oauth') ?? false
  const passwordEnabled = authConfig?.auth_methods.includes('password') ?? true
  const azure = authConfig?.oauth_providers.find(p => p.provider === 'azure' && p.configured)
  const saml = authConfig?.oauth_providers.find(p => p.provider === 'saml')
  // Single sign-on leaves the site and comes back to "/"; this brings the person back here.
  const rememberLink = () => rememberPendingNext(`/evaluate?token=${encodeURIComponent(token)}`)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (pending.current) return
    pending.current = true
    setError('')
    setSubmitting(true)
    try {
      if (mode === 'register') await onRegister(email, email, password, name || undefined)
      else await onLogin(email, password)
      // Signed in: the page opens the evaluation.
    } catch (err) {
      setError(err instanceof Error ? err.message : mode === 'register' ? 'Registration failed' : 'Sign in failed')
    } finally {
      pending.current = false
      setSubmitting(false)
    }
  }

  const field = 'w-full rounded-lg border border-white/10 bg-white/5 px-4 py-3 text-white placeholder-gray-500 focus:border-highlight-on-dark/50 focus:outline-none focus:ring-1 focus:ring-highlight-on-dark/50'
  return (
    <>
      {oauthEnabled && azure && (
        <a href="/api/auth/oauth/azure" onClick={rememberLink}
          className="mb-3 flex w-full items-center justify-center rounded-lg bg-white px-4 py-3 font-bold text-black hover:bg-gray-200">
          {azure.display_name}
        </a>
      )}
      {saml && (
        <a href="/api/auth/saml/login" onClick={rememberLink}
          className="mb-3 flex w-full items-center justify-center rounded-lg bg-highlight px-4 py-3 font-bold text-highlight-text hover:bg-highlight-hover">
          {saml.display_name || 'Sign in with University SSO'}
        </a>
      )}
      {passwordEnabled && (
        <>
          <div className="mb-4 flex rounded-lg bg-white/5 p-1" role="group" aria-label="Account">
            {(info.expired ? ['login'] as const : ['register', 'login'] as const).map(m => (
              <button key={m} type="button" aria-pressed={mode === m} onClick={() => { setMode(m); setError('') }}
                className={`flex-1 rounded-md px-3 py-2 text-sm font-semibold ${mode === m ? 'bg-highlight text-highlight-text' : 'text-gray-400 hover:text-white'}`}>
                {m === 'register' ? 'Create account' : 'Sign in'}
              </button>
            ))}
          </div>
          <form onSubmit={submit} className="space-y-3">
            {error && <div role="alert" className="rounded-md border border-red-500/30 bg-red-500/20 p-3 text-sm text-red-300">{error}</div>}
            <input type="email" aria-label="Email" autoComplete="email" required value={email} disabled={submitting}
              onChange={e => setEmail(e.target.value)} placeholder="Email" className={field} />
            {mode === 'register' && (
              <input type="text" aria-label="Full name" autoComplete="name" value={name} disabled={submitting}
                onChange={e => setName(e.target.value)} placeholder="Full name" className={field} />
            )}
            <input type="password" aria-label={mode === 'register' ? 'Create a password' : 'Password'} required value={password}
              disabled={submitting} onChange={e => setPassword(e.target.value)}
              placeholder={mode === 'register' ? 'Create a password' : 'Password'} className={field} />
            {mode === 'register' && <p className="text-xs text-gray-400">8+ characters with uppercase, lowercase, and a digit.</p>}
            <button type="submit" disabled={submitting}
              className="w-full rounded-lg bg-highlight px-4 py-3 font-bold text-highlight-text hover:bg-highlight-hover disabled:opacity-50">
              {submitting ? 'One moment...' : mode === 'register' ? 'Create account & start' : info.expired ? 'Sign in & continue' : 'Sign in & start'}
            </button>
          </form>
        </>
      )}
    </>
  )
}

function CenteredCard({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-[#0a0a0a] p-4">
      <div className="w-full max-w-md rounded-xl border border-white/10 bg-[#171717] p-8 text-center shadow-xl">{children}</div>
    </div>
  )
}

function Spinner() {
  return <div className="mx-auto h-8 w-8 animate-spin rounded-full border-4 border-highlight-on-dark border-t-transparent" />
}
