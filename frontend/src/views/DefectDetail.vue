<template>
  <div v-if="d">
    <PageHeader :title="d.code + ' · ' + d.title" :crumb="t('defect.crumb')" back="/">
      <el-tag size="large" :type="statusType(d.status)">{{ statusLabel(d.status) }}</el-tag>
      <el-tag size="large" type="danger">{{ severityLabel(d.severity) }}</el-tag>
      <span class="chip">v{{ d.current_version }}</span>
      <el-button type="primary" :loading="triageBusy" @click="runTriage">
        <el-icon><MagicStick /></el-icon>{{ t('defect.triage') }}
      </el-button>
    </PageHeader>

    <div v-if="d.failures?.length" class="panel failure-evidence">
      <h3>失败执行与复现</h3>
      <details v-for="(f,i) in d.failures" :key="f.result_id" :open="i===0 && f.flow?.adapter==='walk-tickets'">
        <summary>结果 #{{ f.result_id }} · 用例 v{{ f.testcase_version }} · 代码 v{{ f.code_version ?? '—' }}</summary>
        <router-link v-if="f.replayable" :to="{ path: '/plans/' + d.project_id, query: { plan: f.plan_id } }">按原计划复跑 #{{ f.plan_id }}</router-link>
        <FlowEvidence v-if="f.flow" :cell="f.flow" />
        <pre v-else>{{ f.output }}</pre>
      </details>
    </div>
    <div class="cols">
      <div class="side">
        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">{{ t('defect.sourceReqs') }}</span><span class="section-sub">{{ t('defect.count', { n: d.requirements.length }) }}</span></div></div>
          <div v-if="d.requirements.length" class="linklist">
            <div v-for="r in d.requirements" :key="r.id" class="linkrow">
              <span class="liko"><el-icon><Document /></el-icon></span>
              <div class="limain">
                <div class="lititle"><EntityRef type="requirement" :id="r.id" :code="r.code" :title="r.title" /></div>
                <div class="lisub">{{ t('defect.reqVersionAtBug', { v: r.requirement_version }) }}</div>
              </div>
            </div>
          </div>
          <div v-else class="hintbox">{{ t('defect.orphanHint') }}</div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">{{ t('defect.triggeringCases') }}</span><span class="section-sub">{{ t('defect.count', { n: d.testcases.length }) }}</span></div></div>
          <div v-if="d.testcases.length" class="linklist">
            <div v-for="c in d.testcases" :key="c.id" class="linkrow">
              <span class="liko ok"><el-icon><Tickets /></el-icon></span>
              <div class="limain">
                <div class="lititle"><EntityRef type="testcase" :id="c.id" :code="c.code" :title="c.title" /></div>
                <div class="lisub">{{ t('defect.caseVersion', { v: c.testcase_version }) }}</div>
              </div>
            </div>
          </div>
          <div v-else class="hintbox">{{ t('defect.noTriggerCase') }}</div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">{{ t('defect.assignHead') }}</span></div></div>
          <div class="row">
            <el-input v-model="assignee" :placeholder="t('defect.assigneePh')" style="flex:1" @keyup.enter="assign" />
            <el-button type="primary" plain :loading="assignBusy" @click="assign">{{ t('defect.assign') }}</el-button>
          </div>
          <p class="panel-note" style="margin-top:8px">{{ t('defect.assignHint') }}</p>
        </div>
      </div>

      <div class="side">
        <div class="panel" v-if="triage">
          <div class="panel-head">
            <div class="left"><span class="panel-title">{{ t('defect.triage') }}</span></div>
            <el-tag size="small" :type="triage.source === 'llm' ? 'primary' : 'info'">
              {{ triage.source === 'llm' ? t('defect.sourceLlm') : t('defect.sourceRule') }}
            </el-tag>
          </div>
          <div class="triage-tags">
            <el-tag :type="triage.severity === 'critical' ? 'danger' : triage.severity === 'major' ? 'warning' : 'info'">{{ triage.severity }}</el-tag>
            <el-tag type="primary">{{ triage.priority }}</el-tag>
            <el-tag type="info">{{ triage.category }}</el-tag>
            <span v-if="triage.file_hint" class="mono dim">{{ triage.file_hint }}</span>
          </div>
          <div class="triage-block"><div class="tb-h">{{ t('defect.tbRootCause') }}</div><p>{{ triage.root_cause }}</p></div>
          <div class="triage-block" v-if="triage.impact"><div class="tb-h">{{ t('defect.tbImpact') }}</div><p>{{ triage.impact }}</p></div>
          <div class="triage-block" v-if="triage.reproduce"><div class="tb-h">{{ t('defect.tbReproduce') }}</div><pre class="tb-pre">{{ triage.reproduce }}</pre></div>
          <div class="triage-block" v-if="triage.fix_plan && triage.fix_plan.length">
            <div class="tb-h">{{ t('defect.tbFixPlan') }}</div>
            <ol class="fix-ol"><li v-for="s in triage.fix_plan" :key="s">{{ s }}</li></ol>
          </div>
          <div class="triage-block" v-if="triage.patch">
            <div class="tb-h">{{ t('defect.tbPatch') }}</div>
            <pre class="tb-pre patch">{{ triage.patch }}</pre>
          </div>
        </div>

        <div class="panel" v-if="d.fix_suggestion">
          <div class="panel-head">
            <div class="left"><span class="panel-title">{{ t('defect.fixHead') }}</span></div>
            <el-tag size="small" type="info">{{ t('defect.ruleGenerated') }}</el-tag>
          </div>
          <p class="fix-summary">{{ d.fix_suggestion.summary }}</p>

          <div class="fixblock">
            <div class="fix-h">{{ t('defect.possibleCause') }}</div>
            <ul class="fix-ul"><li v-for="c in d.fix_suggestion.possible_causes" :key="c">{{ c }}</li></ul>
          </div>
          <div class="fixblock">
            <div class="fix-h">{{ t('defect.steps') }}</div>
            <ol class="fix-ol"><li v-for="s in d.fix_suggestion.steps" :key="s">{{ s }}</li></ol>
          </div>
          <div class="fixblock">
            <div class="fix-h">{{ t('defect.regressionCases') }}</div>
            <div class="row">
              <EntityRef
                v-for="x in d.fix_suggestion.regression_testcases"
                :key="x.id"
                type="testcase"
                :id="x.id"
                :code="x.code"
                :title="x.title"
                compact
              />
            </div>
          </div>

          <div class="fixactions">
            <el-button :loading="fixBusy" @click="refreshFix"><el-icon><MagicStick /></el-icon>{{ t('defect.refreshFix') }}</el-button>
            <el-button type="primary" :loading="extBusy" @click="submitExternal">{{ t('defect.submitExternal') }}</el-button>
            <span v-if="extMsg" class="panel-note">{{ extMsg }}</span>
          </div>
        </div>
        <div class="panel" v-else>
          <div class="empty">
            <div class="art"><el-icon :size="22"><Warning /></el-icon></div>
            <div class="t">{{ t('defect.fixEmptyTitle') }}</div>
            <div class="d">{{ t('defect.fixEmptyDesc') }}</div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import FlowEvidence from '../components/FlowEvidence.vue'
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { statusType, statusLabel, severityLabel } from '../status'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import EntityRef from '../components/EntityRef.vue'
import { Document, Tickets, Right, Warning, MagicStick } from '@element-plus/icons-vue'

const d = ref<any>(null); const assignee = ref(''); const extMsg = ref(''); const route = useRoute()
const assignBusy = ref(false); const extBusy = ref(false)
const triage = ref<any>(null); const triageBusy = ref(false); const fixBusy = ref(false)
async function load() {
  d.value = await api.defect(Number(route.params.id))
  triage.value = d.value.ai_triage?.root_cause ? d.value.ai_triage : null
}
async function runTriage() {
  triageBusy.value = true
  try {
    const r = await api.aiTriage(Number(route.params.id), { refresh: true, use_llm: true })
    triage.value = r.triage
  } catch (e: any) { extMsg.value = e.message }
  finally { triageBusy.value = false }
}
async function refreshFix() {
  fixBusy.value = true
  try { await api.refreshFixSuggestion(Number(route.params.id)); await load() }
  catch (e: any) { extMsg.value = e.message }
  finally { fixBusy.value = false }
}
async function assign() {
  assignBusy.value = true
  try { await api.assignDefect(Number(route.params.id), assignee.value); await load() } finally { assignBusy.value = false }
}
async function submitExternal() {
  extBusy.value = true
  try { const r = await api.submitExternal(Number(route.params.id)); extMsg.value = '已提交，外部编号 ' + (r.external_id || '（对方未返回）') }
  catch (e: any) { extMsg.value = e.message }
  finally { extBusy.value = false }
}
onMounted(load)
</script>

<style scoped>
.failure-evidence { margin-bottom:18px; }
.failure-evidence details { margin:10px 0; }
.failure-evidence summary { cursor:pointer; }
.failure-evidence pre { white-space:pre-wrap; max-height:220px; overflow:auto; }
.cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr); gap: 18px; align-items: start; }
.side { display: flex; flex-direction: column; gap: 18px; }
.linklist { display: flex; flex-direction: column; gap: 2px; }
.linkrow { display: flex; align-items: center; gap: 10px; padding: 9px 10px; border-radius: 9px; color: var(--ink); transition: background .15s var(--ease); }
.linkrow:hover { background: var(--surface-2); }
.linkrow:hover .ligo { opacity: 1; transform: none; }
.liko { width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center; flex-shrink: 0; background: var(--brand-soft); color: var(--brand); }
.liko.ok { background: var(--ok-soft); color: var(--ok); }
.limain { flex: 1; min-width: 0; }
.lititle { font-size: 13px; font-weight: 550; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lisub { font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.ligo { color: var(--ink-4); opacity: 0; transform: translateX(-3px); transition: all .18s var(--ease); }
.hintbox { padding: 12px 14px; border-radius: 10px; background: var(--surface-2); font-size: 12.5px; color: var(--ink-3); }
.triage-tags { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 12px; }
.triage-tags .mono { font-size: 11px; }
.triage-block { margin-top: 12px; }
.tb-h { font-size: 11.5px; font-weight: 650; color: var(--ink-3); letter-spacing: .03em; margin-bottom: 5px; }
.triage-block p { margin: 0; font-size: 13px; line-height: 1.7; color: var(--ink-2); }
.tb-pre {
  margin: 0; background: #1c1c1e; color: #f2f2f7; border-radius: 10px; padding: 10px 12px;
  font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 11.5px; line-height: 1.6;
  white-space: pre-wrap; word-break: break-word; max-height: 240px; overflow: auto;
}
.tb-pre.patch { background: #0f1a14; color: #c8f7d4; }
.fix-summary { font-size: 13.5px; line-height: 1.75; color: var(--ink); margin: 0 0 6px; }
.fixblock { margin-top: 16px; }
.fix-h { font-size: 11.5px; font-weight: 650; color: var(--ink-3); letter-spacing: .03em; margin-bottom: 6px; }
.fix-ul, .fix-ol { margin: 0; padding-left: 20px; font-size: 13px; line-height: 1.8; color: var(--ink-2); }
.fix-ul li::marker { color: var(--ink-4); }
.fixactions { display: flex; align-items: center; gap: 12px; margin-top: 20px; padding-top: 16px; box-shadow: inset 0 1px 0 var(--line-soft); flex-wrap: wrap; }
</style>
