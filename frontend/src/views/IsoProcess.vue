<template>
  <div>
    <PageHeader :title="t('iso.title')" :crumb="t('iso.crumb')" :back="`/report/${pid}`">
      <el-button :loading="busy" @click="load"><el-icon><Refresh /></el-icon>{{ t('common.refresh') }}</el-button>
      <el-button type="primary" :disabled="!plan" @click="download"><el-icon><Download /></el-icon>{{ t('iso.btnDownloadPlan') }}</el-button>
      <el-button @click="openImport"><el-icon><Upload /></el-icon>{{ t('iso.btnImportJunit') }}</el-button>
    </PageHeader>

    <div v-if="plan" class="panel">
      <div class="sb-h">{{ t('iso.planHead', { std: plan.standard }) }}</div>
      <div class="sum">
        <div class="sc"><b>{{ plan.scope.requirements }}</b><span>{{ t('iso.statRequirements') }}</span></div>
        <div class="sc"><b>{{ plan.scope.testcases }}</b><span>{{ t('iso.colCases') }}</span></div>
        <div class="sc"><b>{{ plan.scope.executions }}</b><span>{{ t('iso.statExecutions') }}</span></div>
        <div class="sc"><b>{{ plan.scope.platforms.join(' / ') || '—' }}</b><span>{{ t('iso.statPlatforms') }}</span></div>
      </div>

      <div class="sb-h" style="margin-top:18px">{{ t('iso.levelsHead') }}</div>
      <el-table :data="plan.levels" size="small">
        <el-table-column prop="level" :label="t('iso.colLevel')" width="120" />
        <el-table-column :label="t('iso.colCoverage')" width="110">
          <template #default="s">
            <el-tag size="small" :type="s.row.covered ? 'success' : 'danger'" effect="light">
              {{ s.row.covered ? t('iso.covered') : t('iso.gap') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="evidence" :label="t('iso.colEvidence')" min-width="320" show-overflow-tooltip />
      </el-table>

      <div class="grid2">
        <div>
          <div class="sb-h" style="margin-top:18px">{{ t('iso.entryCriteriaHead') }}</div>
          <ul class="crit"><li v-for="x in plan.entry_criteria" :key="x">{{ x }}</li></ul>
        </div>
        <div>
          <div class="sb-h" style="margin-top:18px">{{ t('iso.exitCriteriaHead') }}</div>
          <ul class="crit"><li v-for="x in plan.exit_criteria" :key="x">{{ x }}</li></ul>
        </div>
      </div>

      <div class="sb-h" style="margin-top:18px">{{ t('iso.risksHead') }}</div>
      <div v-if="plan.risks.length" class="risklist">
        <div v-for="r in plan.risks" :key="r.requirement" class="riskrow">
          <EntityRef type="requirement" :code="r.requirement" compact />
          <span class="dim">{{ r.score }}</span>
          <span class="dim">{{ (r.reasons || []).join('；') }}</span>
        </div>
      </div>
      <p v-else class="dim">{{ t('iso.risksEmpty') }}</p>

      <div class="sb-h" style="margin-top:18px">{{ t('iso.runsHead', { n: runs.length }) }}</div>
      <el-table :data="runs" size="small">
        <template #empty><TableEmpty :sub="t('iso.emptyRuns')" /></template>
        <el-table-column prop="level_label" :label="t('iso.colLevel')" width="110" />
        <el-table-column prop="total" :label="t('iso.colCases')" width="80" />
        <el-table-column prop="passed" :label="t('iso.colPassed')" width="80" />
        <el-table-column prop="failed" :label="t('iso.colFailed')" width="80" />
        <el-table-column prop="skipped" :label="t('iso.colSkipped')" width="80" />
        <el-table-column label="代码覆盖率" width="110">
          <template #default="s">
            <el-tag v-if="s.row.coverage_pct !== null && s.row.coverage_pct !== undefined" size="small" type="success">
              {{ s.row.coverage_pct }}%
            </el-tag>
            <span v-else class="dim">—</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('iso.colTime')" width="190">
          <template #default="s">{{ (s.row.created_at || '').replace('T', ' ').slice(0, 19) }}</template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="importDlg" :title="t('iso.dlgTitle')" width="640px">
      <div class="row" style="gap:10px;margin-bottom:10px">
        <el-select v-model="level" style="width:180px">
          <el-option :label="t('iso.levelUnit')" value="unit" />
          <el-option :label="t('iso.levelIntegration')" value="integration" />
          <el-option label="系统测试" value="system" />
          <el-option label="验收测试" value="acceptance" />
          <el-option label="可维护性测试" value="maintainability" />
          <el-option label="可移植性测试" value="portability" />
        </el-select>
        <span class="dim" style="font-size:12px">{{ t('iso.importHint') }}</span>
      </div>
      <el-input v-model="xml" type="textarea" :rows="10" :placeholder="t('iso.xmlPh')" />
      <div v-if="importMsg" class="hintbox" style="margin-top:10px;font-size:12px">{{ importMsg }}</div>
      <template #footer>
        <el-button @click="importDlg = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="importBusy" @click="doImport">{{ t('iso.btnImport') }}</el-button>
      </template>
    </el-dialog>

    <div v-if="audit" class="panel" style="margin-top:16px">
      <div class="sb-h">{{ t('iso.auditHead', { s: audit.summary.supported, p: audit.summary.partial, m: audit.summary.missing }) }}</div>
      <el-table :data="audit.rows" size="small">
        <el-table-column prop="clause" :label="t('iso.colProcess')" width="170" />
        <el-table-column prop="item" :label="t('iso.colClause')" width="170" />
        <el-table-column :label="t('iso.colStatus')" width="90">
          <template #default="s">
            <el-tag size="small" :type="tag(s.row.status)" effect="light">{{ label(s.row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="evidence" :label="t('iso.colGapEvidence')" min-width="340" show-overflow-tooltip />
      </el-table>
      <p class="dim" style="margin-top:8px;font-size:11.5px">{{ audit.note }}</p>
      <div v-if="audit.history?.length" style="margin-top:16px">
        <div class="sb-h">过程审计历史版本快照 (当前 v{{ audit.version || audit.history.length }})</div>
        <el-table :data="audit.history" size="small">
          <el-table-column label="版本" width="90"><template #default="s"><span class="chip">v{{ s.row.version }}</span></template></el-table-column>
          <el-table-column label="支持条款" width="110"><template #default="s">{{ s.row.summary?.supported ?? 0 }}</template></el-table-column>
          <el-table-column label="部分支持" width="110"><template #default="s">{{ s.row.summary?.partial ?? 0 }}</template></el-table-column>
          <el-table-column label="缺口条款" width="110"><template #default="s">{{ s.row.summary?.missing ?? 0 }}</template></el-table-column>
          <el-table-column label="留档时间" min-width="180"><template #default="s">{{ (s.row.created_at || '').replace('T', ' ').slice(0, 19) }}</template></el-table-column>
        </el-table>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import TableEmpty from '../components/TableEmpty.vue'
import EntityRef from '../components/EntityRef.vue'
import { Refresh, Download } from '@element-plus/icons-vue'

const route = useRoute()
const pid = computed(() => Number(route.params.projectId))
const plan = ref<any>(null)
const audit = ref<any>(null)
const busy = ref(false)
const runs = ref<any[]>([])
const importDlg = ref(false)
const level = ref('unit')
const xml = ref('')
const importBusy = ref(false)
const importMsg = ref('')
function tag(s: string) { return s === 'supported' ? 'success' : s === 'partial' ? 'warning' : 'danger' }
function label(s: string) { return ({ supported: '支持', partial: '部分', missing: '缺口' } as any)[s] || s }
async function load() {
  busy.value = true
  try {
    plan.value = await api.testPlan(pid.value)
    audit.value = await api.processAudit(pid.value)
    const lv = await api.testLevels(pid.value)
    runs.value = lv.runs || []
  } finally { busy.value = false }
}
function openImport() { importDlg.value = true; importMsg.value = '' }
async function doImport() {
  if (!xml.value.trim()) { importMsg.value = '先粘贴 JUnit XML'; return }
  importBusy.value = true; importMsg.value = ''
  try {
    const r = await api.importTestLevels(pid.value, { level: level.value, xml: xml.value })
    importMsg.value = `导入成功：${r.total} 条（通过 ${r.passed} / 失败 ${r.failed}）`
    xml.value = ''
    await load()
  } catch (e: any) { importMsg.value = '导入失败：' + e.message }
  finally { importBusy.value = false }
}
function download() {
  const blob = new Blob([plan.value?.markdown || ''], { type: 'text/markdown;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `test-plan-${pid.value}.md`
  a.click()
  URL.revokeObjectURL(a.href)
}
onMounted(load)
</script>

<style scoped>
.sum { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; padding-bottom: 16px; border-bottom: 1px solid var(--line-soft); }
.sc {
  display: flex; flex-direction: column; gap: 3px; padding: 12px 14px; min-width: 0;
  background: var(--surface-2); border: 1px solid var(--line-soft); border-radius: 12px;
  transition: border-color .2s var(--ease), background .2s var(--ease);
}
.sc:hover { border-color: var(--line); background: var(--surface); }
.sc b { font-size: 24px; line-height: 1.2; letter-spacing: -.02em; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.sc span { font-size: 11.5px; color: var(--ink-3); }
@media (max-width: 900px) {
  .sum { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .grid2 { grid-template-columns: 1fr; }
}
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }
.crit { margin: 0; padding-left: 18px; font-size: 12.5px; color: var(--ink-2); line-height: 1.9; }
.riskrow { display: flex; gap: 12px; font-size: 12.5px; padding: 4px 0; border-bottom: 1px dashed var(--line-soft); }
</style>
