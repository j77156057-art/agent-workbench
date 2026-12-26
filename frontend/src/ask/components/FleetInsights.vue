<script setup lang="ts">
// 运行洞察 · 历史范围的多 Agent 编队（跨对话 / 项目档案；当前对话页用 ConversationFleet.vue）。
// 口径：KPI 与 Agent 网络 = 项目 Agent 档案（当前主控 + 其它会话归档的子 Agent，include_restored=True）；
// 当前会话委派树 = 当前对话；Fleet 时间线与实例排行 = trace 账本里的 sub-* 历史运行。
import { computed, onMounted, ref } from 'vue'
import type { InsightOverview, InsightAgent } from '../../workbench/api/insights'
import {
  INSIGHT_PALETTE, fmtAgo, fmtCompact, fmtDuration, fmtInt, fmtShortDuration, fmtTs, outcomeColor,
  outcomeTone, roleColor, roleLabel, shortSessionId, snippet,
} from '../insightsFormat'

const props = defineProps<{ data: InsightOverview }>()
const roster = computed(() => props.data.fleet.roster)
const agents = computed<InsightAgent[]>(() => roster.value.items || [])
const mainAgent = computed<InsightAgent | null>(() => agents.value.find(a => a.is_main) || agents.value[0] || null)
const subs = computed<InsightAgent[]>(() => agents.value.filter(a => !a.is_main))
const fleetTrace = computed(() => props.data.fleet.trace)
const subRuns = computed(() => fleetTrace.value.timeline || [])
const ft = computed(() => fleetTrace.value.totals)
const delegation = computed(() => props.data.fleet.delegation)
const heartbeat = computed(() => delegation.value.heartbeat || {})

function roleGlyph(role: string): string {
  const map: Record<string, string> = { main: '主', researcher: '检', reviewer: '评', tester: '验', coder: '实' }
  return map[String(role || '').toLowerCase()] || '专'
}
function statusTone(status: string): 'good' | 'muted' | 'warn' | 'bad' {
  const s = String(status || '').toLowerCase()
  if (s === 'active' || s === 'online' || s === 'running') return 'good'
  if (s === 'failed' || s === 'error' || s === 'blocked') return 'bad'
  if (s === 'pending' || s === 'waiting') return 'warn'
  return 'muted'
}
function statusText(a: InsightAgent | null): string {
  if (!a) return '未知'
  if (a.status_label) return a.status_label
  const t = statusTone(a.status)
  return t === 'good' ? '在线' : t === 'bad' ? '失败' : t === 'warn' ? '等待' : '结果未知'
}

const totals = computed(() => {
  const msgs = agents.value.reduce((s, a) => s + (a.message_count || 0), 0)
  const mainMsgs = mainAgent.value ? mainAgent.value.message_count || 0 : 0
  const archived = subs.value.filter(a => a.archive_source === 'sessions').length
  const active = agents.value.filter(a => statusTone(a.status) === 'good').length
  const unknown = agents.value.filter(a => statusTone(a.status) === 'muted').length
  return { total: roster.value.count || agents.value.length, subCount: subs.value.length, msgs, mainMsgs, subMsgs: msgs - mainMsgs, archived, active, unknown }
})

const kpis = computed(() => {
  const x = totals.value
  return [
    { key: 'agents', tone: 'teal', label: 'Agent 档案', value: fmtInt(x.total), unit: '个', sub: '当前主控 ' + (mainAgent.value ? 1 : 0) + ' · 归档子 Agent ' + fmtInt(x.subCount) },
    { key: 'active', tone: 'green', label: '在线主控', value: fmtInt(x.active), unit: '个', sub: x.unknown ? '归档结果未知 ' + fmtInt(x.unknown) + ' · 历史归档 ' + fmtInt(x.archived) : '在线状态取自档案' },
    { key: 'messages', tone: 'blue', label: '档案消息', value: fmtInt(x.msgs), unit: '条', sub: '当前主控 ' + fmtInt(x.mainMsgs) + ' · 归档子 Agent ' + fmtInt(x.subMsgs) },
    { key: 'archived', tone: 'violet', label: '已归档子 Agent', value: fmtInt(x.archived), unit: '个', sub: '来自 sessions 回放档案' },
    { key: 'subruns', tone: 'amber', label: '历史子 Agent 运行', value: fmtInt(ft.value.turns), unit: '次', sub: fmtCompact(ft.value.tokens) + ' tokens · ' + fmtDuration(ft.value.elapsed_ms) },
  ]
})

const roleGroups = computed(() => {
  const map = new Map<string, { key: string; label: string; color: string; count: number }>()
  for (const a of agents.value) {
    const key = String(a.role || 'other').toLowerCase()
    const slot = map.get(key) || { key, label: roleLabel(key), color: roleColor(key), count: 0 }
    slot.count += 1
    map.set(key, slot)
  }
  const list = Array.from(map.values()).sort((a, b) => b.count - a.count || a.label.localeCompare(b.label))
  const max = Math.max(1, ...list.map(x => x.count))
  return list.map(x => ({ ...x, width: Math.max(6, (x.count / max) * 100) }))
})

// ---------------- 历史子 Agent 运行时间线（SVG 面积 + 折线） ----------------
const metric = ref<'elapsed' | 'tokens'>('elapsed')
const CW = 1000, CH = 160, BASE = CH - 10
const chart = computed(() => {
  const rows = subRuns.value
  if (!rows.length) return { area: '', line: '', points: [] as Array<{ x: number; y: number; run: typeof rows[number] }>, max: 0 }
  const vals = rows.map(r => metric.value === 'elapsed' ? r.elapsed_ms : r.tokens)
  const max = Math.max(1, ...vals)
  const pts = rows.map((run, i) => {
    const x = rows.length === 1 ? CW / 2 : (i / (rows.length - 1)) * CW
    const y = BASE - (vals[i] / max) * (CH - 26)
    return { x: Math.round(x * 10) / 10, y: Math.round(y * 10) / 10, run }
  })
  let line = ''
  for (let i = 0; i < pts.length; i += 1) line += (i ? ' L ' : 'M ') + pts[i].x + ' ' + pts[i].y
  const area = line + ' L ' + pts[pts.length - 1].x + ' ' + BASE + ' L ' + pts[0].x + ' ' + BASE + ' Z'
  return { area, line, points: pts, max }
})
const peakIdx = computed(() => {
  const pts = chart.value.points
  if (!pts.length) return -1
  let best = 0
  for (let i = 1; i < pts.length; i += 1) {
    const v = metric.value === 'elapsed' ? pts[i].run.elapsed_ms : pts[i].run.tokens
    const bv = metric.value === 'elapsed' ? pts[best].run.elapsed_ms : pts[best].run.tokens
    if (v > bv) best = i
  }
  return best
})
const peakRun = computed(() => peakIdx.value >= 0 ? chart.value.points[peakIdx.value].run : null)
const timelineRange = computed(() => {
  const runs = subRuns.value
  if (!runs.length) return ''
  return fmtTs(runs[0].ts) + ' — ' + fmtTs(runs[runs.length - 1].ts)
})
const timelineSummary = computed(() => {
  const rows = subRuns.value
  if (!rows.length) return '暂无历史子 Agent 运行'
  const peak = metric.value === 'elapsed' ? fmtShortDuration(chart.value.max) : fmtCompact(chart.value.max)
  return '共 ' + fmtInt(rows.length) + ' 次运行 · 峰值 ' + peak + ' · 平均 ' + fmtDuration(ft.value.avg_elapsed_ms)
})
const fleetOutcomes = computed(() => fleetTrace.value.outcomes || [])

// ---------------- 当前编队网络（径向 SVG） ----------------
const CX = 380, CY = 188, RX = 288, RY = 128
const selectedId = ref('')
const netScroll = ref<HTMLElement | null>(null)
const selected = computed<InsightAgent | null>(() => subs.value.find(a => a.agent_id === selectedId.value) || mainAgent.value || agents.value[0] || null)
function centerNetwork() {
  const el = netScroll.value
  if (el && el.scrollWidth > el.clientWidth) el.scrollLeft = Math.round((el.scrollWidth - el.clientWidth) / 2)
}
onMounted(() => { requestAnimationFrame(centerNetwork) })
const networkNodes = computed(() => {
  const list = subs.value
  const n = list.length
  return list.map((a, i) => {
    // 扇形两端离水平线留约 34°，避免首尾节点贴得太近、下方标签互相压住。
    const angle = n === 1 ? 0 : (-146 + i * (292 / (n - 1))) * Math.PI / 180
    return {
      ...a,
      x: Math.round((CX + RX * Math.cos(angle)) * 10) / 10,
      y: Math.round((CY + RY * Math.sin(angle)) * 10) / 10,
      color: roleColor(a.role),
      glyph: roleGlyph(a.role),
      shortRole: roleLabel(a.role),
    }
  })
})
const mainNode = computed(() => ({
  id: mainAgent.value?.agent_id || 'main',
  x: CX, y: CY,
  color: INSIGHT_PALETTE.teal,
  glyph: '主',
  name: mainAgent.value?.name || '平台助手',
  messages: mainAgent.value?.message_count || 0,
  subCount: subs.value.length,
}))
const edges = computed(() => networkNodes.value.map(n => {
  const dx = n.x - CX, dy = n.y - CY
  const d = Math.sqrt(dx * dx + dy * dy) || 1
  const sx = CX + (dx / d) * 44, sy = CY + (dy / d) * 44
  const ex = n.x - (dx / d) * 27, ey = n.y - (dy / d) * 27
  const mx = CX + dx * 0.42, my = CY + dy * 0.42
  return { id: n.agent_id, d: 'M ' + sx + ' ' + sy + ' Q ' + mx + ' ' + my + ' ' + ex + ' ' + ey, color: n.color }
}))
const selectedLast = computed(() => selected.value ? fmtAgo(selected.value.last_active) : '未记录')
const pendingCount = computed(() => delegation.value.pending_count || 0)
const alertsCount = computed(() => delegation.value.alerts_count || 0)
const limits = computed(() => delegation.value.limits || {})
</script>

<template>
  <div class="ins-tab ins-fleet">
    <div class="ins-kpis">
      <article v-for="k in kpis" :key="k.key" class="ins-kpi" :class="'tone-' + k.tone">
        <div class="ins-kpi-head">
          <span class="ins-kpi-ico" aria-hidden="true">
            <svg v-if="k.key === 'agents'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="3.4" /><path d="M5 20c.5-4 3-6 7-6s6.5 2 7 6" /><path d="M19 6.5h2.5M20.3 5.2v2.6" /></svg>
            <svg v-else-if="k.key === 'active'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 12h4l2.2-5 4.2 10 2.3-5h4.3" /></svg>
            <svg v-else-if="k.key === 'messages'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11.5a8 8 0 0 1-8 8H5l-3 2 1.8-5A8 8 0 1 1 20 11.5Z" /><path d="M8 10h8M8 14h5" /></svg>
            <svg v-else-if="k.key === 'archived'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="4.5" width="17" height="4" rx="1.4" /><path d="M5.2 8.5v9.3a1.7 1.7 0 0 0 1.7 1.7h10.2a1.7 1.7 0 0 0 1.7-1.7V8.5M10 12.5h4" /></svg>
            <svg v-else viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m6 4 4 16M14 4l4 16M4 9h16M3 15h16" /></svg>
          </span>
          <span class="ins-kpi-label">{{ k.label }}</span>
        </div>
        <div class="ins-kpi-value">{{ k.value }}<small>{{ k.unit }}</small></div>
        <div class="ins-kpi-sub">{{ k.sub }}</div>
      </article>
    </div>

    <section class="ins-card ins-fleet-timeline" aria-labelledby="ins-fleet-tl-title">
      <header class="ins-card-head">
        <div class="ins-card-title">
          <span class="ins-card-ico tone-blue" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19V5M4 19h16" /><path d="m7 14 3.2-3.5 3 2.2L17 8l3 1.8" /></svg>
          </span>
          <div><h3 id="ins-fleet-tl-title">Fleet 时间线</h3><p>历史子 Agent 运行按发生顺序铺开 · 面积图看波动，峰值可核对到具体一次运行</p></div>
        </div>
        <div class="ins-toggles" role="group" aria-label="时间线指标">
          <button type="button" class="ins-toggle" :class="{ on: metric === 'elapsed' }" :aria-pressed="metric === 'elapsed'" @click="metric = 'elapsed'">耗时</button>
          <button type="button" class="ins-toggle" :class="{ on: metric === 'tokens' }" :aria-pressed="metric === 'tokens'" @click="metric = 'tokens'">Tokens</button>
        </div>
      </header>
      <template v-if="chart.points.length">
        <div class="ins-fleet-chart-head">
          <span>{{ timelineSummary }}</span>
          <span>{{ timelineRange }}</span>
        </div>
        <div class="ins-fleet-chart">
          <div class="ins-fleet-y" aria-hidden="true">
            <span>{{ metric === 'elapsed' ? fmtShortDuration(chart.max) : fmtCompact(chart.max) }}</span>
            <span>{{ metric === 'elapsed' ? fmtShortDuration(chart.max / 2) : fmtCompact(chart.max / 2) }}</span>
            <span>0</span>
          </div>
          <div class="ins-fleet-plot">
            <div class="ins-rhythm-grid" aria-hidden="true"><i></i><i></i><i></i></div>
            <svg class="ins-fleet-svg" viewBox="0 0 1000 160" preserveAspectRatio="none" role="img" :aria-label="'子 Agent 运行' + (metric === 'elapsed' ? '耗时' : 'Token') + '趋势，共 ' + chart.points.length + ' 次'">
              <defs>
                <linearGradient id="insFleetFill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stop-color="#3b6fd9" stop-opacity=".30" />
                  <stop offset="100%" stop-color="#0e8478" stop-opacity=".03" />
                </linearGradient>
              </defs>
              <path :d="chart.area" fill="url(#insFleetFill)" />
              <path :d="chart.line" fill="none" stroke="#0e8478" stroke-width="1.6" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round" />
            </svg>
            <span v-if="peakRun" class="ins-fleet-peak" :style="{ left: 'calc(' + (peakIdx / Math.max(1, chart.points.length - 1) * 100) + '%)' }" :title="'峰值：' + fmtTs(peakRun.ts) + ' · ' + fmtDuration(peakRun.elapsed_ms) + ' · ' + fmtCompact(peakRun.tokens) + ' tokens'"></span>
            <div class="ins-rhythm-axis"><span>{{ fmtTs(subRuns[0]?.ts) }}</span><span>{{ fmtTs(subRuns[subRuns.length - 1]?.ts) }}</span></div>
          </div>
        </div>
        <div class="ins-fleet-tl-foot">
          <div class="ins-fleet-focus" v-if="peakRun">
            <span class="ins-foot-eyebrow">最近峰值</span>
            <strong>{{ fmtTs(peakRun.ts) }}</strong>
            <span>{{ shortSessionId(peakRun.session_id) }} · {{ fmtDuration(peakRun.elapsed_ms) }} · {{ fmtCompact(peakRun.tokens) }} tokens</span>
            <span class="ins-pill" :class="'tone-' + outcomeTone(peakRun.outcome)">{{ peakRun.outcome_label }}</span>
          </div>
          <div class="ins-fleet-outcomes">
            <span v-for="o in fleetOutcomes.slice(0, 4)" :key="o.key" class="ins-outcome-item" :title="o.label + ' · ' + o.count + ' 次'">
              <i class="ins-dot" :style="{ background: outcomeColor(o.key) }"></i>{{ o.label }} <b>{{ fmtInt(o.count) }}</b>
            </span>
          </div>
        </div>
      </template>
      <div v-else class="ins-empty ins-empty-panel">
        <strong>还没有历史子 Agent 运行</strong>
        <p>平台助手通过 delegate 委派子 Agent 后，每次子运行会作为 sub-* 会话进入本机账本；这里会按顺序画出它的耗时与 Token 波动。</p>
      </div>
    </section>

    <div class="ins-grid ins-grid-fleet">
      <section class="ins-card ins-network-card" aria-labelledby="ins-net-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-teal" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="5" r="2.3" /><circle cx="5" cy="18" r="2.3" /><circle cx="19" cy="18" r="2.3" /><path d="m10.5 6.8-4 9M13.5 6.8l4 9M7.3 18h9.4" /></svg>
            </span>
            <div><h3 id="ins-net-title">项目 Agent 档案网络</h3><p>历史范围：当前主控 + 其它会话归档的子 Agent（非当前对话成员）· 点击节点查看档案</p></div>
          </div>
          <span class="ins-chip">{{ fmtInt(subs.length) }} 个归档子 Agent</span>
        </header>
        <p class="ins-net-swipe">左右滑动可查看完整编队网络</p>
        <div ref="netScroll" class="ins-net-scroll">
          <div v-if="networkNodes.length" class="ins-net-inner">
            <svg class="ins-net-svg" viewBox="0 0 760 380" role="img" :aria-label="'项目 Agent 档案网络：当前主控与 ' + networkNodes.length + ' 个归档子 Agent'">
              <g>
                <path v-for="e in edges" :key="e.id" :d="e.d" fill="none" :stroke="e.color" stroke-opacity=".36" stroke-width="1.6" stroke-dasharray="3 5" stroke-linecap="round" />
              </g>
              <g class="ins-net-main" :class="{ on: selected && selected.agent_id === mainNode.id }" role="button" tabindex="0" :aria-label="'平台助手，主控，' + mainNode.messages + ' 条消息，' + mainNode.subCount + ' 个子 Agent'" :aria-pressed="!!selected && selected.agent_id === mainNode.id" @click="selectedId = mainNode.id" @keydown.enter.prevent="selectedId = mainNode.id" @keydown.space.prevent="selectedId = mainNode.id">
                <title>平台助手 · 主控 · {{ mainNode.messages }} 条消息</title>
                <circle :cx="mainNode.x" :cy="mainNode.y" r="52" :fill="mainNode.color" opacity=".10" />
                <circle :cx="mainNode.x" :cy="mainNode.y" r="38" :fill="mainNode.color" />
                <circle :cx="mainNode.x" :cy="mainNode.y" r="46" fill="none" :stroke="mainNode.color" stroke-opacity=".35" stroke-width="1.4" />
                <text :x="mainNode.x" :y="mainNode.y + 7" text-anchor="middle" class="ins-net-glyph main-glyph">{{ mainNode.glyph }}</text>
                <text :x="mainNode.x" :y="mainNode.y + 62" text-anchor="middle" class="ins-net-label main-label">{{ mainNode.name }}</text>
                <text :x="mainNode.x" :y="mainNode.y + 78" text-anchor="middle" class="ins-net-sub">主控 · {{ mainNode.messages }} 条消息</text>
              </g>
              <g v-for="n in networkNodes" :key="n.agent_id" class="ins-net-node" :class="{ on: selected && selected.agent_id === n.agent_id }" role="button" tabindex="0" :aria-label="n.name + '，' + roleLabel(n.role) + '，' + n.message_count + ' 条消息，' + statusText(n)" :aria-pressed="!!selected && selected.agent_id === n.agent_id" @click="selectedId = n.agent_id" @keydown.enter.prevent="selectedId = n.agent_id" @keydown.space.prevent="selectedId = n.agent_id">
                <title>{{ n.name }} · {{ roleLabel(n.role) }} · {{ n.message_count }} 条消息 · {{ statusText(n) }}</title>
                <circle :cx="n.x" :cy="n.y" r="26" :fill="n.color" opacity=".12" />
                <circle :cx="n.x" :cy="n.y" r="19" :fill="n.color" />
                <text :x="n.x" :y="n.y + 4.5" text-anchor="middle" class="ins-net-glyph">{{ n.glyph }}</text>
                <text :x="n.x" :y="n.y + 36" text-anchor="middle" class="ins-net-label">{{ n.shortRole }}</text>
                <text :x="n.x" :y="n.y + 50" text-anchor="middle" class="ins-net-sub">{{ n.message_count }} 条消息 · {{ n.archive_source === 'sessions' ? '归档' : '花名册' }}</text>
              </g>
            </svg>
          </div>
          <p v-else class="ins-empty ins-net-empty">当前项目还没有子 Agent 卡片；平台助手派发第一个子任务后，这里会出现网络节点。</p>
        </div>
        <div v-if="selected" class="ins-agent-detail">
          <div class="ins-agent-avatar" :style="{ background: roleColor(selected.role) }">{{ roleGlyph(selected.role) }}</div>
          <div class="ins-agent-copy">
            <div class="ins-agent-title">
              <strong>{{ selected.name }}</strong>
              <span class="ins-pill" :class="'tone-' + statusTone(selected.status)">{{ statusText(selected) }}</span>
            </div>
            <p>{{ selected.message_count }} 条消息 · 最近活动 {{ selectedLast }} · {{ selected.is_main ? '当前会话主控' : (selected.archive_source === 'sessions' ? '已归档至 ' + shortSessionId(selected.chat_session_id || selected.session_id) : '未归档来源') }}</p>
          </div>
        </div>
      </section>

      <section class="ins-card ins-compose-card" aria-labelledby="ins-compose-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-violet" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="6" r="2.2" /><circle cx="18" cy="6" r="2.2" /><circle cx="12" cy="18" r="2.2" /><path d="M8.2 6h7.6M7.2 7.8l3.6 8.4M16.8 7.8l-3.6 8.4" /></svg>
            </span>
            <div><h3 id="ins-compose-title">项目档案编成与当前委派</h3><p>项目 Agent 档案的角色分布（当前主控 + 归档子 Agent）与当前会话委派树</p></div>
          </div>
          <span class="ins-chip">{{ fmtInt(agents.length) }} 个档案节点</span>
        </header>
        <div class="ins-subblock ins-subblock-first">
          <div class="ins-subhead"><span>档案角色编成</span><span>节点数</span></div>
          <div class="ins-role-list">
            <div v-for="g in roleGroups" :key="g.key" class="ins-role-row">
              <span class="ins-swatch" :style="{ background: g.color }"></span>
              <span class="ins-role-name">{{ g.label }}</span>
              <div class="ins-track"><i :style="{ width: g.width + '%', background: g.color }"></i></div>
              <strong>{{ fmtInt(g.count) }}</strong>
            </div>
            <p v-if="!roleGroups.length" class="ins-empty">花名册里还没有 Agent。</p>
          </div>
        </div>
        <div class="ins-subblock">
          <div class="ins-subhead"><span>当前会话委派树</span><span>{{ fmtInt(delegation.nodes.length) }} 节点</span></div>
          <div class="ins-delegation-chips">
            <span class="ins-mini-stat"><i class="ins-dot" :style="{ background: delegation.nodes.length ? INSIGHT_PALETTE.teal : INSIGHT_PALETTE.slate }"></i>节点 <b>{{ fmtInt(delegation.nodes.length) }}</b></span>
            <span class="ins-mini-stat" :class="{ 'is-warn': pendingCount > 0 }"><i class="ins-dot" :style="{ background: pendingCount ? INSIGHT_PALETTE.amber : INSIGHT_PALETTE.slate }"></i>待处理 <b>{{ fmtInt(pendingCount) }}</b></span>
            <span class="ins-mini-stat" :class="{ 'is-bad': alertsCount > 0 }"><i class="ins-dot" :style="{ background: alertsCount ? INSIGHT_PALETTE.coral : INSIGHT_PALETTE.slate }"></i>告警 <b>{{ fmtInt(alertsCount) }}</b></span>
          </div>
          <p v-if="delegation.error" class="ins-warn-line">读取委派树失败：{{ snippet(delegation.error, 90) }}</p>
          <p v-else-if="delegation.nodes.length <= 1" class="ins-note">
            当前会话没有进行中的委派（只有主 Agent 根节点）；历史子 Agent 已归档到花名册，见左侧网络与下方实例列表。
          </p>
          <div v-else class="ins-delegation-tree">
            <div v-for="n in delegation.nodes.filter(x => x.id !== 'main').slice(0, 6)" :key="n.id" class="ins-delegation-row">
              <span class="ins-delegation-id">{{ snippet(n.id, 18) }}</span>
              <span>{{ snippet(n.task || roleLabel(n.role), 34) }}</span>
              <span class="ins-pill" :class="'tone-' + (n.status === 'active' ? 'good' : 'muted')">{{ n.status || '未知' }}</span>
            </div>
          </div>
          <p class="ins-note ins-limit-note">
            委派上限：深度 ≤ {{ limits.max_depth ?? '—' }} · 分支 ≤ {{ limits.max_branches ?? '—' }} · 每层子节点 ≤ {{ limits.max_children ?? '—' }}
          </p>
          <p v-if="heartbeat && heartbeat.interval_seconds" class="ins-note ins-limit-note">
            心跳检测：每 {{ heartbeat.interval_seconds }} 秒上报一次 · 超过 {{ heartbeat.stale_factor || 3 }} 倍间隔判为失联
          </p>
        </div>
      </section>
    </div>

    <section class="ins-card ins-instances-card" aria-labelledby="ins-instances-title">
      <header class="ins-card-head">
        <div class="ins-card-title">
          <span class="ins-card-ico tone-amber" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 2.7 5.8L21 10l-4.5 4.3L17.7 21 12 17.8 6.3 21l1.2-6.7L3 10l6.3-1.2L12 3Z" /></svg>
          </span>
          <div><h3 id="ins-instances-title">最活跃子 Agent 实例</h3><p>历史账本中按 Token 与耗时排序的 sub-* 运行会话（跨对话历史口径）</p></div>
        </div>
        <span class="ins-chip">{{ ft.sessions }} 个实例 · {{ fmtInt(ft.turns) }} 次运行</span>
      </header>
      <div v-if="fleetTrace.top_sessions.length" class="ins-instance-grid">
        <div v-for="(s, i) in fleetTrace.top_sessions" :key="s.session_id" class="ins-instance">
          <span class="ins-instance-rank">{{ String(i + 1).padStart(2, '0') }}</span>
          <div class="ins-instance-main">
            <div class="ins-instance-top">
              <strong title="sub-* 子 Agent 会话">{{ shortSessionId(s.session_id) }}</strong>
              <span class="ins-pill" :class="'tone-' + (s.outcome === '正常完成' ? 'good' : 'muted')">{{ s.outcome }}</span>
            </div>
            <div class="ins-instance-meta">
              <span>{{ fmtCompact(s.tokens) }} tokens</span>
              <span>{{ fmtDuration(s.elapsed_ms) }}</span>
              <span>{{ fmtInt(s.turns) }} 次运行</span>
              <span>{{ fmtTs(s.last_ts) }}</span>
            </div>
            <div class="ins-track"><i :style="{ width: Math.max(3, (s.tokens / Math.max(1, fleetTrace.top_sessions[0].tokens)) * 100) + '%', background: INSIGHT_PALETTE.amber }"></i></div>
          </div>
        </div>
      </div>
      <div v-else class="ins-empty ins-empty-panel">
        <strong>暂无子 Agent 实例记录</strong>
        <p>只有平台助手实际委派过子任务，账本里才会出现 sub-* 子会话实例。</p>
      </div>
      <p class="ins-footnote ins-footnote-inline">
        <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 7.8v.4" /></svg>
        口径说明：本页是历史范围。Agent 档案/消息取项目花名册（当前主控 + 其它会话归档子 Agent，include_restored=true），不代表当前对话成员；委派树是当前会话；时间线与实例排行来自本机 trace 账本里的 sub-* 历史运行（最多 {{ fmtInt(ft.turns) }} 次）。Token 为账本上报值，纯本地模拟记为 0；当前对话自己的编队请切回「当前对话」范围。
      </p>
    </section>
  </div>
</template>
