<template>
  <div>
    <PageHeader crumb="准备资产 · 测试计划" title="测试计划"
      sub="把用例装进计划，一键批量执行；失败自动建 BUG 并挂到需求上。想让它按时自己跑，就在右侧配定时回归。">
      <span class="chip"><el-icon><Tickets /></el-icon>已选用例 {{ selected.length }} / {{ cases.length }}</span>
    </PageHeader>

    <div class="cols">
      <div class="panel">
        <div class="panel-head">
          <div class="left"><span class="step-badge">1</span><span class="panel-title">选择用例</span></div>
          <span class="section-sub">勾选要纳入计划的用例</span>
        </div>
        <div class="pick-tools">
          <el-input v-model="q" placeholder="按编号或标题过滤" clearable>
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-button size="small" @click="selectAll">全选</el-button>
          <el-button size="small" @click="selected = []">清空</el-button>
        </div>
        <div class="caselist">
          <div v-for="c in filteredCases" :key="c.id" class="caseitem" :class="{ on: selected.includes(c.id) }" @click="toggle(c.id)">
            <el-checkbox :model-value="selected.includes(c.id)" @click.stop @change="toggle(c.id)" />
            <span class="ccode mono">{{ c.code }}</span>
            <span class="ctitle">{{ c.title }}</span>
            <span class="cver">v{{ c.current_version }}</span>
          </div>
          <div v-if="!filteredCases.length" class="empty" style="padding:24px">
            <div class="t">{{ cases.length ? '没有匹配的用例' : '这个项目还没有用例' }}</div>
            <div class="d">{{ cases.length ? '换个关键词试试。' : '先到工作台新建用例，或由需求智能生成。' }}</div>
          </div>
        </div>
        <div class="create-row">
          <el-input v-model="name" placeholder="计划名，如：冒烟计划" @keyup.enter="create" />
          <el-button type="primary" :disabled="!selected.length" @click="create">创建计划</el-button>
        </div>
        <p class="panel-note" style="margin-top:8px">创建后计划会出现在右侧下拉里，并自动选中。</p>
      </div>

      <div class="side">
        <div class="panel">
          <div class="panel-head"><div class="left"><span class="step-badge">2</span><span class="panel-title">执行计划</span></div></div>
          <el-form label-position="top">
            <el-form-item label="计划">
              <el-select v-model="planId" placeholder="选择已创建的计划" style="width:100%" filterable>
                <el-option v-for="pl in plansList" :key="pl.id" :label="pl.name + '（' + (pl.snapshot?.cases?.length || 0) + ' 个用例）'" :value="String(pl.id)" />
              </el-select>
            </el-form-item>
            <el-form-item label="被测地址">
              <el-input v-model="baseUrl" placeholder="http://127.0.0.1:9000" />
            </el-form-item>
            <el-form-item label="兼容矩阵（可选）">
              <div class="matrix">
                <div class="mrow">
                  <span class="mkey">引擎</span>
                  <el-checkbox-group v-model="matrixBrowsers">
                    <el-checkbox value="chromium">Chromium</el-checkbox>
                    <el-checkbox value="firefox">Firefox</el-checkbox>
                    <el-checkbox value="webkit">WebKit</el-checkbox>
                  </el-checkbox-group>
                </div>
                <div class="mrow">
                  <span class="mkey">视口</span>
                  <el-checkbox-group v-model="matrixDevices">
                    <el-checkbox value="iPhone 14">iPhone 14</el-checkbox>
                    <el-checkbox value="Pixel 7">Pixel 7</el-checkbox>
                    <el-checkbox value="iPad Pro 11">iPad Pro 11</el-checkbox>
                  </el-checkbox-group>
                </div>
              </div>
              <p class="panel-note" style="margin-top:6px">勾选后 TS 用例会在每个引擎 / 视口下各跑一遍；不勾选只跑默认 Chromium。引擎指内核，不等同品牌浏览器。</p>
            </el-form-item>
            <el-button type="success" size="large" style="width:100%" :loading="running" :disabled="!planId" @click="run">
              {{ running ? '执行中…' : '批量执行' }}
            </el-button>
            <div v-if="runErr" class="callout danger" style="margin-top:12px">{{ runErr }}</div>
          </el-form>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div class="left"><span class="step-badge">3</span><span class="panel-title">定时回归</span></div>
            <el-tag v-if="schedStatus" size="small" :type="schedStatus.running ? 'success' : 'warning'">
              {{ schedStatus.running ? '调度器运行中' : '调度器未运行' }}
            </el-tag>
          </div>
          <div v-if="schedStatus && !schedStatus.running" class="callout warn" style="margin-bottom:12px">
            <el-icon class="ico"><WarningFilled /></el-icon>
            <span>{{ schedStatus.message }}<template v-if="schedStatus.overdue">（有 {{ schedStatus.overdue }} 个计划已到期）</template></span>
          </div>
          <el-form label-position="top">
            <el-form-item label="计划">
              <el-select v-model="sched.planId" placeholder="选择计划" style="width:100%" @change="fillSched">
                <el-option v-for="pl in plansList" :key="pl.id" :label="pl.name" :value="pl.id" />
              </el-select>
            </el-form-item>
            <div class="schedrow">
              <el-switch v-model="sched.enabled" />
              <span class="schedlabel">{{ sched.enabled ? '已启用定时回归' : '未启用' }}</span>
            </div>
            <el-form-item label="方式" style="margin-top:12px">
              <el-radio-group v-model="sched.type" size="small">
                <el-radio-button value="daily">每天定时</el-radio-button>
                <el-radio-button value="interval">按间隔</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item v-if="sched.type === 'daily'" label="时间" style="margin-top:12px">
              <el-input v-model="sched.time" placeholder="02:00" style="width:130px" />
            </el-form-item>
            <el-form-item v-else label="间隔" style="margin-top:12px">
              <el-input-number v-model="sched.interval" :min="1" :max="168" /> <span class="dim" style="margin-left:6px">小时</span>
            </el-form-item>
            <el-form-item label="被测地址"><el-input v-model="sched.baseUrl" placeholder="http://127.0.0.1:9000" /></el-form-item>
            <el-button type="primary" style="width:100%" :disabled="!sched.planId" @click="saveSchedule">保存调度</el-button>
            <div class="schedule-info" v-if="sched.next">
              <div><span class="dim">下次运行</span><b>{{ sched.next }}</b></div>
              <div><span class="dim">上次运行</span><b>{{ sched.last || '暂无' }}</b></div>
            </div>
            <p class="panel-note" style="margin-top:8px">调度靠 start-scheduler.sh 每分钟检查到期计划，需在 platform 目录另开终端运行。</p>
            <div v-if="sMsg" class="callout" :class="sErr ? 'danger' : 'plain'" style="margin-top:8px">{{ sMsg }}</div>
          </el-form>
        </div>
      </div>
    </div>

    <div class="panel" v-if="summary" style="margin-top:18px">
      <div class="panel-head">
        <div class="left"><span class="panel-title">本次执行结果</span></div>
        <span class="section-sub">共 {{ summary.total }} · 通过 {{ summary.passed }} · 失败 {{ summary.failed }} · 跳过 {{ summary.skipped }}</span>
      </div>
      <div class="sumstrip">
        <div class="sbox ok"><b>{{ summary.passed }}</b><span>通过</span></div>
        <div class="sbox bad"><b>{{ summary.failed }}</b><span>失败</span></div>
        <div class="sbox mute"><b>{{ summary.skipped }}</b><span>跳过</span></div>
      </div>
      <el-table :data="summary.details" size="small">
        <el-table-column label="用例" width="120"><template #default="s"><span class="mono">{{ s.row.code }}</span></template></el-table-column>
        <el-table-column label="结果" width="150">
          <template #default="s">
            <el-tag size="small" :type="s.row.status === 'passed' ? 'success' : s.row.status === 'failed' ? 'danger' : 'info'">{{ statusLabel(s.row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="分引擎 / 视口" min-width="260">
          <template #default="s">
            <span v-for="(v, k) in s.row.projects || {}" :key="k" class="pchip" :class="v">
              {{ k }} {{ v === 'passed' ? '✓' : v === 'failed' ? '✗' : '—' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="BUG" min-width="160">
          <template #default="s">
            <router-link v-if="s.row.defect" :to="'/defect/' + s.row.defect.id" class="chip">{{ s.row.defect.code }}{{ s.row.defect.created ? '（新建）' : '（已存在）' }}</router-link>
            <span v-else class="dim">—</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { statusLabel } from '../status'
import PageHeader from '../components/PageHeader.vue'
import { Tickets, Search, WarningFilled } from '@element-plus/icons-vue'

const route = useRoute(); const pid = Number(route.params.projectId)
const cases = ref<any[]>([]); const selected = ref<number[]>([])
const q = ref('')
const filteredCases = computed(() => {
  const k = q.value.trim().toLowerCase()
  return k ? cases.value.filter((c) => (c.code + ' ' + c.title).toLowerCase().includes(k)) : cases.value
})
function selectAll() { selected.value = filteredCases.value.map((c) => c.id) }
function toggle(id: number) {
  selected.value = selected.value.includes(id) ? selected.value.filter((x) => x !== id) : [...selected.value, id]
}

const name = ref(''); const planId = ref(''); const baseUrl = ref('')
const summary = ref<any>(null); const running = ref(false); const runErr = ref('')
const matrixBrowsers = ref<string[]>([]); const matrixDevices = ref<string[]>([])

async function create() {
  const r = await api.createPlan(pid, { name: name.value, testcase_ids: selected.value })
  planId.value = String(r.plan_id)
  await loadPlans()
}
async function run() {
  running.value = true; runErr.value = ''
  try { summary.value = await api.runPlan(Number(planId.value), { base_url: baseUrl.value, browsers: matrixBrowsers.value, devices: matrixDevices.value }) }
  catch (e: any) { runErr.value = e.message }
  finally { running.value = false }
}

const plansList = ref<any[]>([])
const sched = ref<any>({ planId: null, enabled: false, type: 'daily', time: '02:00', interval: 24, baseUrl: '', next: '', last: '' })
const sMsg = ref(''); const sErr = ref(false)
const schedStatus = ref<any>(null)
async function loadSchedulerStatus() { try { schedStatus.value = await api.schedulerStatus() } catch { schedStatus.value = null } }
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
onMounted(async () => { const r = await api.listTestcases(pid); cases.value = r.testcases; await loadPlans(); await loadSchedulerStatus() })
</script>

<style scoped>
.cols { display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr); gap: 18px; align-items: start; }
@media (max-width: 1080px) { .cols { grid-template-columns: minmax(0, 1fr); } }
.side { display: flex; flex-direction: column; gap: 18px; }
.step-badge {
  width: 20px; height: 20px; border-radius: 50%; display: inline-grid; place-items: center;
  background: var(--brand); color: #fff; font-size: 11px; font-weight: 700; margin-right: 8px;
  box-shadow: 0 1px 2px rgba(26,115,232,.35);
}
.pick-tools { display: flex; gap: 8px; align-items: center; margin-bottom: 10px; }
.pick-tools .el-input { flex: 1; }
.caselist {
  max-height: 420px; overflow-y: auto; margin: 0 -6px; padding: 0 6px 10px;
  mask-image: linear-gradient(180deg, #000 calc(100% - 18px), transparent);
}
.caseitem {
  display: flex; align-items: center; gap: 10px; padding: 9px 10px; border-radius: 9px;
  cursor: pointer; transition: background .15s var(--ease);
}
.caseitem:hover { background: var(--surface-2); }
.caseitem.on { background: var(--brand-soft); }
.ccode { color: var(--ink-3); flex-shrink: 0; width: 104px; }
.ctitle { flex: 1; min-width: 0; font-size: 13px; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cver { font-size: 11px; color: var(--ink-3); }
.create-row { display: flex; gap: 8px; margin-top: 14px; }
.create-row .el-input { flex: 1; }
.matrix { width: 100%; background: var(--surface-2); border-radius: 11px; padding: 10px 12px; }
.mrow { display: flex; align-items: center; gap: 12px; }
.mrow + .mrow { margin-top: 8px; }
.mkey { font-size: 12px; color: var(--ink-3); width: 32px; flex-shrink: 0; }
.schedrow { display: flex; align-items: center; gap: 10px; font-size: 13px; color: var(--ink-2); }
.schedlabel { font-size: 12.5px; color: var(--ink-2); }
.schedule-info {
  display: flex; gap: 18px; margin-top: 12px; padding: 10px 12px; border-radius: 10px;
  background: var(--surface-2); font-size: 12px;
}
.schedule-info b { display: block; font-size: 12.5px; margin-top: 2px; }
.sumstrip { display: flex; gap: 10px; margin-bottom: 14px; }
.sbox { flex: 1; padding: 10px 14px; border-radius: 10px; background: var(--surface-2); }
.sbox b { font-size: 22px; font-weight: 650; font-variant-numeric: tabular-nums; }
.sbox span { font-size: 11.5px; color: var(--ink-3); margin-left: 6px; }
.sbox.ok b { color: var(--ok); }
.sbox.bad b { color: var(--danger); }
.sbox.mute b { color: var(--ink-3); }
.pchip {
  display: inline-block; font-size: 11px; padding: 1px 7px; border-radius: 5px; margin: 1px 4px 1px 0;
  background: var(--fill-2); color: var(--ink-2);
}
.pchip.passed { background: var(--ok-soft); color: var(--ok-ink); }
.pchip.failed { background: var(--danger-soft); color: var(--danger-ink); }
</style>
