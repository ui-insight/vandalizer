import { apiFetch } from './client'

/** Optional practice challenges: not graded, no credit, nothing saved. */
export interface PracticeChallenge {
  id: string
  title: string
  feature: string
  minutes: string
  summary: string
  steps: string[]
  check_looks_for: string
  clean_up: string
  available: boolean
  unavailable_reason: string
}
export interface PracticeChallengeList { note: string; challenges: PracticeChallenge[] }
export interface PracticeCheckResult { challenge_id: string; complete: boolean; feedback: string[]; saved: false; credit_awarded: false }

export function listPracticeChallenges() {
  return apiFetch<PracticeChallengeList>('/api/certification/practice')
}

export function checkPracticeChallenge(challengeId: string) {
  return apiFetch<PracticeCheckResult>(`/api/certification/practice/${encodeURIComponent(challengeId)}/check`)
}
