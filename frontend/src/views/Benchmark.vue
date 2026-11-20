<template>
  <div>
    <PageHeader title="度量基准" sub="归因准确率/误报率/漏报率 + 历史 BUG 复现，只做度量、不制造结论"
                crumb="质量结论 · 度量基准" :back="`/effectiveness/${pid}`">
      <el-button :loading="busy" @click="load"><el-icon><Refresh /></el-icon>刷新</el-button>
    </PageHeader>

    <!-- 归因基准 -->
    <div class="panel">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">归因准确率基准</span>
          <span class="panel-note">product / data / environment / contract / flaky 混淆矩阵口径</span>
        </div>
        <el-button size="small" @click="showImport = !showImport">
          {{ showImport ? '收起' : '导入人工标签' }}
        </el-button>
      </div>

      <div v-if="attr && attr.status === 'ok'" class="stats">
        <div class="stat">
          <div class="stat-label">准确率</div>
          <div class="stat-num" :class="accClass">{{ pct(attr.accuracy) }}</div>
          <div class="stat-foot">{{ attr.correct }} / {{ attr.samples }} 条一致</div>
        </div>
        <div class="stat">
          <div class="stat-label">误报率</div>
          <div class="stat-num" :class="rateClass(attr.false_positive_rate, false)">
            {{ pct(attr.false_positive_rate) }}
          </div>
          <div class="stat-foot">非 product 误判为 product：{{ attr.false_positive }} 条
            <span v-if="attr.false_positive_rate === null">（无 product 判定，不计算）</span>
          </div>
        </div>
        <div class="stat">
          <div class="stat-label">漏报率</div>
          <div class="stat-num" :class="rateClass(attr.false_negative_rate, true)">
            {{ pct(attr.false_negative_rate) }}
          </div>
          <div class="stat-foot">product 漏判：{{ attr.false_negative }} 条
            <span v-if="attr.false_negative_rate === null">（无 product 标签，不计算）</span>
          </div>
        </div>
        <div class="stat">
          <div class="stat-label">样本量</div>
          <div class="stat-num">{{ attr.samples }}</div>
          <div class="stat-foot">最近运行 {{ fmt(attr.created_at) }}</div>
        </div>
      </div>

      <div v-else class="callout warn">
        <el-icon class="ico"><Warning /></el-icon>
        <div>
          <b>样本不足</b>：{{ attr?.message || '还没有归因基准运行。' }}
          <div class="hint">
            先给失败结果打人工标签，再导入：
            <code>[{"execution_id": 12, "expected_category": "product"}]</code>
            （类别仅限 product / data / environment / contract / flaky）
          </div>
        </div>
      </div>

      <div v-if="showImport" class="importbox">
        <el-input v-model="labelsText" type="textarea" :rows="6"
                  placeholder='[{"execution_id": 12, "expected_category": "product"}]' />
        <div class="importrow">
          <span class="dim">样本量低于阈值只返回“样本不足”，不会造指标。</span>
          <el-button type="primary" :loading="importing" @click="importLabels">导入并计算</el-button>
        </div>
      </div>

      <p v-if="attr && attr.definition" class="def"><b>指标口径：</b>{{ attr.definition }}</p>

      <div v-if="confusionRows.length" class="confusion">
        <div class="sb-h">混淆矩阵（行=人工标签，列=平台归因）</div>
        <el-table :data="confusionRows" size="small" border>
          <el-table-column prop="expected" label="人工标签" width="130" />
          <el-table-column v-for="c in categories" :key="c" :prop="c" :label="c" width="96" align="center" />
          <el-table-column prop="other" label="other/unknown" width="130" align="center" />
        </el-table>
      </div>
    </div>

    <!-- 历史 BUG 复现 -->
    <div class="panel" style="margin-top: 18px">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">历史 BUG 复现基准</span>
          <span class="panel-note">按 steps 发真实 HTTP，全部步骤满足预期才 passed；失败不建 BUG</span>
        </div>
        <div class="head-actions">
          <el-input v-model="fallbackBaseUrl" size="small" placeholder="统一 base_url（用例为空时使用）"
                    style="width: 260px" />
          <el-button size="small" :loading="seeding" @click="seedCases">从历史缺陷派生</el-button>
          <el-button size="small" type="primary" @click="openCreate">新建用例</el-button>
        </div>
      </div>

      <div v-if="cases.length === 0 || needsManual" class="callout warn" style="margin-bottom: 12px">
        <el-icon class="ico"><Warning /></el-icon>
        <div>
          <b>需人工补充复现步骤</b>：历史缺陷描述里没有可提取的明确接口时不自动生成用例——
          编出来的步骤会把度量变成噪音。手工补 steps 后可在这里直接运行。
        </div>
      </div>

      <el-table :data="cases" size="small" row-key="id">
        <el-table-column type="expand">
          <template #default="s">
            <div class="expandbox">
              <div class="sb-h">步骤定义</div>
              <el-table :data="s.row.steps || []" size="small">
                <el-table-column prop="method" label="方法" width="90" />
                <el-table-column prop="path" label="路径" min-width="180" />
                <el-table-column prop="expect_status" label="期望状态" width="100" />
                <el-table-column prop="expect_json_path" label="期望 JSON 路径" min-width="160" />
              </el-table>
              <div class="sb-h" style="margin-top: 14px">上次运行结果</div>
              <p v-if="!s.row.last_result || !s.row.last_result.steps" class="dim">
                还没有运行记录。填好 base_url 后点「运行」。
              </p>
              <template v-else>
                <p class="dim">
                  {{ s.row.last_result.status }} · {{ s.row.last_result.steps_ok }}/{{
                    s.row.last_result.steps_total }} 步满足 · {{ fmt(s.row.last_result.ran_at) }}
                </p>
                <el-table :data="s.row.last_result.steps" size="small">
                  <el-table-column prop="index" label="#" width="50" />
                  <el-table-column prop="method" label="方法" width="80" />
                  <el-table-column prop="path" label="路径" min-width="150" />
                  <el-table-column label="状态" width="120">
                    <template #default="r">
                      <span :class="r.row.ok ? 'ok' : 'bad'">
                        {{ r.row.actual_status ?? '-' }} / 期望 {{ r.row.expected_status }}
                      </span>
                    </template>
                  </el-table-column>
                  <el-table-column prop="snippet" label="响应摘要" min-width="240" show-overflow-tooltip />
                  <el-table-column prop="error" label="问题" min-width="160" show-overflow-tooltip />
                </el-table>
              </template>
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="'用例'" min-width="240">
          <template #default="s">
            <div class="case-name">{{ s.row.name }}</div>
            <div class="dim small">
              <router-link v-if="s.row.defect_id" :to="`/defect/${s.row.defect_id}`" class="codelink">
                {{ s.row.defect_code || ('#' + s.row.defect_id) }}
              </router-link>
              <span v-else>无关联缺陷</span>
              · {{ (s.row.steps || []).length }} 步
            </div>
          </template>
        </el-table-column>
        <el-table-column label="base_url" min-width="200">
          <template #default="s">
            <el-input v-model="s.row._base" size="small" :placeholder="fallbackBaseUrl || 'http://127.0.0.1:8000'" />
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="s">
            <el-tag size="small" :type="tagType(s.row.status)" effect="light">{{ statusLabel(s.row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="110" fixed="right">
          <template #default="s">
            <el-button size="small" type="primary" plain :loading="runningId === s.row.id"
                       @click="runCase(s.row)">运行</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 基准运行记录 -->
    <div class="panel" style="margin-top: 18px">
      <div class="panel-head">
        <div class="left"><span class="panel-title">基准运行记录</span>
          <span class="panel-note">每次计算/运行都留一条快照，供回查「当时是多少」</span></div>
      </div>
      <el-table :data="runs" size="small">
        <el-table-column label="类型" width="130">
          <template #default="s">
            <el-tag size="small" effect="light" :type="s.row.kind === 'attribution' ? 'success' : 'warning'">
              {{ s.row.kind === 'attribution' ? '归因准确率' : '历史缺陷复现' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="total" label="样本/步骤" width="100" />
        <el-table-column prop="correct" label="符合" width="80" />
        <el-table-column prop="false_positive" label="误报" width="80" />
        <el-table-column prop="false_negative" label="漏报/失败" width="100" />
        <el-table-column prop="notes" label="说明" min-width="280" show-overflow-tooltip />
        <el-table-column label="时间" width="150">
          <template #default="s">{{ fmt(s.row.created_at) }}</template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="createOpen" title="新建复现用例" width="640px">
      <el-form label-width="92px">
        <el-form-item label="名称"><el-input v-model="form.name" placeholder="如 BUG-108 · TRACE /api/lyric" /></el-form-item>
        <el-form-item label="缺陷 ID"><el-input v-model="form.defectId" placeholder="可选，缺陷 id（不填则不关联）" /></el-form-item>
        <el-form-item label="base_url"><el-input v-model="form.baseUrl" placeholder="http://127.0.0.1:8840（可留空，运行时再填）" /></el-form-item>
        <el-form-item label="steps">
          <el-input v-model="form.steps" type="textarea" :rows="7"
                    placeholder='[{"method":"GET","path":"/api/lyric","expect_status":200,"expect_json_path":"ok"}]' />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createOpen = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createCase">创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import PageHeader from '../components/PageHeader.vue'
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
  return s === 'passed' ? '通过' : s === 'failed' ? '失败' : '草稿'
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
    ElMessage.error(e.message || '加载失败')
  } finally {
    busy.value = false
  }
}

async function importLabels() {
  let labels: any[]
  try {
    labels = JSON.parse(labelsText.value)
  } catch {
    ElMessage.error('标签必须是合法 JSON 数组')
    return
  }
  importing.value = true
  try {
    const out = await api.attributionBenchmark(pid.value, labels)
    if (out.status === 'insufficient') {
      ElMessage.warning(out.message || '样本不足')
    } else {
      ElMessage.success(`已计算：准确率 ${pct(out.accuracy)}（${out.total} 条样本）`)
    }
    await load()
  } catch (e: any) {
    ElMessage.error(e.message || '导入失败')
  } finally {
    importing.value = false
  }
}

async function seedCases() {
  seeding.value = true
  try {
    const out = await api.seedReproductions(pid.value)
    ElMessage.success(out.created ? `已从历史缺陷派生 ${out.created} 条用例` : '没有可派生的用例（需人工补充）')
    await load()
  } catch (e: any) {
    ElMessage.error(e.message || '派生失败')
  } finally {
    seeding.value = false
  }
}

async function runCase(row: any) {
  const base = (row._base || fallbackBaseUrl.value || '').trim()
  if (!base) {
    ElMessage.warning('请先填写 base_url（被测服务地址）')
    return
  }
  runningId.value = row.id
  try {
    const out = await api.runReproduction(row.id, base)
    if (out.status === 'passed') {
      ElMessage.success(`复现通过：${out.steps_ok}/${out.steps_total} 步满足预期`)
    } else {
      ElMessage.warning(`复现失败：${out.steps_ok}/${out.steps_total} 步满足预期（回归或环境未就绪）`)
    }
    await load()
  } catch (e: any) {
    ElMessage.error(e.message || '运行失败')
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
    ElMessage.warning('名称必填')
    return
  }
  let steps: any[]
  try {
    steps = JSON.parse(form.value.steps || '[]')
  } catch {
    ElMessage.error('steps 必须是合法 JSON 数组')
    return
  }
  creating.value = true
  try {
    const body: any = { name: form.value.name.trim(), steps, base_url: form.value.baseUrl.trim() }
    if (form.value.defectId.trim()) body.defect_id = Number(form.value.defectId.trim())
    await api.createReproduction(pid.value, body)
    ElMessage.success('已创建')
    createOpen.value = false
    await load()
  } catch (e: any) {
    ElMessage.error(e.message || '创建失败')
  } finally {
    creating.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.panel { margin-bottom: 0; }
.stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
@media (max-width: 1080px) { .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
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
.head-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.expandbox { padding: 6px 16px 14px; }
.sb-h { font-size: 12.5px; font-weight: 600; color: var(--ink-2); margin-bottom: 8px; }
.case-name { font-weight: 600; font-size: 13px; color: var(--ink); }
.small { font-size: 11.5px; }
.codelink { font-family: ui-monospace, Menlo, monospace; font-size: 11.5px; color: var(--brand-ink); text-decoration: none; }
.ok { color: var(--ok-ink, #0f9d76); font-weight: 600; }
.bad { color: var(--danger-ink, #d64545); font-weight: 600; }
</style>
