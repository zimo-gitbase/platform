import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { readFileSync, existsSync } from 'fs'
import { resolve } from 'path'

// 后端端口以后端启动脚本写入的端口文件为准（端口被占用时后端会自动顺延，
// 前端代理跟着走，避免后端换了端口、前端还指着旧端口）。
// 切换约定：项目根存在 .api-port（sh start-api.sh 启动 TS 新后端时写入）→ 代理到新后端；
// 不存在 → 用 .backend-port（Django 后端），再不存在用默认 8000。回滚 = 停新后端并删 .api-port 后重启前端。
function backendPort(): number {
  for (const name of ['../.api-port', '../.backend-port']) {
    try {
      const f = resolve(process.cwd(), name)
      if (existsSync(f)) {
        const p = parseInt(readFileSync(f, 'utf8').trim(), 10)
        if (p > 0) return p
      }
    } catch { /* 读不到就试下一个 */ }
  }
  return 8000
}

export default defineConfig({
  plugins: [vue()],
  server: { port: 5173, proxy: { '/api': `http://127.0.0.1:${backendPort()}` } }
})
