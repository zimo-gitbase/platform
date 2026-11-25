import { t } from './i18n'

export function statusType(s: string): string {
  const map: Record<string, string> = {
    passed: 'success', failed: 'danger', error: 'danger', skipped: 'info',
    running: 'warning', queued: 'info', scheduled: 'primary', finished: 'success',
    new: 'danger', confirmed: 'warning', fixed: 'success', verified: 'success', closed: 'info',
    draft: 'info', active: 'success', needs_review: 'warning', fresh: 'success', stale: 'warning',
    open: 'danger', valid: 'success',
    go: 'success', review: 'warning', block: 'danger',
  }
  return map[s] || 'info'
}
export function statusLabel(s: string): string {
  const known = ['passed', 'failed', 'skipped', 'new', 'confirmed', 'fixed', 'verified', 'closed',
    'draft', 'active', 'needs_review', 'fresh', 'stale', 'open', 'valid']
  if (known.includes(s)) return t(`status.${s}`)
  const extra: Record<string, string> = {
    error: '执行错误',
    running: '运行中',
    queued: '排队中',
    scheduled: '已排期',
    finished: '已完成',
    go: '可发布',
    review: '需复核',
    block: '阻断',
  }
  return extra[s] || s
}

export function severityLabel(s: string): string {
  return ['critical', 'major', 'minor', 'trivial'].includes(s) ? t(`severity.${s}`) : s
}
export function fmtTime(iso: string): string {
  if (!iso) return ''
  return iso.replace('T', ' ').slice(0, 19)
}
