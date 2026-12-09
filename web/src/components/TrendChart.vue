<script setup>
import { ref, watch, onMounted, onBeforeUnmount, shallowRef, computed } from 'vue'
import * as echarts from 'echarts/core'
import { GridComponent, TooltipComponent, DataZoomComponent } from 'echarts/components'
import { LineChart } from 'echarts/charts'
import { CanvasRenderer } from 'echarts/renderers'
import { useThemeStore } from '../stores/theme'

echarts.use([GridComponent, TooltipComponent, DataZoomComponent, LineChart, CanvasRenderer])

const props = defineProps({
  series: { type: Array, required: true },
  height: { type: String, default: '380px' },
  granularity: { type: String, default: 'hour' },
  /** video_id → title 映射 */
  titleMap: { type: Object, default: () => ({}) },
})

const truncate = (s, n = 18) => (s && s.length > n ? s.slice(0, n) + '…' : s || '')

/** 暴露给父组件用的图例数据：[{name, color, fullTitle}] */
const legendItems = computed(() => {
  const palette = theme.theme === 'dark'
    ? ['#38bdf8', '#fbbf24', '#22c55e', '#c084fc', '#22d3ee', '#f472b6']
    : ['#0ea5e9', '#f59e0b', '#22c55e', '#a855f7', '#06b6d4', '#ec4899']
  return props.series.map((s, i) => ({
    name: s.video_id,
    color: palette[i % palette.length],
    title: props.titleMap[s.video_id] || `video ${s.video_id}`,
  }))
})

const el = ref(null)
const chart = shallowRef(null)
const theme = useThemeStore()

// 双主题调色板（清新 + 高对比）
const PALETTE = ['#0ea5e9', '#f59e0b', '#22c55e', '#a855f7', '#06b6d4', '#ec4899', '#0284c7', '#16a34a']
const PALETTE_DARK = ['#38bdf8', '#fbbf24', '#22c55e', '#c084fc', '#22d3ee', '#f472b6', '#7dd3fc', '#4ade80']

const getPalette = () => theme.theme === 'dark' ? PALETTE_DARK : PALETTE

const option = () => {
  const palette = getPalette()
  const series = props.series.map((s, i) => {
    const c = palette[i % palette.length]
    const fullTitle = props.titleMap[s.video_id] || `video ${s.video_id}`
    return {
      name: truncate(fullTitle, 22),  // 右侧垂直 legend 可显示更长
      // 完整数据留作 tooltip
      _fullTitle: fullTitle,
      type: 'line',
      smooth: true,
      symbol: 'circle',
      symbolSize: 4,
      showSymbol: false,
      lineStyle: { width: 2 },
      itemStyle: { color: c },
      areaStyle: {
        color: {
          type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
          colorStops: [
            { offset: 0, color: c + '40' },
            { offset: 1, color: c + '00' },
          ],
        },
      },
      data: s.points.map((p) => [p.ts, p.cnt]),
    }
  })
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: theme.colors.tooltipBg,
      borderColor: theme.colors.tooltipBorder,
      textStyle: { color: theme.colors.tooltipText, fontFamily: 'Fira Code, monospace' },
      axisPointer: { type: 'cross', lineStyle: { color: theme.colors.axis } },
      formatter: (params) => {
        if (!Array.isArray(params) || params.length === 0) return ''
        const time = params[0].axisValueLabel
        const lines = [`<div style="font-weight:600;margin-bottom:4px">${time}</div>`]
        params.forEach((p) => {
          const full = p.seriesName  // legend 是截断的；但我们存了 _fullTitle 在 series
          lines.push(
            `<div style="display:flex;align-items:center;gap:6px;margin:2px 0">` +
              `<span style="display:inline-block;width:8px;height:8px;background:${p.color};border-radius:2px"></span>` +
              `<span style="max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${full}</span>` +
              `<span style="margin-left:auto;font-family:'Fira Code',monospace">${p.value[1]}</span>` +
            `</div>`
          )
        })
        return lines.join('')
      },
    },
    // legend 用 HTML 自定义（见 template），ECharts 内置 legend 关闭
    grid: { top: 30, right: 30, bottom: 60, left: 50, containLabel: true },
    xAxis: {
      type: 'time',
      axisLine: { lineStyle: { color: theme.colors.axis } },
      axisLabel: { color: theme.colors.text, fontSize: 11, fontFamily: 'Fira Code' },
      splitLine: { show: false },
    },
    yAxis: {
      type: 'value',
      name: props.granularity === 'hour' ? '弹幕/小时' : '弹幕/天',
      nameTextStyle: { color: theme.colors.text, fontSize: 11 },
      axisLine: { show: false },
      axisLabel: { color: theme.colors.text, fontSize: 11, fontFamily: 'Fira Code' },
      splitLine: { lineStyle: { color: theme.colors.split, type: 'dashed' } },
    },
    dataZoom: [
      { type: 'inside', start: 0, end: 100 },
      {
        type: 'slider', start: 0, end: 100, height: 18, bottom: 10,
        backgroundColor: 'rgba(15, 23, 42, 0.05)',
        borderColor: theme.colors.axis,
        fillerColor: theme.theme === 'dark' ? 'rgba(56, 189, 248, 0.2)' : 'rgba(14, 165, 233, 0.18)',
        handleStyle: { color: theme.colors.primary },
        textStyle: { color: theme.colors.text, fontSize: 10 },
      },
    ],
    series,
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
watch(() => props.series, render, { deep: true })
watch(() => props.titleMap, render, { deep: true })
watch(() => theme.theme, render)
</script>

<template>
  <div class="trend-wrapper" :style="{ height }">
    <div ref="el" class="trend-canvas" />
    <aside v-if="legendItems.length" class="custom-legend">
      <div
        v-for="item in legendItems"
        :key="item.name"
        class="legend-item"
        :title="item.title"
      >
        <span class="legend-dot" :style="{ background: item.color }" />
        <span class="legend-name">{{ item.title }}</span>
      </div>
    </aside>
  </div>
</template>

<style scoped>
.trend-wrapper {
  width: 100%;
  display: grid;
  grid-template-columns: 1fr 200px;
  gap: 16px;
  align-items: stretch;
}
.trend-canvas {
  min-width: 0;
  height: 100%;
}
.custom-legend {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 0.75rem;
  padding: 12px 14px;
  background: var(--bg-elevated);
  border: 1px solid var(--border-light);
  border-radius: 8px;
  min-width: 0;
  align-self: stretch;
}
.legend-item {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  font-size: 0.85rem;
  line-height: 1.4;
  color: var(--text-primary);
}
.legend-dot {
  width: 10px;
  height: 10px;
  border-radius: 2px;
  margin-top: 5px;
  flex-shrink: 0;
  box-shadow: 0 0 6px currentColor;
}
.legend-name {
  word-break: break-all;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
