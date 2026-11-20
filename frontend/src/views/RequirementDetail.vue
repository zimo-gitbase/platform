<template>
  <div v-if="r">
    <PageHeader :title="r.code + ' · ' + r.title" :crumb="'需求 · ' + (r.project_key || '')" back="/">
      <el-tag size="large" :type="statusType(r.status)">{{ statusLabel(r.status) }}</el-tag>
      <span class="chip">当前 v{{ r.current_version }}</span>
    </PageHeader>

    <div class="cols">
      <div class="side">
        <div class="panel">
          <div class="panel-head">
            <div class="left"><span class="panel-title">关联用例</span><span class="section-sub">{{ r.testcases.length }} 个</span></div>
          </div>
          <div v-if="r.testcases.length" class="linklist">
            <router-link v-for="c in r.testcases" :key="c.id" :to="`/testcase/${c.id}`" class="linkrow">
              <span class="liko"><el-icon><Tickets /></el-icon></span>
              <div class="limain">
                <div class="lititle"><span class="mono">{{ c.code }}</span> {{ c.title }}</div>
                <div class="lisub">挂钩时需求 v{{ c.linked_requirement_version }} · 用例状态 {{ statusLabel(c.status) }}</div>
              </div>
              <el-icon class="ligo"><Right /></el-icon>
            </router-link>
          </div>
          <div v-else class="empty" style="padding:24px">
            <div class="t">还没有用例</div>
            <div class="d">可以手工新建，或用下面的「智能生成」一次生成四类用例。</div>
          </div>

          <div class="linksplit"></div>

          <div class="panel-head" style="margin-bottom:8px">
            <div class="left"><span class="panel-title">关联 BUG</span><span class="section-sub">{{ r.defects.length }} 个</span></div>
          </div>
          <div v-if="r.defects.length" class="linklist">
            <router-link v-for="d in r.defects" :key="d.id" :to="`/defect/${d.id}`" class="linkrow">
              <span class="liko bug"><el-icon><Warning /></el-icon></span>
              <div class="limain">
                <div class="lititle"><span class="mono">{{ d.code }}</span> {{ d.title }}</div>
                <div class="lisub">{{ statusLabel(d.status) }}</div>
              </div>
              <el-icon class="ligo"><Right /></el-icon>
            </router-link>
          </div>
          <div v-else class="hintbox">暂无 BUG。用例执行失败会自动生成并挂到这里。</div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">建用例</span></div></div>
          <div class="quickgen">
            <div class="qg-main">
              <div class="qg-title">智能生成用例</div>
              <div class="qg-desc">规则版出四类骨架；AI 版读需求正文，产出带步骤与期望的结构化用例，失败自动回退规则版。</div>
            </div>
            <div class="qgbtns">
              <el-button type="success" :loading="genBusy" @click="smartGen"><el-icon><MagicStick /></el-icon>规则生成</el-button>
              <el-button type="primary" :loading="aiBusy" @click="aiGen"><el-icon><Cpu /></el-icon>AI 生成用例</el-button>
            </div>
          </div>
          <div v-if="genMsg" class="callout" style="margin-top:10px">{{ genMsg }}</div>
          <div class="manual">
            <div class="mrow">
              <el-input v-model="caseTitle" placeholder="或手填用例标题" @keyup.enter="createCase" />
              <el-select v-model="caseKind" style="width:108px">
                <el-option label="接口" value="api" /><el-option label="UI" value="ui" /><el-option label="App" value="app" />
              </el-select>
              <el-button type="primary" plain :loading="caseBusy" @click="createCase">新建</el-button>
            </div>
            <div v-if="caseMsg" class="dim" style="margin-top:6px;font-size:12px">{{ caseMsg }}</div>
          </div>
        </div>
      </div>

      <div class="side">
        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">版本历史</span><span class="section-sub">{{ r.versions.length }} 个版本</span></div></div>
          <div class="timeline">
            <div v-for="(v, i) in r.versions" :key="v.version_no" class="titem" :class="{ current: i === 0 }">
              <div class="tdot"></div>
              <div class="tbody">
                <div class="thead">
                  <span class="tver">v{{ v.version_no }}</span>
                  <span class="chip">{{ v.source }}</span>
                  <span class="dim ttime">{{ v.change_note || '无说明' }}</span>
                </div>
                <pre class="tcontent">{{ v.content }}</pre>
              </div>
            </div>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div class="left"><span class="panel-title">需求升版</span></div>
            <span class="section-sub">发布后自动触发影响分析</span>
          </div>
          <div class="callout warn" style="margin-bottom:12px">
            <el-icon class="ico"><WarningFilled /></el-icon>
            <span>升版会把关联用例标记为待复核、把已生成代码标记为过期。旧版本内容与关联关系都会保留。</span>
          </div>
          <el-form label-position="top">
            <el-form-item label="新版本内容"><el-input v-model="content" type="textarea" :rows="6" placeholder="粘贴新版需求内容" /></el-form-item>
            <el-form-item label="变更说明"><el-input v-model="note" placeholder="如：补充退款时限" /></el-form-item>
          </el-form>
          <el-button type="primary" style="width:100%" :loading="upBusy" @click="upgrade">发布新版本</el-button>
          <el-button style="width:100%;margin-top:8px" :loading="regenBusy" @click="regenCases">
            按变更再生关联用例（规则版）
          </el-button>
          <div v-if="upMsg" class="callout" style="margin-top:10px">{{ upMsg }}</div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { statusType, statusLabel } from '../status'
import PageHeader from '../components/PageHeader.vue'
import { Tickets, Warning, Right, MagicStick, WarningFilled } from '@element-plus/icons-vue'

const r = ref<any>(null); const content = ref(''); const note = ref('')
const caseTitle = ref(''); const caseKind = ref('api'); const caseMsg = ref(''); const genMsg = ref('')
const genBusy = ref(false); const aiBusy = ref(false); const caseBusy = ref(false); const upBusy = ref(false); const regenBusy = ref(false); const upMsg = ref('')
const route = useRoute()
async function load() { r.value = await api.requirement(Number(route.params.id)) }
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
  upBusy.value = true; upMsg.value = ''
  try {
    const r = await api.upgradeRequirement(Number(route.params.id), content.value, note.value)
    content.value = ''; note.value = ''
    const regen = r.regen || {}
    const n = (regen.regenerated || []).length
    upMsg.value = '新版本已发布，已触发影响分析' + (n ? `；自动再生 ${n} 条关联用例（规则版）` : (regen.note ? '；' + regen.note : ''))
    await load()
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
onMounted(load)
</script>

<style scoped>
.cols { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr); gap: 18px; align-items: start; }
@media (max-width: 1080px) { .cols { grid-template-columns: minmax(0, 1fr); } }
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
.titem.current .tdot { background: var(--brand); box-shadow: 0 0 0 3px rgba(26,115,232,.16); }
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
