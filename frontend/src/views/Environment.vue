<template>
  <div>
    <PageHeader :crumb="t('env.crumb')" :title="t('env.title')" :sub="t('env.sub')">
      <el-button :loading="loading" @click="load"><el-icon><Refresh /></el-icon>{{ t('env.recheck') }}</el-button>
    </PageHeader>

    <div class="guidebar panel">
      <div class="gfield">
        <label>{{ t('env.hostOs') }}</label>
        <el-select v-model="guideOs" style="width:190px" @change="load">
          <el-option :label="t('env.osAuto')" value="auto" />
          <el-option label="Windows" value="windows" />
          <el-option label="macOS" value="darwin" />
          <el-option label="Linux" value="linux" />
        </el-select>
      </div>
      <div class="ghostpill" v-if="data">
        <span class="ghostico"><el-icon><Monitor /></el-icon></span>
        <div class="ghosttext">
          <div class="ghostline">{{ t('env.currentHost', { os: data.host_os }) }}</div>
          <div class="ghostsub" v-if="data.guide_overridden">{{ t('env.viewingGuide', { os: data.os }) }}</div>
          <div class="ghostsub" v-else>{{ data.os }}</div>
        </div>
      </div>
      <span class="gspacer"></span>
      <div class="gfield appium">
        <label>{{ t('env.appiumAddr') }}</label>
        <div class="appiumrow">
          <el-input v-model="appiumUrl" placeholder="http://127.0.0.1:4723" @keyup.enter="load">
            <template #prefix><el-icon><Link /></el-icon></template>
          </el-input>
          <el-button :loading="loading" @click="load">{{ t('env.appiumTest') }}</el-button>
        </div>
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
          <div class="ehead-left">
            <span class="eicon" :class="{ ok: p.available }">
              <el-icon><Check v-if="p.available" /><Close v-else /></el-icon>
            </span>
            <b>{{ p.label }}</b>
          </div>
          <el-tag size="small" :type="p.available ? 'success' : 'info'">{{ p.available ? t('env.tagAvailable') : t('env.tagUnavailable') }}</el-tag>
        </div>
        <div class="reason" v-if="!p.available">
          <el-icon><Warning /></el-icon>
          <span>{{ p.reason }}</span>
        </div>

        <div class="checks">
          <div v-for="c in p.checks" :key="c.name" class="checkrow">
            <el-icon class="cico" :class="{ ok: c.ok }"><Check v-if="c.ok" /><Close v-else /></el-icon>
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
import { Refresh, Monitor, Link, Check, Close, Warning } from '@element-plus/icons-vue'

const route = useRoute()
const pid = Number(route.params.projectId)
const data = ref<any>(null)
const loading = ref(false)
const guideOs = ref('auto')
const appiumUrl = ref('')
function fmt(s: string) { return s ? s.replace('T', ' ').slice(0, 19) : '' }
async function load() {
  loading.value = true
  try {
    const params: any = {}
    if (guideOs.value && guideOs.value !== 'auto') params.os = guideOs.value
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
.guidebar {
  display: flex; align-items: flex-end; gap: 18px; flex-wrap: wrap;
  padding: 16px 18px; margin-bottom: 4px;
}
.gfield { display: flex; flex-direction: column; gap: 6px; }
.gfield > label { font-size: 12px; font-weight: 600; color: var(--ink-2); letter-spacing: .01em; }
.gspacer { flex: 1; }
.gfield.appium { min-width: 320px; }
.appiumrow { display: flex; gap: 8px; align-items: center; }
.appiumrow .el-input { width: 280px; }
.ghostpill {
  display: flex; align-items: center; gap: 9px; padding: 6px 12px 6px 7px;
  border-radius: 11px; background: var(--surface-2); border: 1px solid var(--line-soft);
  min-width: 0;
}
.ghostico {
  width: 28px; height: 28px; border-radius: 8px; display: grid; place-items: center;
  background: var(--brand-soft); color: var(--brand-ink); flex-shrink: 0;
}
.ghostico .el-icon { font-size: 15px; }
.ghosttext { min-width: 0; }
.ghostline { font-size: 12.5px; font-weight: 600; color: var(--ink); line-height: 1.35; }
.ghostsub { font-size: 11px; color: var(--ink-3); line-height: 1.35; }
.envgrid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.envcard {
  background: var(--surface); border: 1px solid var(--line-soft); border-radius: 14px;
  padding: 16px 18px; box-shadow: var(--shadow-xs);
  transition: box-shadow .24s var(--ease), border-color .24s var(--ease), transform .24s var(--ease);
}
.envcard:hover { box-shadow: var(--shadow-sm); border-color: var(--line); }
.envcard.off { background: var(--surface-2); }
.ehead { display: flex; justify-content: space-between; align-items: center; gap: 10px; font-size: 14px; }
.ehead-left { display: flex; align-items: center; gap: 9px; min-width: 0; }
.eicon {
  width: 26px; height: 26px; border-radius: 8px; display: grid; place-items: center; flex-shrink: 0;
  background: var(--danger-soft); color: var(--danger-ink); font-size: 13px;
}
.eicon.ok { background: var(--ok-soft, rgba(16,185,129,.12)); color: var(--ok); }
.reason {
  display: flex; align-items: flex-start; gap: 7px; margin-top: 10px; padding: 8px 11px;
  border-radius: 9px; background: var(--danger-soft); color: var(--danger-ink);
  font-size: 12px; line-height: 1.55;
}
.reason .el-icon { margin-top: 2px; flex-shrink: 0; }
.checks { margin-top: 12px; display: flex; flex-direction: column; gap: 6px; }
.checkrow { display: flex; align-items: center; gap: 8px; font-size: 12px; min-width: 0; }
.cico { font-size: 12px; color: var(--danger); flex-shrink: 0; }
.cico.ok { color: var(--ok); }
.cname { width: 92px; flex-shrink: 0; color: var(--ink-2); }
.cdetail { font-size: 11px; color: var(--ink-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ins { margin-top: 14px; padding-top: 12px; border-top: 1px dashed var(--line-soft); }
.cmdrow { display: flex; align-items: center; gap: 8px; margin-top: 6px; }
.cmdrow code {
  flex: 1; background: #14171a; color: #e8f0ec; padding: 6px 10px; border-radius: 8px;
  font-size: 11.5px; overflow: auto; border: 1px solid rgba(255,255,255,.06);
}
.docs { margin-top: 12px; display: flex; flex-direction: column; gap: 3px; font-size: 11px; }
.docs a { color: var(--brand-ink); text-decoration: none; }
.docs a:hover { text-decoration: underline; }
@media (max-width: 1180px) {
  .envgrid { grid-template-columns: 1fr; }
  .gspacer { display: none; }
  .gfield.appium { width: 100%; }
  .appiumrow .el-input { flex: 1; width: auto; }
}
</style>
