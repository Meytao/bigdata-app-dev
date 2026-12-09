<script setup>
import { onMounted, ref, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useVideoStore } from '../stores/videos'
import WordCloudChart from '../components/WordCloudChart.vue'
import TopBarChart from '../components/TopBarChart.vue'
import TrendChart from '../components/TrendChart.vue'
import TopicBarChart from '../components/TopicBarChart.vue'

const route = useRoute()
const router = useRouter()
const store = useVideoStore()

const videoId = computed(() => Number(route.params.id))

const loadAll = async () => {
  await Promise.all([
    store.fetchDetail(videoId.value),
    store.fetchTrend([videoId.value], 'hour'),
  ])
}

onMounted(loadAll)
// 兜底:即便 router-view 复用同组件,params 变化时也重拉
watch(videoId, loadAll)

const goBack = () => {
  // 从 query 里读来时分页,原样带回列表,保证返回后仍是当时那一页
  const { from_page, from_sort } = route.query
  const query = {}
  if (from_page) query.page = from_page
  if (from_sort) query.sort = from_sort
  router.push({ path: '/', query })
}

const summary = computed(() => store.stats?.summary || {})
const wordcloud = computed(() => store.stats?.wordcloud || [])
const wordFreq = computed(() => store.stats?.word_freq || [])
const trendSeries = computed(() => store.trend?.series || [])

// 主题词: 视频 / 分类 / 全局 三层 tab
const topicScope = ref('video')  // 默认显示本视频
const topicsByScope = computed(() => store.topicsByScope || { video: [], category: [], global: [] })
const topics = computed(() => topicsByScope.value[topicScope.value] || [])
const currentScopeLabel = computed(() => {
  const m = { video: '本视频', category: '所属分类', global: '全站' }
  return m[topicScope.value] || ''
})

// 关键词:TF-IDF / TextRank 双 tab
const kwMethod = ref('tfidf')
const keywords = computed(() => store.keywords?.[kwMethod.value] || [])
</script>

<template>
  <div class="detail-view">
    <header class="detail-header">
      <button class="btn back-btn" @click="goBack">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M19 12H5M12 19l-7-7 7-7" />
        </svg>
        返回列表
      </button>
      <div class="title-row">
        <h1 class="video-title">
          <span class="id-tag mono">v{{ videoId }}</span>
          {{ summary.title || '加载中…' }}
        </h1>
        <div class="header-stats mono" v-if="summary.title">
          <div class="hs">
            <span class="hs-label">总弹幕</span>
            <span class="hs-val metric">{{ summary.total_danmaku?.toLocaleString() }}</span>
          </div>
          <div class="hs">
            <span class="hs-label">去重词</span>
            <span class="hs-val metric">{{ summary.unique_words?.toLocaleString() }}</span>
          </div>
          <div class="hs">
            <span class="hs-label">总 token</span>
            <span class="hs-val metric">{{ summary.total_tokens?.toLocaleString() }}</span>
          </div>
        </div>
      </div>
    </header>

    <div v-if="store.loading" class="loading">加载中…</div>

    <div v-else class="dashboard">
      <!-- Row 1: 词云 + 高频词条 -->
      <section class="panel">
        <div class="panel-header">
          <h2>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <circle cx="12" cy="12" r="3" />
              <circle cx="5" cy="6" r="1.5" />
              <circle cx="19" cy="6" r="1.5" />
              <circle cx="5" cy="18" r="1.5" />
              <circle cx="19" cy="18" r="1.5" />
            </svg>
            词云
          </h2>
          <span class="tag tag-primary">{{ wordcloud.length }} 词</span>
        </div>
        <div v-if="wordcloud.length === 0" class="empty-block">该视频暂无词云数据</div>
        <WordCloudChart v-else :data="wordcloud" height="480px" />
      </section>

      <section class="panel">
        <div class="panel-header">
          <h2>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M3 3h18v4H3zM3 10h18v4H3zM3 17h18v4H3z" />
            </svg>
            高频词 Top {{ Math.min(20, wordFreq.length) }}
          </h2>
          <span class="tag tag-success">jieba</span>
        </div>
        <div v-if="wordFreq.length === 0" class="empty-block">暂无词频数据</div>
        <TopBarChart v-else :data="wordFreq" :topN="20" height="480px" />
      </section>

      <!-- Row 2: 弹幕趋势（全宽，更大空间） -->
      <section class="panel panel-wide">
        <div class="panel-header">
          <h2>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M3 3v18h18" />
              <path d="M7 14l4-4 4 4 5-5" />
            </svg>
            弹幕时序趋势
          </h2>
          <div class="panel-tags">
            <span class="tag tag-cta">按小时</span>
            <span v-if="trendSeries[0]?.points.length" class="tag">
              {{ trendSeries[0].points.length }} 个桶
            </span>
            <span v-if="trendSeries[0]?.points.length" class="tag">
              峰值 {{ Math.max(...trendSeries[0].points.map((p) => p.cnt)).toLocaleString() }}
            </span>
          </div>
        </div>
        <div v-if="trendSeries.length === 0 || !trendSeries[0].points.length" class="empty-block">暂无趋势数据</div>
        <TrendChart
          v-else
          :series="trendSeries"
          :title-map="{ [videoId]: summary.title }"
          granularity="hour"
          height="460px"
        />
      </section>

      <!-- Row 3: 主题词（全宽） -->
      <section class="panel panel-wide">
        <div class="panel-header">
          <h2>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 3v9l5 5" />
            </svg>
            主题词分布
          </h2>
          <div class="kw-tabs">
            <button
              class="kw-tab"
              :class="{ active: topicScope === 'video' }"
              @click="topicScope = 'video'"
              :title="topicsByScope.video.length + ' 个主题'"
            >本视频 ({{ topicsByScope.video.length }})</button>
            <button
              class="kw-tab"
              :class="{ active: topicScope === 'category' }"
              @click="topicScope = 'category'"
              :title="topicsByScope.category.length + ' 个主题'"
            >所属分类 ({{ topicsByScope.category.length }})</button>
            <button
              class="kw-tab"
              :class="{ active: topicScope === 'global' }"
              @click="topicScope = 'global'"
              :title="topicsByScope.global.length + ' 个主题'"
            >全站 ({{ topicsByScope.global.length }})</button>
          </div>
          <span class="tag">
            Spark MLlib · {{ currentScopeLabel }} · {{ topics.length }} 主题
          </span>
        </div>
        <div v-if="topics.length === 0" class="empty-block">暂无主题数据</div>
        <div v-else class="topic-grid">
          <div v-for="t in topics" :key="t.topic_id" class="topic-card">
            <div class="topic-id mono">主题 {{ t.topic_id }}</div>
            <div class="topic-words">
              <span
                v-for="(w, i) in t.words.slice(0, 6)"
                :key="w"
                class="tag"
                :style="{ fontSize: (0.85 + (1 - i / 6) * 0.5) + 'rem' }"
              >
                {{ w }}
              </span>
            </div>
          </div>
        </div>
      </section>

      <!-- Row 4: 关键词(TF-IDF / TextRank) -->
      <section class="panel panel-wide">
        <div class="panel-header">
          <h2>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M21 21l-4.35-4.35" />
              <circle cx="11" cy="11" r="7" />
            </svg>
            关键词提取
          </h2>
          <div class="kw-tabs">
            <button
              class="kw-tab"
              :class="{ active: kwMethod === 'tfidf' }"
              @click="kwMethod = 'tfidf'"
            >TF-IDF</button>
            <button
              class="kw-tab"
              :class="{ active: kwMethod === 'textrank' }"
              @click="kwMethod = 'textrank'"
            >TextRank</button>
          </div>
          <span class="tag">
            {{ kwMethod === 'tfidf' ? 'tf * log(N/df)' : 'NetworkX PageRank' }}
            · {{ keywords.length }} 词
          </span>
        </div>
        <div v-if="keywords.length === 0" class="empty-block">暂无关键词数据</div>
        <div v-else class="kw-grid">
          <div
            v-for="k in keywords"
            :key="k.word"
            class="kw-pill"
            :style="{ fontSize: (0.85 + (1 - k.rank / keywords.length) * 0.55) + 'rem' }"
            :title="`rank ${k.rank} · score ${k.score.toFixed(3)}`"
          >
            <span class="kw-rank mono">#{{ k.rank }}</span>
            <span class="kw-word">{{ k.word }}</span>
            <span class="kw-score mono">{{ k.score.toFixed(2) }}</span>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.detail-view { display: flex; flex-direction: column; gap: 1.75rem; }
.back-btn { padding: 0.5rem 0.875rem; font-size: 0.9rem; }
.back-btn svg { width: 18px; height: 18px; }
.detail-header { display: flex; flex-direction: column; gap: 1.25rem; }
.title-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 2rem;
}
.video-title {
  font-size: 1.75rem;
  line-height: 1.35;
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
  flex: 1;
}
.id-tag {
  font-size: 0.8rem;
  padding: 0.2rem 0.6rem;
  background: var(--bg-elevated);
  color: var(--text-muted);
  border-radius: var(--r-sm);
  border: 1px solid var(--border-light);
}
.header-stats { display: flex; gap: 2rem; }
.hs { display: flex; flex-direction: column; align-items: flex-end; gap: 0.25rem; }
.hs-label { font-size: 0.75rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.1em; }
.hs-val { font-size: 1.5rem; }
.dashboard {
  display: grid;
  grid-template-columns: 1.2fr 1fr;
  gap: 1.5rem;
}
.panel {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: var(--r-lg);
  padding: 1.5rem;
  display: flex;
  flex-direction: column;
  gap: 1.25rem;
  box-shadow: var(--shadow-sm);
}
.panel-wide {
  grid-column: 1 / -1;
}
.panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-bottom: 1rem;
  border-bottom: 1px solid var(--border);
  flex-wrap: wrap;
  gap: 0.5rem;
}
.panel-header h2 {
  display: flex;
  align-items: center;
  gap: 0.625rem;
  font-size: 1.2rem;
}
.panel-header svg { width: 22px; height: 22px; color: var(--primary); }
[data-theme='dark'] .panel-header svg { color: var(--primary-light); }
.panel-tags { display: flex; gap: 0.5rem; flex-wrap: wrap; }
.empty-block {
  padding: 3rem 0;
  text-align: center;
  color: var(--text-muted);
  font-size: 0.95rem;
}
.topic-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 0.875rem;
}
.topic-card {
  padding: 1rem;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  display: flex;
  flex-direction: column;
  gap: 0.625rem;
  transition: all 200ms;
}
.topic-card:hover {
  border-color: var(--primary);
  background: var(--bg-card-hover);
  transform: translateY(-2px);
  box-shadow: var(--shadow-sm);
}
.topic-id {
  font-size: 0.85rem;
  color: var(--cta);
  font-weight: 600;
}
[data-theme='dark'] .topic-id { color: var(--cta-hover); }
.topic-words { display: flex; flex-wrap: wrap; gap: 0.4rem; }
.loading { text-align: center; padding: 5rem 0; color: var(--text-muted); font-size: 1.05rem; }
@media (max-width: 1024px) {
  .dashboard { grid-template-columns: 1fr; }
  .panel-wide { grid-column: auto; }
  .title-row { flex-direction: column; align-items: flex-start; }
  .header-stats { gap: 1.5rem; }
}

/* 关键词面板 (Row 4) */
.kw-tabs { display: flex; gap: 0.375rem; }
.kw-tab {
  padding: 0.375rem 0.875rem;
  border-radius: var(--r-pill);
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  color: var(--text-secondary);
  font-size: 0.8rem;
  cursor: pointer;
  transition: all var(--t-base);
}
.kw-tab:hover { color: var(--text-primary); }
.kw-tab.active {
  background: var(--primary-soft);
  color: var(--primary-dark);
  border-color: var(--primary);
}
.kw-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem 0.75rem;
  align-items: baseline;
}
.kw-pill {
  display: inline-flex;
  align-items: baseline;
  gap: 0.4rem;
  padding: 0.4rem 0.75rem;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--r-pill);
  color: var(--text-primary);
  font-weight: 500;
  transition: transform var(--t-base), box-shadow var(--t-base);
}
.kw-pill:hover {
  transform: translateY(-1px);
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.06);
  border-color: var(--primary);
}
.kw-rank {
  color: var(--cta);
  font-size: 0.75em;
  font-weight: 700;
}
.kw-word { color: var(--text-primary); }
.kw-score {
  color: var(--text-muted);
  font-size: 0.7em;
}
</style>
