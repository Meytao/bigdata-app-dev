<script setup>
import { ref, watch, onBeforeUnmount } from 'vue'

const props = defineProps({
  initialValue: { type: String, default: '' },
  placeholder: { type: String, default: '搜索实体 / 关键词（如：高考、B 站、明星）' },
})
const emit = defineEmits(['search', 'clear'])

const query = ref(props.initialValue)
let debounceTimer = null

// 输入防抖 300ms
watch(query, (val) => {
  if (debounceTimer) clearTimeout(debounceTimer)
  if (!val || !val.trim()) {
    emit('clear')
    return
  }
  debounceTimer = setTimeout(() => {
    emit('search', val.trim())
  }, 300)
})

// 同步外部 initialValue 变化（深链 → ?q=xxx）
watch(() => props.initialValue, (v) => {
  if (v !== query.value) query.value = v
})

const onSubmit = () => {
  if (debounceTimer) clearTimeout(debounceTimer)
  if (query.value && query.value.trim()) {
    emit('search', query.value.trim())
  }
}

const onClear = () => {
  query.value = ''
  if (debounceTimer) clearTimeout(debounceTimer)
  emit('clear')
}

onBeforeUnmount(() => {
  if (debounceTimer) clearTimeout(debounceTimer)
})
</script>

<template>
  <form class="kg-search" @submit.prevent="onSubmit">
    <div class="input-wrap">
      <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <circle cx="11" cy="11" r="7" />
        <path d="m21 21-4.3-4.3" />
      </svg>
      <input
        v-model="query"
        type="text"
        class="input"
        :placeholder="placeholder"
        autocomplete="off"
        spellcheck="false"
      />
      <button
        v-if="query"
        type="button"
        class="clear-btn"
        @click="onClear"
        title="清空"
        aria-label="清空搜索"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M18 6 6 18M6 6l12 12" />
        </svg>
      </button>
    </div>
    <button type="submit" class="submit-btn" :disabled="!query.trim()">
      搜索
    </button>
  </form>
</template>

<style scoped>
.kg-search {
  display: flex;
  gap: 0.5rem;
  align-items: center;
}
.input-wrap {
  position: relative;
  flex: 1;
  display: flex;
  align-items: center;
}
.icon {
  position: absolute;
  left: 12px;
  width: 16px;
  height: 16px;
  color: var(--text-muted);
  pointer-events: none;
}
.input {
  width: 100%;
  padding: 0.625rem 2.5rem 0.625rem 2.25rem;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--r-md);
  color: var(--text-primary);
  font-size: 0.9rem;
  font-family: var(--font-sans);
  transition: all var(--t-base);
}
.input:focus {
  outline: none;
  border-color: var(--primary);
  background: var(--bg-card);
  box-shadow: 0 0 0 3px rgb(59 130 246 / 0.12);
}
.input::placeholder { color: var(--text-muted); }
.clear-btn {
  position: absolute;
  right: 8px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  padding: 0;
  background: transparent;
  border: none;
  color: var(--text-muted);
  border-radius: 50%;
  cursor: pointer;
  transition: all var(--t-base);
}
.clear-btn:hover { color: var(--cta); background: var(--bg-card); }
.clear-btn svg { width: 14px; height: 14px; }

.submit-btn {
  padding: 0.625rem 1.25rem;
  background: var(--primary);
  color: white;
  border: 1px solid var(--primary);
  border-radius: var(--r-md);
  font-size: 0.9rem;
  font-family: var(--font-sans);
  font-weight: 500;
  cursor: pointer;
  transition: all var(--t-base);
}
.submit-btn:hover:not(:disabled) {
  background: var(--primary-dark);
  border-color: var(--primary-dark);
}
.submit-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
</style>
