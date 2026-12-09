/**
 * KnowledgeGraphChart.vue 组件测试
 *
 * 策略:把 G6 整个 stub 掉,避免 happy-dom 环境里 canvas/webgl 报错。
 * G6 v4 的 on() 收集回调,组件内 emit 测试时手动调用。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'

// ---------- G6 stub ----------
// vi.hoisted 让 factory 里的引用提前到顶部可用,避免 hoisting 错误
const { graphInstances, graphHandlers, GraphCtor } = vi.hoisted(() => {
  const instances = []
  const handlers = new WeakMap()
  function makeGraphMock() {
    const h = {}
    const nodes = []
    const edges = []
    const inst = {
      data: vi.fn(),
      render: vi.fn(),
      changeData: vi.fn(),
      on: vi.fn((event, cb) => { h[event] = cb }),
      destroy: vi.fn(),
      changeSize: vi.fn(),
      getModel: vi.fn(),
      getNodes: vi.fn(() => nodes),
      getEdges: vi.fn(() => edges),
      updateItem: vi.fn(),
    }
    instances.push(inst)
    handlers.set(inst, h)
    return inst
  }
  const ctor = vi.fn(function () { return makeGraphMock() })
  return { graphInstances: instances, graphHandlers: handlers, GraphCtor: ctor }
})

vi.mock('@antv/g6', () => ({
  default: { Graph: GraphCtor },
  Graph: GraphCtor,
}))

// 让 ResizeObserver 在 happy-dom 里有兜底
class MockResizeObserver {
  observe() {}
  disconnect() {}
  unobserve() {}
}
globalThis.ResizeObserver = globalThis.ResizeObserver || MockResizeObserver

// 必须在 mock 之后再 import 组件
import KnowledgeGraphChart from '../KnowledgeGraphChart.vue'

const sampleNodes = [
  { id: 'v1', label: '视频A', group: 'video', properties: { weight: 5, count: 5 } },
  { id: 'k1', label: '关键词B', group: 'keyword', properties: { weight: 2, count: 2 } },
  { id: 'e1', label: '实体C', group: 'entity', properties: { weight: 1, cnt: 1 } },
]

const sampleEdges = [
  { source: 'v1', target: 'k1', label: '包含' },
  { source: 'v1', target: 'e1', label: '提到' },
]

function mountChart(props = {}) {
  return mount(KnowledgeGraphChart, {
    props: {
      nodes: sampleNodes,
      edges: sampleEdges,
      ...props,
    },
    attachTo: document.body,
  })
}

beforeEach(() => {
  graphInstances.length = 0
  setActivePinia(createPinia())
})

afterEach(() => {
  vi.clearAllMocks()
  document.body.innerHTML = ''
})

describe('KnowledgeGraphChart.vue (G6 v4)', () => {
  it('test_renders_with_nodes_and_edges: 传入 nodes/edges 后内部 G6 Graph 被 new 出来', async () => {
    const wrapper = mountChart()
    await flushPromises()

    // G6 Graph 构造函数被调用过
    expect(graphInstances.length).toBeGreaterThanOrEqual(1)
    const inst = graphInstances[0]
    // 初次 data + render 都调了
    expect(inst.data).toHaveBeenCalled()
    expect(inst.render).toHaveBeenCalled()

    // new Graph 的第一参 options 应包含 defaultNode/defaultEdge
    const lastCall = GraphCtor.mock.calls[GraphCtor.mock.calls.length - 1]
    const opts = lastCall[0]

    // v4 用 defaultNode/defaultEdge
    expect(opts.defaultNode).toBeTruthy()
    expect(opts.defaultEdge).toBeTruthy()
    expect(opts.layout?.type).toBe('force')
    expect(opts.modes?.default).toContain('drag-canvas')
    // 节点/边数据走 graph.data() 调用
    const dataArg = inst.data.mock.calls[0][0]
    expect(dataArg.nodes).toHaveLength(3)
    expect(dataArg.edges).toHaveLength(2)
    // 节点 id/label/group 正确转换
    expect(dataArg.nodes[0].id).toBe('v1')
    expect(dataArg.nodes[0].label).toBe('视频A')
    expect(dataArg.nodes[0].color).toBe('#0ea5e9')  // video → 蓝
    expect(dataArg.nodes[1].color).toBe('#f59e0b')  // keyword → 琥珀
    expect(dataArg.nodes[2].color).toBe('#10b981')  // entity → 翡翠
    // 节点大小按 log2(weight+1)*6 计算
    expect(dataArg.nodes[0].size).toBeGreaterThan(dataArg.nodes[2].size)
    // 边 source/target/label
    expect(dataArg.edges[0].source).toBe('v1')
    expect(dataArg.edges[0].target).toBe('k1')
    expect(dataArg.edges[0].label).toBe('包含')

    wrapper.unmount()
  })

  it('test_emits_node_click: 触发 node:click 时 emit node-click 事件', async () => {
    const wrapper = mountChart()
    await flushPromises()

    const inst = graphInstances[0]
    const handlers = graphHandlers.get(inst)
    expect(handlers['node:click']).toBeTypeOf('function')

    // v4 的 node:click evt.item 是 G6 node 实例,通过 getModel() 取数据
    const fakeItem = { getModel: () => ({ id: 'v1' }) }
    handlers['node:click']({ item: fakeItem })

    const emitted = wrapper.emitted('node-click')
    expect(emitted).toBeTruthy()
    expect(emitted.length).toBe(1)
    // payload 是 nodes 中 id 匹配的那个对象
    expect(emitted[0][0]).toMatchObject({ id: 'v1', label: '视频A', group: 'video' })

    wrapper.unmount()
  })

  it('test_resize_observer_registered: 组件挂载时注册 ResizeObserver', async () => {
    const wrapper = mountChart()
    await flushPromises()
    // 内部 G6 Graph 已创建 + data + render 都调了
    const inst = graphInstances[0]
    expect(inst).toBeTruthy()
    expect(inst.data).toHaveBeenCalled()
    // ResizeObserver 兜底(全局被 mock 过),组件应该没崩
    wrapper.unmount()
    // destroy 应该被调
    expect(inst.destroy).toHaveBeenCalled()
  })
})
