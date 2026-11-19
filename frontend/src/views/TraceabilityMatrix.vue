<template>
  <div>
    <PageHeader crumb="质量结论 · 追溯矩阵" title="追溯矩阵"
      sub="每条需求覆盖了哪些用例、产生了哪些 BUG，一屏看清。点编号进详情，未覆盖的会标红。">
      <el-button type="primary" :loading="backfillBusy" @click="backfillDlg = true">
        <el-icon><MagicStick /></el-icon>补齐未覆盖需求
      </el-button>
      <el-button :loading="exporting" @click="exportCsv"><el-icon><Download /></el-icon>导出 CSV</el-button>
      <el-button @click="$router.push('/report/' + route.params.projectId)"><el-icon><DataAnalysis /></el-icon>测试报告</el-button>
    </PageHeader>

    <div class="hero">
      <div class="ring" :style="{ '--p': percent }">
        <div class="ring-inner">
          <b>{{ percent }}%</b>
          <span>需求覆盖</span>
        </div>
      </div>
      <div class="hero-main">
        <div class="hero-title">{{ data.coverage?.covered }}/{{ data.coverage?.requirements }} 条需求已挂用例</div>
        <div class="hero-desc">
          覆盖 = 该需求至少有一条用例。未覆盖的需求不会被任何执行验证到，是发布前最该补的缺口。
        </div>
        <div class="hero-stats">
          <span class="hs"><b>{{ uncovered }}</b>条未覆盖</span>
          <span class="hs"><b>{{ data.rows?.length || 0 }}</b>条需求</span>
          <span class="hs"><b>{{ totalCases }}</b>次用例关联</span>
          <span class="hs"><b>{{ totalDefects }}</b>个关联 BUG</span>
        </div>
      </div>
    </div>

    <el-dialog v-model="backfillDlg" title="补齐未覆盖需求" width="560px">
      <p class="panel-note" style="margin-bottom:14px">
        对当前未覆盖的 {{ Math.max(0, (data.coverage?.requirements || 0) - (data.coverage?.covered || 0)) }} 条需求批量生成用例。
        规则模式秒级完成（每需求 1–3 条骨架）；AI 模式只处理用例不足的 N 条需求，生成带步骤与期望的结构化用例（LLM 失败自动回退规则版）。
      </p>
      <el-form label-position="top">
        <el-form-item label="模式">
          <el-radio-group v-model="backfill.mode">
            <el-radio-button value="rule">规则补齐（快）</el-radio-button>
            <el-radio-button value="llm">AI 深化（前 N 条）</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="每需求生成条数">
          <el-input-number v-model="backfill.per_requirement" :min="1" :max="5" />
        </el-form-item>
        <el-form-item v-if="backfill.mode === 'llm'" label="AI 深化需求数（其余走规则）">
          <el-input-number v-model="backfill.ai_limit" :min="1" :max="100" />
          <span class="dim" style="margin-left:8px">每条约 10–30 秒，建议先 10 条试水</span>
        </el-form-item>
      </el-form>
      <div v-if="job" class="jobbox">
        <el-progress :percentage="job.total ? Math.round(job.processed / job.total * 100) : 0" :stroke-width="8" />
        <div class="jobmeta">
          已处理 {{ job.processed }}/{{ job.total }} · 新建用例 {{ job.created_cases }}
          <el-tag size="small" :type="job.status === 'done' ? 'success' : job.status === 'cancelled' ? 'info' : 'warning'">{{ job.status }}</el-tag>
        </div>
      </div>
      <template #footer>
        <el-button v-if="job && job.status === 'running'" type="danger" plain @click="cancelBackfill">取消</el-button>
        <el-button @click="backfillDlg = false">关闭</el-button>
        <el-button type="primary" :loading="backfillBusy" :disabled="job && job.status === 'running'" @click="startBackfill">
          开始补齐
        </el-button>
      </template>
    </el-dialog>

    <div class="panel">
      <div class="panel-head">
        <div class="left"><span class="panel-title">需求 → 用例 → BUG</span></div>
        <div class="row">
          <el-input v-model="q" placeholder="过滤需求编号或标题" clearable style="width:220px">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-checkbox v-model="onlyUncovered">只看未覆盖</el-checkbox>
        </div>
      </div>
      <el-table :data="rows" size="default" row-key="requirement.id">
        <el-table-column label="需求" width="330">
          <template #default="s">
            <router-link :to="`/requirement/${s.row.requirement.id}`" class="reqlink">
              <span class="mono rcode">{{ s.row.requirement.code }}</span>{{ s.row.requirement.title }}
            </router-link>
          </template>
        </el-table-column>
        <el-table-column label="版本" width="78"><template #default="s"><span class="chip">v{{ s.row.requirement.version }}</span></template></el-table-column>
        <el-table-column prop="testcase_count" label="用例" width="78" align="center" />
        <el-table-column prop="defect_count" label="BUG" width="78" align="center" />
        <el-table-column label="覆盖" width="100" align="center">
          <template #default="s"><el-tag size="small" :type="s.row.covered ? 'success' : 'danger'">{{ s.row.covered ? '已覆盖' : '未覆盖' }}</el-tag></template>
        </el-table-column>
        <el-table-column label="关联用例" min-width="320">
          <template #default="s">
            <router-link v-for="c in s.row.testcases" :key="c.id" :to="`/testcase/${c.id}`" class="chip" style="margin-right:5px">{{ c.code }}</router-link>
            <span v-if="!s.row.testcases.length" class="dim">—</span>
          </template>
        </el-table-column>
        <el-table-column label="关联 BUG" min-width="150">
          <template #default="s">
            <router-link v-for="d in s.row.defects" :key="d.id" :to="`/defect/${d.id}`" class="chip bug" style="margin-right:5px">{{ d.code }}</router-link>
            <span v-if="!s.row.defects.length" class="dim">—</span>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!rows.length" class="empty">
        <div class="art"><el-icon :size="22"><Share /></el-icon></div>
        <div class="t">{{ onlyUncovered || q ? '没有符合条件的需求' : '还没有需求' }}</div>
        <div class="d">{{ onlyUncovered || q ? '清空过滤条件再看看。' : '先导入需求，矩阵会自动按需求聚合。' }}</div>
      </div>
      <div v-if="data.orphan_defects?.length" class="callout warn" style="margin-top:14px">
        <el-icon class="ico"><WarningFilled /></el-icon>
        <div>孤儿 BUG（未关联需求）：<router-link v-for="d in data.orphan_defects" :key="d.id" :to="`/defect/${d.id}`" style="margin-right:8px">{{ d.code }}</router-link></div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import { api, exportTraceability } from '../api'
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
