<script setup>
import { computed } from 'vue'

const props = defineProps({
  category: { type: Object, required: true },
  rank: { type: Number, default: null },
  index: { type: Number, default: 0 },
})

// 取首字作为占位头像（中文取首字符,英文取首字母）
const initial = computed(() => {
  const name = props.category.category || '?'
  return name.charAt(0).toUpperCase()
})

// 每分类一种渐变背景（按 index 散列 6 种）
const palettes = [
  ['#0ea5e9', '#06b6d4'],
  ['#f59e0b', '#ec4899'],
  ['#22c55e', '#14b8a6'],
  ['#a855f7', '#6366f1'],
  ['#ef4444', '#f97316'],
  ['#0ea5e9', '#a855f7'],
]
const gradient = computed(() => {
  const [a, b] = palettes[props.index % palettes.length]
  return `linear-gradient(135deg, ${a} 0%, ${b} 100%)`
})

const fmt = (n) => {
  if (n == null) return '—'
  if (n >= 10000) return (n / 10000).toFixed(1) + 'w'
  if (n >= 1000) return (n / 1000).toFixed(1) + 'k'
  return String(n)
}
</script>

<template>
  <article class="card card-hover category-card">
    <div v-if="rank !== null" class="rank" :class="{ top3: rank <= 3 }">
      #{{ rank }}
    </div>
    <div class="cat-hero" :style="{ background: gradient }">
      <div class="cat-initial">{{ initial }}</div>
      <div class="cat-name" :title="category.category">{{ category.category }}</div>
    </div>
    <div class="cat-body">
      <div class="cat-stats">
        <div class="cat-stat">
          <div class="cat-stat-label">视频</div>
          <div class="cat-stat-val mono">{{ fmt(category.video_count) }}</div>
        </div>
        <div class="cat-stat">
          <div class="cat-stat-label">总弹幕</div>
          <div class="cat-stat-val mono">{{ fmt(category.total_danmaku) }}</div>
        </div>
        <div class="cat-stat">
          <div class="cat-stat-label">均弹幕</div>
          <div class="cat-stat-val mono">{{ fmt(category.avg_danmaku) }}</div>
        </div>
      </div>
      <div v-if="category.top_video_title" class="cat-top" :title="category.top_video_title">
        <span class="cat-top-label">最热视频</span>
        <span class="cat-top-val">{{ category.top_video_title }}</span>
      </div>
    </div>
  </article>
</template>

<style scoped>
.category-card {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  position: relative;
}
.cat-hero {
  position: relative;
  aspect-ratio: 16 / 9;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  gap: 0.5rem;
  color: #fff;
  text-shadow: 0 1px 4px rgba(0, 0, 0, 0.3);
}
.cat-initial {
  font-size: 3rem;
  font-weight: 700;
  line-height: 1;
  letter-spacing: -0.05em;
  font-family: var(--font-mono);
}
.cat-name {
  font-size: 1.1rem;
  font-weight: 600;
  text-align: center;
  padding: 0 1rem;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.cat-body {
  padding: 0.875rem 1rem 1rem;
  display: flex;
  flex-direction: column;
  gap: 0.625rem;
  flex: 1;
}
.cat-stats {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 0.25rem;
  text-align: center;
}
.cat-stat-label {
  font-size: 0.7rem;
  color: var(--text-muted);
}
.cat-stat-val {
  font-size: 0.95rem;
  font-weight: 600;
  color: var(--text-primary);
  margin-top: 0.125rem;
}
.cat-top {
  display: flex;
  flex-direction: column;
  gap: 0.125rem;
  padding-top: 0.5rem;
  border-top: 1px solid var(--border-light);
}
.cat-top-label {
  font-size: 0.7rem;
  color: var(--text-muted);
}
.cat-top-val {
  font-size: 0.8rem;
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rank {
  position: absolute;
  top: 0.625rem;
  left: 0.625rem;
  z-index: 2;
  background: rgba(255, 255, 255, 0.7);
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
  color: var(--text-primary);
  font-family: var(--font-mono);
  font-size: 0.75rem;
  font-weight: 600;
  padding: 0.125rem 0.5rem;
  border-radius: var(--r-pill);
}
.rank.top3 {
  background: var(--cta);
  color: #fff;
}
</style>
