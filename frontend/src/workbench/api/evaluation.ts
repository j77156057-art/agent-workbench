import { request } from './_base'

export interface EvalCheck {
  id: string
  kind: 'rule' | 'judge' | string
  status: 'passed' | 'failed' | 'error' | 'inconclusive' | string
  expected?: unknown
  observed_ref?: string
  evidence_refs?: string[]
  severity?: string
  reason_code?: string
  detail?: string
}

export interface EvalEvent {
  seq: number
  event_id: string
  type: string
  created_at: string
  payload?: Record<string, unknown>
}

export interface EvalResult {
  protocol_version: string
  eval_id: string
  case_id: string
  status: 'passed' | 'failed' | 'unscored' | 'error' | 'inconclusive'
  passed: boolean | null
  score: number | null
  checks: EvalCheck[]
  metrics?: Record<string, unknown>
  judge?: Record<string, unknown> | null
  baseline_diff?: Record<string, unknown> | null
  events?: EvalEvent[]
  request?: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface EvalRequest {
  subject_type: 'golden' | 'workflow'
  subject_ref?: string
  dataset_id?: string
  dataset_version?: string
  dataset_hash?: string
  case_id?: string
  subject_snapshot_hash?: string
  evaluator_id?: string
  evaluator_version?: string
  evaluator_kind?: string
  evaluator_config_hash?: string
  baseline_ref?: string
  thresholds?: Record<string, unknown>
  repo_commit?: string
  dirty_hash?: string
  tool_registry_hash?: string
  policy_pack_hash?: string
  model?: string
  sampling?: Record<string, unknown>
  prompt_hash?: string
  memory_scope?: string
  network_mode?: string
  sandbox_mode?: string
  record?: Record<string, unknown>
  state?: Record<string, unknown>
  use_judge?: boolean
  judge_provider?: string
  judge_model?: string
}

export const evaluationApi = {
  create(payload: EvalRequest): Promise<{ ok?: boolean; result?: EvalResult; error?: string }> {
    return request('/api/evals', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },
  list(limit = 50): Promise<{ ok?: boolean; items?: EvalResult[]; error?: string }> {
    return request(`/api/evals?${new URLSearchParams({ limit: String(limit) }).toString()}`)
  },
  get(evalId: string): Promise<{ ok?: boolean; result?: EvalResult; error?: string }> {
    return request(`/api/evals/${encodeURIComponent(evalId)}`)
  },
  events(evalId: string, after = 0): Promise<{ ok?: boolean; events?: EvalEvent[]; last_event_seq?: number; status?: string }> {
    return request(`/api/evals/${encodeURIComponent(evalId)}/events?${new URLSearchParams({ after: String(after) }).toString()}`)
  },
  datasets(): Promise<{ ok?: boolean; datasets?: Array<Record<string, unknown>> }> {
    return request('/api/evals/datasets')
  },
  baselines(): Promise<{ ok?: boolean; baselines?: Array<Record<string, unknown>> }> {
    return request('/api/evals/baselines')
  },
}
