<template>
  <div v-if="c">
    <PageHeader :title="c.code + ' · ' + c.title" :crumb="t('tcd.crumb')" back="/">
      <el-tag size="large" :type="statusType(c.status)">{{ statusLabel(c.status) }}</el-tag>
      <span class="chip">{{ kindLabel(c.kind) }}</span>
      <span class="chip">v{{ c.current_version }}</span>
    </PageHeader>

    <div v-if="c.test_data?.behavior_review_id" class="callout" style="margin-bottom:14px">
      <router-link :to="{path:'/behavior-review/' + c.project_id, query:{point:c.test_data.behavior_review_id}}">
        查看验收依据 · {{ c.test_data.decision_ref }}
      </router-link>
      <span v-if="c.status === 'needs_review'">需求已变更，请从最新需求版本重新复核。原计划仍可用于历史复现。</span>
      <span v-else>重新生成会沿用复核时确认的断言。</span>
    </div>
    <div v-else-if="c.status !== 'active' || c.last_review" class="panel" style="margin-bottom:14px">
      <h3>用例评审</h3>
      <p v-if="c.last_review">{{ c.last_review.reviewer }} · {{ c.last_review.note }}</p>
      <template v-if="c.status !== 'active'">
        <el-input v-model="reviewNote" aria-label="用例评审意见" maxlength="500" placeholder="填写独立验收依据，或说明退回原因" />
        <div style="margin-top:12px">
          <el-button :disabled="!reviewNote.trim()" :loading="reviewBusy" @click="reviewCase('approve')">评审通过并启用</el-button>
          <el-button :disabled="!reviewNote.trim()" :loading="reviewBusy" @click="reviewCase('reject')">退回并停用</el-button>
        </div>
        <p v-if="reviewError" role="alert">{{ reviewError }}</p>
      </template>
    </div>
    <div class="panel spec">
      <div class="specmeta">
        <span class="sm"><i>{{ t('tcd.priority') }}</i><b class="prio" :class="c.priority?.toLowerCase()">{{ c.priority || 'P2' }}</b></span>
        <span class="sm"><i>{{ t('tcd.type') }}</i><b>{{ kindLabel(c.kind) }}</b></span>
        <span class="sm"><i>{{ t('tcd.status') }}</i><b>{{ statusLabel(c.status) }}</b></span>
        <span class="sm"><i>{{ t('tcd.version') }}</i><b>v{{ c.current_version }}</b></span>
        <span class="sm"><i>{{ t('tcd.author') }}</i><b>{{ c.author || '—' }}</b></span>
        <span class="sm"><i>{{ t('tcd.origin') }}</i><b>{{ originLabel(c.origin) }}</b></span>
        <span class="sm" v-if="c.tags?.length"><i>{{ t('tcd.tags') }}</i><b>{{ c.tags.join(' / ') }}</b></span>
      </div>
      <div class="specblock">
        <div class="sb-h">{{ t('tcd.preconditions') }}</div>
        <p>{{ c.preconditions || '—' }}</p>
      </div>
      <div class="specblock" v-if="dataChecks.length">
        <div class="sb-h">{{ t('tcd.dataChecks') }}</div>
        <div v-for="(c, i) in dataChecks" :key="i" class="datacheck">
          <span class="mono">{{ c.table }}</span><span>{{ c.assert }}</span>
        </div>
      </div>
      <div class="specblock" v-if="knowledgeRefs.length">
        <div class="sb-h">{{ t('tcd.knowledgeRefs') }}</div>
        <div class="row">
          <span v-for="r in knowledgeRefs" :key="r" class="chip">{{ r }}</span>
        </div>
      </div>
      <div class="specblock">
        <div class="sb-h">{{ t('tcd.steps') }}</div>
        <ol class="steps" v-if="c.steps?.length">
          <li v-for="(s, i) in c.steps" :key="i">
            <span class="snum">{{ i + 1 }}</span>
            <div class="sbody">
              <div class="saction">{{ s.action || s.step || '—' }}</div>
              <div class="sexp">{{ t('tcd.expected') }}：{{ s.expected || s.expect || '—' }}</div>
            </div>
          </li>
        </ol>
        <p v-else class="dim">还没有步骤，建议补「操作 + 预期」后再评审。</p>
      </div>
    </div>

    <div class="cols">
      <div class="side">
        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">{{ t('tcd.testCode') }}</span><span class="section-sub">{{ c.code_artifacts.length }} 个产物</span></div></div>
          <div v-if="c.code_artifacts.length" class="artifacts">
            <div v-for="a in c.code_artifacts" :key="a.id" class="artifact">
              <span class="aico"><el-icon><Document /></el-icon></span>
              <div class="amain">
                <div class="apath mono">{{ a.file_path }}</div>
                <div class="ameta">v{{ a.current_version }} · {{ statusLabel(a.status) }}</div>
              </div>
              <el-button size="small" type="primary" plain @click="$router.push('/code/' + a.id)">{{ t('tcd.openCode') }}</el-button>
            </div>
          </div>
          <div v-else class="callout warn">
            <el-icon class="ico"><WarningFilled /></el-icon>
            <span>还没有代码。先在下方填接口路径并「一键生成代码」，执行按钮才会亮。</span>
          </div>

          <div class="genbox">
            <div v-if="c.kind === 'api' && !c.test_data?.reviewed_check" class="genrow">
              <div class="gfield">
                <label>接口路径</label>
                <el-input v-model="path" placeholder="/api/health/" />
              </div>
              <div class="gfield" style="width:112px">
                <label>预期状态码</label>
                <el-input v-model="expectedStatus" placeholder="需确认" maxlength="3" />
              </div>
              <div class="gfield" style="width:112px">
                <label>方法</label>
                <el-select v-model="method">
                  <el-option label="GET" value="GET" /><el-option label="POST" value="POST" />
                  <el-option label="PUT" value="PUT" /><el-option label="DELETE" value="DELETE" />
                </el-select>
              </div>
            </div>
            <div v-if="c.kind === 'ui' || c.kind === 'api'" class="gfield">
              <label>代码引擎</label>
              <el-select v-model="language" style="width:100%">
                <el-option v-if="!isolated" label="TypeScript · Playwright Test（新引擎）" value="ts" />
                <el-option :label="isolated ? 'Python · pytest + Chromium' : 'Python · pytest + requests（旧引擎）'" value="py" />
              </el-select>
            </div>
            <el-button type="primary" style="width:100%" :loading="genBusy" @click="gen">
              <el-icon><MagicStick /></el-icon>一键生成代码
            </el-button>
            <div v-if="genMsg" class="callout" :class="genErr ? 'danger' : 'plain'" style="margin-top:10px">{{ genMsg }}</div>
            <p v-if="!isolated" class="panel-note" style="margin-top:10px">选 TypeScript 时生成 Playwright 规范文件（UI 为语义定位、接口为状态 / 结构 / 语义三层断言），由 TS 执行服务运行，执行后可下载 trace 回放。</p>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">执行</span></div></div>
          <div class="gfield">
            <label>{{ journey ? '路径重放版本' : isolated ? '隔离订单版本' : '被测服务地址' }}</label>
            <PathBuild v-if="journey" v-model="baseUrl"/>
            <OrderBuild v-else-if="isolated" v-model="baseUrl" />
            <el-input v-else v-model="baseUrl" placeholder="http://127.0.0.1:8000" @keyup.enter="run" />
          </div>
          <div class="row" style="margin-top:12px">
            <el-button type="success" size="large" :loading="runBusy" :disabled="!c.code_artifacts.length" @click="run" style="flex:1">
              <el-icon><VideoPlay /></el-icon>{{ runBusy ? '执行中…' : '执行（失败自动建 BUG）' }}
            </el-button>
            <el-button v-if="!isolated" :loading="ccBusy" :disabled="!c.code_artifacts.length || !baseUrl" @click="probeConcurrent">
              <el-icon><Connection /></el-icon>并发探测
            </el-button>
            <el-button v-if="lastTsResultId" @click="trace" title="下载本次 Playwright trace"><el-icon><Download /></el-icon>Trace</el-button>
          </div>
          <p v-if="!c.code_artifacts.length" class="panel-note" style="margin-top:8px">生成代码后执行按钮才会亮。</p>

          <div v-if="platformTags.length" class="platbox">
            <div class="sb-h">平台执行（{{ platformTags.join(' / ') }}）</div>
            <el-input v-model="platformRunJson" type="textarea" :rows="5"
                      :placeholder='platformPlaceholder' />
            <div class="row" style="margin-top:8px">
              <el-button type="warning" :loading="platBusy" @click="runPlatform">平台执行</el-button>
              <span class="dim" style="font-size:11.5px">驱动不可用或缺少配置会明确报错，不伪造结果。</span>
            </div>
          </div>

          <div class="genbox">
            <div class="sb-h">自动数据断言</div>
            <div class="row">
              <el-button size="small" :loading="agBusy" @click="openAssertions">
                <el-icon><MagicStick /></el-icon>自动生成断言
              </el-button>
              <el-button size="small" :loading="arBusy" @click="runAssertions">执行数据断言</el-button>
              <span class="dim" style="font-size:11.5px">{{ dataChecks.length }} 条已写入</span>
            </div>
            <p class="panel-note" style="margin:6px 0 0;font-size:11.5px">
              规则来自真实 schema；配置大模型后会补需求语义断言。应用后写入用例新版本，执行时自动跑。
            </p>
          </div>

          <div class="genbox">
            <div class="sb-h">探索式测试（真实请求）</div>
            <div class="genrow">
              <el-select v-model="exploreApiId" placeholder="选择接口" filterable style="flex:1">
                <el-option v-for="a in apis" :key="a.id" :label="`${a.method} ${a.path}`" :value="a.id" />
              </el-select>
              <el-select v-model="exploreStrategy" style="width:120px">
                <el-option label="混合" value="mixed" />
                <el-option label="边界" value="boundary" />
                <el-option label="必填缺失" value="missing" />
                <el-option label="两两组合" value="pairwise" />
              </el-select>
            </div>
            <div class="row" style="margin-top:8px">
              <el-button size="small" :loading="exPlanBusy" @click="planExplore">预览场景</el-button>
              <el-button size="small" type="warning" :loading="exRunBusy" @click="runExplore">
                执行探索（5xx 建 BUG）
              </el-button>
              <span class="dim" style="font-size:11.5px">{{ baseUrl ? '目标：' + baseUrl : '先填被测服务地址' }}</span>
            </div>
            <pre v-if="exploreResult" class="out">{{ exploreResult }}</pre>
          </div>

          <FlowEvidence v-if="flowResult" :cell="flowResult" />
          <pre v-if="runResult" class="out">{{ runResult }}</pre>
        </div>
      </div>

      <div class="side">
        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">来源需求</span><span class="section-sub">{{ c.requirements.length }} 个</span></div></div>
          <div v-if="c.requirements.length" class="linklist">
            <div v-for="r in c.requirements" :key="r.id" class="linkrow">
              <span class="liko"><el-icon><Document /></el-icon></span>
              <div class="limain">
                <div class="lititle"><EntityRef type="requirement" :id="r.id" :code="r.code" :title="r.title" /></div>
                <div class="lisub">需求 v{{ r.requirement_version }}</div>
              </div>
            </div>
          </div>
          <div v-else class="hintbox">未关联需求。可以回工作台建用例时从下拉里选，或进需求详情用智能生成。</div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">关联 BUG</span><span class="section-sub">{{ c.defects.length }} 个</span></div></div>
          <div v-if="c.defects.length" class="linklist">
            <div v-for="d in c.defects" :key="d.id" class="linkrow">
              <span class="liko bug"><el-icon><Warning /></el-icon></span>
              <div class="limain">
                <div class="lititle"><EntityRef type="defect" :id="d.id" :code="d.code" :title="d.title" /></div>
                <div class="lisub">{{ statusLabel(d.status) }}</div>
              </div>
            </div>
          </div>
          <div v-else class="hintbox">暂无 BUG。执行失败会自动生成，并按指纹去重。</div>
        </div>
      </div>
    </div>

    <el-dialog v-model="agDlg" title="自动生成的数据断言" width="780px">
      <p class="dim" style="margin:0 0 10px;font-size:12.5px">
        已通过只读校验；勾选后写入用例新版本。执行时查询结果为空 = 通过。
      </p>
      <el-table :data="agCands" height="360" @selection-change="(rows: any[]) => agPicked = rows">
        <el-table-column type="selection" width="44" />
        <el-table-column prop="title" label="断言" min-width="300" show-overflow-tooltip />
        <el-table-column prop="table" label="表" width="120" />
        <el-table-column prop="source" label="来源" width="80" />
        <el-table-column label="置信度" width="90">
          <template #default="scope">{{ Math.round((scope.row.confidence || 0) * 100) }}%</template>
        </el-table-column>
      </el-table>
      <div v-if="agNotes.length" class="hintbox" style="margin-top:10px">
        <div v-for="(n, i) in agNotes" :key="i" style="font-size:12px">{{ n }}</div>
      </div>
      <template #footer>
        <span class="dim" style="float:left;font-size:12px">已选 {{ agPicked.length }} 条</span>
        <el-button @click="agDlg = false">取消</el-button>
        <el-button type="primary" :loading="agApplyBusy" :disabled="!agPicked.length" @click="applyAssertions">
          应用所选
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import { api, downloadTrace } from '../api'
import { statusType, statusLabel } from '../status'
import { t } from '../i18n'
import OrderBuild from '../components/OrderBuild.vue'
import PathBuild from '../components/PathBuild.vue'
import FlowEvidence from '../components/FlowEvidence.vue'
import PageHeader from '../components/PageHeader.vue'
import EntityRef from '../components/EntityRef.vue'
import { Document, Warning, Right, MagicStick, WarningFilled, VideoPlay, Download } from '@element-plus/icons-vue'

const c = ref<any>(null)
const knowledgeRefs = computed(() => (c.value?.test_data?.knowledge_refs || []) as string[])
const dataChecks = computed(() => (c.value?.test_data?.data_checks || []) as any[])
const platformTags = computed(() => {
  const explicit = ((c.value?.tags || []) as string[])
    .filter((t: string) => t.startsWith('platform:'))
    .map((t: string) => t.split(':')[1])
    .filter((p: string) => p !== 'web' && p !== 'api')
  if (explicit.length) return explicit
  // App 用例常常只有 kind=app / android 标签，没有 platform:*；不补这一层，
  // 真正能跑 Appium 的用例在详情页反而看不到「平台执行」面板。
  if (c.value?.kind !== 'app') return []
  const lowered = ((c.value?.tags || []) as string[]).map((t: string) => t.toLowerCase())
  if (lowered.some((t: string) => t.includes('ios'))) return ['ios']
  return ['android']
})
const platformRunJson = ref('')
const platBusy = ref(false)
const platformPlaceholder = computed(() => platformTags.value[0] === 'macos'
  ? '{"steps":[{"action":"applescript","script":"return 2+2","expect_contains":"4"}]}'
  : '{"driver":"appium","appium_url":"http://127.0.0.1:4723","platform":"android","capabilities":{"platformName":"Android","deviceName":"Pixel"},"steps":[{"action":"find_text_contains","using":"accessibility id","value":"title","expect":"首页"},{"action":"screenshot"}]}')
async function runPlatform() {
  platBusy.value = true
  try {
    let cfg: any = null
    try { cfg = platformRunJson.value.trim() ? JSON.parse(platformRunJson.value) : null }
    catch { throw new Error('platform_run 必须是合法 JSON') }
    const r = await api.runPlatform(Number(route.params.id), { platform: platformTags.value[0], platform_run: cfg })
    const lines = [`平台执行：${r.platform} / ${r.engine} → ${r.status}`]
    if (r.output) lines.push(r.output)
    if (r.screenshots?.length) lines.push('截图：' + r.screenshots.join('、'))
    if (r.defect) lines.push('已建 BUG：' + r.defect.code)
    runResult.value = lines.join('\n')
    await load()
  } catch (e: any) { runResult.value = '平台执行失败：' + e.message }
  finally { platBusy.value = false }
}
// 用例类型标签走 i18n（接口 / UI / App）
function kindLabel(kind: string) {
  if (kind === 'api') return t('tcd.kindApi')
  if (kind === 'ui') return t('tcd.kindUi')
  return t('tcd.kindApp')
}
function originLabel(o: string) {
  return ({ manual: '手工创建', discovery: '接口发现', rule: '规则生成', llm: 'AI 生成', unknown: '历史数据' } as any)[o] || o || '—'
}
const path = ref(''), expectedStatus = ref(''), method = ref('GET')
const reviewNote = ref(''), reviewBusy = ref(false), reviewError = ref('')
async function reviewCase(action: string) {
  reviewBusy.value = true
  reviewError.value = ''
  try {
    await api.reviewCase(c.value.id, action, reviewNote.value.trim(), c.value.current_version)
    reviewNote.value = ''
    await load()
  } catch (error: any) { reviewError.value = error.message }
  finally { reviewBusy.value = false }
}
const language = ref('py'); const lastTsResultId = ref(0)
const baseUrl = ref(''); const runResult = ref(''); const genMsg = ref(''); const genErr = ref(false)
const genBusy = ref(false); const runBusy = ref(false); const ccBusy = ref(false)
const route = useRoute()
const journey = computed(() => c.value?.test_data?.reviewed_check?.mode === 'journey')
const isolated = computed(() => journey.value || c.value?.test_data?.reviewed_check?.mode === 'flow')
const flowResult = ref<any>()
async function load() {
  c.value = await api.testcase(Number(route.params.id))
  if (isolated.value && !baseUrl.value) baseUrl.value = journey.value ? 'lab://observed' : 'order://reference'
}
async function gen() {
  genErr.value = false; genMsg.value = ''; genBusy.value = true
  try {
    const manual = c.value.kind === 'api' && !c.value.test_data?.reviewed_check
    if (manual && (!path.value.startsWith('/') || !/^[1-5][0-9]{2}$/.test(expectedStatus.value)))
      throw new Error('请填写接口相对路径和经确认的预期状态码')
    const params = manual ? {method:method.value, path:path.value, expected_status:Number(expectedStatus.value)} : {}
    await api.generateCode(Number(route.params.id), {...params, language:language.value})
    genMsg.value = '已生成新代码版本'
    await load()
  }
  catch (e: any) { genErr.value = true; genMsg.value = e.message }
  finally { genBusy.value = false }
}
async function trace() {
  try { await downloadTrace(lastTsResultId.value) }
  catch (e: any) { runResult.value = 'Trace 下载失败：' + e.message }
}
async function run() {
  runResult.value = ''; lastTsResultId.value = 0; runBusy.value = true
  flowResult.value = undefined
  try {
    const r = await api.runTestcase(Number(route.params.id), baseUrl.value)
    flowResult.value = r.flow
    const lines = ['执行结果：' + r.status + '（用例 v' + r.testcase_version + '，代码 v' + r.code_version + '，引擎 ' + (r.engine || 'pytest') + '）']
    if (r.engine === 'playwright-ts' && r.result_id) lastTsResultId.value = r.result_id
    if (r.flaky_note) lines.push('🎲 ' + r.flaky_note)
    if (r.attribution) lines.push('归因：' + r.attribution.category + '（' + Math.round((r.attribution.confidence || 0) * 100) + '%）· ' + (r.attribution.reason || ''))
    if (r.environment_note) lines.push(r.environment_note)
    for (const d of (r.data_checks || [])) {
      lines.push(`数据断言 ${d.table}：${d.passed ? '通过' : '未通过'}` + (d.error ? '（' + d.error + '）' : (d.row_count !== undefined ? '（行数 ' + d.row_count + '）' : '')))
    }
    if (r.defect) lines.push('已自动生成 BUG：' + r.defect.code + (r.defect.created ? '（新建）' : '（与历史失败为同一缺陷，已去重）'))
    if (r.status === 'skipped') lines.push(r.reason || '本次未完成验证，请检查执行证据。')
    runResult.value = lines.join('\n')
    await load()
  } catch (e: any) { runResult.value = '执行没有成功：' + e.message }
  finally { runBusy.value = false }
}
async function probeConcurrent() {
  ccBusy.value = true
  try {
    const r = await api.runConcurrent(Number(route.params.id), baseUrl.value, 5)
    const lines = [`并发探测 ${r.method} ${r.path} × ${r.n}`,
      `状态码：${(r.statuses || []).join('、')}；不同响应体：${r.distinct_bodies}；平均 ${r.avg_ms}ms / 最慢 ${r.max_ms}ms`]
    if (r.signals?.length) lines.push('信号：' + r.signals.join('；'))
    lines.push(r.idempotent_hint ? '判定：写接口并发响应一致（仍需数据断言确认无重复写入）' : '判定：需要人工复核（状态不一致或多响应）')
    runResult.value = lines.join('\n')
  } catch (e: any) { runResult.value = '并发探测失败：' + e.message }
  finally { ccBusy.value = false }
}
// ---------- 自动断言 / 探索式 ----------
const apis = ref<any[]>([])
const agTable = ref<any>(null)
const pid = computed(() => c.value?.project_id || 0)
const agBusy = ref(false); const agDlg = ref(false); const agCands = ref<any[]>([])
const agNotes = ref<string[]>([]); const agPicked = ref<any[]>([]); const agApplyBusy = ref(false)
const arBusy = ref(false); const exploreApiId = ref<number | null>(null)
const exploreStrategy = ref('mixed'); const exPlanBusy = ref(false); const exRunBusy = ref(false)
const exploreResult = ref('')

async function loadApis() {
  try {
    const r = await api.listDiscovered(pid.value)
    apis.value = r.apis || []
    if (apis.value.length && !exploreApiId.value) exploreApiId.value = apis.value[0].id
  } catch { apis.value = [] }
}
async function openAssertions() {
  agBusy.value = true; agNotes.value = []
  try {
    const r = await api.generateAssertions(pid.value,
      { case_id: Number(route.params.id), use_llm: true })
    agCands.value = (r.candidates || []).filter((x: any) => x.kind === 'db')
    agNotes.value = r.notes || []
    agPicked.value = agCands.value.slice(0, Math.min(5, agCands.value.length))
    agDlg.value = true
    await nextTick()
    for (const row of agPicked.value) agTable.value?.toggleRowSelection(row, true)
    if (!agCands.value.length) runResult.value = '没有生成断言：' + (agNotes.value.join('；') || '知识库缺数据模型')
  } catch (e: any) { runResult.value = '断言生成失败：' + e.message }
  finally { agBusy.value = false }
}
async function applyAssertions() {
  agApplyBusy.value = true
  try {
    const r = await api.applyAssertions(Number(route.params.id), agPicked.value)
    agDlg.value = false
    runResult.value = `断言已写入 v${r.version}：新增 ${r.added.length} 条，跳过重复 ${r.skipped.length} 条，共 ${r.total_checks} 条`
    await load()
  } catch (e: any) { runResult.value = '断言写入失败：' + e.message }
  finally { agApplyBusy.value = false }
}
async function runAssertions() {
  arBusy.value = true
  try {
    const r = await api.runAssertions(Number(route.params.id))
    const lines = [`数据断言：${r.status}（失败 ${r.failed} / ${r.checks.length}）`]
    for (const c of r.checks || []) {
      lines.push(`· ${c.table || '—'} ${c.assert || ''}：${c.passed ? '通过' : '未通过'}` +
        (c.error ? '（' + c.error + '）' : (c.row_count !== undefined ? '（返回 ' + c.row_count + ' 行）' : '')))
    }
    if (r.defect) lines.push('已建 BUG：' + r.defect.code)
    runResult.value = lines.join('\n')
  } catch (e: any) { runResult.value = '数据断言执行失败：' + e.message }
  finally { arBusy.value = false }
}
async function planExplore() {
  if (!exploreApiId.value) { runResult.value = '先选择接口'; return }
  exPlanBusy.value = true
  try {
    const r = await api.exploratoryPlan(pid.value,
      { api_id: exploreApiId.value, strategy: exploreStrategy.value, max_cases: 40 })
    const lines = [`场景预览：${r.api}（${r.count} 个）`]
    for (const s of (r.scenarios || []).slice(0, 15)) lines.push('· ' + s.name)
    if (r.note) lines.push('说明：' + r.note)
    exploreResult.value = lines.join('\n')
  } catch (e: any) { exploreResult.value = '场景规划失败：' + e.message }
  finally { exPlanBusy.value = false }
}
async function runExplore() {
  if (!exploreApiId.value) { runResult.value = '先选择接口'; return }
  if (!baseUrl.value) { runResult.value = '先填被测服务地址（右侧「被测服务地址」）'; return }
  exRunBusy.value = true
  try {
    const r = await api.exploratoryRun(pid.value,
      { api_id: exploreApiId.value, base_url: baseUrl.value,
        strategy: exploreStrategy.value, max_cases: 40 })
    const lines = [`探索式执行：${r.total} 个场景，${r.duration_ms}ms`]
    const counts = r.counts || {}
    lines.push('分布：' + Object.entries(counts).map(([k, v]) => `${k} ${v}`).join(' / '))
    for (const f of (r.findings || []).slice(0, 10)) {
      lines.push(`· [${f.type}] ${f.name} → ${f.status} ${f.url}`)
    }
    if (r.defects?.length) lines.push('已建 BUG：' + r.defects.map((d: any) => d.code).join('、'))
    exploreResult.value = lines.join('\n')
  } catch (e: any) { exploreResult.value = '探索式执行失败：' + e.message }
  finally { exRunBusy.value = false }
}
onMounted(async () => { await load(); await loadApis() })
</script>

<style scoped>
.spec { margin-bottom: 18px; }
.specmeta { display: flex; flex-wrap: wrap; gap: 22px; padding-bottom: 14px; border-bottom: 1px solid var(--line-soft); }
.sm { display: flex; flex-direction: column; gap: 2px; }
.sm i { font-style: normal; font-size: 11px; color: var(--ink-3); }
.sm b { font-size: 13.5px; font-weight: 600; }
.prio.p0 { color: var(--danger); } .prio.p1 { color: var(--warn-ink); }
.specblock { margin-top: 14px; }
.sb-h { font-size: 11.5px; font-weight: 650; color: var(--ink-3); letter-spacing: .03em; margin-bottom: 6px; }
.specblock p { margin: 0; font-size: 13px; color: var(--ink-2); line-height: 1.7; }
.platbox { margin-top: 14px; padding-top: 12px; box-shadow: inset 0 1px 0 var(--line-soft); }
.datacheck { display: flex; gap: 10px; font-size: 12.5px; color: var(--ink-2); padding: 3px 0; }
.datacheck .mono { color: var(--brand-ink); }
.steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.steps li { display: flex; gap: 10px; align-items: flex-start; }
.snum { width: 20px; height: 20px; border-radius: 6px; background: var(--brand-soft); color: var(--brand-ink); font-size: 11px; font-weight: 700; display: grid; place-items: center; flex-shrink: 0; }
.saction { font-size: 13.5px; color: var(--ink); }
.sexp { font-size: 12.5px; color: var(--ink-3); margin-top: 2px; }
.cols { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap: 18px; align-items: start; }
.side { display: flex; flex-direction: column; gap: 18px; }
.artifacts { display: flex; flex-direction: column; gap: 8px; }
.artifact { display: flex; align-items: center; gap: 10px; padding: 10px 12px; border-radius: 10px; background: var(--surface-2); }
.aico { width: 30px; height: 30px; border-radius: 8px; display: grid; place-items: center; background: var(--brand-soft); color: var(--brand); flex-shrink: 0; }
.amain { flex: 1; min-width: 0; }
.apath { font-size: 12.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ameta { font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.genbox { margin-top: 16px; padding-top: 16px; box-shadow: inset 0 1px 0 var(--line-soft); }
.genrow { display: flex; gap: 10px; }
.gfield { margin-bottom: 12px; flex: 1; min-width: 0; }
.gfield label { display: block; font-size: 12.5px; font-weight: 600; color: var(--ink-2); margin-bottom: 6px; }
.linklist { display: flex; flex-direction: column; gap: 2px; }
.linkrow { display: flex; align-items: center; gap: 10px; padding: 9px 10px; border-radius: 9px; color: var(--ink); transition: background .15s var(--ease); }
.linkrow:hover { background: var(--surface-2); }
.linkrow:hover .ligo { opacity: 1; transform: none; }
.liko { width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center; flex-shrink: 0; background: var(--brand-soft); color: var(--brand); }
.liko.bug { background: var(--danger-soft); color: var(--danger); }
.limain { flex: 1; min-width: 0; }
.lititle { font-size: 13px; font-weight: 550; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lisub { font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.ligo { color: var(--ink-4); opacity: 0; transform: translateX(-3px); transition: all .18s var(--ease); }
.hintbox { padding: 12px 14px; border-radius: 10px; background: var(--surface-2); font-size: 12.5px; color: var(--ink-3); }
</style>
