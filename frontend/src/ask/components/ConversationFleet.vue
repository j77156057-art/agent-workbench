<script setup lang="ts">
// 运行洞察 · 当前对话的编队页。
// 口径：当前对话只列 include_restored=False 的花名册（主控 + 本会话委派树里的 Agent）与当前 session 委派树；
// 项目历史归档子 Agent / 459 次历史子运行不属于当前对话，仅在「历史账本」或本页的提示条里出现。
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import type { InsightOverview, InsightAgent } from '../../workbench/api/insights'
import {
  INSIGHT_PALETTE, countArchivedAgents, fmtCompact, fmtDuration, fmtInt, fmtTs, roleColor, roleLabel, snippet,
} from '../insightsFormat'

const props = defineProps<{ data: InsightOverview; sessionTitle?: string }>()
const emit = defineEmits<{ (e: 'showHistory'): void }>()
const titleLine = computed(() => props.sessionTitle || props.data.conversation.title || '未命名对话')

const current = computed(() => props.data.fleet.current_roster)
const agents = computed<InsightAgent[]>(() => current.value.items || [])
const mainAgent = computed<InsightAgent | null>(() => agents.value.find(a => a.is_main) || agents.value[0] || null)
const subs = computed<InsightAgent[]>(() => agents.value.filter(a => !a.is_main))
const isSolo = computed(() => !!mainAgent.value && subs.value.length === 0)
const delegation = computed(() => props.data.fleet.delegation)
const conv = computed(() => props.data.conversation)
const history = computed(() => props.data.fleet.trace)
const archive = computed(() => props.data.fleet.roster)

function roleGlyph(role: string): string {
  const map: Record<string, string> = { main: '主', researcher: '检', reviewer: '评', tester: '验', coder: '实' }
  return map[String(role || '').toLowerCase()] || '专'
}
function statusTone(status: string): 'good' | 'muted' | 'warn' | 'bad' {
  const s = String(status || '').toLowerCase()
  if (s === 'active' || s === 'online' || s === 'running' || s === 'completed') return 'good'
  if (s === 'failed' || s === 'error' || s === 'blocked') return 'bad'
  if (s === 'pending' || s === 'waiting') return 'warn'
  return 'muted'
}
function statusText(a: InsightAgent | null): string {
  if (!a) return '未知'
  return a.status_label || (statusTone(a.status) === 'good' ? '在线' : statusTone(a.status) === 'bad' ? '失败' : statusTone(a.status) === 'warn' ? '等待' : '结果未知')
}
const pendingCount = computed(() => delegation.value.pending_count || 0)
const alertsCount = computed(() => delegation.value.alerts_count || 0)
const limits = computed(() => delegation.value.limits || {})
const heartbeat = computed(() => delegation.value.heartbeat || {})
const childNodes = computed(() => (delegation.value.nodes || []).filter(n => n.id !== 'main'))

const kpis = computed(() => {
  const total = agents.value.length
  const subCount = subs.value.length
  return [
    { key: 'agents', tone: 'teal', label: '当前对话 Agent', value: fmtInt(total), unit: '个', sub: '主控 ' + (mainAgent.value ? 1 : 0) + ' · 子 Agent ' + fmtInt(subCount) },
    { key: 'messages', tone: 'blue', label: '对话消息', value: fmtInt(mainAgent.value?.message_count || 0), unit: '条', sub: '用户 + 助手消息，不等于轮次' },
    { key: 'subs', tone: 'green', label: '子 Agent', value: fmtInt(subCount), unit: '个', sub: '仅本会话成员；不含项目归档' },
    { key: 'nodes', tone: 'violet', label: '委派节点', value: fmtInt((delegation.value.nodes || []).length), unit: '个', sub: '待处理 ' + fmtInt(pendingCount.value) + ' · 告警 ' + fmtInt(alertsCount.value) },
    { key: 'calls', tone: 'amber', label: '委派调用', value: fmtInt(conv.value.delegation_calls), unit: '次', sub: '当前对话轨迹里 action=delegate' },
  ]
})

// ---- 当前对话的 Agent 网络（只画本会话成员；通常只有主控） ----
const H_WITH_SUBS = 380
const H_SOLO = 250
const selectedId = ref('')
const netScroll = ref<HTMLElement | null>(null)
const selected = computed<InsightAgent | null>(() => agents.value.find(a => a.agent_id === selectedId.value) || mainAgent.value || agents.value[0] || null)
function centerNet() {
  const el = netScroll.value
  if (el && el.scrollWidth > el.clientWidth) el.scrollLeft = Math.round((el.scrollWidth - el.clientWidth) / 2)
}
onMounted(() => { requestAnimationFrame(centerNet) })
watch(() => subs.value.length, () => { void nextTick(() => requestAnimationFrame(centerNet)) })
const networkNodes = computed(() => {
  const list = subs.value
  const n = list.length
  const CY = n ? 188 : 108
  return list.map((a, i) => {
    const angle = n === 1 ? 0 : (-146 + i * (292 / (n - 1))) * Math.PI / 180
    return {
      ...a,
      x: Math.round((380 + 288 * Math.cos(angle)) * 10) / 10,
      y: Math.round((CY + 128 * Math.sin(angle)) * 10) / 10,
      color: roleColor(a.role), glyph: roleGlyph(a.role),
    }
  })
})
const netCy = computed(() => subs.value.length ? 188 : 108)
const netH = computed(() => subs.value.length ? H_WITH_SUBS : H_SOLO)
const edges = computed(() => networkNodes.value.map(n => {
  const dx = n.x - 380, dy = n.y - netCy.value
  const d = Math.sqrt(dx * dx + dy * dy) || 1
  const sx = 380 + (dx / d) * 44, sy = netCy.value + (dy / d) * 44
  const ex = n.x - (dx / d) * 27, ey = n.y - (dy / d) * 27
  return { id: n.agent_id, d: 'M ' + sx + ' ' + sy + ' Q ' + (380 + dx * 0.42) + ' ' + (netCy.value + dy * 0.42) + ' ' + ex + ' ' + ey, color: n.color }
}))
const mainNode = computed(() => ({
  id: mainAgent.value?.agent_id || 'main', x: 380, y: netCy.value, color: INSIGHT_PALETTE.teal, glyph: '主',
  name: mainAgent.value?.name || '平台助手', messages: mainAgent.value?.message_count || 0,
}))
// roster(include_restored=true) 包含当前成员 + 其它会话归档成员；只把当前花名册之外的
// agent_id 算作“归档”。此前用 roster.count - 1，会在真实委派后把本轮子 Agent 重复算成归档。
const archiveCount = computed(() => countArchivedAgents(archive.value.items, agents.value))
const lastActiveText = computed(() => {
  const a = selected.value
  if (!a) return '未记录'
  if (!a.last_active) return '未记录'
  // last_active 为本会话主控时即会话 updated_at；此处显示日期时间，避免依赖当前时间造成歧义。
  return fmtTs(a.last_active)
})
</script>

<template>
  <div class="ins-tab ins-conv-fleet">
    <div class="ins-kpis">
      <article v-for="k in kpis" :key="k.key" class="ins-kpi" :class="'tone-' + k.tone">
        <div class="ins-kpi-head">
          <span class="ins-kpi-ico" aria-hidden="true">
            <svg v-if="k.key === 'agents'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="3.4" /><path d="M5 20c.5-4 3-6 7-6s6.5 2 7 6" /><path d="M19 6.5h2.5M20.3 5.2v2.6" /></svg>
            <svg v-else-if="k.key === 'messages'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11.5a8 8 0 0 1-8 8H5l-3 2 1.8-5A8 8 0 1 1 20 11.5Z" /><path d="M8 10h8M8 14h5" /></svg>
            <svg v-else-if="k.key === 'subs'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="5" r="2.3" /><circle cx="5" cy="18" r="2.3" /><circle cx="19" cy="18" r="2.3" /><path d="m10.5 6.8-4 9M13.5 6.8l4 9M7.3 18h9.4" /></svg>
            <svg v-else-if="k.key === 'nodes'" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="6" r="2.2" /><circle cx="18" cy="6" r="2.2" /><circle cx="12" cy="18" r="2.2" /><path d="M8.2 6h7.6M7.2 7.8l3.6 8.4M16.8 7.8l-3.6 8.4" /></svg>
            <svg v-else viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m14.7 6.3 3 3M5 19l3.2-1 10.9-10.9a2.1 2.1 0 0 0-3-3L5.2 15 4 19Z" /></svg>
          </span>
          <span class="ins-kpi-label">{{ k.label }}</span>
        </div>
        <div class="ins-kpi-value">{{ k.value }}<small>{{ k.unit }}</small></div>
        <div class="ins-kpi-sub">{{ k.sub }}</div>
      </article>
    </div>

    <div class="ins-grid ins-grid-fleet" :class="{ 'is-solo': isSolo }">
      <section class="ins-card ins-network-card" aria-labelledby="conv-net-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-teal" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="5" r="2.3" /><circle cx="5" cy="18" r="2.3" /><circle cx="19" cy="18" r="2.3" /><path d="m10.5 6.8-4 9M13.5 6.8l4 9M7.3 18h9.4" /></svg>
            </span>
            <div>
              <h3 id="conv-net-title">当前对话的 Agent 网络</h3>
              <p v-if="isSolo">本会话只有主控一个成员，没有子 Agent 与协作分支；其它会话归档不画在这里</p>
              <p v-else>只画本会话成员：平台助手（主控）与当前会话委派出的子 Agent；不含项目归档</p>
            </div>
          </div>
          <span class="ins-chip">{{ fmtInt(subs.length) }} 个子 Agent</span>
        </header>
        <!-- 单人态：不画一张只有一个主控的大空网络，改为紧凑的主控摘要卡。 -->
        <div v-if="mainAgent && isSolo" class="ins-solo-panel">
          <div class="ins-solo-hero">
            <span class="ins-solo-ring" aria-hidden="true"><span class="ins-solo-core">主</span></span>
            <div class="ins-solo-copy">
              <div class="ins-solo-name">
                <strong>{{ mainAgent.name }}</strong>
                <span class="ins-pill" :class="'tone-' + statusTone(mainAgent.status)">{{ statusText(mainAgent) }}</span>
              </div>
              <p>本会话唯一成员 · 主控 · {{ fmtInt(mainAgent.message_count) }} 条消息</p>
              <small>最近活动 {{ fmtTs(mainAgent.last_active) }} · 当前对话主控</small>
            </div>
            <span class="ins-solo-badge">0 子 Agent · 独立完成</span>
          </div>
          <div class="ins-solo-facts" role="list" aria-label="当前对话单主控摘要">
            <div class="ins-solo-fact" role="listitem"><span>对话轮次</span><strong>{{ fmtInt(conv.turns) }}<small>轮</small></strong></div>
            <div class="ins-solo-fact" role="listitem"><span>对话消息</span><strong>{{ fmtInt(mainAgent.message_count) }}<small>条</small></strong></div>
            <div class="ins-solo-fact" role="listitem"><span>子 Agent</span><strong>0<small>个</small></strong></div>
            <div class="ins-solo-fact" role="listitem"><span>委派调用</span><strong>{{ fmtInt(conv.delegation_calls) }}<small>次</small></strong></div>
          </div>
          <p class="ins-solo-note">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M8 12h8" /></svg>
            <span>当前对话没有子 Agent 参与；平台助手独立完成 {{ fmtInt(conv.turns) }} 轮 / {{ fmtInt(mainAgent.message_count) }} 条消息，因此这里没有协作分支。{{ archiveCount ? '项目档案里另有 ' + fmtInt(archiveCount) + ' 个其它会话的归档子 Agent，不在本页画入。' : '' }}</span>
          </p>
        </div>
        <template v-else-if="mainAgent">
          <p v-if="subs.length" class="ins-net-swipe ins-conv-net-swipe">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12h16M8 8l-4 4 4 4M16 8l4 4-4 4" /></svg>
            左右滑动查看完整编队网络（中央主控，两侧子 Agent）
          </p>
          <div ref="netScroll" class="ins-conv-net-wrap">
          <svg class="ins-net-svg ins-net-current-svg" :viewBox="'0 0 760 ' + netH" role="img" :aria-label="'当前对话 Agent 网络：平台助手与 ' + subs.length + ' 个本会话子 Agent'">
            <g>
              <path v-for="e in edges" :key="e.id" :d="e.d" fill="none" :stroke="e.color" stroke-opacity=".36" stroke-width="1.6" stroke-dasharray="3 5" stroke-linecap="round" />
            </g>
            <g class="ins-net-main" :class="{ on: !!selected && selected.agent_id === mainNode.id }" role="button" tabindex="0" :aria-label="'平台助手，主控，' + mainNode.messages + ' 条消息'" :aria-pressed="!!selected && selected.agent_id === mainNode.id" @click="selectedId = mainNode.id" @keydown.enter.prevent="selectedId = mainNode.id" @keydown.space.prevent="selectedId = mainNode.id">
              <title>平台助手 · 主控 · {{ mainNode.messages }} 条消息</title>
              <circle :cx="mainNode.x" :cy="mainNode.y" r="52" :fill="mainNode.color" opacity=".10" />
              <circle :cx="mainNode.x" :cy="mainNode.y" r="38" :fill="mainNode.color" />
              <circle :cx="mainNode.x" :cy="mainNode.y" r="46" fill="none" :stroke="mainNode.color" stroke-opacity=".38" stroke-width="1.4" />
              <text :x="mainNode.x" :y="mainNode.y + 7" text-anchor="middle" class="ins-net-glyph main-glyph">{{ mainNode.glyph }}</text>
              <text :x="mainNode.x" :y="mainNode.y + 62" text-anchor="middle" class="ins-net-label main-label">{{ mainNode.name }}</text>
              <text :x="mainNode.x" :y="mainNode.y + 78" text-anchor="middle" class="ins-net-sub">主控 · {{ mainNode.messages }} 条消息</text>
            </g>
            <g v-for="n in networkNodes" :key="n.agent_id" class="ins-net-node" :class="{ on: !!selected && selected.agent_id === n.agent_id }" role="button" tabindex="0" :aria-label="n.name + '，' + roleLabel(n.role) + '，' + n.message_count + ' 条消息，' + statusText(n)" :aria-pressed="!!selected && selected.agent_id === n.agent_id" @click="selectedId = n.agent_id" @keydown.enter.prevent="selectedId = n.agent_id" @keydown.space.prevent="selectedId = n.agent_id">
              <title>{{ n.name }} · {{ roleLabel(n.role) }} · {{ n.message_count }} 条消息 · {{ statusText(n) }}</title>
              <circle :cx="n.x" :cy="n.y" r="26" :fill="n.color" opacity=".12" />
              <circle :cx="n.x" :cy="n.y" r="19" :fill="n.color" />
              <text :x="n.x" :y="n.y + 4.5" text-anchor="middle" class="ins-net-glyph">{{ n.glyph }}</text>
              <text :x="n.x" :y="n.y + 36" text-anchor="middle" class="ins-net-label">{{ roleLabel(n.role) }}</text>
              <text :x="n.x" :y="n.y + 50" text-anchor="middle" class="ins-net-sub">{{ n.message_count }} 条消息</text>
            </g>
          </svg>
          </div>
        </template>
        <p v-else class="ins-empty ins-empty-panel">当前对话没有可读取的成员记录。</p>
        <div v-if="selected && !isSolo" class="ins-agent-detail">
          <div class="ins-agent-avatar" :style="{ background: roleColor(selected.role) }">{{ roleGlyph(selected.role) }}</div>
          <div class="ins-agent-copy">
            <div class="ins-agent-title">
              <strong>{{ selected.name }}</strong>
              <span class="ins-pill" :class="'tone-' + statusTone(selected.status)">{{ statusText(selected) }}</span>
            </div>
            <p>{{ fmtInt(selected.message_count) }} 条消息 · 最近活动 {{ lastActiveText }} · {{ selected.is_main ? '当前对话主控' : '当前对话子 Agent' }}</p>
          </div>
        </div>
      </section>

      <section class="ins-card ins-compose-card" aria-labelledby="conv-members-title">
        <header class="ins-card-head">
          <div class="ins-card-title">
            <span class="ins-card-ico tone-violet" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="8" r="3" /><path d="M3 20c.4-3.5 2.5-5.5 6-5.5s5.6 2 6 5.5" /><path d="M16 5.5a2.8 2.8 0 0 1 0 5M18 14.5c2 .7 3 2.6 3.3 5.5" /></svg>
            </span>
            <div>
              <h3 id="conv-members-title">{{ isSolo ? '当前对话委派与协作' : '当前对话成员与委派' }}</h3>
              <p v-if="isSolo">当前对话只有主控，没有子 Agent；委派树与限制只读当前会话</p>
              <p v-else>成员取本会话花名册（include_restored=false）；委派树只读本会话</p>
            </div>
          </div>
          <span class="ins-chip">{{ isSolo ? '1 个主控' : fmtInt(agents.length) + ' 个成员' }}</span>
        </header>
        <div v-if="!isSolo" class="ins-subblock ins-subblock-first">
          <div class="ins-subhead"><span>当前对话成员</span><span>消息数</span></div>
          <div v-if="agents.length" class="ins-member-list">
            <button v-for="a in agents" :key="a.agent_id" type="button" class="ins-member-row" :class="{ on: !!selected && selected.agent_id === a.agent_id }" :aria-pressed="!!selected && selected.agent_id === a.agent_id" @click="selectedId = a.agent_id">
              <span class="ins-member-avatar" :style="{ background: roleColor(a.role) }">{{ roleGlyph(a.role) }}</span>
              <span class="ins-member-copy">
                <strong>{{ a.name }}</strong>
                <small>{{ roleLabel(a.role) }} · {{ statusText(a) }}</small>
              </span>
              <span class="ins-member-num">{{ fmtInt(a.message_count) }}<small> 条</small></span>
            </button>
          </div>
          <p v-else class="ins-empty">当前对话没有成员记录。</p>
          <p v-if="archiveCount || history.totals.turns" class="ins-hint">
            <template v-if="archiveCount">项目档案里另有 {{ fmtInt(archiveCount) }} 个已归档子 Agent（来自其它会话）</template><template v-if="archiveCount && history.totals.turns"> 与 </template><template v-if="history.totals.turns">{{ fmtInt(history.totals.turns) }} 次历史子运行</template>，不计入本页成员与消息数。
          </p>
        </div>
        <div class="ins-subblock" :class="{ 'ins-subblock-first': isSolo }">
          <div class="ins-subhead"><span>当前会话委派树</span><span>{{ fmtInt((delegation.nodes || []).length) }} 节点</span></div>
          <div class="ins-delegation-chips">
            <span class="ins-mini-stat"><i class="ins-dot" :style="{ background: delegation.nodes.length ? INSIGHT_PALETTE.teal : INSIGHT_PALETTE.slate }"></i>节点 <b>{{ fmtInt((delegation.nodes || []).length) }}</b></span>
            <span class="ins-mini-stat" :class="{ 'is-warn': pendingCount > 0 }"><i class="ins-dot" :style="{ background: pendingCount ? INSIGHT_PALETTE.amber : INSIGHT_PALETTE.slate }"></i>待处理 <b>{{ fmtInt(pendingCount) }}</b></span>
            <span class="ins-mini-stat" :class="{ 'is-bad': alertsCount > 0 }"><i class="ins-dot" :style="{ background: alertsCount ? INSIGHT_PALETTE.coral : INSIGHT_PALETTE.slate }"></i>告警 <b>{{ fmtInt(alertsCount) }}</b></span>
          </div>
          <p v-if="delegation.error" class="ins-warn-line">读取委派树失败：{{ snippet(delegation.error, 90) }}</p>
          <template v-else>
            <div v-if="childNodes.length" class="ins-delegation-tree">
              <div v-for="n in childNodes.slice(0, 8)" :key="n.id" class="ins-delegation-row">
                <span class="ins-delegation-id">{{ snippet(n.id, 18) }}</span>
                <span>{{ snippet(n.task || roleLabel(n.role), 36) }}</span>
                <span class="ins-pill" :class="'tone-' + (n.status === 'active' || n.status === 'completed' ? 'good' : n.status === 'failed' ? 'bad' : 'muted')">{{ n.status || '未知' }}</span>
              </div>
            </div>
            <p v-else class="ins-note">当前对话没有进行中的委派（只有主 Agent 根节点）；平台助手独立完成本对话。</p>
          </template>
          <p class="ins-note ins-limit-note">
            委派上限：深度 ≤ {{ limits.max_depth ?? '—' }} · 分支 ≤ {{ limits.max_branches ?? '—' }} · 每层子节点 ≤ {{ limits.max_children ?? '—' }}
          </p>
          <p v-if="heartbeat && heartbeat.interval_seconds" class="ins-note ins-limit-note">
            心跳检测：每 {{ heartbeat.interval_seconds }} 秒上报一次 · 超过 {{ heartbeat.stale_factor || 3 }} 倍间隔判为失联
          </p>
        </div>
      </section>
    </div>

    <div v-if="archiveCount || history.totals.turns" class="ins-conv-note" role="note">
      <span class="ins-conv-note-ico" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.5" /><path d="M12 11v5M12 7.8v.4" /></svg>
      </span>
      <div class="ins-conv-note-copy">
        <strong>当前对话之外的历史，不在本页指标里</strong>
        <p>
          当前页只对应「{{ snippet(titleLine, 30) }}」这一篇。<template v-if="archiveCount">项目档案里另有 {{ fmtInt(archiveCount) }} 个已归档子 Agent（来自其它会话）<template v-if="history.totals.turns">，</template></template><template v-if="history.totals.turns">本机历史账本还记有 {{ fmtInt(history.totals.turns) }} 次子 Agent 运行 / {{ fmtCompact(history.totals.tokens) }} tokens / {{ fmtDuration(history.totals.elapsed_ms) }}</template>。
          它们不属于当前对话，因此没有画进上方网络与指标；想回看时再切到「历史账本」。
        </p>
      </div>
      <button type="button" class="ins-link-btn" @click="emit('showHistory')">查看历史账本与项目档案 <span aria-hidden="true">→</span></button>
    </div>
  </div>
</template>
