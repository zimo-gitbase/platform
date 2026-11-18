<template>
  <div>
    <PageHeader crumb="PLATFORM · DISCOVERY" title="接口发现与环境自检" sub="粘贴 OpenAPI 文档（JSON）或被测项目源码片段，自动解析接口清单，再一键生成接口用例和代码。页面下方可做环境自检。" />
    <el-card>
      <el-form label-width="90px">
        <el-form-item label="OpenAPI">
          <el-input v-model="openapi" type="textarea" :rows="6" placeholder='{"paths": {"/users": {"get": {"summary": "用户列表"}}}}' />
        </el-form-item>
        <el-form-item label="源码片段">
          <el-input v-model="source" type="textarea" :rows="5" placeholder="@app.get('/orders') 或 Django path('orders/', ...)" />
        </el-form-item>
        <el-form-item label="代码引擎">
          <el-select v-model="genLanguage" style="width:230px">
            <el-option label="TypeScript（Playwright · 三层断言）" value="ts" />
            <el-option label="Python（pytest+requests · 旧）" value="py" />
          </el-select>
          <span class="dim" style="margin-left:8px">TS 接口用例带状态/结构/语义三层断言，由 TS 执行服务运行；OpenAPI 里声明的响应字段会生成结构校验。</span>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="runDiscover">开始发现</el-button>
          <el-button type="success" @click="genCases" :disabled="!apis.length">由发现接口生成用例+代码</el-button>
          <span v-if="msg" style="margin-left:10px">{{ msg }}</span>
        </el-form-item>
      </el-form>
    </el-card>
    <el-alert v-if="contractInfo && contractInfo.changed" style="margin-top:14px"
      :type="contractInfo.breaking.length ? 'error' : 'success'" :closable="false" show-icon>
      <template #title>契约快照 v{{ contractInfo.version_no }} 已保存<template v-if="contractInfo.breaking.length">，检出 {{ contractInfo.breaking.length }} 处破坏性变更</template></template>
      <div v-for="b in contractInfo.breaking" :key="b.text">⛔ {{ b.text }}</div>
      <div v-for="c in contractInfo.compatible" :key="c.text" class="dim">＋ {{ c.text }}</div>
      <div v-if="contractInfo.affected_cases && contractInfo.affected_cases.length" style="margin-top:4px">
        受影响用例：<span v-for="a in contractInfo.affected_cases" :key="a.case_id" style="margin-right:10px">{{ a.code }}（{{ a.reason }}）</span>
      </div>
    </el-alert>
    <el-card class="section" v-if="contract && contract.snapshots.length">
      <div class="page-title" style="font-size:16px">📜 契约快照（轻量契约层）</div>
      <p class="dim">每次导入 OpenAPI 自动存一版快照并与上一版比对：删接口、删响应字段、改字段类型会被判为破坏性变更并定位受影响用例。</p>
      <el-table :data="contract.snapshots" size="small" style="margin-top:8px">
        <el-table-column prop="version_no" label="版本" width="80" />
        <el-table-column prop="endpoints" label="接口数" width="90" />
        <el-table-column prop="created_at" label="保存时间" />
      </el-table>
      <div v-if="contract.latest_diff && contract.latest_diff.breaking.length" style="margin-top:8px">
        <div v-for="b in contract.latest_diff.breaking" :key="b.text" style="color:#d93025">⛔ {{ b.text }}</div>
      </div>
    </el-card>
    <el-card class="section">
      <div class="page-title" style="font-size:16px">🎲 接口 Fuzz（属性化测试）</div>
      <p class="dim">用最近一份契约快照驱动 Schemathesis，对真实服务自动生成边界/异常输入并校验状态码与响应结构（属性化测试）。目标须命中白名单或为本机/内网；失败里只有 5xx 崩溃类自动建缺陷，其余进报告分诊。需要先导入过一次 OpenAPI 生成快照。</p>
      <el-form :inline="true" style="margin-top:6px">
        <el-form-item label="被测地址"><el-input v-model="fuzzBase" placeholder="http://127.0.0.1:8000" style="width:260px" /></el-form-item>
        <el-form-item label="每接口样例"><el-input-number v-model="fuzzExamples" :min="1" :max="200" /></el-form-item>
        <el-form-item><el-button type="primary" :loading="fuzzRunning" @click="runFuzz">开始 Fuzz</el-button></el-form-item>
      </el-form>
      <span v-if="fuzzErr" style="color:#dc2626">{{ fuzzErr }}</span>
      <div v-if="fuzzLatest" style="margin-top:6px">
        <p>状态：<el-tag size="small" :type="fuzzLatest.status === 'passed' ? 'success' : fuzzLatest.status === 'skipped' ? 'info' : 'danger'">{{ fuzzLatest.status }}</el-tag>
          <span style="margin-left:8px">快照 v{{ fuzzLatest.spec_version }} · 检查 {{ fuzzLatest.summary.tests || 0 }} · 失败 {{ fuzzLatest.summary.failures || 0 }}</span>
          <span v-if="fuzzLatest.defect_codes.length" style="margin-left:8px;color:#d93025">5xx 已建缺陷：{{ fuzzLatest.defect_codes.join('、') }}</span></p>
        <p class="dim">{{ fuzzLatest.note }}</p>
        <el-table :data="fuzzLatest.failures" size="small" v-if="fuzzLatest.failures.length">
          <el-table-column prop="endpoint" label="接口" min-width="200" />
          <el-table-column prop="check" label="检查" min-width="180" />
          <el-table-column prop="message" label="信息" min-width="260" />
        </el-table>
      </div>
    </el-card>
    <el-card class="section">
      <div class="page-title" style="font-size:16px">🏗️ 临时环境配方</div>
      <p class="dim">一份 docker-compose 描述一个可一键拉起/销毁的临时被测环境（被测系统 + 数据库 + 网关等）。以项目命名空间隔离，销毁默认保留数据卷。需要后端所在机器装有 Docker 且守护进程在运行；没有 Docker 时会明确提示，不会假装已启动。</p>
      <el-form label-width="80px" style="max-width:820px">
        <el-form-item label="配方名"><el-input v-model="recipeName" placeholder="如：冒烟环境（web+db）" /></el-form-item>
        <el-form-item label="compose"><el-input v-model="recipeYaml" type="textarea" :rows="6" placeholder="services:&#10;  web:&#10;    image: nginx:alpine&#10;    ports: [&quot;18080:80&quot;]" /></el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="recipeSaving" @click="createRecipe">保存配方</el-button>
          <span v-if="recipeErr" style="color:#dc2626;margin-left:10px">{{ recipeErr }}</span>
        </el-form-item>
      </el-form>
      <el-table :data="recipes" size="small" v-if="recipes.length">
        <el-table-column prop="name" label="配方" min-width="150" />
        <el-table-column label="服务" min-width="160"><template #default="s">{{ s.row.services.join('、') }}</template></el-table-column>
        <el-table-column label="状态" width="110"><template #default="s"><el-tag size="small" :type="s.row.status === 'running' ? 'success' : s.row.status === 'idle' ? 'info' : 'warning'">{{ s.row.status }}</el-tag></template></el-table-column>
        <el-table-column prop="last_note" label="说明" min-width="220" />
        <el-table-column label="操作" width="190">
          <template #default="s">
            <el-button size="small" type="success" :loading="recipeBusy === s.row.id" @click="recipeAction(s.row, 'up')">拉起</el-button>
            <el-button size="small" type="danger" :loading="recipeBusy === s.row.id" @click="recipeAction(s.row, 'down')">销毁</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
    <el-card class="section" v-if="apis.length">
      <div class="page-title" style="font-size:16px">已发现接口（{{ apis.length }}）</div>
      <el-table :data="apis" size="small" style="margin-top:8px">
        <el-table-column prop="method" label="方法" width="90" />
        <el-table-column prop="path" label="路径" />
        <el-table-column prop="summary" label="说明" />
        <el-table-column prop="source" label="来源" width="110" />
      </el-table>
    </el-card>
    <el-card class="section">
      <div class="page-title" style="font-size:16px">🩺 环境自检</div>
      <el-form :inline="true" style="margin-top:10px">
        <el-form-item label="被测地址"><el-input v-model="baseUrl" placeholder="http://127.0.0.1:9000" style="width:260px" /></el-form-item>
        <el-button @click="checkEnv">开始自检</el-button>
        <el-button type="primary" @click="provision" :loading="provisioning">自动补齐环境（缺什么装什么）</el-button>
      </el-form>
      <table class="plain" v-if="provSteps.length">
        <tr><th>补齐步骤</th><th>结果</th><th>说明</th></tr>
        <tr v-for="s in provSteps" :key="s.name">
          <td>{{ s.name }}</td>
          <td><el-tag size="small" :type="s.ok ? 'success' : 'danger'">{{ s.ok ? '完成' : '失败' }}</el-tag></td>
          <td class="mono">{{ s.detail }}</td>
        </tr>
      </table>
      <table class="plain" v-if="checks.length">
        <tr><th>检查项</th><th>结果</th><th>说明</th></tr>
        <tr v-for="c in checks" :key="c.name">
          <td>{{ c.name }}</td>
          <td><el-tag size="small" :type="c.ok ? 'success' : 'danger'">{{ c.ok ? '正常' : '异常' }}</el-tag></td>
          <td>{{ c.note || '' }}</td>
        </tr>
      </table>
    </el-card>
    <el-card style="margin-top:16px">
      <div class="page-title" style="font-size:16px">导入 Postman 集合</div>
      <p class="dim">把 Postman 导出的 Collection v2 JSON 粘贴进来，接口会进入上方清单，之后可一键生成用例。</p>
      <el-input v-model="postman" type="textarea" :rows="5" placeholder='{"info": {...}, "item": [...]}' />
      <div style="margin-top:10px"><el-button @click="importPostman">导入集合</el-button></div>
      <div v-if="pMsg" :class="{ err: pErr }" style="margin-top:8px">{{ pMsg }}</div>
    </el-card>
  </div>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import PageHeader from '../components/PageHeader.vue'
const route = useRoute(); const pid = Number(route.params.projectId)
const openapi = ref(''); const source = ref(''); const apis = ref<any[]>([])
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
