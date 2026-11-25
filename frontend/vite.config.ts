import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { readFileSync, existsSync } from 'fs'
import { resolve } from 'path'

function backendPort(): number {
  for (const name of ['../.api-port', '../.backend-port']) {
    try {
      const f = resolve(process.cwd(), name)
      if (existsSync(f)) {
        const p = parseInt(readFileSync(f, 'utf8').trim(), 10)
        if (p > 0) return p
      }
    } catch {
      /* 读不到就试下一个 */
    }
  }
  return 8000
}

export default defineConfig({
  plugins: [vue()],
  server: { port: 5173, proxy: { '/api': `http://127.0.0.1:${backendPort()}` } },
  build: {
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules')) {
            if (id.includes('@element-plus/icons-vue')) return 'vendor-icons'
            if (id.includes('element-plus')) return 'vendor-element'
            if (id.includes('vue') || id.includes('pinia')) return 'vendor-vue'
            return 'vendor-libs'
          }
        },
      },
    },
  },
})
