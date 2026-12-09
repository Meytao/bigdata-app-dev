import { defineStore } from 'pinia'
import { api } from '../api/client'

export const useVideoStore = defineStore('videos', {
  state: () => ({
    videos: [],
    total: 0,
    loading: false,
    error: null,
    selected: null,            // 当前详情 video
    stats: null,               // { word_freq, wordcloud, summary }
    topics: null,              // { topics: [] }
    trend: null,               // { series, granularity }

    // 分类相关（新增）
    categories: [],            // CategoryInfo[]
    categoryVideos: [],        // 当前选中分类的视频
    categoryTrend: null,       // 当前选中分类的 TrendResponse
    categoryName: null,        // 当前选中分类名
    categoryLoading: false,
    // 关键词（新增）
    keywords: null,            // { tfidf: [...], textrank: [...] }

    // 搜索爬取任务（队列模式）
    searchTaskId: null,
    searchKeyword: null,       // 当前搜索关键词
    searchStatus: null,        // { task_id, status, step, step_index, total_steps, queue_position, logs, ... }
    searchError: null,
    newVideoIds: [],           // 本次搜索新增的视频 ID，用于高亮
    pollTimer: null,
    searchHistory: [],         // [{ taskId, keyword, status, createdAt, nVideos, nDanmaku }]

    // 视图 cache 失效时间戳(初始 0;搜索 done 后设 Date.now())
    videoListInvalidatedAt: 0,
    categoriesInvalidatedAt: 0,
    knowledgeGraphInvalidatedAt: 0,
    trendInvalidatedAt: 0,

    // 各视图最后 fetch 时间(用于 stale 判断)
    videoListLastFetchedAt: 0,
    categoriesLastFetchedAt: 0,
    knowledgeGraphLastFetchedAt: 0,
    trendLastFetchedAt: 0,
  }),

  actions: {
    async fetchVideos(params = {}) {
      this.loading = true
      this.error = null
      try {
        const data = await api.listVideos(params)
        this.videos = data.items
        this.total = data.total
      } catch (e) {
        this.error = e.message
      } finally {
        this.loading = false
      }
    },

    async fetchDetail(videoId) {
      this.loading = true
      this.error = null
      try {
        const [stats, topicsVideo, topicsCategory, topicsGlobal, kwTfidf, kwTextrank] =
          await Promise.all([
            api.getStats(videoId, 30),
            api.getTopics(videoId, { scope: 'video' }),
            api.getTopics(videoId, { scope: 'category' }),
            api.getTopics(videoId, { scope: 'global' }),
            api.getKeywords(videoId, 'tfidf', 20).catch(() => ({ items: [] })),
            api.getKeywords(videoId, 'textrank', 20).catch(() => ({ items: [] })),
          ])
        this.stats = stats
        this.topicsByScope = {
          video: topicsVideo?.topics || [],
          category: topicsCategory?.topics || [],
          global: topicsGlobal?.topics || [],
        }
        // 兼容老代码
        this.topics = { topics: topicsVideo?.topics || [] }
        this.keywords = { tfidf: kwTfidf.items || [], textrank: kwTextrank.items || [] }
      } catch (e) {
        this.error = e.message
      } finally {
        this.loading = false
      }
    },

    async fetchTrend(videoIds, granularity = 'hour') {
      try {
        this.trend = await api.getTrend(videoIds, granularity)
      } catch (e) {
        this.error = e.message
      }
    },

    setSelected(video) {
      this.selected = video
    },

    // ---- 分类 actions（新增） ----
    async fetchCategories() {
      this.categoryLoading = true
      this.error = null
      try {
        const data = await api.listCategories()
        this.categories = data.items || []
      } catch (e) {
        this.error = e.message
      } finally {
        this.categoryLoading = false
      }
    },

    async fetchCategoryDetail(name, granularity = 'hour') {
      this.categoryLoading = true
      this.categoryName = name
      this.error = null
      try {
        const [v, t] = await Promise.all([
          api.getCategoryVideos(name, { limit: 100 }),
          api.getCategoryTrend(name, granularity),
        ])
        this.categoryVideos = v.items || []
        this.categoryTrend = t
      } catch (e) {
        this.error = e.message
      } finally {
        this.categoryLoading = false
      }
    },

    // ---- 搜索爬取 actions（队列模式） ----
    async startSearch(keyword, maxVideos = 10) {
      this.stopPolling()
      this.searchError = null
      this.searchStatus = null
      this.searchKeyword = keyword
      try {
        const data = await api.searchCrawl(keyword, maxVideos)
        this.searchTaskId = data.task_id
        this.searchStatus = data
        // 记录到历史(本地持久化)
        this.recordSearch(data.task_id, keyword)
        this.pollSearchStatus()
      } catch (e) {
        this.searchError = e.response?.data?.detail || e.message
      }
    },

    async pollSearchStatus() {
      if (!this.searchTaskId) return
      try {
        const data = await api.getSearchStatus(this.searchTaskId)
        this.searchStatus = data
        // 同步更新历史中的状态
        this.updateSearchStatus(
          this.searchTaskId, data.status,
          (data.videos_found || []).length, data.danmaku_total || 0,
        )
        if (data.status === 'done' || data.status === 'error' || data.status === 'cancelled') {
          this.stopPolling()
          if (data.status === 'done') {
            this.newVideoIds = data.videos_found || []
            this.invalidateAllAfterSearch()  // 让 4 个视图下次 mount 自动 fetch
          }
        } else {
          this.pollTimer = setTimeout(() => this.pollSearchStatus(), 2000)
        }
      } catch (e) {
        this.searchError = e.message
        this.stopPolling()
      }
    },

    stopPolling() {
      if (this.pollTimer) {
        clearTimeout(this.pollTimer)
        this.pollTimer = null
      }
    },

    clearNewVideoIds() {
      this.newVideoIds = []
    },

    async cancelSearch() {
      if (!this.searchTaskId) return
      try {
        await api.cancelSearch(this.searchTaskId)
        this.stopPolling()
        // 状态会被下一次 poll 反映;乐观地立即标记
        if (this.searchStatus) {
          this.searchStatus = { ...this.searchStatus, status: 'cancelled' }
        }
      } catch (e) {
        this.searchError = e.response?.data?.detail || e.message
      }
    },

    // ---- 搜索历史(localStorage 持久化,最近 10 条) ----
    initSearchHistory() {
      try {
        const raw = localStorage.getItem('bigsys-search-history')
        if (raw) {
          const arr = JSON.parse(raw)
          if (Array.isArray(arr)) this.searchHistory = arr
        }
      } catch (e) {
        console.warn('[history] 读取失败:', e)
      }
    },

    _persistHistory() {
      try {
        const trimmed = this.searchHistory.slice(0, 10)
        localStorage.setItem('bigsys-search-history', JSON.stringify(trimmed))
      } catch (e) {
        console.warn('[history] 持久化失败:', e)
      }
    },

    recordSearch(taskId, keyword) {
      // 同 taskId 不重复添加
      const existing = this.searchHistory.find((h) => h.taskId === taskId)
      if (existing) return
      this.searchHistory.unshift({
        taskId,
        keyword,
        status: 'queued',
        createdAt: Date.now(),
        nVideos: 0,
        nDanmaku: 0,
      })
      // 立即截断到最近 10 条(内存 + 持久化)
      if (this.searchHistory.length > 10) {
        this.searchHistory = this.searchHistory.slice(0, 10)
      }
      this._persistHistory()
    },

    updateSearchStatus(taskId, status, nVideos, nDanmaku) {
      const item = this.searchHistory.find((h) => h.taskId === taskId)
      if (item) {
        item.status = status
        if (nVideos !== undefined) item.nVideos = nVideos
        if (nDanmaku !== undefined) item.nDanmaku = nDanmaku
        this._persistHistory()
      }
    },

    removeHistoryItem(taskId) {
      this.searchHistory = this.searchHistory.filter((h) => h.taskId !== taskId)
      this._persistHistory()
    },

    clearAllHistory() {
      this.searchHistory = []
      this._persistHistory()
    },

    // ---- 恢复活跃任务(页面刷新时用) ----
    async restoreActiveSearch() {
      try {
        const data = await api.getActiveSearch()
        if (data.running) {
          // 当前正在跑的任务:接续轮询
          this.searchTaskId = data.running.task_id
          this.searchKeyword = data.running.keyword
          this.searchStatus = data.running
          this.pollSearchStatus()
          return data.running.task_id
        }
        return null
      } catch (e) {
        console.warn('[restore] 恢复活跃任务失败:', e)
        return null
      }
    },

    // ---- 视图 invalidate / 按需 fetch ----
    invalidateAllAfterSearch() {
      const now = Date.now()
      this.videoListInvalidatedAt = now
      this.categoriesInvalidatedAt = now
      this.knowledgeGraphInvalidatedAt = now
      this.trendInvalidatedAt = now
    },

    async fetchVideosIfStale(params = {}) {
      // cache 还新就 skip
      if (this.videoListLastFetchedAt > 0 &&
          this.videoListLastFetchedAt >= this.videoListInvalidatedAt) {
        return
      }
      await this.fetchVideos(params)
      this.videoListLastFetchedAt = Date.now()
    },

    async fetchCategoriesIfStale() {
      if (this.categoriesLastFetchedAt > 0 &&
          this.categoriesLastFetchedAt >= this.categoriesInvalidatedAt) {
        return
      }
      await this.fetchCategories()
      this.categoriesLastFetchedAt = Date.now()
    },

    async fetchKGIfStale(maxNodes = 150) {
      const stale = !(this.knowledgeGraphLastFetchedAt > 0 &&
                      this.knowledgeGraphLastFetchedAt >= this.knowledgeGraphInvalidatedAt)
      if (!stale) {
        return null  // cache 还新,调用方用现有 KG state
      }
      // stale → 调 api,force=true 绕 Redis
      const data = await api.fullKG(maxNodes, true)
      this.knowledgeGraphLastFetchedAt = Date.now()
      return data  // 调用方写到自己的 ref
    },

    async fetchTrendIfStale(videoIds, granularity = 'hour') {
      if (this.trendLastFetchedAt > 0 &&
          this.trendLastFetchedAt >= this.trendInvalidatedAt) {
        return
      }
      await this.fetchTrend(videoIds, granularity)
      this.trendLastFetchedAt = Date.now()
    },
  },
})
