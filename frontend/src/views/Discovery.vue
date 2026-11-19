<template>
  <div>
    <PageHeader crumb="准备资产 · 接口发现" title="接口发现"
      sub="粘贴 OpenAPI 文档或源码片段，自动解析出接口清单，再一键生成接口用例与代码。契约快照会盯住破坏性变更，Fuzz 会自己造边界输入。">
      <span class="chip" v-if="apis.length"><el-icon><Connection /></el-icon>已发现 {{ apis.length }} 个接口</span>
    </PageHeader>

    <div class="panel tabs-panel">
      <el-tabs v-model="tab">
        <!-- ============ 发现 ============ -->
        <el-tab-pane label="接口发现" name="discover">
          <div class="split">
            <div class="split-form">
              <div class="field">
                <label>OpenAPI 文档（JSON）</label>
                <el-input v-model="openapi" type="textarea" :rows="7"
                          placeholder='{"paths": {"/users": {"get": {"summary": "用户列表"}}}}' />
                <p class="hint">从 Swagger 导出或直接粘贴 openapi.json 内容。</p>
              </div>
              <div class="field">
                <label>或：被测项目源码片段</label>
                <el-input v-model="source" type="textarea" :rows="5"
                          placeholder="@app.get('/orders') 或 Django path('orders/', ...)" />
              </div>
              <div class="field">
                <label>或：扫描服务端代码目录（多语言多框架）</label>
                <div class="row" style="gap:8px">
                  <el-input v-model="scanPath" placeholder="/Users/mac/projects/your-app" style="flex:1" @keyup.enter="runScan" />
                  <el-button :loading="scanning" @click="runScan"><el-icon><FolderOpened /></el-icon>扫描目录</el-button>
                </div>
                <p class="hint">只读扫描，支持 Flask/FastAPI/Django、Express/Koa/Fastify/Nest、Spring、Gin/Echo、Laravel、Rails、ASP.NET、Actix 等。</p>
                <div v-if="scanMeta" class="scanmeta">
                  <span class="chip">扫描 {{ scanMeta.files_scanned }} 个文件</span>
                  <span class="chip" v-for="(n, f) in scanMeta.frameworks" :key="f">{{ f }} · {{ n }}</span>
                  <span class="chip">{{ scanMeta.duration_ms }}ms</span>
                </div>
              </div>
              <div class="field inline">
                <label>代码引擎</label>
                <el-select v-model="genLanguage" style="width:250px">
                  <el-option label="TypeScript（Playwright · 三层断言）" value="ts" />
                  <el-option label="Python（pytest + requests · 旧引擎）" value="py" />
                </el-select>
              </div>
              <p class="hint" style="margin-top:-6px">TS 接口用例带状态 / 结构 / 语义三层断言，由 TS 执行服务运行；OpenAPI 里声明的响应字段会生成结构校验。</p>
              <div class="actions">
                <el-button type="primary" @click="runDiscover"><el-icon><Search /></el-icon>开始发现</el-button>
                <el-button type="success" :disabled="!apis.length" @click="genCases"><el-icon><MagicStick /></el-icon>由发现接口生成用例</el-button>
              </div>
              <div v-if="msg" class="callout" style="margin-top:14px"><el-icon class="ico"><CircleCheck /></el-icon>{{ msg }}</div>
            </div>

            <div class="split-list">
              <div class="list-head">
                <span class="section-title">已发现接口</span>
                <span class="section-sub">{{ apis.length ? apis.length + ' 个' : '等待发现' }}</span>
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
                <div class="t">还没有接口</div>
                <div class="d">左侧粘贴 OpenAPI 或源码，点「开始发现」。</div>
              </div>
            </div>
          </div>
        </el-tab-pane>

        <!-- ============ 契约 ============ -->
        <el-tab-pane label="契约快照" name="contract">
          <div v-if="contractInfo" class="callout" :class="contractInfo.breaking.length ? 'danger' : 'plain'" style="margin-bottom:16px">
            <el-icon class="ico"><WarningFilled v-if="contractInfo.breaking.length" /><CircleCheck v-else /></el-icon>
            <div>
              <b>契约快照 v{{ contractInfo.version_no }} 已保存<template v-if="contractInfo.breaking.length">，检出 {{ contractInfo.breaking.length }} 处破坏性变更</template></b>
              <div v-for="b in contractInfo.breaking" :key="b.text">⛔ {{ b.text }}</div>
              <div v-for="c in contractInfo.compatible" :key="c.text" class="dim">＋ {{ c.text }}</div>
              <div v-if="contractInfo.affected_cases?.length" style="margin-top:4px">
                受影响用例：<span v-for="a in contractInfo.affected_cases" :key="a.case_id" class="chip" style="margin-right:6px">{{ a.code }}（{{ a.reason }}）</span>
              </div>
            </div>
          </div>
          <template v-if="contract && contract.snapshots.length">
            <p class="panel-note" style="margin-bottom:12px">每次导入 OpenAPI 自动存一版快照并与上一版比对：删接口、删响应字段、改字段类型会被判为破坏性变更并定位受影响用例。</p>
            <el-table :data="contract.snapshots" size="small">
              <el-table-column label="版本" width="92"><template #default="s"><span class="chip">v{{ s.row.version_no }}</span></template></el-table-column>
              <el-table-column prop="endpoints" label="接口数" width="100" />
              <el-table-column prop="created_at" label="保存时间" />
            </el-table>
            <div v-if="contract.latest_diff?.breaking.length" class="callout danger" style="margin-top:14px">
              <el-icon class="ico"><WarningFilled /></el-icon>
              <div><div v-for="b in contract.latest_diff.breaking" :key="b.text">⛔ {{ b.text }}</div></div>
            </div>
          </template>
          <div v-else class="empty">
            <div class="art"><el-icon :size="22"><Document /></el-icon></div>
            <div class="t">还没有契约快照</div>
            <div class="d">到「接口发现」导入一次 OpenAPI，这里会自动生成第一版快照。</div>
          </div>
        </el-tab-pane>

        <!-- ============ Fuzz ============ -->
        <el-tab-pane label="接口 Fuzz" name="fuzz">
          <div class="callout plain" style="margin-bottom:16px">
            <el-icon class="ico"><InfoFilled /></el-icon>
            <span>用最近一份契约快照驱动 Schemathesis，对真实服务自动生成边界 / 异常输入并校验状态码与响应结构。目标须命中白名单或为本机 / 内网；失败里只有 5xx 崩溃类自动建缺陷，其余进报告分诊。</span>
          </div>
          <div class="toolbar">
            <div class="field" style="margin:0;flex:1;max-width:340px">
              <label>被测地址</label>
              <el-input v-model="fuzzBase" placeholder="http://127.0.0.1:8000" />
            </div>
            <div class="field" style="margin:0">
              <label>每接口样例</label>
              <el-input-number v-model="fuzzExamples" :min="1" :max="200" />
            </div>
            <el-button type="primary" :loading="fuzzRunning" @click="runFuzz"><el-icon><VideoPlay /></el-icon>开始 Fuzz</el-button>
            <el-button v-if="fuzzLatest && fuzzLatest.status === 'running'" type="warning" plain :loading="fuzzCancelling" @click="cancelFuzz">取消</el-button>
          </div>
          <div v-if="fuzzErr" class="callout danger" style="margin-top:12px"><el-icon class="ico"><WarningFilled /></el-icon>{{ fuzzErr }}</div>
          <div v-if="fuzzLatest" class="result-block">
            <div class="row" style="gap:12px;margin-bottom:10px">
              <el-tag :type="fuzzLatest.status === 'passed' ? 'success' : fuzzLatest.status === 'skipped' ? 'info' : 'danger'">{{ fuzzLatest.status }}</el-tag>
              <span class="chip">快照 v{{ fuzzLatest.spec_version }}</span>
              <span class="ink2">检查 <b>{{ fuzzLatest.summary.tests || 0 }}</b> · 失败 <b>{{ fuzzLatest.summary.failures || 0 }}</b></span>
              <span v-if="fuzzLatest.defect_codes.length" class="err">5xx 已建缺陷：{{ fuzzLatest.defect_codes.join('、') }}</span>
            </div>
            <p class="panel-note" v-if="fuzzLatest.note">{{ fuzzLatest.note }}</p>
            <el-table :data="fuzzLatest.failures" size="small" v-if="fuzzLatest.failures.length" style="margin-top:10px">
              <el-table-column prop="endpoint" label="接口" min-width="200"><template #default="s"><span class="mono">{{ s.row.endpoint }}</span></template></el-table-column>
              <el-table-column prop="check" label="检查" min-width="180" />
              <el-table-column prop="message" label="信息" min-width="260" />
            </el-table>
          </div>
        </el-tab-pane>

        <!-- ============ 临时环境 ============ -->
        <el-tab-pane label="临时环境" name="env">
          <div class="callout plain" style="margin-bottom:16px">
            <el-icon class="ico"><Box /></el-icon>
            <span>一份 docker-compose 描述一个可一键拉起 / 销毁的临时被测环境。以项目命名空间隔离，销毁默认保留数据卷。需要后端机器装有 Docker 且守护在运行，没有时会明确提示。</span>
          </div>
          <div class="split">
            <div class="split-form">
              <div class="field"><label>配方名</label><el-input v-model="recipeName" placeholder="如：冒烟环境（web+db）" /></div>
              <div class="field">
                <label>docker-compose</label>
                <el-input v-model="recipeYaml" type="textarea" :rows="8"
                          placeholder="services:&#10;  web:&#10;    image: nginx:alpine&#10;    ports: [&quot;18080:80&quot;]" />
              </div>
              <div class="actions">
                <el-button type="primary" :loading="recipeSaving" @click="createRecipe">保存配方</el-button>
              </div>
              <div v-if="recipeErr" class="callout danger" style="margin-top:12px">{{ recipeErr }}</div>
            </div>
            <div class="split-list">
              <div class="list-head"><span class="section-title">配方列表</span><span class="section-sub">{{ recipes.length }} 份</span></div>
              <div v-for="r in recipes" :key="r.id" class="reciperow">
                <div class="rr-main">
                  <div class="rr-name">{{ r.name }} <el-tag size="small" :type="r.status === 'running' ? 'success' : r.status === 'idle' ? 'info' : 'warning'">{{ r.status }}</el-tag></div>
                  <div class="rr-sub">{{ r.services.join('、') }}</div>
                  <div class="rr-note dim" v-if="r.last_note">{{ r.last_note }}</div>
                </div>
                <div class="rr-act">
                  <el-button size="small" type="success" :loading="recipeBusy === r.id" @click="recipeAction(r, 'up')">拉起</el-button>
                  <el-button size="small" type="danger" plain :loading="recipeBusy === r.id" @click="recipeAction(r, 'down')">销毁</el-button>
                </div>
              </div>
              <div v-if="!recipes.length" class="empty"><div class="t">还没有配方</div><div class="d">左侧贴一份 compose 保存即可。</div></div>
            </div>
          </div>
        </el-tab-pane>

        <!-- ============ 环境自检 ============ -->
        <el-tab-pane label="环境自检" name="check">
          <div class="toolbar" style="margin-bottom:16px">
            <div class="field" style="margin:0;flex:1;max-width:340px">
              <label>被测地址</label>
              <el-input v-model="baseUrl" placeholder="http://127.0.0.1:9000" />
            </div>
            <el-button @click="checkEnv"><el-icon><FirstAidKit /></el-icon>开始自检</el-button>
            <el-button type="primary" :loading="provisioning" @click="provision"><el-icon><MagicStick /></el-icon>自动补齐环境</el-button>
          </div>
          <div v-if="provSteps.length" class="checklist">
            <div class="cl-head">补齐步骤</div>
            <div v-for="s in provSteps" :key="s.name" class="clrow">
              <el-tag size="small" :type="s.ok ? 'success' : 'danger'">{{ s.ok ? '完成' : '失败' }}</el-tag>
              <span class="clname">{{ s.name }}</span>
              <span class="mono cldetail">{{ s.detail }}</span>
            </div>
          </div>
          <div v-if="checks.length" class="checklist">
            <div class="cl-head">检查项</div>
            <div v-for="c in checks" :key="c.name" class="clrow">
              <el-tag size="small" :type="c.ok ? 'success' : 'danger'">{{ c.ok ? '正常' : '异常' }}</el-tag>
              <span class="clname">{{ c.name }}</span>
              <span class="cldetail dim">{{ c.note || '' }}</span>
            </div>
          </div>
          <div v-if="!provSteps.length && !checks.length" class="empty">
            <div class="art"><el-icon :size="22"><FirstAidKit /></el-icon></div>
            <div class="t">还没有自检记录</div>
            <div class="d">填被测地址后点「开始自检」；缺依赖时可以一键补齐。</div>
          </div>
        </el-tab-pane>

        <!-- ============ Postman ============ -->
        <el-tab-pane label="Postman 导入" name="postman">
          <p class="panel-note" style="margin-bottom:12px">把 Postman 导出的 Collection v2 JSON 粘贴进来，接口会进入「接口发现」清单，之后可一键生成用例。</p>
          <el-input v-model="postman" type="textarea" :rows="10" placeholder='{"info": {...}, "item": [...]}' />
          <div class="actions" style="margin-top:12px"><el-button type="primary" @click="importPostman">导入集合</el-button></div>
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
