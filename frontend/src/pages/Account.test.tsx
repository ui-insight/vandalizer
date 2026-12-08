import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react'
import Account from './Account'

const mockUpdateProfile = vi.fn()
const mockGetApiTokenStatus = vi.fn()
const mockRefreshUser = vi.fn()
const mockGetPreferences = vi.fn()
const mockSavePreferences = vi.fn()
const mockGetMemory = vi.fn()

// Stable references: Account's mount effect depends on `user`, so a fresh
// object each render would re-run the effect and clobber typed input.
const mockUser = { user_id: 'testuser', email: 'old@example.com', name: 'Test User', is_admin: false, sso_provider: null as string | null }
const mockSsoUser = { ...mockUser, sso_provider: 'saml' }
const mockAuthValue = { user: mockUser, refreshUser: mockRefreshUser }

vi.mock('../api/obligations', () => ({
  getInbox: vi.fn().mockResolvedValue({ items: [], inbox_hidden: false }),
  setInboxHidden: vi.fn(),
  getReminderSettings: vi.fn().mockResolvedValue({ settings: { bell: true, email: false, days_before: [14, 3], on_due: true, overdue: true, weekly_summary: false, team_projects: false }, team_admin: false }),
  updateReminderSettings: vi.fn(),
}))
vi.mock('../hooks/useAuth', () => ({
  useAuth: () => mockAuthValue,
}))

vi.mock('../components/shared/useConfirm', () => ({
  useConfirm: () => vi.fn().mockResolvedValue(true),
}))

vi.mock('../components/layout/PageLayout', () => ({
  PageLayout: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}))

vi.mock('../api/auth', () => ({
  updateProfile: (data: unknown) => mockUpdateProfile(data),
  generateApiToken: vi.fn(),
  revokeApiToken: vi.fn(),
  getApiTokenStatus: () => mockGetApiTokenStatus(),
  getEmailPreferences: () => mockGetPreferences(),
  updateEmailPreferences: (prefs: Record<string, boolean>) => mockSavePreferences(prefs),
}))

vi.mock('../api/chat', () => ({ getUserMemory: () => mockGetMemory(), clearUserMemory: vi.fn() }))

beforeEach(() => {
  mockGetPreferences.mockReset().mockResolvedValue({ onboarding: true, nudges: false, announcements: true })
  mockSavePreferences.mockReset()
  mockGetMemory.mockReset().mockResolvedValue({ extractions: [], workflows: [], kbs: [] })
  mockAuthValue.user = mockUser
  mockUpdateProfile.mockReset()
  mockRefreshUser.mockReset()
  mockGetApiTokenStatus.mockReset()
  mockGetApiTokenStatus.mockResolvedValue({ has_token: false, created_at: null })
})

describe('Account — email change re-authentication', () => {
  it('hides the current-password field until the email is edited', () => {
    render(<Account />)
    expect(screen.queryByLabelText('Current Password')).not.toBeInTheDocument()
  })

  it('reveals the current-password field when the email changes', () => {
    render(<Account />)
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@example.com' } })
    expect(screen.getByLabelText('Current Password')).toBeInTheDocument()
  })

  it('blocks saving an email change with no password and does not call the API', () => {
    render(<Account />)
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@example.com' } })
    fireEvent.click(screen.getByRole('button', { name: /save profile/i }))
    expect(mockUpdateProfile).not.toHaveBeenCalled()
    expect(screen.getByText(/current password to change your email/i)).toBeInTheDocument()
  })

  it('sends current_password when the email is changed with a password', async () => {
    mockUpdateProfile.mockResolvedValueOnce({})
    render(<Account />)
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@example.com' } })
    fireEvent.change(screen.getByLabelText('Current Password'), { target: { value: 'hunter2' } })
    fireEvent.click(screen.getByRole('button', { name: /save profile/i }))
    await waitFor(() => expect(mockUpdateProfile).toHaveBeenCalledWith({
      name: 'Test User',
      email: 'new@example.com',
      current_password: 'hunter2',
    }))
  })

  it('does not require a password for a name-only change', async () => {
    mockUpdateProfile.mockResolvedValueOnce({})
    render(<Account />)
    fireEvent.change(screen.getByLabelText('Display Name'), { target: { value: 'Renamed' } })
    fireEvent.click(screen.getByRole('button', { name: /save profile/i }))
    await waitFor(() => expect(mockUpdateProfile).toHaveBeenCalledWith({
      name: 'Renamed',
      email: 'old@example.com',
    }))
    expect(screen.queryByLabelText('Current Password')).not.toBeInTheDocument()
  })

  it('surfaces the backend error message on a rejected email change', async () => {
    mockUpdateProfile.mockRejectedValueOnce(new Error('Incorrect password.'))
    render(<Account />)
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@example.com' } })
    fireEvent.change(screen.getByLabelText('Current Password'), { target: { value: 'wrong' } })
    fireEvent.click(screen.getByRole('button', { name: /save profile/i }))
    await waitFor(() => expect(screen.getByText('Incorrect password.')).toBeInTheDocument())
  })
})

describe('Account — SSO-managed email', () => {
  it('disables the email field and explains why', () => {
    mockAuthValue.user = mockSsoUser
    render(<Account />)
    expect(screen.getByLabelText('Email')).toBeDisabled()
    expect(screen.getByText(/managed by your sign-in provider/i)).toBeInTheDocument()
  })

  it('omits email from the save payload for SSO-linked accounts', async () => {
    mockAuthValue.user = mockSsoUser
    mockUpdateProfile.mockResolvedValueOnce({})
    render(<Account />)
    fireEvent.change(screen.getByLabelText('Display Name'), { target: { value: 'Renamed' } })
    fireEvent.click(screen.getByRole('button', { name: /save profile/i }))
    await waitFor(() => expect(mockUpdateProfile).toHaveBeenCalledWith({ name: 'Renamed' }))
    expect(screen.queryByLabelText('Current Password')).not.toBeInTheDocument()
  })
})


describe('Account recovery', () => {
  it('does not invent preferences after a failed load and supports retry', async () => {
    mockGetPreferences.mockRejectedValueOnce(new Error('Preferences unavailable'))
    render(<Account />)
    await screen.findByRole('button', { name: 'Retry email preferences' })
    // The email-preference checkboxes; the Home inbox setting (#999) loads separately.
    expect(screen.queryByRole('checkbox', { name: /Onboarding|Activity nudges|Product announcements/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Retry email preferences' }))
    expect(await screen.findByRole('checkbox', { name: /Activity nudges/ })).not.toBeChecked()
  })
  it('offers reference source alerts only to someone the server says receives them', async () => {
    render(<Account />)
    await screen.findByRole('checkbox', { name: /Activity nudges/ })
    expect(screen.queryByRole('checkbox', { name: /Reference source alerts/ })).toBeNull()
    cleanup()
    mockGetPreferences.mockResolvedValue({ onboarding: true, nudges: false, announcements: true, mcp_alerts: true })
    mockSavePreferences.mockResolvedValue({ onboarding: true, nudges: false, announcements: true, mcp_alerts: false })
    render(<Account />)
    const alerts = await screen.findByRole('checkbox', { name: /Reference source alerts/ })
    expect(alerts).toBeChecked()
    fireEvent.click(alerts)
    await waitFor(() => expect(mockSavePreferences).toHaveBeenCalledExactlyOnceWith({ mcp_alerts: false }))
    await waitFor(() => expect(screen.getByRole('checkbox', { name: /Reference source alerts/ })).not.toBeChecked())
  })
  it('serializes preference writes and visibly restores saved values after failure', async () => {
    let reject!: (error: Error) => void
    mockSavePreferences.mockImplementation(() => new Promise((_resolve, fail) => { reject = fail }))
    render(<Account />)
    const onboarding = await screen.findByRole('checkbox', { name: /Onboarding/ })
    fireEvent.click(onboarding)
    expect(screen.getByRole('checkbox', { name: /Activity nudges/ })).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox', { name: /Activity nudges/ }))
    expect(mockSavePreferences).toHaveBeenCalledTimes(1)
    reject(new Error('Preference service unavailable'))
    await screen.findByText(/last saved preferences have been restored/)
    expect(onboarding).toBeChecked()
    expect(screen.getByRole('checkbox', { name: /Activity nudges/ })).not.toBeChecked()
  })
  it('keeps failed memory and token reads distinct from empty states', async () => {
    mockGetMemory.mockRejectedValueOnce(new Error('Memory unavailable'))
    mockGetApiTokenStatus.mockRejectedValueOnce(new Error('Token status unavailable'))
    render(<Account />)
    await screen.findByRole('button', { name: 'Retry assistant memory' })
    await screen.findByRole('button', { name: 'Retry token status' })
    expect(screen.queryByText(/Nothing yet/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Generate API Token' })).toBeNull()
  })
})
