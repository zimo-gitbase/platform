<template>
  <div>
    <PageHeader :crumb="t('pipeline.crumb')" :title="t('pipeline.title')"
      :sub="t('pipeline.sub')">
      <el-tag v-if="current" :type="current.status === 'done' ? 'success' : current.status === 'failed' ? 'danger' : 'warning'" size="large">
        {{ statusText(current.status) }}
      </el-tag>
    </PageHeader>

    <!-- 阶段可视化：先告诉用户这一键会做什么 -->
    <div class="stages-strip">
      <div v-for="(s, i) in stages" :key="s.name" class="strip-item" :class="{ on: stripActive(i) }">
        <span class="si-ico"><el-icon><component :is="s.icon" /></el-icon></span>
        <span class="si-name">{{ t(s.name) }}</span>
        <span class="si-no">{{ i + 1 }}</span>
      </div>
    </div>

    <WorkerMonitorPanel :task-id="current ? `pipeline:${current.id}` : undefined" style="margin-bottom: 16px;" />

    <div class="panel config">
      <div class="panel-head">
        <div class="left"><span class="panel-title">{{ t('pipeline.configTitle') }}</span><span class="section-sub">{{ t('pipeline.configSub') }}</span></div>
        <span class="step-hint"><el-icon><InfoFilled /></el-icon>{{ t('pipeline.stepHint') }}</span>
      </div>

      <div class="settings">
        <div class="scol">
        <section class="sgroup">
          <div class="sg-title">{{ t('pipeline.groupTarget') }}</div>
          <div class="srow">
            <div class="slabel">{{ t('pipeline.labelBaseUrl') }}</div>
            <div class="sctrl"><el-input v-model="cfg.base_url" :placeholder="t('pipeline.baseUrlPh')" /></div>
          </div>
          <div class="srow">
            <div class="slabel">{{ t('pipeline.labelWebUrl') }}</div>
            <div class="sctrl"><el-input v-model="cfg.web_url" :placeholder="t('pipeline.webUrlPh')" /></div>
          </div>
          <div class="srow">
            <div class="slabel">{{ t('pipeline.labelCodeDir') }}</div>
            <div class="sctrl"><el-input v-model="cfg.code_dir" :placeholder="t('pipeline.codeDirPh')" /></div>
          </div>
        </section>

        <section class="sgroup">
          <div class="sg-title">{{ t('pipeline.groupPrepare') }}</div>
          <div v-for="tg in prepareToggles" :key="tg.key" class="srow switch">
            <div class="slabel">{{ t(tg.label) }}</div>
            <div class="sctrl"><el-switch :model-value="cfg[tg.key]" @change="toggleCfg(tg.key)" /></div>
          </div>
          <div class="srow switch">
            <div class="slabel">{{ t('pipeline.lblExecutePlan') }}</div>
            <div class="sctrl"><el-switch :model-value="cfg.execute_plan" @change="toggleCfg('execute_plan')" /></div>
          </div>
          <div class="srow sub" v-if="cfg.execute_plan">
            <div class="slabel">{{ t('pipeline.lblPlan') }}</div>
            <div class="sctrl">
              <el-select v-model="cfg.plan_id" clearable :placeholder="t('pipeline.planPh')" style="width:320px">
                <el-option v-for="pl in plans" :key="pl.id" :label="pl.name" :value="pl.id" />
              </el-select>
            </div>
          </div>
        </section>

        </div>
        <div class="scol">
        <section class="sgroup">
          <div class="sg-title">{{ t('pipeline.groupExtra') }}</div>
          <div class="srow switch">
            <div class="slabel">{{ t('pipeline.stageFuzz') }}</div>
            <div class="sctrl">
              <span class="sunit">{{ t('pipeline.fuzzPerApi') }}</span>
              <el-input-number v-model="cfg.fuzz_examples" :min="1" :max="200" controls-position="right" style="width:92px" :disabled="!cfg.fuzz" />
              <el-switch :model-value="cfg.fuzz" @change="toggleCfg('fuzz')" />
            </div>
          </div>
          <div class="srow">
            <div class="slabel">{{ t('pipeline.lblSecurityEngines') }}</div>
            <div class="sctrl">
              <button v-for="e in engineList" :key="e.key" class="engchip"
                      :class="{ on: cfg.security_engines.includes(e.key) }" @click="toggleEngine(e.key)">
                <span class="ec-dot"></span>{{ e.name }}
              </button>
            </div>
          </div>
          <div class="srow">
            <div class="slabel">{{ t('pipeline.stagePerf') }}</div>
            <div class="sctrl">
              <el-input v-model="cfg.perf_target" :placeholder="t('pipeline.perfTargetPh')" />
            </div>
          </div>
          <div class="srow sub">
            <div class="slabel">{{ t('pipeline.lblPerfParams') }}</div>
            <div class="sctrl">
              <el-input-number v-model="perf.vus" :min="1" :max="200" controls-position="right" style="width:92px" />
              <span class="sunit">VU</span>
              <el-input-number v-model="perf.duration_s" :min="5" :max="300" controls-position="right" style="width:92px" />
              <span class="sunit">{{ t('pipeline.unitSeconds') }}</span>
              <el-input-number v-model="perf.p95_ms" :min="1" :max="60000" controls-position="right" style="width:104px" />
              <span class="sunit">p95 ms</span>
            </div>
          </div>
          <div class="srow">
            <div class="slabel">{{ t('pipeline.stageChaos') }}</div>
            <div class="sctrl">
              <el-input v-model="cfg.chaos_target" :placeholder="t('pipeline.chaosTargetPh')" style="max-width:300px" />
              <el-select v-model="cfg.chaos_toxic" style="width:130px">
                <el-option :label="t('pipeline.toxicLatency')" value="latency" />
                <el-option :label="t('pipeline.toxicBandwidth')" value="bandwidth" />
                <el-option :label="t('pipeline.toxicTimeout')" value="timeout" />
                <el-option :label="t('pipeline.toxicSlicer')" value="slicer" />
              </el-select>
            </div>
          </div>
        </section>
        </div>
      </div>

      <div class="cfgfoot">
        <span class="panel-note">{{ t('pipeline.cfgNote') }}</span>
        <el-button type="primary" size="large" :loading="starting" @click="start">
          <el-icon><Promotion /></el-icon>{{ t('pipeline.btnStart') }}
        </el-button>
      </div>
    </div>

    <!-- 本次运行详情 -->
    <div v-if="current" class="panel runpanel">
      <div class="verdictbar" :class="current.verdict || 'running'">
        <div class="vb-left">
          <div class="vb-title">{{ current.name }}</div>
          <div class="vb-sub">{{ fmtTime(current.created_at) }} {{ t('pipeline.startedAt') }} · {{ statusText(current.status) }}</div>
        </div>
        <div class="vb-verdict">
          <span class="vb-label">{{ t('pipeline.verdictLabel') }}</span>
          <span class="vb-value">{{ current.verdict ? verdictText(current.verdict) : t('pipeline.verdictRunning') }}</span>
        </div>
        <div class="vb-actions">
          <el-button size="small" @click="openReport('html')">{{ t('pipeline.btnViewReport') }}</el-button>
          <el-button size="small" @click="downloadReport('md')">{{ t('pipeline.btnDownloadMd') }}</el-button>
          <el-button size="small" type="primary" :loading="briefing" @click="genBriefForRun">{{ t('pipeline.btnGenBrief') }}</el-button>
        </div>
      </div>

      <div v-if="current.summary && current.summary.verdict_reasons && current.summary.verdict_reasons.length" class="callout plain" style="margin-bottom:14px">
        <el-icon class="ico"><InfoFilled /></el-icon>
        <span><b>{{ t('pipeline.verdictBasis') }}</b>{{ current.summary.verdict_reasons.join('；') }}</span>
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
        <div class="bb-title"><el-icon><MagicStick /></el-icon><b>{{ t('pipeline.briefTitle') }}</b><span v-if="current.ai_model" class="dim">{{ current.ai_model }}</span></div>
        <pre class="brief">{{ current.ai_brief }}</pre>
      </div>
    </div>

    <div class="cols">
      <div class="panel">
        <div class="panel-head"><div class="left"><span class="panel-title">{{ t('pipeline.runsTitle') }}</span><span class="section-sub">{{ t('pipeline.runsCount', { n: runs.length }) }}</span></div></div>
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
          <div class="t">{{ t('pipeline.emptyRuns') }}</div>
          <div class="d">{{ t('pipeline.emptyRunsHint') }}</div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="left"><span class="panel-title">{{ t('pipeline.briefsTitle') }}</span></div>
          <el-button size="small" type="primary" :loading="briefing" @click="genBrief">{{ t('pipeline.btnGenProjectBrief') }}</el-button>
        </div>
        <p class="panel-note" style="margin-bottom:12px">{{ t('pipeline.briefsNote') }}</p>
        <div v-if="briefs.length" class="briefs">
          <div v-for="b in briefs" :key="b.id" class="briefcard">
            <div class="bc-head">
              <span class="chip">{{ b.source === 'pipeline' ? t('pipeline.chipAfterPipeline') : t('pipeline.chipManual') }}</span>
              <span class="dim">{{ fmtTime(b.created_at) }}</span>
              <span v-if="b.model" class="dim">{{ b.model }}</span>
            </div>
            <pre class="brief">{{ b.content }}</pre>
          </div>
        </div>
        <div v-else class="empty" style="padding:22px"><div class="t">{{ t('pipeline.emptyBriefs') }}</div><div class="d">{{ t('pipeline.emptyBriefsHint') }}</div></div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import WorkerMonitorPanel from "../components/WorkerMonitorPanel.vue";
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, fetchPipelineReport } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import { Promotion, MagicStick, Aim, SetUp, Tickets, Connection, Lock, TrendCharts, Warning, InfoFilled, Right, Cpu, Document, VideoPlay, Search } from '@element-plus/icons-vue'

// 展示用：八阶段图标与顺序（不发请求，只用于把「这一键会做什么」画出来）
const stages = [
  { name: 'pipeline.stageEnvCheck', icon: Cpu },
  { name: 'pipeline.stageReqCases', icon: Document },
  { name: 'pipeline.stageCodeGen', icon: MagicStick },
  { name: 'pipeline.stageExecutePlan', icon: VideoPlay },
  { name: 'pipeline.stageFuzz', icon: Connection },
  { name: 'pipeline.stageSecurity', icon: Lock },
  { name: 'pipeline.stagePerf', icon: TrendCharts },
  { name: 'pipeline.stageChaos', icon: Warning },
]
const engineList = [
  { key: 'semgrep', name: 'Semgrep', desc: '源码审计' },
  { key: 'osv', name: 'OSV', desc: '依赖漏洞' },
  { key: 'gitleaks', name: 'Gitleaks', desc: '密钥泄露' },
  { key: 'zap', name: 'ZAP', desc: '在线基线' },
  { key: 'nuclei', name: 'Nuclei', desc: '受控模板' },
]
const prepareToggles = [
  { key: 'env_check', label: 'pipeline.stageEnvCheck' },
  { key: 'prepare_cases', label: 'pipeline.tglPrepareCases' },
  { key: 'auto_cases', label: 'pipeline.tglAutoCases' },
  { key: 'auto_code', label: 'pipeline.tglAutoCode' },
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
function statusText(s: string) { return s === 'done' ? t('pipeline.statusDone') : s === 'failed' ? t('pipeline.statusFailed') : t('pipeline.statusRunning') }
function verdictText(v: string) { return v === 'pass' ? t('pipeline.verdictPass') : v === 'conditional' ? t('pipeline.verdictConditional') : t('pipeline.verdictFail') }
function verdictType(v: string) { return v === 'pass' ? 'success' : v === 'conditional' ? 'warning' : 'danger' }
function stageStatusText(s: string) { return ({ done: t('pipeline.stageDone'), failed: t('pipeline.statusFailed'), skipped: t('pipeline.stageSkipped'), running: t('pipeline.statusRunning'), pending: t('pipeline.stagePending') } as any)[s] || s }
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
.strip-item.on { background: var(--brand-soft); color: var(--brand-ink); box-shadow: inset 0 0 0 1px rgba(0,122,255,.22); }
.strip-item.on .si-ico { color: var(--brand); }

.config { margin-bottom: 18px; }
.step-hint { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--ink-3); }
.settings { margin-top: 4px; display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 0 56px; align-items: start; }
@media (max-width: 1100px) { .settings { grid-template-columns: minmax(0, 1fr); } }
.scol { min-width: 0; }
.sgroup + .sgroup { margin-top: 22px; padding-top: 20px; border-top: 1px solid var(--line-soft); }
.sg-title {
  font-size: 11.5px; font-weight: 600; color: var(--ink-3); letter-spacing: .01em;
  margin: 0 0 6px 2px;
}
.srow {
  display: flex; align-items: center; gap: 18px; min-height: 42px; padding: 5px 2px;
}
.srow + .srow { border-top: .5px solid var(--line-soft); }
.srow.sub .slabel { padding-left: 14px; color: var(--ink-3); font-size: 12.5px; }
.slabel { width: 140px; flex-shrink: 0; font-size: 13.5px; color: var(--ink); }
.sctrl { flex: 1; min-width: 0; display: flex; align-items: center; justify-content: flex-start; gap: 8px; flex-wrap: wrap; }
.srow.switch .sctrl { justify-content: flex-end; }
.sctrl :deep(.el-input) { width: 100%; max-width: 520px; }
.sunit { font-size: 12px; color: var(--ink-3); }
.engchip {
  display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 11px;
  border: none; border-radius: 99px; background: var(--fill-2); color: var(--ink-2);
  font-family: inherit; font-size: 12.5px; font-weight: 500; cursor: pointer;
  transition: background .16s var(--ease), color .16s var(--ease);
}
.engchip .ec-dot {
  width: 6px; height: 6px; border-radius: 50%; background: rgba(120,120,128,.45);
  transition: background .16s var(--ease);
}
.engchip:hover { background: var(--fill); color: var(--ink); }
.engchip.on { background: var(--brand-soft); color: var(--brand-ink); font-weight: 590; }
.engchip.on .ec-dot { background: var(--brand); }
.cfgfoot {
  display: flex; align-items: center; justify-content: space-between; gap: 16px;
  margin-top: 18px; padding-top: 18px; border-top: .5px solid var(--line-soft); flex-wrap: wrap;
}

.runpanel { margin-bottom: 18px; }
.verdictbar {
  display: flex; align-items: center; gap: 20px; flex-wrap: wrap; padding: 16px 18px;
  border-radius: 14px; margin-bottom: 18px; background: var(--surface-2);
}
.verdictbar.pass { background: var(--ok-soft); }
.verdictbar.conditional { background: var(--warn-soft); }
.verdictbar.fail { background: var(--danger-soft); }
.vb-left { flex: 1; min-width: 200px; }
.vb-title { font-size: 15.5px; font-weight: 650; letter-spacing: -.01em; }
.vb-sub { font-size: 12px; color: var(--ink-3); margin-top: 2px; }
.vb-verdict { display: flex; flex-direction: column; gap: 2px; }
.vb-label { font-size: 10.5px; color: var(--ink-3); letter-spacing: .04em; }
.vb-value { font-size: 16px; font-weight: 700; }
.verdictbar.pass .vb-value { color: var(--ok-ink); }
.verdictbar.conditional .vb-value { color: var(--warn-ink); }
.verdictbar.fail .vb-value { color: var(--danger-ink); }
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
.sr-dot.skipped { background: var(--line-strong); }
.sr-line { flex: 1; width: 1px; background: var(--line); margin: 3px 0; }
.sr-main { flex: 1; min-width: 0; padding-bottom: 14px; }
.sr-top { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.sr-top b { font-size: 13.5px; font-weight: 600; }
.sr-note { font-size: 11.5px; color: var(--danger); }
.sr-sum { font-size: 12px; color: var(--ink-2); margin-top: 3px; line-height: 1.6; word-break: break-word; }

.briefblock { margin-top: 8px; padding: 14px 16px; border-radius: 12px; background: var(--ai-soft); }
.bb-title { display: flex; align-items: center; gap: 7px; color: var(--ai-ink); font-size: 13px; }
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
