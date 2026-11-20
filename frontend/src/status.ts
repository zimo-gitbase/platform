import { t } from './i18n'

export function statusType(s: string): string {
  const map: Record<string, string> = {
    passed: 'success', failed: 'danger', skipped: 'info',
    new: 'danger', confirmed: 'warning', fixed: 'success', verified: 'success', closed: 'info',
    draft: 'info', active: 'success', needs_review: 'warning', fresh: 'success', stale: 'warning',
    open: 'danger', valid: 'success',
  }
  return map[s] || 'info'
}
export function statusLabel(s: string): string {
  const known = ['passed', 'failed', 'skipped', 'new', 'confirmed', 'fixed', 'verified', 'closed',
    'draft', 'active', 'needs_review', 'fresh', 'stale', 'open', 'valid']
  return known.includes(s) ? t(`status.${s}`) : s
}

export function severityLabel(s: string): string {
  return ['critical', 'major', 'minor', 'trivial'].includes(s) ? t(`severity.${s}`) : s
}
export function fmtTime(iso: string): string {
  if (!iso) return ''
  return iso.replace('T', ' ').slice(0, 19)
}
