import { defineStore } from 'pinia'
import { api } from './api'

export const usePlatformStore = defineStore('platform', {
  state: () => ({
    projects: [] as any[],
    currentId: Number(localStorage.getItem('platform_current_project') || 0) || (null as number | null),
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
    async loadProjects() {
      const r = await api.projects()
      this.projects = r.projects
      if (!this.projects.length) {
        this.currentId = null
        localStorage.removeItem('platform_current_project')
      }
      if (!this.currentId && this.projects.length) this.select(this.projects[0].id)
      if (this.currentId && !this.projects.find((p: any) => p.id === this.currentId) && this.projects.length) {
        this.select(this.projects[0].id)
      }
      this.syncReadonlyBodyClass()
    },
    select(id: number) {
      this.currentId = id
      localStorage.setItem('platform_current_project', String(id))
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
