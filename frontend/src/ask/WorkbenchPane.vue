<script setup lang="ts">
// 2026-12 两页融合：代码工作台作为统一页面的「工作台模式」按需加载。
// 只在用户第一次切到代码工作台时才拉取工作台脚本 / 样式，并用独立的工作台会话域
// （window.DocMindWbSession → web-*）领取会话锁，问答会话（ask-*）保持不受影响。
import { defineAsyncComponent, h, onMounted, ref } from 'vue'
import '../workbench/style.css'
import '../workbench/viz-tokens.css'
import '../workbench/chat-ink.css'
import '../workbench/workbench-redesign.css'
import '../workbench/workbench-harness.css'

const emit = defineEmits<{ (e: 'switchAsk'): void }>()

const WorkbenchApp = defineAsyncComponent({
  loader: () => import('../workbench/App.vue'),
  delay: 0,
  timeout: 60000,
  loadingComponent: {
    render: () => h('div', { class: 'unified-wb-loading' }, '正在加载代码工作台…'),
  },
  errorComponent: {
    render: () => h('div', { class: 'unified-wb-loading is-error' }, '代码工作台加载失败，请刷新页面重试'),
  },
})

const phase = ref<'loading' | 'ready' | 'error'>('loading')
const errorMessage = ref('')

onMounted(async () => {
  try {
    const wb = window.DocMindWbSession
    if (!wb) throw new Error('工作台会话模块未加载')
    await wb.start()
    phase.value = 'ready'
  } catch (e) {
    errorMessage.value = (e as Error)?.message || '无法创建代码工作台会话'
    phase.value = 'error'
  }
})

/**
 * 工作台内部原有的「回到 AI 问答页」链接（顶栏问答页、品牌、平台助手提示等 href="/"）
 * 在同一页切回问答模式，不刷新整页；带修饰键（新标签打开）时保留浏览器默认行为。
 */
function onPaneClickCapture(event: MouseEvent) {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  const target = event.target as Element | null
  const anchor = target?.closest?.('a[href]') as HTMLAnchorElement | null
  if (!anchor || anchor.target === '_blank' || anchor.hasAttribute('download')) return
  const href = anchor.getAttribute('href') || ''
  if (href === '/' || href === '/index.html' || href === '/?' || href.startsWith('/?view=ask')) {
    event.preventDefault()
    event.stopPropagation()
    emit('switchAsk')
    // capture 阶段 stopPropagation 会跳过锚点自己的 @click（设置页「打开上下文洞察」等）；
    // 带 data-docmind-intent 的入口在这里补发页内动作，避免只能切到问答首页而丢了目标面板。
    const intent = anchor.dataset.docmindIntent
    if (intent === 'ask-memory') window.dispatchEvent(new CustomEvent('docmind:go-ask-memory'))
    else if (intent === 'ask-assistant') window.dispatchEvent(new CustomEvent('docmind:go-assistant-chat'))
  }
}
</script>

<template>
  <div class="unified-wb-host" @click.capture="onPaneClickCapture">
    <WorkbenchApp v-if="phase === 'ready'" />
    <div v-else-if="phase === 'error'" class="unified-wb-loading is-error" role="alert">
      <span>{{ errorMessage }}</span>
      <small>请刷新页面重试；问答内容不受影响，可先切回「AI 问答」。</small>
    </div>
    <div v-else class="unified-wb-loading" role="status">正在准备代码工作台…</div>
  </div>
</template>
