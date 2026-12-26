<script setup lang="ts">
// AI 问答首页（/）：用大白话提问，AI 自动检索当前项目代码/资料后流式作答。
// 与代码工作台共享 api.ts / markdown / 主题变量 / 会话 session.js；
// 重操作（建索引、分区开发）统一收口到工作台，本页只保留问答必需能力。
import { computed, defineAsyncComponent, h, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import {
  aiApi, projectApi, kbApi, promptApi, harnessApi, contextApi, fsApi,
  getProjectId, startTabProbe, probeSoleDocMindTab,
} from '../workbench/api'
import type { ProjectInfo, SseEvent, SessionInfo, ContextUsage } from '../workbench/api'
import { demoMode, probeBackend } from '../workbench/composables/demo'
import { useModelConfig } from '../workbench/composables/useModelConfig'
import { useWorkflowGate } from '../workbench/composables/useWorkflowGate'
import { useOrphanWorkflow } from '../workbench/composables/useOrphanWorkflow'
import { useChatStream } from '../workbench/composables/useChatStream'
import AskSidebar from './components/AskSidebar.vue'
import AskMessage from './components/AskMessage.vue'
import GlobalTopNav from './components/GlobalTopNav.vue'
import AskComposer from './components/AskComposer.vue'
import FileViewer from './components/FileViewer.vue'
// 设置弹窗体积大（117KB）且低频：异步组件 + v-if，打开时才拉取
const ModelSettingsDialog = defineAsyncComponent(() => import('../workbench/components/ModelSettingsDialog.vue'))
// 平台助手已从工作台挪到问答页：记忆/上下文与卡片墙都复用工具体，按需加载，
// 不把记忆检查器/卡片墙整包塞进问答首屏。两者共用右侧栏外壳（顶部小标签切换）。
const RightSidebar = defineAsyncComponent(() => import('../workbench/components/RightSidebar.vue'))
// 统一对话框（confirm/prompt/alert）：记忆面板等复用工具体的删除确认依赖它，
// 问答页此前没挂，导致 askConfirm 永远 pending、删除按钮点了没反应。
const AppDialog = defineAsyncComponent(() => import('../workbench/components/AppDialog.vue'))
// 2026-12 两页融合：代码工作台只在第一次切到「工作台模式」时加载（单独 chunk + 懒加载样式），
// 问答首屏不必下载工作台整包；加载前显示轻量占位。
const UnifiedLoading = {
  render: () => h('div', { class: 'unified-wb-loading', role: 'status' }, '正在打开代码工作台…'),
}
const UnifiedLoadError = {
  render: () => h('div', { class: 'unified-wb-loading is-error', role: 'alert' }, '代码工作台加载失败，请刷新页面重试'),
}
const WorkbenchPane = defineAsyncComponent({
  loader: () => import('./WorkbenchPane.vue'),
  delay: 0,
  timeout: 60000,
  loadingComponent: UnifiedLoading,
  errorComponent: UnifiedLoadError,
})
// 完整设置（外观 / 模型 / 用量 / 运行…）在问答模式下同样可达：顶部齿轮直接打开，
// 不必先切到工作台。仅在问答模式挂载，避免和工作台自己的 SettingsView 实例重复。
const AskSettingsHost = defineAsyncComponent({
  loader: () => import('./SettingsHost.vue'),
  delay: 0,
  timeout: 60000,
  loadingComponent: { render: () => h('div', { class: 'ask-settings-loading', role: 'status' }, '正在打开设置…') },
  errorComponent: { render: () => h('div', { class: 'ask-settings-loading is-error', role: 'alert' }, '设置页加载失败，请刷新重试') },
})
// 运行洞察（上下文统计 / 多 Agent 编队）：独立只读面板，首次切到「运行洞察」再按需加载。
const InsightsPane = defineAsyncComponent({
  loader: () => import('./InsightsPane.vue'),
  delay: 0,
  timeout: 60000,
  loadingComponent: { render: () => h('div', { class: 'unified-wb-loading', role: 'status' }, '正在汇总运行洞察…') },
  errorComponent: { render: () => h('div', { class: 'unified-wb-loading is-error', role: 'alert' }, '运行洞察加载失败，请刷新页面重试') },
})
import type { ChatMsg, ChatTraceItem } from '../workbench/composables/chat-types'
import { finalAnswerText } from '../workbench/composables/chat-types'
import { extractFileRefs } from '../workbench/markdown'
import type { FileRef } from '../workbench/markdown'
import { onSkinChange } from '../workbench/skins'
// 面板开关直接复用工作台的 uiPanels：问答页没有工作台实例，同一份 ref 不会出现两套 UI。
import {
  memoryAgentId, memoryAgentLabel,
  openAgentWall, openAgentContext, closeRightSidebar,
} from '../workbench/uiPanels'
import { prefs } from './askPrefs'

// ---------------- 全局状态 ----------------
const projects = ref<ProjectInfo[]>([])
const currentPid = ref(getProjectId())

const messages = ref<ChatMsg[]>([])
let msgSeq = 1
const sending = ref(false)
const historyLoading = ref(false)

// ---------------- 工作区视图（2026-12 第三轮：顶部一级导航 + 胶囊子页签） ----------------
// 顶部 GlobalTopNav 只放产品级全局模式：AI 问答 / 代码工作台。
// 知识库、上下文、编队都绑定在「当前对话」的主区内，作为上下文条上的胶囊页签：
// 对话 / 出处 / 轨迹 / 知识库 / 上下文 / 编队——进入后上方始终显示当前对话标题，
// 切到某篇对话后看的就是那篇对话的知识库/统计，不再出现「顶栏全局入口不知道基于哪个对话」的歧义。
const SUB_TABS = [
  { key: 'chat', label: '对话' },
  { key: 'evidence', label: '出处' },
  { key: 'trace', label: '轨迹' },
  { key: 'knowledge', label: '知识库' },
  { key: 'context', label: '上下文' },
  { key: 'fleet', label: '编队' },
] as const
type AskTabKey = (typeof SUB_TABS)[number]['key']
const ASK_TAB_KEYS: readonly string[] = SUB_TABS.map(t => t.key)
function readAskTab(): AskTabKey {
  try {
    const saved = sessionStorage.getItem('docmind.askTab') || ''
    if (ASK_TAB_KEYS.includes(saved)) return saved as AskTabKey
  } catch { /* file:// 等环境忽略 */ }
  return 'chat'
}
const activeTab = ref<AskTabKey>(readAskTab())
watch(activeTab, (tab) => {
  try { sessionStorage.setItem('docmind.askTab', tab) } catch { /* ignore */ }
})
function selectTab(key: AskTabKey) {
  if (activeTab.value === key) return
  activeTab.value = key
  if (key === 'chat') void nextTick(followScroll)
}
/** WAI-ARIA tabs 键盘约定：左右/上下方向键、Home、End 在六个页签间移动并激活；Tab 仅停当前项。 */
function onSubtabKeydown(e: KeyboardEvent) {
  const keys = ['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp', 'Home', 'End']
  if (!keys.includes(e.key)) return
  const navEl = e.currentTarget as HTMLElement | null
  if (!navEl) return
  const btns = Array.from(navEl.querySelectorAll<HTMLButtonElement>('button[role="tab"][data-tab]'))
  if (!btns.length) return
  const current = btns.indexOf(document.activeElement as HTMLButtonElement)
  if (current < 0) return
  let next = current
  if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (current + 1) % btns.length
  else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (current - 1 + btns.length) % btns.length
  else if (e.key === 'Home') next = 0
  else if (e.key === 'End') next = btns.length - 1
  e.preventDefault()
  btns[next].focus()
  const key = btns[next].dataset.tab
  if (key) selectTab(key as AskTabKey)
}

const draft = ref('')
const attachmentError = ref('')
interface PendingImg { file: File; url: string }
const pendingImages = ref<PendingImg[]>([])

// 模型配置 / 联网 / 思考（与工作台对话台同一 composable，偏好本机共享）
const {
  modelConfig: config,
  settingsOpen: settingsVisible,
  webOn, thinkingOn,
  thinkingSupported, thinkingNative, thinkingEffective, visionSupported,
  toggleThinking, setThinkingLevel,
  loadModelConfig: loadConfig, onModelSaved,
} = useModelConfig({
  onSaved: (info) => {
    usage.value = null
    void loadAskContext()
    // 只有「对话模型真的不可用」才值得打断式提示。仅检索降级时弹「Ollama 状态需要关注」
    // 是又一次误导——embedding_provider 默认 ollama，云端用户每存一次设置就被告知
    // 有一件他并不需要关心的事坏了。
    if (info.ollama_status?.guidance) {
      showToast(info.ollama_status.blocks_conversation
        ? '设置已保存，但对话模型所在的 Ollama 不可用'
        : '设置已保存（知识库检索暂不可用，不影响问答）')
    } else showToast('模型设置已保存')
  },
})

// 问答「默认开关」：设置里勾的「深度思考/联网搜索默认开启」写进 docmind.chatThinking / chatWeb
// （useModelConfig 自己存的那份，问答页与工作台对话台共享），这里把 chip 状态跟着翻。
// 正在回答时不搅 —— 改设置不该影响已经在跑的这一轮。
// 绑共享 prefs 而不是自己挂 ASK_PREFS_EVENT：只有这两个值真的变了才翻 chip，
// 改「引用条数上限」之类无关偏好不再顺带搅动输入区。
watch(() => [prefs.defaultThinking, prefs.defaultWeb] as const, ([t, w]) => {
  if (sending.value) return
  setThinkingLevel(t ? 'medium' : 'off')
  webOn.value = w
})

const viewer = ref<{ path: string; line: number } | null>(null)
// 平台助手入口在左侧栏（和问答历史并列），不再挂顶栏按钮。
// 三块落点：对话=本页问答区，卡片墙=AgentWallPanel，上下文=MemoryContextPanel。
// 面板开关复用工作台 uiPanels 的 ref；本页没有工作台实例，不存在两套 UI 抢同一开关。
function focusAssistantChat() {
  setView('ask')
  closeRightSidebar()
  closeSidebar()
  activeTab.value = 'chat'
  void nextTick(() => composerRef.value?.focus())
}
function openAssistantWall() {
  setView('ask')
  openAgentWall()
  closeSidebar()
}
function openAssistantMemory() {
  setView('ask')
  openAgentContext('main', '平台助手')
  closeSidebar()
}
// 记忆面板的 --mi-* 令牌默认只有 [:root 浅色] 和 [data-skin='observatory' 深色] 两档，
// 问答页的深色皮肤叫 graphite/seed，所以显式把「当前皮肤是不是深色」写到 <html>，
// tokens 里多认一个 [data-assistant-dark='1']。只影响 .mp，不动问答页自己的皮肤令牌。
function syncAssistantDark() {
  const el = document.documentElement
  const dark = getComputedStyle(el).getPropertyValue('--skin-dark').trim() === '1'
  if (dark) el.dataset.assistantDark = '1'
  else delete el.dataset.assistantDark
}
syncAssistantDark()
const stopAssistantSkin = onSkinChange(() => syncAssistantDark())
onUnmounted(stopAssistantSkin)
onUnmounted(() => window.removeEventListener('popstate', onPopState))
onUnmounted(() => {
  window.removeEventListener('docmind:project-changed', onExternalWorkspaceChange)
  window.removeEventListener('docmind:workspace-synced', onExternalWorkspaceChange)
})

const ingestBusy = ref(false)
const ingestMsg = ref('')

const scrollEl = ref<HTMLElement | null>(null)
const stick = ref(true)
let toastTimer = 0
const toast = ref('')

const SUGGESTIONS = [
  { title: '读懂项目', hint: '快速理解结构与关键逻辑', icon: 'code', prompt: '梳理当前项目的目录结构、主要模块和入口文件。' },
  { title: '梳理资料', hint: '提炼要点，找到有据可循的答案', icon: 'file', prompt: '帮我总结已上传资料的核心内容，并标注信息来源。' },
  { title: '解决问题', hint: '分析报错，找到修改方向', icon: 'terminal', prompt: '帮我分析下面的问题，并给出修复建议：\n' },
]

// ---------------- 统一页视图：AI 问答 ⇄ 代码工作台（2026-12 融合） ----------------
// 两个原入口（/ 与 /workbench）现在是同一页的两种工作模式：共用左侧导航、知识库卡片与
// 视觉外壳；问答区保留挂载（切回不丢对话与滚动位置），工作台按需加载、独立 web-* 会话域。
type AskView = 'ask' | 'workbench'
const ASK_VIEW_TITLE = 'DocMind · AI 问答与代码工作台'
const WB_VIEW_TITLE = 'DocMind · 代码工作台'
function parseViewFromLocation(): AskView {
  try {
    const view = new URLSearchParams(location.search).get('view')
    if (view === 'workbench') return 'workbench'
    if (view === 'ask') return 'ask'
    return /\/workbench(?:\.html)?\/?$/i.test(location.pathname) ? 'workbench' : 'ask'
  } catch { return 'ask' }
}
const viewMode = ref<AskView>(parseViewFromLocation())
type SettingsTab = 'usage' | 'search' | 'mcp' | 'agent' | 'memory' | 'model' | 'runtime' | 'appearance'
const fullSettingsOpen = ref(false)
const fullSettingsTab = ref<SettingsTab>('appearance')
function applyDocumentTitle(mode: AskView) {
  document.title = mode === 'workbench' ? WB_VIEW_TITLE : ASK_VIEW_TITLE
}
/** 目标模式下应显示的地址：/workbench 直链保留原路径；否则用 / 与 ?view=workbench 表达。 */
function urlForView(mode: AskView): string | null {
  try {
    const url = new URL(window.location.href)
    const onWbPath = /\/workbench(?:\.html)?\/?$/i.test(url.pathname)
    if (mode === 'workbench') {
      if (!onWbPath) {
        url.pathname = '/'
        url.searchParams.set('view', 'workbench')
      }
    } else {
      if (onWbPath) url.pathname = '/'
      url.searchParams.delete('view')
    }
    return url.pathname + url.search + url.hash
  } catch { return null }
}
function syncViewUrl(mode: AskView) {
  const next = urlForView(mode)
  if (!next) return
  const now = location.pathname + location.search + location.hash
  if (next === now) return
  try { history.pushState({ docmindView: mode }, '', next) } catch { /* file:// 等环境忽略 */ }
}
let syncingProject = false
/**
 * 工作台绑定/切换项目后同步问答上下文：
 *  · 未绑定 → 首次绑定：保留当前正在看的对话（旧无项目会话仍有效），只补项目/资料/配置；
 *  · 项目 A → 项目 B：旧对话属于旧项目，必须停在旧项目并换新会话，不能把旧上下文带过来。
 */
async function syncAskProjectAfterWorkbench() {
  if (demoMode.value || syncingProject) return
  const pid = getProjectId()
  if (pid === currentPid.value) {
    if (backendOnline.value) void refreshSessionList()
    return
  }
  syncingProject = true
  const prevPid = currentPid.value
  try {
    currentPid.value = pid
    await reloadAll()
    if (!prevPid) {
      await refreshSessionList()
      await loadAskContext()
      if (!messages.value.length && backendOnline.value) {
        await restoreHistory()
        await nextTick(scrollToBottom)
      }
      return
    }
    if (sending.value) stop()
    await newSession()
    await refreshSessionList()
    await restoreHistory()
    await loadAskContext()
    stick.value = true
    await nextTick(() => { if (messages.value.length) void scrollToBottom() })
  } catch (e) {
    showToast('同步工作区上下文失败：' + ((e as Error)?.message || ''))
  } finally { syncingProject = false }
}
function setView(mode: AskView, opts: { push?: boolean } = {}) {
  const prev = viewMode.value
  viewMode.value = mode
  applyDocumentTitle(mode)
  if (opts.push !== false) syncViewUrl(mode)
  closeSidebar()
  fullSettingsOpen.value = false
  if (mode !== 'ask') {
    // 离开问答：收起右侧记忆/卡片墙抽屉与文件查看器，避免压在洞察/工作台上。
    closeRightSidebar()
    viewer.value = null
  }
  if (mode === 'workbench') return
  if (prev !== 'ask') {
    // 从工作台进入洞察时先对齐项目；从洞察回问答时恢复滚动与最近会话同步。
    void nextTick(() => {
      if (mode !== 'ask' || !messages.value.length) return
      stick.value = true
      void scrollToBottom()
    })
    void syncAskProjectAfterWorkbench()
  }
}
function onPopState() {
  const next = parseViewFromLocation()
  if (next !== viewMode.value) setView(next, { push: false })
}
/** 工作台绑定了/切换了项目：同步全局侧栏的工作区与资料，并让问答对齐到新项目。 */
function onExternalWorkspaceChange() {
  if (demoMode.value) return
  const pid = getProjectId()
  if (!pid || pid === currentPid.value) return
  void syncAskProjectAfterWorkbench()
}
// ---------------- 顶部导航动作 / 右侧会话与知识库栏 ----------------
const topNavSection = computed<'chat' | 'workbench'>(() =>
  viewMode.value === 'workbench' ? 'workbench' : 'chat')
function onTopNavNavigate(target: 'chat' | 'workbench') {
  closeRightSidebar()
  if (target === 'workbench') {
    if (viewMode.value !== 'workbench') setView('workbench')
    return
  }
  setView('ask')
  selectTab('chat')
  closeSidebar()
}
function openKnowledgeFromSidebar() {
  // 知识库是当前对话工作区的「知识库」页签：从工作台右栏点进来时先回问答，再打开该页签。
  setView('ask')
  selectTab('knowledge')
  closeSidebar()
}

function toggleRail() {
  if (sidebarOpen.value) closeSidebar()
  else sidebarOpen.value = true
}
function openTopbarSettings() {
  closeSidebar()
  if (viewMode.value === 'workbench') {
    // 工作台自己的 SettingsView 常驻在统一页里；通过既有事件打开「外观」分区，
    // 这样两个模式下顶部齿轮都落到同一套完整设置。
    window.dispatchEvent(new CustomEvent('docmind:open-settings', { detail: { tab: 'appearance' } }))
    return
  }
  fullSettingsTab.value = 'appearance'
  fullSettingsOpen.value = true
}
function onGoAssistantChat() {
  fullSettingsOpen.value = false
  focusAssistantChat()
}
function onGoAskMemory() {
  fullSettingsOpen.value = false
  setView('ask')
  openAssistantMemory()
  closeSidebar()
}

const sidebarOpen = ref(false)
const sidebarRef = ref<InstanceType<typeof AskSidebar> | null>(null)
// 问答模式 ≥1241px 时右侧栏常驻；其余情况（≤1240px 或工作台模式）为覆盖式抽屉。
const railMedia = window.matchMedia('(max-width: 1240px)')
function onRailViewportChange() {
  if (!railMedia.matches) closeSidebar()
}
onMounted(() => railMedia.addEventListener('change', onRailViewportChange))
onUnmounted(() => railMedia.removeEventListener('change', onRailViewportChange))
onMounted(() => {
  window.addEventListener('docmind:go-assistant-chat', onGoAssistantChat)
  window.addEventListener('docmind:go-ask-memory', onGoAskMemory)
})
onUnmounted(() => {
  window.removeEventListener('docmind:go-assistant-chat', onGoAssistantChat)
  window.removeEventListener('docmind:go-ask-memory', onGoAskMemory)
})
function closeSidebar() {
  if (!sidebarOpen.value) return
  sidebarOpen.value = false
  // 顶部「会话与知识库」开关与工作台模式下的抽屉由同一个按钮打开。
  void nextTick(() => { document.querySelector<HTMLButtonElement>('.tnav .tnav-rail')?.focus() })
}
async function newSidebarChat() {
  setView('ask')
  await newChat()
  closeSidebar()
}
async function selectSidebarSession(id: string) {
  setView('ask')
  await switchAskSession(id)
  if (sid() === id) closeSidebar()
}
function openSidebarSettings() {
  closeSidebar()
  openSettings()
}
function focusSettingsDialog() {
  document.querySelector<HTMLElement>('.ms-box button:not(:disabled), .ms-box input:not(:disabled)')?.focus()
}
watch(sidebarOpen, async (open) => {
  if (!open) return
  await nextTick()
  const el = sidebarRef.value?.$el as HTMLElement | undefined
  el?.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus()
})
function onShellKeydown(event: KeyboardEvent) {
  if (!sidebarOpen.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    closeSidebar()
  }
  if (event.key !== 'Tab') return
  const el = sidebarRef.value?.$el as HTMLElement | undefined
  const items = Array.from(el?.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], input:not([hidden])') || [])
    .filter((item) => item.getClientRects().length > 0)
  const target = event.shiftKey ? items.at(-1) : items[0]
  if ((event.shiftKey && document.activeElement === items[0]) || (!event.shiftKey && document.activeElement === items.at(-1))) {
    event.preventDefault()
    target?.focus()
  }
}
function useCapability(prompt: string) {
  activeTab.value = 'chat'
  draft.value = prompt
  void nextTick(() => { composerRef.value?.focus() })
}

// 回答结束后「猜你想问」第二触点：从最后一条已完成回答启发式抽取文件引用生成相关追问
const FILE_REF_RE = /[A-Za-z0-9_.\-/\\]+\.(gd|gdshader|cs|cpp|cc|c|h|hpp|py|ts|tsx|js|jsx|vue|java|go|rs|rb|php|md|json|toml|yaml|yml|sql|sh|bat|ps1|txt)\b(?::\d+)?/g
const FOLLOWUP_GENERIC = [
  '用大白话再解释一遍',
  '这块逻辑有没有边界情况或坑？',
  '给我一个最小可运行示例',
  '如果要改这里，风险点在哪里？',
]
function deriveFollowups(text: string): string[] {
  const files = new Set<string>()
  if (text) {
    let m: RegExpExecArray | null
    FILE_REF_RE.lastIndex = 0
    while ((m = FILE_REF_RE.exec(text)) !== null && files.size < 2) {
      files.add(m[0].replace(/:\d+$/, ''))
    }
  }
  const out: string[] = []
  for (const f of files) {
    out.push(`通读 ${f} 并总结它负责什么`)
    out.push(`在 ${f} 里还有哪些相关函数？`)
  }
  for (const g of FOLLOWUP_GENERIC) {
    if (out.length >= 4) break
    out.push(g)
  }
  return out.slice(0, 4)
}

// ---------------- 轨迹视图（只读聚合） ----------------
const TRACE_KIND_LABEL: Record<string, string> = {
  thought: '思考', action: '工具调用', observation: '观察', reflection: '复核', reasoning: '深度思考',
}
const TRACE_TOOL_NAMES: Record<string, string> = {
  search_code: '检索代码', search_knowledge: '检索知识库', read_file: '读取文件', grep: '定位代码',
  run_command: '运行命令', game_playtest: '运行校验', web_search: '网页搜索', web_fetch: '读取网页',
  dev_mcp_call: '调用 MCP', apply_edit: '修改文件', create_file: '创建文件', delegate: '委派子任务', orchestrate: '编排任务',
}
const TRACE_STATE_LABEL: Record<string, string> = {
  streaming: '进行中', done: '已完成', stopped: '已停止', error: '失败',
}
interface TraceRow { key: string; type: string; label: string; title: string; text: string; elapsed: string; at: string; failed: boolean }
interface TraceTurn { index: number; question: string; status: string; stateLabel: string; rows: TraceRow[]; totalRows: number; issueCount: number; toolCount: number }
type TraceModeFilter = 'all' | 'issues' | 'tools'
const traceFilter = ref<TraceModeFilter>('all')
const traceTurnOverrides = ref<Record<number, boolean>>({})
function fmtTraceElapsed(ms?: number): string {
  if (!ms || ms <= 0) return ''
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`
}
function traceTime(at?: number): string {
  if (!at) return ''
  const d = new Date(at)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' })
}
function traceToolTitle(item: ChatTraceItem): string {
  if (item.type !== 'action') return ''
  const tool = /^([\w.-]+)\s*\(/.exec((item.text || '').trim())?.[1]
  return tool ? (TRACE_TOOL_NAMES[tool] || tool) : ''
}
/**
 * 单步是否失败：与消息流展示同一口径。
 * observation 只信后端结构化 ok；缺省才看回包行首的失败签名（绝不从日志正文 grep「失败」）。
 * 其余步骤复用消息渲染的判断，并忽略计数短语。仅把 error 级步骤计为「失败」；
 * 重复调用拦截、反思里的「重试/换思路」只是需关注提示，不混入失败筛选。
 */
function traceItemFailed(item: ChatTraceItem): boolean {
  const raw = (item.text || '').trim()
  if (/重复调用|重复空转/.test(raw)) return false
  if (item.type === 'observation') {
    if (item.ok === true) return false
    if (item.ok === false) return true
    return /^\s*(\[[^\]]*\]|参数缺失|工具执行失败|工具调用已|试做区|幂等保护|搜索结果相关性不足)/.test(raw)
  }
  const counterless = raw
    .replace(/失败请求\s*[+:：]?\s*\+?\d+/g, '')
    .replace(/console\s*错误\s*[+:：]?\s*\+?\d+/g, '')
  // observation 已在上面按结构化 ok / 行首签名判断并返回；其余步骤只扫短摘要，
  // 不从工具日志正文里 grep「失败」。计数短语（失败请求 +1）先剔除。
  return /失败|错误|超时|拦截|阻断|未执行|不可用|exception/i.test(counterless)
}
const traceTurns = computed<TraceTurn[]>(() => {
  const turns: TraceTurn[] = []
  let current: TraceTurn | null = null
  for (const m of messages.value) {
    if (m.role === 'user') {
      current = { index: turns.length + 1, question: (m.text || '').trim() || '（图片提问）', status: '', stateLabel: '', rows: [], totalRows: 0, issueCount: 0, toolCount: 0 }
      turns.push(current)
      continue
    }
    if (m.role !== 'assistant') continue
    if (!current) {
      current = { index: turns.length + 1, question: '', status: '', stateLabel: '', rows: [], totalRows: 0, issueCount: 0, toolCount: 0 }
      turns.push(current)
    }
    current.status = m.status
    m.trace.forEach((item, i) => {
      const text = typeof item.text === 'string' ? item.text.trim() : ''
      if (!text) return
      current!.rows.push({
        key: `${m.id}-t${i}`, type: item.type, label: TRACE_KIND_LABEL[item.type] || item.type,
        title: traceToolTitle(item), text, elapsed: fmtTraceElapsed(item.elapsedMs), at: traceTime(item.at),
        failed: traceItemFailed(item),
      })
    })
    // 深度思考整块（reasoning）在没有逐条 trace 的历史回合里补成第一步。
    if (m.reasoning && m.reasoning.trim() && !m.trace.some(t => t.type === 'reasoning' || t.type === 'thought')) {
      current.rows.unshift({
        key: `${m.id}-r`, type: 'reasoning', label: TRACE_KIND_LABEL.reasoning,
        title: '', text: m.reasoning.trim(), elapsed: '', at: '', failed: false,
      })
    }
  }
  for (const t of turns) {
    t.stateLabel = t.status ? (TRACE_STATE_LABEL[t.status] || t.status) : (t.rows.length ? '已记录过程' : '等待回答')
    t.totalRows = t.rows.length
    t.issueCount = t.rows.filter(r => r.failed).length
    t.toolCount = t.rows.filter(r => r.type === 'action' || r.type === 'observation').length
  }
  return turns
})
const traceRowCount = computed(() => traceTurns.value.reduce((n, t) => n + t.totalRows, 0))
const traceIssueCount = computed(() => traceTurns.value.reduce((n, t) => n + t.issueCount, 0))
const traceToolCount = computed(() => traceTurns.value.reduce((n, t) => n + t.toolCount, 0))
const traceLatestIndex = computed(() => traceTurns.value.length ? traceTurns.value[traceTurns.value.length - 1].index : 0)
const visibleTraceTurns = computed<TraceTurn[]>(() => {
  if (traceFilter.value === 'all') return traceTurns.value
  const out: TraceTurn[] = []
  for (const t of traceTurns.value) {
    const rows = traceFilter.value === 'issues' ? t.rows.filter(r => r.failed) : t.rows.filter(r => r.type === 'action' || r.type === 'observation')
    if (rows.length) out.push({ ...t, rows })
  }
  return out
})
function isTraceTurnOpen(t: TraceTurn): boolean {
  return traceTurnOverrides.value[t.index] ?? (traceFilter.value !== 'all' || t.index === traceLatestIndex.value)
}
function traceTurnCountLabel(t: TraceTurn): string {
  return t.rows.length === t.totalRows ? String(t.rows.length) : `${t.rows.length}/${t.totalRows}`
}
function setTraceFilter(mode: TraceModeFilter) {
  if (traceFilter.value === mode) return
  traceFilter.value = mode
  traceTurnOverrides.value = {}
}
function toggleTraceTurn(t: TraceTurn) {
  traceTurnOverrides.value = { ...traceTurnOverrides.value, [t.index]: !isTraceTurnOpen(t) }
}
function setAllTraceTurns(open: boolean) {
  const next: Record<number, boolean> = { ...traceTurnOverrides.value }
  for (const t of visibleTraceTurns.value) next[t.index] = open
  traceTurnOverrides.value = next
}
// 轮次变化时回到默认：只展开最近一轮；筛选后只保留匹配轮，默认展开匹配步骤。
watch(() => traceTurns.value.length, (n, o) => { if (n !== o) traceTurnOverrides.value = {} })

// ---------------- 出处视图（回答引用的文件位置与产物） ----------------
// 复用 AskMessage 同一份 extractFileRefs：从最终答案正文里提取「文件路径:行号」，
// 按提问轮次归类；点击即在只读 FileViewer 中核对原文。
interface EvidenceArtifact { label: string; path: string; kind: string }
interface EvidenceTurn { index: number; question: string; status: string; stateLabel: string; refs: FileRef[]; artifacts: EvidenceArtifact[] }
const evidenceTurns = computed<EvidenceTurn[]>(() => {
  const turns: EvidenceTurn[] = []
  // 第一遍：按轮次收集回答正文中的文件引用与产物（尚未核验）。
  let current: EvidenceTurn | null = null
  for (const m of messages.value) {
    if (m.role === 'user') {
      current = { index: turns.length + 1, question: (m.text || '').trim() || '（图片提问）', status: '', stateLabel: '', refs: [], artifacts: [] }
      turns.push(current)
      continue
    }
    if (m.role !== 'assistant') continue
    if (!current) {
      current = { index: turns.length + 1, question: '', status: '', stateLabel: '', refs: [], artifacts: [] }
      turns.push(current)
    }
    current.status = m.status
    // 流式中的半截正文也提取：边生成边能看到出处浮现。
    const answer = finalAnswerText(m) || m.text || ''
    if (answer.trim()) {
      const seen = new Set(current.refs.map(r => r.path + ':' + (r.line || 0)))
      for (const r of extractFileRefs(answer, workspaceRoot.value || '')) {
        const key = r.path + ':' + (r.line || 0)
        if (!seen.has(key)) { seen.add(key); current.refs.push(r) }
      }
    }
    for (const a of m.artifacts || []) {
      if (!a || (!a.path && !a.label)) continue
      current.artifacts.push({ label: a.label || a.path || '产物', path: a.path || '', kind: a.kind || '' })
    }
  }
  for (const t of turns) {
    t.stateLabel = t.status ? (TRACE_STATE_LABEL[t.status] || t.status) : (t.refs.length || t.artifacts.length ? '已记录出处' : '等待回答')
  }
  return turns.filter(t => t.question || t.refs.length || t.artifacts.length)
})
// 可核验才列出：复用 AskMessage 同一条判据（/api/fs/exists），不存在的路径不进「出处」，
// 避免把模型写错/臆造的路径当成证据；请求失败时保守放行（与 AskMessage 一致）。
const REF_VERIFIED = new Map<string, boolean>()
const refVerdicts = ref<Record<string, boolean>>({})
const evidenceChecking = ref(false)
let evidenceTicket = 0
watch(evidenceTurns, async (turns) => {
  const ticket = ++evidenceTicket
  const unknown = [...new Set(turns.flatMap(t => t.refs.map(r => r.path)))].filter(p => !REF_VERIFIED.has(p))
  if (unknown.length) {
    evidenceChecking.value = true
    try {
      const res = await fsApi.exists(unknown)
      for (const p of unknown) REF_VERIFIED.set(p, res[p] !== false)
    } catch {
      for (const p of unknown) REF_VERIFIED.set(p, true)
    }
  }
  if (ticket !== evidenceTicket) return
  const next: Record<string, boolean> = {}
  for (const t of turns) for (const r of t.refs) next[r.path] = REF_VERIFIED.get(r.path) !== false
  refVerdicts.value = next
  evidenceChecking.value = false
}, { immediate: true })
const evidenceTurnsWithRefs = computed(() => evidenceTurns.value
  .map(t => {
    const refs = t.refs.filter(r => refVerdicts.value[r.path] === true)
    return { ...t, refs, stateLabel: t.status ? (TRACE_STATE_LABEL[t.status] || t.status) : (refs.length || t.artifacts.length ? '已记录出处' : '等待回答') }
  })
  .filter(t => t.refs.length || t.artifacts.length))
// 计数只算已核验的出处（与列表同源），避免把不存在的路径算进「N 处出处」。
const evidenceRefCount = computed(() => evidenceTurnsWithRefs.value.reduce((n, t) => n + t.refs.length, 0))
const evidenceArtifactCount = computed(() => evidenceTurnsWithRefs.value.reduce((n, t) => n + t.artifacts.length, 0))
// 空态要说明「检查了几轮、为什么为空」，而不是只放一句泛泛的还没有出处。
// 只统计明确未通过 /api/fs/exists 的路径；请求失败保守放行，不计作被拒。
const evidenceNoRefTurns = computed(() => evidenceTurns.value.filter(t => !t.refs.length && !t.artifacts.length).length)
const evidenceRejectedRefCount = computed(() => evidenceTurns.value.reduce((n, t) => n + t.refs.filter(r => refVerdicts.value[r.path] === false).length, 0))
const evidenceEmptyHeadline = computed(() => {
  if (evidenceRejectedRefCount.value > 0) return '正文引用未通过文件核验'
  return evidenceTurns.value.length ? '还没有标注出处的回答' : '还没有可核对的出处'
})
const evidenceEmptySummary = computed(() => {
  const total = evidenceTurns.value.length
  if (!total) return '当前对话还没有回答。发起一次提问后，如果回答引用了项目文件（文件路径:行号）或产出文件，这里会列出可点击核对的清单。'
  const noRef = evidenceNoRefTurns.value
  const rejected = evidenceRejectedRefCount.value
  if (rejected > 0) {
    return '已检查 ' + total + ' 轮回答：正文提到的 ' + rejected + ' 处路径在项目里不存在，未列为可核对出处'
      + (noRef ? '；另有 ' + noRef + ' 轮没有写文件引用或产出文件' : '') + '。'
  }
  return '已检查 ' + total + ' 轮回答：' + noRef + ' 轮没有写入「文件路径:行号」引用，也没有产出文件，因此这里暂无可核对条目。'
})
function evidencePath(r: FileRef): string { return r.path + (r.line ? ':' + r.line : '') }

// ---------------- 知识库视图（资料统计 / 检索方式） ----------------
const docTypeStats = computed(() => {
  const counts = new Map<string, number>()
  for (const name of documents.value) {
    const ext = (String(name).split('.').pop() || '').toLowerCase()
    const key = ext && ext !== String(name).toLowerCase() ? ext : '其他'
    counts.set(key, (counts.get(key) || 0) + 1)
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([ext, count]) => ({ ext, count }))
})
const embeddingLabel = computed(() => {
  if (demoMode.value) return '示例检索'
  if (backendOnline.value === false) return '服务未连接'
  const p = String(config.value?.embedding_provider || '').trim()
  if (!p) return '未配置'
  if (p === 'local') return '本地向量检索'
  if (p === 'ollama') return 'Ollama 向量检索'
  return p
})

// ---------------- 派生 ----------------
const guidance = computed(() => config.value?.ollama_status?.guidance || '')
// 后端已把「挡住对话」和「仅检索降级」分开；这里据此选横幅语气。
const guidanceBlocks = computed(() => config.value?.ollama_status?.blocks_conversation === true)
const backendOnline = ref<boolean | null>(null)
const canSend = computed(() => !historyLoading.value && !gateBlocking.value
  && (draft.value.trim().length > 0 || pendingImages.value.length > 0))

// 最后一条已完成的助手回答 → 相关追问（仅对话态、无草稿且未在发送时显示）
// BUG-3 终态门：只有「真正交付了实质答案」的回合才给「猜你想问」。
// 澄清反问 / 降级收尾 / 摘要自检告警 / 正文过空的假完成残句，一律不弹 chip——
// 否则一个「？」「（没有返回内容）」或 19 字空壳底下照样摆一排追问，误导用户。
const FOLLOWUP_MIN_ANSWER_CHARS = 24
const followups = computed<string[]>(() => {
  const last = messages.value[messages.value.length - 1]
  if (!last || last.role !== 'assistant' || last.status !== 'done') return []
  if (last.clarificationRequired || last.degraded) return []
  if (last.consistency === 'warn') return []
  if ((last.text || '').trim().length < FOLLOWUP_MIN_ANSWER_CHARS) return []
  return deriveFollowups(last.text)
})

// ---------------- 工作流门控 / 孤儿恢复 ----------------
// 审批门互斥与孤儿工作流恢复均复用工作台 composable，保持两入口行为一致
const { gateBlocking, onWfGate } = useWorkflowGate()
function onWfActivity() { void nextTick(followScroll) }

const {
  orphanWf, orphanBusy, orphanError, orphanStatusLabel,
  detectOrphanWorkflow, reattachOrphan, interruptOrphan,
} = useOrphanWorkflow({
  hasWorkflowCard: (id) => messages.value.some(m => m.workflow?.workflowId === id),
  appendWorkflowCard: (wf) => {
    messages.value.push({
      id: msgSeq++, role: 'assistant', text: '', status: 'done',
      trace: [], reasoning: '', notices: [], plan: [],
      workflow: { workflowId: wf.workflow_id, seed: wf },
      startedAt: Date.now(),
    })
  },
  onReattached: () => { stick.value = true; void scrollToBottom() },
})

// 统一页里 window.DocMindSession 固定是问答域（ask-*），工作台域走 window.DocMindWbSession。
// 共享 API 的默认会话解析已归工作台域，因此问答侧调用一律显式传 sid()（见 aiApi/contextApi）。
// Vue 响应式会话键：window.DocMindSession 是命令式客户端；切会话后若不进 ref，
// currentSessionItem / headerTitle 等 computed 会缓存旧对话。session.js 每次保存都会派发
// docmind:sessionchange，这里同步进 ref，标题、页签 watch 与洞察 sessionId 一起更新。
const activeSessionId = ref('')
function sid(): string { return activeSessionId.value || window.DocMindSession.get() || '' }
// 切换对话后，执行轨迹回到默认折叠/筛选状态，不沿用上一段对话的手动展开集合。
watch(activeSessionId, () => { traceFilter.value = 'all'; traceTurnOverrides.value = {} })
function syncAskSessionId(ev?: Event) {
  const detail = ev ? ((ev as CustomEvent).detail as { scope?: string; id?: string } | null) : null
  if (detail && detail.scope && detail.scope !== 'ask') return
  activeSessionId.value = String(detail?.id || window.DocMindSession.get() || '')
}
syncAskSessionId()
window.addEventListener('docmind:sessionchange', syncAskSessionId)
onUnmounted(() => window.removeEventListener('docmind:sessionchange', syncAskSessionId))
onMounted(() => { syncAskSessionId() })
function interruptedKey(): string { return `docmind.interrupted:${currentPid.value}:${sid()}` }
function draftKey(): string { return `docmind.questionDraft:${currentPid.value}` }
// 本项目「最近一次问答会话」指针：刷新/重开浏览器后自动续接（仅单标签时，防串台）
function lastSessionKey(): string { return `docmind_session_last:ask:${currentPid.value}` }
function persistLastSession(id?: string) {
  try { localStorage.setItem(lastSessionKey(), id || sid()) } catch { /* ignore */ }
}
function clearLastSession() {
  try { localStorage.removeItem(lastSessionKey()) } catch { /* ignore */ }
}

// ---------------- 会话历史（左侧栏列表）----------------
const sessionItems = ref<SessionInfo[]>([])
const sessionBusy = ref(false)
const currentProject = computed(() =>
  projects.value.find((p) => p.project_id === currentPid.value) || null,
)
const workspaceLabel = computed(() =>
  demoMode.value ? '示例游戏项目' : currentProject.value?.name || (currentPid.value ? '本地项目' : '未选择项目'),
)
const workspaceRoot = computed(() => currentProject.value?.root || '')
const documents = computed(() => config.value?.ingested_files || [])
const docCount = computed(() => documents.value.length)
const modelName = computed(() => config.value?.llm_model || '未配置')
const statusText = computed(() => demoMode.value ? '演示环境'
  : backendOnline.value === null ? '正在检查服务'
  : backendOnline.value === false ? '服务未连接'
  : guidanceBlocks.value ? '对话服务需检查'
  : guidance.value ? '检索需检查'
  : docCount.value ? '资料可用' : '等待资料')
const currentSessionItem = computed(() => sessionItems.value.find(s => s.session_id === sid()) || null)
// 顶栏标题：有对话时用会话标题（与左侧栏高亮项一致），空对话显示「新对话」。
const headerTitle = computed(() => {
  if (!messages.value.length) return '新对话'
  const s = currentSessionItem.value
  return ((s?.title || s?.preview || '').trim()) || '当前对话'
})
const modeLabel = computed(() => demoMode.value ? '演示模式' : thinkingEffective.value ? '深度思考' : '项目问答')
const turnCount = computed(() => messages.value.filter(m => m.role === 'user').length)

// ---------------- 上下文窗口用量（与工作台同口径，后端按当前模型真实窗口估算）----------------
const usage = ref<ContextUsage | null>(null)
function applyUsage(ev: SseEvent) {
  if (typeof ev.percent !== 'number' || typeof ev.context_window !== 'number') return
  usage.value = {
    used_tokens: ev.used_tokens ?? 0,
    context_window: ev.context_window,
    prompt_budget: ev.prompt_budget ?? 0,
    percent: Math.max(0, Math.min(100, ev.percent)),
    level: (ev.level as ContextUsage['level']) || 'ok',
    history_tokens: ev.history_tokens,
    compact_trigger_tokens: ev.compact_trigger_tokens,
    compact_percent: typeof ev.compact_percent === 'number'
      ? Math.max(0, Math.min(100, ev.compact_percent)) : undefined,
  }
}
function fmtTokens(n: number): string {
  if (n >= 1000) {
    const k = n / 1000
    return `${k >= 100 ? Math.round(k) : k.toFixed(k >= 10 ? 0 : 1)}k`
  }
  return String(n)
}
const usageLabel = computed(() => {
  const u = usage.value
  if (!u) return ''
  return `上下文 ${fmtTokens(u.used_tokens)}/${fmtTokens(u.prompt_budget)}`
})
const usageTitle = computed(() => {
  const u = usage.value
  if (!u) return ''
  const tail = u.level === 'high'
    ? '（历史已达压缩触发线，早期对话会被自动压缩为摘要）'
    : u.level === 'warn'
      ? '（历史接近压缩触发线，即将自动压缩早期对话）'
      : '（历史达到触发线后早期对话会自动压缩为摘要，不影响新问答）'
  return `上下文已用 ${fmtTokens(u.used_tokens)} / 可用额度 ${fmtTokens(u.prompt_budget)} tokens`
    + `（模型窗口 ${fmtTokens(u.context_window)}，已预留输出空间）${tail}`
})
async function loadAskContext() {
  if (demoMode.value) return
  try {
    const u = await contextApi.get(sid())
    usage.value = u
  } catch { /* 未启动/无会话时不显示 */ }
}

async function refreshSessionList() {
  if (demoMode.value) return
  try {
    const result = await harnessApi.sessions()
    // 问答页列平台助手的两类会话：ask- 是问答页自身的，web- 是工作台时期
    // 同一个平台助手留下的历史。两者都属于平台助手，不能因为入口迁移就
    // 让旧记录在界面上消失；sub- 是子 Agent 会话，仍留给卡片墙。后端已按
    // 当前项目分桶，这里只做域过滤。空的 web-* 只是打开工作台时自动落盘的
    // 占位，没有实际对话，不当作历史记录展示。
    sessionItems.value = (Array.isArray(result.items) ? result.items : [])
      .filter(i => {
        const id = String(i.session_id || '')
        // 只列真正有问答内容的平台助手会话：零轮的 ask-* / web-* 是打开页面或
        // 新建后尚未提问的占位，不该混进右侧「会话记录」列表和计数。
        return (id.startsWith('ask-') || id.startsWith('web-')) && Number(i.turns || 0) > 0
      })
  } catch (e) {
    showToast((e as Error).message || '问答历史加载失败')
  }
}
async function switchAskSession(id: string) {
  const target = String(id || '').trim()
  if (!target || target === sid() || sessionBusy.value) return
  if (messages.value.length
      && !window.confirm('当前对话会保留在历史中，切换后将显示另一段对话。继续？')) return
  sessionBusy.value = true
  stop()
  try {
    const claimed = await window.DocMindSession.set(target)
    if (!claimed) throw new Error('这个会话正在其他标签页使用，无法切换。')
    messages.value = []
    usage.value = null
    pendingImages.value = []
    activeTab.value = 'chat'
    try { sessionStorage.removeItem(interruptedKey()) } catch { /* ignore */ }
    await restoreHistory()
    persistLastSession(target)
    await loadAskContext()
  } catch (e) {
    showToast((e as Error).message || '切换会话失败')
  } finally {
    sessionBusy.value = false
  }
}
async function forkAskSession(id: string) {
  const target = String(id || '').trim()
  if (!target || sessionBusy.value) return
  sessionBusy.value = true
  try {
    const result = await harnessApi.forkSession(target)
    const next = String(result.session_id || '').trim()
    if (!next) throw new Error('后端未返回新的会话编号')
    await refreshSessionList()
    sessionBusy.value = false
    await switchAskSession(next)
    if (sid() === next) showToast('已创建分叉对话，原对话已保留')
  } catch (e) {
    showToast((e as Error).message || '分叉对话失败')
  } finally {
    sessionBusy.value = false
  }
}

async function deleteAskSession(id: string) {
  const target = String(id || '').trim()
  if (!target || sessionBusy.value) return
  if (target === sid()) {
    // 删除当前问答：清磁盘 + 开新会话（等同「新会话」并删掉旧记录）
    if (messages.value.length && !window.confirm('确定清空当前问答吗？此操作不可恢复。')) return
    sessionBusy.value = true
    try {
      try { await harnessApi.deleteSession(target) } catch { /* 文件可能已不存在 */ }
      clearLastSession()
      await newSession()
      await refreshSessionList()
    } finally {
      sessionBusy.value = false
    }
    return
  }
  if (!window.confirm('确定删除这段问答历史？此操作不可恢复。')) return
  sessionBusy.value = true
  try {
    const r = await harnessApi.deleteSession(target)
    if (r?.ok === false) throw new Error('服务端拒绝删除')
    await refreshSessionList()
  } catch (e) {
    showToast((e as Error).message || '删除失败')
  } finally {
    sessionBusy.value = false
  }
}

// 单标签且本项目有「最近问答」时自动续接（多标签保守不接，避免两个标签共用会话）
async function resumeLastSession(): Promise<boolean> {
  let last = ''
  try { last = localStorage.getItem(lastSessionKey()) || '' } catch { /* ignore */ }
  if (!last || last === sid()) return false
  if (!(await probeSoleDocMindTab())) return false
  try {
    const detail = await harnessApi.sessionDetail(last)
    if (!(detail.turns || []).length) return false
    const claimed = await window.DocMindSession.set(last)
    if (!claimed) return false
    await restoreHistory()
    return true
  } catch {
    return false
  }
}

// ---------------- 通用提示 ----------------
function showToast(msg: string) {
  toast.value = msg
  window.clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => { toast.value = '' }, 5000)
}

// ---------------- 启动加载 ----------------
// 2026-10-19：问答页不再拉取 /api/model_status（显存与驻留已搬到工作台设置的
// 「模型」分区）。原先每 20 秒轮询一次、每轮对话后再刷一次，现在整个问答页
// 少了一个周期性后端请求。
async function loadProjects() {
  const r = await projectApi.list()
  projects.value = r.projects || []
  // 问答页不强制选项目：currentPid 仅读已存偏好（可为空 = 无项目对话模式）。
  // 选择 / 切换项目统一在代码工作台进行，本页只展示当前项，不在本页切换。
  currentPid.value = getProjectId()
}
async function reloadAll() {
  await Promise.all([loadConfig(), loadProjects()])
}

function setupDemoSidebar() {
  // Sample project/model values are only valid in the explicitly requested demo mode.
  // A disconnected service must remain an honest empty/offline state.
  if (!demoMode.value) {
    currentPid.value = getProjectId()
    projects.value = []
    config.value = null
    return
  }
  currentPid.value = 'demo'
  projects.value = [{ project_id: 'demo', root: 'D:/Games/MyGame', name: '示例游戏项目' }]
  config.value = {
    llm_provider: 'ollama', llm_model: 'qwen2.5:7b', embedding_provider: 'local',
    has_key: false, providers: [], provider_meta: {}, custom_base_url: '',
    capability: { context_window: 32768, thinking: 'toggle', vision: 'native', video: 'none', cloud: false },
    ingested_files: [],
  }
}

// ---------------- 会话历史 ----------------
async function restoreHistory() {
  historyLoading.value = true
  try {
    const detail = await harnessApi.sessionDetail(sid())
    if (messages.value.length) return
    if ((detail.turns || []).length) persistLastSession(detail.session_id || sid())
    for (const turn of detail.turns || []) {
      if (turn.user) {
        messages.value.push({ id: msgSeq++, role: 'user', text: turn.user, status: 'done', trace: [], reasoning: '', notices: [], plan: [] })
      }
      if (turn.assistant) {
        messages.value.push({ id: msgSeq++, role: 'assistant', text: turn.assistant, status: 'done', trace: Array.isArray(turn.trace) ? turn.trace : [], reasoning: '', notices: [], plan: [] })
      }
    }
    // 中断未恢复的半条回答：只回放内容，不自动重试
    try {
      const partial = JSON.parse(sessionStorage.getItem(interruptedKey()) || 'null') as
        { user?: string; assistant?: string } | null
      if (partial && typeof partial.user === 'string' && typeof partial.assistant === 'string') {
        const dup = (detail.turns || []).some((t) => t.user === partial.user && t.assistant)
        if (dup) {
          sessionStorage.removeItem(interruptedKey())
        } else {
          messages.value.push({ id: msgSeq++, role: 'user', text: partial.user, status: 'done', trace: [], reasoning: '', notices: [], plan: [] })
          messages.value.push({
            id: msgSeq++, role: 'assistant',
            text: partial.assistant + '\n\n（上次回答已中断，仅恢复已收到的内容，不会自动重试。）',
            status: 'stopped', trace: [], reasoning: '', notices: [], plan: [],
          })
        }
      }
    } catch { /* 会话存储不可用时忽略 */ }
    await nextTick(scrollToBottom)
  } catch {
    showToast('历史暂未加载，可刷新重试')
  } finally {
    historyLoading.value = false
  }
}

async function newSession() {
  const next = await window.DocMindSession.create()
  if (!next) { showToast('这个会话正在其他标签页使用，无法新建'); return }
  messages.value = []
  usage.value = null
  pendingImages.value = []
  activeTab.value = 'chat'
  try { sessionStorage.removeItem(interruptedKey()) } catch { /* ignore */ }
  orphanWf.value = null
  void detectOrphanWorkflow()
  await nextTick(scrollToBottom)
}
// 侧栏「＋ 新对话」：新建后刷新历史列表，使新会话在列表中可见/置顶
async function newChat() {
  await newSession()
  await refreshSessionList()
  // 乐观插入新会话占位：后台此时尚无内容，发首条消息后由真实列表覆盖。
  // 即时可见反馈，避免「点了新对话却像什么都没发生」。
  const id = sid()
  sessionItems.value = [
    { session_id: id, title: '未命名对话', updated_at: new Date().toISOString(), preview: '' } as SessionInfo,
    ...sessionItems.value.filter((s) => s.session_id !== id),
  ]
}

// ---------------- SSE 流式问答 ----------------
let chatEpoch = 0
let abortCtl: AbortController | null = null
let partial: { user: string; assistant: string } | null = null
// final 守卫：后端收尾异常时可能补发第二条非空 final（晚于真实 final 到达），
// 只接受第一条作为正文，后续降级为通知，避免覆盖正确答案。每轮发送重置。
let finalApplied = false

// P2/P5：与 ChatDock 同款的中断识别 —— 用户在恢复行写「继续」/「继续完成任务」
// 等字样时，把本轮当作「续发」处理，让后端用 continuationQuestion 拼新 prompt，
// 而不是当成一条新独立问题。否则模型会把「继续」理解成「继续做什么」答非所问。
function isContinuationRequest(value: string): boolean {
  const normalized = value.trim().replace(/[。！!？?，,、；;：:"“”‘’\s]/g, '')
  return /^(继续|继续完成任务|继续上次任务|继续回答|继续执行|接着做|接着完成|恢复任务|恢复回答|从中断处继续)$/.test(normalized)
}

// 流式接收管线与工作台共用 useChatStream：rAF 帧合批、trace 计时、事件分类
const { drain, appendTrace, dispatch } = useChatStream<ChatMsg>({
  // 等 Vue 把本帧正文提交到 DOM 后再测量高度，避免滚动总比内容慢一帧。
  onFrame: () => { void nextTick(followScroll) },
  onStructural: () => { void nextTick(followScroll) },
  onContext: (ev) => applyUsage(ev),
  // 中断快照要跟正文走，不能只跟 final 走：savePartial() 的守卫读的就是这个字段，
  // 只在 onFinal 里赋值等于"只有回答完整结束才允许恢复中断"，恰好错过它存在的场景。
  onTextFlushed: (t) => { if (partial) partial.assistant = t.text },
  onFinal: (t, text) => {
    drain()
    if (finalApplied) { t.notices.push(text); return }
    finalApplied = true
    t.text = text
    if (partial) partial.assistant = text
    followScroll()
    // 回合落库后历史列表才会含本会话（空会话不算历史）；不刷新则刚问完的
    // 对话在「最近对话」里缺席，直到 newChat/重载。
    void refreshSessionList()
  },
})

function savePartial() {
  if (partial?.assistant) {
    try { sessionStorage.setItem(interruptedKey(), JSON.stringify(partial)) } catch { /* ignore */ }
  }
}

/** 重定向时收尾被抛弃的旧回合：落 stopped + 截止计时 + 空答案给一句人话。
 *  没有这一笔，旧消息会永远挂在 streaming（typing 动画不停、计时器不走完）。 */
function finalizeRedirectedTurn() {
  const prev = messages.value[messages.value.length - 1]
  if (!prev || prev.role !== 'assistant' || prev.status !== 'streaming') return
  prev.status = 'stopped'
  prev.finishedAt = Date.now()
  if (!prev.text) prev.text = '（已切换到新问题，本轮未完成）'
  if (!prev.notices.includes('已切换到新问题，本轮回答中断；已执行的工具操作不会自动撤销。')) {
    prev.notices.push('已切换到新问题，本轮回答中断；已执行的工具操作不会自动撤销。')
  }
}

async function send(preset?: string) {
  if (historyLoading.value) return
  // ④ interrupt-and-redirect：运行时输入即打断当前轮并重定向（旧流失配由 chatEpoch 守卫停写）
  const redirecting = sending.value
  if (redirecting) {
    // 旧轮必须在此显式收尾：abort 之后旧 send() 的 catch 里 live() 已因 epoch
    // 前进失配（if (!t) return），status 会永远停在 streaming——问答页表现为
    // 旧消息的 typing 动画永不停，useMessageRender 的计时器也永不关。
    finalizeRedirectedTurn()
    ++chatEpoch
    if (abortCtl) { abortCtl.abort(); abortCtl = null }
    sending.value = false
  }
  if (gateBlocking.value) { showToast('工作流正在等待你的选择或审批，请先在卡片中处理'); return }
  // 从「轨迹 / 上下文」页签直接发问时回到对话页签，确保看到流式回答。
  activeTab.value = 'chat'
  const q = (preset ?? draft.value).trim()
  if (!q && pendingImages.value.length === 0) return
  const imgs = pendingImages.value.slice()
  const userMsg: ChatMsg = {
    id: msgSeq++, role: 'user', text: q || '请分析附件图片', status: 'done',
    images: imgs.map((i) => i.url), trace: [], reasoning: '', notices: [], plan: [],
  }
  // 关键：把流式回答对象创建为 reactive 代理，否则流式直写 turn.text/status
  // 是绕过代理改原始对象，computed 依赖（如 followups 读 last.status）永不失效。
  const turn = reactive<ChatMsg>({
    id: msgSeq++, role: 'assistant', text: '', status: 'streaming',
    trace: [], reasoning: '', notices: [], plan: [],
    startedAt: Date.now(),
  })
  messages.value.push(userMsg, turn)
  pendingImages.value = []
  attachmentError.value = ''
  // 关键硬化：清掉 sessionStorage 里的中断现场，避免「点继续」后又叠出半条 user 消息
  try { sessionStorage.removeItem(interruptedKey()) } catch { /* ignore */ }
  // 标记上一条「recoverable」已消费：续发之后那条就不能再点继续（避免循环）
  if (isContinuationRequest(q)) {
    const prev = messages.value[messages.value.length - 2]  // 跳过刚 push 的 user/assistant
    if (prev?.recoverable) prev.recoverable = false
  }
  draft.value = ''
  sending.value = true
  // 发送时不强制把视口拽到底：仅当用户本就在底部附近才跟随，
  // 避免「结果还没出来就被强制拉到最低」打断正在上方阅读的用户。
  const se0 = scrollEl.value
  stick.value = se0 ? se0.scrollHeight - se0.scrollTop - se0.clientHeight < 80 : true
  if (stick.value) await nextTick(scrollToBottom)

  if (demoMode.value) {
    await demoAnswer(turn, q)
    return
  }

  const epoch = ++chatEpoch
  finalApplied = false
  const ac = new AbortController()
  abortCtl = ac
  partial = { user: userMsg.text, assistant: '' }
  try { sessionStorage.removeItem(interruptedKey()) } catch { /* ignore */ }

  const live = () => (epoch === chatEpoch ? turn : undefined)
  // 事件分类/帧合批/首条 final 守卫都在 useChatStream（finalApplied/partial 经钩子闭包）
  const onEvent = (ev: SseEvent) => {
    if (epoch !== chatEpoch) return
    dispatch(ev, live())
  }

  try {
    const thinkingOpt = thinkingSupported.value
      ? (thinkingNative.value ? null : thinkingOn.value)
      : null
    await aiApi.askGrounded(q, { onEvent, signal: ac.signal }, {
      web: webOn.value,
      thinking: thinkingOpt,
      images: imgs.map((i) => i.file),
      // 显式传问答域会话：共享 API 的默认 getSessionId() 属于工作台域（web-*）。
      sessionId: sid(),
    })
    drain()
    if (epoch === chatEpoch) {
      if (turn.status !== 'error') turn.status = turn.text ? 'done' : 'stopped'
      if (!turn.text) turn.text = '（没有返回内容）'
      // 一轮问答落盘后记录「最近会话」：刷新/重开浏览器可自动续接
      if (turn.status === 'done') persistLastSession()
    }
  } catch (e) {
    drain()
    if (epoch !== chatEpoch) return
    if ((e as Error).name === 'AbortError') {
      turn.status = 'stopped'
      if (!turn.text) turn.text = '（已停止）'
      savePartial()
    } else {
      turn.status = 'error'
      turn.error = (e as Error).message || '请求失败'
    }
  } finally {
    if (epoch === chatEpoch) {
      sending.value = false
      abortCtl = null
    }
    partial = null
    // 本轮可能发起了工作流：补发事件若因竞态未挂上卡片，靠 orphan 探测兜底
    void detectOrphanWorkflow()
    await nextTick(followScroll)
  }
}

function stop() {
  const t = messages.value[messages.value.length - 1]
  // 显式停服务端这一轮：abort 只关前端连接，服务端不保证及时看到断连。
  if (t?.role === 'assistant' && t.turnId) void aiApi.stopTurn(t.turnId, sid())
  abortCtl?.abort()
  chatEpoch++
  drain()
  if (t && t.role === 'assistant' && t.status === 'streaming') {
    t.status = 'stopped'
    if (!t.text) t.text = '（已停止）'
  }
  savePartial()
  sending.value = false
  abortCtl = null
  followScroll()
}

// ---------------- 演示模式脚本回答 ----------------
async function demoAnswer(turn: ChatMsg, q: string) {
  const epoch = ++chatEpoch
  const sleep = (ms: number) => new Promise((r) => window.setTimeout(r, ms))
  const steps: Array<[ChatTraceItem['type'], string]> = [
    ['thought', `分析问题：在示例项目里定位「${q.slice(0, 24) || '该功能'}」相关实现。`],
    ['action', `search_code(query="${q.slice(0, 30) || '伤害逻辑'}", k=8)`],
    ['observation', '命中 8 个切片，最相关：scripts/combat/damage_calc.gd:31 calc_final_damage；scripts/player/player_stats.gd:14 take_damage。'],
    ['action', 'read_file(path="scripts/combat/damage_calc.gd", start_line=1, end_line=80)'],
    ['observation', '已读取文件：伤害公式在第 31 行，玩家扣血入口在 player_stats.gd:14。'],
  ]
  for (const [type, text] of steps) {
    await sleep(260)
    if (epoch !== chatEpoch) { turn.status = 'stopped'; sending.value = false; return }
    appendTrace(turn, type, text)
    await nextTick(followScroll)
  }
  await sleep(200)
  const answer =
    '根据当前项目代码，伤害计算位于 scripts/combat/damage_calc.gd:31 的 calc_final_damage()：\n\n'
    + '- 基础伤害 = 攻击力 × 暴击倍率\n- 防御减伤按 `defense / (defense + 100)` 收敛\n'
    + '- 玩家实际扣血入口在 scripts/player/player_stats.gd:14\n\n'
    + '建议先看这两个函数；需要调整数值或修复逻辑，可以直接在这里告诉我。'
  const chunks = answer.match(/.{1,4}/g) || []
  for (const c of chunks) {
    if (epoch !== chatEpoch) { turn.status = 'stopped'; sending.value = false; return }
    turn.text += c
    await sleep(16)
    followScroll()
  }
  turn.status = 'done'
  sending.value = false
  await nextTick(followScroll)
}

// ---------------- 输入与附件 ----------------
const composerRef = ref<InstanceType<typeof AskComposer> | null>(null)
const imagesEnabled = computed(() => visionSupported.value || demoMode.value)
const composerPlaceholder = computed(() => messages.value.length
  ? '继续追问，或补充更多细节…'
  : '向项目提问，或从下面的建议开始…')
const composerStatus = computed(() => ({
  usage: usage.value,
  usageLabel: usageLabel.value,
  usageTitle: usageTitle.value,
  turnCount: turnCount.value,
  docCount: docCount.value,
  backendOnline: backendOnline.value,
  demoMode: demoMode.value,
}))
function addImages(files: FileList | File[]) {
  const incoming = Array.from(files || [])
  const valid = incoming.filter((f) => /^image\/(png|jpeg|webp|gif)$/i.test(f.type))
  if (valid.length !== incoming.length) attachmentError.value = '仅支持 PNG、JPEG、WEBP、GIF 图片。'
  else attachmentError.value = ''
  const merged = [...pendingImages.value, ...valid.map((f) => ({ file: f, url: URL.createObjectURL(f) }))].slice(0, 4)
  if (pendingImages.value.length + valid.length > 4) attachmentError.value = '单条消息最多附带 4 张图片。'
  pendingImages.value = merged
}
function removeImage(i: number) {
  const [item] = pendingImages.value.splice(i, 1)
  if (item) URL.revokeObjectURL(item.url)
}

async function enhance() {
  const d = draft.value.trim()
  if (!d) { showToast('请先写下要增强的提问草稿'); return }
  if (demoMode.value) { showToast('示例演示模式下无法增强，请在本机启动 DocMind 本地服务后使用'); return }
  try {
    const r = await promptApi.enhance(d)
    if (r.ok && r.enhanced) {
      draft.value = r.enhanced
      void nextTick(() => composerRef.value?.autoSize())
      showToast(r.mode === 'llm' ? '已用模型重写提问，可编辑后发送' : '已本地优化提问，可编辑后发送')
    } else {
      showToast('增强失败：' + (r.error || '未知错误'))
    }
  } catch (e) {
    showToast('增强请求失败：' + (e as Error).message)
  }
}

// ---------------- 侧栏操作 ----------------
const homeFileInput = ref<HTMLInputElement | null>(null)
function onHomeFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) void onIngest(file)
  input.value = ''
}
async function onIngest(file: File) {
  ingestBusy.value = true
  ingestMsg.value = `正在摄取：${file.name} …`
  try {
    const r = await kbApi.ingest(file)
    if (r.ok) {
      ingestMsg.value = `已摄取 ${file.name}（${r.chunks ?? 0} 个切片）`
      await loadConfig()
    } else {
      ingestMsg.value = '摄取失败：' + (r.error || '未知错误')
    }
  } catch (e) {
    ingestMsg.value = '摄取失败：' + (e as Error).message
  } finally {
    ingestBusy.value = false
    window.setTimeout(() => { ingestMsg.value = '' }, 8000)
  }
}

async function openSettings() {
  if (demoMode.value) { showToast('示例演示模式下不可修改模型设置'); return }
  try {
    await loadConfig()
    settingsVisible.value = true
  } catch (e) {
    showToast('读取模型配置失败：' + (e as Error).message)
  }
}
function openFile(path: string, line: number) {
  viewer.value = { path, line }
}

// ---------------- 滚动 ----------------
function onScroll() {
  const el = scrollEl.value
  if (!el) return
  stick.value = el.scrollHeight - el.scrollTop - el.clientHeight < 80
}
function scrollToBottom() {
  const el = scrollEl.value
  if (!el) return
  // 空对话首页（欢迎区 + 建议卡）不强制滚到底：窄屏内容超高时会把欢迎标题顶出可视区。
  if (!messages.value.length) return
  const bottom = el.scrollHeight - el.clientHeight
  // 已在底部则跳过写入，避免流式逐帧重复设置 scrollTop 引发重排抖动
  if (el.scrollTop < bottom - 1) el.scrollTop = bottom
}
function followScroll() {
  if (stick.value) scrollToBottom()
}
const showJumpToLatest = computed(() => messages.value.length > 0 && !stick.value)
function jumpToLatest() {
  stick.value = true
  scrollToBottom()
}
// 「回到最新回答」改为独立占位条（不再 absolute 压在正文上）：按钮收起会让
// .chat-scroll 变高；若用户已回到底部附近（stick=true），补一次滚底保持锚定。
watch(showJumpToLatest, async (visible) => {
  if (visible || !stick.value) return
  await nextTick()
  scrollToBottom()
})

// ---------------- 生命周期 ----------------
onMounted(async () => {
  applyDocumentTitle(viewMode.value)
  window.addEventListener('popstate', onPopState)
  window.addEventListener('docmind:project-changed', onExternalWorkspaceChange)
  window.addEventListener('docmind:workspace-synced', onExternalWorkspaceChange)
  startTabProbe()
  try { draft.value = sessionStorage.getItem(draftKey()) || '' } catch { /* ignore */ }
  window.addEventListener('pagehide', () => {
    try { sessionStorage.setItem(draftKey(), draft.value) } catch { /* ignore */ }
    if (sending.value) { savePartial(); abortCtl?.abort() }
  })
  // 2026-10-19：原先这里每 20 秒轮询一次 /api/model_status（显存占用），
  // 问答页不再展示显存，该轮询与可见性恢复钩子一并删掉。

  const online = await probeBackend()
  backendOnline.value = online
  if (demoMode.value || !online) {
    setupDemoSidebar()
    return
  }
  try {
    await reloadAll()
    await refreshSessionList()
    await restoreHistory()
    // 当前 sid 没有内容（新标签/重开浏览器）时，单标签下自动续接本项目最近问答
    if (!messages.value.length) await resumeLastSession()
    await loadAskContext()
    void detectOrphanWorkflow()
  } catch (e) {
    showToast('读取配置失败：' + (e as Error).message)
  }
})

</script>

<template>
  <div class="ask-shell dsh-shell" :class="{ 'is-workbench': viewMode === 'workbench', 'is-rail-open': sidebarOpen }" @keydown="onShellKeydown">
    <GlobalTopNav
      :section="topNavSection"
      :rail-open="sidebarOpen"
      :inert="sidebarOpen"
      @navigate="onTopNavNavigate"
      @new-chat="newSidebarChat"
      @toggle-rail="toggleRail"
      @open-assistant-chat="focusAssistantChat"
      @open-agent-wall="openAssistantWall"
      @open-assistant-memory="openAssistantMemory"
      @open-settings="openTopbarSettings"
    />

    <div class="ask-body">
      <button v-if="sidebarOpen" class="sidebar-backdrop" aria-label="关闭导航" tabindex="-1" @click="closeSidebar" />

      <main class="ask-main" :class="{ 'is-empty': !messages.length, 'is-tabbed': activeTab !== 'chat', 'is-workbench': viewMode === 'workbench' }" :inert="sidebarOpen">
        <input ref="homeFileInput" type="file" accept=".pdf,.md,.txt" hidden @change="onHomeFileChange">

        <!-- 模式一：AI 问答（隐藏时仍保留组件与作答状态） -->
        <div v-show="viewMode === 'ask'" class="unified-pane unified-ask-pane" :inert="sidebarOpen || viewMode !== 'ask'">
          <!-- 上下文条：会话标题 / 模式徽标 + 右侧胶囊子页签（不是参考图里贯通整行的下划线标签条） -->
          <div class="ask-ctxbar">
            <div class="ask-ctx-left">
              <h1 class="tb-title" :title="headerTitle">{{ headerTitle }}</h1>
              <span class="tb-mode" :class="{ 'is-on': thinkingEffective || demoMode }" title="当前对话模式">
                <svg v-if="thinkingEffective || demoMode" viewBox="0 0 16 16" width="12" height="12" fill="currentColor" aria-hidden="true"><path d="M8 1.2 9.7 5.9l4.7 1.7-4.7 1.7L8 14 6.3 9.3 1.6 7.6l4.7-1.7L8 1.2Z"/></svg>
                <svg v-else viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 1.8 13 4.4v3.4c0 3.1-2 5.1-5 6.4-3-1.3-5-3.3-5-6.4V4.4L8 1.8Z"/><path d="m5.8 7.9 1.6 1.6 2.9-3.1"/></svg>
                {{ modeLabel }}
              </span>
              <span v-if="usageLabel" class="tb-usage"
                    :class="{ 'is-warn': usage?.level === 'warn', 'is-high': usage?.level === 'high' }"
                    :title="usageTitle">{{ usageLabel }}</span>
            </div>
            <nav class="ask-subtabs" role="tablist" aria-label="会话视图" @keydown="onSubtabKeydown">
              <button
                v-for="t in SUB_TABS"
                :key="t.key"
                class="ask-subtab"
                :class="{ active: activeTab === t.key }"
                type="button"
                role="tab"
                :data-tab="t.key"
                :aria-selected="activeTab === t.key"
                :tabindex="activeTab === t.key ? 0 : -1"
                @click="selectTab(t.key)"
              >
                <svg v-if="t.key === 'chat'" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 11.5a8 8 0 0 1-8 8H5l-3 2 1.8-5A8 8 0 1 1 20 11.5Z"/><path d="M8 10h8M8 14h5"/></svg>
                <svg v-else-if="t.key === 'evidence'" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2.8 20 6.5v5.2c0 4.6-3.1 7.7-8 9.5-4.9-1.8-8-4.9-8-9.5V6.5L12 2.8Z"/><path d="m8.4 11.8 2.4 2.4 4.6-4.8"/></svg>
                <svg v-else-if="t.key === 'trace'" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="5" cy="6" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="18" r="2"/><path d="M7 6h5m0 0v4m0 0h4m0 0v6"/></svg>
                <svg v-else-if="t.key === 'knowledge'" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5.2c2.6-.8 5.2-.6 8 1 2.8-1.6 5.4-1.8 8-1v13c-2.6-.8-5.2-.6-8 1-2.8-1.6-5.4-1.8-8-1z"/><path d="M12 6.2v13"/></svg>
                <svg v-else-if="t.key === 'context'" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 19V5M4 19h16"/><path d="m7 14 3.2-3.5 3 2.2L17 8l3 1.8"/></svg>
                <svg v-else viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="2.3"/><circle cx="5" cy="18" r="2.3"/><circle cx="19" cy="18" r="2.3"/><path d="m10.5 6.8-4 9M13.5 6.8l4 9M7.3 18h9.4"/></svg>
                <span>{{ t.label }}</span>
                <em v-if="t.key === 'knowledge' && docCount" class="ask-subtab-count">{{ docCount }}</em>
              </button>
            </nav>
          </div>

      <div v-if="demoMode" class="banner info">
        当前为明确启用的演示模式，示例项目与回答不代表你的本地工作区。
      </div>
      <div v-else-if="backendOnline === false" class="banner warn" role="status">
        未连接到 DocMind 本地服务。工作区数据、知识检索和模型问答暂不可用，启动服务后刷新此页即可恢复。
      </div>
      <!-- 只有「对话模型」不可用才用告警语气。仅检索不可用时用 info：
           embedding_provider 默认就是 ollama，若一律弹黄色横幅，云端对话用户
           每次都会看到「当前模型配置依赖本机 Ollama / 或改用 qwen、deepseek」，
           而他明明已经在用 deepseek——同一个误导信号的第二半。 -->
      <div v-else-if="guidance" class="banner" :class="guidanceBlocks ? 'warn' : 'info'">
        <span>{{ guidance }}</span>
      </div>

      <template v-if="activeTab === 'chat'">
        <div class="chat-stage">
          <div ref="scrollEl" class="chat-scroll" @scroll="onScroll">
            <div class="chat-col" :class="{ 'is-welcome': !messages.length }">
              <div v-if="!messages.length" class="home-layout home-dashboard">
                <section class="welcome" aria-labelledby="welcome-title">
                  <div class="dsh-welcome-mark" aria-hidden="true">
                    <svg viewBox="0 0 32 32" width="30" height="30" fill="none">
                      <path d="M5 6.5h9l3 3v17l-4-3H5z" fill="currentColor" opacity=".14" />
                      <path d="M16 9.5 21 6h6v17h-6l-5 3.5L11 23H5V6h6l5 3.5Z" stroke="currentColor" stroke-width="2" stroke-linejoin="round" />
                      <path d="M16 9.5v17M9 11h2l2 1.5M9 15h2l2 1.5M20 12.5l2-1.5h2M20 16.5l2-1.5h2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
                    </svg>
                  </div>
                  <p class="welcome-eyebrow">DocMind · 可溯源的项目知识问答</p>
                  <h2 id="welcome-title" class="welcome-title">把问题，<br>变成可核验的答案。</h2>
                  <p class="welcome-desc">基于工作区代码与资料作答：结论标注出处，思考、工具调用与产物全程可见。</p>
                  <div class="dsh-welcome-meta" aria-label="当前环境">
                    <span class="dsh-meta-chip" :class="{ 'is-off': backendOnline === false, 'is-alert': !!guidance, 'is-demo': demoMode, 'is-ready': backendOnline && !guidance && docCount > 0 }">
                      <span class="project-state-dot" aria-hidden="true"></span>{{ statusText }}
                    </span>
                    <span class="dsh-meta-chip" :title="workspaceRoot || workspaceLabel">
                      <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 7.2A2.2 2.2 0 0 1 5.7 5h3.9l2.2 2.4h6.5a2.2 2.2 0 0 1 2.2 2.2v7.2a2.2 2.2 0 0 1-2.2 2.2H5.7a2.2 2.2 0 0 1-2.2-2.2z" /></svg>
                      {{ workspaceLabel }}
                    </span>
                    <span class="dsh-meta-chip">
                      <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H5v18h14V8l-5-5Zm0 0v5h5M8 12h8M8 16h6" /></svg>
                      {{ docCount }} 份资料
                    </span>
                    <span class="dsh-meta-chip dsh-meta-model" :title="modelName">
                      <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2.5" /><path d="M9.5 2.8v3.2M14.5 2.8v3.2M9.5 18v3.2M14.5 18v3.2M2.8 9.5h3.2M2.8 14.5h3.2M18 9.5h3.2M18 14.5h3.2" /></svg>
                      {{ modelName }}
                    </span>
                  </div>

                  <!-- DocMind 提问台：首页把输入框直接放在大标题下面（不再是底部常驻条） -->
                  <div class="home-composer" role="group" aria-label="向 DocMind 提问">
                    <AskComposer
                      ref="composerRef"
                      v-model:draft="draft"
                      v-model:web-on="webOn"
                      :pending-images="pendingImages"
                      :attachment-error="attachmentError"
                      :sending="sending"
                      :can-send="canSend"
                      :gate-blocking="gateBlocking"
                      :thinking-supported="thinkingSupported"
                      :thinking-effective="thinkingEffective"
                      :thinking-native="thinkingNative"
                      :model-name="modelName"
                      :placeholder="composerPlaceholder"
                      :images-enabled="imagesEnabled"
                      :images-title="imagesEnabled ? '附加图片（PNG/JPEG/WEBP/GIF，最多 4 张，支持粘贴/拖拽）' : '当前模型不支持图片输入'"
                      :status="composerStatus"
                      :show-status="false"
                      @send="send()"
                      @stop="stop"
                      @enhance="enhance"
                      @open-settings="openSettings"
                      @add-images="addImages"
                      @remove-image="removeImage"
                      @toggle-thinking="toggleThinking()"
                    />
                  </div>

                  <!-- DocMind 自己的看家本领：点击直达知识库 / 出处 / 轨迹 / 工作台。 -->
                  <div class="dsh-pillars" role="group" aria-label="DocMind 特色能力">
                    <button type="button" class="dsh-pillar" title="打开知识库：查看全部入库资料、检索方式与上下文用量" @click="selectTab('knowledge')">
                      <span class="dsh-pillar-ico" aria-hidden="true"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5.2c2.6-.8 5.2-.6 8 1 2.8-1.6 5.4-1.8 8-1v13c-2.6-.8-5.2-.6-8 1-2.8-1.6-5.4-1.8-8-1z" /><path d="M12 6.2v13M7.4 9.2c1.1-.1 2.1.1 3 .5M13.6 9.7c.9-.4 1.9-.6 3-.5" /></svg></span>
                      <span class="dsh-pillar-copy"><b>知识库增强</b><small>资料 + 代码混合检索</small></span>
                    </button>
                    <button type="button" class="dsh-pillar is-evidence" title="打开出处：回答引用的文件位置与产物，点击即可核对原文" @click="selectTab('evidence')">
                      <span class="dsh-pillar-ico" aria-hidden="true"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2.8 20 6.5v5.2c0 4.6-3.1 7.7-8 9.5-4.9-1.8-8-4.9-8-9.5V6.5L12 2.8Z" /><path d="m8.4 11.8 2.4 2.4 4.6-4.8" /></svg></span>
                      <span class="dsh-pillar-copy"><b>回答有出处</b><small>文件 : 行号 可点击核对</small></span>
                    </button>
                    <button type="button" class="dsh-pillar" title="打开执行轨迹：逐轮查看思考、工具调用与观察结果" @click="selectTab('trace')">
                      <span class="dsh-pillar-ico" aria-hidden="true"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="5" cy="6" r="2" /><circle cx="12" cy="12" r="2" /><circle cx="19" cy="18" r="2" /><path d="M7 6h5m0 0v4m0 0h4m0 0v6" /></svg></span>
                      <span class="dsh-pillar-copy"><b>轨迹可回放</b><small>思考与工具调用全程可见</small></span>
                    </button>
                    <a class="dsh-pillar" href="/workbench" title="打开代码工作台：文件树、代码地图、改动总览、分区开发与工作流" @click.prevent="setView('workbench')">
                      <span class="dsh-pillar-ico" aria-hidden="true"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="3" /><path d="m7 9 3 3-3 3M13 15h4" /></svg></span>
                      <span class="dsh-pillar-copy"><b>工作台联动</b><small>代码地图 · 分区开发</small></span>
                    </a>
                  </div>

                  <div class="capability-heading"><span>从这些任务开始</span><span>也可以在上面的提问台直接描述你的问题</span></div>
                  <div class="suggestions capability-grid">
                    <button v-for="s in SUGGESTIONS" :key="s.title" class="suggestion" type="button" @click="useCapability(s.prompt)">
                      <span class="suggestion-icon" aria-hidden="true">
                        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
                          <path v-if="s.icon === 'code'" d="m8 7-5 5 5 5m8-10 5 5-5 5m-3-13-2 16" />
                          <path v-else-if="s.icon === 'file'" d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9l-6-6Zm0 0v6h6M8 13h8M8 17h5" />
                          <path v-else d="M4 4h16v16H4zM8 9l3 3-3 3m5 0h3" />
                        </svg>
                      </span>
                      <span class="suggestion-copy"><strong>{{ s.title }}</strong><span>{{ s.hint }}</span></span>
                      <span class="suggestion-arrow" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3 8h9M8.5 4l4 4-4 4" /></svg></span>
                    </button>
                  </div>
                </section>

              </div>

              <template v-else>
                <AskMessage
                  v-for="m in messages" :key="m.id" :msg="m"
                  :project-root="workspaceRoot"
                  @open-file="openFile"
                  @ask="(v: string) => send(v)"
                  @open-evidence="selectTab('evidence')"
                  @wf-gate="(open: boolean) => onWfGate(m.workflow!.workflowId, open)"
                  @wf-activity="onWfActivity"
                />
              </template>

              <div v-if="followups.length && !draft.trim() && !sending" class="followups">
                <span class="followups-label">继续追问</span>
                <div class="followups-row">
                  <button v-for="(q, i) in followups" :key="i" class="followup" type="button" @click="send(q)"><span class="followup-arrow" aria-hidden="true">→</span><span class="followup-label">{{ q }}</span></button>
                </div>
              </div>
            </div>
          </div>
          <div v-if="showJumpToLatest" class="jump-dock">
            <button class="jump-latest" type="button" @click="jumpToLatest">
              回到最新回答 <span aria-hidden="true">↓</span>
            </button>
          </div>
        </div>

        <footer v-if="messages.length" class="composer-wrap">
          <AskComposer
            ref="composerRef"
            v-model:draft="draft"
            v-model:web-on="webOn"
            :pending-images="pendingImages"
            :attachment-error="attachmentError"
            :sending="sending"
            :can-send="canSend"
            :gate-blocking="gateBlocking"
            :thinking-supported="thinkingSupported"
            :thinking-effective="thinkingEffective"
            :thinking-native="thinkingNative"
            :model-name="modelName"
            :placeholder="composerPlaceholder"
            :images-enabled="imagesEnabled"
            :images-title="imagesEnabled ? '附加图片（PNG/JPEG/WEBP/GIF，最多 4 张，支持粘贴/拖拽）' : '当前模型不支持图片输入'"
            :status="composerStatus"
            show-status
            @send="send()"
            @stop="stop"
            @enhance="enhance"
            @open-settings="openSettings"
            @add-images="addImages"
            @remove-image="removeImage"
            @toggle-thinking="toggleThinking()"
          />
        </footer>
      </template>

      <section v-else-if="activeTab === 'trace'" class="dsh-panel dsh-trace-panel" role="tabpanel" aria-label="执行轨迹">
        <div class="dsh-panel-inner">
          <header class="dsh-panel-head">
            <div>
              <h2>执行轨迹</h2>
              <p>每次提问的思考、工具调用与观察结果，按发生顺序排列；默认只展开最近一轮。</p>
            </div>
            <span class="dsh-panel-badge">{{ traceRowCount }} 个步骤</span>
          </header>
          <div v-if="!traceTurns.length" class="dsh-panel-empty">
            <span class="dsh-empty-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 4.5h14M5 9.5h9M5 14.5h11M5 19.5h6" /><circle cx="18" cy="15" r="3.2" /><path d="m20.4 17.4 2 2" /></svg>
            </span>
            <strong>还没有可查看的轨迹</strong>
            <p>发起一次提问后，这里会记录模型思考、工具调用和观察结果。</p>
          </div>
          <template v-else>
            <div class="trace-toolbar">
              <div class="trace-filters" role="group" aria-label="筛选轨迹步骤">
                <button type="button" class="trace-filter" :class="{ on: traceFilter === 'all' }" :aria-pressed="traceFilter === 'all'" @click="setTraceFilter('all')">全部 <span>{{ traceRowCount }}</span></button>
                <button type="button" class="trace-filter" :class="{ on: traceFilter === 'issues' }" :aria-pressed="traceFilter === 'issues'" @click="setTraceFilter('issues')">仅失败 <span>{{ traceIssueCount }}</span></button>
                <button type="button" class="trace-filter" :class="{ on: traceFilter === 'tools' }" :aria-pressed="traceFilter === 'tools'" @click="setTraceFilter('tools')">仅工具 <span>{{ traceToolCount }}</span></button>
              </div>
              <div class="trace-bulk" role="group" aria-label="展开或收起轮次">
                <button type="button" class="trace-bulk-btn" @click="setAllTraceTurns(true)">全部展开</button>
                <button type="button" class="trace-bulk-btn" @click="setAllTraceTurns(false)">全部收起</button>
              </div>
            </div>
            <p class="trace-filter-status" role="status" aria-live="polite">
              <template v-if="traceFilter === 'issues'">仅显示失败步骤：{{ traceIssueCount }} 条，涉及 {{ visibleTraceTurns.length }} 轮。</template>
              <template v-else-if="traceFilter === 'tools'">仅显示工具步骤（调用与观察）：{{ traceToolCount }} 条，涉及 {{ visibleTraceTurns.length }} 轮。</template>
              <template v-else>默认展开最近一轮；点轮次标题可展开/收起。失败步骤 {{ traceIssueCount }} 条，工具步骤 {{ traceToolCount }} 条。</template>
            </p>
            <div v-if="!visibleTraceTurns.length" class="trace-filter-empty">
              <strong>{{ traceFilter === 'issues' ? '没有标记为失败的步骤' : '没有工具调用或观察步骤' }}</strong>
              <p>当前对话的 {{ traceTurns.length }} 轮回答里没有匹配项。</p>
              <button type="button" class="trace-reset-btn" @click="setTraceFilter('all')">查看全部步骤</button>
            </div>
            <ol v-else class="trace-turns" :data-filter="traceFilter">
              <li v-for="t in visibleTraceTurns" :key="t.index" class="trace-turn" :class="{ 'is-collapsed': !isTraceTurnOpen(t), 'has-issues': t.issueCount > 0 }">
                <header class="trace-turn-head">
                  <button type="button" class="trace-turn-toggle" :aria-expanded="isTraceTurnOpen(t)" :aria-controls="'trace-turn-' + t.index" @click="toggleTraceTurn(t)">
                    <span class="trace-turn-no">{{ String(t.index).padStart(2, '0') }}</span>
                    <span class="trace-turn-copy">
                      <strong :title="t.question || '（未记录提问）'">{{ t.question || '（未记录提问）' }}</strong>
                      <small>{{ traceTurnCountLabel(t) }} 个步骤 · {{ t.stateLabel }}<template v-if="t.issueCount"> · 失败 {{ t.issueCount }}</template></small>
                    </span>
                    <svg class="trace-turn-chev" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
                  </button>
                </header>
                <div v-if="isTraceTurnOpen(t)" :id="'trace-turn-' + t.index" class="trace-turn-body">
                  <ol v-if="t.rows.length" class="trace-steps">
                    <li v-for="r in t.rows" :key="r.key" class="trace-step" :class="['is-' + r.type, { 'is-failure': r.failed }]">
                      <span class="trace-dot" aria-hidden="true"></span>
                      <div class="trace-step-body">
                        <div class="trace-step-head">
                          <span class="trace-kind">{{ r.label }}</span>
                          <span v-if="r.title" class="trace-title">{{ r.title }}</span>
                          <span v-if="r.failed" class="trace-failure-tag">失败</span>
                          <span v-if="r.elapsed" class="trace-elapsed">{{ r.elapsed }}</span>
                          <time v-if="r.at" class="trace-at">{{ r.at }}</time>
                        </div>
                        <pre class="trace-text">{{ r.text }}</pre>
                      </div>
                    </li>
                  </ol>
                  <p v-else class="trace-no-steps">这一轮没有记录到工具调用或思考步骤，模型直接给出了回答。</p>
                </div>
              </li>
            </ol>
          </template>
        </div>
      </section>

      <section v-else-if="activeTab === 'evidence'" class="dsh-panel dsh-evidence-panel" role="tabpanel" aria-label="答案出处">
        <div class="dsh-panel-inner">
          <header class="dsh-panel-head">
            <div>
              <h2>答案出处 <span class="dsh-seal"><svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 1.8 13 4.4v3.4c0 3.1-2 5.1-5 6.4-3-1.3-5-3.3-5-6.4V4.4L8 1.8Z" /><path d="m5.8 7.9 1.6 1.6 2.9-3.1" /></svg>可核对</span></h2>
              <p>回答里引用的文件位置与产物，按提问归类；点击任一出处即可打开原文核对。</p>
            </div>
            <span class="dsh-panel-badge is-evidence">{{ evidenceRefCount }} 处出处<template v-if="evidenceArtifactCount"> · {{ evidenceArtifactCount }} 个产物</template></span>
          </header>
          <div v-if="evidenceChecking && !evidenceTurnsWithRefs.length" class="dsh-panel-empty dsh-evidence-empty" role="status" aria-live="polite">
            <strong>正在核验出处…</strong>
            <p>正在核对回答里提到的文件是否真实存在于当前工作区。</p>
          </div>
          <div v-else-if="!evidenceTurnsWithRefs.length" class="dsh-panel-empty dsh-evidence-empty">
            <span class="dsh-empty-icon is-evidence" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h6" /><path d="M14 3v5h5v3M8 9h4M8 13h6M8 17h3" /><circle cx="17" cy="17" r="3.2" /><path d="m19.4 19.4 1.8 1.8" /></svg>
            </span>
            <strong>{{ evidenceEmptyHeadline }}</strong>
            <p>{{ evidenceEmptySummary }}</p>
            <div class="evidence-empty-actions">
              <button type="button" class="evidence-empty-primary" @click="selectTab('chat')">{{ evidenceTurns.length ? '回到对话继续追问' : '去发起提问' }}</button>
              <button type="button" class="evidence-empty-link" @click="selectTab('context')">查看上下文统计</button>
            </div>
            <p class="evidence-empty-hint">出处只取回答正文里明确写出的「文件路径:行号」与产出文件；工具读过但没写进回答的文件不计入出处，可在「轨迹」中回放。</p>
          </div>
          <ol v-else class="evidence-turns">
            <li v-for="t in evidenceTurnsWithRefs" :key="t.index" class="evidence-turn">
              <header class="evidence-turn-head">
                <span class="trace-turn-no is-evidence">{{ String(t.index).padStart(2, '0') }}</span>
                <div class="trace-turn-copy">
                  <strong>{{ t.question || '（未记录提问）' }}</strong>
                  <small>{{ t.refs.length }} 处文件出处<template v-if="t.artifacts.length"> · {{ t.artifacts.length }} 个产物</template> · {{ t.stateLabel }}</small>
                </div>
              </header>
              <ul v-if="t.refs.length" class="evidence-list">
                <li v-for="(r, i) in t.refs" :key="r.path + ':' + (r.line || 0) + '-' + i">
                  <button type="button" class="evidence-item" :title="'打开 ' + evidencePath(r)" @click="openFile(r.path, r.line || 1)">
                    <span class="evidence-no">{{ String(i + 1).padStart(2, '0') }}</span>
                    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9l-6-6Zm0 0v6h6" /></svg>
                    <span class="evidence-file">{{ r.path }}</span>
                    <span v-if="r.line" class="evidence-line">:{{ r.line }}</span>
                    <span class="evidence-open">核对原文 <span aria-hidden="true">↗</span></span>
                  </button>
                </li>
              </ul>
              <div v-if="t.artifacts.length" class="evidence-artifacts">
                <span class="evidence-artifacts-label">产物</span>
                <button v-for="(a, i) in t.artifacts" :key="'a' + i" type="button" class="evidence-artifact" :disabled="!a.path" :title="a.path || a.label" @click="a.path && openFile(a.path, 1)">
                  <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3 3 7.5v9L12 21l9-4.5v-9L12 3Zm0 0v9m0 0 9-4.5M12 12 3 7.5" /></svg>
                  {{ a.label }}
                </button>
              </div>
              <p v-if="!t.refs.length" class="evidence-none">这一轮没有引用具体文件，仅列出了产物。</p>
            </li>
          </ol>
          <p class="evidence-foot">
            <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 8v5M12 16h.01" /></svg>
            出处由回答正文中的「文件路径:行号」提取；点击会在只读源码查看器中定位到对应行。没有引用具体文件的回答不会列入。
          </p>
        </div>
      </section>

      <div v-else-if="activeTab === 'context' || activeTab === 'fleet'" class="ins-tab-host">
        <InsightsPane :stage="activeTab" :session-id="sid()" :session-title="headerTitle" :live-context="usage" :generating="sending" />
      </div>

      <section v-else class="dsh-panel dsh-context-panel dsh-knowledge-panel" role="tabpanel" aria-label="当前对话的知识库与上下文">
        <div class="dsh-panel-inner">
          <header class="dsh-panel-head">
            <div>
              <h2>知识库与当前对话 <span class="dsh-seal is-soft">RAG</span></h2>
              <p>资料属于当前项目，项目内所有对话共享；这里只把「当前对话」的上下文用量单独标出来。</p>
            </div>
            <span class="dsh-panel-badge">{{ docCount }} 份资料</span>
          </header>
          <div class="kn-scope-note" role="note">
            <div><span class="kn-scope-tag">知识库归属</span>当前项目「{{ workspaceLabel }}」· 项目内对话共享，不随对话切换</div>
            <div><span class="kn-scope-tag">当前对话</span>「{{ headerTitle }}」· 下方上下文用量只属于这篇对话</div>
          </div>
          <div class="ctx-grid">
            <section class="ctx-card ctx-card-workspace">
              <h3>工作区</h3>
              <div class="ctx-workspace-name">
                <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 7.2A2.2 2.2 0 0 1 5.7 5h3.9l2.2 2.4h6.5a2.2 2.2 0 0 1 2.2 2.2v7.2a2.2 2.2 0 0 1-2.2 2.2H5.7a2.2 2.2 0 0 1-2.2-2.2z" /></svg>
                <strong>{{ workspaceLabel }}</strong>
              </div>
              <p v-if="workspaceRoot" class="ctx-path" :title="workspaceRoot">{{ workspaceRoot }}</p>
              <p v-else class="ctx-path is-empty">尚未关联本地项目目录</p>
              <div class="ctx-actions"><a class="ctx-link" href="/workbench" @click.prevent="setView('workbench')">打开代码工作台
                <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.4 8.6 8.6 3.4M4 3.4h4.6V8" /></svg>
              </a></div>
            </section>
            <section class="ctx-card ctx-card-model">
              <h3>模型与检索</h3>
              <dl class="ctx-meta">
                <dt>对话模型</dt><dd :title="modelName">{{ modelName }}</dd>
                <dt>检索方式</dt><dd>{{ embeddingLabel }}</dd>
                <dt>运行状态</dt>
                <dd class="ctx-state">
                  <span class="ctx-state-dot" :class="{ 'is-offline': backendOnline === false, 'is-demo': demoMode, 'is-alert': !!guidance, 'is-ready': backendOnline && !guidance }" aria-hidden="true"></span>
                  {{ statusText }} · {{ demoMode ? '示例数据' : '本地服务' }}
                </dd>
              </dl>
            </section>
            <section class="ctx-card ctx-card-usage">
              <h3>当前对话上下文用量 <span v-if="usageLabel" class="ctx-usage-num">{{ usageLabel }}</span></h3>
              <template v-if="usage">
                <div class="ctx-meter" role="img" :aria-label="'上下文已用 ' + Math.round(usage.percent) + '%'">
                  <span :class="{ 'is-warn': usage.level === 'warn' || usage.level === 'high' }" :style="{ width: Math.max(2, Math.min(100, usage.percent)) + '%' }"></span>
                </div>
                <p class="ctx-hint">{{ usageTitle }}</p>
              </template>
              <p v-else class="ctx-hint">当前对话还没有实时上下文快照；发起提问、作答期间，这里会显示本轮上下文窗口的占用情况。</p>
            </section>
          </div>
          <section class="ctx-docs">
            <header class="ctx-docs-head">
              <div>
                <h3>入库资料 <span class="ctx-count">{{ docCount }}</span></h3>
                <p>入库文档参与检索；回答引用的文件会在「出处」页签逐一列出，可点击核对原文。</p>
              </div>
              <button class="ctx-upload" type="button" :disabled="demoMode || ingestBusy" @click="homeFileInput?.click()">
                <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
                {{ ingestBusy ? '正在处理…' : '上传资料' }}
              </button>
            </header>
            <div v-if="docTypeStats.length" class="ctx-doc-types" aria-label="资料类型分布">
              <span v-for="d in docTypeStats" :key="d.ext" class="ctx-type-pill"><b>{{ d.ext }}</b> {{ d.count }}</span>
              <span class="ctx-type-sum">共 {{ docCount }} 份 · 检索增强 · 回答可溯源</span>
            </div>
            <p v-if="ingestMsg" class="ctx-status" role="status">{{ ingestMsg }}</p>
            <ul v-if="documents.length" class="ctx-doc-list">
              <li v-for="(name, i) in documents" :key="name" class="ctx-doc">
                <span class="ctx-doc-no">{{ String(i + 1).padStart(2, '0') }}</span>
                <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9l-6-6Zm0 0v6h6" /></svg>
                <span class="ctx-doc-name" :title="name">{{ name }}</span>
              </li>
            </ul>
            <p v-else class="ctx-empty">还没有资料文档，上传 PDF、Markdown 或文本后会在这里列出。</p>
          </section>
        </div>
      </section>

      <div v-if="orphanWf" class="wf-orphan" role="alert">
        <div class="wf-orphan-body">
          <div>该项目有一个未结束的工作流（{{ orphanStatusLabel }}），当前对话里没有它的审批卡片。</div>
          <div v-if="orphanError" class="wf-orphan-err">{{ orphanError }}</div>
        </div>
        <button class="wf-orphan-btn" :disabled="orphanBusy" @click="reattachOrphan">挂回对话继续</button>
        <button class="wf-orphan-btn danger" :disabled="orphanBusy" @click="interruptOrphan">
          {{ orphanBusy ? '处理中…' : '中断它' }}
        </button>
      </div>

      <div v-if="gateBlocking" class="gate-hint">工作流正在等待你的选择或审批，处理后才能继续提问</div>

      </div>
      <!-- 模式二：代码工作台（按需挂载；顶部为全站导航，工作台保留自己的项目/视图/搜索工具条） -->
      <section v-if="viewMode === 'workbench'" class="unified-pane unified-workbench-pane" aria-label="代码工作台" :inert="sidebarOpen">
        <WorkbenchPane @switch-ask="setView('ask')" />
      </section>

      <transition name="toast">
        <!-- role=status + aria-live：toast 此前是纯视觉提示，屏幕阅读器完全读不到
             （"模型设置已保存"、"操作失败"这类信息对盲用户是不可见的）。 -->
        <div v-if="toast" class="toast" role="status" aria-live="polite">{{ toast }}</div>
      </transition>

      <ModelSettingsDialog
        v-if="settingsVisible"
        @vue:mounted="focusSettingsDialog"
        :visible="settingsVisible"
        :config="config"
        @close="settingsVisible = false"
        @saved="onModelSaved"
      />
      <FileViewer v-if="viewer" :path="viewer.path" :line="viewer.line" @close="viewer = null" />
      <AppDialog />
      <RightSidebar
        :wall-session-id="sid()"
        :memory-session-id="sid()"
        :agent-id="memoryAgentId || 'main'"
        :agent-label="memoryAgentLabel || '平台助手'"
        ask-host
      />
      </main>

      <!-- 右侧「会话与知识库」栏：问答模式 ≥1241px 常驻；其余情况为覆盖式抽屉 -->
      <AskSidebar
        id="ask-navigation"
        ref="sidebarRef"
        class="rail"
        :class="{ 'is-open': sidebarOpen }"
        @close="closeSidebar"
        :projects="projects"
        :current-pid="currentPid"
        :config="config"
        :demo="demoMode"
        :ingest-busy="ingestBusy"
        :ingest-msg="ingestMsg"
        :sessions="sessionItems"
        :current-session-id="sid()"
        :session-busy="sessionBusy"
        @ingest="onIngest"
        @open-settings="openSidebarSettings"
        @switch-session="selectSidebarSession"
        @delete-session="deleteAskSession"
        @fork-session="forkAskSession"
        @open-knowledge="openKnowledgeFromSidebar"
      />
      <AskSettingsHost
        v-if="fullSettingsOpen && viewMode === 'ask'"
        :initial-tab="fullSettingsTab"
        @close="fullSettingsOpen = false"
      />
    </div>
  </div>
</template>
