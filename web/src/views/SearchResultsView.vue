<script setup>
import { ref, onMounted, onUnmounted, computed } from 'vue'
import { useRoute, useRouter, RouterLink } from 'vue-router'
import { api } from '../api/client'
import { useVideoStore } from '../stores/videos'
import VideoCard from '../components/VideoCard.vue'

const props = defineProps({
  taskId: { type: String, required: true },
})

const route = useRoute()
const router = useRouter()
const store = useVideoStore()

const status = ref(null)        // { task_id, status, step, step_index, ... }
const videos = ref([])
const loading = ref(true)
const error = ref(null)
let pollTimer = null

const isDone = computed(() => status.value?.status === 'done')
const isError = computed(() => status.value?.status === 'error')
const isRunning = computed(() => {
  const s = status.value?.status
  return s === 'queued' || s === 'searching' || s === 'crawling' || s === 'processing'
})
const isCancelled = computed(() => status.value?.status === 'cancelled')

async function loadOnce() {
  try {
    const data = await api.getSearchResults(props.taskId)
    status.value = {
      status: data.status,
      keyword: data.keyword,
      videos_found: (data.videos || []).map((v) => v.video_id),
    }
    videos.value = data.videos || []
    if (data.status === 'done' || data.status === 'error' || data.status === 'cancelled') {
      return true
    }
    return false
  } catch (e) {
    if (e.response?.status === 404) {
      error.value = '找不到该任务（可能已被清除或重启过）'
    } else {
      error.value = e.response?.data?.detail || e.message
    }
    return true  // 停止轮询
  }
}

async function pollStatus() {
  const done = await loadOnce()
  if (done) {
    stopPolling()
    loading.value = false
  } else {
    pollTimer = setTimeout(pollStatus, 2000)
  }
}

function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

onMounted(() => {
  loading.value = true
  error.value = null
  pollStatus()
})

onUnmounted(() => {
  stopPolling()
})

async function retry() {
  if (!status.value?.keyword) return
  const nVideos = videos.value.length || 5
  await store.startSearch(status.value.keyword, nVideos)
  if (store.searchTaskId) {
    router.replace(`/search/results/${store.searchTaskId}`)
  }
}

function goBack() {
  router.push('/search')
}
</script>

<template>
  <div class="results-view">
    <div class="back-bar">
      <button class="back-btn" @click="goBack">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M19 12H5M12 19l-7-7 7-7" />
        </svg>
        返回搜索
      </button>
    </div>

    <!-- 加载中 -->
    <div v-if="loading && !status" class="loading">
      <span class="mini-spinner" />
      加载中...
    </div>

    <!-- 404 / 错误 -->
    <div v-else-if="error" class="error-state">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" class="error-icon">
        <circle cx="12" cy="12" r="10" />
        <path d="M9 9l6 6M15 9l-6 6" />
      </svg>
      <h2>{{ error }}</h2>
      <p>任务可能已被清理，或后端已重启。</p>
      <button class="primary-btn" @click="goBack">返回搜索</button>
    </div>

    <!-- 正常状态 -->
    <div v-else class="content">
      <header class="result-header">
        <h1>关键词「{{ status?.keyword }}」</h1>
        <div class="result-meta">
          <span v-if="isDone" class="status-chip chip-done">✅ 已完成</span>
          <span v-else-if="isError" class="status-chip chip-error">❌ 失败</span>
          <span v-else-if="isCancelled" class="status-chip chip-cancelled">⛔ 已取消</span>
          <span v-else class="status-chip chip-running">⏳ 运行中</span>

          <span v-if="isDone" class="meta-stats">
            新增 <strong>{{ videos.length }}</strong> 个视频
            ·  共 <strong>{{ status.videos_found?.length || videos.length }}</strong> 个
          </span>
        </div>
      </header>

      <!-- 进行中:显示进度信息 -->
      <div v-if="isRunning" class="running-info">
        <p>📡 任务正在执行中，请在
          <RouterLink to="/search" class="link">数据探索</RouterLink>
          页面查看实时进度。
        </p>
        <p class="hint">此页面会在任务完成时自动更新（每 2 秒轮询）。</p>
      </div>

      <!-- 完成:显示视频网格 -->
      <div v-if="isDone && videos.length" class="grid">
        <VideoCard
          v-for="v in videos"
          :key="v.video_id"
          :video="v"
        />
      </div>

      <!-- 完成但无视频 -->
      <div v-else-if="isDone && !videos.length" class="empty">
        <p>任务完成，但本次没有新增视频。</p>
        <p class="hint">可能原因：搜索结果被阈值过滤；或数据库已存在这些视频。</p>
      </div>

      <!-- 错误:重试 -->
      <div v-if="isError" class="error-block">
        <h3>任务执行失败</h3>
        <button class="primary-btn" @click="retry">重试</button>
      </div>

      <!-- 已取消 -->
      <div v-if="isCancelled" class="cancelled-block">
        <h3>任务已被取消</h3>
        <button class="primary-btn" @click="retry">重新搜索</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.results-view {
  max-width: 1280px;
  margin: 0 auto;
  padding: 1.5rem;
}

.back-bar {
  margin-bottom: 1rem;
}
.back-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  background: transparent;
  border: 1px solid var(--border);
  color: var(--text-secondary);
  padding: 0.4rem 0.85rem;
  border-radius: var(--r-pill);
  font-size: 0.85rem;
  cursor: pointer;
  transition: all var(--t-base);
}
.back-btn:hover {
  border-color: var(--primary);
  color: var(--primary);
}
.back-btn svg {
  width: 16px;
  height: 16px;
}

.loading,
.error-state {
  text-align: center;
  padding: 4rem 1rem;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
}
.loading {
  color: var(--text-muted);
}
.mini-spinner {
  display: inline-block;
  width: 16px;
  height: 16px;
  border: 2px solid var(--border);
  border-top-color: var(--primary);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
  margin-right: 0.5rem;
  vertical-align: middle;
}
@keyframes spin { to { transform: rotate(360deg); } }

.error-icon {
  width: 64px;
  height: 64px;
  color: var(--danger);
  margin-bottom: 1rem;
}
.error-state h2 {
  color: var(--text-primary);
  margin: 0 0 0.5rem;
}
.error-state p {
  color: var(--text-muted);
  margin: 0 0 1.5rem;
}

.content {
  /* 正常布局 */
}
.result-header {
  margin-bottom: 1.5rem;
  padding-bottom: 1rem;
  border-bottom: 1px solid var(--border);
}
.result-header h1 {
  font-size: 1.5rem;
  margin: 0 0 0.5rem;
  color: var(--text-primary);
  font-weight: 600;
}
.result-meta {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
}
.status-chip {
  display: inline-flex;
  padding: 0.25rem 0.7rem;
  border-radius: var(--r-pill);
  font-size: 0.85rem;
  font-weight: 600;
}
.chip-done      { background: rgb(34 197 94 / 0.12);  color: rgb(22 163 74); }
.chip-error     { background: rgb(239 68 68 / 0.12);  color: rgb(220 38 38); }
.chip-cancelled { background: rgb(107 114 128 / 0.12); color: rgb(75 85 99); }
.chip-running   { background: rgb(59 130 246 / 0.12); color: rgb(37 99 235); animation: pulse 1.5s ease-in-out infinite; }
.meta-stats {
  color: var(--text-secondary);
  font-size: 0.9rem;
  font-family: var(--font-mono);
}
.meta-stats strong {
  color: var(--text-primary);
  font-weight: 600;
}

.running-info,
.error-block,
.cancelled-block {
  padding: 1.5rem;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  margin-bottom: 1rem;
}
.running-info p,
.error-block p,
.cancelled-block p {
  margin: 0 0 0.5rem;
  color: var(--text-secondary);
}
.running-info .hint,
.error-block .hint,
.cancelled-block .hint {
  color: var(--text-muted);
  font-size: 0.85rem;
}
.link {
  color: var(--primary);
  text-decoration: none;
  font-weight: 500;
}
.link:hover {
  text-decoration: underline;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 1.25rem;
}

.empty {
  padding: 3rem 1rem;
  text-align: center;
  color: var(--text-muted);
  background: var(--bg-card);
  border: 1px dashed var(--border);
  border-radius: var(--r-lg);
}
.empty .hint {
  font-size: 0.85rem;
  opacity: 0.7;
  margin-top: 0.5rem;
}

.primary-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  background: var(--primary);
  color: white;
  border: none;
  padding: 0.6rem 1.25rem;
  border-radius: var(--r-md);
  font-size: 0.9rem;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--t-base);
}
.primary-btn:hover {
  background: var(--primary-dark);
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.6; }
}
</style>
