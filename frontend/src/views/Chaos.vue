<template>
  <div>
    <PageHeader :crumb="t('chaos.crumb')" :title="t('chaos.title')"
      :sub="t('chaos.sub')">
      <el-tag v-if="latest" :type="latest.status === 'passed' ? 'success' : latest.status === 'skipped' ? 'info' : 'danger'" size="large">{{ latest.status }}</el-tag>
    </PageHeader>

    <div class="loop">
      <div v-for="(s, i) in loop" :key="s" class="loopstep">
        <span class="lnum">{{ i + 1 }}</span>
        <span class="ltext">{{ t(s) }}</span>
        <el-icon v-if="i < loop.length - 1" class="larrow"><Right /></el-icon>
      </div>
    </div>

    <div class="cols">
      <div class="panel">
        <div class="panel-head"><div class="left"><span class="panel-title">{{ t('chaos.configHead') }}</span></div></div>
        <el-form label-position="top">
          <el-form-item :label="t('chaos.fieldName')"><el-input v-model="name" :placeholder="t('chaos.namePh')" /></el-form-item>
          <el-form-item :label="t('chaos.fieldTarget')"><el-input v-model="targetUrl" placeholder="http://127.0.0.1:8000/api/health/" /></el-form-item>
          <el-form-item :label="t('chaos.fieldToxic')">
            <div class="toxics">
              <button v-for="it in toxicList" :key="it.key" class="toxic" :class="{ on: toxicType === it.key }" @click="toxicType = it.key">
                <el-icon><component :is="it.icon" /></el-icon><span>{{ t(it.labelKey) }}</span>
              </button>
            </div>
          </el-form-item>
          <el-form-item :label="t('chaos.fieldParams')">
            <div class="params">
              <template v-if="toxicType === 'latency'">
                <span>{{ t('chaos.latency') }}</span><el-input-number v-model="p.latency_ms" :min="0" :max="10000" /><span>ms</span>
                <span>{{ t('chaos.jitter') }}</span><el-input-number v-model="p.jitter_ms" :min="0" :max="5000" /><span>ms</span>
              </template>
              <template v-else-if="toxicType === 'bandwidth'">
                <span>{{ t('chaos.rate') }}</span><el-input-number v-model="p.rate_kbps" :min="1" :max="102400" /><span>KB/s</span>
              </template>
              <template v-else-if="toxicType === 'timeout'">
                <span>{{ t('chaos.afterConnect') }}</span><el-input-number v-model="p.timeout_ms" :min="0" :max="60000" /><span>{{ t('chaos.timeoutSuffix') }}</span>
              </template>
              <template v-else>
                <span>{{ t('chaos.sliceAvg') }}</span><el-input-number v-model="p.average_size" :min="64" :max="65536" /><span>{{ t('chaos.bytes') }}</span>
                <span>{{ t('chaos.sliceDelay') }}</span><el-input-number v-model="p.delay_ms" :min="0" :max="1000" /><span>ms</span>
              </template>
            </div>
          </el-form-item>
          <el-form-item :label="t('chaos.fieldExpect')">
            <div class="expect">
              <el-radio-group v-model="expMode">
                <el-radio-button value="completes">{{ t('chaos.expCompletes') }}</el-radio-button>
                <el-radio-button value="fails_fast">{{ t('chaos.expFailsFast') }}</el-radio-button>
              </el-radio-group>
              <div class="row" style="margin-top:10px">
                <span class="dim">{{ t('chaos.maxMs') }}</span>
                <el-input-number v-model="expMaxMs" :min="0" :max="60000" controls-position="right" style="width:130px" />
                <span class="dim">{{ t('chaos.maxMsSuffix') }}</span>
              </div>
            </div>
          </el-form-item>
          <el-button type="primary" size="large" style="width:100%" :loading="running" @click="run">
            {{ running ? t('chaos.running') : t('chaos.run') }}
          </el-button>
          <div v-if="runErr" class="callout danger" style="margin-top:12px"><el-icon class="ico"><WarningFilled /></el-icon>{{ runErr }}</div>
        </el-form>
      </div>

      <div class="side">
        <div class="panel" v-if="latest">
          <div class="panel-head"><div class="left"><span class="panel-title">{{ t('chaos.latestHead') }}</span></div>
            <el-tag :type="latest.status === 'passed' ? 'success' : latest.status === 'skipped' ? 'info' : 'danger'">{{ latest.status }}</el-tag>
          </div>
          <div class="lname">{{ latest.name }}</div>
          <div class="ltarget mono">{{ latest.target_url }}</div>

          <div class="compare">
            <div class="cbar">
              <div class="cval"><b>{{ latest.observed.baseline_ms ?? '—' }}</b><span>ms</span></div>
              <div class="clabel">{{ t('chaos.baselineLabel') }}<i>{{ latest.observed.baseline_status ?? t('chaos.errFallback') }}</i></div>
              <div class="ctrack"><div class="cfill base" :style="{ width: barWidth(latest.observed.baseline_ms) }"></div></div>
            </div>
            <div class="carrow"><el-icon><Bottom /></el-icon></div>
            <div class="cbar">
              <div class="cval"><b>{{ latest.observed.fault_ms ?? '—' }}</b><span>ms</span></div>
              <div class="clabel">{{ t('chaos.faultLabel') }}<i>{{ latest.observed.fault_status ?? t('chaos.errFallback') }}</i></div>
              <div class="ctrack"><div class="cfill fault" :style="{ width: barWidth(latest.observed.fault_ms) }"></div></div>
            </div>
          </div>

          <div class="row" style="margin-top:12px">
            <span class="chip"><el-icon><CircleCheck /></el-icon>{{ t('chaos.proxyCleaned') }} {{ latest.observed.cleaned ? t('chaos.yes') : '—' }}</span>
            <span class="dim">{{ fmtTime(latest.created_at) }}</span>
          </div>
          <div v-if="latest.observed.fault_error" class="callout warn" style="margin-top:10px">{{ t('chaos.faultError', { msg: latest.observed.fault_error }) }}</div>
          <p class="panel-note" style="margin-top:10px">{{ latest.note }}</p>
        </div>
        <div class="panel" v-else>
          <div class="empty">
            <div class="art"><el-icon :size="22"><Warning /></el-icon></div>
            <div class="t">{{ t('chaos.emptyTitle') }}</div>
            <div class="d">{{ t('chaos.emptyDesc') }}</div>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">{{ t('chaos.historyHead') }}</span><span class="section-sub">{{ t('chaos.times', { n: runs.length }) }}</span></div></div>
          <div v-if="runs.length" class="hist">
            <div v-for="r in runs" :key="r.id" class="hrow">
              <span class="hdot" :class="r.status"></span>
              <div class="hmain">
                <div class="hline"><b>{{ r.name }}</b><span class="chip">{{ t(toxicKey(r.toxic_type)) }}</span></div>
                <div class="hsub mono">{{ r.target_url }}</div>
                <div class="hcmp">{{ r.observed.baseline_ms ?? '—' }}ms → {{ r.observed.fault_ms ?? '—' }}ms</div>
              </div>
              <el-tag size="small" :type="r.status === 'passed' ? 'success' : r.status === 'skipped' ? 'info' : 'danger'">{{ r.status }}</el-tag>
            </div>
          </div>
          <div v-else class="empty" style="padding:18px"><div class="t">{{ t('chaos.historyEmpty') }}</div></div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { fmtTime } from '../status'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import { Right, Bottom, CircleCheck, WarningFilled, Warning, Timer, Odometer, Connection, Grid } from '@element-plus/icons-vue'

const pid = Number(useRoute().params.projectId)
const name = ref(''); const targetUrl = ref(''); const toxicType = ref('latency')
const p = reactive<any>({ latency_ms: 800, jitter_ms: 0, rate_kbps: 64, timeout_ms: 0, average_size: 512, size_variation: 256, delay_ms: 50 })
const expMode = ref('completes'); const expMaxMs = ref(0)
const running = ref(false); const runErr = ref(''); const runs = ref<any[]>([]); const latest = ref<any>(null)

const loop = ['chaos.loopBaseline', 'chaos.loopInject', 'chaos.loopCompare', 'chaos.loopClean']
const toxicList = [
  { key: 'latency', labelKey: 'chaos.toxicLatency', icon: Timer },
  { key: 'bandwidth', labelKey: 'chaos.toxicBandwidth', icon: Odometer },
  { key: 'timeout', labelKey: 'chaos.toxicTimeout', icon: Connection },
  { key: 'slicer', labelKey: 'chaos.toxicSlicer', icon: Grid },
]
function toxicKey(x: string) { return ({ latency: 'chaos.latency', bandwidth: 'chaos.rate', timeout: 'chaos.disconnect', slicer: 'chaos.slice' } as any)[x] || x }
function barWidth(ms: number | null | undefined) {
  if (!ms) return '4%'
  const max = Math.max(latest.value?.observed?.baseline_ms || 0, latest.value?.observed?.fault_ms || 0, 1)
  return Math.min(100, Math.round((ms / max) * 100)) + '%'
}
async function load() { const r = await api.listChaosRuns(pid); runs.value = r.runs; if (r.runs.length) latest.value = r.runs[0] }
async function run() {
  running.value = true; runErr.value = ''
  try {
    const expectation: any = { mode: expMode.value }
    if (expMaxMs.value > 0) expectation.max_ms = expMaxMs.value
    latest.value = await api.createChaosRun(pid, { name: name.value, target_url: targetUrl.value, toxic_type: toxicType.value, params: { ...p }, expectation })
    await load()
  } catch (e: any) { runErr.value = e.message } finally { running.value = false }
}
onMounted(load)
</script>

<style scoped>
.loop { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 18px; }
.loopstep {
  display: flex; align-items: center; gap: 8px; padding: 8px 14px 8px 8px; border-radius: 99px;
  background: var(--surface); box-shadow: var(--shadow-xs); font-size: 12.5px; color: var(--ink-2); font-weight: 550;
}
.lnum {
  width: 20px; height: 20px; border-radius: 50%; display: grid; place-items: center;
  background: var(--brand-soft); color: var(--brand-ink); font-size: 10.5px; font-weight: 700;
}
.larrow { color: var(--ink-4); font-size: 13px; }
.cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.02fr); gap: 18px; align-items: start; }
@media (max-width: 1080px) { .cols { grid-template-columns: minmax(0, 1fr); } }
.side { display: flex; flex-direction: column; gap: 18px; }
.toxics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; width: 100%; }
@media (max-width: 700px) { .toxics { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.toxic {
  display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 12px 8px;
  border: none; border-radius: 11px; background: var(--surface-2); cursor: pointer;
  font-family: inherit; font-size: 12.5px; color: var(--ink-2); font-weight: 550;
  transition: all .18s var(--ease);
}
.toxic .el-icon { font-size: 18px; color: var(--ink-3); }
.toxic:hover { background: var(--fill-2); }
.toxic.on { background: var(--brand-soft); color: var(--brand-ink); box-shadow: inset 0 0 0 1px rgba(0,122,255,.22); }
.toxic.on .el-icon { color: var(--brand); }
.params { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12.5px; color: var(--ink-2); }
.params .el-input-number { width: 120px; }
.expect { width: 100%; }
.lname { font-size: 15px; font-weight: 650; letter-spacing: -.01em; }
.ltarget { font-size: 11.5px; color: var(--ink-3); word-break: break-all; margin: 2px 0 14px; }
.compare { display: flex; flex-direction: column; gap: 6px; }
.cbar { background: var(--surface-2); border-radius: 11px; padding: 12px 14px; }
.cval { font-size: 24px; font-weight: 650; letter-spacing: -.02em; font-variant-numeric: tabular-nums; }
.cval span { font-size: 12px; color: var(--ink-3); margin-left: 3px; font-weight: 500; }
.clabel { font-size: 12px; color: var(--ink-3); margin-top: 2px; }
.clabel i { font-style: normal; margin-left: 6px; color: var(--ink-2); }
.ctrack { height: 7px; border-radius: 99px; background: var(--fill); margin-top: 9px; overflow: hidden; }
.cfill { height: 100%; border-radius: 99px; transition: width .6s var(--ease-out); }
.cfill.base { background: var(--brand); }
.cfill.fault { background: var(--danger); }
.carrow { text-align: center; color: var(--ink-4); font-size: 14px; }
.hist { display: flex; flex-direction: column; }
.hrow { display: flex; align-items: flex-start; gap: 10px; padding: 11px 0; }
.hrow + .hrow { box-shadow: inset 0 1px 0 var(--line-soft); }
.hdot { width: 7px; height: 7px; border-radius: 50%; margin-top: 7px; flex-shrink: 0; background: var(--ink-4); }
.hdot.passed { background: var(--ok); }
.hdot.failed { background: var(--danger); }
.hmain { flex: 1; min-width: 0; }
.hline { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.hline b { font-weight: 600; }
.hsub { font-size: 11.5px; color: var(--ink-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hcmp { font-size: 12px; color: var(--ink-2); margin-top: 2px; }
</style>
