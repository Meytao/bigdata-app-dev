import axios from 'axios'

const client = axios.create({
  baseURL: '/api',
  timeout: 30000,
})

client.interceptors.response.use(
  (resp) => resp,
  (err) => {
    const status = err.response?.status
    const detail = err.response?.data?.detail || err.message
    console.error(`[api] ${status || 'ERR'}: ${detail}`)
    return Promise.reject(err)
  },
)

export default client

// ---- 端点封装 ----
export const api = {
  listVideos: (params = {}) => client.get('/videos', { params }).then((r) => r.data),
  getStats: (videoId, topN = 20) =>
    client.get(`/danmaku_stats/${videoId}`, { params: { top_n: topN } }).then((r) => r.data),
  getTopics: (videoId, params = {}) =>
    client.get(`/topics/${videoId}`, { params }).then((r) => r.data),
  getTrend: (videoIds, granularity = 'hour') =>
    client
      .get('/trend', { params: { video_ids: videoIds.join(','), granularity } })
      .then((r) => r.data),
  // 分类相关（新增）
  listCategories: () => client.get('/categories').then((r) => r.data),
  getCategoryVideos: (name, params = {}) =>
    client.get(`/categories/${encodeURIComponent(name)}/videos`, { params }).then((r) => r.data),
  getCategoryTrend: (name, granularity = 'hour') =>
    client
      .get(`/categories/${encodeURIComponent(name)}/trend`, { params: { granularity } })
      .then((r) => r.data),
  // 关键词（新增）
  getKeywords: (videoId, method = 'tfidf', topN = 20) =>
    client
      .get(`/videos/${videoId}/keywords`, { params: { method, top_n: topN } })
      .then((r) => r.data),
  // 知识图谱（Phase 8）
  getSentiment: (videoId) =>
    client.get(`/videos/${videoId}/sentiment`).then((r) => r.data),
  searchKG: (q, limit = 20, force = false) => {
    const params = { q, limit }
    if (force) params.force = true
    return client.get('/knowledge_graph/search', { params }).then((r) => r.data)
  },
  expandKG: (id, depth = 2, force = false) => {
    const params = { id, depth }
    if (force) params.force = true
    return client.get('/knowledge_graph/expand', { params }).then((r) => r.data)
  },
  topEntities: (limit = 20, type = undefined) =>
    client
      .get('/entities/top', { params: { limit, type } })
      .then((r) => r.data),
  fullKG: (maxNodes = 150, force = false) => {
    const params = { max_nodes: maxNodes }
    if (force) params.force = true
    return client.get('/knowledge_graph/full', { params }).then((r) => r.data)
  },
  health: () => client.get('/health').then((r) => r.data),
  // 关键词搜索爬取（队列模式）
  searchCrawl: (keyword, maxVideos = 10) =>
    client.post('/search/crawl', { keyword, max_videos: maxVideos }).then((r) => r.data),
  getSearchStatus: (taskId) =>
    client.get(`/search/status/${taskId}`).then((r) => r.data),
  getSearchResults: (taskId) =>
    client.get(`/search/results/${taskId}`).then((r) => r.data),
  cancelSearch: (taskId) =>
    client.delete(`/search/crawl/${taskId}`).then((r) => r.data),
  getActiveSearch: () =>
    client.get('/search/active').then((r) => r.data),
}
