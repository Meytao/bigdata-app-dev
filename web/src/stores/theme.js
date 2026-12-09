import { defineStore } from 'pinia'

const STORAGE_KEY = 'bigsys-theme'

function detectInitial() {
  // 1. localStorage 优先
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved === 'light' || saved === 'dark') return saved
  } catch (e) {
    // 隐私模式可能抛错
  }
  // 2. 否则尊重系统偏好
  if (typeof window !== 'undefined' && window.matchMedia) {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  }
  return 'light'
}

function applyTheme(theme) {
  const root = document.documentElement
  root.setAttribute('data-theme', theme)
  // 给 ECharts 准备 CSS 变量快照（图表组件会读这个对象）
  const cs = getComputedStyle(root)
  return {
    text: cs.getPropertyValue('--chart-text').trim(),
    axis: cs.getPropertyValue('--chart-axis').trim(),
    split: cs.getPropertyValue('--chart-split').trim(),
    tooltipBg: cs.getPropertyValue('--chart-tooltip-bg').trim(),
    tooltipBorder: cs.getPropertyValue('--chart-tooltip-border').trim(),
    tooltipText: cs.getPropertyValue('--chart-tooltip-text').trim(),
    primary: cs.getPropertyValue('--primary').trim(),
    textPrimary: cs.getPropertyValue('--text-primary').trim(),
    textSecondary: cs.getPropertyValue('--text-secondary').trim(),
    border: cs.getPropertyValue('--border').trim(),
    bgCard: cs.getPropertyValue('--bg-card').trim(),
  }
}

export const useThemeStore = defineStore('theme', {
  state: () => ({
    theme: 'light',      // 'light' | 'dark'
    colors: {},          // 当前主题的 ECharts 颜色快照
  }),

  actions: {
    init() {
      this.theme = detectInitial()
      this.colors = applyTheme(this.theme)
      // 监听系统主题变化（仅当用户未手动设置时）
      window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', (e) => {
        if (!localStorage.getItem(STORAGE_KEY)) {
          this.set(e.matches ? 'dark' : 'light', false)
        }
      })
    },

    set(theme, persist = true) {
      this.theme = theme
      this.colors = applyTheme(theme)
      if (persist) {
        try {
          localStorage.setItem(STORAGE_KEY, theme)
        } catch (e) {
          // ignore
        }
      }
    },

    toggle() {
      this.set(this.theme === 'light' ? 'dark' : 'light')
    },
  },
})
