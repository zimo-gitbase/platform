<template>
  <div>
    <PageHeader :crumb="t('discovery.crumb')" :title="t('discovery.title')"
      :sub="t('discovery.sub')">
      <span class="chip" v-if="apis.length"><el-icon><Connection /></el-icon>{{ t('discovery.foundChip', { n: apis.length }) }}</span>
    </PageHeader>

    <div class="panel tabs-panel">
      <el-tabs v-model="tab">
        <!-- ============ 发现 ============ -->
        <el-tab-pane :label="t('discovery.title')" name="discover">
          <div class="split">
            <div class="split-form">
              <div class="field">
                <label>{{ t('discovery.openapiLabel') }}</label>
                <el-input v-model="openapi" type="textarea" :rows="7"
                          placeholder='{"paths": {"/users": {"get": {"summary": "用户列表"}}}}' />
                <p class="hint">{{ t('discovery.openapiHint') }}</p>
              </div>
              <div class="field">
                <label>{{ t('discovery.sourceLabel') }}</label>
                <el-input v-model="source" type="textarea" :rows="5"
                          placeholder="@app.get('/orders') 或 Django path('orders/', ...)" />
              </div>
              <div class="field">
                <label>{{ t('discovery.scanLabel') }}</label>
                <div class="row" style="gap:8px">
                  <el-input v-model="scanPath" placeholder="/Users/mac/projects/your-app" style="flex:1" @keyup.enter="runScan" />
                  <el-button :loading="scanning" @click="runScan"><el-icon><FolderOpened /></el-icon>{{ t('discovery.scanBtn') }}</el-button>
                </div>
                <p class="hint">{{ t('discovery.scanHint') }}</p>
                <div v-if="scanMeta" class="scanmeta">
                  <span class="chip">{{ t('discovery.scanFiles', { n: scanMeta.files_scanned }) }}</span>
                  <span class="chip" v-for="(n, f) in scanMeta.frameworks" :key="f">{{ f }} · {{ n }}</span>
                  <span class="chip">{{ scanMeta.duration_ms }}ms</span>
                </div>
              </div>
              <div class="field inline">
                <label>{{ t('discovery.engineLabel') }}</label>
                <el-select v-model="genLanguage" style="width:250px">
                  <el-option :label="t('discovery.engineTs')" value="ts" />
                  <el-option :label="t('discovery.enginePy')" value="py" />
                </el-select>
              </div>
              <p class="hint" style="margin-top:-6px">{{ t('discovery.engineHint') }}</p>
              <div class="actions">
                <el-button type="primary" @click="runDiscover"><el-icon><Search /></el-icon>{{ t('discovery.runDiscover') }}</el-button>
                <el-button type="success" :disabled="!apis.length" @click="genCases"><el-icon><MagicStick /></el-icon>{{ t('discovery.genCases') }}</el-button>
              </div>
              <div v-if="msg" class="callout" style="margin-top:14px"><el-icon class="ico"><CircleCheck /></el-icon>{{ msg }}</div>
            </div>

            <div class="split-list">
              <div class="list-head">
                <span class="section-title">{{ t('discovery.listHead') }}</span>
                <span class="section-sub">{{ apis.length ? t('discovery.listCount', { n: apis.length }) : t('discovery.listWaiting') }}</span>
              </div>
              <div v-if="apis.length" class="apilist">
                <div v-for="a in apis" :key="a.method + a.path" class="apirow">
                  <span class="method" :class="a.method.toLowerCase()">{{ a.method }}</span>
                  <div class="apimain">
                    <div class="apipath mono">{{ a.path }}</div>
                    <div class="apimeta">
                      <span v-if="a.framework" class="chip">{{ a.framework }}</span>
                      <span v-if="a.language" class="chip">{{ a.language }}</span>
                      <span v-if="a.location" class="loc mono">{{ a.location }}</span>
                      <span v-else class="apisum">{{ a.summary || '' }}</span>
                    </div>
                  </div>
                </div>
              </div>
              <div v-else class="empty">
                <div class="art"><el-icon :size="22"><Connection /></el-icon></div>
                <div class="t">{{ t('discovery.emptyApiTitle') }}</div>
                <div class="d">{{ t('discovery.emptyApiDesc') }}</div>
              </div>
            </div>
          </div>
        </el-tab-pane>

        <!-- ============ 契约 ============ -->
        <el-tab-pane :label="t('discovery.tabContract')" name="contract">
          <div v-if="contractInfo" class="callout" :class="contractInfo.breaking.length ? 'danger' : 'plain'" style="margin-bottom:16px">
            <el-icon class="ico"><WarningFilled v-if="contractInfo.breaking.length" /><CircleCheck v-else /></el-icon>
            <div>
              <b>{{ t('discovery.contractSaved', { n: contractInfo.version_no }) }}<template v-if="contractInfo.breaking.length">{{ t('discovery.contractBreaking', { n: contractInfo.breaking.length }) }}</template></b>
              <div v-for="b in contractInfo.breaking" :key="b.text">⛔ {{ b.text }}</div>
              <div v-for="c in contractInfo.compatible" :key="c.text" class="dim">＋ {{ c.text }}</div>
              <div v-if="contractInfo.affected_cases?.length" style="margin-top:4px">
                {{ t('discovery.affectedCases') }}<span v-for="a in contractInfo.affected_cases" :key="a.case_id" class="chip" style="margin-right:6px">{{ a.code }}（{{ a.reason }}）</span>
              </div>
            </div>
          </div>
          <template v-if="contract && contract.snapshots.length">
            <p class="panel-note" style="margin-bottom:12px">{{ t('discovery.contractNote') }}</p>
            <el-table :data="contract.snapshots" size="small">
              <el-table-column :label="t('discovery.colVersion')" width="92"><template #default="s"><span class="chip">v{{ s.row.version_no }}</span></template></el-table-column>
              <el-table-column prop="endpoints" :label="t('discovery.colEndpoints')" width="100" />
              <el-table-column prop="created_at" :label="t('discovery.colSavedAt')" />
            </el-table>
            <div v-if="contract.latest_diff?.breaking.length" class="callout danger" style="margin-top:14px">
              <el-icon class="ico"><WarningFilled /></el-icon>
              <div><div v-for="b in contract.latest_diff.breaking" :key="b.text">⛔ {{ b.text }}</div></div>
            </div>
          </template>
          <div v-else class="empty">
            <div class="art"><el-icon :size="22"><Document /></el-icon></div>
            <div class="t">{{ t('discovery.emptyContractTitle') }}</div>
            <div class="d">{{ t('discovery.emptyContractDesc') }}</div>
          </div>
        </el-tab-pane>

        <!-- ============ Fuzz ============ -->
        <el-tab-pane :label="t('discovery.tabFuzz')" name="fuzz">
          <div class="callout plain" style="margin-bottom:16px">
            <el-icon class="ico"><InfoFilled /></el-icon>
            <span>{{ t('discovery.fuzzNote') }}</span>
          </div>
          <div class="toolbar">
            <div class="field" style="margin:0;flex:1;max-width:340px">
              <label>{{ t('discovery.baseUrlLabel') }}</label>
              <el-input v-model="fuzzBase" placeholder="http://127.0.0.1:8000" />
            </div>
            <div class="field" style="margin:0">
              <label>{{ t('discovery.examplesLabel') }}</label>
              <el-input-number v-model="fuzzExamples" :min="1" :max="200" />
            </div>
            <el-button type="primary" :loading="fuzzRunning" @click="runFuzz"><el-icon><VideoPlay /></el-icon>{{ t('discovery.runFuzz') }}</el-button>
            <el-button v-if="fuzzLatest && fuzzLatest.status === 'running'" type="warning" plain :loading="fuzzCancelling" @click="cancelFuzz">{{ t('common.cancel') }}</el-button>
          </div>
          <div v-if="fuzzErr" class="callout danger" style="margin-top:12px"><el-icon class="ico"><WarningFilled /></el-icon>{{ fuzzErr }}</div>
          <div v-if="fuzzLatest" class="result-block">
            <div class="row" style="gap:12px;margin-bottom:10px">
              <el-tag :type="fuzzLatest.status === 'passed' ? 'success' : fuzzLatest.status === 'skipped' ? 'info' : 'danger'">{{ fuzzLatest.status }}</el-tag>
              <span class="chip">{{ t('discovery.snapshotChip', { n: fuzzLatest.spec_version }) }}</span>
              <span class="ink2">{{ t('discovery.check') }} <b>{{ fuzzLatest.summary.tests || 0 }}</b> · {{ t('discovery.failed') }} <b>{{ fuzzLatest.summary.failures || 0 }}</b></span>
              <span v-if="fuzzLatest.defect_codes.length" class="err">{{ t('discovery.defectsCreated', { codes: fuzzLatest.defect_codes.join(t('discovery.listSep')) }) }}</span>
            </div>
            <p class="panel-note" v-if="fuzzLatest.note">{{ fuzzLatest.note }}</p>
            <el-table :data="fuzzLatest.failures" size="small" v-if="fuzzLatest.failures.length" style="margin-top:10px">
              <el-table-column prop="endpoint" :label="t('discovery.colEndpoint')" min-width="200"><template #default="s"><span class="mono">{{ s.row.endpoint }}</span></template></el-table-column>
              <el-table-column prop="check" :label="t('discovery.check')" min-width="180" />
              <el-table-column prop="message" :label="t('discovery.colMessage')" min-width="260" />
            </el-table>
          </div>
        </el-tab-pane>

        <!-- ============ 临时环境 ============ -->
        <el-tab-pane :label="t('discovery.tabEnv')" name="env">
          <div class="callout plain" style="margin-bottom:16px">
            <el-icon class="ico"><Box /></el-icon>
            <span>{{ t('discovery.envNote') }}</span>
          </div>
          <div class="split">
            <div class="split-form">
              <div class="field"><label>{{ t('discovery.recipeName') }}</label><el-input v-model="recipeName" :placeholder="t('discovery.recipeNamePh')" /></div>
              <div class="field">
                <label>docker-compose</label>
                <el-input v-model="recipeYaml" type="textarea" :rows="8"
                          placeholder="services:&#10;  web:&#10;    image: nginx:alpine&#10;    ports: [&quot;18080:80&quot;]" />
              </div>
              <div class="actions">
                <el-button type="primary" :loading="recipeSaving" @click="createRecipe">{{ t('discovery.saveRecipe') }}</el-button>
              </div>
              <div v-if="recipeErr" class="callout danger" style="margin-top:12px">{{ recipeErr }}</div>
            </div>
            <div class="split-list">
              <div class="list-head"><span class="section-title">{{ t('discovery.recipeListHead') }}</span><span class="section-sub">{{ t('discovery.recipeCount', { n: recipes.length }) }}</span></div>
              <div v-for="r in recipes" :key="r.id" class="reciperow">
                <div class="rr-main">
                  <div class="rr-name">{{ r.name }} <el-tag size="small" :type="r.status === 'running' ? 'success' : r.status === 'idle' ? 'info' : 'warning'">{{ r.status }}</el-tag></div>
                  <div class="rr-sub">{{ r.services.join(t('discovery.listSep')) }}</div>
                  <div class="rr-note dim" v-if="r.last_note">{{ r.last_note }}</div>
                </div>
                <div class="rr-act">
                  <el-button size="small" type="success" :loading="recipeBusy === r.id" @click="recipeAction(r, 'up')">{{ t('discovery.recipeUp') }}</el-button>
                  <el-button size="small" type="danger" plain :loading="recipeBusy === r.id" @click="recipeAction(r, 'down')">{{ t('discovery.recipeDown') }}</el-button>
                </div>
              </div>
              <div v-if="!recipes.length" class="empty"><div class="t">{{ t('discovery.emptyRecipeTitle') }}</div><div class="d">{{ t('discovery.emptyRecipeDesc') }}</div></div>
            </div>
          </div>
        </el-tab-pane>

        <!-- ============ 环境自检 ============ -->
        <el-tab-pane :label="t('discovery.tabCheck')" name="check">
          <div class="toolbar" style="margin-bottom:16px">
            <div class="field" style="margin:0;flex:1;max-width:340px">
              <label>{{ t('discovery.baseUrlLabel') }}</label>
              <el-input v-model="baseUrl" placeholder="http://127.0.0.1:9000" />
            </div>
            <el-button @click="checkEnv"><el-icon><FirstAidKit /></el-icon>{{ t('discovery.startCheck') }}</el-button>
            <el-button type="primary" :loading="provisioning" @click="provision"><el-icon><MagicStick /></el-icon>{{ t('discovery.provision') }}</el-button>
          </div>
          <div v-if="provSteps.length" class="checklist">
            <div class="cl-head">{{ t('discovery.provHead') }}</div>
            <div v-for="s in provSteps" :key="s.name" class="clrow">
              <el-tag size="small" :type="s.ok ? 'success' : 'danger'">{{ s.ok ? t('discovery.done') : t('discovery.failed') }}</el-tag>
              <span class="clname">{{ s.name }}</span>
              <span class="mono cldetail">{{ s.detail }}</span>
            </div>
          </div>
          <div v-if="checks.length" class="checklist">
            <div class="cl-head">{{ t('discovery.checksHead') }}</div>
            <div v-for="c in checks" :key="c.name" class="clrow">
              <el-tag size="small" :type="c.ok ? 'success' : 'danger'">{{ c.ok ? t('discovery.normal') : t('discovery.abnormal') }}</el-tag>
              <span class="clname">{{ c.name }}</span>
              <span class="cldetail dim">{{ c.note || '' }}</span>
            </div>
          </div>
          <div v-if="!provSteps.length && !checks.length" class="empty">
            <div class="art"><el-icon :size="22"><FirstAidKit /></el-icon></div>
            <div class="t">{{ t('discovery.emptyCheckTitle') }}</div>
            <div class="d">{{ t('discovery.emptyCheckDesc') }}</div>
          </div>
        </el-tab-pane>

        <!-- ============ Postman ============ -->
        <el-tab-pane :label="t('discovery.tabPostman')" name="postman">
          <p class="panel-note" style="margin-bottom:12px">{{ t('discovery.postmanNote') }}</p>
          <el-input v-model="postman" type="textarea" :rows="10" placeholder='{"info": {...}, "item": [...]}' />
          <div class="actions" style="margin-top:12px"><el-button type="primary" @click="importPostman">{{ t('discovery.importCollection') }}</el-button></div>
          <div v-if="pMsg" class="callout" :class="pErr ? 'danger' : 'plain'" style="margin-top:12px">{{ pMsg }}</div>
        </el-tab-pane>
      </el-tabs>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import { Connection, Search, MagicStick, CircleCheck, WarningFilled, InfoFilled, Document, VideoPlay, Box, FirstAidKit } from '@element-plus/icons-vue'

const route = useRoute(); const pid = Number(route.params.projectId)
const tab = ref('discover')
const openapi = ref(''); const source = ref(''); const apis = ref<any[]>([])
const scanPath = ref(''); const scanning = ref(false); const scanMeta = ref<any>(null)
const fuzzCancelling = ref(false)
const msg = ref(''); const baseUrl = ref(''); const checks = ref<any[]>([])
const genLanguage = ref('ts')
const provisioning = ref(false); const provSteps = ref<any[]>([])
const contract = ref<any>(null); const contractInfo = ref<any>(null)

async function load() {
  const r = await api.listDiscovered(pid); apis.value = r.apis
  try { contract.value = await api.apiContract(pid) } catch { contract.value = null }
}
async function runDiscover() {
  contractInfo.value = null
  const r = await api.discover(pid, { openapi: openapi.value, source_code: source.value })
  msg.value = '本次发现 ' + r.discovered + ' 个接口'
  if (r.contract) contractInfo.value = r.contract
  await load()
}
async function runScan() {
  if (!scanPath.value.trim()) { msg.value = '先填一个服务端代码目录'; return }
  scanning.value = true; msg.value = ''
  try {
    const r = await api.discoverPath(pid, scanPath.value.trim())
    scanMeta.value = r.scan || null
    msg.value = `扫描完成：${r.discovered} 个接口` + (r.scan ? `，${r.scan.files_scanned} 个文件` : '')
    await load()
  } catch (e: any) { msg.value = e.message }
  finally { scanning.value = false }
}
async function cancelFuzz() {
  if (!fuzzLatest.value) return
  fuzzCancelling.value = true
  try { fuzzLatest.value = await api.cancelApiFuzz(pid, fuzzLatest.value.id) }
  catch (e: any) { fuzzErr.value = e.message }
  finally { fuzzCancelling.value = false }
}
async function genCases() {
  const r = await api.generateCasesFromApis(pid, { auto_code: true, language: genLanguage.value })
  msg.value = '已生成 ' + r.created.length + ' 条用例（含代码），回工作台查看'
}
async function provision() {
  provisioning.value = true
  try { const r = await api.provisionEnv(pid); provSteps.value = r.steps; await checkEnv() }
  catch (e: any) { provSteps.value = [{ name: '自动补齐', ok: false, detail: e.message }] }
  provisioning.value = false
}
const postman = ref(''); const pMsg = ref(''); const pErr = ref(false)
async function importPostman() {
  try {
    const r = await api.importPostman(pid, postman.value)
    pErr.value = false; pMsg.value = '已导入 ' + r.discovered + ' 个接口'; await load()
  } catch (e: any) { pErr.value = true; pMsg.value = e.message }
}
async function checkEnv() { const r = await api.envCheck(pid, { base_url: baseUrl.value }); checks.value = r.checks }
const fuzzBase = ref(''); const fuzzExamples = ref(30); const fuzzRunning = ref(false)
const fuzzErr = ref(''); const fuzzLatest = ref<any>(null)
async function loadFuzz() { try { const r = await api.listApiFuzz(pid); if (r.runs.length) fuzzLatest.value = r.runs[0] } catch { /* 忽略 */ } }
async function runFuzz() {
  fuzzRunning.value = true; fuzzErr.value = ''
  try { fuzzLatest.value = await api.createApiFuzz(pid, { base_url: fuzzBase.value, max_examples: fuzzExamples.value }) }
  catch (e: any) { fuzzErr.value = e.message }
  finally { fuzzRunning.value = false }
}
const recipeName = ref(''); const recipeYaml = ref(''); const recipeSaving = ref(false)
const recipeErr = ref(''); const recipes = ref<any[]>([]); const recipeBusy = ref(0)
async function loadRecipes() { try { recipes.value = (await api.listEnvRecipes(pid)).recipes } catch { recipes.value = [] } }
async function createRecipe() {
  recipeSaving.value = true; recipeErr.value = ''
  try { await api.createEnvRecipe(pid, { name: recipeName.value, compose_yaml: recipeYaml.value }); await loadRecipes() }
  catch (e: any) { recipeErr.value = e.message }
  finally { recipeSaving.value = false }
}
async function recipeAction(row: any, action: string) {
  recipeBusy.value = row.id
  try { await api.envRecipeAction(row.id, action); await loadRecipes() }
  catch (e: any) { recipeErr.value = e.message }
  finally { recipeBusy.value = 0 }
}
onMounted(() => { load(); loadFuzz(); loadRecipes() })
</script>

<style scoped>
.tabs-panel { padding: 8px 22px 22px; }
.split { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr); gap: 26px; }
@media (max-width: 1000px) { .split { grid-template-columns: minmax(0, 1fr); } }
.field { margin-bottom: 16px; }
.field label { display: block; font-size: 12.5px; font-weight: 600; color: var(--ink-2); margin-bottom: 6px; }
.field.inline { display: flex; align-items: center; gap: 12px; }
.field.inline label { margin-bottom: 0; }
.hint { font-size: 12px; color: var(--ink-3); margin: 6px 0 0; line-height: 1.6; }
.actions { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 4px; }
.toolbar { display: flex; align-items: flex-end; gap: 12px; flex-wrap: wrap; }
.list-head { display: flex; align-items: baseline; gap: 10px; margin-bottom: 10px; }
.apilist { display: flex; flex-direction: column; gap: 2px; max-height: 460px; overflow-y: auto; }
.apirow {
  display: grid; grid-template-columns: 62px minmax(0, 1.1fr) minmax(0, 1fr) 74px;
  align-items: center; gap: 10px; padding: 9px 10px; border-radius: 9px;
  transition: background .15s var(--ease);
}
.apirow:hover { background: var(--surface-2); }
.method {
  font-size: 10.5px; font-weight: 700; letter-spacing: .04em; text-align: center;
  padding: 2px 0; border-radius: 5px; background: var(--surface-2); color: var(--ink-2);
}
.method.get { background: var(--brand-soft); color: var(--brand-ink); }
.method.post { background: var(--ok-soft); color: var(--ok-ink); }
.method.put { background: var(--warn-soft); color: var(--warn-ink); }
.method.delete { background: var(--danger-soft); color: var(--danger-ink); }
.apipath { color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.apimain { min-width: 0; }
.apimeta { display: flex; align-items: center; gap: 6px; margin-top: 3px; flex-wrap: wrap; }
.apimeta .chip { font-size: 11px; padding: 1px 7px; }
.loc { font-size: 11px; color: var(--ink-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 300px; }
.scanmeta { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }
.apisum { color: var(--ink-2); font-size: 12.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.apisrc { font-size: 11px; color: var(--ink-3); text-align: right; }
.result-block { margin-top: 18px; padding: 16px; border-radius: 12px; background: var(--surface-2); }
.reciperow {
  display: flex; align-items: center; gap: 12px; padding: 12px; border-radius: 11px;
  background: var(--surface-2); margin-bottom: 8px;
}
.rr-main { flex: 1; min-width: 0; }
.rr-name { font-size: 13.5px; font-weight: 600; display: flex; align-items: center; gap: 8px; }
.rr-sub { font-size: 12px; color: var(--ink-2); margin-top: 2px; }
.rr-note { font-size: 11.5px; margin-top: 2px; }
.rr-act { display: flex; gap: 6px; flex-shrink: 0; }
.checklist { border-radius: 12px; background: var(--surface-2); padding: 6px 16px 12px; margin-bottom: 14px; }
.cl-head { font-size: 11.5px; font-weight: 600; color: var(--ink-3); letter-spacing: .03em; padding: 10px 0 6px; }
.clrow { display: flex; align-items: center; gap: 10px; padding: 7px 0; font-size: 13px; }
.clrow + .clrow { box-shadow: inset 0 1px 0 var(--line-soft); }
.clname { font-weight: 550; min-width: 120px; }
.cldetail { color: var(--ink-2); font-size: 12px; overflow: hidden; text-overflow: ellipsis; }
</style>
