<script setup>
import { ref, computed, onUnmounted, watch, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { useVideoStore } from '../stores/videos'

const props = defineProps({
  readOnly: { type: Boolean, default: false },  // SearchResultsView 嵌入时传 true
  initialKeyword: { type: String, default: '' },
})

const store = useVideoStore()
const router = useRouter()

const keyword = ref(props.initialKeyword || '')
const maxVideos = ref(10)
const expanded = ref(false)
const elapsedSec = ref(0)
let elapsedTimer = null

const status = computed(() => store.searchStatus)
const error = computed(() => store.searchError)

const isIdle = computed(() => !status.value || status.value.status === 'started')
const isQueued = computed(() => status.value?.status === 'queued')
const isRunning = computed(() => {
  const s = status.value?.status
  return s === 'searching' || s === 'crawling' || s === 'processing'
})
const isDone = computed(() => status.value?.status === 'done')
const isCancelled = computed(() => status.value?.status === 'cancelled')
const isError = computed(() => status.value?.status === 'error' || error.value)

const progressPct = computed(() => {
  if (!status.value?.total_steps) return 0
  return Math.round((status.value.step_index / status.value.total_steps) * 100)
})

const elapsedFmt = computed(() => {
  const m = Math.floor(elapsedSec.value / 60)
  const s = elapsedSec.value % 60
  if (m > 0) return `${m} 分 ${s} 秒`
  return `${s} 秒`
})

// 三阶段分组
const phases = [
  {
    name: '数据采集',
    icon: '📡',
    color: '#3b82f6',
    steps: [
      { key: 'search_crawl', label: '搜索 & 爬取弹幕', detail: 'B站关键词搜索 → MySQL入库 → 弹幕入Kafka' },
      { key: 'cleaner', label: '数据清洗', detail: 'Kafka → PySpark清洗去重 → HDFS Parquet' },
    ],
  },
  {
    name: '核心分析',
    icon: '🔬',
    color: '#8b5cf6',
    steps: [
      { key: 'word_freq', label: '词频统计', detail: 'jieba分词 + 词性过滤 → PG.word_freq' },
      { key: 'wordcloud', label: '词云生成', detail: '词频聚合 → JSONB → PG.wordcloud_data' },
      { key: 'keyword_extract', label: 'TF-IDF 关键词', detail: '自实现 TF-IDF → PG.video_keywords' },
      { key: 'textrank', label: 'TextRank 关键词', detail: '共现图 + PageRank → PG.video_keywords' },
      { key: 'danmaku_trend', label: '弹幕趋势', detail: '时间序列聚合 → PG.danmaku_trend' },
    ],
  },
  {
    name: '知识图谱',
    icon: '🕸️',
    color: '#10b981',
    steps: [
      { key: 'ner_sentiment', label: 'NER + 情感分析', detail: 'HanLP MTL实体识别 + 情感词典打分 → PG + CSV' },
      { key: 'cooccurrence', label: '实体共现', detail: '两两配对 + 聚合 → PG.entity_cooccurrence' },
      { key: 'neo4j', label: 'Neo4j 图谱装载', detail: 'Bolt MERGE 5类节点 + 5种关系 → 知识图谱' },
    ],
  },
]

// 展平所有步骤
const allSteps = computed(() => phases.flatMap(p => p.steps))

const activeStepIdx = computed(() => {
  if (!status.value) return -1
  if (status.value.status === 'queued') return -1
  if (status.value.status === 'searching') return 0
  if (status.value.status === 'crawling') return 0
  if (status.value.status === 'done') return allSteps.value.length
  if (status.value.status === 'error') return -1
  if (status.value.status === 'cancelled') return -1
  // processing: step_index 对应 cleaner=1 → 映射到 allSteps idx=1
  return status.value.step_index || 0
})

const currentPhaseIdx = computed(() => {
  const idx = activeStepIdx.value
  if (idx <= 1) return 0      // 数据采集
  if (idx <= 6) return 1      // 核心分析
  return 2                     // 知识图谱
})

function getStepState(stepGlobalIdx) {
  const active = activeStepIdx.value
  if (stepGlobalIdx < active) return 'done'
  if (stepGlobalIdx === active && isRunning.value) return 'active'
  return 'pending'
}

function getStepBg(stepGlobalIdx) {
  const s = getStepState(stepGlobalIdx)
  if (s === 'done') return 'rgb(34 197 94 / 0.12)'
  if (s === 'active') {
    // 用当前 phase 颜色
    const phase = phases[currentPhaseIdx.value]
    return `${phase.color}18`
  }
  return 'var(--bg-elevated)'
}

function getStepBorder(stepGlobalIdx) {
  const s = getStepState(stepGlobalIdx)
  if (s === 'done') return '1px solid rgb(34 197 94 / 0.3)'
  if (s === 'active') {
    const phase = phases[currentPhaseIdx.value]
    return `1px solid ${phase.color}40`
  }
  return '1px solid var(--border)'
}

// 计算每个 phase 的全局步骤偏移
const phaseOffsets = computed(() => {
  const offsets = []
  let acc = 0
  for (const p of phases) {
    offsets.push(acc)
    acc += p.steps.length
  }
  return offsets
})

function phaseStepsOffset(pi) {
  return phaseOffsets.value[pi] ?? 0
}

const statusText = computed(() => {
  const s = status.value
  if (!s) return ''
  switch (s.status) {
    case 'queued': return `📋 排队中：第 ${s.queue_position || '?'} 位`
    case 'searching': return '🔍 正在搜索 B 站视频…'
    case 'crawling': return '📥 正在爬取弹幕数据…'
    case 'processing': return '⚙️ 正在执行分析流水线…'
    case 'done': return '✅ 全部分析完成！'
    case 'cancelled': return '⛔ 任务已取消'
    case 'error': return '❌ 执行失败'
    default: return '⏳ 准备中…'
  }
})

const searchKeyword = computed(() => store.searchKeyword)

const statusSubtitle = computed(() => {
  const s = status.value
  if (!s) return ''
  switch (s.status) {
    case 'queued':
      return `等待 worker 取走（关键词「${searchKeyword.value || ''}」）`
    case 'done':
      return `关键词「${searchKeyword.value || ''}」：新增 ${s.videos_found?.length || 0} 个视频，${s.danmaku_total || 0} 条弹幕`
    case 'cancelled':
      return '任务已被取消'
    case 'error':
      return s.error || error.value || '未知错误'
    case 'processing':
      return `步骤 ${s.step_index}/${s.total_steps} · 已运行 ${elapsedFmt.value} · 预计还需 ${etaFmt.value}`
    case 'searching':
    case 'crawling':
      return `已运行 ${elapsedFmt.value}`
    default:
      return ''
  }
})

// ETA 显示格式化
const etaFmt = computed(() => {
  const sec = status.value?.eta_seconds
  if (!sec || sec <= 0) return ''
  if (sec < 60) return `${sec} 秒`
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return s > 0 ? `${m} 分 ${s} 秒` : `${m} 分`
})

function startElapsed() {
  elapsedSec.value = 0
  if (elapsedTimer) clearInterval(elapsedTimer)
  elapsedTimer = setInterval(() => { elapsedSec.value++ }, 1000)
}

function stopElapsed() {
  if (elapsedTimer) { clearInterval(elapsedTimer); elapsedTimer = null }
}

watch(isRunning, (v) => {
  if (v) startElapsed()
  else stopElapsed()
})

async function doSearch() {
  const kw = keyword.value.trim()
  if (!kw) return
  expanded.value = true
  await store.startSearch(kw, maxVideos.value)
}

async function doCancel() {
  // 真正向后端发取消请求(terminate 子进程或从队列移除)
  await store.cancelSearch()
  stopElapsed()
  elapsedSec.value = 0
}

function goToResults() {
  if (store.searchTaskId) {
    router.push(`/search/results/${store.searchTaskId}`)
  }
}

// ---- 日志面板 ----
const showLogs = ref(false)
const logsContainerRef = ref(null)
const logs = computed(() => store.searchStatus?.logs || [])
const hasLogs = computed(() => logs.value.length > 0)

// 切换面板时自动滚到底
watch([showLogs, logs], () => {
  if (showLogs.value && logsContainerRef.value) {
    nextTick(() => {
      const el = logsContainerRef.value
      if (el) el.scrollTop = el.scrollHeight
    })
  }
})

// 日志行着色
function logLineClass(line) {
  if (!line) return ''
  if (/\bERROR\b|\bFATAL\b|Traceback|Exception/.test(line)) return 'log-error'
  if (/\bWARN(ING)?\b/.test(line)) return 'log-warn'
  if (/\bSUCCESS\b|✓|✅/.test(line)) return 'log-success'
  return 'log-info'
}

// 每步耗时显示
function stepDurationLabel(stepKey) {
  const dur = status.value?.step_durations?.[stepKey]
  if (dur == null) return ''
  if (dur < 60) return `${Math.round(dur)} 秒`
  const m = Math.floor(dur / 60)
  const s = Math.round(dur % 60)
  return s > 0 ? `${m} 分 ${s} 秒` : `${m} 分`
}

onUnmounted(() => {
  if (!props.readOnly) {
    store.stopPolling()
  }
  stopElapsed()
})
</script>

<template>
  <div class="search-panel" :class="{ expanded: expanded || isRunning || isDone || isError || isQueued, done: isDone, readOnly }">
    <!-- 搜索栏（readOnly 时隐藏） -->
    <div v-if="!readOnly" class="search-bar">
      <div class="search-input-wrap">
        <svg class="search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="11" cy="11" r="8" />
          <path d="M21 21l-4.35-4.35" />
        </svg>
        <input
          v-model="keyword"
          type="text"
          class="search-input"
          placeholder="输入关键词搜索 B 站视频（如：深度学习、Python教程…）"
          :disabled="isRunning || isQueued"
          @keyup.enter="doSearch"
        />
      </div>
      <div class="search-opts">
        <label class="max-label">
          最多
          <select v-model.number="maxVideos" :disabled="isRunning || isQueued" class="max-select">
            <option :value="3">3</option>
            <option :value="5">5</option>
            <option :value="10">10</option>
            <option :value="20">20</option>
          </select>
          个
        </label>
      </div>
      <button
        class="search-btn"
        :disabled="!keyword.trim() || isRunning || isQueued"
        @click="doSearch"
      >
        <span v-if="!isRunning && !isQueued">🚀 搜索并爬取</span>
        <span v-else class="spinner-text">
          <span class="mini-spinner" />
          {{ isQueued ? '排队中…' : '执行中…' }}
        </span>
      </button>
      <button
        v-if="isRunning || isQueued"
        class="cancel-btn"
        @click="doCancel"
      >
        {{ isQueued ? '从队列移除' : '取消' }}
      </button>
    </div>

    <!-- 进度面板（始终显示，只要有状态） -->
    <div v-if="status" class="progress-panel">
      <!-- 顶部状态卡片 -->
      <div class="status-card" :class="{ done: isDone, error: isError, running: isRunning, queued: isQueued, cancelled: isCancelled }">
        <div class="status-card-left">
          <div class="status-title">{{ statusText }}</div>
          <div class="status-sub">{{ statusSubtitle }}</div>
        </div>
        <div v-if="isRunning" class="status-card-right">
          <div class="elapsed-ring">
            <svg viewBox="0 0 48 48" class="ring-svg">
              <circle cx="24" cy="24" r="20" fill="none" stroke="var(--border)" stroke-width="3" />
              <circle
                cx="24" cy="24" r="20"
                fill="none"
                stroke="var(--primary)"
                stroke-width="3"
                stroke-linecap="round"
                :stroke-dasharray="126"
                :stroke-dashoffset="126 - (126 * progressPct / 100)"
                transform="rotate(-90 24 24)"
                class="ring-progress"
              />
            </svg>
            <div class="ring-text">{{ progressPct }}%</div>
          </div>
        </div>
        <div v-if="isDone" class="status-card-right">
          <div class="done-icon-wrap">
            <svg viewBox="0 0 48 48" fill="none">
              <circle cx="24" cy="24" r="22" fill="rgb(34 197 94 / 0.15)" stroke="var(--success)" stroke-width="3" />
              <path d="M14 24l7 7 13-13" stroke="var(--success)" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
          </div>
        </div>
        <div v-if="isQueued" class="status-card-right">
          <div class="queue-chip">第 {{ status.queue_position || '?' }} 位</div>
        </div>
      </div>

      <!-- 进度条 -->
      <div v-if="isRunning || isDone" class="progress-bar-wrap">
        <div class="progress-bar" :style="{ width: progressPct + '%' }">
          <div class="progress-glow" />
        </div>
      </div>

      <!-- 三阶段可视化流水线 -->
      <div v-if="isRunning || isDone" class="pipeline">
        <div
          v-for="(phase, pi) in phases"
          :key="pi"
          class="phase-block"
          :class="{ active: pi === currentPhaseIdx && isRunning, done: pi < currentPhaseIdx || isDone }"
        >
          <!-- 阶段头 -->
          <div class="phase-header" :style="pi <= currentPhaseIdx || isDone ? { color: phase.color } : {}">
            <span class="phase-icon">{{ phase.icon }}</span>
            <span class="phase-name">{{ phase.name }}</span>
            <span v-if="pi < currentPhaseIdx || isDone" class="phase-check">✅</span>
            <span v-else-if="pi === currentPhaseIdx && isRunning" class="phase-spinner">
              <span class="dot-bounce" :style="{ background: phase.color }" />
            </span>
          </div>

          <!-- 阶段步骤列表 -->
          <div class="phase-steps">
            <div
              v-for="(step, si) in phase.steps"
              :key="si"
              class="step-item"
              :class="getStepState(phaseStepsOffset(pi) + si)"
              :style="{
                background: getStepBg(phaseStepsOffset(pi) + si),
                border: getStepBorder(phaseStepsOffset(pi) + si),
              }"
            >
              <!-- 步骤左侧指示器 -->
              <div class="step-indicator">
                <div
                  v-if="getStepState(phaseStepsOffset(pi) + si) === 'done'"
                  class="step-checkmark"
                >✓</div>
                <div
                  v-else-if="getStepState(phaseStepsOffset(pi) + si) === 'active'"
                  class="step-pulse"
                  :style="{ boxShadow: `0 0 0 4px ${phase.color}30, 0 0 12px ${phase.color}60` }"
                >
                  <div class="step-pulse-inner" :style="{ background: phase.color }" />
                </div>
                <div v-else class="step-empty" />
              </div>

              <!-- 步骤内容 -->
              <div class="step-body">
                <div class="step-label-row">
                  <span class="step-label">{{ step.label }}</span>
                  <span
                    v-if="getStepState(phaseStepsOffset(pi) + si) === 'done' && stepDurationLabel(step.key)"
                    class="step-duration"
                  >⏱ {{ stepDurationLabel(step.key) }}</span>
                </div>
                <div class="step-detail">{{ step.detail }}</div>
              </div>

              <!-- 步骤状态 -->
              <div class="step-status-icon">
                <span v-if="getStepState(phaseStepsOffset(pi) + si) === 'done'">✅</span>
                <span
                  v-else-if="getStepState(phaseStepsOffset(pi) + si) === 'active'"
                  class="active-dot"
                  :style="{ background: phase.color }"
                />
                <span v-else class="pending-dot" />
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 实时日志面板（可展开） -->
      <div v-if="hasLogs || isRunning" class="log-section">
        <button
          class="log-toggle"
          :class="{ active: showLogs }"
          @click="showLogs = !showLogs"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
          </svg>
          {{ showLogs ? '隐藏实时日志' : '查看实时日志' }}
          <span v-if="hasLogs" class="log-count">{{ logs.length }}</span>
        </button>
        <div v-if="showLogs" ref="logsContainerRef" class="log-panel">
          <div v-if="!logs.length" class="log-empty">暂无日志…</div>
          <div
            v-for="(line, idx) in logs"
            :key="idx"
            class="log-line"
            :class="logLineClass(line)"
          >{{ line }}</div>
        </div>
      </div>

      <!-- 完成后的操作按钮 -->
      <div v-if="isDone && status.videos_found?.length" class="done-actions">
        <button class="result-btn" @click="goToResults">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M5 12h14M12 5l7 7-7 7" />
          </svg>
          查看新增视频
        </button>
      </div>

      <!-- 错误操作 -->
      <div v-if="isError" class="error-actions">
        <button v-if="!readOnly" class="retry-btn" @click="doSearch">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M1 4v6h6M23 20v-6h-6" />
            <path d="M20.49 9A9 9 0 0 0 5.64 5.64L1 10m22 4l-4.64 4.36A9 9 0 0 1 3.51 15" />
          </svg>
          重试
        </button>
        <button v-if="!readOnly" class="dismiss-btn" @click="doCancel">关闭</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.search-panel {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
  padding: 1rem 1.25rem;
  transition: all 400ms ease;
}
.search-panel.expanded {
  border-color: var(--primary);
  box-shadow: 0 0 0 2px rgb(59 130 246 / 0.08), 0 8px 32px rgb(0 0 0 / 0.08);
}
.search-panel.done {
  border-color: var(--success);
  box-shadow: 0 0 0 2px rgb(34 197 94 / 0.1), 0 8px 32px rgb(0 0 0 / 0.08);
}

/* ---- 搜索栏 ---- */
.search-bar {
  display: flex;
  align-items: center;
  gap: 0.75rem;
}
.search-input-wrap {
  flex: 1;
  display: flex;
  align-items: center;
  background: var(--bg-elevated);
  border: 1px solid var(--border-light);
  border-radius: var(--r-md);
  padding: 0 0.75rem;
  transition: border-color 200ms;
}
.search-input-wrap:focus-within {
  border-color: var(--primary);
}
.search-icon {
  width: 18px;
  height: 18px;
  color: var(--text-muted);
  flex-shrink: 0;
}
.search-input {
  flex: 1;
  background: transparent;
  border: none;
  outline: none;
  padding: 0.625rem 0.5rem;
  font-size: 0.95rem;
  color: var(--text-primary);
  font-family: var(--font-sans);
}
.search-input::placeholder { color: var(--text-muted); }
.search-input:disabled { opacity: 0.5; }

.search-opts {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  font-size: 0.85rem;
  color: var(--text-secondary);
  white-space: nowrap;
}
.max-select {
  background: var(--bg-elevated);
  color: var(--text-primary);
  border: 1px solid var(--border-light);
  border-radius: var(--r-sm);
  padding: 0.25rem 0.375rem;
  font-size: 0.85rem;
  font-family: var(--font-mono);
  cursor: pointer;
}

.search-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  padding: 0.625rem 1.25rem;
  background: var(--primary);
  color: white;
  border: none;
  border-radius: var(--r-md);
  font-size: 0.9rem;
  font-weight: 600;
  font-family: var(--font-sans);
  cursor: pointer;
  transition: all 200ms;
  white-space: nowrap;
}
.search-btn:hover:not(:disabled) {
  filter: brightness(1.1);
  box-shadow: 0 4px 16px rgb(59 130 246 / 0.3);
  transform: translateY(-1px);
}
.search-btn:disabled { opacity: 0.5; cursor: not-allowed; transform: none; }

.cancel-btn {
  padding: 0.625rem 1rem;
  background: transparent;
  color: var(--text-secondary);
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  font-size: 0.85rem;
  font-family: var(--font-sans);
  cursor: pointer;
  transition: all 200ms;
  white-space: nowrap;
}
.cancel-btn:hover { color: var(--danger); border-color: var(--danger); }

/* ---- 进度面板 ---- */
.progress-panel {
  margin-top: 1.25rem;
  padding-top: 1.25rem;
  border-top: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 1.25rem;
  animation: slideDown 350ms ease;
}
@keyframes slideDown {
  from { opacity: 0; transform: translateY(-12px); }
  to { opacity: 1; transform: translateY(0); }
}

/* ---- 状态卡片 ---- */
.status-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 1rem 1.25rem;
  background: var(--bg-elevated);
  border: 1px solid var(--border-light);
  border-radius: var(--r-lg);
  transition: all 400ms ease;
}
.status-card.running {
  background: rgb(59 130 246 / 0.04);
  border-color: rgb(59 130 246 / 0.2);
}
.status-card.done {
  background: rgb(34 197 94 / 0.04);
  border-color: rgb(34 197 94 / 0.2);
}
.status-card.error {
  background: rgb(239 68 68 / 0.04);
  border-color: rgb(239 68 68 / 0.2);
}
.status-card-left { flex: 1; }
.status-title {
  font-size: 1.05rem;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 0.25rem;
}
.status-sub {
  font-size: 0.82rem;
  color: var(--text-secondary);
  line-height: 1.4;
}

/* 环形进度 */
.status-card-right { flex-shrink: 0; }
.elapsed-ring {
  position: relative;
  width: 48px;
  height: 48px;
}
.ring-svg {
  width: 48px;
  height: 48px;
}
.ring-progress { transition: stroke-dashoffset 600ms ease; }
.ring-text {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 0.7rem;
  font-weight: 700;
  font-family: var(--font-mono);
  color: var(--primary);
}
.done-icon-wrap {
  width: 48px;
  height: 48px;
}
.done-icon-wrap svg {
  width: 48px;
  height: 48px;
  animation: popIn 400ms cubic-bezier(0.34, 1.56, 0.64, 1);
}
@keyframes popIn {
  from { transform: scale(0); opacity: 0; }
  to { transform: scale(1); opacity: 1; }
}

/* ---- 队列中 chip ---- */
.queue-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.5rem 1rem;
  background: rgb(234 179 8 / 0.12);
  color: rgb(234 179 8);
  border: 1px solid rgb(234 179 8 / 0.3);
  border-radius: var(--r-pill);
  font-weight: 600;
  font-size: 0.95rem;
  font-family: var(--font-mono);
  animation: pulse 1.5s ease-in-out infinite;
}

/* ---- 状态卡片变体 ---- */
.status-card.queued {
  background: linear-gradient(135deg, rgb(234 179 8 / 0.04), transparent);
  border-color: rgb(234 179 8 / 0.3);
}
.status-card.cancelled {
  background: linear-gradient(135deg, rgb(107 114 128 / 0.06), transparent);
  border-color: rgb(107 114 128 / 0.3);
  opacity: 0.7;
}
.status-card.readOnly-only {
  border-radius: var(--r-md);
}

/* ---- 进度条 ---- */
.progress-bar-wrap {
  height: 8px;
  background: var(--bg-elevated);
  border-radius: 4px;
  overflow: hidden;
}
.progress-bar {
  position: relative;
  height: 100%;
  background: linear-gradient(90deg, #3b82f6, #8b5cf6, #10b981);
  background-size: 200% 100%;
  border-radius: 4px;
  transition: width 800ms cubic-bezier(0.4, 0, 0.2, 1);
  animation: gradientShift 2s ease infinite;
}
.progress-glow {
  position: absolute;
  right: 0;
  top: 0;
  bottom: 0;
  width: 20px;
  background: linear-gradient(90deg, transparent, rgb(255 255 255 / 0.3));
  border-radius: 0 4px 4px 0;
}
@keyframes gradientShift {
  0%, 100% { background-position: 0% 50%; }
  50% { background-position: 100% 50%; }
}

/* ---- 三阶段流水线 ---- */
.pipeline {
  display: flex;
  gap: 1rem;
}
.phase-block {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  padding: 0.875rem;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
  transition: all 400ms ease;
  opacity: 0.55;
}
.phase-block.active {
  opacity: 1;
  border-color: rgb(59 130 246 / 0.3);
  box-shadow: 0 0 0 1px rgb(59 130 246 / 0.08);
}
.phase-block.done {
  opacity: 1;
  border-color: rgb(34 197 94 / 0.2);
}

/* 阶段头 */
.phase-header {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--text-muted);
  transition: color 400ms;
}
.phase-icon { font-size: 1rem; }
.phase-name { flex: 1; }
.phase-check { font-size: 0.7rem; }

/* 阶段旋转指示 */
.phase-spinner {
  display: flex;
  align-items: center;
}
.dot-bounce {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  animation: bounce 1s ease infinite;
}
@keyframes bounce {
  0%, 100% { opacity: 0.4; transform: scale(0.8); }
  50% { opacity: 1; transform: scale(1.3); }
}

/* ---- 步骤列表 ---- */
.phase-steps {
  display: flex;
  flex-direction: column;
  gap: 0.375rem;
}
.step-item {
  display: flex;
  align-items: flex-start;
  gap: 0.625rem;
  padding: 0.5rem 0.625rem;
  border-radius: var(--r-md);
  transition: all 500ms ease;
}

/* 步骤左侧指示器 */
.step-indicator {
  flex-shrink: 0;
  width: 20px;
  height: 20px;
  display: flex;
  align-items: center;
  justify-content: center;
}
.step-checkmark {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--success);
  color: white;
  font-size: 0.6rem;
  display: flex;
  align-items: center;
  justify-content: center;
  animation: popIn 300ms cubic-bezier(0.34, 1.56, 0.64, 1);
}
.step-pulse {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  animation: pulseRing 1.5s ease infinite;
}
.step-pulse-inner {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
@keyframes pulseRing {
  0%, 100% { transform: scale(1); }
  50% { transform: scale(1.15); }
}
.step-empty {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  border: 2px solid var(--border);
}

/* 步骤内容 */
.step-body {
  flex: 1;
  min-width: 0;
}
.step-label {
  font-size: 0.78rem;
  font-weight: 500;
  color: var(--text-primary);
  line-height: 1.3;
}
.step-item.pending .step-label {
  color: var(--text-muted);
}
.step-detail {
  font-size: 0.68rem;
  color: var(--text-muted);
  margin-top: 0.1rem;
  line-height: 1.35;
  display: none;
}
.step-item.active .step-detail {
  display: block;
  color: var(--text-secondary);
}

/* 步骤状态图标 */
.step-status-icon {
  flex-shrink: 0;
  font-size: 0.65rem;
  padding-top: 1px;
}
.active-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  animation: glow 1.2s ease infinite;
}
@keyframes glow {
  0%, 100% { opacity: 0.5; }
  50% { opacity: 1; }
}
.pending-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--border);
}

/* ---- 完成/错误操作 ---- */
.done-actions {
  display: flex;
  gap: 0.75rem;
  justify-content: center;
}
.result-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.7rem 1.5rem;
  background: var(--success);
  color: white;
  border: none;
  border-radius: var(--r-md);
  font-size: 0.9rem;
  font-weight: 600;
  font-family: var(--font-sans);
  cursor: pointer;
  transition: all 200ms;
}
.result-btn svg { width: 18px; height: 18px; }
.result-btn:hover { filter: brightness(1.1); transform: translateY(-1px); box-shadow: 0 4px 16px rgb(34 197 94 / 0.3); }

.error-actions {
  display: flex;
  gap: 0.75rem;
  justify-content: center;
}
.retry-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.7rem 1.5rem;
  background: var(--primary);
  color: white;
  border: none;
  border-radius: var(--r-md);
  font-size: 0.9rem;
  font-weight: 600;
  font-family: var(--font-sans);
  cursor: pointer;
  transition: all 200ms;
}
.retry-btn svg { width: 16px; height: 16px; }
.retry-btn:hover { filter: brightness(1.1); }

.dismiss-btn {
  padding: 0.7rem 1.25rem;
  background: transparent;
  color: var(--text-secondary);
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  font-size: 0.85rem;
  font-family: var(--font-sans);
  cursor: pointer;
  transition: all 200ms;
}
.dismiss-btn:hover { color: var(--text-primary); border-color: var(--border-light); }

/* 微型旋转器 */
.mini-spinner {
  display: inline-block;
  width: 14px;
  height: 14px;
  border: 2px solid rgb(255 255 255 / 0.3);
  border-top-color: white;
  border-radius: 50%;
  animation: spin 600ms linear infinite;
  vertical-align: middle;
  margin-right: 0.25rem;
}
.spinner-text { display: inline-flex; align-items: center; }
@keyframes spin { to { transform: rotate(360deg); } }

/* ---- 响应式 ---- */
@media (max-width: 768px) {
  .search-bar { flex-wrap: wrap; }
  .search-btn { order: 3; width: 100%; }
  .pipeline { flex-direction: column; }
  .phase-steps { gap: 0.25rem; }
  .step-detail { display: none !important; }
  .status-card { flex-direction: column; align-items: flex-start; }
  .status-card-right { align-self: flex-end; }
}

/* ---- 步骤耗时 ---- */
.step-label-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}
.step-duration {
  font-family: var(--font-mono);
  font-size: 0.7rem;
  padding: 0.1rem 0.4rem;
  background: rgb(34 197 94 / 0.1);
  color: rgb(22 163 74);
  border-radius: var(--r-pill);
  white-space: nowrap;
}

/* ---- 实时日志面板 ---- */
.log-section {
  margin-top: 0.5rem;
}
.log-toggle {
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
.log-toggle:hover {
  border-color: var(--primary);
  color: var(--primary);
}
.log-toggle.active {
  background: var(--primary-soft);
  border-color: var(--primary);
  color: var(--primary-dark);
}
.log-toggle svg { width: 14px; height: 14px; }
.log-count {
  font-family: var(--font-mono);
  font-size: 0.7rem;
  padding: 0.1rem 0.4rem;
  background: var(--bg-elevated);
  border-radius: var(--r-pill);
  color: var(--text-muted);
}
.log-panel {
  margin-top: 0.5rem;
  max-height: 300px;
  overflow-y: auto;
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: var(--r-md);
  padding: 0.5rem 0.75rem;
  font-family: var(--font-mono);
  font-size: 0.75rem;
  line-height: 1.5;
  scroll-behavior: smooth;
}
.log-empty {
  color: #6b7280;
  text-align: center;
  padding: 1rem 0;
}
.log-line {
  white-space: pre-wrap;
  word-break: break-all;
  padding: 0.05rem 0;
  color: #c9d1d9;
}
.log-line.log-error   { color: #f85149; }
.log-line.log-warn    { color: #d29922; }
.log-line.log-success { color: #3fb950; }
.log-line.log-info    { color: #c9d1d9; }
</style>
