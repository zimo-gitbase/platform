<template>
  <div>
    <div class="page-title">🚀 全流程测试</div>
    <p class="dim">一键把八个阶段串起来跑完：环境自检 → 需求与用例准备 → 代码生成 → 执行测试计划 → 接口 Fuzz → 安全扫描 → 性能检查 → 故障演练。跑完自动给出结论（通过 / 有条件通过 / 不通过）、总报告和 AI 测试主管简报——你只需要看报告。未启用的阶段会跳过；目标地址沿用各阶段原有白名单与安全边界。</p>

    <el-card class="section">
      <el-form label-width="110px" style="max-width:860px">
        <el-form-item label="被测地址">
          <el-input v-model="cfg.base_url" placeholder="接口/UI 执行与 Fuzz 的 base_url，如 http://127.0.0.1:8000" />
        </el-form-item>
        <el-form-item label="网页地址">
          <el-input v-model="cfg.web_url" placeholder="ZAP / Nuclei 的目标（留空用被测地址）" />
        </el-form-item>
        <el-form-item label="源码目录">
          <el-input v-model="cfg.code_dir" placeholder="本机绝对路径，供 Semgrep / OSV / Gitleaks 扫描，如 /Users/mac/项目/xxx" />
        </el-form-item>
        <el-form-item label="准备阶段">
          <el-checkbox v-model="cfg.env_check">环境自检</el-checkbox>
          <el-checkbox v-model="cfg.prepare_cases">需求与用例准备</el-checkbox>
          <el-checkbox v-model="cfg.auto_cases">缺用例时自动补生成</el-checkbox>
          <el-checkbox v-model="cfg.auto_code">缺代码时自动补生成</el-checkbox>
        </el-form-item>
        <el-form-item label="执行计划">
          <el-checkbox v-model="cfg.execute_plan">执行测试计划</el-checkbox>
          <el-select v-model="cfg.plan_id" clearable placeholder="留空 = 自动组建（项目全部用例）" style="width:320px;margin-left:12px">
            <el-option v-for="p in plans" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="接口 Fuzz">
          <el-checkbox v-model="cfg.fuzz">启用（需填被测地址与已发现的接口快照）</el-checkbox>
          <span class="dim" style="margin-left:12px">样例数</span>
          <el-input-number v-model="cfg.fuzz_examples" :min="1" :max="200" style="margin-left:6px" />
        </el-form-item>
        <el-form-item label="安全引擎">
          <el-checkbox-group v-model="cfg.security_engines">
            <el-checkbox value="semgrep">Semgrep（源码）</el-checkbox>
            <el-checkbox value="osv">OSV（依赖漏洞）</el-checkbox>
            <el-checkbox value="gitleaks">Gitleaks（密钥）</el-checkbox>
            <el-checkbox value="zap">ZAP（在线）</el-checkbox>
            <el-checkbox value="nuclei">Nuclei（在线）</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item label="性能检查">
          <el-input v-model="cfg.perf_target" placeholder="k6 目标 URL（留空跳过），如 http://127.0.0.1:8000/api/health/" style="max-width:420px" />
          <span class="dim" style="margin-left:12px">VU</span>
          <el-input-number v-model="perf.vus" :min="1" :max="200" style="margin-left:6px;width:110px" />
          <span class="dim" style="margin-left:12px">秒</span>
          <el-input-number v-model="perf.duration_s" :min="5" :max="300" style="margin-left:6px;width:110px" />
          <span class="dim" style="margin-left:12px">p95 上限 ms</span>
          <el-input-number v-model="perf.p95_ms" :min="1" :max="60000" style="margin-left:6px;width:120px" />
        </el-form-item>
        <el-form-item label="故障演练">
          <el-input v-model="cfg.chaos_target" placeholder="目标 URL（留空跳过）" style="max-width:420px" />
          <el-select v-model="cfg.chaos_toxic" style="width:150px;margin-left:12px">
            <el-option label="延迟注入" value="latency" />
            <el-option label="带宽限制" value="bandwidth" />
            <el-option label="超时断连" value="timeout" />
            <el-option label="分片延迟" value="slicer" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="starting" @click="start">▶ 一键开始全流程测试</el-button>
          <span class="dim" style="margin-left:12px">后台运行，可离开页面，回来在下方列表看进度与报告。</span>
        </el-form-item>
      </el-form>
    </el-card>

    <el-card class="section">
      <template #header><b>运行记录</b></template>
      <el-table :data="runs" size="small" @row-click="selectRun" highlight-current-row>
        <el-table-column prop="created_at" label="开始时间" width="180">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column prop="name" label="名称" min-width="200" />
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="row.status === 'done' ? 'success' : row.status === 'failed' ? 'danger' : 'warning'">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="结论" width="120">
          <template #default="{ row }">
            <el-tag v-if="row.verdict" :type="verdictType(row.verdict)">{{ verdictText(row.verdict) }}</el-tag>
            <span v-else class="dim">—</span>
          </template>
        </el-table-column>
      </el-table>
      <p v-if="!runs.length" class="dim">还没有全流程运行记录。</p>
    </el-card>

    <el-card v-if="current" class="section">
      <template #header>
        <b>{{ current.name }}</b>
        <el-tag style="margin-left:10px" :type="current.status === 'done' ? 'success' : current.status === 'failed' ? 'danger' : 'warning'">{{ statusText(current.status) }}</el-tag>
        <el-tag v-if="current.verdict" style="margin-left:8px" :type="verdictType(current.verdict)">{{ verdictText(current.verdict) }}</el-tag>
        <span style="float:right">
          <el-button size="small" @click="openReport('html')">查看报告</el-button>
          <el-button size="small" @click="downloadReport('md')">下载 MD 报告</el-button>
          <el-button size="small" type="primary" :loading="briefing" @click="genBriefForRun">生成主管简报</el-button>
        </span>
      </template>
      <div v-if="current.summary && current.summary.verdict_reasons && current.summary.verdict_reasons.length" style="margin-bottom:10px">
        <b>裁决依据：</b><span class="dim">{{ current.summary.verdict_reasons.join('；') }}</span>
      </div>
      <div v-for="s in current.stages" :key="s.key" class="stage-row">
        <el-tag :type="stageType(s.status)" size="small" style="width:76px;text-align:center">{{ stageStatusText(s.status) }}</el-tag>
        <b style="margin:0 10px">{{ s.name }}</b>
        <span class="dim">{{ stageSummaryText(s.summary) }}</span>
        <span v-if="s.note" class="dim" style="color:#c45656">（{{ s.note }}）</span>
      </div>
      <div v-if="current.ai_brief" style="margin-top:14px">
        <b>🧑‍💼 AI 测试主管简报</b><span v-if="current.ai_model" class="dim">（{{ current.ai_model }}）</span>
        <pre class="brief">{{ current.ai_brief }}</pre>
      </div>
    </el-card>

    <el-card class="section">
      <template #header>
        <b>主管简报</b>
        <el-button size="small" type="primary" style="float:right" :loading="briefing" @click="genBrief">生成项目简报</el-button>
      </template>
      <p class="dim">不必等全流程：随时让测试主管基于项目当前数据（缺陷、执行、覆盖、安全、性能）出一份汇报。大模型不可用时自动出规则版。</p>
      <div v-for="b in briefs" :key="b.id" style="margin-bottom:12px">
        <span class="dim">{{ fmtTime(b.created_at) }} · {{ b.source === 'pipeline' ? '全流程后' : '手动' }}{{ b.model ? ' · ' + b.model : '' }}</span>
        <pre class="brief">{{ b.content }}</pre>
      </div>
      <p v-if="!briefs.length" class="dim">暂无简报。</p>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, fetchPipelineReport } from '../api'

const route = useRoute()
const pid = Number(route.params.projectId)
const LS_KEY = 'pipeline_cfg_' + pid

const cfg = reactive<any>({
  base_url: '', web_url: '', code_dir: '',
  env_check: true, prepare_cases: true, auto_cases: true, auto_code: true,
  execute_plan: true, plan_id: null as number | null,
  fuzz: false, fuzz_examples: 30,
  security_engines: [] as string[],
  perf_target: '', chaos_target: '', chaos_toxic: 'latency',
})
const perf = reactive({ vus: 10, duration_s: 30, p95_ms: 500 })
const plans = ref<any[]>([])
const runs = ref<any[]>([])
const current = ref<any>(null)
const briefs = ref<any[]>([])
const starting = ref(false)
const briefing = ref(false)
let timer: any = null

function fmtTime(s: string) { return s ? new Date(s).toLocaleString('zh-CN', { hour12: false }) : '' }
function statusText(s: string) { return s === 'done' ? '已完成' : s === 'failed' ? '失败' : '运行中' }
function verdictText(v: string) { return v === 'pass' ? '✅ 通过' : v === 'conditional' ? '⚠️ 有条件通过' : '❌ 不通过' }
function verdictType(v: string) { return v === 'pass' ? 'success' : v === 'conditional' ? 'warning' : 'danger' }
function stageStatusText(s: string) { return ({ done: '完成', failed: '失败', skipped: '跳过', running: '运行中', pending: '等待' } as any)[s] || s }
function stageType(s: string) { return s === 'done' ? 'success' : s === 'failed' ? 'danger' : s === 'running' ? 'warning' : 'info' }
function stageSummaryText(sum: any): string {
  if (!sum || typeof sum !== 'object') return ''
  const parts: string[] = []
  for (const [k, v] of Object.entries(sum)) {
    if (v === null || v === undefined) continue
    if (Array.isArray(v)) { if (v.length) parts.push(`${k}: ${v.slice(0, 4).join('、')}${v.length > 4 ? '…' : ''}`) }
    else if (typeof v === 'object') parts.push(`${k}: ${Object.entries(v).map(([a, b]) => `${a}=${typeof b === 'object' ? '…' : b}`).slice(0, 4).join(' ')}`)
    else parts.push(`${k}: ${v}`)
    if (parts.join(' ').length > 220) break
  }
  return parts.join(' · ')
}

async function loadRuns(selectFirst = false) {
  const data = await api.listPipelineRuns(pid)
  runs.value = data.runs || data || []
  if (selectFirst && runs.value.length && !current.value) await selectRun(runs.value[0])
  if (current.value) {
    const fresh = runs.value.find((r: any) => r.id === current.value.id)
    if (fresh && fresh.status !== current.value.status) await selectRun(fresh)
  }
}
async function selectRun(row: any) {
  current.value = await api.pipelineRun(row.id)
  schedulePoll()
}
function schedulePoll() {
  if (timer) { clearTimeout(timer); timer = null }
  if (current.value && current.value.status === 'running') {
    timer = setTimeout(async () => { await loadRuns(); if (current.value) current.value = await api.pipelineRun(current.value.id); schedulePoll() }, 3000)
  }
}
async function start() {
  starting.value = true
  try {
    const config = { ...cfg, perf_config: { ...perf } }
    localStorage.setItem(LS_KEY, JSON.stringify({ cfg, perf }))
    const run = await api.createPipelineRun(pid, { config })
    ElMessage.success('全流程已启动，后台运行中')
    current.value = run
    await loadRuns()
    schedulePoll()
  } catch (e: any) { ElMessage.error(e.message || '启动失败') } finally { starting.value = false }
}
async function openReport(format: 'html' | 'md') {
  if (!current.value) return
  const { blob } = await fetchPipelineReport(current.value.id, format)
  const url = URL.createObjectURL(blob)
  window.open(url, '_blank')
}
async function downloadReport(format: 'md') {
  if (!current.value) return
  const { blob, filename } = await fetchPipelineReport(current.value.id, format)
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a'); a.href = url; a.download = filename; a.click()
  URL.revokeObjectURL(url)
}
async function genBrief() {
  briefing.value = true
  try { await api.createSupervisorBrief(pid, {}); await loadBriefs(); ElMessage.success('简报已生成') }
  catch (e: any) { ElMessage.error(e.message || '生成失败') } finally { briefing.value = false }
}
async function genBriefForRun() {
  if (!current.value) return
  briefing.value = true
  try {
    await api.createSupervisorBrief(pid, { pipeline_run_id: current.value.id })
    current.value = await api.pipelineRun(current.value.id)
    await loadBriefs(); ElMessage.success('简报已生成')
  } catch (e: any) { ElMessage.error(e.message || '生成失败') } finally { briefing.value = false }
}
async function loadBriefs() {
  const data = await api.listSupervisorBriefs(pid)
  briefs.value = data.briefs || data || []
}
onMounted(async () => {
  try {
    const saved = localStorage.getItem(LS_KEY)
    if (saved) { const { cfg: c, perf: p } = JSON.parse(saved); Object.assign(cfg, c || {}); Object.assign(perf, p || {}) }
  } catch { /* 忽略损坏的本地配置 */ }
  try { const d = await api.listPlans(pid); plans.value = d.plans || d || [] } catch { /* 计划列表失败不阻塞页面 */ }
  await loadRuns(true)
  await loadBriefs()
})
onUnmounted(() => { if (timer) clearTimeout(timer) })
</script>

<style scoped>
.stage-row { display: flex; align-items: center; padding: 6px 0; border-bottom: 1px dashed #e4e7ed; }
.brief { white-space: pre-wrap; word-break: break-word; background: #f7f9fc; border: 1px solid #e4e7ed; border-radius: 6px; padding: 12px; font-size: 13px; line-height: 1.7; margin: 8px 0 0; }
</style>
