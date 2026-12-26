<script setup lang="ts">
// 统一页顶部全局导航：只放产品级全局模式（AI 问答 / 代码工作台）+ 右侧全局能力入口。
// 知识库、上下文、编队都是「当前对话工作区」的视图，收进主区上下文条的胶囊页签，
// 不再放到全站顶栏——否则用户无法判断它们基于哪一篇对话。
// 右侧「记忆」仍打开当前会话的上下文记忆/卡片墙侧面板，与对话内的看板不是同一入口。
const props = defineProps<{
  /** 当前全局模式：chat=AI 问答（含知识库/上下文/编队页签），workbench=代码工作台 */
  section: 'chat' | 'workbench'
  railOpen: boolean
}>()
const emit = defineEmits<{
  (e: 'navigate', target: 'chat' | 'workbench'): void
  (e: 'newChat'): void
  (e: 'toggleRail'): void
  (e: 'openAssistantChat'): void
  (e: 'openAgentWall'): void
  (e: 'openAssistantMemory'): void
  (e: 'openSettings'): void
}>()
</script>

<template>
  <header class="tnav" role="banner">
    <a class="tnav-brand" href="/" aria-label="DocMind：回到 AI 问答" @click.prevent="emit('navigate', 'chat')">
      <span class="tnav-mark" aria-hidden="true">
        <svg viewBox="0 0 32 32" width="26" height="26" fill="none">
          <path d="M5 6.5h9l3 3v17l-4-3H5z" fill="currentColor" opacity=".14" />
          <path d="M16 9.5 21 6h6v17h-6l-5 3.5L11 23H5V6h6l5 3.5Z" stroke="currentColor" stroke-width="2" stroke-linejoin="round" />
          <path d="M16 9.5v17M9 11h2l2 1.5M9 15h2l2 1.5M20 12.5l2-1.5h2M20 16.5l2-1.5h2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </span>
      <span class="tnav-brand-name">DocMind</span>
      <span class="tnav-brand-badge">知识问答</span>
    </a>

    <nav class="tnav-modes" aria-label="主导航">
      <button
        type="button"
        class="tnav-mode"
        :class="{ on: props.section === 'chat' }"
        :aria-current="props.section === 'chat' ? 'page' : undefined"
        title="AI 问答：提问、核对出处、回放执行轨迹"
        @click="emit('navigate', 'chat')"
      >
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M20 11.5a8 8 0 0 1-8 8H5l-3 2 1.8-5A8 8 0 1 1 20 11.5Z" /><path d="M8 10h8M8 14h5" />
        </svg>
        <span>AI 问答</span>
      </button>
      <button
        type="button"
        class="tnav-mode"
        :class="{ on: props.section === 'workbench' }"
        :aria-current="props.section === 'workbench' ? 'page' : undefined"
        title="代码工作台：文件树、代码地图、改动、分区开发与工作流"
        @click="emit('navigate', 'workbench')"
      >
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect x="3" y="4" width="18" height="16" rx="3" /><path d="m7 9.5 3 2.5-3 2.5M12.5 15H17" />
        </svg>
        <span>代码工作台</span>
      </button>
    </nav>

    <div class="tnav-right">
      <div class="tnav-utils" role="group" aria-label="DocMind 能力">
        <button
          type="button"
          class="tnav-util"
          title="平台助手：主助手对话、记忆与委派"
          aria-label="平台助手"
          @click="emit('openAssistantChat')"
        >
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M12 3.5 13.9 9l5.6 1.9-5.6 1.9L12 18.5l-1.9-5.7L4.5 10.9 10.1 9 12 3.5Z" /><path d="M19 16.5v4M17 18.5h4" />
          </svg>
          <span class="tnav-util-label">平台助手</span>
        </button>
        <button
          type="button"
          class="tnav-util"
          title="子 Agent 卡片墙：状态 · 对话 · 用量"
          aria-label="子 Agent 卡片墙"
          @click="emit('openAgentWall')"
        >
          <svg viewBox="0 0 24 24" width="17" height="17" fill="currentColor" aria-hidden="true">
            <rect x="4" y="4" width="6.4" height="6.4" rx="1.8" /><rect x="13.6" y="4" width="6.4" height="6.4" rx="1.8" /><rect x="4" y="13.6" width="6.4" height="6.4" rx="1.8" /><rect x="13.6" y="13.6" width="6.4" height="6.4" rx="1.8" />
          </svg>
          <span class="tnav-util-label">子 Agent</span>
        </button>
        <button
          type="button"
          class="tnav-util"
          title="上下文记忆：当前会话的注入快照、记忆库存与上下文用量"
          aria-label="上下文记忆"
          @click="emit('openAssistantMemory')"
        >
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <rect x="4" y="3.5" width="16" height="17" rx="2.5" /><path d="M8 8.5h8M8 12h8M8 15.5h5" />
          </svg>
          <span class="tnav-util-label">记忆</span>
        </button>
      </div>
      <span class="tnav-sep" aria-hidden="true"></span>
      <button type="button" class="tnav-new" title="开始一段新对话" aria-label="新对话" @click="emit('newChat')">
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
        <span class="tnav-new-label">新对话</span>
      </button>
      <button
        type="button"
        class="tnav-icon tnav-rail"
        :class="{ on: props.railOpen }"
        :title="props.railOpen ? '收起会话与知识库' : '打开会话与知识库'"
        :aria-label="props.railOpen ? '收起导航' : '打开导航'"
        :aria-expanded="props.railOpen"
        aria-controls="ask-navigation"
        @click="emit('toggleRail')"
      >
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect x="3" y="4" width="18" height="16" rx="3" /><path d="M15 4v16" />
        </svg>
      </button>
      <button type="button" class="tnav-icon tnav-settings" title="设置：外观、模型、用量与运行" aria-label="设置与外观" @click="emit('openSettings')">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <circle cx="12" cy="12" r="3.1" />
          <path d="M12 2.8v2.3M12 18.9v2.3M2.8 12h2.3M18.9 12h2.3M5.5 5.5l1.6 1.6M16.9 16.9l1.6 1.6M18.5 5.5l-1.6 1.6M7.1 16.9l-1.6 1.6" />
        </svg>
      </button>
    </div>
  </header>
</template>
