<script setup>
import { ref, onMounted, onBeforeUnmount, shallowRef, watch } from 'vue'
import * as echarts from 'echarts/core'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { BarChart } from 'echarts/charts'
import { CanvasRenderer } from 'echarts/renderers'
import { useThemeStore } from '../stores/theme'

echarts.use([GridComponent, TooltipComponent, BarChart, CanvasRenderer])

const props = defineProps({
  data: { type: Array, required: true },
  height: { type: String, default: '380px' },
  topN: { type: Number, default: 20 },
})

const el = ref(null)
const chart = shallowRef(null)
const theme = useThemeStore()

const option = () => {
  const sorted = [...props.data].sort((a, b) => b.freq - a.freq).slice(0, props.topN).reverse()
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      backgroundColor: theme.colors.tooltipBg,
      borderColor: theme.colors.tooltipBorder,
      textStyle: { color: theme.colors.tooltipText },
    },
    grid: { top: 10, right: 20, bottom: 30, left: 80, containLabel: true },
    xAxis: {
      type: 'value',
      axisLine: { lineStyle: { color: theme.colors.axis } },
      axisLabel: { color: theme.colors.text, fontSize: 11, fontFamily: 'Fira Code' },
      splitLine: { lineStyle: { color: theme.colors.split, type: 'dashed' } },
    },
    yAxis: {
      type: 'category',
      data: sorted.map((d) => d.word),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: theme.colors.textPrimary, fontSize: 12, fontFamily: 'Fira Sans' },
    },
    series: [
      {
        type: 'bar',
        data: sorted.map((d) => ({
          value: d.freq,
          itemStyle: {
            color: {
              type: 'linear', x: 0, y: 0, x2: 1, y2: 0,
              colorStops: theme.theme === 'dark'
                ? [
                    { offset: 0, color: '#0ea5e9' },
                    { offset: 1, color: '#38bdf8' },
                  ]
                : [
                    { offset: 0, color: '#0284c7' },
                    { offset: 1, color: '#38bdf8' },
                  ],
            },
            borderRadius: [0, 4, 4, 0],
          },
        })),
        barWidth: 14,
        label: {
          show: true, position: 'right',
          color: theme.colors.text,
          fontSize: 11, fontFamily: 'Fira Code',
          formatter: (p) => p.value,
        },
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
watch(() => props.data, render, { deep: true })
watch(() => theme.theme, render)
</script>

<template>
  <div ref="el" class="top-bar" :style="{ height }" />
</template>

<style scoped>
.top-bar { width: 100%; }
</style>
