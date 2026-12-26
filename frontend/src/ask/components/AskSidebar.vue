<script setup lang="ts">
// 右侧「会话与知识库」栏（2026-12 第三轮版式重构）：
// 原左栏的品牌 / 主导航 / 新对话迁到顶部 GlobalTopNav；这里只保留 DocMind 的知识与对话上下文：
// 项目知识库名片（展开资料 / 上传）、工作区会话列表（搜索 / 分叉 / 删除）、底部模型与设置入口。
// 问答模式 ≥1241px 时停靠在右侧；≤1240px 或工作台模式时作为覆盖式抽屉，由顶部导航按钮开合。
import { computed, nextTick, ref } from 'vue'
import type { ModelConfigInfo, ProjectInfo, SessionInfo } from '../../workbench/api'

const props = withDefaults(defineProps<{
  projects: ProjectInfo[]
  currentPid: string
  config: ModelConfigInfo | null
  demo: boolean
  ingestBusy: boolean
  ingestMsg: string
  sessions?: SessionInfo[]
  currentSessionId?: string
  sessionBusy?: boolean
}>(), { sessions: () => [], currentSessionId: '', sessionBusy: false })

const emit = defineEmits<{
  (e: 'ingest', file: File): void
  (e: 'openSettings'): void
  (e: 'switchSession', id: string): void
  (e: 'deleteSession', id: string): void
  (e: 'forkSession', id: string): void
  // DocMind 特色：从知识库卡片直接进入当前对话主区的「知识库」页签看全部资料与上下文。
  (e: 'openKnowledge'): void
  (e: 'close'): void
}>()

const fileInput = ref<HTMLInputElement | null>(null)

const current = computed(() =>
  props.projects.find((p) => p.project_id === props.currentPid) || null)
const workspaceName = computed(() => props.demo
  ? '示例游戏项目'
  : current.value?.name || '未绑定项目')
const files = computed(() => props.config?.ingested_files || [])
const visibleFiles = computed(() => props.demo
  ? ['数值设计案.pdf', '战斗规则.md', '常见问题.txt']
  : files.value)
// 知识库卡片默认收起为一张紧凑的「能力名片」，点开才列表；不挤占会话列表。
const docsOpen = ref(false)
const shownFiles = computed(() => visibleFiles.value.slice(0, 6))
// 知识库卡片副标题：明确它是项目级共享（不随单篇对话切换），同时保留「回答可溯源」。
const knowledgeMeta = computed(() => {
  if (props.ingestBusy) return '正在摄取资料…'
  if (props.demo) return '示例资料 · 项目内共享'
  if (!visibleFiles.value.length) return '上传资料，构建可检索知识库'
  return '项目内共享 · 回答可溯源'
})

const searchOpen = ref(false)
const searchInput = ref<HTMLInputElement | null>(null)
const sessionQuery = ref('')
const filteredSessions = computed(() => {
  const needle = sessionQuery.value.trim().toLowerCase()
  const items = props.sessions || []
  if (!needle) return items
  return items.filter((item) => [
    sessTitle(item), item.session_id, item.preview || '', item.updated_at || '', String(item.turns ?? ''),
  ].join(' ').toLowerCase().includes(needle))
})
function toggleSearch() {
  searchOpen.value = !searchOpen.value
  if (!searchOpen.value) { sessionQuery.value = ''; return }
  void nextTick(() => searchInput.value?.focus())
}

function pickFile() {
  if (props.demo || props.ingestBusy) return
  fileInput.value?.click()
}
function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  const f = input.files?.[0]
  if (f) emit('ingest', f)
  input.value = ''
}
function sessTitle(s: SessionInfo): string {
  return (s.title || s.preview || '').trim() || '未命名对话'
}
/** 相对时间（短格式：刚刚 / 12分钟 / 3小时 / 2天 / 3个月）。 */
function sessTime(v?: string): string {
  if (!v) return ''
  const d = new Date(v)
  if (Number.isNaN(d.getTime())) return ''
  const delta = Math.max(0, Date.now() - d.getTime())
  if (delta < 60_000) return '刚刚'
  if (delta < 3_600_000) return Math.floor(delta / 60_000) + '分钟'
  if (delta < 86_400_000) return Math.floor(delta / 3_600_000) + '小时'
  if (delta < 30 * 86_400_000) return Math.floor(delta / 86_400_000) + '天'
  if (delta < 365 * 86_400_000) return Math.floor(delta / (30 * 86_400_000)) + '个月'
  return Math.floor(delta / (365 * 86_400_000)) + '年'
}
</script>

<template>
  <aside class="ask-side rail" aria-label="会话与知识库">
    <header class="rail-headbar">
      <div class="rail-heading">
        <h2 class="rail-title">会话与知识</h2>
      </div>
      <button
        type="button"
        class="icon-button sidebar-close"
        title="关闭导航"
        aria-label="关闭导航"
        @click="emit('close')"
      >
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg>
      </button>
    </header>

    <!-- DocMind 特色：项目知识库卡片（项目内对话共享 / 回答可溯源） -->
    <section class="dsh-knowledge" :class="{ 'is-open': docsOpen }" aria-labelledby="sidebar-knowledge-title" :aria-busy="ingestBusy">
      <header class="dsh-k-head">
        <button
          type="button"
          class="dsh-k-main"
          :aria-expanded="docsOpen"
          aria-controls="sidebar-knowledge-list"
          :title="docsOpen ? '收起项目知识库' : '展开项目知识库'"
          @click="docsOpen = !docsOpen"
        >
          <span class="dsh-k-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
              <path d="M4 5.2c2.6-.8 5.2-.6 8 1 2.8-1.6 5.4-1.8 8-1v13c-2.6-.8-5.2-.6-8 1-2.8-1.6-5.4-1.8-8-1z" />
              <path d="M12 6.2v13M7.4 9.2c1.1-.1 2.1.1 3 .5M7.4 12.4c1.1-.1 2.1.1 3 .5M13.6 9.7c.9-.4 1.9-.6 3-.5M13.6 12.9c.9-.4 1.9-.6 3-.5" />
            </svg>
          </span>
          <span class="dsh-k-copy">
            <span class="dsh-k-title-row">
              <strong id="sidebar-knowledge-title">项目知识库</strong>
              <span class="dsh-count">{{ visibleFiles.length }}</span>
            </span>
            <small class="dsh-k-meta">{{ knowledgeMeta }}</small>
          </span>
          <svg class="dsh-caret" :class="{ open: docsOpen }" viewBox="0 0 12 12" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m2.5 4.5 3.5 3.5 3.5-3.5" /></svg>
        </button>
        <button
          type="button"
          class="dsh-k-upload"
          :disabled="demo || ingestBusy"
          :title="demo ? '示例模式暂不支持上传' : ingestBusy ? '正在处理资料文档' : '上传资料文档（PDF / Markdown / 文本）'"
          aria-label="上传资料文档"
          @click="pickFile"
        >
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M12 16V4m-4.5 4.5L12 4l4.5 4.5M4.5 15.5v4h15v-4" />
          </svg>
        </button>
      </header>
      <input ref="fileInput" type="file" accept=".pdf,.md,.txt" hidden @change="onFileChange">
      <p v-if="ingestMsg" class="ingest-msg" role="status" aria-live="polite">{{ ingestMsg }}</p>
      <div v-show="docsOpen" id="sidebar-knowledge-list" class="file-list">
        <div v-for="n in shownFiles" :key="n" class="file-item">
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H5v18h14V8l-5-5Zm0 0v5h5M8 12h8M8 16h6" /></svg>
          <span class="file-nm" :title="n">{{ n }}</span>
        </div>
        <p v-if="!visibleFiles.length" class="dsh-ws-empty">上传 PDF、Markdown 或文本，开始构建可检索的项目知识库</p>
        <button type="button" class="dsh-more-docs" @click="emit('openKnowledge')">
          {{ visibleFiles.length > shownFiles.length ? '在知识库中查看全部 ' + visibleFiles.length + ' 份' : '打开项目知识库' }}
          <span aria-hidden="true">→</span>
        </button>
      </div>
    </section>

    <section class="dsh-workspace" aria-label="工作区会话">
      <header class="dsh-ws-head">
        <div class="dsh-ws-heading">
          <span class="dsh-ws-title">会话记录</span>
          <span class="dsh-ws-count">{{ (sessions || []).length }}</span>
        </div>
        <div class="dsh-ws-tools">
          <button
            type="button"
            class="dsh-icon-btn"
            :class="{ on: searchOpen }"
            title="搜索对话"
            aria-label="搜索对话"
            :aria-expanded="searchOpen"
            @click="toggleSearch"
          >
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="6.5" /><path d="m19.5 19.5-4.2-4.2" /></svg>
          </button>
        </div>
      </header>
      <input
        v-if="searchOpen"
        ref="searchInput"
        v-model="sessionQuery"
        class="session-search"
        type="search"
        placeholder="搜索对话标题"
        aria-label="搜索对话标题"
      >

      <div class="dsh-group">
        <div class="dsh-group-head" :title="demo ? '示例游戏项目' : current?.root || workspaceName">
          <svg class="dsh-folder" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M3.5 7.2A2.2 2.2 0 0 1 5.7 5h3.9l2.2 2.4h6.5a2.2 2.2 0 0 1 2.2 2.2v7.2a2.2 2.2 0 0 1-2.2 2.2H5.7a2.2 2.2 0 0 1-2.2-2.2z" />
          </svg>
          <span class="dsh-group-name">{{ workspaceName }}</span>
        </div>
        <div class="sess-list" :aria-busy="sessionBusy">
          <div
            v-for="s in filteredSessions"
            :key="s.session_id"
            class="sess-item"
            :class="{ active: s.session_id === currentSessionId }"
          >
            <button
              type="button"
              class="sess-main"
              :title="sessTitle(s)"
              :aria-current="s.session_id === currentSessionId ? 'true' : undefined"
              :disabled="sessionBusy"
              @click="emit('switchSession', s.session_id)"
            >
              <span class="sess-copy"><strong>{{ sessTitle(s) }}</strong></span>
            </button>
            <span class="sess-time">{{ sessTime(s.updated_at) }}</span>
            <span class="sess-actions">
              <button
                type="button"
                class="icon-button sess-action sess-fork"
                :title="'分叉对话：' + sessTitle(s) + '（保留原对话）'"
                :aria-label="'分叉对话：' + sessTitle(s)"
                :disabled="sessionBusy"
                @click.stop="emit('forkSession', s.session_id)"
              >分叉</button>
              <button
                type="button"
                class="icon-button sess-action sess-del"
                :title="'删除对话：' + sessTitle(s)"
                :aria-label="'删除对话：' + sessTitle(s)"
                :disabled="sessionBusy"
                @click.stop="emit('deleteSession', s.session_id)"
              >
                <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5" /></svg>
              </button>
            </span>
          </div>
          <p v-if="!(sessions || []).length" class="dsh-ws-empty">还没有对话，点顶部「新对话」开始</p>
          <p v-else-if="sessionQuery && !filteredSessions.length" class="dsh-ws-empty">没有匹配的对话</p>
        </div>
      </div>
    </section>

    <footer class="sidebar-footer">
      <button type="button" class="model-settings" title="模型参数设置" aria-label="打开模型参数设置" @click="emit('openSettings')">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.7" /><circle cx="12" cy="12" r="1.7" /><circle cx="19" cy="12" r="1.7" /></svg>
        <span class="model-copy">
          <span class="model-label">模型设置</span>
          <span class="model-name" :title="config?.llm_model">{{ config?.llm_model || '未配置模型' }}</span>
        </span>
        <svg class="settings-chevron" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
      </button>
    </footer>
  </aside>
</template>
