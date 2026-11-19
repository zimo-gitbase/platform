<template>
  <div>
    <PageHeader crumb="概览 · 工作台" title="工作台"
      :sub="store.currentId ? '当前项目的数据总览。切换项目用左侧项目选择器；建用例、导需求都会作用到当前项目。' : '先建一个项目，或从左侧选择一个项目开始。'">
      <el-button @click="importDlg = true" :disabled="!store.currentId"><el-icon><Upload /></el-icon>导入需求</el-button>
      <el-button @click="openCaseDlg" :disabled="!store.currentId"><el-icon><Plus /></el-icon>新建用例</el-button>
      <el-button type="primary" @click="projDlg = true"><el-icon><Plus /></el-icon>新建项目</el-button>
    </PageHeader>

    <!-- 没有项目：先教一次，不留白屏 -->
    <div v-if="!store.projects.length" class="panel onboard">
      <div class="ob-art"><el-icon :size="30"><FolderOpened /></el-icon></div>
      <h2>还没有项目</h2>
      <p>项目是平台的数据边界：需求、用例、BUG、执行结果都挂在项目下。建一个项目，然后按右侧三步走。</p>
      <el-button type="primary" size="large" @click="projDlg = true">创建第一个项目</el-button>
      <div class="ob-steps">
        <div class="obs"><i>1</i><b>建项目</b><span>填项目名与标识前缀</span></div>
        <div class="obs"><i>2</i><b>导需求</b><span>Word / PDF / Markdown 自动拆分</span></div>
        <div class="obs"><i>3</i><b>生成用例</b><span>需求或用例一键出代码</span></div>
      </div>
    </div>

    <template v-else>
      <!-- 项目上下文 + 四个指标 -->
      <div class="projctx">
        <div class="pavatar">{{ (store.currentProject?.key || '?').slice(0, 1) }}</div>
        <div class="pmeta">
          <div class="pname">{{ store.currentProject?.name || '未选择项目' }}</div>
          <div class="pkey">项目标识 <span class="mono">{{ store.currentProject?.key || '—' }}</span> · 编号前缀</div>
        </div>
        <div class="pactions">
          <el-button size="small" @click="go('/report/')"><el-icon><DataAnalysis /></el-icon>项目报告</el-button>
          <el-button size="small" @click="go('/matrix/')"><el-icon><Share /></el-icon>追溯矩阵</el-button>
        </div>
      </div>

      <div class="grid grid-4 stagger" v-if="report">
        <div class="stat">
          <div class="stat-label">需求总数</div>
          <div class="stat-num">{{ report.counts.requirements }}</div>
          <div class="stat-foot">覆盖率 {{ Math.round(report.coverage.rate * 100) }}% · {{ report.coverage.covered }}/{{ report.coverage.requirements }} 已覆盖</div>
          <el-progress class="stat-spark" :percentage="Math.round(report.coverage.rate * 100)" :stroke-width="5" :show-text="false" color="var(--brand)" />
        </div>
        <div class="stat">
          <div class="stat-label">测试用例</div>
          <div class="stat-num">{{ report.counts.testcases }}</div>
          <div class="stat-foot">接口 / UI / App 三类</div>
        </div>
        <div class="stat" :class="passClass">
          <div class="stat-label">执行通过率</div>
          <div class="stat-num" :class="passClass">{{ Math.round(report.executions.pass_rate * 100) }}%</div>
          <div class="stat-foot">共执行 {{ report.counts.executions }} 次</div>
          <el-progress class="stat-spark" :percentage="Math.round(report.executions.pass_rate * 100)" :stroke-width="5" :show-text="false" :color="passColor" />
        </div>
        <div class="stat" :class="{ danger: openDefects > 0 }">
          <div class="stat-label">未关闭 BUG</div>
          <div class="stat-num" :class="{ danger: openDefects > 0 }">{{ openDefects }}</div>
          <div class="stat-foot">BUG 总数 {{ report.counts.defects }}</div>
        </div>
      </div>
      <div v-else class="grid grid-4">
        <div v-for="i in 4" :key="i" class="stat"><div class="skeleton" style="height:12px;width:64px"></div>
          <div class="skeleton" style="height:30px;width:88px;margin-top:10px"></div></div>
      </div>

      <div class="cols">
        <div class="col-main">
          <!-- 下一步：把「我该干什么」写在最显眼的地方 -->
          <div class="next card-lite" v-if="nextStep">
            <div class="next-ico"><el-icon :size="18"><Guide /></el-icon></div>
            <div class="next-body">
              <div class="next-title">下一步：{{ nextStep.title }}</div>
              <div class="next-desc">{{ nextStep.desc }}</div>
            </div>
            <el-button :type="nextStep.primary ? 'primary' : 'default'" @click="nextStep.action">
              {{ nextStep.cta }}<el-icon class="el-icon--right"><Right /></el-icon>
            </el-button>
          </div>

          <div class="panel">
            <div class="panel-head">
              <div class="left"><span class="panel-title">项目资产</span><span class="section-sub">{{ curName }}</span></div>
            </div>
            <el-tabs v-model="tab">
              <el-tab-pane :label="'需求 ' + (overview?.requirements.length ?? 0)" name="req">
                <el-table :data="overview?.requirements || []" size="small">
                  <el-table-column prop="code" label="编号" width="112"><template #default="s"><span class="mono">{{ s.row.code }}</span></template></el-table-column>
                  <el-table-column prop="title" label="标题" min-width="220" />
                  <el-table-column label="版本" width="72"><template #default="s"><span class="chip">v{{ s.row.current_version }}</span></template></el-table-column>
                  <el-table-column label="状态" width="104"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
                  <el-table-column label="" width="86" align="right"><template #default="s"><el-button size="small" text type="primary" @click="$router.push('/requirement/' + s.row.id)">查看</el-button></template></el-table-column>
                </el-table>
                <div v-if="!overview?.requirements.length" class="empty">
                  <div class="art"><el-icon :size="22"><Document /></el-icon></div>
                  <div class="t">还没有需求</div>
                  <div class="d">点右上角「导入需求」，或在「接口发现」批量生成。</div>
                </div>
              </el-tab-pane>
              <el-tab-pane :label="'用例 ' + (overview?.testcases.length ?? 0)" name="case">
                <el-table :data="overview?.testcases || []" size="small">
                  <el-table-column prop="code" label="编号" width="112"><template #default="s"><span class="mono">{{ s.row.code }}</span></template></el-table-column>
                  <el-table-column prop="title" label="标题" min-width="220" />
                  <el-table-column label="类型" width="76"><template #default="s"><span class="chip">{{ s.row.kind }}</span></template></el-table-column>
                  <el-table-column label="版本" width="72"><template #default="s"><span class="chip">v{{ s.row.current_version }}</span></template></el-table-column>
                  <el-table-column label="状态" width="104"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
                  <el-table-column label="" width="86" align="right"><template #default="s"><el-button size="small" text type="primary" @click="$router.push('/testcase/' + s.row.id)">查看</el-button></template></el-table-column>
                </el-table>
                <div v-if="!overview?.testcases.length" class="empty">
                  <div class="art"><el-icon :size="22"><Tickets /></el-icon></div>
                  <div class="t">还没有用例</div>
                  <div class="d">点右上角「新建用例」，或进需求详情页用「智能生成」。</div>
                </div>
              </el-tab-pane>
              <el-tab-pane :label="'BUG ' + (overview?.defects.length ?? 0)" name="bug">
                <el-table :data="overview?.defects || []" size="small">
                  <el-table-column prop="code" label="编号" width="112"><template #default="s"><span class="mono">{{ s.row.code }}</span></template></el-table-column>
                  <el-table-column prop="title" label="标题" min-width="220" />
                  <el-table-column label="状态" width="104"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
                  <el-table-column label="" width="86" align="right"><template #default="s"><el-button size="small" text type="primary" @click="$router.push('/defect/' + s.row.id)">查看</el-button></template></el-table-column>
                </el-table>
                <div v-if="!overview?.defects.length" class="empty">
                  <div class="art"><el-icon :size="22"><CircleCheck /></el-icon></div>
                  <div class="t">暂无 BUG</div>
                  <div class="d">用例执行失败会自动生成并挂钩需求，不需要审批。</div>
                </div>
              </el-tab-pane>
            </el-tabs>
          </div>

          <div class="panel">
            <div class="panel-head">
              <div class="left"><span class="panel-title">全部项目</span><span class="section-sub">点「设为当前」切换，全站数据随之联动</span></div>
            </div>
            <el-table :data="store.projects" size="default" style="width:100%">
              <el-table-column label="项目" min-width="230">
                <template #default="s">
                  <div class="projcell">
                    <span class="projavatar">{{ s.row.key.slice(0, 1) }}</span>
                    <div><div class="projname">{{ s.row.name }}</div><div class="projkey mono">{{ s.row.key }}</div></div>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="需求" width="76" align="center"><template #default="s">{{ counts[s.row.id]?.requirements ?? '–' }}</template></el-table-column>
              <el-table-column label="用例" width="76" align="center"><template #default="s">{{ counts[s.row.id]?.testcases ?? '–' }}</template></el-table-column>
              <el-table-column label="BUG" width="76" align="center"><template #default="s">{{ counts[s.row.id]?.defects ?? '–' }}</template></el-table-column>
              <el-table-column label="状态" width="110" align="center">
                <template #default="s"><el-tag v-if="s.row.id === store.currentId" size="small" type="success">当前项目</el-tag><span v-else class="dim">—</span></template>
              </el-table-column>
              <el-table-column label="" width="210" align="right">
                <template #default="s">
                  <el-button size="small" plain :disabled="s.row.id === store.currentId" @click="store.select(s.row.id)">设为当前</el-button>
                  <el-button size="small" text type="primary" @click="$router.push('/report/' + s.row.id)">报告</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </div>

        <div class="col-side">
          <div class="panel">
            <div class="panel-head"><div class="left"><span class="panel-title">快捷入口</span></div></div>
            <div class="quick">
              <button class="qitem" @click="go('/pipeline/')">
                <span class="qico brand"><el-icon><Promotion /></el-icon></span>
                <span class="qtext"><b>全流程测试</b><i>八个阶段一键跑完</i></span>
                <el-icon class="qgo"><Right /></el-icon>
              </button>
              <button class="qitem" @click="go('/discovery/')">
                <span class="qico"><el-icon><Connection /></el-icon></span>
                <span class="qtext"><b>接口发现</b><i>OpenAPI / 源码 / Postman</i></span>
                <el-icon class="qgo"><Right /></el-icon>
              </button>
              <button class="qitem" @click="go('/plans/')">
                <span class="qico"><el-icon><Tickets /></el-icon></span>
                <span class="qtext"><b>测试计划</b><i>批量执行与定时回归</i></span>
                <el-icon class="qgo"><Right /></el-icon>
              </button>
              <button class="qitem" @click="go('/security/')">
                <span class="qico"><el-icon><Lock /></el-icon></span>
                <span class="qtext"><b>安全扫描</b><i>五个引擎 + 基线比对</i></span>
                <el-icon class="qgo"><Right /></el-icon>
              </button>
            </div>
          </div>

          <div class="panel" v-if="report">
            <div class="panel-head">
              <div class="left"><span class="panel-title">最近执行</span></div>
              <span class="section-sub">最新 {{ report.recent_results.length }} 条</span>
            </div>
            <div v-for="x in report.recent_results" :key="x.result_id" class="recent">
              <span class="rdot" :class="x.status"></span>
              <div class="rmain"><span class="mono rcode">{{ x.testcase_code }}</span><span class="rtitle">{{ x.testcase_title }}</span></div>
              <el-tag size="small" :type="statusType(x.status)">{{ statusLabel(x.status) }}</el-tag>
            </div>
            <div v-if="!report.recent_results.length" class="empty" style="padding:26px 10px">
              <div class="t">还没有执行记录</div>
              <div class="d">到「测试计划」或「全流程测试」跑一次。</div>
            </div>
          </div>
        </div>
      </div>
    </template>

    <el-dialog v-model="projDlg" title="新建项目" width="460px">
      <el-form label-position="top">
        <el-form-item label="项目名"><el-input v-model="pName" placeholder="如：订单系统" /></el-form-item>
        <el-form-item label="项目标识"><el-input v-model="pKey" placeholder="如：ORD（用例/BUG 编号前缀）" /></el-form-item>
      </el-form>
      <div v-if="pMsg" :class="{ err: pErr }">{{ pMsg }}</div>
      <template #footer><el-button @click="projDlg = false">取消</el-button><el-button type="primary" @click="createProject">创建并设为当前</el-button></template>
    </el-dialog>

    <el-dialog v-model="caseDlg" title="新建测试用例" width="500px">
      <el-form label-position="top">
        <el-form-item label="所属项目"><el-input :model-value="curName" disabled /></el-form-item>
        <el-form-item label="用例标题"><el-input v-model="cTitle" placeholder="如：健康检查接口" /></el-form-item>
        <el-form-item label="类型">
          <el-select v-model="cKind" style="width:100%">
            <el-option label="接口" value="api" /><el-option label="UI" value="ui" /><el-option label="App" value="app" />
          </el-select>
        </el-form-item>
        <el-form-item label="关联需求">
          <el-select v-model="cReq" clearable placeholder="可不选" style="width:100%">
            <el-option v-for="r in overview?.requirements || []" :key="r.id" :label="r.code + ' ' + r.title" :value="r.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <div v-if="cMsg" :class="{ err: cErr }">{{ cMsg }}</div>
      <template #footer><el-button @click="caseDlg = false">取消</el-button><el-button type="primary" @click="createCase">创建用例</el-button></template>
    </el-dialog>

    <el-dialog v-model="importDlg" title="导入需求文档" width="640px">
      <p class="dim" style="margin-top:0;line-height:1.7">Markdown 按标题自动拆分：每个 # 标题是一条需求。导入到当前项目「{{ curName }}」。</p>
      <el-input v-model="doc" type="textarea" :rows="9" placeholder="# 需求一&#10;内容...&#10;# 需求二&#10;内容..." />
      <div class="filezone">
        <el-icon><UploadFilled /></el-icon>
        <div>
          <div class="ft">或上传文件</div>
          <div class="fd">支持 .md / .txt / .docx / .pdf，同样会语义拆分</div>
        </div>
        <input type="file" accept=".md,.txt,.docx,.pdf" @change="onFilePick" />
        <el-button size="small" :disabled="!fileObj" @click="importFile">上传并导入</el-button>
      </div>
      <div v-if="iMsg" :class="{ err: iErr }" style="margin-top:8px">{{ iMsg }}</div>
      <template #footer><el-button @click="importDlg = false">取消</el-button><el-button type="primary" @click="importDoc">解析并导入</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { usePlatformStore } from '../store'
import { statusType, statusLabel } from '../status'
import PageHeader from '../components/PageHeader.vue'
import { Upload, Plus, Right, Document, Tickets, CircleCheck, Connection, Lock, Promotion, Guide, FolderOpened, DataAnalysis, Share, UploadFilled } from '@element-plus/icons-vue'

const store = usePlatformStore(); const router = useRouter()
const overview = ref<any>(null); const report = ref<any>(null)
const counts = ref<Record<number, any>>({}); const tab = ref('req')
const projDlg = ref(false); const caseDlg = ref(false); const importDlg = ref(false)
const pName = ref(''); const pKey = ref(''); const pMsg = ref(''); const pErr = ref(false)
const cTitle = ref(''); const cKind = ref('api'); const cReq = ref<any>(null); const cMsg = ref(''); const cErr = ref(false)
const doc = ref(''); const iMsg = ref(''); const iErr = ref(false)

const curName = computed(() => store.currentProject ? store.currentProject.key + ' · ' + store.currentProject.name : '未选择项目')
const openDefects = computed(() => {
  if (!report.value) return 0
  const closed = ['fixed', 'verified', 'closed']
  return Object.entries(report.value.defects_by_status || {})
    .filter(([s]) => !closed.includes(s)).reduce((a, [, n]: any) => a + n, 0)
})
const passClass = computed(() => {
  if (!report.value) return ''
  const r = report.value.executions.pass_rate
  return r >= 0.9 ? '' : r >= 0.7 ? 'warn' : 'danger'
})
const passColor = computed(() => passClass.value === 'danger' ? 'var(--danger)' : passClass.value === 'warn' ? 'var(--warn)' : 'var(--ok)')

// 下一步建议：只根据已有数据推导，不新增任何功能
const nextStep = computed(() => {
  if (!report.value || !overview.value) return null
  const reqs = overview.value.requirements.length
  const cases = overview.value.testcases.length
  const execs = report.value.counts.executions
  if (!reqs) return { title: '导入需求', desc: '没有需求就没有追溯链的起点。可以把需求文档拆成条目导入。', cta: '导入需求', primary: true, action: () => (importDlg.value = true) }
  if (!cases) return { title: '为需求生成用例', desc: '需求已就绪。进需求详情用「智能生成」，一次得到正向/异常/权限/边界用例。', cta: '查看需求', primary: true, action: () => router.push('/requirement/' + overview.value.requirements[0].id) }
  if (!execs) return { title: '执行一次测试计划', desc: '用例有了但还没跑过。建计划批量执行，失败会自动建 BUG。', cta: '去测试计划', primary: true, action: () => go('/plans/') }
  if (openDefects.value) return { title: '处理未关闭缺陷', desc: `当前有 ${openDefects.value} 个未关闭 BUG，先看阻塞主流程的那个。`, cta: '看测试报告', primary: false, action: () => go('/report/') }
  return { title: '跑一次全流程测试', desc: '资产齐了，用一键全流程做整体体检，跑完自动出结论与主管简报。', cta: '全流程测试', primary: true, action: () => go('/pipeline/') }
})
function go(prefix: string) { if (store.currentId) router.push(prefix + store.currentId) }
async function loadCurrent() {
  if (!store.currentId) { overview.value = null; report.value = null; return }
  const id = store.currentId
  const [rq, tc, df, rp] = await Promise.all([api.listRequirements(id), api.listTestcases(id), api.listDefects(id), api.report(id)])
  overview.value = { requirements: rq.requirements, testcases: tc.testcases, defects: df.defects }
  report.value = rp
}
async function loadCounts() {
  for (const p of store.projects) {
    try { const rp = await api.report(p.id); counts.value[p.id] = rp.counts } catch { /* 忽略单个失败 */ }
  }
}
async function createProject() {
  pErr.value = false; pMsg.value = ''
  if (!pName.value.trim() || !pKey.value.trim()) { pErr.value = true; pMsg.value = '项目名和标识都要填'; return }
  try {
    const r = await api.createProject(pName.value.trim(), pKey.value.trim())
    await store.loadProjects(); store.select(r.id)
    projDlg.value = false; pName.value = ''; pKey.value = ''
  } catch (e: any) { pErr.value = true; pMsg.value = e.message }
}
function openCaseDlg() { cMsg.value = ''; caseDlg.value = true }
async function createCase() {
  cErr.value = false; cMsg.value = ''
  if (!store.currentId) { cErr.value = true; cMsg.value = '请先新建或选择一个项目'; return }
  if (!cTitle.value.trim()) { cErr.value = true; cMsg.value = '用例标题不能为空'; return }
  const body: any = { title: cTitle.value.trim(), kind: cKind.value }
  if (cReq.value) body.requirement_id = cReq.value
  try {
    const r = await api.createTestcase(store.currentId, body)
    caseDlg.value = false; cTitle.value = ''
    await loadCurrent(); router.push('/testcase/' + r.id)
  } catch (e: any) { cErr.value = true; cMsg.value = e.message }
}
const fileObj = ref<File | null>(null)
function onFilePick(e: Event) { fileObj.value = (e.target as HTMLInputElement).files?.[0] || null }
async function importFile() {
  iErr.value = false; iMsg.value = ''
  if (!store.currentId) { iErr.value = true; iMsg.value = '请先新建或选择一个项目'; return }
  if (!fileObj.value) return
  try {
    const r = await api.importRequirementsFile(store.currentId, fileObj.value)
    iMsg.value = '文件已解析，导入 ' + r.created.length + ' 条需求'
    fileObj.value = null; await loadCurrent(); tab.value = 'req'
    setTimeout(() => { importDlg.value = false }, 600)
  } catch (e: any) { iErr.value = true; iMsg.value = e.message }
}
async function importDoc() {
  iErr.value = false; iMsg.value = ''
  if (!store.currentId) { iErr.value = true; iMsg.value = '请先新建或选择一个项目'; return }
  if (!doc.value.trim()) { iErr.value = true; iMsg.value = '文档是空的，先把 Markdown 内容粘进来'; return }
  try {
    const r = await api.importRequirements(store.currentId, '需求文档', doc.value)
    iMsg.value = '已拆分导入 ' + r.created.length + ' 条需求'
    doc.value = ''; await loadCurrent(); tab.value = 'req'
    setTimeout(() => { importDlg.value = false }, 600)
  } catch (e: any) { iErr.value = true; iMsg.value = e.message }
}
watch(() => store.currentId, loadCurrent)
watch(() => store.projects.length, loadCounts)
onMounted(async () => { await loadCurrent(); await loadCounts() })
</script>

<style scoped>
/* 项目上下文 */
.projctx {
  display: flex; align-items: center; gap: 14px; margin-bottom: 18px;
  padding: 14px 18px; border-radius: var(--r-lg); background: var(--surface);
  box-shadow: var(--shadow-sm);
}
.pavatar {
  width: 42px; height: 42px; border-radius: 12px; display: grid; place-items: center;
  background: linear-gradient(180deg, #339cff, #007aff); color: #fff;
  font-size: 17px; font-weight: 600;
  box-shadow: 0 1px 2px rgba(0, 0, 0, .16), inset 0 .5px 0 rgba(255, 255, 255, .45);
}
.pmeta { flex: 1; min-width: 0; }
.pname { font-size: 16px; font-weight: 650; letter-spacing: -.01em; }
.pkey { font-size: 12px; color: var(--ink-3); margin-top: 2px; }
.pactions { display: flex; gap: 8px; }

.cols { display: grid; grid-template-columns: minmax(0, 1fr) 336px; gap: 18px; margin-top: 18px; align-items: start; }
.col-main, .col-side { display: flex; flex-direction: column; gap: 18px; min-width: 0; }
@media (max-width: 1180px) { .cols { grid-template-columns: minmax(0, 1fr); } }

/* 下一步 */
.card-lite {
  display: flex; align-items: center; gap: 14px; padding: 16px 18px; border-radius: var(--r-lg);
  background: var(--brand-soft);
  box-shadow: 0 0 0 .5px rgba(0,122,255,.14);
}
.next-ico {
  width: 38px; height: 38px; border-radius: 11px; flex-shrink: 0; display: grid; place-items: center;
  background: #fff; color: var(--brand); box-shadow: var(--shadow-xs);
}
.next-body { flex: 1; min-width: 0; }
.next-title { font-size: 14px; font-weight: 650; color: var(--ink); letter-spacing: -.01em; }
.next-desc { font-size: 12.5px; color: var(--ink-2); margin-top: 2px; line-height: 1.6; }

/* 快速入口 */
.quick { display: flex; flex-direction: column; gap: 6px; }
.qitem {
  display: flex; align-items: center; gap: 11px; width: 100%; padding: 10px 10px;
  border: none; background: transparent; border-radius: 11px; cursor: pointer;
  font-family: inherit; text-align: left; transition: all .18s var(--ease);
}
.qitem:hover { background: var(--surface-2); transform: translateX(2px); }
.qitem:hover .qgo { opacity: 1; transform: none; }
.qico {
  width: 34px; height: 34px; border-radius: 10px; flex-shrink: 0; display: grid; place-items: center;
  background: var(--surface-2); color: var(--ink-2);
}
.qico.brand { background: var(--brand-soft); color: var(--brand); }
.qtext { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.qtext b { font-size: 13.5px; font-weight: 600; color: var(--ink); }
.qtext i { font-style: normal; font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.qgo { color: var(--ink-4); opacity: 0; transform: translateX(-4px); transition: all .18s var(--ease); }

/* 最近执行 */
.recent { display: flex; align-items: center; gap: 10px; padding: 9px 2px; }
.recent + .recent { box-shadow: inset 0 1px 0 var(--line-soft); }
.rdot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; background: var(--ink-4); }
.rdot.passed { background: var(--ok); }
.rdot.failed { background: var(--danger); }
.rdot.skipped { background: var(--ink-4); }
.rmain { flex: 1; min-width: 0; display: flex; align-items: baseline; gap: 8px; }
.rcode { color: var(--ink-3); flex-shrink: 0; }
.rtitle { color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: 13px; }

/* 项目表 */
.projcell { display: flex; align-items: center; gap: 10px; }
.projavatar {
  width: 32px; height: 32px; border-radius: 9px; background: var(--brand-soft); color: var(--brand-ink);
  display: grid; place-items: center; font-weight: 700; flex-shrink: 0;
}
.projname { font-weight: 600; font-size: 13.5px; }
.projkey { font-size: 11.5px; color: var(--ink-3); }

/* 空项目引导 */
.onboard {
  text-align: center; padding: 46px 32px; display: flex; flex-direction: column; align-items: center;
}
.ob-art {
  width: 64px; height: 64px; border-radius: 18px; display: grid; place-items: center;
  background: var(--brand-soft); color: var(--brand); margin-bottom: 18px;
}
.onboard h2 { font-size: 20px; font-weight: 650; letter-spacing: -.02em; margin: 0 0 8px; }
.onboard p { color: var(--ink-2); font-size: 13.5px; line-height: 1.75; max-width: 520px; margin: 0 0 22px; }
.ob-steps { display: flex; gap: 14px; margin-top: 34px; flex-wrap: wrap; justify-content: center; }
.obs {
  display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 16px 22px;
  border-radius: 12px; background: var(--surface-2); min-width: 168px;
}
.obs i {
  width: 22px; height: 22px; border-radius: 50%; background: #fff; color: var(--brand-ink);
  font-style: normal; font-size: 11px; font-weight: 700; display: grid; place-items: center;
  box-shadow: var(--shadow-xs); margin-bottom: 4px;
}
.obs b { font-size: 13px; }
.obs span { font-size: 11.5px; color: var(--ink-3); }

/* 文件上传区 */
.filezone {
  display: flex; align-items: center; gap: 12px; margin-top: 12px; padding: 12px 14px;
  border-radius: 11px; background: var(--surface-2); font-size: 13px; color: var(--ink-2);
}
.filezone .el-icon { font-size: 20px; color: var(--ink-3); }
.filezone .ft { font-weight: 600; font-size: 13px; }
.filezone .fd { font-size: 11.5px; color: var(--ink-3); }
.filezone input[type=file] { max-width: 190px; font-size: 11.5px; }
.filezone .el-button { margin-left: auto; }
</style>
