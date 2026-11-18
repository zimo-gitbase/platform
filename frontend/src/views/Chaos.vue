<template>
  <div>
    <div class="page-title">🧪 故障演练</div>
    <p class="dim">按混沌工程四步环做小型故障演练：先测直连基线 → 经 Toxiproxy 代理注入网络故障 → 再测并与预期对照 → 自动删除代理恢复。目标必须在项目白名单内或为本机/内网地址；代理只监听本机高位端口，演练结束必清理。Toxiproxy 守护没运行时，平台会尝试用本机二进制自动拉起。</p>
    <el-card class="section">
      <el-form label-width="100px" style="max-width:780px">
        <el-form-item label="演练名"><el-input v-model="name" placeholder="如：订单接口 800ms 延迟演练" /></el-form-item>
        <el-form-item label="目标 URL"><el-input v-model="targetUrl" placeholder="如 http://127.0.0.1:8000/api/health/" /></el-form-item>
        <el-form-item label="故障类型">
          <el-radio-group v-model="toxicType">
            <el-radio-button value="latency">延迟注入</el-radio-button>
            <el-radio-button value="bandwidth">带宽限制</el-radio-button>
            <el-radio-button value="timeout">超时断连</el-radio-button>
            <el-radio-button value="slicer">分片延迟</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="故障参数">
          <template v-if="toxicType === 'latency'">
            <span class="dim">延迟</span><el-input-number v-model="p.latency_ms" :min="0" :max="10000" style="margin:0 8px" /><span class="dim">ms，抖动</span>
            <el-input-number v-model="p.jitter_ms" :min="0" :max="5000" style="margin:0 8px" /><span class="dim">ms</span>
          </template>
          <template v-else-if="toxicType === 'bandwidth'">
            <span class="dim">限速</span><el-input-number v-model="p.rate_kbps" :min="1" :max="102400" style="margin:0 8px" /><span class="dim">KB/s</span>
          </template>
          <template v-else-if="toxicType === 'timeout'">
            <span class="dim">连接后</span><el-input-number v-model="p.timeout_ms" :min="0" :max="60000" style="margin:0 8px" /><span class="dim">ms 断开（0 = 立即断开）</span>
          </template>
          <template v-else>
            <span class="dim">分片均值</span><el-input-number v-model="p.average_size" :min="64" :max="65536" style="margin:0 8px" /><span class="dim">字节，每片延迟</span>
            <el-input-number v-model="p.delay_ms" :min="0" :max="1000" style="margin:0 8px" /><span class="dim">ms</span>
          </template>
        </el-form-item>
        <el-form-item label="预期">
          <el-radio-group v-model="expMode">
            <el-radio value="completes">请求仍能完成</el-radio>
            <el-radio value="fails_fast">快速失败（不挂死）</el-radio>
          </el-radio-group>
          <span class="dim" style="margin-left:12px">耗时上限</span>
          <el-input-number v-model="expMaxMs" :min="0" :max="60000" style="margin-left:6px" />
          <span class="dim" style="margin-left:4px">ms（0 = 不限）</span>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="running" @click="run">开始演练</el-button>
          <span v-if="runErr" style="color:#dc2626;margin-left:10px">{{ runErr }}</span>
        </el-form-item>
      </el-form>
    </el-card>
    <el-card class="section" v-if="latest">
      <div class="page-title" style="font-size:16px">最近一次演练
        <el-tag size="small" :type="latest.status === 'passed' ? 'success' : latest.status === 'skipped' ? 'info' : 'danger'" style="margin-left:8px">{{ latest.status }}</el-tag>
      </div>
      <p class="dim">{{ latest.name }} · {{ latest.target_url }}</p>
      <el-descriptions :column="3" border size="small" style="margin-top:6px">
        <el-descriptions-item label="基线耗时">{{ latest.observed.baseline_ms ?? '—' }} ms（{{ latest.observed.baseline_status ?? '错误' }}）</el-descriptions-item>
        <el-descriptions-item label="故障下耗时">{{ latest.observed.fault_ms ?? '—' }} ms（{{ latest.observed.fault_status ?? '错误' }}）</el-descriptions-item>
        <el-descriptions-item label="代理已清理">{{ latest.observed.cleaned ? '是' : '—' }}</el-descriptions-item>
      </el-descriptions>
      <p class="dim" v-if="latest.observed.fault_error" style="margin-top:6px">故障下错误：{{ latest.observed.fault_error }}</p>
      <p style="margin-top:6px">{{ latest.note }}</p>
    </el-card>
    <el-card class="section" v-if="runs.length">
      <div class="page-title" style="font-size:16px">历史演练</div>
      <el-table :data="runs" size="small">
        <el-table-column prop="created_at" label="时间" width="170"><template #default="s">{{ fmtTime(s.row.created_at) }}</template></el-table-column>
        <el-table-column prop="name" label="演练" min-width="160" />
        <el-table-column label="故障" width="110"><template #default="s">{{ toxicLabel(s.row.toxic_type) }}</template></el-table-column>
        <el-table-column prop="target_url" label="目标" min-width="200" />
        <el-table-column label="基线 → 故障" width="160"><template #default="s">{{ s.row.observed.baseline_ms ?? '—' }}ms → {{ s.row.observed.fault_ms ?? '—' }}ms</template></el-table-column>
        <el-table-column label="结果" width="100"><template #default="s"><el-tag size="small" :type="s.row.status === 'passed' ? 'success' : s.row.status === 'skipped' ? 'info' : 'danger'">{{ s.row.status }}</el-tag></template></el-table-column>
      </el-table>
    </el-card>
  </div>
</template>
<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { fmtTime } from '../status'

const pid = Number(useRoute().params.projectId)
const name = ref(''); const targetUrl = ref(''); const toxicType = ref('latency')
const p = reactive<any>({ latency_ms: 800, jitter_ms: 0, rate_kbps: 64, timeout_ms: 0, average_size: 512, size_variation: 256, delay_ms: 50 })
const expMode = ref('completes'); const expMaxMs = ref(0)
const running = ref(false); const runErr = ref(''); const runs = ref<any[]>([]); const latest = ref<any>(null)

function toxicLabel(t: string) { return ({ latency: '延迟', bandwidth: '限速', timeout: '断连', slicer: '分片' } as any)[t] || t }
async function load() { const r = await api.listChaosRuns(pid); runs.value = r.runs; if (r.runs.length) latest.value = r.runs[0] }
async function run() {
  running.value = true; runErr.value = ''
  try {
    const expectation: any = { mode: expMode.value }
    if (expMaxMs.value > 0) expectation.max_ms = expMaxMs.value
    latest.value = await api.createChaosRun(pid, { name: name.value, target_url: targetUrl.value, toxic_type: toxicType.value, params: { ...p }, expectation })
    await load()
  } catch (e: any) { runErr.value = e.message } finally { running.value = false }
}
onMounted(load)
</script>
