<template>
  <div>
    <PageHeader crumb="PLATFORM · SECURITY" title="安全基础扫描" sub="授权白名单内、非破坏性检查：安全响应头缺失与版本信息泄露。公网域名需先加入项目白名单，本机与内网测试地址默认允许。" />
    <el-card>
      <el-form :inline="true">
        <el-form-item label="目标地址"><el-input v-model="baseUrl" placeholder="http://127.0.0.1:9000" style="width:300px" /></el-form-item>
        <el-button type="primary" @click="scan">开始扫描</el-button>
        <span v-if="err" style="color:#dc2626;margin-left:10px">{{ err }}</span>
      </el-form>
      <div v-if="result" style="margin-top:12px">
        <p>HTTP 状态：{{ result.status_code }} · 发现 {{ result.findings.length }} 项</p>
        <el-table :data="result.findings" size="small">
          <el-table-column prop="check" label="检查项" width="220" />
          <el-table-column label="级别" width="100">
            <template #default="s"><el-tag size="small" :type="s.row.severity === 'medium' ? 'warning' : 'info'">{{ s.row.severity }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="message" label="问题说明" />
        </el-table>
      </div>
    </el-card>
    <el-card style="margin-top:16px">
      <div class="page-title" style="font-size:16px">🛡️ 深度安全扫描</div>
      <p class="dim">五种引擎：<b>ZAP 基线</b>（对运行中的站点做蜘蛛+被动扫描，需先启动 ZAP 守护进程）；<b>Semgrep</b>（源码静态审计）；<b>OSV-Scanner</b>（依赖漏洞）；<b>Gitleaks</b>（密钥泄露，只记位置不存原文）；<b>Nuclei 受控模板</b>（只跑暴露/错误配置类标签，限速不对站点做利用）。源码扫描的目标是<b>后端所在机器上的目录</b>。发现按指纹与历史比对，只有<b>新增高危</b>自动建缺陷，已知问题不重复建单；可把某引擎的当前结果<b>设为基线</b>（已接受的问题冻结，之后只对基线之外的新增建单）。</p>
      <p class="dim" style="color:#b06000">⚠️ 口径：扫描无发现 ≠ 安全。扫描器查不到业务逻辑缺陷与越权（水平/垂直越权）这类问题，仍需靠用例与人工评审覆盖。</p>
      <el-form label-width="90px" style="max-width:760px">
        <el-form-item label="引擎">
          <el-radio-group v-model="engine">
            <el-radio-button value="zap">ZAP 基线</el-radio-button>
            <el-radio-button value="semgrep">Semgrep</el-radio-button>
            <el-radio-button value="osv">OSV 依赖</el-radio-button>
            <el-radio-button value="gitleaks">Gitleaks 密钥</el-radio-button>
            <el-radio-button value="nuclei">Nuclei 受控</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="目标">
          <el-input v-model="target" :placeholder="(engine === 'zap' || engine === 'nuclei') ? '站点 URL，如 http://127.0.0.1:8000' : '源码目录，如 /Users/mac/项目/xxx'" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="running" @click="runDeep">开始扫描</el-button>
          <el-button :loading="settingBaseline" @click="setBaseline">将该引擎最新结果设为基线</el-button>
          <span class="dim" style="margin-left:8px">当前基线：{{ baselineText }}</span>
          <span v-if="deepErr" style="color:#dc2626;margin-left:10px">{{ deepErr }}</span>
        </el-form-item>
      </el-form>
      <div v-if="latestRun" style="margin-top:6px">
        <p>状态：<el-tag size="small" :type="latestRun.status === 'completed' ? 'success' : latestRun.status === 'skipped' ? 'info' : 'danger'">{{ latestRun.status }}</el-tag>
          <span style="margin-left:8px">高危 {{ latestRun.counts.high }} · 中危 {{ latestRun.counts.medium }} · 低危 {{ latestRun.counts.low }} · 资讯 {{ latestRun.counts.info }}</span>
          <span v-if="latestRun.defect_codes.length" style="margin-left:8px;color:#d93025">新增高危已建缺陷：{{ latestRun.defect_codes.join('、') }}</span></p>
        <p class="dim">{{ latestRun.note }}</p>
        <p v-if="latestRun.status === 'completed' && latestRun.findings.length">
          <el-button type="primary" plain :loading="analyzing" @click="analyzeAi">🤖 AI 分析这批发现</el-button>
          <span class="dim" style="margin-left:8px">用平台内置大模型（magpie）对引擎原文做中文分诊：通俗解释、实际风险、修复步骤、优先度。AI 内容与引擎原文分开标注。</span>
          <span v-if="aiErr" style="color:#dc2626;margin-left:10px">{{ aiErr }}</span>
        </p>
        <div v-if="latestRun.ai_summary" style="background:#f5f3ff;border:1px solid #ddd6fe;border-radius:8px;padding:10px 14px;margin:8px 0;line-height:1.75">
          <b>🤖 AI 整体研判</b><span class="dim">（模型：{{ latestRun.ai_model }} · {{ fmtTime(latestRun.ai_analyzed_at) }} · AI 生成，仅供分诊参考）</span>
          <div style="white-space:pre-wrap">{{ latestRun.ai_summary }}</div>
        </div>
        <p class="dim" v-if="latestRun.findings.length">点任意一行左侧箭头展开详情：问题说明、检测依据、解决建议与参考链接都来自引擎原始报告；带 🤖 的段落是 AI 分析。</p>
        <el-table :data="latestRun.findings" size="small" v-if="latestRun.findings.length">
          <el-table-column type="expand">
            <template #default="s">
              <div style="padding:6px 12px;line-height:1.75;white-space:pre-wrap;word-break:break-word">
                <div v-if="s.row.description"><b>问题说明：</b>{{ s.row.description }}</div>
                <div v-if="s.row.evidence"><b>检测依据：</b>{{ s.row.evidence }}</div>
                <div v-if="s.row.solution"><b>解决建议：</b>{{ s.row.solution }}</div>
                <div v-if="s.row.reference"><b>参考：</b>{{ s.row.reference }}</div>
                <div v-if="s.row.ai" style="background:#f5f3ff;border-left:3px solid #8b5cf6;border-radius:4px;padding:8px 12px;margin-top:8px">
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
          <el-table-column label="级别" width="80"><template #default="s"><el-tag size="small" :type="sevType(s.row.severity)">{{ s.row.severity }}</el-tag></template></el-table-column>
          <el-table-column label="新" width="76"><template #default="s"><el-tag v-if="latestRun.new_finding_keys.includes(s.row.fingerprint)" size="small" type="danger">NEW</el-tag><el-tag v-else-if="s.row.baselined" size="small" type="info">基线</el-tag></template></el-table-column>
          <el-table-column prop="rule" label="规则" width="220" />
          <el-table-column prop="title" label="问题" min-width="240" />
          <el-table-column prop="location" label="位置" min-width="220" />
        </el-table>
      </div>
      <el-table :data="runs" size="small" v-if="runs.length" style="margin-top:14px">
        <el-table-column prop="created_at" label="时间" width="170"><template #default="s">{{ fmtTime(s.row.created_at) }}</template></el-table-column>
        <el-table-column prop="engine" label="引擎" width="110" />
        <el-table-column prop="target" label="目标" min-width="220" />
        <el-table-column prop="status" label="状态" width="100" />
        <el-table-column label="发现" width="140"><template #default="s">高 {{ s.row.counts.high }} / 中 {{ s.row.counts.medium }} / 低 {{ s.row.counts.low }}</template></el-table-column>
        <el-table-column label="新建缺陷" min-width="120"><template #default="s">{{ s.row.defect_codes.join('、') }}</template></el-table-column>
      </el-table>
    </el-card>
  </div>
</template>
<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { fmtTime } from '../status'
import PageHeader from '../components/PageHeader.vue'
const route = useRoute(); const pid = Number(route.params.projectId)
const baseUrl = ref(''); const result = ref<any>(null); const err = ref('')
async function scan() {
  err.value = ''; result.value = null
  try { result.value = await api.securityScan(pid, { base_url: baseUrl.value }) }
  catch (e: any) { err.value = e.message }
}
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
import { computed } from 'vue'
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
