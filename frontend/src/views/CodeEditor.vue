<template>
  <div v-if="code">
    <PageHeader :title="t('code.title')" :sub="code.file_path" :crumb="t('code.crumb')" back="/">
      <span class="chip">v{{ code.current_version }}</span>
      <el-tag size="large" :type="statusType(code.status)">{{ statusLabel(code.status) }}</el-tag>
    </PageHeader>

    <div class="panel meta">
      <div class="mrow">
        <span class="mkey">{{ t('code.metaCase') }}</span>
        <router-link :to="'/testcase/' + code.testcase_id" class="chip">#{{ code.testcase_id }}</router-link>
        <span class="dim">{{ t('code.metaCaseHint') }}</span>
      </div>
      <div class="mrow">
        <span class="mkey">{{ t('code.metaRule') }}</span>
        <span class="dim">{{ t('code.metaRuleHint') }}</span>
      </div>
    </div>

    <div class="editor">
      <div class="ed-bar">
        <div class="ed-file">
          <span class="fdot"></span>
          <span class="mono">{{ code.file_path }}</span>
          <span class="dirty" v-if="dirty">{{ t('code.dirty') }}</span>
        </div>
        <div class="ed-actions">
          <el-input v-model="note" :placeholder="t('code.notePh')" size="small" class="noteinput" @keyup.enter="save" />
          <el-button type="primary" size="small" :loading="saving" @click="save"><el-icon><Select /></el-icon>{{ t('code.saveVersion') }}</el-button>
          <el-button size="small" :loading="debugging" @click="debug"><el-icon><VideoPlay /></el-icon>{{ t('code.debug') }}</el-button>
        </div>
      </div>
      <div class="ed-body">
        <div ref="gutter" class="gutter">
          <div v-for="n in lineCount" :key="n">{{ n }}</div>
        </div>
        <textarea ref="ta" class="codearea" v-model="content" spellcheck="false" @scroll="syncScroll" @keydown.tab.prevent="insertTab"></textarea>
      </div>
      <div class="ed-foot">
        <span>{{ t('code.lines', { n: lineCount }) }}</span>
        <span class="sep">·</span>
        <span>{{ t('code.tabHint') }}</span>
        <span class="msg" v-if="msg"><b>{{ msg }}</b></span>
      </div>
    </div>

    <div class="panel" style="margin-top:18px">
      <div class="panel-head"><div class="left"><span class="panel-title">{{ t('code.history') }}</span><span class="section-sub">{{ t('code.versionCount', { n: code.versions.length }) }}</span></div></div>
      <div class="vers">
        <div v-for="v in code.versions" :key="v.version_no" class="ver">
          <div class="vnum" :class="{ current: v.version_no === code.current_version }">v{{ v.version_no }}</div>
          <div class="vmain">
            <div class="vtop">
              <span class="chip">{{ v.source }}</span>
              <span class="dim">{{ t('code.basedOn', { v: v.based_on_testcase_version }) }}</span>
              <span v-if="v.restored_from" class="chip">{{ t('code.restoredFrom', { v: v.restored_from }) }}</span>
            </div>
            <div class="vnote">{{ v.change_note || t('code.noNote') }}</div>
          </div>
          <el-button size="small" plain :disabled="v.version_no === code.current_version" @click="restore(v.version_no)">{{ t('code.restore') }}</el-button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import { statusLabel, statusType } from '../status'
import { Select, VideoPlay } from '@element-plus/icons-vue'

const code = ref<any>(null); const content = ref(''); const note = ref(''); const msg = ref('')
const saving = ref(false); const debugging = ref(false); const dirty = ref(false)
const route = useRoute(); const id = Number(route.params.artifactId)
const lineCount = computed(() => Math.max(1, content.value.split('\n').length))
const gutter = ref<HTMLElement | null>(null); const ta = ref<HTMLTextAreaElement | null>(null)

async function load() {
  code.value = await api.code(id)
  content.value = code.value.content
  dirty.value = false
}
function syncScroll() { if (gutter.value && ta.value) gutter.value.scrollTop = ta.value.scrollTop }
function insertTab() {
  const el = ta.value; if (!el) return
  const start = el.selectionStart, end = el.selectionEnd
  content.value = content.value.slice(0, start) + '  ' + content.value.slice(end)
  requestAnimationFrame(() => { el.selectionStart = el.selectionEnd = start + 2 })
  dirty.value = true
}
async function save() {
  saving.value = true
  try { const r = await api.saveCode(id, content.value, note.value); msg.value = `已保存为 v${r.version}`; note.value = ''; await load() }
  catch (e: any) { msg.value = e.message }
  finally { saving.value = false }
}
async function restore(v: number) {
  try { const r = await api.restoreCode(id, v); msg.value = `已恢复 v${v} 为新版本 v${r.version}`; await load() }
  catch (e: any) { msg.value = e.message }
}
async function debug() {
  debugging.value = true
  try { const r = await api.debugCode(id); msg.value = `调试：${r.status}，${r.output}` }
  catch (e: any) { msg.value = e.message }
  finally { debugging.value = false }
}
watch(content, () => { if (code.value && content.value !== code.value.content) dirty.value = true })
onMounted(load)
</script>

<style scoped>
.meta { margin-bottom: 14px; padding: 14px 18px; }
.mrow { display: flex; align-items: center; gap: 10px; font-size: 12.5px; }
.mrow + .mrow { margin-top: 6px; }
.mkey { font-size: 11.5px; color: var(--ink-3); width: 62px; flex-shrink: 0; }

.editor {
  border-radius: var(--r-lg); overflow: hidden; background: var(--surface);
  box-shadow: var(--shadow-sm);
}
.ed-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 14px;
  padding: 10px 14px; background: var(--surface-2); flex-wrap: wrap;
}
.ed-file { display: flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--ink-2); min-width: 0; }
.fdot { width: 8px; height: 8px; border-radius: 50%; background: var(--brand); flex-shrink: 0; }
.dirty { font-size: 11px; color: var(--warn); background: var(--warn-soft); padding: 1px 7px; border-radius: 99px; }
.ed-actions { display: flex; align-items: center; gap: 8px; }
.noteinput { width: 200px; }
.ed-body { display: flex; max-height: 56vh; min-height: 320px; }
.gutter {
  padding: 14px 10px 14px 14px; text-align: right; color: var(--ink-4); font-size: 12px;
  font-family: "SF Mono", ui-monospace, Menlo, monospace; line-height: 1.7;
  background: var(--surface-2); user-select: none; overflow: hidden; flex-shrink: 0;
}
.codearea {
  flex: 1; border: none; outline: none; resize: none; padding: 14px 16px;
  font-family: "SF Mono", ui-monospace, Menlo, monospace; font-size: 12.8px; line-height: 1.7;
  color: #1f2733; background: var(--surface); tab-size: 2; white-space: pre; overflow: auto;
}
.ed-foot {
  display: flex; align-items: center; gap: 8px; padding: 8px 16px; font-size: 11.5px;
  color: var(--ink-3); background: var(--surface-2);
}
.ed-foot .sep { color: var(--ink-4); }
.ed-foot .msg { margin-left: auto; color: var(--brand-ink); font-weight: 550; }
.vers { display: flex; flex-direction: column; gap: 2px; }
.ver { display: flex; align-items: center; gap: 14px; padding: 10px 4px; }
.ver + .ver { box-shadow: inset 0 1px 0 var(--line-soft); }
.vnum {
  width: 46px; text-align: center; font-size: 12px; font-weight: 700; color: var(--ink-2);
  background: var(--surface-2); border-radius: 7px; padding: 5px 0; flex-shrink: 0;
}
.vnum.current { background: var(--brand); color: #fff; }
.vmain { flex: 1; min-width: 0; }
.vtop { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12px; }
.vnote { font-size: 12.5px; color: var(--ink-2); margin-top: 3px; }
</style>
