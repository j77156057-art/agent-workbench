<script setup lang="ts">
// 问答模式下的「完整设置」宿主：顶部齿轮打开外观 / 模型 / 用量 / 运行等完整设置页，
// 复用工作台同一份 SettingsView（含外观配色、皮肤、字体、材质、MCP、记忆…），
// 让统一页在问答模式下也能改外观与全部偏好，而不是只能开“模型参数”小弹窗。
import '../workbench/style.css'
import '../workbench/viz-tokens.css'
import '../workbench/chat-ink.css'
import '../workbench/workbench-redesign.css'
import '../workbench/workbench-harness.css'
import SettingsView from '../workbench/components/SettingsView.vue'

type SettingsTab = 'usage' | 'search' | 'mcp' | 'agent' | 'memory' | 'model' | 'runtime' | 'appearance'
const props = defineProps<{ initialTab?: SettingsTab }>()
const emit = defineEmits<{ (e: 'close'): void }>()

/** 设置页里的历史站内链接（href="/"）不要整页刷新：收起设置即可（统一页本就在 /）。 */
function onClickCapture(event: MouseEvent) {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  const target = event.target as Element | null
  const anchor = target?.closest?.('a[href]') as HTMLAnchorElement | null
  if (!anchor || anchor.target === '_blank') return
  const href = anchor.getAttribute('href') || ''
  if (href === '/' || href === '/index.html') {
    event.preventDefault()
    emit('close')
  }
}
</script>

<template>
  <div class="ask-settings-host" @click.capture="onClickCapture">
    <SettingsView :visible="true" :initial-tab="props.initialTab" @close="emit('close')" />
  </div>
</template>
