<template>
  <div>
    <PageHeader crumb="执行与验证 · 安全扫描" title="安全扫描"
      sub="授权白名单内、非破坏性检查。基础扫描查响应头与版本泄露；深度扫描接五个引擎，按指纹去重，只有「新增高危」自动建缺陷。">
      <span class="chip" v-if="latestRun"><el-icon><Lock /></el-icon>高危 {{ latestRun.counts.high }} · 中危 {{ latestRun.counts.medium }}</span>
    </PageHeader>

    <div class="panel tabs-panel">
      <el-tabs v-model="tab">
        <!-- 基础 -->
        <el-tab-pane label="基础扫描" name="basic">
          <div class="callout plain" style="margin-bottom:16px">
            <el-icon class="ico"><InfoFilled /></el-icon>
            <span>公网域名需先加入项目白名单；本机与内网测试地址默认允许。这类检查很轻，适合每次上线前跑一遍。</span>
          </div>
          <div class="toolbar">
            <div class="field" style="margin:0;flex:1;max-width:380px">
              <label>目标地址</label>
              <el-input v-model="baseUrl" placeholder="http://127.0.0.1:9000" @keyup.enter="scan" />
            </div>
            <el-button type="primary" @click="scan"><el-icon><Search /></el-icon>开始扫描</el-button>
          </div>
          <div v-if="err" class="callout danger" style="margin-top:12px">{{ err }}</div>
          <div class="whatchecks">
            <div class="wc-title">基础扫描会查什么</div>
            <div class="wc-grid">
              <div class="wc"><span class="wcn">01</span><b>安全响应头</b><i>缺 CSP / HSTS / X-Frame-Options 等，属于最常见的低门槛问题</i></div>
              <div class="wc"><span class="wcn">02</span><b>版本信息泄露</b><i>Server / X-Powered-By 暴露具体版本，便于攻击者选利用链</i></div>
              <div class="wc"><span class="wcn">03</span><b>HTTPS 与跳转</b><i>明文入口、缺少强制跳转与缓存策略</i></div>
            </div>
            <p class="panel-note">发现的问题只做记录与提示，不自动建单——这类问题的处置口径由你决定。</p>
          </div>
          <div v-if="result" class="result-block">
            <div class="row" style="margin-bottom:10px">
              <span class="chip">HTTP {{ result.status_code }}</span>
              <span class="ink2">发现 <b>{{ result.findings.length }}</b> 项</span>
            </div>
            <el-table :data="result.findings" size="small">
              <el-table-column prop="check" label="检查项" width="230" />
              <el-table-column label="级别" width="96"><template #default="s"><el-tag size="small" :type="s.row.severity === 'medium' ? 'warning' : 'info'">{{ s.row.severity }}</el-tag></template></el-table-column>
              <el-table-column prop="message" label="问题说明" />
            </el-table>
            <div v-if="!result.findings.length" class="callout" style="margin-top:12px">
              <el-icon class="ico"><CircleCheck /></el-icon><span>本次没有发现响应头类问题。注意：扫描无发现 ≠ 安全，业务逻辑与越权问题要靠用例覆盖。</span>
            </div>
          </div>
        </el-tab-pane>

        <!-- 深度 -->
        <el-tab-pane label="深度扫描" name="deep">
          <div class="callout warn" style="margin-bottom:16px">
            <el-icon class="ico"><WarningFilled /></el-icon>
            <span><b>口径：扫描无发现 ≠ 安全。</b>扫描器查不到业务逻辑缺陷与水平 / 垂直越权，这类问题仍要靠用例与人工评审覆盖。</span>
          </div>
          <div class="engines">
            <button v-for="e in engines" :key="e.key" class="engine" :class="{ on: engine === e.key }" @click="engine = e.key">
              <span class="eico"><el-icon><component :is="e.icon" /></el-icon></span>
              <span class="etext"><b>{{ e.name }}</b><i>{{ e.desc }}</i></span>
              <span class="eradio"></span>
            </button>
          </div>
          <div class="toolbar" style="margin-top:18px">
            <div class="field" style="margin:0;flex:1;max-width:520px">
              <label>目标</label>
              <el-input v-model="target" :placeholder="(engine === 'zap' || engine === 'nuclei') ? '站点 URL，如 http://127.0.0.1:8000' : '源码目录，如 /Users/mac/projects/xxx'" @keyup.enter="runDeep" />
              <p class="hint">{{ (engine === 'zap' || engine === 'nuclei') ? '目标须在白名单或为本机 / 内网地址。' : '填后端所在机器上的绝对路径。' }}</p>
            </div>
            <el-button type="primary" :loading="running" @click="runDeep"><el-icon><VideoPlay /></el-icon>开始扫描</el-button>
            <el-button :loading="settingBaseline" @click="setBaseline">设为基线</el-button>
          </div>
          <div class="baseline">
            <el-icon><Files /></el-icon>
            <span>当前基线：{{ baselineText }}</span>
            <span class="dim">已接受的问题冻结，之后只对基线之外的新增建单。</span>
          </div>
          <div v-if="deepErr" class="callout danger" style="margin-top:12px">{{ deepErr }}</div>

          <div v-if="latestRun" class="result-block">
            <div class="counts">
              <div class="cnt high"><b>{{ latestRun.counts.high }}</b><span>高危</span></div>
              <div class="cnt medium"><b>{{ latestRun.counts.medium }}</b><span>中危</span></div>
              <div class="cnt low"><b>{{ latestRun.counts.low }}</b><span>低危</span></div>
              <div class="cnt info"><b>{{ latestRun.counts.info }}</b><span>资讯</span></div>
              <div class="cnt-run">
                <el-tag size="small" :type="latestRun.status === 'completed' ? 'success' : latestRun.status === 'skipped' ? 'info' : 'danger'">{{ latestRun.status }}</el-tag>
                <span class="dim">{{ latestRun.engine }} · {{ fmtTime(latestRun.created_at) }}</span>
              </div>
            </div>
            <p class="panel-note" v-if="latestRun.note" style="margin-top:10px">{{ latestRun.note }}</p>
            <div v-if="latestRun.defect_codes.length" class="callout danger" style="margin-top:10px">
              <el-icon class="ico"><WarningFilled /></el-icon>新增高危已建缺陷：{{ latestRun.defect_codes.join('、') }}
            </div>
            <div v-if="latestRun.status === 'completed' && latestRun.findings.length" class="row" style="margin-top:12px">
              <el-button type="primary" plain :loading="analyzing" @click="analyzeAi"><el-icon><MagicStick /></el-icon>AI 分析这批发现</el-button>
              <span class="panel-note">用 magpie 对引擎原文做中文分诊：通俗解释、实际风险、修复步骤、优先度。AI 内容与引擎原文分开标注。</span>
            </div>
            <div v-if="aiErr" class="callout danger" style="margin-top:10px">{{ aiErr }}</div>
            <div v-if="latestRun.ai_summary" class="ai-block">
              <div class="ai-title"><el-icon><MagicStick /></el-icon><b>AI 整体研判</b>
                <span class="dim">（{{ latestRun.ai_model }} · {{ fmtTime(latestRun.ai_analyzed_at) }} · AI 生成，仅供分诊参考）</span>
              </div>
              <div class="ai-text">{{ latestRun.ai_summary }}</div>
            </div>
            <p class="panel-note" v-if="latestRun.findings.length" style="margin:12px 0 8px">点任意一行左侧箭头展开详情：问题说明、检测依据、解决建议与参考链接都来自引擎原始报告；带 🤖 的段落是 AI 分析。</p>
            <el-table :data="latestRun.findings" size="small" v-if="latestRun.findings.length">
              <el-table-column type="expand">
                <template #default="s">
                  <div class="finding-detail">
                    <div v-if="s.row.description"><b>问题说明：</b>{{ s.row.description }}</div>
                    <div v-if="s.row.evidence"><b>检测依据：</b>{{ s.row.evidence }}</div>
                    <div v-if="s.row.solution"><b>解决建议：</b>{{ s.row.solution }}</div>
                    <div v-if="s.row.reference"><b>参考：</b>{{ s.row.reference }}</div>
                    <div v-if="s.row.ai" class="ai-finding">
                      <div><b>🤖 AI 通俗解释：</b>{{ s.row.ai.explain }}</div>
                      <div v-if="s.row.ai.risk"><b>🤖 AI 实际风险：</b>{{ s.row.ai.risk }}</div>
                      <div v-if="s.row.ai.fix"><b>🤖 AI 修复步骤：</b>{{ s.row.ai.fix }}</div>
                      <div v-if="s.row.ai.priority"><b>🤖 AI 修复优先度：</b>{{ s.row.ai.priority }}</div>
                      <div v-if="s.row.ai.false_positive && s.row.ai.false_positive !== '无'"><b>🤖 AI 误报提示：</b>{{ s.row.ai.false_positive }}</div>
                      <div class="dim">以上为 AI 生成内容，可能有误，处置前请结合上方引擎原文核对。</div>
                    </div>
                    <div v-if="!s.row.description && !s.row.evidence && !s.row.solution && !s.row.reference" class="dim">这条是旧记录，当时未保存详情字段；重新扫描一次即可带出说明、依据与建议。</div>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="级别" width="84"><template #default="s"><el-tag size="small" :type="sevType(s.row.severity)">{{ s.row.severity }}</el-tag></template></el-table-column>
              <el-table-column label="新" width="78"><template #default="s"><el-tag v-if="latestRun.new_finding_keys.includes(s.row.fingerprint)" size="small" type="danger">NEW</el-tag><el-tag v-else-if="s.row.baselined" size="small" type="info">基线</el-tag></template></el-table-column>
              <el-table-column prop="rule" label="规则" width="210"><template #default="s"><span class="mono">{{ s.row.rule }}</span></template></el-table-column>
              <el-table-column prop="title" label="问题" min-width="240" />
              <el-table-column prop="location" label="位置" min-width="200"><template #default="s"><span class="dim mono">{{ s.row.location }}</span></template></el-table-column>
            </el-table>
          </div>
          <div v-else class="empty">
            <div class="art"><el-icon :size="22"><Lock /></el-icon></div>
            <div class="t">还没有深度扫描记录</div>
            <div class="d">选一个引擎、填目标，点「开始扫描」。</div>
          </div>
        </el-tab-pane>

        <!-- 历史 -->
        <el-tab-pane label="历史记录" name="history">
          <el-table :data="runs" size="small" v-if="runs.length">
            <el-table-column prop="created_at" label="时间" width="176"><template #default="s"><span class="dim">{{ fmtTime(s.row.created_at) }}</span></template></el-table-column>
            <el-table-column prop="engine" label="引擎" width="110"><template #default="s"><span class="chip">{{ s.row.engine }}</span></template></el-table-column>
            <el-table-column prop="target" label="目标" min-width="220"><template #default="s"><span class="mono">{{ s.row.target }}</span></template></el-table-column>
            <el-table-column prop="status" label="状态" width="100" />
            <el-table-column label="发现" width="150"><template #default="s">高 {{ s.row.counts.high }} / 中 {{ s.row.counts.medium }} / 低 {{ s.row.counts.low }}</template></el-table-column>
            <el-table-column label="新建缺陷" min-width="120"><template #default="s">{{ s.row.defect_codes.join('、') || '—' }}</template></el-table-column>
          </el-table>
          <div v-else class="empty"><div class="t">还没有扫描记录</div><div class="d">跑一次扫描后，历史会出现在这里。</div></div>
        </el-tab-pane>
      </el-tabs>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { fmtTime } from '../status'
import PageHeader from '../components/PageHeader.vue'
import { Lock, InfoFilled, WarningFilled, Search, CircleCheck, VideoPlay, Files, MagicStick, Document, Connection, Box, Aim } from '@element-plus/icons-vue'

const route = useRoute(); const pid = Number(route.params.projectId)
const tab = ref('basic')
const baseUrl = ref(''); const result = ref<any>(null); const err = ref('')
async function scan() {
  err.value = ''; result.value = null
  try { result.value = await api.securityScan(pid, { base_url: baseUrl.value }) }
  catch (e: any) { err.value = e.message }
}

const engines = [
  { key: 'zap', name: 'ZAP 基线', desc: '蜘蛛 + 被动扫描运行中的站点', icon: Connection },
  { key: 'semgrep', name: 'Semgrep', desc: '源码静态审计', icon: Document },
  { key: 'osv', name: 'OSV 依赖', desc: '依赖漏洞扫描', icon: Box },
  { key: 'gitleaks', name: 'Gitleaks', desc: '密钥泄露（只记位置）', icon: Lock },
  { key: 'nuclei', name: 'Nuclei 受控', desc: '暴露 / 错误配置类模板', icon: Aim },
]
const engine = ref('osv'); const target = ref(''); const running = ref(false); const deepErr = ref('')
const runs = ref<any[]>([]); const latestRun = ref<any>(null)
function sevType(s: string) { return s === 'high' ? 'danger' : s === 'medium' ? 'warning' : 'info' }
async function loadRuns() {
  try { const r = await api.listSecurityRuns(pid); runs.value = r.runs; if (r.runs.length) latestRun.value = r.runs[0] } catch { runs.value = [] }
}
async function runDeep() {
  running.value = true; deepErr.value = ''
  try { latestRun.value = await api.createSecurityRun(pid, { engine: engine.value, target: target.value }); await loadRuns() }
  catch (e: any) { deepErr.value = e.message }
  finally { running.value = false }
}
const analyzing = ref(false); const aiErr = ref('')
async function analyzeAi() {
  if (!latestRun.value) return
  analyzing.value = true; aiErr.value = ''
  try { latestRun.value = await api.analyzeSecurityRun(latestRun.value.id); await loadRuns() }
  catch (e: any) { aiErr.value = e.message }
  finally { analyzing.value = false }
}
const baselines = ref<any>({}); const settingBaseline = ref(false)
const baselineText = computed(() => {
  const parts = Object.entries(baselines.value).map(([e, b]: any) => `${e} ${(b as any).count} 条`)
  return parts.length ? parts.join(' · ') : '未设置'
})
async function loadBaselines() { try { baselines.value = (await api.getSecurityBaselines(pid)).baselines } catch { baselines.value = {} } }
async function setBaseline() {
  settingBaseline.value = true; deepErr.value = ''
  try { await api.setSecurityBaseline(pid, { engine: engine.value }); await loadBaselines(); await loadRuns() }
  catch (e: any) { deepErr.value = e.message }
  finally { settingBaseline.value = false }
}
onMounted(() => { loadRuns(); loadBaselines() })
</script>

<style scoped>
.tabs-panel { padding: 8px 22px 22px; }
.field label { display: block; font-size: 12.5px; font-weight: 600; color: var(--ink-2); margin-bottom: 6px; }
.hint { font-size: 12px; color: var(--ink-3); margin: 6px 0 0; }
.toolbar { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; }
.result-block { margin-top: 18px; padding: 18px; border-radius: 12px; background: var(--surface-2); }
.whatchecks { margin-top: 20px; padding-top: 18px; box-shadow: inset 0 1px 0 var(--line-soft); }
.wc-title { font-size: 12px; font-weight: 650; color: var(--ink-3); letter-spacing: .03em; margin-bottom: 12px; }
.wc-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
@media (max-width: 900px) { .wc-grid { grid-template-columns: minmax(0, 1fr); } }
.wc { padding: 14px; border-radius: 11px; background: var(--surface-2); display: flex; flex-direction: column; gap: 4px; }
.wcn { font-size: 10.5px; font-weight: 700; color: var(--brand); letter-spacing: .06em; }
.wc b { font-size: 13px; font-weight: 600; color: var(--ink); }
.wc i { font-style: normal; font-size: 11.8px; color: var(--ink-3); line-height: 1.6; }
.engines { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }
@media (max-width: 1100px) { .engines { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.engine {
  display: flex; align-items: center; gap: 10px; padding: 12px; border: none; cursor: pointer;
  border-radius: 12px; background: var(--surface); box-shadow: var(--shadow-xs);
  font-family: inherit; text-align: left; transition: all .18s var(--ease);
}
.engine:hover { box-shadow: var(--shadow-sm); transform: translateY(-1px); }
.engine.on { background: var(--brand-soft); box-shadow: inset 0 0 0 1px rgba(0,122,255,.22), var(--shadow-xs); }
.engine.on .eico { background: var(--brand); color: #fff; }
.engine.on .eradio { background: var(--brand); box-shadow: inset 0 0 0 2px #fff; }
.eico {
  width: 32px; height: 32px; border-radius: 9px; display: grid; place-items: center;
  background: var(--surface-2); color: var(--ink-2); flex-shrink: 0; transition: all .18s var(--ease);
}
.etext { display: flex; flex-direction: column; min-width: 0; flex: 1; }
.etext b { font-size: 12.8px; font-weight: 650; color: var(--ink); }
.etext i { font-style: normal; font-size: 11px; color: var(--ink-3); margin-top: 1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.eradio { width: 14px; height: 14px; border-radius: 50%; box-shadow: inset 0 0 0 1px var(--line); flex-shrink: 0; transition: all .18s var(--ease); }
.baseline {
  display: flex; align-items: center; gap: 8px; margin-top: 12px; padding: 9px 12px;
  border-radius: 10px; background: var(--surface-2); font-size: 12.5px; color: var(--ink-2);
}
.counts { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.cnt {
  display: flex; flex-direction: column; align-items: center; min-width: 74px; padding: 8px 12px;
  border-radius: 10px; background: var(--surface);
}
.cnt b { font-size: 22px; font-weight: 650; line-height: 1.2; font-variant-numeric: tabular-nums; }
.cnt span { font-size: 11px; color: var(--ink-3); }
.cnt.high b { color: var(--danger); }
.cnt.medium b { color: var(--warn); }
.cnt.low b { color: var(--brand); }
.cnt.info b { color: var(--ink-3); }
.cnt-run { margin-left: auto; display: flex; flex-direction: column; align-items: flex-end; gap: 4px; font-size: 11.5px; }
.ai-block { margin-top: 14px; padding: 14px 16px; border-radius: 12px; background: var(--ai-soft); }
.ai-title { display: flex; align-items: center; gap: 7px; font-size: 13px; color: var(--ai-ink); }
.ai-text { white-space: pre-wrap; margin-top: 8px; line-height: 1.78; font-size: 13px; color: var(--ai-ink); }
.finding-detail { padding: 8px 16px; line-height: 1.78; white-space: pre-wrap; word-break: break-word; font-size: 12.8px; }
.ai-finding { background: var(--ai-soft); border-left: 3px solid var(--ai); border-radius: 6px; padding: 10px 12px; margin-top: 10px; }
</style>
