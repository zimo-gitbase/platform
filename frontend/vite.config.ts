import { defineConfig, type ProxyOptions } from 'vite'
import vue from '@vitejs/plugin-vue'
import { readFileSync } from 'fs'
import { resolve } from 'path'
import { ServerResponse } from 'node:http'
import { fileURLToPath } from 'node:url'

const projectRoot = resolve(fileURLToPath(new URL('.', import.meta.url)), '..')
function parsePort(raw: string | undefined): number | null {
  const value = raw?.trim() || ''
  if (!/^\d{1,5}$/.test(value)) return null
  const port = Number(value)
  return port >= 1 && port <= 65535 ? port : null
}
function backendPort(): number {
  // The today branch runs Django. A leftover .api-port from the retired Go
  // preview must not silently send requests (including deletion) to old code.
  const explicit = parsePort(process.env.PLATFORM_DEV_API_PORT)
  if (explicit) return explicit
  const marker = process.env.PLATFORM_DEV_BACKEND === 'go' ? '.api-port' : '.backend-port'
  try {
    const port = parsePort(readFileSync(resolve(projectRoot, marker), 'utf8'))
    if (port) return port
  } catch { /* default localhost port; never follow another stale backend marker */ }
  return process.env.PLATFORM_DEV_BACKEND === 'go' ? 8002 : 8000
}

const apiProxyOptions: ProxyOptions = {
  target: `http://127.0.0.1:${backendPort()}`,
  changeOrigin: true,
  configure(proxy) {
    // Forward only to the currently configured loopback backend. The first
    // listener provides an actionable failure, not Vite's empty synthetic 500.
    proxy.on('error', (_error: Error, _request: unknown, response: unknown) => {
      if (response instanceof ServerResponse && !response.headersSent && !response.writableEnded) {
        response.writeHead(502, {'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'})
        response.end(JSON.stringify({error:'无法连接本地后端，请确认 sh start-dev.sh 已成功启动，再刷新。',code:'backend_unreachable'}))
      }
    })
  },
}

export default defineConfig({
  plugins: [
    vue(),
    {
      name: 'dynamic-backend-port',
      configureServer(server) {
        server.middlewares.use((req, _res, next) => {
          if (req.url?.startsWith('/api')) {
            const latestTarget = `http://127.0.0.1:${backendPort()}`
            if (apiProxyOptions.target !== latestTarget) {
              apiProxyOptions.target = latestTarget
            }
          }
          next()
        })
      },
    },
  ],
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: false,
    proxy: {
      '/api': apiProxyOptions,
    },
  },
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
