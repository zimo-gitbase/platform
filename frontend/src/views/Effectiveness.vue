<template>
  <div>
    <PageHeader title="效果基准" crumb="质量结论 · 效果基准" :back="`/report/${pid}`">
      <el-button :loading="busy" @click="load"><el-icon><Refresh /></el-icon>重新评估</el-button>
    </PageHeader>

    <div v-if="d" class="panel">
      <div class="sum">
        <div class="sc"><b>{{ d.summary.total }}</b><span>历史缺陷</span></div>
        <div class="sc"><b>{{ d.summary.link_rate }}%</b><span>关联召回</span></div>
        <div class="sc"><b>{{ d.summary.assertion_rate }}%</b><span>断言召回</span></div>
        <div class="sc"><b class="hi">{{ d.summary.proxy_recall }}%</b><span>代理召回</span></div>
        <div class="sc"><b>{{ d.gap_total }}</b><span>缺口</span></div>
      </div>

      <div class="hintbox def">
        <div class="sb-h">口径（不冒充故障注入）</div>
        <p>{{ d.definition }}</p>
      </div>

      <div class="sb-h" style="margin-top:18px">按来源分组</div>
      <el-table :data="d.groups" size="small">
        <el-table-column prop="group" label="来源" min-width="120" />
        <el-table-column prop="total" label="缺陷" width="80" />
        <el-table-column prop="with_case" label="挂用例" width="90" />
        <el-table-column prop="assertion_backed" label="有断言" width="90" />
        <el-table-column prop="executed" label="执行过" width="90" />
        <el-table-column label="代理召回" width="105">
          <template #default="s">{{ s.row.proxy_recall }}%</template>
        </el-table-column>
      </el-table>

      <div class="sb-h" style="margin-top:18px">缺口样本（缺用例或断言，优先补）</div>
      <el-table :data="d.gaps" size="small" height="320">
        <el-table-column prop="code" label="编号" width="100" />
        <el-table-column prop="severity" label="级别" width="90" />
        <el-table-column prop="group" label="来源" width="110" />
        <el-table-column prop="title" label="缺陷" min-width="300" show-overflow-tooltip />
        <el-table-column label="状态" width="160">
          <template #default="s">
            <el-tag v-if="!s.row.with_case" size="small" type="danger" effect="light">无用例</el-tag>
            <el-tag v-else size="small" type="warning" effect="light">缺断言</el-tag>
          </template>
        </el-table-column>
      </el-table>
      <p class="dim" style="margin-top:10px;font-size:11.5px">
        缺口只列前 30 条；完整明细可通过接口 /api/projects/{{ pid }}/effectiveness 获取。
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import PageHeader from '../components/PageHeader.vue'
import { Refresh } from '@element-plus/icons-vue'

const route = useRoute()
const pid = computed(() => Number(route.params.projectId))
const d = ref<any>(null)
const busy = ref(false)
async function load() {
  busy.value = true
  try { d.value = await api.effectiveness(pid.value) } finally { busy.value = false }
}
onMounted(load)
</script>

<style scoped>
.sum { display: flex; gap: 30px; align-items: flex-end; padding-bottom: 14px; border-bottom: 1px solid var(--line-soft); flex-wrap: wrap; }
.sc { display: flex; flex-direction: column; gap: 2px; }
.sc b { font-size: 26px; letter-spacing: -.02em; }
.sc b.hi { color: var(--brand-ink); }
.sc span { font-size: 11.5px; color: var(--ink-3); }
.def { margin-top: 14px; }
.def p { margin: 4px 0 0; font-size: 12.5px; color: var(--ink-2); line-height: 1.7; }
</style>
