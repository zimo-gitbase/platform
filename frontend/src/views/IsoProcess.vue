<template>
  <div>
    <PageHeader title="ISO 过程" crumb="质量结论 · ISO 过程" :back="`/report/${pid}`">
      <el-button :loading="busy" @click="load"><el-icon><Refresh /></el-icon>刷新</el-button>
      <el-button type="primary" :disabled="!plan" @click="download"><el-icon><Download /></el-icon>下载测试计划</el-button>
    </PageHeader>

    <div v-if="plan" class="panel">
      <div class="sb-h">测试计划（{{ plan.standard }}）</div>
      <div class="sum">
        <div class="sc"><b>{{ plan.scope.requirements }}</b><span>需求</span></div>
        <div class="sc"><b>{{ plan.scope.testcases }}</b><span>用例</span></div>
        <div class="sc"><b>{{ plan.scope.executions }}</b><span>执行</span></div>
        <div class="sc"><b>{{ plan.scope.platforms.join(' / ') || '—' }}</b><span>平台</span></div>
      </div>

      <div class="sb-h" style="margin-top:18px">测试级别</div>
      <el-table :data="plan.levels" size="small">
        <el-table-column prop="level" label="级别" width="120" />
        <el-table-column label="覆盖" width="110">
          <template #default="s">
            <el-tag size="small" :type="s.row.covered ? 'success' : 'danger'" effect="light">
              {{ s.row.covered ? '已覆盖' : '缺口' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="evidence" label="依据" min-width="320" show-overflow-tooltip />
      </el-table>

      <div class="grid2">
        <div>
          <div class="sb-h" style="margin-top:18px">入口准则</div>
          <ul class="crit"><li v-for="x in plan.entry_criteria" :key="x">{{ x }}</li></ul>
        </div>
        <div>
          <div class="sb-h" style="margin-top:18px">出口准则</div>
          <ul class="crit"><li v-for="x in plan.exit_criteria" :key="x">{{ x }}</li></ul>
        </div>
      </div>

      <div class="sb-h" style="margin-top:18px">风险（前 8）</div>
      <div v-if="plan.risks.length" class="risklist">
        <div v-for="r in plan.risks" :key="r.requirement" class="riskrow">
          <b>{{ r.requirement }}</b><span class="dim">{{ r.score }}</span>
          <span class="dim">{{ (r.reasons || []).join('；') }}</span>
        </div>
      </div>
      <p v-else class="dim">暂无风险排序数据。</p>
    </div>

    <div v-if="audit" class="panel" style="margin-top:16px">
      <div class="sb-h">过程审计（支持 {{ audit.summary.supported }} / 部分 {{ audit.summary.partial }} / 缺口 {{ audit.summary.missing }}）</div>
      <el-table :data="audit.rows" size="small">
        <el-table-column prop="clause" label="过程" width="170" />
        <el-table-column prop="item" label="条款" width="170" />
        <el-table-column label="状态" width="90">
          <template #default="s">
            <el-tag size="small" :type="tag(s.row.status)" effect="light">{{ label(s.row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="evidence" label="证据 / 缺口" min-width="340" show-overflow-tooltip />
      </el-table>
      <p class="dim" style="margin-top:8px;font-size:11.5px">{{ audit.note }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import PageHeader from '../components/PageHeader.vue'
import { Refresh, Download } from '@element-plus/icons-vue'

const route = useRoute()
const pid = computed(() => Number(route.params.projectId))
const plan = ref<any>(null)
const audit = ref<any>(null)
const busy = ref(false)
function tag(s: string) { return s === 'supported' ? 'success' : s === 'partial' ? 'warning' : 'danger' }
function label(s: string) { return ({ supported: '支持', partial: '部分', missing: '缺口' } as any)[s] || s }
async function load() {
  busy.value = true
  try { plan.value = await api.testPlan(pid.value); audit.value = await api.processAudit(pid.value) }
  finally { busy.value = false }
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
.sum { display: flex; gap: 30px; padding-bottom: 12px; border-bottom: 1px solid var(--line-soft); flex-wrap: wrap; }
.sc { display: flex; flex-direction: column; gap: 2px; }
.sc b { font-size: 24px; } .sc span { font-size: 11.5px; color: var(--ink-3); }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }
.crit { margin: 0; padding-left: 18px; font-size: 12.5px; color: var(--ink-2); line-height: 1.9; }
.riskrow { display: flex; gap: 12px; font-size: 12.5px; padding: 4px 0; border-bottom: 1px dashed var(--line-soft); }
@media (max-width: 900px) { .grid2 { grid-template-columns: 1fr; } }
</style>
