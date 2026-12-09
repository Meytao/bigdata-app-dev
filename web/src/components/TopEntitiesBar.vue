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
  height: { type: String, default: '600px' },
  topN: { type: Number, default: 20 },
})
const emit = defineEmits(['select'])

const el = ref(null)
const chart = shallowRef(null)
const theme = useThemeStore()

// 实体类型配色
const TYPE_COLORS = {
  nr: '#10b981',  // 人名 → 翡翠
  ns: '#0ea5e9',  // 地名 → 蓝
  nt: '#a855f7',  // 机构名 → 紫
  nz: '#f59e0b',  // 其他专名 → 琥珀
  default: '#64748b',
}
const typeColor = (t) => TYPE_COLORS[t] || TYPE_COLORS.default

const option = () => {
  const sorted = [...props.data]
    .sort((a, b) => b.count - a.count)
    .slice(0, props.topN)
    .reverse()
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      backgroundColor: theme.colors.tooltipBg,
      borderColor: theme.colors.tooltipBorder,
      textStyle: { color: theme.colors.tooltipText, fontFamily: 'Fira Code, monospace' },
      formatter: (params) => {
        if (!Array.isArray(params) || !params.length) return ''
        const p = params[0]
        const item = sorted[p.dataIndex]
        const typeLabel = ({ nr: '人名', ns: '地名', nt: '机构', nz: '专名' })[item.type] || item.type
        return `<div style="font-weight:600;margin-bottom:4px">${item.name}</div>
                <div style="display:flex;gap:8px;font-size:0.8rem">
                  <span style="color:${typeColor(item.type)}">${typeLabel}</span>
                  <span style="color:${theme.colors.text}">count = ${item.count}</span>
                </div>`
      },
    },
    grid: { top: 10, right: 30, bottom: 30, left: 90, containLabel: true },
    xAxis: {
      type: 'value',
      axisLine: { lineStyle: { color: theme.colors.axis } },
      axisLabel: { color: theme.colors.text, fontSize: 11, fontFamily: 'Fira Code' },
      splitLine: { lineStyle: { color: theme.colors.split, type: 'dashed' } },
    },
    yAxis: {
      type: 'category',
      data: sorted.map((d) => d.name),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        color: theme.colors.textPrimary,
        fontSize: 12,
        fontFamily: 'Fira Sans',
        formatter: (v) => (v.length > 10 ? v.slice(0, 9) + '…' : v),
      },
    },
    series: [
      {
        type: 'bar',
        data: sorted.map((d) => ({
          value: d.count,
          _entity: d,
          itemStyle: {
            color: typeColor(d.type),
            borderRadius: [0, 4, 4, 0],
            opacity: 0.85,
          },
        })),
        barWidth: 12,
        label: {
          show: true,
          position: 'right',
          color: theme.colors.text,
          fontSize: 10,
          fontFamily: 'Fira Code',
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

  // 点击事件：把命中的 entity emit 给父
  chart.value.on('click', (params) => {
    if (params.data?._entity) {
      emit('select', params.data._entity)
    }
  })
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
  <div ref="el" class="top-entities" :style="{ height }" />
</template>

<style scoped>
.top-entities { width: 100%; }
</style>
