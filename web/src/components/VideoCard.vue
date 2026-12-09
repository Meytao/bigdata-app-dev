<script setup>
import { computed, ref } from 'vue'
import { useVideoStore } from '../stores/videos'

const props = defineProps({
  video: { type: Object, required: true },
  rank: { type: Number, default: null },
})

const store = useVideoStore()

const fmt = (n) => {
  if (n == null) return '—'
  if (n >= 10000) return (n / 10000).toFixed(1) + 'w'
  if (n >= 1000) return (n / 1000).toFixed(1) + 'k'
  return String(n)
}

const durationFmt = computed(() => {
  const s = props.video.duration || 0
  const m = Math.floor(s / 60)
  const r = s % 60
  return `${m}:${String(r).padStart(2, '0')}`
})

// 封面走 /api/cover/{id} 代理（B 站 CDN 拒外站 referer → 403）
const coverSrc = computed(() => `/api/cover/${props.video.video_id}`)

// 图片加载状态
const imgLoaded = ref(false)
const imgError = ref(false)

const onLoad = () => { imgLoaded.value = true; imgError.value = false }
const onError = () => { imgLoaded.value = true; imgError.value = true }

const isNew = computed(() => store.newVideoIds.includes(props.video.video_id))
</script>

<template>
  <article class="card card-hover video-card">
    <div v-if="rank !== null" class="rank" :class="{ top3: rank <= 3 }">
      #{{ rank }}
    </div>
    <div v-if="isNew" class="new-badge">NEW</div>
    <div class="cover">
      <!-- 加载占位（shimmer 骨架） -->
      <div v-if="!imgLoaded" class="cover-skeleton skeleton" />

      <!-- 实际封面：走 /api/cover 代理 -->
      <img
        v-if="video.video_id"
        :src="coverSrc"
        :alt="video.title"
        class="cover-img"
        :class="{ 'is-loaded': imgLoaded, 'has-error': imgError }"
        loading="lazy"
        decoding="async"
        @load="onLoad"
        @error="onError"
      />

      <!-- 错误占位：图标 -->
      <div v-if="imgError" class="cover-fallback" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <polygon points="5,3 19,12 5,21" />
        </svg>
      </div>

      <div class="cover-overlay">
        <span class="duration mono">{{ durationFmt }}</span>
      </div>
    </div>
    <div class="body">
      <h3 class="title" :title="video.title">{{ video.title }}</h3>
      <div class="author" v-if="video.author">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="12" cy="8" r="4" />
          <path d="M4 21v-2a8 8 0 0 1 16 0v2" />
        </svg>
        <span>{{ video.author }}</span>
      </div>
      <div class="stats mono">
        <div class="stat">
          <span class="stat-label">播放</span>
          <span class="stat-val">{{ fmt(video.play_count) }}</span>
        </div>
        <div class="stat highlight">
          <span class="stat-label">弹幕</span>
          <span class="stat-val">{{ fmt(video.danmaku_count) }}</span>
        </div>
      </div>
    </div>
  </article>
</template>

<style scoped>
.video-card {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
  padding: 0;
  overflow: hidden;
  text-decoration: none;
  color: inherit;
}
.rank {
  position: absolute;
  top: 0.625rem;
  left: 0.625rem;
  z-index: 3;
  padding: 0.125rem 0.5rem;
  background: var(--bg-overlay);
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
  border: 1px solid var(--border-light);
  border-radius: var(--r-sm);
  font-family: var(--font-mono);
  font-size: 0.7rem;
  font-weight: 600;
  color: var(--text-secondary);
  transition: all var(--t-base);
}
.rank.top3 {
  background: var(--cta);
  color: #1a1a1a;
  border-color: var(--cta);
  box-shadow: var(--glow-cta);
}

.new-badge {
  position: absolute;
  top: 0.625rem;
  right: 0.625rem;
  z-index: 3;
  padding: 0.2rem 0.55rem;
  background: linear-gradient(135deg, #22c55e, #16a34a);
  color: #fff;
  font-family: var(--font-mono);
  font-size: 0.65rem;
  font-weight: 700;
  letter-spacing: 0.05em;
  border-radius: var(--r-sm);
  box-shadow: 0 2px 8px rgb(34 197 94 / 0.35);
  animation: newPulse 2s ease-in-out infinite;
}
@keyframes newPulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.75; }
}

.cover {
  position: relative;
  aspect-ratio: 16 / 9;
  background: var(--bg-elevated);
  border-bottom: 1px solid var(--border);
  overflow: hidden;
}
.cover-skeleton {
  position: absolute;
  inset: 0;
  border-radius: 0;
}
.cover-img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  opacity: 0;
  transition: opacity var(--t-slow) ease, transform var(--t-slow) ease;
  z-index: 1;
}
.cover-img.is-loaded {
  opacity: 1;
}
.cover-img.has-error {
  display: none;
}
.video-card:hover .cover-img.is-loaded {
  transform: scale(1.05);
}
.cover-fallback {
  position: absolute;
  inset: 0;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-muted);
  background: var(--bg-elevated);
}
.cover-fallback svg { width: 48px; height: 48px; }
.cover-overlay {
  position: absolute;
  bottom: 0.5rem;
  right: 0.5rem;
  z-index: 2;
}
.duration {
  padding: 0.125rem 0.375rem;
  background: rgb(0 0 0 / 0.7);
  border-radius: var(--r-sm);
  font-size: 0.7rem;
  color: #fff;
}
.body {
  padding: 0 1rem 1rem;
  display: flex;
  flex-direction: column;
  gap: 0.625rem;
}
.title {
  font-family: var(--font-sans);
  font-size: 0.95rem;
  font-weight: 600;
  line-height: 1.4;
  color: var(--text-primary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-height: 2.66em;
}
.author {
  display: flex;
  align-items: center;
  gap: 0.375rem;
  color: var(--text-secondary);
  font-size: 0.8rem;
}
.author svg { width: 14px; height: 14px; }
.stats {
  display: flex;
  gap: 0.5rem;
  padding-top: 0.5rem;
  border-top: 1px solid var(--border);
}
.stat {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 0.125rem;
}
.stat-label {
  font-size: 0.65rem;
  color: var(--text-muted);
  text-transform: uppercase;
  letter-spacing: 0.05em;
}
.stat-val {
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--text-primary);
}
.stat.highlight .stat-val {
  color: var(--cta);
}
</style>
