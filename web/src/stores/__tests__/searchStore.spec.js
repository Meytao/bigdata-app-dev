import { describe, it, expect, beforeEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { useVideoStore } from '../videos'

// mock axios 客户端,避免真实网络
vi.mock('../../api/client', () => ({
  api: {
    searchCrawl: vi.fn(),
    getSearchStatus: vi.fn(),
    getSearchResults: vi.fn(),
    cancelSearch: vi.fn(),
    getActiveSearch: vi.fn(),
    listVideos: vi.fn(),
  },
}))

import { api } from '../../api/client'

describe('useVideoStore - 搜索历史(localStorage 持久化)', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('initSearchHistory 从 localStorage 恢复', () => {
    const sample = [
      { taskId: 't1', keyword: 'A', status: 'done', createdAt: 1000, nVideos: 3, nDanmaku: 100 },
      { taskId: 't2', keyword: 'B', status: 'queued', createdAt: 2000, nVideos: 0, nDanmaku: 0 },
    ]
    localStorage.setItem('bigsys-search-history', JSON.stringify(sample))

    const store = useVideoStore()
    store.initSearchHistory()
    expect(store.searchHistory).toEqual(sample)
  })

  it('initSearchHistory localStorage 为空时保持空数组', () => {
    const store = useVideoStore()
    store.initSearchHistory()
    expect(store.searchHistory).toEqual([])
  })

  it('initSearchHistory 损坏 JSON 不崩', () => {
    localStorage.setItem('bigsys-search-history', 'not json {')
    const store = useVideoStore()
    expect(() => store.initSearchHistory()).not.toThrow()
    expect(store.searchHistory).toEqual([])
  })

  it('recordSearch 添加到队首', () => {
    const store = useVideoStore()
    store.recordSearch('t1', '深度学习')
    expect(store.searchHistory).toHaveLength(1)
    expect(store.searchHistory[0].taskId).toBe('t1')
    expect(store.searchHistory[0].keyword).toBe('深度学习')
    expect(store.searchHistory[0].status).toBe('queued')
  })

  it('recordSearch 同 taskId 不重复添加', () => {
    const store = useVideoStore()
    store.recordSearch('t1', 'A')
    store.recordSearch('t1', 'A')  // 重复
    expect(store.searchHistory).toHaveLength(1)
  })

  it('recordSearch 持久化到 localStorage', () => {
    const store = useVideoStore()
    store.recordSearch('t1', 'A')
    const stored = JSON.parse(localStorage.getItem('bigsys-search-history'))
    expect(stored).toHaveLength(1)
    expect(stored[0].taskId).toBe('t1')
  })

  it('updateSearchStatus 修改状态', () => {
    const store = useVideoStore()
    store.recordSearch('t1', 'A')
    store.updateSearchStatus('t1', 'done', 5, 1000)
    const item = store.searchHistory[0]
    expect(item.status).toBe('done')
    expect(item.nVideos).toBe(5)
    expect(item.nDanmaku).toBe(1000)
  })

  it('removeHistoryItem 删除', () => {
    const store = useVideoStore()
    store.recordSearch('t1', 'A')
    store.recordSearch('t2', 'B')
    store.removeHistoryItem('t1')
    expect(store.searchHistory).toHaveLength(1)
    expect(store.searchHistory[0].taskId).toBe('t2')
  })

  it('clearAllHistory 清空', () => {
    const store = useVideoStore()
    store.recordSearch('t1', 'A')
    store.recordSearch('t2', 'B')
    store.clearAllHistory()
    expect(store.searchHistory).toEqual([])
  })

  it('超过 10 条时自动截断(保留最近 10)', () => {
    const store = useVideoStore()
    for (let i = 0; i < 15; i++) {
      store.recordSearch(`t${i}`, `kw${i}`)
    }
    // unshift,所以最新的在最前;截断应该保留前 10 条(t15~t6)
    expect(store.searchHistory).toHaveLength(10)
    // 第一条应该是 t14(最新)
    expect(store.searchHistory[0].taskId).toBe('t14')
  })
})

describe('useVideoStore - startSearch / cancelSearch actions', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  it('startSearch 调 api.searchCrawl 并记录到 history', async () => {
    api.searchCrawl.mockResolvedValue({
      task_id: 't1', status: 'queued', keyword: 'A', queue_position: 1,
    })
    api.getSearchStatus.mockResolvedValue({
      task_id: 't1', status: 'queued', step: '', step_index: 0,
      total_steps: 9, queue_position: 1, videos_found: [], danmaku_total: 0,
      logs: [], step_durations: {}, eta_seconds: 0,
    })

    const store = useVideoStore()
    await store.startSearch('A', 5)

    expect(api.searchCrawl).toHaveBeenCalledWith('A', 5)
    expect(store.searchTaskId).toBe('t1')
    expect(store.searchKeyword).toBe('A')
    expect(store.searchHistory[0].taskId).toBe('t1')
  })

  it('startSearch 失败时设置 searchError', async () => {
    api.searchCrawl.mockRejectedValue({
      response: { data: { detail: '网络错误' } },
    })

    const store = useVideoStore()
    await store.startSearch('A')

    expect(store.searchError).toBe('网络错误')
  })

  it('cancelSearch 调 api.cancelSearch', async () => {
    api.cancelSearch.mockResolvedValue({ task_id: 't1', status: 'cancelled' })
    const store = useVideoStore()
    store.searchTaskId = 't1'
    store.searchStatus = { status: 'processing' }

    await store.cancelSearch()
    expect(api.cancelSearch).toHaveBeenCalledWith('t1')
  })

  it('cancelSearch 没 task_id 时不调 API', async () => {
    const store = useVideoStore()
    store.searchTaskId = null
    await store.cancelSearch()
    expect(api.cancelSearch).not.toHaveBeenCalled()
  })
})

describe('useVideoStore - pollSearchStatus 状态机', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    vi.clearAllMocks()
    vi.useFakeTimers()
  })

  it('done 时停止轮询并设置 newVideoIds', async () => {
    api.getSearchStatus.mockResolvedValue({
      task_id: 't1', status: 'done', step: '完成', step_index: 9,
      total_steps: 9, queue_position: 0, videos_found: [101, 102],
      danmaku_total: 1000, logs: [], step_durations: {}, eta_seconds: 0,
    })
    api.listVideos.mockResolvedValue({ items: [], total: 0 })

    const store = useVideoStore()
    store.searchTaskId = 't1'
    await store.pollSearchStatus()

    expect(store.searchStatus.status).toBe('done')
    expect(store.newVideoIds).toEqual([101, 102])
    expect(store.pollTimer).toBeNull()
  })

  it('error 时停止轮询并设置 searchError', async () => {
    api.getSearchStatus.mockResolvedValue({
      task_id: 't1', status: 'error', error: '步骤失败',
      step: '', step_index: 0, total_steps: 9, queue_position: 0,
      videos_found: [], danmaku_total: 0, logs: [], step_durations: {}, eta_seconds: 0,
    })

    const store = useVideoStore()
    store.searchTaskId = 't1'
    await store.pollSearchStatus()

    expect(store.searchStatus.status).toBe('error')
    expect(store.pollTimer).toBeNull()
  })

  it('cancelled 时停止轮询', async () => {
    api.getSearchStatus.mockResolvedValue({
      task_id: 't1', status: 'cancelled',
      step: '', step_index: 0, total_steps: 9, queue_position: 0,
      videos_found: [], danmaku_total: 0, logs: [], step_durations: {}, eta_seconds: 0,
    })

    const store = useVideoStore()
    store.searchTaskId = 't1'
    await store.pollSearchStatus()

    expect(store.searchStatus.status).toBe('cancelled')
    expect(store.pollTimer).toBeNull()
  })
})

describe('invalidate 链路', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('pollSearchStatus done 时设 4 个 invalidatedAt > 0', async () => {
    const store = useVideoStore()
    store.searchTaskId = 'fake-tid'
    // mock api.getSearchStatus 直接返回 done
    api.getSearchStatus.mockResolvedValueOnce({
      task_id: 'fake-tid', status: 'done', videos_found: [1, 2, 3],
      step_index: 9, total_steps: 9,
    })

    const before = Date.now()
    await store.pollSearchStatus()
    expect(store.videoListInvalidatedAt).toBeGreaterThanOrEqual(before)
    expect(store.categoriesInvalidatedAt).toBeGreaterThanOrEqual(before)
    expect(store.knowledgeGraphInvalidatedAt).toBeGreaterThanOrEqual(before)
    expect(store.trendInvalidatedAt).toBeGreaterThanOrEqual(before)
  })

  it('fetchVideosIfStale 在 cache fresh 时不调 api.listVideos', async () => {
    const store = useVideoStore()
    // 标 cache fresh: lastFetched > invalidated
    store.videoListLastFetchedAt = Date.now() + 1000
    store.videoListInvalidatedAt = Date.now()
    api.listVideos.mockClear()

    await store.fetchVideosIfStale({ sort: 'danmaku_count', limit: 12, offset: 0 })
    expect(api.listVideos).not.toHaveBeenCalled()
  })
})
