import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import { useThemeStore } from './stores/theme'
import './style.css'

const app = createApp(App)
const pinia = createPinia()
app.use(pinia)
app.use(router)

// 在挂载前初始化主题（防止页面闪一下）
const themeStore = useThemeStore()
themeStore.init()

app.mount('#app')
