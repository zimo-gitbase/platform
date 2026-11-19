<template>
  <div>
    <PageHeader crumb="执行与验证 · 全流程测试" title="全流程测试"
      sub="一键把八个阶段串起来跑完：环境自检 → 需求与用例准备 → 代码生成 → 执行计划 → 接口 Fuzz → 安全扫描 → 性能检查 → 故障演练。跑完自动给结论、总报告和 AI 主管简报。">
      <el-tag v-if="current" :type="current.status === 'done' ? 'success' : current.status === 'failed' ? 'danger' : 'warning'" size="large">
        {{ statusText(current.status) }}
      </el-tag>
    </PageHeader>

    <!-- 阶段可视化：先告诉用户这一键会做什么 -->
    <div class="stages-strip">
      <div v-for="(s, i) in stages" :key="s.name" class="strip-item" :class="{ on: stripActive(i) }">
        <span class="si-ico"><el-icon><component :is="s.icon" /></el-icon></span>
        <span class="si-name">{{ s.name }}</span>
        <span class="si-no">{{ i + 1 }}</span>
      </div>
    </div>

    <div class="panel config">
      <div class="panel-head">
        <div class="left"><span class="panel-title">本次配置</span><span class="section-sub">配置按项目保存在浏览器，下次自动带出</span></div>
        <span class="step-hint"><el-icon><InfoFilled /></el-icon>配好目标后点右下角开始</span>
      </div>

      <div class="cfggrid">
        <div class="cfgblock">
          <div class="cb-title"><el-icon><Aim /></el-icon>目标</div>
          <div class="field"><label>被测地址</label><el-input v-model="cfg.base_url" placeholder="接口 / UI 执行与 Fuzz 的 base_url" /></div>
          <div class="field"><label>网页地址</label><el-input v-model="cfg.web_url" placeholder="ZAP / Nuclei 目标（留空用被测地址）" /></div>
          <div class="field"><label>源码目录</label><el-input v-model="cfg.code_dir" placeholder="本机绝对路径，供 Semgrep / OSV / Gitleaks" /></div>
        </div>

        <div class="cfgblock">
          <div class="cb-title"><el-icon><SetUp /></el-icon>准备阶段</div>
          <div class="toggles">
            <div v-for="t in prepareToggles" :key="t.key" class="tg" :class="{ on: cfg[t.key] }" @click="toggleCfg(t.key)">
              <el-checkbox :model-value="cfg[t.key]" @click.stop @change="toggleCfg(t.key)" /><span>{{ t.label }}</span>
            </div>
          </div>
        </div>

        <div class="cfgblock">
          <div class="cb-title"><el-icon><Tickets /></el-icon>执行计划</div>
          <div class="tg" :class="{ on: cfg.execute_plan }" @click="toggleCfg('execute_plan')">
            <el-checkbox :model-value="cfg.execute_plan" @click.stop @change="toggleCfg('execute_plan')" /><span>执行测试计划</span>
          </div>
          <div class="field" style="margin-top:10px">
            <label>计划</label>
            <el-select v-model="cfg.plan_id" clearable placeholder="留空 = 自动组建（项目全部用例）" style="width:100%">
              <el-option v-for="p in plans" :key="p.id" :label="p.name" :value="p.id" />
            </el-select>
          </div>
        </div>

        <div class="cfgblock">
          <div class="cb-title"><el-icon><Connection /></el-icon>接口 Fuzz</div>
          <div class="tg" :class="{ on: cfg.fuzz }" @click="toggleCfg('fuzz')">
            <el-checkbox :model-value="cfg.fuzz" @click.stop @change="toggleCfg('fuzz')" /><span>启用（需契约快照）</span>
          </div>
          <div class="field" style="margin-top:10px">
            <label>每接口样例数</label>
            <el-input-number v-model="cfg.fuzz_examples" :min="1" :max="200" controls-position="right" style="width:100%" />
          </div>
        </div>

        <div class="cfgblock wide">
          <div class="cb-title"><el-icon><Lock /></el-icon>安全引擎</div>
          <div class="engines">
            <div v-for="e in engineList" :key="e.key" class="eng" :class="{ on: cfg.security_engines.includes(e.key) }" @click="toggleEngine(e.key)">
              <el-checkbox :model-value="cfg.security_engines.includes(e.key)" @click.stop @change="toggleEngine(e.key)" />
              <span class="eng-name">{{ e.name }}</span>
              <span class="eng-desc">{{ e.desc }}</span>
            </div>
          </div>
        </div>

        <div class="cfgblock">
          <div class="cb-title"><el-icon><TrendCharts /></el-icon>性能检查</div>
          <div class="field"><label>k6 目标 URL（留空跳过）</label><el-input v-model="cfg.perf_target" placeholder="http://127.0.0.1:8000/api/health/" /></div>
          <div class="mini3">
            <div class="field"><label>VU</label><el-input-number v-model="perf.vus" :min="1" :max="200" controls-position="right" style="width:100%" /></div>
            <div class="field"><label>秒</label><el-input-number v-model="perf.duration_s" :min="5" :max="300" controls-position="right" style="width:100%" /></div>
            <div class="field"><label>p95 上限 ms</label><el-input-number v-model="perf.p95_ms" :min="1" :max="60000" controls-position="right" style="width:100%" /></div>
          </div>
        </div>

        <div class="cfgblock">
          <div class="cb-title"><el-icon><Warning /></el-icon>故障演练</div>
          <div class="field"><label>目标 URL（留空跳过）</label><el-input v-model="cfg.chaos_target" placeholder="http://127.0.0.1:8000/api/health/" /></div>
          <div class="field">
            <label>故障类型</label>
            <el-select v-model="cfg.chaos_toxic" style="width:100%">
              <el-option label="延迟注入" value="latency" />
              <el-option label="带宽限制" value="bandwidth" />
              <el-option label="超时断连" value="timeout" />
              <el-option label="分片延迟" value="slicer" />
            </el-select>
          </div>
        </div>
      </div>
      <div class="cfgfoot">
        <span class="panel-note">未启用的阶段会跳过；目标地址沿用各阶段原有白名单与安全边界。后台运行，可离开页面。</span>
        <el-button type="primary" size="large" :loading="starting" @click="start">
          <el-icon><Promotion /></el-icon>一键开始全流程测试
        </el-button>
      </div>
    </div>

    <!-- 本次运行详情 -->
    <div v-if="current" class="panel runpanel">
      <div class="verdictbar" :class="current.verdict || 'running'">
        <div class="vb-left">
          <div class="vb-title">{{ current.name }}</div>
          <div class="vb-sub">{{ fmtTime(current.created_at) }} 启动 · {{ statusText(current.status) }}</div>
        </div>
        <div class="vb-verdict">
          <span class="vb-label">结论</span>
          <span class="vb-value">{{ current.verdict ? verdictText(current.verdict) : '运行中…' }}</span>
        </div>
        <div class="vb-actions">
          <el-button size="small" @click="openReport('html')">查看报告</el-button>
          <el-button size="small" @click="downloadReport('md')">下载 MD</el-button>
          <el-button size="small" type="primary" :loading="briefing" @click="genBriefForRun">生成主管简报</el-button>
        </div>
      </div>

      <div v-if="current.summary && current.summary.verdict_reasons && current.summary.verdict_reasons.length" class="callout plain" style="margin-bottom:14px">
        <el-icon class="ico"><InfoFilled /></el-icon>
        <span><b>裁决依据：</b>{{ current.summary.verdict_reasons.join('；') }}</span>
      </div>

      <div class="stagerun">
        <div v-for="(s, i) in current.stages" :key="s.key" class="sr" :class="s.status">
          <div class="sr-rail">
            <span class="sr-dot" :class="s.status"></span>
            <span v-if="i < current.stages.length - 1" class="sr-line"></span>
          </div>
          <div class="sr-main">
            <div class="sr-top">
              <b>{{ s.name }}</b>
              <el-tag size="small" :type="stageType(s.status)">{{ stageStatusText(s.status) }}</el-tag>
              <span v-if="s.note" class="sr-note">{{ s.note }}</span>
            </div>
            <div class="sr-sum">{{ stageSummaryText(s.summary) || '—' }}</div>
          </div>
        </div>
      </div>

      <div v-if="current.ai_brief" class="briefblock">
        <div class="bb-title"><el-icon><MagicStick /></el-icon><b>AI 测试主管简报</b><span v-if="current.ai_model" class="dim">{{ current.ai_model }}</span></div>
        <pre class="brief">{{ current.ai_brief }}</pre>
      </div>
    </div>

    <div class="cols">
      <div class="panel">
        <div class="panel-head"><div class="left"><span class="panel-title">运行记录</span><span class="section-sub">{{ runs.length }} 次</span></div></div>
        <div v-if="runs.length" class="runlist">
          <button v-for="r in runs" :key="r.id" class="runrow" :class="{ on: current && current.id === r.id }" @click="selectRun(r)">
            <span class="rrdot" :class="r.status"></span>
            <div class="rrmain">
              <div class="rrname">{{ r.name }}</div>
              <div class="rrsub">{{ fmtTime(r.created_at) }}</div>
            </div>
            <el-tag size="small" :type="r.status === 'done' ? 'success' : r.status === 'failed' ? 'danger' : 'warning'">{{ statusText(r.status) }}</el-tag>
            <el-tag v-if="r.verdict" size="small" :type="verdictType(r.verdict)">{{ verdictText(r.verdict) }}</el-tag>
            <el-icon class="rrgo"><Right /></el-icon>
          </button>
        </div>
        <div v-else class="empty">
          <div class="art"><el-icon :size="22"><Promotion /></el-icon></div>
          <div class="t">还没有运行记录</div>
          <div class="d">配好上方参数，点「一键开始全流程测试」。</div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="left"><span class="panel-title">主管简报</span></div>
          <el-button size="small" type="primary" :loading="briefing" @click="genBrief">生成项目简报</el-button>
        </div>
        <p class="panel-note" style="margin-bottom:12px">不必等全流程：随时让测试主管基于项目当前数据出一份汇报。大模型不可用时自动出规则版。</p>
        <div v-if="briefs.length" class="briefs">
          <div v-for="b in briefs" :key="b.id" class="briefcard">
            <div class="bc-head">
              <span class="chip">{{ b.source === 'pipeline' ? '全流程后' : '手动' }}</span>
              <span class="dim">{{ fmtTime(b.created_at) }}</span>
              <span v-if="b.model" class="dim">{{ b.model }}</span>
            </div>
            <pre class="brief">{{ b.content }}</pre>
          </div>
        </div>
        <div v-else class="empty" style="padding:22px"><div class="t">暂无简报</div><div class="d">点右上角生成一份。</div></div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, fetchPipelineReport } from '../api'
import { Promotion, MagicStick, Aim, SetUp, Tickets, Connection, Lock, TrendCharts, Warning, InfoFilled, Right, Cpu, Document, VideoPlay, Search } from '@element-plus/icons-vue'

// 展示用：八阶段图标与顺序（不发请求，只用于把「这一键会做什么」画出来）
const stages = [
  { name: '环境自检', icon: Cpu },
  { name: '需求与用例', icon: Document },
  { name: '代码生成', icon: MagicStick },
  { name: '执行计划', icon: VideoPlay },
  { name: '接口 Fuzz', icon: Connection },
  { name: '安全扫描', icon: Lock },
  { name: '性能检查', icon: TrendCharts },
  { name: '故障演练', icon: Warning },
]
const engineList = [
  { key: 'semgrep', name: 'Semgrep', desc: '源码审计' },
  { key: 'osv', name: 'OSV', desc: '依赖漏洞' },
  { key: 'gitleaks', name: 'Gitleaks', desc: '密钥泄露' },
  { key: 'zap', name: 'ZAP', desc: '在线基线' },
  { key: 'nuclei', name: 'Nuclei', desc: '受控模板' },
]
const prepareToggles = [
  { key: 'env_check', label: '环境自检' },
  { key: 'prepare_cases', label: '需求与用例准备' },
  { key: 'auto_cases', label: '缺用例自动补生成' },
  { key: 'auto_code', label: '缺代码自动补生成' },
]
function toggleCfg(k: string) { cfg[k] = !cfg[k] }
function toggleEngine(k: string) {
  const arr = cfg.security_engines
  if (arr.includes(k)) cfg.security_engines = arr.filter((x: string) => x !== k)
  else cfg.security_engines = [...arr, k]
}
function stripActive(i: number) {
  if (!current.value) return false
  const st = current.value.stages?.[i]
  return !!st && (st.status === 'running' || st.status === 'done' || st.status === 'failed')
}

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
.stages-strip {
  display: flex; gap: 6px; margin-bottom: 18px; overflow-x: auto; padding-bottom: 2px;
}
.strip-item {
  flex: 1; min-width: 104px; display: flex; align-items: center; gap: 8px; padding: 10px 12px;
  border-radius: 11px; background: var(--surface); box-shadow: var(--shadow-xs);
  font-size: 12px; color: var(--ink-2); font-weight: 550; position: relative;
  transition: all .2s var(--ease);
}
.strip-item .si-ico { color: var(--ink-3); display: grid; place-items: center; font-size: 15px; }
.strip-item .si-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.strip-item .si-no {
  position: absolute; top: 4px; right: 7px; font-size: 9px; color: var(--ink-4); font-weight: 700;
}
.strip-item.on { background: var(--brand-soft); color: var(--brand-ink); box-shadow: inset 0 0 0 1px #c9dcfb; }
.strip-item.on .si-ico { color: var(--brand); }

.config { margin-bottom: 18px; }
.step-hint { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--ink-3); }
.cfggrid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
@media (max-width: 1240px) { .cfggrid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 760px) { .cfggrid { grid-template-columns: minmax(0, 1fr); } }
.cfgblock { padding: 14px; border-radius: 12px; background: var(--surface-2); }
.cfgblock.wide { grid-column: span 2; }
@media (max-width: 760px) { .cfgblock.wide { grid-column: span 1; } }
.cb-title {
  display: flex; align-items: center; gap: 7px; font-size: 12px; font-weight: 650;
  color: var(--ink-2); letter-spacing: .02em; margin-bottom: 12px;
}
.cb-title .el-icon { color: var(--ink-3); }
.field { margin-bottom: 10px; }
.field:last-child { margin-bottom: 0; }
.field label { display: block; font-size: 11.5px; font-weight: 600; color: var(--ink-3); margin-bottom: 5px; }
.mini3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.toggles { display: flex; flex-direction: column; gap: 6px; }
.tg {
  display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-radius: 9px;
  background: var(--surface); font-size: 12.5px; color: var(--ink-2); cursor: pointer;
  transition: all .16s var(--ease);
}
.tg:hover { background: #fff; box-shadow: var(--shadow-xs); }
.tg.on { background: var(--brand-soft); color: var(--brand-ink); font-weight: 550; }
.engines { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 8px; }
@media (max-width: 900px) { .engines { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.eng {
  display: grid; grid-template-columns: auto 1fr; grid-template-rows: auto auto; align-items: center;
  gap: 0 8px; padding: 9px 10px; border-radius: 10px; background: var(--surface);
  cursor: pointer; transition: all .16s var(--ease);
}
.eng .el-checkbox { grid-row: span 2; }
.eng-name { font-size: 12.5px; font-weight: 600; color: var(--ink); }
.eng-desc { font-size: 10.5px; color: var(--ink-3); }
.eng.on { background: var(--brand-soft); box-shadow: inset 0 0 0 1px #c9dcfb; }
.cfgfoot {
  display: flex; align-items: center; justify-content: space-between; gap: 16px;
  margin-top: 16px; padding-top: 16px; box-shadow: inset 0 1px 0 var(--line-soft); flex-wrap: wrap;
}

.runpanel { margin-bottom: 18px; }
.verdictbar {
  display: flex; align-items: center; gap: 20px; flex-wrap: wrap; padding: 16px 18px;
  border-radius: 14px; margin-bottom: 18px; background: var(--surface-2);
}
.verdictbar.pass { background: linear-gradient(100deg, #e9f7ee, #f7fdf9); }
.verdictbar.conditional { background: linear-gradient(100deg, #fdf5e5, #fffdf8); }
.verdictbar.fail { background: linear-gradient(100deg, #fdeceb, #fffafa); }
.vb-left { flex: 1; min-width: 200px; }
.vb-title { font-size: 15.5px; font-weight: 650; letter-spacing: -.01em; }
.vb-sub { font-size: 12px; color: var(--ink-3); margin-top: 2px; }
.vb-verdict { display: flex; flex-direction: column; gap: 2px; }
.vb-label { font-size: 10.5px; color: var(--ink-3); letter-spacing: .04em; }
.vb-value { font-size: 16px; font-weight: 700; }
.verdictbar.pass .vb-value { color: #14682f; }
.verdictbar.conditional .vb-value { color: #8a5200; }
.verdictbar.fail .vb-value { color: #a3211a; }
.vb-actions { display: flex; gap: 8px; flex-wrap: wrap; }

.stagerun { display: flex; flex-direction: column; }
.sr { display: flex; gap: 12px; }
.sr-rail { display: flex; flex-direction: column; align-items: center; width: 14px; flex-shrink: 0; }
.sr-dot {
  width: 10px; height: 10px; border-radius: 50%; background: var(--ink-4); margin-top: 6px;
  flex-shrink: 0;
}
.sr-dot.done { background: var(--ok); }
.sr-dot.failed { background: var(--danger); }
.sr-dot.running { background: var(--warn); animation: pulseDot 1.8s ease infinite; }
.sr-dot.skipped { background: #d3d8e0; }
.sr-line { flex: 1; width: 1px; background: var(--line); margin: 3px 0; }
.sr-main { flex: 1; min-width: 0; padding-bottom: 14px; }
.sr-top { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.sr-top b { font-size: 13.5px; font-weight: 600; }
.sr-note { font-size: 11.5px; color: var(--danger); }
.sr-sum { font-size: 12px; color: var(--ink-2); margin-top: 3px; line-height: 1.6; word-break: break-word; }

.briefblock { margin-top: 8px; padding: 14px 16px; border-radius: 12px; background: var(--ai-soft); }
.bb-title { display: flex; align-items: center; gap: 7px; color: #40268f; font-size: 13px; }
.bb-title .dim { font-size: 11px; }
.brief {
  white-space: pre-wrap; word-break: break-word; font-size: 12.8px; line-height: 1.8;
  margin: 8px 0 0; font-family: inherit; color: var(--ink);
}

.cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr); gap: 18px; align-items: start; }
@media (max-width: 1080px) { .cols { grid-template-columns: minmax(0, 1fr); } }
.runlist { display: flex; flex-direction: column; gap: 2px; }
.runrow {
  display: flex; align-items: center; gap: 10px; padding: 10px; border: none; background: transparent;
  border-radius: 10px; cursor: pointer; font-family: inherit; text-align: left;
  transition: background .16s var(--ease);
}
.runrow:hover { background: var(--surface-2); }
.runrow.on { background: var(--brand-soft); }
.rrdot { width: 7px; height: 7px; border-radius: 50%; background: var(--ink-4); flex-shrink: 0; }
.rrdot.done { background: var(--ok); }
.rrdot.failed { background: var(--danger); }
.rrdot.running { background: var(--warn); }
.rrmain { flex: 1; min-width: 0; }
.rrname { font-size: 13px; font-weight: 550; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rrsub { font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.rrgo { color: var(--ink-4); }
.briefs { display: flex; flex-direction: column; gap: 12px; max-height: 520px; overflow-y: auto; }
.briefcard { padding: 12px; border-radius: 11px; background: var(--surface-2); }
.bc-head { display: flex; align-items: center; gap: 8px; font-size: 11.5px; margin-bottom: 6px; }
.briefcard .brief { margin: 0; }
</style>
