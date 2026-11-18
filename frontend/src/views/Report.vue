<template>
  <div v-if="r">
    <PageHeader crumb="PLATFORM · REPORT" :title="'测试报告 · ' + r.project.key + ' ' + r.project.name" sub="数据来自真实执行记录聚合，每条结果都带冻结的需求版本快照。" />
    <el-row :gutter="12">
      <el-col :span="6"><el-card>需求总数<h1>{{ r.counts.requirements }}</h1></el-card></el-col>
      <el-col :span="6"><el-card>用例总数<h1>{{ r.counts.testcases }}</h1></el-card></el-col>
      <el-col :span="6"><el-card>执行总数<h1>{{ r.counts.executions }}</h1></el-card></el-col>
      <el-col :span="6"><el-card>BUG 总数<h1>{{ r.counts.defects }}</h1></el-card></el-col>
    </el-row>
    <el-card style="margin-top:16px">
      <h3>执行结果</h3>
      <p>通过 <el-tag size="small" type="success">{{ r.executions.passed }}</el-tag>
         失败 <el-tag size="small" type="danger">{{ r.executions.failed }}</el-tag>
         通过率 {{ Math.round(r.executions.pass_rate * 100) }}%</p>
      <el-progress :percentage="Math.round(r.executions.pass_rate * 100)" :stroke-width="8" :show-text="false" color="#188038" style="max-width:520px" />
      <h3>需求覆盖率</h3>
      <p>{{ r.coverage.covered }}/{{ r.coverage.requirements }}（{{ Math.round(r.coverage.rate * 100) }}%）</p>
      <el-progress :percentage="Math.round(r.coverage.rate * 100)" :stroke-width="8" :show-text="false" color="#1a73e8" style="max-width:520px" />
      <h3>缺陷分布</h3>
      <p><el-tag v-for="(n, s) in r.defects_by_status" :key="s" size="small" :type="statusType(String(s))" style="margin-right:8px">{{ statusLabel(String(s)) }} · {{ n }}</el-tag>
         <span v-if="!Object.keys(r.defects_by_status).length" style="color:#80868b">暂无缺陷</span></p>
      <p v-if="r.orphan_defects.length">孤儿 BUG（未关联需求）：{{ r.orphan_defects.map((d:any)=>d.code).join('、') }}</p>
    </el-card>
    <el-card style="margin-top:16px" v-if="r.flaky_cases && r.flaky_cases.length">
      <h3>🎲 Flaky 用例（结果翻转，已隔离）</h3>
      <p style="color:#80868b;font-size:12.5px">同一用例在相同用例/代码版本下既通过又失败过，说明用例本身不稳定。这类用例仍照常执行、结果照实记录，但失败不再自动建 BUG，也不会被改判为通过；请优先排查用例的等待、数据与环境依赖。</p>
      <el-table :data="r.flaky_cases" size="small">
        <el-table-column label="用例" min-width="200"><template #default="s">{{ s.row.code }} {{ s.row.title }}</template></el-table-column>
        <el-table-column label="通过" width="80"><template #default="s">{{ s.row.passed }}</template></el-table-column>
        <el-table-column label="失败" width="80"><template #default="s">{{ s.row.failed }}</template></el-table-column>
        <el-table-column label="翻转率" width="90"><template #default="s">{{ Math.round(s.row.flip_rate * 100) }}%</template></el-table-column>
      </el-table>
    </el-card>
    <el-card style="margin-top:16px">
      <h3>最近执行结果</h3>
      <el-table :data="r.recent_results" size="small">
        <el-table-column label="用例" min-width="200"><template #default="s">{{ s.row.testcase_code }} {{ s.row.testcase_title }}</template></el-table-column>
        <el-table-column label="用例版本" width="90"><template #default="s">v{{ s.row.testcase_version }}</template></el-table-column>
        <el-table-column label="代码版本" width="90"><template #default="s">v{{ s.row.code_version }}</template></el-table-column>
        <el-table-column label="结果" width="90"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
        <el-table-column label="关联需求（快照）" min-width="140"><template #default="s">{{ s.row.requirement_refs.map((q:any)=>q.code + ' v' + q.version).join('、') }}</template></el-table-column>
        <el-table-column label="时间" width="170"><template #default="s">{{ fmtTime(s.row.created_at) }}</template></el-table-column>
      </el-table>
    </el-card>
    <el-card style="margin-top:16px" v-if="r.trends">
      <h3>近 14 天趋势</h3>
      <div class="trendwrap">
        <div v-for="d in r.trends.days" :key="d.date" class="trendcol"
             :title="d.date + '：执行 ' + d.total + '，通过 ' + d.passed + '，失败 ' + d.failed + '，新建 BUG ' + d.defects_created">
          <div class="trendnum">{{ d.total || '' }}</div>
          <div class="trendbarbox"><div class="trendbar" :style="{ height: ((d.pass_rate ?? 0) * 100) + '%' }"></div></div>
          <div class="trendlabel">{{ d.date.slice(5) }}</div>
          <div class="trendrate">{{ d.pass_rate === null ? '—' : Math.round(d.pass_rate * 100) + '%' }}</div>
        </div>
      </div>
      <p style="color:#80868b;font-size:12.5px">柱高是当天通过率，柱顶数字是当天执行总数；期间共执行 {{ r.trends.days.reduce((a: number, d: any) => a + d.total, 0) }} 次，新建 BUG {{ r.trends.days.reduce((a: number, d: any) => a + d.defects_created, 0) }} 个。</p>
    </el-card>
  </div>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { statusType, statusLabel, fmtTime } from '../status'
import PageHeader from '../components/PageHeader.vue'
const r = ref<any>(null); const route = useRoute()
onMounted(async () => { r.value = await api.report(Number(route.params.projectId)) })
</script>
<style scoped>
.trendwrap { display: flex; gap: 6px; align-items: flex-end; margin-top: 10px; }
.trendcol { flex: 1; text-align: center; min-width: 0; }
.trendbarbox { height: 110px; display: flex; align-items: flex-end; background: #f8f9fa; border-radius: 8px; overflow: hidden; }
.trendbar { width: 100%; background: #1a73e8; border-radius: 8px 8px 0 0; min-height: 2px; transition: height .3s; }
.trendnum { font-size: 12px; color: #3c4043; height: 16px; }
.trendlabel { font-size: 11px; color: #80868b; margin-top: 4px; }
.trendrate { font-size: 11px; color: #188038; }
</style>
