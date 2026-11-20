<template>
  <div>
    <PageHeader title="运维" crumb="质量结论 · 运维" :back="`/report/${projectId}`">
      <el-button :loading="busy" @click="load"><el-icon><Refresh /></el-icon>刷新</el-button>
    </PageHeader>

    <div class="panel">
      <div class="sb-h">备份（{{ info?.db_engine?.split('.').pop() }}）</div>
      <div class="row" style="gap:10px;flex-wrap:wrap">
        <el-button type="primary" :loading="busy" @click="backup">立即备份</el-button>
        <el-button :loading="busy" @click="prune">清理预览（dry-run）</el-button>
        <span class="dim" style="font-size:12px">目录：{{ info?.dir }}</span>
      </div>
      <div v-if="msg" class="hintbox" style="margin-top:10px;font-size:12px">{{ msg }}</div>
      <el-table :data="info?.backups || []" size="small" style="margin-top:12px" empty-text="还没有备份">
        <el-table-column prop="name" label="文件" min-width="300" />
        <el-table-column label="大小" width="120">
          <template #default="s">{{ (s.row.size / 1024 / 1024).toFixed(2) }} MB</template>
        </el-table-column>
        <el-table-column label="时间" width="190">
          <template #default="s">{{ new Date(s.row.mtime * 1000).toLocaleString() }}</template>
        </el-table-column>
      </el-table>
      <p class="dim" style="margin-top:12px;font-size:12px">
        命令行等价：<code>python manage.py backup --keep 7</code>、
        <code>python manage.py prune_runs --days 30 [--dry-run]</code>。
        非 SQLite 库请用命令行（pg_dump/mysqldump）。
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import PageHeader from '../components/PageHeader.vue'
import { Refresh } from '@element-plus/icons-vue'

const route = useRoute()
const projectId = computed(() => Number(route.params.projectId))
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
