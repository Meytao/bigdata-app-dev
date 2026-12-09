<script setup>
import { onMounted, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useVideoStore } from '../stores/videos'
import VideoCard from '../components/VideoCard.vue'

const router = useRouter()
const route = useRoute()
const store = useVideoStore()
const pageSize = 12

// 分页/排序状态写在 URL query 里,刷新/返回都保留
const sort = computed(() => String(route.query.sort || 'danmaku_count'))
const page = computed(() => Math.max(1, Number(route.query.page) || 1))

const sortOptions = [
  { value: 'danmaku_count', label: '弹幕量' },
  { value: 'play_count', label: '播放量' },
  { value: 'pub_date', label: '发布日期' },
]

const totalPages = computed(() => Math.max(1, Math.ceil(store.total / pageSize)))

// 当前页可见页码(最多 5 个,带省略号)
const pageNumbers = computed(() => {
  const t = totalPages.value
  const p = page.value
  if (t <= 5) return Array.from({ length: t }, (_, i) => i + 1)
  if (p <= 3) return [1, 2, 3, 4, '…', t]
  if (p >= t - 2) return [1, '…', t - 3, t - 2, t - 1, t]
  return [1, '…', p - 1, p, p + 1, '…', t]
})

const fetchPage = async () => {
  await store.fetchVideosIfStale({
    sort: sort.value,
    limit: pageSize,
    offset: (page.value - 1) * pageSize,
  })
}

// 合并 query 后 replace(不 push,避免分页点 1/2/3 撑爆浏览器后退栈)
const navigateTo = (updates) => {
  const next = { ...route.query, ...updates }
  for (const k of Object.keys(next)) {
    if (next[k] === undefined || next[k] === null || next[k] === '') delete next[k]
  }
  router.replace({ query: next })
}

onMounted(fetchPage)
// 用户主动换 sort/page → 强制 refetch
watch([sort, page], () => {
  store.videoListInvalidatedAt = Date.now()  // 标 dirty
  fetchPage()
})

const onSortChange = (v) => navigateTo({ sort: v, page: undefined })
const goPage = (n) => {
  if (typeof n !== 'number') return
  if (n < 1 || n > totalPages.value) return
  navigateTo({ page: n })
  window.scrollTo({ top: 0, behavior: 'smooth' })
}
const prevPage = () => goPage(page.value - 1)
const nextPage = () => goPage(page.value + 1)

const goDetail = (v) => {
  store.setSelected(v)
  // 把当前分页塞进 detail URL,goBack 时原样带回
  router.push({
    path: `/video/${v.video_id}`,
    query: { from_page: page.value, from_sort: sort.value },
  })
}
const goTrend = () => router.push('/trend')

const headline = computed(() => {
  if (store.loading) return '加载中…'
  if (store.error) return `错误: ${store.error}`
  return `${store.total} 个热门视频 · 第 ${page.value} / ${totalPages.value} 页`
})
</script>

<template>
  <div class="list-view">
    <header class="hero">
      <div>
        <h1 class="title">
          <span class="title-accent">//</span> B 站弹幕分析平台
        </h1>
        <p class="subtitle">实时采集 · 离线分析 · 主题建模 · 趋势对比</p>
      </div>
      <div class="hero-meta">
        <div class="meta-block">
          <div class="meta-label">分析视频</div>
          <div class="meta-val metric metric-lg">{{ store.total }}</div>
        </div>
        <button class="btn btn-cta" @click="goTrend">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M3 3v18h18" />
            <path d="M7 14l4-4 4 4 5-5" />
          </svg>
          趋势对比
        </button>
      </div>
    </header>

    <div class="toolbar">
      <div class="sort-bar">
        <span class="toolbar-label">排序</span>
        <button
          v-for="opt in sortOptions"
          :key="opt.value"
          class="sort-btn"
          :class="{ active: sort === opt.value }"
          @click="onSortChange(opt.value)"
        >
          {{ opt.label }}
        </button>
      </div>
      <div class="count mono">{{ headline }}</div>
    </div>

    <div v-if="store.loading" class="grid">
      <div v-for="i in 6" :key="i" class="skeleton-card">
        <div class="skeleton" style="aspect-ratio: 16/9" />
        <div class="skeleton" style="height: 1.25rem; margin: 0.75rem 0" />
        <div class="skeleton" style="height: 0.875rem; width: 60%" />
      </div>
    </div>

    <div v-else-if="store.videos.length === 0" class="empty">
      <p>暂无数据</p>
    </div>

    <div v-else class="grid">
      <div
        v-for="(v, i) in store.videos"
        :key="v.video_id"
        @click="goDetail(v)"
        style="cursor: pointer"
      >
        <VideoCard :video="v" :rank="(page - 1) * pageSize + i + 1" />
      </div>
    </div>

    <!-- 分页器 -->
    <nav v-if="!store.loading && totalPages > 1" class="pager" aria-label="分页">
      <button
        class="pager-btn"
        :disabled="page === 1"
        @click="prevPage"
        title="上一页"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M15 18l-6-6 6-6" />
        </svg>
      </button>
      <button
        v-for="(n, i) in pageNumbers"
        :key="i"
        class="pager-num"
        :class="{ active: n === page, ellipsis: n === '…' }"
        :disabled="n === '…'"
        @click="goPage(n)"
      >
        {{ n }}
      </button>
      <button
        class="pager-btn"
        :disabled="page === totalPages"
        @click="nextPage"
        title="下一页"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M9 18l6-6-6-6" />
        </svg>
      </button>
      <span class="pager-info mono">
        每页 {{ pageSize }} · 共 {{ store.total }}
      </span>
    </nav>
  </div>
</template>

<style scoped>
.list-view {
  display: flex;
  flex-direction: column;
  gap: 2rem;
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
  margin-bottom: 0.5rem;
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
.meta-val { line-height: 1; }

.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 0.5rem 0;
}
.sort-bar { display: flex; align-items: center; gap: 0.5rem; }
.toolbar-label {
  font-size: 0.85rem;
  color: var(--text-muted);
  margin-right: 0.25rem;
}
.sort-btn {
  padding: 0.375rem 0.875rem;
  background: transparent;
  color: var(--text-secondary);
  border: 1px solid var(--border);
  border-radius: var(--r-pill);
  font-size: 0.85rem;
  font-family: var(--font-sans);
  cursor: pointer;
  transition: all 200ms;
}
.sort-btn:hover {
  color: var(--text-primary);
  border-color: var(--border-light);
}
.sort-btn.active {
  color: var(--primary-light);
  background: rgb(59 130 246 / 0.12);
  border-color: var(--primary);
}
.count { font-size: 0.85rem; color: var(--text-muted); }

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 1.25rem;
}
.skeleton-card {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
  overflow: hidden;
  padding: 0;
}
.skeleton-card > * { border-radius: 0; }
.empty {
  text-align: center;
  padding: 4rem 0;
  color: var(--text-muted);
}

/* 分页器 */
.pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.375rem;
  margin-top: 1rem;
  padding: 1rem 0;
  flex-wrap: wrap;
}
.pager-btn,
.pager-num {
  min-width: 2.25rem;
  height: 2.25rem;
  padding: 0 0.5rem;
  background: var(--bg-elevated);
  color: var(--text-secondary);
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  font-size: 0.875rem;
  font-family: var(--font-mono);
  cursor: pointer;
  transition: all 200ms;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.pager-btn svg { width: 18px; height: 18px; }
.pager-btn:hover:not(:disabled),
.pager-num:hover:not(:disabled):not(.ellipsis) {
  color: var(--primary);
  border-color: var(--primary);
  background: var(--bg-card);
}
.pager-btn:disabled,
.pager-num:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.pager-num.active {
  background: var(--primary);
  color: white;
  border-color: var(--primary);
  font-weight: 600;
}
.pager-num.ellipsis {
  background: transparent;
  border-color: transparent;
  cursor: default;
}
.pager-info {
  margin-left: 0.75rem;
  font-size: 0.8rem;
  color: var(--text-muted);
}

@media (max-width: 768px) {
  .hero { flex-direction: column; align-items: flex-start; gap: 1rem; }
  .title { font-size: 1.5rem; }
  .hero-meta { width: 100%; justify-content: space-between; }
  .pager { gap: 0.25rem; }
  .pager-info { display: none; }
}
</style>
