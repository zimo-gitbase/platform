<template>
  <div>
    <PageHeader title="测试管理" sub="集中管理当前项目的需求、测试用例与缺陷资产；每个标签都有独立地址，可直达、收藏和分享。">
      <el-button :loading="loading" @click="loadAll"><el-icon><Refresh /></el-icon>刷新</el-button>
      <el-button type="primary" @click="router.push(contextAction.to)">
        <el-icon><ArrowRight /></el-icon>{{ contextAction.label }}
      </el-button>
    </PageHeader>

    <el-alert v-if="loadError" class="tm-alert" type="error" :closable="false" show-icon :title="loadError" />

    <div class="card tm-card">
      <div class="tm-bar">
        <el-tabs v-model="activeTab" class="tm-tabs">
          <el-tab-pane :label="`需求管理 (${requirements.length})`" name="requirements" />
          <el-tab-pane :label="`测试用例 (${testcases.length})`" name="testcases" />
          <el-tab-pane :label="`缺陷管理 (${defects.length})`" name="defects" />
        </el-tabs>
        <el-input
          v-model="keyword"
          :placeholder="searchPlaceholder"
          clearable
          style="width: 260px;"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
      </div>

      <div class="tm-meta">
        <span class="tm-count">
          共 <b>{{ currentFilteredTotal }}</b> 条
          <span v-if="keyword.trim()" class="dim">（筛选前 {{ currentRawTotal }} 条）</span>
        </span>
        <span v-if="activeTab === 'defects'" class="tm-open">未关闭 <b>{{ openDefects }}</b></span>
        <span class="tm-spacer"></span>
        <span class="tm-hint">每个标签都是独立页面，可直接刷新或分享链接</span>
      </div>

      <ReverseRequirements v-if="activeTab === 'requirements'" :project-id="projectId" @done="loadAll" />

      <!-- 需求列表 -->
      <el-table v-if="activeTab === 'requirements'" :data="paged" v-loading="loading" stripe>
        <template #empty><TableEmpty :sub="emptySub" /></template>
        <el-table-column prop="code" label="编号" width="120">
          <template #default="{ row }">
            <el-link type="primary" @click="router.push(`/requirement/${row.id}`)">{{ row.code }}</el-link>
          </template>
        </el-table-column>
        <el-table-column prop="title" label="需求标题" min-width="260" show-overflow-tooltip />
        <el-table-column prop="current_version" label="版本" width="80">
          <template #default="{ row }">v{{ row.current_version || 1 }}</template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'">{{ reqStatus(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100" align="right">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="router.push(`/requirement/${row.id}`)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <!-- 测试用例列表 -->
      <el-table v-else-if="activeTab === 'testcases'" :data="paged" v-loading="loading" stripe>
        <template #empty><TableEmpty :sub="emptySub" /></template>
        <el-table-column prop="code" label="编号" width="120">
          <template #default="{ row }">
            <el-link type="primary" @click="router.push(`/testcase/${row.id}`)">{{ row.code }}</el-link>
          </template>
        </el-table-column>
        <el-table-column prop="title" label="用例标题" min-width="260" show-overflow-tooltip />
        <el-table-column prop="kind" label="类型" width="90">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ kindLabel(row.kind) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="priority" label="优先级" width="80" />
        <el-table-column prop="origin" label="来源" width="90" />
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'active' ? 'success' : 'warning'">{{ caseStatus(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100" align="right">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="router.push(`/testcase/${row.id}`)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <!-- 缺陷列表 -->
      <el-table v-else :data="paged" v-loading="loading" stripe>
        <template #empty><TableEmpty :sub="emptySub" /></template>
        <el-table-column prop="code" label="编号" width="120">
          <template #default="{ row }">
            <el-link type="danger" @click="router.push(`/defect/${row.id}`)">{{ row.code }}</el-link>
          </template>
        </el-table-column>
        <el-table-column prop="title" label="缺陷标题" min-width="260" show-overflow-tooltip />
        <el-table-column prop="severity" label="严重度" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="severityType(row.severity)">{{ severityLabel(row.severity) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="source" label="来源" width="100" />
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="defectStatusType(row.status)">{{ defectStatus(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100" align="right">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="router.push(`/defect/${row.id}`)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="currentFilteredTotal > pageSize" class="tm-foot">
        <span class="dim">第 {{ pageStart }}–{{ pageEnd }} 条，共 {{ currentFilteredTotal }} 条</span>
        <el-pagination
          v-model:current-page="page"
          :page-size="pageSize"
          :pager-count="5"
          layout="prev, pager, next"
          :total="currentFilteredTotal"
          background
        />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '../components/PageHeader.vue'
import TableEmpty from '../components/TableEmpty.vue'
import ReverseRequirements from '../components/ReverseRequirements.vue'
import { Search, Refresh, ArrowRight } from '@element-plus/icons-vue'
import { api } from '../api'
import { usePlatformStore } from '../store'

const route = useRoute()
const router = useRouter()
const store = usePlatformStore()

const projectId = computed(() => Number(route.params.projectId) || store.currentId || 1)
const emptySub = '执行全流程测试或新建测试计划后，需求、用例与缺陷会自动沉淀到这里。'
const keyword = ref('')
const loading = ref(false)
const loadError = ref('')
const requirements = ref<any[]>([])
const testcases = ref<any[]>([])
const defects = ref<any[]>([])

type TabKey = 'requirements' | 'testcases' | 'defects'
const TABS: TabKey[] = ['requirements', 'testcases', 'defects']

// Tab 由路由驱动：/test-mgmt/:projectId/:tab，可直达、可后退
const activeTab = computed<TabKey>({
  get() {
    const raw = String(route.params.tab || '')
    return (TABS as string[]).includes(raw) ? (raw as TabKey) : 'requirements'
  },
  set(tab) {
    if (route.params.tab === tab) return
    router.push(`/test-mgmt/${projectId.value}/${tab}`)
  },
})

const searchPlaceholder = computed(() => {
  if (activeTab.value === 'testcases') return '搜索用例编号或标题…'
  if (activeTab.value === 'defects') return '搜索缺陷编号或标题…'
  return '搜索需求编号或标题…'
})

const contextAction = computed(() => {
  if (activeTab.value === 'testcases') return { label: '测试计划', to: `/plans/${projectId.value}` }
  if (activeTab.value === 'defects') return { label: '测试报告', to: `/report/${projectId.value}` }
  return { label: '追溯矩阵', to: `/matrix/${projectId.value}` }
})

const matchKw = (row: any) => {
  const q = keyword.value.trim().toLowerCase()
  if (!q) return true
  return String(row.code || '').toLowerCase().includes(q) || String(row.title || '').toLowerCase().includes(q)
}

const filteredRequirements = computed(() => requirements.value.filter(matchKw))
const filteredTestcases = computed(() => testcases.value.filter(matchKw))
const filteredDefects = computed(() => defects.value.filter(matchKw))

const currentFiltered = computed<any[]>(() => {
  if (activeTab.value === 'testcases') return filteredTestcases.value
  if (activeTab.value === 'defects') return filteredDefects.value
  return filteredRequirements.value
})
const currentRawTotal = computed(() => {
  if (activeTab.value === 'testcases') return testcases.value.length
  if (activeTab.value === 'defects') return defects.value.length
  return requirements.value.length
})
const currentFilteredTotal = computed(() => currentFiltered.value.length)
const openDefects = computed(() => defects.value.filter((d) => d.status !== 'closed').length)

const pageSize = 20
const page = ref(1)
const paged = computed(() => currentFiltered.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const pageStart = computed(() => (currentFilteredTotal.value ? (page.value - 1) * pageSize + 1 : 0))
const pageEnd = computed(() => Math.min(page.value * pageSize, currentFilteredTotal.value))

const reqStatus = (s: string) => (s === 'active' ? '启用' : '归档')
const caseStatus = (s: string) => (s === 'active' ? '启用' : '停用')
const kindLabel = (s: string) => ({ api: '接口', ui: 'UI', app: 'App' } as any)[s] || s || '—'
const defectStatus = (s: string) =>
  ({
    new: '新建', open: '待处理', triaged: '已分诊', in_progress: '处理中',
    fixed: '已修复', verified: '已验证', closed: '已关闭', rejected: '已驳回',
  } as any)[s] || s || '待处理'
const defectStatusType = (s: string) => {
  if (s === 'fixed') return 'success'
  if (s === 'closed' || s === 'verified' || s === 'rejected') return 'info'
  if (s === 'triaged') return 'warning'
  return 'danger'
}
const severityLabel = (s: string) =>
  ({ blocker: '阻断', critical: '严重', major: '一般', minor: '轻微' } as any)[s] || s || '—'
const severityType = (s: string) => (['blocker', 'critical'].includes(s) ? 'danger' : 'warning')

async function fetchAll(pid: number, kind: 'testcases' | 'defects') {
  const rows: any[] = []
  let offset = 0
  const fn = kind === 'testcases' ? api.listTestcases : api.listDefects
  for (let guard = 0; guard < 50; guard++) {
    const res: any = await fn(pid, { limit: 200, offset })
    rows.push(...(res[kind] || []))
    if (!res.has_more) break
    offset += 200
  }
  return rows
}

async function loadAll() {
  const pid = projectId.value
  if (!pid) return
  loading.value = true
  loadError.value = ''
  try {
    const [rq, tc, df] = await Promise.all([
      api.listRequirements(pid),
      fetchAll(pid, 'testcases'),
      fetchAll(pid, 'defects'),
    ])
    if (pid !== projectId.value) return
    requirements.value = Array.isArray(rq?.requirements) ? rq.requirements : []
    testcases.value = tc
    defects.value = df
    page.value = 1
  } catch (e: any) {
    loadError.value = '数据加载失败：' + (e?.message || e)
  } finally {
    if (pid === projectId.value) loading.value = false
  }
}

function normalizeTab() {
  const raw = String(route.params.tab || '')
  if (!(TABS as string[]).includes(raw)) {
    router.replace(`/test-mgmt/${projectId.value}/requirements`)
  }
}

watch(projectId, () => { normalizeTab(); loadAll() })
watch(() => route.params.tab, normalizeTab)
watch([activeTab, keyword], () => { page.value = 1 })
onMounted(() => { normalizeTab(); loadAll() })
</script>

<style scoped>
.tm-alert { margin-bottom: 14px; border-radius: 11px; }
.tm-card { padding: 16px 20px 18px; }
.tm-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.tm-tabs { flex: 1; min-width: 0; }
.tm-tabs :deep(.el-tabs__header) { margin-bottom: 0; }
.tm-meta {
  display: flex; align-items: center; gap: 10px;
  padding: 10px 0 12px; margin-bottom: 2px;
  border-bottom: 1px solid var(--line-soft);
  font-size: 12px; color: var(--ink-3);
}
.tm-count b { color: var(--ink); font-variant-numeric: tabular-nums; }
.tm-open { padding-left: 10px; border-left: 1px solid var(--line-soft); }
.tm-open b { color: var(--danger); font-variant-numeric: tabular-nums; }
.tm-spacer { flex: 1; }
.tm-hint { color: var(--ink-3); }
.tm-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding-top: 14px; font-size: 12px;
}
@media (max-width: 760px) {
  .tm-bar { flex-wrap: wrap; }
  .tm-bar .el-input { width: 100% !important; }
  .tm-foot { flex-direction: column; align-items: flex-start; }
}
</style>
