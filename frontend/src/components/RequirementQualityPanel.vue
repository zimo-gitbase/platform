<template>
  <div class="rq-panel">
    <div class="panel">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">证据链</span>
          <span class="section-sub">{{ evidences.length }} 条</span>
        </div>
        <el-tag v-if="evidences.length === 0" type="warning" size="small">缺少证据</el-tag>
      </div>
      <div v-if="evidences.length === 0" class="hintbox">暂无证据链，需求无法追溯到源码</div>
      <div v-else class="evlist">
        <div v-for="e in evidences" :key="e.id" class="evrow">
          <el-tag :type="confType(e.confidence)" size="small">{{ confLabel(e.confidence) }}</el-tag>
          <el-tag v-if="e.source_type_display" size="small" effect="plain">{{ e.source_type_display }}</el-tag>
          <el-tag v-if="e.repo_role" size="small" type="info" effect="plain">{{ e.repo_role }}</el-tag>
          <code class="evloc">{{ e.source_ref || e.file_path }}<span v-if="!e.source_ref && e.line_number">:{{ e.line_number }}</span></code>
          <router-link v-if="e.review_url" :to="e.review_url">复核记录</router-link>
          <el-button v-else-if="e.abs_path && !['runtime_state', 'runtime_api', 'openapi', 'legacy_blackbox'].includes(e.source_type)" link type="primary" size="small" @click="openSource(e)">
            <el-icon><Document /></el-icon>源码
          </el-button>
          <pre v-if="e.snippet" class="evsnippet">{{ e.snippet }}</pre>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">复核问题</span>
          <span class="section-sub">待处理 {{ openIssueCount }}</span>
        </div>
      </div>
      <div v-if="issues.length === 0" class="hintbox">暂无复核问题</div>
      <div v-else class="isslist">
        <div v-for="i in issues" :key="i.id" class="issrow" :class="{ done: i.status !== 'open' }">
          <el-tag :type="catType(i.category)" size="small">{{ i.category_display }}</el-tag>
          <el-tag :type="i.status === 'open' ? 'danger' : (i.status === 'resolved' ? 'success' : 'info')" size="small">
            {{ i.status_display }}
          </el-tag>
          <span class="issdesc">{{ i.description }}</span>
          <div v-if="i.fix_suggestion" class="issfix">建议：{{ i.fix_suggestion }}</div>
          <div class="issactions">
            <el-button v-if="i.status === 'open'" size="small" type="success" plain @click="setIssue(i, 'resolved')">已解决</el-button>
            <el-button v-if="i.status === 'open'" size="small" type="info" plain @click="setIssue(i, 'wontfix')">不修复</el-button>
            <el-button v-if="i.status !== 'open'" size="small" plain @click="setIssue(i, 'open')">重新打开</el-button>
          </div>
        </div>
      </div>
    </div>

    <div class="panel" v-if="drifts.length">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">需求漂移</span>
          <span class="section-sub">{{ drifts.length }} 条告警</span>
        </div>
      </div>
      <div class="isslist">
        <div v-for="d in drifts" :key="d.id" class="issrow">
          <el-tag type="warning" size="small">{{ d.drift_type_display }}</el-tag>
          <span class="issdesc">{{ d.description }}</span>
          <code v-if="d.file_path" class="evloc">{{ d.file_path }}</code>
        </div>
      </div>
    </div>

    <div class="panel" v-if="clarifications.length">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">澄清卡片</span>
          <span class="section-sub">待澄清 {{ pendingCardCount }}</span>
        </div>
      </div>
      <div class="isslist">
        <div v-for="c in clarifications" :key="c.id" class="issrow" :class="{ done: c.status !== 'pending' }">
          <el-tag :type="c.status === 'pending' ? 'warning' : 'success'" size="small">{{ c.status_display }}</el-tag>
          <span class="issdesc">{{ c.question }}</span>
          <div v-if="c.answer" class="issfix">答：{{ c.answer }}</div>
          <div v-else class="issactions">
            <el-input v-model="answerDraft[c.id]" size="small" placeholder="补充业务背景答案…" style="flex:1" />
            <el-button size="small" type="primary" plain :loading="answering === c.id" @click="submitAnswer(c)">提交</el-button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { Document } from '@element-plus/icons-vue'
import { api } from '../api'

const props = defineProps<{ requirementId: number }>()

const evidences = ref<any[]>([])
const issues = ref<any[]>([])
const drifts = ref<any[]>([])
const clarifications = ref<any[]>([])
const answerDraft = ref<Record<number, string>>({})
const answering = ref(0)

const openIssueCount = computed(() => issues.value.filter(i => i.status === 'open').length)
const pendingCardCount = computed(() => clarifications.value.filter(c => c.status === 'pending').length)

function confType(c: string) { return c === 'high' ? 'success' : c === 'low' ? 'danger' : 'warning' }
function confLabel(c: string) { return c === 'high' ? '高' : c === 'low' ? '低' : '中' }
function catType(c: string) {
  return ({ omission: 'warning', contradiction: 'danger', misclassification: 'warning', ui_description: 'info', scenario_gap: 'warning', no_evidence: 'danger', untestable: 'danger' } as Record<string, string>)[c] || 'info'
}
function openSource(e: any) {
  if (!e.abs_path) return
  const abs = e.abs_path
  const url = e.line_number ? `vscode://file/${abs}:${e.line_number}` : `vscode://file/${abs}`
  window.open(url, '_blank')
}
async function load() {
  try {
    const [ev, iss, dr, cl] = await Promise.all([
      api.requirementEvidences(props.requirementId),
      api.requirementReviewIssues(props.requirementId),
      api.requirementDriftAlerts(props.requirementId),
      api.requirementClarifications(props.requirementId),
    ])
    evidences.value = ev.evidences || []
    issues.value = iss.issues || []
    drifts.value = dr.alerts || []
    clarifications.value = cl.clarifications || []
  } catch (e: any) {
    ElMessage.error(e.message || '加载需求质量数据失败')
  }
}
async function setIssue(issue: any, status: string) {
  try {
    await api.updateReviewIssue(issue.id, status)
    await load()
  } catch (e: any) { ElMessage.error(e.message) }
}
async function submitAnswer(card: any) {
  const answer = (answerDraft.value[card.id] || '').trim()
  if (!answer) { ElMessage.warning('请填写答案'); return }
  answering.value = card.id
  try {
    await api.answerClarification(card.id, answer)
    answerDraft.value[card.id] = ''
    await load()
  } catch (e: any) { ElMessage.error(e.message) } finally { answering.value = 0 }
}
onMounted(load)
</script>

<style scoped>
.rq-panel { display: flex; flex-direction: column; gap: 18px; }
.evlist, .isslist { display: flex; flex-direction: column; gap: 8px; }
.evrow { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px 10px; border-radius: 9px; background: var(--surface-2); }
.evloc { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; color: var(--ink-2); flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.evsnippet { width: 100%; margin: 6px 0 0; padding: 8px 10px; border-radius: 8px; background: #282c34; color: #abb2bf; font-size: 11.5px; overflow-x: auto; white-space: pre-wrap; }
.issrow { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 10px 12px; border-radius: 9px; background: var(--surface-2); }
.issrow.done { opacity: .62; }
.issdesc { font-size: 12.5px; color: var(--ink-2); flex: 1; min-width: 160px; }
.issfix { width: 100%; font-size: 11.8px; color: var(--ink-3); }
.issactions { display: flex; gap: 6px; align-items: center; width: 100%; }
.hintbox { padding: 12px 14px; border-radius: 10px; background: var(--surface-2); font-size: 12.5px; color: var(--ink-3); }
</style>
