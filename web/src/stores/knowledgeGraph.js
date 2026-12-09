import { defineStore } from 'pinia'
import { api } from '../api/client'

export const useKnowledgeGraphStore = defineStore('knowledgeGraph', {
  state: () => ({
    subgraph: { nodes: [], edges: [], truncated: false, node_count: 0 },
    selectedNode: null,
    topEntities: [],
    searchResults: [],          // 命中的 seed 节点 id 列表
    loading: false,
    error: null,
  }),

  actions: {
    /** 初始加载：并行拉全图 + 高频实体 */
    async init(maxNodes = 150, force = false) {
      this.loading = true
      this.error = null
      try {
        const [kg, top] = await Promise.all([
          api.fullKG(maxNodes, force),
          api.topEntities(20),
        ])
        this.subgraph = kg
        this.topEntities = top.items || []
      } catch (e) {
        this.error = e.message
      } finally {
        this.loading = false
      }
    },

    /** 全文搜索：返回 seed 节点 + 1 跳邻域 */
    async search(q, limit = 20, force = false) {
      if (!q || !q.trim()) {
        this.searchResults = []
        return
      }
      this.loading = true
      this.error = null
      try {
        const kg = await api.searchKG(q.trim(), limit, force)
        this.subgraph = kg
        // 记录 seed（name 完全等于 q 的节点；容错包含）
        this.searchResults = (kg.nodes || [])
          .filter((n) => n.label && n.label.includes(q.trim()))
          .map((n) => n.id)
      } catch (e) {
        this.error = e.message
      } finally {
        this.loading = false
      }
    },

    /** 展开某节点 N 跳邻域（替换 subgraph） */
    async expand(id, depth = 2, force = false) {
      this.loading = true
      this.error = null
      try {
        const kg = await api.expandKG(id, depth, force)
        this.subgraph = kg
      } catch (e) {
        this.error = e.message
      } finally {
        this.loading = false
      }
    },

    /** 选中节点（纯前端，不发请求） */
    select(node) {
      this.selectedNode = node
    },

    /** 清空选中 */
    clear() {
      this.selectedNode = null
    },
  },
})
