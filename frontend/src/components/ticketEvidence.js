// Presentation helpers only. Frozen business rules, never these labels, decide a run.
export const UNKNOWN = '未观测'
export const list = value => Array.isArray(value) ? value : []
export const shown = value => value == null || value === '' ? UNKNOWN : String(value)
export const money = value => Number.isSafeInteger(value) ? value + ' 分' : UNKNOWN
export const hasTickets = (adapter, steps) =>
  adapter === 'walk-tickets' || list(steps).some(s => s?.checkpoint && typeof s.checkpoint === 'object')
export const phaseName = phase => ({ sold: '出票', paid: '收款', retry_pending: '等待重投', settled: '重投结束' })[phase] || shown(phase)
export const ackName = outcome => ({ lost_ack: '未收到回执', acknowledged: '已收到回执' })[outcome] || shown(outcome)
export const suit = build => ({'lab://observed':'探索时版本', observed:'探索时版本', 'lab://corrected':'修正版', corrected:'修正版'})[build] || shown(build)

function idOf(r) {
  return typeof r?.request_id === 'string' && r.request_id.trim() ? r.request_id : null
}

function completeReply(r) {
  return Number.isInteger(r?.http) && r.http>=100 && r.http<=599
    && typeof r.result==='string' && r.result.trim()!=='' && typeof r.ticket_id==='string'
}

// Input order is retained within each source. Missing or repeated IDs are not paired.
export function purchasePairs(server, browser) {
  const rows = [], ids = new Map()
  for (const [source, values] of [['server', list(server)], ['browser', list(browser)]]) {
    for (const entry of values) {
      const id = idOf(entry)
      let row = id && ids.get(id)
      if (!row) {
        row = { id, server: [], browser: [] }
        rows.push(row)
        if (id) ids.set(id, row)
      }
      row[source].push(entry || {})
    }
  }
  return rows.map(r => {
    const a = r.server, b = r.browser
    const status = !r.id ? '缺少请求 ID' : a.length>1 || b.length>1 ? 'ID 不唯一'
      : !a.length ? '缺服务端记录' : !b.length ? '缺浏览器响应'
      : !completeReply(a[0]) || !completeReply(b[0]) ? '响应字段不全'
      : ['http','result','ticket_id'].some(k => a[0][k] !== b[0][k]) ? '两端记录不同' : '已对应'
    return {...r,status}
  })
}

export function overlapUS(pairs) {
  if (pairs.length !== 2 || pairs.some(p => p.status !== '已对应')) return null
  const spans = pairs.map(p => p.server[0])
  if (spans.some(s => !Number.isSafeInteger(s.start_us) || !Number.isSafeInteger(s.end_us)
    || s.start_us < 0 || s.end_us <= s.start_us)) return null
  return Math.max(0, Math.min(...spans.map(s=>s.end_us)) - Math.max(...spans.map(s=>s.start_us)))
}

export function purchasesThrough(steps, index) {
  const clicked = list(steps).slice(0,index+1).filter(s => s?.action === '并发购票' || (!s?.action && s?.checkpoint?.phase === 'sold'))
  return clicked.flatMap(s=>list(s.requests))
}

export function evidenceState(step) {
  if (!step || step.storage === 'unobserved' || step.checkpoint?.complete !== true || !step.db) return 'insufficient'
  // Missing projections have no adjudicated cross-layer classification. Keep the raw evidence inspectable.
  return ['observed','conflict','insufficient'].includes(step.consistency?.status) ? step.consistency.status : 'unclassified'
}

// A valid lost acknowledgment is incomplete only as an end state. A later witnessed
// redelivery resolves that earlier uncertainty; do not hide the terminal difference.
export const waitingAck = s => s?.storage!=='unobserved' && s?.checkpoint?.complete===true
  && s?.consistency?.phase==='retry_pending' && s.consistency.ack==='lost_ack'
export function traceState(steps) {
  const rows=list(steps)
  if (!rows.length || rows.some((s,i)=>evidenceState(s)==='insufficient' && (!waitingAck(s) || i===rows.length-1))) return 'insufficient'
  return rows.some(s=>evidenceState(s)==='conflict') ? 'conflict' : rows.some(s=>evidenceState(s)==='unclassified') ? 'unclassified' : 'observed'
}

export function focusStep(steps, differences) {
  const rows = list(steps)
  const failed = list(differences).filter(d=>Number.isInteger(d?.step) && d.step>0 && d.step<=rows.length)
  if (failed.length) return Math.min(...failed.map(d=>d.step))-1
  const unknown = rows.findIndex((s,i)=>evidenceState(s)==='insufficient' && (!waitingAck(s) || i===rows.length-1))
  if (unknown!==-1) return unknown
  const conflict = rows.findIndex(s=>evidenceState(s)==='conflict')
  return conflict!==-1 ? conflict : Math.max(0,rows.length-1)
}
