<template>
  <div v-if="c">
    <div class="page-title">🧪 {{ c.code }} {{ c.title }}</div>
    <div class="page-sub">
      类型 {{ c.kind }} · 状态 <el-tag size="small" :type="statusType(c.status)">{{ statusLabel(c.status) }}</el-tag> · 当前版本 v{{ c.current_version }}
    </div>
    <el-row :gutter="16">
      <el-col :span="11">
        <el-card>
          <h3>📌 来源需求</h3>
          <div v-for="r in c.requirements" :key="r.id">
            <router-link :to="`/requirement/${r.id}`">{{ r.code }} {{ r.title }}</router-link>（需求 v{{ r.requirement_version }}）
          </div>
          <p v-if="!c.requirements.length" style="color:#80868b">未关联需求，可回工作台在建用例时从下拉里选。</p>
          <h3>🐞 关联 BUG</h3>
          <div v-for="d in c.defects" :key="d.id">
            <router-link :to="`/defect/${d.id}`">{{ d.code }} {{ d.title }}</router-link>（{{ d.status }}）
          </div>
          <p v-if="!c.defects.length" style="color:#80868b">暂无 BUG，执行失败会自动生成。</p>
        </el-card>
      </el-col>
      <el-col :span="13">
        <el-card>
          <h3>💻 测试代码（一键生成 / 查看 / 编辑）</h3>
          <div v-for="a in c.code_artifacts" :key="a.id" style="margin:4px 0">
            <span class="mono">{{ a.file_path }}</span> · v{{ a.current_version }} · {{ a.status }}
            <router-link :to="`/code/${a.id}`" style="margin-left:8px">打开代码</router-link>
          </div>
          <p v-if="!c.code_artifacts.length" style="color:#d93025">还没有代码：先填接口路径，点「一键生成代码」，然后才能执行。</p>
          <div style="margin-top:12px">
            <el-input v-model="path" placeholder="接口路径 如 /api/health/" style="width:230px" />
            <el-select v-model="method" style="width:105px">
              <el-option label="GET" value="GET" /><el-option label="POST" value="POST" />
              <el-option label="PUT" value="PUT" /><el-option label="DELETE" value="DELETE" />
            </el-select>
            <el-select v-if="c.kind === 'ui' || c.kind === 'api'" v-model="language" style="width:210px">
              <el-option label="Python（pytest · 旧引擎）" value="py" />
              <el-option label="TypeScript（Playwright Test · 新引擎）" value="ts" />
            </el-select>
            <el-button type="primary" @click="gen">一键生成代码</el-button>
            <span v-if="genMsg" :class="{ err: genErr }" style="margin-left:8px">{{ genMsg }}</span>
          </div>
          <p v-if="c.kind === 'ui' || c.kind === 'api'" style="color:#80868b">选 TypeScript 时生成 Playwright 规范文件（UI 为语义定位、接口为状态/结构/语义三层断言），由 TS 执行服务运行（需后端配置 EXECUTOR_TS_URL），执行后可下载 trace 回放。</p>
          <h3 style="margin-top:20px">▶️ 执行</h3>
          <el-input v-model="baseUrl" placeholder="被测服务地址 如 http://127.0.0.1:8000" style="width:300px" />
          <el-button type="success" @click="run" :disabled="!c.code_artifacts.length">执行（失败自动建 BUG）</el-button>
          <el-button v-if="lastTsResultId" @click="trace">⬇ 下载执行 Trace</el-button>
          <p v-if="!c.code_artifacts.length" style="color:#80868b">生成代码后执行按钮才会亮。</p>
          <pre v-if="runResult" class="mono out">{{ runResult }}</pre>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api, downloadTrace } from '../api'
import { statusType, statusLabel } from '../status'
const c = ref<any>(null); const path = ref('/api/health/'); const method = ref('GET')
const language = ref('py'); const lastTsResultId = ref(0)
const baseUrl = ref(''); const runResult = ref(''); const genMsg = ref(''); const genErr = ref(false)
const route = useRoute()
async function load() { c.value = await api.testcase(Number(route.params.id)) }
async function gen() {
  genErr.value = false; genMsg.value = ''
  try { await api.generateCode(Number(route.params.id), { method: method.value, path: path.value, language: language.value }); genMsg.value = '代码已生成，可以执行了'; await load() }
  catch (e: any) { genErr.value = true; genMsg.value = e.message }
}
async function trace() {
  try { await downloadTrace(lastTsResultId.value) }
  catch (e: any) { runResult.value = 'Trace 下载失败：' + e.message }
}
async function run() {
  runResult.value = ''; lastTsResultId.value = 0
  try {
    const r = await api.runTestcase(Number(route.params.id), baseUrl.value)
    let text = '执行结果：' + r.status + '（用例 v' + r.testcase_version + '，代码 v' + r.code_version + '，引擎 ' + (r.engine || 'pytest') + '）'
    if (r.engine === 'playwright-ts' && r.result_id) lastTsResultId.value = r.result_id
    if (r.flaky_note) text += '\n🎲 ' + r.flaky_note
    if (r.defect) text += '\n已自动生成 BUG：' + r.defect.code + (r.defect.created ? '（新建）' : '（与历史失败为同一缺陷，已去重）')
    if (r.status === 'skipped') text += '\n说明：运行环境缺少依赖被跳过，属环境问题，未建 BUG。装好依赖后重新执行。'
    runResult.value = text
    await load()
  } catch (e: any) { runResult.value = '执行没有成功：' + e.message }
}
onMounted(load)
</script>
<style scoped>
.out { background: #f8f9fa; border-radius: 8px; padding: 10px 12px; white-space: pre-wrap; margin-top: 10px; }
</style>
