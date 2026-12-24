import { ref } from 'vue'

export const DESIGN_WIDTH = 1440
export const USER_ZOOM_MIN = 0.5
export const USER_ZOOM_MAX = 1.6
export const USER_ZOOM_STEP = 0.1
export const USER_ZOOM_PRESETS = [0.75, 0.9, 1, 1.1, 1.25, 1.5] as const

const BASE_SCALE_MIN = 0.35
const BASE_SCALE_MAX = 1.6
const FINAL_SCALE_MIN = 0.35
const FINAL_SCALE_MAX = 2.0
const STORAGE_KEY = 'platform_user_zoom'

function round2(n: number): number {
  return Math.round(n * 100) / 100
}

function clamp(val: number, min: number, max: number): number {
  if (!Number.isFinite(val)) return 1
  return Math.min(max, Math.max(min, val))
}

function loadSavedZoom(): number {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    if (!raw) return 1
    const parsed = Number(raw)
    if (!Number.isFinite(parsed) || parsed <= 0) return 1
    return round2(clamp(parsed, USER_ZOOM_MIN, USER_ZOOM_MAX))
  } catch {
    return 1
  }
}

export const userZoom = ref<number>(1)
export const baseViewportScale = ref<number>(1)
export const effectiveScale = ref<number>(1)

let initialized = false

export function applyGlobalViewportScale(): void {
  const vw = window.innerWidth || DESIGN_WIDTH
  const vh = window.innerHeight || 900
  const base = Math.max(BASE_SCALE_MIN, Math.min(vw / DESIGN_WIDTH, BASE_SCALE_MAX))
  const finalScale = round2(clamp(base * userZoom.value, FINAL_SCALE_MIN, FINAL_SCALE_MAX))

  baseViewportScale.value = round2(base)
  effectiveScale.value = finalScale

  const root = document.documentElement
  root.style.zoom = String(finalScale)
  root.style.setProperty('--ui-scale', String(finalScale))
  // 用 Math.floor 避免 1px 舍入误差导致页面外层出现伪滚动条
  root.style.setProperty('--app-vh', `${Math.floor(vh / finalScale)}px`)
}

export function setUserZoom(next: number): void {
  const clamped = round2(clamp(next, USER_ZOOM_MIN, USER_ZOOM_MAX))
  userZoom.value = clamped
  try {
    window.localStorage.setItem(STORAGE_KEY, String(clamped))
  } catch {
    /* 浏览器禁用存储时仅保留当前会话效果 */
  }
  applyGlobalViewportScale()
}

export function zoomIn(): void {
  setUserZoom(userZoom.value + USER_ZOOM_STEP)
}

export function zoomOut(): void {
  setUserZoom(userZoom.value - USER_ZOOM_STEP)
}

export function resetZoom(): void {
  setUserZoom(1)
}

export function initViewportScale(): void {
  userZoom.value = loadSavedZoom()
  applyGlobalViewportScale()
  if (!initialized) {
    initialized = true
    window.addEventListener('resize', applyGlobalViewportScale)
  }
}
