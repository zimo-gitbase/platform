import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import 'element-plus/dist/index.css'
import App from './App.vue'
import './styles.css'
import router from './router'
import { initViewportScale } from './scale'

// 全局等比例视口缩放：以 1440px 为基准，并与用户在「运维」页面设置的缩放倍率叠加
initViewportScale()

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
