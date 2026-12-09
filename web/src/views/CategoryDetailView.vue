<script setup>
import { onMounted, ref, computed, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useVideoStore } from '../stores/videos'
import TrendChart from '../components/TrendChart.vue'
import VideoCard from '../components/VideoCard.vue'

const props = defineProps({
  name: { type: String, required: true },
})

const router = useRouter()
const store = useVideoStore()
const granularity = ref('hour')

onMounted(() => load())

watch(() => props.name, load)

async function load() {
  await store.fetchCategoryDetail(decodeURIComponent(props.name), granularity.value)
}

watch(granularity, async () => {
  await store.fetchCategoryDetail(decodeURIComponent(props.name), granularity.value)
})

const series = computed(() => store.categoryTrend?.series || [])

const videoById = computed(() => {
  const m = {}
  for (const v of store.categoryVideos) m[v.video_id] = v
  return m
})

const titleMap = computed(() => {
  const m = {}
  for (const v of store.categoryVideos) m[v.video_id] = v.title
  return m
})

const onCardClick = (v) => {
  store.setSelected(v)
  router.push(`/video/${v.video_id}`)
}

const onBack = () => router.push('/categories')

const totalDanmaku = computed(() => {
  return store.categoryVideos.reduce((sum, v) => sum + (v.danmaku_count || 0), 0)
})

const topVideo = computed(() => {
  if (store.categoryVideos.length === 0) return null
  return store.categoryVideos[0]
})
</script>

<template>
  <div class="cat-detail-view">
    <header class="page-header">
      <button class="btn back-btn" @click="onBack">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M19 12H5M12 19l-7-7 7-7" />
        </svg>
        返回分类列表
      </button>
      <h1>
        <span class="title-accent">//</span> {{ decodeURIComponent(name) }}
      </h1>
      <p class="subtitle">
        <span class="mono">{{ store.categoryVideos.length }}</span> 个视频 ·
        分类总弹幕 <span class="mono">{{ totalDanmaku.toLocaleString() }}</span>
      </p>
    </header>

    <div v-if="store.categoryLoading" class="loading">加载中…</div>

    <template v-else>
      <!-- 趋势对比区 -->
      <section class="chart-panel">
        <div class="panel-header">
          <h2>分类内趋势对比</h2>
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
        </div>
        <TrendChart
          v-if="series.length > 0"
          :series="series"
          :granularity="granularity"
          :title-map="titleMap"
          height="480px"
        />
        <div v-else class="empty-block">该分类下无弹幕趋势数据</div>
        <p v-if="topVideo" class="panel-hint">
          含 <strong>{{ topVideo.title }}</strong> 等 {{ series.length }} 个视频
        </p>
      </section>

      <!-- 视频列表 -->
      <section class="videos-panel">
        <div class="panel-header">
          <h2>分类下的视频</h2>
          <span class="tag tag-primary">{{ store.categoryVideos.length }} 视频</span>
        </div>
        <div v-if="store.categoryVideos.length === 0" class="empty-block">
          该分类下暂无视频
        </div>
        <div v-else class="grid">
          <div
            v-for="(v, i) in store.categoryVideos.slice(0, 24)"
            :key="v.video_id"
            @click="onCardClick(v)"
            style="cursor: pointer"
          >
            <VideoCard :video="v" :rank="i + 1" />
          </div>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.cat-detail-view { width: 100%; }

.page-header {
  margin-bottom: 1.5rem;
  padding-bottom: 1rem;
  border-bottom: 1px solid var(--border-light);
}
.page-header h1 {
  font-size: 1.875rem;
  font-weight: 700;
  margin: 0.5rem 0 0.375rem;
  color: var(--text-primary);
  letter-spacing: -0.02em;
}
.title-accent {
  color: var(--cta);
  font-family: var(--font-mono);
  margin-right: 0.5rem;
}
.subtitle {
  font-size: 0.9rem;
  color: var(--text-muted);
  margin: 0;
}
.back-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  font-size: 0.85rem;
  color: var(--text-secondary);
  background: var(--bg-elevated);
  border: 1px solid var(--border-light);
  padding: 0.375rem 0.75rem;
  border-radius: var(--r-md);
  cursor: pointer;
  transition: all var(--t-base);
}
.back-btn:hover {
  color: var(--primary);
  border-color: var(--primary);
  background: var(--bg-card);
}
.back-btn svg { width: 14px; height: 14px; }

.loading {
  text-align: center;
  padding: 4rem 1rem;
  color: var(--text-muted);
}

.chart-panel,
.videos-panel {
  background: var(--bg-card);
  border: 1px solid var(--border-light);
  border-radius: var(--r-lg);
  padding: 1.25rem 1.5rem 1.5rem;
  margin-bottom: 1.5rem;
}
.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 1rem;
}
.panel-header h2 {
  font-size: 1.1rem;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0;
}
.granularity { display: flex; gap: 0.375rem; }
.gran-btn {
  padding: 0.375rem 0.75rem;
  border-radius: var(--r-pill);
  background: var(--bg-elevated);
  border: 1px solid var(--border-light);
  color: var(--text-secondary);
  font-size: 0.8rem;
  cursor: pointer;
  transition: all var(--t-base);
}
.gran-btn:hover { color: var(--text-primary); }
.gran-btn.active {
  background: var(--primary-soft);
  color: var(--primary-dark);
  border-color: var(--primary);
}

.panel-hint {
  font-size: 0.8rem;
  color: var(--text-muted);
  margin: 0.5rem 0 0;
  text-align: center;
}

.empty-block {
  padding: 3rem 1rem;
  text-align: center;
  color: var(--text-muted);
  font-size: 0.9rem;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 1rem;
}
</style>
