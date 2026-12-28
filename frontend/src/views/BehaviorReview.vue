<template>
  <div class="workbench">
    <PageHeader title="行为证据复核" sub="在相同前置条件下比较观察，记录业务依据并验证预期。" :back="'/test-mgmt/' + pid + '/requirements'">
      <el-button @click="router.push('/flow-lab/' + pid)">流程验证</el-button>
      <el-button @click="openAssets">从项目资产提取</el-button>
      <el-button @click="newDialog = true">新建场景</el-button>
      <el-button type="primary" @click="upload?.click()">导入观察记录</el-button>
      <input ref="upload" type="file" accept=".json,application/json" hidden aria-label="观察记录文件" @change="importFile" />
    </PageHeader>
    <div v-if="error" role="alert" class="callout danger">
      {{ error }} <button class="text-button" @click="reload">重新载入</button>
    </div>
    <div class="review-grid" :aria-busy="busy">
      <aside class="panel index">
        <h2>复核场景 <small>{{ points.length }}</small></h2>
        <button v-for="p in points" :key="p.id" class="point" :class="{ selected: p.id === point?.id }" @click="select(p.id)">
          <strong>{{ p.title }}</strong><span>{{ labels[p.classification] }} · {{ p.published ? '已发布' : '待复核' }}</span>
        </button>
        <p v-if="!points.length && !busy" class="muted">还没有场景</p>
      </aside>
      <main v-if="point" class="panel sheet">
        <header class="sheet-head">
          <div><span class="key">{{ point.key }} · r{{ point.revision }}</span><h2>{{ point.title }}</h2><p>{{ point.context }}</p></div>
          <el-tag :type="tone(point.assessment.classification)">{{ labels[point.assessment.classification] }}</el-tag>
        </header>
        <p v-if="point.study_id">
          <router-link :to="{path:'/flow-lab/' + pid,query:{study:point.study_id,point:point.id}}">查看完整流程与分步断言 →</router-link>
        </p>
        <el-tabs v-model="tab">
          <el-tab-pane label="证据对照" name="evidence">
            <div v-for="c in point.assessment.conflicts" :key="c.signal" class="callout warn">
              <strong>{{ c.signal }} 的记录互相矛盾</strong><span>{{ c.refs.join('、') }}</span>
            </div>
            <p v-if="point.assessment.corroborated.length" class="callout">多种来源印证了 {{ point.assessment.corroborated.join('、') }}。业务预期仍待独立判定。</p>
            <div class="section-heading"><h3>观察与线索 <small>{{ point.observations.length }}</small></h3>
              <el-button v-if="!point.published_at && !point.order_flow && !point.path_fields" size="small" @click="evidenceDialog = true">补充观察</el-button></div>
            <div v-for="o in point.observations" :key="o.ref" class="observation">
              <div class="obs-label"><strong>{{ kinds[o.kind] }}</strong><small>{{ point.assessment.facts.includes(o.ref) ? '观测事实' : '参考线索' }} · {{ facets[o.facet] }}</small></div>
              <div><div>{{ o.note }}</div><code>{{ o.ref }}</code><span v-if="o.signal" class="reading">{{ o.signal }} = {{ JSON.stringify(o.value) }}</span></div>
            </div>
            <p v-if="!point.observations.length" class="muted">请补充实际操作、响应或数据记录，并注明来源。</p>
            <details class="questions"><summary>候选需求、风险与反例</summary>
              <p v-for="f in reviewFields.slice(0,4)" :key="f.key"><b>{{ f.label }}</b> · {{ point.proposal?.[f.key] }}</p>
              <el-button v-if="!point.published_at && !point.order_flow" size="small" @click="useProposal">带入评审草稿</el-button>
            </details>
            <details class="questions"><summary>待验证维度与问题（{{ point.assessment.gaps.length }}）</summary>
              <p v-for="g in point.assessment.gaps" :key="g.facet"><b>{{ facets[g.facet] }}</b> · {{ g.question }}</p>
            </details>
            <el-button size="small" :loading="busy" @click="suggest">建议澄清问题</el-button>
            <div v-if="suggestions" class="suggestions"><b>{{ suggestions.source === 'llm' ? '模型建议' : '离线规则' }}</b> · {{ suggestions.reason }}
              <ul><li v-for="q in suggestions.questions" :key="q.text">{{ q.text }} <small>{{ q.refs.join('、') }}</small></li></ul>
            </div>
          </el-tab-pane>
          <el-tab-pane v-if="!point.order_flow" label="评审与验收" name="review">
            <div v-if="point.published_at" class="callout">已由 {{ point.reviewer }} 复核 · {{ new Date(point.published_at).toLocaleString() }}</div>
            <el-form label-position="top" :disabled="!!point.published_at || busy">
              <div class="fields">
                <el-form-item v-for="f in reviewFields" :key="f.key" :label="f.label">
                  <el-input v-model="draft[f.key]" :aria-label="f.label" type="textarea" :rows="2" maxlength="1500" :placeholder="f.hint" />
                </el-form-item>
              </div>
              <template v-if="point.path_fields">
                <div class="section-heading"><h3>按实际路径重放</h3>
                  <el-button v-if="!point.published_at" @click="addPathRule">新增路径断言</el-button>
                </div>
                <p class="muted">控件和角色取自原始路径。请填写独立预期，至少覆盖最后一步。</p>
                <div v-if="point.window_options?.length">
                  <p>可选用本次采集中手工填写的预期。加入后请核对其是否适用于当前路径。</p>
                  <el-button v-for="(item,n) in point.window_options" :key="n" @click="addWindow(item.rules)">
                    加入第 {{ item.spec.by }}–{{ item.spec.through }} 步断言 · {{ item.spec.field }} = {{ item.spec.expected }}
                  </el-button>
                </div>
                <fieldset :disabled="!!point.published_at || busy" class="path-assertion" v-for="(rule,i) in draft.path_rules" :key="i">
                  <select aria-label="步骤和字段" :value="rule.step+'|'+rule.field" @change="choose(rule,$event)">
                    <option value="0|" disabled>选择步骤和字段</option>
                    <option v-for="f in point.path_fields" :value="f.step+'|'+f.field" :key="f.step+'|'+f.field">{{ f.label }}</option>
                  </select>
                  <input v-if="isNumber(rule)" aria-label="路径预期" type="number" v-model.number="rule.expected" placeholder="独立整数预期">
                  <input v-else aria-label="路径预期" v-model="rule.expected" maxlength="120" placeholder="独立文本预期">
                  <el-button v-if="!point.published_at" @click="draft.path_rules.splice(i,1)">移除</el-button>
                </fieldset>
              </template>
              <template v-else>
              <el-form-item label="验收方式">
                <el-radio-group :model-value="draft.mode || 'api'" @change="mode => draft.mode = String(mode)">
                  <el-radio-button value="api">只读接口断言</el-radio-button>
                  <el-radio-button value="ui">页面交互断言</el-radio-button>
                </el-radio-group>
              </el-form-item>
              <p v-if="draft.mode === 'ui'" class="muted">在隔离测试环境中打开页面，按需点击一个控件，检查指定元素可见且文本与业务预期一致。</p>
              <div class="fields">
                <el-form-item v-for="f in checkFields" :key="f.key" :label="f.label">
                  <el-input v-model="draft[f.key]" :aria-label="f.label" :placeholder="f.hint" />
                </el-form-item>
              </div>
              </template>
            </el-form>
            <div v-if="!point.published_at" class="buttons">
              <el-button :loading="busy" @click="commit(false)">保存草稿</el-button>
              <el-button type="primary" :loading="busy" @click="commit(true)">确认并生成用例与计划</el-button>
            </div>
          </el-tab-pane>
        </el-tabs>
        <footer v-if="point.published_at" class="outputs">
          <strong>复核产物</strong>
          <router-link :to="'/requirement/' + point.requirement_id">需求 v{{ point.requirement_version }}</router-link>
          <router-link :to="'/testcase/' + point.testcase_id">查看用例</router-link>
          <router-link :to="{path: '/plans/' + pid, query: {plan: point.plan_id}}">运行冻结计划 #{{ point.plan_id }}</router-link>
          <router-link :to="'/report/' + pid">测试报告</router-link>
        </footer>
      </main>
      <main v-else-if="!busy" class="panel empty"><h2>从一次可复查的观察开始</h2><p>按操作、角色、数据和环境划分场景。可导入场景 JSON，或在需求详情中选择「从本版证据复核」。</p></main>
    </div>
    <el-dialog v-model="assetDialog" title="从已有项目资产提取需求点" width="min(650px, 95vw)">
      <el-radio-group v-model="assetKind" @change="loadAssets(0)"><el-radio-button value="api">接口</el-radio-button><el-radio-button value="ui">页面</el-radio-button></el-radio-group>
      <p v-if="!assets.length" class="muted">当前页暂无资产，可先从接口发现或元素库采集。</p>
      <div v-for="asset in assets" :key="asset.id" class="section-heading asset-row">
        <span>{{ asset.name }} <small>{{ asset.source }}</small></span>
        <el-button size="small" :disabled="busy" @click="extractAsset(asset.id)">提取需求点</el-button>
      </div>
      <template #footer><el-button v-if="assetOffset" @click="loadAssets(assetOffset-25)">上一页</el-button><el-button v-if="moreAssets" @click="loadAssets(assetOffset+25)">下一页</el-button></template>
    </el-dialog>
    <el-dialog v-model="newDialog" title="新建复核场景" width="min(480px, 95vw)">
      <el-form label-position="top">
        <el-form-item label="场景标识"><el-input v-model="newScene.key" placeholder="如 booking-full-v1" /></el-form-item>
        <el-form-item label="标题"><el-input v-model="newScene.title" /></el-form-item>
        <el-form-item label="上下文"><el-input v-model="newScene.context" type="textarea" placeholder="角色、操作前状态、数据和环境版本" /></el-form-item>
      </el-form>
      <template #footer><el-button type="primary" :loading="busy" @click="createScene">创建场景</el-button></template>
    </el-dialog>
    <el-dialog v-model="evidenceDialog" title="补充观察" width="min(510px, 95vw)">
      <el-form label-position="top">
        <div class="fields"><el-form-item label="来源"><el-select v-model="entry.kind"><el-option v-for="(label,key) in kinds" :key="key" :label="label" :value="key" /></el-select></el-form-item>
          <el-form-item label="维度"><el-select v-model="entry.facet"><el-option v-for="(label,key) in facets" :key="key" :label="label" :value="key" /></el-select></el-form-item></div>
        <el-form-item label="证据引用"><el-input v-model="entry.ref" placeholder="记录编号、截图编号或源码位置" /></el-form-item>
        <el-form-item label="观察摘要"><el-input v-model="entry.note" type="textarea" /></el-form-item>
        <div class="fields"><el-form-item label="可比观测量（选填）"><el-input v-model="entry.signal" /></el-form-item>
          <el-form-item label="观测值（JSON 标量）"><el-input v-model="entry.value" placeholder='如 "closed" 或 0' /></el-form-item></div>
      </el-form>
      <template #footer><el-button type="primary" :loading="busy" @click="addEntry">保存观察</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import PageHeader from '../components/PageHeader.vue'
import { api } from '../api'

const route = useRoute(), router = useRouter()
const pid = computed(() => Number(route.params.projectId))
const points = ref<any[]>([]), point = ref<any>(), tab = ref('evidence')
const busy = ref(false), error = ref(''), suggestions = ref<any>()
const upload = ref<HTMLInputElement>(), newDialog = ref(false), evidenceDialog = ref(false)
const assetDialog = ref(false), assetKind = ref('api'), assets = ref<any[]>([])
const assetOffset = ref(0), moreAssets = ref(false)
async function loadAssets(offset: number) {
  await act(async () => {
    const data = await api.reviewAssets(pid.value, assetKind.value, offset)
    assets.value = data.assets; moreAssets.value = data.more; assetOffset.value = offset
  })
}
async function openAssets() { assetDialog.value = true; await loadAssets(0) }
async function extractAsset(id: number) {
  await act(async () => { await importScenes({asset_type:assetKind.value,asset_id:id}); assetDialog.value = false })
}
function useProposal() {
  for (const [k,v] of Object.entries(point.value.proposal || {}))
    if (!draft.value[k]) draft.value[k] = String(v)
  tab.value = 'review'
}
const newScene = reactive({key:'', title:'', context:''})
const emptyEntry = () => ({kind:'ui', facet:'flow', ref:'', note:'', signal:'', value:''})
const entry = reactive(emptyEntry())
const draft = ref<Record<string,any>>({})
function addPathRule(){
  const rows=draft.value.path_rules ||= []
  rows.push({step:0, field:'', expected:''})
}
function addWindow(rules:any[]){
  const rows=draft.value.path_rules ||= []
  if(rows.some((r:any)=>rules.some(s=>r.step===s.step && r.field===s.field))){
    ElMessage.warning('已有同一步骤和字段的断言，请先核对或移除。')
    return
  }
  if(rows.length+rules.length>24){ElMessage.warning('每条路径最多 24 项断言。'); return}
  rows.push(...rules.map(r=>({...r})))
}
function choose(rule:any,event:Event){
  const [step,field]=(event.target as HTMLSelectElement).value.split('|')
  Object.assign(rule,{step:Number(step),field,expected:''})
}
function isNumber(rule:any){
  return point.value.path_fields.find((f:any)=>f.step===rule.step && f.field===rule.field)?.numeric
}
const labels: Record<string,string> = {hypothesis:'未验证假设', observed:'已记录事实', inferred:'推断需求', conflict:'证据冲突'}
const kinds: Record<string,string> = {ui:'UI 状态',api:'接口响应',data:'运行数据',log:'事件日志',code:'源码线索',schema:'数据约束',contract:'契约',dependency:'模块依赖'}
const facets: Record<string,string> = {flow:'操作流程',data:'数据约束',boundary:'边界',permission:'权限',concurrency:'并发',error:'异常',dependency:'跨模块依赖'}
const tone = (c: string) => c === 'conflict' ? 'danger' : c === 'inferred' ? 'warning' : 'info'
const reviewFields = [
  {key:'claim',label:'候选需求点',hint:'在什么条件下，系统应产生什么结果'},
  {key:'risk',label:'业务风险',hint:'判断错误时谁会受到什么影响'},
  {key:'counterexample',label:'反例',hint:'哪一种现象能推翻这条需求或揭示缺陷'},
  {key:'verification',label:'验证方案',hint:'准备数据、执行操作并检查结果'},
  {key:'decision_ref',label:'独立判定依据',hint:'产品决定、独立契约或负责人评审记录的编号'},
  {key:'resolution',label:'冲突处理依据',hint:'有分歧时说明采信哪项依据及原因'},
  {key:'question',label:'仍待确认的问题',hint:'记录尚无结论的边界或依赖'},
]
const apiFields = [
  {key:'path',label:'GET 相对路径',hint:'/api/…'},
  {key:'status',label:'预期 HTTP 状态',hint:'由评审人填写'},
  {key:'field',label:'响应 JSON 顶层字段',hint:'字段名'},
  {key:'expected_json',label:'预期字段值（JSON）',hint:'字符串需加双引号，也支持数字、布尔或 null'},
]
const checkFields = computed(() => draft.value.mode !== 'ui' ? apiFields : [
  {key:'path',label:'页面相对路径',hint:'/'},
  {key:'status',label:'预期页面 HTTP 状态',hint:'由评审人填写'},
  {key:'trigger',label:'点击控件（可选）',hint:'CSS 选择器，留空则直接检查'},
  {key:'target',label:'状态控件',hint:'CSS 选择器'},
  {key:'expected_text',label:'预期可见文本',hint:'由评审人填写'},
])
function show(p: any) { if (p.order_flow) tab.value='evidence'; point.value = p; draft.value = JSON.parse(JSON.stringify(p.decision)); suggestions.value = null }
function message(e: unknown) { return e instanceof Error ? e.message : String(e) }
async function act(fn: () => Promise<void>) {
  if (busy.value) return
  busy.value = true; error.value = ''
  try { await fn() } catch(e) { error.value = message(e); ElMessage.error(error.value) }
  finally { busy.value = false }
}
async function loadList() { points.value = (await api.behaviorReviews(pid.value)).points }
async function loadCurrent() {
  const id = Number(route.query.point) || points.value[0]?.id
  if (id) show(await api.behaviorReview(pid.value, id))
  else point.value = null
}
async function reload() { await act(async () => { await loadList(); await loadCurrent() }) }
async function select(id: number) {
  if (busy.value || id === point.value?.id) return
  if (JSON.stringify(draft.value) !== JSON.stringify(point.value?.decision || {})) {
    try { await ElMessageBox.confirm('切换会放弃未保存的评审。', '离开当前场景') } catch { return }
  }
  await router.replace({query:{point:id}})
}
async function saveDirtyDraft() {
  if (point.value && JSON.stringify(draft.value) !== JSON.stringify(point.value.decision)) {
    show(await api.saveBehaviorReview(pid.value, point.value.id, point.value.revision, draft.value))
  }
}
async function importScenes(body: object) {
  await saveDirtyDraft()
  const res = await api.importBehaviorReviews(pid.value, body)
  await loadList()
  await router.replace({query:{point:res.ids[0]}})
  show(await api.behaviorReview(pid.value, res.ids[0]))
  tab.value = 'evidence'
}
async function importFile(e: Event) {
  const input = e.target as HTMLInputElement, file = input.files?.[0]
  if (!file) return
  await act(async () => {
    if (file.size > 1024 * 1024) throw new Error('观察记录文件上限为 1 MB')
    const bundle = JSON.parse(await file.text())
    if (!Array.isArray(bundle?.scenarios)) throw new Error('文件需要包含 scenarios 数组')
    await importScenes({scenarios:bundle.scenarios})
  })
  input.value = ''
}
async function createScene() {
  await act(async () => { await importScenes({scenarios:[{...newScene,observations:[]}]}); newDialog.value=false; Object.assign(newScene,{key:'',title:'',context:''}) })
}
async function addEntry() {
  await act(async () => {
    const {signal,value,...other} = entry
    const row = signal || value ? {...other,signal,value:JSON.parse(value)} : other
    const p = point.value
    await importScenes({scenarios:[{key:p.key,title:p.title,context:p.context,observations:[row]}]})
    Object.assign(entry,emptyEntry()); evidenceDialog.value=false
  })
}
async function commit(publish: boolean) {
  await act(async () => {
    await saveDirtyDraft()
    if (publish) show(await api.publishBehaviorReview(pid.value, point.value.id, point.value.revision))
    await loadList()
    ElMessage.success(publish ? '已生成用例与冻结计划' : '已保存草稿')
  })
}
async function suggest() { await act(async () => { suggestions.value = await api.behaviorQuestions(pid.value, point.value.id) }) }
watch(() => [pid.value,route.query.point], reload, {immediate:true})
</script>

<style scoped>
.path-assertion{border:0;margin:8px 0;padding:0;display:flex;flex-wrap:wrap;gap:8px;min-width:0}
.path-assertion input,.path-assertion select{flex:1;min-width:150px;border:1px solid var(--line);background:var(--el-bg-color);color:var(--ink);border-radius:7px;padding:9px}
.review-grid { display:grid; grid-template-columns:minmax(185px, 24%) minmax(0,1fr); gap:16px; align-items:start }
.index,.sheet { min-width:0 } .index h2,.sheet h2 { margin:0; font-size:20px } .index h2 { font-size:16px; margin-bottom:14px }
small,.muted,.key,.obs-label small { color:var(--ink-2); font-size:12px } .point { text-align:left; display:grid; gap:6px; width:100%; padding:12px; margin:4px 0; color:var(--ink); background:transparent; border:1px solid transparent; border-radius:10px; cursor:pointer }
.point.selected { background:var(--brand-soft); border-color:var(--brand); } .point span,.sheet-head p { color:var(--ink-2); font-size:13px; line-height:1.6 }
.sheet-head,.section-heading,.buttons,.outputs { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap }
.sheet-head h2 { margin:6px 0 } .sheet h3 { font-size:15px; margin:15px 0 } .key,code,.reading { font-family:monospace; overflow-wrap:anywhere }
.observation { display:grid; grid-template-columns:135px 1fr; gap:10px; border-top:1px solid var(--line); padding:12px 0; line-height:1.6; font-size:13px; overflow-wrap:anywhere }
.observation code,.reading,.obs-label small,.callout span { display:block; } .observation code { color:var(--ink-2); font-size:12px } .reading { color:var(--brand-ink) }
.asset-row { border-top:1px solid var(--line); padding:9px 0; }
.questions,.suggestions { padding:12px; border-radius:9px; background:var(--fill-2); margin:12px 0; font-size:13px } summary,.text-button { cursor:pointer } .callout { margin:10px 0; display:block }
.fields { display:grid; grid-template-columns:1fr 1fr; gap:0 14px } .buttons { justify-content:flex-end } .outputs { margin-top:18px; justify-content:flex-start; padding:12px; border-top:1px solid var(--line); font-size:13px } .outputs a { color:var(--brand-ink) }
@media(max-width:760px) { .review-grid,.fields {grid-template-columns:1fr} .index { max-height:220px; overflow:auto } }
</style>
