<template>
  <div class="comparison">
    <section class="panel">
      <header>
        <div>
          <h2>检验候选规则</h2>
          <p>在同一角色和末步操作下比较两个读数。反例供复核，正式验收需要独立依据。</p>
          <p v-if="missingStorage">有 {{ missingStorage }} 条路径未读库。无法核实初始数据时，不推荐单因素对照。</p>
        </div>
        <label v-if="history.length">历史比较
          <select aria-label="历史比较" :value="selected" @change="restore(Number(($event.target as HTMLSelectElement).value))">
            <option v-if="selected<0" :value="-1">未保存</option>
            <option v-for="(entry,i) in history" :key="i" :value="i">
              {{ entry.spec.action }} · {{ label(entry.spec.left) }} = {{ label(entry.spec.right) }}
            </option>
          </select>
        </label>
      </header>
      <div v-if="!result && data.suggestions.length" class="suggestions">
        <p>同名字段有差异，请先确认业务含义。选择一项可填入比较条件。</p>
        <button v-for="(s,i) in data.suggestions" :key="i" @click="spec={...s.spec}">
          {{ s.spec.action }} · {{ label(s.spec.left) }} 与 {{ label(s.spec.right) }} · {{ s.count }} 处
        </button>
      </div>
      <form @submit.prevent="emit('challenge',{...spec})" @change="selected=-1">
        <label>角色<select v-model="spec.role" aria-label="比较角色" required>
          <option v-for="v in data.roles" :key="v">{{ v }}</option>
        </select></label>
        <label>末步操作<select v-model="spec.action" aria-label="末步操作" required>
          <option v-for="v in data.actions" :key="v">{{ v }}</option>
        </select></label>
        <label>响应范围<select v-model="spec.outcome" aria-label="响应范围">
          <option value="success">成功 · 2xx</option><option value="rejected">失败 · 4xx / 5xx</option>
        </select></label>
        <label>字段 A<select required aria-label="字段 A" v-model="spec.left">
          <option disabled value="">选择字段</option>
          <option v-for="f in data.fields" :key="f.key" :value="f.key">{{ f.label }}</option>
        </select></label>
        <label>应当等于 B<select required aria-label="字段 B" v-model="spec.right">
          <option disabled value="">选择字段</option>
          <option v-for="f in data.fields" :key="f.key" :value="f.key">{{ f.label }}</option>
        </select></label>
        <el-button type="primary" native-type="submit" :loading="busy" :disabled="!ready">查找反例</el-button>
      </form>
      <div v-if="result" aria-live="polite">
        <div class="totals">
          <strong class="counter">{{ result.counterexamples.length }} 条反例</strong>
          <strong>{{ result.support.length }} 条相符</strong>
          <span>{{ result.unknown.length }} 条证据不足</span>
          <span>{{ result.excluded }} 条范围外</span>
        </div>
        <p v-if="!result.counterexamples.length">当前可比记录中未发现反例。样本有限，不能由此确认规则。</p>
        <article v-for="row in result.counterexamples" :key="row.key" class="violation">
          <div><b>{{ describe(row.inputs) || title(row.key) }}</b>
            <p>{{ label(result.spec.left) }} = {{ row.left }}　·　{{ label(result.spec.right) }} = {{ row.right }}</p>
          </div>
          <div>
            <template v-if="row.control">
              <b>仅改「{{ row.control.field }}」 {{ row.control.control }} → {{ row.control.counter }}</b>
              <p>同角色、同流程和相同初始数据。其他隐藏条件待核实。</p>
            </template>
            <span v-else>没有只改一项输入的相符对照</span>
          </div>
          <div class="links">
            <button v-if="row.control" @click="emit('open',row.control.key)">对照 {{ row.control.key }}</button>
            <button @click="emit('open',row.key)">反例 {{ row.key }} ↗</button>
          </div>
        </article>
        <div v-for="r in result.unknown" :key="r.key" class="incomplete">
          <button @click="emit('open',r.key)">{{ r.key }}</button> {{ r.reason }}
        </div>
        <details v-if="result.support.length"><summary>查看相符路径</summary>
          <button v-for="key in result.support" :key="key" @click="emit('open',key)">{{ title(key) }}</button>
        </details>
      </div>
      <p v-else>选择两个含义与单位可比的字段。保存最近 20 组比较，仅使用本组记录。</p>
    </section>

    <div class="panels" v-if="meta.variants">
      <section class="panel">
        <h3>表单联动与弹窗</h3>
        <p>已完成 {{ study.traces.length }} / {{ meta.scheduled }} 条计划路径 · {{ meta.choices.join(' / ') }}</p>
        <p v-if="meta.remaining" class="counter">尚有 {{ meta.remaining }} 条未探测，可提高路径上限重新采集。</p>
        <article v-for="(v,i) in meta.variants" :key="i">
          <strong>{{ describe(v.when) }}</strong>
          <span>{{ v.number.name }} {{ v.number.min }}–{{ v.number.max }} · 步长 {{ v.number.step }}</span>
        </article>
      </section>
      <section class="panel">
        <h3>浏览器拦截 · {{ meta.blocked.length }} 次</h3>
        <p>这些输入没有提交，服务端是否也会拒绝仍待验证。</p>
        <article v-for="(b,i) in meta.blocked" :key="i">
          <strong>{{ describe(b.inputs) }}</strong>
          <span>{{ reasons[b.invalid[0].reason] || b.invalid[0].reason }} · {{ b.posts }} 次提交</span>
        </article>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
import {computed,ref,watch} from 'vue'
const props = defineProps<{study:any,busy:boolean}>()
const emit = defineEmits<{open:[key:string],challenge:[spec:any]}>()
const data = computed(()=>props.study.comparisons)
const meta = computed(()=>props.study.exploration)
const history = computed(()=>data.value.history)
const missingStorage = computed(()=>props.study.traces.filter((t:any)=>t.steps.some((s:any)=>s.storage==='unobserved')).length)
const selected=ref(-1)
const spec = ref<any>({})
const ready = computed(()=>spec.value.left && spec.value.right && spec.value.left!==spec.value.right)
const result = computed(()=>history.value[selected.value])
const reasons:Record<string,string>={valueMissing:'必填缺失',rangeUnderflow:'低于下限',rangeOverflow:'高于上限',stepMismatch:'步长不符'}
const title=(key:string)=>props.study.traces.find((t:any)=>t.key===key)?.title
const describe=(values:any)=>Object.entries(values).map(([k,v])=>k+' '+(v===''?'空值':v)).join(' · ')
const label=(key:string)=>data.value.fields.find((f:any)=>f.key===key)?.label
function restore(i:number) {
  selected.value=i
  spec.value={...history.value[i].spec}
}
watch(data,()=>{
  if(history.value.length) restore(0)
  else spec.value={left:'',right:'',role:data.value.roles[0],action:data.value.actions[0],outcome:'success'}
},{immediate:true})
</script>

<style scoped>
.comparison{display:grid;gap:16px}
.panel{padding:20px 24px;min-width:0}
h2,h3,p{margin:0}h2{font-size:18px}h3{font-size:16px}
p{color:var(--ink-2);font-size:13px;margin:6px 0 0}
header,article,.totals,.links{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
label{display:grid;gap:6px;font-size:13px;min-width:0}
header label{max-width:44%}
form{display:grid;grid-template-columns:1fr 1fr 1.1fr 1.35fr 1.35fr auto;gap:12px;align-items:end;margin:16px 0}
select,button{min-width:0;padding:8px 10px;font:inherit;border-radius:7px;background:var(--fill-2);color:var(--ink);border:1px solid var(--line);cursor:pointer}
option{background:var(--el-bg-color)}
button{color:var(--brand-ink);background:var(--brand-soft);font-size:13px}
.totals{justify-content:flex-start;gap:22px;background:var(--fill-2);border-radius:8px;padding:12px 16px}
.counter{color:var(--el-color-danger)}
.suggestions button{margin:8px 8px 0 0;font-size:12px}
article,.incomplete{border-top:1px solid var(--line);padding:12px 0;font-size:14px;overflow-wrap:anywhere}
.violation>div{flex:1;min-width:200px}.links{justify-content:flex-end}
details,summary{font-size:13px;cursor:pointer}details button{margin:6px 6px 0 0}
.panels{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.panels p{margin-bottom:12px}.panels span{color:var(--ink-2)}
@media(max-width:1150px){form{grid-template-columns:repeat(3,1fr)}}
@media(max-width:760px){.panels{grid-template-columns:1fr}form{grid-template-columns:1fr 1fr}header label{max-width:100%}}
</style>
