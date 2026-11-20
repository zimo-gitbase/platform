<template>
  <div>
    <PageHeader :crumb="t('knowledge.crumb')" :title="t('knowledge.title')"
      :sub="t('knowledge.sub')">
      <span class="chip" v-if="snap && snap.version">v{{ snap.version }} · {{ fmtTime(snap.built_at) }}</span>
      <el-button type="primary" :loading="rebuilding" @click="openRebuild">
        <el-icon><Refresh /></el-icon>{{ snap?.version ? t('knowledge.btnRebuild') : t('knowledge.btnBuild') }}
      </el-button>
    </PageHeader>

    <div v-if="!snap || !snap.version" class="panel emptybuild">
      <div class="eb-art"><el-icon :size="30"><Notebook /></el-icon></div>
      <h2>{{ t('knowledge.emptyTitle') }}</h2>
      <p>{{ t('knowledge.emptyDesc') }}</p>
      <el-button type="primary" size="large" @click="openRebuild">{{ t('knowledge.btnBuildNow') }}</el-button>
    </div>

    <template v-else>
      <div class="grid grid-4" style="margin-bottom:18px">
        <div class="stat"><div class="stat-label">{{ t('knowledge.statRequirements') }}</div><div class="stat-num">{{ snap.stats.requirements || 0 }}</div><div class="stat-foot">{{ t('knowledge.statRequirementsFoot') }}</div></div>
        <div class="stat"><div class="stat-label">{{ t('knowledge.statApis') }}</div><div class="stat-num">{{ snap.stats.apis || 0 }}</div><div class="stat-foot">{{ t('knowledge.statApisFoot') }}</div></div>
        <div class="stat"><div class="stat-label">{{ t('knowledge.statTables') }}</div><div class="stat-num">{{ snap.stats.tables || 0 }}</div><div class="stat-foot">{{ t('knowledge.statTablesFoot', { from: schemaFrom }) }}</div></div>
        <div class="stat"><div class="stat-label">{{ t('knowledge.statElements') }}</div><div class="stat-num">{{ snap.stats.elements || 0 }}</div><div class="stat-foot">{{ t('knowledge.statElementsFoot', { n: snap.stats.pages || 0 }) }}</div></div>
      </div>

      <div v-if="snap.stale" class="callout warn" style="margin-bottom:18px">
        <el-icon class="ico"><WarningFilled /></el-icon>
        <span>{{ t('knowledge.staleWarn', { keys: staleText }) }}</span>
        <el-button size="small" style="margin-left:auto" @click="openRebuild">{{ t('knowledge.btnRebuildShort') }}</el-button>
      </div>
      <div v-if="truncatedText" class="callout plain" style="margin-bottom:18px">
        <el-icon class="ico"><InfoFilled /></el-icon>
        <span>{{ truncatedText }}{{ t('knowledge.truncatedSuffix') }}</span>
      </div>

      <div class="panel searchpanel">
        <el-input v-model="q" :placeholder="t('knowledge.searchPh')" clearable
                  @keyup.enter="doSearch" @clear="hits = []">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <div class="row" style="margin-top:10px" v-if="!hits.length">
          <span class="dim" style="font-size:12px">{{ t('knowledge.searchTry') }}</span>
          <span v-for="s in suggestions" :key="s" class="chip" style="cursor:pointer" @click="q = s; doSearch()">{{ s }}</span>
        </div>
        <div v-if="hits.length" class="hits">
          <div v-for="(h, i) in hits" :key="i" class="hit">
            <div class="hitpath mono">{{ h.path }}</div>
            <div class="hitbody"><b v-if="h.label">{{ h.label }}</b><span>{{ h.snippet }}</span></div>
          </div>
        </div>
      </div>

      <div class="panel" style="margin-top:18px">
        <el-tabs v-model="tab">
          <el-tab-pane :label="t('knowledge.tabApis', { n: sections.apis?.length || 0 })" name="apis">
            <el-table :data="sections.apis || []" size="small" max-height="520">
              <el-table-column prop="method" :label="t('knowledge.colMethod')" width="80" />
              <el-table-column prop="path" :label="t('knowledge.colPath')" min-width="220"><template #default="s"><span class="mono">{{ s.row.path }}</span></template></el-table-column>
              <el-table-column prop="summary" :label="t('knowledge.colSummary')" min-width="180" />
              <el-table-column :label="t('knowledge.colFrameworkLoc')" min-width="240">
                <template #default="s">
                  <span class="chip" v-if="s.row.framework">{{ s.row.framework }}</span>
                  <span class="loc mono">{{ s.row.location || '—' }}</span>
                </template>
              </el-table-column>
              <el-table-column :label="t('knowledge.colRequired')" min-width="140"><template #default="s">{{ (s.row.required || []).join('、') || '—' }}</template></el-table-column>
            </el-table>
          </el-tab-pane>

          <el-tab-pane :label="t('knowledge.tabDataModel', { n: sections.data_model?.length || 0 })" name="schema">
            <div v-if="sections.data_model?.length" class="tables">
              <div v-for="t in sections.data_model" :key="t.name" class="tablecard">
                <div class="tc-head"><b>{{ t.name }}</b><span class="dim mono">{{ t.source }}</span></div>
                <div class="cols">
                  <span v-for="c in t.columns" :key="c.name" class="colchip">{{ c.name }}<i>{{ c.type }}</i></span>
                </div>
              </div>
            </div>
            <div v-else class="empty">
              <div class="t">{{ t('knowledge.emptyModelTitle') }}</div>
              <div class="d">{{ t('knowledge.emptyModelDesc') }}</div>
            </div>
          </el-tab-pane>

          <el-tab-pane :label="t('knowledge.tabRequirements', { n: sections.requirements?.length || 0 })" name="reqs">
            <el-table :data="sections.requirements || []" size="small" max-height="520">
              <el-table-column :label="t('knowledge.colCode')" width="110"><template #default="s"><span class="mono">{{ s.row.code }}</span></template></el-table-column>
              <el-table-column prop="title" :label="t('knowledge.colRequirement')" min-width="320" />
              <el-table-column :label="t('knowledge.colCovered')" width="90"><template #default="s"><el-tag size="small" :type="s.row.covered ? 'success' : 'danger'">{{ s.row.covered ? t('knowledge.covered') : t('knowledge.uncovered') }}</el-tag></template></el-table-column>
              <el-table-column prop="case_count" :label="t('knowledge.colCases')" width="70" align="center" />
              <el-table-column prop="defect_count" :label="t('knowledge.colBugs')" width="70" align="center" />
              <el-table-column :label="t('knowledge.colContent')" width="86"><template #default="s"><el-tag v-if="s.row.truncated" size="small" type="warning">{{ t('knowledge.truncatedTag') }}</el-tag><span v-else class="dim">{{ t('knowledge.fullTag') }}</span></template></el-table-column>
            </el-table>
          </el-tab-pane>

          <el-tab-pane :label="t('knowledge.tabCodeMap')" name="code">
            <div v-for="w in snap.sources?.warnings || []" :key="w" class="callout warn" style="margin-bottom:12px">
              <el-icon class="ico"><WarningFilled /></el-icon><span>{{ w }}</span>
            </div>
            <div class="codemap">
              <div class="cmrow"><span>{{ t('knowledge.cmRoot') }}</span><b class="mono">{{ sections.code_map?.root || '—' }}</b></div>
              <div class="cmrow"><span>{{ t('knowledge.cmFiles') }}</span><b>{{ sections.code_map?.files || 0 }}</b></div>
              <div class="cmrow"><span>{{ t('knowledge.cmFrameworks') }}</span><b>{{ fmtMap(sections.code_map?.frameworks) }}</b></div>
              <div class="cmrow"><span>{{ t('knowledge.cmLanguages') }}</span><b>{{ fmtMap(sections.code_map?.languages) }}</b></div>
              <div class="cmrow"><span>{{ t('knowledge.cmEntrypoints') }}</span><b class="mono small">{{ (sections.code_map?.entrypoints || []).slice(0, 8).join(' · ') || '—' }}</b></div>
            </div>
            <div class="sb-h" style="margin-top:16px">{{ t('knowledge.callChainHead') }}</div>
            <div v-if="sections.call_graph?.chains?.length" class="chains">
              <div v-for="c in sections.call_graph.chains" :key="c.endpoint" class="chain">
                <span class="mono cep">{{ c.endpoint }}</span>
                <span class="carrow">→</span>
                <span class="chandler" :class="{ dim: c.handler.includes('未识别') }">{{ c.handler }}</span>
                <span class="carrow">→</span>
                <span class="ctables">
                  <span v-for="t in c.tables" :key="t" class="chip">{{ t }}</span>
                  <span v-if="!c.tables.length" class="dim">{{ t('knowledge.tableUnidentified') }}</span>
                </span>
              </div>
            </div>
            <div v-else class="dim" style="font-size:12.5px">{{ t('knowledge.callChainEmpty') }}</div>
          </el-tab-pane>

          <el-tab-pane :label="t('knowledge.tabStack')" name="stack">
            <div v-if="stackProfile" class="grid grid-2">
              <div>
                <div class="sb-h">{{ t('knowledge.stackPlatforms') }}</div>
                <div class="row">
                  <span v-for="pf in stackProfile.platforms" :key="pf" class="chip">{{ pf }}</span>
                  <span v-if="!stackProfile.platforms?.length" class="dim">{{ t('knowledge.unidentified') }}</span>
                </div>
                <div class="sb-h" style="margin-top:14px">{{ t('knowledge.cmFrameworks') }}</div>
                <div class="row">
                  <span v-for="fw in stackProfile.frameworks" :key="fw" class="chip">{{ fw }}</span>
                  <span v-if="!stackProfile.frameworks?.length" class="dim">{{ t('knowledge.unidentified') }}</span>
                </div>
                <div class="sb-h" style="margin-top:14px">{{ t('knowledge.stackCapabilities') }}</div>
                <div v-for="cap in ['database','queue','scheduler','cache']" :key="cap" class="caprow">
                  <span class="capname">{{ capLabel(cap) }}</span>
                  <span v-for="item in (stackProfile.capabilities?.[cap] || [])" :key="cap + item.tech" class="chip">
                    {{ item.tech }}<i v-if="adapterOf(cap, item.tech)"> · {{ adapterOf(cap, item.tech) }}</i>
                  </span>
                  <span v-if="!(stackProfile.capabilities?.[cap] || []).length" class="dim">{{ t('knowledge.unidentified') }}</span>
                </div>
              </div>
              <div>
                <div class="sb-h">{{ t('knowledge.stackGaps') }}</div>
                <div v-if="stackMatrix?.gaps?.length" class="gaps">
                  <div v-for="g in stackMatrix.gaps" :key="g.capability + g.tech" class="gaprow">
                    <el-tag size="small" type="danger">{{ g.capability_label }}</el-tag>
                    <b>{{ g.tech }}</b>
                    <span class="dim">{{ (g.evidence || [])[0]?.file }}</span>
                  </div>
                </div>
                <div v-else class="dim" style="font-size:12.5px">{{ t('knowledge.stackGapsEmpty') }}</div>
                <div class="sb-h" style="margin-top:14px">{{ t('knowledge.stackCaseDist') }}</div>
                <div class="row">
                  <span v-for="(n, k) in (designSummary?.by_platform || {})" :key="'p' + k" class="chip">{{ k }} · {{ n }}</span>
                  <span v-for="(n, k) in (designSummary?.by_type || {})" :key="'t' + k" class="chip">{{ t('knowledge.stackTypeChip', { k, n }) }}</span>
                  <span v-if="designSummary?.untagged_cases" class="chip">{{ t('knowledge.stackUntagged', { n: designSummary.untagged_cases }) }}</span>
                  <span v-if="designSummary?.unsupported_platform_cases" class="chip" style="color: var(--danger)">{{ t('knowledge.stackUnsupported', { n: designSummary.unsupported_platform_cases }) }}</span>
                </div>
                <div class="sb-h" style="margin-top:14px">{{ t('knowledge.stackSupported') }}</div>
                <div class="row">
                  <span v-for="s in stackMatrix?.supported || []" :key="s.capability + s.tech" class="chip">
                    {{ s.tech }} · {{ s.adapter }}
                  </span>
                  <span v-if="!stackMatrix?.supported?.length" class="dim">—</span>
                </div>
              </div>
            </div>
            <div v-else class="dim">{{ t('knowledge.stackEmpty') }}</div>
          </el-tab-pane>

          <el-tab-pane :label="t('knowledge.tabRisk')" name="risk">
            <div class="grid grid-2">
              <div>
                <div class="sb-h">{{ t('knowledge.entityGraphHead') }}</div>
                <div v-if="sections.entity_graph?.edges?.length" class="edges">
                  <div v-for="(e, i) in sections.entity_graph.edges" :key="i" class="edgerow">
                    <span class="mono">{{ e.from }}</span>
                    <span class="carrow">—{{ e.via }}→</span>
                    <span class="mono">{{ e.to }}</span>
                  </div>
                </div>
                <div v-else class="dim" style="font-size:12.5px">{{ t('knowledge.entityGraphEmpty') }}</div>
                <div class="sb-h" style="margin-top:16px; display:flex; align-items:center; gap:10px">
                  {{ t('knowledge.flowsHead', { n: flows.length }) }}
                  <el-button size="small" :loading="flowBusy" @click="makeFlows">{{ t('knowledge.btnGenFlows') }}</el-button>
                  <el-button size="small" type="success" :loading="scBusy" @click="makeScenarios">{{ t('knowledge.btnGenScenarios') }}</el-button>
                </div>
                <div v-if="scMsg" class="hintbox" style="margin:8px 0;font-size:12px">{{ scMsg }}</div>
                <div v-if="flows.length" class="flowlist">
                  <div v-for="f in flows" :key="f.name" class="flowcard">
                    <div class="fname">{{ f.name }}<span class="dim">{{ f.source }}</span></div>
                    <div class="fstates"><span v-for="s in f.states" :key="s" class="chip">{{ s }}</span></div>
                    <div v-if="f.risks?.length" class="frisk">{{ t('knowledge.flowRisk', { list: f.risks.join('；') }) }}</div>
                  </div>
                </div>
                <div class="sb-h" style="margin-top:16px">{{ t('knowledge.stateCandidatesHead', { n: (sections.state_candidates || []).length }) }}</div>
                <div class="row">
                  <span v-for="s in (sections.state_candidates || []).slice(0, 12)" :key="s.code" class="chip">{{ s.code }} · {{ s.states.join('/') }}</span>
                </div>
              </div>
              <div>
                <div class="sb-h">{{ t('knowledge.riskHead') }}</div>
                <div v-if="riskRows.length" class="risks">
                  <div v-for="r in riskRows" :key="r.requirement.code" class="riskrow">
                    <div class="rhead"><span class="mono">{{ r.requirement.code }}</span><b>{{ r.requirement.title.slice(0, 36) }}</b><span class="score">{{ r.score }}</span></div>
                    <div class="rwhy">{{ (r.reasons || []).join('；') || '—' }}</div>
                  </div>
                </div>
                <div v-else class="dim" style="font-size:12.5px">{{ t('knowledge.riskEmpty') }}</div>
              </div>
            </div>
          </el-tab-pane>

          <el-tab-pane :label="t('knowledge.tabHistory')" name="history">
            <div class="grid grid-2">
              <div>
                <div class="sb-h">{{ t('knowledge.pagesHead', { n: sections.elements?.page_count || 0 }) }}</div>
                <div v-for="p in sections.elements?.pages || []" :key="p.id" class="pagerow">
                  <span class="mono">{{ p.name || p.url }}</span><span class="dim">{{ t('knowledge.pageElements', { n: p.element_count }) }}</span>
                </div>
                <div v-if="!sections.elements?.pages?.length" class="dim" style="font-size:12.5px">{{ t('knowledge.pagesEmpty') }}</div>
              </div>
              <div>
                <div class="sb-h">{{ t('knowledge.historyHead') }}</div>
                <div class="cmrow"><span>{{ t('knowledge.colCases') }}</span><b>{{ sections.history?.testcases || 0 }}</b></div>
                <div class="cmrow"><span>{{ t('knowledge.statExecutions') }}</span><b>{{ sections.history?.executions || 0 }} · {{ t('knowledge.statPassRate', { rate: Math.round((sections.history?.pass_rate || 0) * 100) }) }}</b></div>
                <div class="cmrow"><span>{{ t('knowledge.statDefects') }}</span><b>{{ t('knowledge.defectsWithOpen', { total: sections.history?.defects?.total || 0, open: sections.history?.defects?.open || 0 }) }}</b></div>
                <div class="cmrow"><span>{{ t('knowledge.statSeverity') }}</span><b>{{ fmtMap(sections.history?.defects?.by_severity) }}</b></div>
              </div>
            </div>
          </el-tab-pane>
        </el-tabs>
      </div>
    </template>

    <el-dialog v-model="dlg" :title="t('knowledge.dlgTitle')" width="620px">
      <p class="panel-note" style="margin-bottom:14px">
        {{ t('knowledge.dlgDesc') }}
      </p>
      <el-form label-position="top">
        <el-form-item :label="t('knowledge.fCodePath')">
          <el-input v-model="codePath" placeholder="/Users/mac/projects/bili-music" @keyup.enter="rebuild" />
        </el-form-item>
        <el-form-item :label="t('knowledge.fDbUrl')">
          <el-input v-model="dbPath" placeholder="sqlite:///path/app.sqlite3" />
        </el-form-item>
        <el-form-item :label="t('knowledge.fUpdateMode')">
          <el-radio-group v-model="incremental">
            <el-radio-button :value="false">{{ t('knowledge.rebuildFull') }}</el-radio-button>
            <el-radio-button :value="true">{{ t('knowledge.rebuildIncremental') }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <div v-if="lastSource.code_path" class="callout plain" style="font-size:12px">
        {{ t('knowledge.lastScan', { path: lastSource.code_path, ms: lastSource.duration_ms || 0 }) }}
      </div>
      <template #footer>
        <el-button @click="dlg = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="rebuilding" @click="rebuild">{{ t('knowledge.btnStartBuild') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import { Search, Refresh, Notebook, WarningFilled, InfoFilled } from '@element-plus/icons-vue'

const route = useRoute()
const pid = Number(route.params.projectId)
const snap = ref<any>(null)
const sections = ref<any>({})
const hits = ref<any[]>([])
const q = ref('')
const tab = ref('apis')
const riskRows = ref<any[]>([])
const stackProfile = ref<any>(null)
const stackMatrix = ref<any>(null)
const designSummary = ref<any>(null)
const flows = ref<any[]>([])
const flowBusy = ref(false)
const dlg = ref(false)
const rebuilding = ref(false)
const codePath = ref('')
const dbPath = ref('')
const incremental = ref(false)
const lastSource = computed(() => snap.value?.sources || {})
const schemaFrom = computed(() => ({ sqlite: '真实 SQLite', code: '代码解析', none: '未识别' } as any)[lastSource.value.schema_from] || '未识别')
const suggestions = ['账号', '订单', 'theme', 'REQ-001', 'api/']
const LABELS: any = { requirements: '需求', apis: '接口', testcases: '用例', defects: '缺陷' }
const staleText = computed(() => (snap.value?.stale_keys || []).map((k: string) => LABELS[k] || k).join('、'))
const truncatedText = computed(() => {
  const t = lastSource.value.truncated || {}
  const parts = Object.entries(t).filter(([, v]) => Number(v) > 0).map(([k, v]) => `${LABELS[k] || k} 还有 ${v} 条未纳入`)
  return parts.join('；')
})

function fmtTime(s: string) { return s ? s.replace('T', ' ').slice(0, 19) : '' }
function fmtMap(m: any) { return m && Object.keys(m).length ? Object.entries(m).map(([k, v]) => `${k}×${v}`).join('、') : '—' }

async function load() {
  const r = await api.knowledge(pid, 'full=1')
  if (r && r.status !== 'empty' && r.version) {
    snap.value = r
    sections.value = r.sections || {}
    if (r.sources?.code_path) codePath.value = r.sources.code_path
    if (r.sources?.db_path) dbPath.value = r.sources.db_path
  } else { snap.value = null }
}
function openRebuild() { dlg.value = true }
async function rebuild() {
  rebuilding.value = true
  try {
    const r = await api.rebuildKnowledge(pid, {
      code_path: codePath.value.trim(),
      db_url: dbPath.value.trim(),
      incremental: incremental.value,
    })
    snap.value = r; sections.value = r.sections || {}; dlg.value = false
  } catch (e: any) { alert(e.message) }
  finally { rebuilding.value = false }
}
async function doSearch() {
  if (!q.value.trim()) { hits.value = []; return }
  const r = await api.knowledgeSearch(pid, q.value.trim())
  hits.value = r.hits || []
}
const CAP_LABEL: any = { database: '数据库', queue: '消息队列', scheduler: '定时任务', cache: '缓存' }
function capLabel(c: string) { return CAP_LABEL[c] || c }
function adapterOf(cap: string, tech: string) {
  const hit = (stackMatrix.value?.supported || []).find((s: any) => s.capability === cap && s.tech === tech)
  return hit?.adapter || ''
}
async function loadStack() {
  try { const r = await api.stackProfile(pid); stackProfile.value = r.profile; stackMatrix.value = r.matrix } catch { /* ignore */ }
  try { designSummary.value = await api.designSummary(pid) } catch { designSummary.value = null }
}
async function loadRisk() {
  try { riskRows.value = (await api.riskRanking(pid, 12)).rows || [] } catch { riskRows.value = [] }
}
async function loadFlows() {
  try { flows.value = (await api.aiFlows(pid)).flows || [] } catch { flows.value = [] }
}
async function makeFlows() {
  flowBusy.value = true
  try { flows.value = (await api.generateFlows(pid, { use_llm: true })).flows || [] }
  catch (e: any) { alert(e.message) } finally { flowBusy.value = false }
}
const scBusy = ref(false); const scMsg = ref('')
async function makeScenarios() {
  scBusy.value = true; scMsg.value = ''
  try {
    const r = await api.generateScenarios(pid, { limit: 12 })
    const n = (r.created || []).length
    scMsg.value = n
      ? `已生成 ${n} 条高阶场景：` + r.created.map((c: any) => `${c.code}（${c.steps} 步）`).join('、')
      : '没有新场景：' + ((r.skipped || []).map((s: any) => s.flow + '：' + s.reason).join('；') || '业务流为空')
  } catch (e: any) { scMsg.value = '生成失败：' + e.message } finally { scBusy.value = false }
}
onMounted(async () => { await load(); await loadRisk(); await loadFlows(); await loadStack() })
</script>

<style scoped>
.emptybuild { text-align: center; padding: 48px 24px; }
.eb-art { width: 62px; height: 62px; border-radius: 16px; margin: 0 auto 14px; display: grid; place-items: center; background: var(--brand-soft); color: var(--brand); }
.emptybuild h2 { font-size: 21px; margin: 0 0 8px; letter-spacing: -.02em; }
.emptybuild p { color: var(--ink-2); font-size: 13.5px; max-width: 560px; margin: 0 auto 20px; line-height: 1.7; }
.searchpanel { padding: 16px 18px; }
.hits { margin-top: 12px; display: flex; flex-direction: column; gap: 8px; max-height: 280px; overflow: auto; }
.hit { padding: 9px 12px; border-radius: 10px; background: var(--surface-2); }
.hitpath { font-size: 11px; color: var(--brand-ink); }
.hitbody { display: flex; gap: 10px; font-size: 12.5px; color: var(--ink-2); margin-top: 3px; }
.hitbody b { color: var(--ink); flex-shrink: 0; }
.tables { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; max-height: 540px; overflow: auto; }
.tablecard { border: 1px solid var(--line-soft); border-radius: 12px; padding: 12px 14px; }
.tc-head { display: flex; justify-content: space-between; gap: 8px; font-size: 13.5px; margin-bottom: 8px; }
.tc-head .mono { font-size: 10.5px; }
.cols { display: flex; flex-wrap: wrap; gap: 5px; }
.colchip { display: inline-flex; gap: 5px; align-items: baseline; font-size: 11.5px; padding: 2px 7px; border-radius: 6px; background: var(--fill-2); color: var(--ink-2); }
.colchip i { font-style: normal; color: var(--ink-3); font-size: 10px; }
.codemap { display: flex; flex-direction: column; gap: 2px; max-width: 760px; }
.cmrow { display: flex; gap: 16px; padding: 8px 2px; font-size: 13px; box-shadow: inset 0 -1px 0 var(--line-soft); }
.cmrow span { width: 90px; color: var(--ink-3); flex-shrink: 0; }
.cmrow b { font-weight: 550; color: var(--ink); }
.small { font-size: 11.5px; color: var(--ink-2) !important; }
.edges { display: flex; flex-direction: column; gap: 4px; max-width: 560px; }
.edgerow { font-size: 11.5px; color: var(--ink-2); }
.carrow { color: var(--ink-3); }
.caprow { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; padding: 4px 0; font-size: 12px; }
.capname { width: 64px; color: var(--ink-3); flex-shrink: 0; }
.caprow .chip i { font-style: normal; color: var(--ink-3); font-size: 10px; }
.gaps { display: flex; flex-direction: column; gap: 5px; max-height: 260px; overflow: auto; }
.gaprow { display: flex; align-items: center; gap: 8px; font-size: 12.5px; }
.flowlist { display: flex; flex-direction: column; gap: 6px; max-height: 280px; overflow: auto; }
.flowcard { padding: 8px 10px; border-radius: 9px; background: var(--surface-2); }
.fname { font-size: 12.5px; font-weight: 600; display: flex; gap: 8px; }
.fname .dim { font-weight: 400; font-size: 10.5px; }
.fstates { display: flex; gap: 4px; flex-wrap: wrap; margin-top: 3px; }
.frisk { font-size: 11px; color: var(--ink-3); margin-top: 3px; }
.risks { display: flex; flex-direction: column; gap: 6px; max-height: 420px; overflow: auto; }
.riskrow { padding: 7px 10px; border-radius: 9px; background: var(--surface-2); }
.rhead { display: flex; gap: 8px; align-items: baseline; font-size: 12.5px; }
.rhead b { font-weight: 550; }
.score { margin-left: auto; font-weight: 700; color: var(--danger); }
.rwhy { font-size: 11px; color: var(--ink-3); margin-top: 2px; }
.chains { display: flex; flex-direction: column; gap: 6px; max-width: 900px; }
.chain { display: flex; align-items: center; gap: 8px; font-size: 12.5px; padding: 7px 10px; border-radius: 9px; background: var(--surface-2); flex-wrap: wrap; }
.cep { color: var(--brand-ink); }
.carrow { color: var(--ink-3); }
.chandler { color: var(--ink); font-weight: 550; }
.sb-h { font-size: 11.5px; font-weight: 650; color: var(--ink-3); margin-bottom: 8px; }
.pagerow { display: flex; justify-content: space-between; padding: 6px 0; font-size: 12.5px; box-shadow: inset 0 -1px 0 var(--line-soft); }
</style>
