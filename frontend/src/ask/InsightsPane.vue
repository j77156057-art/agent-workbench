<script setup lang="ts">
// 运行洞察（对话内视图）：由问答页上下文条下的「上下文 / 编队」页签承载。
// 两套范围必须显式切换，不混在一起：
//   · 当前对话：本会话的 turns/traces、本会话花名册（include_restored=false）与当前上下文；
//   · 历史账本：本机 trace 账本跨对话累计 + 项目 Agent 档案（含其它会话归档），仅作历史回看。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { insightsApi } from '../workbench/api/insights'
import type { InsightOverview } from '../workbench/api/insights'
import type { ContextUsage } from '../workbench/api'
import ConversationContext from './components/ConversationContext.vue'
import ConversationFleet from './components/ConversationFleet.vue'
import ContextInsights from './components/ContextInsights.vue'
import FleetInsights from './components/FleetInsights.vue'
import { fmtInt, fmtTs } from './insightsFormat'
import './insights.css'

type Stage = 'context' | 'fleet'
type Scope = 'conversation' | 'history'

const props = defineProps<{
  stage: Stage
  sessionId: string
  sessionTitle?: string
  liveContext?: ContextUsage | null
  /** 当前对话正在作答：开启轻量静默刷新，收尾后再补读一次已保存用量快照。 */
  generating?: boolean
}>()

const scope = ref<Scope>('conversation')
const data = ref<InsightOverview | null>(null)
const loading = ref(true)
const refreshing = ref(false)
const error = ref('')
const scrollEl = ref<HTMLElement | null>(null)
let seq = 0

async function load(silent = false, quiet = false) {
  const mine = ++seq
  error.value = ''
  if (!quiet) {
    if (silent) refreshing.value = true
    else if (!data.value) loading.value = true
    else refreshing.value = true
  }
  try {
    const res = await insightsApi.overview(1000, props.sessionId)
    if (mine !== seq) return
    data.value = res
    loading.value = false
  } catch (e) {
    if (mine !== seq) return
    error.value = (e as Error)?.message || '读取运行洞察失败'
    loading.value = false
  } finally {
    if (mine === seq) { loading.value = false; if (!quiet) refreshing.value = false }
  }
}

// 生成中的自动更新：4s 静默轮询；实时 context 到达时 450ms 防抖补读；收尾后再读一次，
// 确保逐轮 usage 快照已随历史落盘。静默刷新不置“刷新中”态、不打断阅读/滚动。
let genPoll: ReturnType<typeof setInterval> | null = null
let liveTimer: ReturnType<typeof setTimeout> | null = null
let settleTimer: ReturnType<typeof setTimeout> | null = null
let wasGenerating = false
let pendingRefresh = false
function quietRefresh() {
  if (document.visibilityState === 'hidden') { pendingRefresh = true; return }
  pendingRefresh = false
  void load(true, true)
}
function onVisibilityChange() {
  if (document.visibilityState === 'visible' && (pendingRefresh || props.generating)) {
    pendingRefresh = false
    quietRefresh()
  }
}
function startGenPoll() {
  if (genPoll) clearInterval(genPoll)
  genPoll = setInterval(quietRefresh, 4000)
}
watch(() => props.generating, (on) => {
  if (on) {
    wasGenerating = true
    startGenPoll()
  } else {
    if (genPoll) { clearInterval(genPoll); genPoll = null }
    if (wasGenerating) {
      wasGenerating = false
      if (settleTimer) clearTimeout(settleTimer)
      settleTimer = setTimeout(quietRefresh, 600)
    }
  }
})
watch(() => props.liveContext, () => {
  if (liveTimer) clearTimeout(liveTimer)
  liveTimer = setTimeout(quietRefresh, props.generating ? 450 : 650)
}, { deep: true })

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  void load()
  if (props.generating) { wasGenerating = true; startGenPoll() }
})
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', onVisibilityChange)
  if (genPoll) clearInterval(genPoll)
  if (liveTimer) clearTimeout(liveTimer)
  if (settleTimer) clearTimeout(settleTimer)
})
watch(() => props.sessionId, () => { void load(true) })
watch(() => props.stage, () => { void nextTick(() => { if (scrollEl.value) scrollEl.value.scrollTop = 0 }) })
watch(scope, () => { void nextTick(() => { if (scrollEl.value) scrollEl.value.scrollTop = 0 }) })

function setScope(next: Scope) {
  if (scope.value !== next) scope.value = next
}

const updatedAt = computed(() => data.value ? fmtTs(data.value.generated_at) : '')
const stageLabel = computed(() => props.stage === 'context' ? '上下文统计' : '多 Agent 编队')
const titleLine = computed(() => props.sessionTitle || data.value?.conversation.title || '未命名对话')
const heading = computed(() => {
  if (scope.value === 'conversation') return props.stage === 'context' ? '当前对话的上下文' : '当前对话的编队'
  return props.stage === 'context' ? '历史账本 · 上下文统计' : '历史账本 · 编队与项目档案'
})
const subtitle = computed(() => {
  if (scope.value === 'conversation') {
    return props.stage === 'context'
      ? '只统计当前对话「' + titleLine.value + '」自己的轮次、正文、轨迹、工具调用与模型窗口占用，不混入其它对话。'
      : '只看当前对话的成员与委派：主控 Agent + 本会话委派的子 Agent；其它会话的归档成员不在此列。'
  }
  return props.stage === 'context'
    ? '本机历史账本（跨对话）：Token、耗时、上下文注入与最近节奏，用于回看累计运行；不代表当前对话。'
    : '项目 Agent 档案与跨会话历史：当前主控 + 其它会话的归档子 Agent、角色编成，以及本机历史子 Agent 运行。'
})
const contextCount = computed(() => data.value ? fmtInt(data.value.conversation.turns) + ' 轮' : '—')
const historyCount = computed(() => data.value ? fmtInt(data.value.scope.ledger_turns) + ' 轮' : '—')
const scopedTurns = computed(() => {
  if (!data.value) return '—'
  return scope.value === 'conversation' ? fmtInt(data.value.conversation.turns) + ' 轮' : fmtInt(data.value.scope.sampled_turns) + ' 轮明细'
})
</script>

<template>
  <div class="ins-scope ins-pane ins-pane-embed">
    <div ref="scrollEl" class="ins-scroll">
      <header class="ins-head ins-head-embed">
        <div class="ins-head-copy">
          <div class="ins-eyebrow"><span class="ins-eyebrow-line"></span>运行洞察 · {{ stageLabel }}<span class="ins-eyebrow-sep">/</span>{{ scope === 'conversation' ? '当前对话' : '历史账本' }}</div>
          <h2>{{ heading }}</h2>
          <p>{{ subtitle }}</p>
        </div>
        <div class="ins-head-actions">
          <div class="ins-scope-switch" role="group" aria-label="运行洞察统计范围">
            <button type="button" class="ins-scope-btn" :class="{ on: scope === 'conversation' }" :aria-pressed="scope === 'conversation'" @click="setScope('conversation')">
              <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 11.5a8 8 0 0 1-8 8H5l-3 2 1.8-5A8 8 0 1 1 20 11.5Z" /></svg>
              <span>当前对话</span><small>{{ contextCount }}</small>
            </button>
            <button type="button" class="ins-scope-btn" :class="{ on: scope === 'history' }" :aria-pressed="scope === 'history'" @click="setScope('history')">
              <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h16v14H4z" /><path d="M8 9h8M8 13h5" /></svg>
              <span>历史账本</span><small>{{ historyCount }}</small>
            </button>
          </div>
          <button type="button" class="ins-refresh" :disabled="loading || refreshing" @click="load(true)">
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2.3 6M20 5v6h-6" /></svg>
            {{ refreshing ? '刷新中…' : '刷新数据' }}
          </button>
        </div>
      </header>

      <div class="ins-scope-strip" :class="'is-' + scope">
        <span class="ins-scope-strip-ico" aria-hidden="true">
          <svg v-if="scope === 'conversation'" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11.5a8 8 0 0 1-8 8H5l-3 2 1.8-5A8 8 0 1 1 20 11.5Z" /></svg>
          <svg v-else viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></svg>
        </span>
        <span v-if="scope === 'conversation'"><b>当前对话范围</b> · 共 {{ scopedTurns }}；切换右栏会话会按新对话重新读取，不带入上一段对话。</span>
        <span v-else><b>跨对话历史范围</b> · 本机累计账本与项目归档，<b>不代表当前对话</b>；切回「当前对话」可看本会话自己的统计。</span>
        <span class="ins-scope-strip-meta">{{ updatedAt ? '更新于 ' + updatedAt : '等待账本' }} · 只读<template v-if="generating"> · 生成中自动更新</template></span>
      </div>

      <div v-if="error && data" class="ins-inline-error" role="alert">
        <span>刷新失败：{{ error }}。当前仍显示上一次成功读取的数据。</span>
        <button type="button" @click="load(true)">重试</button>
      </div>

      <div v-if="loading" class="ins-loading" role="status" aria-live="polite">
        <div class="ins-skel-row">
          <div v-for="n in 5" :key="n" class="ins-skel ins-skel-kpi"></div>
        </div>
        <div class="ins-skel ins-skel-chart"></div>
        <div class="ins-skel-row">
          <div class="ins-skel ins-skel-half"></div>
          <div class="ins-skel ins-skel-half"></div>
        </div>
        <p class="ins-loading-note">正在读取当前对话、本机账本与 Agent 花名册…</p>
      </div>

      <div v-else-if="error && !data" class="ins-error-panel" role="alert">
        <span class="ins-error-ico" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3.2 2.8 19.2h18.4L12 3.2Z" /><path d="M12 9v5M12 16.8v.4" /></svg>
        </span>
        <h2>运行洞察暂时没有读到数据</h2>
        <p>{{ error }}</p>
        <p class="ins-error-hint">请确认本地后端服务已启动，再点重试。这里不会用演示数据冒充真实运行。</p>
        <button type="button" class="ins-primary-btn" @click="load()">重新加载</button>
      </div>

      <div v-else-if="data" class="ins-stage-body" :data-stage="stage" :data-scope="scope">
        <template v-if="scope === 'conversation'">
          <ConversationContext v-if="stage === 'context'" :data="data" :live-context="liveContext" :session-title="sessionTitle || data.conversation.title" @show-history="setScope('history')" />
          <ConversationFleet v-else :data="data" :session-title="sessionTitle || data.conversation.title" @show-history="setScope('history')" />
        </template>
        <template v-else>
          <ContextInsights v-if="stage === 'context'" :data="data" :live-context="liveContext" :session-title="sessionTitle || data.conversation.title" />
          <FleetInsights v-else :data="data" />
        </template>
      </div>
    </div>
  </div>
</template>
