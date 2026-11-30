import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import 'element-plus/dist/index.css'
import App from './App.vue'
import './styles.css'
import router from './router'

// 全局等比例视口缩放：以 1440px 为设计基准，随窗口大小自动同比例缩小/扩大，保持原有样式与布局不变
const DESIGN_WIDTH = 1440
function applyGlobalViewportScale() {
  const vw = window.innerWidth || DESIGN_WIDTH
  const vh = window.innerHeight || 900
  const scale = Math.max(0.35, Math.min(vw / DESIGN_WIDTH, 1.6))
  const root = document.documentElement
  root.style.zoom = String(scale)
  root.style.setProperty('--ui-scale', String(scale))
  root.style.setProperty('--app-vh', `${Math.ceil(vh / scale)}px`)
}
applyGlobalViewportScale()
window.addEventListener('resize', applyGlobalViewportScale)

const app = createApp(App)
for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(key, component as any)
}
app.use(createPinia()).use(ElementPlus).use(router).mount('#app')
// 首屏启动占位：路由守卫（鉴权探测）跑完后移除，避免白屏
function dismissSplash() {
  const splash = document.getElementById('boot-splash')
  if (!splash) return
  splash.style.opacity = '0'
  window.setTimeout(() => splash.remove(), 240)
}
router.isReady().finally(dismissSplash)
window.setTimeout(dismissSplash, 8000) // 后端长时间无响应也不让占位卡住
