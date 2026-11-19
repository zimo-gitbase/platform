<template>
  <div v-if="d">
    <PageHeader :title="d.code + ' · ' + d.title" crumb="缺陷 · 详情" back="/">
      <el-tag size="large" :type="statusType(d.status)">{{ statusLabel(d.status) }}</el-tag>
      <el-tag size="large" type="danger">{{ severityLabel(d.severity) }}</el-tag>
      <span class="chip">v{{ d.current_version }}</span>
    </PageHeader>

    <div class="cols">
      <div class="side">
        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">来源需求</span><span class="section-sub">{{ d.requirements.length }} 个</span></div></div>
          <div v-if="d.requirements.length" class="linklist">
            <router-link v-for="r in d.requirements" :key="r.id" :to="`/requirement/${r.id}`" class="linkrow">
              <span class="liko"><el-icon><Document /></el-icon></span>
              <div class="limain">
                <div class="lititle"><span class="mono">{{ r.code }}</span> {{ r.title }}</div>
                <div class="lisub">BUG 产生时需求 v{{ r.requirement_version }}</div>
              </div>
              <el-icon class="ligo"><Right /></el-icon>
            </router-link>
          </div>
          <div v-else class="hintbox">这条 BUG 没有关联需求（孤儿缺陷）。矩阵页会单独列出来。</div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">触发用例</span><span class="section-sub">{{ d.testcases.length }} 个</span></div></div>
          <div v-if="d.testcases.length" class="linklist">
            <router-link v-for="c in d.testcases" :key="c.id" :to="`/testcase/${c.id}`" class="linkrow">
              <span class="liko ok"><el-icon><Tickets /></el-icon></span>
              <div class="limain">
                <div class="lititle"><span class="mono">{{ c.code }}</span> {{ c.title }}</div>
                <div class="lisub">用例 v{{ c.testcase_version }}</div>
              </div>
              <el-icon class="ligo"><Right /></el-icon>
            </router-link>
          </div>
          <div v-else class="hintbox">没有触发用例记录。</div>
        </div>

        <div class="panel">
          <div class="panel-head"><div class="left"><span class="panel-title">指派处理人</span></div></div>
          <div class="row">
            <el-input v-model="assignee" placeholder="处理人用户名" style="flex:1" @keyup.enter="assign" />
            <el-button type="primary" plain :loading="assignBusy" @click="assign">指派</el-button>
          </div>
          <p class="panel-note" style="margin-top:8px">单人模式下默认就是你自己；多人协作时填对方用户名。</p>
        </div>
      </div>

      <div class="side">
        <div class="panel" v-if="d.fix_suggestion">
          <div class="panel-head">
            <div class="left"><span class="panel-title">修复建议</span></div>
            <el-tag size="small" type="info">规则生成</el-tag>
          </div>
          <p class="fix-summary">{{ d.fix_suggestion.summary }}</p>

          <div class="fixblock">
            <div class="fix-h">可能根因</div>
            <ul class="fix-ul"><li v-for="c in d.fix_suggestion.possible_causes" :key="c">{{ c }}</li></ul>
          </div>
          <div class="fixblock">
            <div class="fix-h">处理步骤</div>
            <ol class="fix-ol"><li v-for="s in d.fix_suggestion.steps" :key="s">{{ s }}</li></ol>
          </div>
          <div class="fixblock">
            <div class="fix-h">回归用例</div>
            <div class="row">
              <router-link v-for="x in d.fix_suggestion.regression_testcases" :key="x.id" :to="`/testcase/${x.id}`" class="chip">{{ x.code }}</router-link>
            </div>
          </div>

          <div class="fixactions">
            <el-button type="primary" :loading="extBusy" @click="submitExternal">提交到外部缺陷系统（免审批）</el-button>
            <span v-if="extMsg" class="panel-note">{{ extMsg }}</span>
          </div>
        </div>
        <div class="panel" v-else>
          <div class="empty">
            <div class="art"><el-icon :size="22"><Warning /></el-icon></div>
            <div class="t">暂无修复建议</div>
            <div class="d">手工新建的 BUG 没有自动分析；执行失败自动建单的 BUG 会带上建议。</div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { statusType, statusLabel, severityLabel } from '../status'
import PageHeader from '../components/PageHeader.vue'
import { Document, Tickets, Right, Warning } from '@element-plus/icons-vue'

const d = ref<any>(null); const assignee = ref(''); const extMsg = ref(''); const route = useRoute()
const assignBusy = ref(false); const extBusy = ref(false)
async function load() { d.value = await api.defect(Number(route.params.id)) }
async function assign() {
  assignBusy.value = true
  try { await api.assignDefect(Number(route.params.id), assignee.value); await load() } finally { assignBusy.value = false }
}
async function submitExternal() {
  extBusy.value = true
  try { const r = await api.submitExternal(Number(route.params.id)); extMsg.value = '已提交，外部编号 ' + (r.external_id || '（对方未返回）') }
  catch (e: any) { extMsg.value = e.message }
  finally { extBusy.value = false }
}
onMounted(load)
</script>

<style scoped>
.cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr); gap: 18px; align-items: start; }
@media (max-width: 1080px) { .cols { grid-template-columns: minmax(0, 1fr); } }
.side { display: flex; flex-direction: column; gap: 18px; }
.linklist { display: flex; flex-direction: column; gap: 2px; }
.linkrow { display: flex; align-items: center; gap: 10px; padding: 9px 10px; border-radius: 9px; color: var(--ink); transition: background .15s var(--ease); }
.linkrow:hover { background: var(--surface-2); }
.linkrow:hover .ligo { opacity: 1; transform: none; }
.liko { width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center; flex-shrink: 0; background: var(--brand-soft); color: var(--brand); }
.liko.ok { background: var(--ok-soft); color: var(--ok); }
.limain { flex: 1; min-width: 0; }
.lititle { font-size: 13px; font-weight: 550; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lisub { font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.ligo { color: var(--ink-4); opacity: 0; transform: translateX(-3px); transition: all .18s var(--ease); }
.hintbox { padding: 12px 14px; border-radius: 10px; background: var(--surface-2); font-size: 12.5px; color: var(--ink-3); }
.fix-summary { font-size: 13.5px; line-height: 1.75; color: var(--ink); margin: 0 0 6px; }
.fixblock { margin-top: 16px; }
.fix-h { font-size: 11.5px; font-weight: 650; color: var(--ink-3); letter-spacing: .03em; margin-bottom: 6px; }
.fix-ul, .fix-ol { margin: 0; padding-left: 20px; font-size: 13px; line-height: 1.8; color: var(--ink-2); }
.fix-ul li::marker { color: var(--ink-4); }
.fixactions { display: flex; align-items: center; gap: 12px; margin-top: 20px; padding-top: 16px; box-shadow: inset 0 1px 0 var(--line-soft); flex-wrap: wrap; }
</style>
