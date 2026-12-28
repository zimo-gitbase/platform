<template>
  <div class="flow-evidence">
    <b v-if="cell.summary" class="difference">{{ cell.summary }}</b>
    <TicketCheckpoints v-if="ticket" :steps="steps" :build="cell.build" :decision-ref="cell.decision_ref" :rules="cell.rules" :differences="cell.differences" />
    <details v-else-if="cell.adapter==='walk-recovery' && steps.length===4">
      <summary>{{ shown(cell.decision_ref) }} · {{ shown(cell.build) }} · {{ steps.length }} 步 / {{ list(cell.rules).length }} 项断言</summary>
      <RecoverySteps :steps="steps" />
      <details><summary>完整执行记录</summary><pre>{{ JSON.stringify(steps,null,2) }}</pre></details>
    </details>
    <details v-else>
      <summary>{{ shown(cell.decision_ref) }} · {{ shown(cell.build) }} · {{ steps.length }} 步 / {{ list(cell.rules).length }} 项断言</summary>
      <section v-for="(s,i) in steps" :key="i">
        <strong>{{ i+1 }}. {{ shown(s.action) }} · {{ shown(s.role) }}</strong>
        <div v-if="s.inputs">表单　<span v-for="(v,k) in s.inputs" :key="k">{{ k }} {{ v }}　</span></div>
        <div>页面　{{ shown(s.ui?.text ?? s.ui?.view ?? s.ui?.state) }}</div>
        <div v-if="s.ui?.人数!=null">页面人数 {{ s.ui.人数 }} · 响应人数 {{ shown(s.api?.人数) }}<span v-if="s.reload"> · 刷新人数 {{ shown(s.reload.人数) }}</span></div>
        <div>响应　{{ list(s.requests).map((r:any)=>[r?.path,r?.status ?? r?.http,r?.state].filter(v=>v!=null).join(' ')).join(' / ') || '未观测' }}</div>
        <div v-if="s.ui?.view">页面路径　{{ shown(s.before_ui?.view) }} → {{ s.ui.view }}</div>
        <div v-if="s.log">事件　{{ shown(s.log.event) }} · {{ shown(s.log.state) }}</div>
        <div v-if="s.reload">刷新后　{{ shown(s.reload.state) }}</div>
        <div>状态　{{ shown(s.before?.state) }} → {{ shown(s.db?.state) }}</div>
        <div v-for="(v,k) in s.db" :key="k"><span v-if="k!=='state' && s.before?.[k]!==v">{{ k }}　{{ shown(s.before?.[k]) }} → {{ shown(v) }}</span></div>
        <div v-if="s.db?.refunds!=null">退款　{{ s.db.refunds }} 笔，{{ shown(s.db.refunded) }} 分　净收 {{ shown(s.db.net) }} 分</div>
      </section>
    </details>
  </div>
</template>
<script setup lang="ts">
import {computed} from 'vue'
import RecoverySteps from './RecoverySteps.vue'
import TicketCheckpoints from './TicketCheckpoints.vue'
import {hasTickets,list,shown} from './ticketEvidence.js'
const props=defineProps<{cell:any}>()
const steps=computed(()=>list(props.cell.steps))
const ticket=computed(()=>hasTickets(props.cell.adapter,steps.value))
</script>
<style scoped>
.flow-evidence {font-size:13px;line-height:1.65;overflow-wrap:anywhere}
.difference {display:block;white-space:pre-line;color:var(--danger-ink)}
summary {cursor:pointer;color:var(--brand-ink)}
pre {white-space:pre-wrap;max-height:380px;overflow:auto}
section {padding:8px 0;border-bottom:1px solid var(--line)}
</style>
