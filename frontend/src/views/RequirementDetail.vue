<template>
  <div v-if="r">
    <PageHeader :title="r.code + ' · ' + r.title" :crumb="t('req.crumb', { key: r.project_key || '' })" back="/">
      <el-tag size="large" :type="statusType(r.status)">{{ statusLabel(r.status) }}</el-tag>
      <span class="chip">{{ t('req.currentVersion', { v: r.current_version }) }}</span>
      <el-button v-if="r.status === 'active'" plain @click="openArchive">归档本条需求</el-button>
    </PageHeader>
    <el-dialog v-model="archiveOpen" title="复核归档依据" width="min(510px,94vw)">
      <p>{{ r.code }} · {{ r.title }} · v{{ r.current_version }}</p>
      <p>归档后仍保留全部版本、{{ r.testcases.length }} 条用例关联和 {{ r.defects.length }} 条缺陷关联。</p>
      <el-form label-position="top">
        <el-form-item label="归档原因"><el-input v-model="reason" maxlength="500" /></el-form-item>
        <el-form-item label="证据引用"><el-input v-model="evidence" placeholder="例如评审记录编号或变更单" maxlength="500" /></el-form-item>
        <el-checkbox v-model="confirmed">已核对依据，确认归档 {{ r.code }}</el-checkbox>
      </el-form>
      <template #footer>
        <el-button @click="archiveOpen=false">取消</el-button>
        <el-button type="danger" :disabled="!confirmed || !reason.trim() || !evidence.trim()" :loading="archiving" @click="archive">确认归档</el-button>
      </template>
    </el-dialog>

    <div class="cols">
      <div class="side">
        <div class="panel">
          <div class="panel-head">
            <div class="left"><span class="panel-title">{{ t('req.linkedCases') }}</span><span class="section-sub">{{ t('req.count', { n: r.testcases.length }) }}</span></div>
          </div>
          <div v-if="r.testcases.length" class="linklist">
            <div v-for="c in r.testcases" :key="c.id" class="linkrow">
              <span class="liko"><el-icon><Tickets /></el-icon></span>
              <div class="limain">
                <div class="lititle"><EntityRef type="testcase" :id="c.id" :code="c.code" :title="c.title" /></div>
                <div class="lisub">{{ t('req.linkSub', { v: c.linked_requirement_version, s: statusLabel(c.status) }) }}</div>
              </div>
            </div>
          </div>
          <div v-else class="empty" style="padding:24px">
            <div class="t">{{ t('req.noCaseTitle') }}</div>
            <div class="d">{{ t('req.noCaseDesc') }}</div>
          </div>

          <div class="linksplit"></div>

          <div class="panel-head" style="margin-bottom:8px">
            <div class="left"><span class="panel-title">{{ t('req.linkedBugs') }}</span><span class="section-sub">{{ t('req.count', { n: r.defects.length }) }}</span></div>
          </div>
          <div v-if="r.defects.length" class="linklist">
            <div v-for="d in r.defects" :key="d.id" class="linkrow">
              <span class="liko bug"><el-icon><Warning /></el-icon></span>
              <div class="limain">
                <div class="lititle"><EntityRef type="defect" :id="d.id" :code="d.code" :title="d.title" /></div>
                <div class="lisub">{{ statusLabel(d.status) }}</div>
              </div>
            </div>
          </div>
          <div v-else class="hintbox">{{ t('req.noBugHint') }}</div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">{{ t('req.createCaseHead') }}</span></div></div>
          <div class="quickgen">
            <div class="qg-main">
              <div class="qg-title">{{ t('req.qgTitle') }}</div>
              <div class="qg-desc">{{ t('req.qgDesc') }}</div>
            </div>
            <div class="qgbtns">
              <el-button type="success" :loading="genBusy" @click="smartGen"><el-icon><MagicStick /></el-icon>{{ t('req.genRule') }}</el-button>
              <el-button type="primary" :loading="aiBusy" @click="aiGen"><el-icon><Cpu /></el-icon>{{ t('req.genAi') }}</el-button>
            </div>
          </div>
          <div v-if="genMsg" class="callout" style="margin-top:10px">{{ genMsg }}</div>
          <div class="manual">
            <div class="mrow">
              <el-input v-model="caseTitle" :placeholder="t('req.caseTitlePh')" @keyup.enter="createCase" />
              <el-select v-model="caseKind" style="width:108px">
                <el-option :label="t('req.kindApi')" value="api" /><el-option label="UI" value="ui" /><el-option label="App" value="app" />
              </el-select>
              <el-button type="primary" plain :loading="caseBusy" @click="createCase">{{ t('req.create') }}</el-button>
            </div>
            <div v-if="caseMsg" class="dim" style="margin-top:6px;font-size:12px">{{ caseMsg }}</div>
          </div>
        </div>
      </div>

      <div class="side">
        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">{{ t('req.versionHistory') }}</span><span class="section-sub">{{ t('req.versionCount', { n: r.versions.length }) }}</span></div></div>
          <div class="timeline">
            <div v-for="v in r.versions" :key="v.version_no" class="titem" :class="{ current: v.version_no === r.current_version }">
              <div class="tdot"></div>
              <div class="tbody">
                <div class="thead">
                  <span class="tver">v{{ v.version_no }}</span>
                  <span class="chip">{{ v.source }}</span>
                  <span class="dim ttime">{{ v.change_note || t('req.noChangeNote') }}</span>
                </div>
                <pre class="tcontent">{{ v.content }}</pre>
                <b>{{ v.source === 'mined' ? '候选验证方案，预期待确认' : '验收条件' }}</b>
                <pre class="tcontent">{{ v.acceptance_criteria || '待补充' }}</pre>
                <details v-if="v.evidence_refs?.length">
                  <summary>此版本依据 · {{ v.evidence_refs.length }} 条</summary>
                  <div v-for="(ref,n) in v.evidence_refs" :key="n">{{ ref }}</div>
                </details>
              </div>
            </div>
          </div>
        </div>

        <div v-if="r.status === 'active'" class="panel">
          <div class="panel-head">
            <div class="left"><span class="panel-title">{{ t('req.upgradeHead') }}</span></div>
            <span class="section-sub">{{ t('req.upgradeSub') }}</span>
          </div>
          <div class="callout warn" style="margin-bottom:12px">
            <el-icon class="ico"><WarningFilled /></el-icon>
            <span>{{ t('req.upgradeWarn') }}</span>
          </div>
          <el-form label-position="top">
            <el-form-item :label="t('req.fieldContent')"><el-input v-model="content" type="textarea" :rows="6" :placeholder="t('req.contentPh')" /></el-form-item>
            <el-form-item label="验收条件与独立预期">
              <el-input v-model="acceptance" type="textarea" :rows="4" data-testid="review-acceptance"
                placeholder="依据业务评审填写可观察结果、反例和依据。候选建议可在上方查看。" />
            </el-form-item>
            <el-checkbox v-model="autoRegen">升版时自动再生关联用例并触发回归</el-checkbox>
            <el-form-item :label="t('req.fieldNote')"><el-input v-model="note" maxlength="500" :placeholder="t('req.notePh')" /></el-form-item>
          </el-form>
          <el-button type="primary" style="width:100%" :loading="upBusy" data-testid="review-publish" @click="upgrade">{{ t('req.publish') }}</el-button>
          <el-button style="width:100%;margin-top:8px" :loading="regenBusy" @click="regenCases">
            {{ t('req.regenCases') }}
          </el-button>
          <div v-if="upMsg" class="callout" style="margin-top:10px">{{ upMsg }}</div>
        </div>
      </div>
    </div>

    <div class="quality-row">
      <RequirementQualityPanel :key="r.id + '-' + r.current_version" :requirement-id="r.id" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { statusType, statusLabel } from '../status'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import EntityRef from '../components/EntityRef.vue'
import RequirementQualityPanel from '../components/RequirementQualityPanel.vue'
import { Tickets, Warning, Right, MagicStick, WarningFilled } from '@element-plus/icons-vue'

const r = ref<any>(null); const content = ref(''); const note = ref('')
const caseTitle = ref(''); const caseKind = ref('api'); const caseMsg = ref(''); const genMsg = ref('')
const genBusy = ref(false); const aiBusy = ref(false); const caseBusy = ref(false); const upBusy = ref(false); const regenBusy = ref(false); const upMsg = ref('')
const route = useRoute()
const acceptance = ref(''), autoRegen = ref(false), baseVersion = ref(0)
async function load(reset = false) {
  const data = await api.requirement(Number(route.params.id))
  if (!r.value || reset) {
    const latest = data.versions.find((v:any) => v.version_no === data.current_version)
    content.value = latest?.content || ''
    acceptance.value = latest?.source === 'mined' ? '' : (latest?.acceptance_criteria || '')
    baseVersion.value = data.current_version
    autoRegen.value = !data.versions.some((v:any) => v.source === 'mined')
  }
  r.value = data
}
const archiveOpen = ref(false), archiving = ref(false), confirmed = ref(false)
const reason = ref(''), evidence = ref('')
let reviewed: {id:number;code:string;version:number}
function openArchive() {
  reviewed = {id:r.value.id, code:r.value.code, version:r.value.current_version}
  reason.value = evidence.value = ''
  confirmed.value = false
  archiveOpen.value = true
}
async function archive() {
  if (archiving.value || reviewed.id !== Number(route.params.id)) return
  archiving.value = true
  try {
    await api.archiveRequirement(reviewed.id, {...reviewed, confirmed:confirmed.value, reason:reason.value, evidence:evidence.value})
    archiveOpen.value = false
    await load()
    ElMessage.success('本条需求已归档，历史关联已保留')
  } catch (e:any) { ElMessage.error(e.message) } finally { archiving.value = false }
}
async function createCase() {
  if (!caseTitle.value.trim()) { caseMsg.value = '先填一个用例标题'; return }
  caseBusy.value = true
  try {
    const res = await api.createTestcase(r.value.project_id, { title: caseTitle.value, kind: caseKind.value, requirement_id: r.value.id })
    caseMsg.value = '已创建 ' + res.code; caseTitle.value = ''; await load()
  } catch (e: any) { caseMsg.value = e.message } finally { caseBusy.value = false }
}
async function smartGen() {
  genBusy.value = true; genMsg.value = ''
  try {
    const res = await api.genCasesFromRequirement(Number(route.params.id))
    genMsg.value = '已生成 ' + res.created.length + ' 条用例（已挂钩本需求当前版本）'; await load()
  } catch (e: any) { genMsg.value = e.message } finally { genBusy.value = false }
}
async function aiGen() {
  aiBusy.value = true; genMsg.value = ''
  try {
    const r = await api.aiCases(Number(route.params.id), { create: true, limit: 8 })
    genMsg.value = `AI 生成 ${r.count} 条用例（来源：${r.source === 'llm' ? '大模型 ' + (r.model || '') : '规则回退'}）`
    await load()
  } catch (e: any) { genMsg.value = e.message } finally { aiBusy.value = false }
}
async function upgrade() {
  if (!content.value.trim()) { upMsg.value = '新版本内容不能为空'; return }
  if (!acceptance.value.trim() && r.value.versions.some((v:any) => v.source === 'mined')) {
    upMsg.value = '请填写独立验收条件后再发布'; return
  }
  upBusy.value = true; upMsg.value = ''
  try {
    const r = await api.upgradeRequirement(Number(route.params.id), content.value, note.value, autoRegen.value, {base_version:baseVersion.value, acceptance_criteria:acceptance.value})
    note.value = ''
    const regen = r.regen || {}
    const n = (regen.regenerated || []).length
    upMsg.value = '新版本已发布，已触发影响分析' + (n ? `；自动再生 ${n} 条关联用例（规则版）` : (regen.note ? '；' + regen.note : ''))
    await load(true)
  } catch (e: any) { upMsg.value = e.message } finally { upBusy.value = false }
}
async function regenCases() {
  regenBusy.value = true; upMsg.value = ''
  try {
    const r = await api.regenerateRequirement(Number(route.params.id), { use_llm: false })
    const n = (r.regenerated || []).length
    upMsg.value = n ? `已再生 ${n} 条用例（规则版），状态置待复核` : (r.note || '没有可再生的用例')
    await load()
  } catch (e: any) { upMsg.value = e.message } finally { regenBusy.value = false }
}
onMounted(() => load())
</script>

<style scoped>
.cols { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr); gap: 18px; align-items: start; }
.quality-row { margin-top: 18px; }
.side { display: flex; flex-direction: column; gap: 18px; }
.linklist { display: flex; flex-direction: column; gap: 2px; max-height: 322px; overflow-y: auto; margin: 0 -4px; padding: 0 4px; }
.linkrow {
  display: flex; align-items: center; gap: 10px; padding: 9px 10px; border-radius: 9px;
  color: var(--ink); transition: background .15s var(--ease);
}
.linkrow:hover { background: var(--surface-2); }
.linkrow:hover .ligo { opacity: 1; transform: none; }
.liko {
  width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center; flex-shrink: 0;
  background: var(--brand-soft); color: var(--brand);
}
.liko.bug { background: var(--danger-soft); color: var(--danger); }
.limain { flex: 1; min-width: 0; }
.lititle { font-size: 13px; font-weight: 550; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lisub { font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.ligo { color: var(--ink-4); opacity: 0; transform: translateX(-3px); transition: all .18s var(--ease); }
.linksplit { height: 1px; background: var(--line-soft); margin: 14px 0; }
.hintbox { padding: 12px 14px; border-radius: 10px; background: var(--surface-2); font-size: 12.5px; color: var(--ink-3); }
.quickgen { display: flex; align-items: center; gap: 14px; padding: 14px; border-radius: 12px; background: var(--ok-soft); }
.qg-main { flex: 1; min-width: 0; }
.qgbtns { display: flex; gap: 8px; flex-shrink: 0; }
.qg-title { font-size: 13.5px; font-weight: 650; color: var(--ok-ink); }
.qg-desc { font-size: 11.8px; color: #3f6b4e; margin-top: 2px; line-height: 1.55; }
.manual { margin-top: 14px; }
.mrow { display: flex; gap: 8px; }
.mrow .el-input { flex: 1; }
.timeline { display: flex; flex-direction: column; position: relative; }
.timeline::before {
  content: ''; position: absolute; left: 5px; top: 10px; bottom: 10px; width: 1px; background: var(--line);
}
.titem { display: flex; gap: 14px; padding: 0 0 16px; position: relative; }
.tdot {
  width: 11px; height: 11px; border-radius: 50%; background: var(--surface); flex-shrink: 0; margin-top: 6px;
  box-shadow: inset 0 0 0 2px var(--line-strong); z-index: 1;
}
.titem.current .tdot { background: var(--brand); box-shadow: 0 0 0 3px var(--brand-soft); }
.tbody { flex: 1; min-width: 0; }
.thead { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.tver { font-size: 13px; font-weight: 650; }
.ttime { font-size: 11.5px; }
.tcontent {
  margin: 7px 0 0; padding: 10px 12px; border-radius: 9px; background: var(--surface-2);
  white-space: pre-wrap; word-break: break-word; font-size: 12.2px; line-height: 1.7;
  font-family: inherit; color: var(--ink-2); max-height: 160px; overflow: auto;
}
</style>
