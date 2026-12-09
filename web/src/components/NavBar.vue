<script setup>
import { RouterLink } from 'vue-router'
import { useThemeStore } from '../stores/theme'

const theme = useThemeStore()
</script>

<template>
  <header class="navbar">
    <div class="navbar-inner">
      <RouterLink to="/" class="brand">
        <svg class="brand-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M3 3h18v18H3z" />
          <path d="M7 8h10M7 12h10M7 16h6" />
        </svg>
        <div class="brand-text">
          <span class="brand-name">Danmaku Insights</span>
          <span class="brand-sub">B 站弹幕分析</span>
        </div>
      </RouterLink>

      <nav class="nav-links">
        <RouterLink to="/" class="nav-link" exact-active-class="active">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <rect x="3" y="3" width="7" height="7" />
            <rect x="14" y="3" width="7" height="7" />
            <rect x="3" y="14" width="7" height="7" />
            <rect x="14" y="14" width="7" height="7" />
          </svg>
          <span>视频列表</span>
        </RouterLink>
        <RouterLink to="/trend" class="nav-link" active-class="active">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M3 3v18h18" />
            <path d="M7 14l4-4 4 4 5-5" />
          </svg>
          <span>趋势对比</span>
        </RouterLink>
        <RouterLink to="/categories" class="nav-link" active-class="active">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M20.59 13.41 13.42 20.58a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z" />
            <circle cx="7" cy="7" r="1" fill="currentColor" />
          </svg>
          <span>视频分类</span>
        </RouterLink>
        <RouterLink to="/search" class="nav-link" active-class="active">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="11" cy="11" r="7" />
            <line x1="21" y1="21" x2="16.65" y2="16.65" />
            <line x1="11" y1="8" x2="11" y2="14" />
            <line x1="8" y1="11" x2="14" y2="11" />
          </svg>
          <span>数据探索</span>
        </RouterLink>
        <RouterLink to="/knowledge-graph" class="nav-link" active-class="active">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="6" cy="6" r="2" />
            <circle cx="18" cy="6" r="2" />
            <circle cx="6" cy="18" r="2" />
            <circle cx="18" cy="18" r="2" />
            <circle cx="12" cy="12" r="2" />
            <path d="M8 6h8M8 18h8M6 8v8M18 8v8M7.5 7.5l9 9M16.5 7.5l-9 9" />
          </svg>
          <span>知识图谱</span>
        </RouterLink>
      </nav>

      <div class="nav-right">
        <button
          class="theme-toggle"
          :aria-label="theme.theme === 'light' ? '切换到暗色模式' : '切换到亮色模式'"
          :title="theme.theme === 'light' ? '切换到暗色模式' : '切换到亮色模式'"
          @click="theme.toggle()"
        >
          <!-- 亮色模式下显示月亮（点击切到暗色） -->
          <svg v-if="theme.theme === 'light'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
          </svg>
          <!-- 暗色模式下显示太阳（点击切到亮色） -->
          <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="12" cy="12" r="4" />
            <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
          </svg>
        </button>
        <div class="nav-meta mono">
          <span class="dot" />
          <span>实时数据</span>
        </div>
      </div>
    </div>
  </header>
</template>

<style scoped>
.navbar {
  position: sticky;
  top: 0;
  z-index: var(--z-nav);
  background: var(--bg-nav);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border);
  transition: background var(--t-slow) ease, border-color var(--t-slow) ease;
}
.navbar-inner {
  max-width: 1440px;
  margin: 0 auto;
  padding: 0.875rem 1.5rem;
  display: flex;
  align-items: center;
  gap: 2rem;
}
.brand {
  display: flex;
  align-items: center;
  gap: 0.625rem;
  color: var(--text-primary);
  font-weight: 600;
  transition: color var(--t-base);
}
.brand:hover { color: var(--primary); }
.brand-icon {
  width: 28px;
  height: 28px;
  color: var(--primary);
}
.brand-text {
  display: flex;
  flex-direction: column;
  line-height: 1.1;
}
.brand-name {
  font-family: var(--font-mono);
  font-size: 1rem;
  letter-spacing: -0.01em;
}
.brand-sub {
  font-size: 0.7rem;
  color: var(--text-muted);
  font-weight: 400;
}
.nav-links {
  display: flex;
  gap: 0.5rem;
  flex: 1;
  margin-left: 1rem;
}
.nav-link {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.5rem 0.875rem;
  color: var(--text-secondary);
  font-size: 0.9rem;
  font-weight: 500;
  border-radius: var(--r-md);
  transition: all var(--t-base);
}
.nav-link svg { width: 18px; height: 18px; }
.nav-link:hover {
  color: var(--text-primary);
  background: var(--bg-elevated);
}
.nav-link.active {
  color: var(--primary-dark);
  background: var(--primary-soft);
}
[data-theme='dark'] .nav-link.active { color: var(--primary-light); }
.nav-right {
  display: flex;
  align-items: center;
  gap: 0.75rem;
}
.theme-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  background: var(--bg-elevated);
  border: 1px solid var(--border-light);
  border-radius: var(--r-pill);
  color: var(--text-secondary);
  cursor: pointer;
  transition: all var(--t-base);
}
.theme-toggle:hover {
  color: var(--cta);
  background: var(--bg-card);
  border-color: var(--cta);
  transform: rotate(15deg);
  box-shadow: var(--glow-cta);
}
.theme-toggle svg {
  width: 18px;
  height: 18px;
}
.nav-meta {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  font-size: 0.75rem;
  color: var(--text-muted);
  padding: 0.25rem 0.75rem;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--r-pill);
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--success);
  box-shadow: 0 0 8px var(--success);
  animation: pulse 2s infinite;
}
@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.4; }
}
@media (max-width: 768px) {
  .navbar-inner { flex-wrap: wrap; gap: 1rem; padding: 0.75rem 1rem; }
  .nav-links { width: 100%; order: 3; }
  .brand-sub { display: none; }
  .nav-meta { display: none; }
}
</style>
