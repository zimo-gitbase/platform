<template>
  <div>
    <PageHeader crumb="测试管理" title="测试管理" sub="集中管理当前项目的需求、测试用例与缺陷资产，点击条目直达详情与版本历史">
      <el-button @click="loadAll" :loading="loading">刷新</el-button>
      <el-button type="primary" @click="router.push(`/plans/${projectId}`)">前往测试计划</el-button>
    </PageHeader>

    <div class="card tm-card">
      <div class="tm-bar">
        <el-tabs v-model="activeTab" class="tm-tabs">
          <el-tab-pane :label="`需求管理 (${requirements.length})`" name="requirements" />
          <el-tab-pane :label="`测试用例 (${testcases.length})`" name="testcases" />
          <el-tab-pane :label="`缺陷管理 (${defects.length})`" name="defects" />
        </el-tabs>
        <el-input
          v-model="keyword"
          placeholder="搜索编号或标题..."
          clearable
          style="width: 240px;"
          size="small"
        />
      </div>

      <!-- 需求列表 -->
      <el-table v-if="activeTab === 'requirements'" :data="filteredRequirements" v-loading="loading" stripe>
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
            <el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100" align="right">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="router.push(`/requirement/${row.id}`)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <!-- 测试用例列表 -->
      <el-table v-else-if="activeTab === 'testcases'" :data="filteredTestcases" v-loading="loading" stripe>
        <el-table-column prop="code" label="编号" width="120">
          <template #default="{ row }">
            <el-link type="primary" @click="router.push(`/testcase/${row.id}`)">{{ row.code }}</el-link>
          </template>
        </el-table-column>
        <el-table-column prop="title" label="用例标题" min-width="260" show-overflow-tooltip />
        <el-table-column prop="kind" label="类型" width="90">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ row.kind }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="priority" label="优先级" width="80" />
        <el-table-column prop="origin" label="来源" width="90" />
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'active' ? 'success' : 'warning'">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100" align="right">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="router.push(`/testcase/${row.id}`)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>

      <!-- 缺陷列表 -->
      <el-table v-else :data="filteredDefects" v-loading="loading" stripe>
        <el-table-column prop="code" label="编号" width="120">
          <template #default="{ row }">
            <el-link type="danger" @click="router.push(`/defect/${row.id}`)">{{ row.code }}</el-link>
          </template>
        </el-table-column>
        <el-table-column prop="title" label="缺陷标题" min-width="260" show-overflow-tooltip />
        <el-table-column prop="severity" label="严重度" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="['blocker', 'critical'].includes(row.severity) ? 'danger' : 'warning'">
              {{ row.severity }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="source" label="来源" width="100" />
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'closed' ? 'info' : 'danger'">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100" align="right">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="router.push(`/defect/${row.id}`)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '../components/PageHeader.vue'
import { api } from '../api'
import { usePlatformStore } from '../store'

const route = useRoute()
const router = useRouter()
const store = usePlatformStore()

const projectId = computed(() => Number(route.params.projectId) || store.currentId || 1)
const activeTab = ref<'requirements' | 'testcases' | 'defects'>('requirements')
const keyword = ref('')
const loading = ref(false)
const requirements = ref<any[]>([])
const testcases = ref<any[]>([])
const defects = ref<any[]>([])

const matchKw = (row: any) => {
  const q = keyword.value.trim().toLowerCase()
  if (!q) return true
  return String(row.code || '').toLowerCase().includes(q) || String(row.title || '').toLowerCase().includes(q)
}

const filteredRequirements = computed(() => requirements.value.filter(matchKw))
const filteredTestcases = computed(() => testcases.value.filter(matchKw))
const filteredDefects = computed(() => defects.value.filter(matchKw))

async function loadAll() {
  if (!projectId.value) return
  loading.value = true
  try {
    const [r, t, d] = await Promise.all([
      api.requirements(projectId.value).catch(() => ({ requirements: [] })),
      api.testcases(projectId.value).catch(() => ({ testcases: [] })),
      api.defects(projectId.value).catch(() => ({ defects: [] })),
    ])
    requirements.value = Array.isArray(r?.requirements) ? r.requirements : []
    testcases.value = Array.isArray(t?.testcases) ? t.testcases : []
    defects.value = Array.isArray(d?.defects) ? d.defects : []
  } finally {
    loading.value = false
  }
}

watch(projectId, () => loadAll())
onMounted(() => loadAll())
</script>

<style scoped>
.tm-card { padding: 18px 20px; }
.tm-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.tm-tabs { flex: 1; }
.tm-tabs :deep(.el-tabs__header) { margin-bottom: 0; }
</style>
