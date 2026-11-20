<template>
  <div>
    <PageHeader :title="t('cap.title')" :crumb="t('cap.crumb')" :back="`/report/${pid}`">
      <el-button :loading="busy" @click="load">
        <el-icon><Refresh /></el-icon>{{ t('cap.btnRecheck') }}
      </el-button>
    </PageHeader>

    <div v-if="data && data.has_knowledge" class="panel">
      <div class="sum">
        <div class="sc"><b>{{ data.summary.supported }}</b><span>{{ t('cap.statSupported') }}</span></div>
        <div class="sc"><b class="warn">{{ data.summary.partial }}</b><span>{{ t('cap.statPartial') }}</span></div>
        <div class="sc"><b class="bad">{{ data.summary.missing }}</b><span>{{ t('cap.statMissing') }}</span></div>
        <div class="sc"><b>{{ data.summary.score }}%</b><span>{{ t('cap.statCoverage') }}</span></div>
        <div class="dim built">{{ t('cap.builtAt', { time: (data.built_at || '').replace('T', ' ').slice(0, 19) }) }}</div>
      </div>

      <div v-if="data.next_actions?.length" class="hintbox next">
        <div class="sb-h">{{ t('cap.nextHead') }}</div>
        <div v-for="(a, i) in data.next_actions" :key="i" class="nextrow">{{ i + 1 }}. {{ a }}</div>
      </div>

      <div v-for="(rows, area) in grouped" :key="area" class="group">
        <div class="sb-h">{{ t('cap.groupHead', { area, n: rows.length }) }}</div>
        <div class="rows">
          <div v-for="r in rows" :key="r.name" class="rowx" :class="r.status">
            <el-tag size="small" :type="tagType(r.status)" effect="light">{{ r.status_label }}</el-tag>
            <div class="rmain">
              <div class="rname">{{ r.name }}</div>
              <div class="rdetail">{{ r.detail }}</div>
              <div v-if="r.next_action" class="rnext">→ {{ r.next_action }}</div>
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
import { Refresh } from '@element-plus/icons-vue'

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
.sum { display: flex; gap: 28px; align-items: flex-end; padding-bottom: 14px; border-bottom: 1px solid var(--line-soft); flex-wrap: wrap; }
.sc { display: flex; flex-direction: column; gap: 2px; }
.sc b { font-size: 26px; letter-spacing: -.02em; }
.sc b.warn { color: var(--warn-ink); } .sc b.bad { color: var(--danger); }
.sc span { font-size: 11.5px; color: var(--ink-3); }
.built { margin-left: auto; font-size: 11.5px; }
.next { margin: 16px 0 6px; }
.nextrow { font-size: 12.5px; color: var(--ink-2); padding: 2px 0; }
.group { margin-top: 18px; }
.rows { display: flex; flex-direction: column; gap: 6px; }
.rowx { display: flex; gap: 12px; align-items: flex-start; padding: 9px 12px; border-radius: 10px; background: var(--surface-2); }
.rowx.partial { background: var(--warn-soft, rgba(245,158,11,.08)); }
.rowx.missing { background: var(--danger-soft, rgba(239,68,68,.06)); }
.rmain { flex: 1; min-width: 0; }
.rname { font-size: 13px; font-weight: 600; }
.rdetail { font-size: 12.5px; color: var(--ink-2); margin-top: 2px; }
.rnext { font-size: 12px; color: var(--brand-ink); margin-top: 3px; }
.note { margin-top: 18px; font-size: 11.5px; }
.emptybox { text-align: center; padding: 42px 20px; }
</style>
