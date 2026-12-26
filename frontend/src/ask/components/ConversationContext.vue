<script setup lang="ts">
// 运行洞察 · 当前对话的上下文页。
// 口径：只统计当前选中对话自己的 turns / turn traces / 当前上下文；不混入历史账本，也不估算 Token 或耗时。
import { computed } from 'vue'
import type { ContextUsage } from '../../workbench/api'
import type { InsightOverview } from '../../workbench/api/insights'
import {
  INSIGHT_PALETTE, fmtCompact, fmtDate, fmtInt, fmtTs, snippet,
} from '../insightsFormat'

const props = defineProps<{
  data: InsightOverview
  liveContext?: ContextUsage | null
  sessionTitle?: string
}>()
const emit = defineEmits<{ (e: 'showHistory'): void }>()

const conv = computed(() => props.data.conversation)
const sess = computed(() => props.data.session)
const model = computed(() => props.data.model)

const TOOL_CAT_COLORS: Record<string, string> = {
  inspect: INSIGHT_PALETTE.teal, edit: INSIGHT_PALETTE.violet, exec: INSIGHT_PALETTE.blue,
  delegate: INSIGHT_PALETTE.green, other: INSIGHT_PALETTE.amber,
}

const kpis = computed(() => [
  {
    key: 'turns', tone: 'teal', label: '问答轮次', value: fmtInt(conv.value.turns), unit: '轮',
    sub: '仅当前对话' + (conv.value.first_ts ? ' · ' + fmtDate(conv.value.first_ts) + ' 起' : ''),
  },
  {
    key: 'user', tone: 'blue', label: '提问正文', value: fmtCompact(conv.value.user_chars), unit: '字符',
    sub: '本对话已保存的用户消息原文',
  },
  {
    key: 'assistant', tone: 'green', label: '回答正文', value: fmtCompact(conv.value.assistant_chars), unit: '字符',
    sub: '本对话已保存的助手回答原文',
  },
  {
    key: 'actions', tone: 'violet', label: '工具调用', value: fmtInt(conv.value.actions), unit: '次',
    sub: '轨迹 action 事件 · 委派 ' + fmtInt(conv.value.delegation_calls) + ' 次',
  },
  {
    key: 'events', tone: 'amber', label: '轨迹步骤', value: fmtInt(conv.value.trace_events), unit: '条',
    sub: '观察 ' + fmtInt(conv.value.observations) + ' · 思考 ' + fmtInt(conv.value.thoughts) + ' · 反思 ' + fmtInt(conv.value.reflections),
  },
])

const TRACE_META = [
  { key: 'actions', label: '工具调用', hint: '发给工具的动作（action）', field: 'actions', charsField: '', color: INSIGHT_PALETTE.teal },
  { key: 'observations', label: '工具观察', hint: '工具返回给模型的内容（observation）', field: 'observations', charsField: 'observation_chars', color: INSIGHT_PALETTE.blue },
  { key: 'thoughts', label: '模型思考', hint: '思考正文（thought）', field: 'thoughts', charsField: 'thought_chars', color: INSIGHT_PALETTE.violet },
  { key: 'reflections', label: '阶段反思', hint: '阶段收束与反思（reflection）', field: 'reflections', charsField: '', color: INSIGHT_PALETTE.amber },
] as const
const traceRows = computed(() => {
  const c = conv.value
  const max = Math.max(1, ...TRACE_META.map(m => Number((c as unknown as Record<string, number>)[m.field] || 0)))
  const total = c.trace_events || 1
  return TRACE_META.map(m => {
    const value = Number((c as unknown as Record<string, number>)[m.field] || 0)
    const chars = m.charsField ? Number((c as unknown as Record<string, number>)[m.charsField] || 0) : 0
    return { ...m, value, chars, width: Math.max(2, (value / max) * 100), pct: (value / total) * 100 }
  })
})
const traceChars = computed(() => conv.value.observation_chars + conv.value.thought_chars)

const MAX_TURN_BARS = 24
const turnBars = computed(() => {
  const all = conv.value.by_turn || []
  const rows = all.slice(-MAX_TURN_BARS)
  const max = Math.max(1, ...rows.map(r => r.events))
  return rows.map(r => ({
    ...r,
    height: r.events > 0 ? Math.max(4, Math.round((r.events / max) * 100)) : 2,
    color: r.has_failure ? INSIGHT_PALETTE.coral : INSIGHT_PALETTE.teal,
    tip: '第 ' + r.index + ' 轮' + (r.ts ? ' · ' + fmtTs(r.ts) : '')
      + ' · 轨迹 ' + r.events + ' 条（工具 ' + r.actions + ' / 观察 ' + r.observations + ' / 思考 ' + r.thoughts + ' / 反思 ' + r.reflections + '）'
      + ' · 提问 ' + r.user_chars + ' 字 / 回答 ' + r.assistant_chars + ' 字'
      + (r.failed_observations ? ' · 失败观察 ' + r.failed_observations : ''),
  }))
})
const turnBarsAll = computed(() => conv.value.by_turn.length)
const turnMax = computed(() => Math.max(0, ...conv.value.by_turn.map(r => r.events)))
const turnFirst = computed(() => turnBars.value[0]?.index || 1)
const turnLast = computed(() => turnBars.value[turnBars.value.length - 1]?.index || 0)

const toolRows = computed(() => {
  const list = (conv.value.tool_counts || []).slice(0, 9)
  const max = Math.max(1, ...list.map(t => t.count))
  const total = Math.max(1, conv.value.actions)
  return list.map(t => ({
    ...t, color: TOOL_CAT_COLORS[t.category] || INSIGHT_PALETTE.slate,
    width: Math.max(3, (t.count / max) * 100), pct: (t.count / total) * 100,
  }))
})
const toolKinds = computed(() => conv.value.tool_counts.length)

// 当前上下文：只认当前对话的实时快照或本会话自己的 token 回合；没有就如实等待。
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
const ctxBadge = computed(() => liveActive.value ? '实时快照' : lastTokenTurn.value ? (savedUsage.value ? '已保存用量' : '账本最近回合') : conv.value.turns > 0 ? '等待实时快照' : '等待首个回合')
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
    return '刷新后没有实时快照，展示当前对话最近一条含用量的账本回合（' + fmtTs(t.ts) + '）的 prompt 规模。'
  }
  if (conv.value.turns > 0) {
    return '当前对话已记录 ' + fmtInt(conv.value.turns) + ' 轮，但历史轮次没有保存用量快照（旧会话或未走收尾上报）。下一轮作答完成后会在这里写入本轮上下文用量；这里不估算、不借用其它对话的账。'
  }
  return '当前对话还没有轮次；发起一次提问后，作答期间这里会显示实时上下文占用，收尾后会保存本轮用量。'
})
const sessionStats = computed(() => [
  { label: '会话轮次', value: fmtInt(conv.value.turns), unit: '轮' },
  { label: '提问正文', value: fmtCompact(conv.value.user_chars), unit: '字符' },
  { label: '回答正文', value: fmtCompact(conv.value.assistant_chars), unit: '字符' },
  { label: '轨迹事件', value: fmtInt(conv.value.trace_events), unit: '条' },
])
const modelLine = computed(() => {
  const m = model.value
  return (m.model || '未配置模型') + (m.provider ? ' · ' + m.provider : '') + (m.context_window ? ' · 窗口 ' + fmtInt(m.context_window) + ' tokens' : '')
})
const titleLine = computed(() => props.sessionTitle || conv.value.title || '未命名对话')
const updatedLine = computed(() => conv.value.last_ts ? fmtTs(conv.value.last_ts) : (sess.value.updated_at ? fmtTs(sess.value.updated_at) : '未记录'))
</script>

<template>
  <div class="ins-tab ins-conv-context">
    <div class="ins-kpis">
      <article v-for="k in kpis" :key="k.key" class="ins-kpi" :class="'tone-' + k.tone">
        <div class="ins-kpi-head">
          <span class="ins-kpi-ico" aria-hidden="true">
            <svg v-if="k.key === 'turns'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11.5a8 8 0 0 1-8 8H5l-3 2 1.8-5A8 8 0 1 1 20 11.5Z" /><path d="M8 10h8M8 14h5" /></svg>
            <svg v-else-if="k.key === 'user'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="3.6" /><path d="M5 20c.6-4 3.1-6 7-6s6.4 2 7 6" /></svg>
            <svg v-else-if="k.key === 'assistant'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 4h14v13H9l-4 3V4Z" /><path d="M9 9h6M9 12.5h4" /></svg>
            <svg v-else-if="k.key === 'actions'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m14.7 6.3 3 3M5 19l3.2-1 10.9-10.9a2.1 2.1 0 0 0-3-3L5.2 15 4 19Z" /></svg>
            <svg v-else viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19V5M4 19h16" /><path d="m7 14 3.2-3.5 3 2.2L17 8l3 1.8" /></svg>
          </span>
          <span class="ins-kpi-label">{{ k.label }}</span>
        </div>
        <div class="ins-kpi-value">{{ k.value }}<small v-if="k.unit">{{ k.unit }}</small></div>
        <div class="ins-kpi-sub">{{ k.sub }}</div>
      </article>
    </div>

    <div class="ins-grid ins-grid-main">
      <section class="ins-card ins-conv-ctx-card" aria-labelledby="conv-ctx-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-teal" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="3" /><path d="M8 9h8M8 13h5" /></svg>
            </span>
            <div><h3 id="conv-ctx-title">当前上下文</h3><p>只对应当前对话「{{ snippet(titleLine, 22) }}」的模型窗口占用</p></div>
          </div>
          <span class="ins-chip" :class="{ 'is-live': liveActive }">{{ ctxBadge }}</span>
        </header>
        <div class="ins-ctx-value">
          <strong>{{ fmtInt(ctxUsed) }}<small> / {{ fmtInt(ctxWindow) }} tokens</small></strong>
          <span>{{ ctxPct.toFixed(ctxPct > 0 && ctxPct < 1 ? 2 : 1) }}%</span>
        </div>
        <div class="ins-ctx-bar" role="img" :aria-label="'当前对话上下文已用 ' + ctxPct.toFixed(1) + '%'">
          <i :style="{ width: Math.max(ctxUsed > 0 ? 1.5 : 0, ctxPct) + '%' }"></i>
          <b class="ins-ctx-mark" style="left: 80%" title="80% 预警线"></b>
        </div>
        <p class="ins-ctx-caption">{{ ctxCaption }}</p>
        <div class="ins-subblock">
          <div class="ins-subhead"><span>当前会话 · {{ snippet(titleLine, 30) }}</span><span>最近轨迹 {{ updatedLine }}</span></div>
          <div class="ins-session-stats">
            <div v-for="s in sessionStats" :key="s.label"><span>{{ s.label }}</span><strong>{{ s.value }}<small>{{ s.unit }}</small></strong></div>
          </div>
          <p class="ins-model-line"><i class="ins-dot" style="background: var(--ins-c1)"></i>{{ modelLine }}</p>
        </div>
      </section>

      <section class="ins-card ins-trace-mix-card" aria-labelledby="conv-trace-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-violet" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="5" cy="6" r="2" /><circle cx="12" cy="12" r="2" /><circle cx="19" cy="18" r="2" /><path d="M7 6h5m0 0v4m0 0h4m0 0v6" /></svg>
            </span>
            <div><h3 id="conv-trace-title">当前对话轨迹构成</h3><p>来自该会话已保存的逐轮 trace · 共 {{ fmtInt(conv.trace_events) }} 条事件</p></div>
          </div>
          <span class="ins-chip">{{ fmtCompact(traceChars) }} 字符</span>
        </header>
        <div class="ins-layer-list">
          <div v-for="row in traceRows" :key="row.key" class="ins-layer-row">
            <span class="ins-swatch" :style="{ background: row.color }"></span>
            <span class="ins-layer-name">{{ row.label }}</span>
            <span class="ins-layer-meta">{{ fmtInt(row.value) }} 条 · {{ row.pct.toFixed(1) }}%{{ row.chars ? ' · ' + fmtCompact(row.chars) + ' 字符' : '' }}</span>
            <div class="ins-track"><i :style="{ width: row.width + '%', background: row.color }"></i></div>
          </div>
          <p v-if="!conv.trace_events" class="ins-empty">这个对话还没有可统计的轨迹事件；一般问答没有工具调用时也会是 0。</p>
        </div>
        <div class="ins-subblock">
          <div class="ins-outcome-bars" v-if="conv.trace_events">
            <span v-for="row in traceRows" :key="row.key" class="ins-outcome-seg" :style="{ width: Math.max(0, row.pct) + '%', background: row.color }" :title="row.label + ' · ' + row.value + ' 条'"></span>
          </div>
          <p class="ins-hint">这里统计的是「事件条数」：同一轮里工具调用多少次、观察多少条、思考多少条。它不是耗时，也不是 Token；问答链路没有逐轮计时与 token 入账，所以不画假的时间环形图。</p>
        </div>
      </section>
    </div>

    <div class="ins-grid ins-grid-even">
      <section class="ins-card ins-turn-card" aria-labelledby="conv-turn-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-blue" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 19V9m7 10V4m7 15v-7" /><path d="M3 21h18" /></svg>
            </span>
            <div><h3 id="conv-turn-title">逐轮轨迹</h3><p>每根柱 = 该轮保存的轨迹事件数（动作 + 观察 + 思考 + 反思）</p></div>
          </div>
          <span class="ins-chip">{{ fmtInt(turnBarsAll) }} 轮 · 单轮最高 {{ fmtInt(turnMax) }} 条</span>
        </header>
        <div v-if="turnBars.length" class="ins-conv-rhythm" role="img" :aria-label="'当前对话逐轮轨迹事件柱状图，共 ' + turnBars.length + ' 轮'">
          <div class="ins-rhythm-grid" aria-hidden="true"><i></i><i></i><i></i></div>
          <div class="ins-rhythm-bars">
            <span v-for="b in turnBars" :key="b.index" class="ins-rhythm-bar" :style="{ height: b.height + '%', background: b.color }" :title="b.tip"></span>
          </div>
        </div>
        <p v-else class="ins-empty">这个对话还没有可绘制的轮次。</p>
        <div class="ins-rhythm-axis"><span>第 {{ turnFirst }} 轮</span><span>第 {{ turnLast }} 轮</span></div>
        <div class="ins-timeline-foot">
          <span class="ins-foot-note">柱高按事件条数比较，非耗时；悬停看每轮的动作/观察/思考与正文字符。{{ turnBarsAll > MAX_TURN_BARS ? '只画最近 ' + MAX_TURN_BARS + ' 轮。' : '' }}</span>
          <span class="ins-foot-keys"><i class="ins-dot" :style="{ background: INSIGHT_PALETTE.teal }"></i>常规<i class="ins-dot" :style="{ background: INSIGHT_PALETTE.coral }"></i>含失败观察</span>
        </div>
      </section>

      <section class="ins-card ins-boundary-card" aria-labelledby="conv-boundary-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-amber" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.5" /><path d="M12 11v5M12 7.8v.4" /></svg>
            </span>
            <div><h3 id="conv-boundary-title">这页算的是哪段对话</h3><p>把范围写在明面上，避免把历史账本当成当前对话</p></div>
          </div>
        </header>
        <ul class="ins-boundary-list">
          <li>
            <b>属于当前对话</b>
            <span>「{{ snippet(titleLine, 28) }}」已保存的 {{ fmtInt(conv.turns) }} 轮、提问/回答正文、逐轮轨迹里的工具调用与观察，以及当前上下文占用。</span>
          </li>
          <li>
            <b>不属于当前对话</b>
            <span>本机历史账本里的 665 轮 Token / 耗时 / 注入统计、459 次子 Agent 运行，以及项目里其它对话的归档子 Agent。它们只在「历史账本」范围出现。</span>
          </li>
          <li>
            <b>本对话没有入账的项</b>
            <span>Token 用量与逐轮耗时未写入问答账本；当前上下文只在作答期间有实时快照，刷新后如实显示等待态，不估算、不借用其它对话。</span>
          </li>
        </ul>
        <div class="ins-boundary-foot">
          <p>切换右栏里的其它对话时，会先回到该对话的聊天页；再点「上下文」即可看新对话自己的统计，不会把上一段对话的数字带过来。</p>
          <button type="button" class="ins-link-btn" @click="emit('showHistory')">查看历史账本（跨对话） <span aria-hidden="true">→</span></button>
        </div>
      </section>
    </div>

    <section class="ins-card ins-tools-card" aria-labelledby="conv-tools-title">
      <header class="ins-card-head">
        <div class="ins-card-title">
          <span class="ins-card-ico tone-teal" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m14.7 6.3 3 3M5 19l3.2-1 10.9-10.9a2.1 2.1 0 0 0-3-3L5.2 15 4 19Z" /></svg>
          </span>
          <div><h3 id="conv-tools-title">工具调用 · 按工具</h3><p>从当前对话轨迹的 action 文本解析工具名（同一轮重复调用会按次累计）</p></div>
        </div>
        <span class="ins-chip">共 {{ fmtInt(conv.actions) }} 次 · {{ fmtInt(toolKinds) }} 种工具</span>
      </header>
      <div v-if="toolRows.length" class="ins-tool-grid">
        <div v-for="row in toolRows" :key="row.action" class="ins-tool-row">
          <div class="ins-tool-head">
            <span class="ins-swatch" :style="{ background: row.color }"></span>
            <strong>{{ row.label }}</strong>
            <code>{{ row.action }}</code>
            <span class="ins-tool-cat">{{ row.category_label }}</span>
            <span class="ins-tool-count">{{ fmtInt(row.count) }} 次 <small>{{ row.pct.toFixed(1) }}%</small></span>
          </div>
          <div class="ins-track"><i :style="{ width: row.width + '%', background: row.color }"></i></div>
        </div>
      </div>
      <p v-else class="ins-empty">当前对话没有工具调用记录。若这轮是纯文本问答，这是正常空态。</p>
      <p v-if="conv.tool_counts.length > toolRows.length" class="ins-hint">只列出调用次数最多的 {{ toolRows.length }} 种工具，其余 {{ conv.tool_counts.length - toolRows.length }} 种已合计进上方「工具调用」总数。</p>
      <p class="ins-footnote ins-footnote-inline">
        <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 7.8v.4" /></svg>
        工具名来自 action 记录本身，不补造参数或耗时；同一工具归入读取检索 / 文件改动 / 执行计算 / 委派 / 其他类别。当前对话统计更新于 {{ updatedLine }}，只读。
      </p>
    </section>
  </div>
</template>
