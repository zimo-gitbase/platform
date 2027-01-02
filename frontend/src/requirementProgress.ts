// Recommendations describe project data, never the current table filter or test success.
export const steps = [
  { title: '探索产品', detail: '记录关键操作，整理页面模块' },
  { title: '核对需求', detail: '对照证据，明确业务规则和验收标准' },
  { title: '编写用例', detail: '为需求补充正常、异常和边界场景' },
  { title: '执行测试', detail: '在测试计划中运行用例，跟踪缺陷' },
]

type Target = { id: number; code: string; title: string }
type Requirement = Target & {
  status: string
  case_count: number
  needs_review: boolean
  current_active_case_ids: number[]
}
type TestCase = Target & {
  kind: string; status: string; has_code: boolean; last_status: string
  current_script_state?: 'missing' | 'review' | 'ready'
  current_run_status?: string
}

export type Recommendation = {
  step: number
  action: 'archive' | 'review' | 'create' | 'links' | 'script' | 'platform' | 'plan' | 'report'
  reason: string
  label: string
  targets: Target[]
}

export function nextRequirementStep(requirements: Requirement[], cases: TestCase[]): Recommendation | null {
  if (!requirements.length) return null
  const active = requirements.filter(r => r.status === 'active')
  if (!active.length) {
    return { step: 2, action: 'archive', targets: [], label: '查看归档',
      reason: `项目有 ${requirements.length} 条归档需求，暂无启用需求。可先查阅历史，再决定是否新建。` }
  }
  // An older API or a partially loaded list is not evidence of readiness.
  if (active.some(r => typeof r.needs_review !== 'boolean' || !Array.isArray(r.current_active_case_ids))) return null
  const review = active.filter(r => r.needs_review)
  if (review.length) {
    return { step: 2, action: 'review', targets: review, label: '去核对',
      reason: `项目中有 ${review.length} 条启用需求存在复核问题或待澄清内容，请先核对证据和验收条件。` }
  }
  const missing = active.filter(r => !r.case_count)
  if (missing.length) {
    return { step: 3, action: 'create', targets: missing, label: '补充用例',
      reason: `项目中有 ${missing.length} 条启用需求还没有用例。新建时会自动关联所选需求。` }
  }
  const stale = active.filter(r => !r.current_active_case_ids.length)
  if (stale.length) {
    return { step: 3, action: 'links', targets: stale, label: '检查关联',
      reason: `${stale.length} 条启用需求仅关联旧版本或未启用的用例，请核对版本并补充用例。` }
  }
  const ids = new Set(active.flatMap(r => r.current_active_case_ids))
  const linked = cases.filter(c => c.status === 'active' && ids.has(c.id))
  if (!linked.length || linked.length !== ids.size) return null
  if (linked.some(c => !['missing', 'review', 'ready'].includes(c.current_script_state || '') ||
      typeof c.current_run_status !== 'string')) return null
  const failed = linked.filter(c => c.current_run_status === 'failed' || c.current_run_status === 'error')
  if (failed.length) {
    return { step: 4, action: 'report', targets: [], label: '查看测试报告',
      reason: `${failed.length} 条关联用例上次执行失败或异常，请先检查执行结果和相关缺陷。` }
  }
  const noCode = linked.filter(c => ['api', 'ui'].includes(c.kind) && c.current_script_state !== 'ready')
  if (noCode.length) {
    return { step: 3, action: 'script', targets: noCode, label: '准备脚本',
      reason: `${noCode.length} 条关联用例缺少当前版本可用脚本或脚本待复核，请在用例详情中准备、核对代码。` }
  }
  const platform = linked.filter(c => c.current_script_state !== 'ready')
  if (platform.length) {
    return { step: 4, action: 'platform', targets: platform, label: '查看用例',
      reason: `${platform.length} 条关联用例没有计划可执行的脚本，请在用例详情中核对执行方式。` }
  }
  if (linked.every(c => c.current_run_status === 'passed')) {
    return { step: 4, action: 'report', targets: [], label: '查看测试报告',
      reason: '关联用例当前版本的最近执行均有通过记录。请查看项目报告，核实执行范围和遗留缺陷。' }
  }
  return { step: 4, action: 'plan', targets: [], label: '打开测试计划',
    reason: `已为 ${active.length} 条启用需求关联当前版本的用例，尚无完整的当前版本通过记录。请核对测试环境，再选择用例执行。` }
}
