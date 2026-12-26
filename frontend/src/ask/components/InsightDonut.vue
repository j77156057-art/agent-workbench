<script setup lang="ts">
// 环形分布图（纯 SVG，无第三方图表库）：用于 Token 构成与耗时构成。
// 语义：segments 只做可视化，颜色由调用方从统一调色板传入；文字与数值始终用普通 DOM，便于主题与对比度。
import { computed } from 'vue'

export interface DonutSegment { label: string; value: number; color: string }

const props = withDefaults(defineProps<{
  segments: DonutSegment[]
  size?: number
  thickness?: number
  gap?: number
  centerValue?: string
  centerLabel?: string
  ariaLabel?: string
}>(), { size: 156, thickness: 15, gap: 5, centerValue: '', centerLabel: '', ariaLabel: '分布图' })

const center = computed(() => props.size / 2)
const radius = computed(() => Math.max(1, (props.size - props.thickness) / 2))
const circumference = computed(() => 2 * Math.PI * radius.value)
const total = computed(() => props.segments.reduce((s, x) => s + Math.max(0, Number(x.value) || 0), 0))
const rings = computed(() => {
  let acc = 0
  const out: Array<{ key: string; label: string; color: string; value: number; dash: number; offset: number; pct: number }> = []
  for (const seg of props.segments) {
    const value = Math.max(0, Number(seg.value) || 0)
    if (value <= 0) continue
    const len = total.value ? (value / total.value) * circumference.value : 0
    out.push({
      key: seg.label, label: seg.label, color: seg.color, value,
      dash: Math.max(0.5, len - props.gap),
      offset: -acc,
      pct: total.value ? (value / total.value) * 100 : 0,
    })
    acc += len
  }
  return out
})
</script>

<template>
  <div class="ins-donut" :style="{ width: size + 'px', height: size + 'px' }" role="img" :aria-label="ariaLabel">
    <svg :width="size" :height="size" :viewBox="'0 0 ' + size + ' ' + size" aria-hidden="true">
      <circle
        :cx="center" :cy="center" :r="radius"
        fill="none" stroke="var(--border)" stroke-opacity=".55" :stroke-width="thickness"
      />
      <g :transform="'rotate(-90 ' + center + ' ' + center + ')'">
        <circle
          v-for="ring in rings" :key="ring.key"
          :cx="center" :cy="center" :r="radius"
          fill="none" :stroke="ring.color" :stroke-width="thickness"
          stroke-linecap="round"
          :stroke-dasharray="ring.dash + ' ' + circumference"
          :stroke-dashoffset="ring.offset"
        />
      </g>
    </svg>
    <div class="ins-donut-center">
      <strong>{{ centerValue || '0' }}</strong>
      <span v-if="centerLabel">{{ centerLabel }}</span>
    </div>
  </div>
</template>
