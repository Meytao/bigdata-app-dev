import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  {
    path: '/',
    name: 'list',
    component: () => import('../views/VideoListView.vue'),
  },
  {
    path: '/video/:id',
    name: 'detail',
    component: () => import('../views/VideoDetailView.vue'),
    props: true,
  },
  {
    path: '/trend',
    name: 'trend',
    component: () => import('../views/TrendView.vue'),
  },
  {
    path: '/knowledge-graph',
    name: 'knowledge-graph',
    component: () => import('../views/KnowledgeGraphView.vue'),
  },
  {
    path: '/categories',
    name: 'categories',
    component: () => import('../views/CategoryListView.vue'),
  },
  {
    path: '/categories/:name',
    name: 'category-detail',
    component: () => import('../views/CategoryDetailView.vue'),
    props: true,
  },
  {
    path: '/search',
    name: 'search',
    component: () => import('../views/SearchView.vue'),
  },
  {
    path: '/search/results/:taskId',
    name: 'search-results',
    component: () => import('../views/SearchResultsView.vue'),
    props: true,
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 }
  },
})

export default router
