<template>
  <div>
    <div class="page-title">⚡ 性能检查</div>
    <p class="dim">两种检查：<b>k6 接口压测</b>（协议级，阈值判定 p95 与错误率）；<b>Lighthouse 前端预算</b>（性能分与关键指标采样）。目标必须在项目白名单内（allowed_hosts 或本机/内网地址）；并发上限 200 VU、时长上限 300 秒；阈值未达标会自动建性能缺陷（去重）。与被测系统同机运行时，结果只作回归趋势参考。</p>
    <el-card class="section">
      <el-form label-width="110px" style="max-width:760px">
        <el-form-item label="检查类型">
          <el-radio-group v-model="kind">
            <el-radio-button value="k6">k6 接口压测</el-radio-button>
            <el-radio-button value="lighthouse">Lighthouse 前端预算</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="目标 URL">
          <el-input v-model="targetUrl" placeholder="如 http://127.0.0.1:8000/api/health/ 或页面地址" />
        </el-form-item>
        <template v-if="kind === 'k6'">
          <el-form-item label="方法">
            <el-select v-model="method" style="width:140px"><el-option label="GET" value="GET" /><el-option label="POST" value="POST" /></el-select>
          </el-form-item>
          <el-form-item label="并发 VU">
            <el-input-number v-model="vus" :min="1" :max="200" />
            <span class="dim" style="margin-left:10px">时长（秒）</span>
            <el-input-number v-model="durationS" :min="5" :max="300" style="margin-left:8px" />
          </el-form-item>
          <el-form-item label="阈值">
            <span class="dim">p95 不超过</span>
            <el-input-number v-model="p95Ms" :min="1" style="margin:0 8px" />
            <span class="dim">ms；错误率不超过</span>
            <el-input-number v-model="errPct" :min="0" :max="100" :step="0.5" style="margin:0 8px" />
            <span class="dim">%</span>
          </el-form-item>
        </template>
        <el-form-item v-else label="性能分预算">
          <el-input-number v-model="minScore" :min="0" :max="100" />
          <span class="dim" style="margin-left:8px">分（0-100，低于即未达标）</span>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="running" @click="run">开始检查</el-button>
          <span v-if="running" class="dim" style="margin-left:10px">执行中，压测按设定时长运行，请稍候…</span>
        </el-form-item>
      </el-form>
    </el-card>
    <el-card class="section" v-if="latest">
      <div class="page-title" style="font-size:16px">最近一次结果
        <el-tag size="small" :type="statusType(latest.status)" style="margin-left:8px">{{ statusLabel(latest.status) }}</el-tag>
        <router-link v-if="latest.defect" :to="'/defect/' + latest.defect.id" style="margin-left:10px;font-size:13px">已建缺陷 {{ latest.defect.code }}</router-link>
      </div>
      <p class="dim">{{ latest.target_url }}</p>
      <div v-for="b in latest.breaches" :key="b" style="color:#d93025">⛔ {{ b }}</div>
      <el-descriptions :column="4" border size="small" style="margin-top:8px" v-if="Object.keys(latest.metrics).length">
        <el-descriptions-item v-for="(v, k) in latest.metrics" :key="k" :label="metricLabel(String(k))">{{ v }}</el-descriptions-item>
      </el-descriptions>
      <p class="dim" v-if="latest.note" style="margin-top:8px">{{ latest.note }}</p>
    </el-card>
    <el-card class="section" v-if="runs.length">
      <div class="page-title" style="font-size:16px">历史记录</div>
      <el-table :data="runs" size="small">
        <el-table-column prop="created_at" label="时间" width="170"><template #default="s">{{ fmtTime(s.row.created_at) }}</template></el-table-column>
        <el-table-column label="类型" width="110"><template #default="s">{{ s.row.kind === 'k6' ? 'k6 压测' : 'Lighthouse' }}</template></el-table-column>
        <el-table-column prop="target_url" label="目标" min-width="220" />
        <el-table-column label="结果" width="90"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
        <el-table-column label="关键指标" min-width="220"><template #default="s">{{ brief(s.row) }}</template></el-table-column>
        <el-table-column label="缺陷" width="100"><template #default="s"><router-link v-if="s.row.defect" :to="'/defect/' + s.row.defect.id">{{ s.row.defect.code }}</router-link></template></el-table-column>
      </el-table>
    </el-card>
  </div>
</template>
<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { fmtTime, statusLabel, statusType } from '../status'

const pid = Number(useRoute().params.projectId)
const kind = ref('k6'); const targetUrl = ref(''); const method = ref('GET')
const vus = ref(10); const durationS = ref(30); const p95Ms = ref(500); const errPct = ref(1)
const minScore = ref(90)
const running = ref(false); const runs = ref<any[]>([]); const latest = ref<any>(null)

function metricLabel(k: string) {
  return ({ p95_ms: 'p95(ms)', avg_ms: '平均(ms)', max_ms: '最大(ms)', error_rate: '错误率', requests: '请求数',
            vus: 'VU', duration_s: '时长(s)', performance_score: '性能分', lcp_ms: 'LCP(ms)', cls: 'CLS',
            tbt_ms: 'TBT(ms)', interactive_ms: '可交互(ms)' } as any)[k] || k
}
function brief(r: any) {
  const m = r.metrics || {}
  if (r.kind === 'k6') return m.p95_ms !== undefined ? `p95 ${m.p95_ms}ms · 错误率 ${((m.error_rate ?? 0) * 100).toFixed(2)}% · ${m.requests ?? 0} 请求` : (r.note || '')
  return m.performance_score !== undefined ? `性能分 ${m.performance_score} · LCP ${m.lcp_ms ?? '—'}ms · CLS ${m.cls ?? '—'}` : (r.note || '')
}
async function load() { const r = await api.listPerfRuns(pid); runs.value = r.runs; if (r.runs.length) latest.value = r.runs[0] }
async function run() {
  running.value = true
  try {
    const body: any = { kind: kind.value, target_url: targetUrl.value }
    if (kind.value === 'k6') Object.assign(body, { method: method.value, vus: vus.value, duration_s: durationS.value, p95_ms: p95Ms.value, error_rate_max: errPct.value / 100 })
    else body.min_score = minScore.value
    latest.value = await api.createPerfRun(pid, body)
    await load()
  } finally { running.value = false }
}
onMounted(load)
</script>
