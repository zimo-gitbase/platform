<template>
  <div>
    <PageHeader :title="t('maint.title')" :crumb="t('maint.crumb')" :back="`/report/${projectId}`">
      <el-button :loading="busy" @click="load"><el-icon><Refresh /></el-icon>{{ t('common.refresh') }}</el-button>
    </PageHeader>

    <div class="panel zoom-panel">
      <div class="sb-h">{{ t('maint.sectionZoom') }}</div>
      <p class="dim zoom-desc">{{ t('maint.zoomDesc') }}</p>
      <div class="zoom-controls">
        <el-button :disabled="userZoom <= USER_ZOOM_MIN" data-testid="zoom-out-btn" @click="zoomOut">
          <el-icon><ZoomOut /></el-icon>{{ t('maint.zoomOut') }}
        </el-button>
        <span class="zoom-value" data-testid="zoom-value">{{ zoomPercent }}%</span>
        <el-button type="primary" :disabled="userZoom >= USER_ZOOM_MAX" data-testid="zoom-in-btn" @click="zoomIn">
          <el-icon><ZoomIn /></el-icon>{{ t('maint.zoomIn') }}
        </el-button>
        <el-button :disabled="userZoom === 1" data-testid="zoom-reset-btn" @click="resetZoom">
          <el-icon><RefreshLeft /></el-icon>{{ t('maint.zoomReset') }}
        </el-button>
        <div class="zoom-presets">
          <el-button
            v-for="p in USER_ZOOM_PRESETS"
            :key="p"
            size="small"
            :type="userZoom === p ? 'primary' : 'default'"
            :plain="userZoom === p"
            @click="setUserZoom(p)"
          >{{ Math.round(p * 100) }}%</el-button>
        </div>
      </div>
      <p class="dim zoom-meta">
        <span>{{ t('maint.zoomRange', { min: Math.round(USER_ZOOM_MIN * 100), max: Math.round(USER_ZOOM_MAX * 100), step: Math.round(USER_ZOOM_STEP * 100) }) }}</span>
        <span v-if="effectivePercent !== zoomPercent"> · {{ t('maint.zoomEffective', { n: effectivePercent }) }}</span>
      </p>
    </div>

    <div class="panel" style="margin-top:14px">
      <div class="sb-h">{{ t('maint.sectionBackup', { n: info?.db_engine?.split('.').pop() }) }}</div>
      <div class="row" style="gap:10px;flex-wrap:wrap">
        <el-button type="primary" :loading="busy" @click="backup">{{ t('maint.btnBackup') }}</el-button>
        <el-button :loading="busy" @click="prune">{{ t('maint.btnDryRun') }}</el-button>
        <span class="dim" style="font-size:12px">{{ t('maint.dirLabel') }}{{ info?.dir }}</span>
      </div>
      <div v-if="msg" class="hintbox" style="margin-top:10px;font-size:12px">{{ msg }}</div>
      <el-table :data="info?.backups || []" size="small" style="margin-top:12px" :empty-text="t('maint.emptyBackup')">
        <el-table-column prop="name" :label="t('maint.colFile')" min-width="300" />
        <el-table-column :label="t('maint.colSize')" width="120">
          <template #default="s">{{ (s.row.size / 1024 / 1024).toFixed(2) }} MB</template>
        </el-table-column>
        <el-table-column :label="t('maint.colTime')" width="190">
          <template #default="s">{{ new Date(s.row.mtime * 1000).toLocaleString() }}</template>
        </el-table-column>
      </el-table>
      <p class="dim" style="margin-top:12px;font-size:12px">
        {{ t('maint.cmdHintA') }}<code>python manage.py backup --keep 7</code>{{ t('maint.cmdHintMid') }}
        <code>python manage.py prune_runs --days 30 [--dry-run]</code>{{ t('maint.cmdHintB') }}
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import { Refresh, ZoomIn, ZoomOut, RefreshLeft } from '@element-plus/icons-vue'
import {
  USER_ZOOM_MIN,
  USER_ZOOM_MAX,
  USER_ZOOM_STEP,
  USER_ZOOM_PRESETS,
  userZoom,
  effectiveScale,
  setUserZoom,
  zoomIn,
  zoomOut,
  resetZoom,
} from '../scale'

const route = useRoute()
const projectId = computed(() => Number(route.params.projectId))
const zoomPercent = computed(() => Math.round(userZoom.value * 100))
const effectivePercent = computed(() => Math.round(effectiveScale.value * 100))
const info = ref<any>(null)
const busy = ref(false)
const msg = ref('')
async function load() {
  busy.value = true
  try { info.value = await api.maintenance() } finally { busy.value = false }
}
async function backup() {
  busy.value = true; msg.value = ''
  try {
    const r = await api.maintenanceBackup(7)
    msg.value = `备份完成：${r.path}（清理 ${r.expired?.length || 0} 份）`
    await load()
  } catch (e: any) { msg.value = '备份失败：' + e.message }
  finally { busy.value = false }
}
async function prune() {
  busy.value = true; msg.value = ''
  try {
    const r = await api.maintenancePrune(30)
    msg.value = `预览：将清理执行记录 ${r.runs} 条、证据目录 ${r.evidence_dirs} 个（未删除）`
  } catch (e: any) { msg.value = '清理预览失败：' + e.message }
  finally { busy.value = false }
}
onMounted(load)
</script>

<style scoped>
.zoom-desc {
  margin: 0 0 12px;
  font-size: 12.5px;
  line-height: 1.5;
}
.zoom-controls {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.zoom-value {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 66px;
  height: 32px;
  padding: 0 12px;
  border-radius: var(--r-sm);
  border: 1px solid var(--line);
  background: var(--fill-2);
  color: var(--ink);
  font-size: 13.5px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.zoom-presets {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-left: 8px;
  flex-wrap: wrap;
}
.zoom-presets .el-button + .el-button {
  margin-left: 0;
}
.zoom-meta {
  margin: 10px 0 0;
  font-size: 12px;
}
</style>
