<script setup>
import { onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useVideoStore } from '../stores/videos'
import SearchCrawlPanel from '../components/SearchCrawlPanel.vue'

const store = useVideoStore()
const router = useRouter()

onMounted(async () => {
  store.initSearchHistory()
  // 恢复正在跑的任务(刷新页面场景)
  await store.restoreActiveSearch()
})

function statusChipText(status) {
  switch (status) {
    case 'queued': return { text: '排队中', cls: 'chip-queued' }
    case 'searching': return { text: '搜索中', cls: 'chip-running' }
    case 'crawling': return { text: '爬取中', cls: 'chip-running' }
    case 'processing': return { text: '处理中', cls: 'chip-running' }
    case 'done': return { text: '已完成', cls: 'chip-done' }
    case 'error': return { text: '失败', cls: 'chip-error' }
    case 'cancelled': return { text: '已取消', cls: 'chip-cancelled' }
    default: return { text: status, cls: 'chip-default' }
  }
}

function formatTime(ts) {
  if (!ts) return ''
  const d = new Date(ts)
  const now = Date.now()
  const diffSec = Math.floor((now - ts) / 1000)
  if (diffSec < 60) return '刚刚'
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function goToResults(taskId) {
  router.push(`/search/results/${taskId}`)
}

function removeItem(taskId) {
  store.removeHistoryItem(taskId)
}
</script>

<template>
  <div class="search-view">
    <header class="page-header">
      <h1>🔍 数据探索</h1>
      <p class="page-sub">
        输入 B 站关键词，自动搜索视频 + 爬取弹幕 + 跑通 9 步分析流水线（含知识图谱）。
        可连续提交多个任务，系统会依次执行。
      </p>
    </header>

    <SearchCrawlPanel />

    <section class="history-section">
      <div class="history-header">
        <h2>📜 搜索历史</h2>
        <button
          v-if="store.searchHistory.length"
          class="clear-btn"
          @click="store.clearAllHistory()"
        >
          清空全部
        </button>
      </div>

      <div v-if="!store.searchHistory.length" class="empty">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" class="empty-icon">
          <circle cx="12" cy="12" r="10" />
          <path d="M12 6v6l4 2" />
        </svg>
        <p>还没有搜索记录</p>
        <p class="empty-hint">试试搜索「深度学习」或「Python 教程」看看效果</p>
      </div>

      <ul v-else class="history-list">
        <li
          v-for="item in store.searchHistory"
          :key="item.taskId"
          class="history-item"
        >
          <div class="item-left">
            <div class="item-keyword">
              <span class="keyword-icon">📝</span>
              <span class="keyword-text">{{ item.keyword }}</span>
            </div>
            <div class="item-meta">
              <span class="item-time">{{ formatTime(item.createdAt) }}</span>
              <span v-if="item.status === 'done'" class="item-stats">
                · {{ item.nVideos }} 视频
                · {{ item.nDanmaku.toLocaleString() }} 弹幕
              </span>
            </div>
          </div>
          <div class="item-right">
            <span class="status-chip" :class="statusChipText(item.status).cls">
              {{ statusChipText(item.status).text }}
            </span>
            <button
              v-if="item.status === 'done'"
              class="view-btn"
              @click="goToResults(item.taskId)"
            >
              查看结果 →
            </button>
            <button
              v-if="['done', 'error', 'cancelled'].includes(item.status)"
              class="remove-btn"
              @click="removeItem(item.taskId)"
              title="从历史中删除"
            >
              ×
            </button>
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.search-view {
  max-width: 960px;
  margin: 0 auto;
  padding: 1.5rem;
}

.page-header {
  margin-bottom: 1.5rem;
}
.page-header h1 {
  font-size: 1.5rem;
  margin: 0 0 0.5rem;
  color: var(--text-primary);
  font-weight: 600;
}
.page-sub {
  margin: 0;
  color: var(--text-secondary);
  font-size: 0.9rem;
  line-height: 1.6;
}

.history-section {
  margin-top: 2rem;
}
.history-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 1rem;
}
.history-header h2 {
  font-size: 1.05rem;
  margin: 0;
  color: var(--text-primary);
  font-weight: 600;
}
.clear-btn {
  background: transparent;
  border: 1px solid var(--border);
  color: var(--text-muted);
  padding: 0.3rem 0.75rem;
  border-radius: var(--r-pill);
  font-size: 0.8rem;
  cursor: pointer;
  transition: all var(--t-base);
}
.clear-btn:hover {
  color: var(--danger);
  border-color: var(--danger);
}

.empty {
  text-align: center;
  padding: 3rem 1rem;
  background: var(--bg-card);
  border: 1px dashed var(--border);
  border-radius: var(--r-lg);
  color: var(--text-muted);
}
.empty-icon {
  width: 48px;
  height: 48px;
  margin-bottom: 0.75rem;
  color: var(--text-muted);
  opacity: 0.5;
}
.empty p {
  margin: 0.25rem 0;
  font-size: 0.95rem;
}
.empty-hint {
  font-size: 0.85rem;
  opacity: 0.7;
}

.history-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}
.history-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 0.875rem 1rem;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  transition: all var(--t-base);
}
.history-item:hover {
  border-color: var(--primary-light);
  box-shadow: var(--shadow-sm);
}
.item-left {
  flex: 1;
  min-width: 0;
}
.item-keyword {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-weight: 500;
  color: var(--text-primary);
  margin-bottom: 0.25rem;
}
.keyword-icon {
  font-size: 0.95rem;
}
.keyword-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.item-meta {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-size: 0.8rem;
  color: var(--text-muted);
  font-family: var(--font-mono);
}
.item-right {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-shrink: 0;
}

/* ---- 状态 chip ---- */
.status-chip {
  display: inline-flex;
  align-items: center;
  padding: 0.2rem 0.6rem;
  border-radius: var(--r-pill);
  font-size: 0.75rem;
  font-weight: 600;
}
.chip-queued   { background: rgb(234 179 8 / 0.12);  color: rgb(202 138 4); }
.chip-running  { background: rgb(59 130 246 / 0.12);  color: rgb(37 99 235); animation: pulse 1.5s ease-in-out infinite; }
.chip-done     { background: rgb(34 197 94 / 0.12);   color: rgb(22 163 74); }
.chip-error    { background: rgb(239 68 68 / 0.12);   color: rgb(220 38 38); }
.chip-cancelled{ background: rgb(107 114 128 / 0.12); color: rgb(75 85 99); }
.chip-default  { background: var(--bg-elevated);      color: var(--text-muted); }

.view-btn {
  background: var(--primary);
  color: white;
  border: none;
  padding: 0.35rem 0.85rem;
  border-radius: var(--r-pill);
  font-size: 0.8rem;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--t-base);
}
.view-btn:hover {
  background: var(--primary-dark);
  transform: translateX(2px);
}

.remove-btn {
  background: transparent;
  border: none;
  color: var(--text-muted);
  font-size: 1.2rem;
  line-height: 1;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  cursor: pointer;
  transition: all var(--t-base);
}
.remove-btn:hover {
  background: var(--bg-elevated);
  color: var(--danger);
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.6; }
}
</style>
