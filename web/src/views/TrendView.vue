<script setup>
import { onMounted, ref, computed, watch } from 'vue'
import { useVideoStore } from '../stores/videos'
import { api } from '../api/client'
import TrendChart from '../components/TrendChart.vue'

const store = useVideoStore()
const granularity = ref('hour')
const selectedIds = ref([])
const allVideos = ref([])

onMounted(async () => {
  await store.fetchVideosIfStale({ sort: 'danmaku_count', limit: 30, offset: 0 })
  allVideos.value = store.videos.slice(0, 8)
  selectedIds.value = allVideos.value.slice(0, 3).map((v) => v.video_id)
  await loadTrend()
})

const loadTrend = async () => {
  if (selectedIds.value.length === 0) return
  await store.fetchTrendIfStale(selectedIds.value, granularity.value)
}

// 用户主动换 granularity / selectedIds → 强制 refetch
watch([selectedIds, granularity], () => {
  store.trendInvalidatedAt = Date.now()  // 标 dirty
  loadTrend()
}, { deep: true })

const series = computed(() => store.trend?.series || [])

const toggleVideo = (id) => {
  const i = selectedIds.value.indexOf(id)
  if (i >= 0) selectedIds.value.splice(i, 1)
  else if (selectedIds.value.length < 6) selectedIds.value.push(id)
}

const videoById = (id) => allVideos.value.find((v) => v.video_id === id)

// video_id → title 映射，传给 TrendChart 用作 legend / tooltip
const titleMap = computed(() => {
  const m = {}
  for (const v of allVideos.value) {
    m[v.video_id] = v.title
  }
  return m
})
</script>

<template>
  <div class="trend-view">
    <header class="page-header">
      <div>
        <h1>趋势对比</h1>
        <p class="subtitle">多视频弹幕量时序对比，支持粒度切换与缩放</p>
      </div>
      <div class="granularity">
        <button
          v-for="g in ['hour', 'day']"
          :key="g"
          class="gran-btn"
          :class="{ active: granularity === g }"
          @click="granularity = g"
        >
          {{ g === 'hour' ? '按小时' : '按天' }}
        </button>
      </div>
    </header>

    <section class="picker">
      <h3 class="picker-title">
        <span class="mono" style="color: var(--cta)">//</span> 选择视频（最多 6 个）
        <span class="picker-count mono">已选 {{ selectedIds.length }}</span>
      </h3>
      <div class="video-chips">
        <button
          v-for="v in allVideos"
          :key="v.video_id"
          class="chip"
          :class="{ active: selectedIds.includes(v.video_id) }"
          @click="toggleVideo(v.video_id)"
          :title="v.title"
        >
          <span class="chip-id mono">#{{ v.video_id }}</span>
          <span class="chip-title">{{ v.title.slice(0, 20) }}{{ v.title.length > 20 ? '…' : '' }}</span>
          <span class="chip-stat mono">{{ (v.danmaku_count / 10000).toFixed(1) }}w</span>
        </button>
      </div>
    </section>

    <section class="chart-panel">
      <div class="panel-header">
        <h2>弹幕时序</h2>
        <span class="tag tag-primary">
          {{ series.length }} 视频 · {{ granularity === 'hour' ? '小时' : '天' }}
        </span>
      </div>
      <TrendChart
        v-if="series.length > 0"
        :series="series"
        :granularity="granularity"
        :title-map="titleMap"
        height="560px"
      />
      <div v-else class="empty-block">请至少选择一个视频</div>
    </section>

    <section v-if="series.length > 0" class="summary">
      <div
        v-for="(s, i) in series"
        :key="s.video_id"
        class="summary-card"
        :style="{ borderLeftColor: ['#0ea5e9', '#f59e0b', '#22c55e', '#a855f7', '#06b6d4', '#ec4899'][i] }"
      >
        <div class="summary-head">
          <span class="summary-color" :style="{ background: ['#0ea5e9', '#f59e0b', '#22c55e', '#a855f7', '#06b6d4', '#ec4899'][i] }" />
          <span class="summary-id mono">v{{ s.video_id }}</span>
        </div>
        <div class="summary-title" :title="videoById(s.video_id)?.title || ''">
          {{ videoById(s.video_id)?.title || `Video ${s.video_id}` }}
        </div>
        <div class="summary-stats">
          <div class="ss">
            <span class="ss-label">总弹幕</span>
            <span class="ss-val metric">{{ s.points.reduce((a, p) => a + p.cnt, 0).toLocaleString() }}</span>
          </div>
          <div class="ss">
            <span class="ss-label">峰值桶</span>
            <span class="ss-val metric">
              {{ Math.max(...s.points.map((p) => p.cnt)).toLocaleString() }}
            </span>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.trend-view { display: flex; flex-direction: column; gap: 2rem; }
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  padding-bottom: 1.25rem;
  border-bottom: 1px solid var(--border);
}
.page-header h1 { font-size: 2.25rem; margin-bottom: 0.5rem; letter-spacing: -0.02em; }
.subtitle { color: var(--text-secondary); margin: 0; font-size: 1.05rem; }
.granularity { display: flex; gap: 0.5rem; }
.gran-btn {
  padding: 0.6rem 1.25rem;
  background: transparent;
  color: var(--text-secondary);
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  cursor: pointer;
  transition: all 200ms;
  font-size: 0.95rem;
  font-weight: 500;
}
.gran-btn:hover { color: var(--text-primary); border-color: var(--border-light); }
.gran-btn.active {
  background: var(--primary);
  color: #fff;
  border-color: var(--primary);
  box-shadow: var(--glow-primary);
}
.picker { display: flex; flex-direction: column; gap: 1.25rem; }
.picker-title {
  display: flex;
  align-items: center;
  gap: 0.875rem;
  font-size: 1.15rem;
  font-family: var(--font-sans);
  font-weight: 600;
}
.picker-count {
  margin-left: auto;
  font-size: 0.95rem;
  color: var(--text-muted);
  padding: 0.25rem 0.75rem;
  background: var(--bg-elevated);
  border-radius: var(--r-pill);
}
.video-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 0.625rem;
}
.chip {
  display: inline-flex;
  align-items: center;
  gap: 0.625rem;
  padding: 0.625rem 1rem;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: var(--r-pill);
  color: var(--text-secondary);
  font-size: 0.95rem;
  cursor: pointer;
  transition: all 200ms;
}
.chip:hover {
  border-color: var(--border-light);
  color: var(--text-primary);
  transform: translateY(-1px);
}
.chip.active {
  background: var(--primary-soft);
  border-color: var(--primary);
  color: var(--primary-dark);
  box-shadow: var(--shadow-sm);
}
[data-theme='dark'] .chip.active { color: var(--primary-light); }
.chip-id { font-size: 0.75rem; color: var(--text-muted); }
.chip-title {
  font-size: 0.9rem;
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
}
.chip-stat { font-size: 0.8rem; color: var(--cta); font-weight: 600; }
.chart-panel {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
  padding: 1.75rem;
  box-shadow: var(--shadow-sm);
}
.panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 1.25rem;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.panel-header h2 { font-size: 1.2rem; }
.empty-block { text-align: center; padding: 4rem 0; color: var(--text-muted); font-size: 1rem; }
.summary {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 1.125rem;
}
.summary-card {
  padding: 1.25rem;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-left: 4px solid;
  border-radius: var(--r-md);
  display: flex;
  flex-direction: column;
  gap: 0.875rem;
  transition: all var(--t-base);
  box-shadow: var(--shadow-sm);
}
.summary-card:hover {
  background: var(--bg-card-hover);
  transform: translateY(-2px);
  box-shadow: var(--shadow-md);
}
.summary-head {
  display: flex;
  align-items: center;
  gap: 0.625rem;
}
.summary-color {
  width: 12px;
  height: 12px;
  border-radius: 3px;
  box-shadow: 0 0 8px currentColor;
}
.summary-id { font-size: 0.8rem; color: var(--text-muted); }
.summary-title {
  font-size: 1rem;
  color: var(--text-primary);
  font-weight: 500;
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-height: 2.9em;
}
.summary-stats { display: flex; gap: 2rem; padding-top: 0.5rem; border-top: 1px solid var(--border); }
.ss { display: flex; flex-direction: column; gap: 0.25rem; }
.ss-label { font-size: 0.7rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.05em; }
.ss-val { font-size: 1.35rem; color: var(--text-primary); }
@media (max-width: 768px) {
  .page-header { flex-direction: column; align-items: flex-start; gap: 1rem; }
  .page-header h1 { font-size: 1.75rem; }
}
</style>
