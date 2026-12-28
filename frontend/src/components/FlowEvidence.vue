<template>
  <div class="flow-evidence">
    <b v-if="cell.summary" class="difference">{{ cell.summary }}</b>
    <details>
      <summary>{{ cell.decision_ref }} · {{ cell.build }} · {{ cell.steps.length }} 步 / {{ cell.rules.length }} 项断言</summary>
      <section v-for="(s,i) in cell.steps" :key="i">
        <strong>{{ i+1 }}. {{ s.action }} · {{ s.role }}</strong>
        <div v-if="s.inputs">表单　<span v-for="(v,k) in s.inputs" :key="k">{{ k }} {{ v }}　</span></div>
        <div>页面　{{ s.ui.text ?? s.ui.view ?? s.ui.state }}</div>
        <div v-if="s.ui.人数!=null">页面人数 {{ s.ui.人数 }} · 响应人数 {{ s.api.人数 }}<span v-if="s.reload"> · 刷新人数 {{ s.reload.人数 }}</span></div>
        <div>响应　{{ s.requests.map((r:any)=>r.path+' '+(r.status || r.http)+' '+r.state).join(' / ') }}</div>
        <div v-if="s.ui.view">页面路径　{{ s.before_ui.view }} → {{ s.ui.view }}</div>
        <div v-if="s.log">事件　{{ s.log.event }} · {{ s.log.state }}</div>
        <div v-if="s.reload">刷新后　{{ s.reload.state }}</div>
        <div>状态　{{ s.before.state }} → {{ s.db.state }}</div>
        <div v-for="(v,k) in s.db" :key="k"><span v-if="k!=='state' && s.before[k]!==v">{{ k }}　{{ s.before[k] }} → {{ v }}</span></div>
        <div v-if="s.db.refunds!=null">退款　{{ s.db.refunds }} 笔，{{ s.db.refunded }} 分　净收 {{ s.db.net }} 分</div>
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
