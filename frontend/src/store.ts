import { defineStore } from 'pinia'
import { api } from './api'

export const usePlatformStore = defineStore('platform', {
  state: () => ({
    projects: [] as any[],
    currentId: Number(localStorage.getItem('platform_current_project') || 0) || null as number | null,
    healthOk: false,
  }),
  getters: {
    currentProject(state): any {
      return state.projects.find((p: any) => p.id === state.currentId) || null
    },
  },
  actions: {
    async loadProjects() {
      const r = await api.projects()
      this.projects = r.projects
      if (!this.projects.length) { this.currentId = null; localStorage.removeItem('platform_current_project') }
      if (!this.currentId && this.projects.length) this.select(this.projects[0].id)
      if (this.currentId && !this.projects.find((p: any) => p.id === this.currentId) && this.projects.length) {
        this.select(this.projects[0].id)
      }
    },
    select(id: number) {
      this.currentId = id
      localStorage.setItem('platform_current_project', String(id))
    },
    async checkHealth() {
      try { const h = await api.health(); this.healthOk = h.status === 'ok' } catch { this.healthOk = false }
    },
  },
})
