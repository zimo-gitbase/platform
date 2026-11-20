<template>
  <div>
    <PageHeader :crumb="t('env.crumb')" :title="t('env.title')" :sub="t('env.sub')">
      <el-button :loading="loading" @click="load"><el-icon><Refresh /></el-icon>{{ t('env.recheck') }}</el-button>
    </PageHeader>

    <div class="guidebar panel">
      <div class="row" style="gap:10px;flex-wrap:wrap;align-items:center">
        <span class="dim">{{ t('env.hostOs') }}</span>
        <el-select v-model="guideOs" style="width:170px" @change="load">
          <el-option :label="t('env.osAuto')" value="" />
          <el-option label="Windows" value="windows" />
          <el-option label="macOS" value="darwin" />
          <el-option label="Linux" value="linux" />
        </el-select>
        <span class="dim" v-if="data">{{ t('env.currentHost', { os: data.host_os }) }}<template v-if="data.guide_overridden">{{ t('env.viewingGuide', { os: data.os }) }}</template></span>
        <span style="flex:1"></span>
        <span class="dim">{{ t('env.appiumAddr') }}</span>
        <el-input v-model="appiumUrl" style="width:260px" placeholder="http://127.0.0.1:4723" @keyup.enter="load" />
        <el-button :loading="loading" @click="load">{{ t('env.appiumTest') }}</el-button>
      </div>
    </div>

    <div class="row" style="margin:14px 0" v-if="data">
      <span class="chip">{{ t('env.osChip', { os: data.os }) }}</span>
      <span class="chip" style="color: var(--ok)">{{ t('env.availableChip', { n: data.summary.available.length }) }}</span>
      <span class="chip" style="color: var(--danger)">{{ t('env.unavailableChip', { n: data.summary.unavailable.length }) }}</span>
      <span class="dim" style="font-size:12px">{{ t('env.checkedAt', { time: fmt(data.generated_at) }) }}</span>
    </div>

    <div class="envgrid" v-if="data">
      <div v-for="p in data.platforms" :key="p.platform" class="envcard" :class="{ off: !p.available }">
        <div class="ehead">
          <b>{{ p.label }}</b>
          <el-tag size="small" :type="p.available ? 'success' : 'info'">{{ p.available ? t('env.tagAvailable') : t('env.tagUnavailable') }}</el-tag>
        </div>
        <div class="reason" v-if="!p.available">{{ p.reason }}</div>

        <div class="checks">
          <div v-for="c in p.checks" :key="c.name" class="checkrow">
            <span class="dot" :class="{ ok: c.ok }"></span>
            <span class="cname">{{ c.name }}</span>
            <span class="cdetail mono">{{ c.detail }}</span>
          </div>
        </div>

        <div class="ins" v-if="p.instructions?.length">
          <div class="sb-h">{{ t('env.installHead') }}</div>
          <div v-for="(cmd, i) in p.instructions" :key="i" class="cmdrow">
            <code>{{ cmd }}</code>
            <el-button size="small" text @click="copy(cmd)">{{ t('common.copy') }}</el-button>
          </div>
        </div>
        <div class="docs" v-if="p.docs?.length">
          <a v-for="d in p.docs" :key="d" :href="d" target="_blank" rel="noreferrer">{{ d }}</a>
        </div>
      </div>
    </div>
    <div v-else class="panel" style="padding:24px">{{ t('env.checking') }}</div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import { Refresh } from '@element-plus/icons-vue'

const route = useRoute()
const pid = Number(route.params.projectId)
const data = ref<any>(null)
const loading = ref(false)
const guideOs = ref('')
const appiumUrl = ref('')
function fmt(s: string) { return s ? s.replace('T', ' ').slice(0, 19) : '' }
async function load() {
  loading.value = true
  try {
    const params: any = {}
    if (guideOs.value) params.os = guideOs.value
    if (appiumUrl.value.trim()) params.appium_url = appiumUrl.value.trim()
    data.value = await api.environmentCheck(pid, params)
    if (data.value.appium_url && !appiumUrl.value) appiumUrl.value = ''
  } catch (e: any) { alert(e.message) }
  finally { loading.value = false }
}
async function copy(text: string) {
  try { await navigator.clipboard.writeText(text) } catch { /* ignore */ }
}
onMounted(load)
</script>

<style scoped>
.guidebar { padding: 12px 16px; margin-bottom: 4px; }
.envgrid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.envcard { background: var(--surface); border: 1px solid var(--line-soft); border-radius: 14px; padding: 16px 18px; }
.envcard.off { background: var(--surface-2); }
.ehead { display: flex; justify-content: space-between; align-items: center; font-size: 14px; }
.reason { font-size: 12px; color: var(--danger); margin-top: 6px; }
.checks { margin-top: 10px; display: flex; flex-direction: column; gap: 4px; }
.checkrow { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.dot { width: 7px; height: 7px; border-radius: 50%; background: var(--danger); }
.dot.ok { background: var(--ok); }
.cname { width: 92px; color: var(--ink-2); }
.cdetail { font-size: 11px; color: var(--ink-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ins { margin-top: 12px; }
.cmdrow { display: flex; align-items: center; gap: 8px; margin-top: 4px; }
.cmdrow code { flex: 1; background: #1c1c1e; color: #f2f2f7; padding: 5px 9px; border-radius: 7px; font-size: 11.5px; overflow: auto; }
.docs { margin-top: 10px; display: flex; flex-direction: column; gap: 2px; font-size: 11px; }
.docs a { color: var(--brand-ink); text-decoration: none; }
</style>
