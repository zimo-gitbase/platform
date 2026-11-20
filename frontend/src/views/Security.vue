<template>
  <div>
    <PageHeader :crumb="t('security.crumb')" :title="t('security.title')"
      :sub="t('security.sub')">
      <span class="chip" v-if="latestRun"><el-icon><Lock /></el-icon>{{ t('security.highMedChip', { high: latestRun.counts.high, medium: latestRun.counts.medium }) }}</span>
    </PageHeader>

    <div class="panel tabs-panel">
      <el-tabs v-model="tab">
        <!-- 基础 -->
        <el-tab-pane :label="t('security.tabBasic')" name="basic">
          <div class="callout plain" style="margin-bottom:16px">
            <el-icon class="ico"><InfoFilled /></el-icon>
            <span>{{ t('security.basicIntro') }}</span>
          </div>
          <div class="toolbar">
            <div class="field" style="margin:0;flex:1;max-width:380px">
              <label>{{ t('security.lblTargetUrl') }}</label>
              <el-input v-model="baseUrl" placeholder="http://127.0.0.1:9000" @keyup.enter="scan" />
            </div>
            <el-button type="primary" @click="scan"><el-icon><Search /></el-icon>{{ t('security.btnScan') }}</el-button>
          </div>
          <div v-if="err" class="callout danger" style="margin-top:12px">{{ err }}</div>
          <div class="whatchecks">
            <div class="wc-title">{{ t('security.whatTitle') }}</div>
            <div class="wc-grid">
              <div class="wc"><span class="wcn">01</span><b>{{ t('security.check1Title') }}</b><i>{{ t('security.check1Desc') }}</i></div>
              <div class="wc"><span class="wcn">02</span><b>{{ t('security.check2Title') }}</b><i>{{ t('security.check2Desc') }}</i></div>
              <div class="wc"><span class="wcn">03</span><b>{{ t('security.check3Title') }}</b><i>{{ t('security.check3Desc') }}</i></div>
            </div>
            <p class="panel-note">{{ t('security.whatNote') }}</p>
          </div>
          <div v-if="result" class="result-block">
            <div class="row" style="margin-bottom:10px">
              <span class="chip">HTTP {{ result.status_code }}</span>
              <span class="ink2">{{ t('security.foundPre') }} <b>{{ result.findings.length }}</b> {{ t('security.foundPost') }}</span>
            </div>
            <el-table :data="result.findings" size="small">
              <el-table-column prop="check" :label="t('security.colCheck')" width="230" />
              <el-table-column :label="t('security.colSeverity')" width="96"><template #default="s"><el-tag size="small" :type="s.row.severity === 'medium' ? 'warning' : 'info'">{{ s.row.severity }}</el-tag></template></el-table-column>
              <el-table-column prop="message" :label="t('security.colMessage')" />
            </el-table>
            <div v-if="!result.findings.length" class="callout" style="margin-top:12px">
              <el-icon class="ico"><CircleCheck /></el-icon><span>{{ t('security.basicClean') }}</span>
            </div>
          </div>
        </el-tab-pane>

        <!-- 深度 -->
        <el-tab-pane :label="t('security.tabDeep')" name="deep">
          <div class="callout warn" style="margin-bottom:16px">
            <el-icon class="ico"><WarningFilled /></el-icon>
            <span><b>{{ t('security.deepWarnBold') }}</b>{{ t('security.deepWarnRest') }}</span>
          </div>
          <div class="engines">
            <button v-for="e in engines" :key="e.key" class="engine" :class="{ on: engine === e.key }" @click="engine = e.key">
              <span class="eico"><el-icon><component :is="e.icon" /></el-icon></span>
              <span class="etext"><b>{{ t(e.name) }}</b><i>{{ t(e.desc) }}</i></span>
              <span class="eradio"></span>
            </button>
          </div>
          <div class="toolbar" style="margin-top:18px">
            <div class="field" style="margin:0;flex:1;max-width:520px">
              <label>{{ t('security.lblTarget') }}</label>
              <el-input v-model="target" :placeholder="(engine === 'zap' || engine === 'nuclei') ? t('security.targetUrlPh') : t('security.targetPathPh')" @keyup.enter="runDeep" />
              <p class="hint">{{ (engine === 'zap' || engine === 'nuclei') ? t('security.hintUrl') : t('security.hintPath') }}</p>
            </div>
            <el-button type="primary" :loading="running" @click="runDeep"><el-icon><VideoPlay /></el-icon>{{ t('security.btnScan') }}</el-button>
            <el-button :loading="settingBaseline" @click="setBaseline">{{ t('security.btnBaseline') }}</el-button>
          </div>
          <div class="baseline">
            <el-icon><Files /></el-icon>
            <span>{{ t('security.baselineCurrent', { v: baselineText }) }}</span>
            <span class="dim">{{ t('security.baselineNote') }}</span>
          </div>
          <div v-if="deepErr" class="callout danger" style="margin-top:12px">{{ deepErr }}</div>

          <div v-if="latestRun" class="result-block">
            <div class="counts">
              <div class="cnt high"><b>{{ latestRun.counts.high }}</b><span>{{ t('security.sevHigh') }}</span></div>
              <div class="cnt medium"><b>{{ latestRun.counts.medium }}</b><span>{{ t('security.sevMedium') }}</span></div>
              <div class="cnt low"><b>{{ latestRun.counts.low }}</b><span>{{ t('security.sevLow') }}</span></div>
              <div class="cnt info"><b>{{ latestRun.counts.info }}</b><span>{{ t('security.sevInfo') }}</span></div>
              <div class="cnt-run">
                <el-tag size="small" :type="latestRun.status === 'completed' ? 'success' : latestRun.status === 'skipped' ? 'info' : 'danger'">{{ latestRun.status }}</el-tag>
                <span class="dim">{{ latestRun.engine }} · {{ fmtTime(latestRun.created_at) }}</span>
              </div>
            </div>
            <p class="panel-note" v-if="latestRun.note" style="margin-top:10px">{{ latestRun.note }}</p>
            <div v-if="latestRun.defect_codes.length" class="callout danger" style="margin-top:10px">
              <el-icon class="ico"><WarningFilled /></el-icon>{{ t('security.newHighDefects') }}{{ latestRun.defect_codes.join(t('security.listSep')) }}
            </div>
            <div v-if="latestRun.status === 'completed' && latestRun.findings.length" class="row" style="margin-top:12px">
              <el-button type="primary" plain :loading="analyzing" @click="analyzeAi"><el-icon><MagicStick /></el-icon>{{ t('security.btnAnalyze') }}</el-button>
              <span class="panel-note">{{ t('security.analyzeNote') }}</span>
            </div>
            <div v-if="aiErr" class="callout danger" style="margin-top:10px">{{ aiErr }}</div>
            <div v-if="latestRun.ai_summary" class="ai-block">
              <div class="ai-title"><el-icon><MagicStick /></el-icon><b>{{ t('security.aiTitle') }}</b>
                <span class="dim">{{ t('security.aiMeta', { model: latestRun.ai_model, time: fmtTime(latestRun.ai_analyzed_at) }) }}</span>
              </div>
              <div class="ai-text">{{ latestRun.ai_summary }}</div>
            </div>
            <p class="panel-note" v-if="latestRun.findings.length" style="margin:12px 0 8px">{{ t('security.findingsNote') }}</p>
            <el-table :data="latestRun.findings" size="small" v-if="latestRun.findings.length">
              <el-table-column type="expand">
                <template #default="s">
                  <div class="finding-detail">
                    <div v-if="s.row.description"><b>{{ t('security.descLabel') }}</b>{{ s.row.description }}</div>
                    <div v-if="s.row.evidence"><b>{{ t('security.evidenceLabel') }}</b>{{ s.row.evidence }}</div>
                    <div v-if="s.row.solution"><b>{{ t('security.solutionLabel') }}</b>{{ s.row.solution }}</div>
                    <div v-if="s.row.reference"><b>{{ t('security.refLabel') }}</b>{{ s.row.reference }}</div>
                    <div v-if="s.row.ai" class="ai-finding">
                      <div><b>{{ t('security.aiExplain') }}</b>{{ s.row.ai.explain }}</div>
                      <div v-if="s.row.ai.risk"><b>{{ t('security.aiRisk') }}</b>{{ s.row.ai.risk }}</div>
                      <div v-if="s.row.ai.fix"><b>{{ t('security.aiFix') }}</b>{{ s.row.ai.fix }}</div>
                      <div v-if="s.row.ai.priority"><b>{{ t('security.aiPriority') }}</b>{{ s.row.ai.priority }}</div>
                      <div v-if="s.row.ai.false_positive && s.row.ai.false_positive !== '无'"><b>{{ t('security.aiFalsePositive') }}</b>{{ s.row.ai.false_positive }}</div>
                      <div class="dim">{{ t('security.aiDisclaimer') }}</div>
                    </div>
                    <div v-if="!s.row.description && !s.row.evidence && !s.row.solution && !s.row.reference" class="dim">{{ t('security.oldRecord') }}</div>
                  </div>
                </template>
              </el-table-column>
              <el-table-column :label="t('security.colSeverity')" width="84"><template #default="s"><el-tag size="small" :type="sevType(s.row.severity)">{{ s.row.severity }}</el-tag></template></el-table-column>
              <el-table-column :label="t('security.colNew')" width="78"><template #default="s"><el-tag v-if="latestRun.new_finding_keys.includes(s.row.fingerprint)" size="small" type="danger">NEW</el-tag><el-tag v-else-if="s.row.baselined" size="small" type="info">{{ t('security.tagBaseline') }}</el-tag></template></el-table-column>
              <el-table-column prop="rule" :label="t('security.colRule')" width="210"><template #default="s"><span class="mono">{{ s.row.rule }}</span></template></el-table-column>
              <el-table-column prop="title" :label="t('security.colIssue')" min-width="240" />
              <el-table-column prop="location" :label="t('security.colLocation')" min-width="200"><template #default="s"><span class="dim mono">{{ s.row.location }}</span></template></el-table-column>
            </el-table>
          </div>
          <div v-else class="empty">
            <div class="art"><el-icon :size="22"><Lock /></el-icon></div>
            <div class="t">{{ t('security.emptyDeep') }}</div>
            <div class="d">{{ t('security.emptyDeepHint') }}</div>
          </div>
        </el-tab-pane>

        <!-- 历史 -->
        <el-tab-pane :label="t('security.tabHistory')" name="history">
          <el-table :data="runs" size="small" v-if="runs.length">
            <el-table-column prop="created_at" :label="t('security.colTime')" width="176"><template #default="s"><span class="dim">{{ fmtTime(s.row.created_at) }}</span></template></el-table-column>
            <el-table-column prop="engine" :label="t('security.colEngine')" width="110"><template #default="s"><span class="chip">{{ s.row.engine }}</span></template></el-table-column>
            <el-table-column prop="target" :label="t('security.colTarget')" min-width="220"><template #default="s"><span class="mono">{{ s.row.target }}</span></template></el-table-column>
            <el-table-column prop="status" :label="t('security.colStatus')" width="100" />
            <el-table-column :label="t('security.colFindings')" width="150"><template #default="s">{{ t('security.findingsBrief', { high: s.row.counts.high, medium: s.row.counts.medium, low: s.row.counts.low }) }}</template></el-table-column>
            <el-table-column :label="t('security.colNewDefects')" min-width="120"><template #default="s">{{ s.row.defect_codes.join(t('security.listSep')) || '—' }}</template></el-table-column>
          </el-table>
          <div v-else class="empty"><div class="t">{{ t('security.emptyHistory') }}</div><div class="d">{{ t('security.emptyHistoryHint') }}</div></div>
        </el-tab-pane>
      </el-tabs>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { fmtTime } from '../status'
import PageHeader from '../components/PageHeader.vue'
import { t } from '../i18n'
import { Lock, InfoFilled, WarningFilled, Search, CircleCheck, VideoPlay, Files, MagicStick, Document, Connection, Box, Aim } from '@element-plus/icons-vue'

const route = useRoute(); const pid = Number(route.params.projectId)
const tab = ref('basic')
const baseUrl = ref(''); const result = ref<any>(null); const err = ref('')
async function scan() {
  err.value = ''; result.value = null
  try { result.value = await api.securityScan(pid, { base_url: baseUrl.value }) }
  catch (e: any) { err.value = e.message }
}

const engines = [
  { key: 'zap', name: 'security.engZapName', desc: 'security.engZapDesc', icon: Connection },
  { key: 'semgrep', name: 'security.engSemgrepName', desc: 'security.engSemgrepDesc', icon: Document },
  { key: 'osv', name: 'security.engOsvName', desc: 'security.engOsvDesc', icon: Box },
  { key: 'gitleaks', name: 'security.engGitleaksName', desc: 'security.engGitleaksDesc', icon: Lock },
  { key: 'nuclei', name: 'security.engNucleiName', desc: 'security.engNucleiDesc', icon: Aim },
]
const engine = ref('osv'); const target = ref(''); const running = ref(false); const deepErr = ref('')
const runs = ref<any[]>([]); const latestRun = ref<any>(null)
function sevType(s: string) { return s === 'high' ? 'danger' : s === 'medium' ? 'warning' : 'info' }
async function loadRuns() {
  try { const r = await api.listSecurityRuns(pid); runs.value = r.runs; if (r.runs.length) latestRun.value = r.runs[0] } catch { runs.value = [] }
}
async function runDeep() {
  running.value = true; deepErr.value = ''
  try { latestRun.value = await api.createSecurityRun(pid, { engine: engine.value, target: target.value }); await loadRuns() }
  catch (e: any) { deepErr.value = e.message }
  finally { running.value = false }
}
const analyzing = ref(false); const aiErr = ref('')
async function analyzeAi() {
  if (!latestRun.value) return
  analyzing.value = true; aiErr.value = ''
  try { latestRun.value = await api.analyzeSecurityRun(latestRun.value.id); await loadRuns() }
  catch (e: any) { aiErr.value = e.message }
  finally { analyzing.value = false }
}
const baselines = ref<any>({}); const settingBaseline = ref(false)
const baselineText = computed(() => {
  const parts = Object.entries(baselines.value).map(([e, b]: any) => t('security.baselineItem', { engine: e, n: (b as any).count }))
  return parts.length ? parts.join(' · ') : t('security.baselineUnset')
})
async function loadBaselines() { try { baselines.value = (await api.getSecurityBaselines(pid)).baselines } catch { baselines.value = {} } }
async function setBaseline() {
  settingBaseline.value = true; deepErr.value = ''
  try { await api.setSecurityBaseline(pid, { engine: engine.value }); await loadBaselines(); await loadRuns() }
  catch (e: any) { deepErr.value = e.message }
  finally { settingBaseline.value = false }
}
onMounted(() => { loadRuns(); loadBaselines() })
</script>

<style scoped>
.tabs-panel { padding: 8px 22px 22px; }
.field label { display: block; font-size: 12.5px; font-weight: 600; color: var(--ink-2); margin-bottom: 6px; }
.hint { font-size: 12px; color: var(--ink-3); margin: 6px 0 0; }
.toolbar { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; }
.result-block { margin-top: 18px; padding: 18px; border-radius: 12px; background: var(--surface-2); }
.whatchecks { margin-top: 20px; padding-top: 18px; box-shadow: inset 0 1px 0 var(--line-soft); }
.wc-title { font-size: 12px; font-weight: 650; color: var(--ink-3); letter-spacing: .03em; margin-bottom: 12px; }
.wc-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
@media (max-width: 900px) { .wc-grid { grid-template-columns: minmax(0, 1fr); } }
.wc { padding: 14px; border-radius: 11px; background: var(--surface-2); display: flex; flex-direction: column; gap: 4px; }
.wcn { font-size: 10.5px; font-weight: 700; color: var(--brand); letter-spacing: .06em; }
.wc b { font-size: 13px; font-weight: 600; color: var(--ink); }
.wc i { font-style: normal; font-size: 11.8px; color: var(--ink-3); line-height: 1.6; }
.engines { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }
@media (max-width: 1100px) { .engines { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.engine {
  display: flex; align-items: center; gap: 10px; padding: 12px; border: none; cursor: pointer;
  border-radius: 12px; background: var(--surface); box-shadow: var(--shadow-xs);
  font-family: inherit; text-align: left; transition: all .18s var(--ease);
}
.engine:hover { box-shadow: var(--shadow-sm); transform: translateY(-1px); }
.engine.on { background: var(--brand-soft); box-shadow: inset 0 0 0 1px rgba(0,122,255,.22), var(--shadow-xs); }
.engine.on .eico { background: var(--brand); color: #fff; }
.engine.on .eradio { background: var(--brand); box-shadow: inset 0 0 0 2px #fff; }
.eico {
  width: 32px; height: 32px; border-radius: 9px; display: grid; place-items: center;
  background: var(--surface-2); color: var(--ink-2); flex-shrink: 0; transition: all .18s var(--ease);
}
.etext { display: flex; flex-direction: column; min-width: 0; flex: 1; }
.etext b { font-size: 12.8px; font-weight: 650; color: var(--ink); }
.etext i { font-style: normal; font-size: 11px; color: var(--ink-3); margin-top: 1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.eradio { width: 14px; height: 14px; border-radius: 50%; box-shadow: inset 0 0 0 1px var(--line); flex-shrink: 0; transition: all .18s var(--ease); }
.baseline {
  display: flex; align-items: center; gap: 8px; margin-top: 12px; padding: 9px 12px;
  border-radius: 10px; background: var(--surface-2); font-size: 12.5px; color: var(--ink-2);
}
.counts { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.cnt {
  display: flex; flex-direction: column; align-items: center; min-width: 74px; padding: 8px 12px;
  border-radius: 10px; background: var(--surface);
}
.cnt b { font-size: 22px; font-weight: 650; line-height: 1.2; font-variant-numeric: tabular-nums; }
.cnt span { font-size: 11px; color: var(--ink-3); }
.cnt.high b { color: var(--danger); }
.cnt.medium b { color: var(--warn); }
.cnt.low b { color: var(--brand); }
.cnt.info b { color: var(--ink-3); }
.cnt-run { margin-left: auto; display: flex; flex-direction: column; align-items: flex-end; gap: 4px; font-size: 11.5px; }
.ai-block { margin-top: 14px; padding: 14px 16px; border-radius: 12px; background: var(--ai-soft); }
.ai-title { display: flex; align-items: center; gap: 7px; font-size: 13px; color: var(--ai-ink); }
.ai-text { white-space: pre-wrap; margin-top: 8px; line-height: 1.78; font-size: 13px; color: var(--ai-ink); }
.finding-detail { padding: 8px 16px; line-height: 1.78; white-space: pre-wrap; word-break: break-word; font-size: 12.8px; }
.ai-finding { background: var(--ai-soft); border-left: 3px solid var(--ai); border-radius: 6px; padding: 10px 12px; margin-top: 10px; }
</style>
