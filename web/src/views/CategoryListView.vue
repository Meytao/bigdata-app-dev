<script setup>
import { onMounted, computed } from 'vue'
import { useRouter } from 'vue-router'
import { useVideoStore } from '../stores/videos'
import CategoryCard from '../components/CategoryCard.vue'

const router = useRouter()
const store = useVideoStore()

onMounted(async () => {
  await store.fetchCategoriesIfStale()
})

const onClick = (c) => {
  router.push(`/categories/${encodeURIComponent(c.category)}`)
}

const headline = computed(() => {
  if (store.categoryLoading) return '加载中…'
  if (store.error) return `错误: ${store.error}`
  return `${store.categories.length} 个分类`
})
</script>

<template>
  <div class="cat-view">
    <header class="hero">
      <div>
        <h1 class="title">
          <span class="title-accent">//</span> 视频分类
        </h1>
        <p class="subtitle">按 B 站分区聚合,点击进入分类查看视频与趋势对比</p>
      </div>
      <div class="hero-meta">
        <div class="meta-block">
          <div class="meta-label">分类数</div>
          <div class="meta-val metric metric-lg">{{ store.categories.length }}</div>
        </div>
      </div>
    </header>

    <div v-if="store.categoryLoading" class="grid">
      <div v-for="i in 6" :key="i" class="skeleton-card">
        <div class="skeleton" style="aspect-ratio: 16/9" />
        <div class="skeleton" style="height: 1.25rem; margin: 0.75rem 0" />
        <div class="skeleton" style="height: 0.875rem; width: 60%" />
      </div>
    </div>

    <div v-else-if="store.categories.length === 0" class="empty">
      <p>暂无分类数据</p>
      <p class="empty-hint">
        请先在 MySQL <code>videos</code> 表回填 <code>category</code> 列(B 站 tname 字段),重跑爬虫即可。
      </p>
    </div>

    <div v-else class="grid">
      <div
        v-for="(c, i) in store.categories"
        :key="c.category"
        @click="onClick(c)"
        style="cursor: pointer"
      >
        <CategoryCard :category="c" :rank="i + 1" :index="i" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.cat-view { width: 100%; }

/* 复用 VideoListView 的 hero / grid 样式 */
.hero {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 2rem;
  margin-bottom: 1.5rem;
  padding: 1rem 0 1.5rem;
  border-bottom: 1px solid var(--border-light);
}
.title {
  font-size: 1.875rem;
  font-weight: 700;
  margin: 0 0 0.5rem;
  color: var(--text-primary);
  letter-spacing: -0.02em;
}
.title-accent {
  color: var(--cta);
  font-family: var(--font-mono);
  margin-right: 0.5rem;
}
.subtitle {
  font-size: 0.95rem;
  color: var(--text-muted);
  margin: 0;
}
.hero-meta {
  display: flex;
  align-items: center;
  gap: 1.5rem;
}
.meta-block { text-align: right; }
.meta-label {
  font-size: 0.75rem;
  color: var(--text-muted);
  margin-bottom: 0.25rem;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 1rem;
}

.skeleton-card {
  background: var(--bg-card);
  border: 1px solid var(--border-light);
  border-radius: var(--r-lg);
  padding: 0;
  overflow: hidden;
}

.empty {
  text-align: center;
  padding: 4rem 1rem;
  color: var(--text-muted);
}
.empty p { margin: 0.5rem 0; }
.empty-hint { font-size: 0.85rem; opacity: 0.7; }
.empty code {
  background: var(--bg-elevated);
  padding: 0.125rem 0.375rem;
  border-radius: var(--r-sm);
  font-family: var(--font-mono);
  font-size: 0.8rem;
}
</style>
