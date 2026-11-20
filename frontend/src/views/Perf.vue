<template>
  <div>
    <PageHeader :crumb="t('perf.crumb')" :title="t('perf.title')"
      :sub="t('perf.sub')">
      <el-tag v-if="latest" :type="statusType(latest.status)" size="large">{{ statusLabel(latest.status) }}</el-tag>
    </PageHeader>

    <div class="cols">
      <div class="panel">
        <div class="panel-head"><div class="left"><span class="panel-title">{{ t('perf.newTitle') }}</span></div></div>
        <div class="seg">
          <button class="segbtn" :class="{ on: kind === 'k6' }" @click="kind = 'k6'">
            <el-icon><Odometer /></el-icon><b>{{ t('perf.kindK6Title') }}</b><i>{{ t('perf.kindK6Desc') }}</i>
          </button>
          <button class="segbtn" :class="{ on: kind === 'lighthouse' }" @click="kind = 'lighthouse'">
            <el-icon><Monitor /></el-icon><b>Lighthouse</b><i>{{ t('perf.kindLhDesc') }}</i>
          </button>
        </div>

        <el-form label-position="top" style="margin-top:18px">
          <el-form-item :label="t('perf.lblTargetUrl')">
            <el-input v-model="targetUrl" :placeholder="t('perf.targetPh')" />
          </el-form-item>
          <template v-if="kind === 'k6'">
            <div class="formgrid">
              <el-form-item :label="t('perf.lblMethod')">
                <el-select v-model="method"><el-option label="GET" value="GET" /><el-option label="POST" value="POST" /></el-select>
              </el-form-item>
              <el-form-item :label="t('perf.lblVus')"><el-input-number v-model="vus" :min="1" :max="200" /></el-form-item>
              <el-form-item :label="t('perf.lblDuration')"><el-input-number v-model="durationS" :min="5" :max="300" /></el-form-item>
            </div>
            <div class="threshold">
              <div class="th-title">{{ t('perf.thTitle') }}</div>
              <div class="th-row">
                <span>{{ t('perf.p95Max') }}</span><el-input-number v-model="p95Ms" :min="1" controls-position="right" /><span>ms</span>
                <span class="divider"></span>
                <span>{{ t('perf.errRateMax') }}</span><el-input-number v-model="errPct" :min="0" :max="100" :step="0.5" controls-position="right" /><span>%</span>
              </div>
            </div>
          </template>
          <el-form-item v-else :label="t('perf.lblMinScore')">
            <el-input-number v-model="minScore" :min="0" :max="100" />
            <span class="dim" style="margin-left:8px">{{ t('perf.scoreUnit') }}</span>
          </el-form-item>
          <el-button type="primary" size="large" style="width:100%" :loading="running" @click="run">
            {{ running ? t('perf.btnRunning') : t('perf.btnRun') }}
          </el-button>
          <p class="panel-note" style="margin-top:10px">{{ t('perf.targetNote') }}</p>
        </el-form>
      </div>

      <div class="side">
        <div class="panel" v-if="latest">
          <div class="panel-head">
            <div class="left"><span class="panel-title">{{ t('perf.latestTitle') }}</span></div>
            <el-tag :type="statusType(latest.status)">{{ statusLabel(latest.status) }}</el-tag>
          </div>
          <div class="target mono">{{ latest.target_url }}</div>
          <div v-for="b in latest.breaches" :key="b" class="callout danger" style="margin-top:8px">
            <el-icon class="ico"><WarningFilled /></el-icon>{{ b }}
          </div>
          <div class="metrics" v-if="Object.keys(latest.metrics).length">
            <div v-for="(v, k) in latest.metrics" :key="k" class="metric" :class="metricTone(String(k), v)">
              <div class="m-label">{{ metricLabel(String(k)) }}</div>
              <div class="m-num">{{ formatMetric(String(k), v) }}</div>
            </div>
          </div>
          <div class="row" style="margin-top:12px">
            <router-link v-if="latest.defect" :to="'/defect/' + latest.defect.id" class="chip">{{ t('perf.defectCreated', { code: latest.defect.code }) }}</router-link>
            <span class="dim">{{ fmtTime(latest.created_at) }}</span>
          </div>
          <p class="panel-note" v-if="latest.note" style="margin-top:8px">{{ latest.note }}</p>
        </div>
        <div class="panel" v-else>
          <div class="empty">
            <div class="art"><el-icon :size="22"><TrendCharts /></el-icon></div>
            <div class="t">{{ t('perf.emptyLatest') }}</div>
            <div class="d">{{ t('perf.emptyLatestHint') }}</div>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">{{ t('perf.historyTitle') }}</span><span class="section-sub">{{ t('perf.historyCount', { n: runs.length }) }}</span></div></div>
          <div v-if="runs.length" class="hist">
            <div v-for="r in runs" :key="r.id" class="hrow">
              <span class="hdot" :class="r.status"></span>
              <div class="hmain">
                <div class="hline"><b>{{ r.kind === 'k6' ? t('perf.kindK6Short') : 'Lighthouse' }}</b><span class="dim">{{ fmtTime(r.created_at) }}</span></div>
                <div class="hsub mono">{{ r.target_url }}</div>
                <div class="hmetrics">{{ brief(r) }}</div>
              </div>
              <el-tag size="small" :type="statusType(r.status)">{{ statusLabel(r.status) }}</el-tag>
            </div>
          </div>
          <div v-else class="empty" style="padding:20px"><div class="t">{{ t('perf.emptyHistory') }}</div></div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { fmtTime, statusLabel, statusType } from '../status'
import PageHeader from '../components/PageHeader.vue'
import { t } from '../i18n'
import { Odometer, Monitor, WarningFilled, TrendCharts } from '@element-plus/icons-vue'

const pid = Number(useRoute().params.projectId)
const kind = ref('k6'); const targetUrl = ref(''); const method = ref('GET')
const vus = ref(10); const durationS = ref(30); const p95Ms = ref(500); const errPct = ref(1)
const minScore = ref(90)
const running = ref(false); const runs = ref<any[]>([]); const latest = ref<any>(null)

const METRIC_KEYS: Record<string, string> = {
  p95_ms: 'perf.mP95', avg_ms: 'perf.mAvg', max_ms: 'perf.mMax', error_rate: 'perf.mErrRate', requests: 'perf.mRequests',
  vus: 'perf.mVus', duration_s: 'perf.mDuration', performance_score: 'perf.mPerfScore', lcp_ms: 'perf.mLcp',
  cls: 'perf.mCls', tbt_ms: 'perf.mTbt', interactive_ms: 'perf.mInteractive',
}
function metricLabel(k: string) { return METRIC_KEYS[k] ? t(METRIC_KEYS[k]) : k }
function formatMetric(k: string, v: any) {
  if (k === 'error_rate') return (Number(v) * 100).toFixed(2) + '%'
  if (['p95_ms', 'avg_ms', 'max_ms', 'lcp_ms', 'tbt_ms', 'interactive_ms'].includes(k)) return v + ' ms'
  if (k === 'duration_s') return v + ' s'
  if (k === 'cls') return Number(v).toFixed(3)
  return v
}
function metricTone(k: string, v: any) {
  if (k === 'error_rate') return Number(v) > errPct.value / 100 ? 'bad' : 'good'
  if (k === 'p95_ms') return Number(v) > p95Ms.value ? 'bad' : 'good'
  if (k === 'performance_score') return Number(v) < minScore.value ? 'bad' : 'good'
  return ''
}
function brief(r: any) {
  const m = r.metrics || {}
  if (r.kind === 'k6') return m.p95_ms !== undefined ? `p95 ${m.p95_ms}ms · 错误率 ${((m.error_rate ?? 0) * 100).toFixed(2)}% · ${m.requests ?? 0} 请求` : (r.note || '')
  return m.performance_score !== undefined ? `性能分 ${m.performance_score} · LCP ${m.lcp_ms ?? '—'}ms · CLS ${m.cls ?? '—'}` : (r.note || '')
}
async function load() { const r = await api.listPerfRuns(pid); runs.value = r.runs; if (r.runs.length) latest.value = r.runs[0] }
async function run() {
  running.value = true
  try {
    const body: any = { kind: kind.value, target_url: targetUrl.value }
    if (kind.value === 'k6') Object.assign(body, { method: method.value, vus: vus.value, duration_s: durationS.value, p95_ms: p95Ms.value, error_rate_max: errPct.value / 100 })
    else body.min_score = minScore.value
    latest.value = await api.createPerfRun(pid, body)
    await load()
  } finally { running.value = false }
}
onMounted(load)
</script>

<style scoped>
.cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.05fr); gap: 18px; align-items: start; }
@media (max-width: 1080px) { .cols { grid-template-columns: minmax(0, 1fr); } }
.side { display: flex; flex-direction: column; gap: 18px; }
.seg { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 4px; }
.segbtn {
  display: flex; flex-direction: column; align-items: flex-start; gap: 3px; padding: 14px;
  border: none; border-radius: 12px; background: var(--surface-2); cursor: pointer;
  font-family: inherit; color: var(--ink-2); transition: all .18s var(--ease); position: relative;
}
.segbtn .el-icon { font-size: 18px; color: var(--ink-3); margin-bottom: 4px; }
.segbtn b { font-size: 13.5px; font-weight: 600; }
.segbtn i { font-style: normal; font-size: 11.5px; color: var(--ink-3); }
.segbtn:hover { background: var(--fill-2); }
.segbtn.on { background: var(--brand-soft); color: var(--brand-ink); box-shadow: inset 0 0 0 1px rgba(0,122,255,.22); }
.segbtn.on .el-icon { color: var(--brand); }
.segbtn.on::after {
  content: ''; position: absolute; top: 12px; right: 12px; width: 8px; height: 8px; border-radius: 50%;
  background: var(--brand); box-shadow: 0 0 0 3px rgba(26,115,232,.16);
}
.formgrid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.threshold {
  background: var(--surface-2); border-radius: 12px; padding: 12px 14px; margin-bottom: 18px;
}
.th-title { font-size: 12px; font-weight: 600; color: var(--ink-3); margin-bottom: 8px; }
.th-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12.5px; color: var(--ink-2); }
.th-row .el-input-number { width: 118px; }
.th-row .divider { width: 1px; height: 18px; background: var(--line); margin: 0 6px; }
.target { font-size: 12px; color: var(--ink-3); word-break: break-all; margin-bottom: 4px; }
.metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-top: 14px; }
.metric { padding: 10px 12px; border-radius: 10px; background: var(--surface-2); }
.m-label { font-size: 11px; color: var(--ink-3); }
.m-num { font-size: 17px; font-weight: 650; letter-spacing: -.01em; margin-top: 2px; font-variant-numeric: tabular-nums; }
.metric.good .m-num { color: var(--ok); }
.metric.bad .m-num { color: var(--danger); }
.hist { display: flex; flex-direction: column; }
.hrow { display: flex; align-items: flex-start; gap: 10px; padding: 11px 0; }
.hrow + .hrow { box-shadow: inset 0 1px 0 var(--line-soft); }
.hdot { width: 7px; height: 7px; border-radius: 50%; margin-top: 6px; flex-shrink: 0; background: var(--ink-4); }
.hdot.passed, .hdot.completed { background: var(--ok); }
.hdot.failed, .hdot.error { background: var(--danger); }
.hmain { flex: 1; min-width: 0; }
.hline { display: flex; align-items: baseline; gap: 8px; font-size: 13px; }
.hline b { font-weight: 600; }
.hline .dim { font-size: 11.5px; font-weight: 400; }
.hsub { font-size: 11.5px; color: var(--ink-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 1px; }
.hmetrics { font-size: 12px; color: var(--ink-2); margin-top: 3px; }
</style>
