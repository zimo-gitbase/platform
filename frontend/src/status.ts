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
  const map: Record<string, string> = {
    passed: '通过', failed: '失败', skipped: '跳过',
    new: '新建', confirmed: '已确认', fixed: '已修复', verified: '已验证', closed: '已关闭',
    draft: '草稿', active: '生效', needs_review: '待复核', fresh: '最新', stale: '已过期',
    open: '未关闭', valid: '有效',
  }
  return map[s] || s
}

export function severityLabel(s: string): string {
  const map: Record<string, string> = { critical: '致命', major: '严重', minor: '一般', trivial: '轻微' }
  return map[s] || s
}
export function fmtTime(iso: string): string {
  if (!iso) return ''
  return iso.replace('T', ' ').slice(0, 19)
}
