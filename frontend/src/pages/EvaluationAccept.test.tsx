import { StrictMode } from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ info: vi.fn(), open: vi.fn(), navigate: vi.fn(), register: vi.fn(), login: vi.fn() }))
let search: Record<string, string | undefined> = {}
let auth: { user: unknown; loading: boolean; login: typeof api.login; register: typeof api.register }
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => api.navigate, useSearch: () => search }))
vi.mock('../hooks/useAuth', () => ({ useAuth: () => auth }))
vi.mock('../api/auth', () => ({ getAuthConfig: () => Promise.resolve({ auth_methods: ['password'], oauth_providers: [] }) }))
vi.mock('../api/catalogEvaluations', () => ({ getEvaluationInvite: api.info, openEvaluation: api.open }))

import EvaluationAccept from './EvaluationAccept'
import { takeEvaluationKickoff } from '../lib/evaluationKickoff'

const INFO = {
  item_name: 'NIH award fields', item_kind: 'search_set', item_kind_label: 'extraction', inviter_name: 'Ada',
  invitee_email: 'ra@other.test', invitee_name: 'Rae', note: 'Try it on a recent award.', document_mode: 'provided', document_count: 1, data_statement: '',
}
const OPENED = {
  evaluation_uuid: 'ev-1', conversation_uuid: 'conv-1', created: true, started: false, status: 'in_progress',
  item_name: 'NIH award fields', item_kind: 'search_set', document_mode: 'provided', documents: [{ uuid: 'd1', title: 'Award.pdf' }],
}

beforeEach(() => {
  vi.clearAllMocks()
  sessionStorage.clear()
  search = { token: 'tok' }
  auth = { user: { email: 'ra@other.test' }, loading: false, login: api.login, register: api.register }
  api.info.mockResolvedValue(INFO)
  api.open.mockResolvedValue(OPENED)
})

it('opens the evaluation chat once and parks its kickoff', async () => {
  render(<StrictMode><EvaluationAccept /></StrictMode>)
  await waitFor(() => expect(api.navigate).toHaveBeenCalled())
  expect(api.open).toHaveBeenCalledTimes(1)
  expect(api.open).toHaveBeenCalledWith('tok')
  const target = api.navigate.mock.calls[0][0]
  expect(target.search).toMatchObject({ mode: 'chat', conversation: 'conv-1' })
  expect(JSON.stringify(target.search)).not.toContain('tok')
  expect(takeEvaluationKickoff('conv-1')?.documentUuids).toEqual(['d1'])
})

it('resuming a started evaluation does not send the kickoff again', async () => {
  api.open.mockResolvedValue({ ...OPENED, created: false, started: true })
  render(<EvaluationAccept />)
  await waitFor(() => expect(api.navigate).toHaveBeenCalled())
  expect(takeEvaluationKickoff('conv-1')).toBeNull()
})

it('lets a signed-out person create an account with the invited email, then opens it', async () => {
  auth = { ...auth, user: null }
  render(<EvaluationAccept />)
  expect(await screen.findByText('NIH award fields')).toBeInTheDocument()
  expect(screen.getByText('Try it on a recent award.')).toBeInTheDocument()
  expect(screen.getByLabelText('Email')).toHaveValue('ra@other.test')
  expect(api.open).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('Create a password'), { target: { value: 'Secret123' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create account & start' }))
  await waitFor(() => expect(api.register).toHaveBeenCalledWith('ra@other.test', 'ra@other.test', 'Secret123', 'Rae'))
})

it('says so when the link is no longer valid', async () => {
  api.info.mockRejectedValue(new Error('This evaluation link was turned off.'))
  render(<EvaluationAccept />)
  expect(await screen.findByRole('alert')).toHaveTextContent('was turned off')
  expect(api.open).not.toHaveBeenCalled()
})

it('an expired link lets someone who already started sign in to resume', async () => {
  auth = { ...auth, user: null }
  api.info.mockResolvedValue({ ...INFO, expired: true })
  render(<EvaluationAccept />)
  expect(await screen.findByRole('status')).toHaveTextContent('If you already started this evaluation, sign in')
  expect(screen.queryByRole('button', { name: 'Create account' })).not.toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Secret123' } })
  fireEvent.click(screen.getByRole('button', { name: 'Sign in & continue' }))
  await waitFor(() => expect(api.login).toHaveBeenCalledWith('ra@other.test', 'Secret123'))
})

it('an expired link still opens for a signed-in person, so a started evaluation resumes', async () => {
  api.info.mockResolvedValue({ ...INFO, expired: true })
  api.open.mockResolvedValue({ ...OPENED, created: false, started: true })
  render(<EvaluationAccept />)
  await waitFor(() => expect(api.navigate).toHaveBeenCalled())
  expect(api.open).toHaveBeenCalledWith('tok')
})

it('tells a signed-out visitor what happens to their documents, before they sign up', async () => {
  auth = { ...auth, user: null }
  api.info.mockResolvedValue({ ...INFO, data_statement: 'Uploads stay in your own files. Our model host does not train on them.' })
  render(<EvaluationAccept />)
  expect(await screen.findByText('About your documents')).toBeInTheDocument()
  expect(screen.getByText('Uploads stay in your own files. Our model host does not train on them.')).toBeInTheDocument()
})

it('explains that no document upload is needed for a knowledge base evaluation with document_mode none', async () => {
  auth = { ...auth, user: null }
  api.info.mockResolvedValue({ ...INFO, item_name: 'NSF PAPPG Reference', item_kind: 'knowledge_base', item_kind_label: 'knowledge base', document_mode: 'none', document_count: 0 })
  render(<EvaluationAccept />)
  expect(await screen.findByText(/no document upload is needed/i)).toBeInTheDocument()
  expect(screen.getByText(/answers your questions using this knowledge base/i)).toBeInTheDocument()
})
