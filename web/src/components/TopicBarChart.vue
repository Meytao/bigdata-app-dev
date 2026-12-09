<script setup>
import { ref, onMounted, onBeforeUnmount, shallowRef, watch } from 'vue'
import * as echarts from 'echarts/core'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { BarChart } from 'echarts/charts'
import { CanvasRenderer } from 'echarts/renderers'
import { useThemeStore } from '../stores/theme'

echarts.use([GridComponent, TooltipComponent, BarChart, CanvasRenderer])

const props = defineProps({
  topics: { type: Array, required: true },
  height: { type: String, default: '520px' },
  topN: { type: Number, default: 8 },
})

const el = ref(null)
const chart = shallowRef(null)
const theme = useThemeStore()

const PALETTE = ['#0ea5e9', '#22d3ee', '#f59e0b', '#22c55e', '#a855f7', '#ec4899', '#0284c7', '#16a34a']

const option = () => {
  const seriesData = props.topics.map((t) => {
    const items = t.words
      .slice(0, props.topN)
      .map((w, i) => ({ name: w, value: t.weights[i] }))
    return { name: `主题 ${t.topic_id}`, items }
  })
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      backgroundColor: theme.colors.tooltipBg,
      borderColor: theme.colors.tooltipBorder,
      textStyle: { color: theme.colors.tooltipText },
    },
    legend: { show: false },
    grid: { top: 10, right: 20, bottom: 20, left: 20, containLabel: true },
    xAxis: { type: 'value', show: false },
    yAxis: {
      type: 'category',
      data: seriesData.map((s) => s.name),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: theme.colors.textPrimary, fontSize: 12, fontFamily: 'Fira Sans', fontWeight: 600 },
    },
    series: [
      {
        type: 'bar',
        barWidth: 18,
        barGap: '-100%',
        silent: true,
        itemStyle: { color: 'transparent' },
        data: seriesData.map(() => 1),
      },
      {
        type: 'bar',
        barWidth: 18,
        data: seriesData.map((s) => s.items),
        renderItem: (params, api) => {
          const items = api.value(0) || []
          const cat = api.coord([0, api.value(1)])
          const start = cat[0]
          const maxX = api.size([1, 0])[0]
          const height = 18
          return {
            type: 'group',
            children: items.map((it, i) => {
              const segWidth = ((i + 1) / items.length) * (maxX - start - 10)
              const x = start + segWidth - 10
              return {
                type: 'rect',
                shape: { x, y: cat[1] - height / 2, width: 8, height, r: 2 },
                style: { fill: PALETTE[i % PALETTE.length] },
              }
            }),
          }
        },
        encode: { x: -1, y: 0 },
        itemStyle: { color: 'transparent' },
      },
    ],
  }
}

const render = () => chart.value?.setOption(option(), true)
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
watch(() => props.topics, render, { deep: true })
watch(() => theme.theme, render)
</script>

<template>
  <div ref="el" class="topic-bar" :style="{ height }" />
</template>

<style scoped>
.topic-bar { width: 100%; }
</style>
