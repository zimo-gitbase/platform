import { defineStore } from 'pinia'
import { api, getToken } from './api'
import { pruneInvisibleProjectNavigation } from './navigation'

const LAST_PROJ_KEY = 'platform_current_project'
let pendingProjects: Promise<void> | null = null
let projectSessionEpoch = 0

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
    projectsLoading: false,
    projectsError: '',
    // A cached ID is only a preference, not proof of an accessible project.
    currentId: null as number | null,
    healthOk: false,
    archivedProjectEpoch: 0,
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
      projectSessionEpoch++
      pendingProjects = null
      this.projects = []
      this.projectsLoaded = false
      this.projectsLoading = false
      this.projectsError = ''
      this.currentId = null
    },
    async loadProjects() {
      if (pendingProjects) return pendingProjects
      const epoch = projectSessionEpoch
      this.projectsLoading = true
      this.projectsError = ''
      const task = (async () => {
        const r = await api.projects()
        if (epoch !== projectSessionEpoch) return
        if (!Array.isArray(r?.projects)) throw new Error('项目列表返回格式不正确')
        this.projects = r.projects
        this.projectsLoaded = true
        pruneInvisibleProjectNavigation(this.projects.map(p=>p.id))

        if (!this.projects.length) {
          this.currentId = null
          localStorage.removeItem(LAST_PROJ_KEY)
          this.syncReadonlyBodyClass()
          return
        }

        const validIds = new Set(this.projects.map((p: any) => p.id))
        const cachedId = Number(localStorage.getItem(LAST_PROJ_KEY) || 0)
        if (cachedId && validIds.has(cachedId)) {
          this.currentId = cachedId
          this.syncReadonlyBodyClass()
          return
        }

        const dbId = await fetchDbLastProject()
        if (epoch !== projectSessionEpoch) return
        if (this.currentId && validIds.has(this.currentId)) return
        if (dbId && validIds.has(dbId)) {
          this.select(dbId, false)
          return
        }
        this.select(this.projects[0].id, true)
      })()
      pendingProjects = task
      try {
        await task
      } catch (e: any) {
        if (epoch === projectSessionEpoch) {
          this.projectsLoaded = false
          this.projectsError = e?.message || '无法加载项目列表'
          if (!this.currentProject) this.currentId = null
        }
        throw e
      } finally {
        if (pendingProjects === task) pendingProjects = null
        if (epoch === projectSessionEpoch) this.projectsLoading = false
      }
    },
    select(id: number, syncDb = true) {
      if (!this.projects.some(p => p.id === id)) return false
      this.currentId = id
      localStorage.setItem(LAST_PROJ_KEY, String(id))
      if (syncDb) saveDbLastProject(id)
      this.syncReadonlyBodyClass()
      return true
    },
    removeDeletedProject(id: number) {
      this.archivedProjectEpoch++
      // Server-confirmed result only. Remove old ID immediately even if the
      // subsequent list refresh fails; never leave a deleted project selected.
      projectSessionEpoch++
      pendingProjects = null
      this.projectsLoading = false
      this.projects = this.projects.filter(p => p.id !== id)
      if (this.currentId === id || !this.currentProject) {
        if (this.projects.length) this.select(this.projects[0].id)
        else {
          this.currentId = null
          localStorage.removeItem(LAST_PROJ_KEY)
          this.syncReadonlyBodyClass()
        }
      }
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
