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

export interface DatasetLintReport {
  status: string
  passed: boolean
  dataset_id?: string
  dataset_version?: string
  counts: { cases: number; passed: number; failed: number; issues: number }
  annotation_quality?: Record<string, unknown>
  [key: string]: unknown
}

export interface AdjudicationCandidate {
  report: Record<string, unknown> & { passed?: boolean; annotation_content_sha256?: string }
  events: Record<string, unknown>[]
  forbidden_events: string[]
  notes?: string
  content_sha256?: string
  candidate?: Record<string, unknown>
}

export interface AdjudicationApplied {
  changed?: boolean
  case_id?: string
  action?: string
  gold_eligible?: boolean
  annotation_review?: Record<string, unknown>
  [key: string]: unknown
}

export interface BundleRow {
  name: string
  bytes: number
  path?: string
  sha256?: string
  summary?: Record<string, unknown>
}

export interface ReportRow {
  name: string
  has_html?: boolean
  dataset_id?: string
  dataset_version?: string
  cases?: number
  summary?: Record<string, unknown>
}

export interface ReviewFrame {
  requested_s: number
  actual_s: number
  labels: string[]
  image_b64: string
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
  caseFrames(
    caseId: string,
    maxFrames = 24,
  ): Promise<{ ok: boolean; case_id: string; duration_s?: number; frames: ReviewFrame[] }> {
    return request<{ ok: boolean; case_id: string; duration_s?: number; frames: ReviewFrame[] }>(
      `/api/video-review/cases/${encodeURIComponent(caseId)}/frames?max_frames=${maxFrames}`,
    )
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
  lint(): Promise<{ ok: boolean; lint: DatasetLintReport }> {
    return request<{ ok: boolean; lint: DatasetLintReport }>('/api/video-review/lint')
  },
  previewAdjudication(
    caseId: string,
    opts: { minReviewers?: number; minAgreement?: number; roundId?: string } = {},
  ): Promise<{ ok: boolean; adjudication: AdjudicationCandidate }> {
    const params = new URLSearchParams()
    if (opts.minReviewers != null) params.set('min_reviewers', String(opts.minReviewers))
    if (opts.minAgreement != null) params.set('min_agreement', String(opts.minAgreement))
    if (opts.roundId) params.set('round_id', opts.roundId)
    const query = params.toString() ? `?${params.toString()}` : ''
    return request<{ ok: boolean; adjudication: AdjudicationCandidate }>(
      `/api/video-review/adjudication/${encodeURIComponent(caseId)}${query}`,
    )
  },
  applyAdjudication(
    caseId: string,
    opts: { minReviewers?: number; minAgreement?: number; roundId?: string } = {},
  ): Promise<{ ok: boolean; applied: AdjudicationApplied }> {
    return postJsonWithSurface(
      `/api/video-review/adjudication/${encodeURIComponent(caseId)}/apply`,
      {
        min_reviewers: opts.minReviewers ?? 2,
        min_agreement: opts.minAgreement ?? 0.8,
        round_id: opts.roundId ?? null,
      },
    )
  },
  listBundles(): Promise<{ ok: boolean; bundles: BundleRow[] }> {
    return request<{ ok: boolean; bundles: BundleRow[] }>('/api/video-review/bundles')
  },
  exportBundle(): Promise<{ ok: boolean; bundle: BundleRow & { path: string; sha256: string } }> {
    return surfaceRequest('/api/video-review/bundles', { method: 'POST' })
  },
  verifyBundle(name: string): Promise<{ ok: boolean; verify: Record<string, unknown> }> {
    return surfaceRequest(
      `/api/video-review/bundles/${encodeURIComponent(name)}/verify`,
      { method: 'POST' },
    )
  },
  importBundle(name: string): Promise<{ ok: boolean; imported: { name: string; path: string } }> {
    return surfaceRequest(
      `/api/video-review/bundles/${encodeURIComponent(name)}/import`,
      { method: 'POST' },
    )
  },
  listReports(): Promise<{ ok: boolean; reports: ReportRow[] }> {
    return request<{ ok: boolean; reports: ReportRow[] }>('/api/video-review/reports')
  },
  createReport(roundId?: string): Promise<{ ok: boolean; report: ReportRow & { cases?: number } }> {
    const query = roundId ? `?round_id=${encodeURIComponent(roundId)}` : ''
    return surfaceRequest(`/api/video-review/reports${query}`, { method: 'POST' })
  },
  /** 报告 HTML 视图地址，用于在新标签页打开。 */
  reportHtmlUrl(name: string): string {
    return `/api/video-review/reports/${encodeURIComponent(name)}/html`
  },
}
