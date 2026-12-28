<template>
    <div class="race">
      <b>并发处理重叠 {{ overlap }} ms</b>
      <span v-for="r in requests" :key="r.path">{{ r.path }}　+{{ millis(r.start_us) }}–{{ millis(r.end_us) }} ms　HTTP {{ r.http }}</span>
    </div>
    <div class="scroll">
      <table aria-label="补偿检查点">
        <thead><tr><th>检查点</th><th>响应与投递</th><th>订单状态</th><th>回执 / 分</th><th>实退 / 分</th><th>净收 / 分</th><th>余票</th><th>待确认</th></tr></thead>
        <tbody>
          <tr v-for="(s,i) in steps" :key="i" :class="{drift:s.ui.回执分!==s.db.refunded}">
            <td><b>{{ i+1 }}　{{ s.action }}</b><small>+{{ millis(s.at_us) }} ms</small></td>
            <td>
              <div v-for="r in s.requests" :key="r.path">{{ s.requests.length>1 ? r.path+' · ' : '' }}{{ r.http }} · {{ r.result }}</div>
              <small v-if="s.requests.length===1">{{ s.log.event }} · 已投递 {{ s.db.投递次数 }} 次</small>
            </td>
            <td>{{ s.ui.state }}</td><td>{{ s.ui.回执分 }}</td>
            <td><b>{{ s.db.refunded }}</b> · {{ s.db.refunds }} 笔<small>{{ s.db.流水事件 }}</small></td>
            <td>{{ s.db.net }}</td><td>{{ s.db.stock }}</td><td>{{ s.db.待确认 }}</td>
          </tr>
        </tbody>
      </table>
    </div>
</template>

<script setup lang="ts">
import {computed} from 'vue'
const props=defineProps<{steps:any[]}>()
const requests=computed(()=>props.steps[0].requests)
const millis=(us:number)=>(us/1000).toFixed(3)
const overlap=computed(()=>millis(Math.min(...requests.value.map((r:any)=>r.end_us))-Math.max(...requests.value.map((r:any)=>r.start_us))))
</script>

<style scoped>
.race {display:flex;flex-wrap:wrap;gap:8px 20px;margin-top:10px;font-size:13px;color:var(--ink-2)}
small {display:block;font-size:12px;margin-top:3px;color:var(--ink-2)}
.scroll {overflow:auto;margin-top:12px}
table {width:100%;border-collapse:collapse;text-align:left;white-space:nowrap;font-size:13px}
td,th {padding:7px 10px;border-bottom:1px solid var(--line)} th {background:var(--fill-2);font-weight:500}
.drift td:nth-child(5),.drift td:nth-child(6) {color:var(--el-color-danger)}
.drift {background:color-mix(in srgb,var(--el-color-danger) 10%,transparent)}
</style>
