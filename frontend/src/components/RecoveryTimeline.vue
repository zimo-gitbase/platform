<template>
  <section v-if="local" class="panel">
    <header>
      <h2>末票争抢与退款补偿</h2>
      <span class="muted">本机隔离样例 · 每组从一张余票开始</span>
    </header>
    <div class="schedules">
      <button v-for="(t,i) in study.traces" :key="t.key" :aria-pressed="i===selected" @click="selected=i">
        <b>{{ t.title }}</b>
        <small :class="{warn:t.assessment.conflicts.length}">{{ t.assessment.conflicts.length ? '证据冲突' : '未见跨层冲突' }}
          · 待确认 {{ t.steps.at(-1).db.待确认 }} 条</small>
      </button>
    </div>
    <RecoverySteps :steps="active.steps" />
    <footer>
      <span :class="active.assessment.conflicts.length?'warn':'muted'">{{ active.assessment.conflicts.length ? '回执与账本出现分歧，请核查同一事件的投递和入账次数。' : active.proposal.question }}</span>
      <button class="link" @click="emit('open',active.key)">查看流程与风险 →</button>
    </footer>
  </section>
  <section class="panel">
    <header>
      <h2>连续检查点核对</h2>
      <select v-if="history.length" aria-label="过往核对" v-model="index" @change="restore">
        <option v-for="(h,n) in history" :key="n" :value="n">{{ n===0?'最近':'历史' }} · {{ describe(h.spec) }}</option>
      </select>
    </header>
    <p>每条路径按步骤编号独立核对。请先确认各路径的检查点含义相同。结果只描述采样时刻，不能证明期间持续一致或满足时限。</p>
    <form @submit.prevent="submit">
      <label>观察字段
        <select v-model="choice" aria-label="观察字段" required @change="other='';expected=''">
          <option disabled value="">选择字段</option>
          <option v-for="(f,i) in fields" :value="i" :key="i">{{ f.label }} · {{ f.numeric?'整数':'文本' }}</option>
        </select>
      </label>
      <label>核对方式
        <select v-model="mode" aria-label="核对方式">
          <option value="constant">独立预期</option><option value="pair">另一字段</option>
        </select>
      </label>
      <label v-if="mode==='constant'">每步预期
        <input v-if="field?.numeric" v-model.number="expected" aria-label="每步预期" type="number" placeholder="填写整数" required>
        <input v-else v-model="expected" aria-label="每步预期" maxlength="120" placeholder="填写文本" required>
      </label>
      <label v-else>对照字段
        <select v-model="other" aria-label="对照字段" required>
          <option disabled value="">选择字段</option>
          <option v-for="f in others" :value="f.field" :key="f.field">{{ f.label }}</option>
        </select>
      </label>
      <label>从第几步<input v-model.number="by" aria-label="起始步骤" type="number" min="1" max="19" required></label>
      <label>到第几步<input v-model.number="through" aria-label="结束步骤" type="number" :min="Number(by)+1" max="20" required></label>
      <el-button native-type="submit" type="primary" :disabled="busy">核对时序</el-button>
    </form>
    <template v-if="current">
      <p class="summary"><b>已保存</b>　{{ describe(current.spec) }}　·　仅供复核，不计入执行结果</p>
      <div v-for="(r,n) in current.rows" :key="r.key" class="result">
        <button class="link" @click="emit('open',r.key)">{{ study.traces[n].title }} ↗</button>
        <b :class="r.status">{{ labels[r.status] }}</b>
        <div class="samples">
          <span v-for="s in r.samples" :key="s.step" :class="{warn:s.match===false}">
            #{{ s.step }}　{{ display(s.left) }} {{ s.match==null?'?':s.match?'=':'≠' }} {{ display(s.right) }}<small v-if="s.reason">{{ s.reason }}</small>
          </span>
        </div>
      </div>
      <small>证据不足包括步骤不全、字段缺失或类型变化或回执尚未到达。只保存最近 20 组条件。{{ study.adapter!=='import'?'手工预期覆盖末步且读数完整时，可在评审中加入断言。':'导入数据仅作离线对照。' }}</small>
    </template>
  </section>
</template>

<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import RecoverySteps from './RecoverySteps.vue'
const props=defineProps<{study:any,busy:boolean}>()
const emit=defineEmits<{open:[key:string],check:[spec:any]}>()
const local=computed(()=>props.study.adapter==='walk-recovery')
const selected=ref(0), active=computed(()=>props.study.traces[selected.value])
const labels:Record<string,string>={stable:'各点符合',relapse:'符合后偏离',absent:'均未符合',late:'延迟符合',unknown:'证据不足'}
const history=computed(()=>props.study.timeline.history)
const index=ref(0),current=computed(()=>history.value[index.value])
const fields=computed(()=>props.study.timeline.fields)
const choice=ref<number|''>(''),field=computed(()=>fields.value[choice.value])
const mode=ref('constant'), other=ref(''), expected=ref<number|string>('')
const by=ref(local.value?3:1),through=ref(local.value?4:2)
const others=computed(()=>fields.value.filter((x:any)=>x.numeric===field.value?.numeric && x.field!==field.value?.field))
const display=(v:unknown)=>v==null?'缺失':JSON.stringify(v)
const describe=(s:any)=>'第 '+s.by+'–'+s.through+' 步 · '+s.field+' = '+(s.other ?? display(s.expected))
function restore(){
  const s=current.value?.spec
  if(!s)return
  choice.value=fields.value.findIndex((f:any)=>f.field===s.field && (s.other || f.numeric===(typeof s.expected==='number')))
  mode.value=s.other?'pair':'constant'
  other.value=s.other??''
  expected.value=s.expected??''
  by.value=s.by
  through.value=s.through
}
watch(history,()=>{index.value=0;restore()},{immediate:true})
function submit(){
  if(!field.value || props.busy)return
  emit('check',{field:field.value.field,by:by.value,through:through.value,
    ...(mode.value==='pair'?{other:other.value}:{expected:expected.value})})
}
</script>

<style scoped>
.panel {padding:18px 22px;margin-bottom:14px;font-variant-numeric:tabular-nums}
header,footer,.samples {display:flex;align-items:center;flex-wrap:wrap;gap:8px 20px}
header,footer {justify-content:space-between} footer {margin-top:10px}
h2 {margin:0;font-size:18px} p,small,.muted {color:var(--ink-2);font-size:13px}
small {display:block;font-size:12px;margin-top:3px}
button,select,input {font:inherit;color:inherit;background:var(--fill-2);border:1px solid var(--line);border-radius:7px;padding:7px 10px;max-width:100%;min-width:0}
select,button {cursor:pointer} option {background:var(--el-bg-color);color:var(--ink)}
.schedules {display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:14px 0}
button {text-align:left;padding:10px 13px}
button[aria-pressed=true] {background:var(--brand-soft);border-color:var(--brand);color:var(--brand-ink)}
.link {padding:2px 0;background:none;border:none;color:var(--brand-ink);overflow-wrap:anywhere}
.summary {background:var(--fill-2);font-weight:500}
.warn,.relapse,.absent {color:var(--el-color-danger)}
.late {color:var(--el-color-warning)} .unknown {color:var(--ink-2)} .stable {color:var(--brand-ink)}
form {display:grid;grid-template-columns:1.4fr 1fr 1.2fr .7fr .7fr auto;align-items:end;gap:12px}
label {display:grid;gap:4px;font-size:13px;min-width:0}
.summary {margin:16px 0 0;padding:7px 10px;overflow-wrap:anywhere}
.result {display:grid;grid-template-columns:minmax(160px,23%) 110px 1fr;gap:10px;align-items:center;border-bottom:1px solid var(--line);padding:6px 10px;font-size:13px}
.samples {overflow-wrap:anywhere}
@media(max-width:1000px){.schedules,form {grid-template-columns:repeat(2,minmax(0,1fr))}.result {grid-template-columns:1fr auto}.samples {grid-column:1/-1}}
</style>
