// 运行洞察的格式化与配色（纯函数；日期仅做展示，不做业务判断）。
export const INSIGHT_PALETTE = {
  teal: '#0e8478',
  blue: '#3b6fd9',
  violet: '#6b57d6',
  amber: '#b26a00',
  green: '#157347',
  coral: '#cf513d',
  sky: '#2b8fa8',
  slate: '#64748b',
}

export const OUTCOME_COLOR: Record<string, string> = {
  completed: INSIGHT_PALETTE.green,
  verbatim: INSIGHT_PALETTE.teal,
  failed: INSIGHT_PALETTE.coral,
  error: INSIGHT_PALETTE.coral,
  format_stall: INSIGHT_PALETTE.amber,
  empty: INSIGHT_PALETTE.violet,
  verification_incomplete: INSIGHT_PALETTE.sky,
  deadline_exceeded: INSIGHT_PALETTE.slate,
  max_steps: INSIGHT_PALETTE.slate,
  truncated: INSIGHT_PALETTE.slate,
}

export const ROLE_COLOR: Record<string, string> = {
  main: INSIGHT_PALETTE.teal,
  researcher: INSIGHT_PALETTE.blue,
  reviewer: INSIGHT_PALETTE.violet,
  tester: INSIGHT_PALETTE.amber,
  coder: INSIGHT_PALETTE.green,
  other: INSIGHT_PALETTE.slate,
}

export function outcomeColor(key: string): string {
  return OUTCOME_COLOR[String(key || '').toLowerCase()] || INSIGHT_PALETTE.slate
}
export function outcomeTone(key: string): 'good' | 'bad' | 'warn' | 'muted' {
  const k = String(key || '').toLowerCase()
  if (k === 'completed' || k === 'verbatim') return 'good'
  if (k === 'failed' || k === 'error') return 'bad'
  if (k === 'format_stall' || k === 'verification_incomplete') return 'warn'
  return 'muted'
}
export function roleColor(role: string): string {
  return ROLE_COLOR[String(role || '').toLowerCase()] || INSIGHT_PALETTE.slate
}
export function roleLabel(role: string): string {
  const map: Record<string, string> = {
    main: '主控', researcher: '检索专员', reviewer: '评审专员',
    tester: '验证专员', coder: '实现专员',
  }
  return map[String(role || '').toLowerCase()] || String(role || '专员')
}
export function providerLabel(provider: string): string {
  const p = String(provider || '').trim()
  if (!p || p === '未标注' || p === '?') return '未标注来源'
  const map: Record<string, string> = {
    opencode: 'OpenCode', fake: '仿真账本', mock: '本地模拟', stub: '存根',
    deepseek: 'DeepSeek', openai: 'OpenAI', anthropic: 'Anthropic', ollama: 'Ollama',
  }
  return map[p.toLowerCase()] || p
}

export function fmtInt(v: unknown): string {
  const n = Number(v || 0)
  return Number.isFinite(n) ? Math.round(n).toLocaleString('en-US') : '0'
}

export function fmtCompact(v: unknown): string {
  const n = Number(v || 0)
  if (!Number.isFinite(n) || n <= 0) return '0'
  if (n >= 1e9) return (n / 1e9).toFixed(2) + 'B'
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M'
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k'
  return String(Math.round(n))
}

export function fmtPct(part: unknown, total: unknown, digits = 1): string {
  const p = Number(part || 0)
  const t = Number(total || 0)
  if (!t) return '0%'
  const val = (p / t) * 100
  if (val > 0 && val < 0.1) return '<0.1%'
  return val.toFixed(digits) + '%'
}

/** 秒级平均：3.48 秒；超过 1 分钟显示 38.6 分。 */
export function fmtAvg(ms: unknown): string {
  const n = Number(ms || 0)
  if (n < 60000) return (n / 1000).toFixed(2) + ' 秒'
  if (n < 3600000) return (n / 60000).toFixed(1) + ' 分'
  return (n / 3600000).toFixed(1) + ' 小时'
}

/** 长时长：38 分 33 秒 / 2 小时 14 分。 */
export function fmtDuration(ms: unknown): string {
  const n = Math.max(0, Math.round(Number(ms || 0)))
  if (n < 1000) return n + ' 毫秒'
  if (n < 60000) return (n / 1000).toFixed(1) + ' 秒'
  if (n < 3600000) {
    const m = Math.floor(n / 60000)
    const s = Math.round((n % 60000) / 1000)
    return m + ' 分 ' + s + ' 秒'
  }
  const h = Math.floor(n / 3600000)
  const m = Math.round((n % 3600000) / 60000)
  return h + ' 小时 ' + m + ' 分'
}

/** 图表轴/标题里的短时长：860ms / 3.48s / 38.6m / 1.2h。 */
export function fmtShortDuration(ms: unknown): string {
  const n = Number(ms || 0)
  if (n < 1000) return Math.round(n) + 'ms'
  if (n < 60000) return (n / 1000).toFixed(2) + 's'
  if (n < 3600000) return (n / 60000).toFixed(1) + 'm'
  return (n / 3600000).toFixed(1) + 'h'
}

/** 2026-11-28T16:25:05 -> 11-28 16:25；带 Z / 偏移的 ISO 时间按本地时区显示。 */
export function fmtTs(ts: unknown): string {
  const s = String(ts || '')
  // 委派节点的 last_seen 是 UTC ISO（...07:37:04.627+00:00），主会话 updated_at 是本地无时区串。
  // 只对显式带时区的值做本地化，避免把历史里“本来就是本地墙钟”的时间误移 8 小时。
  if (/(?:[zZ]|[+-]\d{2}:?\d{2})$/.test(s)) {
    const d = new Date(s)
    if (!Number.isNaN(d.getTime())) {
      const p = (n: number) => String(n).padStart(2, '0')
      return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes())
    }
  }
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/)
  if (!m) return s.slice(0, 16)
  return m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5]
}

/** 项目档案里“其它会话的归档子 Agent”数量：按 agent_id 取当前花名册之外的成员，不能直接 roster.count - 1。 */
export function countArchivedAgents(
  rosterItems: ReadonlyArray<{ agent_id?: string; is_main?: boolean }> | null | undefined,
  currentItems: ReadonlyArray<{ agent_id?: string; is_main?: boolean }> | null | undefined,
): number {
  const currentIds = new Set((currentItems || []).map(a => String(a.agent_id || '')).filter(Boolean))
  const archived = new Set<string>()
  for (const a of rosterItems || []) {
    const id = String(a.agent_id || '')
    if (!id || a.is_main || currentIds.has(id)) continue
    archived.add(id)
  }
  return archived.size
}

export function fmtDate(ts: unknown): string {
  const s = String(ts || '')
  const m = s.match(/^\d{4}-(\d{2})-(\d{2})/)
  return m ? m[1] + '-' + m[2] : s.slice(5, 10)
}

export function shortSessionId(sid: unknown): string {
  const s = String(sid || '')
  if (s.length <= 20) return s || '—'
  return s.slice(0, 13) + '…' + s.slice(-4)
}

/** 相对时间：刚刚 / 12 分钟前 / 3 小时前 / 2 天前 / 3 个月前。 */
export function fmtAgo(ts: unknown, now = Date.now()): string {
  const s = String(ts || '')
  if (!s) return '未记录'
  const d = new Date(s)
  if (Number.isNaN(d.getTime())) return s.slice(0, 16)
  const delta = Math.max(0, now - d.getTime())
  if (delta < 60000) return '刚刚'
  if (delta < 3600000) return Math.floor(delta / 60000) + ' 分钟前'
  if (delta < 86400000) return Math.floor(delta / 3600000) + ' 小时前'
  if (delta < 30 * 86400000) return Math.floor(delta / 86400000) + ' 天前'
  if (delta < 365 * 86400000) return Math.floor(delta / (30 * 86400000)) + ' 个月前'
  return Math.floor(delta / (365 * 86400000)) + ' 年前'
}

/** 从日志取一行可读摘要（去掉首尾空白，压缩换行）。 */
export function snippet(text: unknown, max = 160): string {
  const s = String(text || '').replace(/\s+/g, ' ').trim()
  if (s.length <= max) return s
  return s.slice(0, max - 1) + '…'
}
