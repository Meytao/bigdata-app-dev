<script setup>
import { ref, onMounted, onBeforeUnmount, watch, shallowRef, nextTick } from 'vue'
import G6 from '@antv/g6'
import { useThemeStore } from '../stores/theme'

const props = defineProps({
  nodes: { type: Array, default: () => [] },
  edges: { type: Array, default: () => [] },
  /** 高亮 id 列表(搜索 seed) */
  highlightIds: { type: Array, default: () => [] },
  height: { type: String, default: '600px' },
})
const emit = defineEmits(['node-click', 'node-dblclick', 'background-click'])

// 节点颜色映射:video 蓝 / keyword 琥珀 / entity 翡翠 / uploader 紫 / sentiment 玫瑰
const COLORS = {
  video: '#0ea5e9',
  keyword: '#f59e0b',
  entity: '#10b981',
  uploader: '#a855f7',
  sentiment: '#f43f5e',
}

// 节点大小:Math.max(8, Math.min(40, log2(weight+1) * 6))
const nodeSize = (weight) => Math.max(8, Math.min(40, Math.log2((weight || 0) + 1) * 6))

const el = ref(null)
const graph = shallowRef(null)
const theme = useThemeStore()
let resizeObserver = null

const isDark = () => theme.theme === 'dark'
const edgeStroke = () => (isDark() ? '#475569' : '#94a3b8')
const labelFill = () => (isDark() ? '#e2e8f0' : '#1e293b')
const labelBgFill = () => (isDark() ? 'rgba(15, 23, 42, 0.8)' : 'rgba(255, 255, 255, 0.85)')

const buildData = () => {
  const highlight = new Set(props.highlightIds || [])
  return {
    nodes: props.nodes.map((n) => {
      const weight = n.properties?.weight ?? n.properties?.count ?? n.properties?.cnt ?? 1
      const color = COLORS[n.group] || '#64748b'
      return {
        id: String(n.id),
        label: n.label,
        nodeType: n.group, // 用于 defaultNode 函数式 style
        size: nodeSize(weight),
        color,
        highlighted: highlight.has(n.id),
        _raw: n,
      }
    }),
    edges: props.edges.map((e, i) => ({
      id: `e-${i}`,
      source: String(e.source),
      target: String(e.target),
      label: e.label || '',
    })),
  }
}

const render = async () => {
  if (!graph.value) return
  await nextTick()
  try {
    // G6 v4:changeData 是更新,会复用现有实例
    graph.value.changeData(buildData())
    applyStyles()
  } catch (e) {
    console.error('[G6] changeData error:', e)
  }
}

// G6 v4 不像 v5 那样支持 defaultNode 内的函数式 style,
// per-node 颜色/大小必须在 graph.updateItem() 里单独设置。
const applyStyles = () => {
  if (!graph.value) return
  const highlight = new Set(props.highlightIds || [])
  try {
    graph.value.getNodes().forEach((node) => {
      const model = node.getModel()
      const color = COLORS[model.nodeType] || '#64748b'
      const size = model.size || 16
      graph.value.updateItem(node, {
        size,
        style: { fill: color, stroke: highlight.has(model.id) ? '#fff' : color, lineWidth: highlight.has(model.id) ? 3 : 1 },
        labelCfg: {
          style: {
            fill: labelFill(),
            fontSize: 11,
          },
        },
      })
    })
    // 边颜色随主题
    graph.value.getEdges().forEach((edge) => {
      graph.value.updateItem(edge, {
        style: {
          stroke: edgeStroke(),
          endArrowFill: edgeStroke(),
        },
        labelCfg: {
          style: { fill: labelFill(), fontSize: 9 },
        },
      })
    })
  } catch (e) {
    console.error('[G6] applyStyles error:', e)
  }
}

onMounted(() => {
  if (!el.value) return
  const width = el.value.clientWidth || 800
  const heightNum = parseInt(props.height, 10) || 600

  try {
    // G6 v4:用静态 defaultNode/defaultEdge(不用函数式 style,v4 对函数式支持不稳)
    // 节点/边的颜色/大小通过 data 自带字段 + nodeStateStyles 处理
    graph.value = new G6.Graph({
      container: el.value,
      width,
      height: heightNum,
      fitView: true,
      animate: true,
      modes: {
        default: ['drag-canvas', 'zoom-canvas', 'drag-node'],
      },
      defaultNode: {
        type: 'circle',
        size: 16,
        style: {
          fill: '#64748b',
          stroke: '#64748b',
          lineWidth: 1,
        },
        labelCfg: {
          position: 'bottom',
          offset: 4,
          style: {
            fill: '#1e293b',
            fontSize: 11,
          },
        },
      },
      defaultEdge: {
        type: 'line',
        style: {
          stroke: '#94a3b8',
          lineWidth: 1,
          endArrow: true,
          endArrowSize: 6,
          endArrowFill: '#94a3b8',
        },
        labelCfg: {
          autoRotate: true,
          style: {
            fill: '#64748b',
            fontSize: 9,
          },
        },
      },
      // nodeStateStyles:highlighted 时白边加粗
      nodeStateStyles: {
        highlighted: {
          stroke: '#fff',
          lineWidth: 3,
        },
      },
      layout: {
        type: 'force',
        preventOverlap: true,
        nodeSize: 24,
        linkDistance: 80,
        nodeStrength: -120,
        edgeStrength: 0.5,
        alphaDecay: 0.04,
        animate: true,
      },
    })

    // 事件
    graph.value.on('node:click', (evt) => {
      const model = evt.item?.getModel?.() || evt.target
      if (model) {
        const node = props.nodes.find((n) => String(n.id) === String(model.id))
        if (node) emit('node-click', node)
      }
    })
    graph.value.on('node:dblclick', (evt) => {
      const model = evt.item?.getModel?.() || evt.target
      if (model?.id) emit('node-dblclick', model.id)
    })
    graph.value.on('canvas:click', () => {
      emit('background-click')
    })

    // 初次加载:先 data 再 render
    graph.value.data(buildData())
    graph.value.render()

    // 主题/高亮态:用 updateItem + stateStyles 应用 per-node 颜色
    applyStyles()
  } catch (e) {
    console.error('[G6 v4] init error:', e)
  }

  // 自适应
  if (typeof ResizeObserver !== 'undefined' && el.value) {
    resizeObserver = new ResizeObserver(() => {
      if (graph.value && el.value) {
        try {
          graph.value.changeSize(el.value.clientWidth, heightNum)
        } catch (e) {
          // ignore
        }
      }
    })
    resizeObserver.observe(el.value)
  } else {
    window.addEventListener('resize', onWindowResize)
  }
})

const onWindowResize = () => {
  if (graph.value && el.value) {
    try {
      graph.value.changeSize(el.value.clientWidth, parseInt(props.height, 10) || 600)
    } catch (e) {
      // ignore
    }
  }
}

onBeforeUnmount(() => {
  if (resizeObserver) resizeObserver.disconnect()
  window.removeEventListener('resize', onWindowResize)
  if (graph.value) {
    try {
      graph.value.destroy()
    } catch (e) {
      // ignore
    }
    graph.value = null
  }
})

watch(() => props.nodes, render, { deep: true })
watch(() => props.edges, render, { deep: true })
watch(() => props.highlightIds, render, { deep: true })
watch(() => theme.theme, render)
</script>

<template>
  <div ref="el" class="kg-chart" :style="{ height }" />
</template>

<style scoped>
.kg-chart {
  width: 100%;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
  overflow: hidden;
  position: relative;
}
</style>
