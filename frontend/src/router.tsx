import { lazy, Suspense, useEffect } from 'react'
import {
  createRootRoute,
  createRoute,
  createRouter,
  Navigate,
  Outlet,
  useNavigate,
  useRouterState,
} from '@tanstack/react-router'
import type { SupportSearch } from './types/support'
import { useBranding } from './contexts/BrandingContext'
import { ProtectedRoute } from './components/auth/ProtectedRoute'
import { useCertificationPanel } from './contexts/CertificationPanelContext'
import { Workspace } from './pages/Workspace'
import { TeamSettings } from './pages/TeamSettings'

const Landing = lazy(() => import('./pages/Landing'))
const WorkflowEditor = lazy(() => import('./pages/WorkflowEditor'))
const Admin = lazy(() => import('./pages/Admin'))
const Account = lazy(() => import('./pages/Account'))
const Assistant = lazy(() => import('./pages/Assistant'))
const Automation = lazy(() => import('./pages/Automation'))
const Verification = lazy(() => import('./pages/Verification'))
const SupportCenter = lazy(() => import('./pages/SupportCenter'))
const Docs = lazy(() => import('./pages/Docs'))
const Demo = lazy(() => import('./pages/Demo'))
const DemoFeedback = lazy(() => import('./pages/DemoFeedback'))
const DemoTrialEnd = lazy(() => import('./pages/DemoTrialEnd'))
const DemoResend = lazy(() => import('./pages/DemoResend'))
const InviteAccept = lazy(() => import('./pages/InviteAccept'))
const JoinLinkAccept = lazy(() => import('./pages/JoinLinkAccept'))
const JoinProjectAccept = lazy(() => import('./pages/JoinProjectAccept'))
const SharedItemAccept = lazy(() => import('./pages/SharedItemAccept'))
const EvaluationAccept = lazy(() => import('./pages/EvaluationAccept'))
const Organizations = lazy(() => import('./pages/Organizations'))
const Credentials = lazy(() => import('./pages/Credentials'))
const Reviews = lazy(() => import('./pages/Reviews'))
const TuningSuggestions = lazy(() => import('./pages/TuningSuggestions'))
const ReviewDetail = lazy(() => import('./pages/ReviewDetail'))
const Login = lazy(() => import('./pages/Login'))
const ResetPassword = lazy(() => import('./pages/ResetPassword'))
const Present = lazy(() => import('./pages/present/Present'))
const ArtifactPage = lazy(() => import('./pages/Artifacts'))
const ArtifactsHome = lazy(() => import('./pages/Artifacts').then(module => ({ default: module.ArtifactsHome })))

// Certification runs in chat — /certification (old bookmarks, emails, links)
// opens the workspace chat and starts or continues the course there.
function CertificationRedirect() {
  const { openPanel, setMode } = useCertificationPanel()
  const navigate = useNavigate()
  useEffect(() => {
    // /certification opens the learning panel; the pop-out button's
    // ?panel=fullscreen opens it full screen in its own window. The chat
    // course isn't reliable for every module yet, so it isn't the entry.
    if (new URLSearchParams(window.location.search).get('panel') === 'fullscreen') setMode('fullscreen')
    openPanel()
    navigate({
      to: '/',
      search: {
        mode: undefined,
        tab: undefined,
        workflow: undefined,
        extraction: undefined,
        automation: undefined,
        kb: undefined,
        project: undefined,
        workflow_share_token: undefined,
      },
    })
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  return null
}

// ---------------------------------------------------------------------------
// Route tree
// ---------------------------------------------------------------------------

// Per-route document titles (WCAG 2.4.2). Longest-prefix match; the workspace
// root falls back to the bare org name. Titles read "<Page> — <Org>".
const ROUTE_TITLES: Array<[string, string]> = [
  ['/admin', 'Admin'],
  ['/account', 'Account'],
  ['/teams', 'Teams'],
  ['/organizations', 'Organizations'],
  ['/verification', 'Shared items'],
  ['/reviews', 'Reviews'],
  ['/tuning', 'Tuning suggestions'],
  ['/support', 'Support'],
  ['/automation', 'Automations'],
  ['/docs', 'Docs'],
  ['/landing', 'Vandalizer 5.0'],
  ['/login', 'Sign in'],
  ['/register', 'Create account'],
  ['/reset-password', 'Reset password'],
  ['/invite', 'Accept invitation'],
  ['/evaluate', 'Evaluation'],
  ['/demo', 'Demo'],
]

function RouteTitle() {
  const { appName } = useBranding()
  const pathname = useRouterState({ select: (s) => s.location.pathname })
  useEffect(() => {
    const match = ROUTE_TITLES.find(([prefix]) => pathname === prefix || pathname.startsWith(prefix + '/'))
    document.title = match ? `${match[1]} — ${appName}` : appName
  }, [pathname, appName])
  return null
}

const rootRoute = createRootRoute({
  component: () => (
    <Suspense fallback={<div className="p-6 text-gray-500 text-sm">Loading...</div>}>
      <RouteTitle />
      <Outlet />
    </Suspense>
  ),
})

const landingRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/landing',
  validateSearch: (search: Record<string, unknown>) => ({
    error: (search.error as string) || undefined,
    invite_token: (search.invite_token as string) || undefined,
    admin: search.admin === 1 ? '1' : (search.admin as string) || undefined,
    next: (search.next as string) || undefined,
    // `register=1` opens the auth block in register mode (trial CTA, /register).
    register: search.register === '1' || search.register === 1 ? ('1' as const) : undefined,
  }),
  component: Landing,
})

const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/login',
  component: () => (
    <Suspense fallback={null}>
      <Login />
    </Suspense>
  ),
})

const registerRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/register',
  component: () => <Navigate to="/landing" search={{ error: undefined, invite_token: undefined, admin: undefined, next: undefined, register: '1' }} />,
})

const resetPasswordRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/reset-password',
  validateSearch: (search: Record<string, unknown>) => ({
    token: (search.token as string) || undefined,
  }),
  component: () => (
    <Suspense fallback={null}>
      <ResetPassword />
    </Suspense>
  ),
})

const inviteRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/invite',
  validateSearch: (search: Record<string, unknown>) => ({
    token: (search.token as string) || undefined,
  }),
  component: InviteAccept,
})

const joinRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/join',
  validateSearch: (search: Record<string, unknown>) => ({
    token: (search.token as string) || undefined,
  }),
  component: JoinLinkAccept,
})

const joinProjectRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/join-project',
  validateSearch: (search: Record<string, unknown>) => ({
    token: (search.token as string) || undefined,
  }),
  component: JoinProjectAccept,
})

// A catalog evaluation invite (sent from the shared catalog).
const evaluateRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/evaluate',
  validateSearch: (search: Record<string, unknown>) => ({
    token: search.token == null ? undefined : String(search.token),
  }),
  component: EvaluationAccept,
})

// A Skill's share link ("Copy share link").
const sharedItemRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/shared',
  validateSearch: (search: Record<string, unknown>) => ({
    item: search.item == null ? undefined : String(search.item),
    token: search.token == null ? undefined : String(search.token),
  }),
  component: SharedItemAccept,
})

const indexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  validateSearch: (search: Record<string, unknown>) => ({
    // Workspace mode (chat is the default, omitted from URL when active)
    mode: (['chat', 'files', 'automations', 'knowledge', 'projects'].includes(search.mode as string)
      ? (search.mode as 'chat' | 'files' | 'automations' | 'knowledge' | 'projects')
      : undefined),
    ...(['pages', 'templates'].includes(search.files as string) ? { files: search.files as 'pages' | 'templates' } : {}),
    ...(typeof search.editPage === 'string' && /^[a-f0-9]{32}$/.test(search.editPage) ? { editPage: search.editPage } : {}),
    // Active right panel tab (assistant is the default, omitted when active)
    tab: (['assistant', 'library'].includes(search.tab as string)
      ? (search.tab as 'assistant' | 'library')
      : undefined),
    ...(['demo', 'starter'].includes(String(search.browserSkill)) ? { browserSkill: search.browserSkill as 'demo' | 'starter' } : {}),
    // Open editor IDs — support legacy param names for backwards compat
    workflow: ((search.workflow as string) || (search.openWorkflow as string) || undefined),
    extraction: ((search.extraction as string) || (search.openExtraction as string) || undefined),
    automation: (search.automation as string) || undefined,
    // One knowledge base, or a comma-separated list from a chat setup link,
    // which may also carry `docs` and `folders` (see buildChatSetupUrl).
    kb: (search.kb as string) || undefined,
    // Optional, so the many links that spell out the full search needn't name them.
    ...(typeof search.skill === 'string' && search.skill ? { skill: search.skill } : {}),
    ...(typeof search.conversation === 'string' && search.conversation ? { conversation: search.conversation } : {}),
    ...(typeof search.run === 'string' && search.run ? { run: search.run } : {}),
    // A deadline reminder's link: Home, with that inbox item and its source open.
    ...(typeof search.deadline === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(search.deadline) ? { deadline: search.deadline } : {}),
    ...(search.docs ? { docs: search.docs as string } : {}),
    ...(search.folders ? { folders: search.folders as string } : {}),
    ...((search.courseEditor === '1' || search.courseEditor === 1) ? { courseEditor: '1' as const } : {}),
    // Project scope — present when arriving from "Chat with this project".
    project: (search.project as string) || undefined,
    // Share-link tokens — present when arriving from a "Copy share link" URL
    // and used to gate view-only access for users without team membership.
    workflow_share_token: (search.workflow_share_token as string) || undefined,
  }),
  component: () => (
    <ProtectedRoute>
      <Workspace />
    </ProtectedRoute>
  ),
})

const teamsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/teams',
  component: () => (
    <ProtectedRoute>
      <TeamSettings />
    </ProtectedRoute>
  ),
})


// The standalone workflows list is retired — the workspace Library tab is the
// canonical surface for workflows. Redirect old URLs like /chat and /library.
const workflowsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/workflows',
  component: () => <Navigate to="/" search={{ mode: undefined, tab: undefined, workflow: undefined, extraction: undefined, automation: undefined, kb: undefined, project: undefined, workflow_share_token: undefined }} />,
})

const workflowEditorRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/workflows/$id',
  component: () => (
    <ProtectedRoute>
      <WorkflowEditor />
    </ProtectedRoute>
  ),
})

// /chat and /library now live inside the workspace — redirect old URLs
const chatRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/chat',
  component: () => <Navigate to="/" search={{ mode: undefined, tab: undefined, workflow: undefined, extraction: undefined, automation: undefined, kb: undefined, project: undefined, workflow_share_token: undefined }} />,
})

const libraryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/library',
  component: () => <Navigate to="/" search={{ mode: undefined, tab: 'library', workflow: undefined, extraction: undefined, automation: undefined, kb: undefined, project: undefined, workflow_share_token: undefined }} />,
})

const adminRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/admin',
  validateSearch: (search: Record<string, unknown>): { tab?: string; status?: string; from?: string; until?: string } => ({
    tab: typeof search.tab === 'string' ? search.tab : undefined,
    status: typeof search.status === 'string' && ['completed', 'running', 'failed', 'queued', 'canceled', ''].includes(search.status) ? search.status : undefined,
    from: typeof search.from === 'string' && Number.isFinite(Date.parse(search.from)) ? search.from : undefined,
    until: typeof search.until === 'string' && Number.isFinite(Date.parse(search.until)) ? search.until : undefined,
  }),
  component: () => (
    <ProtectedRoute>
      <Admin />
    </ProtectedRoute>
  ),
})

const accountRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/account',
  component: () => (
    <ProtectedRoute>
      <Account />
    </ProtectedRoute>
  ),
})

const assistantRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/assistant',
  component: () => (
    <ProtectedRoute>
      <Assistant />
    </ProtectedRoute>
  ),
})

const automationRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/automation',
  component: () => (
    <ProtectedRoute>
      <Automation />
    </ProtectedRoute>
  ),
})

const verificationRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/verification',
  // ?request=<uuid> deep-links a notification to the submission it is about,
  // the way ?ticket= does on /support. Anything unrecognized falls back to the
  // plain queue.
  validateSearch: (search: Record<string, unknown>): { request?: string; tab?: string; evaluation?: string } => ({
    request: (typeof search.request === 'string' && search.request) || undefined,
    // ?tab=evaluations&evaluation=<uuid>: a submitted-evaluation notification opens that report.
    tab: (typeof search.tab === 'string' && search.tab) || undefined,
    evaluation: (typeof search.evaluation === 'string' && search.evaluation) || undefined,
  }),
  component: () => (
    <ProtectedRoute>
      <Verification />
    </ProtectedRoute>
  ),
})

const supportRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/support',
  // Queue filters live in the URL so they survive a refresh (and can be shared
  // or bookmarked). Anything unrecognized falls back to the default.
  // The explicit SupportSearch return type is load-bearing: without it the
  // schema infers as six *required* keys, and every call site that patches a
  // single filter fails to typecheck.
  validateSearch: (search: Record<string, unknown>): SupportSearch => {
    const oneOf = <T extends string>(v: unknown, allowed: readonly T[]): T | undefined =>
      typeof v === 'string' && (allowed as readonly string[]).includes(v) ? (v as T) : undefined
    return {
      ticket: (search.ticket as string) || undefined,
      status: oneOf(search.status, ['all', 'open', 'in_progress', 'closed'] as const),
      priority: oneOf(search.priority, ['all', 'low', 'normal', 'high'] as const),
      classification: oneOf(search.classification, ['all', 'bug', 'enhancement', 'feature_request'] as const),
      tag: (typeof search.tag === 'string' && search.tag) || undefined,
      q: (typeof search.q === 'string' && search.q) || undefined,
    }
  },
  component: () => (
    <ProtectedRoute>
      <SupportCenter />
    </ProtectedRoute>
  ),
})

const docsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/docs',
  component: Docs,
})

// Present & Pitch — public communications surface, lives under /docs
const presentHubRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/docs/present',
  component: Present,
})

const presentTrackRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/docs/present/$audience',
  validateSearch: (search: Record<string, unknown>) => ({
    mode: (search.mode === 'deck' ? 'deck' : undefined) as 'deck' | undefined,
    slide: (typeof search.slide === 'number'
      ? search.slide
      : typeof search.slide === 'string' && search.slide.trim() !== ''
        ? Number(search.slide) || undefined
        : undefined),
    pitch: (search.pitch === 'spoken' || search.pitch === 'written'
      ? (search.pitch as 'spoken' | 'written')
      : undefined),
  }),
  component: Present,
})

const demoRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/demo',
  component: Demo,
})

const demoFeedbackRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/demo/feedback',
  validateSearch: (search: Record<string, unknown>) => ({
    token: (search.token as string) || undefined,
  }),
  component: DemoFeedback,
})

const demoTrialEndRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/demo/trial-end',
  validateSearch: (search: Record<string, unknown>) => ({
    token: (search.token as string) || undefined,
  }),
  component: DemoTrialEnd,
})

const certificationRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/certification',
  component: () => (
    <ProtectedRoute>
      <CertificationRedirect />
    </ProtectedRoute>
  ),
})

const organizationsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/organizations',
  component: () => (
    <ProtectedRoute>
      <Organizations />
    </ProtectedRoute>
  ),
})

const credentialsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/credentials',
  component: () => (
    <ProtectedRoute>
      <Credentials />
    </ProtectedRoute>
  ),
})

// /audit is a tab in the Admin panel
const auditLogRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/audit',
  component: () => <Navigate to="/admin" search={{}} />,
})

const reviewsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/reviews',
  component: () => (
    <ProtectedRoute>
      <Reviews />
    </ProtectedRoute>
  ),
})

const tuningRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/tuning',
  component: () => (
    <ProtectedRoute>
      <TuningSuggestions />
    </ProtectedRoute>
  ),
})

const reviewDetailRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/reviews/$uuid',
  component: () => (
    <ProtectedRoute>
      <ReviewDetail />
    </ProtectedRoute>
  ),
})

// Redirect legacy bookmarks/email links from /approvals to /reviews
const approvalsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/approvals',
  component: () => <Navigate to="/reviews" />,
})

// /office and /browser-automation are unlinked shadow routes — removed
const officeRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/office',
  component: () => <Navigate to="/" search={{ mode: undefined, tab: undefined, workflow: undefined, extraction: undefined, automation: undefined, kb: undefined, project: undefined, workflow_share_token: undefined }} />,
})

const browserAutomationRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/browser-automation',
  component: () => <Navigate to="/" search={{ mode: undefined, tab: undefined, workflow: undefined, extraction: undefined, automation: undefined, kb: undefined, project: undefined, workflow_share_token: undefined }} />,
})

const demoStatusRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/demo/status/$uuid',
  component: Demo,
})

const demoResendRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/demo/resend/$uuid',
  component: DemoResend,
})

const artifactsRoute = createRoute({ getParentRoute: () => rootRoute, path: '/pages', component: () => <ProtectedRoute><ArtifactsHome /></ProtectedRoute> })
const artifactRoute = createRoute({ getParentRoute: () => rootRoute, path: '/pages/$uuid', component: () => {
  const { uuid } = artifactRoute.useParams()
  return <ProtectedRoute><ArtifactPage key={uuid} uuid={uuid} /></ProtectedRoute>
} })
const publicArtifactRoute = createRoute({ getParentRoute: () => rootRoute, path: '/a/$token', component: () => {
  const { token } = publicArtifactRoute.useParams()
  return <ArtifactPage key={token} publicToken={token} />
} })

const routeTree = rootRoute.addChildren([
  artifactsRoute,
  artifactRoute,
  publicArtifactRoute,
  landingRoute,
  loginRoute,
  registerRoute,
  resetPasswordRoute,
  inviteRoute,
  joinRoute,
  joinProjectRoute,
  sharedItemRoute,
  evaluateRoute,
  indexRoute,
  teamsRoute,
  workflowsRoute,
  workflowEditorRoute,
  chatRoute,
  libraryRoute,
  adminRoute,
  accountRoute,
  assistantRoute,
  automationRoute,
  officeRoute,
  browserAutomationRoute,
  verificationRoute,
  supportRoute,
  docsRoute,
  presentHubRoute,
  presentTrackRoute,
  certificationRoute,
  demoRoute,
  demoFeedbackRoute,
  demoTrialEndRoute,
  demoStatusRoute,
  demoResendRoute,
  organizationsRoute,
  credentialsRoute,
  auditLogRoute,
  reviewsRoute,
  reviewDetailRoute,
  approvalsRoute,
  tuningRoute,
])

export const router = createRouter({ routeTree })

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}
