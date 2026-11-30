import { defineStore } from 'pinia'
import { api, getToken } from './api'

const LAST_PROJ_KEY = 'platform_current_project'

async function fetchDbLastProject(): Promise<number | null> {
  try {
    const token = getToken()
    const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {}
    const resp = await fetch('/api/auth/last-project', { headers })
    if (!resp.ok) return null
    const d = await resp.json()
    return d?.project_id ? Number(d.project_id) : null
  } catch {
    return null
  }
}

function saveDbLastProject(id: number) {
  try {
    const token = getToken()
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    }
    fetch('/api/auth/last-project', {
      method: 'POST',
      headers,
      body: JSON.stringify({ project_id: id }),
    }).catch(() => {})
  } catch {
    /* ignore */
  }
}

export const usePlatformStore = defineStore('platform', {
  state: () => ({
    projects: [] as any[],
    projectsLoaded: false,
    currentId: Number(localStorage.getItem(LAST_PROJ_KEY) || 0) || (null as number | null),
    healthOk: false,
  }),
  getters: {
    currentProject(state): any {
      return state.projects.find((p: any) => p.id === state.currentId) || null
    },
    currentRole(): string {
      return (this as any).currentProject?.role || 'owner'
    },
    canWrite(): boolean {
      const p = (this as any).currentProject
      if (!p) return true
      if (typeof p.can_write === 'boolean') return p.can_write
      return ['owner', 'admin', 'tester'].includes(p.role || 'owner')
    },
  },
  actions: {
    syncReadonlyBodyClass() {
      if (typeof document !== 'undefined') {
        document.body.classList.toggle('is-readonly-role', !this.canWrite)
      }
    },
    resetSessionState() {
      this.projects = []
      this.projectsLoaded = false
      this.currentId = null
    },
    async loadProjects() {
      const r = await api.projects()
      this.projects = Array.isArray(r?.projects) ? r.projects : []
      this.projectsLoaded = true

      if (!this.projects.length) {
        this.currentId = null
        localStorage.removeItem(LAST_PROJ_KEY)
        this.syncReadonlyBodyClass()
        return
      }

      const validIds = new Set(this.projects.map((p: any) => p.id))
      // 1. 优先查本地缓存
      const cachedId = Number(localStorage.getItem(LAST_PROJ_KEY) || 0)
      if (cachedId && validIds.has(cachedId)) {
        this.currentId = cachedId
        this.syncReadonlyBodyClass()
        return
      }

      // 2. 本地缓存没有或已失效，查数据库记录
      const dbId = await fetchDbLastProject()
      if (dbId && validIds.has(dbId)) {
        this.select(dbId, false)
        return
      }

      // 3. 都没有则默认选中创建的第一个项目，并写入本地缓存与数据库
      this.select(this.projects[0].id, true)
    },
    select(id: number, syncDb = true) {
      this.currentId = id
      localStorage.setItem(LAST_PROJ_KEY, String(id))
      if (syncDb) saveDbLastProject(id)
      this.syncReadonlyBodyClass()
    },
    async checkHealth() {
      try {
        const h = await api.health()
        this.healthOk = h.status === 'ok'
      } catch {
        this.healthOk = false
      }
    },
  },
})
