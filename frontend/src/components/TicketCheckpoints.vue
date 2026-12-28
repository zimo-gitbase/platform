<template>
  <section class="ticket" aria-label="跨模块检查点">
    <header class="ticket-head">
      <div><span class="eyebrow">票务 / 跨模块证据</span><h3>跨模块检查点</h3></div>
      <span class="pill build" v-if="build || step?.checkpoint?.build">{{ suit(build || step.checkpoint.build) }}</span>
    </header>
    <p v-if="!rows.length" class="notice">证据不足：本次没有可读取的步骤。</p>
    <template v-else>
      <div v-if="formal" class="oracle">
        <b>独立判定依据 · {{ shown(decisionRef) }}</b>
        <span>{{ list(rules).length }} 项冻结断言。{{ diffs.length ? '选择偏差步骤可对照预期与实测。' : '本次重放未报告冻结断言差异；未断言的字段不在通过范围内。' }}</span>
      </div>
      <p v-else class="intro">先看哪一步发生变化，再循请求 ID 或退款事件核对原始记录。实测不等于业务预期。</p>

      <div class="hscroll" tabindex="0" role="group" aria-label="步骤时间线，可横向滚动">
        <table aria-label="票务检查点" class="timeline">
          <thead><tr><th>步骤</th><th>页面退款凭证</th><th>数据库退款</th><th>证据状态</th></tr></thead>
          <tbody><tr v-for="(s,i) in rows" :key="i" :class="{current:i===index}">
            <th scope="row"><button type="button" :aria-pressed="i===index" @click="index=i"><span class="n">{{ i+1 }}</span>{{ shown(s?.action || s?.title) }}</button></th>
            <td>{{ money(s?.ui?.receipt_cents) }}</td>
            <td>{{ dbCount(s,'refund_count') }} · {{ money(db(s)?.refund_cents) }}</td>
            <td><span class="pill" :class="stateClass(s,i)">{{ stateLabel(s,i) }}</span></td>
          </tr></tbody>
        </table>
      </div>

      <div v-if="step" class="step-detail">
        <div class="subhead"><h4>第 {{ index+1 }} 步 · {{ shown(step.action || step.title) }}</h4>
          <span>{{ phaseName(cp?.phase) }} · {{ shown(step.role) }}</span></div>
        <div v-if="state==='insufficient'" class="notice">
          <template v-if="waitingAck(step)"><b>待回执</b> · 已有入账证据，最终退款结果尚未观察到。</template>
          <template v-else><b>证据不足</b> · {{ cp?.reason || (step.storage==='unobserved' ? '没有独立读库记录。' : '不能完整核对本步骤。') }}
          缺失不是零值，也不能证明业务通过或失败。</template>
        </div>
        <div v-else-if="state==='conflict'" class="notice issue"><b>待复核差异</b> · 以下是观察到的跨层差异，不是独立业务规则。</div>
        <ul v-if="list(step.consistency?.reasons).length" class="reasons">
          <li v-for="(reason,n) in step.consistency.reasons" :key="n">{{ reason }}</li>
        </ul>
        <div v-if="checks.length" class="rulebox">
          <b>本步冻结断言</b>
          <div v-for="(r,n) in checks" :key="n" class="check">
            <code>{{ r.field }}</code><span>预期 {{ shown(r.expected) }}</span>
            <span v-if="r.diff" class="different">实测 {{ r.diff.missing?'字段缺失':shown(r.diff.actual) }}</span>
            <span v-else>实测 {{ shown(fieldValue(step,r.field)) }}</span>
          </div>
        </div>
        <div class="metrics">
          <div><span>出票 / 余票</span><b>{{ shown(db(step)?.tickets) }} / {{ shown(db(step)?.remaining) }}</b></div>
          <div><span>支付入账</span><b>{{ money(db(step)?.paid_cents) }}</b></div>
          <div><span>退款凭证 · 刷新后</span><b>{{ money(step.reload?.receipt_cents) }}</b></div>
          <div><span>持久化回执</span><b>{{ money(db(step)?.receipt_cents) }}</b></div>
          <div><span>退款流水合计</span><b>{{ money(db(step)?.refund_cents) }}</b></div>
        </div>
        <p class="receipt">当前页面：{{ shown(step.ui?.text || step.ui?.state) }}<span v-if="step.reload"> · 刷新后 {{ shown(step.reload.text || step.reload.state) }}</span></p>

        <p v-if="cp?.phase!=='sold' && list(step.requests).length" class="receipt">
          本步浏览器响应：<span v-for="(r,j) in step.requests" :key="j"><code>{{ shown(r?.path) }}</code>
          HTTP {{ shown(r?.http) }} · {{ shown(r?.result) }}<template v-if="r?.event_id"> · 事件 {{ r.event_id }}</template><template v-if="r?.amount_cents!=null"> · {{ money(r.amount_cents) }}</template></span>
        </p>
        <details :open="cp?.phase==='sold'" class="drawer" :key="'buyers-'+index">
          <summary>并发购票请求 <span>服务端重叠时间：{{ overlap===null ? '未核实' : overlap+' µs' }}</span></summary>
          <p>按请求 ID 匹配浏览器响应与服务端记录，不按返回顺序配对。区间为同一服务端时钟的相对微秒；正交集才表明处理时间有重叠。哪位买家成交可能随执行变化，不应据此固定赢家或状态码顺序。</p>
          <div v-if="pairs.length" class="hscroll" tabindex="0" role="group" aria-label="购票请求详情，可横向滚动">
            <table aria-label="并发请求与响应"><thead><tr><th>请求 ID</th><th>浏览器响应</th><th>服务端记录</th><th>服务端时间区间（µs）</th><th>对应关系</th></tr></thead>
              <tbody><tr v-for="(pair,p) in pairs" :key="p">
                <th scope="row"><code>{{ shown(pair.id) }}</code></th>
                <td><div v-for="(r,j) in pair.browser" :key="j">{{ response(r) }}</div><span v-if="!pair.browser.length">未观测</span></td>
                <td><div v-for="(r,j) in pair.server" :key="j">{{ response(r) }}</div><span v-if="!pair.server.length">未观测</span></td>
                <td><div v-for="(r,j) in pair.server" :key="j">{{ shown(r.start_us) }} → {{ shown(r.end_us) }}</div><span v-if="!pair.server.length">未观测</span></td>
                <td>{{ pair.status }}</td>
              </tr></tbody></table>
          </div>
          <p v-else>未取得可配对的购票请求。</p>
        </details>
        <details :open="cp?.phase!=='sold' && cp?.phase!=='paid'" class="drawer" :key="'events-'+index">
          <summary>退款事件 <span>{{ cp?.event_id || '尚无可核对的事件 ID' }}</span></summary>
          <p>回执和实际入账分别记录。未收到回执，不代表退款未入账。</p>
          <div class="event-grid">
            <div>
              <h5>投递记录</h5>
              <ul v-if="list(cp?.deliveries).length" class="ledger">
                <li v-for="(d,k) in cp.deliveries" :key="k"><div><b>第 {{ shown(d?.attempt) }} 次 · {{ ackName(d?.outcome) }}</b><code>事件 {{ shown(d?.event_id) }}</code></div><span>{{ money(d?.amount_cents) }}</span></li>
              </ul>
              <p v-else>{{ noRows('deliveries') }}</p>
            </div>
            <div>
              <h5>退款流水</h5>
              <ul v-if="list(cp?.refund_entries).length" class="ledger">
                <li v-for="(e,k) in cp.refund_entries" :key="k"><div><b>流水 {{ shown(e?.entry_id) }}</b><code>事件 {{ shown(e?.event_id) }}</code></div><span>{{ money(e?.amount_cents) }}</span></li>
              </ul>
              <p v-else>{{ noRows('refund_entries') }}</p>
            </div>
          </div>
        </details>
        <details class="drawer" :key="'raw-'+index">
          <summary>原始检查点 <span>本步请求、页面、刷新与持久化读数</span></summary>
          <pre>{{ JSON.stringify(step,null,2) }}</pre>
        </details>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { UNKNOWN, list, shown, money, suit, phaseName, ackName, purchasePairs, purchasesThrough, overlapUS, evidenceState, waitingAck, focusStep } from './ticketEvidence.js'
const props=defineProps<{steps:any[],build?:string,decisionRef?:string,rules?:any[],differences?:any[]}>()
const rows=computed(()=>list(props.steps))
const diffs=computed(()=>list(props.differences))
const formal=computed(()=>Array.isArray(props.rules) && Array.isArray(props.differences))
const index=ref(0)
watch([()=>props.steps,()=>props.differences],()=>{ index.value=focusStep(rows.value,diffs.value) },{immediate:true})
const step=computed(()=>rows.value[index.value]), cp=computed(()=>step.value?.checkpoint)
const state=computed(()=>evidenceState(step.value))
const pairs=computed(()=>purchasePairs(cp.value?.requests,purchasesThrough(rows.value,index.value)))
const overlap=computed(()=>overlapUS(pairs.value))
const checks=computed(()=>list(props.rules).filter(r=>r?.step===index.value+1)
  .map(r=>({...r,diff:diffs.value.find(d=>d?.step===r.step && d.field===r.field)})))
function db(s:any){ return s?.storage==='unobserved' ? undefined : s?.db }
function dbCount(s:any,k:string){ const n=db(s)?.[k]; return Number.isSafeInteger(n) ? n+' 笔' : UNKNOWN }
function noRows(field:string){return state.value!=='insufficient' && Array.isArray(cp.value?.[field]) ? '截至本步，已读记录为 0 条。' : '未取得完整记录。'}
function response(r:any){
  const ticket = r.ticket_id === '' ? '无票号' : '票号 '+shown(r.ticket_id)
  return 'HTTP '+shown(r.http)+' · '+shown(r.result)+' · '+ticket
}
function fieldValue(s:any,path:string){const [layer,key]=(path || '').split('.'); return s?.[layer]?.[key]}
function stateClass(s:any,i:number){
  if(evidenceState(s)==='insufficient' && !waitingAck(s))return 'insufficient'
  if(formal.value && diffs.value.some(d=>d?.step===i+1)) return 'failed'
  return evidenceState(s)
}
function stateLabel(s:any,i:number){
  const kind=stateClass(s,i)
  return kind==='insufficient' ? (waitingAck(s)?'待回执 · 最终状态未知':'证据不足') : kind==='failed' ? '冻结断言偏差' : kind==='conflict' ? '待复核差异'
    : formal.value ? (list(props.rules).some(r=>r?.step===i+1) ? '所列断言无差异' : '本步未设断言')
    : kind==='unclassified' ? '未分类观察' : '待独立判定'
}
</script>

<style scoped>
.ticket{min-width:0;text-align:left;line-height:1.55;font-size:13px;margin:10px 0 16px;color:var(--ink);white-space:normal}
.ticket-head,.subhead{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.eyebrow{display:block;color:var(--brand-ink);font-size:11px;font-weight:650;letter-spacing:.08em}
h3,h4,h5{color:var(--ink);margin:0;line-height:1.45}h3{font-size:19px}h4{font-size:15px}h5{font-size:13px}
.intro,.receipt,.drawer p,.subhead>span{color:var(--ink-2);margin:5px 0 9px}
.pill{display:inline-block;font-size:11px;border-radius:5px;padding:2px 6px;background:var(--fill-2);color:var(--ink-2);white-space:nowrap}
.pill.conflict,.notice.issue{background:var(--warn-soft);color:var(--warn-ink)}.pill.failed,.different{background:var(--danger-soft);color:var(--danger-ink)}
.pill.insufficient{border:1px dashed var(--ink-3)}.build{color:var(--brand-ink);background:var(--brand-soft)}
.hscroll{overflow-x:auto;border:1px solid var(--line);border-radius:8px;margin:8px 0;max-width:100%}
table{border-collapse:collapse;width:100%;font-size:12px;text-align:left}th,td{padding:7px 9px;text-align:left;vertical-align:top;line-height:1.5}
th{font-weight:600}thead{background:var(--fill-2);color:var(--ink-2)}tbody tr+tr{border-top:1px solid var(--line)}.current{background:var(--brand-soft)}
.timeline td{white-space:nowrap}.timeline button{display:inline-flex;align-items:baseline;gap:7px;padding:4px 2px;min-height:28px;font:inherit;font-weight:600;color:var(--brand-ink);background:none;border:none;border-radius:3px;cursor:pointer;text-align:left;white-space:nowrap}
.n{font-size:11px;font-variant-numeric:tabular-nums}.timeline button[aria-pressed=true]{text-decoration:underline;text-underline-offset:3px}
button:focus-visible,summary:focus-visible,.hscroll:focus-visible{outline:2px solid var(--brand-ink);outline-offset:-2px}
.step-detail{border-inline-start:3px solid var(--line);padding-inline-start:12px;margin-top:16px}
.metrics,.event-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,115px),1fr));gap:8px;margin:8px 0}
.metrics>div,.oracle,.rulebox,.notice{background:var(--fill-2);padding:8px 10px;border-radius:6px}
.metrics span,.metrics b,.oracle span,.ledger code{display:block}.metrics span{font-size:11px;color:var(--ink-2)}.metrics b{font-size:14px;font-variant-numeric:tabular-nums}
.oracle,.rulebox,.notice{margin:8px 0}.oracle span{color:var(--ink-2);font-size:12px}.notice,.reasons{font-size:12px}.reasons{padding-left:18px}
.check{display:flex;gap:10px;flex-wrap:wrap}.different{padding:0 4px}.drawer{border-top:1px solid var(--line);padding:8px 0}
summary{color:var(--brand-ink);cursor:pointer;font-weight:600}summary span{font-weight:400;color:var(--ink-2);margin-inline-start:6px;font-size:12px}
.event-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,185px),1fr))}.ledger{list-style:none;margin:4px 0;padding:0}
.ledger li{border-top:1px solid var(--line);display:flex;justify-content:space-between;gap:5px;padding:5px 0}.ledger li>span{white-space:nowrap}
.ledger code,code{overflow-wrap:anywhere;font-family:ui-monospace,monospace;font-size:11px}.ledger code{color:var(--ink-2)}
pre{white-space:pre-wrap;overflow-wrap:anywhere;overflow:auto;max-height:300px;margin:8px 0;background:var(--fill-2);padding:10px;border-radius:6px;font:12px/1.5 ui-monospace,monospace}
@media(max-width:680px){.step-detail{padding-inline-start:8px}.timeline td,.timeline th{padding:6px}.timeline button{white-space:normal}.subhead{gap:2px}}
</style>
