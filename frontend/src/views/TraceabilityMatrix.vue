<template>
  <div>
    <PageHeader crumb="PLATFORM · TRACEABILITY" title="追溯矩阵" sub="每条需求覆盖了哪些用例、产生了哪些 BUG，一屏看清。点编号进详情。">
      <el-button @click="$router.push('/report/' + route.params.projectId)"><el-icon><DataAnalysis /></el-icon>测试报告</el-button>
    </PageHeader>
    <el-card>
      <div class="covhead">
        <span class="covlabel">需求覆盖率</span>
        <span class="covnum">{{ data.coverage?.covered }}/{{ data.coverage?.requirements }} · {{ percent }}%</span>
      </div>
      <el-progress :percentage="percent" :stroke-width="10" color="#188038" />
      <el-table :data="data.rows" size="default" style="margin-top:16px">
        <el-table-column label="需求" min-width="230">
          <template #default="s"><router-link :to="`/requirement/${s.row.requirement.id}`">{{ s.row.requirement.code }} {{ s.row.requirement.title }}</router-link></template>
        </el-table-column>
        <el-table-column label="版本" width="75"><template #default="s">v{{ s.row.requirement.version }}</template></el-table-column>
        <el-table-column prop="testcase_count" label="用例数" width="80" align="center" />
        <el-table-column prop="defect_count" label="BUG数" width="80" align="center" />
        <el-table-column label="覆盖" width="95" align="center">
          <template #default="s"><el-tag size="small" :type="s.row.covered ? 'success' : 'danger'">{{ s.row.covered ? '已覆盖' : '未覆盖' }}</el-tag></template>
        </el-table-column>
        <el-table-column label="关联用例" min-width="160">
          <template #default="s"><span v-for="c in s.row.testcases" :key="c.id" class="chip"><router-link :to="`/testcase/${c.id}`">{{ c.code }}</router-link></span><span v-if="!s.row.testcases.length" class="dim">—</span></template>
        </el-table-column>
        <el-table-column label="关联 BUG" min-width="140">
          <template #default="s"><span v-for="d in s.row.defects" :key="d.id" class="chip"><router-link :to="`/defect/${d.id}`">{{ d.code }}</router-link></span><span v-if="!s.row.defects.length" class="dim">—</span></template>
        </el-table-column>
      </el-table>
      <el-alert v-if="data.orphan_defects?.length" type="warning" :closable="false" style="margin-top:14px"
        :title="'孤儿 BUG（未关联需求）：' + data.orphan_defects.map((d:any)=>d.code).join('、')" />
    </el-card>
  </div>
</template>
<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import PageHeader from '../components/PageHeader.vue'
const data = ref<any>({ rows: [] }); const route = useRoute()
const percent = computed(() => data.value.coverage ? Math.round(data.value.coverage.rate * 100) : 0)
onMounted(async () => { data.value = await api.matrix(Number(route.params.projectId)) })
</script>
<style scoped>
.covhead { display: flex; justify-content: space-between; align-items: baseline; }
.covlabel { font-size: 15px; font-weight: 500; }
.covnum { color: #5f6368; font-size: 13.5px; }
.chip { display: inline-block; background: #f1f3f4; border-radius: 999px; padding: 1px 9px; margin: 0 5px 4px 0; font-size: 12.5px; }
.dim { color: #9aa0a6; }
</style>
