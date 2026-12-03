<template>
  <div>
    <PageHeader :title="t('cap.title')" :crumb="t('cap.crumb')" :back="`/report/${pid}`">
      <el-button :loading="busy" @click="load">
        <el-icon><Refresh /></el-icon>{{ t('cap.btnRecheck') }}
      </el-button>
    </PageHeader>

    <div v-if="data && data.has_knowledge" class="panel">
      <div class="sum">
        <div class="sc">
          <span class="sico ok"><el-icon><CircleCheck /></el-icon></span>
          <div class="smain"><b>{{ data.summary.supported }}</b><span>{{ t('cap.statSupported') }}</span></div>
        </div>
        <div class="sc">
          <span class="sico warn"><el-icon><Warning /></el-icon></span>
          <div class="smain"><b class="warn">{{ data.summary.partial }}</b><span>{{ t('cap.statPartial') }}</span></div>
        </div>
        <div class="sc">
          <span class="sico bad"><el-icon><CircleClose /></el-icon></span>
          <div class="smain"><b class="bad">{{ data.summary.missing }}</b><span>{{ t('cap.statMissing') }}</span></div>
        </div>
        <div class="sc">
          <span class="sico"><el-icon><Odometer /></el-icon></span>
          <div class="smain"><b>{{ data.summary.score }}<i>%</i></b><span>{{ t('cap.statCoverage') }}</span></div>
        </div>
        <div class="dim built">{{ t('cap.builtAt', { time: (data.built_at || '').replace('T', ' ').slice(0, 19) }) }}</div>
      </div>

      <div v-if="data.next_actions?.length" class="hintbox next">
        <div class="sb-h">{{ t('cap.nextHead') }}</div>
        <div v-for="(a, i) in data.next_actions" :key="i" class="nextrow">
          <span class="nidx">{{ i + 1 }}</span>
          <span>{{ a }}</span>
        </div>
      </div>

      <div v-for="(rows, area) in grouped" :key="area" class="group">
        <div class="sb-h">{{ t('cap.groupHead', { area, n: rows.length }) }}</div>
        <div class="rows">
          <div v-for="r in rows" :key="r.name" class="rowx" :class="r.status">
            <el-tag size="small" :type="tagType(r.status)" effect="light">{{ r.status_label }}</el-tag>
            <div class="rmain">
              <div class="rname">{{ r.name }}</div>
              <div class="rdetail">{{ r.detail }}</div>
              <div v-if="r.next_action" class="rnext">
                <el-icon><Right /></el-icon><span>{{ r.next_action }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
      <p class="dim note">{{ t('cap.footNote') }}</p>
    </div>

    <div v-else-if="data" class="panel emptybox">
      <div class="sb-h">{{ t('cap.emptyTitle') }}</div>
      <p class="dim">{{ t('cap.emptyDesc') }}</p>
      <router-link :to="`/knowledge/${pid}`"><el-button type="primary">{{ t('cap.btnGoKnowledge') }}</el-button></router-link>
    </div>

    <div v-else class="panel"><p class="dim">{{ t('cap.loading') }}</p></div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import { Refresh, CircleCheck, CircleClose, Warning, Odometer, Right } from '@element-plus/icons-vue'

const route = useRoute()
const pid = computed(() => Number(route.params.projectId))
const data = ref<any>(null)
const busy = ref(false)

const grouped = computed(() => {
  const out: Record<string, any[]> = {}
  for (const r of (data.value?.rows || [])) (out[r.area] ||= []).push(r)
  return out
})
function tagType(s: string) { return s === 'supported' ? 'success' : s === 'partial' ? 'warning' : 'danger' }

async function load() {
  busy.value = true
  try { data.value = await api.capabilityAudit(pid.value) }
  catch (e: any) { data.value = { has_knowledge: false, note: e.message, rows: [], summary: {} } }
  finally { busy.value = false }
}
onMounted(load)
</script>

<style scoped>
.sum {
  display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px;
  padding-bottom: 16px; border-bottom: 1px solid var(--line-soft);
}
.sc {
  display: flex; align-items: center; gap: 11px; padding: 12px 14px;
  background: var(--surface-2); border: 1px solid var(--line-soft); border-radius: 12px;
  transition: border-color .2s var(--ease), background .2s var(--ease);
}
.sc:hover { border-color: var(--line); background: var(--surface); }
.sico {
  width: 32px; height: 32px; border-radius: 9px; display: grid; place-items: center; flex-shrink: 0;
  background: var(--brand-soft); color: var(--brand-ink); font-size: 16px;
}
.sico.ok { background: var(--ok-soft, rgba(16,185,129,.12)); color: var(--ok); }
.sico.warn { background: var(--warn-soft, rgba(245,158,11,.12)); color: var(--warn-ink); }
.sico.bad { background: var(--danger-soft, rgba(239,68,68,.09)); color: var(--danger); }
.smain { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.smain b { font-size: 24px; line-height: 1.1; letter-spacing: -.03em; font-variant-numeric: tabular-nums; }
.smain b i { font-style: normal; font-size: 14px; font-weight: 600; color: var(--ink-3); margin-left: 2px; }
.smain b.warn { color: var(--warn-ink); }
.smain b.bad { color: var(--danger); }
.smain span { font-size: 11.5px; color: var(--ink-3); }
.built { grid-column: 1 / -1; font-size: 11.5px; }
.next { margin: 16px 0 6px; }
.nextrow { display: flex; align-items: flex-start; gap: 9px; font-size: 12.5px; color: var(--ink-2); padding: 3px 0; }
.nidx {
  width: 18px; height: 18px; border-radius: 6px; flex-shrink: 0; display: grid; place-items: center;
  font-size: 10.5px; font-weight: 700; color: var(--brand-ink); background: var(--brand-soft);
  margin-top: 1px;
}
@media (max-width: 860px) {
  .sum { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.group { margin-top: 18px; }
.rows { display: flex; flex-direction: column; gap: 6px; }
.rowx { display: flex; gap: 12px; align-items: flex-start; padding: 9px 12px; border-radius: 10px; background: var(--surface-2); }
.rowx.partial { background: var(--warn-soft, rgba(245,158,11,.08)); }
.rowx.missing { background: var(--danger-soft, rgba(239,68,68,.06)); }
.rmain { flex: 1; min-width: 0; }
.rname { font-size: 13px; font-weight: 600; }
.rdetail { font-size: 12.5px; color: var(--ink-2); margin-top: 2px; }
.rnext { display: flex; align-items: flex-start; gap: 5px; font-size: 12px; color: var(--brand-ink); margin-top: 4px; }
.rnext .el-icon { font-size: 12px; margin-top: 3px; flex-shrink: 0; }
.note { margin-top: 18px; font-size: 11.5px; }
.emptybox { text-align: center; padding: 42px 20px; }
</style>
