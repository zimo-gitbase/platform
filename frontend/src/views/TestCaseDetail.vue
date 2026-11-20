<template>
  <div v-if="c">
    <PageHeader :title="c.code + ' · ' + c.title" crumb="用例 · 详情" back="/">
      <el-tag size="large" :type="statusType(c.status)">{{ statusLabel(c.status) }}</el-tag>
      <span class="chip">{{ c.kind === 'api' ? '接口' : c.kind === 'ui' ? 'UI' : 'App' }}</span>
      <span class="chip">v{{ c.current_version }}</span>
    </PageHeader>

    <div class="panel spec">
      <div class="specmeta">
        <span class="sm"><i>优先级</i><b class="prio" :class="c.priority?.toLowerCase()">{{ c.priority || 'P2' }}</b></span>
        <span class="sm"><i>类型</i><b>{{ c.kind === 'api' ? '接口' : c.kind === 'ui' ? 'UI' : 'App' }}</b></span>
        <span class="sm"><i>状态</i><b>{{ statusLabel(c.status) }}</b></span>
        <span class="sm"><i>版本</i><b>v{{ c.current_version }}</b></span>
        <span class="sm"><i>作者</i><b>{{ c.author || '—' }}</b></span>
        <span class="sm"><i>来源</i><b>{{ originLabel(c.origin) }}</b></span>
        <span class="sm" v-if="c.tags?.length"><i>标签</i><b>{{ c.tags.join(' / ') }}</b></span>
      </div>
      <div class="specblock">
        <div class="sb-h">前置条件</div>
        <p>{{ c.preconditions || '—' }}</p>
      </div>
      <div class="specblock" v-if="dataChecks.length">
        <div class="sb-h">数据断言（设计）</div>
        <div v-for="(c, i) in dataChecks" :key="i" class="datacheck">
          <span class="mono">{{ c.table }}</span><span>{{ c.assert }}</span>
        </div>
      </div>
      <div class="specblock" v-if="knowledgeRefs.length">
        <div class="sb-h">生成依据（项目知识库）</div>
        <div class="row">
          <span v-for="r in knowledgeRefs" :key="r" class="chip">{{ r }}</span>
        </div>
      </div>
      <div class="specblock">
        <div class="sb-h">测试步骤</div>
        <ol class="steps" v-if="c.steps?.length">
          <li v-for="(s, i) in c.steps" :key="i">
            <span class="snum">{{ i + 1 }}</span>
            <div class="sbody">
              <div class="saction">{{ s.action || s.step || '—' }}</div>
              <div class="sexp">预期：{{ s.expected || s.expect || '—' }}</div>
            </div>
          </li>
        </ol>
        <p v-else class="dim">还没有步骤，建议补「操作 + 预期」后再评审。</p>
      </div>
    </div>

    <div class="cols">
      <div class="side">
        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">测试代码</span><span class="section-sub">{{ c.code_artifacts.length }} 个产物</span></div></div>
          <div v-if="c.code_artifacts.length" class="artifacts">
            <div v-for="a in c.code_artifacts" :key="a.id" class="artifact">
              <span class="aico"><el-icon><Document /></el-icon></span>
              <div class="amain">
                <div class="apath mono">{{ a.file_path }}</div>
                <div class="ameta">v{{ a.current_version }} · {{ statusLabel(a.status) }}</div>
              </div>
              <el-button size="small" type="primary" plain @click="$router.push('/code/' + a.id)">打开代码</el-button>
            </div>
          </div>
          <div v-else class="callout warn">
            <el-icon class="ico"><WarningFilled /></el-icon>
            <span>还没有代码。先在下方填接口路径并「一键生成代码」，执行按钮才会亮。</span>
          </div>

          <div class="genbox">
            <div class="genrow">
              <div class="gfield">
                <label>接口路径</label>
                <el-input v-model="path" placeholder="/api/health/" />
              </div>
              <div class="gfield" style="width:112px">
                <label>方法</label>
                <el-select v-model="method">
                  <el-option label="GET" value="GET" /><el-option label="POST" value="POST" />
                  <el-option label="PUT" value="PUT" /><el-option label="DELETE" value="DELETE" />
                </el-select>
              </div>
            </div>
            <div v-if="c.kind === 'ui' || c.kind === 'api'" class="gfield">
              <label>代码引擎</label>
              <el-select v-model="language" style="width:100%">
                <el-option label="TypeScript · Playwright Test（新引擎）" value="ts" />
                <el-option label="Python · pytest + requests（旧引擎）" value="py" />
              </el-select>
            </div>
            <el-button type="primary" style="width:100%" :loading="genBusy" @click="gen">
              <el-icon><MagicStick /></el-icon>一键生成代码
            </el-button>
            <div v-if="genMsg" class="callout" :class="genErr ? 'danger' : 'plain'" style="margin-top:10px">{{ genMsg }}</div>
            <p class="panel-note" style="margin-top:10px">选 TypeScript 时生成 Playwright 规范文件（UI 为语义定位、接口为状态 / 结构 / 语义三层断言），由 TS 执行服务运行，执行后可下载 trace 回放。</p>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">执行</span></div></div>
          <div class="gfield">
            <label>被测服务地址</label>
            <el-input v-model="baseUrl" placeholder="http://127.0.0.1:8000" @keyup.enter="run" />
          </div>
          <div class="row" style="margin-top:12px">
            <el-button type="success" size="large" :loading="runBusy" :disabled="!c.code_artifacts.length" @click="run" style="flex:1">
              <el-icon><VideoPlay /></el-icon>{{ runBusy ? '执行中…' : '执行（失败自动建 BUG）' }}
            </el-button>
            <el-button :loading="ccBusy" :disabled="!c.code_artifacts.length || !baseUrl" @click="probeConcurrent">
              <el-icon><Connection /></el-icon>并发探测
            </el-button>
            <el-button v-if="lastTsResultId" @click="trace" title="下载本次 Playwright trace"><el-icon><Download /></el-icon>Trace</el-button>
          </div>
          <p v-if="!c.code_artifacts.length" class="panel-note" style="margin-top:8px">生成代码后执行按钮才会亮。</p>

          <div v-if="platformTags.length" class="platbox">
            <div class="sb-h">平台执行（{{ platformTags.join(' / ') }}）</div>
            <el-input v-model="platformRunJson" type="textarea" :rows="5"
                      :placeholder='platformPlaceholder' />
            <div class="row" style="margin-top:8px">
              <el-button type="warning" :loading="platBusy" @click="runPlatform">平台执行</el-button>
              <span class="dim" style="font-size:11.5px">驱动不可用或缺少配置会明确报错，不伪造结果。</span>
            </div>
          </div>

          <pre v-if="runResult" class="out">{{ runResult }}</pre>
        </div>
      </div>

      <div class="side">
        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">来源需求</span><span class="section-sub">{{ c.requirements.length }} 个</span></div></div>
          <div v-if="c.requirements.length" class="linklist">
            <router-link v-for="r in c.requirements" :key="r.id" :to="`/requirement/${r.id}`" class="linkrow">
              <span class="liko"><el-icon><Document /></el-icon></span>
              <div class="limain"><div class="lititle"><span class="mono">{{ r.code }}</span> {{ r.title }}</div>
                <div class="lisub">需求 v{{ r.requirement_version }}</div></div>
              <el-icon class="ligo"><Right /></el-icon>
            </router-link>
          </div>
          <div v-else class="hintbox">未关联需求。可以回工作台建用例时从下拉里选，或进需求详情用智能生成。</div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">关联 BUG</span><span class="section-sub">{{ c.defects.length }} 个</span></div></div>
          <div v-if="c.defects.length" class="linklist">
            <router-link v-for="d in c.defects" :key="d.id" :to="`/defect/${d.id}`" class="linkrow">
              <span class="liko bug"><el-icon><Warning /></el-icon></span>
              <div class="limain"><div class="lititle"><span class="mono">{{ d.code }}</span> {{ d.title }}</div>
                <div class="lisub">{{ statusLabel(d.status) }}</div></div>
              <el-icon class="ligo"><Right /></el-icon>
            </router-link>
          </div>
          <div v-else class="hintbox">暂无 BUG。执行失败会自动生成，并按指纹去重。</div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api, downloadTrace } from '../api'
import { statusType, statusLabel } from '../status'
import PageHeader from '../components/PageHeader.vue'
import { Document, Warning, Right, MagicStick, WarningFilled, VideoPlay, Download } from '@element-plus/icons-vue'

const c = ref<any>(null)
const knowledgeRefs = computed(() => (c.value?.test_data?.knowledge_refs || []) as string[])
const dataChecks = computed(() => (c.value?.test_data?.data_checks || []) as any[])
const platformTags = computed(() => ((c.value?.tags || []) as string[])
  .filter((t: string) => t.startsWith('platform:'))
  .map((t: string) => t.split(':')[1])
  .filter((p: string) => p !== 'web' && p !== 'api'))
const platformRunJson = ref('')
const platBusy = ref(false)
const platformPlaceholder = computed(() => platformTags.value[0] === 'macos'
  ? '{"steps":[{"action":"applescript","script":"return 2+2","expect_contains":"4"}]}'
  : '{"driver":"appium","appium_url":"http://127.0.0.1:4723","platform":"android","capabilities":{"platformName":"Android","deviceName":"Pixel"},"steps":[{"action":"find_text_contains","using":"accessibility id","value":"title","expect":"首页"},{"action":"screenshot"}]}')
async function runPlatform() {
  platBusy.value = true
  try {
    let cfg: any = null
    try { cfg = platformRunJson.value.trim() ? JSON.parse(platformRunJson.value) : null }
    catch { throw new Error('platform_run 必须是合法 JSON') }
    const r = await api.runPlatform(Number(route.params.id), { platform: platformTags.value[0], platform_run: cfg })
    const lines = [`平台执行：${r.platform} / ${r.engine} → ${r.status}`]
    if (r.output) lines.push(r.output)
    if (r.screenshots?.length) lines.push('截图：' + r.screenshots.join('、'))
    if (r.defect) lines.push('已建 BUG：' + r.defect.code)
    runResult.value = lines.join('\n')
    await load()
  } catch (e: any) { runResult.value = '平台执行失败：' + e.message }
  finally { platBusy.value = false }
}
function originLabel(o: string) {
  return ({ manual: '手工创建', discovery: '接口发现', rule: '规则生成', llm: 'AI 生成', unknown: '历史数据' } as any)[o] || o || '—'
} const path = ref('/api/health/'); const method = ref('GET')
const language = ref('py'); const lastTsResultId = ref(0)
const baseUrl = ref(''); const runResult = ref(''); const genMsg = ref(''); const genErr = ref(false)
const genBusy = ref(false); const runBusy = ref(false); const ccBusy = ref(false)
const route = useRoute()
async function load() { c.value = await api.testcase(Number(route.params.id)) }
async function gen() {
  genErr.value = false; genMsg.value = ''; genBusy.value = true
  try { await api.generateCode(Number(route.params.id), { method: method.value, path: path.value, language: language.value }); genMsg.value = '代码已生成，可以执行了'; await load() }
  catch (e: any) { genErr.value = true; genMsg.value = e.message }
  finally { genBusy.value = false }
}
async function trace() {
  try { await downloadTrace(lastTsResultId.value) }
  catch (e: any) { runResult.value = 'Trace 下载失败：' + e.message }
}
async function run() {
  runResult.value = ''; lastTsResultId.value = 0; runBusy.value = true
  try {
    const r = await api.runTestcase(Number(route.params.id), baseUrl.value)
    const lines = ['执行结果：' + r.status + '（用例 v' + r.testcase_version + '，代码 v' + r.code_version + '，引擎 ' + (r.engine || 'pytest') + '）']
    if (r.engine === 'playwright-ts' && r.result_id) lastTsResultId.value = r.result_id
    if (r.flaky_note) lines.push('🎲 ' + r.flaky_note)
    if (r.attribution) lines.push('归因：' + r.attribution.category + '（' + Math.round((r.attribution.confidence || 0) * 100) + '%）· ' + (r.attribution.reason || ''))
    if (r.environment_note) lines.push(r.environment_note)
    for (const d of (r.data_checks || [])) {
      lines.push(`数据断言 ${d.table}：${d.passed ? '通过' : '未通过'}` + (d.error ? '（' + d.error + '）' : (d.row_count !== undefined ? '（行数 ' + d.row_count + '）' : '')))
    }
    if (r.defect) lines.push('已自动生成 BUG：' + r.defect.code + (r.defect.created ? '（新建）' : '（与历史失败为同一缺陷，已去重）'))
    if (r.status === 'skipped') lines.push('说明：运行环境缺少依赖被跳过，属环境问题，未建 BUG。装好依赖后重新执行。')
    runResult.value = lines.join('\n')
    await load()
  } catch (e: any) { runResult.value = '执行没有成功：' + e.message }
  finally { runBusy.value = false }
}
async function probeConcurrent() {
  ccBusy.value = true
  try {
    const r = await api.runConcurrent(Number(route.params.id), baseUrl.value, 5)
    const lines = [`并发探测 ${r.method} ${r.path} × ${r.n}`,
      `状态码：${(r.statuses || []).join('、')}；不同响应体：${r.distinct_bodies}；平均 ${r.avg_ms}ms / 最慢 ${r.max_ms}ms`]
    if (r.signals?.length) lines.push('信号：' + r.signals.join('；'))
    lines.push(r.idempotent_hint ? '判定：写接口并发响应一致（仍需数据断言确认无重复写入）' : '判定：需要人工复核（状态不一致或多响应）')
    runResult.value = lines.join('\n')
  } catch (e: any) { runResult.value = '并发探测失败：' + e.message }
  finally { ccBusy.value = false }
}
onMounted(load)
</script>

<style scoped>
.spec { margin-bottom: 18px; }
.specmeta { display: flex; flex-wrap: wrap; gap: 22px; padding-bottom: 14px; border-bottom: 1px solid var(--line-soft); }
.sm { display: flex; flex-direction: column; gap: 2px; }
.sm i { font-style: normal; font-size: 11px; color: var(--ink-3); }
.sm b { font-size: 13.5px; font-weight: 600; }
.prio.p0 { color: var(--danger); } .prio.p1 { color: var(--warn-ink); }
.specblock { margin-top: 14px; }
.sb-h { font-size: 11.5px; font-weight: 650; color: var(--ink-3); letter-spacing: .03em; margin-bottom: 6px; }
.specblock p { margin: 0; font-size: 13px; color: var(--ink-2); line-height: 1.7; }
.platbox { margin-top: 14px; padding-top: 12px; box-shadow: inset 0 1px 0 var(--line-soft); }
.datacheck { display: flex; gap: 10px; font-size: 12.5px; color: var(--ink-2); padding: 3px 0; }
.datacheck .mono { color: var(--brand-ink); }
.steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.steps li { display: flex; gap: 10px; align-items: flex-start; }
.snum { width: 20px; height: 20px; border-radius: 6px; background: var(--brand-soft); color: var(--brand-ink); font-size: 11px; font-weight: 700; display: grid; place-items: center; flex-shrink: 0; }
.saction { font-size: 13.5px; color: var(--ink); }
.sexp { font-size: 12.5px; color: var(--ink-3); margin-top: 2px; }
.cols { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap: 18px; align-items: start; }
@media (max-width: 1080px) { .cols { grid-template-columns: minmax(0, 1fr); } }
.side { display: flex; flex-direction: column; gap: 18px; }
.artifacts { display: flex; flex-direction: column; gap: 8px; }
.artifact { display: flex; align-items: center; gap: 10px; padding: 10px 12px; border-radius: 10px; background: var(--surface-2); }
.aico { width: 30px; height: 30px; border-radius: 8px; display: grid; place-items: center; background: var(--brand-soft); color: var(--brand); flex-shrink: 0; }
.amain { flex: 1; min-width: 0; }
.apath { font-size: 12.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ameta { font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.genbox { margin-top: 16px; padding-top: 16px; box-shadow: inset 0 1px 0 var(--line-soft); }
.genrow { display: flex; gap: 10px; }
.gfield { margin-bottom: 12px; flex: 1; min-width: 0; }
.gfield label { display: block; font-size: 12.5px; font-weight: 600; color: var(--ink-2); margin-bottom: 6px; }
.linklist { display: flex; flex-direction: column; gap: 2px; }
.linkrow { display: flex; align-items: center; gap: 10px; padding: 9px 10px; border-radius: 9px; color: var(--ink); transition: background .15s var(--ease); }
.linkrow:hover { background: var(--surface-2); }
.linkrow:hover .ligo { opacity: 1; transform: none; }
.liko { width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center; flex-shrink: 0; background: var(--brand-soft); color: var(--brand); }
.liko.bug { background: var(--danger-soft); color: var(--danger); }
.limain { flex: 1; min-width: 0; }
.lititle { font-size: 13px; font-weight: 550; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lisub { font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.ligo { color: var(--ink-4); opacity: 0; transform: translateX(-3px); transition: all .18s var(--ease); }
.hintbox { padding: 12px 14px; border-radius: 10px; background: var(--surface-2); font-size: 12.5px; color: var(--ink-3); }
</style>
