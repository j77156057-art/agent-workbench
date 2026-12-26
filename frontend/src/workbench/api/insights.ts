// 运行洞察 API（GET /api/insights/overview）：后端只读聚合 trace 账本 + 花名册 + 委派树 + 当前会话，
// 前端只拿聚合与最近 120 条趋势 / 最多 8 个最活跃子 Agent 实例，避免下载整本 trace 原文。
import { request } from './_base'

export interface InsightLayer {
  key: string; label: string; blocks: number; chars: number; turns: number
}
export interface InsightOutcome { key: string; label: string; count: number }
export interface InsightProvider {
  provider: string; model: string; turns: number; tokens: number
  prompt_tokens: number; completion_tokens: number; elapsed_ms: number; errors: number
}
export interface InsightAction {
  action: string; label: string; count: number; latency_ms: number; obs_chars: number
}
export interface InsightCategory { key: string; label: string; count: number; latency_ms: number }
export interface InsightTimelineTurn {
  turn_id: string; ts: string; provider: string; model: string
  elapsed_ms: number; llm_ms: number; orchestration_ms: number
  prompt_tokens: number; completion_tokens: number; total_tokens: number
  steps: number; outcome: string; outcome_label: string
  injected_chars: number; injected_blocks: number; error: string | null
}
export interface InsightInjectionPreview {
  layer_key: string; label: string; chars: number; text: string
}
export interface InsightTotals {
  turns: number; steps: number; model_replies: number; delegation_calls: number
  elapsed_ms: number; llm_ms: number; orchestration_ms: number
  errors: number; aborted: number; verified: number
  question_chars: number; final_chars: number; injection_chars: number
  injection_blocks: number; injection_turns: number
  tool_latency_ms: number; tool_obs_chars: number; tool_arg_chars: number
  avg_elapsed_ms: number
}
export interface InsightAgent {
  agent_id: string; name: string; role: string; role_label: string
  status: string; status_label: string; message_count: number
  last_active: string; session_id: string; is_main: boolean
  archive_source: string; chat_session_id: string; depth: number | null
}
export interface InsightDelegationNode {
  id: string; parent_id: string; role: string; task: string; depth: number; status: string; children: number
}
export interface InsightSubRun {
  ts: string; session_id: string; elapsed_ms: number; llm_ms: number; tokens: number
  steps: number; outcome: string; outcome_label: string; has_error: boolean
}
export interface InsightSubSession {
  session_id: string; turns: number; tokens: number; elapsed_ms: number
  steps: number; last_ts: string; outcome: string
}
export interface InsightToolCount {
  action: string; label: string; category: string; category_label: string; count: number
}
export interface InsightConversationTurn {
  index: number; turn_id: string; ts: string
  user_chars: number; assistant_chars: number
  actions: number; observations: number; thoughts: number; reflections: number
  events: number; observation_chars: number; thought_chars: number
  failed_observations: number; has_failure: boolean
  /** 本轮收尾保存的上下文快照（旧会话/未记录时缺省） */
  context_used_tokens?: number; context_window?: number; context_percent?: number; compact_percent?: number
}
/** 当前会话最近一条含用量的回合：新会话优先取逐轮快照，旧会话才回落到 trace 账本 */
export interface InsightTokenTurn {
  turn_id: string; ts: string; prompt_tokens: number; completion_tokens: number; total_tokens: number; elapsed_ms: number
  context_window?: number; prompt_budget?: number; percent?: number
  history_tokens?: number; compact_trigger_tokens?: number; compact_percent?: number; level?: string
  usage_source?: 'turn_snapshot' | 'ledger'
}
/** 当前对话自己的统计（只来自本会话 turns + turn traces；不含跨对话历史账本） */
export interface InsightConversation {
  session_id: string; title: string; turns: number
  user_chars: number; assistant_chars: number
  actions: number; observations: number; thoughts: number; reflections: number
  trace_events: number; observation_chars: number; thought_chars: number
  failed_observations: number; delegation_calls: number
  tool_counts: InsightToolCount[]
  categories: Array<{ key: string; label: string; count: number }>
  by_turn: InsightConversationTurn[]
  first_ts: string; last_ts: string
}
export interface InsightRoster {
  items: InsightAgent[]; count: number; restored_from_sessions: number
  other_project_sessions: number; source: string; error: string
}
export interface InsightOverview {
  ok: boolean
  generated_at: string
  scope: {
    limit: number; sampled_turns: number; ledger_turns: number; is_complete: boolean
    first_ts: string; last_ts: string
  }
  trace: {
    totals: InsightTotals
    tokens: { prompt: number; completion: number; cache_read: number; cache_creation: number; total: number }
    providers: InsightProvider[]
    outcomes: InsightOutcome[]
    injection: {
      turns: number; blocks: number; chars: number; layers: InsightLayer[]
      latest: { turn_id: string; ts: string; model: string; layers: InsightInjectionPreview[] } | null
    }
    tools: { total: number; by_action: InsightAction[]; by_category: InsightCategory[] }
    chars: { question: number; injection: number; tool_obs: number; tool_arg: number; final: number }
    timeline: InsightTimelineTurn[]
  }
  model: { provider: string; model: string; context_window: number }
  conversation: InsightConversation
  session: {
    session_id: string; turns: number; user_chars: number; assistant_chars: number; trace_steps: number; updated_at: string
    /** 当前会话最近一条含用量的回合：优先逐轮快照（usage_source=turn_snapshot），旧会话回落本会话账本；没有则 null */
    latest_token_turn?: InsightTokenTurn | null
  }
  fleet: {
    session_id: string
    /** 项目档案口径（include_restored=True）：当前主控 + 其它会话归档子 Agent，仅供历史范围 */
    roster: InsightRoster
    /** 当前对话真正的成员（include_restored=False）：主控 + 本会话委派树里的 Agent */
    current_roster: InsightRoster
    delegation: {
      nodes: InsightDelegationNode[]; pending_count: number; alerts_count: number
      limits: { max_depth?: number; max_branches?: number; max_children?: number }
      heartbeat: { interval_seconds?: number; stale_factor?: number }
      error: string
    }
    trace: {
      totals: { turns: number; sessions: number; tokens: number; elapsed_ms: number; llm_ms: number; steps: number; errors: number; avg_elapsed_ms: number }
      outcomes: InsightOutcome[]
      timeline: InsightSubRun[]
      top_sessions: InsightSubSession[]
    }
  }
}

export const insightsApi = {
  overview(limit = 1000, sessionId = ''): Promise<InsightOverview> {
    const qs = new URLSearchParams()
    qs.set('limit', String(limit))
    if (sessionId) qs.set('session_id', sessionId)
    return request<InsightOverview>('/api/insights/overview?' + qs.toString())
  },
}
