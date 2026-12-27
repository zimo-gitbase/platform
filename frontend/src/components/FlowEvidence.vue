<template>
  <div class="flow-evidence">
    <b v-if="cell.summary" class="difference">{{ cell.summary }}</b>
    <details>
      <summary>{{ cell.decision_ref }} · {{ cell.build }} · {{ cell.steps.length }} 步 / {{ cell.rules.length }} 项断言</summary>
      <section v-for="(s,i) in cell.steps" :key="i">
        <strong>{{ i+1 }}. {{ s.action }} · {{ s.role }}</strong>
        <div>页面　{{ s.ui.text }}</div>
        <div>响应　{{ s.requests.map((r:any)=>r.path+' '+(r.status || r.http)+' '+r.state).join(' / ') }}</div>
        <div>状态　{{ s.before.state }} → {{ s.db.state }}　库存 {{ s.before.stock }} → {{ s.db.stock }}</div>
        <div>退款　{{ s.db.refunds }} 笔，{{ s.db.refunded }} 分　净收 {{ s.db.net }} 分</div>
      </section>
    </details>
  </div>
</template>
<script setup lang="ts">
defineProps<{cell:any}>()
</script>
<style scoped>
.flow-evidence {font-size:13px;line-height:1.65;overflow-wrap:anywhere}
.difference {display:block;white-space:pre-line;color:var(--el-color-danger)}
summary {cursor:pointer;color:var(--brand-ink)}
section {padding:8px 0;border-bottom:1px solid var(--line)}
</style>
