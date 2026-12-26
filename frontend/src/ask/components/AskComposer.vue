<script setup lang="ts">
// DocMind 输入台（2026-12 第三轮版式重构时从 AskApp 抽出）：
// 首页放在大标题下方作为「提问台」，进入对话后停靠在主栏底部；
// 两处共用同一组能力：图片附件（点击/粘贴/拖拽）、深度思考、联网搜索、增强提问、模型切换、发送/停止。
import { nextTick, ref, watch } from 'vue'
import type { ContextUsage } from '../../workbench/api'

interface PendingImage { file: File; url: string }
interface ComposerStatus {
  usage: ContextUsage | null
  usageLabel: string
  usageTitle: string
  turnCount: number
  docCount: number
  backendOnline: boolean | null
  demoMode: boolean
}

const draft = defineModel<string>('draft', { required: true })
const webOn = defineModel<boolean>('webOn', { required: true })
withDefaults(defineProps<{
  pendingImages: PendingImage[]
  attachmentError: string
  sending: boolean
  canSend: boolean
  gateBlocking: boolean
  thinkingSupported: boolean
  thinkingEffective: boolean
  thinkingNative: boolean
  modelName: string
  placeholder: string
  imagesEnabled?: boolean
  imagesTitle?: string
  showNote?: boolean
  showStatus?: boolean
  status?: ComposerStatus
}>(), { imagesEnabled: true, imagesTitle: '附加图片（PNG/JPEG/WEBP/GIF，最多 4 张，支持粘贴/拖拽）', showNote: true, showStatus: false, status: undefined })

const emit = defineEmits<{
  (e: 'send'): void
  (e: 'stop'): void
  (e: 'enhance'): void
  (e: 'openSettings'): void
  (e: 'addImages', files: File[]): void
  (e: 'removeImage', index: number): void
  (e: 'toggleThinking'): void
}>()

const textareaEl = ref<HTMLTextAreaElement | null>(null)
const imgInputEl = ref<HTMLInputElement | null>(null)
const inputFocus = ref(false)

function autoSize() {
  const el = textareaEl.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = Math.min(el.scrollHeight, 160) + 'px'
}
function focus() {
  void nextTick(() => textareaEl.value?.focus())
}
watch(draft, () => { void nextTick(autoSize) })
defineExpose({ focus, autoSize })

function onKeydown(e: KeyboardEvent) {
  if (e.isComposing) return
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    emit('send')
  }
}
function onImagePick(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  if (files.length) emit('addImages', files)
  input.value = ''
}
function onPaste(e: ClipboardEvent) {
  const files = Array.from(e.clipboardData?.files || []).filter((f) => f.type.startsWith('image/'))
  if (files.length) { e.preventDefault(); emit('addImages', files) }
}
function onDrop(e: DragEvent) {
  e.preventDefault()
  const files = Array.from(e.dataTransfer?.files || [])
  if (files.length) emit('addImages', files)
}
</script>

<template>
  <div class="composer" :class="{ blocked: gateBlocking }">
    <div v-if="pendingImages.length" class="img-preview">
      <div v-for="(img, i) in pendingImages" :key="img.url" class="img-thumb">
        <img :src="img.url" :alt="img.file.name">
        <button class="img-x" type="button" :aria-label="'移除图片 ' + img.file.name" @click="emit('removeImage', i)">×</button>
      </div>
    </div>
    <div class="composer-input">
      <span v-show="!draft && !inputFocus" class="ghost-text" aria-hidden="true">{{ placeholder }}</span>
      <textarea
        ref="textareaEl"
        v-model="draft"
        rows="1"
        aria-label="向 AI 提问，支持检索当前项目代码与资料（Enter 发送，Shift+Enter 换行）"
        @keydown="onKeydown"
        @input="autoSize"
        @focus="inputFocus = true"
        @blur="inputFocus = false"
        @paste="onPaste"
        @dragover.prevent
        @drop="onDrop"
      ></textarea>
    </div>
    <div v-if="attachmentError" class="attach-err">{{ attachmentError }}</div>
    <div class="composer-bar">
      <div class="bar-left">
        <button
          class="tool-btn"
          type="button"
          :disabled="!imagesEnabled"
          :title="imagesTitle"
          aria-label="附加图片"
          @click="imgInputEl?.click()"
        >
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
        </button>
        <input ref="imgInputEl" type="file" accept="image/png,image/jpeg,image/webp,image/gif" multiple hidden @change="onImagePick">
        <button
          v-if="thinkingSupported"
          class="chip"
          :class="{ on: thinkingEffective, native: thinkingNative }"
          :aria-pressed="thinkingEffective"
          :disabled="thinkingNative"
          :title="thinkingNative ? '该模型内置深度思考，始终开启' : '回答前先推理，耗时更长但更稳'"
          @click="emit('toggleThinking')"
        >
          <svg viewBox="0 0 16 16" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M8 1.2 9.7 5.9l4.7 1.7-4.7 1.7L8 14 6.3 9.3 1.6 7.6l4.7-1.7L8 1.2Z" /></svg>
          深度思考
        </button>
        <button
          class="chip"
          :class="{ on: webOn }"
          :aria-pressed="webOn"
          title="开启后 AI 可检索互联网获取最新信息"
          @click="webOn = !webOn"
        >
          <svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" aria-hidden="true"><circle cx="8" cy="8" r="6" /><path d="M2.2 8h11.6M8 2c1.9 2 1.9 10 0 12M8 2c-1.9 2-1.9 10 0 12" /></svg>
          联网搜索
        </button>
        <button class="chip ghost" type="button" title="把草稿重写为更清晰的提问" @click="emit('enhance')">
          <svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 11.5 10.8 3.2l2 2-8.3 8.3-2.6.6.6-2.6ZM9.4 4.6l2 2M9 12.5h4.5" /></svg>
          增强提问
        </button>
      </div>
      <div class="bar-right">
        <button class="model-trigger" type="button" :title="'当前模型：' + modelName + '，点击打开模型设置'" @click="emit('openSettings')">
          <span class="model-trigger-name">{{ modelName }}</span>
          <svg viewBox="0 0 12 12" width="11" height="11" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m2.8 4.4 3.2 3.2 3.2-3.2" /></svg>
        </button>
        <button v-if="sending" class="send-btn stop" type="button" title="停止回答" aria-label="停止回答" @click="emit('stop')">
          <span class="stop-ico" aria-hidden="true"></span>
        </button>
        <button v-else class="send-btn" type="button" :disabled="!canSend" aria-label="发送" title="发送（Enter）；运行中发送＝打断当前轮并重定向" @click="emit('send')">
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5M5.5 11.5 12 5l6.5 6.5" /></svg>
        </button>
      </div>
    </div>
  </div>
  <div v-if="showNote" class="composer-note"><span>回答可能有误，请核对重要信息</span><span class="composer-shortcut">Enter 发送 · Shift + Enter 换行</span></div>
  <div v-if="showStatus && status" class="ask-statusbar" aria-label="运行状态">
    <span class="status-item">
      <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 11.5a8 8 0 0 1-8 8H5l-3 2 1.8-5A8 8 0 1 1 20 11.5Z" /></svg>
      {{ status.turnCount ? status.turnCount + ' 轮对话' : '新对话' }}
    </span>
    <span v-if="status.usage" class="status-item status-usage" :class="{ 'is-warn': status.usage.level === 'warn', 'is-high': status.usage.level === 'high' }" :title="status.usageTitle">
      <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><ellipse cx="12" cy="5.5" rx="7.5" ry="3" /><path d="M4.5 5.5v13c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-13M4.5 12c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3" /></svg>
      {{ status.usageLabel }}
      <span class="status-meter" aria-hidden="true"><i :style="{ width: Math.max(3, Math.min(100, status.usage.percent)) + '%' }"></i></span>
      <b class="status-pct">{{ Math.round(status.usage.percent) }}%</b>
    </span>
    <span class="status-item">
      <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9l-6-6Zm0 0v6h6" /></svg>
      {{ status.docCount }} 份资料
    </span>
    <span class="status-item status-right">
      <span class="ctx-state-dot" :class="{ 'is-offline': status.backendOnline === false, 'is-demo': status.demoMode, 'is-alert': !!status.usage && status.usage.level === 'high', 'is-ready': status.backendOnline && !status.demoMode }" aria-hidden="true"></span>
      {{ status.backendOnline === false ? '本地服务未连接' : status.demoMode ? '演示环境' : '本地服务 · 知识库增强' }}
    </span>
  </div>
</template>
