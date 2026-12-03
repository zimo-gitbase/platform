<template>
  <div>
    <PageHeader :title="t('bench.title')" :sub="t('bench.sub')"
                :crumb="t('bench.crumb')" :back="`/effectiveness/${pid}`">
      <el-button :loading="busy" @click="load"><el-icon><Refresh /></el-icon>{{ t('common.refresh') }}</el-button>
    </PageHeader>

    <!-- 归因基准 -->
    <div class="panel">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">{{ t('bench.attrTitle') }}</span>
          <span class="panel-note">{{ t('bench.attrNote') }}</span>
        </div>
        <el-button size="small" @click="showImport = !showImport">
          {{ showImport ? t('bench.collapse') : t('bench.importLabels') }}
        </el-button>
      </div>

      <div v-if="attr && attr.status === 'ok'" class="stats">
        <div class="stat">
          <div class="stat-label">{{ t('bench.accuracy') }}</div>
          <div class="stat-num" :class="accClass">{{ pct(attr.accuracy) }}</div>
          <div class="stat-foot">{{ t('bench.agreeFoot', { ok: attr.correct, n: attr.samples }) }}</div>
        </div>
        <div class="stat">
          <div class="stat-label">{{ t('bench.falsePositiveRate') }}</div>
          <div class="stat-num" :class="rateClass(attr.false_positive_rate, false)">
            {{ pct(attr.false_positive_rate) }}
          </div>
          <div class="stat-foot">{{ t('bench.fpFoot', { n: attr.false_positive }) }}
            <span v-if="attr.false_positive_rate === null">{{ t('bench.fpNA') }}</span>
          </div>
        </div>
        <div class="stat">
          <div class="stat-label">{{ t('bench.falseNegativeRate') }}</div>
          <div class="stat-num" :class="rateClass(attr.false_negative_rate, true)">
            {{ pct(attr.false_negative_rate) }}
          </div>
          <div class="stat-foot">{{ t('bench.fnFoot', { n: attr.false_negative }) }}
            <span v-if="attr.false_negative_rate === null">{{ t('bench.fnNA') }}</span>
          </div>
        </div>
        <div class="stat">
          <div class="stat-label">{{ t('bench.samples') }}</div>
          <div class="stat-num">{{ attr.samples }}</div>
          <div class="stat-foot">{{ t('bench.lastRun', { at: fmt(attr.created_at) }) }}</div>
        </div>
      </div>

      <div v-else class="callout warn">
        <el-icon class="ico"><Warning /></el-icon>
        <div>
          <b>{{ t('bench.insufficient') }}</b>{{ attr?.message || t('bench.noRunYet') }}
          <div class="hint">
            {{ t('bench.importHint') }}
            <code>[{"execution_id": 12, "expected_category": "product"}]</code>
            {{ t('bench.importHintRange') }}
          </div>
        </div>
      </div>

      <div v-if="showImport" class="importbox">
        <el-input v-model="labelsText" type="textarea" :rows="6"
                  placeholder='[{"execution_id": 12, "expected_category": "product"}]' />
        <div class="importrow">
          <span class="dim">{{ t('bench.importNote') }}</span>
          <el-button type="primary" :loading="importing" @click="importLabels">{{ t('bench.importCalc') }}</el-button>
        </div>
      </div>

      <p v-if="attr && attr.definition" class="def"><b>{{ t('bench.definition') }}</b>{{ attr.definition }}</p>

      <div v-if="confusionRows.length" class="confusion">
        <div class="sb-h">{{ t('bench.confusionHead') }}</div>
        <el-table :data="confusionRows" size="small" border>
          <el-table-column prop="expected" :label="t('bench.colExpected')" width="130" />
          <el-table-column v-for="c in categories" :key="c" :prop="c" :label="c" width="96" align="center" />
          <el-table-column prop="other" label="other/unknown" width="130" align="center" />
        </el-table>
      </div>
    </div>

    <!-- 历史 BUG 复现 -->
    <div class="panel" style="margin-top: 18px">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">{{ t('bench.reproTitle') }}</span>
          <span class="panel-note">{{ t('bench.reproNote') }}</span>
        </div>
        <div class="head-actions">
          <el-input v-model="fallbackBaseUrl" size="small" :placeholder="t('bench.baseUrlPh')"
                    style="width: 260px" />
          <el-button size="small" :loading="seeding" @click="seedCases">{{ t('bench.seed') }}</el-button>
          <el-button size="small" type="primary" @click="openCreate">{{ t('bench.newCase') }}</el-button>
        </div>
      </div>

      <div v-if="cases.length === 0 || needsManual" class="callout warn" style="margin-bottom: 12px">
        <el-icon class="ico"><Warning /></el-icon>
        <div>
          <b>{{ t('bench.needManualHead') }}</b>{{ t('bench.needManualDesc') }}
        </div>
      </div>

      <el-table :data="cases" size="small" row-key="id">
        <template #empty><TableEmpty :sub="t('bench.emptyCases')" /></template>
        <el-table-column type="expand">
          <template #default="s">
            <div class="expandbox">
              <div class="sb-h">{{ t('bench.stepsDef') }}</div>
              <el-table :data="s.row.steps || []" size="small">
                <el-table-column prop="method" :label="t('bench.colMethod')" width="90" />
                <el-table-column prop="path" :label="t('bench.colPath')" min-width="180" />
                <el-table-column prop="expect_status" :label="t('bench.colExpectStatus')" width="100" />
                <el-table-column prop="expect_json_path" :label="t('bench.colExpectJsonPath')" min-width="160" />
              </el-table>
              <div class="sb-h" style="margin-top: 14px">{{ t('bench.lastResult') }}</div>
              <p v-if="!s.row.last_result || !s.row.last_result.steps" class="dim">
                {{ t('bench.noRunRecord') }}
              </p>
              <template v-else>
                <p class="dim">
                  {{ t('bench.resultLine', {
                    status: s.row.last_result.status,
                    ok: s.row.last_result.steps_ok,
                    total: s.row.last_result.steps_total,
                    at: fmt(s.row.last_result.ran_at),
                  }) }}
                </p>
                <el-table :data="s.row.last_result.steps" size="small">
                  <el-table-column prop="index" label="#" width="50" />
                  <el-table-column prop="method" :label="t('bench.colMethod')" width="80" />
                  <el-table-column prop="path" :label="t('bench.colPath')" min-width="150" />
                  <el-table-column :label="t('bench.colStatus')" width="120">
                    <template #default="r">
                      <span :class="r.row.ok ? 'ok' : 'bad'">
                        {{ t('bench.actualVsExpected', { actual: r.row.actual_status ?? '-', expected: r.row.expected_status }) }}
                      </span>
                    </template>
                  </el-table-column>
                  <el-table-column prop="snippet" :label="t('bench.colSnippet')" min-width="240" show-overflow-tooltip />
                  <el-table-column prop="error" :label="t('bench.colProblem')" min-width="160" show-overflow-tooltip />
                </el-table>
              </template>
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="t('bench.colCase')" min-width="240">
          <template #default="s">
            <div class="case-name">{{ s.row.name }}</div>
            <div class="dim small">
              <router-link v-if="s.row.defect_id" :to="`/defect/${s.row.defect_id}`" class="codelink">
                {{ s.row.defect_code || ('#' + s.row.defect_id) }}
              </router-link>
              <span v-else>{{ t('bench.noDefect') }}</span>
              {{ t('bench.stepsCount', { n: (s.row.steps || []).length }) }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="base_url" min-width="200">
          <template #default="s">
            <el-input v-model="s.row._base" size="small" :placeholder="fallbackBaseUrl || 'http://127.0.0.1:8000'" />
          </template>
        </el-table-column>
        <el-table-column :label="t('bench.colStatus')" width="100">
          <template #default="s">
            <el-tag size="small" :type="tagType(s.row.status)" effect="light">{{ statusLabel(s.row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="110" fixed="right">
          <template #default="s">
            <el-button size="small" type="primary" plain :loading="runningId === s.row.id"
                       @click="runCase(s.row)">{{ t('bench.run') }}</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 基准运行记录 -->
    <div class="panel" style="margin-top: 18px">
      <div class="panel-head">
        <div class="left"><span class="panel-title">{{ t('bench.runsTitle') }}</span>
          <span class="panel-note">{{ t('bench.runsNote') }}</span></div>
      </div>
      <el-table :data="runs" size="small">
        <template #empty><TableEmpty :sub="t('bench.emptyRuns')" /></template>
        <el-table-column :label="t('bench.colKind')" width="130">
          <template #default="s">
            <el-tag size="small" effect="light" :type="s.row.kind === 'attribution' ? 'success' : 'warning'">
              {{ s.row.kind === 'attribution' ? t('bench.kindAttr') : t('bench.kindRepro') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="total" :label="t('bench.colTotal')" width="100" />
        <el-table-column prop="correct" :label="t('bench.colCorrect')" width="80" />
        <el-table-column prop="false_positive" :label="t('bench.colFp')" width="80" />
        <el-table-column prop="false_negative" :label="t('bench.colFn')" width="100" />
        <el-table-column prop="notes" :label="t('bench.colNotes')" min-width="280" show-overflow-tooltip />
        <el-table-column :label="t('bench.colTime')" width="150">
          <template #default="s">{{ fmt(s.row.created_at) }}</template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="createOpen" :title="t('bench.dialogCreate')" width="640px">
      <el-form label-width="92px">
        <el-form-item :label="t('bench.fieldName')"><el-input v-model="form.name" :placeholder="t('bench.fieldNamePh')" /></el-form-item>
        <el-form-item :label="t('bench.fieldDefectId')"><el-input v-model="form.defectId" :placeholder="t('bench.fieldDefectIdPh')" /></el-form-item>
        <el-form-item label="base_url"><el-input v-model="form.baseUrl" :placeholder="t('bench.fieldBaseUrlPh')" /></el-form-item>
        <el-form-item label="steps">
          <el-input v-model="form.steps" type="textarea" :rows="7"
                    placeholder='[{"method":"GET","path":"/api/lyric","expect_status":200,"expect_json_path":"ok"}]' />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createOpen = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="creating" @click="createCase">{{ t('bench.create') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import TableEmpty from '../components/TableEmpty.vue'
import { Refresh, Warning } from '@element-plus/icons-vue'

const route = useRoute()
const pid = computed(() => Number(route.params.projectId))
const categories = ['product', 'data', 'environment', 'contract', 'flaky']

const busy = ref(false)
const attr = ref<any>(null)
const runs = ref<any[]>([])
const cases = ref<any[]>([])
const needsManual = ref(false)

const showImport = ref(false)
const labelsText = ref('')
const importing = ref(false)
const seeding = ref(false)
const runningId = ref<number | null>(null)
const fallbackBaseUrl = ref('')

const createOpen = ref(false)
const creating = ref(false)
const form = ref({ name: '', defectId: '', baseUrl: '', steps: '' })

const confusionRows = computed(() => {
  const conf = attr.value?.confusion
  if (!conf) return []
  return Object.keys(conf).map((expected) => ({ expected, ...conf[expected] }))
})

function pct(v: number | null | undefined) {
  if (v === null || v === undefined) return '—'
  return (v * 100).toFixed(1) + '%'
}
function fmt(iso?: string) {
  if (!iso) return '—'
  const d = new Date(iso)
  return isNaN(d.getTime()) ? iso : d.toLocaleString()
}
const accClass = computed(() => {
  const a = attr.value?.accuracy
  if (a === null || a === undefined) return ''
  return a >= 0.85 ? 'ok' : a >= 0.6 ? 'warn' : 'danger'
})
function rateClass(v: number | null | undefined, badWhenHigh: boolean) {
  if (v === null || v === undefined) return ''
  if (v === 0) return 'ok'
  return badWhenHigh ? (v > 0.2 ? 'danger' : 'warn') : (v > 0.15 ? 'danger' : 'warn')
}
function statusLabel(s: string) {
  return s === 'passed' ? t('status.passed') : s === 'failed' ? t('status.failed') : t('status.draft')
}
function tagType(s: string) {
  return s === 'passed' ? 'success' : s === 'failed' ? 'danger' : 'info'
}

async function load() {
  busy.value = true
  try {
    const [bench, reps] = await Promise.all([api.benchmarks(pid.value), api.reproductions(pid.value)])
    attr.value = bench.attribution
    runs.value = bench.runs
    cases.value = (reps.cases || []).map((c: any) => ({ ...c, _base: c.base_url || '' }))
    needsManual.value = !!reps.needs_manual_steps
  } catch (e: any) {
    ElMessage.error(e.message || t('bench.loadFailed'))
  } finally {
    busy.value = false
  }
}

async function importLabels() {
  let labels: any[]
  try {
    labels = JSON.parse(labelsText.value)
  } catch {
    ElMessage.error(t('bench.labelsInvalid'))
    return
  }
  importing.value = true
  try {
    const out = await api.attributionBenchmark(pid.value, labels)
    if (out.status === 'insufficient') {
      ElMessage.warning(out.message || t('bench.insufficient'))
    } else {
      ElMessage.success(t('bench.calcDone', { acc: pct(out.accuracy), n: out.total }))
    }
    await load()
  } catch (e: any) {
    ElMessage.error(e.message || t('bench.importFailed'))
  } finally {
    importing.value = false
  }
}

async function seedCases() {
  seeding.value = true
  try {
    const out = await api.seedReproductions(pid.value)
    ElMessage.success(out.created ? t('bench.seedDone', { n: out.created }) : t('bench.seedNone'))
    await load()
  } catch (e: any) {
    ElMessage.error(e.message || t('bench.seedFailed'))
  } finally {
    seeding.value = false
  }
}

async function runCase(row: any) {
  const base = (row._base || fallbackBaseUrl.value || '').trim()
  if (!base) {
    ElMessage.warning(t('bench.needBaseUrl'))
    return
  }
  runningId.value = row.id
  try {
    const out = await api.runReproduction(row.id, base)
    if (out.status === 'passed') {
      ElMessage.success(t('bench.reproPass', { ok: out.steps_ok, total: out.steps_total }))
    } else {
      ElMessage.warning(t('bench.reproFail', { ok: out.steps_ok, total: out.steps_total }))
    }
    await load()
  } catch (e: any) {
    ElMessage.error(e.message || t('bench.runFailed'))
  } finally {
    runningId.value = null
  }
}

function openCreate() {
  form.value = { name: '', defectId: '', baseUrl: fallbackBaseUrl.value, steps: '' }
  createOpen.value = true
}

async function createCase() {
  if (!form.value.name.trim()) {
    ElMessage.warning(t('bench.nameRequired'))
    return
  }
  let steps: any[]
  try {
    steps = JSON.parse(form.value.steps || '[]')
  } catch {
    ElMessage.error(t('bench.stepsInvalid'))
    return
  }
  creating.value = true
  try {
    const body: any = { name: form.value.name.trim(), steps, base_url: form.value.baseUrl.trim() }
    if (form.value.defectId.trim()) body.defect_id = Number(form.value.defectId.trim())
    await api.createReproduction(pid.value, body)
    ElMessage.success(t('bench.created'))
    createOpen.value = false
    await load()
  } catch (e: any) {
    ElMessage.error(e.message || t('bench.createFailed'))
  } finally {
    creating.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.panel { margin-bottom: 0; }
.stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
.stat-label { font-size: 12.5px; color: var(--ink-3); }
.stat-num { font-size: 30px; font-weight: 700; letter-spacing: -.03em; margin-top: 4px; font-variant-numeric: tabular-nums; }
.stat-num.ok { color: var(--ok-ink, #0f9d76); }
.stat-num.warn { color: var(--warn-ink, #b7791f); }
.stat-num.danger { color: var(--danger-ink, #d64545); }
.stat-foot { font-size: 11.5px; color: var(--ink-3); margin-top: 4px; line-height: 1.5; }
.def { margin: 14px 0 0; font-size: 12px; color: var(--ink-3); line-height: 1.7; }
.hint { margin-top: 4px; font-size: 12px; color: var(--ink-3); }
.hint code, .stat-foot code { font-family: ui-monospace, Menlo, monospace; font-size: 11.5px; }
.importbox { margin-top: 14px; }
.importrow { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 10px; }
.importrow .dim { font-size: 12px; }
.confusion { margin-top: 16px; }
.panel-head { flex-wrap: wrap; row-gap: 8px; }
.head-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.head-actions .el-input { flex: 1 1 220px; width: auto !important; max-width: 320px; }
@media (max-width: 900px) {
  .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .head-actions { width: 100%; justify-content: flex-start; }
}
.expandbox { padding: 6px 16px 14px; }
.sb-h { font-size: 12.5px; font-weight: 600; color: var(--ink-2); margin-bottom: 8px; }
.case-name { font-weight: 600; font-size: 13px; color: var(--ink); }
.small { font-size: 11.5px; }
.codelink { font-family: ui-monospace, Menlo, monospace; font-size: 11.5px; color: var(--brand-ink); text-decoration: none; }
.ok { color: var(--ok-ink, #0f9d76); font-weight: 600; }
.bad { color: var(--danger-ink, #d64545); font-weight: 600; }
</style>
