<script setup>
import { onMounted, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useKnowledgeGraphStore } from '../stores/knowledgeGraph'
import { useVideoStore } from '../stores/videos'
import EntitySearchBox from '../components/EntitySearchBox.vue'
import KnowledgeGraphChart from '../components/KnowledgeGraphChart.vue'
import NodeDetailDrawer from '../components/NodeDetailDrawer.vue'
import TopEntitiesBar from '../components/TopEntitiesBar.vue'

const route = useRoute()
const router = useRouter()
const store = useKnowledgeGraphStore()
const videoStore = useVideoStore()

// 路由 query ↔ state
const focus = computed(() => String(route.query.focus || ''))
const drawerOpen = computed(() => Boolean(route.query.drawer))
const expandDepth = computed(() => Math.max(1, Math.min(3, Number(route.query.depth) || 1)))
// 节点数上限:?maxNodes=300(默认)→ 让用户拉更多节点看全图
const maxNodes = computed(() => {
  const q = Number(route.query.maxNodes)
  return q > 0 ? q : 300
})

const navigateTo = (updates) => {
  const next = { ...route.query, ...updates }
  for (const k of Object.keys(next)) {
    if (next[k] === undefined || next[k] === null || next[k] === '') delete next[k]
  }
  router.replace({ query: next })
}

const headline = computed(() => {
  if (store.loading) return '加载中…'
  if (store.error) return `错误: ${store.error}`
  const cnt = store.subgraph?.node_count ?? store.subgraph?.nodes?.length ?? 0
  return `${cnt} 节点 · ${store.subgraph?.edges?.length ?? 0} 边${store.subgraph?.truncated ? ' · 已截断' : ''}`
})

// 决定本次 fetch 是否绕过 Redis cache:
//  搜索 done 后首次到 KG 页 → invalidatedAt > lastFetchedAt → force=true
function shouldForce() {
  return videoStore.knowledgeGraphInvalidatedAt > videoStore.knowledgeGraphLastFetchedAt
}

function load() {
  const force = shouldForce()
  if (focus.value) {
    store.search(focus.value, 20, force)
  } else {
    store.init(maxNodes.value, force)
  }
  if (force) {
    videoStore.knowledgeGraphLastFetchedAt = Date.now()
  }
}

onMounted(load)
// query 变化(同路由)不重 mount,需要 watch 重新触发 load()
// 例:?maxNodes=500 改变节点数,?focus=Python 切换搜索
watch(() => route.query, () => load())

// 搜索
const onSearch = (q) => {
  if (!q) return
  navigateTo({ focus: q, drawer: undefined })
}
const onClearSearch = () => {
  navigateTo({ focus: undefined, drawer: undefined })
}

// 节点事件
const onNodeClick = (node) => {
  store.select(node)
  navigateTo({ drawer: 1 })
}
const onNodeDblclick = (id) => {
  navigateTo({ focus: undefined, drawer: undefined, depth: expandDepth.value })
  store.expand(id, expandDepth.value)
}
const onBackgroundClick = () => {
  store.clear()
  navigateTo({ drawer: undefined })
}
const closeDrawer = () => {
  store.clear()
  navigateTo({ drawer: undefined })
}
const onExpand = (id) => {
  navigateTo({ drawer: undefined, depth: expandDepth.value })
  store.expand(id, expandDepth.value)
}
const onNavigate = (id) => {
  const n = store.subgraph?.nodes?.find((x) => x.id === id)
  if (n) {
    store.select(n)
    navigateTo({ drawer: 1 })
  }
}

// Top 榜点击
const onEntitySelect = (entity) => {
  onSearch(entity.name)
}

// 截断/重置
const resetGraph = () => {
  // "重新加载" 按钮:清空 focus/drawer/depth + 强制 force=true 重拉
  // (绕 Redis 5min cache,确保拿到 Neo4j 最新数据)
  navigateTo({ focus: undefined, drawer: undefined, depth: undefined })
  // 必须同时设 invalidatedAt > lastFetchedAt,shouldForce() 才返 true
  // (光设 lastFetchedAt=0 不行,0 > 0 不成立)
  videoStore.knowledgeGraphInvalidatedAt = Date.now()
  videoStore.knowledgeGraphLastFetchedAt = 0
  load()
}
</script>

<template>
  <div class="kg-view">
    <header class="hero">
      <div>
        <h1 class="title">
          <span class="title-accent">//</span> 弹幕知识图谱
        </h1>
        <p class="subtitle">
          实体识别 · 情感分布 · 节点共现 · 力导向探索
        </p>
      </div>
      <div class="hero-meta">
        <div class="meta-block">
          <div class="meta-label">状态</div>
          <div class="meta-val metric metric-md mono">{{ headline }}</div>
        </div>
        <button class="btn btn-cta" @click="resetGraph">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M21 12a9 9 0 1 1-3-6.7L21 8" />
            <path d="M21 3v5h-5" />
          </svg>
          重新加载
        </button>
      </div>
    </header>

    <div class="toolbar">
      <EntitySearchBox
        :initial-value="focus"
        @search="onSearch"
        @clear="onClearSearch"
      />
      <div class="toolbar-info">
        <span class="legend-pill">
          <span class="dot dot-video" />视频
        </span>
        <span class="legend-pill">
          <span class="dot dot-keyword" />关键词
        </span>
        <span class="legend-pill">
          <span class="dot dot-entity" />实体
        </span>
        <span class="legend-pill">
          <span class="dot dot-uploader" />UP 主
        </span>
        <span class="legend-pill">
          <span class="dot dot-sentiment" />情感
        </span>
      </div>
    </div>

    <div v-if="store.error" class="error-bar">
      <strong>加载失败：</strong>{{ store.error }}
      <small>检查 Neo4j / Redis 是否在运行</small>
    </div>

    <div class="main-grid">
      <div class="chart-col">
        <div v-if="store.loading && !store.subgraph?.nodes?.length" class="skeleton-chart">
          <div class="spinner" />
          <p>正在从 Neo4j 加载图数据…</p>
        </div>
        <KnowledgeGraphChart
          v-else
          :nodes="store.subgraph?.nodes || []"
          :edges="store.subgraph?.edges || []"
          :highlight-ids="store.searchResults"
          height="640px"
          @node-click="onNodeClick"
          @node-dblclick="onNodeDblclick"
          @background-click="onBackgroundClick"
        />
        <p class="hint mono">
          单击节点查看详情 · 双击节点展开 1 跳邻域 · 拖动 / 滚轮缩放
        </p>
      </div>

      <aside class="side-col">
        <div class="side-block">
          <h3 class="side-title">高频实体 Top {{ store.topEntities.length }}</h3>
          <p class="side-sub mono">点击条形图 → 搜索该实体</p>
          <TopEntitiesBar
            :data="store.topEntities"
            :top-n="20"
            height="600px"
            @select="onEntitySelect"
          />
        </div>
      </aside>
    </div>

    <NodeDetailDrawer
      :node="store.selectedNode"
      :edges="store.subgraph?.edges || []"
      :open="drawerOpen"
      @close="closeDrawer"
      @expand="onExpand"
      @navigate="onNavigate"
    />
  </div>
</template>

<style scoped>
.kg-view {
  display: flex;
  flex-direction: column;
  gap: 1.5rem;
}

.hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 2rem;
  padding: 1.5rem 0;
  border-bottom: 1px solid var(--border);
}
.title {
  font-size: 2rem;
  letter-spacing: -0.02em;
  margin: 0 0 0.5rem;
}
.title-accent {
  color: var(--cta);
  font-weight: 700;
}
.subtitle {
  margin: 0;
  color: var(--text-secondary);
  font-size: 0.95rem;
}
.hero-meta {
  display: flex;
  align-items: center;
  gap: 1.5rem;
}
.meta-block { text-align: right; }
.meta-label {
  font-size: 0.7rem;
  color: var(--text-muted);
  text-transform: uppercase;
  letter-spacing: 0.1em;
  margin-bottom: 0.125rem;
}
.meta-val { line-height: 1.2; }

.toolbar {
  display: flex;
  gap: 1.5rem;
  align-items: center;
  flex-wrap: wrap;
}
.toolbar-info {
  display: flex;
  gap: 0.5rem;
  flex-wrap: wrap;
  align-items: center;
}
.legend-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  padding: 0.25rem 0.625rem;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--r-pill);
  font-size: 0.75rem;
  color: var(--text-secondary);
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.dot-video { background: #0ea5e9; box-shadow: 0 0 6px #0ea5e9; }
.dot-keyword { background: #f59e0b; box-shadow: 0 0 6px #f59e0b; }
.dot-entity { background: #10b981; box-shadow: 0 0 6px #10b981; }
.dot-uploader { background: #a855f7; box-shadow: 0 0 6px #a855f7; }
.dot-sentiment { background: #f43f5e; box-shadow: 0 0 6px #f43f5e; }

.error-bar {
  padding: 0.75rem 1rem;
  background: rgb(244 63 94 / 0.08);
  border: 1px solid rgb(244 63 94 / 0.3);
  border-radius: var(--r-md);
  color: var(--cta);
  font-size: 0.85rem;
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
.error-bar small { color: var(--text-muted); font-size: 0.75rem; }

.main-grid {
  display: grid;
  grid-template-columns: 1fr 360px;
  gap: 1.5rem;
  align-items: start;
}
.chart-col { display: flex; flex-direction: column; gap: 0.75rem; min-width: 0; }

.skeleton-chart {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1rem;
  height: 640px;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
  color: var(--text-muted);
}
.spinner {
  width: 36px;
  height: 36px;
  border: 3px solid var(--border);
  border-top-color: var(--primary);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}
@keyframes spin {
  to { transform: rotate(360deg); }
}

.hint {
  font-size: 0.75rem;
  color: var(--text-muted);
  text-align: center;
  margin: 0;
}

.side-col {
  display: flex;
  flex-direction: column;
  gap: 1rem;
  min-width: 0;
}
.side-block {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
  padding: 1rem;
}
.side-title {
  margin: 0 0 0.25rem;
  font-size: 0.95rem;
  color: var(--text-primary);
}
.side-sub {
  margin: 0 0 0.75rem;
  font-size: 0.7rem;
  color: var(--text-muted);
}

.mono { font-family: var(--font-mono); }

@media (max-width: 1100px) {
  .main-grid { grid-template-columns: 1fr; }
}
@media (max-width: 768px) {
  .hero { flex-direction: column; align-items: flex-start; gap: 1rem; }
  .title { font-size: 1.5rem; }
  .hero-meta { width: 100%; justify-content: space-between; }
  .toolbar { flex-direction: column; align-items: stretch; }
}
</style>
