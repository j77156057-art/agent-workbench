<script setup lang="ts">
// AI 运行台：把 harness 后端能力（会话 / 逐轮轨迹 / 技能与钩子）
// 做成普通人看得懂的面板。静态预览（无后端）时自动使用演示数据。
//
// 2026-10-19：删掉「花费」tab —— 费用展示、预算上限、每分钟限流早已在
// 设置页「用量与费用」分区（SettingsView.vue），同一个数字在两处显示、
// 两处可改，是纯粹的对账歧义。唯一被移走时无处可去的动作是「计数清零」，
// 已补进设置页的用量分区（resetSpent）。这里只留「这张表在讲什么」。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { fmtTime } from '../../shared/format'
import {
  harnessApi, setSessionId, getSessionId, startNewSession, fmtTraceError,
  type SessionInfo,
  type TraceItem, type TraceSummary, type SkillInfo, type SkillRegressionReport,
  agentApi, evaluationApi, type LangSmithStatus, type EvalResult,
} from '../api'
import {
  demoMode,
  demoSessions, demoTraceItems, demoTraceSummary, demoSkills, demoHooks,
} from '../composables/demo'
import { useWorkbench } from '../composables/workbench'
import { appEvents } from '../eventBus'
import { costLabel } from '../composables/costLabel'

const { openFlow } = useWorkbench()

const open = ref(false)
const tab = ref<'sessions' | 'trace' | 'skills' | 'evaluations'>('sessions')
const loading = ref(false)
const error = ref('')

const sessions = ref<SessionInfo[]>([])
/** 当前标签页的会话 id：用于在列表里高亮「当前会话」。 */
const currentId = ref(getSessionId())
const traces = ref<TraceItem[]>([])
const traceSummary = ref<TraceSummary | null>(null)
const skills = ref<SkillInfo[]>([])
const evaluations = ref<EvalResult[]>([])
const skillsDir = ref('')
type RegressionState = { loading: boolean; report: SkillRegressionReport | null; error: string }
const regressions = ref<Record<string, RegressionState>>({})
const regressionBaselines = ref<Record<string, string>>({})
const hooksCounts = ref<Record<string, number>>({ pre_tool: 0, post_tool: 0, pre_turn: 0, post_turn: 0 })
const hooksWorkflowCounts = ref<Record<string, number>>({})
const hookKinds = ref<string[]>([])
const hookBreakpoints = ref<Record<string, { enabled?: boolean; block?: boolean; match?: string; reason?: string }>>({})
const breakpointKind = ref('before_tool')
const breakpointMatch = ref('')
const breakpointReason = ref('')
const breakpointBlock = ref(true)
const hooksTotal = computed(() => Object.values(hooksCounts.value).reduce((a, b) => a + b, 0))

const actionMsg = ref('')
const langsmith = ref<LangSmithStatus | null>(null)

const TABS = [
  { key: 'sessions', label: '对话' },
  { key: 'trace', label: '操作记录' },
  { key: 'skills', label: '技能与扩展' },
  { key: 'evaluations', label: '评估' },
] as const

/**
 * 每轮的花费。0 元时带上「这个 0 是什么意思」——免费 / 本地 / **未配置单价**
 * 三者数字一样但含义完全不同，缺了这层用户会以为系统在乱算账。
 * 逐轮 trace 里没有 pricing_state 字段（那是按 provider 聚合的），
 * 所以这里退到纯金额，由设置页的供应商表承担解释。
 */
function money(v: number | null | undefined): string {
  return costLabel(v)
}
function ago(iso: string): string {
  const t = new Date(iso).getTime()
  if (!Number.isFinite(t)) return iso
  const d = Date.now() - t
  const m = Math.floor(d / 60000)
  if (m < 1) return '刚刚'
  if (m < 60) return `${m} 分钟前`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h} 小时前`
  return new Date(iso).toLocaleDateString('zh-CN')
}
function fmtMs(ms: number): string {
  if (!ms) return '—'
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(1)}s`
}
function outcomeTag(item: TraceItem): { text: string; cls: string } {
  if (item.aborted) return { text: '已停止', cls: 'hp-tag-stop' }
  if (item.error) return { text: '出错', cls: 'hp-tag-err' }
  if (item.outcome === 'completed') return { text: '完成', cls: 'hp-tag-ok' }
  return { text: item.outcome || '完成', cls: 'hp-tag-ok' }
}
function toolNames(item: TraceItem): string[] {
  return (item.steps || []).map((s) => s.action)
}
function providerLabel(p: string): string {
  if (!p) return '测试/离线'
  if (p === '?') return '未知'
  return p
}
function langsmithText(): string {
  if (!langsmith.value) return '未读取'
  if (langsmith.value.enabled) {
    const pending = Number(langsmith.value.pending_exports || 0)
    return `已启用 · ${langsmith.value.project || 'default'}${pending ? ` · 待发送 ${pending}` : ''}`
  }
  if (!langsmith.value.installed) return 'SDK 未安装'
  if (!langsmith.value.key_configured) return '未配置密钥'
  return '未启用'
}
/** 未启用时给用户的可执行指引（环境变量配置后重启服务生效）。 */
const langsmithGuide = computed(() => {
  const ls = langsmith.value
  if (!ls || ls.enabled) return ''
  if (!ls.installed) return '先在当前 Python 环境安装 langsmith 包，再配置环境变量后重启服务。'
  if (!ls.key_configured) {
    return '设置环境变量 LANGCHAIN_API_KEY=你的密钥（可选 LANGCHAIN_PROJECT 指定项目名），再把 DOCMIND_LANGSMITH=1 后重启服务。'
  }
  return '密钥已就绪：设置 DOCMIND_LANGSMITH=1（或 LANGCHAIN_TRACING_V2=true）后重启服务即可开启轨迹上报。'
})
// 项目页需要组织/工作区 id，无法本地拼出，直接给 Smith 入口
const langsmithSmithUrl = computed(() => 'https://smith.langchain.com/')
function skillHistoryText(skill: SkillInfo): string {
  return (skill.history_versions || []).map(item => item.version || '—').join('、')
}
function percent(value: number | null | undefined): string {
  return value === null || value === undefined ? '未设置' : `${(value * 100).toFixed(1)}%`
}
function regressionStatus(report?: SkillRegressionReport | null): string {
  if (!report) return '未读取'
  if (!report.scored) return '待评估'
  if (report.regressed) return report.baseline_success_rate === null ? '低于阈值' : '低于基线'
  return report.baseline_success_rate === null ? '未设基线' : '达到基线'
}
function evalStatus(status?: string): string {
  return ({
    passed: '通过', failed: '失败', unscored: '未评分',
    error: '评估出错', inconclusive: '无法判定',
  } as Record<string, string>)[String(status || '')] || String(status || '未知')
}
function evalScore(score?: number | null): string {
  return score === null || score === undefined ? '—' : `${Math.round(score * 100)}%`
}
async function loadSkillRegression(skill: SkillInfo) {
  const rawBaseline = String(regressionBaselines.value[skill.name] ?? '').trim()
  const baselinePercent = rawBaseline ? Number(rawBaseline) : null
  if (baselinePercent !== null && (!Number.isFinite(baselinePercent) || baselinePercent < 0 || baselinePercent > 100)) {
    regressions.value = {
      ...regressions.value,
      [skill.name]: { loading: false, report: null, error: '基线需为 0–100 的数值' },
    }
    return
  }
  regressions.value = {
    ...regressions.value,
    [skill.name]: { loading: true, report: null, error: '' },
  }
  try {
    const result = await harnessApi.skillRegression(
      skill.name, baselinePercent === null ? undefined : baselinePercent / 100,
    )
    regressions.value = {
      ...regressions.value,
      [skill.name]: { loading: false, report: result.report, error: '' },
    }
  } catch (e) {
    regressions.value = {
      ...regressions.value,
      [skill.name]: { loading: false, report: null, error: (e as Error).message || '回归报告读取失败' },
    }
  }
}
function loadSkillRegressions(items: SkillInfo[]) {
  regressions.value = {}
  void Promise.all(items.map(loadSkillRegression))
}
async function loadAll() {
  loading.value = true
  error.value = ''
  currentId.value = getSessionId()   // 每次刷新列表时同步「当前会话」标记
  try {
    if (demoMode.value) {
      sessions.value = [...demoSessions]
      traces.value = [...demoTraceItems]
      traceSummary.value = demoTraceSummary as unknown as TraceSummary
      skills.value = [...demoSkills.items]
      evaluations.value = []
      skillsDir.value = demoSkills.skills_dir
      regressions.value = {}
      hooksCounts.value = { ...demoHooks.counts }
      langsmith.value = { ok: true, installed: true, key_configured: true, enabled: false, realtime: false, project: 'demo' }
      return
    }
    const [s, t, sk, hk, smith, evals] = await Promise.all([
      harnessApi.sessions(),
      harnessApi.trace(30),
      harnessApi.skills(),
      harnessApi.hooks(),
      agentApi.langsmith().catch(() => null),
      evaluationApi.list(30).catch(() => null),
    ])
    sessions.value = s.items || []
    traces.value = t.items || []
    traceSummary.value = t.summary
    skills.value = sk.items || []
    evaluations.value = evals?.items || []
    skillsDir.value = sk.skills_dir
    loadSkillRegressions(skills.value)
    hooksCounts.value = hk.counts || hooksCounts.value
    hooksWorkflowCounts.value = hk.workflow_counts || hooksWorkflowCounts.value
    hookKinds.value = hk.workflow_kinds || hookKinds.value
    hookBreakpoints.value = hk.breakpoints || hookBreakpoints.value
    if (smith) langsmith.value = smith
  } catch (e) {
    error.value = (e as Error).message || '数据获取失败'
  } finally {
    loading.value = false
  }
}

watch(open, (v) => { if (v) void loadAll() })

// 项目切换：会话按项目隔离，面板开着时必须重拉（否则仍显示旧项目的会话列表）。
function onProjectChanged() {
  currentId.value = getSessionId()
  if (open.value) void loadAll()
}
onMounted(() => {
  window.addEventListener('docmind:project-changed', onProjectChanged)
})
onBeforeUnmount(() => {
  window.removeEventListener('docmind:project-changed', onProjectChanged)
  open.value = false
})
async function removeSession(id: string) {
  if (demoMode.value) {
    sessions.value = sessions.value.filter((x) => x.session_id !== id)
    actionMsg.value = '演示数据已移除（刷新后恢复）'
    return
  }
  if (!window.confirm(`删除会话「${id}」的历史记录？此操作不可恢复。`)) return
  const r = await harnessApi.deleteSession(id)
  if (!r.ok) return
  sessions.value = sessions.value.filter((x) => x.session_id !== id)
  // 删掉的正是当前会话：自动切到一段全新会话并让助手刷新（否则会停在已删除的空 id 上）。
  if (id === currentId.value) {
    currentId.value = await startNewSession()
    open.value = false
    appEvents.emit('docmind:focus-chat', { reload: true })
  }
}
/** 继续某段历史对话：把该 session_id 切为当前会话并让 AI 助手回灌其历史。 */
async function continueSession(id: string) {
  if (demoMode.value) { actionMsg.value = '演示模式不能续聊'; return }
  if (!await setSessionId(id)) { actionMsg.value = '该会话正在另一个页面使用，请先关闭那个页面。'; return }
  currentId.value = id
  open.value = false
  appEvents.emit('docmind:focus-chat', { reload: true })
}
/** 开一段全新对话：切到全新 session id（新 id 无历史），让 AI 助手显示空态。 */
async function newSession() {
  if (demoMode.value) { actionMsg.value = '演示模式不能新建会话'; return }
  currentId.value = await startNewSession()
  open.value = false
  appEvents.emit('docmind:focus-chat', { reload: true })
}
async function clearTraces() {
  if (demoMode.value) { traces.value = []; actionMsg.value = '演示记录已清空（刷新后恢复）'; return }
  if (!window.confirm('清空全部操作记录（trace 账本）？')) return
  await harnessApi.clearTrace()
  void loadAll()
}
async function reloadSkills() {
  if (demoMode.value) { actionMsg.value = '演示模式无需重载'; return }
  const r = await harnessApi.reloadSkills()
  actionMsg.value = r.ok ? `已重载，发现 ${r.count ?? 0} 个技能` : '重载失败'
  void loadAll()
}
async function rollbackSkill(skill: SkillInfo) {
  if (demoMode.value) { actionMsg.value = '演示模式不能回滚技能'; return }
  if (skill.source !== 'user') return
  if (!window.confirm(`回滚技能「${skill.name}」到上一版本？`)) return
  try {
    const result = await harnessApi.rollbackSkill(skill.name)
    actionMsg.value = result.ok ? (result.restored_previous ? '已恢复上一版本' : '已移除该技能') : (result.error || '回滚失败')
    if (result.ok) void loadAll()
  } catch (e) {
    const extra = (e as { extra?: Record<string, unknown> })?.extra || {}
    actionMsg.value = extra.approval_required
      ? '回滚需要审批：' + String(extra.message || '在审批台账确认后再次点回滚')
      : ((e as Error)?.message || '回滚失败')
  }
}
const editingSkill = ref<string | null>(null)
const editDraft = ref({ description: '', body: '', version: '' })
const editBusy = ref(false)
/** 更新编辑器预填当前正文：update 是全量覆写，空起手等于静默替换用户指令。 */
async function startEditSkill(skill: SkillInfo) {
  if (demoMode.value) { actionMsg.value = '演示模式不能编辑技能'; return }
  if (skill.source !== 'user') return
  const r = await harnessApi.skillRead(skill.name)
  if (!r.ok) { actionMsg.value = r.error || '读取技能正文失败'; return }
  editDraft.value = {
    description: r.description || skill.description || '',
    body: r.body || '',
    version: r.version || skill.version || '1.0.0',
  }
  editingSkill.value = skill.name
}
async function saveEditSkill(skill: SkillInfo) {
  if (editBusy.value) return
  editBusy.value = true
  try {
    const result = await harnessApi.skillUpdate({
      name: skill.name,
      description: editDraft.value.description,
      body: editDraft.value.body,
      version: editDraft.value.version || '1.0.0',
    })
    if (result.ok) {
      actionMsg.value = '已更新技能，旧版本存入历史'
      editingSkill.value = null
      void loadAll()
    } else {
      actionMsg.value = result.error || '更新失败'
    }
  } catch (e) {
    // postJson 对 ok:false 抛 FsApiError；审批门 payload 在 extra 里。
    const extra = (e as { extra?: Record<string, unknown> })?.extra || {}
    actionMsg.value = extra.approval_required
      ? '更新需要审批：' + String(extra.message || '在审批台账确认后再次点保存更新')
      : ((e as Error)?.message || '更新失败')
  } finally {
    editBusy.value = false
  }
}
async function reloadHooks() {
  if (demoMode.value) { actionMsg.value = '演示模式无需重载'; return }
  const r = await harnessApi.reloadHooks()
  actionMsg.value = r.ok ? '钩子已重载' : '重载失败'
  void loadAll()
}
async function saveHookBreakpoint() {
  try {
    const r = await harnessApi.setHookBreakpoint({
      kind: breakpointKind.value, enabled: true, block: breakpointBlock.value,
      match: breakpointMatch.value, reason: breakpointReason.value,
    })
    actionMsg.value = r.ok ? `已保存断点：${breakpointKind.value}` : (r.error || '断点保存失败')
    if (r.ok) void loadAll()
  } catch (e) { actionMsg.value = (e as Error).message || '断点保存失败' }
}
async function removeHookBreakpoint(kind: string) {
  try {
    const r = await harnessApi.removeHookBreakpoint(kind)
    actionMsg.value = r.ok ? `已移除断点：${kind}` : (r.error || '断点移除失败')
    if (r.ok) void loadAll()
  } catch (e) { actionMsg.value = (e as Error).message || '断点移除失败' }
}

/** 供顶栏「工具」菜单外部唤起。 */
function show() { open.value = true }
defineExpose({ show })
</script>

<template>
  <div class="hp">
    <button class="hp-trigger" :title="'AI 运行台：花费 / 历史对话 / 每步操作记录 / 技能扩展'" @click="open = !open">
      <svg width="13" height="13" viewBox="0 0 13 13" fill="none">
        <path d="M1 6.5 H3.2 L4.6 2 L6.8 11 L8.2 6.5 H12" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
      <span class="hp-label">AI 运行台</span>
    </button>

    <template v-if="open">
      <Teleport to="body">
        <div class="hp-backdrop wb-modal-backdrop" @click="open = false" />
        <div class="hp-pop wb-modal-shell" role="dialog" aria-modal="true" aria-label="AI 运行台">
        <div class="hp-head wb-modal-head">
          <div>
            <b>AI 运行台</b>
            <p>看 AI 聊过哪些对话、每步做了什么、装了哪些扩展。花费与预算在设置里看。</p>
          </div>
          <button class="hp-x" title="关闭" @click="open = false">×</button>
        </div>

        <div v-if="demoMode" class="hp-demo">
          示例演示模式：以下是演示数据。在本地启动 DocMind 桌面端后，这里会显示你的真实记录。
        </div>
        <p v-if="error" class="hp-err">{{ error }} <button class="hp-link" @click="loadAll">重试</button></p>
        <p v-if="actionMsg" class="hp-actionmsg">{{ actionMsg }}</p>

        <div class="hp-facts" aria-label="运行台概览">
          <span><small>会话</small><b>{{ sessions.length }}</b></span>
          <span><small>运行记录</small><b>{{ traces.length }}</b></span>
          <span><small>技能</small><b>{{ skills.length }}</b></span>
          <span class="hp-fact-status" :class="{ on: langsmith?.enabled }"><small>轨迹上报</small><b>{{ langsmith?.enabled ? '已开启' : '未开启' }}</b></span>
        </div>

        <div class="hp-tabs" aria-label="运行台数据域">
          <button v-for="(t, i) in TABS" :key="t.key" :class="{ active: tab === t.key }" @click="tab = t.key"><span>{{ String(i + 1).padStart(2, '0') }}</span>{{ t.label }}</button>
        </div>

        <!-- ---------------- 对话 ---------------- -->
        <div v-if="tab === 'sessions'" class="hp-pane">
          <div class="hp-sesshead">
            <p class="hp-plain">每段对话都会单独保存，互不串台。删除后该段问答历史不可恢复。</p>
            <button class="hp-btn sm" title="开始一段全新对话（当前会话保留在列表里，可随时「继续」）" @click="newSession">+ 新会话</button>
          </div>
          <div v-if="!sessions.length" class="hp-empty">还没有保存的对话。到下方「AI 助手」问一个问题试试。</div>
          <div v-else class="hp-list">
            <div v-for="s in sessions" :key="s.session_id" class="hp-item wb-card" :class="{ on: s.session_id === currentId }">
              <div class="hp-item-main">
                <b>{{ s.session_id }}<span v-if="s.session_id === currentId" class="hp-cur">当前</span></b>
                <span>{{ s.turns }} 轮问答<template v-if="s.has_summary"> · 已生成早期摘要</template></span>
                <em>{{ ago(s.updated_at) }}（{{ fmtTime(s.updated_at) }}）</em>
              </div>
              <button class="hp-btn sm" title="切到这段对话并载入其历史" @click="continueSession(s.session_id)">继续</button>
              <button class="hp-btn danger sm" title="删除这段对话" @click="removeSession(s.session_id)">删除</button>
            </div>
          </div>
        </div>

        <!-- ---------------- 轨迹 ---------------- -->
        <div v-else-if="tab === 'trace'" class="hp-pane">
          <div v-if="traceSummary" class="hp-metrics" aria-label="运行记录汇总">
            <span><small>回答轮次</small><b>{{ traceSummary.turns }}</b></span>
            <span><small>累计 token</small><b>{{ traceSummary.total_tokens.toLocaleString() }}</b></span>
            <span><small>平均每轮</small><b>{{ fmtMs(traceSummary.avg_elapsed_ms) }}</b></span>
            <span><small>错误</small><b :class="{ bad: traceSummary.errors > 0 }">{{ traceSummary.errors }}</b></span>
            <span><small>中止</small><b>{{ traceSummary.aborted }}</b></span>
          </div>
          <p class="hp-plain">AI 每轮回答调用了哪些工具、用了多少 token、结果如何，都记在这里（不记录对话正文，只记操作元数据）。</p>
          <!-- LangSmith 轨迹：只显示状态与开启指引，不在应用内做在线配置 -->
          <div v-if="langsmith" class="hp-ls" :class="{ on: langsmith.enabled }">
            <div class="hp-ls-head">
              <b>LangSmith 轨迹</b>
              <span class="hp-ls-badge" :class="langsmith.enabled ? 'ok' : 'off'">{{ langsmith.enabled ? '已开启' : '未开启' }}</span>
              <span class="hp-ls-text">{{ langsmithText() }}</span>
            </div>
            <template v-if="langsmith.enabled">
              <p class="hp-ls-line">
                项目 <b>{{ langsmith.project || 'default' }}</b> · {{ langsmith.realtime ? '实时上报' : '后台批量上报' }}
                <template v-if="Number(langsmith.pending_exports || 0)"> · 待发送 {{ langsmith.pending_exports }}</template>
                ，在对话框里每个工作流卡片的事件与子代理步骤可与此处的运行轨迹对应。
              </p>
              <p class="hp-ls-line" v-for="(failure, i) in (langsmith.recent_export_errors || []).slice(-3)" :key="i" :title="failure.error">
                <span class="hp-ls-err">上报异常</span> {{ failure.name || 'run' }}：{{ failure.error || '未知错误' }}
              </p>
              <a class="hp-linkline" :href="langsmithSmithUrl" target="_blank" rel="noreferrer">前往 LangSmith 查看运行轨迹 ↗</a>
            </template>
            <p v-else class="hp-ls-guide">{{ langsmithGuide }}</p>
          </div>
          <div v-if="!traces.length" class="hp-empty">暂无操作记录。</div>
          <div v-else class="hp-list">
            <div v-for="it in traces" :key="it.turn_id" class="hp-trace wb-card">
              <div class="hp-trace-head">
                <span class="hp-time">{{ fmtTime(it.ts) }}</span>
                <span class="hp-model">{{ providerLabel(it.provider) }}<template v-if="it.model"> · {{ it.model }}</template></span>
                <span :class="['hp-tag', 'wb-status-chip', outcomeTag(it).cls]">{{ outcomeTag(it).text }}</span>
                <span class="hp-spacer" />
                <span class="hp-nums">{{ it.total_tokens.toLocaleString() }} token · {{ money(it.cost_cny) }} · {{ fmtMs(it.elapsed_ms) }}<template v-if="it.cache_read_tokens"> · <span class="hp-cache">缓存命中 {{ it.cache_read_tokens.toLocaleString() }}</span></template></span>
              </div>
              <div v-if="toolNames(it).length" class="hp-tools">
                <i v-for="(a, i) in toolNames(it)" :key="i">{{ a }}</i>
              </div>
              <div v-else-if="it.error" class="hp-traceerr">{{ fmtTraceError(it.error) }}</div>
            </div>
          </div>
          <div class="hp-footrow">
            <a class="hp-linkline" href="/trace.html" target="_blank" rel="noreferrer" title="独立页：筛选 / 自动刷新 / 清空全部操作记录">打开完整轨迹总览 ↗</a>
            <button class="hp-btn sm" title="把每轮问答画成「提问→思考→调工具→回答」节点流水线" @click="open = false; openFlow()">流程图查看</button>
            <button class="hp-btn sm" @click="clearTraces">清空记录</button>
          </div>
        </div>

        <!-- ---------------- 统一评估 ---------------- -->
        <div v-else-if="tab === 'evaluations'" class="hp-pane">
          <p class="hp-plain">规则评估与 LLM-judge 分开记录；judge 出错不会冒充通过，规则失败也不会被 judge 翻案。</p>
          <div v-if="!evaluations.length" class="hp-empty">暂无评估记录。黄金题或工作流产生结果后，会统一收在这里。</div>
          <div v-else class="hp-list">
            <article v-for="evaluation in evaluations" :key="evaluation.eval_id" class="hp-eval wb-card">
              <header class="hp-eval-head">
                <b>{{ evaluation.case_id || evaluation.eval_id }}</b>
                <span class="hp-tag" :class="{ 'hp-tag-ok': evaluation.status === 'passed', 'hp-tag-err': evaluation.status === 'failed' || evaluation.status === 'error' }">{{ evalStatus(evaluation.status) }}</span>
                <span class="hp-spacer" />
                <span v-if="evaluation.baseline_diff && evaluation.status !== 'inconclusive'" class="hp-tag" :class="{ 'hp-tag-ok': !evaluation.baseline_diff.regressed, 'hp-tag-err': evaluation.baseline_diff.regressed }">{{ evaluation.baseline_diff.regressed ? '基线回归' : '基线未回归' }}</span>
                <small>{{ evalScore(evaluation.score) }}</small>
              </header>
              <ul class="hp-eval-checks">
                <li v-for="check in evaluation.checks" :key="check.id">
                  <span :class="['hp-eval-dot', `is-${check.status}`]" aria-hidden="true" />
                  <b>{{ check.id }}</b>
                  <small>{{ check.kind === 'judge' ? '模型评审' : '规则' }}</small>
                  <span v-if="check.detail" class="hp-eval-detail">{{ check.detail }}</span>
                </li>
              </ul>
            </article>
          </div>
        </div>

        <!-- ---------------- 技能与扩展 ---------------- -->
        <div v-else-if="tab === 'skills'" class="hp-pane">
          <div class="hp-subhead">
            <b>技能</b>
            <button class="hp-btn sm" @click="reloadSkills">重新扫描</button>
          </div>
          <p class="hp-plain">技能是写给 AI 的「专项操作手册」：遇到对应任务时它会先读手册再动手。</p>
          <div v-if="!skills.length" class="hp-empty">
            还没有安装技能。把 SKILL.md 放进 .docmind/skills/ 目录后点「重新扫描」即可。
          </div>
          <div v-else class="hp-list">
            <div v-for="sk in skills" :key="sk.path" class="hp-skill wb-card">
              <b>{{ sk.name }}</b>
              <span>{{ sk.description }}</span>
              <em>适用：{{ sk.when_to_use }}</em>
              <small>版本 {{ sk.version || '—' }} · 使用 {{ sk.stats?.uses || 0 }} 次 · 成功 {{ sk.stats?.successes || 0 }} · 失败 {{ sk.stats?.failures || 0 }}</small>
              <div class="hp-regression" :class="{ bad: regressions[sk.name]?.report?.regressed }">
                <template v-if="regressions[sk.name]?.loading">
                  <small>回归报告读取中…</small>
                </template>
                <template v-else-if="regressions[sk.name]?.error">
                  <small>回归报告读取失败：{{ regressions[sk.name].error }}</small>
                  <button class="hp-btn sm" @click="loadSkillRegression(sk)">重试</button>
                </template>
                <template v-else-if="regressions[sk.name]?.report">
                  <div class="hp-regression-head">
                    <b>回归报告</b>
                    <span class="hp-regression-status">{{ regressionStatus(regressions[sk.name]?.report) }}</span>
                  </div>
                  <small v-if="regressions[sk.name]?.report?.scored">
                    成功率 {{ percent(regressions[sk.name]?.report?.success_rate) }} · 基线 {{ percent(regressions[sk.name]?.report?.baseline_success_rate) }} · 评估 {{ regressions[sk.name]?.report?.evaluated }} 次
                  </small>
                  <small v-else>暂无评估数据 · 基线 {{ percent(regressions[sk.name]?.report?.baseline_success_rate) }}</small>
                </template>
                <small v-else>未读取回归报告</small>
                <div class="hp-baseline">
                  <label>对比基线（%）
                    <input v-model="regressionBaselines[sk.name]" type="number" min="0" max="100" step="1" placeholder="未设置" :aria-label="`${sk.name} 对比基线百分比`" @keyup.enter="loadSkillRegression(sk)" />
                  </label>
                  <button class="hp-btn sm" type="button" :disabled="regressions[sk.name]?.loading" @click="loadSkillRegression(sk)">对比</button>
                </div>
              </div>
              <small v-if="sk.history_versions?.length" class="hp-skill-history">历史版本：{{ skillHistoryText(sk) }}</small>
              <button v-if="sk.source === 'user'" class="hp-btn sm hp-skill-rollback" @click="rollbackSkill(sk)">回滚</button>
              <button v-if="sk.source === 'user'" class="hp-btn sm hp-skill-rollback" @click="startEditSkill(sk)">更新</button>
              <div v-if="editingSkill === sk.name" class="hp-skill-edit">
                <label>描述<input v-model="editDraft.description" /></label>
                <label>版本<input v-model="editDraft.version" /></label>
                <textarea v-model="editDraft.body" rows="8" aria-label="技能正文"></textarea>
                <div class="hp-skill-edit-actions">
                  <button class="hp-btn sm" type="button" :disabled="editBusy" @click="saveEditSkill(sk)">保存更新</button>
                  <button class="hp-btn sm" type="button" @click="editingSkill = null">取消</button>
                </div>
              </div>
            </div>
          </div>

          <div class="hp-subhead" style="margin-top:14px">
            <b>自动钩子（高级）</b>
            <button class="hp-btn sm" @click="reloadHooks">重新扫描</button>
          </div>
          <p class="hp-plain">
            钩子是在「AI 每次调工具 / 每轮回答」前后自动运行的 Python 脚本，
            当前已启用 <b>{{ hooksTotal }}</b> 个
            （调工具前 {{ hooksCounts.pre_tool || 0 }} · 调工具后 {{ hooksCounts.post_tool || 0 }} ·
            每轮前 {{ hooksCounts.pre_turn || 0 }} · 每轮后 {{ hooksCounts.post_turn || 0 }}）。
            钩子与本服务同权限运行，只应放置你自己信任的脚本。
          </p>
          <div class="hp-hook-breakpoint">
            <div class="hp-subhead"><b>安全断点</b><small>仅允许预定义生命周期，不执行用户输入的代码</small></div>
            <div class="hp-row">
              <select v-model="breakpointKind">
                <option v-for="kind in hookKinds" :key="kind" :value="kind">{{ kind }}</option>
              </select>
              <input v-model="breakpointMatch" placeholder="匹配内容（可留空，匹配全部）" />
            </div>
            <div class="hp-row">
              <input v-model="breakpointReason" placeholder="暂停时展示给用户的原因" />
              <label class="hp-check"><input v-model="breakpointBlock" type="checkbox" /> 命中即暂停</label>
              <button class="hp-btn primary" @click="saveHookBreakpoint">保存断点</button>
            </div>
            <div v-if="Object.keys(hookBreakpoints).length" class="hp-hook-list">
              <div v-for="(item, kind) in hookBreakpoints" :key="kind" class="hp-hook-item">
                <span><b>{{ kind }}</b> · {{ item.match || '全部' }} · {{ item.block ? '阻断' : '仅记录' }}</span>
                <button class="hp-btn sm danger" @click="removeHookBreakpoint(String(kind))">移除</button>
              </div>
            </div>
          </div>
        </div>

        <!-- ---------------- 开发工作流已并入对话框：工作流卡片、子代理实时轨迹与人工审核都在聊天中展示 ---------------- -->
        </div>
      </Teleport>
    </template>
  </div>
</template>

<style scoped>
.hp { position: relative; }
.hp-trigger {
  display: inline-flex; align-items: center; gap: 6px;
  height: 28px; padding: 0 12px;
  border: 1px solid var(--border-2);
  background: var(--accent-soft);
  color: var(--accent-text);
  border-radius: 6px; font-size: var(--fs-sm); font-weight: 600; cursor: pointer;
  white-space: nowrap;
}
.hp-trigger:hover { border-color: var(--accent); filter: brightness(1.02); }
.hp-backdrop { position: fixed; inset: 0; z-index: 40; }
.hp-pop {
  position: fixed; right: 16px; top: 54px; z-index: 1001;
  width: 480px; max-width: calc(100vw - 32px);
  max-height: calc(100vh - 70px); overflow: auto;
  background: var(--bg-raised); border: 1px solid var(--border-2); border-radius: 14px;
  box-shadow: var(--mi-shadow-pop);
  padding: 16px 16px 14px;
}
.hp-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }
.hp-head b { font-size: var(--fs-body); color: var(--text); }
.hp-head p { margin: 4px 0 0; font-size: var(--fs-sm); color: var(--text-muted); }
.hp-x { border: none; background: transparent; font-size: var(--fs-lead); line-height: 1; color: var(--text-muted); cursor: pointer; padding: 2px 6px; border-radius: 6px; }
.hp-x:hover { background: var(--bg-hover); color: var(--text); }
.hp-demo { margin-top: 10px; font-size: var(--fs-sm); line-height: 1.6; color: var(--amber); background: var(--bg-raised); border: 1px solid color-mix(in srgb, var(--amber) 45%, transparent); border-radius: 8px; padding: 8px 10px; }
.hp-err { margin: 8px 0 0; font-size: var(--fs-sm); color: var(--danger); }
.hp-actionmsg { margin: 8px 0 0; font-size: var(--fs-sm); color: var(--green); }
.hp-eval { padding: 12px; }
.hp-eval-head { display: flex; align-items: center; gap: 8px; }
.hp-eval-head b { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hp-eval-head small { color: var(--text-muted); font-variant-numeric: tabular-nums; }
.hp-eval-checks { list-style: none; margin: 10px 0 0; padding: 0; display: grid; gap: 6px; }
.hp-eval-checks li { display: flex; align-items: center; gap: 6px; font-size: var(--fs-sm); }
.hp-eval-checks b { font-weight: 500; }
.hp-eval-checks small, .hp-eval-detail { color: var(--text-muted); }
.hp-eval-detail { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hp-eval-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--text-faint); flex: none; }
.hp-eval-dot.is-passed { background: var(--green); }
.hp-eval-dot.is-failed, .hp-eval-dot.is-error { background: var(--danger); }
.hp-eval-dot.is-inconclusive { background: var(--amber); }

.hp-tabs { display: flex; gap: 4px; margin: 12px 0 10px; background: var(--bg); padding: 4px; border-radius: 9px; }
.hp-tabs button {
  flex: 1; border: none; background: transparent; cursor: pointer;
  font-size: var(--fs-sm); font-weight: 600; color: var(--text-muted); padding: 6px 0; border-radius: 7px;
}
.hp-tabs button.active { background: var(--bg-raised); color: var(--accent-text); box-shadow: var(--mi-shadow-control); }
.hp-pane { font-size: var(--fs-sm); }
.hp-statgrid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
.hp-stat { background: var(--bg-raised); border: 1px solid var(--border-2); border-radius: 11px; padding: 10px 12px; display: flex; flex-direction: column; gap: 4px; }
.hp-stat span { font-size: var(--fs-cap); color: var(--text-muted); }
.hp-stat b { font-size: var(--fs-lead); color: var(--text); font-variant-numeric: tabular-nums; }
.hp-stat b.hp-none { color: var(--green); font-size: var(--fs-body); }
.hp-stat em { font-style: normal; font-size: var(--fs-cap); color: var(--text-muted); line-height: 1.4; }
.hp-plain { margin: 10px 0 0; font-size: var(--fs-sm); line-height: 1.75; color: var(--text-muted); }
.hp-row { display: flex; gap: 8px; margin-top: 10px; }
.hp-row input { flex: 1; min-width: 0; padding: 8px 10px; border: 1px solid var(--border-graphic); border-radius: 7px; font: inherit; color: var(--text); background: var(--bg-raised); outline: none; }
.hp-row select { min-width: 170px; padding: 8px 8px; border: 1px solid var(--border-graphic); border-radius: 7px; font: inherit; color: var(--text); background: var(--bg-raised); outline: none; }
.hp-row input:focus { border-color: var(--accent); background: var(--bg-raised); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 12%, transparent); }
.hp-btn { border: 1px solid var(--border-2); background: var(--bg-raised); color: var(--text); border-radius: 7px; padding: 8px 12px; font-size: var(--fs-sm); font-weight: 600; cursor: pointer; white-space: nowrap; }
.hp-btn:hover { border-color: var(--border); background: var(--bg-raised); }
.hp-btn.primary { --btn-fill: var(--accent); background: var(--accent); border-color: var(--accent-deep); color: var(--accent-ink); }
.hp-btn.primary:hover { filter: brightness(1.06); }
.hp-btn.danger { color: var(--danger); border-color: color-mix(in srgb, var(--danger) 35%, transparent); }
.hp-btn.danger:hover { background: color-mix(in srgb, var(--danger) 8%, transparent); border-color: color-mix(in srgb, var(--danger) 45%, transparent); }
.hp-btn.sm { padding: 4px 10px; font-size: var(--fs-cap); }
.hp-link { border: none; background: none; color: var(--accent-text); cursor: pointer; font: inherit; padding: 0; }
.hp-rateline { margin-top: 8px; font-size: var(--fs-cap); color: var(--text-muted); }
.hp-empty { margin-top: 10px; padding: 16px; text-align: center; font-size: var(--fs-sm); color: var(--text-muted); background: var(--bg-raised); border: 1px dashed var(--border-2); border-radius: 10px; line-height: 1.7; }
.hp-list { margin-top: 8px; display: flex; flex-direction: column; gap: 8px; max-height: 380px; overflow: auto; }
.hp-item { display: flex; align-items: center; gap: 8px; background: var(--bg-raised); border: 1px solid var(--border-2); border-radius: 10px; padding: 8px 12px; }
.hp-item-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.hp-item-main b { font-size: var(--fs-sm); color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hp-item-main span { font-size: var(--fs-cap); color: var(--text-muted); }
.hp-item-main em { font-style: normal; font-size: var(--fs-cap); color: var(--text-muted); }
.hp-item.on { border-color: var(--border-2); background: var(--accent-soft); box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 10%, transparent); }
.hp-cur { margin-left: 6px; font-size: var(--fs-cap); font-weight: 700; color: var(--accent-text); background: var(--accent-soft); border: 1px solid var(--border-2); border-radius: 999px; padding: 0 6px; }
.hp-sesshead { display: flex; align-items: center; gap: 10px; }
.hp-sesshead .hp-plain { flex: 1; margin: 0; }
.hp-sumline { font-size: var(--fs-sm); color: var(--text-muted); background: var(--bg-raised); border: 1px solid var(--border-2); border-radius: 9px; padding: 8px 10px; line-height: 1.8; }
.hp-sumline b { color: var(--text); }
.hp-sumline b.bad { color: var(--danger); }
.hp-trace { background: var(--bg-raised); border: 1px solid var(--border-2); border-radius: 10px; padding: 8px 12px; }
.hp-trace-head { display: flex; align-items: center; gap: 8px; font-size: var(--fs-cap); }
.hp-time { color: var(--text-muted); font-variant-numeric: tabular-nums; }
.hp-model { color: var(--accent-text); font-weight: 600; }
.hp-spacer { flex: 1; }
.hp-nums { color: var(--text-muted); font-variant-numeric: tabular-nums; }
.hp-cache { color: var(--green); font-weight: 600; }
.hp-tag { font-size: var(--fs-cap); font-weight: 700; padding: 2px 8px; border-radius: 999px; }
.hp-tag-ok { color: var(--green); background: color-mix(in srgb, var(--green) 10%, transparent); }
.hp-tag-err { color: var(--danger); background: color-mix(in srgb, var(--danger) 8%, transparent); }
.hp-tag-stop { color: var(--amber); background: color-mix(in srgb, var(--amber) 12%, transparent); }
.hp-tools { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }
.hp-tools i { font-style: normal; font-family: var(--font-mono); font-size: var(--fs-cap); color: var(--accent-text); background: var(--accent-soft); border: 1px solid var(--border-2); border-radius: 5px; padding: 1px 8px; }
.hp-traceerr { margin-top: 4px; font-size: var(--fs-cap); color: var(--danger); }
.hp-footrow { display: flex; align-items: center; justify-content: space-between; margin-top: 10px; }
.hp-linkline { font-size: var(--fs-sm); color: var(--accent-text); text-decoration: none; }
.hp-linkline:hover { text-decoration: underline; }
.hp-subhead { display: flex; align-items: center; justify-content: space-between; }
.hp-subhead b { font-size: var(--fs-sm); color: var(--text); }
.hp-skill { background: var(--bg-raised); border: 1px solid var(--border-2); border-radius: 10px; padding: 8px 12px; display: flex; flex-direction: column; gap: 4px; }
.hp-skill b { font-size: var(--fs-sm); color: var(--text); }
.hp-skill span { font-size: var(--fs-sm); color: var(--text-muted); line-height: 1.6; }
.hp-skill em { font-style: normal; font-size: var(--fs-cap); color: var(--accent-text); }
.hp-skill small { font-size: var(--fs-cap); color: var(--text-muted); }
.hp-skill-history { color: var(--accent-text) !important; }
.hp-regression { margin-top: 4px; padding: 8px 8px; border-left: 2px solid var(--border-strong); background: var(--bg); }
.hp-regression.bad { border-left-color: var(--danger); background: color-mix(in srgb, var(--danger) 7%, var(--bg)); }
.hp-regression-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 4px; }
.hp-regression-status { padding: 1px 4px; border: 1px solid var(--border-strong); border-radius: 4px; color: var(--text-muted) !important; font-size: var(--fs-cap) !important; line-height: 1.5 !important; white-space: nowrap; }
.hp-regression.bad .hp-regression-status { border-color: var(--danger); color: var(--danger) !important; font-weight: 600; }
.hp-regression .hp-btn { margin-top: 4px; }
.hp-baseline { display: flex; align-items: flex-end; gap: 6px; margin-top: 6px; }
.hp-baseline label { display: flex; align-items: center; gap: 6px; color: var(--text-muted); font-size: var(--fs-cap); }
.hp-baseline input { width: 72px; height: 26px; padding: 4px 6px; border: 1px solid var(--border-2); border-radius: 4px; background: var(--bg-raised); color: var(--text); font: inherit; }
.hp-baseline .hp-btn { margin-top: 0; }
.hp-skill-rollback { align-self: flex-start; margin-top: 4px; }
.hp-skill-edit { display: flex; flex-direction: column; gap: 6px; margin-top: 6px; }
.hp-skill-edit label { display: flex; flex-direction: column; gap: 2px; font-size: 12px; }
.hp-skill-edit input, .hp-skill-edit textarea { font: inherit; font-size: 12px; padding: 4px 6px; border: 1px solid var(--border); border-radius: 4px; background: var(--surface); color: var(--text); }
.hp-skill-edit textarea { font-family: var(--font-mono, monospace); resize: vertical; }
.hp-skill-edit-actions { display: flex; gap: 6px; }
.hp-hook-breakpoint { margin-top:10px; padding:8px 8px; border: 1px solid var(--border-2); border-radius:8px; background: var(--bg-raised); }
.hp-hook-breakpoint .hp-subhead { margin:0 0 6px; }
.hp-hook-breakpoint .hp-subhead small { color: var(--text-muted); font-size: var(--fs-cap); font-weight:400; margin-left:6px; }
.hp-hook-breakpoint select { min-width:125px; }
.hp-check { display:inline-flex; align-items:center; gap:4px; color: var(--text-muted); font-size: var(--fs-cap); white-space:nowrap; }
.hp-check input { margin:0; }
.hp-hook-list { display:flex; flex-direction:column; gap:4px; margin-top:8px; }
.hp-hook-item { display:flex; align-items:center; justify-content:space-between; gap:6px; padding:4px 6px; border-top: 1px solid var(--border-2); color: var(--text-muted); font-size: var(--fs-cap); }
.hp-hook-item b { color: var(--accent-text); }
/* LangSmith 状态卡：状态徽标 + 开启指引，不在应用内做在线配置 */
.hp-ls { margin:8px 0 10px; padding:8px 10px; border: 1px solid var(--border-2); border-radius:9px; background: var(--bg-raised); }
.hp-ls.on { border-color: color-mix(in srgb, var(--green) 35%, transparent); background: color-mix(in srgb, var(--green) 10%, transparent); }
.hp-ls-head { display:flex; align-items:center; gap:8px; }
.hp-ls-head b { font-size: var(--fs-sm); }
.hp-ls-badge { display:inline-flex; align-items:center; height:17px; padding:0 8px; border-radius:9px; font-size: var(--fs-cap); font-style:normal; font-weight:700; }
.hp-ls-badge.ok { color: var(--green); background: color-mix(in srgb, var(--green) 10%, transparent); }
.hp-ls-badge.off { color: var(--amber); background: color-mix(in srgb, var(--amber) 12%, transparent); }
.hp-ls-text { color: var(--text-muted); font-size: var(--fs-cap); }
.hp-ls-line { margin:6px 0 0; color: var(--text-muted); font-size: var(--fs-cap); line-height:1.6; }
.hp-ls-guide { margin:6px 0 0; color: var(--amber); font-size: var(--fs-cap); line-height:1.7; }
.hp-ls-err { display:inline-block; margin-right:4px; padding:0 4px; border-radius:4px; background: color-mix(in srgb, var(--danger) 8%, transparent); color: var(--danger); font-size: var(--fs-cap); font-style:normal; }
.hp-ls .hp-linkline { display:inline-block; margin-top:8px; }

/* v5 运行台：关键事实摘要 + 编号数据域 + 等宽技术明细。 */
.hp-pop { width: min(620px, calc(100vw - 32px)); padding: 16px; border-radius: 10px; }
.hp-head { padding-bottom: 10px; border-bottom: 1px solid var(--border); }
.hp-facts { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0; margin-top: 12px; border: 1px solid var(--border); border-radius: 6px; }
.hp-facts > span { display: flex; flex-direction: column; gap: 2px; padding: 8px 10px; border-right: 1px solid var(--border); }
.hp-facts > span:last-child { border-right: 0; }
.hp-facts small { color: var(--text-muted); font-size: var(--fs-cap); }
.hp-facts b { color: var(--text); font-family: var(--ui2-font-mono, var(--font-mono)); font-size: var(--fs-body); font-weight: 600; font-variant-numeric: tabular-nums; }
.hp-fact-status b { color: var(--amber); font-family: var(--font-ui); font-size: var(--fs-sm); }
.hp-fact-status.on b { color: var(--green); }
.hp-tabs { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0; margin: 12px 0; padding: 0; border: 1px solid var(--border); border-radius: 6px; overflow: hidden; background: transparent; }
.hp-tabs button { display: flex; align-items: center; justify-content: center; gap: 8px; padding: 8px 6px; border: 0; border-right: 1px solid var(--border); border-radius: 0; }
.hp-tabs button:last-child { border-right: 0; }
.hp-tabs button span { color: var(--text-faint); font-family: var(--ui2-font-mono, var(--font-mono)); font-size: var(--fs-cap); }
.hp-tabs button.active { box-shadow: inset 0 -2px 0 var(--accent); }
.hp-metrics { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); border: 1px solid var(--border); border-radius: 6px; }
.hp-metrics > span { display: flex; flex-direction: column; gap: 2px; padding: 8px; border-right: 1px solid var(--border); }
.hp-metrics > span:last-child { border-right: 0; }
.hp-metrics small { color: var(--text-muted); font-size: var(--fs-cap); }
.hp-metrics b { color: var(--text); font-family: var(--ui2-font-mono, var(--font-mono)); font-size: var(--fs-sm); font-variant-numeric: tabular-nums; }
.hp-metrics b.bad { color: var(--danger); }
.hp-item, .hp-trace, .hp-skill { border-radius: 6px; box-shadow: none; }
.hp-item.on { border-left: 2px solid var(--accent); box-shadow: none; }
.hp-item-main b, .hp-item-main em, .hp-time, .hp-model, .hp-nums, .hp-skill small, .hp-hook-item, .hp-ls-text { font-family: var(--ui2-font-mono, var(--font-mono)); font-variant-numeric: tabular-nums; }
.hp-trace-head { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 4px 8px; }
.hp-spacer { display: none; }
.hp-nums { grid-column: 1 / -1; line-height: 1.6; }
.hp-tools i { font-family: var(--ui2-font-mono, var(--font-mono)); }
.hp-skill { border-left: 2px solid var(--border-strong); }
.hp-hook-breakpoint { border-left: 2px solid var(--border-strong); border-radius: 6px; }
.hp-ls { border-radius: 6px; }
.hp-ls.on { border-left: 2px solid var(--green); background: var(--bg-raised); }
@media (max-width: 720px) {
  .hp-pop { right: 8px; width: calc(100vw - 16px); max-width: none; }
  .hp-facts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .hp-facts > span:nth-child(2) { border-right: 0; }
  .hp-facts > span:nth-child(-n+2) { border-bottom: 1px solid var(--border); }
  .hp-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .hp-metrics > span:nth-child(3) { border-right: 0; }
  .hp-metrics > span:nth-child(-n+3) { border-bottom: 1px solid var(--border); }
}
</style>
