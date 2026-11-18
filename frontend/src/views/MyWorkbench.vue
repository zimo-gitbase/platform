<template>
  <div>
    <PageHeader crumb="PLATFORM · OVERVIEW" title="工作台"
      sub="当前项目的数据总览。切换项目用左上角的项目切换器，建用例、导需求都会作用到当前项目。">
      <el-button @click="importDlg = true"><el-icon><Upload /></el-icon>导入需求</el-button>
      <el-button @click="openCaseDlg"><el-icon><Plus /></el-icon>新建用例</el-button>
      <el-button type="primary" @click="projDlg = true"><el-icon><Plus /></el-icon>新建项目</el-button>
    </PageHeader>

    <el-row :gutter="16" v-if="report">
      <el-col :span="6"><el-card class="kpi"><div class="kpi-label">需求总数</div><div class="kpi-num">{{ report.counts.requirements }}</div><div class="kpi-foot">覆盖率 {{ Math.round(report.coverage.rate * 100) }}%</div></el-card></el-col>
      <el-col :span="6"><el-card class="kpi"><div class="kpi-label">测试用例</div><div class="kpi-num">{{ report.counts.testcases }}</div><div class="kpi-foot">接口 / UI / App 三类</div></el-card></el-col>
      <el-col :span="6"><el-card class="kpi"><div class="kpi-label">执行通过率</div><div class="kpi-num">{{ Math.round(report.executions.pass_rate * 100) }}%</div><el-progress :percentage="Math.round(report.executions.pass_rate * 100)" :stroke-width="6" :show-text="false" color="#188038" /></el-card></el-col>
      <el-col :span="6"><el-card class="kpi"><div class="kpi-label">未关闭 BUG</div><div class="kpi-num" :class="{ warn: openDefects > 0 }">{{ openDefects }}</div><div class="kpi-foot">BUG 总数 {{ report.counts.defects }}</div></el-card></el-col>
    </el-row>

    <el-row :gutter="16" class="section">
      <el-col :span="16">
        <el-card>
          <div class="cardhead"><span class="cardtitle">全部项目</span><span class="cardsub">点「设为当前」切换，数据随当前项目联动</span></div>
          <el-table :data="store.projects" size="default" style="width:100%">
            <el-table-column label="项目" min-width="210">
              <template #default="s">
                <div class="projcell">
                  <span class="projavatar">{{ s.row.key.slice(0, 1) }}</span>
                  <div><div class="projname">{{ s.row.name }}</div><div class="projkey">{{ s.row.key }}</div></div>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="需求" width="70" align="center"><template #default="s">{{ counts[s.row.id]?.requirements ?? '–' }}</template></el-table-column>
            <el-table-column label="用例" width="70" align="center"><template #default="s">{{ counts[s.row.id]?.testcases ?? '–' }}</template></el-table-column>
            <el-table-column label="BUG" width="70" align="center"><template #default="s">{{ counts[s.row.id]?.defects ?? '–' }}</template></el-table-column>
            <el-table-column label="状态" width="100" align="center">
              <template #default="s"><el-tag v-if="s.row.id === store.currentId" size="small" type="success">当前项目</el-tag><span v-else class="dim">—</span></template>
            </el-table-column>
            <el-table-column label="操作" width="220">
              <template #default="s">
                <el-button size="small" plain :disabled="s.row.id === store.currentId" @click="store.select(s.row.id)">设为当前</el-button>
                <el-button size="small" text type="primary" @click="$router.push('/report/' + s.row.id)">报告</el-button>
                <el-button size="small" text type="primary" @click="$router.push('/matrix/' + s.row.id)">矩阵</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-empty v-if="!store.projects.length" description="还没有项目，点右上角「新建项目」开始" :image-size="72" />
        </el-card>

        <el-card class="section" v-if="overview">
          <div class="cardhead"><span class="cardtitle">{{ curName }} · 资产</span></div>
          <el-tabs v-model="tab">
            <el-tab-pane :label="'需求 (' + overview.requirements.length + ')'" name="req">
              <el-table :data="overview.requirements" size="small">
                <el-table-column prop="code" label="编号" width="105" />
                <el-table-column prop="title" label="标题" min-width="200" />
                <el-table-column label="版本" width="70"><template #default="s">v{{ s.row.current_version }}</template></el-table-column>
                <el-table-column label="状态" width="105"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
                <el-table-column label="操作" width="90"><template #default="s"><el-button size="small" text type="primary" @click="$router.push('/requirement/' + s.row.id)">查看</el-button></template></el-table-column>
              </el-table>
              <el-empty v-if="!overview.requirements.length" description="暂无需求：点上方「导入需求」，或在「接口发现」批量生成" :image-size="60" />
            </el-tab-pane>
            <el-tab-pane :label="'用例 (' + overview.testcases.length + ')'" name="case">
              <el-table :data="overview.testcases" size="small">
                <el-table-column prop="code" label="编号" width="105" />
                <el-table-column prop="title" label="标题" min-width="200" />
                <el-table-column prop="kind" label="类型" width="70" />
                <el-table-column label="版本" width="70"><template #default="s">v{{ s.row.current_version }}</template></el-table-column>
                <el-table-column label="状态" width="105"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
                <el-table-column label="操作" width="90"><template #default="s"><el-button size="small" text type="primary" @click="$router.push('/testcase/' + s.row.id)">查看</el-button></template></el-table-column>
              </el-table>
              <el-empty v-if="!overview.testcases.length" description="暂无用例：点上方「新建用例」，或进需求详情页用智能生成" :image-size="60" />
            </el-tab-pane>
            <el-tab-pane :label="'BUG (' + overview.defects.length + ')'" name="bug">
              <el-table :data="overview.defects" size="small">
                <el-table-column prop="code" label="编号" width="105" />
                <el-table-column prop="title" label="标题" min-width="200" />
                <el-table-column label="状态" width="105"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
                <el-table-column label="操作" width="90"><template #default="s"><el-button size="small" text type="primary" @click="$router.push('/defect/' + s.row.id)">查看</el-button></template></el-table-column>
              </el-table>
              <el-empty v-if="!overview.defects.length" description="暂无 BUG：用例执行失败会自动生成并挂钩，不需要审批" :image-size="60" />
            </el-tab-pane>
          </el-tabs>
        </el-card>
      </el-col>

      <el-col :span="8">
        <el-card>
          <div class="cardhead"><span class="cardtitle">快捷入口</span></div>
          <div class="quick">
            <el-button @click="go('/discovery/')"><el-icon><Connection /></el-icon>接口发现</el-button>
            <el-button @click="go('/plans/')"><el-icon><List /></el-icon>测试计划</el-button>
            <el-button @click="go('/report/')"><el-icon><DataAnalysis /></el-icon>测试报告</el-button>
            <el-button @click="go('/matrix/')"><el-icon><Share /></el-icon>追溯矩阵</el-button>
            <el-button @click="go('/security/')"><el-icon><Lock /></el-icon>安全扫描</el-button>
          </div>
        </el-card>
        <el-card class="section" v-if="report">
          <div class="cardhead"><span class="cardtitle">最近执行</span></div>
          <div v-for="x in report.recent_results" :key="x.result_id" class="recent">
            <div class="recent-main"><span class="mono">{{ x.testcase_code }}</span><span class="recent-title">{{ x.testcase_title }}</span></div>
            <el-tag size="small" :type="statusType(x.status)">{{ statusLabel(x.status) }}</el-tag>
          </div>
          <el-empty v-if="!report.recent_results.length" description="还没有执行记录" :image-size="60" />
        </el-card>
      </el-col>
    </el-row>

    <el-dialog v-model="projDlg" title="新建项目" width="440px">
      <el-form label-width="72px">
        <el-form-item label="项目名"><el-input v-model="pName" placeholder="如：订单系统" /></el-form-item>
        <el-form-item label="标识"><el-input v-model="pKey" placeholder="如：ORD（用于编号前缀）" /></el-form-item>
      </el-form>
      <div v-if="pMsg" :class="{ err: pErr }">{{ pMsg }}</div>
      <template #footer><el-button @click="projDlg = false">取消</el-button><el-button type="primary" @click="createProject">创建并设为当前</el-button></template>
    </el-dialog>

    <el-dialog v-model="caseDlg" title="新建测试用例" width="480px">
      <el-form label-width="84px">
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

    <el-dialog v-model="importDlg" title="导入需求文档" width="620px">
      <p class="dim" style="margin-top:0">Markdown 按标题自动拆分：每个 # 标题是一条需求。导入到当前项目「{{ curName }}」。</p>
      <el-input v-model="doc" type="textarea" :rows="10" placeholder="# 需求一&#10;内容...&#10;# 需求二&#10;内容..." />
      <div style="margin-top:10px">
        <span class="dim">或上传文件（.md / .txt / .docx / .pdf，同样会语义拆分）：</span>
        <input type="file" accept=".md,.txt,.docx,.pdf" @change="onFilePick" />
        <el-button size="small" @click="importFile" :disabled="!fileObj">上传并导入</el-button>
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
.kpi .kpi-label { font-size: 13px; color: #5f6368; }
.kpi .kpi-num { font-size: 34px; font-weight: 500; color: #202124; line-height: 1.3; }
.kpi .kpi-num.warn { color: #d93025; }
.kpi .kpi-foot { font-size: 12.5px; color: #80868b; }
.cardhead { display: flex; align-items: baseline; gap: 10px; margin-bottom: 10px; }
.cardtitle { font-size: 16px; font-weight: 500; }
.cardsub { font-size: 12.5px; color: #80868b; }
.projcell { display: flex; align-items: center; gap: 10px; }
.projavatar { width: 32px; height: 32px; border-radius: 9px; background: #e8f0fe; color: #1967d2;
  display: flex; align-items: center; justify-content: center; font-weight: 600; }
.projname { font-weight: 500; }
.projkey { font-size: 12px; color: #80868b; }
.dim { color: #9aa0a6; }
.quick { display: flex; flex-direction: column; gap: 8px; align-items: stretch; }
.quick .el-button { justify-content: flex-start; margin: 0; }
.recent { display: flex; justify-content: space-between; align-items: center; padding: 7px 0; border-bottom: 1px solid #f1f3f4; }
.recent-main { display: flex; gap: 8px; min-width: 0; }
.recent-title { color: #3c4043; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 150px; }
</style>
