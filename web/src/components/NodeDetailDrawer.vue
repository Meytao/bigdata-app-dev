<script setup>
import { computed } from 'vue'

const props = defineProps({
  node: { type: Object, default: null },
  edges: { type: Array, default: () => [] },
  open: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'expand', 'navigate'])

const GROUP_LABELS = {
  video: '视频',
  keyword: '关键词',
  entity: '实体',
  uploader: 'UP 主',
  sentiment: '情感',
}

const GROUP_COLORS = {
  video: '#0ea5e9',
  keyword: '#f59e0b',
  entity: '#10b981',
  uploader: '#a855f7',
  sentiment: '#f43f5e',
}

const groupLabel = computed(() => GROUP_LABELS[props.node?.group] || props.node?.group || '—')
const groupColor = computed(() => GROUP_COLORS[props.node?.group] || '#64748b')

const weight = computed(() => {
  if (!props.node) return 0
  return props.node.properties?.weight ?? props.node.properties?.count ?? props.node.properties?.cnt ?? 0
})

// 与此节点相关的边
const relatedEdges = computed(() => {
  if (!props.node) return []
  return props.edges.filter((e) => e.source === props.node.id || e.target === props.node.id)
})

const nodeProps = computed(() => {
  if (!props.node) return []
  return Object.entries(props.node.properties || {})
    .filter(([k]) => k !== 'weight' && k !== 'count' && k !== 'cnt')
    .slice(0, 8)
})

const onExpand = () => emit('expand', props.node.id)
const onClose = () => emit('close')
const onNavigate = (id) => emit('navigate', id)
</script>

<template>
  <Transition name="drawer">
    <aside v-if="open && node" class="drawer">
      <header class="drawer-head">
        <div class="title-row">
          <span class="dot" :style="{ background: groupColor }" />
          <h3 class="title">{{ node.label }}</h3>
        </div>
        <button class="close-btn" @click="onClose" aria-label="关闭">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M18 6 6 18M6 6l12 12" />
          </svg>
        </button>
      </header>

      <div class="meta">
        <div class="meta-item">
          <span class="meta-label">类型</span>
          <span class="meta-val" :style="{ color: groupColor }">{{ groupLabel }}</span>
        </div>
        <div class="meta-item">
          <span class="meta-label">权重</span>
          <span class="meta-val mono">{{ weight }}</span>
        </div>
        <div class="meta-item">
          <span class="meta-label">ID</span>
          <span class="meta-val mono small">{{ node.id }}</span>
        </div>
      </div>

      <button class="expand-btn" @click="onExpand">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M21 21-6-6M3 21h6v-6M21 3h-6v6" />
        </svg>
        展开 1 跳邻域
      </button>

      <section v-if="relatedEdges.length" class="section">
        <h4 class="section-title">关联关系 ({{ relatedEdges.length }})</h4>
        <ul class="edge-list">
          <li
            v-for="(e, i) in relatedEdges.slice(0, 30)"
            :key="i"
            class="edge-item"
            @click="onNavigate(e.source === node.id ? e.target : e.source)"
          >
            <span class="edge-label mono">{{ e.label }}</span>
            <span class="edge-arrow">
              <span v-if="e.source === node.id" class="other-name">→ {{ e.target }}</span>
              <span v-else class="other-name">← {{ e.source }}</span>
            </span>
          </li>
        </ul>
      </section>

      <section v-if="nodeProps.length" class="section">
        <h4 class="section-title">属性</h4>
        <dl class="props">
          <template v-for="[k, v] in nodeProps" :key="k">
            <dt>{{ k }}</dt>
            <dd class="mono">{{ String(v) }}</dd>
          </template>
        </dl>
      </section>
    </aside>
  </Transition>
</template>

<style scoped>
.drawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  width: 360px;
  max-width: 90vw;
  background: var(--bg-card);
  border-left: 1px solid var(--border);
  box-shadow: -8px 0 24px rgba(0, 0, 0, 0.18);
  z-index: var(--z-overlay, 200);
  overflow-y: auto;
  padding: 1.25rem 1.25rem 2rem;
}

.drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 1rem;
  padding-bottom: 0.75rem;
  border-bottom: 1px solid var(--border);
}
.title-row {
  display: flex;
  align-items: center;
  gap: 0.625rem;
  flex: 1;
  min-width: 0;
}
.dot {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  flex-shrink: 0;
  box-shadow: 0 0 8px currentColor;
}
.title {
  margin: 0;
  font-size: 1.05rem;
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-all;
}
.close-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  padding: 0;
  background: transparent;
  border: none;
  color: var(--text-muted);
  border-radius: 50%;
  cursor: pointer;
  flex-shrink: 0;
  transition: all var(--t-base);
}
.close-btn:hover { color: var(--cta); background: var(--bg-elevated); }
.close-btn svg { width: 16px; height: 16px; }

.meta {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  margin-bottom: 1rem;
  padding: 0.75rem;
  background: var(--bg-elevated);
  border-radius: var(--r-md);
}
.meta-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 0.85rem;
}
.meta-label {
  color: var(--text-muted);
  font-size: 0.75rem;
  text-transform: uppercase;
  letter-spacing: 0.06em;
}
.meta-val { color: var(--text-primary); font-weight: 500; }
.meta-val.small { font-size: 0.75rem; word-break: break-all; }

.expand-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.5rem;
  width: 100%;
  padding: 0.625rem 1rem;
  background: var(--primary);
  color: white;
  border: 1px solid var(--primary);
  border-radius: var(--r-md);
  font-size: 0.9rem;
  font-weight: 500;
  font-family: var(--font-sans);
  cursor: pointer;
  transition: all var(--t-base);
  margin-bottom: 1.25rem;
}
.expand-btn:hover {
  background: var(--primary-dark);
  border-color: var(--primary-dark);
}
.expand-btn svg { width: 16px; height: 16px; }

.section { margin-bottom: 1.25rem; }
.section-title {
  margin: 0 0 0.625rem;
  font-size: 0.75rem;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--text-muted);
  font-weight: 600;
}

.edge-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
.edge-item {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.5rem 0.625rem;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--r-sm);
  font-size: 0.8rem;
  cursor: pointer;
  transition: all var(--t-base);
}
.edge-item:hover {
  border-color: var(--primary);
  background: var(--bg-card);
}
.edge-label {
  color: var(--primary);
  font-size: 0.7rem;
  background: rgb(59 130 246 / 0.1);
  padding: 0.125rem 0.375rem;
  border-radius: 4px;
  white-space: nowrap;
}
.edge-arrow { flex: 1; min-width: 0; }
.other-name {
  color: var(--text-secondary);
  word-break: break-all;
  font-size: 0.8rem;
}

.props {
  margin: 0;
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 0.375rem 0.75rem;
  font-size: 0.8rem;
}
.props dt {
  color: var(--text-muted);
  font-weight: 500;
}
.props dd {
  margin: 0;
  color: var(--text-primary);
  word-break: break-all;
}

.mono { font-family: var(--font-mono); }

/* drawer 动画 */
.drawer-enter-active,
.drawer-leave-active {
  transition: transform 250ms ease;
}
.drawer-enter-from,
.drawer-leave-to {
  transform: translateX(100%);
}
</style>
