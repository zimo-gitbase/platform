<template>
  <div>
    <PageHeader :crumb="t('matrix.crumb')" :title="t('matrix.title')"
      :sub="t('matrix.sub')">
      <el-button type="primary" :loading="backfillBusy" @click="backfillDlg = true">
        <el-icon><MagicStick /></el-icon>{{ t('matrix.backfill') }}
      </el-button>
      <el-button :loading="exporting" @click="exportCsv"><el-icon><Download /></el-icon>{{ t('matrix.exportCsv') }}</el-button>
      <el-button @click="$router.push('/report/' + route.params.projectId)"><el-icon><DataAnalysis /></el-icon>{{ t('matrix.report') }}</el-button>
    </PageHeader>

    <div class="hero">
      <div class="ring" :style="{ '--p': percent }">
        <div class="ring-inner">
          <b>{{ percent }}%</b>
          <span>{{ t('matrix.coverageLabel') }}</span>
        </div>
      </div>
      <div class="hero-main">
        <div class="hero-title">{{ t('matrix.heroTitle', { c: data.coverage?.covered, r: data.coverage?.requirements }) }}</div>
        <div class="hero-desc">{{ t('matrix.heroDesc') }}</div>
        <div class="hero-stats">
          <span class="hs"><b>{{ uncovered }}</b> {{ t('matrix.suffixUncovered') }}</span>
          <span class="hs"><b>{{ data.rows?.length || 0 }}</b> {{ t('matrix.suffixRequirements') }}</span>
          <span class="hs"><b>{{ totalCases }}</b> {{ t('matrix.suffixCases') }}</span>
          <span class="hs"><b>{{ totalDefects }}</b> {{ t('matrix.suffixDefects') }}</span>
        </div>
      </div>
    </div>

    <el-dialog v-model="backfillDlg" :title="t('matrix.backfill')" width="560px">
      <p class="panel-note" style="margin-bottom:14px">
        {{ t('matrix.dlgDesc', { n: Math.max(0, (data.coverage?.requirements || 0) - (data.coverage?.covered || 0)) }) }}
      </p>
      <el-form label-position="top">
        <el-form-item :label="t('matrix.mode')">
          <el-radio-group v-model="backfill.mode">
            <el-radio-button value="rule">{{ t('matrix.modeRule') }}</el-radio-button>
            <el-radio-button value="llm">{{ t('matrix.modeLlm') }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item :label="t('matrix.perReq')">
          <el-input-number v-model="backfill.per_requirement" :min="1" :max="5" />
        </el-form-item>
        <el-form-item v-if="backfill.mode === 'llm'" :label="t('matrix.aiLimit')">
          <el-input-number v-model="backfill.ai_limit" :min="1" :max="100" />
          <span class="dim" style="margin-left:8px">{{ t('matrix.aiLimitHint') }}</span>
        </el-form-item>
      </el-form>
      <div v-if="job" class="jobbox">
        <el-progress :percentage="job.total ? Math.round(job.processed / job.total * 100) : 0" :stroke-width="8" />
        <div class="jobmeta">
          {{ t('matrix.jobMeta', { done: job.processed, total: job.total, created: job.created_cases }) }}
          <el-tag size="small" :type="job.status === 'done' ? 'success' : job.status === 'cancelled' ? 'info' : 'warning'">{{ job.status }}</el-tag>
        </div>
      </div>
      <template #footer>
        <el-button v-if="job && job.status === 'running'" type="danger" plain @click="cancelBackfill">{{ t('common.cancel') }}</el-button>
        <el-button @click="backfillDlg = false">{{ t('matrix.close') }}</el-button>
        <el-button type="primary" :loading="backfillBusy" :disabled="job && job.status === 'running'" @click="startBackfill">
          {{ t('matrix.startBackfill') }}
        </el-button>
      </template>
    </el-dialog>

    <div class="panel">
      <div class="panel-head">
        <div class="left"><span class="panel-title">{{ t('matrix.panelTitle') }}</span></div>
        <div class="row">
          <el-input v-model="q" :placeholder="t('matrix.filterPh')" clearable style="width:220px">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-checkbox v-model="onlyUncovered">{{ t('matrix.onlyUncovered') }}</el-checkbox>
        </div>
      </div>
      <el-table :data="rows" size="default" row-key="requirement.id">
        <el-table-column :label="t('matrix.colReq')" width="330">
          <template #default="s">
            <EntityRef
              type="requirement"
              :id="s.row.requirement.id"
              :code="s.row.requirement.code"
              :title="s.row.requirement.title"
            />
          </template>
        </el-table-column>
        <el-table-column :label="t('matrix.colVersion')" width="78"><template #default="s"><span class="chip">v{{ s.row.requirement.version }}</span></template></el-table-column>
        <el-table-column prop="testcase_count" :label="t('matrix.colCases')" width="78" align="center" />
        <el-table-column prop="defect_count" :label="t('matrix.colBugs')" width="78" align="center" />
        <el-table-column :label="t('matrix.colCoverage')" width="100" align="center">
          <template #default="s"><el-tag size="small" :type="s.row.covered ? 'success' : 'danger'">{{ s.row.covered ? t('matrix.tdCovered') : t('matrix.tdUncovered') }}</el-tag></template>
        </el-table-column>
        <el-table-column :label="t('matrix.colLinkedCases')" min-width="320">
          <template #default="s">
            <EntityRef
              v-for="c in s.row.testcases"
              :key="c.id"
              type="testcase"
              :id="c.id"
              :code="c.code"
              :title="c.title"
              compact
            />
            <span v-if="!s.row.testcases.length" class="dim">—</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('matrix.colLinkedBugs')" min-width="150">
          <template #default="s">
            <EntityRef
              v-for="d in s.row.defects"
              :key="d.id"
              type="defect"
              :id="d.id"
              :code="d.code"
              :title="d.title"
              compact
            />
            <span v-if="!s.row.defects.length" class="dim">—</span>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!rows.length" class="empty">
        <div class="art"><el-icon :size="22"><Share /></el-icon></div>
        <div class="t">{{ onlyUncovered || q ? t('matrix.emptyFiltered') : t('matrix.empty') }}</div>
        <div class="d">{{ onlyUncovered || q ? t('matrix.emptyFilteredDesc') : t('matrix.emptyDesc') }}</div>
      </div>
      <div v-if="data.orphan_defects?.length" class="callout warn" style="margin-top:14px">
        <el-icon class="ico"><WarningFilled /></el-icon>
        <div>
          {{ t('matrix.orphan') }}
          <EntityRef
            v-for="d in data.orphan_defects"
            :key="d.id"
            type="defect"
            :id="d.id"
            :code="d.code"
            :title="d.title"
            compact
          />
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import { api, exportTraceability } from '../api'
import { t } from '../i18n'
import EntityRef from '../components/EntityRef.vue'
import PageHeader from '../components/PageHeader.vue'
import { DataAnalysis, Share, Search, WarningFilled, Download, MagicStick } from '@element-plus/icons-vue'

const data = ref<any>({ rows: [] }); const route = useRoute(); const exporting = ref(false)
const backfillDlg = ref(false); const backfillBusy = ref(false)
const backfill = ref({ mode: 'rule', per_requirement: 1, ai_limit: 10 })
const job = ref<any>(null)
let pollTimer: any = null
function stopPoll() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null } }
async function startBackfill() {
  backfillBusy.value = true
  try {
    const isLlm = backfill.value.mode === 'llm'
    job.value = await api.createCoverageJob(Number(route.params.projectId), {
      mode: backfill.value.mode, per_requirement: backfill.value.per_requirement,
      ai_limit: backfill.value.ai_limit,
      only_uncovered: !isLlm,
      target: isLlm ? 'thin' : 'uncovered',
    })
    stopPoll()
    pollTimer = setInterval(async () => {
      try {
        const j = await api.coverageJob(job.value.id)
        job.value = j
        if (j.status !== 'running') {
          stopPoll(); await load()
        }
      } catch { /* 忽略轮询失败 */ }
    }, 2000)
  } catch (e: any) { alert(e.message) }
  finally { backfillBusy.value = false }
}
async function cancelBackfill() {
  if (!job.value) return
  try { job.value = await api.cancelCoverageJob(job.value.id) } catch (e: any) { alert(e.message) }
}
async function load() { data.value = await api.matrix(Number(route.params.projectId)) }
async function exportCsv() {
  exporting.value = true
  try { await exportTraceability(Number(route.params.projectId)) }
  catch (e: any) { alert(e.message) }
  finally { exporting.value = false }
}
const q = ref(''); const onlyUncovered = ref(false)
const percent = computed(() => data.value.coverage ? Math.round(data.value.coverage.rate * 100) : 0)
const uncovered = computed(() => (data.value.rows || []).filter((r: any) => !r.covered).length)
const totalCases = computed(() => (data.value.rows || []).reduce((a: number, r: any) => a + (r.testcase_count || 0), 0))
const totalDefects = computed(() => (data.value.rows || []).reduce((a: number, r: any) => a + (r.defect_count || 0), 0))
const rows = computed(() => {
  const list = data.value.rows || []
  const k = q.value.trim().toLowerCase()
  return list.filter((r: any) => {
    if (onlyUncovered.value && r.covered) return false
    if (!k) return true
    return (r.requirement.code + ' ' + r.requirement.title).toLowerCase().includes(k)
  })
})
onMounted(async () => { await load() })
onUnmounted(stopPoll)
</script>

<style scoped>
.hero {
  display: flex; align-items: center; gap: 28px; padding: 22px 26px; border-radius: var(--r-lg);
  background: var(--surface); box-shadow: var(--shadow-sm); margin-bottom: 18px;
}
.ring {
  --p: 0;
  width: 116px; height: 116px; border-radius: 50%; flex-shrink: 0; display: grid; place-items: center;
  background: conic-gradient(var(--ok) calc(var(--p) * 1%), var(--line-soft) 0);
  transition: background .8s var(--ease-out);
}
.ring-inner {
  width: 92px; height: 92px; border-radius: 50%; background: var(--surface); display: flex;
  flex-direction: column; align-items: center; justify-content: center;
  box-shadow: inset 0 1px 3px rgba(16,24,40,.06);
}
.ring-inner b { font-size: 26px; font-weight: 650; letter-spacing: -.03em; color: var(--ink); font-variant-numeric: tabular-nums; }
.ring-inner span { font-size: 10.5px; color: var(--ink-3); margin-top: -2px; }
.hero-main { min-width: 0; }
.hero-title { font-size: 17px; font-weight: 650; letter-spacing: -.01em; }
.hero-desc { font-size: 12.8px; color: var(--ink-2); margin-top: 4px; line-height: 1.65; max-width: 620px; }
.hero-stats { display: flex; gap: 18px; margin-top: 12px; flex-wrap: wrap; }
.hs { font-size: 12px; color: var(--ink-3); }
.hs b { font-size: 14px; color: var(--ink); margin-right: 4px; font-variant-numeric: tabular-nums; }
.jobbox { margin-top: 6px; }
.jobmeta { display: flex; align-items: center; gap: 8px; margin-top: 8px; font-size: 12.5px; color: var(--ink-2); }
.reqlink { display: inline-flex; align-items: baseline; gap: 8px; color: var(--ink); font-weight: 550; }
.reqlink:hover { color: var(--brand-ink); }
.rcode { color: var(--ink-3); font-weight: 400; }
.chip.bug { background: var(--danger-soft); color: var(--danger-ink); }
.chip.bug:hover { background: rgba(255,59,48,.16); color: var(--danger-ink); }
</style>
