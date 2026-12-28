<template>
  <div>
    <PageHeader :crumb="t('plans.crumb')" :title="t('plans.title')"
      :sub="t('plans.sub')">
      <span class="chip"><el-icon><Tickets /></el-icon>{{ t('plans.selectedChip', { a: selected.length, b: cases.length }) }}</span>
    </PageHeader>

    <div class="cols">
      <div class="panel">
        <div class="panel-head">
          <div class="left"><span class="step-badge">1</span><span class="panel-title">{{ t('plans.pickTitle') }}</span></div>
          <span class="section-sub">{{ t('plans.pickHint') }}</span>
        </div>
        <div class="pick-tools">
          <el-input v-model="q" :placeholder="t('plans.filterPh')" clearable>
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-button size="small" @click="selectAll">{{ t('plans.btnSelectAll') }}</el-button>
          <el-button size="small" @click="selected = []">{{ t('plans.btnClear') }}</el-button>
        </div>
        <div class="caselist">
          <div v-for="c in filteredCases" :key="c.id" class="caseitem" :class="{ on: selected.includes(c.id) }" @click="toggle(c.id)">
            <el-checkbox :model-value="selected.includes(c.id)" @click.stop @change="toggle(c.id)" />
            <EntityRef type="testcase" :id="c.id" :code="c.code" compact />
            <span class="ctitle">{{ c.title }}</span>
            <span class="cver">v{{ c.current_version }}</span>
          </div>
          <div v-if="!filteredCases.length" class="empty" style="padding:24px">
            <div class="t">{{ cases.length ? t('plans.emptyNoMatch') : t('plans.emptyNoCases') }}</div>
            <div class="d">{{ cases.length ? t('plans.emptyNoMatchHint') : t('plans.emptyNoCasesHint') }}</div>
          </div>
        </div>
        <div class="create-row">
          <el-input v-model="name" :placeholder="t('plans.namePh')" @keyup.enter="create" />
          <el-button type="primary" :disabled="!selected.length" @click="create">{{ t('plans.btnCreate') }}</el-button>
        </div>
        <div class="callout danger" role="alert" v-if="createErr">{{ createErr }}</div>
        <p class="panel-note" style="margin-top:8px">{{ t('plans.createNote') }}</p>
      </div>

      <div class="side">
        <div class="panel">
          <div class="panel-head"><div class="left"><span class="step-badge">2</span><span class="panel-title">{{ t('plans.runTitle') }}</span></div></div>
          <el-form label-position="top">
            <el-form-item :label="t('plans.lblPlan')">
              <el-select v-model="planId" :placeholder="t('plans.planSelectPh')" style="width:100%" filterable>
                <el-option v-for="pl in plansList" :key="pl.id" :label="t('plans.planOption', { name: pl.name, n: pl.snapshot?.cases?.length || 0 })" :value="String(pl.id)" />
              </el-select>
            </el-form-item>
            <el-form-item v-if="pathId" label="路径重放版本">
              <PathBuild v-model="pathBuild"/>
              <router-link :to="{path:'/flow-lab/'+pid,query:{study:pathId}}">查看状态地图</router-link>
            </el-form-item>
            <el-form-item v-else-if="studyId" label="隔离订单版本">
              <OrderBuild v-model="orderBuild" />
              <router-link :to="{path:'/flow-lab/'+pid,query:{study:studyId}}">查看复核记录 · 按本页选择的版本正式执行</router-link>
            </el-form-item>
            <el-form-item v-else :label="t('plans.lblBaseUrl')">
              <el-input v-model="baseUrl" placeholder="http://127.0.0.1:9000" />
            </el-form-item>
            <el-form-item v-if="!studyId && !pathId" :label="t('plans.lblMatrix')">
              <div class="matrix">
                <div class="mrow">
                  <span class="mkey">{{ t('plans.mkeyBrowser') }}</span>
                  <el-checkbox-group v-model="matrixBrowsers">
                    <el-checkbox value="chromium">Chromium</el-checkbox>
                    <el-checkbox value="firefox">Firefox</el-checkbox>
                    <el-checkbox value="webkit">WebKit</el-checkbox>
                  </el-checkbox-group>
                </div>
                <div class="mrow">
                  <span class="mkey">{{ t('plans.mkeyViewport') }}</span>
                  <el-checkbox-group v-model="matrixDevices">
                    <el-checkbox value="iPhone 14">iPhone 14</el-checkbox>
                    <el-checkbox value="Pixel 7">Pixel 7</el-checkbox>
                    <el-checkbox value="iPad Pro 11">iPad Pro 11</el-checkbox>
                  </el-checkbox-group>
                </div>
              </div>
              <p class="panel-note" style="margin-top:6px">{{ t('plans.matrixNote') }}</p>
            </el-form-item>
            <el-button type="success" size="large" style="width:100%" :loading="running" :disabled="!planId" @click="run">
              {{ running ? t('plans.btnRunning') : t('plans.btnRun') }}
            </el-button>
            <div v-if="runErr" class="callout danger" style="margin-top:12px">{{ runErr }}</div>
          </el-form>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div class="left"><span class="step-badge">3</span><span class="panel-title">{{ t('plans.schedTitle') }}</span></div>
            <div class="row" style="gap:6px">
              <span v-if="schedStatus?.leader?.holder" class="chip" title="当前分布式调度锁持有实例">
                Leader: {{ schedStatus.leader.holder }}
              </span>
              <el-tag v-if="schedStatus?.missed_run_count" size="small" type="danger">
                漏跑告警 {{ schedStatus.missed_run_count }}
              </el-tag>
              <el-tag v-if="schedStatus" size="small" :type="schedStatus.running ? 'success' : 'warning'">
                {{ schedStatus.running ? t('plans.schedRunning') : t('plans.schedStopped') }}
              </el-tag>
            </div>
          </div>
          <div v-if="schedStatus && !schedStatus.running" class="callout warn" style="margin-bottom:12px">
            <el-icon class="ico"><WarningFilled /></el-icon>
            <span>{{ schedStatus.message }}<template v-if="schedStatus.overdue">{{ t('plans.schedOverdue', { n: schedStatus.overdue }) }}</template></span>
          </div>
          <el-form label-position="top">
            <el-form-item :label="t('plans.lblPlan')">
              <el-select v-model="sched.planId" :placeholder="t('plans.schedPlanPh')" style="width:100%" @change="fillSched">
                <el-option v-for="pl in plansList" :key="pl.id" :label="pl.name" :value="pl.id" />
              </el-select>
            </el-form-item>
            <div class="schedrow">
              <el-switch v-model="sched.enabled" />
              <span class="schedlabel">{{ sched.enabled ? t('plans.schedEnabled') : t('plans.schedDisabled') }}</span>
            </div>
            <el-form-item :label="t('plans.lblType')" style="margin-top:12px">
              <el-radio-group v-model="sched.type" size="small">
                <el-radio-button value="daily">{{ t('plans.optDaily') }}</el-radio-button>
                <el-radio-button value="interval">{{ t('plans.optInterval') }}</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item v-if="sched.type === 'daily'" :label="t('plans.lblTime')" style="margin-top:12px">
              <el-input v-model="sched.time" placeholder="02:00" style="width:130px" />
            </el-form-item>
            <el-form-item v-else :label="t('plans.lblInterval')" style="margin-top:12px">
              <el-input-number v-model="sched.interval" :min="1" :max="168" /> <span class="dim" style="margin-left:6px">{{ t('plans.unitHour') }}</span>
            </el-form-item>
            <el-form-item v-if="pathSchedule" label="路径重放版本"><PathBuild v-model="sched.baseUrl" /></el-form-item>
            <el-form-item v-else-if="isolatedSchedule" label="隔离订单版本"><OrderBuild v-model="sched.baseUrl" /></el-form-item>
            <el-form-item v-else :label="t('plans.lblBaseUrl')"><el-input v-model="sched.baseUrl" placeholder="http://127.0.0.1:9000" /></el-form-item>
            <el-button type="primary" style="width:100%" :disabled="!sched.planId" @click="saveSchedule">{{ t('plans.btnSaveSched') }}</el-button>
            <div class="schedule-info" v-if="sched.next">
              <div><span class="dim">{{ t('plans.nextRun') }}</span><b>{{ sched.next }}</b></div>
              <div><span class="dim">{{ t('plans.lastRun') }}</span><b>{{ sched.last || t('plans.none') }}</b></div>
            </div>
            <p class="panel-note" style="margin-top:8px">{{ t('plans.schedNote') }}</p>
            <div v-if="sMsg" class="callout" :class="sErr ? 'danger' : 'plain'" style="margin-top:8px">{{ sMsg }}</div>
          </el-form>
        </div>
      </div>
    </div>

    <div class="panel" v-if="summary" style="margin-top:18px">
      <div class="panel-head">
        <div class="left"><span class="panel-title">{{ t('plans.summaryTitle') }}</span></div>
        <span class="section-sub">{{ t('plans.summarySub', { total: summary.total, passed: summary.passed, failed: summary.failed, skipped: summary.skipped }) }}</span>
      </div>
      <div class="sumstrip">
        <div class="sbox ok"><b>{{ summary.passed }}</b><span>{{ t('plans.statPassed') }}</span></div>
        <div class="sbox bad"><b>{{ summary.failed }}</b><span>{{ t('plans.statFailed') }}</span></div>
        <div class="sbox mute"><b>{{ summary.skipped }}</b><span>{{ t('plans.statSkipped') }}</span></div>
      </div>
      <el-table :data="summary.details" size="small">
        <el-table-column :label="t('plans.colCase')" width="150">
          <template #default="s">
            <EntityRef type="testcase" :id="s.row.testcase_id" :code="s.row.code" compact />
          </template>
        </el-table-column>
        <el-table-column :label="t('plans.colResult')" width="150">
          <template #default="s">
            <el-tag size="small" :type="s.row.status === 'passed' ? 'success' : s.row.status === 'failed' ? 'danger' : 'info'">{{ statusLabel(s.row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('plans.colProjects')" min-width="260">
          <template #default="s">
            <button v-if="ticketRow(s.row)" type="button" class="inspect" :aria-pressed="ticketResult===s.row" @click="inspectTicket(s.row)">
              查看跨模块检查点{{ s.row.flow.differences?.length?' · 第 '+s.row.flow.differences[0].step+' 步偏差':'' }} →
            </button>
            <FlowEvidence v-else-if="s.row.flow" :cell="s.row.flow" />
            <span v-if="s.row.reason">{{ s.row.reason }}</span>
            <span v-for="(v, k) in s.row.projects || {}" :key="k" class="pchip" :class="v">
              {{ k }} {{ v === 'passed' ? '✓' : v === 'failed' ? '✗' : '—' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column :label="t('plans.colBug')" min-width="180">
          <template #default="s">
            <EntityRef
              v-if="s.row.defect"
              type="defect"
              :id="s.row.defect.id"
              :code="s.row.defect.code + (s.row.defect.created ? t('plans.defectNew') : t('plans.defectExisting'))"
              compact
            />
            <span v-else class="dim">—</span>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="ticketResult" class="ticket-result">
        <h3 tabindex="-1" ref="ticketHeading">正式重放证据 · {{ ticketResult.code }}</h3>
        <FlowEvidence :cell="ticketResult.flow" />
        <EntityRef v-if="ticketResult.defect" type="defect" :id="ticketResult.defect.id" :code="ticketResult.defect.code" compact />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import OrderBuild from '../components/OrderBuild.vue'
import PathBuild from '../components/PathBuild.vue'
import FlowEvidence from '../components/FlowEvidence.vue'
import { computed, nextTick, ref, onMounted, watch } from 'vue'
import {hasTickets} from '../components/ticketEvidence.js'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { statusLabel } from '../status'
import PageHeader from '../components/PageHeader.vue'
import EntityRef from '../components/EntityRef.vue'
import { t } from '../i18n'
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
const ticketHeading=ref<HTMLElement>()
const ticketCode=ref('')
const ticketRow=(r:any)=>!!r?.flow && hasTickets(r.flow.adapter,r.flow.steps)
const ticketResult=computed(()=>{
  const rows=(summary.value?.details || []).filter(ticketRow)
  return rows.find((r:any)=>r.code===ticketCode.value) || rows.find((r:any)=>r.status==='failed') || rows[0]
})
watch(summary,()=>{ticketCode.value=''})
async function inspectTicket(row:any){
  ticketCode.value=row.code
  await nextTick()
  ticketHeading.value?.focus()
}
const matrixBrowsers = ref<string[]>([]); const matrixDevices = ref<string[]>([])

const createErr = ref('')
async function create() {
  createErr.value = ''
  try {
    const r = await api.createPlan(pid, { name: name.value, testcase_ids: selected.value })
    await loadPlans()
    planId.value = String(r.plan_id)
    summary.value = null
    runErr.value = ''
    pathBuild.value = 'lab://observed'
  } catch (e:any) { createErr.value = e.message }
}
async function run() {
  running.value = true; runErr.value = ''; summary.value = null
  try { summary.value = await api.runPlan(Number(planId.value), pathId.value ? {base_url:pathBuild.value} : studyId.value ? {base_url:orderBuild.value} : { base_url: baseUrl.value, browsers: matrixBrowsers.value, devices: matrixDevices.value }) }
  catch (e: any) { runErr.value = e.message }
  finally { running.value = false }
}

const plansList = ref<any[]>([])
const studyId = computed(() => plansList.value.find(p=>String(p.id)===planId.value)?.snapshot?.flow_study)
const orderBuild = ref('order://reference')
const pathBuild = ref('lab://observed')
const pathId = computed(()=>plansList.value.find(p=>String(p.id)===planId.value)?.snapshot?.journey)
const pathSchedule = computed(()=>plansList.value.find(p=>p.id===sched.value.planId)?.snapshot?.journey)
const isolatedSchedule = computed(() => plansList.value.find(p => p.id === sched.value.planId)?.snapshot?.flow_study)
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
  sched.value.baseUrl = pl.schedule_base_url || (pathSchedule.value?'lab://observed':isolatedSchedule.value?'order://reference':'')
  sched.value.next = pl.next_run_at || ''; sched.value.last = pl.last_run_at || ''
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
onMounted(async () => { const r = await api.listTestcases(pid); cases.value = r.testcases; await loadPlans(); if (plansList.value.some(p => String(p.id) === route.query.plan)) planId.value = String(route.query.plan); await loadSchedulerStatus() })
</script>

<style scoped>
.ticket-result {margin-top:18px;border-top:1px solid var(--line);padding-top:14px}
.ticket-result h3 {font-size:15px;margin:0 0 8px}
.inspect {font:inherit;border:1px solid var(--line);border-radius:5px;padding:3px 7px;color:var(--brand-ink);background:var(--brand-soft);cursor:pointer}

.cols { display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr); gap: 18px; align-items: start; }
.side { display: flex; flex-direction: column; gap: 18px; }
.step-badge {
  width: 20px; height: 20px; border-radius: 50%; display: inline-grid; place-items: center;
  background: var(--brand); color: #fff; font-size: 11px; font-weight: 700; margin-right: 8px;
  box-shadow: 0 1px 2px rgba(16,185,129,.35);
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
