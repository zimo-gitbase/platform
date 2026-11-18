<template>
  <div>
    <PageHeader crumb="PLATFORM · PLANS" title="测试计划" sub="勾选要纳入计划的用例，创建后可一键批量执行；失败自动建 BUG 并关联需求。" />
    <el-row :gutter="16">
      <el-col :span="13">
        <el-card>
          <div class="page-title" style="font-size:16px">选择用例</div>
          <el-checkbox-group v-model="selected" style="margin-top:10px">
            <div v-for="c in cases" :key="c.id" style="margin:6px 0">
              <el-checkbox :value="c.id">{{ c.code }} · {{ c.title }}（v{{ c.version }}）</el-checkbox>
            </div>
          </el-checkbox-group>
          <el-form :inline="true" style="margin-top:14px">
            <el-form-item label="计划名"><el-input v-model="name" placeholder="如：冒烟计划" /></el-form-item>
            <el-button type="primary" @click="create" :disabled="!selected.length">创建计划</el-button>
          </el-form>
        </el-card>
      </el-col>
      <el-col :span="11">
        <el-card>
          <div class="page-title" style="font-size:16px">执行计划</div>
          <el-form style="margin-top:10px">
            <el-form-item label="计划 ID"><el-input v-model="planId" placeholder="创建后自动填入，也可手填" /></el-form-item>
            <el-form-item label="被测地址"><el-input v-model="baseUrl" placeholder="http://127.0.0.1:9000" /></el-form-item>
            <el-form-item label="兼容矩阵">
              <el-checkbox-group v-model="matrixBrowsers">
                <el-checkbox value="chromium">Chromium</el-checkbox>
                <el-checkbox value="firefox">Firefox</el-checkbox>
                <el-checkbox value="webkit">WebKit</el-checkbox>
              </el-checkbox-group>
              <el-checkbox-group v-model="matrixDevices">
                <el-checkbox value="iPhone 14">iPhone 14</el-checkbox>
                <el-checkbox value="Pixel 7">Pixel 7</el-checkbox>
                <el-checkbox value="iPad Pro 11">iPad Pro 11</el-checkbox>
              </el-checkbox-group>
              <p class="dim" style="margin:2px 0 0">勾选后 TS 用例会在每个引擎/设备视口下各跑一遍（Playwright projects）；不勾选只跑默认 Chromium。注意：这里的引擎是 Chromium/Firefox/WebKit 内核，不等同于品牌浏览器。</p>
            </el-form-item>
            <el-button type="success" @click="run" :disabled="!planId">批量执行</el-button>
          </el-form>
          <div v-if="summary" style="margin-top:14px">
            <p>共 {{ summary.total }} · 通过 <el-tag size="small" type="success">{{ summary.passed }}</el-tag>
               失败 <el-tag size="small" type="danger">{{ summary.failed }}</el-tag>
               跳过 <el-tag size="small" type="info">{{ summary.skipped }}</el-tag></p>
            <table class="plain">
              <tr><th>用例</th><th>结果</th><th>BUG</th></tr>
              <tr v-for="d in summary.details" :key="d.code">
                <td>{{ d.code }}</td>
                <td><el-tag size="small" :type="d.status === 'passed' ? 'success' : d.status === 'failed' ? 'danger' : 'info'">{{ d.status }}</el-tag>
                  <span v-if="d.projects" class="dim" style="margin-left:6px">{{ Object.entries(d.projects).map(([k, v]) => k + ':' + (v === 'passed' ? '✓' : v === 'failed' ? '✗' : '—')).join(' ') }}</span></td>
                <td>{{ d.defect ? d.defect.code + (d.defect.created ? '（新建）' : '（已存在）') : '' }}</td>
              </tr>
            </table>
          </div>
        </el-card>
        <el-card style="margin-top:16px">
          <div class="page-title" style="font-size:16px">定时回归</div>
          <el-form label-width="76px" style="margin-top:10px">
            <el-form-item label="计划">
              <el-select v-model="sched.planId" placeholder="选择计划" style="width:100%" @change="fillSched">
                <el-option v-for="pl in plansList" :key="pl.id" :label="pl.name" :value="pl.id" />
              </el-select>
            </el-form-item>
            <el-form-item label="启用"><el-switch v-model="sched.enabled" /></el-form-item>
            <el-form-item label="方式">
              <el-radio-group v-model="sched.type">
                <el-radio value="daily">每天定时</el-radio>
                <el-radio value="interval">按间隔</el-radio>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="时间" v-if="sched.type === 'daily'"><el-input v-model="sched.time" placeholder="02:00" style="width:120px" /></el-form-item>
            <el-form-item label="间隔" v-else><el-input-number v-model="sched.interval" :min="1" :max="168" /> 小时</el-form-item>
            <el-form-item label="被测地址"><el-input v-model="sched.baseUrl" placeholder="http://127.0.0.1:9000" /></el-form-item>
            <el-button type="primary" @click="saveSchedule" :disabled="!sched.planId">保存调度</el-button>
            <p class="dim" v-if="sched.next">下次运行：{{ sched.next }} · 上次：{{ sched.last || '暂无' }}</p>
            <p class="dim">调度靠 start-scheduler.sh 每分钟检查到期计划，需在 platform 目录另开终端运行。</p>
            <div v-if="sMsg" :class="{ err: sErr }">{{ sMsg }}</div>
          </el-form>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import PageHeader from '../components/PageHeader.vue'
const route = useRoute(); const pid = Number(route.params.projectId)
const cases = ref<any[]>([]); const selected = ref<number[]>([])
const name = ref(''); const planId = ref(''); const baseUrl = ref('')
const summary = ref<any>(null)
async function create() { const r = await api.createPlan(pid, { name: name.value, testcase_ids: selected.value }); planId.value = String(r.plan_id) }
const matrixBrowsers = ref<string[]>([]); const matrixDevices = ref<string[]>([])
async function run() { summary.value = await api.runPlan(Number(planId.value), { base_url: baseUrl.value, browsers: matrixBrowsers.value, devices: matrixDevices.value }) }
const plansList = ref<any[]>([])
const sched = ref<any>({ planId: null, enabled: false, type: 'daily', time: '02:00', interval: 24, baseUrl: '', next: '', last: '' })
const sMsg = ref(''); const sErr = ref(false)
async function loadPlans() { const r = await api.listPlans(pid); plansList.value = r.plans }
function fillSched() {
  const pl = plansList.value.find((x: any) => x.id === sched.value.planId)
  if (!pl) return
  sched.value.enabled = pl.schedule_enabled; sched.value.type = pl.schedule_type
  sched.value.time = pl.schedule_time; sched.value.interval = pl.interval_hours
  sched.value.baseUrl = pl.schedule_base_url || ''; sched.value.next = pl.next_run_at || ''; sched.value.last = pl.last_run_at || ''
}
async function saveSchedule() {
  try {
    const r = await api.setPlanSchedule(sched.value.planId, {
      enabled: sched.value.enabled, type: sched.value.type, time: sched.value.time,
      interval_hours: sched.value.interval, base_url: sched.value.baseUrl })
    sched.value.next = r.next_run_at || ''; sErr.value = false
    sMsg.value = sched.value.enabled ? '调度已保存，下次运行 ' + (r.next_run_at || '') : '调度已停用'
    await loadPlans()
  } catch (e: any) { sErr.value = true; sMsg.value = e.message }
}
onMounted(async () => { const r = await api.listTestcases(pid); cases.value = r.testcases; await loadPlans() })
</script>
