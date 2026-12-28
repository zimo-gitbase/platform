<template>
  <div class="lab" :aria-busy="!!busy">
    <PageHeader title="流程验证" sub="对照操作前后的状态，独立评审业务规则，用隔离故障检验用例。" :back="'/test-mgmt/'+pid+'/requirements'">
      <el-button :disabled="!!busy" @click="traceFile?.click()">导入脱敏轨迹</el-button>
      <el-button :loading="busy==='采集'" :disabled="!!busy" @click="capture">采集订单样例</el-button>
      <el-button type="primary" :disabled="!!busy" @click="dialog=true">自主探索</el-button>
    </PageHeader>
    <el-dialog v-model="dialog" title="自主探索" width="min(510px,95vw)">
      <p v-if="recoveryMode">对照四组出票故障。浏览器发出并发请求，逐次核对回执、投递和资金流水。</p>
      <p v-else-if="ticketMode">用两笔同时发出的请求争抢最后一张票，再跟踪支付、退票和同一退款事件的再次投递。每条路径使用全新的隔离票务库。</p>
      <p v-else>从可见按钮开始逐层探索，按角色、页面、可用控件和数据区分状态。每条路径使用独立的本机临时库。</p>
      <label>隔离应用
        <select aria-label="隔离应用" v-model="config.adapter">
          <option value="walk-library">器材借用 · 会员与访客</option>
          <option value="walk-orders">订单 · 买家与访客</option>
          <option value="walk-museum">科技馆预约 · 表单与反例</option>
          <option value="walk-tickets">票务 · 并发购票与退款重投</option>
          <option value="walk-recovery">出票失败 · 补偿恢复与积压</option>
        </select>
      </label>
      <div v-if="!recoveryMode" class="pair">
        <label v-if="!formMode && !ticketMode">探索深度（1–6 步）<input type="number" aria-label="探索深度" min="1" max="6" v-model.number="config.depth"></label>
        <label>路径上限（1–{{ maxPaths }} 条）<input type="number" aria-label="路径上限" min="1" :max="maxPaths" v-model.number="config.limit"></label>
      </div>
      <p v-if="recoveryMode">每组使用独立临时库。对照确认丢失、正常确认、延迟恢复和持续离线。故障仅注入本机合成样例。</p>
      <p v-else-if="ticketMode">共 4 条预设路径。第一条走完整个退款重投流程，其余路径分别停在出票、支付和丢回执处；路径上限不是重试次数。</p>
      <p v-else-if="formMode">切换表单条件，试填整数边界，分别操作弹窗并读回凭证。校验拦截单独计数。上限 24 可覆盖样例的计划组合。</p>
      <p v-else>达到上限后保留未走到的分支，可按需继续。不会将实测值填入业务预期。</p>
      <p v-if="!validConfig" role="alert" class="danger">请输入范围内的整数。</p>
      <template #footer><el-button type="primary" :disabled="!validConfig || !!busy" @click="explore">开始探索</el-button></template>
    </el-dialog>
    <input ref="traceFile" hidden type="file" aria-label="脱敏轨迹文件" accept=".json" @change="upload($event,false)">
    <input ref="ruleFile" hidden type="file" aria-label="独立会审文件" accept=".json" @change="upload($event,true)">
    <div v-if="error" role="alert" class="callout danger">{{ error }}　<button @click="refresh()">重新载入</button></div>
    <div v-if="busy" role="status" class="callout">{{ busy }}中，请保留此页面。{{ progress }}</div>
    <section v-if="!study && !busy" class="panel welcome">
      <h2>从可重复的操作开始</h2>
      <p>订单样例只在本机运行。每条流程使用独立的临时数据库和浏览器上下文，结束后自动清理。</p>
      <p>已有其他产品的观察记录？导入包含操作、角色、接口、页面和数据快照的轨迹，查看冲突和待验证维度。导入不会触发网络请求或执行文件中的操作。</p>
      <p>没有读库权限时，可在步骤中填写 <code>"storage": "unobserved"</code>，仅对照页面与接口。导入前请去除敏感信息。</p>
    </section>
    <template v-if="study">
      <div class="topline panel">
        <select aria-label="历史采集" :value="study.id" :disabled="!!busy" @change="switchStudy">
          <option v-for="h in history" :value="h.id" :key="h.id">#{{ h.id }} · {{ names[h.adapter] || h.adapter }} · {{ new Date(h.created_at).toLocaleString() }}</option>
        </select>
        <span>{{ study.traces.length }} 条流程</span>
        <span>{{ study.model.edges.length }} 步操作</span>
        <span v-if="local">{{ count }} 项断言</span>
        <el-tag v-if="local" :type="locked?'success':'warning'">{{ locked ? '已复核 · '+active.reviewer : '待复核' }}</el-tag>
        <router-link v-if="study.plan_id" :to="{path:'/plans/'+pid,query:{plan:study.plan_id}}">运行冻结计划 #{{ study.plan_id }} →</router-link>
        <router-link :to="'/report/'+pid">项目报告</router-link>
        <el-button v-if="!local" :disabled="!!busy" @click="download">导出探索记录</el-button>
      </div>
      <el-tabs v-model="tab">
        <el-tab-pane v-if="study.timeline" name="timeline" label="恢复时序" />
        <el-tab-pane v-if="study.comparisons" name="compare" label="反例检索" />
        <el-tab-pane v-if="!local" name="map" label="状态地图" />
        <el-tab-pane name="model" label="流程与风险" />
        <el-tab-pane v-if="local" name="review" label="独立会审" />
        <el-tab-pane v-if="local" name="matrix" label="故障检出矩阵" />
      </el-tabs>
      <RecoveryTimeline v-if="tab==='timeline'" :study="study" :key="study.id" :busy="!!busy" @open="openPath" @check="checkWindow"/>
      <Counterexamples v-else-if="tab==='compare'" :study="study" :key="study.id" :busy="!!busy" @open="openPath" @challenge="challenge"/>
      <PathMap v-else-if="tab==='map'" :study="study" :key="study.id" :busy="!!busy" @open="openPath" @expand="expand" @hypothesis="hypothesis"/>
      <div v-else-if="tab!=='matrix'" class="columns">
        <aside class="panel">
          <h3>操作场景</h3>
          <button v-for="(trace,i) in study.traces" :key="trace.key" class="scenario" :class="{active:i===idx}" @click="idx=i">
            <strong>{{ i+1 }}　{{ trace.title }}</strong>
            <small>{{ trace.steps.length }} 步 · {{ traceLabel(trace) }}
              <span v-if="local"> · {{ study.draft[trace.key].rules.length }} 项断言</span>
            </small>
          </button>
        </aside>
        <main class="panel">
          <div class="spread">
            <h2>{{ active.title }}</h2>
            <router-link :to="{path:'/behavior-review/'+pid,query:{point:active.point}}">证据 #{{ active.point }} ↗</router-link>
          </div>
          <div class="path">
            <span class="node">{{ active.steps[0]?.before?.state ?? '未读库' }}</span>
            <template v-for="(s,n) in active.steps" :key="n">
              <span class="edge">{{ s.title }} →</span><span class="node">{{ s.db?.state ?? '未读库' }}</span>
            </template>
          </div>
          <div v-if="!isTicketPath && active.assessment.conflicts.length" class="callout danger">存在跨层分歧，请在评审时说明冲突处理依据。</div>
          <template v-if="tab==='model'">
            <div class="actions" v-if="study.comparisons">
              <span v-for="(v,k) in active.steps[0].inputs" :key="k">{{ k }} {{ v }}</span>
              <el-button @click="tab='compare'">{{ isTicketPath?'对比跨层读数':'返回反例检索' }}</el-button>
            </div>
            <TicketCheckpoints v-if="isTicketPath" :steps="active.steps" :key="study.id+'-'+active.key" />
            <div v-else class="scroll">
              <table aria-label="逐步观察">
                <thead><tr><th>操作与角色</th><th>接口</th><th>页面</th><th>数据库变化</th></tr></thead>
                <tbody>
                  <tr v-for="(s,n) in active.steps" :key="n">
                    <td><b>{{ n+1 }} · {{ s.title }}</b><small>{{ active.key }}/{{ n+1 }}</small></td>
                    <td v-if="s.at_us!=null && s.requests.length>1"><div v-for="r in s.requests" :key="r.path">{{ r.path }} · {{ r.http }} · {{ r.result }}</div></td>
                    <td v-else>{{ s.api.http ?? s.api.statuses }}<small>{{ s.api.state ?? s.api.message }}</small>
                      <small v-if="s.api.人数!=null">人数 {{ s.api.人数 }}</small></td>
                    <td>{{ s.ui.text ?? s.ui.state }}<small>{{ s.ui.view || s.ui.state }}</small>
                      <small v-if="s.reload">刷新后 · {{ s.reload.state }}</small>
                      <small v-if="s.ui.人数!=null">人数 {{ s.ui.人数 }}<span v-if="s.reload">　刷新后 {{ s.reload.人数 }}</span></small>
                      <small v-if="s.log">事件 · {{ s.log.event }} {{ s.log.结果 ?? s.log.state }}</small>
                    </td>
                    <td><div v-for="k in s.changes" :key="k">{{ study.fields['db.'+k]?.split(' · ')[1] || k }}　{{ s.before?.[k] ?? '未观测' }} → {{ s.db?.[k] ?? '未观测' }}</div>
                      <span v-if="s.storage==='unobserved'">未读库 · 未知</span>
                      <span v-else-if="!s.changes.length">共同采集的字段未变化</span></td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div v-if="walk" class="actions">
              <el-button v-if="study.timeline" @click="tab='timeline'">返回恢复时序</el-button>
              <el-button @click="tab='map'">{{ isTicketPath?'查看状态地图':'返回状态地图' }}</el-button>
              <router-link :to="{path:'/behavior-review/'+pid,query:{point:active.point}}">复核本条路径 →</router-link>
              <router-link v-if="active.plan_id" :to="{path:'/plans/'+pid,query:{plan:active.plan_id}}">运行冻结计划 #{{ active.plan_id }}</router-link>
            </div>
            <div class="prompt">
              <b>待确认的规则</b>
              <p>{{ active.proposal.question }}</p>
              <p>风险　{{ active.proposal.risk }}</p>
              <p>反例　{{ active.proposal.counterexample }}</p>
            </div>
            <details><summary>跨场景缺口 · {{ study.model.questions.length }} 组操作</summary>
              <p v-for="q in study.model.questions" :key="q.action"><b>{{ q.action }}</b>　{{ q.gaps.join('，') }} <small>{{ q.refs.join(' · ') }}</small></p>
            </details>
            <details><summary>完整步骤与数据快照</summary><pre>{{ JSON.stringify(active.steps,null,2) }}</pre></details>
            <details v-if="study.sources.length"><summary>源码线索 · 仅供定位</summary>
              <p v-for="source in study.sources" :key="source.ref"><code>{{ source.ref }}　{{ source.note }}</code></p>
            </details>
            <div class="actions">
              <el-button v-if="local" type="primary" @click="tab='review'">{{ locked ? '查看验收规则' : '进入独立会审' }}</el-button>
              <router-link v-else-if="!walk" :to="{path:'/behavior-review/'+pid,query:{point:active.point}}">转到证据复核，编辑规则并生成用例 →</router-link>
            </div>
          </template>
          <template v-else>
            <div class="spread">
              <p>预期由业务决定填写。导入会替换文件中列出的草稿字段。</p>
              <el-button v-if="!locked" :disabled="!!busy" @click="ruleFile?.click()">导入会审决定</el-button>
              <router-link v-if="active.case_id" :to="'/testcase/'+active.case_id">查看发布用例 →</router-link>
            </div>
            <fieldset :key="active.key" :disabled="locked || !!busy">
              <label>确认的业务规则<input v-model="decision.claim" maxlength="1500" placeholder="写明前置条件与可验证的结果"></label>
              <div class="pair">
                <label>独立判定依据<input v-model="decision.decision_ref" maxlength="1500" placeholder="会审决定编号"></label>
                <label>冲突处理依据<input v-model="decision.resolution" maxlength="1500" placeholder="存在分歧时必填"></label>
              </div>
              <details><summary>风险、反例、验证方案与待确认问题</summary>
                <label v-for="f in notes" :key="f.key">{{ f.label }}<textarea v-model="decision[f.key]" maxlength="1500" rows="2"/></label>
              </details>
              <div class="spread"><h3>逐步断言</h3><button v-if="!locked" class="add" @click="addRule">＋ 新增断言</button></div>
              <div class="rule" v-for="(rule,n) in decision.rules" :key="n">
                <select aria-label="步骤" v-model="rule.step" @change="rule.field='';rule.expected=''">
                  <option v-for="(s,i) in active.steps" :key="i" :value="i+1">{{ i+1 }}. {{ s.title }}</option>
                </select>
                <select aria-label="断言字段" v-model="rule.field" @change="rule.expected=''">
                  <option value="" disabled>选择字段</option>
                  <option v-for="f in active.steps[rule.step-1]?.fields" :value="f" :key="f">{{ study.fields[f] }}</option>
                </select>
                <input v-if="study.numeric.includes(rule.field)" type="number" aria-label="独立预期" v-model.number="rule.expected" placeholder="整数">
                <input v-else aria-label="独立预期" v-model="rule.expected" placeholder="填写预期文本">
                <button v-if="!locked" aria-label="删除断言" @click="decision.rules.splice(n,1)">移除</button>
              </div>
            </fieldset>
            <div v-if="!locked" class="actions">
              <span>{{ ready }}/{{ study.traces.length }} 条已填依据与断言</span>
              <el-button :disabled="!!busy" @click="save()">保存草稿</el-button>
              <el-button type="primary" :disabled="!!busy" @click="confirmBatch">确认全部并生成计划</el-button>
            </div>
          </template>
        </main>
      </div>
      <section v-else class="panel">
        <div class="spread">
          <div><h2>故障检出矩阵</h2><p>先运行正常版，再逐个引入单一故障。每次重建数据，不写入项目缺陷与通过率。</p></div>
          <div class="actions">
            <select aria-label="过往实验" v-if="study.history.length" :disabled="!!busy" :value="campaign?.id" @change="loadCampaign">
              <option v-for="n in study.history" :key="n" :value="n">实验 #{{ n }}</option>
            </select>
            <el-button v-if="campaign" :disabled="!!busy" @click="download">导出证据</el-button>
            <el-button type="primary" :disabled="!locked || !!busy" @click="experiment">{{ canContinue?'继续实验':'启动故障实验' }}</el-button>
          </div>
        </div>
        <p v-if="!locked">请先完成独立会审，生成可执行的冻结计划。</p>
        <div v-if="campaign" class="totals">
          <b>检出 {{ campaign.detected }} / {{ campaign.total }}</b>
          <span>漏检 {{ campaign.missed }}</span>
          <span>{{ campaign.score === null ? '尚无完整得分' : '检出率 '+Math.round(campaign.score*100)+'%' }}</span>
          <small>仅针对本轮预设故障，点击格子查看实测值</small>
        </div>
        <div class="scroll">
          <table class="matrix" aria-label="检出矩阵">
            <thead><tr><th>场景</th><th v-for="b in builds" :key="b.key">{{ b.label }}<small>{{ status[results[b.key]?.status] || '未执行' }}</small></th></tr></thead>
            <tbody><tr v-for="t in study.traces" :key="t.key">
              <td>{{ t.title }}</td>
              <td v-for="b in builds" :key="b.key">
                <button :class="tone(b.key,t.key)" :disabled="!cell(b.key,t.key)" @click="pick(b,t)">{{ label(b.key,t.key) }}</button>
              </td>
            </tr></tbody>
          </table>
        </div>
        <p v-if="results.reference?.status==='invalid'" class="callout danger">正常版存在失败，不能用该组用例评价故障检出率。请核对业务规则与实际环境。</p>
        <div v-for="b in builds" :key="b.key">
          <pre v-if="results[b.key]?.note">{{ results[b.key].note }}</pre>
          <details v-if="results[b.key]?.status==='missed'" class="callout danger" open>
            <summary>{{ b.label }}漏检 · {{ results[b.key].uncovered?.length || 0 }} 个变化字段未断言</summary>
            <p>先复测并向业务方确认哪些变化违反规则。并发顺序可能引起合法差异，对照值只供排查。</p>
            <p v-if="!results[b.key].uncovered?.length">当前观测字段没有差异。请检查是否触发了故障路径，或补充观测点。</p>
            <p v-for="(lead,i) in results[b.key].uncovered" :key="i">
              {{ scenarioName(lead.scenario) }} · 第 {{ lead.step }} 步 · {{ study.fields[lead.field] }}
             　对照 {{ lead.control }}　实验 {{ lead.observed }} {{ lead.concurrent?'（并发）':'' }}
            </p>
          </details>
        </div>
        <div v-if="selected" class="prompt">
          <h3>{{ selected.title }} · {{ selected.label }}</h3>
          <FlowEvidence :cell="selected.data" />
          <p v-if="selected.data.differences.length">先核对第一个偏差步骤，检查该步骤发生前后的写入、依赖和响应。差异只能定位观察层，根因需进一步复核。</p>
        </div>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import {computed, onMounted, ref, watch} from 'vue'
import {useRoute, useRouter, onBeforeRouteLeave} from 'vue-router'
import {ElMessage, ElMessageBox} from 'element-plus'
import PageHeader from '../components/PageHeader.vue'
import FlowEvidence from '../components/FlowEvidence.vue'
import RecoveryTimeline from '../components/RecoveryTimeline.vue'
import TicketCheckpoints from '../components/TicketCheckpoints.vue'
import { hasTickets, traceState } from '../components/ticketEvidence.js'
import PathMap from '../components/PathMap.vue'
import Counterexamples from '../components/Counterexamples.vue'
import {api} from '../api'

const route=useRoute(), router=useRouter(), pid=Number(route.params.projectId)
const study=ref<any>(), history=ref<any[]>([]), idx=ref(0), tab=ref('model')
const busy=ref(''), progress=ref(''), error=ref(''), saved=ref('')
const traceFile=ref<HTMLInputElement>(), ruleFile=ref<HTMLInputElement>(), selected=ref<any>()
const local=computed(()=>study.value?.adapter==='orders'), locked=computed(()=>!!study.value?.published_at)
const walk=computed(()=>study.value?.adapter?.startsWith('walk-'))
const dialog=ref(false), config=ref({adapter:'walk-library',depth:4,limit:14})
const formMode=computed(()=>config.value.adapter==='walk-museum')
const recoveryMode=computed(()=>config.value.adapter==='walk-recovery')
const ticketMode=computed(()=>config.value.adapter==='walk-tickets')
const maxPaths=computed(()=>ticketMode.value?4:formMode.value?32:24)
const validConfig=computed(()=>recoveryMode.value || Number.isInteger(config.value.limit) && config.value.limit>=1 && config.value.limit<=maxPaths.value
  && (ticketMode.value || formMode.value || (Number.isInteger(config.value.depth) && config.value.depth>=1 && config.value.depth<=6)))
const limits:Record<string,number>={'walk-tickets':4}
watch(()=>config.value.adapter,(value,old)=>{
  limits[old]=config.value.limit
  config.value.limit=limits[value] ?? 14
})
const names:Record<string,string>={'walk-library':'自主探索 · 器材','walk-orders':'自主探索 · 订单','walk-museum':'表单探索 · 科技馆','walk-recovery':'出票失败 · 自动补偿','walk-tickets':'跨模块 · 票务退款',orders:'订单样例',import:'轨迹导入'}
const active=computed(()=>study.value?.traces[idx.value])
const isTicketPath=computed(()=>hasTickets(study.value?.adapter,active.value?.steps))
function traceLabel(t:any){
  if(hasTickets(study.value?.adapter,t.steps)){
    const state=traceState(t.steps)
    return state==='insufficient'?'证据不足':state==='conflict'?'待复核差异':state==='unclassified'?'未分类观察':'待独立判定'
  }
  return t.assessment.conflicts.length ? '证据冲突' : t.assessment.classification==='inferred' ? '多源印证' : '已观察'
}
const decision=computed(()=>study.value?.draft[active.value.key])
const count=computed(()=>study.value?.traces.reduce((n:number,t:any)=>n+(study.value.draft[t.key]?.rules.length||0),0))
const ready=computed(()=>study.value.traces.filter((t:any)=>{const d=study.value.draft[t.key];return d.claim && d.decision_ref && d.rules.length}).length)
const campaign=computed(()=>study.value?.campaign), results=computed(()=>campaign.value?.results || {})
const builds=computed(()=>[{key:'reference',label:'正常对照'},...Object.entries(study.value.mutants).map(([key,label])=>({key,label}))])
const canContinue=computed(()=>campaign.value && campaign.value.score===null && results.value.reference?.status!=='invalid')
const notes=[{key:'risk',label:'风险'},{key:'counterexample',label:'反例'},{key:'verification',label:'验证方案'},{key:'question',label:'待确认问题'}]
const status:Record<string,string>={passed:'通过',invalid:'对照失败',detected:'已检出',missed:'漏检',incomplete:'未完成'}
const flow=(tail='',body?:object)=>api.flows(pid,'/'+study.value.id+tail,body)
const dirty=()=>study.value && JSON.stringify(study.value.draft)!==saved.value
async function leave(){
  if (busy.value) return false
  if (!dirty()) return true
  try {await ElMessageBox.confirm('离开会丢失未保存的评审意见。','离开流程'); return true} catch{return false}
}
onBeforeRouteLeave(leave)
async function act(name:string,fn:()=>Promise<void>){
  if (busy.value) return
  busy.value=name; error.value=''
  try {await fn()} catch(e:any){error.value=e.message;ElMessage.error(e.message)}
  finally{busy.value='';progress.value=''}
}
function show(data:any, reset=false){
  study.value=data; saved.value=JSON.stringify(data.draft);selected.value=null
  if (reset) {
    idx.value=Math.max(0,data.traces.findIndex((t:any)=>String(t.point)===route.query.point))
    tab.value=local.value && route.query.tab==='matrix'?'matrix':walk.value && !route.query.point?'map':'model'
    if (data.adapter==='walk-museum' && !route.query.point) tab.value='compare'
    if (data.adapter==='walk-recovery' && !route.query.point) tab.value='timeline'
    if (data.adapter==='walk-tickets' && !route.query.point) {
      idx.value=Math.max(0,data.traces.findIndex((t:any)=>t.key==='ticket-redelivery'))
      tab.value='model'
    }
  }
}
async function select(data:any){
  history.value=(await api.flows(pid)).studies
  show(data,true)
  await router.replace({query:{study:data.id}})
}
async function refresh(){
  if (!await leave()) return
  await act('读取',async()=>{
    history.value=(await api.flows(pid)).studies
    const id=Number(route.query.study)||history.value[0]?.id
    if (id) show(await api.flows(pid,'/'+id),true)
  })
}
async function switchStudy(event:Event){
  const el=event.target as HTMLSelectElement,id=el.value
  el.value=String(study.value.id)
  if(await leave())await act('载入',async()=>select(await api.flows(pid,'/'+id)))
}
async function capture(){
  if(await leave())await act('采集',async()=>select(await api.flows(pid,'',{adapter:'orders'})))
}
async function explore(){
  if (!validConfig.value) return
  dialog.value=false
  const {adapter,limit,depth}=config.value
  const options=recoveryMode.value ? {adapter} : formMode.value || ticketMode.value ? {adapter,limit} : {adapter,limit,depth}
  if(await leave())await act(ticketMode.value || recoveryMode.value?'采集票务路径':'逐层探索',async()=>select(await api.flows(pid,'',options)))
}
async function checkWindow(spec:any){
  await act('检查恢复时序',async()=>show(await flow('/window',{revision:study.value.revision,spec})))
}
async function challenge(spec:any){
  await act('核对反例',async()=>show(await flow('/challenge',{revision:study.value.revision,spec})))
}
function openPath(key:string){
  idx.value=study.value.traces.findIndex((t:any)=>t.key===key)
  tab.value='model'
}
async function expand(index:number){
  await act('重放并补探',async()=>{
    show(await flow('/expand',{revision:study.value.revision,index}))
    openPath(study.value.traces.at(-1).key)
  })
}
async function hypothesis(index:number){
  let point:number|undefined
  await act('建立假设',async()=>{point=(await flow('/hypothesis',{index})).id})
  if(point)await router.push({path:'/behavior-review/'+pid,query:{point}})
}
async function upload(event:Event,rules:boolean){
  const el=event.target as HTMLInputElement,file=el.files?.[0];el.value=''
  if(!file || !await leave())return
  await act('导入',async()=>{
    if(file.size>1024*1024)throw Error('文件上限为 1 MB')
    const data=JSON.parse(await file.text())
    if(rules)show(await flow('/draft',{revision:study.value.revision,draft:data}))
    else await select(await api.flows(pid,'',{adapter:'import',traces:data.traces}))
  })
}
function addRule(){decision.value.rules.push({step:active.value.steps.length,field:'',expected:''})}
async function persist(){
  if(dirty())show(await flow('/draft',{revision:study.value.revision,draft:study.value.draft}))
}
async function save(){await act('保存',async()=>{await persist();ElMessage.success('已保存草稿')})}
async function confirmBatch(){
  try {await ElMessageBox.confirm('确认所有场景的业务依据与预期。发布后锁定本组，后续变更需重新采集。','发布会审决定',{confirmButtonText:'确认发布'})} catch{return}
  await act('发布',async()=>{
    await persist()
    show(await flow('/publish',{revision:study.value.revision}))
    tab.value='matrix'
  })
}
function cell(build:string,key:string){return results.value[build]?.cells?.[key]}
function scenarioName(key:string){return study.value.traces.find((t:any)=>t.key===key)?.title || key}
function tone(build:string,key:string){
  const c=cell(build,key)
  if(!c || results.value[build].status==='incomplete')return 'none'
  if(c.differences.length)return build==='reference'?'danger':'hit'
  return 'pass'
}
function label(build:string,key:string){return ({none:'—',hit:'检出',pass:'通过',danger:'失败'})[tone(build,key)]}
function pick(b:any,t:any){selected.value={title:t.title,label:b.label,data:cell(b.key,t.key)}}
async function loadCampaign(event:Event){
  const id=(event.target as HTMLSelectElement).value
  await act('载入',async()=>{study.value.campaign=await flow('/campaigns/'+id);selected.value=null})
}
async function experiment(){
  await act('实验',async()=>{
    selected.value=null
    if(!canContinue.value){
      study.value.campaign=await flow('/campaigns',{})
      study.value.history.unshift(campaign.value.id)
    }
    for(const [i,b] of builds.value.entries()){
      const state=results.value[b.key]?.status
      if(state && state!=='incomplete')continue
      progress.value=(i+1)+' / '+builds.value.length+' · '+b.label
      study.value.campaign=await flow('/campaigns/'+campaign.value.id,{revision:campaign.value.revision,build:b.key})
      if(['incomplete','invalid'].includes(results.value[b.key].status))break
    }
  })
}
function download(){
  const file=new Blob([JSON.stringify(study.value,null,2)],{type:'application/json'})
  const a=document.createElement('a');a.href=URL.createObjectURL(file)
  a.download='flow-'+study.value.id+(campaign.value?'-experiment-'+campaign.value.id:'-paths')+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
onMounted(refresh)
</script>

<style scoped>
.lab {font-size:14px;line-height:1.6}
h2,h3,p {margin:0 0 10px} h2 {font-size:21px} h3 {font-size:16px}
.topline,.spread,.actions,.path,.totals {display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.topline {padding:14px 20px;gap:22px;margin-bottom:12px}
.topline select {max-width:300px} .spread {justify-content:space-between;margin-bottom:14px}
.actions {justify-content:flex-end;margin-top:12px} .actions .el-button {margin:0}
.columns {display:grid;grid-template-columns:258px minmax(0,1fr);gap:16px;align-items:start}
button,select,input,textarea {font:inherit;color:inherit;border-radius:8px;background:var(--fill-2);border:1px solid var(--line);padding:8px 10px;max-width:100%}
select option {background:var(--el-bg-color);color:var(--ink)} button,summary,select {cursor:pointer}
input,textarea,select {min-width:0} input,textarea {width:100%} input:disabled,select:disabled {opacity:.86}
button {background:transparent} button:disabled {cursor:default} a,.add,summary {color:var(--brand-ink)}
.scenario {display:block;margin:4px 0;text-align:left;width:100%;border:1px solid transparent;padding:10px}
.scenario.active,.scenario:hover,.node,.hit {background:var(--brand-soft);color:var(--brand-ink);border-color:var(--brand)}
small,.edge {display:block;color:var(--ink-2);font-size:12px} .path {padding:6px 0 20px;gap:9px}
.node {padding:4px 10px;border-radius:6px;font:600 13px monospace}
.scroll {overflow:auto} table {border-collapse:collapse;width:100%;text-align:left;font-size:13px}
th,td {border-bottom:1px solid var(--line);padding:11px 9px;vertical-align:top}
th {background:var(--fill-2);color:var(--ink-2);font-weight:500}
details {border-top:1px solid var(--line);padding:12px 0}
.prompt,.totals {background:var(--fill-2);padding:16px;margin:14px 0;border-radius:10px}
.prompt {border-left:3px solid var(--brand)} .prompt p {margin:6px 0}
pre {max-height:360px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
fieldset {margin:0;padding:0;border:0;min-width:0} label {display:block;font-size:13px;margin-bottom:12px}
.pair,.rule {display:grid;grid-template-columns:1fr 1fr;gap:10px}
.rule {grid-template-columns:1.2fr 1fr 1fr auto;margin:6px 0;font-size:13px}
.matrix td,.matrix th {vertical-align:middle;text-align:center}
.matrix td:first-child,.matrix th:first-child {text-align:left;white-space:nowrap}
.matrix button {width:100%;padding:6px;min-width:50px}
.hit {font-weight:bold} .none,.pass {color:var(--ink-2);border-color:transparent}
.danger {color:var(--el-color-danger)} .welcome {padding:28px}
@media(max-width:920px){.columns,.pair {grid-template-columns:1fr} aside {max-height:210px;overflow:auto}.rule {grid-template-columns:1fr 1fr}}
</style>
