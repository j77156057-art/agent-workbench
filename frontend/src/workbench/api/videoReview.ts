// 视频审核网页入口：看板与审核投票。
// 写操作（投票 / 建轮 / 关轮）携带 X-DocMind-Surface: workbench，后端据此放行。
import { request } from './_base'

export interface ReviewCaseRow {
  case_id: string
  annotation_kind: string
  annotation_sha256: string
  annotation_review: Record<string, unknown>
  gold_eligible: boolean
}

export interface CaseListResponse {
  schema_version: string
  dataset_id: string
  dataset_version: string
  dataset_hash: string
  cases: ReviewCaseRow[]
}

export interface EventVoteRow {
  name: string
  decisions: { confirm: number; correct: number; reject: number }
  accept_rate: number
  status: string
}

export interface AgreementResponse {
  case_id: string
  round_id: string
  reviewer_count: number
  reviewers: { reviewer_id: string; decision: string }[]
  events: EventVoteRow[]
  passed?: boolean
  [key: string]: unknown
}

export interface ReliabilityRow {
  reviewer_id: string
  ballots?: number
  accuracy?: number | null
  precision?: number | null
  recall?: number | null
  f1?: number | null
  timestamp_mae_s?: number | null
  assignment_completion_rate?: number | null
  [key: string]: unknown
}

export interface ReliabilityResponse {
  case_id: string
  reviewers: ReliabilityRow[]
  [key: string]: unknown
}

export interface RoundRow {
  round_id: string
  case_id: string
  status: string
  assigned_reviewers: string[]
  min_reviewers: number
  min_agreement: number
  created_at?: string
  [key: string]: unknown
}

export interface BallotEvent {
  name: string
  decision: 'confirm' | 'correct' | 'reject'
  timestamp_s?: number
  note?: string
}

export interface SubmitBallotPayload {
  case_id: string
  reviewer_id: string
  decision?: 'approve' | 'reject'
  events: BallotEvent[]
  forbidden_events?: string[]
  notes?: string
  round_id?: string | null
}

function surfaceRequest<T>(url: string, init: RequestInit): Promise<T> {
  const headers = new Headers(init.headers as HeadersInit | undefined)
  headers.set('X-DocMind-Surface', 'workbench')
  return request<T>(url, { ...init, headers })
}

function postJsonWithSurface<T>(url: string, payload: unknown): Promise<T> {
  return surfaceRequest<T>(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export const videoReviewApi = {
  listCases(): Promise<CaseListResponse> {
    return request<CaseListResponse>('/api/video-review/cases')
  },
  agreement(caseId: string, roundId?: string): Promise<AgreementResponse> {
    const query = roundId ? `?round_id=${encodeURIComponent(roundId)}` : ''
    return request<AgreementResponse>(
      `/api/video-review/agreement/${encodeURIComponent(caseId)}${query}`,
    )
  },
  reliability(caseId: string, roundId?: string): Promise<ReliabilityResponse> {
    const query = roundId ? `?round_id=${encodeURIComponent(roundId)}` : ''
    return request<ReliabilityResponse>(
      `/api/video-review/reliability/${encodeURIComponent(caseId)}${query}`,
    )
  },
  listRounds(caseId?: string): Promise<{ ok: boolean; rounds: RoundRow[] }> {
    const query = caseId ? `?case_id=${encodeURIComponent(caseId)}` : ''
    return request<{ ok: boolean; rounds: RoundRow[] }>(
      `/api/video-review/rounds${query}`,
    )
  },
  submitBallot(payload: SubmitBallotPayload): Promise<{ ok: boolean }> {
    return postJsonWithSurface('/api/video-review/ballots', payload)
  },
  createRound(payload: {
    case_id: string
    reviewers: string[]
    min_reviewers: number
    min_agreement: number
    created_by?: string
  }): Promise<{ ok: boolean; round: RoundRow }> {
    return postJsonWithSurface('/api/video-review/rounds', payload)
  },
  closeRound(roundId: string): Promise<{ ok: boolean; round: RoundRow }> {
    return surfaceRequest(
      `/api/video-review/rounds/${encodeURIComponent(roundId)}/close`,
      { method: 'POST' },
    )
  },
}
