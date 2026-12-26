<script setup lang="ts">
// 运行洞察 · 上下文统计：把本机运行账本里的上下文注入、Token、字符规模、耗时与节奏摊开。
// 数据来自 GET /api/insights/overview 的真实聚合；没有任何造数兜底，空账本就显示空状态。
import { computed } from 'vue'
import type { ContextUsage } from '../../workbench/api'
import type { InsightOverview } from '../../workbench/api/insights'
import InsightDonut from './InsightDonut.vue'
import {
  INSIGHT_PALETTE, fmtAvg, fmtCompact, fmtDate, fmtDuration, fmtInt, fmtPct,
  fmtTs, outcomeColor, providerLabel, snippet,
} from '../insightsFormat'

const props = defineProps<{
  data: InsightOverview
  liveContext?: ContextUsage | null
  sessionTitle?: string
}>()

const tm = computed(() => props.data.trace)
const t = computed(() => props.data.trace.totals)
const tk = computed(() => props.data.trace.tokens)
const ch = computed(() => props.data.trace.chars)
const inj = computed(() => props.data.trace.injection)
const model = computed(() => props.data.model)
const sess = computed(() => props.data.session)
const scope = computed(() => props.data.scope)

const LAYER_COLORS: Record<string, string> = {
  rule: INSIGHT_PALETTE.teal, shared: INSIGHT_PALETTE.blue, legacy: INSIGHT_PALETTE.violet,
  project: INSIGHT_PALETTE.amber, hook: INSIGHT_PALETTE.green,
}
const PROVIDER_COLORS = [INSIGHT_PALETTE.teal, INSIGHT_PALETTE.violet, INSIGHT_PALETTE.blue, INSIGHT_PALETTE.amber, INSIGHT_PALETTE.sky]

const scopeLabel = computed(() => scope.value.is_complete
  ? '全账本 ' + fmtInt(t.value.turns) + ' 轮'
  : '最近 ' + fmtInt(t.value.turns) + ' / ' + fmtInt(scope.value.ledger_turns) + ' 轮')

const completedCount = computed(() => (tm.value.outcomes.find(o => o.key === 'completed') || { count: 0 }).count)

const kpis = computed(() => [
  {
    key: 'turns', tone: 'teal', label: '回答轮次', value: fmtInt(t.value.turns), unit: '轮',
    sub: scopeLabel.value + (scope.value.first_ts ? ' · ' + fmtDate(scope.value.first_ts) + ' 起' : ''),
  },
  {
    key: 'steps', tone: 'blue', label: '工具步骤', value: fmtInt(t.value.steps), unit: '步',
    sub: t.value.turns ? '每轮均 ' + (t.value.steps / t.value.turns).toFixed(2) + ' 步 · 委派 ' + fmtInt(t.value.delegation_calls) + ' 次' : '尚无工具调用',
  },
  {
    key: 'inject', tone: 'violet', label: '上下文注入', value: fmtInt(t.value.injection_turns), unit: '轮',
    sub: fmtInt(t.value.injection_blocks) + ' 块 · ' + fmtCompact(t.value.injection_chars) + ' 字符',
  },
  {
    key: 'reply', tone: 'green', label: '模型回复', value: fmtInt(t.value.model_replies), unit: '轮',
    sub: '完成 ' + fmtInt(completedCount.value) + ' · 异常 ' + fmtInt(t.value.errors),
  },
  {
    key: 'avg', tone: 'amber', label: '平均耗时', value: fmtAvg(t.value.avg_elapsed_ms), unit: '',
    sub: '累计 ' + fmtDuration(t.value.elapsed_ms),
  },
])

const layers = computed(() => inj.value.layers.map((l, i) => ({
  ...l, color: LAYER_COLORS[l.key] || INSIGHT_PALETTE.slate, width: 0, rank: i,
})))
const layerMax = computed(() => Math.max(1, ...inj.value.layers.map(l => l.chars)))
const layerViews = computed(() => layers.value.map(l => ({ ...l, width: Math.max(2, (l.chars / layerMax.value) * 100) })))
const avgInjectChars = computed(() => inj.value.turns ? Math.round(inj.value.chars / inj.value.turns) : 0)

const latest = computed(() => inj.value.latest)
const latestLayers = computed(() => {
  const src = latest.value ? latest.value.layers : []
  return src.map((l, i) => ({ ...l, color: LAYER_COLORS[l.layer_key] || PROVIDER_COLORS[i % PROVIDER_COLORS.length] }))
})

const CHAR_META = [
  { key: 'question', label: '提问正文', hint: '用户每轮提问的字符', color: INSIGHT_PALETTE.teal },
  { key: 'injection', label: '注入记忆', hint: '记忆分层拼进上下文的字符', color: INSIGHT_PALETTE.violet },
  { key: 'tool_obs', label: '工具观察', hint: '工具返回给模型的内容字符', color: INSIGHT_PALETTE.blue },
  { key: 'tool_arg', label: '工具入参', hint: '调用工具时传入的参数', color: INSIGHT_PALETTE.sky },
  { key: 'final', label: '回答正文', hint: '模型最终输出给用户的字符', color: INSIGHT_PALETTE.green },
] as const
const charRows = computed(() => {
  const c = ch.value
  const total = CHAR_META.reduce((s, m) => s + (c[m.key] || 0), 0)
  const max = Math.max(1, ...CHAR_META.map(m => c[m.key] || 0))
  return CHAR_META.map(m => ({
    ...m, value: c[m.key] || 0, pct: total ? (c[m.key] || 0) / total : 0,
    width: Math.max(1.5, ((c[m.key] || 0) / max) * 100),
  }))
})
const charTotal = computed(() => charRows.value.reduce((s, r) => s + r.value, 0))

const tokenSegs = computed(() => [
  { label: '输入 Prompt', value: tk.value.prompt, color: INSIGHT_PALETTE.teal },
  { label: '输出 Completion', value: tk.value.completion, color: INSIGHT_PALETTE.blue },
  { label: '缓存读取', value: tk.value.cache_read, color: INSIGHT_PALETTE.amber },
  { label: '缓存写入', value: tk.value.cache_creation, color: INSIGHT_PALETTE.violet },
].filter(s => s.value > 0))
const tokenLegend = computed(() => [
  { label: '输入 Prompt', hint: '送入模型的提示词 tokens', value: tk.value.prompt, color: INSIGHT_PALETTE.teal },
  { label: '输出 Completion', hint: '模型生成的回答 tokens', value: tk.value.completion, color: INSIGHT_PALETTE.blue },
  { label: '缓存读取', hint: '命中提示词缓存的 tokens', value: tk.value.cache_read, color: INSIGHT_PALETTE.amber },
  { label: '缓存写入', hint: '首次写入提示词缓存的 tokens', value: tk.value.cache_creation, color: INSIGHT_PALETTE.violet },
])
const providerRows = computed(() => {
  const list = props.data.trace.providers
  const max = Math.max(1, ...list.map(p => p.tokens))
  return list.slice(0, 5).map((p, i) => ({
    ...p, color: PROVIDER_COLORS[i % PROVIDER_COLORS.length],
    width: Math.max(2, (p.tokens / max) * 100),
    pct: tk.value.total ? p.tokens / tk.value.total : 0,
  }))
})
const TOOL_CAT_COLORS: Record<string, string> = {
  inspect: INSIGHT_PALETTE.teal, edit: INSIGHT_PALETTE.violet, exec: INSIGHT_PALETTE.blue,
  delegate: INSIGHT_PALETTE.green, other: INSIGHT_PALETTE.amber,
}
const toolCats = computed(() => {
  const list = props.data.trace.tools.by_category || []
  const max = Math.max(1, ...list.map(c => c.count))
  return list.map(c => ({
    ...c, color: TOOL_CAT_COLORS[c.key] || INSIGHT_PALETTE.slate,
    width: Math.max(3, (c.count / max) * 100),
  }))
})

const modelMs = computed(() => t.value.llm_ms)
const toolMs = computed(() => Math.min(t.value.tool_latency_ms, Math.max(0, t.value.elapsed_ms - modelMs.value)))
const otherMs = computed(() => Math.max(0, t.value.elapsed_ms - modelMs.value - toolMs.value))
const timeSegs = computed(() => [
  { label: '模型调用', value: modelMs.value, color: INSIGHT_PALETTE.teal },
  { label: '工具执行', value: toolMs.value, color: INSIGHT_PALETTE.blue },
  { label: '编排与等待', value: otherMs.value, color: INSIGHT_PALETTE.amber },
].filter(s => s.value > 0))
const timeLegend = computed(() => [
  { label: '模型调用', hint: '各轮 llm_ms 累计（等待 + 思考/生成）', value: modelMs.value, color: INSIGHT_PALETTE.teal },
  { label: '工具执行', hint: '工具步骤自身的耗时合计', value: toolMs.value, color: INSIGHT_PALETTE.blue },
  { label: '编排与等待', hint: '总耗时中扣除模型与工具后的其余时间', value: otherMs.value, color: INSIGHT_PALETTE.amber },
])
const peakElapsed = computed(() => Math.max(0, ...tm.value.timeline.map(r => r.elapsed_ms)))
const outcomeRows = computed(() => {
  const total = tm.value.outcomes.reduce((s, o) => s + o.count, 0) || 1
  return tm.value.outcomes.map(o => ({ ...o, pct: (o.count / total) * 100, color: outcomeColor(o.key) }))
})
const timelineOutcomes = computed(() => {
  const map = new Map<string, { key: string; label: string; count: number; color: string }>()
  for (const r of tm.value.timeline) {
    const key = r.outcome || 'unknown'
    const slot = map.get(key) || { key, label: r.outcome_label || key, count: 0, color: outcomeColor(key) }
    slot.count += 1
    map.set(key, slot)
  }
  return Array.from(map.values()).sort((a, b) => b.count - a.count)
})

const bars = computed(() => {
  const rows = tm.value.timeline || []
  const max = Math.max(1, ...rows.map(r => r.elapsed_ms))
  return rows.map(r => ({
    ...r,
    height: Math.max(4, Math.round((r.elapsed_ms / max) * 100)),
    color: outcomeColor(r.outcome),
    tip: fmtTs(r.ts) + ' · ' + (r.model || providerLabel(r.provider)) + ' · ' + fmtDuration(r.elapsed_ms)
      + ' · ' + fmtInt(r.total_tokens) + ' tokens · ' + (r.outcome_label || r.outcome)
      + (r.error ? ' · ' + snippet(r.error, 70) : ''),
  }))
})
const timelineMeta = computed(() => {
  const rows = tm.value.timeline || []
  if (!rows.length) return '暂无回合记录'
  return '最近 ' + rows.length + ' / ' + fmtInt(t.value.turns) + ' 轮 · 峰值 ' + fmtDuration(peakElapsed.value)
})

// 当前上下文：优先实时 SSE 快照；刷新后只用**当前会话自己**账本里最近一条含 token 用量的回合，
// 没有就显示等待快照（不能拿别的会话的历史账本回合冒充当前会话占用）。
const live = computed(() => props.liveContext || null)
const liveActive = computed(() => !!(live.value && live.value.used_tokens > 0 && live.value.context_window > 0))
const lastTokenTurn = computed(() => {
  const own = props.data.session.latest_token_turn
  if (own && (own.prompt_tokens > 0 || own.completion_tokens > 0)) return own
  return null
})
const savedUsage = computed(() => lastTokenTurn.value?.usage_source === 'turn_snapshot')
const ctxWindow = computed(() => {
  if (liveActive.value && live.value) return live.value.context_window
  const savedWindow = Number(lastTokenTurn.value?.context_window || 0)
  return savedWindow > 0 ? savedWindow : (model.value.context_window || 0)
})
const ctxUsed = computed(() => liveActive.value && live.value ? live.value.used_tokens : (lastTokenTurn.value ? lastTokenTurn.value.prompt_tokens : 0))
const ctxPct = computed(() => ctxWindow.value > 0 ? Math.max(0, Math.min(100, (ctxUsed.value / ctxWindow.value) * 100)) : 0)
const ctxBadge = computed(() => liveActive.value ? '实时快照' : lastTokenTurn.value ? (savedUsage.value ? '已保存用量' : '账本最近回合') : sess.value.turns > 0 ? '等待实时快照' : '等待首个回合')
const ctxCaption = computed(() => {
  if (liveActive.value && live.value) {
    const parts = ['本轮已用 ' + fmtInt(live.value.used_tokens) + ' tokens']
    if (typeof live.value.history_tokens === 'number') parts.push('历史 ' + fmtInt(live.value.history_tokens) + ' tokens')
    if (typeof live.value.compact_percent === 'number') parts.push('压缩线 ' + Math.round(live.value.compact_percent) + '%')
    return parts.join(' · ')
  }
  if (lastTokenTurn.value) {
    const t = lastTokenTurn.value
    if (savedUsage.value) {
      const parts = ['最近一轮收尾时保存的上下文占用（' + fmtTs(t.ts) + '）',
        '已用 ' + fmtInt(t.prompt_tokens) + ' / 窗口 ' + fmtInt(ctxWindow.value) + ' tokens']
      if (typeof t.percent === 'number') parts.push('预算 ' + t.percent + '%')
      if (typeof t.compact_percent === 'number') parts.push('压缩线 ' + t.compact_percent + '%')
      return parts.join(' · ') + '。生成中仍优先显示实时快照；快照只含数字用量，不含正文。'
    }
    return '刷新后没有实时快照，展示当前会话最近一条含用量的账本回合（' + fmtTs(t.ts) + '）的 prompt 规模。'
  }
  if (sess.value.turns > 0) {
    return '当前会话已记录 ' + fmtInt(sess.value.turns) + ' 轮，但历史轮次没有保存用量快照；下一轮作答完成后会写入本轮上下文占用。这里不估算、不补造旧轮数字。'
  }
  return '当前会话还没有带 token 用量的回合；发起一次提问后，这里会出现实时占用，收尾后保存为逐轮快照。'
})
const sessionSummary = computed(() => [
  { label: '会话轮次', value: fmtInt(sess.value.turns), unit: '轮' },
  { label: '提问正文', value: fmtCompact(sess.value.user_chars), unit: '字符' },
  { label: '回答正文', value: fmtCompact(sess.value.assistant_chars), unit: '字符' },
  { label: '轨迹事件', value: fmtInt(sess.value.trace_steps), unit: '条' },
])
const modelLine = computed(() => {
  const m = model.value
  const p = providerLabel(m.provider)
  return (m.model || '未配置模型') + (m.provider ? ' · ' + p : '') + (m.context_window ? ' · 窗口 ' + fmtInt(m.context_window) + ' tokens' : '')
})
</script>

<template>
  <div class="ins-tab ins-context">
    <div class="ins-kpis">
      <article v-for="k in kpis" :key="k.key" class="ins-kpi" :class="'tone-' + k.tone">
        <div class="ins-kpi-head">
          <span class="ins-kpi-ico" aria-hidden="true">
            <svg v-if="k.key === 'turns'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11.5a8 8 0 0 1-8 8H5l-3 2 1.8-5A8 8 0 1 1 20 11.5Z" /><path d="M8 10h8M8 14h5" /></svg>
            <svg v-else-if="k.key === 'steps'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m14.7 6.3 3 3M5 19l3.2-1 10.9-10.9a2.1 2.1 0 0 0-3-3L5.2 15 4 19Z" /></svg>
            <svg v-else-if="k.key === 'inject'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 9 5-9 5-9-5 9-5ZM3 12l9 5 9-5M3 16l9 5 9-5" /></svg>
            <svg v-else-if="k.key === 'reply'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3.2 14 9l5.8 2-5.8 2L12 18.8 10 13l-5.8-2L10 9l2-5.8Z" /></svg>
            <svg v-else viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></svg>
          </span>
          <span class="ins-kpi-label">{{ k.label }}</span>
        </div>
        <div class="ins-kpi-value">{{ k.value }}<small v-if="k.unit">{{ k.unit }}</small></div>
        <div class="ins-kpi-sub">{{ k.sub }}</div>
      </article>
    </div>

    <div class="ins-grid ins-grid-main">
      <section class="ins-card ins-inject-card" aria-labelledby="ins-inject-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-violet" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 9 5-9 5-9-5 9-5ZM3 12l9 5 9-5M3 16l9 5 9-5" /></svg>
            </span>
            <div><h3 id="ins-inject-title">上下文注入</h3><p>每轮真正拼进提示词的记忆分层与字符规模</p></div>
          </div>
          <span class="ins-chip">{{ fmtInt(inj.blocks) }} 块 · {{ fmtInt(inj.turns) }} 轮</span>
        </header>
        <div class="ins-triple">
          <div><span>注入覆盖</span><strong>{{ fmtInt(inj.turns) }}<small> / {{ fmtInt(t.turns) }} 轮</small></strong></div>
          <div><span>注入字符</span><strong>{{ fmtCompact(inj.chars) }}<small> 字</small></strong></div>
          <div><span>平均每次注入</span><strong>{{ fmtCompact(avgInjectChars) }}<small> 字</small></strong></div>
        </div>
        <div class="ins-layer-list">
          <div v-for="l in layerViews" :key="l.key" class="ins-layer-row">
            <span class="ins-swatch" :style="{ background: l.color }"></span>
            <span class="ins-layer-name">{{ l.label }}</span>
            <span class="ins-layer-meta">{{ fmtInt(l.blocks) }} 块 · {{ fmtInt(l.turns) }} 轮 · {{ fmtCompact(l.chars) }} 字</span>
            <div class="ins-track"><i :style="{ width: l.width + '%', background: l.color }"></i></div>
          </div>
          <p v-if="!layerViews.length" class="ins-empty">账本里还没有注入记录。发起一次带记忆的问答后会出现在这里。</p>
        </div>
        <div v-if="latest" class="ins-latest">
          <div class="ins-latest-head">
            <span class="ins-latest-title">最近一次注入快照</span>
            <span class="ins-latest-meta">{{ fmtTs(latest.ts) }} · {{ latest.model || '未记录模型' }} · {{ latest.layers.length }} 层</span>
          </div>
          <div class="ins-latest-chips">
            <span v-for="l in latestLayers" :key="l.layer_key" class="ins-mini-chip">
              <i class="ins-dot" :style="{ background: l.color }"></i>{{ l.label }} {{ fmtCompact(l.chars) }}
            </span>
          </div>
          <div class="ins-latest-preview" tabindex="0" aria-label="最近一次注入文本摘要">
            <div v-for="l in latestLayers" :key="l.layer_key" class="ins-latest-line">
              <i class="ins-dot" :style="{ background: l.color }"></i>
              <b>{{ l.label }}</b>
              <span>{{ snippet(l.text, 150) }}</span>
            </div>
          </div>
        </div>
        <p v-else class="ins-empty ins-latest-empty">还没有可展示的注入快照；历史账本升级或记忆关闭时会出现空状态。</p>
      </section>

      <section class="ins-card ins-char-card" aria-labelledby="ins-char-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-teal" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 19V9m7 10V4m7 15v-7" /><path d="M3 21h18" /></svg>
            </span>
            <div><h3 id="ins-char-title">输入 / 输出规模</h3><p>按实际字符长度统计 · 非 token 估算</p></div>
          </div>
          <span class="ins-chip">{{ fmtCompact(charTotal) }} 字</span>
        </header>
        <div class="ins-char-list">
          <div v-for="row in charRows" :key="row.key" class="ins-char-row" :title="row.hint">
            <div class="ins-char-row-head">
              <span class="ins-swatch" :style="{ background: row.color }"></span>
              <span class="ins-char-name">{{ row.label }}</span>
              <strong>{{ fmtCompact(row.value) }}</strong>
              <span class="ins-char-pct">{{ (row.pct * 100).toFixed(1) }}%</span>
            </div>
            <div class="ins-track"><i :style="{ width: row.width + '%', background: row.color }"></i></div>
          </div>
        </div>
        <div class="ins-callout">
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 7.8v.4" /></svg>
          <span>注入记忆占全部字符的 {{ fmtPct(ch.injection, charTotal) }}；工具观察 {{ fmtCompact(ch.tool_obs) }} 字来自 {{ fmtInt(t.steps) }} 步工具调用。</span>
        </div>
        <div class="ins-subblock ins-tool-block">
          <div class="ins-subhead"><span>工具调用 · {{ fmtInt(t.steps) }} 步</span><span>步骤耗时合计 {{ fmtDuration(t.tool_latency_ms) }}</span></div>
          <div v-if="toolCats.length" class="ins-role-list">
            <div v-for="c in toolCats" :key="c.key" class="ins-role-row">
              <span class="ins-swatch" :style="{ background: c.color }"></span>
              <span class="ins-role-name">{{ c.label }}</span>
              <div class="ins-track"><i :style="{ width: c.width + '%', background: c.color }"></i></div>
              <strong>{{ fmtInt(c.count) }}</strong>
            </div>
          </div>
          <p v-else class="ins-empty">账本里还没有工具步骤；纯对话轮次不会产生工具调用。</p>
          <p v-if="t.steps" class="ins-hint">工具入参 {{ fmtCompact(ch.tool_arg) }} 字 · 观察 {{ fmtCompact(ch.tool_obs) }} 字 · 委派子 Agent {{ fmtInt(t.delegation_calls) }} 次（来自步骤 action=delegate）</p>
        </div>
      </section>
    </div>

    <div class="ins-grid ins-grid-even">
      <section class="ins-card ins-token-card" aria-labelledby="ins-token-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-teal" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></svg>
            </span>
            <div><h3 id="ins-token-title">Token 统计</h3><p>运行账本里的 prompt / completion 实际用量</p></div>
          </div>
          <span class="ins-chip">共 {{ fmtCompact(tk.total) }} · {{ fmtInt(t.turns) }} 轮</span>
        </header>
        <div class="ins-donut-row">
          <InsightDonut
            :segments="tokenSegs" :size="164" :thickness="16" :gap="5"
            :center-value="fmtCompact(tk.total)" center-label="tokens · 输入+输出"
            aria-label="Token 构成环形图"
          />
          <div class="ins-legend">
            <div v-for="row in tokenLegend" :key="row.label" class="ins-legend-row" :title="row.hint">
              <span class="ins-swatch" :style="{ background: row.color }"></span>
              <div class="ins-legend-copy"><strong>{{ row.label }}</strong><small>{{ row.hint }}</small></div>
              <span class="ins-legend-val">{{ fmtInt(row.value) }}<small>{{ fmtPct(row.value, tk.total) }}</small></span>
            </div>
          </div>
        </div>
        <div class="ins-subblock">
          <div class="ins-subhead"><span>按模型来源</span><span>tokens · 轮次</span></div>
          <div v-if="providerRows.length" class="ins-provider-list">
            <div v-for="p in providerRows" :key="p.provider + p.model" class="ins-provider-row" :title="'模型：' + (p.model || '未记录')">
              <span class="ins-provider-name">{{ providerLabel(p.provider) }}<small>{{ p.model || '未记录模型' }}</small></span>
              <div class="ins-track"><i :style="{ width: p.width + '%', background: p.color }"></i></div>
              <span class="ins-provider-num">{{ fmtCompact(p.tokens) }}<small>{{ fmtInt(p.turns) }} 轮</small></span>
            </div>
          </div>
          <p v-else class="ins-empty">还没有模型用量记录。</p>
          <p v-if="!tk.total" class="ins-hint">当前账本里的回合都没有回报 token 用量（例如纯本地模拟 / 失败请求）。这不会用估算数补齐。</p>
        </div>
      </section>

      <section class="ins-card ins-time-card" aria-labelledby="ins-time-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-amber" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></svg>
            </span>
            <div><h3 id="ins-time-title">耗时统计</h3><p>模型调用 / 工具执行 / 编排等待的耗时构成</p></div>
          </div>
          <span class="ins-chip">平均 {{ fmtAvg(t.avg_elapsed_ms) }}</span>
        </header>
        <div class="ins-donut-row">
          <InsightDonut
            :segments="timeSegs" :size="164" :thickness="16" :gap="5"
            :center-value="fmtAvg(t.elapsed_ms)" center-label="累计耗时"
            aria-label="耗时构成环形图"
          />
          <div class="ins-legend">
            <div v-for="row in timeLegend" :key="row.label" class="ins-legend-row" :title="row.hint">
              <span class="ins-swatch" :style="{ background: row.color }"></span>
              <div class="ins-legend-copy"><strong>{{ row.label }}</strong><small>{{ row.hint }}</small></div>
              <span class="ins-legend-val">{{ fmtDuration(row.value) }}<small>{{ fmtPct(row.value, t.elapsed_ms) }}</small></span>
            </div>
          </div>
        </div>
        <div class="ins-subblock">
          <div class="ins-outcome-bars" aria-label="回合结果分布">
            <span v-for="o in outcomeRows" :key="o.key" class="ins-outcome-seg" :style="{ width: o.pct + '%', background: o.color }" :title="o.label + ' · ' + o.count + ' 轮'"></span>
          </div>
          <div class="ins-outcome-legend">
            <span v-for="o in outcomeRows" :key="o.key" class="ins-outcome-item" :title="o.label">
              <i class="ins-dot" :style="{ background: o.color }"></i>{{ o.label }} <b>{{ fmtInt(o.count) }}</b>
            </span>
          </div>
          <div class="ins-mini-facts">
            <span>峰值耗时 <b>{{ fmtDuration(peakElapsed) }}</b></span>
            <span>模型调用 <b>{{ fmtInt(t.model_replies) }} 轮</b></span>
            <span>错误 <b>{{ fmtInt(t.errors) }}</b></span>
          </div>
        </div>
      </section>
    </div>

    <div class="ins-grid ins-grid-timeline">
      <section class="ins-card ins-timeline-card" aria-labelledby="ins-timeline-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-blue" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 17l4-6 4 3 4-8 5 5" /><path d="M3 21h18" /></svg>
            </span>
            <div><h3 id="ins-timeline-title">运行节奏</h3><p>最近 {{ tm.timeline.length }} 轮耗时分布 · 颜色按结果 · 悬停柱体看当轮数据</p></div>
          </div>
          <span class="ins-chip">{{ timelineMeta }}</span>
        </header>
        <div v-if="bars.length" class="ins-rhythm" role="img" :aria-label="'最近 ' + bars.length + ' 轮运行耗时柱状图，峰值 ' + fmtDuration(peakElapsed)">
          <div class="ins-rhythm-grid" aria-hidden="true"><i></i><i></i><i></i></div>
          <div class="ins-rhythm-bars">
            <span v-for="b in bars" :key="b.turn_id" class="ins-rhythm-bar" :style="{ height: b.height + '%', background: b.color }" :title="b.tip"></span>
          </div>
          <div class="ins-rhythm-axis">
            <span>{{ fmtTs(tm.timeline[0]?.ts) }}</span>
            <span>{{ fmtTs(tm.timeline[tm.timeline.length - 1]?.ts) }}</span>
          </div>
        </div>
        <p v-else class="ins-empty">还没有回合记录。</p>
        <div class="ins-timeline-foot">
          <span class="ins-foot-note">柱体按时间顺序等宽排列，高度只表示当轮耗时，不按轮次厚度加权；悬停可看时间、Token、结果与错误。</span>
          <span class="ins-foot-keys"><template v-for="o in timelineOutcomes" :key="o.key"><i class="ins-dot" :style="{ background: o.color }"></i>{{ o.label }} <b>{{ o.count }}</b></template></span>
        </div>
      </section>

      <section class="ins-card ins-context-card" aria-labelledby="ins-ctx-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-teal" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="3" /><path d="M8 9h8M8 13h5" /></svg>
            </span>
            <div><h3 id="ins-ctx-title">当前上下文</h3><p>当前会话窗口占用 · 模型上下文预算</p></div>
          </div>
          <span class="ins-chip" :class="{ 'is-live': liveActive }">{{ ctxBadge }}</span>
        </header>
        <div class="ins-ctx-main">
          <div class="ins-ctx-value">
            <strong>{{ fmtInt(ctxUsed) }}<small> / {{ fmtInt(ctxWindow) }} tokens</small></strong>
            <span>{{ ctxPct.toFixed(ctxPct > 0 && ctxPct < 1 ? 2 : 1) }}%</span>
          </div>
          <div class="ins-ctx-bar" role="img" :aria-label="'上下文已用 ' + ctxPct.toFixed(1) + '%'">
            <i :style="{ width: Math.max(ctxUsed > 0 ? 1.5 : 0, ctxPct) + '%' }"></i>
            <b class="ins-ctx-mark" style="left: 80%" title="80% 预警线"></b>
          </div>
          <p class="ins-ctx-caption">{{ ctxCaption }}</p>
        </div>
        <div class="ins-subblock">
          <div class="ins-subhead">
            <span>当前会话 · {{ sessionTitle ? snippet(sessionTitle, 22) : '未命名会话' }}</span>
            <span>{{ fmtInt(sess.turns) }} 轮</span>
          </div>
          <div class="ins-session-stats">
            <div v-for="s in sessionSummary" :key="s.label"><span>{{ s.label }}</span><strong>{{ s.value }}<small>{{ s.unit }}</small></strong></div>
          </div>
          <p class="ins-model-line"><i class="ins-dot" style="background: var(--ins-c1)"></i>{{ modelLine }}</p>
        </div>
      </section>
    </div>

    <p class="ins-footnote">
      <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 7.8v.4" /></svg>
      数据口径：{{ scope.is_complete ? '全账本 ' + fmtInt(scope.ledger_turns) + ' 轮完整纳统' : '最近 ' + fmtInt(scope.sampled_turns) + ' / ' + fmtInt(scope.ledger_turns) + ' 轮（账本超过单次上限，标题为抽样口径）' }}；Token 与耗时按账本上报原值累加，注入与字符来自每轮明细，未做 token 反推。本范围是跨对话历史账本，不代表当前对话；只有「当前上下文」卡片对应当前对话。最近更新 {{ fmtTs(data.generated_at) }}。
    </p>
  </div>
</template>
