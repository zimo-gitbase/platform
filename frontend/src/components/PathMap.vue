<template>
  <div class="map">
    <section class="panel">
      <header>
        <h2>状态与路径</h2>
        <select v-model="filter" aria-label="筛选角色">
          <option value="">全部角色</option>
          <option v-for="r in roles" :key="r">{{ r }}</option>
        </select>
      </header>
      <p>共 {{ graph.views.length || '未标注' }} 个页面 · {{ graph.nodes.length }} 个状态 · {{ graph.edges.length }} 条已观察转换</p>
      <div class="scroll">
        <table aria-label="状态路径">
          <thead><tr><th>角色</th><th>起点</th><th>操作</th><th>到达</th><th>响应</th></tr></thead>
          <tbody><tr v-for="(e,i) in rows" :key="i">
            <td>{{ e.role }}</td>
            <td><small>S{{ e.from }}</small> {{ e.source }}</td>
            <td><button @click="emit('open',e.key)">{{ e.action }} →</button></td>
            <td><small>S{{ e.to }}</small> {{ e.target }}</td>
            <td :class="{warn: e.status>=400}">{{ e.status }}</td>
          </tr></tbody>
        </table>
      </div>
      <small>选择操作查看实际经过的步骤。同一页面可能因角色、数据、按钮或状态不同而出现多次。</small>
    </section>
    <aside>
      <section class="panel" v-if="study.adapter==='import' && graph.missing.length">
        <h2>未观察到操作的控件 · {{ graph.missing.length }}</h2>
        <p>只比较同角色、同视图和同一数据状态。控件出现不能证明点击效果。</p>
        <article v-for="(g,i) in graph.missing.slice(0,shown)" :key="i">
          <small>S{{ g.id }} · {{ g.role }} · {{ g.view }} · {{ g.state }} · {{ g.reason }}</small>
          <div class="row"><strong>{{ g.action }}</strong>
            <button :disabled="busy" @click="emit('hypothesis',i)">建立未验证假设</button>
          </div>
        </article>
        <button v-if="graph.missing.length>shown" @click="shown+=10">更多控件</button>
      </section>
      <section class="panel">
        <h2>待核实的差异 · {{ graph.findings.length }}</h2>
        <p v-if="!graph.findings.length">现有记录里没有可比较的差异。可补充其他前置条件与角色。</p>
        <article v-for="(f,i) in graph.findings" :key="i">
          <strong :class="{warn:f.kind!=='角色差异'}">{{ f.kind }}</strong>
          <p>{{ f.question }}</p>
          <button v-for="r in f.refs" :key="r.key+'-'+r.step" @click="emit('open',r.key)">{{ r.key }} · 第 {{ r.step }} 步 ↗</button>
        </article>
      </section>
      <section class="panel" v-if="study.adapter==='walk-tickets'">
        <h2>票务路径覆盖</h2>
        <p>已采集 {{ study.traces.length }} / 4 条预设路径。完整路径从并发购票走到退款重投，较短路径用于单独复核中途的状态。需要更多路径时，可从「自主探索」重新选择路径上限。</p>
      </section>
      <section class="panel" v-else-if="meta?.gaps">
        <h2>未探索操作 · {{ meta.gaps.length }}</h2>
        <p>初始深度 {{ meta.depth }} 步，上限 {{ meta.limit }} 条。禁用和同名操作不执行。补探最多 6 步，每组最多 32 条路径。</p>
        <article v-for="(g,i) in meta.gaps" :key="i">
          <small>{{ g.role }} · {{ g.path.join(' → ') || '起点' }}</small>
          <div class="row">
            <strong>{{ g.action }}</strong><span>{{ g.reason }}</span>
            <button v-if="g.path.length<6 && ['路径上限','深度上限','时间上限'].includes(g.reason)"
                    :disabled="busy || study.traces.length>=32" @click="emit('expand',i)">继续探索 ↗</button>
          </div>
        </article>
      </section>
    </aside>
  </div>
</template>
<script setup lang="ts">
import { computed,ref } from 'vue'
const props = defineProps<{study:any,busy:boolean}>()
const emit = defineEmits<{ open:[key:string],expand:[index:number],hypothesis:[index:number] }>()
const shown = ref(10)
const graph = computed(()=>props.study.graph)
const meta = computed(()=>props.study.exploration)
const filter = ref('')
const roles = computed(()=>Array.from(new Set<string>(graph.value.nodes.map((n:any)=>n.role))))
const rows = computed(()=>graph.value.edges.filter((e:any)=>!filter.value || e.role===filter.value))
</script>
<style scoped>
.map{display:grid;grid-template-columns:minmax(0,1.7fr) minmax(300px,1fr);gap:16px;align-items:start}
.panel{padding:22px;min-width:0}aside{display:grid;gap:14px}
header,.row{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
h2{font-size:17px;margin:0}p{margin:7px 0;color:var(--ink-2);font-size:13px}
.scroll{overflow:auto;margin:16px 0;max-height:610px}
table{width:100%;border-collapse:collapse;text-align:left;font-size:13px}
th,td{padding:10px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{position:sticky;top:0;background:var(--el-bg-color);color:var(--ink-2)}
button,select{font:inherit;padding:5px 9px;border-radius:6px;border:1px solid var(--line);cursor:pointer}
button{background:var(--brand-soft);color:var(--brand-ink);margin:0 4px 3px 0;font-size:12px}
button:disabled{opacity:.5;cursor:default}select{color:var(--ink);background:var(--el-bg-color)}
small,.row span{font-size:12px;color:var(--ink-2)}
article{border-top:1px solid var(--line);margin-top:10px;padding-top:10px;overflow-wrap:anywhere}
article strong{font-size:13px}.warn{color:var(--el-color-warning)}
@media(max-width:1050px){.map{grid-template-columns:1fr}}
</style>
