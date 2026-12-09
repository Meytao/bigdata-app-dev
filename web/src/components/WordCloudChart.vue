<script setup>
import { ref, watch, onMounted, onBeforeUnmount, shallowRef, computed } from 'vue'
import * as echarts from 'echarts/core'
import { TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import 'echarts-wordcloud'
import { useThemeStore } from '../stores/theme'

echarts.use([TooltipComponent, CanvasRenderer])

const props = defineProps({
  data: { type: Array, required: true },
  height: { type: String, default: '420px' },
})

const el = ref(null)
const chart = shallowRef(null)
const theme = useThemeStore()

// 清新色板：双主题都好看
const PALETTE_LIGHT = ['#0ea5e9', '#06b6d4', '#f59e0b', '#22c55e', '#a855f7', '#ec4899', '#0284c7', '#16a34a']
const PALETTE_DARK = ['#38bdf8', '#22d3ee', '#fbbf24', '#22c55e', '#c084fc', '#f472b6', '#7dd3fc', '#4ade80']

const palette = computed(() => theme.theme === 'dark' ? PALETTE_DARK : PALETTE_LIGHT)

const option = () => ({
  tooltip: {
    show: true,
    backgroundColor: theme.colors.tooltipBg,
    borderColor: theme.colors.tooltipBorder,
    textStyle: { color: theme.colors.tooltipText },
    formatter: (p) => `<b>${p.name}</b><br/>频次: ${p.value}`,
  },
  series: [
    {
      type: 'wordCloud',
      shape: 'circle',
      left: 'center',
      top: 'center',
      width: '95%',
      height: '95%',
      sizeRange: [14, 56],
      rotationRange: [-30, 30],
      rotationStep: 15,
      gridSize: 8,
      drawOutOfBound: false,
      textStyle: {
        fontFamily: 'Fira Sans, sans-serif',
        fontWeight: 'bold',
        color: () => palette.value[Math.floor(Math.random() * palette.value.length)],
      },
      emphasis: {
        textStyle: { color: theme.theme === 'dark' ? '#fcd34d' : '#f59e0b' },
      },
      data: props.data,
    },
  ],
})

const render = () => {
  if (!chart.value) return
  chart.value.setOption(option(), true)
}

onMounted(() => {
  chart.value = echarts.init(el.value, null, { renderer: 'canvas' })
  render()
  window.addEventListener('resize', resize)
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', resize)
  chart.value?.dispose()
})
const resize = () => chart.value?.resize()

watch(() => props.data, render, { deep: true })
watch(() => theme.theme, render)
</script>

<template>
  <div ref="el" class="wordcloud" :style="{ height }" />
</template>

<style scoped>
.wordcloud { width: 100%; min-height: 320px; }
</style>
