import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

// mock api client(避免 onMounted 调真实网络)
vi.mock('../../api/client', () => ({
  api: {
    searchCrawl: vi.fn(),
    getSearchStatus: vi.fn(),
    getSearchResults: vi.fn(),
    cancelSearch: vi.fn(),
    getActiveSearch: vi.fn().mockResolvedValue({ running: null, queue: [] }),
    listVideos: vi.fn(),
  },
}))

// mock 子组件避免渲染细节
vi.mock('../../components/SearchCrawlPanel.vue', () => ({
  default: { template: '<div class="mock-panel" />' },
}))

import SearchView from '../SearchView.vue'

const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/', component: { template: 'div' } },
    { path: '/search', component: SearchView },
    { path: '/search/results/:taskId', component: { template: 'div' } },
  ],
})

describe('SearchView', () => {
  beforeEach(async () => {
    localStorage.clear()
    setActivePinia(createPinia())
    await router.push('/')
    await router.isReady()
  })

  it('挂载后显示页面头部', async () => {
    const wrapper = mount(SearchView, {
      global: { plugins: [router] },
    })
    expect(wrapper.find('h1').text()).toContain('数据探索')
    expect(wrapper.find('.page-sub').exists()).toBe(true)
  })

  it('挂载后显示 SearchCrawlPanel 子组件', () => {
    const wrapper = mount(SearchView, {
      global: { plugins: [router] },
    })
    expect(wrapper.find('.mock-panel').exists()).toBe(true)
  })

  it('空历史时显示空状态', () => {
    const wrapper = mount(SearchView, {
      global: { plugins: [router] },
    })
    expect(wrapper.find('.empty').exists()).toBe(true)
    expect(wrapper.text()).toContain('还没有搜索记录')
  })

  it('有历史时显示历史列表', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const { useVideoStore } = await import('../../stores/videos')
    const store = useVideoStore()
    store.recordSearch('t1', '深度学习')
    store.recordSearch('t2', 'Python 教程')

    const wrapper = mount(SearchView, {
      global: { plugins: [router, pinia] },
    })
    await flushPromises()

    const items = wrapper.findAll('.history-item')
    expect(items).toHaveLength(2)
    // recordSearch 用 unshift,所以最新(t2)在最前
    expect(items[0].text()).toContain('Python 教程')
    expect(items[1].text()).toContain('深度学习')
  })

  it('历史中 done 状态显示视频数/弹幕数', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const { useVideoStore } = await import('../../stores/videos')
    const store = useVideoStore()
    store.recordSearch('t1', 'A')
    store.updateSearchStatus('t1', 'done', 5, 1000)

    const wrapper = mount(SearchView, {
      global: { plugins: [router, pinia] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('5 视频')
    expect(wrapper.text()).toContain('1,000 弹幕')
  })

  it('历史中 done 状态显示"查看结果"按钮', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const { useVideoStore } = await import('../../stores/videos')
    const store = useVideoStore()
    store.recordSearch('t1', 'A')
    store.updateSearchStatus('t1', 'done', 1, 100)

    const wrapper = mount(SearchView, {
      global: { plugins: [router, pinia] },
    })
    await flushPromises()

    expect(wrapper.find('.view-btn').exists()).toBe(true)
    expect(wrapper.find('.view-btn').text()).toContain('查看结果')
  })

  it('点击"查看结果"按钮跳转到详情页', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const { useVideoStore } = await import('../../stores/videos')
    const store = useVideoStore()
    store.recordSearch('t1', 'A')
    store.updateSearchStatus('t1', 'done', 1, 100)

    const wrapper = mount(SearchView, {
      global: { plugins: [router, pinia] },
    })
    await flushPromises()

    await wrapper.find('.view-btn').trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/search/results/t1')
  })

  it('点击"删除"按钮从历史中移除', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const { useVideoStore } = await import('../../stores/videos')
    const store = useVideoStore()
    store.recordSearch('t1', 'A')
    store.recordSearch('t2', 'B')
    store.updateSearchStatus('t1', 'done', 1, 100)

    const wrapper = mount(SearchView, {
      global: { plugins: [router, pinia] },
    })
    await flushPromises()

    const removeBtns = wrapper.findAll('.remove-btn')
    expect(removeBtns.length).toBeGreaterThan(0)
    await removeBtns[0].trigger('click')
    await flushPromises()

    expect(wrapper.findAll('.history-item')).toHaveLength(1)
  })

  it('onMounted 调 initSearchHistory 恢复 localStorage', async () => {
    const sample = [
      { taskId: 't1', keyword: '从存储恢复', status: 'done',
        createdAt: Date.now(), nVideos: 2, nDanmaku: 50 },
    ]
    localStorage.setItem('bigsys-search-history', JSON.stringify(sample))

    const pinia = createPinia()
    setActivePinia(pinia)

    const wrapper = mount(SearchView, {
      global: { plugins: [router, pinia] },
    })
    await flushPromises()

    expect(wrapper.findAll('.history-item')).toHaveLength(1)
    expect(wrapper.text()).toContain('从存储恢复')
  })
})
